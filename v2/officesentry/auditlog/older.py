"""Bring the audit records stored before 2.27 in line with what's stored now (``operations.stored``). Once, in the
daily pass (``worker._daily``), after the update.

First every monthly file is read and what would change is counted, and noted in the activity log. Only then are the
records rewritten, a small batch at a time. No event is deleted, and who, what and when stay as they were: what changes
is the rest of the record, and the line of text of an event whose text showed more than it does now.

Rewriting a record a second time changes nothing, and each month is noted when it's finished. So a pass that was
interrupted, or found a file busy or damaged, carries on the next day with the months that are left.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .. import events, packing
from ..db import audit, transaction, utcnow
from ..text import counted
from . import operations

log = logging.getLogger(__name__)

SETTING = "audit_addon.older_records"  # settings: how far this got, as JSON
BATCH = 500  # records in one transaction, so a collection writing the same file waits only a moment
STORE = "activity"


@dataclass
class Count:
    events: int = 0
    change: int = 0
    unreadable: int = 0  # left as they are

    def __add__(self, other: Count) -> Count:
        return Count(self.events + other.events, self.change + other.change, self.unreadable + other.unreadable)


def state(conn) -> dict:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTING,)).fetchone()
    try:
        found = json.loads(row["value"]) if row else {}
    except ValueError:
        found = {}
    return found if isinstance(found, dict) else {}


def _save(conn, now: dict) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTING, json.dumps(now, sort_keys=True)),
    )


def start_again(conn) -> None:
    """For a database just restored: the monthly files that came back with it may be older than what it says here."""
    conn.execute("DELETE FROM settings WHERE key = ?", (SETTING,))


def _as_now(record: dict, name: str, summary: str) -> tuple[bytes, str] | None:
    """The record and its line of text as they'd be stored today, or None when they already are."""
    kept = operations.stored(record)
    if kept == record:
        return None
    op = operations.OPERATIONS.get(name.lower())
    if op is not None and (op.group == "audit" or op.name == "UpdateInboxRules"):
        summary = operations.summary(record, op)
    return zlib.compress(json.dumps(kept, separators=(",", ":"), sort_keys=True).encode(), 6), summary


def _batches(db: sqlite3.Connection) -> Iterator[list[tuple]]:
    """Every event of a file, in the order of its key."""
    after: tuple = (-1, -1, b"")
    names = "(SELECT value FROM label WHERE label.id = activity.operation)"
    while True:
        rows = db.execute(
            f"SELECT tenant, ts, id, {names}, summary, detail FROM activity WHERE (tenant, ts, id) > (?, ?, ?)"
            " ORDER BY tenant, ts, id LIMIT ?",
            (*after, BATCH),
        ).fetchall()
        if not rows:
            return
        yield rows
        after = rows[-1][:3]


def _file(path: Path, rewrite: bool) -> Count:
    """Count what one month's file has to change and, with ``rewrite``, change it."""
    found = Count()
    with events._open(path, STORE) as db:
        if db is None:
            return found
        db.execute("PRAGMA secure_delete = ON")
        for rows in _batches(db):
            changes = []
            for tenant, ts, rid, name, summary, detail in rows:
                found.events += 1
                try:
                    record = json.loads(zlib.decompress(detail))
                except (zlib.error, ValueError, TypeError):
                    record = None
                if not isinstance(record, dict):
                    found.unreadable += 1
                elif (new := _as_now(record, name or "", summary)) is not None:
                    changes.append((*new, tenant, ts, rid, detail))
            found.change += len(changes)
            if rewrite and changes:
                with transaction(db, immediate=True):
                    db.executemany(
                        "UPDATE activity SET detail = ?, summary = ?"
                        " WHERE tenant = ? AND ts = ? AND id = ? AND detail = ?",
                        changes,
                    )
        if rewrite:
            # Rows that moved as events came in left pieces of themselves in the pages. A file written again has none.
            needed, free = packing.vacuum_room(db, path)
            if free < needed:
                raise sqlite3.OperationalError(f"{path.name} needs {needed // 2**20 + 1:,} MB free to be written again")
            packing.vacuum(db, path)
            # Until this, the file beside it has the pages as they were. Busy means it wasn't all written back.
            busy = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
            if busy:
                raise sqlite3.OperationalError(f"{path.name} was being read")
    return found


def count(conn) -> Count:
    """What there is to change. Changes nothing."""
    base = events.root(conn)
    return sum((_file(events._path(base, STORE, m), rewrite=False) for m in events.months(base, STORE)), Count())


def run(conn) -> bool:
    """Do what's left of it. True once it's all done."""
    now = state(conn)
    if now.get("finished"):
        return True
    base = events.root(conn)
    months = events.months(base, STORE)
    if "counted" not in now:
        found = count(conn)
        now = {"counted": utcnow(), "events": found.events, "change": found.change, "done": {}}
        with transaction(conn):
            _save(conn, now)
            if found.change:
                audit(
                    conn,
                    "worker",
                    "addon_records_counted",
                    detail=f"{found.change:,} of {counted(found.events, 'stored event')} to bring up to date; "
                    "none will be deleted",
                )
    left = False
    for month in months:
        if month in now["done"]:
            continue
        try:
            found = _file(events._path(base, STORE, month), rewrite=True)
        except sqlite3.Error as exc:
            log.warning("Couldn't bring the audit records of %s up to date (%s); trying again tomorrow", month, exc)
            left = True
            continue
        now["done"][month] = found.unreadable
        with transaction(conn):
            _save(conn, now)
    if left:
        return False
    if (rest := count(conn)).change:
        log.warning("%s still to bring up to date; trying again tomorrow", counted(rest.change, "audit record"))
        with transaction(conn):
            _save(conn, now | {"done": {}})
        return False
    changed, unreadable = now["change"], sum(now["done"].values())
    with transaction(conn):
        _save(conn, now | {"finished": utcnow()})
        if changed or unreadable:
            said = f"{counted(changed, 'stored event')} brought up to date, none deleted"
            if unreadable:
                said += f"; {unreadable:,} couldn't be read and were left as they were"
            audit(conn, "worker", "addon_records_updated", detail=said)
    return True
