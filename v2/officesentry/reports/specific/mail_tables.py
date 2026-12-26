"""Rows for the email reports that no detail report has, because each needs more than one of them: whose mailbox it is,
what that person holds, and what they can reach.

Everything that can't be told says so ("Not known"), and a column whose source was never read is marked ``unread``, so
an entry that filters on it says it can't tell rather than "None found".
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ... import mailprotection as mp
from ...authmethods import mfa_set_up
from ...collectors.email_threats import KEEP_DAYS as THREAT_DAYS
from ...collectors.exchange import SYSTEM_MAILBOX_TYPES
from ...collectors.quarantine import KEEP_DAYS, KIND_NAMES, THREATS
from ...devices import iso_day, parse_ts
from ...hybrid import privileged_principals
from ...licences import last_sign_in, never_signed_in
from ...mailflow import inbox_rule_risk, is_external, is_personal_address, mailbox_forwarding, tenant_domains
from ...outsiders import signs_in_elsewhere
from ...phishing import people as tested_people
from ...phishing import status as tests_status
from ...snapshot import TenantSnapshot
from ...values import as_text
from ..all_users import NO_DEPARTMENT
from ..auto_replies import _sending
from ..auto_replies import state as reply_state
from ..data_reports import DataReport, Section, _describe_actions, _describe_conditions, _type, seen_on
from ..distribution_lists import MEMBER_TYPES, _Owners
from ..email_threats import CLICKED, OUTCOMES, _threat_days, email_threats
from ..email_threats import NOT_COLLECTED as NO_THREATS
from ..mail_reports import NOT_COLLECTED, _Directory, _no_exchange, _size
from ..mobile_devices import APPS, _device
from ..mobile_devices import NOT_COLLECTED as NO_PHONES
from ..quarantine import _people, quarantine
from ..registry import source
from ..set_aside import NoLicence

NOT_KNOWN = "Not known"
BLOCKED = "Sign-in blocked"
NO_EXCHANGE = NoLicence("This tenant has no Exchange Online licence.")
BOTH = ("reports.email", "reports.identity")
KINDS = {"SchedulingMailbox": "Booking page"}  # what Microsoft calls the mailbox behind one


def _kind(value) -> str:
    return KINDS.get(as_text(value)) or _type(value)


def _ready(snap: TenantSnapshot, out: DataReport, collector: str, kind: str, words: str) -> list[dict] | None:
    """What a source is made of, or None after saying why there's nothing to show."""
    rows = snap.objects(collector, kind)
    if rows is None:
        out.unavailable = words
    elif _no_exchange(snap):
        out.unavailable = NO_EXCHANGE
    else:
        return rows
    return None


def _asked(snap: TenantSnapshot, collector: str, kind: str):
    """Whether a mailbox was among those asked about one at a time (``collectors/mailbox_window.py``)."""
    if snap.objects(collector, kind) is None:
        return lambda mailbox_id: False
    rows = snap.objects(collector, f"{kind}_coverage")
    if not rows:  # a run from before that was kept
        return lambda mailbox_id: True
    read = rows[0].get("checkedAt") or {}
    return lambda mailbox_id: mailbox_id in read


class _Known:
    """The accounts behind mailboxes and addresses, and what's known about each."""

    def __init__(self, snap: TenantSnapshot):
        self.snap = snap
        found = snap.objects("mailboxes", "mailbox") or []
        self.boxes = [m for m in found if m.get("RecipientTypeDetails") not in SYSTEM_MAILBOX_TYPES]
        users = snap.objects("users", "user") or []
        self.users = {u["_id"]: u for u in users}
        self.names = _Directory(found, users)
        self.domains = tenant_domains(snap)
        people = snap.objects("user_details", "person")
        self.departments = None if people is None else {p["_id"]: as_text(p.get("department")) for p in people}
        rows = snap.objects("mfa_registration", "mfa_registration")
        self.registered = {r["_id"]: r for r in rows or []}
        self.sure_of_admins = privileged_principals(snap) is not None
        self.roles: dict[str, list[str]] = {}
        held = [
            r
            for r in snap.objects("admin_roles", "role_assignment") or []
            if r.get("privileged") and r.get("principalType") == "user"
        ]
        for r in sorted(held, key=lambda r: r.get("assignment") == "eligible"):  # held both ways: it's active
            name = as_text(r.get("roleName")) or "Unknown role"
            into = self.roles.setdefault(as_text(r.get("principalId")), [])
            if name not in into:
                into.append(f"{name} (eligible)" if r.get("assignment") == "eligible" else name)

    def of(self, box: dict | None) -> dict | None:
        return self.users.get(as_text((box or {}).get("ExternalDirectoryObjectId")))

    def account(self, user: dict | None) -> str:
        if user is None:
            return "Not found in the directory" if self.users else NOT_KNOWN
        return "Active" if user.get("accountEnabled") else BLOCKED

    def admin(self, user: dict | None) -> str:
        if user and user["_id"] in self.roles:
            return "Yes"
        return "No" if self.sure_of_admins else NOT_KNOWN

    def admin_roles(self, user: dict | None) -> list[str] | str:
        return self.roles.get(user["_id"], "") if user else ""

    def mfa(self, user: dict | None) -> str:
        ready = mfa_set_up(self.registered.get(user["_id"])) if user else None
        return NOT_KNOWN if ready is None else "Yes" if ready else "No"

    def department(self, user: dict | None) -> str:
        return (self.departments or {}).get(user["_id"], "") if user else ""

    def last_sign_in(self, user: dict | None) -> str:
        if not user or not user.get("signInActivityAvailable"):
            return ""
        last = last_sign_in(user)
        return last.date().isoformat() if last else never_signed_in(user)

    def outside(self, address: str) -> bool | None:
        return is_external(address, self.domains) if self.domains else None

    def mark(self, table: Section, columns: dict[str, tuple[str, ...]]) -> None:
        """Say which columns nothing could fill, by the collector they come from."""
        table.unread = tuple(c for key, names in columns.items() if not self.snap.has(key) for c in names)


ADMIN = {"admin_roles": ("Admin", "Admin roles")}
MFA = {"mfa_registration": ("MFA",)}

