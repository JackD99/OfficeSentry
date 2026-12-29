"""Month-end reporting: report plans, the review queue, commentary, and approval.

* A **report plan** is one MSP-level recipe (which reports, the day and time,
  the subject and message with ``{client}`` and ``{month}``) applied to many
  tenants at once. Applying it creates or updates one ordinary
  ``email_schedules`` row per tenant, so ``delivery.tick`` sends it like any
  other schedule. A plan in "send on approval" mode marks its schedules
  ``on_approval``: the timer never sends them, approving does.
* Every tenant on a plan has an implicit **Draft** for each month ("2026-10",
  the schedule period it goes out in). Staff move it to **In review**, write
  commentary, curate recommendations and notes; an admin **approves**, which
  renders the files once into ``issued_reports`` (frozen) and then sends those
  exact files, or only publishes them to the tenant's report history when the
  plan doesn't email. Approving again ("re-issue") stores the next version
  with a reason. Approving is a background task (``queue_approval``, run by
  the worker's task threads), one per tenant and period, so a bulk approval
  of hundreds of clients returns at once and nothing renders in a request.

Reporting only: nothing here reads or writes Microsoft 365. Roles: staff
(admin and analyst) review, comment and assign; only admins edit plans and
approve, send or re-issue.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import astuple, dataclass, field
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from . import (
    client_portal,
    company_words,
    delivery,
    emergency,
    first_read,
    first_reports,
    grades,
    issued,
    mail_access,
    mailer,
    month_end_news,
    projects,
    standards,
    store,
    tasks,
)
from .checks import RULES, SEVERITY_RANK
from .db import audit, transaction, utcnow
from .findings import IS_NEWS, finding_key
from .reports import designs, kept_review, monthly_review, pdf_choice, precomputed, summary
from .reports.precomputed import Rows, stored_rows
from .text import plural

log = logging.getLogger(__name__)

ISO = "%Y-%m-%dT%H:%M:%SZ"
STATES = {"draft": "Draft", "in_review": "In review", "approved": "Approved", "sent": "Sent"}
ACTION_STATUSES = {"planned": "Planned", "in_progress": "In progress", "waiting": "Waiting on you", "done": "Done"}
MODES = {"auto": "Send automatically", "approval": "Send on approval"}
DELIVERIES = {"email": "Email the client's contacts", "portal": "Publish to the client portal only"}
VISIBILITY = {"client": "Visible to client", "staff": "Staff only"}
PERIOD_RE = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
DEFAULT_SUBJECT = "{client} security report · {month}"


def valid_period(period: str) -> bool:
    return bool(PERIOD_RE.fullmatch(period or ""))


def current_period(tz: str, now: datetime | None = None) -> str:
    local = (now or datetime.now(UTC)).astimezone(ZoneInfo(tz))
    return f"{local.year}-{local.month:02d}"


def shift_period(period: str, months: int) -> str:
    year, month = int(period[:4]), int(period[5:])
    n = year * 12 + month - 1 + months
    return f"{n // 12}-{n % 12 + 1:02d}"


def period_start(period: str) -> str:
    return f"{period}-01T00:00:00Z"


# -- Plans ---------------------------------------------------------------------------------


def plans(conn) -> list:
    return conn.execute(
        "SELECT p.*, (SELECT COUNT(*) FROM report_plan_tenants pt WHERE pt.plan_id = p.id) AS tenants"
        " FROM report_plans p ORDER BY p.name COLLATE NOCASE"
    ).fetchall()


def get_plan(conn, plan_id: int):
    return conn.execute("SELECT * FROM report_plans WHERE id = ?", (plan_id,)).fetchone()


def plan_tenant_ids(conn, plan_id: int) -> list[int]:
    return [r[0] for r in conn.execute("SELECT tenant_id FROM report_plan_tenants WHERE plan_id = ?", (plan_id,))]


def plan_for(conn, tenant_id: int):
    """(plan, link row) for a tenant on a plan, else (None, None)."""
    link = conn.execute("SELECT * FROM report_plan_tenants WHERE tenant_id = ?", (tenant_id,)).fetchone()
    if link is None:
        return None, None
    return get_plan(conn, link["plan_id"]), link


def waits_for_approval(plan) -> bool:
    return plan["mode"] == "approval" or plan["delivery"] == "portal"


def needs_approval(conn, tenant_id: int) -> bool:
    """Whether the tenant's month-end reports wait for approval: then any other email of theirs only carries
    a month's commentary once it's approved."""
    plan, _ = plan_for(conn, tenant_id)
    return plan is not None and waits_for_approval(plan)


PLAN_COLUMNS = (
    "name",
    "reports",
    "include_xlsx",
    "pdf",
    "day_of_month",
    "hour",
    "timezone",
    "subject",
    "message",
    "mode",
    "delivery",
    "bcc_team",
)


def save_plan(conn, values: dict, user: str, plan_id: int | None = None) -> int:
    values = {"pdf": "", **values}
    params = [json.dumps(values["reports"]) if k == "reports" else values[k] for k in PLAN_COLUMNS]
    if plan_id is None:
        return conn.execute(
            f"INSERT INTO report_plans ({', '.join(PLAN_COLUMNS)}, created_by, created_at, updated_at)"
            f" VALUES ({', '.join('?' * len(PLAN_COLUMNS))}, ?, ?, ?)",
            (*params, user, utcnow(), utcnow()),
        ).lastrowid
    conn.execute(
        f"UPDATE report_plans SET {', '.join(c + ' = ?' for c in PLAN_COLUMNS)}, updated_at = ? WHERE id = ?",
        (*params, utcnow(), plan_id),
    )
    return plan_id


def _plan_recipients(conn, plan, tenant_id: int) -> list[int]:
    """Who a tenant's plan email goes to: its first ``MAX_RECIPIENTS`` contacts (by name, as the Emails page
    lists them), plus the team's hidden copy when the plan asks for one. The cap is on the client's own
    contacts, so a big client never pushes the team's copy out; ``coverage`` says who is left off."""
    if plan["delivery"] != "email":
        return []
    ids = [c["id"] for c in delivery.tenant_contacts(conn, tenant_id)][: delivery.mailer.MAX_RECIPIENTS]
    if ids and plan["bcc_team"]:
        ids += [c["id"] for c in delivery.team_contacts(conn)]
    return ids


def apply_plan(conn, plan, tenant_ids: list[int], user: str, default_tz: str, now: datetime | None = None) -> int:
    """Put tenants on ``plan``: create or update each one's plan schedule. Returns how many were applied.

    A tenant moves off any other plan. One whose email somebody stopped stays stopped (``stopped``). Like
    saving a schedule by hand, a new or re-timed schedule counts the current period as done, so applying never sends
    straight away."""
    now = now or datetime.now(UTC)
    tz = plan["timezone"] or default_tz
    fresh = delivery.initial_period("monthly", 0, plan["day_of_month"], plan["hour"], tz, now)
    cols = {
        "reports": plan["reports"],
        "include_xlsx": plan["include_xlsx"],
        "pdf": plan["pdf"],
        "message": plan["message"],
        "subject": plan["subject"],
        "frequency": "monthly",
        "day_of_week": 0,
        "day_of_month": plan["day_of_month"],
        "hour": plan["hour"],
        "timezone": plan["timezone"],
        "enabled": 1,
        "plan_id": plan["id"],
        "on_approval": int(waits_for_approval(plan)),
    }
    timing = ("day_of_month", "hour", "timezone")
    for tenant_id in tenant_ids:
        link = conn.execute("SELECT * FROM report_plan_tenants WHERE tenant_id = ?", (tenant_id,)).fetchone()
        schedule = (
            conn.execute("SELECT * FROM email_schedules WHERE id = ?", (link["schedule_id"],)).fetchone()
            if link and link["schedule_id"]
            else None
        )
        if schedule is None:
            schedule_id = conn.execute(
                f"INSERT INTO email_schedules (kind, tenant_id, {', '.join(cols)}, last_period, created_by,"
                f" created_at) VALUES ('report', ?, {', '.join('?' * len(cols))}, ?, ?, ?)",
                (tenant_id, *cols.values(), fresh, user, utcnow()),
            ).lastrowid
        else:
            schedule_id = schedule["id"]
            kept = cols | {"enabled": schedule["enabled"]}
            conn.execute(
                f"UPDATE email_schedules SET {', '.join(c + ' = ?' for c in kept)} WHERE id = ?",
                (*kept.values(), schedule_id),
            )
            # Re-timed, or switched between automatic and send on approval: start counting from now, so
            # a month nobody approved isn't emailed by the timer. Never move back past a period already done.
            if (
                any(schedule[k] != cols[k] for k in timing)
                or schedule["frequency"] != "monthly"
                or schedule["on_approval"] != cols["on_approval"]
            ):
                start = fresh if schedule["frequency"] != "monthly" else max(fresh, schedule["last_period"] or "")
                conn.execute(
                    "UPDATE email_schedules SET last_period = ?, attempts = 0, retry_at = NULL WHERE id = ?",
                    (start, schedule_id),
                )
        delivery.set_recipients(conn, "schedule", schedule_id, _plan_recipients(conn, plan, tenant_id))
        conn.execute(
            "INSERT INTO report_plan_tenants (tenant_id, plan_id, schedule_id, added_by, added_at)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT(tenant_id) DO UPDATE SET plan_id = excluded.plan_id,"
            " schedule_id = excluded.schedule_id",
            (tenant_id, plan["id"], schedule_id, user, utcnow()),
        )
    return len(tenant_ids)


def stopped(conn, tenant_id: int):
    """The client's report plan schedule when somebody stopped it for this client, or None. Nothing of the plan goes to
    the client then, by its timer or on approval, until it's started again."""
    return conn.execute(
        "SELECT s.* FROM report_plan_tenants pt JOIN email_schedules s ON s.id = pt.schedule_id"
        " WHERE pt.tenant_id = ? AND s.enabled = 0",
        (tenant_id,),
    ).fetchone()


