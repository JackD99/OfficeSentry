"""Session-only controls for the read-only API."""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..api import assistants, tokens
from ..store import atomic
from .access import needs, tenant_or_404, visible_tenants
from .api import portal_path
from .bearer import MCP_PATH
from .confirm import confirm_first

bp = Blueprint("api_pages", __name__)


def _page(admin=False, secret=None):
    if g.public_demo:
        abort(404)
    new, readable, tenants = None, set(), []
    if admin:
        tenants = visible_tenants(g.db, g.user, archived=True)
        chosen = assistants.choice(g.db)
        new, readable = chosen.new, {t["id"] for t in tenants if chosen.reads(t["id"])}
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
        tenants=tenants,
        readable=readable,
        new_clients=new,
    )


@bp.get("/admin/api")
@needs("settings.manage", kind="admin")
def settings():
    return _page(admin=True)


def _turning_on() -> bool:
    """Turning either off stops access, which should never wait for a code."""
    return request.form.get("enabled") == "on"


@bp.post("/admin/api")
@needs("settings.manage", kind="admin")
@confirm_first("turn the API on", when=_turning_on)
def switch():
    tokens.switch(g.db, _on_or_off() == "on", g.user["username"])
    return redirect(url_for(".settings"))


def _ticked() -> tuple[set[int], set[int]]:
    """The clients ticked on the form, and all it listed."""
    return tuple(set(request.form.getlist(name, type=int)) for name in ("tenants", "shown"))


def _assistants_read_more() -> bool:
    """Whether saving lets assistants read anything they can't now. Leaving clients out never asks."""
    if not _turning_on():
        return False
    now = assistants.choice(g.db)
    ticked, shown = _ticked()
    return (
        not tokens.assistants_enabled(g.db)
        or any(not now.reads(tid) for tid in ticked & shown)
        or (request.form.get("new") == assistants.ALLOWED and now.new != assistants.ALLOWED)
    )


@bp.post("/admin/api/assistants")
@needs("settings.manage", kind="admin")
@confirm_first("let AI assistants in", when=_assistants_read_more)
def switch_assistants():
    """Turn AI assistants off, or on with the clients they may read. Sent again while they're on, "on" saves that
    choice."""
    if _on_or_off() == "off":
        tokens.switch_assistants(g.db, False, g.user["username"])
        return redirect(url_for(".settings"))
    new = request.form.get("new")
    if new not in assistants.CHOICES:
        abort(400)
    ticked, shown = _ticked()
    who = g.user["username"]
    with atomic(g.db):  # the choice first, so nobody is let in without it
        if tokens.enabled(g.db):
            assistants.save(g.db, new, ticked, shown, who)
            if not tokens.switch_assistants(g.db, True, who):
                flash("Saved.", "success")
    return redirect(url_for(".settings"))


def _on_or_off() -> str:
    if g.public_demo:
        abort(404)
    choice = request.form.get("enabled")
    if choice not in ("on", "off"):
        abort(400)
    return choice


@bp.post("/tenants/<int:tenant_id>/assistants")
@needs("settings.manage", kind="admin")
@confirm_first("let AI assistants read a client", when=lambda: request.form.get("choice") == assistants.ALLOWED)
def set_client(tenant_id: int):
    """Whether AI assistants may read one client, from its Manage page. Leaving it out never asks."""
    tenant = tenant_or_404(tenant_id)
    choice = request.form.get("choice")
    if choice not in assistants.CHOICES:
        abort(400)
    allowed = choice == assistants.ALLOWED
    assistants.set_client(g.db, tenant, allowed, g.user["username"])
    said = "AI assistants may read this client." if allowed else "AI assistants can't see this client any more."
    flash(said, "success")
    return redirect(url_for("tenant_admin.manage", tenant_id=tenant["id"]))


@bp.get("/account/api")
@needs("api.tokens", kind="staff")
def personal():
    return _page()


@bp.post("/account/api")
@needs("api.tokens", kind="staff")
@confirm_first("make an API token")
def issue():
    if g.public_demo or not tokens.enabled(g.db):
        abort(404)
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
