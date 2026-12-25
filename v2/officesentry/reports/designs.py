"""Report designs: client reports an account manager assembles from blocks, with no code.

A design is a document (``settings``: the cover title and subtitle) and an ordered list of blocks. Each
block is one ``Widget`` from ``WIDGETS`` (a verdict, key figures, the failing checks, a table from a
detail report, a paragraph of text, ...) with its own settings, at full or half width. The editor in
``web/designs.py`` edits that JSON; ``render`` turns it into data for ``templates/reports/design.html``,
which draws the page and the PDF from the same blocks, so the two always match.

Everything a block shows comes from what the portal already builds for a tenant: the monthly review
(``monthly_review.build``), its plain-English summary, the insurance evidence pack, the detail reports and
this month's month-end commentary. A block that can't be built (a bug, data in a shape nobody expected)
renders as "not available" and never takes the report down with it: the robustness contract applies here
as it does to checks and reports.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from .. import client_portal, grades
from ..db import utcnow
from ..formatting import day, when
from ..severity import PROBLEMS
from . import benchmark, data_reports, evidence, monthly_review, quarterly, summary

log = logging.getLogger(__name__)

MAX_BLOCKS = 60
TEXT_MAX = 200
LONG_TEXT_MAX = 4000
WIDTHS = ("full", "half")
# The cover: a page of its own (with the contents), or a header band on the first page for short reports.
COVERS = ("full", "compact")
SEVERITIES = tuple((s, s.capitalize()) for s in PROBLEMS)
KPI_OPTIONS = (
    ("secure_score.pct", "Secure Score"),
    ("mfa.registered_pct", "Users with MFA"),
    ("admins.privileged_principals", "Privileged accounts"),
    ("users.licensed", "Licensed users"),
    ("stale", "Inactive accounts"),
    ("waste", "Licence waste / month"),
)
PLACEHOLDERS = "{client}, {month}, {quarter}, {msp} and {date}"


# -- What a widget is ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Field:
    """One setting of a widget, drawn as a form control in the editor's side panel."""

    key: str
    label: str
    type: str  # text | textarea | number | select | multiselect | checkbox
    default: object = None
    options: tuple | Callable[[], tuple] = ()  # (value, label) pairs for select and multiselect
    min: int = 0
    max: int = 100
    help: str = ""

    def choices(self) -> tuple:
        return tuple(self.options() if callable(self.options) else self.options)


@dataclass(frozen=True)
class Widget:
    key: str
    title: str
    description: str
    group: str
    fields: tuple[Field, ...]
    build: Callable  # (Context, settings) -> dict for the template; {"empty": "why"} when there's nothing
    halfable: bool = True  # may sit beside another block

    def defaults(self) -> dict:
        return {f.key: (list(f.default) if isinstance(f.default, (list, tuple)) else f.default) for f in self.fields}


@dataclass
class Block:
    kind: str
    settings: dict
    width: str = "full"
    id: str = ""


@dataclass
class Rendered:
    """One block ready for the template: its widget, settings, data (or why there's none)."""

    block: Block
    widget: Widget
    data: dict | None
    empty: str = ""  # nothing to show for this tenant (left out of the report, named in the preview)
    error: bool = False  # the widget broke: the report says so instead of crashing
    left_out: bool = False  # the month-end reviewer left it out of this client's copy (named in the preview)

    @property
    def heading(self) -> str:
        return str(self.block.settings.get("heading") or "")

    @property
    def anchor(self) -> str:
        return f"b{self.block.id}" if self.block.id else ""


# -- The data behind blocks ---------------------------------------------------------------------------


class Context:
    """Everything a tenant's blocks can draw on, built once each on first use and shared by every block."""

    def __init__(
        self,
        conn,
        tenant,
        now: datetime | None = None,
        brand=None,
        month_end: dict | None = None,
        opens: Callable[[str], bool] | None = None,
        by_quarter: bool = False,
        sees: benchmark.Sees | None = None,
    ):
        self.conn = conn
        self.tenant = tenant
        self.now = now or datetime.now(UTC)
        # A quarterly review compares with the start of its quarter, not 30 days ago (``QUARTER_BLOCKS``).
        self.by_quarter = by_quarter
        self.brand = brand
        self.month_end = month_end or {}  # month_end.report_context(...)["month_end"], client-safe
        # What the month-end reviewer left out of this client's copy (checks, figures, blocks, setup notes).
        self.hidden = set(self.month_end.get("hidden") or ())
        # Whether the person viewing may open a detail report on this tenant (None: anyone, as in an email).
        self.opens = opens or (lambda key: True)
        # Which other clients they can open, for the peer comparison (None: a file made to be sent).
        self.sees = sees
        self._review = None
        self._summary = None
        self._evidence = None
        self._quarter = None
        self._benchmark: tuple | None = None  # (the comparison or None,) once built
        self._reports: dict[str, data_reports.DataReport] = {}

    @property
    def review(self) -> monthly_review.Report:
        if self._review is None:
            since = quarterly.start(self.now) if self.by_quarter else None
            built = monthly_review.build(self.conn, self.tenant, self.now, since=since)
            self._review = monthly_review.seen_by(monthly_review.client_copy(built, self.month_end), self.opens)
        return self._review

    @property
    def summary(self) -> summary.ExecSummary:
        if self._summary is None:
            self._summary = summary.monthly(self.review)
        return self._summary

    @property
    def evidence(self) -> evidence.EvidencePack:
        if self._evidence is None:
            held_back = client_portal.checks_held_back(self.conn, self.tenant["id"])
            self._evidence = evidence.build(self.conn, self.tenant, self.now, held_back)
        return self._evidence

    @property
    def quarter(self) -> quarterly.Quarter:
        if self._quarter is None:
            without = {item.removeprefix("check:") for item in self.hidden if item.startswith("check:")}
            self._quarter = quarterly.build(self.conn, self.tenant, self.review, self.now, without)
        return self._quarter

    @property
    def benchmark(self) -> benchmark.Benchmark | None:
        if self._benchmark is None:
            self._benchmark = (benchmark.build(self.conn, self.review, self.now, self.sees),)
        return self._benchmark[0]

    def report(self, key: str) -> data_reports.DataReport:
        if key not in self._reports:
            report = data_reports.build(
                self.conn, self.tenant, key, self.now, opens=lambda k: self.opens(k) and data_reports.emailed(k)
            )
            # Made to be sent, so never with what an email leaves out, on the preview either.
            self._reports[key] = data_reports.to_send(report)
        return self._reports[key]

    @property
    def since(self) -> str:
        start = self.review.period_start
        return f"{start.day} {start:%B}" if start else "last month"

    def fill(self, text: str) -> str:
        """Placeholders in a text block: the client's name, the month, the MSP and today's date."""
        values = {
            "client": self.tenant["name"],
            "month": self.now.strftime("%B %Y"),
            "quarter": quarterly.quarter_label(self.now),
            "msp": self.brand.display_name if self.brand else "",
            "date": f"{self.now.day} {self.now:%B %Y}",
        }
        return re.sub(r"\{(client|month|quarter|msp|date)\}", lambda m: values[m.group(1)], text)


