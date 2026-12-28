"""Every call Office Sentry makes to Microsoft: path, version, permission, throttle limits and fallback.

One list (``GRAPH``, ``EXCHANGE``, ``SHAREPOINT``, ``PURVIEW``, ``DEFENDER``, ``AZURE`` and, for the audit log
add-on, ``MANAGEMENT``) says, for each Graph path, Exchange or Purview cmdlet, SharePoint REST path, Defender or Azure
path and audit feed path the collectors use, which permission it needs, which of Microsoft's throttling limits
(``LIMITS``) it counts against and how many units it costs, and what the collector does when Microsoft can't answer.
The shared limiter (``ratelimit.py``) reads it before each request, and run telemetry groups
requests by its paths. ``tests/test_ratelimit.py`` fails when a collector
calls something that isn't listed here.

Limits are Microsoft's documented defaults, and Microsoft changes them:
https://learn.microsoft.com/graph/throttling-limits and, for SharePoint and
OneDrive, https://learn.microsoft.com/sharepoint/dev/general-development/how-to-avoid-getting-throttled-or-blocked-in-sharepoint-online.
Where a limit depends on tenant size, the smallest tier is used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlsplit

from .entra import DEFENDER_APP_ID, PURVIEW_APP_ID, SHAREPOINT_APP_ID, label

GRAPH_DOCS = "https://learn.microsoft.com/graph/throttling-limits"
SHAREPOINT_DOCS = (
    "https://learn.microsoft.com/sharepoint/dev/general-development/"
    "how-to-avoid-getting-throttled-or-blocked-in-sharepoint-online"
)
FEED_DOCS = (
    "https://learn.microsoft.com/office/office-365-management-api/"
    "office-365-management-activity-api-reference#api-throttling"
)
DEFENDER_DOCS = "https://learn.microsoft.com/defender-endpoint/api/get-assessment-software-vulnerabilities"
DEFENDER_MACHINE_DOCS = "https://learn.microsoft.com/defender-endpoint/api/get-machines"
AZURE_DOCS = "https://learn.microsoft.com/azure/azure-resource-manager/management/request-limits-and-throttling"


@dataclass(frozen=True)
class Limit:
    """One of Microsoft's throttling limits: ``units`` per ``seconds``.

    ``scope`` says who shares it: ``app`` is one bucket for the app across every
    tenant, ``tenant`` one per app per tenant, ``api`` one per app per tenant per
    endpoint. ``units`` None means Microsoft documents no rate: requests aren't
    paced, but a 429 still pauses the other threads. ``resource_units``: a request
    costs its endpoint's ``cost`` here, not 1.
    """

    name: str
    units: int | None
    seconds: float
    scope: str
    title: str
    source: str = GRAPH_DOCS
    resource_units: bool = False


CALLS_DOCS = "https://learn.microsoft.com/graph/api/callrecords-callrecord-getpstncalls"
LIMITS: dict[str, Limit] = {
    limit.name: limit
    for limit in (
        Limit("graph", 130_000, 10, "app", "Graph, any request"),
        # Resource units; this is the tier for tenants under 50 users (larger tenants get 5,000 and 8,000).
        Limit("directory", 3_500, 10, "tenant", "Users, groups and directory", resource_units=True),
        # Every directory call counts against this one as well (``ratelimit.claims``).
        Limit("directory_app", 150_000, 20, "app", "Users, groups and directory, all clients", resource_units=True),
        Limit("signin_activity", 10, 60, "app", "Last sign-in times"),
        # https://learn.microsoft.com/graph/api/serviceprincipal-list, "Optional query parameters".
        Limit("app_keys", 150, 60, "tenant", "Secrets and certificates on apps"),
        Limit("identity_reports", 122, 10, "app", "Sign-in and audit logs"),
        Limit("identity_reports_tenant", 5, 10, "tenant", "Sign-in and audit logs"),
        # Microsoft counts every app the tenant uses together here, and doesn't say how long to wait.
        Limit("identity_protection", 1, 1, "tenant", "Identity Protection and Conditional Access"),
        Limit("usage_reports", 100, 600, "api", "Microsoft 365 usage reports"),  # JSON (beta); CSV allows 14
        # Microsoft counts any call on Secure Score or Defender alerts against this one.
        Limit("secure_score", 150, 60, "tenant", "Secure Score and Defender alerts"),
        Limit("intune", 2_000, 20, "tenant", "Intune devices"),
        # Microsoft gives each app half of the tenant's 180 a minute.
        Limit("cloud_pcs", 90, 60, "tenant", "Windows 365 Cloud PCs"),
        # Microsoft also allows no more than 800 an hour; Office Sentry makes three calls a collection.
        Limit("service_health", 240, 60, "tenant", "Service health and message centre"),
        Limit("outlook", 10_000, 600, "tenant", "Outlook mail settings"),  # Microsoft's is per mailbox
        # Resource units; this is the tier for up to 1,000 licences (more licences allow up to 5 times as many).
        Limit("sharepoint", 1_250, 60, "tenant", "SharePoint and OneDrive", SHAREPOINT_DOCS, resource_units=True),
        # Microsoft's lowest per-app-per-tenant rate for the Teams calls made (installed apps; channels and
        # members allow 60), in requests per second.
        Limit("teams", 30, 1, "tenant", "Microsoft Teams"),
        # Teams call logs: 50 a minute for each kind of log, 200 a minute for all of a tenant's together.
        Limit("call_logs", 50, 60, "api", "Teams call logs", CALLS_DOCS),
        Limit("call_logs_tenant", 200, 60, "tenant", "Teams call logs, together", CALLS_DOCS),
        Limit("exchange", None, 0, "tenant", "Exchange admin API"),  # no documented rate
        Limit("purview", None, 0, "tenant", "Microsoft Purview commands"),  # no documented rate
        Limit(
            "message_trace",
            100,
            300,
            "tenant",
            "Exchange message trace",
            "https://learn.microsoft.com/powershell/module/exchangepowershell/get-messagetracev2",
        ),
        # The audit log add-on's feed: a baseline per tenant that Microsoft raises for larger and E5 tenants.
        Limit("audit_feed", 2_000, 60, "tenant", "Microsoft 365 audit log feed", FEED_DOCS),
        # Defender for Endpoint: Microsoft gives each call its own rate, by the minute and by the hour.
        Limit("defender_export", 30, 60, "api", "Defender for Endpoint exports", DEFENDER_DOCS),
        Limit("defender_export_hour", 1_000, 3_600, "api", "Defender for Endpoint exports, an hour", DEFENDER_DOCS),
        Limit("defender", 100, 60, "tenant", "Defender for Endpoint", DEFENDER_MACHINE_DOCS),
        Limit("defender_hour", 1_500, 3_600, "tenant", "Defender for Endpoint, an hour", DEFENDER_MACHINE_DOCS),
        # Azure gives an app a burst of 250 reads, refilled at 25 a second, for each subscription and again for the
        # tenant. The tenant's is used for all of a client's, so one with several subscriptions is well inside it.
        Limit("azure", 250, 10, "tenant", "Azure Resource Manager", AZURE_DOCS),
    )
}


@dataclass(frozen=True)
class Endpoint:
    """One Microsoft call. ``path`` is version-relative with ``{placeholders}`` for IDs (Graph),
    or the cmdlet name (Exchange). ``limits`` are names in ``LIMITS``; every Graph call also
    counts against ``graph``. ``cost`` is the resource units it uses where its limits count
    units (SharePoint, directory), else 1. ``select`` makes the entry match only when the
    request's ``$select`` includes that field. ``beta`` says why a Graph call uses beta, what v1.0 lacks;
    ``tests/test_endpoints.py`` fails on a beta entry without one, and the run telemetry tests on a beta call
    that isn't listed as beta."""

    path: str
    versions: tuple[str, ...]
    permission: str
    limits: tuple[str, ...] = ()
    cost: int = 1
    fallback: str = ""
    select: str = ""
    api: str = "graph"
    beta: str = ""
    pattern: re.Pattern = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        parts = re.split(r"(\{[^}]+\})", self.path)
        regex = "".join("[^/]+" if p.startswith("{") else re.escape(p) for p in parts)
        object.__setattr__(self, "pattern", re.compile(regex + r"\Z"))

    def key(self, version: str = "") -> str:
        """How telemetry names it: ``"v1.0 /users/{id}/drive"``, ``"Exchange Get-Mailbox"``,
        ``"SharePoint /web/sitegroups"``."""
        if self.api == "exchange":
            return f"Exchange {self.path}"
        if self.api == "sharepoint":
            return f"SharePoint {self.path}"
        if self.api == "purview":
            return f"Purview {self.path}"
        if self.api == "defender":
            return f"Defender {self.path}"
        if self.api == "management":
            return f"Audit feed {self.path}"
        if self.api == "azure":
            return f"Azure {self.path}"
        return f"{version or self.versions[0]} {self.path}" + (f" ({self.select})" if self.select else "")


