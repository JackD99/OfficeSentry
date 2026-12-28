"""What's different between two people at one client, or about one person since an earlier day: "it works for them but
not for me", "set them up like Florence" and "it worked last week".

It compares what the two people's pages (``profile/``) already show whoever opens them, from the same stored
snapshots: groups, licences and what they include, admin roles, how they sign in, which policies apply, the mailbox
and the mailboxes they can open. The rest follows the reports it's from (``Reader``): job title and department only
for someone who opens All users, and an earlier day only for someone who opens the report that shows it as it was
then. What they can't open is left out before anything is compared or counted, and nothing says that it was.

"No" means it was read and isn't there. What wasn't read, on either side, is never a difference: it's listed under
``Comparison.unread``. A difference isn't advice either, so nothing here says that anything is missing.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from functools import cached_property

from .. import authmethods, capabilities, coverage, usage
from ..checks.groups import other_groups
from ..licences import assignment_error, assignments, base_plan, sku_name
from ..mailflow import inbox_rule_risk, mailbox_forwarding, tenant_domains
from ..snapshot import TenantSnapshot
from ..text import day as day_text
from ..text import fold, listed, plural, verb
from .admin_units import scoped_assignments
from .data_reports import COMPLIANCE, Opens, _describe_actions, _describe_conditions, _type
from .identity_reports import Enforcement, Registration
from .mail_reports import _Directory, _grants
from .profile.base import Person
from .profile.groups import GROUP_KINDS
from .profile.mailbox import PROTOCOLS
from .profile.page import find_user

NO = "No"
NOT_READ = "Not read"
UNREAD_SHOWN = 6  # things that couldn't be compared, named in one line
# Said on every comparison, whoever opens it, so it can't tell them that something was left out.
SCOPE = "This covers what you can open for this client."
NEVER = [
    "groups they're only in through another group, unless Conditional Access uses it",
    "files and SharePoint sites shared with one person",
]
NEVER_FOR_TWO = "inbox rules, which are on each person's own page"
NEVER_LAST = "any part of a licence that's switched off for one person"
# Labels that keep their capital in the middle of a sentence.
NAMES = ("ActiveSync", "Authenticator", "Conditional Access", "Office", "SharePoint", "Intune", "Microsoft")


# -- One side ---------------------------------------------------------------------------------------------------


@dataclass
class Item:
    """One thing on one side. ``value`` None: it wasn't read."""

    label: str
    value: str | None
    sub: str = ""
    quiet: bool = False  # only worth saying when it differs


@dataclass
class Reading:
    """What one side has in one area."""

    items: dict[str, Item] = field(default_factory=dict)  # in the order to show them
    # What to say for something only the other side has: "No", None when it isn't known, "" to leave the row out.
    without: Callable[[str], str | None] = lambda key: NO
    unread: str = ""  # why there's nothing to compare: the area wasn't read


class Side:
    """One person as the data stood on one day."""

    def __init__(self, snap: TenantSnapshot, user: dict, now: datetime, reader: Reader):
        self.snap, self.reader = snap, reader
        self.person = Person(snap, user, now)
        self.user = self.person.user
        self.id = self.person.id
        self.name = self.user.get("displayName") or self.person.label
        self.type = "Guest" if self.person.guest else "Member"

    @cached_property
    def skus(self) -> dict[str, dict]:
        rows = self.snap.objects("tenant_profile", "subscribed_sku") or []
        return {s["skuId"]: s for s in rows if isinstance(s.get("skuId"), str)}

    @cached_property
    def enforcement(self) -> Enforcement:
        return Enforcement(self.snap)

    @cached_property
    def policies(self) -> dict[str, tuple[dict, str | None]]:
        """Each policy that's on: "Applies", "Left out", "Doesn't apply", or None when it depends on a group or role
        that wasn't read. The person page counts such a person as not covered, so that no gap is hidden; here that
        would read as a difference."""
        enf = self.enforcement
        if enf.directory is None:
            return {}
        out = {}
        for p in enf.policies or []:
            if p.get("state") != "enabled":
                continue
            cov = coverage.coverage_for(self.id, self.person.label, self.type, [p], enf.directory)
            said: str | None = "Applies" if cov.policies else "Left out" if cov.excluded_from else "Doesn't apply"
            users = (p.get("conditions") or {}).get("users") or {}
            named = [g for side in ("include", "exclude") for g in users.get(f"{side}Groups") or []]
            by_role = users.get("includeRoles") or users.get("excludeRoles")
            if any((enf.directory.groups.get(g) or {}).get("members") is None for g in named) or (
                by_role and not self.snap.has("admin_roles")
            ):
                said = None
            out[str(p.get("_id") or p.get("id") or coverage.policy_name(p))] = (p, said)
        return out

    @cached_property
    def mail(self) -> _Directory:
        return _Directory(self.snap.objects("mailboxes", "mailbox") or [], self.snap.objects("users", "user") or [])

    @cached_property
    def box(self) -> dict | None:
        keys = [self.id, *sorted(self.person.keys)]
        return next((b for k in keys if (b := self.mail.mailbox(k)) is not None), None)

    def checked(self, collector: str, kind: str, mailbox_id: str) -> bool:
        """Whether a mailbox was among those asked about one at a time (``collectors/mailbox_window.py``)."""
        rows = self.snap.objects(collector, f"{kind}_coverage")
        if not rows:  # a run from before that was kept
            return True
        return mailbox_id in (rows[0].get("checkedAt") or {})