# -- The widgets --------------------------------------------------------------------------------------


def _heading(default: str) -> Field:
    return Field("heading", "Heading", "text", default, help="Leave empty for no heading.")


def _severities(ctx: Context, settings: dict) -> list:
    wanted = set(settings.get("severities") or [])
    return [r for r in ctx.review.failing if r.severity in wanted]


def _report_options() -> tuple:
    return tuple((key, title) for key, (title, _d, _c, _b) in data_reports.REPORTS.items())


def b_verdict(ctx: Context, s: dict) -> dict:
    # Data that has stopped coming in is said with the verdict, not only at the end (``b_about``).
    return {
        "verdict": replace(ctx.summary.verdict, left_out=""),
        "stale": [f for f in ctx.review.freshness if f.stale and f.finished_at],
    }


def b_summary_text(ctx: Context, s: dict) -> dict:
    return {"paragraphs": ctx.summary.paragraphs}


def b_commentary(ctx: Context, s: dict) -> dict:
    text = (ctx.month_end.get("commentary") or "").strip()
    if not text:
        return {"empty": "No commentary has been written for this month yet (Reviews → Review and annotate)."}
    return {"paragraphs": [p for p in re.split(r"\n\s*\n", text) if p.strip()]}


def b_kpis(ctx: Context, s: dict) -> dict:
    wanted = s.get("keys") or [k for k, _ in KPI_OPTIONS]
    kpis = [k for k in ctx.review.kpis if k.key in wanted]
    if not kpis:
        return {"empty": "No key figures chosen."}
    return {
        "kpis": kpis,
        "columns": min(int(s.get("columns") or 3), len(kpis)),
        "since": ctx.since,
        "currency": ctx.review.currency,
    }


def b_breakdown(ctx: Context, s: dict) -> dict:
    failing = ctx.review.failing
    ran = len(ctx.review.results) - len(ctx.review.unavailable)
    if not ran:
        return {"empty": "No checks have run for this client yet."}
    title, note = summary.tally(ctx.review)
    bars = [(label, n, key) for key, label in SEVERITIES if (n := sum(1 for r in failing if r.severity == key))]
    return {
        "title": title,
        "note": note,
        "bars": bars,
    }


def b_peers(ctx: Context, s: dict) -> dict:
    found = ctx.benchmark
    if found is not None:
        graded = grades.shown_to_clients(ctx.conn)
        found = found.only(lambda m: (graded or m.key != "letter") and (not m.report or ctx.opens(m.report)))
    if found is None or not found.compared:
        return {
            "empty": f"A figure needs {benchmark.MIN_OTHERS} other clients that have it, and the usual range is "
            "worked out on the first day of each month. It also stays out of this page if you can open some of those "
            "clients but not all, unless at least "
            f"{benchmark.MIN_OTHERS} are ones you can't."
        }
    return {"benchmark": found, "currency": ctx.review.currency}


def b_secure_score(ctx: Context, s: dict) -> dict:
    chart = ctx.review.secure_score_chart
    if not chart:
        return {"empty": "Not enough Secure Score history yet (two collections on different days)."}
    return {"chart": chart, "intro": bool(s.get("intro", True))}


def b_actions(ctx: Context, s: dict) -> dict:
    limit = int(s.get("max") or 5)
    curated = (ctx.month_end.get("actions") or []) if s.get("source", "auto") != "checks" else []
    found = summary.decisions(ctx.review, curated, limit=limit, anchors=False)
    # Those waiting on the client first, then the rest of the account team's list, up to the number asked for.
    items = (found.lead + found.rest)[:limit]
    if not items and not found.notes:
        return {"empty": "Nothing to recommend from the checks that could run."}
    return {"decisions": items, "notes": found.notes}


def b_findings(ctx: Context, s: dict) -> dict:
    results = _severities(ctx, s)[: int(s.get("max_checks") or 10)]
    if not results:
        return {"empty": "No failing checks at the chosen severities."}
    return {
        "results": results,
        "rows": int(s.get("max_rows") or 0),
        "style": s.get("style") or "detailed",
        "notes": ctx.month_end.get("notes") or {},
    }


def b_passing(ctx: Context, s: dict) -> dict:
    return {"results": ctx.review.passing} if ctx.review.passing else {"empty": "No check passes yet."}


def b_accepted(ctx: Context, s: dict) -> dict:
    return {"accepted": ctx.review.accepted} if ctx.review.accepted else {"empty": "No accepted risks."}


def b_unavailable(ctx: Context, s: dict) -> dict:
    return {"results": ctx.review.unavailable} if ctx.review.unavailable else {"empty": "Every check could run."}


