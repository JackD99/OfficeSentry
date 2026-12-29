"""Scheduled email delivery: what gets sent, to whom, and when.

* **Report schedules** send one tenant a bundle of reports (the monthly review,
  the insurance evidence pack, any detail report) weekly, monthly or quarterly,
  at a time in the schedule's own timezone.
* **Digests** send the MSP's own team one cross-tenant summary: the tenant
  digest, or (``reports`` is ``["upcoming"]``) the Coming up email of what falls
  due in the next 90 days (``upcoming.py``), or (``["today"]``) Today's ledger
  every weekday morning (``home.today``).
* **Alert emails** go out when a collection opens findings at or above a
  severity: the same event (``alerts.after_sync``) that posts to Teams, Slack
  or a webhook. Failed ones are retried by ``tick()``.

``tick()`` is the only entry point the worker needs. It is idempotent and
cheap, so it can run every minute: each schedule remembers the period it last
completed ("2026-10", "2026-W41", "2026-Q4"), and failures are retried with
backoff before the period is given up and shown as failed. In the worker it
queues each due email as a ``send_schedule`` task (``tasks.py``) rather than
building it, so a month-end morning of 200 reports never holds up the
worker's main loop.

Recipients are contacts. A tenant's contacts get the email in "To"; the MSP's
team (contacts with no tenant) get a hidden copy, so client contacts never see
internal addresses.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from flask import has_request_context

from . import (
    alerts,
    changes,
    client_portal,
    first_read,
    first_reports,
    grades,
    home,
    issued,
    mail_access,
    mailer,
    new_rows,
    numerals,
    once,
    own_check_alerts,
    own_checks,
    reach,
    schedule,
    setup_guide,
    store,
    tasks,
    tenant_groups,
    upcoming,
)
from .checks import PROBLEM_NAMES
from .collectors import core
from .db import utcnow, while_locked
from .findings import IS_FIXED, IS_NEWS
from .formatting import current as display
from .mail_access import About, LeftOut, Needs
from .mail_text import mail_detail, mail_name
from .mailer import Email, MailError
from .report_access import sent_report_capabilities, view_kind, whole_report_capabilities
from .reports import (
    answers,
    borrowed,
    branding,
    data_reports,
    defaults,
    designs,
    export,
    findings_report,
    kept_review,
    monthly_review,
    paper_names,
    pdf_choice,
    review_papers,
    rollups,
    said_once,
    scheme_export,
    schemes,
    schemes_cis,  # noqa: F401  (registers the schemes)
    schemes_cyber_essentials,  # noqa: F401
    schemes_essential_eight,  # noqa: F401
    schemes_forms,  # noqa: F401
    schemes_hipaa,  # noqa: F401
    schemes_iasme,  # noqa: F401
    schemes_iso27001,  # noqa: F401
    schemes_microsoft_baseline,  # noqa: F401
    schemes_nist_csf,  # noqa: F401
    schemes_soc2,  # noqa: F401
    schemes_uk_gdpr,  # noqa: F401
    stationery,
    summary,
    tables,
    unsure,
    views,
    workbook,
)
from .reports.pdf_choice import Choice
from .snapshot import TenantSnapshot
from .text import day, listed, plural, subject_label
from .times import ISO

log = logging.getLogger(__name__)

AS_BEFORE = Choice(pdf_choice.DETAILED)  # a PDF nobody was asked about, the letter and wording as the settings say

FREQUENCIES = {"weekly": "Weekly", "monthly": "Monthly", "quarterly": "Quarterly"}
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
ALERT_LEVELS = {"critical": ("critical",), "high": ("critical", "high")}
RETRY_DELAYS = (timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2))
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
DIGEST_LOOKBACK = {"weekly": timedelta(days=7), "monthly": timedelta(days=30), "quarterly": timedelta(days=91)}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV = "text/csv; charset=utf-8"
VIEW_FORMATS = {"pdf": "PDF", "xlsx": "XLSX", "csv": "CSV"}
VIEWS_KEY = "views"  # a digest schedule whose reports is ["views"]: saved views across tenants, team only
# A digest schedule whose reports is ["today"]: Today's ledger for the team, every weekday whatever its stored
# frequency. email_schedules.frequency only takes weekly, monthly and quarterly (migration 0006's CHECK), and
# widening a CHECK means rebuilding a table others point at, so the cadence comes from what it sends
# (``cadence``). It's stored as weekly.
LEDGER_KEY = "today"
WEEKDAYS = "weekdays"

# Offered in the schedule form; the server's own timezone and the schedule's
# current one are always added.
COMMON_TIMEZONES = (
    "UTC",
    "Europe/London",
    "Europe/Dublin",
    "Europe/Amsterdam",
    "Europe/Berlin",
    "Europe/Paris",
    "Europe/Madrid",
    "Europe/Stockholm",
    "Europe/Helsinki",
    "Africa/Johannesburg",
    "Asia/Dubai",
    "Asia/Kolkata",
    "Asia/Singapore",
    "Asia/Hong_Kong",
    "Asia/Tokyo",
    "Australia/Perth",
    "Australia/Brisbane",
    "Australia/Adelaide",
    "Australia/Sydney",
    "Australia/Melbourne",
    "Pacific/Auckland",
    "America/St_Johns",
    "America/Halifax",
    "America/New_York",
    "America/Toronto",
    "America/Chicago",
    "America/Denver",
    "America/Phoenix",
    "America/Los_Angeles",
    "America/Vancouver",
    "America/Anchorage",
    "Pacific/Honolulu",
)


# -- What can be sent ---------------------------------------------------------------


@dataclass(frozen=True)
class ReportOption:
    key: str
    title: str
    description: str
    pdf: bool
    xlsx: bool


def catalog(conn=None) -> list[ReportOption]:
    """Every report a schedule can include. Detail reports registered later appear automatically, and with
    ``conn`` the MSP's report designs (``design:<id>``, PDF only) too."""
    options = [
        ReportOption(
            "review",
            monthly_review.TITLE,
            "Key figures, what needs attention, what changed and licence waste.",
            True,
            True,
        ),
        ReportOption(
            monthly_review.SUMMARY_KEY,
            monthly_review.SUMMARY_TITLE,
            "The monthly review's two summary pages, without the appendix of detail.",
            True,
            False,
        ),
        ReportOption(
            "evidence",
            "Cyber insurance evidence pack",
            "The controls cyber insurers ask about, judged from the data, with the answers for the form.",
            True,
            True,
        ),
    ]
    if conn is not None:
        rows = designs.list_designs(conn)
        apart = designs.apart(rows)
        for row in rows:
            made = f"M{apart[row['id']][1:]}. " if row["id"] in apart else ""
            options.append(
                ReportOption(
                    designs.key_of(row["id"]),
                    row["name"],
                    made + (row["description"] or "Your custom report, built from blocks, as a PDF."),
                    True,
                    False,
                )
            )
    for key, (title, description, _collectors, _builder) in data_reports.REPORTS.items():
        options.append(ReportOption(f"data:{key}", title, description, False, True))  # forms leave out hidden()
    return options


def catalog_map(conn=None) -> dict[str, ReportOption]:
    return {o.key: o for o in catalog(conn)}


def report_titles(reports_json: str, conn=None) -> list[str]:
    known = catalog_map(conn)
    return [known[k].title for k in json.loads(reports_json or "[]") if k in known]


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "tenant"


def attachment_plan(tenant, keys: list[str], include_xlsx: bool, conn=None) -> list[tuple[str, str]]:
    """(report key, filename) for every file a bundle attaches, in order. Builds nothing. A report design
    (``design:<id>``) is a PDF, so it needs WeasyPrint and ``conn`` to be known. With ``conn``, a report that
    isn't there for the tenant (``data_reports.hidden()``: an add-on's report while the add-on is off, or isn't
    on for it) is left out, as a schedule made before it was hidden still names it."""
    slug = _slug(tenant["name"])
    pdf = export.pdf_available()
    known = catalog_map(conn)
    hide = data_reports.hidden(conn, tenant) if conn is not None else frozenset()
    out = []
    for key in keys:
        if key not in known or (key.startswith("data:") and key[5:] in hide):
            continue
        if key in ("review", "evidence"):
            stem = "security-review" if key == "review" else "security-evidence"
            if pdf:
                out.append((key, f"{stem}-{slug}.pdf"))
            if include_xlsx or not pdf:
                out.append((key, f"{stem}-{slug}.xlsx"))
        elif key == monthly_review.SUMMARY_KEY:
            if pdf:
                out.append((key, f"{monthly_review.SUMMARY_STEM}-{slug}.pdf"))
        elif designs.id_of(key) is not None:
            if pdf:
                out.append((key, f"{_slug(known[key].title)}-{slug}.pdf"))
        else:
            out.append((key, f"{key[5:]}-{slug}.xlsx"))
    return out


# -- Saved views ---------------------------------------------------------------------------
#
# A schedule can send people's saved views (web/saved_views.py): a report with its filters, hidden columns
# and sort, as a PDF, XLSX or CSV (one file per table the view shapes). A report schedule sends them for its
# tenant; a views schedule (a digest whose reports is ["views"]) stacks every tenant's rows, or one group's,
# like the All tenants "every row" page, and goes to the team only.


@dataclass(frozen=True)
class ScheduledView:
    report_key: str  # a detail report key, or findings_report.KEY / RESOLVED_KEY (tenant schedules only)
    name: str
    query: str
    format: str  # a key of VIEW_FORMATS
    saved_view_id: int | None = None
    id: int | None = None  # its email_schedule_views row, once saved

    @property
    def report_title(self) -> str:
        return view_report_title(self.report_key)

    @property
    def title(self) -> str:
        return f"{self.report_title}: {self.name}"

    def view(self) -> views.View:
        return views.View.parse(self.query)

    @property
    def others(self) -> list[str]:
        """The other reports it has columns from. Whoever it goes to needs what they need as well."""
        return self.view().reports

    @property
    def kind(self) -> str:
        return view_kind(self.report_key, self.others)


def view_report_title(key: str) -> str:
    if key in findings_report.TITLES:
        return findings_report.TITLES[key]
    if made := data_reports.source_of(key):
        return made.title
    return data_reports.REPORTS[key][0] if key in data_reports.REPORTS else key


def can_schedule_view(key: str, across: bool = False) -> bool:
    """Whether a saved view of report ``key`` can be emailed: any detail report, and for one tenant the
    Findings pages and what the report library's own rows allow (neither has an every-tenant version)."""
    if made := data_reports.source_of(key):
        return made.sent and not across
    return key in data_reports.REPORTS or (not across and key in findings_report.TITLES)


NOT_EMAILED = "a view of who or what changed isn't emailed"


def can_email_view(query: str) -> bool:
    """Whether a saved view can be emailed. One that asks who matters or what changed can't: that depends on who is
    reading, and on the day (``reports.answers``)."""
    return not views.View.parse(query).asks_about_rows


def schedule_views(conn, schedule_id: int | None) -> list[ScheduledView]:
    if not schedule_id:
        return []
    return [
        ScheduledView(r["report_key"], r["name"], r["query"], r["format"], r["saved_view_id"], r["id"])
        for r in conn.execute(
            "SELECT * FROM email_schedule_views WHERE schedule_id = ? ORDER BY position, id", (schedule_id,)
        )
    ]


def tenant_views(conn, schedule_id: int | None, tenant) -> list[ScheduledView]:
    """The schedule's saved views that ``tenant`` has: a view of a report that isn't there for it
    (``data_reports.hidden()``) isn't sent."""
    hide = data_reports.hidden(conn, tenant)

    def there(key: str) -> bool:
        made = data_reports.source_of(key)  # which may have been marked as never sent since the schedule was made
        return key not in hide and (made is None or (made.sent and (made.shown is None or made.shown(conn, tenant))))

    return [v for v in schedule_views(conn, schedule_id) if there(v.report_key)]


def set_schedule_views(conn, schedule_id: int, chosen: list[ScheduledView]) -> None:
    """The views a schedule sends, in order. One it sends already keeps its row, which what was on its list hangs on
    (``new_rows``): saving the form without changing that view mustn't take a new starting point."""
    there = {v.id: v for v in schedule_views(conn, schedule_id)}
    kept: dict[int, int] = {}  # place in ``chosen``: the row
    for i, v in enumerate(chosen):
        same = [
            row_id
            for row_id, old in there.items()
            if row_id not in kept.values()
            and old.report_key == v.report_key
            and (row_id == v.id or (v.id is None and v.saved_view_id and old.saved_view_id == v.saved_view_id))
        ]
        if same:
            kept[i] = same[0]
    gone = [(row_id,) for row_id in there if row_id not in kept.values()]
    conn.executemany("DELETE FROM email_schedule_views WHERE id = ?", gone)
    for i, v in enumerate(chosen):
        values = (v.saved_view_id, v.name, v.query, v.format, i)
        if i in kept:
            conn.execute(
                "UPDATE email_schedule_views SET saved_view_id = ?, name = ?, query = ?, format = ?, position = ?"
                " WHERE id = ?",
                (*values, kept[i]),
            )
        else:
            conn.execute(
                "INSERT INTO email_schedule_views (saved_view_id, name, query, format, position, schedule_id,"
                " report_key) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (*values, schedule_id, v.report_key),
            )


def view_format(fmt: str) -> str:
    """The format a view is sent in: a PDF needs WeasyPrint, so without it the spreadsheet goes instead."""
    return "xlsx" if fmt == "pdf" and not export.pdf_available() else fmt


def view_tables(v: ScheduledView) -> list[str]:
    """The slugs of the tables a view filters, sorts or hides columns of, in the order it names them, less the
    tables it leaves out."""
    return new_rows.shaped(v.view())


def view_plan(v: ScheduledView, stem: str) -> list[tuple[str, str]]:
    """(table slug or "", filename) for each file a view attaches. Builds nothing: a CSV is one file per
    table the view shapes."""
    fmt = view_format(v.format)
    if fmt != "csv":
        return [("", f"{stem}.{fmt}")]
    return [(t, f"{stem}-{t}.csv") for t in view_tables(v)]


def view_stem(v: ScheduledView, who: str) -> str:
    return f"{tables.slug(v.report_key)}-{tables.slug(v.name)}-{tables.slug(who)}"


def view_attachments(who: str, chosen: list[ScheduledView]) -> list[tuple[ScheduledView, str]]:
    """(view, filename) for every file the views attach, in order. ``who`` is the tenant or group name."""
    return [(v, name) for v in chosen for _, name in view_plan(v, view_stem(v, who))]


def nobody_there(contacts) -> bool:
    """Whether an email goes to the MSP's own team alone."""
    return all(c["tenant_id"] is None for c in contacts)


def shared_with(conn, tenant, contacts) -> data_reports.Opens | None:
    """What lends columns to an email these contacts get: what the client's portal shows, when one of them is the
    client's own (``borrowed.for_email``), else None."""
    if any(c["tenant_id"] is not None for c in contacts):
        return client_portal.for_tenant(conn, tenant["id"]).shows_report
    return None


def not_shared(conn, tenant, schedule) -> list[str]:
    """The reports whose columns are left out of a client's email, by title, since its own people don't see them."""
    if tenant is None or (shared := shared_with(conn, tenant, recipients(conn, "schedule", schedule["id"]))) is None:
        return []
    others = {
        key for v in tenant_views(conn, schedule["id"], tenant) for key in v.others if key in data_reports.REPORTS
    }
    return sorted(data_reports.REPORTS[k][0] for k in others if not (shared(k) and data_reports.whole(k, shared)))


