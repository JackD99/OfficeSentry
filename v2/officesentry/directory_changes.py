"""What the directory audit log says was changed, one thing at a time, for the report library's tables of changes
(``reports/specific/activity_tables.py``).

``adminactivity.py`` keeps the changes an administrator should look at twice. This reads the everyday ones too, which
the activity history has always kept, and puts each in a few plain words that never vary, so a report can ask for
"Blocked" and get every one. Only what worked is a change: what was tried and didn't work comes back with ``failed``
set, for a table of its own.

Microsoft often writes one action down twice, from two of its services, and lists every event it can write without
saying which come together. Those known to are put back together here (``one_reset``, ``one_grant``).
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import adminactivity
from .adminactivity import _norm as norm
from .devices import parse_ts
from .values import as_text

PERSON, APP, SYNC, NOT_KNOWN = "Person", "App", "Directory sync", "Not known"
PARTNER = "IT partner"
MEMBER, GUEST, GROUP = "Member", "Guest", "Group"
# The accounts and apps that copy changes from the client's own servers.
_SYNC_ACCOUNTS = ("sync_", "adtoaadsyncserviceaccount", "on-premises directory synchronization")
_SYNC_APPS = ("connectsyncprovisioning", "microsoft entra connect sync")
# A phone number or an address in one of Microsoft's own sentences.
_NUMBER_OR_ADDRESS = re.compile(r"[^\s@'\"<>]+@[^\s@'\"<>]+|(?<![\w-])\+?\(?\d[\d\s().-]{5,}\d(?![\w-])")
# How the staff of a company that manages this client are named in its log. Which company is only in their display name.
# https://learn.microsoft.com/entra/id-governance/tenant-governance/how-to-monitor-governing-activity
_TECHNICIAN = re.compile(r"^user_[0-9a-f]{32}(@|$)", re.IGNORECASE)
_DELETED_NAME = re.compile(r"^[0-9a-f]{32}(?=[^@]+@)", re.IGNORECASE)  # what Microsoft puts before a deleted one's name


@dataclass
class Change:
    at: datetime
    change: str  # what happened, in the words of the tables below
    subject: str  # the account it was done to
    subject_id: str
    kind: str  # Member, Guest, App, Group, or Not known
    by: str
    by_id: str
    by_type: str
    ip: str
    activity: str  # Microsoft's own name for the event, as ``norm`` writes it
    what: str = ""  # which role, method or detail
    before: str = ""
    after: str = ""
    failed: str = ""  # why it didn't work, when it didn't
    notes: list[str] = field(default_factory=list)  # what stands out about it beside the others

    @property
    def who(self) -> str:
        """The account it was done to, for telling whether two are about the same one."""
        return self.subject_id or self.subject.lower()

    @property
    def own(self) -> bool:
        """Done by the account it was done to."""
        return bool(self.by_id and self.by_id == self.subject_id) or bool(
            self.by and self.by.lower() == self.subject.lower()
        )


# -- The parts of an event -----------------------------------------------------------------------


def _targets(event: dict, *types: str) -> list[dict]:
    found = [t for t in event.get("targetResources") or [] if isinstance(t, dict)]
    return [t for t in found if as_text(t.get("type")).lower() in types] if types else found


def _name(target: dict) -> str:
    said = as_text(target.get("userPrincipalName")) or as_text(target.get("displayName"))
    return _DELETED_NAME.sub("", said)


def _by(event: dict) -> tuple[str, str, str, str]:
    """(who, their ID, Person, App, Directory sync, IT partner or Not known, IP address)."""
    name, kind, ip = adminactivity._actor(event)
    who = adminactivity._actor_id(event, kind) or ""
    low = name.lower()
    if low.startswith(_SYNC_ACCOUNTS if kind == "user" else _SYNC_APPS):
        return name, who, SYNC, ip
    if kind == "user" and _TECHNICIAN.match(name):
        company = as_text(event["initiatedBy"]["user"].get("displayName")).strip()
        return f"{company or PARTNER} ({name[:9]})", who, PARTNER, ip  # the start of their ID tells two of them apart
    return name, who, {"user": PERSON, "app": APP}.get(kind, NOT_KNOWN), ip


def _reason(event: dict, instead: str = "") -> str:
    """What Microsoft says about how it went, with ``instead`` where it gives a phone number or an address."""
    return _NUMBER_OR_ADDRESS.sub(instead, as_text(event.get("resultReason"))).strip()


def words(value) -> str:
    """A changed value as Microsoft sends it (a word, or a list of one) in words."""
    if isinstance(value, list):
        return ", ".join(filter(None, map(words, value)))
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return value.strip() if isinstance(value, str) else str(value) if isinstance(value, int | float) else ""


def _kind_of(target: dict, name: str, types: dict[str, str]) -> str:
    kind = as_text(target.get("type")).lower()
    if kind in ("serviceprincipal", "application"):
        return APP
    if kind == "group":
        return GROUP
    if "#ext#" in name.lower():
        return GUEST
    return types.get(as_text(target.get("id"))) or (MEMBER if name else NOT_KNOWN)


def _change(event: dict, target: dict, change: str, types: dict[str, str], **more) -> Change | None:
    at = parse_ts(event.get("activityDateTime"))
    if at is None:
        return None
    by, by_id, by_type, ip = _by(event)
    name, failed = _name(target), ""
    if event.get("result") != "success":
        failed = _reason(event, HIDDEN.lower())[:200] or "Microsoft doesn't say why"
    return Change(
        at,
        change,
        name or "Not named",
        as_text(target.get("id")),
        _kind_of(target, name, types),
        by,
        by_id,
        by_type,
        ip,
        norm(event.get("activityDisplayName")),
        failed=failed,
        **more,
    )


def _each(events: Iterable[dict], names: dict[str, str], types: dict[str, str]) -> Iterator[tuple[dict, Change]]:
    """One change for each account an event was about."""
    for event in events:
        change = names.get(norm(event.get("activityDisplayName")))
        for target in _targets(event, "user") if change is not None else ():
            if found := _change(event, target, change, types):
                yield event, found


def wants(*names: Iterable[str], category: str = "") -> Callable[[str, str], bool]:
    """``events.audits_between``'s ``keep``, for the events with these names."""
    wanted = frozenset(n for some in names for n in some)
    return lambda cat, activity: norm(activity) in wanted and (not category or cat.lower() == category)