def _stopped_text(tenant) -> str:
    return f"Reports to {tenant['name']} are stopped, so nothing is sent. Start them again under To send first."


def remove_from_plan(conn, tenant_id: int) -> None:
    """Take a tenant off its plan and remove the plan's schedule for it (its history stays)."""
    link = conn.execute("SELECT * FROM report_plan_tenants WHERE tenant_id = ?", (tenant_id,)).fetchone()
    if link is None:
        return
    if link["schedule_id"]:
        # The months its schedule sent are only known by the schedule (``state_of``): say they're Sent, so a
        # plan made again, or the client put back on one, doesn't offer to approve and send them again.
        for (period,) in conn.execute(
            "SELECT DISTINCT period FROM issued_reports WHERE tenant_id = ? AND schedule_id = ? AND period IS NOT NULL",
            (tenant_id, link["schedule_id"]),
        ).fetchall():
            if state_of(conn, tenant_id, period) == "sent":
                update_review(conn, tenant_id, period, None, state="sent")
        conn.execute("DELETE FROM email_schedules WHERE id = ? AND plan_id IS NOT NULL", (link["schedule_id"],))
    conn.execute("DELETE FROM report_plan_tenants WHERE tenant_id = ?", (tenant_id,))


def delete_plan(conn, plan_id: int) -> None:
    for tenant_id in plan_tenant_ids(conn, plan_id):
        remove_from_plan(conn, tenant_id)
    conn.execute("DELETE FROM report_plans WHERE id = ?", (plan_id,))


def contact_added(conn, tenant_id: int, contact_id: int) -> None:
    """A new client contact joins the tenant's plan email (within the plan's limit), so the plan keeps
    reaching everyone. The first contact also brings the team's hidden copy, if the plan sends one."""
    plan, link = plan_for(conn, tenant_id)
    if plan is not None and link["schedule_id"] and plan["delivery"] == "email":
        delivery.set_recipients(conn, "schedule", link["schedule_id"], _plan_recipients(conn, plan, tenant_id))


# -- Coverage ---------------------------------------------------------------------------------


@dataclass
class CoverageRow:
    tenant: dict
    plan: str | None
    monthly: int  # enabled monthly report schedules (or a portal-only plan)
    contacts: int
    recipients: int  # people on those schedules
    gaps: list[str] = field(default_factory=list)  # no_report | no_contacts | no_recipients | left_off
    left_off: int = 0  # client contacts a plan email can't include (over mailer.MAX_RECIPIENTS)


@dataclass
class Coverage:
    rows: list[CoverageRow]
    paused: int

    @property
    def total(self) -> int:
        return len(self.rows)

    @property
    def covered(self) -> int:
        return sum(1 for r in self.rows if r.monthly)

    def count(self, gap: str) -> int:
        return sum(1 for r in self.rows if gap in r.gaps)

    @property
    def gaps(self) -> list[CoverageRow]:
        return [r for r in self.rows if r.gaps]

    @property
    def headline(self) -> str:
        noun = company_words.pick("client", "company", "company")
        text = f"{self.covered} of {plural(self.total, noun)} {'has' if self.total == 1 else 'have'} a monthly report"
        parts = []
        if self.count("no_contacts"):
            n = self.count("no_contacts")
            parts.append(f"{n} {'has' if n == 1 else 'have'} no contacts")
        if self.count("no_recipients"):
            n = self.count("no_recipients")
            parts.append(f"{n} {'sends' if n == 1 else 'send'} to nobody")
        if self.count("left_off"):
            n = self.count("left_off")
            parts.append(f"{n} {'has' if n == 1 else 'have'} more contacts than one email can go to")
        return text + ("; " + "; ".join(parts) if parts else "")


def coverage(conn, tenants) -> Coverage:
    """Which active clients get a monthly report, and what's missing for the rest."""
    rows, paused = [], 0
    accounts = mail_access.Accounts(conn)
    for t in tenants:
        if not t["enabled"] or t["archived_at"]:
            paused += 1
            continue
        plan, _ = plan_for(conn, t["id"])
        schedules = conn.execute(
            "SELECT * FROM email_schedules WHERE tenant_id = ? AND kind = 'report'"
            " AND enabled = 1 AND frequency = 'monthly' AND only_new = 0",
            (t["id"],),
        ).fetchall()
        contacts = len(delivery.tenant_contacts(conn, t["id"]))
        people = {c["id"] for s in schedules for c in delivery.who_gets(conn, s, accounts)[0]}
        portal = plan is not None and plan["delivery"] == "portal"
        row = CoverageRow(dict(t), plan["name"] if plan else None, len(schedules) or int(portal), contacts, len(people))
        if not row.monthly:
            row.gaps.append("no_report")
        if not contacts and not portal:
            row.gaps.append("no_contacts")
        elif schedules and not people and not portal:
            row.gaps.append("no_recipients")
        if plan is not None and plan["delivery"] == "email" and contacts > delivery.mailer.MAX_RECIPIENTS:
            row.left_off = contacts - delivery.mailer.MAX_RECIPIENTS
            row.gaps.append("left_off")
        rows.append(row)
    return Coverage(rows, paused)


# -- Reviews ------------------------------------------------------------------------------------


def review(conn, tenant_id: int, period: str):
    return conn.execute(
        "SELECT * FROM report_reviews WHERE tenant_id = ? AND period = ?", (tenant_id, period)
    ).fetchone()


def update_review(conn, tenant_id: int, period: str, user: str | None, **fields) -> None:
    """Create the month's review row if it's still implicit (Draft, or Sent by an automatic plan), keeping
    that state, then set ``fields``."""
    if review(conn, tenant_id, period) is None:
        conn.execute(
            "INSERT INTO report_reviews (tenant_id, period, state, updated_by, updated_at)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT(tenant_id, period) DO NOTHING",
            (tenant_id, period, state_of(conn, tenant_id, period), user, utcnow()),
        )
    if fields:
        conn.execute(
            f"UPDATE report_reviews SET {', '.join(k + ' = ?' for k in fields)}, updated_by = ?,"
            " updated_at = ? WHERE tenant_id = ? AND period = ?",
            (*fields.values(), user, utcnow(), tenant_id, period),
        )


def state_of(conn, tenant_id: int, period: str, row=None) -> str:
    row = row if row is not None else review(conn, tenant_id, period)
    if row is not None and row["state"] not in ("draft", "in_review"):
        return row["state"]
    # An automatic plan that already went out on its timer (another schedule's report doesn't count), even if
    # someone had started reviewing the month first: approving it then would send it a second time.
    sent = conn.execute(
        "SELECT 1 FROM issued_reports WHERE tenant_id = ? AND period = ? AND (trigger = 'approval' OR schedule_id ="
        " (SELECT schedule_id FROM report_plan_tenants WHERE tenant_id = ?)) LIMIT 1",
        (tenant_id, period, tenant_id),
    ).fetchone()
    if sent:
        return "sent"
    return row["state"] if row is not None else "draft"


def start_review(conn, tenant_id: int, period: str, user: str) -> None:
    """Draft -> In review. Any later state is left alone."""
    if state_of(conn, tenant_id, period) == "draft":
        update_review(conn, tenant_id, period, user, state="in_review")


@dataclass
class QueueRow:
    tenant: dict
    plan: dict
    state: str
    reviewer: str | None
    verdict: object  # None while ``pending``
    new_severe: int
    flags: list[str]
    sent_at: str | None = None
    error: str | None = None
    paused: bool = False
    task: dict | None = None  # the latest approval task for the month (``approval_task``)
    blocked: str | None = None  # why approving would send nothing (``nothing_to_send``)
    edited: bool = False  # changed since it was approved (``changed_since_approval``)
    going: Going | None = None  # who it goes to and when, and the last one that went (``going``)
    pending: bool = False  # the worker is still working out its verdict and flags
    news: month_end_news.News | None = None  # what's new since the last report (``queue(..., whats_new=True)``)
    first: bool = False  # its next report is its first, which is approved on its own page (``first_reports``)
    undecided: int = 0  # serious problems the client won't see that nobody has decided about (``undecided``)
    stopped: bool = False  # somebody stopped the plan's reports for this client (``stopped``)
    seen: str = ""  # what the page showed, for its Approve button to send back (``looked_at``)

    @property
    def state_label(self) -> str:
        if self.state == "sent" and self.plan["delivery"] == "portal":
            return "Published"
        return STATES[self.state]

    @property
    def approving(self) -> bool:
        return bool(self.task and self.task["status"] in tasks.PENDING)

    @property
    def approval_failed(self) -> str | None:
        """Why the last approval failed, while the month is still waiting for one."""
        if self.task and self.task["status"] == "failed" and self.state in ("draft", "in_review"):
            return self.task["error"] or "Something went wrong"
        return None

    @property
    def ready(self) -> bool:
        waiting = self.pending or self.paused or self.stopped or self.approving
        return self.state in ("draft", "in_review") and not self.flags and not waiting

    @property
    def quiet(self) -> bool:
        """Ready, and nothing is new or worse since the client's last report."""
        return self.ready and self.news is not None and self.news.nothing

    @property
    def place(self) -> tuple:
        """Where it comes among the reviews still to do: the most to look at first. It doesn't depend on how far the
        review has got, so somebody going through them in order doesn't lose their place by starting one."""
        return (-len(self.flags), self.quiet, self.tenant["name"].lower(), self.tenant["id"])


def last_report(conn, tenant_id: int, period: str) -> str | None:
    """When the client was last sent a report of its findings before ``period``, or None: the monthly review or one of
    the reports on its plan, issued before the month began (a weekly or quarterly one too), or an earlier month's
    approved late. Another report, say a weekly list of licences, didn't show it any findings. Periods of different
    frequencies don't compare as text: "2026-W40" sorts after "2026-10"."""
    plan, _ = plan_for(conn, tenant_id)
    kinds = {"review", monthly_review.SUMMARY_KEY, *(json.loads(plan["reports"] or "[]") if plan is not None else ())}
    return conn.execute(
        "SELECT MAX(issued_at) FROM issued_reports WHERE tenant_id = ? AND period <> ?"
        f" AND kind IN ({','.join('?' * len(kinds))})"
        " AND (issued_at < ? OR (period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]' AND period < ?))",
        (tenant_id, period, *kinds, period_start(period), period),
    ).fetchone()[0]


