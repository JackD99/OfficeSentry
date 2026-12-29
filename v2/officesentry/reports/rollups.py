"""Cross-tenant rollups: one row per tenant for every report.

A rollup is a list of columns and one ``RollupRow`` per tenant. The page,
CSV and XLSX all come from the same data. ``available()`` lists the monthly
review, the insurance evidence pack and every detail report in
``data_reports.REPORTS``, so a new detail report gets a rollup without any
code here. A detail report's rollup counts the rows of each table and the
rows flagged for review; ``Rollup.total_row()`` adds up the columns where a
sum means something.

``all_rows()`` is the other way to look across tenants: every row of a
detail report's tables from every tenant, with a Tenant column first, as one
``DataReport`` that the normal table views, filters and exports work on.
``check_matrix()`` is every check's result for every tenant.
"""

from __future__ import annotations

import copy
import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import astuple, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from .. import store
from ..checks import PROBLEM_NAMES, RULES, SEVERITY_RANK, RuleResult
from ..collectors.base import UNANSWERED
from ..findings import finding_key, lifecycle_map, standing
from ..snapshot import TenantSnapshot
from ..text import day, plural
from . import borrowed, data_reports, evidence, precomputed, set_aside, views
from .data_reports import DataReport, Section, UserLink
from .identity_reports import Money
from .monthly_review import checks_note, mostly_unchecked, open_counts, rollup_row, setting
from .precomputed import PENDING, Allowance, Rows, stored_rows
from .tables import Table

if TYPE_CHECKING:
    from .kept_rows import Kept

# For a tenant's id, which of its reports the person reading can open (``web.access.opens_on``).
OpensOn = Callable[[int], data_reports.Opens]
SEVERITIES = ("critical", "high", "medium", "low")
# Headline figures that are counted per tenant but mean nothing added up across tenants.
NO_TOTAL = ("score", "points", "countr", "largest", "average", "median", "rate", "share", "%")


@dataclass
class Column:
    key: str
    label: str
    kind: str = "num"  # num | pct | money | sev | status | text
    # up | down: which direction of change is good, when the row has a delta (None: neither, so it's neutral)
    better: str | None = None
    hint: str = ""


@dataclass
class RollupRow:
    tenant: dict
    values: dict = field(default_factory=dict)
    deltas: dict = field(default_factory=dict)
    tones: dict = field(default_factory=dict)  # status column -> ok | warn | bad | info
    note: str = ""  # why the tenant has no data for this report
    pending: bool = False  # the worker is still working its figures out (``precomputed.Allowance``); ``note`` says so
    # column key -> (target, suffix): the tenant's page behind a figure. target is a detail report key,
    # "findings" or "changes"; suffix is the view query and anchor that pick out the rows.
    links: dict = field(default_factory=dict)
    attention: int = 0  # what the default sort uses: higher first
    partly: str = ""  # why its figures may be missing something, when they still show
    # a detail report's worst rows, for the panel beside the comparison (``worst_rows``)
    first: list = field(default_factory=list)
    place: str = ""  # where a detail report belongs in the client's menus (``set_aside.judge``)

    def sort_value(self, column: Column):
        value = self.values.get(column.key)
        if column.kind == "sev":
            counts = value or {}
            return sum(counts.get(s, 0) * 1000 ** (len(SEVERITIES) - i) for i, s in enumerate(SEVERITIES))
        if column.kind == "text":
            number = _number(value) if value not in (None, "") else None
            return number if number is not None else value
        return value


@dataclass
class Rollup:
    key: str
    title: str
    description: str
    columns: list[Column]
    rows: list[RollupRow]
    generated_at: datetime
    currency: str = "GBP"
    tenant_link: str = "tenant"  # which per-tenant page a row links to: tenant | review | evidence | data
    footnote: str = ""
    # Why the table scrolls sideways on a laptop, when it's a matrix too wide to fit (data-scrolls on the page)
    scrolls: str = ""
    # Columns with a figure left out because the person can't open it there: a total would give it away
    closed: frozenset[str] = frozenset()

    @property
    def with_attention(self) -> int:
        return sum(1 for r in self.rows if r.attention)

    @property
    def without_data(self) -> int:
        return sum(1 for r in self.rows if r.note)

    @property
    def pending(self) -> int:
        """How many tenants the worker is still working out, among those ``without_data``."""
        return sum(1 for r in self.rows if r.pending)

    def total_row(self) -> RollupRow | None:
        """Every tenant added up, in the columns where a sum means something: counts, money, severity
        counts, and how many tenants have each control in place. Percentages, scores and other text
        stay blank. None when there's nothing to add up (fewer than two tenants with data)."""
        rows = [r for r in self.rows if not r.note]
        if len(rows) < 2:
            return None
        total = RollupRow({"name": "Total", "tenant_ref": ""})
        for c in self.columns:
            if c.key in self.closed:
                continue
            values = [v for v in (r.values.get(c.key) for r in rows) if v not in (None, "")]
            if not values:
                continue
            if c.kind == "sev":
                total.values[c.key] = {s: sum(v.get(s, 0) for v in values) for s in SEVERITIES}
            elif c.kind in ("num", "money"):
                nums = [v for v in values if isinstance(v, (int, float))]
                if c.kind == "money" and len(nums) != len(values):
                    # Not a sum of the rest: say why when every client without an amount gives the same reason.
                    why = {v for v in values if not isinstance(v, (int, float))}
                    total.values[c.key] = why.pop() if why == {"Not priced"} else "Not known"
                elif nums:
                    total.values[c.key] = round(sum(nums), 2)
            elif c.kind == "status":
                total.values[c.key] = f"{sum(1 for r in rows if r.tones.get(c.key) == 'ok')} of {len(values)}"
            elif c.kind == "text" and not any(word in c.label.lower() for word in NO_TOTAL):
                if all(type(v) is int for v in values):
                    total.values[c.key] = sum(values)
                elif all(isinstance(v, Money) and v.currency == values[0].currency for v in values):
                    total.values[c.key] = Money(sum(values), values[0].currency)
        return total if total.values else None

    def to_table(self) -> Table:
        header = ["Client", "Tenant ID"]
        for c in self.columns:
            if c.kind == "sev":
                header += [f"{c.label}: {s}" for s in SEVERITIES]
            else:
                header.append(c.label + {"money": f" ({self.currency})", "pct": " %"}.get(c.kind, ""))
                if c.better:
                    header.append(f"{c.label}: change")
        header.append("Note")
        rows = []
        for r in self.rows:
            line = [r.tenant["name"], r.tenant["tenant_ref"]]
            for c in self.columns:
                value = r.values.get(c.key)
                if c.kind == "sev":
                    line += [(value or {}).get(s, "") for s in SEVERITIES]
                    continue
                line.append("" if value is None else _whole(value))
                if c.better:
                    delta = r.deltas.get(c.key)
                    line.append("" if delta is None else _whole(delta))
            line.append(r.note or r.partly)
            rows.append(line)
        return Table(self.title, header, rows)


