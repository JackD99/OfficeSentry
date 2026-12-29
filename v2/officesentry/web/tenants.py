"""Tenant list, tenant detail, onboarding consent, and run views."""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer

from .. import (
    clouds,
    daytime,
    endpoints,
    faults,
    grades,
    home,
    issued,
    month_end,
    phone_calls,
    phone_numbers,
    report_access,
    signin_checks,
    store,
    tenant_groups,
    tenant_health,
)
from ..collectors import REGISTRY, core, for_tenant
from ..db import audit, transaction, try_write, utcnow
from ..discovery import tenant_id_for_domain
from ..entra import admin_consent_url
from ..reports import benchmark, said_once
from ..reports.month_changes import CHANGE_REPORTS
from ..snapshot import TenantSnapshot
from ..text import listed, one_line, plural
from . import client_list, outages, shared_faults
from .access import (
    can,
    is_staff,
    login_required,
    manages_groups,
    needs,
    opens_on,
    sees_behind,
    tenant_or_404,
    visible_tenants,
)
from .grade import story
from .groups import group_aware, scoped_tenants
from .one_company import one_company

bp = Blueprint("tenants", __name__)

GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-zA-Z0-9-]{1,63}\.)+[a-zA-Z]{2,63}$")


def _cfg():
    return current_app.extensions["officesentry.config"]


def _consent_serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="admin-consent")


def _latest_runs(tenant_id: int) -> dict:
    return tenant_health.latest_runs(g.db, tenant_id)


def _good_reads(tenant_id: int) -> dict[str, str]:
    """When each source was last read with success, whatever has happened to it since."""
    rows = g.db.execute(
        "SELECT collector, MAX(finished_at) FROM runs WHERE tenant_id = ? AND status = 'succeeded' GROUP BY collector",
        (tenant_id,),
    )
    return {collector: finished for collector, finished in rows}


def not_connected(tenant) -> str | None:
    """Why collection can't run for this tenant yet, in plain words, or None when it can."""
    if tenant["archived_at"]:
        return "This client is archived. Restore it under Manage to collect again."
    if not tenant["enabled"]:
        return "Collection is paused for this client. Resume it under Manage."
    connection = store.get_connection(g.db, tenant["connection_id"]) if tenant["connection_id"] else None
    cloud = clouds.of(tenant)
    if not connection:
        if not cloud.is_default and not any(clouds.of(c).key == cloud.key for c in store.list_connections(g.db)):
            return clouds.app_needed(cloud)
        return "This client isn't connected yet: choose its app connection under Manage."
    if clouds.of(connection).key != cloud.key:
        return clouds.app_needed(cloud)
    if not connection["client_id"]:
        return (
            "This client isn't connected yet: its app connection has no application (client) ID. "
            "Add it under App connection first."
        )
    if not tenant["consented_at"]:
        return "This client isn't connected yet: a tenant admin needs to grant consent first."
    return None


def cloud_mismatch(cloud_key: str, connection) -> str | None:
    """Why ``connection`` can't serve a tenant in ``cloud_key``, or None when it can (or there's none)."""
    if connection is None or clouds.of(connection).key == cloud_key:
        return None
    tenant_cloud, app_cloud = clouds.get(cloud_key), clouds.of(connection)
    return (
        f"The app connection {connection['name']} is registered in {app_cloud.label}, so it can't sign in to a "
        f"{tenant_cloud.label} tenant. Choose an app connection set up for {tenant_cloud.label}, or add one "
        "under App connection."
    )


