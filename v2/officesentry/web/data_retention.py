"""Admin page for how long personal data is kept (``retention.py`` does the work), and whether phone numbers show in
full (``phone_numbers.show_full``). An Administrator downloads the distributors' bills saved before 2.32 here too."""

from __future__ import annotations

from dataclasses import fields
from datetime import UTC, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import bills, client_settings, formatting, phone_numbers, retention
from ..db import audit, transaction
from ..reports import branding, saved_bills, tables, workbook
from . import client_overrides, confirm_change
from .access import needs
from .confirm import confirm_first
from .current import app_config
from .printing import file_response

bp = Blueprint("retention", __name__, url_prefix="/admin")

# The number offered for something Office Sentry keeps forever unless told otherwise.
SUGGEST = {
    "signin_days": 90,
    "findings_days": 365,
    "audit_days": 365 * 2,
    "issued_days": 365 * 3,
    "keep_monthly": 12,
    "seat_months": 25,
    "bill_months": 25,
}

# As the page has them.
ORDER = (
    "keep_daily",
    "keep_monthly",
    "state_months",
    "signin_days",
    "call_months",
    "seat_months",
    "bill_months",
    "history_signin_days",
    "history_daily_months",
    "history_audit_years",
    "history_activity_months",
    "findings_days",
    "run_log_days",
    "audit_days",
    "issued_days",
)


def _page(typed=None, errors: dict[str, str] | None = None, focus: str = ""):
    """The settings as saved, or (``typed``) as somebody just sent them: a refused form and *Change* on the page
    that asks first both come back here with everything they had."""
    cfg = app_config()
    policy = retention.load(g.db, cfg)
    shipped = retention.defaults(cfg)
    own = {f.name: getattr(policy, f.name) for f in fields(policy)}
    # What each box holds: a setting kept forever still offers a number for when its tick is taken away.
    boxes = {k: v if v is not None else getattr(shipped, k) or SUGGEST[k] for k, v in own.items()}
    forever = {k: v is None for k, v in own.items()}
    if typed is not None:
        boxes = {k: typed.get(k, v) for k, v in boxes.items()}
        forever = {k: typed.get(f"{k}_forever") == "1" for k in forever}
    return render_template(
        "retention.html",
        p=policy,
        d=shipped,
        typed=boxes,
        forever=forever,
        saved={k: (retention.describe(k, own[k]), retention.begins(k, policy)) for k in ORDER},
        labels=retention.LABELS,
        units=retention.UNITS,
        errors=errors or {},
        focus=focus or next(iter(errors or {}), ""),
        unsaved=typed is not None,
        date_style=formatting.current().style,
        counts=retention.dry_run(g.db, retention.plan(g.db, cfg, policy), cfg.timezone),
        differing=client_overrides.differing(*client_settings.RETENTION_KEYS, client_settings.PHONE_KEY),
        limits=retention.LIMITS,
        saved_bills=bills.any_saved(g.db),
        describe=retention.describe,
        audit_floor=retention.AUDIT_FLOOR_DAYS,
        issued_floor=retention.ISSUED_FLOOR_DAYS,
        phone_numbers_full=phone_numbers.show_full(g.db) if typed is None else typed.get("phone_numbers_full") == "1",
    )


@bp.get("/retention")
@needs("settings.manage")
def settings():
    return _page()


def _would_save() -> bool:
    """Not a form about to be shown again for a period to be put right: that changes nothing."""
    return "edit" not in request.form and not retention.validate(request.form)[1]


@bp.post("/retention")
@needs("settings.manage")
@confirm_first("change how long data is kept", when=_would_save)
def save():
    if "edit" in request.form:  # Change, on the page that asks before deleting history
        return _page(request.form, focus=request.form["edit"])
    policy, problems = retention.validate(request.form)
    if problems:
        return _page(request.form, problems), 400
    before = retention.plan(g.db, app_config())
    old = before.default
    changed = retention.changes(old, policy)
    full, shown = request.form.get("phone_numbers_full") == "1", ""
    lost = retention.losses(g.db, app_config(), before, retention.plan(g.db, app_config(), policy))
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
            changes=[(k, retention.LABELS[k], was, now) for k, was, now in retention.changed(old, policy)],
        )
    with transaction(g.db):
        if retention.load(g.db, app_config()) != old:  # someone changed it since the losses were counted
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


@bp.get("/retention/distributors-bills.xlsx")
@needs("settings.manage", "export", kind="admin")
def saved_bills_file():
    """Every distributor's bill saved before 2.32. They have what the MSP pays, so only an Administrator gets them."""
    if not bills.any_saved(g.db):
        abort(404)
    audit(g.db, g.user["username"], "report_downloaded", None, f"{saved_bills.KEY}.xlsx")
    brand = branding.load(g.db)
    cover = workbook.Cover(
        saved_bills.TITLE,
        generated_at=datetime.now(UTC),
        prepared_by=brand.display_name,
        accent=brand.accent,
        intro="Every bill saved here, with what you pay. Keep it in your team.",
    )
    return file_response(tables.to_xlsx(saved_bills.tables(g.db), cover), tables.filename(saved_bills.KEY), "xlsx")
