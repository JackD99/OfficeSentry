"""Choose a client's portal, see it read-only and handle replies to current recommendations."""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import client_portal as portal
from .. import permissions, roles, tenant_groups
from ..db import audit, transaction
from ..reports import data_reports, library, schemes
from . import access, client_home, client_overrides, demo_tours, portal_changes, portal_people
from .access import is_staff, needs, tenant_or_404

bp = Blueprint("client_portal", __name__)


def _choice():
    form = request.form

    def selected(field, allowed):
        keys = frozenset(form.getlist(field))
        if not keys.issubset(allowed):
            abort(400)
        if field != "pages":
            mode = form.get(field + "_mode")
            if mode == "all":
                return None
            if mode != "pick":
                abort(400)
        return keys

    return portal.Choice(
        selected("pages", portal.PAGE_KEYS),
        selected("reports", data_reports.REPORTS),
        selected("schemes", schemes.SCHEMES),
    )


def _save(back: str, tenant=None, group=None):
    """Save or clear the choice for a client, a group or (with neither) every client. It asks first when anyone
    would see more than they do now (``portal_changes``), when more than one client changes, and before dropping a
    choice."""
    action = request.form.get("action")
    who = g.user["username"]
    tenant_id, group_id = tenant["id"] if tenant else None, group["id"] if group else None

    def shown():
        if tenant_id:
            return portal.for_tenant(g.db, tenant_id).choice
        return portal.stored(g.db, group_id=group_id) or portal.default_portal(g.db).choice

    def change():
        before = shown()
        if action == "inherit":
            portal.clear(g.db, tenant_id, group_id)
        elif action == "save":
            portal.save(g.db, _choice(), who, tenant_id, group_id)
        else:
            abort(400)
        scope = f"group {group['name']}" if group else "client" if tenant else "default"
        detail = f"{scope} {action}: {portal_changes.difference(before, shown())}"
        audit(g.db, who, "client_portal_changed", tenant_id, detail)

    title, button, about = _question(action, tenant, group)
    asked = portal_changes.saved(
        change,
        title=title,
        button=button,
        less=(f"Show {tenant['name']} less?", "Save for this client") if tenant and action == "save" else None,
        back=back,
        about=about,
        always=action == "inherit" or tenant is None,
        tenant=tenant,
        active="client_portal",
    )
    if asked is None:
        flash("Client portal updated.", "success")
    return asked or redirect(back)


def _question(action: str, tenant, group) -> tuple[str, str, str]:
    """What the page that asks first is called, its button, and what else the change means."""
    if action == "inherit":
        title = (
            f"Drop the settings saved for {tenant['name'] if tenant else group['name'] if group else 'every client'}?"
        )
        if tenant:
            return title, "Use inherited settings", "It goes back to the settings of its groups, or for every client."
        if group:
            return title, "Use inherited settings", "Its clients go back to the settings for every client."
        return title, "Use suggested settings", "Clients go back to the suggested settings."
    if tenant:
        return f"Show {tenant['name']} more?", "Save for this client", ""
    if group:
        title = f"Change what the clients in {group['name']} can see?"
        return title, "Save for this group", "A client with its own settings keeps them."
    title = "Change what every client can see?"
    return title, "Save for every client", "Groups and clients with their own settings keep them."


