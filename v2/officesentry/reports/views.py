"""Table views on detail reports: filter rows by value or age, hide and move columns, sort.

A view lives in the query string, so it can be linked to, saved and exported:

    f=<table>/<column>:<value>      keep rows with that value (repeat: any of the values)
    age=<table>/<column>:<preset>   date columns, a key of ``AGES``
    min=<table>/<column>:<number>   keep rows with at least that much ("90%", "40 GB", "1"), and max= at most
    has=<table>/<column>:<text>     keep rows whose cell has that text in it, whatever its case
    hide=<table>/<column>           hide a column
    show=<table>/<column>           show one of the section's ``optional`` columns, which the page leaves out
    sort=<table>/<column>:asc|desc  sort a table
    order=<table>:<column>.<column>  the order of a table's columns, by slug (``arranged``)
    by=<table>:<grouping>           put a table's rows under other headings, one of its ``Section.groupings``
    count=<table>:<column>          draw how many rows have each value of a column, in place of the table's own chart
    with=<table>:<report>/<column>  add a column from another report, by its key and the column's slug there

``<table>`` and ``<column>`` are slugs of the section title and column name.
The flag column is ``flag``, with values critical, high, medium, low and none.
The page, PDF, XLSX and CSV all apply the same view, so a download matches
what's on screen, except that downloads keep a section's ``optional`` columns unless the view hides
them. A headline figure points at its rows with ``data_reports.Rows``.

``with=`` only asks. ``borrowed.Lender`` adds the column, for somebody who opens the report it's from, and whatever
draws or sends a report calls it before the view is applied. Where nothing did, or it refused, the column isn't there
and a filter on it keeps no rows: showing every row would be a wrong answer.
"""

from __future__ import annotations

import copy
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from functools import cached_property, lru_cache
from urllib.parse import urlencode

from ..checks import RULES
from ..text import fold
from . import charts
from .data_reports import FLAG_ORDER, Chart, DataReport, Grouping, Heading, Lent, Many, Part, Rows, Section
from .registry import REPORTS

LIMITS = ("min", "max", "has")  # what a view can ask of a cell besides its value or its age
PARAMS = ("f", "x", "age", *LIMITS, "hide", "show", "sort", "top", "omit", "order", "by", "count", "with")
# The rows of a table a page draws before it's asked for more (web/first_rows.py): a thousand take a phone six seconds
# to open. Filters, sorting, searches, counts and downloads always cover every row.
PAGE_ROWS = 100
SHARED_ROWS = 40  # and of each long table when a page has several, which shows ten of each (tables.js)
TOPS = (10, 25, 50, 100)  # "Show the first N rows" after sorting (``top=<table>:<n>``)
FLAG = "flag"
# What a row's cells don't say, filtered like a column: who it's about (``Section.who``) and what happened to it since
# the start of the period (``Section.moved``).
WHO, MOVED = "row-who", "row-change"
CHANGED = "Changed"
PERSON_COLUMNS = ("User", "Account")  # what a row whose cells differ is marked with
FLAGS = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low", "info": "Info", "none": "No flag"}
REVIEW = ("critical", "high", "medium")  # what "to review" counts
AGES = {
    "lt30": "In the last 30 days",
    "gt30": "Older than 30 days",
    "gt90": "Older than 90 days",
    "gt180": "Older than 180 days",
    "gt365": "Older than a year",
    "future": "After today",
    "none": "Never or blank",
}


def age_words(preset: str) -> str | None:
    """What an age filter says, or None for one there isn't: one of ``AGES``, or a day ("2026-12-21"), as a graph's
    day opens its rows."""
    if preset in AGES:
        return AGES[preset]
    d = as_date(preset) if len(preset) == 10 else None
    return f"On {d.day} {d:%B %Y}" if d else None


def _age_said(preset: str) -> str:
    words = age_words(preset) or ""
    return words[:1].lower() + words[1:]


MAX_VALUES = 30  # a column with more distinct values than this gets no value filter
# Columns that explain a row rather than describe it. On the page, a table this wide draws them as a line
# under their row, so the facts stay side by side; downloads keep them as columns.
NOTE_COLUMNS = frozenset(
    {
        "What it means",
        "What to check",
        "What to do",
        "What to fix",
        "What happens",
        "Why it matters",
        "Why",
        "Why we think it's break-glass",
        "How to free it",
    }
)
NOTES_FROM = 6  # columns shown before the notes move under their rows
MAX_PARAMS = 60
MOST_BORROWED = 6  # columns a view adds from other reports: each report is built to read it
FROM = "-from-"  # what a borrowed column's slug has between its own and its report's key
MAX_COLUMNS = 80  # columns an ``order=`` names; one it leaves out keeps its place beside its usual neighbour
_SLUG = re.compile(r"^[a-z0-9-]{1,80}$")
_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")
# "3 Sep 2026", as identity reports write dates; read so their columns get age presets and sort by date.
_PROSE_DATE = re.compile(r"^(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) (\d{4})\b")
_MONTHS = {
    m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)
}
# Sizes, percentages and numbers may carry a sign, - or the minus sign U+2212 for a fall: a change ("+21.1 GB").
_SIZE = re.compile(r"^([+\u2212-]?[\d.,]+)\s*(bytes|KB|MB|GB|TB)$")
_PERCENT = re.compile(r"^[+\u2212-]?[\d.,]+%$")
_NUMBER = re.compile(r"^[+\u2212-]?\d[\d,]*(?:\.\d+)?%?$")  # strict: "Nan", "inf" and "1e3" stay text
_SIGNED = re.compile(r"^[+\u2212-]\d[\d,]*(?:\.\d+)?$")
_UNDER = re.compile(r"^Under (\d[\d,]*(?:\.\d+)?)%?$")  # "Under 1%": a share too small to show, just below it
NO_CHANGE = "No change"  # what a change column says for zero
NEVER = "Never"  # what a date column says for something that hasn't happened: it counts with the blanks
# What a cell says when there's no value to put in order: sorted after every value, whichever way the column goes, so
# something nobody could read never looks like the smallest or the newest.
NOT_LISTED = "Not listed"  # what a column from another report says about somebody or something that isn't in it
NO_VALUE = frozenset(
    {"", "–", "-", NEVER, NOT_LISTED, "Unknown", "Not known", "Not collected", "Not read", "Not checked"}
)
# What a note column says when it has nothing to say: the page leaves the line out (and never repeats it).
EMPTY_NOTES = frozenset({"", "Nothing", "None", "-", "\u2013", "\u2014"})
_SIZES = {"bytes": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}

Key = tuple[str, str]  # (table slug, column slug)
# Column titles that were renamed: views saved (and links bookmarked) under the old slug keep working.
RENAMED = {"tenant": "client"}
# Values that were renamed or split, by table, column and old value: the same for links and views kept from before.
RENAMED_VALUES = {
    ("coming-up", "when", "Next 30 days"): ("This week", "This month"),
    ("coming-up", "when", "Now"): ("Act now",),
    ("coming-up", "when", "8 to 30 days"): ("This month",),
    ("coming-up", "when", "31 to 60 days"): ("Later",),
    ("coming-up", "when", "61 to 90 days"): ("Later",),
}
# Half of what a value covers now. Leaving out the half that was named would hide the other one too, so it's shown.
HALVES = frozenset({("coming-up", "when", "31 to 60 days"), ("coming-up", "when", "61 to 90 days")})
# Findings were listed under their check's good name before 2.23, and are now under its problem name.
RENAMED_VALUES |= {
    (table, "check", r.title): (r.problem,)
    for table in ("open-findings", "accepted-risks", "resolved-findings")
    for r in RULES
}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:80] or "x"


def _unique(names: list[str]) -> list[str]:
    seen: Counter = Counter()
    out = []
    for name in names:
        s = slug(name)
        seen[s] += 1
        out.append(s if seen[s] == 1 else f"{s}-{seen[s]}")
    return out


def table_slugs(report: DataReport) -> list[str]:
    return _unique([s.title for s in report.sections])


def column_slugs(section: Section) -> list[str]:
    """A slug for each column. One from another report has its own kind and never changes what the rest are called."""
    if not section.borrowed:
        return _unique(section.columns)
    own = iter(_unique([c for c in section.columns if c not in section.borrowed]))
    return [section.borrowed[c].slug if c in section.borrowed else next(own) for c in section.columns]


def borrowed_slug(report: str, column: str) -> str:
    """What a view calls the column ``column`` of another report: "last-sign-in-from-inactive"."""
    end = f"{FROM}{report}"
    return column[: 80 - len(end)].strip("-") + end


# -- The view itself ----------------------------------------------------------------


FILTERS = ("filters", "excluded", "ages", "limits")  # the parts of a view that decide which rows are kept


