"""The jump box: press "/" (or Ctrl+K, ⌘K on a Mac), type a few letters and land on any client, report,
person, page or setting. ``GET /jump?q=`` answers the box's typeahead (``static/jump.js``,
``templates/_jump.html``) with JSON rows ranked for what was typed, each a link. ``GET /jump/recent`` answers the
empty box: the reports the person opened last (``recent.py``), and which of the other places this browser remembers
they can still open.

What it finds:

- a report for a client ("north mfa": MFA coverage at Northwind Traders), a client's own pages ("north
  users"), a report for the client whose page is open, and a report across every client;
- the MSP's custom reports and the person's own saved views, at a client named beside them or the client whose
  page is open, and saved views across every client;
- a report's PDF or workbook, when a word asks for a download ("north mfa pdf"; "contoso download" is the
  monthly review), for someone who may export it;
- clients, by name or domain;
- the main pages and the settings pages, by name or by what they hold ("prices", "logo", "retention");
- people, licences, phone numbers, groups, mailboxes, forwarding addresses, sites, sign-in addresses, apps, devices and
  domains (``web/search.py``), in every client the person sees, with their client's name beside theirs or without it;
- when nothing matches, the names spelt most like it, kept apart as "Did you mean".

``answers()`` is the one source of all this: the box shows the best few, and the search page
(``web/search_page.py``) the whole of it, grouped.

Everything comes from what this person may open: clients from ``visible_tenants``, each report and page
through ``can()`` and ``can_open()`` on that client, and people and things through ``search.py``'s
capability map, which decides what is looked at, not only what is shown. Nothing secret is indexed, and
a client id passed as the page's context is ignored unless it's one of theirs.

Ranking: what was typed is split into words. A client, report or page matches when every word matches a
word of its name (the whole word 3, the start of a word 2, inside a word 1; a keyword counts for three
quarters of that and a word of the description for half a point), with a point more when the first word
typed starts its name and half a point when the words cover the whole name. A plural finds the singular, and words that
only join the others ("for", "on") don't have to match. A report at a client matches
when the words split between the two, and ranks above either alone; so does a report for the client whose
page is open. People and things rank by where the typed text falls in the name, or as a report at a client does
when part of it names their client. Ties go to the kind of thing people
jump to most: a report at a client, then clients, pages and the index.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from flask import Blueprint, current_app, g, jsonify, request, url_for
from werkzeug.exceptions import HTTPException
from werkzeug.routing import RequestRedirect

from .. import standards, typed
from ..home import TODAY
from ..reports import library
from ..reports.registry import KEYWORDS
from ..typed import LINKING, fold, tokens_of, word_score, words_of
from . import home, my_work, recent, search, settings_pages
from .access import can, can_open, manages_groups, needs, visible_tenants
from .reports import _library_href, custom_reports, entry_capability, exists, hidden_reports, my_views

bp = Blueprint("jump", __name__)

__all__ = ["LINKING", "PAGES", "TABS", "Thing", "answers", "bp", "tokens_of", "word_score", "words_of"]

MAX_LENGTH = search.MAX_LENGTH
LIMIT = 10  # rows answered
INDEX_HITS = 6  # at most this many from the search index
INDEX_PER_TENANT = 3
SCAN_BUDGET = 0.25  # seconds spent scanning clients whose index isn't current (the search page scans them all)
PAIR_BONUS = 2  # a report at a client, when the words split between them
CONTEXT_BONUS = 1.5  # a report for the client whose page is open
HERE_BONUS = 0.25  # something from the search index, in the client whose page is open
FIRST_WORD_BONUS = 1  # the first word typed starts the name
WHOLE_NAME_BONUS = 0.5  # the words typed cover the whole name ("people": the People tab before People to look at first)
KEYWORD_WEIGHT = 0.75  # a keyword match counts for less than a word of the name
WEAK_SCORE = 0.5  # a word of the description

# Tie order between kinds of row (lower first).
ORDER = {"pair": 0, "download": 0, "client": 1, "across": 2, "report": 3, "page": 4, "setting": 5, "index": 6}

# What a row is, on the search page; any other kind is a report.
LABELS = {
    "client": "Client",
    "page": "Page",
    "setting": "Setting",
    "download": "Download",
    "design": "Custom report",
    "view": "Saved view",
}

# A word that asks for a download, and the files a report has: its endpoint by library kind and format.
FORMATS = {"pdf": "PDF", "xlsx": "Excel workbook"}
DOWNLOAD_WORDS = frozenset({"download", "downloads", "export", "file", *FORMATS})
DOWNLOADS = {
    "data": {"pdf": "reports.data_report_pdf", "xlsx": "reports.data_report_xlsx"},
    "review": {"pdf": "reports.tenant_report_pdf", "xlsx": "reports.tenant_report_xlsx"},
}


@dataclass(frozen=True)
class Thing:
    """Something with a name to match: the words of its name, keywords people type for it (a notch lower),
    and weak words (its description) that count for half a point at most."""

    name: tuple[str, ...]
    keywords: tuple[str, ...] = ()
    weak: tuple[str, ...] = ()

    @classmethod
    def of(cls, name: str, keywords: str = "", weak: str = "") -> Thing:
        words = words_of(name)
        extra = [w for w in words_of(keywords) if w not in words]
        return cls(tuple(words), tuple(extra), tuple(w for w in words_of(weak) if w not in words and w not in extra))

    def best(self, token: str) -> tuple[float, int | None]:
        """The best match for one token: its score, and which word of the name it matched (None: a keyword)."""
        score, at = 0.0, None
        for i, w in enumerate(self.name):
            s = word_score(token, w)
            if s > score:
                score, at = s, i
        for w in self.keywords:
            s = word_score(token, w) * KEYWORD_WEIGHT
            if s > score:
                score, at = s, None
        if not score and any(word_score(token, w) >= 2 for w in self.weak):
            score = WEAK_SCORE
        return score, at

    def matched(self, tokens: list[str]) -> set[str]:
        """The tokens that match somewhere in it."""
        return {t for t in tokens if self.best(t)[0]}

    def score(self, tokens: list[str]) -> float | None:
        """Every token must match. Their scores, a point when the first token starts the name, and half a point
        when the tokens between them cover every word of the name."""
        total, covered = 0.0, set()
        for t in tokens:
            s, at = self.best(t)
            if not s:
                return None
            total += s
            if at is not None:
                covered.add(at)
        if self.name and word_score(tokens[0], self.name[0]) >= 2:
            total += FIRST_WORD_BONUS
        if self.name and len(covered) == len(self.name):
            total += WHOLE_NAME_BONUS
        return total

    def slips(self, tokens: Iterable[str], seen: dict) -> int | None:
        """How many letters are out when every token is in the name or its keywords or almost one of them, or None.
        ``seen`` remembers how close each pair of words is for the rest of this search."""
        total = 0
        for t in tokens:
            if self.best(t)[0]:
                continue
            near = []
            for w in (*self.name, *self.keywords):
                if (t, w) not in seen:
                    seen[t, w] = typed.closeness(t, (w,))
                if seen[t, w] is not None:
                    near.append(seen[t, w])
            if not near:
                return None
            total += min(near)
        return total

    def names(self, tokens: Iterable[str], seen: dict) -> bool:
        """Whether its name alone is as close as that."""
        return Thing(self.name).slips(tokens, seen) == self.slips(tokens, seen)

    def split(self, other: Thing, tokens: list[str]) -> float | None:
        """Each token goes to whichever of the two matches it best; both must take at least one."""
        mine: list[str] = []
        theirs: list[str] = []
        for t in tokens:
            a, b = self.best(t)[0], other.best(t)[0]
            if not a and not b:
                return None
            (mine if a >= b else theirs).append(t)
        if not mine or not theirs:
            return None
        return (self.score(mine) or 0) + (other.score(theirs) or 0) + PAIR_BONUS


@dataclass
class Row:
    kind: str  # the icon and the tie order: client, report, across, page, setting, person, mailbox, ...
    title: str
    href: str
    where: str = ""  # the client, after the title: "MFA coverage · Northwind Traders"
    detail: str = ""  # "Report · Sign-in and MFA"
    score: float = 0
    order: int = 0
    label: str = ""  # what it is, when its kind doesn't say ("App registration")

    @property
    def what(self) -> str:
        """The search page's word for it, beside the title."""
        return self.label or LABELS.get(self.kind, "Report")

    @property
    def about(self) -> str:
        """The detail without that word, which the box has only there."""
        if not self.detail.startswith(self.what):
            return self.detail
        return self.detail.removeprefix(self.what).removeprefix("s").removeprefix(" · ").removeprefix(", ")

    def json(self) -> dict:
        return {"kind": self.kind, "title": self.title, "where": self.where, "detail": self.detail, "href": self.href}