def data_health(tenant, latest: dict, shared=tenant_health.NOTHING_SHARED) -> tuple[str, str, str]:
    """(tone, label, detail) summarising a tenant's collection state for people. A source that's stopped at most
    clients (``shared_faults.py``) isn't this one's to put right, so the others decide, and the detail names it."""
    from ..reports.monthly_review import STALE_AFTER

    if tenant["archived_at"]:
        return "info", "Archived", "Hidden from lists and reports until restored."
    if not tenant["enabled"]:
        return "info", "Paused", "Collection and emailed reports are paused."
    if not tenant["consented_at"]:
        return "info", "Awaiting consent", "A tenant admin needs to grant access."
    sources = core()  # an add-on's runs show on its own page, not here
    latest = {k: r for k, r in latest.items() if k in sources}
    if not latest:
        return "info", "Not collected", "No data collected yet."
    failed = [k for k, r in latest.items() if r["status"] == "failed"]
    theirs = [k for k in failed if shared.covers(tenant["id"], k)]
    latest = {k: r for k, r in latest.items() if k not in theirs}
    failed = [k for k in failed if k not in theirs]
    sign_in = [latest[k]["error"] for k in failed if (latest[k]["error"] or "").startswith("Sign-in failed: ")]
    if sign_in and len(sign_in) == len(failed):
        return "bad", "Can't sign in", sign_in[0].removeprefix("Sign-in failed: ")
    if failed:
        names = ", ".join(REGISTRY[k].title for k in failed if k in REGISTRY)
        if all(store.retry_pending(latest[k]) for k in failed):  # Microsoft was busy: tried again by itself
            return "warn", f"{len(failed)} failed, trying again", names
        return "bad", f"{len(failed)} failed", names
    if any(r["status"] in ("queued", "running") for r in latest.values()):
        return "accent", "Collecting", "A collection is in progress."
    finished = [r["finished_at"] for r in latest.values() if r["finished_at"]]
    oldest = min(finished) if finished else None
    cutoff = (datetime.now(UTC) - STALE_AFTER).strftime("%Y-%m-%dT%H:%M:%SZ")
    if any(k not in latest and k not in theirs for k in sources) or (oldest and oldest < cutoff):
        return "warn", "Out of date", "Some data is more than 36 hours old or missing."
    apart = listed([REGISTRY[k].title for k in theirs])
    return "ok", "Up to date", f"Apart from {apart}, stopped at most clients" if apart else ""


def data_state(tenant) -> dict:
    """A client's data for the header of its pages: ``data_health``, and when something was last read. A collection
    that failed read nothing, so it doesn't make the data any newer. Worked out once a request."""
    known = g.setdefault("data_states", {})
    if tenant["id"] not in known:
        latest = _latest_runs(tenant["id"])
        tone, label, detail = data_health(tenant, latest, shared_faults.everywhere())
        held = TenantSnapshot(g.db, tenant).runs  # each source's latest run that read something
        last = max((r["finished_at"] for k, r in held.items() if r["finished_at"] and k in core()), default=None)
        known[tenant["id"]] = {"tone": tone, "label": label, "detail": detail, "last": last}
    return known[tenant["id"]]


def _review_card(tenant) -> dict | None:
    """The client's review this month, for its overview: how far it has got, who it goes to and what went before.
    Only for staff who review."""
    if not can("month_end.review", tenant["id"]):
        return None
    tz = _cfg().timezone
    period = month_end.current_period(tz)
    earlier = [
        s for s in issued.history(g.db, tenant["id"]) if s["period"] and len(s["period"]) == 7 and s["period"] < period
    ]
    return {
        "period": period,
        "state": month_end.state_of(g.db, tenant["id"], period),
        "steps": month_end.steps(g.db, tenant, period),
        "going": month_end.going(g.db, tenant, tz),
        "earlier": earlier[:3],
    }


