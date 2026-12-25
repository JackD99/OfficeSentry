"""Settings → AI assistants, and a person's own connections: turning assistants on, making a connection, adding it
to the assistant and seeing that it worked.

An administrator's page (``settings``) has the switch, the clients assistants may read (``api/assistants.py``) and
every connection there is (``api/connections.py``); they make team connections there. Anyone who may use API tokens
makes a connection of their own on ``mine``. A connection's page (``connection``) says how to add it to each
assistant and whether a request has arrived, read from what the portal already records (``reach``).

A token is only ever on the page that answers the form that made it: never in a redirect, the session or a flash.
"""

from __future__ import annotations

from datetime import UTC, datetime

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .. import permissions
from .. import reach as portal_reach
from ..api import assistants, connections, tokens
from ..formatting import when
from ..times import ISO
from . import public_demo
from .access import can, needs, visible_tenants
from .api import portal_path
from .bearer import MCP_PATH
from .confirm import confirm_first
from .current import app_config

bp = Blueprint("assistant_pages", __name__)

AREA_TITLES = {c.key: c.title for c in permissions.CAPABILITIES if c.key in connections.AREAS}


def _not_on_the_demo() -> None:
    if g.public_demo:
        abort(404)


def _reads(token: tokens.Token) -> dict:
    """What a connection reads, in words for the table."""
    if token.purpose != tokens.TEAM:
        return {"what": f"What {token.username} can open", "clients": None}
    team = connections.team(g.db, token.id)
    return {
        "what": ", ".join(AREA_TITLES[a] for a in team.areas) or "Nothing",
        "areas": len(team.areas),
        "clients": None if team.every_client else len(team.clients),
    }


def _rows(items: list[tokens.Token]) -> list[dict]:
    holders = {}
    for t in items:
        if t.purpose == tokens.TEAM and t.user_id not in holders:
            holder = g.db.execute("SELECT * FROM users WHERE id = ?", (t.user_id,)).fetchone()
            holders[t.user_id] = connections.stands(g.db, holder)
    return [
        {"token": t, "reads": _reads(t), "stopped": t.purpose == tokens.TEAM and not holders[t.user_id]} for t in items
    ]


def _steps(on: bool, rows: list[dict], readable: int = 1) -> list[dict]:
    """The setup, in order, each step done when the portal can see it is. Turned on with no client to read isn't
    done: an assistant would connect and find nothing."""
    live = [r for r in rows if r["token"].active and not r["stopped"]]
    used = [r for r in live if r["token"].mcp_used_at]
    waiting = next((r["token"] for r in live if not r["token"].mcp_used_at), None)
    return [
        {"key": "on", "title": "Turn AI assistants on and choose the clients they may read", "done": on and readable},
        {"key": "connection", "title": "Create a connection", "done": bool(live)},
        {"key": "add", "title": "Add it to your assistant", "done": bool(used), "waiting": waiting},
        {"key": "check", "title": "See that it worked", "done": bool(used), "waiting": waiting},
    ]


# -- The administrator's page -------------------------------------------------------------------------------


@bp.get("/admin/assistants")
@needs("settings.manage", kind="admin")
def settings():
    if g.public_demo and not public_demo.reading():
        abort(404)
    tenants = visible_tenants(g.db, g.user, archived=True)
    chosen = assistants.choice(g.db)
    on = tokens.assistants_enabled(g.db)
    rows = _rows(connections.listed(g.db))
    readable = {t["id"] for t in tenants if chosen.reads(t["id"])}
    return render_template(
        "assistants.html",
        admin_page=True,
        on=on,
        api_on=tokens.enabled(g.db),
        rows=rows,
        steps=_steps(on, rows, len(readable)),
        tenants=tenants,
        readable=readable,
        new_clients=chosen.new,
        mcp_url=portal_path(MCP_PATH),
        reach=public_demo.REACH if g.public_demo else reach_of_server(),
        closed=not g.public_demo and portal_reach.clients_shut_out(app_config()),
    )