@dataclass
class View:
    filters: dict[Key, list[str]] = field(default_factory=dict)
    ages: dict[Key, str] = field(default_factory=dict)
    hidden: list[Key] = field(default_factory=list)
    sorts: dict[str, tuple[str, bool]] = field(default_factory=dict)  # table -> (column, descending)
    shown: list[Key] = field(default_factory=list)  # optional columns shown on the page
    # Report controls: values whose rows are left out (``x=``; a value is shown only or left out, never both),
    # the first N rows kept after sorting (``top=``), and tables left out (``omit=``; never every table).
    excluded: dict[Key, list[str]] = field(default_factory=dict)
    tops: dict[str, int] = field(default_factory=dict)
    omitted: list[str] = field(default_factory=list)
    orders: dict[str, list[str]] = field(default_factory=dict)  # table -> its column slugs, in the order shown
    by: dict[str, str] = field(default_factory=dict)  # table -> the grouping its rows are under
    counts: dict[str, str] = field(default_factory=dict)  # table -> the column its rows are counted by
    # Columns asked for from other reports: table -> (report key, column slug there). See ``borrowed.py``.
    borrowed: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    limits: dict[Key, dict[str, str]] = field(default_factory=dict)  # column -> {one of ``LIMITS``: number or text}

    @classmethod
    def parse(cls, args) -> View:
        """From request args (a MultiDict), a list of (name, value) pairs or a query string."""
        if isinstance(args, str):
            from urllib.parse import parse_qsl

            args = parse_qsl(args, keep_blank_values=True)
        pairs = list(args.items(multi=True)) if hasattr(args, "items") and hasattr(args, "getlist") else list(args)
        view = cls()
        for name, raw in [p for p in pairs if p[0] in PARAMS][:MAX_PARAMS]:
            if name in ("top", "omit", "order", "by", "count", "with"):  # a whole table: no column
                table, _, value = str(raw).partition(":")
                if not _SLUG.match(table):
                    continue
                if name == "omit" and table not in view.omitted:
                    view.omitted.append(table)
                elif name == "top" and value.isdigit() and int(value) in TOPS:
                    view.tops[table] = int(value)
                elif name == "by" and _SLUG.match(value):
                    view.by[table] = value
                elif name == "count" and _SLUG.match(value):
                    view.counts[table] = value
                elif name == "with":
                    report, _, column = value.partition("/")
                    found = view.borrowed.get(table, [])
                    if not (_SLUG.match(report) and _SLUG.match(column)) or (report, column) in found:
                        continue
                    if sum(map(len, view.borrowed.values())) < MOST_BORROWED:
                        view.borrowed[table] = [*found, (report, column)]
                elif name == "order":
                    slugs = [RENAMED.get(c, c) for c in value.split(".")[:MAX_COLUMNS] if _SLUG.match(c)]
                    if slugs:
                        view.orders[table] = list(dict.fromkeys(slugs))
                continue
            target, _, value = str(raw).partition(":") if name not in ("hide", "show") else (str(raw), "", "")
            table, _, column = target.partition("/")
            if not (_SLUG.match(table) and _SLUG.match(column)):
                continue
            column = RENAMED.get(column, column)
            key = (table, column)
            if name in ("f", "x"):
                mine, other = (view.filters, view.excluded) if name == "f" else (view.excluded, view.filters)
                if name == "x" and (*key, value) in HALVES:
                    continue
                for wanted in RENAMED_VALUES.get((*key, value), (value[:200],)):
                    if wanted in other.get(key, []):
                        continue  # shown only or left out, never both: the first one named holds
                    values = mine.setdefault(key, [])
                    if wanted not in values:
                        values.append(wanted)
            elif name == "age" and age_words(value):
                view.ages[key] = value
            elif name in LIMITS and is_limit(name, value):
                view.limits.setdefault(key, {})[name] = value.strip()[:200]
            elif name == "hide" and key not in view.hidden:
                view.hidden.append(key)
            elif name == "show" and key not in view.shown:
                view.shown.append(key)
            elif name == "sort" and value in ("asc", "desc"):
                view.sorts[table] = (column, value == "desc")
        return view

    def params(self) -> list[tuple[str, str]]:
        out = [("f", f"{t}/{c}:{v}") for (t, c), values in self.filters.items() for v in values]
        out += [("age", f"{t}/{c}:{a}") for (t, c), a in self.ages.items()]
        out += [(name, f"{t}/{c}:{v}") for (t, c), asked in self.limits.items() for name, v in asked.items()]
        out += [("hide", f"{t}/{c}") for t, c in self.hidden]
        out += [("show", f"{t}/{c}") for t, c in self.shown]
        out += [("sort", f"{t}/{c}:{'desc' if d else 'asc'}") for t, (c, d) in self.sorts.items()]
        out += [("x", f"{t}/{c}:{v}") for (t, c), values in self.excluded.items() for v in values]
        out += [("top", f"{t}:{n}") for t, n in self.tops.items()]
        out += [("omit", t) for t in self.omitted]
        out += [("order", f"{t}:{'.'.join(slugs)}") for t, slugs in self.orders.items()]
        out += [("by", f"{t}:{grouping}") for t, grouping in self.by.items()]
        out += [("count", f"{t}:{c}") for t, c in self.counts.items()]
        out += [("with", f"{t}:{report}/{c}") for t, asked in self.borrowed.items() for report, c in asked]
        return out

    def query(self) -> str:
        return urlencode(self.params())

    def __bool__(self) -> bool:
        return bool(
            self.filters or self.ages or self.hidden or self.sorts or self.shown or self.excluded or self.tops
        ) or bool(self.omitted or self.orders or self.by or self.counts or self.borrowed or self.limits)

    def split(self, owner) -> dict[str, View]:
        """The view cut by whose tables it shapes: ``owner(<table's slug>)`` names whose each is."""
        found: dict[str, list] = {}
        for name, value in self.params():
            found.setdefault(owner(re.split("[/:]", value, maxsplit=1)[0]), []).append((name, value))
        return {key: View.parse(params) for key, params in found.items()}

    def tables(self) -> set[str]:
        keys = [*self.reads, *self.hidden, *self.shown]
        return (
            {t for t, _ in keys}
            | set(self.sorts)
            | set(self.tops)
            | set(self.omitted)
            | set(self.orders)
            | set(self.by)
            | set(self.counts)
            | set(self.borrowed)
        )

    # Each edit returns a new view, so the page can build a link for every option.

    def lasting(self) -> View:
        """The view without what's only true of one client in one period (``WHO`` and ``MOVED``): what can be applied to
        every client."""
        v = self._copy()
        for found in (v.filters, v.excluded):
            for key in [k for k in found if k[1] in (WHO, MOVED)]:
                del found[key]
        return v

    def for_everyone(self) -> View:
        """The view as a team default can hold it: ``lasting``, and without columns from other reports, since not
        everybody who opens this report opens those."""
        v = self.lasting()
        for table, asked in self.borrowed.items():
            for report, column in asked:
                v = v.without_borrowed(table, report, column)
        return v

    @property
    def reports(self) -> list[str]:
        """The keys of the other reports it adds columns from."""
        return list(dict.fromkeys(report for asked in self.borrowed.values() for report, _ in asked))

    def only_table(self, table: str) -> View:
        """The view without what it asks other reports for in the other tables."""
        v = self._copy()
        v.borrowed = {t: asked for t, asked in v.borrowed.items() if t == table}
        return v

    def lent(self, table: str) -> list[str]:
        """The slugs of the columns it adds to ``table`` from other reports."""
        return [borrowed_slug(report, column) for report, column in self.borrowed.get(table, ())]

    @property
    def reads(self) -> list[Key]:
        """The columns its filters read, of every kind: what decides which rows are kept."""
        return list(dict.fromkeys((*self.filters, *self.excluded, *self.ages, *self.limits)))

    def filters_of(self, wanted: Callable[[Key], bool]) -> View:
        """Only its filters, and only those on the columns ``wanted`` names."""
        kept = {n: {k: v for k, v in getattr(self, n).items() if wanted(k)} for n in FILTERS}
        return View(**kept)

    @property
    def asks_about_rows(self) -> bool:
        """Whether it filters on who matters or what changed."""
        return any(c in (WHO, MOVED) for _, c in (*self.filters, *self.excluded))

    @property
    def fewer_rows(self) -> bool:
        """Whether it leaves out rows or tables, rather than only arranging them."""
        return bool(self.reads or self.tops or self.omitted)

    def _copy(self) -> View:
        return View(
            {k: list(v) for k, v in self.filters.items()},
            dict(self.ages),
            list(self.hidden),
            dict(self.sorts),
            list(self.shown),
            {k: list(v) for k, v in self.excluded.items()},
            dict(self.tops),
            list(self.omitted),
            {t: list(slugs) for t, slugs in self.orders.items()},
            dict(self.by),
            dict(self.counts),
            {t: list(asked) for t, asked in self.borrowed.items()},
            {k: dict(asked) for k, asked in self.limits.items()},
        )

    @staticmethod
    def _flip(found: dict[Key, list[str]], key: Key, value: str) -> None:
        values = found.setdefault(key, [])
        if value in values:
            values.remove(value)
        else:
            values.append(value)
        if not values:
            del found[key]

    def toggle_value(self, key: Key, value: str) -> View:
        """Show only rows with ``value`` (or stop). A value left out is put back first."""
        v = self._copy()
        if value in v.excluded.get(key, []):
            v._flip(v.excluded, key, value)
        v._flip(v.filters, key, value)
        return v

    def toggle_out(self, key: Key, value: str) -> View:
        """Leave out the rows with ``value`` (or put them back). A value shown only stops being so."""
        v = self._copy()
        if value in v.filters.get(key, []):
            v._flip(v.filters, key, value)
        v._flip(v.excluded, key, value)
        return v

    def with_top(self, table: str, n: int | None) -> View:
        """Keep the first ``n`` rows of ``table`` after sorting, or every row (None)."""
        v = self._copy()
        if n in TOPS:
            v.tops[table] = n
        else:
            v.tops.pop(table, None)
        return v

    def toggle_omit(self, table: str) -> View:
        """Leave ``table`` out of the report, or put it back."""
        v = self._copy()
        if table in v.omitted:
            v.omitted.remove(table)
        else:
            v.omitted.append(table)
        return v

    def with_every_table(self) -> View:
        """The view with no table left out: what a download that names a table by its place applies (a CSV), so
        the table it names is the same one with or without the view."""
        v = self._copy()
        v.omitted = []
        return v

    def toggle_age(self, key: Key, preset: str) -> View:
        v = self._copy()
        if v.ages.get(key) == preset:
            del v.ages[key]
        else:
            v.ages[key] = preset
        return v

    def picks(self, key: Key) -> bool:
        """Whether the view shows an ``optional`` column: asked to, or filtering by it."""
        return key in self.shown or key in self.filters or key in self.ages or key in self.limits

    def toggle_hidden(self, key: Key, optional: bool = False) -> View:
        """Hide a shown column or show a hidden one. An ``optional`` column shows only when the view picks it."""
        v = self._copy()
        if key not in v.hidden and (not optional or v.picks(key)):
            if key in v.shown:
                v.shown.remove(key)
            if not optional or v.picks(key):  # still shown (a filter shows it): hide it outright
                v.hidden.append(key)
        else:
            if key in v.hidden:
                v.hidden.remove(key)
            if optional and not v.picks(key):
                v.shown.append(key)
        return v

    def sorted_by(self, table: str, column: str, descending: bool) -> View:
        v = self._copy()
        v.sorts[table] = (column, descending)
        return v

    def with_order(self, table: str, slugs: list[str] | None) -> View:
        """``table``'s columns in this order, or in the report's own (None)."""
        v = self._copy()
        if slugs:
            v.orders[table] = list(slugs)
        else:
            v.orders.pop(table, None)
        return v

    def grouped_by(self, table: str, grouping: str | None) -> View:
        """``table``'s rows under the headings of ``grouping``, or under the report's own (None). A sort shows the
        rows without headings, so it's dropped."""
        v = self._copy()
        v.sorts.pop(table, None)
        if grouping:
            v.by[table] = grouping
        else:
            v.by.pop(table, None)
        return v

    def counted_by(self, table: str, column: str | None) -> View:
        """``table``'s rows counted by ``column``, or its own chart, if it has one (None)."""
        v = self._copy()
        if column:
            v.counts[table] = column
        else:
            v.counts.pop(table, None)
        return v

    def with_borrowed(self, table: str, report: str, column: str) -> View:
        """The view with one more column in ``table``, from another report, unless it has ``MOST_BORROWED``."""
        v = self._copy()
        if (report, column) not in v.borrowed.get(table, []) and sum(map(len, v.borrowed.values())) < MOST_BORROWED:
            v.borrowed.setdefault(table, []).append((report, column))
        return v

    def without_borrowed(self, table: str, report: str, column: str) -> View:
        """The view without a column from another report, nor anything it does with that column."""
        key = (table, borrowed_slug(report, column))
        v = self.without(key)
        v.borrowed[table] = [b for b in v.borrowed.get(table, []) if b != (report, column)]
        if not v.borrowed[table]:
            del v.borrowed[table]
        v.hidden = [k for k in v.hidden if k != key]
        v.shown = [k for k in v.shown if k != key]
        if v.sorts.get(table, ("",))[0] == key[1]:
            del v.sorts[table]
        if v.counts.get(table) == key[1]:
            del v.counts[table]
        if table in v.orders and not (left := [c for c in v.orders[table] if c != key[1]]):
            del v.orders[table]
        elif table in v.orders:
            v.orders[table] = left
        return v

    def only_values(self, key: Key, values: list[str]) -> View:
        """Only the rows with one of these values, whichever were chosen or left out before."""
        v = self.without_values(key)
        out = [x for x in v.excluded.pop(key, []) if x not in values]
        if out:
            v.excluded[key] = out
        v.filters[key] = list(values)
        return v

    def without(self, key: Key) -> View:
        v = self._copy()
        v.filters.pop(key, None)
        v.ages.pop(key, None)
        v.excluded.pop(key, None)
        v.limits.pop(key, None)
        return v

    def without_limit(self, key: Key, name: str) -> View:
        """The view without the least, the most or the text it asks of a column."""
        v = self._copy()
        if v.limits.get(key, {}).pop(name, None) is not None and not v.limits[key]:
            del v.limits[key]
        return v

    def without_values(self, key: Key) -> View:
        """The column's rows no longer kept to the values chosen. What's left out stays out."""
        v = self._copy()
        v.filters.pop(key, None)
        return v

    def without_filters(self, table: str) -> View:
        """The table's rows all back: no value shown only or left out, no date preset and no row limit."""
        v = self._copy()
        v.filters = {k: x for k, x in v.filters.items() if k[0] != table}
        v.ages = {k: x for k, x in v.ages.items() if k[0] != table}
        v.excluded = {k: x for k, x in v.excluded.items() if k[0] != table}
        v.limits = {k: x for k, x in v.limits.items() if k[0] != table}
        v.tops.pop(table, None)
        return v

    def showing_all(self, table: str, optional: list[Key] = ()) -> View:
        v = self._copy()
        v.hidden = [k for k in v.hidden if k[0] != table]
        v.shown += [k for k in optional if k not in v.shown]
        return v


