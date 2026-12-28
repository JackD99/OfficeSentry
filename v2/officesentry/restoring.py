"""Restoring a backup from Settings > Backups: the worker does it, and everyone sees how far it is.

An Administrator asks (``ask``), after the worker looked into the copy (``look``). The request, the progress and the
outcome are a file, ``<data folder>/restore.json``, not database rows, since the database is what's replaced:

1. The worker's main loop sees the request, closes Office Sentry (``gate.RESTORE``), lets the work under way finish
   and starts over (``worker.run_worker``). Its next start does the restore before anything else runs (``at_start``).
2. The copy has to be one the worker made: in its own record, and byte for byte what it recorded. It's unpacked to
   one side, checked, upgraded to this version, and changed by what mustn't go back in time (``carry_over``).
3. A safety copy of today's database is made, and kept for ``KEEP_SAFETY``: it's what undoing a restore restores.
4. The copy goes in through SQLite's backup API, in one transaction. Until that commits, today's data is untouched.
5. The worker starts over once more, on the restored database, and opens Office Sentry again, with nothing going out
   until someone has looked things over (``gate.HOLD``, Settings > Backups > Restored).

A worker that dies part way finds out at its next start: the copy carries the restore's id (``DONE_KEY``), so a
database that has it was replaced, and one that hasn't wasn't touched.

The updater looks at the same file before it updates (``busy``), and a restore won't start during an update.
"""

from __future__ import annotations

import json
import logging
import secrets
import shutil
import sqlite3
import tempfile
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

from cryptography.fernet import InvalidToken

from . import (
    backup_copies,
    backup_signing,
    backups,
    carry_over,
    cloud_backups,
    gate,
    history_check,
    own_schema,
    plainfile,
    reset_access,
    s3,
    tasks,
    tenant_keys,
    updates,
)
from .auditlog import older
from .carry_over import BROKE_IN, LOST, UNDO
from .db import audit, connect, migrate, transaction
from .schedule import iso
from .text import plural

log = logging.getLogger(__name__)

FILE = "restore.json"
ASKED, RUNNING, DONE, FAILED = "asked", "running", "done", "failed"
STEPS = (
    ("check", "Check the copy"),
    ("upgrade", "Upgrade it to this version"),
    ("safety", "Make a safety copy of today's data"),
    ("swap", "Put the copy in place"),
    ("start", "Start again"),
)
BEAT_EVERY = 15  # seconds between the times written in the file while it's going
STALE = timedelta(minutes=5)  # with no beat for this long, whoever was doing it is gone
WAITS = timedelta(minutes=15)  # a request the worker hasn't taken up by then isn't carried out later by surprise
KEEP_SAFETY = timedelta(days=30)
DONE_KEY = "restore.id"  # in the restored database's settings
LOOK = "restore_look"
LOOK_COUNTS = timedelta(hours=1)
WORK = ".restore-"


class Problem(Exception):
    """Why it can't be restored, in words for people."""


# -- The file ------------------------------------------------------------------------------------------------------


def read(data_dir: Path) -> dict:
    try:
        found = json.loads(plainfile.read(Path(data_dir) / FILE))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) and isinstance(found.get("id"), str) else {}


_writing = threading.Lock()


def _write(data_dir: Path, **changes) -> dict:
    with _writing:
        found = {**read(data_dir), **changes, "beat": iso(datetime.now(UTC))}
        plainfile.replace(Path(data_dir) / FILE, json.dumps(found, indent=1))
        return found


def _since(stamp) -> timedelta:
    try:
        return datetime.now(UTC) - datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return timedelta.max


def waiting(data_dir: Path) -> bool:
    """Whether a restore was asked for, and the worker should take it up."""
    found = read(data_dir)
    return found.get("state") == ASKED and _since(found.get("asked_at")) < WAITS


def busy(data_dir: Path) -> bool:
    """Whether a restore is waiting or going on. What looks at this first writes what it is about to do."""
    found = read(data_dir)
    return waiting(data_dir) or found.get("state") == RUNNING and _since(found.get("beat")) < STALE


def updating(data_dir: Path) -> bool:
    state = updates.status(data_dir)
    return bool(state.running_job or updates.waiting(data_dir, state))


