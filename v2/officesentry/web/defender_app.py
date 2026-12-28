"""The Defender app's pages (``defender_app.py`` does the work).

* ``/admin/defender`` (settings): creating the app with the same device sign-in as the App connection page
  (``app_setup``, purpose "defender"), or by hand, and where each client has got. Its certificate and client ID are kept
  on the App connection page with the shared app's.
* ``/tenants/<id>/defender`` (the client's Settings tab): sending the client its approval link, and checking. Only
  there once the app is made.

A client's link (``client_link``) works like the audit log's: it never expires, comes back to
``/consent/callback`` without a sign-in, and the public thank-you page (``client_returned``) records nothing but "they
say they approved"; only signing in as the app (``defender_app.confirm``) confirms it. Its state is signed with a salt
of its own, so no other link can stand in for it.
"""

from __future__ import annotations

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for
from itsdangerous import BadSignature, URLSafeSerializer

from .. import app_setup, clouds, defender_app, entra, store, tasks
from ..certs import generate_certificate
from ..connection_check import explain
from ..db import audit, audit_counted
from . import public_demo
from .access import can, needs, tenant_or_404, visible_tenants
from .branding import current_brand
from .confirm import confirm_first
from .current import app_config

bp = Blueprint("defender_app", __name__)

PURPOSE = "defender"


def _serializer() -> URLSafeSerializer:
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt="client-consent-defender")


def _redirect_uri() -> str:
    return app_config().base_url + url_for("tenants.consent_callback")


def client_link(t, connection) -> str | None:
    """The link that asks this client's Global Administrator to approve the Defender app, or None while there's none
    with a client ID in the client's cloud."""
    if connection is None or not connection["client_id"] or clouds.of(connection).key != clouds.of(t).key:
        return None
    state = _serializer().dumps({"t": t["id"], "c": t["created_at"]})
    return entra.admin_consent_url(connection["client_id"], t["tenant_ref"], _redirect_uri(), state, clouds.of(t).key)


def client_link_tenant(state: str):
    """The tenant a Defender link's state names, or None when it isn't one."""
    try:
        data = _serializer().loads(state or "")
    except BadSignature:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("t"), int) or not isinstance(data.get("c"), str):
        return None
    tenant = store.get_tenant(g.db, data["t"])
    return tenant if tenant is not None and tenant["created_at"] == data["c"] else None


def client_returned(t):
    """A client's administrator back from Microsoft's consent page. Records only that they say they approved (and
    queues the sign-in that confirms it), and never shows Microsoft's text."""
    from . import approvals

    error = request.args.get("error")
    approved = not error and request.args.get("admin_consent", "").lower() == "true"
    audit_counted(
        g.db,
        "defender_consent_returned" if approved else "defender_consent_not_granted",
        (request.remote_addr or "")[:64],
    )
    if approved and defender_app.enabled(g.db) and not t["archived_at"] and not public_demo.active(g.db):
        defender_app.client_approved(g.db, t)
    if g.get("user") is not None and can("clients.manage"):
        flash(
            "Approved. Office Sentry is signing in to confirm; this page updates once it has."
            if approved
            else "It wasn't approved.",
            "success" if approved else "error",
        )
        if not defender_app.enabled(g.db):
            return redirect(url_for("tenants.tenant", tenant_id=t["id"]))
        return redirect(url_for("defender_app.client", tenant_id=t["id"]))
    return render_template(
        "consent_returned.html",
        approved=approved,
        problem=explain(request.args.get("error_description", "")) if error else None,
        app=defender_app.NAME,
        cloud=clouds.of(t),
        reads="what Microsoft Defender for Endpoint knows about the software on your devices",
        then=approvals.after(t, PURPOSE) if approved else [],
    )


# -- Settings ----------------------------------------------------------------------------------------------


