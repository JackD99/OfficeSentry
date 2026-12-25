"""Database backups: the ``backup`` and ``restore`` commands and the automatic
copy taken before a database upgrade.

Copies always go through SQLite's online backup API, so they're consistent
while the portal and worker are running, are checked and written 0600. Each
copy first checks there's room for it. Backups and pre-restore copies are
gzipped (``.db.gz``; ``restore`` takes both). Pre-upgrade copies stay plain
``.db``: they're restored after going back to an older release, whose
``restore`` may not read gzip.
"""

from __future__ import annotations

import errno
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from . import plainfile, tenant_keys
from .db import connect, latest_version
from .times import ISO

try:
    import fcntl
except ImportError:  # Windows
    import msvcrt

    fcntl = None

log = logging.getLogger(__name__)

BACKUP_PREFIX = "officesentry-"
PRE_UPGRADE_PREFIX = "pre-upgrade-"
PRE_RESTORE_PREFIX = "pre-restore-"
DAMAGED = "-damaged.db"  # how the name of one that couldn't be copied ends
KEEP_PRE_UPGRADE = 3
KEEP_PRE_RESTORE = 3
COMPRESSED = ".gz"
GZIP_LEVEL = 6
# Room to leave on the disk besides the copy itself, so a backup never fills it.
SPARE_BYTES = 64 * 2**20
LOCK = ".backup.lock"  # in the data folder
LOCK_WAIT = 15 * 60  # seconds. The portal can write that file too, so it can hold a backup up, never stop it
UNFINISHED = 24 * 3600  # seconds: no copy takes this long, so whatever was writing one this old was stopped
# Tables every Office Sentry database has had since the first migration.
CORE_TABLES = {"users", "tenants", "runs", "objects", "settings"}
# Files SQLite keeps beside a database.
SIDE_FILES = ("-wal", "-shm", "-journal")
SIGNATURE = ".sig"  # ...and the file the worker puts beside a copy it made (backup_signing.py)


class RestoreError(Exception):
    pass


class BackupIncomplete(Exception):
    """The database copy was saved (``dest``, with ``removed`` rotated out), but a later step failed."""

    def __init__(self, dest: Path, removed: list[Path], problem: str):
        super().__init__(problem)
        self.dest, self.removed = dest, removed


def _stamp() -> str:
    return f"{datetime.now(UTC):%Y%m%d-%H%M%S}"


def _lock(file) -> None:
    """Take the lock on ``file``, until it's closed. OSError (EACCES or EAGAIN) while another process has it."""
    if fcntl:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        os.lseek(file.fileno(), 0, os.SEEK_SET)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)


@contextmanager
def one_at_a_time(data_dir: Path) -> Iterator[None]:
    """Wait for a backup another process is making (the worker's, and the ``backup`` command). Two in the same second
    have the same name, and two at once write the same copies of the activity history."""
    try:
        lock = open(data_dir / LOCK, "ab", opener=plainfile.plain)
    except OSError as exc:
        log.warning("Not waiting for other backups: %s", exc)
        yield
        return
    with lock:
        until = time.monotonic() + LOCK_WAIT
        while True:
            try:
                _lock(lock)
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES) or time.monotonic() > until:
                    log.warning("Not waiting any longer for another backup: %s", exc)
                    break
            time.sleep(0.5)
        yield


def clear_unfinished(folder: Path) -> None:
    """Remove what copies that were stopped part way (a power cut, say) left behind. They can be as big as the
    database."""
    from .events import STORES

    ours = (BACKUP_PREFIX, PRE_UPGRADE_PREFIX, PRE_RESTORE_PREFIX, "restore-")
    left = [p for p in folder.glob("*.db*.part*") if p.name.startswith(ours)]
    for store in STORES:
        home = folder / EVENTS / store
        if not any(p.is_symlink() for p in (home, home.parent)):
            left += home.glob("*.db*.part*")
    for path in left:
        try:
            if path.lstat().st_mtime < time.time() - UNFINISHED:
                path.unlink()
                log.info("Removed %s, a copy that was never finished", path.name)
        except OSError as exc:  # never why there's no backup
            log.warning("Couldn't remove %s, a copy that was never finished: %s", path.name, exc)


def database_bytes(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA page_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]


