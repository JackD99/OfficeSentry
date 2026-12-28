"""What's collected: what Office Sentry keeps beyond its first approval, for one client and for all of them.

* ``/tenants/<id>/extra-data`` (the client's Settings tab): the extra detail (``extra_data.py``), the audit log
  (``audit_addon.py``) and Defender for Endpoint (``defender_app.py``), how each stands for this client, the switch, and
  the one link its administrator approves the rest with (``approvals.py``).
* ``/admin/extra-data`` (settings): the same for every client at once, and the Microsoft apps that are still to be made.

It's all on for every client unless somebody switches it off here.
"""

from __future__ import annotations

import re
from itertools import groupby

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import app_setup, clouds, defender_app, extra_data, extra_data_delete, store, tasks
from ..auditlog import addon
from ..db import audit
from ..text import plural
from . import approvals, public_demo
from .access import can, needs, tenant_or_404, visible_tenants
from .branding import current_brand

bp = Blueprint("extra_data", __name__)


def _by_area(items) -> list[tuple[str, list]]:
    return [(area, list(found)) for area, found in groupby(items, key=lambda i: i.area)]


def _contact(tenant_id: int):
    return g.db.execute(
        "SELECT contact_name, contact_email FROM onboarding WHERE tenant_id = ?", (tenant_id,)
    ).fetchone()


def _message(template: str, tenant=None, **about) -> tuple[str, str]:
    """A message to send a client: its subject and its text."""
    text = render_template(
        f"emails/{template}.txt",
        tenant=tenant,
        contact=_contact(tenant["id"]) if tenant is not None else None,
        brand=current_brand(),
        **about,
    )
    subject, _, body = text.partition("\n")
    return subject.removeprefix("Subject: ").strip(), re.sub(r"\n{3,}", "\n\n", body).strip()


@bp.get("/tenants/<int:tenant_id>/extra-data")
@needs("clients.manage", kind="staff")
def client(tenant_id: int):
    t = tenant_or_404(tenant_id)
    items = extra_data.offered(g.db, t["id"])
    left = approvals.left(t) if t["consented_at"] else []
    return render_template(
        "extra_data_client.html",
        tenant=t,
        on=not extra_data.is_off(g.db, t["id"]),
        last=extra_data.last_for(g.db, t["id"]),
        held=extra_data.held(g.db, t["id"]),
        deleting=tasks.pending(g.db, extra_data_delete.key(t["id"])),
        areas=_by_area(items),
        parts=_parts(t),
        left=left,
        contact=_contact(t["id"]),
        ask=_message("approve_rest", t, left=left) if left else None,
        notice=_message("extra_data_notice", t, areas=_by_area(items)),
    )


def _parts(t) -> list[dict]:
    """The audit log and Defender for one client: how each stands, and the page it's managed on (None while its app
    hasn't been made)."""
    cloud, found = clouds.of(t), []
    row = addon.row_for(g.db, t["id"])
    here = addon.enabled(g.db)
    if why := clouds.missing(cloud, addon.COLLECTOR):
        state = addon.State("none", "Not available", "", why)
    elif here:
        state = addon.listed(row)
    elif addon.refused(g.db):
        state = addon.State("none", "Off", "", "Your team switched it off for every client.")
    else:
        state = NOT_SET_UP
    found.append(
        {
            "title": "Audit log",
            "about": "Who deleted, downloaded and shared files, and who opened someone else's mailbox.",
            "state": state,
            "href": url_for("audit_addon.client", tenant_id=t["id"]) if here else None,
        }
    )
    row, licensed = defender_app.row_for(g.db, t["id"]), defender_app.has_licence(g.db, t["id"])
    ready = defender_app.ready_connection(g.db, cloud.key) is not None
    if not cloud.defender:
        state = addon.State("none", "Not available", "", f"Microsoft doesn't offer it in {cloud.label}.")
    elif row is None and licensed is False:
        state = NO_LICENCE
    else:
        state = defender_app.state(row) if ready else NOT_SET_UP
    found.append(
        {
            "title": "Defender for Endpoint",
            "about": "The software on its devices, known weaknesses, and the updates that fix them.",
            "state": state,
            "href": url_for("defender_app.client", tenant_id=t["id"]) if ready and state is not NO_LICENCE else None,
        }
    )
    return found


NOT_SET_UP = addon.State(
    "none", "Not set up", "", "Its Microsoft app hasn't been made yet (Settings, What's collected)."
)
NO_LICENCE = addon.State("none", "Not needed", "", "No licence here includes Defender for Endpoint.")


