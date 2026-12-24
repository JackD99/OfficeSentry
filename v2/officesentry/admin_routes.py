"""What lets somebody, or an app, end up with admin rights they don't hold: which admin roles and which permissions
lead to more than they say. Shared by the collector that reads who controls such apps (``collectors/admin_apps.py``)
and the Routes to admin report.

``full`` is a way to Global Administrator, or as good as: handing out any admin role, or changing how admins sign in.
Microsoft marks these roles and permissions as ones that can lead to more privilege. Permissions that change people,
groups or policies without reaching admin rights are left to Apps and consents (``app_access.BROAD``).
"""

from __future__ import annotations

from dataclasses import dataclass

GLOBAL_ADMIN = "Global Administrator"
# A power that only leads somewhere when the client has something for it to act on.
GROUP = "group"  # a group that holds an admin role
APP = "app"  # an app that could itself hand out admin rights


@dataclass(frozen=True)
class Power:
    can: str  # after "can": "give anyone any admin role"
    through: str = ""


_ANY_ROLE = Power("give anyone any admin role")
_SIGN_IN = Power("change how anyone signs in, Global Administrators included")
_DOMAINS = Power("change how everyone at the client's domains signs in")
_ROLE_GROUPS = Power("put anyone in a group that holds an admin role", GROUP)
_ANY_APP = Power("act as any app the client has", APP)

# Admin roles that reach further than their name says.
ROLE_POWERS: dict[str, Power] = {
    GLOBAL_ADMIN: Power("do anything"),
    "Privileged Role Administrator": _ANY_ROLE,
    "Privileged Authentication Administrator": _SIGN_IN,
    "Partner Tier2 Support": _SIGN_IN,
    "Hybrid Identity Administrator": _DOMAINS,
    "Domain Name Administrator": _DOMAINS,
    "External Identity Provider Administrator": _DOMAINS,
    "Application Administrator": _ANY_APP,
    "Cloud Application Administrator": _ANY_APP,
}
# The roles that can be given for one app alone, whose holder then controls it as its owner does.
APP_ROLES = ("Application Administrator", "Cloud Application Administrator")

# Application permissions on Microsoft Graph, which an app uses by itself with nobody signed in.
PERMISSION_POWERS: dict[str, Power] = {
    "RoleManagement.ReadWrite.Directory": _ANY_ROLE,
    "RoleAssignmentSchedule.ReadWrite.Directory": _ANY_ROLE,
    "RoleEligibilitySchedule.ReadWrite.Directory": _ANY_ROLE,
    "PrivilegedAccess.ReadWrite.AzureAD": _ANY_ROLE,
    "AppRoleAssignment.ReadWrite.All": Power("give itself any other permission"),
    "UserAuthenticationMethod.ReadWrite.All": _SIGN_IN,
    "Domain.ReadWrite.All": _DOMAINS,
    "Domain-InternalFederation.ReadWrite.All": _DOMAINS,
    "PrivilegedAccess.ReadWrite.AzureADGroup": _ROLE_GROUPS,
    "PrivilegedAssignmentSchedule.ReadWrite.AzureADGroup": _ROLE_GROUPS,
    "PrivilegedEligibilitySchedule.ReadWrite.AzureADGroup": _ROLE_GROUPS,
    "Application.ReadWrite.All": _ANY_APP,
}


def matters(role: dict) -> bool:
    """Whether a stored role assignment gives admin rights worth a route: a privileged role, or one of these."""
    return role.get("privileged") is True or role.get("roleName") in ROLE_POWERS


def everywhere(role: dict) -> bool:
    """Whether a role covers the whole client, not one administrative unit or app."""
    return role.get("directoryScopeId") in (None, "/")


def is_app(principal_type) -> bool:
    """Whether a role holder or an owner is an app (or an AI agent, which is one) and not a person or a group."""
    return isinstance(principal_type, str) and principal_type not in ("", "user", "group", "unknown")


# How reading a part went, as the collector stores it.
READ, WAITING, FAILED, CUT = "read", "waiting", "failed", "cut"
COLLECTOR = "admin_apps"