def newest(changes: Iterable[Change]) -> list[Change]:
    return sorted(changes, key=lambda c: c.at, reverse=True)


# -- Accounts ------------------------------------------------------------------------------------

ACCOUNTS = {
    "add user": "Created",
    "delete user": "Deleted",
    "hard delete user": "Deleted for good",
    "restore user": "Restored",
    "disable account": "Blocked",
    "enable account": "Unblocked",
}
SHORT_LIVED = timedelta(days=7)


def accounts(events: Iterable[dict], types: dict[str, str]) -> list[Change]:
    """Accounts created, deleted, restored, blocked and unblocked."""
    out = []
    for event, c in _each(events, ACCOUNTS, types):
        if c.change == "Created" and words(_new(event, "UserType")).lower() == "guest":
            c.kind = GUEST
        out.append(c)
    return newest(out)


def _new(event: dict, name: str):
    return (adminactivity._props(event).get(name) or (None, None))[1]


def short_lived(changes: Iterable[Change]) -> list[tuple[Change, Change]]:
    """Each account deleted within a week of being created, as those two changes, latest first."""
    made: dict[str, Change] = {}
    out = []
    for c in sorted(changes, key=lambda c: c.at):
        if c.failed or not c.subject_id:
            continue
        if c.change == "Created":
            made[c.subject_id] = c
        elif c.change == "Deleted" and (first := made.pop(c.subject_id, None)) and c.at - first.at <= SHORT_LIVED:
            out.append((first, c))
    return out[::-1]


# What an "Update user" changed, by Microsoft's name for the detail: (the change, the detail in words, whether its
# value may be shown). Somebody's phone number or private address isn't.
DETAILS = {
    "UserPrincipalName": ("Sign-in name", "Sign-in name", True),
    "DisplayName": ("Name", "Display name", True),
    "GivenName": ("Name", "First name", True),
    "Surname": ("Name", "Last name", True),
    "Department": ("Job details", "Department", True),
    "JobTitle": ("Job details", "Job title", True),
    "PhysicalDeliveryOfficeName": ("Job details", "Office", True),
    "CompanyName": ("Job details", "Company", True),
    "EmployeeType": ("Job details", "Employee type", True),
    "ProxyAddresses": ("Email addresses", "Email addresses", True),
    "Mail": ("Email addresses", "Main email address", True),
    "Mobile": ("Phone or recovery details", "Mobile phone", False),
    "TelephoneNumber": ("Phone or recovery details", "Office phone", False),
    "OtherMobile": ("Phone or recovery details", "Other mobile phone", False),
    "OtherMail": ("Phone or recovery details", "Other email address", False),
    "OtherMails": ("Phone or recovery details", "Other email address", False),
    "AlternativeSecurityId": ("Phone or recovery details", "Other sign-in", False),
}
MANAGER = "set user manager"
UPDATED = "update user"
HIDDEN = "Not shown"