# -- Who can get into what -----------------------------------------------------------------------

OPEN, SEND_AS, ON_BEHALF = "Full access", "Send as", "Send on behalf"
# What Exchange can also give on a mailbox, besides opening it.
ODD_RIGHTS = {
    "ChangeOwner": "Change who owns it",
    "ChangePermission": "Change who has access",
    "DeleteItem": "Delete the mailbox",
    "ExternalAccount": "Linked to an account in another organisation",
    "ReadPermission": "See who has access",
}
GROUP, PERSON, GUEST, OUTSIDER = "Group", "Person", "Guest", "Outside address"


@dataclass
class _Held:
    """What one person or group holds on one mailbox."""

    label: str
    user: dict | None
    kind: str
    rights: list[str] = field(default_factory=list)
    odd: list[str] = field(default_factory=list)


class _Access:
    """Everything held on each mailbox, by the mailbox's id, and on each distribution list."""

    def __init__(self, known: _Known):
        self.known = known
        snap = known.snap
        self.groups: dict[str, dict] = {}
        self.lists: dict[str, dict] = {}
        for g in snap.objects("groups", "group") or []:
            for name in (g.get("mail"), g.get("displayName"), g.get("_id")):
                if isinstance(name, str) and name:
                    self.groups.setdefault(name.lower(), {"name": g.get("displayName"), "people": g.get("memberCount")})
        for g in snap.objects("distribution_lists", "distribution_list") or []:
            for name in ("PrimarySmtpAddress", "DisplayName", "Name", "Guid", "ExternalDirectoryObjectId"):
                if isinstance(g.get(name), str) and g[name]:
                    self.lists.setdefault(g[name].lower(), g)
        self.by_box: dict[str, dict[str, _Held]] = {}
        self.by_list: dict[str, dict[str, _Held]] = {}
        self.read = _asked(snap, "mailboxes", "mailbox_permission")
        find = known.names.mailbox
        for p in snap.objects("mailboxes", "mailbox_permission") or []:
            box = find(p.get("mailboxId")) or find(p.get("mailbox"))
            given = [as_text(r) for r in p.get("AccessRights") or []]
            if box is None:
                continue
            held = self._held(self.by_box.setdefault(box["_id"], {}), p.get("User"))
            if "FullAccess" in given or not given:
                held.rights.append(OPEN)
            held.odd += [ODD_RIGHTS.get(r, r) for r in given if r != "FullAccess"]
        for p in snap.objects("mailboxes", "send_as") or []:
            name = as_text(p.get("Identity"))
            if (box := find(name)) is not None:
                self._held(self.by_box.setdefault(box["_id"], {}), p.get("Trustee")).rights.append(SEND_AS)
            elif (found := self.lists.get(name.lower())) is not None:
                self._held(self.by_list.setdefault(found["_id"], {}), p.get("Trustee")).rights.append(SEND_AS)
        for m in known.boxes:
            for who in m.get("GrantSendOnBehalfTo") or []:
                self._held(self.by_box.setdefault(m["_id"], {}), who).rights.append(ON_BEHALF)

    def _held(self, on: dict[str, _Held], name) -> _Held:
        label, user = self.known.names.person(name)
        kind = PERSON
        if user is None and (group := self.lists.get(label.lower()) or self.groups.get(label.lower())):
            label, kind = as_text(group.get("DisplayName") or group.get("name")) or label, GROUP
        elif user is None:
            kind = OUTSIDER if self.known.outside(label) else NOT_KNOWN
        elif user.get("userType") == "Guest":
            kind = GUEST
        elif signs_in_elsewhere(user):
            kind = OUTSIDER
        return on.setdefault(label.lower(), _Held(label, user, kind))

    def openers(self, box_id: str) -> list[_Held]:
        return [h for h in self.by_box.get(box_id, {}).values() if OPEN in h.rights]

    def people_in(self, name: str) -> int | str:
        found = self.lists.get(name.lower())
        count = found.get("memberCount") if found else (self.groups.get(name.lower()) or {}).get("people")
        return count if isinstance(count, int) else NOT_KNOWN


# -- Every mailbox -------------------------------------------------------------------------------

WAYS = {
    "OWAEnabled": "Outlook on the web",
    "ActiveSyncEnabled": "Phone mail apps",
    "MAPIEnabled": "Outlook on a computer",
    "EwsEnabled": "Apps using EWS",
}
USUAL, SMALLER, LARGER = "The usual", "Smaller", "Larger"
ENOUGH = 3  # mailboxes of a type before one limit can be called the usual one


