"""Email this: a report sent once from its own page, with its filters and columns, after seeing exactly what goes
(``officesentry.one_off``).

Whoever sends one can open all of the report on that client, download it and manage the client's emails. It goes to
contacts the client or the team already has: adding one is on the Emails tab, which asks who it is."""

from __future__ import annotations

import json
from urllib.parse import urlencode

from flask import Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request, url_for

from .. import client_portal, delivery, first_reports, mailer, one_off
from ..db import audit
from ..reports import data_reports, defaults, findings_report, pdf_choice, registry, stationery, views
from . import as_of
from .access import can, can_open, needs, require, tenant_or_404
from .current import app_vault
from .email import EMAIL_CSP
from .reports import rows_page, rows_there

bp = Blueprint("one_off", __name__)


def _by_report(key: str, others=(), **_) -> tuple[str, ...]:
    return tuple(sorted(one_off.capabilities(g.db, key, others))) if one_off.exists(key) else ()


def _by_draft(tenant_id: int, draft_id: int, **_) -> tuple[str, ...]:
    row = one_off.row_of(g.db, tenant_id, draft_id)
    return _by_report(row["report_key"], views.View.parse(row["query"]).reports) if row else ()


def _here(key: str, tenant_id: int) -> bool:
    return key in findings_report.TITLES or rows_there(key, tenant_id)


def _view(key: str) -> views.View:
    """What the page this was opened from shows of this report: its filters and columns, less those of the other
    reports on the page."""
    if key in findings_report.TITLES:
        return views.View.parse(request.args)
    view = defaults.chosen(g.db, key, request.args, registry.parts_of(key)).view
    return view.split(lambda table: registry.owner_of(key, table)).get(key, views.View())


def _query(view: views.View, day: as_of.Day | None, draft_id: int | None = None) -> str:
    """The address of this view of the report, or that it's every row."""
    pairs = [*(day.query.items() if day else ()), *(view.params() or [(defaults.OFF, "off")])]
    return urlencode(pairs + ([("draft", draft_id)] if draft_id else []))


def _report_page(tenant_id: int, key: str, query: str) -> str:
    if key in findings_report.TITLES:
        resolved = key == findings_report.RESOLVED_KEY
        page = url_for("reports.resolved_findings" if resolved else "reports.tenant_findings", tenant_id=tenant_id)
    else:
        page = rows_page(key, tenant_id, query)
    return f"{page}?{query}"


def _ids(values) -> list[int]:
    return [int(v) for v in values if v.isdigit()]


@bp.route("/tenants/<int:tenant_id>/email-this/<key>", methods=["GET", "POST"])
@needs("emails.manage", "export", kind="staff", also=_by_report)
def compose(tenant_id: int, key: str):
    """Who it goes to, as what, and a note. Nothing is sent from here: it leads to the page that shows it."""
    t = tenant_or_404(tenant_id)
    if not one_off.exists(key) or not _here(key, t["id"]):
        abort(404)
    require(*_by_report(key), tenant_id=t["id"])
    view = _view(key)
    # A column from another report is sent only by somebody who opens that report too.
    not_yours = "" if all(can(c, t["id"]) for c in _by_report(key, view.reports)) else one_off.NOT_YOURS
    day = as_of.day_of(g.db, t["id"], key) if key not in findings_report.TITLES else None
    earlier = one_off.row_of(g.db, t["id"], request.args.get("draft", 0, type=int))
    if earlier is not None and earlier["report_key"] != key:
        earlier = None
    own = stationery.load(g.db, t["id"])
    if request.method == "POST":
        form = {
            "contacts": _ids(request.form.getlist("contacts")),
            "format": request.form.get("format", ""),
            "subject": request.form.get("subject", ""),
            "message": request.form.get("message", ""),
            "pdf": pdf_choice.from_form(request.form, own, covered=False),
        }
        try:
            if not_yours:
                raise one_off.Refused(not_yours)
            draft_id = one_off.make(
                current_app,
                g.db,
                t,
                key=key,
                view=view,
                on=day,
                contact_ids=form["contacts"],
                fmt=form["format"],
                subject=form["subject"],
                message=form["message"],
                user=g.user["username"],
                pdf=form["pdf"],
            )
        except one_off.Refused as exc:
            flash(str(exc), "error")
        else:
            if earlier is not None:
                g.db.execute("DELETE FROM report_drafts WHERE id = ? AND sending_at IS NULL", (earlier["id"],))
            return redirect(url_for("one_off.preview", tenant_id=t["id"], draft_id=draft_id))
    elif earlier is not None:
        form = {**dict(earlier), "contacts": json.loads(earlier["contacts"])}
    else:
        form = {"contacts": [], "format": "", "subject": one_off.usual_subject(t, key), "message": "", "pdf": ""}
    formats = one_off.formats()
    if form["format"] not in formats:
        form["format"] = next(iter(formats))
    whole = views.View.parse(request.args)
    others = [
        (
            data_reports.REPORTS[p][0],
            url_for("one_off.compose", tenant_id=t["id"], key=p)
            + "?"
            + _query(whole.split(lambda table: registry.owner_of(key, table)).get(p, views.View()), day),
        )
        for p in (registry.parts_of(key) if key in data_reports.REPORTS else ())
        if _here(p, t["id"]) and can_open("one_off.compose", tenant_id=t["id"], key=p)
    ]
    return render_template(
        "email_this.html",
        tenant=t,
        title=one_off.title_of(key),
        words=views.in_words(view),
        day=day if day and day.on else None,
        refused=delivery.not_sending_to(t) or not_yours or (one_off.NOT_EMAILED if view.asks_about_rows else ""),
        without=f"{url_for('one_off.compose', tenant_id=t['id'], key=key)}?{_query(view.lasting(), day)}"
        if view.asks_about_rows
        else "",
        form=form,
        pdf=pdf_choice.question(form["pdf"], own, covered=False),
        formats=formats,
        contacts=delivery.tenant_contacts(g.db, t["id"]),
        team=delivery.team_contacts(g.db),
        others=others,
        back=_report_page(t["id"], key, _query(view, day)),
        subject_max=one_off.SUBJECT_MAX,
        message_max=one_off.MESSAGE_MAX,
        mail_ready=mailer.is_configured(mailer.mail_settings(g.db)),
    )


