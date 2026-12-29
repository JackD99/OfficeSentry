"""Cross-tenant rollups, the month-over-month change report, and CSV downloads.

Every download here is built from the same data as its page, through
``reports.tables``, so CSV and XLSX always match what people see. PDFs render
that same data through ``templates/reports/`` (see ``printing.pdf_response``).
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import client_backups, permissions, standards
from ..checks import PROBLEM_NAMES, RULES
from ..collectors import REGISTRY
from ..db import audit
from ..findings import said, said_fixed
from ..reports import (
    answers,
    baseline_across,
    branding,
    data_reports,
    defaults,
    documents,
    finding_sheet,
    kept_rows,
    month_changes,
    one_app,
    our_standard,
    our_work,
    over_time,
    precomputed,
    registry,
    rollups,
    said_once,
    since,
    tables,
    views,
    workbook,
)
from ..reports import client_backups as backups_report
from ..reports.monthly_review import ISO, STALE_AFTER
from ..reports.registry import DECLARED
from . import as_of, changes_bar, client_review, first_rows, follow, lending, row_details, row_extras, story
from .access import (
    by_report,
    can,
    is_staff,
    manages_groups,
    need_also,
    needs,
    opens_on,
    refused,
    require,
    tenant_or_404,
)
from .groups import group_aware, scope, scoped_tenants
from .printing import file_response, pdf_response
from .reporting import left_out_checks
from .reports import exists, hidden_reports, report_capability
from .saved_views import MAX_VIEWS, OPENED, full, mine, opened, saved_note, saved_text, within
from .saved_views import store as store_view

bp = Blueprint("across", __name__)


def _across_name(*parts) -> str:
    """A cross-tenant download's name: ``all-clients-<report>...``, or ``clients-<group>-<report>...`` when a
    group is chosen, so a folder of downloads says which clients each file covers."""
    chosen = scope().group
    return tables.filename("all-clients" if chosen is None else f"clients-{chosen.name}", *parts)


def _cover(title: str, client: str, intro: str = "", tenant_ref: str = "", facts=()) -> workbook.Cover:
    """The summary sheet of an XLSX download: what it is, for whom, by whom and when."""
    brand = branding.load(g.db)
    return workbook.Cover(
        title, client, datetime.now(UTC), brand.display_name, tenant_ref, brand.accent, intro, list(facts)
    )


def _days() -> int:
    days = request.args.get("days", type=int)
    return days if days in month_changes.PERIODS else month_changes.DEFAULT_DAYS


# -- Cross-tenant rollups ------------------------------------------------------------


@bp.get("/across")
@needs("clients.compare")
def index():
    """Where the picker's select on phones and older links go: the Clients page shows the monthly review
    across every client, and ``/across/<report>`` any other report."""
    key = request.args.get("key", "")
    if request.args.get("mode") == "rows" and key in data_reports.REPORTS:
        return redirect(url_for("across.rows_index", key=key))
    if key == "checks" and can("reports.security"):
        return redirect(url_for("across.checks"))
    if key == "over-time" and _measures():
        return redirect(url_for("across.over_time_page"))
    if key == "our-work" and can(OUR_WORK_NEEDS):
        return redirect(url_for("across.our_work_page"))
    if key == one_app.KEY and can(ONE_APP_NEEDS):
        return redirect(url_for("across.one_app_page"))
    if key == "standard" and can(OUR_WORK_NEEDS):
        return redirect(url_for("across.standard_page"))
    if key == backups_report.KEY and can(ONE_APP_NEEDS):
        return redirect(url_for("across.backups_page"))
    if key == "old-findings" and can("reports.security"):
        return redirect(url_for("old_findings.index"))
    if key == "microsoft-baseline" and can("reports.security"):
        return redirect(url_for("across.baseline_page"))
    if key in ("", "review") or key not in dict(_available()):
        return redirect(url_for("tenants.dashboard"))
    return redirect(url_for("across.rollup", key=key))


def _available() -> list[tuple[str, str]]:
    """The rollups this person may open: the summaries need the security capability, a report its area's.
    An add-on's report only while the add-on is on (``data_reports.hidden``)."""
    hide = hidden_reports()
    return [(k, title) for k, title in rollups.available() if k not in hide and can(_rollup_capability(k))]


def _rollup_capability(key: str) -> str:
    return "reports.security" if key in ("review", "evidence") else report_capability(key)


def _by_rollup(key: str, **_) -> tuple[str, ...]:
    """``needs(also=...)`` for a rollup's pages: the summary's or the report's capability."""
    return (_rollup_capability(key),)


def _tenants_for(key: str) -> list:
    """The tenants in scope that have this report: an add-on's report only those it's on for."""
    tenants = scoped_tenants()
    if key not in DECLARED or DECLARED[key].shown is None:
        return tenants
    return [t for t in tenants if key not in data_reports.hidden(g.db, t)]


def _rollup_or_404(key: str, allowance: precomputed.Allowance | None = None):
    if key not in dict(rollups.available()) or key in hidden_reports():
        abort(404)
    need_also(*_by_rollup(key))  # so the tenants listed leave out per-client denies
    tenants = _tenants_for(key)
    data = rollups.build(g.db, tenants, key, opens=opens_on, allowance=allowance)
    # A page is asked for again; a download is a record to keep, so it works out what the worker hasn't yet.
    return narrow(since.add(data, g.db, tenants, opens_on, wait=0 if allowance else CHANGES_WAIT))


def _picker() -> dict:
    """What the Clients page's report picker needs beyond the catalogue: the summaries this person may open,
    and nothing at all for someone who can't compare clients (the picker's pages are closed to them). The
    monthly review is the Clients page itself, open to every staff role; the insurance evidence and Checks
    need the security capability."""
    if not can("clients.compare"):
        return {
            "main": [],
            "picker": False,
            "over_time": False,
            "our_work": False,
            "our_standard": False,
            "baseline": False,
            "one_app": False,
            "backups": False,
            "old_findings": False,
        }
    main = [(k, title) for k, title in rollups.available()[:2] if k == "review" or can(_rollup_capability(k))]
    return {
        "main": main,
        "picker": True,
        "over_time": bool(_measures()),
        "our_work": can(OUR_WORK_NEEDS),
        # Until there's a standard, only for whoever can make one.
        "our_standard": can(OUR_WORK_NEEDS) and (standards.any_kept(g.db) or manages_groups()),
        "baseline": can("reports.security"),
        "one_app": can(ONE_APP_NEEDS),
        "backups": can(ONE_APP_NEEDS),
        "old_findings": can("reports.security"),
    }