def _whole(value):
    """A stored figure as downloads write it: 54.0 licensed users as 54, so a spreadsheet shows a count."""
    return int(value) if type(value) is float and value.is_integer() else value


# -- Monthly review ----------------------------------------------------------------


def review_rollup(conn, tenants, now: datetime, cached: bool = False, built: dict | None = None) -> Rollup:
    """Every tenant's monthly review figures. ``built`` (tenant id -> ``rollup_row``) reuses rows the page
    has already built for its headline figures, so each tenant is read once. None there is a tenant the page had no
    time for."""
    columns = [
        Column("open", "Open findings", "sev", hint="Critical, high, medium and low"),
        Column("new", "New in 30 days"),
        Column("resolved", "Fixed in 30 days"),
        Column("secure_score.pct", "Secure Score", "pct", "up"),
        Column("mfa.registered_pct", "Users with MFA", "pct", "up"),
        Column("admins.privileged_principals", "Privileged accounts", "num", "down"),
        Column("users.licensed", "Licensed users"),
        Column("stale", "Inactive 90+ days"),
        Column("waste", "Licence waste / month", "money"),
    ]
    rows = []
    for t in tenants:
        if built and t["id"] in built and built[t["id"]] is None:
            rows.append(RollupRow(dict(t), note=PENDING, pending=True))
            continue
        try:
            data = built[t["id"]] if built and t["id"] in built else rollup_row(conn, t, now, cached=cached)
        except Exception as exc:  # one broken tenant mustn't blank the rollup
            logging.getLogger(__name__).exception("Review rollup failed for tenant %s", t["id"])
            rows.append(RollupRow(dict(t), note=f"Couldn't be built: {type(exc).__name__}"))
            continue
        # With no check able to run, or few, zero findings would read as a clean client: the cells stay empty.
        # What was fixed earlier is still true, so it shows when there is any. (Rows stored before 2.8.0 don't say.)
        checked = data.get("checked", 1)
        unsure = not checked or mostly_unchecked(data)
        row = RollupRow(
            data["tenant"],
            values={
                "open": open_counts(data),
                "new": data["new"] if not unsure or (checked and data["new"]) else None,
                "resolved": data["resolved"] if checked or data["resolved"] else None,
            },
            partly=checks_note(data) if checked else "",
        )
        for key, kpi in data["kpis"].items():
            row.values[key] = kpi.value
            if key == "waste" and kpi.value is None and kpi.note:
                row.values[key] = kpi.note  # Not priced, or trial status unread: never £0
            if kpi.delta is not None:
                row.deltas[key] = kpi.delta
        row.links = dict(REVIEW_LINKS)
        row.attention = sum(data["counts"].get(s, 0) for s in ("critical", "high"))
        if not any(data["counts"].values()) and all(k.value is None for k in data["kpis"].values()):
            row.note = "No data collected yet."
        rows.append(row)
    return Rollup(
        "review",
        "Monthly review",
        "Findings, Secure Score, MFA, admins and licence waste for every client, with the change over 30 days.",
        columns,
        rows,
        now,
        currency=setting(conn, "currency", "GBP"),
        footnote="Changes are over the last 30 days. Licence waste counts licences that are unassigned "
        "or held by disabled or inactive users, priced under Licence prices.",
    )


# Where each monthly review figure leads for one tenant.
REVIEW_LINKS = {
    "open": ("findings", ""),
    "new": ("changes", ""),
    "resolved": ("changes", ""),
    "secure_score.pct": ("secure-score", ""),
    "mfa.registered_pct": ("mfa", ""),
    "admins.privileged_principals": ("admins", ""),
    "users.licensed": ("licences", ""),
    "stale": ("inactive", ""),
    "waste": ("licences", "#t-waste-by-subscription"),
}


# -- Insurance evidence -------------------------------------------------------------