def _draft_or_404(tenant_id: int, draft_id: int) -> tuple[dict, one_off.Draft]:
    t = tenant_or_404(tenant_id)
    row = one_off.row_of(g.db, t["id"], draft_id)
    if row is None or not one_off.exists(row["report_key"]) or not _here(row["report_key"], t["id"]):
        abort(404)
    require(*_by_draft(t["id"], draft_id), tenant_id=t["id"])
    return t, one_off.load(current_app, g.db, t, draft_id)


def _again(draft: one_off.Draft) -> str:
    """The query that opens the report as this draft has it."""
    view = views.View.parse(draft.row["query"])
    pairs = [("on", draft.row["on_day"])] if draft.row["on_day"] else []
    return urlencode(pairs + (view.params() or [(defaults.OFF, "off")]))


@bp.get("/tenants/<int:tenant_id>/email-this/drafts/<int:draft_id>")
@needs("emails.manage", "export", kind="staff", also=_by_draft)
def preview(tenant_id: int, draft_id: int):
    t, draft = _draft_or_404(tenant_id, draft_id)
    key, query = draft.row["report_key"], _again(draft)
    portal = client_portal.for_tenant(g.db, t["id"])
    return render_template(
        "email_preview.html",
        tenant=t,
        s=None,
        alert=None,
        draft=draft,
        email=draft.email,
        attachments=[name for name, _, _ in draft.files],
        file_urls=[
            url_for("one_off.file", tenant_id=t["id"], draft_id=draft.id, n=n) for n, _ in enumerate(draft.files)
        ],
        sender=mailer.sender_label(mailer.mail_settings(g.db)),
        body_url=url_for("one_off.body", tenant_id=t["id"], draft_id=draft.id),
        named=first_reports.named(g.db),
        unusual=draft.to_client and one_off.unusual(g.db, draft),
        history=portal.shows_page("history"),
        too_big=one_off.too_big(g.db, draft),
        mail_ready=mailer.is_configured(mailer.mail_settings(g.db)),
        client_off=delivery.not_sending_to(t),
        change=f"{url_for('one_off.compose', tenant_id=t['id'], key=key)}?{query}&draft={draft.id}",
        report_page=_report_page(t["id"], key, query),
    )


@bp.get("/tenants/<int:tenant_id>/email-this/drafts/<int:draft_id>/body")
@needs("emails.manage", "export", kind="staff", also=_by_draft)
def body(tenant_id: int, draft_id: int):
    _, draft = _draft_or_404(tenant_id, draft_id)
    g.csp_override = EMAIL_CSP
    return Response(draft.email.html_for_browser(), mimetype="text/html")


@bp.get("/tenants/<int:tenant_id>/email-this/drafts/<int:draft_id>/files/<int:n>")
@needs("emails.manage", "export", kind="staff", also=_by_draft)
def file(tenant_id: int, draft_id: int, n: int):
    """One of the files, the same bytes that would go."""
    t, draft = _draft_or_404(tenant_id, draft_id)
    if n >= len(draft.files):
        abort(404)
    name, kind, data = draft.files[n]
    audit(g.db, g.user["username"], "report_downloaded", t["id"], name)
    shown = "inline" if kind == "application/pdf" else "attachment"
    return Response(data, mimetype=kind, headers={"Content-Disposition": f'{shown}; filename="{name}"'})


@bp.post("/tenants/<int:tenant_id>/email-this/drafts/<int:draft_id>/send")
@needs("emails.manage", "export", kind="staff", also=_by_draft)
def send(tenant_id: int, draft_id: int):
    t, draft = _draft_or_404(tenant_id, draft_id)
    page = redirect(url_for("one_off.preview", tenant_id=t["id"], draft_id=draft.id))
    if request.form.get("seen") != draft.seen:
        flash("Who it goes to, or how it looks, has changed since you opened this. Check it again first.", "error")
        return page
    error = one_off.send(current_app, g.db, app_vault(), draft, g.user["username"])
    if error == one_off.BEING_SENT:
        flash(error, "info")
        return page
    names = ", ".join(name for name, _, _ in draft.files)
    everybody = ", ".join((*draft.email.to, *draft.email.bcc))
    audit(
        g.db,
        g.user["username"],
        "report_email_failed" if error else "report_emailed",
        t["id"],
        names if error else f"{names} to {everybody}",
    )
    if error:
        flash(error if mailer.not_confirmed(error) else f"Sending failed: {error}", "error")
        return page
    kept = f" A copy is in {t['name']}'s report history." if draft.to_client else ""
    flash(f"Sent to {everybody}.{kept}", "success")
    return redirect(_report_page(t["id"], draft.row["report_key"], _again(draft)))