@bp.get("/")
@login_required
@group_aware
def dashboard():
    """The Clients page: every client the person looks after, worst first, with the monthly review's figures
    side by side (the review rollup, ``reports/rollups.py``), each client's data health and its monthly
    review. The picker above the table opens any other report the same way (``across.rollup``)."""
    from ..reports import precomputed, rollups
    from ..reports.monthly_review import dashboard_trends, rollup_row, stored_row

    if not is_staff():
        from . import client_home

        return client_home.render(visible_tenants(g.db, g.user))
    from .across import narrow, rollup_page
    from .home import get_started, open_to

    if one_company() and (own := visible_tenants(g.db, g.user)):
        return redirect(url_for("tenants.tenant", tenant_id=own[0]["id"]))  # nothing to compare it with
    tenants = scoped_tenants()
    allowance = precomputed.Allowance(precomputed.ROWS_WAIT, g.db if len(tenants) > 1 else None)
    built = {
        t["id"]: stored_row(g.db, t) or allowance.build(t, lambda t=t: rollup_row(g.db, t, cached=True))
        for t in tenants
    }
    precomputed.queue_missing(g.db, allowance.late)
    health = {t["id"]: data_health(t, _latest_runs(t["id"]), shared_faults.everywhere()) for t in tenants}
    # The tiles add up only the clients whose rows are ready, and whose cells the person may see: findings, and Secure
    # Score (tenant).
    rows = [row for row in built.values() if row]
    secure_tenants = [t for t in tenants if can("reports.security", t["id"])]
    secure = [r for r in rows if can("reports.security", r["tenant"]["id"])]
    scored = [r for r in rows if can("reports.tenant", r["tenant"]["id"])]
    scores = [r["kpis"]["secure_score.pct"].value for r in scored if r["kpis"]["secure_score.pct"].value is not None]
    trends = {} if len(tenants) > 1 else dashboard_trends(g.db, secure)  # only a single client's page draws them
    if len(tenants) < 2 and scored != secure:
        trends.pop("score_trend", None)
        trends |= {k: v for k, v in dashboard_trends(g.db, scored).items() if k == "score_trend"}
    summary = {
        "up_to_date": sum(h[0] == "ok" for h in health.values()),
        "urgent": sum(bool(r["counts"]["critical"] or r["counts"]["high"]) for r in secure),
        "severe": sum(r["counts"]["critical"] + r["counts"]["high"] for r in secure),
        "severe_clients": len(secure),  # the clients that figure adds up, for the line under it
        "findings_closed": len(secure_tenants) < len(tenants),
        "avg_score": sum(scores) / len(scores) if scores else None,
        "scored": len(scores),
        "data_issues": sum(h[0] in ("bad", "warn") for h in health.values()),
        **trends,
    }
    review = narrow(rollups.review_rollup(g.db, tenants, datetime.now(UTC), cached=True, built=built))
    # Clients whose findings are closed to this person come last, by name: their place says nothing about them.
    sees = {t["id"] for t in secure_tenants}
    review.rows.sort(key=lambda r: (bool(r.note), r.tenant["id"] not in sees, -r.attention, r.tenant["name"].lower()))
    listed = {}
    if len(review.rows) > 1:  # one row for each client; a single one, or none, has a page of its own
        review, filters = client_list.narrowed(review, health, request.args.get("show", ""))
        listed = {"template": "clients_list.html", "filters": filters}
    return rollup_page(
        review,
        **listed,
        summary=summary,
        health=health,
        sparks={r["tenant"]["id"]: r["kpis"] for r in rows},
        get_started=get_started(),
        # Microsoft's outages are on Today; without one, this is where someone starts.
        outages=outages.across([] if home.TODAY in open_to(g.user) else tenants),
        shared=shared_faults.across([] if home.TODAY in open_to(g.user) else tenants),
        shared_links=shared_faults.links(),
        # The grade column (grades.py): only clients whose findings the person sees, as last stored.
        grade_rows=grades.stored_letters(g.db, [t["id"] for t in secure_tenants]),
    )