V1, BETA, BOTH = ("v1.0",), ("beta",), ("v1.0", "beta")
SP_ONE, SP_MANY, SP_PERMISSIONS = 1, 2, 5  # SharePoint resource units per request

GRAPH: tuple[Endpoint, ...] = (
    # Users and directory. Entra ID P1 is needed for signInActivity: without it users are read without.
    Endpoint(
        "/users",
        V1,
        "User.Read.All, AuditLog.Read.All",
        ("signin_activity", "directory"),
        cost=2,
        select="signInActivity",
        fallback="Without Entra ID P1, users are read without sign-in activity",
    ),
    Endpoint("/users", V1, "User.Read.All", ("directory",), cost=2),
    Endpoint(
        "/users/{id}/authentication/methods",
        V1,
        "UserAuthenticationMethod.Read.All",
        ("directory",),
        fallback="Only used when the registration report is empty",
    ),
    Endpoint(
        "/users/{id}/authentication/requirements",
        BETA,
        "Policy.Read.All",
        ("directory",),
        fallback="Per-user MFA shows as unknown if it fails",
        beta="Per-user MFA state is only in beta",
    ),
    Endpoint(
        "/groups",
        BETA,
        "Directory.Read.All",
        ("directory",),
        fallback="Asked only when a group's rule uses memberOf; without it the report says to check the group",
        select="dynamicMembershipPriority",
        beta="Only for dynamicMembershipPriority (whether a memberOf group moved to its replacement), which v1.0 lacks",
    ),
    Endpoint("/groups", V1, "Directory.Read.All", ("directory",)),
    Endpoint(
        "/contacts",
        V1,
        "Directory.Read.All",
        ("directory",),
        fallback="Only asked for sync clashes, at a client that syncs; the report says they haven't been read",
    ),
    Endpoint("/groups/{id}", V1, "Directory.Read.All", ("directory",)),
    Endpoint("/groups/{id}/members", V1, "Directory.Read.All", ("directory",), cost=3),
    Endpoint("/groups/{id}/owners", V1, "Directory.Read.All", ("directory",)),
    Endpoint("/groups/{id}/transitiveMembers", V1, "Directory.Read.All", ("directory",), cost=5),
    Endpoint("/groupSettings", V1, "Directory.Read.All", ("directory",)),
    Endpoint("/groupLifecyclePolicies", V1, "Directory.Read.All", ("directory",)),
    Endpoint("/devices", V1, "Directory.Read.All", ("directory",)),
    Endpoint("/domains", V1, "Directory.Read.All", ("directory",)),
    Endpoint(
        "/organization",
        BOTH,
        "Organization.Read.All",
        ("directory",),
        beta="Only for onPremisesLastPasswordSyncDateTime, which v1.0 doesn't have",
    ),
    Endpoint("/subscribedSkus", V1, "Organization.Read.All", ("directory",), cost=3),
    Endpoint("/directory/subscriptions", V1, "Organization.Read.All", ("directory",)),
    Endpoint("/directory/deletedItems/microsoft.graph.user", V1, "Directory.Read.All", ("directory",)),
    Endpoint("/directory/deletedItems/microsoft.graph.group", V1, "Directory.Read.All", ("directory",)),
    Endpoint("/directory/administrativeUnits", V1, "Directory.Read.All", ("directory",)),
    Endpoint("/directory/administrativeUnits/{id}/members", V1, "Directory.Read.All", ("directory",), cost=3),
    Endpoint("/applications", V1, "Application.Read.All", ("directory",), cost=2),
    Endpoint("/applications/{id}", V1, "Application.Read.All", ("directory", "app_keys")),
    Endpoint("/applications/{id}/federatedIdentityCredentials", V1, "Application.Read.All", ("directory",)),
    Endpoint("/applications/{id}/owners", V1, "Application.Read.All", ("directory",)),
    Endpoint("/servicePrincipals", V1, "Application.Read.All", ("directory", "app_keys"), select="keyCredentials"),
    Endpoint("/servicePrincipals", V1, "Application.Read.All", ("directory",)),
    # AI agents (permission added in 2.6; skipped while the client hasn't approved it). Before the entry below,
    # which its path would match too.
    Endpoint(
        "/servicePrincipals/microsoft.graph.agentIdentity",
        V1,
        "AgentIdentity.Read.All",
        ("directory",),
        fallback="Shown as waiting until the client approves the permission (2.6)",
    ),
    Endpoint("/servicePrincipals/{id}", V1, "Application.Read.All", ("directory",)),
    Endpoint("/servicePrincipals/{id}/appRoleAssignments", V1, "Application.Read.All", ("directory",), cost=2),
    Endpoint("/servicePrincipals/{id}/appRoleAssignedTo", V1, "Application.Read.All", ("directory",)),
    Endpoint("/servicePrincipals/{id}/owners", V1, "Application.Read.All", ("directory",)),
    Endpoint("/servicePrincipals/{id}/transitiveMemberOf", V1, "Application.Read.All", ("directory",)),
    Endpoint("/oauth2PermissionGrants", V1, "Directory.Read.All", ("directory",), cost=2),
    Endpoint("/roleManagement/directory/roleDefinitions", V1, "RoleManagement.Read.Directory", ("directory",)),
    Endpoint("/roleManagement/directory/roleAssignments", V1, "RoleManagement.Read.Directory", ("directory",)),
    Endpoint(
        "/roleManagement/directory/roleEligibilitySchedules",
        V1,
        "RoleManagement.Read.Directory",
        ("directory",),
        fallback="Needs Entra ID P2; skipped without it",
    ),
    Endpoint(
        "/policies/roleManagementPolicyAssignments",
        V1,
        "RoleManagement.Read.Directory",
        ("directory",),
        fallback="What activating each admin role asks for (PIM); needs Entra ID P2, skipped without it",
    ),
    Endpoint(
        "/identityGovernance/privilegedAccess/group/eligibilitySchedules",
        V1,
        "PrivilegedEligibilitySchedule.Read.AzureADGroup",
        ("directory",),
        fallback="One call per group that holds a role; needs Entra ID P2, and skipped until the client approves "
        "the permission (2.2)",
    ),
    Endpoint(
        "/identityGovernance/privilegedAccess/group/assignmentScheduleInstances",
        V1,
        "PrivilegedAssignmentSchedule.Read.AzureADGroup",
        ("directory",),
        fallback="One call per group that holds a role; needs Entra ID P2, and skipped until the client approves "
        "the permission (2.8)",
    ),
    # Access reviews (permission added in 2.8; skipped while the client hasn't approved it).
    *(
        Endpoint(
            path,
            V1,
            "AccessReview.Read.All",
            ("directory",),
            fallback="Needs Entra ID P2 or ID Governance; shown as waiting until the client approves the "
            "permission (2.8)",
        )
        for path in (
            "/identityGovernance/accessReviews/definitions",
            "/identityGovernance/accessReviews/definitions/{id}/instances",
            "/identityGovernance/accessReviews/definitions/{id}/instances/{id}/decisions",
        )
    ),
    Endpoint(
        "/informationProtection/bitlocker/recoveryKeys",
        V1,
        "BitlockerKey.ReadBasic.All",
        ("directory",),
        fallback="Never the key itself; skipped, and the Devices report says so, until the client approves the "
        "permission (2.2)",
    ),
    Endpoint(
        "/directory/deviceLocalCredentials",
        V1,
        "DeviceLocalCredential.ReadBasic.All",
        ("directory",),
        fallback="Never the password itself; skipped, and the Devices report says so, until the client approves "
        "the permission (2.4)",
    ),
    # Policies.
    Endpoint("/policies/authorizationPolicy", V1, "Policy.Read.All", ("directory",)),
    Endpoint("/policies/adminConsentRequestPolicy", V1, "Policy.Read.All", ("directory",)),
    Endpoint("/policies/identitySecurityDefaultsEnforcementPolicy", V1, "Policy.Read.All", ("directory",)),
    Endpoint("/policies/authenticationMethodsPolicy", V1, "Policy.Read.All", ("directory",)),
    Endpoint(
        "/identity/conditionalAccess/policies",
        V1,
        "Policy.Read.All",
        ("identity_protection",),
        fallback="Needs Entra ID P1; security defaults are read instead",
    ),
    Endpoint("/identity/conditionalAccess/namedLocations", V1, "Policy.Read.All", ("identity_protection",)),
    Endpoint("/policies/crossTenantAccessPolicy/default", V1, "Policy.Read.All", ("directory",)),
    Endpoint("/policies/crossTenantAccessPolicy/partners", V1, "Policy.Read.All", ("directory",)),
    Endpoint("/admin/sharepoint/settings", V1, "SharePointTenantSettings.Read.All"),
    # Microsoft's security baseline (collectors/microsoft_baseline.py).
    Endpoint(
        "/policies/defaultAppManagementPolicy",
        BETA,
        "Policy.Read.All",
        ("directory",),
        fallback="The baseline shows both app settings as not read",
        beta="v1.0 leaves out whether new apps may be open to every organisation",
    ),
    Endpoint(
        "/policies/appManagementPolicies",
        BETA,
        "Policy.Read.All",
        ("directory",),
        fallback="The baseline shows both app settings as not read",
        beta="v1.0 leaves out whether new apps may be open to every organisation",
    ),
    # Sign-in and audit logs, and the MFA registration report: the identity and access reports limits.
    Endpoint(
        "/auditLogs/signIns",
        BOTH,
        "AuditLog.Read.All",
        ("identity_reports_tenant", "identity_reports"),
        fallback="Timeouts split into one-day windows",
        beta="authenticationRequirement (MFA or password only) is only in beta, as are sign-ins by apps "
        "(collectors/own_app.py); asks for events.SIGNIN_FIELDS and SIGNIN_DETAILS only, since returning every field "
        "brings Microsoft's Deprecation and Sunset headers, and without SIGNIN_DETAILS when one is refused",
    ),
    Endpoint("/auditLogs/directoryAudits", V1, "AuditLog.Read.All", ("identity_reports_tenant", "identity_reports")),
    # Only for clients told that these three logs are kept (collectors/admin_logs.py).
    Endpoint(
        "/auditLogs/provisioning",
        V1,
        "AuditLog.Read.All",
        ("identity_reports_tenant", "identity_reports"),
        fallback="Needs Entra ID P1; its reports say so",
    ),
    Endpoint(
        "/deviceManagement/auditEvents",
        V1,
        "DeviceManagementApps.Read.All",
        ("intune",),
        fallback="Needs Intune; its reports say so",
    ),
    Endpoint(
        "/deviceManagement/virtualEndpoint/auditEvents",
        V1,
        "CloudPC.Read.All",
        ("cloud_pcs",),
        fallback="Needs Windows 365; its reports say so",
    ),
    Endpoint(
        "/reports/authenticationMethods/userRegistrationDetails",
        V1,
        "AuditLog.Read.All",
        ("identity_reports_tenant", "identity_reports"),
        fallback="Needs Entra ID P1; per-user methods are read instead",
    ),
    Endpoint(
        "/reports/servicePrincipalSignInActivities",
        BETA,
        "AuditLog.Read.All",
        ("identity_reports_tenant", "identity_reports"),
        fallback="Unused apps shows why when the tenant's licence or consent doesn't allow it",
        beta="App sign-in activity is only in beta",
    ),
    Endpoint(
        "/identityProtection/riskyUsers",
        V1,
        "IdentityRiskyUser.Read.All",
        ("identity_protection",),
        fallback="Needs Entra ID P2; shown as unavailable without it",
    ),
    Endpoint(
        "/identityProtection/riskDetections",
        V1,
        "IdentityRiskEvent.Read.All",
        ("identity_protection",),
        fallback="Needs Entra ID P2; shown as waiting until the client approves the permission (2.8)",
    ),
    # Teams (permissions added in 2.2; skipped while the client hasn't approved them).
    Endpoint(
        "/teams/{id}/channels",
        V1,
        "Channel.ReadBasic.All",
        ("teams",),
        fallback="Skipped, and the Teams report says so, until the client approves the permission",
    ),
    Endpoint(
        "/teams/{id}/channels/{id}/members",
        V1,
        "ChannelMember.Read.All",
        ("teams",),
        fallback="Only private and shared channels; skipped until the client approves the permission",
    ),
    Endpoint("/teams/{id}", V1, "Directory.Read.All", ("teams",)),
    Endpoint(
        "/teams/{id}/installedApps",
        V1,
        "TeamsAppInstallation.ReadForTeam.All",
        ("teams",),
        fallback="Skipped, and the Teams report says so, until the client approves the permission",
    ),
    # Microsoft 365 usage reports. v1.0 returns CSV only, so these use beta's JSON.
    *(
        Endpoint(
            f"/reports/{name}",
            BETA,
            "Reports.Read.All",
            ("usage_reports",),
            beta="v1.0 returns CSV only; beta returns JSON",
        )
        for name in (
            "getOffice365ActiveUserDetail(period={period})",
            "getM365AppUserDetail(period={period})",
            "getOffice365ActivationsUserDetail",
            "getEmailActivityUserDetail(period={period})",
            "getEmailAppUsageUserDetail(period={period})",
            "getMailboxUsageDetail(period={period})",
            "getTeamsUserActivityUserDetail(period={period})",
            "getTeamsDeviceUsageUserDetail(period={period})",
            "getOneDriveActivityUserDetail(period={period})",
            "getSharePointActivityUserDetail(period={period})",
            "getOffice365ActiveUserCounts(period={period})",
            "getTeamsTeamActivityDetail(period={period})",
            "getOffice365GroupsActivityDetail(period={period})",
            "getSharePointSiteUsageDetail(period={period})",
            "getOneDriveUsageAccountDetail(period={period})",
            "getSharePointSiteUsageStorage(period={period})",
            "getOneDriveUsageStorage(period={period})",
        )
    ),
    Endpoint(
        "/admin/reportSettings",
        V1,
        "ReportSettings.Read.All",
        fallback="Concealed names are told from the codes in the reports until the client approves the permission",
    ),
    Endpoint(
        "/copilot/reports/getMicrosoft365CopilotUsageUserDetail(period={period})",
        BETA,
        "Reports.Read.All",
        ("usage_reports",),
        fallback="Skipped when the tenant has no Copilot licences",
        beta="Copilot usage is only in beta",
    ),
    Endpoint(
        "/copilot/reports/getMicrosoft365CopilotUserCountTrend(period={period})",
        BETA,
        "Reports.Read.All",
        ("usage_reports",),
        fallback="Only asked for when someone holds Copilot; the Copilot report leaves its daily chart out without it",
        beta="v1.0 returns CSV only; beta returns JSON",
    ),
    Endpoint(
        "/copilot/reports/getMicrosoft365CopilotUsageUserDetailByDate(date={date})",
        BETA,
        "Reports.Read.All",
        ("usage_reports",),
        fallback="One call a day for the last 7 days, only when someone holds Copilot; the Copilot report says "
        "actions aren't known without it",
        beta="Microsoft offers it in beta only (a preview)",
    ),
    # Attack simulation training (permission added in 2.8; skipped while the client hasn't approved it).
    *(
        Endpoint(
            path,
            V1,
            "AttackSimulation.Read.All",
            fallback="Shown as waiting until the client approves the permission (2.8); needs Defender for Office 365 "
            "Plan 2, and offered in the commercial cloud only",
        )
        for path in (
            "/security/attackSimulation/simulations",
            "/security/attackSimulation/simulations/{id}/report/simulationUsers",
            "/reports/security/getAttackSimulationRepeatOffenders",
            "/reports/security/getAttackSimulationTrainingUserCoverage",
        )
    ),
    # Security and devices.
    Endpoint("/security/secureScores", V1, "SecurityEvents.Read.All", ("secure_score",)),
    Endpoint("/security/secureScoreControlProfiles", V1, "SecurityEvents.Read.All", ("secure_score",)),
    # Microsoft Defender and service health (permissions added in 2.4; skipped while the client hasn't approved
    # them).
    Endpoint(
        "/security/alerts_v2",
        V1,
        "SecurityAlert.Read.All",
        ("secure_score",),
        fallback="Shown as waiting until the client approves the permission (2.4); not offered in Microsoft 365 "
        "operated by 21Vianet",
    ),
    Endpoint(
        "/security/incidents",
        V1,
        "SecurityIncident.Read.All",
        fallback="Shown as waiting until the client approves the permission (2.4); not offered in Microsoft 365 "
        "operated by 21Vianet",
    ),
    *(
        Endpoint(
            path,
            V1,
            permission,
            ("service_health",),
            fallback="Shown as waiting until the client approves the permission (2.4)",
        )
        for path, permission in (
            ("/admin/serviceAnnouncement/healthOverviews", "ServiceHealth.Read.All"),
            ("/admin/serviceAnnouncement/issues", "ServiceHealth.Read.All"),
            ("/admin/serviceAnnouncement/messages", "ServiceMessage.Read.All"),
        )
    ),
    Endpoint(
        "/deviceManagement/managedDevices",
        V1,
        "DeviceManagementManagedDevices.Read.All",
        ("intune",),
        fallback="Needs Intune; shown as unavailable without it",
    ),
    Endpoint(
        "/deviceManagement/detectedApps",
        V1,
        "DeviceManagementManagedDevices.Read.All",
        ("intune",),
        fallback="Needs Intune; shown as unavailable without it",
    ),
    Endpoint(  # asked for AI tools only
        "/deviceManagement/detectedApps/{id}/managedDevices",
        V1,
        "DeviceManagementManagedDevices.Read.All",
        ("intune",),
        fallback="Which devices have an AI tool is shown as not known",
    ),
    # The apps on each company-owned computer, for clients who have been told (collectors/computer_apps.py).
    *(
        Endpoint(
            path,
            BETA,
            "DeviceManagementManagedDevices.Read.All",
            ("intune",),
            fallback=fallback,
            beta="v1.0 doesn't give the apps on a device",
        )
        for path, fallback in (
            ("/deviceManagement/managedDevices/{id}", "Asked for in two parts; that computer is shown as not read yet"),
            ("/deviceManagement/managedDevices/{id}/detectedApps", "That computer is shown as not read yet"),
        )
    ),
    # Antivirus on each computer, what it found, and Endpoint analytics.
    *(
        Endpoint(path, V1, "DeviceManagementManagedDevices.Read.All", ("intune",), fallback=f"Needs Intune{fallback}")
        for path, fallback in (
            (
                "/deviceManagement/managedDevices/{id}/windowsProtectionState",
                "; a computer it can't be read for is shown as not known",
            ),
            (
                "/deviceManagement/userExperienceAnalyticsDevicePerformance",
                " with Endpoint analytics collecting; shown as not known without it",
            ),
        )
    ),
    # Intune refuses the documented lists of these two (windowsMalwareInformation/{id}/deviceMalwareStates and
    # userExperienceAnalyticsWorkFromAnywhereMetrics) with "No OData route exists", so they aren't asked for.
    *(
        Endpoint(
            path,
            BOTH,
            "DeviceManagementManagedDevices.Read.All",
            ("intune",),
            fallback=f"Needs Intune{fallback}",
            beta=beta,
        )
        for path, fallback, beta in (
            (
                "/deviceManagement/managedDevices/{id}/windowsProtectionState/detectedMalwareState",
                "; the report says what was found isn't known",
                "Only asked if v1.0 says it has no such address",
            ),
            (
                "/deviceManagement/userExperienceAnalyticsWorkFromAnywhereMetrics/{id}/metricDevices",
                " with Endpoint analytics collecting; read from v1.0 if beta has no such address, and shown as not "
                "known without either",
                "Documented in v1.0, but known to answer only in beta",
            ),
        )
    ),
    # Why devices aren't compliant: the settings, then who fails each one (collectors/compliance_reasons.py).
    *(
        Endpoint(
            path,
            V1,
            "DeviceManagementConfiguration.Read.All",
            ("intune",),
            fallback="The reports say a device isn't compliant without saying why",
        )
        for path in (
            "/deviceManagement/deviceCompliancePolicySettingStateSummaries",
            "/deviceManagement/deviceCompliancePolicySettingStateSummaries/{id}/deviceComplianceSettingStates",
        )
    ),
    # Intune policies (permissions added in 2.2; skipped while the client hasn't approved them).
    *(
        Endpoint(
            path,
            V1,
            permission,
            ("intune",),
            fallback="Needs Intune; skipped, and the Intune policies report says so, until the client approves "
            "the permission",
        )
        for path, permission in (
            ("/deviceManagement/deviceCompliancePolicies", "DeviceManagementConfiguration.Read.All"),
            ("/deviceManagement/deviceConfigurations", "DeviceManagementConfiguration.Read.All"),
            ("/deviceAppManagement/iosManagedAppProtections", "DeviceManagementApps.Read.All"),
            ("/deviceAppManagement/androidManagedAppProtections", "DeviceManagementApps.Read.All"),
        )
    ),
    # The apps Intune sends out, the settings pushed into apps, and what each app protection policy covers.
    *(
        Endpoint(
            path,
            BETA,
            "DeviceManagementApps.Read.All",
            ("intune",),
            fallback="Needs Intune; shown as waiting until the client approves the permission (2.2)",
            beta=beta,
        )
        for path, beta in (
            ("/deviceAppManagement/mobileApps", "v1.0 doesn't say which apps are assigned to anyone"),
            ("/deviceAppManagement/mobileAppConfigurations", "v1.0 has no Android settings"),
            ("/deviceAppManagement/targetedManagedAppConfigurations", "Read with the list above, which is in beta"),
        )
    ),
    *(
        Endpoint(
            f"/deviceAppManagement/{path}",
            V1,
            "DeviceManagementApps.Read.All",
            ("intune",),
            fallback="Needs Intune; that app or policy is shown as not read",
        )
        for path in (
            "mobileApps/{id}/assignments",
            "mobileAppConfigurations/{id}/assignments",
            "targetedManagedAppConfigurations/{id}/assignments",
            "targetedManagedAppConfigurations/{id}/apps",
            "iosManagedAppProtections/{id}/apps",
            "androidManagedAppProtections/{id}/apps",
        )
    ),
    Endpoint(  # which work apps people use on phones, for clients who have been told (collectors/phone_work_apps.py)
        "/deviceAppManagement/managedAppRegistrations",
        BETA,
        "DeviceManagementApps.Read.All",
        ("intune",),
        fallback="Needs Intune; shown as waiting until the client approves the permission (2.2)",
        beta="v1.0 doesn't say which device in Intune an app is on",
    ),
    # Intune's own admin roles (permission added in 2.8; skipped while the client hasn't approved it). Which
    # assignments belong to which role comes from one call per role.
    *(
        Endpoint(
            path,
            V1,
            "DeviceManagementRBAC.Read.All",
            ("intune",),
            fallback="Needs Intune; shown as waiting until the client approves the permission (2.8)",
        )
        for path in (
            "/deviceManagement/roleDefinitions",
            "/deviceManagement/roleDefinitions/{id}/roleAssignments",
            "/deviceManagement/roleAssignments",
        )
    ),
    # Microsoft's security baseline: what a second admin must approve, who's told of a new device, and how a device with
    # no compliance policy counts. Permissions clients approved for other reports.
    Endpoint(
        "/deviceManagement/operationApprovalPolicies",
        BETA,
        "DeviceManagementRBAC.Read.All",
        ("intune",),
        fallback="Needs Intune; the baseline shows the setting as not read",
        beta="Intune's approval policies are only in beta",
    ),
    Endpoint(
        "/deviceManagement/deviceEnrollmentConfigurations/{id}/assignments",
        BETA,
        "DeviceManagementServiceConfig.Read.All",
        ("intune",),
        fallback="Needs Intune; who gets that enrolment setting is shown as not read",
        beta="Enrolment notices are only in beta, and so is who gets each",
    ),
    Endpoint(
        "/deviceManagement",
        V1,
        "DeviceManagementConfiguration.Read.All",
        ("intune",),
        fallback="Needs Intune; the baseline shows the setting as not read",
    ),
    # Windows Autopilot and who may enrol (permission added in 2.8; skipped while the client hasn't approved it).
    Endpoint(
        "/deviceManagement/windowsAutopilotDeviceIdentities",
        V1,
        "DeviceManagementServiceConfig.Read.All",
        ("intune",),
        fallback="Needs Intune; shown as waiting until the client approves the permission (2.8)",
    ),
    Endpoint(
        "/deviceManagement/deviceEnrollmentConfigurations",
        BOTH,
        "DeviceManagementServiceConfig.Read.All",
        ("intune",),
        fallback="Needs Intune; read from v1.0 if beta fails, and the report says which restrictions it couldn't read",
        beta="v1.0 has no Android work profile restriction and leaves the settings out of a policy for one platform",
    ),
    # Intune's links to Apple, for when each runs out. Never the certificate or the token itself.
    *(
        Endpoint(
            path,
            versions,
            "DeviceManagementServiceConfig.Read.All",
            ("intune",),
            fallback="Needs Intune; left out of Coming up until the client approves the permission (2.8)",
            beta=beta,
        )
        for path, versions, beta in (
            ("/deviceManagement/applePushNotificationCertificate", V1, ""),
            ("/deviceAppManagement/vppTokens", V1, ""),
            ("/deviceManagement/depOnboardingSettings", BETA, "Apple's enrolment tokens are only in beta"),
        )
    ),
    # Windows 365 (permission added in 2.8; skipped while the client hasn't approved it).
    Endpoint(
        "/deviceManagement/virtualEndpoint/cloudPCs",
        BOTH,
        "CloudPC.Read.All",
        ("cloud_pcs",),
        fallback="Read from v1.0, without when each was last used, if beta fails; shown as waiting until the client "
        "approves the permission (2.8)",
        beta="v1.0 doesn't say a Cloud PC's state or when it was last used",
    ),
    Endpoint(
        "/deviceManagement/configurationPolicies",
        BETA,
        "DeviceManagementConfiguration.Read.All",
        ("intune",),
        fallback="Needs Intune; skipped until the client approves the permission",
        beta="Settings catalog and endpoint security policies (firewall, antivirus, disk encryption) are only in beta",
    ),
    # Teams phone (permissions added in 2.10; skipped while the client hasn't approved them).
    Endpoint(
        "/admin/teams/telephoneNumberManagement/numberAssignments",
        V1,
        "TeamsTelephoneNumber.Read.All",
        ("teams",),
        fallback="Commercial cloud only; shown as waiting until the client approves the permission (2.10)",
    ),
    *(
        Endpoint(
            f"/communications/callRecords/{call}(fromDateTime={{from}},toDateTime={{to}})",
            V1,
            "CallRecord-PstnCalls.Read.All",
            ("call_logs", "call_logs_tenant"),
            fallback="Microsoft's page names only CallRecords.Read.All, which reads every call record: never ask for "
            "that instead. Shown as waiting until the client approves the permission (2.10)",
        )
        for call in ("getPstnCalls", "getDirectRoutingCalls")
    ),
    # Mailbox settings.
    Endpoint("/users/{id}/mailFolders/inbox/messageRules", V1, "MailboxSettings.Read", ("outlook",)),
    Endpoint("/users/{id}/mailboxSettings", V1, "MailboxSettings.Read", ("outlook",)),
    # SharePoint and OneDrive, in SharePoint resource units.
    Endpoint(
        "/sites/getAllSites",
        V1,
        "Sites.Read.All",
        ("sharepoint",),
        cost=SP_MANY,
        fallback="Listed once a night; the second SharePoint collector reuses it (sharepoint_lookup)",
    ),
    Endpoint(
        "/sites/{site}/sites",
        V1,
        "Sites.Read.All",
        ("sharepoint",),
        cost=SP_MANY,
        fallback="A site whose subsites can't be listed is named in the Site permissions report as not read",
    ),
    Endpoint("/sites/{site}/drive", V1, "Sites.Read.All", ("sharepoint",), cost=SP_ONE),
    Endpoint("/sites/{site}/drives", V1, "Sites.Read.All", ("sharepoint",), cost=SP_MANY),
    Endpoint("/sites/{site}/drive/root/permissions", V1, "Sites.Read.All", ("sharepoint",), cost=SP_PERMISSIONS),
    Endpoint("/sites/{site}/lists", V1, "Sites.Read.All", ("sharepoint",), cost=SP_MANY),
    Endpoint("/sites/{site}/lists/{list}/items", V1, "Sites.Read.All", ("sharepoint",), cost=SP_MANY),
    Endpoint(
        "/sites/{site}/recycleBin/items",
        BETA,
        "Sites.Read.All",
        ("sharepoint",),
        cost=SP_MANY,
        fallback="The recycle bin's size still comes from the site's quota",
        beta="Listing a site's recycle bin is only in beta",
    ),
    Endpoint(
        "/users/{id}/drive",
        V1,
        "Sites.Read.All",
        ("sharepoint",),
        cost=SP_ONE,
        fallback="Asked once a night for both SharePoint collectors; 'no OneDrive' is kept for 7 days",
    ),
    Endpoint("/drives/{drive}/list", V1, "Sites.Read.All", ("sharepoint",), cost=SP_ONE),
    Endpoint("/drives/{drive}/list/items", V1, "Sites.Read.All", ("sharepoint",), cost=SP_MANY),
    Endpoint(
        "/drives/{drive}/root/delta",
        V1,
        "Sites.Read.All",
        ("sharepoint",),
        cost=SP_MANY,
        fallback="Read without a delta token, so each page costs 2 units instead of 1",
    ),
    Endpoint(
        "/drives/{drive}/root/permissions",
        V1,
        "Sites.Read.All",
        ("sharepoint",),
        cost=SP_PERMISSIONS,
        fallback="Only what Microsoft marks as inherited is left out of an item's own permissions",
    ),
    Endpoint("/drives/{drive}/items/{item}/permissions", V1, "Sites.Read.All", ("sharepoint",), cost=SP_PERMISSIONS),
)