def _last_report_at(conn, tenant_id: int, period: str) -> str:
    """``last_report``, or the start of the month before when there wasn't one."""
    return last_report(conn, tenant_id, period) or period_start(shift_period(period, -1))


@dataclass
class ReviewFacts:
    """What the queue needs from a tenant's monthly review, without building it on every view."""

    verdict: summary.Verdict
    oldest: str | None  # the oldest collector's data, or None when nothing has been collected
    not_run: int  # checks that couldn't run
    missing: tuple[str, ...] = ()  # data sources never collected, while others have been (titles)
    incomplete: tuple[str, ...] = ()  # partial admin-role/MFA runs, or MFA checks that couldn't judge
    found: dict[str, str] = field(default_factory=dict)  # what each check with something open found, by its key
    figures: list = field(default_factory=list)  # the key figures with a history (``month_end_news.figure_facts``)


def review_facts(conn, tenants, now: datetime | None = None, rebuild: bool = False) -> dict[int, ReviewFacts]:
    """Each tenant's facts by tenant id. Without ``now`` (the pages), from ``precomputed`` while that's current,
    else built from the monthly review and stored (always, with ``rebuild``)."""
    stored = stored_rows(conn, "review", tenants, now, rebuild)
    now = now or datetime.now(UTC)
    return {t["id"]: _review_facts(conn, t, now, stored) for t in tenants}


def _review_facts(conn, tenant, now: datetime, stored: Rows | None) -> ReviewFacts:
    fingerprint = stored.fingerprint(tenant) if stored else ""
    if stored and (data := stored.get(tenant, fingerprint)) is not None:
        return ReviewFacts(
            summary.Verdict(*data["verdict"]),
            data["oldest"],
            data["not_run"],
            tuple(data.get("missing", ())),
            tuple(data.get("incomplete", ())),
            data.get("found", {}),
            data.get("figures", []),
        )
    build = monthly_review.build_and_keep if stored else monthly_review.build
    return facts_of(build(conn, tenant, now))


def facts_keeper(conn, tenant, now: datetime) -> Callable[[monthly_review.Report], None]:
    """What stores a client's facts from its monthly review, as good as what's collected by this call."""
    stored = Rows(conn, "review", [tenant], now, rebuild=True)
    stored.busy = True  # an extra beside the row the caller stores, so not worth a wait
    fingerprint = stored.fingerprint(tenant)

    def keep(report: monthly_review.Report) -> None:
        facts = facts_of(report)
        verdict = facts.verdict
        stored.save(
            tenant,
            fingerprint,
            {
                "verdict": list(astuple(verdict)),
                "oldest": facts.oldest,
                "not_run": facts.not_run,
                "missing": list(facts.missing),
                "incomplete": list(facts.incomplete),
                "found": facts.found,
                "figures": facts.figures,
            },
        )

    return keep


def facts_of(report) -> ReviewFacts:
    """The queue's facts from a monthly review already built (the review screen)."""
    finished = [f.finished_at for f in report.freshness if f.finished_at]
    return ReviewFacts(
        summary.monthly(report, framed=False).verdict,
        min(finished) if finished else None,
        sum(1 for r in report.unavailable if r.summary.startswith("This check couldn't run")),
        # A source that has never come in (Exchange refusing the app, a permission never approved) has no age
        # to be old by, so it's named on its own: the report says "not collected yet" for it.
        tuple(f.title for f in report.freshness if not f.finished_at) if finished else (),
        _incomplete(report),
        {r.key: r.summary for r in report.results if r.findings},
        month_end_news.figure_facts(report.kpis),
    )


def news_for(conn, tenant, facts: ReviewFacts, period: str, now: datetime) -> month_end_news.News:
    """What's new or worse in the client's review since its last report (``month_end_news``)."""
    before = conn.execute(
        "SELECT MAX(period) FROM issued_reports WHERE tenant_id = ? AND period < ?"
        " AND period GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'",
        (tenant["id"], period),
    ).fetchone()[0]
    left_out_before = set()
    if before:  # as it was approved, not as somebody changed it afterwards
        copy = approved_copy(review(conn, tenant["id"], before))
        left_out_before = copy["hidden"] if copy else hidden(conn, tenant["id"], before)
    names = {f"part:{k}": v for k, v in PARTS.items()} | {f"kpi:{k}": v for k, v in designs.KPI_OPTIONS}
    return month_end_news.since_last_report(
        conn,
        tenant["id"],
        last_report(conn, tenant["id"], period),
        now,
        found=facts.found,
        figures=facts.figures,
        left_out=hidden(conn, tenant["id"], period),
        # A recommendation isn't left out for good, and one that's done or removed isn't in this month's.
        left_out_before={i for i in left_out_before if not i.startswith("action:")},
        parts=names,
    )


def _incomplete(report) -> tuple[str, ...]:
    """Partial admin-role or MFA collection, or an MFA check that couldn't judge, so the month isn't Ready."""
    flags = []
    finished = {f.title: f for f in report.freshness}
    for f in report.freshness:
        if f.status == "partial" and f.title in ("Admin roles", "MFA registration"):
            flags.append(f"{f.title} collection is partial")
    # Never-collected sources are already named on their own. Flag MFA only when that data came in
    # and the check still couldn't judge, such as registration missing for some enabled members.
    by_key = {r.key: r for r in report.results}
    mfa = finished.get("MFA registration")
    if mfa and mfa.finished_at:
        for key, label in (("admin_mfa", "Admin MFA"), ("users_mfa_registered", "User MFA")):
            r = by_key.get(key)
            if r is not None and r.status == "unavailable":
                flags.append(f"{label} couldn't be checked")
    return tuple(flags)


def flags_for(
    conn, tenant, facts: ReviewFacts, period: str, now: datetime, waiting: int | None = None
) -> tuple[int, list[str]]:
    """New critical/high findings since the last report, and what needs a reviewer's eyes. What the client's first read
    found isn't new, as in the review itself. ``waiting`` is how many are ``undecided``, when the caller knows."""
    since = _last_report_at(conn, tenant["id"], period)
    counts = conn.execute(
        "SELECT SUM(severity IN ('critical', 'high')) AS severe, SUM(severity = 'critical') AS critical"
        " FROM findings WHERE tenant_id = :t AND resolved_at IS NULL AND accepted_at IS NULL"
        f" AND (first_seen >= :since AND first_seen > :read OR IFNULL(reopened_at, '') >= :since) AND {IS_NEWS}",
        {"t": tenant["id"], "since": since, "read": first_read.ends(conn, [tenant["id"]]).get(tenant["id"], "")},
    ).fetchone()
    flags = []
    if counts["critical"]:
        flags.append(f"{plural(counts['critical'], 'new critical finding')}")
    cutoff = (now - monthly_review.STALE_AFTER).strftime(ISO)
    if facts.oldest is None:
        flags.append("No data collected yet")
    elif facts.oldest < cutoff:
        flags.append("Data more than 36 hours old")
    if facts.oldest and facts.verdict.label == summary.NOT_CHECKED:
        # Sign-in failing (the client removed the app): a few sources that need no answer from Microsoft
        # still finish, but the report would only say nothing could be checked.
        flags.append("No checks could run")
    elif len(facts.missing) == 1:
        flags.append(f"{facts.missing[0]} not collected")
    elif facts.missing:
        flags.append(f"{len(facts.missing)} data sources not collected")
    if waiting is None:
        waiting = len(undecided(conn, tenant["id"], period))
    if waiting:
        flags.append(f"{plural(waiting, 'serious problem')} the client won't see")
    if facts.not_run:
        flags.append(f"{plural(facts.not_run, 'check')} couldn't run")
    flags.extend(facts.incomplete)
    plan, _ = plan_for(conn, tenant["id"])
    if plan is not None and plan["delivery"] == "email" and not emailed(plan, conn, tenant["id"]):
        flags.append("Nobody to email")
    if plan is not None and facts.oldest is not None and nothing_to_send(conn, tenant, plan):
        flags.append("No report to send")
    return counts["severe"] or 0, flags


def queue(
    conn,
    tenants,
    period: str,
    now: datetime | None = None,
    *,
    cached: bool | None = None,
    wait: float | None = None,
    ask: bool = True,
    whats_new: bool = False,
    states_only: bool = False,
) -> list[QueueRow]:
    """One row per visible tenant on a plan, for ``period``. ``whats_new`` adds what's new for each since its last
    report, and what an approval from the page has to match (``looked_at``).

    ``cached`` (by default, when ``now`` isn't given: the pages, which show the present) reads each tenant's
    review facts from the stored rows while those are current. ``wait`` is how many seconds a page may spend
    building those (``precomputed.ready``): the rest are listed, ``pending``, with what's known without them, and
    are left to the worker unless ``ask`` is False. ``states_only`` leaves out all that's only read to decide what to
    look at (the verdict, the flags, what's stopping it), for a page that counts the reviews and doesn't list them.
    """
    cached = now is None if cached is None else cached
    now = now or datetime.now(UTC)
    rows = []
    jobs = approval_tasks(conn, period)
    planned = [t for t in tenants if not t["archived_at"] and plan_for(conn, t["id"])[0] is not None]
    if states_only:
        built = []
    else:
        built = precomputed.ready(conn, planned, ("review",), wait, ask=ask)[0] if wait is not None else planned
    facts = review_facts(conn, built, None if cached else now)
    for t in planned:
        plan, _ = plan_for(conn, t["id"])
        r = review(conn, t["id"], period)
        state = state_of(conn, t["id"], period, r)
        known = facts.get(t["id"])
        # What the page shows is read after this, so anything that comes in meanwhile isn't taken as seen.
        # One that has been sent can't be approved from the page.
        seen = looked_at(conn, t, period) if whats_new and state != "sent" else ""
        waiting = len(undecided(conn, t["id"], period)) if known else 0
        severe, flags = flags_for(conn, t, known, period, now, waiting) if known else (0, [])
        rows.append(
            QueueRow(
                dict(t),
                dict(plan),
                state,
                r["reviewer"] if r else None,
                known.verdict if known else None,
                severe,
                flags,
                sent_at=r["sent_at"] if r else None,
                error=r["error"] if r else None,
                paused=not t["enabled"],
                stopped=stopped(conn, t["id"]) is not None,
                task=dict(jobs[t["id"]]) if t["id"] in jobs else None,
                blocked=None if states_only else nothing_to_send(conn, t, plan),
                edited=changed_since_approval(conn, t["id"], period, r, state),
                pending=known is None,
                news=news_for(conn, t, known, period, now) if whats_new and known else None,
                first=not states_only and first_reports.is_first(conn, t["id"]),
                undecided=waiting,
                seen=seen,
            )
        )
    rows.sort(key=lambda q: ({"approved": 1, "sent": 2}.get(q.state, 0), q.place))
    return rows