class Reader:
    """What whoever is reading may see of each side."""

    def __init__(self, opens: Opens, past: bool):
        self.opens, self.past = opens, past

    def day(self, *reports: str) -> bool:
        """What a person's page shows today it shows to whoever opens it. How that was on an earlier day is only in
        these reports, opened as they were then."""
        return not self.past or all(self.opens(key) for key in reports)


@dataclass(frozen=True)
class Area:
    key: str
    title: str
    collectors: tuple[str, ...]  # the sources it can't do without
    reports: tuple[str, ...]  # the reports that show it as it was on an earlier day
    read: Callable[[Side], Reading]
    noun: tuple[str, ...] = ()  # for a list of things: what one is called (and several). (): settings, one by one
    counts: str = ""  # in a list, the value that counts as having it, when it isn't every one but "No"
    only: str = ""  # "two": only between two people. "days": only for one person on two days


AREAS: list[Area] = []


def area(key: str, title: str, collectors: tuple[str, ...], reports: tuple[str, ...], **more):
    def register(fn: Callable[[Side], Reading]) -> Callable[[Side], Reading]:
        AREAS.append(Area(key, title, collectors, reports, fn, **more))
        return fn

    return register


def _yes(value: bool | None) -> str | None:
    return None if value is None else "Yes" if value else NO


def _on(value) -> str:
    return "On" if value else "Off"


# Settings only worth a line when they differ.
QUIET = {"Password expires", "Sign-in name", "Own mailbox", "Hidden from the address book"}


def _settings(pairs: list[tuple[str, str | None]]) -> Reading:
    """Settings everyone has: one that only one side has isn't compared."""
    return Reading({label: Item(label, value, quiet=label in QUIET) for label, value in pairs}, lambda key: "")


# -- The areas, in the order the page shows them ----------------------------------------------------------------


@area("signin", "Signing in", ("users",), ("all-users",))
def _signin(s: Side) -> Reading:
    u = s.user
    pairs: list[tuple[str, str | None]] = [
        ("Sign-in", "Allowed" if s.person.enabled else "Blocked"),
        ("Account type", s.person.kind),
        ("Source", "Synced from on-premises AD" if u.get("onPremisesSyncEnabled") else "Cloud-only"),
        ("Password expires", "Never" if u.get("passwordNeverExpires") else "Follows the organisation's policy"),
    ]
    if s.reader.past:  # these differ between any two people
        pairs += [
            ("Sign-in name", s.person.upn or None),
            ("Password last changed", day_text(u.get("lastPasswordChangeDateTime")).replace("?", "") or None),
        ]
    return _settings(pairs)


@area("mfa", "MFA", ("mfa_registration", "conditional_access"), ("mfa", "conditional-access"))
def _mfa(s: Side) -> Reading:
    reg, enf = Registration(s.snap), s.enforcement
    pairs: list[tuple[str, str | None]] = []
    if s.person.guest:
        pairs.append(("MFA set up", "In their own organisation"))
    else:
        row = reg.get(s.id)
        pairs.append(("MFA set up", _yes(reg.registered(s.id))))
        methods = ", ".join(sorted(authmethods.short_names(row))) if row else None
        pairs.append(("Sign-in methods", methods if methods is None else methods or "None"))
    sources = enf.for_user(s.id, s.person.label, s.type)[0] if enf.known else []
    unsure = enf.unread(s.id) or any(said is None and coverage.requires_mfa(p) for p, said in s.policies.values())
    pairs.append(("Asked for MFA", "Yes" if sources else None if not enf.known or unsure else NO))
    return _settings(pairs)