# -- Cell values ---------------------------------------------------------------------


def values_of(cell) -> list[str]:
    """What a cell offers to a value filter: each item of a list cell, else its text."""
    if isinstance(cell, Many):
        return list(cell.parts) or [""]
    return [str(cell)]


def as_date(cell) -> date | None:
    text = str(cell)
    # A column of dates and times holds the same few days thousands of times over; no date is longer than this.
    return _as_date(text[:12]) if text[:1].isdigit() else None


@lru_cache(maxsize=4096)
def _as_date(text: str) -> date | None:
    try:
        if m := _DATE.match(text):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := _PROSE_DATE.match(text):
            return date(int(m[3]), _MONTHS[m[2]], int(m[1]))
    except ValueError:
        return None
    return None


def _is_number(cell) -> bool:
    return isinstance(cell, (int, float)) and not isinstance(cell, bool)


def _float(text: str) -> float:
    return float(text.replace(",", "").replace("\u2212", "-"))


def sort_key(cell):
    """Numbers (and sizes, percentages and changes) as numbers, everything else as text without case or accents;
    blanks, and words for a value there isn't (NO_VALUE), are None."""
    if _is_number(cell):
        return float(cell)
    text = str(cell).strip()
    if text in NO_VALUE:
        return None
    if text == NO_CHANGE:
        return 0.0
    m = _SIZE.match(text)
    if m:
        try:
            return _float(m[1]) * _SIZES[m[2]]
        except ValueError:
            pass
    if _NUMBER.match(text):
        return _float(text.rstrip("%"))
    if m := _UNDER.match(text):
        return _float(m[1]) - 0.5  # "Under 1%" sorts just below 1%, not among the words
    if _PROSE_DATE.match(text) and (d := as_date(text)):
        return d.isoformat()  # "3 Sep 2026" sorts by date, not alphabetically
    return fold(text)


def _age_matches(cell, preset: str, today: date) -> bool:
    if preset == "none" and str(cell) == NOT_LISTED:  # nothing says it never happened
        return False
    return is_age(as_date(cell), preset, today, getattr(cell, "days", None))


def is_age(d: date | None, preset: str, today: date, days: int | None = None) -> bool:
    """``days`` is how old it is, when that isn't counted to today: a device's last sign-in or check-in counts to when
    it was read (``data_reports.Seen``)."""
    if preset == "none":
        return d is None
    if d is None:
        return False
    if preset not in AGES:
        return d.isoformat() == preset
    days = (today - d).days if days is None else days
    if preset == "future":
        return days < 0
    if preset == "lt30":
        return 0 <= days <= 30
    return days > int(preset[2:])


def is_limit(name: str, value: str) -> bool:
    """Whether a view can ask that of a cell: a number for ``min`` and ``max``, any text for ``has``."""
    return bool(value.strip()) if name == "has" else isinstance(sort_key(value), float)


def _within(cell, asked: dict[str, str]) -> bool:
    """Whether a cell is within a column's limits. One without a number isn't at least or at most anything."""
    if (text := asked.get("has")) is not None and fold(text) not in fold(str(cell)):
        return False
    if "min" not in asked and "max" not in asked:
        return True
    amount = sort_key(cell)
    if not isinstance(amount, float):
        return False
    return not (
        "min" in asked and amount < sort_key(asked["min"]) or "max" in asked and amount > sort_key(asked["max"])
    )


_LIMIT_WORDS = {"min": "{} or more", "max": "{} or less", "has": "contains “{}”"}


def limit_words(asked: dict[str, str]) -> list[str]:
    return [_LIMIT_WORDS[name].format(value) for name, value in asked.items()]


def _is_measure(cell) -> bool:
    """A number, a size ("105.4 GB"), a percentage ("88%") or a change ("+2.2", "+21.1 GB", "No change"):
    right-aligned and largest first."""
    if _is_number(cell):
        return True
    text = str(cell).strip()
    return bool(
        _SIZE.match(text) or _PERCENT.match(text) or _SIGNED.match(text) or _UNDER.match(text) or text == NO_CHANGE
    )


def _kind(cells: list) -> str:
    """num when every filled cell is a measure, date when most dated cells are dates ("Never" counts with the
    blanks, so a last sign-in column keeps its presets however many people never signed in), else text."""
    filled = [c for c in cells if str(c).strip() not in ("", "–", NOT_LISTED)]
    if filled and all(_is_measure(c) for c in filled):
        return "num"
    dated = [c for c in filled if str(c).strip() != NEVER]
    dates = sum(1 for c in dated if as_date(c))
    return "date" if dates and dates * 2 >= len(dated) else "text"


# -- Applying a view to one table -----------------------------------------------------


def _about_rows(section: Section) -> dict[str, tuple[str, list[tuple[str, ...]]]]:
    """What the rows say beside their cells: {``WHO`` or ``MOVED``: (its name, each row's values)}. Without one, the
    client's data can't say it, or the reader can't open the report it's from."""
    out = {}
    if section.rows and len(section.who) == len(section.rows):
        out[WHO] = ("Who", section.who)
    if section.rows and len(section.moved) == len(section.rows):
        out[MOVED] = (f"Since {section.since}", section.moved)
    return out


def _grouping(section: Section, table: str, view: View) -> Grouping | None:
    """The other headings the view puts the table's rows under. None under its own, or while it's sorted."""
    if table in view.sorts or len(section.keys) != len(section.rows):
        return None
    return section.groupings.get(view.by.get(table, ""))


