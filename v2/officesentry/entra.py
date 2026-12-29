"""Creating the Office Sentry app registration (one-time, interactive).

The app is multi-tenant and read-only. Each client tenant is added by an admin
of that tenant opening the admin-consent link; no per-tenant app is created.
The audit log (``auditlog/``) is a second app made the same way, with
only ActivityFeed.Read (``AUDIT_PERMISSIONS``). So is the Defender app
(``defender_app.py``), with four read permissions on Defender for Endpoint
(``DEFENDER_PERMISSIONS``): Microsoft's consent page always asks for everything
an app lists, for every API, and refuses the lot in a tenant that has never had
one of them. In the shared app they would stop a client without Defender for
Endpoint approving anything at all.

Each national cloud (GCC High, DoD, China; see ``clouds.py``) is a separate
Entra ID: an app registered in one can't sign in to another, so a tenant in one
of them needs Office Sentry's app registered in that cloud too. ``create-app
--cloud gcc_high`` (and so on) creates it there.

Creation signs in with the device-code flow using Microsoft's public
"Microsoft Graph Command Line Tools" client, so no extra app is needed for it.
The CLI runs that flow with MSAL (``device_code_token``); the portal's setup
wizard (``app_setup.py``) runs it one step per page request
(``start_device_sign_in``, ``poll_device_sign_in``), since the page checks back
every few seconds and each check may reach a different portal process. Both ask
for the same single delegated scope (``setup_scope``) and create the same app.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlencode

import jwt
import requests

from . import clouds
from .certs import key_credential

GRAPH_APP_ID = "00000003-0000-0000-c000-000000000000"
EXCHANGE_APP_ID = "00000002-0000-0ff1-ce00-000000000000"  # Office 365 Exchange Online
SHAREPOINT_APP_ID = "00000003-0000-0ff1-ce00-000000000000"  # Office 365 SharePoint Online
PURVIEW_APP_ID = "00000007-0000-0ff1-ce00-000000000000"  # Microsoft Exchange Online Protection
DEFENDER_APP_ID = "fc780465-2017-40d4-a0c5-307022471b92"  # WindowsDefenderATP (Defender for Endpoint)
GRAPH_CLI_CLIENT_ID = "14d82eec-204b-4c2f-b7e8-296a70dab67e"

# The complete set of application permissions Office Sentry requests.
# Every one is read-only. Adding one later means every tenant must re-consent,
# so new ones are released together in a batch (``permission_batch.BATCHES``)
# that covers the reporting roadmap, not only today's collectors.
GRAPH_PERMISSIONS: dict[str, str] = {
    "Organization.Read.All": "Tenant details and subscriptions",
    "User.Read.All": "Users, licences, password age",
    "Directory.Read.All": "Groups, roles, guests, domains",
    "AuditLog.Read.All": "Sign-in activity and audit logs",
    "Reports.Read.All": "Usage and MFA registration reports",
    "Policy.Read.All": "Conditional Access and authorization policies",
    "RoleManagement.Read.Directory": "Admin role holders and PIM",
    "UserAuthenticationMethod.Read.All": "Registered MFA methods",
    "Application.Read.All": "App registrations, consents, secret expiry",
    "SecurityEvents.Read.All": "Secure Score",
    "IdentityRiskyUser.Read.All": "Risky users (Entra ID P2)",
    "DeviceManagementManagedDevices.Read.All": "Intune device compliance",
    "SharePointTenantSettings.Read.All": "SharePoint sharing settings",
    "Sites.Read.All": "Which files are shared, and with whom, and what fills the storage. It would allow opening files "
    "too; Office Sentry never does",
    "MailboxSettings.Read": "Inbox rules",
    # Added in 2.2 (permission_batch.BATCHES)
    "Channel.ReadBasic.All": "Teams channels: standard, private and shared",
    "ChannelMember.Read.All": "Who is in each private and shared channel, guests included",
    "TeamsAppInstallation.ReadForTeam.All": "Apps added to each team",
    "ReportSettings.Read.All": "Whether usage reports hide people's names",
    "PrivilegedEligibilitySchedule.Read.AzureADGroup": "Who can activate membership of a privileged group (PIM)",
    "BitlockerKey.ReadBasic.All": "Whether a device's BitLocker recovery key is saved (never the key)",
    "DeviceManagementConfiguration.Read.All": "Intune configuration and compliance policies",
    "DeviceManagementApps.Read.All": "Intune app protection policies and managed apps",
    # Added in 2.4 (permission_batch.BATCHES)
    "DeviceLocalCredential.ReadBasic.All": "Whether a computer's local admin password is backed up (never the "
    "password)",
    "SecurityAlert.Read.All": "Microsoft Defender alerts",
    "SecurityIncident.Read.All": "Microsoft Defender incidents",
    "ServiceHealth.Read.All": "Microsoft 365 service health: outages and advisories",
    "ServiceMessage.Read.All": "Microsoft 365 message centre: upcoming changes",
    # Added in 2.6 (permission_batch.BATCHES)
    "AgentIdentity.Read.All": "AI agents with their own identity in Entra ID (Entra Agent ID)",
    # Added in 2.8 (permission_batch.BATCHES)
    "IdentityRiskEvent.Read.All": "Risk detections: why Entra ID Protection flagged a sign-in or an account",
    "AccessReview.Read.All": "Access reviews: which run, who reviews and what they decided",
    "PrivilegedAssignmentSchedule.Read.AzureADGroup": "Whether membership of a privileged group is permanent or "
    "time-limited (PIM)",
    "DeviceManagementRBAC.Read.All": "Intune admin roles and the groups that hold them",
    "AttackSimulation.Read.All": "Phishing simulations and training (Attack simulation training)",
    "DeviceManagementServiceConfig.Read.All": "Windows Autopilot devices and Intune enrolment settings",
    "CloudPC.Read.All": "Windows 365 Cloud PCs",
    # Added in 2.10 (permission_batch.BATCHES)
    "TeamsTelephoneNumber.Read.All": "Teams phone numbers and who has each one",
    # Microsoft's page for the call logs names only CallRecords.Read.All, which reads every call and meeting record.
    # Never ask for that one: this is the narrow permission for the same logs.
    "CallRecord-PstnCalls.Read.All": "Teams call logs: calls to and from outside phone numbers, for monthly totals",
}

# Exchange Online admin API (read-only cmdlets only; see exchange.py). Each
# tenant must also give the app the Global Reader role for Exchange to answer.
EXCHANGE_PERMISSIONS: dict[str, str] = {
    "Exchange.ManageAsApp": "Mailbox forwarding, permissions and mail settings (read-only cmdlets)",
}

# SharePoint's own API, for what Graph doesn't offer: SharePoint group members and which lists have
# permissions of their own. Its Sites.Read.All is a different permission from Graph's of the same name.
SHAREPOINT_PERMISSIONS: dict[str, str] = {
    "Sites.Read.All": "Who is in each SharePoint site's own groups, and which lists have permissions of their own. It "
    "would allow opening files too; Office Sentry never does",
}


# Microsoft Purview's commands (Security & Compliance PowerShell's), on "Microsoft Exchange Online Protection".
# Microsoft offers nothing narrower: what keeps it read-only is the app's Global Reader role and
# ``purview.READ_ONLY_CMDLETS``.
PURVIEW_PERMISSIONS: dict[str, str] = {
    "Exchange.ManageAsApp": "Data loss, sensitivity label, retention and alert rules in Microsoft Purview "
    "(read-only commands)",
}
# Its ID, from Microsoft's documentation ("App-only authentication in Exchange Online PowerShell and Security &
# Compliance PowerShell"): the same in every tenant and cloud, for an MSP whose own tenant doesn't have the service.
PURVIEW_ROLE_ID = "455e5cd2-84e8-4751-8344-5672145dfa17"


@dataclass(frozen=True)
class Resource:
    app_id: str
    name: str  # as Microsoft shows it on the consent screen and under API permissions
    short: str  # put before a permission's name when it isn't Microsoft Graph's
    permissions: dict[str, str]


RESOURCES = (
    Resource(GRAPH_APP_ID, "Microsoft Graph", "", GRAPH_PERMISSIONS),
    Resource(EXCHANGE_APP_ID, "Office 365 Exchange Online", "", EXCHANGE_PERMISSIONS),
    Resource(SHAREPOINT_APP_ID, "Office 365 SharePoint Online", "SharePoint ", SHAREPOINT_PERMISSIONS),
    Resource(PURVIEW_APP_ID, "Microsoft Exchange Online Protection", "Purview ", PURVIEW_PERMISSIONS),
)

# The audit log (auditlog/) is a separate app with exactly one permission, approved per client. It isn't
# in RESOURCES: the shared app never asks for it, so no client is asked to approve it there.
MANAGEMENT_APP_ID = "c5393580-f805-4401-95e8-94b7a6ef2fc2"  # Office 365 Management APIs
AUDIT_PERMISSIONS: dict[str, str] = {
    "ActivityFeed.Read": "The Microsoft 365 audit log: who deleted, downloaded or shared files, who opened "
    "someone else's mailbox and who created mail rules",
}

# The Defender app (defender_app.py) is separate too, so not in RESOURCES either: only clients with Defender for
# Endpoint are asked to approve it.
DEFENDER_PERMISSIONS: dict[str, str] = {
    "Machine.Read.All": "Devices in Defender for Endpoint",
    "Software.Read.All": "The software on each device, and when support for it ends",
    "Vulnerability.Read.All": "Known weaknesses in that software",
    "SecurityRecommendation.Read.All": "What Defender recommends updating",
}
DEFENDER_RESOURCE = Resource(DEFENDER_APP_ID, "WindowsDefenderATP", "Defender ", DEFENDER_PERMISSIONS)


def label(app_id: str, name: str) -> str:
    """How Office Sentry names a permission: Graph's and Exchange's by their own name, SharePoint's as
    "SharePoint Sites.Read.All" so it isn't mistaken for Graph's permission of the same name, and Purview's and
    Defender for Endpoint's the same way ("Purview Exchange.ManageAsApp", "Defender Machine.Read.All")."""
    resource = next((r for r in (*RESOURCES, DEFENDER_RESOURCE) if r.app_id == (app_id or "").lower()), None)
    return f"{resource.short}{name}" if resource else name


