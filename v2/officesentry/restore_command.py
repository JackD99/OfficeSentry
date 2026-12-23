"""What ``restore`` on the server's command line keeps of the database it replaces: how far its numbers had got. The
activity history (``events.py``) isn't in the database, so a restore leaves what was stored since the backup on disk.
Each client's rows there carry its key, and a key, like a client's number, only ever means one client."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from . import events, store
from .db import transaction


@dataclass(frozen=True)
class Before:
    """The database that's about to be replaced."""

    last_client: int = 0
    last_key: int = 0  # of the activity history


def look(db_path: Path) -> Before:
    """Called before the restore."""
    if not db_path.exists():
        return Before()
    try:
        with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            return Before(_last_client(conn), events.last_key(conn))
    except sqlite3.Error:  # damaged, which is what a restore is often for: ``events.tenant_key`` looks on disk too
        return Before()


def keep(conn, before: Before) -> None:
    """Called on the restored database, which can be of any older version."""
    with transaction(conn):
        if before.last_client > _last_client(conn):
            _store(conn, store.LAST_TENANT_ID, before.last_client)
        if before.last_key > events.last_key(conn):
            _store(conn, events.LAST_KEY, before.last_key)


def _last_client(conn) -> int:
    """The highest number a client has had. As in ``store.create_tenant``, the activity log's stand in until one is
    noted."""
    return conn.execute(
        "SELECT MAX(COALESCE((SELECT MAX(id) FROM tenants), 0), COALESCE((SELECT CAST(value AS INTEGER) FROM settings"
        " WHERE key = ?), (SELECT MAX(tenant_id) FROM audit_log), 0))",
        (store.LAST_TENANT_ID,),
    ).fetchone()[0]


def _store(conn, key: str, value: int) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )
