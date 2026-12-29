"""The detailed reports behind the ones the Reports page lists (``reports/specific``): each group's, by topic, and each
one's own page.

They're found from the Reports page (``all_reports.py``), by its one search or from a group of reports. A group's page
lists its families, a line each; a report's own page has the rest of its family as buttons; and the same report opens
across every client. Everything a list links to is a report this person opens at that client: what a detailed report
needs is what the report its rows are from needs, and it isn't there where that one isn't.

These were the report library until 2.32, a list of its own at ``/library``, so that's still their address.

For staff only. What a client's own people see is chosen a detail report at a time (``client_portal``).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cache, wraps
from urllib.parse import parse_qsl, urlencode

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

from .. import delivery
from ..db import audit, transaction, utcnow
from ..reports import answers, branding, data_reports, kept_rows, library, month_changes, tables, unsure, views
from ..reports.specific import (
    CATEGORIES,
    ENTRIES,
    RETIRED,
    Category,
    Entry,
    Family,
    Topic,
    across,
    counts,
    current,
)
from ..reports.specific.judge import as_report, judge, opening
from ..reports.specific.said import flagged, said, said_across, urgent
from ..snapshot import TenantSnapshot
from ..text import plural
from . import as_of, recent, row_details, row_extras, saved_views
from .access import (
    can,
    is_staff,
    need_also,
    needs,
    opens_on,
    report_capabilities,
    require,
    safe_next,
    tenant_or_404,
    visible_tenants,
)
from .groups import group_aware, scope, scoped_tenants
from .printing import file_response, pdf_response
from .reports import report_groups, rows_there

bp = Blueprint("specific", __name__)


def section_icon(key: str) -> str:
    """The icon of a group of reports: its category's, which has the same key and name."""
    return next((c.icon for c in CATEGORIES if c.key == key), "")


PIN = recent.SPECIFIC  # before the entry's key, among a person's favourites (favourites.py)
MAX_PINS = 40
CHIPS = 5  # variations a list names beside a family


# -- What this person opens ----------------------------------------------------------------------


def opened(tenant_id: int | None) -> list[Entry]:
    """Every entry this person opens at a client (None: at some client). The one place that decides it for a list, a
    count or a link; ``_entry_or_404`` with ``by_entry`` does for a page or a file."""
    if (known := g.setdefault("specific_opened", {}).get(tenant_id)) is None:
        there = {k for k in {e.report for e in ENTRIES.values()} if rows_there(k, tenant_id)}
        opens = cache(lambda needs: all(can(c, tenant_id) for c in needs))
        known = g.specific_opened[tenant_id] = [
            e
            for e in ENTRIES.values()
            if e.report in there and opens(by_entry(e.key)) and (is_staff() or not e.staff_only)
        ]
    return known


def by_entry(key: str, **_) -> tuple[str, ...]:
    """``needs(also=by_entry)``: what the report an entry's rows are from needs, and what it needs itself."""
    entry = ENTRIES.get(current(key))
    return tuple(dict.fromkeys((*report_capabilities(entry.report), *entry.needs))) if entry else ()


def _entry_or_404(key: str, tenant_id: int | None = None) -> Entry:
    entry = ENTRIES.get(key)
    if entry is None or not rows_there(entry.report, tenant_id) or (entry.staff_only and not is_staff()):
        abort(404)
    return entry


def retired_href(key: str, tenant_id: int | None) -> str:
    """Where a report that was folded into another opens: that one, with the filter that shows the same rows."""
    old = RETIRED[key]
    return f"{href(ENTRIES[old.into], tenant_id)}?{old.query}"


