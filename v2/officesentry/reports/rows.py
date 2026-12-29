"""What selecting a row of a report table opens. One rule, everywhere:

* a row that is a person, device, mailbox, group or site opens that one's page;
* any other row (a link somebody clicked, a sign-in, a policy, an app) opens its own details: every column, what it
  means, the pages of whoever and whatever it names, and the rows that go with it;
* a row that counts another table's rows ("Operating systems") opens that table with only those (``Section.behind``);
* a row with nothing more to show than the page already does opens nothing, and doesn't look as if it would.

Details are the same report with ``?row=<table>.<code>`` in its address (``web/reports.py``, ``web/across.py``), so
they're read from the report as the reader has it and hold nothing it doesn't. The code is a digest, so no name or
address is in the link. It's made from the columns that name the row (``Section.named_by``) where those are the row's
own, and from the whole row and the pages it links to where they aren't, so a link opens that row or none: one that has
gone, or can't be told from another any more, is said to be gone.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from hashlib import blake2s

from . import views
from .data_reports import DataReport, Many, RowsLink, Section

ROW = "row"  # the address's parameter
CLIENT = "Client"  # the first column of a table of every client's rows (rollups.TENANT)
WIDE = 5  # a table with fewer columns than this has nothing left to show, unless the row names something
MOST_RELATED = 5
MOST_PAGES = 6
MOST_BEHIND = 3  # other tables whose rows about the same thing are shown in the details
MOST_LINES = 3  # and rows of each
MOST_SAID = 5  # and columns of each row
# Values that say too little for "others like it" to mean anything.
VAGUE = frozenset(
    {"", "yes", "no", "on", "off", "none", "unknown", "not known", "not given", "not read", "nothing", "-"}
)
PAGE_KINDS = {
    "users": "person",
    "devices": "device",
    "mailboxes": "mailbox",
    "groups": "group",
    "sites": "site",
}
PAGE_ICONS = {"person": "person", "device": "device", "mailbox": "mail", "group": "users", "site": "library"}


@dataclass
class Page:
    """A page of Office Sentry the row names, or where Microsoft keeps the thing itself."""

    name: str
    href: str
    kind: str = ""  # person | device | mailbox | group | site | "" (a client's report, or one of a list)
    outside: bool = False


@dataclass
class Related:
    count: int
    text: str  # "with the same Link to: prizes.example"
    href: str


@dataclass
class Line:
    """A row of another table, in the details of the one it goes with."""

    name: object
    said: list[tuple[str, object]]  # its other columns, those with something in them
    href: str = ""  # what selecting it in its own table opens
    in_place: bool = False  # its details, which open over the same page
    flag: str | None = None


@dataclass
class Behind:
    """The rows of another of the report's tables about the same thing: who a policy would stop."""

    table: str
    count: int
    href: str  # the table with only these
    lines: list[Line]


@dataclass
class Details:
    """One row, opened."""

    table: str  # the title of its table
    slug: str
    name: str
    flag: str | None = None
    facts: list[tuple[str, object]] = field(default_factory=list)
    notes: list[tuple[str, object]] = field(default_factory=list)  # what it means and what to do, in sentences
    pages: list[Page] = field(default_factory=list)
    behind: list[Behind] = field(default_factory=list)
    related: list[Related] = field(default_factory=list)
    report: str = ""  # the key of the report its table is in
    tenant_id: int | None = None  # the client it's from
    key: object = None  # its section's key for it (``Section.keys``), for a page that lets something be done to it
    section: Section | None = None  # and the row as its table has it
    cells: list = field(default_factory=list)
    elsewhere: object = None  # which other clients have the same (``about.Elsewhere``), for whoever may compare them
    story: object = (
        None  # how long it's been like this, and what came before and after (``web/story.py``), for the team
    )
    more: object = None  # who it's about, the sign-ins behind it and text for a ticket (``web/row_extras.py``), too

    @property
    def reads(self) -> str:
        """The report the row's table comes from: on a joined report, the part's."""
        return (self.section.part if self.section else "") or self.report


def page_kind(href: str) -> str:
    """What a page in Office Sentry is about, by its address ("/tenants/1/devices/abc" is a device's)."""
    parts = href.split("?")[0].split("#")[0].split("/")
    return PAGE_KINDS.get(parts[3], "") if len(parts) == 5 and parts[1] == "tenants" else ""


def page_icon(href: str) -> str:
    """The icon (``_macros.html``) for the page an address opens."""
    return PAGE_ICONS.get(page_kind(href), "arrow")


