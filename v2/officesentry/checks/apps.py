"""Checks on third-party apps, their permissions and credentials, and user consent."""

from __future__ import annotations

from datetime import datetime

from .. import devices, happened
from ..app_access import HIGH_RISK_PERMISSIONS, SENSITIVE_DELEGATED
from ..snapshot import TenantSnapshot
from ..text import day, every, listed, nouns, plural, verb
from .base import SEVERITY_RANK, Finding, _unavailable, rule


def app_risks(snap: TenantSnapshot) -> list[dict] | None:
    """Third-party apps with what they hold and how risky it is (shared with the Apps report)."""
    sps = snap.objects("app_consents", "service_principal")
    if sps is None:
        return None
    own = snap.own_app_ids
    perms = snap.objects("app_consents", "app_permission") or []
    grants = snap.objects("app_consents", "delegated_grant") or []
    out = []
    for sp in sps:
        if sp.get("microsoft") or sp.get("type") != "Application" or (sp.get("appId") or "").lower() in own:
            continue
        app_perms = sorted({p["permission"] for p in perms if p.get("clientId") == sp["_id"] and p.get("permission")})
        tenant_scopes, user_scopes, users = set(), set(), set()
        for g in grants:
            if g.get("clientId") != sp["_id"]:
                continue
            if g.get("consentType") == "AllPrincipals":
                tenant_scopes.update(g.get("scopes") or [])
            else:
                user_scopes.update(g.get("scopes") or [])
                users.add(g.get("principalId"))
        if not (app_perms or tenant_scopes or user_scopes):
            continue
        risky_app = sorted(set(app_perms) & HIGH_RISK_PERMISSIONS)
        risky_tenant = sorted(tenant_scopes & SENSITIVE_DELEGATED)
        risky_user = sorted(user_scopes & SENSITIVE_DELEGATED)
        verified = bool(sp.get("verifiedPublisher"))
        if risky_app:
            severity = "medium" if verified else "high"
        elif risky_tenant:
            severity = "medium"
        elif risky_user and not verified:
            severity = "low"
        else:
            severity = None
        # A disabled app can't get tokens, so what it holds can't be used until someone turns it back on.
        disabled = sp.get("accountEnabled") is False
        if disabled and severity:
            severity = "low"
        out.append(
            {
                "id": sp["_id"],
                "name": sp.get("displayName") or sp["_id"],
                "publisher": sp.get("verifiedPublisher") or sp.get("publisherName") or "",
                "verified": verified,
                "app_permissions": app_perms,
                "tenant_scopes": sorted(tenant_scopes),
                "user_scopes": sorted(user_scopes),
                "users": len(users),
                "severity": severity,
                "disabled": disabled,
                "risky": risky_app + [s for s in risky_tenant + risky_user if s not in risky_app],
            }
        )
    out.sort(key=lambda a: (SEVERITY_RANK.get(a["severity"] or "info", 9), a["name"].lower()))
    return out


@rule(
    "risky_app_permissions",
    "Third-party apps hold only the access they need",
    "Third-party apps hold wide access to mail, files or the directory",
    "Apps",
    "Review each app with the people who use it. Remove apps nobody recognises (Enterprise applications > Delete), "
    "and for the rest confirm the vendor and that it still needs mailbox or file access.",
)
def risky_app_permissions(snap: TenantSnapshot, now: datetime):
    apps = app_risks(snap)
    if apps is None:
        return _unavailable("App data hasn't been collected yet")
    findings = []
    for a in apps:
        if not a["severity"]:
            continue
        who = "unverified publisher" if not a["verified"] else f"verified publisher {a['publisher']}"
        if set(a["risky"]) & set(a["app_permissions"]):
            how = "application permission"
        elif set(a["risky"]) & set(a["tenant_scopes"]):
            how = "consented for all users"
        else:
            how = f"consented by {plural(a['users'], 'user')}"
        state = " (disabled)" if a["disabled"] else ""
        findings.append(Finding(a["severity"], a["name"], f"{', '.join(a['risky'])} ({how}; {who}){state}", a["id"]))
    return (
        ("fail", f"{plural(len(findings), 'app')} with access to mail, files or the directory", findings)
        if findings
        else ("pass", f"No third-party app holds high-risk access ({plural(len(apps), 'app')} reviewed)", [])
    )