def view_report(
    conn, tenant, v: ScheduledView, now: datetime, left_out=(), shared: data_reports.Opens | None = None
) -> data_reports.DataReport:
    """One tenant's report with the view applied, as its page, PDF and downloads show it, less what isn't emailed.
    ``left_out`` is what's left out of the client's copy of the month: those checks aren't in a view of the
    findings. ``shared`` is ``shared_with``'s."""
    from .month_end import checks_left_out  # imports this module

    if v.report_key in findings_report.TITLES:
        report = findings_report.build(
            conn,
            tenant,
            resolved=v.report_key == findings_report.RESOLVED_KEY,
            now=now,
            without=checks_left_out(left_out),
        )
    else:
        report = data_reports.to_send(answers.build(conn, tenant, v.report_key, now))
        report = borrowed.for_email(conn, tenant, now, shared=shared).add(report, v.view())
    return views.apply(report, v.view())


def view_files(
    app, conn, report, v: ScheduledView, stem: str, brand=None, pdf: Choice = AS_BEFORE, links: bool = False
) -> list[tuple[str, str, bytes]]:
    """The files for one view of an already viewed ``report``: the names ``view_plan`` promised (a CSV for a
    table the report no longer has is left out)."""
    files = []
    for table, filename in view_plan(v, stem):
        if filename.endswith(".pdf"):
            from .web.printing import cap_rows  # the web package imports this module

            data = _pdf(app, conn, "reports/detail.html", pdf, links, no_sheet=True, report=cap_rows(report))
            files.append((filename, "application/pdf", data))
        elif filename.endswith(".xlsx"):
            files.append((filename, XLSX, data_reports.to_xlsx(report, brand=brand or branding.load(conn))))
        else:
            slugs = views.table_slugs(report)
            if table in slugs:
                section = report.sections[slugs.index(table)]
                table = data_reports.section_table(section)
                files.append((filename, CSV, tables.to_csv(table, notice=unsure.why_empty(report, section))))
    return files


# -- When ------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _timezones() -> frozenset[str]:
    return frozenset(available_timezones())


def valid_timezone(name: str) -> bool:
    return bool(name) and name in _timezones()


def schedule_tz(schedule, default_tz: str) -> str:
    tz = schedule["timezone"] or default_tz
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"
    return tz


def schedule_cron(frequency: str, day_of_week: int, day_of_month: int, hour: int) -> str:
    """A schedule's send time as a cron expression for ``schedule.py`` (cron counts Sunday as 0)."""
    if frequency == WEEKDAYS:
        return f"0 {hour} * * 1-5"
    if frequency == "weekly":
        return f"0 {hour} * * {(day_of_week + 1) % 7}"
    if frequency == "monthly":
        return f"0 {hour} {day_of_month} * *"
    return f"0 {hour} {day_of_month} 1,4,7,10 *"


def period_key(frequency: str, d: date) -> str:
    if frequency == WEEKDAYS:
        return d.isoformat()
    if frequency == "weekly":
        iso_year, week, _ = d.isocalendar()
        return f"{iso_year}-W{week:02d}"
    if frequency == "monthly":
        return f"{d.year}-{d.month:02d}"
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def slot(
    frequency: str, day_of_week: int, day_of_month: int, hour: int, tz: str, now: datetime
) -> tuple[str, datetime]:
    """The latest send time at or before ``now`` (UTC) and the period it belongs to.

    The schedule is due while its ``last_period`` isn't that period. Only the
    latest slot counts, so a worker that was down sends once, not once per
    missed period.
    """
    due = schedule.previous_fire(schedule_cron(frequency, day_of_week, day_of_month, hour), tz, now)
    return period_key(frequency, due.astimezone(ZoneInfo(tz)).date()), due


def period_done(last: str | None, period: str) -> bool:
    """Whether a schedule whose last finished period is ``last`` has done ``period``. Keys of one frequency
    sort in time order, so a period that was sent ahead of its slot (approved early) counts as done too."""
    if not last:
        return False

    def kind(key: str) -> str:  # "2026-10" monthly, "2026-W41" weekly, "2026-Q4" quarterly, "2026-10-26" a day
        return ("D" if len(key) == 10 else "M") if key[5:6].isdigit() else key[5:6]

    return last == period or (kind(last) == kind(period) and last > period)


def cadence(s) -> str:
    """How often a schedule sends: its frequency, or every weekday for Today's ledger (``LEDGER_KEY``) and for saved
    views that go only when there's something new, where someone chose that."""
    return WEEKDAYS if is_ledger(s) or (_field(s, "only_new") and _field(s, "every_weekday")) else s["frequency"]


def schedule_slot(s, default_tz: str, now: datetime) -> tuple[str, datetime]:
    return slot(cadence(s), s["day_of_week"], s["day_of_month"], s["hour"], schedule_tz(s, default_tz), now)


def initial_period(frequency: str, day_of_week: int, day_of_month: int, hour: int, tz: str, now: datetime) -> str:
    """A new or edited schedule counts its latest send time as done, so saving never sends straight away."""
    return slot(frequency, day_of_week, day_of_month, hour, tz, now)[0]


def count_as_sent(conn, s, default_tz: str, now: datetime | None = None) -> None:
    """Take a schedule's latest send time as done, so it isn't sent for it. Never moves a schedule back."""
    fresh, _ = schedule_slot(s, default_tz, now or datetime.now(UTC))
    if not period_done(s["last_period"], fresh):
        conn.execute(
            "UPDATE email_schedules SET last_period = ?, attempts = 0, retry_at = NULL WHERE id = ?", (fresh, s["id"])
        )


def came_due(conn, cfg, now: datetime | None = None) -> list[dict]:
    """The schedules that would send at the next tick, with whose each is and what it sends."""
    now, found = now or datetime.now(UTC), []
    for s in conn.execute("SELECT * FROM email_schedules WHERE enabled = 1 ORDER BY id").fetchall():
        if _due(conn, s, cfg, now):
            tenant = store.get_tenant(conn, s["tenant_id"]) if s["tenant_id"] else None
            what = ", ".join(schedule_titles(s, conn))
            found.append({**dict(s), "client": tenant["name"] if tenant else None, "what": what})
    return sorted(found, key=lambda s: ((s["client"] or "").casefold(), s["what"]))


def skip_missed(conn, tenant_id: int, default_tz: str, now: datetime | None = None) -> None:
    """A client resumed after a pause: its report emails count their latest send time as done, as resuming one
    schedule does, so what came due while it was paused isn't emailed the moment it's back. A month-end
    month can still be approved and sent from Reviews. Never moves a schedule back."""
    now = now or datetime.now(UTC)
    rows = conn.execute("SELECT * FROM email_schedules WHERE tenant_id = ? AND kind = 'report'", (tenant_id,))
    for s in rows.fetchall():
        count_as_sent(conn, s, default_tz, now)


def next_send(s, default_tz: str, now: datetime | None = None) -> datetime | None:
    """When the schedule will next send, in its own timezone. None when paused."""
    if not s["enabled"]:
        return None
    now = now or datetime.now(UTC)
    tz = schedule_tz(s, default_tz)
    key, due = schedule_slot(s, default_tz, now)
    if not period_done(s["last_period"], key):  # due now, or waiting for a retry
        if s["retry_at"]:
            due = datetime.fromisoformat(s["retry_at"].replace("Z", "+00:00"))
        return due.astimezone(ZoneInfo(tz))
    cron = schedule_cron(cadence(s), s["day_of_week"], s["day_of_month"], s["hour"])
    return schedule.next_fire(cron, tz, now).astimezone(ZoneInfo(tz))


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def describe(s) -> str:
    at = f"at {s['hour']:02d}:00"
    if cadence(s) == WEEKDAYS:
        return f"Every weekday {at}"
    if s["frequency"] == "weekly":
        return f"Every {DAYS[s['day_of_week']]} {at}"
    if s["frequency"] == "monthly":
        return f"Monthly on the {ordinal(s['day_of_month'])} {at}"
    return f"Quarterly on the {ordinal(s['day_of_month'])} of Jan, Apr, Jul and Oct {at}"


def period_label(period: str) -> str:
    """What an email calls its period: "October 2026", "week of 5 Oct 2026", "Q4 2026" or "Monday 26 October 2026"
    (a ``period_key``)."""
    year, rest = period[:4], period[5:]
    if len(period) == 10:
        d = date.fromisoformat(period)
        return f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}"
    if rest.startswith("W"):
        monday = date.fromisocalendar(int(year), int(rest[1:]), 1)
        return f"week of {monday.day} {monday.strftime('%b %Y')}"
    if rest.startswith("Q"):
        return f"{rest} {year}"
    return date(int(year), int(rest), 1).strftime("%B %Y")


def email_period(schedule, default_tz: str, now: datetime) -> tuple[str, date]:
    """The period an email built at ``now`` is for, and the local day of its send time: the latest send time,
    not the clock. A retry that runs after midnight on the 1st, or a failed email sent again next week, still
    names the period it belongs to and carries that month's commentary."""
    period, due = schedule_slot(schedule, default_tz, now)
    return period, due.astimezone(ZoneInfo(schedule_tz(schedule, default_tz))).date()


def nothing_collected(conn, tenant_id: int) -> bool:
    """No collection has ever finished for the tenant, so a report would be empty."""
    return (
        conn.execute(
            "SELECT 1 FROM runs WHERE tenant_id = ? AND status IN ('succeeded', 'partial') LIMIT 1", (tenant_id,)
        ).fetchone()
        is None
    )


# -- Who ---------------------------------------------------------------------------------


def tenant_contacts(conn, tenant_id: int) -> list:
    return conn.execute(
        "SELECT * FROM contacts WHERE tenant_id = ? ORDER BY name COLLATE NOCASE, email", (tenant_id,)
    ).fetchall()


def team_contacts(conn) -> list:
    return conn.execute("SELECT * FROM contacts WHERE tenant_id IS NULL ORDER BY name COLLATE NOCASE, email").fetchall()


def system_contacts(conn) -> tuple[list, list[LeftOut]]:
    """The team contacts who get the alerts about Office Sentry itself and the reminders about certificates, and
    those whose account is disabled or deleted. These hold no client's data, so nothing else is asked."""
    return mail_access.sort_out(conn, team_contacts(conn), mail_access.Needs(), About())


def contacts_of(conn, user) -> list:
    """The contacts with an account's own address, the team's first. A contact isn't tied to an account, so it goes on
    getting emails when the account is disabled or loses a client."""
    own = [a for a in (user["username"], user["entra_upn"], user["alert_email"]) if a]
    return conn.execute(
        f"SELECT * FROM contacts WHERE email IN ({','.join('?' * len(own))}) ORDER BY tenant_id IS NOT NULL, id", own
    ).fetchall()


def add_contact(conn, tenant_id: int | None, name: str, email: str) -> int:
    """Add a contact, or return the existing one with that address (filling in a missing name)."""
    existing = conn.execute(
        "SELECT * FROM contacts WHERE IFNULL(tenant_id, 0) = ? AND email = ?", (tenant_id or 0, email)
    ).fetchone()
    if existing:
        if name and not existing["name"]:
            conn.execute("UPDATE contacts SET name = ? WHERE id = ?", (name, existing["id"]))
        return existing["id"]
    return conn.execute(
        "INSERT INTO contacts (tenant_id, name, email, created_at) VALUES (?, ?, ?, ?)",
        (tenant_id, name, email, utcnow()),
    ).lastrowid


def recipients(conn, owner: str, owner_id: int) -> list:
    table, col = (
        ("email_schedule_recipients", "schedule_id") if owner == "schedule" else ("email_alert_recipients", "alert_id")
    )
    return conn.execute(
        f"SELECT c.* FROM contacts c JOIN {table} r ON r.contact_id = c.id WHERE r.{col} = ?"
        " ORDER BY c.tenant_id IS NULL, c.name COLLATE NOCASE, c.email",
        (owner_id,),
    ).fetchall()


def set_recipients(conn, owner: str, owner_id: int, contact_ids: list[int]) -> None:
    table, col = (
        ("email_schedule_recipients", "schedule_id") if owner == "schedule" else ("email_alert_recipients", "alert_id")
    )
    conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (owner_id,))
    conn.executemany(
        f"INSERT OR IGNORE INTO {table} ({col}, contact_id) VALUES (?, ?)", [(owner_id, cid) for cid in contact_ids]
    )


def covered(conn, group_id: int | None) -> list:
    """The clients an email across clients covers now: every active one, or one group's."""
    in_group = " AND id IN (SELECT tenant_id FROM tenant_group_members WHERE group_id = :group)" if group_id else ""
    return conn.execute(
        f"SELECT * FROM tenants WHERE enabled = 1 AND archived_at IS NULL{in_group} ORDER BY name COLLATE NOCASE",
        {"group": group_id},
    ).fetchall()


def schedule_needs(conn, schedule) -> Needs:
    """What somebody has to be able to open to get a scheduled email: every client it covers, and there what each of
    its reports needs. Across clients also what the page with the same figures asks for."""
    if schedule["kind"] == "report":
        tenant = store.get_tenant(conn, schedule["tenant_id"])
        sent = {v.kind for v in tenant_views(conn, schedule["id"], tenant)}
        # Every report email opens with the security summary, but one that only sends what's new in a list.
        caps = set() if _field(schedule, "only_new", 0) else {"reports.security"}
        for key in sent | set(json.loads(schedule["reports"] or "[]")):
            caps |= sent_report_capabilities(conn, key)
        return Needs({tenant["id"]: frozenset(caps)}, {tenant["id"]: tenant["name"]})
    if is_views(schedule):
        reports = {key for v in schedule_views(conn, schedule["id"]) for key in (v.report_key, *v.others)}
        caps = {c for key in reports for c in whole_report_capabilities(key)}
    elif is_upcoming(schedule):
        caps = {"reports.tenant"}
    else:
        caps = {"reports.security", "reports.tenant"} if is_ledger(schedule) else {"reports.security"}
    tenants = covered(conn, None if is_upcoming(schedule) else schedule["group_id"])
    return Needs(
        {t["id"]: frozenset(caps) for t in tenants},
        {t["id"]: t["name"] for t in tenants},
        frozenset({"clients.compare"}),
    )


def alert_needs(tenant) -> Needs:
    """An alert about new findings names one client's."""
    return Needs({tenant["id"]: frozenset({"reports.security"})}, {tenant["id"]: tenant["name"]})


def who_gets(conn, schedule, accounts: mail_access.Accounts | None = None) -> tuple[list, list[LeftOut]]:
    """The people a scheduled email goes to now, and those on it who may no longer get it (``mail_access``)."""
    chosen = recipients(conn, "schedule", schedule["id"])
    if not chosen:
        return [], []
    return mail_access.sort_out(conn, chosen, schedule_needs(conn, schedule), About(schedule["id"]), accounts)


def who_gets_alert(conn, alert, tenant, accounts: mail_access.Accounts | None = None) -> tuple[list, list[LeftOut]]:
    """The same for an alert's emails about one client."""
    about = About(alert_id=alert["id"])
    return mail_access.sort_out(conn, recipients(conn, "alert", alert["id"]), alert_needs(tenant), about, accounts)


