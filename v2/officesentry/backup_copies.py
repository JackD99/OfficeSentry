"""The copies of the database the worker made: making one, the worker's own record of them, and what the
portal is told (Settings > Backups, System status).

The portal can write everything in the data folder and the database, so nothing there decides what counts as a
backup. The worker does, from two things the portal doesn't have: the key it signs each copy with
(``backup_signing.py``) and its record of what it made, ``backup-record.json`` beside its own keys. A file left
in the backups folder is listed as "not made by the worker", never counts as the night's backup, and never
pushes a real copy out.

* **The record** holds each copy's signed facts and whether the file is still what was signed, the last attempt,
  and the last night seen to. Losing it loses little: copies whose signature checks out are taken back in.
  Installs whose worker has no key file of its own keep it in the data folder, signed when there's a key.
* **The portal** gets a summary of it in ``settings`` (``PUBLISHED``), put right every minute.
* **What a signature proves** is that the worker made the copy, then, from the database as it was. Someone who
  could change the live database could change what the next copy holds. It can't tell a copy from before a
  break-in from one made during it: its time does.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import __version__, backup_signing, backups, plainfile, schedule
from .db import transaction
from .times import ISO

log = logging.getLogger(__name__)

RECORD = "backup-record.json"
PUBLISHED = "backup.copies"  # the record as the portal sees it (JSON)
CRON = "backup.cron"  # Settings > Backups: when, as cron (EVERY_DAY). Unset: OFFICESENTRY_BACKUP_CRON
KEEP = "backup.keep"  # ...and how many copies. Unset: OFFICESENTRY_BACKUP_KEEP
KEEP_CHOICES = (3, 7, 14, 30)
LEFT_OUT = "backup.left_out"  # activity history that a restore on the command line left (JSON, ``left_out``)
KEEP_ASKED = 3  # copies made with the button, beside those: they never take a nightly one's place
# The schedules the page sets: at least once a day. The portal can write the setting, so nothing else in it counts:
# otherwise "once a year" would stop the backups, and the alert about old ones too.
EVERY_DAY = re.compile(r"[0-5]?[0-9] (?:[01]?[0-9]|2[0-3])(?:,(?:[01]?[0-9]|2[0-3]))* \* \* \*")
OLD_MINE = ("backup.mine", "backup.made")  # the copies the worker made before it signed them
MOST_REMOVED = 2  # a copy a night comes in, so two out catches up slowly, and a changed setting can't empty the folder
SMALL = 0.5  # a copy under this much of the one before it is unusually small
SHOWN = 100  # files not made by the worker, listed at most
SAFETY_SHOWN = ("name", "made_at", "bytes", "release", "clients", "until", "restored", "db_version")
OK, CHANGED, MISSING = "ok", "changed", "missing"

_making = threading.Lock()  # one copy at a time in this process. ``backups.one_at_a_time`` is for others


def folder(cfg) -> Path:
    return cfg.data_dir / "backups"


def _setting(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def store_setting(conn, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


# -- When, and how many ------------------------------------------------------------------------------


def cron(conn, cfg) -> str:
    """When the worker backs up, as cron in the install's timezone, or "" when it doesn't."""
    chosen = _setting(conn, CRON) or ""
    return chosen if EVERY_DAY.fullmatch(chosen) else cfg.backup_cron


def when(expr: str) -> str:
    """A schedule in words, to follow "The worker makes one"."""
    minute, hours, *rest = expr.split()
    if rest != ["*", "*", "*"] or not minute.isdigit() or not hours.replace(",", "").isdigit():
        return f"on the schedule {expr}"
    times = [f"{int(h):02}:{int(minute):02}" for h in hours.split(",")]
    return f"every night at {times[0]}" if len(times) == 1 else f"every day at {', '.join(times[:-1])} and {times[-1]}"


def keep(conn, cfg) -> int:
    """How many of its copies the worker keeps on this server."""
    try:
        return max(KEEP_CHOICES[0], min(365, int(_setting(conn, KEEP) or "")))
    except ValueError:
        return cfg.backup_keep


def overdue_after(conn, cfg, now: datetime) -> timedelta:
    """How old the newest copy may get: the time between two backups, and two hours to make one."""
    expr = cron(conn, cfg)
    if not expr:
        return timedelta(hours=26)
    last = schedule.previous_fire(expr, cfg.timezone, now)
    gap = last - schedule.previous_fire(expr, cfg.timezone, last - timedelta(seconds=1))
    return gap + timedelta(hours=2)


# -- The record ----------------------------------------------------------------------------------------


def record_path(cfg, name: str = RECORD) -> tuple[Path, bool]:
    """Where a file of the worker's own is, its record of the backups say, and whether the portal can write there."""
    if cfg.tenant_keys_file and cfg.tenant_keys_file.exists() and os.access(cfg.tenant_keys_file.parent, os.W_OK):
        return cfg.tenant_keys_file.with_name(name), False
    return cfg.data_dir / name, True


