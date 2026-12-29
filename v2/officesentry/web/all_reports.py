"""The Reports page: every report the person opens, for one client or across all of them, with one search over the
reports and the detailed ones behind them (``report_search.py``).

- ``/reports`` lists the reports by group, each group with a way to its detailed ones; ``?show=clients`` lists only
  those worth sending a client, and ``?by=question`` what somebody might be doing.
- ``/reports?q=`` is what a search finds. The page asks for it as somebody types (``static/find-reports.js``), and so
  does a client's Reports tab.
- ``/reports/for/<key>`` is one of the things somebody might be doing (``library.USES``): the reports to start with,
  then the detailed ones to go through (``specific/jobs.py``).

Until 2.32 the detailed ones were a page of their own, the report library. Its addresses lead here, or still open
(``specific.py``). A client's own people get the reports their portal shows, without the detailed ones.
"""

from __future__ import annotations

from flask import abort, g, redirect, render_template, request, url_for

from ..reports import library, report_lines
from ..reports.specific import CATEGORIES, JOBS, find
from . import client_reports, jump, report_search, specific
from .access import hidden_reports, is_staff, login_required, opens_on
from .favourites import entries as starred
from .groups import group_aware, scoped_tenants
from .report_menu import arrange
from .reports import _library_href, bp, custom_reports, my_views
from .specific import Whose, whose

START_WITH = 5  # of a job's reports, before the rest are a press away
FOUND = 15  # pages of detailed reports a search shows before it says there are more
MOST_FOUND = 200
NARROWED = 5  # categories offered to narrow it down to
ELSEWHERE = 5  # what else a search finds in Office Sentry
WAIT = 0.4  # the seconds a search may spend on what a report says about a client


def _page(at: Whose, **more) -> dict:
    """What every one of these pages has: the client picker, the ways to list the reports, and how many there are."""
    there = report_search.opens(at.id)
    new = library.whats_new() if is_staff() else None
    added = sum(e.key in new.reports for e in there) if new else 0
    return {
        "tenant": at.tenant,
        "tenants": at.tenants,
        "compares": at.compares,
        "staff": is_staff(),
        "total": len(there),
        "detailed": len(report_search.detailed(at.id)),
        "for_clients": sum(e.key in library.FOR_CLIENTS for e in there),
        "doing": len(_doing(at)),
        "new": (new, added) if added else None,
        "q": "",
        **more,
    }


def _placed(at: Whose, entries: list[library.Entry]) -> list[library.Entry]:
    for e in entries:
        e.href = _library_href(e, at.id) if at.tenants else ""
        e.across = _library_href(e, None) if at.compares and at.tenant else ""
    return entries


def _doing(at: Whose) -> list[tuple[library.Use, int]]:
    """What somebody might be doing, each with how many of its reports this person opens here."""
    if "reports_doing" not in g:
        there = report_search.opens(at.id)
        counted = [(u, sum(u.key in e.uses for e in there)) for u in library.USES]
        g.reports_doing = [(u, n) for u, n in counted if n]
    return g.reports_doing


@bp.get("/reports")
@login_required
@group_aware
def overview():
    if (use := request.args.get("use")) and use != library.NEW:  # where a job was until 2.32
        kept = {k: v for k, v in request.args.items() if k == "tenant"}
        return redirect(url_for("reports.doing", key=use, **kept))
    at = whose()
    if q := " ".join(request.args.get("q", "").split())[: jump.MAX_LENGTH]:
        return _results(at, q)
    if request.args.get("by") == "question":
        return render_template("reports_doing.html", **_page(at, jobs=_doing(at)))
    new = library.whats_new() if is_staff() else None
    show = "new" if new and request.args.get("use") else "clients" if request.args.get("show") == "clients" else ""
    entries = _placed(at, report_search.opens(at.id))
    hrefs = {e.key: e.href for e in entries}
    only = set(new.reports) if show == "new" else set(library.FOR_CLIENTS) if show else None
    areas: list[library.Area] = []
    for e in entries:
        if only is not None and e.key not in only:
            continue
        if not areas or areas[-1].title != e.area:
            areas.append(library.Area(_group_key(e), e.area))
        areas[-1].entries.append(e)
    menu = arrange(at.id, areas, hidden_reports(at.id)) if at.tenant and not show else None
    pins, worth = _detailed_front(at) if not show else ([], [])
    favourites = [] if show else starred(at.id)
    return render_template(
        "all_reports.html",
        **_page(at),
        show=show,
        menu=menu,
        areas=[a for a in (menu.areas if menu else areas) if a.entries],
        behind={c.key: n for c, n, _ in specific.categories(report_search.detailed(at.id))},
        favourites=favourites + pins,
        hrefs=hrefs | {e.key: e.href for e in pins},
        worth=worth,
        custom=custom_reports(at.id) if at.tenants and not show else [],
        saved=my_views(at.id) if at.tenants and not show else [],
        not_there=library.not_there(hidden_reports(at.id)) if is_staff() and not show else [],
    )


