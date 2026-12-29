"""Monthly Security & Licensing Review: the flagship per-tenant report.

``build()`` turns stored snapshots into a plain data structure; renderers
(HTML, PDF, XLSX) only format it. Nothing here calls Microsoft.
"""

from __future__ import annotations

import json
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from itertools import accumulate

from .. import client_portal, day_pictures, first_read, first_reports, grades, mfa_people
from ..changes import Change, all_changes
from ..checks import SEVERITY_RANK, Finding, RuleResult, evaluate
from ..codeversion import code_version as _code_version
from ..collectors import REGISTRY, core
from ..db import try_write, utcnow
from ..devices import parse_day
from ..findings import (
    CLOSED,
    ENDED,
    OPEN_FROM,
    OPENED,
    WAS_OPEN,
    acceptances,
    accepted_at,
    finding_key,
    judged_at,
    lifecycle_map,
    resolved_since,
    standing,
)
from ..licences import (
    LicenceSummary,
    chosen_margin,
    licence_summary,
    load_prices,
    price_fingerprint,
    shared_needing_licence,
    trials_readable,
)
from ..severity import PROBLEMS
from ..snapshot import TenantSnapshot, Watching
from ..text import plural
from .charts import line_chart, month_columns
from .known import Known

TITLE = "Monthly Security & Licensing Review"
# The review without its appendix: the two summary pages, as its own report a plan or schedule can send.
SUMMARY_KEY = "review-summary"
SUMMARY_TITLE = "Monthly review: summary only"
SUMMARY_STEM = "security-review-summary"
STALE_AFTER = timedelta(hours=36)  # data older than this is flagged in the report
PERIOD = timedelta(days=30)  # the same as What changed and what a report says (``month_changes.DEFAULT_DAYS``)
SPARK_DAYS = 90  # how far back a figure's sparkline goes
TREND_MONTHS = 12  # months in the summary's "found and fixed" chart
MIN_CHART_MONTHS = 6  # columns it keeps for a client with less history
ISO = "%Y-%m-%dT%H:%M:%SZ"


@dataclass
class Kpi:
    key: str
    label: str
    value: float | None
    unit: str = ""
    previous: float | None = None
    better: str = "up"  # which direction is good: up | down | none (neither, so a change is neutral)
    note: str = ""
    history: list = field(default_factory=list)  # [[day, value], ...] for a sparkline: the last 90 days, oldest first

    @property
    def spark(self) -> list[float]:
        return [v for _, v in self.history]

    @property
    def spark_label(self) -> str:
        if len(self.history) < 3:
            return ""
        unit = "%" if self.unit == "%" else ""
        first, last = self.history[0], self.history[-1]
        day = date.fromisoformat(first[0])
        return f"{self.label} since {day.day} {day:%b %Y}: from {first[1]:g}{unit} to {last[1]:g}{unit}"

    @property
    def delta(self) -> float | None:
        if self.value is None or self.previous is None:
            return None
        return round(self.value - self.previous, 1)

    @property
    def unchanged(self) -> bool:
        """The same as at the start of the period. A figure there's no value for now hasn't stayed the same."""
        return self.delta == 0

    @property
    def shown_note(self) -> str:
        """The note for under the figure: nothing when the note stands in for the figure itself."""
        return "" if self.key == "waste" and self.value is None else self.note

    @property
    def trend(self) -> str:
        d = self.delta
        if not d or self.better == "none":
            return "flat"
        good = (d > 0) == (self.better == "up")
        return "better" if good else "worse"


@dataclass
class Freshness:
    title: str
    finished_at: str | None
    status: str | None
    stale: bool

    @property
    def partial(self) -> bool:
        """Collected, with part of it missing (``CollectContext.warn``)."""
        return self.status == "partial"


@dataclass
class MonthCount:
    """Findings found (first seen or back again) and fixed in one calendar month; None before collection began."""

    month: date  # the first day
    found: int | None
    fixed: int | None
    by_check: dict[str, tuple[int, int]] = field(default_factory=dict)  # each check's part of (found, fixed)

    def without(self, checks: set[str]) -> MonthCount:
        """The month less what these checks found and had fixed."""
        gone = [self.by_check[key] for key in checks if key in self.by_check]
        if not gone:
            return self
        return MonthCount(
            self.month,
            self.found - sum(found for found, _ in gone),
            self.fixed - sum(fixed for _, fixed in gone),
            {key: counts for key, counts in self.by_check.items() if key not in checks},
        )