GROUP_DELETED = "It covered the client group “{group}”, which has been deleted. Edit it and choose who it covers first."


def split_recipients(contacts) -> tuple[list[str], list[str]]:
    """Client contacts in To, the MSP's team as a hidden copy (or in To when there's no client)."""
    to = [c["email"] for c in contacts if c["tenant_id"] is not None]
    team = [c["email"] for c in contacts if c["tenant_id"] is None]
    return (to, team) if to else (team, [])


def contact_label(c) -> str:
    return c["name"] or c["email"]


# -- Rendering --------------------------------------------------------------------------


def _cfg(app):
    return app.extensions["officesentry.config"]


def render(app, template: str, **context) -> str:
    """Render a template outside a web request too (the worker), with links to the portal."""
    from flask import has_request_context, render_template, url_for

    base = _cfg(app).base_url

    def link(endpoint, **values):
        return base + url_for(endpoint, **values)

    # Inside a web request ("Send now") reuse it: a nested request context would
    # run teardown and close the request's database connection.
    ctx = nullcontext() if has_request_context() else app.test_request_context(base_url=base)
    with ctx:
        page = render_template(template, link=link, **context)
    return numerals.document(page) if template.endswith(".html") else page


def _pdf(app, conn, template: str, choice: Choice = AS_BEFORE, links: bool = False, **context) -> bytes:
    """A PDF to attach. ``links`` puts links to Microsoft's admin centres in it: only when nobody at the
    client gets it, as on the client's own pages."""
    static = Path(app.static_folder)
    client = pdf_choice.client_of(context)
    known = client is not None and "tenant_ref" in client.keys()  # noqa: SIM118 - a sqlite row
    own = stationery.load(conn, client["id"] if known else None)
    given = {**context, "msp": branding.load(conn).display_name}
    if known:
        given["people"] = paper_names.of(conn, client)
    snap = TenantSnapshot(conn, client) if links and known else None
    template, more = pdf_choice.drawn(own, choice, template, given, snap)
    context |= more
    html = render(app, template, pdf=True, css_href=(static / "report.css").as_uri(), pdf_available=True, **context)
    return export.to_pdf(html, static.as_uri() + "/")


LOGO_CID = "brand-logo"


def email_brand(conn) -> tuple[dict, list[tuple[str, str, bytes]]]:
    """The MSP's name, colour, contact line and logo for an email template, and the logo to attach inline.

    The logo is sent as an inline attachment (``cid:``): Outlook and Gmail don't show data: images.
    """
    brand = branding.load(conn)
    ctx = {
        "msp_name": mailer.mail_settings(conn).get("msp_name") or brand.display_name,
        "accent": brand.accent,
        "on_accent": brand.on_accent,
        "contact": brand.contact,
        "logo": None,
        "ours": setup_guide.one_company(conn),  # it's their own company's install: no email calls it a client
    }
    image = branding.logo_image(brand)
    size = branding.fit(branding.image_size(image[1]), 32, 200) if image else None
    if not size:
        return ctx, []
    ctx["logo"] = {"src": f"cid:{LOGO_CID}", "width": size[0], "height": size[1]}
    return ctx, [(LOGO_CID, image[0], image[1])]


def client_file(app, conn, schedule, tenant, n: int, now: datetime | None = None) -> tuple[str, str, bytes] | None:
    """The ``n``th file a report schedule's email attaches (from 0), made as it would go now, for the page that shows
    it before it's sent. None when there isn't one."""
    from . import month_end  # imports this module

    now = now or datetime.now(UTC)
    xlsx = bool(schedule["include_xlsx"])
    plan = attachment_plan(tenant, json.loads(schedule["reports"] or "[]"), xlsx, conn)
    chosen = tenant_views(conn, schedule["id"], tenant)
    period, sent_on = email_period(schedule, _cfg(app).timezone, now)
    review, context = month_end.review_sent(conn, tenant, f"{sent_on.year}-{sent_on.month:02d}", period, now)
    if n < len(plan):
        key, name = plan[n]
        keys, views_ = [key], []
    else:
        every = view_attachments(tenant["name"], chosen)
        if n - len(plan) >= len(every):
            return None
        view, name = every[n - len(plan)]
        keys, views_ = [], [view]
    gets = who_gets(conn, schedule)[0]
    files = _attachments(
        app,
        conn,
        tenant,
        keys,
        xlsx,
        now,
        review,
        review_context=context,
        chosen_views=views_,
        shared=shared_with(conn, tenant, gets),
        pdf=pdf_choice.emailed(schedule),
        links=nobody_there(gets),
    )
    return next((f for f in files if f[0] == name), None)


def _attachments(
    app,
    conn,
    tenant,
    keys,
    include_xlsx,
    now,
    review=None,
    review_context: dict | None = None,
    chosen_views=(),
    shared: data_reports.Opens | None = None,
    pdf: Choice = AS_BEFORE,
    links: bool = False,
) -> list[tuple[str, str, bytes]]:
    """Build every file a bundle attaches. ``review_context`` is extra template context for the review PDF
    (the month-end commentary, recommendations and notes, see ``month_end.report_context``), and what the
    reviewer left out of this client's month is left out of every file. Saved views (``chosen_views``) come
    after the reports, with the columns ``shared`` allows (``shared_with``). ``pdf`` is how its PDFs are made, and
    ``links`` as ``_pdf`` has it."""
    files, built = [], {}
    brand = branding.load(conn)
    extra = review_context or {}
    me = extra.get("month_end") or {}

    def monthly():
        if "review" not in built:
            built["review"] = monthly_review.client_copy(review or monthly_review.build(conn, tenant, now), me)
        return built["review"]

    for key, filename in attachment_plan(tenant, keys, include_xlsx, conn):
        if key == "review":
            report = monthly()
            data = (
                _pdf(
                    app,
                    conn,
                    "reports/monthly_review.html",
                    pdf,
                    links,
                    no_sheet=not include_xlsx,
                    report=report,
                    **extra,
                )
                if filename.endswith(".pdf")
                else export.to_xlsx(report, brand=brand)
            )
        elif key == monthly_review.SUMMARY_KEY:
            brief = replace(pdf, style=pdf_choice.SUMMARY)
            data = _pdf(app, conn, "reports/monthly_review.html", brief, report=monthly(), **extra)
        elif key == "evidence":
            held_back = client_portal.checks_held_back(conn, tenant["id"])
            result = built.setdefault(key, schemes.assess(conn, tenant, "insurance", now, held_back=held_back))
            data = (
                _pdf(app, conn, "reports/scheme_pack.html", pdf, r=result, tenant=tenant, V=schemes)
                if filename.endswith(".pdf")
                else scheme_export.to_xlsx(result, brand=brand)
            )
        elif (design_id := designs.id_of(key)) is not None:
            row = designs.get(conn, design_id)
            data = _pdf(
                app,
                conn,
                "reports/design.html",
                pdf,
                **designs.context(
                    conn,
                    tenant,
                    row,
                    now,
                    brand=brand,
                    month_end=me,
                    approved=review if review is not None and kept_review.is_kept(review) else None,
                ),
            )
        else:
            # The team's default view for the report, when it has one (reports/defaults.py).
            report = data_reports.to_send(answers.build(conn, tenant, key[5:], now))
            report = views.apply(report, defaults.view(conn, key[5:]))
            data = data_reports.to_xlsx(report, brand=brand)
        files.append((filename, "application/pdf" if filename.endswith(".pdf") else XLSX, data))
    for v in chosen_views:
        report = view_report(conn, tenant, v, now, me.get("hidden") or (), shared)
        files += view_files(app, conn, report, v, view_stem(v, tenant["name"]), brand, pdf, links)
    return files


def _field(row, key: str, default=None):
    """A column that older rows (or a plain dict) may not have."""
    return row[key] if key in row.keys() else default


def fill_placeholders(template: str, client: str, month: str) -> str:
    """A report plan's subject or message with {client} and {month} filled in. Nothing else is expanded."""
    return template.replace("{client}", client).replace("{month}", month)


@dataclass
class Built:
    email: Email
    attachment_names: list[str]
    titles: list[str] = field(default_factory=list)  # what the attachments are, once each
    facts: dict = field(default_factory=dict)  # what the review in it says (``first_reports.facts``)
    graded: grades.Grade | None = None  # the client's grade in it


def _suggested(items: list[review_papers.Suggestion]) -> list[str]:
    lines = []
    for n, s in enumerate(items, 1):
        lines += [f"  {n}. {s.ask.title.rstrip('.')}.", *([f"     {s.ask.why}"] if s.ask.why else [])]
        lines += [f"     {name}: {words}" for name, words in s.terms]
    return lines


def _page_lines(page: review_papers.Page) -> list[str]:
    """What was done, what's suggested and what's needed from the client, in the plain text of the email: the same words
    as the review and its PDF."""
    # How much is open in all, so that the few things below don't read as all there is.
    lines = [*page.found, ""] if page.found else []
    asked = page.month.asked if page.month.on("next") else None
    if asked and (page.first or asked.intro):
        lines += [f"{page.paper.asking or asked.heading}:"] + ([asked.intro] if asked.intro else [])
        lines += _suggested(page.first)
        lines += [f"  {note}" for note in asked.notes] + [""]
    if page.then:  # the MSP's own in full, since they can be waiting on the client, and the rest by title
        titles = [f"  - {s.ask.title.rstrip('.')}." for s in page.then]
        lines += [f"{page.then_heading}:", *(_suggested(page.then) if page.month.apart else titles), ""]
    for part in (page.did, page.owed):
        if part:
            title, said, more = part
            lines += (
                [f"{title}:", *(f"  - {line}" for line in said)] + ([f"  {_in_review(more)}"] if more else []) + [""]
            )
    if changed := [*page.better, *page.month.es.verdict.said]:
        lines += [*changed, ""]
    return [numerals.text(line) for line in lines]


def _in_review(text: str) -> str:
    """``review_papers`` points at the detailed PDF, which an email may not carry."""
    return text.replace("in the detailed report", "in your review")


def _subject(schedule, tenant, label: str, page: review_papers.Page) -> str:
    """The subject the MSP wrote, or for one that never changed ours, the one thing the reader has to know."""
    from . import month_end  # imports this module

    written = (_field(schedule, "subject", "") or "").strip()
    if written and written != month_end.DEFAULT_SUBJECT:
        return fill_placeholders(written, tenant["name"], label).strip()
    n, verdict = page.month.deciding, page.month.es.verdict
    if summary.starts(page.month.report):
        what = "your security starting point"
    elif n:
        what = f"{plural(n, 'thing')} for you to decide"
    elif page.first:
        what = "what we suggest fixing first"
    elif verdict.tone == "ok" and not verdict.left_out:
        what = "nothing urgent this time"
    else:
        what = "your security review"
    return f"{tenant['name']}: {what} · {label}"


REVIEW_PARTS = ("review", monthly_review.SUMMARY_KEY)  # and every report design, which is drawn from the review


def holds_review(schedule, views=()) -> bool:
    """Whether a client's email has something of the monthly review in it: the review, its summary, a report design, or
    nothing attached at all, when what it says is the review's."""
    keys = json.loads(schedule["reports"] or "[]")
    return any(key in REVIEW_PARTS or designs.id_of(key) is not None for key in keys) or not (keys or views)


def _month_of(schedule, default_tz: str, now: datetime) -> str:
    """The month whose review a schedule's latest send time is about."""
    _, sent_on = email_period(schedule, default_tz, now)
    return f"{sent_on.year}-{sent_on.month:02d}"


def _for_client(contacts) -> bool:
    """Whether somebody at the client gets it, rather than only the team."""
    return not contacts or any(c["tenant_id"] is not None for c in contacts)


def review_waits(conn, schedule, tenant, default_tz: str, now: datetime) -> first_reports.Held | None:
    """Why a scheduled email can't go to the client yet: it has the monthly review in it, and this month's hasn't been
    approved. The plan's own email isn't one of these, since approving is what sends it."""
    from . import month_end  # imports this module

    if _field(schedule, "on_approval", 0) or not month_end.needs_approval(conn, tenant["id"]):
        return None
    if not holds_review(schedule, tenant_views(conn, schedule["id"], tenant)):
        return None
    month = _month_of(schedule, default_tz, now)
    if not _for_client(who_gets(conn, schedule)[0]):
        return None
    sees = month_end.client_sees(conn, tenant["id"], month)
    if sees.period == month and not (sees.kept and kept_review.load(conn, tenant) is None):
        return None
    return first_reports.Held(
        first_reports.APPROVAL,
        f"{summary.possessive(tenant['name'])} {period_label(month)} review is in this email and hasn't been approved.",
        month=month,
    )


def held(conn, schedule, tenant, default_tz: str, now: datetime | None = None) -> first_reports.Held | None:
    """Why a client's scheduled report can't go out yet (``first_reports.held``, ``review_waits``), or None."""
    now = now or datetime.now(UTC)
    return first_reports.held(conn, tenant) or review_waits(conn, schedule, tenant, default_tz, now)


def build_report_email(
    app,
    conn,
    schedule,
    tenant,
    contacts,
    *,
    now: datetime | None = None,
    attach: bool = True,
    period: str | None = None,
) -> Built:
    """``period`` names the month a month-end approval is for; otherwise it's the schedule's latest send time's."""
    now = now or datetime.now(UTC)
    keys = json.loads(schedule["reports"] or "[]")
    if period is None:
        period, sent_on = email_period(schedule, _cfg(app).timezone, now)
        month = f"{sent_on.year}-{sent_on.month:02d}"
    else:
        month = period
    label = period_label(period)
    from . import month_end  # imports this module

    # For a client whose reviews wait for approval, the one that was approved, with that month's commentary,
    # recommendations and notes. What the reviewer left out of this client's month is left out of the email as well as
    # the files either way.
    whole, context = month_end.review_sent(conn, tenant, month, period, now)
    review = monthly_review.client_copy(whole, context["month_end"])
    known = catalog_map(conn)
    plan = attachment_plan(tenant, keys, bool(schedule["include_xlsx"]), conn)
    chosen = tenant_views(conn, schedule["id"], tenant)
    files = [(known[k].title, name) for k, name in plan] + [
        (v.title, name) for v, name in view_attachments(tenant["name"], chosen)
    ]
    if _nothing_approved(conn, schedule, tenant, contacts, month, chosen):
        return _files_only(app, conn, schedule, tenant, contacts, keys, chosen, files, label, context, attach, now)
    stale = any(f.stale for f in review.freshness)
    look, inline = email_brand(conn)
    msp = look["msp_name"]
    me = context["month_end"]
    # The Summary PDF's own words, less the parts the reviewer left out.
    page = review_papers.page(review, me, msp, paper_names.of(conn, tenant)())
    verdict, asked = page.month.es.verdict, page.month.asked if page.month.on("next") else summary.Decisions("")
    improved = page.month.since_first
    if improved and "part:next" in me["hidden"]:
        improved.steps = []
    explained = summary.explained(verdict.headline, verdict.detail)
    subject = _subject(schedule, tenant, label, page)
    message = fill_placeholders(schedule["message"] or "", tenant["name"], label)
    links = reach.links_open(_cfg(app), contacts)
    html = render(
        app,
        "emails/report.html",
        subject=subject,
        tenant=tenant,
        review=review,
        page=page,
        explained=explained,
        in_review=_in_review,
        label=label,
        improved=improved,
        files=files,
        stale=stale,
        message=message,
        frequency=schedule["frequency"],
        **look,
        links=links,
    )

    lines = [f"{tenant['name']}: security review for {label}", ""]
    if message:
        lines += [message, ""]
    # The answer first, as the HTML has it.
    lettered = f"Grade {verdict.grade}. " if verdict.grade else ""
    lines += [f"{lettered}{verdict.label}: {numerals.text(verdict.headline)}"]
    lines += [numerals.text(t) for t in (verdict.detail, explained, verdict.left_out) if t] + [""]
    if improved:
        lines += [f"Since your starting point on {day(improved.since)}: {improved.headline}", *improved.lines]
        lines += [f"  - {s.title.rstrip('.')}. {s.state}." for s in improved.steps] + [""]
    if page.month.commentary:
        lines += [f"From {msp}:", *page.month.commentary, ""]
    if stale:
        lines += [
            "Some of your organisation's data is more than 36 hours old, so a few figures may be out of date.",
            "",
        ]
    lines += _page_lines(page)
    while lines and not lines[-1]:
        lines.pop()
    if files:
        lines += ["", "Attached:"] + [f"  {name} ({title})" for title, name in files]
    lines += ["", f"Sent by {msp} with Office Sentry." if msp != branding.DEFAULT_NAME else "Sent by Office Sentry."]

    to, bcc = split_recipients(contacts)
    attachments = []
    if attach:
        attachments = _attachments(
            app,
            conn,
            tenant,
            keys,
            bool(schedule["include_xlsx"]),
            now,
            whole,
            review_context=context,
            chosen_views=chosen,
            shared=shared_with(conn, tenant, contacts),
            pdf=pdf_choice.emailed(schedule),
            links=nobody_there(contacts),
        )
    return Built(
        Email(
            to=to, bcc=bcc, subject=subject, text="\n".join(lines), html=html, attachments=attachments, inline=inline
        ),
        [name for _, name in files],
        list(dict.fromkeys(title for title, _ in files)),
        first_reports.facts(review, asked),
        review.graded,
    )