def last_read(tenants, key: str = "") -> dict[int, str]:
    """When each client's data for a report was last collected (every collector's, without a report's ``key``):
    {tenant id: time}, leaving out a client never collected. The pages say it under the report's name."""
    collectors = data_reports.REPORTS[key][2] if key in data_reports.REPORTS else REGISTRY
    rows = g.db.execute(
        "SELECT t.id, MAX((SELECT MAX(r.finished_at) FROM runs r"
        " WHERE r.tenant_id = t.id AND r.collector = c.value AND r.status = s.value))"
        " FROM tenants t, json_each(?) c, json_each(?) s"
        " WHERE t.id IN (SELECT value FROM json_each(?)) GROUP BY t.id",
        (json.dumps(list(collectors)), json.dumps(["succeeded", "partial"]), json.dumps([t["id"] for t in tenants])),
    )
    read = {tenant_id: finished for tenant_id, finished in rows if finished}
    for tenant_id, at in g.db.execute(
        "SELECT tenant_id, MAX(read_at) FROM day_reads WHERE read_at IS NOT NULL"
        " AND collector IN (SELECT value FROM json_each(?)) GROUP BY tenant_id",
        (json.dumps(list(collectors)),),
    ):
        if tenant_id in read:
            read[tenant_id] = max(read[tenant_id], at)
    return read


def behind(tenants) -> dict[int, str]:
    """When each client's data was last read, for those where nothing has been for over ``STALE_AFTER``: {tenant id:
    time}. A list over all clients says it under the client's name, so old figures don't pass for today's."""
    cutoff = (datetime.now(UTC) - STALE_AFTER).strftime(ISO)
    return {tenant_id: at for tenant_id, at in last_read(tenants).items() if at < cutoff}


def column_capability(rollup: rollups.Rollup, column: rollups.Column) -> str:
    """The capability a column's figures need on a client: the monthly review's figures each belong to the
    report they open (findings and changes to the security area), so on the Clients page someone sees a
    client's MFA figure but not its findings when that's what they hold there; any other rollup is one
    report's, so every column needs that report's area."""
    if rollup.key != "review":
        return _rollup_capability(rollup.key)
    target = rollups.REVIEW_LINKS.get(column.key, ("findings", ""))[0]
    return "reports.security" if target in ("findings", "changes") else report_capability(target)


# The monthly review's figures as its description names them (rollups.review_rollup), by their column.
_REVIEW_WORDS = {
    "open": "findings",
    "secure_score.pct": "Secure Score",
    "mfa.registered_pct": "MFA",
    "admins.privileged_principals": "admins",
    "waste": "licence waste",
}


def _describe(data: rollups.Rollup, columns: list[rollups.Column]) -> str:
    """The line under the table's heading: for someone who sees only some of the monthly review's figures (first
    line has no findings or licences), it names those and not the rest."""
    if data.key != "review" or len(columns) == len(data.columns):
        return data.description
    shown = {c.key for c in columns}
    words = [word for key, word in _REVIEW_WORDS.items() if key in shown]
    if not words:
        return "Every client you look after."
    named = f"{', '.join(words[:-1])} and {words[-1]}" if len(words) > 1 else words[0]
    return f"{named[0].upper()}{named[1:]} for every client, with the change over 30 days."


def narrow(data: rollups.Rollup) -> rollups.Rollup:
    """``data`` with only what this person opens, for the page and its files alike: the columns they open
    somewhere, each client's figures where they open the report behind them, and no total over a column with
    figures left out. The monthly review counts what needs attention from findings, so that goes with them."""
    capability = {c.key: column_capability(data, c) for c in data.columns}
    columns = [c for c in data.columns if can(capability[c.key])]
    data.description = _describe(data, columns)
    data.columns = columns
    closed = set()
    for row in data.rows:
        tenant_id = row.tenant["id"]
        for key, needed in capability.items():
            if not can(needed, tenant_id):
                closed.add(key)
                for figures in (row.values, row.deltas, row.tones, row.links):
                    figures.pop(key, None)
        if data.key == "review" and not can("reports.security", tenant_id):
            row.attention, row.partly = 0, ""
    data.closed = frozenset(closed)
    return data


def rollup_page(data: rollups.Rollup, since=None, template="clients.html", **extra):
    """The Clients page for one rollup, already narrowed to what this person opens (``narrow``), with the
    capability each cell needs on its client."""
    capability = {c.key: column_capability(data, c) for c in data.columns}
    columns = data.columns
    total = data.total_row()
    read = last_read([r.tenant for r in data.rows], data.key)
    return render_template(
        template,
        rollup=data,
        since=since,
        shown=first_rows.take("clients", data.rows, first_rows.CLIENTS, first_rows.client_words),
        last_read=read,
        behind=behind([r.tenant for r in data.rows]),
        read_dates=sorted(read[r.tenant["id"]] for r in data.rows if not r.note and r.tenant["id"] in read),
        key=data.key,
        columns=columns,
        cell_capability=capability,
        total=total,
        **_picker(),
        **extra,
    )


@bp.get("/across/<key>")
@needs("clients.compare", also=_by_rollup)
@group_aware
def rollup(key: str):
    if key == "review":  # the Clients page
        return redirect(url_for("tenants.dashboard"))
    allowance = precomputed.Allowance(precomputed.ROWS_WAIT, g.db)
    data = _rollup_or_404(key, allowance)
    precomputed.queue_missing(g.db, allowance.late)
    return rollup_page(data, since=since.line(data, request.args.get("show", "")))


# -- Every row of a detail report, across tenants ---------------------------------------


def _all_rows(key: str, table: str, view: views.View | None = None, wait: float | None = None) -> rollups.AllRows:
    """Every client's rows of one table ("" for none), and how many the report's other tables have. With the columns
    ``view`` asks other reports for, at the clients where this person opens them. A page gives ``wait``, the seconds it
    may spend on rows the worker hasn't got ready; a download has every client's rows as they are now."""
    if not exists(key):
        abort(404)
    need_also(*by_report(key))
    tenants = _tenants_for(key)
    return rollups.all_rows(
        g.db,
        tenants,
        key,
        href=lambda t: url_for("reports.data_report", tenant_id=t["id"], key=key),
        label=scope().label,
        opens=opens_on,
        table=table,
        view=view.only_table(table) if view else None,
        lends=lending.lender_with,
        kept=kept_rows.Kept(g.db, key, tenants, wait=wait),
    )


