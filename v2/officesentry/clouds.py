"""Microsoft 365 national clouds: every Microsoft endpoint Office Sentry signs in to or reads from.

Each tenant lives in exactly one cloud (``tenants.cloud``), and so does each app
registration (``app_connections.cloud``). The clouds are separate: an app
registered in commercial Entra ID can't sign in to a GCC High, DoD or China
tenant, so every cloud needs its own app registration (its own client ID and
certificate), created in that cloud's Entra admin centre.

GCC (Government Community Cloud, "moderate") is not listed separately: GCC
tenants sign in and use Graph and Exchange through the commercial endpoints.

Hosts per cloud (Microsoft's "national cloud deployments" documentation):

=============  ==========================  ===================================  ======================
Cloud          Sign-in                     Microsoft Graph                      Exchange admin API
=============  ==========================  ===================================  ======================
commercial     login.microsoftonline.com   graph.microsoft.com                  outlook.office365.com
gcc_high       login.microsoftonline.us    graph.microsoft.us                   outlook.office365.us
dod            login.microsoftonline.us    dod-graph.microsoft.us               webmail.apps.mil
china          login.chinacloudapi.cn      microsoftgraph.chinacloudapi.cn      partner.outlook.cn
=============  ==========================  ===================================  ======================

The audit log add-on reads the Office 365 Management Activity feed (``auditlog/feed.py``), which has a host of
its own per cloud (``management``): ``manage.office.com``, ``manage.office365.us`` (GCC High) and
``manage.protection.apps.mil`` (DoD). Microsoft documents none for China, so the add-on is ``missing`` there.
GCC (moderate) tenants read theirs from ``manage-gcc.office.com``, which the commercial cloud can't tell
apart yet, so the add-on doesn't serve them.

Defender for Endpoint's API (``defender_api.py``) has its own host too (``defender``): ``api.security.microsoft.com``,
and ``api-gov.securitycenter.microsoft.us`` for GCC High and DoD. Its tokens are asked for under the older name,
``api.securitycenter.microsoft.com`` (``defender_resource``): some calls answer 403 to a token for the new one.
None is documented for China. GCC tenants on Defender's government service answer at
``api-gcc.securitycenter.microsoft.us``, which the commercial cloud can't tell apart yet either: their report says
it couldn't be read.

Microsoft Purview's commands (``purview.py``) answer on a host of their own too (``purview``, also the token
resource): ``ps.compliance.protection.outlook.com``, ``ps.compliance.protection.office365.us`` (GCC High),
``compliance.dod.microsoft.com`` (DoD) and ``ps.compliance.protection.partner.outlook.cn`` (China), from Microsoft's
Connect-IPPSSession documentation. Each client is in a region, whose host is one name in front of that one
(``eur02b.ps.compliance...``), which ``is_purview`` allows. The commercial cloud names the region by its other host
(``purview_regions``: ``gbr01b.admin.protection.outlook.com``), which refuses an app, so ``purview_region`` turns that
into the first kind. The other clouds may have one too, but Microsoft doesn't say.

Azure Resource Manager (``arm.py``), read only for the clients Azure is switched on for, answers at ``azure`` (also
the token resource): ``management.azure.com``, ``management.usgovcloudapi.net`` (GCC High and DoD) and
``management.chinacloudapi.cn``. ``azure_portal`` is where the client gives Office Sentry its Reader role.

Microsoft's admin pages (``admin_centre``, ``azure_portal``, ``intune_portal``, ``exchange_portal``,
``defender_portal``, ``partner_center``) are only ever linked to, for staff to open with their own sign-in
(``microsoft_links.py``, which has Microsoft's documentation for each).

SharePoint hostnames differ too (``*.sharepoint.com``, ``*.sharepoint.us``,
``*.sharepoint-mil.us``, ``*.sharepoint.cn``). Office Sentry never builds SharePoint
URLs itself: it reads sites through Graph and uses the ``webUrl`` Microsoft returns.
The site permissions collector signs in to that site's host (``sharepoint_api.py``),
and ``is_sharepoint`` says whether a host belongs to the cloud before a token is
asked for it or sent to it.

Every endpoint lookup goes through ``get()``; nothing else in the code should
spell out a Microsoft host.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

DEFAULT = "commercial"


@dataclass(frozen=True)
class Cloud:
    key: str
    label: str  # shown in forms and on the tenant page
    login: str  # sign-in authority host, without a trailing slash
    graph: str  # Microsoft Graph root (GraphClient adds /v1.0 or /beta)
    exchange: str  # Exchange Online admin API root (also the token resource)
    sharepoint_suffix: str
    admin_centre: str  # where the MSP registers this cloud's app
    management: str = ""  # Office 365 Management Activity feed root (also the token resource), "" where none
    purview: str = ""  # Microsoft Purview's (Security & Compliance) command API root, also the token resource
    purview_regions: str = (
        ""  # what follows a region's name in Purview's redirects, where that isn't ``purview``'s host
    )
    defender: str = ""  # Defender for Endpoint API root, "" where none
    defender_resource: str = ""  # what its tokens are asked for: Microsoft's older name for the same API
    # Collectors or parts of one that Microsoft doesn't offer in this cloud -> the reason, for ctx.warn
    # and a report's "unavailable". Keys are a collector key or "<collector>.<part>".
    missing: dict[str, str] = field(default_factory=dict)
    # Permissions Microsoft doesn't offer in this cloud: an app registered here doesn't ask for them, and the
    # connection check doesn't count them as missing.
    no_permissions: tuple[str, ...] = ()
    azure: str = ""  # Azure Resource Manager root (also the token resource)
    azure_portal: str = ""  # where a client opens its subscriptions, without a trailing slash
    # Microsoft's other admin pages, "" where it names none. Only ``microsoft_links.py`` uses these: people open them.
    intune_portal: str = ""
    exchange_portal: str = ""
    defender_portal: str = ""
    partner_center: str = ""  # the MSP's own list of its clients there
    sharepoint_admin: bool = False  # whether Microsoft gives <name>-admin.<sharepoint_suffix> as its admin centre

    def scope(self, resource: str) -> str:
        """The app-only token scope for one of this cloud's resources (``<resource>/.default``)."""
        return f"{resource}/.default"

    def is_purview(self, host: str) -> bool:
        """True for this cloud's Purview host, or a region's: exactly one name in front of it, over https. The whole
        address has to match, so neither ``...outlook.com.example.com`` nor a port gets through."""
        if not self.purview:
            return False
        name = re.escape(self.purview.removeprefix("https://"))
        return re.fullmatch(rf"https://([a-z0-9-]+\.)?{name}", host or "") is not None

    def purview_region(self, host: str) -> str:
        """Purview's host for the region a redirect names (``gbr01b.admin.protection.outlook.com``), or "" when it
        names none of this cloud's. A token goes to the host this gives, never to the one in the redirect."""
        if self.is_purview(f"https://{host}"):
            return f"https://{host}"
        named = self.purview_regions and re.fullmatch(rf"([a-z0-9-]+)\.{re.escape(self.purview_regions)}", host or "")
        return f"https://{named[1]}.{self.purview.removeprefix('https://')}" if named else ""

    def is_sharepoint(self, host: str) -> bool:
        """True for a tenant's SharePoint host in this cloud (``https://contoso.sharepoint.com``), only."""
        return re.fullmatch(rf"https://[a-z0-9-]+\.{re.escape(self.sharepoint_suffix)}", host or "") is not None

    @property
    def is_default(self) -> bool:
        return self.key == DEFAULT


