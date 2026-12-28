"""What ``restore`` on the server's command line keeps of the database it replaces. That database goes, and with it the
activity log and everyone's access: it's for when the portal can't be used (``carry_over.py`` keeps far more). But the
activity history (``events.py``) isn't in the database, so what was stored since the backup is still on disk:

* no new client gets a number, or an activity history key, that another one had;
* the history of clients the backup doesn't have stays for as long as a safety copy would, since restoring the
  ``pre-restore`` file brings them back and no backup holds it;
* no address counts as this server's until it's proven again: after a break-in the old server may still be running.
  What was found since the backup goes with the database, so each client's sign-ins by our app are read again;
* the copy of the activity log in cloud storage stays on, if there's storage in the backup too. The log is the backup's,
  so the copy starts again from what it has (``cloud_log.py``);
* data is kept for the longer of the backup's time and what was set before it, as after a restore from the portal.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime

from . import backup_copies, backups, carry_over, cloud_log, events, own_app, store
from .auditlog import older
from .db import transaction
from .restoring import KEEP_SAFETY
from .schedule import iso


@dataclass(frozen=True)
class Before:
    """The database that's about to be replaced."""

    last_client: int = 0
    last_key: int = 0  # of the activity history
    keys: frozenset[int] = frozenset()  # ...and those clients have
    left_out: dict[int, str] = field(default_factory=dict)  # by an earlier restore
    log_copied: bool = False  # to cloud storage
    kept_for: carry_over.KeptFor | None = None  # None: nobody has used it, or it can't be read


def look(cfg) -> Before:
    """Called before the restore."""
    if not cfg.db_path.exists():
        return Before()
    try:
        with closing(sqlite3.connect(f"{cfg.db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            used = conn.execute("SELECT 1 FROM tenants").fetchone()
            return Before(
                _last_client(conn),
                events.last_key(conn),
                _keys(conn),
                backup_copies.left_out(conn),
                cloud_log.wanted(conn),
                carry_over.kept_for(conn, cfg) if used else None,
            )
    except sqlite3.Error:  # damaged, which is what a restore is often for: go by what's on disk
        keys = frozenset()
        with suppress(sqlite3.Error, OSError):
            keys = frozenset(events.keys_on_disk(cfg.db_path.parent / backups.EVENTS))
        return Before(last_key=max(keys, default=0), keys=keys)


def keep(conn, cfg, before: Before) -> carry_over.Longer:
    """Called on the restored database, which can be of any older version."""
    until = iso(datetime.now(UTC) + KEEP_SAFETY)
    left = {**backup_copies.left_out(conn), **before.left_out, **dict.fromkeys(before.keys, until)}
    here = _keys(conn)
    with transaction(conn):
        own_app.start_again(conn)
        older.start_again(conn)
        backup_copies.store_setting(conn, own_app.RESTORED, iso(datetime.now(UTC)))
        if before.log_copied and _has_storage(conn):
            cloud_log.switch(conn, True)
        if before.last_client > _last_client(conn):
            backup_copies.store_setting(conn, store.LAST_TENANT_ID, str(before.last_client))
        if before.last_key > events.last_key(conn):
            backup_copies.store_setting(conn, events.LAST_KEY, str(before.last_key))
        backup_copies.store_setting(
            conn, backup_copies.LEFT_OUT, json.dumps({k: v for k, v in left.items() if k not in here})
        )
    return carry_over.keep_longer(conn, cfg, before.kept_for) if before.kept_for else carry_over.Longer()


def _has_storage(conn) -> bool:
    there = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'backup_destinations'").fetchone()
    return there is not None and conn.execute("SELECT 1 FROM backup_destinations").fetchone() is not None


def _last_client(conn) -> int:
    """The highest number a client has had. As in ``store.create_tenant``, the activity log's stand in until one is
    noted."""
    return conn.execute(
        "SELECT MAX(COALESCE((SELECT MAX(id) FROM tenants), 0), COALESCE((SELECT CAST(value AS INTEGER) FROM settings"
        " WHERE key = ?), (SELECT MAX(tenant_id) FROM audit_log), 0))",
        (store.LAST_TENANT_ID,),
    ).fetchone()[0]


def _keys(conn) -> frozenset[int]:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'event_tenants'").fetchone():
        return frozenset()  # from before the activity history
    return frozenset(r[0] for r in conn.execute("SELECT id FROM event_tenants"))
