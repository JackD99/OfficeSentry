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
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from .. import client_portal, grades
from ..db import utcnow
from ..formatting import day, when
from ..severity import PROBLEMS
from . import benchmark, data_reports, design_versions, evidence, monthly_review, quarterly, summary, views

log = logging.getLogger(__name__)

MAX_BLOCKS = 60
TEXT_MAX = 200
LONG_TEXT_MAX = 4000
KEY_MAX = 200  # a part's key, a figure's reference
HIDDEN_MAX = 300  # parts one block may leave out
FIGURES_MAX = 12  # figures in one block, from any reports
TABLES_MAX = 12
FOLDER_MAX = 40
REMOVED_FOR = timedelta(days=30)  # how long a removed report can be put back
WIDTHS = ("full", "half")
# The cover: a page of its own (with the contents), or a header band on the first page for short reports.
COVERS = ("full", "compact")
# Landscape is for wide tables. Its cover is always the band: a page of its own is drawn for a sheet standing up.
PAGES = ("portrait", "landscape")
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
    # text | textarea | number | select | multiselect | checkbox, or one the editor fills from the client previewed:
    # tables (the report's, by title), column (one of theirs) and figures (from any report, "<report key>|<label>")
    type: str
    default: object = None
    options: tuple | Callable[[], tuple] = ()  # (value, label) pairs for select and multiselect
    min: int = 0
    max: int = 100
    help: str = ""
    drawn: bool = True  # False: kept from designs made before another setting took its place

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


@dataclass(frozen=True)
class Part:
    """Something in a block a person can leave out: a figure, the change under it, a table's column. Leaving one out
    never changes another, so what stays still matches the same figure elsewhere."""

    key: str  # what the block's ``hide`` names it by (``part_key``)
    name: str
    group: str
    # A part that a setting lists instead ("keys", the figures shown): the setting and its value there.
    setting: str = ""
    value: str = ""
    shown: bool = True


def part_key(kind: str, *names: str) -> str:
    return f"{kind}:{'|'.join(str(n) for n in names)}"[:KEY_MAX]


@dataclass
class Block:
    kind: str
    settings: dict
    width: str = "full"
    id: str = ""
    hide: tuple[str, ...] = ()  # the parts left out, by key


@dataclass
class Rendered:
    """One block ready for the template: its widget, settings, data (or why there's none)."""

    block: Block
    widget: Widget
    data: dict | None
    empty: str = ""  # nothing to show for this tenant (left out of the report, named in the preview)
    error: bool = False  # the widget broke: the report says so instead of crashing
    left_out: bool = False  # the month-end reviewer left it out of this client's copy (named in the preview)
    parts: list[Part] = field(default_factory=list)  # what the editor offers to leave out, shown or not
    columns: list[str] = field(default_factory=list)  # what it offers to sort by

    def shows(self, kind: str, *names: str) -> bool:
        """Whether the block still has a part, for the template."""
        return part_key(kind, *names) not in self.block.hide

    @property
    def for_editor(self) -> str:
        """The parts as JSON, which the preview carries for the editor's panel (static/designer.js)."""
        parts = [
            {
                "key": p.key,
                "name": p.name,
                "group": p.group,
                "setting": p.setting,
                "value": p.value,
                "shown": p.shown if p.setting else p.key not in self.block.hide,
            }
            for p in self.parts
        ]
        return json.dumps({"parts": parts, "columns": self.columns})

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
        approved: monthly_review.Report | None = None,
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
        # The parts the block being built leaves out (``Block.hide``), for a builder that works on what's left.
        self.hide: tuple[str, ...] = ()
        # Which other clients they can open, for the peer comparison (None: a file made to be sent).
        self.sees = sees
        # The client's approved review, for an email to one whose reviews wait for approval (None: as it is now).
        self.approved = approved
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
            built = self.approved or monthly_review.build(self.conn, self.tenant, self.now, since=since)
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


