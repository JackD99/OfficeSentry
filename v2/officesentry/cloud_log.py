"""A copy of the activity log outside the server (Settings > Backups, "Copy of the activity log"), in the storage that
cloud backups go to. Off until an Administrator turns it on.

Whoever takes over the server can change its activity log. What the worker has already sent they can't: each file is
locked for ``LOCKED`` where the storage can do that. They can stop new entries, or have false ones sent, from then on.

* **When.** Once a minute, if there's anything new. A lockdown doesn't stop it. New storage waits a day, as backups do
  (``cloud_backups.reader``).
* **What.** ``COLUMNS`` and nothing else, with anything that looks like a secret taken out of the detail
  (``secret_text.without_secrets``). An entry that counts (refused sign-ins, say) goes when it's written, and once more
  when its hour is over.
* **Nobody stops it quietly.** Whoever can write to the database can put anything in it. So an entry is read whatever is
  in its columns, and cut to a length (``_row``). A number the log would never reach by itself doesn't move the place
  the copy has got to: SQLite numbers what comes after the highest possible one at random (``_next``). A task that
  isn't running doesn't keep the next one waiting (``_queue``). And anything unforeseen is told at once (``_broke``).
* **Who can read it.** The holder of the recovery key alone. The worker can't open a file it has sent.
* **Gaps show.** A file has its number in its *chain*, the hash of the file before it and the numbers of its entries,
  all signed by the worker (``backup_signing.LOG``). ``cloud_log_reader.py`` reads them back and says what's missing.
* **A new chain** starts, and everything since the copy was turned on goes again, when what was sent isn't in the log
  as it was, or an entry turned up among those already sent (``_changed``). That's so after a restore on the command
  line, and when somebody changed the log, so every Administrator is told. Within ``CHAIN_EVERY`` of the last one only
  what's new goes, and the rest later. New storage starts one too.
* **How far it got** is in the worker's own record (``backup_copies.py``), which the portal can't write. The setting
  only asks for it: the worker notices it going on or off, tells every Administrator, and sends what's left before it
  stops.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import sqlite3
import threading
from datetime import UTC, datetime, timedelta

import pyrage

from . import backup_copies, backup_signing, cloud_backups, portal_alerts, s3, schedule, tasks
from .db import AUDIT_NOISE_DAYS, transaction
from .schedule import iso
from .secret_text import without_secrets
from .text import readable

log = logging.getLogger(__name__)

SETTING = cloud_backups.LOG_ON
TASK = "cloud_log"
KIND = "officesentry activity log 1"
COLUMNS = ("id", "time", "user", "action", "client", "address", "detail")
LOCKED = timedelta(days=90)
KEPT = timedelta(days=366)
# How far back a new chain goes. Entries that only count are deleted after ``AUDIT_NOISE_DAYS``: any further, and those
# would look like entries somebody took out.
AGAIN = timedelta(days=AUDIT_NOISE_DAYS - 1)
COUNTED = re.compile(
    r"\d+ (?:attempt|open|request)s?\b"
)  # an entry whose count goes up for an hour (``db.audit_counted``)
COUNTING = timedelta(minutes=61)
LOOK_EVERY = timedelta(days=1)
CHAIN_EVERY = timedelta(hours=1)  # everything goes again at most this often
MARGIN = timedelta(minutes=1)  # an entry can wait this long to be written, so its time is a little before
JUMP = 1_000_000  # from one entry to the next: further, and somebody else chose the number
FAR = 20_000  # entries with such numbers that are copied
UNREADABLE = "couldn't be read"  # as an entry's action, when the database is damaged there
DAMAGED = (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)
ENTRIES = 5_000  # in a file
CHARACTERS = 4_000_000  # and no more than about this many
LENGTHS = {"ts": 40, "username": 256, "action": 128, "ip": 128, "detail": 20_000}  # bytes
NAME = 256
TIME = re.compile(r"[0-9]{4}(-[0-9]{2}){2}T[0-9]{2}(:[0-9]{2}){2}Z")
FILES = 10  # sent in one go; the rest go a minute later
FILE_LIMIT = 48 * 2**20
DELETED_AT_ONCE = 5_000
CHAINS = 1_000
FILE = re.compile(rf"({cloud_backups.FOLDER.pattern})/log/([0-9a-f]{{16}})/([0-9]{{8}})\.age")


def wanted(conn, settings: str = "settings") -> bool:
    row = conn.execute(f"SELECT value FROM {settings} WHERE key = ?", (SETTING,)).fetchone()
    return bool(row) and row[0] == "1"


def switch(conn, on: bool) -> None:
    backup_copies.store_setting(conn, SETTING, "1" if on else "0")


_running = threading.Lock()


# -- What the worker notices ---------------------------------------------------------------------------------------


def notice(conn, cfg, now: datetime) -> tuple[object, dict]:
    """The storage, and the cloud part of the worker's record, once it has noticed whether the copy is wanted."""
    d = cloud_backups.destination(conn)
    cloud = cloud_backups.notice(conn, cfg, d)
    on = d is not None and wanted(conn)
    if d is None or on == bool((cloud.get("log") or {}).get("on")):
        return d, cloud

    def change(found: dict) -> None:
        cloud = cloud_backups.state(found)
        was = cloud.get("log") or {}
        if on:
            since, by_restore = _turned_on(conn, now)
            cloud["log"] = {**was, "on": True, "ending": None, "since": was.get("since") or since}
            what, severity = "A copy of the activity log now goes to the cloud storage", "medium"
            if by_restore:
                what += f", with everything written since it was turned off at {since}"
        else:
            # What led up to it goes too, and the entry that says who did it. Nothing does if nothing had yet.
            last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0]
            cloud["log"] = {**was, "on": False, "ending": last} if was.get("chain") else {"on": False}
            what, severity = "The copy of the activity log in cloud storage was turned off", "high"
        who = cloud_backups._who(conn, "action IN ('backup_cloud_log_on', 'backup_cloud_log_off', 'backup_restored')")
        portal_alerts.tell(conn, "backups", severity, what, who, f"cloud_log:{int(on)}:{iso(now)}")

    return d, cloud_backups.state(backup_copies.update(conn, cfg, change))