EXCHANGE: tuple[Endpoint, ...] = tuple(
    Endpoint(
        cmdlet,
        ("beta",),
        "Exchange.ManageAsApp and Global Reader",
        ("exchange",),
        api="exchange",
        fallback="Undocumented InvokeCommand endpoint; the v2.0 admin API doesn't cover this cmdlet yet",
    )
    for cmdlet in (
        "Get-Mailbox",
        "Get-MailboxPermission",
        "Get-MailboxStatistics",
        "Get-CASMailbox",
        "Get-InboxRule",
        "Get-Recipient",
        "Get-RecipientPermission",
        "Get-OrganizationConfig",
        "Get-TransportConfig",
        "Get-RemoteDomain",
        "Get-HostedOutboundSpamFilterPolicy",
        "Get-AcceptedDomain",
        "Get-MobileDevice",
        "Get-MobileDeviceStatistics",
        "Get-DistributionGroup",
        "Get-DistributionGroupMember",
        "Get-RoleGroup",
        "Get-RoleGroupMember",
    )
) + (
    Endpoint(
        "Get-MessageTraceV2",
        ("beta",),
        "Exchange.ManageAsApp and Global Reader",
        ("exchange", "message_trace"),
        api="exchange",
        fallback="10 days a query; list activity and mail flow are kept as daily counts so each run reads "
        "only what's new. Without access, lists are shown without activity and mail flow isn't counted",
    ),
    Endpoint(
        "Get-MailTrafficSummaryReport",
        ("beta",),
        "Exchange.ManageAsApp and Global Reader",
        ("exchange",),
        api="exchange",
        fallback="Undocumented InvokeCommand endpoint; the top spam and phishing recipients are left out without it",
    ),
    Endpoint(
        "Get-QuarantineMessage",
        ("beta",),
        "Exchange.ManageAsApp and Global Reader",
        ("exchange",),
        api="exchange",
        fallback="Lists at most 30 days, 1,000 messages a page; without it the Quarantine report says why and "
        "Mail flow by domain still counts quarantined mail",
    ),
    Endpoint(
        "Get-AdminAuditLogConfig",
        ("beta",),
        "Exchange.ManageAsApp and Global Reader",
        ("exchange",),
        api="exchange",
        fallback="Undocumented InvokeCommand endpoint; without it whether the Microsoft 365 audit log is on is "
        "shown as not known",
    ),
)
# Mail rules and protection: each part is read on its own, and one that fails is shown as unread.
EXCHANGE += tuple(
    Endpoint(
        cmdlet,
        ("beta",),
        "Exchange.ManageAsApp and Global Reader",
        ("exchange",),
        api="exchange",
        fallback=fallback,
    )
    for fallback, cmdlets in (
        (
            "Undocumented InvokeCommand endpoint; without it that part of Mail rules and protection says it couldn't "
            "be read",
            (
                "Get-TransportRule",
                "Get-InboundConnector",
                "Get-OutboundConnector",
                "Get-HostedContentFilterPolicy",
                "Get-HostedContentFilterRule",
                "Get-AntiPhishPolicy",
                "Get-AntiPhishRule",
                "Get-MalwareFilterPolicy",
                "Get-MalwareFilterRule",
                "Get-EOPProtectionPolicyRule",
            ),
        ),
        (
            "Needs Defender for Office 365; not asked without it",
            (
                "Get-SafeLinksPolicy",
                "Get-SafeLinksRule",
                "Get-SafeAttachmentPolicy",
                "Get-SafeAttachmentRule",
                "Get-ATPProtectionPolicyRule",
            ),
        ),
    )
    for cmdlet in cmdlets
)
# What email protection stopped: each part is read on its own, and one that fails is shown as unread, never as zero.
EXCHANGE += tuple(
    Endpoint(
        cmdlet,
        ("beta",),
        "Exchange.ManageAsApp and Global Reader",
        ("exchange",),
        api="exchange",
        fallback=fallback,
    )
    for cmdlet, fallback in (
        (
            "Get-MailTrafficATPReport",
            "Goes back 90 days, 5,000 rows a page; days already read are kept, and without it the report says "
            "threats couldn't be read",
        ),
        (
            "Get-SafeLinksAggregateReport",
            "Needs Defender for Office 365; not asked without it. Goes back 90 days, up to yesterday",
        ),
        (
            "Get-SafeLinksDetailReport",
            "Needs Defender for Office 365; not asked without it. Goes back 7 days, up to yesterday, so each "
            "night's clicks are kept to build 90 days",
        ),
        (
            "Get-ConfigAnalyzerPolicyRecommendation",
            "Asked once for Standard and once for Strict; without it the report says settings couldn't be compared",
        ),
        (
            "Get-TenantAllowBlockListItems",
            "Asked once for each kind of entry; a kind that fails is named in the report",
        ),
    )
)

