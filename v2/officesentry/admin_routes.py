"""What lets somebody, or an app, end up with admin rights they don't hold: which admin roles and which permissions
lead to more than they say. Shared by the collector that reads who controls such apps (``collectors/admin_apps.py``)
and the Routes to admin report.

Reaching everything is a way to Global Administrator, or as good as: handing out any admin role, or changing how
admins sign in. Permissions that change people, groups or policies without reaching admin rights are left to Apps and
consents (``app_access.BROAD``).

Compared on ``COMPARED`` with Microsoft's own pages, which change: "Microsoft Entra built-in roles" (the roles it marks
as privileged, and what each may do), "Assign Microsoft Entra roles with administrative unit scope" and "Microsoft
Graph permissions reference".
"""

from __future__ import annotations

from dataclasses import dataclass

COMPARED = "2026-12-24"

GLOBAL_ADMIN = "Global Administrator"
# A power that only leads somewhere when the client has something for it to act on.
GROUP = "group"  # a group that holds an admin role
APP = "app"  # an app that could itself hand out admin rights


@dataclass(frozen=True)
class Power:
    can: str  # after "can": "give anyone any admin role"
    through: str = ""
    full: bool = True  # reaches everything; False for a step on the way, or one that depends on what isn't read here


_ANY_ROLE = Power("give anyone any admin role")
_SIGN_IN = Power("change how anyone signs in, Global Administrators included")
_DOMAINS = Power("change how everyone at the client's domains signs in")
_ROLE_GROUPS = Power("put anyone in a group that holds an admin role", GROUP)
_ANY_APP = Power("act as any app the client has", APP)
_SELF = Power("give itself any other permission")
_SECOND_FACTOR = Power("change a second factor for anyone", full=False)

# Admin roles that reach further than their name says.
ROLE_POWERS: dict[str, Power] = {
    GLOBAL_ADMIN: Power("do anything"),
    "Privileged Role Administrator": _ANY_ROLE,
    "Privileged Authentication Administrator": _SIGN_IN,
    "Partner Tier2 Support": _SIGN_IN,
    "Security Administrator": _DOMAINS,
    "Hybrid Identity Administrator": _DOMAINS,
    "Domain Name Administrator": _DOMAINS,
    "External Identity Provider Administrator": _DOMAINS,
    "Application Administrator": _ANY_APP,
    "Cloud Application Administrator": _ANY_APP,
    "Partner Tier1 Support": _ANY_APP,
}
# The roles that can be given for one app alone, whose holder then controls it as its owner does.
APP_ROLES = ("Application Administrator", "Cloud Application Administrator")
# The one role that reaches admins too when it's given for one administrative unit: how anyone in the unit signs in.
# The others that can be given for a unit leave its admins out.
UNIT_ROLE = "Privileged Authentication Administrator"
UNIT_SCOPE = "/administrativeUnits/"

# Every role Microsoft marks as privileged. The admin reports go by a shorter list (``PRIVILEGED_ROLE_NAMES`` in
# ``collectors/identity.py``), whose others count here too.
PRIVILEGED = frozenset(
    {
        "Agent ID Administrator",
        "AI Administrator",
        "AI Reader",
        "Application Administrator",
        "Application Developer",
        "Attribute Provisioning Administrator",
        "Attribute Provisioning Reader",
        "Authentication Administrator",
        "Authentication Extensibility Administrator",
        "Authentication Extensibility Password Administrator",
        "B2C IEF Keyset Administrator",
        "Cloud Application Administrator",
        "Cloud Device Administrator",
        "Conditional Access Administrator",
        "Directory Writers",
        "Domain Name Administrator",
        "Entra SOC Identity Responder",
        "External Identity Provider Administrator",
        "Global Administrator",
        "Global Reader",
        "Helpdesk Administrator",
        "Hybrid Identity Administrator",
        "Identity Governance Administrator",
        "Intune Administrator",
        "Lifecycle Workflows Administrator",
        "Partner Tier1 Support",
        "Partner Tier2 Support",
        "Password Administrator",
        "Privileged Authentication Administrator",
        "Privileged Role Administrator",
        "Security Administrator",
        "Security Operator",
        "Security Reader",
        "Tenant Governance Administrator",
        "User Administrator",
    }
)