def check_space(folder: Path, size: int, compress: bool = True) -> None:
    """Refuse (OSError ENOSPC, with a plain message) when ``folder``'s disk can't take a copy of a ``size``-byte
    database: the copy itself, and for a compressed backup the compressed file beside it."""
    needed = size + (size // 2 if compress else 0) + SPARE_BYTES
    free = shutil.disk_usage(folder).free
    if free < needed:
        raise OSError(
            errno.ENOSPC,
            f"a copy of the database needs about {needed // 2**20:,} MB free in {folder} "
            f"and there's {free // 2**20:,} MB",
        )


def copy_database(src: sqlite3.Connection, dest: Path, made: dict | None = None) -> Path:
    """Write a consistent, checked copy of ``src`` to ``dest`` (0600), gzipped when ``dest`` ends in ``.gz``,
    via temporary files so a half-written copy never carries a backup's name. A gzipped copy's size and SHA-256 go
    in ``made``, worked out as it's written: read back, it could be a file somebody else put there."""
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    compress = dest.name.endswith(COMPRESSED)
    check_space(dest.parent, database_bytes(src), compress)
    part = dest.with_name(dest.name + ".part")
    raw = dest.with_name(dest.name + ".raw.part") if compress else part
    try:
        # Files only their owner can read from the start, and checked to be the same ones each time they're opened
        # again: the portal writes this folder too (plainfile.py).
        file = plainfile.create(raw)
        out = sqlite3.connect(raw)
        try:
            with out:
                src.backup(out)
            _leave_out_kept_rows(out)
            problem = out.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            out.close()
        if problem != "ok":
            raise sqlite3.DatabaseError(f"the copy failed its integrity check: {problem}")
        plainfile.same(raw, file)
        if compress:
            file = plainfile.create(part)
            with open(raw, "rb", opener=plainfile.plain) as plain, open(part, "r+b", opener=plainfile.plain) as f:
                packed, name = plainfile.Hashing(f), dest.name[: -len(COMPRESSED)]
                with gzip.GzipFile(filename=name, mode="wb", fileobj=packed, compresslevel=GZIP_LEVEL) as zipped:
                    shutil.copyfileobj(plain, zipped, 2**20)
            if made is not None:
                made.update(bytes=packed.count, sha256=packed.sha256)
            raw.unlink()
        plainfile.same(part, file)
        os.replace(part, dest)
    except BaseException:
        part.unlink(missing_ok=True)
        raw.unlink(missing_ok=True)
        raise
    return dest


def _taken_at(path: Path) -> str:
    """The time in a backup's name; it sorts by age, which the whole name doesn't once a pre-upgrade copy's
    database version reaches two digits (``v9-to-v10`` sorts after ``v10-to-v11``)."""
    return m[0] if (m := re.search(r"\d{8}-\d{6}", path.name)) else path.name


def backup_files(folder: Path, prefix: str) -> list[Path]:
    """Backups named ``<prefix>*.db`` or ``<prefix>*.db.gz``, oldest first (by the time in their names)."""
    return sorted([*folder.glob(f"{prefix}*.db"), *folder.glob(f"{prefix}*.db{COMPRESSED}")], key=_taken_at)


def rotate(folder: Path, prefix: str, keep: int, spare: set[str] = frozenset()) -> list[Path]:
    """Delete all but the newest ``keep`` backups named ``<prefix>*.db`` or ``.db.gz``, and never one of ``spare``.
    Returns the deleted files."""
    if not keep:
        return []
    old = [p for p in backup_files(folder, prefix)[:-keep] if p.name not in spare]
    for path in old:
        path.unlink()
        Path(f"{path}{SIGNATURE}").unlink(missing_ok=True)
        for side in SIDE_FILES:  # a damaged database moved aside by ``restore`` keeps its WAL beside it
            Path(f"{path}{side}").unlink(missing_ok=True)
    return old


def backup(
    db_path: Path,
    folder: Path,
    keep: int,
    spare: set[str] = frozenset(),
    events: dict | None = None,
    made: dict | None = None,
) -> tuple[Path, list[Path]]:
    """The ``backup`` command: a timestamped copy, keeping the newest ``keep`` (and every one of ``spare``), and
    the activity history brought up to date in ``<folder>/events`` (``mirror_events``, which has ``events``).
    ``made`` is as for ``copy_database``."""
    clear_unfinished(folder)
    src = connect(db_path)
    try:
        dest = copy_database(src, folder / f"{BACKUP_PREFIX}{_stamp()}.db{COMPRESSED}", made)
    finally:
        src.close()
    # The copy is sound from here on, so older ones rotate out whatever happens to the activity history.
    removed = rotate(folder, BACKUP_PREFIX, keep, spare)
    try:
        mirror_events(db_path.parent / EVENTS, folder / EVENTS, events)
    except (OSError, sqlite3.Error) as exc:
        problem = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        raise BackupIncomplete(dest, removed, f"the activity history couldn't be copied: {problem}") from exc
    return dest, removed


class BackupFailed(Exception):
    """A backup that didn't work, in words for people (already recorded in ``backup-status.json``)."""


def backup_and_record(
    data_dir: Path,
    db_path: Path,
    folder: Path,
    keep: int,
    spare: set[str] = frozenset(),
    events: dict | None = None,
    made: dict | None = None,
) -> tuple[Path, list[Path]]:
    """``backup``, with its outcome recorded as the ``local`` job for System status and the "backup failed"
    alert: the ``backup`` command and the worker's own backups (``backup_copies.py``). Raises
    ``BackupFailed``, or the original error for a damaged database."""
    try:
        dest, old = backup(db_path, folder, keep, spare, events, made)
    except BackupIncomplete as exc:
        # The database copy is sound, but the backup as a whole isn't: the alert should say exactly that.
        error = f"The database was copied to {exc.dest.name}, but {exc}."
        record_status(data_dir, "local", False, error)
        raise BackupFailed(error) from exc
    except OSError as exc:
        error = f"No backup made: {exc.strerror or exc}."
        record_status(data_dir, "local", False, error)
        raise BackupFailed(error) from exc
    except Exception as exc:  # a damaged database, say: record it, then fail loudly
        record_status(data_dir, "local", False, f"No backup made: {type(exc).__name__}: {exc}")
        raise
    record_status(data_dir, "local", True, file=dest)
    return dest, old


# -- Activity history -----------------------------------------------------------------------------
#
# The activity history (events.py) is a folder of monthly SQLite files beside the database. A closed month
# never changes, so it isn't copied every night like the database: <backups>/events/ holds one gzipped copy
# of each file, made again only when the file changed (manifest.json remembers each file's size and time),
# and a file that retention or a tenant deletion removed loses its copy too. Restoring the database puts
# back any month file that's missing; the cursors then re-read whatever the copy is short of.

EVENTS = "events"
MANIFEST = "manifest.json"


def _stamp_of(path: Path) -> list:
    wal = path.with_name(path.name + "-wal")
    return [
        path.stat().st_size,
        path.stat().st_mtime_ns,
        wal.stat().st_size if wal.exists() else 0,
        wal.stat().st_mtime_ns if wal.exists() else 0,
    ]


def _event_files(folder: Path) -> dict[str, Path]:
    return {f"{p.parent.name}/{p.name}": p for p in sorted(folder.glob("*/*.db"))} if folder.is_dir() else {}


def mirror_events(source: Path, dest: Path, known: dict | None = None) -> tuple[int, int]:
    """Bring the backup copy of the activity history up to date. Returns (files copied, copies removed).

    ``known`` is the worker's own list of the copies it made (``backup_copies.py``): each file's stamp and its
    copy's SHA-256. With it the manifest, which the portal can write too, isn't believed: a copy is made again
    unless it's still byte for byte the one the worker made. It's brought up to date in place."""
    files = _event_files(source)
    if not files and not dest.exists():
        return 0, 0
    plainfile.folder(dest)
    for store in {*(rel.partition("/")[0] for rel in files), *(p.name for p in dest.iterdir() if p.is_dir())}:
        plainfile.folder(dest / store)
    manifest = _read_manifest(dest)
    copied = removed = 0
    for rel, path in files.items():
        target = dest / f"{rel}{COMPRESSED}"
        if known is None and manifest.get(rel) == _stamp_of(path) and target.exists():
            continue
        if known is not None and _still_ours(known.get(rel), _stamp_of(path), target):
            manifest[rel] = _stamp_of(path)
            continue
        src, made = connect(path), {}
        try:
            copy_database(src, target, made)
        finally:
            src.close()
        manifest[rel] = _stamp_of(path)  # after closing: the last connection to close may checkpoint the file
        if known is not None:
            known[rel] = {"stamp": manifest[rel], "sha256": made["sha256"]}
        _write_manifest(dest, manifest)
        copied += 1
    for rel in sorted(set(manifest) - set(files)):
        (dest / f"{rel}{COMPRESSED}").unlink(missing_ok=True)
        del manifest[rel]
        removed += 1
    for rel in set(known or ()) - set(files):
        del known[rel]
    for stray in dest.glob(f"*/*.db{COMPRESSED}"):
        if f"{stray.parent.name}/{stray.name[: -len(COMPRESSED)]}" not in files:
            stray.unlink()
    _write_manifest(dest, manifest)
    return copied, removed


def _read_manifest(dest: Path) -> dict:
    """What was copied last time: ``<store>/<month>.db``, and nothing else, since a copy whose name is no longer in
    the history is deleted."""
    from .events import MONTH, STORES

    try:
        manifest = json.loads(plainfile.read(dest / MANIFEST))
    except (OSError, ValueError):
        return {}
    if not isinstance(manifest, dict):
        return {}

    def ours(rel: str) -> bool:
        store, _, file = rel.partition("/")
        return store in STORES and file.endswith(".db") and bool(MONTH.fullmatch(file.removesuffix(".db")))

    return {rel: stamp for rel, stamp in manifest.items() if ours(rel)}


def digest(path: Path) -> str:
    """The SHA-256 of an ordinary file (never of what a link points to)."""
    with open(path, "rb", opener=plainfile.plain) as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _still_ours(made: dict | None, stamp: list, target: Path) -> bool:
    try:
        return bool(made) and made["stamp"] == stamp and digest(target) == made["sha256"]
    except (OSError, KeyError, TypeError):
        return False


def _write_manifest(dest: Path, manifest: dict) -> None:
    plainfile.replace(dest / MANIFEST, json.dumps(manifest, sort_keys=True), beside=".part")


def restore_events(copies: Path, folder: Path, hashes: dict[str, str] | None = None) -> int:
    """Put back each activity history file the data folder is missing from a backup copy, and with ``hashes``
    (``backup_copies.signed_events``) only those the worker made. Returns how many."""
    restored = 0
    for store in {p.parent.name for p in copies.glob(f"*/*.db{COMPRESSED}")}:
        plainfile.folder(folder / store)
    for packed in sorted(copies.glob(f"*/*.db{COMPRESSED}")) if copies.is_dir() else []:
        target = folder / packed.parent.name / packed.name[: -len(COMPRESSED)]
        if target.exists():
            continue
        part = target.with_name(target.name + ".part")
        try:
            plainfile.create(part)
            with open(packed, "rb", opener=plainfile.plain) as f, open(part, "r+b", opener=plainfile.plain) as out:
                copy = plainfile.Hashing(f)
                with gzip.GzipFile(fileobj=copy, mode="rb") as zipped:
                    shutil.copyfileobj(zipped, out, 2**20)
                while copy.read(2**20):  # whatever comes after the part that unpacks counts too
                    pass
            if hashes is not None and hashes.get(f"{target.parent.name}/{target.name}") != copy.sha256:
                raise OSError(errno.EINVAL, "it isn't the file the worker backed up")
            os.replace(part, target)
        except (OSError, EOFError) as exc:
            part.unlink(missing_ok=True)
            log.warning("Couldn't restore %s: %s", packed, exc)
            continue
        restored += 1
    return restored


# -- Backup status --------------------------------------------------------------
#
# Every backup job records how it went in ``<data dir>/backup-status.json`` (``/data`` in Docker), one
# entry per job, so the health check and the "backup failed" system alert (``system_health``,
# ``system_alerts``) see it whatever folder or target the copies go to. This is the format the
# deployment work (WS12) writes too: "local" is the nightly copy (the ``backup`` command), "offsite" the
# restic copy and "restore_check" the weekly restore drill. Each key is optional; absent means never
# run or not set up.
#
#   {"local": {"ok": true, "last_attempt": "2026-10-09T03:45:02Z", "last_success": "2026-10-09T03:45:02Z",
#              "detail": "officesentry-20261009-034500.db.gz, 412 MB", "error": ""},
#    "offsite": {"ok": false, "last_attempt": "2026-10-09T03:46:10Z", "last_success": "2026-10-08T03:46:01Z",
#                "detail": "", "error": "restic couldn't reach the bucket"}}
#
# ``ok`` is the last attempt's outcome; ``last_success`` is null until one works. Times are UTC ISO 8601
# with a Z. ``detail`` and ``error`` are short plain words with no secrets. ``off`` is true when the job last
# found itself not set up (the off-site copy and the drill without RESTIC_REPOSITORY), so an entry from when it
# was isn't read as overdue.

STATUS_FILE = "backup-status.json"
STATUS_KEYS = ("ok", "last_attempt", "last_success", "detail", "error", "off")


def _raw_status(data_dir: Path) -> dict:
    try:
        raw = json.loads(plainfile.read(Path(data_dir) / STATUS_FILE))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def read_status(data_dir: Path) -> dict[str, dict]:
    """Every job's last outcome from ``backup-status.json`` ({} when there is none or it can't be read)."""
    return {str(k): {f: v.get(f) for f in STATUS_KEYS} for k, v in _raw_status(data_dir).items() if isinstance(v, dict)}


def record_status(
    data_dir: Path,
    job: str,
    ok: bool,
    error: str | None = None,
    file: Path | None = None,
    detail: str | None = None,
    now: datetime | None = None,
    off: bool = False,
) -> None:
    """Record one attempt of ``job``, keeping the other jobs' entries. ``detail`` (short plain words, no
    secrets) is stored as given; without it a successful ``file`` is described by name and size. ``off``
    records that the job isn't set up, so it skipped. Never raises: a backup's outcome matters more than its
    record."""
    stamp = (now or datetime.now(UTC)).strftime(ISO)
    path = Path(data_dir) / STATUS_FILE
    try:
        status = _raw_status(data_dir)
        entry = status.get(job) if isinstance(status.get(job), dict) else {}
        entry.update(ok=bool(ok), last_attempt=stamp, error="" if ok else str(error or "")[:500])
        if off:
            entry.update(ok=None, error="", detail=str(detail or "not set up")[:300], off=True)
            ok, detail = False, None  # neither a success nor a new detail
        else:
            entry.pop("off", None)
        entry.setdefault("last_success", None)
        entry.setdefault("detail", "")
        if ok:
            entry["last_success"] = stamp
            if file is not None and detail is None:
                entry["detail"] = f"{file.name}, {max(1, round(file.stat().st_size / 2**20)):,} MB"
        if detail is not None:
            entry["detail"] = str(detail)[:300]
        status[job] = entry
        plainfile.replace(path, json.dumps(status, indent=2), beside=".part")
    except OSError:
        log.warning("Could not record the backup's outcome in %s", path, exc_info=True)


def newest_backup(folder: Path) -> Path | None:
    """The newest ``backup`` copy in ``folder``, for installs whose backups ran before the status file existed."""
    try:
        found = backup_files(Path(folder), BACKUP_PREFIX)
    except OSError:
        return None
    return found[-1] if found else None


def database_file(conn: sqlite3.Connection) -> Path | None:
    """The file behind a connection, or None for an in-memory database."""
    for row in conn.execute("PRAGMA database_list"):
        if row[1] == "main":
            return Path(row[2]) if row[2] else None
    return None


def _last_written(db_file: Path) -> float:
    """When the database last changed: the time on its file or its write-ahead log, whichever is later."""
    files = (db_file, db_file.with_name(db_file.name + "-wal"))
    return max((p.stat().st_mtime for p in files if p.exists()), default=0.0)


def copy_version(path: Path) -> int | None:
    """A copy's database version, read without leaving SQLite's ``-wal`` and ``-shm`` files beside it (a
    read-only open of a database in WAL mode would)."""
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
        try:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def before_upgrade(
    db_file: Path, current: int, target: int, release: str | None = None, reuse: bool = True, token: str = ""
) -> Path | None:
    """Copy the database before migrations change it, into ``<data dir>/backups``, named
    ``pre-upgrade-v<old>-to-v<new>-<time>[-<token>][-from-<release>].db``: the database versions, and the Office
    Sentry release to go back to with this copy, when the database knows it (``db.stored_app_version``). ``token``
    is the updater's, which finds its copy by it after being cut off (``updater.py``).

    ``db.migrate`` calls this before it takes the write lock, so the portal and worker keep working while a
    large database is copied. Two processes starting at once would both copy, so a copy of the same upgrade
    made in the last hour, since the database last changed, counts and returns None. An older one doesn't:
    after an upgrade that was rolled back, a retry must not reuse the copy from the first attempt, or going
    back again would lose everything written in between. A process that finds another has upgraded the
    database already returns None too, since that one made the copy. Without ``reuse`` it always makes its own,
    whatever is in the folder.
    """
    folder = db_file.parent / "backups"
    name = f"{PRE_UPGRADE_PREFIX}v{current}-to-v{target}-"
    since = max(datetime.now(UTC).timestamp() - 3600, _last_written(db_file))
    if reuse and folder.is_dir() and any(p.stat().st_mtime > since for p in backup_files(folder, name)):
        return None
    if not reuse and folder.is_symlink():  # the updater won't read a copy through one either
        raise OSError(errno.ELOOP, "the backups folder is a link", str(folder))
    suffix = f"-from-{tag}" if release and (tag := re.sub(r"[^0-9A-Za-z.+-]", "", release)[:40]) else ""
    src = sqlite3.connect(db_file, timeout=30)
    try:
        src.execute("BEGIN")  # the version read here and the copy are one snapshot, whatever others commit
        if src.execute("PRAGMA user_version").fetchone()[0] != current:
            return None
        dest = copy_database(src, folder / f"{name}{_stamp()}{'-' + token if token else ''}{suffix}.db")
    finally:
        src.close()
    others = [p for p in backup_files(folder, PRE_UPGRADE_PREFIX) if p != dest]  # whatever dates they claim
    for path in others[: 1 - KEEP_PRE_UPGRADE]:
        try:
            path.unlink()
        except OSError as exc:  # the copy is made: an old one that won't go doesn't stop the upgrade
            log.warning("Couldn't remove the old copy %s: %s", path.name, exc)
    log.info("Backed up the database to %s before upgrading it from version %s to %s", dest, current, target)
    return dest


def _read_only(path: Path) -> sqlite3.Connection:
    """A backup opened by itself: ``immutable`` reads the file alone, and writes nothing beside it. What lies beside
    it isn't part of it. SQLite would apply a -wal there to what it reads, and one left by somebody else could turn
    a copy with a good signature into other data. Only a damaged database that ``restore`` moved aside has a log of
    its own (``_move_aside``), and that's never a signed copy."""
    moved_aside = path.name.startswith(PRE_RESTORE_PREFIX) and path.name.endswith(DAMAGED)
    uri = f"{path.resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri if moved_aside else f"{uri}&immutable=1", uri=True)


def check_backup(path: Path, shown: Path | None = None) -> int:
    """Check that ``path`` is a sound Office Sentry database this version can open. Returns its schema version.
    Messages name ``shown``, the file the person gave, when ``path`` is that backup unpacked."""
    name = shown or path
    if not path.is_file():
        raise RestoreError(f"{name} doesn't exist.")
    try:
        conn = _read_only(path)
    except sqlite3.Error as exc:
        raise RestoreError(f"{name} can't be opened: {exc}") from exc
    try:
        result = conn.execute("PRAGMA integrity_check").fetchall()
        if [r[0] for r in result] != ["ok"]:
            raise RestoreError(f"{name} is damaged: {'; '.join(r[0] for r in result[:3])}")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.DatabaseError as exc:  # "file is not a database"
        raise RestoreError(f"{name} isn't an SQLite database: {exc}") from exc
    finally:
        conn.close()
    if version < 1 or not CORE_TABLES <= tables:
        raise RestoreError(f"{name} isn't an Office Sentry database.")
    if version > latest_version():
        raise RestoreError(
            f"{name} was made by a newer Office Sentry (database version {version}; this one "
            f"knows up to {latest_version()}). Update Office Sentry first."
        )
    return version


def _remove_stale_journal(db_path: Path) -> None:
    """With no database file, a leftover -wal or -shm belongs to a database that's gone; SQLite
    would apply it to the new one."""
    if db_path.exists():
        return
    for suffix in SIDE_FILES:
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)


