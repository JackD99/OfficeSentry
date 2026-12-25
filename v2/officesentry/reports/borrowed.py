"""A column from another report, added to a table: "people without MFA, with their last sign-in and job title".

A view asks for one with ``with=<table>:<report>/<column>`` (``views.View.borrowed``), and ``Lender.add`` puts it at the
end of the table before the view is applied. From then on it's a column like any other: it filters, sorts, moves, is
counted by, and is in every download.

**Whose row is it?** The two reports are joined on the page a cell opens, which every report is given when it's built
(``data_reports.link``) and which has Microsoft's id in it. Never on a name: two devices can share one. In the table
asked about it's the first column that opens a person, device, group or site; in the other report, each table whose
first or second column does.

**Who may read what.** ``opens`` says which reports the reader can open on this client, and there's no default: a report
they can't open, one that draws on others they can't open all of, and one that isn't there for the client lend nothing.
Tables marked ``private`` lend nothing to anybody, since they're never sent. What isn't lent leaves no column, only a
note, and a filter on it then keeps no rows (``views._matching_rows``). Client accounts are lent nothing
(``web/reports.py``).

An email or a kept file is the same for everybody who gets it, so it's made with ``for_email``. A scheduled one that
goes to a client's own people too is only lent what that client's portal shows (``shared``). What somebody needs to
be sent one, or to open it later, counts the reports its columns are from (``report_access.view_kind``).

**What a cell says when there's nothing to say.** "Not listed": the other report was read, and doesn't have this person
or thing. "Not known": it couldn't be read, or hasn't been in full. Blank: the row isn't about anybody it could look up.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime

from ..snapshot import TenantSnapshot
from . import data_reports, registry, views
from .about import KINDS
from .data_reports import DataReport, Lent, Many, Opens, Section

NOT_KNOWN = "Not known"
NAMED_IN = 2  # a table is about what one of its first columns opens, or it's about something else


def _opens_a(value) -> str:
    """The kind of page a cell opens ("users"), or ""."""
    parts = (getattr(value, "page_href", "") or "").split("/", 4)
    return parts[3] if len(parts) == 5 and parts[1] == "tenants" and parts[3] in KINDS else ""


def _named(section: Section) -> dict[str, int]:
    """The first column that opens each kind of page."""
    found: dict[str, int] = {}
    for i in range(len(section.columns)):
        for row in section.rows:
            if kind := _opens_a(row[i]):
                found.setdefault(kind, i)
                break
    return found


@dataclass
class _Table:
    """A table that can lend its columns: which of its rows are about each person or thing."""

    section: Section
    kind: str
    at: int  # the column that opens them
    rows: dict[str, list[int]]
    columns: dict[str, int]  # by slug

    @property
    def single(self) -> bool:
        """Whether it's a list of them, with one row each."""
        return all(len(rows) == 1 for rows in self.rows.values())


def _tables(report: DataReport) -> list[_Table]:
    out = []
    for section in report.sections:
        if section.private:
            continue
        named = sorted((i, kind) for kind, i in _named(section).items() if i < NAMED_IN)
        if not named:
            continue
        at, kind = named[0]
        rows: dict[str, list[int]] = {}
        for n, row in enumerate(section.rows):
            if _opens_a(row[at]) == kind:
                rows.setdefault(row[at].page_href, []).append(n)
        columns = {slug: i for i, slug in enumerate(views.column_slugs(section))}
        out.append(_Table(section, kind, at, rows, columns))
    return sorted(out, key=lambda t: (not t.single, -len(t.rows)))


def _together(cells: list) -> object:
    """What several rows about the same one say: the one thing they all do, or a list."""
    said = {str(c): c for c in cells if str(c).strip()}
    if len(said) <= 1:
        return next(iter(said.values()), "")
    parts = dict.fromkeys(p for c in said.values() for p in views.values_of(c))
    both = Many(parts)
    for c in said.values():
        both.hrefs |= c.hrefs if isinstance(c, Many) else {}
        if href := getattr(c, "page_href", ""):
            both.hrefs[str(c)] = href
    return both