def follows_retired(view):
    """For a page or a file: an old address goes on to the report that has its rows now, keeping what else was asked.
    It sends on only somebody who could open that one, which asks again when it opens."""

    @wraps(view)
    def on(key: str, **values):
        if (old := RETIRED.get(key)) is None:
            return view(key=key, **values)
        tenant = tenant_or_404(values["tenant_id"])["id"] if "tenant_id" in values else None
        _entry_or_404(old.into, tenant)
        require(*by_entry(key), tenant_id=tenant)
        asked = list(request.args.items(multi=True))
        said = {name for name, _ in asked}
        asked += [(n, v) for n, v in parse_qsl(old.query) if n not in ("sort", "top", "count") or n not in said]
        return redirect(f"{url_for(request.endpoint, key=old.into, **values)}?{urlencode(asked)}")

    return on


def _record(entry: Entry, tenant, how: str) -> None:
    """Write that somebody opened one of the reports that say so (``registry.source``'s ``recorded``), before any of it
    is shown: an error here is an error page. It says which and with what filters, which names whoever they looked for,
    and never what was in it. The same thing again within the hour adds nothing."""
    if not entry.recorded:
        return
    asked = views.View.parse(request.args)
    on = f", as on {day}" if (day := request.args.get("on", "")[:10]) else ""
    said = f"{how} {entry.title}{on}" + (f": {words}" if (words := "; ".join(views.filter_words(asked))) else "")
    since = (datetime.now(UTC) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    seen = g.db.execute(
        "SELECT 1 FROM audit_log WHERE action = 'library_opened' AND username = ? AND tenant_id = ? AND detail = ?"
        " AND ts >= ?",
        (g.user["username"], tenant["id"], said, since),
    ).fetchone()
    if seen is None:
        audit(g.db, g.user["username"], "library_opened", tenant["id"], said)


def href(entry: Entry, tenant_id: int | None) -> str:
    if tenant_id is None:
        return url_for("specific.everywhere", key=entry.key)
    return url_for("specific.report", tenant_id=tenant_id, key=entry.key)


# -- Lists ---------------------------------------------------------------------------------------


@dataclass
class Chip:
    """A report as a list shows it: its name, where it opens and how many rows it has there."""

    entry: Entry
    name: str
    href: str
    n: int | None = None  # None: not known, or not yet
    why: str = ""  # why it can't be told here
    urgent: int = 0  # of its rows, how many need somebody

    @property
    def unread(self) -> bool:
        """Whether that's because Microsoft didn't answer, rather than something the client doesn't have."""
        return bool(self.why and (self.why.startswith(data_reports.NOT_CHECKED) or unsure.MISSING.search(self.why)))

    @property
    def worth_a_look(self) -> bool:
        """A question whose answer is mostly things to deal with: not a whole table that has some in it."""
        return self.entry.view.fewer_rows and 2 * self.urgent >= (self.n or 1)

    title: str = ""


@dataclass
class Line:
    """A family on one line: the report its name opens, and some of the others."""

    family: Family
    lead: Chip
    whole: bool  # its name opens the family's whole table, so it has the number, and isn't among the buttons
    chips: list[Chip] = field(default_factory=list)
    more: int = 0


class Lists:
    """The numbers for one page's lists, at one client or over all of them."""

    def __init__(self, tenant, tenants):
        self.tenant, self.tenants = tenant, tenants
        self.tenant_id = tenant["id"] if tenant else None
        self.found: dict = {}

    def count(self, entries) -> None:
        reports = list(dict.fromkeys(e.report for e in entries))
        if self.tenant:
            self.found = counts.for_client(g.db, self.tenant, reports, opens_on(self.tenant_id))
        else:
            self.found = counts.across(g.db, self.tenants, reports, opens_on)

    def chip(self, entry: Entry, name: str = "") -> Chip:
        out = Chip(entry, name or entry.label, href(entry, self.tenant_id), title=entry.title)
        found = self.found.get(entry.key)
        if found is None:
            return out
        out.urgent = found.urgent
        if self.tenant:
            out.n, out.why = (found.n if found.known else None), found.problem
        else:
            out.n = found.n if found.n or not found.untold else None
            if found.n:
                out.title = f"{entry.title}: {found.n:,} at {plural(found.clients, 'client')}"
            if found.untold:
                out.title += f". Can't be told at {plural(found.untold, 'client')}"
        return out

    def line(self, entries: list[Entry], lead: Entry | None = None, name: str = "") -> Line:
        """``entries`` are those of the family to show; ``lead`` the one its name opens."""
        whole = lead is not None or not entries[0].view.fewer_rows
        lead = lead or entries[0]
        chips = [self.chip(e) for e in entries if e is not lead or not whole]
        # Those with something to show come first in what's named, and it stays in the family's own order.
        picked = sorted(chips, key=lambda c: (not c.n, bool(c.why)))[:CHIPS]
        shown = [c for c in chips if c in picked]
        return Line(lead.family, self.chip(lead, name or lead.family.title), whole, shown, len(chips) - len(shown))


WORTH = 5  # reports the front page points at
WORTH_EACH = 1  # and at most this many from one category, so one bad table doesn't fill the list


def worth_a_look(lists: Lists, entries: list[Entry]) -> list[Chip]:
    """The detailed reports with the most to deal with."""
    chips = [c for e in entries if (c := lists.chip(e, e.title)).worth_a_look]
    picked: list[Chip] = []
    for c in sorted(chips, key=lambda c: -c.urgent):
        if sum(p.entry.category is c.entry.category for p in picked) < WORTH_EACH:
            picked.append(c)
    return picked[:WORTH]


LAST_CLIENT = "library_client"  # whose reports the Reports page had last, "" for everybody's


@dataclass
class Whose:
    """Whose reports the page is about."""

    tenant: object | None  # one client, or None for all of them
    tenants: list
    compares: bool  # they look across clients

    @property
    def id(self) -> int | None:
        return self.tenant["id"] if self.tenant else None


def whose() -> Whose:
    """The client asked for (``?tenant=``), else the one the page had last, else all of them. Somebody who doesn't look
    across clients always has one."""
    tenants = visible_tenants(g.db, g.user)
    compares = is_staff() and can("clients.compare") and len(tenants) > 1
    if (asked := request.args.get("tenant")) is not None:
        session[LAST_CLIENT] = asked[:20]
    else:
        asked = session.get(LAST_CLIENT, "")
    tenant = next((t for t in tenants if str(t["id"]) == asked), None)
    if tenant is None and not compares:
        tenant = tenants[0] if tenants else None
    return Whose(tenant, tenants, compares)


def favourites(tenant_id: int | None) -> list[library.Entry]:
    """The detailed reports among this person's favourites that they open here, listed as the others are."""
    there = {e.key: e for e in opened(tenant_id)}
    out = []
    for key in dict.fromkeys(_pins()):
        if (entry := there.get(current(key))) is None:
            continue
        old = RETIRED.get(key)
        title, page = (old.title, retired_href(key, tenant_id)) if old else (entry.title, href(entry, tenant_id))
        found = library.search_text(title, entry.words, entry.about)
        out.append(library.Entry(PIN + key, title, entry.about, "", "specific", search=found, href=page))
    return out


@bp.get("/library")
@needs(kind="staff")
def index():
    """Where the report library was: the Reports page, with the same search."""
    if request.args.get("in") in {c.key for c in CATEGORIES} and not request.args.get("q"):
        return redirect(url_for("specific.category_page", key=request.args["in"], tenant=request.args.get("tenant")))
    kept = {k: v for k, v in request.args.items() if k in ("q", "in", "tenant", "all")}
    return redirect(url_for("reports.overview", **kept))


@bp.get("/library/for/<key>")
@needs(kind="staff")
def job_page(key: str):
    """Where the library's lists for a piece of work were."""
    return redirect(url_for("reports.doing", key=key, tenant=request.args.get("tenant")))


def result(lists: Lists, entries: list[Entry]) -> Line:
    """What a search found in one family: the best of it by its full title, and the others that match."""
    best, *_ = entries
    order = {e.key: n for n, e in enumerate(best.family.entries)}
    return lists.line(sorted(entries, key=lambda e: order[e.key]), best, best.title)


def shelves(entries: list[Entry]) -> list[Category]:
    """The categories where any of these is listed."""
    return list({id(t.category): t.category for e in entries for t in e.topics}.values())


def categories(entries: list[Entry]) -> list[tuple[Category, int, list[Topic]]]:
    """The categories with something in them for this person, how many reports each lists and in which topics. One
    that's listed in two is counted in both, and once in the library's total."""
    here: dict[int, set[str]] = {}
    for e in entries:
        for t in e.topics:
            here.setdefault(id(t), set()).add(e.key)
    out = []
    for c in CATEGORIES:
        if topics := [t for t in c.topics if id(t) in here]:
            out.append((c, len(set().union(*(here[id(t)] for t in topics))), topics))
    return out


def _by_family(entries: Iterable[Entry]) -> list[list[Entry]]:
    found: dict[int, list[Entry]] = {}
    for e in entries:
        found.setdefault(id(e.family), []).append(e)
    return list(found.values())


@bp.get("/library/<key>")
@needs(kind="staff")
@group_aware
def category_page(key: str):
    """One category: its topics, and a line for each family. Those that can't be answered for the client are kept
    apart, with the reason, so the rest is what there is to look at."""
    here = next((c for c in CATEGORIES if c.key == key), None)
    if here is None:
        abort(404)
    at = whose()
    lists = Lists(at.tenant, scoped_tenants())
    there = opened(lists.tenant_id)
    entries = [e for e in there if any(t.category is here for t in e.topics)]
    if not entries:
        abort(404)
    lists.count(entries)
    topics, aside = [], {}
    for topic in here.topics:
        lines = []
        for family in _by_family([e for e in entries if e.topic is topic]):
            line = lists.line(family)
            if all(c.why for c in (line.lead, *line.chips)) and not line.more:
                aside.setdefault(line.lead.why, []).append(line)
            else:
                lines.append(line)
        # What's kept under another topic goes by its full name, together, after the topic's own.
        others = [lists.chip(e, e.title) for e in entries if e.topic is not topic and topic in e.topics]
        others = sorted((c for c in others if not c.why), key=lambda c: (not c.worth_a_look, not c.n))
        if lines or others:
            topics.append((topic, lines, others))
    return render_template(
        "specific_category.html",
        category=here,
        reports=[
            (title, _report_href(k, at.id), about)
            for group in report_groups(at.id)
            if group.key == key
            for k, title, about, *_ in group.reports
        ],
        topics=topics,
        aside=list(aside.items()),
        count=len(entries),
        tenant=at.tenant,
        tenants=at.tenants,
        compares=at.compares,
        q="",
    )


def _report_href(key: str, tenant_id: int | None) -> str:
    if tenant_id is None:
        return url_for("across.rollup", key=key)
    return url_for("reports.data_report", tenant_id=tenant_id, key=key)


def beside(tenant_id: int, report, most: int = 6) -> tuple[list[Chip], int, str] | None:
    """For a detail report's page: the specific reports from the same data that have something to show, most rows
    last, how many there are in all, and where the rest are listed."""
    entries = [e for e in opened(tenant_id) if e.report == report.key and e.query]
    if not entries or report.unavailable:
        return None
    found = [(judge(report, e), e) for e in entries]
    some = [Chip(e, e.title, href(e, tenant_id), len(f.rows), title=e.about) for f, e in found if f.known and f.rows]
    rest = url_for("specific.category_page", key=entries[0].category.key, tenant=tenant_id)
    return some[:most], len(entries), f"{rest}#{entries[0].topic.key}"


# -- One report ----------------------------------------------------------------------------------


def _own_view(entry: Entry) -> views.View:
    """The reader's filters and order on top of the entry's own."""
    return views.View.parse(request.args) or opening(entry)


@bp.get("/tenants/<int:tenant_id>/library/<key>")
@needs(kind="staff", also=by_entry)
@follows_retired
def report(tenant_id: int, key: str):
    t = tenant_or_404(tenant_id)
    entry = _entry_or_404(key, t["id"])
    require(*by_entry(key), tenant_id=t["id"])
    _record(entry, t, "Opened")
    day = as_of.day_of(g.db, t["id"], entry.report)
    snap = TenantSnapshot(g.db, t, as_of=day.as_of)
    base = data_reports.build(g.db, t, entry.report, as_of=day.as_of, snap=snap, opens=opens_on(t["id"]))
    there = opened(t["id"])
    judged = {e.key: judge(base, e) for e in entry.family.entries}
    found = judged[key]
    shown = as_report(base, entry, found)
    view = _own_view(entry)
    path = request.path + (f"?{urlencode(day.query)}" if day.query else "")
    drawn = views.table_views(shown, view, path)
    row = row_details.opened(shown, drawn, view, path, day.label if day.on else "")
    row_extras.add(shown, row.get("row"), day)
    if alone := row_details.fragment(row):
        return alone
    stays = f"?{urlencode(day.query)}" if day.query else ""
    buttons = [
        Chip(
            e,
            e.label,
            href(e, t["id"]) + stays,
            len(f.rows) if f.known else None,
            f.problem,
            title=e.title,
            urgent=urgent(f),
        )
        for e, f in ((e, judged[e.key]) for e in entry.family.entries)
        if e in there
    ]
    query = [*day.query.items(), *entry.view.params()]
    reads = opens_on(t["id"])
    then, since = None, base.generated_at - timedelta(days=answers.DAYS)
    if entry.source is None and data_reports.fullest(entry.report, reads) and not base.unavailable:
        then, _why = month_changes.then(g.db, t, base, since, snap)
    return render_template(
        "specific.html",
        said=said(entry, found, then, since.date()),
        urgent_query=flagged(entry),
        **(row | {"tenant": t}),
        entry=entry,
        report=shown,
        found=found,
        tv=drawn[0] if drawn else None,
        buttons=buttons,
        siblings=[f for f in entry.topic.families if f is not entry.family and f.entries[0] in there],
        day=day,
        view_query=view.query() if view != opening(entry) else "",
        file_query=urlencode([*day.query.items(), *view.params()]),
        pinned=key in pinned(),
        compares=entry.across and can("clients.compare") and len(visible_tenants(g.db, g.user)) > 1,
        base_title=base.title,
        base_href=""
        if entry.source
        else f"{url_for('reports.data_report', tenant_id=t['id'], key=entry.report)}"
        + (f"?{urlencode(query)}" if query else "")
        + f"#{views.anchor(entry.table)}",
        sends=_sends(entry, base, found) if not day.on else "",
    )


def _sends(entry: Entry, base, found) -> str:
    """What an email of it asks the detail report for: its own rows, without that report's other tables. Nothing where
    it can't be sent: no rows to filter, or a table that's never emailed."""
    if found.section is None or found.section.private or not entry.sent:
        return ""
    view = entry.view
    for table in views.table_slugs(base):
        if table != entry.table:
            view = view.toggle_omit(table)
    return view.query() or f"sort={entry.table}/{views.column_slugs(found.section)[0]}:asc"


@bp.post("/tenants/<int:tenant_id>/library/<key>/schedule")
@needs("emails.manage", kind="staff", also=by_entry)
def schedule(tenant_id: int, key: str):
    """Email it on a schedule: kept as one of the person's views of the detail report, which is what the schedule form
    sends, and which they can rename or delete with their others."""
    t = tenant_or_404(tenant_id)
    if key in RETIRED:  # pressed on a page from before it was folded into another: that one has the button
        return redirect(retired_href(key, t["id"]))
    entry = _entry_or_404(key, t["id"])
    require(*by_entry(key), tenant_id=t["id"])
    page = href(entry, t["id"])
    base = data_reports.build(g.db, t, entry.report, opens=opens_on(t["id"]))
    query = _sends(entry, base, judge(base, entry))
    if not query or not delivery.can_email_view(query):
        flash("This one can't be emailed.", "error")
        return redirect(page)
    known = any(v["name"] == entry.title for v in saved_views.mine(g.db, g.user["id"], entry.report))
    if not known and saved_views.full(g.db, g.user["id"]):
        flash("You have as many saved views as you can keep. Delete one you don't use first.", "error")
        return redirect(page)
    view_id = saved_views.store(g.db, g.user["id"], entry.report, entry.title, query)
    return redirect(url_for("email.new_schedule", tenant_id=t["id"], view=view_id))


def _download(tenant_id: int, key: str):
    t = tenant_or_404(tenant_id)
    entry = _entry_or_404(key, t["id"])
    require(*by_entry(key), tenant_id=t["id"])
    _record(entry, t, "Downloaded")
    day = as_of.day_of(g.db, t["id"], entry.report)
    base = data_reports.build(g.db, t, entry.report, as_of=day.as_of, opens=opens_on(t["id"]))
    return t, day, views.apply(as_report(base, entry, judge(base, entry)), _own_view(entry))


@bp.get("/tenants/<int:tenant_id>/library/<key>.pdf")
@needs("export", kind="staff", also=by_entry)
@follows_retired
def report_pdf(tenant_id: int, key: str):
    t, day, shown = _download(tenant_id, key)
    resp = pdf_response("reports/detail.html", tables.filename(key, t["name"], on=day.on), report=shown, day=day)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"{key}.pdf")
    return resp


