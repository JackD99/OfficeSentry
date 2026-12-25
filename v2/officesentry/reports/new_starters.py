"""New starters, fully set up: everyone whose account was added lately, and what's still missing before they can work,
and before the account is safe. The other half of Leavers, fully closed (``leavers.py``), which decides who is a
starter and who has already left, so nobody is in both.

What somebody should have is judged by the people they work with, not by a rule of ours: the licence and the groups that
most of their department has. Reads stored data only.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .. import adminactivity, coverage, events, outsiders
from ..checks.groups import m365_groups
from ..devices import parse_ts
from ..licences import FAILED_ONLY, assignment_error, assignments, last_sign_in, never_signed_in, sku_name
from ..severity import SEVERITY_RANK
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from .data_reports import DataReport, Rows, Section, Tile, _date
from .identity_reports import Registration
from .leavers import NEW_DAYS, NOT_COLLECTED, NOT_KNOWN, is_leaver, partly_read
from .profile.base import Person
from .profile.leavers import Stored
from .registry import report

PEOPLE = "New starters"
ITEMS = "What's left for each person"

TO_DO = "Something left to do"
WAITING = "Not started yet"
UNSURE = "Nothing found, but not everything was checked"
READY = "All set"
OUTSIDE = "From outside, nothing to set up"
ORDER = (TO_DO, WAITING, UNSURE, READY, OUTSIDE)

DAYS = 90  # how long somebody is a new starter
SETTLE_DAYS = 14  # an account this new that nobody has used yet is made ready for somebody's first day

# What most of a team has: at least this share of at least this many people.
TEAM, TEAM_SHARE = 3, 0.75
COMPANY, COMPANY_SHARE = 5, 0.9
USUAL_SHARE = 0.5  # a field or a device counts as missing only where at least half of the others have it
MOVED_IN = 10  # this many new accounts, and most of the client's, is a move to Microsoft 365

# Accounts Microsoft's directory sync makes for itself.
SYNC_ACCOUNTS = ("sync_", "adtoaadsyncserviceaccount")
ADDED = ("add user",)


@dataclass(frozen=True)
class Missing:
    area: str
    found: str
    todo: str
    severity: str | None = None


@dataclass
class Starter:
    person: Person
    status: str = READY
    items: list[Missing] = field(default_factory=list)

    @property
    def worst(self) -> str | None:
        """The row's flag: nothing on an account still being made ready is late yet."""
        if self.status != TO_DO:
            return None
        return min((i.severity for i in self.items), key=lambda s: SEVERITY_RANK.get(s or "", 9), default=None)


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _share(n: int, of: int, where: str, one: str, many: str) -> str:
    """Who has something, and the verb with it: "4 of the 5 others in Finance have", "everyone else in Finance has"."""
    return f"{n} of the {of} others in {where} {many}" if n < of else f"everyone else in {where} {one}"


class _Usual:
    """What the people who were here before have: the licences and groups most of a department, or of everyone, has."""

    def __init__(self, settled: list[dict], details: dict[str, dict], holds: dict[str, set[str]]):
        self.details = details
        self.teams: dict[str, list[str]] = defaultdict(list)
        for u in settled:
            self.teams[self.department(u["_id"]).lower()].append(u["_id"])
        self.everyone = [u["_id"] for u in settled]
        self.holds = holds

    def department(self, uid: str) -> str:
        return _text((self.details.get(uid) or {}).get("department"))

    def of(self, uid: str, one: str, many: str) -> dict[str, str]:
        """What most of the people around ``uid`` have, each with who has it in words (``_share``)."""
        out: dict[str, str] = {}
        department = self.department(uid)
        for people, least, share, where in (
            (self.teams.get(department.lower(), []) if department else [], TEAM, TEAM_SHARE, department),
            (self.everyone, COMPANY, COMPANY_SHARE, "the company"),
        ):
            others = [p for p in people if p != uid]
            if len(others) < least:
                continue
            counts = Counter(h for p in others for h in self.holds.get(p, ()))
            for held, n in counts.items():
                if n >= share * len(others):
                    out.setdefault(held, _share(n, len(others), where, one, many))
        return out


