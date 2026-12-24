"""Settings → Something's wrong → Our app: whether anyone else is using Office Sentry's own Microsoft app
(``officesentry.own_app``). Administrators only."""

from __future__ import annotations

import json

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import own_app
from ..db import audit
from .access import needs, visible_tenants
from .confirm import confirm_first

bp = Blueprint("own_app", __name__, url_prefix="/admin/trouble/our-app")
NOTE_LIMIT = 300


@bp.get("")
@needs("settings.manage", kind="admin")
def index():
    tenants = [t for t in visible_tenants(g.db, g.user) if t["enabled"] and t["connection_id"] and t["consented_at"]]
    return render_template(
        "own_app.html",
        o=own_app.overview(g.db, tenants),
        what=own_app.what,
        severity=own_app.severity,
    )


def _sign(sign_id: int):
    row = g.db.execute(
        "SELECT s.*, t.name AS client FROM own_app_signs s JOIN tenants t ON t.id = s.tenant_id WHERE s.id = ?",
        (sign_id,),
    ).fetchone()
    if row is None:
        abort(404)
    return row


@bp.get("/<int:sign_id>")
@needs("settings.manage", kind="admin")
def sign(sign_id: int):
    row = _sign(sign_id)
    return render_template(
        "own_app_sign.html",
        s=row,
        what=own_app.what(row),
        severity=own_app.severity(row["kind"], row["subject"]),
        detail=json.loads(row["detail"]),
        elsewhere=g.db.execute(
            "SELECT t.name, s.id FROM own_app_signs s JOIN tenants t ON t.id = s.tenant_id WHERE s.kind = ? AND"
            " s.subject = ? AND s.id <> ? ORDER BY t.name COLLATE NOCASE",
            (row["kind"], row["subject"], row["id"]),
        ).fetchall()
        if row["kind"] in own_app.ANYWHERE
        else [],
        note_limit=NOTE_LIMIT,
        nameless=row["subject"] in own_app.NAMELESS,
    )


@bp.post("/<int:sign_id>/known")
@needs("settings.manage", kind="admin")
@confirm_first("say you know about this")
def known(sign_id: int):
    row = _sign(sign_id)
    note = " ".join(request.form.get("note", "").split())[:NOTE_LIMIT]
    if not note:
        flash("Say what it is, so the next person knows too.", "error")
        return redirect(url_for("own_app.sign", sign_id=row["id"]))
    own_app.know(g.db, row["id"], g.user["username"], note)
    # What it is and where. Never the note: it's typed, and an alert goes out with this.
    audit(g.db, g.user["username"], "own_app_sign_known", row["tenant_id"], own_app.what(row))
    if row["subject"] in own_app.NAMELESS:
        flash("Noted. Microsoft doesn't say which one it was, so you're told again if it's seen again.", "success")
    else:
        flash("Noted. You won't be told about this one again unless it changes.", "success")
    return redirect(url_for("own_app.index"))


@bp.post("/address")
@needs("settings.manage", kind="admin")
@confirm_first("say which address is this server's")
def address():
    found = own_app.network(request.form.get("address", "").split("/")[0].strip())
    if found is None:
        flash("That isn't an address.", "error")
        return redirect(url_for("own_app.index"))
    own_app.confirm_address(g.db, found, g.user["username"])
    audit(g.db, g.user["username"], "own_app_address_confirmed", detail=found)
    flash(f"{found} is noted as this server's address. Sign-ins from anywhere else are now a warning.", "success")
    return redirect(url_for("own_app.index"))


@bp.post("/address/forget")
@needs("settings.manage", kind="admin")
@confirm_first("say an address isn't this server's")
def forget():
    """Asks first: with no address known to be ours, a sign-in from anywhere else isn't a warning."""
    found = request.form.get("address", "")
    if own_app.forget_address(g.db, found):
        audit(g.db, g.user["username"], "own_app_address_forgotten", detail=found)
        flash(f"{found} is no longer taken for this server's address.", "success")
    return redirect(url_for("own_app.index"))
