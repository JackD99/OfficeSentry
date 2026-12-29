"""Checks on MFA, admins, accounts and their licences, and Conditional Access coverage."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .. import coverage, happened, mfa_people, outsiders, past_policy
from ..admin_routes import COLLECTOR as ROUTES_COLLECTOR
from ..authmethods import mfa_set_up
from ..licences import is_stale, last_sign_in, licence_summary, load_prices, shared_needing_licence, trials_readable
from ..route_finder import UNLICENSED, Finder
from ..snapshot import TenantSnapshot
from ..text import day, every, listed, plural, verb
from .base import Finding, _absent, _all_are, _label, _names, _nothing_in_part, _unavailable, rule


def _enabled(policy: dict) -> bool:
    return policy.get("state") == "enabled"


def _all_users_all_apps(policy: dict) -> bool:
    cond = policy.get("conditions") or {}
    users = cond.get("users") or {}
    apps = cond.get("applications") or {}
    return "All" in (users.get("includeUsers") or []) and "All" in (apps.get("includeApplications") or [])


_grants = coverage.grants


def mfa_for_all_policies(policies: list[dict]) -> list[dict]:
    """Enabled policies requiring MFA for all users on every sign-in (not only risky or located ones)."""
    return [p for p in policies if _enabled(p) and _all_users_all_apps(p) and coverage.requires_mfa_everywhere(p)]


def _no_p1(snap: TenantSnapshot) -> bool:
    return snap.capabilities.get("entra_p1") is False


# Advice for tenants without Entra ID P1, which can't use Conditional Access.
SECURITY_DEFAULTS_ADVICE = (
    "This tenant has no Entra ID P1, so Conditional Access isn't available. Turn on Security Defaults instead "
    "(Entra admin centre > Overview > Properties > Manage security defaults): they require MFA for everyone "
    "and block legacy authentication. Or add Entra ID P1 (included in Microsoft 365 Business Premium) to use "
    "Conditional Access."
)


DEFAULTS_ASK = "Security Defaults decide when to ask, so the sign-in log can't confirm it"
# For findings that are only about what got past a policy that's there.
SEEN_ADVICE = (
    "The policy is there, so find out why it didn't count at these sign-ins: open one in the sign-in log (Entra admin "
    "center > Users > Sign-in logs) and read its Conditional Access tab. "
)
SEEN_CLOSES = f" A finding closes {happened.DAYS} days after the last time it happened."


def _ca_data(snap: TenantSnapshot):
    defaults = snap.objects("conditional_access", "security_defaults")
    policies = snap.objects("conditional_access", "ca_policy")
    if defaults is None:
        return None, None
    enabled = bool(defaults and defaults[0].get("isEnabled"))
    return enabled, policies or []


# -- MFA, admins, accounts and licences -------------------------------------------


@rule(
    "mfa_enforced",
    "MFA is enforced for all users",
    "MFA isn't required for everyone",
    "Identity",
    "Create a Conditional Access policy requiring MFA for all users and all cloud apps, or turn on "
    "Security Defaults if the tenant has no Entra ID P1. Keep exclusions to break-glass accounts.",
    revised="2.22",
    settled=happened.compared,
)
def mfa_enforced(snap: TenantSnapshot, now: datetime):
    defaults, policies = _ca_data(snap)
    if defaults is None:
        return _unavailable("Conditional Access data hasn't been collected yet")
    if defaults:
        # Microsoft asks most people for MFA only when it sees a risk, and its log doesn't say when it should have.
        summary = "Security Defaults are on, which require MFA registration and enforce it"
        return ("pass", summary + happened.alone(DEFAULTS_ASK), [])
    if _no_p1(snap):
        return (
            "fail",
            "MFA is not enforced",
            [
                Finding(
                    "high", "Tenant", "Security Defaults are off, and without Entra ID P1 there's no Conditional Access"
                )
            ],
            SECURITY_DEFAULTS_ADVICE,
        )
    covering = mfa_for_all_policies(policies)
    if not covering:
        report_only = [
            p for p in policies if p.get("state") == "enabledForReportingButNotEnforced" and "mfa" in _grants(p)
        ]
        detail = "No enabled policy requires MFA for all users and apps, and Security Defaults are off."
        if left_out := coverage.apps_left_out(policies, "mfa", _names(snap)):
            detail += f" {left_out}"
        if optional := coverage.mfa_optional(policies):
            detail += f" {optional}"
        if report_only:
            n = len(report_only)
            detail += f" {plural(n, 'MFA policy')} {verb(n, 'is', 'are')} in report-only mode."
        return ("fail", "MFA is not enforced", [Finding("high", "Tenant", detail)])
    names = _names(snap)
    people = {u["_id"]: u for u in snap.objects("users", "user") or []}
    # One finding per excluded account, group, role or guests, naming every policy it's excluded from.
    excluded: dict[str, tuple[str, str, list[str]]] = {}
    for p in covering:
        spec = (p.get("conditions") or {}).get("users") or {}
        name = p.get("displayName", "?")
        for uid in spec.get("excludeUsers") or []:
            if uid == "GuestsOrExternalUsers":
                excluded.setdefault("guests", ("Guests and external users", "Excluded from", []))[2].append(name)
            else:
                excluded.setdefault(uid, (names.get(uid, uid), "Excluded from", []))[2].append(name)
        if spec.get("excludeGuestsOrExternalUsers"):
            excluded.setdefault("guests", ("Guests and external users", "Excluded from", []))[2].append(name)
        for gid in spec.get("excludeGroups") or []:
            excluded.setdefault(gid, (names.get(gid, f"Group {gid}"), "Group excluded from", []))[2].append(name)
    findings = [
        Finding(
            "medium",
            label,
            f"{what} " + ", ".join(f'"{n}"' for n in pols) + coverage.care(people.get(oid) or {}, "excluded"),
            oid,
        )
        for oid, (label, what, pols) in excluded.items()
    ]
    findings += [
        Finding(
            "medium",
            coverage.policy_name(g.policy),
            f"Leaves out {', '.join(g.roles)}, so {', '.join(g.people)} "
            + verb(len(g.people), "isn't", "aren't")
            + " required to use MFA by any policy",
            f"roles:{g.policy.get('id')}",
        )
        for g in role_gaps(snap, covering, policies, names)
    ]
    enforced = f"Enforced by {', '.join(coverage.policy_name(p) for p in covering)}"
    accounts = {uid: (names.get(uid, uid), u.get("userType") or "Member") for uid, u in people.items()}
    found = happened.past_policies(snap, past_policy.MFA, accounts)
    seen = _without_mfa(found.past, covering, "medium")
    did = "signed in with only a password"
    if seen and not findings:
        return ("fail", enforced + found.but(did), seen, PASSWORD_ADVICE)
    if findings:
        more = f"{found.but(did)}" if seen else ""
        return ("fail", f"{enforced}, with {plural(len(findings), 'exclusion')} to review{more}", findings + seen)
    return ("pass", enforced + found.backed(f"nobody has {did}", did), [])


PASSWORD_ADVICE = (
    SEEN_ADVICE + "If the policy leaves out places or kinds of device, require MFA there as well. Then have the person "
    "change their password if they don't recognise the sign-in." + SEEN_CLOSES
)


def _without_mfa(people: list[happened.Person], covering: list[dict], severity: str) -> list[Finding]:
    """The findings about who got in with only a password. A policy that leaves out some places or kinds of device
    explains them all, so it's one finding, about the policy."""
    findings = []
    if leaving := [p for p in covering if _leaves_out_places(p)]:
        if len(leaving) == len(covering) and people:
            policy, last = leaving[0], max(p.last for p in people)
            who = listed(sorted(p.label for p in people))
            findings.append(
                Finding(
                    severity,
                    coverage.policy_name(policy),
                    f"Leaves out some places or kinds of device, and {who} signed in with only a password, "
                    f"last on {day(last)}",
                    f"places:{policy.get('id') or policy.get('_id')}",
                    seen=True,
                )
            )
            return findings
    return [
        Finding(
            severity,
            p.label,
            f"Signed in with only a password {p.often}, though an MFA policy covers this account"
            + (f" (to {listed(p.how)})" if p.how else ""),
            p.uid,
            seen=True,
        )
        for p in people
    ]