def _team_form(token: tokens.Token | None = None, draft: dict | None = None):
    tenants = [t for t in visible_tenants(g.db, g.user) if assistants.choice(g.db).reads(t["id"])]
    team = connections.team(g.db, token.id) if token else None
    reads = draft or {
        "areas": set(team.areas) if team else set(),
        "clients": set(team.clients) if team else set(),
        "every_client": team.every_client if team else False,
        "name": token.name if token else "",
    }
    return render_template(
        "assistant_team.html",
        token=token,
        reads=reads,
        areas=[(key, AREA_TITLES[key]) for key in connections.AREAS],
        tenants=tenants,
        left_out=len(visible_tenants(g.db, g.user)) - len(tenants),
        days=tokens.EXPIRY_DAYS,
        default_days=tokens.DEFAULT_DAYS,
        name_max=tokens.NAME_MAX,
    )


def _sent() -> dict:
    form = request.form
    return {
        "name": form.get("name", ""),
        "areas": set(form.getlist("areas")),
        "clients": set(form.getlist("tenants", type=int)),
        "every_client": form.get("clients") == "every",
    }


@bp.get("/admin/assistants/team/new")
@needs("settings.manage", kind="admin")
def new_team():
    _not_on_the_demo()
    return _team_form() if tokens.assistants_enabled(g.db) else _turn_on_first()


def _turn_on_first():
    """Nobody is handed a token or an address that can't work yet without being told."""
    flash("Turn AI assistants on first. Until then an assistant is told there's nothing at the address.", "error")
    return redirect(url_for(".settings"))


@bp.post("/admin/assistants/team")
@needs("settings.manage", kind="admin")
@confirm_first("make a connection for AI assistants")
def create_team():
    _not_on_the_demo()
    if not tokens.assistants_enabled(g.db):
        return _turn_on_first()
    sent = _sent()
    if not sent["areas"] <= set(connections.AREAS):
        abort(400)
    try:
        made, secret = connections.create(
            g.db,
            g.user,
            sent["name"],
            request.form.get("days", type=int),
            sent["areas"],
            sent["clients"],
            sent["every_client"],
        )
    except tokens.TokenError as exc:
        flash(str(exc), "error")
        return _team_form(draft=sent)
    return _connection_page(made, secret)


def _team_or_404(connection_id: int) -> tokens.Token:
    _not_on_the_demo()
    token = tokens.get(g.db, connection_id)
    if token is None or token.purpose != tokens.TEAM or not token.active:
        abort(404)
    return token


@bp.get("/admin/assistants/team/<int:connection_id>")
@needs("settings.manage", kind="admin")
def edit_team(connection_id: int):
    return _team_form(_team_or_404(connection_id))


def _reads_more() -> bool:
    sent = _sent()
    token = tokens.get(g.db, request.view_args["connection_id"])
    if token is None or token.purpose != tokens.TEAM or not sent["areas"] <= set(connections.AREAS):
        return False  # the view answers 404 or 400 without asking who they are
    return connections.widens(g.db, token.id, sent["areas"], sent["clients"], sent["every_client"])


@bp.post("/admin/assistants/team/<int:connection_id>")
@needs("settings.manage", kind="admin")
@confirm_first("let a connection for AI assistants read more", when=_reads_more)
def save_team(connection_id: int):
    token = _team_or_404(connection_id)
    sent = _sent()
    if not sent["areas"] <= set(connections.AREAS):
        abort(400)
    try:
        connections.change(g.db, token, sent["areas"], sent["clients"], sent["every_client"], g.user["username"])
    except tokens.TokenError as exc:
        flash(str(exc), "error")
        return _team_form(token, draft=sent | {"name": token.name})
    flash(f"{token.name} reads that from its next request.", "success")
    return redirect(url_for(".settings"))


@bp.post("/admin/assistants/team/<int:connection_id>/replace")
@needs("settings.manage", kind="admin")
@confirm_first("replace a connection's token")
def replace_team(connection_id: int):
    token = _team_or_404(connection_id)
    days = request.form.get("days", type=int) or tokens.DEFAULT_DAYS
    try:
        made, secret = connections.replace(g.db, token, g.user, days)
    except tokens.TokenError as exc:
        flash(str(exc), "error")
        return redirect(url_for(".settings"))
    return _connection_page(made, secret)


