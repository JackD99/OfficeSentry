"""Rows for the email reports about protection policies, mail flow rules and email domains that no detail report has:
one table for each kind of policy with a column for each setting, who is left out of what, what each person gets, what
every mail flow rule does, and what each domain's DNS lets others do.

What can't be told says "Not known", as in ``mail_tables.py``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta

from ... import dnscheck
from ... import mailprotection as mp
from ...devices import iso_day, parse_ts
from ...mailflow import tenant_domains
from ...snapshot import TenantSnapshot
from ...values import as_text
from ..data_reports import DataReport, Section
from ..evidence_topics import GATEWAYS
from ..mail_protection import NOT_COLLECTED as NO_PROTECTION
from ..mail_reports import _no_exchange
from ..registry import source
from .mail_tables import BOTH, NO_EXCHANGE, NOT_KNOWN, _Known, _receives

EMAIL = ("reports.email",)
NOT_LICENSED = "Not in the licence"
OFF, NOBODY = "It's turned off", "It has no rule, so it applies to nobody"
LEFT_OUT = (("ExceptIfSentTo", "Person"), ("ExceptIfSentToMemberOf", "Group"), ("ExceptIfRecipientDomainIs", "Domain"))
PRESET_COVERS = {"eop": "Spam, phishing and malware", "defender": "Links and attachments"}


def _started(snap: TenantSnapshot, out: DataReport) -> dict[str, str] | None:
    """What was read of the rules and policies, or None after saying why there's nothing to show."""
    status = mp.status(snap)
    if status is None:
        out.unavailable = NO_PROTECTION
    elif status.get("available") is False or _no_exchange(snap):
        out.unavailable = NO_EXCHANGE
    else:
        return mp.parts(snap)
    return None


def _none(parts: dict[str, str], part: str, none: str) -> str:
    """What an empty table says: that there are none, or why that isn't known."""
    if parts.get(part) == "unlicensed":
        return "Needs Defender for Office 365, which this client doesn't have."
    return none if parts.get(part) == "read" else "These couldn't be read; see the collection's log."


def _yes(value) -> str:
    return NOT_KNOWN if not isinstance(value, bool) else "Yes" if value else "No"


def _action(value) -> str:
    return mp.ACTIONS.get(as_text(value), as_text(value)) or NOT_KNOWN


# -- Policies ------------------------------------------------------------------------------------


def _in_use(snap: TenantSnapshot, policy: dict, parts: dict[str, str]) -> tuple[str, str]:
    """(whether a policy applies to anybody: Yes, No or Not known; why not)."""
    kind, level = as_text(policy.get("kind")), mp.preset_level(policy)
    if level:
        if parts.get("presets") != "read":
            return NOT_KNOWN, ""
        from_ = "defender" if kind in mp.DEFENDER else "eop"
        on = any(
            p.get("source") == from_ and p.get("State") == "Enabled" and level in as_text(p.get("Name"))
            for p in mp.objects(snap, "preset_policy")
        )
        return ("Yes", "") if on else ("No", f"The {level} preset is off")
    if not mp.in_effect(policy):
        return "No", OFF if isinstance(policy.get("rule"), dict) else NOBODY
    if kind == "anti_phish" and policy.get("Enabled") is False and not mp.is_default(policy):
        return "No", OFF
    if parts.get("presets") != "read":
        return NOT_KNOWN, ""
    if over := mp.overridden(snap, kind):
        return "No", f"The {over} preset covers everyone"
    return "Yes", ""


def _left_out(rule) -> list[tuple[str, str]]:
    """(who or what a rule leaves out, whether that's a person, a group or a domain)."""
    rule = rule if isinstance(rule, dict) else {}
    return [(name, kind) for field, kind in LEFT_OUT for name in mp.text_list(rule.get(field))]


def _covers(policy: dict) -> list[str] | str:
    found = mp.applies_to(policy)
    if isinstance(found, str):
        return found
    return [f for f in found if not f.startswith("Except ")] or "Everyone else"


# Each kind of policy: its table, what it's empty of, and a column for each setting.
SPAM, PHISHING, MALWARE = "Spam policies", "Phishing policies", "Malware policies"
LINKS, ATTACHMENTS = "Safe Links policies", "Safe Attachments policies"
MALWARE_DOES = {"Reject": "Refuses it, and tells the sender", "Quarantine": "Quarantines it"}
ATTACHMENT_DOES = {
    "Block": "Quarantines it",
    "Allow": "Delivers it anyway",
    "Replace": "Removes the file",
    "DynamicDelivery": "Delivers the message first, then the file",
}


def _faked(p: dict) -> str:
    if p.get("EnableSpoofIntelligence") is False:
        return "Not looked for"
    return _action(p.get("AuthenticationFailAction"))


def _impersonation(p: dict) -> str:
    fields = (
        "EnableMailboxIntelligenceProtection",
        "EnableOrganizationDomainsProtection",
        "EnableTargetedDomainsProtection",
        "EnableTargetedUserProtection",
    )
    known = [p[f] for f in fields if isinstance(p.get(f), bool)]
    return "Yes" if any(known) else "No" if known else NOT_KNOWN


def _opened(p: dict) -> str:
    if p.get("Enable") is False:
        return "Doesn't check"
    return ATTACHMENT_DOES.get(as_text(p.get("Action")), as_text(p.get("Action"))) or NOT_KNOWN