# Every permission the app asks for, by label -> (resource, name, why), in the order pages list them.
PERMISSIONS: dict[str, tuple[Resource, str, str]] = {
    label(r.app_id, name): (r, name, why) for r in RESOURCES for name, why in r.permissions.items()
}
# Permissions a released version asked for and this one doesn't, by label. A client that approved one still has it,
# and that's no sign of a break-in (``own_app``). One taken out of the lists above goes here.
NO_LONGER_ASKED: frozenset[str] = frozenset()
_BY_LOWER = {name.lower(): name for name in PERMISSIONS}


def canonical(name: str) -> str:
    """``name`` (a label, as ``label`` gives it) spelled as Office Sentry spells it when it's one Office Sentry
    asks for, else as it is. Microsoft matches permission names without regard to case, and a tenant or an app
    registration can carry a spelling that differs from the documentation's only in case."""
    return _BY_LOWER.get((name or "").lower(), name)


def admin_consent_url(client_id: str, tenant_ref: str, redirect_uri: str, state: str, cloud: str | None = None) -> str:
    """The admin-consent link, on the sign-in host of the tenant's cloud."""
    query = urlencode({"client_id": client_id, "redirect_uri": redirect_uri, "state": state})
    return f"{clouds.get(cloud).login}/{tenant_ref}/adminconsent?{query}"