@area(
    "policies",
    "Conditional Access policies",
    ("conditional_access",),
    ("conditional-access",),
    noun=("Conditional Access policy", "Conditional Access policies"),
    counts="Applies",
)
def _policies(s: Side) -> Reading:
    if s.enforcement.directory is None:
        return Reading(unread="not read")
    found = sorted(s.policies.items(), key=lambda kv: fold(coverage.policy_name(kv[1][0])))
    return Reading(
        {key: Item(coverage.policy_name(p), said) for key, (p, said) in found if said != "Doesn't apply"},
        lambda key: "Doesn't apply",
    )


@area(
    "groups",
    "Teams and groups",
    ("groups",),
    ("groups", "group-membership"),
    noun=("team or group", "teams and groups"),
)
def _groups(s: Side) -> Reading:
    groups = {g["_id"]: g for g in s.snap.objects("groups", "group") or []}
    # Group nesting has who is in security groups and distribution lists.
    for g in other_groups(s.snap) or []:
        if g["_id"] in groups and g.get("examined"):
            members = {k: g.get(k) for k in ("examined", "memberIds", "memberIdsComplete")}
            groups[g["_id"]] = {**groups[g["_id"]], **members}
    # A group used by Conditional Access is read with everyone in it, through other groups too.
    policy_groups = s.snap.objects("conditional_access", "ca_group") if s.reader.day("conditional-access") else None
    through = {g["_id"]: g.get("members") for g in policy_groups or []}

    def role(gid: str) -> str | None:
        g = groups.get(gid)
        if g is None:
            return NO  # the client has no such group (or didn't yet)
        if any(s.person.named(o.get("upn")) for o in g.get("owners") or []):
            return "Owner"
        read_members = bool(g.get("examined")) and isinstance(g.get("memberIds"), list)
        if s.id in (g.get("memberIds") or []):
            return "Member"
        if any(s.person.named(x) for x in g.get("guests") or []):
            return "Guest member"
        everyone = through.get(gid)
        if everyone is not None:
            if s.id not in everyone:
                return NO
            if read_members and g.get("memberIdsComplete") is not False:
                return "Member through another group"
            return "Member, directly or through another group"
        return NO if read_members and g.get("memberIdsComplete") is not False else None

    held = {gid: r for gid in groups if (r := role(gid)) not in (NO, None)}
    order = sorted(held, key=lambda gid: (not groups[gid].get("isTeam"), fold(groups[gid].get("displayName") or "")))
    kind = {gid: "Team" if g.get("isTeam") else GROUP_KINDS.get(g.get("kind"), "Group") for gid, g in groups.items()}
    return Reading(
        {gid: Item(groups[gid].get("displayName") or "Unnamed group", held[gid], kind[gid]) for gid in order}, role
    )


# What a licence includes that people ring about: the words, a capability (``capabilities``), and a service plan.
# Microsoft's names for plans: learn.microsoft.com/entra/identity/users/licensing-service-plan-reference
OFFICE = "Office apps on a computer"
INCLUDED: tuple[tuple[str, str, re.Pattern | None], ...] = (
    (OFFICE, "", re.compile(r"OFFICE_BUSINESS$|OFFICESUBSCRIPTION(_GOV)?$")),
    ("A mailbox", "exchange", None),
    ("SharePoint and OneDrive", "sharepoint", None),
    ("Teams", "", re.compile(r"TEAMS1$|TEAMS_(GOV|AR_DOD|AR_GCCHIGH)$")),
    ("Teams phone system", "", re.compile(r"MCOEV")),
    ("Intune", "intune", None),
    ("Microsoft 365 Copilot", "", re.compile(re.escape(usage.COPILOT_PLAN) + "$")),
)


def _includes(sku: dict, capability: str, plan: re.Pattern | None) -> bool | None:
    """Whether a licence includes something. None when Microsoft didn't say what's in it."""
    if not capabilities.working_sku(sku):
        return False
    if plan is INCLUDED[0][2] and base_plan(sku.get("skuPartNumber")) in usage.WITHOUT_DESKTOP:
        return True
    if not isinstance(sku.get("servicePlans"), list):
        return None
    if capability:
        return capability in capabilities.plans_of(sku)
    return any(plan.match(name) for name in usage.plan_names(sku))