def _columns(*names: str) -> list[Part]:
    """The columns of a block's own table that can be left out. The first says what each row is, so it stays."""
    return [Part(part_key("col", n), n, "Columns") for n in names]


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
    wanted = s.get("keys") or []
    kpis = [k for k in ctx.review.kpis if k.key in wanted]
    parts = [
        Part(part_key("figure", k.key), k.label, "Figures", "keys", k.key, k.key in wanted) for k in ctx.review.kpis
    ]
    parts += [Part(part_key("change", k.key), k.label, "Change since last month") for k in kpis if k.delta is not None]
    parts += [Part(part_key("bar", k.key), k.label, "Bar under the figure") for k in kpis if k.unit == "%"]
    parts += [Part(part_key("note", k.key), k.label, "Note under the figure") for k in kpis if k.shown_note]
    if not kpis:
        return {"empty": "No key figures chosen.", "parts": parts}
    return {
        "kpis": kpis,
        "columns": min(int(s.get("columns") or 3), len(kpis)),
        "since": ctx.since,
        "currency": ctx.review.currency,
        "parts": parts,
    }


def b_report_figures(ctx: Context, s: dict) -> dict:
    """Headline figures picked from any detail reports, each exactly as its report has it."""
    shown, missing, parts = [], [], []
    for ref in s.get("figures") or []:
        key, _, label = ref.partition("|")
        title = data_reports.REPORTS[key][0] if key in data_reports.REPORTS else key
        name = f"{label} ({title})"
        if key not in data_reports.REPORTS or not ctx.opens(key):
            missing.append(f"{name}: you can't open this report here")
            continue
        report = ctx.report(key)
        tile = next((t for t in _tiles(report) if t.label == label), None)
        if tile is None:
            missing.append(f"{name}: {report.unavailable or 'its report has no such figure here'}")
            continue
        shown.append({"ref": ref, "tile": tile, "report": title})
        parts.append(Part(part_key("figure", ref), label, "Figures", "figures", ref))
    parts += [
        Part(part_key("note", f["ref"]), f["tile"].label, "Note under the figure") for f in shown if f["tile"].foot
    ]
    parts += [Part(part_key("source", f["ref"]), f["tile"].label, "Report it comes from") for f in shown]
    if not shown:
        why = f"{'. '.join(missing)}." if missing else "Choose a report in the block's settings, then its figures."
        return {"empty": why, "parts": parts}
    return {
        "figures": shown,
        "columns": min(int(s.get("columns") or 3), len(shown)),
        "missing": missing,
        "parts": parts,
    }


def _tiles(report) -> list:
    return [*(report.tiles or []), *(report.highlights or [])]


def figures_of(ctx: Context, key: str) -> list[tuple[str, str]]:
    """The headline figures of a report for one client, as (label, value), for the editor to pick from."""
    report = ctx.report(key)
    out: dict[str, str] = {}
    for t in _tiles(report) if not report.unavailable else []:
        out.setdefault(t.label, str(t.value))
    return list(out.items())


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
        "parts": [Part(part_key("note"), "Note under the total", "Details")] if note else [],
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
    parts = [Part(part_key("row", f.measure.label), f.measure.label, "Figures") for f in found.figures]
    kept = [f for f in found.figures if part_key("row", f.measure.label) not in ctx.hide]
    if not kept:
        return {"empty": "Every figure is left out.", "parts": parts}
    return {
        "benchmark": found,
        "figures": kept,
        "currency": ctx.review.currency,
        "parts": [*parts, *_columns("Usual range", "Median", "Standing")],
    }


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
        "parts": [
            Part(part_key("category"), "Area", "Each check"),
            Part(part_key("todo"), "What to do", "Each check"),
            *(_columns("Detail", "Severity") if s.get("style") != "compact" and s.get("max_rows") else []),
        ],
    }


def b_passing(ctx: Context, s: dict) -> dict:
    return {"results": ctx.review.passing} if ctx.review.passing else {"empty": "No check passes yet."}