# Permissions some national cloud doesn't offer (``clouds.Cloud.no_permissions``): an app registered there asks
# for everything else rather than failing.
NOT_EVERYWHERE = frozenset(p for c in clouds.CLOUDS.values() for p in c.no_permissions)


def _resource(sp: dict, app_id: str, wanted: dict[str, str]) -> dict:
    # Matched without regard to case, as Microsoft matches them: Graph's own role is BitlockerKey.ReadBasic.All.
    roles = {
        (r.get("value") or "").lower(): r["id"]
        for r in sp.get("appRoles", [])
        if "Application" in r.get("allowedMemberTypes", [])
    }
    everywhere = {p.lower() for p in NOT_EVERYWHERE}
    missing = sorted(n for n in wanted if n.lower() not in roles and n.lower() not in everywhere)
    if missing:
        raise ValueError(f"{app_id} does not offer these permissions: {', '.join(missing)}")
    return {
        "resourceAppId": app_id,
        "resourceAccess": [
            {"id": roles[name.lower()], "type": "Role"} for name in sorted(wanted) if name.lower() in roles
        ],
    }


def required_resource_access(
    graph_sp: dict, exchange_sp: dict | None = None, sharepoint_sp: dict | None = None, purview_sp: dict | None = None
) -> list[dict]:
    """Build ``requiredResourceAccess`` from the resource service principals' app roles."""
    access = [_resource(graph_sp, GRAPH_APP_ID, GRAPH_PERMISSIONS)]
    if exchange_sp is not None:
        access.append(_resource(exchange_sp, EXCHANGE_APP_ID, EXCHANGE_PERMISSIONS))
    if sharepoint_sp is not None:
        access.append(_resource(sharepoint_sp, SHAREPOINT_APP_ID, SHAREPOINT_PERMISSIONS))
    if purview_sp is not None:
        access.append(_resource(purview_sp, PURVIEW_APP_ID, PURVIEW_PERMISSIONS))
    return access


