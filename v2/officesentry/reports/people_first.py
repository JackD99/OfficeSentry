"""People to look at first: whose account would worry us most if somebody stole it, and why, in words.

Brings together what other reports show about each person who can sign in: their second factor, admin roles and other
ways to admin rights, risk, forwarding, rules that hide mail, sign-ins with old mail apps, other people's mailboxes,
dangerous links, phishing tests, devices and whether the account is used. There is no score. Somebody is listed when
something already looks wrong, when their account could do a lot of damage and something makes it easier to steal, or
when several things do; the reasons say which.

Each reason comes from a report of its own (``Kind.report``), and is only used when the person reading can open that
report (``DataReport.may_use``). Reads stored data only.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property

from .. import admin_routes, authmethods, clouds, coverage, laptops, phishing
from .. import identity_protection as ip
from ..collectors.email_threats import READ, UNLICENSED, WENT_PAST
from ..devices import parse_ts
from ..happenings import link_clicks
from ..licences import is_stale, last_sign_in, never_signed_in
from ..mailflow import forwarding_allowed, inbox_rule_risk, is_external, mailbox_forwarding, tenant_domains
from ..route_finder import Finder
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from .data_reports import DataReport, PageLink, Rows, Section, Tile, _device_problems
from .email_threats import COLLECTOR as EMAIL_THREATS
from .identity_reports import Enforcement, Registration, _roles
from .leavers import partly_read
from .mail_reports import OPEN, TAKES_ACCESS, _Directory, _grants, _no_exchange
from .registry import DECLARED, report

PEOPLE = "Who to look at"
TODO = "What to do about each reason"
LOOKED = "What was looked at"
NOT_COLLECTED = "User data hasn't been collected yet. Refresh Users on the client page."
NOT_KNOWN = "Not known"

# Why somebody is listed, in the order to look. The first that fits names them.
NOW = "Something looks wrong now"
DAMAGE = "Could do a lot of damage"
EASY = "Easy to steal"
FLAGS = {NOW: "high", DAMAGE: "high", EASY: "medium"}

OLD_PASSWORD_YEARS = 3
IN_USE_DAYS = 7
NAMED = 3  # mailboxes named before "and N more"
ROUTES = "routes-to-admin"
WAYS = 2  # routes to admin rights said before "and N more ways"


@dataclass(frozen=True)
class Kind:
    """One sort of reason. ``group`` is what it says about the account; ``alone`` False for what only matters beside
    something else (an old password, an unused account)."""

    title: str
    report: str
    group: str
    todo: str
    alone: bool = True


KINDS: dict[str, Kind] = {
    "risk": Kind(
        "Microsoft or an admin says the account is at risk",
        "risky-users",
        NOW,
        "Ask them about their recent sign-ins. If any weren't theirs, reset the password and sign them out everywhere.",
    ),
    "forwarding": Kind(
        "Mail is sent outside",
        "mailboxes",
        NOW,
        "Ask whether they set it up. If they didn't, turn it off and treat the account as stolen.",
    ),
    "rule": Kind(
        "An inbox rule sends mail outside",
        "inbox-rules",
        NOW,
        "Ask whether they made the rule. If they didn't, delete it and treat the account as stolen.",
    ),
    "hides": Kind(
        "An inbox rule hides mail",
        "inbox-rules",
        NOW,
        "Ask whether they made the rule. If they didn't, delete it, treat the account as stolen, and check recent "
        "invoices for changed bank details.",
    ),
    "links": Kind(
        "Went on to a dangerous link",
        "email-threats",
        NOW,
        "Ask what they typed on the page. If they aren't sure, reset the password and sign them out everywhere.",
    ),
    "threat": Kind(
        "A threat on their computer",
        "laptop-protection",
        NOW,
        "Deal with the threat before they sign in to anything else on that computer.",
    ),
    "admin": Kind(
        "Holds an admin role",
        "admins",
        DAMAGE,
        "Check they still need the role. Give people who do a separate admin account with no mailbox.",
    ),
    "routes": Kind(
        "Could get admin rights another way",
        ROUTES,
        DAMAGE,
        "Check they need it. The report says how to close each way.",
    ),
    "mailbox": Kind(
        "Can open someone else's mailbox",
        "mailbox-permissions",
        DAMAGE,
        "Check with the mailbox's owner that they still need it.",
    ),
    "no_mfa": Kind(
        "No second factor",
        "mfa",
        EASY,
        "Help them set up the Authenticator app or a passkey, and require it. Block an account nobody signs in to "
        "by hand.",
    ),
    "not_asked": Kind(
        "Never asked for a second factor",
        "mfa",
        EASY,
        "Require it for everyone, with Conditional Access or Security Defaults.",
    ),
    "legacy": Kind(
        "Signs in with only a password, through an old mail app",
        "legacy-auth",
        EASY,
        "Move what they use to an app that asks for a second factor, then block old sign-ins.",
    ),
    "phone": Kind(
        "Text message or phone call codes only",
        "auth-methods",
        EASY,
        "Move them to the Authenticator app or a passkey.",
    ),
    "tests": Kind(
        "Falls for phishing tests",
        "phishing-training",
        EASY,
        "Talk it through with them, and check they finish their training.",
    ),
    "antivirus": Kind(
        "Antivirus on their computer needs attention",
        "laptop-protection",
        EASY,
        "Get Microsoft Defender Antivirus on and up to date.",
    ),
    "device": Kind(
        "A device that isn't secure",
        "devices",
        EASY,
        "Fix what's named, or stop the device opening company data.",
    ),
    "password": Kind(
        "An old password",
        "auth-methods",
        EASY,
        "Have them choose a new one once a second factor is in place.",
        alone=False,
    ),
    "unused": Kind(
        "An account nobody is using",
        "inactive",
        EASY,
        "Block sign-in if they've left or it isn't needed.",
        alone=False,
    ),
}


@dataclass
class Found:
    """What stands out about one person: each reason's kind and its sentence, in ``KINDS`` order."""

    reasons: dict[str, str] = field(default_factory=dict)

    def add(self, kind: str, text: str) -> None:
        self.reasons[kind] = f"{self.reasons[kind]} {text}" if kind in self.reasons else text

    def of(self, group: str) -> list[str]:
        return [k for k in self.reasons if KINDS[k].group == group]

    @property
    def first(self) -> str | None:
        """Why to look at them first, or None when nothing here is reason enough to list them."""
        easy = self.of(EASY)
        if self.of(NOW):
            return NOW
        if not any(KINDS[k].alone for k in easy):
            return None
        if self.of(DAMAGE):
            return DAMAGE
        return EASY if len(easy) > 1 else None

    @property
    def words(self) -> str:
        return " ".join(self.reasons[k] for k in KINDS if k in self.reasons)


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _listed(names: list[str]) -> str:
    shown, rest = names[:NAMED], len(names) - NAMED
    if rest > 0:
        return f"{', '.join(shown)} and {rest} more"
    return " and ".join(filter(None, (", ".join(shown[:-1]), shown[-1])))


