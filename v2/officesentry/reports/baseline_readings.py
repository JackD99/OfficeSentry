"""What a client's data says of each setting in Microsoft's security baseline (``schemes_microsoft_baseline.py``).

Each function takes a snapshot and answers with a ``Reading``. The rules they all keep:

* What wasn't read, or was only partly read, is never Met.
* A policy counts only for the people it applies to today. One in report-only mode counts for nobody, and a condition
  that lets some sign-ins past makes it Partly met.
* An emergency account left out on purpose doesn't count against a setting, and is named.
* Who a setting would reach comes from what was already collected, with "at least" where only part of it was read, and
  says so when it isn't known. Nothing here says turning a setting on is safe.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, replace
from datetime import datetime

from .. import coverage, deadlines, devices, happened, past_policy
from ..authmethods import mfa_set_up, strength, strength_is_phishing_resistant
from ..checks.apps import (
    LIMITED_CONSENT_POLICIES,
    app_risks,
    custom_consent_policies,
    user_consent_level,
)
from ..checks.base import evaluate
from ..checks.devices import intune_compliance_coverage
from ..collectors import microsoft_baseline as collected
from ..collectors.batch_reads import FAILED, READ, UNAVAILABLE, UNLICENSED, WAITING
from ..devices import parse_ts
from ..formatting import day
from ..snapshot import TenantSnapshot
from ..text import listed, plural, verb
from ..values import as_text
from . import who_would_notice
from .evidence_base import got_past
from .mail_reports import _teams_room_licence
from .schemes import FAIL, NOTHING_HERE, PARTLY, PASS, UNKNOWN, Reach, Reading

ADMIN_PORTALS = "MicrosoftAdminPortals"
INTUNE_APP = "0000000a-0000-0000-c000-000000000000"
ENROLMENT_APP = "d4ebce55-015a-49b5-a083-c84d1797ae8c"
DATAVERSE_APP = "00000007-0000-0000-c000-000000000000"
GLOBAL, INTUNE_ADMIN = "Global Administrator", "Intune Administrator"
# The roles Microsoft's page on phishing-resistant sign-in names, which are also those Security Defaults always ask.
# https://learn.microsoft.com/entra/identity/conditional-access/policy-admin-phish-resistant-mfa
PROTECTED_ROLES = frozenset(
    {
        GLOBAL,
        "Application Administrator",
        "Authentication Administrator",
        "Billing Administrator",
        "Cloud Application Administrator",
        "Conditional Access Administrator",
        "Exchange Administrator",
        "Helpdesk Administrator",
        "Password Administrator",
        "Privileged Authentication Administrator",
        "Privileged Role Administrator",
        "Security Administrator",
        "SharePoint Administrator",
        "User Administrator",
    }
)
INTUNE_ROLES = frozenset({GLOBAL, INTUNE_ADMIN})
POWER_ROLES = frozenset({GLOBAL, "Power Platform Administrator", "Dynamics 365 Administrator"})
NAMES_SHOWN = 50


def _unread(why: str) -> Reading:
    return Reading(UNKNOWN, why)


def _quoted(names: Iterable[str]) -> str:
    return listed([f'"{n}"' for n in names])


def _nothing(why: str) -> Reading:
    return Reading(NOTHING_HERE, why)


def _names(found: Iterable[str]) -> tuple[str, ...]:
    """Names in order, cut where a list stops being useful, saying how many more there are."""
    every = sorted(set(found), key=str.lower)
    more = len(every) - NAMES_SHOWN
    return (*every[:NAMES_SHOWN], *([f"and {more:,} more"] if more > 0 else []))


# -- What the baseline's own collector read ---------------------------------------------------------------

WHY = {
    WAITING: "It's waiting for the client to approve a permission Office Sentry already asks for.",
    UNAVAILABLE: "Microsoft doesn't give this setting for this client.",
    FAILED: "Microsoft didn't answer when it was last asked.",
}


def _part(snap: TenantSnapshot, part: str) -> Reading | None:
    """Why a part of the collection can't be judged, or None when it was read."""
    rows = snap.objects(collected.MicrosoftBaseline.key, "baseline_status")
    if not rows:
        return _unread("It hasn't been collected yet.")
    state = rows[0].get(part)
    if state == READ:
        return None
    if state == UNLICENSED:
        what = "SharePoint" if part == collected.SHAREPOINT else "Intune"
        return _nothing(f"The client's licences don't include {what}.")
    return _unread(WHY.get(state, WHY[FAILED]))


def _one(snap: TenantSnapshot, kind: str) -> dict:
    rows = snap.objects(collected.MicrosoftBaseline.key, kind)
    return rows[0] if rows and isinstance(rows[0], dict) else {}


def _no_intune(snap: TenantSnapshot) -> Reading | None:
    if snap.capabilities.get("intune") is False:
        return _nothing("The client's licences don't include Intune.")
    return None


# -- Conditional Access ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Person:
    id: str
    label: str
    user_type: str


@dataclass(frozen=True)
class Rule:
    """What a policy has to do to count: ``asks`` for the right thing, on one of ``apps`` (or on every app), for
    each of ``clients``."""

    asks: Callable[[dict], bool]
    apps: frozenset[str] = frozenset()
    clients: frozenset[str] = frozenset({"browser"})


@dataclass
class Covered:
    fully: list[Person]
    loosely: list[Person]  # only by a policy that lets some sign-ins past
    missing: list[Person]
    emergency: list[Person]  # left out, and looks like an account kept for emergencies
    policies: list[str]  # the ones that count for somebody
    lets_past: list[str]  # why ``loosely``


def _required(policy: dict, control: str) -> bool:
    """Whether every way past the policy includes ``control``: on its own, or with "require all"."""
    grant = policy.get("grantControls") or {}
    controls = coverage.grants(policy)
    if control not in controls:
        return False
    if str(grant.get("operator") or "OR").upper() == "AND":
        return True
    return controls == {control} and not grant.get("termsOfUse") and not grant.get("customAuthenticationFactors")