@bp.route("/tenants/new", methods=["GET", "POST"])
@needs("clients.manage")
def new_tenant():
    connections = store.list_connections(g.db)
    if request.method == "POST":
        name = one_line(request.form.get("name", ""))
        ref = request.form.get("tenant_ref", "").strip().lower()
        conn_id = request.form.get("connection_id", type=int)
        cloud = request.form.get("cloud", clouds.DEFAULT)
        if not clouds.valid(cloud):
            abort(400)
        connection = store.get_connection(g.db, conn_id, store.MAIN) if conn_id is not None else None
        if not name or len(name) > 200:
            flash("Enter a display name.", "error")
        elif not (GUID_RE.match(ref) or DOMAIN_RE.match(ref)):
            flash("Enter the tenant ID (GUID) or its domain, e.g. contoso.onmicrosoft.com.", "error")
        elif conn_id is not None and connection is None:
            abort(400)
        elif g.db.execute("SELECT 1 FROM tenants WHERE tenant_ref = ?", (ref,)).fetchone():
            flash("That client is already added.", "error")
        else:
            if cloud_mismatch(cloud, connection):
                # Add it anyway with this cloud's app if there's exactly one, else none: the tenant page then
                # says to set one up for its cloud.
                same = [c for c in connections if clouds.of(c).key == cloud]
                conn_id = same[0]["id"] if len(same) == 1 else None
                if conn_id is None:
                    flash(clouds.app_needed(clouds.get(cloud)), "warning")
            tenant_id = store.create_tenant(g.db, name, ref, conn_id, cloud)
            if manages_groups():
                tenant_groups.set_tenant_groups(
                    g.db, tenant_id, {int(x) for x in request.form.getlist("groups") if x.isdigit()}
                )
            audit(
                g.db,
                g.user["username"],
                "tenant_created",
                tenant_id,
                ref + ("" if cloud == clouds.DEFAULT else f" ({cloud})"),
            )
            return redirect(url_for("tenants.tenant", tenant_id=tenant_id))
    groups = tenant_groups.all_groups(g.db) if manages_groups() else []
    return render_template("tenant_new.html", connections=connections, groups=groups)


CONSENT_LINK_LIFETIME = timedelta(hours=1)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _nonce_hash(nonce: str) -> str:
    return hashlib.sha256(nonce.encode()).hexdigest()


def _consent_link(t, connection, run: list[int] | None = None):
    """A Microsoft admin-consent link for this tenant, or None if this user can't use one.

    Its signed state carries a random nonce. The callback accepts that nonce once,
    within the hour, from this admin's signed-in browser (see ``consent_requests``).
    With ``run`` (the clients on Onboarding's Approve page, ``onboarding.approve``), the
    state names them too, and the callback goes back to that page rather than the client's.
    While something else holds the database there's no link either: the page still opens without it.
    """
    if not can("clients.manage") or not connection or not connection["client_id"] or g.get("session_row") is None:
        return None
    if cloud_mismatch(clouds.of(t).key, connection):
        return None  # that app can't be consented to in this tenant's cloud
    nonce = secrets.token_urlsafe(24)
    now = datetime.now(UTC)
    try_write(g.db, "DELETE FROM consent_requests WHERE expires_at < ?", (_iso(now),))
    if not try_write(
        g.db,
        "INSERT INTO consent_requests (nonce_hash, tenant_id, user_id, session_hash, created_at, expires_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            _nonce_hash(nonce),
            t["id"],
            g.user["id"],
            g.session_row["token_hash"],
            _iso(now),
            _iso(now + CONSENT_LINK_LIFETIME),
        ),
    ):
        return None
    data = {"t": t["id"], "n": nonce}
    if run:
        data["r"] = [int(i) for i in run]
    state = _consent_serializer().dumps(data)
    return admin_consent_url(
        connection["client_id"],
        t["tenant_ref"],
        _cfg().base_url + url_for("tenants.consent_callback"),
        state,
        clouds.of(t).key,
    )