@dataclass
class FixedGroup:
    """The findings of one check fixed in the period, for "What we did this month"."""

    key: str
    title: str
    severity: str
    subjects: list[str]
    still_open: int = 0  # what the check still finds, so "fixed" beside its title doesn't read as all of it


@dataclass
class Withheld:
    """What the client's copy leaves out of what was found (``leave_out``). A copy says that something was left out
    (``summary.LEFT_OUT``) and is never called clear on the strength of it, but never says what. ``results`` is
    for the grade, which must stay true whatever is left out. Anything that counts them would say how many were."""

    worst: str  # the severity of the most serious open problem left out
    results: list[RuleResult] = field(repr=False)  # every check, as the team sees them

    def worse_than(self, severity: str | None) -> bool:
        """Whether something left out is more serious than ``severity``, the worst that's shown (None: nothing is)."""
        return severity is None or SEVERITY_RANK.get(self.worst, 9) < SEVERITY_RANK.get(severity, 9)


@dataclass
class Report:
    title: str
    tenant: dict
    generated_at: datetime
    currency: str
    kpis: list[Kpi]
    results: list[RuleResult]
    licences: LicenceSummary
    secure_score_chart: str
    freshness: list[Freshness]
    counts: dict = field(default_factory=dict)
    period_start: datetime | None = None
    changes: list[Change] = field(default_factory=list)
    resolved: list = field(default_factory=list)  # findings rows resolved in the period
    accepted: list[tuple[RuleResult, Finding, object]] = field(default_factory=list)
    new_count: int = 0
    # Whether it's the client's first report, set out as a starting point, or its second (first_reports.py).
    stage: first_reports.Stage | None = None
    first_report: bool = False  # history starts inside this period, so there's nothing to compare with
    never_read: bool = False  # nothing has ever been collected for the client
    secure_score: list = field(default_factory=list)  # (day, percent), what ``secure_score_chart`` is drawn from
    months: list[MonthCount] = field(default_factory=list)  # oldest first, ending with this month
    fixed: list[FixedGroup] = field(default_factory=list)  # most fixed first
    read_at: Callable[[str], str | None] | None = None  # a check's key -> when the data behind it was collected
    known: Known | None = None  # what the client's reports already say about what it would be asked (``asks``)
    # Against what the client was promised (``our_standard.InReview``), when its review is to say so.
    standard: object | None = None
    withheld: Withheld | None = None  # the client's copy only: open problems it leaves out
    as_approved: bool = False  # a copy approved before there were lines beside the grade: it has none (``client_copy``)
    # The client's one verdict, from everything that was found, and what was done about it (``grades.py``). A copy that
    # leaves something out has the same ones, and only names what it shows.
    graded: grades.Grade | None = None
    progress: grades.Progress | None = None
    grade_shown: bool = False  # whether this client's copies say its grade

    @property
    def judged(self) -> list[RuleResult]:
        """The results a grade is worked out from: every check, so leaving a problem out never improves it."""
        return self.withheld.results if self.withheld else self.results

    @property
    def months_chart(self) -> str:
        """Found and fixed by month, once there are two months with data; "" before."""
        return self.months_columns()

    def months_columns(self, height: int = 170, width: int = 640) -> str:
        """``months_chart`` drawn ``height`` high (the two-page summary draws it lower, to stay two pages). A narrower
        drawing has larger words once it fills its place."""
        known = [m for m in self.months if m.found is not None]
        if len(known) < 2:
            return ""
        # Months before the first collection are left out, keeping at least six columns so a new client's
        # chart isn't two giant slots.
        shown = self.months[min(self.months.index(known[0]), max(len(self.months) - MIN_CHART_MONTHS, 0)) :]
        return month_columns(
            [(m.month, m.found, m.fixed) for m in shown],
            label=f"Findings found and fixed each month since {known[0].month:%B %Y}",
            series=("Found", "Fixed"),
            height=height,
            width=width,
        )

    @property
    def failing(self) -> list[RuleResult]:
        return sorted(
            (r for r in self.results if r.status == "fail"),
            key=lambda r: (SEVERITY_RANK.get(r.severity or "info", 9), r.category, r.title),
        )

    @property
    def new_findings(self) -> list[tuple[RuleResult, Finding]]:
        """The findings first seen (or back) in the period, most severe first: the ``new_count`` items."""
        found = [(r, f) for r in self.results for f in r.findings if f.new]
        return sorted(found, key=lambda rf: SEVERITY_RANK.get(rf[1].severity or "info", 9))

    def checked_on(self, r: RuleResult) -> str | None:
        """When the data behind a check's result was collected (the oldest of what it reads), or None when it
        couldn't be checked again on the latest data, so nothing old is dated as if it were new."""
        return self.read_at(r.key) if self.read_at and r.status == "fail" and not r.unconfirmed else None

    @property
    def ran(self) -> int:
        """How many checks could run. With none, the counts are all zero because nothing was looked at, not
        because nothing was found, so pages show them as not checked."""
        return len(self.results) - len(self.unavailable)

    @property
    def known_counts(self) -> dict:
        """``counts`` without the severities at 0 when most checks couldn't run (``open_counts``)."""
        return open_counts(self._checked_row) or {}

    @property
    def checks_note(self) -> str:
        """Why the counts may be missing some findings (``checks_note``), or ""."""
        return checks_note(self._checked_row)

    @property
    def _checked_row(self) -> dict:
        return {"counts": self.counts, "checked": self.ran, "unavailable": len(self.unavailable)}

    @property
    def open_count(self) -> int:
        """Every open finding, accepted risks aside: the rows of the Findings page's first table."""
        return sum(self.counts.values())

    @property
    def unchecked_count(self) -> int:
        """Of ``open_count``, those left open under checks that couldn't run on the latest data."""
        return sum(len(r.findings) for r in self.unavailable)

    @property
    def passing(self) -> list[RuleResult]:
        return [r for r in self.results if r.status == "pass"]

    @property
    def unavailable(self) -> list[RuleResult]:
        return [r for r in self.results if r.status == "unavailable"]