CONTROL_LABELS = {
    "mfa_all": "MFA for everyone",
    "mfa_admins": "MFA for admins",
    "legacy_auth": "Legacy sign-in blocked",
    "privileged": "Admin access limited",
    "email_auth": "SPF, DKIM, DMARC",
    "forwarding": "Forwarding controlled",
    "logging": "Audit logging",
    "accounts": "Leavers disabled",
    "apps": "App access controlled",
    "sharing": "Sharing restricted",
    "devices": "Devices managed",
}
STATUS_TONES = {
    evidence.IN_PLACE: "ok",
    evidence.PARTLY: "warn",
    evidence.NOT_IN_PLACE: "bad",
    evidence.NOT_ASSESSED: "info",
}


def evidence_rollup(
    conn, tenants, now: datetime | None = None, rebuild: bool = False, allowance: Allowance | None = None
) -> Rollup:
    """Every tenant's controls. Without ``now`` (the page), each tenant's row comes from ``precomputed``
    while that's current, and is built and stored when it isn't (always, with ``rebuild``) and the page has time
    (``allowance``)."""
    stored = stored_rows(conn, "evidence", tenants, now, rebuild)
    now = now or datetime.now(UTC)
    controls = [c for c in evidence.CONTROLS if not c.outside_scope]
    columns = [
        Column("in_place", "In place", hint="Controls in place"),
        Column("gaps", "Gaps", hint="Controls partly or not in place"),
    ]
    columns += [
        Column(c.key, CONTROL_LABELS.get(c.key, c.key.replace("_", " ").capitalize()), "status", hint=c.question)
        for c in controls
    ]
    rows = []
    for t in tenants:
        data = _evidence_row(conn, t, now, stored, allowance)
        if data is None:
            rows.append(RollupRow(dict(t), note=PENDING, pending=True))
            continue
        row = RollupRow(dict(t), note=data["note"], attention=data["attention"])
        if not row.note or data["controls"]:
            row.values["in_place"], row.values["gaps"] = data["in_place"], data["gaps"]
        for key, status in data["controls"].items():
            row.values[key] = status
            row.tones[key] = STATUS_TONES.get(status, "info")
        rows.append(row)
    return Rollup(
        "evidence",
        "Insurance evidence",
        "The controls cyber-insurance questionnaires ask about, answered for every client.",
        columns,
        rows,
        now,
        tenant_link="evidence",
        footnote="Backups and training are outside Microsoft 365 data and are left out here.",
        scrolls="a column per control",
    )


def _evidence_row(conn, tenant, now: datetime, stored: Rows | None, allowance: Allowance | None) -> dict | None:
    """{note, in_place, gaps, attention, controls: {key: status}}, from the store or built (and stored), or None
    when the page has no time left to build it."""
    fingerprint = stored.fingerprint(tenant) if stored else ""
    if stored and (data := stored.get(tenant, fingerprint)) is not None:
        return data
    if stored and allowance:
        return allowance.build(tenant, lambda: _build_evidence_row(conn, tenant, now, stored, fingerprint))
    return _build_evidence_row(conn, tenant, now, stored, fingerprint)


def _build_evidence_row(conn, tenant, now: datetime, stored: Rows | None, fingerprint: str) -> dict:
    try:
        pack = evidence.build(conn, tenant, now)
    except Exception as exc:
        logging.getLogger(__name__).exception("Evidence rollup failed for tenant %s", tenant["id"])
        note = f"Couldn't be built: {type(exc).__name__}"
        return {"note": note, "in_place": 0, "gaps": 0, "attention": 0, "controls": {}}
    counts = pack.counts
    data = {
        "note": "No data collected yet." if counts[evidence.NOT_ASSESSED] == len(pack.controls) else "",
        "in_place": counts[evidence.IN_PLACE],
        "gaps": counts[evidence.PARTLY] + counts[evidence.NOT_IN_PLACE],
        "attention": counts[evidence.NOT_IN_PLACE] * 10 + counts[evidence.PARTLY],
        "controls": {c.control.key: c.status for c in pack.controls if not c.control.outside_scope},
    }
    if stored:
        stored.save(tenant, fingerprint, data)
    return data


# -- Detail reports (generic) -------------------------------------------------------


def is_settings(section: data_reports.Section) -> bool:
    """A table of settings ("Setting", "Value", ...) has no meaningful row count, only flags."""
    return section.columns[:2] == ["Setting", "Value"]


def _headlines(report: data_reports.DataReport) -> list:
    """A report's own headline figures (tiles or highlights), if its builder sets any."""
    return list(report.tiles) or list(report.highlights)


def _number(value):
    """Headline values are often text ("12", "40%", "£120"); keep the number for sorting and exports."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    text = str(value).replace(",", "").strip()
    for ch in "£$€%":
        text = text.replace(ch, "")
    try:
        return float(text) if "." in text else int(text)
    except ValueError:
        return None


def _encode(value):
    """A headline value as JSON: Money keeps its currency, anything not JSON becomes its text."""
    if isinstance(value, Money):
        return {"money": float(value), "currency": value.currency}
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _decode(value):
    if isinstance(value, dict) and "money" in value:
        return Money(value["money"], value["currency"])
    return value


def to_review(report: DataReport) -> set[str]:
    """What a report flags for review, each once: the first-column value of every row flagged critical, high
    or medium, across its tables. A mailbox that both forwards outside and is over its quota is one mailbox
    to review, so the Clients page's count never exceeds what the client has."""
    return {str(s.rows[i][0]) for s in report.sections for i, f in enumerate(s.flags) if f in views.REVIEW}


FIRST_ROWS = 3  # what the panel beside the comparison names before linking to the rest