@area("licences", "Licences", ("users", "tenant_profile"), ("all-users",), noun=("licence",))
def _licences(s: Side) -> Reading:
    items: dict[str, Item] = {}
    held = [sid for sid in dict.fromkeys(s.user.get("skuIds") or []) if isinstance(sid, str)]
    # All users has who held what. What was wrong with a licence, or with what it's from, is in Subscriptions.
    wrong = s.reader.day("subscriptions")
    skus = s.skus if wrong else {sid: {**sku, "capabilityStatus": "Enabled"} for sid, sku in s.skus.items()}
    for sid, a in (assignments(s.user) or {}).items() if wrong else ():
        if a.errors and not a.active:
            items[sid] = Item("", f"Not assigned: {_small(assignment_error(a.errors[0].code)[0])}")
        elif a.errors:
            items[sid] = Item("", f"Partly working: {_small(assignment_error(a.errors[0].code)[0])}")
    for sid in held:
        if sid not in items:
            off = (skus.get(sid) or {}).get("capabilityStatus") in ("Suspended", "LockedOut")
            items[sid] = Item("", "Yes, but its subscription is suspended" if off else "Yes")
    for sid, item in items.items():
        part = (s.skus.get(sid) or {}).get("skuPartNumber")
        item.label = sku_name(part) if part else "Unknown licence"
    items = dict(sorted(items.items(), key=lambda kv: fold(kv[1].label)))
    for words, capability, plan in INCLUDED:
        found = [_includes(skus[sid], capability, plan) if sid in skus else None for sid in held]
        value = "Included" if True in found else None if None in found else "Not included"
        items[f"includes:{words}"] = Item(words, value, quiet=True)
    return Reading(items)


@area("roles", "Admin roles", ("admin_roles",), ("admins",), noun=("admin role",))
def _roles(s: Side) -> Reading:
    items: dict[str, Item] = {}
    rows = [r for r in s.snap.objects("admin_roles", "role_assignment") or [] if r.get("principalId") == s.id]
    for r in sorted(rows, key=lambda r: (not r.get("privileged"), fold(r.get("roleName") or ""))):
        scope = r.get("directoryScopeId")
        whole = scope in (None, "/")
        key = f"{r.get('roleDefinitionId') or r.get('roleName')}|{'/' if whole else scope}"
        value = "Active" if r.get("assignment") == "active" else "Eligible (PIM)"
        if key not in items or value == "Active":  # held both ways: it's active
            items[key] = Item(r.get("roleName") or "Unknown role", value, "" if whole else "Limited scope")
    return Reading(items)


@area(
    "units",
    "Administrative units",
    ("admin_units", "admin_roles"),
    ("admin-units",),
    noun=("administrative unit",),
)
def _units(s: Side) -> Reading:
    rows = s.snap.objects("admin_units", "admin_unit") or []
    status = (s.snap.objects("admin_units", "admin_unit_status") or [None])[0]
    if status and status.get("available") is False:
        return Reading(unread="not read")
    units = {u["_id"]: u for u in rows if isinstance(u.get("_id"), str)}
    scoped = scoped_assignments(s.snap) or {}

    def link(uid: str) -> str | None:
        unit = units.get(uid)
        if unit is None:
            return NO
        roles = sorted({r.get("roleName") or "Unknown role" for r in scoped.get(uid, []) if r["principalId"] == s.id})
        if roles:
            return f"Administers as {', '.join(roles)}"
        members = unit.get("userIds")
        if s.id in (members or []):
            return "Member"
        # The ids kept are only the first few thousand of a very big unit.
        whole = isinstance(members, list) and unit.get("membersComplete") is not False
        return NO if whole and (unit.get("userCount") or 0) <= len(members) else None

    held = {uid: v for uid in units if (v := link(uid)) not in (NO, None)}
    order = sorted(held, key=lambda uid: fold(units[uid].get("displayName") or ""))
    return Reading({uid: Item(units[uid].get("displayName") or "Unnamed unit", held[uid]) for uid in order}, link)


def _no_exchange(s: Side) -> bool:
    status = s.snap.objects("mailboxes", "exchange_status")
    return bool(status and not status[0].get("available"))