def _table_or_404(data: rollups.AllRows, table: str) -> int:
    slugs = views.table_slugs(data.report)
    if table not in slugs:
        abort(404)
    return slugs.index(table)


@bp.get("/across/<key>/rows")
@needs("clients.compare", also=by_report)
@group_aware
def rows_index(key: str):
    """Every row: ``?table=`` (a table slug) or the first table with rows. Keeps the table view."""
    if not exists(key):
        abort(404)
    need_also(*by_report(key))
    tenants = _tenants_for(key)
    kept = kept_rows.Kept(g.db, key, tenants, wait=kept_rows.WAIT)
    table = rollups.opening_table(g.db, tenants, key, request.args.get("table", ""), opens_on, kept)
    if not table:
        return render_template(
            "rollup_rows.html",
            **_no_table(key, _all_rows(key, table, wait=kept_rows.WAIT)),
        )
    query = views.View.parse(request.args).query()
    return redirect(url_for("across.rows", key=key, table=table) + (f"?{query}" if query else ""))


def _no_table(key: str, data: rollups.AllRows) -> dict:
    """What the page needs when there's no table to show: no client has one, or they're still being worked out."""
    empty = {"tv": None, "table": "", "tables": [], "saved": [], "view_query": ""}
    return empty | {"data": data, "key": key, "count": len(_tenants_for(key))} | _picker()


def _rows_read(data: rollups.AllRows, key: str) -> list[str]:
    """When the clients whose rows are on the page were last collected, oldest first."""
    without = {t["id"] for t, _ in data.without} | {t["id"] for t in data.late}
    return sorted(last_read([t for t in _tenants_for(key) if t["id"] not in without], key).values())


@bp.get("/across/<key>/rows/<table>")
@needs("clients.compare", also=by_report)
@group_aware
def rows(key: str, table: str):
    if (part := registry.owner_of(key, table)) != key and exists(part):  # in a report that this one's page shows
        query = request.query_string.decode()
        return redirect(url_for("across.rows", key=part, table=table) + (f"?{query}" if query else ""))
    chosen = defaults.chosen(g.db, key, request.args)
    view = defaults.across_rows(chosen.view)  # the report's team default, without its first-rows limit
    data = _all_rows(key, table, view, wait=kept_rows.WAIT)
    if data.late and table not in views.table_slugs(data.report):  # it may be one that only those clients have
        return render_template("rollup_rows.html", **_no_table(key, data))
    index = _table_or_404(data, table)
    path = request.path + (f"?{defaults.OFF}=off" if chosen.default else "")
    saved = mine(g.db, g.user["id"], key)
    on_view = opened(saved, view, request.args)
    path = within(path, on_view)
    tv = views.table_view(data.report, index, view, path)
    truncated = rollups.cap_view(tv)
    row = row_details.opened(data.report, [tv], view, path)
    if row["row_asked"] and row["row"] and row["row"].tenant_id:
        story.tell(tenant_or_404(row["row"].tenant_id), row["row"])
        row_extras.add(data.report, row["row"])
    if alone := row_details.fragment(row):
        return alone
    return render_template(
        "rollup_rows.html",
        **row,
        data=data,
        key=key,
        table=table,
        tv=tv,
        tables=list(zip(views.table_slugs(data.report), data.report.sections, strict=True)),
        truncated=truncated,
        max_rows=rollups.MAX_ROWS,
        view_query=view.query(),
        download_query=view.query() or (f"{defaults.OFF}=off" if chosen.default else ""),
        saved=saved,
        on_view=on_view,
        count=len(_tenants_for(key)),
        read_dates=_rows_read(data, key),
        **_picker(),
    )


def _rows_report(key: str, table: str):
    view = defaults.across_rows(defaults.chosen(g.db, key, request.args).view)
    data = _all_rows(key, table, view)
    title = data.report.sections[_table_or_404(data, table)].title
    return rollups.one_table(data, title, view)


@bp.get("/across/<key>/rows/<table>.csv", defaults={"ext": "csv"})
@bp.get("/across/<key>/rows/<table>.xlsx", defaults={"ext": "xlsx"})
@needs("clients.compare", "export", also=by_report)
@group_aware
def rows_download(key: str, table: str, ext: str):
    report = _rows_report(key, table)
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{key}-rows-{table}.{ext}{lending.in_a_file(report)}")
    filename = _across_name(key, table)
    if ext == "csv":
        body = tables.to_csv(data_reports.section_table(report.sections[0]), notice=report.notice or "")
        return file_response(body, filename, ext)
    return file_response(data_reports.to_xlsx(report, brand=branding.load(g.db)), filename, ext)


@bp.get("/across/<key>/rows/<table>.pdf")
@needs("clients.compare", "export", also=by_report)
@group_aware
def rows_pdf(key: str, table: str):
    report = _rows_report(key, table)
    resp = pdf_response("reports/detail.html", _across_name(key, table), report=report)
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{key}-rows-{table}.pdf{lending.in_a_file(report)}")
    return resp


@bp.post("/across/<key>/rows/<table>/views")
@needs("clients.compare")
def save_rows_view(key: str, table: str):
    """Save a view from the every-row page. Views are per report, so it also opens on each tenant's page."""
    if not exists(key):
        abort(404)
    page = url_for("across.rows", key=key, table=table)
    query = views.View.parse(request.form.get("query", "")).query()
    name = " ".join(request.form.get("name", "").split())[:80]
    if not query or not name:
        flash("Filter, sort, hide or move a column first, then give the view a name.", "error")
        return redirect(page)
    existing = next((v for v in mine(g.db, g.user["id"], key) if v["name"] == name), None)
    if existing is None and full(g.db, g.user["id"]):
        flash(f"You can keep up to {MAX_VIEWS} views. Delete one you don't use first.", "error")
        return redirect(f"{page}?{query}")
    view_id = store_view(g.db, g.user["id"], key, name, query)
    text = saved_text(name, existing, "It's under Views on this report, here and for every client.", view_id, query)
    flash(saved_note(text, "email.new_views", "Email it to your team", view=view_id), "success")
    return redirect(f"{page}?{query}&{OPENED}={view_id}")


# -- Every check, for every tenant ---------------------------------------------------------