def worst_rows(report: DataReport, most: int = FIRST_ROWS) -> list[dict]:
    """The first rows to look at, worst first: {name, href, flag, why}. The rows ``to_review`` counts, each
    first-column value once, at its worst flag. A setting is named with its value. ``why`` is the row's own
    explanation when its table has one (``views.NOTE_COLUMNS``), else the table's title."""
    rows = [(s, i, f) for s in report.sections for i, f in enumerate(s.flags) if f in views.REVIEW]
    out: dict[str, dict] = {}
    for section, i, flag in sorted(rows, key=lambda r: SEVERITY_RANK[r[2]]):
        row = section.rows[i]
        name = str(row[0])
        if name in out:
            continue
        note = next((str(v) for c, v in zip(section.columns, row, strict=False) if c in views.NOTE_COLUMNS and v), "")
        shown = f"{name}: {row[1]}" if is_settings(section) else name
        out[name] = {
            "name": shown,
            "href": getattr(row[0], "page_href", "") or "",
            "flag": flag,
            "why": note or section.title,
        }
        if len(out) == most:
            break
    return list(out.values())


def _left_out(tenants, key: str, opens: OpensOn | None) -> str:
    """Said when a report that draws on others shows only part of itself for some clients."""
    some = sum(not data_reports.whole(key, opens(t["id"]) if opens else None) for t in tenants)
    if not some:
        return ""
    return f"It's incomplete for {plural(some, 'client')}, because you can't open every report it draws on there."


def _data_row(
    conn,
    tenant,
    key: str,
    now: datetime,
    stored: Rows | None,
    snap: TenantSnapshot | None = None,
    built=None,
    opens: data_reports.Opens | None = None,
    allowance: Allowance | None = None,
) -> dict | None:
    """One tenant's line on a detail report's rollup, from the store or built (and stored), or None when the page has
    no time left to build it (``allowance``, which is only for what the store will hold):
    {note, partly, place: set_aside.judge, flagged, flag_link, first: worst_rows, headlines: [[label, value, tone,
    href]], tables: [[title, rows, anchor]]}.
    Both shapes are kept, since the rollup shows headlines when any tenant's report has them. ``built`` holds
    reports already built from ``snap`` by key (``month_changes.Current``). The store only ever holds the whole
    report: for someone who can't open everything it draws on (``opens``), the line is built for them, and neither
    read from the store nor kept."""
    if not data_reports.fullest(key, opens):
        stored = built = None
    fingerprint = stored.fingerprint(tenant) if stored else ""
    if stored and (data := stored.get(tenant, fingerprint)) is not None:
        return data
    if stored and allowance:
        return allowance.build(tenant, lambda: _data_row(conn, tenant, key, now, stored, snap, built, opens))
    report = built.get(key) if built is not None else None
    if report is None:
        report = data_reports.build(conn, tenant, key, now, snap=snap, opens=opens)
    data = {"note": report.unavailable or "", "partly": "", "flagged": 0, "flag_link": "", "first": []}
    data |= {"place": set_aside.judge(report), "headlines": [], "tables": []}
    if not report.unavailable:
        data["partly"] = report.gaps
        data["flagged"] = len(to_review(report))
        data["flag_link"] = views.flagged_link(report) if data["flagged"] else ""
        data["first"] = worst_rows(report)
        targets = views.headline_links(report)
        for h, href in zip(
            _headlines(report), targets["tiles"] if report.tiles else targets["highlights"], strict=True
        ):
            data["headlines"].append([h.label, _encode(h.value), h.tone, href])
        for s, table in zip(report.sections, views.table_slugs(report), strict=True):
            if not is_settings(s):
                data["tables"].append([s.title, len(s.rows), f"#{views.anchor(table)}"])
    if stored:
        stored.save(tenant, fingerprint, data)
    return data


def data_rollup(
    conn,
    tenants,
    key: str,
    now: datetime | None = None,
    rebuild: bool = False,
    snap: TenantSnapshot | None = None,
    reports: dict | None = None,
    opens: OpensOn | None = None,
    allowance: Allowance | None = None,
) -> Rollup:
    """Columns are the report's headline figures when it has them, else a row count per table.

    Without ``now`` (the page), each tenant's line comes from ``precomputed`` while that's current, and is
    built and stored when it isn't (always, with ``rebuild``). ``snap`` is one tenant's snapshot, when the
    caller has it (the worker building every report's rollup for a tenant), and ``reports`` the reports
    already built from it. ``opens`` gives, for a tenant's id, which reports the person reading can open there
    (``data_reports.build``). ``allowance`` is how long a page may spend building.
    """
    stored = stored_rows(conn, f"rollup:{key}", tenants, now, rebuild)
    now = now or datetime.now(UTC)
    title, description, _collectors, _builder = data_reports.REPORTS[key]
    one = len(tenants) == 1
    built = [
        (
            t,
            _data_row(
                conn,
                t,
                key,
                now,
                stored,
                snap if one else None,
                reports if one else None,
                opens(t["id"]) if opens else None,
                allowance,
            )
            or {"note": PENDING, "headlines": [], "tables": []},
        )
        for t in tenants
    ]
    use_headlines = any(d["headlines"] for _t, d in built if not d["note"])
    labels: list[str] = []
    for _t, data in built:
        items = [h[0] for h in data["headlines"]] if use_headlines else [tb[0] for tb in data["tables"]]
        labels += [x for x in items if x not in labels]
    columns = [
        Column("_flagged", "To review", hint="Accounts, mailboxes or items flagged critical, high or medium, each once")
    ]
    columns += [Column(f"c:{name}", name, "text" if use_headlines else "num") for name in labels]
    rows = []
    for t, data in built:
        row = RollupRow(dict(t), place=data.get("place", ""))
        if data["note"]:
            row.note, row.pending = data["note"], data["note"] == PENDING
            rows.append(row)
            continue
        row.partly = data["partly"]
        row.values["_flagged"] = data["flagged"]
        row.attention = data["flagged"]
        row.first = data["first"]
        if data["flag_link"]:
            row.links["_flagged"] = (key, data["flag_link"])
        if use_headlines:
            for label, value, tone, href in data["headlines"]:
                row.values[f"c:{label}"] = _decode(value)
                if tone:
                    row.tones[f"c:{label}"] = tone
                if href:
                    row.links[f"c:{label}"] = (key, href)
        else:
            for table_title, count, anchor in data["tables"]:
                row.values[f"c:{table_title}"] = count
                row.links[f"c:{table_title}"] = (key, anchor)
        rows.append(row)
    footnote = (
        "Figures are the report's headline numbers for each client."
        if use_headlines
        else "Numbers count the rows in each of the report's tables."
    ) + " Each client's own report has the detail."
    footnote = " ".join(filter(None, (footnote, OVERLAPS.get(key, ""), _left_out(tenants, key, opens))))
    return Rollup(key, title, description, columns, rows, now, tenant_link="data", footnote=footnote)


