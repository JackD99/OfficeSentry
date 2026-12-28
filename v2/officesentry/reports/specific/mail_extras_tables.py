"""The email lists read only once a client has been told (``collectors/mail_extras.py``): the block list, the people
protected by name, senders with a faked address and priority accounts. All for the MSP's own staff, and never emailed:
between them they say who was blocked, by whom, and whom an attacker would do best to pretend to be."""

from __future__ import annotations

from datetime import datetime

from ... import extra_data
from ... import mailprotection as mp
from ...collectors.mail_extras import (
    BLOCKED,
    ITEMS,
    KEY,
    LIMIT,
    PRIORITY,
    PROTECTED,
    SPOOFED,
    STATUS,
    part_of,
)
from ...devices import iso_day, parse_ts
from ...snapshot import TenantSnapshot
from ...text import listed, plural, verb
from ...values import as_text, to_int
from ..data_reports import DataReport, Section
from ..registry import source
from .mail_rules_tables import _in_use
from .mail_tables import BOTH, NO_EXCHANGE, NOT_KNOWN, _Known

ONLY_NEWEST = "Not known: only the newest reading of this is kept, so it can't be shown as it was."
UNREAD = {
    "failed": "Not known: Exchange didn't answer this last time.",
    "refused": "Not known: Exchange wouldn't let Office Sentry read this here.",
    "unsure": "Not known: the client's own domains haven't been read, so nobody can say who works there.",
}
ENTRY_KINDS = {"sender": "Sender", "url": "Link", "file": "File", "ip": "Server"}
PLURALS = {"sender": "senders", "url": "links", "file": "files", "ip": "servers"}


def _status(snap: TenantSnapshot, out: DataReport, kind: str) -> dict | None:
    """What was read of one list, or None after saying why there's nothing to show."""
    if why := extra_data.why_not(snap, ITEMS[kind], KEY):
        out.unavailable = why
        return None
    found = snap.objects(KEY, STATUS)
    status = (found or [None])[0]
    if found is None and KEY in snap.runs:
        out.unavailable = ONLY_NEWEST
    elif status is None:
        told = extra_data.keeps(snap.conn, snap.tenant["id"], ITEMS[kind])
        out.unavailable = extra_data.NEXT if told else extra_data.OFF
    elif status.get("available") is False:
        out.unavailable = NO_EXCHANGE
    else:
        return status
    return None


def _rows(snap: TenantSnapshot, status: dict, kind: str) -> tuple[list[dict], str]:
    """(the rows of a list, why there are none to be had)."""
    state = (status.get("parts") or {}).get(kind)
    if state != "read":
        return [], UNREAD.get(state, UNREAD["failed"])
    rows = snap.objects(KEY, kind)
    return ([], ONLY_NEWEST) if rows is None else (rows, "")


class _Accounts:
    """The accounts behind the client's own addresses, by any address each mailbox answers to."""

    def __init__(self, known: _Known):
        self.known = known
        self.boxes: dict[str, dict] = {}
        for m in known.boxes:
            for address in (*(m.get("OtherAddresses") or ()), m.get("PrimarySmtpAddress")):
                self.boxes[as_text(address).lower()] = m
        self.users = {as_text(u.get("userPrincipalName")).lower(): u for u in known.users.values()}

    def of(self, address: str) -> dict | None:
        return self.known.of(self.boxes.get(address)) or self.users.get(address)


def _cut(status: dict, kind: str) -> str:
    most = (status.get("cut") or {}).get(kind)
    return f"There are {most:,} of these, and only the first {LIMIT:,} are kept." if most else ""


# With no number in it, because a page about every client shows it once over all their rows. A library page keeps only
# an intro that says the rows aren't all there is (``judge.LIMIT``), which "isn't known" does.
OWN_ONLY = "Only the client's own people. Who else is listed isn't known here."


def _none(status: dict, kind: str, words: str) -> str:
    """What an empty list says, with how many people from outside are on it."""
    n = to_int((status.get("outside") or {}).get(kind))
    return f"{words} {plural(n, 'person', 'people')} from outside {verb(n, 'is', 'are')} listed." if n else words