def _leaves_out_places(policy: dict) -> bool:
    cond = policy.get("conditions") or {}
    return bool(
        (cond.get("locations") or {}).get("excludeLocations") or (cond.get("platforms") or {}).get("excludePlatforms")
    )


@dataclass
class RoleGap:
    """An MFA policy that leaves out admin roles, and who that leaves without MFA."""

    policy: dict
    roles: list[str]  # the roles it leaves out that those people hold
    people: list[str]


def role_gaps(snap: TenantSnapshot, covering: list[dict], policies: list[dict], names: dict[str, str]):
    """The MFA policies that leave out roles whose holders no other policy requires MFA of (``RoleGap``).

    Excluding admin roles from the all-users policy is common when a stricter admin policy covers them,
    so a role exclusion is only a gap for the people it actually leaves without MFA.
    """
    d = coverage.directory(snap)
    if d is None:
        return []
    users = {u["_id"]: u for u in snap.objects("users", "user") or []}
    out = []
    for p in covering:
        spec = (p.get("conditions") or {}).get("users") or {}
        excluded = set(spec.get("excludeRoles") or [])
        if not excluded:
            continue
        by_name = set(spec.get("excludeUsers") or [])  # listed on their own already
        uncovered = sorted(
            (names.get(uid, uid), uid)
            for uid, held in d.user_roles.items()
            if held & excluded
            and (not users or uid in users)  # an app or a group can hold a role too, and neither does MFA
            and uid not in by_name
            and (users.get(uid) or {}).get("accountEnabled") is not False
            and not coverage.coverage_for(uid, names.get(uid, uid), "Member", policies, d).mfa
        )
        if uncovered:
            held = set().union(*(d.user_roles[uid] for _, uid in uncovered)) & excluded
            named = [d.role_names.get(r) or f"role {r[:8]}" for r in sorted(held)]
            out.append(RoleGap(p, named, [name for name, _ in uncovered]))
    return out