@bp.post("/admin/assistants/revoke")
@needs("settings.manage", kind="admin")
def admin_revoke():
    """Turn any connection off. It stops at once, and never asks who they are first."""
    _not_on_the_demo()
    if not tokens.revoke(g.db, request.form.get("id", type=int), g.user["username"]):
        abort(404)
    flash("That connection is off. The assistant using it can't read anything now.", "success")
    return redirect(url_for(".settings"))


# -- A person's own -----------------------------------------------------------------------------------------


@bp.get("/account/assistants")
@needs("api.tokens", kind="staff")
def mine():
    _not_on_the_demo()
    rows = _rows(connections.listed(g.db, g.user["id"]))
    on = tokens.assistants_enabled(g.db)
    return render_template(
        "assistants.html",
        admin_page=False,
        on=on,
        rows=rows,
        steps=_steps(on, rows)[1:],
        nothing_to_read=on and not _clients_read(g.user),
        days=tokens.EXPIRY_DAYS,
        default_days=tokens.DEFAULT_DAYS,
        name_max=tokens.NAME_MAX,
    )


@bp.post("/account/assistants")
@needs("api.tokens", kind="staff")
@confirm_first("make a connection for an AI assistant")
def create_mine():
    _not_on_the_demo()
    if not tokens.assistants_enabled(g.db):
        abort(404)
    try:
        made, secret = tokens.create(
            g.db, g.user, request.form.get("name", ""), request.form.get("days", type=int), purpose=tokens.ASSISTANT
        )
    except tokens.TokenError as exc:
        flash(str(exc), "error")
        return redirect(url_for(".mine"))
    return _connection_page(made, secret)


@bp.post("/account/assistants/revoke")
@needs("api.tokens", kind="staff")
def revoke_mine():
    _not_on_the_demo()
    token = tokens.get(g.db, request.form.get("id", type=int) or 0)
    if token is None or token.purpose == tokens.TEAM:  # a team connection is the administrators' to turn off
        abort(404)
    if not tokens.revoke(g.db, token.id, g.user["username"], owner_id=g.user["id"]):
        abort(404)
    flash("That connection is off.", "success")
    return redirect(url_for(".mine"))


# -- One connection: how to add it, and whether it worked ---------------------------------------------------


def _mine_or_404(connection_id: int) -> tokens.Token:
    """A connection the person may look at: their own, or any for whoever manages settings. A team connection is
    only ever the administrators'."""
    _not_on_the_demo()
    token = tokens.get(g.db, connection_id)
    admin = can("settings.manage")
    if token is None or not (admin or (token.user_id == g.user["id"] and token.purpose != tokens.TEAM)):
        abort(404)
    return token


def reach_of_server() -> dict:
    """What the portal knows about who can reach it, from how it was deployed: whether the web server in front only
    lets listed addresses in, and whether it lets any through to the MCP server for assistants. For administrators,
    and never the addresses themselves: they include the office's."""
    cfg = app_config()
    everyone = not cfg.portal_ips or "0.0.0.0/0" in cfg.portal_ips.split()
    return {"limited": not everyone, "assistants": bool(cfg.assistant_ips.split())}


def _clients_read(owner, team: connections.Team | None = None) -> int:
    """How many clients an assistant reads for this person, or for a team connection: theirs, less any left out of
    AI assistants."""
    reads = assistants.choice(g.db).reads
    if team is not None:
        live = {r[0] for r in g.db.execute("SELECT id FROM tenants WHERE archived_at IS NULL")}
        return sum(1 for tid in (live if team.every_client else team.clients & live) if reads(tid))
    return sum(1 for t in visible_tenants(g.db, owner) if reads(t["id"]))


CLAUDE_SAYS = 'Claude says "Couldn\'t find an MCP server at this URL" or "Couldn\'t reach Office Sentry".'