def _matching_rows(section: Section, table: str, view: View, today: date) -> list[int]:
    cols = column_slugs(section)
    index = {s: i for i, s in enumerate(cols)}
    rows = list(range(len(section.rows)))
    flags = section.flags or [None] * len(section.rows)
    said = _about_rows(section)
    if missing := set(view.lent(table)) - set(cols):  # a filter on a column that isn't here can't be answered
        if any(t == table and c in missing for t, c in view.reads):
            return []
    for (t, c), wanted in view.filters.items():
        if t != table:
            continue
        if c == FLAG:
            rows = [r for r in rows if (flags[r] or "none") in wanted]
        elif c in (WHO, MOVED):  # when that can't be told, no row is one: every row would be a wrong answer
            rows = [r for r in rows if c in said and set(said[c][1][r]) & set(wanted)]
        elif c in index:
            i = index[c]
            rows = [r for r in rows if set(values_of(section.rows[r][i])) & set(wanted)]
    for (t, c), out in view.excluded.items():
        if t != table:
            continue
        if c == FLAG:
            rows = [r for r in rows if (flags[r] or "none") not in out]
        elif c in said:
            rows = [r for r in rows if not set(said[c][1][r]) & set(out)]
        elif c in index:
            i = index[c]
            rows = [r for r in rows if not set(values_of(section.rows[r][i])) & set(out)]
    for (t, c), preset in view.ages.items():
        if t == table and c in index:
            i = index[c]
            rows = [r for r in rows if _age_matches(section.rows[r][i], preset, today)]
    for (t, c), asked in view.limits.items():
        if t == table and c in index:
            i = index[c]
            rows = [r for r in rows if _within(section.rows[r][i], asked)]
    if table in view.sorts:
        column, descending = view.sorts[table]
        if column == FLAG:
            rows.sort(key=lambda r: FLAG_ORDER.get(flags[r], 5), reverse=descending)
        elif column in index:
            i = index[column]
            keyed = [(sort_key(section.rows[r][i]), r) for r in rows]
            # Numbers before text when a column mixes them, either way round; blanks always last.
            numbers = sorted((x for x in keyed if isinstance(x[0], float)), key=lambda x: x[0], reverse=descending)
            texts = sorted((x for x in keyed if isinstance(x[0], str)), key=lambda x: x[0], reverse=descending)
            rows = [r for _, r in numbers + texts] + [r for k, r in keyed if k is None]
    elif grouping := _grouping(section, table, view):
        rows.sort(key=lambda r: (grouping.of[r], FLAG_ORDER.get(flags[r], 5)))
    if table in view.tops:
        rows = rows[: view.tops[table]]
    return rows


def on_it(section: Section, table: str, view: View, today: date) -> list[int]:
    """The rows a view's filters keep, whatever it does to their order or number."""
    return _matching_rows(section, table, view.filters_of(lambda key: True), today)


def rows_shown(section: Section, table: str, view: View, today: date) -> list[int]:
    """The rows a view shows, by their place in the table, in its order: the ones ``apply`` keeps."""
    return _matching_rows(section, table, view, today)


def left_out(report: DataReport, view: View) -> set[str]:
    """The tables (by slug) the view leaves out of ``report``: never every one of them."""
    slugs = table_slugs(report)
    out = {t for t in slugs if t in view.omitted}
    return out if len(out) < len(slugs) else set()


def arranged(section: Section, table: str, view: View) -> list[int]:
    """Every column of the section, in the view's order. A column the order names that the table no longer has
    is passed over, and one it doesn't name (new since the view was saved) follows its usual neighbour, so an
    old view opens whatever has changed."""
    index = {s: i for i, s in enumerate(column_slugs(section))}
    out = [index[s] for s in view.orders.get(table, []) if s in index]
    for i in range(len(index)):
        if i not in out:
            out.insert(out.index(i - 1) + 1 if i else 0, i)
    return out


def _visible(section: Section, table: str, view: View, page: bool = False) -> list[int]:
    """The columns a view shows, in its order: on the page, a section's ``optional`` columns only when the view
    picks them."""
    optional = set(section.optional) if page else set()
    slugs = column_slugs(section)
    shown = [
        i
        for i in arranged(section, table, view)
        if (table, slugs[i]) not in view.hidden
        and (section.columns[i] not in optional or view.picks((table, slugs[i])))
    ]
    return shown or [0]  # never hide every column


def _names(section: Section, table: str, view: View) -> dict[str, str]:
    """What each column is called, by slug: the table's, and those the view asks other reports for that aren't here."""
    missing = {c: column_words(c) for c in view.lent(table)}
    return missing | dict(zip(column_slugs(section), section.columns, strict=True))


def describe(report: DataReport, view: View) -> list[str]:
    """The view in words, for a filtered PDF or XLSX."""
    out = []
    omitted = left_out(report, view)
    for table, section in zip(table_slugs(report), report.sections, strict=True):
        if table not in view.tables() or table in omitted:
            continue
        names = _names(section, table, view)
        names[FLAG] = section.flag_name
        parts = []
        for name, found, word in (
            ("who", WHO, ""),
            ("moved", MOVED, f" since {section.since}" if section.since else ""),
        ):
            for values, only in (
                (view.filters.get((table, found)), "only"),
                (view.excluded.get((table, found)), "not"),
            ):
                if values:
                    shown = f"{only} {' or '.join(values)}{word}"
                    parts.append(shown if getattr(section, name) or not section.rows else f"{shown} (not known)")
        for (t, c), values in view.filters.items():
            if t == table and c in names:
                shown = [FLAGS.get(v, v) for v in values] if c == FLAG else [v or "blank" for v in values]
                parts.append(f"{names[c]} is {' or '.join(shown)}")
        for (t, c), values in view.excluded.items():
            if t == table and c in names:
                shown = [FLAGS.get(v, v) for v in values] if c == FLAG else [v or "blank" for v in values]
                parts.append(f"{names[c]} is not {' or '.join(shown)}")
        for (t, c), preset in view.ages.items():
            if t == table and c in names:
                parts.append(f"{names[c]}: {_age_said(preset)}")
        for (t, c), asked in view.limits.items():
            if t == table and c in names:
                parts += [f"{names[c]}: {words}" for words in limit_words(asked)]
        if table in view.tops:
            parts.append(f"the first {view.tops[table]} rows")
        if grouping := _grouping(section, table, view):
            parts.append(f"grouped by {grouping.name}")
        there = set(column_slugs(section))
        parts += [f"without {column_words(c)}" for c in view.lent(table) if c not in there]
        hidden = sum(1 for t, c in view.hidden if t == table and c in names)
        if hidden:
            parts.append(f"{hidden} column{'s' if hidden > 1 else ''} hidden")
        if parts:
            parts.insert(
                0,
                f"{len(_matching_rows(section, table, view, report.generated_at.date()))} of {len(section.rows)} rows",
            )
            out.append(f"{section.title}: {', '.join(parts)}.")
    if omitted:
        titles = [s.title for t, s in zip(table_slugs(report), report.sections, strict=True) if t in omitted]
        out.append(f"Left out: {', '.join(titles)}.")
    return out


_WORDS = {
    WHO: "Who",
    MOVED: "What changed",
    "mfa": "MFA",
    "ip": "IP",
    "id": "ID",
    "url": "URL",
    "dns": "DNS",
    "spf": "SPF",
    "dkim": "DKIM",
    "dmarc": "DMARC",
}


def column_words(column: str) -> str:
    """A column by its slug, in words, where the report itself isn't at hand ("last-sign-in": "Last sign-in")."""
    if column in (WHO, MOVED):
        return _WORDS[column]
    own, _, report = column.rpartition(FROM)
    if own and report in REPORTS:  # a column from another report (``borrowed_slug``)
        return f"{column_words(own)} ({REPORTS[report][0]})"
    words = [_WORDS.get(w, w) for w in column.split("-")]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


def filter_words(view: View) -> list[str]:
    """The view's filters in words without its report ("Admin: Yes", "Status: not Disabled"), one per column."""

    def said(column: str, value: str) -> str:
        return FLAGS.get(value, value) if column == FLAG else value or "Blank"

    out = []
    for (_t, c), values in view.filters.items():
        if c == FLAG and set(values) >= {"critical", "high"} and set(values) <= set(REVIEW):
            out.append("To review")
        else:
            out.append(f"{column_words(c)}: {' or '.join(said(c, v) for v in values)}")
    out += [
        f"{column_words(c)}: not {' or '.join(said(c, v) for v in values)}" for (_t, c), values in view.excluded.items()
    ]
    out += [f"{column_words(c)}: {_age_said(preset)}" for (_t, c), preset in view.ages.items()]
    out += [f"{column_words(c)}: {words}" for (_t, c), asked in view.limits.items() for words in limit_words(asked)]
    return out


def in_words(view: View) -> list[str]:
    """Everything a view does, in words without its report: its filters, then its sort, rows, columns and tables."""
    out = filter_words(view)
    out += [f"first {n} rows" for n in view.tops.values()]
    out += [f"sorted by {column_words(c)}{', highest first' if d else ''}" for c, d in view.sorts.values()]
    for count, one, many in (
        (len(view.hidden), "column hidden", "columns hidden"),
        (len(view.shown), "column added", "columns added"),
        (len(view.omitted), "table left out", "tables left out"),
    ):
        if count:
            out.append(f"{count} {one if count == 1 else many}")
    if view.orders:
        out.append("columns moved")
    if view.by:
        out.append("grouped another way")
    out += [f"counted by {'flag' if c == FLAG else column_words(c)}" for c in view.counts.values()]
    out += [f"with {column_words(c)}" for table in view.borrowed for c in view.lent(table)]
    return out


def carry(view: View, report: DataReport) -> tuple[View, View]:
    """The filters of ``view`` (on another report) that ``report`` can use too, and those it can't: (kept, dropped).
    One carries to each table with the same column when a row there has one of its values, so moving from a report
    to the next keeps to the same department or person and never opens on no rows. The sort and columns stay behind,
    since each report has its own."""
    kept, dropped = View(), View()
    tables = [
        (table, section, dict(zip(column_slugs(section), range(len(section.columns)), strict=True)))
        for table, section in zip(table_slugs(report), report.sections, strict=True)
    ]
    for name in FILTERS:
        for (old, column), wanted in getattr(view, name).items():
            found = False
            for table, section, at in tables:
                if column == FLAG:
                    fits = name in ("filters", "excluded") and bool(set(section.flags) & set(wanted))
                elif column in (WHO, MOVED):
                    said = _about_rows(section).get(column)
                    fits = said is not None and any(set(values) & set(wanted) for values in said[1])
                elif column not in at:
                    fits = False
                elif name == "ages":
                    fits = any(as_date(row[at[column]]) for row in section.rows)
                elif name == "limits":
                    fits = any(_within(row[at[column]], wanted) for row in section.rows)
                else:
                    fits = any(v in wanted for row in section.rows for v in values_of(row[at[column]]))
                if fits:
                    getattr(kept, name)[(table, column)] = copy.copy(wanted)
                    found = True
            if not found:
                getattr(dropped, name)[(old, column)] = wanted
    return kept, dropped