def _authorization_policy(snap: TenantSnapshot):
    rows = snap.objects("tenant_policies", "authorization_policy")
    return rows[0] if rows else None


# Microsoft's built-in user consent policies: verified publishers, permissions classified as low impact.
LIMITED_CONSENT_POLICIES = ("microsoft-user-default-low", "microsoft-user-default-recommended")
LEGACY_CONSENT_POLICY = "microsoft-user-default-legacy"
SELF_CONSENT = "ManagePermissionGrantsForSelf."


def _self_consent_policies(policy: dict) -> list[str]:
    """The permission grant policies users may consent under for themselves, by ID."""
    return [
        p[len(SELF_CONSENT) :]
        for p in policy.get("permissionGrantPolicies") or []
        if isinstance(p, str) and p.startswith(SELF_CONSENT)
    ]


def user_consent_level(policy: dict) -> str:
    """'any' (legacy: any app), 'limited' (users can consent to some apps) or 'off'.

    'limited' includes custom consent policies, which ``custom_consent_policies`` names.
    """
    assigned = _self_consent_policies(policy)
    if LEGACY_CONSENT_POLICY in assigned:
        return "any"
    return "limited" if assigned else "off"


def custom_consent_policies(policy: dict) -> list[str]:
    """User consent policies other than Microsoft's built-in ones: Office Sentry can't tell what they allow."""
    return [
        p for p in _self_consent_policies(policy) if p not in LIMITED_CONSENT_POLICIES and p != LEGACY_CONSENT_POLICY
    ]


@rule(
    "user_consent",
    "Users can't consent to apps on their own",
    "Users can give apps access to company data on their own",
    "Apps",
    'Set user consent to "Allow user consent for apps from verified publishers, for selected permissions" '
    "or turn it off and use the admin consent workflow. Consent phishing relies on this setting. If people can approve "
    "apps Microsoft thinks are risky, turn that off too: set allowUserConsentForRiskyApps to false with Microsoft "
    "Graph PowerShell (Update-MgPolicyAuthorizationPolicy).",
    revised="2.22",
)
def user_consent(snap: TenantSnapshot, now: datetime):
    policy = _authorization_policy(snap)
    if policy is None:
        return _unavailable("Consent settings haven't been collected yet")
    level = user_consent_level(policy)
    # Off unless somebody turned it on, and it changes nothing where nobody can approve an app at all.
    risky = (
        [
            Finding(
                "medium",
                "Tenant",
                "Users can approve apps Microsoft thinks are risky. Microsoft sends those to an admin unless somebody "
                "turns that off",
                "risky-apps",
            )
        ]
        if level != "off" and policy.get("allowUserConsentForRiskyApps") is True
        else []
    )
    if level == "any":
        return (
            "fail",
            "Users can consent to any app" + (", risky ones included" if risky else ""),
            [Finding("medium", "Tenant", "Any user can grant any app access to their mail and files"), *risky],
        )
    if custom := custom_consent_policies(policy):
        names = nouns(len(custom), "custom consent policy", "custom consent policies")
        what = "it allows" if len(custom) == 1 else "they allow"
        return (
            "fail",
            "Custom consent policy: users consent to apps under rules set for this tenant",
            [
                Finding(
                    "low", "Tenant", f"Users can consent to apps under {names} {', '.join(custom)}; review what {what}"
                ),
                *risky,
            ],
        )
    if risky:
        return ("fail", "Users can consent to apps Microsoft thinks are risky", risky)
    if level == "limited":
        return _still_approved(snap, "Users can consent only to verified publishers' low-risk permissions", True)
    return _still_approved(snap, "User consent is turned off", False)


