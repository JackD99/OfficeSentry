"""The graph open on a report's page (``reports/graphs.py``): ``?graph=<its name>``, and ``&step=<day>`` on it.

It isn't a page of its own. The report page reads it for this reader from the report it has just built for them, so a
graph is behind the same sign-in, client and report checks as the figure it's about. For the team: a client's own
people see the small lines as they were.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from urllib.parse import urlencode

from flask import g, request

from ..reports import days, graphs, views
from ..reports.data_reports import DataReport
from ..snapshot import TenantSnapshot
from . import follow, story
from .access import can, is_staff, opens_on

GRAPH, STEP = "graph", "step"  # the address's parameters
DAYS = "days"  # the graph of a report's days, by name
PLACE = "graph"  # the open graph's id on the page


@dataclass
class Shown:
    """What a report's page needs for its graphs."""

    path: str  # the page's address, with the open graph kept in it, for the links its tables and figures make
    opened: graphs.Opened | None = None
    days: days.Opened | None = None  # a report of events opens with its days, unless another graph is open
    offer: graphs.Offer | None = None  # the graph of what's left
    offer_href: str = ""
    hrefs: Callable[[object], str] = lambda item: ""  # where a figure's small line leads, "" when it stays closed
    name_of: Callable[[object], str] = lambda item: ""
    others: story.OtherEvents | None = None  # what else happened on the day that's picked


def _day(raw: str) -> date | None:
    try:
        return date.fromisoformat(raw[:10]) if raw else None
    except ValueError:
        return None


def _with(path: str, **params: str) -> str:
    return f"{path}{'&' if '?' in path else '?'}{urlencode(params)}"


def shown(tenant, report: DataReport, view: views.View, path: str, day, off: str) -> Shown:
    """``path`` is the page's address with its day; ``off`` what it carries to leave the team default out."""
    # While one person or thing is followed the page has only their rows, and a graph counts the whole client.
    if not is_staff() or report.unavailable or follow.asked(tenant):
        return Shown(path)
    snap = TenantSnapshot(g.db, tenant, as_of=day.as_of)
    names = graphs.names(report)
    if marked := graphs.score_marks(report, snap):
        report.chart = marked
    asked = request.args.get(GRAPH, "")[:200]

    def link(step: date | None, name: str = asked) -> str:
        chosen = {STEP: step.isoformat()} if step else {}
        return views.link(_with(path, **{GRAPH: name}, **chosen), view, PLACE)

    def on(past: date | None) -> str:
        past = past or day.on
        query = "&".join(filter(None, (f"on={past.isoformat()}" if past else "", off)))
        return f"{request.path}?{query}" if query else request.path

    step = _day(request.args.get(STEP, ""))
    opened = (
        graphs.open_graph(g.db, tenant, report, snap, asked, opens=opens_on(tenant["id"]), link=link, on=on, step=step)
        if asked
        else None
    )
    out = Shown(path, opened, offer=graphs.offer(report, snap))
    if opened:
        opened.close = views.link(path, view)
        kept = {STEP: opened.step.day.isoformat()} if opened.step else {}
        out.path = _with(path, **{GRAPH: asked}, **kept)

    if not opened:
        day_on = step if asked == DAYS else None
        if day_on:
            out.path = _with(path, **{GRAPH: DAYS, STEP: day_on.isoformat()})
        out.days = days.open_days(
            report,
            snap,
            link=lambda d: link(d, DAYS),
            rows_link=lambda rows: views.rows_link(report, rows, out.path),
            each=can("reports.activity", tenant["id"]),
            day=day_on,
        )

    picked = (
        opened.step.day if opened and opened.step else out.days.picked.day if out.days and out.days.picked else None
    )
    if picked:
        out.others = story.other_events(snap, picked, report.key)

    def href(name: str) -> str:
        if not name:
            return ""
        if opened and name == asked:
            return opened.close
        return views.link(_with(path, **{GRAPH: name}), view, PLACE)

    out.name_of = lambda item: names.get(id(item), "")
    out.hrefs = lambda item: href(names.get(id(item), ""))
    out.offer_href = href(graphs.LEFT_NAME) if out.offer else ""
    return out


def for_file(tenant, report: DataReport, day) -> graphs.Opened | None:
    """The graph of what's left in a PDF one of the team downloads."""
    if not is_staff() or follow.asked(tenant):
        return None
    return graphs.for_file(report, TenantSnapshot(g.db, tenant, as_of=day.as_of))