def b_changes(ctx: Context, s: dict) -> dict:
    r = ctx.review
    limit = int(s.get("max") or 15)
    data = {
        "since": ctx.since,
        "first": r.first_report,
        "never": r.never_read,
        "resolved": [],
        "new": [],
        "changes": [],
        "more_resolved": 0,
        "more_new": 0,
        "more_changes": 0,
    }
    if s.get("findings", True):
        new = r.new_findings
        data.update(
            resolved=r.resolved[:limit],
            new=new[:limit],
            more_resolved=max(0, len(r.resolved) - limit),
            more_new=max(0, len(new) - limit),
        )
    if s.get("tenant", True):
        data.update(changes=r.changes[: limit * 2], more_changes=max(0, len(r.changes) - limit * 2))
    if not (data["resolved"] or data["new"] or data["changes"]):
        data["nothing"] = True
    return data


def b_licences(ctx: Context, s: dict) -> dict:
    lic = ctx.review.licences
    paid = [ln for ln in lic.lines if not ln.free]
    if not paid:
        return {"empty": "No paid licences in the data yet."}
    return {
        "paid": paid,
        "waste": lic.monthly_waste if s.get("waste", True) else 0,
        "waste_parts": lic.waste_parts,
        "stale_available": lic.stale_available and lic.users_known,
        "users_known": lic.users_known,
        "currency": ctx.review.currency,
    }


def b_data_table(ctx: Context, s: dict) -> dict:
    key = s.get("report") or ""
    if key not in data_reports.REPORTS:
        return {"empty": "Choose a detail report."}
    if not ctx.opens(key):
        return {"empty": "Left out: you can't open this report for this client."}
    report = ctx.report(key)
    if report.unavailable:
        return {"empty": report.unavailable}
    limit, tables = int(s.get("max_rows") or 20), int(s.get("max_tables") or 1)
    return {
        "report": report,
        "sections": [_shown(section, limit) for section in report.sections[:tables]],
        "figures": bool(s.get("figures", True)),
        "tiles": (report.tiles or []) + (report.highlights or []),
    }


def _shown(section, limit: int) -> dict:
    """One of a report's tables as a block draws it: its first ``limit`` rows and how many more there are."""
    return {
        "section": section,
        "columns": section.columns,
        "rows": section.rows[:limit],
        "flags": section.flags[:limit] if section.flags else [],
        "more": max(0, len(section.rows) - limit),
    }


# Client documentation (the "documentation" starter): how a client's Microsoft 365 is set up, one topic per
# block. Each is the tables of one detail report that describe the setup, without its "needs attention" lists,
# so it reads as documentation rather than a review: no severity flags, and no column saying what to do about a
# row (TODO_COLUMNS). Rebuilt whenever it's sent, so it's never out of date.
TODO_COLUMNS = ("What to check", "What to fix", "What to do", "Problems")


@dataclass(frozen=True)
class Topic:
    title: str
    report: str  # a data_reports.REPORTS key
    sections: tuple[str, ...]  # the report's tables it shows, by title, in this order
    # Columns left out besides TODO_COLUMNS: what happened lately rather than how it's set up, or too many
    # columns to fit the page.
    drop: tuple[str, ...] = ()


TOPICS: dict[str, Topic] = {
    "domains": Topic("Domains and DNS", "domains", ("Domains", "Published records")),
    "admins": Topic(
        "Admins", "admins", ("Privileged role holders", "Break-glass accounts", "Other roles"), ("Last sign-in",)
    ),
    "conditional_access": Topic("Conditional Access", "conditional-access", ("Policies",)),
    "sign_in": Topic(
        "Sign-in methods and passwords",
        "auth-methods",
        ("Sign-in methods policy", "Methods registered", "Password expiry policy"),
    ),
    "tenant_settings": Topic("Tenant settings", "tenant-settings", ("Settings", "Admin consent requests")),
    "trusted": Topic(
        "Trusted organisations and locations",
        "trusted-access",
        ("Default for other organisations", "Organisations with their own settings", "Named locations"),
    ),
    "mail": Topic(
        "Mail rules and protection", "mail-protection", ("Mail flow rules", "Connectors", "Protection policies")
    ),
    "shared_mailboxes": Topic("Shared mailboxes", "shared-mailboxes", ("Shared and resource mailboxes",)),
    "distribution_lists": Topic("Distribution lists", "distribution-lists", ("Every list",)),
    "licences": Topic(
        "Licences",
        "subscriptions",
        ("Subscriptions", "Renewals and expiry"),
        ("In grace period", "Suspended", "Trial"),  # the status and the renewals table say so
    ),
    "licence_features": Topic(
        "What the licences cover", "licence-features", ("What your licences cover", "What each licence includes")
    ),
    "apps": Topic("Apps", "apps", ("Third-party apps with access", "App registrations and their credentials")),
    "intune": Topic(
        "Intune policies",
        "intune-policies",
        (
            "Coverage by platform",
            "Compliance policies",
            "Windows update rings",
            "Configuration profiles",
            "Endpoint security and settings catalog",
            "App protection for phones",
        ),
    ),
    "devices": Topic("Devices", "devices", ("Operating systems", "Managed devices"), ("Last check-in",)),
    "teams_groups": Topic("Teams and groups", "groups", ("Settings", "Teams and groups")),
    "sharepoint": Topic("SharePoint sites", "sharepoint", ("All sites",)),
}


def _topic_options() -> tuple:
    return tuple((key, t.title) for key, t in TOPICS.items())


def _documented(section, limit: int, drop: tuple[str, ...] = ()) -> dict:
    """One of a report's tables as documentation: without the flags and the columns that say what to do."""
    keep = [i for i, c in enumerate(section.columns) if c not in TODO_COLUMNS and c not in drop]
    return {
        "section": section,
        "columns": [section.columns[i] for i in keep],
        "rows": [[row[i] for i in keep] for row in section.rows[:limit]],
        "flags": [],
        "more": max(0, len(section.rows) - limit),
    }


def b_doc_topic(ctx: Context, s: dict) -> dict:
    topic = TOPICS.get(str(s.get("topic") or ""))
    if topic is None:
        return {"empty": "Choose what this section documents."}
    if not ctx.opens(topic.report):
        return {"empty": "Left out: you can't open this report for this client."}
    report = ctx.report(topic.report)
    if report.unavailable:
        return {"empty": report.unavailable}
    by_title = {section.title: section for section in report.sections}
    limit = int(s.get("max_rows") or 50)
    sections = [_documented(by_title[t], limit, topic.drop) for t in topic.sections if t in by_title]
    if not sections:
        return {"empty": f"Nothing to document from {report.title} yet."}
    return {"report": report, "title": topic.title, "sections": sections, "figures": False, "tiles": []}