@rule(
    "legacy_auth_blocked",
    "Legacy authentication is blocked",
    "Old ways of signing in that skip MFA still work",
    "Identity",
    "Block legacy authentication (Exchange ActiveSync and other clients) with a Conditional Access policy "
    "for all users. Legacy protocols can't do MFA and are the most common password-spray target.",
    revised="2.22",
)
def legacy_auth_blocked(snap: TenantSnapshot, now: datetime):
    defaults, policies = _ca_data(snap)
    if defaults is None:
        return _unavailable("Conditional Access data hasn't been collected yet")
    if defaults:
        return _still_legacy(snap, "Security Defaults block legacy authentication", None)
    if _no_p1(snap):
        return (
            "fail",
            "Legacy authentication is allowed",
            [
                Finding(
                    "high", "Tenant", "Security Defaults are off, and without Entra ID P1 there's no Conditional Access"
                )
            ],
            SECURITY_DEFAULTS_ADVICE,
        )
    for p in policies:
        if _enabled(p) and _all_users_all_apps(p) and coverage.blocks_legacy(p):
            return _still_legacy(snap, f'Blocked by "{coverage.policy_name(p)}"', p)
    detail = "No enabled policy blocks legacy authentication for all users"
    if left_out := coverage.apps_left_out(policies, "block", _names(snap)):
        detail += f". {left_out}"
    return ("fail", "Legacy authentication is allowed", [Finding("high", "Tenant", detail)])


LEGACY_ADVICE = (
    "Find what still signs in the old way (often a scanner, an app or an old phone) and move it to modern sign-in, a "
    "mail connector or an account of its own. Then remove the account from the policy's exclusions, or open the "
    "sign-in in the log (Entra admin center > Users > Sign-in logs) to see why the policy didn't stop it." + SEEN_CLOSES
)


def _still_legacy(snap: TenantSnapshot, blocked: str, policy: dict | None):
    """The answer once old sign-ins are blocked, by ``policy`` or by Security Defaults: whether one got in since."""
    record, unread = happened.old_sign_ins(snap)
    if not record:
        return (
            "pass",
            blocked + happened.Compared(unread=unread).backed("nobody has got in with an old protocol", ""),
            [],
        )
    users, d = happened.people(snap), coverage.directory(snap)
    admins = {a["principalId"] for a in snap.objects("admin_roles", "role_assignment") or [] if a.get("privileged")}
    found, findings = happened.Compared(unread=unread), []
    for p in record:
        user_type = (users.get(p.uid) or {}).get("userType") or "Member"
        covered = policy is None or (d is not None and coverage.applies(policy, p.uid, user_type, d))
        found.add(
            p,
            happened.policy_was(
                snap,
                p.when,
                lambda q: _all_users_all_apps(q) and coverage.blocks_legacy(q),
                p.uid if covered else "",  # one it leaves out was free to, whenever the policy was switched on
                user_type,
                defaults=True,
            ),
        )
        if p not in found.past:
            continue
        findings.append(
            Finding(
                "high" if p.uid in admins else "medium",
                p.label,
                ("" if covered else f'Left out of "{coverage.policy_name(policy)}". ')
                + f"Signed in with {listed(sorted(p.how))} {p.often}"
                + (", though it should be blocked" if covered else "")
                + (". Holds an admin role" if p.uid in admins else ""),
                p.uid or p.label.lower(),
                seen=True,
            )
        )
    if findings:
        return ("fail", blocked + found.but("signed in with an old protocol"), findings, LEGACY_ADVICE)
    return (
        "pass",
        blocked + found.backed("nobody has got in with an old protocol", "signed in with an old protocol"),
        [],
    )


@rule(
    "device_code_blocked",
    "Signing in with a device code is blocked",
    "Signing in with a device code is allowed",
    "Identity",
    "Create a Conditional Access policy for all users and all resources that blocks the Device code flow (Conditions > "
    "Authentication flows). Run it in report-only mode first. Leave out break-glass accounts, and the accounts of any "
    "meeting room devices or tools that still need a code. Office Sentry's set-up and Partner Center sign-ins use a "
    "device code too, in your own (the MSP's) tenant only: leave out the account you do them with there while you do "
    "them. Its nightly reading never uses one.",
    revised="2.22",
    settled=happened.compared,
)
def device_code_blocked(snap: TenantSnapshot, now: datetime):
    defaults, policies = _ca_data(snap)
    if defaults is None:
        return _unavailable("Conditional Access data hasn't been collected yet")
    if _no_p1(snap):
        return _absent("Only Conditional Access can block it, and this tenant has no Entra ID P1")
    if defaults:
        return _absent("Security Defaults are on. They don't block it, and Conditional Access can't be used with them")
    blocking = [p for p in policies if coverage.blocks_device_code(p)]
    for p in blocking:
        if _enabled(p) and _all_users_all_apps(p):
            return _still_codes(snap, f'Blocked by "{coverage.policy_name(p)}"{_left_out(p)}')
    detail = (
        "Someone tricked into typing a code on Microsoft's real sign-in page signs the attacker in, MFA and all. "
        "No enabled policy blocks this for all users and apps"
    )
    if some := [p for p in blocking if _enabled(p)]:
        detail += f"; {_quoted(some)} {verb(len(some), 'covers', 'cover')} only some people"
    if trial := [p for p in blocking if p.get("state") == "enabledForReportingButNotEnforced"]:
        detail += f"; {_quoted(trial)} {verb(len(trial), 'is', 'are')} in report-only mode"
    return ("fail", "Signing in with a device code is allowed", [Finding("medium", "Tenant", detail)])


