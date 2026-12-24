"""Authentication and authorization. Deny by default.

* Every view needs ``@needs(...)`` (or plain ``@login_required`` for pages anyone signed in may open, such
  as their own account); there is no anonymous access except login, first-run setup, /health and the MSP's
  brand colours and logo (``/brand.css``, ``/brand/logo``) for the sign-in page, and the thank-you page a
  client's administrator reaches through a signed consent link (``/consent/callback``, see
  ``onboarding.client_returned``). On the public demo site (``public_demo.py``) every visitor is the
  read-only demo user, which is never an admin, though it may look at the settings pages listed there. The
  read-only API (``api.py``) signs in with a personal access token instead of a session (``bearer.py``), as
  the person who made it, with the same checks. A link for an auditor (``share.py``) opens one frozen evidence
  pack on the secret in its address, for nobody signed in.
* Any view that touches a tenant must load it through ``tenant_or_404()``, which returns 404 for tenants
  the user may not see (no existence leak) and 403 when a capability the view declared is taken away from
  them on that one client.

Access is a role (``roles.py``: a set of capabilities, ``permissions.py``, and a scope) plus per-person
overrides, worked out once per request (``current()``). ``@needs("reports.email", "export")`` says what a
view needs; ``can()`` answers the same question inside views and templates; ``require()`` aborts with 403.
``can_open()`` asks a page's own checks whether it would open, so templates only draw links that do.

Scope (which tenants) is read here and nowhere else: ``visible_tenants`` and ``can_see_tenant`` share
``_GRANTED``. A role with scope "all", an admin, or a staff account with ``all_tenants`` sees every tenant;
otherwise the tenants granted directly, and for staff the tenants of every group they were granted (a
client never gets tenants through a group). Tenant groups otherwise only narrow lists of visible tenants.
A client account that signs in with a client's own Microsoft account sees only clients in that
organisation (``_organisation``), whatever it was granted.

An AI assistant (the MCP server, ``mcp.py``) sees only the clients an admin lets assistants read, whoever its
token belongs to (``_kept_from_assistant``). ``visible_tenants``, ``can_see_tenant`` and ``tenant_ids`` all leave
the others out, so to every tool they don't exist.

A client account also only opens the pages its client's portal shows (``client_portal.py``, chosen by the MSP):
any page that needs a capability and isn't a client portal page is a 404 for it, and so is a portal page, report
or scheme its client's set leaves out (``needs``, ``tenant_or_404``, ``can_open`` and ``opens_on`` all ask
``_portal_allows``). Staff are never narrowed by it.

``roles_required`` is kept for code written before capabilities: ``"admin"`` alone means
``needs("settings.manage")`` and ``("admin", "analyst")`` means any staff role. New code names a capability.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from functools import cache, wraps
from urllib.parse import unquote, urlsplit

from flask import abort, current_app, g, has_request_context, redirect, request, url_for
from werkzeug.exceptions import HTTPException
from werkzeug.routing import RequestRedirect

from .. import client_portal, permissions, roles, secret_tokens, sso, store
from ..api import assistants, connections
from ..db import audit_counted
from ..reports import registry
from ..reports.registry import DECLARED
from . import bearer, public_demo, sessions

ROLES = ("admin", "analyst", "client")  # what users.role may say (permissions.ROLE_COLUMN)
STAFF_KINDS = (permissions.ADMIN, permissions.STAFF)


def load_user() -> None:
    # The API signs in with a personal access token only, never a browser's session or the demo's visitor
    # (bearer.py); the person it belongs to then gets the same checks as on their own pages.
    if bearer.is_token_path(request.path):
        g.public_demo = public_demo.active(g.db)
        bearer.sign_in()
        return
    # A link for an auditor opens the same page for everyone, so nobody is signed in on it (share.py).
    if bearer.is_link_path(request.path):
        g.public_demo = public_demo.active(g.db)
        g.session_row = g.user = None
        return
    # Sessions live server-side (see sessions.py): a deleted or disabled user, a
    # password, role or two-step change, sign-out and idle time all end them.
    g.session_row, g.user = sessions.current()
    public_demo.sign_in_visitor()


def current() -> roles.Access | None:
    """The signed-in person's effective access, worked out once per request."""
    user = g.get("user")
    if user is None:
        return None
    if "access" not in g or g.access.user is not user:
        a = roles.access_for(g.db, user)
        g.access = public_demo.widened(a) if g.get("public_demo") else a
    return g.access