@dataclass
class _Source:
    report: DataReport
    tables: list[_Table]

    @property
    def unread(self) -> bool:
        """Whether something it's made from was never read, so what it doesn't list may only be missing."""
        return bool(self.report.unavailable) or any(not at for _title, at in self.report.sources)

    def column(self, slug: str, kinds: Iterable[str]) -> tuple[str, str, dict[str, object]]:
        """What the report calls a column, the kind of thing it's looked up by, and what it says about each of them. The
        longest list that has the column comes first, and other tables only add whoever isn't on it."""
        name, kind, found = "", "", {}
        for t in self.tables:
            absent = {views.slug(c): c for c in t.section.absent}
            if slug not in t.columns and slug not in absent:
                continue
            if t.kind not in kinds or (kind and t.kind != kind):
                continue
            kind = t.kind
            i = t.columns.get(slug)
            name = name or (absent[slug] if i is None else t.section.columns[i])
            for href, rows in t.rows.items():
                if href not in found:
                    found[href] = "" if i is None else _together([t.section.rows[r][i] for r in rows])
        return name, kind, found


@dataclass
class Offer:
    """A column another report could lend a table."""

    report: str
    column: str
    name: str
    rows: int  # how many of the table's rows it says something about
    example: str
    added: bool = False  # it's there already


@dataclass
class Offered:
    """What one report could lend it."""

    key: str
    title: str
    group: str
    by: str  # the column here its rows are looked up by
    columns: list[Offer] = field(default_factory=list)