def b_evidence(ctx: Context, s: dict) -> dict:
    pack = ctx.evidence
    answers = pack.answers[: int(s.get("max") or 40)]
    if not answers:
        return {"empty": "No questionnaire answers yet."}
    return {"answers": answers, "more": max(0, len(pack.answers) - len(answers))}


# A design with any of these is a quarterly review: its figures and changes are since the quarter began.
QUARTER_BLOCKS = ("quarter_trend", "quarter_fixed")


def b_quarter_trend(ctx: Context, s: dict) -> dict:
    q = ctx.quarter
    if all(m.found is None and m.score is None for m in q.months):
        return {"empty": "Nothing has been collected for this client yet."}
    return {"quarter": q, "chart": q.chart, "currency": q.currency}


def b_quarter_fixed(ctx: Context, s: dict) -> dict:
    q = ctx.quarter
    if not q.fixed:
        return {"empty": f"Nothing was fixed from {q.label}."}
    limit = int(s.get("max") or 10)
    return {
        "quarter": q,
        "groups": q.fixed[:limit],
        "more": sum(len(g.subjects) for g in q.fixed[limit:]),
        "subjects": int(s.get("subjects") or 0),
    }


def b_projects(ctx: Context, s: dict) -> dict:
    a = ctx.quarter.projects
    recs = [r for r in a.projects if r.status != "declined" or s.get("declined")]
    if not recs and not a.quick_fixes:
        return {"empty": "No projects to propose: nothing failing calls for one."}
    return {
        "projects": recs,
        "quick_fixes": a.quick_fixes[: int(s.get("quick") or 0)],
        "quick_count": len(a.quick_fixes),
    }


def b_licence_spend(ctx: Context, s: dict) -> dict:
    q = ctx.quarter
    if not q.spend:
        return {"empty": "No paid licences in the data yet."}
    priced = [ln for ln in q.spend if ln.monthly_price is not None]
    if not priced:
        return {"empty": "No licence prices have been entered yet (Client settings → Licence prices)."}
    return {"quarter": q, "lines": q.spend, "currency": q.currency, "waste": bool(s.get("waste", True))}


def b_upcoming(ctx: Context, s: dict) -> dict:
    items = ctx.quarter.upcoming
    if not items:
        return {"empty": "Nothing is known to fall due in the next 90 days."}
    limit = int(s.get("max") or 10)
    return {"rows": items[:limit], "more": max(0, len(items) - limit)}


def b_heading(ctx: Context, s: dict) -> dict:
    return {"intro": ctx.fill(str(s.get("intro") or ""))}


def b_text(ctx: Context, s: dict) -> dict:
    text = ctx.fill(str(s.get("text") or ""))
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return {"paragraphs": paragraphs} if paragraphs else {"empty": "Write the text in the panel on the right."}


def b_page_break(ctx: Context, s: dict) -> dict:
    return {}


def b_contact(ctx: Context, s: dict) -> dict:
    b = ctx.brand
    return {
        "name": b.display_name if b else "",
        "contact": b.contact if b else "",
        "text": ctx.fill(str(s.get("text") or "")),
    }


def b_about(ctx: Context, s: dict) -> dict:
    fresh = [(f.title, f.finished_at) for f in ctx.review.freshness if not f.stale]
    stale = [f for f in ctx.review.freshness if f.stale]
    partial = [f for f in ctx.review.freshness if f.partial]
    return {"fresh": fresh, "stale": stale, "partial": partial, "quarter_since": ctx.since if ctx.by_quarter else ""}