def details(events: Iterable[dict], types: dict[str, str]) -> list[Change]:
    """What was changed about people's accounts: a change for each detail, as one event can have several."""
    out = []
    for event, c in _each(events, {UPDATED: "", MANAGER: "Job details"}, types):
        if c.activity == MANAGER:
            c.what = "Manager"
            c.after = next((_name(t) for t in _targets(event, "user") if as_text(t.get("id")) != c.subject_id), "")
            if any(o.at == c.at and o.activity == MANAGER and o.after == c.subject for o in out[-3:]):
                continue  # the event names the manager beside the person
            out.append(c)
            continue
        for name, (old, new) in adminactivity._props(event).items():
            before, after = words(old), words(new)
            if before == after:
                continue
            if name == "UserType":
                change = {"member": "Guest made a member", "guest": "Member made a guest"}.get(after.lower())
                if change and before:
                    out.append(_copy(c, change, "Account type", before, after))
            elif name in DETAILS:
                change, what, shown = DETAILS[name]
                if not shown:
                    before, after = (HIDDEN if v else "" for v in (before, after))
                out.append(_copy(c, change, what, before[:300], after[:300]))
    return newest(out)


def _copy(c: Change, change: str, what: str, before: str, after: str) -> Change:
    return Change(
        c.at, change, c.subject, c.subject_id, c.kind, c.by, c.by_id, c.by_type, c.ip, c.activity, what, before, after,
        c.failed,
    )  # fmt: skip


# -- Passwords -----------------------------------------------------------------------------------

RESET, SELF_RESET, CHANGED = "Reset by an admin", "Reset by the person", "Changed by the person"
SIGNED_OUT = "Signed out everywhere"
PASSWORDS = {
    "reset password (self-service)": SELF_RESET,
    "change password (self-service)": CHANGED,
    "reset password (by admin)": RESET,
    "reset user password": RESET,
    "reset password": RESET,
    "change user password": CHANGED,
    "set force change user password": "Must be changed at next sign-in",
    "unlock user account (self-service)": "Unlocked by the person",
    "blocked from self-service password reset": "Blocked from resetting it",
    "update stsrefreshtokenvalidfrom timestamp": SIGNED_OUT,
    "create application password for user": "App password created",
    "delete application password for user": "App password deleted",
}
_RESETS = tuple(n for n, c in PASSWORDS.items() if c in (RESET, SELF_RESET, CHANGED))  # the one that says most first
SAME_ACTION = timedelta(minutes=2)


def passwords(events: Iterable[dict], types: dict[str, str]) -> list[Change]:
    """Passwords reset and changed, app passwords, and people signed out of everything."""
    found = [c for _, c in _each(events, PASSWORDS, types)]
    for c in found:
        if c.change == RESET and c.own:
            c.change = CHANGED
    return newest(one_reset(found))


def one_reset(changes: list[Change]) -> list[Change]:
    """Leaves out the second record of a reset. The service people reset passwords with writes one, and the directory it
    changes the password in writes another, by an account of Microsoft's."""
    by_who: dict[str, list[Change]] = defaultdict(list)
    for c in changes:
        if c.activity in _RESETS and not c.failed:
            by_who[c.who].append(c)

    def said_better(c: Change) -> bool:
        return any(
            _RESETS.index(o.activity) < _RESETS.index(c.activity) and abs(o.at - c.at) <= SAME_ACTION
            for o in by_who[c.who]
        )

    return [c for c in changes if c.failed or c.activity not in _RESETS or not said_better(c)]


# -- Sign-in methods -----------------------------------------------------------------------------

