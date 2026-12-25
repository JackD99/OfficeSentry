"""A report of events, day by day: how many on each of the last 30 days, and which days to look at.

``DAYS`` has the reports that open with one, because with sign-ins, admin changes, mail and files the question is which
day. A day with nothing on it is empty; a day there's no data for has a faint track, and can't be selected. Selecting a
day says what stood out on it, and opens exactly the rows it counts: those of the report's own table, or, for
sign-ins, which the report only has added up, the sign-ins themselves (``signin_list``).

Everything here is counted from the report as it was built for whoever is reading, or, for sign-ins, from the same
history the Activity history page reads.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from .. import adminactivity, events, signins
from ..snapshot import TenantSnapshot
from ..text import plural
from . import activity_history, charts, data_reports, file_activity, mail_flow, views
from .data_reports import DataReport, Rows, Section

SHOWN = 30
NAMED = 200  # sign-ins listed for one day
ENOUGH = 20  # messages in a day before the share that failed says anything
ESTABLISHED = 14  # days of sign-ins needed before a country counts as new


@dataclass
class Noted:
    """Something that stood out on a day: a name, and what about it."""

    name: object
    why: str = ""


@dataclass
class Day:
    day: date
    base: int = 0
    extra: int = 0
    read: bool = True  # False when there's no data for it
    words: str = ""
    marks: list[Noted] = field(default_factory=list)  # why the day is marked


@dataclass
class Days:
    """Thirty days of a report, oldest first."""

    title: str
    base: str  # the legend: "Got in"
    extra: str  # "" when there's one kind
    mark: str  # what a mark over a day means
    days: list[Day]
    marked: str  # the heading over what a marked day has
    tone: str = "bad"  # what the second kind is drawn in: "bad" for failures, "2" for another kind
    rows: Rows | None = None  # the rows it counts, before the day is chosen
    column: str = ""  # their date column

    def rows_on(self, day: date) -> Rows | None:
        if self.rows is None:
            return None
        return Rows(self.rows.table, self.rows.where, age=(self.column, day.isoformat()))


def _table(report: DataReport, title: str) -> Section | None:
    return next((s for s in report.sections if s.title == title and not s.unmade), None)


def _window(report: DataReport) -> list[date]:
    last = report.generated_at.date()
    return [last - timedelta(days=n) for n in range(SHOWN - 1, -1, -1)]


def _by_day(section: Section, column: str) -> dict[date, list[int]]:
    """The places in the table of each day's rows."""
    at = section.columns.index(column)
    out: dict[date, list[int]] = defaultdict(list)
    for i, row in enumerate(section.rows):
        if d := views.as_date(row[at]):
            out[d].append(i)
    return out


def _noted(section: Section | None, column: str, name: str, who: str, why: str) -> dict[date, list[Noted]]:
    """The rows of a table of things to look at, by day."""
    if section is None:
        return {}
    name_at, who_at, why_at = (section.columns.index(c) for c in (name, who, why))
    return {
        d: [Noted(section.rows[i][name_at], _said(section.rows[i][who_at], section.rows[i][why_at])) for i in found]
        for d, found in _by_day(section, column).items()
    }


def _said(who: object, why: object) -> str:
    return f"By {who}. {why}" if str(who or "") else str(why)


# -- Sign-in activity ----------------------------------------------------------------------------------


def _sign_ins(report: DataReport, snap: TenantSnapshot) -> Days | None:
    window, tenant = _window(report), snap.tenant["id"]
    source = activity_history._source(snap.conn, tenant, "signins", "sign-in")
    covered = activity_history._covered_days(source, window[0], window[-1])
    if not covered:
        return None
    first, last = window[0].isoformat(), window[-1].isoformat()
    totals = {t.period: t for t in events.totals(snap.conn, tenant, first, last)[0]}
    new = _new_countries(snap, source.since, window)
    days = []
    for d in window:
        t = totals.get(d.isoformat()) or events.Totals(d.isoformat())
        words = f"{t.succeeded:,} got in, {t.failed:,} failed"
        if t.interrupted:
            words += f", {t.interrupted:,} stopped at a prompt"
        days.append(Day(d, t.succeeded, t.failed, d.isoformat() in covered, words, new.get(d, [])))
    return Days(
        f"Sign-ins by day, last {SHOWN} days",
        "Got in",
        "Failed",
        "First time from that country",
        days,
        "First time from that country",
    )