WIDGETS: dict[str, Widget] = {
    w.key: w
    for w in (
        Widget(
            "verdict",
            "Status verdict",
            "One line on how the client is doing, coloured by its worst finding.",
            "Summary",
            (),
            b_verdict,
        ),
        Widget(
            "summary_text",
            "Plain-English summary",
            "A few sentences on what was checked, what changed and what it costs, written from the data.",
            "Summary",
            (_heading("Summary"),),
            b_summary_text,
            halfable=False,
        ),
        Widget(
            "commentary",
            "This month's commentary",
            "What the technical lead wrote for the month under Reviews. Left out until something is written.",
            "Summary",
            (_heading("From your account team"),),
            b_commentary,
            halfable=False,
        ),
        Widget(
            "kpis",
            "Key figures",
            "Headline numbers with their change since last month.",
            "Summary",
            (
                _heading("Key figures"),
                Field("keys", "Figures", "multiselect", [k for k, _ in KPI_OPTIONS], KPI_OPTIONS),
                Field("columns", "Per row", "number", 3, min=2, max=4),
            ),
            b_kpis,
            halfable=False,
        ),
        Widget(
            "breakdown",
            "Checks by severity",
            "A bar of the failing checks by severity, with the totals.",
            "Summary",
            (_heading(""),),
            b_breakdown,
        ),
        Widget(
            "peers",
            "Compared with other clients",
            "This client's grade and key figures beside the usual range of your other clients. No other client is "
            f"named, and a figure needs {benchmark.MIN_OTHERS} other clients that have it.",
            "Summary",
            (_heading("How you compare"),),
            b_peers,
            halfable=False,
        ),
        Widget(
            "secure_score",
            "Secure Score trend",
            "Microsoft Secure Score over time, as a chart.",
            "Summary",
            (
                _heading("Microsoft Secure Score"),
                Field("intro", "Explain what Secure Score is", "checkbox", True),
            ),
            b_secure_score,
        ),
        Widget(
            "actions",
            "Recommended next steps",
            "What the client is asked to decide first, as the monthly review words it: the account "
            "team's list for the month when there is one, else the worst failing checks.",
            "Summary",
            (
                _heading("What we recommend next"),
                Field("max", "At most", "number", 5, min=1, max=10),
                Field(
                    "source",
                    "Take them from",
                    "select",
                    "auto",
                    (("auto", "The month-end list, else the checks"), ("checks", "The failing checks only")),
                ),
            ),
            b_actions,
        ),
        Widget(
            "findings",
            "Failing checks",
            "Each failing check with what to do and the accounts or settings affected.",
            "Checks",
            (
                _heading("What needs attention"),
                Field("severities", "Severities", "multiselect", ["critical", "high"], SEVERITIES),
                Field("max_checks", "At most", "number", 10, min=1, max=50),
                Field(
                    "max_rows",
                    "Affected items per check",
                    "number",
                    5,
                    min=0,
                    max=25,
                    help="0 shows only how many are affected.",
                ),
                Field("style", "Style", "select", "detailed", (("detailed", "Detailed"), ("compact", "Compact list"))),
            ),
            b_findings,
            halfable=False,
        ),
        Widget(
            "passing",
            "Checks that pass",
            "A tick list of everything in good shape.",
            "Checks",
            (_heading("In good shape"),),
            b_passing,
        ),
        Widget(
            "accepted",
            "Accepted risks",
            "Exceptions that were reviewed and agreed, with who accepted them.",
            "Checks",
            (_heading("Accepted risks"),),
            b_accepted,
            halfable=False,
        ),
        Widget(
            "unavailable",
            "Checks not run",
            "Checks that need data or a licence the tenant doesn't have.",
            "Checks",
            (_heading("Not checked"),),
            b_unavailable,
        ),
        Widget(
            "changes",
            "What changed",
            "Findings fixed and new since last month, and changes in Microsoft 365.",
            "Checks",
            (
                _heading("What changed"),
                Field("findings", "Findings fixed and new", "checkbox", True),
                Field("tenant", "Changes in Microsoft 365", "checkbox", True),
                Field("max", "Items per list", "number", 15, min=3, max=50),
            ),
            b_changes,
            halfable=False,
        ),
        Widget(
            "quarter_trend",
            "Three-month trend",
            "Secure Score at the end of each of the last three months, and findings found and fixed in each.",
            "Summary",
            (_heading("The last three months"),),
            b_quarter_trend,
            halfable=False,
        ),
        Widget(
            "quarter_fixed",
            "Fixed this quarter",
            "Everything fixed in the last three months, grouped by check.",
            "Checks",
            (
                _heading("What was fixed"),
                Field("max", "Checks at most", "number", 10, min=1, max=50),
                Field(
                    "subjects",
                    "Name the accounts or items up to",
                    "number",
                    3,
                    min=0,
                    max=10,
                    help="0 shows only how many.",
                ),
            ),
            b_quarter_fixed,
            halfable=False,
        ),
        Widget(
            "projects",
            "Projects",
            "The projects worth doing, with where each one stands, and the quick fixes.",
            "Checks",
            (
                _heading("Projects"),
                Field("declined", "Include declined projects", "checkbox", False),
                Field("quick", "Quick fixes to list", "number", 5, min=0, max=25, help="0 shows only how many."),
            ),
            b_projects,
            halfable=False,
        ),
        Widget(
            "licences",
            "Licences",
            "Paid licences: bought, assigned, unassigned and what is wasted.",
            "Licences and data",
            (
                _heading("Licences"),
                Field("waste", "Call out the monthly waste", "checkbox", True),
            ),
            b_licences,
            halfable=False,
        ),
        Widget(
            "licence_spend",
            "Licence spend",
            "What the paid licences cost a month and a year, and what part of it is wasted.",
            "Licences and data",
            (
                _heading("Licence spend"),
                Field("waste", "Show the waste column", "checkbox", True),
            ),
            b_licence_spend,
            halfable=False,
        ),
        Widget(
            "upcoming",
            "Coming up",
            "Renewals, expiring credentials, filling mailboxes and risk reviews due in the next 90 days.",
            "Licences and data",
            (
                _heading("Coming up"),
                Field("max", "At most", "number", 10, min=1, max=50),
            ),
            b_upcoming,
            halfable=False,
        ),
        Widget(
            "data_table",
            "Table from a detail report",
            "The first rows of any detail report, with its headline figures.",
            "Licences and data",
            (
                _heading(""),
                Field("report", "Report", "select", "", _report_options),
                Field("max_tables", "Tables", "number", 1, min=1, max=5, help="How many of the report's tables."),
                Field("max_rows", "Rows per table", "number", 20, min=3, max=100),
                Field("figures", "Show the headline figures", "checkbox", True),
            ),
            b_data_table,
            halfable=False,
        ),
        Widget(
            "doc_topic",
            "Documentation section",
            "How one part of the client's Microsoft 365 is set up, from the detail report that reads it, without "
            "its to-do lists.",
            "Licences and data",
            (
                _heading(""),
                Field("topic", "What it documents", "select", "domains", _topic_options),
                Field("max_rows", "Rows per table", "number", 50, min=3, max=100),
            ),
            b_doc_topic,
            halfable=False,
        ),
        Widget(
            "evidence",
            "Insurance questionnaire answers",
            "The questions cyber insurers ask, answered from the data.",
            "Licences and data",
            (
                _heading("Questionnaire answers"),
                Field("max", "At most", "number", 40, min=5, max=60),
            ),
            b_evidence,
            halfable=False,
        ),
        Widget(
            "heading",
            "Heading",
            "A section heading, with an optional line under it.",
            "Text and layout",
            (
                Field("heading", "Heading", "text", "New section"),
                Field("intro", "Line under it", "textarea", "", help=f"Placeholders: {PLACEHOLDERS}."),
            ),
            b_heading,
            halfable=False,
        ),
        Widget(
            "text",
            "Text",
            "Paragraphs of your own words. A blank line starts a new paragraph.",
            "Text and layout",
            (
                _heading(""),
                Field("text", "Text", "textarea", "", help=f"Placeholders: {PLACEHOLDERS}."),
            ),
            b_text,
        ),
        Widget(
            "contact",
            "Contact card",
            "Who to call: the MSP's name and contact line from Branding.",
            "Text and layout",
            (
                _heading("Questions?"),
                Field(
                    "text",
                    "Text",
                    "textarea",
                    "Reply to this report or call us, and we'll take it from there.",
                    help=f"Placeholders: {PLACEHOLDERS}.",
                ),
            ),
            b_contact,
        ),
        Widget(
            "page_break",
            "Page break",
            "Starts a new page in the PDF.",
            "Text and layout",
            (),
            b_page_break,
            halfable=False,
        ),
        Widget(
            "about",
            "About this report",
            "How and when the data was read, in the small print.",
            "Text and layout",
            (),
            b_about,
            halfable=False,
        ),
    )
}
GROUPS = ("Summary", "Checks", "Licences and data", "Text and layout")