def _use_consent_nonce(tenant_id: int, nonce) -> bool:
    """Mark the link's nonce used. False if it isn't this browser's, has expired or was used before."""
    if not isinstance(nonce, str) or not nonce or g.get("session_row") is None:
        return False
    now = _iso(datetime.now(UTC))
    return (
        g.db.execute(
            "UPDATE consent_requests SET used_at = ? WHERE nonce_hash = ? AND tenant_id = ? AND user_id = ?"
            " AND session_hash = ? AND used_at IS NULL AND expires_at > ?",
            (now, _nonce_hash(nonce), tenant_id, g.user["id"], g.session_row["token_hash"], now),
        ).rowcount
        == 1
    )


@bp.get("/tenants/<int:tenant_id>")
@needs()
def tenant(tenant_id: int):
    from ..reports.monthly_review import build

    t = tenant_or_404(tenant_id)
    if not is_staff():  # a client's people get their portal's home page, not collection internals
        from . import client_home

        return client_home.render([t], single=True)
    connection = store.get_connection(g.db, t["connection_id"]) if t["connection_id"] else None
    report = build(g.db, t)
    # The grade leads the figures (grades.py), from the review's results with accepted risks already set aside;
    # storing its row keeps the badge in every client page's header current.
    grade_row = None
    if can("reports.security", t["id"]):
        grade_row = grades.rows(g.db, [t], graded={t["id"]: report.graded})[t["id"]]
    peers = benchmark.build(g.db, report, sees=sees_behind())
    if peers is not None:
        peers = peers.only(lambda m: can(m.area, t["id"]))
    sev_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    attention = sorted(report.failing, key=lambda r: (sev_rank.get(r.severity, 5), r.unconfirmed, -len(r.findings)))
    from . import client_tools
    from .tenant_admin import _check_problem

    setup = tenant_health.assess(
        g.db, t, shared=shared_faults.everywhere()
    )  # the onboarding checklist, until every step is done
    opens = opens_on(t["id"])
    key_changes = [c for c in report.changes if (key := CHANGE_REPORTS.get(c.area)) and opens(key)]
    cloud = clouds.of(t)
    cloud_problem = None
    if not cloud.is_default and (connection is None or cloud_mismatch(cloud.key, connection)):
        cloud_problem = clouds.app_needed(cloud)
    return render_template(
        "tenant.html",
        tenant=t,
        connection=connection,
        consent_link=_consent_link(t, connection),
        redirect_uri=_cfg().base_url + url_for("tenants.consent_callback"),
        report=report,
        outages=outages.at_client(t),
        shared=shared_faults.at_client(t),
        shared_links=shared_faults.links(),
        key_changes=key_changes,
        said_lines=said_once.parts(said_once.sentences(key_changes, 5)),
        attention=attention,
        grade_row=grade_row,
        story=(said := story(t, report)),
        progress=report.progress if said else None,
        review=_review_card(t),
        peers=peers if peers is not None and peers.compared else None,
        setup=None if setup.onboarded else setup,
        tools=client_tools.shown([t])[t["id"]],
        setup_can_check=_check_problem(t) is None and can("collect", t["id"]),
        cloud_problem=cloud_problem,
    )


@bp.get("/tenants/<int:tenant_id>/setup-progress")
@needs("collect")
def setup_progress(tenant_id: int):
    """How far a client's collection has got, for its setup checklist (``_progress.html``)."""
    health = tenant_health.assess(g.db, tenant_or_404(tenant_id), shared=shared_faults.everywhere())
    return {
        "total": health.sources,
        "done": health.sources_done,
        "failed": len(health.failing),
        "finished": not health.collecting,
        "text": f"{health.sources_done} of {health.sources} data sources done",
    }