def _value_on_or_before(history: list[tuple[str, float]], when: datetime) -> float | None:
    cutoff = when.strftime("%Y-%m-%dT%H:%M:%SZ")
    earlier = [v for ts, v in history if ts <= cutoff]
    return earlier[-1] if earlier else None


USERS_NOT_READ = "Users not collected yet"  # why licence waste has no figure


def _waste_note(licences: LicenceSummary) -> str:
    if not licences.lines:
        return ""
    if not licences.users_known:
        return USERS_NOT_READ
    if not licences.trials_known:
        return "Trial status wasn't read"
    if licences.monthly_waste is None and licences.wasted_units:
        return "Not priced"
    if licences.unpriced_waste_units:
        return f"{plural(licences.unpriced_waste_units, 'unpriced licence')} not counted"
    return ""


def _kpi(snap: TenantSnapshot, key: str, label: str, now: datetime, start: datetime, **kwargs) -> Kpi:
    """The figure now, and ``previous`` as it stood at the start of the period (``start``)."""
    history = snap.history(key)
    value = snap.metric(key)
    previous = _value_on_or_before(history, start)
    since = (now - timedelta(days=SPARK_DAYS)).strftime(ISO)
    daily = {ts[:10]: v for ts, v in history if ts >= since}  # each day's last value
    return Kpi(key, label, value, previous=previous, history=[[d, daily[d]] for d in sorted(daily)], **kwargs)


def _mfa_note(snap: TenantSnapshot) -> str:
    """What the figure for MFA leaves out because nobody can say whose it is."""
    found = mfa_people.of(snap)
    return found.aside if found and found.checked else ""


def _secure_score_points(snap: TenantSnapshot) -> list[tuple[date, float]]:
    """Microsoft's own daily history (up to 90 days) plus every score we've stored."""
    points: dict[date, float] = {}
    for ts, value in snap.history("secure_score.pct"):
        points[date.fromisoformat(ts[:10])] = value
    for row in snap.objects("secure_score", "secure_score_daily") or []:
        day, current, most = parse_day(row.get("date")), row.get("currentScore"), row.get("maxScore")
        if day and most and current is not None and (not snap.as_of or day.isoformat() <= snap.as_of[:10]):
            points.setdefault(day, round(100 * current / most, 1))
    return sorted(points.items())