def _still_codes(snap: TenantSnapshot, blocked: str):
    """The answer once device codes are blocked: whether somebody the policy covers signed in with one since. An account
    it leaves out may use one, which is what leaving it out is for."""
    names = _names(snap)
    accounts = {i: (names.get(i, i), u.get("userType") or "Member") for i, u in happened.people(snap).items()}
    found, did = happened.past_policies(snap, past_policy.CODE, accounts), "signed in with a device code"
    if not found.past:
        return ("pass", blocked + found.backed(f"nobody it covers {did}", did), [])
    findings = [
        Finding(
            "medium", p.label, f"Signed in with a device code {p.often}, though it should be blocked", p.uid, seen=True
        )
        for p in found.past
    ]
    return ("fail", blocked + found.but(did), findings, SEEN_ADVICE + SEEN_CLOSES.strip())


def _quoted(policies: list[dict]) -> str:
    return ", ".join(f'"{coverage.policy_name(p)}"' for p in policies)


def _left_out(policy: dict) -> str:
    """Who a policy for all users leaves out, counted: ", which leaves out 2 accounts and 1 group"."""
    spec = (policy.get("conditions") or {}).get("users") or {}
    accounts = [u for u in spec.get("excludeUsers") or [] if u != "GuestsOrExternalUsers"]
    parts = [
        plural(len(ids), word)
        for ids, word in (
            (accounts, "account"),
            (spec.get("excludeGroups") or [], "group"),
            (spec.get("excludeRoles") or [], "admin role"),
        )
        if ids
    ]
    if spec.get("excludeGuestsOrExternalUsers") or "GuestsOrExternalUsers" in (spec.get("excludeUsers") or []):
        parts.append("guests")
    if not parts:
        return ""
    return ", which leaves out " + (", ".join(parts[:-1]) + " and " if len(parts) > 1 else "") + parts[-1]


def unread_admin_role_groups(snap: TenantSnapshot) -> list[dict]:
    """Privileged groups whose members were not read. Empty when every such group was read, or none hold a role."""
    rows = snap.objects("admin_roles", "role_assignment")
    if not rows:
        return []
    held = {r.get("viaGroupId") for r in rows if r.get("viaGroupId")}
    run = snap.runs.get("admin_roles")
    partial = bool(run and run["status"] == "partial")
    unread = []
    for r in rows:
        if r.get("principalType") != "group" or not r.get("privileged") or not r.get("principalId"):
            continue
        read = r.get("membersRead")
        if read is False or (read is None and partial and r["principalId"] not in held):
            unread.append(r)
    return unread


def admin_members_unavailable(snap: TenantSnapshot) -> str | None:
    """Why admin checks that need group members cannot run, or None when membership was read."""
    unread = unread_admin_role_groups(snap)
    if not unread:
        return None
    names = [g.get("displayName") or g.get("principalId") or "a group" for g in unread]
    shown = ", ".join(names[:3])
    extra = f" and {len(names) - 3} more" if len(names) > 3 else ""
    return f"Members of {shown}{extra} weren't read, so who holds admin roles through a group is unknown"


def _privileged_users(snap: TenantSnapshot, eligible: bool = False) -> list[dict] | None:
    """Privileged role assignments with a principal: active ones, and PIM-eligible ones too when asked.

    Members of a group that holds a role have rows of their own, marked with the group (``viaGroup``).
    None when admin roles haven't been collected, or when a privileged group's members weren't read.
    """
    rows = snap.objects("admin_roles", "role_assignment")
    if rows is None:
        return None
    if unread_admin_role_groups(snap):
        return None
    return [
        dict(r, roleName=r.get("roleName") or "Unknown role")
        for r in rows
        if r.get("privileged") and (eligible or r.get("assignment") == "active") and r.get("principalId")
    ]


def _role(a: dict) -> str:
    """ "Global Administrator", "Global Administrator through Tenant admins", and "(eligible)" under PIM."""
    text = a.get("roleName") or "Unknown role"
    if a.get("viaGroup"):
        text += f" through {a['viaGroup']}"
    return f"{text} (eligible)" if a.get("assignment") == "eligible" else text