def next_to_review(rows: list[QueueRow], tenant_id: int) -> QueueRow | None:
    """The review to open after this client's: the next of ``rows`` in the list's order, then from the top again for
    those that were passed over. None when ``tenant_id`` is the only one, or there's none."""
    here = next((r.place for r in rows if r.tenant["id"] == tenant_id), None)
    others = sorted((r for r in rows if r.tenant["id"] != tenant_id), key=lambda r: r.place)
    return next((r for r in others if here is not None and r.place > here), others[0] if others else None)


# -- Where a review has got to ------------------------------------------------------------------------


@dataclass
class Step:
    """One thing that happens to a month's review. Approving, queueing and sending are separate steps: a report
    that was approved, or is waiting for the worker, hasn't been sent."""

    name: str  # Prepared | Approved | Sent | Published
    text: str
    at: str | None = None
    tone: str = ""  # ok | warn | bad, and "" for one still to come


@dataclass
class Going:
    """Who a client's reviews go to and when, and how the last one went (the Reviews list and the client's page)."""

    to: str  # "Ann Lee and 2 others", "Client portal only", "Nobody yet"
    nobody: bool = False
    next: datetime | None = None  # when the timer sends it, in the plan's time zone; None: when it's approved
    reports: list[str] = field(default_factory=list)
    last: dict | None = None  # the last one that went out: at, period, recipients, error


def going(conn, tenant, default_tz: str, now: datetime | None = None) -> Going | None:
    """How a client's reviews go out, or None when it isn't on a report plan."""
    plan, link = plan_for(conn, tenant["id"])
    if plan is None:
        return None
    schedule = None
    if link["schedule_id"]:
        schedule = conn.execute("SELECT * FROM email_schedules WHERE id = ?", (link["schedule_id"],)).fetchone()
    if plan["delivery"] == "portal":
        to, nobody = "Client portal only", False
    else:
        contacts = delivery.who_gets(conn, schedule)[0] if schedule else []
        names = [delivery.contact_label(c) for c in contacts if c["tenant_id"] is not None]
        nobody = not names
        to = "Nobody yet" if nobody else names[0]
        if len(names) > 1:
            to += f" and {names[1]}" if len(names) == 2 else f" and {len(names) - 1} others"
    timed = schedule is not None and schedule["enabled"] and tenant["enabled"] and not waits_for_approval(plan)
    last = conn.execute(
        "SELECT issued_at AS at, period, recipients FROM issued_reports WHERE tenant_id = ? AND period IS NOT NULL"
        " AND ((trigger <> 'approval' AND schedule_id = ?) OR (trigger = 'approval' AND (tenant_id, period) IN"
        " (SELECT tenant_id, period FROM report_reviews WHERE state = 'sent')))"
        " ORDER BY issued_at DESC, id DESC LIMIT 1",
        (tenant["id"], link["schedule_id"]),
    ).fetchone()
    return Going(
        to,
        nobody,
        delivery.next_send(schedule, default_tz, now) if timed else None,
        delivery.report_titles(plan["reports"], conn),
        dict(last) if last else None,
    )


def steps(conn, tenant, period: str, *, task=None, state: str | None = None) -> list[Step]:
    """What has happened to the client's review for ``period``, and what's next, in order: when its data was
    collected, who approved it, and whether it went out."""
    plan, _ = plan_for(conn, tenant["id"])
    r = review(conn, tenant["id"], period)
    state = state or state_of(conn, tenant["id"], period, r)
    task = task if task is not None else approval_task(conn, tenant["id"], period)
    sent = conn.execute(
        "SELECT issued_at, recipients FROM issued_reports WHERE tenant_id = ? AND period = ? AND (trigger = 'approval'"
        " OR schedule_id = (SELECT schedule_id FROM report_plan_tenants WHERE tenant_id = ?))"
        " ORDER BY issued_at DESC, id DESC LIMIT 1",
        (tenant["id"], period, tenant["id"]),
    ).fetchone()
    by_hand = plan is None or waits_for_approval(plan) or bool(r and r["approved_at"])
    out = []
    if state in ("draft", "in_review"):
        out.append(Step("Prepared", "From the latest data, until it's approved"))
    else:
        out.append(Step("Prepared", "", sent["issued_at"] if sent else r["approved_at"] if r else None, "ok"))
    if r and r["approved_at"]:
        out.append(Step("Approved", f"by {r['approved_by']}" if r["approved_by"] else "", r["approved_at"], "ok"))
    elif by_hand:
        out.append(Step("Approved", "", tone="ok") if state == "approved" else Step("Approved", "Not yet"))
    elif state != "sent":
        out.append(Step("Approved", f"Not needed: “{plan['name']}” sends by itself"))
    portal = plan is not None and plan["delivery"] == "portal"
    name = "Published" if portal else "Sent"
    if state == "sent":
        to = sent["recipients"] if sent else ""
        text = "to the client portal" if portal or not to else f"to {plural(len(to.split(', ')), 'person', 'people')}"
        out.append(Step(name, text, (r["sent_at"] if r else None) or (sent["issued_at"] if sent else None), "ok"))
    elif task is not None and task["status"] in tasks.PENDING:
        out.append(Step(name, "Being sent now" if task["status"] == "running" else "Queued, not sent yet", tone="warn"))
    elif r and r["error"]:
        unsure = mailer.not_confirmed(r["error"])
        text = "It may not have arrived" if unsure else "It didn't send"
        out.append(Step(name, text, tone="warn" if unsure else "bad"))
    else:
        out.append(Step(name, "Not yet"))
    return out


# -- Recommendations and notes ------------------------------------------------------------------------


def actions(conn, tenant_id: int) -> list:
    return conn.execute(
        "SELECT * FROM report_actions WHERE tenant_id = ? ORDER BY position, id", (tenant_id,)
    ).fetchall()


def add_action(
    conn,
    tenant_id: int,
    title: str,
    detail: str,
    user: str,
    *,
    rule_key: str | None = None,
    status: str = "planned",
    target_month: str | None = None,
) -> int:
    position = conn.execute(
        "SELECT COALESCE(MAX(position), 0) + 1 FROM report_actions WHERE tenant_id = ?", (tenant_id,)
    ).fetchone()[0]
    return conn.execute(
        "INSERT INTO report_actions (tenant_id, title, detail, rule_key, status, target_month, position,"
        " created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (tenant_id, title, detail, rule_key, status, target_month, position, user, utcnow(), utcnow()),
    ).lastrowid


def update_action(conn, action, status: str, target_month: str | None) -> None:
    done_at = (action["done_at"] or utcnow()) if status == "done" else None
    conn.execute(
        "UPDATE report_actions SET status = ?, target_month = ?, done_at = ?, updated_at = ? WHERE id = ?",
        (status, target_month, done_at, utcnow(), action["id"]),
    )


def move_action(conn, action, direction: int) -> None:
    """Swap with the neighbour above (-1) or below (+1)."""
    items = actions(conn, action["tenant_id"])
    ids = [a["id"] for a in items]
    i = ids.index(action["id"])
    j = i + direction
    if not 0 <= j < len(ids):
        return
    ids[i], ids[j] = ids[j], ids[i]
    conn.executemany("UPDATE report_actions SET position = ? WHERE id = ?", [(n, a) for n, a in enumerate(ids)])


def suggestions(conn, tenant) -> list[dict]:
    """What the review screen offers for "What we recommend next": projects worth proposing (half a day or
    more, from ``projects.assess``, not declined), then quick fixes, each worst first.

    Each is ``{"rule_key", "kind", "title", "detail", "severity", "effort"}``. ``rule_key`` is a project's
    ``project:<key>``, a check's key or ``signal:<key>``; the title is what lands on the client's report."""
    found = projects.assess(conn, tenant)
    out = [
        {
            "rule_key": f"project:{rec.project.key}",
            "kind": "project",
            "title": f"Project: {rec.project.title}",
            "detail": rec.project.pitch,
            "severity": rec.severity,
            "effort": rec.effort,
        }
        for rec in found.projects
        if rec.status != "declined"
    ]
    out += [
        {
            "rule_key": r.key,
            "kind": "quick",
            "title": r.action or r.title,
            "detail": r.summary,
            "severity": r.severity,
            "effort": r.effort,
        }
        for r in found.quick_fixes
    ]
    return out


def notes(conn, tenant_id: int, staff: bool) -> list:
    where = "" if staff else " AND visibility = 'client'"
    return conn.execute(f"SELECT * FROM finding_notes WHERE tenant_id = ?{where} ORDER BY id", (tenant_id,)).fetchall()


# -- Leaving things out of one client's month --------------------------------------------------------

