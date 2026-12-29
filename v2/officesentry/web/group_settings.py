"""A client group's *Settings for this group*: the settings for all clients that its clients get another value of, and
which group comes first where a client is in two. The rows and the form are ``client_overrides``'s; what a change does
to each client is ``settings_reach``'s, and ``portal_changes.saved`` asks before older history goes.

For whoever manages client groups, so sees every client; changing one needs *Settings* too."""

from __future__ import annotations

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import client_settings, tenant_groups
from ..client_settings import InGroup
from ..db import audit
from . import client_overrides, portal_changes
from .access import can, manages_groups, needs, refused
from .client_overrides import GROUP_SAVED, TAKES_EFFECT, anchor
from .confirm import confirm_first

bp = Blueprint("group_settings", __name__)


def _group_or_404(group_id: int):
    if not manages_groups():
        refused("tenant groups")
        abort(403)
    group = tenant_groups.get(g.db, group_id)
    if group is None:
        abort(404)
    return group


@bp.get("/admin/groups/<int:group_id>/settings")
@needs("clients.manage", kind="staff")
def page(group_id: int):
    group = _group_or_404(group_id)
    areas = client_overrides.group_areas(group)
    if not can("settings.manage"):  # as on a client's page
        areas = [a for a in areas if a.title != "Licence prices"]
    return render_template(
        "client_overrides.html",
        tenant=None,
        group=group,
        areas=areas,
        own=sum(r.own for a in areas for r in a.rows),
        grouped=0,
        clients=len(tenant_groups.members(g.db, group_id)),
        order=client_settings.ranked(g.db),
        editable=can("settings.manage") and not g.public_demo,
        support_limits=client_overrides.SUPPORT_LIMITS,
        anchor=anchor,
    )


def _asks() -> bool:
    return client_overrides.asks_for_all_clients()


@bp.post("/admin/groups/<int:group_id>/settings")
@needs("clients.manage", "settings.manage", kind="staff")
@confirm_first("change what's sent, shared, read or kept for a group of clients", when=_asks)
def save(group_id: int):
    group = _group_or_404(group_id)
    key, action = request.form.get("key", ""), request.form.get("action", "")
    if action not in ("save", "clear") or key not in GROUP_SAVED:
        abort(400)
    if key in client_settings.SEAT_KEYS and not can("billing.manage"):
        abort(403)
    if key in client_overrides.LEAVES_OUT and request.form.get("value", client_settings.OUT) != client_settings.OUT:
        abort(400)  # a group leaves its clients out, or says nothing
    clear = action == "clear"
    values, problem = client_overrides.group_typed(key, clear)
    back = url_for(".page", group_id=group_id, _anchor=anchor(key))
    if problem:
        flash(problem, "error")
        return redirect(back)

    def change():
        for k, raw in values.items():
            client_overrides.store(InGroup(group_id), k, raw, name=group["name"])

    asked = portal_changes.saved(
        change,
        title=f"Delete older history for clients in “{group['name']}”?",
        button="Save and delete older history",
        # A link that only adds an anchor to the address it's on doesn't load anything, so Cancel's differs.
        back=url_for(".page", group_id=group_id, cancelled=1, _anchor=anchor(key)),
        settings_ask=False,
    )
    if asked:
        return asked
    words = f"The clients in “{group['name']}” " + (
        "follow the setting for all clients again." if clear else "have it now, except those with a value of their own."
    )
    flash(words + (f" {TAKES_EFFECT}" if key in client_settings.RETENTION_KEYS else ""), "success")
    return redirect(back)


@bp.post("/admin/groups/<int:group_id>/settings/first")
@needs("clients.manage", "settings.manage", kind="staff")
@confirm_first("change which client group comes first")
def move_up(group_id: int):
    """Put a group above the one that came before it."""
    group = _group_or_404(group_id)

    def change():
        if client_settings.move_up(g.db, group_id):
            order = ", ".join(r["name"] for r in client_settings.ranked(g.db))
            audit(g.db, g.user["username"], "group_settings_order_changed", detail=order)

    asked = portal_changes.saved(
        change,
        title=f"Move “{group['name']}” up?",
        button="Move it up",
        back=url_for("groups.index"),
    )
    if asked:
        return asked
    flash(f"“{group['name']}” moved up.", "success")
    return redirect(url_for("groups.index", _anchor="which-first"))
