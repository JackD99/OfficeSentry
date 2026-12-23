"""What one member of staff has seen on Today (``home.today``): the lines they opened or marked as seen.

Opening Today marks nothing, so a page left half read is the same afterwards. A line is new until its reader opens it
or marks it as seen, and it's new again when something is added to it: a finding of that check found later, one more
deadline, a collection that worked and then failed again, a snooze that ended (``home._is_new``). Marking changes
nothing for anyone else, nor the finding or collection itself.

Kept by person, client and line in ``today_seen`` (migration 0072). Not on the public demo, where every visitor is
the same account.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

ISO = "%Y-%m-%dT%H:%M:%SZ"


@dataclass(frozen=True)
class Row:
    at: str  # when it was seen (ISO, UTC)
    parts: frozenset[str] = frozenset()  # what the line was about then (home.Entry.parts)


@dataclass(frozen=True)
class Seen:
    """One person's marks, by (tenant id, line)."""

    base: datetime  # anything older was there before their first visit
    rows: dict[tuple[int, str], Row]

    def fresh(self, tenant_id: int, key: str, at: str, woke: str = "") -> bool:
        """Whether something that happened ``at`` (ISO) on this line is new to them. ``woke`` is when the line's last
        snooze ended."""
        row = self.rows.get((tenant_id, key))
        return at >= self.base.strftime(ISO) if row is None else max(at, woke) > row.at


def marks(parts: Iterable[str]) -> frozenset[str]:
    """Short hashes of what a line is about: enough to tell one from another, and nothing of a client's is kept."""
    return frozenset(hashlib.sha256(p.encode()).hexdigest()[:10] for p in parts)


def load(conn, user_id: int, base: datetime) -> Seen:
    rows = conn.execute("SELECT * FROM today_seen WHERE user_id = ?", (user_id,)).fetchall()
    return Seen(base, {(r["tenant_id"], r["item_key"]): Row(r["seen_at"], frozenset(r["parts"].split())) for r in rows})


def mark(conn, user_id: int, lines: Iterable, at: datetime) -> int:
    """Mark ``lines`` (``home.Entry``) as seen by this person when the page they read was made. Returns how many."""
    rows = [(user_id, e.tenant["id"], e.seen_key, at.strftime(ISO), " ".join(sorted(e.parts))) for e in lines]
    conn.executemany(
        "INSERT INTO today_seen (user_id, tenant_id, item_key, seen_at, parts) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (user_id, tenant_id, item_key) DO UPDATE SET seen_at = excluded.seen_at, parts = excluded.parts",
        rows,
    )
    return len(rows)


def forget(conn, user_id: int, tenant_id: int, key: str) -> None:
    """Make a line new to this person again."""
    conn.execute(
        "DELETE FROM today_seen WHERE user_id = ? AND tenant_id = ? AND item_key = ?", (user_id, tenant_id, key)
    )