def _asks_phishing_resistant(policy: dict) -> bool:
    found = (policy.get("grantControls") or {}).get("authenticationStrength")
    return isinstance(found, dict) and strength_is_phishing_resistant(found) and _required(policy, "mfa")


def _reaches(policy: dict, rule: Rule) -> bool:
    cond = policy.get("conditions") or {}
    apps = cond.get("applications") or {}
    wanted = {a.lower() for a in rule.apps}
    named = {a.lower() for a in apps.get("includeApplications") or [] if isinstance(a, str)}
    left_out = {a.lower() for a in apps.get("excludeApplications") or [] if isinstance(a, str)}
    clients = set(cond.get("clientAppTypes") or ["all"])
    return (
        policy.get("state") == "enabled"
        and rule.asks(policy)
        and ("all" in clients or rule.clients <= clients)
        and ("all" in named or bool(wanted & named))
        and not wanted & left_out
    )


def _past(policy: dict) -> list[str]:
    """What lets some sign-ins past a policy that counts."""
    cond = policy.get("conditions") or {}
    out = [c for c in coverage.narrowing_conditions(policy) if c != "excluded apps"]
    if (cond.get("locations") or {}).get("excludeLocations"):
        out.append("places it leaves out")
    if (cond.get("platforms") or {}).get("excludePlatforms"):
        out.append("kinds of device it leaves out")
    return out


def _policies(snap: TenantSnapshot) -> tuple[list[dict], bool] | Reading:
    """The client's policies and whether Security Defaults are on, or why they can't be judged."""
    defaults = snap.objects("conditional_access", "security_defaults")
    found = snap.objects("conditional_access", "ca_policy")
    if defaults is None or found is None:
        return _unread("Conditional Access hasn't been collected yet.")
    run = snap.runs.get("conditional_access")
    if (run and run["truncated"]) or (not found and snap.metric("ca.policies_total")):
        return _unread("Conditional Access policies were only partly read.")
    if not coverage.role_ids_readable(snap):
        return _unread("The client's admin roles couldn't be read in full.")
    return found, bool(defaults and defaults[0].get("isEnabled"))


def _cover(snap: TenantSnapshot, people: list[Person], policies: list[dict], rule: Rule) -> Covered:
    directory = coverage.directory(snap)
    # Somebody who can switch a role on meets a policy for that role once they do.
    held = {uid: set(roles) for uid, roles in directory.user_roles.items()}
    templates = {
        r["_id"]: r.get("templateId") or r["_id"] for r in snap.objects("admin_roles", "role_definition") or []
    }
    for a in snap.objects("admin_roles", "role_assignment") or []:
        role = a.get("roleDefinitionId")
        if a.get("assignment") == "eligible" and a.get("directoryScopeId") in (None, "/") and a.get("principalId"):
            held.setdefault(a["principalId"], set()).add(templates.get(role, role))
    directory = replace(directory, user_roles=held)
    counts = [(p, _past(p)) for p in policies if _reaches(p, rule)]
    glass = coverage.break_glass(snap, {p.id: p.label for p in people})
    out = Covered([], [], [], [], [], [])
    for person in people:
        mine = [(p, past) for p, past in counts if coverage.applies(p, person.id, person.user_type, directory)]
        if any(not past for _, past in mine):
            out.fully.append(person)
            mine = [(p, past) for p, past in mine if not past]
        elif mine:
            out.loosely.append(person)
            out.lets_past += [f'"{coverage.policy_name(p)}" ({listed(past)})' for p, past in mine]
        else:
            (out.emergency if person.id in glass else out.missing).append(person)
        out.policies += [coverage.policy_name(p) for p, _ in mine]
    out.policies, out.lets_past = list(dict.fromkeys(out.policies)), list(dict.fromkeys(out.lets_past))
    return out


def _judged(found: Covered, who: str, whom: str, does: str) -> Reading:
    """``who`` ("admin"), ``whom`` ("admins"), ``does`` what the policies do ("ask for MFA")."""
    total = len(found.fully) + len(found.loosely) + len(found.missing)
    if not total:
        return _unread(f"No {who} could be judged: only emergency accounts were found.")
    if not found.fully and not found.loosely:
        return Reading(
            FAIL,
            f"No policy that's switched on does this for any of the {plural(total + len(found.emergency), who, whom)}.",
        )
    named = _quoted(found.policies)
    said = f"{named} {verb(len(found.policies), does + 's', does)} for {len(found.fully) + len(found.loosely)} of "
    said += plural(total, who, whom)
    if n := len(found.emergency):
        said += f", leaving out {plural(n, 'account')} that {verb(n, 'looks', 'look')} kept for emergencies"
    gaps = []
    if n := len(found.missing):
        not_covered = verb(n, "isn't", "aren't")
        gaps.append(f"{plural(n, who, whom)} {not_covered} covered.")
    if found.loosely:
        gaps.append(f"Some sign-ins get past: {listed(found.lets_past)}.")
    return Reading(PARTLY if gaps else PASS, said + ".", tuple(gaps), missed=_missed(found.missing, whom))


def _missed(people: list[Person], whom: str) -> Reach | None:
    """The people a setting isn't on for, for whoever opens the list of admins or of everyone's MFA."""
    if not people:
        return None
    report = "admins" if "admin" in whom else "mfa"
    n = len(people)
    return Reach(report, f"{plural(n, 'account')} {verb(n, 'is', 'are')} left out.", _names(p.label for p in people))


# -- What happened although the setting was on --------------------------------------------------------------


def _but(found: Reading, past: str) -> Reading:
    """A setting somebody got past isn't Met. ``past`` counts them, as every gap does."""
    if not past or found.state not in (PASS, PARTLY):
        return found
    return replace(found, state=PARTLY, gaps=(*found.gaps, past))


