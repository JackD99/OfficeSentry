"""Onboarding many clients: import tenants from a CSV, send each client their consent pack and follow where
each one has got (``onboarding.py`` does the work). Admin only, like adding a tenant and consent links.

A link sent to a client (``client_link``) differs from the one an admin opens themselves
(``tenants._consent_link``): it never expires, is the same every time it's shown (so a printed pack and
a copied link match), and coming back through it records nothing on its own. Microsoft returns the
client's admin to ``/consent/callback``, which hands the visit to ``client_returned``: a public thank-you
page that queues a sign-in check (``onboarding.confirm``). Only that check sets ``consented_at``, so a
forged return can at most make the tracker say "Approved, confirming" until the check says otherwise.

The page a client reads before approving (``approval``, no sign-in) is the consent pack as a web page: one plain page
for whoever decides, with the steps and the permissions folded away behind it. It opens on a signed address
(``page_link``) that names one client, and shows only the client's name, its app and consent link, how long sign-ins
and changes are kept, and who to contact: nothing collected from the client.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from itsdangerous import BadSignature, Signer, URLSafeSerializer

from .. import (
    app_setup,
    clouds,
    entra,
    extra_data,
    onboarding,
    partner,
    permission_batch,
    retention,
    store,
    tenant_health,
)
from ..auditlog import addon
from ..db import audit, audit_counted
from ..entra import GRAPH_APP_ID, PERMISSIONS, admin_consent_url
from ..reports import branding, tables
from . import bearer, public_demo
from .access import can, current, manages_groups, needs, tenant_or_404, visible_tenants
from .branding import current_brand
from .current import app_config
from .printing import pdf_response
from .tenants import _consent_link, cloud_mismatch

bp = Blueprint("onboarding", __name__, url_prefix="/admin/onboarding")
approval_bp = Blueprint("approval", __name__)  # what the client opens, without signing in

PAGE_DAYS = 90  # how long the address of the page a client reads works, from the day it was shown
MAX_UPLOAD = 2 * onboarding.MAX_BYTES  # a UTF-16 file takes two bytes a character; parse() checks the text's size
FILTERS = {"waiting": "Still to do", "all": "All clients"}
ON_CLIENT = {"sent", "approved"}  # the tracker's "Waiting on client" tile, as the filter ?state=client
GROUPED = {"client": ON_CLIENT, "new": onboarding.NEW_STATES}  # ?state= values that stand for several states


def _client_serializer() -> URLSafeSerializer:
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt="client-consent")


def client_link(t, connection) -> str | None:
    """The admin-consent link to send to this tenant's Global Administrator, or None while no app connection
    in its cloud can be consented to. The state names the tenant and when it was added, so a link for a
    deleted tenant never points at a later one that reuses its number."""
    if not connection or not connection["client_id"] or cloud_mismatch(clouds.of(t).key, connection):
        return None
    state = _client_serializer().dumps({"t": t["id"], "c": t["created_at"]})
    return admin_consent_url(
        connection["client_id"],
        t["tenant_ref"],
        app_config().base_url + url_for("tenants.consent_callback"),
        state,
        clouds.of(t).key,
    )


def client_link_tenant(state: str):
    """The tenant a client link's state belongs to, or None when it isn't one (an admin's own link, say)."""
    try:
        data = _client_serializer().loads(state or "")
    except BadSignature:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("t"), int) or not isinstance(data.get("c"), str):
        return None
    tenant = store.get_tenant(g.db, data["t"])
    return tenant if tenant is not None and tenant["created_at"] == data["c"] else None


def _page_signer(created_at: str) -> Signer:
    """Signs a client's number for its page. A salt of its own, so a page's address is never a consent link's state
    (``client_link``), and when the client was added, so it never opens a later client that reuses the number."""
    return Signer(current_app.config["SECRET_KEY"], salt=f"client-page:{created_at}")