def _group_key(e: library.Entry) -> str:
    return "summaries" if e.kind != "data" else next(c.key for c in CATEGORIES if c.title == e.area)


def _detailed_front(at: Whose) -> tuple[list[library.Entry], list[specific.Chip]]:
    """The detailed reports this person made favourites, as the page's others, and those with the most to deal with."""
    if not (entries := report_search.detailed(at.id)):
        return [], []
    lists = specific.Lists(at.tenant, scoped_tenants())
    lists.count(entries)
    return specific.favourites(at.id), specific.worth_a_look(lists, entries)


@bp.get("/reports/for/<key>")
@login_required
@group_aware
def doing(key: str):
    """The reports for something somebody is doing, the ones to start with first."""
    use = next((u for u in library.USES if key in (u.key, u.steps)), None)
    if use is None:
        abort(404)
    if key != use.key:
        kept = {k: v for k, v in request.args.items() if k == "tenant"}
        return redirect(url_for("reports.doing", key=use.key, **kept))
    at = whose()
    there = {e.key: e for e in _placed(at, report_search.opens(at.id)) if use.key in e.uses}
    if not there:
        abort(404)
    in_order = [there[k] for k in use.reports if k in there]
    job = next((j for j in JOBS if j.key == use.steps), None)
    opened = {e.key: e for e in report_search.detailed(at.id)}
    steps = [opened[k] for k in job.entries if k in opened] if job else []
    lists = specific.Lists(at.tenant, scoped_tenants() if is_staff() else [])
    lists.count(steps)
    return render_template(
        "reports_job.html",
        **_page(at),
        use=use,
        first=_rows(at, in_order[:START_WITH]),
        rest=_rows(at, in_order[START_WITH:], says=False),
        steps=[specific.Line(e.family, lists.chip(e, e.title), True) for e in steps],
    )


def _rows(at: Whose, entries: list[library.Entry], says: bool = True) -> list[client_reports.Row]:
    """The reports as rows, each with what it says about the client where that's already worked out."""
    lines = {}
    if says and at.tenant and is_staff():
        keys = [e.key for e in entries if e.kind == "data"]
        lines, _all = report_lines.read(g.db, at.tenant, keys, opens_on(at.id), WAIT)
    rows = []
    for e in _placed(at, entries):
        if at.tenant and e.kind == "data":
            row = client_reports.row(at.tenant, e, lines.get(e.key), is_staff())
        else:
            row = client_reports.Row(e.title, e.href, title=e.description)
        row.say = row.say or e.description
        row.tag = "For clients" if is_staff() and e.key in library.FOR_CLIENTS else row.tag
        rows.append(row)
    return rows


def _within(found: list[list], chosen) -> list[tuple]:
    """The categories with most of what was found, to narrow it down to one, and the one it's narrowed to."""
    counted = [(c, n) for c in CATEGORIES if (n := sum(c in specific.shelves(f) for f in found))]
    most = sorted(counted, key=lambda c: (c[0] is not chosen, -c[1]))[:NARROWED]
    return [c for c in counted if c in most]


def _results(at: Whose, q: str) -> str:
    for_clients = is_staff() and request.args.get("show") == "clients"
    found = report_search.search(q, at.id, for_clients)
    category = next((c for c in CATEGORIES if c.key == request.args.get("in")), None)
    exact = [f for f in found.exact if category is None or category in specific.shelves(f)]
    near = found.near if category is None else []
    shown = exact[: MOST_FOUND if request.args.get("all") else FOUND]
    lists = specific.Lists(at.tenant, scoped_tenants() if is_staff() else [])
    lists.count([e for f in [*shown, *near] for e in f])
    reports = [] if category else found.reports
    return render_template(
        "reports_found.html",
        **_page(at, q=q),
        show="clients" if for_clients else "",
        reports=_rows(at, reports[: find.MAIN_FIRST]),
        more=_rows(at, reports[find.MAIN_FIRST :], says=False),
        lines=[specific.result(lists, f) for f in shown],
        near=[specific.result(lists, f) for f in near],
        found=len(exact),
        category=category,
        within=_within(found.exact, category),
        elsewhere=[] if category or for_clients else jump.elsewhere(at.tenants, q, at.tenant)[:ELSEWHERE],
    )