def merged_resource_access(current: list[dict], wanted: list[dict]) -> tuple[list[dict], int]:
    """An app's ``requiredResourceAccess`` with everything in ``wanted`` added, and how many permissions that
    added. Whatever the app already asks for stays, so nothing someone added by hand is taken away; the client
    settings page names permissions beyond Office Sentry's (``tenant_health.extra_permissions``)."""
    merged = [
        {"resourceAppId": r.get("resourceAppId"), "resourceAccess": list(r.get("resourceAccess") or [])}
        for r in current or []
    ]
    added = 0
    for want in wanted:
        entry = next((m for m in merged if (m["resourceAppId"] or "").lower() == want["resourceAppId"]), None)
        if entry is None:
            entry = {"resourceAppId": want["resourceAppId"], "resourceAccess": []}
            merged.append(entry)
        have = {(a.get("id"), a.get("type")) for a in entry["resourceAccess"]}
        for access in want["resourceAccess"]:
            if (access["id"], access["type"]) not in have:
                entry["resourceAccess"].append(access)
                added += 1
    return merged, added


def setup_scope(cloud: str | None = None) -> str:
    """The one delegated permission creating the app needs: making an app registration in the MSP's tenant."""
    return f"{clouds.get(cloud).graph}/Application.ReadWrite.All"


def device_code_token(tenant: str, say: Callable[[str], None], cloud: str | None = None) -> str:
    """The command line's device sign-in (create-app, update-app), waiting for the admin. Raises ``SignInError``
    in words for people when Microsoft can't be reached or refuses."""
    import msal

    c = clouds.get(cloud)
    try:
        app = msal.PublicClientApplication(GRAPH_CLI_CLIENT_ID, authority=f"{c.login}/{tenant}")
        flow = app.initiate_device_flow(scopes=[setup_scope(c.key)])
        if "user_code" not in flow:
            raise SignInError(_sign_in_problem(flow))
        say(flow["message"])
        result = app.acquire_token_by_device_flow(flow)
    except requests.RequestException as exc:
        raise SignInError(UNREACHABLE) from exc
    except msal.exceptions.MsalServiceError as exc:  # an error status MSAL didn't expect, such as a 503
        raise SignInError("Microsoft's sign-in service isn't working right now. Try again in a few minutes.") from exc
    except ValueError as exc:  # MSAL couldn't read the tenant's sign-in settings: Microsoft has no such tenant
        raise SignInError(
            f"Microsoft doesn't know the tenant {tenant}. Give --tenant your tenant's ID or a domain it owns, "
            "such as contoso.onmicrosoft.com."
        ) from exc
    if "access_token" not in result:
        raise SignInError(_sign_in_problem(result))
    return result["access_token"]


def create_app_registration(
    token: str,
    cert_pem: str,
    redirect_uri: str,
    display_name: str = "Office Sentry (read-only)",
    session: requests.Session | None = None,
    cloud: str | None = None,
    kind: str = "main",
) -> dict:
    """Create the multi-tenant app in the MSP's own tenant (in ``cloud``). Returns the application. ``kind``
    (``app_connections.kind``) "audit" makes the audit log app instead, asking only for ActivityFeed.Read,
    and "defender" the Defender app, asking only for ``DEFENDER_PERMISSIONS``."""
    http = session or requests.Session()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    base = f"{clouds.get(cloud).graph}/v1.0"
    body = {
        "displayName": display_name,
        "signInAudience": "AzureADMultipleOrgs",
        "web": {"redirectUris": [redirect_uri]},
        "requiredResourceAccess": ACCESS_FOR[kind](http, headers, base),
        "keyCredentials": [key_credential(cert_pem)],
        # Nobody can add a secret or certificate to it in a client's own tenant, where we never put any (``own_app``).
        "servicePrincipalLockConfiguration": {"isEnabled": True, "allProperties": True},
    }
    resp = http.post(f"{base}/applications", headers=headers, json=body, timeout=60)
    resp.raise_for_status()
    return resp.json()