def can(capability: str, tenant_id: int | None = None) -> bool:
    """May the signed-in person do this, on this tenant (or anywhere, with none)? For views and templates."""
    a = current()
    return a is not None and a.can(capability, tenant_id)


def require(*capabilities: str, tenant_id: int | None = None) -> None:
    """Abort with 403 unless the signed-in person holds every one of these (here, or anywhere)."""
    a = current()
    if a is None:
        abort(403)
    for cap in capabilities:
        if cap not in permissions.BY_KEY:
            raise ValueError(f"unknown capability {cap!r}")
        if not a.can(cap, tenant_id):
            abort(403)


def need_also(*capabilities: str, tenant_id: int | None = None) -> None:
    """A view that only knows what it needs once it has read its URL (which report) says so here: 403
    unless the person holds it, and from now on the tenants listed leave out any client where it was
    taken away (so the group scope worked out before, if any, is dropped and read again)."""
    require(*capabilities, tenant_id=tenant_id)
    g.needed = (*g.get("needed", ()), *capabilities)
    g.pop("group_scope", None)
    g.pop("scope_tenants", None)


def report_capability(key: str) -> str:
    """The capability a detail report needs: its own when it declares one, else its menu group's. One this version
    doesn't know (made by a newer one, say) could hold anything, so it takes managing settings."""
    declared = DECLARED.get(key)
    if declared is None:
        return "settings.manage"
    return declared.capability or permissions.area_capability(declared.group)


def whole_report_capabilities(key: str) -> set[str]:
    """What seeing all of a detail report needs: its area, and the area of each report it draws on. For a copy
    that isn't narrowed to one person's access: an email, or a file issued earlier."""
    draws_on = DECLARED[key].draws_on if key in DECLARED else ()
    return {report_capability(k) for k in (key, *draws_on)}


def opens_on(tenant_id: int) -> Callable[[str], bool]:
    """Whether the signed-in person opens a report on this client, by its key or "findings" (the Findings
    tab), for a page that shows parts of many reports (What changed). Each capability is asked about once."""
    allowed = cache(lambda capability: can(capability, tenant_id))
    a = current()
    if a is None or a.is_staff:
        return lambda key: allowed(permissions.SUMMARY_CAPABILITY.get(key) or report_capability(key))
    portal = portal_of(tenant_id)
    return lambda key: (
        allowed(permissions.SUMMARY_CAPABILITY.get(key) or report_capability(key))
        and (
            portal.shows_page(client_portal.SUMMARY_PAGE[key])
            if key in client_portal.SUMMARY_PAGE
            else portal.any_scheme
            if key == "evidence"
            else portal.shows_report(key)
        )
    )


def portal_of(tenant_id: int) -> client_portal.Portal:
    """What this client's people see (``client_portal.for_tenant``), worked out once per request."""
    known = g.setdefault("portals", {})
    if tenant_id not in known:
        known[tenant_id] = client_portal.for_tenant(g.db, tenant_id)
    return known[tenant_id]


def _outside_portal(a: roles.Access, endpoint: str | None, values: dict | None) -> bool:
    """A client account opening a page that needs a capability but isn't a client portal page at all."""
    return not a.is_staff and client_portal.item_for(endpoint, values) is None


def _portal_allows(a: roles.Access, tenant_id: int, endpoint: str | None, values: dict | None) -> bool:
    """Whether this client's portal shows the page to a client account (staff always: it never narrows them). A
    page that isn't a portal page at all is refused before this, by ``needs``."""
    if a.is_staff:
        return True
    item = client_portal.item_for(endpoint, values)
    return item is None or portal_of(tenant_id).allows(item)