CLIENTS_EACH = 10  # clients listed under a problem; a page of its own has the rest (?check=)


def _check_matrix(wait: float | None = None):
    return rollups.check_matrix(g.db, scoped_tenants(), wait=wait)


def _chosen_category(matrix: rollups.CheckMatrix):
    """The category ``?category=`` names (its name and checks), or None for every check."""
    category = request.args.get("category", "")
    return next((c for c in matrix.categories if views.slug(c[0]) == category), None)


@bp.get("/across/checks")
@needs("clients.compare", "reports.security")
@group_aware
def checks():
    """Which problems are most common, and who has them. A square for every check at every client is a second view
    (``?view=squares``), and so is a category's checks by name (``?category=`` alone, as links have always had it)."""
    matrix = _check_matrix(precomputed.ROWS_WAIT)
    categories = matrix.categories
    shown = request.args.get("view", "")
    if shown != "squares" and (shown == "problems" or "category" not in request.args):
        return _problems(matrix)
    return render_template(
        "check_matrix.html",
        matrix=matrix,
        shown=first_rows.take("check-matrix", matrix.rows, first_rows.CHECKS, first_rows.client_words),
        categories=categories,
        chosen=_chosen_category(matrix),
        slugs={c[0]: views.slug(c[0]) for c in categories},
        read_dates=sorted(last_read([r.tenant for r in matrix.rows if not r.note]).values()),
        behind=behind([r.tenant for r in matrix.rows]),
        **_picker(),
    )


def _problems(matrix: rollups.CheckMatrix):
    chosen = _chosen_category(matrix)
    every = matrix.problems()
    severe = request.args.get("severity") == "severe"
    bad = [p for p in every if p.severity in ("critical", "high")]
    listed = bad if severe else every
    counts = {name: sum(1 for p in listed if p.category == name) for name, _ in matrix.categories}
    within = {
        what: [p for p in found if not chosen or p.category == chosen[0]]
        for what, found in (("all", every), ("severe", bad))
    }
    problems = within["severe" if severe else "all"]
    if only := request.args.get("check", ""):
        problems = [p for p in problems if p.key == only]
    advice = {r.key: finding_sheet.steps(r.recommendation) for r in RULES}
    return render_template(
        "check_problems.html",
        matrix=matrix,
        problems=problems,
        counts={what: len(found) for what, found in within.items()},
        severe=severe,
        advice=advice,
        chosen=chosen[0] if chosen else "",
        only=only,
        most=None if only else CLIENTS_EACH,
        categories=[(name, views.slug(name), n) for name, n in counts.items() if n],
        asked=[r for r in matrix.rows if not r.note],
        behind=behind([r.tenant for r in matrix.rows if not r.note]),
        read_dates=sorted(last_read([r.tenant for r in matrix.rows if not r.note]).values()),
        **_picker(),
    )


@bp.get("/across/checks.csv", defaults={"ext": "csv"})
@bp.get("/across/checks.xlsx", defaults={"ext": "xlsx"})
@needs("clients.compare", "reports.security", "export")
@group_aware
def checks_download(ext: str):
    """The matrix as the page shows it: every check, or one category's with ``?category=``."""
    matrix = _check_matrix()
    chosen = _chosen_category(matrix)
    checks = chosen[1] if chosen else matrix.checks
    table = matrix.to_table(checks)
    category = views.slug(chosen[0]) if chosen else ""
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{tables.filename('checks', category)}.{ext}")
    body = (
        tables.to_csv(table)
        if ext == "csv"
        else tables.to_xlsx(
            [table],
            cover=_cover(
                f"{chosen[0]} checks" if chosen else "Checks",
                scope().label,
                f"Every {chosen[0].lower()} check's result for every client."
                if chosen
                else "Every check's result for every client.",
                facts=[
                    ("Clients", len(matrix.rows), ""),
                    ("With failing checks", matrix.with_failures_in(checks), ""),
                ],
            ),
        )
    )
    return file_response(body, _across_name("checks", category), ext)


# -- Every client against its own standard --------------------------------------------------------


def _standard_shown() -> str:
    """The figure ``?show=`` names (``our_standard.RESULTS``, or what slipped), or "" for every client."""
    show = request.args.get("show", "")
    return show if show == our_standard.SLIPPED or show in our_standard.RESULTS else ""


@bp.get("/across/standard")
@needs("clients.compare", "reports.security")
@group_aware
def standard_page():
    found = our_standard.build(g.db, scoped_tenants(), wait=precomputed.ROWS_WAIT, opens=opens_on)
    show = _standard_shown()
    return render_template(
        "our_standard.html",
        found=found,
        rows=found.having(show) if show else found.rows,
        show=show,
        kept=standards.any_kept(g.db),
        manages=manages_groups(),
        read_dates=sorted(last_read([r.tenant for r in found.rows if r.items]).values()),
        **_picker(),
    )


@bp.get("/across/standard.xlsx")
@needs("clients.compare", "reports.security", "export")
@group_aware
def standard_download():
    """What the page shows, with every promised check and exception on sheets of their own."""
    found = our_standard.build(g.db, scoped_tenants(), opens=opens_on)
    if show := _standard_shown():
        found.rows = found.having(show)
    name = _across_name("our-standard", show)
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{name}.xlsx")
    results = (our_standard.BELOW, our_standard.UNSURE, our_standard.MEETS)
    body = tables.to_xlsx(
        found.to_tables(),
        cover=_cover(
            "Our standard",
            scope().label,
            "Each client against the checks promised to it. A check that couldn't be read is never counted as met.",
            facts=[(our_standard.RESULTS[r], len(found.having(r)), "") for r in results],
        ),
    )
    return file_response(body, name, "xlsx")


# -- Every client against Microsoft's security baseline -------------------------------------------


def _baseline_shown() -> tuple[str, str]:
    """The setting and the result ``?setting=`` and ``?show=`` name, or "" for all of them."""
    key, show = request.args.get("setting", ""), request.args.get("show", "")
    if key not in baseline_across.SCHEME.control:
        return "", ""
    return key, show if show in baseline_across.SHOW else ""