def _past_check(snap: TenantSnapshot, now: datetime, key: str) -> str:
    """What the check of the same setting says somebody did all the same, or ""."""
    return "".join(got_past(r) for r in evaluate(snap, now, {key}))


def _past_policy(snap: TenantSnapshot, people: list[Person], what: str) -> str:
    """Who among ``people`` signed in without a policy that asks them at every sign-in, whichever app it was, or ""."""
    found = happened.past_policies(snap, what, {p.id: (p.label, p.user_type) for p in people})
    if not found.past:
        return ""
    did = "signed in with only a password" if what == past_policy.MFA else "signed in from another device"
    return f"But {found.but(did).removeprefix(', but ')}."


# -- People ------------------------------------------------------------------------------------------------


def _admins(snap: TenantSnapshot, roles: Collection[str]) -> list[Person] | Reading:
    """Everyone enabled who holds one of ``roles`` or can switch it on, through a group too."""
    rows = snap.objects("admin_roles", "role_assignment")
    if rows is None:
        return _unread("Admin roles haven't been collected yet.")
    mine = [r for r in rows if r.get("roleName") in roles]
    through = {r.get("viaGroupId") for r in rows}
    for r in mine:
        if (
            r.get("principalType") == "group"
            and r.get("membersRead") is not True
            and r.get("principalId") not in through
        ):
            return _unread("The members of a group that holds an admin role weren't read.")
    off = {u["_id"] for u in snap.objects("users", "user") or [] if u.get("accountEnabled") is False}
    out = {}
    for r in mine:
        pid = r.get("principalId")
        if r.get("principalType") == "user" and isinstance(pid, str) and r.get("accountEnabled") is not False:
            if pid not in off:
                label = as_text(r.get("userPrincipalName")) or as_text(r.get("displayName")) or pid
                out.setdefault(pid, Person(pid, label, as_text(r.get("userType")) or "Member"))
    return list(out.values()) or _unread("Nobody was found holding one of these admin roles.")


def _intune_people(snap: TenantSnapshot) -> tuple[list[Person] | Reading, str]:
    """Who can administer Intune, and what's missing from that: Intune has admin roles of its own."""
    people = _admins(snap, INTUNE_ROLES)
    if isinstance(people, Reading):
        return people, ""
    status = (snap.objects("intune_roles", "intune_role_status") or [{}])[0]
    if status.get("state") != READ or status.get("unread"):
        return people, "Who holds Intune's own admin roles wasn't read, so they aren't counted."
    groups = {g["_id"]: g for g in snap.objects("intune_roles", "intune_role_group") or []}
    known = {p.id for p in people}
    for a in snap.objects("intune_roles", "intune_role_assignment") or []:
        for gid in a.get("groups") or []:
            group = groups.get(gid) or {}
            if group.get("deleted"):
                continue
            if not isinstance(group.get("members"), list):
                return people, "The members of a group that holds an Intune admin role weren't read."
            for m in group["members"]:
                if m.get("accountEnabled") is not False and m.get("id") and m["id"] not in known:
                    known.add(m["id"])
                    label = as_text(m.get("userPrincipalName")) or as_text(m.get("displayName")) or m["id"]
                    people.append(Person(m["id"], label, as_text(m.get("userType")) or "Member"))
    return people, ""


def _with_gap(found: Reading, gap: str) -> Reading:
    """The same with something that wasn't read, so that it's never Met."""
    if not gap or found.state not in (PASS, PARTLY):
        return found
    return replace(found, state=PARTLY, gaps=(*found.gaps, gap))


def _registrations(snap: TenantSnapshot) -> dict[str, dict]:
    return {r["_id"]: r for r in snap.objects("mfa_registration", "mfa_registration") or []}


def _without_mfa(snap: TenantSnapshot, people: list[Person], before: str) -> Reach | None:
    """Which of these people have nothing to answer an MFA prompt with yet."""
    reg = _registrations(snap)
    if not reg:
        return Reach("mfa", "Who has MFA set up isn't known: that hasn't been read.")
    known = {p: mfa_set_up(reg[p.id]) for p in people if p.id in reg}
    without = [p.label for p, ready in known.items() if ready is False]
    unknown = len(people) - sum(ready is not None for ready in known.values())
    said = (
        f"{plural(len(without), 'person', 'people')} of {len(people):,} {verb(len(without), 'has', 'have')} no MFA "
        f"method yet, and would have to set one up {before}"
        if without
        else f"Everyone whose MFA is known, {len(people) - unknown:,} of {len(people):,}, already has a method set up"
    )
    if unknown:
        said += f". It isn't known for {unknown:,}"
    return Reach("mfa", f"{said}.", _names(without))


# -- Signing in --------------------------------------------------------------------------------------------


def phishing_resistant_admins(snap: TenantSnapshot, now: datetime) -> Reading:
    found = _policies(snap)
    people = _admins(snap, PROTECTED_ROLES)
    for problem in (found, people):
        if isinstance(problem, Reading):
            return problem
    policies, defaults = found
    reach = _weak_admins(snap, people)
    if defaults:
        return Reading(FAIL, "Security Defaults ask admins for MFA, but accept a code or an approval.", reach=reach)
    rule = Rule(_asks_phishing_resistant, frozenset({ADMIN_PORTALS}))
    judged = _judged(_cover(snap, people, policies, rule), "admin", "admins", "ask")
    said = judged.said.replace(" asks for ", " asks for a phishing-resistant sign-in for ", 1)
    said = said.replace(" ask for ", " ask for a phishing-resistant sign-in for ", 1)
    return _but(replace(judged, said=said, reach=reach), _past_policy(snap, people, past_policy.MFA))