def page_link(t) -> str:
    """The address of the page to read before approving, with the last day it works in it (``PAGE_DAYS``)."""
    last = datetime.now(UTC) + timedelta(days=PAGE_DAYS)
    signed = _page_signer(t["created_at"]).sign(f"{t['id']}-{last:%Y%m%d}").decode()
    return app_config().base_url.rstrip("/") + url_for("approval.page", signed=signed)


def page_tenant(signed: str):
    """The client whose page this address opens, or None: not one of ours, past its last day, or the client is
    deleted or archived."""
    named = re.match(r"([0-9]{1,12})-([0-9]{8})\.", signed)
    if named is None or named[2] < f"{datetime.now(UTC):%Y%m%d}":
        return None
    tenant = store.get_tenant(g.db, int(named[1]))
    if tenant is None or tenant["archived_at"] or not _page_signer(tenant["created_at"]).validate(signed):
        return None
    return tenant


@approval_bp.get(f"{bearer.APPROVAL_PATH}<signed>")
def page(signed: str):
    """The consent pack as a page, for the client. Public: see the module docstring for what it may show."""
    t = None if g.public_demo else page_tenant(signed)
    if t is None:
        abort(404)  # the page every link that doesn't open gets (share.closed)
    return render_template(
        "reports/consent_pack.html",
        public=True,
        pdf=False,
        print_view=False,
        css_href=url_for("static", filename="report.css"),
        look=None,
        **_pack_context(t),
    )


def client_returned(t):
    """A client's administrator back from Microsoft's consent page (no Office Sentry sign-in). Never records
    consent itself and never shows Microsoft's text back: only a known explanation, or a generic one."""
    from ..connection_check import explain
    from . import approvals

    error = request.args.get("error")
    approved = not error and request.args.get("admin_consent", "").lower() == "true"
    audit_counted(
        g.db, "client_consent_returned" if approved else "client_consent_not_granted", (request.remote_addr or "")[:64]
    )
    if approved and not t["archived_at"] and not public_demo.active(g.db):
        onboarding.client_approved(g.db, t)
    if g.get("user") is not None and can("clients.manage"):
        # An admin opened the client's link themselves: back to the tenant, as their own link would.
        flash(
            "Approved. Office Sentry is signing in to confirm; this page updates once it has."
            if approved
            else "Consent was not granted.",
            "success" if approved else "error",
        )
        return redirect(url_for("onboarding.send", tenant_id=t["id"]))
    connection = store.get_connection(g.db, t["connection_id"]) if t["connection_id"] else None
    problem = explain(request.args.get("error_description", "")) if error else None
    return render_template(
        "consent_returned.html",
        approved=approved,
        problem=problem,
        app=onboarding.app_name(connection, tenant_health.connection_result(g.db, t["id"])),
        cloud=clouds.of(t),
        then=approvals.after(t, approvals.MAIN) if approved else [],
    )


# -- The tracker -------------------------------------------------------------------------------


@bp.get("")
@needs("clients.manage")
def index():
    everything = onboarding.tracker(g.db, visible_tenants(g.db, g.user))
    counts = {key: sum(1 for e in everything if e.state.key == key) for key in onboarding.STATES}
    show = request.args.get("show", "waiting" if any(e.state.key != "connected" for e in everything) else "all")
    show = show if show in FILTERS else "all"
    state = request.args.get("state", "")
    state = state if state in onboarding.STATES or state in GROUPED else ""
    wanted = GROUPED.get(state, {state})
    entries = [
        e for e in everything if (show == "all" or e.state.key != "connected") and (not state or e.state.key in wanted)
    ]
    links = {e.tenant["id"]: client_link(e.tenant, e.connection) for e in entries if e.needs_link}
    counts["new"] = sum(counts[k] for k in onboarding.NEW_STATES)
    # App registrations that don't ask for the new permissions yet: approving now would grant only the old ones.
    asking = {
        e.connection["id"]: e.connection for e in everything if e.state.key in onboarding.NEW_STATES and e.connection
    }
    behind = [c for c in asking.values() if not permission_batch.app_ready(g.db, c)]
    # The audit log's column, while the add-on is switched on: where each client has got with it.
    addon_rows = addon.rows_for(g.db, [e.tenant["id"] for e in entries]) if addon.enabled(g.db) else None
    return render_template(
        "onboarding.html",
        addon=None
        if addon_rows is None
        else {e.tenant["id"]: addon.state(addon_rows.get(e.tenant["id"])) for e in entries},
        entries=entries,
        counts=counts,
        total=len(everything),
        show=show,
        state=state,
        filters=FILTERS,
        states=onboarding.STATES,
        links=links,
        behind=behind,
        batch=permission_batch.CURRENT,
    )


