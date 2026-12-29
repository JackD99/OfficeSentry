"""Client tenant admin: connection health, every client at a glance, edit, pause, archive and offboard.

Health comes from stored state (``tenant_health``); "Check connection now"
queues the ``connection`` collector for the worker rather than calling
Microsoft from the page. Changes are admin-only and audited. Nothing here
writes to a client's tenant: the Microsoft side is done by their admin, from
the instructions on the pages.
"""

from __future__ import annotations

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import clouds, defender_app, lifecycle, roles, signin_checks, sso, store, tenant_groups, tenant_health
from ..api import assistants, tokens
from ..auditlog import addon
from ..db import audit
from ..discovery import tenant_id_for_domain
from ..documentation import settings as documentation
from ..reports.summary import possessive
from ..text import one_line, plural
from . import client_tools, first_rows, portal_changes, shared_faults, still_emailed
from .access import can, manages_groups, needs, refused, tenant_or_404, visible_tenants
from .confirm import confirm_first
from .current import app_config
from .groups import group_aware, scope, sets_anything
from .tenants import DOMAIN_RE, GUID_RE, _consent_link, cloud_mismatch, not_connected

bp = Blueprint("tenant_admin", __name__)

# Worst first on the client list.
STATUS_ORDER = {"attention": 0, "onboarding": 1, "paused": 2, "healthy": 3, "archived": 4}
NOTES_MAX = 2000


def _manage(tenant_id: int):
    return redirect(url_for("tenant_admin.manage", tenant_id=tenant_id))


def _back(tenant_id: int):
    """Back to the page the form was on: the client list, the Overview or the Manage tab."""
    page = request.form.get("back")
    if page == "clients":
        return redirect(url_for("tenant_admin.clients"))
    if page == "overview":
        return redirect(url_for("tenants.tenant", tenant_id=tenant_id))
    return _manage(tenant_id)


# -- Every client at a glance ----------------------------------------------------------------


@bp.get("/admin/tenants")
@needs(kind="staff")
@group_aware
def clients():
    admin = can("clients.manage")
    group = scope().group
    tenants = tenant_groups.only(g.db, visible_tenants(g.db, g.user, archived=admin), group.id if group else None)
    archived = [t for t in tenants if t["archived_at"]]
    show = request.args.get("show")
    show_archived = admin and show == "archived"
    rows = [
        tenant_health.assess(g.db, t, shared=shared_faults.everywhere())
        for t in (archived if show_archived else [t for t in tenants if not t["archived_at"]])
    ]
    # What each still needs in the MSP's own tools, as this person may see it.
    tools = client_tools.shown([] if show_archived else [h.tenant for h in rows])
    left = {tid: [s.item.title for s in items if s.item.left] for tid, items in tools.items()}
    unfinished = [h for h in rows if not h.onboarded or left.get(h.tenant["id"])]
    active_count, show_left = len(rows), show == "left" and not show_archived
    rows.sort(key=lambda h: (STATUS_ORDER[h.status], h.tenant["name"].lower()))
    totals = {s: sum(1 for h in rows if h.status == s) for s in STATUS_ORDER}
    if show_left:
        rows = [h for h in rows if h in unfinished]
    groups_of = tenant_groups.of_tenants(g.db, [h.tenant["id"] for h in rows])

    def words(h) -> str:
        """What the list is searched by: the client, and the groups it's in."""
        return " ".join([h.tenant["name"], h.tenant["tenant_ref"], *(x["name"] for x in groups_of[h.tenant["id"]])])

    return render_template(
        "tenants_admin.html",
        rows=rows,
        shown=first_rows.take("clients", rows, first_rows.CLIENTS, words),
        words=words,
        totals=totals,
        archived_count=len(archived),
        show_archived=show_archived,
        show_left=show_left,
        left=left,
        left_count=len(unfinished),
        active_count=active_count,
        describe=tenant_health.describe,
        cells=tenant_health.counts,
        groups_of=groups_of,
    )


# -- One tenant ---------------------------------------------------------------------------------