@bp.get("/across/microsoft-baseline")
@needs("clients.compare", "reports.security")
@group_aware
def baseline_page():
    found = baseline_across.build(g.db, scoped_tenants(), wait=precomputed.ROWS_WAIT)
    key, show = _baseline_shown()
    rows = found.rows
    if key:
        rows = found.having(key, baseline_across.SHOW[show]) if show else found.read
    return render_template(
        "baseline_across.html",
        found=found,
        rows=rows,
        setting=baseline_across.SCHEME.control.get(key),
        show=show,
        scheme=baseline_across.SCHEME,
        words=baseline_across.WORDS,
        shows=baseline_across.SHOW,
        read_dates=sorted(last_read([r.tenant for r in found.read]).values()),
        **_picker(),
    )


@bp.get("/across/microsoft-baseline.xlsx")
@needs("clients.compare", "reports.security", "export")
@group_aware
def baseline_download():
    """Every client and setting, and the settings nobody read, on sheets of their own."""
    found = baseline_across.build(g.db, scoped_tenants())
    name = _across_name("microsoft-baseline")
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{name}.xlsx")
    scheme = baseline_across.SCHEME
    body = tables.to_xlsx(
        found.to_tables(),
        cover=_cover(
            scheme.title,
            scope().label,
            "Each client against the settings Microsoft recommends. One that couldn't be read is never counted as met.",
            facts=[
                ("Clients", len(found.rows), ""),
                ("Settings compared", len(scheme.controls), ""),
                ("Settings Office Sentry can't read", len(scheme.unread), ""),
            ],
        ),
    )
    return file_response(body, name, "xlsx")


# -- Over time ----------------------------------------------------------------------------------


def _measure_capability(measure: over_time.Measure) -> str:
    return permissions.SUMMARY_CAPABILITY.get(measure.report) or report_capability(measure.report)


def _measures() -> list[over_time.Measure]:
    """The measures this person sees somewhere: each needs its report's area (findings the security one)."""
    return [m for m in over_time.MEASURES.values() if can(_measure_capability(m))]


def _over_time_grid() -> tuple[over_time.Grid, list[over_time.Measure]]:
    """The grid for the measure ``?measure=`` names, or the first this person sees, over the clients where
    they see it."""
    offered = _measures()
    if not offered:
        abort(403)
    named = over_time.MEASURES.get(request.args.get("measure", ""))
    measure = named if named in offered else next((m for m in offered if m.key == over_time.DEFAULT), offered[0])
    need_also(_measure_capability(measure))  # so the clients listed leave out those it's closed on
    return over_time.build(g.db, scoped_tenants(), measure), offered


@bp.get("/across/over-time")
@needs("clients.compare")
@group_aware
def over_time_page():
    grid, offered = _over_time_grid()
    return render_template("over_time.html", grid=grid, offered=offered, **_picker())


@bp.get("/across/over-time.csv", defaults={"ext": "csv"})
@bp.get("/across/over-time.xlsx", defaults={"ext": "xlsx"})
@needs("clients.compare", "export")
@group_aware
def over_time_download(ext: str):
    grid, _ = _over_time_grid()
    m = grid.measure
    table = grid.to_table()
    name = _across_name("over-time", views.slug(m.label))
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{name}.{ext}")
    if ext == "csv":
        return file_response(tables.to_csv(table), name, ext)
    now, change = grid.now_and_change()
    body = tables.to_xlsx(
        [table],
        cover=_cover(
            f"{m.label} by month",
            scope().label,
            f"{m.label} for every client at each month's end over the last {len(grid.months)} months (this "
            "month's is the latest), the clients slipping first.",
            facts=[
                ("Clients", len(grid.rows), ""),
                ("Slipped", len(grid.slipped), ""),
                ("Improved", len(grid.improved), ""),
                (("Average now" if grid.averages else "Total now"), m.figure(now, unit=True), ""),
            ],
        ),
    )
    return file_response(body, name, ext)


# -- Our work this quarter ---------------------------------------------------------

OUR_WORK_NEEDS = permissions.SUMMARY_CAPABILITY["findings"]  # it counts findings, so it lists clients they show on


def _our_work() -> our_work.OurWork:
    """The quarter ``?back=`` names (this one, or the one before) over the clients this person sees findings
    on (the routes need ``OUR_WORK_NEEDS``), each figure only where they open its report."""
    opens = {}

    def sees(tenant_id: int, report: str) -> bool:
        if tenant_id not in opens:
            opens[tenant_id] = opens_on(tenant_id)
        return opens[tenant_id](report)

    back = request.args.get("back", type=int) or 0
    return our_work.build(g.db, scoped_tenants(), back=back, sees=sees)


def _our_work_name(work: our_work.OurWork) -> str:
    return _across_name("our-work", f"{work.months[0].month:%Y-%m}", f"{work.months[-1].month:%Y-%m}")


@bp.get("/across/our-work")
@needs("clients.compare", OUR_WORK_NEEDS)
@group_aware
def our_work_page():
    return render_template("our_work.html", work=_our_work(), **_picker())


@bp.get("/across/our-work.xlsx")
@needs("clients.compare", OUR_WORK_NEEDS, "export")
@group_aware
def our_work_download():
    work = _our_work()
    name = _our_work_name(work)
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{name}.xlsx")
    body = tables.to_xlsx(
        work.to_tables(),
        cover=_cover(
            f"Our work, {work.label}",
            scope().label,
            f"What the team got done for its clients from {work.label}{' so far' if work.so_far else ''}: findings "
            "fixed, risks accepted with the client, and how Secure Score, MFA and unused paid licences moved.",
            facts=[
                ("Findings fixed", work.fixed, ""),
                ("Critical and high fixed", work.severe, ""),
                ("Risks accepted", work.accepted, ""),
                ("Clients worked on", len(work.worked), ""),
            ],
        ),
    )
    return file_response(body, name, "xlsx")


@bp.get("/across/our-work.pdf")
@needs("clients.compare", OUR_WORK_NEEDS, "export")
@group_aware
def our_work_pdf():
    """The quarter as a branded PDF; ``?names=0`` leaves out client and team names, for a prospect."""
    work = _our_work()
    named = request.args.get("names") != "0"
    name = _our_work_name(work) + ("" if named else "-without-names")
    report = documents.our_work(work, named, scope().label, datetime.now(UTC))
    resp = pdf_response("reports/detail.html", name, report=report)
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{name}.pdf")
    return resp


# -- One app, every client -----------------------------------------------------------

ONE_APP_NEEDS = report_capability("apps")  # it shows what Apps and consents does, so only the clients it opens on


def _one_app(app_id: str) -> one_app.OneApp:
    return one_app.build(g.db, scoped_tenants(), app_id, datetime.now(UTC), scope().label)


