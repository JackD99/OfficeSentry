"""Rows for the licence entries that no detail report has: licences put together with departments, prices, mailboxes,
devices and Office Sentry's own history. ``licences_joined.py`` has the entries, and ``usage_tables.py`` the rows about
how much Microsoft 365 is used.

A licence's price, whether it's free and how many are paid for come from ``licences.py``, as they do in Licences and
subscriptions, so a figure here is never another one than there. Money is staff only.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ... import capabilities, cloud_pcs, countries, devices, outsiders, usage
from ...devices import parse_ts
from ...licences import (
    base_plan,
    is_free,
    last_sign_in,
    never_signed_in,
    paid_units,
    price_book,
    shared_needing_licence,
    sku_name,
    why_licensed,
    working_units,
)
from ...snapshot import TenantSnapshot
from ...text import plural
from ..data_reports import DataReport, Section
from ..identity_reports import Money, _admin_role_names, _roles
from ..licence_changes import ASSIGNED, _counts, _held_at, _moves, _objects, _runs
from ..mail_reports import _teams_room_licence
from ..registry import source
from ..subscriptions import _status, _within

IDENTITY, TENANT = "reports.identity", "reports.tenant"
NOT_SET = "Not set"
ALLOWED, BLOCKED = "Allowed", "Blocked"
NO_USERS = "Accounts haven't been collected yet. Refresh Users on the client page."
NO_LICENCES = "Licences haven't been collected yet. Refresh Tenant profile and licences on the client page."
PACE_DAYS = 90  # how far back spare licences and the pace they're given out at are looked at
MAIN, OTHER = "Main plan", "Something else"
MAIN_PLANS = usage.MAIL_SUITES | set(usage.WITHOUT_DESKTOP) | {"M365_F1", "M365_F1_COMM"}
# What a licence beside the main plan is for, by its part number: the first that fits.
KINDS = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("Copilot", r"COPILOT"),
        ("Visio", r"VISIO"),
        ("Power BI", r"POWER_?BI|^PBI_"),
        ("Power Platform", r"^FLOW_|POWER_?APPS|POWER_?AUTOMATE|POWER_?PAGES|POWER_?VIRTUAL|DATAVERSE|^CDS_"),
        ("Dynamics 365", r"^DYN365|DYNAMICS_365|^CRM"),
        ("Teams Rooms", r"MEETING_ROOM|TEAMS_ROOMS|^MTR_"),
        ("Phone and calling", r"^MCOEV|^MCOPSTN|^MCOTEAMS|PHONESYSTEM|^MCOCAP|^MCOMEETACP"),
        ("Project", r"^PROJECT(?!.*DATAVERSE)"),
        ("Windows", r"^WIN(DOWS)?_?1[01]|^WIN_ENT|WINDOWS_STORE|^E3_VDA"),
        ("Security", r"AAD_PREMIUM|^EMS|INTUNE|^ATP_|THREAT_|DEFENDER|WIN_DEF|IDENTITY|INFORMATION_PROTECTION|ENTRA"),
        ("Email", r"^EXCHANGE"),
        ("Teams", r"TEAMS"),
    )
)


# -- What the tables share -------------------------------------------------------------------------


@dataclass
class Tenant:
    """A client's accounts and licences, read once for a table."""

    users: list[dict]
    skus: dict[str, dict]
    subs: list[dict] | None
    details: dict[str, dict] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.by_id = {u["_id"]: u for u in self.users if isinstance(u.get("_id"), str)}

    def name(self, sid: str) -> str:
        return sku_name(self.skus[sid].get("skuPartNumber")) if sid in self.skus else "Unknown licence"

    def part(self, sid: str) -> str:
        return self.skus.get(sid, {}).get("skuPartNumber") or ""

    def held(self, u: dict) -> list[str]:
        """The licences an account has, by ID. One this client's list doesn't have is still one."""
        return [s for s in u.get("skuIds") or [] if isinstance(s, str)]

    def paid(self, u: dict) -> list[str]:
        return [s for s in self.held(u) if not is_free(self.skus.get(s, {}))]

    def names(self, sids) -> list[str]:
        return sorted((self.name(s) for s in sids), key=str.lower)

    def is_main(self, sid: str) -> bool:
        """A plan somebody works from (Business Premium, E3), not something added to one."""
        sku = self.skus.get(sid, {})
        if base_plan(sku.get("skuPartNumber")) in MAIN_PLANS:
            return True
        return {"exchange", "sharepoint"} <= capabilities.plans_of(sku)

    def kind(self, sid: str) -> str:
        part = self.part(sid)
        if self.is_main(sid):
            return MAIN
        if cloud_pcs.licence_name(part):
            return "Cloud PC"
        return next((name for name, fits in KINDS if fits.search(part)), OTHER)

    def detail(self, u: dict, key: str) -> str:
        value = self.details.get(u.get("_id"), {}).get(key)
        return value if isinstance(value, str) else ""

    def manager(self, u: dict) -> str:
        m = self.details.get(u.get("_id"), {}).get("manager")
        if not isinstance(m, dict) or not m.get("id"):
            return ""
        account = self.by_id.get(m["id"]) or {}
        return account.get("displayName") or m.get("name") or m.get("upn") or m["id"]

    def country(self, u: dict) -> str:
        """Where Microsoft has their licence down as used."""
        code = u.get("usageLocation")
        return _country(code) or code or "" if isinstance(code, str) else ""