def setting(conn, key: str, default: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def _baseline_end(conn, tenant_id: int, now: datetime) -> str:
    """End of the tenant's first collection window; findings seen before it aren't new."""
    ended = first_read.ends(conn, [tenant_id]).get(tenant_id)
    return ended or (now + first_read.LASTS).strftime(ISO)


def _month_starts(now: datetime, count: int) -> list[date]:
    first = date(now.year, now.month, 1)
    out = [first]
    while len(out) < count:
        d = out[-1]
        out.append(date(d.year - (d.month == 1), 12 if d.month == 1 else d.month - 1, 1))
    return out[::-1]


def found_and_fixed(conn, tenant_id: int, now: datetime, baseline_end: str, months: int = TREND_MONTHS):
    """``MonthCount`` per calendar month, the last ``months`` up to this one. A finding counts as found in the
    month it was first seen (after the first collection's baseline) or came back, and fixed in the month it was
    resolved. Months before the first collection have no data."""
    starts = _month_starts(now, months)
    since = datetime(starts[0].year, starts[0].month, 1, tzinfo=UTC).strftime(ISO)
    rows = conn.execute(
        "SELECT rule_key, first_seen, reopened_at, resolved_at, check_update FROM findings WHERE tenant_id = ?"
        " AND (first_seen >= ? OR reopened_at >= ? OR resolved_at >= ?)",
        (tenant_id, since, since, since),
    ).fetchall()
    found: dict[str, Counter] = {}  # month: how many by check
    fixed: dict[str, Counter] = {}
    for r in rows:
        if r["first_seen"] > baseline_end and r["check_update"] != OPENED:
            found.setdefault(r["first_seen"][:7], Counter())[r["rule_key"]] += 1
        if r["reopened_at"]:
            found.setdefault(r["reopened_at"][:7], Counter())[r["rule_key"]] += 1
        if r["resolved_at"] and r["check_update"] not in (CLOSED, ENDED):
            fixed.setdefault(r["resolved_at"][:7], Counter())[r["rule_key"]] += 1
    began = (datetime.fromisoformat(baseline_end.replace("Z", "+00:00")) - first_read.LASTS).strftime("%Y-%m")
    out = []
    for start in starts:
        key = f"{start:%Y-%m}"
        known = key >= began and key <= now.strftime("%Y-%m")
        if not known:
            out.append(MonthCount(start, None, None))
            continue
        came, went = found.get(key, Counter()), fixed.get(key, Counter())
        by_check = {check: (came[check], went[check]) for check in came.keys() | went.keys()}
        out.append(MonthCount(start, came.total(), went.total(), by_check))
    return out


def told_apart(resolved, results: list[RuleResult]) -> list[dict]:
    """The period's resolved findings, saying which share their name with one that's still open: a folder or a person of
    the same name can have been put right since."""
    still = {(r.key, f.subject) for r in results for f in getattr(r, "findings", ())}
    return [
        {**row, "subject": f"{row['subject']}, an earlier one of the same name"}
        if (row["rule_key"], row["subject"]) in still
        else dict(row)
        for row in resolved
    ]


def fixed_groups(resolved, results: list[RuleResult]) -> list[FixedGroup]:
    """The period's resolved findings by check, most fixed first, then most severe."""
    names = {r.key: r.problem for r in results}
    left = {r.key: len(getattr(r, "findings", ())) for r in results}
    groups: dict[str, FixedGroup] = {}
    for row in resolved:
        g = groups.get(row["rule_key"])
        if g is None:
            title = names.get(row["rule_key"], row["rule_key"].replace("_", " ").capitalize())
            g = groups[row["rule_key"]] = FixedGroup(
                row["rule_key"], title, row["severity"], [], left.get(row["rule_key"], 0)
            )
        elif SEVERITY_RANK.get(row["severity"], 9) < SEVERITY_RANK.get(g.severity, 9):
            g.severity = row["severity"]
        g.subjects.append(row["subject"])
    return sorted(groups.values(), key=lambda g: (-len(g.subjects), SEVERITY_RANK.get(g.severity, 9), g.title))


def build(
    conn, tenant, now: datetime | None = None, since: datetime | None = None, period: str | None = None
) -> Report:
    """The month's review. ``since`` starts the period somewhere else than 30 days ago (a quarterly review
    compares with the start of its quarter): what is new, fixed and changed, and each figure's change. ``period`` is the
    one an email or a month's approval is for (``first_reports.stage``)."""
    from . import our_standard  # it imports the pages over every client, which import this module

    now = now or datetime.now(UTC)
    snap = TenantSnapshot(conn, tenant)
    results = standing(snap, now)
    by_key = {r.key: r for r in results}
    period_start = since or now - PERIOD
    since = period_start.strftime(ISO)
    baseline_end = _baseline_end(conn, tenant["id"], now)
    first_report = baseline_end > since

    # Apply lifecycle: mark new findings, move accepted risks out of the totals.
    lifecycle = lifecycle_map(conn, tenant["id"], now)
    accepted = []
    for r in results:
        active = []
        for f in r.findings:
            life = lifecycle.get((r.key, finding_key(f)))
            if life and life.accepted:
                accepted.append((r, f, life))
                continue
            if life is None:  # not synced into findings yet: new unless still in the baseline window
                f.new = now.strftime(ISO) > baseline_end
            else:
                f.new = life.is_new_since(since) and (
                    life.first_seen > baseline_end or (life.reopened_at or "") >= since
                )
            active.append(f)
        if r.status == "fail" and not active:
            r.status = "accepted"
        r.summary, r.findings = r.summary_of(active), active

    skus = snap.objects("tenant_profile", "subscribed_sku") or []
    users = snap.objects("users", "user")
    subscriptions = snap.objects("tenant_profile", "company_subscription")
    licences = licence_summary(
        skus,
        users,
        load_prices(conn, snap.tenant),
        snap.read_at("users", now),
        subscriptions,
        shared_needing_licence(snap),
        trials_known=trials_readable(snap),
        users_known=users is not None,
    )

    stale = by_key["stale_users"]
    kpis = [
        _kpi(snap, "secure_score.pct", "Secure Score", now, period_start, unit="%"),
        _kpi(snap, "mfa.registered_pct", "Users with MFA", now, period_start, unit="%", note=_mfa_note(snap)),
        _kpi(snap, "admins.privileged_principals", "Privileged accounts", now, period_start, better="down"),
        _kpi(snap, "users.licensed", "Licensed users", now, period_start, better="none"),
        Kpi(
            "stale",
            "Inactive accounts",
            None if stale.status == "unavailable" else len(stale.findings),
            better="down",
            # Why it's missing, in the check's words: users not collected yet, or no Entra ID P1 for sign-ins.
            note=(stale.summary or "Not available") if stale.status == "unavailable" else "",
        ),
        Kpi(
            "waste",
            "Licence waste / month",
            licences.monthly_waste if licences.lines else None,
            unit="currency",
            better="down",
            note=_waste_note(licences),
        ),
    ]

    freshness = []
    for key, cls in ((k, REGISTRY[k]) for k in core()):
        run = snap.runs.get(key)
        finished = snap.last_read(key)
        is_stale = finished is None or datetime.fromisoformat(finished.replace("Z", "+00:00")) < now - STALE_AFTER
        freshness.append(Freshness(cls.title, finished, run["status"] if run else None, is_stale))

    points = _secure_score_points(snap)
    counts = {s: 0 for s in SEVERITY_RANK}
    new_count = 0
    for r in results:
        for f in r.findings:
            counts[f.severity] += 1
            new_count += f.new

    resolved = told_apart(resolved_since(conn, tenant["id"], since), results)
    graded = grades.of(conn, results, accepted=[(r.key, f) for r, f, _ in accepted])
    portal = client_portal.for_tenant(conn, tenant["id"])
    return Report(
        title=TITLE,
        tenant=dict(tenant),
        generated_at=now,
        currency=setting(conn, "currency", "GBP"),
        kpis=kpis,
        results=results,
        licences=licences,
        secure_score_chart=line_chart(points, label="Secure Score over time"),
        secure_score=points,
        freshness=freshness,
        counts=counts,
        period_start=period_start,
        changes=all_changes(conn, tenant["id"], since),
        resolved=resolved,
        accepted=accepted,
        new_count=new_count,
        stage=first_reports.stage(conn, tenant["id"], now, period),
        first_report=first_report,
        never_read=not first_read.ends(conn, [tenant["id"]]),
        months=found_and_fixed(conn, tenant["id"], now, baseline_end),
        fixed=fixed_groups(resolved, results),
        read_at=lambda key: _read_at(snap, key, judged_at(conn, tenant["id"], now)),
        # Only the reports picked for the client, so that every copy asks the same.
        known=Known(snap, now, portal.shows_report),
        standard=our_standard.for_review(conn, snap, results, accepted, now),
        graded=graded,
        progress=grades.progress(conn, tenant["id"], graded, now),
        grade_shown=portal.shows_page("grade") and grades.shown_to_clients(conn),
    )


def _read_at(snap: TenantSnapshot, key: str, now: datetime) -> str | None:
    """When the oldest of the data check ``key`` reads was collected: the check is run again, watched. Only the few
    checks a review leads with are asked about, so the rest cost nothing."""
    watched = Watching(snap)
    evaluate(watched, now, only={key})
    return min((at for c in watched.read if (at := snap.last_read(c))), default=None)


def seen_by(report: Report, opens: Callable[[str], bool]) -> Report:
    """The report for a reader who may not open every report picked for the client: what it asks then rests only on
    those they may."""
    return replace(report, known=report.known and report.known.only(opens))


# The checks that name who has no MFA. Leaving one out leaves out who set it up or lost it as well, which says the same.
MFA_CHECKS = frozenset({"admin_mfa", "users_mfa_registered"})


def worst_open(r: RuleResult) -> str | None:
    """The severity of a check's most serious open problem, or None when it has none ("info" is only a note)."""
    return min(
        (f.severity for f in r.findings if f.severity in PROBLEMS), key=lambda s: SEVERITY_RANK.get(s, 9), default=None
    )


def client_copy(report: Report, month: dict) -> Report:
    """The report as the client gets it, for a month from ``month_end.report_context``: less what's left out, and saying
    so, except in a month approved before copies said it, which stays as it was approved. One approved before grades
    counted more keeps the grade it had by the rules then. Neither has the lines beside the grade: nobody approved them,
    and without ``withheld`` they'd name what was left out."""
    out = leave_out(report, month.get("hidden"))
    if out.graded and out.graded.since and (month.get("approved_at") or "~") < out.graded.since:
        out = replace(out, graded=out.graded.other or out.graded, as_approved=True)
    return out if month.get("says_left_out", True) else replace(out, withheld=None, as_approved=True)


def leave_out(report: Report, hidden) -> Report:
    """The report without what a month-end reviewer left out of the client's copy (``month_end.hidden``):
    ``check:<key>`` drops that check everywhere (lists, counts, the summary, months, what changed, was fixed and
    accepted) and ``kpi:<key>`` drops a key figure. ``part:standard`` drops the client's standard, which the workbook
    has as well. Other items (parts of the report, recommendations) are the templates'.
    Open problems that go are remembered, without their names, in ``withheld``.
    Returns the same report when nothing applies; never changes the one it's given."""
    hidden = set(hidden or ())
    checks = {item[6:] for item in hidden if item.startswith("check:")}
    kpis = {item[4:] for item in hidden if item.startswith("kpi:")}
    standard = None if "part:standard" in hidden else report.standard
    if not checks and not kpis:
        return report if standard is report.standard else replace(report, standard=standard)
    results = [r for r in report.results if r.key not in checks]
    gone = [worst for r in report.results if r.key in checks and (worst := worst_open(r))]
    withheld = report.withheld  # a copy that's cut twice still leaves out what it did the first time
    if gone:
        worst = min(gone + ([withheld.worst] if withheld else []), key=lambda s: SEVERITY_RANK.get(s, 9))
        withheld = Withheld(worst, report.judged)
    counts = {s: 0 for s in report.counts} if report.counts else {s: 0 for s in SEVERITY_RANK}
    new_count = 0
    for r in results:
        for f in r.findings:
            counts[f.severity] = counts.get(f.severity, 0) + 1
            new_count += f.new
    return replace(
        report,
        results=results,
        kpis=[k for k in report.kpis if k.key not in kpis],
        counts=counts,
        new_count=new_count,
        changes=[c for c in report.changes if c.area != "MFA" or not checks & MFA_CHECKS],
        accepted=[a for a in report.accepted if a[0].key not in checks],
        resolved=[row for row in report.resolved if _rule_key(row) not in checks],
        fixed=[g for g in report.fixed if g.key not in checks],
        months=[m.without(checks) for m in report.months],
        standard=standard.without(checks) if standard else None,
        withheld=withheld,
    )


def _rule_key(row) -> str:
    try:
        return row["rule_key"]
    except (KeyError, IndexError, TypeError):
        return ""


def rollup_row(conn, tenant, now: datetime | None = None, cached: bool = False) -> dict:
    """One row of the cross-tenant overview.

    ``cached`` (live pages only, so ``now`` is the present) reuses the row in
    ``rollup_cache`` while nothing it was built from has changed (see
    ``_fingerprint``) and stores it when something has. Data freshness is
    always worked out now.
    """
    if not cached:
        return _row_of(build(conn, tenant, now))
    return stored_row(conn, tenant) or _row_of(build_and_keep(conn, tenant, datetime.now(UTC)))


def stored_row(conn, tenant) -> dict | None:
    """The tenant's stored ``rollup_row``, or None when what it was built from has changed."""
    now = datetime.now(UTC)
    hit = conn.execute("SELECT fingerprint, data FROM rollup_cache WHERE tenant_id = ?", (tenant["id"],)).fetchone()
    if hit is None or hit["fingerprint"] != _fingerprint(conn, tenant, now):
        return None
    data = json.loads(hit["data"])
    kpis = [Kpi(**k) for k in data.pop("kpis")]
    return {
        **data,
        "tenant": dict(tenant),
        "kpis": {k.key: k for k in kpis},
        "stale_data": _stale(conn, tenant["id"], now),
    }


def build_and_keep(conn, tenant, now: datetime) -> Report:
    """The review as it stands ``now``, with what the pages over every client keep of it stored: its rollup row,
    and the month-end queue's facts. A page that needs one usually needs the other next, and the review is the
    slow part of both."""
    from .. import month_end  # it imports this module

    fingerprint = _fingerprint(conn, tenant, now)  # both before the build, so a run that finishes meanwhile counts
    keep_facts = month_end.facts_keeper(conn, tenant, now)
    report = build(conn, tenant, now)
    row = _row_of(report)
    data = {k: v for k, v in row.items() if k not in ("tenant", "stale_data")}
    data["kpis"] = [asdict(k) for k in row["kpis"].values()]
    # The row is what the page needs; storing it can wait for the next view if the database is busy.
    try_write(
        conn,
        "INSERT INTO rollup_cache (tenant_id, fingerprint, data, built_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(tenant_id) DO UPDATE SET fingerprint = excluded.fingerprint,"
        " data = excluded.data, built_at = excluded.built_at",
        (tenant["id"], fingerprint, json.dumps(data), utcnow()),
    )
    keep_facts(report)
    return report


def _row_of(report: Report) -> dict:
    return {
        "tenant": report.tenant,
        "kpis": {k.key: k for k in report.kpis},
        "counts": report.counts,
        "failing": len(report.failing),
        "new": report.new_count,
        "first_report": report.first_report,
        "resolved": len(report.resolved),
        "unavailable": len(report.unavailable),
        "checked": report.ran,
        "stale_data": any(f.stale for f in report.freshness),
    }


def mostly_unchecked(row: dict) -> bool:
    """Whether most of the checks behind a rollup row couldn't run, as for a review that says "Partly checked"
    (``summary.monthly``): what it found is true, and what it didn't find isn't known."""
    return row.get("unavailable", 0) > row.get("checked", 1)


def open_counts(row: dict) -> dict | None:
    """A rollup row's open findings by severity, as the lists show them. None when no check could run, and
    without the severities at 0 when most couldn't: a 0 there would read as a clean client."""
    if not row.get("checked", 1):
        return None
    if mostly_unchecked(row):
        return {s: n for s, n in row["counts"].items() if n} or None
    return row["counts"]


def checks_note(row: dict) -> str:
    """Why a rollup row's findings may be missing some: "Only 2 of 77 checks could run"."""
    if not row.get("checked", 1):
        return "No check could run yet"
    if mostly_unchecked(row):
        return f"Only {row['checked']} of {row['checked'] + row['unavailable']} checks could run"
    return ""


def _fingerprint(conn, tenant, now: datetime) -> str:
    """What a tenant's rollup row is built from, cheaply: when this changes, the row is rebuilt.

    The tenant's latest run (its snapshots and metrics) and licence flags, its
    findings (including accepted risks), licence prices, currency and app
    connections, the code, and the day (what counts as "new" and the 4-week
    comparison move daily).
    """
    run = conn.execute(
        "SELECT finished_at, id FROM runs WHERE tenant_id = ? AND finished_at IS NOT NULL"
        " ORDER BY finished_at DESC, id DESC LIMIT 1",
        (tenant["id"],),
    ).fetchone()
    findings = conn.execute(
        "SELECT COUNT(*), MAX(last_seen), MAX(resolved_at), MAX(reopened_at), COUNT(accepted_at),"
        " MAX(accepted_at), MAX(accepted_until) FROM findings WHERE tenant_id = ?",
        (tenant["id"],),
    ).fetchone()
    prices = [*price_fingerprint(conn), chosen_margin(conn, tenant)]
    apps = conn.execute("SELECT GROUP_CONCAT(client_id) FROM app_connections").fetchone()[0]
    return json.dumps(
        [
            _code_version(),
            now.date().isoformat(),
            list(run or ()),
            day_pictures.stamp(conn, tenant["id"]),
            tenant["capabilities"],
            list(findings),
            prices,
            setting(conn, "currency", "GBP"),
            apps,
        ]
    )


def _stale(conn, tenant_id: int, now: datetime) -> bool:
    """True when a data source has never succeeded or last did longer than ``STALE_AFTER`` ago."""
    keys = core()
    # One MAX per collector and status, each a single index lookup (idx_runs_latest).
    rows = conn.execute(
        f"WITH c(key) AS (VALUES {','.join(f'(:k{i})' for i in range(len(keys)))})"
        " SELECT MAX(IFNULL((SELECT MAX(finished_at) FROM runs WHERE tenant_id = :t AND collector = c.key"
        "                    AND status = 'succeeded'), ''),"
        "            IFNULL((SELECT MAX(finished_at) FROM runs WHERE tenant_id = :t AND collector = c.key"
        "                    AND status = 'partial'), '')) AS at FROM c",
        {**{f"k{i}": k for i, k in enumerate(keys)}, "t": tenant_id},
    ).fetchall()
    cutoff = (now - STALE_AFTER).strftime(ISO)
    return any(not r["at"] or r["at"] < cutoff for r in rows)


def dashboard_trends(conn, rows: list[dict], now: datetime | None = None) -> dict:
    """Weekly sparklines for the dashboard's tiles, over the last ``SPARK_DAYS``: the average Secure Score of
    the tenants shown (each tenant's latest score at each week) and their open critical and high findings
    (from the findings table's dates, leaving out accepted risks, from the first collection on), ending on
    today's figures."""
    from .data_reports import Trend

    now = now or datetime.now(UTC)
    weeks = [now - timedelta(days=7 * n) for n in range(SPARK_DAYS // 7, -1, -1)]

    def since(when: datetime) -> str:
        return f"{when.day} {when:%b %Y}"

    out = {}
    scores: list[tuple[datetime, float]] = []
    for when in weeks:
        day = when.date().isoformat()
        known = [next((v for d, v in reversed(r["kpis"]["secure_score.pct"].history) if d <= day), None) for r in rows]
        known = [v for v in known if v is not None]
        if known:
            scores.append((when, round(sum(known) / len(known), 1)))
    if len(scores) >= 3:
        out["score_trend"] = Trend(
            [v for _, v in scores], f"{scores[0][1]:.0f}%", f"{scores[-1][1]:.0f}%", since(scores[0][0])
        )

    ids = [r["tenant"]["id"] for r in rows]
    if not ids:
        return out
    marks = ",".join("?" * len(ids))
    first = conn.execute(f"SELECT MIN(finished_at) FROM runs WHERE tenant_id IN ({marks})", ids).fetchone()[0]
    found = conn.execute(
        f"SELECT id, {OPEN_FROM}, resolved_at FROM findings WHERE tenant_id IN ({marks})"
        f" AND severity IN ('critical', 'high') AND (resolved_at IS NULL OR resolved_at >= ?) AND {WAS_OPEN}",
        (*ids, weeks[0].strftime(ISO)),
    ).fetchall()

    spans = acceptances(conn, ids)

    shown = [w for w in weeks[:-1] if first and w.strftime(ISO) >= first]
    days = [w.strftime(ISO) for w in shown]
    steps = [0] * (len(days) + 1)  # how many more are open on each of these days than on the one before
    for f in found:
        opened, fixed = bisect_left(days, f["first_seen"]), bisect_left(days, f["resolved_at"] or "~")
        if opened >= fixed:
            continue
        steps[opened] += 1
        steps[fixed] -= 1
        for n in range(opened, fixed) if f["id"] in spans else ():
            if accepted_at(spans[f["id"]], days[n]):
                steps[n] -= 1
                steps[n + 1] += 1
    counts = [float(n) for n in accumulate(steps[:-1])]
    counts.append(float(sum(r["counts"].get("critical", 0) + r["counts"].get("high", 0) for r in rows)))
    if len(counts) >= 3:
        out["severe_trend"] = Trend(counts, f"{counts[0]:,.0f}", f"{counts[-1]:,.0f}", since(shown[0]))
    return out