@bp.get("/across/one-app")
@needs("clients.compare", ONE_APP_NEEDS)
@group_aware
def one_app_page():
    """Which clients have an app. ``?app=`` is its ID, the address to link to; ``?q=`` is what someone typed or
    pasted, which goes to that address when it means one app."""
    ref = request.args.get("app", "").strip()
    if ref and one_app.APP_REF.fullmatch(ref):
        one = _one_app(ref)
        view = views.View.parse(request.args)
        path = url_for("across.one_app_page", app=one.app_id)
        return render_template(
            "one_app.html",
            q="",
            one=one,
            report=one.report,
            tables=views.table_views(one.report, view, path),
            links=views.headline_links(one.report, path),
            view_query=view.query(),
            **_picker(),
        )
    q = (request.args.get("q", "") or ref).strip()[: one_app.MAX_LENGTH]
    if pasted := one_app.app_ref(q):
        return redirect(url_for("across.one_app_page", app=pasted))
    found = None
    if len(q) >= one_app.MIN_LENGTH:
        found = one_app.find(g.db, scoped_tenants(), q, datetime.now(UTC))
        if len(found.matches) == 1 and not found.more:
            return redirect(url_for("across.one_app_page", app=found.matches[0].app_id))
    return render_template("one_app.html", q=q, one=None, found=found, min_length=one_app.MIN_LENGTH, **_picker())


@bp.get("/across/one-app.pdf", defaults={"ext": "pdf"})
@bp.get("/across/one-app.xlsx", defaults={"ext": "xlsx"})
@bp.get("/across/one-app.csv", defaults={"ext": "csv"})
@needs("clients.compare", ONE_APP_NEEDS, "export")
@group_aware
def one_app_download(ext: str):
    """The page's tables with its view applied: a PDF, a workbook, or one table (``section=``) as CSV."""
    ref = request.args.get("app", "")
    if not one_app.APP_REF.fullmatch(ref):
        abort(404)
    one = _one_app(ref)
    view = views.View.parse(request.args)
    report = views.apply(one.report, view.with_every_table() if ext == "csv" else view)
    index = request.args.get("section", 1, type=int)
    if ext == "csv" and not 1 <= index <= len(report.sections):
        abort(404)
    part = report.sections[index - 1].title if ext == "csv" and index > 1 else ""
    name = _across_name(one_app.KEY, one.name or one.app_id, part)
    if ext == "pdf":
        response = pdf_response("reports/detail.html", name, report=report)
    elif ext == "xlsx":
        response = file_response(data_reports.to_xlsx(report, brand=branding.load(g.db)), name, ext)
    else:
        table = data_reports.section_table(report.sections[index - 1])
        response = file_response(tables.to_csv(table), name, ext)
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{name}.{ext}")  # once it's made: a long PDF may wait
    return response


# -- Backup products -----------------------------------------------------------------


def _backups() -> backups_report.Found:
    return backups_report.build(g.db, scoped_tenants(), datetime.now(UTC), scope().label)


@bp.get("/across/client-backups")
@needs("clients.compare", ONE_APP_NEEDS)
@group_aware
def backups_page():
    """Which backup product each client has connected, the clients with none, and the products added here."""
    found = _backups()
    view = views.View.parse(request.args)
    path = url_for("across.backups_page")
    # What was added counts for every client, so it's only listed for whoever may change it.
    manages = manages_groups()
    return render_template(
        "client_backups.html",
        found=found,
        report=found.report,
        tables=views.table_views(found.report, view, path),
        links=views.headline_links(found.report, path),
        view_query=view.query(),
        caveat=backups_report.CAVEAT,
        manages=manages,
        added=client_backups.added_products(g.db) if manages else [],
        max_name=client_backups.MAX_NAME,
        **_picker(),
    )


@bp.get("/across/client-backups.pdf", defaults={"ext": "pdf"})
@bp.get("/across/client-backups.xlsx", defaults={"ext": "xlsx"})
@bp.get("/across/client-backups.csv", defaults={"ext": "csv"})
@needs("clients.compare", ONE_APP_NEEDS, "export")
@group_aware
def backups_download(ext: str):
    """The page's table with its view applied: a PDF, a workbook or CSV."""
    view = views.View.parse(request.args)
    report = views.apply(_backups().report, view.with_every_table() if ext == "csv" else view)
    name = _across_name(backups_report.KEY)
    if ext == "pdf":
        response = pdf_response("reports/detail.html", name, report=report)
    elif ext == "xlsx":
        response = file_response(data_reports.to_xlsx(report, brand=branding.load(g.db)), name, ext)
    else:
        response = file_response(tables.to_csv(data_reports.section_table(report.sections[0])), name, ext)
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{name}.{ext}")  # once it's made: a long PDF may wait
    return response


def _every_client_or_403() -> None:
    """A product added here counts at every client, so only someone who manages and sees them all adds one."""
    if not manages_groups():
        refused("backup products")
        abort(403)


@bp.post("/across/client-backups/products")
@needs("clients.manage")
def add_backup_product():
    _every_client_or_403()
    name = request.form.get("name", "")
    try:
        new = client_backups.add(g.db, name, request.form.get("app_ids", ""), g.user["username"])
    except client_backups.NotAdded as exc:
        flash(str(exc), "error")
    else:
        said = " ".join(name.split())[: client_backups.MAX_NAME]
        flash(f"{said} now counts as a backup product." if new else f"{said} already counts.", "success")
    return redirect(url_for("across.backups_page"))


@bp.post("/across/client-backups/products/remove")
@needs("clients.manage")
def remove_backup_product():
    _every_client_or_403()
    name = request.form.get("name", "")
    if client_backups.remove(g.db, name, g.user["username"]):
        flash(f"{name} no longer counts as a backup product.", "success")
    return redirect(url_for("across.backups_page"))


@bp.get("/across/<key>.csv", defaults={"ext": "csv"})
@bp.get("/across/<key>.xlsx", defaults={"ext": "xlsx"})
@needs("clients.compare", "export", also=_by_rollup)
@group_aware
def rollup_download(key: str, ext: str):
    data = _rollup_or_404(key)
    since.line(data, request.args.get("show", ""))  # only the clients the page shows
    table = data.to_table()
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{key}.{ext}")
    body = (
        tables.to_csv(table)
        if ext == "csv"
        else tables.to_xlsx(
            [table],
            cover=_cover(
                data.title,
                scope().label,
                data.description,
                facts=[
                    ("Clients", len(data.rows), ""),
                    ("Clients to review", data.with_attention, ""),
                    ("No data for this report", data.without_data, ""),
                ],
            ),
        )
    )
    return file_response(body, _across_name(key), ext)