def _weak_admins(snap: TenantSnapshot, people: list[Person]) -> Reach:
    reg = _registrations(snap)
    if not reg:
        return Reach("auth-methods", "Which sign-in methods admins have isn't known: that hasn't been read.")
    weak, unknown = [], 0
    for p in people:
        s = strength(reg.get(p.id))
        if s is None:
            unknown += 1
        elif not s.phishing_resistant:
            weak.append(f"{p.label} ({', '.join(s.labels) if s.labels else 'no MFA method'})")
    said = (
        f"{plural(len(weak), 'admin')} of {len(people):,} {verb(len(weak), 'has', 'have')} no passkey, security key or "
        "Windows Hello yet, and couldn't open an admin centre until they set one up"
        if weak
        else f"Every admin whose methods are known, {len(people) - unknown:,} of {len(people):,}, has a "
        "phishing-resistant one"
    )
    return Reach("auth-methods", said + (f". It isn't known for {unknown:,}." if unknown else "."), _names(weak))


def _everyone(snap: TenantSnapshot, guests: bool) -> list[Person] | Reading:
    users = snap.objects("users", "user")
    run = snap.runs.get("users")
    if users is None:
        return _unread("Users haven't been collected yet.")
    if run and run["truncated"]:
        return _unread("The client's users were only partly read.")
    people = [
        Person(u["_id"], as_text(u.get("userPrincipalName")) or as_text(u.get("displayName")) or u["_id"], kind)
        for u in users
        if u.get("accountEnabled") and ((kind := as_text(u.get("userType")) or "Member") != "Guest" or guests)
    ]
    return people or _unread("The client has no enabled accounts.")


def legacy_sign_ins(snap: TenantSnapshot, now: datetime) -> Reading:
    found = _policies(snap)
    people = _everyone(snap, guests=True)
    for problem in (found, people):
        if isinstance(problem, Reading):
            return problem
    policies, defaults = found
    past = _past_check(snap, now, "legacy_auth_blocked")
    if defaults:
        on = Reading(PASS, "Security Defaults block sign-ins that can't do MFA.")
        return _but(replace(on, reach=_old_sign_ins(snap, now)), past) if past else on
    old = frozenset({"exchangeActiveSync", "other"})
    judged = _judged(
        _cover(snap, people, policies, Rule(lambda p: "block" in coverage.grants(p), clients=old)),
        "account",
        "accounts",
        "block",
    )
    said = judged.said.replace(" blocks for ", " blocks old sign-ins for ", 1).replace(
        " block for ", " block old sign-ins for ", 1
    )
    return _but(replace(judged, said=said, reach=_old_sign_ins(snap, now)), past)


def _old_sign_ins(snap: TenantSnapshot, now: datetime) -> Reach:
    source = who_would_notice.Source(snap, now, "legacy_signins")
    used = who_would_notice.signed_in(source, bool)
    if used is None:
        return Reach(
            "legacy-auth",
            "Who still uses an old sign-in isn't known. That comes from the sign-in log, which needs Entra ID P1.",
        )
    if not used and not source.whole:
        return Reach("legacy-auth", "Who still uses an old sign-in isn't known: the sign-in log was only partly read.")
    said = (
        f"{source.count(len(used), 'account')} signed in this way in the 30 days to {source.read}, and "
        "couldn't any more"
        if used
        else f"No account signed in this way in the 30 days to {source.read}"
    )
    said += ". Something used less often than that wouldn't show here."
    return Reach("legacy-auth", said, _names(f"{user} ({listed(sorted(how))})" for user, how in used.items()))


def _defaults_for(people: list[Person], always: list[Person] | Reading) -> Reading:
    """Security Defaults always ask the roles Microsoft lists, and other people only when it thinks they should."""
    known = {p.id for p in always} if isinstance(always, list) else set()
    others = [p for p in people if p.id not in known]
    said = "Security Defaults ask the main admin roles for MFA every time"
    if not others:
        return Reading(PASS, f"{said}.")
    n = len(others)
    gap = f"{plural(n, 'other admin')} {verb(n, 'is', 'are')} only asked when Microsoft thinks it's needed."
    return Reading(PARTLY, f"{said}.", (gap,), missed=_missed(others, "admins"))


def _mfa_said(judged: Reading) -> Reading:
    said = judged.said.replace(" requires for ", " requires MFA for ", 1).replace(
        " require for ", " require MFA for ", 1
    )
    return replace(judged, said=said)


def intune_mfa(snap: TenantSnapshot, now: datetime) -> Reading:
    if none := _no_intune(snap):
        return none
    found = _policies(snap)
    people, missing = _intune_people(snap)
    for problem in (found, people):
        if isinstance(problem, Reading):
            return problem
    policies, defaults = found
    if defaults:
        judged = _defaults_for(people, _admins(snap, PROTECTED_ROLES))
    else:
        rule = Rule(coverage.requires_mfa, frozenset({INTUNE_APP, ADMIN_PORTALS}))
        judged = _mfa_said(_judged(_cover(snap, people, policies, rule), "Intune admin", "Intune admins", "require"))
    judged = _but(_with_gap(judged, missing), _past_policy(snap, people, past_policy.MFA))
    return replace(judged, reach=_without_mfa(snap, people, "before opening Intune"))


def intune_compliant_device(snap: TenantSnapshot, now: datetime) -> Reading:
    if none := _no_intune(snap):
        return none
    found = _policies(snap)
    people, missing = _intune_people(snap)
    for problem in (found, people):
        if isinstance(problem, Reading):
            return problem
    policies, _ = found
    rule = Rule(lambda p: _required(p, "compliantDevice"), frozenset({INTUNE_APP, ADMIN_PORTALS}))
    judged = _judged(_cover(snap, people, policies, rule), "Intune admin", "Intune admins", "require")
    said = judged.said.replace(" requires for ", " requires a compliant device for ", 1).replace(
        " require for ", " require a compliant device for ", 1
    )
    judged = replace(_with_gap(judged, missing), said=said, reach=_no_compliant_device(snap, people))
    return _but(judged, _past_policy(snap, people, past_policy.DEVICE))


