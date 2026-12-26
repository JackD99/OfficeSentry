"""Apps and consents: third-party apps, what they were granted, and app credential expiry."""

from __future__ import annotations

import base64
import binascii
from urllib.parse import urlsplit

from ..app_access import scopes_in
from ..graph import GraphError
from . import more_fields
from .base import Collector, RunContext, register

# Tenants that own Microsoft's first-party apps. cdc5aeea... owns e.g. Microsoft Graph Command Line Tools.
MICROSOFT_TENANTS = {
    "f8cdef31-a31e-4b4a-93e4-5f571e91255a",
    "72f988bf-86f1-41af-91ab-2d7cd011db47",
    "cdc5aeea-15c5-4db6-b079-fcadd2505dc2",
}
APP_LIMIT = 1000
ADDRESS_LIMIT = 50  # sign-in addresses kept for one registration; ``addressCount`` has them all

APP_FIELDS = (
    "id,appId,displayName,appOwnerOrganizationId,publisherName,verifiedPublisher,servicePrincipalType,accountEnabled,"
    "appRoleAssignmentRequired,homepage,passwordCredentials,keyCredentials"
)
# How people sign in to it. Never ``notes``, where people put passwords.
SIGN_ON_FIELDS = (
    "preferredSingleSignOnMode,loginUrl,disabledByMicrosoftStatus,notificationEmailAddresses,"
    "preferredTokenSigningKeyThumbprint,tags"
)
REGISTRATION_FIELDS = "id,appId,displayName,createdDateTime,signInAudience,passwordCredentials,keyCredentials"
# What a registration asks for, and where people may be sent back to once they've signed in.
ASKS_FIELDS = "requiredResourceAccess,web,spa,publicClient,isFallbackPublicClient"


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


def _thumbprint(key_id) -> str:
    """A certificate's thumbprint in capitals, from the base64 or the letters Microsoft sends."""
    text = key_id if isinstance(key_id, str) else ""
    if len(text) == 40 and all(c in "0123456789abcdefABCDEF" for c in text):
        return text.upper()
    try:
        return base64.b64decode(text, validate=True).hex().upper()
    except (binascii.Error, ValueError):
        return ""


def _mark_in_use(sp: dict, held: list[dict] | None) -> None:
    """Say which of several sign-in certificates an app uses, on each of them, when Microsoft names one it has."""
    chosen = _thumbprint(sp.get("preferredTokenSigningKeyThumbprint"))
    prints = {c.get("keyId"): _thumbprint(c.get("customKeyIdentifier")) for c in sp.get("keyCredentials") or []}
    if not held or not chosen or chosen not in prints.values():
        return
    for c in held:
        if c.get("usage") == "Sign":
            c["inUse"] = prints.get(c["keyId"]) == chosen


def _host(url) -> str | None:
    """The name of the site in an address, without the rest, which can hold a customer number or a key."""
    try:
        return urlsplit(url).hostname if isinstance(url, str) else None
    except ValueError:
        return None


def _sign_on(sp: dict) -> dict:
    """How people sign in to an app: its kind of single sign-on, the site it's on, whether Microsoft blocked it, who
    is told when its certificate runs out, and whether it's hidden from people."""
    emails, tags = sp.get("notificationEmailAddresses"), sp.get("tags")
    return {
        "signOn": sp.get("preferredSingleSignOnMode"),
        "signInHost": _host(sp.get("loginUrl")),
        "microsoftStatus": sp.get("disabledByMicrosoftStatus"),
        "told": [e for e in emails if isinstance(e, str)] if isinstance(emails, list) else None,
        "hidden": "HideApp" in tags if isinstance(tags, list) else None,
    }


def _bare(address: str) -> str:
    """A sign-in address without a name and password, a query or a fragment, any of which could hold a secret."""
    try:
        parts = urlsplit(address)
    except ValueError:
        return ""
    return parts._replace(netloc=parts.netloc.rpartition("@")[2], query="", fragment="").geturl()