def _lower_first(text: str) -> str:
    """For a phrase after a colon; "Microsoft", "Windows 10" and "Intune" keep their capital."""
    return text if text.startswith(("Microsoft", "Windows", "Intune")) else text[:1].lower() + text[1:]


class _Reader:
    """Reads each source into ``found`` (by account id), and says how reading it went."""

    def __init__(self, snap: TenantSnapshot, now: datetime, out: DataReport, users: list[dict]):
        self.snap, self.now, self.out = snap, now, out
        self.users = {u["_id"]: u for u in users}
        self.by_name: dict[str, str] = {}
        for u in users:
            for name in (u.get("userPrincipalName"), u.get("mail")):
                if isinstance(name, str) and name:
                    self.by_name.setdefault(name.lower(), u["_id"])
        self.found: dict[str, Found] = defaultdict(Found)
        self.careful: set[tuple[str, str]] = set()  # (account, reason) whose row says what to do instead of the usual
        self.looked: list[tuple[str, str, str, bool]] = []  # what, its report, how reading it went, whether it's a gap
        self.no_exchange = _no_exchange(snap)
        self.domains = tenant_domains(snap) or set()
        self.registration = Registration(snap)

    @cached_property
    def glass(self) -> set[str]:
        """The emergency accounts, which are left out of the rules and sit unused on purpose."""
        return coverage.break_glass(self.snap, {uid: _text(u.get("displayName")) for uid, u in self.users.items()})

    def read(self, what: str, key: str, reader: Callable[[], tuple[str, bool]]) -> None:
        """``reader`` adds its reasons and returns how it went: (words, whether something is missing)."""
        if not self.out.may_use(key):
            if key in DECLARED[self.out.key].quietly:
                return
            self.looked.append((what, key, "Left out: you can't open this report", True))
            return
        self.looked.append((what, key, *reader()))

    def add(self, uid: str | None, kind: str, text: str) -> None:
        if uid in self.users:
            self.found[uid].add(kind, text)

    def who(self, name) -> str | None:
        return self.by_name.get(name.lower()) if isinstance(name, str) else None

    # -- Each source ---------------------------------------------------------------------------------

    def add_careful(self, u: dict, kind: str, text: str, advice: str) -> None:
        """Add a reason whose usual advice could lock an emergency account out or stop what a service account runs."""
        if care := coverage.care(u, advice):
            self.careful.add((u["_id"], kind))
        self.add(u["_id"], kind, text.rstrip(".") + f"{care}.")

    def risk(self) -> tuple[str, bool]:
        if clouds.missing(clouds.of(self.snap.tenant), "risky_users"):
            return "Microsoft doesn't offer it in this client's cloud", False
        status = ip.status(self.snap)
        if status is None:
            return WAITING, True
        if not status.get("available"):
            return (NOT_READ, True) if status.get("reason") == "permission" else _needs("Entra ID P2")
        for r in ip.rows(self.snap):
            if ip.open_risk(r) and r.get("deleted") is not True:
                level = ip.level(r)
                self.add(
                    r["_id"],
                    "risk",
                    "An admin confirmed that someone else had this account."
                    if r.get("state") == "confirmedCompromised"
                    else "Microsoft thinks someone else may be using this account"
                    + (f" ({level.lower()} risk)." if level in ("Low", "Medium", "High") else "."),
                )
        return LOOKED_AT, False

    def forwarding(self) -> tuple[str, bool]:
        boxes = self.snap.objects("mailboxes", "mailbox")
        if boxes is None or self.no_exchange:
            return self._no_mail(boxes)
        for box in boxes:
            target = mailbox_forwarding(box)
            if target and is_external(target, self.domains):
                copies = "a copy of every email" if box.get("DeliverToMailboxAndForward") else "every email"
                said = f"{copies} outside, to {target}"
                self.add(
                    self._owner(box),
                    "forwarding",
                    f"Set to send {said}, though the client's mail settings block it."
                    if self._blocked
                    else f"Sends {said}.",
                )
        return LOOKED_AT, False

    @cached_property
    def _blocked(self) -> bool:
        """Whether the client's own settings stop mail being forwarded outside, as Mail forwarding works it out."""
        policies = self.snap.objects("mailboxes", "outbound_spam_policy")
        remote = self.snap.objects("mailboxes", "remote_domain") or []
        off = any(d.get("DomainName") == "*" and d.get("AutoForwardEnabled") is False for d in remote)
        allowed = forwarding_allowed(policies)
        return allowed == "No" or bool(allowed and off)

    def rules(self) -> tuple[str, bool]:
        rules = self.snap.objects("inbox_rules", "inbox_rule")
        if rules is None or self.no_exchange:
            return self._no_mail(rules)
        for r in rules:
            risk = inbox_rule_risk(r, self.domains)
            if not r.get("isEnabled", True):
                continue
            if risk.external:
                targets = _listed(sorted(set(risk.external)))
                self.add(self.who(r.get("mailbox")), "rule", f"An inbox rule sends mail outside, to {targets}.")
            if risk.hides:
                self.add(self.who(r.get("mailbox")), "hides", f"An inbox rule {risk.hides}.")
        return LOOKED_AT, False

    def links(self) -> tuple[str, bool]:
        status = (self.snap.objects(EMAIL_THREATS, "email_threats_status") or [None])[0]
        if not isinstance(status, dict):
            return WAITING, True
        if status.get("available") is False or self.no_exchange:
            return NO_MAIL, False
        state = (status.get("parts") or {}).get("clicks")
        if state == UNLICENSED:
            return _needs("Defender for Office 365")
        clicks = Counter(self.who(c.get("person")) for c in link_clicks(self.snap) if c.get("outcome") == WENT_PAST)
        days = len(status.get("clickDays") or [])
        for uid, n in clicks.items():
            links = "a dangerous link" if n == 1 else f"{n} dangerous links"
            self.add(uid, "links", f"Clicked {links} and may have gone past the warning.")
        return (f"Looked at, for the last {plural(days, 'day')}", False) if state == READ else (NOT_READ, True)

    def threats(self) -> tuple[str, bool]:
        available, status = laptops.intune(self.snap), laptops.status(self.snap)
        if available is False:
            return self._no_intune()
        if available is None or status is None:
            return WAITING, True
        parts = {status.get(laptops.ANTIVIRUS), status.get(laptops.THREATS)}
        if parts == {laptops.UNLICENSED}:
            return _needs("Intune")
        reports = {
            _text(r.get("_id")).lower(): r for r in self.snap.objects(laptops.COLLECTOR, "antivirus_state") or []
        }
        dirty = {
            _text(r.get("deviceId")).lower()
            for r in self.snap.objects(laptops.COLLECTOR, "device_threat") or []
            if laptops.happened(r)[1]
        }
        read = self.snap.read_at(laptops.COLLECTOR, self.now)
        for d in laptops.managed(self.snap):
            if not laptops.is_pc(d) or not laptops.has_antivirus(d):
                continue
            key = _text(d.get("_id")).lower()
            state, problems = laptops.protection(d, reports.get(key), key in dirty, read)
            name = d.get("deviceName") or "Their computer"
            if state == laptops.THREAT:
                self.add(
                    self.who(d.get("userPrincipalName")), "threat", f"{name} has a threat that needs dealing with."
                )
            elif state in (laptops.CLEANUP, laptops.OFF, laptops.OUTDATED):
                said = ", ".join(_lower_first(p) for p in problems)
                self.add(self.who(d.get("userPrincipalName")), "antivirus", f"{name}: {said}.")
        return (LOOKED_AT, False) if parts == {laptops.READ} else (NOT_READ, True)

    def admins(self) -> tuple[str, bool]:
        roles = _roles(self.snap)
        if roles is None:
            return WAITING, True
        everyday = coverage.user_mailboxes(self.snap)
        for uid, held in roles.items():
            if not held["privileged"] or uid not in self.users:
                continue
            names = held["privileged_roles"] or held["privileged_eligible_roles"]
            names = sorted(names, key=lambda n: (not n.startswith("Global Administrator"), n))
            daily = uid in everyday or coverage.licensed(self.users[uid])
            self.add(uid, "admin", _listed(names) + (", on their everyday account." if daily else "."))
        return LOOKED_AT, False

    def routes(self) -> tuple[str, bool]:
        if not any(self.snap.has(c) for c in ("admin_roles", admin_routes.COLLECTOR)):
            return WAITING, True
        f = Finder(self.snap, lambda key: True)  # only read for somebody who can open everything it draws on
        for find in (f.by_group, f.by_app, f.by_role, f.switched_on, f.look):
            find()
        for uid, account in f.accounts.items():
            if uid in self.glass or not account.live:
                continue
            more = len(account.live) - WAYS
            said = " ".join(account.live[:WAYS]) + (f" And {plural(more, 'more way')}." if more > 0 else "")
            self.add(uid, "routes", said)
        return (PART_READ, True) if any(look.gap for look in f.looked) else (LOOKED_AT, False)

    def legacy(self) -> tuple[str, bool]:
        status = (self.snap.objects("legacy_signins", "legacy_signin_status") or [None])[0]
        if not isinstance(status, dict):
            return WAITING, True
        if not status.get("available"):
            return _needs("Entra ID P1") if self.snap.capabilities.get("entra_p1") is False else (NOT_READ, True)
        used: dict[str, set[str]] = defaultdict(set)
        for s in self.snap.objects("legacy_signins", "legacy_signin") or []:
            uid = self.who(s.get("user"))
            if uid and uid not in self.glass and s.get("succeeded"):
                used[uid].add(_text(s.get("client")) or "an old protocol")
        for uid, clients in used.items():
            said = "Signed in with only a password through an old mail app in the last 30 days"
            self.add(uid, "legacy", f"{said} ({_listed(sorted(clients))}).")
        if self.snap.runs["legacy_signins"]["status"] == "partial":  # Microsoft's log timed out, or was too long
            return PART_READ, True
        return LOOKED_AT, False

    def mailboxes(self) -> tuple[str, bool]:
        boxes = self.snap.objects("mailboxes", "mailbox")
        if boxes is None or self.no_exchange:
            return self._no_mail(boxes)
        titles = (
            {d["_id"]: d.get("jobTitle") for d in self.snap.objects("user_details", "person") or []}
            if self.out.may_use("all-users")
            else {}
        )
        opens: dict[str, set[str]] = defaultdict(set)
        takes: dict[str, set[str]] = defaultdict(set)  # who could give themselves the same
        for box, _, _, user, right in _grants(self.snap, _Directory(boxes, list(self.users.values()))):
            # Only a colleague's own mailbox: most people open a shared one, and that's what it's for.
            if (
                right not in (OPEN, *TAKES_ACCESS)
                or not box
                or not user
                or box.get("RecipientTypeDetails") != "UserMailbox"
            ):
                continue
            owner = self._owner(box)
            if owner in self.users and owner != user["_id"]:
                (opens if right == OPEN else takes)[user["_id"]].add(owner)
        found = [(uid, owners, "Can open {}.") for uid, owners in opens.items()]
        found += [
            (uid, left, "Can give themselves access to {}.")
            for uid, owners in takes.items()
            if (left := owners - opens.get(uid, set()))
        ]
        for uid, owners, says in found:
            names = []
            for owner in owners:
                u, title = self.users[owner], titles.get(owner)
                name = u.get("displayName") or u.get("userPrincipalName") or "someone"
                names.append(f"{name} ({title})" if title else name)
            whose = f"the {'mailbox' if len(names) == 1 else 'mailboxes'} of {_listed(sorted(names, key=str.lower))}"
            self.add(uid, "mailbox", says.format(whose))
        return LOOKED_AT, False

    def second_factor(self) -> tuple[str, bool]:
        reg, enf = self.registration, Enforcement(self.snap)
        for uid, u in self.users.items():
            sources = enf.for_user(uid, _text(u.get("userPrincipalName")), "Member")[0] if enf.known else []
            required = None if not enf.known or (not sources and enf.unread(uid)) else bool(sources)
            registered = reg.registered(uid)
            if registered is False:
                self.add_careful(
                    u,
                    "no_mfa",
                    "Hasn't set up the second factor they're asked for, so whoever has the password can set it up."
                    if required
                    else "No second factor, so the password alone gets in."
                    if required is False
                    else "No second factor set up.",
                    "mfa",
                )
            elif (
                required is False and uid not in self.glass
            ):  # an emergency account is left out of the rules on purpose
                self.add(uid, "not_asked", "Never asked for a second factor.")
        if reg.note:
            return (WAITING if self.snap.objects("mfa_registration", "mfa_registration") is None else NOT_READ), True
        return (LOOKED_AT, False) if enf.known else ("Only who has set one up, not who has to use it", True)

    def methods(self) -> tuple[str, bool]:
        read = self.snap.read_at("users", self.now)
        for uid, u in self.users.items():
            strength = authmethods.strength(self.registration.get(uid))
            if strength and strength.phone_only and self.registration.registered(uid):
                self.add(uid, "phone", "Text message or phone call codes only.")
            changed = parse_ts(u.get("lastPasswordChangeDateTime"))
            years = (read - changed).days // 365 if changed else 0
            if years >= OLD_PASSWORD_YEARS:
                last = last_sign_in(u)
                used = " and still in use" if last and (read - last).days <= IN_USE_DAYS else ""
                self.add(uid, "password", f"Password is {years} years old{used}.")
        if self.registration.note:
            return "Only the age of passwords, not the methods", True
        return LOOKED_AT, False

    def tests(self) -> tuple[str, bool]:
        status = phishing.status(self.snap)
        if status is None:
            return WAITING, True
        state = status.get("state")
        if state == "unlicensed":
            return _needs("Microsoft 365 E5 or Defender for Office 365 Plan 2")
        if state != "read":
            return NOT_READ, True
        for p in phishing.people(self.snap):
            uid = p.id if p.id in self.users else self.who(p.email)
            if p.fell:
                self.add(uid, "tests", f"Fell for {plural(p.fell, 'phishing test')} in the last year.")
            elif p.repeat >= 2:
                self.add(uid, "tests", f"Has fallen for {p.repeat} phishing tests.")
        if status.get(phishing.RESULTS) == "failed" or status.get(phishing.REPEAT) == "failed":
            return "Only part of it could be read", True
        return ("Looked at" if phishing.simulations(self.snap) else "No tests in the last year"), False

    def device(self) -> tuple[str, bool]:
        available = laptops.intune(self.snap)
        if available is None:
            return WAITING, True
        if available is False:
            return self._no_intune()
        read = self.snap.read_at("devices", self.now)
        for d in laptops.managed(self.snap):
            found = _device_problems(d, self.now, read=read)
            wrong = [text for text, severity in found if severity in ("high", "medium")]
            if wrong:
                said = ", ".join(_lower_first(t) for t in wrong)
                self.add(
                    self.who(d.get("userPrincipalName")), "device", f"{d.get('deviceName') or 'A device'}: {said}."
                )
        return LOOKED_AT, False

    def unused(self) -> tuple[str, bool]:
        if not any(u.get("signInActivityAvailable") for u in self.users.values()):
            return _needs("Entra ID P1")
        read = self.snap.read_at("users", self.now)
        for uid, u in self.users.items():
            if uid in self.glass or not is_stale(u, read):  # an emergency account is meant to sit unused
                continue
            last = last_sign_in(u)
            self.add_careful(
                u,
                "unused",
                f"Not used for {(self.now - last).days} days, so nobody would notice."
                if last
                else "Never used, so nobody would notice.",
                "inactive",
            )
        return LOOKED_AT, False

    # -- Shared by several ---------------------------------------------------------------------------

    def _owner(self, box: dict) -> str | None:
        for name in (box.get("ExternalDirectoryObjectId"), box.get("_id")):
            if name in self.users:
                return name
        return self.who(box.get("UserPrincipalName")) or self.who(box.get("PrimarySmtpAddress"))

    def _no_mail(self, rows) -> tuple[str, bool]:
        return (NO_MAIL, False) if self.no_exchange else (WAITING, True) if rows is None else (NOT_READ, True)

    def _no_intune(self) -> tuple[str, bool]:
        return _needs("Intune") if self.snap.capabilities.get("intune") is False else (NOT_READ, True)