# Email policies and limits, the address book and Microsoft's daily mail counts: each is read on its own, and one that
# fails or is refused is shown as unread, never as empty.
EXCHANGE += tuple(
    Endpoint(
        cmdlet,
        ("beta",),
        "Exchange.ManageAsApp and Global Reader",
        ("exchange",),
        api="exchange",
        fallback=fallback,
    )
    for fallback, cmdlets in (
        (
            "Undocumented InvokeCommand endpoint; without it the detailed reports that use it say it couldn't be read",
            (
                "Get-ActiveSyncDeviceAccessRule",
                "Get-ActiveSyncOrganizationSettings",
                "Get-ApplicationAccessPolicy",
                "Get-ArcConfig",
                "Get-AuthenticationPolicy",
                "Get-BlockedConnector",
                "Get-BlockedSenderAddress",
                "Get-DkimSigningConfig",
                "Get-ExternalInOutlook",
                "Get-HostedConnectionFilterPolicy",
                "Get-HostedOutboundSpamFilterRule",
                "Get-JournalRule",
                "Get-MobileDeviceMailboxPolicy",
                "Get-OrganizationRelationship",
                "Get-OwaMailboxPolicy",
                "Get-QuarantinePolicy",
                "Get-ReportSubmissionPolicy",
                "Get-RetentionPolicy",
                "Get-RetentionPolicyTag",
                "Get-SharingPolicy",
                "Get-TenantAllowBlockListSpoofItems",
            ),
        ),
        (
            "Asked once for every row; without it distribution lists still show, and the reports on it say it "
            "couldn't be read",
            (
                "Get-DynamicDistributionGroup",
                "Get-MailContact",
                "Get-MailUser",
            ),
        ),
        (
            "Asked only for a client marked as told about it; without it the detailed reports that use it say it "
            "couldn't be read",
            (
                "Get-SpoofIntelligenceInsight",
                "Get-User",
            ),
        ),
        (
            "Goes back 90 days; without it mail flow is still counted from the message trace",
            (
                "Get-MailFlowStatusReport",
                "Get-MailTrafficPolicyReport",
            ),
        ),
    )
    for cmdlet in cmdlets
)