def _editor(tenant=None, group=None):
    tid = tenant["id"] if tenant else None
    gid = group["id"] if group else None
    effective = portal.for_tenant(g.db, tid) if tid else portal.default_portal(g.db)
    own = portal.stored(g.db, tid, gid)
    # What this choice replaces, to mark where it differs: a client's is its groups' or every client's.
    base = portal.inherited(g.db, tid) if tid else portal.default_portal(g.db) if gid else None
    hidden = data_reports.hidden(g.db, tenant) if tid else frozenset()
    return render_template(
        "client_portal.html",
        tenant=tenant,
        group=group,
        groups=tenant_groups.all_groups(g.db) if not tid else [],
        effective=effective,
        choice=own or effective.choice,
        base=base.choice if base else portal.SUGGESTED,
        base_from=base.where if base else "Office Sentry's suggested set",
        not_there={key: data_reports.DECLARED[key].comes_from for key in hidden},
        seen=portal_people.seen(tid) if tid else [],
        names_people=access.can("users.manage"),
        unreadable=own is portal.NOTHING,
        updated=portal.updated(g.db, tid, gid),
        differing=[] if tid or gid else _differing(),
        differing_groups=[] if tid or gid else portal.group_choices(g.db),
        pages=portal.PAGES,
        areas=library.catalogue(parts=True),
        schemes=schemes.grouped(),
        by_name={key: data_reports.DECLARED[key].title for key in sorted(portal.BY_NAME)},
        limit=portal.MESSAGE_MAX,
        reply_kinds=portal.REPLY_KINDS,
        replies=portal.recent(g.db, tid) if tid else [],
    )


def _differing() -> list[client_overrides.Differs]:
    """The clients with a choice of their own, and how much each sees."""
    own = portal.own_choices(g.db)
    return [
        client_overrides.Differs(
            t["name"],
            [("Sees", portal.for_tenant(g.db, t["id"]).summary)],
            url_for(".client", tenant_id=t["id"]),
        )
        for t in access.visible_tenants(g.db, g.user, archived=True)
        if t["id"] in own
    ]


def _group():
    if "group" not in request.args:
        return None
    group = tenant_groups.get(g.db, request.args.get("group", type=int))
    if group is None:
        abort(404)
    return group


@bp.get("/admin/client-portal")
@needs("settings.manage", kind="staff")
def settings():
    return _editor(group=_group())


@bp.post("/admin/client-portal")
@needs("settings.manage", kind="staff")
def save_settings():
    group = _group()
    return _save(url_for(".settings", group=group["id"] if group else None), group=group)


@bp.get("/tenants/<int:tenant_id>/client-portal")
@needs("reports.security", kind="staff")
def client(tenant_id):
    return _editor(tenant=tenant_or_404(tenant_id))


@bp.post("/tenants/<int:tenant_id>/client-portal")
@needs("reports.security", "clients.manage", kind="staff")
def save_client(tenant_id):
    return _save(url_for(".client", tenant_id=tenant_id), tenant=tenant_or_404(tenant_id))


@bp.post("/tenants/<int:tenant_id>/client-portal/answer")
@needs("reports.security", "month_end.review", kind="staff")
def answer(tenant_id):
    tenant_or_404(tenant_id)
    rid = request.form.get("id", type=int)
    who = g.user["username"]
    with transaction(g.db):
        if not portal.answer(g.db, tenant_id, rid, request.form.get("answer", ""), who):
            abort(404)
        audit(g.db, who, "client_reply_answered", tenant_id, str(rid))
    flash("Reply recorded.", "success")
    return redirect(url_for(".client", tenant_id=tenant_id, _anchor="replies"))


@bp.post("/tenants/<int:tenant_id>/client-portal/reply")
@needs("reports.security")
def reply(tenant_id):
    tenant = tenant_or_404(tenant_id)
    if is_staff():
        abort(403)
    item = request.form.get("item")
    kind = request.form.get("kind")
    message = portal.plain(request.form.get("message", ""))
    if kind not in portal.REPLY_KINDS or (kind == portal.QUESTION and not message):
        abort(400)
    # Only reply to a recommendation on this client's approved copy, never a title supplied by a form.
    home = client_home.row(tenant)
    rec = next((r for r in home["lead"] + home["recommendations"] if r.item == item), None)
    if rec is None:
        abort(404)
    if kind in portal.DECISIONS:
        if not rec.yes_no:
            abort(400)
        if request.form.get("version") != rec.version:
            flash("What we're asking changed since you opened this page, so nothing was sent. Read it again.", "error")
            return redirect(url_for("tenants.tenant", tenant_id=tenant_id, _anchor=rec.item))
    with transaction(g.db):
        if portal.over_limit(g.db, g.user["id"], kind):
            abort(429)
        rid = portal.reply(
            g.db, tenant_id, item, rec.title, kind, message, g.user, rec.asked if kind in portal.DECISIONS else ""
        )
        audit(g.db, g.user["username"], "client_reply", tenant_id, f"{kind} {rid}")
    flash("Sent to your IT provider.", "success")
    return redirect(url_for("tenants.tenant", tenant_id=tenant_id, _anchor=rec.item))


