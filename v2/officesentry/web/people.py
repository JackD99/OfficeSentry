"""One page per account (``reports/profile/``) and the People tab that lists them."""

from __future__ import annotations

import re

from flask import Blueprint, Response, abort, g, render_template, request, url_for

from ..db import audit
from ..reports import branding, data_reports, everyone, glance, problems, ticket_text
from ..reports import profile as profiles
from ..reports.tables import filename
from . import follow, leaving, outages, recent, story
from .access import current, needs, opens_on, tenant_or_404
from .printing import file_response, pdf_response
from .reporting import answer_first, counted, findings_seen, page_seen

bp = Blueprint("people", __name__)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "account"


def _profile(tenant_id: int, user_id: str, dated: bool = False):
    t = tenant_or_404(tenant_id)
    # ?leaver=1 shows the leaver checklist for an account whose sign-in is still allowed. With ``dated`` a leaving date
    # does too: on the page alone, since a file somebody passes on would say that they're leaving.
    leaver = request.args.get("leaver") == "1" or (dated and leaving.is_leaving(t, user_id))
    profile = profiles.build(g.db, t, user_id, leaver=leaver, **page_seen(t["id"]))
    if profile is None:
        abort(404)
    profile.name_closed = current().is_staff
    follow.add_to(t, profile, data_reports.user_path(t["id"], user_id), (profile.upn, profile.user.get("mail") or ""))
    problems.once(profile)
    return t, profile


@bp.get("/tenants/<int:tenant_id>/users")
@needs("reports.people")
def people(tenant_id: int):
    t = tenant_or_404(tenant_id)
    found = profiles.directory(g.db, t, **findings_seen(t["id"]))
    rows, tiles = found if found else ([], [])
    return render_template("people.html", tenant=t, collected=found is not None, **counted(rows, tiles))


def _everyone(tenant_id: int):
    t = tenant_or_404(tenant_id)
    report = everyone.build(g.db, t, staff=current().is_staff, **page_seen(t["id"]))
    if report is None:
        abort(404)
    return t, report


@bp.get("/tenants/<int:tenant_id>/users.pdf")
@needs("reports.people", "export")
def everyone_pdf(tenant_id: int):
    """Everybody in one document: the picture, who needs attention, and a line for each person."""
    t, report = _everyone(tenant_id)
    resp = pdf_response("reports/everyone.html", filename("everyone", t["name"]), report=report, few=everyone.few)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "users.pdf")
    return resp


@bp.get("/tenants/<int:tenant_id>/users.xlsx")
@needs("reports.people", "export")
def everyone_xlsx(tenant_id: int):
    t, report = _everyone(tenant_id)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "users.xlsx")
    body = data_reports.to_xlsx(report.as_report(), brand=branding.load(g.db))
    return file_response(body, filename("everyone", t["name"]), "xlsx")


@bp.get("/tenants/<int:tenant_id>/users/<user_id>")
@needs("reports.people")
def person(tenant_id: int, user_id: str):
    t, profile = _profile(tenant_id, user_id, dated=True)
    recent.looked_up("person", profile.user["_id"])
    here = {"tenant_id": t["id"], "user_id": user_id, "_external": True}
    # Like a download, the summary says somebody's a leaver only when their account is closed or somebody asked for it.
    leaver = request.args.get("leaver") == "1" or not profile.user.get("accountEnabled")
    tickets = {
        "ticket": ticket_text.person(g.db, profile, url_for("people.person", **here), leaver=leaver),
        "leaver_ticket": ticket_text.leaver(
            g.db, profile, url_for("people.person", **here, leaver=1, _anchor="part-reclaim")
        ),
    }
    return render_template(
        "user.html",
        tenant=t,
        profile=profile,
        outages=outages.for_person(t, profile.user),
        leaving=leaving.shown(t, profile),
        lasting=story.lasting(t, "person", profile.user_id),
        **answer_first(profile, glance.person(profile)),
        **tickets,
    )


@bp.get("/tenants/<int:tenant_id>/users/<user_id>.pdf")
@needs("reports.people", "export")
def person_pdf(tenant_id: int, user_id: str):
    t, profile = _profile(tenant_id, user_id)
    name = f"account-{_slug(profile.upn or profile.name)}"
    resp = pdf_response("reports/person.html", name, profile=profile, brief=profiles.brief(profile))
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
