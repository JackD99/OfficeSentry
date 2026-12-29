"""Detail reports Microsoft doesn't give you in one place.

Each builder reads stored snapshots and returns titled tables; the page and
the XLSX export only format them. Nothing here calls Microsoft.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from operator import attrgetter
from urllib.parse import quote, urlencode

from .. import (
    adminactivity,
    clouds,
    compliance,
    coverage,
    devices,
    dnscheck,
    expected_changes,
    hybrid,
    mfa_people,
    our_name,
    outsiders,
)
from ..app_access import keys_text, sign_on_certificates
from ..authmethods import mfa_set_up
from ..checks.apps import app_risks, custom_consent_policies, user_consent_level
from ..checks.groups import group_owner_problem, group_type, m365_groups
from ..checks.sharing import SHARING_LEVELS
from ..checks.tenant_settings import GUEST_ROLES, admin_consent_missing
from ..collectors import REGISTRY
from ..licences import last_sign_in, never_signed_in
from ..mailflow import (
    forwarding_allowed,
    inbox_rule_risk,
    is_default_policy,
    is_external,
    mailbox_forwarding,
    tenant_domains,
)
from ..permission_batch import waiting_text
from ..snapshot import TenantSnapshot
from ..text import day, plural, verb
from . import workbook
from .registry import (  # noqa: F401  (read from here)
    DECLARED,
    GROUPS,
    REPORTS,
    ReportGroup,
    by_area,
    grouped,
    hidden,
    parts_of,
    report,
    source_of,
    with_parts,
)
from .set_aside import NoLicence
from .tables import Table


@dataclass(frozen=True)
class Chart:
    """A bar chart of a table's rows, declared on its ``Section`` and drawn after the table's filters apply.

    One bar per value of the ``by`` column (or "flag" for the flag column; each item of a list cell counts
    once), so the chart always matches the filtered table, and each bar opens the table filtered to it.
    ``series`` are number columns (counts, sizes or money) summed and stacked in each bar, with ``tones``
    from ``charts.TONE_FILL`` ("1", "2", "3", "bad"); with none, each bar counts rows. Bars are largest
    first unless ``ranked`` is False (the table's own order), and past ``top`` the rest are folded into
    "Other" (``other=False`` leaves them out). ``views.chart`` does the drawing.
    """

    by: str
    series: tuple[str, ...] = ()
    total: str = ""  # a number column to show as each bar's value, when the series don't add up to it
    rest: str = "Other"  # what the grey part for the rest of ``total`` is called
    title: str = ""  # defaults to "By <column>"
    tones: tuple[str, ...] = ("1", "2", "3")
    ranked: bool = True
    top: int = 8
    other: bool = True


@dataclass
class Heading:
    """One heading of a ``Grouping``, with what's said beside its name."""

    label: str
    value: str = ""  # what a download calls it in the column the headings stand in for; "" for the label
    side: str = ""  # who or what it is, or whose
    line: str = ""  # a sentence about its rows, said only while every one of them is shown
    anchor: str = ""  # its place on the page
    href: str = ""  # a page about its rows together, with what the link to it says
    action: str = ""


@dataclass
class Grouping:
    """Another way to put a table's rows under headings (``Section.groupings``), chosen with ``by=<table>:<its key>``.

    The headings stand in for one column (``covers``), which the page leaves out while they show. Every row is under
    exactly one, so the table counts the same whichever way it's grouped."""

    name: str  # what they're grouped by, in the menu: "person, device or item"
    covers: str
    headings: list[Heading]  # in the order they show
    of: list[int]  # each row's heading, by its place in ``headings``
    cells: dict[int, dict[str, object]] = field(default_factory=dict)  # {row: {column: what it says under its heading}}
    intro: str = ""  # said above the table while every row is shown

    def cell(self, section: Section, row: int, column: int, download: bool = False) -> object:
        """What a cell says while the rows are grouped this way."""
        name = section.columns[column]
        if download and name == self.covers:
            heading = self.headings[self.of[row]]
            return heading.value or heading.label
        return self.cells.get(row, {}).get(name, section.rows[row][column])


@dataclass(frozen=True)
class Lent:
    """Where a column added from another report came from (``borrowed.py``)."""

    slug: str  # what the view calls the column
    report: str  # the key of the report it's from
    title: str  # and its title
    name: str  # what that report calls the column
    by: str = ""  # the column here that says whose or what's row was looked up


@dataclass
class Section:
    title: str
    columns: list[str]
    rows: list[list] = field(default_factory=list)
    flags: list[str | None] = field(default_factory=list)  # severity per row, for highlighting
    intro: str = ""
    empty: str = "Nothing to show."
    # False for event logs (e.g. admin activity), which the change report shouldn't diff like state.
    compare: bool = True
    # Columns that drift every night with use (sizes, file and item counts), which What changed ignores like
    # day counts: a row that only grew isn't a change. A row crossing into or out of the table still is.
    drifts: tuple[str, ...] = ()
    # Page-only extras, used by the Findings page: what the flag column is called, a column whose
    # value groups rows under collapsible headings (with an anchor id per value), columns that always
    # get a value filter however many values they have, and an id per row for row actions.
    flag_name: str = "Flag"
    group: str = ""
    group_ids: dict[str, str] = field(default_factory=dict)
    # Other ways to group its rows than ``group``, by the key ``by=`` names them with (``views.View.by``).
    groupings: dict[str, Grouping] = field(default_factory=dict)
    filter_columns: tuple[str, ...] = ()
    # Columns the page leaves out until someone shows them (Columns), so a wide table fits a laptop with the
    # columns that answer its question. Downloads keep them (views._visible).
    optional: tuple[str, ...] = ()
    # And columns only Every row leaves out (rollups.all_rows), where its Client column takes their room.
    optional_across: tuple[str, ...] = ()
    # An id per row, for row actions and for What changed, which matches rows on it rather than on their name.
    keys: list = field(default_factory=list)
    # Columns whose source couldn't be read this time, so they say "Unknown" or show an id. What changed doesn't compare
    # them with a time when it could be, nor take a row that comes or goes meanwhile for a change.
    unread: tuple[str, ...] = ()
    review: bool = True  # False: rows already dealt with (accepted, resolved), so no "<n> to review"
    chart: Chart | None = None  # drawn from the rows the view leaves (views.chart)
    ask: str = ""  # the column most people narrow this table by first: it gets a button of its own beside Filter
    folded: bool = False  # the page folds the table to its heading and count: past or background, not a problem now
    figure: str = ""  # the chart as drawn for a download, set by views.apply()
    # A row per person or number that isn't for everybody who's sent the report: totals only kept for a while, or what
    # another report shows (the registry's ``unsent``). The page and its downloads have the table;
    # anything emailed, or kept as a copy of what was, leaves it out (``to_send``).
    private: bool = False
    uncut: Section | None = None  # the whole table, when a PDF keeps only its first rows (printing.cap_rows)
    cut: str = ""  # and what the PDF says about it: how many rows there are, and where they all are
    matched: int = 0  # how many rows there were, when Every row kept only the first (rollups.cap_section)
    unmade: int = 0  # how many rows it has, when they weren't made because only another table was wanted (``only``)
    # Where its rows are kept, until they're read (``kept_rows.Kept.fill``): the client and the table's place.
    kept: tuple[int, int] | None = None
    # Collectors without which an empty table would read as good news. When one has never run, the table says
    # it wasn't checked instead (``say_what_is_missing``).
    needs: tuple[str, ...] = ()
    # Columns left out because this client has nothing for them. The page and downloads do without; the API sends
    # them empty, so a tool finds the same columns for every client.
    absent: tuple[str, ...] = ()
    part: str = ""  # on a joined report (``build_joined``): the key of the part it came from, "" for the report's own
    # The columns that say who or what a row is about, for emails sent only when a list has something new
    # (``new_rows``): never a date, a size, a state or a count, which change while the row stays the same thing. None:
    # the first column, in a table What changed compares. (): settings, totals or a log, which have no new rows to tell.
    about: tuple[str, ...] | None = None
    # What a column's values mean, {column: {value: a sentence}}, said in a row's details (``rows.find``) where the
    # table has no room for it.
    meanings: dict[str, dict[str, str]] = field(default_factory=dict)
    # In a table that counts the rows of another ("Operating systems"): what each row counts, by its first value. Only
    # where the other table shows exactly as many.
    behind: dict[str, Rows] = field(default_factory=dict)
    # The id of the account each row is about, or None, for a table of people or of their devices.
    people: list = field(default_factory=list)
    # What isn't in a row's cells but can be filtered on, each row's as a tuple (``answers.add``): who it's about when
    # another report says they matter ("Has left"), and what happened to it since ``since`` ("New"). Empty where that
    # can't be shown to whoever is reading.
    who: list[tuple[str, ...]] = field(default_factory=list)
    moved: list[tuple[str, ...]] = field(default_factory=list)
    was: list[dict[int, object]] = field(default_factory=list)  # what the row's changed cells said then, by column
    since: str = ""  # "24 Nov"
    # The columns at its end that come from other reports, by name (``borrowed.Lender.add``). Only that puts them there,
    # for somebody who opens the report they're from.
    borrowed: dict[str, Lent] = field(default_factory=dict)

    @property
    def named_by(self) -> tuple[str, ...]:
        """The columns that name its rows, or () when it isn't a list something can be new on."""
        if self.about is not None:
            return self.about
        return tuple(self.columns[:1]) if self.compare else ()

    def add(self, row: list, flag: str | None = None, key=None, person: str | None = None) -> None:
        self.rows.append([_cell(v) for v in row])
        self.flags.append(flag)
        self.people.append(person)
        if key is not None:
            self.keys.append(key)

    def worst_first(self) -> None:
        """Put the rows in order of their flag, each with its id and whoever it's about."""
        order = {"critical": 0, "high": 1, "medium": 2, "low": 3, None: 4}
        places = sorted(range(len(self.rows)), key=lambda i: order[self.flags[i]])
        for name in ("rows", "flags", "keys", "people"):
            if len(found := getattr(self, name)) == len(places):
                setattr(self, name, [found[i] for i in places])

    @property
    def flagged(self) -> int:
        return sum(1 for f in self.flags if f in ("critical", "high", "medium"))


@dataclass(frozen=True)
class Link:
    """A cell that links somewhere (a file in SharePoint, say). Only https addresses become links.
    ``page_href`` is set by ``link_pages`` when the address is a site with a page in Office Sentry: pages
    open that, while PDFs and spreadsheets keep the address."""

    text: str
    href: str
    page_href: str = ""

    def __str__(self) -> str:
        return self.text

    @property
    def safe_href(self) -> str | None:
        return self.href if self.href.lower().startswith("https://") else None


class PageLink(str):
    """A name that opens a page in Office Sentry: an account's, a mailbox's, a group's or a site's.

    A ``str``, so comparisons, sorting and exports treat it as the name. Pages link ``page_href``
    (a path in the portal); ``safe_href`` is None so PDFs and spreadsheets show the name alone.
    """

    safe_href = None

    def __new__(cls, text: str, href: str):
        obj = super().__new__(cls, text)
        obj.page_href = href
        return obj

    def __getnewargs__(self):  # so copies and pickles keep the link
        return (str(self), self.page_href)

    @property
    def text(self) -> str:
        return str(self)


class UserLink(PageLink):
    """An account's name that opens its page."""


class RowsLink(PageLink):
    """A number that opens the rows it counts, in a table of the same report."""


class Seen(str):
    """When something last happened, such as a device's last check-in, with how many days ago that was when it was read
    (``days``). Filters by age go by those, as the figures do, so "Not checking in: 2" still opens those 2 when the
    data is days old."""

    def __new__(cls, text: str, days: int):
        obj = super().__new__(cls, text)
        obj.days = days
        return obj

    def __getnewargs__(self):
        return (str(self), self.days)


def seen_on(when: datetime, read: datetime) -> Seen:
    """The date something last happened, with how many calendar days before ``read`` that was."""
    return Seen(when.date().isoformat(), (read.date() - when.date()).days)


class Lapsed(str):
    """What a cell says when it was read too long ago to go by ("Not known"), with what it said then (``was``). What
    changed compares that, since collection stopping or starting again says nothing about the client."""

    def __new__(cls, text: str, was: str):
        obj = super().__new__(cls, text)
        obj.was = was
        return obj

    def __getnewargs__(self):
        return (str(self), self.was)


# The things that can be followed through the reports (``about.py``), by the word in their page's address. A mailbox is
# followed as the account it belongs to: its address is that account's, which is where every table that names it goes.
KINDS = {"users": "person", "devices": "device", "groups": "group", "sites": "site"}


def user_path(tenant_id: int, user_id: str) -> str:
    return f"/tenants/{tenant_id}/users/{quote(str(user_id), safe='')}"


# How other things with a page of their own are named in reports: each function returns {lower-cased name
# or address: page path} for one tenant's latest snapshot. Page modules add theirs on import
# (``mailbox_page.py``, ...), and ``build()`` links every cell that is exactly one of those names.
@dataclass(frozen=True)
class PageIndex:
    """How one kind of page's objects are named in reports: ``build(snap)`` gives lower-cased name -> page path.
    ``where(table title, column)`` says which cells may be a name (None: any cell); a bare display name like
    "Sales" is only linked in a column about groups, while an address is unmistakable anywhere."""

    build: Callable[[TenantSnapshot], dict[str, str]]
    where: Callable[[str, str], bool] | None = None


PAGE_INDEXES: list[PageIndex] = []  # one per kind of page (mailbox_page, group_page, ...)


def page_index(snap: TenantSnapshot) -> list[tuple[dict[str, str], Callable[[str, str], bool] | None]]:
    """Every kind of page's names and where they may be linked, for ``link_pages``. Read once for a snapshot: the
    worker builds every report from one."""
    if (known := snap.memo.get(("page_index", snap.as_of))) is not None:
        return known
    out = []
    for index in PAGE_INDEXES:
        try:
            found = index.build(snap)
        except Exception:  # one kind of page's odd data mustn't take every report down
            logging.getLogger(__name__).exception("Page index %s failed", index.build.__module__)
            continue
        if found:
            out.append((found, index.where))
    snap.memo["page_index", snap.as_of] = out
    return out


def device_link(snap: TenantSnapshot, device: dict, name: str = "") -> str:
    """A device's name as a cell that opens its page: by its ID, since two devices can share a name. ``name`` is what
    a table calls one that has none."""
    text = device.get("deviceName") or device.get("displayName") or ""
    href = devices.page_of(snap, device) if text else ""
    return PageLink(text, href) if href else text or name


def link_pages(
    sections: list[Section], indexes: list[tuple[dict[str, str], Callable | None]], merged: dict | None = None
) -> None:
    """Turn every plain-text cell that is exactly a name in an index into a link to that page, and every
    ``Link`` to an address in one (a site) into a link to its page. People and files are left alone, and a
    name is only linked where its index says it may be. ``merged`` keeps what the kinds of page a column may link to
    add up to, for the client's next report."""
    if not indexes:
        return
    merged = {} if merged is None else merged  # by the numbers of those kinds of page
    for section in sections:
        lookups: list[dict[str, str]] = []
        for column in section.columns if section.rows else ():
            allowed = tuple(n for n, (_, where) in enumerate(indexes) if where is None or where(section.title, column))
            if allowed not in merged:
                merged[allowed] = {k: v for n in reversed(allowed) for k, v in indexes[n][0].items()}
            lookups.append(merged[allowed])
        for i, lookup in enumerate(lookups):
            found, others = _named_in(section.rows, i, lookup)
            for row in section.rows if found or others else ():
                if i >= len(row):
                    continue
                v = row[i]
                if type(v) is str:
                    if href := found.get(v):
                        row[i] = PageLink(v, href)
                elif type(v) is Link and not v.page_href and (href := lookup.get(v.href.lower().rstrip("/"))):
                    row[i] = replace(v, page_href=href)
                elif isinstance(v, Many):
                    v.hrefs |= {p: h for p in v.parts if p not in v.hrefs and (h := lookup.get(p.lower()))}


def _named_in(rows: list[list], column: int, index: dict[str, str]) -> tuple[dict[str, str], bool]:
    """(what the index has for a column's plain-text cells, whether any other cell can hold links). Most columns name
    nothing and repeat a few words, so asking once for each different cell saves going through every row."""
    cells = [row[column] for row in rows if column < len(row)]
    words = {v for v in cells if type(v) is str}
    others = any(t is Link or issubclass(t, Many) for t in set(map(type, cells)))
    return {v: found for v in words if (found := index.get(v.lower()))}, others


def people_index(snap: TenantSnapshot) -> dict[str, str]:
    """Account object IDs by lower-cased sign-in name and email address. Read once for a snapshot."""
    if (known := snap.memo.get(("people_index", snap.as_of))) is not None:
        return known
    out: dict[str, str] = {}
    for u in snap.objects("users", "user") or []:
        for key in ("userPrincipalName", "mail"):
            if isinstance(u.get(key), str) and u[key]:
                out.setdefault(u[key].lower(), u["_id"])
    snap.memo["people_index", snap.as_of] = out
    return out


def link_people(sections: list[Section], tenant_id: int, index: dict[str, str]) -> None:
    """Turn every cell that is exactly an account's sign-in name or address into a link to its page."""
    if not index:
        return
    links: dict[str, UserLink] = {}  # one for each spelling, however many rows name the account
    for section in sections:
        for i in range(max(map(len, section.rows), default=0)):
            found, others = _named_in(section.rows, i, index)
            for v, uid in found.items():
                if v not in links:
                    links[v] = UserLink(v, user_path(tenant_id, uid))
            for row in section.rows if found or others else ():
                if i >= len(row):
                    continue
                v = row[i]
                if type(v) is str:
                    if v in found:
                        row[i] = links[v]
                elif isinstance(v, Many):
                    v.hrefs |= {p: user_path(tenant_id, uid) for p in v.parts if (uid := index.get(p.lower()))}


def link(snap: TenantSnapshot, sections: list[Section]) -> None:
    """Make every name in these tables that has a page in Office Sentry open it."""
    link_people(sections, snap.tenant["id"], people_index(snap))
    link_pages(sections, page_index(snap), snap.memo.setdefault(("merged_index", snap.as_of), {}))


class Many(str):
    """A list cell ("A, B, C") that still knows its items, so a value filter can offer each one.

    On the page a long list shows ``summary`` ("breakglass@contoso.com + 11 admin roles"), or its first two
    items and how many more, and opens in place to the whole list; downloads keep every item. ``hrefs``
    maps items to their pages in Office Sentry (``link_people``)."""

    parts: tuple[str, ...] = ()
    summary: str = ""
    hrefs: dict[str, str]

    def __new__(cls, items, summary: str = ""):
        parts = tuple(str(v) for v in items)
        obj = super().__new__(cls, ", ".join(parts))
        obj.parts = parts
        obj.summary = summary
        obj.hrefs = {}
        return obj

    @property
    def short(self) -> str:
        """What the page shows before the list is opened: "" when the list is short enough to show whole."""
        if self.summary:
            return self.summary
        if len(self.parts) > LIST_WHOLE:
            return f"{', '.join(self.parts[:2])} + {len(self.parts) - 2} more"
        return ""


LIST_WHOLE = 3  # a list cell with this many items or fewer shows them all


@dataclass
class Rows:
    """The rows behind a headline figure: a table, optionally filtered, that the figure links to.

    ``where`` maps column names to a value (or a list of values, any of which match);
    ``age`` is (date column, preset), a key of ``views.AGES`` such as "gt90", or a day;
    ``flagged`` keeps the rows flagged for review;
    ``some`` names columns that mustn't be 0 or blank, for a figure that adds up one column of a table
    ("Anyone links").
    ``who`` and ``moved`` keep the rows about someone who matters, or that changed (``Section.who`` and ``moved``).
    ``by`` says what each row is, for a figure that isn't a count of rows (devices listed by Windows version), so
    the page says so beside the figure rather than opening a different number without a word.
    """

    table: str
    where: dict = field(default_factory=dict)
    age: tuple[str, str] | None = None
    flagged: bool = False
    some: tuple[str, ...] = ()
    by: str = ""
    who: tuple[str, ...] = ()
    moved: tuple[str, ...] = ()


@dataclass
class Trend:
    """A headline figure's history for its sparkline: one value per day with a collection, oldest first."""

    values: list[float]
    first: str  # the oldest value as people read it, for the sparkline's title
    last: str
    since: str  # "12 Jul 2026"
    # What the opened line needs (``graphs``): each value's day, each as people read it, and whether they count things,
    # so that a step is somebody or something joining or leaving.
    days: list[date] = field(default_factory=list)
    said: list[str] = field(default_factory=list)
    counts: bool = False

    @property
    def label(self) -> str:
        return f"Since {self.since}: from {self.first} to {self.last}"


TREND_DAYS = 90


def metric_trend(
    snap: TenantSnapshot,
    key: str,
    now: datetime,
    fmt: Callable[[float], str] | None = None,
    days: int = TREND_DAYS,
    latest: float | None = None,
    share_of: str = "",
) -> Trend | None:
    """The last ``days`` of a metric (``ctx.metric`` keys), the day's last value each day, for a sparkline.

    None with fewer than three days of history: a line through two points says nothing a delta doesn't.
    ``latest`` is the figure beside it when that's worked out for this moment (a link can expire after the last
    collection), so the line ends on it. ``share_of`` is the metric this one is a whole percentage of, for a figure
    that's a share.
    """
    since = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    daily: dict[str, float] = {}
    for captured, value in snap.history(key, since):
        daily[captured[:10]] = value
    for picture in snap.pictures.values():  # read again since the night, which is what the page shows
        if key in picture.metrics:
            daily[picture.read_at[:10]] = picture.metrics[key]
    if share_of:
        whole = {captured[:10]: value for captured, value in snap.history(share_of, since)}
        whole |= {p.read_at[:10]: p.metrics[share_of] for p in snap.pictures.values() if share_of in p.metrics}
        daily = {day: round(100 * value / whole[day]) for day, value in daily.items() if whole.get(day)}
        fmt = fmt or (lambda v: f"{v:g}%")
    if len(daily) < 3:
        return None
    if latest is not None:
        daily[now.strftime("%Y-%m-%d")] = latest
    counts = fmt is None and all(float(v).is_integer() for v in daily.values())
    fmt = fmt or (lambda v: f"{v:,.0f}" if float(v).is_integer() else f"{v:,.1f}")
    days = [date.fromisoformat(d) for d in sorted(daily)]
    values = [daily[d] for d in sorted(daily)]
    said = [fmt(v) for v in values]
    return Trend(values, said[0], said[-1], f"{days[0].day} {days[0]:%b %Y}", days, said, counts)


@dataclass
class Tile:
    """A headline figure above a report's tables. ``tone``: ok, warn or bad."""

    label: str
    value: object
    foot: str = ""
    tone: str | None = None
    rows: Rows | None = None  # what clicking it shows; a figure named like a table links to that table
    trend: Trend | None = None  # a sparkline of its history (``metric_trend()``)
    # Collectors the figure can't do without: when one has never run, a 0 says "Not checked" and any other
    # number says it may be incomplete (``say_what_is_missing``).
    needs: tuple[str, ...] = ()


@dataclass
class Highlight:
    """A key figure shown above the tables, so the page leads with the answer."""

    label: str
    value: object
    foot: str = ""
    tone: str | None = None  # bad | warn | ok, for the dot next to the label
    rows: Rows | None = None  # what clicking it shows, as for Tile
    trend: Trend | None = None  # a sparkline of its history, as for Tile
    needs: tuple[str, ...] = ()  # collectors the figure can't do without, as for Tile
    part: str = ""  # on a page about one thing: the part of it (``Part.key``) the figure sums up, or "attention"
    ids: frozenset[str] | None = None  # on a list of people, mailboxes, groups or sites: the ones the figure counts


@dataclass(frozen=True)
class Part:
    """Some of an answer's words, and the rows they're about: in one table, or shared between several."""

    text: str
    rows: tuple[Rows, ...] = ()


@dataclass(frozen=True)
class Answer:
    """What a report says in a sentence or two, in place of its description (``answers.py``)."""

    first: tuple[Part, ...] = ()  # what matters now
    then: tuple[Part, ...] = ()  # and what changed since the start of the period

    @property
    def text(self) -> str:
        return " ".join("".join(p.text for p in said) for said in (self.first, self.then) if said)

    def __bool__(self) -> bool:
        return bool(self.first or self.then)


@dataclass
class DataReport:
    key: str
    title: str
    description: str
    tenant: dict
    generated_at: datetime
    sections: list[Section] = field(default_factory=list)
    unavailable: str | None = None
    failed: bool = False  # it couldn't be built, rather than having nothing to show
    sources: list[tuple[str, str | None]] = field(default_factory=list)  # (collector title, last read)
    tiles: list[Tile] = field(default_factory=list)
    notice: str = ""  # something to fix before the data is complete, shown above everything
    gaps: str = ""  # why its figures may be short, for a list of clients that shows them without its notes
    chart: str = ""  # server-side SVG
    chart_title: str = ""
    # The chart comes before the first table only where change over time is the report's question; elsewhere the
    # page shows that table's rows first and the chart after them.
    chart_first: bool = False
    footnote: str = ""
    highlights: list[Highlight] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # what couldn't be checked, and why
    filtered: list[str] = field(default_factory=list)  # the table view a download applies, in words
    following: str = ""  # who or what a download is only about (``about.only``)
    # For a report read in parts, what each part held: "read", "waiting" (for the client to approve a new
    # permission) or "failed". What changed only compares two days that read the same parts.
    parts: dict[str, str] = field(default_factory=dict)
    # The reports this one draws on that the person reading it can open (``build``); empty for most reports.
    usable: frozenset[str] = frozenset()
    collectors: tuple[str, ...] = ()  # the data sources it was made from, for this person (``build``)
    # The one table wanted (its slug), for a page that shows one from every client. A builder may use it to count the
    # rows of its other tables (``Section.unmade``) rather than make them, and to leave out everything but the tables.
    only: str = ""
    # The reports shown on this one's page after its own tables (``build_joined``), for their headings, figures and
    # notes. Their tables are at the end of ``sections`` too, so a view, a download or a link treats them as any other.
    joined: list[DataReport] = field(default_factory=list)
    # What the report's sentence is made from, as it was read rather than as the tables say it.
    facts: dict = field(default_factory=dict)
    answer: Answer | None = None  # shown in place of the description (``answers.add``)

    @property
    def summary(self) -> str:
        """The line under the title, as plain text."""
        return self.answer.text if self.answer else self.description

    @property
    def heading(self) -> str:
        """What this report is called on the page of the one it's part of."""
        return DECLARED[self.key].heading

    @property
    def logs_events(self) -> bool:
        """Whether a table here lists events by the time each happened, which isn't when they were collected."""
        return any(
            {"When (UTC)", "Time (UTC)", "Received (UTC)", "Detected (UTC)"} & set(s.columns) for s in self.sections
        )

    def may_use(self, key: str) -> bool:
        """Whether what the report ``key`` shows may be used here, for a report declared with ``draws_on``."""
        if key not in (*_draws_on(self.key), *_quietly(self.key)):
            raise ValueError(f"Report {self.key!r} uses {key!r}, which its draws_on doesn't name")
        return key in self.usable

    @property
    def sees_all(self) -> bool:
        """Whether nothing was left out for the person reading that the report would mention."""
        return self.usable >= set(_draws_on(self.key))


def _cell(value):
    if type(value) is str:  # most cells, and a large client's report has a million
        return value
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple, set)):
        return Many(value)
    return value