def _new_countries(snap: TenantSnapshot, since: date, window: list[date]) -> dict[date, list[Noted]]:
    """Who first got in from a country nobody had got in from before, by day. Only once there's a fortnight of
    sign-ins to call "before"."""
    conn, tenant = snap.conn, snap.tenant["id"]
    settled = max(since + timedelta(days=ESTABLISHED), window[0]).isoformat()
    first: dict[str, str] = {}
    for day, country in events.countries_by_day(conn, tenant, since.isoformat(), window[-1].isoformat()):
        first.setdefault(country, day)
    out = {}
    for day in {d for d in first.values() if d >= settled}:
        here = {(r.user, r.country) for r in events.daily_between(conn, tenant, day, day) if r.succeeded}
        out[date.fromisoformat(day)] = [
            Noted(who, f"From {where}") for who, where in sorted(here, key=str) if first.get(where) == day
        ]
    return out


@dataclass
class SignIn:
    at: str
    who: str
    app: str
    country: str
    result: str
    failed: bool


def signin_list(conn, tenant_id: int, day: date) -> list[SignIn]:
    """The sign-ins a day of the graph counts, newest first."""
    start = datetime.combine(day, time(), UTC)
    out = []
    for s in events.signins_between(conn, tenant_id, start, start + timedelta(seconds=events.DAY - 1)):
        if not s.get("isInteractive"):
            continue
        status = s.get("status") or {}
        error = signins.code(status.get("errorCode"))
        out.append(
            SignIn(
                s["createdDateTime"][11:16],
                s.get("userPrincipalName") or s.get("userId") or "Unknown",
                s.get("appDisplayName") or "Unknown app",
                signins.country((s.get("location") or {}).get("countryOrRegion")),
                signins.meaning(error, status.get("failureReason")),
                signins.outcome(error) == "failure",
            )
        )
    return out


def _open_people(snap: TenantSnapshot, noted: list[Noted]) -> None:
    """Their names open their pages, as in the report's tables."""
    people = Section("", ["Account"], [[n.name] for n in noted])
    data_reports.link(snap, [people])
    for n, row in zip(noted, people.rows, strict=True):
        n.name = row[0]


def failures(found: list[SignIn]) -> list[Noted]:
    """Who failed to sign in, the most first, and why it was mostly."""
    reasons: dict[str, Counter] = defaultdict(Counter)
    for s in found:
        if s.failed:
            reasons[s.who][s.result] += 1
    ranked = sorted(reasons.items(), key=lambda kv: (-kv[1].total(), kv[0].lower()))
    return [Noted(who, f"{plural(n.total(), 'time')}: {n.most_common(1)[0][0]}") for who, n in ranked]


# -- Reports whose own table has a row for each event ----------------------------------------------------


def _admin(report: DataReport, snap: TenantSnapshot) -> Days | None:
    when = "When (UTC)"
    every = _table(report, "All admin changes")
    if every is None:
        return None
    window, found = _window(report), _by_day(every, when)
    source = activity_history._source(snap.conn, snap.tenant["id"], "audits", "directory audit event")
    covered = activity_history._covered_days(source, window[0], window[-1])
    kept = _snapshot_days(snap, window[-1])  # what the last collection read itself
    review = _noted(_table(report, "Changes to review"), when, "Change", "By", "Why it matters")
    days = [
        Day(
            d,
            len(found.get(d, ())),
            0,
            d.isoformat() in covered or d in kept or d in found,
            plural(len(found.get(d, ())), "change"),
            review.get(d, []),
        )
        for d in window
    ]
    return Days(
        f"Admin changes by day, last {SHOWN} days",
        "Changes",
        "",
        "Something to review",
        days,
        "To review",
        rows=Rows(every.title),
        column=when,
    )