def ask(cfg, name: str, why: str, by: str, bring_back=(), way_in: str = "", new_server: dict | None = None) -> str:
    """Ask the worker for a restore. ``way_in`` is the SHA-256 of what the browser it's asked from keeps, for when
    nobody's password works afterwards (``web.restore_pages.restoring_now``). ``new_server`` is which copy in the
    storage, for one with nothing of its own yet (``new_server.py``). Raises ``Problem`` when it can't be now."""
    if busy(cfg.data_dir):
        raise Problem("A restore is already under way.")
    was = _as_it_is(cfg)
    ident = secrets.token_hex(8)
    asked = {
        "id": ident,
        "state": ASKED,
        "name": name,
        "why": why,
        "by": by,
        "bring_back": sorted(bring_back),
        "way_in": way_in,
        **({"new_server": new_server} if new_server else {}),
    }
    plainfile.replace(cfg.data_dir / FILE, json.dumps({**asked, "asked_at": iso(datetime.now(UTC))}, indent=1))
    if updating(cfg.data_dir):  # looked at after writing ours, as the updater does the other way round
        _put_back(cfg, was)
        raise Problem("Office Sentry is being updated. Try again when that's finished.")
    return ident


def _as_it_is(cfg) -> str | None:
    try:
        return plainfile.read(cfg.data_dir / FILE)
    except (OSError, ValueError):
        return None


def _put_back(cfg, was: str | None) -> None:
    if was is None:
        (cfg.data_dir / FILE).unlink(missing_ok=True)
    else:
        plainfile.replace(cfg.data_dir / FILE, was)


# -- Which copy ----------------------------------------------------------------------------------------------------


def _facts(record: dict | None, name: str) -> tuple[dict | None, dict | None, bool]:
    """What the worker's own record says of ``name``: the copy on this server, the one in the cloud, and whether it's
    a safety copy."""
    record = record or {}
    here = next((c for c in record.get("copies") or [] if c["name"] == name), None)
    safety = next((c for c in record.get("safety") or [] if c["name"] == name), None)
    there = next((c for c in backup_copies.in_cloud(cloud_backups.state(record)) if c["name"] == name), None)
    return here or safety, there, safety is not None


@contextmanager
def _opened(cfg, conn, vault, name: str, work: Path, progress) -> Iterator[tuple[Path, dict, Path]]:
    """The copy ``name``, unpacked in ``work``: its database, what's recorded of it, and the folder its activity
    history is in."""
    here, there, _ = _facts(backup_copies.record(cfg), name)
    if here is None and there is None:
        raise Problem("That copy isn't in the worker's list any more. Choose another.")
    path, facts = backup_copies.folder(cfg) / name, here
    if here is None or not backup_signing.matches(path, here):
        if there is None:
            raise Problem("That copy was changed, or is gone, since it was made. Choose another.")
        d = cloud_backups.destination(conn)
        if d is None:
            raise Problem("That copy is in cloud storage that isn't connected any more. Connect it again first.")
        backups.check_space(work, there["file"]["bytes"], compress=False)
        store = cloud_backups.bucket(d, vault)
        path = cloud_backups.fetch(store, there, cloud_backups.openers(cfg), work, progress)
        facts = there  # what came with it is checked against the cloud copy's own list, not this server's
    # Unpacked, upgraded (which keeps a copy of its own) and, for a restore, a safety copy of today's beside them.
    size = max(facts.get("db_bytes") or 0, backups.database_bytes(conn))
    backups.check_space(work, 3 * size, compress=False)
    with backups._unpacked(path, work) as plain:
        yield plain, facts, path.parent


def _history(cfg, facts: dict, folder: Path) -> dict[str, str] | None:
    """What each activity history file beside the copy should be: a cloud copy's own list, or the worker's
    signature on the ones here."""
    if facts.get("events") and isinstance(facts["events"], list):
        return {e["rel"]: e["plain_sha256"] for e in facts["events"]}
    return backup_copies.signed_events(folder / facts["name"], cfg)


def _not_back(cfg, plain: Path, facts: dict, folder: Path, *also: Path) -> str:
    """The months of activity history that the restored database (``plain``) has no files for on this server, or in
    ``also``, in words, or ""."""
    listed = _history(cfg, facts, folder) or backups._read_manifest(folder / backups.EVENTS)
    with closing(connect(plain)) as conn:
        return history_check.named(history_check.not_back(conn, listed, cfg.data_dir / backups.EVENTS, *also))


# -- Getting it ready ----------------------------------------------------------------------------------------------