@bp.get("/across/<key>.pdf")
@needs("clients.compare", "export", also=_by_rollup)
@group_aware
def rollup_pdf(key: str):
    data = _rollup_or_404(key)
    line = since.line(data, request.args.get("show", ""))
    report = documents.rollup(data, scope().label, line)
    resp = pdf_response("reports/detail.html", _across_name(key), report=report)
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"{key}.pdf")
    return resp


# -- Month-over-month changes ----------------------------------------------------------


CHANGES_WAIT = 3  # seconds to spend building rows the worker hasn't yet; the rest say they're on their way


def _across_changes(days: int):
    summaries = month_changes.across(g.db, scoped_tenants(), days, opens=opens_on, wait=CHANGES_WAIT)
    scored = [
        s.figures["secure_score.pct"].delta
        for s in summaries
        if "secure_score.pct" in s.figures and s.figures["secure_score.pct"].delta is not None
    ]
    totals = {
        "changed": sum(1 for s in summaries if not s.gap and (s.changes or s.new_findings or s.fixed)),
        "new_severe": sum(s.new_severe for s in summaries),
        "new": sum(s.new_findings for s in summaries),
        "fixed": sum(s.fixed for s in summaries),
        "score": round(sum(scored) / len(scored), 1) if scored else None,
        "no_baseline": sum(1 for s in summaries if not s.has_baseline),
        "pending": sum(1 for s in summaries if s.pending),
        "scored": len(scored),
        "compared": sum(1 for s in summaries if not s.gap),
        "gaps": [(s.tenant["name"], s.gap) for s in summaries if s.gap],
        "since": min((s.since for s in summaries), default=""),
    }
    return summaries, totals


@bp.get("/changes")
@needs("clients.compare", "reports.changes")
@group_aware
def changes():
    days = _days()
    summaries, totals = _across_changes(days)
    return render_template("changes.html", summaries=summaries, totals=totals, days=days, periods=month_changes.PERIODS)


@bp.get("/changes.pdf")
@needs("clients.compare", "reports.changes", "export")
@group_aware
def changes_pdf():
    days = _days()
    summaries, totals = _across_changes(days)
    report = documents.all_changes(summaries, totals, days, scope().label, datetime.now(UTC))
    resp = pdf_response("reports/detail.html", _across_name("changes", f"{days}-days"), report=report)
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"changes-{days}d.pdf")
    return resp


@bp.get("/changes.csv", defaults={"ext": "csv"})
@bp.get("/changes.xlsx", defaults={"ext": "xlsx"})
@needs("clients.compare", "reports.changes", "export")
@group_aware
def changes_download(ext: str):
    days = _days()
    summaries = month_changes.across(g.db, scoped_tenants(), days, opens=opens_on, wait=CHANGES_WAIT)
    table = month_changes.across_table(summaries, days)
    audit(g.db, g.user["username"], "rollup_downloaded", None, f"changes-{days}d.{ext}")
    body = (
        tables.to_csv(table)
        if ext == "csv"
        else tables.to_xlsx(
            [table],
            cover=_cover(
                f"What changed in the last {days} days",
                scope().label,
                f"Changes in every client over the last {days} days, most important first.",
            ),
        )
    )
    return file_response(body, _across_name("changes", f"{days}-days"), ext)


def _tenant_changes(t) -> dict:
    """A tenant's Changes page: the last ``days``, or between the ``from`` and ``to`` dates (any two days the
    data reaches back to)."""
    period = as_of.period(g.db, t["id"], request.args.get("from"), request.args.get("to"))
    if period is None:
        days = _days()
        report = month_changes.report_for(g.db, t, days)
        query, slug, title = {"days": days}, f"{days}-days", f"What changed in the last {days} days"
    else:
        days = None
        report = month_changes.build(g.db, t, since=period.since, until=period.until)
        end = report.until if period.end else datetime.now(UTC)
        query = period.query
        slug = f"{period.start.isoformat()}-to-{end:%Y-%m-%d}"
        title = f"What changed from {period.start.day} {period.start:%b %Y} to {end.day} {end:%b %Y}"
    report = month_changes.only(report, opens_on(t["id"]))
    report = month_changes.without_checks(report, left_out_checks(t["id"]))
    report = dataclasses.replace(report, reports=month_changes.by_page(report.reports))
    unchanged = [r for r in report.reports if not r.count and not r.note]
    if is_staff() and report.findings_shown:
        new = said_once.on_new_things(g.db, t["id"], report.new_findings, report.since.strftime(month_changes.ISO))
        report = dataclasses.replace(report, on_new=frozenset(new))
    return {
        "report": report,
        "days": days,
        "period": period,
        "query": query,
        "slug": slug,
        "title": title,
        "earliest": as_of.earliest(g.db, t["id"]),
        "today": datetime.now(UTC).date(),
        "unchanged": unchanged,
        "titles": PROBLEM_NAMES,
        "found": said,
        "found_fixed": said_fixed,
        "areas": _change_areas(report),
        # A period that ends before today opens each report as it was at the end.
        "report_query": (at_end := {"on": period.end.isoformat()} if period and period.end else {}),
        "row_href": lambda key, section, change: _changed_row(t["id"], key, section, change, at_end, report.since),
        "area_reports": month_changes.CHANGE_REPORTS,
        "figure_reports": month_changes.FIGURE_REPORTS,
    }


def _changed_row(tenant_id: int, key: str, section, change, at_end: dict, since: datetime) -> str:
    """Where a changed row opens: its report with only the rows of that name in its table. One that has gone opens the
    report as it was when the period began, which still has it."""
    day = {"on": since.date().isoformat()} if change.kind == "removed" else at_end
    path = url_for("reports.data_report", tenant_id=tenant_id, key=key, **day)
    table = views.slug(section.title)
    view = views.View(filters={(table, views.slug(section.columns[0])): [change.subject]} if change.subject else {})
    return views.link(path, view, views.anchor(table))