def _by_principal(admins: list[dict]) -> dict[str, list[dict]]:
    """Assignments grouped by who holds them, so one account with several roles is one finding naming all."""
    out: dict[str, list[dict]] = {}
    for a in admins:
        out.setdefault(a["principalId"], []).append(a)
    return out


def _roles_text(assignments: list[dict]) -> str:
    texts = []
    for a in assignments:
        if (t := _role(a)) not in texts:
            texts.append(t)
    return ", ".join(texts)


@rule(
    "admin_mfa",
    "Every admin has MFA registered",
    "Admins haven't set up MFA",
    "Admins",
    "Have every admin without MFA register a strong method (Authenticator or a FIDO2 key), or remove their role. "
    "Break-glass accounts should use FIDO2 keys kept offline.",
)
def admin_mfa(snap: TenantSnapshot, now: datetime):
    # PIM-eligible holders count: whoever sets up MFA on the account first can activate the role.
    if reason := admin_members_unavailable(snap):
        return _unavailable(reason)
    admins = _privileged_users(snap, eligible=True)
    reg = snap.objects("mfa_registration", "mfa_registration")
    if admins is None or reg is None:
        return _unavailable("Needs admin role and MFA registration data")
    if not reg:
        return _unavailable("Microsoft returned no MFA registration data yet")
    registered = {r["_id"]: mfa_set_up(r) for r in reg}
    names = {r["_id"]: r for r in reg}  # what an account goes by says what kind it looks like
    findings, seen, eligible = [], set(), 0
    for pid, held in _by_principal(admins).items():
        a = held[0]
        if a.get("principalType") != "user" or any(h.get("accountEnabled") is False for h in held):
            continue
        seen.add(pid)
        if registered.get(pid) is False:
            care = coverage.care(names[pid], "mfa")
            detail = f"{_roles_text(held)} with no MFA method registered{care}"
            findings.append(Finding("critical", _label(a), detail, pid))
            eligible += all(h.get("assignment") == "eligible" for h in held)
        elif pid not in registered:
            findings.append(Finding("low", _label(a), f"{_roles_text(held)}: MFA registration unknown", pid))
    missing = sum(f.severity == "critical" for f in findings)
    unknown = len(findings) - missing
    if missing:
        extra = f" ({eligible} through PIM)" if eligible else ""
        extra += f", and {unknown} whose registration isn't known" if unknown else ""
        return ("fail", f"{plural(missing, 'admin')} without MFA{extra}", findings)
    if unknown:  # can't call it a pass, and "0 admins without MFA" as a failure reads as nonsense
        return _unavailable(f"MFA registration isn't known for {plural(unknown, 'admin')}")
    return (
        "pass",
        f"{every(len(seen), 'privileged user', start=True)} {verb(len(seen), 'has', 'have')} MFA registered",
        [],
    )


@rule(
    "global_admin_count",
    "Between 2 and 4 Global Administrators",
    "Too few or too many Global Administrators",
    "Admins",
    "Keep two to four Global Administrators: enough for a break-glass account, few enough to protect. "
    "Move day-to-day work to narrower roles such as User or Exchange Administrator.",
)
def global_admin_count(snap: TenantSnapshot, now: datetime):
    if reason := admin_members_unavailable(snap):
        return _unavailable(reason)
    admins = _privileged_users(snap, eligible=True)
    if admins is None:
        return _unavailable("Admin role data hasn't been collected yet")
    # People who can sign in as Global Administrator now: enabled user accounts, directly or through a
    # group. Apps, groups themselves, disabled accounts and PIM-eligible holders don't count.
    held = [a for a in admins if a.get("roleName") == "Global Administrator" and a.get("principalType") == "user"]
    gas = {
        a["principalId"]: a for a in held if a.get("assignment") == "active" and a.get("accountEnabled") is not False
    }
    n = len(gas)
    if n > 4:
        return (
            "fail",
            f"{n} Global Administrators",
            [Finding("medium", _label(a), _role(a), pid) for pid, a in gas.items()],
        )
    if n == 0:
        eligible = {a["principalId"] for a in held if a.get("assignment") == "eligible"}
        detail = "No enabled account holds Global Administrator permanently"
        if eligible:
            detail += f" ({plural(len(eligible), 'account')} can activate it through PIM)"
        detail += ", so there is no break-glass account to recover access"
        return ("fail", "No active Global Administrator", [Finding("medium", "Tenant", detail)])
    if n < 2:
        return (
            "fail",
            "1 Global Administrator",
            [
                Finding(
                    "low", "Tenant", "Only one Global Administrator; there is no break-glass account to recover access"
                )
            ],
        )
    return ("pass", f"{n} Global Administrators", [])