def is_staff() -> bool:
    a = current()
    return a is not None and a.is_staff


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if g.get("user") is None:
            return redirect(url_for("auth.login", next=_return_to()))
        return view(*args, **kwargs)

    return wrapper


def _return_to() -> str | None:
    """Where sign-in brings the person back to: this page, or for a form posted after the session ended
    (whose address only answers POST, so a GET of it would be a 405), the page the form was on, if the
    browser said which. None opens their home page."""
    if request.method in ("GET", "HEAD"):
        return request.full_path.rstrip("?")
    ref = urlsplit(request.referrer or "")
    if not ref.path or (ref.netloc and ref.netloc != request.host):
        return None
    return ref.path + (f"?{ref.query}" if ref.query else "")


def needs(*capabilities: str, kind: str | None = None, also: Callable[..., tuple[str, ...]] | None = None):
    """The view needs these capabilities (somewhere; ``tenant_or_404`` then checks the tenant it opens) and,
    with ``kind="staff"``, a staff or admin role. The view function keeps them as ``needs`` and ``kind``,
    so tests can walk every route as every role.

    ``also`` is for a view that only knows part of what it needs from its URL (which report): a function of
    the URL's values (``by_report``) giving the capabilities the URL adds, on the URL's client if it names
    one. The view checks them itself with that same function (``require``, ``need_also``), once it has
    looked the URL up; ``can_open`` asks it before drawing a link."""
    for cap in capabilities:
        if cap not in permissions.BY_KEY:
            raise ValueError(f"unknown capability {cap!r}")
    if kind not in (None, "staff", "admin"):
        raise ValueError(f"unknown kind {kind!r}")

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapper(*args, **kwargs):
            if _turned_away(current(), capabilities, kind) and not public_demo.reading():
                refused()
                abort(403)
            if _outside_portal(current(), request.endpoint, request.view_args):
                refused("not a client portal page")
                abort(404)
            g.needed = capabilities
            return view(*args, **kwargs)

        wrapper.needs = capabilities
        wrapper.kind = kind
        wrapper.also = also
        return wrapper

    return decorator


def _turned_away(a: roles.Access, capabilities, kind: str | None) -> bool:
    """Whether ``needs(*capabilities, kind=kind)`` refuses this person, whatever the URL."""
    if (kind == "staff" and not a.is_staff) or (kind == "admin" and not a.is_admin):
        return True
    return not all(a.can(cap) for cap in capabilities)


def by_report(key: str, **_) -> tuple[str, ...]:
    """``needs(also=by_report)``: a page whose URL names a detail report (``<key>``) also needs its area."""
    return (report_capability(key),)


def can_open(target: str, tenant: int | None = None, **values) -> bool:
    """Would the signed-in person open this page, rather than be turned away by the access checks (a 403,
    or a 404 for a client they don't see)? For templates, so a link is only drawn where it opens.

    ``target`` is a path in the portal (a report cell's page, with or without a query string) or an endpoint
    and its URL values, as ``url_for`` takes them; ``tenant`` names the client a page is about when its URL
    doesn't (a schedule's). The answer comes from the checks the route makes: what the view declared with
    ``needs`` (its kind, its capabilities and what its URL adds, ``also``) and ``tenant_or_404``'s, with the
    person's overrides on that client. A page anyone signed in may open is always True; a path that isn't a
    page is False. Worked out once per request for each page, client and report."""
    a = current()
    if a is None:
        return False
    if target.startswith("/"):
        # A person's row in a report asks about the same page up to five times, and finding a path's page is the
        # slow part, so a path's answer is kept too.
        known = g.setdefault("can_open", {})
        if (target, tenant) not in known:
            known[target, tenant] = _path_opens(target, tenant)
        return known[target, tenant]
    return _endpoint_opens(a, target, tenant, values)