def _no_compliant_device(snap: TenantSnapshot, people: list[Person]) -> Reach:
    managed = devices.objects(snap, "managed_device")
    status = (snap.objects("devices", "intune_status") or [{}])[0]
    if managed is None or status.get("available") is not True:
        return Reach("devices", "Which admins have a compliant device isn't known: Intune's devices weren't read.")
    good = {as_text(d.get("userPrincipalName")).lower() for d in managed if d.get("complianceState") == "compliant"}
    without = [p.label for p in people if p.label.lower() not in good]
    said = (
        f"{plural(len(without), 'Intune admin')} of {len(people):,} {verb(len(without), 'has', 'have')} no compliant "
        "device in Intune, and couldn't open it from the ones they use now."
        if without
        else "Every Intune admin has at least one compliant device in Intune."
    )
    return Reach("devices", said, _names(without))


def enrolment_mfa(snap: TenantSnapshot, now: datetime) -> Reading:
    if none := _no_intune(snap):
        return none
    found = _policies(snap)
    people = _everyone(snap, guests=False)
    for problem in (found, people):
        if isinstance(problem, Reading):
            return problem
    policies, defaults = found
    reach = _without_mfa(snap, people, "before enrolling a device")
    if defaults:
        gap = "People who aren't admins are only asked when Microsoft thinks it's needed, not each time."
        return Reading(PARTLY, "Security Defaults have everyone set up MFA.", (gap,), reach)
    rule = Rule(coverage.requires_mfa, frozenset({ENROLMENT_APP}), frozenset({"mobileAppsAndDesktopClients"}))
    judged = _judged(_cover(snap, people, policies, rule), "account", "accounts", "require")
    return _but(replace(_mfa_said(judged), reach=reach), _past_policy(snap, people, past_policy.MFA))


def power_platform_mfa(snap: TenantSnapshot, now: datetime) -> Reading:
    found = _policies(snap)
    people = _admins(snap, POWER_ROLES)
    for problem in (found, people):
        if isinstance(problem, Reading):
            return problem
    policies, defaults = found
    reach = _without_mfa(snap, people, "before opening the Power Platform admin centre")
    if defaults:
        return replace(_defaults_for(people, _admins(snap, PROTECTED_ROLES)), reach=reach)
    judged = _mfa_said(
        _judged(_cover(snap, people, policies, Rule(coverage.requires_mfa)), "admin", "admins", "require")
    )
    if judged.state == FAIL:
        named = _cover(snap, people, policies, Rule(coverage.requires_mfa, frozenset({DATAVERSE_APP, ADMIN_PORTALS})))
        if named.fully or named.loosely:
            which = _quoted(named.policies)
            gap = f"{which} only {verb(len(named.policies), 'covers', 'cover')} some of Microsoft's apps. Check in "
            gap += "Entra that Power Platform is one of them."
            judged = Reading(PARTLY, "MFA is required for some admin apps.", (gap,))
    return _but(replace(judged, reach=reach), _past_policy(snap, people, past_policy.MFA))


# -- Apps --------------------------------------------------------------------------------------------------


def _own_apps(snap: TenantSnapshot) -> list[dict] | None:
    return snap.objects("app_consents", "application")


def _app_name(app: dict) -> str:
    return as_text(app.get("displayName")) or as_text(app.get("appId")) or app["_id"]


def _restriction_gaps(rows: Iterable[tuple[str, dict | None]]) -> tuple[int, list[str]]:
    """How many restrictions are on, and what's wrong with each that isn't on for everything."""
    on, gaps = 0, []
    for what, r in rows:
        if not r or r.get("state") != "enabled":
            tried = " It's only being tried out, not enforced." if r and r.get("state") == "audit" else ""
            gaps.append(f"{what} aren't blocked.{tried}")
            continue
        on += 1
        if since := r.get("since"):
            gaps.append(f"{what} are only blocked for apps made after {day(as_text(since))}.")
        if r.get("exempt"):
            gaps.append(f"Some people or apps are let past the block on {what[0].lower()}{what[1:]}.")
    return on, gaps


def _custom_policies(snap: TenantSnapshot, loosens: Callable[[dict], bool]) -> list[str]:
    """Policies for particular apps, which win over the default, that leave a restriction off."""
    rows = snap.objects(collected.MicrosoftBaseline.key, "app_management_exception") or []
    names = [as_text(p.get("name")) or "Unnamed policy" for p in rows if p.get("isEnabled") and loosens(p)]
    if not names:
        return []
    which = _quoted(sorted(names))
    given = verb(len(names), "lets the apps it's given to", "let the apps they're given to")
    return [f"{which} {given} past the default."]


def app_passwords(snap: TenantSnapshot, now: datetime) -> Reading:
    if problem := _part(snap, collected.APPS):
        return problem
    policy, reach = _one(snap, "app_management_policy"), _apps_with_secrets(snap, now)
    if not policy or policy.get("isEnabled") is None:
        return _unread("Microsoft didn't say whether the policy for apps is on.")
    if policy["isEnabled"] is False:
        return Reading(FAIL, "The policy that stops apps being given new passwords is off.", reach=reach)
    own = (policy.get("applications") or {}).get("additions") or {}
    here = (policy.get("servicePrincipals") or {}).get("additions") or {}
    on, gaps = _restriction_gaps(
        (
            ("New passwords on the client's own apps", own.get("passwordAddition")),
            ("New shared keys on the client's own apps", own.get("symmetricKeyAddition")),
            ("New passwords on apps from elsewhere", here.get("passwordAddition")),
            ("New shared keys on apps from elsewhere", here.get("symmetricKeyAddition")),
        )
    )
    if not on:
        return Reading(FAIL, "Apps can still be given new passwords.", tuple(gaps), reach)

    def loosens(p: dict) -> bool:
        return any(
            r.get("state") != "enabled" or r.get("since") or r.get("exempt")
            for key, r in (p.get("additions") or {}).items()
            if key in ("passwordAddition", "symmetricKeyAddition")
        )

    gaps += _custom_policies(snap, loosens)
    said = (
        "New passwords and shared keys are blocked on every app."
        if not gaps
        else "New passwords are blocked on some apps."
    )
    return Reading(PARTLY if gaps else PASS, said, tuple(gaps), reach)