def _snapshot_days(snap: TenantSnapshot, last: date) -> set[date]:
    stored = (snap.objects("admin_activity", "audit_window") or [None])[0]
    if not stored:
        return set()
    return {last - timedelta(days=n) for n in range(adminactivity.covered_days(stored))}


def _mail(report: DataReport, snap: TenantSnapshot) -> Days | None:
    daily = _table(report, mail_flow.DAILY)
    if daily is None:
        return None
    found = _by_day(daily, "Date")
    at = {word: daily.columns.index(word) for word in ("Delivered", "Junk", "Quarantined", "Failed")}
    days = []
    for d in _window(report):
        n = {word: sum(daily.rows[i][c] for i in found.get(d, ())) for word, c in at.items()}
        total = sum(n.values())
        marks = []
        if total >= ENOUGH and n["Failed"] / total > mail_flow.FAILED_SHARE:
            marks = [Noted(f"{n['Failed'] / total:.0%} of the day's mail failed")]
        words = ", ".join(f"{v:,} {word.lower()}" for word, v in n.items() if v or word in ("Delivered", "Failed"))
        days.append(Day(d, n["Delivered"], n["Failed"], d in found, words, marks))
    return Days(
        f"Mail by day, last {SHOWN} days",
        "Delivered",
        "Failed",
        f"Over {mail_flow.FAILED_SHARE:.0%} failed",
        days,
        "Worth a look",
        rows=Rows(daily.title),
        column="Date",
    )


def _files(report: DataReport, snap: TenantSnapshot) -> Days | None:
    when = "When (UTC)"
    files = _table(report, "Files")
    feed = (snap.objects("audit_activity", "audit_feed") or [None])[0]
    if files is None or feed is None:
        return None
    gone = {file_activity.operations.label(o) for o in file_activity.operations.DELETES}
    what, taken = files.columns.index("What"), "File downloaded"
    found = _by_day(files, when)
    attention = _noted(_table(report, "Needs attention"), when, "What", "Who", "Why it matters")
    since = views.as_date(str(feed.get("historyFrom") or "")[:10])
    lost = [(lo[:10], hi[:10]) for _, lo, hi in feed.get("lost") or []]
    days = []
    for d in _window(report):
        n = Counter(str(files.rows[i][what]) for i in found.get(d, ()))
        deleted = sum(n[w] for w in gone)
        missing = (since is not None and d < since) or any(lo < d.isoformat() < hi for lo, hi in lost)
        words = f"{n[taken]:,} downloaded, {deleted:,} deleted"
        days.append(Day(d, n[taken], deleted, not missing, words, attention.get(d, [])))
    return Days(
        f"Files by day, last {SHOWN} days",
        "Downloaded",
        "Deleted",
        "Something that needs attention",
        days,
        "Needs attention",
        tone="2",
        rows=Rows(files.title, {"What": sorted({*gone, taken})}),
        column=when,
    )


DAYS: dict[str, Callable[[DataReport, TenantSnapshot], Days | None]] = {
    "sign-ins": _sign_ins,
    "admin-activity": _admin,
    "mail-flow": _mail,
    file_activity.KEY: _files,
}


def build(report: DataReport, snap: TenantSnapshot) -> Days | None:
    """The report's days, or None when it isn't one that has them or there's nothing to draw."""
    make = DAYS.get(report.key)
    days = make(report, snap) if make and not report.unavailable else None
    return days if days and any(d.base or d.extra for d in days.days) else None


# -- As a page draws it --------------------------------------------------------------------------------


@dataclass
class Picked:
    """The day someone selected."""

    day: date
    words: str
    marked: list[Noted]
    failed: list[Noted] = field(default_factory=list)
    rows: str = ""  # where the rows it counts are, and what the link says
    rows_words: str = ""
    listed: list[SignIn] = field(default_factory=list)  # or the sign-ins themselves
    unnamed: str = ""  # how many failed, for someone who may not see who did what on a day
    total: int = 0


@dataclass
class Stop:
    """A day that can be selected."""

    day: date
    words: str
    href: str
    marked: bool
    selected: bool = False

    @property
    def said(self) -> str:
        return f"{on(self.day)}: {self.words}"