def apply(report: DataReport, view: View) -> DataReport:
    """A copy of the report with the view applied to its tables (and their charts drawn), for downloads."""
    from . import unsure  # it imports this module

    if not view or not report.sections:
        return figures(report)
    out = copy.copy(report)
    today = report.generated_at.date()
    out.sections = []
    omitted = left_out(report, view)
    for table, section in zip(table_slugs(report), report.sections, strict=True):
        if table in omitted:
            continue
        rows = _matching_rows(section, table, view, today)
        cols = _visible(section, table, view)
        flags = section.flags or [None] * len(section.rows)
        beside = _said_beside(section, table, view)
        grouping = _grouping(section, table, view)
        if grouping and section.columns.index(grouping.covers) not in cols:
            grouping = None  # the rows keep their order, but a column left out isn't said in another

        def cell(r: int, i: int, section=section, grouping=grouping):
            return grouping.cell(section, r, i, download=True) if grouping else section.rows[r][i]

        out.sections.append(
            Section(
                section.title,
                [section.columns[i] for i in cols] + [name for name, _ in beside],
                rows=[[cell(r, i) for i in cols] + [said[r] for _, said in beside] for r in rows],
                flags=[flags[r] for r in rows],
                intro=section.intro,
                empty=unsure.none_left(section, table, view, today) if section.rows and not rows else section.empty,
                compare=section.compare,
                flag_name=section.flag_name,
                group=section.group,
                group_ids=section.group_ids,
                filter_columns=section.filter_columns,
                optional=section.optional,
                keys=[section.keys[r] for r in rows] if section.keys else [],
                review=section.review,
                chart=section.chart,
                figure=chart(section, table, rows, by=view.counts.get(table, "")),
                part=section.part,
                about=section.about,
                borrowed={k: v for k, v in section.borrowed.items() if section.columns.index(k) in cols},
            )
        )
    out.filtered = describe(report, view)
    # The answer is about every row, and a file of some of them would seem to disagree with it. It can also say what's
    # in a column that was left out on purpose, such as whose a device is.
    if view.fewer_rows or view.hidden:
        out.answer = None
    return out


def _said_beside(section: Section, table: str, view: View) -> list[tuple[str, list[str]]]:
    """The columns a download adds for a filter on what the rows' cells don't say: who each is about, or what happened
    to it, with what its cells said before."""
    said = _about_rows(section)
    out = []
    if (table, WHO) in view.filters and WHO in said:
        name, values = said[WHO]
        out.append((name, [", ".join(v) for v in values]))
    if (table, MOVED) in view.filters and MOVED in said:
        name, values = said[MOVED]
        was = section.was or [{}] * len(section.rows)
        seen = set(_visible(section, table, view))  # a column that's left out isn't said here either
        told = []
        for r, row in enumerate(section.rows):
            words = [v for v in values[r] if v != CHANGED or not was[r]]
            words += [
                f"{section.columns[i]} was {str(old) or 'blank'}"
                for i, old in was[r].items()
                if i in seen and i < len(row) and section.columns[i] not in NOTE_COLUMNS
            ]
            told.append("; ".join(words) or (CHANGED if values[r] else ""))
        out.append((name, told))
    return out


def figures(report: DataReport) -> DataReport:
    """The report with each table's chart drawn for a download (no view: every row)."""
    for table, section in zip(table_slugs(report), report.sections, strict=True):
        if section.chart and not section.figure:
            section.figure = chart(section, table, list(range(len(section.rows))))
    return report


# -- Charts that follow the table ------------------------------------------------------------


def _amount(cell) -> tuple[float, str] | None:
    """A number cell as ``(value, kind)``: kind is "count", "size", "money" or "number"; None if it isn't one."""
    if hasattr(cell, "currency"):  # identity_reports.Money
        return float(cell), "money"
    if isinstance(cell, int) and not isinstance(cell, bool):
        return float(cell), "count"
    if _is_number(cell):
        return float(cell), "number"
    text = str(cell).strip()
    m = _SIZE.match(text)
    if m:
        try:
            return _float(m[1]) * _SIZES[m[2]], "size"
        except ValueError:
            return None
    if re.fullmatch(r"\d{1,3}(,\d{3})*|\d+", text):
        return float(text.replace(",", "")), "count"
    return None


def _shown(value: float, kind: str, like=None) -> str:
    if kind == "size":
        from .sharepoint import size

        return size(value)
    if kind == "money" and like is not None:
        return str(type(like)(value, like.currency))
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.1f}"


COUNTED = 12  # bars when rows are counted by a column somebody picked; the rest are added up as "Other"
MOST_FILTERED = 25  # values one bar's link may filter on
_BUILD = re.compile(r"^(.*\S)\s*\(\d+(?:\.\d+){2,}\)$")  # "Windows 11 24H2 (10.0.26100.7019)"


def _without_build(value: str) -> str:
    """A version without its build number, so a count of them has a bar for each version, not for each update."""
    m = _BUILD.match(value)
    return m[1] if m else value


def _counts_by(section: Section, table: str, view: View | None, by: str = "") -> str:
    """The column somebody picked to count this table's rows by, if it's here, or ""."""
    by = view.counts.get(table, "") if view is not None else by
    return by if by == FLAG and any(section.flags) or by in column_slugs(section) else ""


def chart(
    section: Section,
    table: str,
    rows: list[int],
    view: View | None = None,
    path: str = "",
    by: str = "",
    titled: bool = True,
) -> str:
    """The section's chart (``Section.chart``) of the given rows, which are the ones the view leaves, or how many of
    them have each value of the column somebody picked (``View.counts``; ``by`` for a download).

    With a ``view`` (the page), each bar links to the table filtered to its value, or back to every row
    when it's the filter already; without one (a PDF) the bars are plain. ``titled`` is False where the page says what
    is counted itself.
    """
    spec, picked = section.chart, _counts_by(section, table, view, by)
    slugs = column_slugs(section)
    if picked:
        spec = Chart(FLAG if picked == FLAG else section.columns[slugs.index(picked)], top=COUNTED)
    if spec is None or not rows:
        return ""
    flags = section.flags or [None] * len(section.rows)
    if spec.by == FLAG:
        column = FLAG
    elif spec.by in section.columns:
        at = section.columns.index(spec.by)
        column = slugs[at]
    else:
        return ""
    measures = [section.columns.index(c) for c in spec.series if c in section.columns]
    total_at = section.columns.index(spec.total) if spec.total in section.columns else None
    sums: dict[str, list[float]] = {}
    shown_totals: dict[str, float] = {}
    kind, like = "count", None
    behind: dict[str, dict[str, None]] = {}  # the values each bar is for: its own, or every build of a version
    several = False  # whether a row can have more than one value, and so be in more than one bar
    for r in rows:
        keys = [flags[r] or "none"] if column == FLAG else values_of(section.rows[r][at])
        several = several or len(keys) > 1
        if picked and column != FLAG:
            for i, value in enumerate(keys):
                keys[i] = _without_build(value)
                behind.setdefault(keys[i], {})[value] = None
        amounts = []
        for i in measures:
            got = _amount(section.rows[r][i])
            amounts.append(got[0] if got else 0.0)
            if got and got[1] != "count":
                kind, like = got[1], section.rows[r][i] if got[1] == "money" else like
        stated = _amount(section.rows[r][total_at]) if total_at is not None else None
        for key in dict.fromkeys(keys):
            totals = sums.setdefault(key, [0.0] * max(len(measures), 1))
            for n, amount in enumerate(amounts or [1.0]):
                totals[n] += amount
            if stated:
                shown_totals[key] = shown_totals.get(key, 0.0) + stated[0]
    if not measures:
        kind = "count"
    order = list(sums)
    if spec.ranked:
        order.sort(
            key=lambda k: (-(shown_totals.get(k, 0.0) if total_at is not None else sum(sums[k])), str(k).lower())
        )
    shown, rest = order[: spec.top], order[spec.top :]
    wanted = view.filters.get((table, column), []) if view is not None else []
    series = [(c, tone) for c, tone in zip([section.columns[i] for i in measures], spec.tones, strict=False)]

    def value(keys: list[str], totals: list[float]) -> float:
        return sum(shown_totals.get(k, 0.0) for k in keys) if total_at is not None else sum(totals)

    def detail(label: str, keys: list[str], totals: list[float]) -> str:
        head = f"{label}: "
        if total_at is not None:
            head += f"{_shown(value(keys, totals), kind, like)} {spec.total.lower()}: "
        if not measures:
            return head + plural_rows(int(totals[0]))
        if len(measures) == 1 and total_at is None:
            return head + _shown(totals[0], kind, like)
        return head + ", ".join(
            f"{_shown(v, kind, like)} {c.lower()}" for v, (c, _) in zip(totals, series, strict=False)
        )

    if total_at is not None and measures:  # what the series leave of the stated total, as a grey "Other" part
        left = {k: max(shown_totals.get(k, 0.0) - sum(sums[k]), 0.0) for k in sums}
        if any(v > 0.005 * max(shown_totals.values(), default=0) for v in left.values()):
            for k in sums:
                sums[k] = [*sums[k], left[k]]
            series.append((spec.rest, "muted"))

    def opens(values: list[str]) -> str:
        """The table with exactly the rows a bar counts, or "" where no address says that."""
        if set(wanted) == set(values):  # it's what the table is filtered to: back to every row
            return link(path, view.without_values((table, column)), anchor(table))
        if (
            table in view.tops
            or (several and wanted)
            or len(values) > MOST_FILTERED
            or any(len(v) > 200 for v in values)
        ):
            return ""
        return link(path, view.only_values((table, column), values), anchor(table))

    items = []
    for key in shown:
        label = FLAGS.get(key, key) if column == FLAG else (key or "Blank")
        values = list(behind.get(key, [key]))
        items.append(
            charts.Bar(
                label,
                sums[key],
                _shown(value([key], sums[key]), kind, like),
                opens(values) if view is not None else "",
                bool(wanted) and set(wanted) == set(values),
                detail(label, [key], sums[key]),
            )
        )
    if rest and spec.other:
        totals = [sum(sums[k][n] for k in rest) for n in range(len(sums[rest[0]]))]
        label = f"Other ({len(rest)})"
        items.append(
            charts.Bar(label, totals, _shown(value(rest, totals), kind, like), detail=detail(label, rest, totals))
        )
    title = _chart_title(spec, section)
    if not spec.title and title.lower() in section.title.lower():  # "Sign-ins by country" says it already
        title = ""
    return charts.bars(
        items,
        label=f"{section.title}: {title}" if title else section.title,
        series=series if len(series) > 1 else None,
        title=title if titled else "",
    )


