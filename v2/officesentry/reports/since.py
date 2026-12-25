"""What a report for every client says above its table: which few clients have most of what's to review, and how many
have less or more of it than 30 days ago.

What each client had then is counted when the worker compares its reports (``month_changes.ReportChanges.review``), with
the same code as what it has now. It's only used while the count now is still the one on the page, so a "Since" figure
is always that page's own number less an earlier one. A client that can't be compared is said to be just that.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..text import day, listed, plural
from . import data_reports, month_changes
from .registry import DECLARED
from .rollups import Column, OpensOn, Rollup, RollupRow

FLAGGED, SINCE = "_flagged", "_since"
FEW = 4  # clients a line names at most
NUMBERS = ("No", "One", "Two", "Three", "Four")

# ``?show=`` on the page: which clients a count opens
MOST, FEWER, MORE, SAME = "most", "fewer", "more", "same"


@dataclass
class Line:
    since: datetime
    most: list[RollupRow] = field(default_factory=list)  # the few clients with at least half of what's to review
    theirs: int = 0
    total: int = 0
    fewer: list[RollupRow] = field(default_factory=list)
    more: list[RollupRow] = field(default_factory=list)
    same: list[RollupRow] = field(default_factory=list)
    unknown: int = 0
    shown: str = ""  # the part the page is cut down to, "" for every client
    of: int = 0  # how many clients there are in all

    @property
    def names(self) -> str:
        return listed([r.tenant["name"] for r in self.most])

    @property
    def most_words(self) -> str:
        n = len(self.most)
        return f"{NUMBERS[n]} {'client has' if n == 1 else 'clients have'} {self.theirs:,} of the {self.total:,}"

    @property
    def moves(self) -> list[tuple[str, str]]:
        """(which, words) of each count, only those there are."""
        said = []
        for which, rows, words in (
            (FEWER, self.fewer, "fewer at"),
            (MORE, self.more, "more at"),
            (SAME, self.same, "the same at"),
        ):
            if rows:
                said.append((which, f"{words} {len(rows)}" if said else f"{words} {plural(len(rows), 'client')}"))
        return said

    @property
    def heading(self) -> str:
        """What the clients the page is cut down to are."""
        when = day(self.since.isoformat())
        return {
            MOST: "the clients with most to review",
            FEWER: f"fewer to review than on {when}",
            MORE: f"more to review than on {when}",
            SAME: f"as many to review as on {when}",
        }.get(self.shown, "")

    @property
    def cant(self) -> str:
        return f"{self.unknown} can't be compared" if self.unknown else ""


def add(rollup: Rollup, conn, tenants, opens: OpensOn | None = None, wait: float = 0) -> Rollup:
    """Gives a detail report's rollup its Since column, when anything was to review then or is now. ``wait`` is
    ``month_changes.reviewed``'s."""
    if rollup.key not in data_reports.REPORTS or not DECLARED[rollup.key].compared:
        return rollup
    counts = month_changes.reviewed(conn, tenants, wait=wait)
    found = False
    for row in rollup.rows:
        now = row.values.get(FLAGGED)
        then = counts.get(row.tenant["id"], {}).get(rollup.key)
        # Somebody who can't open all of it sees a count of their own, which nothing was kept of.
        if row.note or then is None or then[1] != now:
            continue
        if not data_reports.fullest(rollup.key, opens(row.tenant["id"]) if opens else None):
            continue
        row.values[SINCE] = now - then[0]
        found = found or any(then)
    if found:
        since = rollup.generated_at - timedelta(days=month_changes.DEFAULT_DAYS)
        hint = "How many more or fewer are to review than 30 days ago"
        rollup.columns.insert(1, Column(SINCE, f"Since {since.day} {since:%b}", "change", hint=hint))
    else:
        for row in rollup.rows:
            row.values.pop(SINCE, None)
    return rollup


def line(rollup: Rollup, show: str = "") -> Line | None:
    """The line for the clients the rollup lists, and with ``show`` the rollup cut down to those one count is of. None
    where there's nothing worth a line: under two clients with data, or nothing to review."""
    rows = [r for r in rollup.rows if not r.note]
    if len(rows) < 2 or not any(c.key == FLAGGED for c in rollup.columns):
        return None
    said = Line(rollup.generated_at - timedelta(days=month_changes.DEFAULT_DAYS), of=len(rollup.rows))
    ranked = sorted(rows, key=lambda r: -(r.values.get(FLAGGED) or 0))
    counts = [r.values.get(FLAGGED) or 0 for r in ranked]
    said.total, some = sum(counts), sum(1 for n in counts if n)
    for n in range(1, FEW + 1):
        # Few enough to be worth naming, and never one of two clients with the same number.
        if n * 2 < some and sum(counts[:n]) * 2 >= said.total and counts[n - 1] > counts[n]:
            said.most, said.theirs = ranked[:n], sum(counts[:n])
            break
    if any(c.key == SINCE for c in rollup.columns):
        for row in rows:
            change = row.values.get(SINCE)
            if change is None:
                said.unknown += 1
            else:
                (said.fewer if change < 0 else said.more if change else said.same).append(row)
    if not (said.most or said.moves):
        return None
    chosen = {MOST: said.most, FEWER: said.fewer, MORE: said.more, SAME: said.same}.get(show)
    if chosen:
        said.shown = show
        ids = {r.tenant["id"] for r in chosen}
        rollup.rows = [r for r in rollup.rows if r.tenant["id"] in ids]
    return said


def words(change: int) -> str:
    """A Since figure as the pages say it."""
    return f"{abs(change):,} {'fewer' if change < 0 else 'more'}" if change else "Same"