def _path_opens(path: str, tenant: int | None) -> bool:
    """``can_open`` for a path in the portal."""
    try:
        endpoint, values = current_app.url_map.bind("").match(unquote(urlsplit(path).path), method="GET")
    except RequestRedirect as moved:  # the same page with a slash added: ask about that page
        return can_open(urlsplit(moved.new_url).path, tenant)
    except HTTPException:
        return False
    return _endpoint_opens(current(), endpoint, tenant, values)


def _endpoint_opens(a: roles.Access, endpoint: str, tenant: int | None, values: dict) -> bool:
    """``can_open`` for an endpoint and its URL values."""
    view = current_app.view_functions.get(endpoint)
    if view is None:
        return False
    if not hasattr(view, "needs"):
        return True
    if g.get("public_demo") and permissions.RUN_KEYS.intersection(view.needs):
        return public_demo.looks_at(endpoint)
    added = tuple(view.also(**values)) if view.also else ()
    tenant_id = values.get("tenant_id", tenant)
    known = g.setdefault("can_open", {})
    asked = (endpoint, tenant_id, added, client_portal.item_for(endpoint, values) if not a.is_staff else None)
    if asked not in known:
        known[asked] = (
            not _turned_away(a, view.needs, view.kind)
            and not _outside_portal(a, endpoint, values)
            and all(a.can(cap, tenant_id) for cap in added)
            and (tenant_id is None or _refusal(tenant_id, view.needs, endpoint, values)[1] is None)
        )
    return known[asked]


@contextmanager
def as_person(user):
    """Ask the access checks (``can``, ``can_open``) as somebody else, to say what they would be shown. Nothing
    this request has already worked out for the person at the screen is there while it's asked, and nothing worked
    out for ``user`` is left behind, so an answer about one is never given for the other. It opens nothing by
    itself: the caller has checked that whoever is signed in may see the client asked about."""
    kept = vars(g._get_current_object())
    mine = dict(kept)
    kept.clear()
    g.db, g.public_demo, g.user = mine["db"], mine.get("public_demo", False), user
    try:
        yield
    finally:
        kept.clear()
        kept.update(mine)


def roles_required(*names: str):
    """Before capabilities, views named roles. Kept so older code keeps working: see the module docstring."""
    for name in names:
        if name not in ROLES:
            raise ValueError(f"unknown role {name!r}")
    if "client" in names:
        return needs()
    if "analyst" in names:
        return needs(kind="staff")
    return needs("settings.manage")


def access_of(user, conn=None) -> roles.Access:
    """``current()`` for the signed-in person, or worked out afresh for anyone else (a user being edited,
    someone who just signed in, a test outside a request)."""
    if has_request_context() and user is g.get("user"):
        return current()
    return roles.access_for(conn if conn is not None else g.db, user)


def sees_all_tenants(user, conn=None) -> bool:
    return access_of(user, conn).sees_all


# Tenant ids granted to user :uid. Staff also get every tenant in a group they were granted;
# clients never do, so a tenant added to a group can't reach a client account by accident.
_GRANTED = (
    "SELECT tenant_id FROM user_tenants WHERE user_id = :uid"
    " UNION SELECT m.tenant_id FROM user_tenant_groups ug"
    " JOIN tenant_group_members m ON m.group_id = ug.group_id"
    " WHERE ug.user_id = :uid AND :kind <> 'client'"
)


def _params(user, a: roles.Access) -> dict:
    return {"uid": user["id"], "kind": a.kind}


def _organisation(user, a: roles.Access) -> str | None:
    """The Microsoft organisation (tenant ID) a client's person signs in from, or None. Such an account only
    ever sees clients in that organisation (``sso.directory_id``), whatever it was granted, so a grant made
    by mistake never shows one company's people another company's data."""
    return user["entra_tid"] if a.kind == permissions.CLIENT and user["entra_tid"] else None


def _needed_here(a: roles.Access, rows: list) -> list:
    """Leave out tenants where a capability the view declared was taken away from this person."""
    needed = g.get("needed") if has_request_context() else None
    if not needed or a.is_admin or not (a.denies or a.allows):
        return rows
    return [t for t in rows if a.can_all(needed, t["id"])]


