"""Pages for our own checks (``own_checks.py``): made from a report's filter, and how each client does on them.

Who may do what:

* A check is about many clients, so only somebody who manages client groups (``access.manages_groups``) makes, changes
  or deletes one, and only one made from a report they open everywhere: ``_opens_everywhere``. One that isn't is a 404
  to them, and the list only says how many there are.
* A client's page has the checks whose whole report the reader opens at that client. The client's own people see only
  those that are shared with them. Nothing on it says there are others.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import own_check_alerts, own_check_runs, own_checks, standards, tenant_groups
from ..client_portal import plain
from ..db import audit, transaction
from ..findings import NEEDS_OWNER
from ..own_checks import Check, Draft
from ..reports import data_reports, registry
from ..snapshot import TenantSnapshot
from ..text import plural
from . import finding as finding_pages
from .access import (
    access_of,
    can,
    can_see_tenant,
    current,
    is_staff,
    manages_groups,
    needs,
    opens_on,
    refused,
    tenant_or_404,
    visible_tenants,
)

bp = Blueprint("own_checks", __name__)
EXAMPLES = 5  # rows named on the form
ROWS = 50  # findings of one check drawn on a client's page


# -- Who may see which ------------------------------------------------------------------------------


def _manages_or_403() -> None:
    if not manages_groups():
        refused("our own checks")
        abort(403)


def _opens_everywhere(report: str) -> bool:
    """Whether the person opens all of a report, and findings, at every client."""
    held = current().everywhere()
    return report in registry.DECLARED and own_check_alerts.capabilities(report) <= held


def _check_or_404(check_id: int) -> Check:
    _manages_or_403()
    found = own_checks.get(g.db, check_id)
    if found is None or not _opens_everywhere(found.report):
        abort(404)
    return found


def readable(tenant_id: int) -> list[own_checks.Result]:
    """How a client does on the checks the person may read there."""
    return readable_on([tenant_id]).get(tenant_id, [])


def readable_on(tenant_ids: list[int]) -> dict[int, list[own_checks.Result]]:
    """The same for clients the person sees. One with nothing to read isn't in it."""
    out, staff = {}, is_staff()
    for tenant_id, results in own_checks.results(g.db, tenant_ids).items():
        opens = opens_on(tenant_id)
        if can("reports.security", tenant_id):
            out[tenant_id] = [
                r for r in results if (staff or r.check.shared) and registry.opens_all(r.check.report, opens)
            ]
    return {t: found for t, found in out.items() if found}


def count(tenant_id: int) -> int | None:
    """How many findings of our own checks are open there, for the Findings tabs, or None with no check to show."""
    found = readable(tenant_id)
    return sum(len(r.open) for r in found) if found else None


def holders(tenant_id: int, report: str) -> list:
    """Who can look after an accepted risk of a check: those on the team who can open it."""
    wanted = own_check_alerts.capabilities(report)
    return [
        u
        for u in finding_pages.holders(tenant_id)
        if can_see_tenant(g.db, u, tenant_id) and access_of(u, g.db).can_all(wanted, tenant_id)
    ]


def can_make(report: str) -> bool:
    """Whether a report page offers making a check of what it shows."""
    return is_staff() and manages_groups() and _opens_everywhere(report)


@bp.app_context_processor
def _offered() -> dict:
    return {"can_make_check": can_make, "own_check_count": count}


# -- The checks -------------------------------------------------------------------------------------


@bp.get("/admin/own-checks")
@needs("clients.manage")
def index():
    _manages_or_403()
    kept = own_checks.every(g.db)
    shown = [c for c in kept if _opens_everywhere(c.report)]
    by_check: dict[int, list[own_checks.Result]] = {}
    for results in own_checks.results(g.db, [t["id"] for t in _clients()]).values():
        for r in results:
            by_check.setdefault(r.check.id, []).append(r)
    return render_template(
        "own_checks.html",
        checks=[(c, _tally(by_check.get(c.id, []))) for c in shown],
        titles=_titles(),
        hidden=len(kept) - len(shown),
    )


def _clients() -> list:
    return [t for t in visible_tenants(g.db, g.user) if t["enabled"]]