def _nothing_approved(conn, schedule, tenant, contacts, month: str, views) -> bool:
    """Whether an email to a client whose review waits for approval is only of other reports: it goes, and says nothing
    of the review."""
    from . import month_end  # imports this module

    if holds_review(schedule, views) or not _for_client(contacts):
        return False
    sees = month_end.client_sees(conn, tenant["id"], month)
    return sees.waits and sees.period != month


def _files_only(app, conn, schedule, tenant, contacts, keys, views, files, label, context, attach, now) -> Built:
    """A client's email of detail reports, without a word of a review nobody has approved."""
    from . import month_end  # imports this module

    look, inline = email_brand(conn)
    written = (_field(schedule, "subject", "") or "").strip()
    if not written or written == month_end.DEFAULT_SUBJECT:
        written = "{client}: your reports · {month}"
    subject = fill_placeholders(written, tenant["name"], label).strip()
    message = fill_placeholders(schedule["message"] or "", tenant["name"], label)
    html = render(
        app,
        "emails/report_files.html",
        subject=subject,
        tenant=tenant,
        label=label,
        files=files,
        message=message,
        frequency=schedule["frequency"],
        **look,
    )
    lines = [f"{tenant['name']}: reports for {label}", ""] + ([message, ""] if message else [])
    lines += ["Attached:"] + [f"  {name} ({title})" for title, name in files]
    lines += ["", f"Sent by {look['msp_name']}."]
    to, bcc = split_recipients(contacts)
    made = (
        _attachments(
            app,
            conn,
            tenant,
            keys,
            bool(schedule["include_xlsx"]),
            now,
            review_context=context,
            chosen_views=views,
            shared=shared_with(conn, tenant, contacts),
            pdf=pdf_choice.emailed(schedule),
            links=nobody_there(contacts),
        )
        if attach
        else []
    )
    email = Email(to=to, bcc=bcc, subject=subject, text="\n".join(lines), html=html, attachments=made, inline=inline)
    return Built(email, [name for _, name in files], list(dict.fromkeys(title for title, _ in files)))


DIGEST_FINDINGS = 10  # new findings the digest names before "and N more"
DIGEST_CLIENTS = 20  # clients whose changes it says before the same


@dataclass(frozen=True)
class FirstRead:
    """A client added since the last digest, and what its first read found."""

    client: str
    tenant_id: int
    began: str  # ISO, UTC
    found: str  # "2 critical and 7 high findings"

    @property
    def text(self) -> str:
        return f"First read on {day(self.began)}, {self.found}"


# A finding that isn't an accepted risk now: never accepted, or accepted until a date that has passed (``:now``).
NOT_ACCEPTED = "(accepted_at IS NULL OR (accepted_until IS NOT NULL AND accepted_until <= :now))"


def digest_data(conn, frequency: str, now: datetime, group_id: int | None = None) -> dict:
    """Cross-tenant summary for the MSP digest: the worst tenants first, and what's new.

    ``group_id`` (the schedule's) keeps it to one tenant group; None is every tenant. What a client's first read found
    isn't new: a client whose first read was since then is in ``first_reads`` instead."""
    since = (now - DIGEST_LOOKBACK[frequency]).strftime(ISO)
    group = tenant_groups.get(conn, group_id)
    rows, new_findings, first_reads = [], [], []
    # Paused and archived tenants aren't being collected, so they stay out of the digest.
    clients = covered(conn, group_id)
    ended = first_read.ends(conn, [t["id"] for t in clients])
    for t in clients:
        row = monthly_review.rollup_row(conn, t, now)
        counts = conn.execute(
            f"SELECT SUM(resolved_at >= :since AND {IS_FIXED}) AS fixed FROM findings WHERE tenant_id = :tid",
            {"since": since, "tid": t["id"]},
        ).fetchone()
        opened = conn.execute(
            "SELECT * FROM findings WHERE tenant_id = :tid AND resolved_at IS NULL AND severity IN ('critical', 'high')"
            f" AND (first_seen >= :since OR IFNULL(reopened_at, '') >= :since) AND {IS_NEWS} AND {NOT_ACCEPTED}",
            {"since": since, "tid": t["id"], "now": now.strftime(ISO)},
        ).fetchall()
        first = [f for f in opened if first_read.found_then(f, ended.get(t["id"]), since)]
        if first:
            began = min(f["first_seen"] for f in first)
            first_reads.append(FirstRead(t["name"], t["id"], began, first_read.counted(first)))
        new = [f for f in opened if not first_read.found_then(f, ended.get(t["id"]), since)]
        new_findings += [{**dict(f), "tenant_name": t["name"]} for f in new]
        row["open"] = monthly_review.open_counts(row) or {}  # a severity with no figure isn't known to be 0
        row["new_severe"] = len(new)
        row["first_read"] = day(began) if first else ""
        row["fixed"] = counts["fixed"] or 0
        row["said"] = _digest_changes(conn, t["id"], since)
        row["unread"] = _last_reading_failed(conn, t["id"])
        rows.append(row)
    rows.sort(
        key=lambda r: (-r["counts"]["critical"], -r["counts"]["high"], -r["new_severe"], r["tenant"]["name"].lower())
    )
    scores = [r["kpis"]["secure_score.pct"].value for r in rows if r["kpis"]["secure_score.pct"].value is not None]
    new_findings.sort(
        key=lambda f: (f["severity"] != "critical", f["tenant_name"].lower(), f["rule_key"], str(f["subject"]).lower())
    )
    return {
        "rows": rows,
        "group": group["name"] if group else None,
        "since": since,
        "tenants": len(rows),
        "urgent": sum(bool(r["counts"]["critical"] or r["counts"]["high"]) for r in rows),
        "new_severe": sum(r["new_severe"] for r in rows),
        "fixed": sum(r["fixed"] for r in rows),
        "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
        "stale": sum(r["stale_data"] for r in rows),
        "unread": sum(r["unread"] and not r["stale_data"] for r in rows),
        "new_findings": new_findings[:DIGEST_FINDINGS],
        "first_reads": first_reads,
        **_digest_first(conn, rows, new_findings[:DIGEST_FINDINGS], since),
        "currency": monthly_review.setting(conn, "currency", "GBP"),
    }


def _last_reading_failed(conn, tenant_id: int) -> bool:
    """Whether anything couldn't be read the last time it was tried. After one bad night the data isn't old enough to
    be out of date yet, but nobody can say that nothing changed."""
    rows = conn.execute(store.latest_runs_sql("finished_at IS NOT NULL"), {"tenant": tenant_id})
    return any(r["status"] == "failed" and r["collector"] in core() for r in rows)


def _digest_changes(conn, tenant_id: int, since: str) -> list:
    """What changed at one client since the last digest, in words (``said_once``)."""
    try:
        return said_once.sentences(changes.all_changes(conn, tenant_id, since))
    except Exception:  # odd data in one client's changes mustn't stop everyone's email
        log.exception("Change feeds failed for tenant %s", tenant_id)
        return []


def _digest_first(conn, rows: list[dict], findings: list[dict], since: str) -> dict:
    """The digest's first part: each client with something new, its findings and what changed there together, the most
    pressing first, and the names of those with neither. A client whose data is old, or that has none from before the
    period, is in neither: nobody knows that nothing changed there."""
    mine: dict[int, list] = {}
    for f in findings:
        mine.setdefault(f["tenant_id"], []).append(f)
    first, small, quiet = [], [], []
    for row in rows:
        tenant_id = row["tenant"]["id"]
        if not row["new_severe"] and said_once.only_rest(row["said"]):
            small.append(row["tenant"]["name"])
        elif row["new_severe"] or row["said"]:
            first.append({"row": row, "findings": mine.get(tenant_id, []), "said": said_once.text(row["said"])})
        elif (
            not row["stale_data"]
            and not row["unread"]
            and not row["first_read"]
            and _read_before(conn, tenant_id, since)
        ):
            quiet.append(row["tenant"]["name"])

    def pressing(entry: dict) -> tuple:
        urgent = any(clause.urgent for sentence in entry["row"]["said"] for clause in sentence)
        return (
            not any(f["severity"] == "critical" for f in entry["findings"]),
            not entry["row"]["new_severe"],
            not urgent,
        )

    first.sort(key=pressing)  # else as the table has them
    shown = [e for i, e in enumerate(first) if i < DIGEST_CLIENTS or e["findings"]]
    return {"first": shown, "more_changed": len(first) - len(shown), "small": small, "quiet": quiet}


def _read_before(conn, tenant_id: int, since: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM runs WHERE tenant_id = ? AND status = 'succeeded' AND finished_at <= ? LIMIT 1",
            (tenant_id, since),
        ).fetchone()
        is not None
    )


def digest_xlsx(data: dict, brand=None, now: datetime | None = None) -> bytes:
    book = workbook.Book(brand.accent if brand else "")
    ours = display().company
    header = [
        "Client",
        "Critical",
        "High",
        "Medium",
        "Low",
        "New critical/high",
        "Fixed",
        *(["First read"] if data["first_reads"] else []),
        "Secure Score",
        "Secure Score change",
        "Users with MFA",
        f"Licence waste / month ({data['currency']})",
        "Data up to date",
        "What changed",
    ]
    rows = []
    for r in data["rows"]:
        score, mfa, waste = (r["kpis"][k] for k in ("secure_score.pct", "mfa.registered_pct", "waste"))
        rows.append(
            [
                r["tenant"]["name"],
                r["open"].get("critical"),
                r["open"].get("high"),
                r["open"].get("medium"),
                r["open"].get("low"),
                r["new_severe"],
                r["fixed"],
                *([r["first_read"] or None] if data["first_reads"] else []),
                None if score.value is None else f"{score.value:g}%",
                score.delta,
                None if mfa.value is None else f"{mfa.value:g}%",
                waste.value,
                "No" if r["stale_data"] or r["unread"] else "Yes",
                said_once.text(r["said"]),
            ]
        )
    if ours:
        header[0] = "Company"
        book.table("Your company", header, rows)
    else:
        book.table("Clients", header, rows, description="Every client, worst first")
    cover = workbook.Cover(
        "Digest" if ours else "Client digest",
        data.get("group") or ("Your company" if ours else "All clients"),
        now or datetime.now(UTC),
        brand.display_name if brand else "",
        accent=brand.accent if brand else "",
        intro=f"Since {day(data['since'])}.",
        facts=[
            *([] if ours else [("Clients", data["tenants"], "")]),
            ("Need urgent attention", data["urgent"], "critical or high findings"),
            ("New critical or high findings", data["new_severe"], ""),
            ("Fixed", data["fixed"], ""),
            ("Average Secure Score", None if data["avg_score"] is None else f"{data['avg_score']:g}%", ""),
        ],
    )
    return book.save(cover)


def build_digest_email(app, conn, schedule, contacts, *, now: datetime | None = None, attach: bool = True) -> Built:
    now = now or datetime.now(UTC)
    local = now.astimezone(ZoneInfo(schedule_tz(schedule, _cfg(app).timezone)))
    label = period_label(email_period(schedule, _cfg(app).timezone, now)[0])
    data = digest_data(conn, schedule["frequency"], now, schedule["group_id"])
    look, inline = email_brand(conn)
    name = "Digest" if look["ours"] else "Client digest"
    subject = f"{name} · {data['group']} · {label}" if data["group"] else f"{name} · {label}"
    file = "digest-" if look["ours"] else "client-digest-"
    filename = (
        f"{file}{tables.slug(data['group'])}-" if data["group"] else file
    ) + f"{local.strftime('%Y-%m-%d')}.xlsx"
    html = render(
        app,
        "emails/digest.html",
        subject=subject,
        d=data,
        label=label,
        **look,
        message=schedule["message"],
        titles=PROBLEM_NAMES,
        frequency=schedule["frequency"],
        days=min(DIGEST_LOOKBACK[schedule["frequency"]].days, 90),  # the longest What changed looks back
        files=[("Every client's numbers", filename)] if schedule["include_xlsx"] else [],
    )
    lines = [
        f"{name} for {label}" + (f": {data['group']}" if data["group"] else ""),
        "",
        *([] if look["ours"] else [f"Clients: {data['tenants']}"]),
        f"Needing attention (critical or high): {data['urgent']}",
        f"New critical or high findings: {data['new_severe']}",
        f"Fixed: {data['fixed']}",
    ]
    if data["avg_score"] is not None:
        lines.append(f"Average Secure Score: {data['avg_score']:g}%")
    if data["first"]:
        lines += ["", "Look at these first:"]
        for entry in data["first"]:
            lines.append(f"  {entry['row']['tenant']['name']}")
            for f in entry["findings"]:
                what, detail = mail_name(subject_label(f["subject"])), mail_detail(f["detail"])
                check = PROBLEM_NAMES.get(f["rule_key"], f["rule_key"])
                said = what + (f". {detail.rstrip('.')}" if detail else "")
                lines.append(f"    New, {f['severity']}: {said}. Check: {check}")
            if entry["said"]:
                lines.append(f"    Changed: {mail_detail(entry['said'])}")
        if data["new_severe"] > len(data["new_findings"]):
            lines.append(f"  And {data['new_severe'] - len(data['new_findings'])} more new findings.")
        if data["more_changed"]:
            lines.append(f"  And changes at {plural(data['more_changed'], 'more client', 'more clients')}.")
    lines += [""] if data["small"] or data["quiet"] else []
    if data["small"]:
        lines.append(f"Other changes at {listed(data['small'])}.")
    if data["quiet"]:
        lines.append(f"Nothing new at {listed(data['quiet'])}.")
    if data["first_reads"]:
        lines += ["", f"{'First read' if look['ours'] else 'New clients'}, not counted as new findings:"]
        lines += [f"  {r.client}: {r.text}" for r in data["first_reads"]]
    lines += ["", "Open now:" if look["ours"] else "Clients needing attention:"]
    for r in data["rows"]:
        if r["counts"]["critical"] or r["counts"]["high"]:
            found = [f"{r['open'][s]} {s}" for s in ("critical", "high") if s in r["open"]]
            lines.append(f"  {r['tenant']['name']}: {', '.join(found)}")
    to, bcc = split_recipients(contacts)
    attachments = (
        [(filename, XLSX, digest_xlsx(data, branding.load(conn), now))] if attach and schedule["include_xlsx"] else []
    )
    names = [filename] if schedule["include_xlsx"] else []
    return Built(
        Email(
            to=to, bcc=bcc, subject=subject, text="\n".join(lines), html=html, attachments=attachments, inline=inline
        ),
        names,
    )