# SharePoint's own REST API (``sharepoint_api.py``), for what Graph doesn't expose: SharePoint group members and
# inheritance. Paths are what follows a site's ``/_api``. Microsoft counts these against the same tenant
# SharePoint limits as Graph's SharePoint calls. ``/roleassignments`` (permission levels) isn't here on purpose:
# SharePoint refuses it to anyone without Full Control, so to every app with Sites.Read.All. It refuses such an app
# ``/web/webs`` (a site's subsites) too, so Graph lists those.
_SP_PERMISSION = label(SHAREPOINT_APP_ID, "Sites.Read.All")  # "SharePoint Sites.Read.All", not Graph's
SHAREPOINT: tuple[Endpoint, ...] = tuple(
    Endpoint(path, ("rest",), _SP_PERMISSION, ("sharepoint",), cost=cost, api="sharepoint", fallback=fallback)
    for path, cost, fallback in (
        (
            "/web",
            SP_ONE,
            "Asked first on each site; a refusal means the client hasn't approved the SharePoint permission yet",
        ),
        ("/web/sitegroups", SP_MANY, ""),
        (
            "/web/sitegroups/getbyid({group})/users",
            SP_MANY,
            "One group at a time, only on a site where a group that hides its members gets all of them refused; the "
            "report says which can't be read",
        ),
        ("/web/lists", SP_MANY, ""),
    )
)

