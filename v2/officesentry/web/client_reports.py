"""A client's Reports page: every report the person opens there as one line, with what it says about the client, in the
Reports page's groups and as many. The menu beside the list narrows it in place (static/report-list.js), its search is
the Reports page's (static/find-reports.js), and ``report_index.html`` draws it.

What each report says is ``reports/report_lines.py``. The first group is the summaries. The pages for planning with the
client come after the reports and aren't counted as any (``Page.total``). Both have pages of their own, so their lines
are made here, each from what the client's other pages already keep.
A client's own people get each report's description instead of its sentence, and nothing says what the MSP should do.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from flask import g, url_for

from .. import month_end, projects, renewals, seat_records, seats, year_plan
from ..reports import library, precomputed, report_lines, seat_tables
from ..text import plural
from .access import can, can_open, is_staff, opens_on
from .current import app_config

log = logging.getLogger(__name__)

WAIT = 1.5  # the seconds a visit may spend on lines the worker hasn't made yet


@dataclass
class Row:
    name: str
    href: str
    say: str = ""
    figure: str = ""
    unit: str = ""
    needs: bool = False
    tag: str = ""  # "New", or where it's from
    title: str = ""  # what the report is, for the pointer


@dataclass
class Group:
    key: str
    title: str
    rows: list[Row] = field(default_factory=list)
    icon: str = ""
    counted: bool = True  # as reports
    picked: bool = False  # only shown when it's chosen: it repeats reports that are in the list


@dataclass
class Page:
    groups: list[Group]
    own: list[Group]  # what the person starred, opened last and made
    total: int
    needs: int
    late: bool  # some lines are still being worked out


def of(tenant) -> Page:
    from .report_menu import of as menu_of  # it asks for the reports' groups, which are read from here as well
    from .specific import section_icon

    tid, staff = tenant["id"], is_staff()
    menu = menu_of(tid)
    entries = [e for area in menu.areas for e in area.entries if e.kind == "data"]
    lines, all_there = report_lines.read(g.db, tenant, [e.key for e in entries], opens_on(tid), WAIT)
    if not all_there:
        precomputed.queue_missing(g.db, [tid])
    groups = []
    if send := _summaries(tenant, [e for area in menu.areas for e in area.entries if e.kind != "data"]):
        groups.append(Group("send", "Summaries", send, "send"))
    for area in menu.areas:
        rows = [row(tenant, e, lines.get(e.key), staff) for e in area.entries if e.kind == "data"]
        if rows:
            groups.append(Group(area.key, area.title, rows, section_icon(area.key)))
    if menu.aside:
        aside = [Row(e.title, _href(tid, e.key), unit=e.why, title=e.description) for e in menu.aside]
        groups.append(Group("aside", "Nothing to show", aside, "hide"))
    rows = [r for group in groups for r in group.rows]
    if plan := _planning(tenant):
        groups.append(Group("plan", "Plan with them", plan, "projects", counted=False))
    return Page(groups, _own(tenant, rows), len(rows), sum(r.needs for r in rows), not all_there)


def _href(tid: int, key: str) -> str:
    return url_for("reports.data_report", tenant_id=tid, key=key)


def row(tenant, e: library.Entry, line: report_lines.Line | None, staff: bool) -> Row:
    from .report_menu import UNREAD, licence_gap

    row = Row(e.title, _href(tenant["id"], e.key), title=e.description)
    mark = getattr(e, "mark", "")
    if mark == UNREAD:
        row.unit = mark
        return row
    row.tag = mark
    if line is not None:
        row.figure, row.unit = line.figure, line.unit
        row.say, row.needs = (line.say, line.needs) if staff else (e.description, False)
    elif not staff:
        row.say = e.description
    if staff and not (row.figure or row.unit) and (needs := licence_gap(tenant, e.key)[0]):
        row.unit = f"Needs {' and '.join(needs)}"
    return row


# -- Summaries, and planning ----------------------------------------------------------------------------------------


def _page_row(tenant, name: str, href: str, about: str, say=None) -> Row:
    """A page with a line of its own (``say``), for staff; a client's people get what it's about."""
    row = Row(name, href, about, title=about)
    if say is None or not is_staff():
        return row
    try:
        row.say, row.figure, row.unit = say(tenant)
    except Exception:  # what one page says mustn't take the list with it
        log.exception("The line of %s failed for client %s", name, tenant["id"])
        row.say = ""
    return row


def _summaries(tenant, entries: list[library.Entry]) -> list[Row]:
    says = {"review": _review, "evidence": _evidence}
    out = []
    for e in entries:
        about = e.description
        if e.kind == "review" and not is_staff():
            about = "Where your security and licences stand, and what to do next."
        out.append(_page_row(tenant, e.title, e.href or _summary_href(tenant["id"], e), about, says.get(e.kind)))
    return out


def _summary_href(tid: int, e: library.Entry) -> str:
    from .reports import _library_href

    return _library_href(e, tid)


def _planning(tenant) -> list[Row]:
    """The pages for planning with the client, each when the person opens it."""
    tid, out = tenant["id"], []

    def add(name: str, endpoint: str, say, about: str) -> None:
        out.append(_page_row(tenant, name, url_for(endpoint, tenant_id=tid), about, say))

    if can("projects.view", tid):
        add("Recommended projects", "projects.tenant", _projects,
            "Work the findings call for, to propose to the client.")  # fmt: skip
    if can("billing.view", tid):
        if can("reports.tenant", tid):
            add("Renewals to prepare", "renewals.client", _renewals,
                "How many licences to renew, and what that costs.")  # fmt: skip
            add("Year plan", "year_plan.client", _year_plan,
                "What to replace, renew and do each quarter, with costs.")  # fmt: skip
        add("Seats to bill", "seats.client", _seats, "People and computers, beside what was agreed.")
    return out


def _review(tenant) -> tuple[str, str, str]:
    period = month_end.current_period(app_config().timezone)
    month = f"{datetime.strptime(period, '%Y-%m'):%B}"
    say = ""
    if opens_on(tenant["id"])("findings"):
        facts = precomputed.Allowance(WAIT).build(tenant, lambda: month_end.review_facts(g.db, [tenant]))
        say = facts[tenant["id"]].verdict.headline if facts else ""
    if not can("month_end.review", tenant["id"]):
        return say, "", month
    state = month_end.STATES[month_end.state_of(g.db, tenant["id"], period)]
    return say, "", f"{month}, {state[:1].lower()}{state[1:]}"


def _evidence(tenant) -> tuple[str, str, str]:
    lines, _all = report_lines.read(g.db, tenant, [report_lines.EVIDENCE], opens_on(tenant["id"]), WAIT)
    line = lines.get(report_lines.EVIDENCE)
    return (line.say, "", line.unit) if line else ("", "", "")


def _projects(tenant) -> tuple[str, str, str]:
    open_ = [rec for _t, rec in projects.pipeline(g.db, [tenant], wait=WAIT).items(status="suggested")]
    if not open_:
        return "", "", ""
    return f"{open_[0].project.title} comes first.", str(len(open_)), "to propose"


def _renewals(tenant) -> tuple[str, str, str]:
    found = renewals.overview(g.db, [tenant], precomputed.Allowance(WAIT)).renewals
    if not found:
        return "", "", ""
    first = found[0][1]
    return renewals.lead(first), "", f"due {_day(first.due)}" if first.due else ""


def _day(due) -> str:
    return f"{due.day} {due:%B}"


def _year_plan(tenant) -> tuple[str, str, str]:
    from .year_plan import _plan

    plan = _plan(tenant)
    n = len(plan.entries)
    return year_plan.lead(plan), str(n) if n else "", ("line" if n == 1 else "lines") if n else ""


def _seats(tenant) -> tuple[str, str, str]:
    month = seats.month_of(datetime.now(UTC))
    row = seat_records.overview(g.db, [tenant], month, precomputed.Allowance(WAIT))[0]
    if not row.figures:
        return "", "", ""
    people = next(iter(row.figures.values()))
    say = seat_tables.client_lead(row.figures)[0]
    return (say, "", "") if people.count is None else (say, f"{people.count:,}", seats.noun(people.line, people.count))


# -- The person's own -----------------------------------------------------------------------------------------------


def _own(tenant, rows: list[Row]) -> list[Group]:
    from . import favourites, recent, specific  # these ask reports.py, which shows this page
    from .reports import _library_href, custom_reports, my_views

    tid = tenant["id"]
    by_href = {r.href: r for r in rows}
    out = []

    def again(href: str, name: str, about: str, tag: str = "") -> Row:
        """A report that's in the list already says there what it says here."""
        if (row := by_href.get(href)) and not tag:
            return Row(row.name, row.href, row.say, row.figure, row.unit, row.needs, row.tag, row.title)
        return Row(name, href, about, tag=tag)

    starred = [again(_library_href(e, tid), e.title, e.description) for e in favourites.entries(tid)]
    if is_staff():
        starred += [again(e.href, e.title, e.description, "Detailed") for e in specific.favourites(tid)]
    if starred:
        found = starred
        out.append(Group("favourites", "Your favourites", found, "star", picked=True))
    if opened := recent.on_client(tid, tenant["name"]):
        found = [again(r.href, r.title, r.description, "Detailed" if r.kind == "specific" else "") for r in opened]
        out.append(Group("recent", "Recently viewed", found, "clock", picked=True))
    if is_staff() and can("reports.security", tid):
        made = [
            Row(c["name"], c["href"], c["description"], unit=_sent(c["sent_by"]), tag=c["apart"])
            for c in custom_reports(tid)
        ]
        if made or can_open("designs.index"):
            out.append(Group("custom", "Custom reports", made, "edit", picked=True))
    if views := my_views(tid):
        found = [Row(v["name"], v["href"], f"{v['report']}: {', '.join(v['words'])}") for v in views]
        out.append(Group("views", "Your views", found, "filter", picked=True))
    return out


def _sent(n: int) -> str:
    return f"sent by {plural(n, 'plan or schedule', 'plans and schedules')}" if n else "not sent yet"
