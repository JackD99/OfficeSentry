"""The risky changes somebody asked to be told about (``activity_alerts.py``), kept from when one is first read until it
has been sent (``change_alerts``, migration 0093).

Both the night's collection and the reads through the day (``daytime.py``) put what they find here, under Microsoft's
own number for the change, and send what's waiting. Whichever comes across it second finds it here already, so it's
sent once. One that no destination takes is tried again for ``GIVE_UP_AFTER``, then marked dropped.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta

from .devices import parse_ts
from .store import atomic
from .times import ISO

RETRY = timedelta(minutes=30)
RETRY_MAX = timedelta(hours=4)
GIVE_UP_AFTER = timedelta(days=3)
KEEP_DAYS = 45  # longer than Microsoft keeps the directory audit log (30 days), so none is found and sent again


def note(conn, tenant_id: int, changes, now: datetime) -> int:
    """Keep ``changes`` (as ``activity_alerts.match`` makes them) to be sent. Returns how many weren't known already."""
    at = now.strftime(ISO)
    rows = [
        (tenant_id, c.record["_id"], c.kind, c.level, c.text, json.dumps(c.record), at, at)
        for c in changes
        if c.record.get("_id")
    ]
    if not rows:
        return 0
    with atomic(conn):
        before = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO change_alerts (tenant_id, event_id, kind, severity, text, event, noted_at, try_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        return conn.total_changes - before


def known(conn, tenant_id: int) -> set[str]:
    """Microsoft's number for each change kept here, and for those told as part of another."""
    out: set[str] = set()
    for r in conn.execute(
        "SELECT event_id, json_extract(event, '$.told_with') AS others FROM change_alerts WHERE tenant_id = ?",
        (tenant_id,),
    ):
        out.update((r["event_id"], *json.loads(r["others"] or "[]")))
    return out


def waiting(conn, tenant_id: int, due: datetime | None = None) -> list:
    """The client's changes still to be sent, oldest first: all of them, or those ``due`` by then."""
    return conn.execute(
        "SELECT * FROM change_alerts WHERE tenant_id = ? AND state = 'waiting' AND try_at <= ?"
        " ORDER BY json_extract(event, '$.time'), id",
        (tenant_id, due.strftime(ISO) if due else "9999"),
    ).fetchall()


def due(conn, now: datetime) -> list[int]:
    """The clients with something to send now."""
    rows = conn.execute(
        "SELECT tenant_id, MIN(try_at) FROM change_alerts WHERE state = 'waiting' AND try_at <= ?"
        " GROUP BY tenant_id ORDER BY 2",
        (now.strftime(ISO),),
    )
    return [r["tenant_id"] for r in rows]


def _mark(conn, rows, assign: str, *values) -> None:
    with atomic(conn):
        conn.executemany(f"UPDATE change_alerts SET {assign} WHERE id = ?", [(*values, r["id"]) for r in rows])


def together(conn, rows) -> str:
    """These go out as one message, now and each time it's tried again. Returns the message's name."""
    name = secrets.token_hex(8)
    _mark(conn, rows, "batch = ?", name)
    return name


def sent(conn, rows, now: datetime) -> None:
    _mark(conn, rows, "state = 'sent', state_at = ?, failing_since = NULL", now.strftime(ISO))


def drop(conn, rows, now: datetime) -> None:
    """These aren't going anywhere. They're remembered, so the next read doesn't find them new."""
    _mark(conn, rows, "state = 'dropped', state_at = ?", now.strftime(ISO))


def next_try(failing_since: str | None, now: datetime) -> tuple[str, str] | None:
    """(failing since, when to try again) for an alert no destination took: later the longer it lasts, or None once that
    has gone on for ``GIVE_UP_AFTER``."""
    since = parse_ts(failing_since) or now
    if now - since >= GIVE_UP_AFTER:
        return None
    wait = min(max(RETRY, (now - since) / 2), RETRY_MAX)
    return since.strftime(ISO), (now + wait).strftime(ISO)


def failed(conn, rows, now: datetime) -> int:
    """No destination took these: try again later (``next_try``), or drop them. Returns how many were dropped."""
    given_up = []
    with atomic(conn):
        for r in rows:
            if again := next_try(r["failing_since"], now):
                _mark(conn, [r], "failing_since = ?, try_at = ?", *again)
            else:
                given_up.append(r)
        drop(conn, given_up, now)
    return len(given_up)


def hold(conn) -> None:
    """Nothing may be sent for now (a lockdown, or after a restore): what's waiting waits, and none of that counts
    towards giving up."""
    late = "state = 'waiting' AND failing_since IS NOT NULL"
    if conn.execute(f"SELECT 1 FROM change_alerts WHERE {late} LIMIT 1").fetchone():
        conn.execute(f"UPDATE change_alerts SET failing_since = NULL WHERE {late}")


def prune(conn, now: datetime) -> int:
    """The daily pass: what was sent or dropped a while ago."""
    edge = (now - timedelta(days=KEEP_DAYS)).strftime(ISO)
    return conn.execute("DELETE FROM change_alerts WHERE state <> 'waiting' AND noted_at < ?", (edge,)).rowcount
