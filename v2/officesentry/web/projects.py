"""Recommended projects: work each client's tenant shows they need, for account managers."""

from __future__ import annotations

from datetime import UTC, datetime

from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from .. import projects
from ..db import audit, transaction
from ..reports import precomputed, tables
from ..snapshot import TenantSnapshot
from ..text import plural
from . import first_rows, saving
from .access import can, needs, tenant_or_404, visible_tenants
from .across import _across_name, _cover
from .groups import as_page, group_aware, scope, scoped_tenants
from .printing import file_response, pdf_response

bp = Blueprint("projects", __name__)


ORDER = ("agreed", "proposed", "suggested")  # what was sold first, then what waits on the client, then ideas


def _filters():
    """The project and the status shown: every open one without a status, or the declined ones."""
    project = request.args.get("project", "")
    project = projects.MERGED.get(project, project)  # links to a project since folded into a bigger one
    status = "declined" if request.args.get("view") == "declined" else request.args.get("status", "")
    return (project if project in projects.PROJECTS else ""), (status if status in projects.STATUSES else "")


def _words(row) -> str:
    """What a row of the list is searched by: its client, its project and why."""
    _status, tenant, rec = row
    return " ".join([tenant["name"], rec.project.title, *(r.headline for r in rec.reasons)])


def _first(data: projects.Pipeline, project: str, statuses) -> tuple[first_rows.Shown, list]:
    """The rows the page draws, and the same under their status as [(status, how many it has, [(client, project)])]:
    some of each status, so a long one doesn't hide the ones after it."""
    rows = [(s, t, rec) for s in statuses for t, rec in data.items(project, s)]
    shown = first_rows.take("projects-table", rows, first_rows.PROJECTS, _words, among=lambda row: row[0])
    count = {s: data.count(project, s) for s in statuses}
    groups = [(s, count[s], [(t, rec) for at, t, rec in shown.rows if at == s]) for s in statuses]
    return shown, [g for g in groups if g[2]]


def _to_propose(data: projects.Pipeline) -> int | None:
    return None if data.pending else data.count("", "suggested")


@as_page("projects.index")
def waiting() -> tuple[int, str] | None:
    """How many are still to propose, or None while some client's are being worked out."""
    if "to_propose" not in g:
        g.to_propose = _to_propose(projects.pipeline(g.db, scoped_tenants(), wait=0))
    if (n := g.to_propose) is None:
        return None
    return n, f"{plural(n, 'project')} to propose"


@bp.get("/projects")
@needs("projects.view", "clients.compare")
@group_aware
def index():
    project, status = _filters()
    data = projects.pipeline(g.db, scoped_tenants(), wait=precomputed.ROWS_WAIT)
    g.to_propose = _to_propose(data)  # for the link to this page
    shown, groups = _first(data, project, [status] if status else ORDER)
    return render_template(
        "projects.html",
        data=data,
        shown=shown,
        groups=groups,
        words=_words,
        project=project,
        status=status,
        order=ORDER,
        catalog=projects.CATALOG,
        statuses=projects.STATUSES,
    )


@bp.get("/projects.csv", defaults={"ext": "csv"})
@bp.get("/projects.xlsx", defaults={"ext": "xlsx"})
@needs("projects.view", "clients.compare", "export")
@group_aware
def download(ext: str):
    project, status = _filters()
    data = projects.pipeline(g.db, scoped_tenants())
    table = projects.to_table(data.items(project, status))
    audit(g.db, g.user["username"], "projects_downloaded", None, f"projects.{ext}")
    body = (
        tables.to_csv(table)
        if ext == "csv"
        else tables.to_xlsx(
            [table],
            cover=_cover(
                "Recommended projects",
                scope().label,
                "Projects each client's Microsoft 365 data shows they need, and where each one stands.",
                facts=[("Clients with a recommendation", data.tenants_with, ""), ("Projects", len(table.rows), "")],
            ),
        )
    )
    return file_response(body, _across_name("projects"), ext)


