"""What Microsoft would answer about one made-up client on one day of its history, for the public demo
(``demo_msp.py``).

A ``Client`` has people, computers, sites, apps and settings, and a level of security that moves over time. Each
problem a check can find has a difficulty, and is open while the client's level is below it: critical gaps are
closed first, small ones last. People and computers follow the same rule one by one, so MFA, encryption and
Windows upgrades roll out over the year rather than all at once. The same client on the same day always gives
the same answers, which is what makes the changes between two collections believable.

``answers(client, age)`` returns the fixture constants to swap and the arguments for ``tests.seed.mock_tenant``
for the client as it was ``age`` days ago. Dates in them are counted from today whatever ``age`` is, so an object
that didn't change reads the same in every collection.

Development only: it builds on the test fixtures, which aren't in the portal's Docker image.
"""

from __future__ import annotations

import copy
import itertools
import json
import random
import re
import zlib
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import cached_property
from hashlib import sha256

import demo_admin_routes
import demo_ai
import demo_backups
import demo_baseline
import demo_data as dd
import demo_details
import demo_files
import demo_mail
import demo_phones
import demo_score
import demo_weaknesses
from demo_admin_routes import app_id
from demo_sectors import FIRST_NAMES, LAST_NAMES, SECTORS

from officesentry import defender_app
from officesentry import devices as device_rules
from officesentry.collectors import phone_calls
from officesentry.licences import sku_name
from tests import (
    adminactivitydata,
    agentdata,
    autopilotdata,
    baselinedata,
    cloudpcdata,
    deadlinesdata,
    devicedata,
    emailthreatsdata,
    graphdata,
    groupdata,
    hybriddata,
    identitydata,
    intunedata,
    laptopdata,
    licencedata,
    mailflowdata,
    phishingdata,
    purviewdata,
    quarantinedata,
    securitydata,
    sharepoint_data,
    teamsdata,
    tenantsettingsdata,
    trustdata,
    usagedata,
    weaknessdata,
)

GB, MB = dd.GB, dd.MB
MSP_DOMAIN = "harbourit.example"

# How hard each problem is to close (see the module's docstring). A client's own numbers move a little either
# side, so two clients at the same level don't have the same list.
DIFFICULTY = {
    # Critical and high
    "admin_without_mfa": 20,
    "no_mfa_policy": 27,
    "spoof_off": 24,
    "audit_log_off": 30,
    "legacy_auth": 38,
    "guest_admin": 40,
    "spam_bypass": 45,
    "free_mail_allowed": 41,
    "hidden_rule": 34,
    "forwarding": 45,
    "rule_forwarding": 46,
    "copy_outside": 36,
    "risky_app": 48,
    "anyone_edit": 42,
    "ownerless_site": 46,
    "guest_full_control": 44,
    # Medium
    "malware_filter_off": 55,
    "shared_sign_in": 58,
    "app_admin": 60,
    "user_consent": 62,
    "dkim": 60,
    "too_many_admins": 57,
    "dmarc": 68,
    "ownerless_team": 66,
    "supplier_allowed": 65,
    "guest_access": 56,
    "sharing_anyone": 70,
    "anyone_view": 69,
    "ca_device": 74,
    "ios_policy": 71,
    "outside_edit": 76,
    "phishing_resistant": 76,
    "released_phish": 62,
    # Low
    "spf": 64,
    "app_registration": 60,
    "payroll_open": 58,
    "personal_enrolment": 72,
    "forgotten_app": 62,
    "guest_reviews": 80,
    "tenant_creation": 57,
    "smtp_auth": 72,
    "guest_invites": 74,
    "pending_guests": 66,
    "expired_secret": 70,
    "email_join": 60,
    "consent_requests": 70,
    "group_creation": 80,
    "group_expiry": 84,
    "single_owner": 80,
    "security_questions": 58,
    "old_mfa_prompt": 48,
    "mta_sts": 93,
    "stale_device": 80,
    "role_group_owner": 44,
    "left_over_app": 40,
    "unmanaged_pc": 82,
}
# For things people or computers have one by one: (level at which nobody is left, how many levels it takes for
# everyone to have the problem). At level 40, (70, 90) leaves a third of people with it.
SHARES = {
    "no_mfa": (68, 95),
    "phone_only": (84, 260),
    "inactive": (70, 420),
    "unencrypted": (66, 260),
    "windows_10": (56, 130),
    "windows_24h2": (74, 90),
    "no_key": (74, 330),
    "no_laps": (84, 170),
    "no_check_in": (93, 900),
    "not_compliant": (73, 420),
    "antivirus_off": (60, 1100),
    "antivirus_old": (84, 420),
    "scan_overdue": (88, 600),
}

METHOD_KINDS = {  # the registration report's name for a sign-in method: the kind of method it is
    "microsoftAuthenticatorPush": "microsoftAuthenticator",
    "softwareOneTimePasscode": "softwareOath",
    "mobilePhone": "phone",
    "windowsHelloForBusiness": "windowsHelloForBusiness",
    "passKeyDeviceBound": "fido2",
    "passKeyDeviceBoundAuthenticator": "fido2",
    "fido2": "fido2",
}

COPILOT_BUSINESS = "MICROSOFT_365_COPILOT_BUSINESS"
COPILOTS = {"Microsoft_365_Copilot", COPILOT_BUSINESS}
PLANS = {  # product: sku id, name in Microsoft's usage reports, price, service plans
    "O365_BUSINESS_ESSENTIALS": ("sku-basic", 4.90, ("EXCHANGE_S_STANDARD", "SHAREPOINTSTANDARD")),
    "O365_BUSINESS_PREMIUM": ("sku-standard", 10.30, ("EXCHANGE_S_STANDARD", "SHAREPOINTSTANDARD")),
    "SPB": (
        "sku-bp",
        18.10,
        ("AAD_PREMIUM", "INTUNE_A", "EXCHANGE_S_STANDARD", "SHAREPOINTSTANDARD", "ATP_ENTERPRISE", "MDE_SMB")
        + ("BPOS_S_DlpAddOn", "MIP_S_CLP1"),
    ),
    "SPE_F1": ("sku-f3", 7.90, ("AAD_PREMIUM", "INTUNE_A", "EXCHANGE_S_DESKLESS", "SHAREPOINTDESKLESS")),
    "SPE_E3": (
        "sku-e3",
        33.10,
        ("AAD_PREMIUM", "INTUNE_A", "EXCHANGE_S_ENTERPRISE", "SHAREPOINTENTERPRISE", "MIP_S_CLP1"),
    ),
    "SPE_E5": (
        "sku-e5",
        51.20,
        (
            "AAD_PREMIUM_P2",
            "INTUNE_A",
            "EXCHANGE_S_ENTERPRISE",
            "SHAREPOINTENTERPRISE",
            "ATP_ENTERPRISE",
            "THREAT_INTELLIGENCE",
            "MIP_S_CLP2",
            "WINDEFATP",
        ),
    ),
    "AAD_PREMIUM_P2": ("sku-p2", 7.40, ("AAD_PREMIUM_P2",)),
    "Microsoft_365_Copilot": ("sku-copilot", 24.70, ("M365_COPILOT_APPS",)),
    COPILOT_BUSINESS: ("sku-copilot-business", 17.30, ("M365_COPILOT_APPS",)),
    "VISIOCLIENT": ("sku-visio", 12.30, ("VISIO_CLIENT_SUBSCRIPTION",)),
    "PROJECTPROFESSIONAL": ("sku-project", 24.60, ("PROJECT_CLIENT_SUBSCRIPTION",)),
    "POWER_BI_PRO": ("sku-pbi", 11.50, ("BI_AZURE_P2",)),
    "THREAT_INTELLIGENCE": ("sku-mdo2", 4.10, ("THREAT_INTELLIGENCE",)),
    dd.CLOUD_PC: ("sku-cpc", 32.90, ()),
    demo_phones.CALLING_PLAN: ("sku-calling", 9.00, (demo_phones.CALLING_PLAN,)),
}
PHONES = {  # who has Teams phone numbers: who provides them, how many staff have one, and how many are spare
    "northwindtraders": ("operatorConnect", 9, 2),
    "fabrikam": ("callingPlan", 14, 5),
    "contoso": ("directRouting", 7, 1),
    "brackenthwick": ("operatorConnect", 12, 6),
    "quillhaven": ("callingPlan", 8, 1),
    "ottersby": ("operatorConnect", 16, 3),
    "tidewick": ("directRouting", 22, 7),
    "larkspindle": ("callingPlan", 6, 0),
    "copperthorne": ("operatorConnect", 18, 4),
    "wexmoor": ("callingPlan", 10, 0),
    "fennimoor": ("directRouting", 26, 5),
    "thistlecombe": ("operatorConnect", 11, 1),
    "kestlewick": ("callingPlan", 20, 8),
    "osprelle": ("operatorConnect", 10, 4),
    "vantrel": ("directRouting", 12, 2),
    "greywether": ("callingPlan", 18, 1),
    "calderwyke": ("operatorConnect", 13, 5),
    "silvermarsh": ("callingPlan", 12, 3),
    "embercroft": ("operatorConnect", 9, 1),
    "zephyrine": ("callingPlan", 5, 2),
}
CALLS_BEFORE = 100  # days of calls from before a client was taken on, which its first collection reads
FICTION = {  # the numbers Ofcom keeps for fiction: a city's own, or 01632 for everywhere else
    "London": "+442079460",
    "Manchester": "+441614960",
    "Birmingham": "+441214960",
    "Leeds": "+441134960",
    "Sheffield": "+441144960",
    "Edinburgh": "+441314960",
    "Glasgow": "+441414960",
    "Swansea": "+442920180",
}
EVERYONE_HAS = ("AAD_PREMIUM_P2", "THREAT_INTELLIGENCE")  # add-ons bought for all staff, however many that is
SKU_PART = {sku: part for part, (sku, _, _) in PLANS.items()}
# What a client buys: the plan for desk staff, and for everyone else, with how many get the second one.
MIXES = {
    "basic": ("O365_BUSINESS_PREMIUM", "O365_BUSINESS_ESSENTIALS", 0.55),
    "standard": ("O365_BUSINESS_PREMIUM", "O365_BUSINESS_ESSENTIALS", 0.2),
    "premium": ("SPB", "O365_BUSINESS_ESSENTIALS", 0.12),
    "all-premium": ("SPB", "SPB", 0.0),
    "e3": ("SPE_E3", "SPE_F1", 0.45),
    "e5": ("SPE_E5", "SPE_F1", 0.1),
}
SPARE = {"basic": 2, "standard": 2, "premium": 3, "all-premium": 1, "e3": 9, "e5": 2}


@dataclass(frozen=True)
class Client:
    name: str
    base: str
    sector: str
    staff: int
    plan: str  # a key of MIXES
    level: float  # how well it's looked after now: 20 is poor, 60 middling, 100 very good
    was: float  # the same when it was taken on
    since: int  # days ago it was taken on
    cities: tuple[str, ...]
    tier: str = "Managed"
    growth: float = 0.1  # joiners over the year, as a share of today's staff
    add_ons: dict[str, int] = field(default_factory=dict)  # product -> how many people have it
    open: dict[str, tuple[int, int]] = field(default_factory=dict)  # problem -> opened and closed, days ago
    closed: frozenset[str] = frozenset()  # problems it never has
    hybrid: bool = False  # accounts come from on-premises Active Directory
    sync_broken: int = 0  # and stopped syncing this many days ago
    storage: tuple[float, float] = (0.2, 0.3)  # SharePoint used, as a share of what's included: then, now
    audit_log: bool = False  # the audit log add-on is on
    trial: bool = False  # a Copilot trial about to end
    lapsing: bool = False  # a subscription in its grace period
    note: str = ""

    @property
    def tenant(self) -> str:
        """The name in the client's onmicrosoft.com and sharepoint.com addresses. Microsoft keeps its own made-up
        companies for itself; the rest say "demo", so no link leads to an organisation that happens to share a name.
        """
        return self.base if self.base in ("northwindtraders", "fabrikam", "contoso") else f"{self.base}demo"

    @property
    def domain(self) -> str:
        return f"{self.base}.example"

    @property
    def host(self) -> str:
        return f"https://{self.tenant}.sharepoint.com"

    @cached_property
    def p1(self) -> bool:
        return self.plan not in ("basic", "standard")

    @cached_property
    def p2(self) -> bool:
        return self.plan == "e5" or "AAD_PREMIUM_P2" in self.add_ons

    @cached_property
    def defender(self) -> bool:
        """Has Defender for Office 365, so Microsoft checks links as people click them."""
        return "ATP_ENTERPRISE" in PLANS[MIXES[self.plan][0]][2] or self.simulates

    @cached_property
    def simulates(self) -> bool:
        """Has Defender for Office 365 Plan 2, and sends its people a phishing simulation every quarter."""
        return self.plan == "e5" or "THREAT_INTELLIGENCE" in self.add_ons

    @cached_property
    def weaknesses(self) -> bool:
        """Has Defender for Business or Defender for Endpoint Plan 2, which know the weaknesses in its software."""
        return bool(defender_app.PLANS.intersection(PLANS[MIXES[self.plan][0]][2]))

    @cached_property
    def defender_app(self) -> str:
        """Where the Defender app has got to: "approved", "sent" or not asked yet (""). Only those it would show
        something for are asked."""
        if not self.weaknesses:
            return ""
        chance = self.chance("weaknesses app")
        return "" if chance < 0.1 else "sent" if chance < 0.2 else "approved"

    def chance(self, *what) -> float:
        """A number from 0 to 1 that is always the same for this client and ``what``."""
        return zlib.crc32("|".join(map(str, (self.base, *what))).encode()) / 0xFFFFFFFF

    def level_at(self, age: float) -> float:
        """The level ``age`` days ago: most of the work is done in the first months."""
        progress = 1 - min(max(age, 0) / self.since, 1)
        return self.was + (self.level - self.was) * progress**0.75

    def has(self, problem: str, age: float) -> bool:
        if problem in self.open:
            opened, closed = self.open[problem]
            return closed < age <= opened or (closed == 0 and age <= opened)
        if problem in self.closed:
            return False
        difficulty = DIFFICULTY[problem] + (self.chance(problem) - 0.5) * 34
        return self.level_at(age) < difficulty

    def one_has(self, problem: str, who: str, age: float) -> bool:
        """Whether one person or computer has a problem from ``SHARES``."""
        nobody, spread = SHARES[problem]
        return self.chance(problem, who) < (nobody - self.level_at(age)) / spread

    @cached_property
    def people(self) -> list[Person]:
        return _people(self)

    def staff_at(self, age: float) -> list[Person]:
        return [p for p in self.people if p.joined >= age and p.left < age]

    def named(self, who: str) -> Person:
        return self.roles[who]

    @cached_property
    def call_log(self) -> dict:
        """Every phone call since it was taken on, by whoever has a number today."""
        today = World(self, 0)
        phones = {**today.t, "phones": today.phones}
        return demo_phones.calls(phones, today.users, today.now, self.since + CALLS_BEFORE)

    @cached_property
    def roles(self) -> dict[str, Person]:
        """The people the shared fixtures mention, by the fixtures' names for them."""
        stay = [p for p in self.people if p.left < 0 and p.joined > self.since]
        rest = [p for p in stay if p.uid not in ("u1", "u2")]
        keys = ("carol", "carl", "erin", "eve", "dan", "mallory")
        people = {"ann": self.people[0], "bob": self.people[1]}
        return people | {k: rest[i % len(rest)] for i, k in enumerate(keys)}


@dataclass(frozen=True)
class Person:
    uid: str
    name: str
    address: str
    department: str
    title: str
    head: bool
    joined: int  # days ago
    left: int = -1  # days ago, or -1 while still there
    desk: bool = True  # has a computer and the client's main plan