# Parts of the monthly review a reviewer can leave out (``part:<key>``), in the order the report has them.
PARTS = {
    "next": "What needs a decision, and what we recommend next",
    "summary": "At a glance: the plain-English summary",
    "kpis": "Key figures",
    "breakdown": "Checks by severity",
    "month_chart": "Findings found and fixed each month",
    "did": "What we did",
    "standard": "What we promised: the client against its standard",
    "changes": "What changed",
    "secure_score": "Secure Score chart",
    "licences": "Licences",
    "passing": "In good shape",
    "accepted": "Accepted risks",
    "not_checked": "Not checked",
}
ITEM_RE = re.compile(
    r"check:[a-z0-9_]{1,80}|kpi:[a-z0-9_.]{1,80}|action:\d{1,12}|part:[a-z_]{1,40}|block:\d{1,12}:[a-z0-9]{1,16}"
    r"|notes:\d{1,12}"
)


def hidden(conn, tenant_id: int, period: str) -> set[str]:
    """What's left out of the client's copy of ``period`` (``report_hidden``)."""
    return {
        r[0]
        for r in conn.execute("SELECT item FROM report_hidden WHERE tenant_id = ? AND period = ?", (tenant_id, period))
    }


def valid_item(conn, tenant_id: int, item: str) -> bool:
    """An item a reviewer may leave out of this client's report: well formed, and naming a part, figure,
    check, design or this client's own recommendation."""
    if not ITEM_RE.fullmatch(item or ""):
        return False
    kind, _, rest = item.partition(":")
    if kind == "part":
        return rest in PARTS
    if kind == "kpi":
        return rest in {k for k, _ in designs.KPI_OPTIONS}
    if kind == "check":
        return rest in {r.key for r in RULES}
    if kind == "action":
        return (
            conn.execute(
                "SELECT 1 FROM report_actions WHERE id = ? AND tenant_id = ?", (int(rest), tenant_id)
            ).fetchone()
            is not None
        )
    design_id, _, block_id = rest.partition(":")
    row = designs.get(conn, int(design_id))
    if row is None:
        return False
    return kind == "notes" or any(b["id"] == block_id for b in designs.document(row)["blocks"])


def checks_left_out(items) -> frozenset[str]:
    """The checks among what's left out of a client's copy (``hidden``), by key."""
    return frozenset(item.removeprefix("check:") for item in items or () if item.startswith("check:"))


# -- Serious problems the client won't see ------------------------------------------------------------

SERIOUS = ("critical", "high")
REASON_MAX = 500
# What the reviewer can pick when they leave one out, with their own words or instead of them. For the team only.
REASONS = (
    "They already know about it",
    "We're fixing it now",
    "We'll talk to them about it first",
    "It isn't a problem for them",
)
DECIDE = "Decide about each serious problem the client won't see, then approve it."


@dataclass
class Unseen:
    """A check with critical or high problems that this month's copy leaves out, or that is only in it because somebody
    put it there (``included``), and what was decided about it. Leaving it out needs a reason, which is the team's."""

    key: str
    severity: str
    about: frozenset[str]  # which of its findings are serious, by ``findings.finding_key``
    held_back: bool  # nobody picked its report for the client; else the reviewer left it out
    included: bool = False
    row: object = None  # what was decided this month
    before: object = None  # and the last time, in an earlier month
    result: object = None  # the ``RuleResult``, on the review page
    months: int = 0  # how many months running before this one it was left out

    @property
    def decided(self) -> bool:
        """Included, or left out with a reason given for all of this: more of them, or worse, is asked about again."""
        if self.included:
            return True
        r = self.row
        return (
            r is not None
            and not r["included"]
            and SEVERITY_RANK[r["severity"]] <= SEVERITY_RANK[self.severity]
            and self.about <= set(json.loads(r["about"]))
        )


def _serious_in(results) -> dict[str, dict[str, str]]:
    """{check: {finding key: severity}} of the open critical and high findings in a review's results."""
    found = {r.key: {} for r in results}
    for r in results:
        for f in r.findings:
            if f.severity in SERIOUS:
                key = finding_key(f)
                found[r.key][key] = min(found[r.key].get(key, "high"), f.severity)  # "critical" sorts first
    return {key: about for key, about in found.items() if about}


def _serious_stored(conn, tenant_id: int, checks) -> dict[str, dict[str, str]]:
    """The same from the stored findings, for the pages over every client."""
    found: dict[str, dict[str, str]] = {}
    for f in conn.execute(
        "SELECT rule_key, object_id, severity FROM findings WHERE tenant_id = ? AND resolved_at IS NULL"
        f" AND severity IN ('critical', 'high') AND {delivery.NOT_ACCEPTED.replace(':now', '?')}",
        (tenant_id, utcnow()),
    ):
        if f["rule_key"] in checks:
            found.setdefault(f["rule_key"], {})[f["object_id"]] = f["severity"]
    return found


def unseen(conn, tenant_id: int, period: str, results=None, month: dict | None = None) -> list[Unseen]:
    """The checks with serious open problems that the client's copy of ``period`` leaves out, and those included this
    month though nobody picked their report, worst first. ``results`` are the review's own, before anything is left
    out; without them the stored findings are read. ``month`` is the copy to judge (``report_context``), read now when
    not given."""
    if month is None:
        month = report_context(conn, tenant_id, period, staff=False)["month_end"]
    out, included = checks_left_out(month["hidden"]), set(month.get("included") or ())
    asked = out | included
    if not asked:
        return []
    found = _serious_stored(conn, tenant_id, asked) if results is None else _serious_in(results)
    by_key = {r.key: r for r in results or ()}
    rows = conn.execute(
        "SELECT * FROM report_decisions WHERE tenant_id = ? AND period <= ? ORDER BY period", (tenant_id, period)
    ).fetchall()
    now = {r["rule_key"]: r for r in rows if r["period"] == period}
    before = {r["rule_key"]: r for r in rows if r["period"] != period}
    kept_out = {(r["rule_key"], r["period"]) for r in rows if not r["included"]}

    def running(key: str) -> int:
        n = 0
        while (key, shift_period(period, -(n + 1))) in kept_out:
            n += 1
        return n

    held_back = client_portal.checks_held_back(conn, tenant_id)
    items = [
        Unseen(
            key,
            min(about.values()),
            frozenset(about),
            key in held_back,
            key not in out,
            now.get(key),
            before.get(key),
            by_key.get(key),
            running(key),
        )
        for key, about in found.items()
        if key in asked
    ]
    return sorted(items, key=lambda i: (SEVERITY_RANK[i.severity], i.key))


def undecided(conn, tenant_id: int, period: str, results=None, month: dict | None = None) -> list[Unseen]:
    """Those somebody has to decide about before the month can be approved."""
    return [i for i in unseen(conn, tenant_id, period, results, month) if not i.decided]


def decide(conn, tenant_id: int, period: str, item: Unseen, user: str, *, include: bool, reason: str = "") -> None:
    """Put a problem in this month's copy, or leave it out and keep why. Including one whose report nobody picked for
    the client puts it in this month only: what they see in the portal otherwise stays as it was chosen."""
    if include:
        put_back(conn, tenant_id, period, f"check:{item.key}")
        if not item.held_back:
            return
    conn.execute(
        "INSERT INTO report_decisions (tenant_id, period, rule_key, included, reason, severity, about, decided_by,"
        " decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(tenant_id, period, rule_key) DO UPDATE SET"
        " included = excluded.included, reason = excluded.reason, severity = excluded.severity,"
        " about = excluded.about, decided_by = excluded.decided_by, decided_at = excluded.decided_at",
        (
            tenant_id,
            period,
            item.key,
            int(include),
            "" if include else reason,
            item.severity,
            json.dumps(sorted(item.about)),
            user,
            utcnow(),
        ),
    )


def _included(conn, tenant_id: int, period: str) -> list[str]:
    """The checks put in this month's copy though nobody picked their report for the client."""
    return [
        r[0]
        for r in conn.execute(
            "SELECT rule_key FROM report_decisions WHERE tenant_id = ? AND period = ? AND included = 1"
            " ORDER BY rule_key",
            (tenant_id, period),
        )
    ]


def leave_out(conn, tenant_id: int, period: str, item: str, user: str) -> None:
    conn.execute(
        "INSERT INTO report_hidden (tenant_id, period, item, created_by, created_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(tenant_id, period, item) DO NOTHING",
        (tenant_id, period, item, user, utcnow()),
    )


def put_back(conn, tenant_id: int, period: str, item: str | None = None) -> int:
    """Put one item back in the report, or every one (``item`` None). Returns how many came back. The reason one was
    left out goes with it, so leaving it out again asks again."""
    conn.execute(
        "DELETE FROM report_decisions WHERE tenant_id = :t AND period = :p AND included = 0 AND 'check:' || rule_key"
        " IN (SELECT item FROM report_hidden WHERE tenant_id = :t AND period = :p AND (:i IS NULL OR item = :i))",
        {"t": tenant_id, "p": period, "i": item},
    )
    if item is None:
        return conn.execute(
            "DELETE FROM report_hidden WHERE tenant_id = ? AND period = ?", (tenant_id, period)
        ).rowcount
    return conn.execute(
        "DELETE FROM report_hidden WHERE tenant_id = ? AND period = ? AND item = ?", (tenant_id, period, item)
    ).rowcount


def report_context(conn, tenant_id: int, period: str, *, staff: bool, approved_only: bool = False) -> dict:
    """What the monthly review template shows on top of the built report, as ``month_end``.

    ``staff`` False for anything a client sees: their page and every PDF. Staff-only notes are then left out.
    ``approved_only`` (a client opening their live report) shows nothing until the month is approved or sent,
    so work in progress isn't read before it's signed off, and then the copy that was approved
    (``approved_copy``): a change made since waits until the month is approved again. For a client whose months
    wait for approval it says so (``waiting``), and nothing asks them for a decision yet. What the reviewer left
    out (``hidden``) is left out either way, and callers drop the checks and figures with
    ``monthly_review.leave_out``. So are the checks whose report nobody picked for this client (``held_back``, from
    ``client_portal.checks_held_back``): as that is now, also in a month approved before, so it's never stored.
    The reviewer can put one of those in this month's copy (``included``, ``decide``). ``says_left_out`` is False for a
    month approved before copies said that something was left out: it stays as it was approved.
    """
    month = _month(conn, tenant_id, period, staff=staff, approved_only=approved_only)
    held_back = {f"check:{key}" for key in client_portal.checks_held_back(conn, tenant_id)} - month["hidden"]
    held_back -= {f"check:{key}" for key in month["included"]}
    month |= {"hidden": month["hidden"] | held_back, "held_back": held_back, "staff": staff, "period": period}
    return {"month_end": month}