def is_upcoming(schedule) -> bool:
    """A digest schedule that sends the Coming up email rather than the tenant digest."""
    return schedule["kind"] == "digest" and upcoming.KEY in json.loads(schedule["reports"] or "[]")


def is_views(schedule) -> bool:
    """A digest schedule that sends saved views across every tenant (or one group) to the team."""
    return schedule["kind"] == "digest" and VIEWS_KEY in json.loads(schedule["reports"] or "[]")


def is_ledger(schedule) -> bool:
    """A digest schedule that sends Today's ledger to the team every weekday morning."""
    return schedule["kind"] == "digest" and LEDGER_KEY in json.loads(schedule["reports"] or "[]")


def digest_builder(schedule):
    """What builds a digest schedule's email: the tenant digest, Coming up, saved views or Today's ledger."""
    if is_ledger(schedule):
        return build_ledger_email
    if is_views(schedule):
        return build_views_email
    return build_upcoming_email if is_upcoming(schedule) else build_digest_email


def schedule_titles(schedule, conn=None) -> list[str]:
    """What the schedule sends, for lists. With ``conn`` its saved views are named too."""
    chosen = [v.title for v in schedule_views(conn, schedule["id"])] if conn is not None else []
    if schedule["kind"] == "report":
        return report_titles(schedule["reports"], conn) + chosen
    if is_views(schedule):
        return chosen or ["Saved views"]
    if is_ledger(schedule):
        return [LEDGER_TITLE]
    return [upcoming.TITLE] if is_upcoming(schedule) else ["Client digest"]


EMAIL_ROWS = 5  # items listed per window in the Coming up email; the page has the rest


def upcoming_subject(counts: dict[str, int]) -> str:
    """The answer first: what's to act on now, this week and this month."""
    if not (counts[upcoming.NOW] or counts[upcoming.DAYS_7] or counts[upcoming.DAYS_30]):
        later = counts[upcoming.LATER]
        return (
            f"Coming up: {plural(later, 'item')} in the next 90 days"
            if later
            else "Coming up: nothing due in the next 90 days"
        )
    parts = [
        (counts[upcoming.NOW], "to act on now"),
        (counts[upcoming.DAYS_7], "this week"),
        (counts[upcoming.DAYS_30], "this month"),
    ]
    return "Coming up: " + ", ".join(f"{n} {words}" for n, words in parts if n)


def build_upcoming_email(app, conn, schedule, contacts, *, now: datetime | None = None, attach: bool = True) -> Built:
    """The Coming up email: everything due in the next 90 days across every active tenant, soonest first.

    It goes to the MSP's team only (like the tenant digest), so it covers every tenant and Office Sentry's own
    certificates."""
    now = now or datetime.now(UTC)
    local = now.astimezone(ZoneInfo(schedule_tz(schedule, _cfg(app).timezone)))
    label = period_label(email_period(schedule, _cfg(app).timezone, now)[0])
    up = upcoming.collect(
        conn,
        covered(conn, None),
        now,
        ours=True,
    )
    counts = up.counts()
    look, inline = email_brand(conn)
    subject = upcoming_subject(counts)
    filename = f"coming-up-{local.strftime('%Y-%m-%d')}.xlsx"
    windows = [(w, upcoming.fold(up.in_window(w))) for w in upcoming.WINDOWS if counts[w]]
    html = render(
        app,
        "emails/upcoming.html",
        subject=subject,
        up=up,
        counts=counts,
        windows=windows,
        label=label,
        frequency=schedule["frequency"],
        message=schedule["message"],
        shown=EMAIL_ROWS,
        w=upcoming,
        base_url=_cfg(app).base_url.rstrip("/"),
        **look,
        files=[("Everything coming up", filename)] if schedule["include_xlsx"] else [],
    )
    lines = [f"Coming up, {label}", ""]
    if schedule["message"]:
        lines += [schedule["message"], ""]
    lines += [f"{w}: {counts[w]}" for w in upcoming.WINDOWS if w != upcoming.NO_DATE or counts[w]]
    for w, items in windows:
        lines += ["", f"{w}:"]
        for i in items[:EMAIL_ROWS]:
            when = f"{day(i.due.isoformat())} ({i.when})" if i.due else ""
            whose = "Several clients" if i.type == upcoming.QUOTA and i.tenant is None else i.tenant_name
            lines.append(f"  {when + ' ' if when else ''}{whose}: {mail_detail(i.title)}. {mail_detail(i.detail)}")
        if len(items) > EMAIL_ROWS:
            lines.append(f"  And {len(items) - EMAIL_ROWS} more in Office Sentry.")
    to, bcc = split_recipients(contacts)
    attachments = (
        [(filename, XLSX, data_reports.to_xlsx(upcoming.report(up), brand=branding.load(conn)))]
        if attach and schedule["include_xlsx"]
        else []
    )
    return Built(
        Email(
            to=to, bcc=bcc, subject=subject, text="\n".join(lines), html=html, attachments=attachments, inline=inline
        ),
        [filename] if schedule["include_xlsx"] else [],
    )


LEDGER_TITLE = "Today's ledger"
LEDGER_ROWS = 25  # new lines listed in the email; Today has the rest
LEDGER_SEEN = 5  # lines seen before and still open, listed under the new ones


def ledger_since(s, default_tz: str, due: datetime) -> datetime:
    """Where the emailed ledger's line falls: the send before this one (Friday's, for Monday's), never further back
    than Today looks (``home.LOOKBACK``)."""
    cron = schedule_cron(WEEKDAYS, 0, 1, s["hour"])
    before = schedule.previous_fire(cron, schedule_tz(s, default_tz), due - timedelta(minutes=1))
    return max(before, due - home.LOOKBACK)


def ledger_data(conn, schedule, default_tz: str, now: datetime) -> tuple[home.Today, dict | None]:
    """Today's ledger as the team's email shows it: every active tenant (or the schedule's group), every kind of
    line, new since the last send. Returns the ledger and the group."""
    _, due = schedule_slot(schedule, default_tz, now)
    zone = ZoneInfo(schedule_tz(schedule, default_tz))
    since = ledger_since(schedule, default_tz, due)
    days = (now.astimezone(zone).date() - since.astimezone(zone).date()).days  # Send now on a Saturday: "Thursday"
    local = since.astimezone(zone)
    label = "yesterday" if days <= 1 else local.strftime("%A") if days < 7 else f"{local.day} {local.strftime('%b')}"
    group = tenant_groups.get(conn, schedule["group_id"])
    data = home.today(conn, covered(conn, schedule["group_id"]), now, since=since, since_label=label)
    data.one_company = setup_guide.one_company(conn)
    return data, group


def ledger_subject(data: home.Today, when: date, group: str | None = None) -> str:
    """The answer first: "Today's ledger · Mon 26 Oct: 3 things need attention"."""
    lead = re.split(r"[:.]", data.sentence(), maxsplit=1)[0]
    lead = lead if lead[:1].isdigit() else lead[:1].lower() + lead[1:]
    stamp = f"{when.strftime('%a')} {when.day} {when.strftime('%b')}"
    return " · ".join([LEDGER_TITLE, *([group] if group else []), stamp]) + f": {lead}"


def build_ledger_email(app, conn, schedule, contacts, *, now: datetime | None = None, attach: bool = True) -> Built:
    """Today's ledger for the team, every weekday morning: what happened across the clients since the last
    email, worst first, then what was seen before and is still open. Like the tenant digest it goes to the MSP's
    team only, so it lists every kind of line on every client (or the schedule's group)."""
    from flask import has_request_context, url_for

    from .web.home import line_href, stamp  # the page's own links and times

    now = now or datetime.now(UTC)
    default_tz = _cfg(app).timezone
    data, group = ledger_data(conn, schedule, default_tz, now)
    zone = ZoneInfo(schedule_tz(schedule, default_tz))
    when = now.astimezone(zone).date()  # the day it's read, though Send now at the weekend records Friday's period
    label = period_label(period_key(WEEKDAYS, when))
    subject = ledger_subject(data, when, group["name"] if group else None)
    look, inline = email_brand(conn)
    base = _cfg(app).base_url.rstrip("/")
    # The lines' links, outside a request too; inside one (Send now, Preview) a nested request context would close
    # the request's database connection (``render``).
    with nullcontext() if has_request_context() else app.test_request_context(base_url=base):
        new, seen = home.folded(data.new), home.folded(data.seen)
        for e in new + seen:
            e.href = base + line_href(e)
            e.stamp, e.stamp_full = stamp(e.when, now, zone)
            home.lead_with_what_was_found(e)
        today_url = base + url_for("home.today")
    since = stamp(data.since, now, zone)[1]
    html = render(
        app,
        "emails/ledger.html",
        subject=subject,
        data=data,
        new=new,
        seen=seen,
        label=label,
        since=since,
        group=group["name"] if group else None,
        message=schedule["message"],
        shown=LEDGER_ROWS,
        shown_seen=LEDGER_SEEN,
        today_url=today_url,
        **look,
    )
    lines = [f"{LEDGER_TITLE}, {label}" + (f": {group['name']}" if group else ""), ""]
    if schedule["message"]:
        lines += [schedule["message"], ""]
    lines.append(data.sentence())
    for title, items, limit in (
        (f"Since {data.since_label}", new, LEDGER_ROWS),
        ("Seen before, still open", seen, LEDGER_SEEN),
    ):
        if not items:
            continue
        lines += ["", f"{title}:"]
        for e in items[:limit]:
            held = f" Handed to {e.holder}{', in hand' if e.in_hand else ''}." if e.holder else ""
            lines.append(
                f"  {e.stamp} {e.word} · {e.tenant['name']}: {mail_detail(e.text)}."
                f"{' ' + mail_detail(e.detail) if e.detail else ''}{held}"
            )
        if len(items) > limit:
            lines.append(f"  And {len(items) - limit} more on Today.")
    lines += ["", f"Open Today: {today_url}"]
    to, bcc = split_recipients(contacts)
    return Built(Email(to=to, bcc=bcc, subject=subject, text="\n".join(lines), html=html, inline=inline), [])


@dataclass
class ViewResult:
    """One saved view across tenants, for the views email: its report narrowed to the tables the view shapes."""

    view: ScheduledView
    report: data_reports.DataReport
    counts: list[tuple[str, int]]  # (table title, rows after the filters)
    lines: list[str]  # each table in words: its filters and rows ("Forwarding: 7 of 9 rows, ...")
    table: str  # the first table's slug, for the link to its "every row" page
    without: int  # tenants with no data for the report


def everybody(conn) -> str:
    """What an email or file across every client covers, in words."""
    return "Your company" if setup_guide.one_company(conn) else "All clients"


def views_data(conn, chosen: list[ScheduledView], group_id: int | None, now: datetime) -> dict:
    """Each view over every active tenant, or one group's, stacked like the All tenants "every row" page."""
    group = tenant_groups.get(conn, group_id)
    tenants = covered(conn, group_id)
    label = group["name"] if group else everybody(conn)
    results = []
    for v in chosen:
        if not can_schedule_view(v.report_key, across=True):
            continue
        shown = [t for t in tenants if v.report_key not in data_reports.hidden(conn, t)]  # as the page has them
        if not shown:
            continue  # an add-on's report while the add-on is off
        rows = rollups.all_rows(
            conn,
            shown,
            v.report_key,
            now,
            label=label,
            opens=lambda _tenant_id: data_reports.emailed,
            view=v.view(),
            lends=lambda t, snap: borrowed.for_email(conn, t, now, snap=snap),
        )
        report = views.apply(data_reports.to_send(rows.report), v.view())
        touched = set(view_tables(v))
        slugs = views.table_slugs(report)
        keep = [i for i, slug in enumerate(slugs) if slug in touched] or list(range(len(slugs)))
        out = copy.copy(report)
        out.sections = [report.sections[i] for i in keep]
        out.filtered = [line for line in report.filtered if any(line.startswith(f"{s.title}:") for s in out.sections)]
        cut = False
        for section in out.sections:
            if rollups.cap_section(section) > rollups.MAX_ROWS:
                cut = True
        if cut:
            out.notice = (
                f"Tables keep the first {rollups.MAX_ROWS:,} matching rows across clients. "
                "Open each client's own report for the rest."
            )
        counts = [(s.title, len(s.rows)) for s in out.sections]
        lines = [
            next((line for line in out.filtered if line.startswith(f"{title}:")), f"{title}: {plural(n, 'row')}.")
            for title, n in counts
        ]
        results.append(ViewResult(v, out, counts, lines, slugs[keep[0]] if keep else "", len(rows.without)))
    return {"group": group["name"] if group else None, "label": label, "tenants": len(tenants), "views": results}


def build_views_email(app, conn, schedule, contacts, *, now: datetime | None = None, attach: bool = True) -> Built:
    """Saved views across every active tenant, or one group's, for the MSP's team. A CSV view sends one
    file per table it shapes; a PDF or XLSX has those tables."""
    now = now or datetime.now(UTC)
    label = period_label(email_period(schedule, _cfg(app).timezone, now)[0])
    data = views_data(conn, schedule_views(conn, schedule["id"]), schedule["group_id"], now)
    names = [r.view.name for r in data["views"]]
    lead = (
        names[0]
        if len(names) == 1
        else f"{names[0]} and {plural(len(names) - 1, 'more view')}"
        if names
        else "Saved views"
    )
    look, inline = email_brand(conn)
    subject = f"{lead} · {data['label']} · {label}"
    brand = branding.load(conn)
    files, attachments = [], []
    for r in data["views"]:
        stem = view_stem(r.view, data["label"])
        files += [(r.view.title, name) for _, name in view_plan(r.view, stem)]
        if attach:
            attachments += view_files(app, conn, r.report, r.view, stem, brand)
    html = render(
        app,
        "emails/views.html",
        subject=subject,
        d=data,
        label=label,
        frequency=schedule["frequency"],
        message=schedule["message"],
        files=files,
        **look,
    )
    lines = [f"Saved views for {label}: {data['label']}", ""]
    if schedule["message"]:
        lines += [schedule["message"], ""]
    for r in data["views"]:
        lines.append(r.view.title)
        lines += [f"  {line}" for line in r.lines]
    if files:
        lines += ["", "Attached:"] + [f"  {name} ({title})" for title, name in files]
    to, bcc = split_recipients(contacts)
    return Built(
        Email(
            to=to, bcc=bcc, subject=subject, text="\n".join(lines), html=html, attachments=attachments, inline=inline
        ),
        [name for _, name in files],
    )


