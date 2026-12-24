"""Prospect check (``prospects.py``): type a domain that isn't a client yet and get its public email and Microsoft 365
set-up, with a branded PDF for the sales meeting. For whoever updates projects (account managers, team leaders,
second line, admins): it's sales work, and nothing in it belongs to a client."""

from __future__ import annotations

from datetime import UTC, datetime

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .. import prospects, worker
from ..db import audit
from ..reports import tables
from .access import needs
from .printing import pdf_response

bp = Blueprint("prospects", __name__)


def _row_or_404(prospect_id: int):
    row = g.db.execute("SELECT * FROM prospect_assessments WHERE id = ?", (prospect_id,)).fetchone()
    if row is None:
        abort(404)
    return row


@bp.get("/prospects")
@needs("projects.manage", kind="staff")
def index():
    rows = prospects.listing(g.db)
    return render_template(
        "prospects.html",
        checks=[(r, prospects.result(r), prospects.pending(g.db, r["id"])) for r in rows],
        typed=request.args.get("domain", ""),
    )


@bp.post("/prospects")
@needs("projects.manage", kind="staff")
def start():
    typed = request.form.get("domain", "")
    domain = prospects.clean_domain(typed)
    if domain is None:
        flash("That isn't a domain. Type one like contoso.com, or paste a web address or an email address.", "error")
        return redirect(url_for("prospects.index", domain=typed[:253]))
    prospect_id = prospects.start(g.db, domain, request.form.get("company", ""), g.user["username"])
    return redirect(url_for("prospects.show", prospect_id=prospect_id))


@bp.get("/prospects/<int:prospect_id>")
@needs("projects.manage", kind="staff")
def show(prospect_id: int):
    row = _row_or_404(prospect_id)
    return render_template(
        "prospect.html",
        row=row,
        result=prospects.result(row),
        pending=prospects.pending(g.db, row["id"]),
        worker_running=worker.is_alive(g.db),
    )


@bp.get("/prospects/<int:prospect_id>/progress")
@needs("projects.manage", kind="staff")
def progress(prospect_id: int):
    row = _row_or_404(prospect_id)
    waiting = prospects.pending(g.db, row["id"])
    return jsonify(pending=int(waiting), finished=not waiting, text=f"Checking {row['domain']}…" if waiting else "")


@bp.post("/prospects/<int:prospect_id>/again")
@needs("projects.manage", kind="staff")
def again(prospect_id: int):
    row = _row_or_404(prospect_id)
    new_id = prospects.start(g.db, row["domain"], row["company"] or "", g.user["username"])
    return redirect(url_for("prospects.show", prospect_id=new_id))


@bp.post("/prospects/<int:prospect_id>/delete")
@needs("projects.manage", kind="staff")
def delete(prospect_id: int):
    row = _row_or_404(prospect_id)
    prospects.remove(g.db, row["id"], g.user["username"])
    flash(f"The check of {row['domain']} was deleted.", "success")
    return redirect(url_for("prospects.index"))


@bp.get("/prospects/<int:prospect_id>.pdf")
@needs("projects.manage", "export", kind="staff")
def pdf(prospect_id: int):
    row = _row_or_404(prospect_id)
    result = prospects.result(row)
    if result is None:
        abort(404)  # not read yet: the page says so and offers no PDF
    name = tables.filename(row["domain"], "prospect-check")
    resp = pdf_response("reports/prospect.html", name, result=result, row=row, prepared=datetime.now(UTC))
    audit(g.db, g.user["username"], "report_downloaded", None, f"prospect-check.pdf, {row['domain']}")
    return resp