@bp.get("/tenants/<int:tenant_id>/manage")
@needs(kind="staff")
def manage(tenant_id: int):
    t = tenant_or_404(tenant_id)
    connection = store.get_connection(g.db, t["connection_id"]) if t["connection_id"] else None
    on, chosen = tokens.assistants_enabled(g.db), assistants.choice(g.db)
    return render_template(
        "manage.html",
        tenant=t,
        health=tenant_health.assess(g.db, t, shared=shared_faults.everywhere()),
        tools=client_tools.shown([t])[t["id"]],
        connection=connection,
        connections=store.list_connections(g.db),
        consent_link=_consent_link(t, connection),
        redirect_uri=app_config().base_url + url_for("tenants.consent_callback"),
        check=signin_checks.view(g.db, request.args.get("check", type=int), signin_checks.client_scope(t["id"])),
        can_check=_check_problem(t) is None and can("collect", t["id"]),
        check_problem=_check_problem(t),
        notes_max=NOTES_MAX,
        groups=tenant_groups.all_groups(g.db) if manages_groups() else [],
        in_groups=tenant_groups.of_tenants(g.db, [t["id"]])[t["id"]],
        # Nothing about assistants until an admin has turned them on once.
        assistants={"on": on, "reads": chosen.reads(t["id"])} if on or chosen.new else None,
    )


def _check_problem(t) -> str | None:
    """Why a connection check can't be queued, or None."""
    if t["archived_at"]:
        return "This client is archived. Restore it first."
    if not t["enabled"]:
        return "Collection is paused for this client. Resume it first."
    connection = store.get_connection(g.db, t["connection_id"]) if t["connection_id"] else None
    if not connection or not connection["client_id"] or cloud_mismatch(clouds.of(t).key, connection):
        return not_connected(t)
    return None


def _joins_a_shared_group() -> bool:
    """Whether saving puts the client in another group that someone gets clients through, or changes which groups'
    settings it follows."""
    tenant_id = request.view_args["tenant_id"]
    chosen = {int(x) for x in request.form.getlist("groups") if x.isdigit()}
    now = {gr["id"] for gr in tenant_groups.of_tenants(g.db, [tenant_id]).get(tenant_id, [])}
    return tenant_groups.shared(g.db, chosen - now) or sets_anything(chosen ^ now)