# -- What there is to jump to -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Page:
    """A page of the portal: its endpoint, name, the words people might type for it, and its area."""

    endpoint: str
    title: str
    keywords: str = ""
    area: str = ""  # "Settings · Team"; empty for a main page
    shown: Callable[[], bool] | None = None  # beyond what the route itself needs

    @property
    def kind(self) -> str:
        return "setting" if self.area else "page"

    def row(self, score: float) -> Row:
        detail = f"Settings · {self.area}" if self.area else "Page"
        return Row(self.kind, self.title, url_for(self.endpoint), "", detail, score, ORDER[self.kind])

    def opens(self) -> bool:
        return can_open(self.endpoint) and (self.shown is None or self.shown())

    @property
    def thing(self) -> Thing:
        return Thing.of(self.title, self.keywords)

    def of(self, tokens: list[str]) -> list[str]:
        """The words to find it by: "settings" beside others only says that it's one ("backup settings")."""
        rest = [t for t in tokens if t not in ("setting", "settings")]
        return rest if self.area and rest else tokens


PAGES: tuple[Page, ...] = (
    Page(
        "home.today",
        "Today",
        "home what needs attention technicians",
        shown=lambda: TODAY in home.open_to(g.user),
    ),
    Page("home.helpdesk", "Helpdesk", "home look up someone caller calling first line"),
    Page(
        "home.clients",
        "Costs by client",
        "renewals and costs accounts home account managers licence waste money approvals month-end",
    ),
    Page(
        "my_work.index", "My work", "handed to me tasks jobs to do list assigned", shown=lambda: my_work.open_to(g.user)
    ),
    Page("my_work.team", "Work by person", "team tasks jobs assigned workload cover holiday sick who has what"),
    Page("tenants.dashboard", "Clients", "all clients list dashboard"),
    Page("reports.overview", "Reports", "library all reports catalogue saved views"),
    Page("across.changes", "What changed", "across all clients month history differences"),
    Page("across.checks", "Checks", "matrix every check every client"),
    Page(
        "change_plan.index",
        "Microsoft's changes",
        "plan 2027 deadlines retirement retiring switching off deprecated end of support client note",
    ),
    Page(
        "across.standard_page",
        "Our standard",
        "promised service level baseline sla below slipped every client",
        shown=lambda: manages_groups() or standards.any_kept(g.db),  # as the report picker has it
    ),
    Page("across.one_app_page", "One app, every client", "find application app id which clients have breach supplier"),
    Page("across.over_time_page", "Over time", "trend history month by month all clients"),
    Page("across.our_work_page", "Our work this quarter", "done fixed quarterly summary what we did"),
    Page("across.baseline_page", "Microsoft's security baseline", "baseline security mode recommended every client"),
    Page("across.backups_page", "Backup products", "which clients have a backup connected none missing every client"),
    Page("upcoming.index", "Coming up", "renewals expiring due dates calendar secrets certificates"),
    Page("email.overview", "Email reports", "schedules digests plans delivery sent"),
    Page("reporting.index", "Reviews", "month-end monthly queue approve commentary report plans"),
    Page("projects.index", "Projects", "recommended proposals quick fixes"),
    Page(
        "renewals.index",
        "Renewals to prepare",
        "renew subscriptions licences quantity how many cost expiring term annual approve",
    ),
    Page("seats.index", "Seats to bill", "billing count people users computers agreed contract invoice per user"),
    Page(
        "bills.index",
        "Distributors' bills",
        "reseller invoice csp pax8 giacom ingram reconcile licences paid for cost upload compare",
    ),
    Page(
        "auth.account",
        "My account",
        "personal settings api tokens home page password appearance theme dark light two-step sign-in",
    ),
    Page("settings.index", "Settings", "directory every setting preferences options configuration"),
    *(Page(s.endpoint, s.title, s.keywords, s.area, s.shown) for s in settings_pages.SETTINGS),
)