def _kept_from_assistant(conn) -> Callable[[int], bool]:
    """Whether a client is kept from whoever sent this request: one an admin leaves out of AI assistants
    (``api/assistants.py``), when an assistant is asking. Read once per request."""
    if not bearer.for_assistant():
        return lambda tenant_id: False
    if "assistant_reads" not in g:
        g.assistant_reads = assistants.choice(conn).reads
    return lambda tenant_id: not g.assistant_reads(tenant_id)


def _given(conn, user) -> set[int] | None:
    """The clients a team connection for AI assistants was given (``connections.Principal``), when that's who is
    asking: its own list, or every client. None for a person, whose clients are their grants. A client left out of
    assistants is taken out afterwards, as for everyone."""
    if not isinstance(user, connections.Principal):
        return None
    if user.clients is None:
        return {r[0] for r in conn.execute("SELECT id FROM tenants")}
    return set(user.clients)


def visible_tenants(conn, user, archived: bool = False):
    """Tenants the user may see, within what the current view needs. Archived tenants are left out (only
    someone who manages clients lists them, with ``archived``)."""
    a = access_of(user, conn)
    if has_request_context() and g.get("preview_tenant") and user is g.user:
        return [g.preview_tenant]
    where = "" if archived and a.can("clients.manage") else " AND t.archived_at IS NULL"
    if (given := _given(conn, user)) is not None:
        rows = conn.execute(f"SELECT t.* FROM tenants t WHERE 1 = 1{where} ORDER BY t.name COLLATE NOCASE").fetchall()
        rows = [t for t in rows if t["id"] in given]
    elif a.sees_all:
        rows = conn.execute(f"SELECT t.* FROM tenants t WHERE 1 = 1{where} ORDER BY t.name COLLATE NOCASE").fetchall()
    else:
        rows = conn.execute(
            f"SELECT t.* FROM tenants t WHERE t.id IN ({_GRANTED}){where} ORDER BY t.name COLLATE NOCASE",
            _params(user, a),
        ).fetchall()
    if (tid := _organisation(user, a)) is not None:
        rows = [t for t in rows if sso.directory_id(conn, t) == tid]
    rows, kept = _needed_here(a, rows), _kept_from_assistant(conn)
    reads = [t for t in rows if not kept(t["id"])]
    if len(reads) < len(rows) or (given is not None and user.clients is not None):
        g.clients_left_out = True  # the answer says so, never which (mcp.py); a connection with a list always does
    return reads


def hidden_reports(tenant_id: int | None = None) -> frozenset[str]:
    """Reports that aren't there for this tenant, as ``registry.hidden``; without one, those that aren't there
    for any client this person sees, so a menu never names a report only somebody else's client has. For a client
    account also every report and summary its client's portal leaves out (``client_portal.Portal.hidden``; without
    a tenant, those left out on every client it sees), so menus, the library and favourites match what opens."""
    tenant = store.get_tenant(g.db, tenant_id) if tenant_id is not None else None
    hidden = registry.hidden(g.db, tenant)
    if g.get("user") is None:
        return hidden
    if is_staff():
        everything = tenant is not None or tenant_ids(g.db, g.user) is None
        return hidden if everything else hidden | _on_no_client_of_theirs(hidden)
    keys = registry.REPORTS.keys()
    if tenant_id is not None:
        return hidden | portal_of(tenant_id).hidden(keys)
    every = [portal_of(t["id"]).hidden(keys) for t in visible_tenants(g.db, g.user)]
    return hidden | (frozenset.intersection(*every) if every else frozenset())


def _on_no_client_of_theirs(hidden: frozenset[str]) -> frozenset[str]:
    """The reports that are there for some client (not in ``hidden``), but for none this person sees."""
    left = {k: d.shown for k, d in DECLARED.items() if d.shown is not None and k not in hidden}
    said = g.get("clients_left_out")
    tenants = visible_tenants(g.db, g.user) if left else []
    if not said:  # a list of reports isn't an answer about clients, and saying so only sometimes would hint why
        g.pop("clients_left_out", None)
    for tenant in tenants:
        left = {k: shown for k, shown in left.items() if not shown(g.db, tenant)}
        if not left:
            break
    return frozenset(left)