def reach(token: tokens.Token) -> dict:
    """Why this connection's assistant isn't working yet, as far as the portal can tell, or that it is. In order:
    the connection itself is off or stopped; AI assistants are turned off; it has connected (and whether it has
    any client to read); then, for an administrator who can read the activity log anyway, the latest wrong token or
    request with no token that reached the MCP server since the connection was made (anyone else sees only what
    their own token did). Either may be a stranger's: a
    provider's addresses are shared by its customers, so they're worded as "a request", never "your assistant"."""
    holder = g.db.execute("SELECT * FROM users WHERE id = ?", (token.user_id,)).fetchone()
    if not token.active:
        return {"state": "off", "title": "This connection is off", "text": "Make a new one to connect an assistant."}
    if token.purpose == tokens.TEAM and not connections.stands(g.db, holder):
        return {
            "state": "off",
            "title": "This connection has stopped",
            "text": f"{token.username}, who made it, isn't an administrator here any more. An administrator can "
            "replace its token to carry it on.",
        }
    if not tokens.assistants_enabled(g.db):
        return {
            "state": "refused",
            "title": "AI assistants are turned off",
            "text": "Until an administrator turns them on in Settings, AI assistants, an assistant is told there's "
            f"nothing at this address. {CLAUDE_SAYS}",
        }
    if token.mcp_used_at:
        team = connections.team(g.db, token.id) if token.purpose == tokens.TEAM else None
        asked = f"The assistant last asked {when(token.last_used_at)}, from {token.last_address}."
        if not _clients_read(holder, team):
            return {
                "state": "refused",
                "title": "Connected, but it can't read any client yet",
                "text": f"{asked} No client it was given is allowed for AI assistants, so every answer it gets is "
                "empty. An administrator ticks clients in Settings, AI assistants.",
            }
        return {"state": "connected", "title": "Connected", "text": asked}
    if can("settings.manage") and can("activity_log.read"):
        wrong = g.db.execute(
            "SELECT ts, ip FROM audit_log WHERE action = 'api_token_refused' AND ts >= ? AND detail LIKE ?"
            " ORDER BY id DESC LIMIT 1",
            (token.created_at, f"%POST {MCP_PATH}"),
        ).fetchone()
        if wrong:
            return {
                "state": "refused",
                "title": "A request arrived, but its token wasn't right",
                "text": f"A request reached Office Sentry {when(wrong['ts'])} from {wrong['ip']} with a token that "
                "doesn't work. If it was this assistant, paste the token again. In Claude, choose the sign-in method "
                "API key and send it as Authorization: Bearer.",
            }
        knock = tokens.last_knock(g.db)
        if knock and knock.strftime(ISO) >= token.created_at:
            return {
                "state": "waiting",
                "title": "A request arrived without a token",
                "text": f"Something reached this address {when(knock.strftime(ISO))} and sent no token. An "
                "assistant does that once when you add the address, so carry on and give it the token. If it stays "
                "like this, the token isn't being sent.",
            }
    waited = datetime.now(UTC) - datetime.fromisoformat(token.created_at.replace("Z", "+00:00"))
    return {
        "state": "waiting",
        "title": "Waiting for the assistant's first request",
        "text": "Nothing has reached Office Sentry with this token yet."
        if waited.total_seconds() > 120
        else "This page updates by itself when the assistant gets through.",
    }


def _connection_page(token: tokens.Token, secret: str | None = None):
    return render_template(
        "assistant_connect.html",
        token=token,
        secret=secret,
        reads=_reads(token),
        check=reach(token),
        server=reach_of_server() if can("settings.manage") else None,
        mcp_url=portal_path(MCP_PATH),
        back=url_for(".mine" if token.user_id == g.user["id"] and token.purpose != tokens.TEAM else ".settings"),
    )


@bp.get("/assistants/<int:connection_id>")
@needs("api.tokens", kind="staff")
def connection(connection_id: int):
    return _connection_page(_mine_or_404(connection_id))


@bp.get("/assistants/<int:connection_id>/status")
@needs("api.tokens", kind="staff")
def status(connection_id: int):
    """What ``connection``'s page asks every few seconds while it waits."""
    return jsonify(reach(_mine_or_404(connection_id)))