def tenant_of(snap: TenantSnapshot, report: DataReport) -> Tenant | None:
    """The accounts and licences, or None with ``report.unavailable`` set."""
    users = snap.objects("users", "user")
    skus = snap.objects("tenant_profile", "subscribed_sku")
    if users is None or skus is None:
        report.unavailable = NO_USERS if users is None else NO_LICENCES
        return None
    return Tenant(
        users,
        {s["skuId"]: s for s in skus if isinstance(s, dict) and isinstance(s.get("skuId"), str)},
        snap.objects("tenant_profile", "company_subscription"),
        {d["_id"]: d for d in snap.objects("user_details", "person") or [] if isinstance(d.get("_id"), str)},
    )


def account(u: dict) -> str:
    return u.get("userPrincipalName") or u.get("mail") or u.get("displayName") or u.get("_id") or ""


def signs_in(u: dict) -> str:
    return ALLOWED if u.get("accountEnabled") is True else BLOCKED


def signed_in(u: dict) -> str:
    if not u.get("signInActivityAvailable"):
        return "Not checked"
    last = last_sign_in(u)
    return last.date().isoformat() if last else never_signed_in(u)


def day(value) -> str:
    when = parse_ts(value) if isinstance(value, str) else value
    return when.strftime("%Y-%m-%d") if when else ""


def by_name(users: list[dict]) -> list[dict]:
    return sorted(users, key=lambda u: account(u).lower())


def share(part: int, whole: int) -> str:
    return f"{round(100 * part / whole)}%" if whole else ""


def _country(value: str) -> str:
    """A country's name without "the", from its code or its name; "" when it isn't one we know."""
    said = value.strip()
    known = countries.named(said) if len(said) == 2 else _COUNTRIES.get(said.casefold().removeprefix("the "), "")
    return (known or _COUNTRIES.get(said.casefold(), "")).removeprefix("the ")


_COUNTRIES = {name.casefold().removeprefix("the "): name for name in countries.NAMES.values()}
_COUNTRIES |= dict.fromkeys(
    ("uk", "great britain", "england", "scotland", "wales", "northern ireland"), countries.named("GB")
)
_COUNTRIES |= dict.fromkeys(("usa", "united states of america"), countries.named("US"))

GROUPS = (
    ("Department", lambda t, u: t.detail(u, "department")),
    ("Office", lambda t, u: t.detail(u, "officeLocation")),
    ("Company", lambda t, u: t.detail(u, "companyName")),
    ("Job title", lambda t, u: t.detail(u, "jobTitle")),
    ("Manager", lambda t, u: t.manager(u)),
    ("Country", lambda t, u: t.country(u)),
)


def grouped(t: Tenant, users: list[dict], by: tuple[str, ...] = ()) -> Iterator[tuple[str, str, list[dict]]]:
    """(Department, Sales, its people) for each way the business is split, with those who have none last. A name
    written in two ways ("Sales", "sales ") is one."""
    for label, read in GROUPS:
        if by and label not in by:
            continue
        found: dict[str, tuple[str, list[dict]]] = {}
        for u in users:
            name = " ".join(read(t, u).split())
            found.setdefault(name.casefold(), (name or NOT_SET, []))[1].append(u)
        for key in sorted(found, key=lambda k: (not k, k)):
            yield label, *found[key]


NO_DETAILS = "Departments, offices, companies, job titles and managers haven't been collected yet."


def needs_details(snap: TenantSnapshot, report: DataReport) -> bool:
    """Whether they were never read, saying so: everybody would be under "Not set"."""
    if snap.objects("user_details", "person") is None:
        report.unavailable = f"{NO_DETAILS} Refresh Departments and managers on the client page."
        return True
    return False


# -- Who holds what --------------------------------------------------------------------------------


