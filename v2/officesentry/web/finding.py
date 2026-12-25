"""Acting on a finding: the sheet beside the Findings tab, and what staff do from it.

The sheet (``reports/finding_sheet.py``) opens from a row of the Findings tab, as a page of its own
(``reports.finding``, so a link to it works and phones get it first) or in place (``finding.sheet``, the
same aside fetched by ``static/findings.js``). From it staff copy the ticket text, email the client's
contact from their own mail app (a ``mailto:`` link: Office Sentry sends nothing), accept the risk, keep a
note, hand the finding to a colleague and say when it should be done or that it's in hand (``my_work.py``).
Notes and hand-offs are ``findings`` columns (migration 0048),
staff-only, and never reach a client's reports, PDFs, emails or pages. Nothing is written to a tenant.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import client_portal, delivery, findings, formatting, home, jobs
from ..db import audit, transaction
from ..formatting import day
from ..reports import finding_sheet, findings_report
from . import public_demo
from .access import access_of, can, can_open, can_see_tenant, is_staff, needs, opens_on, tenant_or_404, visible_tenants
from .reporting import left_out_checks

bp = Blueprint("finding", __name__)


def finding_or_404(finding_id: int, tenant_id: int | None = None):
    """The finding, if the signed-in person may see its client (and it is ``tenant_id``'s, when given). A client
    account doesn't open one the month's reviewer left out of the client's copy."""
    row = g.db.execute("SELECT * FROM findings WHERE id = ?", (finding_id,)).fetchone()
    if row is None or (tenant_id is not None and row["tenant_id"] != tenant_id):
        abort(404)
    tenant = tenant_or_404(row["tenant_id"])
    if row["rule_key"] in left_out_checks(tenant["id"]):
        abort(404)
    return tenant, row


def holders(tenant_id: int, capability: str = "reports.security") -> list:
    """Enabled staff accounts a finding on this client can be handed to: those who see the client and open
    its findings there (or, for another line on Today, hold ``capability`` there). Nobody else is offered,
    and ``hand`` refuses anyone else."""
    rows = g.db.execute(
        "SELECT * FROM users WHERE role <> 'client' AND disabled = 0 ORDER BY username COLLATE NOCASE"
    ).fetchall()
    return [u for u in rows if can_see_tenant(g.db, u, tenant_id) and access_of(u, g.db).can(capability, tenant_id)]


def sheet_for(tenant, row) -> dict:
    """Everything ``_finding_sheet.html`` draws for this finding, for the signed-in person."""
    staff = is_staff()
    others = [t for t in visible_tenants(g.db, g.user) if t["id"] != tenant["id"]] if can("clients.compare") else []
    sheet = finding_sheet.build(
        g.db,
        tenant,
        row,
        others=others,
        staff=staff,
        opens=opens_on(tenant["id"]),
        beside=_open_here(tenant["id"], datetime.now(UTC)),
        link=url_for("reports.finding", tenant_id=tenant["id"], finding_id=row["id"], _external=True),
    )
    manages = can("findings.manage", tenant["id"])
    contacts = delivery.tenant_contacts(g.db, tenant["id"]) if staff and can("emails.view", tenant["id"]) else []
    return {
        "sheet": sheet,
        "finding": row,
        "manages": manages,
        "contacts": [(c, sheet.email(c)) for c in contacts],
        "holders": holders(tenant["id"]) if manages else [],
        "holder": home.usernames(g.db, {row["handed_to"]} if staff else set()).get(row["handed_to"], ""),
        "may_date": staff and (manages or row["handed_to"] == g.user["id"]) and not public_demo.active(g.db),
        "first_day": datetime.now(formatting.current().tz).date().isoformat(),
        "adds_contacts": staff
        and can("emails.manage", tenant["id"])
        and can_open("email.tenant_emails", tenant_id=tenant["id"]),
        "first_review_day": first_review_day(),
        "accept_needs": findings.acceptance_needs(g.db, row) if manages else "",
        "accept_must": row["severity"] in findings.NEEDS_OWNER,
        "accept_until": (row["accepted_until"] or "")[:10],
        "accept_reason": row["accepted_note"] or (_kept_by_client(tenant["id"], row["rule_key"]) if manages else ""),
    }


def _open_here(tenant_id: int, now: datetime) -> list:
    """The client's open findings the signed-in person sees, without accepted risks: the open ones the page counts."""
    rows = findings.open_findings(g.db, tenant_id, left_out_checks(tenant_id))
    return [r for r in rows if not findings_report.is_accepted(r, now)]


def together_for(tenant, row):
    """The sheet for everything open about what this finding is about, as far as the signed-in person sees it, or None
    when it's the only one (``finding_sheet.together``)."""
    now = datetime.now(UTC)
    return finding_sheet.together(
        g.db,
        tenant,
        row,
        _open_here(tenant["id"], now),
        now,
        link=url_for("reports.findings_together", tenant_id=tenant["id"], finding_id=row["id"], _external=True),
        opens=opens_on(tenant["id"]),
    )


def _kept_by_client(tenant_id: int, rule_key: str) -> str:
    """The reason to accept a risk with, when the client's latest answer about its check was no: a start for whoever
    accepts it, who may change it."""
    said = client_portal.decided(client_portal.replies_for(g.db, tenant_id).get(f"check:{rule_key}", []))
    if not said or said[0]["kind"] != client_portal.NO:
        return ""
    why = " ".join(said[0]["message"].split())
    return f"The client chose to leave this as it is on {day(said[0]['created_at'])}{f': {why}' if why else ''}"[:500]


def first_review_day() -> str:
    """The earliest review date an accepted risk can have: tomorrow. The acceptance runs until midnight UTC at
    the start of its review date, so one of today or earlier would be over before it began."""
    return (datetime.now(UTC).date() + timedelta(days=1)).isoformat()


@bp.get("/findings/<int:finding_id>/sheet")
@needs("reports.security")
def sheet(finding_id: int):
    """The sheet alone, for opening in place beside the table (``findings.js``)."""
    tenant, row = finding_or_404(finding_id)
    return render_template("_finding_sheet.html", tenant=tenant, **sheet_for(tenant, row), fragment=True)


@bp.get("/findings/<int:finding_id>/together")
@needs("reports.security")
def together(finding_id: int):
    """The sheet for all of one person's, device's or item's findings, alone, for opening in place."""
    tenant, row = finding_or_404(finding_id)
    group = together_for(tenant, row)
    if group is None:
        return _back(row)
    return render_template("_group_sheet.html", tenant=tenant, group=group, fragment=True)


def _back(row):
    return redirect(url_for("reports.finding", tenant_id=row["tenant_id"], finding_id=row["id"]))


@bp.post("/findings/<int:finding_id>/note")
@needs("findings.manage")
def note(finding_id: int):
    """Keep a staff note on the finding (empty removes it). The text never goes in the activity log."""
    _, row = finding_or_404(finding_id)
    text = "" if request.form.get("remove") else request.form.get("note", "").strip()
    findings.note(g.db, row["id"], text, g.user["username"])
    audit(
        g.db,
        g.user["username"],
        "finding_noted" if text else "finding_note_removed",
        row["tenant_id"],
        f"{row['rule_key']}:{row['subject']}",
    )
    flash("Note saved. Only the team sees it." if text else "Note removed.", "success")
    return _back(row)


@bp.post("/findings/<int:finding_id>/hand")
@needs("findings.manage")
def hand(finding_id: int):
    """Hand the finding to a colleague who sees this client, or back to nobody."""
    tenant, row = finding_or_404(finding_id)
    if "to" not in request.form:  # sent while its holder isn't on the list: never "nobody" by accident
        flash("Pick who to hand it to.", "error")
        return _back(row)
    to = request.form["to"].strip()
    if to:
        who = next((u for u in holders(tenant["id"]) if str(u["id"]) == to), None)
        if who is None:
            flash("Pick someone who can open this client's findings.", "error")
            return _back(row)
    else:
        who = None
    with transaction(g.db):
        findings.hand(g.db, row["id"], who["id"] if who else None, g.user["username"])
        jobs.follow(g.db, tenant, [row["id"]])  # and what's coming up about the same thing
        name = who["username"] if who else "nobody"
        audit(g.db, g.user["username"], "finding_handed", tenant["id"], f"{row['rule_key']}:{row['subject']} to {name}")
    flash(f"Handed to {name}." if who else "Handed back: nobody holds it now.", "success")
    return _back(row)


@bp.post("/findings/<int:finding_id>/outside")
@needs("findings.manage")
def outside(finding_id: int):
    """Say that the finding isn't part of what the client pays for, or that it is after all: a note for the team, which
    leaves it open and counted as before (``old_findings.py``)."""
    _, row = finding_or_404(finding_id)
    if row["resolved_at"]:
        flash("That finding has been fixed, so nothing was changed.", "error")
        return _back(row)
    undo = bool(request.form.get("undo"))
    note = " ".join(request.form.get("note", "").split())[:500]
    with transaction(g.db):
        findings.outside(g.db, row["id"], None if undo else g.user["username"], note)
        action = "finding_in_service" if undo else "finding_outside_service"
        audit(g.db, g.user["username"], action, row["tenant_id"], f"{row['rule_key']}:{row['subject']}")
    flash(
        "No longer marked as outside your service."
        if undo
        else "Marked as not part of your service. It stays open, and the client isn't told.",
        "success",
    )
    return _back(row)