@bp.get("/tenants/<int:tenant_id>/library/<key>.csv", defaults={"ext": "csv"})
@bp.get("/tenants/<int:tenant_id>/library/<key>.xlsx", defaults={"ext": "xlsx"})
@needs("export", kind="staff", also=by_entry)
@follows_retired
def report_file(tenant_id: int, key: str, ext: str):
    t, day, shown = _download(tenant_id, key)
    resp = _file(shown, tables.filename(key, t["name"], on=day.on), ext)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"{key}.{ext}")
    return resp


def _file(shown, name: str, ext: str):
    if ext == "csv" and shown.sections:
        why = unsure.why_empty(shown, shown.sections[0]) or shown.notice
        said = "; ".join(filter(None, [why, *shown.notes]))
        return file_response(tables.to_csv(data_reports.section_table(shown.sections[0]), notice=said), name, ext)
    if ext == "csv":
        return file_response(tables.to_csv(tables.Table("", ["Note"], [[shown.unavailable or ""]])), name, ext)
    return file_response(data_reports.to_xlsx(shown, brand=branding.load(g.db)), name, ext)


# -- Every client --------------------------------------------------------------------------------


def _everywhere(key: str, wait: float | None) -> tuple[Entry, across.Everywhere]:
    entry = _entry_or_404(key)
    need_also(*by_entry(key))  # so the clients listed leave out where they can't
    tenants = [t for t in scoped_tenants() if rows_there(entry.report, t["id"])]
    return entry, across.build(g.db, tenants, entry, opens_on, lambda t: href(entry, t["id"]), scope().label, wait)


