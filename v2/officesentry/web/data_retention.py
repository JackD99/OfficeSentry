"""Admin page for how long personal data is kept (``retention.py`` does the work), and whether phone numbers show in
full (``phone_numbers.show_full``)."""

from __future__ import annotations

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for

from .. import client_settings, phone_numbers, retention
from ..db import audit, transaction
from . import client_overrides, confirm_change
from .access import needs
from .confirm import confirm_first

bp = Blueprint("retention", __name__, url_prefix="/admin")


def _cfg():
    return current_app.extensions["officesentry.config"]


@bp.get("/retention")
@needs("settings.manage")
def settings():
    cfg = _cfg()
    policy = retention.load(g.db, cfg)
    return render_template(
        "retention.html",
        p=policy,
        d=retention.defaults(cfg),
        counts=retention.dry_run(g.db, retention.plan(g.db, cfg, policy), cfg.timezone),
        differing=client_overrides.differing(*client_settings.RETENTION_KEYS),
        limits=retention.LIMITS,
        describe=retention.describe,
        audit_floor=retention.AUDIT_FLOOR_DAYS,
        issued_floor=retention.ISSUED_FLOOR_DAYS,
        phone_numbers_full=phone_numbers.show_full(g.db),
    )


@bp.post("/retention")
@needs("settings.manage")
@confirm_first("change how long data is kept")
def save():
    policy, problem = retention.validate(request.form)
    if problem:
        flash(problem, "error")
        return redirect(url_for("retention.settings"))
    before = retention.plan(g.db, _cfg())
    old = before.default
    changed = retention.changes(old, policy)
    full, shown = request.form.get("phone_numbers_full") == "1", ""
    lost = retention.losses(g.db, _cfg(), before, retention.plan(g.db, _cfg(), policy))
    token = retention.change_token(old, policy)
    if lost and not confirm_change.agreed(token):
        return confirm_change.ask(
            "Delete older history for all clients?",
            token=token,
            button="Save and delete older history",
            back=url_for("retention.settings"),
            danger=True,
            lead="This keeps less history than now, for every client without a period of its own.",
            notes=client_overrides.RETENTION_NOTES,
            losses=lost,
        )
    with transaction(g.db):
        if retention.load(g.db, _cfg()) != old:  # someone changed it since the losses were counted
            flash("The retention settings changed while you were saving. Check them and try again.", "error")
            return redirect(url_for("retention.settings"))
        retention.save(g.db, policy)
        if changed:
            audit(g.db, g.user["username"], "retention_updated", detail="; ".join(changed))
        if less := retention.shortened(old, policy):
            audit(g.db, g.user["username"], "retention_shortened", detail="; ".join(less))
        if full != phone_numbers.show_full(g.db):
            phone_numbers.save_full(g.db, full)
            audit(g.db, g.user["username"], "phone_numbers_shown" if full else "phone_numbers_hidden")
            shown = " Phone numbers now show in full." if full else " Phone numbers are part-hidden again."
    saved = "Retention saved. The worker applies it in its next daily pass." if changed else ""
    flash(f"{saved}{shown}".strip() or "Nothing changed.", "success")
    return redirect(url_for("retention.settings"))