@bp.get("/admin/defender")
@needs("settings.manage", kind="staff")
def settings():
    sign_in = app_setup.current(g.db, g.user["id"], PURPOSE)
    if sign_in and sign_in["status"] == "done":
        app_setup.cancel(g.db, g.user["id"], PURPOSE)  # created: say so once
        flash("Set up. Next: send the link to the clients that have Defender for Endpoint.", "success")
        return redirect(url_for("extra_data.settings"))
    connections = defender_app.connections(g.db)
    clients = []
    for t in visible_tenants(g.db, g.user):
        row = defender_app.row_for(g.db, t["id"])
        if clouds.of(t).defender or row is not None:
            clients.append((t, defender_app.state(row), defender_app.has_licence(g.db, t["id"])))
    # Those with something to do first, then the ones whose licence includes it.
    clients.sort(key=lambda c: (defender_app.STATES.index(c[1].key), c[2] is not True, c[0]["name"].lower()))
    return render_template(
        "defender_app.html",
        connections=connections,
        ready_clouds={clouds.of(c).key for c in connections if c["client_id"]},
        offered=[(c.key, c.label) for c in clouds.CLOUDS.values() if c.defender],
        sign_in=sign_in,
        seconds_left=app_setup.seconds_left(sign_in) if sign_in else 0,
        clients=clients,
        permissions=entra.DEFENDER_PERMISSIONS,
        default_name=defender_app.NAME,
        redirect_uri=_redirect_uri(),
        words=defender_app.CLIENT_WORDS,
        never=defender_app.NEVER_READS,
    )


def _to_settings(anchor: str = ""):
    return redirect(url_for("defender_app.settings") + anchor)


def _cloud() -> str:
    cloud = request.form.get("cloud", clouds.DEFAULT)
    if not clouds.valid(cloud) or not clouds.get(cloud).defender:
        abort(400)
    return cloud


@bp.post("/admin/defender/setup")
@needs("settings.manage", kind="staff")
@confirm_first("create the Defender app in your Entra")
def start_setup():
    cloud = _cloud()
    tenant = app_setup.tenant_ref(request.form.get("tenant", ""))
    if tenant is None:
        flash("Enter your tenant's domain or Directory (tenant) ID, or leave it blank.", "error")
    elif defender_app.ready_connection(g.db, cloud):
        flash(f"There's already a Defender app for {clouds.get(cloud).label}.", "error")
    else:
        try:
            app_setup.start(
                g.db,
                current_app.extensions["officesentry.vault"],
                g.user["id"],
                g.user["username"],
                tenant,
                cloud,
                defender_app.NAME,
                purpose=PURPOSE,
            )
        except entra.SignInError as exc:
            flash(str(exc), "error")
    return _to_settings("#setup")


@bp.post("/admin/defender/setup/check")
@needs("settings.manage", kind="staff")
def check_setup():
    """One step of the wizard: JSON for the page's script, a redirect without JavaScript."""
    row = app_setup.check(
        g.db,
        current_app.extensions["officesentry.vault"],
        g.user["id"],
        g.user["username"],
        _redirect_uri(),
        purpose=PURPOSE,
    )
    if request.accept_mimetypes.best == "application/json":
        if row is None:
            return jsonify(status="none")
        return jsonify(
            status=row["status"],
            note=row["error"] if row["status"] == "waiting" else None,
            wait=row["poll_seconds"],
            seconds_left=app_setup.seconds_left(row),
        )
    if row is not None and row["status"] == "waiting" and not row["error"]:
        flash(
            "Microsoft says sign-in hasn't finished yet. Enter the code on Microsoft's page, then check again.",
            "warning",
        )
    return _to_settings("#setup")


@bp.post("/admin/defender/setup/cancel")
@needs("settings.manage", kind="staff")
def cancel_setup():
    app_setup.cancel(g.db, g.user["id"], PURPOSE)
    return _to_settings()


