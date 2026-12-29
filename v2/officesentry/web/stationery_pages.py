"""Report covers and wording: what reports are printed on (``reports/stationery.py``), for all clients and for one.

Both pages save one form. For all clients a blank letter or notice is the wording Office Sentry comes with, shown as
the box's text to start from; for one client a blank part follows the one for all clients. The signature and the logos
are only ever in a report or on these two pages, never at an address of their own.
"""

from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import client_settings
from ..db import audit, transaction
from ..reports import stationery
from . import client_overrides
from .access import needs, tenant_or_404
from .printing import pdf_response

bp = Blueprint("stationery", __name__)

PICTURE_LABELS = {
    "logo_on_colour": "logo for coloured covers",
    "signature": "signature",
    "client_logo": "client's logo",
}
PLACEHOLDERS = {"{client}": "the client's name", "{company}": "your company's name", "{report}": "the report's title"}
PLACEHOLDERS |= {"{about}": "a sentence on what the report covers"}
SAMPLE_CLIENT = "Northwind Traders"


@bp.route("/admin/branding/reports", methods=["GET", "POST"])
@needs("settings.manage")
def settings():
    now = _stored()
    if request.method == "POST":
        typed, problem = _typed(now, ("logo_on_colour", "signature"))
        typed |= {key: request.form.get(key, "") for key in ("letter_on", "paper", "label", "summary_look")}
        typed |= {key: request.form.get(key, "") for key in ("legal_name", "number", "place", "address", "tax")}
        typed["letter"] = bool(request.form.get("letter"))
        typed["notices"] = {
            n.key: {"on": bool(request.form.get(f"{n.key}_on")), "text": _own_text(f"{n.key}_text", n.text)}
            for n in stationery.NOTICES
        }
        typed["letter_text"] = _own_text("letter_text", stationery.LETTER)
        new = stationery.clean(typed)
        if problem:
            flash(problem, "error")
            return _form(None, new)
        if changed := _changed(now, new):
            with transaction(g.db):
                g.db.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (stationery.KEY, stationery.dump(new)),
                )
                audit(g.db, g.user["username"], "report_stationery_changed", detail=changed)
        flash("Saved. New reports use it straight away." if changed else "Nothing changed.", "success")
        return redirect(url_for("stationery.settings"))
    return _form(None, now)


@bp.route("/tenants/<int:tenant_id>/stationery", methods=["GET", "POST"])
@needs("clients.manage", "settings.manage", kind="staff")
def client(tenant_id: int):
    """One client's own letter, logo and wording; anything left alone is as for all clients."""
    tenant = tenant_or_404(tenant_id)
    now = stationery.own(g.db, tenant_id)
    if request.method == "POST":
        typed, problem = _typed(now, ("client_logo",))
        typed |= {key: request.form.get(key, "") for key in ("addressee", "summary_look")}
        if (letter := request.form.get("letter", "")) in ("on", "off"):
            typed["letter"] = letter == "on"
        notices = {}
        for n in stationery.NOTICES:
            choice, text = request.form.get(f"{n.key}_on", ""), request.form.get(f"{n.key}_text", "").strip()
            if choice in ("on", "off") or text:
                notices[n.key] = {"text": text} | ({"on": choice == "on"} if choice in ("on", "off") else {})
        typed["notices"] = notices
        new = {k: v for k, v in stationery.clean(typed).items() if v or k == "letter"}
        if problem:
            flash(problem, "error")
            return _form(tenant, new)
        if changed := _changed(now, new):
            with transaction(g.db):
                if new:
                    value = stationery.dump(new)
                    client_settings.save(g.db, tenant_id, client_settings.STATIONERY_KEY, value, g.user["username"])
                else:
                    client_settings.clear(g.db, tenant_id, client_settings.STATIONERY_KEY)
                audit(g.db, g.user["username"], "report_stationery_changed", tenant_id, changed)
        flash(f"Saved for {tenant['name']} only." if changed else "Nothing changed.", "success")
        return redirect(url_for("stationery.client", tenant_id=tenant_id))
    return _form(tenant, now)


@bp.get("/admin/branding/reports/sample.pdf")
@needs("settings.manage")
def sample():
    """A made-up report on what's saved, with its cover page and letter."""
    resp = pdf_response("reports/sample.html", "sample-report", tenant=None, client_name=SAMPLE_CLIENT)
    audit(g.db, g.user["username"], "report_downloaded", detail="sample")
    return resp


@bp.get("/tenants/<int:tenant_id>/stationery/sample.pdf")
@needs("clients.manage", "settings.manage", kind="staff")
def client_sample(tenant_id: int):
    tenant = tenant_or_404(tenant_id)
    resp = pdf_response("reports/sample.html", "sample-report", tenant=tenant, client_name=tenant["name"])
    audit(g.db, g.user["username"], "report_downloaded", tenant_id, "sample")
    return resp


def _stored() -> dict:
    row = g.db.execute("SELECT value FROM settings WHERE key = ?", (stationery.KEY,)).fetchone()
    return stationery.parse(row["value"] if row else None)


def _form(tenant, parts: dict):
    shared = stationery.load(g.db)
    return render_template(
        "report_stationery.html",
        tenant=tenant,
        own=parts,
        s=shared if tenant else stationery.Stationery(**parts),
        shared=shared,
        k=stationery,
        placeholders=PLACEHOLDERS,
        writes_to=stationery.writes_to(g.db, tenant["id"]) if tenant else "",
        differing=[] if tenant else client_overrides.differing(client_settings.STATIONERY_KEY),
    )


def _own_text(name: str, usual: str) -> str:
    """What was typed, or "" when it's the wording Office Sentry comes with, so a better one later is used."""
    text = stationery.tidy(request.form.get(name), stationery.MAX_LETTER)
    return "" if text == usual else text


def _typed(now: dict, pictures: tuple[str, ...]) -> tuple[dict, str | None]:
    """The parts both forms have, and what's wrong with them. A picture stays unless it's replaced or removed."""
    out = {key: request.form.get(key, "") for key in ("signer", "signer_title", "letter_text")}
    problem = None
    if stationery.letter_lines(stationery.tidy(out["letter_text"], stationery.MAX_LETTER)) > stationery.LETTER_LINES:
        problem = "The letter is too long for one page. Shorten it and save again."
    for key in pictures:
        upload = request.files.get(key)
        out[key] = "" if request.form.get(f"remove_{key}") else now.get(key, "")
        if upload and upload.filename:
            uri = stationery.picture_uri(upload.read(stationery.branding.MAX_LOGO_BYTES + 1))
            if uri is None:
                problem = (
                    f"The {PICTURE_LABELS[key]} must be a PNG or JPEG under 512 KB, "
                    f"up to {stationery.MAX_SIDE:,} pixels a side."
                )
            else:
                out[key] = uri
    return out, problem


def _changed(before: dict, after: dict) -> str:
    """The parts that differ, by name, for the activity log: never what they say, or whose they are."""
    usual = stationery.Stationery()
    names = sorted(stationery.FIELDS)
    changed = [n for n in names if before.get(n, getattr(usual, n)) != after.get(n, getattr(usual, n))]
    # "No letter" for one client is a choice, though it's what a letter is until somebody turns it on.
    if "letter" not in changed and ("letter" in before) != ("letter" in after):
        changed.append("letter")
    return ", ".join(changed)