SETTINGS: dict[str, tuple[str, dict[str, Callable[[dict], object]]]] = {
    "anti_spam": (
        SPAM,
        {
            "Spam goes to": lambda p: _action(p.get("SpamAction")),
            "Definite spam goes to": lambda p: _action(p.get("HighConfidenceSpamAction")),
            "Phishing goes to": lambda p: _action(p.get("PhishSpamAction")),
            "Definite phishing goes to": lambda p: _action(p.get("HighConfidencePhishAction")),
            "Bulk mail goes to": lambda p: _action(p.get("BulkSpamAction")),
            "Bulk level": lambda p: p["BulkThreshold"] if isinstance(p.get("BulkThreshold"), int) else NOT_KNOWN,
            "Days held": lambda p: (
                p["QuarantineRetentionPeriod"] if isinstance(p.get("QuarantineRetentionPeriod"), int) else NOT_KNOWN
            ),
            "Removes spam found later": lambda p: _yes(p.get("SpamZapEnabled")),
            "Removes phishing found later": lambda p: _yes(p.get("PhishZapEnabled")),
        },
    ),
    "anti_phish": (
        PHISHING,
        {
            "Faked senders go to": _faked,
            "Follows the sender's DMARC": lambda p: _yes(p.get("HonorDmarcPolicy")),
            "Looks for impersonation": _impersonation,
            "People it protects by name": lambda p: (
                p["TargetedUsersToProtect"] if isinstance(p.get("TargetedUsersToProtect"), int) else 0
            ),
            "Warns on a first message": lambda p: _yes(p.get("EnableFirstContactSafetyTips")),
            "Marks unproven senders": lambda p: _yes(p.get("EnableUnauthenticatedSender")),
        },
    ),
    "anti_malware": (
        MALWARE,
        {
            "Blocks risky file types": lambda p: _yes(p.get("EnableFileFilter")),
            "What happens to one": lambda p: (
                MALWARE_DOES.get(as_text(p.get("FileTypeAction")), as_text(p.get("FileTypeAction"))) or NOT_KNOWN
                if p.get("EnableFileFilter")
                else ""
            ),
            "Removes malware found later": lambda p: _yes(p.get("ZapEnabled")),
        },
    ),
    "safe_links": (
        LINKS,
        {
            "Email": lambda p: _yes(p.get("EnableSafeLinksForEmail")),
            "Teams": lambda p: _yes(p.get("EnableSafeLinksForTeams")),
            "Office files": lambda p: _yes(p.get("EnableSafeLinksForOffice")),
            "Mail between colleagues": lambda p: _yes(p.get("EnableForInternalSenders")),
            "Checks before delivery": lambda p: _yes(p.get("ScanUrls")),
            "Can go on anyway": lambda p: _yes(p.get("AllowClickThrough")),
            "Records who clicks": lambda p: _yes(p.get("TrackClicks")),
        },
    ),
    "safe_attachments": (ATTACHMENTS, {"What happens to a dangerous file": _opened}),
}

# File types attackers send, with what's wrong with each. Those that rarely have an honest reason to arrive by email.
RISKY_FILES = {
    "exe": "A program",
    "scr": "A program, dressed up as a screen saver",
    "com": "A program",
    "msi": "Installs a program",
    "bat": "Runs commands",
    "cmd": "Runs commands",
    "ps1": "Runs commands",
    "vbs": "Runs a script",
    "js": "Runs a script",
    "wsf": "Runs a script",
    "hta": "A web page that can run programs",
    "jar": "A Java program",
    "lnk": "A shortcut that can start anything",
    "reg": "Changes Windows settings",
    "iso": "A disk image that hides what's inside",
    "img": "A disk image that hides what's inside",
    "vhd": "A disk image that hides what's inside",
    "docm": "A Word file with macros",
    "xlsm": "An Excel file with macros",
    "pptm": "A PowerPoint file with macros",
    "xll": "An Excel add-in, which is a program",
    "ace": "An old kind of archive, used to hide malware",
    "chm": "A help file that can run programs",
}
TYPES_KEPT = 50  # of a policy's file types before 2.28: a list of just that many may have been cut short


def _file_types(snap: TenantSnapshot, found: list[dict], parts: dict[str, str]) -> Section:
    """Every risky type and every blocked one, with whether each policy in use blocks it."""
    table = Section(
        "File types",
        ["File type", "Blocked", "Risky", "What it is", "Policies that block it", "Policies that let it in"],
        empty=_none(parts, "anti_malware", "No file types are blocked."),
        about=("File type",),
    )
    using = [(p, _in_use(snap, p, parts)[0]) for p in found if p.get("kind") == "anti_malware"]
    using = [(p, used) for p, used in using if used != "No"]
    if not using:
        if parts.get("anti_malware") == "read":  # a preset covers everyone, but its own policy wasn't there to read
            table.empty = "The malware policy in use wasn't read, so what it blocks isn't known."
        return table
    lists = {
        id(p): {t.lower().lstrip(".") for t in mp.text_list(p.get("FileTypes"))} if p.get("EnableFileFilter") else set()
        for p, _ in using
    }
    cut = {id(p) for p, _ in using if p.get("EnableFileFilter") and len(mp.text_list(p.get("FileTypes"))) == TYPES_KEPT}
    for kind in sorted({*RISKY_FILES, *(t for types in lists.values() for t in types)}):
        block = [mp.policy_name(p) for p, _ in using if kind in lists[id(p)]]
        lets = [mp.policy_name(p) for p, _ in using if kind not in lists[id(p)] and id(p) not in cut]
        unsure = len(block) + len(lets) < len(using) or any(used == NOT_KNOWN for _, used in using)
        if unsure:  # a policy whose list was cut short, or that may not be in use
            word = NOT_KNOWN
        else:
            word = "Yes" if not lets else "For some people" if block else "No"
        risky = "Yes" if kind in RISKY_FILES else "No"
        table.add([f".{kind}", word, risky, RISKY_FILES.get(kind, ""), block or "", lets or ""])
    return table


