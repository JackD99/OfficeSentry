"""One specific report for every client at once: each client's rows under each other, with the client first.

Each client's rows are picked in its own report (``judge``), so its part of the table is what its own page shows, and
a client whose report couldn't answer is named with the reason instead of passing for one with nothing to find.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from ...snapshot import TenantSnapshot
from ...text import plural
from .. import data_reports, views
from ..data_reports import DataReport, Section, UserLink
from ..kept_rows import Kept
from ..rollups import TENANT, stacked
from .entry import Entry
from .judge import cut, judge, table_of

MOST_NAMED = 5  # clients with the same reason that are named before the rest are counted


@dataclass
class Everywhere:
    report: DataReport  # one table, for "All clients"
    without: list[tuple[str, list[dict]]] = field(default_factory=list)  # why it can't be told -> of which clients
    short: list[dict] = field(default_factory=list)  # clients where there may be more than is listed
    late: list[dict] = field(default_factory=list)  # clients the worker hasn't got to
    older: list[tuple[dict, str]] = field(default_factory=list)  # clients whose rows are from before, and when

    @property
    def section(self) -> Section | None:
        return self.report.sections[0] if self.report.sections else None


def build(
    conn,
    tenants,
    entry: Entry,
    opens_on: Callable[[int], data_reports.Opens],
    href: Callable[[dict], str] | None = None,
    label: str = "All clients",
    wait: float | None = None,
) -> Everywhere:
    """``href(tenant)`` is where the client's name leads. ``wait`` is how long to spend on reports the worker hasn't
    built (``kept_rows.Kept``): None, for a download, is as long as it takes."""
    now = datetime.now(UTC)
    who = {"id": 0, "name": label, "tenant_ref": plural(len(tenants), "client"), "clients": len(tenants)}
    out = Everywhere(DataReport(entry.report, entry.title, entry.about, who, now))
    kept = Kept(conn, entry.report, tenants, now, wait)
    table: Section | None = None
    latest: dict[str, str | None] = {}
    without: dict[str, list[dict]] = {}
    for t in tenants:
        snap, opens = TenantSnapshot(conn, t), opens_on(t["id"])

        def make(t=t, snap=snap, opens=opens) -> DataReport:
            return data_reports.build(conn, t, entry.report, now, snap=snap, opens=opens, links=False)

        report = kept.report(t, opens, make)
        if report is None:
            continue
        own = table_of(report, entry.table)
        if own is not None and own.kept and not kept.fill(own):  # made again since this page began
            report = make()
        found = judge(report, entry)
        for source, finished in report.sources:
            latest[source] = max(filter(None, (latest.get(source), finished)), default=None)
        if found.problem:
            without.setdefault(found.problem, []).append(dict(t))
            continue
        if found.unsure or found.partly:
            out.short.append(dict(t))
        part = cut(found.section, found.rows, entry)
        if not part.kept:
            data_reports.link(snap, [part])
        if table is None:
            table = replace(part, columns=[TENANT, *part.columns], rows=[], flags=[], keys=[], people=[], who=[])
            table.optional = part.optional + part.optional_across
        cell = UserLink(t["name"], href(t)) if href else t["name"]
        for row, flag in zip(part.rows, part.flags or [None] * len(part.rows), strict=True):
            table.rows.append(stacked(table, part.columns, row, cell))
            table.flags.append(flag)
    if table is not None:
        for line in table.rows:  # rows placed before a later client added a column
            line.extend([""] * (len(table.columns) - len(line)))
        if entry.view.sorts:
            order = views.View(sorts=dict(entry.view.sorts))
            at = views.on_it(table, entry.table, order, now.date())
            table.rows, table.flags = [table.rows[i] for i in at], [table.flags[i] for i in at]
        out.report.sections = [table]
    else:
        out.report.unavailable = "No client has data for this yet." if tenants else "No clients to show."
    out.report.sources = list(latest.items())
    out.without = sorted(without.items(), key=lambda x: -len(x[1]))
    out.report.notes = [f"{named(who)}: {why}" for why, who in out.without]
    if out.short:
        out.report.notes.append(f"There may be more at {named(out.short)}: part of what this reads is missing there.")
    kept.ask_for_missing()
    out.late, out.older = kept.late, kept.older
    return out


def named(tenants: list[dict]) -> str:
    names = [t["name"] for t in tenants]
    if len(names) > MOST_NAMED + 1:
        names[MOST_NAMED:] = [f"{len(names) - MOST_NAMED} more"]
    return ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]