@bp.get("/tenants/<int:tenant_id>/projects")
@needs("projects.view")
def tenant(tenant_id: int):
    t = tenant_or_404(tenant_id)
    snap = TenantSnapshot(g.db, t)
    found = projects.assess(g.db, t, snap=snap)
    return render_template(
        "tenant_projects.html",
        tenant=t,
        recs=found.projects,
        quick=found.quick_fixes,
        quick_hours=projects.effort_label(found.quick_hours),
        tenant_has_data=bool(snap.runs),
        statuses=projects.STATUSES,
        min_hours=projects.MIN_HOURS,
    )


@bp.get("/tenants/<int:tenant_id>/projects.pdf")
@needs("projects.view", "export")
def pdf(tenant_id: int):
    """The client-facing proposal: every recommendation they haven't declined, without staff notes."""
    t = tenant_or_404(tenant_id)
    recs = [r for r in projects.recommend(g.db, t) if r.status != "declined"]
    resp = pdf_response(
        "reports/projects.html",
        f"recommended-projects-{tables.slug(t['name'])}",
        tenant=t,
        recs=recs,
        today=datetime.now(UTC),
    )
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "projects.pdf")
    return resp


@bp.post("/tenants/<int:tenant_id>/projects/<key>")
@needs("projects.manage")
def set_status(tenant_id: int, key: str):
    t = tenant_or_404(tenant_id)
    status = request.form.get("status", "")
    if key not in projects.PROJECTS or status not in projects.STATUSES:
        abort(400)
    note = request.form.get("note", "").strip()[:500]
    projects.set_status(g.db, t["id"], key, status, note, g.user["username"])
    audit(g.db, g.user["username"], "project_status_changed", t["id"], f"{key}: {status}")
    said = f"{projects.PROJECTS[key].title}: {projects.STATUSES[status]}."
    if request.form.get("back") == "all":
        # As much of the list as was open, so the row is still where it was.
        rows = request.form.getlist("rows")[:5]
        back = redirect(url_for("projects.index", project=request.form.get("project") or None, rows=rows))
        return saving.answer(f"{t['name']}, {said}", back)
    return saving.answer(said, redirect(url_for("projects.tenant", tenant_id=t["id"]) + f"#project-{key}"))


MOST = 500  # projects changed at once


@bp.post("/projects/status")
@needs("projects.manage", kind="staff")
def set_many():
    """Give the ticked projects (``pick``: a client's id, the project) one status, at the clients whose projects the
    person may change. Undo sends each with the status it had (``12:mfa:proposed``). Notes stay as they were."""
    to = request.form.get("status", "")
    mine = {t["id"]: t for t in visible_tenants(g.db, g.user) if can("projects.manage", t["id"])}
    wanted = {}
    for pick in request.form.getlist("pick")[:MOST]:
        tenant_id, _, rest = pick.partition(":")
        key, _, was = rest.partition(":")
        status = was or to
        if (
            tenant_id.isdecimal()
            and int(tenant_id) in mine
            and key in projects.PROJECTS
            and status in projects.STATUSES
        ):
            wanted[(int(tenant_id), key)] = status
    back = redirect(url_for("projects.index", rows=request.form.getlist("rows")[:5]))
    if not wanted:
        return saving.answer("Tick the projects to change, and pick what to mark them as.", back, ok=False)
    with transaction(g.db):
        kept = projects.notes(g.db, {t for t, _ in wanted})
        for (tenant_id, key), status in wanted.items():
            projects.set_status(g.db, tenant_id, key, status, kept.get((tenant_id, key), ""), g.user["username"])
            audit(g.db, g.user["username"], "project_status_changed", tenant_id, f"{key}: {status}")
    n, at = len(wanted), len({t for t, _ in wanted})
    marked = f" marked as {projects.STATUSES[to].lower()}" if set(wanted.values()) == {to} else " put back as they were"
    return saving.answer(f"{plural(n, 'project')} at {plural(at, 'client')}{marked}.", back)