def palette(hide: frozenset[str] = frozenset()) -> list[dict]:
    """The widgets for the editor, by group, with their fields as plain data. Reports in ``hide``
    (``data_reports.hidden()``: an add-on's while it's off) aren't offered, though a design that has one keeps
    it (the table says it isn't there)."""
    out = []
    for group in GROUPS:
        items = []
        for w in WIDGETS.values():
            if w.group != group:
                continue
            fields = [
                {
                    "key": f.key,
                    "label": f.label,
                    "type": f.type,
                    "default": f.default,
                    "min": f.min,
                    "max": f.max,
                    "help": f.help,
                    "options": [list(o) for o in f.choices() if not (f.options is _report_options and o[0] in hide)],
                }
                for f in w.fields
            ]
            items.append(
                {"key": w.key, "title": w.title, "description": w.description, "halfable": w.halfable, "fields": fields}
            )
        out.append({"group": group, "widgets": items})
    return out


# -- Validation ---------------------------------------------------------------------------------------


def _clean_value(f: Field, value) -> object:
    if f.type == "checkbox":
        return bool(value) if value is not None else bool(f.default)
    if f.type == "number":
        try:
            n = int(value)
        except (TypeError, ValueError):
            n = int(f.default or f.min)
        return max(f.min, min(f.max, n))
    if f.type == "select":
        keys = [str(v) for v, _ in f.choices()]
        return str(value) if str(value) in keys else (f.default if f.default in keys else (keys[0] if keys else ""))
    if f.type == "multiselect":
        keys = [str(v) for v, _ in f.choices()]
        chosen = value if isinstance(value, list) else []
        return [k for k in keys if k in {str(v) for v in chosen}]
    limit = LONG_TEXT_MAX if f.type == "textarea" else TEXT_MAX
    return str(value if value is not None else (f.default or "")).replace("\r\n", "\n").strip()[:limit]


def clean_block(raw: dict, n: int) -> Block | None:
    """A block as the editor sent it, with unknown kinds dropped and every setting coerced to its field."""
    if not isinstance(raw, dict):
        return None
    widget = WIDGETS.get(str(raw.get("kind") or ""))
    if widget is None:
        return None
    given = raw.get("settings") if isinstance(raw.get("settings"), dict) else {}
    settings = {f.key: _clean_value(f, given.get(f.key, f.default)) for f in widget.fields}
    width = str(raw.get("width") or "full")
    if width not in WIDTHS or not widget.halfable:
        width = "full"
    ident = re.sub(r"[^a-z0-9]", "", str(raw.get("id") or "").lower())[:12] or f"k{n}"
    return Block(widget.key, settings, width, ident)


def clean(document: dict) -> dict:
    """The stored shape of a design document: {"settings": {...}, "blocks": [...]}. Never raises on bad input."""
    if not isinstance(document, dict):
        document = {}
    raw_settings = document.get("settings") if isinstance(document.get("settings"), dict) else {}
    settings = {
        "title": str(raw_settings.get("title") or "").strip()[:120],
        "subtitle": str(raw_settings.get("subtitle") or "").strip()[:TEXT_MAX],
        "cover": raw_settings.get("cover") if raw_settings.get("cover") in COVERS else "full",
        "cover_verdict": bool(raw_settings.get("cover_verdict", True)),
        "contents": bool(raw_settings.get("contents", True)),
        # Setup notes written for the MSP ("Microsoft is hiding people's names... sign in as a Global Admin")
        # go in the client's copy only when this is on; the portal and the previews always show them.
        "notes": bool(raw_settings.get("notes", False)),
    }
    blocks, seen = [], set()
    raw_blocks = document.get("blocks") if isinstance(document.get("blocks"), list) else []
    for n, raw in enumerate(raw_blocks[:MAX_BLOCKS], start=1):
        block = clean_block(raw, n)
        if block is None:
            continue
        while block.id in seen:
            block.id += "x"
        seen.add(block.id)
        blocks.append(block)
    return {
        "settings": settings,
        "blocks": [{"id": b.id, "kind": b.kind, "width": b.width, "settings": b.settings} for b in blocks],
    }


# -- Storage --------------------------------------------------------------------------------------------


def key_of(design_id: int) -> str:
    return f"design:{design_id}"


def id_of(key: str) -> int | None:
    """The design ID in a report key ("design:12"), or None for any other key."""
    m = re.fullmatch(r"design:(\d+)", key or "")
    return int(m.group(1)) if m else None


def get(conn, design_id: int):
    return conn.execute("SELECT * FROM report_designs WHERE id = ?", (design_id,)).fetchone()


def detail_reports(row) -> set[str]:
    """The detail reports a design's tables and documentation sections show, by report key."""
    out = set()
    for b in document(row)["blocks"]:
        if b["kind"] == "data_table":
            out.add(b["settings"].get("report") or "")
        elif b["kind"] == "doc_topic" and (topic := TOPICS.get(b["settings"].get("topic") or "")):
            out.add(topic.report)
    return out - {""}


def list_designs(conn) -> list:
    return conn.execute("SELECT * FROM report_designs ORDER BY name COLLATE NOCASE, id").fetchall()


