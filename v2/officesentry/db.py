"""SQLite access and schema migrations.

Migrations are the numbered ``migrations/NNNN_*.sql`` files. Each one is applied
inside a single explicit transaction together with the ``user_version`` bump,
so a failure leaves the database at the previous version.
"""

from __future__ import annotations

import errno
import logging
import re
import sqlite3
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

log = logging.getLogger(__name__)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utcnow() -> str:
    return iso(datetime.now(UTC))


BUSY_TIMEOUT_MS = 30_000  # how long a write waits for another connection's write lock (the worker's default)
QUICK_WAIT_MS = 250  # the wait for a write a page can skip (try_write)


def connect(db_path: Path | str, busy_timeout_ms: int = BUSY_TIMEOUT_MS) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=busy_timeout_ms / 1000, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    # Zero deleted content when it costs no extra I/O (pruned snapshots, removed people);
    # tenant deletion turns it fully on (lifecycle.delete_tenant).
    conn.execute("PRAGMA secure_delete = FAST")
    return conn


def is_locked(exc: BaseException) -> bool:
    """True when SQLite refused because another connection holds the write lock ("database is locked" or
    "busy"), as opposed to any other operational error."""
    return isinstance(exc, sqlite3.OperationalError) and ("locked" in str(exc) or "busy" in str(exc))


def is_full(exc: BaseException) -> bool:
    """True when a write failed for want of room on the disk, in the database or in a file beside it."""
    if isinstance(exc, sqlite3.OperationalError):
        return "disk is full" in str(exc)
    return isinstance(exc, OSError) and exc.errno == errno.ENOSPC


def try_write(
    conn: sqlite3.Connection, sql: str, params=(), wait_ms: int = QUICK_WAIT_MS, must_fit: bool = False
) -> bool:
    """Run one write outside a transaction, waiting at most ``wait_ms`` for the write lock; False if it was
    still held, or the disk is full. For bookkeeping a page can do without this once (noting a session was
    seen, storing a row it just built): a long write elsewhere, such as a restore, a backup or an erase's
    VACUUM, then neither holds the page up nor fails it, and the next page does the bookkeeping instead.
    With ``must_fit`` a full disk raises: a lock is over in moments, but a disk can stay full for days, too long to
    give anything out without the count or the record that goes with it."""
    usual = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    conn.execute(f"PRAGMA busy_timeout = {int(wait_ms)}")
    try:
        conn.execute(sql, params)
        return True
    except sqlite3.OperationalError as exc:
        if not is_locked(exc) and (must_fit or not is_full(exc)):
            raise
        return False
    finally:
        conn.execute(f"PRAGMA busy_timeout = {int(usual)}")


BUSY_TRIES = 10  # each waits out the 30-second busy timeout first, so about 5 minutes in all
BUSY_WAIT = 2  # seconds between tries


def while_locked(conn: sqlite3.Connection, step, tries: int = BUSY_TRIES) -> None:
    """Run ``step`` (one transaction), trying again while another writer keeps the database locked. For what can't
    be done again if it isn't recorded: a finished run, an email that has gone."""
    for attempt in range(tries):
        try:
            step()
            return
        except sqlite3.OperationalError as exc:
            if not is_locked(exc) or attempt + 1 == tries:
                raise
            log.warning("The database is busy; trying again to record what was done")
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            time.sleep(BUSY_WAIT)


@contextmanager
def transaction(conn: sqlite3.Connection, immediate: bool = True) -> Iterator[sqlite3.Connection]:
    """A write transaction that takes the write lock at the start (``BEGIN IMMEDIATE``), so it waits its turn
    behind other writers. A deferred one that reads first is refused at once, with "database is locked" and no
    wait, when another connection commits before its first write; pass ``immediate=False`` only to read."""
    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:  # a full disk, say, can end it, and can leave one that didn't commit open
            conn.execute("ROLLBACK")
        raise


def _split_statements(sql: str) -> list[str]:
    statements, buf = [], ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                statements.append(buf.strip())
            buf = ""
    if buf.strip() and not all(ln.strip().startswith("--") or not ln.strip() for ln in buf.splitlines()):
        raise ValueError(f"incomplete SQL statement in migration: {buf[:80]!r}")
    return statements


def migration_files() -> list[tuple[int, Path]]:
    files = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        files.append((int(path.name.split("_", 1)[0]), path))
    # migrate() skips any file numbered at or below the database's version, so the second of two files with
    # one number would never run on a database the first reached. Refuse instead (test_migrations.py).
    if clashes := sorted(v for v, n in Counter(v for v, _ in files).items() if n > 1):
        names = ", ".join(path.name for v, path in files if v == clashes[0])
        raise RuntimeError(
            f"Two database upgrades share the number {clashes[0]:04d} ({names}). Renumber the "
            f"newer one to the next free number above {files[-1][0]:04d}."
        )
    return files