_CHINA = "Microsoft 365 operated by 21Vianet"
_DOD = "Microsoft 365 US Government DoD"
# Entra Agent ID's permission (added in 2.6). Microsoft doesn't say whether the US Government clouds or 21Vianet offer
# agent identities yet, so an app registered there asks for it only where Graph has it.
AGENT_ID = "AgentIdentity.Read.All"
# From the 2.8 batch: Microsoft documents risk detections everywhere but 21Vianet, Windows 365 in the commercial
# cloud and GCC High only, and Attack simulation training in the commercial cloud only.
RISK_EVENTS = "IdentityRiskEvent.Read.All"
CLOUD_PC = "CloudPC.Read.All"
PHONE_NUMBERS = "TeamsTelephoneNumber.Read.All"
PHONE_CALLS = "CallRecord-PstnCalls.Read.All"
ATTACK_SIMULATION = "AttackSimulation.Read.All"

CLOUDS: dict[str, Cloud] = {
    "commercial": Cloud(
        "commercial",
        "Commercial (includes GCC)",
        login="https://login.microsoftonline.com",
        azure="https://management.azure.com",
        azure_portal="https://portal.azure.com",
        graph="https://graph.microsoft.com",
        exchange="https://outlook.office365.com",
        sharepoint_suffix="sharepoint.com",
        admin_centre="https://entra.microsoft.com",
        intune_portal="https://intune.microsoft.com",
        exchange_portal="https://admin.exchange.microsoft.com",
        defender_portal="https://security.microsoft.com",
        partner_center="https://partner.microsoft.com/dashboard/v2/customers/list",
        sharepoint_admin=True,
        management="https://manage.office.com",
        purview="https://ps.compliance.protection.outlook.com",
        purview_regions="admin.protection.outlook.com",
        defender="https://api.security.microsoft.com",
        defender_resource="https://api.securitycenter.microsoft.com",
    ),
    "gcc_high": Cloud(
        "gcc_high",
        "US Government GCC High",
        login="https://login.microsoftonline.us",
        azure="https://management.usgovcloudapi.net",
        azure_portal="https://portal.azure.us",
        graph="https://graph.microsoft.us",
        exchange="https://outlook.office365.us",
        sharepoint_suffix="sharepoint.us",
        admin_centre="https://entra.microsoft.us",
        intune_portal="https://intune.microsoft.us",
        exchange_portal="https://admin.exchange.office365.us",
        defender_portal="https://security.microsoft.us",
        management="https://manage.office365.us",
        purview="https://ps.compliance.protection.office365.us",
        defender="https://api-gov.securitycenter.microsoft.us",
        defender_resource="https://api-gov.securitycenter.microsoft.us",
        missing={
            "usage.apps": "Microsoft doesn't offer the Microsoft 365 Apps usage report in GCC High.",
            "usage.copilot": "Microsoft doesn't offer the Copilot usage report in GCC High.",
            "phishing_training": "Microsoft doesn't offer Attack simulation training through Graph in GCC High.",
            "phone_numbers": "Microsoft doesn't offer Teams phone numbers through Graph in GCC High.",
        },
        no_permissions=(AGENT_ID, ATTACK_SIMULATION, PHONE_NUMBERS),
    ),
    "dod": Cloud(
        "dod",
        "US Government DoD",
        login="https://login.microsoftonline.us",
        azure="https://management.usgovcloudapi.net",
        azure_portal="https://portal.azure.us",
        graph="https://dod-graph.microsoft.us",
        exchange="https://webmail.apps.mil",
        sharepoint_suffix="sharepoint-mil.us",
        admin_centre="https://entra.microsoft.us",
        intune_portal="https://intune.microsoft.us",
        exchange_portal="https://admin.exchange.apps.mil",
        defender_portal="https://security.apps.mil",
        management="https://manage.protection.apps.mil",
        purview="https://compliance.dod.microsoft.com",
        defender="https://api-gov.securitycenter.microsoft.us",
        defender_resource="https://api-gov.securitycenter.microsoft.us",
        missing={
            "usage.apps": f"Microsoft doesn't offer the Microsoft 365 Apps usage report in {_DOD}.",
            "usage.copilot": f"Microsoft doesn't offer the Copilot usage report in {_DOD}.",
            "cloud_pcs": f"Microsoft doesn't offer Windows 365 through Graph in {_DOD}.",
            "phishing_training": f"Microsoft doesn't offer Attack simulation training through Graph in {_DOD}.",
            "phone_numbers": f"Microsoft doesn't offer Teams phone numbers through Graph in {_DOD}.",
        },
        no_permissions=(AGENT_ID, ATTACK_SIMULATION, CLOUD_PC, PHONE_NUMBERS),
    ),
    "china": Cloud(
        "china",
        "China (operated by 21Vianet)",
        login="https://login.chinacloudapi.cn",
        azure="https://management.chinacloudapi.cn",
        azure_portal="https://portal.azure.cn",
        graph="https://microsoftgraph.chinacloudapi.cn",
        exchange="https://partner.outlook.cn",
        sharepoint_suffix="sharepoint.cn",
        admin_centre="https://portal.azure.cn",
        intune_portal="https://intune.microsoftonline.cn",
        purview="https://ps.compliance.protection.partner.outlook.cn",
        missing={
            "secure_score": f"Microsoft doesn't offer the Secure Score API in {_CHINA}.",
            "risky_users": f"Microsoft doesn't offer Entra ID Protection (risky users) in {_CHINA}.",
            "risk_detections": f"Microsoft doesn't offer Entra ID Protection (risk detections) in {_CHINA}.",
            "usage.apps": f"Microsoft doesn't offer the Microsoft 365 Apps usage report in {_CHINA}.",
            "usage.copilot": f"Microsoft doesn't offer Copilot in {_CHINA}.",
            "usage.engage": f"Microsoft doesn't offer Viva Engage in {_CHINA}.",
            "audit_activity": f"Microsoft doesn't document its audit log feed for {_CHINA}, so the audit log "
            "add-on isn't available there.",
            "security_alerts": f"Microsoft doesn't offer Defender alerts and incidents through Graph in {_CHINA}.",
            "cloud_pcs": f"Microsoft doesn't offer Windows 365 in {_CHINA}.",
            "software_weaknesses": f"Microsoft doesn't document Defender for Endpoint's API for {_CHINA}.",
            "phishing_training": f"Microsoft doesn't offer Attack simulation training in {_CHINA}.",
            "phone_numbers": f"Microsoft doesn't offer Teams phone numbers through Graph in {_CHINA}.",
            "phone_calls": f"Microsoft doesn't offer Teams call logs through Graph in {_CHINA}.",
        },
        no_permissions=(
            "SecurityAlert.Read.All",
            "SecurityIncident.Read.All",
            AGENT_ID,
            RISK_EVENTS,
            ATTACK_SIMULATION,
            CLOUD_PC,
            PHONE_NUMBERS,
            PHONE_CALLS,
        ),
    ),
}