def is_worker(cfg) -> bool:
    """Whether this process makes the backups, or has the worker's keys: then only its own record counts, and what
    the portal could have written never does."""
    return cfg.is_worker or bool(cfg.backup_signing_keys) or _own_folder(cfg)


def _own_folder(cfg) -> bool:
    return bool(cfg.tenant_keys_file and cfg.tenant_keys_file.exists())


def record(cfg, keys=None) -> dict | None:
    """The worker's record, or None in a process that can't see it (the portal), or before there is one."""
    path, shared = record_path(cfg)
    try:
        text = plainfile.read(path)
        found = json.loads(text)
    except (OSError, ValueError):
        return None
    if shared and (keys := keys or backup_signing.signer(cfg)):
        found = keys.read(text, backup_signing.RECORD)
        if found is None:
            log.warning("%s wasn't written by this worker, so it's ignored", path)
    if not isinstance(found, dict) or not isinstance(found.get("copies"), list):
        return None
    # The databases that restores replaced (restoring.py), which are never counted as backups.
    found["safety"] = [
        c for c in found.get("safety") or [] if isinstance(c, dict) and _is_safety(c.get("name")) and c.get("until")
    ]
    for part in ("signature", "key"):  # of the last save, not part of what it says
        found.pop(part, None)
    found["copies"] = [c for c in found["copies"] if isinstance(c, dict) and _is_name(c.get("name"))]
    found["old"] = [n for n in found.get("old") or [] if _is_name(n)]
    if not _is_past(found.get("slot")):
        found["slot"] = None
    return found


def _is_past(stamp) -> bool:
    """Whether ``stamp`` is a time as ``schedule.iso`` writes it, and has been. One that hasn't would make every
    night until then look done."""
    try:
        return schedule.iso(datetime.strptime(stamp, ISO).replace(tzinfo=UTC)) <= schedule.iso(datetime.now(UTC))
    except (TypeError, ValueError):
        return False


def _is_name(name) -> bool:
    """Whether ``name`` is a backup's file name. Anything else, a path say, is never opened or deleted."""
    return isinstance(name, str) and backup_signing.NAME.fullmatch(name) is not None


def _is_safety(name) -> bool:
    return isinstance(name, str) and re.fullmatch(r"pre-restore-[0-9]{8}-[0-9]{6}\.db\.gz", name) is not None


def kept_history(conn, cfg) -> set[int]:
    """The activity history keys (``events.tenant_key``) of clients that a restore left out, while its safety copy can
    still bring them back. No copy holds those files, so they aren't deleted before then."""
    now = schedule.iso(datetime.now(UTC))
    safety = (record(cfg) or {}).get("safety") or []
    kept = {k for c in safety if c["until"] >= now for k in c.get("history") or [] if type(k) is int}
    return kept | {k for k, until in left_out(conn).items() if until >= now}


def left_out(conn) -> dict[int, str]:
    """The same for a restore on the server's command line (``restore_command.py``), which can't always see the
    worker's record: each key, and until when."""
    try:
        found = json.loads(_setting(conn, LEFT_OUT) or "{}")
        return {int(k): str(until) for k, until in found.items()}
    except (AttributeError, TypeError, ValueError):
        return {}


def _drop_old_safety(cfg, found: dict) -> None:
    """Safety copies go when their time is up. One that's gone from the folder goes from the list too."""
    now, kept = schedule.iso(datetime.now(UTC)), []
    for c in found.get("safety") or []:
        path = folder(cfg) / c["name"]
        if c["until"] < now:
            path.unlink(missing_ok=True)
        elif path.exists():
            kept.append(c)
    found["safety"] = kept