def _use_wal(conn: sqlite3.Connection) -> None:
    """Switch to WAL once. Changing the journal mode doesn't wait on the busy
    timeout, so when another process (a second gunicorn worker) is doing the
    same at that moment, retry for a while rather than fail."""
    deadline = time.monotonic() + 30
    while True:
        try:
            if conn.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                conn.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def latest_version() -> int:
    files = migration_files()
    return files[-1][0] if files else 0


# The Office Sentry release that last started on the database, so a pre-upgrade copy can say which release to go
# back to with it. Databases from before 2.0.0 don't have it.
APP_VERSION_KEY = "app.version"


def stored_app_version(conn: sqlite3.Connection) -> str | None:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (APP_VERSION_KEY,)).fetchone()
    except sqlite3.OperationalError:  # no settings table yet
        return None
    return row[0] if row else None


def _record_app_version(conn: sqlite3.Connection) -> None:
    from . import __version__

    if stored_app_version(conn) == __version__:
        return
    try:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (APP_VERSION_KEY, __version__),
        )
    except sqlite3.OperationalError:  # no settings table yet, or busy: never stop a start over a label
        pass


def _backup_before_upgrade(conn: sqlite3.Connection, current: int, reuse: bool = True, token: str = "") -> Path | None:
    """Copy a database that already has a schema before upgrading it (``backups/pre-upgrade-*.db``),
    so a bad release can be rolled back. A failed copy, or too little disk for one, stops the upgrade.

    Called before the first migration takes the write lock, so a large copy doesn't stop the portal and the
    worker; anything they write while it runs is in the database but not in the copy."""
    from . import backups

    db_file = backups.database_file(conn)
    if db_file is None:
        return None
    try:
        return backups.before_upgrade(db_file, current, latest_version(), stored_app_version(conn), reuse, token)
    except (OSError, sqlite3.Error) as exc:
        raise RuntimeError(
            f"Couldn't back up the database before upgrading it, so it wasn't upgraded: {exc}. "
            "Free some disk space (or fix the backups folder's permissions) and start again."
        ) from exc


class DatabaseTooNew(RuntimeError):
    """The database was upgraded by a newer Office Sentry than this one (usually after going back a version)."""


def _too_new_message(conn: sqlite3.Connection, current: int, latest: int) -> str:
    """Say how to go back: restore the newest ``pre-upgrade-*`` copy this version can open."""
    from . import backups

    db_file = backups.database_file(conn)
    folder = db_file.parent / "backups" if db_file else None
    fits = []
    for path in folder.glob(f"{backups.PRE_UPGRADE_PREFIX}v*-to-v*.db") if folder and folder.is_dir() else ():
        if (m := re.fullmatch(rf"{backups.PRE_UPGRADE_PREFIX}v(\d+)-to-v\d+-(.+)\.db", path.name)) and int(
            m[1]
        ) <= latest:
            fits.append((m[2], path))
    if fits:
        how = f"run `python -m officesentry restore {max(fits)[1]}`"
    elif folder:
        how = (
            f"restore the {backups.PRE_UPGRADE_PREFIX}*.db copy from {folder} (or another backup from before "
            "the upgrade) with `python -m officesentry restore <file>`"
        )
    else:
        how = (
            f"restore the {backups.PRE_UPGRADE_PREFIX}*.db copy taken before the upgrade with "
            "`python -m officesentry restore <file>`"
        )
    newer = f"Office Sentry {stored}" if (stored := stored_app_version(conn)) else "a newer version of Office Sentry"
    return (
        f"This database was upgraded by {newer} (database version {current}; this "
        f"version knows up to {latest}), so this version won't start on it. Either go back to the newer "
        f"version, or to stay on this one: stop the portal and the worker, {how}, then start them again. "
        'Anything collected since the upgrade is lost. DEPLOY.md, "Rolling back an update", has the steps.'
    )


def upgrade(conn: sqlite3.Connection, token: str = "") -> tuple[int, int, Path | None]:
    """``migrate`` with nothing else running (the ``upgrade-database`` command): it always makes its own copy, with
    ``token`` in its name. Returns the version before, the version now, and the copy, or None when there was
    nothing to upgrade."""
    before, copy = schema_version(conn), None
    if 0 < before < latest_version():
        copy = _backup_before_upgrade(conn, before, reuse=False, token=token)
    return before, migrate(conn, backup=copy is None), copy