@rule(
    "guest_admins",
    "No guests or members from outside hold admin roles",
    "People from outside the organisation hold admin roles",
    "Admins",
    "Remove admin roles from accounts that belong to another organisation, whether they're guests or set up as "
    "members. If an external partner needs access, use GDAP or an account of this tenant's own, protected by MFA. If "
    "the account comes from another tenant of the same company and is meant to have the role, record it as agreed.",
    revised="2.13",
)
def guest_admins(snap: TenantSnapshot, now: datetime):
    if reason := admin_members_unavailable(snap):
        return _unavailable(reason)
    admins = _privileged_users(snap, eligible=True)
    if admins is None:
        return _unavailable("Admin role data hasn't been collected yet")
    known = outsiders.outside_members(snap)
    people = _by_principal([a for a in admins if outsiders.from_outside(a) or a.get("principalId") in known])
    guests = {pid for pid, held in people.items() if any(outsiders.is_guest(a) for a in held)}
    findings = [
        Finding(
            "high",
            _label(held[0]),
            f"{outsiders.GUEST if pid in guests else outsiders.OUTSIDE_MEMBER} holding {_roles_text(held)}",
            pid,
        )
        for pid, held in people.items()
    ]
    members = len(people) - len(guests)
    said = " and ".join(
        x for x in (plural(len(guests), "guest") if guests else "", _outside_members(members) if members else "") if x
    )
    return (
        ("fail", f"{said} with admin roles", findings)
        if findings
        else ("pass", "Nobody from outside holds a privileged role", [])
    )


def _outside_members(n: int) -> str:
    return plural(n, outsiders.OUTSIDE_MEMBER.lower(), "members from outside")


@rule(
    "service_principal_admins",
    "Apps with admin roles are reviewed",
    "Apps hold admin roles and need reviewing",
    "Admins",
    "Check each app that holds a privileged directory role still needs it. A compromised app secret "
    "with an admin role bypasses MFA entirely.",
)
def service_principal_admins(snap: TenantSnapshot, now: datetime):
    if reason := admin_members_unavailable(snap):
        return _unavailable(reason)
    admins = _privileged_users(snap, eligible=True)
    if admins is None:
        return _unavailable("Admin role data hasn't been collected yet")
    own = snap.own_app_ids
    apps = _by_principal(
        [
            a
            for a in admins
            if a.get("principalType") == "servicePrincipal"
            and not ((a.get("appId") or "").lower() in own and a.get("roleName") == "Global Reader")
        ]
    )
    findings = [
        Finding("medium", held[0].get("displayName") or pid, f"App holding {_roles_text(held)}", pid)
        for pid, held in apps.items()
    ]
    return (
        ("fail", f"{plural(len(findings), 'app')} with privileged roles", findings)
        if findings
        else ("pass", "No apps hold privileged roles", [])
    )


MAYBE_AN_ADMIN = "This may be somebody who's already an admin through a group that couldn't be read"


def _routes_read_in_full(snap: TenantSnapshot) -> bool:
    finder = Finder(snap, lambda report: True)
    return not finder.missing() and not finder.gaps()


@rule(
    "admin_routes",
    "Nobody can give themselves admin rights",
    "Accounts can give themselves admin rights",
    "Admins",
    "Open Routes to admin and look for the reference: it says who, how, and how to close it. If it was planned, record "
    "it as agreed. If nobody knows why it's there, find out who set it up before closing it.",
    revised="2.13",
    settled=_routes_read_in_full,
    starts_quiet=True,
)
def admin_routes(snap: TenantSnapshot, now: datetime):
    """The routes through a group or an app somebody controls. Findings, alerts and tickets reach people who can't
    open Routes to admin, so nothing here names the account, the group, the app or even which of them it's through."""
    if not snap.has("admin_roles") or not snap.has(ROUTES_COLLECTOR):
        return _unavailable("Routes to admin hasn't been collected yet")
    finder = Finder(snap, lambda report: True)
    if missing := finder.missing():
        return _unavailable(f"Couldn't read {missing}, so no route counts as new or closed")
    finder.by_group()
    finder.by_app()
    gaps = finder.gaps()
    # Without Entra ID P2 nobody can switch anything on, but that may only be how the licences read today.
    unlicensed = UNLICENSED in (finder.pim.get("state"), finder.pim.get("roles"))
    findings = [
        Finding(
            r.severity,
            f"Route {r.reference}",
            "An account could give itself admin rights. Routes to admin has the details under this reference"
            + (f". {MAYBE_AN_ADMIN}" if r.maybe_held else ""),
            f"{'later' if r.later else 'now'}|{r.reference}",
            # Read in part, it can seem to reach less than it did.
            worse=(f"now|{r.further}", f"later|{r.further}") if gaps and r.further else (),
        )
        for r in finder.routes
    ]
    if gaps:
        # What's found is real, and one thing that can never be read mustn't hide it. Nothing closes, though: a route
        # that isn't here may only be out of sight, unless its account turns out to be a Global Administrator.
        unread = f"Couldn't read {listed(gaps, len(gaps))}, so no route counts as closed. Routes to admin says which"
        keep = ["now", "later"]
        known = ["now"] if unlicensed else keep
        closed = [f"{when}|{reference}" for when in known for reference in sorted(finder.closed)]
        return (
            ("fail", f"Routes to admin rights to review. {unread}", findings, None, keep, "", False, closed)
            if findings
            else _nothing_in_part(f"No routes to admin rights in what could be read. {unread}", keep, closed)
        )
    keep = ["later"] if unlicensed else []
    return (
        ("fail", f"{plural(len(findings), 'route')} to admin rights to review", findings, None, keep)
        if findings
        else ("pass", "No account can give itself admin rights through something it controls", [], None, keep)
    )