def alert_items(conn, tenant_id: int, finding_ids, min_severity: str) -> list[alerts.Item]:
    """The findings an alert email covers: what ``alerts.opened_items`` would post to Teams or Slack,
    less anything from the tenant's very first scan, so onboarding a tenant doesn't email everything it
    already had. Reopened findings always count."""
    items = alerts.opened_items(conn, tenant_id, finding_ids, min_severity)
    first = conn.execute("SELECT MIN(first_seen) FROM findings WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]
    return [i for i in items if i.data["reopened"] or i.data["first_seen"] != first]


CLIENT_COPY, TEAM_COPY = "client", "team"
OWN = "own:"  # what ``AlertCopy.to`` starts with for our own checks' findings, which are numbered apart


@dataclass(frozen=True)
class AlertCopy:
    """One email of an alert: who gets it and what it lists."""

    contacts: list
    items: list[alerts.Item]
    to: str = ""  # CLIENT_COPY or TEAM_COPY when they get an email each, "" when everyone gets the same one, or OWN…
    held_back: tuple[str, ...] = ()  # the checks here that the client's own contacts aren't told about, by title
    left: tuple[LeftOut, ...] = ()  # who isn't sent this one, where that's worked out for each email (``own_copies``)


def alert_sides(contacts) -> tuple[list, list]:
    """An alert's contacts as (the client's own people, the team). Somebody who's on it as both counts as the
    client's: it's the same mailbox."""
    theirs = [c for c in contacts if c["tenant_id"] is not None]
    named = {c["email"].casefold() for c in theirs}
    return theirs, [c for c in contacts if c["tenant_id"] is None and c["email"].casefold() not in named]


def alert_copies(conn, tenant, contacts, items: list[alerts.Item], only: str = "") -> list[AlertCopy]:
    """The emails an alert goes out as. The client's own contacts aren't told about the checks they don't see in the
    portal (``client_portal.checks_held_back``): when there are any here, they get an email without them and the
    team gets its own with everything. ``only`` is the one to send again (``AlertCopy.to``)."""
    theirs, team = alert_sides(contacts)
    held_back = client_portal.checks_held_back(conn, tenant["id"]) if theirs else ()
    left_out = {i.data["check"]: i.title for i in items if i.data["check"] in held_back}
    if not left_out and not only:
        return [AlertCopy(contacts, items)] if items and contacts else []
    told = [i for i in items if i.data["check"] not in left_out]
    copies = (
        AlertCopy(theirs, told, CLIENT_COPY),
        AlertCopy(team, items, TEAM_COPY, tuple(sorted(left_out.values()))),
    )
    return [c for c in copies if c.contacts and c.items and only in ("", c.to)]


def own_copies(conn, alert, tenant, finding_ids, only: str = "") -> list[AlertCopy]:
    """The emails an alert goes out as for what our own checks found: one for each report they're made from, since not
    everybody on it opens every report. The client's own people get one of checks shared with them, and only where
    their portal shows them; the checks that aren't go to the team in another."""
    items = own_check_alerts.items(conn, tenant["id"], finding_ids, alert["min_severity"])
    checks = {c.key: c for c in own_checks.for_clients(conn, [tenant["id"]]).get(tenant["id"], [])}
    portal = client_portal.for_tenant(conn, tenant["id"])
    parts: dict[tuple[str, bool], list[alerts.Item]] = {}
    for i in items:
        check = checks[i.data["check"]]
        parts.setdefault((check.report, own_check_alerts.client_reads(check, portal)), []).append(i)
    everybody, about, accounts = recipients(conn, "alert", alert["id"]), About(alert_id=alert["id"]), None
    out = []
    for (report, theirs), found in parts.items():
        asked = everybody if theirs else alert_sides(everybody)[1]
        accounts = accounts or mail_access.Accounts(conn)
        gets, left = mail_access.sort_out(conn, asked, own_check_alerts.needs(tenant, report), about, accounts, False)
        out.append(AlertCopy(gets, found, f"{OWN}{report}:{'all' if theirs else TEAM_COPY}", left=tuple(left)))
    return [c for c in out if c.contacts and only in ("", c.to)]


def after_own_checks(app, conn, vault, tenant, finding_ids, once_key: str, run_id: int | None = None) -> int:
    """Email whoever's alert covers this client, and who may read them, about what our own checks found. Returns how
    many emails were attempted."""
    tenant = alerts.alerted_tenant(conn, tenant["id"]) if finding_ids else None
    if tenant is None:
        return 0
    attempted = 0
    for a in _alerts_for(conn, tenant):
        try:
            copies = own_copies(conn, a, tenant, finding_ids)
            for error in _send_copies(app, conn, vault, a, tenant, copies, f"{once_key}:alert:{a['id']}"):
                attempted += 1
                _say_alert(conn, run_id, error)
        except Exception:
            log.exception("Alert email %s about our own checks failed", a["id"])
    return attempted


def build_alert_email(app, conn, alert, tenant, part: AlertCopy, *, preview: bool = False) -> Built:
    items = part.items
    n = len(items)
    level = "critical" if alert["min_severity"] == "critical" else "critical or high"
    subject = f"{n} new {level} finding{'s' if n != 1 else ''} in {tenant['name']}"
    look, inline = email_brand(conn)
    note = ""
    if part.held_back:
        note = f"Not sent to {tenant['name']}'s own contacts: {'; '.join(part.held_back)}. Nobody has chosen the "
        note += f"{'report behind it' if len(part.held_back) == 1 else 'reports behind them'} for them."
    html = render(
        app,
        "emails/alert.html",
        subject=subject,
        tenant=tenant,
        items=items,
        level=level,
        preview=preview,
        note=note,
        **look,
    )
    lines = [subject, ""]
    for i in items:
        lines.append(
            f"[{i.severity.upper()}] {i.title}: {mail_name(i.subject)}"
            + (f" ({mail_detail(i.detail)})" if i.detail else "")
        )
    lines += ["", note] if note else []
    to, bcc = split_recipients(part.contacts)
    return Built(Email(to=to, bcc=bcc, subject=subject, text="\n".join(lines), html=html, inline=inline), [])


# -- Sending and history ------------------------------------------------------------------


def record(
    conn,
    *,
    kind: str,
    email: Email | None,
    subject: str,
    error: str | None,
    transport: str | None,
    trigger: str,
    user: str | None,
    schedule_id=None,
    alert_id=None,
    tenant_id=None,
    period=None,
    payload=None,
    attempt: int = 1,
    retry_at: str | None = None,
    to=(),
    bcc=(),
    left: list[LeftOut] | tuple = (),
) -> int:
    if email is not None:
        to, bcc = email.to, email.bcc
    return conn.execute(
        "INSERT INTO email_deliveries (kind, schedule_id, alert_id, tenant_id, period, subject, recipients, bcc,"
        " attachments, payload, attempt, retry_at, transport, trigger, status, error, sent_by, created_at, left_out)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            kind,
            schedule_id,
            alert_id,
            tenant_id,
            period,
            subject,
            ", ".join(to),
            ", ".join(bcc),
            json.dumps([a[0] for a in email.attachments] if email else []),
            payload,
            attempt,
            retry_at if error else None,
            transport,
            trigger,
            "failed" if error else "sent",
            error[:1000] if error else None,
            user,
            utcnow(),
            mail_access.words(left),
        ),
    ).lastrowid


@dataclass
class Outcome:
    """How one email went: what was built, how it was sent, and the error shown to people when it wasn't."""

    email: Email | None = None
    transport: str | None = None
    error: str | None = None
    # It may have arrived all the same (``mailer.Unconfirmed``), so it's never tried again by itself.
    unconfirmed: bool = False


def _attempt(conn, vault, build, kind: str, once_key: str | None = None, tenant_id: int | None = None) -> Outcome:
    """Build and send one email. Records nothing but that it was handed over, under ``once_key``: the caller
    settles that in the transaction that records the outcome (``_recorded``)."""
    out = Outcome()
    if once.state(conn, once_key) == once.STARTED:  # by a worker that stopped before it could say how it went
        return Outcome(error=mailer.STOPPED, unconfirmed=True)
    try:
        out.email = build().email
        out.transport = mailer.send(conn, vault, out.email, once_key=once_key, tenant_id=tenant_id)
    except MailError as exc:
        out.error, out.unconfirmed = str(exc), isinstance(exc, mailer.Unconfirmed)
    except Exception as exc:  # a report bug must not stop other emails
        log.exception("Building %s email failed", kind)
        out.error = f"Couldn't build the email: {type(exc).__name__}: {exc}"
    return out


def _recorded(conn, step) -> None:
    """Write down how an email went, in one transaction. In the background it waits for a busy database for as long
    as it takes to get through: an email that went and isn't recorded can't be taken back."""

    def write() -> None:
        with store.atomic(conn):
            step()

    while_locked(conn, write, **({"tries": 1} if has_request_context() else {}))


def send_team(
    conn,
    vault,
    email: Email,
    once_key: str | None = None,
    tenant_id: int | None = None,
    also=None,
    left: list[LeftOut] | tuple = (),
) -> str | None:
    """Send the team one of Office Sentry's own emails (an alert, a certificate's warning) and log it. Returns the
    error, or None when it went: now, or before a worker stopped (``once_key`` is done). ``also(error)`` writes the
    caller's own record in the same transaction."""
    if once.state(conn, once_key) == once.DONE:
        return None
    used = error = None
    try:
        used = mailer.send(conn, vault, email, once_key=once_key, tenant_id=tenant_id)
    except MailError as exc:
        error, over = str(exc), isinstance(exc, mailer.Unconfirmed)
    else:
        over = True

    def write() -> None:
        record(
            conn,
            kind="alert",
            email=email,
            subject=email.subject,
            error=error,
            transport=used,
            trigger="schedule",
            user=None,
            tenant_id=tenant_id,
            left=left,
        )
        if over:
            once.done(conn, once_key, tenant_id)
        if also is not None:
            also(error)

    _recorded(conn, write)
    return error


def client_off(tenant) -> str | None:
    """ "archived" or "paused" for a client nothing is collected for or emailed to, else None."""
    if tenant is None:
        return None
    if tenant["archived_at"]:
        return "archived"
    return None if tenant["enabled"] else "paused"


def not_sending_to(tenant) -> str | None:
    """Why nothing is emailed to the client (by its timer or by hand), or None."""
    if (off := client_off(tenant)) is None:
        return None
    return (
        f"{tenant['name']} is {off}, so nothing is sent to it. {'Restore' if off == 'archived' else 'Resume'} it first."
    )


def send_schedule(
    app,
    conn,
    vault,
    schedule,
    *,
    trigger: str = "manual",
    user: str | None = None,
    now: datetime | None = None,
    on_sent=None,
    once_key: str = "",
) -> str | None:
    """Send a report or digest schedule now. Returns an error message or None, or why there was nothing to send
    (``new_lists.NothingSent``) for one that goes only when there's something new.

    ``on_sent()`` writes the caller's own record of the send in the same transaction as the email's, and
    ``once_key`` names the post that the report is ready (``report_ready``)."""
    now = now or datetime.now(UTC)
    default_tz = _cfg(app).timezone
    period, _due = schedule_slot(schedule, default_tz, now)
    if schedule["group_deleted"]:
        return GROUP_DELETED.format(group=schedule["group_deleted"])
    if schedule["only_new"]:
        if schedule["tenant_id"] and (refused := not_sending_to(store.get_tenant(conn, schedule["tenant_id"]))):
            return refused
        from . import new_lists  # imports this module

        return new_lists.send(app, conn, vault, schedule, trigger=trigger, user=user, now=now, on_sent=on_sent)
    contacts, left = who_gets(conn, schedule)
    built: list[Built] = []
    tenant = None

    def somebody() -> None:
        if left and not contacts:
            raise MailError(mail_access.nobody_left(left))

    if schedule["kind"] == "report":
        tenant = store.get_tenant(conn, schedule["tenant_id"])
        if refused := not_sending_to(tenant):  # Send now and Retry: the timer skips these already
            return refused
        if waits := held(conn, schedule, tenant, default_tz, now):  # and these
            return waits.text

        def build():
            somebody()
            if nothing_collected(conn, tenant["id"]):  # a report with no data would tell the client nothing true
                raise MailError(
                    f"Nothing has been collected for {tenant['name']} yet, so there's no report to send."
                    " Check its connection under Settings."
                )
            built.append(build_report_email(app, conn, schedule, tenant, contacts, now=now))
            return built[-1]

        fallback = f"{tenant['name']} security report"
    else:
        builder = digest_builder(schedule)

        def build():
            somebody()
            return builder(app, conn, schedule, contacts, now=now)

        fallback = schedule_titles(schedule, conn)[0]
    # The period's one email, whether the timer or a person sends it: one left handed over by a worker or a
    # portal that stopped is reported as not confirmed by whichever comes next, never sent again by the timer.
    key = send_key(schedule, period)
    out = _attempt(conn, vault, build, schedule["kind"], key, schedule["tenant_id"])
    facts = _facts_sent(conn, tenant, out, built, period, now) if schedule["kind"] == "report" else {}

    # Everything the send changes is written at once, so a worker that stops after sending doesn't leave the
    # period looking unsent (and send it again).
    def write() -> None:
        _after_send(
            conn,
            schedule,
            out,
            period=period,
            trigger=trigger,
            user=user,
            now=now,
            fallback=fallback,
            archive=built[-1].email if out.error is None and built else None,
            tenant=tenant,
            contacts=contacts,
            left=left,
        )
        if schedule["kind"] == "report":
            _first_or_second(conn, tenant, contacts, out, period, facts, now)
            if out.error is None and built and any(c["tenant_id"] is not None for c in contacts):
                grades.keep_sent(conn, tenant["id"], period, built[-1].graded, now.strftime(ISO))
        once.forget(conn, key)
        if out.error is None and on_sent is not None:
            on_sent()

    _recorded(conn, write)
    if out.error is None and built:
        # After the commit, so a slow or failing webhook never holds the send's transaction.
        report_ready(app, conn, vault, tenant, period, built[-1].titles, once_key=once_key)
    return out.error


def report_ready(
    app, conn, vault, tenant, period: str | None, titles: list[str], *, emailed: bool = True, once_key: str = ""
) -> None:
    """Tell the webhook (Teams, Slack or your own) a client's report is in its report history, when the admin
    turned that on, with the client's key figures and a link: the files stay behind the portal's sign-in. Never
    raises."""
    alerts.report_ready(
        conn,
        alerts.Alerting(_cfg(app).base_url, vault),
        tenant,
        period,
        titles,
        emailed=emailed,
        figures=lambda: ready_figures(conn, tenant),
        once_key=once_key,
    )