def _tally(results: list[own_checks.Result]) -> dict[str, int]:
    out = dict.fromkeys(own_checks.LABELS, 0)
    for r in results:
        out[r.state] += 1
    return out


def _titles() -> dict[str, str]:
    return {key: title for key, (title, *_) in data_reports.REPORTS.items()}


@bp.get("/admin/own-checks/<int:check_id>")
@needs("clients.manage")
def one(check_id: int):
    """One check, and how every client it's for does on it."""
    check = _check_or_404(check_id)
    clients = {t["id"]: t for t in _clients()}
    found = own_checks.results(g.db, list(clients))
    rows = [(clients[t], r) for t, results in found.items() for r in results if r.check.id == check.id]
    order = list(own_checks.LABELS)
    rows.sort(key=lambda x: (order.index(x[1].state), -len(x[1].open), x[0]["name"].casefold()))
    return render_template(
        "own_check.html",
        check=check,
        rows=rows,
        tally=_tally([r for _, r in rows]),
        words=own_check_runs.words(check.query),
        title_of_report=_titles().get(check.report, check.report),
        removes=_removes(check),
        filtered={t["id"]: _report_link(t["id"], check) for t, _ in rows},
    )


def _removes(check: Check) -> str:
    """What deleting a check takes with it, counted."""
    n = g.db.execute(
        "SELECT SUM(resolved_at IS NULL) AS open, SUM(resolved_at IS NOT NULL) AS fixed,"
        " SUM(resolved_at IS NULL AND accepted_at IS NOT NULL) AS accepted FROM own_findings WHERE check_id = ?",
        (check.id,),
    ).fetchone()
    if not (n["open"] or n["fixed"]):
        said = "It has found nothing"
    else:
        said = f"What it found goes with it: {n['open']:,} open and {n['fixed']:,} fixed"
    if n["accepted"]:
        said += f", with the reasons given for {plural(n['accepted'], 'accepted risk')}"
    if held := [s.name for s in standards.every(g.db) if check.key in s.checks]:
        said += f". It's taken out of {', '.join(held)}"
    return said


def _report_link(tenant_id: int, check: Check) -> str:
    """The report with the check's filter, at one client."""
    page = url_for("reports.data_report", tenant_id=tenant_id, key=registry.main_of(check.report))
    return f"{page}?{check.query}#t-{check.table}"


# -- Making and changing one --------------------------------------------------------------------------


class Source:
    """The filter a check is being made from: a report page's, at one client."""

    def __init__(self, args):
        """Read from the form or the address, and from nothing else: the report itself is built again."""
        tenant_id = args.get("tenant", "")
        self.tenant = tenant_or_404(int(tenant_id) if tenant_id.isdecimal() else 0)
        self.page = args.get("report", "")
        self.view = args.get("q", "")[:8000]
        if self.page not in registry.DECLARED or self.page in registry.hidden(g.db, self.tenant):
            abort(404)
        filtered = own_check_runs.filtered_tables(self.view)
        self.table = args.get("table", "")
        if self.table not in filtered:
            self.table = filtered[0] if filtered else ""
        self.tables = filtered
        self.report = registry.owner_of(self.page, self.table)  # the page can show another report's tables too
        if not _opens_everywhere(self.report):
            abort(404)
        self.query = own_check_runs.only_filter(self.view, self.table).query()
        built = own_check_runs.build(g.db, self.tenant, self.report, datetime.now(UTC))
        self.problem = built.problem or own_check_runs.why_not(built.report, self.view, self.table)
        self.table_title, self.columns, self.look = "", {}, None
        if not self.problem:
            self.table_title = own_check_runs.table_title(built.report, self.table)
            self.columns = own_check_runs.columns_of(built.report, self.query, self.table)
            check = self.as_check()
            self.look = own_check_runs.look(check, built, TenantSnapshot(g.db, self.tenant).has)

    def as_check(self) -> Check:
        return Check(
            *(0, "", "", "low", "", self.report, self.table, self.table_title, self.query, self.columns),
            *(True, (), False, False, 1, "", ""),
        )

    @property
    def args(self) -> dict[str, str]:
        return {"tenant": str(self.tenant["id"]), "report": self.page, "q": self.view, "table": self.table}

    @property
    def back(self) -> str:
        page = url_for("reports.data_report", tenant_id=self.tenant["id"], key=self.page)
        return f"{page}?{self.view}" if self.view else page