def _resource_sp(http: requests.Session, headers: dict, base: str, app_id: str) -> dict:
    resp = http.get(
        f"{base}/servicePrincipals",
        headers=headers,
        params={"$filter": f"appId eq '{app_id}'", "$select": "id,appRoles"},
        timeout=60,
    )
    resp.raise_for_status()
    found = resp.json().get("value") or []
    if not found:
        raise ValueError(f"{app_id} isn't in the signed-in tenant")
    return found[0]


def _wanted_access(http: requests.Session, headers: dict, base: str) -> list[dict]:
    """``requiredResourceAccess`` for every permission Office Sentry asks for, from the resources' app roles in
    the signed-in tenant (each permission's ID is the same everywhere, but reading them keeps this honest)."""
    return required_resource_access(
        _resource_sp(http, headers, base, GRAPH_APP_ID),
        _resource_sp(http, headers, base, EXCHANGE_APP_ID),
        _resource_sp(http, headers, base, SHAREPOINT_APP_ID),
        _purview_sp(http, headers, base),
    )


def _purview_sp(http: requests.Session, headers: dict, base: str) -> dict:
    """Purview's app roles in the signed-in tenant, or its one documented role when the MSP's own tenant doesn't have
    the service (no Exchange, say): that says nothing about its clients, and mustn't stop the app being made."""
    try:
        return _resource_sp(http, headers, base, PURVIEW_APP_ID)
    except ValueError:
        role = {"id": PURVIEW_ROLE_ID, "value": "Exchange.ManageAsApp", "allowedMemberTypes": ["Application"]}
        return {"appRoles": [role]}


def _audit_access(http: requests.Session, headers: dict, base: str) -> list[dict]:
    """The add-on's one permission, ActivityFeed.Read on the Office 365 Management APIs."""
    return [_resource(_resource_sp(http, headers, base, MANAGEMENT_APP_ID), MANAGEMENT_APP_ID, AUDIT_PERMISSIONS)]


def _defender_access(http: requests.Session, headers: dict, base: str) -> list[dict]:
    """The Defender app's permissions, all on Defender for Endpoint's own API."""
    return [_resource(_resource_sp(http, headers, base, DEFENDER_APP_ID), DEFENDER_APP_ID, DEFENDER_PERMISSIONS)]


ACCESS_FOR = {"main": _wanted_access, "audit": _audit_access, "defender": _defender_access}


@dataclass(frozen=True)
class Updated:
    object_id: str
    display_name: str
    added: int  # permissions the app didn't ask for before
    # How many of the Defender app's own it no longer asks for. None: they're still there, or that wasn't looked at.
    removed: int | None = None


def without_defenders(current: list[dict], roles: set[str]) -> tuple[list[dict], int]:
    """An app's ``requiredResourceAccess`` without the Defender app's permissions, whose IDs are ``roles``, and how many
    that took off. Any other permission on Defender's API stays: somebody added it for a reason of their own."""
    kept, removed = [], 0
    for r in current:
        access = list(r.get("resourceAccess") or [])
        if (r.get("resourceAppId") or "").lower() == DEFENDER_APP_ID:
            left = [a for a in access if not (a.get("type") == "Role" and a.get("id") in roles)]
            removed += len(access) - len(left)
            if access and not left:
                continue
            access = left
        kept.append({**r, "resourceAccess": access})
    return kept, removed


def _take_defenders_off(http, headers: dict, base: str, current: list[dict]) -> tuple[list[dict], int | None]:
    if not any((r.get("resourceAppId") or "").lower() == DEFENDER_APP_ID for r in current):
        return current, 0
    try:
        (wanted,) = _defender_access(http, headers, base)
    except ValueError:  # Defender's API isn't in the signed-in tenant, so nothing says which permission is which
        return current, None
    return without_defenders(current, {a["id"] for a in wanted["resourceAccess"]})


