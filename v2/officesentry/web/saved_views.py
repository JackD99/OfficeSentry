"""Saved table views: a person's filters, columns and sort for a detail report, by name.

A view is the report page's query string (see ``reports.views``), so it isn't
tied to a tenant: the same view opens on every tenant the person can see. A
scheduled email can send one (``delivery.ScheduledView``); it keeps a copy, which
saving the view again updates, as long as they could still change that email.

A detail report can also have a team default view (``reports.defaults``), set
here by someone with ``settings.manage`` and listed on Settings → Report defaults.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from markupsafe import Markup

from .. import delivery, mail_access
from ..db import transaction, utcnow
from ..reports import data_reports, defaults, findings_report, registry, views
from ..text import plural
from .access import can_open, hidden_reports, login_required, needs, opens_on, safe_next, tenant_or_404

bp = Blueprint("views", __name__)

MAX_VIEWS = 100  # per person
OPENED = "view"  # ?view=<id>: the saved view a page was opened from, so it can say when it's no longer that view


@dataclass(frozen=True)
class Opened:
    """The saved view a report page is on, or was opened from and has since been changed."""

    id: int
    name: str
    query: str
    changed: bool = False  # what's shown is no longer what was saved
    words: list[str] = field(default_factory=list)  # what's shown, in words


def mine(conn, user_id: int, key: str, parts=()) -> list:
    """A person's saved views of a report, by name, with those of ``parts``: the keys of the reports shown on its
    page. A view keeps the report whose table it shapes, which is what an email of it sends."""
    keys = (key, *parts)
    marks = ", ".join("?" * len(keys))
    return conn.execute(
        f"SELECT * FROM saved_views WHERE user_id = ? AND report_key IN ({marks}) ORDER BY name COLLATE NOCASE",
        (user_id, *keys),
    ).fetchall()


def parts_on(key: str, tenant_id: int) -> list[str]:
    """The parts of a report that this person sees on its page for a client."""
    hide, opens = hidden_reports(tenant_id), opens_on(tenant_id)
    return [part for part in registry.parts_of(key) if part not in hide and opens(part)]


def whose(key: str, query: str, parts: list[str]) -> str:
    """The report a view made on ``key``'s page is of: the one of its ``parts`` whose tables are all it shapes, else
    ``key``."""
    owners = views.View.parse(query).split(lambda table: registry.owner_of(key, table))
    return next((part for part in parts if owners.keys() == {part}), key)


def spot(key: str, query: str) -> str:
    """Where on its page a view's table is, when that's further down, in a report shown there: "#t-policy-changes"."""
    if registry.main_of(key) == key or not (tables := views.View.parse(query).tables()):
        return ""
    return f"#{views.anchor(min(tables))}"


def opened(saved: list, view: views.View, args) -> Opened | None:
    """Which of ``saved`` (``mine``) a page showing ``view`` is on: the one it was opened from (``?view=``), changed
    or not, else one that shows the same."""

    def same(row) -> bool:
        return views.View.parse(row["query"]).query() == view.query()

    asked = args.get(OPENED, type=int) if hasattr(args, "getlist") else None
    named = next((v for v in saved if v["id"] == asked), None)
    row = named if named is not None and same(named) else next((v for v in saved if same(v)), None) or named
    if row is None:
        return None
    return Opened(row["id"], row["name"], row["query"], not same(row), views.in_words(view))


def within(path: str, found: Opened | None) -> str:
    """``path`` for the links a page makes, which keep the saved view it was opened from."""
    return f"{path}{'&' if '?' in path else '?'}{OPENED}={found.id}" if found else path


def href(page: str, row) -> str:
    """Where a saved view opens on ``page``."""
    return f"{page}{'&' if '?' in page else '?'}{row['query']}&{OPENED}={row['id']}"


def page_url(key: str, tenant_id: int) -> str:
    """The page a saved view opens on: a detail report, or the Findings page (open or resolved)."""
    if key == findings_report.KEY:
        return url_for("reports.tenant_findings", tenant_id=tenant_id)
    if key == findings_report.RESOLVED_KEY:
        return url_for("reports.resolved_findings", tenant_id=tenant_id)
    return url_for("reports.data_report", tenant_id=tenant_id, key=key)


def _emails(conn, view_id: int) -> tuple[list[int], int]:
    """The scheduled emails that follow a view of the signed-in person's, and how many others send it: those keep the
    copy they have, since this person could no longer change them, or can't open a report it has a column from now."""
    from .email import may_change, may_send_view  # it imports the report pages, which import this

    rows = conn.execute(
        "SELECT * FROM email_schedules WHERE id IN"
        " (SELECT schedule_id FROM email_schedule_views WHERE saved_view_id = ?)",
        (view_id,),
    ).fetchall()
    now = conn.execute("SELECT report_key, query FROM saved_views WHERE id = ?", (view_id,)).fetchone()
    follow = [s["id"] for s in rows if may_change(s) and may_send_view(now["report_key"], now["query"], s)]
    return follow, len(rows) - len(follow)


def store(conn, user_id: int, key: str, name: str, query: str) -> int:
    """Save (or replace) a person's view, and the copies that scheduled emails they may change keep of it. Returns
    its id."""
    with transaction(conn):
        conn.execute(
            "INSERT INTO saved_views (user_id, report_key, name, query, created_at) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(user_id, report_key, name) DO UPDATE SET query = excluded.query",
            (user_id, key, name, query, utcnow()),
        )
        view_id = conn.execute(
            "SELECT id FROM saved_views WHERE user_id = ? AND report_key = ? AND name = ?", (user_id, key, name)
        ).fetchone()[0]
        if delivery.can_email_view(query):
            others = set(views.View.parse(query).reports)
            for s in _emails(conn, view_id)[0]:
                had = {k for v in delivery.schedule_views(conn, s) if v.saved_view_id == view_id for k in v.others}
                conn.execute(
                    "UPDATE email_schedule_views SET query = ? WHERE saved_view_id = ? AND schedule_id = ?",
                    (query, view_id, s),
                )
                if others - had:  # it sends more than it did
                    mail_access.forget_access(conn, s)
    return view_id