def b_accepted(ctx: Context, s: dict) -> dict:
    if not ctx.review.accepted:
        return {"empty": "No accepted risks."}
    return {"accepted": ctx.review.accepted, "parts": _columns("Account or item", "Accepted by", "Reason")}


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
        "licences": lic,
        "stale_available": lic.stale_available and lic.users_known,
        "users_known": lic.users_known,
        "currency": ctx.review.currency,
        "parts": _columns("Purchased", "Assigned", "Unassigned", "Disabled users", "Inactive users", "Waste / month"),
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
    limit, only, sort = int(s.get("max_rows") or 20), s.get("only") == "flagged", str(s.get("sort") or "")
    titles = s.get("tables") or [section.title for section in report.sections[: int(s.get("max_tables") or 1)]]
    chosen = [section for section in report.sections if section.title in titles]
    slugs = dict(zip([x.title for x in report.sections], views.table_slugs(report), strict=True))
    parts = [
        Part(part_key("table", x.title), x.title, "Tables", "tables", x.title, x in chosen) for x in report.sections
    ]
    tiles = _tiles(report) if s.get("figures", True) else []
    parts += [Part(part_key("tile", t.label), t.label, "Headline figures") for t in tiles]
    for x in chosen:
        parts += _table_parts(x, x.columns, f"Columns of {x.title}" if len(chosen) > 1 else "Columns")
        parts.append(Part(part_key("count", x.title), x.title, "Row count beside the title"))
    columns = list(dict.fromkeys(c for x in chosen for c in x.columns))
    if not chosen:
        return {"empty": "This report has none of the chosen tables here.", "parts": parts}
    return {
        "report": report,
        "sections": [
            _shown(x, limit, ctx.hide, only, sort, s.get("order") == "desc", slugs[x.title] if s.get("chart") else "")
            for x in chosen
        ],
        "figures": True,
        "tiles": [t for t in tiles if part_key("tile", t.label) not in ctx.hide],
        "parts": parts,
        "columns": columns,
    }


def _table_parts(section, columns: list[str], group: str) -> list[Part]:
    """A table's columns but its first, which says what each row is, and its flags when any row has one."""
    names = list(dict.fromkeys(columns[1:]))
    parts = [Part(part_key("col", section.title, c), c, group) for c in names]
    if any(section.flags):
        parts.append(Part(part_key("flag", section.title), section.flag_name or "Flag", group))
    return parts


def _sorted(section, rows: list[int], column: str, descending: bool) -> list[int]:
    """The rows by one column, as the report's own page sorts them: blanks last either way."""
    if column not in section.columns:
        return rows
    at = section.columns.index(column)
    keyed = [(views.sort_key(section.rows[i][at]), i) for i in rows]
    # Numbers and words in one column can't be compared: the numbers go together, then the words.
    filled = sorted(
        ((isinstance(k, str), k, i) for k, i in keyed if k is not None), key=lambda x: x[:2], reverse=descending
    )
    return [x[2] for x in filled] + [i for k, i in keyed if k is None]


