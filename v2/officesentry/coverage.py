"""Conditional Access coverage: which enabled policies apply to which users.

Microsoft shows policies one at a time; this answers "is everyone covered,
and who slips through?" from the stored snapshots. Group membership comes from
the CA collector's expansion of every group a policy names. Where membership
couldn't be read, the user is treated as not included and as excluded, so a
gap is never hidden.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import outsiders
from .licences import is_free
from .text import listed, plural, verb

STATE_NAMES = {"enabled": "On", "disabled": "Off", "enabledForReportingButNotEnforced": "Report-only"}
CLIENT_APPS = {
    "browser": "Browser",
    "mobileAppsAndDesktopClients": "Modern apps",
    "exchangeActiveSync": "ActiveSync",
    "other": "Other legacy",
}


# Reports whose tables name Conditional Access policies in a column called "Policy".
POLICY_REPORTS = frozenset({"conditional-access", "ca-sessions", "ca-in-practice", "ca-history"})


@dataclass
class Directory:
    """What policies are matched against."""

    groups: dict[str, dict]  # id -> {"displayName", "members": [ids] | None}
    user_roles: dict[str, set[str]]  # user id -> role template ids held (active)
    role_names: dict[str, str]  # role template id -> display name
    names: dict[str, str]  # any object id -> label


def _in_groups(uid: str, ids, d: Directory, unknown: bool) -> bool:
    for gid in ids or []:
        members = (d.groups.get(gid) or {}).get("members")
        if members is None:
            if unknown:
                return True
            continue
        if uid in members:
            return True
    return False


def _matches(uid: str, user_type: str, spec: dict, prefix: str, d: Directory, unknown: bool) -> bool:
    users = spec.get(f"{prefix}Users") or []
    if "All" in users or uid in users:
        return True
    if user_type == "Guest" and ("GuestsOrExternalUsers" in users or spec.get(f"{prefix}GuestsOrExternalUsers")):
        return True
    if _in_groups(uid, spec.get(f"{prefix}Groups"), d, unknown):
        return True
    return bool(set(spec.get(f"{prefix}Roles") or []) & d.user_roles.get(uid, set()))


def applies(policy: dict, uid: str, user_type: str, d: Directory) -> bool:
    spec = (policy.get("conditions") or {}).get("users") or {}
    return _matches(uid, user_type, spec, "include", d, unknown=False) and not _matches(
        uid, user_type, spec, "exclude", d, unknown=True
    )


def grants(policy: dict) -> set[str]:
    grant = policy.get("grantControls") or {}
    controls = set(grant.get("builtInControls") or [])
    if grant.get("authenticationStrength"):
        controls.add("mfa")
    return controls


def requires_mfa(policy: dict) -> bool:
    """Whether every sign-in the policy grants has passed MFA: MFA alone, or with others under "Require all".

    "Require one of" MFA or a compliant device (Microsoft's default operator is OR) lets a compliant
    device in without MFA, so it isn't MFA.
    """
    controls = grants(policy)
    operator = ((policy.get("grantControls") or {}).get("operator") or "OR").upper()
    return "mfa" in controls and (operator == "AND" or controls == {"mfa"})


def mfa_alternatives(policy: dict) -> list[str]:
    """The controls that can stand in for MFA in a "require one of" policy (empty when MFA is required)."""
    if requires_mfa(policy) or "mfa" not in grants(policy):
        return []
    return [CONTROL_NAMES.get(c, c) for c in sorted(grants(policy) - {"mfa"})]


CONTROL_NAMES = {
    "mfa": "MFA",
    "block": "Block",
    "compliantDevice": "Compliant device",
    "domainJoinedDevice": "Hybrid joined",
    "approvedApplication": "Approved app",
    "compliantApplication": "App protection",
    "passwordChange": "Password change",
}


# Excluding these from an all-apps policy leaves every sign-in to Microsoft 365 covered: device enrolment, as
# Microsoft's Windows Autopilot guidance does.
BENIGN_EXCLUDED_APPS = {"d4ebce55-015a-49b5-a083-c84d1797ae8c"}  # Microsoft Intune Enrollment
APP_NAMES = {
    "Office365": "Office 365",
    "00000002-0000-0ff1-ce00-000000000000": "Exchange Online",
    "00000003-0000-0ff1-ce00-000000000000": "SharePoint Online",
    "MicrosoftAdminPortals": "Microsoft admin portals",
    "01cb2876-7ebd-4aa4-9cc9-d28bd4d359a9": "Device Registration Service",
}


def all_apps(policy: dict) -> bool:
    return "All" in (((policy.get("conditions") or {}).get("applications") or {}).get("includeApplications") or [])


def excluded_apps(policy: dict) -> list[str]:
    """Apps an all-apps policy leaves out, other than the benign ones: sign-ins to them skip the policy."""
    apps = (policy.get("conditions") or {}).get("applications") or {}
    return [a for a in apps.get("excludeApplications") or [] if isinstance(a, str) and a not in BENIGN_EXCLUDED_APPS]


def app_label(app_id: str, names: dict[str, str] | None = None) -> str:
    return APP_NAMES.get(app_id) or (names or {}).get(app_id) or f"app {app_id[:8]}"


def apps_left_out(policies: list[dict], control: str, names: dict[str, str] | None = None) -> str:
    """Why enabled all-users policies with ``control`` ("mfa", "block") still don't count: the apps they
    exclude, as a sentence ("" when none do)."""
    out = []
    for p in policies:
        users = ((p.get("conditions") or {}).get("users") or {}).get("includeUsers") or []
        has = requires_mfa(p) if control == "mfa" else control in grants(p)
        if p.get("state") != "enabled" or "All" not in users or not all_apps(p) or not has:
            continue
        left = excluded_apps(p)
        if left and narrowing_conditions(p) == ["excluded apps"]:
            out.append(f'"{policy_name(p)}" leaves out {", ".join(app_label(a, names) for a in left)}')
    return ("; ".join(out) + ", so sign-ins to those apps skip it.") if out else ""


# Conditions that need Entra ID P2. On a tenant without P2 a policy using them never fires.
P2_CONDITIONS = {
    "userRiskLevels": "user risk",
    "signInRiskLevels": "sign-in risk",
    "servicePrincipalRiskLevels": "app risk",
    "insiderRiskLevels": "insider risk",
}


def narrowing_conditions(policy: dict) -> list[str]:
    """Conditions that limit when a policy fires (risk, location, platform, device filter, excluded apps).

    A policy with any of them only applies to some sign-ins, so it doesn't
    enforce anything for everyone even if it targets all users and apps.
    Device filters can include or exclude, so any filter counts.
    """
    cond = policy.get("conditions") or {}
    out = [label for key, label in P2_CONDITIONS.items() if cond.get(key)]
    # Excluded locations or platforms (e.g. trusted networks) still leave the policy enforced elsewhere.
    if set((cond.get("locations") or {}).get("includeLocations") or ["All"]) != {"All"}:
        out.append("location")
    if set((cond.get("platforms") or {}).get("includePlatforms") or ["all"]) != {"all"}:
        out.append("platform")
    if (cond.get("devices") or {}).get("deviceFilter"):
        out.append("device filter")
    if cond.get("authenticationFlows"):
        out.append("authentication flow")
    if excluded_apps(policy):  # "every app except Exchange Online" leaves mailbox sign-ins out
        out.append("excluded apps")
    return out


def needs_p2(policy: dict) -> list[str]:
    cond = policy.get("conditions") or {}
    return [label for key, label in P2_CONDITIONS.items() if cond.get(key)]


def mfa_optional(policies: list[dict]) -> str:
    """Enabled all-users, all-apps policies that offer MFA as one choice among others, as a sentence."""
    out = []
    for p in policies:
        users = ((p.get("conditions") or {}).get("users") or {}).get("includeUsers") or []
        if p.get("state") == "enabled" and "All" in users and all_apps(p) and (alt := mfa_alternatives(p)):
            out.append(f'"{policy_name(p)}" accepts MFA or {" or ".join(a.lower() for a in alt)}')
    if not out:
        return ""
    return "; ".join(out) + ", so those sign-ins can skip MFA. Set the grant to require all of the selected controls."


def requires_device(policy: dict) -> bool:
    """Require a device on every grant path, across apps and modern clients."""
    grant = policy.get("grantControls") or {}
    controls = grants(policy)
    device = {"compliantDevice", "domainJoinedDevice"}
    if policy.get("state") != "enabled" or not controls & device or "block" in controls:
        return False
    if str(grant.get("operator") or "OR").upper() != "AND":
        if controls - device or grant.get("termsOfUse") or grant.get("customAuthenticationFactors"):
            return False
    cond = policy.get("conditions") or {}
    clients = set(cond.get("clientAppTypes") or ["all"])
    return (
        all_apps(policy)
        and not narrowing_conditions(policy)
        and not (cond.get("locations") or {}).get("excludeLocations")
        and not (cond.get("platforms") or {}).get("excludePlatforms")
        and ("all" in clients or {"browser", "mobileAppsAndDesktopClients"} <= clients)
    )


PLATFORM_NAMES = {
    "windows": "Windows",
    "macOS": "macOS",
    "iOS": "iOS",
    "android": "Android",
    "linux": "Linux",
    "windowsPhone": "Windows Phone",
}


def device_on_some_platforms(policies: list[dict]) -> str:
    """The policies that would require a device everywhere but for the platforms they name, in words
    ('"Compliant PCs" asks only on Windows'); "" when there are none."""
    out = []
    for p in policies:
        cond = p.get("conditions") or {}
        platforms = cond.get("platforms") or {}
        if not platforms or not requires_device({**p, "conditions": {**cond, "platforms": None}}):
            continue
        only, but = (
            [PLATFORM_NAMES.get(x, x) for x in platforms.get(key) or [] if x != "all"]
            for key in ("includePlatforms", "excludePlatforms")
        )
        if only or but:
            on = f"only on {' and '.join(only)}" if only else f"on every platform except {' and '.join(but)}"
            out.append(f'"{policy_name(p)}" asks {on}')
    return "; ".join(out)


def role_ids_readable(snap) -> bool:
    """A damaged role ID may conceal a policy exclusion. Never infer coverage from it."""
    for row in snap.objects("admin_roles", "role_definition") or []:
        if row.get("templateId") is not None and not isinstance(row["templateId"], str):
            return False
    for row in snap.objects("admin_roles", "role_assignment") or []:
        if row.get("assignment") == "active" and row.get("directoryScopeId") in (None, "/"):
            if not all(isinstance(row.get(key), str) for key in ("roleDefinitionId", "principalId")):
                return False
    return True


# How emergency accounts are usually named.
BREAK_GLASS_NAME = re.compile(r"break.?glass|emergency|\bbg[-_.]?admin|\beaa\b", re.IGNORECASE)
SYNC_NAME = re.compile(r"^(sync_|adtoaadsync)|directory synchroni[sz]ation service account", re.IGNORECASE)
SERVICE_NAME = re.compile(r"\bsvc\b|^svc|service.?account", re.IGNORECASE)
# What the usual advice for a person would break, by the kind of account it looks like. It's a guess from the name,
# so the finding stays: only what to do about it changes.
CARE = {
    "emergency": {
        "inactive": "Looks like an emergency account, so don't block it: check it still signs in",
        "mfa": "Looks like an emergency account: give it a security key kept somewhere safe, not an app on a phone",
        "excluded": "Looks like an emergency account, which is usually left out on purpose: accept the risk if so",
    },
    "sync": {
        "inactive": "Looks like the account directory sync uses, so don't block it while sync is on",
        "mfa": "Looks like the account directory sync uses, which can't do MFA: limit where it can sign in from",
        "excluded": "Looks like the account directory sync uses, which can't do MFA: keep it out, and limit where it "
        "can sign in from",
    },
    "service": {
        "inactive": "Looks like a service account: find out what uses it before blocking it",
        "mfa": "Looks like a service account, which can't answer an MFA prompt: move what uses it to an app of its own",
        "excluded": "Looks like a service account: move what uses it to an app of its own, then remove the exclusion",
    },
}


def care(user: dict, advice: str) -> str:
    """ " Looks like an emergency account, ..." to end a finding's detail with, when the usual advice (``advice``: a
    key of ``CARE``'s) could lock someone out or stop something; "" for an ordinary account."""
    if str(user.get("userType") or "Member").lower() != "member":
        return ""
    names = [str(user.get(k) or "") for k in ("userPrincipalName", "displayName", "userDisplayName")]
    for kind, pattern in (("sync", SYNC_NAME), ("emergency", BREAK_GLASS_NAME), ("service", SERVICE_NAME)):
        if any(pattern.search(n) for n in names):
            return f". {CARE[kind][advice]}"
    return ""


APART = {
    "emergency": ("an emergency account", "emergency accounts"),
    "sync": ("the account directory sync uses", "accounts directory sync uses"),
    "service": ("a service account", "service accounts"),
}


def apart(findings) -> str:
    """ "1 of these looks like an emergency account. Decide about it separately first: ..." when what suits everyone
    else a check found could lock an account out or stop something (``care``). It goes before the advice for the rest,
    and they stay in the count. "" when there are none."""
    kinds, total = [], 0
    for kind, advice in CARE.items():
        n = sum(1 for f in findings if any(text in (f.detail or "") for text in advice.values()))
        if n:
            kinds.append((n, kind))
            total += n
    if not kinds:
        return ""
    if len(findings) == 1:  # there are no others
        only = APART[kinds[0][1]][0]
        return (
            f"This looks like {only}. The usual fix could lock it out or stop something that uses it, so check first."
        )
    said = [f"{n} {verb(n, 'looks', 'look')} like {verb(n, *APART[kind])}" for n, kind in kinds]
    said[0] = said[0].replace(" ", " of these ", 1)
    them = verb(total, "it", "them")
    return (
        f"{listed(said)}. Decide about {verb(total, 'it', 'each of them')} separately first: the usual fix could lock "
        f"{them} out or stop something that uses {them}."
    )


def global_admins(snap) -> set[str]:
    return {
        a.get("principalId")
        for a in snap.objects("admin_roles", "role_assignment") or []
        if a.get("assignment") == "active" and a.get("roleName") == "Global Administrator"
    }


def user_mailboxes(snap) -> set[str]:
    return {
        m.get("ExternalDirectoryObjectId")
        for m in snap.objects("mailboxes", "mailbox") or []
        if m.get("RecipientTypeDetails") == "UserMailbox"
    }


def free_skus(snap) -> set[str]:
    """The ids of the tenant's free licences (Power Automate Free, say), which come with no mailbox or apps and
    which people can often give themselves."""
    rows = snap.objects("tenant_profile", "subscribed_sku") or []
    return {s["skuId"] for s in rows if isinstance(s.get("skuId"), str) and is_free(s)}


def licensed(user: dict, free: set[str] = frozenset()) -> bool:
    """Whether an account holds a licence, other than the ``free`` ones (``free_skus``)."""
    held = user.get("skuIds")
    return bool(set(held) - free) if held else bool(user.get("licensed"))


def break_glass(snap, labels: dict[str, str]) -> set[str]:
    """Which of these accounts (id -> label) are Global Administrators nobody uses day to day: no mailbox, and
    named like an emergency account or unlicensed.

    A name alone doesn't make one: "Emergency Planning" without the role can't recover the tenant, and a
    Global Administrator with a mailbox is someone's account. Leaving either out of a policy is a gap, not a
    design, whatever the policy says."""
    users = {u["_id"]: u for u in snap.objects("users", "user") or [] if u.get("_id")}
    usable = global_admins(snap) - user_mailboxes(snap)
    free = free_skus(snap)
    return {
        uid
        for uid, label in labels.items()
        if uid in usable
        and (
            BREAK_GLASS_NAME.search(f"{label} {(users.get(uid) or {}).get('displayName') or ''}")
            or not licensed(users.get(uid) or {}, free)
        )
    }


def needs_device(snap, accounts: list[UserCoverage]) -> list[UserCoverage]:
    """The accounts a device policy is meant for. Guests use their own organisation's devices, and a
    break-glass account has to work when no managed device does."""
    glass = break_glass(snap, {c.id: c.label for c in accounts})
    return [c for c in accounts if c.user_type != "Guest" and c.id not in glass]


def device_requirements(snap, accounts=None):
    """Return the accounts, their enforced policies and any reason we cannot assess them.

    Check source availability before reading the directory. An unreadable Intune
    snapshot cannot establish device coverage, even if policy data exists.
    """
    if snap.capabilities.get("entra_p1") is False:
        return [], {}, "Conditional Access requires Entra ID P1"
    status = snap.objects("devices", "intune_status") or []
    if (
        snap.capabilities.get("intune") is False
        or not status
        or not isinstance(status[0], dict)
        or status[0].get("available") is not True
    ):
        return [], {}, "The tenant has no Intune licence, or Intune isn't readable"
    policies = snap.objects("conditional_access", "ca_policy")
    if policies is None or (not policies and snap.metric("ca.policies_total") != 0):
        return [], {}, "Conditional Access policies haven't been read"
    if not snap.has("users") or any(snap.runs[c]["truncated"] for c in ("users", "conditional_access")):
        return [], {}, "Account or policy collection was incomplete"
    if not role_ids_readable(snap):
        return [], {}, "Account or role data is unreadable"
    if accounts is None:
        accounts = user_coverage(snap)
    if accounts is None:
        return [], {}, "Account or role data is unreadable"
    if not accounts:
        return [], {}, "No enabled accounts to assess"
    directory_data = directory(snap)
    enforced = [p for p in policies if requires_device(p)]
    required = {
        c.id: [policy_name(p) for p in enforced if applies(p, c.id, c.user_type, directory_data)] for c in accounts
    }
    return accounts, required, ""


def requires_mfa_everywhere(policy: dict) -> bool:
    client_apps = set((policy.get("conditions") or {}).get("clientAppTypes") or ["all"])
    return (
        all_apps(policy)
        and requires_mfa(policy)
        and not narrowing_conditions(policy)
        and bool(client_apps & {"all", "browser", "mobileAppsAndDesktopClients"})
    )


def blocks_legacy(policy: dict) -> bool:
    client_apps = set((policy.get("conditions") or {}).get("clientAppTypes") or [])
    return (
        all_apps(policy)
        and "block" in grants(policy)
        and not narrowing_conditions(policy)
        and {"exchangeActiveSync", "other"} <= client_apps
    )


DEVICE_REGISTRATION = "01cb2876-7ebd-4aa4-9cc9-d28bd4d359a9"  # Device Registration Service
FLOWS = {"deviceCodeFlow": "device code", "authenticationTransfer": "authentication transfer"}


def sign_in_flows(policy: dict) -> list[str]:
    """The ways of signing in a policy is limited to ("deviceCodeFlow"), as Microsoft names them; empty for any."""
    flows = (policy.get("conditions") or {}).get("authenticationFlows")
    methods = flows.get("transferMethods") if isinstance(flows, dict) else None
    methods = methods.split(",") if isinstance(methods, str) else methods or []
    return [m.strip() for m in methods if isinstance(m, str) and m.strip() not in ("", "none")]


def blocks_device_code(policy: dict) -> bool:
    """Whether a policy blocks signing in with a device code wherever it applies. Leaving out the app that registers
    devices is Microsoft's own advice for Teams devices."""
    clients = set((policy.get("conditions") or {}).get("clientAppTypes") or ["all"])
    left_out = set(excluded_apps(policy)) - {DEVICE_REGISTRATION}
    return (
        all_apps(policy)
        and not left_out
        and "block" in grants(policy)
        and "deviceCodeFlow" in sign_in_flows(policy)
        and not set(narrowing_conditions(policy)) - {"authentication flow", "excluded apps"}
        and ("all" in clients or {"browser", "mobileAppsAndDesktopClients"} <= clients)
    )


def _labels(ids, d: Directory, kind: str = "") -> list[str]:
    out = []
    for i in ids or []:
        if i in ("All", "None", "GuestsOrExternalUsers"):
            out.append({"All": "All users", "None": "Nobody", "GuestsOrExternalUsers": "Guests"}[i])
        elif kind == "group":
            out.append((d.groups.get(i) or {}).get("displayName") or f"Group {i[:8]}")
        elif kind == "role":
            out.append(d.role_names.get(i) or f"Role {i[:8]}")
        else:
            out.append(d.names.get(i) or i)
    return out


@dataclass
class PolicyRow:
    id: str
    name: str
    state: str
    users: str
    excluded: str
    apps: str
    conditions: str
    grant: str
    warning: str = ""
    # Who it applies to and who it leaves out, one entry each, and a short form of each for a long list
    # ("breakglass@contoso.com + 11 admin roles"; "" when the list is short enough to read whole).
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    include_summary: str = ""
    exclude_summary: str = ""


SHOW_WHOLE = 3  # a list this long or shorter reads fine as it is


def summarise(accounts: list[str], groups: list[str], roles: list[str], others: list[str] = ()) -> str:
    """A long list of who a policy covers, in a few words: two names of a kind, or a count of more
    ("breakglass@contoso.com + 11 admin roles", "4 accounts + Finance team"). "" for a short list."""
    if len(accounts) + len(groups) + len(roles) + len(others) <= SHOW_WHOLE:
        return ""
    bits = list(others)
    for names, noun in ((accounts, "account"), (groups, "group"), (roles, "admin role")):
        if names:
            bits.append(", ".join(names) if len(names) <= 2 else plural(len(names), noun))
    return " + ".join(bits)


def _who(u: dict, d: Directory, side: str) -> tuple[list[str], str]:
    """``(everyone named, short form)`` for one side of a policy's users: ``side`` is "include" or "exclude"."""
    named = _labels(u.get(f"{side}Users"), d)
    groups = _labels(u.get(f"{side}Groups"), d, "group")
    roles = _labels(u.get(f"{side}Roles"), d, "role")
    guests = ["Guests and external users"] if u.get(f"{side}GuestsOrExternalUsers") else []
    others = [n for n in named if n in ("All users", "Nobody", "Guests")] + guests
    accounts = [n for n in named if n not in others]
    return named + groups + roles + guests, summarise(accounts, groups, roles, others)


def describe(policy: dict, d: Directory, capabilities: dict | None = None) -> PolicyRow:
    cond = policy.get("conditions") or {}
    u = cond.get("users") or {}
    include, include_summary = _who(u, d, "include")
    exclude, exclude_summary = _who(u, d, "exclude")
    apps = cond.get("applications") or {}
    inc_apps = apps.get("includeApplications") or []
    app_text = (
        "All apps"
        if "All" in inc_apps
        else (
            "Admin portals"
            if "MicrosoftAdminPortals" in inc_apps
            else (
                plural(len(inc_apps), "app")
                if inc_apps
                else ("User actions" if apps.get("includeUserActions") else "No apps")
            )
        )
    )
    if apps.get("excludeApplications"):
        app_text += f", {len(apps['excludeApplications'])} excluded"
    parts = []
    client = [CLIENT_APPS.get(c, c) for c in cond.get("clientAppTypes") or [] if c != "all"]
    if client:
        parts.append("Clients: " + ", ".join(client))
    if flows := sign_in_flows(policy):
        parts.append("Signing in with: " + ", ".join(FLOWS.get(f, f) for f in flows))
    if cond.get("signInRiskLevels"):
        parts.append("Sign-in risk: " + ", ".join(cond["signInRiskLevels"]))
    if cond.get("userRiskLevels"):
        parts.append("User risk: " + ", ".join(cond["userRiskLevels"]))
    if (cond.get("platforms") or {}).get("includePlatforms"):
        parts.append("Platforms: " + ", ".join(cond["platforms"]["includePlatforms"]))
    if (cond.get("locations") or {}).get("includeLocations"):
        parts.append("Locations")
    grant = policy.get("grantControls") or {}
    controls = sorted(grants(policy))
    strength = (grant.get("authenticationStrength") or {}).get("displayName")
    mfa_text = strength if strength and strength != "Multifactor authentication" else "MFA"
    grant_text = (" and " if (grant.get("operator") or "").upper() == "AND" else " or ").join(
        mfa_text if c == "mfa" else CONTROL_NAMES.get(c, c) for c in controls
    ) or ("Session controls" if policy.get("sessionControls") else "None")
    warning = ""
    p2 = needs_p2(policy)
    if p2 and (capabilities or {}).get("entra_p2") is False and policy.get("state") != "disabled":
        warning = (
            f"Uses {' and '.join(p2)}, which needs Entra ID P2. "
            "This tenant doesn't have it, so the policy never applies."
        )
    return PolicyRow(
        policy.get("id", "?"),
        policy.get("displayName") or "?",
        STATE_NAMES.get(policy.get("state"), policy.get("state") or "?"),
        ", ".join(include) or "Nobody",
        ", ".join(exclude),
        app_text,
        "; ".join(parts),
        grant_text,
        warning,
        include or ["Nobody"],
        exclude,
        include_summary,
        exclude_summary,
    )


@dataclass
class UserCoverage:
    id: str
    label: str
    user_type: str
    roles: list[str]
    mfa_policies: list[str] = field(default_factory=list)
    legacy_blocked: bool = False
    policies: list[str] = field(default_factory=list)
    excluded_from: list[str] = field(default_factory=list)
    outside: bool = False  # signs in with another organisation's account; ``user_type`` is what policies go by

    @property
    def kind(self) -> str:
        """The account's type, in words."""
        return outsiders.OUTSIDE_MEMBER if self.outside and self.user_type != "Guest" else self.user_type

    @property
    def mfa(self) -> bool:
        return bool(self.mfa_policies)


def policy_name(p: dict) -> str:
    return p.get("displayName") or p.get("id") or p.get("_id") or "Unnamed policy"


def directory(snap, names: bool = True) -> Directory | None:
    """``names``: False for matching alone, without reading every account for what to call it."""
    policies = snap.objects("conditional_access", "ca_policy")
    if policies is None:
        return None
    groups = {g["_id"]: g for g in snap.objects("conditional_access", "ca_group") or []}
    definitions = {r["_id"]: r for r in snap.objects("admin_roles", "role_definition") or []}
    role_names, user_roles = {}, {}
    for rid, r in definitions.items():
        role_names[r.get("templateId") or rid] = r.get("displayName")
    for a in snap.objects("admin_roles", "role_assignment") or []:
        if a.get("assignment") != "active" or a.get("directoryScopeId") not in (None, "/") or not a.get("principalId"):
            continue
        template = (definitions.get(a.get("roleDefinitionId")) or {}).get("templateId") or a.get("roleDefinitionId")
        user_roles.setdefault(a["principalId"], set()).add(template)
    called = {}
    for u in (snap.objects("users", "user") or []) if names else []:
        called[u["_id"]] = u.get("userPrincipalName") or u.get("displayName") or u["_id"]
    return Directory(groups, user_roles, role_names, called)


def coverage_for(uid: str, label: str, user_type: str, policies: list[dict], d: Directory) -> UserCoverage:
    cov = UserCoverage(uid, label, user_type, sorted(d.role_names.get(r, r) for r in d.user_roles.get(uid, set())))
    for p in policies:
        if p.get("state") != "enabled":
            continue
        spec = (p.get("conditions") or {}).get("users") or {}
        name = policy_name(p)
        if not applies(p, uid, user_type, d):
            if _matches(uid, user_type, spec, "include", d, unknown=False):
                cov.excluded_from.append(name)
            continue
        cov.policies.append(name)
        if requires_mfa_everywhere(p):
            cov.mfa_policies.append(name)
        if blocks_legacy(p):
            cov.legacy_blocked = True
    return cov


def user_coverage(snap) -> list[UserCoverage] | None:
    """Coverage for every enabled account, gaps first. None when the data isn't there. Worked out once for a
    snapshot: the insurance evidence quotes it under every question about MFA."""
    d = directory(snap)
    users = snap.objects("users", "user")
    if d is None or users is None:
        return None
    policies = snap.objects("conditional_access", "ca_policy") or []
    key = ("user_coverage", snap.as_of)
    if key in snap.memo:
        return list(snap.memo[key])
    out = [
        coverage_for(u["_id"], d.names.get(u["_id"], u["_id"]), u.get("userType") or "Member", policies, d)
        for u in users
        if u.get("accountEnabled")
    ]
    outside = outsiders.outside_members(snap)
    for c in out:
        c.outside = c.id in outside
    out.sort(key=lambda c: (c.mfa, not c.roles, c.label.lower()))
    snap.memo[key] = out
    return list(out)