@dataclass(frozen=True)
class Tab:
    """A client's own page (a tab, or a page under one), opened for a client named in the query."""

    endpoint: str
    title: str
    keywords: str = ""
    kind: str = "page"


TABS: tuple[Tab, ...] = (
    Tab("tenants.tenant", "Overview", "dashboard summary home open"),
    Tab("reports.data_index", "Reports", "all reports detail data", "report"),
    Tab("people.people", "People", "users accounts person directory"),
    Tab("email.tenant_emails", "Emails", "emailed reports schedules contacts report history"),
    Tab("tenants.collection", "Collection", "runs collect now refresh data sources settings"),
    Tab("tenant_admin.manage", "Settings", "manage connection consent pause archive"),
    Tab(
        "client_overrides.page",
        "Defaults and overrides",
        "settings for this client only exceptions retention alerts margin contact tickets laptop phone numbers",
    ),
    Tab(
        "standard_answers.client",
        "Standard answers",
        "insurance supplier form questions questionnaire backups answers for this client only",
    ),
    Tab("projects.tenant", "Projects", "quick fixes recommended proposal"),
    Tab("renewals.client", "Renewals to prepare", "renew subscriptions licences quantity how many cost term approve"),
    Tab(
        "year_plan.client",
        "Year plan",
        "budget next year quarters costs roadmap laptops projects spend forecast review",
    ),
    Tab("seats.client", "Seats to bill", "billing count people users computers agreed contract invoice per user"),
    Tab("history.activity", "Activity history", "sign-ins audit log kept"),
)