# Reports whose headline columns count some of the same people twice, so nobody adds them up.
OVERLAPS = {
    "mfa": "Some people are in more than one column: MFA not required includes everyone with no MFA at all, and an "
    "admin with a gap is also in the column for that gap.",
}


# -- Every row of a detail report, across tenants ----------------------------------

MAX_ROWS = 10_000  # per table: more than a page or a PDF can sensibly hold
TENANT = "Client"


@dataclass
class AllRows:
    """One detail report's tables with every visible tenant's rows, a Tenant column first.

    ``report`` is an ordinary ``DataReport`` (for "All tenants"), so ``views`` filters, sorts and
    hides columns on it and ``data_reports.to_xlsx`` exports it like a tenant's own report.
    """

    report: DataReport
    totals: dict[str, int]  # table title -> rows across tenants before the cap, or left out by ``table``
    without: list[tuple[dict, str]]  # tenants with no data for this report, and why
    left_out: str = ""  # said when the person reading can't open every report this one draws on
    lending: list[str] = field(default_factory=list)  # what's to say about the columns from other reports
    # Of the kept rows (``kept_rows.Kept``): the clients whose rows are from before, with when, and those still to come.
    older: list[tuple[dict, str]] = field(default_factory=list)
    late: list[dict] = field(default_factory=list)

    def truncated(self, title: str) -> int:
        """How many rows a table had before the cap, or 0 when nothing was left out."""
        section = next((s for s in self.report.sections if s.title == title), None)
        count = self.totals.get(title, 0)
        return count if section is not None and count > len(section.rows) else 0


def stacked(out: Section, columns: list[str], row: list, tenant_cell) -> list:
    """A tenant's row laid out in the combined table's columns (they can differ between tenants)."""
    if out.columns[1:] == columns:
        return [tenant_cell, *row]
    for name in columns:
        if name not in out.columns:
            out.columns.append(name)
            for line in out.rows:
                line.append("")
    line = [""] * len(out.columns)
    line[0] = tenant_cell
    for name, value in zip(columns, row, strict=False):
        line[out.columns.index(name)] = value
    return line