def full(conn, user_id: int) -> bool:
    return conn.execute("SELECT COUNT(*) FROM saved_views WHERE user_id = ?", (user_id,)).fetchone()[0] >= MAX_VIEWS


def saved_text(name: str, existing, where: str, view_id: int, query: str) -> str:
    """The message after saving a view: a new one says where it is, one saved again which emails follow it."""
    if existing is None:
        return f"Saved “{name}”. {where}"
    follow, others = _emails(g.db, view_id)
    sent = len(follow)
    if (sent or others) and not delivery.can_email_view(query):
        whose = "The email that sends it keeps" if sent + others == 1 else "The emails that send it keep"
        return f"Updated “{name}”. {whose} the version from before: {delivery.NOT_EMAILED}."
    note = (
        f" The {'email that sends' if sent == 1 else 'emails that send'} it will use the new version." if sent else ""
    )
    if others:
        note += (
            f" {plural(others, 'email')} you can't change {'keeps' if others == 1 else 'keep'} the version from before."
        )
    return f"Updated “{name}”.{note}"


def saved_note(text: str, endpoint: str, label: str, **values) -> str:
    """The message after saving a view, with the way to email it (that view already chosen) for whoever may."""
    if not can_open(endpoint, **values):
        return text
    return Markup('{} <a href="{}">{}</a>').format(text, url_for(endpoint, **values), label)


def _back(default: str) -> str:
    """Only ever redirect within the portal (the same check as after sign-in)."""
    return safe_next(request.form.get("next"), default)


def beside(key: str) -> list:
    """The person's views on the page that shows ``key``, whichever of its reports they're of."""
    main = registry.main_of(key)
    return mine(g.db, g.user["id"], main, registry.parts_of(main))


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
    key = whose(key, query, parts_on(key, tenant["id"]))
    existing = next((v for v in beside(key) if v["name"] == name), None)
    if existing is not None and existing["report_key"] != key:  # it's of another report on this page
        title = data_reports.REPORTS[existing["report_key"]][0]
        flash(f"You already have a view called “{name}”, of {title}. Pick another name.", "error")
        return redirect(f"{page}?{query}")
    if existing is None and full(g.db, g.user["id"]):
        flash(f"You can keep up to {MAX_VIEWS} views. Delete one you don't use first.", "error")
        return redirect(f"{page}?{query}")
    view_id = store(g.db, g.user["id"], key, name, query)
    where = "page" if key in findings_report.TITLES else "report"
    text = saved_text(name, existing, f"It's under Views on this {where} for every client.", view_id, query)
    if not delivery.can_email_view(query):
        flash(text, "success")
        return redirect(f"{page}?{query}&{OPENED}={view_id}")
    schedule = {"tenant_id": tenant["id"], "view": view_id}
    flash(saved_note(text, "email.new_schedule", "Email it on a schedule", **schedule), "success")
    return redirect(f"{page}?{query}&{OPENED}={view_id}")


@bp.post("/views/<int:view_id>/rename")
@login_required
def rename(view_id: int):
    row = g.db.execute("SELECT * FROM saved_views WHERE id = ? AND user_id = ?", (view_id, g.user["id"])).fetchone()
    if row is None:
        abort(404)
    back = _back(url_for("reports.overview"))
    name = " ".join(request.form.get("name", "").split())[:80]
    if not name:
        flash("Give the view a name.", "error")
    elif any(v["name"] == name and v["id"] != view_id for v in beside(row["report_key"])):
        flash(f"You already have a view called “{name}” on this report. Pick another name.", "error")
    elif name != row["name"]:
        with transaction(g.db):
            g.db.execute("UPDATE saved_views SET name = ? WHERE id = ?", (name, view_id))
            g.db.executemany(
                "UPDATE email_schedule_views SET name = ? WHERE saved_view_id = ? AND schedule_id = ?",
                [(name, view_id, s) for s in _emails(g.db, view_id)[0]],
            )
        flash(f"“{row['name']}” is now called “{name}”.", "success")
    return redirect(back)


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
    tenant_id = request.form.get("tenant_id", type=int)
    parts = parts_on(key, tenant_id) if tenant_id else ()
    with transaction(g.db):
        query = defaults.store(g.db, key, request.form.get("query", ""), g.user["username"], parts)
    title = data_reports.REPORTS[key][0]
    if query:
        text = f"{title} now opens on this view for the whole team, on every client."
        if views.View.parse(request.form.get("query", "")).borrowed:
            text += " Columns from other reports aren't in it, since not everyone may open those."
        flash(text, "success")
    else:
        flash("Filter, sort, hide or move a column first, then make it the team's default.", "error")
    return redirect(back)


@bp.post("/admin/report-defaults/<key>/remove")
@needs("settings.manage")
def remove_default(key: str):
    if key not in data_reports.REPORTS:
        abort(404)
    back = _after_default(key)
    # With those of its parts when it's the page's Remove, which showed them as one. The list has each by itself.
    tenant_id = request.form.get("tenant_id", type=int)
    parts = parts_on(key, tenant_id) if tenant_id else ()
    with transaction(g.db):
        removed = any([defaults.remove(g.db, k, g.user["username"]) for k in (key, *parts)])
    if removed:
        flash(f"{data_reports.REPORTS[key][0]} opens on every row again.", "success")
    return redirect(back)
