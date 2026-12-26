"""Which permissions make an app worth a second look, shared by the app checks, the apps and agents reports and admin
activity."""

from __future__ import annotations

from .devices import parse_ts
from .text import day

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


NOT_READ_YET = "Not read yet"  # collected before Office Sentry read them, or Microsoft didn't list them


def _one_each(credentials: list[dict]) -> list[dict]:
    """A certificate an app signs people in with (SAML) is listed three times: to sign, to check a signature, and the
    password that opens it. Only the first is kept, so one certificate reads as one."""
    signing = [c for c in credentials if c.get("type") == "certificate" and c.get("usage") == "Sign"]
    ids = {c.get("keyId") for c in signing if c.get("keyId")}
    dates = {(c.get("startDateTime"), c.get("endDateTime")) for c in signing}
    return [
        c
        for c in credentials
        if c in signing
        or not (
            (c.get("type") == "secret" and c.get("keyId") in ids)
            or (c.get("usage") == "Verify" and (c.get("startDateTime"), c.get("endDateTime")) in dates)
        )
    ]


def sign_on_certificates(snap) -> list[tuple[dict, list[dict]]] | None:
    """Each app people sign in to with a certificate Microsoft 365 holds for it (SAML single sign-on), with those
    certificates, the one that lasts longest last. Which of several is in use isn't something Office Sentry reads.
    None when no app's certificates have been read. Office Sentry's own app and Microsoft's are left out."""
    apps = [
        sp
        for sp in snap.objects("app_consents", "service_principal") or []
        if sp.get("microsoft") is not True and str(sp.get("appId") or "").lower() not in snap.own_app_ids
    ]
    if apps and not any(isinstance(sp.get("credentials"), list) for sp in apps):
        return None
    out = []
    for sp in apps:
        held = [c for c in sp.get("credentials") or [] if isinstance(c, dict)]
        signing = [c for c in held if c.get("usage") == "Sign" and parse_ts(c.get("endDateTime"))]
        if signing:
            out.append((sp, sorted(signing, key=lambda c: parse_ts(c["endDateTime"]))))
    return out


def keys_text(credentials: list[dict] | None, read) -> list[str] | str:
    """Each secret and certificate on an app in words, newest first: "Secret from 3 Oct 2026 to 3 Oct 2027". "None" when
    it has none and ``NOT_READ_YET`` when that isn't known. ``read`` is when it was read, to say what had expired."""
    if credentials is None:
        return NOT_READ_YET
    out = []
    for c in sorted(_one_each(credentials), key=lambda c: str(c.get("startDateTime") or ""), reverse=True):
        kind = "Sign-in certificate" if c.get("usage") == "Sign" else str(c.get("type") or "secret").capitalize()
        starts, ends = (d if parse_ts(d) else "" for d in (c.get("startDateTime"), c.get("endDateTime")))
        dates = f"from {day(starts)} to {day(ends)}" if starts and ends else f"ends {day(ends)}" if ends else ""
        out.append(" ".join(w for w in (kind, dates) if w) + (" (expired)" if ends and parse_ts(ends) <= read else ""))
    return out or "None"