# Application permissions on Microsoft Graph, which an app uses by itself with nobody signed in.
PERMISSION_POWERS: dict[str, Power] = {
    "RoleManagement.ReadWrite.Directory": _ANY_ROLE,
    "RoleAssignmentSchedule.ReadWrite.Directory": _ANY_ROLE,
    "RoleEligibilitySchedule.ReadWrite.Directory": _ANY_ROLE,
    "PrivilegedAccess.ReadWrite.AzureAD": _ANY_ROLE,
    "AppRoleAssignment.ReadWrite.All": _SELF,
    "PrivilegedAssignmentSchedule.ReadWrite.EntraAppRole": _SELF,
    "PrivilegedEligibilitySchedule.ReadWrite.EntraAppRole": _SELF,
    "UserAuthenticationMethod.ReadWrite.All": _SIGN_IN,
    # The same in parts: these three are enough to sign in as somebody, the others only change their second factor.
    "UserAuthMethod-TAP.ReadWrite.All": _SIGN_IN,
    "UserAuthMethod-Passkey.ReadWrite.All": _SIGN_IN,
    "UserAuthMethod-Password.ReadWrite.All": _SIGN_IN,
    "UserAuthMethod-Email.ReadWrite.All": _SECOND_FACTOR,
    "UserAuthMethod-External.ReadWrite.All": _SECOND_FACTOR,
    "UserAuthMethod-HardwareOATH.ReadWrite.All": _SECOND_FACTOR,
    "UserAuthMethod-MicrosoftAuthApp.ReadWrite.All": _SECOND_FACTOR,
    "UserAuthMethod-Phone.ReadWrite.All": _SECOND_FACTOR,
    "UserAuthMethod-PlatformCred.ReadWrite.All": _SECOND_FACTOR,
    "UserAuthMethod-QR.ReadWrite.All": _SECOND_FACTOR,
    "UserAuthMethod-SoftwareOATH.ReadWrite.All": _SECOND_FACTOR,
    "UserAuthMethod-WindowsHello.ReadWrite.All": _SECOND_FACTOR,
    # Not enough alone: Microsoft says an app also needs at least the User Administrator role (Update user).
    "User-PasswordProfile.ReadWrite.All": Power(
        "reset people's passwords together with a role such as User Administrator", full=False
    ),
    "Domain.ReadWrite.All": _DOMAINS,
    "Domain-InternalFederation.ReadWrite.All": _DOMAINS,
    "PrivilegedAccess.ReadWrite.AzureADGroup": _ROLE_GROUPS,
    "PrivilegedAssignmentSchedule.ReadWrite.AzureADGroup": _ROLE_GROUPS,
    "PrivilegedEligibilitySchedule.ReadWrite.AzureADGroup": _ROLE_GROUPS,
    "Application.ReadWrite.All": _ANY_APP,
    "EntitlementManagement.ReadWrite.All": Power("change who gets any access package", full=False),
    # Role definitions, and multi-scope role assignments with their scopes. Microsoft doesn't yet say on which calls.
    "RoleManagement-Authorization.ReadWrite.All": Power(
        "change what admin roles allow and give them out over several scopes", full=False
    ),
    "Policy.ReadWrite.PermissionGrant": Power("change who may approve what apps ask for", full=False),
    # Both decide whose certificates are trusted, which matters where people sign in with one.
    "Organization.ReadWrite.All": Power("change which certificates people can sign in with", full=False),
    "PublicKeyInfrastructure.ReadWrite.All": Power("change which certificates people can sign in with", full=False),
}


def matters(role: dict) -> bool:
    """Whether a stored role assignment gives admin rights worth a route: a privileged role, or one of these."""
    return role.get("privileged") is True or role.get("roleName") in PRIVILEGED or role.get("roleName") in ROLE_POWERS


def everywhere(role: dict) -> bool:
    """Whether a role covers the whole client, not one administrative unit or app."""
    return role.get("directoryScopeId") in (None, "/")


def kind_unread(principal_type) -> bool:
    """Whether Microsoft gave no details of a role's holder, so it could be a person, a group or an app."""
    return not isinstance(principal_type, str) or principal_type in ("", "unknown")


def is_app(principal_type) -> bool:
    """Whether a role holder or an owner is an app (or an AI agent, which is one) and not a person or a group."""
    return isinstance(principal_type, str) and principal_type not in ("", "user", "group", "unknown")


# How reading a part went, as the collector stores it.
READ, WAITING, FAILED, CUT = "read", "waiting", "failed", "cut"
COLLECTOR = "admin_apps"
