"""Settings, Data collection: whether clients' security data is read through the day as well as every night
(``daytime.py`` holds the choice and does the reading). A client's own choice is on its Defaults and overrides."""

from __future__ import annotations

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import client_settings, daytime, gate
from ..db import audit, transaction
from . import client_overrides
from .access import needs
from .confirm import confirm_first
from .current import app_config

bp = Blueprint("data_collection", __name__)


@bp.get("/admin/data-collection")
@needs("settings.manage", kind="admin")
def settings():
    return render_template(
        "data_collection.html",
        chosen=daytime.setting(g.db),
        choices=daytime.CHOICES,
        standard=daytime.STANDARD,
        every=int(daytime.EVERY.total_seconds() // 60),
        summary=int(daytime.SUMMARY.total_seconds() // 3600),
        status=daytime.status(g.db),
        stopped=not gate.collecting(app_config().data_dir),
        differing=client_overrides.differing(client_settings.DAYTIME_KEY),
    )


@bp.post("/admin/data-collection")
@needs("settings.manage", kind="admin")
@confirm_first("change how often clients are read")
def save():
    if g.public_demo:
        abort(404)
    value = request.form.get("value")
    if value not in daytime.CHOICES:
        abort(400)
    if value == daytime.setting(g.db):
        flash("Nothing changed.", "success")
        return redirect(url_for(".settings"))
    with transaction(g.db):
        daytime.save_setting(g.db, value)
        audit(g.db, g.user["username"], "data_collection_changed", detail=daytime.CHOICES[value])
    flash(
        "Security data is read through the day from now on."
        if value == daytime.STANDARD
        else "Clients are read once a night from now on.",
        "success",
    )
    return redirect(url_for(".settings"))