def _month(conn, tenant_id: int, period: str, *, staff: bool, approved_only: bool) -> dict:
    """The month as ``report_context`` picks it, with what the reviewer left out and nothing more."""
    r = review(conn, tenant_id, period)
    if approved_only:
        if state_of(conn, tenant_id, period, r) not in ("approved", "sent"):
            return {
                "commentary": "",
                "actions": [],
                "notes": {},
                "hidden": hidden(conn, tenant_id, period),
                "waiting": needs_approval(conn, tenant_id),
                "included": [],
                "says_left_out": True,
            }
        if (copy := approved_copy(r)) is not None:
            return copy | {"approved_at": r["approved_at"]}
        if r is not None and r["approved_at"]:  # approved before the copy was kept
            return _month_parts(conn, tenant_id, period, r, staff) | {
                "says_left_out": False,
                "approved_at": r["approved_at"],
            }
    return _month_parts(conn, tenant_id, period, r, staff)


def _month_parts(conn, tenant_id: int, period: str, r, staff: bool) -> dict:
    """The month's commentary, recommendations, notes and what's left out, as they are now."""
    left_out = hidden(conn, tenant_id, period)
    recent = period_start(shift_period(period, -1))
    items = [
        dict(
            a,
            status_label=ACTION_STATUSES[a["status"]],
            target_label=issued.period_label(a["target_month"]) if a["target_month"] else "",
        )
        for a in actions(conn, tenant_id)
        if (a["status"] != "done" or (a["done_at"] or "") >= recent) and f"action:{a['id']}" not in left_out
    ]
    by_rule: dict[str, list] = {}
    for n in notes(conn, tenant_id, staff):
        by_rule.setdefault(n["rule_key"], []).append(dict(n))
    return {"commentary": r["commentary"] if r else "", "actions": items, "notes": by_rule, "hidden": left_out} | {
        "included": _included(conn, tenant_id, period),
        "says_left_out": True,
    }


def _copy_json(month: dict) -> str:
    """A client's copy of the month (``report_context(..., staff=False)["month_end"]``), to compare with another."""
    copy = {
        "commentary": month["commentary"],
        "actions": month["actions"],
        "notes": month["notes"],
        "hidden": sorted(month["hidden"] - month.get("held_back", set())),
    }
    if month["included"]:  # only then, so one approved before there was such a thing still compares as the same
        copy["included"] = month["included"]
    return json.dumps(copy, sort_keys=True)


def approved_copy(r) -> dict | None:
    """The client's copy of the month as it was approved, or None: never approved, approved before the copy
    was kept, or sent by an automatic plan."""
    if r is None or not r["approved_copy"]:
        return None
    copy = json.loads(r["approved_copy"])
    return {"included": [], "says_left_out": False, **copy, "hidden": set(copy["hidden"])}


def changed_since_approval(conn, tenant_id: int, period: str, r=None, state: str | None = None) -> bool:
    """Whether the commentary, recommendations, client-visible notes or what's left out changed since the month
    was approved: the client still sees the approved copy until it's approved again."""
    r = r if r is not None else review(conn, tenant_id, period)
    state = state or state_of(conn, tenant_id, period, r)
    if state not in ("approved", "sent") or r is None or not r["approved_copy"]:
        return False
    now = _copy_json(_month_parts(conn, tenant_id, period, r, staff=False))
    return now != _copy_json(approved_copy(r))


# -- Approval ----------------------------------------------------------------------------------------


class ApprovalError(Exception):
    pass


# Why an approval stopped (``changed_since_seen``).
LOOK_AGAIN = "Something changed after it was approved, so nothing was sent. Look at the review again, then approve it."


def _stamp(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:20]


def copy_seen(conn, tenant, period: str) -> str:
    """The half of ``looked_at`` the team decides: the client's copy of the month (commentary, recommendations, notes
    and what's left out, with why), which accounts they said are its emergency ones, and the standards it shows."""
    parts = _month_parts(conn, tenant["id"], period, review(conn, tenant["id"], period), staff=False)
    decided = conn.execute(
        "SELECT rule_key, included, reason FROM report_decisions WHERE tenant_id = ? AND period = ? ORDER BY rule_key",
        (tenant["id"], period),
    ).fetchall()
    return _stamp(
        [list(d) for d in decided],
        _copy_json(parts),
        sorted(client_portal.checks_held_back(conn, tenant["id"])),
        sorted(emergency.confirmed(conn, tenant["id"])),
        [[s.id, s.name, sorted(s.checks)] for s in standards.in_review(conn, tenant["id"])],
    )


def looked_at(conn, tenant, period: str, now: datetime | None = None) -> str:
    """What someone about to approve the client's month is looking at: its open findings, what would be sent and to
    whom, and the team's part of it (``copy_seen``). A page puts it in its Approve form, and nothing is sent when it's
    no longer the same: findings are read through the day, and a colleague may be writing in the same review."""
    now = (now or datetime.now(UTC)).strftime(ISO)
    found = conn.execute(
        "SELECT id, severity, subject, detail FROM findings WHERE tenant_id = ? AND resolved_at IS NULL"
        " AND (accepted_at IS NULL OR (accepted_until IS NOT NULL AND accepted_until <= ?)) ORDER BY id",
        (tenant["id"], now),
    ).fetchall()
    plan, link = plan_for(conn, tenant["id"])
    schedule = None
    if link is not None and link["schedule_id"]:
        schedule = conn.execute("SELECT * FROM email_schedules WHERE id = ?", (link["schedule_id"],)).fetchone()
    gets = delivery.who_gets(conn, schedule)[0] if schedule is not None else []
    going_to = sorted([c["id"], c["email"]] for c in gets)  # an address can be changed on the same contact
    sends = [plan[k] for k in PLAN_COLUMNS] if plan is not None else []
    custom = [i for r in json.loads(plan["reports"] or "[]") if (i := designs.id_of(r))] if plan is not None else []
    drawn = [[d["id"], d["name"], d["settings"], d["blocks"]] for i in custom if (d := designs.get(conn, i))]
    return f"{_stamp([list(f) for f in found], sends, going_to, drawn)}.{copy_seen(conn, tenant, period)}"


def changed_since_seen(conn, tenant, period: str, seen: str | None) -> bool:
    """Whether the month isn't what the person approving it saw. A page that doesn't say what it showed (one opened
    before an update) counts as changed, so the person looks at it as it is now."""
    return not seen or seen != looked_at(conn, tenant, period)


def frozen_files(conn, tenant_id: int, period: str) -> list:
    """The files of the period's latest approval: what a re-issue sends. A file an earlier approval had and
    this one doesn't (a report dropped from the plan, or named after the tenant's old name) isn't sent.

    One approval stores each of its files once, in one transaction (``freeze``), so its rows are the newest
    run of rows with one approval time and no file name twice."""
    batch: list = []
    for row in conn.execute(
        "SELECT * FROM issued_reports WHERE tenant_id = ? AND period = ? AND trigger = 'approval' ORDER BY id DESC",
        (tenant_id, period),
    ):
        if batch and (
            row["approved_at"] != batch[0]["approved_at"] or any(row["filename"] == b["filename"] for b in batch)
        ):
            break
        batch.append(row)
    return batch[::-1]


def render_files(
    app, conn, tenant, period: str, now: datetime | None = None, *, month: dict | None = None, report=None
) -> list[tuple[str, str, bytes]]:
    """Build the plan's files for the month (the slow part of approving). Reads only, so it runs outside
    the write transaction and the worker's collections aren't held up while PDFs render. ``month`` is the
    client's copy of the month to print (``report_context``) and ``report`` the review, both read now when not given.
    Refused while a serious problem it leaves out hasn't been decided about: every approval comes through here, one at
    a time or many."""
    now = now or datetime.now(UTC)
    if month is None:
        month = report_context(conn, tenant["id"], period, staff=False)["month_end"]
    plan, _ = plan_for(conn, tenant["id"])
    if plan is None:
        raise ApprovalError(f"{tenant['name']} isn't on a report plan")
    if reason := nothing_to_send(conn, tenant, plan):
        raise ApprovalError(reason)
    keys = json.loads(plan["reports"] or "[]")
    report = report or monthly_review.build(conn, tenant, now, period=period)
    if undecided(conn, tenant["id"], period, report.results, month):
        raise ApprovalError(DECIDE)
    return delivery._attachments(
        app,
        conn,
        tenant,
        keys,
        bool(plan["include_xlsx"]),
        now,
        report,
        review_context={"month_end": month},
        pdf=pdf_choice.emailed(plan),
    )


def nothing_to_send(conn, tenant, plan) -> str | None:
    """Why approving the client's month would send nothing, or None. Approving such a month marked it
    Approved with no report going out, so the review screen and the queue refuse it, as the timer does."""
    if stopped(conn, tenant["id"]):
        return _stopped_text(tenant)
    if delivery.nothing_collected(conn, tenant["id"]):
        return (
            f"Nothing has been collected for {tenant['name']} yet, so there's no report to send."
            " Check its connection under Settings."
        )
    if waits := first_reports.held(conn, tenant):
        return waits.text
    if not delivery.attachment_plan(tenant, json.loads(plan["reports"] or "[]"), bool(plan["include_xlsx"]), conn):
        if delivery.report_titles(plan["reports"], conn):
            return f"The plan “{plan['name']}” only sends PDFs, and this server can't make them. Add a spreadsheet."
        # Its only report was a design that has since been deleted.
        return f"The plan “{plan['name']}” has no reports to send. Choose one on the plan first."
    return None


