"""Azure for one client (``/tenants/<id>/azure``, in its Settings tab): switch it on, send the client the steps that
give Office Sentry the Reader role, see whether it's there, and switch it off. ``azure.py`` does the work."""

from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import arm, azure, clouds, store, tasks
from .. import azure_facts as facts
from ..db import audit
from .access import needs, tenant_or_404
from .branding import current_brand

bp = Blueprint("azure", __name__)

APP = "Office Sentry"


def _app(t) -> dict:
    """The app as the client's own directory knows it, from the last connection check: its name there, and the ID
    Azure's command line wants."""
    run = store.latest_run(g.db, t["id"], "connection")
    found = store.run_objects(g.db, run["id"], "connection") if run else []
    found = found[0] if found else {}
    connection = store.get_connection(g.db, t["connection_id"]) if t["connection_id"] else None
    name = found.get("app_name") or (connection["name"] if connection else "") or APP
    service_principal = found.get("service_principal_id")
    return {"name": name, "id": service_principal if arm.GUID.match(str(service_principal)) else ""}


def _directory(t) -> str:
    """The client's directory ID, when it's known without asking Microsoft: a page never waits for that."""
    ref = (t["tenant_ref"] or "").lower()
    if arm.GUID.match(ref):
        return ref
    run = store.latest_run(g.db, t["id"], "tenant_profile")
    found = store.run_objects(g.db, run["id"], "organization") if run else []
    said = str(found[0].get("_id") or "") if found else ""
    return said.lower() if arm.GUID.match(said) else ""


def _too_much(t) -> list[dict]:
    """The roles Office Sentry holds in the client's Azure that let it do more than read, at the last collection."""
    run = store.latest_run(g.db, t["id"], "azure_security")
    found = store.run_objects(g.db, run["id"], "azure_status") if run else []
    own = found[0].get("own") if found else None
    return [r for r in own if isinstance(r, dict)] if isinstance(own, list) else []


@bp.get("/tenants/<int:tenant_id>/azure")
@needs("clients.manage", kind="staff")
def client(tenant_id: int):
    t = tenant_or_404(tenant_id)
    row = azure.row_for(g.db, t["id"])
    on = azure.wanted(row)
    contact = g.db.execute("SELECT contact_name, contact_email FROM onboarding WHERE tenant_id = ?", (t["id"],))
    context = {
        "tenant": t,
        "row": row,
        "on": on,
        "state": azure.state(row),
        "problem": azure.problem(t),
        "app": _app(t),
        "directory": _directory(t),
        "cloud": clouds.of(t),
        "contact": contact.fetchone(),
    }
    email = render_template("emails/azure_request.txt", brand=current_brand(), **context)
    subject, _, body = email.partition("\n")
    runs = [store.latest_run(g.db, t["id"], c, successful=False) for c in azure.COLLECTORS]
    return render_template(
        "azure_client.html",
        subject=subject.removeprefix("Subject: ").strip(),
        body=body.strip(),
        last_run=max((r for r in runs if r), key=lambda r: r["id"], default=None),
        stored=any(store.latest_run(g.db, t["id"], c) for c in azure.COLLECTORS),
        too_much=_too_much(t) if on else [],
        strong=facts.STRONG,
        just_given=azure.JUST_GIVEN,
        checking=tasks.pending(g.db, f"azure_check:{t['id']}"),
        deleting=tasks.pending(g.db, f"azure_delete:{t['id']}"),
        **context,
    )


def _back(t):
    return redirect(url_for("azure.client", tenant_id=t["id"]))


@bp.post("/tenants/<int:tenant_id>/azure/on")
@needs("clients.manage", kind="staff")
def switch_on(tenant_id: int):
    t = tenant_or_404(tenant_id)
    try:
        azure.switch_on(g.db, t, g.user["username"])
    except azure.AzureProblem as exc:
        flash(str(exc), "error")
        return _back(t)
    flash(
        f"Azure is on for {t['name']}. Send its administrator the steps below: Office Sentry starts reading once the "
        "role is there.",
        "success",
    )
    return _back(t)


@bp.post("/tenants/<int:tenant_id>/azure/check")
@needs("clients.manage", kind="staff")
def check(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if not azure.wanted(azure.row_for(g.db, t["id"])):
        flash("Switch Azure on for this client first.", "error")
    elif not t["enabled"] or t["archived_at"]:
        flash("This client is paused or archived, so Office Sentry doesn't sign in to it.", "error")
    else:
        azure.queue_check(g.db, t["id"], user=g.user["username"], priority=tasks.PRIORITY_WAITING)
        audit(g.db, g.user["username"], "azure_check_requested", t["id"])
        flash("Checking: Office Sentry is asking Azure what it can see. Reload in a minute for the answer.", "success")
    return _back(t)


@bp.post("/tenants/<int:tenant_id>/azure/off")
@needs("clients.manage", kind="staff")
def switch_off(tenant_id: int):
    t = tenant_or_404(tenant_id)
    delete = request.form.get("delete") == "1"
    azure.switch_off(g.db, t, g.user["username"], delete=delete)
    flash(
        f"Azure is off for {t['name']}, and nothing more is read."
        + (" What was collected is being deleted." if delete else ""),
        "success",
    )
    return _back(t)