def migrate(conn: sqlite3.Connection, backup: bool = True) -> int:
    """Apply pending migrations. Returns the resulting schema version.

    A database that already has a schema is copied to ``backups/`` next to it
    first (see ``backups.before_upgrade``), before the write lock is taken. A
    database a newer release upgraded is refused (``DatabaseTooNew``) rather
    than run with code that doesn't know its schema. ``backup`` is false when the caller has just made the copy.

    Safe to call from several processes at once (gunicorn workers, the
    worker): each migration re-reads ``user_version`` inside its write
    transaction, so one another process already applied is skipped.
    """
    current = schema_version(conn)
    if current > latest_version():
        raise DatabaseTooNew(_too_new_message(conn, current, latest_version()))
    _use_wal(conn)
    if backup and current and any(version > current for version, _ in migration_files()):
        _backup_before_upgrade(conn, current)  # a new database (version 0) has nothing to lose
    for version, path in migration_files():
        if version <= current:
            continue
        with transaction(conn, immediate=True):
            current = schema_version(conn)
            if version <= current:
                continue  # applied by another process since we looked
            for stmt in _split_statements(path.read_text(encoding="utf-8")):
                conn.execute(stmt)
            conn.execute(f"PRAGMA user_version = {int(version)}")
        current = version
    _record_app_version(conn)
    return current


def _request_ip() -> str | None:
    """The portal visitor's address when called during a web request, else None (CLI, worker).

    Never on the public demo (``web/public_demo.py``): every visitor there is a stranger, and pages and
    downloads they open are still audited, but without keeping where they came from."""
    try:
        from flask import g, has_request_context, request
    except ImportError:  # pragma: no cover
        return None
    if not has_request_context() or g.get("public_demo"):
        return None
    return (request.remote_addr or "")[:64] or None


def audit(
    conn: sqlite3.Connection, username: str | None, action: str, tenant_id: int | None = None, detail: str = ""
) -> None:
    conn.execute(
        "INSERT INTO audit_log (ts, username, action, tenant_id, detail, ip) VALUES (?, ?, ?, ?, ?, ?)",
        (utcnow(), username, action, tenant_id, detail, _request_ip()),
    )


# Sign-in noise: kept for AUDIT_NOISE_DAYS, then pruned by the worker. Everything else is kept.
AUDIT_NOISE = (
    "login_failed",
    "login_failed_unknown",
    "login_throttled",
    "login_code_failed",
    "two_step_setup_failed",
    "consent_link_refused",
    "csrf_failed",
    "api_token_refused",
    "share_link_refused",
)
AUDIT_NOISE_DAYS = 90
COUNTED_WINDOW_MINUTES = 60


def audit_counted(
    conn: sqlite3.Connection, action: str, ip: str, username: str | None = None, detail: str = ""
) -> None:
    """Record repeated events (failed sign-ins with unknown names, throttled attempts, refused pages) as one
    row per address, name and hour with a count, so they can't flood the log or store what strangers typed.
    ``detail`` says what the latest one was (a route, say); the row keeps the count and the latest detail."""
    since = (datetime.now(UTC) - timedelta(minutes=COUNTED_WINDOW_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = conn.execute(
        "SELECT id, detail FROM audit_log WHERE action = ? AND ip = ? AND username IS ? AND ts >= ?"
        " ORDER BY id DESC LIMIT 1",
        (action, ip, username, since),
    ).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO audit_log (ts, username, action, detail, ip) VALUES (?, ?, ?, ?, ?)",
            (utcnow(), username, action, _counted_detail(1, detail), ip),
        )
        return
    count = int((row["detail"] or "1").split(" ", 1)[0] or 1) + 1
    conn.execute("UPDATE audit_log SET detail = ? WHERE id = ?", (_counted_detail(count, detail), row["id"]))


def _counted_detail(count: int, detail: str) -> str:
    text = f"{count} attempt{'' if count == 1 else 's'}"
    return f"{text}, last {detail[:200]}" if detail else text


def prune_audit(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """Drop sign-in noise older than AUDIT_NOISE_DAYS. Who changed what is kept for good."""
    cutoff = ((now or datetime.now(UTC)) - timedelta(days=AUDIT_NOISE_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return conn.execute(
        f"DELETE FROM audit_log WHERE ts < ? AND action IN ({','.join('?' * len(AUDIT_NOISE))})", (cutoff, *AUDIT_NOISE)
    ).rowcount
