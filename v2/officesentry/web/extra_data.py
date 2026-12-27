"""Extra data: what's kept only for clients who have been told about it (``extra_data.py`` holds the list and the tick).

* ``/tenants/<id>/extra-data`` (the client's Settings tab): the list, a message to send the client, and the tick.
* ``/admin/extra-data`` (settings): the same for many clients at once, and how each one stands.

Whoever ticks says the client has been told. Their name and the time are kept with the tick and in the activity log.
"""

from __future__ import annotations

from itertools import groupby

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import extra_data, extra_data_delete, tasks
from ..text import plural
from .access import can, needs, tenant_or_404, visible_tenants
from .branding import current_brand

bp = Blueprint("extra_data", __name__)


def _by_area(items) -> list[tuple[str, list]]:
    return [(area, list(found)) for area, found in groupby(items, key=lambda i: i.area)]


def _message(items, tenant=None) -> tuple[str, str]:
    """The message to send a client: its subject and its text."""
    contact = None
    if tenant is not None:
        contact = g.db.execute(
            "SELECT contact_name, contact_email FROM onboarding WHERE tenant_id = ?", (tenant["id"],)
        ).fetchone()
    text = render_template(
        "emails/extra_data_notice.txt", areas=_by_area(items), tenant=tenant, contact=contact, brand=current_brand()
    )
    subject, _, body = text.partition("\n")
    return subject.removeprefix("Subject: ").strip(), body.strip()


@bp.get("/tenants/<int:tenant_id>/extra-data")
@needs("clients.manage", kind="staff")
def client(tenant_id: int):
    t = tenant_or_404(tenant_id)
    row = extra_data.row_for(g.db, t["id"])
    items = extra_data.offered(g.db, t["id"])
    missing = extra_data.not_told(g.db, t["id"])
    subject, body = _message(missing if row is not None else items, t)
    return render_template(
        "extra_data_client.html",
        tenant=t,
        row=row,
        last=extra_data.last_for(g.db, t["id"]),
        held=extra_data.held(g.db, t["id"]),
        deleting=tasks.pending(g.db, extra_data_delete.key(t["id"])),
        items=items,
        kept=_by_area([i for i in items if i not in missing]),
        missing=_by_area(missing),
        subject=subject,
        body=body,
    )


@bp.post("/tenants/<int:tenant_id>/extra-data")
@needs("clients.manage", kind="staff")
def save(tenant_id: int):
    t = tenant_or_404(tenant_id)
    back = redirect(url_for(".client", tenant_id=t["id"]))
    if request.form.get("told") != "1":
        flash("Tick that the client has been told first.", "error")
        return back
    try:
        extra_data.told(g.db, t["id"], request.form.getlist("item"), g.user["username"])
    except extra_data.ExtraDataError as exc:
        flash(str(exc), "error")
        return back
    flash("Saved. The extra data comes with the next nightly collection.", "success")
    return back


@bp.post("/tenants/<int:tenant_id>/extra-data/stop")
@needs("clients.manage", kind="staff")
def stop(tenant_id: int):
    t = tenant_or_404(tenant_id)
    delete = request.form.get("delete") == "1"
    if extra_data.stop(g.db, t["id"], g.user["username"], delete=delete):
        if delete:
            extra_data_delete.queue(g.db, t["id"], g.user["username"])
        flash(
            "Switched off. No more of the extra data is kept for this client"
            + (", and what was kept is being deleted." if delete else "."),
            "success",
        )
    return redirect(url_for(".client", tenant_id=t["id"]))


# -- Many clients at once ---------------------------------------------------------------------------------------


def _clients() -> list:
    return [t for t in visible_tenants(g.db, g.user) if can("clients.manage", t["id"])]


@bp.get("/admin/extra-data")
@needs("clients.manage", kind="staff")
def settings():
    items = [i for i in extra_data.ITEMS if i.built]
    clients = _clients()
    states = extra_data.states(g.db, [t["id"] for t in clients])
    subject, body = _message(items)
    return render_template(
        "extra_data.html",
        items=items,
        areas=_by_area(items),
        clients=[(t, *states[t["id"]]) for t in clients],
        subject=subject,
        body=body,
        acting=not g.public_demo,
    )


@bp.post("/admin/extra-data")
@needs("clients.manage", kind="staff")
def save_many():
    chosen = set(request.form.getlist("client", type=int))
    if not chosen or request.form.get("told") != "1":
        flash("Choose the clients, and tick that they've been told.", "error")
        return redirect(url_for(".settings"))
    n, refused = 0, []
    for t in _clients():
        if t["id"] in chosen:
            try:
                extra_data.told(g.db, t["id"], request.form.getlist("item"), g.user["username"])
                n += 1
            except extra_data.ExtraDataError as exc:
                refused.append(f"{t['name']}: {exc}")
    if refused:
        flash(f"Not saved for {plural(len(refused), 'client')}. {' '.join(refused[:5])}", "error")
    if n:
        flash(f"Saved for {plural(n, 'client')}. The extra data comes with the next nightly collection.", "success")
    return redirect(url_for(".settings"))