def _ready(cfg, vault, plain: Path, asked: carry_over.Asked, made_at: str, ident: str | None) -> dict:
    """Upgrade the unpacked copy and change it by ``carry_over``, so that it only has to be put in place. Returns
    what there is to say about it. Raises ``Problem`` when it couldn't be used."""
    with closing(connect(plain)) as copy, closing(connect(cfg.db_path)) as live:
        copy.execute("PRAGMA secure_delete = ON")
        try:
            with transaction(copy):
                own_schema.keep_only_ours(copy)
        except own_schema.Altered as exc:
            raise Problem(f"{exc} Choose another copy, from before that.") from exc
        migrate(copy)
        copy.row_factory = sqlite3.Row
        with carry_over.beside(copy, cfg.db_path):
            said = {
                "clients": copy.execute("SELECT COUNT(*) FROM main.tenants").fetchone()[0],
                "deleted": carry_over.deleted_since(copy),
                "lost": carry_over.losses(copy, made_at),
            }
            try:
                if ident is None and asked.why == LOST:  # only looking, and nobody has said why yet
                    with carry_over.tried(copy, replace(asked, why=BROKE_IN)):
                        said["regained_broke_in"] = carry_over.regained(copy, live)
                done = carry_over.carry(copy, asked)
            except LookupError as exc:
                raise Problem("Whoever asked for this isn't an Administrator who can sign in any more.") from exc
            said["emailed"] = carry_over.emailed_again(copy)
            said["history"] = carry_over.history_left_out(copy)
        longer = carry_over.keep_longer(copy, cfg, carry_over.kept_for(live, cfg))
        said["kept_longer"], said["was_shorter"] = longer.than_copy, longer.than_today
        _keys_fit(copy, vault)
        said["disabled"], said["resets"] = done.disabled, asked.resets
        said["regained"], said["came_back"] = carry_over.regained(copy, live), carry_over.came_back(copy, live)
        if asked.resets:
            reset_access.reset_every_sign_in(copy, asked.by, way_in=done.asked_by)
        tenant_keys.seal_everything(copy, vault)
        _certificates_fit(copy, live, vault)
        if copy.execute("PRAGMA foreign_key_check").fetchone():
            raise Problem("The copy doesn't fit together after the upgrade, so it can't be used. Choose another.")
        if ident:
            _sign_off(copy, asked, made_at, ident)
        copy.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if (problem := copy.execute("PRAGMA quick_check").fetchone()[0]) != "ok":
            raise Problem(f"The copy is damaged ({problem}). Choose another.")
        return said


def _asked(conn, why: str, by: str, facts: dict, bring_back=()) -> carry_over.Asked:
    """What was asked, with what the worker's own record says of the copy: undoing one whose safety copy isn't known
    to be free of an intruder resets every sign-in again. So does one made before every sign-in was last reset."""
    reset_since = conn.execute(
        "SELECT 1 FROM audit_log WHERE action = 'every_sign_in_reset' AND ts > ?", (facts["made_at"],)
    ).fetchone()
    over_break_in = why == UNDO and (facts.get("why") not in (LOST, UNDO) or reset_since is not None)
    return carry_over.Asked(why, by, tuple(bring_back), over_break_in)


def _sign_off(copy, asked: carry_over.Asked, made_at: str, ident: str, where: str = "") -> None:
    with transaction(copy):
        backup_copies.store_setting(copy, DONE_KEY, ident)
        older.start_again(copy)
        backup_copies.store_setting(copy, tenant_keys.WIPE_SETTING, "1")  # what's replaced is still in the log
        why = {BROKE_IN: ", because someone broke in", UNDO: ", undoing a restore"}.get(asked.why, "")
        reset = f". {reset_access.WITH_RESTORE}" if asked.resets else ""
        audit(copy, asked.by, "backup_restored", detail=f"The copy from {made_at}{where}{why}{reset}")