def _shown(section, limit: int, hide=(), only_flagged=False, sort="", descending=False, chart_as: str = "") -> dict:
    """One of a report's tables as a block draws it: its first ``limit`` rows, less the columns left out, and how many
    more there are. ``chart_as`` is the table's slug when its chart is wanted, drawn from the same rows."""
    flags = section.flags or []
    rows = [i for i in range(len(section.rows)) if not only_flagged or (i < len(flags) and flags[i])]
    rows = _sorted(section, rows, sort, descending)
    keep = [i for i, c in enumerate(section.columns) if i == 0 or part_key("col", section.title, c) not in hide]
    flagged = bool(flags) and part_key("flag", section.title) not in hide
    if chart_as and section.chart:  # a chart would say what a column left out says
        drawn = {section.chart.by, section.chart.total, *section.chart.series} & {*section.columns, views.FLAG}
        left = {section.columns[i] for i in keep} | ({views.FLAG} if flagged else set())
        chart_as = chart_as if drawn <= left else ""
    return {
        "section": section,
        "columns": [section.columns[i] for i in keep],
        "rows": [[section.rows[i][c] for c in keep] for i in rows[:limit]],
        "flags": [flags[i] if i < len(flags) else None for i in rows[:limit]] if flagged else [],
        "more": max(0, len(rows) - limit),
        # Said when it isn't every row, so the count beside the title is never taken for the report's own.
        "of": len(section.rows) if only_flagged else 0,
        "total": len(rows),
        "figure": views.chart(section, chart_as, rows) if chart_as and section.chart and rows else "",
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


def _describes(section, drop: tuple[str, ...]) -> list[str]:
    return [c for c in section.columns if c not in TODO_COLUMNS and c not in drop]


def _documented(section, limit: int, drop: tuple[str, ...] = (), hide=()) -> dict:
    """One of a report's tables as documentation: without the flags and the columns that say what to do."""
    says = _describes(section, drop)
    says = [c for c in says if c == says[0] or part_key("col", section.title, c) not in hide]
    keep = [i for i, c in enumerate(section.columns) if c in says]
    return {
        "section": section,
        "columns": [section.columns[i] for i in keep],
        "rows": [[row[i] for i in keep] for row in section.rows[:limit]],
        "flags": [],
        "more": max(0, len(section.rows) - limit),
        "of": 0,
        "total": len(section.rows),
        "figure": "",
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
    found = [by_title[t] for t in topic.sections if t in by_title]
    if not found:
        return {"empty": f"Nothing to document from {report.title} yet."}
    kept = [x for x in found if part_key("table", x.title) not in ctx.hide]
    parts = [Part(part_key("table", x.title), x.title, "Tables") for x in found]
    for x in kept:
        columns = [Part(part_key("col", x.title, c), c, "") for c in _describes(x, topic.drop)[1:]]
        parts += [replace(p, group=f"Columns of {x.title}" if len(kept) > 1 else "Columns") for p in columns]
        parts.append(Part(part_key("count", x.title), x.title, "Row count beside the title"))
    if not kept:
        return {"empty": "Every table is left out.", "parts": parts}
    sections = [_documented(x, limit, topic.drop, ctx.hide) for x in kept]
    return {
        "report": report,
        "title": topic.title,
        "sections": sections,
        "figures": False,
        "tiles": [],
        "parts": parts,
    }


def b_evidence(ctx: Context, s: dict) -> dict:
    pack = ctx.evidence
    answers = pack.answers[: int(s.get("max") or 40)]
    if not answers:
        return {"empty": "No questionnaire answers yet."}
    return {"answers": answers, "more": max(0, len(pack.answers) - len(answers)), "parts": _columns("Why")}


# A design with any of these is a quarterly review: its figures and changes are since the quarter began.
QUARTER_BLOCKS = ("quarter_trend", "quarter_fixed")


def b_quarter_trend(ctx: Context, s: dict) -> dict:
    q = ctx.quarter
    if all(m.found is None and m.score is None for m in q.months):
        return {"empty": "Nothing has been collected for this client yet."}
    parts = _columns("Secure Score", "Found", "Fixed")
    if q.chart:
        parts.append(Part(part_key("chart"), "Findings found and fixed each month", "Chart"))
    return {"quarter": q, "chart": q.chart, "currency": q.currency, "parts": parts}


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
        "parts": [
            Part(part_key("status"), "Status", "Each project"),
            Part(part_key("size"), "Findings and size", "Each project"),
            Part(part_key("pitch"), "Why it's worth doing", "Each project"),
        ],
    }


def b_licence_spend(ctx: Context, s: dict) -> dict:
    q = ctx.quarter
    if not q.spend:
        return {"empty": "No paid licences in the data yet."}
    priced = [ln for ln in q.spend if ln.monthly_price is not None]
    if not priced:
        return {"empty": "No licence prices have been entered yet (Client settings → Licence prices)."}
    parts = [Part(part_key("tile", n), n, "Headline figures") for n in ("Licences a month", "Licences a year")]
    if s.get("waste", True):
        parts.append(Part(part_key("tile", "Wasted a month"), "Wasted a month", "Headline figures"))
    parts += _columns("Purchased", "Assigned", "Each / month", "Cost / month")
    if s.get("waste", True):
        parts += _columns("Waste / month")
    return {
        "quarter": q,
        "lines": q.spend,
        "currency": q.currency,
        "waste": bool(s.get("waste", True)),
        "tiles": [p.name for p in parts if p.key.startswith("tile:") and p.key not in ctx.hide],
        "parts": parts,
    }


def b_upcoming(ctx: Context, s: dict) -> dict:
    items = ctx.quarter.upcoming
    if not items:
        return {"empty": "Nothing is known to fall due in the next 90 days."}
    limit = int(s.get("max") or 10)
    return {"rows": items[:limit], "more": max(0, len(items) - limit), "parts": _columns("Detail")}


def b_heading(ctx: Context, s: dict) -> dict:
    return {"intro": ctx.fill(str(s.get("intro") or ""))}


def b_text(ctx: Context, s: dict) -> dict:
    text = ctx.fill(str(s.get("text") or ""))
    body = formatted(text)
    return {"body": body} if body else {"empty": "Write the text in the block's settings."}


def formatted(text: str) -> list[dict]:
    """Somebody's own words as paragraphs and lists: a line that starts with "- " is an item of a list, and words
    between double asterisks are bold. Each piece is plain text the template escapes, never markup."""
    out: list[dict] = []
    for chunk in re.split(r"\n\s*\n", text):
        new = True  # a blank line always ends what came before
        for line in filter(None, map(str.strip, chunk.split("\n"))):
            item = re.match(r"[-*•]\s+(.+)", line)
            words = [(w, n % 2 == 1) for n, w in enumerate(re.split(r"\*\*(.+?)\*\*", item[1] if item else line)) if w]
            if item and out and out[-1]["list"] and not new:
                out[-1]["lines"].append(words)
            elif item or new or out[-1]["list"]:
                out.append({"list": bool(item), "lines": [words]})
            else:
                out[-1]["lines"][0] += [(" ", False), *words]
            new = False
    return out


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
    # An approved review is the month's, so what it compares with isn't the start of the quarter.
    since = ctx.since if ctx.by_quarter and ctx.approved is None else ""
    return {"fresh": fresh, "stale": stale, "partial": partial, "quarter_since": since}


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
            "report_figures",
            "Figures from any report",
            "Headline numbers you pick from any of the detail reports, side by side.",
            "Summary",
            (
                _heading("In figures"),
                Field(
                    "figures",
                    "Figures",
                    "figures",
                    [],
                    max=FIGURES_MAX,
                    help=f"Up to {FIGURES_MAX}. Each is the same number its report shows.",
                ),
                Field("columns", "Per row", "number", 3, min=2, max=4),
            ),
            b_report_figures,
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
                Field("tables", "Tables", "tables", []),
                Field("max_tables", "Tables", "number", 1, min=1, max=5, drawn=False),  # until ``tables`` names them
                Field(
                    "only",
                    "Rows",
                    "select",
                    "all",
                    (("all", "All of them"), ("flagged", "Only the ones that need attention")),
                ),
                Field("max_rows", "Rows per table, at most", "number", 20, min=3, max=100),
                Field("sort", "Sort by", "column", "", help="Left alone, rows are in the report's own order."),
                Field(
                    "order", "Order", "select", "asc", (("asc", "Lowest or A first"), ("desc", "Highest or Z first"))
                ),
                Field("figures", "Show the headline figures", "checkbox", True),
                Field("chart", "Show the table's chart, when it has one", "checkbox", False),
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
            "Your own words, with paragraphs, lists and bold.",
            "Text and layout",
            (
                _heading(""),
                Field(
                    "text",
                    "Text",
                    "textarea",
                    "",
                    help="A blank line starts a paragraph, “- ” a list item, and **two stars** make bold. "
                    f"Placeholders: {PLACEHOLDERS}.",
                ),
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


def _offered(f: Field, hide: frozenset[str]) -> list[list]:
    """A field's options for the editor. A list of reports comes with the group each is under in the menus."""
    if f.options is not _report_options and f.type != "figures":
        return [list(o) for o in f.choices()]
    groups = {key: group.title for group in data_reports.grouped() for key, *_ in group.reports}
    return [[key, title, groups.get(key, "More reports")] for key, title in _report_options() if key not in hide]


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
                    "drawn": f.drawn,
                    "options": _offered(f, hide),
                }
                for f in w.fields
            ]
            items.append(
                {"key": w.key, "title": w.title, "description": w.description, "halfable": w.halfable, "fields": fields}
            )
        out.append({"group": group, "widgets": items})
    return out