@dataclass(frozen=True)
class Report:
    """A report from the library, with its words and where it opens."""

    entry: library.Entry
    thing: Thing
    kind: str  # the row's icon: report, findings, changes, review, evidence

    def opens(self, tenant_id: int | None, hidden: frozenset[str]) -> bool:
        if self.entry.kind == "data" and self.entry.key in hidden:
            return False
        return can(entry_capability(self.entry), tenant_id)

    def href(self, tenant_id: int | None) -> str:
        return _library_href(self.entry, tenant_id)

    @property
    def detail(self) -> str:
        return "Report · " + self.entry.area if self.entry.kind == "data" else self.entry.area

    def row(self, tenant, score: float, order: int) -> Row:
        """The report at this client, or across every client (None)."""
        if tenant is None:
            detail = "One row per client" if self.entry.kind == "data" else self.detail
            return Row("across", self.entry.title, self.href(None), "All clients", detail, score, order)
        return Row(self.kind, self.entry.title, self.href(tenant["id"]), tenant["name"], self.detail, score, order)

    def download(self, tenant, fmt: str, score: float) -> Row:
        """The report's file for this client, in one of ``FORMATS``."""
        data = self.entry.kind == "data"
        args = {"tenant_id": tenant["id"], "key": self.entry.key} if data else {"tenant_id": tenant["id"]}
        title = f"Download {self.entry.title}" if data else f"Download the {self.entry.title.lower()}"
        href = url_for(DOWNLOADS[self.entry.kind][fmt], **args)
        detail = f"{FORMATS[fmt]} · {self.entry.area}"
        return Row("download", title, href, tenant["name"], detail, score, ORDER["download"])


def reports() -> list[Report]:
    """Every report in the library, with the words people type for it (its title and keywords; its
    description counts for less). One shown on another report's page is found by its own, and opens at its place on
    that page."""
    extra = {key: words for key, _title, _desc, _kind, words in library.SUMMARIES}
    out = []
    for area in library.catalogue(parts=True):
        for e in area.entries:
            keywords = KEYWORDS.get(e.key, "") if e.kind == "data" else extra.get(e.key, "")
            kind = "report" if e.kind == "data" else e.kind
            out.append(Report(e, Thing.of(e.title, keywords, weak=e.description), kind))
    return out


