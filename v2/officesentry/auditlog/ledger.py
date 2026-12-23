"""What the audit log add-on found that's worth an alert (``audit_alerts``, migration 0077), kept from when the
record is read until it has been sent.

``watch.py`` puts each one here before the feed's position is saved, so nothing that was read can be forgotten, and
``audit_alerts.py`` sends what's waiting. One row per thing found: identical ones are put on one line only when the
message is written, so a count is never lost.

The severity says how soon: ``high`` is sent as soon as it's read, anything else with the night's message, or after
``MEDIUM_WAITS`` if no night came round. One that no destination takes is tried again (``failed``) for
``GIVE_UP_AFTER``, not counting time when nothing could be sent (``hold``), then marked dropped.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..db import utcnow
from ..devices import parse_ts
from ..store import atomic

STOPPED = "stopped"  # not something in the audit log: the audit log can't be read any more
STOPPED_TEXT = "Office Sentry can't read this client's audit log any more"
MEDIUM_WAITS = timedelta(hours=26)
RETRY = timedelta(minutes=30)
RETRY_MAX = timedelta(hours=4)
GIVE_UP_AFTER = timedelta(days=3)
KEEP_DAYS = 30  # longer than Microsoft's feed can bring a record back (7 days), so none is sent twice


@dataclass
class Alert:
    key: str  # the same however often it's read: "record:<id>", "mass:<who>:<start>:<n>", "mailbox:<who>:<whose>:<ts>"
    kind: str  # a watch.KINDS key, or STOPPED
    severity: str  # "high": straight away; "medium": in the night's message
    text: str  # "Inbox rule created on jo@contoso.com: Move it"
    actor: str
    time: str  # when it happened, or the last of it (UTC, ISO)
    detail: str = ""  # what a rule does, where forwarding goes, how many records
    ip: str = ""
    about: str = ""  # what tells repeats of its kind apart
    n: int = 1  # files a mass delete's alert names
    started: str = ""  # when the first of them happened; left empty, ``time``


def iso(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def save(conn, tenant_id: int, found: list[Alert], now: datetime | None = None) -> int:
    """Keep what a read found, to be sent. Returns how many weren't known already."""
    if not found:
        return 0
    now = now or datetime.now(UTC)
    with atomic(conn):
        before = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO audit_alerts (tenant_id, key, kind, severity, about, text, actor, detail, ip, n,"
            " started_at, happened_at, created_at, try_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    tenant_id,
                    a.key,
                    a.kind,
                    a.severity,
                    a.about,
                    a.text,
                    a.actor,
                    a.detail,
                    a.ip,
                    a.n,
                    a.started or a.time,
                    a.time,
                    iso(now),
                    iso(now if a.severity == "high" else now + MEDIUM_WAITS),
                )
                for a in found
            ],
        )
        return conn.total_changes - before


def stopped(conn, tenant_id: int, why: str, now: datetime | None = None) -> None:
    """The client's audit log can't be read any more, so nothing in it can alert: say that instead. Once for each
    time it stops, whoever notices (a day read or the night's collection): the key is the last read that worked."""
    now = now or datetime.now(UTC)
    row = conn.execute("SELECT read_at, started_at FROM audit_feeds WHERE tenant_id = ?", (tenant_id,)).fetchone()
    since = (row["read_at"] or row["started_at"] or "") if row else ""
    save(conn, tenant_id, [Alert(f"{STOPPED}:{since}", STOPPED, "high", STOPPED_TEXT, "", iso(now), why)], now)


def last_about(conn, tenant_id: int, kind: str, about: str, start: datetime, end: datetime | None = None):
    """The latest alert of this kind about the same thing that reaches into ``start`` to ``end``, sent or not."""
    return conn.execute(
        "SELECT * FROM audit_alerts WHERE tenant_id = ? AND kind = ? AND about = ? AND happened_at >= ?"
        " AND started_at <= ? ORDER BY happened_at DESC, n DESC LIMIT 1",
        (tenant_id, kind, about, iso(start), iso(end) if end else "9999"),
    ).fetchone()


def waiting(conn, tenant_id: int, due: datetime | None = None) -> list:
    """The client's alerts still to be sent, worst and then oldest first: all of them, or those ``due`` by then."""
    return conn.execute(
        "SELECT * FROM audit_alerts WHERE tenant_id = ? AND state = 'waiting' AND try_at <= ?"
        " ORDER BY severity <> 'high', happened_at, id",
        (tenant_id, iso(due) if due else "9999"),
    ).fetchall()


def due(conn, now: datetime) -> list[int]:
    """The clients with something to send now."""
    return [
        r["tenant_id"]
        for r in conn.execute(
            "SELECT tenant_id, MIN(try_at) FROM audit_alerts WHERE state = 'waiting' AND try_at <= ?"
            " GROUP BY tenant_id ORDER BY 2",
            (iso(now),),
        )
    ]


def together(conn, rows) -> str:
    """These go out as one message, now and each time it's tried again. Returns the message's name."""
    name = secrets.token_hex(8)
    _mark(conn, rows, "batch = ?", name)
    return name


def _mark(conn, rows, assign: str, *values) -> None:
    with atomic(conn):
        conn.executemany(f"UPDATE audit_alerts SET {assign} WHERE id = ?", [(*values, r["id"]) for r in rows])


def sent(conn, rows) -> None:
    _mark(conn, rows, "state = 'sent', state_at = ?, failing_since = NULL", utcnow())


def forget(conn, rows) -> None:
    """Nobody asked to be told about these, so they aren't kept."""
    with atomic(conn):
        conn.executemany("DELETE FROM audit_alerts WHERE id = ?", [(r["id"],) for r in rows])


def failed(conn, rows, now: datetime) -> int:
    """No destination took these: try again later, less often the longer it lasts, or drop them once that has gone
    on for ``GIVE_UP_AFTER``. Returns how many were dropped."""
    dropped = []
    with atomic(conn):
        for r in rows:
            since = parse_ts(r["failing_since"]) or now
            if now - since >= GIVE_UP_AFTER:
                dropped.append(r)
                continue
            wait = min(max(RETRY, (now - since) / 2), RETRY_MAX)
            conn.execute(
                "UPDATE audit_alerts SET failing_since = ?, try_at = ? WHERE id = ?",
                (iso(since), iso(now + wait), r["id"]),
            )
        _mark(conn, dropped, "state = 'dropped', state_at = ?", utcnow())
    return len(dropped)


def hold(conn) -> None:
    """Nothing may be sent for now (a lockdown, or after a restore): what's waiting waits, and none of that counts
    towards giving up."""
    late = "state = 'waiting' AND failing_since IS NOT NULL"
    if conn.execute(f"SELECT 1 FROM audit_alerts WHERE {late} LIMIT 1").fetchone():
        conn.execute(f"UPDATE audit_alerts SET failing_since = NULL WHERE {late}")


def delete(conn, tenant_id: int) -> int:
    return conn.execute("DELETE FROM audit_alerts WHERE tenant_id = ?", (tenant_id,)).rowcount


def prune(conn, now: datetime | None = None) -> int:
    """The daily pass: what was sent or dropped a while ago."""
    edge = iso((now or datetime.now(UTC)) - timedelta(days=KEEP_DAYS))
    return conn.execute("DELETE FROM audit_alerts WHERE state <> 'waiting' AND created_at < ?", (edge,)).rowcount