@area("mailbox", "Mailbox", ("mailboxes",), ("mailboxes", "legacy-auth"))
def _mailbox(s: Side) -> Reading:
    if _no_exchange(s):
        return Reading(unread="this client has no Exchange Online")
    box = s.box
    if box is None:
        return _settings([("Own mailbox", NO)])
    pairs: list[tuple[str, str | None]] = [
        ("Own mailbox", "Yes"),
        ("Mailbox type", _type(box.get("RecipientTypeDetails"))),
        ("Archive", _on(box.get("ArchiveStatus") not in (None, "", "None"))),
        ("Litigation hold", _on(box.get("LitigationHoldEnabled"))),
        ("Forwarding", _forwarding(box)),
        ("Hidden from the address book", _yes(bool(box.get("HiddenFromAddressListsEnabled")))),
    ]
    cas = {c["_id"]: c for c in s.snap.objects("mailboxes", "cas_mailbox") or []}.get(box["_id"]) or {}
    for key, name in PROTOCOLS:
        pairs.append((name, None if not isinstance(cas.get(key), bool) else "Allowed" if cas[key] else "Off"))
    # Blank follows the organisation's setting, for everyone alike.
    smtp = cas.get("SmtpClientAuthenticationDisabled")
    said = {False: "Allowed", True: "Off"}.get(smtp, "Follows the organisation's setting") if cas else None
    return _settings([*pairs, ("SMTP AUTH", said)])


def _forwarding(box: dict) -> str:
    target = mailbox_forwarding(box)
    if not target:
        return "None"
    return f"To {target}" + ("" if box.get("DeliverToMailboxAndForward") else ", no copy kept")


@area(
    "access",
    "Mailboxes they can open or send from",
    ("mailboxes",),
    ("mailbox-permissions",),
    noun=("other mailbox", "other mailboxes"),
)
def _access(s: Side) -> Reading:
    if _no_exchange(s):
        return Reading(unread="this client has no Exchange Online")
    own = s.box["_id"] if s.box is not None else None
    held: dict[str, tuple[str, list[str]]] = {}
    for box, label, person, user, right in _grants(s.snap, s.mail):
        if (user or {}).get("_id") != s.id and not (user is None and s.person.named(person)):
            continue
        key = box["_id"] if box is not None else label.lower()
        if key != own:
            rights = held.setdefault(key, ((box or {}).get("DisplayName") or label, []))[1]
            if right not in rights:
                rights.append(right)

    def without(key: str) -> str | None:
        if key == own:
            return "Their own"
        box = s.mail.boxes.get(key.lower())
        return NO if box is None or s.checked("mailboxes", "mailbox_permission", box["_id"]) else None

    order = sorted(held, key=lambda key: fold(held[key][0]))
    return Reading({key: Item(held[key][0], ", ".join(held[key][1])) for key in order}, without)


@area("rules", "Inbox rules", ("inbox_rules",), ("inbox-rules",), noun=("inbox rule",), only="days")
def _rules(s: Side) -> Reading:
    domains = tenant_domains(s.snap) or set()
    items = {}
    rows = s.snap.objects("inbox_rules", "inbox_rule") or []
    for r in sorted(rows, key=lambda r: r.get("sequence") or 0):
        if r.get("mailboxId") != s.id and not s.person.named(r.get("mailbox")):
            continue
        does = f"{_describe_conditions(r)}: {_describe_actions(r)}"
        value = does if r.get("isEnabled", True) else f"Off. {does}"
        risk = inbox_rule_risk(r, domains)
        items[r["_id"]] = Item(r.get("displayName") or "Unnamed rule", value, "; ".join(risk.reasons))
    read = s.checked("inbox_rules", "inbox_rule", s.id)
    return Reading(items, lambda key: NO if read else None)


def _managed(s: Side) -> list[dict] | None:
    status = s.snap.objects("devices", "intune_status") or []
    if not (status and status[0].get("available")):
        return None
    rows = s.snap.objects("devices", "managed_device") or []
    return [d for d in rows if s.person.named(d.get("userPrincipalName"))]


NO_INTUNE = "this client has no Intune, so whose device is whose isn't known"


@area("devices", "Devices", ("devices",), ("devices",), only="two")
def _devices(s: Side) -> Reading:
    mine = _managed(s)
    if mine is None:
        return Reading(unread=NO_INTUNE)
    if not mine:
        return _settings([("A device in Intune", NO)])
    ok = any(d.get("complianceState") == "compliant" for d in mine)
    return _settings([("A device in Intune", "Yes"), ("A device that's compliant", _yes(ok))])


