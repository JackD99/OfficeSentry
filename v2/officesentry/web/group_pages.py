"""One page per group or team (``reports/group_page.py``) and the Groups and teams page that lists them."""

from __future__ import annotations

import re

from flask import Blueprint, Response, abort, g, render_template

from ..db import audit
from ..reports import branding, data_reports, documents, glance, group_page, problems
from . import follow, story
from .access import needs, tenant_or_404
from .printing import pdf_response
from .reporting import answer_first, counted, findings_seen, page_seen, ticket_for

bp = Blueprint("group_pages", __name__)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "group"


def _page(tenant_id: int, gid: str):
    t = tenant_or_404(tenant_id)
    page = group_page.build(g.db, t, gid, **page_seen(t["id"]))
    if page is None:
        abort(404)
    follow.add_to(t, page, page.path)
    problems.once(page)
    return t, page


@bp.get("/tenants/<int:tenant_id>/groups")
@needs("reports.people")
def groups(tenant_id: int):
    t = tenant_or_404(tenant_id)
    found = group_page.directory(g.db, t, **findings_seen(t["id"]))
    rows, tiles = found if found else ([], [])
    return render_template("groups_list.html", tenant=t, collected=found is not None, **counted(rows, tiles))


@bp.get("/tenants/<int:tenant_id>/groups/<gid>")
@needs("reports.people")
def group(tenant_id: int, gid: str):
    t, page = _page(tenant_id, gid)
    return render_template(
        "object_page.html",
        tenant=t,
        page=page,
        tab="group_pages",
        ticket=ticket_for(page),
        lasting=story.lasting(t, "group", page.object_id),
        **answer_first(page, glance.group(page)),
    )


@bp.get("/tenants/<int:tenant_id>/groups/<gid>.pdf")
@needs("reports.people", "export")
def group_pdf(tenant_id: int, gid: str):
    t, page = _page(tenant_id, gid)
    resp = pdf_response("reports/detail.html", f"group-{_slug(page.name)}", report=documents.thing(page))
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "group.pdf")
    return resp


@bp.get("/tenants/<int:tenant_id>/groups/<gid>.xlsx")
@needs("reports.people", "export")
def group_xlsx(tenant_id: int, gid: str):
    t, page = _page(tenant_id, gid)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "group.xlsx")
    return Response(
        data_reports.to_xlsx(page.as_report(), brand=branding.load(g.db)),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=group-{_slug(page.name)}.xlsx"},
    )