# -- Validation ---------------------------------------------------------------------------------------


def _strings(value, most: int) -> list[str]:
    """The text in a list as the editor sent it, each once."""
    given = [v[:KEY_MAX] for v in value if isinstance(v, str) and v] if isinstance(value, list) else []
    return list(dict.fromkeys(given))[:most]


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
    if f.type in ("tables", "figures"):
        kept = _strings(value, FIGURES_MAX if f.type == "figures" else TABLES_MAX)
        return [v for v in kept if f.type == "tables" or v.partition("|")[0] in data_reports.REPORTS]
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
    return Block(widget.key, settings, width, ident, tuple(_strings(raw.get("hide"), HIDDEN_MAX)))


def clean(document: dict) -> dict:
    """The stored shape of a design document: {"settings": {...}, "blocks": [...]}. Never raises on bad input."""
    if not isinstance(document, dict):
        document = {}
    raw_settings = document.get("settings") if isinstance(document.get("settings"), dict) else {}
    settings = {
        "title": str(raw_settings.get("title") or "").strip()[:120],
        "subtitle": str(raw_settings.get("subtitle") or "").strip()[:TEXT_MAX],
        "cover": raw_settings.get("cover") if raw_settings.get("cover") in COVERS else "full",
        "page": raw_settings.get("page") if raw_settings.get("page") in PAGES else "portrait",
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
        "blocks": [
            {"id": b.id, "kind": b.kind, "width": b.width, "settings": b.settings}
            | ({"hide": list(b.hide)} if b.hide else {})
            for b in blocks
        ],
    }