def apart(rows) -> dict[int, str]:
    """What to put after a design's name where another one has the same name, so people can tell which is which: the
    day it was made, with the time when both were made that day."""
    names = Counter(r["name"].strip().casefold() for r in rows)
    days = Counter((r["name"].strip().casefold(), day(r["created_at"])) for r in rows)
    out = {}
    for r in rows:
        name, made = r["name"].strip().casefold(), day(r["created_at"])
        if names[name] > 1:
            out[r["id"]] = f"made {when(r['created_at']) if days[name, made] > 1 else made}"
    return out


def free_name(conn, name: str) -> str:
    """``name``, or with the next number after it when a design has that name already ("Executive summary 2")."""
    taken = {r["name"].strip().casefold() for r in list_designs(conn)}
    names = (name, *(f"{name} {n}" for n in range(2, len(taken) + 3)))
    return next(n for n in names if n.casefold() not in taken)


def document(row) -> dict:
    """The design row's document, cleaned (so an older stored shape still renders)."""
    try:
        settings = json.loads(row["settings"] or "{}")
        blocks = json.loads(row["blocks"] or "[]")
    except ValueError:
        settings, blocks = {}, []
    return clean({"settings": settings, "blocks": blocks})


def create(conn, name: str, user: str, document: dict | None = None, description: str = "") -> int:
    doc = clean(document or {})
    cur = conn.execute(
        "INSERT INTO report_designs (name, description, settings, blocks, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            name.strip()[:100] or "Untitled report",
            description.strip()[:TEXT_MAX],
            json.dumps(doc["settings"]),
            json.dumps(doc["blocks"]),
            user,
            utcnow(),
        ),
    )
    return cur.lastrowid


def save(conn, design_id: int, document: dict, name: str | None = None, description: str | None = None) -> dict:
    doc = clean(document)
    conn.execute(
        "UPDATE report_designs SET settings = ?, blocks = ?, name = COALESCE(?, name),"
        " description = COALESCE(?, description), updated_at = ? WHERE id = ?",
        (
            json.dumps(doc["settings"]),
            json.dumps(doc["blocks"]),
            name.strip()[:100] or None if name is not None else None,
            description.strip()[:TEXT_MAX] if description is not None else None,
            utcnow(),
            design_id,
        ),
    )
    return doc


def remove(conn, design_id: int) -> list[str]:
    """Remove the design, and its key from every plan and schedule that sent it. Returns the names of the
    plans it was the only report on: they have nothing to send until someone chooses another."""
    key = key_of(design_id)
    emptied = []
    for table in ("report_plans", "email_schedules"):
        for row in conn.execute(f"SELECT * FROM {table} WHERE reports LIKE ?", (f'%"{key}"%',)).fetchall():
            try:
                keys = [k for k in json.loads(row["reports"] or "[]") if k != key]
            except ValueError:
                continue
            conn.execute(f"UPDATE {table} SET reports = ? WHERE id = ?", (json.dumps(keys), row["id"]))
            if table == "report_plans" and not keys:
                emptied.append(row["name"])
    # What reviewers left out of it goes too: SQLite gives the next design this id again, and the items would
    # leave its blocks out of those clients' copies.
    conn.execute(
        "DELETE FROM report_hidden WHERE item LIKE ? OR item = ?", (block_item(design_id, "%"), f"notes:{design_id}")
    )
    conn.execute("DELETE FROM report_designs WHERE id = ?", (design_id,))
    return emptied


def usage(conn) -> dict[int, int]:
    """How many report plans and schedules send each design."""
    counts: dict[int, int] = {}
    for table in ("report_plans", "email_schedules"):
        for row in conn.execute(f"SELECT reports FROM {table} WHERE reports LIKE '%\"design:%'"):
            try:
                keys = json.loads(row["reports"] or "[]")
            except ValueError:
                continue
            for k in keys:
                if (did := id_of(k)) is not None:
                    counts[did] = counts.get(did, 0) + 1
    return counts


def sent_to(conn, tenant_id: int) -> dict[int, list[str]]:
    """Which of one client's email schedules send each design, as a label per schedule ("Monthly email",
    "Report plan" for the schedule a report plan gave the client, "(paused)" when it's off), for the
    client's Custom reports page."""
    out: dict[int, list[str]] = {}
    rows = conn.execute(
        "SELECT reports, frequency, plan_id, enabled FROM email_schedules"
        " WHERE tenant_id = ? AND reports LIKE '%\"design:%' ORDER BY id",
        (tenant_id,),
    )
    for row in rows:
        try:
            keys = json.loads(row["reports"] or "[]")
        except ValueError:
            continue
        label = "Report plan" if row["plan_id"] else f"{row['frequency'].capitalize()} email"
        if not row["enabled"]:
            label += " (paused)"
        for k in keys:
            if (did := id_of(k)) is not None:
                out.setdefault(did, []).append(label)
    return out


# -- Starting points -----------------------------------------------------------------------------------


def _b(kind: str, width: str = "full", **settings) -> dict:
    return {"kind": kind, "width": width, "settings": settings}