class _Reader:
    """The client's stored data as this report uses it: only what the person reading may see."""

    def __init__(self, snap: TenantSnapshot, read_at: datetime, out: DataReport, users: list[dict], stored: Stored):
        self.snap, self.stored = snap, stored
        self.missing: list[str] = []
        people = snap.objects("user_details", "person") if out.may_use("all-users") else []
        if people is None:
            self.missing.append("departments and managers")
        self.details = {d["_id"]: d for d in people or [] if isinstance(d.get("_id"), str)}

        skus = snap.objects("tenant_profile", "subscribed_sku")
        self.sku_names = {
            s["skuId"]: sku_name(s.get("skuPartNumber")) for s in skus or [] if isinstance(s.get("skuId"), str)
        }
        self.free = coverage.free_skus(snap)

        starting = read_at - timedelta(days=DAYS)
        settled = [u for u in users if self._settled(u, starting)]
        self.usual_skus = _Usual(settled, self.details, {u["_id"]: self.paid(u) for u in settled})
        self.fields = [
            (key, words)
            for key, words in (("department", "department"), ("jobTitle", "job title"), ("manager", "manager"))
            if settled
            and sum(bool((self.details.get(u["_id"]) or {}).get(key)) for u in settled) >= USUAL_SHARE * len(settled)
        ]

        groups = m365_groups(snap) if out.may_use("group-membership") else []
        if groups is None:
            self.missing.append("groups")
        # Only groups whose members were all read: somebody missing from half a list may well be in the other half.
        read = [g for g in groups or [] if g.get("examined") and g.get("memberIdsComplete") is not False]
        self.group_names = {g["_id"]: g.get("displayName") or "Unnamed group" for g in read}
        self.groups: dict[str, set[str]] = defaultdict(set)
        for g in read:
            for uid in g.get("memberIds") or []:
                if isinstance(uid, str):
                    self.groups[uid].add(g["_id"])
        self.usual_groups = _Usual(settled, self.details, self.groups)

        self.registration = Registration(snap) if out.may_use("mfa") else None
        if self.registration and self.registration.note:
            self.missing.append("second factors")
        computers = stored.computers if out.may_use("devices") else {}
        if computers is None:
            self.missing.append("devices")
        self.computers = computers or {}
        have = sum(self._devices(u) > 0 for u in settled)
        self.expect_device = bool(settled and self.computers and have >= USUAL_SHARE * len(settled))
        self.roles = {}
        if out.may_use("admins"):
            self.roles = stored.roles
            if stored.assignments is None:
                self.missing.append("admin roles")
        self.whole = not self.missing and out.sees_all

    def _settled(self, u: dict, starting: datetime) -> bool:
        """Whether somebody was here before the starters, and works here: what they have is what's usual."""
        created = parse_ts(u.get("createdDateTime"))
        return bool(
            u.get("accountEnabled")
            and not outsiders.from_outside(u)
            and created
            and created < starting
            and self.paid(u)
            and not self.stored.shared_box(u)
        )

    def paid(self, u: dict) -> set[str]:
        return {s for s in u.get("skuIds") or [] if isinstance(s, str)} - self.free

    def _devices(self, u: dict) -> int:
        names = {_text(u.get(k)).lower() for k in ("userPrincipalName", "mail")} - {""}
        return sum(len(self.computers.get(n, ())) for n in names)

    # -- What's missing for one person -----------------------------------------------------------------

    def ready(self, p: Person) -> list[Missing]:
        """What an account needs before somebody's first day."""
        return [*self._licence(p), *self._groups(p), *self._directory(p)]

    def working(self, p: Person) -> list[Missing]:
        """What's only there once they've started."""
        return [*self._second_factor(p), *self._device(p)]

    def _licence(self, p: Person) -> list[Missing]:
        failed = [
            (sid, a.errors[0].code) for sid, a in (assignments(p.user) or {}).items() if a.errors and not a.active
        ]
        if failed:
            means, todo = assignment_error(failed[0][1])
            names = ", ".join(sorted(self.sku_names.get(sid, "A licence") for sid, _ in failed))
            return [Missing("Licence", f"{names} wasn't assigned: {means[:1].lower()}{means[1:]}", todo, "medium")]
        held = self.paid(p.user)
        usual = {sid: who for sid, who in self.usual_skus.of(p.id, "has", "have").items() if sid not in held}
        named = [f"{self.sku_names[sid]}, which {who}" for sid, who in usual.items() if sid in self.sku_names]
        if not held:
            if p.admin and p.id in self.roles:
                return []  # an admin's separate account does best without one
            return [
                Missing(
                    "Licence",
                    "No licence" + (f". {_and(sorted(named))}" if named else ""),
                    "Give them the licence their team has, or the account can't use email, files or the Office apps.",
                    "medium",
                )
            ]
        if not named:
            return []
        has = ", ".join(sorted(self.sku_names.get(sid, "another licence") for sid in held))
        return [
            Missing(
                "Licence",
                f"Has {has}, not {_and(sorted(named))}",
                "Check it's meant to be different from their team's.",
                "low",
            )
        ]

    def _groups(self, p: Person) -> list[Missing]:
        mine = self.groups.get(p.id, set())
        usual = sorted(
            (self.group_names[gid], who)
            for gid, who in self.usual_groups.of(p.id, "is", "are").items()
            if gid not in mine
        )
        if not usual:
            return []
        return [
            Missing(
                "Teams and groups",
                f"Not in {_and([f'{name} ({who})' for name, who in usual])}",
                "Ask their manager whether they should be, then add them.",
                "low",
            )
        ]

    def _directory(self, p: Person) -> list[Missing]:
        if p.id not in self.details:
            return []
        blank = [words for key, words in self.fields if not self.details[p.id].get(key)]
        if not blank:
            return []
        return [
            Missing(
                "Directory details",
                f"No {_and(blank, 'or')}",
                "Fill it in, so approvals, address lists and groups that go by it work.",
                "low",
            )
        ]

    def _second_factor(self, p: Person) -> list[Missing]:
        if self.registration is None or self.registration.registered(p.id) is not False:
            return []
        return [
            Missing(
                "Second factor",
                "No second factor set up",
                "Help them set up the Authenticator app or a passkey. Until then, whoever has the password may be able "
                "to set one up first.",
                "medium",
            )
        ]

    def admin(self, p: Person) -> list[Missing]:
        held = self.roles.get(p.id)
        if not held or not held["privileged"]:
            return []
        names = sorted(held["privileged_roles"] or held["privileged_eligible_roles"])
        outside = ", and signs in with another organisation's account" if p.outside else ""
        return [
            Missing(
                "Admin role",
                f"Already holds {_and(names)}{outside}",
                "Check who asked for it. A new account made an admin is also how somebody who broke in stays in.",
                "high" if held["privileged_active"] else "medium",
            )
        ]

    def _device(self, p: Person) -> list[Missing]:
        if not self.expect_device or self._devices(p.user) or not self.paid(p.user):
            return []
        return [
            Missing(
                "Device",
                "No computer or phone in Intune, though most people here have one",
                "Enrol what they work on, or check what they're using instead.",
                "low",
            )
        ]