@source(
    "licensed-people",
    "Licensed people",
    "Everyone with a paid licence, with their main plan, what they have beside it, admin roles and where they work.",
    ("users", "tenant_profile", "user_details", "admin_roles"),
    needs=(IDENTITY, TENANT),
)
def licensed_people(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    t = tenant_of(snap, report)
    if t is None:
        return
    roles = _admin_role_names(_roles(snap))
    section = Section(
        "Licensed people",
        [
            "Account",
            "Name",
            "Type",
            "Sign-in",
            "Department",
            "Job title",
            "Main plan",
            "Beside it",
            "Paid licences",
            "Admin roles",
            "Licence country",
            "Address country",
            "Countries",
            "Last sign-in",
        ],
        intro="A main plan is one somebody works from, such as Business Premium or E3. Free licences aren't counted.",
        empty="Nobody has a paid licence.",
        optional=("Name", "Type", "Job title", "Admin roles", "Licence country", "Address country", "Countries"),
    )
    if snap.objects("admin_roles", "role_assignment") is None:
        section.unread += ("Admin roles",)
    if not t.details:
        section.unread += ("Department", "Job title", "Address country", "Countries")
    for u in by_name(t.users):
        paid = t.paid(u)
        if not paid:
            continue
        licence, address = t.country(u), t.detail(u, "country")
        known = _country(address)
        if not licence or not address:
            same = "One isn't set"
        else:
            same = "Not known" if not known else "The same" if known == licence else "Different"
        section.add(
            [
                account(u),
                u.get("displayName") or "",
                outsiders.kind(u),
                signs_in(u),
                t.detail(u, "department"),
                t.detail(u, "jobTitle"),
                t.names(s for s in paid if t.is_main(s)),
                t.names(s for s in paid if not t.is_main(s)),
                len(paid),
                roles.get(u["_id"], []),
                licence,
                address,
                same,
                signed_in(u),
            ],
            key=u["_id"],
            person=u["_id"],
        )
    report.sections = [section]


@source(
    "licences-by-group",
    "Licences by department",
    "How many of each paid licence every department, office, company, job title, manager and country has.",
    ("users", "tenant_profile", "user_details"),
    needs=(IDENTITY, TENANT),
)
def licences_by_group(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    t = tenant_of(snap, report)
    if t is None or needs_details(snap, report):
        return
    section = Section(
        "Licences by department",
        ["Name", "Group by", "Licence", "People with it", "Licensed people there", "Share", "Sign-in blocked"],
        intro="Share is how many of the licensed people there have that licence. Free licences aren't counted.",
        empty="Nobody has a paid licence.",
        about=("Name", "Group by", "Licence"),
        group="Group by",
        ask="Group by",
    )
    for label, name, people in grouped(t, [u for u in t.users if t.paid(u)]):
        counts = Counter(s for u in people for s in set(t.paid(u)))
        blocked = Counter(s for u in people if signs_in(u) == BLOCKED for s in set(t.paid(u)))
        for sid, n in sorted(counts.items(), key=lambda c: (-c[1], t.name(c[0]).lower())):
            section.add([name, label, t.name(sid), n, len(people), share(n, len(people)), blocked[sid]])
    report.sections = [section]


@source(
    "extra-licences",
    "Licences beside the main plan",
    "Visio, Project, Power BI, calling, Copilot and every other licence people have besides their main plan.",
    ("users", "tenant_profile", "user_details"),
    needs=(IDENTITY, TENANT),
)
def extra_licences(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    t = tenant_of(snap, report)
    if t is None:
        return
    section = Section(
        "Licences beside the main plan",
        ["Account", "Licence", "What it's for", "Paid or free", "Department", "Sign-in", "Main plan", "Last sign-in"],
        intro="Microsoft doesn't tell Office Sentry whether most of these are used, so ask before you take one back.",
        empty="Nobody has a licence besides a main plan.",
        about=("Account", "Licence"),
        optional=("Main plan",),
        unread=() if t.details else ("Department",),
    )
    for u in by_name(t.users):
        main = t.names(s for s in t.held(u) if t.is_main(s))
        for sid in sorted(set(t.held(u)), key=lambda s: t.name(s).lower()):
            if (kind := t.kind(sid)) == MAIN:
                continue
            free = "Free" if is_free(t.skus.get(sid, {})) else "Paid"
            row = [account(u), t.name(sid), kind, free, t.detail(u, "department"), signs_in(u), main, signed_in(u)]
            section.add(row, person=u["_id"])
    report.sections = [section]


BOXES = {"SharedMailbox": "Shared", "RoomMailbox": "Room", "EquipmentMailbox": "Equipment"}


@source(
    "licensed-mailboxes",
    "Licences on shared mailboxes, rooms and equipment",
    "Which shared mailboxes, rooms and equipment have a licence, and which of them need one.",
    ("mailboxes", "users", "tenant_profile", "mailbox_usage"),
    needs=("reports.email", TENANT),
)
def licensed_mailboxes(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    t = tenant_of(snap, report)
    if t is None:
        return
    boxes = snap.objects("mailboxes", "mailbox")
    if boxes is None:
        report.unavailable = "Mailboxes haven't been collected yet. Refresh Mailboxes on the client page."
        return
    sized = snap.objects("mailbox_usage", "mailbox_size")
    sizes = {r.get("mailboxId") or r["_id"]: r for r in sized or []}
    needing = shared_needing_licence(snap)
    section = Section(
        "Shared mailboxes, rooms and equipment",
        ["Mailbox", "Kind", "Paid licences", "Room licence", "Needs one", "Why", "Sign-in"],
        intro="A shared mailbox needs a licence over 50 GB, with an archive or on litigation hold. A room only needs "
        "one for a Teams Rooms device.",
        empty="There are no shared mailboxes, rooms or equipment.",
        needs=("mailboxes",),
    )
    for m in sorted(boxes, key=lambda m: str(m.get("PrimarySmtpAddress") or "").lower()):
        kind = BOXES.get(m.get("RecipientTypeDetails"))
        u = t.by_id.get(m.get("ExternalDirectoryObjectId"))
        if kind is None or u is None:
            continue
        paid = t.paid(u)
        room = any(_teams_room_licence(t.part(s)) for s in t.held(u))
        why = why_licensed(m, sizes.get(m["_id"])) if kind == "Shared" else []
        if u["_id"] in needing:
            needed = "Yes"
        elif kind == "Shared" and sizes.get(m["_id"]) is None:
            needed = "Not known"  # nobody could say whether it's over 50 GB
        else:
            needed = "Only for a device" if kind == "Room" and room else "No"
        section.add(
            [
                m.get("PrimarySmtpAddress") or account(u),
                kind,
                t.names(paid),
                "Yes" if room else "No",
                needed,
                why,
                signs_in(u),
            ],
            person=u["_id"],
        )
    report.sections = [section]


# -- What they cover -------------------------------------------------------------------------------

FEATURES = (
    ("Entra ID P1", "entra_p1"),
    ("Entra ID P2", "entra_p2"),
    ("Intune", "intune"),
    ("Defender for Office 365", "defender_o365_p1"),
    ("Mailbox", "exchange"),
    ("SharePoint and OneDrive", "sharepoint"),
)


def _covered(t: Tenant) -> list[tuple[dict, set[str]]]:
    """Every member who can sign in, and what their licences bring them."""
    staff = [u for u in t.users if u.get("accountEnabled") is True and not outsiders.from_outside(u)]
    return [(u, capabilities.held_by(t.held(u), t.skus)) for u in by_name(staff)]


@source(
    "people-features",
    "What each person's licences cover",
    "Who has Entra ID P1 and P2, Intune, Defender for Office 365, a mailbox and SharePoint through their licences.",
    ("tenant_profile", "users", "user_details", "admin_roles"),
    needs=(IDENTITY, TENANT),
)
def people_features(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    t = tenant_of(snap, report)
    if t is None:
        return
    roles = _admin_role_names(_roles(snap))
    section = Section(
        "What each person's licences cover",
        ["Account", "Department", *(name for name, _ in FEATURES), "Paid licences", "Admin roles"],
        intro="Staff who can sign in. A part of a licence that an admin switched off for one person still counts here.",
        empty="No staff account can sign in.",
        optional=("Admin roles",),
    )
    if not t.details:
        section.unread += ("Department",)
    if snap.objects("admin_roles", "role_assignment") is None:
        section.unread += ("Admin roles",)
    covered = _covered(t)
    for u, has in covered:
        said = ["Yes" if flag in has else "No" for _, flag in FEATURES]
        row = [account(u), t.detail(u, "department"), *said, t.names(t.paid(u)), roles.get(u["_id"], [])]
        section.add(row, key=u["_id"], person=u["_id"])
    report.sections = [section]


@source(
    "department-features",
    "What each department's licences cover",
    "How many people in each department have each security and management feature.",
    ("tenant_profile", "users", "user_details"),
    needs=(IDENTITY, TENANT),
)
def department_features(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    t = tenant_of(snap, report)
    if t is None or needs_details(snap, report):
        return
    section = Section(
        "What each department's licences cover",
        ["Department", "Feature", "Who has it", "With it", "Without it", "Share"],
        intro="Licensed staff who can sign in.",
        empty="No licensed staff account can sign in.",
        about=("Department", "Feature"),
    )
    has = {u["_id"]: flags for u, flags in _covered(t) if t.paid(u)}
    for _, name, people in grouped(t, [t.by_id[i] for i in has], ("Department",)):
        for feature, flag in FEATURES:
            n = sum(flag in has[u["_id"]] for u in people)
            who = "Everyone" if n == len(people) else "Some" if n else "Nobody"
            section.add([name, feature, who, n, len(people) - n, share(n, len(people))])
    report.sections = [section]


WINDOWS = re.compile(r"^WIN1[01]_(PRO_ENT|VDA|ENT)")


@source(
    "licensed-devices",
    "Licences and managed devices",
    "Who has Intune or Windows Enterprise in their licences, next to the devices they have in Intune.",
    ("devices", "users", "tenant_profile", "user_details"),
    needs=("reports.devices", IDENTITY, TENANT),
)
def licensed_devices(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    t = tenant_of(snap, report)
    if t is None:
        return
    status = devices.objects(snap, "intune_status")
    if not status or not status[0].get("available"):
        report.unavailable = (
            "Intune couldn't be read for this client, so its devices aren't known."
            if status
            else "Devices haven't been collected yet. Refresh Devices on the client page."
        )
        return
    windows = {
        sid for sid, s in t.skus.items() if capabilities.working_sku(s) and any(map(WINDOWS.match, usage.plan_names(s)))
    }
    theirs: dict[str, list[dict]] = {}
    for d in devices.objects(snap, "managed_device") or []:
        if isinstance(d.get("userId"), str):
            theirs.setdefault(d["userId"], []).append(d)
    section = Section(
        "Licences and managed devices",
        [
            "Account",
            "Department",
            "Sign-in",
            "Intune licence",
            "Windows Enterprise",
            "Managed devices",
            "Windows PCs",
            "Paid licences",
            "Last sign-in",
        ],
        intro="Everyone with Intune or Windows Enterprise in a licence, or a device in Intune. Devices with nobody's "
        "name on them aren't here.",
        empty="Nobody has Intune in a licence or a device in it.",
        optional=("Windows Enterprise", "Windows PCs"),
        unread=() if t.details else ("Department",),
        needs=("devices",),
    )
    for u in by_name(t.users):
        mine = theirs.get(u["_id"], [])
        intune = "intune" in capabilities.held_by(t.held(u), t.skus)
        enterprise = bool(windows & set(t.held(u)))
        if not (mine or intune or enterprise):
            continue
        section.add(
            [
                account(u),
                t.detail(u, "department"),
                signs_in(u),
                "Yes" if intune else "No",
                "Yes" if enterprise else "No",
                len(mine),
                sum(map(devices.is_windows, mine)),
                t.names(t.paid(u)),
                signed_in(u),
            ],
            key=u["_id"],
            person=u["_id"],
        )
    report.sections = [section]


# -- What it costs ---------------------------------------------------------------------------------

NOT_PRICED = "Not priced"


@dataclass
class Bill:
    """What licences cost, one licence at a time."""

    t: Tenant
    prices: dict[str, float]
    currency: str

    def each(self, sid: str) -> float | None:
        """A month of one licence: nothing for a trial or one that has stopped, None when nobody has priced it."""
        sku = self.t.skus.get(sid)
        if sku and (is_free(sku) or not paid_units(sku, self.t.subs)):
            return 0.0
        return self.prices.get(self.t.part(sid))

    def of(self, sids) -> tuple[float | None, list[str]]:
        """What these cost a month, and the names of those it leaves out. None when it would leave out all of them."""
        found = [(s, self.each(s)) for s in sids]
        missing = self.t.names({s for s, e in found if e is None})
        if found and all(e is None for _, e in found):
            return None, missing
        return round(sum(e for _, e in found if e), 2), missing

    def money(self, amount: float | None, times: float = 1) -> Money | str:
        return NOT_PRICED if amount is None else Money(amount * times, self.currency)


def bill_of(snap: TenantSnapshot, report: DataReport) -> Bill | None:
    t = tenant_of(snap, report)
    if t is None:
        return None
    book = price_book(snap.conn, snap.tenant)
    return Bill(t, book.monthly(), book.currency)


@source(
    "people-costs",
    "What each person costs",
    "What each person's licences cost a month and a year, at your prices.",
    ("users", "tenant_profile", "user_details", "admin_roles"),
    needs=(IDENTITY, TENANT),
    staff_only=True,
)
def people_costs(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    bill = bill_of(snap, report)
    if bill is None:
        return
    t = bill.t
    roles = _admin_role_names(_roles(snap))
    section = Section(
        "What each person costs",
        [
            "Account",
            "Department",
            "Sign-in",
            "Paid licences",
            "Cost / month",
            "Cost / year",
            "Beside the main plan / month",
            "Calling / month",
            "Not priced",
            "Admin roles",
            "Created",
            "Last sign-in",
        ],
        intro="At the prices on the Licence prices page. A trial costs nothing until it's bought, and a licence with "
        "no price isn't in the cost.",
        empty="Nobody has a paid licence.",
        optional=("Beside the main plan / month", "Calling / month", "Not priced", "Admin roles", "Created"),
    )
    if not t.details:
        section.unread += ("Department",)
    if snap.objects("admin_roles", "role_assignment") is None:
        section.unread += ("Admin roles",)
    rows = []
    for u in by_name(t.users):
        paid = t.paid(u)
        if not paid:
            continue
        cost, missing = bill.of(paid)
        beside, _ = bill.of(s for s in paid if not t.is_main(s))
        calling, _ = bill.of(s for s in paid if t.kind(s) == "Phone and calling")
        rows.append((cost, u, paid, beside, calling, missing))
    for cost, u, paid, beside, calling, missing in sorted(rows, key=lambda r: -(r[0] or 0)):
        section.add(
            [
                account(u),
                t.detail(u, "department"),
                signs_in(u),
                t.names(paid),
                bill.money(cost),
                bill.money(cost, 12),
                bill.money(beside),
                bill.money(calling),
                missing,
                roles.get(u["_id"], []),
                day(u.get("createdDateTime")),
                signed_in(u),
            ],
            key=u["_id"],
            person=u["_id"],
        )
    report.sections = [section]


@source(
    "costs-by-group",
    "What each department costs",
    "What the licences of each department, office, company, job title, manager and country cost, at your prices.",
    ("users", "tenant_profile", "user_details"),
    needs=(IDENTITY, TENANT),
    staff_only=True,
)
def costs_by_group(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    bill = bill_of(snap, report)
    if bill is None or needs_details(snap, report):
        return
    t = bill.t
    paid = [u for u in t.users if t.paid(u)]
    section = Section(
        "What each department costs",
        [
            "Name",
            "Group by",
            "Licensed people",
            "Licences",
            "Cost / month",
            "Cost / year",
            "Each person / month",
            "On blocked accounts / month",
            "Not priced",
        ],
        intro="Licences somebody has, at the prices on the Licence prices page. Spare ones aren't anybody's, and "
        "each of a kind counts at its full price even when some are on trial, so the bill can be a little different.",
        empty="Nobody has a paid licence.",
        about=("Name", "Group by"),
        group="Group by",
        ask="Group by",
    )
    parts = [(label, name, us, bill.of(s for u in us for s in t.paid(u))[0]) for label, name, us in grouped(t, paid)]
    ways = {label: at for at, (label, *_) in enumerate(parts)}
    for label, name, people, _ in sorted(parts, key=lambda p: (ways[p[0]], -(p[3] or 0))):
        held = [s for u in people for s in t.paid(u)]
        cost, missing = bill.of(held)
        off, _ = bill.of(s for u in people if signs_in(u) == BLOCKED for s in t.paid(u))
        amounts = [bill.money(cost), bill.money(cost, 12), bill.money(cost, 1 / len(people)), bill.money(off)]
        section.add([name, label, len(people), len(held), *amounts, missing])
    report.sections = [section]


@source(
    "licence-price-sources",
    "Where each price comes from",
    "The price used for each paid licence, whether it's yours or Microsoft's list price, and its share of the bill.",
    ("tenant_profile",),
    needs=(TENANT,),
    staff_only=True,
)
def price_sources(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    skus = snap.objects("tenant_profile", "subscribed_sku")
    if skus is None:
        report.unavailable = NO_LICENCES
        return
    subs = snap.objects("tenant_profile", "company_subscription")
    book = price_book(snap.conn, snap.tenant)
    paid = [(s, n, book.get(s.get("skuPartNumber"))) for s in skus if not is_free(s) and (n := paid_units(s, subs))]
    total = sum(n * p.monthly for _, n, p in paid if p)
    section = Section(
        "Where each price comes from",
        [
            "Licence",
            "Paid for",
            "Price / month",
            "Price is from",
            "How it's made up",
            "Cost / month",
            "Share of the bill",
        ],
        intro="Set your own on the Licence prices page.",
        empty="This client pays for no licences.",
    )
    for s, n, price in sorted(
        paid, key=lambda r: (-(r[1] * r[2].monthly if r[2] else 0), sku_name(r[0].get("skuPartNumber")))
    ):
        name = sku_name(s.get("skuPartNumber"))
        if price is None:
            section.add([name, n, NOT_PRICED, "Nowhere", "", NOT_PRICED, ""])
            continue
        cost = n * price.monthly
        where = "List price" if price.source == "list" else "Your price"
        each, all_of_them = Money(price.monthly, book.currency), Money(cost, book.currency)
        section.add([name, n, each, where, price.explained, all_of_them, share(round(cost * 100), round(total * 100))])
    report.sections = [section]


FEWER, MORE, FITS = "Fewer", "More", "The same"


@source(
    "renewal-costs",
    "What renews and what it costs",
    "Each subscription still to renew, what it costs at your prices, and whether to renew for fewer or more licences.",
    ("tenant_profile",),
    needs=(TENANT,),
    staff_only=True,
)
def renewal_costs(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    skus, subs = (snap.objects("tenant_profile", k) for k in ("subscribed_sku", "company_subscription"))
    if skus is None or subs is None:
        report.unavailable = NO_LICENCES
        return
    by_sku = {s["skuId"]: s for s in skus if isinstance(s.get("skuId"), str)}
    book = price_book(snap.conn, snap.tenant)
    live = [
        s
        for s in subs
        if s.get("isTrial") is not True
        and _status(s.get("status")) in ("Active", "Grace period")
        and not is_free(by_sku.get(s.get("skuId"), {}))
    ]
    beside = Counter(s.get("skuId") for s in live)
    section = Section(
        "What renews and what it costs",
        [
            "Licence",
            "Renews",
            "Within",
            "Month",
            "Licences in it",
            "Given out, of all bought",
            "Spare",
            "Renew for",
            "Cost / month",
            "Cost / year",
            "Subscriptions of it",
        ],
        intro="Spare counts every subscription of that licence together. Trials end, so they aren't here.",
        empty="No paid subscription is due to renew.",
        about=(),
        optional=("Month", "Given out, of all bought", "Subscriptions of it"),
    )
    far = datetime.max.replace(tzinfo=now.tzinfo)
    dated = sorted(((parse_ts(s.get("nextLifecycleDateTime")), s) for s in live), key=lambda r: r[0] or far)
    for when, s in dated:
        sku = by_sku.get(s.get("skuId"), {})
        part = s.get("skuPartNumber") or sku.get("skuPartNumber")
        many = s.get("totalLicenses") if isinstance(s.get("totalLicenses"), int) else 0
        people = sku.get("appliesTo") != "Company" and bool(sku)
        working, used = working_units(sku), sku.get("consumedUnits") or 0
        spare = working - used if people else None
        size = "" if spare is None else FEWER if spare > 0 else MORE if spare < 0 else FITS
        price = book.get(part)
        cost = [Money(many * price.monthly * m, book.currency) for m in (1, 12)] if price else [NOT_PRICED] * 2
        section.add(
            [
                sku_name(part),
                day(when),
                _within((when - now).days) if when else "",
                f"{when:%B %Y}" if when else "",
                many,
                f"{used} of {working}" if people else "",
                spare if spare is not None else "",
                size,
                *cost,
                beside[s.get("skuId")],
            ]
        )
    report.sections = [section]


# -- What has changed ------------------------------------------------------------------------------


def _profiles(snap: TenantSnapshot) -> list[tuple[datetime, dict[str, object]]]:
    """How many of each paid licence were bought and given out at each kept collection (``_counts``), oldest first."""
    return [
        (
            when,
            _counts(
                _objects(snap, "tenant_profile", "subscribed_sku", rid),
                _objects(snap, "tenant_profile", "company_subscription", rid),
            ),
        )
        for when, rid in _runs(snap, "tenant_profile")
    ]


def _one_reading(report: DataReport, history: list) -> bool:
    """Whether there's nothing yet to compare with, saying so: an empty table would read as "nothing changed"."""
    if len(history) < 2:
        report.unavailable = (
            "There's nothing to compare yet. Office Sentry has to read this client on two different days first."
        )
        return True
    return False


@source(
    "licence-number-changes",
    "When the number of licences changed",
    "Each time more or fewer of a paid licence were bought, from Office Sentry's own history.",
    ("tenant_profile",),
    needs=(TENANT,),
)
def number_changes(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    if not snap.has("tenant_profile"):
        report.unavailable = NO_LICENCES
        return
    history = _profiles(snap)
    if _one_reading(report, history):
        return
    section = Section(
        "When the number of licences changed",
        ["Seen", "Licence", "What changed", "Before", "After", "Difference", "Given out then"],
        intro="Dated to the day for the latest month, and to the month before that. Trials count, free licences don't.",
        empty=f"Nothing has changed since {day(history[0][0])}, when this client's history starts.",
        compare=False,
    )
    rows = []
    for (_, old), (when, new) in zip(history, history[1:], strict=False):
        for sid in old.keys() | new.keys():
            before, after = old.get(sid), new.get(sid)
            a, b = before.bought if before else 0, after.bought if after else 0
            if a == b:
                continue
            what = "Bought more" if b > a else "Cut down"
            what = "New here" if before is None else "Gone" if not b else what
            rows.append((when, [day(when), (after or before).name, what, a, b, b - a, after.assigned if after else 0]))
    for _, row in sorted(rows, key=lambda r: (r[0], r[1][1]), reverse=True):
        section.add(row)
    report.sections = [section]


@source(
    "licence-swaps",
    "People moved to another licence",
    "Who was moved from one paid licence to another, and when, from Office Sentry's own history.",
    ("users", "tenant_profile"),
    needs=(TENANT,),
)
def licence_swaps(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    t = tenant_of(snap, report)
    if t is None:
        return
    history = [(when, _held_at(snap, rid)) for when, rid in _runs(snap, "users")]
    if _one_reading(report, history):
        return
    section = Section(
        "People moved to another licence",
        ["Seen", "Account", "From", "To"],
        intro="Lost one paid licence and got another between two readings: a day apart in the latest month, a month "
        "apart before that.",
        empty=f"Nobody has been moved since {day(history[0][0])}, when this client's history starts.",
        compare=False,
    )
    swaps: dict[tuple[datetime, str], tuple[str, set[str], set[str]]] = {}
    for m in _moves(history, {}, lambda sid: not is_free(t.skus.get(sid, {}))):
        found = swaps.setdefault((m.seen, m.uid), (m.account, set(), set()))
        found[2 if m.change == ASSIGNED else 1].add(m.sku)
    for (when, uid), (who, lost, got) in sorted(swaps.items(), key=lambda s: s[0], reverse=True):
        if lost and got:
            section.add([day(when), who, t.names(lost), t.names(got)], person=uid)
    report.sections = [section]


@source(
    "spare-licences",
    "How long licences have been spare",
    "Since when each paid licence has had some spare, the fewest there have been, and how fast they're given out.",
    ("tenant_profile", "users"),
    needs=(TENANT,),
)
def spare_licences(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    t = tenant_of(snap, report)
    if t is None:
        return
    profiles, people = _profiles(snap), [(when, _held_at(snap, rid)) for when, rid in _runs(snap, "users")]
    if _one_reading(report, profiles):
        return
    end, latest = profiles[-1]
    start = end - timedelta(days=PACE_DAYS)
    watched = min((end - profiles[0][0]).days, PACE_DAYS)
    counted = min((people[-1][0] - people[0][0]).days, PACE_DAYS)
    moves = [m for m in _moves(people, {}, lambda sid: True) if m.seen > start]
    given, back = (Counter(m.sku for m in moves if (m.change == ASSIGNED) is way) for way in (True, False))
    section = Section(
        "How long licences have been spare",
        [
            "Licence",
            "Spare",
            "Spare since",
            "Fewest spare",
            "Days looked at",
            "Given out",
            "Taken back",
            "Months left",
        ],
        intro=f"Fewest spare, given out and taken back are over the days looked at, up to {PACE_DAYS}. Months left is "
        "how long the spare ones last at that pace.",
        empty="This client pays for no licences.",
        compare=False,
    )
    for sid, c in sorted(latest.items(), key=lambda i: i[1].name.lower()):
        spare, since = c.bought - c.assigned, ""
        for when, then in reversed(profiles):
            if sid not in then or then[sid].bought - then[sid].assigned <= 0:
                break
            since = day(when)
        lately = [then[sid] for when, then in profiles if when >= start and sid in then]
        net = given[sid] - back[sid]
        months = round(max(spare, 0) / (net * 30 / counted), 1) if net > 0 and counted >= 30 else ""
        fewest = min(x.bought - x.assigned for x in lately)
        section.add([c.name, spare, since, fewest, watched, given[sid], back[sid], months], key=sid)
    if counted < 30:
        report.notes.append(
            f"There are only {plural(counted, 'day')} of history so far, so months left isn't worked out. It needs 30."
        )
    report.sections = [section]


@source(
    "waste-by-month",
    "Licence waste month by month",
    "How many paid licences were spare or on blocked accounts at the end of each month, and what they cost.",
    ("tenant_profile", "users"),
    needs=(TENANT,),
    staff_only=True,
)
def waste_by_month(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    bill = bill_of(snap, report)
    if bill is None:
        return
    people = [(when, _held_at(snap, rid)) for when, rid in _runs(snap, "users")]
    profiles = _profiles(snap)
    if _one_reading(report, profiles):
        return
    section = Section(
        "Licence waste month by month",
        [
            "Month",
            "Licence",
            "Paid for",
            "Spare",
            "On blocked accounts",
            "Total",
            "Cost / month",
            "From the month before",
        ],
        intro="At today's prices. This month is so far. Accounts nobody signs in to are left out, because old sign-in "
        "dates aren't kept, so this can be less than Licence waste says today.",
        empty="This client pays for no licences.",
        compare=False,
        group="Month",
    )
    keep = shared_needing_licence(snap)
    months: dict[str, tuple[datetime, dict]] = {when.strftime("%Y-%m"): (when, counts) for when, counts in profiles}
    before: dict[str, int] | None = None
    rows = []
    for month in sorted(months):
        when, counts = months[month]
        read = [held for at, held in people if at.strftime("%Y-%m") <= month]
        off: Counter = Counter()
        for uid, h in (read[-1] if read else {}).items():
            if not h.enabled and uid not in keep:
                off.update(h.skus)
        now_wasted: dict[str, int] = {}
        for sid, c in sorted(counts.items(), key=lambda i: i[1].name.lower()):
            if not c.paid:
                continue
            spare = max(c.paid - c.assigned, 0)
            wasted = now_wasted[sid] = min(spare + off[sid], c.paid)
            each = bill.prices.get(bill.t.part(sid))
            cost = NOT_PRICED if each is None else bill.money(wasted * each)
            change = "" if before is None else wasted - before.get(sid, 0)
            blocked = off[sid] if read else "Not known"
            rows.append((month, [f"{when:%B %Y}", c.name, c.paid, spare, blocked, wasted, cost, change]))
        before = now_wasted
    for _, row in sorted(rows, key=lambda r: r[0], reverse=True):
        section.add(row)
    report.sections = [section]