def _back(t):
    return redirect(url_for(".client", tenant_id=t["id"]))


@bp.post("/tenants/<int:tenant_id>/extra-data")
@needs("clients.manage", kind="staff")
def start(tenant_id: int):
    t = tenant_or_404(tenant_id)
    extra_data.start(g.db, t["id"], g.user["username"])
    flash("Switched on. It comes with the next nightly collection.", "success")
    return _back(t)


@bp.post("/tenants/<int:tenant_id>/extra-data/stop")
@needs("clients.manage", kind="staff")
def stop(tenant_id: int):
    t = tenant_or_404(tenant_id)
    delete = request.form.get("delete") == "1"
    if _switch_off(t, delete):
        flash(
            "Switched off. No more of the extra detail is kept for this client"
            + (", and what was kept is being deleted." if delete else "."),
            "success",
        )
    return _back(t)


def _switch_off(t, delete: bool) -> bool:
    changed = extra_data.stop(g.db, t["id"], g.user["username"], delete=delete)
    if changed and delete:
        extra_data_delete.queue(g.db, t["id"], g.user["username"])
    return changed


@bp.post("/tenants/<int:tenant_id>/extra-data/sent")
@needs("clients.manage", kind="staff")
def mark_sent(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if t["consented_at"] and approvals.mark_sent(t, g.user["username"]):
        flash("Marked as sent. Office Sentry checks every hour whether they've approved.", "success")
    return _back(t)


# -- Every client -----------------------------------------------------------------------------------------------


def _clients() -> list:
    return [t for t in visible_tenants(g.db, g.user) if can("clients.manage", t["id"])]


def _to_make() -> tuple[str, list[str]] | None:
    """The first Microsoft cloud whose main app is made and that still lacks another one, with the kinds it lacks."""
    for c in store.list_connections(g.db):
        cloud = clouds.of(c).key
        if c["client_id"] and (kinds := app_setup.missing_apps(g.db, cloud)):
            return cloud, kinds
    return None


@bp.get("/admin/extra-data")
@needs("clients.manage", kind="staff")
def settings():
    items = [i for i in extra_data.ITEMS if i.built]
    clients = []
    for t in _clients():
        audit_log, defender = _parts(t)
        left = [a for a in approvals.left(t) if not a.returned] if t["consented_at"] else []
        clients.append((t, not extra_data.is_off(g.db, t["id"]), audit_log, defender, left))
    clients.sort(key=lambda c: (not c[4], c[0]["name"].lower()))
    return render_template(
        "extra_data.html",
        areas=_by_area(items),
        clients=clients,
        to_make=_to_make() if can("settings.manage") else None,
        names={"audit": "the audit log", "defender": "Defender for Endpoint"},
        notice=_message("extra_data_notice", areas=_by_area(items)),
        acting=not g.public_demo,
    )


@bp.post("/admin/extra-data")
@needs("clients.manage", kind="staff")
def save_many():
    """Switch the extra detail on or off for the clients that were chosen."""
    chosen = set(request.form.getlist("client", type=int))
    on, delete = request.form.get("on") == "1", request.form.get("delete") == "1"
    picked = [t for t in _clients() if t["id"] in chosen]
    if not picked:
        flash("Choose the clients first.", "error")
        return redirect(url_for(".settings"))
    for t in picked:
        if on:
            extra_data.start(g.db, t["id"], g.user["username"])
        else:
            _switch_off(t, delete)
    said = "comes with the next nightly collection" if on else "isn't kept any more"
    gone = ", and what was kept is being deleted" if delete and not on else ""
    flash(f"Saved for {plural(len(picked), 'client')}. The extra detail {said}{gone}.", "success")
    return redirect(url_for(".settings"))


def notice_waiting() -> bool:
    """Whether this person is to be told that every report is on now: until somebody who manages settings has been."""
    if g.get("db") is None or g.get("user") is None or public_demo.active(g.db) or not can("settings.manage"):
        return False
    return bool(g.db.execute("SELECT 1 FROM settings WHERE key = ?", (extra_data.NOTICE,)).fetchone())


@bp.post("/admin/extra-data/seen")
@needs("settings.manage", kind="staff")
def seen():
    """The notice an upgraded install shows has been read."""
    if g.db.execute("DELETE FROM settings WHERE key = ?", (extra_data.NOTICE,)).rowcount:
        audit(g.db, g.user["username"], "extra_data_notice_read")
    return redirect(url_for(".settings"))