def iso(days: float) -> str:
    """The moment ``days`` days ago (or ahead, when negative), as Graph writes it."""
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _people(c: Client) -> list[Person]:
    """Everyone who has worked there: u1 looks after IT, u2 is a leaver nobody has tidied up after, and the first
    person in each department heads it."""
    sector = SECTORS[c.sector]
    rng = random.Random(c.name)  # noqa: S311 (demo data, not security)
    names: set[str] = set()

    def name() -> str:
        while (n := f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}") in names or dd._local(n) in names:
            pass
        names.update((n, dd._local(n)))
        return n

    def person(uid, department, title, head, joined, left=-1, desk=True) -> Person:
        n = name()
        return Person(uid, n, f"{dd._local(n)}@{c.domain}", department, title, head, joined, left, desk)

    departments = list(sector.departments.items())
    out = [
        person(
            "u1", "Operations" if "Operations" in sector.departments else departments[0][0], sector.lead, True, 2400
        ),
        person("u2", departments[-1][0], departments[-1][1], False, 1900),
    ]
    joiners = max(1, round(c.staff * c.growth))
    leavers = max(1, round(joiners * 0.6))
    total = c.staff - 2 + leavers
    for i in range(total):
        head = i < min(len(departments), max(2, c.staff // 6))
        department, title = departments[i % len(departments)]
        joined, left = 420 + rng.randint(0, 3000), -1
        if i >= total - joiners:  # the newest joined during the year, the last of them this month
            joined = max(4, round((total - i - 0.5) / joiners * 330) + rng.randint(-9, 9))
        elif i >= total - joiners - leavers:
            left = max(3, round((i - total + joiners + leavers + 0.4) / leavers * 320) + rng.randint(-12, 12))
        desk = head or rng.random() >= MIXES[c.plan][2]
        out.append(
            person(f"d{i:03d}", department, f"Head of {department}" if head else title, head, joined, left, desk)
        )
    return out


class Steady(random.Random):
    """Picks the same people whoever else has joined or left: ``sample`` goes by who they are, not by position."""

    def __init__(self, seed: str):
        super().__init__(seed)
        self.name, self.n = seed, 0

    def sample(self, population, k, **kwargs):
        self.n += 1
        key = lambda x: zlib.crc32(  # noqa: E731
            f"{self.name}{self.n}{x.get('id') if isinstance(x, dict) else x}".encode()
        )
        return sorted(population, key=key)[:k]


class World:
    """One client ``age`` days ago."""

    def __init__(self, client: Client, age: float):
        self.c, self.age = client, age
        self.now = datetime.now(UTC)
        self.sector = SECTORS[client.sector]
        self.staff = client.staff_at(age)
        self.t = {  # the shape demo_data.py's builders take
            "name": client.name,
            "base": client.base,
            "tenant": client.tenant,
            "tld": "example",
            "people": {k: p.name for k, p in client.roles.items()},
            "storage": (self._storage(age + 35), self._storage(age)),
        }

    @property
    def has_copilot(self) -> bool:
        return bool(COPILOTS & set(self.c.add_ons))

    def has(self, problem: str) -> bool:
        return self.c.has(problem, self.age)

    def has_open(self, problem: str) -> bool:
        """For something that only happens to the clients that name it in ``open``."""
        return problem in self.c.open and self.has(problem)

    def one(self, problem: str, who: str) -> bool:
        return self.c.one_has(problem, who, self.age)

    def _storage(self, age: float) -> float:
        then, now = self.c.storage
        return then + (now - then) * (1 - min(age / 365, 1))

    # -- People and licences -----------------------------------------------------------------

    @cached_property
    def ann(self) -> Person:
        return self.c.people[0]

    @cached_property
    def bob(self) -> Person:
        return self.c.people[1]

    @cached_property
    def quiet(self) -> dict[str, int]:
        """Accounts nobody has used for months, and how many days."""
        return {
            p.uid: 100 + int(self.c.chance("quiet", p.uid) * 190)
            for p in self.staff
            if not p.head and p.uid not in ("u1", "u2") and p.joined > 330 and self.one("inactive", p.uid)
        }

    @cached_property
    def leavers(self) -> list[Person]:
        """People who left in the last two months whose account is blocked but still there. The best-run clients
        have most of them gone within days."""
        return [
            p
            for p in self.c.people
            if 0 <= p.left - self.age < 60 and self.c.chance("kept", p.uid) * 130 > self.c.level_at(self.age)
        ]

    def last_seen(self, p: Person) -> int:
        if p.left >= self.age:
            return p.left - round(self.age)
        if p.uid in self.quiet:
            return self.quiet[p.uid]
        return (0, 0, 0, 1, 1, 2, 3, 6)[int(self.c.chance("seen", p.uid) * 7.99)]

    def plans_of(self, p: Person) -> list[str]:
        main, second, _ = MIXES[self.c.plan]
        plans = [main if p.desk else second]
        order = sorted((q for q in self.c.people if q.desk and q.left < 0), key=lambda q: self.c.chance("add", q.uid))
        kind, staff, _ = PHONES.get(self.c.base, ("", 0, 0))
        if kind == "callingPlan" and p.uid in self.on_the_phone(staff + (2 if self.c.level < 80 else 0)):
            plans.append(demo_phones.CALLING_PLAN)
        for product, n in self.c.add_ons.items():
            if product in EVERYONE_HAS or p.uid in {q.uid for q in order[:n]}:
                plans.append(product)
        return plans

    def on_the_phone(self, n: int) -> set[str]:
        """The first ``n`` of the staff to be given a Teams phone number."""
        staff = [p for p in self.c.people if p.desk and p.left < 0 and p.uid != "u2"]
        return {p.uid for p in sorted(staff, key=lambda p: self.c.chance("phone", p.uid))[:n]}

    @cached_property
    def phones(self) -> dict | None:
        """Its Teams phone numbers, in the shape of ``demo_phones.CLIENTS``."""
        if self.c.base not in PHONES:
            return None
        kind, staff, spare = PHONES[self.c.base]
        kept = {p.uid for p in self.leavers[:1]}  # a leaver whose number nobody took back
        city = self.c.cities[0]
        block = (0, 1, 2, 3, 4, 6, 7, 8, 9)[int(self.c.chance("numbers") * 8.99)]  # 5 is everyone else's
        return {
            "kind": kind,
            "start": f"{FICTION.get(city, '+441632960')}{block}",
            "city": city,
            "spare": spare,
            "holders": self.on_the_phone(staff) | kept,
        }

    @cached_property
    def licences(self) -> dict[str, list[str]]:
        held = {p.uid: self.plans_of(p) for p in self.staff if p.uid != "u2"}
        # The leaver whose account was blocked but whose licence nobody took back.
        if self.c.level_at(self.age) < 58 + 20 * self.c.chance("leaver"):
            held["u2"] = [MIXES[self.c.plan][0]]
        for p in self.leavers:
            if self.c.chance("licence kept", p.uid) * 100 > self.c.level_at(self.age):
                held[p.uid] = self.plans_of(p)
        return held

    @cached_property
    def admins(self) -> dict[str, tuple[str, str]]:
        """Who holds which privileged role: account id -> (name, role id)."""
        out = {
            "u1": (self.ann.name, graphdata.GA),
            "u4": ("Emergency access", graphdata.GA),
            "msp": ("Harbour IT support", graphdata.GA),
        }
        if self.c.level_at(self.age) > 72:  # least privilege: the lead no longer needs the top role
            out["u1"] = (self.ann.name, "fe930be7-5e62-47db-91af-98c3a49a38b1")
        heads = [p for p in self.staff if p.head and p.uid != "u1"]
        if self.has("too_many_admins"):
            out |= {p.uid: (p.name, graphdata.GA) for p in heads[:3]}
        elif len(self.staff) > 60 and heads:
            out[heads[0].uid] = (heads[0].name, graphdata.EXCH)
        if "new_admin" in self.c.open and self.age < 9:  # someone made an admin last week
            out[self.c.named("mallory").uid] = (self.c.named("mallory").name, graphdata.GA)
        return out

    def user(self, p: Person) -> dict:
        blocked = p.uid == "u2" or p in self.leavers
        heads = {q.department: q for q in self.staff if q.head}
        boss = (
            self.bob
            if p.uid == "d009" and self.c.level_at(self.age) < 50 + 30 * self.c.chance("boss")
            else heads.get(p.department)
        )
        if boss is None or boss.uid == p.uid or p.head:
            boss = self.ann
        plans = self.licences.get(p.uid, [])
        changed = p.joined if self.c.chance("password", p.uid) < 0.15 else min(p.joined, 25 + self._n("pw", p.uid, 380))
        gone = self.c.since + 25 if p.uid == "u2" else p.left  # nobody signs in or changes a password after that
        changed = max(changed, gone + 1)
        # The same minute whenever it's read, so the history doesn't take it for a new one each time.
        changed_at = (
            f"{iso(changed)[:10]}T{8 + self._n('pw hour', p.uid, 9):02d}:{self._n('pw minute', p.uid, 60):02d}:00Z"
        )
        row = {
            "id": p.uid,
            "displayName": p.name,
            "userPrincipalName": p.address,
            "mail": p.address,
            "userType": "Member",
            "accountEnabled": not blocked,
            "assignedLicenses": [{"skuId": PLANS[x][0]} for x in plans],
            "licenseAssignmentStates": [self._state(PLANS[x][0], p) for x in plans],
            "usageLocation": "GB",
            "jobTitle": p.title,
            "department": p.department,
            "createdDateTime": iso(p.joined),
            "lastPasswordChangeDateTime": changed_at,
            "signInActivity": {"lastSignInDateTime": iso(gone) if p.uid == "u2" else self._last_sign_in(p)},
        }
        if p.uid != "u1":
            row["manager"] = {
                "@odata.type": "#microsoft.graph.user",
                "id": boss.uid,
                "displayName": boss.name,
                "userPrincipalName": boss.address,
                "accountEnabled": boss.uid != "u2",
            }
        if self.c.hybrid and p.joined > 60 and (p.uid not in self.admins or self.c.level_at(self.age) < 55):
            row["onPremisesSyncEnabled"] = True
        return row

    def _last_sign_in(self, p: Person) -> str:
        """When somebody last signed in. A leaver's is first thing on the day they left, before anybody could have
        blocked it (``audits``), whatever the hour the demo is made."""
        days = self.last_seen(p)
        if p.left >= self.age:
            at = (
                f"{iso(days)[:10]}T{8 + self._n('last hour', p.uid, 2):02d}:{self._n('last minute', p.uid, 60):02d}:00Z"
            )
            if at < iso(0):  # else they leave later today
                return at
        return iso(days + 0.2)

    def _n(self, what: str, who: str, most: int) -> int:
        return int(self.c.chance(what, who) * most)

    def _state(self, sku: str, p: Person) -> dict:
        by_group = sku == PLANS[MIXES[self.c.plan][0]][0] and self.c.level > 55
        return {**licencedata.state(sku, "s1" if by_group else None), "lastUpdatedDateTime": iso(min(p.joined, 300))}

    @cached_property
    def users(self) -> list[dict]:
        """Everyone in the directory: staff, admin accounts, guests and the accounts behind shared mailboxes."""

        def account(uid, name, address, created, seen, **extra):
            return {
                "id": uid,
                "displayName": name,
                "userPrincipalName": address,
                "userType": "Member",
                "accountEnabled": True,
                "assignedLicenses": [],
                "licenseAssignmentStates": [],
                "usageLocation": "GB",
                "createdDateTime": iso(created),
                "lastPasswordChangeDateTime": iso(130),
                "signInActivity": {"lastSignInDateTime": iso(seen)} if seen is not None else {},
                **extra,
            }

        out = [self.user(p) for p in self.staff + self.leavers]
        forgotten = self.has_open("breakglass_password")
        domain = self.c.domain if "breakglass_password" in self.c.open else f"{self.c.tenant}.onmicrosoft.com"
        out.append(
            account("u4", "Emergency access", f"breakglass@{domain}", self.c.since + 2, 1.4 if forgotten else 12)
        )
        out.append(
            account("msp", "Harbour IT support", f"harbourit@{self.c.tenant}.onmicrosoft.com", self.c.since + 2, 1)
        )
        for uid, alias, name, _kind, _size in self.shared_mailboxes:
            enabled = alias == self.shared_mailboxes[0][1] and self.has("shared_sign_in")
            out.append(
                account(
                    uid,
                    name,
                    f"{alias}@{self.c.domain}",
                    900,
                    None,
                    mail=f"{alias}@{self.c.domain}",
                    accountEnabled=enabled,
                )
            )
        return out + self.guests

    @cached_property
    def shared_mailboxes(self) -> list[tuple]:
        return [
            (f"x{i}", alias, name, "RoomMailbox" if "room" in name.lower() else "SharedMailbox", size)
            for i, (alias, name, size) in enumerate(self.sector.mailboxes)
        ]

    @cached_property
    def guests(self) -> list[dict]:
        """People at the client's own partners who were invited in."""
        rows = []
        for n, (address, name) in enumerate(self.sector.outside):
            invited = 60 + self._n("invited", address, 500)
            if invited < self.age:
                continue
            pending = n == 2 and self.has("pending_guests")
            old = n == 1 and self.c.level_at(self.age) < 80
            rows.append(
                {
                    "id": "gx-" + re.sub(r"[^a-z0-9]", "", address.split("@")[0]),  # as demo_data.site_people has it
                    "displayName": name,
                    "userPrincipalName": address.replace("@", "_") + f"#EXT#@{self.c.tenant}.onmicrosoft.com",
                    "mail": address,
                    "userType": "Guest",
                    "accountEnabled": True,
                    "assignedLicenses": [],
                    "licenseAssignmentStates": [],
                    "usageLocation": None,
                    "createdDateTime": iso(invited),
                    "externalUserState": "PendingAcceptance" if pending else "Accepted",
                    "externalUserStateChangeDateTime": None if pending else iso(invited - 1),
                    "signInActivity": {}
                    if pending
                    else {"lastSignInDateTime": iso(160 if old else 2 + self._n("guest", address, 20))},
                }
            )
        return rows

    @cached_property
    def deleted_users(self) -> list[dict]:
        """Leavers in the recycle bin: Microsoft keeps them for 30 days."""
        gone = [p for p in self.c.people if self.age <= p.left < self.age + 30 and p not in self.leavers]
        return [
            {
                "id": p.uid,
                "displayName": p.name,
                "userPrincipalName": f"{p.uid}{p.address}",
                "mail": p.address,
                "userType": "Member",
                "deletedDateTime": iso(p.left),
                "accountEnabled": False,
                "jobTitle": p.title,
                "department": p.department,
                "assignedLicenses": [{"skuId": PLANS[x][0]} for x in self.plans_of(p)] if p.desk else [],
            }
            for p in gone
        ]

    @cached_property
    def skus(self) -> list[dict]:
        used: dict[str, int] = {}
        for plans in self.licences.values():
            for x in plans:
                used[x] = used.get(x, 0) + 1
        main = MIXES[self.c.plan][0]
        rows = []
        for product, n in used.items():
            sku, _, plans = PLANS[product]
            tidy = self.c.level_at(self.age) > 88
            spare = 0 if tidy else SPARE[self.c.plan] + len(self.staff) // 40 if product == main else 1
            lapsing = product == "VISIOCLIENT" and self.c.lapsing and self.age < 20
            rows.append(
                {
                    "skuId": sku,
                    "skuPartNumber": product,
                    "appliesTo": "User",
                    "capabilityStatus": "Warning" if lapsing else "Enabled",
                    "prepaidUnits": {"enabled": 0, "warning": n} if lapsing else {"enabled": n + spare},
                    "consumedUnits": n,
                    "servicePlans": [{"servicePlanName": s, "provisioningStatus": "Success"} for s in plans],
                }
            )
        return rows

    @cached_property
    def subscriptions(self) -> list[dict]:
        rows = []
        for s in self.skus:
            part = s["skuPartNumber"]
            warning = s["capabilityStatus"] == "Warning"
            trial = part == "Microsoft_365_Copilot" and self.c.trial
            renews = 13 if trial else 21 if warning else 25 + self._n("renews", part, 320)
            total = sum(s["prepaidUnits"].values())
            row = licencedata.subscription(
                f"sub-{s['skuId']}", s["skuId"], part, s["capabilityStatus"], trial=trial, total=total, ends_in=renews
            )
            rows.append(row)
        return rows

    # -- Sign-in and admins ------------------------------------------------------------------

    @cached_property
    def registration(self) -> list[dict]:
        strong = not self.has("phishing_resistant")
        rows = []

        def row(uid, name, address, methods, guest=False):
            mfa = any(m != "securityQuestion" for m in methods)  # which only resets a password
            rows.append(
                {
                    "id": uid,
                    "userPrincipalName": address,
                    "userDisplayName": name,
                    "userType": "guest" if guest else "member",
                    "isAdmin": uid in self.admins,
                    "isMfaRegistered": mfa,
                    "isMfaCapable": mfa,
                    "methodsRegistered": methods,
                    "isSsprRegistered": bool(methods),
                    "isSsprCapable": bool(methods),
                    "isPasswordlessCapable": any(m.startswith(("pass", "fido", "windows")) for m in methods),
                }
            )

        for u in self.users:
            uid, kind = u["id"], u["userType"]
            if kind == "Guest":
                row(uid, u["displayName"], u["userPrincipalName"], ["microsoftAuthenticatorPush"], guest=True)
            elif uid == "u4":
                row(
                    uid,
                    u["displayName"],
                    u["userPrincipalName"],
                    [] if self.has("admin_without_mfa") or self.has_open("breakglass_password") else ["fido2"],
                )
            elif uid in self.admins:
                late = self.has("admin_without_mfa") and uid.startswith("d")  # promoted, and never set it up
                app = [] if late else ["microsoftAuthenticatorPush", "softwareOneTimePasscode"]
                row(uid, u["displayName"], u["userPrincipalName"], ["passKeyDeviceBound", *app] if strong else app)
            elif uid.startswith("x"):
                row(uid, u["displayName"], u["userPrincipalName"], [])
            else:
                asks = self.has("security_questions") and self.c.chance("questions", uid) < 0.15
                row(uid, u["displayName"], u["userPrincipalName"], self.methods(uid) + ["securityQuestion"] * asks)
        return rows

    def methods(self, uid: str) -> list[str]:
        if uid in self.quiet or self.one("no_mfa", uid):
            return []
        if self.one("phone_only", uid):
            return ["mobilePhone"]
        n = self._n("method", uid, 100)
        if n < 22:
            return ["windowsHelloForBusiness", "microsoftAuthenticatorPush"]
        if n < 22 + self.c.level_at(self.age) / 4:
            return ["passKeyDeviceBoundAuthenticator", "microsoftAuthenticatorPush"]
        return ["microsoftAuthenticatorPush", "softwareOneTimePasscode"]

    def method_details(self, uid: str) -> list[dict]:
        """The same, as Microsoft lists one person's methods: how a tenant without Entra ID P1 is read."""
        held = next((r["methodsRegistered"] for r in self.registration if r["id"] == uid), [])
        kinds = {METHOD_KINDS[m] for m in held if m in METHOD_KINDS} | {"password"}
        return [{"@odata.type": f"#microsoft.graph.{k}AuthenticationMethod", "id": k} for k in sorted(kinds)]

    @cached_property
    def role_assignments(self) -> list[dict]:
        def assignment(n, role, uid, name, kind="Member"):
            address = next((u["userPrincipalName"] for u in self.users if u["id"] == uid), uid)
            return {
                "id": f"a{n}",
                "roleDefinitionId": role,
                "principalId": uid,
                "directoryScopeId": "/",
                "principal": graphdata._user_principal(uid, name, address, user_type=kind),
            }

        rows = [assignment(n, role, uid, name) for n, (uid, (name, role)) in enumerate(self.admins.items())]
        if self.has("guest_admin") and self.guests:
            guest = self.guests[0]
            rows.append(assignment(50, graphdata.EXCH, guest["id"], guest["displayName"], "Guest"))
        if self.has("app_admin"):
            app = {"@odata.type": "#microsoft.graph.servicePrincipal", "id": "sp1", "displayName": self.sector.app}
            rows.append(
                {
                    "id": "a60",
                    "roleDefinitionId": graphdata.EXCH,
                    "principalId": "sp1",
                    "directoryScopeId": "/",
                    "principal": app,
                }
            )
        return rows

    @cached_property
    def eligible(self) -> list[dict]:
        """Privileged Identity Management: roles people switch on when they need them (Entra ID P2)."""
        if not self.c.p2:
            return []
        roles = ("f28a1f50-f6e7-4571-818b-6a12f2af6b6c", graphdata.EXCH, "194ae4cb-b126-40b2-bd5b-6091b380977d")
        return [
            {
                "id": f"e{n}",
                "roleDefinitionId": role,
                "principalId": "u1",
                "directoryScopeId": "/",
                "principal": graphdata._user_principal("u1", self.ann.name, self.ann.address),
            }
            for n, role in enumerate(roles)
        ]

    @cached_property
    def policies(self) -> list[dict]:
        """Conditional Access: Harbour IT's numbered baseline, rolled out a policy at a time and in report-only
        mode first. A client without Entra ID P1 has none, and uses security defaults instead."""
        if not self.c.p1:
            return []
        level, admin_roles = self.c.level_at(self.age), list(dd.ADMIN_ROLES)

        def policy(n, name, at, users=None, apps=None, grant=("mfa",), state=None, **conditions):
            """``at`` is the level it's switched on at; it's report-only for the ten levels before."""
            shift = (self.c.chance("policy", n) - 0.5) * 12
            state = state or ("enabled" if level >= at + shift else "enabledForReportingButNotEnforced")
            return level >= at + shift - 10, {
                "id": f"ca-{n:03d}",
                "displayName": f"CA{n:03d} {name}",
                "state": state,
                "createdDateTime": iso(self.c.since - 3 * n),
                "conditions": {
                    "users": {"excludeUsers": ["u4"], **(users or {"includeUsers": ["All"]})},
                    "applications": apps or {"includeApplications": ["All"]},
                    "clientAppTypes": ["all"],
                    **conditions,
                },
                "grantControls": {"operator": "OR", "builtInControls": list(grant)} if grant else None,
                "sessionControls": None
                if grant
                else {"signInFrequency": {"value": 8, "type": "hours", "isEnabled": True}},
            }

        on = lambda problem: "enabledForReportingButNotEnforced" if self.has(problem) else "enabled"  # noqa: E731
        rows = [
            (True, policy(1, "All users: require MFA", 0, state=on("no_mfa_policy"))[1]),
            (
                not self.has("legacy_auth") or level > 28,
                policy(
                    2,
                    "All users: block legacy authentication",
                    0,
                    {"includeUsers": ["All"], "excludeUsers": ["u4", "u1"]} if self.left_out else None,
                    grant=("block",),
                    state=on("legacy_auth"),
                    clientAppTypes=["exchangeActiveSync", "other"],
                )[1],
            ),
            policy(3, "Admins: require MFA every time", 34, {"includeRoles": admin_roles}),
            policy(
                4,
                "All users: block sign-ins from outside our countries",
                52,
                grant=("block",),
                locations={"includeLocations": ["All"], "excludeLocations": ["loc-uk"]},
            ),
            policy(5, "Azure management: require MFA", 44, apps={"includeApplications": [dd.AZURE_MANAGEMENT]}),
            (
                self.c.level_at(self.age) > 58 or not self.has("ca_device"),
                policy(
                    6,
                    "All users: require a compliant or joined device",
                    0,
                    grant=("compliantDevice", "domainJoinedDevice"),
                    state=on("ca_device"),
                )[1],
            ),
            policy(7, "Admins: sign in again after 8 hours", 66, {"includeRoles": admin_roles}, grant=()),
            policy(8, "Joining a device: require MFA", 61, apps={"includeUserActions": ["urn:user:registerdevice"]}),
            policy(9, "Guests: require MFA", 57, {"includeUsers": ["GuestsOrExternalUsers"]}),
            policy(
                12,
                "All users: block device code sign-in",
                55,
                grant=("block",),
                authenticationFlows={"transferMethods": "deviceCodeFlow"},
            ),
        ]
        if self.c.p2:
            rows += [
                policy(10, "Risky users: require MFA", 50, userRiskLevels=["high"]),
                policy(11, "Risky sign-ins: block", 64, grant=("block",), signInRiskLevels=["high"]),
            ]
        if self.has("old_mfa_prompt"):  # from before the baseline, through another company's MFA
            _, duo = policy(90, "", 0, state="enabledForReportingButNotEnforced")
            duo["displayName"] = "Old Duo MFA prompt"
            duo["grantControls"] |= {"builtInControls": [], "customAuthenticationFactors": ["RequireDuoMfa"]}
            rows.insert(0, (True, duo))
        return self._policy_changes([p for keep, p in rows if keep])

    def _policy_changes(self, rows: list[dict]) -> list[dict]:
        """What changed in the last few weeks: one policy switched on, and at some clients a setting altered or a
        policy turned off for a week and back on again."""
        n = self.c.chance("last policy")
        done = [p for p in rows if p["state"] == "enabled" and p["id"] not in ("ca-001", "ca-002")]
        if done and n < 0.75 and self.age > 3 + int(n * 36):
            pick = done[int(n * 1.3333 * len(done)) % len(done)]
            pick["state"] = "enabledForReportingButNotEnforced"
        for p in rows:
            if p["sessionControls"] and self.age > 12 + int(n * 14):
                p["sessionControls"]["signInFrequency"]["value"] = 12
            if p["id"] == "ca-002" and n > 0.6 and 14 < self.age <= 21:
                p["state"] = "disabled"
        return rows

    @cached_property
    def security_defaults(self) -> bool:
        return not self.c.p1 and not self.has("no_mfa_policy")

    @cached_property
    def authorization(self) -> dict:
        """The tenant's own settings, from Microsoft's defaults to locked down."""
        p = copy.deepcopy(tenantsettingsdata.OPEN_POLICY)
        may = p["defaultUserRolePermissions"]
        p["guestUserRoleId"] = (
            tenantsettingsdata.MEMBER_GUESTS if self.has("guest_access") else tenantsettingsdata.LIMITED_GUESTS
        )
        p["allowInvitesFrom"] = "everyone" if self.has("guest_invites") else "adminsAndGuestInviters"
        p["allowEmailVerifiedUsersToJoinOrganization"] = self.has("email_join")
        may["allowedToCreateApps"] = self.has("app_registration")
        may["allowedToCreateTenants"] = self.has("tenant_creation")
        may["permissionGrantPoliciesAssigned"] = (
            ["ManagePermissionGrantsForSelf.microsoft-user-default-legacy"] if self.has("user_consent") else []
        )
        return p

    @cached_property
    def consent_requests(self) -> dict:
        off = self.has("user_consent") or self.has("consent_requests")
        return tenantsettingsdata.ADMIN_CONSENT_POLICY if off else tenantsettingsdata.ADMIN_CONSENT_ON

    @cached_property
    def methods_policy(self) -> dict:
        p = copy.deepcopy(graphdata.AUTH_METHODS_POLICY)
        level = self.c.level_at(self.age)
        for m in p["authenticationMethodConfigurations"]:
            if m["id"] == "Sms":
                m["state"] = "enabled" if level < 78 else "disabled"
            elif m["id"] == "Fido2":
                m["state"] = "enabled" if level > 45 else "disabled"
            elif m["id"] == "TemporaryAccessPass":
                m["state"] = "enabled" if level > 60 else "disabled"
        return p

    # -- Mail --------------------------------------------------------------------------------

    @cached_property
    def exchange(self) -> dict:
        domain, quota = self.c.domain, "49.5 GB (53,150,220,288 bytes)"
        boxes, stats, cas, perms, send_as = [], {}, [], {}, []
        staff = [p for p in self.staff + self.leavers if p.uid in self.licences]
        forwarded = self._forwarded(staff)

        def add(uid, address, name, kind, size, **extra):
            guid = f"g-{uid}"
            boxes.append(
                {
                    "ExternalDirectoryObjectId": uid,
                    "Guid": guid,
                    "UserPrincipalName": address,
                    "PrimarySmtpAddress": address,
                    "DisplayName": name,
                    "Name": uid,
                    "Alias": address.split("@")[0],
                    "RecipientTypeDetails": kind,
                    "GrantSendOnBehalfTo": [],
                    "ProhibitSendQuota": quota,
                    "ArchiveStatus": "None",
                    "LitigationHoldEnabled": False,
                    "InPlaceHolds": [],
                    **dd.mailbox_limits(address.split("@")[0], kind),
                    **extra,
                }
            )
            stats[guid] = [
                {
                    "TotalItemSize": f"{size:.1f} GB ({int(size * GB):,} bytes)",
                    "TotalDeletedItemSize": f"{size / 20:.1f} GB ({int(size * GB / 20):,} bytes)",
                    "ItemCount": int(size * 2400),
                }
            ]
            perms[guid] = [{"User": "NT AUTHORITY\\SELF", "AccessRights": ["FullAccess"], "IsInherited": False}]

        def protocols(uid, address, smtp, pop, imap):
            cas.append(
                {
                    "ExternalDirectoryObjectId": uid,
                    "Guid": f"g-{uid}",
                    "PrimarySmtpAddress": address,
                    "SmtpClientAuthenticationDisabled": None if smtp else True,
                    "PopEnabled": pop,
                    "ImapEnabled": imap,
                    "MAPIEnabled": True,
                    "OWAEnabled": True,
                    "ActiveSyncEnabled": self.c.chance("phone mail", uid) < 0.8,
                    "EwsEnabled": True,
                }
            )

        old_protocols = self.c.level_at(self.age) < 82
        for p in staff:
            chance = self.c.chance("mailbox", p.uid)
            # Mailboxes grow a little every month; about one in a hundred is close to full.
            full = 44.8 + (chance - 0.99) * 420 if chance > 0.99 else 1.5 + 33 * chance**2
            size = full * (1 - min(self.age, p.joined) * 0.0007)
            extra = {}
            if p.uid in forwarded:
                extra = {
                    "ForwardingSmtpAddress": f"smtp:{p.address.split('@')[0]}@{forwarded[p.uid]}",
                    "DeliverToMailboxAndForward": self.c.chance("copy", p.uid) > 0.4,
                }
            if chance > 0.8 or p.head:
                extra["ArchiveStatus"] = "Active"
            if self.sector.holds and self.c.chance("hold", p.uid) < 0.1:
                extra["LitigationHoldEnabled"] = True
            if self.sector.holds and self.c.chance("case", p.uid) < 0.05:
                extra["InPlaceHolds"] = [f"UniH{zlib.crc32(p.uid.encode()):032x}"]
            add(p.uid, p.address, p.name, "UserMailbox", size, **extra)
            n = self._n("protocol", p.uid, 100)
            protocols(
                p.uid, p.address, old_protocols and n < 9, old_protocols and n % 11 == 3, old_protocols and n < 18
            )
        helpers = [p for p in staff if p.uid not in ("u1", "u2")]
        for i, (uid, alias, name, kind, size) in enumerate(self.shared_mailboxes):
            address = f"{alias}@{domain}"
            behalf = {"GrantSendOnBehalfTo": [self.ann.name]} if i == 0 else {}
            add(uid, address, name, kind, size * (1 - self.age * 0.0008), **behalf)
            if kind == "RoomMailbox":
                continue
            picked = sorted(helpers, key=lambda p, a=alias: self.c.chance("access", a, p.uid))[: 2 + i % 3]
            who = [self.ann.address] + [p.address for p in picked]
            if i == 1 and self.c.level_at(self.age) < 66:  # a leaver and someone outside still have access
                who += [self.bob.address, self.sector.outside[0][0]]
            perms[f"g-{uid}"] += [{"User": w, "AccessRights": ["FullAccess"], "IsInherited": False} for w in who]
            send_as += [{"Identity": uid, "Trustee": w, "AccessRights": ["SendAs"]} for w in who[:2]]
            protocols(uid, address, old_protocols and i == 0, False, old_protocols and i == 0)
        return {
            **graphdata.EXCHANGE,
            "Get-InboxRule": dd.folders(self.inbox_rules),
            "Get-AcceptedDomain": [{"DomainName": domain, "DomainType": "Authoritative", "Default": True}],
            "Get-OrganizationConfig": self._organisation,
            "Get-AdminAuditLogConfig": [{"UnifiedAuditLogIngestionEnabled": not self.has("audit_log_off")}],
            "Get-TransportConfig": [{"SmtpClientAuthenticationDisabled": not self.has("smtp_auth")}],
            "Get-Mailbox": boxes,
            "Get-MailboxPermission": perms,
            "Get-MailboxStatistics": stats,
            "Get-CASMailbox": cas,
            "Get-RecipientPermission": send_as,
            **self.mail_flow,
            **self.mail_rules,
            **self.threats,
        }

    def _organisation(self, asked: dict) -> list[dict]:
        """Exchange Web Services is off where somebody has looked at what still uses it. Exchange only gives the
        list of apps allowed to use it when asked for that by name."""
        level = self.c.level_at(self.age)
        row = {"AuditDisabled": False, "InPlaceHolds": [], "EwsEnabled": level < 78}
        apps = [app_id(self.sector.app)] * (self.c.chance("old calendar link") < 0.6)
        apps += [app_id("Mail Sync Pro")] * self.has("risky_app")
        return [row | {"EwsAllowedAppIDs": ",".join(apps)} if asked else row]

    @cached_property
    def threats(self) -> dict:
        """What email protection stopped in 90 days, the settings below Microsoft's presets (the same policies as
        ``mail_rules``), what the allow list lets in, and the last week's clicks on dangerous links."""
        data, people = emailthreatsdata, [p for p in self.staff if p.uid != "u2" and p.uid in self.licences]
        rng = random.Random(f"{self.c.name} threats")  # noqa: S311
        caught = dd.caught(rng, len(people), self.now, self.c.defender, busy=0.6 + self.c.chance("spam") * 0.9)
        spam, phish, malware = (
            ("Anti-Spam", "Default"),
            ("Anti-Phishing", "Office365 AntiPhish Default"),
            ("Anti-Malware", "Default"),
        )

        def gap(policy: tuple[str, str], setting: str, current: str, wanted: str, about: str) -> dict:
            return data.gap(*policy, setting, current, wanted, str(len(people)), about)

        tidy = self.c.level_at(self.age) > 76
        bulk = "How much marketing mail gets through: a lower number lets in less"
        standard = [] if tidy else [gap(spam, "Bulk email threshold", "7", "6", bulk)]
        strict = [gap(spam, "Bulk email threshold", "6" if tidy else "7", "5", bulk)]
        strict.append(
            gap(spam, "Bulk detection action", "MoveToJmf", "Quarantine", "Where marketing mail over the limit goes")
        )
        if not tidy:
            about = "Where a message judged to be spam goes"
            strict.append(gap(spam, "Spam detection action", "MoveToJmf", "Quarantine", about))
        weak = []
        if self.has("spoof_off"):
            weak.append(gap(phish, "Enable spoof intelligence", "False", "True", "Look for faked sender addresses"))
        if self.has("malware_filter_off"):
            about = "Hold risky kinds of attachment"
            weak.append(gap(malware, "Enable the common attachments filter", "False", "True", about))

        def entry(value: str, action: str = "Allow", **more) -> dict:
            return data.entry(value, action, ModifiedBy=f"harbourit@{self.c.tenant}.onmicrosoft.com", **more)

        blocked = [entry("accounts@paypa1-billing.example", "Block"), entry("prizes.example", "Block")]
        senders, urls = blocked[: 1 + int(self.c.chance("blocked") * 2)], []
        if self.has("supplier_allowed"):
            used = iso(1 + self._n("allowed", "supplier", 20))
            senders.append(entry("supplierhub.example", Notes="Invoices kept landing in Junk", LastUsedDate=used))
        if self.c.chance("allowed for a while") < 0.4:
            partner, note = self.sector.outside[0][0], "Until they fix their DMARC record"
            senders.append(entry(partner, expires=9 + self._n("allowed", "partner", 25), Notes=note))
        if self.c.chance("allowed link") < 0.25:
            urls.append(entry("events.example/tickets", RemoveAfter=45, LastUsedDate=iso(9)))

        n, outcomes = len(people), Counter(c["Action"] for c in self.clicks)
        totals = [data.total("Allowed", n * 38, n), *(data.total(how, k, k) for how, k in sorted(outcomes.items()))]
        return {
            "Get-MailTrafficATPReport": data.threats(caught),
            "Get-SafeLinksDetailReport": data.clicks(self.clicks),
            "Get-SafeLinksAggregateReport": data.totals(totals),
            "Get-ConfigAnalyzerPolicyRecommendation": data.settings(standard + weak, strict + weak),
            "Get-TenantAllowBlockListItems": data.lists(Sender=senders, Url=urls),
        }

    @cached_property
    def clicks(self) -> list[dict]:
        """90 days of clicks on dangerous links. Microsoft lists the last week of them; ``demo_data.click_history``
        adds the rest."""
        if not self.c.defender:
            return []
        rng = random.Random(f"{self.c.name} clicks")  # noqa: S311
        people = [p for p in self.c.people if p.left < 0 and p.uid not in ("u1", "u2") and p.joined > 100]
        midnight = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        rows = []
        for n in range(round((2 + len(people) / 9) * (1.5 - self.c.level / 100))):
            back, minute, who = rng.randint(1, min(88, self.c.since)), rng.randint(480, 1070), rng.choice(people)
            how = rng.choices(
                ("Blocked", "ClickedEvenBlocked", "ClickedDuringScan"), (80, max(2, 34 - self.c.level / 3), 6)
            )[0]
            if n == 1 and self.c.level < 60:  # where people haven't been shown what to look for
                how = "ClickedEvenBlocked"
            where = rng.choice(
                ("passw0rd-reset.example", "paypa1-billing.example", "quick-favour.example", "prizes.example")
            )
            app = rng.choices(("Email Client", "Teams", "OfficeDocs"), (7, 2, 1))[0]
            at = midnight - timedelta(days=back) + timedelta(minutes=minute)
            click = emailthreatsdata.click(back, who.address, how, where, app)
            rows.append(click | {"ClickTime": at.strftime("%Y-%m-%dT%H:%M:%S")})
        return rows

    def _forwarded(self, staff: list[Person]) -> dict[str, str]:
        if not self.has("forwarding"):
            return {}
        order = sorted((p for p in staff if p.uid not in ("u1", "u2")), key=lambda p: self.c.chance("forward", p.uid))
        return {
            p.uid: ("homemail.example", "webpost.example")[i % 2] for i, p in enumerate(order[: 1 + len(staff) // 45])
        }

    @cached_property
    def inbox_rules(self) -> dict:
        rules = {}
        staff = [p for p in self.staff if p.uid.startswith("d")]
        for p in staff:
            if self.c.chance("rule", p.uid) < 0.22:
                rules[p.uid] = [
                    {
                        "id": f"r-{p.uid}",
                        "displayName": "Newsletters",
                        "isEnabled": True,
                        "sequence": 1,
                        "conditions": {"senderContains": ["newsletter"]},
                        "actions": {"moveToFolder": "fid-news", "stopProcessingRules": False},
                    }
                ]
        order = sorted((p for p in staff if p.left < 0), key=lambda p: self.c.chance("odd rule", p.uid))
        if self.has("rule_forwarding"):
            rules[order[0].uid] = [
                {
                    "id": f"r-{order[0].uid}-fwd",
                    "displayName": "Invoices to bookkeeper",
                    "isEnabled": True,
                    "sequence": 1,
                    "conditions": {"subjectContains": ["invoice"]},
                    "actions": {"forwardTo": [{"emailAddress": {"address": "bookkeeping@ledgerline.example"}}]},
                }
            ]
        if self.has("hidden_rule"):
            rules[order[1].uid] = [
                {
                    "id": f"r-{order[1].uid}-hide",
                    "displayName": ".",
                    "isEnabled": True,
                    "sequence": 1,
                    "conditions": {"bodyContains": ["invoice", "payment"]},
                    "actions": {"moveToFolder": "fid-rss", "markAsRead": True, "stopProcessingRules": True},
                }
            ]
        return rules

    @cached_property
    def mail_flow(self) -> dict:
        """Phones, distribution lists and ten days of messages."""
        domain, now = self.c.domain, self.now
        rng = Steady(f"{self.c.name} mail")
        staff = [p for p in self.staff if p.uid != "u2" and p.uid in self.licences]
        phones, stats = [], {}
        models = (
            ("iPhone 16", "iOS 26.1 23B85"),
            ("iPhone 14", "iOS 18.7 22H20"),
            ("SM-S921B", "Android 16"),
            ("Pixel 9", "Android 16"),
        )
        for p in staff:
            n = self._n("phone", p.uid, 100)
            owned = []
            if n < 70 and p.uid not in self.quiet:
                owned.append((*models[n % 4], "Outlook" if n < 50 else "EAS", self.last_seen(p) + 0.1))
            if n % 17 == 3 and self.c.level < 85:  # an old phone nobody removed
                owned.append(("iPhone 11", "iOS 15.7 19H12", "EAS", 150 + n))
            for model, system, app, seen in owned:
                device_id = f"{zlib.crc32((self.c.base + p.uid + model).encode()):08X}"
                identity = f"{p.uid}\\ExchangeActiveSyncDevices\\{model.split()[0]}§{device_id}"
                phones.append(
                    {
                        "DeviceId": device_id,
                        "DeviceModel": model,
                        "DeviceType": model.split()[0],
                        "DeviceOS": system,
                        "FriendlyName": "",
                        "ClientType": app,
                        "DeviceAccessState": "Allowed",
                        "DeviceAccessStateReason": "Global",
                        "FirstSyncTime": iso(min(p.joined, 90 + n * 5)),
                        "IsManaged": False,
                        "Identity": identity,
                        "Guid": f"dev-{device_id}",
                    }
                )
                stamp = dd._ts(now - timedelta(days=seen))
                stats.setdefault(f"g-{p.uid}", []).append(
                    {
                        "Identity": identity,
                        "Guid": f"dev-{device_id}",
                        "LastSuccessSync": stamp,
                        "LastSyncAttemptTime": stamp,
                        "Status": "DeviceOk",
                    }
                )
        everyone = [p.address for p in staff]
        lists = [("All staff", "allstaff", "u1", everyone, 40)]
        for department in list(self.sector.departments)[:3]:
            who = [p.address for p in staff if p.department == department]
            alias = department.lower().replace(" ", "") + "-team"
            lists.append((f"{department} team", alias, "u1", who, 9))
        lists.append(("Website enquiries", "enquiries", "u1", rng.sample(everyone, 3), 25))
        if self.c.level < 90:
            lists += [
                ("Christmas party 2023", "xmas2023", None, rng.sample(everyone, 9), 0),
                ("Old projects", "oldprojects", None, [], 0),
            ]
        groups, members, trace = [], {}, []
        for n, (name, alias, owner, who, sent) in enumerate(lists):
            address = f"{alias}@{domain}"
            groups.append(
                {
                    "Name": name,
                    "DisplayName": name,
                    "PrimarySmtpAddress": address,
                    "Guid": f"dl-{n}",
                    "ExternalDirectoryObjectId": f"dl-{n}",
                    "RecipientTypeDetails": "MailUniversalDistributionGroup",
                    "ManagedBy": [owner] if owner else [],
                    "RequireSenderAuthenticationEnabled": alias != "enquiries",
                    "HiddenFromAddressListsEnabled": False,
                    "IsDirSynced": False,
                    "WhenCreatedUTC": iso(500 + 90 * n),
                }
            )
            names = {p.address: p.name for p in staff}
            members[f"dl-{n}"] = [
                {"DisplayName": names.get(m, m), "PrimarySmtpAddress": m, "RecipientTypeDetails": "UserMailbox"}
                for m in who
            ]
            for _ in range(sent):
                at = dd._ts(now - timedelta(hours=2 + rng.uniform(0, 236)))
                trace.append({"RecipientAddress": address, "Received": at, "Status": "Expanded"})
        senders = [
            "news@supplierhub.example",
            "billing@courier.example",
            "hello@events.example",
            "offers@deals.example",
        ]
        partners = [a for a, _ in self.sector.outside] + ["orders@supplierhub.example", "old@gone.example"]
        flow = []
        for _ in range(len(everyone) * 5):
            who, roll = rng.choice(everyone), rng.random()
            if roll < 0.55:
                status = rng.choices(["Delivered", "FilteredAsSpam", "Quarantined", "Failed"], [88, 8, 3, 1])[0]
                row = {"SenderAddress": rng.choice(senders), "RecipientAddress": who, "Status": status}
            elif roll < 0.8:
                partner = rng.choice(partners)
                status = "Failed" if partner.endswith("gone.example") else "Delivered"
                row = {"SenderAddress": who, "RecipientAddress": partner, "Status": status}
            else:
                row = {"SenderAddress": who, "RecipientAddress": rng.choice(everyone), "Status": "Delivered"}
            flow.append({**row, "Received": dd._ts(now - timedelta(hours=1.5 + rng.uniform(0, 238)))})
        targets = rng.sample(everyone, 6)
        top = {
            "TopSpamRecipient": [{"C1": a, "C2": 60 // (n + 1) + 2} for n, a in enumerate(targets)],
            "TopPhishRecipient": [{"C1": a, "C2": 4 - n} for n, a in enumerate(targets[:3])],
        }
        # The same month of mail whenever it's read: Office Sentry adds what it reads to what it kept from before.
        held = dd.quarantined({"name": self.c.name}, everyone, targets)
        if not self.has("released_phish"):
            held = [m for m in held if m["ReleaseStatus"] != "RELEASED"]
        # Up to four people waiting for an answer, fewer where somebody looks every day.
        asked = [m for m in held if m["ReleaseStatus"] == "REQUESTED"]
        waiting = int(self.c.chance("quarantine requests") * (5 if self.c.level < 60 else 3))
        held = [m for m in held if m["ReleaseStatus"] != "REQUESTED"] + asked[:waiting]
        for n in range(len(asked), waiting):
            who, sender = rng.choice(everyone), rng.choice(partners[:-1])
            held.append(quarantinedata.message(len(held) + 5, who, "Spam", 1.2 + n, "REQUESTED", sender=sender))
        return {
            "Get-MobileDevice": phones,
            "Get-MobileDeviceStatistics": stats,
            "Get-DistributionGroup": groups,
            "Get-DistributionGroupMember": members,
            **dd.exchange_admins(
                {
                    group: [(p.uid, p.name, p.address) for p in staff[a:b]]
                    for group, a, b in (("Discovery Management", 4, 5), ("Recipient Management", 0, 2))
                }
                if self.has("too_many_admins")
                else {"Recipient Management": [(p.uid, p.name, p.address) for p in staff[:1]]}
            ),
            "Get-MessageTraceV2": mailflowdata.message_trace(trace, flow),
            "Get-MailTrafficSummaryReport": mailflowdata.traffic_summary(top),
            "Get-QuarantineMessage": quarantinedata.quarantine(held),
        }

    @cached_property
    def mail_rules(self) -> dict:
        """Mail flow rules, connectors and the protection policies."""

        def rule(n, name, priority, changed, state="Enabled", **does):
            return {
                "Name": name,
                "Guid": f"tr-{n}",
                "State": state,
                "Mode": "Enforce",
                "Priority": priority,
                "WhenChanged": iso(changed),
                **does,
            }

        rules = [
            rule(1, "Tag mail from outside", 0, 420, FromScope="NotInOrganization", PrependSubject="[EXTERNAL] "),
        ]
        if self.has("spam_bypass"):
            rules.append(
                rule(2, "Supplier invoices never junk", 1, 600, SenderDomainIs=["supplierhub.example"], SetSCL=-1)
            )
        if self.has("copy_outside"):
            words = self.sector.letters
            rules.append(
                rule(
                    3,
                    f"Copy {words.lower()}s to archive",
                    2,
                    700,
                    SubjectContainsWords=[words],
                    BlindCopyTo=["records@paperstore.example"],
                )
            )
        if self.c.level < 85:
            rules.append(rule(4, "Old disclaimer", 3, 900, "Disabled", ApplyHtmlDisclaimerText="<p>Confidential.</p>"))
        allowed = ["supplierhub.example"] if self.has("supplier_allowed") else []
        if self.has("free_mail_allowed"):
            allowed.append("gmail.com")
        good = self.c.level_at(self.age) > 76
        connector = {"Enabled": True, "ConnectorType": "Partner", "WhenChanged": iso(500)}
        relay = self.c.chance("relay") < 0.3
        default = {"IsDefault": True, "WhenChanged": iso(380)}
        return {
            "Get-TransportRule": rules,
            "Get-InboundConnector": [
                {
                    **connector,
                    "Name": "From mail filtering service",
                    "SenderDomains": ["smtp:*;1"],
                    "SenderIPAddresses": ["198.51.100.20", "198.51.100.21"],
                    "RequireTls": True,
                    "RestrictDomainsToIPAddresses": True,
                    "EFSkipIPs": ["198.51.100.20", "198.51.100.21"],
                }
            ]
            if relay
            else [],
            "Get-OutboundConnector": [
                {
                    **connector,
                    "Name": "To mail filtering service",
                    "RecipientDomains": ["*"],
                    "SmartHosts": ["relay.mailfilter.example"],
                    "UseMXRecord": False,
                    "TlsSettings": "DomainValidation",
                    "TlsDomain": "relay.mailfilter.example",
                }
            ]
            if relay
            else [],
            "Get-HostedContentFilterPolicy": [
                {
                    **default,
                    "Name": "Default",
                    "BulkThreshold": 6 if good else 7,
                    "SpamAction": "Quarantine" if good else "MoveToJmf",
                    "HighConfidenceSpamAction": "Quarantine",
                    "PhishSpamAction": "Quarantine",
                    "HighConfidencePhishAction": "Quarantine",
                    "BulkSpamAction": "MoveToJmf",
                    "AllowedSenderDomains": allowed,
                    "SpamZapEnabled": True,
                    "PhishZapEnabled": True,
                }
            ],
            "Get-HostedContentFilterRule": [],
            "Get-AntiPhishPolicy": [
                {
                    **default,
                    "Name": "Office365 AntiPhish Default",
                    "Enabled": True,
                    "EnableSpoofIntelligence": not self.has("spoof_off"),
                    "HonorDmarcPolicy": True,
                    "EnableUnauthenticatedSender": True,
                }
            ],
            "Get-AntiPhishRule": [],
            "Get-MalwareFilterPolicy": [
                {
                    **default,
                    "Name": "Default",
                    "EnableFileFilter": not self.has("malware_filter_off"),
                    "FileTypes": ["ace", "apk", "app", "cab", "dmg", "exe", "iso", "jar", "js", "msi", "ps1", "vbs"],
                    "ZapEnabled": True,
                }
            ],
            "Get-MalwareFilterRule": [],
            "Get-EOPProtectionPolicyRule": [
                {"Name": "Standard Preset Security Policy", "State": "Enabled", "Priority": 0}
            ]
            if good
            else [],
        }

    @cached_property
    def auto_replies(self) -> dict:
        def on(text, audience="all", start=None, end=None):
            when = lambda d: {  # noqa: E731
                "dateTime": (self.now - timedelta(days=d or 0)).strftime("%Y-%m-%dT%H:00:00.0000000"),
                "timeZone": "UTC",
            }
            return {
                "status": "scheduled" if start is not None else "alwaysEnabled",
                "externalAudience": audience,
                "scheduledStartDateTime": when(start),
                "scheduledEndDateTime": when(end),
                "internalReplyMessage": f"<p>{text}</p>",
                "externalReplyMessage": f"<p>{text}</p>",
            }

        out = {u["id"]: {"status": "disabled"} for u in self.users}
        staff = sorted(
            (p for p in self.staff if p.uid.startswith("d") and p.left < 0 and not p.head),
            key=lambda p: self.c.chance("away", p.uid),
        )
        if self.age < 7 and len(staff) > 2:
            out[staff[0].uid] = on("I'm at a trade show this week and will reply on Monday.", "contactsOnly")
            out[staff[1].uid] = on("I'm on annual leave and back in two weeks.", start=-4, end=-18)
        if self.c.level < 82 and len(staff) > 2:
            out[staff[2].uid] = on("I'm on leave until 2 September. For anything urgent please email the office.")
        if "u2" in out:
            out["u2"] = on(f"{self.bob.name} has left the company. Please contact {self.ann.address} instead.")
        return out

    def dns(self, name: str, rdtype: str) -> list[str]:
        """The client's public records. Its second domain is only there to protect the name."""
        d = self.c.domain
        spf = "v=spf1 include:spf.protection.outlook.com"
        policy = "none" if self.has("dmarc") else "quarantine" if self.c.level_at(self.age) < 92 else "reject"
        records = {
            (d, "MX"): [f"{d.replace('.', '-')}.mail.protection.outlook.com"],
            (d, "TXT"): [f"{spf} ip4:198.51.100.0/24 {'~all' if self.has('spf') else '-all'}", "MS=ms123"],
            ("spf.protection.outlook.com", "TXT"): ["v=spf1 ip4:40.92.0.0/15 -all"],
            (f"_dmarc.{d}", "TXT"): [f"v=DMARC1; p={policy}; rua=mailto:dmarc@{d}"],
        }
        if not self.has("dkim"):
            for n in (1, 2):
                target = f"selector{n}-{d.replace('.', '-')}._domainkey.{self.c.tenant}.onmicrosoft.com"
                records[(f"selector{n}._domainkey.{d}", "CNAME")] = [target]
                records[(target, "TXT")] = ["v=DKIM1; k=rsa; p=MIGfMA0GCSqGSIb3DQEBAQUAA4GN"]
        if not self.has("mta_sts"):
            records[(f"_mta-sts.{d}", "TXT")] = ["v=STSv1; id=20260101"]
            records[(f"_smtp._tls.{d}", "TXT")] = [f"v=TLSRPTv1; rua=mailto:tls@{d}"]
        parked = f"{self.c.base}-uk.example"
        if not self.has("dmarc"):
            records[(parked, "TXT")] = ["v=spf1 -all"]
            records[(f"_dmarc.{parked}", "TXT")] = ["v=DMARC1; p=reject"]
        return list(records.get((name, rdtype), []))

    def mta_sts(self, domain: str) -> str:
        """The policy file a domain that uses MTA-STS publishes (``dnscheck.fetch_mta_sts``)."""
        mx = f"{domain.replace('.', '-')}.mail.protection.outlook.com"
        return f"version: STSv1\nmode: enforce\nmx: {mx}\nmax_age: 604800\n"

    # -- Devices -----------------------------------------------------------------------------

    @cached_property
    def devices(self) -> dict:
        """A computer for everyone at a desk, and the phones some people enrol. Clients without Intune have the
        records Entra ID keeps and nothing more."""
        entra, managed, keys, laps, fails = [], [], [], [], {}
        newest = device_rules.WINDOWS_RELEASES[0].min_build
        makes = (  # and, for the ones still on Windows 10, a model too old for Windows 11
            (("Dell", "Latitude 7450"), ("Dell", "Latitude 7480")),
            (("Lenovo", "ThinkPad T14 Gen 5"), ("Lenovo", "ThinkPad T470")),
            (("HP", "EliteBook 840 G11"), ("HP", "EliteBook 840 G4")),
            (("Microsoft", "Surface Laptop 7"), ("Microsoft", "Surface Laptop 2")),
            (("Dell", "OptiPlex 7020"), ("Dell", "OptiPlex 7050")),
        )
        intune = self.c.p1

        def add(p, key, name, system, version, make, model, joined, seen, owner="company", **state):
            compliant, encrypted = state.get("compliant", True), state.get("encrypted", True)
            space, spare = (256, 512, 512, 1024)[self._n("disk", key, 4)] * GB, self.c.chance("space", key)
            if not compliant:
                fails[f"md-{key}"] = dd.compliance_fails(system, version, encrypted, seen, self._n("fails", key, 3))
            entra.append(
                {
                    "id": f"ed-{key}",
                    "deviceId": f"dev-{key}",
                    "displayName": name,
                    "operatingSystem": system,
                    "operatingSystemVersion": version,
                    "trustType": state.get("trust", "AzureAd"),
                    "isManaged": intune and state.get("managed", True),
                    "isCompliant": compliant if intune else None,
                    "accountEnabled": True,
                    "approximateLastSignInDateTime": iso(seen),
                    "registrationDateTime": iso(joined),
                }
            )
            if intune and state.get("managed", True):
                managed.append(
                    {
                        "id": f"md-{key}",
                        "deviceName": name,
                        "operatingSystem": system,
                        "osVersion": version,
                        "complianceState": "compliant" if compliant else "noncompliant",
                        "isEncrypted": encrypted,
                        "lastSyncDateTime": iso(seen),
                        "managementCertificateExpirationDate": iso(dd.certificate_age(seen, self._n("mdm", key, 300))),
                        "enrolledDateTime": iso(joined),
                        "userId": p.uid,
                        "userPrincipalName": p.address,
                        "managedDeviceOwnerType": owner,
                        "manufacturer": make,
                        "model": model,
                        "jailBroken": "Unknown" if system in ("Windows", "macOS") else "False",
                        "azureADDeviceId": f"dev-{key}",
                        "serialNumber": f"{zlib.crc32(f'{self.c.base}{key}'.encode()):08X}",
                        "totalStorageSpaceInBytes": space,
                        "freeStorageSpaceInBytes": int(space * (0.05 if spare < 0.04 else 0.15 + spare * 0.6)),
                    }
                )

        kept = [p for p in self.leavers if self.c.chance("laptop kept", p.uid) < 0.6]  # nobody has had it back
        for p in self.staff + kept:
            if p.uid == "u2" or p.uid in self.quiet:
                continue
            n = self._n("pc", p.uid, 1000)
            joined = min(p.joined, round(60 + n * (2.2 - self.c.level / 90)))  # the best run replace them soonest
            if p.desk:
                seen = 36 + n % 40 if self.one("no_check_in", p.uid) else self.last_seen(p) + 0.1
                encrypted = not self.one("unencrypted", p.uid)
                if self.sector.macs and n < self.sector.macs * 1000:
                    build = "26.1" if n % 5 else "15.7"
                    make = ("Apple", "MacBook Pro" if n % 2 else "MacBook Air")
                    name = f"MAC-{p.name.split()[-1].upper()[:8]}"
                    add(p, p.uid, name, "macOS", build, *make, joined, seen, encrypted=encrypted, compliant=encrypted)
                else:
                    old = self.one("windows_10", p.uid)
                    build = 19045 if old else 26100 if self.one("windows_24h2", p.uid) else newest
                    ok = encrypted and not old and seen < 30 and not self.one("not_compliant", p.uid)
                    name = f"{'DESK' if n % 3 == 0 else 'LAPTOP'}-{p.name.split()[-1].upper()[:8]}{n % 90 + 10}"
                    trust = "ServerAd" if self.c.hybrid and n % 3 else "AzureAd"
                    lone = n % 23 == 5 and self.has("unmanaged_pc")
                    add(
                        p,
                        p.uid,
                        name,
                        "Windows",
                        f"10.0.{build}.{6332 if old else 7019 + n % 3}",
                        *makes[n % 5][old and n % 10 < 8],
                        joined,
                        seen,
                        encrypted=encrypted,
                        compliant=ok,
                        trust=trust,
                        managed=not lone,
                    )
                    if encrypted and not lone and not self.one("no_key", p.uid):
                        keys.append(
                            {
                                "id": f"key-{p.uid}",
                                "createdDateTime": iso(joined - 1),
                                "deviceId": f"dev-{p.uid}",
                                "volumeType": "1",
                            }
                        )
                    if not self.one("no_laps", p.uid):
                        laps.append(
                            {
                                "id": f"dev-{p.uid}",
                                "deviceName": name,
                                "lastBackupDateTime": iso(n % 28),
                                "refreshDateTime": iso(n % 28 - 30),
                            }
                        )
            if n % 4 == 1:
                first = p.name.split()[0]
                model, system, version, make = (
                    ("iPhone 15", "iOS", "26.1", "Apple") if n % 8 < 6 else ("Pixel 9", "Android", "16", "Google")
                )
                add(
                    p,
                    f"{p.uid}p",
                    f"{first}'s {model.split()[0]}",
                    system,
                    version,
                    make,
                    model,
                    min(joined, 200),
                    self.last_seen(p),
                    "personal",
                    trust="Workplace",
                )
        if self.has("stale_device"):
            for n in range(1 + len(self.staff) // 30):
                entra.append(
                    {
                        **devicedata.ENTRA_DEVICES[2],
                        "id": f"ed-old{n}",
                        "deviceId": f"dev-old{n}",
                        "displayName": f"OLD-PC{n + 1:02d}",
                        "approximateLastSignInDateTime": iso(190 + 61 * n),
                        "registrationDateTime": iso(1500 + n),
                    }
                )
        return {
            "ENTRA_DEVICES": entra,
            "MANAGED_DEVICES": managed,
            "COMPLIANCE_FAILS": fails,
            "RECOVERY_KEYS": keys,
            "LAPS_BACKUPS": laps,
        }

    @cached_property
    def sync_clashes(self) -> dict[str, list[dict]]:
        """Addresses Active Directory has twice, at a client that syncs and hasn't tidied them up."""
        if not self.c.hybrid or self.c.level_at(self.age) > 80:
            return {"users": [], "groups": [], "contacts": []}
        clash = lambda *a, days, **more: hybriddata.clash(*a, since=iso(days + self.age), **more)  # noqa: E731
        first, second, third = self.staff[1], self.staff[2], self.staff[3]
        return {
            "users": [clash(first.uid, first.name, f"smtp:{second.address}", days=74)],
            "groups": [clash("ad-accounts", "Accounts (old)", f"smtp:accounts@{self.c.domain}", days=310)],
            "contacts": [clash("ad-contact", f"{third.name} (home)", f"smtp:{third.address}", days=128)],
        }

    @cached_property
    def laptops(self) -> dict:
        """Antivirus on each Windows computer, what it found, and how Endpoint analytics says each one runs. Some
        clients have never turned Endpoint analytics on."""
        states, found, starts, ready = {}, {t["id"]: [] for t in laptopdata.THREATS}, [], []
        trojan, unwanted = found
        measured = self.c.p1 and self.c.chance("startup figures") > 0.15
        pcs = [d for d in self.devices["MANAGED_DEVICES"] if d["operatingSystem"] == "Windows"]
        infected = min(pcs, key=lambda d: self.c.chance("infected", d["id"]), default={}).get("id")
        for d in pcs:
            key, name, n = d["id"], d["deviceName"], self._n("health", d["id"], 1000)
            old = d["osVersion"].startswith("10.0.19045")
            seen = (self.now - datetime.fromisoformat(d["lastSyncDateTime"])).days
            wrong = {}
            if self.one("antivirus_off", key):
                wrong = {
                    "malwareProtectionEnabled": False,
                    "realTimeProtectionEnabled": False,
                    "productStatus": "serviceNotRunning",
                }
            elif self.one("antivirus_old", key):
                wrong = {"signatureUpdateOverdue": True, "productStatus": "avSignaturesOutOfDate"}
            elif self.one("scan_overdue", key):
                wrong = {"quickScanOverdue": True}
            if n % 41 != 7:  # now and then Intune has no report from one
                states[key] = laptopdata.antivirus(key, reported=seen, **wrong)
            if key == infected and self.has_open("threat"):
                since = self.c.open["threat"][0]
                found[trojan].append(laptopdata.infected(key, name, "actionFailed", since, max(since - 1, 0), times=3))
            elif n % 53 == 11:
                found[trojan].append(laptopdata.infected(key, name, "cleaned", 20 + n % 60, 20 + n % 60))
            elif n % 17 == 3:
                found[unwanted].append(laptopdata.infected(key, name, "quarantined", 5 + n % 80, 5 + n % 80))
            if not measured:
                continue
            slow = old or n % 19 == 5
            starts.append(
                laptopdata.performance(
                    key,
                    name,
                    boot=95_000 + n * 70 if slow else 14_000 + n * 24,
                    login=60_000 + n * 30 if slow else 8_000 + n * 20,
                    blue=3 + n % 6 if n % 29 == 4 else int(n % 7 == 1),
                    restarts=2 + n % 12,
                    disk="hdd" if old and n % 2 else "ssd",
                    health="needsAttention" if slow else "meetingGoals",
                )
            )
            too_old = old and any(d["model"].endswith(end) for end in ("7480", "T470", "G4", "Laptop 2", "7050"))
            verdict = ("notCapable", "processorFamily") if too_old else ("capable",) if old else ("upgraded",)
            ready.append(laptopdata.readiness(key, name, *verdict))
        return {"ANTIVIRUS": states, "INFECTED": found, "PERFORMANCE": starts, "READINESS": ready}

    @cached_property
    def deadlines(self) -> dict:
        """What Microsoft deadlines and Coming up show beside the rest: Apple's certificate and tokens, what
        switching on each admin role asks for, and whether the group on the old memberOf rule was moved."""
        tidy, account = self.c.level_at(self.age) > 70, f"devices@{self.c.domain}"
        ahead = lambda what, last: 12 + self._n("ends", what, last) - self.age  # noqa: E731
        apps = deadlinesdata.apps_token("vpp1", self.c.name, ahead("apps", 340)) | {"appleId": account}
        phones = deadlinesdata.enrolment_token("dep1", f"{self.c.name} phones", ahead("phones", 340))
        top = ("Global Administrator", "Privileged Role Administrator", "Privileged Authentication Administrator")
        apple = self.c.p1 and self.c.chance("apple") < 0.8
        return {
            "APPLE_PUSH": deadlinesdata.push(ahead("push", 340), account) if apple else None,
            "APPLE_APPS": [apps] if apple else [],
            "APPLE_ENROLMENT": [phones | {"appleIdentifier": account}] if apple and self.c.staff > 25 else [],
            "ROLE_POLICIES": [
                deadlinesdata.role_policy(
                    rid,
                    approval=name in top,
                    lasts="PT4H" if name in top else "PT8H",
                    # One nobody tightened when the others were set up.
                    asks=("Justification",) if name == "Exchange Administrator" else deadlinesdata.ASKED,
                )
                for rid, name in dd.ADMIN_ROLES.items()
            ],
            "GROUP_PRIORITY": {"s5": "Standard" if tidy else "High"},
        }

    @cached_property
    def intune(self) -> dict:
        if not self.c.p1:  # Microsoft's answer without an Intune licence
            answer = (400, intunedata.UNLICENSED)
            names = ("deviceCompliancePolicies", "deviceConfigurations", "configurationPolicies")
            more = ("iosManagedAppProtections", "androidManagedAppProtections")
            return {"status": dict.fromkeys(names + more, answer)}
        everyone, level = [intunedata.ALL_DEVICES], self.c.level_at(self.age)
        windows, ios = copy.deepcopy(intunedata.COMPLIANCE_POLICIES)
        ios |= {"displayName": "iPhone and iPad baseline", "assignments": [] if self.has("ios_policy") else everyone}
        baseline = lambda pid, kind, name: {  # noqa: E731
            "@odata.type": f"#microsoft.graph.{kind}",
            "id": pid,
            "displayName": name,
            "description": None,
            "createdDateTime": iso(400),
            "lastModifiedDateTime": iso(120),
            "passwordRequired": True,
            "assignments": ios["assignments"],
        }
        compliance = [windows, ios, baseline("cp-android", "androidCompliancePolicy", "Android baseline")]
        if self.sector.macs:
            compliance.append(baseline("cp-mac", "macOSCompliancePolicy", "Mac baseline"))
        broad, pilot, firewall, mac = copy.deepcopy(intunedata.CONFIGURATIONS)
        for ring in (broad, pilot):
            ring["assignments"] = [intunedata._target("groupAssignmentTarget", "s1" if ring is broad else "s3")]
        pilot["qualityUpdatesPaused"] = level < 60
        configurations = [broad, pilot, firewall] + ([mac] if self.sector.macs else [])
        settings = copy.deepcopy(intunedata.SETTINGS_POLICIES)[: 2 if self.sector.macs else 1]
        for s in settings:
            s["isAssigned"] = s["id"] != "sc-filevault" or level > 55
        android = copy.deepcopy(intunedata.ANDROID_APP_PROTECTION)
        android[0] |= {
            "pinRequired": level > 60,
            "dataBackupBlocked": level > 60,
            "assignments": [intunedata.ALL_USERS],
        }
        return {
            "compliance": compliance,
            "configurations": configurations,
            "settings": settings,
            "ios": intunedata.IOS_APP_PROTECTION if level > 40 else [],
            "android": android if level > 40 else [],
        }

    @cached_property
    def autopilot(self) -> dict:
        """Laptops registered with Windows Autopilot, a few still in their boxes, and who may enrol a device."""
        client = {"name": self.c.name, "staff": self.c.staff, "p2": not self.has("personal_enrolment")}
        found = dd.autopilot(client, self.devices["MANAGED_DEVICES"])
        boxed = int(self.c.chance("boxed") * 6)
        gone = {f"ap-spare-{n}" for n in range(boxed, 4 if self.c.staff > 40 else 2)}
        if self.c.chance("failed setup") > 0.4:
            gone |= {c["id"] for c in found["COMPUTERS"] if c.get("enrollmentState") == "failed"}
        return found | {"COMPUTERS": [c for c in found["COMPUTERS"] if c["id"] not in gone]}

    @cached_property
    def cloud_pcs(self) -> list[dict]:
        held = {uid for uid, plans in self.licences.items() if dd.CLOUD_PC in plans}
        return dd.cloud_pcs([u for u in self.users if u["id"] in held])

    @cached_property
    def intune_roles(self) -> dict:
        """Intune's own admin roles: Harbour IT's service desk everywhere, and at the bigger clients somebody who
        looks after one office's computers."""
        desk = next(u for u in self.users if u["id"] == "msp")
        people = {"ig-helpdesk": [identitydata._person(desk["id"], desk["displayName"], desk["userPrincipalName"])]}
        names = {"ig-helpdesk": "Harbour IT service desk"}
        given = [identitydata._assignment("ia1", "Service desk", ["ig-helpdesk"], [identitydata.ALL_DEVICES])]
        under = {"ir-operator": ["ia1"]}
        if self.c.staff > 40:
            helper, city = self.c.named("carol"), self.c.cities[-1]
            people["ig-branch"] = [identitydata._person(p.uid, p.name, p.address) for p in (self.ann, helper)]
            names |= {"ig-branch": f"{city} device admins", "ig-devices": f"{city} computers"}
            given.append(identitydata._assignment("ia2", f"{city} office", ["ig-branch"], ["ig-devices"]))
            under["ir-custom"] = ["ia2"]
        roles = [identitydata._role("ir-custom", "Office device admin", built_in=False)] if "ir-custom" in under else []
        return {
            "INTUNE_ROLES": identitydata.INTUNE_ROLES[:2] + roles,
            "INTUNE_ASSIGNMENTS": given,
            "INTUNE_ROLE_ASSIGNMENTS": under,
            "GROUP_NAMES": names,
            "GROUP_PEOPLE": people,
        }

    @cached_property
    def software(self) -> dict:
        """What Defender for Endpoint says about the software on its Windows computers."""
        level = self.c.level_at(self.age)
        t = {**self.t, "mfa": (0, level / 100)}
        return demo_weaknesses.weaknesses(t, self.devices["MANAGED_DEVICES"], False, kept=level > 90)

    @cached_property
    def purview(self) -> dict:
        """Data loss rules, sensitivity labels and retention: nothing at first, then tried out, then on."""
        d, level = purviewdata, self.c.level_at(self.age)
        nothing = {command: [] for command in d.ANSWERS} | {"Get-ProtectionAlert": d.ALERT_RULES[:1]}
        if not self.c.p1 or level < 36:
            return nothing
        on, all_in = level > 58, level > 78
        everywhere = {"SharePointLocation": d.ALL, "OneDriveLocation": d.ALL}
        name = ("Card and passport numbers", "Bank and card details", "Personal data")[int(self.c.chance("dlp") * 2.99)]
        policies = [
            d.dlp_policy(
                d.CARDS,
                name,
                "Enable" if on else "TestWithNotifications",
                ExchangeLocation=d.ALL,
                **(everywhere if level > 50 else {}),
                **({"TeamsLocation": d.ALL} if all_in and self.c.p2 else {}),
            )
        ]
        rules = [{**d.DLP_RULES[0], "ParentPolicyName": name}]
        if all_in and self.has_copilot:
            policies.append(d.COPILOT_POLICY)
            rules.append(d.COPILOT_RULE)
        finance = [{"DisplayName": "Finance", "Name": f"finance@{self.c.domain}"}]
        kept = [
            {**d.RETENTION_POLICIES[0], "Name": "Keep email for 7 years", "RestrictiveRetention": self.sector.holds}
        ]
        if on:
            kept.append({**d.RETENTION_POLICIES[1], "Name": "Keep client files", **everywhere})
        alerts = [
            d.ALERT_RULES[0],
            {**d.ALERT_RULES[1], "Disabled": not on, "NotifyUser": [self.ann.address]},
        ]
        return nothing | {
            "Get-DlpCompliancePolicy": policies,
            "Get-DlpComplianceRule": rules,
            "Get-Label": d.LABELS if all_in else d.LABELS[:3] if on else [],
            "Get-LabelPolicy": [
                {**d.LABEL_POLICIES[0], "Settings": d.LABEL_POLICIES[0]["Settings"] if all_in else []},
                {**d.LABEL_POLICIES[1], "ExchangeLocation": finance},
            ][: 2 if all_in else 1 if on else 0],
            "Get-RetentionCompliancePolicy": kept if level > 46 else [],
            "Get-RetentionComplianceRule": d.RETENTION_RULES[: len(kept)] if level > 46 else [],
            "Get-ComplianceTag": d.RETENTION_LABELS if all_in else [],
            "Get-ProtectionAlert": alerts,
        }

    @cached_property
    def detected_apps(self) -> list[dict]:
        if not self.c.p1:
            return []
        n = max(2, sum(d["operatingSystem"] == "Windows" for d in self.devices["MANAGED_DEVICES"]))
        app = trustdata._app
        rows = [
            app("app1", "Google Chrome", "143.0.7499.41", round(n * 0.7), "Google LLC"),
            app("app2", "Google Chrome", "139.0.7258.67", max(1, round(n * 0.1)), "Google LLC"),
            app("app4", "Microsoft 365 Apps for business - en-gb", "16.0.19426.20170", n, "Microsoft Corporation"),
            app("app6", "Harbour IT Remote Support", "24.3.7", n, "Harbour IT"),
            app("app7", "Zoom Workplace", "6.6.0", max(1, n // 3), "Zoom Communications, Inc."),
            app("app8", self.sector.app, "11.4", max(1, n // 2), self.sector.app_maker),
            app("app9", "7-Zip 24.09 (x64)", "24.09", max(1, n // 4), "Igor Pavlov"),
        ]
        if self.c.level < 78:
            rows.append(app("app5", "AnyDesk", "9.0.5", 1 + n // 30, "AnyDesk Software GmbH"))
        if self.c.level < 62:
            rows.append(app("app10", "TeamViewer", "15.58.4", 1 + n // 40, "TeamViewer Germany GmbH"))
        return rows

    @property
    def ai_tools(self) -> int:
        """How many AI tools people use: more each month, and more where nobody keeps an eye on it."""
        most = 5 if self.c.level < 50 else 4 if self.c.level < 62 else 3 if self.c.level < 78 else 2
        return max(1, most - int(self.age // 45))

    # -- Groups, sites and apps --------------------------------------------------------------

    @cached_property
    def sites(self) -> dict:
        """demo_data.py's SharePoint builders, for this client's own sites, folders and shared files."""
        shares = [0.4, 0.24, 0.18, 0.1, 0.08][: len(self.sector.sites)]
        total = sum(shares)
        sites = [
            (
                slug,
                title,
                shares[i] / total,
                max(0, 6 - 2 * i),
                "Site Page Publishing" if slug == "intranet" else "Group",
            )
            for i, (slug, title, _) in enumerate(self.sector.sites)
        ]
        outside = [a for a, _ in self.sector.outside]
        swaps = {
            dd: {
                "OFFICE_SITES": sites,
                "FOLDERS": {slug: folders for slug, _, folders in self.sector.sites if folders},
                "OUTSIDE_GUESTS": (outside * 4)[:4],
                "OFFICE_SHARING": self.shared_files,
                "UNSHARED": set(),
            }
        }
        users = [u for u in self.users if u["userType"] == "Member" and not u["id"].startswith(("x", "u4", "msp"))]
        with dd.Swapped(swaps):
            answers = dd.sharepoint(self.t, users, self.skus, self.now, False, Steady(f"{self.c.name} sites"))
            groups, access = dd.site_people(self.t, users, Steady(f"{self.c.name} access"))
        self._site_owners(groups, access)
        answers |= access
        for slug, *_ in self.sector.sites:
            drive = "drv-fin" if slug == "finance" else f"drv-{slug}"
            answers["DELTA"].setdefault(drive, [{"id": f"root-{drive}", "root": {}, "folder": {}}])
        if not self.has("anyone_view"):  # the photo shared from the IT lead's OneDrive
            answers["DELTA"]["drv-ann"] = [
                {k: v for k, v in i.items() if k != "shared"} for i in answers["DELTA"]["drv-ann"]
            ]
            answers["PERMISSIONS"]["it-holiday"] = []
        answers["DELTA_CHANGES"] = self._changes(answers["DELTA"])
        for u in answers["SITE_USAGE"]:
            u["anonymousLinkCount"] = u["anonymousLinkCount"] if self.has("sharing_anyone") else 0
        answers["ONEDRIVE_USAGE"] = [
            sharepoint_data._drive(
                p.address,
                int(self._drive_size(p) * GB * (1 - min(self.age, p.joined) * 0.0006)),
                activity=min(self.last_seen(p) + 1, 28),
            )
            | {"siteUrl": f"https://{self.c.tenant}-my.sharepoint.com/personal/{re.sub('[@.]', '_', p.address)}"}
            for p in self.staff
            if p.uid in self.licences and p.uid != "u2"
        ]
        answers["ONEDRIVE_USAGE"] += [  # leavers', which stay for a while after the account goes
            sharepoint_data._drive(u["mail"], int((2 + n) * 3.7 * GB), activity=28)
            | {"siteUrl": f"https://{self.c.tenant}-my.sharepoint.com/personal/{re.sub('[@.]', '_', u['mail'])}"}
            for n, u in enumerate(self.deleted_users)
            if u["assignedLicenses"]
        ]
        answers = dd.one_onedrive(answers, self.usage["kw"]["active"], self.ann.address)
        return {"groups": groups, "answers": answers}

    def _drive_size(self, p: Person) -> float:
        """How much someone keeps in OneDrive, in GB: usually a few, and now and then nearly all of the 1 TB."""
        chance = self.c.chance("drive", p.uid)
        if (
            p.uid == "u1" and chance < 0.2
        ):  # the one drive with its folders read, so the storage report says what fills it
            return 890
        return 940 + (chance - 0.996) * 15_000 if chance > 0.996 else 0.4 + 90 * chance**3

    def _site_owners(self, groups: dict, access: dict) -> None:
        """Second owners where the client has them, and the guest given full control taken out again."""
        ann = next(m for owners in groups["OWNERS"].values() for m in owners if m["id"] == "u1")
        if not self.has("ownerless_site") and "g-marketing" in groups["OWNERS"]:
            groups["OWNERS"]["g-marketing"] = [ann]
        if not self.has("single_owner"):
            spare = next((p for p in self.staff if p.head and p.uid != "u1"), None) or self.c.named("carol")
            second = {**ann, "id": spare.uid, "displayName": spare.name, "userPrincipalName": spare.address}
            second["mail"] = spare.address
            for gid, owners in groups["OWNERS"].items():
                if len(owners) < 2:
                    groups["OWNERS"][gid] = owners + [second if owners[0]["id"] != spare.uid else ann]
            intranet = access["USER_INFO"].get("site-intranet")
            row = next((r for r in intranet or [] if r["fields"]["IsSiteAdmin"]), None)
            if row:
                more = copy.deepcopy(row)
                more["id"] = "77"
                more["fields"] |= {
                    "Title": spare.name,
                    "EMail": spare.address,
                    "UserName": spare.address,
                    "Name": f"i:0#.f|membership|{spare.address}",
                }
                intranet.append(more)
        rest = access["SP_REST"].get(f"{self.c.host}/sites/finance")
        if rest and not self.has("guest_full_control"):
            owners = rest["/web/sitegroups"][0]
            owners["Users"] = [u for u in owners["Users"] if "#ext#" not in u["LoginName"]]
        if rest and self.c.chance("hidden group") > 0.35:  # the payroll group's members, for all to see
            for group in rest["/web/sitegroups"]:
                group["OnlyAllowMembersViewMembership"] = False

    @cached_property
    def shared_files(self) -> list[tuple]:
        """What's shared from the sites on this day, in ``demo_data.OFFICE_SHARING``'s shape."""
        sites = {slug: (title, folders) for slug, title, folders in self.sector.sites}
        first = next(iter(sites))
        folders = sites[first][1]
        a, b, c = ([x for x, _ in self.sector.outside] * 3)[:3]
        day = lambda what, most: 40 + self._n("shared", what, most)  # noqa: E731
        rows = [
            (first, f"{folders[0]}/Handover", True, "ann", day("a", 300), [("direct", "read", [(a, "Guest")], None)]),
            (first, f"{folders[1]}/Summary 2026.pdf", False, "carol", day("b", 200), [("link", "view", [b], 12)]),
            (first, folders[2], True, "ann", day("c", 400), [("direct", "read", ["carol", "erin"], None)]),
            ("finance", "Budget 2027.xlsx", False, "carl", 20, [("org", "view")]),
            ("finance", "Board pack", True, "ann", 200, [("direct", "read", ["dan"], None)]),
            ("finance", "Supplier contracts/Framework agreement.pdf", False, "carol", 100, [("link", "view", [c], -5)]),
            ("intranet", "Policies/Staff handbook.pdf", False, "ann", 260, [("org", "view")]),
        ]
        if self.has("payroll_open"):  # to the whole organisation, so Copilot could find it for anybody
            rows.append(
                (
                    "finance",
                    "Payroll/Payroll summary.xlsx",
                    False,
                    "ann",
                    75,
                    [("direct", "read", [dd.EVERYONE_HERE], None)],
                )
            )
        if self.has("outside_edit"):
            rows.append((first, f"{folders[1]}/Working draft.xlsx", False, "eve", 48, [("link", "edit", [b], None)]))
        if self.has("anyone_view"):
            rows.append(("marketing", "Brand assets", True, "eve", 400, [("anyone", "view", None)]))
        if self.has("anyone_edit"):
            rows.append(("marketing", "Event photos", True, "mallory", day("e", 200), [("anyone", "edit", None)]))
            if self.c.level < 40:
                rows.append((first, f"{folders[2]}/Upload here", True, "dan", 72, [("anyone", "edit", None)]))
        here = {slug for slug, *_ in self.sector.sites}
        return [r if r[0] in here else (first, *r[1:]) for r in rows if r[4] >= self.age]

    def _changes(self, delta: dict) -> dict:
        """What Microsoft lists as changed since the last scan: everything shared now, and what no longer is."""
        now = {i["id"]: i for items in delta.values() for i in items}
        out = {drive: [i for i in items if "root" not in i] for drive, items in delta.items()}
        for (drive, iid), item in self.c.__dict__.setdefault("_shared", {}).items():
            if iid not in now:
                out.setdefault(drive, []).append({k: v for k, v in item.items() if k != "shared"})
        for drive, items in delta.items():
            for i in items:
                if "shared" in i:
                    self.c.__dict__["_shared"][(drive, i["id"])] = i
        return out

    @cached_property
    def groups(self) -> dict:
        """Teams, and the security groups licences and policies go by."""
        make, site = groupdata._group, self.sites["groups"]
        user = lambda p: groupdata._user(p.uid, p.name, p.address, enabled=p.uid != "u2")  # noqa: E731
        member = lambda p: {**user(p), "mail": p.address}  # noqa: E731
        staff = [p for p in self.staff if p.uid != "u2"]
        plan = PLANS[MIXES[self.c.plan][0]][0]
        groups = [
            make(
                "s1",
                "All staff",
                unified=False,
                mail=False,
                security=True,
                groupTypes=["DynamicMembership"] if self.c.p1 else [],
                membershipRule='(user.userType -eq "Member")' if self.c.p1 else None,
                membershipRuleProcessingState="On" if self.c.p1 else None,
                assignedLicenses=[{"skuId": plan, "disabledPlans": []}] if self.c.level > 55 else [],
            ),
            make(
                "s2", "VPN users", unified=False, mail=False, security=True, onPremisesSyncEnabled=self.c.hybrid or None
            ),
            make("s3", "IT pilot group", unified=False, mail=False, security=True),
        ]
        moving = self.c.p1 and self.c.chance("memberOf") < 0.35
        if moving:
            groups.append(deadlinesdata.member_of_group("s5", "Everyone who sees clients"))
        owners, members = (
            {},
            {
                **({"s5": [member(p) for p in staff if p.head]} if moving else {}),
                "s1": [member(p) for p in staff],
                "s2": [member(p) for p in staff if self.c.chance("vpn", p.uid) < 0.3]
                + [{"@odata.type": "#microsoft.graph.group", "id": "s3"}],
                "s3": [member(p) for p in staff if p.head][:4],
            },
        )
        for n, team in enumerate(self.sector.teams):
            gid = f"g{n + 1}"
            created = 700 - 130 * n
            if created < self.age:
                continue
            picked = sorted(staff, key=lambda p, g=gid: self.c.chance("team", g, p.uid))[: 4 + n * 2]
            heads = [p for p in staff if p.head]
            groups.append(
                make(
                    gid,
                    team,
                    team=True,
                    visibility="Public" if n == 2 and self.c.level < 70 else "Private",
                    created=iso(created),
                    mail=True,
                    expirationDateTime=None if self.has("group_expiry") else iso(-(20 + 60 * n)),
                )
                | {"mail": f"{team.lower().replace(' ', '-').replace('&', 'and')}@{self.c.domain}"}
            )
            owners[gid] = [user(heads[n % len(heads)]), user(self.ann)]
            if n == 1 and self.has("ownerless_team"):
                owners[gid] = [user(self.bob)] if any(p.uid == "u2" for p in self.staff) else []
            members[gid] = [member(p) for p in picked]
            if n in (0, 1) and self.guests:
                guest = self.guests[n % len(self.guests)]
                members[gid].append(groupdata._guest(guest["id"], guest["mail"]))
        settings = copy.deepcopy(groupdata.GROUP_SETTINGS)
        settings[0]["values"][4]["value"] = f"{self.c.host}/sites/intranet"
        return {
            "GROUPS": groups + [{**g, "createdDateTime": iso(650)} for g in site["GROUPS"]],
            "OWNERS": owners | site["OWNERS"],
            "MEMBERS": members | site["MEMBERS"],
            "GROUP_SETTINGS": [] if self.has("group_creation") else settings,
            "LIFECYCLE_POLICIES": []
            if self.has("group_expiry")
            else [{**groupdata.LIFECYCLE_POLICIES[0], "alternateNotificationEmails": self.ann.address}],
        }

    @cached_property
    def teams(self) -> dict:
        channel, app = teamsdata._channel, teamsdata._app
        channels, members, apps, activity = {}, {}, {}, []
        for g in self.groups["GROUPS"]:
            if "Team" not in g["resourceProvisioningOptions"]:
                continue
            gid, name = g["id"], g["displayName"]
            channels[gid] = [channel(f"c-{gid}", "General"), channel(f"c-{gid}-2", "Planning")]
            if gid == "g1":
                channels[gid][1]["email"] = "planning@emea.teams.example"
                channels[gid].append(channel(f"c-{gid}-3", "Office move 2024") | {"isArchived": True})
            apps[gid] = [app("Planner", "store")]
            if gid == "g1":
                channels[gid].append(channel("c-private", "Managers", "private"))
                heads = [p for p in self.staff if p.head][:3]
                members["c-private"] = [teamsdata._member(p.name, p.address, ["owner"]) for p in heads]
                apps[gid].append(app(self.sector.app, "organization"))
            if gid == "g2" and self.guests:
                channels[gid].append(channel("c-shared", "Working with partners", "shared", iso(200)))
                guest = self.guests[0]
                members["c-shared"] = [
                    teamsdata._member(self.ann.name, self.ann.address, ["owner"]),
                    teamsdata._member(guest["displayName"], guest["mail"], tenant=teamsdata.PARTNER),
                ]
            n = self._n("team", gid, 9)
            quiet = gid == "g3"
            activity.append(
                teamsdata._activity(
                    gid,
                    name,
                    None if quiet else teamsdata._ago(2 + n),
                    0 if quiet else 3 + n,
                    30 + n * 9,
                    channels=0 if quiet else 1 if gid == "g1" else 2,
                    guests=1 if gid == "g2" and self.guests else 0,
                )
            )
        return {
            "channels": channels,
            "members": members,
            "apps": apps,
            "activity": activity,
            "groups": dd.groups_activity(self.groups["GROUPS"]),
            # Guests may delete channels in the team that works with partners, and the last project is put away.
            "team_settings": {"g2": teamsdata.settings(guests=True), "g4": teamsdata.settings(archived=True)},
        }

    @cached_property
    def backup_product(self) -> tuple[str, str, str, int]:
        """The client's backup product: its name, who makes it, whether it's on, and days since it signed in."""
        barracuda, avepoint = ((name, maker) for name, (_, maker) in demo_backups.APPS.items())
        if self.c.base == "fabrikam":
            return *barracuda, "on", 0
        if self.c.has("risky_app", 0):
            return "BackupRight 365", "BackupRight Ltd", "on", 1
        pick = self.c.chance("backup product")
        if pick < 0.15:
            return "", "", "", 0
        if pick < 0.25:
            return *barracuda, "off", 140
        return *(barracuda if pick < 0.7 else avepoint), "on", 38 if 0.4 < pick < 0.5 else 0

    @cached_property
    def apps(self) -> dict:
        """Third-party apps the client signs in to, what they may read, and its own registrations."""

        def secret(app, days, until):
            """What Microsoft lists for a secret added to an app inside the client."""
            return {
                "keyId": app_id(f"{app} {self.c.name} {days}"),
                "displayName": None,
                "startDateTime": iso(days),
                "endDateTime": iso(-until),
            }

        def principal(sid, name, publisher, verified):
            row = {
                "id": sid,
                "appId": app_id(name),
                "displayName": name,
                "appOwnerOrganizationId": f"org-{sid}",
                "publisherName": publisher,
                "servicePrincipalType": "Application",
                "accountEnabled": True,
            }
            return row | ({"verifiedPublisher": {"displayName": publisher}} if verified else {})

        def role(sid, permission, days):
            return {
                "id": f"ara-{sid}",
                "resourceId": "sp-graph",
                "resourceDisplayName": "Microsoft Graph",
                "appRoleId": graphdata._role_id(permission) if permission != "Mail.Read" else "r-mailread",
                "createdDateTime": iso(days),
            }

        def grant(sid, scope, who=None):
            kind = {"consentType": "Principal", "principalId": who} if who else {"consentType": "AllPrincipals"}
            return {"id": f"grant-{sid}-{who}", "clientId": sid, "resourceId": "sp-graph", "scope": scope, **kind}

        def own_id(name):
            """An app registered in the client: its ID is found nowhere else."""
            return app_id(f"{self.c.name} {name}")

        activity = graphdata._activity
        principals = [
            graphdata.SERVICE_PRINCIPALS[0],
            principal("sp-zoom", "Zoom", "Zoom Video Communications", True),
            principal("sp-main", self.sector.app, self.sector.app_maker, True),
            principal("sp-sign", "SignRight", "SignRight Ltd", True),
            principal("sp-expense", "Expense Pal", "Expense Pal", self.c.level > 60),
        ]
        roles = {"sp-main": [role("sp-main", "User.Read.All", 400)]}
        grants = [
            grant("sp-zoom", "openid User.Read"),
            grant("sp-sign", "openid User.Read"),
            grant("sp-expense", "openid User.Read", "u1"),
        ]
        used = [
            activity(app_id("Zoom"), delegatedClient=2),
            activity(app_id(self.sector.app), delegatedClient=0, applicationAuthenticationClient=0),
            activity(app_id("Expense Pal"), delegatedClient=9 if self.c.level > 60 else 210),
            activity("00000003-0000-0000-c000-000000000000", delegatedResource=0, applicationAuthenticationResource=0),
        ]
        if not self.has("forgotten_app"):  # otherwise its secret still works and nobody uses it
            used.append(activity(own_id("reg-1"), applicationAuthenticationClient=1))
        if self.has("risky_app"):
            principals.append(principal("sp-mail", "Mail Sync Pro", "Unknown publisher", False))
            roles["sp-mail"] = [role("sp-mail", "Mail.Read", 500)]
            grants.append(grant("sp-mail", "Mail.Read offline_access", "u1"))
            used.append(activity(app_id("Mail Sync Pro"), applicationAuthenticationClient=200))
        if self.c.level < 84:
            principals.append(principal("sp-survey", "Survey Tool", "Survey Tool", False))
        # Most clients have a backup product. At one it stopped signing in weeks ago, some had theirs switched off or
        # never had one, and one kind isn't among those Office Sentry recognises.
        backup, maker, state, days = self.backup_product
        if backup:
            known = demo_backups.APPS.get(backup, ("",))[0]
            sp = principal("sp-backup", backup, maker, True)
            principals.append(sp | {"appId": known or app_id(backup), "accountEnabled": state != "off"})
            roles["sp-backup"] = [role("sp-backup", "User.Read.All" if known else "Mail.Read", 600)]
            used.append(activity(known or app_id(backup), applicationAuthenticationClient=days))
        registrations = [
            {
                "id": "reg1",
                "appId": own_id("reg-1"),
                "displayName": "Website contact form",
                "createdDateTime": iso(800),
                "passwordCredentials": [{"displayName": "secret", "endDateTime": iso(-300)}],
                "keyCredentials": [],
            }
        ]
        if self.c.hybrid and self.c.level > 65:  # the sync server signs in as an app, as Microsoft now asks
            server = {"id": "reg3", "appId": own_id("reg-3"), "displayName": "ConnectSyncProvisioning_SYNC01_5f2c"}
            key = {"displayName": "CN=Entra Connect", "endDateTime": iso(-80)}
            registrations.append(
                server | {"createdDateTime": iso(140), "passwordCredentials": [], "keyCredentials": [key]}
            )
        if self.has("expired_secret"):
            registrations.append(
                {
                    "id": "reg2",
                    "appId": own_id("reg-2"),
                    "displayName": "Old CRM connector",
                    "createdDateTime": iso(1300),
                    "passwordCredentials": [{"displayName": "secret", "endDateTime": iso(210)}],
                    "keyCredentials": [],
                }
            )
        for app in registrations:
            wide = app["id"] == "reg2"
            app["signInAudience"] = "AzureADMultipleOrgs" if wide else "AzureADMyOrg"
        out = {
            "SERVICE_PRINCIPALS": principals,
            "APP_ROLE_ASSIGNMENTS": roles,
            "DELEGATED_GRANTS": grants,
            "APPLICATIONS": registrations,
            "APP_SIGN_INS": used,
        }
        if self.has_copilot:
            out["SERVICE_PRINCIPALS"] = principals + agentdata.SERVICE_PRINCIPALS
        # The line-of-business app's setup guide has a secret added at the client; SignRight signs people in with a
        # certificate, which Microsoft lists twice; and someone added one to Mail Sync Pro lately.
        added = {"sp-main": {"passwordCredentials": [secret("main", 400, 330)]}}
        if self.c.level > 60:
            signing = secret("sign", 200, 895)
            added["sp-sign"] = {"keyCredentials": [signing | {"usage": u} for u in ("Sign", "Verify")]}
        if self.has("risky_app"):
            added["sp-mail"] = {"passwordCredentials": [secret("mail", 500, -135), secret("mail", 6, 724)]}
        listed = {"passwordCredentials": [], "keyCredentials": []}
        out["SERVICE_PRINCIPALS"] = [sp | listed | added.get(sp["id"], {}) for sp in out["SERVICE_PRINCIPALS"]]
        return out

    @cached_property
    def agents(self) -> list[dict]:
        """AI agents, at the clients that use Copilot."""
        if not self.has_copilot:
            return []
        made = {"ag-mail": 120, "ag-flagged": 60, "ag-off": 300, "ag-new": 5}
        keep = {"ag-mail", "ag-off", "ag-new"} if self.c.level > 50 else set(made)
        return [a for a in agentdata.AGENTS if a["id"] in keep and made[a["id"]] >= self.age]

    # -- Security, service health and usage --------------------------------------------------

    @cached_property
    def secure_scores(self) -> list[dict]:
        """Microsoft's daily Secure Score for the last 100 days, and which recommendations count towards it."""
        enrolled = [
            datetime.fromisoformat(d["enrolledDateTime"].replace("Z", "+00:00"))
            for d in self.devices["MANAGED_DEVICES"]
            if d["operatingSystem"] in ("Windows", "macOS")
        ]
        opened, closed = self.c.open.get("legacy_auth", (0, 0))
        added = 4 + round(self.c.chance("score added") * 20) if self.c.chance("score controls") < 0.3 else 0
        return demo_score.daily(
            self.c.base,
            self.now - timedelta(days=self.age),
            100,
            lambda back: self.c.level_at(self.age + back),
            enrolled,
            added=max(round(added - self.age), 0),
            legacy=(max(round(opened - self.age), 0), max(round(closed - self.age), 0)),
        )

    @cached_property
    def security(self) -> dict:
        """Defender alerts for this client, and Microsoft's service health and message centre, which every
        client shares."""
        alerts, incidents = [], []
        for n, (title, severity, source, opened, closed, who) in enumerate(self.incidents):
            if opened < self.age or closed > self.age + 40:
                continue
            done = closed >= max(self.age, 1)
            p = self.c.named(who)
            extra = {
                "incidentId": f"{n + 300}",
                "evidence": [securitydata._user(p.address), *self._behind(title, bool(done))],
                "assignedTo": f"helpdesk@{MSP_DOMAIN}" if done or opened - self.age > 1 else None,
            }
            if done:
                extra |= {
                    "classification": "truePositive",
                    "determination": "phishing",
                    "lastUpdateDateTime": iso(closed),
                    "resolvedDateTime": iso(closed),
                }
            status = "resolved" if done else "inProgress" if extra["assignedTo"] else "new"
            alerts.append(securitydata._alert(f"al{n}", title, severity, status, source, iso(opened), **extra))
            state = "resolved" if done else "active"
            changed = {"lastUpdateDateTime": iso(closed)} if done else {}
            incidents.append(
                securitydata._incident(f"{n + 300}", f"{title} ({p.name})", severity, state, iso(opened), **changed)
            )
        return {
            "alerts": alerts,
            "incidents": incidents,
            "issues": _issues(self.age),
            "messages": _messages(self.age),
        }

    def _behind(self, title: str, done: bool) -> list[dict]:
        """What Defender blames for an alert: the same few links and files turn up at several clients."""
        one = int(self.c.chance(f"behind {title}") * 3)
        if "URL" in title or "link" in title:
            site = ("pay-secure.example", "parcel-notice.example", "shared-invoice.example")[one]
            found = [securitydata.item("url", done="blocked" if done else "pendingApproval", url=f"https://{site}/x")]
            if "clicked" in title:
                address = f"198.51.100.{23 + one}"
                found.append(securitydata.item("ip", "unknown", ipAddress=address, roles=["attacker"]))
            return found
        digest = (securitydata.HASH, *(sha256(f"demo {n}".encode()).hexdigest() for n in (1, 2)))[one]
        return [securitydata.file("setup.exe", digest, "malicious", "remediated" if done else "active")]

    @cached_property
    def incidents(self) -> list[tuple]:
        """(title, severity, source, opened and closed days ago, who): closed is 0 while it's still open."""
        office, endpoint = "microsoftDefenderForOffice365", "microsoftDefenderForEndpoint"
        rows = []
        if self.c.chance("alert") < 0.7:
            rows.append(("User clicked a malicious link", "high", office, 21, 19, "dan"))
        if self.c.chance("malware") < 0.4:
            rows.append(("Malware was blocked on a computer", "medium", endpoint, 34, 33, "erin"))
        if "alert_high" in self.c.open:
            opened, closed = self.c.open["alert_high"]
            rows.append(
                (
                    "Email messages containing malicious URL removed after delivery",
                    "high",
                    office,
                    opened,
                    closed,
                    "eve",
                )
            )
        if "alert_medium" in self.c.open:
            opened, closed = self.c.open["alert_medium"]
            rows.append(("Suspicious PowerShell command line", "medium", endpoint, opened, closed, "carl"))
        return rows

    @cached_property
    def risky_users(self) -> list[dict]:
        if not self.c.p2:
            return []
        eve, dan, erin = (self.c.named(w) for w in ("eve", "dan", "erin"))
        risky = graphdata._risky_user
        rows = [(30, risky(dan.uid, dan.address, "none", "remediated", "userPerformedSecuredPasswordReset", days=30))]
        if "risky_user" in self.c.open:
            rows.append((3, risky(eve.uid, eve.address, "high", "atRisk", days=3)))
            rows.append((6, risky(erin.uid, erin.address, "medium", "atRisk", days=6)))
        return [row for days, row in rows if days >= self.age]

    @cached_property
    def risk_detections(self) -> list[dict]:
        """Why those people are, or were, at risk, and the odd sign-in that turned out to be them on holiday."""
        if not self.c.p2:
            return []
        reset, dismissed = "userPerformedSecuredPasswordReset", "adminDismissedAllRiskForUser"
        rows = [
            ("dan", "passwordSpray", "high", "remediated", 30, "Lagos", "NG", reset),
            ("carl", "unfamiliarFeatures", "low", "dismissed", 47, "Lisbon", "PT", dismissed),
            ("carol", "newCountry", "low", "dismissed", 71, "Malaga", "ES", dismissed),
        ]
        if "risky_user" in self.c.open:
            rows += [
                ("eve", "leakedCredentials", "high", "atRisk", 3, "", "", "none"),
                ("eve", "anonymizedIPAddress", "medium", "atRisk", 3, "Amsterdam", "NL", "none"),
                ("erin", "unlikelyTravel", "medium", "atRisk", 6, "Warsaw", "PL", "none"),
            ]
        out = []
        for n, (who, kind, level, state, days, city, country, detail) in enumerate(rows):
            if n and state != "atRisk" and self.c.chance("detection", n) < 0.45:  # not everyone goes on holiday
                continue
            p = self.c.named(who)
            row = identitydata._detection(
                f"rd{n}", p.uid, p.address, kind, level, state, days, city, country, detail, f"198.51.100.{20 + n}"
            )
            out.append((days, row | {"userDisplayName": p.name}))
        return [row for days, row in out if days >= self.age]

    @cached_property
    def access_reviews(self) -> dict:
        """Entra ID's access reviews: admin roles every quarter, and guests every month where somebody set it up."""
        if not self.c.p2:
            return {"reviews": [], "rounds": {}, "decisions": {}}
        admins, guests = identitydata.ACCESS_REVIEWS
        by = {"id": "u1", "displayName": self.ann.name, "userPrincipalName": self.ann.address}

        def decided(**counts):
            rows = identitydata.decided(**counts)
            return [r if r["decision"] == "NotReviewed" else {**r, "reviewedBy": by} for r in rows]

        people = len({a["principalId"] for a in self.role_assignments})
        reviews, rounds, decisions = [admins], {"ar-admins": []}, {}
        for n, start in enumerate(range(9, min(self.c.since, 390), 91)):
            open_now, late = n == 0, n == 2
            rounds["ar-admins"].append(
                identitydata.ran(f"ra{n}", start, start - 14, "InProgress" if open_now else "Applied")
            )
            left = people if open_now else 1 if late else 0
            counts = {"Approve": people - left - (n == 1), "Deny": int(n == 1), "NotReviewed": left}
            decisions[f"ra{n}"] = decided(**{k: v for k, v in counts.items() if v > 0})
        if not self.has("guest_reviews"):
            reviews.append(guests)
            rounds["ar-guests"] = []
            for n, start in enumerate(range(24, 200, 30)):
                rounds["ar-guests"].append(identitydata.ran(f"rg{n}", start, start - 14))
                decisions[f"rg{n}"] = decided(Approve=max(1, len(self.guests) - n % 2), Deny=n % 2)
        rounds = {k: [r for r in v if r["startDateTime"] <= iso(self.age)] for k, v in rounds.items()}
        return {"reviews": reviews, "rounds": rounds, "decisions": decisions}

    @cached_property
    def phishing(self) -> dict:
        """A phishing simulation every quarter: fewer people fall for each and more report it, a couple keep falling
        for them, and some of the training is still to do. Each person does the same whatever day it's read on."""
        out: dict = {"SIMULATIONS": [], "RESULTS": {}, "REPEAT": [], "TRAINING": []}
        if not self.c.simulates:
            return out
        staff = [p for p in self.staff if p.uid in self.licences and p.uid != "u2"]
        careless = sorted((p.uid for p in staff if p.joined > 300), key=lambda u: self.c.chance("careless", u))[:2]
        tidy = self.c.level > 90
        who = {p.uid: phishingdata.who(p.uid, p.address, p.name) for p in staff}
        planned = [  # id, name, technique, days ago, share who fall for it and who report it, the training given after
            ("sim-1", "Missed parcel delivery", "credentialHarvesting", 296, 0.24, 0.15, "Spotting phishing emails"),
            ("sim-2", "Invoice attached", "attachmentMalware", 204, 0.17, 0.27, "Unsafe attachments"),
            ("sim-3", "Shared document from HR", "linkInAttachment", 113, 0.11, 0.42, "Links in documents"),
            ("sim-4", "Your password expires today", "credentialHarvesting", 24, 0.05, 0.58, "Fake sign-in pages"),
        ]
        given: dict[str, list] = {uid: [] for uid in who}
        for sim, name, technique, ago, falls, reports, course in planned:
            if not self.age <= ago < self.c.since:
                continue
            out["SIMULATIONS"].append(phishingdata.simulation(sim, name, ago, technique=technique))
            out["RESULTS"][sim] = []
            for p in staff:
                if p.joined <= ago:
                    continue
                roll = self.c.chance(sim, p.uid)
                fell = (p.uid in careless and not (tidy and ago < 100)) or roll < falls
                told = not fell and self.c.chance(sim, "report", p.uid) < reports
                out["RESULTS"][sim].append(
                    phishingdata.result(
                        who[p.uid],
                        clicked=fell or roll < falls * 1.5,
                        fell=ago - 1 if fell else None,
                        reported=ago if told else None,
                        assigned=int(fell),
                    )
                )
                if fell:
                    slow = not tidy and (ago < 30 or (p.uid == careless[0] and ago < 200))
                    status = ("assigned" if ago < 30 else "overdue") if slow else "completed"
                    given[p.uid].append((course, status, ago - 1, None if slow else max(1, ago - 9)))
        out["TRAINING"] = [phishingdata.training(who[uid], *rows) for uid, rows in given.items() if rows]
        out["REPEAT"] = [
            {"repeatOffenceCount": len(rows), "attackSimulationUser": who[uid]}
            for uid, rows in given.items()
            if len(rows) > 1
        ]
        return out

    @cached_property
    def usage(self) -> dict:
        """Who uses what, from Microsoft's usage reports."""
        active, apps, mail_apps, mail, teams, activations = [], [], [], [], [], []
        on, onedrive, sharepoint = [], [], []
        copilot, by_date = [], {}
        for p in self.staff:
            plans = self.licences.get(p.uid)
            if not plans or p.uid == "u2":
                continue
            n = self._n("use", p.uid, 100)
            quiet = p.uid in self.quiet
            products = [sku_name(x).upper() for x in plans]
            seen = None if quiet else self.last_seen(p)
            mail_only = not quiet and p.desk and n % 13 == 4  # a full plan used for email alone: right-sizing finds it
            web_only = not quiet and p.desk and n % 11 == 6
            active.append(
                usagedata.active_user(
                    p.address,
                    products,
                    name=p.name,
                    exchange=seen,
                    teams=None if mail_only else seen,
                    onedrive=None if quiet or mail_only else (1, 3, 9, None)[n % 4],
                    sharepoint=None if quiet or mail_only else (2, 7, 20, None)[n // 4 % 4],
                )
            )
            mac = self.sector.macs and self._n("pc", p.uid, 1000) < self.sector.macs * 1000
            desk = ("Mac",) if mac else ("Windows",)
            if quiet:
                apps.append(usagedata.app_user(p.address))
                mail.append({**usagedata.email_user(p.address), "displayName": p.name})
                teams.append(usagedata.teams_user(p.address))
                on.append(usagedata.teams_device_user(p.address))
                onedrive.append(usagedata.files_user(p.address))
                sharepoint.append(usagedata.files_user(p.address, pages=0))
                continue
            if mail_only or web_only or not p.desk:
                word = () if mail_only else ("Web",)
                apps.append(usagedata.app_user(p.address, seen, outlook=("Web", "Mobile"), word=word, teams=word))
            else:
                both = (*desk, "Mobile")
                apps.append(usagedata.app_user(p.address, seen, outlook=both, word=desk, excel=desk, teams=both))
            used = {"outlookForWeb": ["Undetermined"]} if n % 3 == 0 or not p.desk else {}
            if p.desk and not mail_only:
                old = n % 19 == 4 and self.c.level_at(self.age) < 80
                used["outlookForMac" if mac else "outlookForWindows"] = ["Outlook 2016" if old else "Outlook M365"]
            if n % 2 == 0:
                used["outlookForMobile"] = ["Undetermined"]
            if n % 23 == 11 and self.c.level_at(self.age) < 82:
                used |= {"otherForMobile": ["Undetermined"], "imap4App": ["Undetermined"]}
            mail_apps.append(usagedata.mail_app_user(p.address, **(used or {"outlookForWeb": ["Undetermined"]})))
            mail.append({**usagedata.email_user(p.address, 10 + n * 2, 90 + n * 7, 80 + n * 6), "displayName": p.name})
            did = usagedata.did(n, n, not mail_only, not mail_only, not mail_only)
            teams.append(usagedata.teams_user(p.address, *(() if mail_only else (n, n * 3, 1, n // 6)), **did[0]))
            on.append(usagedata.teams_device_user(p.address, *did[1]))
            onedrive.append(usagedata.files_user(p.address, *did[2]))
            sharepoint.append(usagedata.files_user(p.address, *did[3], pages=0 if mail_only else n))
            if p.desk and not mail_only and not web_only:
                row = copy.deepcopy(usagedata.ACTIVATIONS[0])
                row |= {"userPrincipalName": p.address, "displayName": p.name}
                row["userActivationCounts"][0] |= {"windows": 0 if mac else 1, "mac": 1 if mac else 0, "ios": n % 2}
                activations.append(row)
            if COPILOTS & set(plans):
                idle = n % 5 == 0
                copilot.append(
                    usagedata.copilot_user(p.address, 61)
                    if idle
                    else usagedata.copilot_user(
                        p.address, 1, chat=1, teams=1 + n % 5, word=2 + n % 9, outlook=3 + n % 7
                    )
                )
                if not idle:
                    for back in range(7):
                        by_date.setdefault(back, []).append(usagedata.copilot_by_date(p.address, 2 + (n + back) % 14))
        enabled = len(copilot)
        kw = {"active": active, "apps": apps, "mail_apps": mail_apps}
        if copilot:
            trend = [round(enabled * min(0.85, 0.35 + d / 150)) if (d % 7) < 5 else enabled // 6 for d in range(85)]
            kw |= {"copilot": copilot, "trend": usagedata.copilot_trend(trend, enabled), "by_date": by_date}
        did = {
            "TEAMS_ON": on,
            "ONEDRIVE": onedrive,
            "SHAREPOINT": sharepoint,
            "DAY_COUNTS": usagedata.by_day(len(mail_apps)),
        }
        return {"kw": kw, "EMAIL": mail, "TEAMS": teams, "ACTIVATIONS": activations, **did}

    # -- Activity ----------------------------------------------------------------------------

    @cached_property
    def old_sign_ins(self) -> bool:
        """Whether something still signs in to the IT lead's account the old way: where old sign-ins aren't blocked,
        and at a few clients where that account was left out of the policy so it would go on working."""
        return self.c.level < 70 and (not self.c.p1 or self.has("legacy_auth") or self.left_out)

    @cached_property
    def left_out(self) -> bool:
        return self.c.base == "northwindtraders" or self.c.chance("left out") < 0.2

    def sign_ins(self, days: int) -> list[dict]:
        """``days`` days of sign-ins up to now: office hours, a few from abroad, and people guessing passwords."""
        rng = random.Random(f"{self.c.name} sign-ins")  # noqa: S311
        apps = ("Microsoft Teams", "Office 365 Exchange Online", "Office 365 SharePoint Online", "Microsoft Office")
        rows = []
        midnight = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        people = [p for p in self.c.people if p.uid != "u2"]
        quiet = World(self.c, 0).quiet

        def add(when, address, uid, code=0, **extra):
            if when < self.now - timedelta(minutes=20):
                row = graphdata._signin(len(rows), when.strftime("%Y-%m-%dT%H:%M:%SZ"), address, uid, code, **extra)
                rows.append(row | {"id": f"{self.c.base}-{len(rows)}", "autonomousSystemNumber": _network(row)})

        for back in range(days, -1, -1):
            day = midnight - timedelta(days=back)
            weekend = day.weekday() >= 5
            for i, p in enumerate(people):
                if not p.left < back <= p.joined or p.uid in quiet or rng.random() > (0.08 if weekend else 0.7):
                    continue
                for _ in range(rng.choice((1, 1, 2))):
                    abroad = rng.random() < 0.012
                    country = rng.choice(("FR", "IE", "ES")) if abroad else "GB"
                    city = {"FR": "Paris", "IE": "Dublin", "ES": "Madrid"}.get(country)
                    mfa = bool(self.c.p1 and not self.c.has("no_mfa_policy", back)) or rng.random() < 0.3
                    add(
                        day + timedelta(hours=rng.randint(7, 17), minutes=rng.randint(0, 59)),
                        p.address,
                        p.uid,
                        rng.choices((0, 50074, 50126, 50140), (88, 6, 4, 2))[0],
                        app=rng.choice(apps),
                        ip=f"198.51.100.{60 + i % 50}" if abroad else f"203.0.113.{10 + i % 40}",
                        country=country,
                        city=city or self.c.cities[i % len(self.c.cities)],
                        mfa=mfa,
                    )
            if back % 5 == 2:  # one address trying a few accounts at night
                for n, p in enumerate(rng.sample(people, min(5, len(people)))):
                    code = 50053 if n == 4 else 50126
                    at = day + timedelta(hours=2, minutes=n)
                    add(at, p.address, p.uid, code, ip="192.0.2.77", country="BR", city="Sao Paulo", mfa=False)
        if self.c.p2:
            for r in rows:
                r["riskLevelDuringSignIn"] = "none"
        if "risky_user" in self.c.open:
            eve = self.c.named("eve")
            at = midnight - timedelta(days=3) + timedelta(hours=21, minutes=40)
            risk = {"risk": "medium", "state": "atRisk", "ip": "192.0.2.144", "country": "NL", "city": "Amsterdam"}
            add(at, eve.address, eve.uid, app="Office 365 Exchange Online", **risk)
        if self.has_open("breakglass_password"):  # somebody uses the emergency account, with only its password
            for back, hour in ((2, 14), (5, 10)):
                at = midnight - timedelta(days=back) + timedelta(hours=hour, minutes=20)
                add(at, f"breakglass@{self.c.domain}", "u4", app="Azure Portal", city=self.c.cities[0], mfa=False)
        if self.old_sign_ins:  # an app or printer still signing in the old way
            for back in range(min(days, 29), 0, -3):
                if not self.c.has("legacy_auth", back):  # a policy blocks it by then
                    continue
                add(midnight - timedelta(days=back) + timedelta(hours=10), self.ann.address, "u1", mfa=False)
                rows[-1] |= {"clientAppUsed": "Authenticated SMTP" if self.c.chance("smtp") < 0.6 else "IMAP4"}
        return rows

    def audits(self, days: int) -> list[dict]:
        """``days`` days of directory changes, matching what the rest of the client's history shows."""
        ev, target, prop = adminactivitydata.event, adminactivitydata.target, adminactivitydata.prop
        msp = adminactivitydata.by_user(f"harbourit@{self.c.tenant}.onmicrosoft.com", "203.0.113.200")
        lead = adminactivitydata.by_user(self.ann.address, "203.0.113.10")
        rows = []

        def add(category, activity, day, who, targets, **extra):
            when = (self.now - timedelta(days=day, hours=self.now.hour - 11, minutes=len(rows) * 7 % 50)).strftime(
                "%Y-%m-%dT%H:%M:%S.0000000Z"
            )
            if 0 < day <= days:
                rows.append(ev(f"{self.c.base}-{len(rows)}", category, activity, when, who, targets, **extra))

        for p in self.c.people:
            if 0 <= p.left:
                done = "Disable account" if p in self.leavers else "Delete user"  # the ones still there are blocked
                add("UserManagement", done, p.left, msp, [target("User", None, p.address, tid=p.uid)])
            if self.c.chance("reset", p.uid) < 0.12:
                day = 1 + self._n("reset day", p.uid, days)
                add("UserManagement", "Reset user password", day, lead, [target("User", None, p.address, tid=p.uid)])
        # Conditional Access policies switched on and off, found by comparing one week with the next. Each is dated
        # by the day it happened, so the audit log and the nightly reads tell the same story.
        weeks = [min(w, self.c.since) for w in range(days, -1, -7)]
        states = lambda age: {p["id"]: p for p in World(self.c, age).policies}  # noqa: E731
        before = states(weeks[0])
        for last, week in itertools.pairwise(weeks):
            now = states(week)
            for pid, p in now.items():
                old = before.get(pid)
                if old and old["state"] == p["state"]:
                    continue
                new_state = {"id": pid, "displayName": p["displayName"], "state": p["state"]}
                old_state = old and {**new_state, "state": old["state"]}
                props = [
                    prop(
                        "ConditionalAccessPolicy",
                        json.dumps(new_state),
                        json.dumps(old_state) if old else None,
                        raw=True,
                    )
                ]
                add(
                    "Policy",
                    f"{'Update' if old else 'Add'} conditional access policy",
                    next(d for d in range(int(week) + 1, int(last) + 2) if _state(states(d), pid) != p["state"]),
                    msp,
                    [target("Policy", p["displayName"], props=props, tid=pid)],
                    service="Conditional Access",
                )
            before = now
        if self.c.p2:
            names = {r["id"]: r["displayName"] for r in dd.role_definitions()}
            for n, day in enumerate(range(2, days, 6)):
                role = self.eligible[n % len(self.eligible)]["roleDefinitionId"]
                add(
                    "RoleManagement",
                    "Add member to role completed (PIM activation)",
                    day,
                    lead,
                    [target("Role", names[role]), target("User", self.ann.name, self.ann.address)],
                    service="PIM",
                )
        if "new_admin" in self.c.open:
            who = self.c.named("mallory")
            roles = [prop("Role.DisplayName", "Global Administrator")]
            add(
                "RoleManagement", "Add member to role", 9, lead, [target("User", None, who.address, roles, tid=who.uid)]
            )
        if "federation" in self.c.open:
            props = [prop("LiveType", "Federated", "Managed")]
            who = [target("Domain", self.c.domain, props=props)]
            add("DirectoryManagement", "Set domain authentication", self.c.open["federation"][0], lead, who)
        if self.c.chance("consent") < 0.6:
            scope = prop("ConsentAction.Permissions", "[] => [[Scope: User.Read openid]]; ")
            who = [
                target("ServicePrincipal", "SignRight", props=[prop("ConsentContext.IsAdminConsent", "True"), scope])
            ]
            add("ApplicationManagement", "Consent to application", 6 + self._n("consent", "day", 40), lead, who)
        return sorted(rows, key=lambda r: r["activityDateTime"], reverse=True)


def _network(signin: dict) -> int:
    """The number of the made-up network an address is on (``networks.EXAMPLES``)."""
    ip = signin.get("ipAddress") or ""
    return 64498 if ip.startswith("192.0.2.") else 64497 if ip.startswith("198.51.100.") else 64496


def _state(policies: dict[str, dict], pid: str) -> str:
    return policies[pid]["state"] if pid in policies else ""


def _issues(age: float) -> list[dict]:
    """Microsoft 365 incidents and advisories, the same for every client."""
    rows = []
    for id_, title, service, kind, start, end, impact in (
        ("EX1301", "Delayed mail delivery", "Exchange Online", "incident", 1, None, "receiving email from outside"),
        ("TM1287", "Some users can't join meetings from the web", "Microsoft Teams", "advisory", 4, None, "joining"),
        ("SP1254", "Sites slow to load", "SharePoint Online", "incident", 9, 8, "opening SharePoint sites"),
        ("MO1240", "Admin centre shows out-of-date licences", "Microsoft 365 suite", "advisory", 16, 13, "licences"),
        ("OD1211", "Files stuck syncing on some Macs", "OneDrive for Business", "advisory", 40, 36, "syncing files"),
        ("EX1175", "Search returns no results in Outlook", "Exchange Online", "incident", 97, 96, "searching mail"),
    ):
        if start < age:
            continue
        done = end is not None and end >= age
        status = "serviceRestored" if done else "serviceDegradation" if kind == "incident" else "investigating"
        text = f"Some users may see delays or errors ({impact})."
        row = securitydata._issue(
            id_, title, service, kind, status, iso(start), iso(end) if done else None, impact=text
        )
        rows.append(row | ({"feature": "E-Mail timely delivery"} if id_ == "EX1301" else {}))
    return rows


def _messages(age: float) -> list[dict]:
    """Message centre posts. Microsoft moves deadlines and retitles posts, so some read differently over time."""
    posts = [  # id, title, posted days ago, ends in, act by (in days), major, category, service, [(from day, change)]
        (
            "MC1201",
            "Basic authentication retires for SMTP AUTH",
            210,
            120,
            70,
            True,
            "planForChange",
            "Exchange Online",
            [
                (150, {"act_by": 100}),
                (60, {"act_by": 130, "title": "Basic authentication retires for SMTP AUTH (Updated)"}),
            ],
        ),
        (
            "MC1217",
            "New Outlook becomes the default for business",
            160,
            90,
            None,
            True,
            "planForChange",
            "Exchange Online",
            [
                (45, {"title": "New Outlook becomes the default for business (Updated)"}),
            ],
        ),
        (
            "MC1230",
            "Teams: recordings expire after 120 days by default",
            95,
            60,
            25,
            False,
            "planForChange",
            "Microsoft Teams",
            [
                (20, {"act_by": 55}),
            ],
        ),
        ("MC1238", "Update your Teams Rooms devices", 70, 80, 40, False, "preventOrFixIssue", "Microsoft Teams", []),
        (
            "MC1244",
            "SharePoint: anyone links to follow your default expiry",
            52,
            75,
            30,
            True,
            "planForChange",
            "SharePoint Online",
            [
                (6, {"major": False}),
            ],
        ),
        (
            "MC1251",
            "Authenticator adds number matching details",
            33,
            60,
            None,
            False,
            "stayInformed",
            "Microsoft Entra",
            [],
        ),
        (
            "MC1256",
            "Intune: end of support for older Android versions",
            24,
            90,
            18,
            True,
            "planForChange",
            "Microsoft Intune",
            [
                (5, {"act_by": 48}),
            ],
        ),
        (
            "MC1262",
            "New licence reports in the admin centre",
            12,
            60,
            None,
            False,
            "stayInformed",
            "Microsoft 365 suite",
            [],
        ),
        (
            "MC1269",
            "Copilot Chat pinned in Outlook and Teams",
            5,
            80,
            None,
            True,
            "stayInformed",
            "Microsoft 365 Copilot",
            [],
        ),
        ("MC1140", "Classic Teams stops working", 320, -30, -40, True, "planForChange", "Microsoft Teams", []),
        (
            "MC1163",
            "Outlook 2016 and 2019 reach end of support",
            280,
            -60,
            -70,
            True,
            "planForChange",
            "Exchange Online",
            [],
        ),
    ]
    rows = []
    for id_, title, start, ends, act_by, major, category, service, changes in posts:
        if start < age or ends < -age:
            continue
        post = {"title": title, "act_by": act_by, "major": major}
        updated = start
        for since, change in changes:
            if since >= age:
                post, updated = post | change, since
        row = securitydata._message(
            id_,
            post["title"],
            iso(start),
            act_by=iso(-post["act_by"]) if post["act_by"] is not None else None,
            end=iso(-ends),
            major=post["major"],
            category=category,
            services=(service,),
        )
        rows.append(row | {"lastModifiedDateTime": iso(updated)})
    return rows


def answers(client: Client, age: float) -> tuple[World, dict, dict]:
    """The world, the fixture constants to swap and ``tests.seed.mock_tenant``'s arguments, for one day."""
    w = World(client, age)
    sync = {}
    if client.hybrid:
        stopped = client.sync_broken if client.sync_broken > age else 0
        last = iso(stopped or 0.01)
        sync = {
            "onPremisesSyncEnabled": True,
            "onPremisesLastSyncDateTime": last,
            "onPremisesLastPasswordSyncDateTime": last,
        }
    keeper, leaver = (next(p.address for p in client.people if p.uid == uid) for uid in ("u1", "u2"))
    cared_for = client.level_at(age) >= 60
    names = [client.domain, f"{client.base}-uk.example", f"{client.tenant}.onmicrosoft.com"]
    usage, groups, apps = w.usage, w.groups, w.apps
    exchange = {**w.exchange, **w.purview}
    care = (client.level_at(age) > 45) + (client.level_at(age) > 70)
    mail_use = demo_mail.add(exchange, client.domain, client.tenant, w.now, care)
    away = dict(w.auto_replies)
    demo_mail.regions(away, care)
    swaps = {
        graphdata: {
            "EXCHANGE": exchange,
            "ROLE_DEFINITIONS": dd.role_definitions(),
            "ROLE_ASSIGNMENTS": w.role_assignments,
            "ROLE_ELIGIBILITY": w.eligible,
            "PER_USER_MFA": {},
            "AUTHORIZATION_POLICY": w.authorization,
            "SHAREPOINT_SETTINGS": {
                "sharingCapability": "externalUserAndGuestSharing"
                if w.has("sharing_anyone")
                else "externalUserSharingOnly",
                "sharingDomainRestrictionMode": "none",
                **demo_files.settings(not w.has("sharing_anyone")),
            },
            "ORGANIZATION": {
                "id": f"org-{client.base}",
                "displayName": client.name,
                "verifiedDomains": [{"name": n, "isDefault": i == 0} for i, n in enumerate(names)],
                "technicalNotificationMails": [keeper if cared_for else leaver, "support@previous-it.example"],
                "securityComplianceNotificationMails": [keeper] if cared_for else [],
                "securityComplianceNotificationPhones": ["+44 20 7946 0000"] if cared_for else [],
                "privacyProfile": {
                    "contactEmail": keeper if cared_for else None,
                    "statementUrl": f"https://{client.domain}/privacy" if cared_for else None,
                },
                **sync,
            },
            "SECURE_SCORE_PROFILES": demo_score.PROFILES,
            "ADMIN_UNITS": [],
            "DELETED_GROUPS": [{**graphdata.DELETED_GROUPS[0], "mail": f"falcon@{client.domain}"}] if age < 20 else [],
            **apps,
        },
        hybriddata: {
            "DOMAINS": [
                hybriddata._domain(n, default=i == 0, services=("Email",) if i != 1 else ())
                for i, n in enumerate(names)
            ],
            "CLASHES": w.sync_clashes,
        },
        tenantsettingsdata: {"ADMIN_CONSENT_POLICY": w.consent_requests},
        devicedata: w.devices,
        laptopdata: w.laptops,
        weaknessdata: w.software,
        phone_calls: {"_now": lambda: w.now - timedelta(days=age)},  # it asks for the months up to then
        deadlinesdata: w.deadlines,
        autopilotdata: w.autopilot,
        baselinedata: demo_baseline.answers(client.level_at(age), client.chance),
        cloudpcdata: {"CLOUD_PCS": w.cloud_pcs},
        phishingdata: w.phishing,
        identitydata: w.intune_roles,
        groupdata: groups,
        sharepoint_data: w.sites["answers"],
        usagedata: {k: v for k, v in usage.items() if k != "kw"},
    }
    if client.staff > 110:
        swaps[graphdata] |= _admin_units(w)
    heads = [w.user(p) for p in w.staff if p.head and p.uid not in w.admins]
    if heads and w.has("role_group_owner"):
        demo_admin_routes.role_group(swaps, w.user(w.ann), heads[-1])
    if heads and w.has("left_over_app"):
        demo_admin_routes.left_over_app(swaps, heads[0])
    demo_admin_routes.apps_with_roles(swaps)
    demo_admin_routes.people_of_apps(swaps, [w.user(p) for p in w.staff[:3]], "sp-sign")
    ai = demo_ai.add(swaps, client.base, [w.user(p) for p in w.staff], w.devices["MANAGED_DEVICES"], w.ai_tools)
    partners = [trustdata.PARTNERS[0]] + ([trustdata.PARTNERS[1]] if client.chance("partner") < 0.3 else [])
    office, wide, uk, lab = trustdata.NAMED_LOCATIONS
    phones = {**w.t, "phones": w.phones}
    seed = {
        "users": w.users,
        "skus": w.skus,
        "subscriptions": w.subscriptions,
        "ca": w.policies,
        "defaults": w.security_defaults,
        "registration": w.registration,
        "secure_scores": w.secure_scores,
        "auth_methods_policy": w.methods_policy,
        "usage_kw": usage["kw"] | {"mailboxes": mail_use},
        "deleted_users": w.deleted_users,
        "risky_users": w.risky_users,
        "risk_detections": w.risk_detections,
        "access_reviews": w.access_reviews,
        "teams_kw": w.teams,
        "intune_kw": w.intune,
        "security_kw": w.security,
        "locations": [office, uk] + ([wide, lab] if client.level < 55 else []) if client.p1 else [],
        "cross_tenant": {**trustdata.CROSS_TENANT_DEFAULT, "isServiceDefault": client.level < 60},
        "partners": partners,
        "detected_apps": w.detected_apps + (ai["detected_apps"] if client.p1 else []),
        "on_devices": ai["on_devices"],
        "agents_kw": {"agents": w.agents},
        "inbox_rules": w.inbox_rules,
        "auto_replies": away,
        "phones_kw": {"numbers": demo_phones.numbers(phones, w.users)},
        "calls_kw": client.call_log,
    }
    demo_details.add(swaps, seed, client.base, client.name, w.users)
    return w, swaps, seed


def _admin_units(w: World) -> dict:
    """Bigger clients split who looks after whom."""
    unit = {"description": None, "visibility": None, "isMemberManagementRestricted": False}
    fixed = {"membershipType": "Assigned", "membershipRule": None, "membershipRuleProcessingState": None}
    departments = list(w.sector.departments)[:2]
    rows = [{**unit, **fixed, "id": f"au-{n}", "displayName": f"{d} accounts"} for n, d in enumerate(departments)]
    rows.append({**unit, **fixed, "id": "au-exec", "displayName": "Directors", "isMemberManagementRestricted": True})
    people = lambda test: [{"@odata.type": "#microsoft.graph.user", "id": p.uid} for p in w.staff if test(p)]  # noqa: E731
    members = {f"au-{n}": people(lambda p, d=d: p.department == d) for n, d in enumerate(departments)}
    members["au-exec"] = people(lambda p: p.head)
    heads = [p for p in w.staff if p.head and p.uid != "u1"][:2]
    scoped = [
        {
            "id": f"au-role-{n}",
            "roleDefinitionId": graphdata.GROUPS_ADMIN,
            "principalId": p.uid,
            "directoryScopeId": f"/administrativeUnits/au-{n}",
            "principal": graphdata._user_principal(p.uid, p.name, p.address),
        }
        for n, p in enumerate(heads)
    ]
    return {"ADMIN_UNITS": rows, "ADMIN_UNIT_MEMBERS": members, "ROLE_ASSIGNMENTS": w.role_assignments + scoped}


__all__ = ["Client", "Person", "World", "answers", "iso", "replace"]
