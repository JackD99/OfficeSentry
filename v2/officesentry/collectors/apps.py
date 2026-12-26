"""Apps and consents: third-party apps, what they were granted, and app credential expiry."""

from __future__ import annotations

from ..app_access import scopes_in
from ..graph import GraphError
from .base import Collector, RunContext, register

# Tenants that own Microsoft's first-party apps. cdc5aeea... owns e.g. Microsoft Graph Command Line Tools.
MICROSOFT_TENANTS = {
    "f8cdef31-a31e-4b4a-93e4-5f571e91255a",
    "72f988bf-86f1-41af-91ab-2d7cd011db47",
    "cdc5aeea-15c5-4db6-b079-fcadd2505dc2",
}
APP_LIMIT = 1000


HELD = (("secret", "passwordCredentials"), ("certificate", "keyCredentials"))


def _credentials(app: dict) -> list[dict]:
    out = []
    for kind, key in HELD:
        for c in app.get(key) or []:
            out.append(
                {
                    "type": kind,
                    "displayName": c.get("displayName"),
                    "startDateTime": c.get("startDateTime"),
                    "endDateTime": c.get("endDateTime"),
                    "keyId": c.get("keyId"),
                }
            )
    return out


def _added_here(sp: dict) -> list[dict] | None:
    """The secrets and certificates added to an app inside this client, apart from its maker's own: what each is, its
    ID and its dates, never a value, a hint of one or the certificate itself. None when Microsoft didn't list them, so
    that isn't taken for "none". A certificate the app signs people in with (SAML) says so in ``usage``."""
    if not all(isinstance(sp.get(key), list) for _, key in HELD):
        return None
    return [
        {
            "type": kind,
            "keyId": c.get("keyId"),
            "startDateTime": c.get("startDateTime"),
            "endDateTime": c.get("endDateTime"),
            **({"usage": c.get("usage")} if kind == "certificate" else {}),
        }
        for kind, key in HELD
        for c in sp[key]
        if isinstance(c, dict)
    ]


@register
class AppConsents(Collector):
    key = "app_consents"
    title = "Apps and consents"
    description = (
        "Third-party apps, the permissions granted to them, the secrets and certificates added to them here, and app "
        "secrets or certificates expiring."
    )
    permissions = ("Application.Read.All", "Directory.Read.All")

    def collect(self, ctx: RunContext) -> None:
        sps = ctx.paged(
            ctx.graph.get_all(
                "/servicePrincipals",
                params={
                    "$select": "id,appId,displayName,appOwnerOrganizationId,publisherName,verifiedPublisher,"
                    "servicePrincipalType,accountEnabled,appRoleAssignmentRequired,homepage,passwordCredentials,keyCredentials",
                    "$top": "999",
                },
            )
        )
        by_id = {}
        for sp in sps:
            by_id[sp["id"]] = {
                "appId": sp.get("appId"),
                "displayName": sp.get("displayName"),
                "publisherName": sp.get("publisherName"),
                "verifiedPublisher": (sp.get("verifiedPublisher") or {}).get("displayName"),
                "ownerTenant": sp.get("appOwnerOrganizationId"),
                "microsoft": sp.get("appOwnerOrganizationId") in MICROSOFT_TENANTS,
                "ownTenant": sp.get("appOwnerOrganizationId") == ctx.tenant.get("tenant_ref"),
                "type": sp.get("servicePrincipalType"),
                "accountEnabled": sp.get("accountEnabled"),
                "assignmentRequired": sp.get("appRoleAssignmentRequired"),  # only who it was given to may sign in
                "credentials": _added_here(sp),
            }

        grants = ctx.paged(ctx.graph.get_all("/oauth2PermissionGrants", params={"$top": "999"}))
        ctx.objects(
            "delegated_grant",
            [
                (
                    g["id"],
                    {
                        "clientId": g.get("clientId"),
                        "consentType": g.get("consentType"),
                        "principalId": g.get("principalId"),
                        "resourceId": g.get("resourceId"),
                        "resource": (by_id.get(g.get("resourceId")) or {}).get("displayName"),
                        "scopes": scopes_in(g.get("scope")),
                    },
                )
                for g in grants
            ],
        )

        third_party = [sid for sid, sp in by_id.items() if not sp["microsoft"] and sp["type"] == "Application"]
        if len(third_party) > APP_LIMIT:
            ctx.warn(f"Read application permissions for the first {APP_LIMIT} of {len(third_party)} apps")
            for sid in third_party[APP_LIMIT:]:
                by_id[sid]["permissionsUnread"] = True
            third_party = third_party[:APP_LIMIT]
        role_names: dict[str, dict[str, str]] = {}
        rows = []
        for sid in third_party:
            try:
                assignments = ctx.paged(ctx.graph.get_all(f"/servicePrincipals/{sid}/appRoleAssignments"))
            except GraphError as exc:
                ctx.log(f"Could not read permissions for {by_id[sid]['displayName']}: {exc.message}", "warning")
                ctx.missed("app", exc)
                by_id[sid]["permissionsUnread"] = True  # so nothing reads it as an app with none
                continue
            for a in assignments:
                rid = a.get("resourceId")
                if rid not in role_names:
                    role_names[rid] = self._app_roles(ctx, rid)
                rows.append(
                    (
                        a["id"],
                        {
                            "clientId": sid,
                            "resourceId": rid,
                            "resource": a.get("resourceDisplayName"),
                            "permission": role_names[rid].get(a.get("appRoleId"), a.get("appRoleId")),
                            "createdDateTime": a.get("createdDateTime"),
                        },
                    )
                )
        ctx.objects("app_permission", rows)
        ctx.objects("service_principal", list(by_id.items()))

        apps = ctx.paged(
            ctx.graph.get_all(
                "/applications",
                params={
                    "$select": "id,appId,displayName,createdDateTime,signInAudience,passwordCredentials,keyCredentials",
                    "$top": "999",
                },
            )
        )
        ctx.objects(
            "application",
            [
                (
                    a["id"],
                    {
                        "appId": a.get("appId"),
                        "displayName": a.get("displayName"),
                        "createdDateTime": a.get("createdDateTime"),
                        "audience": a.get("signInAudience"),  # who may sign in to it: this organisation or others
                        "credentials": _credentials(a),
                    },
                )
                for a in apps
            ],
        )

        ctx.metric(
            "apps.third_party", sum(1 for sp in by_id.values() if not sp["microsoft"] and sp["type"] == "Application")
        )
        ctx.metric("apps.application_permissions", len(rows))
        ctx.metric("apps.tenant_wide_delegated_grants", sum(g.get("consentType") == "AllPrincipals" for g in grants))

    @staticmethod
    def _app_roles(ctx: RunContext, resource_id: str) -> dict[str, str]:
        try:
            sp = ctx.graph.get(f"/servicePrincipals/{resource_id}", params={"$select": "appRoles"})
        except GraphError as exc:
            ctx.missed("app service", exc)
            return {}
        return {r["id"]: r.get("value") or r.get("displayName") for r in sp.get("appRoles") or []}