@bp.get("/tenants/<int:tenant_id>/collection")
@needs("collect")
def collection(tenant_id: int):
    t = tenant_or_404(tenant_id)
    connection = store.get_connection(g.db, t["connection_id"]) if t["connection_id"] else None
    runs = g.db.execute("SELECT * FROM runs WHERE tenant_id = ? ORDER BY id DESC LIMIT 50", (t["id"],)).fetchall()
    latest = _latest_runs(t["id"])
    return render_template(
        "collection.html",
        tenant=t,
        connection=connection,
        capabilities=store.tenant_capabilities(t),
        runs=runs,
        latest=latest,
        good=_good_reads(t["id"]),
        collectors=REGISTRY,
        sources=for_tenant(g.db, t),
        health=data_health(t, latest, shared_faults.everywhere()),
        not_connected=not_connected(t),
        setup=tenant_health.assess(g.db, t, shared=shared_faults.everywhere()),
        shared=shared_faults.at_client(t),
        shared_links=shared_faults.links(),
        by_day=daytime.choice(g.db, t["id"]) == daytime.STANDARD,
    )


@bp.post("/tenants/<int:tenant_id>/collect")
@needs("collect")
def collect(tenant_id: int):
    t = tenant_or_404(tenant_id)
    sources = for_tenant(g.db, t)
    keys = request.form.getlist("collector") or sources
    for key in keys:
        if key not in sources:
            abort(400)
    if reason := not_connected(t):
        flash(reason, "error")
        return redirect(url_for("tenants.collection", tenant_id=t["id"]))
    for key in keys:
        store.enqueue_run(g.db, t["id"], key, requested_by=g.user["username"])
    audit(g.db, g.user["username"], "collect_requested", t["id"], ",".join(keys))
    flash(f"Queued {plural(len(keys), 'collection')}. The worker picks them up shortly.", "success")
    if request.form.get("back") == "overview":  # the onboarding checklist's "Collect everything now"
        return redirect(url_for("tenants.tenant", tenant_id=t["id"]))
    return redirect(url_for("tenants.collection", tenant_id=t["id"]))


@bp.post("/tenants/<int:tenant_id>/connection")
@needs("clients.manage")
def set_connection(tenant_id: int):
    t = tenant_or_404(tenant_id)
    conn_id = request.form.get("connection_id", type=int)
    if conn_id is not None and store.get_connection(g.db, conn_id, store.MAIN) is None:
        abort(400)
    if problem := cloud_mismatch(clouds.of(t).key, store.get_connection(g.db, conn_id) if conn_id else None):
        flash(problem, "error")
        return redirect(url_for("tenant_admin.manage", tenant_id=t["id"]))
    from .tenant_admin import _other_app

    reset = conn_id != t["connection_id"] and _other_app(t["connection_id"], conn_id)
    g.db.execute(
        "UPDATE tenants SET connection_id = ?, consented_at = CASE WHEN ? THEN NULL ELSE consented_at END WHERE id = ?",
        (conn_id, int(reset), t["id"]),
    )
    audit(g.db, g.user["username"], "tenant_connection_set", t["id"], str(conn_id))
    flash("App connection saved. Use Check connection now to check it works.", "success")
    return redirect(url_for("tenant_admin.manage", tenant_id=t["id"]))


@bp.post("/tenants/<int:tenant_id>/test-connection")
@needs("collect")
def test_connection(tenant_id: int):
    """Queue a sign-in to the client, which the worker does; the Manage page shows how it went."""
    t = tenant_or_404(tenant_id)
    connection = store.get_connection(g.db, t["connection_id"]) if t["connection_id"] else None
    if not connection or not connection["client_id"] or cloud_mismatch(clouds.of(t).key, connection):
        flash(not_connected(t), "error")
        return redirect(url_for("tenant_admin.manage", tenant_id=t["id"]))
    check = signin_checks.queue_client(g.db, t, connection, g.user["username"])
    return redirect(url_for("tenant_admin.manage", tenant_id=t["id"], check=check))


@bp.get("/tenants/<int:tenant_id>/check/<int:task_id>")
@needs("collect")
def signin_progress(tenant_id: int, task_id: int):
    """How a sign-in check the worker is doing for this client is getting on, for its Manage page."""
    t = tenant_or_404(tenant_id)
    check = signin_checks.view(g.db, task_id, signin_checks.client_scope(t["id"]))
    if check is None:
        abort(404)
    return jsonify(pending=int(check["pending"]), finished=not check["pending"], text=check["text"])