def _chart_title(spec: Chart, section: Section) -> str:
    return spec.title or f"By {_lower(section.flag_name if spec.by == FLAG else spec.by)}"


def _lower(name: str) -> str:
    """A column's name in the middle of a sentence: "operating system", but "MFA status" and "IP address"."""
    first = name.split(" ", 1)[0]
    return name if first != first.capitalize() or len(first) == 1 else name[:1].lower() + name[1:]


def plural_rows(n: int) -> str:
    return f"{n:,} row" if n == 1 else f"{n:,} rows"


# -- What the page draws ----------------------------------------------------------------


@dataclass
class Option:
    label: str
    count: int
    active: bool
    href: str
    out: bool = False  # the value's rows are left out
    out_href: str = ""  # leave them out, or put them back ("" where a value can't be left out: date presets)


@dataclass
class Column:
    name: str
    slug: str
    index: int
    kind: str  # text | date | num | flag
    hidden: bool = False
    optional: bool = False  # one of the section's optional columns, left out until shown
    toggle_href: str = ""  # show or hide it
    earlier_href: str = ""  # swap it with the shown column before it, or the one after ("" at either end)
    later_href: str = ""
    place: int = 0  # where it comes among the shown columns, from 1
    sort: str | None = None  # asc | desc
    sort_href: str = ""
    options: list[Option] = field(default_factory=list)  # values, or date presets
    filtered: bool = False
    width: str = "m"  # s | m | l, from its longest value (``_width``): how wide the page lets it be
    lent: Lent | None = None  # where it's from, when that's another report. ``toggle_href`` then takes it out

    @property
    def heading(self) -> str:
        """The name for a heading that may wrap: never at a hyphen ("Sign-in" stays whole)."""
        return (self.lent.name if self.lent else self.name).replace("-", "\N{NON-BREAKING HYPHEN}")


SHORT_TEXT = 16  # a column whose values are all this short never wraps
LONG_TEXT = 48  # one with a value longer than this gets room to wrap at a readable width


def _width(cells: list, kind: str) -> str:
    """How much room a column needs: "s" short values on one line, "l" long text, "m" in between."""
    if kind in ("num", "date"):
        return "s"
    longest = max((len(c.short or c) if isinstance(c, Many) else len(str(c)) for c in cells), default=0)
    return "s" if longest <= SHORT_TEXT else "l" if longest > LONG_TEXT else "m"


CHIP_VALUES = 2  # values of one column with a chip each; more share one


@dataclass
class Chip:
    label: str
    href: str  # the same view without this filter


def room(rows: int, limit: int | None) -> int:
    """How many of ``rows`` to draw when a page has room for ``limit`` (None: any number). A few over are drawn too,
    since leaving out a handful saves nothing."""
    return rows if limit is None or rows <= limit + limit // 5 else limit


def has_words(text: str, words: list[str]) -> bool:
    """Whether a row says all of these words, in any order, as the search box over its table looks for them."""
    text = text.lower()
    return all(w in text for w in words)