def _digest(kind: str, values) -> str:
    said = "\x1f".join(str(v) for v in values)
    return blake2s(f"{kind}\x1f{said}".encode(), digest_size=9).hexdigest()


def _hrefs(value) -> list[str]:
    """Where a cell's links go. Two devices, or two clients, can share a name and everything else a table says."""
    inside = value.hrefs.values() if isinstance(value, Many) else ()
    return [str(h) for h in (getattr(value, "page_href", ""), getattr(value, "safe_href", None), *inside) if h]


def _names(section: Section) -> tuple[str, ...]:
    names = section.named_by
    if CLIENT in section.columns[:1]:  # each client's rows: the same person or policy can be in several
        own = section.about if section.about is not None else tuple(section.columns[1:2]) if section.compare else ()
        names = (CLIENT, *own) if own else ()
    return names


def codes(section: Section) -> list[str]:
    """A code for each row, in the section's order."""
    at = [section.columns.index(c) for c in _names(section) if c in section.columns]
    named = [tuple(str(row[i]) for i in at) for row in section.rows]
    seen = Counter(named)
    return [
        _digest("name", name)
        if at and any(name) and seen[name] == 1
        # Not the strip of a policy's last 12 months, which is worked out for whoever is reading and moves every day.
        else _digest("row", [*(v for v in row if not hasattr(v, "bar")), *(h for v in row for h in _hrefs(v))])
        for name, row in zip(named, section.rows, strict=True)
    ]


class Opener:
    """What the rows of one table on a page open (``TableView.opener``)."""

    in_place = True  # the details are this page's, so rows.js opens them over it

    def __init__(
        self,
        report: DataReport,
        tv: views.TableView,
        view: views.View,
        path: str,
        every_column: bool,
        beside: dict[str, set[int]] | None = None,
    ):
        self.report, self.tv, self.view, self.path = report, tv, view, path
        self.section = tv.section
        self.every_column = every_column
        self.beside = beside  # the columns its other tables show, for a reader kept to them (``open_rows``)
        base = views.link(path, view)
        self.base = f"{base}{'&' if '?' in base else '?'}{ROW}={tv.slug}."

    @cached_property
    def codes(self) -> list[str]:
        return codes(self.section)

    @cached_property
    def columns(self) -> list[int]:
        """The columns the reader's details may hold, by where they are in the section."""
        return [c.index for c in self.tv.columns if self.every_column or not c.hidden]

    @cached_property
    def lead(self) -> int:
        """Which of the columns shown (``tv.shown``) opens the row: the first that isn't which client it's from."""
        names = [c.name for c in self.tv.shown]
        return 1 if names[:1] == [CLIENT] and len(names) > 1 else 0

    @cached_property
    def lists_things(self) -> bool:
        """Whether each row is about the one thing its lead column names: a list of people or devices, not of what
        each of them did, where the same one comes up again and again."""
        section, names = self.section, _names(self.section)
        about = [n for n in names if n != CLIENT]
        shown = self.tv.shown
        if len(about) != 1 or not shown or shown[self.lead].name != about[0]:
            return False
        at = section.columns.index(about[0])
        pages = [href for row in section.rows if (href := getattr(row[at], "page_href", ""))]
        return len(pages) == len(set(pages))

    @cached_property
    def says_more(self) -> bool:
        """Whether the details hold something the table doesn't show, whatever the row."""
        return len(self.columns) > len(self.tv.visible) or bool(self.section.meanings) or len(self.columns) >= WIDE

    @cached_property
    def shared(self) -> list[tuple[int, set[str]]]:
        """Columns another table of the report has too, by where they are here, with the values found there."""
        found = _elsewhere(self.report, self.tv.slug, self.section, self.beside)
        return [(i, set(counts)) for i, _table, _column, counts in found if i in self.columns]

    def page(self, cells: views.Cells) -> str:
        """The page of what the row is, or "" when it's something that has none."""
        return getattr(cells[self.lead], "page_href", "") or "" if self.lists_things and cells else ""

    def details(self, cells: views.Cells) -> str:
        """The address of the row's details, or "" when there's nothing more to say about it."""
        row = self.section.rows[cells.at]
        if behind := self.section.behind.get(str(row[0])):
            return views.rows_link(self.report, behind, self.path)
        more = (
            self.says_more
            or any(_has_page(row[i]) for i in self.columns if self.section.columns[i] != CLIENT)
            or any(set(views.values_of(row[i])) & values for i, values in self.shared)
        )
        return self.base + self.codes[cells.at] if more else ""