@bp.post("/tenants/<int:tenant_id>/groups")
@needs("clients.manage")
@confirm_first("change the groups that decide who sees a client or what it gets", when=_joins_a_shared_group)
def set_groups(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if not manages_groups():
        refused("tenant groups")
        abort(403)
    chosen = {int(x) for x in request.form.getlist("groups") if x.isdigit()}

    def change():
        added, removed = tenant_groups.set_tenant_groups(g.db, t["id"], chosen)
        if added or removed:
            names = [gr["name"] for gr in tenant_groups.of_tenants(g.db, [t["id"]])[t["id"]]]
            audit(g.db, g.user["username"], "tenant_groups_changed", t["id"], ", ".join(names) or "no groups")

    leaving = {gr["id"] for gr in tenant_groups.of_tenants(g.db, [t["id"]])[t["id"]]} - chosen
    say_who_is_still_emailed = still_emailed.through_groups(leaving)
    # A group can carry its own choice of what clients see in their portal (portal_changes).
    asked = portal_changes.saved(
        change,
        title=(title := f"Change {possessive(t['name'])} groups?"),
        button="Save and show it",
        less=(title, "Save"),
        back=url_for("tenant_admin.manage", tenant_id=t["id"]),
        tenant=t,
        active="manage",
    )
    if asked:
        return asked
    flash("Groups saved.", "success")
    say_who_is_still_emailed()
    return _manage(t["id"])


@bp.post("/tenants/<int:tenant_id>/check-connection")
@needs("collect")
def check_connection(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if problem := _check_problem(t):
        flash(problem, "error")
        return _back(t["id"])
    store.enqueue_run(g.db, t["id"], "connection", requested_by=g.user["username"])
    audit(g.db, g.user["username"], "connection_check_requested", t["id"])
    flash("Checking the connection. The result shows here within a minute or so; reload the page to see it.", "success")
    return _back(t["id"])


@bp.post("/tenants/<int:tenant_id>/edit")
@needs("clients.manage")
def edit(tenant_id: int):
    t = tenant_or_404(tenant_id)
    name = one_line(request.form.get("name", ""))
    ref = request.form.get("tenant_ref", "").strip().lower()
    notes = request.form.get("notes", "").strip()
    conn_id = request.form.get("connection_id", type=int)
    cloud = request.form.get("cloud", clouds.of(t).key)
    if not clouds.valid(cloud):
        abort(400)
    connection = store.get_connection(g.db, conn_id, store.MAIN) if conn_id is not None else None
    if conn_id is not None and connection is None:
        abort(400)
    moved_without_app = False
    if cloud != clouds.of(t).key and cloud_mismatch(cloud, connection):
        # Moving to another cloud: use that cloud's app when there's exactly one, else none for now.
        same = [c for c in store.list_connections(g.db) if clouds.of(c).key == cloud]
        connection = same[0] if len(same) == 1 else None
        conn_id = connection["id"] if connection else None
        moved_without_app = connection is None
    problem = None
    if not name or len(name) > 200:
        problem = "Enter a client name (up to 200 characters)."
    elif not (GUID_RE.match(ref) or DOMAIN_RE.match(ref)):
        problem = "Enter the tenant ID (GUID) or its domain, e.g. contoso.onmicrosoft.com."
    elif len(notes) > NOTES_MAX:
        problem = f"Keep notes under {NOTES_MAX} characters."
    elif mismatch := cloud_mismatch(cloud, connection):
        problem = mismatch
    elif ref != t["tenant_ref"].lower():
        has_data = g.db.execute(
            "SELECT 1 FROM runs WHERE tenant_id = ? AND status IN ('succeeded', 'partial') LIMIT 1", (t["id"],)
        ).fetchone()
        # Once data has come in, the ID may only go from a domain to the GUID it stands for.
        if has_data and not (GUID_RE.match(ref) and not GUID_RE.match(t["tenant_ref"])):
            problem = (
                "Office Sentry has already collected data from this tenant, so its tenant ID can't change. "
                "To report on a different tenant, add it as a new client."
            )
        elif has_data and (expected := tenant_id_for_domain(t["tenant_ref"].lower(), cloud=cloud)) != ref:
            # Data came from the domain's tenant: the GUID must be that same tenant, not another client's.
            problem = (
                f"{ref} isn't the tenant ID Microsoft gives for {t['tenant_ref']} ({expected})."
                if expected
                else f"Office Sentry couldn't confirm the tenant ID for {t['tenant_ref']} with Microsoft just "
                "now. Try again in a few minutes."
            )
        elif g.db.execute("SELECT 1 FROM tenants WHERE tenant_ref = ? AND id <> ?", (ref, t["id"])).fetchone():
            problem = "Another client already uses that tenant ID or domain."
    if problem:
        flash(problem, "error")
        return _manage(t["id"])

    changes = []
    reset_consent = False
    if name != t["name"]:
        changes.append(f"name {t['name']!r} -> {name!r}")
    if ref != t["tenant_ref"].lower():
        changes.append(f"tenant {t['tenant_ref']} -> {ref}")
        # Consent recorded for the old ID says nothing about the new one, unless data already proved it.
        reset_consent = not g.db.execute(
            "SELECT 1 FROM runs WHERE tenant_id = ? AND status IN ('succeeded', 'partial') LIMIT 1", (t["id"],)
        ).fetchone()
    if conn_id != t["connection_id"]:
        changes.append(f"connection {t['connection_id']} -> {conn_id}")
        reset_consent = reset_consent or _other_app(t["connection_id"], conn_id)
    if cloud != clouds.of(t).key:
        changes.append(f"cloud {clouds.of(t).key} -> {cloud}")
        reset_consent = True  # consent in one cloud says nothing about another
    if notes != (t["notes"] or ""):
        changes.append("notes")
    if not changes:
        flash("Nothing changed.", "success")
        return _manage(t["id"])
    g.db.execute(
        "UPDATE tenants SET name = ?, tenant_ref = ?, connection_id = ?, notes = ?, cloud = ?,"
        " consented_at = CASE WHEN ? THEN NULL ELSE consented_at END WHERE id = ?",
        (name, ref, conn_id, notes, cloud, int(reset_consent), t["id"]),
    )
    audit(g.db, g.user["username"], "tenant_updated", t["id"], "; ".join(changes))
    flash("Saved." + (" The client now needs admin consent for its new app or ID." if reset_consent else ""), "success")
    if moved_without_app:
        flash(clouds.app_needed(clouds.get(cloud)), "warning")
    return _manage(t["id"])


def _other_app(old_id: int | None, new_id: int | None) -> bool:
    """True when the tenant moves to an app with a different client ID, which needs its own consent."""
    old = store.get_connection(g.db, old_id) if old_id else None
    new = store.get_connection(g.db, new_id) if new_id else None
    return bool(old and old["client_id"] and (not new or new["client_id"] != old["client_id"]))


@bp.post("/tenants/<int:tenant_id>/pause")
@needs("clients.manage")
def pause(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if t["enabled"]:
        dropped = lifecycle.pause(g.db, t, g.user["username"])
        flash(
            f"Paused {t['name']}: no collection, emailed reports or alert emails until you resume it. "
            "Its data and reports stay." + (f" Cancelled {plural(dropped, 'queued run')}." if dropped else ""),
            "success",
        )
    return _back(t["id"])


@bp.post("/tenants/<int:tenant_id>/resume")
@needs("clients.manage")
def resume(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if t["archived_at"]:
        flash("Restore the client before resuming it.", "error")
    elif not t["enabled"]:
        lifecycle.resume(g.db, t, g.user["username"], app_config().timezone)
        flash(
            f"Resumed {t['name']}. It's collected at the next nightly run; use Refresh all data to collect now.",
            "success",
        )
    return _back(t["id"])


@bp.post("/tenants/<int:tenant_id>/archive")
@needs("clients.manage")
def archive(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if not t["archived_at"]:
        lifecycle.archive(g.db, t, g.user["username"])
        flash(
            f"Archived {t['name']}. It's hidden from client lists, dashboards and its client users until restored "
            "(Client settings → Archived).",
            "success",
        )
    return redirect(url_for("tenant_admin.clients"))


@bp.post("/tenants/<int:tenant_id>/restore")
@needs("clients.manage")
def restore(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if t["archived_at"]:
        lifecycle.restore(g.db, t, g.user["username"])
        flash(f"Restored {t['name']}. Collection is still paused; resume it when you're ready.", "success")
    return _manage(t["id"])


# -- Cutting a client off ------------------------------------------------------------------------


@bp.post("/tenants/<int:tenant_id>/cut-off")
@needs("clients.manage")
def cut_off(tenant_id: int):
    t = tenant_or_404(tenant_id)
    ended = lifecycle.cut_off(g.db, t, g.user["username"])
    flash(
        f"Cut {t['name']} off: nothing is collected or sent, and its people can't open it"
        + (f". Signed out {plural(ended, 'browser')}." if ended else "."),
        "success",
    )
    return redirect(url_for("tenant_admin.cut_off_steps", tenant_id=t["id"]))


@bp.get("/tenants/<int:tenant_id>/cut-off")
@needs("clients.manage")
def cut_off_steps(tenant_id: int):
    """What Office Sentry can't do itself: the client's own Administrator blocks our apps in their Entra."""
    t = tenant_or_404(tenant_id)
    connection = store.get_connection(g.db, t["connection_id"]) if t["connection_id"] else None
    apps = []  # (name in the client's Entra, application ID)
    if connection and connection["client_id"]:
        named = (tenant_health.assess(g.db, t, shared=shared_faults.everywhere()).result or {}).get("app_name")
        apps.append((named or connection["name"], connection["client_id"]))
    feed = addon.row_for(g.db, t["id"])
    if feed and feed["consented_at"] and feed["connection_id"]:
        extra = store.get_connection(g.db, feed["connection_id"])
        if extra and extra["client_id"]:
            apps.append((extra["name"], extra["client_id"]))
    defender = defender_app.row_for(g.db, t["id"])
    if defender and defender["consented_at"] and defender["connection_id"]:
        extra = store.get_connection(g.db, defender["connection_id"])
        if extra and extra["client_id"]:
            apps.append((defender_app.NAME, extra["client_id"]))
    s = sso.settings(g.db)
    if t["sign_in_approved_at"] and s.get("sso_client_id"):
        apps.append((s.get("sso_app_name") or sso.DEFAULT_NAME, s["sso_client_id"]))
    return render_template("cut_off.html", tenant=t, apps=apps, cloud=clouds.of(t))


# -- Offboarding --------------------------------------------------------------------------------


def _its_record(tenant_id: int) -> dict | None:
    """Where the client's record in Hudu or IT Glue is, if it has one."""
    row = documentation.client(g.db, tenant_id)
    if row is None or not row["record_id"]:
        return None
    return {"tool": documentation.label(documentation.load(g.db)), "company": row["company_name"]}


@bp.get("/tenants/<int:tenant_id>/offboard")
@needs("clients.manage")
def offboard(tenant_id: int):
    t = tenant_or_404(tenant_id)
    health = tenant_health.assess(g.db, t, shared=shared_faults.everywhere())
    client_users = lifecycle.client_only_users(g.db, t["id"])
    only = {u["id"] for u in client_users}
    # Everyone else granted this tenant just loses the grant.
    others = [
        u
        for u in g.db.execute(
            "SELECT u.* FROM users u JOIN user_tenants ut ON ut.user_id = u.id AND ut.tenant_id = ?"
            " ORDER BY u.username COLLATE NOCASE",
            (t["id"],),
        )
        if u["id"] not in only
    ]
    # The other Office Sentry apps the client may have approved, also to delete: (name, what it's for, known
    # to be there). "Known" is false when it may be there, so the steps say "if it's there".
    other_apps = []
    s = sso.settings(g.db)
    if t["sign_in_approved_at"] or sso.clients_enabled(s):
        name = s.get("sso_app_name") or sso.DEFAULT_NAME
        other_apps.append((name, "the app their people sign in to Office Sentry with", bool(t["sign_in_approved_at"])))
    feed = addon.row_for(g.db, t["id"])
    if addon.enabled(g.db) or (feed and feed["consented_at"]):
        name = addon.app_name(g.db, clouds.of(t).key)
        other_apps.append((name, "the app that reads its audit log", bool(feed and feed["consented_at"])))
    defender = defender_app.row_for(g.db, t["id"])
    if defender:
        why = "the app that reads Defender for Endpoint"
        other_apps.append((defender_app.NAME, why, bool(defender["consented_at"])))
    return render_template(
        "offboard.html",
        documentation=_its_record(t["id"]),
        tenant=t,
        health=health,
        own_tools=client_tools.to_stop(t),
        other_apps=other_apps,
        stored=lifecycle.stored(g.db, t["id"]),
        client_users=client_users,
        other_users=others,
        role_names={u["id"]: roles.role_of(g.db, u).name for u in others},
    )


@bp.post("/tenants/<int:tenant_id>/delete")
@needs("clients.manage")
@confirm_first("delete a client and everything collected from it")
def delete(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if request.form.get("confirm_name", "").strip() != t["name"].strip():
        flash("Type the client's name exactly as shown to delete it.", "error")
        return redirect(url_for("tenant_admin.offboard", tenant_id=t["id"]))
    users = [int(x) for x in request.form.getlist("delete_users") if x.isdigit()]
    try:
        removed = lifecycle.delete_tenant(
            g.db, t, g.user["username"], users, empty_record=request.form.get("empty_record") == "1"
        )
    except lifecycle.DeleteError as exc:
        flash(f"Nothing was deleted: {exc}.", "error")
        return redirect(url_for("tenant_admin.offboard", tenant_id=t["id"]))
    flash(
        f"Deleted {t['name']} and everything stored for it: {plural(removed['runs'], 'run')}, "
        f"{plural(removed['objects'], 'stored object')} and {plural(removed['findings'], 'finding')}"
        + (f", and {plural(removed['users'], 'client account')}" if removed["users"] else "")
        + ". Its last copies are erased from the server in the background; System status says if that fails.",
        "success",
    )
    return redirect(url_for("tenant_admin.clients"))
