"""When somebody leaves a client, as the client told the team, and whether their account was closed when they went.

A client says on Monday that someone leaves on Friday. The team writes the day and a note on the person's page
(``web/leaving.py``), Coming up lists them with what they leave behind (``upcoming._leavers``), and the first read of
the client's accounts after their last day says whether they can still sign in. If they can, they're on Coming up and
Today as something to do now, and whoever looks after it is emailed once (``leaver_alerts.py``).

It's written in Office Sentry alone: nothing at the client changes. Who looks after somebody's leaving is who the item
is handed to (``item_states.py``), and what was done once they'd gone is their page's own record
(``reports/profile/leaver_record.py``). That someone is leaving isn't for everybody, so only staff who can open the
client's People see any of it.

The last day ends at midnight where the MSP is. A read that began before then says nothing about the day after.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from . import formatting
from .db import transaction
from .devices import parse_ts
from .snapshot import TenantSnapshot
from .times import ISO

NEEDS = "reports.people"  # what it takes to see that somebody is leaving
KIND = "Leaver"  # the item's type on Coming up (``upcoming.TYPES``)
MAX_NOTE = 500
EARLIEST = timedelta(days=31)  # how long ago a last day can be: a client also says so afterwards
LATEST = timedelta(days=366)
KEPT = timedelta(days=90)  # after the last day, once the account is closed

# How it stands.
LEAVING = "leaving"  # their last day isn't over
OPEN = "open"  # it's over, and they could still sign in when the accounts were last read
UNCHECKED = "unchecked"  # it's over, and the accounts haven't been read since
CLOSED = "closed"  # sign-in is blocked
GONE = "gone"  # the account isn't there any more


@dataclass(frozen=True)
class Leaving:
    id: int
    tenant_id: int
    user_id: str
    last_day: date
    note: str
    said_by: str
    said_at: str
    looked_at: int | None
    told_at: str | None

    @property
    def key(self) -> str:
        """The item's key on Coming up, which who looks after it is kept under."""
        return key_of(self.user_id)


def key_of(user_id: str) -> str:
    return f"due:{KIND}:{user_id}"


def is_key(key: str) -> bool:
    """Whether a line of Today or Coming up, by its key, is about people leaving."""
    return key == f"due:{KIND}" or key.startswith(f"due:{KIND}:")


def in_log(action: str, detail: str | None) -> bool:
    """Whether a line of the activity log is about somebody leaving."""
    return action.startswith("leaving_date_") or f"due:{KIND}" in (detail or "")


def local_day(now: datetime) -> date:
    """The day it is where the MSP is."""
    return now.astimezone(formatting.current().tz).date()


def over_at(last_day: date) -> datetime:
    """When somebody's last day is over, in UTC."""
    return datetime.combine(last_day + timedelta(days=1), time(), tzinfo=formatting.current().tz).astimezone(UTC)


def from_row(row) -> Leaving:
    return Leaving(**{**dict(row), "last_day": date.fromisoformat(row["last_day"])})


def of_client(conn, tenant_id: int) -> list[Leaving]:
    """Everyone at a client with a leaving date, soonest first."""
    rows = conn.execute("SELECT * FROM leaving_dates WHERE tenant_id = ? ORDER BY last_day, id", (tenant_id,))
    return [from_row(r) for r in rows]


def of_person(conn, tenant_id: int, user_id: str) -> Leaving | None:
    row = conn.execute(
        "SELECT * FROM leaving_dates WHERE tenant_id = ? AND user_id = ?", (tenant_id, user_id)
    ).fetchone()
    return from_row(row) if row else None


def keys(conn, tenant_ids: Iterable[int]) -> set[tuple[int, str]]:
    """The client and key of everyone with a leaving date. Who looks after it stays, listed on Coming up or not."""
    ids = tuple(tenant_ids)
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT tenant_id, user_id FROM leaving_dates WHERE tenant_id IN ({marks})", ids)
    return {(r["tenant_id"], key_of(r["user_id"])) for r in rows}