# The audit log add-on's Office 365 Management Activity feed (``auditlog/feed.py``), signed in as the add-on app,
# never the shared one. Paths are what follows ``/api/v1.0/<tenant>/activity/feed``. The two POSTs are the only
# calls Office Sentry ever sends a client's Microsoft 365 that aren't reads, and only from an admin's action.
_FEED_PERMISSION = "ActivityFeed.Read (Office 365 Management APIs)"
MANAGEMENT: tuple[Endpoint, ...] = tuple(
    Endpoint(path, ("v1.0",), _FEED_PERMISSION, ("audit_feed",), api="management", fallback=fallback)
    for path, fallback in (
        (
            "/subscriptions/list",
            "Read to confirm a client approved the add-on and before each collection; a refusal means the client "
            "hasn't approved it, or removed it",
        ),
        (
            "/subscriptions/start",
            "POST, once per content type, after the client approved and an admin asked for the add-on; never sent by "
            "a collection",
        ),
        (
            "/subscriptions/stop",
            "POST, once per content type, when an admin switches the add-on off or deletes the client",
        ),
        ("/subscriptions/content", "Which audit records Microsoft has ready, a day at a time within its last 7 days"),
        ("/audit/{content}", "One batch of audit records; one that expired before it was read is noted as lost"),
    )
)