def _move_aside(db_path: Path, folder: Path) -> Path:
    """Move a database that can't be copied (it's damaged) into ``folder`` as ``pre-restore-<time>-damaged.db``,
    with its WAL and rollback journal beside it, which may hold its last changes. Renaming needs no free space
    and keeps every byte, so whatever can still be saved from it can be."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    aside = folder / f"{PRE_RESTORE_PREFIX}{_stamp()}{DAMAGED}"
    os.replace(db_path, aside)
    for suffix in SIDE_FILES:
        side = Path(f"{db_path}{suffix}")
        if suffix == "-shm":  # only an index of the WAL, rebuilt from it
            side.unlink(missing_ok=True)
        elif side.exists():
            os.replace(side, Path(f"{aside}{suffix}"))
    return aside


def _is_gzip(path: Path) -> bool:
    with open(path, "rb") as f:
        return f.read(2) == b"\x1f\x8b"


@contextmanager
def _unpacked(source: Path, folder: Path) -> Iterator[Path]:
    """``source`` itself, or for a gzipped backup a temporary uncompressed copy of it in ``folder``."""
    try:
        packed = source.is_file() and _is_gzip(source)
    except OSError as exc:  # say, copied in as root, so the portal's own user can't read it
        raise RestoreError(
            f"{source} can't be read ({exc.strerror or exc}). The portal's user (uid 10001 in Docker) needs to "
            "be able to read it."
        ) from exc
    if not packed:
        yield source
        return
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder / f"restore-{_stamp()}.db.part"
    try:
        plainfile.create(plain)
        with gzip.open(source, "rb") as zipped, open(plain, "r+b", opener=plainfile.plain) as out:
            shutil.copyfileobj(zipped, out, 2**20)
    except (OSError, EOFError) as exc:  # a damaged or cut-short .gz, or a full disk
        plain.unlink(missing_ok=True)
        raise RestoreError(f"{source} couldn't be unpacked: {exc}") from exc
    try:
        yield plain
    finally:
        plain.unlink(missing_ok=True)
        for suffix in SIDE_FILES:  # a backup is a WAL database: opening it, even read-only, makes these
            Path(f"{plain}{suffix}").unlink(missing_ok=True)


def restore(
    db_path: Path, source: Path, worker_running: bool, force: bool = False, events: dict[str, str] | None = None
) -> dict:
    """Replace the database at ``db_path`` with the backup ``source`` (a ``.db`` or a gzipped ``.db.gz``).

    The current database is copied to ``backups/pre-restore-*.db.gz`` first, or, when it's too damaged to
    copy, moved there whole as ``pre-restore-*-damaged.db`` (with its WAL). The backup goes in through the
    backup API into the database itself, so its WAL and shared-memory files stay consistent; nothing is
    copied file by file. ``events`` is as for ``restore_events``.
    """
    source = Path(source)
    if db_path.exists() and source.resolve() == db_path.resolve():
        raise RestoreError("That's the live database, not a backup.")
    with _unpacked(source, db_path.parent) as plain:
        return _restore(db_path, source, plain, worker_running, force, events)


def _restore(
    db_path: Path, source: Path, plain: Path, worker_running: bool, force: bool, hashes: dict[str, str] | None
) -> dict:
    version = check_backup(plain, shown=source)
    if worker_running and not force:
        raise RestoreError(
            "The worker is running (it checked in within the last few minutes). Stop the portal "
            "and the worker first (docker compose stop web worker), or add --force if it isn't "
            "really running."
        )
    saved = damaged = None
    folder = db_path.parent / "backups"
    if db_path.exists():
        try:
            saved = _save_live(db_path, folder)
        except sqlite3.OperationalError as exc:  # locked, say: not damage, so the database stays where it is
            raise RestoreError(f"The current database couldn't be copied first: {exc}.") from exc
        except sqlite3.DatabaseError as exc:
            # The live database is damaged (the case a restore is most often for), so it can't be copied
            # through SQLite. Move it aside whole instead.
            log.warning("The live database couldn't be copied (%s); moving it aside", exc)
            saved = damaged = _move_aside(db_path, folder)
        except OSError as exc:
            raise RestoreError(
                f"There's no room to keep a copy of the current database first: {exc.strerror or exc}. "
                "Free some space and try again."
            ) from exc
        rotate(folder, PRE_RESTORE_PREFIX, KEEP_PRE_RESTORE)
    _remove_stale_journal(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        src = _read_only(plain)
        dest = connect(db_path)
        try:
            src.backup(dest)
            dest.execute("PRAGMA journal_mode = WAL")
            dest.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            problem = dest.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            src.close()
            dest.close()
    except sqlite3.Error as exc:  # a full disk, say
        problem = str(exc)
    if problem != "ok":
        kept = f" The previous one is in {saved}." if saved else ""
        raise RestoreError(f"The restored database failed its check ({problem}).{kept}")
    events = restore_events(source.parent / EVENTS, db_path.parent / EVENTS, hashes)
    forgotten = 0 if _event_files(db_path.parent / EVENTS) else _forget_history(db_path)
    _end_team_connections(db_path)
    _forget_who_is_named(db_path)
    return {
        "version": version,
        "saved": saved,
        "damaged": damaged is not None,
        "events": events,
        "history_missing": () if forgotten else _history_missing(db_path, source, hashes),
        "history_forgotten": forgotten,
    }


def _leave_out_kept_rows(copy: sqlite3.Connection) -> None:
    """Empty the reports' kept rows in a copy just made (``reports/kept_rows.py``). The worker makes them again, and
    they'd be most of what a night adds. Overwritten with nothing, so they compress to nothing."""
    if copy.execute("SELECT 1 FROM sqlite_master WHERE name = 'kept_reports'").fetchone():
        copy.execute("PRAGMA secure_delete = ON")
        with copy:
            copy.execute("DELETE FROM kept_tables")
            copy.execute("DELETE FROM kept_reports")