STARTERS: dict[str, tuple[str, str, dict]] = {
    "blank": ("Blank", "Start from nothing and add blocks.", {"settings": {}, "blocks": []}),
    "executive": (
        "Executive summary",
        "A short read for a business owner: verdict, figures, next steps and who to call.",
        {
            "settings": {"title": "Microsoft 365 executive summary", "subtitle": "{month}", "cover": "compact"},
            "blocks": [
                _b("summary_text"),
                _b("kpis", keys=["secure_score.pct", "mfa.registered_pct", "stale", "waste"], columns=4),
                _b("actions", max=3),
                _b("breakdown", "half", heading="Checks by severity"),
                _b("contact", "half"),
                _b("about"),
            ],
        },
    ),
    "full": (
        "Full security review",
        "Everything the monthly review has, block by block, to rearrange.",
        {
            "settings": {"title": "Security and licensing review", "subtitle": "{month}"},
            "blocks": [
                _b("summary_text"),
                _b("kpis"),
                _b("breakdown", heading=""),
                _b("actions"),
                _b("changes"),
                _b("secure_score"),
                _b("findings", heading="Fix first"),
                _b("findings", heading="Also worth fixing", severities=["medium", "low"], max_rows=0, style="compact"),
                _b("licences"),
                _b("passing"),
                _b("accepted"),
                _b("unavailable"),
                _b("about"),
            ],
        },
    ),
    "quarterly": (
        "Quarterly review",
        "Three months in one: the score and findings trend, what was fixed, projects, licence spend and what's next.",
        {
            "settings": {"title": "Quarterly review", "subtitle": "{quarter}"},
            "blocks": [
                _b("summary_text"),
                _b("kpis", keys=["secure_score.pct", "mfa.registered_pct", "stale", "waste"], columns=4),
                _b("quarter_trend"),
                _b("quarter_fixed"),
                _b("projects"),
                _b("licence_spend"),
                _b("upcoming"),
                _b("actions", max=5),
                _b("contact"),
                _b("about"),
            ],
        },
    ),
    "licensing": (
        "Licensing review",
        "Licence spend and waste, with the right-sizing suggestions.",
        {
            "settings": {"title": "Licensing review", "subtitle": "{month}"},
            "blocks": [
                _b("kpis", keys=["users.licensed", "stale", "waste"], columns=3),
                _b("licences"),
                _b("data_table", heading="Where licences could be cheaper", report="licence-rightsizing", max_rows=25),
                _b("data_table", heading="Inactive accounts holding licences", report="inactive", max_rows=25),
                _b("contact"),
                _b("about"),
            ],
        },
    ),
    "documentation": (
        "Client documentation",
        "How the client's Microsoft 365 is set up today: domains, admins, Conditional Access, sign-in, mail, "
        "licences, apps and devices. Send it monthly and the copy in Report history is always current.",
        {
            # How it's set up, not how it's doing: no verdict on the cover.
            "settings": {"title": "Microsoft 365 documentation", "subtitle": "As of {date}", "cover_verdict": False},
            "blocks": [
                _b(
                    "text",
                    heading="About this document",
                    text="How {client}'s Microsoft 365 is set up, read from Microsoft 365 on {date} with read-only "
                    "access. It's rebuilt each time it's sent, so the newest copy is the current one.",
                ),
                *(_b("doc_topic", heading=t.title, topic=key) for key, t in TOPICS.items()),
                _b("contact"),
                _b("about"),
            ],
        },
    ),
}


# -- Rendering ------------------------------------------------------------------------------------------


def block_item(design_id, block_id: str) -> str:
    """The ``report_hidden`` item for one block of one design (``month_end.leave_out``)."""
    return f"block:{design_id}:{block_id}"


def render(ctx: Context, doc: dict, design_id: int | None = None) -> list[list[Rendered]]:
    """Each block built for the tenant, in rows: two half-width blocks side by side make one row. A block the
    month-end reviewer left out of this client's copy isn't built (``left_out``)."""
    rows: list[list[Rendered]] = []
    for raw in doc["blocks"]:
        block = Block(raw["kind"], raw["settings"], raw["width"], raw["id"])
        widget = WIDGETS[block.kind]
        if design_id is not None and block_item(design_id, block.id) in ctx.hidden:
            item = Rendered(block, widget, None, left_out=True)
            rows.append([item])
            continue
        try:
            data = widget.build(ctx, block.settings) or {}
            item = Rendered(block, widget, None if "empty" in data else data, empty=str(data.get("empty") or ""))
        except Exception:  # a widget's own bug never takes the report down (the robustness contract)
            log.exception("Report design block %s failed for tenant %s", block.kind, ctx.tenant["id"])
            item = Rendered(block, widget, None, error=True)
        beside = rows[-1][0] if rows and len(rows[-1]) == 1 else None
        if block.width == "half" and beside and beside.block.width == "half" and not beside.left_out:
            rows[-1].append(item)
        else:
            rows.append([item])
    return rows


def contents(rows: list[list[Rendered]]) -> list[tuple[str, str]]:
    """(anchor, heading) for the cover's contents list: every headed block with something to show."""
    return [(r.anchor, r.heading) for row in rows for r in row if r.heading and r.data is not None and r.anchor]


def context(
    conn,
    tenant,
    row,
    now: datetime | None = None,
    *,
    brand=None,
    month_end: dict | None = None,
    preview: bool = False,
    client_copy: bool = False,
    opens: Callable[[str], bool] | None = None,
    sees: benchmark.Sees | None = None,
) -> dict:
    """Template context for ``reports/design.html``. ``preview`` is the editor's pane (blocks with nothing to
    show are named); ``client_copy`` draws a page exactly as the client's PDF has it (the month-end review's
    preview), where the PDF itself always is one. ``opens`` leaves out tables of detail reports the person
    viewing can't open (``Context.opens``), and ``sees`` a peer comparison that would give away a client they can't
    open (``Context.sees``)."""
    doc = document(row)
    by_quarter = any(b["kind"] in QUARTER_BLOCKS for b in doc["blocks"])
    ctx = Context(conn, tenant, now, brand=brand, month_end=month_end, opens=opens, by_quarter=by_quarter, sees=sees)
    rows = render(ctx, doc, row["id"])
    settings = doc["settings"]
    return {
        "design": row,
        "doc": doc,
        "rows": rows,
        "contents": contents(rows),
        "tenant": tenant,
        "title": ctx.fill(settings["title"]) or row["name"],
        "subtitle": ctx.fill(settings["subtitle"]),
        "cover_style": settings["cover"],
        "cover_verdict": ctx.summary.verdict if settings["cover_verdict"] else None,
        # Said once: with the cover's verdict, else at the top.
        "left_out": "" if settings["cover_verdict"] else ctx.summary.verdict.left_out,
        "show_contents": settings["contents"],
        # Setup notes reach the client's copy when the design includes them and the reviewer didn't leave
        # them out for this client and month.
        "client_notes": settings["notes"] and f"notes:{row['id']}" not in ctx.hidden,
        "client_copy": client_copy,
        "generated_at": ctx.now,
        "preview": preview,
        "report_currency": ctx.review.currency,
        "period_since": ctx.since,
        "fresh": [(f.title, f.finished_at) for f in ctx.review.freshness],
    }