@source(
    "mail-block-list",
    "What's on the email block list",
    "Every sender, link, file and server blocked for the whole organisation, who added it and when it ends.",
    (KEY,),
    needs=("reports.email",),
    staff_only=True,
)
def mail_block_list(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (status := _status(snap, out, BLOCKED)) is None:
        return
    parts = status.get("parts") or {}
    missing = [kind for kind in ENTRY_KINDS if parts.get(part_of(kind)) != "read"]
    unread = UNREAD["refused" if all(parts.get(part_of(k)) == "refused" for k in missing) else "failed"]
    table = Section(
        "On the block list",
        ["Entry", "Kind", "Added by", "Ends"],
        empty=unread if missing else "Nothing is on the block list.",
        intro=_cut(status, BLOCKED),
        filter_columns=("Kind",),
    )
    if (rows := snap.objects(KEY, BLOCKED)) is None:
        table.empty = ONLY_NEWEST
    elif missing:
        out.notes.append(f"Blocked {listed([PLURALS[k] for k in missing])} couldn't be read, so there may be more.")
    for r in rows or []:
        ends = parse_ts(r.get("expires"))
        if ends and ends < now:
            continue
        kind = ENTRY_KINDS.get(as_text(r.get("kind")), NOT_KNOWN)
        ending = iso_day(r.get("expires")) or "Never"
        table.add([as_text(r.get("value")), kind, as_text(r.get("by")) or NOT_KNOWN, ending])
    out.sections = [table]


SWITCHED_OFF = "Protection by name is off in this policy"


def _protecting(snap: TenantSnapshot) -> dict[str, tuple[str, str]]:
    """Whether each phishing policy does anything for the people it names, and why not: it has to be in use, with that
    protection on."""
    parts, found = mp.parts(snap), {}
    if parts.get("anti_phish") != "read":
        return found
    for p in mp.policies(snap, "anti_phish"):
        on = p.get("EnableTargetedUserProtection")
        used = _in_use(snap, p, parts)
        if on is False and used[0] != "No":
            used = ("No", SWITCHED_OFF)
        elif on is not True and used[0] == "Yes":
            used = (NOT_KNOWN, "")
        found[as_text(p.get("Name"))] = used
    return found


@source(
    "mail-impersonation-people",
    "People protected from impersonation",
    "The client's own people whose name and address phishing policies watch for in mail from anybody else.",
    (KEY, "mail_protection", "mailboxes", "users"),
    needs=BOTH,
    staff_only=True,
)
def mail_impersonation_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (status := _status(snap, out, PROTECTED)) is None:
        return
    rows, unread = _rows(snap, status, PROTECTED)
    known, protecting = _Known(snap), _protecting(snap)
    accounts = _Accounts(known)
    names = {as_text(p.get("Name")): mp.policy_name(p) for p in mp.policies(snap, "anti_phish")}
    table = Section(
        "People protected by name",
        ["Person", "Protected as", "Account", "Policy", "Working", "Why"],
        empty=unread or _none(status, PROTECTED, "No policy protects any of the client's own people by name."),
        intro=" ".join(filter(None, (OWN_ONLY, _cut(status, PROTECTED)))),
        filter_columns=("Policy",),
    )
    for r in rows:
        address, policy = as_text(r.get("address")), as_text(r.get("policy"))
        user = accounts.of(address)
        table.add(
            [
                address,
                as_text(r.get("name")),
                known.account(user),
                names.get(policy, policy),
                *protecting.get(policy, (NOT_KNOWN, "")),
            ],
            person=user["_id"] if user else None,
        )
    known.mark(table, {"users": ("Account",), "mail_protection": ("Working",)})
    out.sections = [table]


@source(
    "mail-spoofing-senders",
    "Senders using a faked address",
    "Who sends as one of the client's domains, or as somebody else's, and whether Microsoft let it in.",
    (KEY,),
    needs=("reports.email",),
    staff_only=True,
)
def mail_spoofing_senders(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (status := _status(snap, out, SPOOFED)) is None:
        return
    rows, unread = _rows(snap, status, SPOOFED)
    whose = {"internal": "The client's own", "external": "Somebody else's"}
    let_in = {"allow": "Yes", "allowed": "Yes", "block": "No", "blocked": "No"}
    table = Section(
        "Senders using a faked address",
        ["Shown as", "Whose address", "Really from", "Messages", "Let in", "Last seen"],
        empty=unread or "Microsoft has noticed nobody using a faked address lately.",
        intro=" ".join(
            filter(
                None,
                (
                    "What Microsoft has noticed in the last 30 days at most. Some are real services nobody has set up "
                    "to send for the client, such as a newsletter.",
                    _cut(status, SPOOFED),
                ),
            )
        ),
        filter_columns=("Whose address", "Let in"),
        compare=False,
    )
    for r in rows:
        table.add(
            [
                as_text(r.get("shown")),
                whose.get(as_text(r.get("whose")).lower(), NOT_KNOWN),
                as_text(r.get("from")) or NOT_KNOWN,
                to_int(r.get("messages")) or 0,
                let_in.get(as_text(r.get("action")).lower(), NOT_KNOWN),
                as_text(r.get("seen")),
            ]
        )
    out.sections = [table]


@source(
    "mail-priority-accounts",
    "Priority accounts",
    "The client's own people marked as priority accounts, and whether they're protected from impersonation too.",
    (KEY, "mail_protection", "mailboxes", "users", "user_details", "admin_roles"),
    needs=BOTH,
    staff_only=True,
)
def mail_priority_accounts(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (status := _status(snap, out, PRIORITY)) is None:
        return
    rows, unread = _rows(snap, status, PRIORITY)
    known = _Known(snap)
    accounts = _Accounts(known)
    titles = {p["_id"]: as_text(p.get("jobTitle")) for p in snap.objects("user_details", "person") or []}
    (named, not_named), protecting = _rows(snap, status, PROTECTED), _protecting(snap)
    guarded: dict[str, set[str]] = {}
    for r in named:
        user = accounts.of(as_text(r.get("address")))
        working = protecting.get(as_text(r.get("policy")), (NOT_KNOWN, ""))[0]
        guarded.setdefault(user["_id"] if user else as_text(r.get("address")), set()).add(working)
    table = Section(
        "Priority accounts",
        ["Person", "Job title", "Account", "Admin roles", "Protected by name"],
        empty=unread or _none(status, PRIORITY, "None of the client's own people is a priority account."),
        intro=" ".join(filter(None, (OWN_ONLY, _cut(status, PRIORITY)))),
    )
    for r in rows:
        address = as_text(r.get("address"))
        user = known.users.get(as_text(r.get("id"))) or accounts.of(address)
        states = guarded.get(user["_id"] if user else address, set())
        safe = "Yes" if "Yes" in states else NOT_KNOWN if not_named or NOT_KNOWN in states else "No"
        table.add(
            [
                address,
                titles.get(user["_id"], "") if user else "",
                known.account(user),
                known.admin_roles(user),
                safe,
            ],
            person=user["_id"] if user else None,
        )
    known.mark(
        table,
        {"users": ("Account",), "user_details": ("Job title",), "admin_roles": ("Admin roles",)},
    )
    out.sections = [table]
