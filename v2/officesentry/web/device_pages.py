"""One page per device (``reports/device_page.py``), which every device's name opens. The Devices report lists them."""

from __future__ import annotations

import re

from flask import Blueprint, Response, abort, g, render_template

from ..db import audit
from ..reports import branding, data_reports, device_page, documents, glance, problems
from . import follow, recent, story
from .access import needs, tenant_or_404
from .printing import pdf_response
from .reporting import answer_first, page_seen, ticket_for

bp = Blueprint("device_pages", __name__)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "device"


def _page(tenant_id: int, device_id: str):
    t = tenant_or_404(tenant_id)
    page = device_page.build(g.db, t, device_id, **page_seen(t["id"]))
    if page is None:
        abort(404)
    follow.add_to(t, page, page.path)
    problems.once(page)
    return t, page


@bp.get("/tenants/<int:tenant_id>/devices/<device_id>")
@needs("reports.devices")
def device(tenant_id: int, device_id: str):
    t, page = _page(tenant_id, device_id)
    recent.looked_up("device", page.object_id)
    return render_template(
        "object_page.html",
        tenant=t,
        page=page,
        tab="data",
        ticket=ticket_for(page),
        lasting=story.lasting(t, "device", page.object_id),
        **answer_first(page, glance.device(page)),
    )


@bp.get("/tenants/<int:tenant_id>/devices/<device_id>.pdf")
@needs("reports.devices", "export")
def device_pdf(tenant_id: int, device_id: str):
    t, page = _page(tenant_id, device_id)
    resp = pdf_response("reports/detail.html", f"device-{_slug(page.name)}", report=documents.thing(page))
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "device.pdf")
    return resp


@bp.get("/tenants/<int:tenant_id>/devices/<device_id>.xlsx")
@needs("reports.devices", "export")
def device_xlsx(tenant_id: int, device_id: str):
    t, page = _page(tenant_id, device_id)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "device.xlsx")
    return Response(
        data_reports.to_xlsx(page.as_report(), brand=branding.load(g.db)),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=device-{_slug(page.name)}.xlsx"},
    )