def _still_approved(snap: TenantSnapshot, setting: str, powerful: bool):
    """The answer once people can't approve just any app: who did all the same. ``powerful``: they may approve some, so
    only one that reaches mail, files or the directory counts."""

    def strict(then: TenantSnapshot) -> bool:
        policy = _authorization_policy(then)
        allowed = ("off", "limited") if powerful else ("off",)
        return bool(policy) and user_consent_level(policy) in allowed and not custom_consent_policies(policy)

    found = happened.compare(snap, happened.approved_apps(snap, powerful), "tenant_policies", strict)
    did = "approved a powerful app" if powerful else "approved an app"
    if not found.past:
        return ("pass", setting + found.backed(f"nobody has {did}", did), [])
    findings = [
        Finding(
            "medium",
            p.label,
            f"Approved {listed(p.how) or 'an app'} for themselves {p.often}, though the setting doesn't allow it",
            p.uid,
            seen=True,
        )
        for p in found.past
    ]
    return (
        "fail",
        setting + found.but(did),
        findings,
        "Look at each app with the person (Entra admin center > Enterprise apps > the app > Permissions) and delete it "
        "if nobody knows it. Then check whether they approved it with an admin role they've since given up. A finding "
        f"closes {happened.DAYS} days after the last approval.",
    )


# Entra Connect's provisioning apps (ConnectSyncProvisioning_<server>) renew their own 90-day certificate
# 27 to 30 days before it expires, so one inside the usual 30 days is only a problem once that's overdue.
SELF_RENEWING_PREFIXES = ("ConnectSyncProvisioning_",)
SELF_RENEWING_DAYS = 7
CREDENTIAL_DAYS = 30


def _warn_days(app: dict) -> int:
    """How many days before its last credential expires an app registration is flagged."""
    name = app.get("displayName")
    if isinstance(name, str) and name.startswith(SELF_RENEWING_PREFIXES):
        return SELF_RENEWING_DAYS
    return CREDENTIAL_DAYS


@rule(
    "app_credentials",
    "App secrets and certificates are current",
    "App secrets or certificates have expired or soon will",
    "Apps",
    "Renew credentials before they expire to avoid an outage, and delete app registrations whose "
    "credentials have all expired if nothing uses them any more.",
)
def app_credentials(snap: TenantSnapshot, now: datetime):
    apps = snap.objects("app_consents", "application")
    if apps is None:
        return _unavailable("App data hasn't been collected yet")
    findings = []
    covered = 0  # apps with a credential inside 30 days and another that lasts
    renewing = 0  # Entra Connect certificates inside 30 days that it will renew itself
    for a in apps:
        ends = [c["endDateTime"] for c in a.get("credentials") or [] if devices.parse_ts(c.get("endDateTime"))]
        if not ends:
            continue
        latest = max(ends)
        latest_ts = devices.parse_ts(latest).timestamp()
        days = _warn_days(a)
        soon = now.timestamp() + days * 86400
        renewing += days < CREDENTIAL_DAYS and soon <= latest_ts < now.timestamp() + CREDENTIAL_DAYS * 86400
        covered += days == CREDENTIAL_DAYS and any(
            now.timestamp() <= devices.parse_ts(e).timestamp() < soon <= latest_ts for e in ends
        )
        if latest_ts < now.timestamp():
            findings.append(
                Finding(
                    "low",
                    a.get("displayName") or a["_id"],
                    f"{every(len(ends), 'credential', start=True)} expired, last on {day(latest)}",
                    a["_id"],
                )
            )
        elif latest_ts < soon:
            findings.append(
                Finding(
                    "medium",
                    a.get("displayName") or a["_id"],
                    f"Last valid credential expires {day(latest)}"
                    + ("; Entra Connect should have renewed it by now" if days < CREDENTIAL_DAYS else ""),
                    a["_id"],
                )
            )
    if findings:
        return ("fail", f"{plural(len(findings), 'app registration')} with expiring or expired credentials", findings)
    connect = " other than Entra Connect certificates, which it renews itself" if renewing else ""
    if covered:
        has = f"{plural(covered, 'app registration')} {verb(covered, 'has', 'have')}"
        return ("pass", f"{has} a credential that expires in the next 30 days and another that lasts", [])
    return ("pass", f"No app registration credentials expire in the next 30 days{connect}", [])