def stamp(conn, tenant_id: int) -> list:
    """Changes when somebody's leaving is added or taken away."""
    rows = conn.execute("SELECT user_id FROM leaving_dates WHERE tenant_id = ? ORDER BY user_id", (tenant_id,))
    return [r["user_id"] for r in rows]


def parse_day(text: str, today: date) -> date | None:
    """The last day a form gives, or None when it isn't a day near enough to be one."""
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return None
    return day if today - EARLIEST <= day <= today + LATEST else None


def say(conn, tenant_id: int, user_id: str, last_day: date, note: str, by: str) -> None:
    """Keep the day and the note. Another day is checked, and told about, afresh."""
    conn.execute(
        "INSERT INTO leaving_dates (tenant_id, user_id, last_day, note, said_by, said_at) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (tenant_id, user_id) DO UPDATE SET"
        " looked_at = CASE WHEN last_day = excluded.last_day THEN looked_at END,"
        " told_at = CASE WHEN last_day = excluded.last_day THEN told_at END,"
        " last_day = excluded.last_day, note = excluded.note, said_by = excluded.said_by, said_at = excluded.said_at",
        (tenant_id, user_id, last_day.isoformat(), note[:MAX_NOTE], by, datetime.now(UTC).strftime(ISO)),
    )


def forget(conn, tenant_id: int, user_id: str) -> None:
    """Take the date away, with who was looking after it."""
    conn.execute("DELETE FROM leaving_dates WHERE tenant_id = ? AND user_id = ?", (tenant_id, user_id))
    conn.execute("DELETE FROM item_state WHERE tenant_id = ? AND item_key = ?", (tenant_id, key_of(user_id)))


def read_began(snap: TenantSnapshot) -> datetime | None:
    """When the last read of the client's accounts began: what it says is as old as that."""
    run = snap.runs.get("users")
    return parse_ts(run["started_at"] or run["finished_at"]) if run is not None else None


def account(snap: TenantSnapshot, user_id: str) -> dict | None:
    return next((u for u in snap.objects("users", "user") or [] if u["_id"] == user_id), None)


def state(last_day: date, enabled: bool | None, found: bool, began: datetime | None, whole: bool, now: datetime) -> str:
    """How somebody's leaving stands. ``enabled``, ``found`` and ``whole`` are what the last read of the accounts said:
    whether they can sign in (None when it didn't say), whether the account was there, and whether all were read."""
    if began is not None and not found and whole:
        return GONE
    if found and enabled is False:
        return CLOSED
    over = over_at(last_day)
    if now < over:
        return LEAVING
    return OPEN if began is not None and began >= over and found and enabled else UNCHECKED


def stands(snap: TenantSnapshot, leaving: Leaving, now: datetime) -> str:
    """``state`` from the client's stored data."""
    user, run = account(snap, leaving.user_id), snap.runs.get("users")
    enabled, whole = (user or {}).get("accountEnabled"), run is not None and run["status"] == "succeeded"
    return state(leaving.last_day, enabled, user is not None, read_began(snap), whole, now)


def prune(conn, now: datetime) -> int:
    """Forget who left ``KEPT`` ago or longer and can't sign in any more. One who still can stays until they can't."""
    before, gone = (local_day(now) - KEPT).isoformat(), 0
    ids = [r[0] for r in conn.execute("SELECT DISTINCT tenant_id FROM leaving_dates WHERE last_day < ?", (before,))]
    for tenant_id in ids:
        snap = TenantSnapshot(conn, conn.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone())
        old = [w for w in of_client(conn, tenant_id) if w.last_day.isoformat() < before]
        done = [w for w in old if stands(snap, w, now) in (CLOSED, GONE)]
        with transaction(conn):
            for w in done:
                forget(conn, tenant_id, w.user_id)
        gone += len(done)
    return gone
