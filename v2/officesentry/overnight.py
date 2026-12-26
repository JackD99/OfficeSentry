"""What differed from one night's read to the next, from the state history (``state_history.steps``).

These are changes nobody wrote down: Office Sentry read something one night, read it again the next, and it wasn't the
same. So each says when it was noticed and when it was last read before that, and never who did it, or whether it
changed twice in between.

A change is only ever between two reads that both had an answer. What Microsoft didn't answer for isn't gone, and the
first time something is read it isn't new. Each ``Watch`` says how a read shows whether it had one.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import data_protection as dp
from . import domain_names, mailprotection, phone_numbers, state_history
from .authmethods import mfa_set_up, short_names
from .checks.sharing import SHARING_LEVELS
from .mailflow import inbox_rule_risk, is_external, mailbox_forwarding
from .times import ISO
from .values import as_text


class _Unread:
    """A value Microsoft didn't give that night. What it was before still stands."""

    def __repr__(self) -> str:
        return "unread"


UNREAD = _Unread()
EVERYTHING = ""  # the one part of something that's read whole


@dataclass
class Night:
    """One read of a data source: everything it held, and what's different."""

    at: str
    partial: bool
    held: dict[str, dict[str, object]]
    changed: dict[str, dict[str, object]]


@dataclass(frozen=True)
class Watch:
    """One kind of thing that's compared. ``make`` keeps what matters of it, as a dict. ``read`` gives the parts of the
    kind that a night had an answer for, and when each was read; ``part`` says which part an object is in."""

    kind: str
    make: Callable[[str, dict], dict]
    read: Callable[[Night], dict[str, str]] = lambda night: {} if night.partial else {EVERYTHING: night.at}
    part: Callable[[str, dict], str] = lambda object_id, made: EVERYTHING
    # Whether one that's missing some night says nothing, because each is a fact about something else, such as a
    # computer's antivirus. It's compared with what it last was when it's there again.
    stays: bool = False


@dataclass
class Noticed:
    """An object that wasn't what it was: ``was`` is None when it's new, ``now`` when it's gone."""

    at: str
    since: str
    id: str
    was: dict | None
    now: dict | None

    @property
    def any(self) -> dict:
        return self.now if self.now is not None else self.was

    def differs(self, *fields: str) -> Iterator[tuple[str, object, object]]:
        """(field, before, after) of each that was read both times and isn't the same."""
        if self.was is None or self.now is None:
            return
        for f in fields or self.now:
            was, now = self.was.get(f, UNREAD), self.now.get(f, UNREAD)
            if was is not UNREAD and now is not UNREAD and was != now:
                yield f, was, now


def nights(conn, tenant_id: int, collector: str, makes: dict[str, Callable], since: str, until: str) -> Iterator[Night]:
    held: dict[str, dict] = {kind: {} for kind in makes}
    for step in state_history.steps(conn, tenant_id, collector, makes, since, until):
        for kind, changed in step.changed.items():
            for object_id, made in changed.items():
                if made is None:
                    held[kind].pop(object_id, None)
                else:
                    held[kind][object_id] = made
        yield Night(step.at, step.partial, held, step.changed)


class _Follower:
    """Follows one kind from night to night."""

    def __init__(self, watch: Watch):
        self.watch = watch
        self.known: dict[str, dict] = {}  # each object as it was last read
        self.read_at: dict[str, str] = {}  # and when each part was
        self.waiting: set[str] = set()  # what may differ, in a part that hasn't been read since

    def take(self, night: Night) -> Iterator[Noticed]:
        kind, held = self.watch.kind, night.held[self.watch.kind]
        parts = self.watch.read(night)
        look, self.waiting = self.waiting | night.changed.get(kind, {}).keys(), set()
        for object_id in sorted(look):
            was, now = self.known.get(object_id), held.get(object_id)
            if was is None and now is None:
                continue
            part = self.watch.part(object_id, now if now is not None else was)
            if part not in parts:
                self.waiting.add(object_id)
                continue
            if now is None and self.watch.stays:
                continue
            if now is None:
                del self.known[object_id]
            else:
                if was is not None:
                    now = {f: was.get(f, UNREAD) if v is UNREAD else v for f, v in now.items()}
                self.known[object_id] = now
            if part in self.read_at and was != now:
                yield Noticed(parts[part], self.read_at[part], object_id, was, now)
        self.read_at.update(parts)


@dataclass
class Looked:
    """What came of comparing a data source's nights: the changes, and from and to when it was read."""

    found: dict[str, list[Noticed]]
    first: str = ""
    last: str = ""


def look(
    conn, tenant_id: int, collector: str, watches: Iterable[Watch], start: datetime, end: datetime, beside=()
) -> Looked:
    """Every change to these in the time, by kind, newest first. ``beside`` are kinds only read for what they say about
    the others: (kind, make)."""
    followers = [_Follower(w) for w in watches]
    makes = {w.watch.kind: w.watch.make for w in followers} | dict(beside)
    out = Looked({w.watch.kind: [] for w in followers})
    for night in nights(conn, tenant_id, collector, makes, start.strftime(ISO), end.strftime(ISO)):
        out.first, out.last = out.first or night.at, night.at
        for f in followers:
            out.found[f.watch.kind] += list(f.take(night))
    for found in out.found.values():
        found.reverse()
    return out


# -- How a read shows what it had an answer for ---------------------------------------------------


def whole(night: Night) -> dict[str, str]:
    """For what a run always reads all of, or fails."""
    return {EVERYTHING: night.at}


