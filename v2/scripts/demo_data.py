"""Three believable demo tenants, for demos, screenshots and reviewing report design.

    cd v2
    python scripts/demo_data.py --data-dir /tmp/officesentry-demo
    OFFICESENTRY_DATA_DIR=/tmp/officesentry-demo python -m officesentry web

No Microsoft tenant is needed: every collector runs against the recorded-style
Graph responses in ``tests/`` (as ``tests/seed.py`` does), with the fixtures'
people ("Ann", "bob@x.com") and domains swapped for each tenant's own, and
extra staff added so tables are a realistic length. Each tenant is collected
twice, five weeks apart, so "What changed" and the trends have history, with
weekly figures for the twelve weeks before for the sparklines. MSP
branding (name, colour, contact and, with Pillow installed, a logo) and an
admin account are set up; the admin password is printed.

With ``--public`` it makes the public demo instead (``deploy/public/``): the thirty or so clients of
``demo_msp.py``, which also has the public demo's own history, and no admin, only the read-only account every
visitor becomes. Screenshots, sample reports and tests use the three clients here.

Development only: it imports the test fixtures, which aren't in the Docker image.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import secrets
import sys
import zlib
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

V2 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(V2))

from werkzeug.security import generate_password_hash  # noqa: E402

from officesentry import defender_app, dnscheck, item_access, projects, real_clients, store  # noqa: E402
from officesentry.certs import generate_certificate  # noqa: E402
from officesentry.collectors import phone_calls  # noqa: E402
from officesentry.db import utcnow  # noqa: E402
from officesentry.devices import parse_ts  # noqa: E402
from officesentry.entra import DEFENDER_PERMISSIONS  # noqa: E402
from officesentry.reports import designs  # noqa: E402
from officesentry.snapshot import TenantSnapshot  # noqa: E402
from scripts import (  # noqa: E402
    demo_admin_logs,
    demo_admin_routes,
    demo_ai,
    demo_azure,
    demo_backups,
    demo_baseline,
    demo_bills,
    demo_details,
    demo_domains,
    demo_files,
    demo_mail,
    demo_phones,
    demo_renewals,
    demo_score,
    demo_seats,
    demo_stationery,
    demo_told,
    demo_year_plan,
)
from scripts.demo_laptops import laptops  # noqa: E402
from scripts.demo_weaknesses import weaknesses  # noqa: E402
from tests import (  # noqa: E402
    adminactivitydata,
    auditdata,
    autopilotdata,
    baselinedata,
    cloudpcdata,
    deadlinesdata,
    devicedata,
    emailthreatsdata,
    exchangedata,
    graphdata,
    groupdata,
    hybriddata,
    identitydata,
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
from tests import test_collectors as fixture_users  # noqa: E402

FIXTURES = (
    graphdata,
    devicedata,
    groupdata,
    hybriddata,
    identitydata,
    tenantsettingsdata,
    adminactivitydata,
    sharepoint_data,
    usagedata,
    licencedata,
    securitydata,
    fixture_users,
)

FIRST = [
    "Olivia",
    "James",
    "Amelia",
    "Oliver",
    "Isla",
    "George",
    "Ava",
    "Harry",
    "Mia",
    "Noah",
    "Sophie",
    "Jack",
    "Grace",
    "Leo",
    "Freya",
    "Arthur",
    "Emily",
    "Oscar",
    "Lily",
    "Charlie",
    "Ella",
    "Henry",
    "Ruby",
    "Thomas",
    "Chloe",
    "William",
    "Evie",
    "Alfie",
    "Poppy",
    "Jacob",
    "Zara",
    "Samuel",
    "Imogen",
    "Daniel",
    "Maya",
    "Joseph",
    "Priya",
    "Aaron",
    "Hannah",
    "Rhys",
    "Megan",
    "Owen",
    "Niamh",
    "Callum",
    "Aisha",
    "Ethan",
]
LAST = [
    "Smith",
    "Jones",
    "Taylor",
    "Brown",
    "Williams",
    "Wilson",
    "Johnson",
    "Davies",
    "Patel",
    "Robinson",
    "Wright",
    "Thompson",
    "Evans",
    "Walker",
    "White",
    "Roberts",
    "Green",
    "Hall",
    "Thomas",
    "Clarke",
    "Jackson",
    "Wood",
    "Harris",
    "Edwards",
    "Turner",
    "Martin",
    "Cooper",
    "Hill",
    "Ward",
    "Hughes",
    "Moore",
    "Clark",
    "King",
    "Harrison",
    "Lewis",
    "Baker",
    "Lee",
    "Allen",
    "Morris",
    "Khan",
    "Scott",
    "Watson",
    "Davis",
]
DEPARTMENTS = ["Finance", "Operations", "Sales", "Marketing", "Customer Service", "HR", "Projects", "Reception"]
JOB_TITLES = {
    "Finance": "Accountant",
    "Operations": "Operations coordinator",
    "Sales": "Account manager",
    "Marketing": "Marketing executive",
    "Customer Service": "Customer service adviser",
    "HR": "HR adviser",
    "Projects": "Project manager",
    "Reception": "Receptionist",
}
# Fixture account and group ids that appear in addresses ("u1@x.com"), and the outside domains the fixtures use.
FIXTURE_IDS = {"u1": "ann", "u2": "bob", "u5": "eve", "u6": "carl"}
GROUP_MAILS = {
    "g1": "sales",
    "g2": "project-phoenix",
    "g3": "marketing",
    "g4": "board",
    "g5": "provisioned",
    "m1": "finance-alerts",
    "d1": "info",
}
OUTSIDE_DOMAINS = {
    "gmail.com": "homemail.example",
    "supplier.com": "supplier.example",
    "other.com": "partner-firm.example",
    "partner.org": "consultants.example",
    "parked.com": "parked.example",
}
# The fixtures' guest (an outside consultant who was made an Exchange admin), as an invited guest looks:
# their own address, and the sign-in name Entra gives a guest in this tenant.
GUEST_MAIL = "sam.carter@consultants.example"
GUEST_UPN = "sam.carter_consultants.example#EXT#@{base}.onmicrosoft.com"
# The outside people the SharePoint sites share with (``OUTSIDE_GUESTS``), by name.
GUEST_NAMES = {
    "accounts@hollis-partners.example": "Hollis & Partners (accounts)",
    "j.okafor@brightpath-consulting.example": "Jide Okafor",
    "lab@dentlab-uk.example": "DentLab UK",
    "d.mason@mason-legal.example": "Dana Mason",
}
# Where sign-ins from outside the UK come from.
ABROAD = {"FR": "Paris", "IE": "Dublin", "US": "New York"}

CLOUD_PC = "CPC_B_2C_8GB_128GB"  # the Windows 365 licence

# Monthly prices (GBP) the MSP has entered, so licence waste shows money.
PRICES = {
    "SPB": 18.10,
    "O365_BUSINESS_PREMIUM": 10.30,
    "O365_BUSINESS_ESSENTIALS": 4.90,
    "EXCHANGESTANDARD": 3.30,
    "EXCHANGEENTERPRISE": 6.60,
    "ENTERPRISEPACK": 18.10,
    "AAD_PREMIUM_P2": 7.40,
    CLOUD_PC: 32.90,
    demo_phones.CALLING_PLAN: 9.00,
    "THREAT_INTELLIGENCE": 4.10,
}

TENANTS = [
    # name, domain base, top-level domain, staff, share of staff with MFA (first collection, now),
    # inactive staff, Secure Score (5 weeks ago, now), SharePoint storage used as a share of the tenant's quota
    # (5 weeks ago, now), the kind of SharePoint sites, mailboxes forwarding outside, the cities its people sign
    # in from, the fixture people's new names, whether it has Entra ID P2, and whether every admin has MFA.
    # Every domain is under .example, so nothing points at a real organisation.
    dict(
        name="Northwind Traders",
        base="northwindtraders",
        tld="example",
        staff=34,
        mfa=(0.62, 0.78),
        inactive=3,
        score=(38.0, 47.5),
        storage=(0.38, 0.41),
        forwards=1,
        cities=("London", "Reading"),
        people={
            "ann": "Ann Patel",
            "bob": "Robert Hughes",
            "carl": "Carl Jensen",
            "carol": "Carol Mendes",
            "erin": "Erin O'Neill",
            "eve": "Eve Sinclair",
            "dan": "Dan Whitaker",
            "mallory": "Mallory Price",
        },
    ),
    dict(
        name="Fabrikam Dental Group",
        base="fabrikam",
        tld="example",
        staff=52,
        mfa=(0.41, 0.46),
        inactive=6,
        score=(31.0, 33.0),
        storage=(0.84, 0.88),
        sites="dental",
        forwards=2,
        cloud_pcs=7,  # Windows 365 Cloud PCs for the staff who work between practices
        cities=("Manchester", "Leeds"),
        people={
            "ann": "Anna Kowalski",
            "bob": "Ben Okafor",
            "carl": "Carl Svensson",
            "carol": "Caroline Reyes",
            "erin": "Erin Doyle",
            "eve": "Evelyn Shaw",
            "dan": "Daniel Frost",
            "mallory": "Mallory Quinn",
        },
    ),
    dict(
        name="Contoso Legal LLP",
        base="contoso",
        tld="example",
        staff=17,
        mfa=(0.88, 0.94),
        inactive=1,
        admins_mfa=True,
        score=(61.0, 68.0),
        storage=(0.27, 0.28),
        forwards=0,
        cities=("London", "Birmingham"),
        phishing=True,  # Defender for Office 365 Plan 2, and a simulation every quarter
        p2=True,  # an Entra ID P2 add-on, so Identity Protection (Risky users) has something to show
        people={
            "ann": "Annabel Fraser",
            "bob": "Bobby Marsh",
            "carl": "Carl Ashworth",
            "carol": "Carol Bennett",
            "erin": "Erin Gallagher",
            "eve": "Eve Lambert",
            "dan": "Dan Redford",
            "mallory": "Mallory Hart",
        },
    ),
]


def _local(full_name: str) -> str:
    first, _, last = full_name.partition(" ")
    return re.sub(r"[^a-z.]", "", f"{first}.{last}".lower())


def tenant_name(t: dict) -> str:
    """The name in tenant ``t``'s onmicrosoft.com and sharepoint.com addresses (the public demo's differ)."""
    return t.get("tenant", t["base"])


def renamer(t: dict):
    """A function that rewrites fixture text for tenant ``t``: people, addresses and domains."""
    domain = f"{t['base']}.{t['tld']}"
    tenant = tenant_name(t)
    subs = [(re.compile(rf"\b{old}(?=@x\.|\.home@)"), _local(new)) for old, new in t["people"].items()]
    other = f"{t['base']}-uk.{t['tld']}"  # the fixtures' second domain
    subs += [(re.compile(rf"\b{uid}(?=@x\.)"), _local(t["people"][who])) for uid, who in FIXTURE_IDS.items()]
    subs += [(re.compile(rf"\b{gid}(?=@x\.)"), slug) for gid, slug in GROUP_MAILS.items()]
    subs += [
        (re.compile(r"\bg#EXT#@x\.com\b"), GUEST_UPN.format(base=tenant)),  # wherever the guest appears
        (re.compile(r"\bbg(?=@x\.)"), "breakglass"),
        (re.compile(r"\bboss(?=@x\.)"), "office.manager"),
        (re.compile(r"\bx-com\b"), f"{t['base']}-{t['tld']}"),
        (re.compile(r"_x_com\b"), f"_{t['base']}_{t['tld']}"),
        (re.compile(r"(?<![\w-])x\.com\b"), domain),
        (re.compile(r"(?<![\w-])x\.co\.uk\b"), other),
        (
            re.compile(r"(?<![\w-])x(?=(\.onmicrosoft\.com|\.sharepoint\.com|-my\.sharepoint|-admin\.sharepoint))"),
            tenant,
        ),
    ]
    # Outside addresses in the fixtures (forwarding targets, guests) move to .example too.
    subs += [(re.compile(rf"\b{re.escape(real)}\b"), fake) for real, fake in OUTSIDE_DOMAINS.items()]
    subs += [(re.compile(rf"\b{old.capitalize()}\b"), new) for old, new in t["people"].items()]
    subs += [(re.compile(rf"\b{old.upper()}\b"), new.split()[-1].upper()) for old, new in t["people"].items()]
    subs += [
        (re.compile(r"^Breakglass$"), "Emergency access"),
        (re.compile(r"^Guest$"), "Sam Carter (guest)"),
        (re.compile(r"^Some app$"), "Backup connector"),  # the service principal holding an admin role
        (re.compile(r"^OLD$"), "VISIOCLIENT"),
    ]  # the fixtures' lapsed subscription gets a real product name

    def rename(value):
        if isinstance(value, str):
            for pattern, repl in subs:
                value = pattern.sub(repl, value)
            return value
        if isinstance(value, dict):  # "Guest" is the fixture guest's name, but also a userType to keep
            return {rename(k): v if k == "userType" else rename(v) for k, v in value.items()}
        if isinstance(value, list):
            return [rename(v) for v in value]
        if isinstance(value, tuple):
            return tuple(rename(v) for v in value)
        return value

    return rename


class Renamed:
    """Swap every upper-case constant in the fixture modules for its renamed copy, and back afterwards."""

    def __init__(self, rename):
        self.rename, self.saved = rename, []

    def __enter__(self):
        for module in FIXTURES:
            for name, value in list(vars(module).items()):
                if name.isupper() and isinstance(value, (dict, list, tuple, str)):
                    self.saved.append((module, name, value))
                    setattr(module, name, self.rename(value))
        return self

    def __exit__(self, *exc):
        for module, name, value in self.saved:
            setattr(module, name, value)


def _methods(i: int) -> list[str]:
    """A realistic mix: mostly the Authenticator app, some Windows Hello or passkeys, a few on text messages."""
    if i % 5 == 0:
        return ["windowsHelloForBusiness", "microsoftAuthenticatorPush"]
    if i % 11 == 4:
        return ["passKeyDeviceBound", "microsoftAuthenticatorPush"]
    if i % 7 == 2:
        return ["mobilePhone"]
    return ["microsoftAuthenticatorPush", "softwareOneTimePasscode"]


def staff(t: dict, rng: random.Random, now: datetime, mfa_share: float, joined_recently: bool):
    """Extra member accounts (beyond the fixture's few), their MFA registration and Microsoft 365 use."""
    users, registration, active, apps = [], [], [], []
    names = set(t["people"].values())
    n = t["staff"] - (0 if joined_recently else 2)
    for i in range(n):
        while (name := f"{rng.choice(FIRST)} {rng.choice(LAST)}") in names:
            pass
        names.add(name)
        upn = f"{_local(name)}@{t['base']}.{t['tld']}"
        uid = f"d{i:03d}"
        inactive = i < t["inactive"]
        last = now - timedelta(
            days=rng.randint(95, 300) if inactive else rng.choice([0, 0, 0, 1, 1, 2, 3, 6, 12]), hours=rng.randint(0, 9)
        )
        sku = "sku-bp" if i % 5 else "sku-basic"
        # Joined before they last signed in (long before, for the people who've gone quiet), the two newest in
        # the last month; passwords changed since, a few more than a year ago. Arithmetic rather than rng, so
        # the people stay the same.
        if inactive:
            created = last - timedelta(days=400 + 53 * i)
            changed = last - timedelta(days=20 + 11 * i)
        elif i >= t["staff"] - 2:
            created = now - timedelta(days=5 + 9 * (i % 3))
            changed = created
        else:
            created = now - timedelta(days=30 + 37 * i)
            changed = now - timedelta(days=(23 + 29 * i) % 430)
        # The first person in each department heads it and reports to Ann; everyone else reports to their head.
        department = DEPARTMENTS[i % len(DEPARTMENTS)]
        head = users[i % len(DEPARTMENTS)] if i >= len(DEPARTMENTS) else None
        manager = (
            {
                "@odata.type": "#microsoft.graph.user",
                "id": head["id"],
                "displayName": head["displayName"],
                "userPrincipalName": head["userPrincipalName"],
                "accountEnabled": True,
            }
            if head
            else {
                "@odata.type": "#microsoft.graph.user",
                "id": "u1",
                "displayName": t["people"]["ann"],
                "accountEnabled": True,
            }
        )
        users.append(
            {
                "id": uid,
                "displayName": name,
                "userPrincipalName": upn,
                "mail": upn,
                "userType": "Member",
                "accountEnabled": True,
                "assignedLicenses": [
                    {"skuId": sku, "disabledPlans": OFF_FOR_SOME if sku == "sku-bp" and i % 17 == 6 else []}
                ],
                "jobTitle": JOB_TITLES[department] if head else f"Head of {department}",
                "department": department,
                "manager": manager,
                "createdDateTime": _iso(created),
                "lastPasswordChangeDateTime": _iso(changed),
                "signInActivity": {"lastSignInDateTime": _iso(last), "lastSuccessfulSignInDateTime": _iso(last)},
            }
        )
        registered = rng.random() < mfa_share and not inactive
        registration.append(
            {
                "id": uid,
                "userPrincipalName": upn,
                "userDisplayName": name,
                "userType": "member",
                "isAdmin": False,
                "isMfaRegistered": registered,
                "isMfaCapable": registered,
                "methodsRegistered": _methods(i) if registered else [],
            }
        )
        product = "MICROSOFT 365 BUSINESS PREMIUM" if sku == "sku-bp" else "MICROSOFT 365 BUSINESS BASIC"
        quiet = None if inactive else rng.choice([0, 1, 2, 4])
        mail_only = not inactive and i % 7 == 3  # Business Premium used for email alone: right-sizing finds them
        active.append(
            usagedata.active_user(
                upn,
                [product],
                name=name,
                exchange=quiet,
                teams=None if mail_only else quiet,
                onedrive=None if inactive or mail_only else rng.choice([1, 3, 9, None]),
                # Most people open a team site now and then (by index, so the other figures don't move).
                sharepoint=None if inactive or mail_only else (2, 7, 20, None)[i % 4],
            )
        )
        if inactive:
            apps.append(usagedata.app_user(upn))
        elif mail_only or sku == "sku-basic":
            apps.append(usagedata.app_user(upn, quiet, outlook=("Web", "Mobile")))
        else:
            desk = ("Mac",) if i % 9 == 2 else ("Windows",)
            apps.append(
                usagedata.app_user(
                    upn, quiet, outlook=desk + ("Mobile",), word=desk, excel=desk, teams=desk + ("Mobile",)
                )
            )
    return users, registration, active, apps


# Services somebody can have switched off in Business Premium, by ID.
SWITCHES = {
    "57ff2da0-773e-42df-b2af-ffb7a2317929": "TEAMS1",
    "159f4cd6-e380-449f-a816-af1a9ef76344": "FORMS_PLAN_E1",
    "7547a3fe-08ee-4ccb-b430-5077c5041653": "YAMMER_ENTERPRISE",
}
OFF_FOR_SOME = [i for i, n in SWITCHES.items() if n != "FORMS_PLAN_E1"]


def counts(active: list[dict]) -> dict[str, list[dict]]:
    """How many emails and Teams messages, calls and meetings each person had, by index so no other figure moves."""
    email, teams = [*usagedata.EMAIL], [*usagedata.TEAMS]
    on, onedrive, sharepoint = [*usagedata.TEAMS_ON], [*usagedata.ONEDRIVE], [*usagedata.SHAREPOINT]
    for i, row in enumerate(active):
        upn, n = row["userPrincipalName"], i * 37 % 100
        mail = (10 + n * 2, 90 + n * 7, 80 + n * 6) if row["exchangeLastActivityDate"] else ()
        email.append({**usagedata.email_user(upn, *mail), "displayName": row["displayName"]})
        did = usagedata.did(i, n, *(bool(row[f"{s}LastActivityDate"]) for s in ("teams", "oneDrive", "sharePoint")))
        teams.append(
            usagedata.teams_user(upn, *((n, n * 3, 1, n // 6) if row["teamsLastActivityDate"] else ()), **did[0])
        )
        on.append(usagedata.teams_device_user(upn, *did[1]))
        onedrive.append(usagedata.files_user(upn, *did[2]))
        sharepoint.append(usagedata.files_user(upn, *did[3], pages=n if row["sharePointLastActivityDate"] else 0))
    return {
        "EMAIL": email,
        "TEAMS": teams,
        "TEAMS_ON": on,
        "ONEDRIVE": onedrive,
        "SHAREPOINT": sharepoint,
        "DAY_COUNTS": usagedata.by_day(sum(1 for r in active if r["exchangeLastActivityDate"])),
    }


def mail_apps(active: list[dict]) -> list[dict]:
    """The mail apps each active person connects with, by index so no other figure moves: Microsoft 365's Outlook
    for most on Business Premium, a few still on Outlook 2016 or 2019, phones and the web, one IMAP app and a
    scanner sending over SMTP."""
    out = []
    for i, row in enumerate(active):
        if row.get("exchangeLastActivityDate") is None:
            continue
        used = {"outlookForWeb": ["Undetermined"]} if i % 3 == 0 else {}
        if "MICROSOFT 365 BUSINESS PREMIUM" in row["assignedProducts"]:
            version = "Outlook 2016" if i % 10 == 4 else "Outlook 2019" if i % 17 == 8 else "Outlook M365"
            used["outlookForMac" if i % 9 == 2 else "outlookForWindows"] = [version]
        if i % 2 == 0:
            used["outlookForMobile"] = ["Undetermined"]
        if i % 23 == 11:
            used |= {"otherForMobile": ["Undetermined"], "imap4App": ["Undetermined"]}
        if i == 5:
            used["smtpApp"] = ["Undetermined"]
        out.append(usagedata.mail_app_user(row["userPrincipalName"], **(used or {"outlookForWeb": ["Undetermined"]})))
    return out


def skus(
    t: dict,
    assigned_bp: int,
    assigned_basic: int,
    assigned_p2: int = 0,
    assigned_cpc: int = 0,
    assigned_defender: int = 0,
    assigned_calling: int = 0,
) -> list[dict]:
    bp = dict(fixture_users.SKUS[0], prepaidUnits={"enabled": assigned_bp + 3}, consumedUnits=assigned_bp)
    # Data loss rules, sensitivity labels and Defender for Business, which Business Premium includes.
    more_plans = ("BPOS_S_DlpAddOn", "MIP_S_CLP1", "MDE_SMB")
    bp["servicePlans"] = [
        *bp["servicePlans"],
        *({"servicePlanName": p, "provisioningStatus": "Success"} for p in more_plans),
        *({"servicePlanName": n, "servicePlanId": i, "provisioningStatus": "Success"} for i, n in SWITCHES.items()),
    ]
    basic = {
        "skuId": "sku-basic",
        "skuPartNumber": "O365_BUSINESS_ESSENTIALS",
        "appliesTo": "User",
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": assigned_basic + 2},
        "consumedUnits": assigned_basic,
        "servicePlans": [{"servicePlanName": "EXCHANGE_S_STANDARD", "provisioningStatus": "Success"}],
    }
    p2 = {
        "skuId": "sku-p2",
        "skuPartNumber": "AAD_PREMIUM_P2",
        "appliesTo": "User",
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": assigned_p2 + 1},
        "consumedUnits": assigned_p2,
        "servicePlans": [{"servicePlanName": "AAD_PREMIUM_P2", "provisioningStatus": "Success"}],
    }
    cpc = {
        "skuId": "sku-cpc",
        "skuPartNumber": CLOUD_PC,
        "appliesTo": "User",
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": assigned_cpc},
        "consumedUnits": assigned_cpc,
        "servicePlans": [],
    }
    defender = {
        "skuId": "sku-mdo2",
        "skuPartNumber": "THREAT_INTELLIGENCE",
        "appliesTo": "User",
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": assigned_defender},
        "consumedUnits": assigned_defender,
        "servicePlans": [{"servicePlanName": "THREAT_INTELLIGENCE", "provisioningStatus": "Success"}],
    }
    calling = {
        "skuId": "sku-calling",
        "skuPartNumber": demo_phones.CALLING_PLAN,
        "appliesTo": "User",
        "capabilityStatus": "Enabled",
        "prepaidUnits": {"enabled": assigned_calling + 1},
        "consumedUnits": assigned_calling,
        "servicePlans": [{"servicePlanName": demo_phones.CALLING_PLAN, "provisioningStatus": "Success"}],
    }
    bought = (sku for sku in (p2, cpc, defender, calling) if sku["consumedUnits"])
    return [bp, basic, fixture_users.SKUS[1], *bought]


def fixture_people(t: dict, now: datetime) -> list[dict]:
    """The fixtures' own accounts, with the guest's address, invitation date and state (the fixtures leave
    them out)."""
    people = []
    for u in fixture_users.USERS:
        u = dict(u)
        if u.get("userType") == "Guest":
            u.update(
                mail=GUEST_MAIL,
                createdDateTime=_iso(now - timedelta(days=410)),
                externalUserState="Accepted",
                externalUserStateChangeDateTime=_iso(now - timedelta(days=409)),
            )
        people.append(u)
    return people


def password_aged(u: dict, now: datetime) -> dict:
    """The account with a password age, as every real member account has (the fixtures and the mailbox
    accounts carry none, so Authentication methods said "Unknown"): a month after it was created, or three
    months ago."""
    if u.get("userType") == "Guest" or u.get("lastPasswordChangeDateTime"):
        return u
    created = parse_ts(u.get("createdDateTime"))
    changed = (
        created + timedelta(days=30) if created and created < now - timedelta(days=30) else now - timedelta(days=90)
    )
    return dict(u, lastPasswordChangeDateTime=_iso(changed))


def guests(t: dict, now: datetime) -> list[dict]:
    """Guest accounts for the outside people the SharePoint sites share with (``site_people``), so the Guests
    report lists the same people as Site access: an accepted guest who signs in, one who hasn't for months,
    and an invitation nobody accepted (one outside lab, for a dental practice)."""
    outside = [OUTSIDE_GUESTS[2]] if t.get("sites") == "dental" else [OUTSIDE_GUESTS[i] for i in (0, 1, 3)]
    rows = []
    for n, address in enumerate(outside):
        local = address.split("@")[0]
        invited, last = [(300, 4), (160, 120), (38, None)][n] if len(outside) > 1 else (220, 9)
        row = {
            "id": "gx-" + re.sub(r"[^a-z0-9]", "", local),  # the id the sites' group members carry
            "displayName": GUEST_NAMES.get(address, local),
            "userPrincipalName": address.replace("@", "_") + f"#EXT#@{tenant_name(t)}.onmicrosoft.com",
            "mail": address,
            "userType": "Guest",
            "accountEnabled": True,
            "assignedLicenses": [],
            "licenseAssignmentStates": [],
            "usageLocation": None,
            "createdDateTime": _iso(now - timedelta(days=invited)),
            "externalUserState": "Accepted" if last is not None else "PendingAcceptance",
        }
        if last is not None:
            row["externalUserStateChangeDateTime"] = _iso(now - timedelta(days=invited - 1))
            seen = _iso(now - timedelta(days=last, hours=3))
            row["signInActivity"] = {"lastSignInDateTime": seen, "lastSuccessfulSignInDateTime": seen}
        rows.append(row)
    return rows


def deleted_people(t: dict, now: datetime) -> list[dict]:
    """The recycle bin's people with names of their own (the fixtures' "Dan Leaver" and "Old Guest" would come
    out as "Dan Whitaker Leaver"): a leaver whose licence is still assigned, a guest, and the fixtures' Eve,
    deleted three days ago."""
    domain = f"{t['base']}.{t['tld']}"
    eve = t["people"]["eve"]
    named = {
        "du1": ("Marcus Webb", f"marcus.webb@{domain}", f"marcus.webb@{domain}"),
        "du2": (
            "Tom Reid (guest)",
            f"tom.reid_oldpartner.example#EXT#@{tenant_name(t)}.onmicrosoft.com",
            "tom.reid@oldpartner.example",
        ),
        "du3": (eve, f"{_local(eve)}@{domain}", f"{_local(eve)}@{domain}"),
    }
    rows = []
    for u in graphdata.DELETED_USERS:
        u = dict(u)
        if u.get("id") in named:
            u["displayName"], u["userPrincipalName"], u["mail"] = named[u["id"]]
        rows.append(u)
    return rows


def secure_scores(t: dict, managed: list[dict], now: datetime, first: bool) -> list[dict]:
    """The scores the first collection found, five weeks ago, or those since. The first client's went down when
    Microsoft started counting more controls; the others moved with what was done there and the computers that
    joined."""
    was, stands = t["score"]
    ago = 35 if first else 0

    def level(back: int) -> float:
        done = min(max((105 - back - ago) / 105, 0), 1) ** 1.6
        return (was - 4 + (stands - was + 4) * done - 12) / 0.72

    return demo_score.daily(
        t["base"],
        now - timedelta(days=ago),
        70 if first else 105,
        level,
        [datetime.fromisoformat(d["enrolledDateTime"].replace("Z", "+00:00")) for d in managed],
        added=0 if first or t["base"] != "northwindtraders" else 6,
    )


# -- Mailboxes, devices and SharePoint at a realistic size ------------------------------------
# The fixtures have two mailboxes, five devices and one SharePoint site; these build the same shapes for
# every account, so the detail reports and the SharePoint storage report look like a real tenant's.

GB, MB, TB = 1024**3, 1024**2, 1024**4
NEARLY_FULL = 880 * GB  # of a OneDrive's 1 TB: listed as nearly full, and not yet a finding
DENTAL_SITES = [  # slug, title, share of the space used, recycle bin (GB), site template
    ("imaging", "Imaging Archive", 0.37, 46, "Team Site"),
    ("patient-records", "Patient Records", 0.27, 12, "Group"),
    ("practice", "Practice Management", 0.14, 6, "Group"),
    ("finance", "Finance", 0.09, 3, "Group"),
    ("marketing", "Marketing", 0.05, 1, "Group"),
    ("old-projects", "Old Projects", 0.05, 0, "Site Page Publishing"),
    ("intranet", "Staff Intranet", 0.03, 0, "Site Page Publishing"),
]


def mailbox_limits(alias: str, kind: str) -> dict:
    """What a shared mailbox may receive, and from whom: accounts takes big attachments, rooms only bookings from
    inside."""
    limits = dict(exchangedata.LIMITS)
    if alias == "accounts":
        limits["MaxReceiveSize"] = "150 MB (157,286,400 bytes)"
    if kind == "RoomMailbox":
        limits["RequireSenderAuthenticationEnabled"] = True
    return limits


OFFICE_SITES = [
    ("clients", "Clients", 0.44, 4, "Group"),
    ("finance", "Finance", 0.22, 2, "Group"),
    ("operations", "Operations", 0.16, 1, "Group"),
    ("marketing", "Marketing", 0.10, 0, "Group"),
    ("intranet", "Staff Intranet", 0.08, 0, "Site Page Publishing"),
]
FOLDERS = {
    "imaging": ["X-rays 2019", "X-rays 2020", "CBCT scans", "Intraoral photos", "Referral images"],
    "patient-records": ["Consent forms", "Treatment plans", "Lab dockets", "Correspondence"],
    "practice": ["Rotas", "Policies", "Compliance", "Equipment manuals"],
    "clients": ["Client files", "Engagement letters", "Year end", "Payroll"],
}


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _upn(t: dict, who: str) -> str:
    return f"{_local(t['people'][who])}@{t['base']}.{t['tld']}"


SHARED_MAILBOXES = (  # id, alias, display name, kind, size in GB
    ("u7", "info", "Info", "SharedMailbox", 6.4),
    ("x-rec", "reception", "Reception", "SharedMailbox", 18.9),
    ("x-acc", "accounts", "Accounts", "SharedMailbox", 44.8),
    ("x-room", "boardroom", "Boardroom", "RoomMailbox", 0.1),
)


def exchange(t: dict, users: list[dict], first: bool, rng: random.Random) -> dict:
    """Get-* results for every licensed account plus shared mailboxes: forwarding, delegates, sizes, protocols,
    holds (a few mailboxes on litigation hold or an eDiscovery hold, the leaver on neither)."""
    domain, quota = f"{t['base']}.{t['tld']}", "49.5 GB (53,150,220,288 bytes)"
    boxes, stats, cas, perms, send_as = [], {}, [], {}, []
    people = [u for u in users if u["userType"] == "Member" and u.get("assignedLicenses")]
    forwards = 0 if first else t.get("forwards", 0)
    for i, u in enumerate(people):
        guid, upn = f"g-{u['id']}", u["userPrincipalName"]
        box = {
            "ExternalDirectoryObjectId": u["id"],
            "Guid": guid,
            "UserPrincipalName": upn,
            "PrimarySmtpAddress": upn,
            "DisplayName": u["displayName"],
            "Name": u["id"],
            "Alias": upn.split("@")[0],
            "RecipientTypeDetails": "UserMailbox",
            **exchangedata.LIMITS,
            "GrantSendOnBehalfTo": [],
            "ProhibitSendQuota": quota,
            "ArchiveStatus": "Active" if i % 4 == 0 else "None",
            "LitigationHoldEnabled": i % 9 == 4 and u["id"] != "u2",
            # An eDiscovery hold names the mailbox; retention policies for everyone are the organisation's.
            "InPlaceHolds": [f"UniH{zlib.crc32(u['id'].encode()):032x}"] if i % 13 == 7 and u["id"] != "u2" else [],
        }
        if u["id"] == "u1":
            box.update(
                ForwardingSmtpAddress=f"smtp:{upn.split('@')[0]}@homemail.example", DeliverToMailboxAndForward=True
            )
        elif forwards and i % 11 == 6:
            forwards -= 1
            box.update(
                ForwardingSmtpAddress=f"smtp:{upn.split('@')[0]}@homemail.example", DeliverToMailboxAndForward=False
            )
        boxes.append(box)
        rng.uniform(1.5, 32)  # still drawn, so everything drawn after it stays the same
        # Each mailbox's own size, the same in both collections: the shared generator is at a different point by
        # then, since two people join in between.
        size = 47.2 if i == 3 else 45.6 if i == 9 else random.Random(t["name"] + u["id"]).uniform(1.5, 32)  # noqa: S311
        if first:  # five weeks earlier: mailboxes grow, a few fast
            size *= 0.93 if i == 3 else 0.97 if i == 9 else 0.86 + zlib.crc32(u["id"].encode()) % 14 / 100
        stats[guid] = [
            {
                "TotalItemSize": f"{size:.1f} GB ({int(size * GB):,} bytes)",
                "TotalDeletedItemSize": f"{size / 20:.1f} GB ({int(size * GB / 20):,} bytes)",
                "ItemCount": int(size * 2400),
            }
        ]
        perms[guid] = [{"User": "NT AUTHORITY\\SELF", "AccessRights": ["FullAccess"], "IsInherited": False}]
        cas.append(
            {
                "ExternalDirectoryObjectId": u["id"],
                "Guid": guid,
                "PrimarySmtpAddress": upn,
                "SmtpClientAuthenticationDisabled": None if i % 8 == 1 else True,
                "PopEnabled": i % 10 == 3,
                "ImapEnabled": i % 5 == 2,
                "MAPIEnabled": True,
                "OWAEnabled": True,
                "ActiveSyncEnabled": i % 6 != 4,
                "EwsEnabled": True,
            }
        )
    staff_upns = [u["userPrincipalName"] for u in people if u["id"].startswith("d") and u["accountEnabled"]]
    for sid, alias, display, kind, size in SHARED_MAILBOXES:
        guid, addr = f"g-{sid}", f"{alias}@{domain}"
        boxes.append(
            {
                "ExternalDirectoryObjectId": sid,
                "Guid": guid,
                "UserPrincipalName": addr,
                "PrimarySmtpAddress": addr,
                "DisplayName": display,
                "Name": display,
                "Alias": alias,
                "RecipientTypeDetails": kind,
                "ProhibitSendQuota": quota,
                "GrantSendOnBehalfTo": [t["people"]["ann"]] if alias == "info" else [],
                "LitigationHoldEnabled": alias == "accounts",
                "InPlaceHolds": [],
                **mailbox_limits(alias, kind),
            }
        )
        stats[guid] = [
            {
                "TotalItemSize": f"{size:.1f} GB ({int(size * GB):,} bytes)",
                "TotalDeletedItemSize": "0 B (0 bytes)",
                "ItemCount": int(size * 3000),
            }
        ]
        if kind == "RoomMailbox":
            continue
        who = [_upn(t, "ann")] + rng.sample(staff_upns, 3)
        if alias == "accounts":  # a leaver and an outsider still have access
            who += [_upn(t, "bob"), "sam.carter@consultants.example"]
        perms[guid] = [{"User": w, "AccessRights": ["FullAccess"], "IsInherited": False} for w in who]
        send_as += [{"Identity": display, "Trustee": w, "AccessRights": ["SendAs"]} for w in who[:2]]
        cas.append(
            {
                "ExternalDirectoryObjectId": sid,
                "Guid": guid,
                "PrimarySmtpAddress": addr,
                "SmtpClientAuthenticationDisabled": None if alias in ("reception", "info") else True,
                "PopEnabled": alias == "info",
                "ImapEnabled": alias == "info",
                "MAPIEnabled": True,
                "OWAEnabled": True,
                "ActiveSyncEnabled": False,
                "EwsEnabled": True,
            }
        )
    return {
        **graphdata.EXCHANGE,
        "Get-AcceptedDomain": [{"DomainName": domain, "DomainType": "Authoritative", "Default": True}],
        "Get-OrganizationConfig": organisation(t),
        "Get-Mailbox": boxes,
        "Get-MailboxPermission": perms,
        "Get-MailboxStatistics": stats,
        "Get-CASMailbox": cas,
        "Get-RecipientPermission": send_as,
    }


def organisation(t: dict):
    """Get-OrganizationConfig: Contoso has turned Exchange Web Services off, the others allow a few apps to use it,
    a list Exchange only gives when asked for it by name."""
    on = t["base"] != "contoso"
    row = {**graphdata.EXCHANGE["Get-OrganizationConfig"][0], "InPlaceHolds": [], "EwsEnabled": on}
    listed = row | {"EwsAllowedAppIDs": "app-evil,app-zoom" if t["base"] == "fabrikam" else "app-evil"}
    return lambda asked: [listed if asked else row]


def inbox_rules(users: list[dict]) -> dict:
    rules = dict(graphdata.INBOX_RULES)
    for i, u in enumerate(u for u in users if u["id"].startswith("d")):
        if i % 4 == 1:
            rules[u["id"]] = [
                {
                    "id": f"r-{u['id']}",
                    "displayName": "Newsletters",
                    "isEnabled": True,
                    "sequence": 1,
                    "conditions": {"senderContains": ["newsletter"]},
                    "actions": {"moveToFolder": "fid-news", "stopProcessingRules": False},
                }
            ]
        if i == 7:
            rules[u["id"]] = [
                {
                    "id": f"r-{u['id']}-fwd",
                    "displayName": "Invoices to bookkeeper",
                    "isEnabled": True,
                    "sequence": 1,
                    "conditions": {"subjectContains": ["invoice"]},
                    "actions": {"forwardTo": [{"emailAddress": {"address": "bookkeeping@ledgerline.example"}}]},
                }
            ]
    return rules


def _ts(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%S.0000000Z")


def mail_extras(t: dict, users: list[dict], now: datetime, rng: random.Random) -> dict:
    """Get-* results for phones syncing mail and distribution lists, with a message trace of the last 10 days and
    Microsoft's top spam and phishing recipients."""
    domain = f"{t['base']}.{t['tld']}"
    people = [u for u in users if u["userType"] == "Member" and u.get("assignedLicenses")]
    devices, stats = [], {}
    for i, u in enumerate(people):
        owned = []
        if rng.random() < 0.75 or u["id"] in ("u1", "u2"):
            outlook = rng.random() < 0.6
            model, os_name = rng.choice(
                [
                    ("iPhone 15", "iOS 17.6.1 21G93"),
                    ("iPhone 14", "iOS 17.5.1 21F90"),
                    ("SM-S918B", "Android 14"),
                    ("Pixel 8", "Android 14"),
                ]
            )
            synced = now - timedelta(
                days=2 if u["id"] == "u2" else rng.choice([0, 0, 0, 1, 2, 4]), hours=rng.randint(0, 8)
            )
            owned.append((model, os_name, "Outlook" if outlook else "EAS", synced, "Allowed"))
        if i % 6 == 2:  # an old phone nobody removed
            owned.append(("iPhone 11", "iOS 15.7 19H12", "EAS", now - timedelta(days=rng.randint(120, 400)), "Allowed"))
        if i == 9:
            owned.append(("SM-A546B", "Android 13", "EAS", None, "Quarantined"))
        for n, (model, os_name, client, synced, access) in enumerate(owned):
            device_id = f"{zlib.crc32((u['id'] + model + str(n)).encode()):08X}"
            first_sync = (synced or now) - timedelta(days=rng.randint(60, 700))
            identity = f"{u['id']}\\ExchangeActiveSyncDevices\\{model.split()[0]}§{device_id}"
            devices.append(
                {
                    "DeviceId": device_id,
                    "DeviceModel": model,
                    "DeviceType": model.split()[0],
                    "DeviceOS": os_name,
                    "FriendlyName": "",
                    "ClientType": client,
                    "DeviceAccessState": access,
                    "DeviceAccessStateReason": "Global",
                    "FirstSyncTime": first_sync.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "IsManaged": False,
                    "Identity": identity,
                    "Guid": f"dev-{device_id}",
                }
            )
            stats.setdefault(f"g-{u['id']}", []).append(
                {
                    "Identity": identity,
                    "Guid": f"dev-{device_id}",
                    "LastSuccessSync": _ts(synced) if synced else None,
                    "LastSyncAttemptTime": _ts(synced) if synced else None,
                    "Status": "DeviceOk",
                }
            )

    staff = [u["userPrincipalName"] for u in people if u["accountEnabled"]]
    lists = [
        ("All staff", "allstaff", "ann", staff, False, 40),
        ("Sales team", "salesteam", "bob", rng.sample(staff, min(6, len(staff))), False, 8),
        ("Accounts", "accountsteam", "ann", rng.sample(staff, min(3, len(staff))) + ["external"], False, 12),
        ("Website enquiries", "enquiries", "ann", rng.sample(staff, min(4, len(staff))), True, 25),
        ("Christmas party 2023", "xmas2023", None, rng.sample(staff, min(9, len(staff))), False, 0),
        ("Old projects", "oldprojects", None, [], False, 0),
        # Also an Entra group (m1 in the fixtures), so its page joins Exchange's list to the directory's group.
        ("Finance alerts", "finance-alerts", "ann", rng.sample(staff, min(4, len(staff))), False, 6),
    ]
    groups, members, trace = [], {}, []
    for n, (name, alias, owner, who, outside, per_10_days) in enumerate(lists):
        address = f"{alias}@{domain}"
        security = name == "Finance alerts"
        groups.append(
            {
                "Name": name,
                "DisplayName": name,
                "PrimarySmtpAddress": address,
                "Guid": f"dl-{n}",
                "ExternalDirectoryObjectId": "m1" if security else f"dl-{n}",
                "RecipientTypeDetails": "MailUniversalSecurityGroup" if security else "MailUniversalDistributionGroup",
                "ManagedBy": [{"ann": "u1", "bob": "u2"}[owner]] if owner else [],
                "RequireSenderAuthenticationEnabled": not outside,
                "HiddenFromAddressListsEnabled": security,  # for alerts, not for people to pick from the address book
                "IsDirSynced": False,
                "WhenCreatedUTC": (now - timedelta(days=200 + 90 * n)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )
        members[f"dl-{n}"] = [
            {
                "DisplayName": "Ledgerline Bookkeeping",
                "PrimarySmtpAddress": "team@ledgerline.example",
                "RecipientTypeDetails": "MailContact",
            }
            if m == "external"
            else {
                "DisplayName": m.split("@")[0].replace(".", " ").title(),
                "PrimarySmtpAddress": m,
                "RecipientTypeDetails": "UserMailbox",
            }
            for m in who
        ]
        for _ in range(per_10_days):
            received = now - timedelta(hours=2 + rng.uniform(0, 236))
            trace.append({"RecipientAddress": address, "Received": _ts(received), "Status": "Expanded"})

    # Everyday mail for the mail flow report: about a dozen messages per person over ten days, mostly coming in.
    senders = ["news@supplierhub.example", "billing@courier.example", "hello@events.example", "offers@deals.example"]
    partners = ["team@ledgerline.example", "orders@supplierhub.example", "info@clientco.example", "old@gone.example"]
    flow = []
    for _ in range(len(staff) * 12):
        received, who, roll = _ts(now - timedelta(hours=1.5 + rng.uniform(0, 238))), rng.choice(staff), rng.random()
        if roll < 0.55:
            status = rng.choices(["Delivered", "FilteredAsSpam", "Quarantined", "Failed"], [88, 8, 3, 1])[0]
            flow.append({"SenderAddress": rng.choice(senders), "RecipientAddress": who, "Status": status})
        elif roll < 0.8:
            partner = rng.choice(partners)
            status = "Failed" if partner.endswith("gone.example") else "Delivered"
            flow.append({"SenderAddress": who, "RecipientAddress": partner, "Status": status})
        else:
            flow.append({"SenderAddress": who, "RecipientAddress": rng.choice(staff), "Status": "Delivered"})
        flow[-1]["Received"] = received
    targets = rng.sample(staff, min(6, len(staff)))
    top = {
        "TopSpamRecipient": [{"C1": a, "C2": 60 // (n + 1) + rng.randint(0, 4)} for n, a in enumerate(targets)],
        "TopPhishRecipient": [{"C1": a, "C2": 4 - n} for n, a in enumerate(targets[:3])],
    }
    return {
        "Get-MobileDevice": devices,
        "Get-MobileDeviceStatistics": stats,
        "Get-DistributionGroup": groups,
        "Get-DistributionGroupMember": members,
        **exchange_admins(
            {
                group: [(u["id"], u["displayName"], u["userPrincipalName"]) for u in people[a:b]]
                for group, a, b in (("Discovery Management", 0, 1), ("Recipient Management", 3, 5))
                if t.get("forwards")
            }
        ),
        "Get-MessageTraceV2": mailflowdata.message_trace(trace, flow),
        "Get-MailTrafficSummaryReport": mailflowdata.traffic_summary(top),
        "Get-QuarantineMessage": quarantinedata.quarantine(quarantined(t, staff, targets)),
        **threats(t, staff, now),
    }


def exchange_admins(added: dict[str, list[tuple[str, str, str]]]) -> dict:
    """Exchange's own admin groups. ``added`` is who was put in each of them there, as (ID, name, address): the rest
    are empty, and Organization Management holds only what Exchange takes from Entra ID."""
    in_step = "TenantAdmins_-318204417"
    roles = {
        "Organization Management": ["Mail Recipients", "Transport Rules", "Role Management"],
        "Recipient Management": ["Mail Recipients", "Distribution Groups", "Move Mailboxes"],
        "Discovery Management": ["Legal Hold", "Mailbox Search"],
        "Compliance Management": ["Data Loss Prevention", "Retention Management"],
        "Help Desk": ["User Options", "View-Only Recipients"],
        "View-Only Organization Management": ["View-Only Configuration", "View-Only Recipients"],
    }
    members = {
        f"rg-{name}": [exchangedata._role_member(uid, who, address) for uid, who, address in added.get(name, [])]
        for name in roles
    }
    members["rg-Organization Management"].append(exchangedata._role_member("", in_step, kind="RoleGroup"))
    return {
        "Get-RoleGroup": [
            exchangedata._role_group(f"rg-{name}", name, [m["Name"] for m in members[f"rg-{name}"]], allowed)
            for name, allowed in roles.items()
        ]
        + [exchangedata._role_group("rg-entra", in_step, ["bg"], [])],
        "Get-RoleGroupMember": members,
    }


def quarantined(t: dict, staff: list[str], targets: list[str]) -> list[dict]:
    """A month of quarantined mail for the quarantine report: mostly spam, phishing aimed at the same few people
    as the top recipients, two requests nobody has answered and one phishing message somebody released."""
    rng = random.Random(t["name"] + "quarantine")  # noqa: S311 (its own, so everything drawn after it stays the same)
    phishers = ["accounts@paypa1-billing.example", "it-desk@passw0rd-reset.example", "ceo@quick-favour.example"]
    junk = ["offers@deals.example", "win@prizes.example", "seo@rankings.example"]
    held = []
    for _ in range(len(staff) * 2):
        kind = rng.choices(["Spam", "Bulk", "High Confidence Phish", "Phish", "Malware"], [40, 15, 20, 20, 5])[0]
        spam = kind in ("Spam", "Bulk")
        who = rng.choice(staff if spam else [t for n, t in enumerate(targets) for _ in range(len(targets) - n)])
        sender = rng.choice(junk if spam else phishers)
        held.append(quarantinedata.message(len(held), who, kind, rng.uniform(0.1, 29.5), sender=sender))
    asked = [("Bulk", "tickets@events.example"), ("Phish", "invoices@supplierhub.example")]
    for n, (kind, sender) in enumerate(asked):
        who = rng.choice(staff)
        held.append(quarantinedata.message(len(held), who, kind, 0.6 + n, "REQUESTED", sender=sender))
    held.append(quarantinedata.message(len(held), targets[0], "Phish", 6.3, "RELEASED", sender=phishers[0]))
    held.append(quarantinedata.message(len(held), staff[0], "High Confidence Phish", 8.2, "DENIED", sender=phishers[1]))
    return held


def caught(rng: random.Random, staff: int, now: datetime, defender: bool, busy: float = 1) -> list[dict]:
    """90 days of phishing, malware and spam caught and mail let through for ``staff`` people, with more kinds of
    check when the client has Defender for Office 365."""
    data = emailthreatsdata
    checks = {  # kind of check: how often it's the one that catches the message
        "Phish": {
            "Advanced filter": 30,
            "Spoof external domain": 22,
            "Spoof DMARC": 14,
            "URL malicious reputation": 18,
            "Impersonation brand": 8,
            **({"URL detonation": 12, "Impersonation user": 9, "Campaign": 7} if defender else {}),
        },
        "Malware": {"Anti-malware engine": 6, "File reputation": 3, **({"File detonation": 4} if defender else {})},
        "Spam": {
            "Advanced filter": 30,
            "Bulk": 24,
            "IP reputation": 14,
            "General filter": 9,
            "Fingerprint matching": 8,
        },
    }
    rows = []
    for back in range(90):
        quiet = 0.35 if (now - timedelta(days=back)).weekday() >= 5 else 1
        rows += data.passed([back], round(staff * 9 * quiet * rng.uniform(0.8, 1.2)))
        found = Counter()
        for verdict, share in (("Phish", 0.035), ("Malware", 0.004), ("Spam", 0.11)):
            expected = staff * share * busy * quiet * rng.uniform(0.4, 1.6)
            for _ in range(int(expected) + (rng.random() < expected % 1)):
                found[rng.choices(list(checks[verdict]), list(checks[verdict].values()))[0], verdict] += 1
        rows += [data.threat(back, check, verdict, n) for (check, verdict), n in found.items()]
    return rows


def threats(t: dict, staff: list[str], now: datetime) -> dict:
    """Get-* results for what email protection stopped: 90 days of phishing, malware and spam, quieter at weekends,
    and for each client the settings below Microsoft's presets that fit its policies in ``mail_protection`` and what
    its allow list lets in. Contoso has Defender for Office 365, so more kinds of check and a week of link clicks."""
    data = emailthreatsdata
    rng = random.Random(t["name"] + "threats")  # noqa: S311 (its own, so everything drawn after it stays the same)
    defender = bool(t.get("phishing"))
    caught_mail = caught(rng, len(staff), now, defender)
    spam, phish, malware = (
        ("Anti-Spam", "Default"),
        ("Anti-Phishing", "Office365 AntiPhish Default"),
        ("Anti-Malware", "Default"),
    )
    everyone = str(len(staff))

    def gap(policy: tuple[str, str], setting: str, current: str, wanted: str, about: str) -> dict:
        return data.gap(*policy, setting, current, wanted, everyone, about)

    bulk = "How much marketing mail gets through: a lower number lets in less"
    standard = [gap(spam, "Bulk email threshold", "7", "6", bulk)]
    strict = [
        gap(spam, "Bulk email threshold", "7", "5", bulk),
        gap(spam, "Spam detection action", "MoveToJmf", "Quarantine", "Where a message judged to be spam goes"),
        gap(spam, "Bulk detection action", "MoveToJmf", "Quarantine", "Where marketing mail over the limit goes"),
    ]
    if t["base"] == "fabrikam":
        weak = [
            gap(phish, "Honor DMARC record policy", "False", "True", "Do as a faked domain's owner asks with the mail"),
            gap(malware, "Enable the common attachments filter", "False", "True", "Hold risky kinds of attachment"),
        ]
        standard, strict = standard + weak, strict + weak

    def entry(value: str, action: str = "Allow", **more) -> dict:
        return data.entry(value, action, ModifiedBy=f"harbourit@{t['base']}.onmicrosoft.com", **more)

    allowed = {
        "northwindtraders": {
            "Sender": [
                entry("supplierhub.example", Notes="Invoices kept landing in Junk", LastUsedDate=_iso(now)),
                entry("offers@deals.example", "Block"),
            ],
        },
        "fabrikam": {
            "Sender": [
                entry("labpartners.example"),
                entry("results@dentlab-uk.example", expires=21, Notes="Lab results, until their DMARC is fixed"),
            ],
        },
    }.get(
        t["base"],
        {
            "Sender": [entry("accounts@paypa1-billing.example", "Block")],
            "Url": [entry("events.example/tickets", RemoveAfter=45, LastUsedDate=_iso(now - timedelta(days=9)))],
        },
    )
    clicks = [data.click(0, staff[3 % len(staff)], "Blocked", "paypa1-billing.example")] if defender else []
    safe = ("Allowed", len(staff) * 38, len(staff))
    totals = [safe, ("Blocked", 6, 5), ("ClickedEvenBlocked", 1, 1), ("ClickedDuringScan", 1, 1)]
    return {
        "Get-MailTrafficATPReport": data.threats(caught_mail),
        # The same time in both collections, so it's one click and not two.
        "Get-SafeLinksDetailReport": data.clicks([{**c, "ClickTime": _iso(now - timedelta(days=2.2))} for c in clicks]),
        "Get-SafeLinksAggregateReport": data.totals([data.total(*row) for row in totals]),
        "Get-ConfigAnalyzerPolicyRecommendation": data.settings(standard, strict),
        "Get-TenantAllowBlockListItems": data.lists(**allowed),
    }


def click_history(db, tenant_id: int, now: datetime, given: list[dict] | None = None, days: int = 89) -> None:
    """Pretend link clicks have been read nightly for 90 days, not only the week Microsoft lists: they're added to
    the last collection, and the next one carries them on. Only for a client whose clicks were read at all.
    ``given`` is the clicks as Microsoft lists them, instead of the usual few, and ``days`` how far back they were
    read."""
    from officesentry.collectors.email_threats import click_of
    from officesentry.snapshot import TenantSnapshot

    run = store.latest_run(db, tenant_id, "email_threats")
    status = next(iter(store.run_objects(db, run["id"], "email_threats_status")), {}) if run else {}
    if (status.get("parts") or {}).get("clicks") != "read":
        return
    clicks = {c["_id"]: c for c in store.run_objects(db, run["id"], "link_click")}
    snap = TenantSnapshot(db, store.get_tenant(db, tenant_id))
    people = sorted(
        u["userPrincipalName"]
        for u in snap.objects("users", "user") or []
        if u.get("accountEnabled") is not False and u.get("userType") != "Guest" and u.get("licensed")
    )
    clicks |= dict(c for c in map(click_of, given or []) if c)
    rng = random.Random(f"clicks-{tenant_id}")  # noqa: S311 (demo data, not security)
    for n, (back, outcome, domain, app) in enumerate(
        ()
        if given is not None
        else (
            (11.3, "blocked", "passw0rd-reset.example", "Email Client"),
            (19.1, "went_past", "passw0rd-reset.example", "Email Client"),
            (26.4, "blocked", "quick-favour.example", "Teams"),
            (38.2, "during_scan", "prizes.example", "Email Client"),
            (47.0, "blocked", "paypa1-billing.example", "OfficeDocs"),
            (63.6, "blocked", "prizes.example", "Email Client"),
            (71.9, "blocked", "passw0rd-reset.example", "Email Client"),
        )
    ):
        at = _iso(now - timedelta(days=back))
        clicks[f"demo-{n}"] = {
            "person": rng.choice(people),
            "at": at,
            "outcome": outcome,
            "byAdmin": False,
            "app": app,
            "domain": domain,
        }
    status["clickDays"] = [(now - timedelta(days=back)).date().isoformat() for back in range(days, 0, -1)]
    for kind, rows in (("link_click", clicks), ("email_threats_status", {"status": status})):
        db.execute("DELETE FROM objects WHERE run_id = ? AND kind = ?", (run["id"], kind))
        store.add_objects(
            db, run["id"], kind, [(k, {f: v for f, v in o.items() if f[0] != "_"}) for k, o in sorted(rows.items())]
        )


def mail_protection(t: dict, now: datetime) -> dict:
    """Get-* results for mail flow rules, connectors and the protection policies: Contoso is set up well (presets
    on, a filtering service with enhanced filtering), Northwind lets a supplier skip the spam filter, and
    Fabrikam copies mail to an outside archive, allows a free mail domain and has spoof protection half off."""
    base = t["base"]

    def day(days: int) -> str:
        return (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    rules = [
        {
            "Name": "Tag mail from outside",
            "Guid": f"{base}-tr-1",
            "State": "Enabled",
            "Mode": "Enforce",
            "Priority": 0,
            "FromScope": "NotInOrganization",
            "PrependSubject": "[EXTERNAL] ",
            "WhenChanged": day(420),
        }
    ]
    allowed: list[str] = []
    phish = {"EnableSpoofIntelligence": True, "HonorDmarcPolicy": True, "EnableUnauthenticatedSender": True}
    file_filter, presets, inbound, outbound = True, [], [], []
    if base == "northwindtraders":
        rules.append(
            {
                "Name": "Supplier invoices never junk",
                "Guid": f"{base}-tr-2",
                "State": "Enabled",
                "Mode": "Enforce",
                "Priority": 1,
                "SenderDomainIs": ["supplierhub.example"],
                "SetSCL": -1,
                "WhenChanged": day(300),
            }
        )
        allowed = ["supplierhub.example"]
    elif base == "fabrikam":
        rules += [
            {
                "Name": "Copy patient letters to archive",
                "Guid": f"{base}-tr-2",
                "State": "Enabled",
                "Mode": "Enforce",
                "Priority": 1,
                "SubjectContainsWords": ["Patient letter"],
                "BlindCopyTo": ["records@dentalarchive.example"],
                "WhenChanged": day(150),
            },
            {
                "Name": "Old disclaimer",
                "Guid": f"{base}-tr-3",
                "State": "Disabled",
                "Mode": "Enforce",
                "Priority": 2,
                "ApplyHtmlDisclaimerText": "<p>Confidential.</p>",
                "WhenChanged": day(900),
            },
        ]
        allowed = ["gmail.com", "labpartners.example"]
        phish["HonorDmarcPolicy"] = False
        file_filter = False
    else:
        presets = [{"Name": "Standard Preset Security Policy", "State": "Enabled", "Priority": 0}]
        inbound = [
            {
                "Name": "From mail filtering service",
                "Enabled": True,
                "ConnectorType": "Partner",
                "SenderDomains": ["smtp:*;1"],
                "SenderIPAddresses": ["198.51.100.20", "198.51.100.21"],
                "RequireTls": True,
                "RestrictDomainsToIPAddresses": True,
                "EFSkipIPs": ["198.51.100.20", "198.51.100.21"],
                "WhenChanged": day(500),
            }
        ]
        outbound = [
            {
                "Name": "To mail filtering service",
                "Enabled": True,
                "ConnectorType": "Partner",
                "RecipientDomains": ["*"],
                "SmartHosts": ["relay.mailfilter.example"],
                "UseMXRecord": False,
                "TlsSettings": "DomainValidation",
                "TlsDomain": "relay.mailfilter.example",
                "WhenChanged": day(500),
            }
        ]
    spam = {
        "Name": "Default",
        "IsDefault": True,
        "BulkThreshold": 7,
        "SpamAction": "MoveToJmf",
        "HighConfidenceSpamAction": "Quarantine",
        "PhishSpamAction": "Quarantine",
        "HighConfidencePhishAction": "Quarantine",
        "BulkSpamAction": "MoveToJmf",
        "AllowedSenderDomains": allowed,
        "SpamZapEnabled": True,
        "PhishZapEnabled": True,
        "WhenChanged": day(380),
    }
    return {
        "Get-TransportRule": rules,
        "Get-InboundConnector": inbound,
        "Get-OutboundConnector": outbound,
        "Get-HostedContentFilterPolicy": [spam],
        "Get-HostedContentFilterRule": [],
        "Get-AntiPhishPolicy": [
            {
                "Name": "Office365 AntiPhish Default",
                "IsDefault": True,
                "Enabled": True,
                **phish,
                "WhenChanged": day(380),
            }
        ],
        "Get-AntiPhishRule": [],
        "Get-MalwareFilterPolicy": [
            {
                "Name": "Default",
                "IsDefault": True,
                "EnableFileFilter": file_filter,
                "FileTypes": ["ace", "apk", "app", "cab", "dmg", "exe", "iso", "jar", "js", "msi", "ps1", "vbs"],
                "ZapEnabled": True,
                "WhenChanged": day(380),
            }
        ],
        "Get-MalwareFilterRule": [],
        "Get-EOPProtectionPolicyRule": presets,
    }


def purview(t: dict) -> dict:
    """Get-* results for the Data protection report. Contoso, a law firm, stops client data leaving and keeps it;
    Northwind has started, with its data loss policy still only testing; Fabrikam Dental has set nothing up."""
    data = purviewdata
    if t["base"] == "fabrikam":
        return {command: [] for command in data.ANSWERS} | {"Get-ProtectionAlert": data.ALERT_RULES[:1]}
    legal = t["base"] == "contoso"
    who = {"DisplayName": "Finance", "Name": f"finance@{t['base']}.{t['tld']}"}
    policies = [
        data.dlp_policy(
            data.CARDS,
            "Client and bank details" if legal else "Card and passport numbers",
            "Enable" if legal else "TestWithNotifications",
            ExchangeLocation=data.ALL,
            SharePointLocation=data.ALL,
            OneDriveLocation=data.ALL,
        )
    ]
    rules = [{**data.DLP_RULES[0], "ParentPolicyName": policies[0]["Name"]}]
    label_policies = [
        {**data.LABEL_POLICIES[0], "Settings": data.LABEL_POLICIES[0]["Settings"] if legal else []},
        {**data.LABEL_POLICIES[1], "ExchangeLocation": [who]},
    ]
    kept = [{**data.RETENTION_POLICIES[0], "Name": "Keep email for 7 years", "RestrictiveRetention": legal}]
    keep_rules = data.RETENTION_RULES[:1]
    if legal:
        everywhere = {"SharePointLocation": data.ALL, "OneDriveLocation": data.ALL}
        kept.append({**data.RETENTION_POLICIES[1], "Name": "Keep client files", **everywhere})
        keep_rules = data.RETENTION_RULES
    return {
        "Get-DlpCompliancePolicy": policies,
        "Get-DlpComplianceRule": rules,
        "Get-Label": data.LABELS if legal else data.LABELS[:3],
        "Get-LabelPolicy": label_policies if legal else label_policies[:1],
        "Get-AutoSensitivityLabelPolicy": [],
        "Get-RetentionCompliancePolicy": kept,
        "Get-RetentionComplianceRule": keep_rules,
        "Get-ComplianceTag": data.RETENTION_LABELS if legal else [],
        "Get-ProtectionAlert": [
            data.ALERT_RULES[0],
            {**data.ALERT_RULES[1], "Disabled": not legal, "NotifyUser": [_upn(t, "ann")]},
        ],
    }


def replies(t: dict, users: list[dict], now: datetime, first: bool) -> dict:
    """Automatic replies: one left on since the first collection, one on this week, one scheduled, a leaver's."""
    staff = [u for u in users if u["id"].startswith("d")]

    def on(text, audience="all", status="alwaysEnabled", start=None, end=None):
        when = lambda d: {"dateTime": (d or now).strftime("%Y-%m-%dT%H:00:00.0000000"), "timeZone": "UTC"}  # noqa: E731
        return {
            "status": status,
            "externalAudience": audience,
            "scheduledStartDateTime": when(start),
            "scheduledEndDateTime": when(end),
            "internalReplyMessage": f"<p>{text}</p>",
            "externalReplyMessage": f"<p>{text}</p>",
        }

    out = {staff[4]["id"]: on("I'm on leave until 2 September. For anything urgent please email the office.")}
    if not first and len(staff) > 13:  # scale_data.py's smallest tenants have fewer staff
        out[staff[10]["id"]] = on("I'm at a conference this week and will reply on Monday.", "contactsOnly")
        out[staff[13]["id"]] = on(
            "I'm on holiday from next Monday for two weeks.",
            status="scheduled",
            start=now + timedelta(days=4),
            end=now + timedelta(days=18),
        )
        out["u2"] = on(f"{t['people']['bob']} has left the company. Please contact {_upn(t, 'ann')} instead.")
    # Every other mailbox answers with replies turned off, as Graph does. The test mock answers 404 for a mailbox
    # it has no entry for, which would leave the collection partial and the report saying it checked 4 mailboxes.
    for u in users:
        out.setdefault(u["id"], {"status": "disabled"})
    for sid, *_ in SHARED_MAILBOXES:
        out.setdefault(sid, {"status": "disabled"})
    return out


def list_history(db, tenant_id: int, now: datetime) -> None:
    """Pretend the distribution lists have been watched for four months, so unused ones show as unused: busy lists
    get a few messages most days, the two old lists none."""
    from officesentry.snapshot import TenantSnapshot

    snap = TenantSnapshot(db, store.get_tenant(db, tenant_id))
    run = snap.runs.get("distribution_lists")
    if run is None:
        return
    rows = []
    for entry in store.run_objects(db, run["id"], "dl_activity"):
        address = entry.pop("_id")
        entry.pop("_kind", None)
        quiet = address.startswith(("xmas2023@", "oldprojects@"))
        rng = random.Random(address)  # noqa: S311 (demo data)
        if not quiet:
            for back in range(11, 90):
                if rng.random() < 0.6:
                    day = (now - timedelta(days=back)).date().isoformat()
                    entry["days"][day] = entry["days"].get(day, 0) + rng.randint(1, 4)
        else:
            entry["last"] = (now - timedelta(days=140 if address.startswith("xmas") else 400)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
        entry["days"] = dict(sorted(entry["days"].items()))
        entry["watchedFrom"] = (now - timedelta(days=120)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append((address, entry))
    db.execute("DELETE FROM objects WHERE run_id = ? AND kind = 'dl_activity'", (run["id"],))
    store.add_objects(db, run["id"], "dl_activity", rows)


def folders(rules: dict) -> dict:
    """Get-InboxRule's answer for the rules that move mail, which is where folder names come from."""
    names = {"fid-rss": "RSS Feeds", "fid-news": "Newsletters"}
    return {
        uid: [
            {"Name": r["displayName"], "RuleIdentity": i, "MoveToFolder": names[r["actions"]["moveToFolder"]]}
            for i, r in enumerate(rs)
            if r["actions"].get("moveToFolder")
        ]
        for uid, rs in rules.items()
    }


def recovery_keys(managed: list[dict]) -> list[dict]:
    """A saved BitLocker recovery key for each encrypted demo PC, except every seventh, whose key was never
    saved (the Devices report flags those)."""
    keys = list(devicedata.RECOVERY_KEYS)
    for i, d in enumerate(m for m in managed if m["id"].startswith("md-d") and m["isEncrypted"]):
        if i % 7 != 3:
            keys.append(
                {
                    "id": f"key-{d['id']}",
                    "createdDateTime": d["enrolledDateTime"],
                    "deviceId": d["azureADDeviceId"],
                    "volumeType": "1",
                }
            )
    return keys


def laps_backups(entra: list[dict]) -> list[dict]:
    """A Windows LAPS backup for each demo PC, except every eighth, whose password isn't backed up (the Devices
    report flags those)."""
    backups = list(devicedata.LAPS_BACKUPS)
    for i, d in enumerate(e for e in entra if e["id"].startswith("ed-d")):
        if i % 8 != 5:
            backups.append(
                {
                    "id": d["deviceId"],
                    "deviceName": d["displayName"],
                    "lastBackupDateTime": devicedata.days_ago(i % 30),
                    "refreshDateTime": devicedata.days_ago(i % 30 - 30),
                }
            )
    return backups


def compliance_fails(system: str, version: str, encrypted: bool, seen: float, n: int) -> list[tuple[str, str]]:
    """Which compliance settings a device that isn't compliant fails: what's plainly wrong, else one of a few."""
    policy = {"Windows": "Windows10CompliancePolicy", "macOS": "macOSCompliancePolicy"}.get(
        system, "IosCompliancePolicy"
    )
    found = []
    if not encrypted:
        found.append(f"{policy}.{'BitLockerEnabled' if system == 'Windows' else 'StorageRequireEncryption'}")
    if version.startswith("10.0.19045"):
        found.append(f"{policy}.OsMinimumVersion")
    if seen > 30:
        found.append("DefaultDeviceCompliancePolicy.RequireRemainContact")
    others = ("SecureBootEnabled", "ActiveFirewallRequired", "PasswordMinimumLength")
    return [(s, "nonCompliant") for s in found or [f"{policy}.{others[n % 3]}"]]


def failing(managed: list[dict], now: datetime) -> dict[str, list[tuple[str, str]]]:
    """``compliance_fails`` of the devices ``devices`` made that aren't compliant."""
    out = {}
    for d in managed:
        if d["id"].startswith("md-d") and d["complianceState"] == "noncompliant":
            seen = (now - datetime.fromisoformat(d["lastSyncDateTime"].replace("Z", "+00:00"))).days
            out[d["id"]] = compliance_fails(d["operatingSystem"], d["osVersion"], d["isEncrypted"], seen, 0)
    return out


def certificate_age(seen: float, n: int) -> float:
    """How long ago a device's management certificate ran out: ahead, unless it stopped checking in as it was due."""
    return seen - 21 if seen > 30 and n % 2 else -(45 + n)


def devices(users: list[dict], rng: random.Random) -> tuple[list[dict], list[dict]]:
    """A Windows PC per person: mostly current builds, a few on Windows 10, some not checking in or unencrypted."""
    entra, managed = list(devicedata.ENTRA_DEVICES), list(devicedata.MANAGED_DEVICES)
    builds = ["10.0.26200.6899", "10.0.26100.6584", "10.0.26200.6584", "10.0.26100.4946", "10.0.19045.6332"]
    models = [
        ("Dell", "Latitude 7450"),
        ("Lenovo", "ThinkPad T14 Gen 5"),
        ("HP", "EliteBook 840 G10"),
        ("Microsoft", "Surface Laptop 6"),
        ("Dell", "OptiPlex 7010"),
    ]
    for i, u in enumerate(u for u in users if u["id"].startswith("d") and u["accountEnabled"]):
        name = f"{'DESK' if i % 3 == 0 else 'LAPTOP'}-{u['displayName'].split()[-1].upper()[:8]}{i:02d}"
        build = builds[4 if i % 9 == 4 else rng.randrange(4)]
        sync = 38 if i % 13 == 12 else 0
        healthy = i % 11 != 7
        make, model = models[i % len(models)]
        entra.append(
            {
                "id": f"ed-{u['id']}",
                "deviceId": f"dev-{u['id']}",
                "displayName": name,
                "operatingSystem": "Windows",
                "operatingSystemVersion": build,
                "trustType": "AzureAd",
                "isManaged": True,
                "isCompliant": healthy and not sync,
                "accountEnabled": True,
                "approximateLastSignInDateTime": devicedata.days_ago(sync + rng.randint(0, 2)),
                "registrationDateTime": devicedata.days_ago(200 + 30 * i),
            }
        )
        managed.append(
            {
                "id": f"md-{u['id']}",
                "deviceName": name,
                "operatingSystem": "Windows",
                "osVersion": build,
                "complianceState": "compliant" if healthy and not sync else "noncompliant",
                "isEncrypted": healthy,
                "lastSyncDateTime": devicedata.days_ago(sync),
                "managementCertificateExpirationDate": devicedata.days_ago(round(certificate_age(sync, 7 * i))),
                "enrolledDateTime": devicedata.days_ago(200 + 30 * i),
                "userPrincipalName": u["userPrincipalName"],
                "managedDeviceOwnerType": "company",
                "manufacturer": make,
                "model": model,
                "jailBroken": "Unknown",
                "azureADDeviceId": f"dev-{u['id']}",
            }
        )
    return entra, managed


def autopilot(t: dict, managed: list[dict]) -> dict:
    """The newer laptops registered with Autopilot, a few of them bought and never set up, and who may enrol.
    The client that takes security most seriously keeps personal devices out."""
    rng = random.Random(t["name"] + "autopilot")  # noqa: S311 (demo data, not security)

    def serial() -> str:
        return "".join(rng.choice("0123456789BCDFGHJKLMNPQRSTVWXYZ") for _ in range(7))

    laptops = [d for d in managed if (d.get("deviceName") or "").startswith("LAPTOP-") and d.get("manufacturer")]
    computers = [
        autopilotdata.computer(
            f"ap-{d['id']}",
            serial(),
            "enrolled",
            managed=d["id"],
            contact=0,
            user=d["userPrincipalName"],
            make=d["manufacturer"],
            model=d["model"],
        )
        for d in laptops[::2]
    ]
    for n, (state, contact) in enumerate(
        [("notContacted", None)] * (4 if t["staff"] > 40 else 2) + [("notContacted", 210), ("failed", 6)]
    ):
        computers.append(
            autopilotdata.computer(
                f"ap-spare-{n}", serial(), state, contact=contact, make="Dell", model="Latitude 7450"
            )
        )
    default = autopilotdata.DEFAULT
    if t.get("p2"):
        closed = {k: {**v, "personalDeviceEnrollmentBlocked": True} for k, v in default.items() if isinstance(v, dict)}
        default = {**default, **closed}
    return {"COMPUTERS": computers, "POLICIES": [default, *autopilotdata.POLICIES[1:]]}


def deadlines(t: dict) -> dict:
    """What Microsoft deadlines and Coming up show beside the rest: Apple's certificate and tokens in Intune, what
    activating each admin role asks for, and whether a group on the old memberOf rule was moved. Fabrikam has the
    certificate nobody renewed; Contoso, with Entra ID P2, moved its group and needs approval for the top roles."""
    fabrikam, legal = t["base"] == "fabrikam", t["base"] == "contoso"
    account = f"devices@{t['base']}.{t['tld']}"
    apps = deadlinesdata.apps_token("vpp1", t["name"], 74 if fabrikam else 190)
    phones = deadlinesdata.enrolment_token("dep1", f"{t['name']} phones", 52 if legal else 230)
    top = ("Global Administrator", "Privileged Role Administrator", "Privileged Authentication Administrator")
    return {
        "APPLE_PUSH": deadlinesdata.push(16 if fabrikam else 140, account),
        "APPLE_APPS": [apps | {"appleId": account}],
        "APPLE_ENROLMENT": [phones | {"appleIdentifier": account}],
        "ROLE_POLICIES": [
            deadlinesdata.role_policy(
                rid,
                approval=name in top,
                lasts="PT4H" if name in top else "PT8H",
                # One nobody tightened when the others were set up.
                asks=("Justification",) if name == "Exchange Administrator" else deadlinesdata.ASKED,
            )
            for rid, name in ADMIN_ROLES.items()
        ],
        "GROUP_PRIORITY": {"s5": "Standard" if legal else "High"},
    }


def security_questions(rows: list[dict], t: dict) -> list[dict]:
    """The staff's MFA rows with security questions still set up for some at Fabrikam, a few with nothing else."""
    if t["base"] != "fabrikam":
        return rows
    return [
        {**r, "methodsRegistered": [*r["methodsRegistered"], "securityQuestion"]} if i % 6 == 1 else r
        for i, r in enumerate(rows)
    ]


def security_alerts(t: dict) -> dict:
    """Contoso also has Microsoft Purview, so its alerts include data loss and insider risk ones."""
    if t["base"] != "contoso":
        return {}
    who = [securitydata._user(_upn(t, "carol"))]
    kinds = (
        ("dlp-1", "Card numbers sent to someone outside", "medium", "dataLossPrevention", 2),
        ("dlp-2", "Client file shared with anyone with the link", "low", "dataLossPrevention", 5),
        ("irm-1", "Unusual number of files downloaded by a leaver", "medium", "microsoftInsiderRiskManagement", 3),
    )
    return {
        "alerts": securitydata.ALERTS
        + [
            securitydata._alert(i, title, severity, "new", source, devicedata.days_ago(days), evidence=who)
            for i, title, severity, source, days in kinds
        ]
    }


def _list_item(
    t: dict,
    now: datetime,
    ref: str,
    *,
    total: int,
    current: int | None = None,
    version: str = "1.0",
    folder: bool = False,
    files: int = 0,
    modified: int = 10,
    by: str | None = None,
) -> dict:
    fields = {
        "FileLeafRef": ref.rsplit("/", 1)[-1],
        "FileRef": ref,
        "FSObjType": "1" if folder else "0",
        "SMTotalSize": str(total),
        "SMTotalFileStreamSize": str(0 if folder else (total if current is None else current)),
        "SMTotalFileCount": str(files),
        "_UIVersionString": version,
    }
    who = by or _upn(t, "ann")
    name = next((n for k, n in t["people"].items() if _upn(t, k) == who), who)
    return {
        "id": str(zlib.crc32(ref.encode())),
        "webUrl": f"https://{tenant_name(t)}.sharepoint.com" + ref.replace(" ", "%20"),
        "lastModifiedDateTime": _iso(now - timedelta(days=modified, hours=4)),
        "lastModifiedBy": {"user": {"email": who, "displayName": name}},
        "fields": fields,
    }


def _library(t: dict, now: datetime, slug: str, size: int, authors: list[str], rng: random.Random) -> list[dict]:
    """Folders and files adding up to ``size``, by four ``authors`` and somebody who has left (Bob): big files nobody
    opens, files with long version histories."""
    root = f"/sites/{slug}/Shared Documents"
    left_us = _upn(t, "bob")

    def author(n: int, days: int) -> str:
        return left_us if days > 1500 or slug == "marketing" else authors[n % len(authors)]

    everyday = demo_files.everyday(slug)
    out = [
        _list_item(t, now, f"{root}/{path}", total=taken, modified=days, by=author(n, days))
        for n, (path, taken, days) in enumerate(everyday)
    ]
    left = size - sum(taken for _, taken, _ in everyday)
    left -= int(9.6 * GB) + 31 * GB if slug == "practice" else 0  # the two files added below
    folders = FOLDERS.get(slug, ["Projects", "Archive", "Templates", "Shared", "Scans"])
    for n, folder in enumerate(folders):
        part = left * (0.42 if n < len(folders) - 1 else 1.0)
        left -= part
        path = f"{root}/{folder}"
        out.append(
            _list_item(
                t, now, path, total=int(part), folder=True, files=rng.randint(400, 9000), modified=rng.randint(1, 60)
            )
        )
        files = (
            [("archive.zip", 0.18, "1.0", 900), ("export.pst", 0.07, "1.0", 1100)]
            if n % 2 == 0
            else [("tracker.xlsx", 0.04, "640.0", 2), ("planner.docx", 0.02, "212.0", 5)]
        )
        for suffix, share, version, age in files:
            total = int(part * share)
            current = total if version == "1.0" else max(int(total / float(version) * 3), 8 * MB)
            out.append(
                _list_item(
                    t,
                    now,
                    f"{path}/{folder} {suffix}",
                    total=total,
                    current=current,
                    version=version,
                    modified=age,
                    by=rng.choice(authors),
                )
            )
        # The rest of the folder: ordinary files, so the libraries add up to what the sites use.
        rest = part * (1 - sum(share for _, share, _, _ in files)) / 12
        for k in range(12):
            stem, ext = (("Scans", ".zip"), ("Photos", ".zip"), ("Recording", ".mp4"), ("Export", ".zip"))[k % 4]
            year = int(folder[-4:]) if folder[-4:].isdigit() else 2019 + k % 6
            name = f"{stem} {year}-{1 + k % 12:02d}{ext}"
            size = int(rest * (0.6 + 0.8 * k / 11))
            out.append(
                _list_item(
                    t,
                    now,
                    f"{path}/{name}",
                    total=size,
                    current=int(size * 0.93),
                    version=f"{2 + k % 5}.0",
                    modified=rng.randint(3, 1500),
                    by=rng.choice(authors),
                )
            )
    if slug == "practice":
        out.append(
            _list_item(
                t,
                now,
                f"{root}/Appointment book.xlsx",
                total=int(9.6 * GB),
                current=14 * MB,
                version="1184.0",
                modified=0,
                by=authors[1],
            )
        )
        out.append(_list_item(t, now, f"{root}/Practice database backup.bak", total=31 * GB, modified=820))
    return out


OUTSIDE_GUESTS = [
    "accounts@hollis-partners.example",
    "j.okafor@brightpath-consulting.example",
    "lab@dentlab-uk.example",
    "d.mason@mason-legal.example",
]
EVERYONE_BUT_GUESTS = "c:0-.f|rolemanager|spo-grid-all-users/3f1a9c2e-0000-4000-8000-000000000001"


def site_people(t: dict, users: list[dict], rng: random.Random) -> tuple[dict, dict]:
    """The people behind each SharePoint site, for the Site access report: a Microsoft 365 group per
    group-connected site (owners, members, guests), each site's hidden user list and what its default
    library grants. Realistic situations: a site whose only owner has left, sites with one owner, guests on
    the client-facing sites, and an intranet open to everyone in the organisation.

    The same people make up each site's SharePoint groups on SharePoint's own API, for the Site permissions
    report: a guest accountant in Finance's owners group, a group there that hides its members, libraries and a
    subsite with their own permissions, and the intranet open to everyone.

    Returns the group fixtures to add (``GROUPS``, ``OWNERS``, ``MEMBERS``) and the SharePoint fixtures
    (``USER_INFO``, ``ROOT_PERMISSIONS``, ``SP_REST``)."""
    domain = f"{t['base']}.{t['tld']}"
    staff = [u for u in users if u["userType"] == "Member" and u.get("accountEnabled") and u.get("assignedLicenses")]
    ann = next(u for u in users if u["displayName"] == t["people"]["ann"])
    bob = next(u for u in users if u["displayName"] == t["people"]["bob"])  # disabled: a leaver
    heads = [u for u in staff if str(u.get("jobTitle", "")).startswith("Head of")] or staff

    def person(u, admin=False):
        upn = u["userPrincipalName"]
        return {
            "id": str(zlib.crc32(f"{upn}".encode())),
            "contentType": {"name": "Person"},
            "fields": {
                "Title": u["displayName"],
                "EMail": upn,
                "Name": f"i:0#.f|membership|{upn}",
                "UserName": upn,
                "IsSiteAdmin": admin,
                "Deleted": False,
            },
        }

    def guest_row(address):
        login = f"i:0#.f|membership|{address.replace('@', '_')}#ext#@{tenant_name(t)}.onmicrosoft.com"
        name = address.split("@")[0].replace(".", " ").title()
        return {
            "id": str(zlib.crc32(address.encode())),
            "contentType": {"name": "Person"},
            "fields": {
                "Title": name,
                "EMail": address,
                "Name": login,
                "UserName": address,
                "IsSiteAdmin": False,
                "Deleted": False,
            },
        }

    def claim(login, title):
        return {
            "id": str(zlib.crc32(login.encode())),
            "contentType": {"name": "Person"},
            "fields": {
                "Title": title,
                "EMail": "",
                "Name": login,
                "UserName": "",
                "IsSiteAdmin": False,
                "Deleted": False,
            },
        }

    def sp_group(name):
        return {
            "id": str(zlib.crc32(name.encode())),
            "contentType": {"name": "SharePointGroup"},
            "fields": {
                "Title": name,
                "EMail": "",
                "Name": name,
                "UserName": "",
                "IsSiteAdmin": False,
                "Deleted": False,
            },
        }

    def member(u):
        return {
            "@odata.type": "#microsoft.graph.user",
            "id": u["id"],
            "displayName": u["displayName"],
            "userPrincipalName": u["userPrincipalName"],
            "mail": u.get("mail") or u["userPrincipalName"],
            "accountEnabled": u.get("accountEnabled", True),
            "userType": "Member",
        }

    def guest(address):
        return {
            "@odata.type": "#microsoft.graph.user",
            "id": "gx-" + re.sub(r"[^a-z0-9]", "", address.split("@")[0]),
            "userType": "Guest",
            "accountEnabled": True,
            "userPrincipalName": address.replace("@", "_") + f"#EXT#@{tenant_name(t)}.onmicrosoft.com",
            "mail": address,
        }

    def grant(name, role, **identity):
        who = identity or {"siteGroup": {"displayName": name, "id": str(zlib.crc32(name.encode()) % 100)}}
        return {"id": f"{zlib.crc32((name + role).encode())}", "roles": [role], "grantedToV2": who}

    host = f"https://{tenant_name(t)}.sharepoint.com"
    finance_head = heads[0]

    def sp_principal(pid, title, login, kind=1, email=""):
        return {"Id": pid, "Title": title, "LoginName": login, "PrincipalType": kind, "Email": email}

    def sp_person(u):
        upn = u["userPrincipalName"]
        return sp_principal(
            zlib.crc32(upn.encode()) % 10_000 + 100, u["displayName"], f"i:0#.f|membership|{upn}", email=upn
        )

    def sp_guest(address):
        login = f"i:0#.f|membership|{address.replace('@', '_')}#ext#@{tenant_name(t)}.onmicrosoft.com"
        name = address.split("@")[0].replace(".", " ").title()
        return sp_principal(zlib.crc32(address.encode()) % 10_000 + 100, name, login, email=address)

    def sp_claim(gid, title):
        return sp_principal(
            zlib.crc32(gid.encode()) % 10_000 + 100, title, f"c:0o.c|federateddirectoryclaimprovider|{gid}", 4
        )

    def sp_everyone():
        return sp_principal(22, "Everyone except external users", EVERYONE_BUT_GUESTS, 4)

    def sp_site_group(group, owner, users, hidden=False):
        return {
            **group,
            "OwnerTitle": owner["Title"],
            "OnlyAllowMembersViewMembership": hidden,
            "Users": users,
        }

    def rows_staff(rows):
        return [u for u in staff if any(r["fields"]["EMail"] == u["userPrincipalName"] for r in rows)][:4]

    def library(lid, title, path, unique, count, base=1, kept=500):
        return {
            "Id": lid,
            "Title": title,
            "BaseType": base,
            **sharepoint_data.versions(kept),
            "HasUniqueRoleAssignments": unique,
            "ItemCount": count,
            "RootFolder": {"ServerRelativeUrl": path},
        }

    def site_rest(url, slug, title, groupset):
        """SharePoint's answers for one site: its groups and who is in them, its lists and subsites."""
        g_owners, g_members, g_visitors = (
            sp_principal(n, f"{title} {k}", f"{title} {k}", 8)
            for n, k in ((3, "Owners"), (5, "Members"), (4, "Visitors"))
        )
        path = urlsplit(url).path
        web = {
            "Id": f"w-{slug}",
            "Title": title,
            "Url": url,
            "HasUniqueRoleAssignments": True,
            "AssociatedOwnerGroup": {"Id": 3},
            "AssociatedMemberGroup": {"Id": 5},
            "AssociatedVisitorGroup": {"Id": 4},
        }
        sitegroups = [
            sp_site_group(g, g_owners, users)
            for g, users in zip((g_owners, g_members, g_visitors), groupset, strict=True)
        ]
        lists = [library(f"l-{slug}-docs", "Documents", f"{path}/Shared Documents", False, 120)]
        webs = []
        if slug == "finance":  # the outside accountant was made a site owner to fix a sharing problem
            sitegroups[0]["Users"].append(sp_guest(OUTSIDE_GUESTS[0]))
            lists.append(library("l-payroll", "Payroll", f"{path}/Payroll", True, 64, kept=0))
            readers = sp_principal(7, "Payroll readers", "Payroll readers", 8)
            sitegroups.append(sp_site_group(readers, g_owners, [sp_person(finance_head)], hidden=True))
        if slug in ("clients", "patient-records"):
            shared = "Engagement letters" if slug == "clients" else "Lab referrals"
            lists.append(library("l-contracts", shared, f"{path}/{shared}", True, 38, kept=20))
            readers = sp_principal(7, f"{shared} readers", f"{shared} readers", 8)
            reader = sp_guest(OUTSIDE_GUESTS[3 if slug == "clients" else 2])
            sitegroups.append(sp_site_group(readers, g_owners, [reader]))
        if slug == "intranet":  # HR policies kept from the rest of the intranet
            webs.append({"Title": "HR", "Url": f"{url}/hr", "HasUniqueRoleAssignments": True})
        return {
            url: {
                "/web": web,
                "/web/sitegroups": sitegroups,
                "/web/lists": lists,
                "/web/webs": webs,
            }
        }

    groups, owners, members, user_info, perms, rest = [], {}, {}, {}, {}, {}
    for slug, title, _, _, template in DENTAL_SITES if t.get("sites") == "dental" else OFFICE_SITES:
        sid = "site-fin" if slug == "finance" else f"site-{slug}"
        rows = [claim("SHAREPOINT\\system", "System Account")] + [
            sp_group(f"{title} {k}") for k in ("Owners", "Members", "Visitors")
        ]
        grants = [
            grant(f"{title} Owners", "owner"),
            grant(f"{title} Members", "write"),
            grant(f"{title} Visitors", "read"),
        ]
        if template == "Group":
            gid = f"g-{slug}"
            site_owners = {
                "marketing": [bob],  # the only owner has left: an ownerless site
                "practice": [heads[0]],
                "operations": [heads[1 % len(heads)]],
            }.get(slug, [ann, heads[zlib.crc32(slug.encode()) % len(heads)]])  # not hash(): it varies per run
            site_members = rng.sample(staff, min(len(staff), rng.randint(6, 14)))
            site_guests = {
                "clients": OUTSIDE_GUESTS[:2],
                "finance": OUTSIDE_GUESTS[:1],
                "patient-records": [OUTSIDE_GUESTS[2]],
            }.get(slug, [])
            groups.append(
                {
                    "id": gid,
                    "displayName": title,
                    "description": None,
                    "groupTypes": ["Unified"],
                    "mailEnabled": True,
                    "securityEnabled": False,
                    "visibility": "Private",
                    "resourceProvisioningOptions": ["Team"] if slug not in ("finance", "marketing") else [],
                    "createdDateTime": "2024-03-04T09:00:00Z",
                    "mail": f"{slug}@{domain}",
                    "membershipRule": None,
                    "onPremisesSyncEnabled": None,
                    "expirationDateTime": None,
                }
            )
            owners[gid] = [member(u) for u in site_owners]
            everyone_in = {u["id"]: u for u in site_owners + site_members}
            members[gid] = [member(u) for u in everyone_in.values()] + [guest(g) for g in site_guests]
            rows += [
                claim(f"c:0o.c|federateddirectoryclaimprovider|{gid}", title),
                claim(f"c:0o.c|federateddirectoryclaimprovider|{gid}_o", title),
            ]
            rows += [person(u, admin=True) for u in site_owners]
            rows += [person(u) for u in site_members[:6]]
            rows += [guest_row(g) for g in site_guests]
            if slug == "clients":  # a solicitor given access to one folder, outside the group
                rows.append(guest_row(OUTSIDE_GUESTS[3]))
                grants.append(
                    grant(
                        OUTSIDE_GUESTS[3],
                        "read",
                        siteUser={
                            "displayName": "D Mason",
                            "email": OUTSIDE_GUESTS[3],
                            "loginName": "i:0#.f|membership|"
                            + OUTSIDE_GUESTS[3].replace("@", "_")
                            + f"#ext#@{tenant_name(t)}.onmicrosoft.com",
                        },
                    )
                )
        else:
            admins = {"imaging": [ann, heads[2 % len(heads)]], "old-projects": [bob]}.get(slug, [ann])
            rows += [person(u, admin=True) for u in admins]
            rows += [person(u) for u in rng.sample(staff, min(len(staff), 4))]
            if slug == "intranet":
                rows.append(claim(EVERYONE_BUT_GUESTS, "Everyone except external users"))
                grants.append(
                    grant(
                        "Everyone except external users",
                        "read",
                        siteUser={"displayName": "Everyone except external users", "loginName": EVERYONE_BUT_GUESTS},
                    )
                )
        user_info[sid] = rows
        perms[sid] = grants
        if template == "Group":
            groupset = ([sp_claim(f"{gid}_o", title)], [sp_claim(gid, title)], [])
        else:
            visitors = [sp_everyone()] if slug == "intranet" else []
            groupset = ([sp_person(u) for u in admins], [sp_person(u) for u in rows_staff(rows)], visitors)
        rest.update(site_rest(f"{host}/sites/{slug}", slug, title, groupset))
    access = {"USER_INFO": user_info, "ROOT_PERMISSIONS": perms, "SP_REST": rest}
    return {"GROUPS": groups, "OWNERS": owners, "MEMBERS": members}, access


def sharepoint(
    t: dict, users: list[dict], tenant_skus: list[dict], now: datetime, first: bool, rng: random.Random
) -> dict:
    """sharepoint_data constants for a tenant using ``t["storage"]`` of its quota, growing over the 5 weeks."""
    from officesentry.storage import tenant_quota

    host = f"https://{tenant_name(t)}.sharepoint.com"
    then, current = t.get("storage", (0.3, 0.32))
    quota = tenant_quota(tenant_skus).total
    total = int(quota * (then if first else current))
    working = [u["userPrincipalName"] for u in users if u.get("accountEnabled") and u["userType"] == "Member"]
    authors = working[:: max(len(working) // 4, 1)][:4]
    sites, drives, quotas, lists, items, recycle, usage, delta = [], {}, {}, {}, {}, {}, [], {}
    for slug, title, share, bin_gb, template in DENTAL_SITES if t.get("sites") == "dental" else OFFICE_SITES:
        sid = "site-fin" if slug == "finance" else f"site-{slug}"
        url, size = f"{host}/sites/{slug}", int(total * share)
        sites.append({"id": sid, "displayName": title, "webUrl": url})
        drives[sid] = [
            {
                "id": f"drv-{slug}",
                "name": "Documents",
                "webUrl": f"{url}/Shared Documents",
                "driveType": "documentLibrary",
            }
        ]
        delta[f"drv-{slug}"] = []
        quotas[sid] = {"used": size, "deleted": bin_gb * GB, "total": 27487790694400, "state": "normal"}
        lists[sid] = [
            {
                "id": f"lst-{slug}",
                "name": "Shared Documents",
                "displayName": "Documents",
                "webUrl": f"{url}/Shared%20Documents",
                "list": {"template": "documentLibrary", "hidden": False},
            }
        ]
        hold = int(size * 0.12) if slug in ("patient-records", "finance", "clients") else 0
        if hold:
            lists[sid].append(
                {
                    "id": f"lst-{slug}-hold",
                    "name": "PreservationHoldLibrary",
                    "displayName": "Preservation Hold Library",
                    "webUrl": f"{url}/PreservationHoldLibrary",
                    "list": {"template": "documentLibrary", "hidden": False},
                    "system": {},
                }
            )
            items[f"lst-{slug}-hold"] = [
                _list_item(t, now, f"/sites/{slug}/PreservationHoldLibrary/{name}", total=hold // parts, modified=400)
                for name, parts in (("Contracts archive_v12.zip", 2), ("Board pack 2023_v8.pdf", 3))
            ]
        # A site's storage counts its recycle bin too, so the files leave room for it and the parts add up.
        items[f"lst-{slug}"] = _library(t, now, slug, size - hold - bin_gb * GB, authors, rng)
        recycle[sid] = (
            []
            if not bin_gb
            else [
                {
                    "id": f"rb-{slug}-{n}",
                    "name": name,
                    "size": int(bin_gb * GB * part),
                    "deletedDateTime": _iso(now - timedelta(days=days)),
                    "deletedFromLocation": f"sites/{slug}/Shared Documents/{folder}",
                }
                for n, (name, part, days, folder) in enumerate(
                    (
                        ("Scanner exports 2022.zip", 0.55, 12, "Scans"),
                        ("Old camera images", 0.3, 33, "Images"),
                        ("Copy of Copy of Rota.xlsx", 0.15, 4, "Rotas"),
                    )
                )
            ]
        )
        row = sharepoint_data._site(
            url,
            template,
            activity=410 if slug == "old-projects" else rng.choice([0, 1, 2, 4]),
            storage=size,
            anyone=2 if slug == "marketing" else 0,
            guest=1 if slug in ("finance", "clients") else 0,
            company=3,
            owner=t["people"]["ann"],
        )
        # The helper makes the owner's address from the name it's given; give it this tenant's address instead.
        # The same people Site access says own them: Bob has left, and the head of a department runs its own site.
        led = next((u["userPrincipalName"] for u in users if str(u.get("jobTitle", "")).startswith("Head of")), "")
        left = slug in ("marketing", "old-projects")
        row["ownerPrincipalName"] = _upn(t, "bob") if left else led if slug == "practice" and led else _upn(t, "ann")
        usage.append(row)
    # Shared files: the fixture's Finance library id and Ann's OneDrive (renamed), with this tenant's sharing.
    drives["site-fin"] = sharepoint_data.DRIVES["site-fin"]
    delta["drv-ann"] = sharepoint_data.DELTA["drv-ann"]
    sites.append(sharepoint_data.SITES[1])
    drives[sharepoint_data.SITES[1]["id"]] = sharepoint_data.DRIVES[sharepoint_data.SITES[1]["id"]]
    shared = sharing(t, now, first, host)
    delta.update(shared["DELTA"])
    growth = (current - then) * quota / 35
    history = [
        {
            "reportRefreshDate": sharepoint_data.days_ago(2),
            "siteType": "All",
            "reportDate": sharepoint_data.days_ago(2 + d),
            "storageUsedInBytes": int(total - d * growth),
            "reportPeriod": "180",
        }
        for d in range(0, 180, 5)
    ]
    onedrives = [
        sharepoint_data._drive(u["userPrincipalName"], int(rng.uniform(0.5, 60) * GB), activity=rng.choice([1, 2, 4]))
        for u in users
        if u["userType"] == "Member" and u.get("assignedLicenses")
    ]
    onedrives += [  # a leaver's, which stays for a while after the account goes
        sharepoint_data._drive(u["mail"], int(11.4 * GB), activity=27)
        for u in deleted_people(t, now)
        if u["id"] == "du1"
    ]
    onedrives[0]["storageUsedInBytes"] = NEARLY_FULL  # Ann's: what's filling it is in the storage report
    # OneDrive fills up at the same pace, to what the OneDrives above hold today.
    newest, held = history[0]["storageUsedInBytes"], sum(d["storageUsedInBytes"] for d in onedrives)
    return {
        "SITES": sites,
        "DRIVES": drives,
        "SITE_QUOTA": quotas,
        "LISTS": lists,
        "LIST_ITEMS": {**items, "list-ann": sharepoint_data.LIST_ITEMS["list-ann"]},
        "RECYCLE_BIN": recycle,
        "SITE_USAGE": usage,
        "SITE_STORAGE": history,
        "ONEDRIVE_STORAGE": [
            {**h, "storageUsedInBytes": int(h["storageUsedInBytes"] / newest * held)} for h in history
        ],
        "ONEDRIVE_USAGE": onedrives,
        "DELTA": delta,
        "DELTA_CHANGES": shared["DELTA_CHANGES"],
        "PERMISSIONS": {**sharepoint_data.PERMISSIONS, **shared["PERMISSIONS"]},
    }


# Sharing on each site's library: (site slug, path, folder?, who shared it, days ago, the permissions).
# A person is a staff key ("carol"), an outside address a plain address, a guest a (address, name) pair.
# Permissions: ("anyone", type, days until expiry or None), ("org", type), ("link", type, [people], expiry),
# ("direct", role, [people], expiry). Anything shared in the last ``RECENT_DAYS`` days is new since the first
# collection: the first walk doesn't see it, and the second asks for changes and finds it.
RECENT_DAYS = 35
EVERYONE_HERE = "Everyone except external users"  # given to the whole organisation, not by a link
OFFICE_SHARING = [
    ("finance", "Payroll/Payroll summary.xlsx", False, "ann", 75, [("direct", "read", [EVERYONE_HERE], None)]),
    (
        "clients",
        "Client files/Hartley & Co",
        True,
        "ann",
        140,
        [("direct", "read", [("j.hartley@hartleyandco.example", "James Hartley")], None)],
    ),
    (
        "clients",
        "Engagement letters/Engagement 2026.pdf",
        False,
        "carol",
        50,
        [("link", "view", ["accounts@hartleyandco.example"], 12)],
    ),
    (
        "clients",
        "Year end/Draft accounts FY26.xlsx",
        False,
        "bob",
        6,
        [("link", "edit", ["partner@mason-legal.example"], None)],
    ),
    ("clients", "Payroll", True, "ann", 300, [("direct", "write", ["carol", "erin"], None)]),
    ("finance", "Budget 2027.xlsx", False, "bob", 20, [("org", "view")]),
    ("finance", "Board pack", True, "ann", 200, [("direct", "read", ["dan"], None)]),
    (
        "finance",
        "Supplier contracts/Fabrikam MSA.pdf",
        False,
        "carol",
        100,
        [("link", "view", ["legal@fabrikam-supplies.example"], -5)],
    ),
    ("marketing", "Brand assets", True, "eve", 400, [("anyone", "view", None)]),
    ("marketing", "Campaign video.mp4", False, "eve", 3, [("anyone", "edit", 25)]),
    ("operations", "Rotas/Rota October.xlsx", False, "carl", 10, [("link", "view", ["mallory", "dan"], None)]),
]
DENTAL_SHARING = [
    (
        "patient-records",
        "Treatment plans/Referral letters",
        True,
        "ann",
        30,
        [("link", "view", ["referrals@cityhospital.example"], 8)],
    ),
    (
        "patient-records",
        "Lab dockets",
        True,
        "bob",
        250,
        [("direct", "write", [("orders@dentallab.example", "Dental Lab Orders")], None)],
    ),
    ("patient-records", "Consent forms", True, "ann", 500, [("direct", "read", ["carol", "erin", "dan"], None)]),
    ("imaging", "Referral images/Case 4471", True, "carl", 90, [("link", "view", ["dr.lee@orthoclinic.example"], -20)]),
    ("practice", "Rotas", True, "carol", 15, [("org", "view")]),
    ("practice", "Policies/Safeguarding policy.pdf", False, "ann", 60, [("org", "view")]),
    ("marketing", "Open day flyer.pdf", False, "eve", 120, [("anyone", "view", None)]),
    ("finance", "Budget.xlsx", False, "bob", 4, [("link", "edit", ["accountant@hargreaves-partners.example"], 30)]),
]
# Each site is drawn by the second collection too, with one sharing taken away since the first: the Finance
# board pack (office) and the consent forms (dental) are no longer shared.
UNSHARED = {"Board pack", "Consent forms"}


def sharing(t: dict, now: datetime, first: bool, host: str) -> dict:
    """Delta pages, change pages and permissions for the tenant's shared files and folders."""

    def person(who):
        if who == EVERYONE_HERE:
            return {"siteUser": {"loginName": EVERYONE_BUT_GUESTS, "displayName": who}}
        if isinstance(who, tuple):  # a guest account
            address, name = who
            login = f"i:0#.f|membership|{address.replace('@', '_')}#ext#@{tenant_name(t)}.onmicrosoft.com"
            return {"siteUser": {"loginName": login, "email": address, "displayName": name}}
        if "@" in who:
            return {"user": {"email": who, "displayName": who.split("@")[0].replace(".", " ").title()}}
        return {"user": {"email": _upn(t, who), "displayName": t["people"][who]}}

    def expiry(days):
        return None if days is None else _iso(now + timedelta(days=days))

    delta: dict[str, list] = {}
    changes: dict[str, list] = {}
    perms: dict[str, list] = {}
    rows = DENTAL_SHARING if t.get("sites") == "dental" else OFFICE_SHARING
    for n, (slug, path, folder, by, days, grants) in enumerate(rows):
        drive = "drv-fin" if slug == "finance" else f"drv-{slug}"
        iid = f"it-{slug}-{n}"
        name = path.rsplit("/", 1)[-1]
        parent = path.rsplit("/", 1)[0] if "/" in path else ""
        item = {
            "id": iid,
            "name": name,
            "webUrl": f"{host}/sites/{slug}/Shared Documents/{path}".replace(" ", "%20"),
            "lastModifiedDateTime": _iso(now - timedelta(days=max(days - 2, 0))),
            "parentReference": {"id": f"root-{slug}", "path": f"/drives/{drive}/root:/{parent}".rstrip("/")},
            "size": 48 * MB if folder else 2 * MB,
            "folder" if folder else "file": {"childCount": 12} if folder else {},
            "shared": {
                "scope": "users",
                "sharedBy": {"user": {"email": _upn(t, by), "displayName": t["people"][by]}},
                "sharedDateTime": _iso(now - timedelta(days=days)),
            },
        }
        new = days < RECENT_DAYS
        gone = name in UNSHARED and not first
        if gone:  # still there, no longer shared
            item = {k: v for k, v in item.items() if k != "shared"}
        if not (new and first):
            delta.setdefault(drive, []).append(item)
        if new or gone:
            changes.setdefault(drive, []).append(item)
        perms[iid] = []
        for g in grants:
            if g[0] == "anyone":
                perms[iid].append(
                    {
                        "id": f"p-{iid}-{len(perms[iid])}",
                        "roles": ["write" if g[1] == "edit" else "read"],
                        "link": {"scope": "anonymous", "type": g[1]},
                        "expirationDateTime": expiry(g[2]),
                    }
                )
            elif g[0] == "org":
                perms[iid].append(
                    {
                        "id": f"p-{iid}-{len(perms[iid])}",
                        "roles": ["write" if g[1] == "edit" else "read"],
                        "link": {"scope": "organization", "type": g[1]},
                    }
                )
            elif g[0] == "link":
                perms[iid].append(
                    {
                        "id": f"p-{iid}-{len(perms[iid])}",
                        "roles": ["write" if g[1] == "edit" else "read"],
                        "link": {"scope": "users", "type": g[1]},
                        "grantedToIdentitiesV2": [person(w) for w in g[2]],
                        "expirationDateTime": expiry(g[3]),
                    }
                )
            else:
                for w in g[2]:
                    perms[iid].append(
                        {
                            "id": f"p-{iid}-{len(perms[iid])}",
                            "roles": [g[1]],
                            "grantedToV2": person(w),
                            "expirationDateTime": expiry(g[3]),
                        }
                    )
    for drive in delta:
        delta[drive].insert(0, {"id": f"root-{drive}", "root": {}, "folder": {}})
    return {"DELTA": delta, "DELTA_CHANGES": changes if not first else {}, "PERMISSIONS": perms}


class Swapped:
    """Set module constants for the duration of a collection, and put them back afterwards."""

    def __init__(self, values: dict):
        self.values, self.saved = values, []

    def __enter__(self):
        for module, names in self.values.items():
            for name, value in names.items():
                self.saved.append((module, name, getattr(module, name)))
                setattr(module, name, value)
        return self

    def __exit__(self, *exc):
        for module, name, value in reversed(self.saved):
            setattr(module, name, value)


def groups_activity(groups: list[dict]) -> list[dict]:
    """Microsoft's activity report on those groups: Marketing's hasn't been used for months."""
    return [
        teamsdata.group_activity(
            g["id"], g["displayName"], teamsdata._ago(180) if g["displayName"] == "Marketing" else teamsdata._ago(3)
        )
        for g in groups
        if "Unified" in g["groupTypes"]
    ]


def directory_groups(now: datetime) -> dict:
    """The group fixtures plus what the group clean-up report and Coming up show: a team expiring soon that
    its owner can renew, one nobody can renew, and a role-assignable group with a guest in it."""
    expiry = {"g4": 24, "g2": 47}
    rows = [
        {**g, "expirationDateTime": (now + timedelta(days=expiry[g["id"]])).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if g["id"] in expiry
        else g
        for g in groupdata.GROUPS
    ]
    rows.append(
        groupdata._group("s4", "Helpdesk admins", unified=False, mail=False, security=True, isAssignableToRole=True)
    )
    rows.append(deadlinesdata.member_of_group("s5", "All client-facing staff"))  # on the old memberOf rule
    members = {
        **groupdata.MEMBERS,
        "s5": [groupdata._member("u1"), groupdata._member("u5")],
        "s4": [groupdata._member("u1"), groupdata._member("u3")],
    }
    return {"GROUPS": rows, "MEMBERS": members}


# Built-in admin roles a Conditional Access baseline targets. Their template IDs are the same in every tenant; the
# fixtures' own Global and Exchange Administrator ids stand in for theirs, so the role holders line up.
ADMIN_ROLES = {
    graphdata.GA: "Global Administrator",
    "194ae4cb-b126-40b2-bd5b-6091b380977d": "Security Administrator",
    "f28a1f50-f6e7-4571-818b-6a12f2af6b6c": "SharePoint Administrator",
    graphdata.EXCH: "Exchange Administrator",
    "b1be1c3e-b65d-4f19-8427-f6fa0d97feb9": "Conditional Access Administrator",
    "9b895d92-2cd3-44c7-9d02-a6ac2d5ea5c3": "Application Administrator",
    "158c047a-c907-4556-b7ef-446551a6b5f7": "Cloud Application Administrator",
    "966707d0-3269-4727-9be2-8c3a10f19b9d": "Password Administrator",
    "7be44c8a-adaf-4e2a-84d6-ab2649e08a13": "Privileged Authentication Administrator",
    "e8611ab8-c189-46e8-94e1-60213ab1f814": "Privileged Role Administrator",
    "fe930be7-5e62-47db-91af-98c3a49a38b1": "User Administrator",
}
AZURE_MANAGEMENT = "797f4846-ba00-4fd7-ba43-dac1f8f63013"


def role_definitions() -> list[dict]:
    """The fixtures' role definitions plus the rest of the admin roles the policies below name."""
    known = {r["id"] for r in graphdata.ROLE_DEFINITIONS}
    extra = [
        {"id": rid, "displayName": name, "isBuiltIn": True, "templateId": rid}
        for rid, name in ADMIN_ROLES.items()
        if rid not in known
    ]
    return graphdata.ROLE_DEFINITIONS + extra


def ca_policies(t: dict) -> list[dict]:
    """A numbered Conditional Access baseline like the ones MSPs roll out: admin policies naming a dozen roles,
    break-glass exclusions, report-only policies part-way through a rollout, and risk policies that need Entra ID P2.
    Contoso has the whole set enforced; Fabrikam is part-way (legacy sign-in and devices still report-only);
    Northwind keeps the fixtures' two policies."""
    if t["base"] == "northwindtraders":
        return [graphdata.CA_MFA_ALL, graphdata.CA_REPORT_ONLY]
    rollout = "enabledForReportingButNotEnforced" if t["base"] == "fabrikam" else "enabled"
    roles = list(ADMIN_ROLES)
    breakglass = ["u4"]

    def policy(n, name, users, apps=None, grant=("mfa",), state="enabled", **conditions):
        return {
            "id": f"ca-{n:03d}",
            "displayName": f"CA{n:03d} \N{EM DASH} {name}",
            "state": state,
            "conditions": {
                "users": {"excludeUsers": breakglass, **users},
                "applications": apps or {"includeApplications": ["All"]},
                "clientAppTypes": ["all"],
                **conditions,
            },
            "grantControls": {"operator": "OR", "builtInControls": list(grant)} if grant else None,
            "sessionControls": None if grant else {"signInFrequency": {"value": 8, "type": "hours", "isEnabled": True}},
        }

    duo = policy(12, "Old Duo MFA prompt", {"includeUsers": ["All"]}, state="enabledForReportingButNotEnforced")
    duo["grantControls"] |= {"builtInControls": [], "customAuthenticationFactors": ["RequireDuoMfa"]}
    return ([duo] if t["base"] == "fabrikam" else []) + [
        policy(1, "Admins: Require phishing-resistant MFA", {"includeRoles": roles}),
        policy(2, "All users: Require MFA", {"includeUsers": ["All"], "excludeRoles": roles}),
        {
            **policy(3, "Block legacy authentication", {"includeUsers": ["All"]}, grant=("block",), state=rollout),
            "conditions": {
                "users": {"includeUsers": ["All"], "excludeUsers": breakglass},
                "applications": {"includeApplications": ["All"]},
                "clientAppTypes": ["exchangeActiveSync", "other"],
            },
        },
        policy(
            4,
            "All users: Require compliant or hybrid-joined device",
            {"includeUsers": ["All"], "excludeUsers": breakglass + ["u1"]},
            grant=("compliantDevice", "domainJoinedDevice"),
            state=rollout,
            platforms={"includePlatforms": ["windows", "macOS"]},
        ),
        policy(
            5,
            "Block sign-ins from disallowed countries",
            {"includeUsers": ["All"]},
            grant=("block",),
            locations={"includeLocations": ["blocked-countries"]},
        ),
        policy(
            6,
            "Require MFA for Azure management",
            {"includeUsers": ["All"]},
            apps={"includeApplications": [AZURE_MANAGEMENT]},
        ),
        policy(7, "Admins: No persistent browser, 8h sign-in frequency", {"includeRoles": roles}, grant=()),
        policy(8, "All users: 8h sign-in frequency", {"includeUsers": ["All"], "excludeRoles": roles}, grant=()),
        policy(
            9,
            "Require MFA for device registration",
            {"includeUsers": ["All"]},
            apps={"includeUserActions": ["urn:user:registerdevice"]},
        ),
        policy(
            13,
            "Block device code sign-in",
            {"includeUsers": ["All"]},
            grant=("block",),
            state=rollout,
            authenticationFlows={"transferMethods": "deviceCodeFlow"},
        ),
        policy(10, "Insider risk: Step-up MFA", {"includeUsers": ["All"]}, userRiskLevels=["high"]),
        policy(11, "High sign-in risk: Block", {"includeUsers": ["All"]}, grant=("block",), signInRiskLevels=["high"]),
    ]


def breakglass(t: dict, now: datetime) -> dict:
    """The emergency access account the policies exclude (the fixtures' u4, a Global Administrator): cloud only,
    no licence, signed in once a month to test it."""
    return {
        "id": "u4",
        "displayName": "Emergency access",
        "userPrincipalName": f"breakglass@{t['base']}.{t['tld']}",
        "userType": "Member",
        "accountEnabled": True,
        "assignedLicenses": [],
        "licenseAssignmentStates": [],
        "usageLocation": "GB",
        "createdDateTime": "2024-03-04T09:00:00Z",
        "lastPasswordChangeDateTime": _iso(now - timedelta(days=130)),
        "signInActivity": dict.fromkeys(
            ("lastSignInDateTime", "lastSuccessfulSignInDateTime"), _iso(now - timedelta(days=12))
        ),
    }


# How each fixture admin signs in with MFA on the client whose admins all have it: the emergency access account
# with a FIDO2 key kept offline, as Microsoft advises, the others with the Authenticator app.
ADMIN_METHODS = {"u4": "fido2", "u3": "microsoftAuthenticatorPush", "u5": "microsoftAuthenticatorPush"}


def mfa_registration(t: dict, everyone: list[dict], staff_rows: list[dict]) -> list[dict]:
    """MFA registration: the fixtures' rows and the staff's. On a client whose admins all have MFA, each admin
    has a method, so its grade isn't held at E by an admin without one."""
    rows = [r for r in graphdata.REGISTRATION_DETAILS if r["id"] != "u6"]  # who isn't in the demo's directory
    if t.get("admins_mfa"):
        held = graphdata.ROLE_ASSIGNMENTS + graphdata.ROLE_ELIGIBILITY  # the eligible admin isn't in the user list
        people = {a["principalId"]: a["principal"] for a in held if a.get("principal")}
        people.update((u["id"], u) for u in everyone)
        rows = [r for r in rows if r["id"] not in ADMIN_METHODS] + [
            {
                "id": uid,
                "userPrincipalName": people[uid]["userPrincipalName"],
                "userDisplayName": people[uid]["displayName"],
                "userType": "guest" if people[uid].get("userType") == "Guest" else "member",
                "isAdmin": True,
                "isMfaRegistered": True,
                "isMfaCapable": True,
                "methodsRegistered": [method],
                "isSsprRegistered": True,
                "isSsprCapable": True,
                "isPasswordlessCapable": method == "fido2",
            }
            for uid, method in ADMIN_METHODS.items()
        ]
    return rows + staff_rows


def phishing(t: dict, everyone: list[dict], first: bool) -> dict:
    """A phishing simulation every quarter for a client with Defender for Office 365 Plan 2: fewer people fall for
    each and more report it, a couple keep falling for them, and some of the training is still to do."""
    if not t.get("phishing"):
        return {"SIMULATIONS": [], "RESULTS": {}, "REPEAT": [], "TRAINING": []}
    rng = random.Random(t["name"] + "phishing")  # noqa: S311 (demo data, not security)
    staff = [
        u
        for u in everyone
        if u["userType"] == "Member" and u.get("accountEnabled") is not False and u.get("assignedLicenses")
    ]
    people = {u["id"]: phishingdata.who(u["id"], u["userPrincipalName"], u["displayName"]) for u in staff}
    careless = [u["id"] for u in staff[2::7]][:2]
    planned = [  # id, name, technique, days ago, share who fall for it and who report it, the training given after
        ("sim-1", "Missed parcel delivery", "credentialHarvesting", 296, 0.3, 0.15, "Spotting phishing emails"),
        ("sim-2", "Invoice attached", "attachmentMalware", 204, 0.2, 0.25, "Unsafe attachments"),
        ("sim-3", "Shared document from HR", "linkInAttachment", 113, 0.14, 0.4, "Links in documents"),
        ("sim-4", "Your password expires today", "credentialHarvesting", 24, 0.06, 0.55, "Fake sign-in pages"),
    ][: 3 if first else 4]
    results, given, caught = {}, {uid: [] for uid in people}, dict.fromkeys(people, 0)
    for id_, _name, _technique, ago, falls, reports, course in planned:
        results[id_] = []
        for uid, person in people.items():
            fell = uid in careless or rng.random() < falls
            clicked = fell or rng.random() < falls / 2
            told = not fell and rng.random() < reports
            results[id_].append(
                phishingdata.result(
                    person,
                    clicked=clicked,
                    fell=ago - 1 if fell else None,
                    reported=ago if told else None,
                    assigned=int(fell),
                )
            )
            if fell:
                caught[uid] += 1
                status = "assigned" if ago < 30 else "overdue" if uid == careless[0] and ago < 200 else "completed"
                given[uid].append((course, status, ago - 1, ago - 9 if status == "completed" else None))
    return {
        "SIMULATIONS": [
            phishingdata.simulation(id_, name, ago, technique=technique) for id_, name, technique, ago, *_ in planned
        ],
        "RESULTS": results,
        "REPEAT": [
            {"repeatOffenceCount": n, "attackSimulationUser": people[uid]} for uid, n in caught.items() if n > 1
        ],
        "TRAINING": [phishingdata.training(people[uid], *rows) for uid, rows in given.items() if rows],
    }


def with_licence(u: dict, sku: str, now: datetime) -> dict:
    """The account with another licence assigned directly, beside its others."""
    u = dict(u, assignedLicenses=list(u.get("assignedLicenses") or []) + [{"skuId": sku}])
    if isinstance(u.get("licenseAssignmentStates"), list):
        u["licenseAssignmentStates"] = [
            *u["licenseAssignmentStates"],
            {"skuId": sku, "state": "Active", "lastUpdatedDateTime": _iso(now - timedelta(days=200))},
        ]
    return u


def cloud_pc_users(t: dict, everyone: list[dict]) -> list[dict]:
    """The staff with a Cloud PC: every fifth licensed one, and somebody whose account was blocked since."""
    licensed = [u for u in everyone if u["userType"] == "Member" and u.get("assignedLicenses")]
    blocked = [u for u in licensed if u.get("accountEnabled") is False][:1]
    working = [u for u in licensed if u.get("accountEnabled") is not False][2::5]
    return (blocked + working)[: t.get("cloud_pcs", 0)]


def cloud_pcs(people: list[dict]) -> list[dict]:
    """Their Cloud PCs: most used this week, two nobody has opened for months and one still being set up."""
    used = [2, 0, 1, 74, 0, 131]
    out = []
    for n, u in enumerate(people):
        last = used[n] if n < len(used) else None
        out.append(
            cloudpcdata.cloud_pc(
                f"cpc-{u['id']}",
                f"{u['displayName']}'s Cloud PC",
                u["userPrincipalName"],
                "Cloud PC Business 2vCPU/8GB/128GB",
                status="provisioned" if last is not None else "provisioning",
                used=last,
                signed_out=last,
                product="business",
                set_up=190 if last is not None else 1,
            )
        )
    return out


def shared_accounts(t: dict) -> list[dict]:
    """The directory account behind each shared and room mailbox, as Exchange creates them: no licence, sign-in
    blocked, never signed in. Info's was left enabled, for a scanner that sends mail with it: the open shared mailbox
    the report flags."""
    domain = f"{t['base']}.{t['tld']}"
    return [
        {
            "id": sid,
            "displayName": display,
            "userPrincipalName": f"{alias}@{domain}",
            "mail": f"{alias}@{domain}",
            "userType": "Member",
            "accountEnabled": alias == "info",
            "assignedLicenses": [],
            "licenseAssignmentStates": [],
            "usageLocation": "GB",
            "createdDateTime": "2024-03-04T09:00:00Z",
        }
        for sid, alias, display, _kind, _size in SHARED_MAILBOXES
    ]


def collect(db, tenant_id: int, t: dict, now: datetime, first: bool, **seed) -> None:
    """Collect tenant ``t`` from the renamed fixtures. ``seed`` goes to ``tests.seed.seed_tenant`` as well
    (``mark=``, ``ca=``, ...), as the layout checks' stress client does (tests/layout/stress.py)."""
    from tests import seed as answers
    from tests.seed import seed_tenant

    with Renamed(renamer(t)):
        # The same seed both times: the same people, two of whom join after the first collection.
        rng = random.Random(t["name"])  # noqa: S311 (demo data, not security)
        users, registration, active, apps = staff(t, rng, now, t["mfa"][0 if first else 1], joined_recently=not first)
        everyone = fixture_people(t, now) + [breakglass(t, now)] + users
        for sku, held in (("sku-p2", t.get("p2")), ("sku-mdo2", t.get("phishing"))):  # on every licensed member
            if held:
                everyone = [
                    with_licence(u, sku, now) if u["userType"] == "Member" and u.get("assignedLicenses") else u
                    for u in everyone
                ]
        remote = cloud_pc_users(t, everyone)
        cpc_ids = {u["id"] for u in remote}
        everyone = [with_licence(u, "sku-cpc", now) if u["id"] in cpc_ids else u for u in everyone]
        calling = {u["id"] for u in demo_phones.plan_holders(t, everyone)}
        everyone = [with_licence(u, "sku-calling", now) if u["id"] in calling else u for u in everyone]
        held = Counter(x["skuId"] for u in everyone for x in u.get("assignedLicenses") or [])
        bp = held["sku-bp"]
        basic = held["sku-basic"]
        p2 = held["sku-p2"]
        defender = held["sku-mdo2"]
        tenant_skus = skus(t, bp, basic, p2, len(remote), defender, len(calling))
        rng = random.Random(t["name"] + "extras")  # noqa: S311
        entra, managed = devices(everyone, rng)
        managed, health = laptops(t["name"], managed)
        keys = recovery_keys(managed)
        rules = inbox_rules(everyone)
        group_extras, access_extras = site_people(t, everyone, random.Random(t["name"] + "sites"))  # noqa: S311
        directory = directory_groups(now)
        used = usagedata.ACTIVE_USERS + active
        extras = {
            graphdata: {
                "EXCHANGE": {
                    **exchange(t, everyone, first, rng),
                    "Get-InboxRule": folders(rules),
                    **mail_extras(t, everyone, now, random.Random(t["name"] + "mail")),  # noqa: S311
                    **mail_protection(t, now),
                    **purview(t),
                },
                "ROLE_DEFINITIONS": role_definitions(),
                "SECURE_SCORE_PROFILES": demo_score.PROFILES,
            },
            devicedata: {
                "ENTRA_DEVICES": entra,
                "MANAGED_DEVICES": managed,
                "COMPLIANCE_FAILS": devicedata.COMPLIANCE_FAILS | failing(managed, now),
                "RECOVERY_KEYS": keys,
                "LAPS_BACKUPS": laps_backups(entra),
            },
            # The first collection was five weeks ago, so it read the months up to then.
            phone_calls: {"_now": lambda: now - timedelta(days=35 if first else 0)},
            usagedata: counts(active),
            answers: {"PAGE": 1000},  # as many to a page as Microsoft sends, not the tests' two
            autopilotdata: autopilot(t, managed),
            baselinedata: demo_baseline.answers(
                t["score"][0 if first else 1] + 20,
                lambda what: zlib.crc32(f"{t['base']}|{what}".encode()) / 0xFFFFFFFF,
            ),
            laptopdata: health,
            weaknessdata: weaknesses(t, managed, first),
            cloudpcdata: {"CLOUD_PCS": cloud_pcs(remote)},
            deadlinesdata: deadlines(t),
            phishingdata: phishing(t, everyone, first),
            sharepoint_data: {
                **one_onedrive(
                    sharepoint(t, everyone, tenant_skus, now, first, rng), used, everyone[0]["userPrincipalName"]
                ),
                **access_extras,
            },
            groupdata: {
                "GROUPS": directory["GROUPS"] + group_extras["GROUPS"],
                "OWNERS": {**groupdata.OWNERS, **group_extras["OWNERS"]},
                "MEMBERS": {**directory["MEMBERS"], **group_extras["MEMBERS"]},
            },
        }
        policies = seed.pop("ca", None) or ca_policies(t)
        seed.setdefault("signins", judged([*graphdata.SIGNINS, *graphdata.LEGACY_SIGNINS], policies))
        ann, working = everyone[0], [u for u in users if u["accountEnabled"]]
        if t["base"] == "northwindtraders":
            demo_admin_routes.role_group(extras, ann, working[2])
            demo_admin_routes.sign_on_apps(extras)
        if t["base"] != "contoso":
            demo_admin_routes.left_over_app(extras, working[5])
        demo_admin_routes.apps_with_roles(extras)
        demo_admin_routes.people_of_apps(extras, working[6:9], "sp-roamly")
        demo_backups.connect(extras, t["base"])
        care = {"contoso": 2, "northwindtraders": 1}.get(t["base"], 0)
        mail_use = demo_mail.add(extras[graphdata]["EXCHANGE"], f"{t['base']}.{t['tld']}", t["base"], now, care)
        away = replies(t, everyone, now, first)
        demo_mail.regions(away, care)
        # More of them each month: one five weeks ago, and what somebody added since.
        tools = 1 if first else {"contoso": 3, "northwindtraders": 5}.get(t["base"], 2)
        ai = demo_ai.add(extras, t["name"], [ann, *working], managed, tools)
        ai["detected_apps"] = [*trustdata.DETECTED_APPS, *ai["detected_apps"]]
        extras[graphdata].setdefault(
            "SHAREPOINT_SETTINGS", graphdata.SHAREPOINT_SETTINGS | demo_files.settings(t["base"] == "contoso")
        )
        seed |= ai
        demo_details.add(extras, seed, t["base"], t["name"], everyone)
        with Swapped(extras):
            seed_tenant(
                db,
                tenant_id,
                dns=graphdata.fake_dns,
                # The mailboxes' accounts are in the directory, not on the staff list.
                users=[password_aged(u, now) for u in everyone + shared_accounts(t)] + guests(t, now),
                deleted_users=deleted_people(t, now),
                ca=policies,
                skus=tenant_skus,
                subscriptions=demo_renewals.subscriptions(t["base"], tenant_skus),
                registration=mfa_registration(t, everyone, security_questions(registration, t)),
                secure_scores=secure_scores(t, managed, now, first),
                usage_kw={
                    "active": used,
                    "apps": usagedata.APP_USERS + apps,
                    "mail_apps": usagedata.MAIL_APPS + mail_apps(active),
                    "mailboxes": mail_use,
                },
                inbox_rules=rules,
                auto_replies=away,
                phones_kw={"numbers": demo_phones.numbers(t, everyone)},
                calls_kw=demo_phones.calls(t, everyone, now),
                security_kw=security_alerts(t),
                teams_kw={"groups": groups_activity(directory["GROUPS"] + group_extras["GROUPS"])},
                # Without the licence Microsoft returns no reviews.
                access_reviews=None if t.get("p2") else {"reviews": []},
                **seed,
            )


ENDED = {"met": "success", "asked": "failure", "refused": "failure"}  # a policy that's on, as Microsoft puts it
TRIED = {"met": "reportOnlySuccess", "asked": "reportOnlyInterrupted", "refused": "reportOnlyFailure"}
OLD_APPS = {"Authenticated SMTP": "other", "IMAP4": "other", "Exchange ActiveSync": "exchangeActiveSync"}


def on_ready_computer(signin: dict, managed: set[str] | None) -> bool:
    """Whether somebody signs in from a compliant computer."""
    if managed is None:
        return random.Random(f"{signin['userId']} laptop").random() < 0.88  # noqa: S311 (demo data, not security)
    return signin["userPrincipalName"] in managed


def policies_applied(policies: list[dict], signin: dict, managed: set[str] | None = None) -> list[dict]:
    """How each of the client's Conditional Access policies came out at a sign-in, as Microsoft lists them.
    ``managed`` is the sign-in names of people with a compliant computer; without it, most people do."""
    code, uid = signin["status"]["errorCode"], signin["userId"]
    mfa = signin.get("authenticationRequirement") == "multiFactorAuthentication"
    admin = uid == "u1"  # Ann, the fixtures' Global Administrator
    guest, abroad = "#EXT#" in signin["userPrincipalName"], signin["location"]["countryOrRegion"] != "GB"
    ready = on_ready_computer(signin, managed)
    if code not in (0, 50074, 50140, 53003):  # a wrong password: no policy was reached
        return []

    def came_out(p: dict) -> str | None:
        """Met, asked for more, refused, or None when the policy wasn't for this sign-in."""
        when, grant = p["conditions"], p["grantControls"] or {}
        users, controls = when["users"], set(grant.get("builtInControls") or [])
        if (
            uid in users.get("excludeUsers", [])
            or (users.get("includeRoles") and not admin)
            or (users.get("excludeRoles") and admin)
            or (users.get("includeUsers") == ["GuestsOrExternalUsers"] and not guest)
            or when["applications"].get("includeApplications") != ["All"]
            or not {"all", OLD_APPS.get(signin["clientAppUsed"], "browser")} & set(when["clientAppTypes"])
            # None of these is as risky as that, or signs in with a code shown on another device.
            or when.keys() & {"userRiskLevels", "signInRiskLevels", "authenticationFlows"}
            # Everywhere but the UK, or a list of countries nobody signs in from.
            or ("locations" in when and not (abroad and when["locations"]["includeLocations"] == ["All"]))
        ):
            return None
        if "compliantDevice" in controls and not ready and p["state"] == "enabled" and code == 0:
            return "met"  # let in from a computer that's joined to the domain, the policy's other way in
        if "block" in controls or ("compliantDevice" in controls and not ready):
            # A policy that's on would have stopped a sign-in that got through, so it can't have been for it.
            return None if p["state"] == "enabled" and code != 53003 else "refused"
        if grant.get("customAuthenticationFactors"):
            return "asked"
        if controls != {"mfa"}:  # a managed device, or only session settings
            return "met"
        return "asked" if code == 50074 else "met" if mfa else None

    listed = []
    for p in policies:
        on, how = p["state"] == "enabled", came_out(p)
        result = (ENDED if on else TRIED).get(how, "notApplied" if on else "reportOnlyNotApplied")
        listed.append({"id": p["id"], "displayName": p["displayName"], "result": result})
    return listed


def judged(signins: list[dict], policies: list[dict], managed: set[str] | None = None) -> list[dict]:
    """``signins`` with what each policy did at them, all to the client's own Microsoft 365."""
    return [
        {
            **s,
            "crossTenantAccessType": "none",
            "deviceDetail": s.get("deviceDetail", {}) | dict.fromkeys(("isManaged", "isCompliant"), ready),
            "appliedConditionalAccessPolicies": policies_applied(policies, s, managed),
        }
        for s in signins
        for ready in (on_ready_computer(s, managed),)
    ]


def one_onedrive(sites: dict, active: list[dict], ann: str) -> dict:
    """SharePoint's answers with OneDrive told the same way by all three of Microsoft's records: when its owner last
    used it (``active``, the active users report), the OneDrive usage report, and Ann's own drive, the only one read
    live."""
    used = {row["userPrincipalName"]: row["oneDriveLastActivityDate"] for row in active}
    rows = []
    for row in sites["ONEDRIVE_USAGE"]:
        if row["ownerPrincipalName"] in used:
            last = used[row["ownerPrincipalName"]]
            row = row | {"lastActivityDate": last or sharepoint_data.days_ago(45)}
            row |= {} if last else {"activeFileCount": 0}
        rows.append(row)
    held = next((r["storageUsedInBytes"] for r in rows if r["ownerPrincipalName"] == ann), None)
    if held is None:
        return sites | {"ONEDRIVE_USAGE": rows}
    drive = sharepoint_data.USER_DRIVES["u1"]
    state = "nearing" if held > 0.8 * drive["quota"]["total"] else "normal"
    drive = drive | {"quota": {"used": held, "deleted": held // 95, "total": drive["quota"]["total"], "state": state}}
    drives = sites["DRIVES"] | {sharepoint_data.SITES[1]["id"]: [drive]}
    return sites | {"ONEDRIVE_USAGE": rows, "DRIVES": drives, "USER_DRIVES": {"u1": drive}}


def approval() -> list[dict]:
    """An admin approving an app, which Microsoft logs as an event for each permission."""
    a = adminactivitydata
    allowed = (
        "User.Read.All",
        "Group.Read.All",
        "Mail.ReadWrite",
        "Calendars.Read",
        "Files.Read.All",
        "Sites.Read.All",
    )
    app = a.prop("ServicePrincipal.DisplayName", "Payroll Sync"), a.prop("ServicePrincipal.ObjectID", "sp-payroll")
    return [
        a.event(
            f"approve{n}",
            "ApplicationManagement",
            "Add app role assignment to service principal",
            a.ago(8),
            a.by_user(a.ADMIN),
            [a.target("ServicePrincipal", "Microsoft Graph", props=[a.prop("AppRole.Value", name), *app])],
        )
        for n, name in enumerate(allowed)
    ]


def renewal() -> list[dict]:
    """An app replacing its own certificate."""
    a = adminactivitydata
    me = {"user": None, "app": {"displayName": "Backup Connector", "appId": None, "servicePrincipalId": "sp-backup"}}
    old, new = (f"[KeyIdentifier=demo{n},KeyType=AsymmetricX509Cert,KeyUsage=Verify]" for n in (1, 2))
    text = lambda *keys: json.dumps(list(keys))  # noqa: E731
    steps = (("Add", text(old, new), text(old)), ("Remove", text(new), text(old, new)))
    return [
        a.event(
            f"renew{n}",
            "ApplicationManagement",
            f"{what} service principal credentials",
            a.ago(5),
            me,
            [
                a.target(
                    "ServicePrincipal",
                    "Backup Connector",
                    props=[a.prop("KeyDescription", after, before, raw=True)],
                    tid="sp-backup",
                )
            ],
        )
        for n, (what, after, before) in enumerate(steps)
    ]


def leaving(user: dict) -> list[dict]:
    """What an admin did on the day somebody left."""
    a = adminactivitydata
    them = a.target("User", user["userPrincipalName"], tid=user["_id"])
    done = ("Disable account", "Reset user password", "Update StsRefreshTokenValidFrom Timestamp")
    return [
        a.event(f"left{n}", "UserManagement", name, a.ago(0), a.by_user(a.ADMIN), [them]) for n, name in enumerate(done)
    ]


def confirm_a_change(db, tenant_id: int) -> None:
    """Somebody has said the older new secret was expected, so the next one says so."""
    from officesentry import expected_changes
    from officesentry.snapshot import TenantSnapshot

    found = expected_changes.actions(TenantSnapshot(db, store.get_tenant(db, tenant_id)), datetime.now(UTC)) or []
    who = {"username": "sam.lead", "entra_upn": None, "alert_email": None, "entra_oid": None}
    change = next(
        (a for a in reversed(found) if a.lead["kind"] == "app_credential" and expected_changes.key_of(a)), None
    )
    if change:
        expected_changes.say(db, tenant_id, change, who, expected=True, note="Yearly renewal, ticket 4417")


def people_leaving(db, tenant_id: int, holder: int | None = None, by: str = "sam.lead") -> None:
    """The client told the team about two leavers: somebody who goes this week, and somebody who went two days ago and
    whose account is still open."""
    from officesentry import item_states, leaving
    from officesentry.reports import precomputed
    from officesentry.snapshot import TenantSnapshot

    tenant = store.get_tenant(db, tenant_id)
    now = datetime.now(UTC)
    snap = TenantSnapshot(db, tenant)
    titles = {p["_id"]: p.get("jobTitle") or "" for p in snap.objects("user_details", "person") or []}
    staff = [u for u in snap.objects("users", "user") or [] if u.get("accountEnabled") and titles.get(u["_id"])]
    goes = next(u for u in reversed(staff) if titles[u["_id"]].startswith("Head of"))
    went = next(u for u in reversed(staff[: len(staff) // 2]) if not titles[u["_id"]].startswith("Head of"))
    for user, days, note in (
        (goes, 3, "Finance takes over the mailbox. Laptop to come back to the Leeds office, ticket 4431."),
        (went, -2, "Left early by agreement. The manager keeps the mailbox for a month."),
    ):
        leaving.say(db, tenant_id, user["_id"], leaving.local_day(now) + timedelta(days=days), note, by)
        if holder is not None:
            handed = {"handed_to": holder, "handed_by": by, "handed_at": _iso(now - timedelta(days=4))}
            item_states.keep(db, tenant_id, leaving.key_of(user["_id"]), **item_states.NOBODY | handed)
    precomputed.refresh(db, tenant)


def activity_history(db, tenant_id: int, t: dict, now: datetime, days: int = 120) -> None:
    """Four months of sign-ins and a few admin changes in the activity history, so its page, each person's
    sign-ins by month and the Admin activity report have something to show (the fixtures hold a few days)."""
    from officesentry import events
    from officesentry.snapshot import TenantSnapshot

    rng = random.Random(t["name"] + "history")  # noqa: S311 (demo data, not security)
    snap = TenantSnapshot(db, store.get_tenant(db, tenant_id))
    people = [
        u
        for u in snap.objects("users", "user") or []
        if u.get("accountEnabled") is not False and u.get("userType") != "Guest" and u.get("userPrincipalName")
    ]
    mfa_share = t["mfa"][0]
    rows = []
    for back in range(days, 0, -1):
        day = (now - timedelta(days=back)).replace(hour=0, minute=0, second=0, microsecond=0)
        weekend = day.weekday() >= 5
        for i, person in enumerate(people):
            if rng.random() > (0.12 if weekend else 0.85):
                continue
            uid = person.get("id") or person["_id"]
            for _ in range(rng.randint(1, 4)):
                when = day + timedelta(hours=rng.randint(7, 18), minutes=rng.randint(0, 59))
                code = rng.choices([0, 50074, 50126, 50140], [86, 7, 4, 3])[0]
                country = "GB" if rng.random() > 0.03 else rng.choice(["FR", "IE", "US"])
                cities = t.get("cities") or ("London",)
                rows.append(
                    graphdata._signin(
                        len(rows),
                        _iso(when),
                        person["userPrincipalName"],
                        uid,
                        code,
                        app=rng.choice(
                            [
                                "Microsoft Teams",
                                "Office 365 Exchange Online",
                                "Office 365 SharePoint Online",
                                "Microsoft Office",
                            ]
                        ),
                        ip=f"203.0.113.{10 + i % 40}",
                        country=country,
                        city=cities[i % len(cities)] if country == "GB" else ABROAD[country],
                        mfa=rng.random() < mfa_share,
                    )
                )
    # Nobody signs in after what the directory says was their last time.
    until = {p.get("id") or p["_id"]: p.get("lastSuccessfulSignInDateTime") for p in people}
    rows = [r for r in rows if not until[r["userId"]] or r["createdDateTime"] <= until[r["userId"]]]
    # And nobody signs in to a shared mailbox or a room: they're opened from people's own accounts.
    boxes = snap.objects("mailboxes", "mailbox") or []
    shared = {b.get("ExternalDirectoryObjectId") for b in boxes if b.get("RecipientTypeDetails") != "UserMailbox"}
    rows = [r for r in rows if r["userId"] not in shared]
    for n, row in enumerate(rows):
        row["id"] = f"demo-{tenant_id}-{n}"
    base, key = events.root(db), events.tenant_key(db, tenant_id, create=True)
    events.add_signins(base, key, judged(rows, ca_policies(t)))
    events.rebuild_daily(base, key, {r["createdDateTime"][:10] for r in rows})
    with Renamed(renamer(t)):
        older = (
            (adminactivitydata.GLOBAL_ADMIN_GRANT, 64),
            (adminactivitydata.CA_DISABLED, 41),
            (adminactivitydata.SECRET_ADDED, 12),
            (adminactivitydata.CA_ADDED, 90),
            *((event, 8) for event in approval()),
            *((event, 5) for event in renewal()),
            *((event, 36) for u in snap.objects("users", "user") or [] if u["_id"] == "u2" for event in leaving(u)),
        )
        events.add_audits(
            base,
            key,
            [
                {**event, "id": f"demo-audit-{tenant_id}-{n}", "activityDateTime": _iso(now - timedelta(days=back))}
                for n, (event, back) in enumerate(older)
            ],
        )
    start = int((now - timedelta(days=days)).timestamp())
    for source in ("signins", "audits"):
        cov = events.coverage(db, tenant_id, source)
        cov.since = min(cov.since or start, start)
        cov.read_to = cov.read_to or int(now.timestamp())
        events.save_coverage(db, tenant_id, cov)
    confirm_a_change(db, tenant_id)


# Figures that go up and down between collections: sizes, and what a log says about its last days or weeks. The rest
# count what a collection found, so they say the same until the next one, as each day's report does.
DRIFTING = ("signins.", "quarantine.", "email_threats.", "audit_activity.", "admin_activity.", "secure_score.")


def drifts(key: str) -> bool:
    return key.startswith(DRIFTING) or key.endswith("_bytes")


def metric_history(db, tenant_id: int, now: datetime, first_days: int = 35) -> None:
    """Weekly figures for the twelve weeks behind the two collections, so sparklines and trend lines have a
    shape. A count stays what the first collection found until the second; sizes and logs move from one to the other
    (``drifts``). Before the first they drift back a little. Whole numbers stay whole and percentages stay under 100."""
    rng = random.Random(f"metrics-{tenant_id}")  # noqa: S311 (demo data, not security)
    first_run = db.execute("SELECT MIN(run_id) FROM metrics WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]
    keys = [r[0] for r in db.execute("SELECT DISTINCT key FROM metrics WHERE tenant_id = ?", (tenant_id,))]
    # Newer metrics go last, so the history drawn for the others stays the same.
    keys.sort(key=lambda k: (k.startswith("email_threats."), k.startswith("quarantine.")))
    for key in keys:
        rows = db.execute(
            "SELECT value, captured_at FROM metrics WHERE tenant_id = ? AND key = ? ORDER BY captured_at",
            (tenant_id, key),
        ).fetchall()
        start, end = rows[0][0], rows[-1][0]
        whole = all(float(r[0]).is_integer() for r in rows)
        slope = (end - start) / first_days
        for back in (84, 77, 70, 63, 56, 49, 42, 28, 21, 14, 7):
            value = start - slope * (back - first_days) * 0.5 if back > first_days else end - slope * back
            noise = (abs(start) + abs(end)) / 2 * rng.uniform(-0.04, 0.04)
            if drifts(key):
                value += noise
            elif back < first_days:
                value = start
            value = max(value, 0)
            if key.endswith("_pct"):
                value = min(value, 100)
            value = round(value) if whole else round(value, 1)
            db.execute(
                "INSERT INTO metrics (run_id, tenant_id, key, value, captured_at) VALUES (?, ?, ?, ?, ?)",
                (first_run, tenant_id, key, value, _iso(now - timedelta(days=back, hours=2))),
            )


def outside_people_each_day(db, tenant_id: int) -> None:
    """The daily count of people outside with access, as the report has it on that day. The demo's collections all run
    now, so the count they keep leaves out links that ended since, which people still had then."""
    tenant = store.get_tenant(db, tenant_id)
    for row, at in db.execute(
        "SELECT rowid, captured_at FROM metrics WHERE tenant_id = ? AND key = ?",
        (tenant_id, item_access.OUTSIDE_PEOPLE),
    ).fetchall():
        then = datetime.fromisoformat(at).replace(hour=23, minute=59, second=59)
        snap = TenantSnapshot(db, tenant, as_of=then)
        if "shared_files" in snap.runs:
            people = item_access.outside_people(snap.objects("shared_files", "shared_item"), then)
            db.execute("UPDATE metrics SET value = ? WHERE rowid = ?", (len(people), row))


def backdate(db, tenant_id: int, days: int) -> None:
    for table, cols in (
        ("runs", ("created_at", "started_at", "finished_at")),
        ("metrics", ("captured_at",)),
        ("findings", ("first_seen", "last_seen", "opened_at", "worse_at")),
        ("state_runs", ("finished_at",)),
    ):
        sets = ", ".join(f"{c} = strftime('%Y-%m-%dT%H:%M:%SZ', {c}, '-{days} days')" for c in cols)
        db.execute(f"UPDATE {table} SET {sets} WHERE tenant_id = ?", (tenant_id,))


def date_scans(db, tenant_id: int) -> None:
    """Date each Shared files scan by the run it's in: a run is moved back after it's made, but what it says of when
    each library was read isn't. As on a real install, a library is read in full again after ``FULL_SCAN_DAYS``."""
    from officesentry import store
    from officesentry.collectors.sharepoint import FULL_SCAN_DAYS

    runs = db.execute(
        "SELECT id, finished_at AS at FROM runs WHERE tenant_id = ? AND collector = 'shared_files'"
        " AND status IN ('succeeded', 'partial') ORDER BY finished_at",
        (tenant_id,),
    ).fetchall()
    read = None  # when every library was last read in full
    for run in runs:
        full = read is None or datetime.fromisoformat(run["at"]) - read > timedelta(days=FULL_SCAN_DAYS)
        if full:
            read = datetime.fromisoformat(run["at"])
        for kind in ("drive_cursor", "scan_status"):
            lines = {}
            for key, line in store.stored_lines(db, run["id"], kind).items():
                _, data = json.loads(line)
                if kind == "drive_cursor":
                    data |= {"fullScanAt": _iso(read), "checkedAt": run["at"]}
                else:
                    data |= {"at": run["at"], "full_scans": data["scanned_drives"] if full else 0}
                lines[key] = json.dumps([key, data], sort_keys=True).encode()
            store.write_packs(db, run["id"], kind, lines)


def logo_png(name: str, accent: str) -> bytes | None:
    """A simple wordmark, if Pillow is installed."""
    try:
        from io import BytesIO

        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    font = V2 / "officesentry" / "web" / "static" / "fonts" / "SourceSans3-Bold.woff2"
    img = Image.new("RGBA", (720, 180), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    rgb = tuple(int(accent[i : i + 2], 16) for i in (1, 3, 5))
    draw.rounded_rectangle((10, 30, 130, 150), radius=26, fill=(*rgb, 255))
    draw.polygon([(40, 120), (70, 60), (100, 120)], fill=(255, 255, 255, 255))
    draw.text((160, 42), name, font=ImageFont.truetype(str(font), 78), fill=(16, 42, 67, 255))
    out = BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def groups(db, ids: list[int]) -> None:
    """A few tenant groups, so the group picker and the Tenant groups page have something to show."""
    from officesentry import standards, tenant_groups

    north, fabrikam, contoso = ids[:3]
    for name, category, description, members in (
        ("Healthcare", "Sector", "Clinics and practices: patient data, so insurers ask more.", [fabrikam]),
        ("Professional services", "Sector", "", [north, contoso]),
        ("Managed+", "Tier", "Monthly review meeting and quarterly projects.", [fabrikam, contoso]),
    ):
        gid = tenant_groups.create(db, {"name": name, "category": category, "description": description}, "demo")
        tenant_groups.set_members(db, gid, members)
        if name == "Managed+":
            standards.save(db, None, "Managed+", {*standards.STARTER, *MORE_PROMISED}, [gid], "demo")


def own_checks(db, ids: list[int], by: str) -> None:
    """A check of the MSP's own, as somebody makes it from a filtered report, already looked at for every client."""
    from officesentry import own_check_runs, own_checks

    table = "inactive-members"
    draft = own_checks.Draft(
        title="Nobody away over six months keeps an account",
        problem="Somebody away over six months still has an account",
        severity="medium",
        advice="Ask the client if they've left. If they have, block the account and remove its licences.",
        report="inactive",
        table=table,
        table_title="Inactive members",
        query=f"f={table}/inactive-for:6+to+12+months&f={table}/inactive-for:Over+a+year",
        columns={"inactive-for": "Inactive for"},
        everyone=True,
    )
    own_checks.save(db, draft, by)
    for tenant_id in ids:
        own_check_runs.after_collection(db, store.get_tenant(db, tenant_id))


# What the dearer service level promises on top of the suggested standard.
MORE_PROMISED = ("device_encryption", "device_compliance", "unassigned_licences", "pending_guests")


REAL_CLIENTS = ("keys", "elsewhere", "restore", "disk", "watching")  # steps the demo's MSP has done
SHOWCASE = "Fabrikam Dental Group"  # the client most screenshots show; its engineer has written some answers
EVIDENCE_ANSWERS = {  # what the showcase client's engineer has written for the questions Microsoft 365 can't answer
    "firewall_boundary": (
        "Yes",
        "A WatchGuard Firebox T45 firewall protects the internet connection at the Manchester practice, and the "
        "Leeds practice uses the same model. Home and remote workers are protected by the Microsoft Defender "
        "Firewall on their company laptops, enforced by Intune.",
    ),
    "software_firewall": (
        "Yes",
        "Microsoft Defender Firewall is turned on for every Windows laptop and desktop and enforced by an Intune "
        "endpoint security policy; the two Macs use the built-in macOS firewall.",
    ),
    "backups": (
        "Yes",
        "Microsoft 365 mail, OneDrive, SharePoint and Teams data is backed up daily by Barracuda Cloud-to-Cloud "
        "Backup to storage separate from Microsoft 365, kept for 12 months, with credentials separate from the "
        "Microsoft 365 administrator accounts. The last restore test was on 2 September 2026.",
    ),
    "patching_14_days": (
        "Yes",
        "Windows updates install through Intune update rings with a 3-day deferral, and Harbour IT checks every "
        "Monday that no device is more than 14 days behind. Router and firewall firmware is updated within 14 days "
        "of a security release by Harbour IT.",
    ),
}


def evidence_answers(db, tenant_id: int) -> None:
    """The showcase client's engineer has answered some of the questions Microsoft 365 can't show, so the
    evidence packs show saved answers next to the suggested ones."""
    from officesentry.reports import evidence_answers as answers

    for key, (answer, text) in EVIDENCE_ANSWERS.items():
        answers.set_override(db, tenant_id, key, answer, text, "Not known", "demo")


def had_reports(db, tenant_id: int) -> None:
    """The client has been looked after for a while, so its next report isn't its first (first_reports.py)."""
    db.execute("INSERT INTO first_reports (tenant_id, source) VALUES (?, 'before')", (tenant_id,))


STANDARD_ANSWERS = {  # what the MSP says about its own service, and how many days ago it was written
    "backups": (
        "Harbour IT backs up Microsoft 365 mail, OneDrive, SharePoint and Teams data every day with Datto SaaS "
        "Protection, to storage separate from Microsoft 365. Backups are kept for 12 months, with credentials separate "
        "from the Microsoft 365 administrator accounts. Restores were last tested on [date].",
        40,
    ),
    "edr": (
        "Datto EDR is installed on every computer and server Harbour IT looks after, and its alerts are watched day "
        "and night by a security operations centre.",
        75,
    ),
    "incident_response": (
        "Harbour IT has a written incident response plan. It says who takes charge, who tells the client, and how "
        "evidence is kept, and the team rehearses it.",
        410,
    ),
}


def standard_answers(db, ids: list[int], now: datetime) -> None:
    """The MSP's own answers, used for all but the last client. Nobody has checked the oldest for over a year."""
    from officesentry.reports import standard_answers as standard

    for key, (text, days) in STANDARD_ANSWERS.items():
        standard.save(db, key, "Yes", text, ids[:-1], ids, True, "demo", "")
        written = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        db.execute("UPDATE standard_answers SET written_at = ? WHERE question_key = ?", (written, key))


def add_tenant(db, connection_id: int, t: dict, now: datetime, **seed) -> int:
    """Add tenant ``t`` (a dict like those in ``TENANTS``), consented and collected twice five weeks apart,
    with its activity, metric and list history. ``seed`` goes to ``collect``. Returns its id."""
    tid = store.create_tenant(db, t["name"], f"{tenant_name(t)}.onmicrosoft.com", connection_id)
    db.execute("UPDATE tenants SET consented_at = ? WHERE id = ?", (utcnow(), tid))
    had_reports(db, tid)
    since = _iso(now - timedelta(days=36))
    if t["base"] == "fabrikam":  # who asked for it to be off, so the reports say so there
        demo_told.leave_off(db, tid, "demo", since)
    else:
        demo_told.keep(db, tid, since)
    collect(db, tid, t, now, first=True, **seed)
    backdate(db, tid, 35)
    activity_history(db, tid, t, now)
    click_history(db, tid, now)
    collect(db, tid, t, now, first=False, **seed)
    if t["base"] == "northwindtraders":
        demo_ai.allow(db, tid, "Claude", "demo")
    metric_history(db, tid, now)
    demo_score.same_as_the_days(db, tid)
    outside_people_each_day(db, tid)
    list_history(db, tid, now)
    date_scans(db, tid)
    return tid


def populate(
    db,
    vault,
    *,
    msp: str = "Harbour IT",
    accent: str = "#2b4a6b",
    contact: str = "help@harbourit.example · 0161 496 0000",
) -> list[int]:
    """Add the demo tenants, their history, prices and MSP branding to a migrated database."""
    from officesentry.reports import branding

    now = datetime.now(UTC)
    cid = store.create_connection(
        db, vault, "Demo app", generate_certificate("demo"), client_id="11111111-2222-3333-4444-555555555555"
    )
    ids = [add_tenant(db, cid, t, now) for t in TENANTS]
    groups(db, ids)
    audit_log(db, vault, ids, now)
    demo_admin_logs.fill(db, ids, now)
    defender_approvals(db, vault, ids)
    demo_azure.fill(db, {ids[0]: demo_azure.busy, ids[2]: demo_azure.tidy})
    demo_domains.fill(db, ids)
    showcase = next((i for i, t in zip(ids, TENANTS, strict=False) if t["name"] == SHOWCASE), ids[0])
    evidence_answers(db, showcase)
    standard_answers(db, ids, now)
    for part, price in PRICES.items():
        db.execute(
            "INSERT OR REPLACE INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES (?, ?, ?)",
            (part, price, utcnow()),
        )
    settings = {"brand_name": msp, "brand_accent": accent, "brand_contact": contact, "laptops.price": "895.00"}
    # Ready for real clients is done, so the home page is the one people see from day to day.
    done = {k: {"state": real_clients.DONE, "by": "demo", "at": utcnow()} for k in REAL_CLIENTS}
    out = {k: {"state": real_clients.LEFT_OUT, "by": "demo", "at": utcnow()} for k in ("admin", "warnings")}
    settings[real_clients.ANSWERS] = json.dumps(done | out)
    if (png := logo_png(msp, accent)) and (uri := branding.logo_data_uri(png)):
        settings["brand_logo"] = uri
    settings |= demo_stationery.setting(msp)
    for key, value in settings.items():
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
    # A report design to show under Custom reports, and a quarter's worth of project decisions behind it.
    quarterly = designs.STARTERS["quarterly"][2]
    designs.create(db, "Quarterly review", "demo", quarterly, "Three months in one, for the quarterly call")
    recommended = projects.assess(db, store.get_tenant(db, ids[0])).projects[:2]
    for rec, status in zip(recommended, ("agreed", "proposed"), strict=False):
        projects.set_status(db, ids[0], rec.project.key, status, "Discussed on the quarterly call", "demo")
    prospect(db, now)
    demo_seats.fill(db, ids, now=now)
    demo_bills.fill(db, ids, now=now)
    demo_renewals.fill(db, ids[1], now=now)
    demo_year_plan.fill(db, ids[0], now=now)
    own_checks(db, ids, "demo")
    return ids


def defender_approvals(db, vault, ids: list[int]) -> None:
    """The Defender app, approved by every client, as the software weaknesses each one has say it was."""
    connection_id = store.create_connection(
        db,
        vault,
        defender_app.NAME,
        generate_certificate("demo-defender"),
        client_id="22222222-3333-4444-5555-666666666666",
        kind=store.DEFENDER,
    )
    now = utcnow()
    for tenant_id in ids:
        db.execute(
            "INSERT INTO defender_approvals (tenant_id, connection_id, sent_at, sent_by, consented_at, granted,"
            " checked_at, created_at) VALUES (?, ?, ?, 'demo', ?, ?, ?, ?)",
            (tenant_id, connection_id, now, now, json.dumps(list(DEFENDER_PERMISSIONS)), now, now),
        )


def prospect(db, now: datetime) -> None:
    """A prospect checked before a sales meeting (prospects.py), as the background check would have stored it:
    on Microsoft 365, signing in with Microsoft, and the email gaps most small firms have."""
    domain = "riverside-dental.example"
    health = dnscheck.DomainHealth(
        domain,
        mx=[f"riverside-dental-example.{dnscheck.M365_MX}"],
        spf="v=spf1 include:spf.protection.outlook.com include:servers.mcsv.net ~all",
        spf_records=1,
        spf_all="~all",
        spf_lookups=3,
        dmarc="v=DMARC1; p=none",
        dmarc_policy="none",
        dmarc_records=1,
        dkim={"selector1": False, "selector2": False},
        transport_checked=True,
    )
    data = {
        "health": health.to_dict(),
        "tenant_id": "7c1e9a52-3b6d-4f08-9e21-5a4d8c0b6f13",
        "sign_in": "Managed",
        "brand": "Riverside Dental Group",
        "federated_to": None,
        "errors": [],
    }
    db.execute(
        "INSERT INTO prospect_assessments (domain, company, data, created_by, created_at) VALUES (?, ?, ?, ?, ?)",
        (domain, "Riverside Dental Group", json.dumps(data), "demo", _iso(now - timedelta(days=2, hours=3))),
    )


# -- The audit log add-on -------------------------------------------------------------------------------------------

AUDIT_DAYS = 6  # Microsoft lists seven days of audit content; the demo's feed holds the last six
AUDIT_FILES = [
    "Budget 2027.xlsx",
    "Board minutes.docx",
    "Supplier contracts.pdf",
    "Staff rota.xlsx",
    "Onboarding checklist.docx",
    "Q3 invoices.pdf",
    "Insurance renewal.pdf",
    "Price list 2027.xlsx",
    "Holiday planner.xlsx",
    "Welcome pack.pptx",
]


def audit_records(t: dict, people: list[str], now: datetime, rng: random.Random) -> dict:
    """Six days of audit log batches for tenant ``t`` (``auditdata.collect``'s ``batches``): a SharePoint and an
    Exchange batch a day, naming the tenant's own people and sites, with enough of each kind for every table of
    the Files and mailbox access report and the few things it should flag: an anyone link, a mailbox read by an
    admin, a rule forwarding outside, forwarding set on a mailbox, and one morning's mass delete."""
    host = f"https://{tenant_name(t)}.sharepoint.com"
    sites = [(slug, title) for slug, title, *_ in (DENTAL_SITES if t.get("sites") == "dental" else OFFICE_SITES)]
    admin, assistant, boss = _upn(t, "ann"), _upn(t, "carol"), _upn(t, "dan")
    staff = [p for p in people if p not in (admin, assistant, boss)] or people
    n = 0

    def sp(when: datetime, operation: str, user: str, slug: str, name: str, **extra) -> dict:
        nonlocal n
        n += 1
        url = f"{host}/sites/{slug}"
        return auditdata._sp(
            n,
            when,
            operation,
            user,
            ClientIP=rng.choice(("203.0.113.7", "203.0.113.20", "198.51.100.4")),
            SiteUrl=url + "/",
            SourceFileName=name,
            ObjectId=f"{url}/Shared Documents/{name}",
            **extra,
        )

    def ex(when: datetime, operation: str, user: str, **extra) -> dict:
        nonlocal n
        n += 1
        return auditdata._ex(n, when, operation, user, **extra)

    def minute(day: datetime, start: int = 8, end: int = 18) -> datetime:
        return day + timedelta(minutes=rng.randint(start * 60, end * 60))

    batches: dict[str, list] = {"Audit.SharePoint": [], "Audit.Exchange": []}
    for back in range(AUDIT_DAYS, 0, -1):
        day = (now - timedelta(days=back)).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
        files, mail = [], []
        for _ in range(rng.randint(5, 9)):
            slug, _title = rng.choice(sites)
            name = rng.choice(AUDIT_FILES)
            operation = rng.choice(("FileDeleted", "FileDownloaded", "FileDownloaded", "FileMoved", "FileRestored"))
            extra = (
                {"DestinationRelativeUrl": "Shared Documents/Archive", "DestinationFileName": name}
                if operation == "FileMoved"
                else {}
            )
            files.append(sp(minute(day), operation, rng.choice(staff), slug, name, **extra))
        for who in rng.sample(staff, k=min(4, len(staff))):  # OneDrive sync, counted per person and day
            slug, _title = rng.choice(sites)
            files += [
                sp(minute(day), "FileSyncDownloadedFull", who, slug, rng.choice(AUDIT_FILES))
                for _ in range(rng.randint(2, 30))
            ]
        slug, _title = rng.choice(sites)
        files.append(
            sp(
                minute(day),
                "SharingSet",
                rng.choice(staff),
                slug,
                rng.choice(AUDIT_FILES),
                TargetUserOrGroupName=rng.choice(("accounts@partner.example", "j.reid@advisers.example")),
                TargetUserOrGroupType="Guest",
            )
        )
        if back == 2:  # an anyone link on a marketing file: needs a look
            files.append(
                sp(minute(day), "AnonymousLinkCreated", rng.choice(staff), "marketing", "Price list 2027.xlsx")
            )
        if back == 3:  # one person clearing out an old site in a morning: a mass delete
            slug = "old-projects" if any(s == "old-projects" for s, _ in sites) else sites[-1][0]
            who = rng.choice(staff)
            files += [
                sp(day + timedelta(hours=10, minutes=i // 3), "FileDeleted", who, slug, f"Archive {i:03d}.pdf")
                for i in range(130)
            ]
        for who in rng.sample(staff, k=2):  # delegates sending as the boss
            mail.append(ex(minute(day), "SendAs", assistant, SendAsUserSmtp=boss, LogonType=2))
            mail.append(
                ex(minute(day), "SendOnBehalf", assistant, SendOnBehalfOfUserSmtp=who, LogonType=2, ObjectId=who)
            )
        if back == 1:  # the admin reading the boss's mail yesterday: needs a look
            mail.append(
                ex(
                    minute(day, 19, 22),
                    "MailItemsAccessed",
                    admin,
                    LogonType=1,
                    MailboxOwnerUPN=boss,
                    ClientInfoString="Client=OWA",
                    Folders=[
                        {"Path": "\\Inbox", "FolderItems": [{"InternetMessageId": f"<{n}@{t['base']}.{t['tld']}>"}]}
                    ],
                )
            )
        if back == 4:  # a rule forwarding outside, the classic sign of a compromised mailbox
            who = rng.choice(staff)
            mail.append(
                ex(
                    minute(day),
                    "New-InboxRule",
                    who,
                    ObjectId=f"{who}\\Invoices",
                    Parameters=auditdata._params(Identity=who, Name="Invoices", ForwardTo="payments@mailbox.example"),
                )
            )
        if back == 5 and t.get("forwards"):  # forwarding set on a mailbox by the admin
            who = rng.choice(staff)
            mail.append(
                ex(
                    minute(day),
                    "Set-Mailbox",
                    admin,
                    ObjectId=who,
                    Parameters=auditdata._params(
                        Identity=who, ForwardingSmtpAddress=f"smtp:{who.split('@')[0]}@gmail.example"
                    ),
                )
            )
        if back == 6:  # the assistant given the boss's mailbox by the admin
            mail.append(
                ex(
                    minute(day),
                    "Add-MailboxPermission",
                    admin,
                    ObjectId=boss,
                    Parameters=auditdata._params(Identity=boss, User=assistant, AccessRights="FullAccess"),
                )
            )
        if back == 2:  # the boss sharing a calendar
            mail.append(
                ex(
                    minute(day),
                    "Add-MailboxFolderPermission",
                    boss,
                    ObjectId=f"{boss}:\\Calendar",
                    Parameters=auditdata._params(Identity=f"{boss}:\\Calendar", User=assistant, AccessRights="Editor"),
                )
            )
        more_files, more_mail = demo_admin_logs.from_addon(day, back, sp, ex, host, sites, admin, staff)
        files, mail = files + more_files, mail + more_mail
        batches["Audit.SharePoint"].append((day + timedelta(hours=18, minutes=20), files))
        batches["Audit.Exchange"].append((day + timedelta(hours=18, minutes=40), mail))
    return batches


def audit_log(db, vault, ids: list[int], now: datetime) -> None:
    """The audit log add-on switched on, every demo client approved, and six days of its activity collected from a
    simulated feed, so the Files and mailbox access report has something to show. Demo data only: a real install
    starts with the add-on off."""
    from officesentry.snapshot import TenantSnapshot

    # Started a week ago, so the first read takes everything Microsoft still lists and nothing shows as lost.
    auditdata.addon_on(db, vault, ids, started_at=auditdata.iso(now - timedelta(days=6, hours=23)))
    demo_admin_logs.tell(db, ids, now)  # before it's read
    for tid, t in zip(ids, TENANTS, strict=False):
        tenant = store.get_tenant(db, tid)
        users = TenantSnapshot(db, tenant).objects("users", "user") or []
        people = sorted(
            u["userPrincipalName"]
            for u in users
            if u.get("accountEnabled")
            and u.get("userType") == "Member"
            and "#EXT#" not in (u.get("userPrincipalName") or "")
        )
        batches = audit_records(t, people, now, random.Random(t["name"] + "audit"))  # noqa: S311 (demo data)
        # The feed is asked for by directory ID; the demo's clients have none, so each gets a made-up one.
        status, _calls = auditdata.collect(db, tid, batches, now, tenant=f"{tid:08x}-0000-4000-8000-000000000000")
        if status != "succeeded":
            raise RuntimeError(f"The demo's audit log collection for {t['name']} ended {status}")


def team(db, ids: list[int]) -> None:
    """The MSP's people, one per built-in role, so the Users page and the role picture have something to
    show. None of them can sign in (random passwords)."""
    from officesentry import roles

    north, fabrikam, contoso = ids[:3]
    for username, key, all_tenants, tenants in (
        ("sam.lead", "team_leader", 0, []),
        ("priya.tech", "second_line", 1, []),
        ("jordan.desk", "first_line", 0, [north, fabrikam]),
        ("alex.accounts", "account_manager", 0, [fabrikam, contoso]),
        ("auditor", "auditor", 1, []),
        ("it@fabrikam", "client_viewer", 0, [fabrikam]),
    ):
        role = roles.by_key(db, key)
        uid = db.execute(
            "INSERT INTO users (username, password_hash, role, role_id, all_tenants, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (username, generate_password_hash(secrets.token_urlsafe(32)), role.column, role.id, all_tenants, utcnow()),
        ).lastrowid
        db.executemany("INSERT INTO user_tenants (user_id, tenant_id) VALUES (?, ?)", [(uid, t) for t in tenants])
    # The first-line technician may also refresh North Light's data, and the account manager never sees
    # Contoso's people: what the per-person overrides look like.
    jordan = db.execute("SELECT * FROM users WHERE username = 'jordan.desk'").fetchone()
    roles.set_overrides(db, "demo", jordan, [roles.Override("collect", north, True)])
    alex = db.execute("SELECT * FROM users WHERE username = 'alex.accounts'").fetchone()
    roles.set_overrides(db, "demo", alex, [roles.Override("reports.people", contoso, False)])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data-dir", required=True, type=Path, help="a new, empty data directory")
    parser.add_argument("--admin", default="demo", help="admin username to create (default: demo)")
    parser.add_argument(
        "--password",
        default=os.environ.get("DEMO_PASSWORD") or None,
        help="the admin's password (default: $DEMO_PASSWORD, else a new random one)",
    )
    parser.add_argument(
        "--public",
        action="store_true",
        help="for the public demo site: a whole MSP's clients (demo_msp.py) and no admin, just the read-only "
        "analyst every visitor becomes (with OFFICESENTRY_PUBLIC_DEMO=1; see officesentry/web/public_demo.py)",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="only work out the overview pages of an existing public demo again, as the worker does each day",
    )
    args = parser.parse_args()

    from officesentry.config import load_config
    from officesentry.crypto import Vault
    from officesentry.db import connect, migrate

    cfg = load_config(data_dir=args.data_dir)
    with closing(connect(cfg.db_path)) as db:
        migrate(db)
        if args.refresh:
            from officesentry.reports import precomputed

            for tenant in db.execute("SELECT * FROM tenants").fetchall():
                precomputed.refresh(db, tenant)
            return
        if db.execute("SELECT COUNT(*) FROM tenants").fetchone()[0]:
            sys.exit(f"{args.data_dir} already has tenants; use a new data directory.")
        # The figures below are counted the new way, and the weekly ones behind them belong to no night to count again.
        from officesentry import mfa_recount

        db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (mfa_recount.RECOUNTED, mfa_recount.DONE))
        if args.public:
            import demo_msp

            ids = demo_msp.populate(db, Vault(cfg.encryption_keys), cfg)
            from officesentry.web import public_demo

            # Nobody signs in with a password: visitors are this account without one (public_demo.py). It's Second
            # line's, with Phone calls and Seats to bill too, which that role leaves out.
            visitor = db.execute(
                "INSERT INTO users (username, password_hash, role, role_id, all_tenants, created_at)"
                " VALUES (?, ?, 'analyst', (SELECT id FROM roles WHERE key = 'second_line'), 1, ?)",
                (public_demo.USERNAME, generate_password_hash(secrets.token_urlsafe(32)), utcnow()),
            ).lastrowid
            db.executemany(
                "INSERT INTO user_access (user_id, capability, allow, created_at, created_by)"
                " VALUES (?, ?, 1, ?, 'demo')",
                [(visitor, name, utcnow()) for name in ("reports.calls", "billing.view")],
            )
            demo_msp.handed_on(db, visitor)
            demo_msp.microsoft_plan(db, visitor)
            demo_msp.old_decisions(db)
            db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')", (public_demo.MARKER,))
            # Visitors only see the activity log up to here, never what other visitors did.
            db.execute(
                "INSERT OR REPLACE INTO settings (key, value) SELECT ?, COALESCE(MAX(id), 0) FROM audit_log",
                (public_demo.LOG_END,),
            )
            print(f"Added {len(ids)} demo tenants to {cfg.db_path} for the public demo site")
            return
        ids = populate(db, Vault(cfg.encryption_keys))
        generated = secrets.token_urlsafe(12) if args.password is None else None
        db.execute(
            "INSERT INTO users (username, password_hash, role, role_id, all_tenants, created_at)"
            " VALUES (?, ?, 'admin', 1, 1, ?)",
            (args.admin, generate_password_hash(args.password or generated), utcnow()),
        )
        team(db, ids)
        priya = db.execute("SELECT id FROM users WHERE username = 'priya.tech'").fetchone()[0]
        people_leaving(db, ids[0], priya)
        print(f"Added {len(ids)} demo tenants to {cfg.db_path}")
        # A password the operator chose isn't echoed back (it would land in shell and CI logs); a generated
        # one has to be, since this is the only time anyone sees it.
        print(f"Sign in as {args.admin} / {generated}" if generated else f"Sign in as {args.admin}")
        print(f"Start the portal: OFFICESENTRY_DATA_DIR={args.data_dir} python -m officesentry web")


if __name__ == "__main__":
    main()
