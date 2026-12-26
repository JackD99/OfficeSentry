"""Questions about email that need several sources at once: signs that somebody is in a mailbox who shouldn't be, what's
left over when people leave, what depends on a mailbox, who gets in from outside, and what couldn't be read."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta

from ... import mailprotection as mp
from ...collectors import REGISTRY
from ...collectors.email_threats import DURING_SCAN, WENT_PAST
from ...coverage import free_skus
from ...devices import iso_day, parse_ts
from ...licences import sku_name
from ...mailflow import inbox_rule_risk, is_external, is_personal_address, mailbox_forwarding
from ...signins import OPEN_RISK
from ...snapshot import TenantSnapshot
from ...usage import plan_names
from ...values import as_text
from ..auto_replies import _sending
from ..auto_replies import state as reply_state
from ..data_reports import DataReport, Section
from ..leavers import is_leaver
from ..mail_reports import NOT_COLLECTED, _no_exchange
from ..registry import source
from .mail_tables import (
    ADMIN,
    BLOCKED,
    BOTH,
    GUEST,
    NO_EXCHANGE,
    NOT_KNOWN,
    OUTSIDER,
    WAYS,
    _Access,
    _asked,
    _kind,
    _Known,
    _warnings,
)

EVERYWHERE = ("mailboxes", "users", "inbox_rules", "distribution_lists", "mail_protection")


def _started(snap: TenantSnapshot, out: DataReport) -> _Known | None:
    if snap.objects("mailboxes", "mailbox") is None:
        out.unavailable = NOT_COLLECTED
    elif _no_exchange(snap):
        out.unavailable = NO_EXCHANGE
    return None if out.unavailable else _Known(snap)


# -- Signs of a break-in -------------------------------------------------------------------------

# Each sign, with what it's read from, in the order to deal with them.
RISKY = "Microsoft says the account is at risk"
CLICKED = "Clicked a dangerous link and may have gone on"
HIDES = "An inbox rule hides warnings"
RULE = "An inbox rule that attackers use"
SENDS_OUT = "Mail forwarded outside"
OLD_WAY = "Signed in with an older mail app"
READ_FROM = {
    RISKY: "risky_users",
    CLICKED: "email_threats",
    HIDES: "inbox_rules",
    RULE: "inbox_rules",
    SENDS_OUT: "mailboxes",
    OLD_WAY: "legacy_signins",
}
FIRST = {
    RISKY: "Reset the password, sign them out everywhere and check their sign-ins",
    CLICKED: "Ask what they typed, and reset the password if they gave it",
    HIDES: "Look at the rule, and remove it if they didn't make it",
    RULE: "Look at the rule, and remove it if they didn't make it",
    SENDS_OUT: "Ask them who the address is, and turn it off if they don't know",
    OLD_WAY: "Find out what signs in, and turn off POP, IMAP and SMTP AUTH",
}


@source(
    "mail-break-ins",
    "Signs that somebody is in a mailbox",
    "Mailboxes with a warning sign: a risky rule, mail sent outside, a dangerous link, an account at risk.",
    ("mailboxes", "users", "inbox_rules", "risky_users", "legacy_signins", "email_threats", "admin_roles"),
    needs=(*BOTH, "reports.security"),
    staff_only=True,
)
def mail_break_ins(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    known = _started(snap, out)
    if known is None:
        return
    signs: dict[str, dict[str, None]] = defaultdict(dict)
    boxes = {m["_id"]: m for m in known.boxes}
    by_user = {u["_id"]: m["_id"] for m in known.boxes if (u := known.of(m))}

    def of_person(user_id, name) -> str | None:
        user = known.users.get(as_text(user_id)) or known.names.person(as_text(name))[1]
        return by_user.get(user["_id"]) if user else None

    found = [(of_person(r.get("userId"), r.get("user")), RISKY)
             for r in snap.objects("risky_users", "risky_user") or [] if r.get("state") in OPEN_RISK]  # fmt: skip
    found += [(of_person(None, c.get("person")), CLICKED)
              for c in snap.objects("email_threats", "link_click") or []
              if c.get("outcome") in (WENT_PAST, DURING_SCAN)]  # fmt: skip
    for r in snap.objects("inbox_rules", "inbox_rule") or []:
        if not r.get("isEnabled", True):
            continue
        risk, box = inbox_rule_risk(r, known.domains or set()), as_text(r.get("mailboxId"))
        if _warnings(r):
            found.append((box, HIDES))
        elif risk.severity == "high":
            found.append((box, RULE))
    for m in known.boxes:
        target = mailbox_forwarding(m)
        if target and known.outside(target):
            found.append((m["_id"], SENDS_OUT))
    found += [(of_person(r.get("userId"), r.get("user")), OLD_WAY)
              for r in snap.objects("legacy_signins", "legacy_signin") or [] if r.get("succeeded")]  # fmt: skip
    for box, sign in found:
        if box in boxes:
            signs[box][sign] = None
    table = Section(
        "Mailboxes with a warning sign",
        ["Mailbox", "Account", "Signs", "What they are", "What to do first", "MFA", "Admin", "Admin roles"],
        intro="One sign often has a good reason. Two or more together are worth dropping other work for.",
        empty="No mailbox has a warning sign.",
        needs=tuple(dict.fromkeys(READ_FROM.values())),
        about=("Mailbox",),
        optional=("Admin roles",),
    )
    for box, mine in sorted(signs.items(), key=lambda s: (-len(s[1]), as_text(boxes[s[0]].get("PrimarySmtpAddress")))):
        user, held = known.of(boxes[box]), [s for s in READ_FROM if s in mine]
        table.add(
            [
                as_text(boxes[box].get("PrimarySmtpAddress")),
                known.account(user),
                len(held),
                held,
                FIRST[held[0]],
                known.mfa(user),
                known.admin(user),
                known.admin_roles(user),
            ],
            "high" if len(held) > 1 else "medium",
            person=user["_id"] if user else None,
        )
    known.mark(table, ADMIN | {"mfa_registration": ("MFA",)})
    risky = (snap.objects("risky_users", "risky_user_status") or [{}])[0].get("available")
    old = (snap.objects("legacy_signins", "legacy_signin_status") or [{}])[0].get("available")
    clicks = ((snap.objects("email_threats", "email_threats_status") or [{}])[0].get("parts") or {}).get("clicks")
    missed = [
        words
        for words, read in (
            ("accounts Microsoft says are at risk", risky is True),
            ("dangerous links people clicked", clicks == "read"),
            ("inbox rules", snap.has("inbox_rules")),
            ("sign-ins with older mail apps", old is True),
        )
        if not read
    ]
    if missed:
        out.notes.append(f"Not looked at here, as they couldn't be read or aren't in the licence: {', '.join(missed)}.")
    out.sections = [table]


# -- Leavers, starters and what depends on a mailbox ---------------------------------------------


@source(
    "mail-loose-ends",
    "What people leaving and joining means for email",
    "What's still open in each leaver's mailbox, what depends on each mailbox, and how new people are set up.",
    (*EVERYWHERE, "mobile_devices", "auto_replies", "user_details", "tenant_profile"),
    needs=BOTH,
)
def mail_loose_ends(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    known = _started(snap, out)
    if known is None:
        return
    if not known.users:
        out.unavailable = "User data hasn't been collected yet. Refresh Users on the client page."
        return
    access = _Access(known)
    depends = _depends(snap, known, access)
    out.sections = [
        _leavers(snap, now, known, access, depends),
        _used_by(known, depends),
        _starters(snap, now, known, access),
        _no_mailbox(snap, known),
    ]


def _lists_of(snap: TenantSnapshot, known: _Known) -> tuple[dict[str, set[str]], bool]:
    """(the names of the lists each person is on, by account id; whether every list was read in full)."""
    on: dict[str, set[str]] = defaultdict(set)
    whole = snap.has("distribution_lists")
    for g in snap.objects("distribution_lists", "distribution_list") or []:
        members = [m for m in g.get("members") or [] if isinstance(m, dict)]
        whole = whole and g.get("membersRead") is True and g.get("memberCount") == len(members)
        for m in members:
            user = known.users.get(as_text(m.get("id"))) or known.names.person(as_text(m.get("address")))[1]
            if user:
                on[user["_id"]].add(as_text(g.get("DisplayName")) or as_text(g.get("PrimarySmtpAddress")))
    return on, whole


def _depends(snap: TenantSnapshot, known: _Known, access: _Access) -> dict[str, list[tuple[str, str, bool]]]:
    """(how, who or what, whether it's on) for everything that would break without a mailbox, by the mailbox's id."""
    out: dict[str, list[tuple[str, str, bool]]] = defaultdict(list)

    def add(address, how: str, by: str, on: bool = True) -> None:
        box = known.names.mailbox(address)
        if box is not None:
            out[box["_id"]].append((how, by, on))

    for m in known.boxes:
        if target := mailbox_forwarding(m):
            add(target, "Gets a mailbox's forwarded mail", as_text(m.get("PrimarySmtpAddress")))
    for r in snap.objects("inbox_rules", "inbox_rule") or []:
        for target in dict.fromkeys(inbox_rule_risk(r, known.domains or set()).forwards_to):
            by = f"{as_text(r.get('mailbox'))}: {as_text(r.get('displayName')) or 'No name'}"
            add(target, "An inbox rule sends to it", by, r.get("isEnabled", True))
    for r in mp.objects(snap, "transport_rule"):
        for target in mp.copies_to(r):
            add(target, "A mail flow rule sends to it", as_text(r.get("Name")), mp.is_live(r))
    for g in snap.objects("distribution_lists", "distribution_list") or []:
        name = as_text(g.get("DisplayName")) or as_text(g.get("PrimarySmtpAddress"))
        for m in g.get("members") or []:
            if isinstance(m, dict):
                add(as_text(m.get("address")) or as_text(m.get("id")), "On a distribution list", name)
        for owner in g.get("ManagedBy") or []:
            add(owner, "Owns a distribution list", name)
    for box_id, holders in access.by_box.items():
        for h in holders.values():
            if h.rights:
                out[box_id].append((f"Others use it: {', '.join(dict.fromkeys(h.rights))}", h.label, True))
    return out


def _used_by(known: _Known, depends: dict) -> Section:
    table = Section(
        "What depends on each mailbox",
        ["Mailbox", "Type", "Account", "How", "What or who", "On"],
        intro="What stops working, or stops arriving, if a mailbox is deleted.",
        empty="Nothing depends on another mailbox.",
        needs=EVERYWHERE,
        about=("Mailbox", "How", "What or who"),
    )
    for m in sorted(known.boxes, key=lambda m: as_text(m.get("PrimarySmtpAddress")).lower()):
        user = known.of(m)
        for how, by, on in sorted(set(depends.get(m["_id"], []))):
            name, kind = as_text(m.get("PrimarySmtpAddress")), _kind(m.get("RecipientTypeDetails"))
            table.add([name, kind, known.account(user), how, by, on], person=user["_id"] if user else None)
    return table


def _leavers(snap: TenantSnapshot, now: datetime, known: _Known, access: _Access, depends: dict) -> Section:
    table = Section(
        "Leavers' mail",
        [
            "Mailbox",
            "Type",
            "Last sign-in",
            "Loose ends",
            "Forwards to",
            "Rules sending mail on",
            "Who can open it",
            "Lists",
            "Phones",
            "Automatic reply",
        ],
        intro="Mailboxes whose owner's sign-in is blocked. A loose end is forwarding, a rule that sends mail on, a "
        "list they're still on, a phone that still syncs, or senders who hear nothing back.",
        empty="No blocked account has a mailbox.",
        needs=(*EVERYWHERE, "mobile_devices", "auto_replies"),
        about=("Mailbox",),
    )
    read, on = snap.read_at("users", now), _lists_of(snap, known)
    lists, whole = on
    rules, phones = Counter(), Counter(as_text(d.get("mailboxId")) for d in _phones(snap))
    for r in snap.objects("inbox_rules", "inbox_rule") or []:
        if r.get("isEnabled", True) and inbox_rule_risk(r, known.domains or set()).forwards_to:
            rules[as_text(r.get("mailboxId"))] += 1
    replies = {as_text(r.get("mailboxId")): r for r in snap.objects("auto_replies", "auto_reply") or []}
    reply_at = snap.read_at("auto_replies", now)
    asked_rules, asked_reply = _asked(snap, "inbox_rules", "inbox_rule"), _asked(snap, "auto_replies", "auto_reply")
    found = []
    for m in known.boxes:
        user = known.of(m)
        if user is None or known.account(user) != BLOCKED or is_leaver(user, m, read) is not True:
            continue
        box_id, on = m["_id"], sorted(lists.get(user["_id"], ()), key=str.lower)
        forwards, reply = mailbox_forwarding(m) or "", replies.get(box_id)
        sends = reply is not None and _sending(reply_state(reply, reply_at))
        replying = "On" if sends else "Off" if asked_reply(box_id) else NOT_KNOWN
        ends = [bool(forwards), rules[box_id] > 0, bool(on), phones[box_id] > 0, replying == "Off" and not forwards]
        found.append(
            (
                sum(ends),
                [
                    as_text(m.get("PrimarySmtpAddress")),
                    _kind(m.get("RecipientTypeDetails")),
                    known.last_sign_in(user),
                    sum(ends),
                    forwards,
                    rules[box_id] if rules[box_id] or asked_rules(box_id) else NOT_KNOWN,
                    [h.label for h in access.openers(box_id)] or ("" if access.read(box_id) else NOT_KNOWN),
                    on or ("" if whole else NOT_KNOWN),
                    phones[box_id] if snap.has("mobile_devices") else NOT_KNOWN,
                    replying,
                ],
                user["_id"],
            )
        )
    for ends, row, uid in sorted(found, key=lambda f: (-f[0], f[1][0].lower())):
        table.add(row, "medium" if ends > 1 else "low" if ends else None, person=uid)
    known.mark(
        table, {"mobile_devices": ("Phones",), "auto_replies": ("Automatic reply",), "distribution_lists": ("Lists",)}
    )
    return table


def _phones(snap: TenantSnapshot) -> list[dict]:
    return [d for d in snap.objects("mobile_devices", "mobile_device") or [] if not d.get("mailboxGone")]


NEW_DAYS, TEAM, MOST = 30, 3, 0.75  # a team's usual lists: at least three others, and most of them on it


def _starters(snap: TenantSnapshot, now: datetime, known: _Known, access: _Access) -> Section:
    table = Section(
        "New people's mail",
        ["Person", "Account created", "Department", "Mailbox", "Lists they're on", "Lists their team is on"]
        + ["Shared mailboxes they can open"],
        intro=f"Accounts added in the last {NEW_DAYS} days. Lists their team is on are those that most of their "
        "department is on and they aren't.",
        empty=f"No accounts were added in the last {NEW_DAYS} days.",
        needs=("mailboxes", "users", "distribution_lists", "user_details"),
        about=("Person",),
    )
    read = snap.read_at("users", now)
    lists, whole = _lists_of(snap, known)
    boxes = {u["_id"]: m for m in known.boxes if (u := known.of(m))}
    teams: dict[str, list[str]] = defaultdict(list)
    for u in known.users.values():
        if u.get("accountEnabled") and u.get("userType") != "Guest" and (d := known.department(u)):
            teams[d].append(u["_id"])
    opens: dict[str, list[str]] = defaultdict(list)
    for m in known.boxes:
        if m.get("RecipientTypeDetails") == "SharedMailbox":
            for h in access.openers(m["_id"]):
                if h.user:
                    opens[h.user["_id"]].append(as_text(m.get("PrimarySmtpAddress")))
    for u in sorted(known.users.values(), key=lambda u: as_text(u.get("createdDateTime")), reverse=True):
        created = parse_ts(u.get("createdDateTime"))
        if u.get("userType") == "Guest" or not u.get("accountEnabled") or not created:
            continue
        box = boxes.get(u["_id"])
        if created < read - timedelta(days=NEW_DAYS) or (box and _kind(box.get("RecipientTypeDetails")) != "User"):
            continue
        others = [i for i in teams.get(known.department(u), []) if i != u["_id"]]
        counts = Counter(name for i in others for name in lists.get(i, ()))
        usual = {n for n, c in counts.items() if len(others) >= TEAM and c >= MOST * len(others)}
        mine = lists.get(u["_id"], set())
        table.add(
            [
                as_text(u.get("userPrincipalName")),
                iso_day(u.get("createdDateTime")),
                known.department(u),
                "Ready" if box else "None yet" if u.get("skuIds") else "No licence",
                sorted(mine, key=str.lower) or ("" if whole else NOT_KNOWN),
                sorted(usual - mine, key=str.lower) or ("" if whole else NOT_KNOWN),
                sorted(opens.get(u["_id"], []), key=str.lower),
            ],
            person=u["_id"],
        )
    known.mark(table, {"user_details": ("Department", "Lists their team is on")})
    return table


def _no_mailbox(snap: TenantSnapshot, known: _Known) -> Section:
    table = Section(
        "Licensed for email, no mailbox",
        ["Person", "Account", "Licence", "Account created", "Last sign-in"],
        intro="Their licence includes a mailbox and Exchange has none for them. A new one can take a day to appear.",
        empty="Everyone licensed for email has a mailbox.",
        needs=("mailboxes", "users", "tenant_profile"),
        about=("Person",),
    )
    skus = snap.objects("tenant_profile", "subscribed_sku")
    free = free_skus(snap)
    paid = {}
    for sku in skus or []:
        plans = {p for p in plan_names(sku) if p.startswith("EXCHANGE_S_")} - {"EXCHANGE_S_FOUNDATION"}
        if plans and isinstance(sku.get("skuId"), str) and sku["skuId"] not in free:
            paid[sku["skuId"]] = sku_name(sku.get("skuPartNumber"))
    held = {as_text(m.get("ExternalDirectoryObjectId")) for m in snap.objects("mailboxes", "mailbox") or []}
    if skus is None:
        table.empty = "Not known: the licences haven't been collected."
    for u in sorted(known.users.values(), key=lambda u: as_text(u.get("userPrincipalName")).lower()):
        mine = [paid[s] for s in u.get("skuIds") or [] if s in paid]
        if mine and u["_id"] not in held and known.names.mailbox(as_text(u.get("userPrincipalName"))) is None:
            created, last = iso_day(u.get("createdDateTime")), known.last_sign_in(u)
            table.add([u.get("userPrincipalName"), known.account(u), mine, created, last], person=u["_id"])
    return table


# -- The odd ones out, outside organisations and what couldn't be read ----------------------------

SAME = 0.9  # a setting nine in ten mailboxes of a type share is the client's own normal
FEWEST = 10  # and it takes this many to have one
SETTINGS = WAYS | {"PopEnabled": "POP", "ImapEnabled": "IMAP"}


@source(
    "mail-odd-ones",
    "Mailboxes set up differently, and who has a way in from outside",
    "Settings that don't match the client's own normal, outside organisations with a way in, and what wasn't read.",
    (*EVERYWHERE, "quarantine", "email_threats", "mail_flow", "mailbox_usage", "domain_health", "mobile_devices"),
    needs=BOTH,
)
def mail_odd_ones(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    known = _started(snap, out)
    if known is None:
        return
    out.sections = [_different(snap, known), _organisations(snap, known), _not_read(snap)]
    if known.domains is None:
        out.notes.append("This client's own domains haven't been collected, so who is outside isn't known.")


def _different(snap: TenantSnapshot, known: _Known) -> Section:
    table = Section(
        "Settings that don't match the rest",
        ["Mailbox", "Type", "Account", "Setting", "This one", "The rest", "Like the rest"],
        intro=f"Where at least {SAME:.0%} of the client's mailboxes of that type have a setting the same way, the ones "
        "that don't.",
        empty="Every mailbox is set up like the others.",
        needs=("mailboxes", "users"),
        about=("Mailbox", "Setting"),
    )
    ways = {c["_id"]: c for c in snap.objects("mailboxes", "cas_mailbox") or []}
    groups: dict[tuple[str, str], list[tuple[dict, str]]] = defaultdict(list)
    for m in known.boxes:
        kind, way = _kind(m.get("RecipientTypeDetails")), ways.get(m["_id"], {})
        values = {label: way.get(key) for key, label in SETTINGS.items()}
        off = way.get("SmtpClientAuthenticationDisabled")
        words = {True: "On", False: "Off"}
        found = {k: words[v] for k, v in values.items() if isinstance(v, bool)}
        if way:
            found["SMTP AUTH"] = "The client's setting" if off is None else "Off" if off else "On"
        if isinstance(m.get("AuditEnabled"), bool):
            found["Mailbox auditing"] = words[m["AuditEnabled"]]
        found["Archive"] = "Off" if as_text(m.get("ArchiveStatus")) in ("", "None") else "On"
        if isinstance(m.get("LitigationHoldEnabled"), bool):
            found["Litigation hold"] = words[m["LitigationHoldEnabled"]]
        for setting, value in found.items():
            groups[kind, setting].append((m, value))
    if all(len(rows) < FEWEST for rows in groups.values()):
        table.empty = f"Not known: it takes {FEWEST} mailboxes of a type to say what's usual here."
    for (kind, setting), rows in sorted(groups.items()):
        usual, n = Counter(v for _, v in rows).most_common(1)[0]
        if len(rows) < FEWEST or n < SAME * len(rows):
            continue
        for m, value in rows:
            if value != usual:
                user = known.of(m)
                name = as_text(m.get("PrimarySmtpAddress"))
                row = [name, kind, known.account(user), setting, value, usual, f"{n} of {len(rows)}"]
                table.add(row, person=user["_id"] if user else None)
    return table


OPENS, COPIES, ON_LISTS, DIRECT = "Mailboxes they can use", "Mail sent on to them", "Lists they're on", "Connectors"


def _organisations(snap: TenantSnapshot, known: _Known) -> Section:
    table = Section(
        "Outside organisations with a way in",
        ["Domain", "Whose it is", "Ways in", OPENS, COPIES, ON_LISTS, DIRECT],
        intro="Every outside domain that can use a mailbox, is sent mail by a rule or setting, is on a distribution "
        "list or has its own connector.",
        empty="No outside organisation has a way in."
        if known.domains is not None
        else "Not known: this client's own domains haven't been collected.",
        needs=EVERYWHERE,
        about=("Domain",),
    )
    found: dict[str, dict[str, set[str]]] = defaultdict(lambda: {k: set() for k in (OPENS, COPIES, ON_LISTS, DIRECT)})

    def add(address: str, how: str, what: str) -> None:
        domain = address.rpartition("@")[2].strip().lower()
        if "." in domain and known.domains is not None and is_external(f"x@{domain}", known.domains):
            found[domain][how].add(what)

    access = _Access(known)
    names = {m["_id"]: as_text(m.get("PrimarySmtpAddress")) for m in known.boxes}
    for box_id, holders in access.by_box.items():
        for h in holders.values():
            if h.kind in (GUEST, OUTSIDER):
                add(as_text((h.user or {}).get("mail")) or h.label, OPENS, names.get(box_id, box_id))
    for m in known.boxes:
        if target := mailbox_forwarding(m):
            add(target, COPIES, names[m["_id"]])
    for r in snap.objects("inbox_rules", "inbox_rule") or []:
        if r.get("isEnabled", True):
            for target in inbox_rule_risk(r, known.domains or set()).forwards_to:
                add(target, COPIES, as_text(r.get("mailbox")))
    for r in mp.objects(snap, "transport_rule"):
        for target in mp.copies_to(r) if mp.is_live(r) else ():
            add(target, COPIES, f"Mail flow rule: {as_text(r.get('Name'))}")
    for g in snap.objects("distribution_lists", "distribution_list") or []:
        for m in g.get("members") or []:
            if isinstance(m, dict) and "@" in as_text(m.get("address")):
                add(m["address"], ON_LISTS, as_text(g.get("DisplayName")) or as_text(g.get("PrimarySmtpAddress")))
    for c in mp.objects(snap, "connector"):
        for field in ("SenderDomains", "RecipientDomains") if c.get("Enabled") is not False else ():
            for domain in mp.text_list(c.get(field)):
                name = domain.lower().removeprefix("smtp:").partition(";")[0].removeprefix("*.")
                if name != "*":
                    add(f"x@{name}", DIRECT, as_text(c.get("Name")))
    for domain, ways in sorted(found.items(), key=lambda d: (-sum(map(bool, d[1].values())), d[0])):
        whose = "Anybody can have an address" if is_personal_address(f"x@{domain}") else "An organisation"
        n = sum(map(bool, ways.values()))
        table.add([domain, whose, n, *(sorted(ways[k], key=str.lower) for k in (OPENS, COPIES, ON_LISTS, DIRECT))])
    return table


COLLECTORS = (*(c for c in EVERYWHERE if c != "users"), "quarantine", "email_threats", "mail_flow", "mailbox_usage",
              "domain_health", "mobile_devices", "auto_replies", "legacy_signins")  # fmt: skip
PARTS = {
    "rules": "Mail flow rules",
    "connectors": "Connectors",
    "presets": "Preset protection",
    "threats": "Threats caught",
    "clicks": "Links people clicked",
    "link_totals": "Link totals",
    "standard": "Microsoft's Standard settings",
    "strict": "Microsoft's Strict settings",
    "list_sender": "Senders on the allow and block list",
    "list_url": "Links on the allow and block list",
    "list_file": "Files on the allow and block list",
    "list_ip": "Addresses on the allow and block list",
} | mp.KIND_TITLES  # fmt: skip
NO_ANSWER = "Not in the licence, or its permission isn't approved"
WHY = {"unlicensed": "Not in this client's licence"}


def _not_read(snap: TenantSnapshot) -> Section:
    table = Section(
        "What couldn't be read",
        ["Part", "What it's for", "Why", "Can be fixed", "Last read"],
        intro="Email reports are missing these, so nothing found there doesn't mean nothing is wrong.",
        empty="Everything was read.",
        needs=(),
        about=("Part", "What it's for"),
    )
    latest = {
        r["collector"]: r["status"]
        for r in snap.conn.execute(
            "SELECT collector, status FROM runs WHERE id IN (SELECT MAX(id) FROM runs WHERE tenant_id = ?"
            " AND finished_at IS NOT NULL GROUP BY collector)",
            (snap.tenant["id"],),
        )
    }
    for key in COLLECTORS:
        title, last = REGISTRY[key].title, iso_day(snap.last_read(key))
        state = latest.get(key)
        if not snap.has(key):
            table.add(
                [title, "All of it", "Not collected yet" if state is None else "The collection failed", "Yes", ""]
            )
            continue
        if state not in ("succeeded", "partial"):
            table.add([title, "All of it", "The last collection failed", "Yes", last])
        elif state == "partial":
            table.add([title, "Some of it", "Microsoft didn't answer for everything", "Yes", last])
        for s in snap.objects(key, f"{'legacy_signin' if key == 'legacy_signins' else key}_status") or []:
            if s.get("available") is False:
                table.add([title, "All of it", NO_ANSWER, NOT_KNOWN, last])
            for part, how in (s.get("parts") or {}).items() if isinstance(s.get("parts"), dict) else ():
                if how != "read":
                    fixed = "No" if how in WHY else "Yes"
                    table.add(
                        [title, PARTS.get(part, part), WHY.get(how, "Microsoft refused or didn't answer"), fixed, last]
                    )
    return table
