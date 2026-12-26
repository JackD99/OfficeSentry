"""What a specific report says in a sentence or two, above its table: how many, out of how many, and whether that's more
or fewer than at the start of the period. The detail reports' own sentences are ``answers.py``, and its rules hold here:
only what the stored values prove, and nothing about a change when the two days can't be compared."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from ...text import plural
from .. import views
from ..data_reports import DataReport, Section
from .entry import Entry
from .judge import Found, judge

URGENT = ("critical", "high")  # the flags on a row that needs somebody
SPLIT = "group-by"  # the column of a table that splits the same people several ways
NAMED = 3  # rows few enough to name instead of counting
LONG_NAME = 45
# First columns that say something about the row and don't name what it's about.
NOT_A_NAME = re.compile(
    r"(kind|type|id|question|part|severity|status|state|level|replace|what to check|when|date|time|month|day"
    r"|created|opened|raised|started|ends|read|noticed|from)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Said:
    now: str = ""
    urgent: int = 0  # how many of its rows need somebody, said after ``now``
    before: str = ""


def urgent(found: Found) -> int:
    flags = found.section.flags if found.section else []
    return sum(flags[r] in URGENT for r in found.rows) if flags else 0


def _named(found: Found) -> str:
    """The rows by what's in their first column, when there are few and that tells them apart."""
    if NOT_A_NAME.match(found.section.columns[0]) or found.section.columns[0] == "Group by":
        return ""
    names = [str(found.section.rows[r][0]).strip() for r in found.rows]
    if len(names) > NAMED or len(set(names)) < len(names) or not all(0 < len(n) <= LONG_NAME for n in names):
        return ""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _out_of(entry: Entry, section: Section) -> int:
    """How many rows it picks from. A table that splits the same people several ways has a row for each way, and only
    the way the entry asks for counts."""
    ways = entry.view.filters.get((entry.table, SPLIT))
    if not ways:
        return len(section.rows)
    at = views.column_slugs(section).index(SPLIT)
    return sum(str(r[at]) in ways for r in section.rows)


def _now(entry: Entry, found: Found) -> str:
    n, of = len(found.rows), _out_of(entry, found.section)
    if not entry.view.fewer_rows or (n == of and (entry.table, SPLIT) in entry.view.filters):
        return f"{n:,} in all"
    if not found.unsure and (names := _named(found)):
        return f"{names}, out of {of:,}" if of > n else names
    first = {str(found.section.rows[r][0]).strip() for r in found.rows}
    whose = f", all for {who}" if len(first) == 1 and "@" in (who := first.pop()) and len(who) <= LONG_NAME else ""
    return f"{n:,} out of {of:,}{whose}" if of > n else f"All {n:,}{whose}"


def said(entry: Entry, found: Found, then: DataReport | None, day: date) -> Said:
    """``then`` is its report as it stood on ``day``, or None when there's nothing to compare with."""
    if found.problem or found.section is None:
        return Said()
    before = ""
    # Reports in an order with only the first so many rows always have as many as that.
    if then is not None and not entry.view.tops and not (found.partly or found.unsure):
        old = judge(then, entry)
        if old.known and not (old.partly or old.unsure) and len(old.rows) != len(found.rows):
            more = "Up" if len(found.rows) > len(old.rows) else "Down"
            when = f"{day.day} {day:%B}"
            before = f"{more} from {len(old.rows):,} on {when}." if old.rows else f"There were none on {when}."
    if not found.rows:
        return Said(before=before)
    return Said(_now(entry, found), urgent(found), before)


def said_across(section: Section | None) -> Said:
    """The same for a table of every client's rows, with the client first."""
    if section is None or not section.rows:
        return Said()
    clients = len({row[0] for row in section.rows})
    return Said(f"{len(section.rows):,} at {plural(clients, 'client')}", sum(f in URGENT for f in section.flags))


def flagged(entry: Entry) -> str:
    """The query for its rows that need somebody, on its own page."""
    return "&".join(f"f={entry.table}/{views.FLAG}:{level}" for level in URGENT)