def ready_figures(conn, tenant) -> alerts.Figures | None:
    """The client's key figures now, for the team's post that a report is ready. None when nothing has been checked
    or they can't be worked out: the post still goes, without them."""
    try:
        row = monthly_review.rollup_row(conn, tenant, cached=True)
        grade = grades.rows(conn, [tenant])[tenant["id"]]
    except Exception:
        log.exception("Working out the figures for a report-ready post failed")
        return None
    checked = grade.ran > 0
    score = row["kpis"].get("secure_score.pct")
    return alerts.Figures(
        grade=grade.letter,
        grade_trend=grade.trend.text if grade.trend else "",
        open_findings=row["counts"] if checked else None,
        new=row["new"] if checked and not row["first_report"] else None,
        fixed=row["resolved"] if checked and not row["first_report"] else None,
        secure_score=score.value if score else None,
        secure_score_change=score.delta if score else None,
    )


def _facts_sent(conn, tenant, out: Outcome, built: list[Built], period: str, now: datetime) -> dict:
    """What the client's report said, for the next one to compare with. One handed over by a worker that then stopped
    wasn't built here, so what it said is worked out again."""
    if built:
        return built[-1].facts
    if not out.unconfirmed or not first_reports.is_first(conn, tenant["id"]):
        return {}
    from . import month_end  # imports this module

    try:
        return month_end.first_facts(conn, tenant, period, now)
    except Exception:  # that it went still has to be written down
        log.exception("Working out what tenant %s's first report said failed", tenant["id"])
        return {}


def _first_or_second(conn, tenant, contacts, out: Outcome, period: str, facts: dict, now: datetime) -> None:
    """Remember that the client has had its first report, or its second. Only one that went to somebody there counts,
    not a copy the team sent itself to look at, and so does one that may have arrived: it mustn't get another first."""
    if (out.error is None or out.unconfirmed) and any(c["tenant_id"] is not None for c in contacts):
        first_reports.given(conn, tenant["id"], period, facts, now)


def _after_send(
    conn,
    schedule,
    out: Outcome,
    *,
    period: str,
    trigger: str,
    user: str | None,
    now: datetime,
    fallback: str,
    archive: Email | None,
    tenant,
    contacts=(),
    left=(),
) -> None:
    error = out.error
    to, bcc = split_recipients(contacts) if out.unconfirmed else ((), ())  # who may have it already
    record(
        conn,
        kind=schedule["kind"],
        email=out.email,
        subject=out.email.subject if out.email else fallback,
        error=error,
        transport=out.transport,
        trigger=trigger,
        user=user,
        schedule_id=schedule["id"],
        tenant_id=schedule["tenant_id"],
        period=period,
        to=to,
        bcc=bcc,
        left=left,
    )
    ts = now.strftime(ISO)
    if archive is not None:
        _archive(conn, schedule, tenant, archive, period=period, trigger=trigger, user=user, now=ts)
    if trigger == "schedule":
        if error is None:
            conn.execute(
                "UPDATE email_schedules SET last_period = ?, attempts = 0, retry_at = NULL,"
                " last_status = 'sent', last_sent_at = ? WHERE id = ?",
                (period, ts, schedule["id"]),
            )
        else:
            attempts = schedule["attempts"] + 1
            # Give up on this period, or leave one that may have arrived to a person: it shows as failed with a
            # Retry button.
            if attempts >= MAX_ATTEMPTS or out.unconfirmed:
                conn.execute(
                    "UPDATE email_schedules SET last_period = ?, attempts = 0, retry_at = NULL,"
                    " last_status = 'failed' WHERE id = ?",
                    (period, schedule["id"]),
                )
            else:
                conn.execute(
                    "UPDATE email_schedules SET attempts = ?, retry_at = ?, last_status = 'failed' WHERE id = ?",
                    (attempts, (now + RETRY_DELAYS[attempts - 1]).strftime(ISO), schedule["id"]),
                )
    elif error is None:
        # Sent by hand: that counts as the latest send time's email, but never moves the schedule back from a
        # later period already done (a month approved and sent early), or the timer would send that again.
        last = conn.execute("SELECT last_period FROM email_schedules WHERE id = ?", (schedule["id"],)).fetchone()
        last = last["last_period"] if last else None
        conn.execute(
            "UPDATE email_schedules SET last_status = 'sent', last_sent_at = ?, last_period = ?,"
            " attempts = 0, retry_at = NULL WHERE id = ?",
            (ts, last if period_done(last, period) else period, schedule["id"]),
        )
    else:
        conn.execute("UPDATE email_schedules SET last_status = 'failed' WHERE id = ?", (schedule["id"],))


# SQL for "the later of last_period and ?" (twice the same parameter), for a monthly report plan schedule.
LATER_PERIOD = "CASE WHEN last_period IS NULL OR last_period < ? THEN ? ELSE last_period END"


def send_frozen(
    app,
    conn,
    vault,
    schedule,
    tenant,
    period: str,
    files: list[tuple[str, str, bytes]],
    *,
    user: str | None,
    now: datetime | None = None,
    on_sent=None,
    once_key: str | None = None,
) -> str | None:
    """Email a report schedule's recipients the files approved for ``period`` (``month_end.approve``), exactly
    as they were frozen into ``issued_reports``, and count the period as done. Returns an error or None.

    ``on_sent(conn)`` writes the caller's own record of the send in the same transaction as the email's, and
    ``once_key`` names the email (``once.py``), so one that a worker handed over before it stopped isn't sent
    again."""
    now = now or datetime.now(UTC)
    contacts, left = who_gets(conn, schedule)
    made: list[Built] = []

    def build():
        if left and not contacts:
            raise MailError(mail_access.nobody_left(left))
        built = build_report_email(app, conn, schedule, tenant, contacts, now=now, attach=False, period=period)
        built.email.attachments = list(files)
        made.append(built)
        return built

    out = _attempt(conn, vault, build, "report", once_key, tenant["id"])
    facts = _facts_sent(conn, tenant, out, made, period, now)
    error = out.error
    fallback = f"{tenant['name']} security report"
    to, bcc = split_recipients(contacts)

    def write() -> None:
        record(
            conn,
            kind="report",
            email=out.email,
            subject=out.email.subject if out.email else fallback,
            error=error,
            transport=out.transport,
            trigger="manual",
            user=user,
            schedule_id=schedule["id"],
            tenant_id=tenant["id"],
            period=period,
            to=to if out.unconfirmed else (),
            bcc=bcc if out.unconfirmed else (),
            left=left,
        )
        _first_or_second(conn, tenant, contacts, out, period, facts, now)
        once.forget(conn, once_key)
        if error is None:
            # Re-issuing an earlier month never moves the schedule back, or the next tick sends again.
            conn.execute(
                f"UPDATE email_schedules SET last_period = {LATER_PERIOD}, attempts = 0, retry_at = NULL,"
                " last_status = 'sent', last_sent_at = ? WHERE id = ?",
                (period, period, now.strftime(ISO), schedule["id"]),
            )
            if on_sent is not None:
                on_sent(conn)
        else:
            conn.execute("UPDATE email_schedules SET last_status = 'failed' WHERE id = ?", (schedule["id"],))

    _recorded(conn, write)
    return error


def _archive(conn, schedule, tenant, email: Email, *, period: str, trigger: str, user: str | None, now: str) -> None:
    """Keep a copy of every file a sent report email attached (``issued.py``). Never fails the send."""
    try:
        known = catalog_map(conn)
        plan = {
            name: (key, known[key].title if key in known else name)
            for key, name in attachment_plan(
                tenant, json.loads(schedule["reports"] or "[]"), bool(schedule["include_xlsx"]), conn
            )
        }
        plan |= {
            name: (v.kind, v.title)
            for v, name in view_attachments(tenant["name"], tenant_views(conn, schedule["id"], tenant))
        }
        files = [
            issued.IssuedFile(*plan.get(filename, ("", filename)), filename, content_type, data)
            for filename, content_type, data in email.attachments
        ]
        issued.archive(
            conn,
            tenant["id"],
            files,
            period=period,
            trigger=trigger,
            user=user,
            to=email.to,
            bcc=email.bcc,
            schedule_id=schedule["id"],
            now=now,
        )
    except Exception:
        log.exception("Keeping a copy of the reports sent to tenant %s failed", tenant["id"])


def send_alert(
    app,
    conn,
    vault,
    alert,
    tenant,
    part: AlertCopy,
    *,
    trigger: str = "schedule",
    user: str | None = None,
    attempt: int = 1,
    now: datetime | None = None,
    once_key: str | None = None,
    retry_of: int | None = None,
    left: list[LeftOut] | tuple = (),
) -> str | None:
    """Send one of an alert's emails. An automatic send that fails is tried again by ``tick()`` with backoff, unless
    it may have arrived. ``retry_of`` is the failed delivery this one tries again, which then stops waiting for it."""
    now = now or datetime.now(UTC)
    retry_at = None
    if trigger == "schedule" and attempt < MAX_ATTEMPTS:
        retry_at = (now + RETRY_DELAYS[attempt - 1]).strftime(ISO)
    out = _attempt(
        conn,
        vault,
        lambda: build_alert_email(app, conn, alert, tenant, part),
        "alert",
        once_key,
        tenant["id"],
    )
    to, bcc = split_recipients(part.contacts)
    own = part.to.startswith(OWN)
    ids = [i.data["own_finding" if own else "id"] for i in part.items]
    side = TEAM_COPY if part.to == TEAM_COPY else CLIENT_COPY
    left = part.left if own else [x for x in left if not part.to or _side(x.contact) == side]

    def write() -> None:
        record(
            conn,
            kind="alert",
            email=out.email,
            subject=out.email.subject if out.email else f"New findings in {tenant['name']}",
            error=out.error,
            transport=out.transport,
            trigger=trigger,
            user=user,
            alert_id=alert["id"],
            tenant_id=tenant["id"],
            payload=json.dumps({"findings": ids, "to": part.to} if part.to else ids),
            attempt=attempt,
            retry_at=None if out.unconfirmed else retry_at,
            to=to if out.unconfirmed else (),
            bcc=bcc if out.unconfirmed else (),
            left=left,
        )
        if retry_of is not None:
            conn.execute("UPDATE email_deliveries SET retry_at = NULL WHERE id = ?", (retry_of,))
        once.done(conn, once_key, tenant["id"])  # a failure recorded is tried again from its row

    _recorded(conn, write)
    return out.error


def _side(contact) -> str:
    return TEAM_COPY if contact["tenant_id"] is None else CLIENT_COPY


def _send_copies(app, conn, vault, alert, tenant, copies, key: str | None, retry_of=None, **kwargs) -> list[str | None]:
    """Send an alert's emails that haven't gone yet, and return how each went. Each has a ``once`` key of its own, so
    a worker that stops between the two sends only the other. The failed delivery they try again (``retry_of``) stops
    waiting with the last of them."""
    out = []
    for part in copies:
        own = f"{key}:{part.to}" if key and part.to not in ("", CLIENT_COPY) else key
        if once.state(conn, own) != once.DONE:
            last = retry_of if part is copies[-1] else None
            out.append(send_alert(app, conn, vault, alert, tenant, part, once_key=own, retry_of=last, **kwargs))
    if retry_of and not out:  # a worker stopped after the only one there still is
        conn.execute("UPDATE email_deliveries SET retry_at = NULL WHERE id = ?", (retry_of,))
    return out


def after_sync(app, conn, vault, tenant, finding_ids, run_id: int | None = None, once_key: str = "") -> int:
    """Email everyone whose alert covers ``tenant`` about the findings one sync opened.

    Called from ``alerts.after_sync``, so emails go out on the same event as Teams, Slack and webhook
    alerts. Never raises. Returns the number of emails attempted. A client paused or archived since its
    collection started gets none. ``once_key`` names the event, so the alerts a stopped worker had already emailed
    about it aren't emailed again.
    """
    if not finding_ids:
        return 0
    tenant = alerts.alerted_tenant(conn, tenant["id"])
    if tenant is None:
        return 0
    attempted = 0
    for a in _alerts_for(conn, tenant):
        key = f"{once_key}:alert:{a['id']}" if once_key else None
        try:
            contacts, left = who_gets_alert(conn, a, tenant)
            if not contacts and not left:
                continue
            items = alert_items(conn, tenant["id"], finding_ids, a["min_severity"])
            if not contacts:
                if items and once.state(conn, key) != once.DONE:
                    _nobody_told(conn, a, tenant, items, left, key)
                continue
            copies = alert_copies(conn, tenant, contacts, items)
            for error in _send_copies(app, conn, vault, a, tenant, copies, key, left=left):
                attempted += 1
                _say_alert(conn, run_id, error)
        except Exception:
            log.exception("Alert email %s failed", a["id"])
    return attempted


def _alerts_for(conn, tenant) -> list:
    """The alert emails switched on that cover a client."""
    return conn.execute(
        "SELECT * FROM email_alerts WHERE enabled = 1 AND (tenant_id IS NULL OR tenant_id = ?) ORDER BY id",
        (tenant["id"],),
    ).fetchall()


def _say_alert(conn, run_id: int | None, error: str | None) -> None:
    """How one alert email went, on the log of the run it followed."""
    if run_id is not None:
        said = f"Alert email not sent: {error}"[:500] if error else "Alert email sent"
        store.log_event(conn, run_id, "warning" if error else "info", said)


def _nobody_told(conn, alert, tenant, items, left: list[LeftOut], key: str | None) -> None:
    """Everybody on an alert lost their access: it shows as failed, and can be sent once somebody may get it."""
    with store.atomic(conn):
        record(
            conn,
            kind="alert",
            email=None,
            subject=f"New findings in {tenant['name']}",
            error=mail_access.nobody_left(left),
            transport=None,
            trigger="schedule",
            user=None,
            alert_id=alert["id"],
            tenant_id=tenant["id"],
            payload=json.dumps([i.data["id"] for i in items]),
            left=left,
        )
        once.done(conn, key, tenant["id"])


def _alert_resend(conn, delivery) -> tuple:
    """(alert, tenant, copies, who's left out) to send a failed alert again, to the people it was for who may still get
    it; it lists only what is still open."""
    alert = conn.execute("SELECT * FROM email_alerts WHERE id = ?", (delivery["alert_id"],)).fetchone()
    tenant = store.get_tenant(conn, delivery["tenant_id"]) if delivery["tenant_id"] else None
    if alert is None or tenant is None:
        return alert, tenant, [], []
    payload = json.loads(delivery["payload"] or "[]")
    ids, only = (payload["findings"], payload["to"]) if isinstance(payload, dict) else (payload, "")
    if only.startswith(OWN):
        return alert, tenant, own_copies(conn, alert, tenant, ids, only), []
    items = alerts.opened_items(conn, tenant["id"], ids, alert["min_severity"])
    contacts, left = who_gets_alert(conn, alert, tenant)
    return alert, tenant, alert_copies(conn, tenant, contacts, items, only), left