@bp.post("/bulk")
@needs("clients.manage")
def bulk():
    action = request.form.get("action", "")
    picked = {int(x) for x in request.form.getlist("tenant") if x.isdigit()}
    tenants = [t for t in visible_tenants(g.db, g.user) if t["id"] in picked]
    if not tenants:
        flash("Tick at least one client first.", "error")
    elif action in ("sent", "unsent"):
        n = onboarding.mark_sent(g.db, [t["id"] for t in tenants], g.user["username"], sent=action == "sent")
        flash(
            f"Marked {n} {'client' if n == 1 else 'clients'} as {'sent' if action == 'sent' else 'not sent'}.",
            "success",
        )
    elif action == "check":
        waiting = [t for t in tenants if not t["consented_at"] and not t["archived_at"]]
        for t in waiting:
            onboarding.queue_check(g.db, t["id"], priority=store.PRIORITY_WAITING, user=g.user["username"])
        # A client asked for new permissions: re-read what it granted.
        rereading = [
            t
            for t in tenants
            if t["consented_at"]
            and t["enabled"]
            and not t["archived_at"]
            and permission_batch.waiting(tenant_health.connection_result(g.db, t["id"]))
        ]
        for t in rereading:
            store.enqueue_run(g.db, t["id"], "connection", requested_by=g.user["username"])
        if waiting or rereading:
            audit(
                g.db, g.user["username"], "consent_check_requested", detail=f"{len(waiting) + len(rereading)} tenants"
            )
        n = len(waiting) + len(rereading)
        flash(
            f"Checking {n} {'client' if n == 1 else 'clients'} by signing in to each. "
            "Reload the page in a minute to see the results."
            if n
            else "Every client you ticked has already approved everything.",
            "success",
        )
    elif action == "approve":
        if len(tenants) > APPROVE_MAX:
            flash(
                f"You ticked {len(tenants)} clients. Here are the first {APPROVE_MAX}; tick the rest after.", "warning"
            )
        return redirect(url_for("onboarding.approve", t=",".join(str(t["id"]) for t in tenants[:APPROVE_MAX])))
    else:
        abort(400)
    return redirect(url_for("onboarding.index", show=request.form.get("show") or None))


@bp.get("/export.csv")
@needs("clients.manage")
def export():
    """Every client with something to approve (the app, or new permissions), with its contact and consent link,
    for a mail merge."""
    rows = []
    for e in onboarding.tracker(g.db, visible_tenants(g.db, g.user)):
        if not e.needs_link:
            continue
        rows.append(
            [
                e.tenant["name"],
                e.tenant["tenant_ref"],
                e.row["contact_name"] if e.row else "",
                e.row["contact_email"] if e.row else "",
                e.state.label,
                client_link(e.tenant, e.connection) or "",
                e.app,
                page_link(e.tenant),
            ]
        )
    table = tables.Table(
        "Consent links",
        [
            "Client",
            "Tenant",
            "Contact name",
            "Contact email",
            "State",
            "Consent link",
            "App name",
            "Page to read first",
        ],
        rows,
    )
    audit(g.db, g.user["username"], "report_downloaded", detail="onboarding consent links (CSV)")
    return Response(
        tables.to_csv(table),
        mimetype="text/csv",
        headers={"Content-Disposition": 'attachment; filename="consent-links.csv"'},
    )