@dataclass
class Opened:
    """The days as a page draws them."""

    days: Days
    wide: str
    narrow: str
    stops: list[Stop]  # newest first
    picked: Picked | None = None

    @property
    def later(self) -> Stop | None:
        return self._beside(-1)

    @property
    def earlier(self) -> Stop | None:
        return self._beside(1)

    def _beside(self, step: int) -> Stop | None:
        at = next((i for i, s in enumerate(self.stops) if s.selected), None)
        return self.stops[at + step] if at is not None and 0 <= at + step < len(self.stops) else None


def on(d: date) -> str:
    return f"{d.day} {d:%B}"


def open_days(
    report: DataReport,
    snap: TenantSnapshot,
    *,
    link: Callable[[date], str],
    rows_link: Callable[[Rows], str],
    each: bool,
    day: date | None = None,
) -> Opened | None:
    """``link(day)`` is the address with that day selected and ``rows_link`` the one that shows some rows of the
    report. ``each`` when whoever is reading may see sign-ins one by one, as on the Activity history page: anyone else
    gets how many failed and which countries were new, and no names."""
    days = build(report, snap)
    if days is None:
        return None
    chosen = next((d for d in days.days if d.day == day and d.read), None)
    stops = [Stop(d.day, d.words, link(d.day), bool(d.marks), d is chosen) for d in reversed(days.days) if d.read]
    wide, narrow = (
        charts.event_days(
            [
                (d.day, d.base, d.extra, d.read, bool(d.marks), f"{on(d.day)}: {d.words if d.read else 'no data'}")
                for d in days.days
            ],
            label=f"{days.title}. {_summary(days)}",
            tone=days.tone,
            selected=chosen.day if chosen else None,
            size=size,
        )
        for size in (charts.WIDE_DAYS, charts.NARROW_DAYS)
    )
    out = Opened(days, wide, narrow, stops)
    if chosen:
        out.picked = Picked(chosen.day, chosen.words, chosen.marks)
        if rows := days.rows_on(chosen.day):
            _table_rows(out.picked, report, rows, rows_link)
        else:
            _sign_in_rows(out.picked, chosen, snap, each)
    return out


def _summary(days: Days) -> str:
    base, extra = sum(d.base for d in days.days), sum(d.extra for d in days.days)
    said = f"{base:,} {days.base.lower()}" + (f" and {extra:,} {days.extra.lower()}" if days.extra else "")
    marked = [on(d.day) for d in days.days if d.marks]
    return f"{said}. {days.mark}: {', '.join(marked)}." if marked else f"{said}."


def _table_rows(picked: Picked, report: DataReport, rows: Rows, rows_link: Callable[[Rows], str]) -> None:
    view, where = views.rows_view(report, rows)
    if not where:
        return
    index = [s.title for s in report.sections].index(rows.table)
    table = views.table_slugs(report)[index]
    n = len(views.rows_shown(report.sections[index], table, view, report.generated_at.date()))
    picked.total = n
    if n:
        picked.rows = rows_link(rows)
        picked.rows_words = f"Show {'the row' if n == 1 else f'the {n:,} rows'} for {on(picked.day)}"


def _sign_in_rows(picked: Picked, day: Day, snap: TenantSnapshot, each: bool) -> None:
    if not each:
        where = Counter(n.why.removeprefix("From ") for n in picked.marked)
        picked.marked = [Noted(country, plural(n, "account")) for country, n in sorted(where.items())]
    found = signin_list(snap.conn, snap.tenant["id"], picked.day)
    if snap.as_of:
        found = [s for s in found if f"{picked.day.isoformat()}T{s.at}" <= snap.as_of[:16]]
    picked.total = len(found)
    if sum(s.failed for s in found) != day.extra:
        return  # what was kept of each sign-in doesn't come to the day's count, so it isn't listed as if it did
    failed = failures(found)
    if not each:
        picked.unnamed = f"{plural(len(failed), 'account')} failed to sign in." if failed else ""
        return
    picked.failed = failed
    _open_people(snap, [*picked.failed, *picked.marked])
    picked.listed = found[:NAMED]