def _status(night: Night, kind: str) -> dict:
    return next(iter(night.held.get(kind, {}).values()), {})


def as_it_is(object_id: str, data) -> dict:
    return data if isinstance(data, dict) else {}


def by_part(kind: str, *parts: str) -> Callable[[Night], dict[str, str]]:
    """The parts a status object of this kind says were read; with ``parts``, the whole when all of those were."""

    def read(night: Night) -> dict[str, str]:
        states = _status(night, kind).get("parts")
        got = {p for p, state in states.items() if state == "read"} if isinstance(states, dict) else set()
        if parts:
            return {EVERYTHING: night.at} if got.issuperset(parts) else {}
        return dict.fromkeys(got, night.at)

    return read


def when(kind: str, test: Callable[[dict], bool]) -> Callable[[Night], dict[str, str]]:
    """The whole, when a status object of this kind says so."""
    return lambda night: {EVERYTHING: night.at} if night.held.get(kind) and test(_status(night, kind)) else {}


def by_mailbox(kind: str) -> Callable[[Night], dict[str, str]]:
    """Each mailbox, and when it was last read: a big client's take turns."""

    def read(night: Night) -> dict[str, str]:
        found = _status(night, kind).get("checkedAt")
        return {m: at for m, at in found.items() if isinstance(at, str)} if isinstance(found, dict) else {}

    return read


# -- Words ----------------------------------------------------------------------------------------

ADDED, GONE, CHANGED = "Added", "Gone", "Changed"
ON, OFF = "on", "off"
OUTSIDE = "Outside the company"


def onoff(value) -> object:
    return UNREAD if not isinstance(value, bool) else (ON if value else OFF)


def said(value) -> str:
    """A setting's value in words."""
    if value is None or value is UNREAD or value == "" or value == []:
        return ""
    if isinstance(value, bool):
        return ON if value else OFF
    if isinstance(value, list | tuple):
        return ", ".join(said(v) for v in value)
    if isinstance(value, dict):
        return "; ".join(f"{named(k)}: {said(v)}" for k, v in value.items() if said(v))
    return str(value)