# -- Importing ---------------------------------------------------------------------------------


@bp.get("/template.csv")
@needs("clients.manage")
def template():
    return Response(
        "﻿" + onboarding.TEMPLATE,
        mimetype="text/csv",
        headers={"Content-Disposition": 'attachment; filename="tenants-to-import.csv"'},
    )


@bp.route("/import", methods=["GET", "POST"])
@needs("clients.manage")
def import_tenants():
    connections = store.list_connections(g.db)
    if request.method != "POST":
        return render_template("onboarding_import.html", parsed=None, text="", connections=connections)
    upload = request.files.get("file")
    if upload and upload.filename:
        data = upload.read(MAX_UPLOAD + 1)
        text = onboarding.decode(data) if len(data) <= MAX_UPLOAD else "x" * (MAX_UPLOAD + 1)
    else:
        text = request.form.get("text", "")
    sees = None if current().sees_all else {t["id"] for t in visible_tenants(g.db, g.user, archived=True)}
    parsed = onboarding.parse(g.db, text, sees=sees, groups_allowed=manages_groups())
    if request.form.get("confirm") == "1" and not parsed.error and parsed.new:
        ids = onboarding.create(g.db, parsed, g.user["username"])
        flash(
            f"Added {len(ids)} {'client' if len(ids) == 1 else 'clients'}. Next: send each client their consent link.",
            "success",
        )
        return redirect(url_for("onboarding.index", show="waiting"))
    clouds_used = sorted({r.cloud for r in parsed.new})
    uses = {c: onboarding.connection_for(connections, c) for c in clouds_used}
    from .. import tenant_groups

    group_ids = {gr["name"].lower(): gr["id"] for gr in tenant_groups.all_groups(g.db)}
    granted = {}  # group name -> analysts who will see its imported tenants
    for name in {grp for r in parsed.new for grp in r.groups}:
        gid = group_ids.get(name.lower())
        if gid is not None:
            granted[name] = [
                u["username"]
                for u in g.db.execute(
                    "SELECT u.username FROM users u JOIN user_tenant_groups ug ON ug.user_id = u.id"
                    " WHERE ug.group_id = ? AND u.role = 'analyst' ORDER BY u.username COLLATE NOCASE",
                    (gid,),
                )
            ]
    return render_template(
        "onboarding_import.html",
        parsed=parsed,
        text=text if not parsed.error else "",
        connections=connections,
        uses=uses,
        cloud_of=clouds.get,
        granted=granted,
    )


# -- Adding clients from Partner Center (partner.py) -------------------------------------------

PARTNER = "partner"  # the setup wizard's purpose for this sign-in (app_setup)


def _to_partner():
    return redirect(url_for("onboarding.partner_customers"))


def _partner_found(sign_in):
    """The customers the admin's sign-in found, and how each one is already in Office Sentry: tenant ID -> (client
    id, name), the name blank for a client the person doesn't see (only said to be there, never named), and
    tenant ID -> the name of a client with the same name that may be it (added by a domain Microsoft couldn't
    look up)."""
    customers, domains = partner.load_found(sign_in["found"] if sign_in and sign_in["status"] == "done" else None)
    sees = None if current().sees_all else {t["id"] for t in visible_tenants(g.db, g.user, archived=True)}
    rows = g.db.execute("SELECT id, name, tenant_ref FROM tenants").fetchall()
    by_ref = {r["tenant_ref"].lower(): r for r in rows}
    by_id = {r["id"]: r for r in rows}
    by_name = {r["name"].lower(): r for r in rows if sees is None or r["id"] in sees}
    there, similar = {}, {}
    for c in customers:
        row = by_ref.get(c.tenant_id) or by_id.get(domains.get(c.tenant_id, -1))
        if row is not None:
            there[c.tenant_id] = (row["id"], row["name"] if sees is None or row["id"] in sees else "")
        elif (same := by_name.get(c.name.lower())) is not None and "." in same["tenant_ref"]:
            similar[c.tenant_id] = same["name"]
    return customers, there, similar