def update_app_permissions(
    token: str,
    client_id: str,
    session: requests.Session | None = None,
    cloud: str | None = None,
    drop_defender: bool = False,
) -> Updated:
    """Add every permission Office Sentry asks for to its existing app registration in the MSP's own tenant,
    keeping what the app already asks for. With ``drop_defender``, the Defender app's four permissions are taken off
    it: Microsoft refuses the whole approval of a client that never had Defender while the main app asks for them.
    Only the MSP's app changes: each client then approves the new permissions with its consent link."""
    http = session or requests.Session()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    base = f"{clouds.get(cloud).graph}/v1.0"
    resp = http.get(
        f"{base}/applications",
        headers=headers,
        params={"$filter": f"appId eq '{client_id}'", "$select": "id,appId,displayName,requiredResourceAccess"},
        timeout=60,
    )
    resp.raise_for_status()
    apps = resp.json().get("value") or []
    if not apps:
        raise AppNotFound(client_id)
    app = apps[0]
    asks, removed = app.get("requiredResourceAccess") or [], None
    if drop_defender:
        asks, removed = _take_defenders_off(http, headers, base, asks)
    merged, added = merged_resource_access(asks, _wanted_access(http, headers, base))
    if added or removed:
        resp = http.patch(
            f"{base}/applications/{app['id']}", headers=headers, json={"requiredResourceAccess": merged}, timeout=60
        )
        resp.raise_for_status()
    return Updated(app["id"], app.get("displayName") or "", added, removed)


class AppNotFound(Exception):
    """The signed-in tenant has no app registration with this client ID."""


# -- Device sign-in, one step per request (the portal's setup wizard) ------------------------------------

DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
_AADSTS = re.compile(r"AADSTS(\d+)")

# Sign-in failures people hit when creating the app, by AADSTS code or OAuth error -> what to do.
SIGN_IN_PROBLEMS = {
    "authorization_declined": "Sign-in was cancelled on Microsoft's page. Start again when you're ready.",
    "expired_token": "The code expired before sign-in finished. Start again to get a new code.",
    "bad_verification_code": "Microsoft no longer recognises this code. Start again to get a new one.",
    "53003": "A Conditional Access policy in your tenant blocked this sign-in. It may block signing in with a code, "
    "or want something this sign-in didn't have, such as a managed device or a known location. The sign-in log in "
    "Entra names the policy. Ask whoever manages it to let this account through for a few minutes, or create the "
    "app by hand.",
    "50020": "That account isn't in the tenant you named. Sign in with an account of your own (the MSP's) "
    'tenant, or leave the tenant on "Any tenant" under More options.',
    "90002": "Microsoft doesn't know that tenant. Check the domain or Directory (tenant) ID under More options.",
    "50059": "Microsoft couldn't tell which tenant to use. Enter your tenant's domain under More options.",
    "65001": "The sign-in needs consent to create app registrations. Sign in as a Global Administrator, "
    "Application Administrator or Cloud Application Administrator and accept the prompt.",
    "50076": "Your tenant wants a second sign-in step that this sign-in couldn't do. Start again and complete "
    "it on Microsoft's page.",
    "700016": "Microsoft's sign-in app isn't available in this tenant. Create the app by hand instead.",
}


class SignInError(Exception):
    """Creating the app can't go on; the message says why in words for people."""


UNREACHABLE = (
    "Office Sentry couldn't reach Microsoft's sign-in service. Check the server can reach the internet, then try again."
)


@dataclass(frozen=True)
class DeviceCode:
    device_code: str  # secret: whoever holds it can collect the token once the admin signs in
    user_code: str  # what the admin types on Microsoft's page
    verification_uri: str
    expires_in: int  # seconds
    interval: int  # seconds Microsoft wants between checks


@dataclass(frozen=True)
class Poll:
    token: str | None = None  # the access token, once the admin has signed in
    slower: bool = False  # Microsoft asked us to check less often