# Microsoft Purview's commands (``purview.py``), read once a night, each on its own: one that fails is shown as unread.
# Microsoft documents no rate for them, so a 429 is what slows them down, apart from Exchange's: it's another service.
PURVIEW: tuple[Endpoint, ...] = tuple(
    Endpoint(
        cmdlet,
        ("beta",),
        f"{label(PURVIEW_APP_ID, 'Exchange.ManageAsApp')} and Global Reader",
        ("purview",),
        api="purview",
        fallback=f"Documented through PowerShell only. Without it the Data protection report says {what} couldn't be "
        "read",
    )
    for cmdlet, what in (
        ("Get-DlpCompliancePolicy", "data loss policies"),
        ("Get-DlpComplianceRule", "what data loss rules do"),
        ("Get-Label", "sensitivity labels"),
        ("Get-LabelPolicy", "who is given which label"),
        ("Get-AutoSensitivityLabelPolicy", "automatic labels"),
        ("Get-RetentionCompliancePolicy", "retention policies"),
        ("Get-RetentionComplianceRule", "how long things are kept"),
        ("Get-ComplianceTag", "retention labels"),
        ("Get-ProtectionAlert", "alert rules"),
    )
)

# Defender for Endpoint's own API (``defender_api.py``), read once a night. Paths are what follows ``/api``.
DEFENDER: tuple[Endpoint, ...] = tuple(
    Endpoint(path, ("v1.0",), label(DEFENDER_APP_ID, permission), limits, api="defender", fallback=fallback)
    for path, permission, limits, fallback in (
        (
            "/machines",
            "Machine.Read.All",
            ("defender", "defender_hour"),
            "Without it devices are named by the exports, and how recently each reported isn't known",
        ),
        (
            "/machines/SoftwareInventoryByMachine",
            "Software.Read.All",
            ("defender_export", "defender_export_hour"),
            "Without it the report says software out of support couldn't be read",
        ),
        (
            "/machines/SoftwareVulnerabilitiesByMachine",
            "Vulnerability.Read.All",
            ("defender_export", "defender_export_hour"),
            "Without it the report says weaknesses couldn't be read",
        ),
        (
            "/recommendations",
            "SecurityRecommendation.Read.All",
            ("defender", "defender_hour"),
            "Without it the report can't say which version to update to",
        ),
    )
)

