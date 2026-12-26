"""What a specific report finds for one client, from the detail report its rows are in.

No rows is only an answer when everything it asked about was read. So ``judge`` says why it can't tell when the report,
its table or a column the entry reads isn't there, and how many rows might belong but don't say.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from ...text import plural
from .. import unsure, views
from ..data_reports import DataReport, Section
from .entry import Entry

# A table's own words that say it isn't the whole of it.
LIMIT = re.compile(
    r"\b(first|largest|latest|last|up to|at most|only the|top) \d"
    r"|\b(couldn't|can't|isn't|aren't) (be )?(read|told|known)",
    re.IGNORECASE,
)


@dataclass
class Found:
    section: Section | None = None  # the detail report's own table
    rows: list[int] = field(default_factory=list)  # which of its rows, in the entry's order
    unsure: int = 0  # rows that may belong, but say "Not known" where the entry looks
    problem: str = ""  # why it can't be answered here
    partly: str = ""  # what wasn't read, when the answer may be short

    @property
    def known(self) -> bool:
        """Whether its number means what it says. "None" doesn't while something is missing."""
        return not self.problem and bool(self.rows or not (self.partly or self.unsure))


def table_of(report: DataReport, table: str) -> Section | None:
    return dict(zip(views.table_slugs(report), report.sections, strict=True)).get(table)


def judge(report: DataReport, entry: Entry) -> Found:
    if report.unavailable:
        return Found(problem=report.unavailable)
    section = table_of(report, entry.table)
    if section is None:
        why = report.notice or report.gaps or next(iter(report.notes), "")
        return Found(problem=why or f"{report.title} has nothing to read this from for this client.")
    if not section.rows and unsure.UNTOLD.search(section.empty):
        return Found(section, problem=section.empty)
    names = dict(zip(views.column_slugs(section), section.columns, strict=True))
    reads = [c for _, c in entry.view.reads if c != views.FLAG]
    if gone := [c for c in reads if c not in names]:
        return Found(section, problem=f"There's nothing to fill “{views.column_words(gone[0])}” for this client.")
    if lost := [names[c] for c in reads if names[c] in section.unread]:
        return Found(section, problem=f"What fills “{lost[0]}” couldn't be read.")
    today = report.generated_at.date()
    _, maybe = unsure.on_it(section, entry.table, entry.view, today)
    missing = report.notice or report.gaps or next((n for n in report.notes if unsure.MISSING.search(n)), "")
    return Found(section, views.rows_shown(section, entry.table, entry.view, today), maybe, partly=missing)


_BESIDE = ("flags", "keys", "people", "who", "moved", "was")  # what a table keeps for each row, in the same order


def cut(section: Section, rows: list[int], entry: Entry) -> Section:
    """The table with only these rows, as the entry shows it: its columns, and what it draws them by."""
    size = len(section.rows)
    beside = {n: [found[r] for r in rows] if len(found := getattr(section, n)) == size else [] for n in _BESIDE}
    out = replace(section, rows=[section.rows[r] for r in rows], **beside, folded=False, groupings={}, behind={})
    slugs = dict(zip(views.column_slugs(section), section.columns, strict=True))
    shown = {slugs[c] for _, c in entry.view.shown if c in slugs}
    reads = {slugs[c] for _, c in entry.view.reads if c in slugs}
    hidden = {slugs[c] for _, c in entry.view.hidden if c in slugs}
    out.optional = tuple(dict.fromkeys([c for c in section.optional if c not in shown | reads] + sorted(hidden)))
    if entry.view.fewer_rows:
        out.empty = "None found."  # the table's own words are about all of it
    if not LIMIT.search(section.intro):
        out.intro = ""  # it introduces the whole table, and the entry has a line of its own
    if entry.view.sorts:
        out.group = ""  # headings would undo the order it asks for
    return out


def as_report(report: DataReport, entry: Entry, found: Found) -> DataReport:
    """The entry as a report of its own, with one table: what its page, its files and its row details show. Its figures
    are its rows', so the detail report's headline figures stay behind."""
    sections = [cut(found.section, found.rows, entry)] if found.section and not found.problem else []
    if sections and not found.rows and not found.known:
        why = found.partly or f"{plural(found.unsure, 'row')} can't be told."
        sections[0].empty = f"None found so far, but there may be some: {why}"
    return replace(
        report,
        title=entry.title,
        description=entry.about,
        sections=sections,
        unavailable=found.problem or None,
        tiles=[],
        highlights=[],
        chart="",
        chart_title="",
        answer=None,
        joined=[],
        filtered=[],
    )


def opening(entry: Entry) -> views.View:
    """The view the entry's own page starts from. Its filters are in the rows already."""
    return views.View(sorts=dict(entry.view.sorts), counts=dict(entry.view.counts))