@bp.route("/admin/own-checks/new", methods=["GET", "POST"])
@needs("clients.manage")
def new():
    """Name a check and say who it's for. It comes from a report page, with its filter in the address."""
    _manages_or_403()
    args = request.form if request.method == "POST" else request.args
    if not args.get("report"):
        return redirect(url_for("own_checks.index"))
    source = Source(args)
    if request.method == "POST" and not source.problem:
        return _save(None, source)
    return _form(None, source, Draft(everyone=True))


@bp.route("/admin/own-checks/<int:check_id>/edit", methods=["GET", "POST"])
@needs("clients.manage")
def edit(check_id: int):
    """Change a check. With a filter in the address it's what the check looks for from now on."""
    check = _check_or_404(check_id)
    args = request.form if request.method == "POST" else request.args
    source = Source(args) if args.get("report") else None
    if request.method == "POST" and not (source and source.problem):
        return _save(check, source)
    return _form(check, source, _draft_of(check))


def _draft_of(check: Check) -> Draft:
    return Draft(
        check.title,
        check.problem,
        check.severity,
        check.advice,
        check.report,
        check.table,
        check.table_title,
        check.query,
        check.columns,
        check.everyone,
        {gid for gid, _ in check.groups},
        check.alerts,
        check.shared,
    )


def _form(check: Check | None, source: Source | None, draft: Draft, problem: str = ""):
    report = source.report if source else check.report
    table = source.table_title or source.table if source else check.table_title
    some = _clients()
    page = render_template(
        "own_check_edit.html",
        check=check,
        source=source,
        draft=draft,
        problem=problem,
        report_title=_titles().get(report, report),
        table_title=table,
        words=own_check_runs.words(source.query if source else check.query),
        examples=source.look.rows[:EXAMPLES] if source and source.look else [],
        severities=own_checks.SEVERITIES,
        all_groups=tenant_groups.all_groups(g.db),
        instead=[
            c for c in own_checks.every(g.db) if source and c.report == source.report and _opens_everywhere(c.report)
        ]
        if check is None
        else [],
        again=_report_link(some[0]["id"], check) if check and some else "",
        portal_report=_titles().get(report, report),
        name_max=own_checks.NAME_MAX,
        advice_max=own_checks.ADVICE_MAX,
    )
    return page, 400 if problem else 200


def _save(check: Check | None, source: Source | None):
    draft = _draft_of(check) if check else Draft()
    form = request.form
    draft.title = plain(form.get("title", ""), own_checks.NAME_MAX).replace("\n", " ")
    draft.problem = plain(form.get("problem", ""), own_checks.NAME_MAX).replace("\n", " ")
    draft.advice = plain(form.get("advice", ""), own_checks.ADVICE_MAX)
    draft.severity = form.get("severity", "")
    draft.everyone = form.get("who") != "groups"
    draft.groups = {int(x) for x in form.getlist("groups") if x.isdecimal()}
    draft.alerts, draft.shared = form.get("alerts") == "1", form.get("shared") == "1"
    if source:
        draft.report, draft.table, draft.table_title = source.report, source.table, source.table_title
        draft.query, draft.columns = source.query, source.columns
    with transaction(g.db):
        problem = own_checks.problem_with(g.db, draft, check.id if check else None)
        if not problem and not draft.everyone and not draft.groups:
            problem = "Tick at least one client group, or choose every client."
        if not problem:
            before = own_checks.get(g.db, check.id) if check else None
            if check and before is None:
                abort(404)
            check_id, said = own_checks.save(g.db, draft, g.user["username"], before)
            if said:
                audit(g.db, g.user["username"], "own_check_updated" if check else "own_check_created", detail=said)
                own_check_runs.queue(g.db, check_id, g.user["username"])
    if problem:
        return _form(check, source, draft, problem)
    flash(
        f"Saved “{draft.title}”. Each client it's for is being looked at now, and after every collection."
        if said
        else "Nothing was changed.",
        "success",
    )
    return redirect(url_for("own_checks.one", check_id=check_id))