def retry_refused(conn, schedule, delivery, default_tz: str, now: datetime | None = None) -> str | None:
    """Why Retry on a failed scheduled email would send something it shouldn't, or None. Retry sends the
    schedule's current period, so a row for another one would send the wrong month; one that went out after
    this attempt failed (the automatic retry) would go twice; and a month approved in Reviews, which can be
    before its send time, goes as its approved files, which Send again there sends."""
    current, _ = schedule_slot(schedule, default_tz, now or datetime.now(UTC))
    period = delivery["period"] or current
    ahead = period != current and period_done(period, current)
    if period != current and not ahead:
        return (
            f"This email was for {period_label(period)} and the schedule has moved on to "
            f"{period_label(current)}, so it isn't sent again. Send now sends the current one."
        )
    later = conn.execute(
        "SELECT created_at FROM email_deliveries WHERE schedule_id = ? AND period = ? AND status = 'sent'"
        " AND id > ? ORDER BY id DESC LIMIT 1",
        (schedule["id"], period, delivery["id"]),
    ).fetchone()
    if later:
        return f"It went out on {day(later['created_at'])} after this attempt failed, so it isn't sent again."
    approved = conn.execute(
        "SELECT 1 FROM issued_reports WHERE tenant_id = ? AND period = ? AND trigger = 'approval' LIMIT 1",
        (schedule["tenant_id"], period),
    ).fetchone()
    if _field(schedule, "plan_id") and approved:
        return f"{period_label(period)} was approved in Reviews; send it again from there, with its approved files"
    if ahead:  # its send time was moved later since
        return (
            f"This email was for {period_label(period)}, and the schedule's send time for it hasn't come yet, so it "
            f"isn't sent again. Send now sends the one for {period_label(current)}."
        )
    return None


def superseded(conn, delivery) -> bool:
    """Whether a failed scheduled email's period went out after it (so it shows no Retry)."""
    return bool(
        delivery["schedule_id"]
        and delivery["period"]
        and conn.execute(
            "SELECT 1 FROM email_deliveries WHERE schedule_id = ? AND period = ? AND status = 'sent' AND id > ?",
            (delivery["schedule_id"], delivery["period"], delivery["id"]),
        ).fetchone()
    )


STOPPED = "Somebody stopped this email, so nothing was sent. Start it again first."


def retry_delivery(app, conn, vault, delivery, user: str) -> str | None:
    """Send a failed email again: the schedule's current content, or the same alert. Never one somebody stopped."""
    from .new_lists import NothingSent  # imports this module

    if delivery["schedule_id"]:
        schedule = conn.execute("SELECT * FROM email_schedules WHERE id = ?", (delivery["schedule_id"],)).fetchone()
        if schedule is None:
            return "That schedule has been removed"
        if _field(schedule, "on_approval", 0):
            return "This report goes out when its month-end review is approved; send it from Reviews"
        if not schedule["enabled"]:
            return NothingSent(STOPPED)
        if refused := retry_refused(conn, schedule, delivery, _cfg(app).timezone):
            return refused
        if being_sent(conn, schedule, _cfg(app).timezone):
            return BEING_SENT
        return send_schedule(app, conn, vault, schedule, trigger="retry", user=user)
    if delivery["alert_id"] and delivery["payload"]:
        alert, tenant, copies, left = _alert_resend(conn, delivery)
        if alert is not None and tenant is not None and not alert["enabled"]:
            return NothingSent(STOPPED)
        conn.execute("UPDATE email_deliveries SET retry_at = NULL WHERE id = ?", (delivery["id"],))
        if alert is None or tenant is None:
            return "That alert has been removed"
        if not copies:
            return "Those findings have been fixed or accepted since, or nobody is left to tell, so nothing was sent"
        errors = _send_copies(app, conn, vault, alert, tenant, copies, None, trigger="retry", user=user, left=left)
        return next(filter(None, errors), None)
    return "This email can't be sent again"


def _due(conn, s, cfg, now: datetime) -> bool:
    """Whether a schedule should send now (before refreshing its data). Writes nothing."""
    if not s["enabled"] or _field(s, "on_approval", 0) or s["group_deleted"]:
        return False  # a report plan that waits for approval: month_end.approve sends it
    period, _ = schedule_slot(s, cfg.timezone, now)
    if period_done(s["last_period"], period):
        return False
    if s["retry_at"] and now.strftime(ISO) < s["retry_at"]:
        return False
    if not who_gets(conn, s)[0]:
        return False  # the schedules page shows "No recipients", or who's left out (``_say_nobody_to_email``)
    if s["kind"] == "report":
        tenant = store.get_tenant(conn, s["tenant_id"])
        if tenant is None or not tenant["enabled"] or tenant["archived_at"]:
            return False
        if _field(s, "plan_id") and _approving(conn, s["tenant_id"], period):
            return False  # someone approved the month in Reviews: its approved files go instead
        if not s["only_new"] and held(conn, s, tenant, cfg.timezone, now):
            return False  # its first report isn't ready to be seen, or its review isn't approved (``_say_held``)
    return True


def _approving(conn, tenant_id: int, period: str) -> bool:
    """Whether the month is being approved, or was, in Reviews (which sends its own files)."""
    from . import month_end  # imports this module

    return (
        tasks.pending(conn, month_end.approval_key(tenant_id, period)) is not None
        or conn.execute(
            "SELECT 1 FROM issued_reports WHERE tenant_id = ? AND period = ? AND trigger = 'approval' LIMIT 1",
            (tenant_id, period),
        ).fetchone()
        is not None
    )


def send_key(s, period: str) -> str:
    return f"schedule:{s['id']}:{period}"


BEING_SENT = "It's being sent right now. Check its history in a minute before sending it again."


def being_sent(conn, s, default_tz: str, now: datetime | None = None) -> bool:
    """Whether the timer has queued (or is sending) the schedule's latest period, or someone else pressed Send now
    or Retry a moment ago, so another would send it twice."""
    period, _ = schedule_slot(s, default_tz, now or datetime.now(UTC))
    key = send_key(s, period)
    return tasks.pending(conn, key) is not None or once.under_way(conn, key)


def _say_nobody_to_email(conn, s, cfg, now: datetime) -> None:
    """A scheduled email reached its send time with nobody to send to: everybody on it lost their access, or it's a
    report plan's and the client has no contacts. Say so once in the email history, and the schedule shows its last send
    failed, rather than skip it without a word. The period isn't done: a contact added later joins the plan's email
    (``month_end.contact_added``), somebody can be given their access back, and it goes out at the next tick."""
    if not s["enabled"] or _field(s, "on_approval", 0) or s["group_deleted"]:
        return
    period, _ = schedule_slot(s, cfg.timezone, now)
    if period_done(s["last_period"], period):
        return
    gets, left = who_gets(conn, s)
    if gets or not (left or _field(s, "plan_id")):
        return
    tenant = store.get_tenant(conn, s["tenant_id"]) if s["tenant_id"] else None
    if s["kind"] == "report" and (tenant is None or client_off(tenant)):
        return
    said = conn.execute("SELECT 1 FROM email_deliveries WHERE schedule_id = ? AND period = ?", (s["id"], period))
    if said.fetchone():
        return
    error = (
        mail_access.nobody_left(left)
        if left
        else f"Not sent: {tenant['name']} has no contacts to email it to. Add one on the client's Emails page "
        "and it goes out then."
    )
    with store.atomic(conn):
        record(
            conn,
            kind=s["kind"],
            email=None,
            subject=f"{tenant['name']} security report" if tenant else schedule_titles(s, conn)[0],
            error=error,
            transport=None,
            trigger="schedule",
            user=None,
            schedule_id=s["id"],
            tenant_id=s["tenant_id"],
            period=period,
            left=left,
        )
        conn.execute("UPDATE email_schedules SET last_status = 'failed' WHERE id = ?", (s["id"],))


def _held_at_its_time(conn, s, cfg, now: datetime):
    """(client, why) when a schedule's send time has come and it's held (``held``), else None."""
    if s["kind"] != "report" or s["only_new"] or not s["enabled"] or _field(s, "on_approval", 0):
        return None
    if period_done(s["last_period"], schedule_slot(s, cfg.timezone, now)[0]):
        return None
    tenant = store.get_tenant(conn, s["tenant_id"])
    if tenant is None or client_off(tenant) or not (waits := held(conn, s, tenant, cfg.timezone, now)):
        return None
    return (tenant, waits) if who_gets(conn, s)[0] else None


def first_reports_waiting(conn, cfg, tenant_ids, now: datetime | None = None) -> list[tuple]:
    """(client, why) for each of these clients whose first report should have gone by now and is held: for Today."""
    now, out = now or datetime.now(UTC), {}
    for s in conn.execute(
        "SELECT * FROM email_schedules WHERE enabled = 1 AND kind = 'report'"
        " AND tenant_id NOT IN (SELECT tenant_id FROM first_reports) ORDER BY id"
    ).fetchall():
        found = _held_at_its_time(conn, s, cfg, now) if s["tenant_id"] in tenant_ids else None
        if found and found[1].why != first_reports.APPROVAL:  # Reviews has those
            out[s["tenant_id"]] = found
    return list(out.values())


def _say_held(conn, s, cfg, now: datetime) -> None:
    """A client's report reached its send time and isn't ready to go (``held``). Say why in the
    email history, once for each reason. The period isn't done, so it goes at the first tick once it's ready, and
    only for the latest period however many went by."""
    if (found := _held_at_its_time(conn, s, cfg, now)) is None:
        return
    tenant, waits = found
    period, _ = schedule_slot(s, cfg.timezone, now)
    contacts, left = who_gets(conn, s)
    error = f"{first_reports.HELD}{waits.text} It goes by itself once that's done."
    if conn.execute(
        "SELECT 1 FROM email_deliveries WHERE schedule_id = ? AND period = ? AND error = ?", (s["id"], period, error)
    ).fetchone():
        return
    to, bcc = split_recipients(contacts)
    with store.atomic(conn):
        record(
            conn,
            kind=s["kind"],
            email=None,
            subject=f"{tenant['name']} security report",
            error=error,
            transport=None,
            trigger="schedule",
            user=None,
            schedule_id=s["id"],
            tenant_id=s["tenant_id"],
            period=period,
            to=to,
            bcc=bcc,
            left=left,
        )


def _tick_schedule(app, conn, vault, s, cfg, now: datetime, queue: bool = False) -> bool:
    if not _due(conn, s, cfg, now):
        _say_nobody_to_email(conn, s, cfg, now)
        _say_held(conn, s, cfg, now)
        return False
    period, due = schedule_slot(s, cfg.timezone, now)
    if queue and tasks.pending(conn, send_key(s, period)):
        return False  # already waiting for a task thread
    if s["kind"] == "report":
        tenant = store.get_tenant(conn, s["tenant_id"])
        # Collect anything older than OFFICESENTRY_MAX_AGE_HOURS first; checked again next minute.
        if tenant["connection_id"] and not schedule.refresh_for_report(conn, tenant["id"], due, cfg.max_age_hours, now):
            return False
    if queue:
        tasks.enqueue(
            conn,
            "send_schedule",
            key=send_key(s, period),
            tenant_id=s["tenant_id"],
            payload={"schedule_id": s["id"], "now": now.strftime(ISO)},
        )
    else:
        send_schedule(app, conn, vault, s, trigger="schedule", now=now)
    return True


EMAILED = "emailed"  # a task's checkpoint: its email went and is recorded


def ready_key(ctx: tasks.TaskContext) -> str:
    """Names the post that says a task's report is ready (``report_ready``)."""
    return f"task:{ctx.id}"


@tasks.handler("send_schedule")
def _send_schedule_task(ctx: tasks.TaskContext) -> dict:
    """One due report or digest email, queued by ``tick``. Checked again first: it may have been sent, paused
    or deleted while it waited."""
    s = ctx.conn.execute("SELECT * FROM email_schedules WHERE id = ?", (ctx.payload["schedule_id"],)).fetchone()
    now = datetime.fromisoformat(ctx.payload["now"].replace("Z", "+00:00"))
    if ctx.done == EMAILED:  # and then the worker stopped: all that's left is saying so
        if s is not None and s["kind"] == "report" and not s["only_new"]:
            period, _ = schedule_slot(s, ctx.cfg.timezone, now)
            titles = schedule_titles(s, ctx.conn)
            report_ready(ctx.app, ctx.conn, ctx.vault, ctx.tenant, period, titles, once_key=ready_key(ctx))
        return {"sent": True}
    if s is None or not _due(ctx.conn, s, ctx.cfg, now):
        return {"skipped": True}
    if once.under_way(ctx.conn, send_key(s, schedule_slot(s, ctx.cfg.timezone, now)[0])):
        return {"skipped": True}  # someone pressed Send now just before; still due if that doesn't work
    ctx.progress("Building and sending the email")
    with mailer.patient():  # many come due at once on the 1st; they wait their turn rather than fail
        error = send_schedule(
            ctx.app,
            ctx.conn,
            ctx.vault,
            s,
            trigger="schedule",
            now=now,
            on_sent=lambda: ctx.checkpoint(EMAILED),
            once_key=ready_key(ctx),
        )
    from .new_lists import NothingSent  # imports this module

    if isinstance(error, NothingSent):
        return {"sent": False, "why": str(error)}
    if error:
        raise tasks.TaskFailed(error)  # the schedule itself retries with backoff (send_schedule)
    return {"sent": True}


def _retry_alert(app, conn, vault, d, now: datetime) -> bool:
    alert, tenant, copies, left = _alert_resend(conn, d)
    if alert is None or not alert["enabled"] or tenant is None or not tenant["enabled"] or not copies:
        # A paused (or archived) tenant's alerts aren't retried.
        conn.execute("UPDATE email_deliveries SET retry_at = NULL WHERE id = ?", (d["id"],))
        return False
    # The failed row waits for its retry until the retry is recorded, so a worker that stops first tries again.
    key = f"alert-again:{d['id']}"
    again = {"retry_of": d["id"], "attempt": d["attempt"] + 1}
    _send_copies(app, conn, vault, alert, tenant, copies, key, now=now, left=left, **again)
    return True


def tick(app, conn, vault, cfg, now: datetime | None = None, queue: bool = False) -> int:
    """Send every schedule that is due and retry failed alerts. Safe to call every minute.

    With ``queue`` (the worker) a due schedule is queued as a ``send_schedule`` task instead of sent here.
    Returns emails attempted or queued."""
    now = now or datetime.now(UTC)
    attempted = 0
    for s in conn.execute("SELECT * FROM email_schedules WHERE enabled = 1 ORDER BY id").fetchall():
        try:
            attempted += _tick_schedule(app, conn, vault, s, cfg, now, queue)
        except Exception:
            log.exception("Scheduled email %s failed", s["id"])
    # Alert emails are sent when a collection opens findings (alerts.after_sync); here only failed ones retry.
    for d in conn.execute(
        "SELECT * FROM email_deliveries WHERE kind = 'alert' AND status = 'failed'"
        " AND retry_at IS NOT NULL AND retry_at <= ? ORDER BY id",
        (now.strftime(ISO),),
    ).fetchall():
        try:
            attempted += _retry_alert(app, conn, vault, d, now)
        except Exception:
            log.exception("Retrying alert email %s failed", d["id"])
    return attempted


@schedule.periodic("email_delivery")
def _email_job(ctx) -> None:
    """Registered with the worker through ``worker.JOB_MODULES``. Due emails become tasks for the task threads."""
    tick(ctx.app, ctx.conn, ctx.vault, ctx.cfg, ctx.now, queue=True)
    from . import one_off  # imports this module

    one_off.prune(ctx.conn, ctx.now)  # what somebody looked at and didn't send