def _turned_on(conn, now: datetime) -> tuple[str, bool]:
    """When it was turned on, by the entry that says so: the worker may have been stopped then. If the last one says it
    was turned off, nobody turned it on: a restore did, and what happened in between goes too. Returns whether that's
    so."""
    found = conn.execute(
        "SELECT id FROM audit_log WHERE action IN ('backup_cloud_log_on', 'backup_cloud_log_off')"
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()
    row = _row(conn, found[0]) if found else None
    if row is None or not TIME.fullmatch(row["ts"]):
        return iso(now), False
    return min(row["ts"], iso(now)), row["action"] == "backup_cloud_log_off"


def due(conn, cfg, now: datetime) -> bool:
    """Whether there's anything to send, or the day's look at the storage to do."""
    d, cloud = notice(conn, cfg, now)
    state = cloud.get("log") or {}
    if d is None or not _going(state) or not (cloud.get("check") or {}).get("ok"):
        return False
    if cloud_backups.reader(cloud, now) is None:
        return False
    if state.get("fails") and _since(state.get("tried_at"), now) < cloud_backups.TRY_AGAIN:
        return False
    if state.get("chain") is None or _since(state.get("looked_at"), now) >= LOOK_EVERY:
        return True
    return (
        state.get("ending") is not None
        or bool(_new(conn, state)[0])
        or any(ts <= iso(now - COUNTING) for _, ts, _ in state["counted"])
        or _owed(state, now)
        or _changed(conn, state)
    )


def _going(state: dict) -> bool:
    return bool(state.get("on")) or state.get("ending") is not None


def _owed(state: dict, now: datetime) -> bool:
    """Whether it's time for everything to go again, after a chain that began with only what was new."""
    return bool(state.get("owed")) and _since(state["whole_at"], now) >= CHAIN_EVERY


def _since(at: str | None, now: datetime) -> timedelta:
    return now - datetime.fromisoformat(at) if at else timedelta.max


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _row(conn, number: int) -> dict | None:
    """An entry, by its number, or None. Every column is text no longer than its ``LENGTHS``, whatever somebody put in
    it, and of one in a damaged part of the database there's only the number."""
    columns = ", ".join(f"substr(CAST({c} AS BLOB), 1, {n + 1}) AS {c}" for c, n in LENGTHS.items())
    try:
        row = conn.execute(
            f"SELECT CAST(tenant_id AS INTEGER) AS tenant_id, {columns} FROM audit_log WHERE id = ?", (number,)
        ).fetchone()
    except sqlite3.DatabaseError as exc:
        if getattr(exc, "sqlite_errorcode", 0) & 0xFF not in DAMAGED:
            raise
        return {"id": number, "tenant_id": None} | dict.fromkeys(LENGTHS, "") | {"action": UNREADABLE}
    if row is None:
        return None
    return {"id": number, "tenant_id": row["tenant_id"]} | {c: readable(row[c], n) for c, n in LENGTHS.items()}


def _mark(row: dict) -> str:
    """What of an entry never changes. (A count goes up, and a deleted client account's name is taken out.)"""
    return _hash(f"{row['id']}\n{row['ts']}\n{row['action']}".encode())


def _lately(conn, since: str, upto: int) -> str:
    """Which entries up to number ``upto`` were written from ``since`` on, as one hash."""
    found = conn.execute("SELECT id FROM audit_log WHERE ts >= ? AND id <= ? ORDER BY id", (since, upto))
    return _hash(",".join(str(r[0]) for r in found).encode())


def _changed(conn, state: dict) -> bool:
    """Whether the last entry sent isn't in the log as it was, or one was added or taken away since among those sent."""
    if state["read_at"] is None:  # a chain that hasn't begun
        return False
    if state["entry"]:
        last = _row(conn, state["entry"]["id"])
        if last is None or _mark(last) != state["entry"]["mark"]:
            return True
    return _lately(conn, state["read_at"], state["after"]) != state["lately"]


# -- Sending -------------------------------------------------------------------------------------------------------


@schedule.periodic(TASK)
def _queue(ctx) -> None:
    try:
        if due(ctx.conn, ctx.cfg, ctx.now):
            if _running.locked():
                return
            # One a minute all day: the ones that are done aren't worth keeping. One that says it's waiting or running
            # isn't, and mustn't keep this one from being queued.
            ctx.conn.execute("DELETE FROM tasks WHERE (kind = ? AND status != 'failed') OR key = ?", (TASK, TASK))
            tasks.enqueue(ctx.conn, TASK, key=TASK, priority=tasks.PRIORITY_WAITING)
    except (cloud_backups.CloudError, backup_signing.SigningKeyError) as exc:
        log.error("The activity log isn't copied. %s", exc)
    except Exception as exc:
        log.exception("Couldn't see whether the activity log has to be copied")
        _broke(ctx.conn, ctx.cfg, ctx.now, exc)


@tasks.handler(TASK)
def _run(ctx) -> dict:
    try:
        with _running:
            return {"entries": send(ctx.conn, ctx.cfg, ctx.vault)}
    except cloud_backups.CloudError as exc:
        raise tasks.TaskFailed(str(exc)) from exc


def send(conn, cfg, vault) -> int:
    """Send what's new. Returns how many entries went. Records how it went, and raises ``CloudError``."""
    now = datetime.now(UTC)
    if not due(conn, cfg, now):
        return 0
    d, cloud = notice(conn, cfg, now)
    if d is None or not _going(cloud.get("log") or {}):  # turned off this moment
        return 0
    try:
        return _send(conn, cfg, vault, d, cloud, now)
    except Exception as exc:  # anything else too, or it would be tried again every minute
        error = str(exc)
        if not isinstance(exc, (cloud_backups.CloudError, s3.StorageError)):
            log.exception("Copying the activity log failed")
            error = _broke(conn, cfg, now, exc)
        state = cloud_backups.state(backup_copies.record(cfg)).get("log") or {}
        _save(
            conn, cfg, d, state | {"fails": (state.get("fails") or 0) + 1, "error": error[:500], "tried_at": iso(now)}
        )
        raise cloud_backups.CloudError(error) from exc


def _broke(conn, cfg, now: datetime, exc: Exception) -> str:
    """Something nobody foresaw is why nothing goes, which whoever can write to the database may have meant. Tell
    every Administrator, once until it works again. Returns what went wrong, in words."""
    error = f"Something went wrong ({type(exc).__name__}). The worker's log says more."

    def change(found: dict) -> None:
        state = cloud_backups.state(found).get("log") or {}
        if not _going(state) or state.get("broke"):
            return
        state |= {"broke": True, "error": error}
        portal_alerts.tell(conn, "backups", "critical", *_broke_words(error), f"cloud_log:broke:{iso(now)}")

    backup_copies.update(conn, cfg, change)
    return error


def _save(conn, cfg, d, state: dict, finished: bool = False) -> None:
    """Record how far it got with this storage. Whether it's wanted is as it was last noticed. ``finished``: everything
    has gone that was to go."""

    def change(found: dict) -> None:
        cloud = cloud_backups.state(found)
        if cloud.get("for") != cloud_backups.fingerprint(d) or not cloud.get("log"):
            return  # changed or turned off meanwhile
        noticed = {k: cloud["log"].get(k) for k in ("on", "ending", "since")}
        over = finished and noticed["ending"] is not None and noticed["ending"] == state.get("ending")
        cloud["log"] = {"on": False} if over else state | noticed

    backup_copies.update(conn, cfg, change)


def _send(conn, cfg, vault, d, cloud: dict, now: datetime) -> int:
    keys = backup_signing.signer(cfg)
    if keys is None:
        raise cloud_backups.CloudError(
            "The activity log's copy needs the worker's signing key (DEPLOY.md, \"Signed backups\")."
        )
    admin = cloud_backups._recipient(cloud_backups.reader(cloud, now))
    store, state, sent = cloud_backups.bucket(d, vault), dict(cloud["log"]), 0
    locked = bool(cloud["check"].get("protected"))
    if not state.get("chain") or _owed(state, now):
        state = _new_chain(conn, state, now)
    if _since(state["looked_at"], now) >= LOOK_EVERY:
        if not _still_there(store, state["file"]):
            _tell(conn, now, "gone", *_gone_words(state))
            state = _new_chain(conn, state, now)
            _save(conn, cfg, d, state)  # told once, whatever happens to the first file
        try:
            _tidy(store, d["folder"], now)
        except s3.StorageError as exc:  # never why nothing new goes: somebody can fill the folder
            log.warning("Couldn't tidy up the activity log's copy: %s", exc)
        state["looked_at"] = iso(now)
    finished = False
    for _ in range(FILES):
        with transaction(conn, immediate=False):  # one look at the log, or something could change in between
            changed = _changed(conn, state)
            entries, after = ([], state) if changed else _next(conn, state, now)
        if changed:
            _tell(conn, now, "changed", *_changed_words(state))
            state = _new_chain(conn, state, now)
            _save(conn, cfg, d, state)
            continue
        # Told before anything is sent, once each: that there are any, and that no more will go.
        if (far := bool(after["far"]) + (len(after["far"]) >= FAR)) > state["far_told"]:
            _tell(conn, now, f"far{far}", *_far_words(after, far))
            _save(conn, cfg, d, state | {"far_told": far})
        state = after | {"far_told": max(far, state["far_told"])}
        if finished := not entries:
            break
        state = _put(store, d["folder"], admin, keys, state, entries, now, locked)
        sent += len(entries)
        _save(conn, cfg, d, state)
    _save(conn, cfg, d, state | {"fails": 0, "broke": False, "error": "", "tried_at": iso(now)}, finished)
    return sent


def _new_chain(conn, state: dict, now: datetime) -> dict:
    """Where a chain starts: before the first entry since the copy was turned on. If that was done less than
    ``CHAIN_EVERY`` ago, before the first since the log was last read, and the rest is owed."""
    whole = not state.get("read_at") or _since(state["whole_at"], now) >= CHAIN_EVERY
    since = max(state["since"], iso(now - AGAIN)) if whole else state["read_at"]
    first = conn.execute("SELECT MIN(id) FROM audit_log WHERE ts >= ?", (since,)).fetchone()[0]
    below = "" if first is None else f" WHERE id < {first:d}"
    before = conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM audit_log{below}").fetchone()[0]
    return state | {
        "chain": secrets.token_hex(8),
        "whole_at": iso(now) if whole else state["whole_at"],
        "owed": not whole,
        "looked_at": iso(now),
        "n": 0,
        "file": None,
        "after": before if first is None or first - before > JUMP else first - 1,
        "entry": None,
        "counted": [],
        "far": [],
        "far_told": 0,
        "read_at": None,
        "lately": None,
    }


def _new(conn, state: dict) -> tuple[list[int], int]:
    """The numbers of the entries to send next, in order, and how many of them come before the first that's far above
    the one before it."""
    # Up to the entry that turned it off, if it was: what came later isn't for the copy.
    upto = state["ending"] if state.get("ending") is not None else 2**63 - 1

    def numbers(after: int, limit: int) -> list[int]:
        rows = conn.execute(
            "SELECT id FROM audit_log WHERE id > ? AND id <= ? ORDER BY id LIMIT ?", (after, upto, limit)
        )
        return [r[0] for r in rows]

    place = state["after"]
    near = numbers(place, ENTRIES)
    for n, number in enumerate(near):
        if number - place > JUMP:
            sent = set(state["far"])
            far = [i for i in numbers(place, FAR) if i not in sent]
            return near[:n] + far[: min(ENTRIES, FAR - len(sent))], n
        place = number
    return near, len(near)


def _next(conn, state: dict, now: datetime) -> tuple[list[list], dict]:
    """The entries for the next file, and where that leaves the copy: those not sent yet, after the ones that were
    still counting when they went, and have gone up since. Entries with numbers far above the rest go too, and the
    place the copy has got to stays below them."""
    read_at = iso(datetime.now(UTC) - MARGIN)
    clients = _clients(conn)
    entries, counted, size = [], [], 0
    for number, ts, was in state["counted"]:
        if ts > iso(now - COUNTING):
            counted.append([number, ts, was])
        elif (row := _row(conn, number)) and row["ts"] == ts and _hash(row["detail"].encode()) != was:
            entries.append(_entry(row, clients))
    numbers, near = _new(conn, state)
    last, far = None, list(state["far"])
    for n, number in enumerate(numbers):
        row = _row(conn, number)
        entry = _entry(row, clients)
        size += sum(len(v) for v in entry[1:])
        if n and size > CHARACTERS:
            break
        entries.append(entry)
        if n < near:
            last = row
        else:
            far.append(number)
        if COUNTED.match(row["detail"]) and iso(now - COUNTING) < row["ts"] <= iso(now + COUNTING):
            counted.append([number, row["ts"], _hash(row["detail"].encode())])
    state = state | {"counted": counted, "far": far, "read_at": read_at}
    if last is not None:
        state |= {"after": last["id"], "entry": {"id": last["id"], "mark": _mark(last)}}
    return entries, state | {"lately": _lately(conn, read_at, state["after"])}


def _clients(conn) -> dict[int, str]:
    names = conn.execute(f"SELECT id, substr(CAST(name AS BLOB), 1, {NAME + 1}) AS name FROM tenants")
    return {r["id"]: readable(r["name"], NAME) for r in names}


def _entry(row: dict, clients: dict[int, str]) -> list:
    """An entry as ``COLUMNS``: named one by one, so that a column added to the log later doesn't go too."""
    client = row["tenant_id"]
    return [
        row["id"],
        row["ts"],
        row["username"],
        row["action"],
        "" if client is None else clients.get(client) or f"deleted client #{client}",
        row["ip"],
        without_secrets(row["detail"]),
    ]


def _put(store: s3.Bucket, folder: str, admin, keys, state: dict, entries: list, now: datetime, locked: bool) -> dict:
    before, n = state["file"] or {}, state["n"] + 1
    facts = {
        "kind": KIND,
        "folder": folder,
        "chain": state["chain"],
        "n": n,
        "previous": before.get("sha256"),
        "previous_at": before.get("made_at"),
        "made_at": iso(now),
        "columns": COLUMNS,
        "entries": entries,
    }
    sealed = pyrage.encrypt(keys.sign(facts, backup_signing.LOG).encode(), [admin])
    key = f"{folder}/log/{state['chain']}/{n:08d}.age"
    try:
        version = store.put(key, sealed, now + LOCKED if locked else None)
    except s3.NotLocked as exc:  # the file is there; the backups' own check says that nothing is locked any more
        version = exc.version
    file = {"key": key, "version": version, "sha256": _hash(sealed), "made_at": facts["made_at"]}
    return state | {"n": n, "file": file, "sent_at": facts["made_at"]}


# -- Once a day ----------------------------------------------------------------------------------------------------


def _still_there(store: s3.Bucket, file: dict | None) -> bool:
    """Whether the last file sent is in the storage as it was."""
    if not file:
        return True
    try:
        return _hash(store.read(file["key"], file["version"], FILE_LIMIT)) == file["sha256"]
    except s3.StorageError as exc:
        if exc.status == 404:
            return False
        raise


def _tidy(store: s3.Bucket, folder: str, now: datetime) -> None:
    """Delete this server's files that are over a year old, by when the storage got them. Files are listed by chain and
    number, so the first that's younger is where a chain is done with."""
    prefix, after, old, gone = f"{folder}/log/", "", iso(now - KEPT), 0
    for _ in range(CHAINS):
        start, after = after, ""
        for v in store.versions(prefix, cloud_backups.LOOK_PAGES, start):
            if not (m := FILE.fullmatch(v.key)):
                continue
            if v.modified >= old:
                after = f"{prefix}{m[2]}/~"
                break
            try:
                store.delete(v.key, v.id)
            except s3.StorageError as exc:
                log.warning("Couldn't delete the old file %s: %s", v.key, exc)
                return
            gone += 1
            if gone >= DELETED_AT_ONCE:  # the rest tomorrow
                return
        if not after:
            return


READ_IT = 'Read the copy, which still has what was sent before (DEPLOY.md, "A copy of the activity log").'


def _tell(conn, now: datetime, why: str, what: str, detail: str) -> None:
    with transaction(conn):
        portal_alerts.tell(conn, "backups", "critical", what, detail, f"cloud_log:{why}:{iso(now)}")


def _changed_words(state: dict) -> tuple[str, str]:
    return (
        "Entries already copied to the cloud were changed in the activity log on this server",
        f"Entries up to number {state['after']} were copied, and they aren't all there as they were. That's expected "
        f"after a restore on the server's command line. Otherwise somebody has changed the log. {READ_IT}",
    )


def _far_words(state: dict, how: int) -> tuple[str, str]:
    far, more = sorted(state["far"]), "They still go to the cloud."
    if how > 1:
        more = f"{FAR:,} of them went to the cloud, and no more will until those are gone."
    return (
        "Entries with numbers Office Sentry never gives were written to the activity log on this server",
        f"Their numbers go from {far[0]} to {far[-1]}. That can be meant to keep what comes after out of the copy, and "
        f"somebody who can do it can change anything in the database. {more} {READ_IT}",
    )


def _broke_words(error: str) -> tuple[str, str]:
    return (
        "The activity log isn't being copied to the cloud any more",
        f"{error} It can be that somebody changed the database so that nothing more is copied. New entries wait "
        f"on this server. {READ_IT}",
    )


def _gone_words(state: dict) -> tuple[str, str]:
    return (
        "The last file of the activity log's copy is gone from the cloud storage, or was changed",
        f"It was sent at {state['file']['made_at']}. Everything since the copy was turned on is sent again. Somebody "
        "else may have the storage key: make a new one at your provider, and delete the old one there.",
    )