@rule(
    "users_mfa_registered",
    "Every active user has MFA registered",
    "People haven't set up MFA",
    "Identity",
    "Ask these users to register the Microsoft Authenticator app. Until they do, anyone with their "
    "password can register MFA in their place.",
)
def users_mfa_registered(snap: TenantSnapshot, now: datetime):
    reg = snap.objects("mfa_registration", "mfa_registration")
    if reg is None:
        return _unavailable("MFA registration data hasn't been collected yet")
    users = {u["_id"]: u for u in snap.objects("users", "user") or []}
    by_id = {r["_id"]: r for r in reg}
    found = mfa_people.of(snap)
    # An account that isn't in the directory is gone, or is new to it: until that's settled, what's open about it stays.
    unsettled = [] if mfa_people.directory_settles_it(snap) else found.unmatched
    if found.unread:
        n = len(found.unread)
        return (
            "unavailable",
            f"MFA registration wasn't read for {plural(n, 'enabled member')}",
            [],
            None,
            [*found.unread, *unsettled],
        )
    if not found.checked:  # an empty registration report proves nothing
        return _unavailable("Microsoft returned no MFA registration data for any enabled member yet")
    aside = f". {found.aside}" if found.aside else ""
    if found.without:
        findings = [
            Finding(
                "high" if by_id[uid].get("isAdmin") else "medium",
                _label(by_id[uid]),
                "No MFA method registered" + coverage.care({**by_id[uid], **users.get(uid, {})}, "mfa"),
                uid,
            )
            for uid in found.without
        ]
        return ("fail", f"{plural(len(findings), 'user')} without MFA{aside}", findings, None, unsettled)
    if unsettled:
        return ("unavailable", found.aside, [], None, unsettled)
    n = found.checked
    return "pass", f"{every(n, 'checked user', start=True)} {verb(n, 'has', 'have')} MFA registered{aside}", []


@rule(
    "stale_users",
    "No inactive accounts",
    "Accounts nobody uses are still switched on",
    "Accounts",
    "Disable accounts that haven't signed in for 90 days, or were created over 30 days ago and never used "
    "(after checking with their manager), then remove their licences. Inactive accounts are a common foothold "
    "for attackers.",
    needs=("entra_p1",),
)
def stale_users(snap: TenantSnapshot, now: datetime):
    users = snap.objects("users", "user")
    if users is None:
        return _unavailable("User data hasn't been collected yet")
    if users and not any(u.get("signInActivityAvailable") for u in users):
        return _unavailable("Sign-in activity needs Entra ID P1")
    findings, read = [], snap.read_at("users", now)
    for u in users:
        if not u.get("accountEnabled") or not is_stale(u, read):
            continue
        last = last_sign_in(u)
        when = (
            f"last signed in {day(last.date().isoformat())}"
            if last
            else f"never signed in, created {day(u.get('createdDateTime'))}"
        )
        kind = outsiders.kind(u)
        if u.get("licensed") and kind != outsiders.GUEST:
            kind = f"Licensed {kind.lower()}"
        severity = "medium" if u.get("licensed") else "low"
        findings.append(Finding(severity, _label(u), f"{kind}, {when}" + coverage.care(u, "inactive"), u["_id"]))
    return (
        ("fail", f"{plural(len(findings), 'account')} inactive for 90+ days or never used", findings)
        if findings
        else ("pass", "No enabled account has been inactive for 90 days", [])
    )


@rule(
    "licensed_disabled",
    "No licences on disabled accounts",
    "Disabled accounts still hold licences",
    "Licences",
    "Remove licences from disabled accounts, or convert leavers' mailboxes to shared mailboxes "
    "(free up to 50 GB, without an archive or litigation hold) before removing the licence.",
)
def licensed_disabled(snap: TenantSnapshot, now: datetime):
    users = snap.objects("users", "user")
    if users is None:
        return _unavailable("User data hasn't been collected yet")
    needs = shared_needing_licence(snap)
    findings = [
        Finding("medium", _label(u), f"Disabled, holding {plural(len(u.get('skuIds') or []), 'licence')}", u["_id"])
        for u in users
        if not u.get("accountEnabled") and u.get("licensed") and u["_id"] not in needs
    ]
    n = len(needs)
    kept = (
        f" (not counting {plural(n, 'shared mailbox', 'shared mailboxes')} that {verb(n, 'needs', 'need')} one)"
        if n
        else ""
    )
    return (
        ("fail", f"{plural(len(findings), 'disabled account')} still licensed{kept}", findings)
        if findings
        else ("pass", f"No disabled account holds a licence{kept}", [])
    )


