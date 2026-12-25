"""One page per account (``reports/profile/``) and the People tab that lists them."""

from __future__ import annotations

import re

from flask import Blueprint, Response, abort, g, render_template, request, url_for

from ..db import audit
from ..reports import branding, data_reports, ticket_text
from ..reports import profile as profiles
from . import follow, outages
from .access import current, needs, opens_on, tenant_or_404
from .printing import pdf_response
from .reporting import counted, findings_seen, page_seen

bp = Blueprint("people", __name__)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "account"


def _profile(tenant_id: int, user_id: str):
    t = tenant_or_404(tenant_id)
    # ?leaver=1 shows the leaver checklist for an account whose sign-in is still allowed.
    leaver = request.args.get("leaver") == "1"
    profile = profiles.build(g.db, t, user_id, leaver=leaver, **page_seen(t["id"]))
    if profile is None:
        abort(404)
    profile.name_closed = current().is_staff
    follow.add_to(t, profile, data_reports.user_path(t["id"], user_id), (profile.upn, profile.user.get("mail") or ""))
    return t, profile


@bp.get("/tenants/<int:tenant_id>/users")
@needs("reports.people")
def people(tenant_id: int):
    t = tenant_or_404(tenant_id)
    found = profiles.directory(g.db, t, **findings_seen(t["id"]))
    rows, tiles = found if found else ([], [])
    return render_template("people.html", tenant=t, collected=found is not None, **counted(rows, tiles))


@bp.get("/tenants/<int:tenant_id>/users/<user_id>")
@needs("reports.people")
def person(tenant_id: int, user_id: str):
    t, profile = _profile(tenant_id, user_id)
    here = {"tenant_id": t["id"], "user_id": user_id, "_external": True}
    tickets = {
        "ticket": ticket_text.person(g.db, profile, url_for("people.person", **here)),
        "leaver_ticket": ticket_text.leaver(
            g.db, profile, url_for("people.person", **here, leaver=1, _anchor="part-reclaim")
        ),
    }
    return render_template(
        "user.html", tenant=t, profile=profile, outages=outages.for_person(t, profile.user), **tickets
    )


@bp.get("/tenants/<int:tenant_id>/users/<user_id>.pdf")
@needs("reports.people", "export")
def person_pdf(tenant_id: int, user_id: str):
    t, profile = _profile(tenant_id, user_id)
    resp = pdf_response(
        "reports/detail.html", f"account-{_slug(profile.upn or profile.name)}", report=profile.as_report()
    )
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "user.pdf")
    return resp


@bp.get("/tenants/<int:tenant_id>/users/<user_id>.xlsx")
@needs("reports.people", "export")
def person_xlsx(tenant_id: int, user_id: str):
    t, profile = _profile(tenant_id, user_id)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "user.xlsx")
    return Response(
        data_reports.to_xlsx(profile.as_report(), brand=branding.load(g.db)),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=account-{_slug(profile.upn or profile.name)}.xlsx"},
    )


@bp.get("/tenants/<int:tenant_id>/users/<user_id>/leaver.pdf")
@needs("reports.people", "export")
def leaver_pdf(tenant_id: int, user_id: str):
    """The 'Before you close this account' checklist as a PDF, for the client to sign off."""
    t = tenant_or_404(tenant_id)
    sheet = profiles.leaver_sheet(g.db, t, user_id, opens=opens_on(t["id"]))
    if sheet is None:
        abort(404)
    resp = pdf_response("reports/leaver.html", f"leaver-checklist-{_slug(sheet.upn or sheet.name)}", sheet=sheet)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "leaver.pdf")
    return resp


@bp.get("/tenants/<int:tenant_id>/users/<user_id>/starter.pdf")
@needs("reports.people", "export")
def starter_pdf(tenant_id: int, user_id: str):
    """What's left to set up for a new starter, on one page to work through. Only for whoever can open New starters."""
    t = tenant_or_404(tenant_id)
    sheet = profiles.starter_sheet(g.db, t, user_id, opens_on(t["id"]))
    if sheet is None:
        abort(404)
    resp = pdf_response("reports/starter.html", f"starter-checklist-{_slug(sheet.upn or sheet.name)}", sheet=sheet)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "starter.pdf")
    return resp