def all_rows(
    conn,
    tenants,
    key: str,
    now: datetime | None = None,
    href=None,
    label: str = "All clients",
    opens: OpensOn | None = None,
    table: str | None = None,
    each: Callable[[dict, TenantSnapshot, DataReport], None] | None = None,
    view: views.View | None = None,
    lends: Callable[[dict, TenantSnapshot | None], borrowed.Lender] | None = None,
    kept: Kept | None = None,
) -> AllRows:
    """Build the report for each tenant (with the same builders as its own page) and stack the rows.

    ``href(tenant)``, when given, is the tenant's own report page: the Tenant cell links to its table.
    ``label`` names the tenants on downloads (a tenant group's name when the page shows one). ``opens`` is
    ``data_rollup``'s. With ``table`` (a table's slug), only that table's rows are kept: the others keep their
    columns, and ``totals`` still counts their rows. ``each`` is called with every tenant's own report before its rows
    are stacked, and then each stacked row's key is its tenant's id.

    ``view`` is only read for the columns it asks other reports for, which ``lends`` gives, for one tenant at a time:
    whoever reads this may open the other report at some of them and not the rest, whose rows then say "Not known".

    With ``kept``, rows the worker has ready are read instead of built, where they're what this reader would get. Not
    with ``each`` or with columns from other reports, which need what each report was built from.
    """
    now = now or datetime.now(UTC)
    title, description, _collectors, _builder = data_reports.REPORTS[key]
    # The "tenant" is every client at once: ``clients`` tells the PDF and workbook covers to say how many
    # rather than name a Microsoft 365 tenant.
    combined = DataReport(
        key,
        title,
        description,
        {"id": 0, "name": label, "tenant_ref": plural(len(tenants), "client"), "clients": len(tenants)},
        now,
    )
    sections: dict[str, Section] = {}
    slugs: dict[str, str] = {}  # table title -> its slug, which later tables don't change
    totals: Counter = Counter()
    latest: dict[str, str | None] = {}
    without = []
    asked = view if view is not None and lends is not None and view.borrowed else None
    fill = borrowed.everywhere(tenants, asked, lends) if asked else frozenset()
    said: dict[str, list[str]] = {}  # what's to say about those columns -> the tenants it's true of
    if fill or each is not None:
        kept = None
    for t in tenants:
        snap = TenantSnapshot(conn, t)
        allowed = opens(t["id"]) if opens else None

        def build(t=t, snap=snap, allowed=allowed) -> DataReport:
            return data_reports.build(conn, t, key, now, snap=snap, opens=allowed, links=False, only=table or "")

        report = kept.report(t, allowed, build) if kept else build()
        if report is None:
            continue
        if each is not None:
            each(t, snap, report)
        for source, finished in report.sources:
            latest[source] = max(filter(None, (latest.get(source), finished)), default=None)
        if report.unavailable:
            without.append((dict(t), report.unavailable))
            continue
        if fill:
            data_reports.link(snap, report.sections)
            noted = len(report.notes)
            report = lends(t, snap).add(report, asked, fill)
            for note in report.notes[noted:]:
                said.setdefault(note, []).append(t["name"])
        for s, slug in zip(report.sections, views.table_slugs(report), strict=True):
            out = sections.get(s.title)
            if out is None:
                out = sections[s.title] = Section(
                    s.title,
                    [TENANT, *s.columns],
                    intro=s.intro,
                    empty=s.empty,
                    compare=s.compare,
                    chart=s.chart,
                    optional=s.optional + s.optional_across,
                    private=s.private,
                    about=s.about,
                )
                combined.sections = list(sections.values())
                slugs = dict(zip(sections, views.table_slugs(combined), strict=True))
            for column, lent in s.borrowed.items():
                if column not in out.borrowed or not out.borrowed[column].name:
                    out.borrowed[column] = lent
            totals[s.title] += len(s.rows) + s.unmade
            if table is not None and slugs[s.title] != table:
                if s.rows or s.unmade:
                    out.columns += [name for name in s.columns if name not in out.columns]
                continue
            if s.kept and not kept.fill(s):  # made again since this page began: what's there now may be another table
                now_is = next((x for x in build().sections if x.title == s.title), None)
                totals[s.title] += (len(now_is.rows) if now_is else 0) - s.unmade
                if now_is is None:
                    continue
                s = now_is
            if not s.kept:
                data_reports.link(snap, [s])
            cell = UserLink(t["name"], f"{href(t)}#{views.anchor(slug)}") if href else t["name"]
            flags = s.flags or [None] * len(s.rows)
            for row, flag in zip(s.rows, flags, strict=False):
                out.rows.append(stacked(out, s.columns, row, cell))
                out.flags.append(flag)
                if each is not None:
                    out.keys.append(t["id"])
    for s in sections.values():  # rows placed before a later tenant added a column
        for line in s.rows:
            line.extend([""] * (len(s.columns) - len(line)))
        borrowed.name_columns(s)
    combined.sections = list(sections.values())
    combined.sources = list(latest.items())
    combined.notes = [f"{t['name']}: {reason}" for t, reason in without]
    left_out = _left_out(tenants, key, opens)
    combined.notes += [left_out] if left_out else []
    lending = [f"{_some(names)}: {note}" for note, names in said.items()]
    lending += borrowed.lent_nowhere(asked, fill) if asked else []
    combined.notes += lending
    if not combined.sections:
        combined.unavailable = "No client has data for this report yet." if tenants else "No clients to show."
    if kept:
        kept.ask_for_missing()
        return AllRows(combined, dict(totals), without, left_out, lending, kept.older, kept.late)
    return AllRows(combined, dict(totals), without, left_out, lending)


def _some(names: list[str]) -> str:
    """Whose it is, by name for the first three."""
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def opening_table(
    conn, tenants, key: str, asked: str = "", opens: OpensOn | None = None, kept: Kept | None = None
) -> str:
    """The slug of the table ``all_rows`` opens on: ``asked`` when the report has it, or the first with rows, or
    "" when no tenant has data. Tenants are only read until that's known, which is usually the first."""
    now = datetime.now(UTC)

    def has_rows(s: Section) -> bool:
        return bool(s.rows or s.unmade)

    found = DataReport(key, "", "", {}, now)  # each table met so far, with rows once a tenant has some
    for t in tenants:
        allowed = opens(t["id"]) if opens else None

        def build(t=t, allowed=allowed) -> DataReport:
            return data_reports.build(conn, t, key, now, opens=allowed, links=False)

        report = kept.report(t, allowed, build) if kept else build()
        if report is None or report.unavailable:
            continue
        met = {s.title: s for s in found.sections}
        for s in report.sections:
            if s.title not in met:
                met[s.title] = s
            elif has_rows(s) and not has_rows(met[s.title]):
                met[s.title] = s
        found.sections = list(met.values())
        slugs = views.table_slugs(found)
        if asked in slugs:
            return asked
        if not asked and slugs and has_rows(found.sections[0]):
            return slugs[0]
    slugs = views.table_slugs(found)
    return next((slug for slug, s in zip(slugs, found.sections, strict=True) if has_rows(s)), slugs[0] if slugs else "")


def cap_section(section: Section) -> int:
    """Keep the first ``MAX_ROWS`` rows after filter and sort. Returns how many matched before the cap."""
    matched = len(section.rows)
    if matched > MAX_ROWS:
        section.matched = matched
        section.rows = section.rows[:MAX_ROWS]
        section.flags = (section.flags or [])[:MAX_ROWS]
        if section.keys:
            section.keys = section.keys[:MAX_ROWS]
    return matched