@area("their_devices", "Devices", ("devices",), ("devices",), noun=("device",), only="days")
def _their_devices(s: Side) -> Reading:
    mine = _managed(s)
    if mine is None:
        return Reading(unread=NO_INTUNE)
    state = {d["_id"]: COMPLIANCE.get(d.get("complianceState"), d.get("complianceState")) for d in mine}
    order = sorted(mine, key=lambda d: fold(d.get("deviceName") or ""))
    return Reading({d["_id"]: Item(d.get("deviceName") or "Unnamed device", state[d["_id"]] or None) for d in order})


@area("apps", "Apps they allowed", ("app_consents",), ("apps",), noun=("app they allowed", "apps they allowed"))
def _apps(s: Side) -> Reading:
    names = {a["_id"]: a.get("displayName") for a in s.snap.objects("app_consents", "service_principal") or []}
    scopes: dict[str, set[str]] = {}
    for g in s.snap.objects("app_consents", "delegated_grant") or []:
        if g.get("consentType") == "Principal" and g.get("principalId") == s.id:
            scopes.setdefault(g.get("clientId") or "?", set()).update(x for x in g.get("scopes") or [] if x)
    order = sorted(scopes, key=lambda app: fold(names.get(app) or "Unknown app"))
    return Reading(
        {app: Item(names.get(app) or "Unknown app", ", ".join(sorted(scopes[app])) or "Yes") for app in order}
    )


@area("job", "Job", ("user_details",), ("all-users",))
def _job(s: Side) -> Reading:
    details = _details(s)
    if details is None:
        return Reading(unread="not read")
    return _settings([("Job title", _text(details, "jobTitle")), ("Department", _text(details, "department"))])


def _details(s: Side) -> dict | None:
    rows = s.snap.objects("user_details", "person") or []
    return next((d for d in rows if d.get("_id") == s.id), None)


def _text(details: dict, key: str) -> str:
    value = details.get(key)
    return value if isinstance(value, str) and value else "Not set"


# -- The two sides together -------------------------------------------------------------------------------------


@dataclass
class Row:
    label: str
    sub: str
    a: str
    b: str


@dataclass
class Group:
    key: str
    title: str
    rows: list[Row] = field(default_factory=list)


@dataclass
class Comparison:
    a: Side
    b: Side
    since: date | None  # one person: the earlier day, which is ``a``
    groups: list[Group] = field(default_factory=list)  # what's different, by area
    same: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)  # what couldn't be compared, and why
    said: list[str] = field(default_factory=list)  # the answer, in a sentence or two
    compared: int = 0  # areas

    @property
    def total(self) -> int:
        return sum(len(g.rows) for g in self.groups)

    @property
    def columns(self) -> tuple[str, str]:
        return (_date(self.since), "Now") if self.since else (self.a.name, self.b.name)

    @property
    def title(self) -> str:
        if self.since:
            return f"What's different about {self.b.name} since {_date(self.since)}"
        return f"What's different between {self.a.name} and {self.b.name}"

    @property
    def same_line(self) -> str:
        what = "The same as then" if self.since else "The same for both"
        return f"{what}: {', '.join(self.same)}." if self.same else ""

    @property
    def always(self) -> str:
        what = [*NEVER, *([] if self.since else [NEVER_FOR_TWO]), NEVER_LAST]
        return f"Never compared: {'; '.join(what)}."

    def as_text(self) -> str:
        """For a ticket or a message."""
        first, second = self.columns
        lines = [self.title, *self.said]
        for g in self.groups:
            lines += ["", g.title, *(f"- {r.label}: {first}: {r.a}. {second}: {r.b}." for r in g.rows)]
        lines += ["", *(x for x in (self.same_line,) if x)]
        lines += [f"Couldn't be compared: {x}." for x in self.unread]
        return "\n".join([*lines, self.always]).strip()


def _date(d: date) -> str:
    return day_text(d.isoformat())


def _small(text: str) -> str:
    """Words from the start of a label, for the middle of a sentence: "Sign-in" is "sign-in", "MFA" stays."""
    return text if len(text) < 2 or text[1].isupper() or text.startswith(NAMES) else text[0].lower() + text[1:]