def _change_areas(report) -> list[tuple[str, list]]:
    """The reports with changes, under their menu group (Users, Sign-in and MFA, ...), in menu order."""
    groups = enumerate(data_reports.grouped(parts=True))
    order = {key: (i, group.title) for i, group in groups for key, _, _ in group.reports}
    areas: dict[str, list] = {}
    for r in sorted((r for r in report.reports if r.count), key=lambda r: order.get(r.key, (len(order), ""))[0]):
        areas.setdefault(order.get(r.key, (0, "More reports"))[1], []).append(r)
    return list(areas.items())


@bp.get("/tenants/<int:tenant_id>/changes")
@needs("reports.changes")
def tenant_changes(tenant_id: int):
    t = tenant_or_404(tenant_id)
    page = _tenant_changes(t)
    report, period = page["report"], page["period"]
    stays = {"by": "day"} if request.args.get("by") == "day" else {}
    since, until = report.since.date(), report.until.date() if period and period.end else page["today"]
    said = page["title"].removeprefix("What changed ").removeprefix("in ")
    return render_template(
        "tenant_changes.html",
        tenant=t,
        bar=changes_bar.build(
            g.db, t["id"], changes_bar.CHANGES, said[:1].upper() + said[1:], since, until, page["query"], **stays
        ),
        page_rows=views.PAGE_ROWS,
        together=_together(t, page) if is_staff() else None,
        how_fixed=said_once.how_fixed(page["report"].fixed_findings),
        how=said_once.how,
        opens=opens_on(t["id"]),
        **page,
    )


def _together(t, page: dict) -> dict:
    """The key changes by who or what each is about, or by day (``?by=day``), and only those a sentence counted
    (``?only=``)."""
    report, period = page["report"], page["period"]
    every = said_once.things(report.key_changes)
    only = request.args.get("only", "")
    found = said_once.chosen(every, only) if only else every
    about = said_once.heading(only, len(found)) if only else ""
    by_day = request.args.get("by") == "day"
    days, undated = [], []
    if by_day:
        until = report.until.strftime(month_changes.ISO) if period and period.end else None
        changes = [c for thing in found for c in thing.changes]
        since = report.since.strftime(month_changes.ISO)
        days, undated = said_once.days(g.db, t["id"], changes, since, until)
    return {
        "things": said_once.worst_first(found),
        "of": len(every),
        "about": about,  # "" when every one is listed
        "by_day": by_day,
        "days": days,
        "undated": undated,
        "query": {**page["query"], **({"only": only} if about else {})},
    }


@bp.get("/tenants/<int:tenant_id>/changes.pdf")
@needs("reports.changes", "export")
def tenant_changes_pdf(tenant_id: int):
    t = tenant_or_404(tenant_id)
    page = _tenant_changes(t)
    name = tables.filename("changes", page["slug"], t["name"])
    resp = pdf_response("reports/detail.html", name, report=documents.changes(page["report"], page["title"]))
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"changes-{page['slug']}.pdf")
    return resp


@bp.get("/tenants/<int:tenant_id>/changes.csv", defaults={"ext": "csv"})
@bp.get("/tenants/<int:tenant_id>/changes.xlsx", defaults={"ext": "xlsx"})
@needs("reports.changes", "export")
def tenant_changes_download(tenant_id: int, ext: str):
    t = tenant_or_404(tenant_id)
    page = _tenant_changes(t)
    report = page["report"]
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"changes-{page['slug']}.{ext}")
    if ext == "csv":
        body = tables.to_csv(month_changes.all_changes_table(report))
    else:
        body = tables.to_xlsx(
            month_changes.to_tables(report),
            cover=_cover(
                page["title"],
                t["name"],
                f"Changes in {t['name']}'s Microsoft 365 {page['title'].removeprefix('What changed ')}: new and fixed "
                "findings, key changes, and what each report shows differently.",
                tenant_ref=t["tenant_ref"],
                facts=[("Changes", report.total, "")]
                + (
                    [("New findings", len(report.new_findings), ""), ("Fixed findings", len(report.fixed_findings), "")]
                    if report.findings_shown
                    else []
                ),
            ),
        )
    return file_response(body, tables.filename("changes", page["slug"], t["name"]), ext)


# -- CSV for per-tenant reports -------------------------------------------------------


@bp.get("/tenants/<int:tenant_id>/data/<key>.csv")
@needs("export", also=by_report)
def data_report_csv(tenant_id: int, key: str):
    t = tenant_or_404(tenant_id)
    if not exists(key, t["id"]):
        abort(404)
    require(*by_report(key), tenant_id=t["id"])
    day = as_of.day(g.db, t["id"], request.args.get("on"))
    # A table is named by its place, so none is left out here: the place names the same table either way.
    view = defaults.chosen(g.db, key, follow.view_args(t)).view.with_every_table()
    # The page's own rows, so a filter on who matters or what changed keeps the same ones.
    build = answers.build if is_staff() else data_reports.build
    whole = story.strips(t, build(g.db, t, key, as_of=day.as_of, opens=opens_on(t["id"])), day.as_of)
    report = views.apply(lending.added(t, follow.download(t, whole, day), view, day.as_of), view)
    report_tables = data_reports.to_tables(report)
    index = request.args.get("section", 1, type=int)
    if not 1 <= index <= len(report_tables):
        abort(404)
    table = report_tables[index - 1]
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"{key}.csv{lending.in_a_file(report)}")
    # The table is named only when the report has several; a past day is named, as the PDF and workbook are.
    name = tables.filename(key, table.title if len(report_tables) > 1 else "", t["name"], on=day.on)
    return file_response(tables.to_csv(table), name, "csv")


@bp.get("/tenants/<int:tenant_id>/report.csv")
@needs("reports.security", "export")
def review_csv(tenant_id: int):
    """The monthly review's findings, one row per affected account or object, less what the month-end reviewer
    left out, as its page, PDF and workbook are."""
    t = tenant_or_404(tenant_id)
    review = client_review.shown(t, page=False)
    if review is None:
        return client_review.waiting_page(t, file=True)
    report = review.report
    table = tables.Table(
        "Findings",
        ["Severity", "Category", "Check", "Subject", "Detail", "New", "Recommendation"],
        [
            [f.severity, r.category, r.problem, f.subject, f.detail, getattr(f, "new", False), r.recommendation]
            for r in [*report.failing, *report.unavailable]
            for f in r.findings
        ],
    )
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "findings.csv")
    return file_response(tables.to_csv(table), tables.filename("security-review-findings", t["name"]), "csv")