@rule(
    "unassigned_licences",
    "No paid licences sit unassigned",
    "Paid licences aren't assigned to anyone",
    "Licences",
    "Reduce the subscription quantity at the next renewal, or assign the spare licences.",
)
def unassigned_licences(snap: TenantSnapshot, now: datetime):
    skus = snap.objects("tenant_profile", "subscribed_sku")
    if skus is None:
        return _unavailable("Licence data hasn't been collected yet")
    subscriptions = snap.objects("tenant_profile", "company_subscription")
    if not trials_readable(snap):
        return _unavailable("Trial status wasn't read, so unused licences can't be told from trials")
    summary = licence_summary(skus, None, load_prices(snap.conn, snap.tenant), now, subscriptions, trials_known=True)
    row = snap.conn.execute("SELECT value FROM settings WHERE key = 'currency'").fetchone()
    currency = row["value"] if row else "GBP"
    findings = []
    for line in summary.lines:
        if line.free or not line.unassigned:
            continue
        cost = (
            f", {line.unassigned * line.monthly_price:,.2f} {currency}/month" if line.monthly_price is not None else ""
        )
        findings.append(
            Finding("low", line.name, f"{line.unassigned} of {line.purchased} unassigned{cost}", line.sku_id)
        )
    return (
        ("fail", f"{plural(len(findings), 'subscription')} with spare licences", findings)
        if findings
        else ("pass", "Every paid licence is assigned", [])
    )


# -- Conditional Access coverage ---------------------------------------------------


def _admins_open(found: list[Finding], past: list[happened.Person]) -> str:
    """The admins these findings are about, each counted once. Whoever got in with only a password comes first: an
    admin no policy covers may be the emergency account, left out on purpose."""
    open_ = len([f for f in found if not f.seen])
    ids = {f.object_id for f in found if f.seen}
    if not ids:
        return f"{plural(open_, 'admin')} not covered by MFA"
    # One finding about a policy stands for everybody who got past it.
    got_in = [p for p in past if p.uid in ids] if not any(i.startswith("places:") for i in ids) else past
    said = f"{plural(len(got_in) or len(ids), 'admin')} signed in with only a password despite an MFA policy"
    if got_in:
        said += f", last on {day(max(p.last for p in got_in))}"
    others = verb(open_, "other admin isn't", "other admins aren't")
    return f"{said}, and {open_} {others} covered by MFA" if open_ else said


@rule(
    "admins_ca_mfa",
    "Every admin is covered by an MFA policy",
    "Admins aren't covered by an MFA policy",
    "Admins",
    "Make sure each admin is included in an enabled Conditional Access policy that requires MFA for all "
    "apps, and isn't excluded from it directly or through a group. Use a separate policy for break-glass accounts.",
    revised="2.22",
    settled=happened.compared,
)
def admins_ca_mfa(snap: TenantSnapshot, now: datetime):
    defaults, _ = _ca_data(snap)
    if reason := admin_members_unavailable(snap):
        return _unavailable(reason)
    admins = _privileged_users(snap)
    if defaults is None or admins is None:
        return _unavailable("Needs Conditional Access and admin role data")
    if defaults:
        return (
            "pass",
            "Security Defaults require MFA for admins" + happened.alone("their sign-ins aren't compared"),
            [],
        )
    no_p1 = _no_p1(snap)
    d = coverage.directory(snap)
    policies = snap.objects("conditional_access", "ca_policy") or []
    findings, seen, covered = [], set(), {}
    for a in admins:
        pid = a["principalId"]
        if a.get("principalType") != "user" or pid in seen or a.get("accountEnabled") is False:
            continue
        seen.add(pid)
        c = coverage.coverage_for(pid, _label(a), a.get("userType") or "Member", policies, d)
        if not c.mfa:
            names = ", ".join(c.excluded_from[:2])
            if len(c.excluded_from) > 3:  # one line on the Findings tab; Conditional Access coverage has them all
                names += f" and {plural(len(c.excluded_from) - 2, 'more policy')}"
            elif len(c.excluded_from) == 3:
                names += f", {c.excluded_from[2]}"
            why = f"excluded from {names}" if names else "no MFA policy applies"
            findings.append(Finding("high", c.label, f"{_role(a)}: {why}", pid))
        else:
            covered[pid] = (c.label, c.user_type)
    if findings and no_p1:
        return ("fail", f"{plural(len(findings), 'admin')} not covered by MFA", findings, SECURITY_DEFAULTS_ADVICE)
    record, did = happened.past_policies(snap, past_policy.MFA, covered), "signed in with only a password"
    slipped = _without_mfa(record.past, happened.covering(snap, coverage.requires_mfa_everywhere), "high")
    if findings:

        def say(found: list[Finding]) -> str:
            return _admins_open(found, record.past)

        return ("fail", say(findings + slipped), findings + slipped, say)
    summary = _all_are(len(seen), "active admin") + " covered"
    if slipped:
        return ("fail", summary + record.but(did), slipped, PASSWORD_ADVICE)
    if not seen:
        return ("pass", summary, [])
    return ("pass", summary + record.backed(f"none {did}", did), [])
