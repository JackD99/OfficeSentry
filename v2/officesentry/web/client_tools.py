"""The *Your own tools* part of a client's setup checklist (``client_tools.py``), as the signed-in person may see it.

Somebody who can open an item's page sees all of it, with a link there. Somebody who can't, but adds and manages the
client, is told what's left without a company's name, so they know whom to ask. Agreed seats are the MSP's own business
and are only ever shown to people who can open them. A client's own people see none of this.
"""

from __future__ import annotations

from dataclasses import dataclass

from flask import Blueprint, abort, flash, g, redirect, request, url_for

from .. import client_tools
from .access import can, can_open, is_staff, needs, tenant_or_404

bp = Blueprint("client_tools", __name__)

ASK = "Ask somebody who manages settings to set it up."


@dataclass(frozen=True)
class Shown:
    item: client_tools.Item
    says: str
    href: str = ""  # where to set it up; empty for somebody who can't open it
    can_skip: bool = False


def _opens(entry, tenant_id: int) -> str:
    """The address of the page that sets an item up, or nothing when this person can't open it."""
    args = {"tenant_id": tenant_id} if entry.of_client else {}
    if not can_open(entry.page, **args):
        return ""
    return url_for(entry.page, **args, _anchor=entry.anchor or None)


def _shown(item: client_tools.Item, tenant_id: int) -> Shown | None:
    manages, href = can("clients.manage", tenant_id), _opens(item, tenant_id)
    if href:
        return Shown(item, item.says, href, manages and item.may_skip)
    if not manages or not item.in_short or not (item.left or item.state == client_tools.SKIPPED):
        return None
    return Shown(item, f"{item.in_short} {ASK}" if item.left else item.in_short, can_skip=item.may_skip)


def shown(tenants) -> dict[int, list[Shown]]:
    """What this person sees of each client's items, by the client's ID."""
    if not is_staff():
        return {t["id"]: [] for t in tenants}
    found = client_tools.for_clients(g.db, tenants)
    return {tid: [s for i in items if (s := _shown(i, tid))] for tid, items in found.items()}


def to_stop(tenant) -> list[tuple[client_tools.Stop, str, str]]:
    """What a leaving client still has in the MSP's tools: each with what to say and where to look."""
    out = []
    for stop in client_tools.to_stop(g.db, tenant):
        if href := _opens(stop, tenant["id"]):
            out.append((stop, stop.says, href))
        elif stop.in_short:
            out.append((stop, stop.in_short, ""))
    return out


@bp.post("/tenants/<int:tenant_id>/setup/needed")
@needs("clients.manage", kind="staff")
def needed(tenant_id: int):
    """Mark one of the client's items as not needed, or as needed after all."""
    t = tenant_or_404(tenant_id)
    want = request.form.get("needed")
    entry = next((s for s in shown([t])[t["id"]] if s.item.key == request.form.get("item")), None)
    if entry is None or not entry.can_skip or want not in ("0", "1"):
        abort(400)
    if client_tools.set_needed(g.db, t, entry.item, want == "1", g.user["username"]):
        what = "is on the list again" if want == "1" else f"isn't needed for {t['name']}"
        flash(f"{entry.item.title} {what}.", "success")
    if request.form.get("back") == "overview":
        return redirect(url_for("tenants.tenant", tenant_id=t["id"]))
    return redirect(url_for("tenant_admin.manage", tenant_id=t["id"], _anchor="tools"))