ADDED, ADMIN_ADDED = "Added by the person", "Added by an admin"
REMOVED, ADMIN_REMOVED = "Removed by the person", "Removed by an admin"
PASS, KEY_ADDED, KEY_REMOVED = "Temporary pass issued", "Passwordless sign-in added", "Passwordless sign-in removed"
METHODS = {
    "user registered security info": ADDED,
    "admin registered security info": ADMIN_ADDED,
    "admin registered temporary access pass method for user": PASS,
    "user updated security info": "Changed by the person",
    "admin updated security info": "Changed by an admin",
    "user deleted security info": REMOVED,
    "admin deleted security info": ADMIN_REMOVED,
    "user changed default security info": "Default method changed",
    "add passkey (device-bound)": KEY_ADDED,
    "add windows hello for business credential": KEY_ADDED,
    "add platform credential": KEY_ADDED,
    "add passwordless phone sign-in credential": KEY_ADDED,
    "delete passkey (device-bound)": KEY_REMOVED,
    "delete windows hello for business credential": KEY_REMOVED,
    "delete platform credential": KEY_REMOVED,
    "delete passwordless phone sign-in credential": KEY_REMOVED,
    "enable strong authentication": "Per-user MFA changed",
    "disable strong authentication": "Per-user MFA changed",
    "update per-user multifactor authentication state": "Per-user MFA changed",
    "restore multifactor authentication on all remembered devices": "Asked for MFA on every device again",
    "fraud reported - no action taken": "Reported a prompt",
    "fraud reported - user is blocked for mfa": "Reported a prompt",
    "suspicious activity reported": "Reported a prompt",
    "add bypass user": "MFA bypass or block",
    "remove bypassed user": "MFA bypass or block",
    "add blocked user": "MFA bypass or block",
    "clear block on user": "MFA bypass or block",
}
_SAID = {  # what those whose name says more than their change does were about
    "add passkey (device-bound)": "Passkey",
    "delete passkey (device-bound)": "Passkey",
    "add windows hello for business credential": "Windows Hello for Business",
    "delete windows hello for business credential": "Windows Hello for Business",
    "add platform credential": "Mac platform credential",
    "delete platform credential": "Mac platform credential",
    "add passwordless phone sign-in credential": "Phone sign-in",
    "delete passwordless phone sign-in credential": "Phone sign-in",
    "admin registered temporary access pass method for user": "Temporary Access Pass",
    "enable strong authentication": "Switched on",
    "disable strong authentication": "Switched off",
    "fraud reported - user is blocked for mfa": "Blocked from MFA",
    "add bypass user": "Let past MFA",
    "remove bypassed user": "No longer let past MFA",
    "add blocked user": "Blocked from MFA",
    "clear block on user": "No longer blocked from MFA",
}
# "User registered Mobile Phone SMS", "Admin deleted phone method for user": the reason names the method.
_METHOD = re.compile(
    r"^(?:user|admin) (?:has )?(?:successfully )?(?:registered|deleted|removed|updated|added)"
    r"(?: the)? (.+?)(?: method)?(?: for (?:the )?user)?\.?$"
    r"|^user changed (?:the )?default security info(?: for user)?(?: to| from)? (.+?)\.?$",
    re.IGNORECASE,
)
AFTER_RESET, SWAPPED = "Within a day of a password reset", "One added and one removed within an hour"


def methods(events: Iterable[dict], types: dict[str, str]) -> list[Change]:
    """Sign-in methods added to and taken off accounts. ``events`` has the password resets too, which make an added
    method worth a look."""
    events = list(events)
    out = []
    for event, c in _each(events, METHODS, types):
        c.what = _SAID.get(c.activity, "")
        if not c.what and (said := _METHOD.match(_reason(event))):
            c.what = (said[1] or said[2]).strip().removesuffix(" to").removeprefix("to").strip()[:100]
            c.what = c.what[:1].upper() + c.what[1:]
        if c.change == ADDED and "temporary access pass" in c.what.lower():
            c.change = PASS
        out.append(c)
    resets, taken, given = defaultdict(list), defaultdict(list), defaultdict(list)
    for c in passwords(events, types):
        if c.change in (RESET, SELF_RESET) and not c.failed:
            resets[c.who].append(c.at)
    for c in out:
        if c.failed:
            continue
        if c.change in (ADDED, ADMIN_ADDED, KEY_ADDED):
            given[c.who].append(c.at)
        elif c.change in (REMOVED, ADMIN_REMOVED, KEY_REMOVED):
            taken[c.who].append(c.at)
    for c in out:
        added = c.change in (ADDED, ADMIN_ADDED, KEY_ADDED)
        if c.failed or not (added or c.change in (REMOVED, ADMIN_REMOVED, KEY_REMOVED)):
            continue
        if added and any(timedelta() <= c.at - at <= timedelta(days=1) for at in resets[c.who]):
            c.notes.append(AFTER_RESET)
        if any(abs(c.at - at) <= timedelta(hours=1) for at in (taken if added else given)[c.who]):
            c.notes.append(SWAPPED)
    return newest(out)


# -- Admin roles ---------------------------------------------------------------------------------