def _date(value: str | None) -> str:
    return value[:10] if value else ""


# -- Mailboxes ------------------------------------------------------------------


@report(
    "mailboxes",
    "Mail forwarding",
    "Every mailbox that sends mail on automatically, and the settings that allow it.",
    ("mailboxes", "inbox_rules"),
    group="email",
    order=10,
    keywords="exo exchange online email forwarding forwarded redirect external outside smtp",
)
def mailboxes(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    boxes = snap.objects("mailboxes", "mailbox")
    rules = snap.objects("inbox_rules", "inbox_rule")
    if boxes is None and rules is None:
        report.unavailable = (
            "Mailbox data hasn't been collected yet. Refresh Mailboxes and Inbox rules on the client page."
        )
        return
    status = snap.objects("mailboxes", "exchange_status")
    if status and not status[0].get("available"):
        report.unavailable = NoLicence("This tenant has no Exchange Online licence.")
        return
    domains = tenant_domains(snap) or set()

    policies = snap.objects("mailboxes", "outbound_spam_policy")
    remote = snap.objects("mailboxes", "remote_domain")
    allowed = forwarding_allowed(policies)
    # The default remote domain ("*") turning automatic forwarding off blocks it whatever the policies say.
    remote_blocks = any(d.get("DomainName") == "*" and d.get("AutoForwardEnabled") is False for d in remote or [])
    if remote_blocks and allowed:
        allowed = "No"
    delivered = {"Yes": "Yes", "Depends": "If its policy allows", "No": "No: blocked"}.get(allowed, "Unknown")
    fwd = Section(
        "Forwarding",
        ["Mailbox", "Forwards to", "Set by", "Outside the organisation", "Reaches outside", "Keeps a copy"],
        intro="Every place mail leaves a mailbox automatically: the mailbox's forwarding setting and inbox rules. "
        "A forward outside that the outbound spam policy blocks bounces, but someone set it up: check why.",
        empty="No mailbox forwards mail.",
        needs=("mailboxes", "inbox_rules"),
        about=("Mailbox", "Forwards to"),
    )

    def add(mailbox, target, set_by, on: bool, keeps) -> None:
        external = is_external(target, domains) if "@" in target else None
        reaches = delivered if external else ""
        if external is None:  # a recipient Exchange couldn't name: where it goes isn't known
            flag = "low"
        elif not external:
            flag = None
        elif not on:
            flag = "low"
        else:
            flag = "medium" if allowed == "No" else "high"
        fwd.add([mailbox, target, set_by, "Unknown" if external is None else external, reaches, keeps], flag)

    for m in boxes or []:
        target = mailbox_forwarding(m)
        if target:
            # People can set a forwarding address themselves in Outlook on the web; a recipient only an admin can.
            by = "Admin (forwarding recipient)" if m.get("ForwardingAddress") else "Mailbox forwarding address"
            add(m.get("PrimarySmtpAddress"), target, by, True, m.get("DeliverToMailboxAndForward"))
    for r in sorted(rules or [], key=lambda r: ((r.get("mailbox") or "").lower(), r.get("sequence") or 0)):
        risk = inbox_rule_risk(r, domains)
        on = r.get("isEnabled", True) is not False
        actions = r.get("actions") or {}
        keeps = not (actions.get("delete") or actions.get("permanentDelete"))
        for target in risk.forwards_to:
            by = f'Inbox rule "{r.get("displayName")}"' + ("" if on else " (turned off)")
            add(r.get("mailbox"), target, by, on, keeps)
    outside = [row for row, flag in zip(fwd.rows, fwd.flags, strict=True) if flag in ("high", "medium")]
    # Mailboxes, not forwards, as the list of mailboxes counts them: one can have a setting and a rule or two.
    boxes_out = len({str(row[0]).lower() for row in outside})
    inside = {str(row[0]).lower() for row in fwd.rows if row[3] == "No"}
    report.highlights = [
        Highlight(
            "Forwarding outside",
            boxes_out,
            (
                f"{plural(len(outside), 'forward')}, all blocked from reaching outside"
                if allowed == "No"
                else f"{plural(len(outside), 'forward')}, by mailbox setting or inbox rule"
            )
            if outside
            else "Mailboxes with one turned on, by mailbox setting or inbox rule",
            ("warn" if allowed == "No" else "bad") if outside else "ok",
            Rows("Forwarding", flagged=True, by="forward"),
            needs=("mailboxes", "inbox_rules"),
        ),
        Highlight(
            "Forwarding inside",
            len(inside),
            "Mailboxes that forward to colleagues",
            rows=Rows("Forwarding", {"Outside the organisation": "No"}, by="forward"),
            needs=("mailboxes", "inbox_rules"),
        ),
    ]

    sections = [fwd]
    if policies is not None or remote is not None:
        modes = {"On": "Allowed", "Off": "Blocked", "Automatic": "Blocked (Microsoft's default)"}
        controls = Section(
            "What stops forwarding",
            ["Setting", "Applies to", "Automatic forwarding outside"],
            about=(),
            intro="Organisation settings that allow or block automatic forwarding to outside "
            "addresses. The strictest one wins.",
            empty="No settings found.",
        )
        others = any(not is_default_policy(p) for p in policies or [])
        for p in sorted(policies or [], key=lambda p: (not is_default_policy(p), str(p.get("Name") or ""))):
            on = p.get("AutoForwardingMode") == "On"
            controls.add(
                [
                    f"Outbound spam policy: {p.get('Name')}",
                    ("Everyone no other policy covers" if others else "Everyone")
                    if is_default_policy(p)
                    else "Mailboxes it's assigned to",
                    modes.get(p.get("AutoForwardingMode"), p.get("AutoForwardingMode")),
                ],
                # Allowing it for named mailboxes only is what the auto_forward_policy check recommends.
                ("medium" if is_default_policy(p) else "low") if on else None,
            )
        for d in sorted(remote or [], key=lambda d: str(d.get("DomainName") or "")):
            target = "Any outside domain" if d.get("DomainName") == "*" else d.get("DomainName")
            controls.add(
                [f"Remote domain: {d.get('Name')}", target, "Allowed" if d.get("AutoForwardEnabled") else "Blocked"]
            )
        if policies:
            forwarding = Highlight(
                "Automatic forwarding",
                {"Yes": "Allowed", "Depends": "Some mailboxes", "No": "Blocked"}[allowed],
                {
                    "Yes": "The default outbound spam policy allows it",
                    "Depends": "Only for mailboxes a policy allowing it covers",
                    "No": "By the default remote domain" if remote_blocks else "By the outbound spam policy",
                }[allowed],
                {"Yes": "warn", "Depends": None, "No": "ok"}[allowed],
                Rows("What stops forwarding"),
            )
        else:  # every Exchange Online organisation has a default policy, so none means it wasn't read
            forwarding = Highlight(
                "Automatic forwarding",
                "Unknown",
                "Exchange returned no outbound spam policy",
                rows=Rows("What stops forwarding"),
            )
        report.highlights.append(forwarding)
        sections.append(controls)
    report.sections = sections


def _type(value: str | None) -> str:
    return {
        "UserMailbox": "User",
        "SharedMailbox": "Shared",
        "RoomMailbox": "Room",
        "EquipmentMailbox": "Equipment",
    }.get(value or "", value or "")


# What Microsoft can say a rule looks for (messageRulePredicates in Graph), in words: a list of words or people,
# or yes. A rule only ever says "All messages" when it has none of these, nor any we don't know.
RULE_PEOPLE = {"fromAddresses": "from", "sentToAddresses": "sent to"}
RULE_WORDS = {
    "subjectContains": "subject has",
    "bodyContains": "body has",
    "bodyOrSubjectContains": "subject or body has",
    "senderContains": "sender has",
    "recipientContains": "recipient has",
    "headerContains": "header has",
    "categories": "category is",
}
RULE_IS = {
    "sentToMe": "sent to this mailbox",
    "sentOnlyToMe": "sent only to this mailbox",
    "sentCcMe": "copied to this mailbox",
    "sentToOrCcMe": "sent or copied to this mailbox",
    "notSentToMe": "not sent to this mailbox",
    "hasAttachments": "has an attachment",
    "isApprovalRequest": "is an approval request",
    "isAutomaticForward": "was forwarded automatically",
    "isAutomaticReply": "is an automatic reply",
    "isEncrypted": "is encrypted",
    "isMeetingRequest": "is a meeting request",
    "isMeetingResponse": "is a reply to a meeting request",
    "isNonDeliveryReport": "is a failed delivery notice",
    "isPermissionControlled": "has restricted permissions",
    "isReadReceipt": "is a read receipt",
    "isSigned": "is digitally signed",
    "isVoicemail": "is a voicemail",
}
RULE_VALUES = {"importance": "{} importance", "sensitivity": "marked {}", "messageActionFlag": "flagged for {}"}
RULE_SENDS = {
    "forwardTo": "forward to",
    "redirectTo": "redirect to",
    "forwardAsAttachmentTo": "forward as attachment to",
}
RULE_DOES = {"markAsRead": "mark as read", "stopProcessingRules": "stop processing rules"}
RULE_ACTIONS = {"moveToFolder", "copyToFolder", "delete", "permanentDelete", "assignCategories", "markImportance"}
DESCRIBED = {*RULE_PEOPLE, *RULE_WORDS, *RULE_IS, *RULE_VALUES, "withinSizeRange", *RULE_SENDS, *RULE_DOES}
DESCRIBED |= RULE_ACTIONS
UNDESCRIBED = "ther conditions we can't describe"  # "Other" or "other", by where it falls


def _rule_people(recipients) -> str:
    """Who a rule names: their address, or the name when Exchange gives no address, as for somebody deleted."""
    given = [(r or {}).get("emailAddress") or {} for r in recipients]
    return ", ".join(a.get("address") or a.get("name") or "somebody we can't name" for a in given)


def _undescribed(found: dict) -> bool:
    return any(v not in (None, False, "", [], {}) for k, v in found.items() if k not in DESCRIBED and "@odata" not in k)


def _mail(c: dict) -> list[str]:
    """What a set of conditions, or of exceptions, looks for."""
    parts = [f"{label} {_rule_people(c[key])}" for key, label in RULE_PEOPLE.items() if c.get(key)]
    parts += [f"{label} {', '.join(map(str, c[key]))}" for key, label in RULE_WORDS.items() if c.get(key)]
    parts += [label for key, label in RULE_IS.items() if c.get(key)]
    for key, label in RULE_VALUES.items():
        if c.get(key):
            parts.append(
                label.format(re.sub(r"(?=[A-Z])", " ", str(c[key])).lower()).replace("for any", "for anything")
            )
    if size := c.get("withinSizeRange"):
        least, most = size.get("minimumSize"), size.get("maximumSize")
        parts.append(
            f"between {least:,} and {most:,} KB"
            if least and most
            else f"over {least:,} KB"
            if least
            else f"under {most:,} KB"
            if most
            else "of a certain size"
        )
    return [*parts, "o" + UNDESCRIBED] if _undescribed(c) else parts


def _describe_conditions(r: dict) -> str:
    """The mail an inbox rule acts on, and what it leaves alone."""
    parts = _mail(r.get("conditions") or {})
    if parts and parts[0] == "o" + UNDESCRIBED:
        parts[0] = "O" + UNDESCRIBED
    spared = _mail(r.get("exceptions") or {})
    return ("; ".join(parts) or "All messages") + (f", except if {' or '.join(spared)}" if spared else "")


def _describe_actions(r: dict) -> str:
    a = r.get("actions") or {}
    parts = [f"{label} {_rule_people(a[key])}" for key, label in RULE_SENDS.items() if a.get(key)]
    if a.get("moveToFolder"):
        parts.append(f"move to {r.get('moveToFolderName') or 'a folder'}")
    if a.get("copyToFolder"):
        parts.append("copy to a folder")
    if a.get("permanentDelete"):
        parts.append("delete for good")
    elif a.get("delete"):
        parts.append("delete")
    if a.get("assignCategories"):
        parts.append(f"give category {', '.join(map(str, a['assignCategories']))}")
    if a.get("markImportance"):
        parts.append(f"set importance to {a['markImportance']}")
    parts += [label for key, label in RULE_DOES.items() if a.get(key)]
    if _undescribed(a):
        parts.append(f"{'o' if parts else 'O'}ther actions we can't describe")
    return "; ".join(parts) or "Nothing"


# -- Apps ----------------------------------------------------------------------------


ONE_EXPIRING = "One expiring soon"  # and another that lasts
THIRD_PARTY = "Third-party apps with access"
REGISTERED = "App registrations and their credentials"
OTHER_APPS = "Other apps"
APP_ID = "App ID"  # each table's column for it, so a link can open one app's row
KEYS_ADDED = "Secrets and certificates added here"
SIGN_ON = "Single sign-on certificates"
MAY_USE = "Who can use each app"


@report(
    "apps",
    "Apps and consents",
    "Third-party apps with access to the tenant, who can use each app, and app credential expiry.",
    ("app_consents", "app_people"),
    group="devices",
    order=20,
    keywords="entra app registrations enterprise applications oauth consent secrets certificates expiry "
    "saml sso single sign-on assigned users owners ownerless permissions approved granted read",
)
def apps(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    risks = app_risks(snap)
    if risks is None:
        report.unavailable = "App data hasn't been collected yet. Refresh Apps and consents on the client page."
        return
    third = Section(
        THIRD_PARTY,
        [
            "App",
            "Publisher",
            "Application permissions",
            "Consented for everyone",
            "Consented by users",
            "Risk",
            KEYS_ADDED,
            APP_ID,
        ],
        intro="Apps from outside Microsoft that hold permissions in this tenant. Application permissions "
        "work without anyone signed in.",
        empty="No third-party app holds permissions.",
        drifts=(KEYS_ADDED,),  # not read before 2.18, so its first reading isn't a change
        optional=(KEYS_ADDED, APP_ID),
    )
    principals = {sp["_id"]: sp for sp in snap.objects("app_consents", "service_principal") or []}
    read = snap.read_at("app_consents", now)
    for a in risks:
        publisher = a["publisher"] + (
            " (verified)" if a["verified"] else (" (unverified)" if a["publisher"] else "Unverified")
        )
        users = f"{plural(a['users'], 'user')}: {', '.join(a['user_scopes'])}" if a["user_scopes"] else ""
        # The level first, then what earns it ("High: Mail.Read"), so every value in the column is a level.
        risk = f"{(a['severity'] or 'low').title()}: {', '.join(a['risky'])}" if a["risky"] else "Low"
        sp = principals[a["id"]]
        third.add(
            [
                a["name"],
                publisher,
                a["app_permissions"],
                a["tenant_scopes"],
                users,
                risk,
                keys_text(sp.get("credentials"), read),
                _app_page(sp),
            ],
            a["severity"],
        )

    regs = Section(
        REGISTERED,
        ["App", "Created", "Owners", "Credentials", "Next expiry", "Another lasts until", "Status", APP_ID],
        intro="Apps registered in this tenant. Expired secrets usually mean an integration has stopped "
        "working, or the app is no longer used. Where one is about to expire and another lasts, check that "
        "whatever uses the first has moved to the other: it stops working on that day if it hasn't.",
        empty="No app registrations.",
        optional=(APP_ID,),
    )
    owners = {o["_id"]: o for o in snap.objects("app_people", "app_owner") or []}
    soon = now.timestamp() + 30 * 86400
    registrations = snap.objects("app_consents", "application") or []
    statuses = []
    for a in sorted(registrations, key=lambda a: (a.get("displayName") or "").lower()):
        creds = a.get("credentials") or []
        ends = sorted(c["endDateTime"] for c in creds if devices.parse_ts(c.get("endDateTime")))
        future = [e for e in ends if _ts(e) >= now.timestamp()]
        if not creds:
            status, flag = "No credentials", None
        elif not future:
            status, flag = "All expired", "low"
        elif _ts(future[-1]) < soon:
            status, flag = "Expiring soon", "medium"
        elif _ts(future[0]) < soon:
            status, flag = ONE_EXPIRING, "low"
        else:
            status, flag = "OK", None
        kinds = ", ".join(
            plural(sum(c["type"] == k for c in creds), k)
            for k in ("secret", "certificate")
            if any(c["type"] == k for c in creds)
        )
        regs.add(
            [
                a.get("displayName"),
                _date(a.get("createdDateTime")),
                _owner_names(owners.get(a["_id"]) or {}),
                kinds or "None",
                _date(future[0]) if future else (_date(ends[-1]) + " (expired)" if ends else ""),
                _date(future[-1]) if status == ONE_EXPIRING else "",
                status,
                _app_page(a),
            ],
            flag,
        )
        statuses.append(status)
    sign_on = _sign_on(snap, now)
    report.sections = [third, regs, _may_use(snap), sign_on, _other_apps(snap, {a["id"] for a in risks}, read)]
    covered = statuses.count(ONE_EXPIRING)
    expiring, expired = statuses.count("Expiring soon") + covered, statuses.count("All expired")
    report.tiles = [
        Tile(
            "Third-party apps",
            len(risks),
            f"{sum(bool(a['app_permissions']) for a in risks)} with application permissions",
            rows=Rows(third.title),
        ),
        Tile(
            "Apps to review",
            third.flagged,
            "Powerful permissions, or an unverified publisher",
            ("bad" if "high" in third.flags else "warn") if third.flagged else "ok",
            Rows(third.title, flagged=True),
        ),
        Tile(
            "Credentials expiring",
            expiring,
            f"Apps, within 30 days; {covered} {verb(covered, 'has', 'have')} another that lasts"
            if covered
            else "Apps, within 30 days: renew them or the app stops working",
            "warn" if expiring else "ok",
            Rows(regs.title, {"Status": ["Expiring soon", ONE_EXPIRING]}),
        ),
        Tile(
            "Every credential expired",
            expired,
            "Integrations that have stopped, or apps nobody uses",
            "warn" if expired else None,
            Rows(regs.title, {"Status": "All expired"}),
        ),
    ]
    unread = sum(a["_id"] not in owners for a in registrations)
    if unread:
        regs.unread = ("Owners",)
    if owners or not registrations:
        nobody = sum(not o.get("ownerCount") for o in owners.values())
        report.tiles.append(
            Tile(
                "Registered apps with no owner",
                nobody,
                f"{plural(unread, 'app')} not checked"
                if unread
                else "Give each one somebody who knows what it's for"
                if nobody
                else "",
                rows=Rows(regs.title, {"Owners": "None"}),
            )
        )
    if not sign_on.unread:
        near = sum(row[3] in ("Expiring soon", ONE_EXPIRING) for row in sign_on.rows)
        report.tiles.append(
            Tile(
                "Sign-on certificates expiring",
                near,
                "Within 30 days: people may not be able to sign in to these apps after that"
                if near
                else "Within 30 days",
                "warn" if near else "ok",
                Rows(SIGN_ON, {"Status": ["Expiring soon", ONE_EXPIRING]}),
            )
        )


def _may_use(snap: TenantSnapshot) -> Section:
    """Who can sign in to each app: everybody, or only whoever it was given to."""
    section = Section(
        MAY_USE,
        ["App", "Who can sign in", "People", "Groups", "Given to", APP_ID],
        intro="Apps from outside Microsoft and the organisation's own. Unless somebody asked for it to be limited, "
        "everyone here can sign in to an app, guests included. A group counts once, however many people are in it.",
        empty="No apps from outside Microsoft.",
        optional=(APP_ID,),
    )
    given = {g["_id"]: g for g in snap.objects("app_people", "app_user") or []}
    apps = [
        sp
        for sp in snap.objects("app_consents", "service_principal") or []
        if sp.get("microsoft") is not True
        and sp.get("type") == "Application"
        and (sp.get("appId") or "").lower() not in snap.own_app_ids
    ]
    unread = False
    for sp in sorted(apps, key=lambda sp: (sp.get("displayName") or "").lower()):
        people: list = ["", "", ""]
        limited, who = sp.get("assignmentRequired"), given.get(sp["_id"])
        if sp.get("accountEnabled") is False:
            may = "Nobody: switched off"
        elif limited is False:
            may = "Everyone here"
        elif limited is True:
            may = "Only who it's given to"
            if who is None:
                people = [NOT_CHECKED] * 3
                unread = True
            else:
                count = (who.get("users") or 0) + (who.get("groups") or 0)
                names = [str(g.get("name")) for g in who.get("given") or []][:50]
                more = [f"{count - len(names)} more"] if count > len(names) else []
                people = [who.get("users") or 0, who.get("groups") or 0, ", ".join(names + more) or "Nobody"]
        else:
            may = NOT_CHECKED
            unread = True
        section.add([sp.get("displayName") or sp["_id"], may, *people, _app_page(sp)], key=sp["_id"])
    if unread:
        section.unread = ("Who can sign in", "People", "Groups", "Given to")
    return section


def _sign_on(snap: TenantSnapshot, now: datetime) -> Section:
    """The certificate behind each app's single sign-on, which nobody hears about until people can't sign in."""
    section = Section(
        SIGN_ON,
        ["App", "Certificate runs out", "Another lasts until", "Status", APP_ID],
        intro="Apps people sign in to with their Microsoft 365 account through SAML, which relies on a certificate "
        "that has to be replaced. Some apps refuse sign-ins once it runs out. Where another lasts longer, check in "
        "Entra that it has been made active and that the app has it: Office Sentry can't see which one is in use.",
        empty="No app signs people in with a certificate.",
        optional=(APP_ID,),
    )
    found = sign_on_certificates(snap)
    if found is None:
        section.unread = tuple(section.columns)
        section.empty = "Not read yet. This shows after the next collection of Apps and consents."
        return section
    soon = now + timedelta(days=30)
    for sp, certificates in sorted(found, key=lambda f: (f[0].get("displayName") or "").lower()):
        ends = [devices.parse_ts(c["endDateTime"]) for c in certificates]
        left = [e for e in ends if e >= now]
        if sp.get("accountEnabled") is False:
            status, flag = "Switched off", None  # nobody can sign in to it anyway
        elif not left:
            status, flag = "Expired", "medium"
        elif left[-1] < soon:
            status, flag = "Expiring soon", "medium"
        elif left[0] < soon:
            status, flag = ONE_EXPIRING, "low"
        else:
            status, flag = "OK", None
        section.add(
            [
                sp.get("displayName") or sp["_id"],
                _date((left or ends[-1:])[0].isoformat()),
                _date(left[-1].isoformat()) if status == ONE_EXPIRING else "",
                status,
                _app_page(sp),
            ],
            flag,
        )
    return section


def _app_page(app: dict) -> str:
    """An app's ID, opening every client that has it (reports/one_app.py) for whoever compares clients."""
    app_id = app.get("appId")
    if not isinstance(app_id, str) or not app_id:
        return ""
    return PageLink(app_id, f"/across/one-app?{urlencode({'app': app_id.lower()})}")


def _other_apps(snap: TenantSnapshot, listed: set[str], read: datetime) -> Section:
    """The apps not in the first table, so each one in the tenant has a row to open. Of Microsoft's own, which every
    tenant has hundreds of, only those someone added a secret or certificate to."""
    section = Section(
        OTHER_APPS,
        ["App", "Made by", "Switched on", "Permissions", KEYS_ADDED, APP_ID],
        intro="Apps from outside Microsoft that hold no permissions here or whose permissions couldn't be read, and "
        "Microsoft's own apps that have had a secret or certificate added here.",
        empty="No other apps.",
        compare=False,
        folded=True,
        optional=(APP_ID,),
    )
    for sp in sorted(
        snap.objects("app_consents", "service_principal") or [], key=lambda sp: (sp.get("displayName") or "").lower()
    ):
        microsoft = sp.get("microsoft") is True
        if sp["_id"] in listed or (sp.get("appId") or "").lower() in snap.own_app_ids:
            continue
        if microsoft and not sp.get("credentials"):
            continue
        if microsoft:
            maker = "Microsoft"
        elif sp.get("ownTenant") is True:
            maker = "This organisation"
        else:
            maker = sp.get("verifiedPublisher") or sp.get("publisherName") or "Unknown publisher"
        unread = microsoft or sp.get("permissionsUnread") or sp.get("type") != "Application"
        section.add(
            [
                sp.get("displayName") or sp["_id"],
                maker,
                sp.get("accountEnabled") is not False,
                "Not read" if unread else "None",
                keys_text(sp.get("credentials"), read),
                _app_page(sp),
            ]
        )
    return section


def _ts(iso: str) -> float:
    return devices.parse_ts(iso).timestamp()


# -- Admin activity ----------------------------------------------------------------------


def _when(iso: str | None) -> str:
    return f"{iso[:10]} {iso[11:16]}" if iso and len(iso) >= 16 else (iso or "")


CONFIRMED = "Confirmed"  # a column only the clients with a change somebody confirmed have


@report(
    "admin-activity",
    "Admin activity",
    "Admin roles, Conditional Access, app credentials, consents, domains and account changes "
    "from the directory audit log, and who made them.",
    ("admin_activity",),
    group="tenant",
    order=70,
    keywords="audit log directory changes who changed",
    compared=False,
)
def admin_activity(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    events = snap.objects("admin_activity", "admin_event")
    window = (snap.objects("admin_activity", "audit_window") or [None])[0]
    if events is None:
        report.unavailable = "Admin activity hasn't been collected yet. Refresh Admin activity on the client page."
        return
    if window and not window.get("available", True):
        report.unavailable = f"The tenant's directory audit log couldn't be read: {window.get('reason') or ''}"
        return
    covered = adminactivity.window_text(window)
    end = devices.parse_ts(snap.as_of) or now
    year = snap.conn, snap.tenant["id"], end - timedelta(days=adminactivity.HISTORY_DAYS), end
    # Of every client's year of changes, the page over all of them opens on the few to review: only those are read.
    to_review = report.only == "changes-to-review"
    history = adminactivity.from_history(*year, adminactivity.REVIEWED if to_review else None)
    counted = None  # how many changes there are and who made them, when they weren't all read
    if history is not None:
        # The activity history goes back further than the snapshot's 30 days once it has been kept a while.
        if to_review:
            older = adminactivity.with_snapshot(([], history[1]), events)
            made, people = adminactivity.count_history(*year)
            routine = sum(e.get("kind") not in adminactivity.REVIEWED for e in older)
            counted = made + routine, people | {e.get("actor") or "Unknown" for e in older}
        events, cov = adminactivity.with_snapshot(history, events), history[1]
        start = datetime.fromtimestamp(cov.detailed_from, UTC)
        span = (end - start).days
        if span > adminactivity.covered_days(window) + 1:
            covered = (
                "the last 12 months"
                if span >= adminactivity.HISTORY_DAYS
                else f"the {span} days since {start.day} {start:%b %Y}, when Office Sentry started keeping this "
                "tenant's audit log"
            )
    adminactivity.mark_own(events, snap.own_app_ids)
    actions = adminactivity.actions(events)

    review = Section(
        "Changes to review",
        ["When (UTC)", "Change", "By", "Target", "Detail", "Why it matters"],
        compare=False,
        intro="Domain sign-in (federation) changes, new app secrets and certificates, powerful permissions approved "
        "for an app, apps given access as an administrator, admin roles granted, and "
        f"Conditional Access policies deleted or switched off, in {covered}. Each is worth confirming with the "
        "client. Failed attempts are left out.",
        empty="No change in the window needs a second look.",
    )
    expected = Section(
        "Expected changes",
        [
            "When (UTC)",
            "Change",
            "By",
            "Target",
            "Detail",
            "Severity",
            "Confirmed by",
            "Confirmed on",
            "Why it was expected",
        ],
        compare=False,
        intro="Changes worth a second look that somebody has confirmed, newest first. They're no longer counted under "
        "Changes to review, and stay among all admin changes.",
    )
    every = Section(
        "All admin changes",
        ["When (UTC)", "Area", "Change", "By", "Target", "Detail", "Result", "IP address"],
        compare=False,
        intro=f"Every admin role, Conditional Access, policy, app, domain and account change "
        f"in {covered}, newest first.",
        empty="No admin changes in the window.",
        optional=("Area", "IP address"),
        ask="By",
    )
    words = expected_changes.words(snap.conn, snap.tenant["id"], snap.as_of)
    ours = our_name.ours(snap.conn)
    confirmed = {id(a): word for a in actions if a.review and (word := words.on(a))}
    if confirmed:
        every.columns.append(CONFIRMED)
    else:
        every.absent = (CONFIRMED,)
    actors: dict[str, dict] = {}
    for a in actions:
        flag, detail = a.review, Many(a.parts, a.detail) if len(a.parts) > 1 else a.detail
        word, key = confirmed.get(id(a)), expected_changes.key_of(a)
        on = day(word.at) if word else ""
        if word:
            said = [flag[0].capitalize(), ours, on, word.note]
            expected.add([_when(a.time), a.activity, a.actor, a.targets, detail, *said], key=key)
            flag = None
        elif flag:
            review.add([_when(a.time), a.activity, a.actor, a.targets, detail, flag[1]], flag[0], key)
        if counted:
            continue
        failed = "Failed" + (f": {a.lead['reason']}" if a.lead.get("reason") else "")
        result = "Succeeded" if a.lead.get("result") == "success" else failed
        every.add(
            [_when(a.time), a.lead.get("area"), a.activity, a.actor, a.targets, detail, result, a.ip]
            + ([f"{ours}, {on}" if word else ""] if confirmed else []),
            flag[0] if flag else None,
        )
        by = actors.setdefault(a.actor or "Unknown", {"type": a.lead.get("actor_type"), "count": 0, "last": ""})
        by["count"] += 1
        by["last"] = max(by["last"], a.latest)
    review.worst_first()

    who = Section(
        "Who made changes",
        ["Who", "Type", "Changes", "Last change (UTC)"],
        compare=False,
        intro="Everyone (and every app) that made one of the changes above, most active first.",
        empty="Nobody made admin changes in the window.",
    )
    for name, a in sorted(actors.items(), key=lambda kv: (-kv[1]["count"], kv[0].lower())):
        who.add([name, {"user": "User", "app": "App"}.get(a["type"], ""), a["count"], _when(a["last"])])
    report.sections = [review, *([expected] if confirmed else []), every, who]
    if counted:
        reviewed = sum(a.lead.get("kind") in adminactivity.REVIEWED for a in actions)
        every.unmade, who.unmade = counted[0] + reviewed, len(counted[1])
        return

    # Headline figures cover the last 30 days, whatever the tables cover, so clients compare side by side.
    recent = [a for a in actions if _in_last_30_days(a.time, now)]
    worth = [a.review[0] for a in recent if a.review and id(a) not in confirmed]
    settled = sum(id(a) in confirmed for a in recent)
    kept = adminactivity.covered_days(window)
    month = f"Last {kept} days, all the audit log keeps" if kept < 30 and history is None else "Last 30 days"
    report.tiles = [
        Tile(
            "Changes to review in 30 days",
            len(worth),
            month + (f". {settled} more {verb(settled, 'was', 'were')} expected" if settled else ""),
            ("bad" if {"critical", "high"} & set(worth) else "warn") if worth else "ok",
            Rows(review.title, age=("When (UTC)", "lt30")),
        ),
        Tile("Admin changes", len(recent), month, rows=Rows(every.title, age=("When (UTC)", "lt30"))),
        Tile(
            "People and apps making changes",
            len({a.actor or "Unknown" for a in recent}),
            month,
            rows=Rows(who.title, age=("Last change (UTC)", "lt30")),
        ),
    ]


def _in_last_30_days(iso: str | None, now: datetime) -> bool:
    """The same days as the tables' "In the last 30 days" filter, so a figure counts the rows it links to."""
    when = devices.parse_ts(iso)
    return when is not None and 0 <= (now.date() - when.date()).days <= 30


# -- Conditional Access coverage -------------------------------------------------------


ASKED_NOT_SET_UP = "Asked, but MFA not set up"


def _asked_not_set_up(snap: TenantSnapshot, asked: set[str]) -> int | None:
    """Of the accounts a policy asks for MFA, the members who haven't set it up: those MFA coverage counts too. None
    when nobody has read who has."""
    registered = snap.objects("mfa_registration", "mfa_registration")
    users = snap.objects("users", "user")
    if registered is None or users is None:
        return None
    has = {r["_id"]: mfa_set_up(r) for r in registered}
    return sum(mfa_people.counted(u) and u["_id"] in asked and has.get(u["_id"]) is False for u in users)


@report(
    "conditional-access",
    "Conditional Access coverage",
    "Every policy in plain words, and which accounts each one actually covers.",
    ("conditional_access", "admin_roles", "users", "devices"),
    group="identity",
    order=40,
    keywords="ca policies policy require mfa block",
)
def conditional_access(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    if not coverage.role_ids_readable(snap):
        report.unavailable = "Account or role data is unreadable."
        return
    defaults = snap.objects("conditional_access", "security_defaults")
    d = coverage.directory(snap)
    cov = coverage.user_coverage(snap)
    if defaults is None or d is None or cov is None:
        report.unavailable = "Conditional Access data hasn't been collected yet."
        return
    policies = snap.objects("conditional_access", "ca_policy") or []
    if defaults and defaults[0].get("isEnabled"):
        report.sections.append(
            Section(
                "Security Defaults",
                ["Setting", "Value"],
                rows=[["Security Defaults", "On: MFA registration and sign-in prompts apply to everyone"]],
                flags=[None],
            )
        )
    order = {"enabled": 0, "enabledForReportingButNotEnforced": 1, "disabled": 2}
    pol = Section(
        "Policies",
        ["Policy", "State", "Applies to", "Except", "Apps", "Conditions", "Requires"],
        intro="Every policy in plain words, enforced ones first.",
        empty="No Conditional Access policies."
        + (" The tenant has no Entra ID P1." if snap.capabilities.get("entra_p1") is False else ""),
    )
    states = {"On": 0, "Report-only": 0, "Off": 0}
    idle = 0  # switched on, but asking for something the licences don't include
    for p in sorted(policies, key=lambda p: (order.get(p.get("state"), 3), (p.get("displayName") or "").lower())):
        row = coverage.describe(p, d, snap.capabilities)
        state = f"{row.state}, but never applies (needs Entra ID P2)" if row.warning else row.state
        if state in states:
            states[state] += 1
        idle += bool(row.warning and row.state == "On")
        pol.add(
            [
                row.name,
                state,
                Many(row.include, row.include_summary),
                Many(row.exclude, row.exclude_summary),
                row.apps,
                row.conditions,
                row.grant,
            ],
            "medium" if row.warning else None,
            key=p["_id"],
        )
    report.sections.append(pol)

    covered = sum(c.mfa for c in cov)
    sd = bool(defaults and defaults[0].get("isEnabled"))
    accounts = Section(
        "Coverage by account",
        ["Account", "Type", "Admin roles", "MFA required by", "Legacy sign-in blocked", "Excluded from"],
        intro=(
            f"{covered} of {plural(len(cov), 'enabled account')} {verb(covered, 'is', 'are')} "
            "covered by an enforced policy that "
            "requires MFA for all apps." + (" Security Defaults also apply." if sd else "")
        ),
        empty="No enabled accounts.",
    )
    for c in cov:
        if c.mfa or sd:
            flag = None
        else:
            flag = "high" if c.roles else ("low" if c.user_type == "Guest" else "medium")
        accounts.add(
            [
                c.label,
                c.kind,
                c.roles,
                c.mfa_policies or ("Security Defaults" if sd else "Nothing"),
                c.legacy_blocked or sd,
                c.excluded_from,
            ],
            flag,
            key=c.id,
            person=c.id,
        )
    report.sections.append(accounts)
    _, required, reason = coverage.device_requirements(snap, cov)
    some = coverage.device_on_some_platforms(snap.objects("conditional_access", "ca_policy") or [])
    device_table = Section(
        "Device requirements",
        ["Account", "Type", "Required by"],
        intro="An enforced policy must require a compliant or hybrid-joined device across all apps for browser "
        "and desktop or mobile sign-ins. Report-only policies and optional device grants do not count. Guests and "
        "break-glass accounts are listed, but not flagged.",
        empty=f"Unavailable. {reason}"
        if reason
        else f"No enforced policy requires a compliant or hybrid-joined device on every platform: {some}."
        if some
        else "No enforced policy requires a compliant or hybrid-joined device, so no account has to use one.",
    )
    if any(required.values()):  # with no policy, a row for every account would only repeat that
        staff = {c.id for c in coverage.needs_device(snap, cov)}
        for account in cov:
            names = required[account.id]
            device_table.add(
                [account.label, account.kind, names or "Not required"],
                None if names or account.id not in staff else "medium",
            )
    report.sections.append(device_table)

    admins = accounts.flags.count("high")
    legacy = sum(not (c.legacy_blocked or sd) for c in cov)
    asked = _asked_not_set_up(snap, {c.id for c in cov if c.mfa or sd})
    report.tiles = [
        Tile(
            "Policies on",
            states["On"],
            f"{states['Report-only']} report-only, {states['Off']} off"
            + (f". {idle} more can't apply without Entra ID P2" if idle else ""),
            rows=Rows(pol.title, {"State": "On"}),
        ),
        Tile(
            "No policy requires MFA",
            accounts.flagged,
            "Enabled accounts no enforced policy asks for MFA in every app"
            + (f", including {plural(admins, 'admin')}" if admins else ""),
            ("bad" if admins else "warn") if accounts.flagged else "ok",
            Rows(accounts.title, flagged=True),
        ),
        Tile(
            ASKED_NOT_SET_UP,
            asked if asked is not None else "Not checked",
            "Members a policy asks for MFA. Until they set it up, their password alone may get in",
            None if asked is None else "warn" if asked else "ok",
        ),
        Tile(
            "Legacy sign-in allowed",
            legacy,
            "Enabled accounts no enforced policy blocks legacy sign-in for",
            "warn" if legacy else "ok",
            Rows(accounts.title, {"Legacy sign-in blocked": "No"}),
        ),
        Tile(
            "Security Defaults",
            "On" if sd else "Off",
            "MFA for everyone, without Conditional Access"
            if sd
            else ("Conditional Access applies instead" if states["On"] else "And no Conditional Access policy is on"),
            None if sd or states["On"] else "bad",
            Rows("Security Defaults") if sd else None,
        ),
    ]


# -- Guests and sharing -----------------------------------------------------------


INVITES = {
    "none": "Nobody",
    "adminsAndGuestInviters": "Admins and Guest Inviters",
    "adminsGuestInvitersAndAllMembers": "Admins and members",
    "everyone": "Everyone, including guests",
}
# The same, short enough for a headline figure.
INVITES_SHORT = {
    "none": "Nobody",
    "adminsAndGuestInviters": "Admins",
    "adminsGuestInvitersAndAllMembers": "Members",
    "everyone": "Everyone",
}
SHARING_SHORT = {
    "disabled": "Organisation only",
    "existingExternalUserSharingOnly": "Existing guests",
    "externalUserSharingOnly": "Guests",
    "externalUserAndGuestSharing": "Anyone",
}


def guest_home(u: dict) -> str:
    """The organisation a guest comes from: their address's domain, or else the one in an ``#EXT#`` sign-in name
    (``jo_partner.example#EXT#@...``)."""
    mail = u.get("mail") if isinstance(u.get("mail"), str) else ""
    if "@" in mail:
        return mail.rsplit("@", 1)[1].lower()
    upn = u.get("userPrincipalName") if isinstance(u.get("userPrincipalName"), str) else ""
    local = upn.split("#EXT#", 1)[0] if "#EXT#" in upn else ""
    return local.rsplit("_", 1)[1].lower() if "_" in local else ""


@report(
    "guests",
    "Guests and sharing",
    "Who can invite and share externally, and every guest account.",
    ("tenant_policies", "users"),
    group="identity",
    order=80,
    keywords="external users b2b invitations",
)
def guests(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    users = snap.objects("users", "user")
    policy = (snap.objects("tenant_policies", "authorization_policy") or [None])[0]
    sharepoint = (snap.objects("tenant_policies", "sharepoint_settings") or [None])[0]
    if users is None and policy is None:
        report.unavailable = "User and sharing data hasn't been collected yet."
        return
    settings = Section("External access settings", ["Setting", "Value"], needs=("tenant_policies",), about=())
    if policy:
        settings.add(
            ["Who can invite guests", INVITES.get(policy.get("allowInvitesFrom"), policy.get("allowInvitesFrom"))],
            "low" if policy.get("allowInvitesFrom") == "everyone" else None,
        )
        consent = user_consent_level(policy)
        custom = consent == "limited" and custom_consent_policies(policy)
        settings.add(
            [
                "User consent to apps",
                "Custom policy: " + ", ".join(custom)
                if custom
                else {"any": "Any app", "limited": "Verified publishers, low-risk permissions", "off": "Off"}[consent],
            ],
            "medium" if consent == "any" else "low" if custom else None,
        )
        settings.add(["Users can register apps", policy.get("allowedToCreateApps")])
    if sharepoint:
        level = sharepoint.get("sharingCapability")
        settings.add(
            ["SharePoint and OneDrive sharing", SHARING_LEVELS.get(level, level)],
            "medium" if level == "externalUserAndGuestSharing" else None,
        )
        mode = sharepoint.get("sharingDomainRestrictionMode")
        if mode == "allowList":
            settings.add(["Sharing limited to domains", sharepoint.get("sharingAllowedDomainList") or []])
        elif mode == "blockList":
            settings.add(["Sharing blocked for domains", sharepoint.get("sharingBlockedDomainList") or []])
        reshare = sharepoint.get("isResharingByExternalUsersEnabled")
        settings.add(["Guests can reshare", "Not reported" if reshare is None else reshare])
    sections = [settings]
    report.tiles = []
    if users is not None:
        activity = any(u.get("signInActivityAvailable") for u in users)
        guest = Section(
            "Guest accounts",
            ["Guest", "Name", "From", "Set up as", "Invited", "Invitation", "Last sign-in", "Sign-in allowed"],
            intro="Everyone who signs in with another organisation's account, oldest activity first. From is the "
            "organisation they come from (their address's domain), so you can see which partners have accounts here. "
            "Most are guests. Companies with several tenants often set each other's people up as members instead."
            + ("" if activity else " Sign-in dates need Entra ID P1."),
            empty="No guest accounts.",
            filter_columns=("From",),
        )
        rows = [u for u in users if outsiders.from_outside(u)]
        rows.sort(key=lambda u: (last_sign_in(u) or datetime.min.replace(tzinfo=UTC), u.get("createdDateTime") or ""))
        cutoff = snap.read_at("users", now).timestamp() - 90 * 86400
        for u in rows:
            last = last_sign_in(u)
            pending = u.get("externalUserState") == "PendingAcceptance"
            stale = activity and u.get("accountEnabled") and (last is None or last.timestamp() < cutoff)
            guest.add(
                [
                    u.get("mail") or u.get("userPrincipalName"),
                    u.get("displayName") or "",
                    guest_home(u),
                    outsiders.GUEST if outsiders.is_guest(u) else outsiders.MEMBER,
                    _date(u.get("createdDateTime")),
                    "Not accepted" if pending else "Accepted",
                    last.date().isoformat() if last else (never_signed_in(u) if activity else "Unknown"),
                    u.get("accountEnabled"),
                ],
                "low" if stale or pending else None,
                key=u["_id"],
                person=u["_id"],
            )
        sections.append(guest)
        members = sum(outsiders.is_outside_member(u) for u in rows)
        report.tiles += [
            Tile(
                "Guests",
                len(rows),
                outsiders.as_members(members),
                rows=Rows(guest.title),
                # Members from outside are only counted since 2.13: a longer line would show them all arriving that day.
                trend=metric_trend(snap, "users.from_outside" if members else "users.guests", now),
            ),
            Tile(
                "Guests to review",
                guest.flags.count("low"),
                "No sign-in for 90 days, or invitation not accepted"
                if activity
                else "Invitation not accepted (sign-in dates need Entra ID P1)",
                "warn" if "low" in guest.flags else "ok",
                Rows(guest.title, {"Flag": "low"}),
            ),
        ]
    if policy:
        invites = policy.get("allowInvitesFrom")
        report.tiles.append(
            Tile(
                "Who can invite guests",
                INVITES_SHORT.get(invites, invites or "Not reported"),
                INVITES.get(invites, ""),
                "warn" if invites == "everyone" else None,
                Rows(settings.title, {"Setting": "Who can invite guests"}),
            )
        )
    if sharepoint:
        level = sharepoint.get("sharingCapability")
        report.tiles.append(
            Tile(
                "File sharing",
                SHARING_SHORT.get(level, level or "Not reported"),
                f"Most open for any site: {SHARING_LEVELS[level].lower()}"
                if level in SHARING_LEVELS
                else "The most any SharePoint or OneDrive site may allow",
                "warn" if level == "externalUserAndGuestSharing" else None,
                Rows(settings.title, {"Setting": "SharePoint and OneDrive sharing"}),
            )
        )
    report.sections = sections


# -- Tenant settings --------------------------------------------------------------------

GUEST_ACCESS = {
    "member": "Same as members",
    "limited": "Limited (the default)",
    "restricted": "Only their own objects (most restrictive)",
}


@report(
    "tenant-settings",
    "Tenant settings",
    "What users and guests can do by default, and whether users can ask an admin to approve apps.",
    ("tenant_policies",),
    group="tenant",
    order=60,
    keywords="entra settings defaults user consent authorization policy",
)
def tenant_settings(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    policy = (snap.objects("tenant_policies", "authorization_policy") or [None])[0]
    if policy is None:
        report.unavailable = (
            "Tenant settings haven't been collected yet. Refresh Sharing and consent settings on the client page."
        )
        return

    settings = Section(
        "Settings",
        ["Setting", "Value", "Recommended"],
        about=(),
        intro="What users and guests can do without an admin. Most of these are allowed by default.",
    )

    def add(label: str, key: str, recommended: bool, severity: str = "low") -> None:
        # Every setting that isn't as recommended is flagged, so the headline counts what the table shows.
        v = policy.get(key)
        flag = severity if v is not None and v != recommended else None
        settings.add([label, "Not reported" if v is None else v, recommended], flag)

    add("Users can create tenants", "allowedToCreateTenants", False)
    add("Users can register apps", "allowedToCreateApps", False)
    if policy.get("allowUserConsentForRiskyApps") is None and "allowUserConsentForRiskyApps" in policy:
        settings.add(["Users can approve apps Microsoft thinks are risky", "No (Microsoft's default)", False])
    else:
        add("Users can approve apps Microsoft thinks are risky", "allowUserConsentForRiskyApps", False, "medium")
    guest_role = policy.get("guestUserRoleId")
    level = GUEST_ROLES.get(guest_role)
    settings.add(
        [
            "Guest access to the directory",
            GUEST_ACCESS[level] if level else (f"Unrecognised ({guest_role})" if guest_role else "Not reported"),
            "Limited or most restrictive",
        ],
        "medium" if level == "member" else None,
    )
    add("People can join by verifying an email address", "allowEmailVerifiedUsersToJoinOrganization", False)
    add("Users can sign up for trials and free subscriptions", "allowedToSignUpEmailBasedSubscriptions", False)
    add("Users can create security groups", "allowedToCreateSecurityGroups", False)
    add("Users can look up other users in the directory", "allowedToReadOtherUsers", True)
    add("Admins can reset their own password (self-service)", "allowedToUseSSPR", True)
    add("Legacy MSOnline PowerShell blocked", "blockMsolPowerShell", True)

    consent = Section(
        "Admin consent requests",
        ["Setting", "Value", "Recommended"],
        about=(),
        intro="Whether users who can't consent to an app themselves can ask an admin to approve it.",
        empty=admin_consent_missing(policy) + ".",
    )
    workflow = (snap.objects("tenant_policies", "admin_consent_policy") or [None])[0]
    if workflow:
        on = bool(workflow.get("isEnabled"))
        stuck = not on and user_consent_level(policy) == "off"  # same as the admin_consent_workflow check
        consent.add(["Admin consent requests", "On" if on else "Off", "On"], "low" if stuck else None)
        if on:
            reviewers = len(workflow.get("reviewers") or [])
            consent.add(["Reviewers", reviewers, "At least one"], None if reviewers else "low")
            consent.add(["Reviewers are emailed about new requests", workflow.get("notifyReviewers"), True])
            consent.add(["Reviewers get reminders", workflow.get("remindersEnabled"), True])
            days = workflow.get("requestDurationInDays")
            consent.add(["Requests expire after", f"{days} days" if days else "Not set", "30 days (the default)"])
    report.sections = [settings, consent]
    changes = sum(f is not None for f in settings.flags)
    report.tiles = [
        Tile(
            "Not as recommended",
            changes,
            f"Of {plural(len(settings.rows), 'setting')}",
            ("bad" if "medium" in settings.flags else "warn") if changes else "ok",
            Rows(settings.title, {"Flag": ["medium", "low"]}),
        ),
        Tile(
            "Guest directory access",
            {"member": "Same as members", "limited": "Limited", "restricted": "Most restrictive"}.get(
                level, "Unrecognised" if guest_role else "Not reported"
            ),
            "What guests can see of users and groups",
            "bad" if level == "member" else None,
            Rows(settings.title, {"Setting": "Guest access to the directory"}),
        ),
        Tile(
            "Admin consent requests",
            ("On" if workflow.get("isEnabled") else "Off") if workflow else "Not reported",
            "Users can ask an admin to approve an app",
            "warn" if consent.flags and consent.flags[0] else None,
            Rows(consent.title),
        ),
    ]


# -- Email domains --------------------------------------------------------------------


@report(
    "domains",
    "Email domains",
    "SPF, DMARC, DKIM, MTA-STS and TLS-RPT for each of the tenant's domains, from public DNS.",
    ("domain_health",),
    group="email",
    order=70,
    keywords="spf dkim dmarc dns mta-sts email authentication spoofing",
)
def domains(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    rows = snap.objects("domain_health", "domain")
    if not rows:
        report.unavailable = "Domain checks haven't run yet, or the tenant has no custom domains."
        return
    overview = Section(
        "Domains",
        ["Domain", "Receives mail via", "SPF", "DMARC", "DKIM", "MTA-STS", "TLS-RPT", "What to fix"],
        intro="SPF, DMARC and DKIM stop other people sending email as the client's domains. "
        "MTA-STS and TLS-RPT make other servers deliver mail to them encrypted, and report "
        "when they can't.",
    )
    records = Section(
        "Published records",
        ["Domain", "SPF record", "DNS lookups", "DMARC record", "MTA-STS policy", "TLS-RPT record", "MX"],
    )
    healths = [dnscheck.DomainHealth.from_dict(row) for row in rows]
    for h in sorted(healths, key=lambda h: (not h.sends_mail, h.domain)):
        found = dnscheck.issues(h, transport=True)
        words = dnscheck.summary(h)
        delivery = dnscheck.transport_summary(h)
        via = (
            "Microsoft 365"
            if h.microsoft_365
            else (h.mx[0] if h.sends_mail else dnscheck.UNKNOWN if "MX" in h.failed else "Doesn't receive mail")
        )
        what = "" if "MX" in h.failed else f" for {' and '.join(h.failed)}"
        fix = [i.detail for i in found] + (
            [f"The DNS lookup{what} failed; the next collection tries again"] if h.failed else []
        )
        overview.add(
            [
                h.domain,
                via,
                words["SPF"],
                words["DMARC"],
                words["DKIM"],
                delivery["MTA-STS"],
                delivery["TLS-RPT"],
                "; ".join(fix) or "Nothing",
            ],
            found[0].severity if found else None,
        )
        records.add(
            [
                h.domain,
                h.spf or "None",
                h.spf_lookups if h.spf else "",
                (f"{h.dmarc_from}'s: {h.dmarc}" if h.dmarc_from else h.dmarc) or "None",
                _mta_sts_text(h),
                h.tls_rpt or ("None" if h.transport_checked else "Not checked"),
                (h.mx or (dnscheck.UNKNOWN if "MX" in h.failed else "None"))
                if h.sends_mail or not h.mx
                else "Null MX (accepts no mail)",
            ]
        )
    report.sections = [overview, records]
    weak = ["Missing", "Weak", "Fail"]
    spoofable = sum(row[3] in weak for row in overview.rows)
    no_dkim = sum(row[4] in weak for row in overview.rows)
    report.tiles = [
        Tile(
            "Domains checked",
            len(healths),
            f"{sum(h.sends_mail for h in healths)} receive mail",
            rows=Rows(overview.title),
        ),
        Tile(
            "Domains to fix",
            overview.flagged,
            "They send mail, and SPF, DMARC or DKIM is missing or weak",
            ("bad" if {"critical", "high"} & set(overview.flags) else "warn") if overview.flagged else "ok",
            Rows(overview.title, flagged=True),
        ),
        Tile(
            "DMARC not enforced",
            spoofable,
            "Spoofed mail from these is still delivered",
            "bad" if spoofable else "ok",
            Rows(overview.title, {"DMARC": weak}),
        ),
        Tile(
            "DKIM not signing",
            no_dkim,
            "Mail sent from Microsoft 365 isn't signed for these",
            "warn" if no_dkim else "ok",
            Rows(overview.title, {"DKIM": weak}),
        ),
    ]


# -- Groups and Teams --------------------------------------------------------------------

VISIBILITY = {"Public": "Public", "Private": "Private", "HiddenMembership": "Hidden membership"}
OTHER_GROUPS = (
    ("security", "Security groups"),
    ("mail_security", "Mail-enabled security groups"),
    ("distribution", "Distribution lists"),
)
FLAG_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4, None: 5}


def _owner_names(g: dict) -> str:
    if not g.get("examined"):
        return "Not checked"
    names = [
        (o.get("name") or "?") + ("" if o.get("enabled") else " (app)" if o.get("type") != "user" else " (disabled)")
        for o in g.get("owners") or []
    ]
    more = (g.get("ownerCount") or 0) - len(names)
    return ", ".join(names + ([f"{more} more"] if more > 0 else [])) or "None"


def _group_settings_section(snap: TenantSnapshot) -> Section:
    settings = (snap.objects("groups", "group_settings") or [{}])[0]
    policy = (snap.objects("groups", "expiration_policy") or [{}])[0]
    section = Section("Settings", ["Setting", "Value"], about=())
    if settings.get("available"):
        if settings.get("source") == "default":
            section.intro = "No group settings have been saved in this tenant, so Microsoft's defaults apply."
        allowed = settings.get("allowedGroupName") or settings.get("allowedGroupId")
        if settings.get("enableGroupCreation"):
            section.add(["Who can create teams and groups", "Everyone"], "low")
        else:
            section.add(
                ["Who can create teams and groups", f"Admins and members of {allowed}" if allowed else "Admins only"]
            )
        section.add(["Guests can access group content", settings.get("allowGuestsToAccessGroups")])
        section.add(["Owners can add guests", settings.get("allowToAddGuests")])
        section.add(["Usage guidelines", settings.get("usageGuidelinesUrl") or "None"])
    else:
        section.add(["Who can create teams and groups", "Couldn't be read"])
    if policy.get("available"):
        days, managed = policy.get("groupLifetimeInDays"), policy.get("managedGroupTypes")
        if managed == "All":
            section.add(["Expiration", f"After {days} days unless in use or renewed"])
        elif managed == "Selected":
            section.add(["Expiration", f"After {days} days, selected groups only"], "low")
        else:
            section.add(
                ["Expiration", "Off: teams and groups are kept until someone deletes them"],
                "info" if snap.capabilities.get("entra_p1") is False else "low",
            )
        if policy.get("alternateNotificationEmails"):
            section.add(["Expiry notices for groups without an owner go to", policy["alternateNotificationEmails"]])
    else:
        section.add(["Expiration", "Couldn't be read"])
    return section


@report(
    "groups",
    "Groups and Teams",
    "Who can create teams and groups, which have no owner, which nobody uses, and the guests in each.",
    ("groups",),
    group="files",
    order=50,
    keywords="teams microsoft 365 groups owners ownerless unused inactive stale groups clean up cleanup",
)
def group_report(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    rows = snap.objects("groups", "group")
    if rows is None:
        report.unavailable = "Group data hasn't been collected yet. Refresh Groups and Teams on the client page."
        return
    groups = sorted(m365_groups(snap) or [], key=lambda g: (g.get("displayName") or "").lower())
    checked = [g for g in groups if g.get("examined")]

    attention = Section(
        "Needs attention",
        ["Team or group", "Type", "Problem", "Owners"],
        intro="Teams and groups without an enabled owner, or with only one. Owners approve members "
        "and guests and renew the group.",
        empty="Every team and group has at least two enabled owners.",
        about=("Team or group", "Type", "Problem"),
    )
    every = Section(
        "Teams and groups",
        ["Name", "Team", "Visibility", "Owners", "Members", "Guests", "Created"],
        intro="Every team and Microsoft 365 group."
        + (f" Owners and members were read for {len(checked)} of {len(groups)}." if len(checked) < len(groups) else ""),
        empty="The tenant has no teams or Microsoft 365 groups.",
    )
    outside = Section(
        "Guests in teams and groups",
        ["Guest", "Team or group", "Type"],
        intro="People from outside the organisation who are members of a team or group, and can read "
        "its files and conversations.",
        empty="No team or group has guest members.",
        about=("Guest", "Team or group"),
    )
    needs = []
    for g in groups:
        name, kind = g.get("displayName") or g["_id"], group_type(g)
        problem = group_owner_problem(g)
        flag = ("medium" if g.get("isTeam") else "low") if problem else None
        if problem:
            needs.append(([name, kind, problem, _owner_names(g)], flag))
        elif g.get("examined") and g.get("enabledOwnerCount") == 1:
            needs.append(([name, kind, "Single owner", _owner_names(g)], "info"))
        examined = g.get("examined")
        every.add(
            [
                name,
                g.get("isTeam"),
                VISIBILITY.get(g.get("visibility"), g.get("visibility") or ""),
                _owner_names(g),
                g.get("memberCount") if examined else "",
                g.get("guestCount") if examined else "",
                _date(g.get("createdDateTime")),
            ],
            flag,
        )
        for guest in g.get("guests") or []:
            outside.rows.append([guest, name, kind])
        if (g.get("guestCount") or 0) > len(g.get("guests") or []):
            outside.rows.append([plural(g["guestCount"] - len(g.get("guests") or []), "more guest"), name, kind])
    for row, flag in sorted(needs, key=lambda n: (FLAG_ORDER[n[1]], n[0][0].lower())):
        attention.add(row, flag)
    ownerless = sum(f in ("medium", "low") for f in attention.flags)
    single = attention.flags.count("info")
    with_guests = [g for g in checked if g.get("guestCount")]
    report.tiles = [
        Tile(
            "Teams and groups",
            len(groups),
            f"{plural(sum(bool(g.get('isTeam')) for g in groups), 'team')}",
            rows=Rows(every.title),
            trend=metric_trend(snap, "groups.m365", now),
        ),
        Tile(
            "Teams and groups without an owner",
            ownerless,
            "Nobody to approve members and guests or renew them",
            ("bad" if "medium" in attention.flags else "warn") if ownerless else "ok",
            Rows(attention.title, {"Flag": ["medium", "low"]}),
            metric_trend(snap, "groups.ownerless", now),
        ),
        Tile(
            "Only one owner",
            single,
            "Ownerless once that person leaves",
            "warn" if single else None,
            Rows(attention.title, {"Problem": "Single owner"}),
        ),
        Tile(
            "With guests",
            len(with_guests),
            plural(sum(g["guestCount"] for g in with_guests), "guest membership"),
            rows=Rows(outside.title, by="guest and team"),
            trend=metric_trend(
                snap,
                "groups.with_outside" if any(g.get("outsideMemberCount") for g in checked) else "groups.with_guests",
                now,
            ),
        ),
    ]
    outside.rows.sort(key=lambda r: (r[0].lower(), r[1].lower()))
    outside.flags = [None] * len(outside.rows)

    other = Section(
        "Other groups",
        ["Kind", "Groups", "Synced from on-premises", "Dynamic membership"],
        intro="Groups that aren't teams or Microsoft 365 groups. They grant access and deliver mail, "
        "but have no shared files or conversations.",
        empty="No other groups.",
        about=(),
    )
    for kind, label in OTHER_GROUPS:
        of_kind = [g for g in rows if g.get("kind") == kind]
        if of_kind:
            other.add(
                [
                    label,
                    len(of_kind),
                    sum(bool(g.get("synced")) for g in of_kind),
                    sum(bool(g.get("dynamic")) for g in of_kind),
                ]
            )
    unused, unused_tile = _unused_groups(snap, groups, now)
    report.tiles.append(unused_tile)
    report.sections = [_group_settings_section(snap), attention, unused, every, outside, other]


UNUSED_GROUPS = "Unused Microsoft 365 groups"


def _unused_groups(snap: TenantSnapshot, groups: list[dict], now: datetime) -> tuple[Section, Tile]:
    """The groups that aren't teams and that nobody has used lately, by Microsoft's own activity report. Unused teams
    are on the Teams channels report, by Teams' own."""
    section = Section(
        UNUSED_GROUPS,
        ["Group", "Last activity", "Visibility", "Owners", "Members", "Created"],
        empty="Every group was used, or is too new to tell.",
        needs=("groups",),
    )
    status = (snap.objects("groups", "group_activity_status") or [{}])[0]
    if not status.get("available") or status.get("concealed"):
        hidden = bool(status.get("concealed"))
        section.unread = tuple(section.columns)
        section.empty = (
            "Not checked: Microsoft hides names in this tenant's usage reports, so activity can't be matched to groups."
            if hidden
            else "Not checked: Microsoft's groups activity report hasn't been read."
        )
        foot = "Microsoft hides names in its usage reports" if hidden else "Needs Microsoft's activity report"
        return section, Tile(UNUSED_GROUPS, NOT_CHECKED, foot)
    days = status.get("days") or 90
    cutoff = (snap.read_at("groups", now) - timedelta(days=days)).date()
    unknown = 0
    for g in groups:
        created = devices.parse_ts(g.get("createdDateTime"))
        if g.get("isTeam") or created is None or created.date() > cutoff:
            continue
        if not g.get("inActivityReport"):  # not in Microsoft's report, which isn't the same as unused
            unknown += 1
            continue
        last = g.get("lastActivity")
        if last and last > cutoff.isoformat():
            continue
        section.add(
            [
                g.get("displayName") or g["_id"],
                _date(last) if last else "None recorded",
                VISIBILITY.get(g.get("visibility"), g.get("visibility") or ""),
                _owner_names(g),
                g.get("memberCount") if g.get("examined") else "",
                _date(g.get("createdDateTime")),
            ],
            "low",
        )
    n = len(section.rows)
    section.intro = (
        f"Microsoft 365 groups older than {days} days with no mail, files or posts in the last {days} days. Ask the "
        "owners whether they're still needed. Unused teams are on Teams channels, guests and apps."
    )
    if unknown:
        section.intro += f" Microsoft's report leaves out {plural(unknown, 'group')}, so {verb(unknown, 'it', 'they')} "
        section.intro += f"{verb(unknown, 'is', 'are')} not judged."
    return section, Tile(
        UNUSED_GROUPS, n, f"No activity in {days} days", "warn" if n else "ok", rows=Rows(UNUSED_GROUPS)
    )


def _mta_sts_text(h: dnscheck.DomainHealth) -> str:
    if not h.transport_checked:
        return "Not checked"
    if not h.mta_sts:
        return "None"
    text = f"id={h.mta_sts_id}" if h.mta_sts_id else "Record without id="
    if h.mta_sts_records > 1:
        text += f" (and {plural(h.mta_sts_records - 1, 'more record')})"
    if h.mta_sts_error:
        return f"{text}; {h.mta_sts_error}"
    if h.mta_sts_mode:
        text += f"; mode: {h.mta_sts_mode}; mx: {', '.join(h.mta_sts_mx) or 'none'}; max_age: {h.mta_sts_max_age}"
    return text


# -- Devices -----------------------------------------------------------------------------

COMPLIANCE = {
    "compliant": "Compliant",
    "noncompliant": "Not compliant",
    "inGracePeriod": "Grace period",
    "conflict": "Conflict",
    "error": "Error",
    "unknown": "Unknown",
    "configManager": "Config Manager",
}
JOIN_TYPES = {"AzureAd": "Entra joined", "ServerAd": "Hybrid joined", "Workplace": "Entra registered"}
SUPPORT = {
    "supported": "Supported",
    "ending": "Ending soon",
    "pro_ended": "Ended (Home/Pro)",
    "ended": "Ended",
    "unknown": "Unknown",
}


NO_RECOVERY_KEY = "Encrypted, but no BitLocker recovery key saved in Entra ID"
HYBRID_NO_RECOVERY_KEY = "Encrypted, no BitLocker recovery key in Entra ID (check on-premises Active Directory)"


PERSONAL_BARE = "Personal computer, not encrypted"


def _device_issues(
    d: dict,
    now: datetime,
    keys: dict[str, dict] | None = None,
    joins: dict[str, str] | None = None,
    read: datetime | None = None,
) -> tuple[list[str], str | None]:
    """A managed device's problems and the worst one's flag (``_device_problems``)."""
    found = _device_problems(d, now, keys, joins, read)
    return [text for text, _ in found], min((s for _, s in found), key=("high", "medium", "low").index, default=None)


def _release(support) -> str:
    return "Windows, version not known" if support.release == "Windows" else support.release


def _owner(d: dict) -> str:
    return (d.get("managedDeviceOwnerType") or "unknown").capitalize()


def _device_problems(
    d: dict,
    now: datetime,
    keys: dict[str, dict] | None = None,
    joins: dict[str, str] | None = None,
    read: datetime | None = None,
) -> list[tuple[str, str]]:
    """What's wrong with a managed device, each with its flag. ``keys`` (``devices.recovery_keys``) is given when the
    recovery key list was read, with ``joins``: each Entra device's join type by lower-cased ``deviceId``, since
    only joined computers can save a recovery key there. ``read`` is when the devices were read, which a late
    check-in is measured from."""
    found: list[tuple[str, str]] = []

    def add(text: str, severity: str) -> None:
        found.append((text, severity))

    if str(d.get("jailBroken")).lower() == "true":
        add("Jailbroken or rooted", "high")
    if d.get("complianceState") == "noncompliant":
        add("Not compliant", "medium")
    if devices.is_computer(d) and d.get("isEncrypted") is False:
        if devices.is_personal(d):  # its user's own: the check leaves it out too, and it's theirs to encrypt
            add(PERSONAL_BARE, "low")
        else:
            add("Not encrypted", "high")
    join = (joins or {}).get((d.get("azureADDeviceId") or "").lower())
    if (
        keys is not None
        and devices.is_windows(d)
        and d.get("isEncrypted")
        and join in devices.SAVES_KEYS
        and not devices.has_recovery_key(d.get("azureADDeviceId"), keys)
    ):
        add(*((HYBRID_NO_RECOVERY_KEY, "low") if join == devices.HYBRID else (NO_RECOVERY_KEY, "medium")))
    if devices.is_windows(d):
        # Short, so a value filter offers each problem; the advice is in the Operating systems table.
        support = devices.windows_support(d.get("osVersion"), now.date())
        if support.status == "ended":
            add(f"{support.release} past support", "high")
        elif support.status == "pro_ended":
            add(f"{support.release} past support (Home and Pro)", "medium")
        elif support.status == "ending":
            add(f"{support.release} support ends {support.end:%b %Y}", "low")
    days = devices.days_since(d.get("lastSyncDateTime"), read or now)
    if days is not None and days > devices.NO_SYNC_DAYS:
        add(f"No check-in for {days} days", "low")
    return found


def _device_why(snap: TenantSnapshot, d: dict, read: datetime) -> list[str]:
    """Why a managed device isn't compliant or has stopped checking in, as far as Microsoft says."""
    return compliance.why(snap, d) + ([compliance.CERTIFICATE_OUT] if compliance.certificate_out(d, read) else [])


WHY = "Why devices aren't compliant"


def _why_section(snap: TenantSnapshot, managed: list[dict], every: Section) -> Section | None:
    """Each setting that devices fail, with how many do and what puts it right, or None when Microsoft wasn't asked
    or didn't answer."""
    state = compliance.state(snap)
    if state not in (compliance.READ, compliance.PART):
        return None
    failing = [d for d in managed if d.get("complianceState") in compliance.NOT_MET]
    counts: Counter[str] = Counter()
    fixes: dict[str, str] = {}
    for d in failing:
        counts.update(compliance.why(snap, d))
        for f in compliance.reasons(snap).get(d["_id"], []):
            fixes.setdefault(compliance.says(f), compliance.fix(f))
    unsaid = sum(not compliance.why(snap, d) for d in failing)
    table = Section(
        WHY,
        ["Setting", "Devices", "What to do"],
        intro="The settings in the compliance policies that devices fail, most common first. A device can fail several."
        + (f" Microsoft gave no reason for {plural(unsaid, 'device')}." if unsaid else "")
        + (" Some couldn't be read, so a count may be low." if state == compliance.PART else ""),
        empty="Microsoft gave no reasons.",
        compare=False,
        about=(),
    )
    for name, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        table.add([name, n, fixes[name]])
        table.behind[name] = Rows(every.title, {"Why": name})
    return table


def _support_advice(support: devices.OsSupport) -> str:
    """What a Windows release's support state means, without the release's name (the row already has it)."""
    if support.status == "supported" or support.release == "Windows":  # nothing to say, or no version to name
        return ""
    text = support.detail.removeprefix(support.release).lstrip(": ")
    return text[:1].upper() + text[1:]


def _leave_out_empty(table: Section, *columns: str) -> None:
    """Take out those of a table's columns that no row has anything in."""
    for name in columns:
        if name not in table.columns or any(row[table.columns.index(name)] for row in table.rows):
            continue
        at = table.columns.index(name)
        table.columns.pop(at)
        table.absent += (name,)
        for row in table.rows:
            row.pop(at)


def _seen(value: str | None, read: datetime, now: datetime) -> str:
    days = devices.days_since(value, now)
    if days is None:
        return "Never"
    # Always a date first, so the last-30-days filter and date sorting read "today" too. "Today" is the date, not the
    # last 24 hours: yesterday evening's sync was yesterday.
    if days == 0 and (seen := devices.parse_ts(value)) and seen.astimezone(UTC).date() < now.astimezone(UTC).date():
        days = 1
    text = f"{_date(value)} (today)" if days == 0 else f"{_date(value)} ({days}d)"
    return Seen(text, devices.days_since(value, read))


@report(
    "devices",
    "Devices",
    "Intune compliance and why devices fail it, encryption and Windows support, BitLocker recovery keys saved in "
    "Entra ID, and every Entra ID device record.",
    ("devices",),
    group="devices",
    order=10,
    keywords="intune compliance bitlocker recovery key escrow encryption windows 10 11 version",
)
def device_report(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    entra = devices.objects(snap, "entra_device")
    if entra is None:
        report.unavailable = "Device data hasn't been collected yet. Refresh Devices on the client page."
        return
    status = devices.objects(snap, "intune_status") or []
    intune = bool(status and status[0].get("available"))
    managed = (devices.objects(snap, "managed_device") or []) if intune else []
    key_state = devices.bitlocker_state(snap)
    keys = devices.recovery_keys(snap) if key_state == "read" else None

    population = devices.in_use(snap, now) or []
    read = snap.read_at("devices", now)
    counts: dict[tuple[str, str], int] = {}
    advice: dict[tuple[str, str], str] = {}
    for d in population:
        if devices.is_windows(d):
            support = devices.windows_support(devices.version(d), now.date())
            key = (_release(support), support.status)
            advice[key] = _support_advice(support)
        else:
            key = (d.get("operatingSystem") or "Unknown", "")
        counts[key] = counts.get(key, 0) + 1
    others = len(population) - len(managed)
    systems = Section(
        "Operating systems",
        ["Operating system", "Devices", "Security updates", "What it means"],
        intro=(
            f"{plural(len(managed), 'device')} enrolled in Intune, and {others or 'no'} "
            f"{verb(others, 'other', 'others')} that signed in to Entra ID in the last {devices.STALE_DAYS} days."
            if managed
            else f"Devices that signed in to Entra ID in the last {devices.STALE_DAYS} days."
        ),
        empty="No devices.",
        about=(),
    )
    flags = {"ended": "high", "pro_ended": "medium", "ending": "low"}
    for (name, state), n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0][0])):
        systems.add([name, n, SUPPORT.get(state, ""), advice.get((name, state), "")], flags.get(state))
    sections = [systems]
    past_support = (
        sum(n for (_name, state), n in counts.items() if state == "ended"),
        sum(n for (_name, state), n in counts.items() if state == "pro_ended"),
    )

    if intune:
        attention = Section(
            "Needs attention",
            ["Device", "User", "Operating system", "Problems", "Why"],
            intro="Managed devices that aren't compliant, aren't encrypted, run an unsupported "
            "Windows release or have stopped checking in.",
            empty="Every managed device is compliant, encrypted, supported and checking in.",
            # A client that approves the permission for recovery keys hasn't got new problems.
            unread=() if key_state == "read" else ("Problems",),
            # Extra to the problems, and not always readable, so a reason that comes or goes isn't a change.
            drifts=("Why",),
        )
        every = Section(
            "Managed devices",
            [
                "Device",
                "User",
                "Owner",
                "Operating system",
                "Compliance",
                "Encrypted",
                "Last check-in",
                "Enrolled",
                "Model",
                "Why",
                "Certificate runs out",
            ],
            empty="No devices are enrolled in Intune.",
            optional=("Enrolled", "Model", "Why", "Certificate runs out"),
            drifts=("Why", "Certificate runs out"),
        )
        every.chart = Chart("Compliance")
        people = people_index(snap)
        joins = {(e.get("deviceId") or "").lower(): e.get("trustType") for e in entra if e.get("deviceId")}
        for d in sorted(managed, key=lambda d: (d.get("deviceName") or "").lower()):
            issues, flag = _device_issues(d, now, keys, joins, read)
            why = _device_why(snap, d, read) or ""
            ends = compliance.certificate_ends(d)
            person = d.get("userId") or people.get((d.get("userPrincipalName") or "").lower())
            if issues:  # a list cell: the page shows each problem on its own, and a filter offers each
                attention.add(
                    [device_link(snap, d), d.get("userPrincipalName"), devices.os_label(d), issues, why],
                    flag,
                    key=d["_id"],
                    person=person,
                )
            every.add(
                [
                    device_link(snap, d),
                    d.get("userPrincipalName"),
                    _owner(d),
                    devices.os_label(d),
                    COMPLIANCE.get(d.get("complianceState"), d.get("complianceState")),
                    d.get("isEncrypted") if devices.is_computer(d) else "",
                    _seen(d.get("lastSyncDateTime"), read, now),
                    _date(d.get("enrolledDateTime")),
                    " ".join(p for p in (d.get("manufacturer"), d.get("model")) if p),
                    why,
                    ends.isoformat() if ends else "",
                ],
                flag,
                key=d["_id"],
                person=person,
            )
        attention.worst_first()
        for table in (attention, every):  # a client with nothing to say in them does without the columns
            _leave_out_empty(table, "Why", "Certificate runs out")
        sections += [attention, *filter(None, [_why_section(snap, managed, every)]), every]
        report.facts = {
            d["_id"]: {
                "compliance": d.get("complianceState"),
                "encrypted": d.get("isEncrypted") if devices.is_computer(d) else None,
                "computer": devices.is_computer(d),
                "days": devices.days_since(d.get("lastSyncDateTime"), read),
            }
            for d in managed
        }
        labels: dict[str, list[str]] = {}
        for d in managed:
            release = None
            if devices.is_windows(d):
                release = _release(devices.windows_support(devices.version(d), now.date()))
            labels.setdefault(release or d.get("operatingSystem") or "Unknown", []).append(devices.os_label(d))
        for name, n, *_ in systems.rows:
            if len(labels.get(name, ())) == n:  # not when some are only in Entra ID
                systems.behind[name] = Rows(every.title, {"Operating system": sorted(set(labels[name]))})

    if key_state == "read":
        sections.append(_recovery_key_section(snap, entra, managed, keys or {}, read, now))
    elif key_state == "waiting":
        report.notes.append(
            "Whether each computer's BitLocker recovery key is saved isn't shown yet. "
            + waiting_text(snap.tenant["name"], [devices.BITLOCKER])
        )
    elif key_state == "failed":
        report.notes.append("BitLocker recovery keys couldn't be read; see the Devices collection's log.")
    laps_state = devices.laps_state(snap)
    if laps_state == "read":
        sections.append(_laps_section(snap, entra, devices.laps_backups(snap), read, now))
    elif laps_state == "waiting":
        report.notes.append(
            "Whether each computer backs up its local admin password with Windows LAPS isn't shown yet. "
            + waiting_text(snap.tenant["name"], [devices.LAPS])
        )
    elif laps_state == "failed":
        report.notes.append("Windows LAPS backups couldn't be read; see the Devices collection's log.")

    records = Section(
        "Entra ID device records",
        ["Device", "Operating system", "Join type", "Managed by MDM", "Last seen", "Registered", "Enabled"],
        intro="Every device known to Entra ID, least recently seen first."
        + ("" if intune else " The tenant has no Intune, so these are the only device data."),
        empty="No devices are registered in Entra ID.",
    )
    unseen = 0
    for d in sorted(entra, key=lambda d: d.get("approximateLastSignInDateTime") or ""):
        days = devices.days_since(d.get("approximateLastSignInDateTime"), read)
        stale = d.get("accountEnabled") and days is not None and days > devices.STALE_DAYS
        unseen += bool(stale)
        records.add(
            [
                device_link(snap, d),
                devices.os_label(d),
                JOIN_TYPES.get(d.get("trustType"), d.get("trustType") or "Unknown"),
                d.get("isManaged"),
                _seen(d.get("approximateLastSignInDateTime"), read, now),
                _date(d.get("registrationDateTime")),
                d.get("accountEnabled"),
            ],
            "low" if stale else None,
            key=d["_id"],
        )
    sections.append(records)
    report.sections = sections
    report.tiles = _device_tiles(snap, now, managed if intune else None, entra, len(population), past_support)
    if key_state == "read":
        missing = next(s for s in sections if s.title == RECOVERY_KEYS).flagged
        report.tiles.append(
            Tile(
                "No recovery key",
                missing,
                "Encrypted computers with no BitLocker key in Entra ID",
                "warn" if missing else "ok",
                Rows(RECOVERY_KEYS, flagged=True),
            )
        )
    if laps_state == "read":
        without = sum(f is not None for f in next(s for s in sections if s.title == LAPS_SECTION).flags)
        report.tiles.append(
            Tile(
                "No LAPS backup",
                without,
                "Entra joined computers whose local admin password isn't backed up",
                "warn" if without else "ok",
                Rows(LAPS_SECTION, {"Password backed up": "No", "Join type": JOIN_TYPES["AzureAd"]}),
            )
        )
    if not intune:
        report.tiles.append(
            Tile(
                f"Not seen for {devices.STALE_DAYS} days",
                unseen,
                "Enabled records, probably gone",
                "warn" if unseen else None,
                Rows("Entra ID device records", {"Enabled": "Yes"}, age=("Last seen", f"gt{devices.STALE_DAYS}")),
            )
        )


def _device_tiles(
    snap: TenantSnapshot,
    now: datetime,
    managed: list[dict] | None,
    entra: list[dict],
    seen: int,
    past_support: tuple[int, int],
) -> list[Tile]:
    """The Devices report's headline figures: Intune's view of managed devices when the tenant has Intune,
    otherwise what Entra ID's records say."""
    # A release past its Home and Pro end is still supported as Enterprise (E3 and E5 upgrade Pro to it), and
    # Office Sentry can't tell the edition, so those are only mentioned.
    ended, pro_ended = past_support
    ended = Tile(
        "Windows past support",
        ended,
        f"And {pro_ended} more if Home or Pro" if pro_ended else "No more security updates",
        "bad" if ended else ("warn" if pro_ended else "ok"),
        Rows("Operating systems", {"Security updates": SUPPORT["ended"]}, by="Windows version"),
    )
    if managed is None:
        return [
            Tile(
                "Devices in Entra ID",
                len(entra),
                f"{seen} seen in the last {devices.STALE_DAYS} days",
                rows=Rows("Entra ID device records"),
                trend=metric_trend(snap, "devices.entra_total", now),
            ),
            ended,
        ]
    computers = [d for d in managed if devices.is_computer(d)]
    noncompliant = sum(d.get("complianceState") == "noncompliant" for d in managed)
    company = [d for d in computers if not devices.is_personal(d)]  # as the check counts them
    bare = [d for d in company if d.get("isEncrypted") is False]
    unencrypted, personal = len(bare), len(computers) - len(company)
    bare_rows = {"Encrypted": "No"}
    if any(devices.is_personal(d) and d.get("isEncrypted") is False for d in computers):
        bare_rows["Owner"] = sorted({_owner(d) for d in bare}) or ["Company"]
    read = snap.read_at("devices", now)
    silent = sum((devices.days_since(d.get("lastSyncDateTime"), read) or 0) > devices.NO_SYNC_DAYS for d in managed)
    compliant = sum(d.get("complianceState") == "compliant" for d in managed)
    return [
        Tile(
            "Managed devices",
            len(managed),
            f"{compliant} compliant",
            rows=Rows("Managed devices"),
            trend=metric_trend(snap, "devices.managed", now),
        ),
        Tile(
            "Not compliant",
            noncompliant,
            f"Of {plural(len(managed), 'managed device')}",
            "bad" if noncompliant else "ok",
            Rows("Managed devices", {"Compliance": COMPLIANCE["noncompliant"]}),
            metric_trend(snap, "devices.noncompliant", now),
        ),
        Tile(
            "Not encrypted",
            unencrypted,
            f"Of {plural(len(company), 'computer')}" + (f", leaving out {personal} personal" if personal else ""),
            "bad" if unencrypted else "ok",
            Rows("Managed devices", bare_rows),
            metric_trend(snap, "devices.unencrypted_company_computers", now),
        ),
        ended,
        Tile(
            "Not checking in",
            silent,
            f"Not for {devices.NO_SYNC_DAYS} days, so no policy or updates",
            "warn" if silent else None,
            Rows("Managed devices", age=("Last check-in", f"gt{devices.NO_SYNC_DAYS}")),
        ),
    ]


RECOVERY_KEYS = "BitLocker recovery keys"
LAPS_SECTION = "Local admin passwords"


def _laps_section(
    snap: TenantSnapshot, entra: list[dict], backups: dict[str, dict], read: datetime, now: datetime
) -> Section:
    """Joined Windows computers seen recently and whether Windows LAPS backs up their local admin password in
    Entra ID. Without LAPS, a computer's local admin password is usually shared with every other computer, or
    never changed, so one leak opens them all."""
    section = Section(
        LAPS_SECTION,
        ["Device", "Join type", "Password backed up", "Last backed up", "Next change", "Last seen"],
        intro="Windows computers joined to Entra ID and seen in the last "
        f"{devices.STALE_DAYS} days, and whether Windows LAPS backs up their local administrator password in "
        "Entra ID, which gives each computer its own password and changes it regularly. Hybrid joined computers "
        "may back theirs up to on-premises Active Directory instead, which Office Sentry can't see, so they "
        "aren't flagged. Office Sentry only reads that a password is backed up, never the password.",
        empty="No Windows computers are joined to Entra ID.",
    )
    for d in sorted(entra, key=lambda d: (d.get("displayName") or "").lower()):
        if not devices.escrows_keys(d, read):
            continue
        found = devices.laps_backup(d, backups) or {}
        last, refresh = found.get("lastBackupDateTime"), found.get("refreshDateTime")
        section.add(
            [
                device_link(snap, d),
                JOIN_TYPES.get(d.get("trustType"), d.get("trustType") or "Unknown"),
                bool(found),
                _date(last if isinstance(last, str) else None),
                _date(refresh if isinstance(refresh, str) else None),
                _seen(d.get("approximateLastSignInDateTime"), read, now),
            ],
            "low" if not found and d.get("trustType") == "AzureAd" else None,
            key=d["_id"],
        )
    section.worst_first()
    return section


def _recovery_key_section(
    snap: TenantSnapshot, entra: list[dict], managed: list[dict], keys: dict[str, dict], read: datetime, now: datetime
) -> Section:
    """Joined Windows computers seen recently and whether each has its recovery key saved in Entra ID. Without
    it, a computer that asks for its recovery key (after a firmware update, say) can't be unlocked."""
    encrypted = {
        (d.get("azureADDeviceId") or "").lower(): d.get("isEncrypted") for d in managed if d.get("azureADDeviceId")
    }
    section = Section(
        RECOVERY_KEYS,
        ["Device", "Join type", "Encrypted", "Recovery key saved", "Keys saved", "Last saved", "Last seen"],
        intro="Windows computers joined to Entra ID and seen in the last "
        f"{devices.STALE_DAYS} days, and whether the BitLocker recovery key for the system drive is saved in "
        "Entra ID. Encrypted comes from Intune. Hybrid joined computers often save theirs in on-premises Active "
        "Directory instead, which Office Sentry can't see. Office Sentry only reads that a key exists, never the key.",
        empty="No Windows computers are joined to Entra ID.",
    )
    for d in sorted(entra, key=lambda d: (d.get("displayName") or "").lower()):
        if not devices.escrows_keys(d, read):
            continue
        device_id = (d.get("deviceId") or "").lower()
        saved = keys.get(device_id) or {}
        has_key = devices.has_recovery_key(device_id, keys)
        is_encrypted = encrypted.get(device_id)
        section.add(
            [
                device_link(snap, d),
                JOIN_TYPES.get(d.get("trustType"), d.get("trustType") or "Unknown"),
                is_encrypted if isinstance(is_encrypted, bool) else "",
                has_key,
                saved.get("keys") if isinstance(saved.get("keys"), int) else 0,
                _date(saved.get("latest") if isinstance(saved.get("latest"), str) else None),
                _seen(d.get("approximateLastSignInDateTime"), read, now),
            ],
            # Hybrid joined computers often save theirs in on-premises Active Directory instead.
            ("low" if d.get("trustType") == devices.HYBRID else "medium") if is_encrypted and not has_key else None,
            key=d["_id"],
        )
    section.worst_first()
    return section


# -- Hybrid identity ---------------------------------------------------------------------


def _synced_at(value: str | None, read: datetime, now: datetime) -> str:
    hours = hybrid.hours_since(value, read)
    return "Never" if hours is None else f"{value[:16].replace('T', ' ')} ({hybrid.age(hours, read, now)})"


# What Microsoft says a domain is used for (a domain's supportedServices), in words. Values it hasn't
# named yet show as they come.
DOMAIN_SERVICES = {
    "Email": "Email",
    "EmailInternalRelayOnly": "Email (internal relay only)",
    "Sharepoint": "SharePoint",
    "SharePointDefaultDomain": "SharePoint (default domain)",
    "SharePointPublic": "SharePoint (public site)",
    "OfficeCommunicationsOnline": "Teams and Skype for Business",
    "OrgIdAuthentication": "Sign-in",
    "Yammer": "Viva Engage",
    "Intune": "Intune",
    "FullRedelegation": "DNS delegated to Microsoft",
}


def _sync_word(problem: tuple[str, str] | None, last: str | None, lately: bool) -> str:
    """A sync in a word, for the Value column, so a sync that keeps running isn't a change every month. One that
    was running when it was read, but not ``lately``, may have stopped since."""
    if not last:
        return "No record"
    word = {None: "Running", "critical": "Stopped", "high": "Late", "medium": "Stopped"}[problem and problem[0]]
    return word if problem or lately else Lapsed("Not known", word)


SYNC_CLASHES = "Sync clashes"
CLASH_TYPES = {"user": "Account", "group": "Group", "contact": "Contact"}


def _clash_section(snap: TenantSnapshot, clashes: list[hybrid.Clash] | None) -> Section:
    columns = ["Name", "Type", "What clashes", "Address", "Already used by", "Since"]
    table = Section(
        SYNC_CLASHES,
        columns,
        intro="Accounts, groups and contacts synced with an address that another already has. Microsoft leaves the "
        "address out: mail to it doesn't reach them, and an account whose sign-in name clashes gets a made-up one. "
        "Give one of the two a different address in Active Directory, and Microsoft puts it right in about an hour.",
        empty="No synced address clashes with another."
        if clashes is not None
        else "Sync clashes haven't been read from Microsoft.",
        unread=() if clashes is not None else tuple(columns),
    )
    known = {u["_id"] for u in snap.objects("users", "user") or []}
    for c in clashes or []:
        person = c.object_id if c.object_id in known else None
        table.add(
            [
                UserLink(c.name, user_path(snap.tenant["id"], c.object_id)) if person else c.name,
                CLASH_TYPES.get(c.type, c.type),
                "Sign-in name" if c.sign_in else "Email address",
                c.address,
                c.holder or "Not an account's main address",
                _date(c.since),
            ],
            "medium",
            key=f"{c.object_id} {'upn' if c.sign_in else 'mail'} {c.address.lower()}",
            person=person,
        )
    return table


@report(
    "hybrid",
    "Hybrid identity",
    "Directory sync from on-premises AD, password hash sync, sync clashes, how each domain signs in, "
    "and admin accounts synced from AD.",
    ("directory_sync", "users", "admin_roles"),
    group="identity",
    order=110,
    keywords="ad connect entra connect sync on-premises password hash duplicate address clash conflict",
)
def hybrid_report(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = hybrid.sync_status(snap)
    if status is None:
        report.unavailable = "Directory sync data hasn't been collected yet. Refresh Directory sync on the client page."
        return
    users = snap.objects("users", "user")
    enabled = bool(status.get("enabled"))

    sync = Section("Sync status", ["Setting", "Value", "Last run (UTC)"], about=())
    if not enabled and status.get("onPremisesSyncEnabled") is False:
        sync.intro = (
            "Cloud-only tenant: directory sync was turned off, so accounts that came from on-premises "
            "Active Directory are now managed in Microsoft 365."
        )
        sync.add(["Directory sync", "Turned off", ""])
    elif not enabled:
        sync.intro = (
            "Cloud-only tenant: accounts are created and managed in Microsoft 365, not synced from an "
            "on-premises Active Directory."
        )
        sync.add(["Directory sync", "Never turned on", ""])
    else:
        sync.intro = (
            "Accounts are synced from on-premises Active Directory, normally every 30 minutes by Entra Connect."
        )
        sync.add(["Directory sync", "On", ""])
        read = hybrid.read_at(snap, now)
        lately = hybrid.read_lately(read, now)
        problem, last = hybrid.sync_problem(status, read, now), status.get("lastSyncDateTime")
        sync.add(
            ["Directory sync runs", _sync_word(problem, last, lately), _synced_at(last, read, now)],
            problem and problem[0],
        )
        if status.get("passwordSyncChecked"):
            problem = hybrid.password_sync_problem(status, read, now)
            last = status.get("lastPasswordSyncDateTime")
            sync.add(
                ["Password hash sync", _sync_word(problem, last, lately), _synced_at(last, read, now)],
                problem and problem[0],
            )
        else:
            sync.add(["Password hash sync", "Couldn't be read", ""])
    federated = hybrid.federated_domains(snap)
    sync.add(["Federated domains", federated or "None", ""])

    domains = Section(
        "Domains",
        ["Domain", "Sign-in", "Verified", "Default", "Used for"],
        intro="Managed domains sign in through Entra ID (checking synced passwords in the cloud, or "
        "on-premises with pass-through authentication). Federated domains send sign-in to "
        "another identity provider, usually AD FS: if it is down, those users can't sign in.",
        empty="No domains.",
    )
    rows = snap.objects("directory_sync", "domain") or []
    for d in sorted(rows, key=lambda d: (not d.get("isDefault"), d["_id"].endswith(".onmicrosoft.com"), d["_id"])):
        domains.add(
            [
                d["_id"],
                d.get("authenticationType"),
                d.get("isVerified"),
                d.get("isDefault"),
                [DOMAIN_SERVICES.get(s, s) for s in d.get("supportedServices") or [] if isinstance(s, str)],
            ]
        )
    sections = [sync, domains]

    synced_users = [u for u in users or [] if u.get("onPremisesSyncEnabled")]
    if enabled or synced_users:
        admins = Section(
            "Synced admin accounts",
            ["Account", "Roles", "Enabled"],
            intro="Admins whose account comes from on-premises AD. Anyone who takes over AD can reset "
            "their password and sign in as them, so admin roles belong on cloud-only accounts.",
            empty="No admin account is synced from on-premises AD.",
            needs=("admin_roles", "users"),
        )
        found = hybrid.synced_admins(snap)
        for a in found or []:
            admins.add([a["label"], a["roles"], a["accountEnabled"]], "high" if a["accountEnabled"] else "medium")
        sections.append(admins)

    clashes = hybrid.clashes(snap) if enabled else None
    if enabled:
        sections.append(_clash_section(snap, clashes))

    source = Section(
        "Accounts by source",
        ["Accounts", "Synced from AD", "Cloud-only", "Total"],
        intro="Synced accounts are managed in Active Directory: changes made to them in Microsoft 365 "
        "are overwritten at the next sync.",
        empty="User data hasn't been collected yet.",
        about=(),
    )
    if users is not None:
        for label, outside in (("Members", False), ("Guests", True), ("All accounts", None)):
            group = [u for u in users if outside is None or outsiders.from_outside(u) == outside]
            synced = sum(bool(u.get("onPremisesSyncEnabled")) for u in group)
            source.add([label, synced, len(group) - synced, len(group)])
    sections.append(source)
    report.sections = sections
    report.tiles = [_sync_tile(status, hybrid.read_at(snap, now), now, enabled)]
    if users is not None:
        synced = sum(bool(u.get("onPremisesSyncEnabled")) for u in users)
        report.tiles.append(
            Tile(
                "Synced accounts",
                synced,
                f"Of {plural(len(users), 'account')}",
                rows=Rows(source.title, {"Accounts": "All accounts"}, by="source"),
            )
        )
    admin_rows = next((s for s in sections if s.title == "Synced admin accounts"), None)
    if admin_rows is not None:
        report.tiles.append(
            Tile(
                "Synced admins",
                len(admin_rows.rows),
                "Taking over AD takes over these",
                ("bad" if "high" in admin_rows.flags else "warn") if admin_rows.rows else "ok",
                Rows(admin_rows.title),
                needs=admin_rows.needs,
            )
        )
    if clashes is not None:
        report.tiles.append(
            Tile(
                SYNC_CLASHES,
                len(clashes),
                "Addresses left out because something else has them" if clashes else "No address clashes with another",
                "warn" if clashes else "ok",
                Rows(SYNC_CLASHES),
            )
        )
    report.tiles.append(
        Tile(
            "Federated domains",
            len(federated),
            "Sign in through another identity provider" if federated else "Every domain signs in with Entra ID",
            rows=Rows(domains.title, {"Sign-in": "Federated"}),
        )
    )


def _sync_tile(status: dict, read: datetime, now: datetime, enabled: bool) -> Tile:
    """Directory sync in a word: Off, Running, Late, Stopped or No record, with when it last ran."""
    if not enabled:
        return Tile("Directory sync", "Off", "Cloud-only accounts", rows=Rows("Sync status"))
    last = status.get("lastSyncDateTime")
    problem, hours = hybrid.sync_problem(status, read, now), hybrid.hours_since(last, read)
    lately = hybrid.read_lately(read, now)
    if last and not problem and not lately:
        said = f"Running when it was last read, {hybrid.last_read(read, now)}"
    else:
        said = f"Last sync {hybrid.age(hours, read, now)}" if last else "Entra ID has no record of a sync"
    return Tile(
        "Directory sync",
        _sync_word(problem, last, lately),
        said,
        "bad" if problem else ("ok" if lately else "warn"),
        Rows("Sync status"),
    )


# -- Registry ----------------------------------------------------------------------------

Builder = Callable[[TenantSnapshot, datetime, DataReport], None]
Opens = Callable[[str], bool]  # whether the person reading may open a report on this client, by its key

NONE_OPEN = "This report is put together from other reports, and you can't open any of them."


def everything(key: str) -> bool:
    """The ``opens`` of a report nobody's access narrows: an email someone who opens all of it set up, or a stored
    row that is checked again before anyone sees it."""
    return True


def _draws_on(key: str) -> tuple[str, ...]:
    return DECLARED[key].draws_on if key in DECLARED else ()


def _quietly(key: str) -> tuple[str, ...]:
    return DECLARED[key].quietly if key in DECLARED else ()


def emailed(key: str) -> bool:
    """The ``opens`` of a report made to be sent. Everybody who gets it gets the same file, and nobody is asked for
    the area of what a report only adds ``quietly``, so that's never in it."""
    return not any(key in d.quietly for d in DECLARED.values())


def usable(key: str, opens: Opens | None) -> frozenset[str]:
    """The reports ``key`` draws on that ``opens`` allows. Without one, only those in its own area, which whoever
    opens the report can open: a caller that doesn't say who is reading never shows more than that."""
    if opens is None:
        area = attrgetter("group", "capability")
        return frozenset(k for k in _draws_on(key) if area(DECLARED[k]) == area(DECLARED[key]))
    added = (k for k in _quietly(key) if all(map(opens, (k, *_draws_on(k)))))
    return frozenset((*filter(opens, _draws_on(key)), *added))


def whole(key: str, opens: Opens | None) -> bool:
    """Whether someone with this access sees the whole report, not one that says parts are left out."""
    return usable(key, opens) >= set(_draws_on(key))


def draws_from(key: str) -> tuple[str, ...]:
    """Every other report this one may show something of, with what those it only adds ``quietly`` draw on
    themselves (``usable``)."""
    return tuple(dict.fromkeys((*_draws_on(key), *(d for k in _quietly(key) for d in (k, *_draws_on(k))))))


def fullest(key: str, opens: Opens | None) -> bool:
    """Whether they see all there is, with what's only added ``quietly``: what the stored rows hold."""
    return usable(key, opens) == {*_draws_on(key), *_quietly(key)}


def build(
    conn,
    tenant,
    key: str,
    now: datetime | None = None,
    as_of: datetime | None = None,
    snap: TenantSnapshot | None = None,
    opens: Opens | None = None,
    links: bool = True,
    only: str = "",
) -> DataReport:
    """Build one detail report from the latest data, or from the data held at ``as_of``. ``opens`` says which other
    reports the person reading can open, for a report that draws on them (``registry``'s ``draws_on``). Without
    ``links``, names don't open their pages until the caller links the tables it shows (``link``). ``only`` names the
    one table the caller shows (``DataReport.only``)."""
    made = None if key in REPORTS else source_of(key)  # rows only the report library reads
    title, description, collectors, builder = (
        (made.title, made.description, made.collectors, made.builder) if made else REPORTS[key]
    )
    if made and not made.dated:
        as_of, snap = None, None if snap and snap.as_of else snap
    now = as_of or now or datetime.now(UTC)
    snap = snap or TenantSnapshot(conn, tenant, as_of=as_of)
    report = DataReport(key, title, description, dict(tenant), now, only=only)
    report.usable = usable(key, opens)
    report.collectors = collectors = tuple(
        dict.fromkeys((*collectors, *(c for k in _quietly(key) if k in report.usable for c in REPORTS[k][2])))
    )
    report.sources = [(REGISTRY[c].title, snap.last_read(c)) for c in collectors]
    draws_on = _draws_on(key)
    try:
        if draws_on and not report.usable and not DECLARED[key].alone:
            report.unavailable = NONE_OPEN
        else:
            builder(snap, now, report)
            if made and not made.sent:  # so ``to_send`` leaves them out, whoever asks for a copy
                for section in report.sections:
                    section.private = True
            if closed := [DECLARED[k].title for k in draws_on if k not in report.usable]:
                report.notes.append(
                    f"What {verb(len(closed), 'this report shows', 'these reports show')} is left out, because you "
                    f"can't open {verb(len(closed), 'it', 'them')}: {', '.join(closed)}."
                )
    except Exception as exc:  # show the page with a reason rather than an error
        logging.getLogger(__name__).exception("Report %s failed", key)
        report.sections = []
        report.unavailable, report.failed = f"This report couldn't be built: {type(exc).__name__}", True
    say_what_is_missing(snap, report)
    if as_of is None:  # comparisons of older data don't need links
        if links:
            link(snap, report.sections)
    elif snap.as_of:
        _no_longer_held(conn, snap, collectors, report)
    return report


def build_joined(
    conn,
    tenant,
    key: str,
    now: datetime | None = None,
    as_of: datetime | None = None,
    snap: TenantSnapshot | None = None,
    *,
    opens: Opens,
    links: bool = True,
) -> DataReport:
    """The report as its page shows it: with its parts (``registry``'s ``part_of``) that ``opens`` allows, each asked
    about by its own key. ``build`` never adds them, so an email, a report design or a comparison that names the
    report gets what it always got."""
    now = as_of or now or datetime.now(UTC)
    allowed = [k for k in parts_of(key) if opens(k)]
    snap = snap or TenantSnapshot(conn, tenant, as_of=as_of)
    report = build(conn, tenant, key, now, as_of, snap, opens, links)
    if not allowed:
        return report
    parts = [build(conn, tenant, k, now, as_of, snap, opens, links) for k in allowed]
    for part in parts:
        for section in part.sections:
            section.part = part.key
    out = replace(report, joined=parts, description=with_parts(report.description, allowed))
    out.sources = list(dict.fromkeys(s for r in (report, *parts) for s in r.sources))
    if report.unavailable and any(not p.unavailable for p in parts):
        # What one of its parts can show still shows, under why the rest can't.
        out.notice, out.unavailable = " ".join(filter(None, (report.unavailable, report.notice))), None
    if not out.unavailable:
        out.sections = [s for r in (report, *parts) if not r.unavailable for s in r.sections]
    return out


PRIVATE_NOTE = "Left out of emailed copies: {}. Open the report in Office Sentry to see {}."


def to_send(report: DataReport) -> DataReport:
    """The report as it may be emailed, or kept as a copy of what was: without its private tables, saying so."""
    private = [s.title for s in report.sections if s.private]
    if not private:
        return report
    note = PRIVATE_NOTE.format(", ".join(private), "it" if len(private) == 1 else "them")

    def without(r: DataReport) -> DataReport:
        return replace(
            r,
            sections=[s for s in r.sections if not s.private],
            tiles=[t for t in r.tiles if t.rows is None or t.rows.table not in private],
            highlights=[h for h in r.highlights if h.rows is None or h.rows.table not in private],
        )

    return replace(without(report), notes=[*report.notes, note], joined=[without(p) for p in report.joined])


NOT_CHECKED = "Not checked"  # a figure whose data was never collected
# Figures that say there is nothing: 0, "0 of 4", "0%", "£0.00", "0 bytes", "None found".
_NOTHING = re.compile(r"^(\D?0(\.0+)?(%| of .*| bytes)?|None\b.*)$")


def say_what_is_missing(snap: TenantSnapshot, report: DataReport) -> None:
    """Never let a data source that was never collected read as zero or as good news.

    A builder names what a figure or table can't do without (``needs``). For each one with no successful run,
    a figure of nothing becomes "Not checked", any other says it may be incomplete, neither is marked as fine,
    an empty table says it wasn't checked, and the report's notes name the source and what it leaves out.
    """
    if report.unavailable:
        return
    figures = report.tiles + report.highlights
    affected: dict[str, list[str]] = {}  # collector: what it leaves out
    when = "by then" if snap.as_of else "yet"
    for item in [*figures, *report.sections]:
        gone = [c for c in item.needs if not snap.has(c)]
        if not gone:
            continue
        for c in gone:
            names = affected.setdefault(c, [])
            name = item.title if isinstance(item, Section) else item.label
            if name not in names:
                names.append(name)
        why = f"{' and '.join(REGISTRY[c].title for c in gone)} not collected {when}"
        if isinstance(item, Section):
            if not item.rows:
                item.empty = f"{NOT_CHECKED}: {why}."
        elif item.value == NOT_CHECKED:
            item.tone = None
        elif _NOTHING.match(str(item.value)):
            item.value, item.foot, item.tone, item.rows, item.trend = NOT_CHECKED, why, None, None, None
        else:
            item.foot = f"{item.foot}. {why}, so this may be wrong" if item.foot else f"{why}, so this may be wrong"
            item.tone = None if item.tone == "ok" else item.tone
    cloud = clouds.of(snap.tenant)
    notes = []
    for c, names in affected.items():
        title = REGISTRY[c].title
        if any(title.lower() in n.lower() and "collected" in n for n in report.notes):
            continue  # the builder says it, with more about what it means
        fix = clouds.missing(cloud, c) or ("" if snap.as_of else f'Refresh "{title}" on the client page.')
        notes.append(
            f"{title} not collected {when}, so these may be missing something: {', '.join(names)}. {fix}".strip()
        )
    report.notes = notes + report.notes
    # Every source it reads, not only those a figure can't do without: how many rows are flagged rests on them all.
    if short := [title for title, at in report.sources if not at]:
        why = f"{' and '.join(short)} not collected {when}, so figures may be missing something"
        report.gaps = f"{report.gaps}. {why}" if report.gaps else why


def detail_removed(conn, collector: str, run) -> bool:
    """Retention has removed the sign-in detail ``run`` collected: it keeps it for less time than the daily
    history, which doesn't record it."""
    from .. import retention, state_history  # here: the history imports the worker's schedule

    return (
        collector in retention.SIGNIN_COLLECTORS
        and not conn.execute(
            f"SELECT 1 FROM runs WHERE id = ? AND {state_history.HOLDS_OBJECTS}", (run["id"],)
        ).fetchone()
    )


def _no_longer_held(conn, snap: TenantSnapshot, collectors, report: DataReport) -> None:
    """On a past day, say which data was collected by then but isn't held any more (sign-in detail, which
    retention keeps for less time than the daily history, or anything older than the daily history keeps),
    rather than that it was never collected."""
    from .. import retention

    def held(collector: str) -> bool:
        run = snap.runs.get(collector)
        if run is None:  # collected by then, or not?
            return not conn.execute(
                "SELECT 1 FROM runs WHERE tenant_id = ? AND collector = ? AND status IN ('succeeded', 'partial')"
                " AND finished_at <= ? LIMIT 1",
                (report.tenant["id"], collector, snap.as_of),
            ).fetchone()
        return not detail_removed(conn, collector, run)

    gone = [c for c in collectors if not held(c)]
    if not gone:
        return
    notes = []
    for why, these in (
        ("the daily history doesn't go back that far", [c for c in gone if c not in retention.SIGNIN_COLLECTORS]),
        (
            "the retention policy keeps {} for less time than the daily history",
            [c for c in gone if c in retention.SIGNIN_COLLECTORS],
        ),
    ):
        if these:
            notes.append(
                f"{' and '.join(REGISTRY[c].title for c in these)} from that day {verb(len(these), 'is', 'are')} no "
                f"longer held: {why.format('it' if len(these) == 1 else 'them')}."
            )
    note = " ".join(notes)
    if report.unavailable or not report.sections:
        report.unavailable = note
    else:
        report.notice = f"{report.notice} {note}".strip()


def section_table(section: Section) -> Table:
    """A section as one CSV table. The flag column comes first and reads as the page does ("High"), so a
    spreadsheet is laid out like the report."""
    flagged = any(section.flags)
    rows = [
        ([(flag or "").capitalize()] if flagged else []) + [str(v) if isinstance(v, Link) else v for v in row]
        for row, flag in zip(section.rows, section.flags or [None] * len(section.rows), strict=False)
    ]
    return Table(section.title, ([section.flag_name] if flagged else []) + section.columns, rows)


def to_tables(report: DataReport) -> list[Table]:
    if not report.sections:
        return [Table("No data", ["Note"], [[report.unavailable or "Nothing to show."]])]
    return [section_table(s) for s in report.sections]


# Flag cell colours in XLSX (background, text), matching the severity colours on the page.
FLAG_FILLS = workbook.FLAG_FILLS


def xlsx_cover(report: DataReport, brand=None) -> workbook.Cover:
    """The Summary sheet of a detail report's workbook: what it is, for whom, and its headline figures. Every
    row (``rollups.all_rows``) covers many clients: the sheet counts them, as the rollups' sheets do, instead
    of naming a Microsoft 365 tenant."""
    clients = report.tenant["clients"] if "clients" in report.tenant.keys() else 0
    facts = [("Clients", clients, "")] if clients else []
    facts += [(t.label, t.value, t.foot) for t in report.tiles + report.highlights]
    facts += [(f"{p.heading}: {t.label}", t.value, t.foot) for p in report.joined for t in p.tiles + p.highlights]
    notes = [("Note", report.notice)] if report.notice else []
    notes += [("Not checked", note) for note in report.notes]
    for p in report.joined:
        said = [p.unavailable] if p.unavailable else [p.notice, *p.notes]
        notes += [(p.heading, note) for note in said if note]
    notes += [("Only about", report.following)] if report.following else []
    notes += [("Filtered view", line) for line in report.filtered]
    if report.unavailable:
        notes.append(("Not available", report.unavailable))
    done = [finished for _, finished in report.sources if finished]
    if done:
        last = datetime.fromisoformat(max(done).replace("Z", "+00:00"))
        notes.append(("Data collected", f"{last.day} {last:%b %Y, %H:%M} UTC"))
    return workbook.Cover(
        report.title,
        report.tenant.get("name", ""),
        report.generated_at,
        brand.display_name if brand else "",
        "" if clients else report.tenant.get("tenant_ref", ""),
        brand.accent if brand else "",
        report.summary,
        facts,
        notes,
    )


def to_xlsx(report: DataReport, brand=None) -> bytes:
    book = workbook.Book(brand.accent if brand else "")
    for section in report.sections or [Section("No data", ["Note"], rows=[[report.unavailable or "Nothing to show."]])]:
        links = {
            (i, j): v.safe_href
            for i, row in enumerate(section.rows)
            for j, v in enumerate(row)
            if isinstance(v, Link) and v.safe_href
        }
        rows = [[str(v) if isinstance(v, Link) else v for v in row] for row in section.rows]
        book.table(
            section.title,
            section.columns,
            rows,
            flags=section.flags,
            links=links,
            description=section.intro,
            flag_name=section.flag_name,
        )
    return book.save(xlsx_cover(report, brand))
