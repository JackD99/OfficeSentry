"""Settings → Something's wrong: what to do when an account, a client or the server may have been broken into, the
lockdown switch, and the recovery sheet to keep elsewhere."""

from __future__ import annotations

from datetime import UTC, datetime

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .. import account_review, gate, key_checklist, own_app, own_schema, portal_alerts, recovery, reset_access, worker
from ..db import DatabaseTooNew, audit
from ..text import plural
from . import public_demo, sessions
from .access import needs, tenant_or_404, visible_tenants
from .auth import start_again
from .confirm import confirm_first
from .printing import pdf_response

bp = Blueprint("trouble", __name__, url_prefix="/admin/trouble")


def _cfg():
    return current_app.extensions["officesentry.config"]


@bp.get("")
@needs("settings.manage", kind="admin")
def index():
    return render_template(
        "trouble.html",
        **(public_demo.break_in(datetime.now(UTC)) if g.public_demo else _standing()),
        people=[
            u
            for u in g.db.execute("SELECT id, username FROM users ORDER BY username COLLATE NOCASE")
            if u["id"] != g.user["id"]
        ],
        tenants=visible_tenants(g.db, g.user),
        apps=recovery.apps(g.db),
        replacing=key_checklist.current(g.db),
        to_explain=len(own_app.open_signs(g.db)),
    )


def _standing() -> dict:
    """What the page says about this server and who runs it. The public demo makes its own up."""
    state, saved = recovery.state(g.db, _cfg())
    return {
        "lock": gate.closed(_cfg().data_dir).get(gate.LOCKDOWN),
        "administrators": [u["username"] for u in portal_alerts.administrators(g.db)],
        "told": portal_alerts.email_ready(g.db),
        "worker_running": worker.is_alive(g.db),
        "sheet": state,
        "saved": saved,
    }


@bp.post("/lock")
@needs("settings.manage", kind="admin")
@confirm_first("lock Office Sentry down")
def lock():
    only = request.form.get("only") == "1"
    collect = request.form.get("stop_collecting") != "1"
    gate.close(_cfg().data_dir, gate.LOCKDOWN, g.user["username"], only=g.user["id"] if only else None, collect=collect)
    found = own_schema.clear_out(g.db)  # before anything is written, which something left there could answer to
    # This browser stays: whoever pressed it has just given their password and code. A copy of its cookie doesn't,
    # even when they gave them a few minutes ago.
    sessions.renew()
    ended = reset_access.end_sessions(g.db, g.user["username"], keep=g.session_row["id"])
    audit(g.db, g.user["username"], "locked_down", detail=_described(only, collect))
    flash(f"Office Sentry is locked down. Signed out {plural(ended, 'other browser')}.", "success")
    if found:
        flash(found, "error")
    return redirect(url_for("trouble.index"))


def _described(only: bool, collect: bool) -> str:
    return ("only they can sign in" if only else "only Administrators can sign in") + (
        "" if collect else ", collection stopped"
    )


@bp.post("/lift")
@needs("settings.manage", kind="admin")
@confirm_first("lift the lockdown")
def lift():
    if gate.lift(_cfg().data_dir, gate.LOCKDOWN):
        audit(g.db, g.user["username"], "lockdown_lifted")
        emails = (
            "Emails stay paused until the restore has been looked over."
            if gate.holding(_cfg().data_dir)
            else "Emails that came due go out now."
        )
        flash(f"The lockdown is lifted. People can sign in again. {emails}", "success")
    return redirect(url_for("trouble.index"))


@bp.post("/reset-sign-ins")
@needs("settings.manage", kind="admin")
@confirm_first("reset everyone's sign-in")
def reset_sign_ins():
    user_id = g.user["id"]
    try:
        done = reset_access.reset_every_sign_in(g.db, g.user["username"], way_in=user_id)
    except (own_schema.Altered, DatabaseTooNew):
        flash(
            "Nothing was reset. This database was changed by something other than Office Sentry, so a reset might not "
            f"hold. {own_schema.WHAT_NOW}",
            "error",
        )
        return redirect(url_for("trouble.index"))
    # Before the message, which goes in the cookie this writes.
    resp = start_again(user_id)
    flash(
        f"Every sign-in is reset: {plural(done['sessions'], 'browser')} signed out, "
        f"{plural(done['tokens'], 'API token')} and {plural(done['links'], 'auditor link')} revoked. "
        + ("Microsoft sign-in is off: check its tenant and app, then turn it on. " if done["microsoft"] else "")
        + "Once you're in, set a password for each person on the Users page.",
        "success",
    )
    return resp


def _account(user_id: int):
    user = g.db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        abort(404)
    return user


@bp.get("/account")
@needs("settings.manage", kind="admin")
def account():
    """One account that may have been broken into: the button that shuts it out, what it did and what it left."""
    user = _account(request.args.get("user", 0, type=int))
    after = account_review.since()
    names = {t["id"]: t["name"] for t in g.db.execute("SELECT id, name FROM tenants")}
    return render_template(
        "trouble_account.html",
        user=user,
        mine=user["id"] == g.user["id"],
        days=account_review.DAYS,
        since=after[:10],
        left=account_review.left_behind(g.db, user["username"], after),
        downloads=account_review.downloads(g.db, user["username"], after),
        addresses=account_review.addresses(g.db, user["username"], after),
        browsers=g.db.execute("SELECT COUNT(*) FROM sessions WHERE user_id = ?", (user["id"],)).fetchone()[0],
        names=names,
    )


@bp.post("/account/<int:user_id>/secure")
@needs("settings.manage", kind="admin")
@confirm_first("shut an account out")
def secure(user_id: int):
    user = _account(user_id)
    back = redirect(url_for("trouble.account", user=user["id"]))
    if user["id"] == g.user["id"]:  # so there is always an Administrator left
        flash(
            "That's your own account. Change your password and sign out everywhere else on your Account page.", "error"
        )
        return back
    done = account_review.secure(g.db, g.user["username"], user)
    flash(
        f"{user['username']} is shut out: signed out of {plural(done['browsers'], 'browser')}, "
        f"{plural(done['tokens'], 'API token')} and {plural(done['links'], 'auditor link')} revoked. "
        "Now check what it left below.",
        "success",
    )
    return back


@bp.get("/client")
@needs("settings.manage", kind="admin")
def client():
    """The client picked on the page: its settings, where the button to cut it off is."""
    t = tenant_or_404(request.args.get("tenant", 0, type=int))
    return redirect(url_for("tenant_admin.manage", tenant_id=t["id"]) + "#cut-off")


@bp.post("/recovery-sheet.pdf")
@needs("settings.manage", kind="admin")
def sheet():
    cfg = _cfg()
    resp = pdf_response(
        "reports/recovery_sheet.html",
        "office-sentry-recovery-sheet",
        today=datetime.now(UTC),
        base_url=cfg.base_url,
        apps=recovery.apps(g.db),
        clients=recovery.clients(g.db),
        replace=recovery.also_replace(g.db, cfg),
    )
    recovery.mark_saved(g.db, cfg, g.user["username"])
    audit(g.db, g.user["username"], "recovery_sheet_saved")
    return resp