# Azure Resource Manager (``arm.py``), only for the clients Azure is switched on for (``azure.py``). GET only: the
# client refuses a path that isn't here, and sends the version named here. Access comes from Azure's own Reader role,
# which the client gives Office Sentry's app; no permission on the app covers it. Versions are the ones Microsoft
# documents each call with.
READER = "Reader (an Azure role)"
_SUB = "/subscriptions/{subscription}"
_IN_GROUP = _SUB + "/resourceGroups/{group}/providers"
AZURE: tuple[Endpoint, ...] = tuple(
    Endpoint(path, (version,), READER, ("azure",), api="azure", fallback=fallback)
    for path, version, fallback in (
        ("/subscriptions", "2022-12-01", "Asked first; no subscription in the answer means the role isn't there yet"),
        (f"{_SUB}/resources", "2021-04-01", "Without it the reports say what's in the subscription isn't known"),
        (
            f"{_SUB}/providers/Microsoft.Consumption/budgets",
            "2024-08-01",
            "Without it spending is shown as not known; a resold plan can hide it",
        ),
        (
            f"{_SUB}/providers/Microsoft.Advisor/recommendations",
            "2025-01-01",
            "Without it ways to save and services being retired are shown as not known",
        ),
        (f"{_SUB}/providers/Microsoft.Compute/virtualMachines", "2025-04-01", "Without it servers aren't known"),
        (
            f"{_IN_GROUP}/Microsoft.Compute/virtualMachines/{{vm}}/instanceView",
            "2025-04-01",
            "One server at a time; one that couldn't be read is shown as not known",
        ),
        (f"{_SUB}/providers/Microsoft.RecoveryServices/vaults", "2025-02-01", "Without it backups aren't known"),
        (
            f"{_IN_GROUP}/Microsoft.RecoveryServices/vaults/{{vault}}/backupProtectedItems",
            "2025-02-01",
            "Without it a server with no backup found is shown as not known",
        ),
        (
            f"{_SUB}/providers/Microsoft.DataProtection/backupVaults",
            "2025-07-01",
            "The newer kind of vault, for disks, storage and databases; without it those aren't known",
        ),
        (
            f"{_IN_GROUP}/Microsoft.DataProtection/backupVaults/{{vault}}/backupInstances",
            "2025-07-01",
            "Without it what the newer kind of vault backs up isn't known",
        ),
        (f"{_SUB}/providers/Microsoft.Authorization/roleAssignments", "2022-04-01", "Without it access isn't known"),
        (
            f"{_SUB}/providers/Microsoft.Authorization/roleDefinitions",
            "2022-04-01",
            "Without it roles are named by their ID, and what they allow isn't known",
        ),
        (
            f"{_SUB}/providers/Microsoft.Authorization/roleEligibilityScheduleInstances",
            "2020-10-01",
            "Needs Entra ID P2; without it roles people can switch on aren't known",
        ),
        (
            f"{_SUB}/providers/Microsoft.Security/secureScores",
            "2020-01-01",
            "Shown as not set up where Defender for Cloud has never been opened",
        ),
        (f"{_SUB}/providers/Microsoft.Security/assessments", "2020-01-01", "As above"),
        (f"{_SUB}/providers/Microsoft.Security/assessmentMetadata", "2020-01-01", "Without it severity isn't known"),
        (f"{_SUB}/providers/Microsoft.Security/pricings", "2024-01-01", "Without it Defender plans aren't known"),
        (
            f"{_SUB}/providers/Microsoft.Network/publicIPAddresses",
            "2024-05-01",
            "Without it what's open to the internet isn't known",
        ),
        (f"{_SUB}/providers/Microsoft.Network/networkSecurityGroups", "2024-05-01", "As above"),
        (f"{_SUB}/providers/Microsoft.Network/networkInterfaces", "2024-05-01", "As above"),
    )
)

_EXCHANGE = {e.path: e for e in EXCHANGE}
_PURVIEW = {e.path: e for e in PURVIEW}
_ID = re.compile(
    r"/(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|b![^/]+|[^/]*,[^/]*)(?=/|$)", re.IGNORECASE
)


def _selected(url: str, params: dict | None) -> set[str]:
    query = dict(parse_qsl(urlsplit(url).query))
    query.update(params or {})
    return set(str(query.get("$select", "")).split(","))


def split(url: str) -> tuple[str, str]:
    """``(version, path)`` of a full Graph URL, e.g. ``("v1.0", "/users/abc/drive")``."""
    path = urlsplit(url).path
    _, version, rest = (path.split("/", 2) + ["", ""])[:3]
    return version, "/" + rest


def graph(url: str, params: dict | None = None) -> Endpoint | None:
    """The catalogue entry for a Graph request (full URL, as sent, plus its query parameters)."""
    version, path = split(url)
    for endpoint in GRAPH:
        if (
            version in endpoint.versions
            and endpoint.pattern.match(path)
            and (not endpoint.select or endpoint.select in _selected(url, params))
        ):
            return endpoint
    return None


def graph_key(url: str, params: dict | None = None) -> str:
    """How telemetry groups a Graph request: its catalogue path, or (not catalogued) the path with IDs blanked."""
    endpoint = graph(url, params)
    version, path = split(url)
    if endpoint is not None:
        return endpoint.key(version)
    return f"{version} {_ID.sub('/{id}', path)}"


def exchange(cmdlet: str) -> Endpoint | None:
    return _EXCHANGE.get(cmdlet)


def purview(cmdlet: str) -> Endpoint | None:
    return _PURVIEW.get(cmdlet)


def sharepoint_path(url: str) -> str:
    """The part of a SharePoint REST URL after the site's ``/_api`` (``/web/sitegroups``)."""
    path = urlsplit(url).path
    return path.split("/_api", 1)[1] if "/_api" in path else path


def sharepoint(url: str) -> Endpoint | None:
    """The catalogue entry for a SharePoint REST request (full URL, any site)."""
    path = sharepoint_path(url)
    return next((e for e in SHAREPOINT if e.pattern.match(path)), None)


def sharepoint_key(url: str) -> str:
    endpoint = sharepoint(url)
    if endpoint is not None:
        return endpoint.key()
    return "SharePoint " + re.sub(r"\(guid'[^']*'\)", "({id})", sharepoint_path(url))


def defender_path(url: str) -> str:
    """The part of a Defender for Endpoint URL after ``/api`` (``/machines``)."""
    return urlsplit(url).path.removeprefix("/api")


def defender(url: str) -> Endpoint | None:
    """The catalogue entry for a Defender for Endpoint request (full URL)."""
    path = defender_path(url)
    return next((e for e in DEFENDER if e.pattern.match(path)), None)


def defender_key(url: str) -> str:
    endpoint = defender(url)
    return endpoint.key() if endpoint is not None else "Defender " + defender_path(url)


def management_path(url: str) -> str:
    """The part of an audit feed URL after ``/activity/feed`` (``/subscriptions/list``)."""
    path = urlsplit(url).path
    return path.split("/activity/feed", 1)[1] if "/activity/feed" in path else path


def management(url: str) -> Endpoint | None:
    """The catalogue entry for an audit feed request (full URL, any tenant)."""
    path = management_path(url)
    return next((e for e in MANAGEMENT if e.pattern.match(path)), None)


def management_key(url: str) -> str:
    endpoint = management(url)
    return endpoint.key() if endpoint is not None else "Audit feed " + management_path(url)


def azure(url: str) -> Endpoint | None:
    """The catalogue entry for an Azure request (full URL or path). Azure ignores case in its paths, and can write
    the ones it sends back differently."""
    path = urlsplit(url).path
    return next((e for e in AZURE if re.fullmatch(e.pattern.pattern, path, re.IGNORECASE)), None)


def azure_key(url: str) -> str:
    endpoint = azure(url)
    return endpoint.key() if endpoint is not None else "Azure " + _ID.sub("/{id}", urlsplit(url).path)