def manages_groups() -> bool:
    """May the signed-in person create, change, fill or delete tenant groups? Groups span every client, and
    a group granted to an analyst gives them its clients, so only someone who manages clients and sees
    every client does (a person limited to some clients could otherwise add one they can't see to a group
    they were granted, or hand a client to someone else's group)."""
    a = current()
    return a is not None and a.sees_all and a.can("clients.manage")


def out_of_reach(user) -> str | None:
    """Why the signed-in person may not change this account (or a role it holds), or None: only an
    Administrator changes an Administrator, or someone who can see or do more than they can."""
    actor = current()
    if actor.is_admin:
        return None
    target = access_of(user)
    if target.is_admin:
        return "Only an Administrator can change an Administrator's account."
    mine, theirs = tenant_ids(g.db, g.user), tenant_ids(g.db, user)
    wider = mine is not None and (theirs is None or not theirs <= mine)
    if wider or target.anywhere() - actor.everywhere():
        return f"{user['username']} can do or see more than you can, so only an Administrator can change their account."
    return None


def tenant_ids(conn, user) -> set[int] | None:
    """The ids of the tenants this person's scope covers, whatever the current view needs (``None``: every
    client). For comparing two people's reach; pages list tenants with ``visible_tenants``. A grant their
    organisation hides from them now (``_organisation``) still counts: it would show again if they were
    disconnected from Microsoft."""
    a = access_of(user, conn)
    if has_request_context() and g.get("preview_tenant") and user is g.user:
        return {g.preview_tenant["id"]}
    if a.sees_all and not bearer.for_assistant():
        return None
    kept = _kept_from_assistant(conn)
    if (given := _given(conn, user)) is not None:
        return {tid for tid in given if not kept(tid)}
    ids = conn.execute("SELECT id FROM tenants") if a.sees_all else conn.execute(_GRANTED, _params(user, a))
    return {r[0] for r in ids if not kept(r[0])}


def sees_behind() -> Callable:
    """Which other clients' figures the person at the screen can open, for peer comparison
    (``benchmark.Benchmark.seen_by``): by measure and client id, or None for a client since deleted. It's their
    scope and what they may see on each client. An archived client counts as before, so archiving one changes
    nothing. Staff looking at a client's portal are still themselves (``client_portal.preview_gate``)."""
    user, a = g.get("previewer") or (g.user, current())
    if (granted := _given(g.db, user)) is None:
        granted = None if a.sees_all else {r[0] for r in g.db.execute(_GRANTED, _params(user, a))}
    if bearer.for_assistant():  # a client left out of AI assistants isn't behind any figure an assistant opens
        kept = _kept_from_assistant(g.db)
        every = granted if granted is not None else {r[0] for r in g.db.execute("SELECT id FROM tenants")}
        granted = {tid for tid in every if not kept(tid)}
    if (org := _organisation(user, a)) is not None:
        rows = g.db.execute("SELECT * FROM tenants").fetchall()
        granted = {t["id"] for t in rows if t["id"] in (granted or ()) and sso.directory_id(g.db, t) == org}
    return lambda measure, tenant_id: (granted is None or tenant_id in granted) and a.can(measure.area, tenant_id)


def unseen_client_accounts(conn, user) -> dict[int, str]:
    """Client accounts (id -> username) whose every client is outside this person's scope. Their names are the
    client's own people (jane@bravo.example), so pages that list accounts leave them out for whoever doesn't
    see every client."""
    mine = tenant_ids(conn, user)
    if mine is None:
        return {}
    grants: dict[int, set[int]] = {}
    names: dict[int, str] = {}
    for row in conn.execute(
        "SELECT u.id, u.username, ut.tenant_id FROM users u JOIN user_tenants ut ON ut.user_id = u.id"
        " WHERE u.role = 'client'"
    ):
        grants.setdefault(row["id"], set()).add(row["tenant_id"])
        names[row["id"]] = row["username"]
    return {uid: names[uid] for uid, tids in grants.items() if not tids & mine}


