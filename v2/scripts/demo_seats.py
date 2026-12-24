"""Seats to bill in the demos: what's agreed with most clients, near what they have, one account decided by hand, and
last month recorded as it was billed. The first client has more people than agreed, which is what the page is for."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from officesentry import seat_records, seats, store

# How far what's agreed is below what the client has now: (people, computers). Clients past the end have nothing agreed.
SHORT = ((3, 1), (0, 0), (-2, 0), (0, 0), (1, 2), (0, 0), (0, -1), (0, 0))
PRICES = {seats.PEOPLE: 2750, seats.COMPUTERS: 1200}


def fill(db, ids: list[int], user: str = "demo", now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    this = seats.month_of(now)
    last, since = seats.shift(this, -1), seats.shift(this, -8)
    for at, short in zip(ids, SHORT, strict=False):
        tenant = store.get_tenant(db, at)
        counts = seats.count(db, tenant, this, seats.rules(db, at), seat_records.choices(db, at), now)
        for line, less in zip((seats.PEOPLE, seats.COMPUTERS), short, strict=True):
            count = counts[line].count if line in counts else None
            if count:
                seat_records.agree(db, at, line, since, max(count - less, 1), PRICES[line], user)
        moved = _to_month_end(db, at, last)
        found = seat_records.work_out(db, tenant, last, now)
        db.executemany("UPDATE runs SET finished_at = ? WHERE id = ?", moved)
        if any(f.count is not None for f in found.figures.values()):
            seat_records.record(db, tenant, found, user)
    guest = seats.count(db, store.get_tenant(db, ids[0]), this, seats.rules(db), {}, now).get(seats.PEOPLE)
    item = next((i for i in guest.left_out if i.reason == "service"), None) if guest else None
    if item:
        seat_records.choose(db, ids[0], item, seats.PEOPLE, False, "Not a person: the client confirmed it", user)
    recorded = f"{this}-01T09:12:00Z"
    db.execute("UPDATE seat_months SET recorded_at = ? WHERE recorded_at > ?", (recorded, recorded))
    db.execute("UPDATE seat_agreements SET set_at = ?", (f"{since}-01T10:05:00Z",))


def _to_month_end(db, tenant_id: int, month: str) -> list[tuple[str, int]]:
    """The demo collects a few times, not nightly, so a month rarely ends with a collection. Have the month's last ones
    finish at its end while it's recorded. Returns when each did finish, to put back."""
    rows = db.execute(
        "SELECT id, MAX(finished_at) AS at FROM runs WHERE tenant_id = ? AND substr(finished_at, 1, 7) = ?"
        " AND status = 'succeeded' AND collector IN ('users', 'tenant_profile', 'mailboxes', 'devices')"
        " GROUP BY collector",
        (tenant_id, month),
    ).fetchall()
    end = f"{seats.month_end(month) - timedelta(hours=1):%Y-%m-%dT%H:%M:%SZ}"
    db.executemany("UPDATE runs SET finished_at = ? WHERE id = ?", [(end, r["id"]) for r in rows])
    return [(r["at"], r["id"]) for r in rows]