def freeze(
    app,
    conn,
    tenant,
    period: str,
    user: str,
    *,
    reason: str | None = None,
    now: datetime | None = None,
    files: list[tuple[str, str, bytes]] | None = None,
    month: dict | None = None,
    report=None,
    kept: bytes | None = None,
) -> list[int]:
    """Store the plan's files for the month, with the month's commentary and client-visible notes, in
    issued_reports and mark the month approved. ``files`` from ``render_files`` (built here when not given),
    with ``month``, the client's copy they were built from: it's kept as the approved copy the client's live
    report shows (``approved_copy``). The client's grade in it is kept as well, from ``report``, the review the files
    were built from (``grades.keep_sent``), and so is that whole review, which is what the client's pages show from now
    on (``client_sees``): ``kept`` when it's packed already (``kept_review.pack``)."""
    now = now or datetime.now(UTC)
    plan, link = plan_for(conn, tenant["id"])
    if plan is None:
        raise ApprovalError(f"{tenant['name']} isn't on a report plan")
    if month is None:
        if files is not None:
            raise ValueError("files need the month they were built from")
        month = report_context(conn, tenant["id"], period, staff=False)["month_end"]
    if files is None:
        report = report or monthly_review.build(conn, tenant, now, period=period)
        files = render_files(app, conn, tenant, period, now, month=month, report=report)
    keys = json.loads(plan["reports"] or "[]")
    by_name = {name: key for key, name in delivery.attachment_plan(tenant, keys, bool(plan["include_xlsx"]), conn)}
    known = delivery.catalog_map(conn)
    stamp = now.strftime(ISO)
    ids = issued.archive(
        conn,
        tenant["id"],
        [
            issued.IssuedFile(
                by_name.get(name, ""),
                known[by_name[name]].title if by_name.get(name) in known else name,
                name,
                content_type,
                data,
            )
            for name, content_type, data in files
        ],
        period=period,
        trigger="approval",
        user=user,
        schedule_id=link["schedule_id"],
        now=stamp,
    )
    conn.execute(
        f"UPDATE issued_reports SET approved_by = ?, approved_at = ?, reason = ?"
        f" WHERE id IN ({','.join('?' * len(ids))})",
        (user, stamp, reason, *ids),
    )
    update_review(
        conn,
        tenant["id"],
        period,
        user,
        state="approved",
        approved_by=user,
        approved_at=stamp,
        approved_copy=json.dumps(json.loads(_copy_json(month)) | {"says_left_out": True}, sort_keys=True),
        error=None,
    )
    if report is not None:
        kept_review.keep(conn, tenant["id"], period, stamp, kept or kept_review.pack(report))
        graded = monthly_review.client_copy(report, month).graded
        grades.keep_sent(conn, tenant["id"], period, graded, stamp)
    return ids


def deliver(
    app, conn, vault, tenant, period: str, user: str, now: datetime | None = None, on_sent=None, once_key: str = ""
) -> str | None:
    """Send the frozen files per the plan, or publish them (they're already in the report history).
    Returns an error message, or None once the month is Sent. An email plan with nobody to send to returns
    an error too: the month stays Approved until it really goes out.

    The email's delivery record, the schedule, the recipients on the issued files and the Sent state are
    written in one transaction after the email goes, with ``on_sent()``. A worker that stops between handing the
    email over and that commit can't know whether it arrived: the next one doesn't send it again, and the month
    stays Approved, saying so, until someone does (``mailer.Unconfirmed``). ``once_key`` names the post that says
    the report is ready."""
    now = now or datetime.now(UTC)
    plan, link = plan_for(conn, tenant["id"])
    rows = frozen_files(conn, tenant["id"], period)
    if plan is None or not rows:
        return "Approve it first"
    if stopped(conn, tenant["id"]):  # while the approval waited its turn, or before Send again
        error = _stopped_text(tenant)
        with store.atomic(conn):
            update_review(conn, tenant["id"], period, user, error=error)
            audit(conn, user, "report_send_failed", tenant["id"], period)
        return error
    schedule = (
        conn.execute("SELECT * FROM email_schedules WHERE id = ?", (link["schedule_id"],)).fetchone()
        if link["schedule_id"]
        else None
    )
    contacts, left = delivery.who_gets(conn, schedule) if schedule else ([], [])

    def sent(conn) -> None:
        update_review(conn, tenant["id"], period, user, state="sent", sent_at=now.strftime(ISO), error=None)
        audit(conn, user, "report_sent", tenant["id"], period)
        if on_sent is not None:
            on_sent()

    if plan["delivery"] == "email" and not contacts:
        # The files are in the report history, but nobody was emailed: that isn't Sent. The month stays
        # Approved with the reason, so Send again emails these same files once the client has a contact.
        error = (
            mail_access.nobody_left(left)
            if left
            else f"Nobody to email: {tenant['name']} has no contacts on its report plan. Add one, then send it again."
        )
        with store.atomic(conn):
            if schedule is not None:
                # The month is done, so an automatic plan's timer doesn't email a live copy of it later.
                conn.execute(
                    f"UPDATE email_schedules SET last_period = {delivery.LATER_PERIOD}, attempts = 0,"
                    " retry_at = NULL WHERE id = ?",
                    (period, period, schedule["id"]),
                )
            update_review(conn, tenant["id"], period, user, error=error)
            audit(conn, user, "report_send_failed", tenant["id"], period)
        return error
    if plan["delivery"] == "email":
        to, bcc = delivery.split_recipients(contacts)

        def emailed(conn) -> None:
            conn.execute(
                f"UPDATE issued_reports SET recipients = ?, bcc = ? WHERE id IN ({','.join('?' * len(rows))})",
                (", ".join(to), ", ".join(bcc), *[r["id"] for r in rows]),
            )
            sent(conn)

        files = [(r["filename"], r["content_type"], bytes(r["data"])) for r in rows]
        error = delivery.send_frozen(
            app,
            conn,
            vault,
            schedule,
            tenant,
            period,
            files,
            user=user,
            now=now,
            on_sent=emailed,
            once_key=approval_key(tenant["id"], period),
        )
        if error:
            with store.atomic(conn):
                update_review(conn, tenant["id"], period, user, error=error[:1000])
                audit(conn, user, "report_send_failed", tenant["id"], period)
        else:
            delivery.report_ready(app, conn, vault, tenant, period, _titles(rows), once_key=once_key)
        return error
    # What the report says, for the next one to compare with. Only a client's first needs it.
    facts = first_facts(conn, tenant, period, now) if first_reports.is_first(conn, tenant["id"]) else {}
    with store.atomic(conn):
        first_reports.given(conn, tenant["id"], period, facts, now)
        if schedule is not None:
            # Published only: the period is done, so an automatic schedule doesn't send it again.
            conn.execute(
                f"UPDATE email_schedules SET last_period = {delivery.LATER_PERIOD}, attempts = 0,"
                " retry_at = NULL WHERE id = ?",
                (period, period, schedule["id"]),
            )
        sent(conn)
    delivery.report_ready(app, conn, vault, tenant, period, _titles(rows), emailed=False, once_key=once_key)
    return None


def first_facts(conn, tenant, period: str, now: datetime) -> dict:
    """What the client's copy of the month's review says, as ``first_reports`` keeps it."""
    me = report_context(conn, tenant["id"], period, staff=False)["month_end"]
    report = monthly_review.client_copy(monthly_review.build(conn, tenant, now, period=period), me)
    asked = summary.Decisions("") if "part:next" in me["hidden"] else summary.decisions(report, me["actions"])
    return first_reports.facts(report, asked)


def first_plan(conn, tenant, period: str, now: datetime | None = None) -> list[dict]:
    """What the client's first report says to do first: each step's title and check, and what's planned for it."""
    known = {f"action:{a['id']}": a for a in actions(conn, tenant["id"])}
    out = []
    for s in first_facts(conn, tenant, period, now or datetime.now(UTC))["steps"]:
        planned = ""
        if a := known.get(s["item"]):
            target = f", {issued.period_label(a['target_month'])}" if a["target_month"] else ""
            planned = ACTION_STATUSES[a["status"]] + target
        out.append({"title": s["title"], "check": s["check"], "planned": planned})
    return out


def arrived(conn, tenant, period: str, user: str) -> bool:
    """Someone checked: the month's email that couldn't be confirmed did arrive, so the month is Sent without sending
    it again. Returns whether there was one."""
    with store.atomic(conn):
        r = review(conn, tenant["id"], period)
        if r is None or r["state"] != "approved" or not mailer.not_confirmed(r["error"]):
            return False
        _, link = plan_for(conn, tenant["id"])
        failed = conn.execute(
            "SELECT * FROM email_deliveries WHERE tenant_id = ? AND period = ? AND kind = 'report'"
            " AND status = 'failed' ORDER BY id DESC",
            (tenant["id"], period),
        ).fetchall()
        # Another schedule's email can have failed since, to other people.
        went = next((d for d in failed if mailer.not_confirmed(d["error"])), None)
        at = went["created_at"] if went else utcnow()
        if went:
            ids = [f["id"] for f in frozen_files(conn, tenant["id"], period)]
            conn.execute(
                f"UPDATE issued_reports SET recipients = ?, bcc = ? WHERE id IN ({','.join('?' * len(ids))})",
                (went["recipients"], went["bcc"], *ids),
            )
        if link and link["schedule_id"]:
            conn.execute(
                f"UPDATE email_schedules SET last_period = {delivery.LATER_PERIOD}, attempts = 0, retry_at = NULL,"
                " last_status = 'sent', last_sent_at = ? WHERE id = ?",
                (period, period, at, link["schedule_id"]),
            )
        update_review(conn, tenant["id"], period, user, state="sent", sent_at=at, error=None)
        audit(conn, user, "report_arrived", tenant["id"], period)
    return True


def _titles(rows) -> list[str]:
    return list(dict.fromkeys(r["title"] for r in rows))


def approve(
    app, conn, vault, tenant, period: str, user: str, *, reason: str | None = None, now: datetime | None = None
) -> str | None:
    """Freeze and send (or publish) in this thread. Approving a month that was already approved is a re-issue
    and needs ``reason``; it stores the next version. Returns a send error, or None. The portal queues
    ``queue_approval`` instead, which does the same in the worker."""
    state = state_of(conn, tenant["id"], period)
    if state in ("approved", "sent") and not (reason or "").strip():
        raise ApprovalError("Say why it's being issued again")
    freeze(app, conn, tenant, period, user, reason=(reason or "").strip() or None, now=now)
    return deliver(app, conn, vault, tenant, period, user, now=now)