def _forget_who_is_named(db_path: Path) -> None:
    """Drop what a database just restored says about which reports name whom (``reports/about.py``), and every report's
    kept rows (``reports/kept_rows.py``): they were worked out before the backup was made, and may name people removed
    since. The worker works them out again."""
    from .reports import about, kept_rows  # the reports import this module's callers

    conn = connect(db_path)
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'summary_cache'").fetchone():
            about.forget(conn)
            conn.commit()
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'kept_reports'").fetchone():
            kept_rows.forget(conn)
            conn.commit()
    finally:
        conn.close()


def _end_team_connections(db_path: Path) -> int:
    """End every connection for AI assistants that a team shares (``api/connections.py``) in a database just
    restored. A backup may hold one that has since been turned off, or that read more reports or clients than an
    administrator later left it, and its token is still out there. An administrator makes it again, which asks
    them who they are. Returns how many were ended."""
    conn = connect(db_path)
    try:
        if "purpose" not in {r[1] for r in conn.execute("PRAGMA table_info(api_tokens)")}:
            return 0  # from before there were any
        now = datetime.now(UTC).strftime(ISO)
        ended = conn.execute(
            "UPDATE api_tokens SET revoked_at = ?, revoked_by = 'restore'"
            " WHERE purpose = 'team' AND revoked_at IS NULL",
            (now,),
        ).rowcount
        if ended:
            conn.execute(
                "INSERT INTO audit_log (ts, username, action, detail) VALUES (?, 'restore', ?, ?)",
                (now, "assistant_team_connections_ended", str(ended)),
            )
        conn.commit()
        return ended
    finally:
        conn.close()


