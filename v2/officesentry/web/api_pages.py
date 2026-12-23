"""Session-only controls for the read-only API."""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..api import tokens
from . import public_demo
from .access import needs
from .api import portal_path
from .auth import confirm_password
from .bearer import MCP_PATH

bp = Blueprint("api_pages", __name__)


def _page(admin=False, secret=None):
    if g.public_demo and not public_demo.reading():
        abort(404)
    return render_template(
        "api_tokens.html",
        admin_page=admin,
        enabled=tokens.enabled(g.db),
        assistants=tokens.assistants_enabled(g.db),
        items=tokens.everyone(g.db) if admin else tokens.for_user(g.db, g.user["id"]),
        days=tokens.EXPIRY_DAYS,
        default_days=tokens.DEFAULT_DAYS,
        name_max=tokens.NAME_MAX,
        secret=secret,
        mcp_url=portal_path(MCP_PATH),
    )


@bp.get("/admin/api")
@needs("settings.manage", kind="admin")
def settings():
    return _page(admin=True)


@bp.post("/admin/api")
@needs("settings.manage", kind="admin")
def switch():
    return _switch(tokens.switch)


@bp.post("/admin/api/assistants")
@needs("settings.manage", kind="admin")
def switch_assistants():
    return _switch(tokens.switch_assistants)


def _switch(turn):
    if g.public_demo:
        abort(404)
    choice = request.form.get("enabled")
    if choice not in ("on", "off"):
        abort(400)
    if confirm_password():
        turn(g.db, choice == "on", g.user["username"])
    return redirect(url_for(".settings"))


@bp.get("/account/api")
@needs("api.tokens", kind="staff")
def personal():
    return _page()


@bp.post("/account/api")
@needs("api.tokens", kind="staff")
def issue():
    if g.public_demo or not tokens.enabled(g.db):
        abort(404)
    if confirm_password():
        try:
            _, secret = tokens.create(g.db, g.user, request.form.get("name", ""), request.form.get("days", type=int))
        except tokens.TokenError as exc:
            flash(str(exc), "error")
        else:
            # Never put a token in the session, a redirect or a flash message.
            return _page(secret=secret)
    return redirect(url_for(".personal"))


@bp.post("/account/api/revoke")
@needs("api.tokens", kind="staff")
def revoke():
    if g.public_demo:
        abort(404)
    owner = g.user["id"]
    if request.form.get("all") == "yes":
        tokens.revoke_all(g.db, owner, g.user["username"])
    elif not tokens.revoke(g.db, request.form.get("id", type=int), g.user["username"], owner_id=owner):
        abort(404)
    return redirect(url_for(".personal"))


@bp.post("/admin/api/revoke")
@needs("settings.manage", kind="admin")
def admin_revoke():
    if g.public_demo or not tokens.revoke(g.db, request.form.get("id", type=int), g.user["username"]):
        abort(404)
    return redirect(url_for(".settings"))