@dataclass
class Found:
    """Everything a search answers, for the box and the search page alike."""

    rows: list[Row] = field(default_factory=list)  # clients, reports, pages, settings and downloads, best first
    groups: list[search.Group] = field(default_factory=list)  # people and things in each client
    things: list[Row] = field(default_factory=list)  # the same people and things as rows, best first
    close: list[Row] = field(default_factory=list)  # "Did you mean": only when nothing above matched
    instead: str = ""  # the search respelt as the first of those, to see all it would find
    downloads: bool = False  # a file was asked for ("north mfa pdf"): the rows are only files
    truncated: bool = False  # there are more people and things than were looked for
    partial: bool = False  # some clients weren't scanned (their index isn't current and time ran out)

    def best(self) -> list[Row]:
        """What the box shows. Files asked for come alone."""
        return sorted(self.rows if self.downloads and self.rows else self.rows + self.things, key=_rank)[:LIMIT]


def _client_row(t, score: float) -> Row:
    state = " · Paused" if not t["enabled"] else ""
    return Row(
        "client",
        t["name"],
        url_for("tenants.tenant", tenant_id=t["id"]),
        detail=f"Client · {t['tenant_ref']}{state}",
        score=score,
        order=ORDER["client"],
    )


def answers(conn, tenants: list, q: str, here=None, quick: bool = False) -> Found:
    """What ``q`` finds over the clients the person sees (``here`` is the client whose page is open, or None). The
    search page shows all of it; the box (``quick``) stops at the first people and things it can show, and doesn't
    wait long for clients whose index is behind."""
    tokens = tokens_of(q)
    found = Found()
    if not tokens:
        return found
    found.downloads = _places(conn, tenants, tokens, found.rows, here)
    # A page's own name typed whole, "our standard", has lost its joining word by now, and must still find that page.
    whole = fold(q).split()
    if whole != tokens:
        for row in found.rows:
            if row.kind in ("page", "setting") and fold(row.title).split() == whole:
                row.score += FIRST_WORD_BONUS + WHOLE_NAME_BONUS
    found.rows.sort(key=_rank)
    if len(q) < search.MIN_LENGTH or (quick and found.downloads and found.rows):
        return found
    look = search.Lookup(conn, tenants, q, can)
    if quick:
        things = search.look_in(look, INDEX_PER_TENANT, INDEX_HITS, SCAN_BUDGET, here)
    else:
        things = search.look_in(look, first=here)
    found.groups, found.truncated, found.partial = things.groups, things.truncated, things.partial
    for group in things.groups:
        at_home = here is not None and group.tenant["id"] == here["id"]
        found.things += [_thing_row(group.tenant, h, _hit_score(h, look, group, at_home)) for h in group.hits]
    found.things.sort(key=_rank)
    if not (found.rows or found.things or found.partial or found.downloads):
        found.close = _close(look, tenants, tokens, here)
        found.instead = _respelt(tokens, found.close[0]) if found.close else ""
    return found


def _close(look: search.Lookup, tenants: list, tokens: list[str], here) -> list[Row]:
    """Names spelt almost like what was typed, the closest first: clients, reports (at a client named beside them too),
    pages, settings, people and things, each only if this person may open it."""
    out: list[Row] = []

    def offer(row: Row, slips: int, named: bool = True) -> None:
        """``named``: the words are in its name, not only among what people type for it, so it comes first."""
        row.score = 0.5 * named - slips
        out.append(row)

    seen: dict = {}
    clients = [(t, _client_thing(t)) for t in tenants]
    for t, thing in clients:
        if (slips := thing.slips(tokens, seen)) is not None:
            offer(_client_row(t, 0), slips)
    beside: dict[tuple[str, ...], list] = {}  # the words left for a report -> [(client, letters out in its name)]
    for t, thing in clients:
        near = {tok: thing.slips([tok], seen) for tok in tokens}
        rest = tuple(tok for tok in tokens if near[tok] is None)
        if 0 < len(rest) < len(tokens):
            beside.setdefault(rest, []).append((t, sum(slips or 0 for slips in near.values())))
    across, nowhere = can("clients.compare"), hidden_reports()
    at = {t["id"] for named in beside.values() for t, _ in named} | ({here["id"]} if here is not None else set())
    hidden = {tid: hidden_reports(tid) for tid in at}
    for report in reports():
        for rest, named in beside.items():
            if (more := report.thing.slips(rest, seen)) is None:
                continue
            for t, slips in named:
                if report.opens(t["id"], hidden[t["id"]]):
                    offer(report.row(t, 0, ORDER["pair"]), slips + more, report.thing.names(rest, seen))
        slips = report.thing.slips(tokens, seen)
        if slips is None:
            continue
        named = report.thing.names(tokens, seen)
        if here is not None and report.opens(here["id"], hidden[here["id"]]):
            offer(report.row(here, 0, ORDER["pair"]), slips, named)
        elif here is None and across and report.opens(None, nowhere):
            offer(report.row(None, 0, ORDER["across"]), slips, named)
    for page in PAGES:
        thing, words = page.thing, page.of(tokens)
        if (slips := thing.slips(words, seen)) is not None and page.opens():
            offer(page.row(0), slips, thing.names(words, seen))
    for t, hit, slips in search.near(look):
        offer(_thing_row(t, hit, 0), slips)
    return sorted(out, key=_rank)[: search.NEAR]