def cap_view(tv: views.TableView) -> int:
    """Cap a page table view after it has filtered and sorted the full stacked set."""
    matched = len(tv.rows)
    if matched <= MAX_ROWS:
        return 0
    tv.rows = tv.rows[:MAX_ROWS]
    if tv.keys:
        tv.keys = tv.keys[:MAX_ROWS]
    if tv.groups:
        left, groups = MAX_ROWS, []
        for group in tv.groups:
            if left <= 0:
                break
            kept = group.rows[:left]
            left -= len(kept)
            if kept:
                groups.append(views.Group(group.label, group.anchor, kept))
        tv.groups = groups
    return matched


def one_table(rows: AllRows, title: str, view: views.View | None = None) -> DataReport:
    """The combined report narrowed to one table, with a table view applied, for downloads.

    Filter and sort the full stacked set first, then keep at most ``MAX_ROWS``.
    """
    report = views.apply(rows.report, (view or views.View()).with_every_table())
    out = copy.copy(report)
    out.sections = [s for s in report.sections if s.title == title]
    out.title = f"{report.title}: {title}" if title != report.title else report.title
    out.filtered = [line for line in report.filtered if line.startswith(f"{title}:")]
    if out.sections:
        matched = cap_section(out.sections[0])
        if matched > MAX_ROWS:
            out.notice = (
                f"Only the first {MAX_ROWS:,} of {matched:,} matching rows are included. "
                "Open each client's own report for the rest."
            )
    return out


# -- Every check, for every tenant ---------------------------------------------------

CHECK_STATUS = {"pass": "Pass", "fail": "Fail", "accepted": "Accepted", "unavailable": "Not checked"}


@dataclass
class CheckCell:
    status: str  # pass | fail | accepted (every finding accepted as a risk) | unavailable
    summary: str
    severity: str | None = None  # the worst open finding's, when failing
    count: int = 0  # open findings not accepted
    absent: bool = False  # not checked because the client has nothing of the kind, not because it couldn't be read
    unsure: str = ""  # why a pass may not be the whole truth (``unsure``)

    @property
    def label(self) -> str:
        if self.status == "fail" and self.severity:
            return f"Fail ({self.severity}, {self.count})"
        return CHECK_STATUS.get(self.status, self.status)


@dataclass
class CheckRow:
    tenant: dict
    cells: dict[str, CheckCell] = field(default_factory=dict)
    note: str = ""
    pending: bool = False  # the worker is still working its checks out; ``note`` says so

    def count(self, status: str) -> int:
        return sum(1 for c in self.cells.values() if c.status == status)

    def failing(self, severity: str) -> int:
        return sum(1 for c in self.cells.values() if c.status == "fail" and c.severity == severity)

    @property
    def severities(self) -> dict[str, int]:
        """Failing checks by their worst finding's severity, for the coloured counts."""
        return {s: self.failing(s) for s in SEVERITIES}

    @property
    def attention(self) -> int:
        return sum(self.failing(s) * 1000 ** (len(SEVERITIES) - i) for i, s in enumerate(SEVERITIES))


@dataclass
class Problem:
    """A check that fails at one client or more."""

    key: str
    title: str  # what's wrong (``Rule.problem``)
    category: str
    severity: str  # the worst it is anywhere
    clients: list[tuple[dict, CheckCell]]  # the worst first


@dataclass
class CheckMatrix:
    checks: list[tuple[str, str, str]]  # (key, title, category), in the checks' own order
    rows: list[CheckRow]
    generated_at: datetime

    @property
    def categories(self) -> list[tuple[str, list[tuple[str, str, str]]]]:
        out: dict[str, list] = {}
        for check in self.checks:
            out.setdefault(check[2], []).append(check)
        return list(out.items())

    @property
    def pending(self) -> int:
        return sum(1 for r in self.rows if r.pending)

    @property
    def with_failures(self) -> int:
        return self.with_failures_in(self.checks)

    def with_failures_in(self, checks: list[tuple[str, str, str]]) -> int:
        """Clients with a failing check among ``checks``."""
        return sum(1 for r in self.rows if any(c.status == "fail" for c in self._cells(r, checks)))

    @staticmethod
    def _cells(row: CheckRow, checks: list[tuple[str, str, str]]) -> list[CheckCell]:
        return [row.cells[k] for k, _t, _c in checks if k in row.cells]

    def problems(self, checks: list[tuple[str, str, str]] | None = None) -> list[Problem]:
        """The checks that fail anywhere, the one most clients have first, each with those clients."""
        found = []
        for key, title, category in self.checks if checks is None else checks:
            at = [(r.tenant, r.cells[key]) for r in self.rows if key in r.cells and r.cells[key].status == "fail"]
            if at:
                at.sort(key=lambda x: (SEVERITY_RANK.get(x[1].severity, 9), -x[1].count, x[0]["name"].lower()))
                found.append(Problem(key, PROBLEM_NAMES.get(key, title), category, at[0][1].severity or "", at))
        return sorted(found, key=lambda p: (-len(p.clients), SEVERITY_RANK.get(p.severity, 9), p.title.lower()))

    def to_table(self, checks: list[tuple[str, str, str]] | None = None) -> Table:
        """Every client's result for every check, or for ``checks`` alone (one category, as the page shows it),
        with the counts over those checks."""
        checks = self.checks if checks is None else checks
        header = ["Client", "Tenant ID", "Failing", "Accepted", "Not checked", "Note"]
        header += [f"{category}: {title}" for _key, title, category in checks]
        rows = []
        for r in self.rows:
            line = [r.tenant["name"], r.tenant["tenant_ref"]]
            if r.note:
                rows.append(line + ["", "", "", r.note] + [""] * len(checks))
                continue
            cells = self._cells(r, checks)
            line += [sum(1 for c in cells if c.status == status) for status in ("fail", "accepted", "unavailable")]
            line += [""] + [r.cells[k].label if k in r.cells else "" for k, _t, _c in checks]
            rows.append(line)
        return Table("Checks", header, rows)