@bp.get("/consent/callback")
def consent_callback():
    """Where Microsoft sends people back from the consent page: the app registration's one redirect URI.

    A link an admin opened from Office Sentry comes back to their own signed-in browser (``_consent_return``,
    admins only, which signs in anyone else first). A link sent to a client's administrator
    (``onboarding.client_link``) lands on a public thank-you page that records nothing itself; it only queues
    a sign-in check, which is what records consent. The audit log's client link
    (``audit_addon.client_link``) and the Defender app's (``defender_app.client_link``) work the same way, each with
    its own thank-you page."""
    from . import audit_addon, onboarding
    from . import defender_app as defender_pages

    tenant = onboarding.client_link_tenant(request.args.get("state", ""))
    if tenant is not None:
        return onboarding.client_returned(tenant)
    tenant = audit_addon.client_link_tenant(request.args.get("state", ""))
    if tenant is not None:
        return audit_addon.client_returned(tenant)
    tenant = defender_pages.client_link_tenant(request.args.get("state", ""))
    if tenant is not None:
        return defender_pages.client_returned(tenant)
    return _consent_return()


@needs("clients.manage")
def _consent_return():
    try:
        data = _consent_serializer().loads(
            request.args.get("state", ""), max_age=int(CONSENT_LINK_LIFETIME.total_seconds())
        )
    except BadSignature:
        abort(400)
    if not isinstance(data, dict) or not isinstance(data.get("t"), int):
        abort(400)
    t = tenant_or_404(data["t"])
    run = data.get("r") if isinstance(data.get("r"), list) and all(type(i) is int for i in data["r"]) else None

    def back(done: bool = False):
        """The client's page, or the Approve page the link was opened from, which goes on from this client."""
        if run:
            return redirect(
                url_for("onboarding.approve", t=",".join(map(str, run)), after=t["id"], done=1 if done else None)
            )
        return redirect(url_for("tenants.tenant", tenant_id=t["id"]))

    if not _use_consent_nonce(t["id"], data.get("n")):
        audit(
            g.db,
            g.user["username"],
            "consent_link_refused",
            t["id"],
            "used before, expired or opened in another browser",
        )
        flash(
            "That consent link has already been used or has expired, or it was opened in a different browser. "
            "Nothing was recorded. Open a new consent link from this page.",
            "error",
        )
        return back()
    if request.args.get("error"):
        from ..connection_check import explain

        description = request.args.get("error_description", request.args["error"])
        problem = explain(description)
        flash(
            f"Consent was not granted. {problem}" if problem else "Consent was not granted: " + description[:300],
            "error",
        )
        return back()
    if request.args.get("admin_consent", "").lower() != "true":
        abort(400)

    returned = request.args.get("tenant", "").lower()
    swap_to, unconfirmed = None, False
    if GUID_RE.match(returned) and returned != t["tenant_ref"].lower():
        refused = None
        if GUID_RE.match(t["tenant_ref"]):  # never re-point a tenant that already has its ID
            refused = "Consent came from a different tenant than this one."
        elif (expected := tenant_id_for_domain(t["tenant_ref"].lower(), cloud=clouds.of(t).key)) is None:
            unconfirmed = True  # record the consent, but keep signing in by domain
        elif expected != returned:
            # Anyone holding the link could otherwise point this client at another client's tenant.
            refused = (
                f"Consent came from a different tenant than {t['tenant_ref']}, so it wasn't recorded. "
                "Open the consent link again and sign in as an administrator of that tenant."
            )
        elif g.db.execute("SELECT 1 FROM tenants WHERE tenant_ref = ? AND id <> ?", (returned, t["id"])).fetchone():
            refused = "Another client in Office Sentry already uses this tenant ID, so consent wasn't recorded here."
        else:
            swap_to = returned
        if refused:
            audit(g.db, g.user["username"], "consent_refused", t["id"], f"returned {returned}")
            flash(refused, "error")
            return back()
    with transaction(g.db):
        if swap_to:  # replace the domain with the stable tenant GUID Microsoft confirmed for it
            g.db.execute("UPDATE tenants SET tenant_ref = ? WHERE id = ?", (swap_to, t["id"]))
        g.db.execute("UPDATE tenants SET consented_at = ? WHERE id = ?", (utcnow(), t["id"]))
        audit(
            g.db,
            g.user["username"],
            "consent_granted",
            t["id"],
            returned + (" (tenant ID not confirmed, kept the domain)" if unconfirmed else ""),
        )
    if unconfirmed:
        flash(
            f"Office Sentry couldn't confirm the tenant ID for {t['tenant_ref']} with Microsoft just now, so it "
            "keeps using the domain, which works too. You can enter the tenant ID under Manage later.",
            "warning",
        )
    if t["enabled"] and not t["archived_at"]:
        for key in core():  # tenant_profile is first, so licence-dependent collectors see its result
            store.enqueue_run(g.db, t["id"], key, requested_by=g.user["username"])
        flash("Consent recorded. A first collection has been queued.", "success")
    else:
        flash("Consent recorded. Collection is paused for this client; resume it under Manage.", "success")
    return back(done=True)