@source(
    "mailbox-list",
    "Every mailbox, with whose it is",
    "Each mailbox beside its account, department, size, access and settings.",
    ("mailboxes", "users", "user_details", "mailbox_usage", "admin_roles", "auto_replies", "inbox_rules", "groups",
     "distribution_lists"),
    needs=BOTH,
)  # fmt: skip
def mailbox_list(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if _ready(snap, out, "mailboxes", "mailbox", NOT_COLLECTED) is None:
        return
    known = _Known(snap)
    access = _Access(known)
    sizes = {s.get("mailboxId"): s for s in snap.objects("mailbox_usage", "mailbox_size") or []}
    ways = {c["_id"]: c for c in snap.objects("mailboxes", "cas_mailbox") or []}
    replies = {as_text(r.get("mailboxId")): r for r in snap.objects("auto_replies", "auto_reply") or []}
    replies_read = _asked(snap, "auto_replies", "auto_reply")
    rules = Counter(as_text(r.get("mailboxId")) for r in snap.objects("inbox_rules", "inbox_rule") or [])
    rules_read = _asked(snap, "inbox_rules", "inbox_rule")
    names = Counter(as_text(m.get("DisplayName")).strip().lower() for m in known.boxes)
    usual = _usual_limits(sizes.values())

    every = Section(
        "Every mailbox",
        [
            "Mailbox",
            "Name",
            "Type",
            "Account",
            "Department",
            "Licensed",
            "Last sign-in",
            "Created",
            "Size",
            "Sign-in name",
            "Address and sign-in name",
            "Address on",
            "Same name as another",
            "Hidden from the address list",
            "Synced from AD",
            "Admin",
            "Admin roles",
            "People who can open it",
            "Of them, still active",
            "Who can open it",
            "Forwards to",
            "Automatic reply",
            "Inbox rules",
            "A way in is off",
            "Switched off",
            "Stops sending at",
            "Limit",
        ],
        empty="No mailboxes.",
        drifts=("Size",),
        needs=("mailboxes", "users"),
    )
    every.optional = tuple(c for c in every.columns if c not in ("Mailbox", "Type", "Account", "Size", "Created"))
    for m in sorted(known.boxes, key=lambda m: as_text(m.get("PrimarySmtpAddress")).lower()):
        user, size = known.of(m), sizes.get(m["_id"]) or {}
        address, sign_in = as_text(m.get("PrimarySmtpAddress")), as_text(m.get("UserPrincipalName"))
        openers = access.openers(m["_id"])
        opened = access.read(m["_id"])
        active = [h for h in openers if h.user and h.user.get("accountEnabled")]
        named = as_text(m.get("DisplayName"))
        reply, limit = replies.get(m["_id"]), size.get("sendQuotaBytes")
        most = usual.get(as_text(m.get("RecipientTypeDetails")))
        hidden = m.get("HiddenFromAddressListsEnabled")
        off = [words for key, words in WAYS.items() if (ways.get(m["_id"]) or {}).get(key) is False]
        every.add(
            [
                address,
                named,
                _kind(m.get("RecipientTypeDetails")),
                known.account(user),
                known.department(user),
                user.get("licensed") if user else "",
                known.last_sign_in(user),
                iso_day(m.get("WhenMailboxCreated")) or NOT_KNOWN,
                _size(size.get("totalBytes")),
                sign_in,
                "" if not sign_in else "The same" if sign_in.lower() == address.lower() else "Different",
                address.rpartition("@")[2].lower(),
                bool(named) and names[named.strip().lower()] > 1,
                hidden if isinstance(hidden, bool) else NOT_KNOWN,
                user.get("onPremisesSyncEnabled") is True if user else "",
                known.admin(user),
                known.admin_roles(user),
                len(openers) if opened else NOT_KNOWN,
                (NOT_KNOWN if any(h.kind == GROUP for h in openers) else len(active)) if opened else NOT_KNOWN,
                [h.label for h in openers] or "",
                mailbox_forwarding(m) or "",
                ("On" if _sending(reply_state(reply, now)) else "Off")
                if reply
                else "Off"
                if replies_read(m["_id"])
                else NOT_KNOWN,
                rules[m["_id"]] if rules_read(m["_id"]) else NOT_KNOWN,
                bool(off) if m["_id"] in ways else NOT_KNOWN,
                off or "",
                _size(limit) or ("No limit" if size else ""),
                "" if not limit or not most else USUAL if limit == most else SMALLER if limit < most else LARGER,
            ],
            person=user["_id"] if user else None,
        )
    known.mark(
        every,
        ADMIN
        | {
            "users": ("Account", "Licensed", "Synced from AD", "Last sign-in", "Of them, still active"),
            "user_details": ("Department",),
            "mailbox_usage": ("Size", "Stops sending at", "Limit"),
            "auto_replies": ("Automatic reply",),
            "inbox_rules": ("Inbox rules",),
        },
    )
    out.sections = [every, _by_type(known, sizes), _by_department(known, sizes), _by_domain(known, snap)]


def _usual_limits(sizes) -> dict[str, int]:
    """The size limit most mailboxes of each type have, where there's one more than half of them share."""
    by_type: dict[str, Counter] = {}
    for s in sizes:
        if s.get("sendQuotaBytes"):
            by_type.setdefault(as_text(s.get("mailboxType")), Counter())[s["sendQuotaBytes"]] += 1
    out = {}
    for kind, limits in by_type.items():
        limit, n = limits.most_common(1)[0]
        if limits.total() >= ENOUGH and n * 2 > limits.total():
            out[kind] = limit
    return out


def _totals(title: str, column: str, groups: dict[str, list[dict]], sizes: dict, **more) -> Section:
    """How many mailboxes each of something has, and what they hold."""
    table = Section(
        title,
        [column, "Mailboxes", "Total size", "Largest mailbox", "Largest is"],
        empty="No mailboxes.",
        drifts=("Total size", "Largest is", "Largest mailbox"),
        about=(),
        **more,
    )
    for name, boxes in sorted(groups.items(), key=lambda g: (-len(g[1]), g[0].lower())):
        held = {
            as_text(m.get("PrimarySmtpAddress")): n
            for m in boxes
            if (n := (sizes.get(m["_id"]) or {}).get("totalBytes")) is not None
        }
        top = max(held, key=held.get) if held else ""
        table.add([name, len(boxes), _size(sum(held.values())) if held else "", top, _size(held.get(top))])
    return table


def _by_type(known: _Known, sizes: dict) -> Section:
    groups: dict[str, list[dict]] = {}
    for m in known.boxes:
        groups.setdefault(_kind(m.get("RecipientTypeDetails")) or NOT_KNOWN, []).append(m)
    return _totals("Mailboxes of each type", "Type", groups, sizes, needs=("mailboxes", "mailbox_usage"))


def _by_department(known: _Known, sizes: dict) -> Section:
    groups: dict[str, list[dict]] = {}
    for m in known.boxes if known.departments is not None else []:
        if m.get("RecipientTypeDetails") == "UserMailbox":
            groups.setdefault(known.department(known.of(m)) or NO_DEPARTMENT, []).append(m)
    return _totals(
        "Mailboxes in each department",
        "Department",
        groups,
        sizes,
        needs=("mailboxes", "user_details", "mailbox_usage"),
    )


def _by_domain(known: _Known, snap: TenantSnapshot) -> Section:
    table = Section(
        "Mailboxes on each domain",
        ["Domain", "Mailboxes", "People's", "Shared, rooms and others", "Default domain"],
        intro="By each mailbox's main address. Extra addresses aren't counted, so one with none may still be used.",
        empty="No domains were read.",
        needs=("mailboxes",),
        about=("Domain",),
    )
    found = {as_text(d.get("DomainName")).lower(): d for d in snap.objects("mailboxes", "accepted_domain") or []}
    people, others = Counter(), Counter()
    for m in known.boxes:
        domain = as_text(m.get("PrimarySmtpAddress")).rpartition("@")[2].lower()
        (people if m.get("RecipientTypeDetails") == "UserMailbox" else others)[domain] += 1
    for domain in sorted({*found, *people, *others} - {""}, key=lambda d: (-(people[d] + others[d]), d)):
        default = found[domain].get("Default") is True if domain in found else ""
        table.add([domain, people[domain] + others[domain], people[domain], others[domain], default])
    return table


# -- Access, with what each side holds -----------------------------------------------------------

CANT_SEND, CANT_OPEN = "Can't send from it", "Can't open it"


@source(
    "mailbox-access-people",
    "Mailbox access, with who holds it",
    "Each person's access to a mailbox beside both accounts' admin roles, departments and MFA.",
    ("mailboxes", "users", "user_details", "admin_roles", "mfa_registration", "groups", "distribution_lists"),
    needs=BOTH,
)
def mailbox_access_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if _ready(snap, out, "mailboxes", "mailbox", NOT_COLLECTED) is None:
        return
    known = _Known(snap)
    access = _Access(known)
    boxes = {m["_id"]: m for m in known.boxes}
    table = Section(
        "Who can get into which mailbox",
        [
            "Mailbox",
            "Mailbox type",
            "Person",
            "Who that is",
            "Account",
            "Access",
            "Mailbox belongs to an admin",
            "Mailbox owner's roles",
            "Admin",
            "Admin roles",
            "MFA",
            "Mailbox's department",
            "Their department",
            "Same department",
            "What's missing",
            "Other rights",
            "People in the group",
        ],
        empty="Nobody has access to another mailbox.",
        needs=("mailboxes", "users"),
        about=("Mailbox", "Person"),
    )
    table.optional = tuple(table.columns[6:])
    unread = 0
    for box_id, m in sorted(boxes.items(), key=lambda b: as_text(b[1].get("PrimarySmtpAddress")).lower()):
        owner, held = known.of(m), access.by_box.get(box_id, {})
        read = access.read(box_id)
        unread += not read
        through = any(h.kind == GROUP for h in held.values())
        for h in sorted(held.values(), key=lambda h: h.label.lower()):
            ours, theirs = known.department(owner), known.department(h.user)
            personal = m.get("RecipientTypeDetails") == "UserMailbox"
            table.add(
                [
                    m.get("PrimarySmtpAddress"),
                    _kind(m.get("RecipientTypeDetails")),
                    h.label,
                    h.kind,
                    known.account(h.user) if h.kind in (PERSON, GUEST) or h.user else "",
                    list(dict.fromkeys(h.rights)) or "",
                    known.admin(owner),
                    known.admin_roles(owner),
                    known.admin(h.user) if h.kind != GROUP else NOT_KNOWN,
                    known.admin_roles(h.user),
                    known.mfa(h.user) if h.kind in (PERSON, GUEST) else "",
                    ours,
                    theirs,
                    ("" if not personal else NOT_KNOWN if not ours or not theirs else ours == theirs),
                    _missing(h, read, through),
                    list(dict.fromkeys(h.odd)) or "",
                    access.people_in(h.label) if h.kind == GROUP else "",
                ],
                person=h.user["_id"] if h.user else None,
            )
    known.mark(
        table,
        MFA
        | {
            "users": ("Account",),
            "admin_roles": ("Admin", "Admin roles", "Mailbox belongs to an admin", "Mailbox owner's roles"),
            "user_details": ("Mailbox's department", "Their department", "Same department"),
        },
    )
    if unread and snap.objects("mailboxes", "mailbox_permission_coverage"):
        out.notes.append("Who can open some mailboxes hasn't been read yet, so their access isn't known.")

    lists = Section(
        "Who can send as a distribution list",
        ["List", "Address", "Person", "Who that is", "Account"],
        empty="Nobody can send as a distribution list.",
        needs=("mailboxes", "distribution_lists"),
        about=("List", "Person"),
    )
    found = {g["_id"]: g for g in access.lists.values()}
    for list_id, held in access.by_list.items():
        for h in sorted(held.values(), key=lambda h: h.label.lower()):
            g = found[list_id]
            named = as_text(g.get("DisplayName")) or as_text(g.get("Name"))
            status = known.account(h.user) if h.kind in (PERSON, GUEST) else ""
            lists.add([named, as_text(g.get("PrimarySmtpAddress")), h.label, h.kind, status])
    out.sections = [table, lists]


def _missing(h: _Held, read: bool, through_group: bool) -> str:
    """What somebody with half the access will find they can't do."""
    opens, sends = OPEN in h.rights, SEND_AS in h.rights or ON_BEHALF in h.rights
    if h.kind == GROUP or opens == sends:
        return ""
    if through_group or (sends and not read):  # a group may give them the rest
        return NOT_KNOWN
    return CANT_SEND if opens else CANT_OPEN


# -- Everything that sends mail on by itself -----------------------------------------------------

SETTING, INBOX_RULE, FLOW_RULE = "Mailbox setting", "Inbox rule", "Mail flow rule"
PERSONAL, OUTSIDE, INSIDE = "Personal address", "Another organisation", "Colleague"
GONE, SHARED_BOX = "Not found by Exchange", "Shared mailbox"
LOOP = "Goes round in a loop"


def _receives(known: _Known, address: str) -> tuple[str, str]:
    """(where an address is, the state of the account behind it)."""
    outside = known.outside(address)
    if outside is None:
        return NOT_KNOWN, NOT_KNOWN
    if outside:
        return (PERSONAL if is_personal_address(address) else OUTSIDE), ""
    box = known.names.mailbox(address)
    user = known.of(box) or known.names.users.get(address.lower())
    if box is not None and box.get("RecipientTypeDetails") != "UserMailbox":
        return INSIDE, SHARED_BOX if box.get("RecipientTypeDetails") == "SharedMailbox" else _kind(
            box.get("RecipientTypeDetails")
        )
    # An extra address of somebody's isn't kept, so one that matches nobody isn't known to be gone.
    return INSIDE, NOT_KNOWN if user is None else known.account(user)


def _path(known: _Known, box: dict) -> tuple[list[str], bool]:
    """Every address a mailbox's own forwarding passes mail through, and whether it comes back round."""
    path, seen = [], {box["_id"]}
    while target := mailbox_forwarding(box):
        path.append(target)
        box = known.names.mailbox(target)
        if box is None:
            break
        if box["_id"] in seen:
            return path, True
        seen.add(box["_id"])
    return path, False


@source(
    "mail-sent-on",
    "Everything that sends mail on by itself",
    "Mailbox settings, inbox rules and mail flow rules that pass mail on, with who it's from and who gets it.",
    ("mailboxes", "users", "inbox_rules", "mail_protection", "admin_roles"),
    needs=BOTH,
)
def mail_sent_on(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if _ready(snap, out, "mailboxes", "mailbox", NOT_COLLECTED) is None:
        return
    known = _Known(snap)
    table = Section(
        "What sends mail on",
        [
            "Mailbox",
            "Mailbox type",
            "Account",
            "How",
            "Rule",
            "On",
            "Goes to",
            "Who that is",
            "Their account",
            "Keeps a copy",
            "Admin",
            "Admin roles",
            "Steps",
            "Ends up at",
        ],
        empty="Nothing sends mail on by itself.",
        needs=("mailboxes", "users", "inbox_rules", "mail_protection"),
        optional=("Mailbox type", "Account", "Admin", "Admin roles", "Steps", "Ends up at", "Keeps a copy"),
        about=("Mailbox", "How", "Rule", "Goes to"),
    )
    reach: dict[str, dict[str, set]] = {}  # outside domain: who sends there, and how

    def add(mailbox: dict | None, label: str, how: str, rule: str, on: bool, target: str, more: list, gone=False):
        where, status = (
            (NOT_KNOWN, GONE) if gone else _receives(known, target) if "@" in target else (INSIDE, NOT_KNOWN)
        )
        user = known.of(mailbox)
        outside = where in (PERSONAL, OUTSIDE)
        table.add(
            [
                label,
                _kind((mailbox or {}).get("RecipientTypeDetails")),
                known.account(user) if mailbox else "",
                how,
                rule,
                on,
                target,
                where,
                status,
                more[0],
                known.admin(user) if mailbox else "",
                known.admin_roles(user),
                *more[1:],
            ],
            "high" if outside and on else "medium" if status in (BLOCKED, GONE) and on else None,
        )
        if outside:
            to = reach.setdefault(target.rpartition("@")[2].lower(), {"from": set(), "how": set(), "on": set()})
            to["from"].add(label)
            to["how"].add(how)
            to["on"] |= {label} if on else set()

    for m in sorted(known.boxes, key=lambda m: as_text(m.get("PrimarySmtpAddress")).lower()):
        target = mailbox_forwarding(m)
        if not target:
            continue
        path, loops = _path(known, m)
        # The setting names somebody Exchange couldn't look up: the name it kept is all there is.
        gone = bool(m.get("ForwardingAddress")) and not m.get("ForwardingRecipient")
        copy = m.get("DeliverToMailboxAndForward")
        ends = LOOP if loops else path[-1]
        add(m, as_text(m.get("PrimarySmtpAddress")), SETTING, "", True, target, [bool(copy), len(path), ends], gone)
    boxes = {m["_id"]: m for m in known.boxes}
    for r in snap.objects("inbox_rules", "inbox_rule") or []:
        for target in dict.fromkeys(inbox_rule_risk(r, known.domains or set()).forwards_to):
            does = r.get("actions") or {}
            keeps = not (does.get("delete") or does.get("permanentDelete") or does.get("redirectTo"))
            box = boxes.get(as_text(r.get("mailboxId")))
            named, on = as_text(r.get("displayName")), r.get("isEnabled", True)
            add(box, as_text(r.get("mailbox")), INBOX_RULE, named, on, target, [keeps, "", ""])
    for r in mp.objects(snap, "transport_rule"):
        for target in mp.copies_to(r):
            add(None, "Mail the rule picks", FLOW_RULE, as_text(r.get("Name")), mp.is_live(r), target, ["", "", ""])
    known.mark(table, ADMIN | {"users": ("Account", "Their account")})

    domains = Section(
        "Outside domains that get mail sent on",
        ["Domain", "Whose it is", "Sent from", "How many", "How", "Still on"],
        empty="Nothing sends mail on to another organisation.",
        needs=table.needs,
    )
    for domain, to in sorted(reach.items(), key=lambda d: (-len(d[1]["from"]), d[0])):
        whose = "Anybody can have an address" if is_personal_address(f"x@{domain}") else "An organisation"
        domains.add(
            [domain, whose, sorted(to["from"], key=str.lower), len(to["from"]), sorted(to["how"]), bool(to["on"])]
        )
    if known.domains is None:
        out.notes.append("This client's own domains haven't been collected, so who is outside isn't known.")
    out.sections = [table, domains]


# -- Inbox rules, with whose they are ------------------------------------------------------------

# Words in mail that warns somebody their account is in trouble. A rule that hides it hides a break-in.
WARNINGS = re.compile(
    r"\b(microsoft|security|mfa|2fa|multi-?factor|verification|authenticator|sign-?in|passwords?|unusual activity"
    r"|alerts?|help ?desk|it support|phish\w*|hack\w*|quarantine|undeliver\w*|mailer-daemon|postmaster)\b",
    re.IGNORECASE,
)


@source(
    "inbox-rules-people",
    "Inbox rules, with whose they are",
    "Every inbox rule beside its mailbox's account and admin roles, who it sends to, and what stops it working.",
    ("inbox_rules", "mailboxes", "users", "admin_roles"),
    needs=BOTH,
)
def inbox_rules_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    words = "Inbox rules haven't been collected yet. Refresh Inbox rules on the client page."
    rules = _ready(snap, out, "inbox_rules", "inbox_rule", words)
    if rules is None:
        return
    known = _Known(snap)
    boxes = {m["_id"]: m for m in known.boxes}
    table = Section(
        "Each inbox rule",
        [
            "Mailbox",
            "Mailbox type",
            "Account",
            "Rule",
            "On",
            "When it applies",
            "What it does",
            "Acts on all mail",
            "Sends to",
            "Sends to a blocked account",
            "Warnings it hides",
            "Broken",
            "Order",
            "Rules it stops",
            "Mailboxes with the same rule",
            "Admin",
            "Admin roles",
        ],
        empty="No inbox rules found.",
        needs=("inbox_rules", "mailboxes", "users"),
        about=("Mailbox", "Rule"),
    )
    table.optional = tuple(table.columns[7:])
    said = {id(r): (_describe_conditions(r), _describe_actions(r)) for r in rules}
    alike: dict[tuple, set[str]] = {}
    after: dict[str, list[int]] = {}
    for r in rules:
        alike.setdefault((as_text(r.get("displayName")).strip().lower(), *said[id(r)]), set()).add(
            as_text(r.get("mailboxId"))
        )
        if r.get("isEnabled", True):
            after.setdefault(as_text(r.get("mailboxId")), []).append(r.get("sequence") or 0)
    for r in sorted(rules, key=lambda r: (as_text(r.get("mailbox")).lower(), r.get("sequence") or 0)):
        box_id = as_text(r.get("mailboxId"))
        box = boxes.get(box_id)
        user, on = known.of(box), r.get("isEnabled", True)
        when, does = said[id(r)]
        targets = list(dict.fromkeys(inbox_rule_risk(r, known.domains or set()).forwards_to))
        status = {t: _receives(known, t)[1] for t in targets}
        left = BLOCKED in status.values()
        order, broken = r.get("sequence") or 0, r.get("hasError")
        stops = bool((r.get("actions") or {}).get("stopProcessingRules")) and on
        table.add(
            [
                r.get("mailbox"),
                _kind(r.get("mailboxType")),
                known.account(user) if box else NOT_KNOWN,
                r.get("displayName"),
                on,
                when,
                does,
                when.startswith("All messages"),
                targets or "",
                True if left else NOT_KNOWN if NOT_KNOWN in status.values() else False,
                _warnings(r),
                broken if isinstance(broken, bool) else NOT_KNOWN,
                order,
                sum(n > order for n in after.get(box_id, [])) if stops else 0,
                len(alike[(as_text(r.get("displayName")).strip().lower(), when, does)]),
                known.admin(user),
                known.admin_roles(user),
            ],
            person=user["_id"] if user else None,
        )
    known.mark(table, ADMIN | {"users": ("Account", "Sends to a blocked account")})
    out.sections = [table]


def _warnings(rule: dict) -> list[str] | str:
    """The words of a warning that a rule looks for, when it then puts the mail out of sight."""
    does = rule.get("actions") or {}
    if not any(does.get(k) for k in ("delete", "permanentDelete", "moveToFolder", "markAsRead")):
        return ""
    looks = rule.get("conditions") or {}
    text = [str(v) for k in ("subjectContains", "bodyContains", "bodyOrSubjectContains", "senderContains")
            for v in looks.get(k) or []]  # fmt: skip
    text += [as_text(((a or {}).get("emailAddress") or {}).get("address")) for a in looks.get("fromAddresses") or []]
    return sorted({w.group().lower() for t in text for w in WARNINGS.finditer(t)}) or ""


# -- Distribution lists, by person ---------------------------------------------------------------

JOINS = {
    "Open": "Anybody can join",
    "Closed": "Only when an owner adds them",
    "ApprovalRequired": "By asking an owner",
}
WHOLE_LIST = 200  # members kept with names (collectors/distribution_lists.py)


@source(
    "list-people",
    "Distribution lists, by person",
    "The lists each person is on and owns, and who may join or write to each list.",
    ("distribution_lists", "mailboxes", "users"),
    needs=BOTH,
)
def list_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    words = "Distribution lists haven't been collected yet. Refresh Distribution lists on the client page."
    lists = _ready(snap, out, "distribution_lists", "distribution_list", words)
    if lists is None:
        return
    known, owners = _Known(snap), _Owners(snap)
    on: dict[str, dict] = {}

    def person(label: str, user: dict | None, kind: str) -> dict:
        key = as_text((user or {}).get("userPrincipalName")) or label
        return on.setdefault(key.lower(), {"label": key, "user": user, "kind": kind, "on": [], "owns": []})

    short = 0
    everyone: dict[str, frozenset] = {}
    for g in lists:
        name = as_text(g.get("DisplayName")) or as_text(g.get("Name")) or "Unnamed list"
        members = [m for m in g.get("members") or [] if isinstance(m, dict)] if g.get("membersRead") is True else []
        whole = g.get("membersRead") is True and g.get("memberCount") == len(members)
        short += not whole
        for m in members:
            address = as_text(m.get("address"))
            user = known.users.get(as_text(m.get("id"))) or known.names.person(address)[1]
            kind = as_text(m.get("type"))
            person(address or as_text(m.get("name")) or "Unknown", user, MEMBER_TYPES.get(kind, kind))["on"].append(
                name
            )
        if whole and len(members) > 1:
            everyone[g["_id"]] = frozenset(
                (as_text(m.get("address")) or as_text(m.get("name"))).lower() for m in members
            )
        for owner in g.get("ManagedBy") or []:
            if isinstance(owner, str) and owner:
                label, user = owners.resolve(owner)
                box = known.names.mailbox(owner)
                person(label, user, MEMBER_TYPES.get(as_text((box or {}).get("RecipientTypeDetails")), "Mailbox")
                       if user else "Not found")["owns"].append(name)  # fmt: skip

    people = Section(
        "Lists by person",
        ["Person", "Who that is", "Account", "Lists they're on", "On", "Lists they own", "Owns"],
        empty="No list has a member or an owner that could be read.",
        needs=("distribution_lists", "users"),
        about=("Person",),
    )
    for p in sorted(on.values(), key=lambda p: (-len(p["on"]), p["label"].lower())):
        status = known.account(p["user"]) if p["user"] else ""
        named = [sorted(set(p[k]), key=str.lower) for k in ("on", "owns")]
        people.add(
            [p["label"], p["kind"], status, len(named[0]), named[0] or "", len(named[1]), named[1] or ""],
            person=p["user"]["_id"] if p["user"] else None,
        )
    if short:
        people.intro = f"The first {WHOLE_LIST} members of a big list."
        out.notes.append("Some lists' members couldn't be read in full, so people may be missing from the counts.")

    rules = Section(
        "Joining and writing to each list",
        [
            "List",
            "Address",
            "Members",
            "Joining",
            "Leaving",
            "Mail waits for approval",
            "Same people as another",
            "Same as",
        ],
        empty="This tenant has no distribution lists.",
        needs=("distribution_lists",),
    )
    named = {g["_id"]: as_text(g.get("DisplayName")) or as_text(g.get("Name")) for g in lists}
    for g in sorted(lists, key=lambda g: named[g["_id"]].lower()):
        mine, held = everyone.get(g["_id"]), g.get("ModerationEnabled")
        same = [named[i] for i, who in everyone.items() if mine and i != g["_id"] and who == mine]
        read = g.get("membersRead") is True
        leave = as_text(g.get("MemberDepartRestriction"))
        rules.add(
            [
                named[g["_id"]] or "Unnamed list",
                as_text(g.get("PrimarySmtpAddress")),
                g.get("memberCount") if read and isinstance(g.get("memberCount"), int) else NOT_KNOWN,
                JOINS.get(as_text(g.get("MemberJoinRestriction")), NOT_KNOWN),
                {"Open": "Anybody can leave", "Closed": "Only when an owner removes them"}.get(leave, NOT_KNOWN),
                held if isinstance(held, bool) else NOT_KNOWN,
                bool(same) if mine else False if g.get("memberCount") in (0, 1) and read else NOT_KNOWN,
                sorted(same, key=str.lower) or "",
            ]
        )
    out.sections = [people, rules]


# -- Phones that sync mail, with whose they are --------------------------------------------------

WIPES = ("Wiped", "Sent, not confirmed", "Asked for")


@source(
    "mail-phones-people",
    "Phones that sync mail, with who uses them",
    "Each phone beside how many its owner has, who else uses it, whether it's managed and any wipe asked for.",
    ("mobile_devices", "mailboxes", "users"),
    needs=BOTH,
)
def mail_phones_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    found = _ready(snap, out, "mobile_devices", "mobile_device", NO_PHONES)
    if found is None:
        return
    known = _Known(snap)
    read = snap.read_at("mobile_devices", now)
    table = Section(
        "Phones and who uses them",
        [
            "Mailbox",
            "Account",
            "Device",
            "Operating system",
            "App",
            "Last synced",
            "Phones on this mailbox",
            "Others using it",
            "Managed",
            "Meets the rules",
            "Wipe",
            "Wipe asked for",
            "Wiped on",
        ],
        empty="No phone or tablet syncs mail with this tenant.",
        needs=("mobile_devices", "users"),
        about=("Mailbox", "Device"),
    )
    table.optional = tuple(table.columns[6:])
    here = [d for d in found if not d.get("mailboxGone")]
    phones = Counter(as_text(d.get("mailboxId")) for d in here)
    users: dict[str, dict[str, str]] = {}
    for d in here:
        if d.get("DeviceId"):
            whose = as_text(d.get("mailbox")) or as_text(d.get("ownerName"))
            users.setdefault(as_text(d["DeviceId"]).lower(), {})[as_text(d.get("mailboxId"))] = whose
    for d in sorted(here, key=lambda d: (as_text(d.get("mailbox")) or as_text(d.get("ownerName"))).lower()):
        box_id, last = as_text(d.get("mailboxId")), parse_ts(d.get("LastSuccessSync"))
        user = known.users.get(box_id)
        asked, sent, done = (d.get(f"DeviceWipe{k}Time") for k in ("Request", "Sent", "Ack"))
        shared = users.get(as_text(d.get("DeviceId")).lower(), {})
        table.add(
            [
                as_text(d.get("mailbox")) or as_text(d.get("ownerName")) or "Unknown mailbox",
                known.account(user),
                _device(d),
                as_text(d.get("DeviceOS")),
                APPS.get(as_text(d.get("ClientType")), as_text(d.get("ClientType")) or "Unknown"),
                seen_on(last, read) if last else "",
                phones[box_id],
                sorted((w for i, w in shared.items() if i != box_id), key=str.lower) or "",
                d["IsManaged"] if isinstance(d.get("IsManaged"), bool) else NOT_KNOWN,
                d["IsCompliant"] if isinstance(d.get("IsCompliant"), bool) else NOT_KNOWN,
                WIPES[0] if done else WIPES[1] if sent else WIPES[2] if asked else "",
                iso_day(asked),
                iso_day(done),
            ],
            person=user["_id"] if user else None,
        )
    known.mark(table, {"users": ("Account",)})
    out.sections = [table]


# -- Who attackers try, and who clicks -----------------------------------------------------------


@source(
    "mail-attacks-people",
    "Mail attacks, by person and by day",
    "Who is sent the most phishing beside their MFA and admin roles, what was held each day, and who clicked.",
    ("quarantine", "email_threats", "users", "mailboxes", "mfa_registration", "admin_roles", "phishing_training"),
    needs=BOTH,
    staff_only=True,
    dated=False,
)
def mail_attacks_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    held, caught = (DataReport("", "", "", out.tenant, now) for _ in range(2))
    quarantine(snap, now, held)
    email_threats(snap, now, caught)
    if held.unavailable and caught.unavailable:
        out.unavailable = held.unavailable
        return
    known = _Known(snap)
    out.notes += [n for n in caught.notes if "click" in n.lower()]
    out.sections = [
        *_held_mail(snap, now, known, held.unavailable),
        _caught_by_day(snap, now, caught),
        *_clicks(known, caught, tested_people(snap) if (tests_status(snap) or {}).get("state") == "read" else None),
    ]


def _held_mail(snap: TenantSnapshot, now: datetime, known: _Known, why: str | None) -> list[Section]:
    span = f"The last {KEEP_DAYS} days"
    lost = f"Not known: {why}" if why else ""
    targets = Section(
        "People attackers try",
        ["Person", "Phishing and malware", "Last held", "Account", "MFA", "Admin", "Admin roles"],
        intro=f"{span}: phishing and malware held in quarantine, by who it was sent to.",
        empty=lost or "No phishing or malware was held for anybody.",
        compare=False,
        needs=("quarantine", "users"),
    )
    reasons = Section(
        "Held mail by person and reason",
        ["Person", "Why it was held", "Messages", "First held", "Last held"],
        intro=f"{span}: mail held in quarantine.",
        empty=lost or "Nothing was held for anybody.",
        compare=False,
        needs=("quarantine",),
    )
    days = Section(
        "Held mail by day",
        ["Date", "Why it was held", "Messages", "People"],
        intro=f"{span}: mail held in quarantine, newest first.",
        empty=reasons.empty,
        compare=False,
        needs=("quarantine",),
    )
    each: dict[tuple[str, str], dict[str, int]] = {}
    by_day: dict[tuple[str, str], list[int]] = {}
    people = _people(snap, (now - timedelta(days=KEEP_DAYS)).date().isoformat())
    for address, counts in people.items():
        for day, kinds in counts.items():
            for kind, n in kinds.items():
                if n:
                    each.setdefault((address or "Not given", kind), {})[day] = n
                    into = by_day.setdefault((day, kind), [0, 0])
                    into[0] += n
                    into[1] += 1
    worst = list(KIND_NAMES)
    tried: dict[str, dict[str, int]] = {}
    for (address, kind), on in sorted(each.items(), key=lambda e: (worst.index(e[0][1]), -sum(e[1].values()), e[0][0])):
        reasons.add([address, KIND_NAMES[kind], sum(on.values()), min(on), max(on)])
        if kind in THREATS:
            into = tried.setdefault(address, {})
            for day, n in on.items():
                into[day] = into.get(day, 0) + n
    for address, on in sorted(tried.items(), key=lambda t: (-sum(t[1].values()), t[0])):
        user = known.names.person(address)[1]
        status = known.account(user) if user else NOT_KNOWN
        admin = known.admin(user) if user else NOT_KNOWN
        targets.add([address, sum(on.values()), max(on), status, known.mfa(user), admin, known.admin_roles(user)],
                    person=user["_id"] if user else None)  # fmt: skip
    for (day, kind), (messages, who) in sorted(
        by_day.items(), key=lambda d: (d[0][0], -worst.index(d[0][1])), reverse=True
    ):
        days.add([day, KIND_NAMES[kind], messages, who])
    known.mark(targets, ADMIN | MFA | {"users": ("Account",)})
    return [targets, reasons, days]


def _caught_by_day(snap: TenantSnapshot, now: datetime, caught: DataReport) -> Section:
    how = next((s for s in caught.sections if s.title == "How it was caught"), None)
    table = Section(
        "Caught each day",
        ["Date", "Phishing", "Malware", "Spam", "Other", "All"],
        intro=f"The last {THREAT_DAYS} days: mail Microsoft judged harmful or unwanted, newest first.",
        empty=how.empty if how else as_text(caught.unavailable) or NO_THREATS,
        compare=False,
        needs=("email_threats",),
        optional=("Other",),
    )
    since = (now - timedelta(days=THREAT_DAYS)).date().isoformat()
    for day, counts in sorted(_threat_days(snap, since).items() if how else [], reverse=True):
        by: Counter = Counter()
        for (_, verdict, _), n in counts.items():
            by[verdict] += n
        found = [by.pop(v, 0) for v in ("phish", "malware", "spam")]
        by.pop("passed", None)
        table.add([day, *found, by.total(), sum(found) + by.total()])
    return table


def _clicks(known: _Known, caught: DataReport, tested: list | None) -> list[Section]:
    clicked = next((s for s in caught.sections if s.title == CLICKED), None)
    empty = clicked.empty if clicked else as_text(caught.unavailable) or NO_THREATS
    people = Section(
        "People who clicked dangerous links",
        ["Person", "Clicks", "May have gone on", "Last click", "Password changed since", "MFA", "Phishing training"],
        intro=f"The last {THREAT_DAYS} days: links Microsoft judged dangerous.",
        empty=empty,
        compare=False,
        needs=("email_threats", "users"),
    )
    sites = Section(
        "Dangerous sites people were sent to",
        ["Site", "Clicks", "People", "Who", "May have gone on", "First click", "Last click"],
        intro=f"The last {THREAT_DAYS} days: where the links went.",
        empty=empty,
        compare=False,
        needs=("email_threats",),
        optional=("Who",),
    )
    training = {p.label.lower(): p.training for p in tested or []}
    by_person: dict[str, list] = {}
    by_site: dict[str, list] = {}
    for row in clicked.rows if clicked else []:
        by_person.setdefault(row[0], []).append(row)
        by_site.setdefault(row[2], []).append(row)
    past = {v for k, v in OUTCOMES.items() if k != "blocked"}
    for who, rows in sorted(by_person.items(), key=lambda p: (-len(p[1]), p[0].lower())):
        user = known.names.person(who)[1]
        went = [r[4] for r in rows if r[1] in past]
        changed = parse_ts((user or {}).get("lastPasswordChangeDateTime"))
        since = "" if not went else NOT_KNOWN if not changed or not max(went) else (
            changed.strftime("%Y-%m-%d %H:%M") > max(went))  # fmt: skip
        trained = training.get(who.lower(), "None given") if tested is not None else NOT_KNOWN
        people.add(
            [who, len(rows), len(went), max(r[4] for r in rows)[:10], since, known.mfa(user), trained],
            "high" if since is False else None,
            person=user["_id"] if user else None,
        )
    for site, rows in sorted(by_site.items(), key=lambda s: (-len(s[1]), s[0])):
        who = sorted({r[0] for r in rows}, key=str.lower)
        dates = [r[4][:10] for r in rows if r[4]]
        went = sum(r[1] in past for r in rows)
        sites.add([site, len(rows), len(who), who, went, min(dates, default=""), max(dates, default="")])
    known.mark(people, MFA | {"users": ("Password changed since",)})
    return [people, sites]