def named(field: str) -> str:
    """ "BulkSpamAction" as "Bulk spam action"."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|_", " ", field).strip()
    return text[:1].upper() + text[1:].lower()


def settings(was: dict | None, now: dict | None, skip: Iterable[str] = ()) -> tuple[list[str], list[str]]:
    """The settings that differ, as they were and as they are: a line each."""
    before, after = [], []
    for f in dict.fromkeys((*(was or {}), *(now or {}))):
        old, new = (was or {}).get(f), (now or {}).get(f)
        if f in skip or old == new or old is UNREAD or new is UNREAD:
            continue
        if isinstance(old, list) and isinstance(new, list):  # only what came and went, of a long list
            old, new = [v for v in old if v not in new], [v for v in new if v not in old]
            if not old and not new:
                continue
        before.append(f"{named(f)}: {said(old) or 'not set'}")
        after.append(f"{named(f)}: {said(new) or 'not set'}")
    return before, after


def came_and_went(was, now) -> tuple[list, list]:
    """(what's in ``now`` and wasn't, what was and isn't) of two lists, nothing when either wasn't read."""
    if was is UNREAD or now is UNREAD or was is None or now is None:
        return [], []
    return [v for v in now if v not in was], [v for v in was if v not in now]


def _texts(value) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


# -- Mailboxes ------------------------------------------------------------------------------------

MAILBOX_ADDED, MAILBOX_GONE, MAILBOX_TYPE = "Mailbox added", "Mailbox gone", "Type changed"
FORWARDING_ON, FORWARDING_MOVED, FORWARDING_OFF = "Forwarding started", "Forwarding changed", "Forwarding stopped"
HOLD_ON, HOLD_OFF = "Hold switched on", "Hold switched off"
ARCHIVE_ON, ARCHIVE_OFF = "Archive switched on", "Archive switched off"
WAY_ON, WAY_OFF = "Way in switched on", "Way in switched off"
ACCESS_GIVEN, ACCESS_TAKEN = "Access given", "Access taken away"
OPENS, SENDS_AS, SENDS_FOR = "Open the mailbox", "Send as it", "Send on its behalf"
MAILBOX_TYPES = {
    "UserMailbox": "Person",
    "SharedMailbox": "Shared",
    "RoomMailbox": "Room",
    "EquipmentMailbox": "Equipment",
}
WAYS_IN = {
    "PopEnabled": "POP",
    "ImapEnabled": "IMAP",
    "SmtpClientAuthenticationDisabled": "Sending with a password (SMTP)",
    "ActiveSyncEnabled": "Phone mail (ActiveSync)",
    "EwsEnabled": "Other programs (EWS)",
    "MAPIEnabled": "Outlook on a computer",
    "OWAEnabled": "Outlook on the web",
}


def _mailbox(object_id: str, m: dict) -> dict:
    archive = m.get("ArchiveStatus")
    return {
        "address": m.get("PrimarySmtpAddress") or m.get("DisplayName") or object_id,
        "type": MAILBOX_TYPES.get(m.get("RecipientTypeDetails"), as_text(m.get("RecipientTypeDetails"))),
        # Compared as it's set: the address it stands for is looked up each night, and that can fail.
        "forwards": m.get("ForwardingAddress") or m.get("ForwardingSmtpAddress") or "",
        "to": mailbox_forwarding(m) or "",
        "litigation": onoff(m.get("LitigationHoldEnabled")),
        "holds": sorted(_texts(m.get("InPlaceHolds"))) if isinstance(m.get("InPlaceHolds"), list) else UNREAD,
        "archive": UNREAD if not isinstance(archive, str) else (OFF if archive == "None" else ON),
        "on_behalf": _texts(m.get("GrantSendOnBehalfTo")),
    }


def _ways_in(object_id: str, m: dict) -> dict:
    out = {"address": m.get("PrimarySmtpAddress") or object_id}
    for f in WAYS_IN:
        value = m.get(f)
        if f == "SmtpClientAuthenticationDisabled" and isinstance(value, bool):
            value = not value
        out[f] = onoff(value)
    return out


MAILBOXES = (
    Watch("mailbox", _mailbox, whole),
    Watch("cas_mailbox", _ways_in, whole, stays=True),
)
MAILBOX_ACCESS = (
    Watch("mailbox", _mailbox, whole),
    Watch("mailbox_permission", as_it_is, by_mailbox("mailbox_permission_coverage"), lambda i, p: p.get("mailboxId")),
    Watch("send_as", as_it_is, whole),
)
MAILBOX_ACCESS_BESIDE = (("mailbox_permission_coverage", as_it_is),)


def mailbox_changes(looked: Looked, ours: set[str]) -> Iterator[tuple[Noticed, str, str, list | str, list | str, str]]:
    """(the night, change, mailbox, before, after, why it stands out)."""
    for n in looked.found["mailbox"]:
        who = n.any["address"]
        if n.was is None:
            yield n, MAILBOX_ADDED, who, "", n.now["type"], ""
        elif n.now is None:
            yield n, MAILBOX_GONE, who, n.was["type"], "", ""
        if n.now is None:
            continue
        for _, old, new in n.differs("type"):
            yield n, MAILBOX_TYPE, who, old, new, ""
        if n.now["forwards"] and (n.was is None or n.now["forwards"] != n.was["forwards"]):
            old = n.was["to"] if n.was else ""
            change = FORWARDING_MOVED if old else FORWARDING_ON
            yield n, change, who, old, n.now["to"], OUTSIDE if ours and is_external(n.now["to"], ours) else ""
        elif n.was and n.was["forwards"] and not n.now["forwards"]:
            yield n, FORWARDING_OFF, who, n.was["to"], "", ""
        for _, old, new in n.differs("litigation"):
            yield n, HOLD_ON if new == ON else HOLD_OFF, who, f"Litigation hold: {old}", f"Litigation hold: {new}", ""
        for _, old, new in n.differs("holds"):
            if len(old) != len(new):
                change = HOLD_ON if len(new) > len(old) else HOLD_OFF
                yield n, change, who, f"Other holds: {len(old)}", f"Other holds: {len(new)}", ""
        for _, old, new in n.differs("archive"):
            yield n, ARCHIVE_ON if new == ON else ARCHIVE_OFF, who, old, new, ""
    for n in looked.found["cas_mailbox"]:
        for change, value in ((WAY_ON, ON), (WAY_OFF, OFF)):
            ways = [(WAYS_IN[f], old) for f, old, new in n.differs(*WAYS_IN) if new == value]
            if ways:
                before, after = [f"{w}: {old}" for w, old in ways], [f"{w}: {value}" for w, _ in ways]
                yield n, change, n.any["address"], before, after, ""


def access_changes(looked: Looked) -> Iterator[tuple[Noticed, str, str, str, str]]:
    """(the night, change, who has the access, to which mailbox, what it lets them do)."""
    for n in looked.found["mailbox_permission"]:
        if n.was is None or n.now is None:
            change = ACCESS_GIVEN if n.was is None else ACCESS_TAKEN
            yield n, change, as_text(n.any.get("User")), as_text(n.any.get("mailbox")), OPENS
    for n in looked.found["send_as"]:
        if n.was is None or n.now is None:
            change = ACCESS_GIVEN if n.was is None else ACCESS_TAKEN
            yield n, change, as_text(n.any.get("Trustee")), as_text(n.any.get("Identity")), SENDS_AS
    for n in looked.found["mailbox"]:
        for _, old, new in n.differs("on_behalf"):
            came, went = came_and_went(old, new)
            for change, people in ((ACCESS_GIVEN, came), (ACCESS_TAKEN, went)):
                for person in people:
                    yield n, change, person, n.now["address"], SENDS_FOR


# -- Inbox rules, phones and distribution lists ------------------------------------------------------

RULE_ADDED, RULE_GONE, RULE_CHANGED = "Rule added", "Rule gone", "Rule changed"
RULE_ON, RULE_OFF = "Rule switched on", "Rule switched off"
SENDS_OUT, HIDES = "Sends mail outside", "Hides or deletes mail"
PHONE_ADDED, PHONE_GONE = "Phone added", "Phone gone"
PHONE_STATE = "Allowed or blocked"
LIST_ADDED, LIST_GONE = "List added", "List gone"
JOINED, LEFT = "Joined", "Left"
OWNER_ADDED, OWNER_GONE = "Owner added", "Owner removed"
OPENED, CLOSED = "Opened to outside senders", "Closed to outside senders"
LIST_MEMBERS_KEPT = 200  # as the collector keeps: a longer list's people can't be compared

INBOX_RULES = (
    Watch("inbox_rule", as_it_is, by_mailbox("inbox_rule_coverage"), lambda i, r: r.get("mailboxId")),
)  # fmt: skip
INBOX_RULES_BESIDE = (("inbox_rule_coverage", as_it_is),)


def _phone(object_id: str, d: dict) -> dict:
    names = (d.get("FriendlyName"), d.get("DeviceModel"), d.get("DeviceType"))
    return {
        "mailbox": d.get("mailbox") or as_text(d.get("ownerName")),
        "phone": next((n for n in names if isinstance(n, str) and n), "Phone"),
        "app": as_text(d.get("ClientType")),
        "state": d.get("DeviceAccessState") or UNREAD,
        "gone": d.get("mailboxGone") is True,
    }


def _list(object_id: str, d: dict) -> dict:
    members = d.get("members")
    known = d.get("membersRead") is not False and isinstance(members, list) and len(members) < LIST_MEMBERS_KEPT
    asks = d.get("RequireSenderAuthenticationEnabled")
    return {
        "name": d.get("DisplayName") or d.get("PrimarySmtpAddress") or object_id,
        "address": as_text(d.get("PrimarySmtpAddress")),
        "members": sorted({m.get("address") or m.get("name") or "" for m in members} - {""}) if known else UNREAD,
        "owners": sorted(_texts(d.get("ManagedBy"))),
        "open": not asks if isinstance(asks, bool) else UNREAD,
    }


PHONES = (Watch("mobile_device", _phone, whole),)
LISTS = (Watch("distribution_list", _list, whole),)


def _switched(rule: dict) -> bool:
    return rule.get("isEnabled") is not False


def rule_changes(looked: Looked, ours: set[str], does: Callable[[dict], str]) -> Iterator[tuple]:
    """(the night, change, mailbox, rule, before, after, why it stands out)."""
    for n in looked.found["inbox_rule"]:
        old, new = (does(r) if r is not None else "" for r in (n.was, n.now))
        if n.was is None or n.now is None:
            change = RULE_ADDED if n.was is None else RULE_GONE
        elif _switched(n.was) != _switched(n.now):
            change = RULE_ON if _switched(n.now) else RULE_OFF
        elif old != new:
            change = RULE_CHANGED
        else:
            continue  # its order, or an address written another way
        risk = inbox_rule_risk(n.any, ours)
        why = SENDS_OUT if ours and risk.external else (HIDES if risk.hides else "")
        yield n, change, as_text(n.any.get("mailbox")), as_text(n.any.get("displayName")), old, new, why


def phone_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, change, mailbox, phone, mail app, before, after)."""
    for n in looked.found["mobile_device"]:
        who = (n.any["mailbox"], n.any["phone"], n.any["app"])
        if n.was is None or n.now is None:
            state = said(n.any["state"])
            yield n, PHONE_ADDED if n.was is None else PHONE_GONE, *who, *(("", state) if n.now else (state, ""))
        for _, old, new in n.differs("state"):
            yield n, PHONE_STATE, *who, old, new


def list_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, change, list, its address, who)."""
    for n in looked.found["distribution_list"]:
        which = (n.any["name"], n.any["address"])
        if n.was is None or n.now is None:
            yield n, LIST_ADDED if n.was is None else LIST_GONE, *which, []
            continue
        for field, came_word, went_word in (("members", JOINED, LEFT), ("owners", OWNER_ADDED, OWNER_GONE)):
            came, went = came_and_went(n.was[field], n.now[field])
            if came:
                yield n, came_word, *which, came
            if went:
                yield n, went_word, *which, went
        for _, _, new in n.differs("open"):
            yield n, OPENED if new else CLOSED, *which, []


# -- Mail protection ------------------------------------------------------------------------------

MAIL_RULE, CONNECTOR = "Mail flow rule", "Connector"
SENDER_LISTS = {"AllowedSenderDomains": "Domain", "AllowedSenders": "Sender"}
ALLOWED, NOT_ALLOWED = "Allowed", "No longer allowed"
ALLOW_KINDS = {"sender": "Sender", "url": "Link", "file": "File", "ip": "Address"}
_WRITTEN = ("WhenChanged", "Guid", "Name", "kind", "direction")  # says that something changed, not what

_PROTECTION = by_part("mail_protection_status")
MAIL_PROTECTION = (
    Watch("protection_policy", as_it_is, _PROTECTION, lambda i, p: as_text(p.get("kind"))),
    Watch("transport_rule", as_it_is, _PROTECTION, lambda i, r: "rules"),
    Watch("connector", as_it_is, _PROTECTION, lambda i, c: "connectors"),
)
MAIL_PROTECTION_BESIDE = (("mail_protection_status", as_it_is),)
ALLOWS = (
    Watch("filter_allow", as_it_is, by_part("email_threats_status"), lambda i, a: f"list_{as_text(a.get('kind'))}"),
)  # fmt: skip
ALLOWS_BESIDE = (("email_threats_status", as_it_is),)


def protection_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, change, kind, name, before, after)."""
    for kind in ("protection_policy", "transport_rule", "connector"):
        for n in looked.found[kind]:
            what = {"transport_rule": MAIL_RULE, "connector": CONNECTOR}.get(kind) or mailprotection.KIND_TITLES.get(
                n.any.get("kind"), as_text(n.any.get("kind"))
            )
            name = as_text(n.any.get("Name"))
            if n.was is None or n.now is None:
                yield n, ADDED if n.was is None else GONE, what, name, *_policy_said(kind, n)
                continue
            before, after = settings(n.was, n.now, (*_WRITTEN, *SENDER_LISTS))
            if before or after:
                yield n, CHANGED, what, name, before, after


