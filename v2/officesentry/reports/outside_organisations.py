"""Outside organisations: which other companies can still reach something here, and through what.

Guests, shared files, channels, sites, email lists and forwarding each have a report of their own, with a row per
guest or file. This one puts them together by the domain after the "@", so one supplier can be asked about at once.
Somebody using a personal address (Gmail and the like) could be from anywhere, so those are listed one by one instead.

Each way in comes from the report that shows it, and is only used when the person reading can open that report
(``DataReport.may_use``). Reads stored data only.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .. import azure, azure_facts
from ..checks.groups import m365_groups
from ..collectors.distribution_lists import EXTERNAL_TYPES
from ..collectors.sharepoint_logins import guest_address
from ..collectors.sharepoint_lookup import is_system_site
from ..devices import parse_ts
from ..item_access import shared_items
from ..licences import last_sign_in
from ..mailflow import forwarding_allowed, inbox_rule_risk, is_external, is_personal_address, mailbox_forwarding
from ..outsiders import from_outside, is_guest
from ..severity import SEVERITY_RANK
from ..snapshot import TenantSnapshot
from ..text import counted, plural, verb
from .data_reports import DataReport, Rows, Section, Tile
from .leavers import NOT_KNOWN, partly_read
from .profile.base import _day
from .profile.leavers import Stored
from .registry import report
from .site_access import _group_guests

ORGANISATIONS = "Outside organisations"
PERSONAL = "Personal addresses"
UNKNOWN = "Organisation not known"
ITEMS = "What each person has"

NOT_COLLECTED = "Nothing about guests, files or mail has been collected yet. Refresh Users on the client page."

IDLE_DAYS = 90
LISTED = 20  # files, groups and sites named in one row before "and N more"

# Why an organisation is worth a look, worst first. The first that fits names it.
SENT = "Gets mail automatically"
ADMIN = "Holds an admin role"
IDLE = f"No account used for {IDLE_DAYS} days"
ACTIVE = f"Used or invited in the last {IDLE_DAYS} days"
NO_DATES = "Sign-in dates not known"
NO_ACCOUNT = "No account here"
STOPPED = "Exchange stops mail going there"
FLAGS = {SENT: "high", ADMIN: "high", IDLE: "medium"}
ORDER = (SENT, ADMIN, IDLE, ACTIVE, NO_DATES, NO_ACCOUNT, STOPPED)

# The ways in, in the order they're listed for a person.
ACCOUNT = "Account here"
ROLE = "Admin role"
AZURE = "Azure role"
FORWARD = "Mail forwarding"
FILES = "Files and folders"
SITES = "SharePoint sites"
GROUPS = "Teams and groups"
CHANNELS = "Private and shared channels"
LISTS = "Email lists"
WAYS = (ROLE, AZURE, FORWARD, FILES, SITES, GROUPS, CHANNELS, LISTS, ACCOUNT)

EDITS = ("Edit", "Full control")


@dataclass
class Outsider:
    """One address outside the organisation and what it can reach."""

    address: str
    account: dict | None = None
    has: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    # Files by id, with their names: two files can have the same one.
    files: dict[str, str] = field(default_factory=dict)
    edits: set[str] = field(default_factory=set)
    # Whether mail still gets there: Exchange may block what a mailbox or rule is set to send on.
    sent: bool = False
    powerful: bool = False
    # False when every address here is the client's own, so only the account says they're from outside.
    placed: bool = True

    @property
    def domain(self) -> str:
        if not self.placed:
            return UNKNOWN
        return self.address.rsplit("@", 1)[1]

    @property
    def personal(self) -> bool:
        return self.placed and is_personal_address(self.address)

    @property
    def ways(self) -> list[str]:
        there = {ACCOUNT: self.account is not None, FILES: bool(self.files)}
        return [w for w in WAYS if there.get(w) or self.has.get(w)]


def address_of(value) -> str:
    """The address in what Microsoft gives for somebody outside: the address itself, the sign-in name a guest account
    has here (``jo_partner.example#EXT#@...``) or a SharePoint login. "" when it's only a name."""
    text = value.strip().lower().rsplit("|", 1)[-1] if isinstance(value, str) else ""
    if "urn:spo:guest#" in text:
        text = text.split("urn:spo:guest#", 1)[1]
    if "#ext#" in text:
        text = guest_address(text, None)
    name, _, domain = text.rpartition("@")
    return text if name and domain else ""


def address_domain(value) -> str:
    """What's after the last @, in lower case, or ""."""
    return value.rpartition("@")[2].strip().lower() if isinstance(value, str) and "@" in value else ""


class _Reader:
    """Everybody outside, by address, from the client's stored data and only what the person reading may see."""

    def __init__(self, snap: TenantSnapshot, now: datetime, out: DataReport):
        self.snap, self.now, self.out = snap, now, out
        self.stored = Stored(snap, now)
        self.domains = self.stored.domains
        self.people: dict[str, Outsider] = {}
        # Accounts from outside with no address outside: an admin can invite somebody who has an account already, and
        # they keep the address they had here. By that address, or by id when there's none.
        self.unplaced: dict[str, Outsider] = {}
        self.missing: list[str] = []
        self.partly: Counter = Counter()  # what was read, but not to the end: how many channels, lists, groups or sites
        self.unnamed: set[str] = set()  # outsiders Microsoft only gives a name for
        self.anyone = 0  # files anybody with the link can open
        self.read = 0  # how many kinds of data were there to read

        users = snap.objects("users", "user")
        # A sign-in name always ends in one of the client's own domains, also one mail isn't set up for.
        names = [address_domain(u.get("userPrincipalName")) for u in users or []]
        self.own = self.domains | {n for n in names if n}
        # Usually a guest, but an admin can make an outside account a member, and cross-tenant sync does so itself.
        outside = [u for u in users or [] if from_outside(u)]
        self.dated = any(u.get("signInActivityAvailable") for u in users or [])
        self.by_id: dict[str, str] = {}
        for u in outside:
            address = self._home(u)
            if self._who(address) is None:
                shown, address = address or u.get("displayName") or u["_id"], address or u["_id"]
                self.unplaced.setdefault(address, Outsider(shown, placed=False))
            self.by_id[u["_id"]] = address
        self.addresses = set(self.by_id.values())
        guests = self._got("guests", users, "guest accounts")
        members = self._got("all-users", users, "guest accounts")
        self.listed = guests and members
        for u in outside:
            if not (guests if is_guest(u) else members):
                continue
            if who := self._known(self.by_id[u["_id"]]):
                who.account = u
        self._files()
        self._sites_and_groups()
        self._channels()
        if not self.stored.no_exchange:
            self._mail()
        self._roles()

    def _got(self, key: str, rows, words: str) -> bool:
        """Whether there's something to read, and the person reading may see it. What wasn't collected is noted."""
        if not self.out.may_use(key):
            return False
        if rows is None:
            if words not in self.missing:
                self.missing.append(words)
            return False
        self.read += 1
        return True

    def _home(self, user: dict) -> str:
        """The address an outside account has where it comes from. One made a member can be given an address here
        too, and then only its sign-in name still says where it's from."""
        found = [a for a in (address_of(user.get("mail")), address_of(user.get("userPrincipalName"))) if a]
        return next((a for a in found if is_external(a, self.own)), found[0] if found else "")

    def _who(self, value) -> Outsider | None:
        """The person outside at an address; None for one of the client's own, or for only a name."""
        address = address_of(value)
        if not address or (self.own and not is_external(address, self.own)):
            return None
        return self.people.setdefault(address, Outsider(address))

    def _known(self, value) -> Outsider | None:
        """As ``_who``, and also somebody only their account says is from outside."""
        return self._who(value) or self.unplaced.get(address_of(value) or value)

    def _files(self) -> None:
        status = (self.snap.objects("shared_files", "scan_status") or [None])[0] or {}
        if status.get("reason") == "no_sharepoint":
            return
        rows = shared_items(self.snap, self.now) if status.get("available") else None
        if not self._got("file-permissions", rows, "shared files"):
            return
        for i in rows or []:
            if not isinstance(i, dict):
                continue
            key = i.get("_id") or i.get("webUrl") or i.get("path") or ""
            name = i.get("name") or i.get("path") or "A file"
            self.anyone += i.get("exposure") == "anyone"
            # Scans from before each grant was kept only say who's outside.
            grants = i.get("grants")
            if grants is None:
                grants = [{"who": w, "outside": True, "kind": "guest"} for w in i.get("externalPeople") or []]
            for g in grants:
                if not isinstance(g, dict) or not g.get("outside") or g.get("kind") != "guest":
                    continue
                ends = parse_ts(g.get("expires"))
                if ends and ends < self.now:
                    continue  # it opens nothing any more
                if not address_of(g.get("who")):
                    self.unnamed.add(g.get("who") or "")
                elif who := self._known(g["who"]):
                    who.files[key] = name
                    if g.get("can") in EDITS:
                        who.edits.add(key)

    def _sites_and_groups(self) -> None:
        groups = m365_groups(self.snap)
        if self._got("group-membership", groups, "groups"):
            for g in groups or []:
                self.partly["group"] += not g.get("examined") or g.get("memberIdsComplete") is False
                ids = {self.by_id.get(m) for m in g.get("memberIds") or [] if isinstance(m, str)}
                for address in {a for a in ids if a} | {a for a in g.get("guests") or [] if isinstance(a, str)}:
                    if who := self._known(address):
                        who.has[GROUPS].add(g.get("displayName") or "Unnamed group")
        status = (self.snap.objects("site_access", "access_status") or [None])[0] or {}
        if status.get("reason") == "no_sharepoint":
            return
        sites = self.snap.objects("site_access", "site") if status.get("available") else None
        if not self._got("site-access", sites, "sites"):
            return
        by_id = {g["_id"]: g for g in groups or []}
        for s in sites or []:
            if not isinstance(s, dict) or is_system_site(s.get("url"), s.get("template")):
                continue
            self.partly["site"] += (s.get("guestCount") or 0) > len(s.get("guests") or [])
            # A member of the site's own group is listed with the group.
            _, listed = _group_guests(s, by_id) if self.out.may_use("group-membership") else (None, set())
            for address in s.get("guests") or []:
                if isinstance(address, str) and address.lower() not in listed and (who := self._known(address)):
                    who.has[SITES].add(s.get("name") or s.get("url") or "A site")

    def _channels(self) -> None:
        teams = self.snap.objects("teams", "team")
        status = (self.snap.objects("teams", "teams_status") or [None])[0] or {}
        parts = status.get("parts") if isinstance(status.get("parts"), dict) else {}
        read = teams if parts.get("channels") == "read" and parts.get("members") == "read" else None
        if not self._got("teams", read, "Teams channels"):
            return
        for team in read or []:
            self.partly["team"] += team.get("channels") is None
            for c in team.get("channels") or []:
                if not isinstance(c, dict) or c.get("type") not in ("private", "shared"):
                    continue  # everybody in the team is in a standard channel
                members = c.get("members") or []
                self.partly["channel"] += c.get("membersRead") is not True or (c.get("memberCount") or 0) > len(members)
                for m in members:
                    if not isinstance(m, dict):
                        continue
                    known = address_of(m.get("email")) in self.addresses  # an outside account that is a member here
                    if not (known or m.get("external") or m.get("role") == "guest"):
                        continue
                    if not address_of(m.get("email")):
                        self.unnamed.add(m.get("name") or "")
                    elif who := self._known(m["email"]):
                        who.has[CHANNELS].add(f"{team.get('displayName') or 'A team'}: {c.get('name') or 'a channel'}")

    def _mail(self) -> None:
        known = bool(self.domains)  # without the client's own domains, nobody can say which address is outside
        leaves = forwarding_allowed(self.snap.objects("mailboxes", "outbound_spam_policy")) != "No"
        boxes = self.stored.boxes if known else None
        if self._got("mailboxes", boxes, "mail forwarding"):
            for m in boxes or []:
                if who := self._who(mailbox_forwarding(m)):
                    who.has[FORWARD].add(f"Everything sent to {m.get('PrimarySmtpAddress') or m['_id']}")
                    who.sent |= leaves
        rules = self.snap.objects("inbox_rules", "inbox_rule") if known else None
        if self._got("inbox-rules", rules, "inbox rules"):
            for r in rules or []:
                if not r.get("isEnabled", True):
                    continue
                for address in inbox_rule_risk(r, self.domains).external:
                    if who := self._who(address):
                        who.has[FORWARD].add(f"Mail an inbox rule picks out for {r.get('mailbox') or 'a mailbox'}")
                        who.sent |= leaves
        lists = self.snap.objects("distribution_lists", "distribution_list") if known else None
        if self._got("distribution-lists", lists, "distribution lists"):
            for g in lists or []:
                members = g.get("members") or []
                self.partly["email list"] += not g.get("membersRead") or (g.get("memberCount") or 0) > len(members)
                for m in members:
                    known = m.get("type") in EXTERNAL_TYPES or address_of(m.get("address")) in self.addresses
                    if known and (who := self._known(m.get("address"))):
                        who.has[LISTS].add(g.get("DisplayName") or g.get("Name") or "Unnamed list")

    def _roles(self) -> None:
        if self._got("admins", self.stored.assignments, "admin roles"):
            for uid, names in (self.stored.assignments or {}).items():
                if uid in self.by_id and (who := self._known(self.by_id[uid])):
                    who.has[ROLE] |= names
                    who.powerful |= bool((self.stored.roles.get(uid) or {}).get("privileged"))
        if not azure.shown(self.snap.conn, self.snap.tenant):
            return
        if self._got("azure-security", self.stored.azure_roles, "Azure roles"):
            for uid, address in self.by_id.items():
                for name, place, level in (self.stored.azure_roles or {}).get(uid.lower(), ()):
                    if who := self._known(address):
                        who.has[AZURE].add(f"{name} on {place}")
                        who.powerful |= level in azure_facts.STRONG

    # -- When somebody was last here -------------------------------------------------------------------

    def seen(self, who: Outsider) -> datetime | None:
        return last_sign_in(who.account) if who.account else None

    def status(self, people: list[Outsider]) -> str:
        if any(p.sent for p in people):
            return SENT
        if any(p.powerful for p in people):
            return ADMIN
        accounts = [p.account for p in people if p.account]
        if not accounts:
            if all(p.ways == [FORWARD] for p in people):
                return STOPPED
            return NO_ACCOUNT if self.listed else NO_DATES
        if not self.dated:
            return NO_DATES
        since = self.snap.read_at("users", self.now) - timedelta(days=IDLE_DAYS)
        dates = [d for a in accounts for d in (last_sign_in(a), parse_ts(a.get("createdDateTime"))) if d]
        return ACTIVE if any(d >= since for d in dates) else IDLE


@report(
    "outside-organisations",
    "Outside organisations",
    "Which other companies can still reach something here, and through what: guest accounts, files, teams, sites, "
    "mail and admin roles, by the domain of their address.",
    (
        "users",
        "shared_files",
        "groups",
        "site_access",
        "teams",
        "mailboxes",
        "inbox_rules",
        "distribution_lists",
        "admin_roles",
        "tenant_profile",
    ),
    group="identity",
    order=81,
    keywords="suppliers vendors partners third parties third party external companies organizations contractors "
    "guests by company domain supply chain who has access offboard supplier personal gmail addresses",
    uses=("sharing",),
    draws_on=(
        "guests",
        "all-users",
        "file-permissions",
        "group-membership",
        "site-access",
        "teams",
        "mailboxes",
        "inbox-rules",
        "distribution-lists",
        "admins",
        "azure-security",
    ),
    compared=False,
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    r = _Reader(snap, now, out)
    if not r.read:
        out.unavailable = NOT_COLLECTED
        return
    companies: dict[str, list[Outsider]] = defaultdict(list)
    private: list[Outsider] = []
    for p in sorted((p for p in [*r.people.values(), *r.unplaced.values()] if p.ways), key=lambda p: p.address):
        if p.personal:
            private.append(p)
        else:
            companies[p.domain].append(p)

    organisations = Section(
        ORGANISATIONS,
        ["Organisation", "People", "Through", "Files and folders", "Of them, can edit", "Last sign-in", "Status"],
        intro="Every domain somebody outside has an address at, those to look at first at the top. When the work with "
        "a company has finished, everything it still has is in the last table.",
        empty="Nobody from another organisation can reach anything in the data collected.",
        compare=False,
        filter_columns=("Through", "Status"),
        about=("Organisation",),
    )
    single = Section(
        PERSONAL,
        ["Address", "Name", "Through", "Files and folders", "Of them, can edit", "Last sign-in", "Status"],
        intro="Addresses anybody can sign up for, so nothing says who they work for, and access doesn't end when "
        "they leave a job. Ask people to use their work address where they have one.",
        empty="Nobody uses a personal address in the data collected.",
        compare=False,
        filter_columns=("Through", "Status"),
        about=("Address",),
    )
    for table, found in ((organisations, companies), (single, {p.address: [p] for p in private})):
        rows = [(name, people, r.status(people)) for name, people in found.items()]
        rows.sort(key=lambda x: (ORDER.index(x[2]), -sum(len(p.files) for p in x[1]), -len(x[1]), x[0]))
        for name, people, status in rows:
            second = len(people) if table is organisations else (people[0].account or {}).get("displayName") or ""
            table.add([name, second, *_reach(r, people), status], FLAGS.get(status))

    items = Section(
        ITEMS,
        ["Organisation", "Who", "Through", "What", "Details"],
        intro="One row for each way in, by organisation. To take access away, remove the account and stop "
        "sharing the files: a file shared by a link that needs no account stays open without one.",
        empty="Nobody from outside in the data collected.",
        compare=False,
        group="Organisation",
        filter_columns=("Through",),
        about=("Who", "Through", "What"),
    )
    for p in [*(p for name in sorted(companies) for p in companies[name]), *private]:
        home = "Personal address" if p.personal else p.domain
        for way in p.ways:
            what, details, flag = _way(r, p, way)
            items.add([home, p.address, way, what, details], flag)
    out.sections = [organisations, single, items]
    _tiles(out, organisations, single, companies, r)
    _notes(out, r, companies.get(UNKNOWN, []))


def _reach(r: _Reader, people: list[Outsider]) -> list:
    ways = {w for p in people for w in p.ways}
    files = {f for p in people for f in p.files}
    edits = {f for p in people for f in p.edits}
    last = max(filter(None, map(r.seen, people)), default=None)
    known = r.dated and any(p.account for p in people)
    shown = r.out.may_use("file-permissions") and "shared files" not in r.missing
    return [
        [w for w in WAYS if w in ways],
        len(files) if shown else NOT_KNOWN,
        len(edits) if shown else NOT_KNOWN,
        last.date().isoformat() if last else "Never" if known else NOT_KNOWN,
    ]


def _some(names) -> list[str]:
    names = sorted(names, key=str.lower)
    return names[:LISTED] + ([f"and {len(names) - LISTED:,} more"] if len(names) > LISTED else [])


def _way(r: _Reader, p: Outsider, way: str) -> tuple[object, str, str | None]:
    """What somebody has through one way in, anything to know about it, and its flag."""
    if way == ACCOUNT:
        return _account(r, p)
    if way == FILES:
        edits = len(p.edits)
        details = (
            f"Can edit {f'{edits:,} of ' if edits < len(p.files) else ''}{counted(len(p.files), 'file or folder')}"
        )
        return _some(p.files.values()), details if edits else "Can only view", "medium" if edits else None
    if way == FORWARD:
        return (
            _some(p.has[way]),
            "Check somebody here agreed to it" if p.sent else "Exchange is set not to let it leave",
            "high" if p.sent else None,
        )
    if way in (ROLE, AZURE):
        return _some(p.has[way]), "Check they still need it", "high" if p.powerful else None
    return _some(p.has[way]), "", None


def _account(r: _Reader, p: Outsider) -> tuple[str, str, str | None]:
    u, last = p.account or {}, r.seen(p)
    invited = _day(u.get("createdDateTime"))
    said = [] if is_guest(u) else ["set up as a member"]
    if invited:
        said.append(f"added {invited}")
    if u.get("accountEnabled") is False:
        said.append("sign-in blocked")
    if u.get("externalUserState") == "PendingAcceptance":
        said.append("invitation not accepted")
    elif last:
        said.append(f"last signed in {_day(last)}")
    elif u.get("signInActivityAvailable"):
        said.append("never signed in")
    idle = r.status([Outsider(p.address, u)]) == IDLE
    text = ", ".join(said)
    return u.get("displayName") or "No name", text[:1].upper() + text[1:], "low" if idle else None


def _tiles(out: DataReport, organisations: Section, single: Section, companies, r: _Reader) -> None:
    whole = not r.missing and not +r.partly and out.sees_all
    unsure = "Not everything could be checked"
    worst = min((f for f in organisations.flags if f), key=SEVERITY_RANK.get, default=None)
    idle = sum(row[-1] == IDLE for row in organisations.rows)
    n = len(organisations.rows)
    out.tiles = [
        Tile(
            "Outside organisations",
            n if n or whole else NOT_KNOWN,
            f"{counted(sum(map(len, companies.values())), 'person')} between them" if n else "" if whole else unsure,
            rows=Rows(ORGANISATIONS),
        ),
        Tile(
            "To look at first",
            organisations.flagged if organisations.flagged or whole else NOT_KNOWN,
            "Mail sent on, an admin role, or accounts nobody uses"
            if organisations.flagged
            else "None found"
            if whole
            else unsure,
            "bad" if worst == "high" else "warn" if worst else "ok" if whole else None,
            Rows(ORGANISATIONS, flagged=True),
        ),
        Tile(
            f"Not used for {IDLE_DAYS} days",
            idle if r.dated else NOT_KNOWN,
            "Organisations whose accounts have all gone quiet" if r.dated else "Sign-in dates need Entra ID P1",
            ("warn" if idle else "ok") if r.dated else None,
            Rows(ORGANISATIONS, {"Status": IDLE}),
        ),
        Tile(
            "Personal addresses",
            len(single.rows),
            "Gmail, Outlook.com and the like",
            "warn" if single.rows else None,
            Rows(PERSONAL),
        ),
    ]


def _notes(out: DataReport, r: _Reader, unplaced: list[Outsider]) -> None:
    if n := len(unplaced):
        admins = sum(bool(p.has.get(ROLE) or p.powerful) for p in unplaced)
        who = "They hold" if n == 1 else f"{admins:,} of them {verb(admins, 'holds', 'hold')}"
        out.notes.append(
            f"{plural(n, 'person signs', 'people sign')} in with another organisation's account, but Microsoft gives "
            "no address for them outside this client, so nobody can say which organisation it is."
            + (f" {who} an admin role." if admins else "")
            + f" See {UNKNOWN}, under {ITEMS}."
        )
    if r.missing:
        out.notes.append(
            f"Not checked, because the data hasn't been collected or couldn't be read: {', '.join(r.missing)}."
        )
    if some := [plural(n, what) for what, n in (+r.partly).items()]:
        out.notes.append(
            f"Not everybody in these could be read, so somebody outside could be missing: {', '.join(some)}."
        )
    if part := partly_read(
        r.snap,
        ("users", "shared_files", "groups", "site_access", "teams", "mailboxes", "inbox_rules", "distribution_lists"),
    ):
        out.notes.append(part)
    said = [
        "An organisation is the domain after the @, so a company with two domains is listed twice. Organisations "
        "trusted in Entra's cross-tenant settings are only known by an ID, and are in Trusted organisations and "
        "locations.",
        "Two other ways in aren't counted here: partners with delegated admin access (GDAP), which the Microsoft 365 "
        "admin centre lists, and apps made by other companies, which are in Apps and consents.",
    ]
    if r.anyone:
        said.append(
            f"{counted(r.anyone, 'file or folder')} {verb(r.anyone, 'is', 'are')} shared with anyone who has the link, "
            "so nobody can say which organisations open them: see Shared files."
        )
    if n := len(r.unnamed - {""}):
        said.append(
            f"Microsoft gives only a name for {plural(n, 'person', 'people')} from outside, not an address, so "
            f"{verb(n, 'their organisation', 'their organisations')} can't be told."
        )
    out.footnote = " ".join(said)