def _respelt(tokens: list[str], row: Row) -> str:
    """What was typed with each word as the suggestion spells it, or "" when one isn't in its name or client's."""
    words, out = words_of(f"{row.title} {row.where}"), []
    for t in tokens:
        near = [(slips, w) for w in words if (slips := typed.closeness(t, (w,))) is not None]
        if not near:
            return ""
        slips, word = min(near)
        out.append(word if slips else t)
    return " ".join(out)


def _client_thing(t) -> Thing:
    return Thing.of(f"{t['name']} {t['tenant_ref']}")


def _places(conn, tenants: list, tokens: list[str], rows: list[Row], here=None) -> bool:
    """Adds the clients, reports, pages and settings that match to ``rows``. True when a file was asked for: the
    rows are then only the ones to download, if there are any."""
    hidden: dict[int, frozenset[str]] = {}

    def hidden_on(tid: int) -> frozenset[str]:
        if tid not in hidden:
            hidden[tid] = hidden_reports(tid)
        return hidden[tid]

    clients = [(t, _client_thing(t)) for t in tenants]
    named = [(t, thing) for t, thing in clients if any(thing.best(tok)[0] for tok in tokens)]
    matched = {t["id"]: thing.matched(tokens) for t, thing in named}

    def beside(thing: Thing) -> list[tuple]:
        """(client, score) for the thing at each client named beside it, passing over those that leave a word out."""
        theirs = thing.matched(tokens)
        at = [(t, c) for t, c in named if len(theirs | matched[t["id"]]) == len(set(tokens))] if theirs else []
        return [(t, score) for t, client in at if (score := client.split(thing, tokens)) is not None]

    downloads = _downloads(tokens, named, here, hidden_on)
    if downloads is not None:  # a file was asked for: nothing else
        rows.extend(downloads)
        return True
    for t, thing in named:
        score = thing.score(tokens)
        if score is not None:
            rows.append(_client_row(t, score))

    across = can("clients.compare")
    nowhere = hidden_reports()
    for report in reports():
        for t, score in beside(report.thing):  # the report at a client named beside it
            if report.opens(t["id"], hidden_on(t["id"])):
                rows.append(report.row(t, score, ORDER["pair"]))
        score = report.thing.score(tokens)
        if score is None:
            continue
        if here is not None and report.opens(here["id"], hidden_on(here["id"])):  # at the client whose page is open
            rows.append(report.row(here, score + CONTEXT_BONUS, ORDER["pair"]))
        if across and report.opens(None, nowhere):
            rows.append(report.row(None, score, ORDER["across"]))
        elif not across and here is None:  # someone limited to a few clients: the report on each of them
            rows.extend(
                report.row(t, score, ORDER["report"]) for t in tenants[:5] if report.opens(t["id"], hidden_on(t["id"]))
            )
    _own(tokens, named, here, across, rows)
    for tab in TABS:
        for t, score in beside(Thing.of(tab.title, tab.keywords)):
            if can_open(tab.endpoint, tenant_id=t["id"]):
                href = url_for(tab.endpoint, tenant_id=t["id"])
                rows.append(Row(tab.kind, tab.title, href, t["name"], "Page", score, ORDER["pair"]))
    for page in PAGES:
        score = page.thing.score(page.of(tokens))
        if score is not None and page.opens():
            rows.append(page.row(score))
    return False