# -- Storage --------------------------------------------------------------------------------------------


def key_of(design_id: int) -> str:
    return f"design:{design_id}"


def id_of(key: str) -> int | None:
    """The design ID in a report key ("design:12"), or None for any other key."""
    m = re.fullmatch(r"design:(\d+)", key or "")
    return int(m.group(1)) if m else None


def get(conn, design_id: int):
    """The design, unless it's been removed."""
    return conn.execute("SELECT * FROM report_designs WHERE id = ? AND removed_at IS NULL", (design_id,)).fetchone()


def detail_reports(row) -> set[str]:
    """The detail reports a design's tables, figures and documentation sections come from, by report key."""
    out = set()
    for b in document(row)["blocks"]:
        if b["kind"] == "data_table":
            out.add(b["settings"].get("report") or "")
        elif b["kind"] == "report_figures":
            out |= {ref.partition("|")[0] for ref in b["settings"].get("figures") or []}
        elif b["kind"] == "doc_topic" and (topic := TOPICS.get(b["settings"].get("topic") or "")):
            out.add(topic.report)
    return out - {""}


def ever_shown(conn, design_id: int) -> set[str] | None:
    """The detail reports a file of this design may have in it: a file sent earlier keeps what the design showed then,
    so what it once showed counts too (``save``), and so does a design in Removed or deleted since. None for one
    deleted before that was kept: nothing says."""
    row = conn.execute("SELECT * FROM report_designs WHERE id = ?", (design_id,)).fetchone()
    if row is None:
        gone = conn.execute("SELECT showed FROM report_designs_gone WHERE id = ?", (design_id,)).fetchone()
        return set(json.loads(gone["showed"])) if gone else None
    return detail_reports(row) | set(json.loads(row["once_showed"]))


def _next_id(conn) -> int:
    """An id no design has had, as far as the files kept of them say: SQLite alone would give a deleted one's again,
    and its files would be taken for the new design's."""
    used = conn.execute("SELECT DISTINCT kind FROM issued_reports WHERE kind LIKE 'design:%'").fetchall()
    ids = "SELECT id FROM report_designs UNION ALL SELECT id FROM report_designs_gone"
    last = conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM ({ids})").fetchone()[0]
    return max(last, *(id_of(r["kind"]) or 0 for r in used), 0) + 1


def list_designs(conn) -> list:
    return conn.execute(
        "SELECT * FROM report_designs WHERE removed_at IS NULL ORDER BY name COLLATE NOCASE, id"
    ).fetchall()


def folders(rows) -> dict[str, int]:
    """The folders designs are in and how many each has, by name. One that empties is gone."""
    counts = Counter(r["folder"] for r in rows if r["folder"])
    return dict(sorted(counts.items(), key=lambda x: x[0].casefold()))


def clean_folder(conn, folder: str) -> str:
    """A folder's name as typed, or as it's already spelled ("board packs" goes in "Board packs")."""
    name = " ".join(folder.split())[:FOLDER_MAX].strip()
    return next((f for f in folders(list_designs(conn)) if f.casefold() == name.casefold()), name)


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


def create(conn, name: str, user: str, document: dict | None = None, description: str = "", folder: str = "") -> int:
    doc = clean(document or {})
    cur = conn.execute(
        "INSERT INTO report_designs (id, name, description, settings, blocks, created_by, created_at, folder)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            _next_id(conn),
            name.strip()[:100] or "Untitled report",
            description.strip()[:TEXT_MAX],
            json.dumps(doc["settings"]),
            json.dumps(doc["blocks"]),
            user,
            utcnow(),
            clean_folder(conn, folder),
        ),
    )
    return cur.lastrowid