def _keys_fit(copy, vault) -> None:
    """The copy's stored passwords open with this server's ``secrets.json``. When none does, the keys were changed
    after it was made, and restored it would leave mail, tickets and two-step sign-in broken."""
    from .__main__ import ENCRYPTED_COLUMNS, ENCRYPTED_SETTINGS

    values = []
    for table, _, column in ENCRYPTED_COLUMNS:
        values += [r[0] for r in copy.execute(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL")]
    marks = ",".join("?" * len(ENCRYPTED_SETTINGS))
    values += [r[0] for r in copy.execute(f"SELECT value FROM settings WHERE key IN ({marks})", ENCRYPTED_SETTINGS)]
    values = [v for v in values if v and not tenant_keys.is_sealed(v)]
    if values and not any(_opens(vault, v) for v in values):
        raise Problem(
            "This copy's stored passwords were saved with keys this server no longer has: they were changed after it "
            'was made. It can be restored on the server, with the secrets.json from its time: DEPLOY.md, "Restoring '
            'a backup".'
        )


def _opens(vault, value: str) -> bool:
    try:
        vault.decrypt(value)
    except (InvalidToken, ValueError):
        return False
    return True


def _certificates_fit(copy, live, vault) -> None:
    """Nearly every certificate is today's, so this is about one that only the copy has."""
    if vault.tenant_keys is None:
        return
    for key in tenant_keys.missing(copy, vault.tenant_keys):
        if key not in tenant_keys.missing(live, vault.tenant_keys):
            # An app deleted here since, whose key was dropped too. Its client chooses another one.
            for c, column, _ in list(tenant_keys._stored(copy)):
                if tenant_keys.is_sealed(c[column]) and tenant_keys.sealed_to(c[column]) == key:
                    copy.execute("DELETE FROM app_connections WHERE id = ?", (c["id"],))
    if tenant_keys.counts(copy)["with_portal"] > tenant_keys.counts(live)["with_portal"]:
        raise Problem("A certificate in this copy can't be opened with this server's keys, so it can't be used.")


# -- Looking into a copy first -------------------------------------------------------------------------------------


@tasks.handler(LOOK)
def _look(ctx) -> dict:
    """Everything a restore does before it changes anything, to say what it would do."""
    try:
        with _work_folder(ctx.cfg) as work:
            ctx.progress("Opening the copy")
            opened = _opened(ctx.cfg, ctx.conn, ctx.vault, ctx.payload["name"], work, ctx.progress)
            with opened as (plain, facts, folder):
                version = backups.check_backup(plain)
                ctx.progress("Trying the restore to one side")
                asked = _asked(ctx.conn, ctx.payload["why"], ctx.task["requested_by"], facts)
                said = _ready(ctx.cfg, ctx.vault, plain, asked, facts["made_at"], None)
                said.pop("history")
                said["history_missing"] = _not_back(ctx.cfg, plain, facts, folder, folder / backups.EVENTS)
            return {**said, "version": version, "at": iso(datetime.now(UTC))}
    except (Problem, backups.RestoreError, cloud_backups.CloudError, s3.StorageError) as exc:
        raise tasks.TaskFailed(str(exc)) from exc
    except OSError as exc:
        raise tasks.TaskFailed(f"The copy couldn't be opened: {exc.strerror or exc}.") from exc


def look_key(name: str) -> str:
    return f"{LOOK}:{name}"


def look_into(conn, name: str, why: str, user: str) -> int:
    priority = tasks.PRIORITY_WAITING
    return tasks.enqueue(
        conn, LOOK, key=look_key(name), payload={"name": name, "why": why}, priority=priority, user=user
    )


@contextmanager
def _work_folder(cfg) -> Iterator[Path]:
    home = backup_copies.folder(cfg)
    plainfile.folder(home)
    with tempfile.TemporaryDirectory(prefix=WORK, dir=home) as work:
        yield Path(work)


def clear_work(cfg) -> None:
    """Remove the working folders of a worker that stopped part way."""
    for left in backup_copies.folder(cfg).glob(f"{WORK}*"):
        if left.is_dir() and not left.is_symlink():
            shutil.rmtree(left, ignore_errors=True)


# -- Doing it ------------------------------------------------------------------------------------------------------


def close(cfg) -> None:
    """The worker takes up the request: nobody gets in and nothing new starts."""
    found = _write(cfg.data_dir, state=RUNNING, step="", started_at=iso(datetime.now(UTC)))
    gate.close(cfg.data_dir, gate.RESTORE, str(found.get("by") or "?"))


def still_going(cfg) -> None:
    """While the worker waits for a collection to finish."""
    _write(cfg.data_dir)


def at_start(conn, cfg, vault) -> bool:
    """As the worker starts, before anything else runs. Does the restore that's waiting, or finishes one: True when
    the database was replaced, and the worker has to start over on it."""
    clear_work(cfg)
    found = read(cfg.data_dir)
    state = found.get("state")
    if state == ASKED:
        if not waiting(cfg.data_dir):
            _failed(conn, cfg, found, "The worker wasn't running, so it wasn't started. Nothing was changed.")
            return False
        close(cfg)
    elif state != RUNNING:
        gate.lift(cfg.data_dir, gate.RESTORE)  # left by one that ended as the worker was stopped
        with suppress(backup_signing.SigningKeyError, OSError):  # one on the command line may have brought clients back
            _history_thats_back(conn, cfg)
        return False
    elif backup_copies._setting(conn, DONE_KEY) == found["id"]:
        _finished(conn, cfg, found)
        return False
    elif found.get("step"):
        _failed(conn, cfg, found, "The worker stopped part way. Nothing was changed: try again.")
        return False
    return _restore(conn, cfg, vault, read(cfg.data_dir))


def _restore(conn, cfg, vault, found: dict) -> bool:
    def step(key: str) -> None:
        log.info("Restore: %s", dict(STEPS)[key].lower())
        _write(cfg.data_dir, step=key)

    try:
        if found.get("new_server"):
            from . import new_server  # it needs this module

            with _beating(cfg), _work_folder(cfg) as work:
                _not_updating(cfg)
                new_server.put_in_place(conn, cfg, vault, found, work, step, partial(_write, cfg.data_dir))
            _write(cfg.data_dir, step="start")
            return True
        why, name = found.get("why"), str(found.get("name"))
        if why not in carry_over.REASONS:
            raise Problem("It doesn't say why, so it wasn't started.")
        by, bring_back = str(found.get("by")), [i for i in found["bring_back"] if type(i) is int]
        _not_updating(cfg)
        with _beating(cfg), _work_folder(cfg) as work:
            step("check")
            with _opened(cfg, conn, vault, name, work, log.info) as (plain, facts, folder):
                backups.check_backup(plain)
                asked = _asked(conn, why, by, facts, bring_back)
                step("upgrade")
                said = _ready(cfg, vault, plain, asked, facts["made_at"], found["id"])
                step("safety")
                safety = _safety_copy(conn, cfg, facts["made_at"], why, said.pop("history"))
                _write(cfg.data_dir, made_at=facts["made_at"], safety=safety, said=said, reset=asked.resets)
                # Months of activity history that aren't here any more. Those that are stay: they only grow.
                backups.restore_events(
                    folder / backups.EVENTS, cfg.data_dir / backups.EVENTS, _history(cfg, facts, folder)
                )
                said["history_missing"] = _not_back(cfg, plain, facts, folder)
                _write(cfg.data_dir, said=said)
                step("swap")
                if not gate.holding(cfg.data_dir):  # an earlier restore's, still to be looked over, stays its own
                    gate.hold(cfg.data_dir, asked.by, found["id"])
                _swap(conn, plain)
    except (Problem, backups.RestoreError, cloud_backups.CloudError, s3.StorageError) as exc:
        problem = str(exc)
    except OSError as exc:
        problem = f"It stopped at a problem with this server's disk: {exc.strerror or exc}."
    except Exception as exc:
        log.exception("Restoring a backup failed")
        problem = f"It stopped at an error the worker's log has in full ({type(exc).__name__})."
    else:
        _write(cfg.data_dir, step="start")
        return True
    _failed(conn, cfg, found, f"{problem} Nothing was changed.")
    return False


def _not_updating(cfg) -> None:
    if updating(cfg.data_dir):
        raise Problem("Office Sentry is being updated. Try again when that's finished.")


def _swap(conn, plain: Path) -> None:
    """In one transaction: whoever reads meanwhile sees all of the old database or all of the new one."""
    with closing(backups._read_only(plain)) as src:
        src.backup(conn)
    with suppress(sqlite3.OperationalError):  # busy: the worker empties the log every minute until it's done
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


@contextmanager
def _beating(cfg):
    """Say that the worker is alive while this takes its time, in the file and as its heartbeat."""
    from .worker import beat

    stop = threading.Event()

    def loop():
        while not stop.wait(BEAT_EVERY):
            with suppress(OSError):
                _write(cfg.data_dir)
            with suppress(sqlite3.Error), closing(connect(cfg.db_path, 2000)) as conn:
                beat(conn)

    thread = threading.Thread(target=loop, name="restore-beat", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def _failed(conn, cfg, found: dict, problem: str) -> None:
    log.error("The restore failed: %s", problem)
    _write(cfg.data_dir, state=FAILED, error=problem, finished_at=iso(datetime.now(UTC)))
    audit(conn, str(found.get("by") or "?"), "backup_restore_failed", detail=problem[:500])
    with suppress(backup_signing.SigningKeyError, OSError):
        _history_thats_back(conn, cfg)
    gate.let_go(cfg.data_dir, str(found.get("id")))  # nothing was restored, so there's nothing to look over
    gate.lift(cfg.data_dir, gate.RESTORE)


def _finished(conn, cfg, found: dict) -> None:
    gate.hold(cfg.data_dir, str(found.get("by")), found["id"])  # there already, unless somebody deleted the file
    with suppress(backup_signing.SigningKeyError, OSError):  # said on the Backups page
        _history_thats_back(conn, cfg)
        backup_copies.look(conn, cfg)  # the safety copy is there to undo it with, before anyone's in
    tasks.enqueue(conn, SIGN_INS, key=SIGN_INS, priority=tasks.PRIORITY_WAITING)
    _write(cfg.data_dir, state=DONE, finished_at=iso(datetime.now(UTC)))
    gate.lift(cfg.data_dir, gate.RESTORE)
    log.info("The backup from %s is restored", found.get("made_at"))


def clear(cfg) -> None:
    """After a restore on the server's command line, which makes any of these pointless."""
    (cfg.data_dir / FILE).unlink(missing_ok=True)
    gate.lift(cfg.data_dir, gate.RESTORE)


# -- The safety copy -----------------------------------------------------------------------------------------------


def _safety_copy(conn, cfg, restored: str, why: str, history: list[int]) -> str:
    """A copy of today's database, in the worker's record so that undoing is as careful as restoring. Its name.
    ``history`` has the activity history keys of the clients that only it has (``backup_copies.kept_history``)."""

    def keep(found: dict) -> None:
        safety = found.setdefault("safety", [])
        if why == BROKE_IN:  # whoever broke in may have been there when the earlier ones were made
            for c in safety:
                c["why"] = BROKE_IN
        safety.append(facts)

    home, now, made = backup_copies.folder(cfg), datetime.now(UTC), {}
    dest = home / f"{backups.PRE_RESTORE_PREFIX}{backups._stamp()}.db{backups.COMPRESSED}"
    backups.copy_database(conn, dest, made)
    facts = {
        **backup_copies._facts(conn, dest, now, made),
        "until": iso(now + KEEP_SAFETY),
        "restored": restored,
        "why": why,
        "history": history,
    }
    backup_copies.update(conn, cfg, keep)
    return dest.name


def _history_thats_back(conn, cfg) -> None:
    """Clients the database has now, after a restore or one that failed, aren't left out by any: deleting one on purpose
    deletes its history at once."""
    here = {r[0] for r in conn.execute("SELECT id FROM event_tenants")}

    def keep(found: dict) -> None:
        for c in found.get("safety") or []:
            c["history"] = [k for k in c.get("history") or [] if k not in here]

    left = backup_copies.left_out(conn)
    if left.keys() & here:
        text = json.dumps({k: until for k, until in left.items() if k not in here})
        backup_copies.store_setting(conn, backup_copies.LEFT_OUT, text)
    safety = (backup_copies.record(cfg) or {}).get("safety") or []
    if any(here & set(c.get("history") or []) for c in safety):
        backup_copies.update(conn, cfg, keep)


# -- Afterwards ----------------------------------------------------------------------------------------------------

SIGN_INS = "restore_sign_ins"


@tasks.handler(SIGN_INS)
def _sign_ins(ctx) -> dict:
    """Try the sign-in to each client once, for the list to look over."""
    from . import connection_check, store

    rows = ctx.conn.execute(
        "SELECT * FROM tenants WHERE enabled = 1 AND archived_at IS NULL AND connection_id IS NOT NULL"
        " AND consented_at IS NOT NULL ORDER BY name COLLATE NOCASE"
    ).fetchall()
    failed = []
    for n, tenant in enumerate(rows, 1):
        ctx.progress(f"{n} of {plural(len(rows), 'client')}")
        app = store.get_connection(ctx.conn, tenant["connection_id"])
        try:
            key = tenant_keys.private_key(ctx.vault, app)
            result = connection_check.check(
                tenant["tenant_ref"], app["client_id"], key, app["thumbprint"], tenant["cloud"]
            )
            ok, problem = result.ok, result.title
        except (tenant_keys.TenantKeyError, InvalidToken):
            ok, problem = False, "Its app's certificate can't be opened."
        if not ok:
            failed.append({"id": tenant["id"], "name": tenant["name"], "problem": problem})
    return {"tried": len(rows), "failed": failed}