# -- Approval in the background ------------------------------------------------------------------


def approval_key(tenant_id: int, period: str) -> str:
    """One approval (or send) per tenant and period at a time."""
    return f"approve:{tenant_id}:{period}"


def queue_approval(
    conn,
    tenant,
    period: str,
    user: str,
    *,
    reason: str | None = None,
    send_only: bool = False,
    batch: str | None = None,
    seen: str | None = None,
) -> int:
    """Queue approving (freeze, then send or publish) a client's month, or with ``send_only`` sending the
    approved files again. Asking while one is queued or running returns that one, so it happens once. ``seen`` is what
    the person approving saw (``looked_at``): the worker stops if it has changed by the time it gets there.
    Without it (an approval already queued when the portal was updated) the worker has nothing to compare."""
    return tasks.enqueue(
        conn,
        "approve",
        key=approval_key(tenant["id"], period),
        tenant_id=tenant["id"],
        payload={"period": period, "user": user, "reason": reason, "send_only": send_only, "seen": seen},
        batch=batch,
        priority=tasks.PRIORITY_WAITING,
        user=user,
    )


def approval_task(conn, tenant_id: int, period: str):
    """The latest approval task for the client's month (queued, running or finished), or None."""
    return tasks.latest(conn, approval_key(tenant_id, period))


def approval_tasks(conn, period: str) -> dict:
    """{tenant id: latest approval task} for the month."""
    rows = conn.execute(
        "SELECT * FROM tasks WHERE id IN (SELECT MAX(id) FROM tasks WHERE kind = 'approve'"
        " AND key LIKE ? GROUP BY tenant_id)",
        (f"approve:%:{period}",),
    ).fetchall()
    return {r["tenant_id"]: r for r in rows}


def new_batch(period: str) -> str:
    return f"approve:{period}:{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}"


def latest_batch(conn, period: str) -> str | None:
    row = conn.execute(
        "SELECT batch FROM tasks WHERE batch LIKE ? ORDER BY id DESC LIMIT 1", (f"approve:{period}:%",)
    ).fetchone()
    return row["batch"] if row else None


@tasks.handler("approve")
def _approve_task(ctx: tasks.TaskContext) -> dict:
    """Freeze the month, then send or publish it. The freeze is checkpointed in its own transaction, so a
    worker that dies before the email goes doesn't freeze a second version when the task runs again."""
    conn, p = ctx.conn, ctx.payload
    period, user, reason = p["period"], p["user"], p.get("reason")
    tenant = ctx.tenant
    if tenant is None:
        raise tasks.TaskFailed("The client has been removed")
    if ctx.done == delivery.EMAILED:  # and then the worker stopped: all that's left is saying it's ready
        plan, _ = plan_for(conn, tenant["id"])
        titles = _titles(frozen_files(conn, tenant["id"], period))
        by_email = plan is not None and emailed(plan, conn, tenant["id"])
        key = delivery.ready_key(ctx)
        delivery.report_ready(ctx.app, conn, ctx.vault, tenant, period, titles, emailed=by_email, once_key=key)
        return {"state": "sent"}
    if refused := delivery.not_sending_to(tenant):  # Send again too, and a client paused while this waited
        raise tasks.TaskFailed(refused)
    if p.get("send_only"):
        if state_of(conn, tenant["id"], period) != "approved":
            return {"state": state_of(conn, tenant["id"], period)}
    elif ctx.done != "frozen":
        if state_of(conn, tenant["id"], period) in ("approved", "sent") and not reason:
            return {"state": state_of(conn, tenant["id"], period), "skipped": "already issued"}
        if _timer_sending(conn, ctx.cfg, tenant["id"]):
            raise tasks.TaskFailed(delivery.BEING_SENT)
        if p.get("seen") and changed_since_seen(conn, tenant, period, p["seen"]):
            raise tasks.TaskFailed(LOOK_AGAIN)
        ctx.progress("Building the reports")
        began = datetime.now(UTC)  # what comes in while the files are built is news for the next report
        # Read once: the files and the approved copy the client's live report shows are the same month, even
        # if someone edits the commentary while the files are built.
        month = report_context(conn, tenant["id"], period, staff=False)["month_end"]
        try:
            report = monthly_review.build(conn, tenant, began, period=period)
            files = render_files(ctx.app, conn, tenant, period, month=month, report=report)
            kept = kept_review.pack(report)
        except ApprovalError as exc:
            raise tasks.TaskFailed(str(exc)) from exc
        except Exception as exc:
            log.exception("Approving %s for tenant %s failed", period, tenant["id"])
            raise tasks.TaskFailed(f"Couldn't build the report: {type(exc).__name__}") from exc
        with transaction(conn, immediate=True):
            # Checked again inside the write lock: someone may have approved it while the files were built.
            if state_of(conn, tenant["id"], period) in ("approved", "sent") and not reason:
                return {"state": state_of(conn, tenant["id"], period), "skipped": "already issued"}
            if p.get("seen") and changed_since_seen(conn, tenant, period, p["seen"]):
                raise tasks.TaskFailed(LOOK_AGAIN)
            built = {"files": files, "month": month, "report": report, "kept": kept}
            freeze(ctx.app, conn, tenant, period, user, reason=reason, now=began, **built)
            audit(
                conn,
                user,
                "report_reissued" if reason else "report_approved",
                tenant["id"],
                period + (f": {reason[:200]}" if reason else ""),
            )
            ctx.checkpoint("frozen")
    if state_of(conn, tenant["id"], period) == "sent":
        return {"state": "sent"}  # an earlier attempt sent it and then stopped
    plan, _ = plan_for(conn, tenant["id"])
    ctx.progress("Sending" if plan and emailed(plan, conn, tenant["id"]) else "Publishing")
    with mailer.patient():  # a bulk approval sends faster than Microsoft 365 takes them; wait our turn
        error = deliver(
            ctx.app,
            conn,
            ctx.vault,
            tenant,
            period,
            user,
            on_sent=lambda: ctx.checkpoint(delivery.EMAILED),
            once_key=delivery.ready_key(ctx),
        )
    if error:
        raise tasks.TaskFailed(error)
    return {"state": "sent"}


def _timer_sending(conn, cfg, tenant_id: int) -> bool:
    """Whether an automatic plan's timer is sending the client's report right now, so approving would send the
    month a second time."""
    _, link = plan_for(conn, tenant_id)
    schedule = (
        conn.execute("SELECT * FROM email_schedules WHERE id = ?", (link["schedule_id"],)).fetchone()
        if link and link["schedule_id"]
        else None
    )
    return schedule is not None and delivery.being_sent(conn, schedule, cfg.timezone)


def emailed(plan, conn, tenant_id: int) -> bool:
    """Whether approving emails anyone (else it only publishes to the report history)."""
    if plan["delivery"] != "email":
        return False
    _, link = plan_for(conn, tenant_id)
    schedule = (
        conn.execute("SELECT * FROM email_schedules WHERE id = ?", (link["schedule_id"],)).fetchone()
        if link and link["schedule_id"]
        else None
    )
    return schedule is not None and bool(delivery.who_gets(conn, schedule)[0])


# -- What the client sees meanwhile ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClientSees:
    """Which month's review a client's own pages show (``client_sees``)."""

    waits: bool  # its reviews wait for approval; when they don't, it sees the review as it is now
    period: str | None  # None: it has no approved review to see yet
    approved_at: str | None = None
    kept: bool = False  # the review as it was approved, whatever has changed since

    @property
    def nothing(self) -> bool:
        return self.period is None


def client_sees(conn, tenant_id: int, period: str | None = None) -> ClientSees:
    """Which review the client sees in the month ``period`` (this one by default): the last approved one while its
    reviews wait for approval, and otherwise the one of today. A month that was approved or sent without the review
    being kept, before 2.32 or by a plan that didn't wait then, shows as it did: today's review with the approved
    copy of the month."""
    plan, _ = plan_for(conn, tenant_id)
    period = period or current_period((plan["timezone"] if plan else "") or "UTC")
    if plan is None or not waits_for_approval(plan):
        return ClientSees(False, period)
    kept = kept_review.when(conn, tenant_id)
    r = review(conn, tenant_id, period)
    if (kept is None or kept["period"] < period) and state_of(conn, tenant_id, period, r) in ("approved", "sent"):
        return ClientSees(True, period, r["approved_at"] if r is not None else None)
    if kept is None:
        return ClientSees(True, None)
    return ClientSees(True, kept["period"], kept["approved_at"], kept=True)


def review_sent(conn, tenant, month: str, period: str, now: datetime):
    """(the review, ``report_context``) for an email to the client about ``month``: the approved one where its reviews
    wait for approval and this month's has it, else the review as it is now, with nothing of the month until it's
    approved. ``period`` is the email's own, which can be a week or a quarter."""
    context = report_context(conn, tenant["id"], month, staff=False, approved_only=needs_approval(conn, tenant["id"]))
    sees = client_sees(conn, tenant["id"], month)
    kept = kept_review.load(conn, tenant) if sees.kept and sees.period == month else None
    return kept or monthly_review.build(conn, tenant, now, period=period), context


def left_out_for_client(conn, tenant_id: int, period: str) -> frozenset[str]:
    """The checks a client's live pages leave out in the month ``period``: this month's, and while it waits for
    approval also those of the review the client still sees, which leaves them out too."""
    month = report_context(conn, tenant_id, period, staff=False, approved_only=True)["month_end"]
    out = checks_left_out(month["hidden"])
    sees = client_sees(conn, tenant_id, period)
    if sees.kept and sees.period != period:
        out |= checks_left_out(_month(conn, tenant_id, sees.period, staff=False, approved_only=True)["hidden"])
    return frozenset(out)
