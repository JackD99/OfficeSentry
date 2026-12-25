"""A report's figures over time: the small line beside a figure, opened, and the graph of what's left to do.

Two shapes, and a report has only the ones that say something its figures can't:

* **Steps.** The small line beside a headline figure (``Tile.trend``), opened. Each day it moved can be selected, and
  says who or what joined or left the figure that day.
* **What's left** (``LEFT``). Two counts from the same collection, one part of the other, such as people and people with
  MFA. The space between them is the work left, and selecting a day it changed names what moved it.

Nothing here is a second way of counting. The rows behind a day are the rows the figure itself opens (``Tile.rows``), in
the same report built for that day and the reading before it. They're only named when each day's rows come to that day's
value on the line; otherwise the page says that they can't be, and shows the line alone.

The caller says who is reading (``opens``), and the report is built for them, so a graph never shows or counts what
their report leaves out. Pages open one with ``?graph=<its name>`` and a day on it with ``&step=<day>``
(``web/graphs.py``).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise

from .. import state_history
from ..authmethods import mfa_set_up
from ..snapshot import TenantSnapshot
from . import charts, data_reports, month_changes, views
from .data_reports import REPORTS, DataReport, Opens, Rows, Section
from .names import kept_as
from .sharepoint import size

NAMED = 8  # how many of the rows that moved are listed at once
MOST = 200  # and how many the rest of the list holds
FEWEST = 5  # with fewer of something than this, "what's left" is a sentence, not a graph
LEFT_NAME = "left"  # what the address calls that graph
LEFT_DAYS = 365

UNEVEN = "The rows kept for those days don't add up to this figure, so what moved it can't be named."
GONE = "The rows behind this figure aren't kept for those days, so what moved it can't be named."
PART_READ = "Microsoft didn't answer for everything on one of those days, so some of this may be about what was read."


# -- What a graph is made of ---------------------------------------------------------------------------


@dataclass
class Moved:
    """A row that joined or left a figure: its name (a cell, so it can open its page), and what else is known."""

    name: object
    why: str = ""


@dataclass
class Step:
    """One day a figure moved."""

    day: date
    before: date  # the last reading before it
    was: str
    now: str
    up: bool
    href: str = ""
    selected: bool = False

    @property
    def between(self) -> str:
        """When it happened, as far as a nightly reading can say: "between 15 and 16 December"."""
        return f"between {span(self.before, self.day)}"

    @property
    def words(self) -> str:
        return f"{'Up' if self.up else 'Down'} from {self.was} to {self.now}"


@dataclass
class Opened:
    """A graph as a page or a PDF draws it."""

    name: str
    title: str
    wide: str  # the chart, for a laptop and for a phone
    narrow: str
    since: str  # "Since 26 September 2026"
    words: str  # what it shows, in a sentence
    close: str = ""
    steps: list[Step] = field(default_factory=list)  # newest first
    came: list[Moved] = field(default_factory=list)
    went: list[Moved] = field(default_factory=list)
    joined: int = 0
    left: int = 0
    note: str = ""
    caution: str = ""
    rows: str = ""  # where the rows it counts on that day are, and how many
    rows_words: str = ""
    days: bool = False  # any day of it opens the report as it was then

    @property
    def step(self) -> Step | None:
        return next((s for s in self.steps if s.selected), None)

    @property
    def later(self) -> Step | None:
        at = next((i for i, s in enumerate(self.steps) if s.selected), 0)
        return self.steps[at - 1] if at else None

    @property
    def earlier(self) -> Step | None:
        at = next((i for i, s in enumerate(self.steps) if s.selected), len(self.steps))
        return self.steps[at + 1] if at + 1 < len(self.steps) else None


@dataclass(frozen=True)
class Left:
    """A report's graph of what's left: the figures it's drawn from and what they're called."""

    title: str
    total: str  # the figures' keys (``ctx.metric``)
    part: str
    total_name: str  # "people", as in "126 people"
    part_name: str  # "have MFA"
    left_name: str  # what the space between them says: "52 still to do"
    todo: tuple[str, str]  # one and many, and the line that offers the graph: "52 people still to set up MFA"
    rows: Callable[[DataReport], Rows | None] | None = None  # the rows that are left
    size: bool = False  # bytes, not a count
    # Where the figures count more than the report does, what counts the report's own from what was kept of each day.
    read: Callable[[TenantSnapshot, datetime, bool], dict[str, tuple[float, float]]] | None = None


def _not_compliant(report: DataReport) -> Rows | None:
    section = next((s for s in report.sections if s.title == "Managed devices"), None)
    if section is None or "Compliance" not in section.columns:
        return None
    at = section.columns.index("Compliance")
    others = sorted({str(row[at]) for row in section.rows} - {"Compliant"})
    return Rows(section.title, {"Compliance": others or ["Not compliant"]})


LEFT: dict[str, Left] = {
    "mfa": Left(
        "People, and people with MFA set up",
        "mfa.users_checked",
        "mfa.registered",
        "people",
        "have MFA",
        "still to do",
        ("person still to set up MFA", "people still to set up MFA"),
        lambda report: Rows("Accounts with a gap", {"MFA set up": "No"}),
        read=lambda snap, now, ends: _mfa_days(snap, now, ends),
    ),
    "devices": Left(
        "Managed devices, and compliant ones",
        "devices.managed",
        "devices.compliant",
        "managed",
        "compliant",
        "still to do",
        ("device still to make compliant", "devices still to make compliant"),
        _not_compliant,
    ),
    "copilot": Left(
        "Copilot licences held, and used in the last 30 days",
        "copilot.licensed",
        "copilot.active",
        "licensed",
        "used it",
        "not used",
        ("licence not used", "licences not used"),
        lambda report: Rows("People with Copilot", flagged=True),
    ),
    "software-weaknesses": Left(
        "Known weaknesses, and the ones with a known attack",
        "software_weaknesses.open",
        "software_weaknesses.attack",
        "known",
        "with an attack",
        "",
        ("weakness with a known attack", "weaknesses with a known attack"),
    ),
    "sharepoint-storage": Left(
        "Storage used, and the part nobody has touched for 2 years",
        "sharepoint.storage.used_bytes",
        "sharepoint.storage.stale_bytes",
        "used",
        "untouched",
        "",
        ("untouched for 2 years", "untouched for 2 years"),
        size=True,
    ),
}


# -- Words ---------------------------------------------------------------------------------------------


def day_words(d: date, year: bool = False) -> str:
    return f"{d.day} {d:%B %Y}" if year else f"{d.day} {d:%B}"


def span(a: date, b: date) -> str:
    """Two days in words: "15 and 16 December", "30 November and 1 December"."""
    year = a.year != b.year
    if (a.year, a.month) == (b.year, b.month):
        return f"{a.day} and {day_words(b)}"
    return f"{day_words(a, year)} and {day_words(b, year)}"


def _count(v: float) -> str:
    return f"{v:,.0f}"


def end_of(day: date) -> datetime:
    return datetime.combine(day, time(23, 59, 59), UTC)


# -- Which graphs a report has -------------------------------------------------------------------------


def _figures(report: DataReport) -> list[tuple[str, DataReport, object]]:
    """Every headline figure whose line can be opened, as (its name in an address, the report it's from, the figure):
    those of a report shown on this one's page start with that report's key."""
    out = []
    for owner in (report, *report.joined):
        seen: Counter = Counter()
        for item in (*owner.tiles, *owner.highlights):
            name = views.slug(kept_as(owner.key, item.label))
            seen[name] += 1
            if item.trend and len(item.trend.days) == len(item.trend.values) >= 3:
                name = name if seen[name] == 1 else f"{name}-{seen[name]}"
                out.append((name if owner is report else f"{owner.key}.{name}", owner, item))
    return out


def names(report: DataReport) -> dict[int, str]:
    """The name of each figure's graph, by the figure's ``id()``."""
    return {id(item): name for name, _, item in _figures(report)}


@dataclass
class _Series:
    days: list[date]
    total: list[float]
    part: list[float]

    @property
    def gap(self) -> list[float]:
        return [a - b for a, b in zip(self.total, self.part, strict=True)]


def _mfa_days(snap: TenantSnapshot, now: datetime, ends: bool) -> dict[str, tuple[float, float]]:
    """Enabled members whose methods were read, and those of them with MFA, on each day: the people the MFA report is
    about. ``mfa.users_checked`` counts guests and blocked accounts too, so its line would end on another number than
    the page. Every day for the last three months and one a week before; with ``ends`` only the first and the last."""
    latest = {c: snap.runs[c]["id"] for c in ("mfa_registration", "users") if c in snap.runs}
    if len(latest) < 2:
        return {}
    since = (now - timedelta(days=LEFT_DAYS)).strftime(month_changes.ISO)
    runs = {
        c: [r for r in state_history._runs(snap.conn, snap.tenant["id"], c) if r[0] < last]
        + [(last, snap.runs[c]["finished_at"], False)]
        for c, last in latest.items()
    }
    days = {at[:10]: run for run, at, _ in runs["mfa_registration"] if at >= since}
    recent = (now - timedelta(days=data_reports.TREND_DAYS)).date().isoformat()
    weeks = {date.fromisoformat(d).isocalendar()[:2]: d for d in sorted(days, reverse=True) if d < recent}
    chosen = sorted({*weeks.values(), *(d for d in days if d >= recent)})
    if len(chosen) < 3:
        return {}
    chosen = [chosen[0], chosen[-1]] if ends else chosen
    known: dict[str, dict] = {"user": {}, "mfa_registration": {}}

    def read(kind: str, collector: str, run: int, make) -> dict[str, object]:
        made = None
        if run != latest[collector]:
            made = state_history.made_of(snap.conn, run, kind, lambda _, data: make(data), known[kind])
        if made is None:  # the page's own run, or one the history hasn't taken in yet
            made = {o["_id"]: make(o) for o in state_history.objects_of(snap.conn, run, kind)}
        return made

    out, people, last = {}, {}, None
    for day in chosen:
        run = next((r for r, at, _ in reversed(runs["users"]) if at[:10] <= day), None)
        if run is None:
            continue
        if run != last:
            people, last = read("user", "users", run, _enabled_member), run
        has = read("mfa_registration", "mfa_registration", days[day], mfa_set_up)
        of = [has[uid] for uid, counted in people.items() if counted and has.get(uid) is not None]
        out[day] = (len(of), sum(of))
    return out


def _enabled_member(user: dict) -> bool:
    return bool(user.get("accountEnabled")) and user.get("userType") != "Guest"


def _left_series(snap: TenantSnapshot, which: Left, now: datetime, ends: bool = False) -> _Series | None:
    """Each day both counts were read, the last reading of each day. ``ends`` when only the first and last matter."""
    if which.read:
        daily = which.read(snap, now, ends)
    else:
        since = (now - timedelta(days=LEFT_DAYS)).strftime(month_changes.ISO)
        total, part = ({at: v for at, v in snap.history(key, since)} for key in (which.total, which.part))
        daily = {at[:10]: (total[at], part[at]) for at in sorted(total.keys() & part.keys())}
    if len(daily) < (2 if which.read and ends else 3):
        return None
    pairs = [daily[d] for d in sorted(daily)]
    if not which.size and pairs[-1][0] < FEWEST:
        return None
    return _Series([date.fromisoformat(d) for d in sorted(daily)], [p[0] for p in pairs], [p[1] for p in pairs])


@dataclass
class Offer:
    """The graph of what's left, before it's opened: its name for the address, and what it says in a line."""

    title: str
    words: str


def left_words(which: Left, series: _Series, short: bool = False) -> str:
    """ "52 people still to set up MFA, down from 76 on 17 July." With ``short``, as the graph has room to say it:
    "52 still to do, down from 76"."""
    show = _show(which)
    values = series.gap if which.left_name else series.part
    n, was = values[-1], values[0]
    if n < 0 or was < 0:
        return f"{show(series.total[-1])} {which.total_name} and {show(series.part[-1])} {which.part_name}."
    first = day_words(series.days[0], series.days[0].year != series.days[-1].year)
    what = which.left_name if short else which.todo[n != 1]
    if n == was:
        return f"{show(n)} {what}" if short else f"{show(n)} {what}, the same as on {first}."
    moved = f"{show(n)} {what}, {'down' if n < was else 'up'} from {show(was)}"
    return moved if short else f"{moved} on {first}."


def offer(report: DataReport, snap: TenantSnapshot) -> Offer | None:
    """What a page says about a report's graph of what's left while it's closed."""
    which = LEFT.get(report.key)
    if which is None or report.unavailable:
        return None
    series = _left_series(snap, which, report.generated_at, ends=True)
    return Offer(which.title, left_words(which, series)) if series else None


# -- Drawing one ---------------------------------------------------------------------------------------


def _show(which: Left) -> Callable[[float], str]:
    return _bytes if which.size else _count


def _bytes(v: float) -> str:
    return size(v) if v else "0"


def _unit(biggest: float) -> float:
    """What a size's axis counts in, so its marks are round numbers of GB rather than of bytes."""
    unit = 1.0
    while biggest / unit >= 1024:
        unit *= 1024
    return unit


def _pair(days, lines, **how) -> tuple[str, str]:
    return (
        charts.history(days, lines, size=charts.WIDE, **how),
        charts.history(days, lines, size=charts.NARROW, **how),
    )


def _paper(days, lines, **how) -> tuple[str, str]:
    return charts.history(days, lines, size=charts.PAPER, **how), ""


def _steps(days: list[date], values: list[float], show, link, chosen: date | None) -> tuple[list[int], list[Step]]:
    """The places where a line moved, and each as a step, newest first, with the one asked for selected: else the
    latest. A step takes in every reading that says the same thing in words."""
    at = [i for i in range(1, len(values)) if values[i] != values[i - 1]]
    steps = [
        Step(days[i], days[i - 1], show(values[i - 1]), show(values[i]), values[i] > values[i - 1], link(days[i]))
        for i in at
    ]
    if steps:
        next((s for s in steps if s.day == chosen), steps[-1]).selected = True
    return at, steps[::-1]


def open_graph(
    conn,
    tenant,
    report: DataReport,
    snap: TenantSnapshot,
    name: str,
    *,
    opens: Opens,
    link: Callable[[date | None], str],
    on: Callable[[date | None], str],
    step: date | None = None,
) -> Opened | None:
    """The graph called ``name`` on ``report``, as the page has built it for whoever is reading. ``link(day)`` is the
    address with that day of the graph selected, and ``on(day)`` the page as it was that day (None: as it is now)."""
    if name == LEFT_NAME:
        return _open_left(conn, tenant, report, snap, opens, link, on, step)
    found = next((f for f in _figures(report) if f[0] == name), None)
    if found is None:
        return None
    _, owner, item = found
    trend = item.trend
    title = f"{item.label}, last {data_reports.TREND_DAYS} days"
    first, last = trend.days[0], trend.days[-1]
    since = f"Since {day_words(first, first.year != last.year)}"
    behind = _rows_of(owner, item.label) if trend.counts else None
    if behind is None or len(behind) != trend.values[-1]:
        # A share, a size or a month's mail has no rows that come and go, and a figure its own table doesn't add up to
        # has none to name: any day of it opens the report as it was then.
        shown = dict(zip(trend.values, trend.said, strict=True))
        big = not trend.counts and max(trend.values) >= 1 << 20
        share = "%" if "%" in trend.last else ""

        def show(v: float) -> str:
            if v in shown:
                return shown[v]
            return _count(v) if trend.counts else _bytes(v) if big else f"{v:g}{share}"

        wide, narrow = _pair(
            trend.days,
            [charts.Line(trend.values, trend.last)],
            label=f"{item.label}. {trend.label}.",
            show=show,
            unit=_unit(max(trend.values)) if big else 1,
            whole=trend.counts,
        )
        return Opened(name, title, wide, narrow, since, f"From {trend.first} to {trend.last}.", days=True)
    at, steps = _steps(trend.days, trend.values, _count, link, step)
    chosen = next((i for i, s in zip(at, reversed(steps), strict=True) if s.selected), None)
    wide, narrow = _pair(
        trend.days,
        [charts.Line(trend.values, trend.last)],
        label=f"{item.label}. {trend.label}. {_moved(len(steps))}",
        show=_count,
        marks=at,
        selected=chosen,
    )
    words = _moved(len(steps)) if steps else f"It's been {trend.last} at every reading."
    out = Opened(name, title, wide, narrow, since, words, steps=steps)
    if chosen is not None:
        rows_of = lambda r: _rows_of(r, item.label)  # noqa: E731
        _name_rows(out, conn, tenant, report, owner.key, rows_of, trend.days, trend.values, chosen, opens, on)
    return out


def _moved(n: int) -> str:
    return f"It moved {'once' if n == 1 else f'{n} times'}." if n else "It hasn't moved."


def _open_left(conn, tenant, report, snap, opens, link, on, step) -> Opened | None:
    which = LEFT.get(report.key)
    series = _left_series(snap, which, report.generated_at) if which and not report.unavailable else None
    if series is None:
        return None
    out, at, chosen = _draw_left(which, series, link, step)
    if chosen is not None and which.rows is not None:
        rows_of = lambda r: _shown_rows(r, which.rows(r))  # noqa: E731
        _name_rows(out, conn, tenant, report, report.key, rows_of, series.days, series.gap, chosen, opens, on)
    return out


def _draw_left(which: Left, series: _Series, link, step) -> tuple[Opened, list[int], int | None]:
    show = _show(which)
    words = left_words(which, series)
    counts = which.rows is not None
    # On paper nothing can be selected, so no day is marked.
    at, steps = _steps(series.days, series.gap, show, link, step) if counts and link else ([], [])
    chosen = next((i for i, s in zip(at, reversed(steps), strict=True) if s.selected), None)
    lines = [
        charts.Line(series.total, f"{show(series.total[-1])} {which.total_name}", outer=True, counts=which.total_name),
        charts.Line(series.part, f"{show(series.part[-1])} {which.part_name}", counts=which.part_name),
    ]
    said = f"{which.title}. {lines[0].name}, {lines[1].name}. {words}"
    gap = series.gap
    band = left_words(which, series, short=True) if counts and gap[-1] > 0 and min(gap) >= 0 else ""
    draw = _pair if link else _paper
    wide, narrow = draw(
        series.days,
        lines,
        label=said,
        show=show,
        unit=_unit(max(series.total)) if which.size else 1,
        whole=not which.size,
        marks=at if counts else None,
        selected=chosen,
        band=band,
    )
    first = series.days[0]
    since = f"Since {day_words(first, first.year != series.days[-1].year)}"
    return Opened(LEFT_NAME, which.title, wide, narrow, since, words, steps=steps, days=not counts), at, chosen


def for_file(report: DataReport, snap: TenantSnapshot) -> Opened | None:
    """The graph of what's left for a PDF, where nothing can be selected: the lines and what they say."""
    which = LEFT.get(report.key)
    series = _left_series(snap, which, report.generated_at) if which and not report.unavailable else None
    return _draw_left(which, series, None, None)[0] if series else None


# -- What moved it -------------------------------------------------------------------------------------


@dataclass
class _Behind:
    """The rows behind a figure on one day."""

    section: Section
    rows: Rows
    at: list[int]  # their places in the table
    view: views.View
    where: str

    def __len__(self) -> int:
        return len(self.at)


def _shown_rows(report: DataReport, rows: Rows | None) -> _Behind | None:
    if rows is None or rows.by or report.unavailable:
        return None
    view, where = views.rows_view(report, rows)
    if not where:
        return None
    index = [s.title for s in report.sections].index(rows.table)
    section = report.sections[index]
    if section.unmade:
        return None
    table = views.table_slugs(report)[index]
    return _Behind(section, rows, views.rows_shown(section, table, view, report.generated_at.date()), view, where)


def _rows_of(report: DataReport, label: str) -> _Behind | None:
    """The rows the figure called ``label`` opens, on the report itself or on one shown on its page."""
    item = next((i for i in (*report.tiles, *report.highlights) if i.label == label), None)
    if item is None:
        return None
    rows = item.rows
    if rows is None and label in {s.title for s in report.sections}:
        rows = Rows(label)
    return _shown_rows(report, rows)


def _none(report: DataReport, like: _Behind) -> _Behind | None:
    """No rows, of the table ``like`` has them in: what's behind a figure of 0, which can open something else or
    nothing at all."""
    section = next((s for s in report.sections if s.title == like.section.title and not s.unmade), None)
    return replace(like, section=section, at=[]) if section and not report.unavailable else None


def _keys(a: Section, b: Section) -> tuple[list, list]:
    """An id for every row of a table on two days: Microsoft's where the table keeps it, else what names the row,
    numbered where rows share it."""
    ids = month_changes._ids(a), month_changes._ids(b)
    if a.rows and b.rows and None not in ids:
        return ids
    if (not a.rows and ids[1] is not None) or (not b.rows and ids[0] is not None):
        return ids[0] or [], ids[1] or []

    def named(section: Section) -> list:
        cols = [section.columns.index(c) for c in section.named_by if c in section.columns] or [0]
        seen: Counter = Counter()
        out = []
        for row in section.rows:
            key = tuple(str(row[i]).lower() for i in cols)
            seen[key] += 1
            out.append((key, seen[key]))
        return out

    return named(a), named(b)


def _name_rows(out: Opened, conn, tenant, page, key, rows_of, days, values, chosen, opens, on) -> None:
    """Say which rows made the step at ``chosen``: the report as it was then beside the reading before."""
    last = chosen == len(days) - 1
    own = page if key == page.key else next(p for p in page.joined if p.key == key)
    snap = TenantSnapshot(conn, tenant, as_of=end_of(days[chosen]))
    new = own if last else data_reports.build(conn, tenant, key, as_of=end_of(days[chosen]), snap=snap, opens=opens)
    old_snap = TenantSnapshot(conn, tenant, as_of=end_of(days[chosen - 1]))
    old = data_reports.build(conn, tenant, key, as_of=end_of(days[chosen - 1]), snap=old_snap, opens=opens)
    after, before = rows_of(new), rows_of(old)
    if after is None and before is not None and not values[chosen]:
        after = _none(new, before)
    if before is None and after is not None and not values[chosen - 1]:
        before = _none(old, after)
    if after is None:
        out.note = GONE
        return
    if len(after) != values[chosen]:
        out.note = UNEVEN
        return
    n = len(after)
    if n:
        out.rows = _on_that_day(page, key, after, on(None if last else days[chosen]))
        when = "now" if last else f"on {day_words(days[chosen])}"
        out.rows_words = f"Show {'the one' if n == 1 else f'the {n:,}'} {when}"
    if before is None:
        out.note = GONE
        return
    if len(before) != values[chosen - 1] or month_changes._not_alike(old, new):
        out.note = UNEVEN
        return
    before_ids, after_ids = _keys(before.section, after.section)
    was, now = {before_ids[i]: i for i in before.at}, {after_ids[i]: i for i in after.at}
    then_all, now_all = ({k: i for i, k in enumerate(ids)} for ids in (before_ids, after_ids))
    came = [(k, i, then_all.get(k)) for k, i in now.items() if k not in was]
    went = [(k, i, now_all.get(k)) for k, i in was.items() if k not in now]
    out.joined, out.left = len(came), len(went)
    pages = _pages(conn, tenant, own, after.section.title)
    named = _names(before.section, after.section)
    columns = [*after.rows.where, *([after.rows.age[0]] if after.rows.age else [])]
    came_from, gone_to = _elsewhere(new, old, after.section), _elsewhere(old, new, before.section)
    out.came = [
        Moved(
            pages(k, named(after.section, i)),
            f"Was in {came_from[k]}"
            if j is None and k in came_from
            else _why(after.section, i, before.section, j, columns, True),
        )
        for k, i, j in came[:MOST]
    ]
    out.went = [
        Moved(
            pages(k, named(before.section, i)),
            f"Now in {gone_to[k]}"
            if j is None and k in gone_to
            else _why(before.section, i, after.section, j, columns, False),
        )
        for k, i, j in went[:MOST]
    ]
    sources = REPORTS[key][2]
    if any((run := s.runs.get(c)) and run["status"] == "partial" for s in (snap, old_snap) for c in sources):
        out.caution = PART_READ


def _elsewhere(mine: DataReport, other: DataReport, section: Section) -> dict[object, str]:
    """The table each id is in on the other day, when it wasn't in that one too on this day: someone who left Accounts
    with a gap for Protected accounts moved from one to the other."""

    def tables(report: DataReport) -> dict[str, set]:
        return {
            s.title: set(month_changes._ids(s) or ()) for s in report.sections if s.title != section.title and s.rows
        }

    here, there = tables(mine), tables(other)
    return {k: title for title, ids in there.items() for k in ids - here.get(title, set())}


def _on_that_day(page: DataReport, key: str, behind: _Behind, path: str) -> str:
    """The address of those rows on that day's page. Beside another report's tables, one that shares its title is
    called something else there than on its own."""
    title, table = behind.section.title, behind.where.removeprefix("t-")
    part = "" if key == page.key else key
    here = next(
        (t for t, s in zip(views.table_slugs(page), page.sections, strict=True) if (s.title, s.part) == (title, part)),
        table,
    )
    params = [(name, re.sub(f"^{re.escape(table)}(?=[/:]|$)", here, value)) for name, value in behind.view.params()]
    return views.link(path, views.View.parse(params), views.anchor(here))


def _names(a: Section, b: Section) -> Callable[[Section, int], object]:
    """How a row is named: its first cell, or all those that name it when the first is shared."""
    cols = [c for c in b.named_by if c in b.columns and c in a.columns] or b.columns[:1]
    firsts = [str(s.rows[i][0]) for s in (a, b) for i in range(len(s.rows))]
    alone = len(cols) == 1 or max(Counter(firsts).values(), default=0) <= 2

    def name(section: Section, i: int) -> object:
        row = section.rows[i]
        if alone:
            return row[section.columns.index(cols[0])]
        return ", ".join(str(row[section.columns.index(c)]) for c in cols if str(row[section.columns.index(c)]))

    return name


def _pages(conn, tenant, own: DataReport, title: str) -> Callable[[object, object], object]:
    """A row's name as it opens its page today, by the row's id where the table keeps one: two devices can share a
    name. What has gone has no page to open, so it's plain words."""
    today = next((s for s in own.sections if s.title == title), None)
    ids = month_changes._ids(today) or []
    now, rows = TenantSnapshot(conn, tenant), dict(zip(ids, today.rows, strict=True)) if ids else {}

    def cell(key: object, name: object) -> object:
        here = next((v for v in rows.get(key, ()) if str(v) == str(name) and getattr(v, "page_href", "")), None)
        if here is not None:
            return here
        section = Section("", ["Name"], [[str(name)]])
        data_reports.link(now, [section])
        return section.rows[0][0]

    return cell


def _why(mine: Section, i: int, other: Section, j: int | None, columns: list[str], came: bool) -> str:
    """What else is known about a row that joined or left: what the column the figure counts by said on the other day,
    or that the row wasn't in the table at all. Not being listed any more isn't the same as being put right."""
    if j is None:
        return f"New in {other.title}" if came else f"No longer in {other.title}"
    said = []
    for c in columns:
        if c not in mine.columns or c not in other.columns:
            continue
        here, there = str(mine.rows[i][mine.columns.index(c)]), str(other.rows[j][other.columns.index(c)])
        if here != there:
            then, now = (there, here) if came else (here, there)
            said.append(f"{c}: {then or 'blank'}, now {now or 'blank'}")
    return "; ".join(said) or (f"Already in {mine.title}" if came else f"Still in {mine.title}")


# -- Secure Score --------------------------------------------------------------------------------------

LISTED_DAYS = 4  # how many of the marked days are named under the chart; each says its own on the chart


def score_marks(report: DataReport, snap: TenantSnapshot) -> str:
    """Secure Score's own chart with the days marked when the number of points to be had changed, and what changed
    under it: the score can fall on such a day with nothing turned off. "" when there's nothing to mark."""
    if report.key != "secure-score" or not report.chart:
        return ""
    last = report.generated_at.date().isoformat()
    kept = snap.conn.execute(
        "SELECT day, max_score FROM secure_score_days WHERE tenant_id = ? AND day <= ? AND max_score > 0 ORDER BY day",
        (snap.tenant["id"], last),
    ).fetchall()
    moved = {
        b["day"]: f"{round(a['max_score']):,} to {round(b['max_score']):,}"
        for a, b in pairwise(kept)
        if round(a["max_score"]) != round(b["max_score"])
    }
    drawn, marked = charts.mark_days(report.chart, {d: f"points to be had went from {w}" for d, w in moved.items()})
    if not marked:
        return ""
    newest = sorted(marked, reverse=True)
    said = [f"{day_words(date.fromisoformat(d), d[:4] != last[:4])} ({moved[d]})" for d in newest[:LISTED_DAYS]]
    more = f" and {len(newest) - LISTED_DAYS} earlier" if len(newest) > LISTED_DAYS else ""
    return (
        f'{drawn}<p class="chart-note"><span aria-hidden="true">\u25bc</span> Microsoft changed how many points there '
        f"are to be had: {', '.join(said)}{more}. The score can move on these days with nothing changed here.</p>"
    )