def _and(names: list[str], word: str = "and") -> str:
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} {word} {names[-1]}"


def _unused(p: Person, days: int) -> Missing | None:
    """For an account that can sign in and never has. None while it's new enough to be waiting for its first day."""
    if never_signed_in(p.user) == FAILED_ONLY:
        return Missing(
            "First sign-in",
            "Somebody has tried to sign in, and never managed to",
            "Ask them if they're locked out. If it wasn't them, somebody is guessing the password.",
            "medium",
        )
    if days <= SETTLE_DAYS:
        return None
    return Missing(
        "First sign-in",
        f"Never signed in, {plural(days, 'day')} after the account was added",
        "Check when they start. If they aren't coming, block sign-in and take the licence back.",
        "medium",
    )


def _added_by(snap: TenantSnapshot, now: datetime) -> dict[str, str]:
    """Who made each account lately, by account id, from the directory audit log Office Sentry keeps."""
    out: dict[str, str] = {}
    keep = lambda category, activity: adminactivity._norm(activity) in ADDED  # noqa: E731
    end = parse_ts(snap.as_of) or now
    for e in events.audits_between(snap.conn, snap.tenant["id"], end - timedelta(days=DAYS + 1), end, keep=keep):
        for t in (e.get("targetResources") if isinstance(e, dict) else None) or []:
            if isinstance(t, dict) and isinstance(t.get("id"), str):
                out[t["id"]] = adminactivity._actor(e)[0]
    return out