def _asks(app: dict, names: dict[str, tuple[str | None, dict[str, str]]]) -> dict:
    """What a registration asks for and where it sends people. ``names`` has each service's name and the names of its
    permissions; one that isn't there keeps its ID."""
    wanted = []
    for service in app.get("requiredResourceAccess") or []:
        ref = service.get("resourceAppId")
        name, permissions = names.get(ref) or (None, {})
        wanted += [
            {
                "resource": name or ref,
                "permission": permissions.get(a.get("id"), a.get("id")),
                "named": a.get("id") in permissions,
                "alone": a.get("type") == "Role",  # by itself, with nobody signed in
            }
            for a in service.get("resourceAccess") or []
        ]
    web = app.get("web") or {}
    addresses = [
        {"kind": kind, "address": bare}
        for kind in ("web", "spa", "publicClient")
        for address in (app.get(kind) or {}).get("redirectUris") or []
        if isinstance(address, str) and (bare := _bare(address))
    ]
    implicit = web.get("implicitGrantSettings") or {}
    return {
        "asks": wanted,
        "addresses": addresses[:ADDRESS_LIMIT],
        "addressCount": len(addresses),
        "implicitAccess": implicit.get("enableAccessTokenIssuance"),
        "implicitId": implicit.get("enableIdTokenIssuance"),
        "publicClient": app.get("isFallbackPublicClient"),
    }


@register
class AppConsents(Collector):
    key = "app_consents"
    title = "Apps and consents"
    description = (
        "Third-party apps, how people sign in to them, the permissions granted to them, the secrets and certificates "
        "added to them here, and what the apps registered here ask for."
    )
    permissions = ("Application.Read.All", "Directory.Read.All")

    def collect(self, ctx: RunContext) -> None:
        sps, answered = more_fields.read(ctx, "/servicePrincipals", APP_FIELDS, SIGN_ON_FIELDS, **{"$top": "999"})
        sign_on = "preferredSingleSignOnMode" in answered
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
                **(_sign_on(sp) if sign_on else {}),
            }
            if sign_on:
                _mark_in_use(sp, by_id[sp["id"]]["credentials"])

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
        role_names: dict[str, dict[str, str]] = {}  # each service's permissions, by its ID and then theirs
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

        apps, answered = more_fields.read(ctx, "/applications", REGISTRATION_FIELDS, ASKS_FIELDS, **{"$top": "999"})
        named = self._services(ctx, apps, by_id, role_names) if "requiredResourceAccess" in answered else None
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
                        **(_asks(a, named) if named is not None else {}),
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

    def _services(
        self, ctx: RunContext, apps: list[dict], by_id: dict[str, dict], known: dict[str, dict[str, str]]
    ) -> dict[str, tuple[str | None, dict[str, str]]]:
        """The name and the permissions of each service a registration here asks for, by the service's app ID."""
        here = {sp["appId"]: (sid, sp["displayName"]) for sid, sp in by_id.items() if sp["appId"]}
        out = {}
        for ref in {r.get("resourceAppId") for a in apps for r in a.get("requiredResourceAccess") or []}:
            if ref in here:  # one that isn't was never connected, so nothing can be asked of it yet
                sid, name = here[ref]
                if sid not in known:
                    known[sid] = self._app_roles(ctx, sid)
                out[ref] = (name, known[sid])
        return out

    @staticmethod
    def _app_roles(ctx: RunContext, resource_id: str) -> dict[str, str]:
        """The names of a service's permissions, those it gives an app and those it gives through a person."""
        params = {"$select": "appRoles,oauth2PermissionScopes"}
        try:
            sp = ctx.graph.get(f"/servicePrincipals/{resource_id}", params=params)
        except GraphError as exc:
            ctx.missed("app service", exc)
            return {}
        roles = {r["id"]: r.get("value") or r.get("displayName") for r in sp.get("appRoles") or []}
        return {r["id"]: r.get("value") for r in sp.get("oauth2PermissionScopes") or []} | roles