@bp.get("/partner")
@needs("clients.manage", kind="staff")
def partner_customers():
    """Add clients from Partner Center: sign in once in the MSP's own tenant, then tick the GDAP customers to add."""
    from .. import tenant_groups

    sign_in = app_setup.current(g.db, g.user["id"], PARTNER)
    customers, there, similar = _partner_found(sign_in)
    cloud = sign_in["cloud"] if sign_in else clouds.DEFAULT
    connection = onboarding.connection_for(store.list_connections(g.db), cloud)
    return render_template(
        "onboarding_partner.html",
        sign_in=sign_in,
        seconds_left=app_setup.seconds_left(sign_in) if sign_in else 0,
        customers=customers,
        there=there,
        similar=similar,
        new=[c for c in customers if c.tenant_id not in there],
        cloud=clouds.get(cloud),
        connection=connection,
        groups=tenant_groups.all_groups(g.db) if manages_groups() else [],
    )


@bp.post("/partner/start")
@needs("clients.manage", kind="staff")
def partner_start():
    cloud = request.form.get("cloud", clouds.DEFAULT)
    if not clouds.valid(cloud):
        abort(400)
    tenant = app_setup.tenant_ref(request.form.get("tenant", ""))
    if tenant is None:
        flash("Enter your tenant's domain or Directory (tenant) ID, or leave it blank.", "error")
        return _to_partner()
    try:
        app_setup.start(
            g.db,
            current_app.extensions["officesentry.vault"],
            g.user["id"],
            g.user["username"],
            tenant,
            cloud,
            "Partner Center",
            purpose=PARTNER,
        )
    except entra.SignInError as exc:
        flash(str(exc), "error")
    return _to_partner()