def _history_missing(db_path: Path, source: Path, hashes: dict[str, str] | None) -> tuple:
    """The months of activity history that didn't come back (``history_check.not_back``)."""
    from . import history_check  # it reads this module

    listed = hashes or _read_manifest(source.parent / EVENTS)
    conn = connect(db_path)
    try:
        return history_check.not_back(conn, listed, db_path.parent / EVENTS)
    finally:
        conn.close()


def _forget_history(db_path: Path) -> int:
    """For a backup restored without its activity history (no ``events`` folder beside it, and none in the data
    folder), forget how far each client's sign-in and audit logs were read. Otherwise the restored cursors say
    months were read that aren't there, and the next collection only reads on from the backup's time; without
    them it reads back as far as Microsoft keeps the logs. Returns how many clients had a cursor."""
    conn = connect(db_path)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'event_cursors'").fetchone():
            return 0  # from before the activity history
        clients = conn.execute("SELECT COUNT(DISTINCT tenant_id) FROM event_cursors").fetchone()[0]
        conn.execute("DELETE FROM event_cursors")
        return clients
    finally:
        conn.close()


def _save_live(db_path: Path, folder: Path) -> Path:
    """The pre-restore copy of the live database, through the backup API. Raises sqlite3.DatabaseError (but not
    OperationalError) when the database is damaged, and OSError when there's no room for the copy."""
    live = connect(db_path)
    try:
        return copy_database(live, folder / f"{PRE_RESTORE_PREFIX}{_stamp()}.db{COMPRESSED}")
    finally:
        live.close()