def two_people(conn, tenant, first: str, second: str, opens: Opens, now: datetime | None = None) -> Comparison | None:
    """Two people at one client, or None when either isn't in its latest list of accounts."""
    now = now or datetime.now(UTC)
    snap = TenantSnapshot(conn, tenant)
    users = [find_user(snap, uid) for uid in (first, second)]
    if None in users:
        return None
    reader = Reader(opens, past=False)
    a, b = (Side(snap, u, now, reader) for u in users)
    return _compare(Comparison(a, b, None), reader)


def one_person(
    conn, tenant, user_id: str, day: date, as_of: datetime, opens: Opens, now: datetime | None = None
) -> Comparison | None:
    """One person on an earlier day and now, or None when they weren't in the list of accounts then. Both days are read
    as What changed reads them (``whole``), so what one night only read in part doesn't look like a change."""
    now = now or datetime.now(UTC)
    then, latest = TenantSnapshot(conn, tenant, as_of=as_of, whole=True), TenantSnapshot(conn, tenant, whole=True)
    then.beside = latest
    before, after = find_user(then, user_id), find_user(latest, user_id)
    if before is None or after is None:
        return None
    reader = Reader(opens, past=True)
    return _compare(Comparison(Side(then, before, now, reader), Side(latest, after, now, reader), day), reader)


def _why_not(c: Comparison, entry: Area) -> str:
    """Why an area can't be compared, or ""."""
    for source in entry.collectors:
        if not c.b.snap.has(source):
            return "not read yet"
        if not c.a.snap.has(source):
            return f"not read by {_date(c.since)}" if c.since else "not read yet"
        same_run = c.since and c.a.snap.runs[source]["id"] == c.b.snap.runs[source]["id"]
        if same_run and source not in c.b.snap.day_reads:  # read by day, it still has the night's run
            return f"not read again since {_date(c.since)}"
    return ""


def _compare(c: Comparison, reader: Reader) -> Comparison:
    for entry in AREAS:
        if entry.only and entry.only != ("days" if c.since else "two"):
            continue
        # Job title and department aren't on a person's page, so they need their report on any day.
        if not reader.day(*entry.reports) or (entry.key == "job" and not reader.opens("all-users")):
            continue
        why = _why_not(c, entry)
        a, b = Reading(), Reading()
        if not why:
            try:
                a, b = entry.read(c.a), entry.read(c.b)
            except Exception:  # odd data in one area: the others are still compared
                logging.getLogger(__name__).exception("Comparing %s of two people failed", entry.key)
                why = "couldn't be worked out"
        if why := why or a.unread or b.unread:
            c.unread.append(f"{_small(entry.title)} ({why})")
            continue
        c.compared += 1
        _together(c, entry, a, b)
    c.said = _answer(c, reader)
    return c


def _together(c: Comparison, entry: Area, a: Reading, b: Reading) -> None:
    group = Group(entry.key, entry.title)
    alike, unread = [], []
    keys = list(dict.fromkeys([*b.items, *a.items] if c.since else [*a.items, *b.items]))
    if entry.noun:  # what licences include comes after the licences of both
        keys.sort(key=lambda key: (a.items.get(key) or b.items[key]).quiet)
    for key in keys:
        one, other = a.items.get(key), b.items.get(key)
        item = replace(other or one)
        if item.label.startswith("Unknown") and one is not None:  # named on the other day only
            item.label = one.label
        va, vb = one.value if one else a.without(key), other.value if other else b.without(key)
        if "" in (va, vb):
            continue
        if va is None or vb is None:
            if not (item.quiet and va == vb):
                unread.append((item.label, va is None, vb is None))
        elif va != vb:
            group.rows.append(Row(item.label, item.sub, va, vb))
        elif not item.quiet and (not entry.counts or va == entry.counts):
            alike.append((item.label, va))
    if group.rows:
        c.groups.append(group)
    c.unread += _not_read(c, entry, unread)
    if not entry.noun:
        c.same += [f"{_small(label)} ({value if entry.key == 'job' else _small(value)})" for label, value in alike]
    elif alike:
        c.same.append(plural(len(alike), *entry.noun))
    elif not group.rows and not unread:
        c.same.append(f"{_small(entry.title)} (none)")