def _empty(conn) -> dict:
    """The first record, which takes over the copies made before they were signed, for tidying up only."""
    try:
        names = json.loads(_setting(conn, OLD_MINE[0]) or "[]")
    except ValueError:
        names = []
    old = [n for n in [*(names if isinstance(names, list) else []), _setting(conn, OLD_MINE[1])] if _is_name(n)]
    return {"copies": [], "old": list(dict.fromkeys(old)), "last": {}, "slot": None, "events": {}}


def _save(cfg, found: dict, keys) -> None:
    path, _ = record_path(cfg)
    text = keys.sign(found, backup_signing.RECORD) if keys else json.dumps(found, indent=2)
    try:
        if plainfile.read(path) == text:
            return
    except (OSError, ValueError):
        pass
    plainfile.replace(path, text)


def _publish(conn, cfg, found: dict, keys) -> None:
    """Tell the portal. Only what a person looking at the page needs."""
    shown = ("name", "made_at", "bytes", "db_version", "release", "clients", "why", "state", "small", "server_only")
    text = json.dumps(
        {
            "signed": keys is not None,
            "signer": keys.public if keys else None,
            "last": found.get("last") or {},
            "lost": found.get("lost"),
            "copies": [{k: c.get(k) for k in shown} for c in found["copies"]],
            "others": _others(cfg, found),
            "safety": [{k: c.get(k) for k in SAFETY_SHOWN} for c in found.get("safety") or []],
            "cloud": _shown_cloud(found.get("cloud") or {}),
        },
        sort_keys=True,
    )
    if _setting(conn, PUBLISHED) != text:
        store_setting(conn, PUBLISHED, text)


def in_cloud(cloud: dict) -> list[dict]:
    """The copies in cloud storage that count: not those known only by a key that may have been stolen."""
    return [c for c in cloud.get("copies") or [] if not c.get("distrusted")]


def log_trouble(log: dict) -> str:
    """What's wrong with the copy of the activity log, by its part of the record or what's published of it, or "": not
    a try that failed, which it says itself (``fails``)."""
    if log.get("broke"):
        return str(log.get("error") or "")
    if (log.get("far_told") or 0) > 1:
        return (
            "The log has too many entries with numbers Office Sentry never gives. New ones wait until those are gone."
        )
    if log.get("untold"):
        return "An alert about it couldn't be written to the database."
    return str(log.get("trouble") or "")


def _shown_cloud(cloud: dict) -> dict:
    """The cloud part for the portal: not where each file is, which only the worker uses."""
    if not cloud:
        return {}
    shown = ("name", "made_at", "release", "clients", "db_version")
    copies = [
        {k: c.get(k) for k in shown}
        | {"bytes": c["file"]["bytes"], "until": c["file"]["until"], "keys": bool(c["keys"])}
        for c in in_cloud(cloud)
    ]
    log = cloud.get("log") or {}
    said = ("on", "ending", "since", "sent_at", "tried_at", "fails", "error")
    log = {k: log.get(k) for k in said} | {"trouble": log_trouble(log)} if log else None
    shown = (
        "for",
        "since",
        "wait_from",
        "changed",
        "ready",
        "reader",
        "recovery",
        "check",
        "last",
        "test",
        "stuck",
        "testable",
        "strangers",
    )
    return {k: cloud.get(k) for k in shown} | {"copies": copies, "log": log}


def current(conn, cfg) -> dict | None:
    """The worker's record in the worker, and what it published in the portal. None before the first backup."""
    if not is_worker(cfg):
        return published(conn)
    try:
        return record(cfg, backup_signing.signer(cfg))
    except backup_signing.SigningKeyError as exc:
        return _no_key(exc)


def _no_key(exc: Exception) -> dict:
    return {"copies": [], "last": {"ok": False, "at": schedule.iso(datetime.now(UTC)), "error": str(exc)}}


def published(conn) -> dict | None:
    """What the worker last told the portal: its copies, the last attempt, and the files it didn't make."""
    try:
        told = json.loads(_setting(conn, PUBLISHED) or "null")
    except ValueError:
        return None
    if not isinstance(told, dict) or not isinstance(told.get("copies"), list):
        return None
    if not _is_cloud(told.get("cloud")):
        told["cloud"] = {}
    return told


