"""One page per mailbox (``reports/mailbox_page.py``) and the Mailboxes page that lists them."""

from __future__ import annotations

import re

from flask import Blueprint, Response, abort, g, render_template

from ..db import audit
from ..reports import branding, data_reports, documents, glance, mailbox_page, problems
from . import story
from .access import needs, tenant_or_404
from .printing import pdf_response
from .reporting import answer_first, counted, findings_seen, page_seen, ticket_for

bp = Blueprint("mailboxes", __name__)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "mailbox"


def _page(tenant_id: int, mailbox_id: str):
    t = tenant_or_404(tenant_id)
    page = mailbox_page.build(g.db, t, mailbox_id, **page_seen(t["id"]))
    if page is None:
        abort(404)
    problems.once(page)
    return t, page


@bp.get("/tenants/<int:tenant_id>/mailboxes")
@needs("reports.email")
def mailboxes(tenant_id: int):
    t = tenant_or_404(tenant_id)
    found = mailbox_page.directory(g.db, t, **findings_seen(t["id"]))
    rows, tiles = found if found else ([], [])
    return render_template("mailboxes.html", tenant=t, collected=found is not None, **counted(rows, tiles))


@bp.get("/tenants/<int:tenant_id>/mailboxes/<mailbox_id>")
@needs("reports.email")
def mailbox(tenant_id: int, mailbox_id: str):
    t, page = _page(tenant_id, mailbox_id)
    return render_template(
        "object_page.html",
        tenant=t,
        page=page,
        tab="mailboxes",
        ticket=ticket_for(page),
        lasting=story.lasting(t, "mailbox", page.object_id),
        **answer_first(page, glance.mailbox(page)),
    )


@bp.get("/tenants/<int:tenant_id>/mailboxes/<mailbox_id>.pdf")
@needs("reports.email", "export")
def mailbox_pdf(tenant_id: int, mailbox_id: str):
    t, page = _page(tenant_id, mailbox_id)
    resp = pdf_response(
        "reports/detail.html", f"mailbox-{_slug(page.subtitle or page.name)}", report=documents.thing(page)
    )
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "mailbox.pdf")
    return resp


@bp.get("/tenants/<int:tenant_id>/mailboxes/<mailbox_id>.xlsx")
@needs("reports.email", "export")
def mailbox_xlsx(tenant_id: int, mailbox_id: str):
    t, page = _page(tenant_id, mailbox_id)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "mailbox.xlsx")
    return Response(
        data_reports.to_xlsx(page.as_report(), brand=branding.load(g.db)),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=mailbox-{_slug(page.subtitle or page.name)}.xlsx"},
    )