def _policy_said(kind: str, n: Noticed) -> tuple[list[str], list[str]]:
    if kind == "transport_rule":
        words = [*mailprotection.conditions(n.any), *mailprotection.actions(n.any)]
    elif kind == "connector":
        words = ["Mail coming in" if n.any.get("direction") == "in" else "Mail going out"]
    else:
        words = mailprotection.settings(n.any)
    return ([], words) if n.was is None else (words, [])


def allow_changes(policies: Looked, lists: Looked) -> Iterator[tuple]:
    """(the night, change, what kind of thing, what's let through, where that's set)."""
    for n in policies.found["protection_policy"]:
        where = as_text(n.any.get("Name"))
        for field, kind in SENDER_LISTS.items():
            was, now = (mailprotection.text_list((p or {}).get(field)) for p in (n.was, n.now))
            came, went = came_and_went(was, now)
            for change, values in ((ALLOWED, came), (NOT_ALLOWED, went)):
                for value in values:
                    yield n, change, kind, value, f"Anti-spam policy {where}"
    for n in lists.found["filter_allow"]:
        if n.was is None or n.now is None:
            kind = ALLOW_KINDS.get(n.any.get("kind"), as_text(n.any.get("kind")))
            change = ALLOWED if n.was is None else NOT_ALLOWED
            yield n, change, kind, as_text(n.any.get("value")), "Tenant Allow/Block List"