@bp.post("/admin/defender/certificate")
@needs("settings.manage", kind="staff")
@confirm_first("make the Defender app's certificate")
def create_by_hand():
    """A certificate for a Defender app created by hand in the Entra admin centre. Its client ID is saved on the App
    connection page."""
    cloud = _cloud()
    found = defender_app.connection_for(g.db, cloud)
    if found is not None:
        return redirect(url_for("admin.connections") + f"#conn-{found['id']}")
    cert = generate_certificate(f"Office Sentry - {defender_app.NAME}"[:64])
    vault = current_app.extensions["officesentry.vault"]
    conn_id = store.create_connection(g.db, vault, defender_app.NAME, cert, cloud=cloud, kind=store.DEFENDER)
    audit(g.db, g.user["username"], "connection_created", detail=f"{defender_app.NAME} {cert.thumbprint} {cloud}")
    flash("Certificate generated. Upload the .cer to the app registration, then save its client ID.", "success")
    return redirect(url_for("admin.connections") + f"#conn-{conn_id}")


# -- One client ---------------------------------------------------------------------------------------------


def _client(tenant_id: int):
    """The tenant, once there's a Defender app (its pages aren't there otherwise)."""
    t = tenant_or_404(tenant_id)
    if not defender_app.enabled(g.db):
        abort(404)
    return t


@bp.get("/tenants/<int:tenant_id>/defender")
@needs("clients.manage", kind="staff")
def client(tenant_id: int):
    t = _client(tenant_id)
    row = defender_app.row_for(g.db, t["id"])
    contact = g.db.execute("SELECT contact_name, contact_email FROM onboarding WHERE tenant_id = ?", (t["id"],))
    context = {
        "tenant": t,
        "row": row,
        "state": defender_app.state(row),
        "problem": defender_app.problem(g.db, t),
        "licensed": defender_app.has_licence(g.db, t["id"]),
        "link": client_link(t, defender_app.ready_connection(g.db, clouds.of(t).key)),
        "app": defender_app.NAME,
        "contact": contact.fetchone(),
        "permissions": entra.DEFENDER_PERMISSIONS,
        "granted": [defender_app.PERMISSIONS[p] for p in defender_app.granted(row)],
        "words": defender_app.CLIENT_WORDS,
        "never": defender_app.NEVER_READS,
        "last_run": store.latest_run(g.db, t["id"], defender_app.COLLECTOR, successful=False),
    }
    email = render_template("emails/defender_request.txt", brand=current_brand(), **context)
    subject, _, body = email.partition("\n")
    return render_template(
        "defender_app_client.html",
        subject=subject.removeprefix("Subject: ").strip(),
        body=body.strip(),
        **context,
    )


def _back(t):
    return redirect(url_for("defender_app.client", tenant_id=t["id"]))


@bp.post("/tenants/<int:tenant_id>/defender/sent")
@needs("clients.manage", kind="staff")
def mark_sent(tenant_id: int):
    t = _client(tenant_id)
    sent = request.form.get("sent", "1") == "1"
    if sent and (why := defender_app.problem(g.db, t)):
        flash(why, "error")
        return _back(t)
    defender_app.mark_sent(g.db, t, g.user["username"], sent=sent)
    flash(
        "Marked as sent. Office Sentry checks every hour whether the client has approved."
        if sent
        else "Marked as not sent.",
        "success",
    )
    return _back(t)


@bp.post("/tenants/<int:tenant_id>/defender/check")
@needs("clients.manage", kind="staff")
def check(tenant_id: int):
    t = _client(tenant_id)
    if defender_app.row_for(g.db, t["id"]) is None:
        flash("Send the client the link first.", "error")
    elif not t["enabled"] or t["archived_at"]:
        flash("This client is paused or archived, so Office Sentry doesn't sign in to it.", "error")
    else:
        defender_app.queue_check(g.db, t["id"], priority=tasks.PRIORITY_WAITING, user=g.user["username"])
        audit(g.db, g.user["username"], "defender_check_requested", t["id"])
        flash("Checking: Office Sentry is signing in. Reload in a minute to see the result.", "success")
    return _back(t)