def _apps_with_secrets(snap: TenantSnapshot, now: datetime) -> Reach:
    apps = _own_apps(snap)
    if apps is None:
        return Reach("apps", "Which apps use a password isn't known: apps haven't been read.")
    using = []
    for a in apps:
        ends = [
            c.get("endDateTime")
            for c in a.get("credentials") or []
            if c.get("type") == "secret" and ((at := parse_ts(c.get("endDateTime"))) is None or at > now)
        ]
        if ends:
            last = max((as_text(e) for e in ends), default="")
            using.append(f"{_app_name(a)} (runs out {day(last)})" if last else _app_name(a))
    n = len(using)
    if not n:
        return Reach("apps", "None of the client's own apps has a password that still works.")
    said = f"{plural(n, 'app')} of the client's own {verb(n, 'signs', 'sign')} in with a password. "
    said += (
        f"{verb(n, 'It keeps', 'They keep')} working, but {verb(n, 'it', 'they')} couldn't be given a new one when it "
    )
    return Reach("apps", said + "runs out: move to a certificate or a managed identity first.", _names(using))


def multi_tenant_apps(snap: TenantSnapshot, now: datetime) -> Reading:
    if problem := _part(snap, collected.APPS):
        return problem
    policy, reach = _one(snap, "app_management_policy"), _open_apps(snap)
    if not policy or policy.get("isEnabled") is None:
        return _unread("Microsoft didn't say whether the policy for apps is on.")
    if policy["isEnabled"] is False:
        return Reading(FAIL, "The policy that limits which organisations an app can be open to is off.", reach=reach)
    on, gaps = _restriction_gaps(
        [("Apps open to every organisation", (policy.get("applications") or {}).get("multiTenant"))]
    )
    if not on:
        return Reading(FAIL, "A new app can be open to people from every organisation.", tuple(gaps), reach)

    def loosens(p: dict) -> bool:
        r = p.get("multiTenant")
        return bool(r) and (r.get("state") != "enabled" or bool(r.get("since") or r.get("exempt")))

    gaps += _custom_policies(snap, loosens)
    said = "An app can't be made open to every organisation" + (", with exceptions." if gaps else ".")
    return Reading(PARTLY if gaps else PASS, said, tuple(gaps), reach)


def _open_apps(snap: TenantSnapshot) -> Reach:
    apps = _own_apps(snap)
    if apps is None or any("audience" not in a for a in apps):
        return Reach(
            "apps", "Which apps are open to other organisations isn't known yet: it's read with the next collection."
        )
    wide = [
        _app_name(a) for a in apps if as_text(a.get("audience")).startswith(("AzureADMultiple", "AzureADandPersonal"))
    ]
    n = len(wide)
    if not n:
        return Reach("apps", "None of the client's own apps is open to other organisations.")
    said = f"{plural(n, 'app')} of the client's own can be signed in to from other organisations. "
    said += f"{verb(n, 'It carries', 'They carry')} on working, but changing {verb(n, 'it', 'one')} may mean naming "
    said += "those organisations."
    return Reach("apps", said, _names(wide))


def user_consent(snap: TenantSnapshot, now: datetime) -> Reading:
    rows = snap.objects("tenant_policies", "authorization_policy")
    if not rows:
        return _unread("Consent settings haven't been collected yet.")
    policy, reach = rows[0], _own_consent(snap, now)
    past = _past_check(snap, now, "user_consent")
    level = user_consent_level(policy)
    if level == "off":
        off = Reading(PASS, "People can't approve apps for themselves at all, which is stricter than Microsoft asks.")
        return _but(replace(off, reach=reach), past) if past else off
    if level == "any":
        return Reading(FAIL, "Anyone can approve any app for themselves.", reach=reach)
    gaps = []
    if custom := custom_consent_policies(policy):
        gaps.append(
            f"The client has its own rules for this ({listed(sorted(custom))}). Office Sentry can't tell which apps "
            "they allow, so check them in Entra."
        )
    if any(p.endswith(LIMITED_CONSENT_POLICIES[0]) for p in policy.get("permissionGrantPolicies") or []):
        gaps.append(
            "Apps from any verified publisher can be approved. Microsoft asks for Microsoft 365 certified apps and the "
            "client's own only."
        )
    if any(p.endswith(LIMITED_CONSENT_POLICIES[1]) for p in policy.get("permissionGrantPolicies") or []):
        gaps.append(
            "Microsoft's own changing rules decide which apps can be approved. They aren't limited to Microsoft 365 "
            "certified apps and the client's own."
        )
    return _but(Reading(PARTLY, "People can approve some apps for themselves.", tuple(gaps), reach), past)


def _own_consent(snap: TenantSnapshot, now: datetime) -> Reach:
    source = who_would_notice.Source(snap, now, "app_consents")
    risks = app_risks(snap)
    if risks is None:
        return Reach("apps", "Which apps people approved for themselves isn't known: apps haven't been read.")
    apps = [a["name"] for a in risks if a["users"]]
    n = len(apps)
    if not n and not source.whole:
        return Reach("apps", "Which apps people approved for themselves isn't known: apps were only partly read.")
    said = (
        f"People have approved {source.count(n, 'app')} for themselves. {verb(n, 'It keeps', 'They keep')} the access "
        f"{verb(n, 'it has', 'they have')}, and somebody who wants another has to ask"
        if n
        else "Nobody has approved an app for themselves"
    )
    return Reach("apps", said + ".", _names(apps))