OWN_CLIENTS = 5  # custom reports and saved views are looked up for at most this many clients named


def _own(tokens: list[str], named: list, here, across: bool, rows: list[Row]) -> None:
    """The MSP's custom reports and the person's saved views (``reports.custom_reports``, ``my_views``, which
    already leave out what they can't open), at a client named beside them or the client whose page is open,
    and saved views across every client for someone who compares clients."""
    clients = {t["id"]: (t, thing) for t, thing in named[:OWN_CLIENTS]}
    if here is not None:
        clients.setdefault(here["id"], (here, None))
    for tid, (t, client_thing) in clients.items():
        things = [
            ("design", c["name"], c["href"], "Custom report", Thing.of(c["name"], "custom report", c["description"]))
            for c in custom_reports(tid)
            if c["href"]
        ]
        things += [_view(v) for v in my_views(tid)]
        for kind, title, href, detail, thing in things:
            scores = [client_thing.split(thing, tokens) if client_thing is not None else None]
            if here is not None and tid == here["id"] and (alone := thing.score(tokens)) is not None:
                scores.append(alone + CONTEXT_BONUS)
            score = max((s for s in scores if s is not None), default=None)
            if score is not None:
                rows.append(Row(kind, title, href, t["name"], detail, score, ORDER["pair"]))
    if across and here is None:
        for kind, title, href, detail, thing in map(_view, my_views(None)):
            score = thing.score(tokens)
            if score is not None:
                rows.append(Row(kind, title, href, "All clients", detail, score, ORDER["across"]))


def _view(v: dict) -> tuple:
    return "view", v["name"], v["href"], f"Saved view · {v['report']}", Thing.of(v["name"], f"saved view {v['report']}")


def _rank(r: Row) -> tuple:
    return -r.score, r.order, r.title.lower(), r.where.lower()


def _downloads(tokens: list[str], named: list, here, hidden_on) -> list[Row] | None:
    """When a word typed asks for a file ("north mfa pdf", "contoso xlsx"): the report named, for the client
    named beside it or the client whose page is open, in the formats asked for (both for "download"), for
    someone who may export it. With no report named, the client's monthly review. None when no file was
    asked for."""
    asked = [t for t in tokens if t in DOWNLOAD_WORDS]
    if not asked:
        return None
    rest = [t for t in tokens if t not in DOWNLOAD_WORDS]
    formats = [f for f in FORMATS if f in asked] or list(FORMATS)
    rows: list[Row] = []

    def add(report: Report, t, score: float) -> None:
        if report.opens(t["id"], hidden_on(t["id"])) and can("export", t["id"]):
            rows.extend(report.download(t, fmt, score + len(asked) * 3) for fmt in formats)

    files = [r for r in reports() if r.entry.kind in DOWNLOADS]
    for report in files:
        for t, thing in named:
            score = thing.split(report.thing, rest) if rest else None
            if score is not None:
                add(report, t, score)
        score = report.thing.score(rest) if rest and here is not None else None
        if score is not None:
            add(report, here, score + CONTEXT_BONUS)
    if not rows:  # no report named: the client's monthly review
        review = next((r for r in files if r.entry.kind == "review"), None)
        at = [(t, thing.score(rest)) for t, thing in named] if rest else [(here, CONTEXT_BONUS)] if here else []
        for t, score in at:
            if review is not None and score is not None:
                add(review, t, score)
    return rows


# What a search-index hit of each label is drawn as.
INDEX_KINDS = {
    "Person": "person",
    "Licence": "licence",
    "Phone number": "phone",
    "Group": "group",
    "Mailbox": "mailbox",
    "Forwarding": "mailbox",
    "Inbox rule": "mailbox",
    "Site": "site",
    "Sign-in address": "signin",
    "Failed sign-ins": "signin",
    "Risky sign-in": "signin",
    "App": "app",
    "App registration": "app",
    "Device": "device",
    "Domain": "domain",
}