def _is_cloud(cloud) -> bool:
    """Whether the cloud part is shaped as ``_shown_cloud`` writes it: the portal can write this setting too."""
    try:
        return (
            all(isinstance(cloud.get(k) or {}, dict) for k in ("check", "last", "test", "log"))
            and all(isinstance(c["name"] + c["made_at"], str) and c["bytes"] >= 0 for c in cloud["copies"])
            and all(datetime.fromisoformat(cloud[k]).tzinfo for k in ("since", "wait_from"))
            and {"ready", "reader", "recovery"} <= cloud.keys()
            and type(cloud.get("strangers") or 0) is int
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def good(found: dict | None) -> list[dict]:
    """The copies that are still what the worker made, newest first."""
    return sorted(
        (c for c in (found or {}).get("copies", []) if c.get("state") == OK), key=lambda c: c["made_at"], reverse=True
    )


def to_send(found: dict | None) -> dict | None:
    """The newest good copy that goes to cloud storage: one made for this server alone stays here."""
    return next((c for c in good(found) if not c.get("server_only")), None)


# -- Looking at the files ------------------------------------------------------------------------------


def _stat(path: Path) -> list[int] | None:
    try:
        s = path.lstat()
    except OSError:
        return None
    return [s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_ino]  # the third can't be set back by whoever changed it


def _check(cfg, c: dict, thorough: bool = False) -> None:
    """Whether a recorded copy is still there and unchanged. The whole file is read when its size or time
    changed, or with ``thorough``."""
    path = folder(cfg) / c["name"]
    seen = _stat(path)
    if seen is None:
        c["state"] = MISSING
    elif thorough or seen != c.get("stat") or c["state"] == MISSING:
        c["state"] = OK if backup_signing.matches(path, c) else CHANGED
        c["stat"] = seen


_refused: dict[str, list] = {}  # signed files whose content was wrong, by name: not read again until they change


def _take_back(cfg, found: dict, keys) -> None:
    """Add copies this worker's key signed that the record doesn't know: made before the record was lost, or put
    back from somewhere else."""
    known = {c["name"] for c in found["copies"]}
    for path in backups.backup_files(folder(cfg), backups.BACKUP_PREFIX) if keys else []:
        if path.name in known or not _is_name(path.name) or (facts := backup_signing.claims(path, keys)) is None:
            continue
        seen = _stat(path)
        if _refused.get(path.name) == seen:
            continue
        if backup_signing.matches(path, facts):
            found["copies"].append({**facts, "state": OK, "stat": seen, "by_signature": True})
        else:
            _refused[path.name] = seen
    found["copies"].sort(key=lambda c: c["made_at"])


def _others(cfg, found: dict) -> list[dict]:
    """Files in the backups folder the worker didn't make: a server's own job, copies from before they were
    signed, the ones made before an update or a restore, or something nobody should have put there."""
    known = {c["name"] for c in [*found["copies"], *(found.get("safety") or [])]}
    listed = []
    for prefix in (backups.BACKUP_PREFIX, backups.PRE_UPGRADE_PREFIX, backups.PRE_RESTORE_PREFIX):
        for path in backups.backup_files(folder(cfg), prefix):
            if path.name not in known and (seen := _stat(path)):
                when = datetime.fromtimestamp(max(0, min(seen[1] / 1e9, 4e9)), UTC)
                listed.append({"name": path.name[:120], "bytes": seen[0], "file_time": schedule.iso(when)})
    return sorted(listed, key=lambda f: f["file_time"], reverse=True)[:SHOWN]


def look(conn, cfg) -> dict:
    """Once a minute in the worker: check its copies are still there, and tell the portal. Returns the record.
    Raises ``backup_signing.SigningKeyError``, having told the portal."""
    try:
        keys = backup_signing.signer(cfg)
    except backup_signing.SigningKeyError as exc:
        _publish(conn, cfg, _no_key(exc), keys=None)
        raise
    found = record(cfg, keys)
    missing, found = found is None, found or _empty(conn)
    before = json.dumps(found, sort_keys=True)
    if missing and (published(conn) or {}).get("copies"):  # the portal's word can raise an alarm, never end one
        found["lost"] = schedule.iso(datetime.now(UTC))
        log.warning("The worker's own list of its backups is gone, or isn't one it wrote: starting it again")
    for c in found["copies"]:
        was = c["state"]
        _check(cfg, c)
        if c["state"] != was and c["state"] != OK:
            log.warning("The backup %s %s", c["name"], "is gone" if c["state"] == MISSING else "was changed")
    _take_back(cfg, found, keys)
    _drop_old_safety(cfg, found)
    if json.dumps(found, sort_keys=True) != before:
        with transaction(conn):  # every change to the record is in one: the backup command makes them too
            if json.dumps(record(cfg, keys) or _empty(conn), sort_keys=True) != before:
                return found  # a backup finished meanwhile, so this is already old: the next minute looks again
            _save(cfg, found, keys)
    _publish(conn, cfg, found, keys)
    return found


# -- Making one ----------------------------------------------------------------------------------------


def update(conn, cfg, change) -> dict:
    """Change the record in one step: ``change`` is given it as it is now. Returns it."""
    with transaction(conn):
        keys = backup_signing.signer(cfg)
        found = record(cfg, keys) or _empty(conn)
        change(found)
        _save(cfg, found, keys)
        _publish(conn, cfg, found, keys)
        return found


def distrust(conn, cfg) -> None:
    """After ``backup_signing.rotate`` with ``distrust_old``: take every copy off the list, since one may have got there
    by the old key's signature alone (``_take_back``). They're tidied up like the ones from before copies were signed.
    What the worker both made and stored in the cloud, and the safety copies restores made, it knows without that key.
    Cloud copies it knew by their signature alone are marked, and stay listed until they're tidied up."""

    def change(found: dict) -> None:
        found["old"] = list(dict.fromkeys([*found["old"], *(c["name"] for c in found["copies"])]))
        found["copies"] = []
        for c in (found.get("cloud") or {}).get("copies") or []:
            if c.get("by_signature"):
                c["distrusted"] = True

    if record(cfg) is not None:
        update(conn, cfg, change)


def due(conn, cfg, now: datetime, found: dict | None) -> str | None:
    """The time of the backup that's due, by the schedule and the worker's record alone, or None."""
    expr = cron(conn, cfg)
    slot = schedule.due_slot(expr, cfg.timezone, now, last_slot=(found or {}).get("slot")) if expr else None
    return schedule.iso(slot) if slot else None


def make(conn, cfg, why: str, limit: int | None = None, server_only: bool = False) -> tuple[Path, list[Path]]:
    """Copy the database into the backups folder, sign and record the copy, and remove the oldest ones beyond
    ``limit`` (the setting, unless the ``backup`` command was given a number, which then covers every backup in
    the folder; 0 keeps all). ``why`` is "asked" for the button and "command" for the command; when the night's
    backup is due, this is it, and it's "scheduled". ``server_only`` keeps a copy somebody asked for from going to
    cloud storage by itself, and never a scheduled one: the portal can ask for it. Returns the copy and what was
    removed. Raises ``backups.BackupFailed``."""
    with _making, backups.one_at_a_time(cfg.data_dir):
        try:
            with transaction(conn):
                keys = backup_signing.ensure(cfg)
        except backup_signing.SigningKeyError as exc:
            raise backups.BackupFailed(f"No backup made. {exc}") from exc
        found = record(cfg, keys) or _empty(conn)
        now = datetime.now(UTC)
        if slot := due(conn, cfg, now, found):
            # Whether or not it works: a failure is told, not tried again every minute.
            found["slot"], why = slot, "scheduled"
        incomplete, made = None, {}
        try:
            if keys:  # with none, the portal and the worker are the same user on the same machine
                plainfile.folder(folder(cfg))
            try:
                dest, _ = backups.backup_and_record(
                    cfg.data_dir, cfg.db_path, folder(cfg), 0, events=found["events"], made=made
                )
            except backups.BackupFailed as exc:
                if not isinstance(exc.__cause__, backups.BackupIncomplete):
                    raise
                incomplete, dest = exc, exc.__cause__.dest  # the database copy is sound: only the history failed
            facts = {**_facts(conn, dest, now, made), "why": why}
            if server_only and why == "asked":
                facts["server_only"] = True
            if keys:
                plainfile.replace(backup_signing.beside(dest), keys.sign(facts))
                _sign_events(cfg, found["events"], keys)
        except Exception as exc:
            error = str(exc) if isinstance(exc, backups.BackupFailed) else f"No backup made: {type(exc).__name__}."
            found["last"] = {"ok": False, "at": schedule.iso(now), "error": error[:500]}
            try:
                _finish(conn, cfg, found, keys)
            except (OSError, sqlite3.Error):  # the disk or the database that failed the backup
                log.warning("Couldn't record the failed backup", exc_info=True)
            if isinstance(exc, OSError):
                backups.record_status(cfg.data_dir, "local", False, error)
                raise backups.BackupFailed(f"No backup made: {exc.strerror or exc}.") from exc
            raise
        for c in found["copies"]:
            _check(cfg, c, thorough=True)
        if (last := next(iter(good(found)), None)) and facts["db_bytes"] < SMALL * (last.get("db_bytes") or 0):
            facts["small"] = last["db_bytes"]
        same = [c for c in found["copies"] if c["name"] == facts["name"]]  # made in the same second, so replaced
        found["copies"] = [c for c in found["copies"] if c not in same] + [{**facts, "state": OK}]
        _check(cfg, found["copies"][-1], thorough=True)  # against what was written, not what's there now
        found["last"] = {"ok": not incomplete, "at": schedule.iso(now), "error": str(incomplete or "")[:500]}
        # An unusually small copy may be of a database that lost something: the ones before it stay.
        removed = []
        if limit != 0 and not incomplete and not facts.get("small"):
            removed = _tidy(cfg, found, limit or keep(conn, cfg), everything=bool(limit))
        _finish(conn, cfg, found, keys)
        if incomplete:
            raise incomplete
        return dest, removed


def sign(conn, copy: Path, made: dict, keys) -> None:
    """The signature beside a copy the ``backup`` command made in another folder, which the record doesn't list."""
    facts = {**_facts(conn, copy, datetime.now(UTC), made), "why": "command"}
    plainfile.replace(backup_signing.beside(copy), keys.sign(facts))


def _finish(conn, cfg, found: dict, keys) -> None:
    with transaction(conn):
        # The backup command may have made one meanwhile, in its own process, or one gone to the cloud.
        now = record(cfg, keys) or {"copies": []}
        if "cloud" in now:
            found["cloud"] = now["cloud"]
        known = {c["name"] for c in found["copies"]}
        found["copies"] += [c for c in now["copies"] if c["name"] not in known and (folder(cfg) / c["name"]).exists()]
        found["copies"].sort(key=lambda c: c["made_at"])
        _save(cfg, found, keys)
        _publish(conn, cfg, found, keys)


def _facts(conn, dest: Path, now: datetime, made: dict) -> dict:
    """What's signed. ``made`` is the copy's size and SHA-256 as it was written (``backups.copy_database``)."""
    return {
        "name": dest.name,
        "made_at": schedule.iso(now),
        "bytes": made["bytes"],
        "sha256": made["sha256"],
        "db_bytes": backups.database_bytes(conn),
        "db_version": conn.execute("PRAGMA user_version").fetchone()[0],
        "release": __version__,
        "clients": conn.execute("SELECT COUNT(*) FROM tenants").fetchone()[0],
    }


EVENTS_SIGNED = "signed.json"  # <backups>/events/: the SHA-256 of each activity history file, signed


def _sign_events(cfg, events: dict, keys) -> None:
    where = folder(cfg) / backups.EVENTS
    if where.is_dir() and not where.is_symlink():
        hashes = {"files": {rel: e["sha256"] for rel, e in sorted(events.items())}}
        plainfile.replace(where / EVENTS_SIGNED, keys.sign(hashes, backup_signing.HISTORY))


def signed_events(copy: Path, cfg) -> dict[str, str] | None:
    """What each activity history file beside ``copy`` should be (its SHA-256), by the worker's signature: {} when
    that isn't there or isn't right, and None when there's no key here to check it with."""
    if (keys := backup_signing.signer(cfg)) is None:
        return None
    try:
        text = plainfile.read(copy.parent / backups.EVENTS / EVENTS_SIGNED)
    except (OSError, ValueError):
        return {}
    files = (keys.read(text, backup_signing.HISTORY) or {}).get("files")
    return files if isinstance(files, dict) else {}


def _tidy(cfg, found: dict, limit: int, everything: bool) -> list[Path]:
    """Remove the worker's oldest copies beyond ``limit``: first any from before they were signed (with
    ``everything``, any backup in the folder it didn't make), which only count for the places signed ones leave.
    At most ``MOST_REMOVED`` of its own a time, unless a person gave the number. Copies made with the button only
    ever make way for each other, or anyone who may press it could push the nightly ones out."""
    fine = [c for c in found["copies"] if c["state"] == OK]
    asked = [] if everything else [c for c in fine if c.get("why") == "asked"]
    kept = [c for c in fine if c not in asked]
    out = kept[:-limit]
    if not everything:
        out = out[:MOST_REMOVED] + asked[:-KEEP_ASKED]
    oldest_kept = min((c["made_at"] for c in fine if c not in out), default="")
    unsigned = [p.name for p in backups.backup_files(folder(cfg), backups.BACKUP_PREFIX) if _is_name(p.name)]
    known = {c["name"] for c in found["copies"]}
    unsigned = [n for n in unsigned if n not in known and (everything or n in found["old"])]
    room = max(0, limit - len(kept))
    names = [c["name"] for c in out] + (unsigned[:-room] if room else unsigned)
    # A copy that was changed or is gone stays listed, so people see it, until the ones from its time are gone too.
    names += [c["name"] for c in found["copies"] if c["state"] != OK and c["made_at"] < oldest_kept]
    removed = []
    for name in names:
        path = folder(cfg) / name
        if path.exists():
            removed.append(path)
        path.unlink(missing_ok=True)
        backup_signing.beside(path).unlink(missing_ok=True)
    found["copies"] = [c for c in found["copies"] if c["name"] not in names]
    found["old"] = [n for n in found["old"] if n not in names and (folder(cfg) / n).exists()]
    return removed


def recent(cfg, within: timedelta, now: datetime | None = None) -> dict | None:
    """The newest copy this worker made, when it's from the last ``within`` and still what was signed (its file
    is read again). For a server job that would otherwise make a second one beside it."""
    newest = next(iter(good(record(cfg))), None)
    if newest is None or (now or datetime.now(UTC)) - datetime.fromisoformat(newest["made_at"]) > within:
        return None
    return newest if backup_signing.matches(folder(cfg) / newest["name"], newest) else None


def newest_signed(where: Path, cfg) -> Path | None:
    """The newest copy in another folder (an off-site copy put back, say) by what the signatures say, whether or
    not the copy itself is there yet: ``<name>.sig`` is enough. None when no signature there is this worker's."""
    keys = backup_signing.signer(cfg)
    signed = []
    for path in where.glob(f"{backups.BACKUP_PREFIX}*{backup_signing.SUFFIX}"):
        copy = path.with_name(path.name[: -len(backup_signing.SUFFIX)])
        if _is_name(copy.name) and (facts := backup_signing.claims(copy, keys)):
            signed.append((facts["made_at"], copy))
    return max(signed)[1] if signed else None


def verdict(copy: Path, cfg) -> tuple[bool | None, str]:
    """Whether ``copy`` is one this worker made, for the command line: True, False (it isn't what the worker
    made), or None when that can't be said, and why in words."""
    keys = backup_signing.signer(cfg)
    if keys is None:
        return (
            None,
            "Not checked whether the worker made this copy: only the worker's container has the signing key.",
        )
    # The worker's own list first: taking the signature away doesn't take the name off it.
    listed = next((c for c in (record(cfg, keys) or {"copies": []})["copies"] if c["name"] == copy.name), None)
    if listed is not None and not backup_signing.matches(copy, listed):
        return False, "This isn't the file the worker made with this name: it was changed or replaced."
    if not backup_signing.beside(copy).exists():
        if listed is not None:
            return True, f"In this worker's own list of the copies it made, at {listed['made_at']}."
        return None, "This copy isn't signed, so nothing says who made it or when."
    facts = backup_signing.claims(copy, keys)
    if facts is None:
        return False, "The signature beside this copy isn't for this file, or isn't by this worker's key."
    if not backup_signing.matches(copy, facts):
        return False, "This copy was changed after the worker signed it."
    return True, f"Signed by this worker, which made it at {facts['made_at']}."