@source(
    "mail-policy-details",
    "Each email protection policy, setting by setting",
    "Spam, phishing, malware, link and attachment policies with a column for each setting, who each leaves out, and "
    "which do nothing.",
    ("mail_protection", "mailboxes"),
    needs=EMAIL,
)
def mail_policy_details(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    parts = _started(snap, out)
    if parts is None:
        return
    found = [p for p in mp.objects(snap, "protection_policy") if p.get("kind") in mp.KIND_TITLES]
    found.sort(key=lambda p: (list(mp.KIND_TITLES).index(p["kind"]), mp.is_default(p), as_text(p.get("Name")).lower()))
    unread = [t for k, t in mp.KIND_TITLES.items() if parts.get(k) not in ("read", "unlicensed")]
    every = Section(
        "Which policies are in use",
        ["Policy", "Kind", "In use", "Why not", "Applies to", "Leaves out", "Preset", "Last changed"],
        empty="No protection policies were found." if not unread else "Policies couldn't be read.",
        about=("Policy", "Kind"),
    )
    left = Section(
        "Left out of protection",
        ["Left out", "What it is", "Policy", "Kind", "In use"],
        empty="Nobody is left out of a policy." if not unread else "Policies couldn't be read.",
        about=("Left out", "Policy"),
    )
    out.sections = [every]
    if unread:
        out.notes.append(f"{', '.join(unread)} policies couldn't be read; see the collection's log.")
    tables = {}
    for kind, (title, columns) in SETTINGS.items():
        tables[kind] = Section(
            title,
            ["Policy", "In use", "Applies to", *columns, "Last changed"],
            empty=_none(parts, kind, "No policies of this kind were found."),
            about=("Policy",),
        )
        tables[kind].optional = ("Last changed",)
    for p in found:
        name, title = mp.policy_name(p), mp.KIND_TITLES[p["kind"]]
        used, why = _in_use(snap, p, parts)
        out_of = _left_out(p.get("rule"))
        covers, changed = _covers(p), iso_day(p.get("WhenChanged"))
        every.add(
            [name, title, used, why, covers, [n for n, _ in out_of] or "", mp.preset_level(p) or "", changed],
        )
        for who, what in out_of:
            left.add([who, what, name, title, used])
        settings = {column: read(p) for column, read in SETTINGS[p["kind"]][1].items()}
        if "Looks for impersonation" in settings and parts.get("safe_links") == "unlicensed":
            settings["Looks for impersonation"] = NOT_LICENSED
        tables[p["kind"]].add([name, used, covers, *settings.values(), changed])

    presets = Section(
        "Preset protection",
        ["Preset", "Protects against", "On", "Applies to", "Leaves out"],
        empty=_none(parts, "presets", "No presets were found."),
        about=("Preset", "Protects against"),
    )
    rules = mp.objects(snap, "preset_policy")
    for level in ("Standard", "Strict") if parts.get("presets") == "read" else ():
        for kind, words in PRESET_COVERS.items():
            if kind == "defender" and parts.get("safe_links") == "unlicensed":
                continue
            rule = next((r for r in rules if r.get("source") == kind and level in as_text(r.get("Name"))), None)
            on = rule is not None and rule.get("State") == "Enabled"
            out_of = _left_out(rule)
            covers = _covers({"rule": rule}) if on else "Nobody"
            if on and covers == "Everyone else" and not out_of:
                covers = "Everyone"
            presets.add([level, words, "Yes" if on else "No", covers, [n for n, _ in out_of] or ""])
            for who, what in out_of:
                left.add([who, what, f"{level} preset", words, "Yes" if on else "No"])
    out.sections = [every, *tables.values(), _file_types(snap, found, parts), presets, left]


# -- Who can and can't get past the filter -------------------------------------------------------

FREE, OWN = "A free mail service", "The client's own domain"
SENDERS = (
    ("AllowedSenderDomains", "Allowed", "Domain"),
    ("AllowedSenders", "Allowed", "Address"),
    ("BlockedSenderDomains", "Blocked", "Domain"),
    ("BlockedSenders", "Blocked", "Address"),
)
BLOCKED_KEPT = 50


@source(
    "mail-senders",
    "Senders allowed past the filter, and blocked",
    "Every address and domain a spam policy or the tenant's allow list lets in or keeps out, a row each.",
    ("mail_protection", "email_threats", "mailboxes"),
    needs=EMAIL,
)
def mail_senders(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    parts = _started(snap, out)
    if parts is None:
        return
    domains = tenant_domains(snap)
    table = Section(
        "Allowed and blocked senders",
        ["Sender", "Allowed or blocked", "What it is", "Anybody can use it", "Why", "Where it's set", "In use"],
        empty=_none(parts, "anti_spam", "No sender is allowed or blocked by name."),
        about=("Sender", "Where it's set"),
    )

    def add(sender: str, does: str, kind: str, where: str, used: str) -> None:
        name = sender.lower().removeprefix("*.").rpartition("@")[2]
        why = FREE if name in mp.FREEMAIL else OWN if domains and mp.risky_domains([name], domains) else ""
        if does == "Blocked" or kind != "Domain":  # one address at a free mail service is one person
            why = why if why == OWN and does == "Allowed" else ""
        anybody = "" if does == "Blocked" else "Yes" if why else "No" if domains else NOT_KNOWN
        table.add([sender, does, kind, anybody, why, where, used])

    long = False
    for p in mp.policies(snap, "anti_spam"):
        used = _in_use(snap, p, parts)[0]
        for field, does, kind in SENDERS:
            entries = mp.text_list(p.get(field))
            long |= does == "Blocked" and len(entries) >= BLOCKED_KEPT
            for sender in sorted(entries, key=str.lower):
                add(sender, does, kind, mp.policy_name(p), used)
    listed = snap.objects("email_threats", "filter_allow")
    status = (snap.objects("email_threats", "email_threats_status") or [{}])[0]
    if listed is None or (status.get("parts") or {}).get("list_sender", "read") != "read":
        out.notes.append("The tenant's allow list couldn't be read, so more senders may be allowed.")
    for e in listed or []:
        ends = parse_ts(e.get("expires"))
        if e.get("kind") == "sender" and e.get("value") and not (ends and ends < now):
            add(
                as_text(e["value"]), "Allowed", "Address" if "@" in e["value"] else "Domain", "Tenant allow list", "Yes"
            )
    if long:
        table.intro = f"Only the first {BLOCKED_KEPT} blocked senders of each policy are kept."
    out.sections = [table]


# -- What each person gets -----------------------------------------------------------------------

DEFAULT, BUILT_IN = "Default", "Built-in"
PROTECTS = {
    "anti_spam": "Spam",
    "anti_phish": "Phishing",
    "anti_malware": "Malware",
    "safe_links": "Links",
    "safe_attachments": "Attachments",
}


class _Members:
    """Whether somebody is in a group or list a policy names: True, False, or None when that isn't known."""

    def __init__(self, snap: TenantSnapshot):
        self.lists: dict[str, tuple[set[str], bool]] = {}
        for g in snap.objects("groups", "group") or []:
            held = {as_text(i).lower() for i in g.get("memberIds") or []}
            whole = bool(g.get("examined")) and g.get("memberIdsComplete") is True
            for name in (g.get("mail"), g.get("displayName"), g.get("_id")):
                if name:
                    self.lists.setdefault(as_text(name).lower(), (held, whole))
        for g in snap.objects("distribution_lists", "distribution_list") or []:
            members = g.get("members") or []
            held = {as_text(m.get(k)).lower() for m in members for k in ("address", "name", "id") if m.get(k)}
            whole = bool(g.get("membersRead")) and g.get("memberCount") == len(members) and not g.get("nestedCount")
            for key in ("PrimarySmtpAddress", "DisplayName", "Name", "Guid", "ExternalDirectoryObjectId"):
                if g.get(key):
                    self.lists.setdefault(as_text(g[key]).lower(), (held, whole))

    def has(self, group: str, names: set[str]) -> bool | None:
        held, whole = self.lists.get(group.lower(), (set(), False))
        return True if held & names else False if whole else None


def _any(answers: list[bool | None]) -> bool | None:
    return True if True in answers else None if None in answers else False


def _applies(rule: dict, names: set[str], domain: str, groups: _Members) -> bool | None:
    """Whether a rule covers somebody. Exchange wants each kind of condition met, by any one of its values, and
    leaves out whoever meets any exception."""

    def meets(field: str) -> bool | None:
        wanted = mp.text_list(rule.get(field))
        if field.endswith("SentToMemberOf"):
            return _any([groups.has(g, names) for g in wanted])
        if field.endswith("RecipientDomainIs"):
            return any(domain == d.lower() or domain.endswith(f".{d.lower()}") for d in wanted)
        return any(w.lower() in names for w in wanted)

    fields = ("SentTo", "SentToMemberOf", "RecipientDomainIs")
    has = [meets(f) for f in fields if mp.text_list(rule.get(f))]
    out = _any([meets(f"ExceptIf{f}") for f in fields if mp.text_list(rule.get(f"ExceptIf{f}"))])
    if out or False in has:
        return False
    return None if out is None or None in has else True


@source(
    "mail-protection-people",
    "Which protection each person gets",
    "Whether each mailbox is on the Strict or Standard preset, a policy of its own, or the default, for each threat.",
    ("mail_protection", "mailboxes", "users", "groups", "distribution_lists", "admin_roles"),
    needs=BOTH,
)
def mail_protection_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    parts = _started(snap, out)
    if parts is None:
        return
    if snap.objects("mailboxes", "mailbox") is None:
        out.unavailable = "Mailboxes haven't been collected yet."
        return
    known, groups = _Known(snap), _Members(snap)
    table = Section(
        "Protection each person gets",
        ["Mailbox", "Mailbox type", "Account", *PROTECTS.values(), "Same as most", "Strict for phishing", "Admin"],
        empty="No mailboxes were found.",
        about=("Mailbox",),
    )
    table.optional = ("Strict for phishing", "Admin")
    presets = [
        (level, r)
        for level in ("Strict", "Standard")  # the order Exchange looks in
        for r in mp.objects(snap, "preset_policy")
        if r.get("State") == "Enabled" and level in as_text(r.get("Name"))
    ]
    custom: dict[str, list[tuple[str, dict]]] = {}
    for kind in PROTECTS:
        own = [p for p in mp.policies(snap, kind) if not mp.is_default(p) and not mp.preset_level(p)]
        own = [p for p in own if mp.in_effect(p) and not (kind == "anti_phish" and p.get("Enabled") is False)]
        own.sort(key=lambda p: p["rule"]["Priority"] if isinstance(p["rule"].get("Priority"), int) else 999)
        custom[kind] = [(mp.policy_name(p), p["rule"]) for p in own]

    def gets(kind: str, names: set[str], domain: str) -> str:
        if parts.get(kind) == "unlicensed":
            return NOT_LICENSED
        if parts.get(kind) != "read" or parts.get("presets") != "read":
            return NOT_KNOWN
        from_ = "defender" if kind in mp.DEFENDER else "eop"
        order = [(level, r) for level, r in presets if r.get("source") == from_] + custom[kind]
        for name, rule in order:
            covered = _applies(rule, names, domain, groups)
            if covered is None:
                return NOT_KNOWN
            if covered:
                return name
        return BUILT_IN if kind in mp.DEFENDER else DEFAULT

    rows, seen = [], {}
    for m in sorted(known.boxes, key=lambda m: as_text(m.get("PrimarySmtpAddress")).lower()):
        user, address = known.of(m), as_text(m.get("PrimarySmtpAddress")).lower()
        about = (address, m.get("UserPrincipalName"), m.get("DisplayName"), m.get("Name"), m.get("Alias"))
        names = {as_text(n).lower() for n in (*about, m.get("ExternalDirectoryObjectId"), m.get("Guid")) if n}
        got = tuple(gets(kind, names, address.rpartition("@")[2]) for kind in PROTECTS)
        rows.append((m, user, got))
        if NOT_KNOWN not in got:
            seen[got] = seen.get(got, 0) + 1
    most = max(seen, key=seen.get) if seen else None
    for m, user, got in rows:
        phishing = got[list(PROTECTS).index("anti_phish")]
        strict = NOT_KNOWN if phishing == NOT_KNOWN else "Yes" if phishing == "Strict" else "No"
        same = NOT_KNOWN if NOT_KNOWN in got else "Yes" if got == most else "No"
        kind = as_text(m.get("RecipientTypeDetails")).removesuffix("Mailbox")
        table.add(
            [m.get("PrimarySmtpAddress"), kind, known.account(user), *got, same, strict, known.admin(user)],
            person=user["_id"] if user else None,
        )
    known.mark(table, {"users": ("Account",), "admin_roles": ("Admin",)})
    out.sections = [table]


# -- Mail flow rules -----------------------------------------------------------------------------

_TAG = re.compile(r"<(style|script)\b.*?</\1>|<[^>]*>", re.IGNORECASE | re.DOTALL)
RULE_DOES = {  # what a rule does, by what the reader would call it
    "refuses": "Refuses it",
    "deletes": "Deletes it",
    "holds": "Quarantines it",
    "approval": "Asks for approval",
    "encrypts": "Encrypts it",
    "adds": "Adds text to it",
    "subject": "Changes the subject",
    "header": "Changes a header",
    "sends": "Sends it to somebody else",
    "skips": "Skips the spam filter",
    "spam": "Marks it as spam",
    "route": "Sends it through a connector",
    "stops": "Stops later rules",
}
RULE_LEAVES = (
    ("ExceptIfFrom", "Sender"),
    ("ExceptIfFromMemberOf", "Senders in a group"),
    ("ExceptIfSenderDomainIs", "Sender's domain"),
    ("ExceptIfSenderIpRanges", "Sending server"),
    ("ExceptIfSentToMemberOf", "People in a group"),
)
RULE_NAMES = (
    ("From", "Sender it looks for"),
    ("SentTo", "Recipient it looks for"),
    ("ExceptIfFrom", "Sender it leaves out"),
    ("ModerateMessageByUser", "Approves mail"),
    ("RedirectMessageTo", "Gets the mail instead"),
    ("BlindCopyTo", "Gets a hidden copy"),
    ("AddToRecipients", "Gets a copy"),
    ("CopyTo", "Gets a copy"),
)


def _plain(value) -> str:
    text = " ".join(_TAG.sub(" ", as_text(value)).replace("&nbsp;", " ").split())
    return text if len(text) <= 200 else text[:199].rstrip() + "…"


def _does(rule: dict) -> list[tuple[str, object]]:
    """(what a rule does, the detail of it) for each thing it does."""
    out: list[tuple[str, object]] = []
    named = {f: mp.text_list(rule.get(f)) for f, _ in RULE_NAMES}
    scl = str(rule.get("SetSCL"))  # a number or text, as Exchange sends either
    if rule.get("RejectMessageReasonText"):
        out.append(("refuses", f"Says: {_plain(rule['RejectMessageReasonText'])}"))
    if rule.get("DeleteMessage"):
        out.append(("deletes", "Tells nobody"))
    if rule.get("Quarantine"):
        out.append(("holds", ""))
    if named["ModerateMessageByUser"] or rule.get("ModerateMessageByManager"):
        out.append(("approval", named["ModerateMessageByUser"] or "The sender's manager"))
    if rule.get("ApplyOME") or rule.get("ApplyRightsProtectionTemplate"):
        out.append(("encrypts", as_text(rule.get("ApplyRightsProtectionTemplate"))))
    if rule.get("ApplyHtmlDisclaimerText"):
        out.append(("adds", _plain(rule["ApplyHtmlDisclaimerText"]) or "A picture or empty text"))
    if rule.get("PrependSubject"):
        out.append(("subject", f"Puts “{as_text(rule['PrependSubject']).strip()}” in front"))
    if rule.get("SetHeaderName"):
        out.append(("header", f"Sets {rule['SetHeaderName']} to {as_text(rule.get('SetHeaderValue')) or 'nothing'}"))
    if rule.get("RemoveHeader"):
        out.append(("header", f"Removes {rule['RemoveHeader']}"))
    if copies := mp.copies_to(rule):
        out.append(("sends", copies))
    if scl == "-1":
        out.append(("skips", ""))
    elif scl.isdigit() and int(scl) >= 5:
        out.append(("spam", f"Gives it a spam score of {scl}"))
    if rule.get("RouteMessageOutboundConnector"):
        out.append(("route", as_text(rule["RouteMessageOutboundConnector"])))
    if rule.get("StopRuleProcessing"):
        out.append(("stops", ""))
    return out


def _on(rule: dict) -> str:
    return "Yes" if mp.is_live(rule) else "Testing" if rule.get("State") == "Enabled" else "No"


def _rules(snap: TenantSnapshot) -> list[dict]:
    def order(r: dict) -> int:
        return r["Priority"] if isinstance(r.get("Priority"), int) else 999

    return sorted(mp.objects(snap, "transport_rule"), key=order)


@source(
    "mail-flow-rule-details",
    "What every mail flow rule does",
    "A row for each thing a mail flow rule does, the file types it looks for, and who it leaves out.",
    ("mail_protection", "mailboxes"),
    needs=EMAIL,
)
def mail_flow_rule_details(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    parts = _started(snap, out)
    if parts is None:
        return
    does = Section(
        "What each rule does",
        ["Rule", "On", "What it does", "Detail", "When", "Except when", "Last changed"],
        empty=_none(parts, "rules", "No mail flow rules."),
        about=("Rule", "What it does"),
    )
    files = Section(
        "Files each rule looks for",
        ["Rule", "On", "Looks for", "What it does"],
        empty=_none(parts, "rules", "No mail flow rule looks for a file type."),
        about=("Rule",),
    )
    left = Section(
        "Left out of each rule",
        ["Rule", "On", "Left out", "What it is", "What it does"],
        empty=_none(parts, "rules", "No mail flow rule leaves anybody out."),
        about=("Rule",),
    )
    for r in _rules(snap):
        name, on, things = r.get("Name"), _on(r), _does(r)
        words = [RULE_DOES[key] for key, _ in things] or "Something this report doesn't describe"
        for key, detail in things or [("", "See the rule in the Exchange admin centre")]:
            does.add(
                [
                    name,
                    on,
                    RULE_DOES.get(key, "Something else"),
                    detail,
                    mp.conditions(r),
                    mp.exceptions(r) or "",
                    iso_day(r.get("WhenChanged")),
                ]
            )
        looks = [f".{t.lstrip('.').lower()}" for t in mp.text_list(r.get("AttachmentExtensionMatchesWords"))]
        looks += ["Any program"] if r.get("AttachmentHasExecutableContent") else []
        for look in looks:
            files.add([name, on, look, words])
        for field, kind in RULE_LEAVES:
            for who in mp.text_list(r.get(field)):
                left.add([name, on, who, kind, words])
        for field, kind in (("ExceptIfFromScope", "Every sender"), ("ExceptIfSentToScope", "Every recipient")):
            if r.get(field) in mp.SCOPES:
                left.add([name, on, mp.SCOPES[r[field]].capitalize(), kind, words])
    out.sections = [does, files, left]


@source(
    "mail-flow-rule-people",
    "People mail flow rules name",
    "Everybody a mail flow rule looks for, leaves out, asks for approval or sends mail to, with their account.",
    ("mail_protection", "mailboxes", "users"),
    needs=BOTH,
)
def mail_flow_rule_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    parts = _started(snap, out)
    if parts is None:
        return
    known = _Known(snap)
    table = Section(
        "People each rule names",
        ["Person", "Rule", "On", "Why they're named", "Who that is", "Account"],
        empty=_none(parts, "rules", "No mail flow rule names a person."),
        about=("Person", "Rule"),
    )
    for r in _rules(snap):
        for field, why in RULE_NAMES:
            for who in mp.text_list(r.get(field)):
                label, user = known.names.person(who)
                if user is not None:
                    where, account = "Colleague", known.account(user)
                elif "@" in label:
                    where, account = _receives(known, label)
                else:
                    where = account = NOT_KNOWN
                table.add([label, r.get("Name"), _on(r), why, where, account], person=user["_id"] if user else None)
    known.mark(table, {"users": ("Account",)})
    out.sections = [table]


# -- Email domains -------------------------------------------------------------------------------

M365, FILTER, ELSEWHERE, NOWHERE = "Microsoft 365", "A filtering service", "Another server", "Nowhere"
SPF_ENDS = {
    "-all": "Refuses everybody else",
    "~all": "Marks everybody else as doubtful",
    "?all": "Says nothing about anybody else",
    "+all": "Lets anybody send",
    "redirect": "Uses another domain's record",
    None: "Says nothing about anybody else",
}
DMARC_DOES = {"none": "Only watches", "quarantine": "Sends fakes to Junk", "reject": "Refuses fakes"}
# What well-known services ask people to put in their SPF record, by the end of the name.
SENDERS_KNOWN = (
    ("protection.outlook.com", "Microsoft 365"),
    ("_spf.google.com", "Google Workspace"),
    ("mcsv.net", "Mailchimp"),
    ("mandrillapp.com", "Mailchimp Transactional"),
    ("sendgrid.net", "SendGrid"),
    ("mailgun.org", "Mailgun"),
    ("amazonses.com", "Amazon SES"),
    ("salesforce.com", "Salesforce"),
    ("hubspotemail.net", "HubSpot"),
    ("zendesk.com", "Zendesk"),
    ("freshdesk.com", "Freshdesk"),
    ("mtasv.net", "Postmark"),
    ("createsend.com", "Campaign Monitor"),
    ("sendinblue.com", "Brevo"),
    ("brevo.com", "Brevo"),
    ("zoho.com", "Zoho"),
    ("zoho.eu", "Zoho"),
    ("exclaimer.net", "Exclaimer"),
    *GATEWAYS,
)
KINDS_OF_DOMAIN = {
    "Authoritative": "All its mailboxes are here",
    "InternalRelay": "Some mailboxes are on another server",
    "ExternalRelay": "Passed on to another server",
}
BUSY_DAYS = 30


def _named(host: str, known) -> str:
    host = host.lower().rstrip(".")
    return next((name for end, name in known if host == end or host.endswith(f".{end}") or f"{end}." in host), "")


def _goes(h: dnscheck.DomainHealth) -> tuple[str, str]:
    """(where a domain's mail is delivered, the service's name)."""
    if "MX" in h.failed:
        return NOT_KNOWN, ""
    if not h.sends_mail:
        return NOWHERE, ""
    if h.microsoft_365:
        return M365, M365
    if name := next((n for host in h.mx if (n := _named(host, GATEWAYS))), ""):
        return FILTER, name
    google = any(host.endswith(("google.com", "googlemail.com")) for host in h.mx)
    return ELSEWHERE, "Google Workspace" if google else ""


def _dmarc(h: dnscheck.DomainHealth) -> tuple[str, list[str], str]:
    """(what a domain's DMARC policy does with fakes, where it has gaps, whether anybody gets its reports)."""
    if h.unknown("DMARC"):
        return NOT_KNOWN, [], NOT_KNOWN
    if not h.dmarc:
        return "No record", [], "No"
    gaps = []
    if h.dmarc_records > 1:
        gaps.append(f"{h.dmarc_records} records, so none counts")
    if h.dmarc_policy in ("quarantine", "reject"):
        if h.dmarc_subdomain_policy == "none":
            gaps.append("Leaves out subdomains")
        if h.dmarc_pct < 100:
            gaps.append(f"Covers only {h.dmarc_pct}% of mail")
    return DMARC_DOES.get(h.dmarc_policy, "Not valid"), gaps, "Yes" if h.dmarc_reports else "No"


def _stricter(h: dnscheck.DomainHealth) -> tuple[str, str]:
    """(whether a domain can move to a stricter DMARC policy now, what to do next)."""
    if h.unknown("DMARC") or h.unknown("SPF") or h.unknown("DKIM"):
        return NOT_KNOWN, ""
    if not h.dmarc:
        return "No", "Publish a DMARC record that only watches"
    if h.dmarc_from:
        return "No", f"It follows {h.dmarc_from}, so change it there"
    if h.dmarc_records > 1 or h.dmarc_policy not in DMARC_DOES:
        return "No", "Put the DMARC record right"
    if h.dmarc_policy == "reject":
        return "No", "Nothing: it's as strict as it gets"
    if not h.sends_mail and not h.sends_only:
        return "Yes", "Move to p=reject: it sends no mail"
    if any(i.area == "SPF" and i.severity in ("high", "medium") for i in dnscheck.issues(h)):
        return "No", "Put SPF right"
    if any(i.area == "DKIM" for i in dnscheck.issues(h)):
        return "No", "Turn on DKIM"
    if not h.dmarc_reports:
        return "No", "Have its reports sent to somebody"
    if h.dmarc_policy == "none":
        return "Yes", "Read two weeks of reports, then move to p=quarantine"
    return "Yes", "Read two weeks of reports, then move to p=reject"


def _to_publish(h: dnscheck.DomainHealth) -> list[tuple[str, str, str, str, str, str]]:
    """(what it's for, record type, name, value, why, what to do first) for each record a domain needs."""
    found, out = dnscheck.issues(h, transport=True), []
    why = {area: next((i.detail for i in found if i.area == area), "") for area in ("SPF", "DMARC", "DKIM", "TLS-RPT")}
    unused = not h.sends_mail and not h.sends_only
    reports = f"dmarc@{h.domain}"
    somebody = f"Make sure somebody reads {reports}"
    if why["SPF"]:
        value, first = "", ""
        if unused:
            value = "v=spf1 -all"
        elif h.spf_records == 0:
            value = "v=spf1 include:spf.protection.outlook.com -all" if h.microsoft_365 else ""
            first = "Add every other service that sends mail for you, before -all"
        elif h.spf_records == 1 and h.spf_lookups <= dnscheck.SPF_LOOKUP_LIMIT and not h.spf_missing_includes:
            terms = [t for t in (h.spf or "").split() if t.lstrip("+-~?").lower() != "all"]
            if h.spf_all in ("+all", "?all", None):
                value, first = " ".join([*terms, "-all"]), "Check every service that sends mail for you is in it"
        elif h.spf_records > 1:
            first = "Join its records into one, and take the others away"
        out.append(("SPF", "TXT", h.domain, value or "Depends on what sends its mail", why["SPF"], first))
    if why["DMARC"] and not h.dmarc_from:
        if unused:
            value, first = "v=DMARC1; p=reject", ""
        elif not h.dmarc or h.dmarc_records > 1 or h.dmarc_policy not in DMARC_DOES:
            value, first = f"v=DMARC1; p=none; rua=mailto:{reports}", somebody
            if h.dmarc_records > 1:
                first = f"Take the other records away. {somebody}"
        elif not h.dmarc_reports:
            value, first = f"{h.dmarc.rstrip('; ')}; rua=mailto:{reports}", somebody
        else:
            value, first = "", ""
        if value:
            out.append(("DMARC", "TXT", f"_dmarc.{h.domain}", value, why["DMARC"], first))
    if why["DKIM"]:
        for selector in dnscheck.DKIM_SELECTORS:
            if not h.dkim.get(selector):
                name = f"{selector}._domainkey.{h.domain}"
                where = "Copy it from the Defender portal: Email authentication settings, DKIM"
                out.append(("DKIM", "CNAME", name, where, why["DKIM"], "Turn signing on there afterwards"))
    if why["TLS-RPT"] and not h.tls_rpt:
        value = f"v=TLSRPTv1; rua=mailto:{reports}"
        out.append(("Delivery reports", "TXT", f"_smtp._tls.{h.domain}", value, why["TLS-RPT"], somebody))
    return out


def _allowed(h: dnscheck.DomainHealth) -> list[tuple[str, str, str]]:
    """(what an SPF record lets send, the kind of thing it is, the service's name)."""
    out = []
    for term in (h.spf or "").split()[1:]:
        if term[0] in "-~?" or term.lstrip("+").lower() == "all":
            continue
        name, _, value = term.lstrip("+").partition("=" if term.lower().startswith("redirect=") else ":")
        name = name.lower()
        if name in ("include", "redirect"):
            out.append((value, "Service", _named(value, SENDERS_KNOWN) or "Not recognised"))
        elif name in ("ip4", "ip6"):
            out.append((value, "Server address", ""))
        elif name.partition("/")[0] in ("a", "mx", "ptr", "exists"):
            out.append((value or h.domain, "The servers a domain names", ""))
    return out


def _locked(snap: TenantSnapshot, domain: str) -> tuple[str, str]:
    """(whether Exchange refuses mail for a domain that didn't come through its filter, what makes it)."""
    for c in mp.objects(snap, "connector"):
        covers = [mp.domain_of(d) for d in mp.text_list(c.get("SenderDomains"))]
        if c.get("direction") != "in" or c.get("Enabled") is False or "*" not in covers:
            continue
        servers = c.get("RestrictDomainsToIPAddresses") and mp.text_list(c.get("SenderIPAddresses"))
        if servers or c.get("RestrictDomainsToCertificate"):
            return "No", as_text(c.get("Name"))
    for r in mp.objects(snap, "transport_rule"):
        stops = r.get("RejectMessageReasonText") or r.get("DeleteMessage") or r.get("Quarantine")
        whole = mp.conditions(r) in (["Every message"], ["From outside the organisation"])
        if mp.is_live(r) and stops and whole and mp.text_list(r.get("ExceptIfSenderIpRanges")):
            return "No", f"Mail flow rule: {r.get('Name')}"
    return "Yes", ""


@source(
    "mail-domain-details",
    "What each email domain's records do",
    "Where each domain's mail goes, who else can send as it, how strict it is, and the records it still needs.",
    ("domain_health", "mail_protection", "mail_flow", "mailboxes"),
    needs=EMAIL,
)
def mail_domain_details(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    rows = snap.objects("domain_health", "domain")
    if not rows:
        out.unavailable = "Domain checks haven't run yet, or the tenant has no custom domains."
        return
    healths = [dnscheck.DomainHealth.from_dict(r) for r in rows]
    healths.sort(key=lambda h: (not h.sends_mail, h.domain))
    setup = Section(
        "What each domain's records do",
        [
            "Domain",
            "Mail goes to",
            "Service",
            "Servers",
            "Everybody SPF doesn't name",
            "SPF works",
            "What's wrong with SPF",
            "SPF lookups",
            "What DMARC does with fakes",
            "DMARC has gaps",
            "DMARC gaps",
            "Somebody gets DMARC reports",
            "Ready for stricter DMARC",
            "Next step for DMARC",
        ],
        about=("Domain",),
    )
    setup.optional = tuple(setup.columns[3:])
    allowed = Section(
        "What can send as each domain",
        ["Domain", "Allowed to send", "What it is", "Service"],
        empty="No domain's SPF record names anything that can send.",
        about=("Domain", "Allowed to send"),
    )
    needed = Section(
        "Records to publish",
        ["Domain", "For", "Type", "Name", "Value", "Why", "First"],
        empty="Every domain has the records it needs."
        if not any(h.failed for h in healths)
        else "Some domains' records couldn't be read.",
        about=("Domain", "For"),
    )
    behind = Section(
        "Mail that goes round the filter",
        ["Domain", "Filter", "Can go round it", "What stops it"],
        empty="No domain has another filtering service in front of Microsoft 365."
        if not any("MX" in h.failed for h in healths)
        else "Some domains' records couldn't be read.",
        about=("Domain",),
    )
    parts = mp.parts(snap)
    for h in healths:
        goes, service = _goes(h)
        does, gaps, reports = _dmarc(h)
        ready, step = _stricter(h)
        blind = h.unknown("SPF")
        faults = [i.detail for i in dnscheck.issues(h) if i.area == "SPF" and i.severity in ("high", "medium")]
        setup.add(
            [
                h.domain,
                goes,
                service,
                h.mx if h.sends_mail else "",
                NOT_KNOWN if blind else SPF_ENDS.get(h.spf_all, h.spf_all) if h.spf else "No record",
                NOT_KNOWN if blind else "No record" if not h.spf else "No" if faults else "Yes",
                faults if h.spf and not blind else "",
                NOT_KNOWN if blind else h.spf_lookups,
                does,
                does if does in (NOT_KNOWN, "No record") else "Yes" if gaps else "No",
                gaps or "",
                reports,
                ready,
                step,
            ]
        )
        if not blind:
            for what, kind, name in _allowed(h):
                allowed.add([h.domain, what, kind, name])
        for record in _to_publish(h):
            needed.add([h.domain, *record])
        if h.behind_gateway or goes == FILTER:
            read = parts.get("connectors") == "read" and parts.get("rules") == "read"
            open_, by = _locked(snap, h.domain) if read else (NOT_KNOWN, "")
            behind.add([h.domain, service or ", ".join(h.mx), open_, by])
    out.sections = [setup, allowed, needed, behind, _mail_for(snap, now)]


def _mail_for(snap: TenantSnapshot, now: datetime) -> Section:
    """Each domain Exchange takes mail for, what it does with it, and when it last had any."""
    accepted = snap.objects("mailboxes", "accepted_domain")
    table = Section(
        "Domains Exchange takes mail for",
        ["Domain", "Default", "Where its mailboxes are", "Mail in the last 30 days", "Last mail"],
        empty="No domains were found." if accepted is not None else "Domains couldn't be read.",
        about=("Domain",),
    )
    counted = snap.objects("mail_flow", "mail_flow")
    flow = {as_text(r.get("_id")).lower(): r.get("days") or {} for r in counted or []}
    status = (snap.objects("mail_flow", "mail_flow_status") or [{}])[0]
    since = parse_ts(status.get("watchedFrom"))
    # Mail is only known to be missing once every day of the month was counted.
    whole = since is not None and since <= now - timedelta(days=BUSY_DAYS) and not status.get("reason")
    start = (now - timedelta(days=BUSY_DAYS)).date().isoformat()
    for d in sorted(accepted or [], key=lambda d: as_text(d.get("DomainName")).lower()):
        name = as_text(d.get("DomainName"))
        busy = [day for day, found in flow.get(name.lower(), {}).items() if found]
        last = max(busy, default="")
        had = "Yes" if last >= start and last else "No" if whole and name.lower() in flow else NOT_KNOWN
        where = KINDS_OF_DOMAIN.get(as_text(d.get("DomainType")), as_text(d.get("DomainType"))) or NOT_KNOWN
        table.add([name, "Yes" if d.get("Default") else "No", where, had, last])
    if counted is None:
        table.unread = ("Mail in the last 30 days", "Last mail")
    return table
