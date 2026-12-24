"""Apps that could hand out admin rights, and who owns them.

An app with the right permission can make anyone an admin with nobody signed in, and whoever owns the app can act as
it. This reads who holds those permissions on Microsoft Graph (``admin_routes.PERMISSION_POWERS``) from Microsoft
Graph's own side, one list that covers every kind of app, Azure's managed identities included; adds the apps that
Admin roles found holding an admin role; and reads the owners of those few apps, both of the app here and, when it
was registered here, of its registration. Needs Application.Read.All, asked for from the start.

What couldn't be read is stored, never left out quietly, so Routes to admin can say it wasn't checked.
"""

from __future__ import annotations

from .. import admin_routes
from ..admin_routes import CUT, FAILED, READ, WAITING
from ..entra import GRAPH_APP_ID
from ..graph import GraphError
from ..snapshot import TenantSnapshot
from ..text import plural
from ..values import text_or_none
from .base import Collector, RunContext, register
from .groups import OWNER_FIELDS, _owner

MAX_PAGES = 200  # 100 grants a page
APP_LIMIT = 200  # apps whose owners are read (one or two calls each)


@register
class AdminApps(Collector):
    key = admin_routes.COLLECTOR
    title = "Apps with admin power"
    description = "The apps that could give themselves or anyone else admin rights, and who owns each."
    permissions = ("Application.Read.All",)

    def collect(self, ctx: RunContext) -> None:
        snap = TenantSnapshot(ctx.conn, ctx.tenant)
        principals = {p["_id"]: p for p in snap.objects("app_consents", "service_principal") or []}
        registrations = {
            a["appId"]: a["_id"] for a in snap.objects("app_consents", "application") or [] if a.get("appId")
        }
        found, state = self._permitted(ctx, principals) if principals else ({}, WAITING)
        assignments = snap.objects("admin_roles", "role_assignment")
        for r in assignments or []:
            if admin_routes.is_app(r.get("principalType")) and admin_routes.matters(r) and r.get("principalId"):
                found.setdefault(r["principalId"], {"name": r.get("displayName"), "permissions": []})

        if len(found) > APP_LIMIT:
            ctx.warn(f"Read the owners of the first {APP_LIMIT} of {len(found)} apps with admin power")
        rows = []
        for n, (sid, app) in enumerate(sorted(found.items())):
            about = principals.get(sid, {})
            registration = registrations.get(about.get("appId"))
            owners = self._owners(ctx, sid, registration, app["name"]) if n < APP_LIMIT else None
            rows.append(
                (
                    sid,
                    {
                        "name": about.get("displayName") or app["name"],
                        "appId": about.get("appId"),
                        "registrationId": registration,
                        "kind": about.get("type"),
                        "publisher": about.get("verifiedPublisher") or about.get("publisherName"),
                        "microsoft": about.get("microsoft") is True,
                        "ownTenant": about.get("ownTenant") is True or registration is not None,
                        "enabled": about.get("accountEnabled") is not False,
                        "permissions": sorted(app["permissions"]),
                        "ownersRead": owners is not None,
                        "owners": owners or [],
                    },
                )
            )
        ctx.objects("admin_app", rows)
        ctx.objects(
            "admin_apps_status",
            [("status", {"permissions": state, "roles": WAITING if assignments is None else READ})],
        )

    @staticmethod
    def _permitted(ctx: RunContext, principals: dict[str, dict]) -> tuple[dict[str, dict], str]:
        """The apps that hold one of the permissions, by service principal, and how reading them went."""
        graph = next((pid for pid, p in principals.items() if p.get("appId") == GRAPH_APP_ID), None)
        if graph is None:
            ctx.warn("Microsoft Graph isn't among the client's apps, so who holds its permissions couldn't be read")
            return {}, FAILED
        try:
            offered = ctx.graph.get(f"/servicePrincipals/{graph}", params={"$select": "appRoles"}).get("appRoles") or []
            given = ctx.graph.get_all(f"/servicePrincipals/{graph}/appRoleAssignedTo", max_pages=MAX_PAGES)
        except GraphError as exc:
            ctx.warn(f"Couldn't read which apps could hand out admin rights: {exc.message}")
            return {}, FAILED
        names = {r.get("id"): r.get("value") for r in offered if r.get("value") in admin_routes.PERMISSION_POWERS}
        found: dict[str, dict] = {}
        for g in ctx.paged(given):
            sid, permission = text_or_none(g.get("principalId")), names.get(g.get("appRoleId"))
            if sid and permission:
                app = found.setdefault(sid, {"name": g.get("principalDisplayName"), "permissions": []})
                if permission not in app["permissions"]:
                    app["permissions"].append(permission)
        ctx.log(f"{plural(len(found), 'app')} could hand out admin rights through a permission")
        return found, CUT if given.truncated else READ

    @staticmethod
    def _owners(ctx: RunContext, sid: str, registration: str | None, name: str | None) -> list[dict] | None:
        """Everyone who owns the app here or its registration, once each. None when either couldn't be read."""
        paths = [f"/servicePrincipals/{sid}/owners"]
        if registration:
            paths.append(f"/applications/{registration}/owners")
        owners: dict[str, dict] = {}
        try:
            for path in paths:
                for o in ctx.paged(ctx.graph.get_all(path, params={"$select": OWNER_FIELDS})):
                    if text_or_none(o.get("id")):
                        owners.setdefault(o["id"], _owner(o))
        except GraphError as exc:
            ctx.warn(f"Couldn't read who owns {name or 'an app'}, which could hand out admin rights: {exc.message}")
            return None
        return list(owners.values())