class ByKey:
    """What the rows of a table open when each has a page of its own under its key (``Section.keys``): a finding."""

    lead = 0
    in_place = False

    def __init__(self, tv: views.TableView, href: Callable[[object], str]):
        self.tv, self.href = tv, href

    def page(self, cells: views.Cells) -> str:
        return ""

    def details(self, cells: views.Cells) -> str:
        return self.href(self.tv.section.keys[cells.at])


def _has_page(value) -> bool:
    return bool(
        getattr(value, "page_href", "")
        or getattr(value, "safe_href", None)
        or (isinstance(value, Many) and (value.hrefs or value.short))
    )


def open_rows(
    report: DataReport, tables: list[views.TableView], view: views.View, path: str, every_column: bool = True
) -> None:
    """Make every row of these tables open something, by the rule above. ``every_column`` is False for a client's own
    people: their details keep to the columns the table is showing, and to the other tables as they're shown."""
    beside = {tv.slug: {c.index for c in tv.columns if not c.hidden} for tv in tables if not tv.omitted}
    for tv in tables:
        tv.opener = Opener(report, tv, view, path, every_column, None if every_column else beside)


def _elsewhere(report: DataReport, slug: str, section: Section, beside: dict[str, set[int]] | None = None):
    """(column here, table slug there, column slug there, how many rows have each value) for each column of words that
    another of the report's tables has under the same name. ``beside`` keeps to these tables and columns of theirs."""
    names = {name: i for i, name in enumerate(section.columns)}
    for other_slug, other in zip(views.table_slugs(report), report.sections, strict=True):
        if other_slug == slug or not other.rows:
            continue
        for j, (name, column) in enumerate(zip(other.columns, views.column_slugs(other), strict=True)):
            i = names.get(name)
            if beside is not None and j not in beside.get(other_slug, ()):
                continue
            if i is None or views._kind([r[j] for r in other.rows]) != "text":
                continue
            counts = Counter(v for r in other.rows for v in set(views.values_of(r[j])))
            yield i, other_slug, column, {v: n for v, n in counts.items() if v.lower() not in VAGUE}


def _empty(value) -> bool:
    return str(value).strip().lower() in ("", "0", "-", "–", "none", "no", "nobody")


def _line(tv: views.TableView, at: int, shared: int) -> Line:
    """The row at ``at`` in a table, without the column that says what it has in common (``shared``)."""
    row = tv.section.rows[at]
    shown = [c for c in tv.visible if c.index != shared and c.name not in views.NOTE_COLUMNS and c.name != CLIENT]
    lead = next((c for c in shown if str(row[c.index]).strip()), None)
    said = [(c.name, row[c.index]) for c in shown if c is not lead and not _empty(row[c.index])]
    page = details = ""
    if tv.opener and not tv.omitted:
        cells = views.Cells.of(row, [c.index for c in tv.shown], at)
        page = tv.opener.page(cells)
        details = "" if page else tv.opener.details(cells)
    return Line(
        row[lead.index] if lead else tv.section.title,
        said[:MOST_SAID],
        page or details,
        f"{ROW}=" in details,
        (tv.section.flags or [None] * (at + 1))[at],
    )


def _behind(opener: Opener, at: int, tables: list[views.TableView]) -> list[Behind]:
    """What the other tables say about what this row is about: the thing its first column names."""
    if not opener.tv.shown:
        return []
    lead = opener.tv.shown[opener.lead].index
    if opener.section.columns[lead] == CLIENT or CLIENT in opener.section.columns[:1]:
        return []  # another client's can have the same name
    own = set(views.values_of(opener.section.rows[at][lead]))
    if len(own) != 1:
        return []
    value = own.pop()
    by_slug = {tv.slug: tv for tv in tables}
    found = []
    for i, table, column, counts in _elsewhere(opener.report, opener.tv.slug, opener.section, opener.beside):
        tv = by_slug.get(table)
        if i != lead or tv is None or value not in counts:
            continue
        there = views.column_slugs(tv.section).index(column)
        rows = [n for n, row in enumerate(tv.section.rows) if value in views.values_of(row[there])]
        rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        first = sorted(rows, key=lambda n: rank.get(tv.section.flags[n] if tv.section.flags else None, 4))
        target = opener.view.without_filters(table)
        target.filters[(table, column)] = [value]
        href = views.link(opener.path, target, views.anchor(table))
        lines = [line for n in first[:MOST_LINES] if (line := _line(tv, n, there)).said]
        if lines:
            found.append(Behind(tv.section.title, len(rows), href, lines))
    return found[:MOST_BEHIND]