UNLESS = "For an account that looks like an emergency or service account, do what its row says instead."
LOOKED_AT = "Looked at"
WAITING = "Not collected yet"
NOT_READ = "Couldn't be read"
PART_READ = "Only part of it could be read"
NO_MAIL = "This client has no Exchange Online"


def _needs(licence: str) -> tuple[str, bool]:
    return f"Not licensed: needs {licence}", False


@report(
    "people-first",
    "People to look at first",
    "Whose account would worry you most if it were stolen, with the reasons in words.",
    (
        "users",
        "mfa_registration",
        "conditional_access",
        "per_user_mfa",
        "admin_roles",
        "risky_users",
        "mailboxes",
        "inbox_rules",
        "legacy_signins",
        "email_threats",
        "phishing_training",
        "devices",
        "device_health",
        "user_details",
        "tenant_profile",
    ),
    group="identity",
    order=7,
    keywords="riskiest users priority vip exposed people worst accounts stolen hacked compromised attack who first "
    "review call account takeover human risk",
    uses=("quarterly", "compromise"),
    draws_on=("all-users", *dict.fromkeys(k.report for k in KINDS.values() if k.report != ROUTES)),
    quietly=(ROUTES,),  # it needs an area this report doesn't, and nobody should lose the report over one reason
    compared=False,
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    every = snap.objects("users", "user")
    if every is None:
        out.unavailable = NOT_COLLECTED
        return
    # People who can sign in here. Guests' own organisations look after their accounts; leavers have their own report.
    users = [u for u in every if u.get("accountEnabled") and (u.get("userType") or "Member") == "Member"]
    r = _Reader(snap, now, out, users)
    for what, key, reader in (
        ("Sign-in risk", "risky-users", r.risk),
        ("Forwarding", "mailboxes", r.forwarding),
        ("Inbox rules", "inbox-rules", r.rules),
        ("Dangerous links clicked", "email-threats", r.links),
        ("Antivirus and threats on computers", "laptop-protection", r.threats),
        ("Admin roles", "admins", r.admins),
        ("Other ways to get admin rights", ROUTES, r.routes),
        ("Access to other people's mailboxes", "mailbox-permissions", r.mailboxes),
        ("Second factor", "mfa", r.second_factor),
        ("Sign-ins with old mail apps", "legacy-auth", r.legacy),
        ("Sign-in methods and passwords", "auth-methods", r.methods),
        ("Phishing tests", "phishing-training", r.tests),
        ("Devices", "devices", r.device),
        ("Accounts nobody uses", "inactive", r.unused),
    ):
        r.read(what, key, reader)

    details = {d["_id"]: d for d in snap.objects("user_details", "person") or []} if out.may_use("all-users") else {}
    people = Section(
        PEOPLE,
        ["Account", "Name", "Department", "Why first", "What stands out", "Last sign-in"],
        intro="People where something looks wrong now come first, then those whose account could do a lot of damage "
        "and is easier to steal than it should be, then those with two or more things that make it easy to steal. "
        "Within each, whoever has the most reasons is first. There's no score: read the reasons and decide.",
        empty="Nobody stands out in what was looked at.",
        compare=False,
        filter_columns=("Why first", "Department"),
        about=("Account",),
    )
    order = [NOW, DAMAGE, EASY]
    listed = [(f.first, f, r.users[uid]) for uid, f in r.found.items() if f.first]
    listed.sort(key=lambda x: (order.index(x[0]), -len(x[1].reasons), _text(x[2].get("userPrincipalName")).lower()))
    seen, careful = Counter(), Counter()
    for first, found, u in listed:
        last = last_sign_in(u)
        seen.update(found.reasons.keys())
        careful.update(k for k in found.reasons if (u["_id"], k) in r.careful)
        people.add(
            [
                u.get("userPrincipalName") or u.get("displayName") or u["_id"],
                u.get("displayName") or "",
                (details.get(u["_id"]) or {}).get("department") or "",
                first,
                found.words,
                last.date().isoformat()
                if last
                else never_signed_in(u)
                if u.get("signInActivityAvailable")
                else NOT_KNOWN,
            ],
            FLAGS[first],
            key=u["_id"],
        )
    todo = Section(
        TODO,
        ["Reason", "People above", "What to do", "Report"],
        intro="What each reason means doing, and the report with everyone it applies to, not only the people above.",
        empty="Nothing to do.",
        compare=False,
    )
    for key, kind in KINDS.items():
        if seen[key]:
            what = f"{kind.todo} {UNLESS}" if careful[key] else kind.todo
            todo.add([kind.title, seen[key], what, _link(out, kind.report)])
    looked = Section(
        LOOKED,
        ["What", "How it went", "Report"],
        intro="Where the reasons come from. Something that wasn't looked at says nothing about anyone, good or bad.",
        compare=False,
    )
    for what, key, words, gap in r.looked:
        looked.add([what, words, _link(out, key)], "low" if gap else None)
    out.sections = [people, todo, looked]

    gaps = [what for what, _, _, gap in r.looked if gap]
    counts = Counter(first for first, _, _ in listed)
    short = f"{plural(len(gaps), 'thing')} couldn't be looked at" if gaps else ""

    def tile(label: str, value: int, foot: str, tone: str, rows: Rows) -> Tile:
        unsure = not value and gaps
        return Tile(label, NOT_KNOWN if unsure else value, short if unsure else foot, tone if value else None, rows)

    out.tiles = [
        tile(
            "People to look at first",
            len(listed),
            f"Of {plural(len(users), 'person', 'people')} who can sign in",
            "bad" if counts[NOW] or counts[DAMAGE] else "warn",
            Rows(PEOPLE),
        ),
        tile(NOW, counts[NOW], "Ask them about it today", "bad", Rows(PEOPLE, {"Why first": NOW})),
        tile(
            DAMAGE, counts[DAMAGE], "And easier to steal than it should be", "bad", Rows(PEOPLE, {"Why first": DAMAGE})
        ),
        tile(EASY, counts[EASY], "Two or more things to fix", "warn", Rows(PEOPLE, {"Why first": EASY})),
    ]
    # What this person can't open has a note of its own (``data_reports.build``).
    if unread := [what for what, key, _, gap in r.looked if gap and out.may_use(key)]:
        out.gaps = f"{plural(len(unread), 'thing')} {verb(len(unread), 'wasn', 'weren')}'t fully looked at"
        out.notes.append(
            f"Somebody could be missing, because {plural(len(unread), 'thing')} {verb(len(unread), 'wasn', 'weren')}'t "
            f"fully looked at: {', '.join(unread)}. {LOOKED}, below, says why."
        )
    if part := partly_read(snap, out.collectors):
        out.notes.append(part)


def _link(out: DataReport, key: str) -> PageLink:
    return PageLink(DECLARED[key].title, f"/tenants/{out.tenant['id']}/data/{key}")