@bp.get("/runs/<int:run_id>")
@needs("collect")
def run(run_id: int):
    r = g.db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if r is None:
        abort(404)
    t = tenant_or_404(r["tenant_id"])
    events = g.db.execute("SELECT * FROM run_events WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
    kinds = g.db.execute(
        "SELECT kind, SUM(items) AS n FROM objects WHERE run_id = ? GROUP BY kind ORDER BY kind", (run_id,)
    ).fetchall()
    metrics = g.db.execute("SELECT key, value FROM metrics WHERE run_id = ? ORDER BY key", (run_id,)).fetchall()
    kind = request.args.get("kind")
    # What was stored takes the same access as the reports made from it.
    withheld = ""
    if kind in report_access.ONLY_IN_REPORTS:
        withheld = "This list is about people, so it's only shown in the reports made from it."
    elif kind in phone_calls.CALL_KINDS and not can("reports.calls", t["id"]):
        withheld = "These totals say who made calls. You need access to Phone calls to see them."
    elif kind and not any(can(c, t["id"]) for c in report_access.collector_capabilities(r["collector"])):
        withheld = "You need access to the reports made from this to see it."
    sample = store.run_objects(g.db, run_id, kind=kind, limit=200) if kind and not withheld else []
    if kind == "phone_number":
        full = phone_numbers.show_full(g.db, t["id"])
        sample = [{**row, "number": phone_numbers.shown(row.get("number"), full)} for row in sample]
    columns = sorted({k for row in sample for k in row if not k.startswith("_")})[:12]
    pruned = not kinds and r["object_count"] > 0 and r["status"] not in ("queued", "running")
    requests = g.db.execute(
        "SELECT * FROM run_requests WHERE run_id = ? ORDER BY calls DESC, endpoint", (run_id,)
    ).fetchall()
    # A run that stopped the way most clients' did says so. An old one that stopped some other way doesn't.
    keys = {f["key"] for f in faults.kept(r)}
    shared = shared_faults.at_client(t, [r["collector"]])
    return render_template(
        "run.html",
        run=r,
        shared=shared if any(f.key in keys for f in shared.faults) else None,
        shared_links=shared_faults.links(),
        tenant=t,
        events=events,
        kinds=kinds,
        metrics=metrics,
        kind=kind,
        sample=sample,
        withheld=withheld,
        columns=columns,
        collectors=REGISTRY,
        pruned=pruned,
        requests=requests,
        limits=endpoints.LIMITS,
    )