@bp.post("/admin/own-checks/<int:check_id>/delete")
@needs("clients.manage")
def delete(check_id: int):
    check = _check_or_404(check_id)
    with transaction(g.db):
        own_checks.remove(g.db, check)
        audit(g.db, g.user["username"], "own_check_deleted", detail=check.title)
    flash(f"Deleted “{check.title}”, with everything it found.", "success")
    return redirect(url_for("own_checks.index"))


# -- One client -------------------------------------------------------------------------------------------


@bp.get("/tenants/<int:tenant_id>/own-checks")
@needs("reports.security")
def client(tenant_id: int):
    """How one client does on our own checks: beside its findings, and never counted with them."""
    tenant = tenant_or_404(tenant_id)
    found = readable(tenant_id)
    if not found and not is_staff():
        abort(404)
    order = list(own_checks.LABELS)
    found.sort(key=lambda r: order.index(r.state))
    accepts = is_staff() and can("findings.manage", tenant_id)
    return render_template(
        "tenant_own_checks.html",
        tenant=tenant,
        results=found,
        open_count=sum(len(r.open) for r in found),
        rows=ROWS,
        titles=_titles(),
        links={r.check.id: _report_link(tenant_id, r.check) for r in found},
        manages={r.check.id for r in found if can_make(r.check.report)},
        accepts=accepts,
        holders={r.check.report: holders(tenant_id, r.check.report) for r in found if r.open and accepts},
        must_have=NEEDS_OWNER,
        first_review_day=finding_pages.first_review_day(),
        makes=manages_groups() if is_staff() else False,
    )


def _finding_or_404(finding_id: int):
    """An open finding and its result, for somebody who may read its check at that client."""
    row = own_checks.finding(g.db, finding_id)
    if row is None:
        abort(404)
    tenant_or_404(row["tenant_id"])
    result = next((r for r in readable(row["tenant_id"]) if r.check.id == row["check_id"]), None)
    if result is None or not any(f["id"] == finding_id for f in (*result.open, *result.accepted)):
        abort(404)  # not theirs to read, fixed since, or of an earlier version of the check
    return row, result.check


def _to(row):
    return redirect(url_for("own_checks.client", tenant_id=row["tenant_id"]) + f"#check-{row['check_id']}")


@bp.post("/own-findings/<int:own_finding_id>/accept")
@needs("findings.manage", kind="staff")
def accept(own_finding_id: int):
    """Accept a risk, as for a built-in check: a reason always, and an owner and a review date for a serious one."""
    row, check = _finding_or_404(own_finding_id)
    note = plain(request.form.get("note", ""), own_checks.NOTE_MAX).replace("\n", " ")
    until, asked = request.form.get("until", "").strip(), request.form.get("owner", "").strip()
    owner = next((u for u in holders(row["tenant_id"], check.report) if str(u["id"]) == asked), None)
    missing = [w for w, has in (("an owner", owner), ("a review date", until)) if not has]
    if not note:
        flash("Give a reason for accepting the risk.", "error")
    elif asked and owner is None:
        flash("Pick an owner who can open this check at this client.", "error")
    elif until and not _later(until):
        flash("The review date has to be a real date after today.", "error")
    elif check.severity in NEEDS_OWNER and missing:
        flash(f"Nothing was accepted: a {check.severity} risk needs {' and '.join(missing)}.", "error")
    else:
        when = f"{until}T00:00:00Z" if until else None
        with transaction(g.db):
            own_checks.accept(g.db, row["id"], g.user["username"], note, when, owner["id"] if owner else None)
            audit(
                g.db, g.user["username"], "own_finding_accepted", row["tenant_id"], f"{check.title}: {row['subject']}"
            )
        flash("Risk accepted. It stays on this page, under the check.", "success")
    return _to(row)


def _later(day: str) -> bool:
    try:
        return date.fromisoformat(day).isoformat() == day and day >= finding_pages.first_review_day()
    except ValueError:
        return False


@bp.post("/own-findings/<int:own_finding_id>/unaccept")
@needs("findings.manage", kind="staff")
def unaccept(own_finding_id: int):
    row, check = _finding_or_404(own_finding_id)
    with transaction(g.db):
        own_checks.unaccept(g.db, row["id"])
        audit(g.db, g.user["username"], "own_finding_unaccepted", row["tenant_id"], f"{check.title}: {row['subject']}")
    return _to(row)