@report(
    "new-starters",
    "New starters, fully set up",
    "Everyone whose account was added in the last 90 days, and what's still missing: a licence, a second factor, the "
    "teams and groups their department is in, a device, or a first sign-in.",
    (
        "users",
        "user_details",
        "tenant_profile",
        "mfa_registration",
        "groups",
        "devices",
        "admin_roles",
        "mailboxes",
        "admin_activity",
    ),
    group="identity",
    order=51,
    keywords="onboarding onboard joiners new starter new users new accounts new hires hr induction first day created "
    "recently added set up checklist",
    uses=("onboarding",),
    draws_on=("all-users", "group-membership", "mfa", "devices", "admins", "admin-activity"),
    compared=False,
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    users = snap.objects("users", "user")
    if users is None:
        out.unavailable = NOT_COLLECTED
        return
    stored, read = Stored(snap, now), snap.read_at("users", now)  # they may well have signed in since
    r = _Reader(snap, read, out, users, stored)

    starters: list[Starter] = []
    aside: Counter = Counter()
    since = read - timedelta(days=DAYS)
    for u in users:
        created = parse_ts(u.get("createdDateTime"))
        if (u.get("userType") or "Member") != "Member" or not created or created < since:
            continue
        p = Person(snap, u, now, stored.roles)
        if p.upn.lower().startswith(SYNC_ACCOUNTS):
            continue
        if stored.shared_box(u):
            aside["shared"] += 1
        elif not p.enabled and is_leaver(u, stored.mailbox(p), read):
            aside["left"] += 1
        else:
            starters.append(_judge(p, r, (read - created).days))
    added = _added_by(snap, now) if starters and out.may_use("admin-activity") else {}

    out.sections = _sections(starters, r, added)
    out.facts = {
        "read": read,
        "waiting": [
            (s.person.id, s.person.label, parse_ts(s.person.user.get("createdDateTime")), [i.area for i in s.items])
            for s in starters
            if s.status == TO_DO and s.person.enabled
        ],
        "statuses": Counter(s.status for s in starters),
        "whole": r.whole,
    }
    _tiles(out, starters, r)
    _notes(out, users, starters, r, aside)


def _judge(p: Person, r: _Reader, days: int) -> Starter:
    if p.outside:  # their own organisation gives them a licence, a device and a second factor
        found = r.admin(p)
        return Starter(p, TO_DO if found else OUTSIDE, found)
    s = Starter(p, items=r.ready(p))
    used = last_sign_in(p.user) is not None
    known = used or bool(p.user.get("signInActivityAvailable"))
    unused = None if used or not known or not p.enabled else _unused(p, days)
    # Nobody sets up a second factor or gets a device before they've signed in, but an admin role matters from the
    # day the account is made, and an emergency account somebody made for themselves looks like any other.
    admin = r.admin(p)
    if (not p.enabled or (known and not used)) and not unused and not admin:
        s.status = WAITING
        return s
    started = p.enabled and (used or not known)
    s.items = [*([unused] if unused else []), *admin, *(r.working(p) if started else []), *s.items]
    if s.items:
        s.status = TO_DO
    elif not r.whole or not known or (r.registration and r.registration.registered(p.id) is None):
        s.status = UNSURE
    return s


def _sections(starters: list[Starter], r: _Reader, added: dict[str, str]) -> list[Section]:
    people = Section(
        PEOPLE,
        ["Account", "Name", "Department", "Added", "Status", "What's left", "Last sign-in", "Added by"],
        intro=f"Everyone whose account was added in the last {DAYS} days. Those with something left to do come first, "
        "then accounts made ready for somebody who hasn't started. Somebody who signs in with another organisation's "
        "account but is set up as a member is listed as from outside. Compare the list with who HR says has joined: an "
        "account nobody asked for is worth a question.",
        empty=f"No accounts were added in the last {DAYS} days.",
        compare=False,
        filter_columns=("Status", "Department"),
        optional=("Added by",),
        about=("Account",),
    )
    items = Section(
        ITEMS,
        ["Account", "What", "What's missing", "What to do", "Status"],
        intro="Each thing on the list above, with what to do about it. What somebody should have is what most of "
        "their department has.",
        empty="Nothing is missing for anyone in the data collected.",
        compare=False,
        filter_columns=("What", "Status"),
        optional_across=("Status",),
        about=("Account", "What"),
    )
    if not added:
        people.columns.remove("Added by")
        people.absent, people.optional = ("Added by",), ()
    rank = lambda s: SEVERITY_RANK.get(s or "", 9)  # noqa: E731
    # Newest first within each status, since they're the ones somebody is still setting up.
    starters.sort(key=lambda s: s.person.label.lower())
    starters.sort(key=lambda s: _date(s.person.user.get("createdDateTime")), reverse=True)
    starters.sort(key=lambda s: (ORDER.index(s.status), rank(s.worst)))
    for s in starters:
        p, last = s.person, last_sign_in(s.person.user)
        seen = last.date().isoformat() if last else NOT_KNOWN
        if not last and p.user.get("signInActivityAvailable"):
            seen = never_signed_in(p.user)
        row = [
            p.label,
            p.user.get("displayName") or "",
            r.usual_skus.department(p.id),
            _date(p.user.get("createdDateTime")),
            s.status,
            [i.area for i in s.items],
            seen,
        ]
        people.add([*row, added.get(p.id, "")] if added else row, s.worst, key=p.id)
        for i in sorted(s.items, key=lambda i: rank(i.severity)):
            items.add([p.label, i.area, i.found, i.todo, s.status], i.severity if s.status == TO_DO else None)
    return [people, items]


def _tiles(out: DataReport, starters: list[Starter], r: _Reader) -> None:
    unsure = "Not everything could be checked"
    count = Counter(s.status for s in starters)
    todo = [s for s in starters if s.status == TO_DO]
    bare = sum(i.area == "Second factor" for s in todo for i in s.items)
    here = len(starters) - count[OUTSIDE]
    out.tiles = [
        Tile(
            "New starters",
            here,
            f"Added in the last {DAYS} days" + (f", and {count[OUTSIDE]} from outside" if count[OUTSIDE] else ""),
            rows=Rows(PEOPLE, {"Status": [s for s in ORDER if s != OUTSIDE]} if count[OUTSIDE] else {}),
        ),
        Tile(
            "With something left to do",
            len(todo) if todo or r.whole else NOT_KNOWN,
            ("Licence, second factor, groups or a first sign-in" if r.whole else f"At least. {unsure}")
            if todo
            else ("Nothing left to do" if here else "Nobody has joined")
            if r.whole
            else unsure,
            ("bad" if any(s.worst == "high" for s in todo) else "warn") if todo else "ok" if r.whole else None,
            Rows(PEOPLE, {"Status": TO_DO}),
        ),
    ]
    if r.registration:
        known = not r.registration.note
        out.tiles.append(
            Tile(
                "No second factor set up",
                bare if known else NOT_KNOWN,
                ("Set it up with them today" if bare else "None found") if known else unsure,
                ("bad" if bare else "ok") if known else None,
                Rows(ITEMS, {"What": "Second factor"}),
            )
        )
    out.tiles.append(
        Tile(
            WAITING,
            count[WAITING],
            "Account made, never used",
            rows=Rows(PEOPLE, {"Status": WAITING}),
        )
    )


def _notes(out: DataReport, users: list[dict], starters: list[Starter], r: _Reader, aside: Counter) -> None:
    members = sum(not outsiders.from_outside(u) and u.get("accountEnabled") is True for u in users)
    here = sum(s.person.enabled and not s.person.outside for s in starters)
    if here >= MOVED_IN and here * 2 > members:
        out.notes.append(
            f"{here} of this client's {members} accounts were added in the last {DAYS} days, which usually means they "
            "moved to Microsoft 365 then. Most of these people may not be new."
        )
    if r.missing:
        out.notes.append(
            f"Not checked, because the data hasn't been collected or couldn't be read: {', '.join(r.missing)}."
        )
    if part := partly_read(r.snap, ("users", "user_details", "groups", "devices", "admin_roles")):
        out.notes.append(part)
    if starters and not any(u.get("signInActivityAvailable") for u in users):
        out.notes.append(
            "Microsoft only says who has signed in to clients with Entra ID P1, so somebody who hasn't started yet "
            "can't be told from somebody who has."
        )
    said = []
    if n := aside["shared"]:
        said.append(
            f"{plural(n, 'new account')} {verb(n, 'belongs', 'belong')} to shared mailboxes, rooms or equipment."
        )
    if n := aside["left"]:
        said.append(
            f"{plural(n, 'person', 'people')} added in this time {verb(n, 'is', 'are')} blocked again: "
            f"see Leavers, fully closed."
        )
    said.append(
        "People are listed by when their account was added, so somebody whose account was made long before their first "
        f"day, or who came back to an old one, isn't here. A blocked account that has never been used counts as a "
        f"starter's for {NEW_DAYS} days. Guests are in Guests and sharing."
    )
    out.footnote = " ".join(said)