@bp.get("/across/library/<key>")
@needs("clients.compare", kind="staff", also=by_entry)
@follows_retired
@group_aware
def everywhere(key: str):
    if not _entry_or_404(key).across:
        return _one_at_a_time(key)
    entry, data = _everywhere(key, kept_rows.WAIT)
    view = _own_view(entry)
    tv = views.table_view(data.report, 0, view, request.path) if data.section else None
    row = row_details.opened(data.report, [tv] if tv else [], view, request.path)
    row_extras.add(data.report, row.get("row"))
    if alone := row_details.fragment(row):
        return alone
    there = opened(None)
    lists = Lists(None, scoped_tenants())
    lists.count([entry])
    return render_template(
        "specific_across.html",
        **row,
        entry=entry,
        said=said_across(None if data.late else data.section),
        urgent_query=flagged(entry),
        report=data.report,
        data=data,
        tv=tv,
        buttons=[lists.chip(e) for e in entry.family.entries if e in there],
        siblings=[f for f in entry.topic.families if f is not entry.family and f.entries[0] in there],
        file_query=urlencode(view.params()),
        pinned=key in pinned(),
        named=across.named,
    )


def _one_at_a_time(key: str):
    """In place of a table of every client's, for a report that's never one: which client to open it for."""
    entry = _entry_or_404(key)
    need_also(*by_entry(key))
    clients = [(t["name"], href(entry, t["id"])) for t in scoped_tenants() if rows_there(entry.report, t["id"])]
    return render_template("specific_one.html", entry=entry, clients=clients, pinned=key in pinned())


