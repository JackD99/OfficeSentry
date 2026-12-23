"""A copy of the activity log outside the server (Settings > Backups, "Copy of the activity log"), in the storage that
cloud backups go to. Off until an Administrator turns it on.

Whoever takes over the server can change its activity log. What the worker has already sent they can't: each file is
locked for ``LOCKED`` where the storage can do that. They can stop new entries, or have false ones sent, from then on.

* **When.** Once a minute, if there's anything new. A lockdown doesn't stop it. New storage waits a day, as backups do
  (``cloud_backups.reader``).
* **What.** ``COLUMNS`` and nothing else, with anything that looks like a secret taken out of the detail
  (``support.without_secrets``). An entry that counts (refused sign-ins, say) goes when it's written, and once more
  when its hour is over.
* **Who can read it.** The holder of the recovery key alone. The worker can't open a file it has sent.
* **Gaps show.** A file has its number in its *chain*, the hash of the file before it and the numbers of its entries,
  all signed by the worker (``backup_signing.LOG``). ``cloud_log_reader.py`` reads them back and says what's missing.
* **A new chain** starts, and everything since the copy was turned on goes again, when the last entry sent isn't in the
  log as it was. That's so after a restore on the command line, and when somebody took entries out, so every
  Administrator is told. New storage starts one too.
* **How far it got** is in the worker's own record (``backup_copies.py``), which the portal can't write. The setting
  only asks for it: the worker notices it going on or off, tells every Administrator, and sends what's left before it
  stops.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from datetime import UTC, datetime, timedelta

import pyrage

from . import backup_copies, backup_signing, cloud_backups, portal_alerts, s3, schedule, tasks
from .db import AUDIT_NOISE_DAYS, transaction
from .schedule import iso
from .support import without_secrets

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
CHAIN_EVERY = timedelta(hours=1)
ENTRIES = 5_000  # in a file
CHARACTERS = 4_000_000  # and no more than about this many
DETAIL = 20_000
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
            cloud["log"] = {**was, "on": True, "ending": None, "since": was.get("since") or _turned_on(conn, now)}
            what, severity = "A copy of the activity log now goes to the cloud storage", "medium"
        else:
            # What led up to it goes too, and the entry that says who did it. Nothing does if nothing had yet.
            last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0]
            cloud["log"] = {**was, "on": False, "ending": last} if was.get("chain") else {"on": False}
            what, severity = "The copy of the activity log in cloud storage was turned off", "high"
        who = cloud_backups._who(conn, "action IN ('backup_cloud_log_on', 'backup_cloud_log_off', 'backup_restored')")
        portal_alerts.tell(conn, "backups", severity, what, who, f"cloud_log:{int(on)}:{iso(now)}")

    return d, cloud_backups.state(backup_copies.update(conn, cfg, change))


def _turned_on(conn, now: datetime) -> str:
    """When it was turned on, by the entry that says so: the worker may have been stopped then. If the last one says it
    was turned off, nobody turned it on: a restore did, and what happened in between goes too."""
    row = conn.execute(
        "SELECT ts FROM audit_log WHERE action IN ('backup_cloud_log_on', 'backup_cloud_log_off')"
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return min(row["ts"], iso(now)) if row else iso(now)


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
        _changed(conn, state)
        or conn.execute("SELECT 1 FROM audit_log WHERE id > ? LIMIT 1", (state["after"],)).fetchone() is not None
        or any(ts <= iso(now - COUNTING) for _, ts, _ in state["counted"])
        or state.get("ending") is not None
    )


def _going(state: dict) -> bool:
    return bool(state.get("on")) or state.get("ending") is not None


def _since(at: str | None, now: datetime) -> timedelta:
    return now - datetime.fromisoformat(at) if at else timedelta.max


def _mark(row) -> str:
    """What of an entry never changes. (A count goes up, and a deleted client account's name is taken out.)"""
    return _hash(f"{row['id']}\n{row['ts']}\n{row['action']}".encode())


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _changed(conn, state: dict) -> bool:
    """Whether the last entry sent isn't in the log as it was."""
    if not state.get("entry"):
        return False
    row = conn.execute("SELECT id, ts, action FROM audit_log WHERE id = ?", (state["entry"]["id"],)).fetchone()
    return row is None or _mark(row) != state["entry"]["mark"]


# -- Sending -------------------------------------------------------------------------------------------------------


@schedule.periodic(TASK)
def _queue(ctx) -> None:
    try:
        if due(ctx.conn, ctx.cfg, ctx.now):
            # One a minute all day: the ones that are done aren't worth keeping.
            ctx.conn.execute("DELETE FROM tasks WHERE kind = ? AND status = 'succeeded'", (TASK,))
            tasks.enqueue(ctx.conn, TASK, key=TASK)
    except (cloud_backups.CloudError, backup_signing.SigningKeyError) as exc:
        log.error("The activity log isn't copied. %s", exc)


@tasks.handler(TASK)
def _run(ctx) -> dict:
    try:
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
        if isinstance(exc, (cloud_backups.CloudError, s3.StorageError)):
            error = str(exc)
        else:
            log.exception("Copying the activity log failed")
            error = f"Something went wrong ({type(exc).__name__}). The worker's log says more."
        state = cloud_backups.state(backup_copies.record(cfg)).get("log") or {}
        _save(
            conn, cfg, d, state | {"fails": (state.get("fails") or 0) + 1, "error": error[:500], "tried_at": iso(now)}
        )
        raise cloud_backups.CloudError(error) from exc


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
    if not state.get("chain"):
        state = _new_chain(conn, state, now)
    elif _changed(conn, state):
        if _since(state["started_at"], now) < CHAIN_EVERY:  # each sends months of entries again
            return 0
        _tell(conn, now, "changed", *_changed_words(state))
        state = _new_chain(conn, state, now)
        _save(conn, cfg, d, state)  # told once, whatever happens to the first file
    if _since(state["looked_at"], now) >= LOOK_EVERY:
        if not _still_there(store, state["file"]):
            _tell(conn, now, "gone", *_gone_words(state))
            state = _new_chain(conn, state, now)
            _save(conn, cfg, d, state)
        _tidy(store, d["folder"], now)
        state["looked_at"] = iso(now)
    finished = False
    for _ in range(FILES):
        entries, state = _next(conn, state, now)
        if finished := not entries:
            break
        state = _put(store, d["folder"], admin, keys, state, entries, now, locked)
        sent += len(entries)
        _save(conn, cfg, d, state)
    _save(conn, cfg, d, state | {"fails": 0, "error": "", "tried_at": iso(now)}, finished)
    return sent


def _new_chain(conn, state: dict, now: datetime) -> dict:
    """Where a chain starts: before the first entry since the copy was turned on."""
    since = max(state["since"], iso(now - AGAIN))
    first = conn.execute("SELECT MIN(id) FROM audit_log WHERE ts >= ?", (since,)).fetchone()[0]
    if first is None:
        first = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM audit_log").fetchone()[0]
    return state | {
        "chain": secrets.token_hex(8),
        "started_at": iso(now),
        "looked_at": iso(now),
        "n": 0,
        "file": None,
        "after": first - 1,
        "entry": None,
        "counted": [],
    }


def _next(conn, state: dict, now: datetime) -> tuple[list[list], dict]:
    """The entries for the next file, and where that leaves the copy: those not sent yet, after the ones that were
    still counting when they went, and have gone up since."""
    after = state["after"]
    clients = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM tenants")}
    entries, counted, size = [], [], 0
    for number, ts, was in state["counted"]:
        if ts > iso(now - COUNTING):
            counted.append([number, ts, was])
            continue
        row = conn.execute("SELECT * FROM audit_log WHERE id = ?", (number,)).fetchone()
        if row and row["ts"] == ts and _hash((row["detail"] or "").encode()) != was:
            entries.append(_entry(row, clients))
    last = None
    # Up to the entry that turned it off, if it was: what came later isn't for the copy.
    upto = state["ending"] if state.get("ending") is not None else 2**63 - 1
    for row in conn.execute(
        "SELECT * FROM audit_log WHERE id > ? AND id <= ? ORDER BY id LIMIT ?", (after, upto, ENTRIES)
    ).fetchall():
        entry = _entry(row, clients)
        size += sum(len(v) for v in entry[1:])
        if last is not None and size > CHARACTERS:
            break
        entries.append(entry)
        last = row
        if COUNTED.match(row["detail"] or "") and row["ts"] > iso(now - COUNTING):
            counted.append([row["id"], row["ts"], _hash(row["detail"].encode())])
    state = state | {"counted": counted}
    if last is not None:
        state |= {"after": last["id"], "entry": {"id": last["id"], "mark": _mark(last)}}
    return entries, state


def _entry(row, clients: dict[int, str]) -> list:
    """An entry as ``COLUMNS``: named one by one, so that a column added to the log later doesn't go too."""
    client = row["tenant_id"]
    detail = row["detail"] or ""
    if len(detail) > DETAIL:
        detail = detail[:DETAIL] + "…"
    return [
        row["id"],
        row["ts"],
        row["username"] or "",
        row["action"],
        "" if client is None else clients.get(client) or f"deleted client #{client}",
        row["ip"] or "",
        without_secrets(detail),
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
            except s3.StorageError as exc:  # never why nothing new goes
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
        "Entries already copied to the cloud are gone from the activity log on this server",
        f"Entry {state['entry']['id']}, the last one copied, isn't there as it was. That's expected after a restore on "
        f"the server's command line. Otherwise somebody has changed the log. {READ_IT}",
    )


def _gone_words(state: dict) -> tuple[str, str]:
    return (
        "The last file of the activity log's copy is gone from the cloud storage, or was changed",
        f"It was sent at {state['file']['made_at']}. Everything since the copy was turned on is sent again. Somebody "
        "else may have the storage key: make a new one at your provider, and delete the old one there.",
    )