CHOICES: list[tuple[str, str]] = [(c.key, c.label) for c in CLOUDS.values()]


def get(key: str | None) -> Cloud:
    """The cloud for ``key``; unknown or empty means commercial, so old rows keep working."""
    return CLOUDS.get(key or DEFAULT, CLOUDS[DEFAULT])


def of(row) -> Cloud:
    """The cloud of a tenant or app connection row (sqlite Row or dict), commercial when it has none."""
    try:
        key = row["cloud"]
    except (KeyError, IndexError, TypeError):
        key = None
    return get(key)


def valid(key: str | None) -> bool:
    return key in CLOUDS


def missing(cloud: Cloud | str | None, feature: str) -> str | None:
    """Why Microsoft doesn't offer ``feature`` in this cloud, or None when it does."""
    c = cloud if isinstance(cloud, Cloud) else get(cloud)
    return c.missing.get(feature)


def app_needed(cloud: Cloud) -> str:
    """The plain-English "set up an app for this cloud" message."""
    return (
        f"This client is in {cloud.label}, and no app connection is set up for that cloud yet. "
        f"An app registered in another cloud can't sign in to it: register Office Sentry's app in "
        f"{cloud.label} ({cloud.admin_centre}), then add it under App connection with the cloud set to "
        f"{cloud.label} and choose it for this client under Manage."
    )