@bp.post("/tenants/<int:tenant_id>/client-portal/withdraw")
@needs("reports.security")
def withdraw(tenant_id):
    tenant_or_404(tenant_id)
    if is_staff():
        abort(403)
    rid = request.form.get("id", type=int)
    with transaction(g.db):
        if not portal.withdraw(g.db, tenant_id, rid, g.user["id"]):
            abort(404)
        audit(g.db, g.user["username"], "client_reply_withdrawn", tenant_id, str(rid))
    return redirect(url_for("tenants.tenant", tenant_id=tenant_id))


def _preview(tid):
    g.db.execute(
        "UPDATE sessions SET see_as = ? WHERE id = ? AND user_id = ?", (tid, g.session_row["id"], g.user["id"])
    )


@bp.post("/tenants/<int:tenant_id>/client-portal/preview")
@needs("reports.security", kind="staff")
def preview(tenant_id):
    tenant = tenant_or_404(tenant_id)
    if tenant["archived_at"] or g.public_demo:
        abort(404)
    with transaction(g.db):
        _preview(tenant_id)
        audit(g.db, g.user["username"], "client_preview_started", tenant_id)
    return redirect(url_for("tenants.tenant", tenant_id=tenant_id))


@bp.post("/client-portal/exit")
@needs(kind="staff")
def leave():
    tid = g.session_row["see_as"]
    if tid:
        with transaction(g.db):
            _preview(None)
            audit(g.db, g.user["username"], "client_preview_ended", tid)
    return redirect(url_for(".client", tenant_id=tid) if tid else url_for("tenants.dashboard"))


def _end_preview() -> None:
    if not g.get("public_demo"):  # nothing is kept there: leaving the tour ends it
        _preview(None)


def preview_gate():
    """Recheck staff access first on every request. Never borrow a real client's identity or grants.

    The public demo's visitors share one account and have no session, so there a tour's stop says when they look as
    a client (``demo_tours.seen_as``). Everything after that is the same."""
    if g.get("public_demo"):
        tid = demo_tours.seen_as()
    else:
        tid = g.session_row["see_as"] if g.get("session_row") else None
    if not tid or request.endpoint in {
        "demo_tours.go",
        "demo_tours.leave",
        "client_portal.leave",
        "auth.logout",
        "static",
        "branding.logo",
        "branding.brand_css",
    }:
        return None
    staff = access.current()
    tenant = g.db.execute("SELECT * FROM tenants WHERE id = ? AND archived_at IS NULL", (tid,)).fetchone()
    if (
        not staff
        or not staff.is_staff
        or not staff.can("reports.security", tid)
        or not tenant
        or not access.can_see_tenant(g.db, g.user, tid)
    ):
        _end_preview()
        abort(403)
    role = roles.by_key(g.db, "client_viewer")
    if role is None or role.kind != permissions.CLIENT:
        _end_preview()
        abort(403)
    caps = frozenset(c for c in permissions.allowed_for(permissions.CLIENT, role.capabilities) if staff.can(c, tid))
    g.preview_tenant = tenant
    g.previewer = (g.user, staff)  # who is really looking (access.sees_behind)
    g.user = {**g.user, "role": "client", "role_id": role.id}
    g.access = roles.Access(g.user, role, permissions.CLIENT, permissions.GRANTED, caps)
    if request.method not in {"GET", "HEAD"}:
        abort(403)
    if (
        request.endpoint not in {"tenants.dashboard", "reports.overview"}
        and portal.item_for(request.endpoint, request.view_args) is None
    ):
        abort(404)
    return None