GIVEN, TAKEN, ELIGIBLE, NOT_ELIGIBLE = "Given", "Taken away", "Made eligible", "No longer eligible"
ACTIVATED, OUTSIDE = "Activated", "Given outside PIM"
_OUTSIDE = "add member to role outside of pim (permanent)"
ROLES = {
    "add member to role": GIVEN,
    "add scoped member to role": GIVEN,
    "add member to role scoped over restricted management administrative unit": GIVEN,
    "add member to role in pim completed (permanent)": GIVEN,
    "add member to role in pim completed (timebound)": GIVEN,
    "restore member from role": GIVEN,
    "restore member from role in pim completed": GIVEN,
    "restore permanent direct role assignment": GIVEN,
    _OUTSIDE: GIVEN,
    "add eligible member to role": ELIGIBLE,
    "add eligible member to role in pim completed (permanent)": ELIGIBLE,
    "add eligible member to role in pim completed (timebound)": ELIGIBLE,
    "restore eligible member from role in pim completed": ELIGIBLE,
    "restore permanent eligible role assignment": ELIGIBLE,
    "remove member from role": TAKEN,
    "remove scoped member from role": TAKEN,
    "remove member from role scoped over restricted management administrative unit": TAKEN,
    "remove member from role in pim completed (permanent)": TAKEN,
    "remove member from role in pim completed (timebound)": TAKEN,
    "remove permanent direct role assignment": TAKEN,
    "remove eligible member from role": NOT_ELIGIBLE,
    "remove eligible member from role in pim completed (permanent)": NOT_ELIGIBLE,
    "remove eligible member from role in pim completed (timebound)": NOT_ELIGIBLE,
    "remove permanent eligible role assignment": NOT_ELIGIBLE,
    "add member to role completed (pim activation)": ACTIVATED,
    "remove member from role (pim activation expired)": "Activation ended",
    "remove member from role completed (pim deactivate)": "Activation ended",
    "add member to role request approved (pim activation)": "Activation approved",
    "add member to role request denied (pim activation)": "Activation refused",
    "add member to role canceled (pim activation)": "Activation cancelled",
    "pim activation request expired": "Activation not answered",
    "update member in pim approved by admin (extend/renew)": "Extension approved",
    "update member in pim denied by admin (extend/renew)": "Extension refused",
}
_PIM = "ms-pim"  # what PIM is called where it's the one that gave a role
SOON_TAKEN = "Taken away within a day"


def roles(events: Iterable[dict], types: dict[str, str]) -> list[Change]:
    """Admin roles given, taken away and activated: a change for each role."""
    out = []
    for event in events:
        change = ROLES.get(norm(event.get("activityDisplayName")))
        if change is None or as_text(event.get("category")).lower() != "rolemanagement":
            continue
        holders = _targets(event, "user", "serviceprincipal", "group")
        holder = holders[0] if holders else {}
        if c := _change(event, holder, change, types):
            c.what = as_text(adminactivity.normalise(event)["detail"]) or _role(event) or NOT_KNOWN
            out.append(c)
    out = one_grant(out)
    taken = defaultdict(list)
    for c in out:
        if c.change == TAKEN and not c.failed:
            taken[c.who, c.what].append(c.at)
    for c in out:
        if c.change == GIVEN and not c.failed:
            if any(timedelta() < at - c.at <= timedelta(days=1) for at in taken[c.who, c.what]):
                c.notes.append(SOON_TAKEN)
    return newest(out)


def _role(event: dict) -> str:
    return next((n for t in _targets(event, "role") if (n := as_text(t.get("displayName")))), "")


def one_grant(changes: list[Change]) -> list[Change]:
    """Leaves out the second record of a role given or taken away. PIM writes its own, and then the directory writes one
    for what PIM did there. For a role given outside PIM it's the other way round: PIM notices, up to a day later."""
    by_who: dict[tuple, list[Change]] = defaultdict(list)
    for c in changes:
        if not c.failed:
            by_who[c.who, c.what].append(c)
    out = []
    for c in changes:
        beside = by_who[c.who, c.what] if not c.failed else ()
        if c.by.lower() == _PIM and "pim" not in c.activity:
            if any("pim" in o.activity and abs(o.at - c.at) <= SAME_ACTION for o in beside):
                continue
        if c.activity == _OUTSIDE and not c.failed:
            first = [
                o
                for o in beside
                if o.change == GIVEN and o.activity != _OUTSIDE and -SAME_ACTION <= c.at - o.at <= timedelta(days=1)
            ]
            if first:
                max(first, key=lambda o: o.at).notes.append(OUTSIDE)
                continue
            c.notes.append(OUTSIDE)
        out.append(c)
    return out