# What an app can hold in Entra to reach every mailbox, by how the permission starts.
MAIL_PERMISSIONS = ("mail.", "mailboxsettings.", "mailboxfolder.", "mailboxitem.", "calendars.", "contacts.")


def exchange_apps(snap: TenantSnapshot, now: datetime) -> Reading:
    if deadlines._no_exchange(snap):
        return _nothing("The client has no Exchange Online.")
    apps = snap.objects("app_consents", "service_principal")
    if apps is None:
        return _unread("Apps haven't been collected yet.")
    held: dict[str, set[str]] = {}
    for p in snap.objects("app_consents", "app_permission") or []:
        name = as_text(p.get("permission"))
        if name.lower() == "full_access_as_app" or name.lower().startswith(MAIL_PERMISSIONS):
            held.setdefault(as_text(p.get("clientId")), set()).add(name)
    unread = [a for a in apps if a.get("permissionsUnread")]
    # An app that's switched off can't use what it holds until somebody turns it on, so it still counts.
    using = {a["_id"]: a for a in apps if a["_id"] in held}
    ours = {i for i, a in using.items() if as_text(a.get("appId")).lower() in snap.own_app_ids}
    others = [f"{_app_name(using[i])} ({', '.join(sorted(held[i]))})" for i in using if i not in ours]
    note = f"The permissions of {plural(len(unread), 'app')} couldn't be read." if unread else ""
    mine = (
        "Office Sentry's own app reads mailbox settings this way, for the inbox rules report. It can't read email."
        if ours
        else ""
    )
    if others:
        n = len(others)
        said = f"{plural(n, 'app')} {verb(n, 'reaches', 'reach')} every mailbox through a permission given in Entra."
        why = (
            f"{verb(n, 'It stops', 'They stop')} reaching mail when that permission is removed, unless Exchange gives "
        )
        why += f"{verb(n, 'it', 'them')} the mailboxes {verb(n, 'it needs', 'they need')} first."
        gaps = tuple(g for g in (note, mine) if g)
        return Reading(FAIL, said, gaps, Reach("apps", why, _names(others)))
    if gaps := tuple(g for g in (note, mine) if g):
        return Reading(PARTLY, "No other app was found with a permission in Entra to reach every mailbox.", gaps)
    return Reading(PASS, "No app has a permission in Entra to reach every mailbox.")


# -- Exchange and SharePoint -------------------------------------------------------------------------------


def exchange_web_services(snap: TenantSnapshot, now: datetime) -> Reading:
    found = deadlines._ews(snap, now)
    if deadlines._no_exchange(snap):
        return _nothing("The client has no Exchange Online.")
    org = deadlines._organisation(snap)
    if org is None or "EwsEnabled" not in org:
        return _unread("Whether Exchange Web Services is on hasn't been read.")
    if org["EwsEnabled"] is False:
        return Reading(PASS, "Exchange Web Services is off for the whole organisation.")
    names = _names(r.name for r in found.rows)
    if found.state == deadlines.UNKNOWN:
        reach = Reach(
            "microsoft-deadlines", f"Which apps use it isn't known: {found.summary[0].lower()}{found.summary[1:]}."
        )
    elif names:
        n = len(found.rows)
        reach = Reach("microsoft-deadlines", f"{plural(n, 'app')} can use it, and would stop reaching Exchange.", names)
    else:
        reach = Reach(
            "microsoft-deadlines", f"{found.summary}. Older versions of Outlook and its add-ins may still use it."
        )
    if org["EwsEnabled"] is True and isinstance(allowed := org.get("EwsAllowedAppIDs"), list):
        only = f"only {plural(len(allowed), 'app')} may use it" if allowed else "no app is allowed to use it"
        return Reading(PARTLY, f"Exchange Web Services is on, but {only}.", reach=reach)
    if org["EwsEnabled"] is True:
        return Reading(FAIL, "Exchange Web Services is on.", reach=reach)
    return Reading(FAIL, "Exchange Web Services is still on Microsoft's default, not switched off.", reach=reach)


def sharepoint_old_sign_ins(snap: TenantSnapshot, now: datetime) -> Reading:
    if problem := _part(snap, collected.SHAREPOINT):
        return problem
    allowed = _one(snap, "sharepoint_sign_in").get("legacy")
    if allowed is None:
        return _unread("Microsoft didn't say whether old sign-ins to SharePoint are allowed.")
    if allowed is False:
        return Reading(PASS, "SharePoint and OneDrive refuse old sign-ins from apps.")
    return Reading(
        FAIL,
        "SharePoint and OneDrive accept old sign-ins from apps.",
        reach=Reach(
            "",
            "Office Sentry can't see who still signs in this way. The setting's own report, in the Microsoft 365 admin "
            "centre, lists them.",
        ),
    )


# -- Intune ------------------------------------------------------------------------------------------------

# What Microsoft says a second admin should approve, and the approval policies that cover each.
APPROVALS = (
    ("wiping a device", frozenset({"deviceWipe", "deviceAction"})),
    ("deleting a device", frozenset({"deviceDelete", "deviceAction"})),
    ("changing an admin role", frozenset({"role"})),
    ("running a script", frozenset({"script"})),
    ("changing an app", frozenset({"app"})),
)