def can_see_tenant(conn, user, tenant_id: int) -> bool:
    if user is None:
        return False
    a = access_of(user, conn)
    if has_request_context() and g.get("preview_tenant") and user is g.user:
        return tenant_id == g.preview_tenant["id"]
    if _kept_from_assistant(conn)(tenant_id):
        return False
    if (given := _given(conn, user)) is not None:
        return tenant_id in given
    if (tid := _organisation(user, a)) is not None:
        tenant = conn.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
        if tenant is None or sso.directory_id(conn, tenant) != tid:
            return False
    if a.sees_all:
        return True
    return (
        conn.execute(f"SELECT 1 WHERE :tid IN ({_GRANTED})", {**_params(user, a), "tid": tenant_id}).fetchone()
        is not None
    )


def tenant_or_404(tenant_id: int):
    """The tenant, if this user may see it. An archived tenant is only there for someone who manages
    clients (to restore or delete). 403 when a capability the view needs is taken away on this client."""
    tenant, status, why = _refusal(tenant_id, g.get("needed") or (), request.endpoint, request.view_args)
    if status is not None:
        refused(why)
        abort(status)
    given_to_token([tenant_id])
    if (request.view_args or {}).get("tenant_id") == tenant_id:
        g.open_client = tenant  # the client this page is about: the menu names it
    return tenant


def given_to_token(tenant_ids) -> None:
    """Note that this request's API token is being given these clients' report data (``web/download_limits.py`` keeps
    it once the request has worked)."""
    if g.get("api_token") is not None and "export" in (g.get("needed") or ()):
        g.setdefault("api_given", set()).update(tenant_ids)


def _refusal(tenant_id: int, needed, endpoint=None, values=None) -> tuple[object, int | None, str]:
    """The tenant, and how ``tenant_or_404`` turns the signed-in person away from it for a view needing
    ``needed`` (the page ``endpoint`` with its URL ``values``): 404 or 403 and what to note, or None."""
    tenant = g.db.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
    if tenant is None or not can_see_tenant(g.db, g.user, tenant_id):
        return tenant, 404, f"tenant {tenant_id}"
    a = current()
    if tenant["archived_at"] and not a.can("clients.manage"):
        return tenant, 404, f"tenant {tenant_id} (archived)"
    if not a.can_all(needed, tenant_id):
        return tenant, 403, f"tenant {tenant_id}"
    if not _portal_allows(a, tenant_id, endpoint, values):
        return tenant, 404, f"tenant {tenant_id} (not in its client portal)"
    return tenant, None, ""


def refused(what: str = "") -> None:
    """Count a request the signed-in person wasn't allowed (a tenant they weren't granted, a staff page) in
    the activity log: one ``access_refused`` row per person, address and hour, naming the latest route.
    A stale bookmark can't flood the log, and a client probing other clients' tenants is visible to admins.
    The public demo's shared visitor is refused plenty by design and isn't recorded."""
    user = g.get("user")
    if user is None or "db" not in g or g.get("public_demo") or g.get("refusal_counted"):
        return
    g.refusal_counted = True  # once per request, however many layers refuse it
    detail = f"{request.method} {secret_tokens.redact(request.path)}" + (f" ({what})" if what else "")
    audit_counted(g.db, "access_refused", (request.remote_addr or "")[:64], user["username"], detail)


def safe_next(target: str | None, fallback: str | None = None) -> str:
    """Only allow same-site, path-only redirects (after sign-in, and back to the page a form came from).

    Browsers drop tabs and newlines from URLs and treat a backslash as a slash,
    so "/\t/evil.example" or "/\\evil.example" would leave the site; any control
    character, backslash, scheme or host is refused, and ``fallback`` (the
    dashboard by default) is used instead.
    """
    fallback = fallback or url_for("tenants.dashboard")
    if not target or len(target) > 2000 or not target.startswith("/") or target.startswith("//"):
        return fallback
    if "\\" in target or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in target):
        return fallback
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return fallback
    return target
