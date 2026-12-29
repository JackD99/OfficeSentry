"""Closing Office Sentry: locked down by an Administrator, or while something else needs it shut (a restore).

Each reason is one small file, ``<data folder>/closed/<reason>.json``, not a row in the database: restoring a backup
replaces the database and must not lift a lockdown, and two reasons can hold at once without either overwriting
the other. While any is there:

* the portal lets in only who ``may_enter`` (``web/gate.py``), and answers the API with 503;
* the worker sends nothing but its own security and system alerts (``quiet``: ``mailer.send``, ``alerts.deliver``),
  runs only ``OPEN_TASKS`` and ``OPEN_JOBS``, and collects only if a lockdown says so (``collecting``). No domain
  registry is asked anything (``domain_lookups.asks``).

A lockdown can't shut everyone out for good. Any Administrator who can sign in may lift it; narrowed to one person,
it opens to every Administrator again if that account can no longer sign in (``may_enter``). From the server,
``python -m officesentry lockdown --off`` lifts it without signing in, as does deleting the file.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

from .db import utcnow

FOLDER = "closed"
LOCKDOWN = "lockdown"  # {"at", "by", "only": account ID or None, "collect": bool}
RESTORE = "restore"  # {"at", "by"}: nobody gets in until whatever put it there takes it away
REASONS = (LOCKDOWN, RESTORE)
# Not closed, but nothing goes out: after a restore, until an Administrator has looked things over (restoring.py).
# {"at", "by", "restore": its id}. People get in, and clients are collected.
HOLD = "hold"
HELD_TASKS = ("approve", "send_schedule", "service_task", "documentation")
HELD_JOBS = ("email_delivery", "autotask_retries", "connectwise_retries", "halopsa_retries", "documentation", "leavers")
# Background work that goes on during a lockdown: it sends nothing to anyone outside, and a copy of the database
# from now is evidence. With any other reason, none does. The copy of the activity log goes only where it went before.
# Checking a sign-in is how an Administrator puts a replacement certificate to work. It reads only the organisation's
# name. One for a client that succeeds records the consent and queues a first collection, which runs only while
# the lockdown still collects.
OPEN_TASKS = ("backup", "erase", "signin_check", "restore_look", "cloud_log")
OPEN_JOBS = (
    "portal_alerts",
    "outside_services",
    "system_alerts",
    "nightly_backup",
    "cloud_log",
    "state_history",
    "pack_snapshots",
)


def _path(data_dir: Path, reason: str) -> Path:
    if reason not in (*REASONS, HOLD):
        raise ValueError(f"unknown reason {reason!r}")
    return Path(data_dir) / FOLDER / f"{reason}.json"


def closed(data_dir: Path) -> dict[str, dict]:
    """Why Office Sentry is closed now: each reason and what its file says, or {} when it's open. A file that can't be
    read still closes it."""
    found = {}
    for reason in REASONS:
        try:
            details = json.loads(_path(data_dir, reason).read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            details = {}
        found[reason] = details if isinstance(details, dict) else {}
    return found


def close(data_dir: Path, reason: str, by: str, **details) -> None:
    """Close it for ``reason``, or change that reason's details. Written whole, then moved into place."""
    path = _path(data_dir, reason)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"at": utcnow(), "by": by, **details}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def lift(data_dir: Path, reason: str) -> bool:
    """Take one reason away. Returns whether it was there. Any other keeps it closed."""
    try:
        _path(data_dir, reason).unlink()
    except FileNotFoundError:
        return False
    return True


def hold(data_dir: Path, by: str, restore: str) -> None:
    """Keep emails, alerts and tickets back, and delete nothing for being old, until ``let_go``."""
    close(data_dir, HOLD, by, restore=restore)


def let_go(data_dir: Path, restore: str | None = None) -> bool:
    """End the hold, or with ``restore`` only the one that restore put there."""
    if restore is not None and _held_by(data_dir) != restore:
        return False
    return lift(data_dir, HOLD)


def _held_by(data_dir: Path) -> str | None:
    try:
        return json.loads(_path(data_dir, HOLD).read_text(encoding="utf-8"))["restore"]
    except (OSError, ValueError, LookupError, TypeError):
        return None


def holding(data_dir: Path) -> bool:
    return _path(data_dir, HOLD).exists()


def _folder_of(conn: sqlite3.Connection) -> Path | None:
    """The data folder of the database ``conn`` is open on."""
    file = conn.execute("PRAGMA database_list").fetchone()[2]
    return Path(file).parent if file else None


def quiet(conn: sqlite3.Connection) -> bool:
    """Whether nothing may be sent but security and system alerts."""
    folder = _folder_of(conn)
    return folder is not None and (bool(closed(folder)) or holding(folder))


def why_quiet(conn: sqlite3.Connection) -> str:
    """For whoever pressed Send while it's ``quiet``."""
    if closed(_folder_of(conn)):
        return "Office Sentry is locked down, so only security alerts are sent"
    return "Emails are paused after a restore, until an Administrator finishes the list under Settings, Backups"


def collecting(data_dir: Path) -> bool:
    """Whether clients are still collected. Collection only reads, so a lockdown leaves it on unless told not to."""
    found = closed(data_dir)
    return not found or (set(found) == {LOCKDOWN} and found[LOCKDOWN].get("collect", True) is not False)


# With less room than this, nothing more is read from Microsoft until there is some again. A disk filled to the last
# byte can't record who signs in, what was sent or that the worker is alive, nor send the alert that says why.
ROOM = 200 * 2**20
ROOM_ON_DISK = 50 * 2**20  # of it, for the files written beside the database whatever room there is inside


def room(conn: sqlite3.Connection) -> int | None:
    """Bytes free for collected data: on the disk, and inside the database file, which reuses what was deleted before
    it grows. None when there's too little to go on reading clients."""
    folder = _folder_of(conn)
    if folder is None:
        return ROOM
    on_disk = _free(folder)
    pages, size = (conn.execute(f"PRAGMA {what}").fetchone()[0] for what in ("freelist_count", "page_size"))
    free = on_disk + pages * size
    return free if on_disk >= ROOM_ON_DISK and free >= ROOM else None


def _free(folder: Path) -> int:
    return shutil.disk_usage(folder).free


def open_tasks(data_dir: Path) -> tuple[str, ...] | None:
    """The kinds of background task that may run now; None for every kind."""
    if found := closed(data_dir):
        return OPEN_TASKS if set(found) == {LOCKDOWN} else ()
    if not holding(data_dir):
        return None
    from .tasks import HANDLERS  # it needs this module

    return tuple(kind for kind in HANDLERS if kind not in HELD_TASKS)


def open_jobs(data_dir: Path) -> tuple[str, ...] | None:
    """The periodic jobs that may run now; None for every one."""
    if found := closed(data_dir):
        return OPEN_JOBS if set(found) == {LOCKDOWN} else ()
    if not holding(data_dir):
        return None
    from .schedule import PERIODIC

    return tuple(name for name in PERIODIC if name not in HELD_JOBS)


def may_enter(conn: sqlite3.Connection, found: dict[str, dict], user) -> bool:
    """Whether ``user`` may use the portal while it's closed for ``found``."""
    if not found:
        return True
    if set(found) != {LOCKDOWN} or user["role"] != "admin" or user["disabled"]:
        return False
    only = found[LOCKDOWN].get("only")
    if only is None or only == user["id"]:
        return True
    # Narrowed to someone who can't sign in any more (disabled, deleted, or no longer an Administrator).
    return (
        conn.execute("SELECT 1 FROM users WHERE id = ? AND role = 'admin' AND disabled = 0", (only,)).fetchone() is None
    )