def second_admin(snap: TenantSnapshot, now: datetime) -> Reading:
    if problem := _part(snap, collected.APPROVALS):
        return problem
    rows = [
        p for p in snap.objects(collected.MicrosoftBaseline.key, "intune_approval_policy") or [] if p.get("approvers")
    ]
    whole = {p.get("type") for p in rows if p.get("platform") in (None, "notApplicable")}
    some = {p.get("type") for p in rows} - whole
    need = [what for what, types in APPROVALS if not types & whole and not types & some]
    partial = [what for what, types in APPROVALS if not types & whole and types & some]
    people, _ = _intune_people(snap)
    reach = None
    if isinstance(people, list):
        n = len(people)
        said = f"{plural(n, 'person', 'people')} can administer Intune. "
        said += (
            "Nobody else could approve what they do, so add a second admin first."
            if n == 1
            else "Each would wait for another to approve these changes."
        )
        reach = Reach("admins", said, _names(p.label for p in people))
    gaps = []
    if need:
        gaps.append(f"One admin alone can still do this: {listed(need)}.")
    if partial:
        gaps.append(f"Only some kinds of device need approval for {listed(partial)}.")
    if len(need) == len(APPROVALS):
        return Reading(FAIL, "No approval policy covers the actions Microsoft names.", tuple(gaps), reach)
    said = "A second admin approves " + listed(
        [w for w, _ in APPROVALS if w not in need and w not in partial] or partial
    )
    return Reading(PARTLY if gaps else PASS, f"{said}.", tuple(gaps), reach)


def compliance_policy_required(snap: TenantSnapshot, now: datetime) -> Reading:
    if problem := _part(snap, collected.COMPLIANCE):
        return problem
    strict = _one(snap, "intune_settings").get("secureByDefault")
    if strict is None:
        return _unread("Microsoft didn't say how a device with no compliance policy counts.")
    if strict:
        return Reading(PASS, "A device with no compliance policy counts as not compliant.")
    status, summary, findings, *_ = intune_compliance_coverage(snap, now)
    if status == "fail":
        reach = Reach(
            "intune-policies",
            "These would start to count as not compliant, and lose access wherever Conditional Access asks for a "
            "compliant device.",
            tuple(f"{f.subject}: {f.detail}" for f in findings),
        )
    elif status == "pass":
        reach = Reach(
            "intune-policies",
            f"{summary}. A device outside the groups a policy is given to would still count as not compliant.",
        )
    else:
        reach = Reach(
            "intune-policies", f"Which devices have no policy isn't known: {summary[0].lower()}{summary[1:]}."
        )
    return Reading(FAIL, "A device with no compliance policy counts as compliant.", reach=reach)


NOTICE_PLATFORMS = (
    ("Windows", ("windows",)),
    ("iPhone and iPad", ("ios",)),
    ("Mac", ("mac",)),
    ("Android", ("android", "androidForWork")),
)


def enrolment_notices(snap: TenantSnapshot, now: datetime) -> Reading:
    if problem := _part(snap, collected.NOTICES):
        return problem
    rows = [p for p in snap.objects(collected.MicrosoftBaseline.key, "enrolment_notice") or [] if p.get("assigned")]
    reach = Reach(
        "", "Nothing stops working. People get an email or a notification when a device is enrolled in their name."
    )
    if not rows:
        return Reading(FAIL, "Nobody is told when a device is enrolled in their name.", reach=reach)
    all_of = {p.get("platform") for p in rows if p.get("everyone")}
    some = {p.get("platform") for p in rows}
    without, partial = [], []
    for name, keys in NOTICE_PLATFORMS:
        if "allPlatforms" in all_of or all(k in all_of for k in keys):
            continue
        (partial if "allPlatforms" in some or some & set(keys) else without).append(name)
    gaps = []
    if without:
        gaps.append(f"No notice is sent for {listed(without)}.")
    if partial:
        gaps.append(f"Only some people or devices get one for {listed(partial)}.")
    said = (
        "Everyone is told when a device is enrolled in their name."
        if not gaps
        else "Some people are told when a device is enrolled in their name."
    )
    return Reading(PARTLY if gaps else PASS, said, tuple(gaps), reach)


def rooms_need_compliant_device(snap: TenantSnapshot, now: datetime) -> Reading:
    users, skus = snap.objects("users", "user"), snap.objects("tenant_profile", "subscribed_sku")
    if users is None or skus is None:
        return _unread("Users and licences haven't both been collected yet.")
    room_skus = {s.get("skuId") for s in skus if _teams_room_licence(as_text(s.get("skuPartNumber")))}
    rooms = [
        Person(u["_id"], as_text(u.get("userPrincipalName")) or u["_id"], as_text(u.get("userType")) or "Member")
        for u in users
        if u.get("accountEnabled") and room_skus & set(u.get("skuIds") or [])
    ]
    if not rooms:
        return _nothing("No account has a Teams Rooms licence.")
    if none := _no_intune(snap):
        return none
    found = _policies(snap)
    if isinstance(found, Reading):
        return found
    both = frozenset({"browser", "mobileAppsAndDesktopClients"})
    rule = Rule(lambda p: _required(p, "compliantDevice"), frozenset({"Office365"}), both)
    judged = _judged(_cover(snap, rooms, found[0], rule), "room account", "room accounts", "require")
    said = judged.said.replace(" requires for ", " requires a compliant device for ", 1).replace(
        " require for ", " require a compliant device for ", 1
    )
    judged = replace(judged, said=said, reach=_rooms_reach(snap, rooms))
    return _but(judged, _past_policy(snap, rooms, past_policy.DEVICE))


def _rooms_reach(snap: TenantSnapshot, rooms: list[Person]) -> Reach:
    managed = devices.objects(snap, "managed_device")
    status = (snap.objects("devices", "intune_status") or [{}])[0]
    if managed is None or status.get("available") is not True:
        return Reach("devices", "Which rooms have a compliant device isn't known: Intune's devices weren't read.")
    good = {as_text(d.get("userPrincipalName")).lower() for d in managed if d.get("complianceState") == "compliant"}
    without = [r.label for r in rooms if r.label.lower() not in good]
    n = len(without)
    said = (
        f"{plural(n, 'room account')} {verb(n, 'has', 'have')} no compliant device in Intune, and couldn't sign in "
        f"until {verb(n, 'it does', 'they do')}. A room device enrolled without its account wouldn't show here."
        if n
        else "Every room account has a compliant device in Intune."
    )
    return Reach("devices", said, _names(without))