# -- A domain's records and registration -----------------------------------------------------------

DOMAIN_RECORDS = {"mx": "MX", "spf": "SPF", "dmarc": "DMARC", "dkim": "DKIM", "mta_sts": "MTA-STS"}
MX, SPF, DMARC, DKIM, MTA_STS = DOMAIN_RECORDS.values()
REGISTRAR, NAME_SERVERS, RUNS_OUT = "Registrar", "Name servers", "Runs out"
DOMAIN_ADDED, DOMAIN_GONE = "Domain added", "Domain gone"


def _records(object_id: str, d: dict) -> dict:
    failed = set(_texts(d.get("failed")))
    dkim = d.get("dkim")
    out = {
        "mx": sorted(_texts(d.get("mx"))),
        "spf": as_text(d.get("spf")),
        "dmarc": as_text(d.get("dmarc")),
        "dkim": sorted(k for k, there in dkim.items() if there) if isinstance(dkim, dict) else UNREAD,
        "mta_sts": as_text(d.get("mta_sts_mode")) if d.get("transport_checked") else UNREAD,
    }
    # Any lookup that failed can be why another record is missing, such as the parent domain's.
    return {f: UNREAD if DOMAIN_RECORDS[f] in failed or d.get("errors") and not v else v for f, v in out.items()}


def _registration(object_id: str, d: dict) -> dict:
    if d.get("outcome") != domain_names.READ:
        return {"registrar": UNREAD, "servers": UNREAD, "expires": UNREAD}
    return {
        "registrar": as_text(d.get("registrar")) or UNREAD,
        "servers": sorted(_texts(d.get("nameServers"))) or UNREAD,
        "expires": as_text(d.get("expires")) or UNREAD,
    }


DNS = (Watch("domain", _records, whole, stays=True),)
REGISTRATIONS = (Watch("registration", _registration, whole),)


def record_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, which record, domain, before, after). A domain's first records aren't a change."""
    for n in looked.found["domain"]:
        for field, old, new in n.differs(*DOMAIN_RECORDS):
            yield n, DOMAIN_RECORDS[field], n.id, said(old) or "None", said(new) or "None"


def registration_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, what changed, domain, before, after)."""
    words = {"registrar": REGISTRAR, "servers": NAME_SERVERS, "expires": RUNS_OUT}
    for n in looked.found["registration"]:
        if n.was is None or n.now is None:
            yield n, DOMAIN_ADDED if n.was is None else DOMAIN_GONE, n.id, "", ""
        for field, old, new in n.differs(*words):
            yield n, words[field], n.id, said(old), said(new)


# -- Files, sites and teams -----------------------------------------------------------------------

LOOSER, TIGHTER, OTHER_CHANGE = "Looser", "Tighter", "Changed"
SITE_ADDED, SITE_GONE, SHARES_ON, SHARES_OFF = "Site added", "Site gone", "Outside sharing on", "Outside sharing off"
SITE_ADMIN, SITE_GUEST, SITE_ACCESS = "Site admin", "Guest", "Site access"
GAINED, LOST = "Gained", "Lost"
TEAM_ADDED, TEAM_GONE = "Team added", "Team gone"
CHANNEL_ADDED, CHANNEL_GONE = "Channel added", "Channel gone"
APP_ADDED, APP_GONE = "App added", "App removed"
SHARED_WITH = {"anyone": "Anyone with the link", "external": "Outside people", "organization": "Everybody here"}
NAMED = "Named colleagues"
FILES_KEPT = 20_000  # as the collector keeps: past it, a file missing from the list may only have been cut
# From the least open to the most.
_SHARING_ORDER = (
    "disabled",
    "existingExternalUserSharingOnly",
    "externalUserSharingOnly",
    "externalUserAndGuestSharing",
)
_SITE_KEPT = {"admins": 20, "guests": 50, "access": 60}  # as the collector keeps