def save(
    conn,
    design_id: int,
    document: dict,
    name: str | None = None,
    description: str | None = None,
    user: str | None = None,
    folder: str | None = None,
    apart: bool = False,
) -> dict:
    """Stores the document and keeps it as a version (``design_versions.keep``; ``apart`` as one of its own). Saving
    what's already there changes nothing, not even when it was last changed."""
    doc = clean(document)
    before = conn.execute("SELECT * FROM report_designs WHERE id = ?", (design_id,)).fetchone()
    if before is None:
        return doc
    after = {
        "settings": json.dumps(doc["settings"]),
        "blocks": json.dumps(doc["blocks"]),
        "name": (name or "").strip()[:100] or before["name"],
        "description": before["description"] if description is None else description.strip()[:TEXT_MAX],
        "folder": before["folder"] if folder is None else clean_folder(conn, folder),
    }
    if all(before[k] == v for k, v in after.items()):
        return doc
    showed = json.dumps(sorted(set(json.loads(before["once_showed"])) | detail_reports(before)))
    conn.execute(
        "UPDATE report_designs SET settings = :settings, blocks = :blocks, name = :name, description = :description,"
        " folder = :folder, updated_at = :at, updated_by = :by, revision = revision + 1, once_showed = :showed"
        " WHERE id = :id",
        {**after, "at": utcnow(), "by": user, "showed": showed, "id": design_id},
    )
    design_versions.keep(conn, before, {**after, "id": design_id}, user, apart)
    return doc


def difference(old: dict, new: dict) -> str:
    """What changed from one version's document to the next, in a few words."""
    was, now = ({b["id"]: b for b in d["blocks"]} for d in (old, new))
    title = lambda b: WIDGETS[b["kind"]].title  # noqa: E731
    said = []
    for word, blocks in (
        ("Added", [b for i, b in now.items() if i not in was]),
        ("Removed", [b for i, b in was.items() if i not in now]),
        ("Changed", [b for i, b in now.items() if i in was and was[i] != b]),
    ):
        if blocks:
            names = list(dict.fromkeys(title(b) for b in blocks))
            said.append(f"{word} {', '.join(names[:3])}{f' and {len(names) - 3} more' if len(names) > 3 else ''}")
    if [i for i in was if i in now] != [i for i in now if i in was]:
        said.append("Moved blocks")
    if old["settings"] != new["settings"]:
        said.append("Changed the cover and options")
    return ". ".join(said) or "Changed its name"


def remove(conn, design_id: int, user: str | None = None) -> list[str]:
    """Puts the design in Removed, where it waits ``REMOVED_FOR``, and takes its key from every plan and schedule that
    sent it. Returns the names of the plans it was the only report on: they have nothing to send until someone chooses
    another."""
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
    # What reviewers left out of it goes too: once the design is deleted, SQLite gives the next one this id again,
    # and the items would leave its blocks out of those clients' copies.
    conn.execute(
        "DELETE FROM report_hidden WHERE item LIKE ? OR item = ?", (block_item(design_id, "%"), f"notes:{design_id}")
    )
    conn.execute(
        "UPDATE report_designs SET removed_at = ?, removed_by = ? WHERE id = ? AND removed_at IS NULL",
        (utcnow(), user, design_id),
    )
    return emptied


def removed(conn) -> list:
    """The designs in Removed, the last one first."""
    return conn.execute(
        "SELECT * FROM report_designs WHERE removed_at IS NOT NULL ORDER BY removed_at DESC, id DESC"
    ).fetchall()


def get_removed(conn, design_id: int):
    return conn.execute("SELECT * FROM report_designs WHERE id = ? AND removed_at IS NOT NULL", (design_id,)).fetchone()


def put_back(conn, design_id: int) -> None:
    """Takes a design out of Removed, with its versions. No plan or schedule sends it until somebody ticks it again."""
    conn.execute("UPDATE report_designs SET removed_at = NULL, removed_by = NULL WHERE id = ?", (design_id,))