def _hit_score(hit: search.Hit, look: search.Lookup, group: search.Group, here: bool = False) -> float:
    title, q = typed.fold(hit.title), look.ask.phrase
    bonus = HERE_BONUS if here else 0
    if hit.label == "Licence" and len(look.tokens) > 1 and (named := Thing.of(title).score(list(look.tokens))):
        # "business premium" names a licence, so it counts as a report's name does, not as a report's keywords do.
        return named + (CONTEXT_BONUS if here else 0)
    if hit.label == "Phone number":  # only found when one was typed
        return 3.5 + bonus
    if len(group.tokens) < len(look.tokens):  # the rest name its client ("alfie marrowfield"), as a report's would
        words = words_of(title)
        return PAIR_BONUS + sum(max((word_score(t, w) for w in words), default=0) or 1 for t in group.tokens) + bonus
    if title.startswith(q):
        return 3.5 + bonus
    if f" {q}" in title or any(w.startswith(q) for w in words_of(title)):  # "business premium", "e5"
        return 2.5 + bonus
    return 1.5 + bonus


def _thing_row(tenant, hit: search.Hit, score: float) -> Row:
    detail = ", ".join(w for w in (hit.label, hit.detail) if w)
    kind = INDEX_KINDS.get(hit.label, "person")
    return Row(kind, hit.title, hit.href, tenant["name"], detail, score, ORDER["index"], hit.label)


@bp.get("/jump")
@needs(kind="staff")
def index():
    """The jump box's rows for ``q``, as JSON. ``tenant`` names the client whose page is open."""
    q = request.args.get("q", "").strip()[:MAX_LENGTH]
    tenants = visible_tenants(g.db, g.user)
    wanted = request.args.get("tenant", type=int)
    here = next((t for t in tenants if t["id"] == wanted), None)  # a client they don't see is no context
    found = answers(g.db, tenants, q, here, quick=True)
    more = url_for("search.index", q=q) if q and len(q) >= search.MIN_LENGTH and can("clients.compare") else None
    return jsonify(
        q=q,
        rows=[r.json() for r in found.best()],
        close=[r.json() for r in found.close],
        more=more,
        partial=found.partial,
    )


MAX_PLACES = 12  # remembered places looked at (static/jump.js keeps as many)


def _place(href: str, clients: dict[int, str]) -> dict | None:
    """A place this browser remembers, with today's name of the client it's about, or None when it doesn't open for
    this person any more. A report the portal remembers itself (``recent.py``) is left out here, unless the link
    carries a view of its own (a saved view, the row a search found)."""
    parts = urlsplit(href)
    if parts.scheme or parts.netloc or not parts.path.startswith("/"):
        return None
    try:
        endpoint, values = current_app.url_map.bind("").match(unquote(parts.path), method="GET")
    except (HTTPException, RequestRedirect):
        return None
    tenant_id = values.get("tenant_id")
    if (tenant_id is not None and tenant_id not in clients) or not can_open(href):
        return None
    if endpoint.startswith("reports.data_report") and not exists(values["key"], tenant_id):
        return None
    if endpoint in recent.PAGES and not parts.query and recent.keeps():
        return None
    return {"href": href, "client": clients.get(tenant_id, "")}


@bp.get("/jump/recent")
@needs(kind="staff")
def recently():
    """What the empty box shows, as JSON: ``rows``, the reports the person opened last but the one they're on
    (``at``), and ``places``, those of the links in ``open`` (kept by this browser: clients, people, pages) they
    can still open."""
    rows = []
    for r in recent.everywhere(current=recent.page_of(request.args.get("at", ""))):
        kind = "report" if r.kind == "data" else r.kind
        detail = {"data": "Report · ", "specific": "Report library · "}.get(r.kind, "") + r.area
        rows.append(Row(kind if r.client else "across", r.title, r.href, r.where, detail))
    clients = {t["id"]: t["name"] for t in visible_tenants(g.db, g.user)}
    places = [_place(href, clients) for href in request.args.getlist("open")[:MAX_PLACES]]
    return jsonify(rows=[r.json() for r in rows], places=[p for p in places if p])
