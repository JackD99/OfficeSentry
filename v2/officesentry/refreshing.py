"""Refresh now, on one client's report: reads that report's own data sources again, for whoever may collect data.

It queues ordinary runs (``store.enqueue_run``), so what they find counts as any other collection does. What this adds
is how often. A source can be asked for ``QUICK`` (5 minutes) after it was last read, or ``COSTLY`` (an hour) when
reading it takes a request for each person, mailbox or device. That's told from how many requests its last read made,
so a client of ten people doesn't wait as one of ten thousand does. The limit is the client's, whoever asks.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import store
from .collectors import REGISTRY
from .collectors.base import for_tenant
from .times import parse_iso

QUICK = timedelta(minutes=5)
COSTLY = timedelta(hours=1)
MANY = 50  # requests; more than this makes a source a costly one
# Microsoft answers for people's last sign-ins ten times a minute, for all clients together.
ALWAYS_COSTLY = frozenset({"users"})


@dataclass(frozen=True)
class Offer:
    due: tuple[str, ...] = ()  # the sources that can be read again now
    reading: tuple[str, ...] = ()  # being read, or next in the queue because somebody asked
    waiting: tuple[tuple[str, datetime], ...] = ()  # read too recently, and when each can be read again
    failed: tuple[str, ...] = ()  # the titles of those whose last read somebody asked for, and which failed

    @property
    def again(self) -> datetime | None:
        """When the first of those waiting can be read again."""
        return min((at for _, at in self.waiting), default=None)

    def __bool__(self) -> bool:
        return bool(self.due or self.reading or self.waiting)


def offer(conn, tenant, collectors: Iterable[str], now: datetime) -> Offer:
    """What Refresh now can do for a report that reads ``collectors``."""
    keys = [k for k in for_tenant(conn, tenant) if k in set(collectors)]
    rows = conn.execute(
        "SELECT r.*, d.read_at AS by_day FROM json_each(?) c JOIN runs r ON r.id = (SELECT MAX(id) FROM runs"
        " WHERE tenant_id = ? AND collector = c.value AND status != 'cancelled')"
        " LEFT JOIN day_reads d ON d.tenant_id = r.tenant_id AND d.collector = r.collector",
        (json.dumps(keys), tenant["id"]),
    )
    last = {r["collector"]: r for r in rows}
    due, reading, waiting, failed = [], [], [], []
    for key in keys:
        run = last.get(key)
        if run is None:
            due.append(key)
        elif run["status"] == "running" or (run["status"] == "queued" and run["priority"] >= store.PRIORITY_WAITING):
            reading.append(key)
        elif run["status"] == "queued":  # the night's, behind other clients': asking brings it forward
            due.append(key)
        else:
            if run["status"] == "failed" and run["trigger"] == "manual":
                failed.append(REGISTRY[key].title)
            read = max(at for at in (run["finished_at"] or run["created_at"], run["by_day"]) if at)
            costly = key in ALWAYS_COSTLY or (run["requests"] or 0) > MANY
            again = parse_iso(read) + (COSTLY if costly else QUICK)
            if again <= now:
                due.append(key)
            else:
                waiting.append((key, again))
    return Offer(tuple(due), tuple(reading), tuple(waiting), tuple(failed))


def ask(conn, tenant, collectors: Iterable[str], username: str, now: datetime) -> Offer:
    """Queue what's due, and return the offer as it stood: ``due`` is what was queued."""
    found = offer(conn, tenant, collectors, now)
    for key in found.due:
        store.enqueue_run(conn, tenant["id"], key, requested_by=username)
    return found