@bp.get("/across/library/<key>.csv", defaults={"ext": "csv"})
@bp.get("/across/library/<key>.xlsx", defaults={"ext": "xlsx"})
@bp.get("/across/library/<key>.pdf", defaults={"ext": "pdf"})
@needs("clients.compare", "export", kind="staff", also=by_entry)
@follows_retired
@group_aware
def everywhere_file(key: str, ext: str):
    if not _entry_or_404(key).across:
        abort(404)
    entry, data = _everywhere(key, None)
    shown = views.apply(data.report, _own_view(entry))
    chosen = scope().group
    name = tables.filename(f"clients-{chosen.name}" if chosen else "all-clients", key)
    resp = pdf_response("reports/detail.html", name, report=shown) if ext == "pdf" else _file(shown, name, ext)
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{key}.{ext}")
    return resp


# -- Favourites --------------------------------------------------------------------------------------


def pinned() -> list[str]:
    """The keys of the entries this person made favourites, in that order. One folded into another is that one."""
    return list(dict.fromkeys(map(current, _pins())))


def _pins() -> list[str]:
    """What this person made favourites, by the key it had then (once per request)."""
    if "specific_pins" not in g:
        rows = g.db.execute(
            "SELECT report_key FROM report_favourites WHERE user_id = ? AND report_key LIKE ?"
            " ORDER BY created_at, rowid",
            (g.user["id"], f"{PIN}%"),
        )
        g.specific_pins = [r[0].removeprefix(PIN) for r in rows]
    return g.specific_pins


@bp.post("/library/<key>/pin")
@needs(kind="staff", also=by_entry)
def pin(key: str):
    """Put a detailed report in the person's favourites (``on=1``), or take it out (``on=0``)."""
    key = current(key)
    entry = _entry_or_404(key)
    need_also(*by_entry(key))
    back = safe_next(request.form.get("next"), url_for("reports.overview"))
    if request.form.get("on") != "1":
        with transaction(g.db):
            g.db.executemany(
                "DELETE FROM report_favourites WHERE user_id = ? AND report_key = ?",
                [(g.user["id"], PIN + k) for k in _pins() if current(k) == key],
            )
        flash(f"{entry.title} is no longer in your favourites.", "success")
    elif len(pinned()) >= MAX_PINS and key not in pinned():
        most = f"You can keep up to {MAX_PINS} detailed reports in your favourites."
        flash(f"{most} Take out one you don't use first.", "error")
    else:
        with transaction(g.db):
            g.db.execute(
                "INSERT OR IGNORE INTO report_favourites (user_id, report_key, created_at) VALUES (?, ?, ?)",
                (g.user["id"], PIN + key, utcnow()),
            )
        flash(f"{entry.title} is in your favourites, at the top of the Reports page.", "success")
    return redirect(back)