def _not_read(c: Comparison, entry: Area, unread: list[tuple[str, bool, bool]]) -> list[str]:
    """Things one side or both couldn't be read for, in one line for each side."""
    out = []
    first, second = (f"on {_date(c.since)}", "now") if c.since else (f"for {_short(c)[0]}", f"for {_short(c)[1]}")
    for (one, other), whose in (((True, False), first), ((False, True), second), ((True, True), "")):
        names = [_small(label) if not entry.noun else label for label, x, y in unread if (x, y) == (one, other)]
        if names:
            why = f"not read {whose}".strip()
            out.append(f"{listed(names, UNREAD_SHOWN)} ({why})")
    return out


def _short(c: Comparison) -> tuple[str, str]:
    """First names, where both are people's and tell the two apart. "Meeting Room 1" and "Accounts" stay whole."""
    whole = (c.a.name, c.b.name)
    people = all(
        len(s.name.split()) == 2
        and not set(s.name) & set(",@.")
        and (s.box or {}).get("RecipientTypeDetails") == "UserMailbox"
        for s in (c.a, c.b)
    )
    first = (whole[0].split()[0], whole[1].split()[0]) if people else whole
    return whole if fold(first[0]) == fold(first[1]) else first


def _answer(c: Comparison, reader: Reader) -> list[str]:
    rows = {g.key: g.rows for g in c.groups}
    if not c.compared:
        return ["There's nothing to compare yet."]
    if c.since:
        if not c.total:
            return ["Nothing that was compared is different."]
        where = listed([_small(g.title) for g in c.groups], 4)
        return [f"{plural(c.total, 'thing')} {verb(c.total, 'is', 'are')} different: {where}."]
    if not c.total:
        return ["Nothing that was compared is different."]
    out = []
    a, b = _short(c)
    blocked = [who for who, s in ((a, c.a), (b, c.b)) if not s.person.enabled]
    if len(blocked) == 1 and "signin" in rows:
        out.append(f"{blocked[0]}'s sign-in is blocked.")
    elif reader.opens("all-users") and (title := _shared_title(c)):
        out.append(f"Both have the job title {title}.")
    lead = len(out)
    groups = rows.get("groups", [])
    only = [
        (n, who, other)
        for n, who, other in ((sum(r.a == NO for r in groups), b, a), (sum(r.b == NO for r in groups), a, b))
        if n
    ]
    if only:
        n, who, other = only[0]
        text = f"{who} is in {plural(n, 'team or group', 'teams and groups')} that {other} isn't in"
        out.append(text + (f", and {other} is in {only[1][0]} that {who} isn't in." if len(only) == 2 else "."))
    office = next((r for r in rows.get("licences", []) if r.label == OFFICE), None)
    if office and "Not included" in (office.a, office.b):
        who, side = (a, c.a) if office.a == "Not included" else (b, c.b)
        without = f"'s licence doesn't include {OFFICE}." if side.user.get("skuIds") else " has no licence."
        out.append(who + without)
    if len(out) == lead:
        where = listed([_small(g.title) for g in c.groups], 4)
        out.append(f"{plural(c.total, 'thing')} {verb(c.total, 'is', 'are')} different: {where}.")
    return out


def _shared_title(c: Comparison) -> str:
    titles = [(_details(s) or {}).get("jobTitle") for s in (c.a, c.b)]
    return titles[0] if isinstance(titles[0], str) and titles[0] == titles[1] else ""


# -- Who to compare with ----------------------------------------------------------------------------------------


@dataclass
class Choice:
    id: str
    name: str
    upn: str
    job: str  # "" for somebody who can't open All users
    alike: bool  # the same job title as the person being compared


def choices(conn, tenant, user_id: str, opens: Opens) -> tuple[dict, list[Choice]] | None:
    """The person, and everyone else at the client, those with the same job title first. None when they aren't in the
    latest list of accounts."""
    snap = TenantSnapshot(conn, tenant)
    user = find_user(snap, user_id)
    if user is None:
        return None
    jobs = {}
    if opens("all-users"):
        rows = snap.objects("user_details", "person") or []
        jobs = {d["_id"]: d["jobTitle"] for d in rows if isinstance(d.get("jobTitle"), str) and d["jobTitle"]}
    mine = jobs.get(user_id)
    out = []
    for u in snap.objects("users", "user") or []:
        if u["_id"] != user_id:
            upn = u.get("userPrincipalName") or ""
            job = jobs.get(u["_id"], "")
            out.append(Choice(u["_id"], u.get("displayName") or upn or u["_id"], upn, job, bool(mine and job == mine)))
    out.sort(key=lambda x: (not x.alike, fold(x.name)))
    return user, out
