"""Saved table views: a person's filters, columns and sort for a detail report, by name.

A view is the report page's query string (see ``reports.views``), so it isn't
tied to a tenant: the same view opens on every tenant the person can see. A
scheduled email can send one (``delivery.ScheduledView``); it keeps a copy, which
saving the view again updates.

A detail report can also have a team default view (``reports.defaults``), set
here by someone with ``settings.manage`` and listed on Settings → Report defaults.
"""

from __future__ import annotations

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from markupsafe import Markup

from ..db import transaction, utcnow
from ..reports import data_reports, defaults, findings_report, views
from .access import can_open, login_required, needs, safe_next, tenant_or_404

bp = Blueprint("views", __name__)

MAX_VIEWS = 100  # per person


def page_url(key: str, tenant_id: int) -> str:
    """The page a saved view opens on: a detail report, or the Findings page (open or resolved)."""
    if key == findings_report.KEY:
        return url_for("reports.tenant_findings", tenant_id=tenant_id)
    if key == findings_report.RESOLVED_KEY:
        return url_for("reports.resolved_findings", tenant_id=tenant_id)
    return url_for("reports.data_report", tenant_id=tenant_id, key=key)


def store(conn, user_id: int, key: str, name: str, query: str) -> int:
    """Save (or replace) a person's view, and the copies scheduled emails keep of it. Returns its id."""
    with transaction(conn):
        conn.execute(
            "INSERT INTO saved_views (user_id, report_key, name, query, created_at) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(user_id, report_key, name) DO UPDATE SET query = excluded.query",
            (user_id, key, name, query, utcnow()),
        )
        view_id = conn.execute(
            "SELECT id FROM saved_views WHERE user_id = ? AND report_key = ? AND name = ?", (user_id, key, name)
        ).fetchone()[0]
        conn.execute("UPDATE email_schedule_views SET query = ? WHERE saved_view_id = ?", (query, view_id))
    return view_id


def saved_note(text: str, endpoint: str, label: str, **values) -> str:
    """The message after saving a view, with the way to email it (that view already chosen) for whoever may."""
    if not can_open(endpoint, **values):
        return text
    return Markup('{} <a href="{}">{}</a>').format(text, url_for(endpoint, **values), label)


def _back(default: str) -> str:
    """Only ever redirect within the portal (the same check as after sign-in)."""
    return safe_next(request.form.get("next"), default)


@bp.post("/reports/<key>/views")
@login_required
def save(key: str):
    if key not in data_reports.REPORTS and key not in findings_report.TITLES:
        abort(404)
    tenant = tenant_or_404(request.form.get("tenant_id", type=int) or 0)
    page = page_url(key, tenant["id"])
    query = views.View.parse(request.form.get("query", "")).query()
    name = " ".join(request.form.get("name", "").split())[:80]
    if not query or not name:
        flash("Filter, sort, hide or move a column first, then give the view a name.", "error")
        return redirect(page)
    count = g.db.execute("SELECT COUNT(*) FROM saved_views WHERE user_id = ?", (g.user["id"],)).fetchone()[0]
    if count >= MAX_VIEWS:
        flash(f"You can keep up to {MAX_VIEWS} views. Delete one you don't use first.", "error")
        return redirect(f"{page}?{query}")
    view_id = store(g.db, g.user["id"], key, name, query)
    where = "page" if key in findings_report.TITLES else "report"
    text = f"Saved “{name}”. It's under Views on this {where} for every client."
    schedule = {"tenant_id": tenant["id"], "view": view_id}
    flash(saved_note(text, "email.new_schedule", "Email it on a schedule", **schedule), "success")
    return redirect(f"{page}?{query}")


@bp.post("/views/<int:view_id>/delete")
@login_required
def delete(view_id: int):
    row = g.db.execute("SELECT * FROM saved_views WHERE id = ? AND user_id = ?", (view_id, g.user["id"])).fetchone()
    if row is None:
        abort(404)
    with transaction(g.db):
        g.db.execute("DELETE FROM saved_views WHERE id = ?", (view_id,))
    flash(f"Deleted the view “{row['name']}”.", "success")
    return redirect(_back(url_for("reports.overview")))


# -- Team default views (reports.defaults) ---------------------------------------------------


@bp.get("/admin/report-defaults")
@needs("settings.manage")
def defaults_page():
    """Every detail report with a team default view, and what the default does."""
    rows = [
        (key, data_reports.REPORTS[key][0], query, defaults.summary(query))
        for key, query in defaults.every(g.db).items()
        if key in data_reports.REPORTS
    ]
    rows.sort(key=lambda r: r[1].lower())
    return render_template("report_defaults.html", rows=rows)


def _after_default(key: str) -> str:
    """Back to the client's report the form came from (a tenant they can open), else Settings → Report
    defaults. Built here rather than taken from the form, so it never leaves the portal."""
    tenant_id = request.form.get("tenant_id", type=int)
    if tenant_id:
        return page_url(key, tenant_or_404(tenant_id)["id"])
    return url_for("views.defaults_page")


@bp.post("/admin/report-defaults/<key>")
@needs("settings.manage")
def set_default(key: str):
    if key not in data_reports.REPORTS:
        abort(404)
    back = _after_default(key)
    with transaction(g.db):
        query = defaults.store(g.db, key, request.form.get("query", ""), g.user["username"])
    title = data_reports.REPORTS[key][0]
    if query:
        flash(f"{title} now opens on this view for the whole team, on every client.", "success")
    else:
        flash("Filter, sort, hide or move a column first, then make it the team's default.", "error")
    return redirect(back)


@bp.post("/admin/report-defaults/<key>/remove")
@needs("settings.manage")
def remove_default(key: str):
    if key not in data_reports.REPORTS:
        abort(404)
    back = _after_default(key)
    with transaction(g.db):
        removed = defaults.remove(g.db, key, g.user["username"])
    if removed:
        flash(f"{data_reports.REPORTS[key][0]} opens on every row again.", "success")
    return redirect(back)