def _shared(object_id: str, d: dict) -> dict:
    return {
        "name": as_text(d.get("name")),
        "where": as_text(d.get("site")),
        "with": SHARED_WITH.get(d.get("exposure"), NAMED),
        "people": len(_texts(d.get("externalPeople"))),
        "by": as_text(d.get("sharedBy")),
    }


def _site(object_id: str, d: dict) -> dict:
    group = d.get("group") if isinstance(d.get("group"), dict) else None
    lists = {
        "admins": [as_text(a.get("upn") or a.get("email") or a.get("name")) for a in d.get("admins") or []],
        "guests": _texts(d.get("guests")),
        "access": [" · ".join(as_text(a.get(k)) for k in ("who", "can")) for a in d.get("access") or []],
    }
    read = {
        "admins": d.get("userList") is True,
        # Some guests are only in the site's group, so both have to have been read.
        "guests": d.get("userList") is True and (group is None or d.get("memberCount") is not None),
        "access": d.get("libraryAccess") is True,
    }
    out = {f: sorted(set(v)) if read[f] and len(v) < _SITE_KEPT[f] else UNREAD for f, v in lists.items()}
    return out | {
        "name": d.get("name") or d.get("url") or object_id,
        "url": as_text(d.get("url")),
        "outside": d["externalSharing"] if isinstance(d.get("externalSharing"), bool) else UNREAD,
    }


def _team(object_id: str, d: dict) -> dict:
    channels, apps = d.get("channels"), d.get("apps")
    return {
        "name": as_text(d.get("displayName")),
        # By id, so a channel that was renamed isn't one gone and one added.
        "channels": {c.get("id"): as_text(c.get("name")) for c in channels} if isinstance(channels, list) else UNREAD,
        "apps": {a.get("appId"): as_text(a.get("name")) for a in apps} if isinstance(apps, list) else UNREAD,
    }


def _all_files(night: Night) -> dict[str, str]:
    whole_list = _status(night, "scan_status").get("available") is True and len(night.held["shared_item"]) < FILES_KEPT
    return {EVERYTHING: night.at} if whole_list else {}


SHARED_FILES = (Watch("shared_item", _shared, _all_files),)
SHARED_FILES_BESIDE = (("scan_status", as_it_is),)
SITES = (
    Watch("site", _site, when("access_status", lambda s: s.get("available") is True and s.get("complete") is True)),
)  # fmt: skip
SITES_BESIDE = (("access_status", as_it_is),)
TEAMS = (Watch("team", _team, whole),)
SHARING_RULES = (Watch("sharepoint_settings", as_it_is, whole, stays=True),)


def sharing_ended(looked: Looked) -> Iterator[tuple]:
    """(the night, the file, where it is, who could open it, how many outside people it named, who shared it)."""
    for n in looked.found["shared_item"]:
        if n.now is None:
            yield n, n.was["name"], n.was["where"], n.was["with"], n.was["people"], n.was["by"]


def site_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, change, site, its address)."""
    for n in looked.found["site"]:
        which = (n.any["name"], n.any["url"])
        if n.was is None or n.now is None:
            yield n, SITE_ADDED if n.was is None else SITE_GONE, *which
        for _, _, new in n.differs("outside"):
            yield n, SHARES_ON if new else SHARES_OFF, *which


def site_access_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, gained or lost, as what, who, site)."""
    for n in looked.found["site"]:
        for field, old, new in n.differs("admins", "guests", "access"):
            what = {"admins": SITE_ADMIN, "guests": SITE_GUEST, "access": SITE_ACCESS}[field]
            came, went = came_and_went(old, new)
            for change, found in ((GAINED, came), (LOST, went)):
                for who in found:
                    yield n, change, what, who, n.now["name"]


def team_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, change, team, the channel or app)."""
    for n in looked.found["team"]:
        if n.was is None or n.now is None:
            yield n, TEAM_ADDED if n.was is None else TEAM_GONE, n.any["name"], ""
        for field, old, new in n.differs("channels", "apps"):
            came_word, went_word = (CHANNEL_ADDED, CHANNEL_GONE) if field == "channels" else (APP_ADDED, APP_GONE)
            for change, one, other in ((came_word, new, old), (went_word, old, new)):
                for key, name in one.items():
                    if key not in other:
                        yield n, change, n.now["name"], name


def sharing_rule_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, looser, tighter or changed, the setting, before, after)."""
    for n in looked.found["sharepoint_settings"]:
        for field, old, new in n.differs():
            change, before, after = OTHER_CHANGE, said(old) or "Not set", said(new) or "Not set"
            if old is None or new is None:
                continue  # Microsoft left it out one night
            if field == "sharingCapability" and {old, new} <= set(_SHARING_ORDER):
                change = LOOSER if _SHARING_ORDER.index(new) > _SHARING_ORDER.index(old) else TIGHTER
                before, after = SHARING_LEVELS.get(old, old), SHARING_LEVELS.get(new, new)
            yield n, change, named(field), before, after


# -- Computers ------------------------------------------------------------------------------------