class Lender:
    """Adds columns from a client's other reports, for one reader. ``opens`` is what they can open on this client, or
    None for nobody in particular, who is lent nothing."""

    def __init__(
        self,
        conn,
        tenant,
        now: datetime,
        *,
        opens: Opens | None,
        as_of: datetime | None = None,
        snap: TenantSnapshot | None = None,
        makes: Opens | None = None,
        shared: Opens | None = None,
    ):
        self.conn, self.tenant, self.now, self.as_of = conn, tenant, now, as_of
        self.opens = opens
        self.makes = makes or opens  # the ``opens`` the other reports are built with
        self.shared = shared  # for a client's own people: the reports its portal shows. None when it isn't for them
        self._snap = snap
        self._hidden: frozenset[str] | None = None
        self._sources: dict[str, _Source] = {}

    @property
    def snap(self) -> TenantSnapshot:
        if self._snap is None:
            self._snap = TenantSnapshot(self.conn, self.tenant, as_of=self.as_of)
        return self._snap

    def refuses(self, key: str) -> str:
        """Why a report lends this reader nothing, in words that follow what's left out, or ""."""
        if key not in data_reports.REPORTS:
            return "because that report isn't in this version"
        if self.opens is None or not self.opens(key):
            return "because you can't open that report"
        if not data_reports.whole(key, self.opens):
            return "because you can't open every report it's put together from"
        if self.shared and not (self.shared(key) and data_reports.whole(key, self.shared)):
            return "because that report isn't shared with this client's own people"
        if self._hidden is None:
            self._hidden = registry.hidden(self.conn, self.tenant)
        return "because that report isn't there for this client" if key in self._hidden else ""

    def _source(self, key: str) -> _Source:
        """Another report, for a reader ``refuses`` has let through."""
        if key not in self._sources:
            report = data_reports.build(
                self.conn, self.tenant, key, self.now, as_of=self.as_of, snap=self.snap, opens=self.makes
            )
            if self.as_of and not report.unavailable:
                data_reports.link(self.snap, report.sections)
            self._sources[key] = _Source(report, [] if report.unavailable else _tables(report))
        return self._sources[key]

    def _linked(self, section: Section) -> Section:
        """The table with its names linked, which a report of a past day doesn't have."""
        if self.as_of is None:
            return section
        linked = replace(section, rows=[list(row) for row in section.rows])
        data_reports.link(self.snap, [linked])
        return linked

    # -- Adding what a view asks for ----------------------------------------------------

    def add(self, report: DataReport, view: views.View, fill: frozenset[str] | None = None) -> DataReport:
        """The report with the columns ``view`` asks other reports for. The report itself isn't changed.

        ``fill`` is for one client's rows of a table of every client's (``rollups.all_rows``): the reports that lend to
        some of them. Those columns are there whatever this client's says, so the tables line up, under their slugs
        until ``name_columns``."""
        if not view.borrowed or report.unavailable:
            return report
        out = copy.copy(report)
        out.sections, notes = list(report.sections), {}
        filtered = {c for _, c in (*view.filters, *view.excluded, *view.ages)}
        for n, table in enumerate(views.table_slugs(report)):
            if asked := view.borrowed.get(table):
                out.sections[n] = self._widened(report.sections[n], asked, filtered, notes, fill)
        out.notes = [*report.notes, *notes]
        return out

    def _widened(self, section: Section, asked, filtered: set[str], notes: dict, fill) -> Section:
        rows = self._linked(section).rows
        named = _named(replace(section, rows=rows))
        columns, borrowed, cells = list(section.columns), dict(section.borrowed), []
        for key, column in asked:
            slug = views.borrowed_slug(key, column)
            title = data_reports.REPORTS[key][0] if key in data_reports.REPORTS else ""
            if why := self.refuses(key):
                if fill is None:
                    notes[left_out(slug, slug in filtered, why)] = None
                if fill is None or key not in fill:
                    continue
                notes[f"{views.column_words(slug)} is “{NOT_KNOWN}”, {why}."] = None
                name, by, found, blank = "", "", {}, NOT_KNOWN
                at = None
            elif fill is not None and not rows:  # nothing to look up, and another client says what it's called
                name, by, found, blank, at = "", "", {}, NOT_KNOWN, None
            else:
                source = self._source(key)
                name, kind, found = source.column(column, named or KINDS)
                if not name and fill is None and not source.unread:
                    notes[left_out(slug, slug in filtered, f"because {title} doesn't have it to add here")] = None
                    continue
                at = named.get(kind)
                by = section.columns[at] if at is not None else ""
                blank = NOT_KNOWN if source.unread else views.NOT_LISTED
                if source.report.unavailable:
                    notes[
                        f"{title} couldn't be read, so its columns say “{NOT_KNOWN}”. {source.report.unavailable}"
                    ] = None
                elif source.unread:
                    notes[f"{title} hasn't been read in full, so its columns may say “{NOT_KNOWN}”."] = None
                if at is None and named and len(named) == 1:  # it has no such column for this client now
                    at = next(iter(named.values()))
            lent = Lent(slug, key, title, name, by)
            heading = slug if fill is not None else _heading(lent, column)
            if heading in columns:
                continue
            columns.append(heading)
            borrowed[heading] = lent
            cells.append([self._said(row, at, found, blank) for row in rows])
        if not cells:
            return section
        widened = [[*row, *(c[i] for c in cells)] for i, row in enumerate(section.rows)]
        return replace(section, columns=columns, rows=widened, borrowed=borrowed)

    @staticmethod
    def _said(row: list, at: int | None, found: dict, blank: str) -> object:
        if at is None:
            return blank
        href = getattr(row[at], "page_href", "")
        return found.get(href, blank) if href else ""

    def can_add(self, section: Section) -> bool:
        """Whether a table's rows are about people or things another report could say more about."""
        return self.opens is not None and bool(_named(self._linked(section)))

    # -- What could be added -------------------------------------------------------------

    def offers(self, report: DataReport, table: str, view: views.View) -> list[Offered]:
        """What every other report this reader opens could lend a table, in the order of the report menu: columns it
        doesn't have, of lists with one row for each person or thing, that say something about a row here."""
        n = views.table_slugs(report).index(table)
        section = self._linked(report.sections[n])
        named = _named(section)
        own = {c for c in section.columns if c not in section.borrowed}
        here = {kind: [getattr(row[i], "page_href", "") for row in section.rows] for kind, i in named.items()}
        there = view.borrowed.get(table, [])
        out = []
        for group in registry.grouped(parts=True):
            for key, title, _description in group.reports:
                if key == (section.part or report.key) or self.refuses(key):
                    continue
                source, found = self._source(key), {}
                for t in source.tables:
                    if t.kind not in named or not t.single:
                        continue
                    offered = found.setdefault(t.kind, Offered(key, title, group.title, section.columns[named[t.kind]]))
                    for slug, i in t.columns.items():
                        name = t.section.columns[i]
                        if i == t.at or name in own or name in views.NOTE_COLUMNS:
                            continue
                        if any(slug == o.column for f in found.values() for o in f.columns):
                            continue
                        _name, kind, values = source.column(slug, named)
                        said = [str(values[h]) for h in here[kind] if h and str(values.get(h, "")).strip()]
                        if kind == t.kind and said:
                            offered.columns.append(Offer(key, slug, name, len(said), said[0], (key, slug) in there))
                out += [f for f in found.values() if f.columns]
        return out