def _sign_in_problem(body: dict) -> str:
    error = str(body.get("error") or "")
    description = str(body.get("error_description") or "")
    code = _AADSTS.search(description)
    for key in (code.group(1) if code else None, error):
        if key in SIGN_IN_PROBLEMS:
            return SIGN_IN_PROBLEMS[key]
    first = description.split("\r\n", 1)[0].split("\n", 1)[0].strip()
    return f"Microsoft refused the sign-in: {first or error or 'no reason given'}."


def _json(resp: requests.Response) -> dict:
    try:
        body = resp.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def start_device_sign_in(
    tenant: str = "organizations",
    cloud: str | None = None,
    session: requests.Session | None = None,
    scope: str | None = None,
) -> DeviceCode:
    """Ask Microsoft for a device code. Only ``setup_scope`` (or the ``scope`` given, for the staff sign-in app)
    is requested: no refresh token, no profile."""
    http = session or requests.Session()
    try:
        resp = http.post(
            f"{clouds.get(cloud).login}/{tenant}/oauth2/v2.0/devicecode",
            data={"client_id": GRAPH_CLI_CLIENT_ID, "scope": scope or setup_scope(cloud)},
            timeout=30,
        )
    except requests.RequestException as exc:
        raise SignInError(UNREACHABLE) from exc
    body = _json(resp)
    if not resp.ok or "device_code" not in body or "user_code" not in body:
        raise SignInError(_sign_in_problem(body))
    return DeviceCode(
        body["device_code"],
        body["user_code"],
        body.get("verification_uri") or "",
        int(body.get("expires_in") or 900),
        int(body.get("interval") or 5),
    )


def poll_device_sign_in(
    device_code: str, tenant: str = "organizations", cloud: str | None = None, session: requests.Session | None = None
) -> Poll:
    """Ask Microsoft once whether the admin has signed in. Raises ``SignInError`` when it can't go on, and
    ``requests.RequestException`` when Microsoft didn't answer (worth asking again)."""
    http = session or requests.Session()
    resp = http.post(
        f"{clouds.get(cloud).login}/{tenant}/oauth2/v2.0/token",
        data={"grant_type": DEVICE_GRANT, "client_id": GRAPH_CLI_CLIENT_ID, "device_code": device_code},
        timeout=30,
    )
    body = _json(resp)
    if resp.ok and body.get("access_token"):
        return Poll(token=body["access_token"])
    if body.get("error") == "authorization_pending":
        return Poll()
    if body.get("error") == "slow_down":
        return Poll(slower=True)
    raise SignInError(_sign_in_problem(body))


def token_tenant(token: str) -> str | None:
    """The tenant an access token was issued in, for showing and prefilling. The token isn't verified here;
    nothing trusts this value, and Microsoft checks the token itself when it's used."""
    try:
        tid = jwt.decode(token, options={"verify_signature": False}).get("tid")
    except jwt.PyJWTError:
        return None
    return tid.lower() if isinstance(tid, str) and re.fullmatch(r"[0-9a-fA-F-]{36}", tid) else None


def create_problem(exc: requests.RequestException) -> str:
    """Why creating the app registration failed, in words for people."""
    resp = getattr(exc, "response", None)
    if resp is None:
        return "Office Sentry couldn't reach Microsoft Graph to create the app. Try again."
    error = _json(resp).get("error")
    message = str(error.get("message") or "") if isinstance(error, dict) else ""
    if resp.status_code in (401, 403):
        return (
            "That account can't create app registrations. Sign in as a Global Administrator, Application "
            "Administrator or Cloud Application Administrator of your own tenant and start again."
        )
    return f"Microsoft wouldn't create the app ({resp.status_code}): {message or 'no reason given'}."


def update_problem(exc: requests.RequestException) -> str:
    """Why updating the app registration's permissions failed, in words for people."""
    resp = getattr(exc, "response", None)
    if resp is None:
        return "Office Sentry couldn't reach Microsoft Graph to update the app. Try again."
    error = _json(resp).get("error")
    message = str(error.get("message") or "") if isinstance(error, dict) else ""
    if resp.status_code in (401, 403):
        return (
            "That account can't change this app registration. Sign in as a Global Administrator, Application "
            "Administrator or Cloud Application Administrator of your own tenant, or as an owner of the app, and "
            "start again."
        )
    return f"Microsoft wouldn't update the app ({resp.status_code}): {message or 'no reason given'}."