def _related(opener: Opener, at: int) -> list[Related]:
    section, view, path = opener.section, opener.view, opener.path
    row = section.rows[at]
    titles = dict(zip(views.table_slugs(opener.report), (s.title for s in opener.report.sections), strict=True))
    shown = set(opener.columns)

    def href(table: str, column: str, value: str) -> str:
        target = view.without_filters(table)
        target.filters[(table, column)] = [value]
        return views.link(path, target, views.anchor(table))

    found = []
    for i, column in enumerate(views.column_slugs(section)):
        if i not in shown or views._kind([r[i] for r in section.rows]) != "text":
            continue
        for value in views.values_of(row[i]):
            if value.lower() in VAGUE or len(value) > 200:
                continue
            n = sum(value in views.values_of(r[i]) for r in section.rows)
            if 1 < n <= len(section.rows) / 2:  # one that most rows have says nothing about this one
                said = f"more here with {section.columns[i]}: {value}"
                found.append((n, Related(n - 1, said, href(opener.tv.slug, column, value))))
    beside = [r for _, r in sorted(found, key=lambda f: f[0])[:MOST_RELATED]]
    behind = []
    for i, table, column, counts in _elsewhere(opener.report, opener.tv.slug, section, opener.beside):
        if i not in shown:
            continue
        for value in views.values_of(row[i]):
            if n := counts.get(value):
                said = f"in {titles[table]} with {section.columns[i]}: {value}"
                behind.append(Related(n, said, href(table, column, value)))
    return (behind[:MOST_RELATED] + beside)[: MOST_RELATED + 2]


def _pages(cells: list[tuple[str, object]]) -> list[Page]:
    found: dict[str, Page] = {}
    for column, v in cells:
        if isinstance(v, RowsLink):  # not a page: the rows it opens are among those that go with this one
            continue
        inside = [(str(v), v.page_href, page_kind(v.page_href))] if getattr(v, "page_href", "") else []
        if isinstance(v, Many):  # who a policy leaves out, say: opened by name, as the row isn't about them
            inside = [(p, v.hrefs[p], "") for p in v.parts if p in v.hrefs]
        for name, href, kind in inside:
            if len([p for p in found.values() if not p.outside]) < MOST_PAGES:
                found.setdefault(href, Page(name, href, kind))
        if outside := getattr(v, "safe_href", None):
            found.setdefault(outside, Page(str(v) if column else "", outside, outside=True))
    return list(found.values())


def _tenant_id(report: DataReport, section: Section, row: list) -> int | None:
    """Which client a row is from: the report's, or in a table of every client's the one its first cell opens."""
    if section.columns[:1] != [CLIENT]:
        return dict(report.tenant or {}).get("id")
    parts = str(getattr(row[0], "page_href", "") or "").split("/")
    return int(parts[2]) if parts[1:2] == ["tenants"] and parts[2:3] and parts[2].isdecimal() else None


def find(report: DataReport, tables: list[views.TableView], asked: str) -> Details | None:
    """The row an address asks for, or None when the report has no such row (any more)."""
    slug, _, code = asked.partition(".")
    tv = next((t for t in tables if t.slug == slug and not t.omitted and t.opener), None)
    if tv is None or code not in tv.opener.codes:
        return None
    opener, section = tv.opener, tv.section
    at = opener.codes.index(code)
    row = section.rows[at]
    cells = [(c.name, row[c.index]) for c in tv.columns if c.index in opener.columns]
    names = [c for c in cells if str(c[1]).strip()]
    first = next((v for name, v in names if name != CLIENT), names[0][1] if names else "")
    details = Details(
        section.title, slug, getattr(first, "short", "") or first, (section.flags or [None] * (at + 1))[at]
    )
    details.report, details.tenant_id = report.key, _tenant_id(report, section, row)
    details.section, details.cells = section, row
    for name, v in names:
        (details.notes if name in views.NOTE_COLUMNS else details.facts).append((name, v))
        for value in views.values_of(v):
            if meaning := section.meanings.get(name, {}).get(value):
                details.notes.append(("What it means", meaning))
    if section.keys:
        details.key = section.keys[at]
    details.pages = _pages(cells)
    details.behind = _behind(opener, at, tables)
    shown = {b.href for b in details.behind}
    details.related = [r for r in _related(opener, at) if r.href not in shown]
    return details
