"""What each mailbox answers to, who may write to it, how long its mail is kept and what's recorded about it: settings
read since 2.28. A mailbox stored before then hasn't got them, which is never read as "none"."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timedelta

from ... import mailprotection as mp
from ...collectors.exchange import ADDRESSES_KEPT, NEW_FIELDS, SYSTEM_MAILBOX_TYPES
from ...devices import iso_day, parse_ts
from ...mailflow import size_bytes
from ...outsiders import signs_in_elsewhere
from ...snapshot import TenantSnapshot
from ...values import as_text
from ..data_reports import DataReport, Section
from ..mail_reports import NOT_COLLECTED, _size
from ..registry import source
from .mail_tables import BOTH, NOT_KNOWN, _Access, _kind, _Known, _ready

NOT_YET = "These settings haven't been read yet. The next collection of Mailboxes reads them."
SOME_YET = "Some mailboxes were read by an earlier version, so their settings aren't known until the next collection."
FOREVER = "Until it's turned off"


def boxes_with_details(snap: TenantSnapshot, out: DataReport) -> tuple[_Known, list[dict]] | None:
    """The mailboxes whose newer settings were read, or None after saying why there are none."""
    if _ready(snap, out, "mailboxes", "mailbox", NOT_COLLECTED) is None:
        return None
    known = _Known(snap)
    found = [m for m in known.boxes if NEW_FIELDS in m]
    if known.boxes and not found:
        out.unavailable = NOT_YET
        return None
    if len(found) < len(known.boxes):
        out.notes.append(SOME_YET)
    return known, sorted(found, key=lambda m: as_text(m.get("PrimarySmtpAddress")).lower())


def days_of(value) -> int | None:
    """The days in one of Exchange's lengths of time, "14.00:00:00". None for "Unlimited" and anything else."""
    found = re.match(r"(\d+)(?:\.\d\d:\d\d:\d\d.*)?$", as_text(value))
    return int(found[1]) if found else None


def yes(value) -> str:
    return NOT_KNOWN if not isinstance(value, bool) else "Yes" if value else "No"


class Names:
    """Exchange lists people allowed or asked to approve by the name of their mailbox or list, not by address."""

    def __init__(self, known: _Known):
        self.known = known
        self.boxes: dict[str, dict | None] = {}
        for m in known.boxes:
            for name in {as_text(m.get(f)).lower() for f in ("Name", "Alias", "PrimarySmtpAddress")} - {""}:
                # Two mailboxes with one name: it can't be said which is meant.
                self.boxes[name] = None if name in self.boxes else m
        self.lists = {
            as_text(g.get("Name")).lower(): as_text(g.get("PrimarySmtpAddress")) or as_text(g.get("DisplayName"))
            for g in known.snap.objects("distribution_lists", "distribution_list") or []
            if g.get("Name")
        }

    def label(self, name: str) -> str:
        box = self.boxes.get(name.lower())
        return as_text((box or {}).get("PrimarySmtpAddress")) or self.lists.get(name.lower()) or name

    def labels(self, names) -> list[str] | str:
        return [self.label(n) for n in mp.text_list(names)] or ""

    def can_act(self, name: str) -> bool | None:
        """Whether whoever this is can sign in: None for a list, or somebody nobody can tell."""
        user = self.known.of(self.boxes.get(name.lower()))
        return user.get("accountEnabled") if user else None

    def left(self, names) -> list[str] | str:
        return [self.label(n) for n in mp.text_list(names) if self.can_act(n) is False] or ""


def _row_start(known: _Known, m: dict) -> list:
    address = as_text(m.get("PrimarySmtpAddress")) or as_text(m.get("DisplayName")) or m["_id"]
    return [address, _kind(m.get("RecipientTypeDetails")), known.account(known.of(m))]


def _person(known: _Known, m: dict) -> str | None:
    user = known.of(m)
    return user["_id"] if user else None


# -- Addresses -----------------------------------------------------------------------------------

MAIN, EXTRA, SIGN_IN = "Main address", "Extra address", "Sign-in name"