def inspect(source: Path, cfg=None, history: Iterable[str] | None = None) -> dict:
    """The ``check-backup`` command and the restore drill: check that a backup (``.db`` or ``.db.gz``) is a
    sound Office Sentry database without restoring it, and say what's in it. A gzipped one is unpacked next
    to itself for the check, so that folder needs room for the database. With ``cfg``, also what its
    certificate keys need (``tenant_keys.backup_note``) and whether its activity history is all there
    (``history_check.py``, which has ``history``)."""
    from . import history_check  # it reads this module

    source = Path(source)
    with _unpacked(source, source.parent) as plain:
        version = check_backup(plain, shown=source)
        conn = _read_only(plain)
        conn.row_factory = sqlite3.Row
        try:
            tenants = conn.execute("SELECT COUNT(*) FROM tenants").fetchone()[0]
            newest = conn.execute("SELECT MAX(finished_at) FROM runs").fetchone()[0]
            note = tenant_keys.backup_note(conn, cfg) if cfg else None
            found = history_check.check(conn, source, cfg, history) if cfg else None
        finally:
            conn.close()
        size = plain.stat().st_size
    return {
        "version": version,
        "tenants": tenants,
        "newest_run": newest,
        "bytes": size,
        "keys_note": note,
        "history": found,
    }
