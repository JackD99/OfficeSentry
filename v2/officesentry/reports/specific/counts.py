"""How many rows each specific report has for a client, for the lists that show the number beside the name.

A list of a hundred of them can't build the reports they're from. So the worker counts a report's entries whenever it
builds that report (``precomputed.refresh``), in ``summary_cache``, one row per client and detail report. A count is
only shown while it's what the entry's page would say now: the row's fingerprint is the kept rows' (``kept_rows``), and
a reader who doesn't open everything the report draws on gets no number, because theirs may be smaller.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from .. import data_reports, kept_rows
from ..data_reports import DataReport
from ..precomputed import SPECIFIC, Allowance, Rows, queue_missing
from .entry import ENTRIES, Entry
from .judge import judge
from .said import urgent

WAIT = 0.8  # the seconds a list may spend on counts the worker hasn't got to


@dataclass(frozen=True)
class Count:
    n: int = 0
    urgent: int = 0  # of them, how many are flagged as needing somebody
    short: bool = False  # something it reads is missing, so there may be more
    problem: str = ""  # why it can't be told

    @property
    def known(self) -> bool:
        return not self.problem and (self.n > 0 or not self.short)


def of(report: DataReport, entry: Entry) -> Count:
    found = judge(report, entry)
    return Count(len(found.rows), urgent(found), bool(found.unsure or found.partly), found.problem)


def _from(report_key: str) -> list[Entry]:
    return [e for e in ENTRIES.values() if e.report == report_key]


def _packed(report: DataReport, entries: Iterable[Entry]) -> dict:
    """Mostly plain numbers, since there are thousands: [number, urgent, whether it may be short] where there's more to
    say than that, and words for why not."""
    found = {e.key: of(report, e) for e in entries}
    return {k: c.problem or ([c.n, c.urgent, int(c.short)] if c.short or c.urgent else c.n) for k, c in found.items()}


def _unpacked(kept) -> Count:
    if isinstance(kept, str):
        return Count(problem=kept)
    return Count(kept[0], kept[1], bool(kept[2])) if isinstance(kept, list) else Count(kept)


class _Stored:
    """The stored counts of some reports, for a list of clients."""

    def __init__(self, conn, tenants, now: datetime | None = None):
        self.conn, self.tenants, self.now = conn, tenants, now or datetime.now(UTC)
        self.settings = kept_rows.shared(conn)
        self.facts: dict = {}
        self.choices: dict[int, list] = {}
        self.stamps: dict[tuple[int, str], str] = {}

    def rows(self, report_key: str) -> Rows:
        return Rows(self.conn, SPECIFIC + report_key, self.tenants, self.now, facts=self.facts)

    def stamp(self, rows: Rows, tenant) -> str:
        if (tid := tenant["id"]) not in self.choices:
            self.choices[tid] = kept_rows.choices(self.conn, tenant)
        if (key := (tid, rows.fingerprint(tenant))) not in self.stamps:
            self.stamps[key] = json.dumps([key[1], self.settings, self.choices[tid]])
        return self.stamps[key]


def refresh(conn, tenant, report_key: str, report: Callable[[], DataReport], rebuild: bool = False) -> None:
    """Count a report's entries for a client, where that's out of date. ``report`` is built for somebody who opens
    everything."""
    if not kept_rows.keeps(report_key) or not (entries := _from(report_key)):
        return
    stored = _Stored(conn, [tenant])
    rows = stored.rows(report_key)
    stamp = stored.stamp(rows, tenant)
    if (rebuild or rows.get(tenant, stamp) is None) and not (built := report()).failed:
        rows.save(tenant, stamp, _packed(built, entries))


def for_client(conn, tenant, report_keys: Iterable[str], opens: data_reports.Opens) -> dict[str, Count]:
    """The number for each entry from these reports, by the entry's key. Those the worker hasn't counted are counted
    here while there's time. One that's left out isn't known yet, or isn't for this reader."""
    out: dict[str, Count] = {}
    stored, allowance = _Stored(conn, [tenant]), Allowance(WAIT)
    for key in report_keys:
        if not kept_rows.keeps(key) or not data_reports.fullest(key, opens):
            continue
        rows = stored.rows(key)
        if rows.get(tenant, stamp := stored.stamp(rows, tenant)) is None:

            def count(key=key, rows=rows, stamp=stamp) -> dict | None:
                built = data_reports.build(conn, tenant, key, opens=data_reports.everything, links=False)
                if built.failed:
                    return None
                packed = _packed(built, _from(key))
                rows.save(tenant, stamp, packed)
                return packed

            found = allowance.build(tenant, count)
        else:
            found = rows.get(tenant, stamp)
        out |= {k: _unpacked(v) for k, v in (found or {}).items()}
    if allowance.late:
        queue_missing(conn, [tenant["id"]])
    return out


@dataclass
class Across:
    """One entry over every client it was counted for."""

    n: int = 0
    urgent: int = 0
    clients: int = 0  # with any
    untold: int = 0  # where it can't be told


def across(conn, tenants, report_keys: Iterable[str], opens_on: Callable[[int], data_reports.Opens]) -> dict:
    """Each entry's rows at all these clients together, from what's stored. A report that isn't counted for every one of
    them yet has no numbers here, rather than some that are too small, and the worker is asked for the rest."""
    out: dict[str, Across] = {}
    late: set[int] = set()
    stored = _Stored(conn, tenants)
    opens = {t["id"]: opens_on(t["id"]) for t in tenants}
    for key in report_keys:
        if not kept_rows.keeps(key):
            continue
        if not all(data_reports.fullest(key, opens[t["id"]]) for t in tenants):
            continue
        rows = stored.rows(key)
        found = {t["id"]: rows.get(t, stored.stamp(rows, t)) for t in tenants}
        if missing := [tid for tid, kept in found.items() if kept is None]:
            late.update(missing)
            continue
        for kept in found.values():
            for entry, value in kept.items():
                total = out.setdefault(entry, Across())
                if type(value) is int:  # nearly all of them, and there are thousands for each client
                    total.n += value
                    total.clients += value > 0
                    continue
                c = _unpacked(value)
                total.n += c.n if c.known else 0
                total.urgent += c.urgent if c.known else 0
                total.clients += c.known and c.n > 0
                total.untold += not c.known
    if late:
        queue_missing(conn, sorted(late))
    return out