COMPUTER_ADDED, COMPUTER_GONE = "Joined Intune", "Left Intune"
MEETS, FAILS, COMPLIANCE = "Meets the rules again", "Stopped meeting the rules", "Compliance changed"
ENCRYPTED, NOT_ENCRYPTED = "Encryption on", "Encryption off"
ANTIVIRUS_ON, ANTIVIRUS_OFF = "Antivirus on", "Antivirus off"
REAL_TIME_ON, REAL_TIME_OFF = "Real-time protection on", "Real-time protection off"
TAMPER_ON, TAMPER_OFF = "Tamper protection on", "Tamper protection off"
COMPLIANT = {
    "compliant": "Meets the rules",
    "noncompliant": "Doesn't meet the rules",
    "inGracePeriod": "Time to put it right",
}
POLICY_KINDS = {
    "compliance_policy": "Compliance policy",
    "configuration_profile": "Configuration profile",
    "settings_policy": "Settings policy",
    "app_protection": "App protection policy",
}
_POLICY_PARTS = {
    "compliance_policy": "compliance",
    "configuration_profile": "configuration",
    "settings_policy": "settings",
    "app_protection": "app_protection",
}
WHO_CHANGED = "Who it's for changed"


def _computer(object_id: str, d: dict) -> dict:
    return {
        "name": d.get("deviceName") or object_id,
        "person": as_text(d.get("userPrincipalName")),
        "system": as_text(d.get("operatingSystem")),
        "compliance": COMPLIANT.get(d.get("complianceState"), UNREAD),
        "encrypted": d["isEncrypted"] if isinstance(d.get("isEncrypted"), bool) else UNREAD,
    }


def _antivirus(object_id: str, d: dict) -> dict:
    return {f: d[f] if isinstance(d.get(f), bool) else UNREAD for f in ("enabled", "realTime", "tamper")}


COMPUTERS = (Watch("managed_device", _computer, when("intune_status", lambda s: s.get("available") is True)),)
COMPUTERS_BESIDE = (("intune_status", as_it_is),)
ANTIVIRUS = (Watch("antivirus_state", _antivirus, whole, stays=True),)
DEVICE_POLICIES = tuple(
    Watch(kind, as_it_is, by_part("intune_policy_status", part)) for kind, part in _POLICY_PARTS.items()
)
DEVICE_POLICIES_BESIDE = (("intune_policy_status", as_it_is),)


def computer_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, change, computer, person, system, before, after)."""
    for n in looked.found["managed_device"]:
        which = (n.any["name"], n.any["person"], n.any["system"])
        if n.was is None or n.now is None:
            yield n, COMPUTER_ADDED if n.was is None else COMPUTER_GONE, *which, "", ""
        for _, old, new in n.differs("compliance"):
            good, bad = COMPLIANT["compliant"], COMPLIANT["noncompliant"]
            yield n, MEETS if new == good else (FAILS if new == bad else COMPLIANCE), *which, old, new
        for _, old, new in n.differs("encrypted"):
            yield n, ENCRYPTED if new else NOT_ENCRYPTED, *which, ON if old else OFF, ON if new else OFF


def antivirus_changes(looked: Looked) -> Iterator[tuple[Noticed, str, str]]:
    """(the night, change, the computer's id)."""
    words = {
        "enabled": (ANTIVIRUS_ON, ANTIVIRUS_OFF),
        "realTime": (REAL_TIME_ON, REAL_TIME_OFF),
        "tamper": (TAMPER_ON, TAMPER_OFF),
    }
    for n in looked.found["antivirus_state"]:
        for field, _, new in n.differs(*words):
            yield n, words[field][0 if new else 1], n.id


def policy_changes(looked: Looked, applies_to: Callable[[dict], object]) -> Iterator[tuple]:
    """(the night, change, kind of policy, its name, before, after)."""
    for kind, title in POLICY_KINDS.items():
        for n in looked.found[kind]:
            name = as_text(n.any.get("name"))
            if n.was is None or n.now is None:
                who = said(applies_to(n.any))
                yield n, ADDED if n.was is None else GONE, title, name, *(("", who) if n.was is None else (who, ""))
                continue
            before, after = settings(n.was.get("settings"), n.now.get("settings"))
            more = settings(n.was, n.now, ("settings", "assignments", "lastModifiedDateTime", "createdDateTime"))
            before, after = before + more[0], after + more[1]
            if before or after:
                yield n, CHANGED, title, name, before, after
            old, new = said(applies_to(n.was)), said(applies_to(n.now))
            if n.was.get("assignments") != n.now.get("assignments") and old != new:
                yield n, WHO_CHANGED, title, name, old, new
            elif not before and n.was.get("lastModifiedDateTime") != n.now.get("lastModifiedDateTime"):
                yield n, CHANGED, title, name, "", "Saved again. What changed isn't something Office Sentry reads."


# -- Intune's admins ------------------------------------------------------------------------------

BECAME_ADMIN, NO_LONGER_ADMIN = "Became an Intune admin", "No longer an Intune admin"


def _role_group(object_id: str, d: dict) -> dict:
    members = d.get("members")
    if isinstance(members, list):
        members = {m.get("id"): as_text(m.get("userPrincipalName") or m.get("displayName")) for m in members}
    return {"name": as_text(d.get("name")), "members": members if isinstance(members, dict) else UNREAD}


INTUNE_ADMINS = (
    Watch("intune_role_group", _role_group, when("intune_role_status", lambda s: s.get("state") == "read")),
)
INTUNE_ADMINS_BESIDE = (("intune_role_status", as_it_is),)


def intune_admin_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, change, person, the group that gives it). A group that starts to give a role, or stops, brings
    everybody in it along."""
    for n in looked.found["intune_role_group"]:
        old, new = ((side or {"members": {}})["members"] for side in (n.was, n.now))
        if old is UNREAD or new is UNREAD:
            continue
        for change, one, other in ((BECAME_ADMIN, new, old), (NO_LONGER_ADMIN, old, new)):
            for person, name in one.items():
                if person not in other:
                    yield n, change, name, n.any["name"]


# -- MFA, Secure Score, data rules and phone numbers ------------------------------------------------

MFA_ON, MFA_OFF, MFA_METHODS = "Set up MFA", "Lost MFA", "Methods changed"
POINTS_UP, POINTS_DOWN = "Points gained", "Points lost"
DATA_KINDS = {
    "dlp_policy": ("dlp_policies", "Data loss policy"),
    "dlp_rule": ("dlp_rules", "Data loss rule"),
    "sensitivity_label": ("labels", "Sensitivity label"),
    "label_policy": ("label_policies", "Label policy"),
    "auto_label_policy": ("auto_labels", "Automatic labelling"),
    "retention_policy": ("retention_policies", "Retention policy"),
    "retention_rule": ("retention_rules", "Retention rule"),
    "retention_label": ("retention_labels", "Retention label"),
    "alert_rule": ("alert_rules", "Alert rule"),
}
DATA_ON, DATA_OFF = "Switched on", "Switched off"
NUMBER_ADDED, NUMBER_GONE, NUMBER_MOVED = "Number added", "Number gone", "Given to someone else"


def _mfa(object_id: str, d: dict) -> dict:
    guest = as_text(d.get("userType")).lower() == "guest"
    return {
        "person": d.get("userPrincipalName") or d.get("displayName") or object_id,
        "ready": UNREAD if guest else bool(mfa_set_up(d)),
        "methods": UNREAD if guest else short_names(d),
    }


def _points(object_id: str, d: dict) -> dict:
    score = d.get("score")
    return {"score": score if isinstance(score, int | float) and not isinstance(score, bool) else UNREAD}


MFA = (Watch("mfa_registration", _mfa, whole, stays=True),)
SCORE = (Watch("secure_score_control", _points, whole, stays=True),)
DATA_RULES = tuple(
    Watch(kind, as_it_is, by_part("data_protection_status", part)) for kind, (part, _) in DATA_KINDS.items()
)
DATA_RULES_BESIDE = (("data_protection_status", as_it_is),)
NUMBERS = (
    Watch(
        "phone_number",
        lambda object_id, d: {f: d.get(f) for f in ("number", "target", "use")},
        when("phone_numbers_status", lambda s: s.get("state") == "read" and not s.get("cut")),
    ),
)
NUMBERS_BESIDE = (("phone_numbers_status", as_it_is),)


def mfa_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, change, person, methods before, methods after)."""
    for n in looked.found["mfa_registration"]:
        methods = next(n.differs("methods"), None)
        before, after = methods[1:] if methods else ([], [])
        for _, _, ready in n.differs("ready"):
            yield n, MFA_ON if ready else MFA_OFF, n.now["person"], before, after
            break
        else:
            if methods:
                yield n, MFA_METHODS, n.now["person"], before, after