def erase(conn, design_id: int) -> None:
    """Deletes a design in Removed for good, with its versions. What it showed stays, for the files sent of it."""
    if get_removed(conn, design_id) is None:
        return
    showed = json.dumps(sorted(ever_shown(conn, design_id)))
    conn.execute("INSERT OR REPLACE INTO report_designs_gone (id, showed) VALUES (?, ?)", (design_id, showed))
    conn.execute("DELETE FROM report_design_versions WHERE design_id = ?", (design_id,))
    conn.execute("DELETE FROM report_designs WHERE id = ? AND removed_at IS NOT NULL", (design_id,))


def prune(conn, now: datetime | None = None) -> int:
    """The worker's daily look at Removed: what has waited its time goes."""
    before = ((now or datetime.now(UTC)) - REMOVED_FOR).strftime("%Y-%m-%dT%H:%M:%SZ")
    gone = [r["id"] for r in removed(conn) if r["removed_at"] < before]
    for design_id in gone:
        erase(conn, design_id)
    return len(gone)


# How a block looks in the small picture of a report (``sketch``): its shape and its height, of a page 100 wide.
SHAPES = {
    "kpis": ("boxes", 14),
    "report_figures": ("boxes", 14),
    "breakdown": ("bar", 10),
    "secure_score": ("chart", 20),
    "quarter_trend": ("chart", 24),
    "peers": ("table", 20),
    "licences": ("table", 24),
    "licence_spend": ("table", 24),
    "data_table": ("table", 26),
    "doc_topic": ("table", 24),
    "evidence": ("table", 26),
    "findings": ("table", 26),
    "accepted": ("table", 16),
    "upcoming": ("table", 18),
    "heading": ("title", 7),
    "contact": ("bar", 10),
    "verdict": ("bar", 10),
}
SKETCH_HEIGHT = 128


def sketch(doc: dict) -> list[dict]:
    """The first page of a design as rectangles on a sheet 100 by ``SKETCH_HEIGHT``: where its blocks are and what sort
    of thing each is, for telling reports apart in a list. Drawn from the document alone, whichever client it's for."""
    out = [{"shape": "cover", "x": 0, "y": 0, "w": 100, "h": 20}]
    y, beside = 27, 0  # where the next block starts, and the height of a half-width one with room beside it
    for block in doc["blocks"]:
        if block["kind"] == "page_break":
            break
        shape, height = SHAPES.get(block["kind"], ("lines", 14))
        half = block["width"] == "half"
        if beside and not half:
            y, beside = y + beside + 5, 0
        if y + height > SKETCH_HEIGHT - 4:
            break
        out.append({"shape": shape, "x": 53 if beside else 8, "y": y, "w": 39 if half else 84, "h": height})
        if half and not beside:
            beside = height
        else:
            y, beside = y + max(height, beside) + 5, 0
    return out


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
        block = Block(raw["kind"], raw["settings"], raw["width"], raw["id"], tuple(raw.get("hide") or ()))
        widget = WIDGETS[block.kind]
        if design_id is not None and block_item(design_id, block.id) in ctx.hidden:
            item = Rendered(block, widget, None, left_out=True)
            rows.append([item])
            continue
        try:
            ctx.hide = block.hide
            data = widget.build(ctx, block.settings) or {}
            item = Rendered(
                block,
                widget,
                None if "empty" in data else data,
                empty=str(data.get("empty") or ""),
                parts=data.pop("parts", []),
                columns=data.pop("columns", []) if block.kind == "data_table" else [],
            )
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
    approved: monthly_review.Report | None = None,
) -> dict:
    """Template context for ``reports/design.html``. ``preview`` is the editor's pane (blocks with nothing to
    show are named); ``client_copy`` draws a page exactly as the client's PDF has it (the month-end review's
    preview), where the PDF itself always is one. ``opens`` leaves out tables of detail reports the person
    viewing can't open (``Context.opens``), and ``sees`` a peer comparison that would give away a client they can't
    open (``Context.sees``). ``approved`` is the review to draw it from when the client's waits for approval."""
    doc = document(row)
    by_quarter = any(b["kind"] in QUARTER_BLOCKS for b in doc["blocks"])
    ctx = Context(
        conn,
        tenant,
        now,
        brand=brand,
        month_end=month_end,
        opens=opens,
        by_quarter=by_quarter,
        sees=sees,
        approved=approved,
    )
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
        "cover_style": "compact" if settings["page"] == "landscape" else settings["cover"],
        "landscape": settings["page"] == "landscape",
        "part_key": part_key,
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