@bp.post("/partner/check")
@needs("clients.manage", kind="staff")
def partner_check():
    """One step of the sign-in: JSON for the page's script, a redirect without JavaScript."""
    row = app_setup.check(
        g.db, current_app.extensions["officesentry.vault"], g.user["id"], g.user["username"], "", purpose=PARTNER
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
    return _to_partner()


@bp.post("/partner/cancel")
@needs("clients.manage", kind="staff")
def partner_cancel():
    """Forget the sign-in, and with it the customers it found."""
    app_setup.cancel(g.db, g.user["id"], PARTNER)
    return _to_partner()


@bp.post("/partner/add")
@needs("clients.manage", kind="staff")
def partner_add():
    """Add the GDAP customers the admin ticked as clients, as the CSV import adds its rows."""
    from .. import tenant_groups

    sign_in = app_setup.current(g.db, g.user["id"], PARTNER)
    customers, there, _ = _partner_found(sign_in)
    found = {c.tenant_id: c for c in customers}
    picked = [found[t] for t in dict.fromkeys(request.form.getlist("customer")) if t in found]
    if not customers:
        flash("Sign in to Microsoft again to read your Partner Center customers.", "error")
        return _to_partner()
    if not picked:
        flash("Tick at least one customer first.", "error")
        return _to_partner()
    names = []
    if manages_groups():
        wanted = {int(x) for x in request.form.getlist("groups") if x.isdigit()}
        names = [gr["name"] for gr in tenant_groups.all_groups(g.db) if gr["id"] in wanted]
    rows = [
        onboarding.Row(
            line=i,
            name=c.name,
            tenant_ref=c.tenant_id,
            cloud=clouds.get(sign_in["cloud"]).key,
            groups=list(names),
            skip="Already in Office Sentry." if c.tenant_id in there else "",
        )
        for i, c in enumerate(picked, 1)
    ]
    ids = onboarding.create(g.db, onboarding.Parsed(rows=rows), g.user["username"], how="Partner Center")
    if not ids:
        flash("Every customer you ticked is already in Office Sentry.", "success")
        return redirect(url_for("onboarding.index", show="waiting"))
    flash(
        f"Added {len(ids)} {'client' if len(ids) == 1 else 'clients'} from Partner Center. Next: approve Office "
        "Sentry for each one.",
        "success",
    )
    return redirect(url_for("onboarding.approve", t=",".join(map(str, ids[:APPROVE_MAX]))))


# -- Approving one client after another --------------------------------------------------------

APPROVE_MAX = 50  # clients on one Approve page: their ids ride in each consent link's signed state


def _approve_ids(text: str) -> list[int]:
    return list(dict.fromkeys(int(x) for x in (text or "").split(",") if x.strip().isdigit()))[:APPROVE_MAX]


def _approving(ids: list[int]):
    """The clients in ``ids`` the person sees, in that order, as tracker entries."""
    seen = {t["id"]: t for t in visible_tenants(g.db, g.user)}
    return onboarding.tracker(g.db, [seen[i] for i in ids if i in seen])


@bp.get("/approve")
@needs("clients.manage")
def approve():
    """Approve Office Sentry for several clients yourself, one after another: as each one's Global Administrator,
    or with a partner account whose GDAP roles there include Privileged Role Administrator. Each consent link
    names the clients on this page, so Microsoft's answer comes back here (``tenants._consent_return``) rather
    than to the client's page, and after one that worked the page opens the next after a pause. Without ``t``,
    it lists every client with something to approve."""
    ids = _approve_ids(request.args.get("t", ""))
    if ids:
        entries = _approving(ids)
        if not entries:
            flash("Tick the clients to approve first.", "error")
            return redirect(url_for("onboarding.index"))
    else:
        entries = [e for e in onboarding.tracker(g.db, visible_tenants(g.db, g.user)) if e.needs_link][:APPROVE_MAX]
    run = [e.tenant["id"] for e in entries]
    # Who can approve each one, where the person's Partner Center list (if they read it today) says.
    sign_in = app_setup.current(g.db, g.user["id"], PARTNER)
    gdap = {
        c.tenant_id: c
        for c in partner.load_found(sign_in["found"] if sign_in and sign_in["status"] == "done" else None)[0]
    }
    who = {e.tenant["id"]: gdap.get(e.tenant["tenant_ref"].lower()) for e in entries}
    links = {
        e.tenant["id"]: link
        for e in entries
        if e.needs_link
        and not e.problem
        and (who[e.tenant["id"]] is None or who[e.tenant["id"]].can_approve)
        and (link := _consent_link(e.tenant, e.connection, run=run))
    }
    after = request.args.get("after", type=int)
    start = run.index(after) + 1 if after in run else 0
    later = [e for e in entries[start:] if e.tenant["id"] in links]
    ready = later or [e for e in entries if e.tenant["id"] in links]
    done = next((e for e in entries if e.tenant["id"] == after and e.tenant["consented_at"]), None)
    return render_template(
        "onboarding_approve.html",
        entries=entries,
        run=",".join(map(str, run)),
        who=who,
        links=links,
        next=ready[0] if ready else None,
        done=done if request.args.get("done") else None,
        go_on=bool(request.args.get("done") and done and later),  # open the next one after a pause
        cloud_of=clouds.of,
    )


@bp.post("/approve/check")
@needs("clients.manage")
def approve_check():
    """Sign in to each client on the Approve page again: consent for the ones not approved yet, the app's
    permissions and Global Reader role for the others."""
    entries = _approving(_approve_ids(request.form.get("t", "")))
    if not entries:
        return redirect(url_for("onboarding.index"))
    n = 0
    for e in entries:
        t = e.tenant
        if not t["consented_at"]:
            onboarding.queue_check(g.db, t["id"], priority=store.PRIORITY_WAITING, user=g.user["username"])
        elif t["enabled"]:
            store.enqueue_run(g.db, t["id"], "connection", requested_by=g.user["username"])
        else:
            continue
        n += 1
    if n:
        audit(g.db, g.user["username"], "consent_check_requested", detail=f"{n} tenants")
    flash(
        f"Checking {n} {'client' if n == 1 else 'clients'} by signing in to each. Reload the page in a minute."
        if n
        else "Office Sentry doesn't sign in to paused clients. Resume them under Manage first.",
        "success" if n else "error",
    )
    return redirect(url_for("onboarding.approve", t=",".join(str(e.tenant["id"]) for e in entries)))


# -- One client: the link, the email and the pack ----------------------------------------------


def _send_context(t):
    from . import approvals

    connection = store.get_connection(g.db, t["connection_id"]) if t["connection_id"] else None
    result = tenant_health.connection_result(g.db, t["id"])
    row = onboarding.row_for(g.db, t["id"])
    request_row = permission_batch.request_for(g.db, t["id"])
    waiting = permission_batch.waiting(result) if t["consented_at"] else []
    return {
        "tenant": t,
        "connection": connection,
        "row": row,
        "ask": request_row,
        "state": onboarding.state(t, row, result, request_row),
        "link": client_link(t, connection),
        "page_link": page_link(t),
        "page_days": PAGE_DAYS,
        "contact": branding.load(g.db, t["id"]),  # who the client rings: its own support contact, if it has one
        "app": onboarding.app_name(connection, result),
        "cloud": clouds.of(t),
        "rest": approvals.left(t),  # the apps it's asked to approve after this one
        "today": datetime.now(UTC),
        "batch": permission_batch.CURRENT,
        # Every new permission it hasn't approved, from earlier batches too, not only this release's.
        "new": permission_batch.items(onboarding.CLIENT_WORDS, only=waiting),
    }


@bp.get("/<int:tenant_id>")
@needs("clients.manage")
def send(tenant_id: int):
    """One client's page: sending the consent link and pack, or, for a client that already consented and has new
    permissions to approve, What's new and why."""
    t = tenant_or_404(tenant_id)
    ctx = _send_context(t)
    whats_new = ctx["state"].key in onboarding.NEW_STATES
    email = render_template(
        "emails/permissions_update.txt" if whats_new else "emails/consent_request.txt", brand=current_brand(), **ctx
    )
    subject, _, body = email.partition("\n")
    extra = {}
    if whats_new:
        extra["app_ready"] = permission_batch.app_ready(g.db, ctx["connection"])
    return render_template(
        "onboarding_whats_new.html" if whats_new else "onboarding_send.html",
        subject=subject.removeprefix("Subject: ").strip(),
        body=body.strip(),
        **ctx,
        **extra,
    )


@bp.post("/<int:tenant_id>/contact")
@needs("clients.manage")
def contact(tenant_id: int):
    from ..mailer import valid_email

    t = tenant_or_404(tenant_id)
    name = " ".join(request.form.get("contact_name", "").split())
    email = request.form.get("contact_email", "").strip()
    if email and not valid_email(email):
        flash("That isn't an email address.", "error")
    else:
        onboarding.save_contact(g.db, t["id"], name, email)
        audit(g.db, g.user["username"], "onboarding_contact_saved", t["id"])
        flash("Contact saved.", "success")
    return redirect(url_for("onboarding.send", tenant_id=t["id"]))


@bp.post("/<int:tenant_id>/sent")
@needs("clients.manage")
def mark_sent(tenant_id: int):
    t = tenant_or_404(tenant_id)
    sent = request.form.get("sent", "1") == "1"
    onboarding.mark_sent(g.db, [t["id"]], g.user["username"], sent=sent)
    if not sent:
        flash("Marked as not sent.", "success")
    elif t["consented_at"]:
        flash("Marked as sent. Office Sentry re-reads the client's permissions as soon as they come back.", "success")
    else:
        flash("Marked as sent. The tracker checks for consent every hour from now on.", "success")
    return redirect(url_for("onboarding.send", tenant_id=t["id"]))


@bp.post("/<int:tenant_id>/check")
@needs("clients.manage")
def check(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if t["consented_at"] and permission_batch.waiting(tenant_health.connection_result(g.db, t["id"])):
        if t["enabled"] and not t["archived_at"]:
            store.enqueue_run(g.db, t["id"], "connection", requested_by=g.user["username"])
            audit(g.db, g.user["username"], "connection_check_requested", t["id"])
            flash(
                "Checking which permissions the client has approved. Reload in a minute to see the result.", "success"
            )
        else:
            flash("This client is paused or archived, so Office Sentry doesn't sign in to it.", "error")
    elif t["consented_at"]:
        flash("Consent is already confirmed for this client.", "success")
    else:
        onboarding.queue_check(g.db, t["id"], priority=store.PRIORITY_WAITING, user=g.user["username"])
        audit(g.db, g.user["username"], "consent_check_requested", t["id"])
        flash("Checking: Office Sentry is signing in to the tenant. Reload in a minute to see the result.", "success")
    return redirect(url_for("onboarding.send", tenant_id=t["id"]))


@bp.get("/<int:tenant_id>/pack.pdf")
@needs("clients.manage")
def pack(tenant_id: int):
    """The "send this to your client" pack: one page for whoever decides, then how to approve, what Office Sentry
    reads, and what it never opens."""
    t = tenant_or_404(tenant_id)
    resp = pdf_response(
        "reports/consent_pack.html", f"approve-office-sentry-{tables.slug(t['name'])}", public=False, **_pack_context(t)
    )
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "consent pack.pdf")
    return resp


def _pack_context(t) -> dict:
    """What ``reports/consent_pack.html`` needs, for the PDF and for the page the client opens."""
    policy = retention.load(g.db, app_config(), t["id"])
    return {
        **_send_context(t),
        "permissions": _permission_rows(),
        "no_permission": onboarding.NO_PERMISSION,
        "never_opened": onboarding.NEVER_OPENED,
        "extra": [] if extra_data.is_off(g.db, t["id"]) else [i for i in extra_data.ITEMS if i.built],
        "kept": {
            key: retention.describe(key, getattr(policy, key))
            for key in ("history_signin_days", "keep_monthly", "history_daily_months", "history_audit_years")
        },
    }


def _permission_rows() -> list[tuple[str, str, str]]:
    """(Microsoft's name, the API when it isn't Microsoft Graph, what it reads) for every permission."""
    words = onboarding.CLIENT_WORDS
    return [
        (name, "" if resource.app_id == GRAPH_APP_ID else resource.name, words[p])
        for p, (resource, name, _) in PERMISSIONS.items()
    ]


@bp.get("/<int:tenant_id>/whats-new.pdf")
@needs("clients.manage")
def whats_new_pack(tenant_id: int):
    """What's new and why, for a client asked to approve a new batch of permissions: what each one reads and
    what it adds, and how to approve. Lists the ones the client hasn't approved, or the whole batch."""
    t = tenant_or_404(tenant_id)
    ctx = _send_context(t)
    if not ctx["new"]:
        ctx["new"] = permission_batch.items(onboarding.CLIENT_WORDS)
    resp = pdf_response(
        "reports/whats_new_pack.html",
        f"office-sentry-new-permissions-{tables.slug(t['name'])}",
        no_permission=onboarding.NO_PERMISSION,
        never_opened=onboarding.NEVER_OPENED,
        **ctx,
    )
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "whats new pack.pdf")
    return resp