def check_matrix(
    conn, tenants, now: datetime | None = None, rebuild: bool = False, wait: float | None = None
) -> CheckMatrix:
    """Every check for every tenant, from the latest stored data and the findings' accepted risks.

    The same evaluation and accepted-risk handling as the monthly review; nothing is written but
    the stored rows. Without ``now`` (the page, which shows the present), each tenant's row comes
    from ``precomputed`` while that's current, and is built and stored when it isn't (always, with
    ``rebuild``). ``wait`` is how many seconds a page may spend building (``precomputed.ready``).
    """
    live = now is None
    tenants, late = precomputed.ready(conn, tenants, ("checks",), wait) if wait is not None else (tenants, [])
    now = now or datetime.now(UTC)
    stored = Rows(conn, "checks", tenants, now, rebuild) if live else None
    checks = [(r.key, r.title, r.category) for r in RULES]
    rows = [_check_row(conn, t, now, stored) for t in tenants]
    rows += [CheckRow(dict(t), note=PENDING, pending=True) for t in late]
    rows.sort(key=lambda r: (bool(r.note), -r.attention, -r.count("fail"), r.tenant["name"].lower()))
    return CheckMatrix(checks, rows, now)


TOO_OLD = timedelta(days=8)  # a week's collections, and a day to spare
# Its pass is only given when everything was read: what it keeps is for a licence that may come back.
READ_IN_FULL = frozenset({"admin_routes"})


def unsure(snap: TenantSnapshot, result: RuleResult, now: datetime) -> str:
    """Why a check that passed can't be promised to be fine, or "": some of what it's about wasn't read, or not lately.
    The check matrix still shows the pass; ``our_standard`` counts it as not read."""
    if result.status != "pass":
        return ""
    if result.keep and result.key not in READ_IN_FULL:
        return result.summary
    runs = [snap.runs[source] for source in sorted(result.read) if source in snap.runs]
    if any(run["status"] == "partial" and store.says(snap.conn, run["id"], UNANSWERED) for run in runs):
        return "Microsoft didn't answer for part of it"
    read = min((run["finished_at"] for run in runs), default="")
    if read and read < (now - TOO_OLD).strftime("%Y-%m-%dT%H:%M:%SZ"):
        return f"Last read on {day(read)}, too long ago to say how it is now"
    return ""


def _check_row(conn, tenant, now: datetime, stored: Rows | None) -> CheckRow:
    fingerprint = stored.fingerprint(tenant) if stored else ""
    if stored and (data := stored.get(tenant, fingerprint)) is not None:
        return CheckRow(dict(tenant), {k: CheckCell(*cell) for k, cell in data["cells"].items()}, data["note"])
    row = CheckRow(dict(tenant))
    try:
        snap = TenantSnapshot(conn, tenant)
        if not snap.runs:
            row.note = "No data collected yet."
        else:
            results = standing(snap, now)
            life = lifecycle_map(conn, tenant["id"], now)
    except Exception as exc:  # one broken tenant mustn't blank the page
        logging.getLogger(__name__).exception("Check matrix failed for tenant %s", tenant["id"])
        row.note = f"Couldn't be built: {type(exc).__name__}"
        return row  # not stored: the next view tries again
    if not row.note:
        for r in results:
            active = [f for f in r.findings if not ((lc := life.get((r.key, finding_key(f)))) and lc.accepted)]
            if r.status == "fail" and (active or not r.findings):
                worst = min((f.severity for f in active), key=SEVERITY_RANK.__getitem__, default=None)
                row.cells[r.key] = CheckCell("fail", r.summary, worst, len(active))
            else:
                status = "accepted" if r.status == "fail" else r.status
                row.cells[r.key] = CheckCell(
                    status, r.summary, absent=status == "unavailable" and bool(r.absent), unsure=unsure(snap, r, now)
                )
    if stored:
        stored.save(
            tenant,
            fingerprint,
            {"note": row.note, "cells": {k: list(astuple(c)) for k, c in row.cells.items()}},
        )
    return row


# -- Registry --------------------------------------------------------------------------


def available() -> list[tuple[str, str]]:
    """(key, title) of every rollup, in menu order. Read at call time so new reports appear automatically."""
    return [("review", "Monthly review"), ("evidence", "Insurance evidence")] + [
        (k, v[0]) for k, v in data_reports.REPORTS.items()
    ]


def build(
    conn,
    tenants,
    key: str,
    now: datetime | None = None,
    opens: OpensOn | None = None,
    allowance: Allowance | None = None,
) -> Rollup:
    """Without ``now`` (the pages, which show the present) each tenant's row comes from the stored rows
    (``rollup_cache`` for the monthly review, ``precomputed`` for the rest) while those are current. ``opens`` is
    ``data_rollup``'s, and so is ``allowance``, for the insurance evidence too."""
    if key == "review":
        rollup = review_rollup(conn, tenants, now or datetime.now(UTC), cached=now is None)
    elif key == "evidence":
        rollup = evidence_rollup(conn, tenants, now, allowance=allowance)
    elif key in data_reports.REPORTS:
        rollup = data_rollup(conn, tenants, key, now, opens=opens, allowance=allowance)
    else:
        raise KeyError(key)
    rollup.rows.sort(key=lambda r: (bool(r.note), -r.attention, r.tenant["name"].lower()))
    return rollup