def left_out(column: str, filtered: bool, why: str) -> str:
    """What a report says of a column it was asked for and doesn't have."""
    kept = " The filter on it keeps no rows." if filtered else ""
    return f"{views.column_words(column)} is left out, {why}.{kept}"


def lent_nowhere(view: views.View, fill: frozenset[str]) -> list[str]:
    """The same, of every client's rows: the columns whose reports lend to none of them."""
    filtered = {c for _, c in (*view.filters, *view.excluded, *view.ages)}
    slugs = [views.borrowed_slug(*b) for asked in view.borrowed.values() for b in asked if b[0] not in fill]
    why = "because its report can't be opened for any of these clients"
    return [left_out(slug, slug in filtered, why) for slug in dict.fromkeys(slugs)]


def _heading(lent: Lent, column: str) -> str:
    return f"{lent.name or views.column_words(column)} ({lent.title})"


def for_email(
    conn, tenant, now: datetime, as_of: datetime | None = None, snap=None, shared: Opens | None = None
) -> Lender:
    """What lends to a file that's the same for everybody who gets it. Who that may be has been checked against the
    reports it borrows from as well (``report_access.view_kind``). ``shared`` is what the client's portal shows, for an
    email that also goes to the client's own people: a schedule sends what a saved view has become since, so a column
    is only lent from a report somebody chose for them."""
    return Lender(
        conn,
        tenant,
        now,
        opens=data_reports.everything,
        as_of=as_of,
        snap=snap,
        makes=data_reports.emailed,
        shared=shared,
    )


def sources(report: DataReport) -> list[str]:
    """The reports it has columns from."""
    return sorted({lent.report for s in report.sections for lent in s.borrowed.values()})


def everywhere(tenants, view: views.View, lends: Callable[[dict, TenantSnapshot | None], Lender]) -> frozenset[str]:
    """The reports that lend to at least one of these clients' tables: what ``Lender.add`` takes as ``fill``."""
    asked, found = set(view.reports), set()
    for t in tenants:
        if asked == found:
            break
        lender = lends(t, None)
        found |= {key for key in asked - found if not lender.refuses(key)}
    return frozenset(found)


def name_columns(section: Section) -> None:
    """Call the columns ``Lender.add`` put in a table of every client's rows by their names, once a client that has the
    column has said what it's called."""
    for slug, lent in list(section.borrowed.items()):
        column = slug.rpartition(views.FROM)[0]
        heading = _heading(lent, column)
        section.columns[section.columns.index(slug)] = heading
        del section.borrowed[slug]
        section.borrowed[heading] = lent
