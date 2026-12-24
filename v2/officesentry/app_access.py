"""Which permissions make an app worth a second look, shared by the app checks, the apps and agents reports and admin
activity."""

from __future__ import annotations

HIGH_RISK_PERMISSIONS = {
    "Mail.Read",
    "Mail.ReadWrite",
    "Mail.Send",
    "MailboxSettings.ReadWrite",
    "full_access_as_app",
    "Exchange.ManageAsApp",
    "Files.Read.All",
    "Files.ReadWrite.All",
    "Sites.Read.All",
    "Sites.ReadWrite.All",
    "Sites.FullControl.All",
    "Directory.ReadWrite.All",
    "User.ReadWrite.All",
    "Group.ReadWrite.All",
    "RoleManagement.ReadWrite.Directory",
    "Application.ReadWrite.All",
    "AppRoleAssignment.ReadWrite.All",
    "Policy.ReadWrite.ConditionalAccess",
    "UserAuthenticationMethod.ReadWrite.All",
    "Domain.ReadWrite.All",
}
SENSITIVE_DELEGATED = {
    "Mail.Read",
    "Mail.ReadWrite",
    "Mail.Send",
    "Mail.Read.Shared",
    "Mail.ReadWrite.Shared",
    "full_access_as_user",
    "EWS.AccessAsUser.All",
    "Files.Read.All",
    "Files.ReadWrite.All",
    "Sites.Read.All",
    "Sites.ReadWrite.All",
    "Directory.ReadWrite.All",
    "Directory.AccessAsUser.All",
    "User.ReadWrite.All",
    "MailboxSettings.ReadWrite",
}
# Write access an app could use to take the tenant over: give itself or anyone an admin role, a password, a secret
# or more access, or switch off what protects sign-in.
TAKEOVER = {
    "AppRoleAssignment.ReadWrite.All",
    "Application.ReadWrite.All",
    "DelegatedPermissionGrant.ReadWrite.All",
    "Directory.AccessAsUser.All",
    "Directory.ReadWrite.All",
    "Domain.ReadWrite.All",
    "Group.ReadWrite.All",
    "Policy.ReadWrite.AuthenticationMethod",
    "Policy.ReadWrite.Authorization",
    "Policy.ReadWrite.ConditionalAccess",
    "Policy.ReadWrite.PermissionGrant",
    "PrivilegedAccess.ReadWrite.AzureAD",
    "RoleAssignmentSchedule.ReadWrite.Directory",
    "RoleEligibilitySchedule.ReadWrite.Directory",
    "RoleManagement.ReadWrite.Directory",
    "User.ReadWrite.All",
    "UserAuthenticationMethod.ReadWrite.All",
}
BROAD = HIGH_RISK_PERMISSIONS | SENSITIVE_DELEGATED | TAKEOVER
_WRITTEN = {name.lower(): name for name in BROAD}


def scopes_in(text: str | None) -> list[str]:
    """The delegated permissions in a grant's text. Whoever makes a grant through Graph types it, so a powerful one is
    known in any case and given as Microsoft writes it."""
    return sorted({_WRITTEN.get(s.lower(), s) for s in (text or "").split()})