def shares(counts: list[int], limit: int) -> list[int]:
    """How many of each list to keep so that ``limit`` are kept in all: short lists whole, and what's left
    shared evenly between the long ones, so one very long list doesn't push the others out."""
    kept, room = [0] * len(counts), limit
    order = sorted(range(len(counts)), key=lambda i: counts[i])
    for n, i in enumerate(order):
        kept[i] = min(counts[i], room // (len(order) - n))
        room -= kept[i]
    return kept


@dataclass
class Group:
    """Rows that share a value of the section's ``group`` column, under one collapsible heading."""

    label: str
    anchor: str
    rows: list[tuple[list, str | None, object]]  # (cells of the shown columns, flag, row key)
    whole: Group | None = None  # the group these are only the first rows of (TableView.first)
    heading: Heading | None = None  # what's said beside its name, under one of the section's ``groupings``
    total: int = 0  # how many rows it has when no filter leaves any out

    @property
    def line(self) -> str:
        """What the heading says about its rows, while it's about every one of them that shows."""
        return self.heading.line if self.heading and self.count == self.total else ""

    @property
    def flag(self) -> str | None:
        """The worst flag in the group, counting rows the page leaves for "Show all"."""
        rows = (self.whole or self).rows
        return min((f for _, f, _ in rows), key=lambda f: FLAG_ORDER.get(f, 5), default=None)

    @property
    def count(self) -> int:
        """How many rows the group has, counting those the page leaves for "Show all"."""
        return len((self.whole or self).rows)

    @property
    def words(self) -> str:
        """What the heading says, which counts for each of its rows when they're searched."""
        side = [self.heading.side] if self.heading and self.heading.side else []
        return " ".join([self.label, *side])

    def having(self, words: list[str]) -> Group:
        """The group with only the rows a search finds: its own when it has them all."""
        rows = [r for r in self.rows if has_words(f"{self.words} {row_words(r[0], r[1])}", words)]
        return self if len(rows) == len(self.rows) else replace(self, rows=rows)


def row_words(cells: list, flag: str | None) -> str:
    """What a row is searched by: what its cells say, and its flag."""
    return " ".join(map(str, cells)) + (f" {flag}" if flag else "")


@dataclass
class Drawn:
    """The rows of a table a page draws (``TableView.drawn``)."""

    rows: list[tuple[list, str | None]]
    groups: list[Group]
    keys: list
    found: int  # every row with the words searched for, drawn or not


class Cells(list):
    """The cells a row of the page draws, which know the row of the section they're from (``at``)."""

    at: int = 0

    @classmethod
    def of(cls, row: list, columns: list[int], at: int) -> Cells:
        cells = cls(row[i] for i in columns)
        cells.at = at
        return cells


@dataclass
class TableView:
    section: Section
    slug: str
    columns: list[Column]
    flag: Column | None
    rows: list[tuple[list, str | None]]  # (cells of the visible columns, flag)
    chips: list[Chip]
    clear_href: str
    show_all_href: str
    default_order_href: str = ""  # the report's own column order; "" when the columns are in it
    keys: list = field(default_factory=list)  # each shown row's key (Section.keys), for row actions
    tops: list[Option] = field(default_factory=list)  # Every row, or the first 10, 25, 50 or 100 after sorting
    omitted: bool = False  # the view leaves the table out: the page says so, with omit_href to put it back
    omit_href: str = ""  # leave the table out, or put it back; "" when it's the only table shown
    # Rows under collapsible headings when the section has a group column and the table isn't sorted;
    # the group column is then left out of the rows, since the heading says it.
    groups: list[Group] = field(default_factory=list)
    group_column: Column | None = None
    grouping: Grouping | None = None  # which of the section's ``groupings`` they're under; None for its own
    ways: list[Option] = field(default_factory=list)  # what the rows can be grouped by, when there's a choice
    chart: str = ""  # the section's chart of the rows shown, each bar opening its rows
    # What its rows can be counted by, for the menu on the chart or, without one, in Columns. When the table has a chart
    # of its own, or one is picked, the first goes back to that.
    counts: list[Option] = field(default_factory=list)
    count_title: str = ""  # what the chart shows: "By operating system"
    missing: list[Chip] = field(default_factory=list)  # columns asked for from other reports that aren't here
    add_href: str = ""  # the page to add one from (web/lending.py), "" where none can be
    marks: list[Column] = field(default_factory=list)  # filters on what the rows' cells don't say (WHO, MOVED)
    page_rows: int = 0  # how many rows the page draws at first; 0 for PAGE_ROWS
    opener: object = None  # what selecting a row opens (rows.Opener); None on a page whose rows open nothing

    def drawn(self, limit: int | None, words: list[str] | None = None) -> Drawn:
        """What the page draws: the first ``limit`` rows (None: every row) of those with all of ``words``, or, under
        group headings, that many in all with some from every group, so a long group doesn't hide the ones after it."""
        rows, groups, keys = self.rows, self.groups, self.keys
        if words and groups:
            groups = [g for g in (group.having(words) for group in groups) if g.rows]
            rows = [(cells, flag) for group in groups for cells, flag, _ in group.rows]
        elif words:
            at = [i for i, (cells, flag) in enumerate(rows) if has_words(row_words(cells, flag), words)]
            rows, keys = [rows[i] for i in at], [keys[i] for i in at] if keys else []
        n = room(len(rows), limit)
        if n < len(rows):
            groups = [
                replace(group, rows=group.rows[:k], whole=group)
                for group, k in zip(groups, shares([len(group.rows) for group in groups], n), strict=True)
                if k
            ]
        return Drawn(rows[:n], groups, keys[:n], len(rows))

    @property
    def review(self) -> int:
        """How many of the rows shown are to review: with a filter on, what it leaves, as the count beside it is."""
        return sum(1 for _, flag in self.rows if flag in REVIEW)

    @property
    def grouped_by(self) -> str:
        """What the rows are under headings by, in words."""
        return self.grouping.name if self.grouping else self.section.group.lower()

    @property
    def intro(self) -> str:
        """What the grouping says about the whole table, while it shows every row."""
        return self.grouping.intro if self.grouping and len(self.rows) == self.total else ""

    @property
    def visible(self) -> list[Column]:
        return [c for c in self.columns if not c.hidden]

    @property
    def shown(self) -> list[Column]:
        """The columns each row draws: the visible ones, less the group column while grouped."""
        return [c for c in self.visible if not (self.groups and c is self.group_column)]

    @property
    def notes(self) -> list[int]:
        """Indexes into ``shown`` of the columns the page draws as a line under each row (``NOTE_COLUMNS``)."""
        shown = self.shown
        if len(shown) < NOTES_FROM:
            return []
        return [i for i, c in enumerate(shown) if i and c.name in NOTE_COLUMNS]

    @property
    def repeated(self) -> list[int]:
        """Indexes into ``shown`` of the note columns (``notes``) that say the same thing under every row shown,
        two rows or more: the page says it once above the table (``said_once``) instead of under each row.
        Downloads keep the column."""
        if len(self.rows) < 2:
            return []
        out = []
        for i in self.notes:
            at = self._visible_index(i)
            texts = {str(cells[at]).strip() for cells, _flag in self.rows}
            if len(texts) == 1 and next(iter(texts)) not in EMPTY_NOTES:
                out.append(i)
        return out

    @property
    def said_once(self) -> list[tuple[str, object]]:
        """(column name, cell) for each repeated note, as the page says it above the table."""
        return [(self.shown[i].name, self.rows[0][0][self._visible_index(i)]) for i in self.repeated]

    def _visible_index(self, shown_index: int) -> int:
        """Where a ``shown`` column's cell is in each row of ``rows`` (which hold every visible column)."""
        col = self.shown[shown_index]
        return next(n for n, c in enumerate(self.visible) if c is col)

    @property
    def filters(self) -> list[Column]:
        return [c for c in ([self.flag] if self.flag else []) + self.marks + self.columns if c.options]

    @cached_property
    def _telling(self) -> set[str]:
        """What the page shows beside the rows: only what they're filtered on, so a table stays quiet until asked."""
        return {c.slug for c in self.marks if c.filtered}

    def pills(self, cells: Cells, column: Column) -> list[str]:
        """What to say beside a cell: beside the row's name, that it's new or fixed; beside a person, who they are."""
        said = []
        if MOVED in self._telling and column is self.visible[0]:
            said += [v for v in self.section.moved[cells.at] if v != CHANGED]
        if WHO in self._telling and column is self._person:
            said += self.section.who[cells.at]
        return said

    @cached_property
    def _person(self) -> Column:
        """The column that names whose each row is, else the first."""
        return next((c for c in self.visible if c.name in PERSON_COLUMNS), self.visible[0])

    def before(self, cells: Cells, column: Column) -> str | None:
        """What a cell said at the start of the period, when that's what the rows are filtered on and it differs."""
        if MOVED not in self._telling or not self.section.was:
            return None
        was = self.section.was[cells.at]
        return (str(was[column.index]) or "blank") if column.index in was else None

    @property
    def ask(self) -> Column | None:
        """The column the table's own filter button is for (``Section.ask``), when it has values to choose."""
        return next((c for c in self.columns if c.name == self.section.ask and c.options), None)

    @property
    def folded(self) -> bool:
        """Whether the page folds the table to its heading: until someone filters, sorts or arranges it."""
        shaped = self.chips or self.chosen or any(c.sort for c in self.columns)
        return self.section.folded and bool(self.section.rows) and not shaped

    @property
    def hidden_count(self) -> int:
        return sum(c.hidden for c in self.columns)

    @property
    def chosen(self) -> bool:
        """Whether the view picks this table's columns (the section's optional columns aside)."""
        return bool(self.default_order_href) or any(c.hidden != c.optional for c in self.columns)

    @property
    def total(self) -> int:
        return len(self.section.rows)

    @property
    def flagged_href(self) -> str:
        review = [o for o in self.flag.options if o.label == "To review"] if self.flag else []
        return review[0].href if review else ""


def link(path: str, view: View, anchor: str = "") -> str:
    query = view.query()
    joined = ("&" if "?" in path else "?") + query if query else ""  # the path may carry its own (a past day)
    return f"{path}{joined}{'#' + anchor if anchor else ''}"


def anchor(table: str) -> str:
    return f"t-{table}"


def _option_order(value: str):
    """Filter values in order: numbers and sizes smallest first, then words A to Z, then blank."""
    k = sort_key(value)
    return (value == "", k is None, not isinstance(k, float), k if isinstance(k, float) else str(k or ""))


def _options(
    cells: list, key: Key, view: View, path: str, table: str, kind: str, today: date, always: bool = False
) -> list[Option]:
    if kind == "date":
        dates = Counter((as_date(c), getattr(c, "days", None)) for c in cells if str(c) != NOT_LISTED)
        counts = {p: sum(n for (d, days), n in dates.items() if is_age(d, p, today, days)) for p in AGES}
        active = view.ages.get(key)
        if active and active not in counts:
            counts[active] = sum(n for (d, days), n in dates.items() if is_age(d, active, today, days))
        return [
            Option(age_words(p), counts[p], active == p, link(path, view.toggle_age(key, p), anchor(table)))
            for p in counts
            if counts[p] or active == p
        ]
    wanted = view.filters.get(key, [])
    out = view.excluded.get(key, [])
    if kind == "num" and not always and not wanted and not out:
        return []  # a column of numbers is for sorting; a filter would list every value
    counts: Counter = Counter(v for c in cells for v in values_of(c))
    if (
        not wanted
        and not out
        and not (2 <= len(counts) <= MAX_VALUES and len(counts) < len(cells))
        and not (always and len(counts) >= 2)
    ):
        return []
    values = sorted(counts, key=_option_order)
    values += [v for v in wanted + out if v not in counts]
    return [
        Option(
            v or "Blank",
            counts.get(v, 0),
            v in wanted,
            link(path, view.toggle_value(key, v), anchor(table)),
            out=v in out,
            out_href=link(path, view.toggle_out(key, v), anchor(table)),
        )
        for v in values
    ]


def _count_options(
    section: Section, table: str, columns: list[Column], flag: Column | None, view: View, path: str
) -> list[Option]:
    """The columns worth counting rows by: words, where some rows share a value. Numbers and dates aren't, nor what's
    different on nearly every row."""
    if len(section.rows) < 2:
        return []

    def option(label: str, column: str | None, on: bool) -> Option:
        return Option(label, 0, on, link(path, view.counted_by(table, column), anchor(table)))

    picked = _counts_by(section, table, view)
    out = []
    if flag and len(set(section.flags)) > 1:
        out.append(option(flag.name, FLAG, picked == FLAG))
    for c in columns:
        if c.kind != "text" and c.slug != picked:
            continue
        values = {_without_build(v) for row in section.rows for v in values_of(row[c.index])}
        shared = len(values) < len(section.rows) and (len(values) <= MAX_VALUES or 2 * len(values) <= len(section.rows))
        if c.slug == picked or (len(values) > 1 and shared and c.name not in NOTE_COLUMNS):
            out.append(option(c.name, c.slug, c.slug == picked))
    own = section.chart
    if own and (own.by == FLAG or own.by in section.columns):
        name = section.flag_name if own.by == FLAG else own.by
        if not own.series:  # it counts rows by one of these already
            out = [o for o in out if o.label != name or o.active]
        out.insert(0, option(own.title or name, None, not picked))
    elif picked:
        out.insert(0, option("Don't count", None, False))
    return out


def table_view(report: DataReport, index: int, view: View, path: str) -> TableView:
    section = report.sections[index]
    table = table_slugs(report)[index]
    today = report.generated_at.date()
    slugs = column_slugs(section)
    rows = _matching_rows(section, table, view, today)
    visible = _visible(section, table, view, page=True)
    shown = set(visible)
    sort = view.sorts.get(table)
    columns = []
    for i, (name, s) in enumerate(zip(section.columns, slugs, strict=True)):
        key = (table, s)
        cells = [r[i] for r in section.rows]
        kind = _kind(cells)
        col = Column(
            name,
            s,
            i,
            kind,
            hidden=i not in shown,
            filtered=key in view.filters or key in view.ages or key in view.limits,
        )
        col.optional = name in section.optional
        col.width = _width(cells, kind)
        col.toggle_href = link(path, view.toggle_hidden(key, col.optional), anchor(table))
        col.lent = section.borrowed.get(name)
        if col.lent:
            asked = next(b for b in view.borrowed.get(table, []) if borrowed_slug(*b) == s)
            col.toggle_href = link(path, view.without_borrowed(table, *asked), anchor(table))
        col.sort = ("desc" if sort[1] else "asc") if sort and sort[0] == s else None
        # First click: text A to Z, numbers largest first; then flip.
        descending = col.sort == "asc" if col.sort else (kind == "num" and i > 0)
        col.sort_href = link(path, view.sorted_by(table, s, descending), anchor(table))
        col.options = _options(cells, key, view, path, table, kind, today, always=name in section.filter_columns)
        columns.append(col)
    flag = None
    if any(section.flags):
        key = (table, FLAG)
        counts = Counter(f or "none" for f in section.flags)
        wanted = view.filters.get(key, [])
        flag = Column(section.flag_name, FLAG, -1, "flag", filtered=key in view.filters)
        flag.sort = ("desc" if sort[1] else "asc") if sort and sort[0] == FLAG else None
        flag.sort_href = link(path, view.sorted_by(table, FLAG, flag.sort == "asc"), anchor(table))
        review = [f for f in REVIEW if counts[f]] if len(counts) > 1 or wanted else []
        if review:  # one option for everything flagged for review, then each level
            reviewing = sorted(wanted) == sorted(review)
            base = view.without(key)
            target = base
            if not reviewing:
                target.filters[key] = review
            flag.options.append(
                Option("To review", sum(counts[f] for f in review), reviewing, link(path, target, anchor(table)))
            )
        out = view.excluded.get(key, [])
        flag.options += [
            Option(
                label,
                counts[f],
                f in wanted,
                link(path, view.toggle_value(key, f), anchor(table)),
                out=f in out,
                out_href=link(path, view.toggle_out(key, f), anchor(table)),
            )
            for f, label in FLAGS.items()
            if (counts[f] and len(counts) > 1) or f in wanted or f in out
        ]
    marks = []
    for c, (name, said) in _about_rows(section).items():
        key = (table, c)
        wanted, out = view.filters.get(key, []), view.excluded.get(key, [])
        counts = Counter(v for values in said for v in values)
        col = Column(name, c, -1, "text", filtered=bool(wanted))
        col.options = [
            Option(
                v,
                counts[v],
                v in wanted,
                link(path, view.toggle_value(key, v), anchor(table)),
                out=v in out,
                out_href=link(path, view.toggle_out(key, v), anchor(table)),
            )
            for v in dict.fromkeys([*sorted(counts), *wanted, *out])
            if v in wanted or v in out or counts[v] < len(section.rows) or c == WHO
        ]
        marks.append(col)
    missing = [
        Chip(column_words(borrowed_slug(*b)), link(path, view.without_borrowed(table, *b), anchor(table)))
        for b in view.borrowed.get(table, [])
        if borrowed_slug(*b) not in slugs
    ]
    names = _names(section, table, view) | {FLAG: section.flag_name, WHO: "Who", MOVED: "What changed"}
    names |= {c.slug: c.name for c in marks}
    chips = []
    for (t, c), values in view.filters.items():
        if t == table and c in names:
            labels = [FLAGS.get(v, v) if c == FLAG else (v or "Blank") for v in values]
            if len(values) > CHIP_VALUES:  # one filter, as a figure's link sets it: one chip, not a row of them
                words = f"{names[c]}: {labels[0]} or {len(values) - 1} others"
                chips.append(Chip(words, link(path, view.without_values((t, c)), anchor(table))))
                continue
            for v, label in zip(values, labels, strict=True):
                chips.append(Chip(f"{names[c]}: {label}", link(path, view.toggle_value((t, c), v), anchor(table))))
    for (t, c), values in view.excluded.items():
        if t == table and c in names:
            for v in values:
                label = FLAGS.get(v, v) if c == FLAG else (v or "Blank")
                chips.append(Chip(f"{names[c]}: not {label}", link(path, view.toggle_out((t, c), v), anchor(table))))
    for (t, c), preset in view.ages.items():
        if t == table and c in names:
            chips.append(Chip(f"{names[c]}: {_age_said(preset)}", link(path, view.without((t, c)), anchor(table))))
    for (t, c), asked in view.limits.items():
        if t == table and c in names:
            for name, words in zip(asked, limit_words(asked), strict=True):
                target = link(path, view.without_limit((t, c), name), anchor(table))
                chips.append(Chip(f"{names[c]}: {words}", target))
    if table in view.tops:
        n = view.tops[table]
        chips.append(Chip(f"First {n} rows", link(path, view.with_top(table, None), anchor(table))))
    flags = section.flags or [None] * len(section.rows)
    keys = [section.keys[r] for r in rows] if len(section.keys) == len(section.rows) else []
    arrangement = arranged(section, table, view)
    counts = _count_options(section, table, [columns[i] for i in arrangement], flag, view, path)
    picked = _counts_by(section, table, view)
    spec = Chart(FLAG if picked == FLAG else section.columns[slugs.index(picked)]) if picked else section.chart
    tv = TableView(
        section,
        table,
        [columns[i] for i in arrangement],
        flag,
        rows=[(Cells.of(section.rows[r], visible, r), flags[r]) for r in rows],
        chips=chips,
        clear_href=link(path, view.without_filters(table), anchor(table)),
        show_all_href=link(
            path, view.showing_all(table, [(table, c.slug) for c in columns if c.optional]), anchor(table)
        ),
        default_order_href=link(path, view.with_order(table, None), anchor(table))
        if visible != sorted(visible)
        else "",
        keys=keys,
        chart=chart(section, table, rows, view, path, titled=not counts),
        counts=counts,
        count_title=_chart_title(spec, section) if spec else "",
        missing=missing,
        marks=marks,
    )
    if len(section.rows) > TOPS[0] or table in view.tops:
        at = view.tops.get(table)
        tv.tops = [
            Option("Every row", len(section.rows), at is None, link(path, view.with_top(table, None), anchor(table)))
        ]
        tv.tops += [
            Option(f"First {n}", n, at == n, link(path, view.with_top(table, n), anchor(table)))
            for n in TOPS
            if n < len(section.rows) or at == n
        ]
    slugs_all = table_slugs(report)
    tv.omitted = table in left_out(report, view)
    if tv.omitted or len([t for t in slugs_all if t not in view.omitted]) > 1:
        tv.omit_href = link(path, view.toggle_omit(table), anchor(table))
    if section.groupings and section.rows:
        chosen = view.by.get(table)
        tv.ways = [
            Option(name, 0, chosen == key, link(path, view.grouped_by(table, key), anchor(table)))
            for key, name in [(None, section.group.lower()), *((k, g.name) for k, g in section.groupings.items())]
        ]
        if chosen not in section.groupings:
            tv.ways[0].active = True
    if grouping := _grouping(section, table, view):
        tv.grouping = grouping
        at = section.columns.index(grouping.covers)
        tv.group_column = columns[at]
        cells_of = [i for i in visible if i != at]
        sizes = Counter(grouping.of)
        under: dict[int, Group] = {}
        for n, r in enumerate(rows):
            h = grouping.of[r]
            if h not in under:
                heading = grouping.headings[h]
                under[h] = Group(heading.label, heading.anchor, [], heading=heading, total=sizes[h])
            cells = Cells(grouping.cell(section, r, i) for i in cells_of)
            cells.at = r
            under[h].rows.append((cells, flags[r], keys[n]))
        tv.groups = list(under.values())
    elif section.group in section.columns and table not in view.sorts:
        at = section.columns.index(section.group)
        tv.group_column = columns[at]
        cells_of = [i for i in visible if i != at]
        groups: dict[str, Group] = {}
        for n, r in enumerate(rows):  # in row order, so the builder's order of groups holds
            label = str(section.rows[r][at])
            if label not in groups:
                groups[label] = Group(label, section.group_ids.get(label) or f"{table}-g-{slug(label)}", [])
            groups[label].rows.append((Cells.of(section.rows[r], cells_of, r), flags[r], keys[n] if keys else None))
        tv.groups = list(groups.values())
    _moves(tv, arrangement, view, path)
    return tv


def _moves(tv: TableView, arrangement: list[int], view: View, path: str) -> None:
    """Links that move each shown column one place earlier or later. A column swaps with its neighbour on the
    page: hidden columns are stepped over, and the lines under a row (``notes``) move among themselves."""
    slugs = column_slugs(tv.section)
    notes = set(tv.notes)
    shown = {c.index for c in tv.visible}
    for lane in (
        [c for i, c in enumerate(tv.shown) if i not in notes],
        [c for i, c in enumerate(tv.shown) if i in notes],
    ):
        for n, col in enumerate(lane):
            col.place = n + 1
            for step in (-1, 1):
                if not 0 <= n + step < len(lane):
                    continue
                order = [i for i in arrangement if i != col.index]
                order.insert(order.index(lane[n + step].index) + (step > 0), col.index)
                seen = [i for i in order if i in shown]
                # Back in the report's own order, as far as anyone can see: no order to carry.
                wanted = [slugs[i] for i in order] if seen != sorted(seen) else None
                href = link(path, view.with_order(tv.slug, wanted), anchor(tv.slug))
                if step < 0:
                    col.earlier_href = href
                else:
                    col.later_href = href


def table_views(report: DataReport, view: View, path: str) -> list[TableView]:
    tables = [table_view(report, i, view, path) for i in range(len(report.sections))]
    long = [tv for tv in tables if not tv.groups and room(len(tv.rows), SHARED_ROWS) < len(tv.rows)]
    if len(long) > 1:
        for tv in long:
            tv.page_rows = min(SHARED_ROWS, PAGE_ROWS)
    return tables


# -- Headline figures that open their rows -----------------------------------------------


def rows_view(report: DataReport, rows: Rows) -> tuple[View, str]:
    """The view (and table anchor) that shows the rows behind a headline figure."""
    slugs = table_slugs(report)
    titles = [s.title for s in report.sections]
    if rows.table not in titles:
        return View(), ""
    index = titles.index(rows.table)
    table, section = slugs[index], report.sections[index]
    names = dict(zip(section.columns, column_slugs(section), strict=True))
    if any(section.flags):  # the flag column by its name ("Severity" on Findings), values as flags
        names.setdefault(section.flag_name, FLAG)
    view = View()
    for column, value in rows.where.items():
        if column in names:
            view.filters[(table, names[column])] = list(value) if isinstance(value, (list, tuple)) else [str(value)]
    if rows.flagged:  # nothing to review still filters, so the table shows none rather than everything
        view.filters[(table, FLAG)] = [f for f in REVIEW if f in section.flags] or list(REVIEW)
    if rows.age and rows.age[0] in names and age_words(rows.age[1]):
        view.ages[(table, names[rows.age[0]])] = rows.age[1]
    for column in rows.some:
        if column in section.columns:
            at = section.columns.index(column)
            nothing = sorted({v for r in section.rows for v in values_of(r[at])} & {"", "0"})
            if nothing:  # with no such row, the table already shows only the ones that count
                view.excluded[(table, names[column])] = nothing
    if rows.who:
        view.filters[(table, WHO)] = list(rows.who)
    if rows.moved:
        view.filters[(table, MOVED)] = list(rows.moved)
    return view, anchor(table)


def rows_link(report: DataReport, rows: Rows | None, path: str = "") -> str:
    """``path?query#anchor`` for a headline figure, or "" when it has nothing to point at."""
    if rows is None:
        return ""
    view, where = rows_view(report, rows)
    return link(path, view, where) if where else ""


def part_view(report: DataReport, part: Part) -> tuple[View, str]:
    """The view that opens the rows a few words of an answer are about, in every table they're in."""
    view, first = View(), ""
    for rows in part.rows:
        more, where = rows_view(report, rows)
        if where:
            view, first = View.parse([*view.params(), *more.params()]), first or where
    return view, first


def answer_links(report: DataReport, path: str = "") -> list[list[tuple[str, str]]]:
    """The answer's sentences, each as (words, where they lead or "")."""

    def leads(part: Part) -> str:
        view, where = part_view(report, part)
        return link(path, view, where) if where else ""

    said = (report.answer.first, report.answer.then) if report.answer else ()
    return [[(p.text, leads(p)) for p in sentence] for sentence in said]


def headline_links(report: DataReport, path: str = "") -> dict[str, list[str] | dict]:
    """Where each tile and highlight leads. A figure named like a table leads to that table. Those of each part of a
    joined report (``DataReport.joined``) are under the part's key."""
    titles = {s.title for s in report.sections}

    def target(item) -> str:
        rows = getattr(item, "rows", None)
        if rows is None and item.label in titles:
            rows = Rows(item.label)
        return rows_link(report, rows, path)

    def of(r: DataReport) -> dict:
        return {"tiles": [target(t) for t in r.tiles], "highlights": [target(h) for h in r.highlights]}

    return of(report) | {part.key: of(part) for part in report.joined}


def flagged_link(report: DataReport, path: str = "") -> str:
    """Every row flagged for review, in every table."""
    view = View()
    first = ""
    for table, section in zip(table_slugs(report), report.sections, strict=True):
        review = [f for f in REVIEW if f in section.flags]
        if review:
            view.filters[(table, FLAG)] = review
            first = first or anchor(table)
    return link(path, view, first) if first else ""