def score_changes(looked: Looked) -> Iterator[tuple[Noticed, str, str, float, float]]:
    """(the night, change, Microsoft's name for the step, points before, points after)."""
    for n in looked.found["secure_score_control"]:
        for _, old, new in n.differs("score"):
            yield n, POINTS_UP if new > old else POINTS_DOWN, n.id, old, new


def _data_state(d: dict) -> str | None:
    """On or off, for what has either word for it."""
    if isinstance(d.get("on"), bool):
        return dp.ON if d["on"] else dp.OFF
    return d.get("state") if isinstance(d.get("state"), str) else None


_NOT_SAID = ("on", "state", "guid", "key", "immutableId", "policyId", "placesKnown")  # said another way, or an id


def data_rule_changes(looked: Looked) -> Iterator[tuple]:
    """(the night, change, kind of rule, its name, before, after)."""
    for kind, (_, title) in DATA_KINDS.items():
        for n in looked.found[kind]:
            name = as_text(n.any.get("name"))
            states = [said(dp.STATES.get(_data_state(d), "")) if d is not None else "" for d in (n.was, n.now)]
            if n.was is None or n.now is None:
                yield n, ADDED if n.was is None else GONE, title, name, *states
                continue
            if states[0] != states[1]:
                on = _data_state(n.now) == dp.ON
                yield (
                    n,
                    DATA_ON if on else (DATA_OFF if _data_state(n.now) == dp.OFF else CHANGED),
                    title,
                    name,
                    *states,
                )
            before, after = settings(
                n.was, n.now, ("on", "state", "guid", "key", "immutableId", "policyId", "placesKnown")
            )
            if before or after:
                yield n, CHANGED, title, name, before, after


def number_changes(looked: Looked, holder: Callable[[dict], str], full: bool) -> Iterator[tuple]:
    """(the night, change, number, who had it, who has it), written as the settings say numbers are shown."""
    for n in looked.found["phone_number"]:
        number = phone_numbers.shown(n.any.get("number"), full)
        old, new = (holder(d) if d is not None else "" for d in (n.was, n.now))
        if n.was is None or n.now is None:
            yield n, NUMBER_ADDED if n.was is None else NUMBER_GONE, number, old, new
        elif (n.was["target"], n.was["use"]) != (n.now["target"], n.now["use"]):
            yield n, NUMBER_MOVED, number, old, new


# -- How long to look back -------------------------------------------------------------------------

DAYS = 365


def since(end: datetime) -> datetime:
    return end - timedelta(days=DAYS)