@source(
    "mail-addresses",
    "Every email address and what it belongs to",
    "Each address the client's mailboxes, lists, groups and contacts answer to, and what still uses each domain.",
    ("mailboxes", "distribution_lists", "users", "groups"),
    needs=BOTH,
)
def mail_addresses(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    found = boxes_with_details(snap, out)
    if found is None:
        return
    known, boxes = found
    table = Section(
        "Every address",
        ["Address", "Domain", "Used as", "Belongs to", "What it is", "Account"],
        empty="No addresses.",
        about=("Address", "Used as"),
        needs=("distribution_lists",),
    )
    rows: dict[tuple[str, str], tuple] = {}

    def add(address: str, used: str, whose: str, what: str, user: dict | None = None, account: str = "") -> None:
        address = address.strip().lower()
        if "@" in address:
            rows.setdefault((address, used), (whose, what, account, user["_id"] if user else None))

    for m in boxes:
        user, (label, kind, account) = known.of(m), _row_start(known, m)
        what = f"{kind} mailbox" if kind != "User" else "Person's mailbox"
        add(as_text(m.get("PrimarySmtpAddress")), MAIN, label, what, user, account)
        for a in mp.text_list(m.get("OtherAddresses")):
            add(a, EXTRA, label, what, user, account)
    lists = snap.objects("distribution_lists", "distribution_list") or []
    for g in lists:
        label = as_text(g.get("DisplayName")) or as_text(g.get("PrimarySmtpAddress"))
        add(as_text(g.get("PrimarySmtpAddress")), MAIN, label, "Distribution list")
        for a in mp.text_list(g.get("OtherAddresses")):
            add(a, EXTRA, label, "Distribution list")
    if lists and not any("OtherAddresses" in g for g in lists):
        out.notes.append("The extra addresses of distribution lists haven't been read yet.")
    for g in snap.objects("groups", "group") or []:
        if g.get("kind") == "microsoft365" and g.get("mail"):
            add(as_text(g.get("mail")), MAIN, as_text(g.get("displayName")), "Microsoft 365 group")
    contacts = snap.objects("distribution_lists", "mail_contact")
    if contacts is None:
        out.notes.append("Outside contacts aren't here: they're only kept as they were at the latest collection.")
    for c in contacts or []:
        add(as_text(c.get("ExternalEmailAddress")), MAIN, as_text(c.get("DisplayName")), "Outside contact")
    for g in snap.objects("distribution_lists", "dynamic_list") or []:
        add(as_text(g.get("PrimarySmtpAddress")), MAIN, as_text(g.get("DisplayName")), "Dynamic list")
    for u in known.users.values():
        if not signs_in_elsewhere(u):
            name = as_text(u.get("userPrincipalName"))
            add(name, SIGN_IN, as_text(u.get("displayName")) or name, "Account", u, known.account(u))
    if any(len(mp.text_list(r.get("OtherAddresses"))) >= ADDRESSES_KEPT for r in [*boxes, *lists]):
        out.notes.append(f"Up to {ADDRESSES_KEPT} extra addresses are kept for each mailbox or list.")

    uses: dict[str, Counter] = {}
    for (address, used), (whose, what, account, person) in sorted(rows.items()):
        domain = address.rpartition("@")[2]
        table.add([address, domain, used, whose, what, account], person=person)
        if what != "Outside contact":
            uses.setdefault(domain, Counter())[used] += 1

    domains = Section(
        "What still uses each domain",
        ["Domain", "In use", "Main addresses", "Extra addresses", "Sign-in names", "Default"],
        empty="No email domains.",
        about=("Domain",),
        needs=("distribution_lists", "users"),
        drifts=("Main addresses", "Extra addresses", "Sign-in names"),
        intro="The extra addresses of Microsoft 365 groups and of accounts with no mailbox aren't read. Check those "
        "too before you remove a domain.",
    )
    whole = snap.has("distribution_lists") and snap.has("users") and snap.has("groups")
    for d in snap.objects("mailboxes", "accepted_domain") or []:
        name = as_text(d.get("DomainName")).lower()
        counts = uses.get(name, Counter())
        in_use = "Yes" if counts.total() else "No" if whole and SOME_YET not in out.notes else NOT_KNOWN
        domains.add([name, in_use, counts[MAIN], counts[EXTRA], counts[SIGN_IN], yes(d.get("Default"))])
    known.mark(table, {"users": ("Account",)})
    out.sections = [table, domains]


# -- Who can write to it, and what they're told ----------------------------------------------------


@source(
    "mailbox-delivery",
    "Who can write to each mailbox",
    "Whose mail each mailbox takes, who approves it, what senders are told, and whether it's locked.",
    ("mailboxes", "users", "mailbox_usage", "distribution_lists"),
    needs=BOTH,
)
def mailbox_delivery(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    found = boxes_with_details(snap, out)
    if found is None:
        return
    known, boxes = found
    names = Names(known)
    sizes = {s.get("mailboxId"): s for s in snap.objects("mailbox_usage", "mailbox_size") or []}
    table = Section(
        "Who can write to each mailbox",
        ["Mailbox", "Type", "Account", "Mail from outside", "Limited to some people", "Only from", "Never from"]
        + ["Waits for approval", "Approvers", "Approvers who can't sign in", "Note to senders"]
        + ["Keeps mail sent as it", "Keeps mail sent on its behalf", "Locked by Exchange"],
        empty="No mailboxes.",
        optional=("Only from", "Never from", "Approvers", "Approvers who can't sign in", "Note to senders")
        + ("Keeps mail sent as it", "Keeps mail sent on its behalf", "Locked by Exchange"),
    )
    for m in boxes:
        only, never = m.get("AcceptMessagesOnlyFromSendersOrMembers"), m.get("RejectMessagesFromSendersOrMembers")
        closed = m.get("RequireSenderAuthenticationEnabled")
        moderated = m.get("ModerationEnabled") is True
        table.add(
            [
                *_row_start(known, m),
                NOT_KNOWN if not isinstance(closed, bool) else "Refused" if closed else "Accepted",
                "Yes" if only or never else "No",
                names.labels(only),
                names.labels(never),
                "Yes" if moderated else "No",
                names.labels(m.get("ModeratedBy")) if moderated else "",
                names.left(m.get("ModeratedBy")) if moderated else "",
                as_text(m.get("MailTip")),
                "Yes" if m.get("MessageCopyForSentAsEnabled") else "No",
                "Yes" if m.get("MessageCopyForSendOnBehalfEnabled") else "No",
                yes((sizes.get(m["_id"]) or {}).get("locked")),
            ],
            person=_person(known, m),
        )
    known.mark(table, {"users": ("Account", "Approvers who can't sign in"), "mailbox_usage": ("Locked by Exchange",)})

    fields = Section(
        "Custom fields in use",
        ["Field", "Mailboxes", "Used by"],
        empty="No mailbox has a custom field filled in.",
        about=("Field",),
    )
    count = Counter(n for m in boxes for n in m.get("CustomFieldsUsed") or [])
    rules = [
        (as_text(g.get("DisplayName")), as_text(g.get("RecipientFilter")))
        for g in snap.objects("distribution_lists", "dynamic_list") or []
    ]
    for n, mailboxes in sorted(count.items()):
        using = [name for name, rule in rules if re.search(rf"CustomAttribute{n}\b", rule, re.IGNORECASE)]
        fields.add([f"Custom field {n}", mailboxes, using or ""])
    fields.intro = "What's in a field is never read into Office Sentry, only that there's something in it."
    out.sections = [table, fields]


# -- How long mail is kept -------------------------------------------------------------------------


@source(
    "mailbox-keeping",
    "How long each mailbox keeps mail",
    "How long deleted mail can be got back, which policy tidies each mailbox, and what's recorded about its use.",
    ("mailboxes", "users"),
    needs=BOTH,
)
def mailbox_keeping(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    found = boxes_with_details(snap, out)
    if found is None:
        return
    known, boxes = found
    table = Section(
        "How long mail is kept",
        ["Mailbox", "Type", "Account", "Days to recover deleted mail", "Safe from purging", "Tidy-up policy"]
        + ["Tidying", "How it's paused", "Paused until", "Reason given"],
        empty="No mailboxes.",
        optional=("How it's paused", "Paused until", "Reason given"),
    )
    for m in boxes:
        days, switched_off = days_of(m.get(NEW_FIELDS)), m.get("ElcProcessingDisabled") is True
        ends = parse_ts(m.get("EndDateForRetentionHold"))
        starts = parse_ts(m.get("StartDateForRetentionHold"))
        on_hold = m.get("RetentionHoldEnabled") is True and (ends is None or ends > now)
        on_hold = on_hold and (starts is None or starts <= now)
        how = [w for w, is_so in (("Retention hold", on_hold), ("Processing turned off", switched_off)) if is_so]
        until = "" if not how else iso_day(ends.isoformat()) if ends and not switched_off else FOREVER
        table.add(
            [
                *_row_start(known, m),
                NOT_KNOWN if days is None else days,
                "No" if m.get("SingleItemRecoveryEnabled") is False else "Yes",
                as_text(m.get("RetentionPolicy")) or "None",
                "Paused" if how else "Running",
                how or "",
                until,
                "" if not how else "Yes" if m.get("RetentionCommentGiven") else "No",
            ],
            person=_person(known, m),
        )
    known.mark(table, {"users": ("Account",)})
    out.sections = [table, _recorded(known, boxes, snap)]


# What Microsoft records by default, from https://learn.microsoft.com/purview/audit-mailboxes. "Everything it does by
# default" is what a mailbox with its own list is held against.
_EVERYONE = {"ApplyRecord", "Create", "HardDelete", "MoveToDeletedItems", "SoftDelete", "Update"}
BY_DEFAULT = {
    "Owner": _EVERYONE
    | {"UpdateCalendarDelegation", "UpdateFolderPermissions", "UpdateInboxRules", "MailItemsAccessed", "Send"},
    "Delegate": _EVERYONE
    | {"SendAs", "SendOnBehalf", "UpdateFolderPermissions", "UpdateInboxRules", "MailItemsAccessed"},
    "Admin": _EVERYONE
    | {"SendAs", "SendOnBehalf", "Send", "UpdateCalendarDelegation", "UpdateFolderPermissions", "UpdateInboxRules"}
    | {"MailItemsAccessed"},
}
ACTIONS = {
    "ApplyRecord": "Marking as a record",
    "Create": "Creating items",
    "HardDelete": "Purging",
    "MoveToDeletedItems": "Deleting",
    "SoftDelete": "Deleting for good",
    "Update": "Changing items",
    "UpdateCalendarDelegation": "Sharing the calendar",
    "UpdateFolderPermissions": "Sharing folders",
    "UpdateInboxRules": "Changing inbox rules",
    "MailItemsAccessed": "Reading mail",
    "Send": "Sending",
    "SendAs": "Sending as it",
    "SendOnBehalf": "Sending on its behalf",
}
WHO = {"Owner": "the owner", "Delegate": "people with access", "Admin": "admins"}


def _recorded(known: _Known, boxes: list[dict], snap: TenantSnapshot) -> Section:
    table = Section(
        "What's recorded",
        ["Mailbox", "Type", "Account", "What's recorded", "Not recorded for the owner"]
        + ["Not recorded for people with access", "Not recorded for admins"],
        empty="No mailboxes.",
    )
    org = (snap.objects("mailboxes", "mail_settings") or [{}])[0]
    off = org.get("AuditDisabled") is True
    for m in boxes:
        chosen = m.get("AuditChosen") if isinstance(m.get("AuditChosen"), dict) else {}
        missing = []
        for who, usual in BY_DEFAULT.items():
            gone = usual - set(mp.text_list(chosen[who])) if who in chosen else set()
            missing.append(sorted(ACTIONS[a] for a in gone) or "")
        # Microsoft records nothing done in a room's or equipment's mailbox, whatever its settings say.
        no_room = m.get("RecipientTypeDetails") not in ("UserMailbox", "SharedMailbox")
        if off or no_room:
            missing = [""] * len(BY_DEFAULT)
        what = "Nothing" if off or no_room else "Its own list" if chosen else "The usual actions"
        table.add([*_row_start(known, m), what, *missing], person=_person(known, m))
    if off:
        table.intro = "Mailbox auditing is turned off for the whole organisation, so nothing here is recorded."
    known.mark(table, {"users": ("Account",)})
    return table


# -- Legal holds -----------------------------------------------------------------------------------

DELAYED = "A hold was taken off in the last 30 days"
LABELLED = "Something in it has a retention label"


@source(
    "mailbox-legal-holds",
    "Legal holds, and who placed them",
    "When each legal hold started, who placed it and when it ends, and what still stops a mailbox being deleted.",
    ("mailboxes", "users"),
    needs=BOTH,
    staff_only=True,
)
def mailbox_legal_holds(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    found = boxes_with_details(snap, out)
    if found is None:
        return
    known, boxes = found
    names = Names(known)
    holds = Section(
        "Legal holds",
        ["Mailbox", "Type", "Account", "On hold since", "Placed by", "They can still sign in", "Mail kept for"]
        + ["Items over that age"],
        empty="No mailbox is on legal hold.",
    )
    waiting = Section(
        "Mailboxes that can't be deleted yet",
        ["Mailbox", "Type", "Account", "Why"],
        empty="Nothing is stopping a mailbox being deleted, other than a legal hold.",
    )
    for m in boxes:
        if m.get("LitigationHoldEnabled") is True:
            owner, days = as_text(m.get("LitigationHoldOwner")), days_of(m.get("LitigationHoldDuration"))
            box = names.boxes.get(owner.lower())
            by = known.of(box) or next(
                (u for u in known.users.values() if as_text(u.get("userPrincipalName")).lower() == owner.lower()), None
            )
            holds.add(
                [
                    *_row_start(known, m),
                    iso_day(m.get("LitigationHoldDate")) or NOT_KNOWN,
                    as_text((by or {}).get("userPrincipalName")) or owner or NOT_KNOWN,
                    NOT_KNOWN if by is None else yes(by.get("accountEnabled")),
                    f"{days} days" if days is not None else "Ever",
                    "Let go" if days is not None else "Kept",
                ],
                person=_person(known, m),
            )
        delay = m.get("DelayHoldApplied") is True or m.get("DelayReleaseHoldApplied") is True
        if why := [w for w, is_so in ((DELAYED, delay), (LABELLED, m.get("ComplianceTagHoldApplied"))) if is_so]:
            waiting.add([*_row_start(known, m), why], person=_person(known, m))
    for table in (holds, waiting):
        known.mark(table, {"users": ("Account",)})
    out.sections = [holds, waiting]


# -- Archives --------------------------------------------------------------------------------------


@source(
    "mail-archives",
    "Every archive mailbox",
    "How big each archive is, whether anything goes into it, and whether it can grow without a limit.",
    ("mailboxes", "mailbox_usage", "users"),
    needs=BOTH,
)
def mail_archives(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    found = boxes_with_details(snap, out)
    if found is None:
        return
    known, boxes = found
    sizes = {s["_id"]: s for s in snap.objects("mailbox_usage", "archive_size") or []}
    org = (snap.objects("mailboxes", "mail_settings") or [{}])[0]
    everyone = org.get("AutoExpandingArchiveEnabled")
    table = Section(
        "Every archive",
        ["Mailbox", "Type", "Account", "Archive size", "Items", "Limit", "Used", "Grows by itself", "Tidy-up policy"],
        empty="No mailbox has an archive.",
        drifts=("Archive size", "Items", "Used"),
        about=("Mailbox",),
    )
    for m in boxes:
        if m.get("ArchiveStatus") in (None, "", "None"):
            continue
        held, items = (sizes.get(m["_id"]) or {}).get("totalBytes"), (sizes.get(m["_id"]) or {}).get("itemCount")
        grows = "Yes" if everyone is True or m.get("AutoExpandingArchiveEnabled") is True else "No"
        limit = size_bytes(m.get("ArchiveQuota"))
        table.add(
            [
                *_row_start(known, m),
                _size(held) if held is not None else NOT_KNOWN,
                items if isinstance(items, int) else NOT_KNOWN,
                "Grows" if grows == "Yes" else _size(limit) if limit else "",
                f"{round(100 * held / limit)}%" if grows == "No" and limit and isinstance(held, int) else "",
                grows,
                as_text(m.get("RetentionPolicy")) or "None",
            ],
            person=_person(known, m),
        )
    known.mark(table, {"users": ("Account",)})
    out.sections = [table]


# -- Access left behind ----------------------------------------------------------------------------


@source(
    "mailbox-access-left",
    "Mailbox access held by deleted accounts",
    "Entries that name an account which is gone. Exchange shows only its old identifier.",
    ("mailboxes",),
    needs=("reports.email",),
)
def mailbox_access_left(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if _ready(snap, out, "mailboxes", "mailbox", NOT_COLLECTED) is None:
        return
    found = snap.objects("mailboxes", "mailbox_permission_deleted")
    if not found and snap.objects("mailboxes", "gone_mailbox_status") is None:
        out.unavailable = NOT_YET
        return
    boxes = {m["_id"]: m for m in snap.objects("mailboxes", "mailbox") or []}
    table = Section(
        "Access held by deleted accounts",
        ["Mailbox", "Type", "Access", "Old identifier"],
        empty="No deleted account is left with access to a mailbox.",
        about=("Mailbox", "Old identifier"),
    )
    for r in sorted(found or [], key=lambda r: (as_text(r.get("mailbox")).lower(), as_text(r.get("account")))):
        box = boxes.get(as_text(r.get("mailboxId")))
        words = {"FullAccess": "Open it", "SendAs": "Send as it"}
        rights = [words.get(x, x) for x in mp.text_list(r.get("rights"))]
        kind = _kind(box.get("RecipientTypeDetails")) if box else ""
        table.add([as_text(r.get("mailbox")), kind, rights, as_text(r.get("account"))])
    out.sections = [table]


# -- Mailboxes that are gone -----------------------------------------------------------------------

RECOVER_DAYS = 30  # how long Exchange keeps a deleted mailbox


@source(
    "mailboxes-gone",
    "Deleted and inactive mailboxes",
    "Deleted mailboxes that can still be brought back, and leavers' mail that a hold keeps without a licence.",
    ("mailboxes",),
    needs=("reports.email",),
    dated=False,
)
def mailboxes_gone(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if _ready(snap, out, "mailboxes", "mailbox", NOT_COLLECTED) is None:
        return
    status = (snap.objects("mailboxes", "gone_mailbox_status") or [None])[0]
    if status is None:
        out.unavailable = "Deleted mailboxes haven't been read yet. The next collection of Mailboxes reads them."
        return
    read, cut = status.get("read") or {}, status.get("cut") or {}

    def none(kind: str, words: str) -> str:
        return words if read.get(kind) else "Not known: Exchange didn't give this list last time."

    deleted = Section(
        "Deleted mailboxes",
        ["Mailbox", "Address", "Type", "Deleted", "Days left"],
        empty=none("deleted_mailbox", "No deleted mailbox is waiting to be brought back."),
        about=("Mailbox", "Address"),
    )
    for m in snap.objects("mailboxes", "deleted_mailbox") or []:
        when = parse_ts(m.get("WhenSoftDeleted"))
        left = max((when + timedelta(days=RECOVER_DAYS) - now).days, 0) if when else NOT_KNOWN
        if when and when + timedelta(days=RECOVER_DAYS) < now:
            continue  # gone for good since it was read
        name, address = as_text(m.get("DisplayName")), as_text(m.get("PrimarySmtpAddress"))
        kind = _kind(m.get("RecipientTypeDetails"))
        deleted.add([name or address, address, kind, when.date().isoformat() if when else NOT_KNOWN, left])
    inactive = Section(
        "Inactive mailboxes",
        ["Mailbox", "Address", "Type", "Became inactive", "Kept by"],
        empty=none("inactive_mailbox", "No leaver's mail is kept without a licence."),
        about=("Mailbox", "Address"),
    )
    for m in snap.objects("mailboxes", "inactive_mailbox") or []:
        holds = mp.text_list(m.get("InPlaceHolds"))
        why = [
            words
            for words, is_so in (
                ("Legal hold", m.get("LitigationHoldEnabled") is True),
                # Said together, as "Mailbox holds and archiving" does: this list can be sent.
                (
                    "Retention policy or eDiscovery hold",
                    any(h.startswith(("mbx", "skp", "grp", "UniH")) for h in holds),
                ),
                ("Retention label", m.get("ComplianceTagHoldApplied") is True),
                ("A hold just taken off", m.get("DelayHoldApplied") is True),
            )
            if is_so
        ]
        name, address = as_text(m.get("DisplayName")), as_text(m.get("PrimarySmtpAddress"))
        kind = _kind(m.get("RecipientTypeDetails"))
        since = iso_day(m.get("WhenSoftDeleted")) or NOT_KNOWN
        inactive.add([name or address, address, kind, since, why or "The whole organisation's policy"])
    for kind, table in (("deleted_mailbox", deleted), ("inactive_mailbox", inactive)):
        if cut.get(kind):
            table.intro = f"The newest of {cut[kind]:,}: the rest aren't kept."
    out.sections = [deleted, inactive]


UNUSED_DAYS = 90


# -- Shared mailboxes nobody uses ------------------------------------------------------------------


@source(
    "shared-mailbox-use",
    "When each shared mailbox was last used",
    "Microsoft's last activity on each shared, room and equipment mailbox, beside who can open it.",
    ("m365_usage", "mailboxes", "mailbox_usage", "users", "groups", "distribution_lists"),
    needs=BOTH,
)
def shared_mailbox_use(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if _ready(snap, out, "mailboxes", "mailbox", NOT_COLLECTED) is None:
        return
    status = (snap.objects("m365_usage", "usage_status") or [{}])[0]
    read = (status.get("read") or {}).get("mailboxes")
    if status.get("concealed"):
        out.unavailable = "Microsoft hides names in this client's usage reports, so mailboxes can't be told apart."
        return
    if read is not True:
        out.unavailable = "Microsoft's mailbox usage report hasn't been read yet." if read is None else (
            "Microsoft's mailbox usage report couldn't be read last time."
        )  # fmt: skip
        return
    known = _Known(snap)
    access = _Access(known)
    last = {u["_id"]: u for u in snap.objects("m365_usage", "shared_mailbox_usage") or []}
    sizes = {s.get("mailboxId"): s for s in snap.objects("mailbox_usage", "mailbox_size") or []}
    table = Section(
        "Shared mailboxes by last use",
        ["Mailbox", "Type", "In use", "Last used", "Size", "People who can open it"],
        empty="No shared mailboxes.",
        drifts=("Size", "Last used"),
        about=("Mailbox",),
    )
    for m in sorted(known.boxes, key=lambda m: as_text(m.get("PrimarySmtpAddress")).lower()):
        if m.get("RecipientTypeDetails") == "UserMailbox":
            continue
        use = last.get(m["_id"])
        used = parse_ts((use or {}).get("lastActivity"))
        made = parse_ts(m.get("WhenMailboxCreated"))
        if use is None:
            in_use, when = NOT_KNOWN, NOT_KNOWN  # too new for the report, or left out of it
        elif used:
            in_use, when = "Yes" if (now - used).days <= UNUSED_DAYS else "No", used.date().isoformat()
        else:
            in_use, when = "New" if made and (now - made).days <= UNUSED_DAYS else "No", "Never"
        opened = len(access.openers(m["_id"])) if access.read(m["_id"]) else NOT_KNOWN
        size = _size((sizes.get(m["_id"]) or {}).get("totalBytes"))
        table.add(
            [as_text(m.get("PrimarySmtpAddress")), _kind(m.get("RecipientTypeDetails")), in_use, when, size, opened]
        )
    known.mark(table, {"mailbox_usage": ("Size",)})
    out.sections = [table]


# -- Time zone and language ------------------------------------------------------------------------


@source(
    "mailbox-region",
    "Each mailbox's time zone and language",
    "What Outlook on the web and invitations use, and which mailboxes aren't like the rest.",
    ("auto_replies", "mailboxes", "users"),
    needs=BOTH,
)
def mailbox_region(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if _ready(snap, out, "mailboxes", "mailbox", NOT_COLLECTED) is None:
        return
    found = snap.objects("auto_replies", "mailbox_region")
    if not found:
        out.unavailable = "Time zones and languages haven't been read yet. The next collection reads them."
        return
    known = _Known(snap)
    boxes = {m["_id"]: m for m in known.boxes} | {as_text(m.get("ExternalDirectoryObjectId")): m for m in known.boxes}
    usual = {f: _usual(r.get(f) for r in found) for f in ("timeZone", "language")}
    table = Section(
        "Time zone and language",
        ["Mailbox", "Type", "Account", "Time zone", "Language", "Like the rest"],
        empty="No mailboxes.",
    )
    for r in sorted(found, key=lambda r: as_text(r.get("mailbox")).lower()):
        m = boxes.get(as_text(r.get("mailboxId")))
        if m is None or m.get("RecipientTypeDetails") in SYSTEM_MAILBOX_TYPES:
            continue
        odd = [
            words
            for f, words in (("timeZone", "Another time zone"), ("language", "Another language"))
            if usual[f] and r.get(f) and r[f] != usual[f]
        ]
        unset = [w for f, w in (("timeZone", "No time zone set"), ("language", "No language set")) if not r.get(f)]
        table.add(
            [
                *_row_start(known, m),
                as_text(r.get("timeZone")) or "Not set",
                as_text(r.get("language")) or "Not set",
                [*odd, *unset] or "Yes",
            ],
            person=_person(known, m),
        )
    known.mark(table, {"users": ("Account",)})
    out.sections = [table]


def _usual(values: Iterable) -> str | None:
    """What more than half of the mailboxes that have one have, or None: with no usual one, none is odd."""
    count = Counter(v for v in values if v)
    if not count:
        return None
    value, n = count.most_common(1)[0]
    return value if n * 2 > count.total() else None
