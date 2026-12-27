"""The library entries that put licences together with departments, prices, mailboxes, devices, use and history. One
made-up client has a case of each, and somebody each one mustn't list."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import store
from officesentry.collectors.base import REGISTRY
from officesentry.reports import data_reports, registry, views
from officesentry.reports.identity_reports import Money
from officesentry.reports.specific import ENTRIES, Family, licences_joined, usage_tables
from officesentry.reports.specific.judge import as_report, judge, opening
from tests import devicedata as dd
from tests import graphdata as gd
from tests import licencedata as ld
from tests import usagedata as ud
from tests.seed import seed_tenant
from tests.test_copilot import COPILOT_SKU
from tests.test_licence_changes import _collect, _price
from tests.test_specific_licences import SUITE, _found, _installed, _sku, _wrong

E5 = ("AAD_PREMIUM", "AAD_PREMIUM_P2", "INTUNE_A", "ATP_ENTERPRISE", "EXCHANGE_S_ENTERPRISE", "SHAREPOINTENTERPRISE")
SKUS = [
    _sku("bp", "SPB", 12, 8, plans=SUITE),
    _sku("e5", "SPE_E5", 1, 1, plans=(*E5, "WIN10_PRO_ENT_SUB")),
    _sku("exo", "EXCHANGESTANDARD", 2, 3, plans=("EXCHANGE_S_STANDARD",)),
    _sku("visio", "VISIOCLIENT", 2, 2),
    _sku("project", "PROJECTPROFESSIONAL", 1, 1),
    _sku("pbi", "POWER_BI_PRO", 1, 1),
    _sku("flow", "FLOW_FREE", 10000, 1),
    _sku("apps", "POWERAPPS_PER_USER", 1, 1),
    _sku("sales", "DYN365_ENTERPRISE_SALES", 1, 1),
    _sku("calls", "MCOPSTN1", 1, 1),
    _sku("p2", "AAD_PREMIUM_P2", 1, 1, plans=("AAD_PREMIUM_P2",)),
    _sku("rooms", "Microsoft_Teams_Rooms_Pro", 1, 1),
    {**COPILOT_SKU, "prepaidUnits": {"enabled": 3}},
]
SUBSCRIPTIONS = [
    ld.subscription("s-bp", "bp", "SPB", total=8, ends_in=20),
    ld.subscription("s-bp2", "bp", "SPB", total=4, ends_in=200),
    ld.subscription("s-e5", "e5", "SPE_E5", total=1, ends_in=80),
    ld.subscription("s-exo", "exo", "EXCHANGESTANDARD", total=2, ends_in=120),
    ld.subscription("s-trial", "visio", "VISIOCLIENT", trial=True, total=1, ends_in=10),
]


def _person(name, *skus, at=("Sales", "Rep", "London", "Acme", "United Kingdom"), under="Ann", made=-400, **more):
    """An account, with its department, job title, office, company and country, and who it reports to."""
    where = dict(zip(("department", "jobTitle", "officeLocation", "companyName", "country"), at, strict=True))
    boss = {"id": under.lower(), "displayName": under, "userPrincipalName": f"{under.lower()}@x.com"}
    user = ld.user(name.lower(), name, [ld.state(s) for s in skus], enabled=more.pop("enabled", True))
    return {**user, **where, "manager": boss, "createdDateTime": ld.days_from_now(made), **more}


NOBODY = (None, None, None, None, None)
FINANCE = ("Finance", "Clerk", "Leeds", "Beta", "England")
MAILBOX = {"at": NOBODY, "enabled": False}
USERS = [
    _person("Ann", "bp", "visio", "calls"),
    _person("Bob", "bp", enabled=False),
    _person("Cat", "e5", "sku-cop", at=FINANCE, usageLocation="US"),
    _person("Dan", "exo", at=("sales ", "Rep", "London", "Acme", "GB")),
    _person("Eve", "pbi", at=FINANCE, under="Cat"),
    _person("Fay", "project", at=NOBODY, userType="Guest"),
    _person("Gus", "flow", at=FINANCE),
    _person("Hal", "bp", "sales", "p2", "apps", at=("Ops", "Rep", "London", "Acme", "Atlantis"), made=-5),
    _person("Ivy", "bp", "sku-cop"),
    _person("Joe", "sku-cop", at=FINANCE),
    _person("Kim", at=FINANCE),
    _person("Lou", "bp", "visio"),
    _person("Info", "exo", **MAILBOX),
    _person("Big", **MAILBOX),
    _person("Kept", "exo", **MAILBOX),
    _person("Den", "bp", **MAILBOX),
    _person("Hub", "rooms", **MAILBOX),
    _person("Van", "bp", **MAILBOX),
]
for _user in USERS:
    _user["licenseAssignmentStates"] = [
        {**s, "lastUpdatedDateTime": ld.days_from_now(-30 if _user["id"] == "joe" else -200)}
        for s in _user["licenseAssignmentStates"]
    ]


def _box(name, kind, **more):
    ids = {
        "ExternalDirectoryObjectId": name.lower(),
        "Guid": f"g-{name}",
        "PrimarySmtpAddress": f"{name.lower()}@x.com",
    }
    return {**ids, "DisplayName": name, "RecipientTypeDetails": kind, "GrantSendOnBehalfTo": [], **more}


BOXES = [
    _box("Info", "SharedMailbox"),
    _box("Big", "SharedMailbox", LitigationHoldEnabled=True),
    _box("Kept", "SharedMailbox", ArchiveStatus="Active"),
    _box("Den", "RoomMailbox"),
    _box("Hub", "RoomMailbox"),
    _box("Van", "EquipmentMailbox"),
    _box("Ann", "UserMailbox"),
]
EXCHANGE = {
    **gd.EXCHANGE,
    "Get-Mailbox": BOXES,
    "Get-MailboxStatistics": [{"TotalItemSize": "1 GB (1,073,741,824 bytes)", "ItemCount": 5}],
}


def _device(number, name, system):
    return {**dd.MANAGED_DEVICES[0], "id": f"m{number}", "deviceName": f"PC{number}", "operatingSystem": system} | {
        "userId": name.lower(),
        "userPrincipalName": f"{name.lower()}@x.com",
        "azureADDeviceId": f"d{number}",
    }


DEVICES = [_device(1, "Ann", "Windows"), _device(2, "Dan", "Windows"), _device(3, "Cat", "iOS")]
ROLES = [
    {
        "id": f"r-{name}",
        "roleDefinitionId": gd.GA,
        "principalId": name.lower(),
        "directoryScopeId": "/",
        "principal": gd._user_principal(name.lower(), name, f"{name.lower()}@x.com"),
    }
    for name in ("Ann", "Cat")
]
PREMIUM, ENTERPRISE = "MICROSOFT 365 BUSINESS PREMIUM", "MICROSOFT 365 E5"
ACTIVE = [
    ud.active_user("ann@x.com", [PREMIUM], exchange=1, teams=1, onedrive=2, sharepoint=45),
    ud.active_user("bob@x.com", [PREMIUM], exchange=5),
    ud.active_user("cat@x.com", [ENTERPRISE], exchange=1, teams=2, onedrive=2, sharepoint=2),
    ud.active_user("dan@x.com", ["EXCHANGE ONLINE (PLAN 1)"], exchange=60),
    ud.active_user("eve@x.com", ["POWER BI PRO"], licensed=False),
    ud.active_user("fay@x.com", ["PROJECT PLAN 3"], licensed=False),
    ud.active_user("gus@x.com", ["MICROSOFT POWER AUTOMATE FREE"], exchange=4, licensed=False),
    ud.active_user("hal@x.com", [PREMIUM], exchange=3),
    ud.active_user("ivy@x.com", [PREMIUM], exchange=120),
    ud.active_user("joe@x.com", ["MICROSOFT 365 COPILOT"], exchange=300, licensed=False),
    ud.active_user("kim@x.com", [], exchange=40, licensed=False),
]
APPS = [
    ud.app_user("ann@x.com", 1, word=("Windows",), outlook=("Windows", "Mobile")),
    ud.app_user("cat@x.com", 1, excel=("Web",)),
    ud.app_user("ivy@x.com"),
]
INSTALLS = [
    _installed("Ann", "MICROSOFT 365 APPS FOR ENTERPRISE", 20),
    _installed("Kim", "MICROSOFT 365 APPS FOR ENTERPRISE", 90),
    _installed("Ivy", "VISIO PLAN 2", 90),
]
COPILOT_USE = [ud.copilot_user("cat@x.com", 1, word=1), ud.copilot_user("ivy@x.com"), ud.copilot_user("joe@x.com")]
OUTLOOKS = [ud.mail_app_user("cat@x.com", outlookForWindows=["Outlook 2016"])]
USE = {"active": ACTIVE, "apps": APPS, "copilot": COPILOT_USE, "mail_apps": OUTLOOKS}

# The departments, offices, companies, job titles, managers and countries people there are in.
EVERY_WAY = (
    "Acme, Ann, Beta, Cat, Clerk, Finance, Leeds, London, Not set, Ops, Rep, Sales, United Kingdom, United States"
)

# What each entry has to list for that client, and nothing else: what its rows say in one column, each once.
FINDS = {
    "licensed-people": "ann, bob, cat, dan, den, eve, fay, hal, hub, info, ivy, joe, kept, lou, van",
    "licensed-people-several": "ann, cat, hal, ivy, lou",
    "licensed-people-no-main": "dan, eve, fay, hub, info, joe, kept",
    "licensed-admins": "ann, cat",
    "licensed-country-differs": "cat",
    "licences-by-department": EVERY_WAY,
    "licences-odd-one-out": (
        "DYN365_ENTERPRISE_SALES, Domestic Calling Plan, Exchange Online (Plan 1), Microsoft 365 Copilot, "
        "Microsoft Entra ID P2, POWERAPPS_PER_USER"
    ),
    "shared-licence-not-needed": "info",
    "shared-licence-missing": "big",
    "rooms-with-licence": "den, van",
    "rooms-with-room-licence": "hub",
    "cost-people": "ann, bob, cat, dan, den, eve, fay, hal, hub, info, ivy, joe, kept, lou, van",
    "cost-starters": "hal",
    "cost-extras": "ann, lou",
    "cost-by-department": EVERY_WAY,
    "price-sources": (
        "DYN365_ENTERPRISE_SALES, Domestic Calling Plan, Exchange Online (Plan 1), Microsoft 365 Business Premium, "
        "Microsoft 365 Copilot, Microsoft 365 E5, Microsoft Entra ID P2, Microsoft_Teams_Rooms_Pro, "
        "POWERAPPS_PER_USER, Power BI Pro, Project Plan 3, Visio Plan 2"
    ),
    "renewal-costs": "Exchange Online (Plan 1), Microsoft 365 Business Premium, Microsoft 365 E5",
    "renewals-fewer": "Microsoft 365 Business Premium",
    "renewals-split": "Microsoft 365 Business Premium",
    "cost-of-use": "Microsoft 365 Business Premium, Microsoft 365 E5",
    "covered-people": "ann, cat, dan, eve, gus, hal, ivy, joe, kim, lou",
    "covered-no-p1": "dan, eve, gus, joe, kim",
    "covered-admins-no-p2": "ann",
    "covered-no-intune": "dan, eve, gus, joe, kim",
    "covered-no-defender": "ann, dan, hal, ivy, lou",
    "covered-departments": "Finance, Ops, Sales",
    "covered-departments-mixed": "Finance, Sales",
    "intune-no-device": "bob, den, hal, ivy, lou, van",
    "device-no-intune": "dan",
    "windows-licence-no-pc": "cat",
    "extras": "ann, cat, dan, eve, fay, gus, hal, hub, info, ivy, joe, kept, lou",
    "extras-free": "gus",
    "use-by-department": "Acme, Beta, Finance, Leeds, London, Ops, Sales, United Kingdom, United States",
    "use-by-department-none": "SharePoint",
    "apps-by-department": "Excel, OneNote, Outlook, PowerPoint, Teams, Word",
    "where-by-department": "Mac, Mobile, Web, Windows",
    "copilot-by-department": "Finance, Sales",
    "use-last": "ann, bob, cat, dan, den, eve, fay, gus, hal, hub, info, ivy, joe, kept, kim, lou, van",
    "use-never": "eve, fay",
    "use-starters": "hal",
    "use-blocked": "bob",
    "use-no-licence": "gus",
    "use-missing": "den, hub, info, kept, lou, van",
    "never-installed": "ann, bob, cat, fay, hal, ivy",
    "installed-no-licence": "ivy, kim",
    "copilot-one-app": "cat",
    "copilot-no-main-plan": "joe",
    "copilot-old-outlook": "cat",
}
# The same, from three months of history.
HISTORY = {
    "licence-numbers": "Exchange Online (Plan 1), Microsoft 365 Business Premium, Power BI Pro",
    "licence-numbers-down": "Microsoft 365 Business Premium",
    "licence-swaps": "cat, gus",
    "spare-since": "Exchange Online (Plan 1), Microsoft 365 Business Premium, Power BI Pro, Visio Plan 2",
    "spare-never-needed": "Visio Plan 2",
    "spare-running-out": "Visio Plan 2",
    "waste-by-month": "Exchange Online (Plan 1), Microsoft 365 Business Premium, Power BI Pro, Visio Plan 2",
}
SECOND = {"licence-number-changes", "licence-swaps", "waste-by-month"}
COLUMN = {"licences-odd-one-out": 2, "use-by-department-none": 3, "apps-by-department": 3, "where-by-department": 3}


def _lists(db, tenant_id, wanted):
    """Each entry that doesn't list what it should, with what it lists."""
    found = {k: _found(db, tenant_id, [k], COLUMN.get(k, int(ENTRIES[k].report in SECOND)))[k] for k in wanted}
    return _wrong({k: v if isinstance(v, str) else sorted(set(v)) for k, v in found.items()}, wanted)


def _made(db, tenant_id, key):
    tenant = store.get_tenant(db, tenant_id)
    return data_reports.build(db, tenant, key, datetime.now(UTC), opens=data_reports.everything)


def _rows(db, tenant_id, key):
    report = _made(db, tenant_id, key)
    assert report.unavailable is None, report.unavailable
    return [[str(c) for c in row] for row in report.sections[0].rows]


def _mine():
    families = {id(f): f for f in vars(licences_joined).values() if isinstance(f, Family)}
    return [e for f in families.values() for e in f.entries]


SOURCES = sorted({e.report for e in _mine()})


@pytest.fixture
def everything(db, two_tenants, monkeypatch):
    """The client above, collected the way the worker does."""
    monkeypatch.setattr(ud, "ACTIVATIONS", INSTALLS)
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", ROLES)
    monkeypatch.setattr(gd, "ROLE_ELIGIBILITY", [])
    monkeypatch.setattr(dd, "MANAGED_DEVICES", DEVICES)
    for part, price in (("SPB", 18), ("VISIOCLIENT", 12), ("MCOPSTN1", 10)):
        _price(db, part, price)
    bought = {"skus": SKUS, "subscriptions": SUBSCRIPTIONS}
    seed_tenant(db, two_tenants[0], users=USERS, usage_kw=USE, exchange=EXCHANGE, **bought)
    return two_tenants[0]


def test_every_entry_is_seen_finding_something():
    """One nobody has seen work could say "none" for ever."""
    seen = {**FINDS, **HISTORY}
    assert all(seen.values())
    assert {e.key for e in _mine()} == seen.keys()


def test_each_entry_finds_what_it_is_named_for(db, everything):
    assert _lists(db, everything, FINDS) == {}


def test_a_cost_leaves_out_what_nobody_has_priced_and_says_so(db, everything):
    people = {r[0].partition("@")[0]: r[4:9] for r in _rows(db, everything, "people-costs")}
    assert people["ann"] == ["£40.00", "£480.00", "£22.00", "£10.00", ""]
    assert people["ivy"] == ["£18.00", "£216.00", "Not priced", "£0.00", "Microsoft 365 Copilot"]
    assert people["dan"][0] == "Not priced"  # and not £0.00, which would read as free
    groups = {(r[0], r[1]): r[2:8] for r in _rows(db, everything, "costs-by-group")}
    assert groups["Sales", "Department"] == ["5", "9", "£106.00", "£1,272.00", "£21.20", "£18.00"]
    assert groups["Finance", "Department"][2] == "Not priced"
    uses = {r[0]: r[1:] for r in _rows(db, everything, "licence-cost-of-use")}
    assert uses["Microsoft 365 Business Premium"] == ["7", "3", "1", "3", "£18.00", "£42.00"]


def test_every_way_of_splitting_the_business_counts_each_person_once(db, everything):
    people = {r[1]: 0 for r in _rows(db, everything, "costs-by-group")}
    for r in _rows(db, everything, "costs-by-group"):
        people[r[1]] += int(r[2])
    assert set(people.values()) == {len(_rows(db, everything, "licensed-people"))}


def test_microsofts_list_price_is_told_from_your_own(db, everything):
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('currency', 'USD')")  # what they're built in for
    rows = _made(db, everything, "licence-price-sources").sections[0]
    at = views.column_slugs(rows).index("price-is-from")
    said = {}
    for row in rows.rows:
        said.setdefault(str(row[at]), set()).add(str(row[0]))
    assert said["Your price"] == {"Domestic Calling Plan", "Microsoft 365 Business Premium", "Visio Plan 2"}
    assert {"Microsoft 365 E5", "Power BI Pro"} <= said["List price"]


def test_what_changed_comes_from_the_kept_history(db, two_tenants):
    alpha = two_tenants[0]
    _price(db, "SPB", 18)

    def read(days, bought, **held):
        """What was bought (and given out) of each licence that many days ago, and who had what."""
        parts = {"bp": "SPB", "exo": "EXCHANGESTANDARD", "visio": "VISIOCLIENT", "pbi": "POWER_BI_PRO"}
        skus = [_sku(k, parts[k], n, used) for k, (n, used) in bought.items()]
        users = [_person(n, *s.split(), enabled=n != "Bob" or days > 60) for n, s in held.items()]
        for key in ("tenant_profile", "users"):
            run = _collect(db, alpha, key, skus=skus, users=users, subscriptions=[])
            at = ld.days_from_now(-days)
            db.execute("UPDATE runs SET finished_at = ?, started_at = ? WHERE id = ?", (at, at, run))

    rest = {"Ann": "bp visio", "Bob": "bp", "Dan": "visio"}
    read(100, {"bp": (10, 9), "exo": (4, 4), "visio": (5, 2)}, **rest, Cat="exo", Eve="", Fay="", Gus="exo")
    read(60, {"bp": (10, 7), "exo": (5, 5), "visio": (5, 3)}, **rest, Cat="bp", Eve="visio", Fay="", Gus="exo")
    read(20, {"bp": (8, 8), "exo": (5, 5), "visio": (5, 4)}, **rest, Cat="bp", Eve="visio", Fay="visio", Gus="exo")
    now = {"bp": (8, 8), "exo": (5, 5), "visio": (5, 4), "pbi": (3, 3)}
    read(0, now, **rest, Cat="bp", Eve="visio", Fay="visio", Gus="pbi")
    assert _lists(db, alpha, HISTORY) == {}
    spare = {r[0]: r[1:] for r in _rows(db, alpha, "spare-licences")}
    assert spare["Visio Plan 2"] == ["1", ld.days_from_now(-100)[:10], "1", "90", "2", "0", "1.5"]
    assert [r[2:4] for r in _rows(db, alpha, "licence-swaps")] == [
        ["Exchange Online (Plan 1)", "Power BI Pro"],
        ["Exchange Online (Plan 1)", "Microsoft 365 Business Premium"],
    ]
    # Three spare and one on Bob's blocked account, two months ago; the spare ones have been given up since.
    premium = [r[3:7] for r in _rows(db, alpha, "waste-by-month") if r[1] == "Microsoft 365 Business Premium"]
    assert premium[0] == ["0", "1", "1", "£18.00"] and premium[-2:] == [
        ["3", "1", "4", "£72.00"],
        ["1", "0", "1", "£18.00"],
    ]


@pytest.mark.parametrize("key", SOURCES)
def test_a_client_never_read_is_told_so(db, two_tenants, key):
    assert _made(db, two_tenants[1], key).unavailable


HISTORIES = {"licence-number-changes", "licence-swaps", "spare-licences", "waste-by-month"}


@pytest.mark.parametrize("key", SOURCES)
def test_what_was_never_read_is_not_taken_for_none(db, everything, key):
    """With one of its data sources never read, a table says so, or an entry that looks at it can't say "none"."""
    if key in HISTORIES:  # one reading: nothing to compare with yet
        assert "two different days" in _made(db, everything, key).unavailable
        return
    for collector in registry.SOURCES[key].collectors:
        db.execute("SAVEPOINT before")
        db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector = ?", (everything, collector))
        report = _made(db, everything, key)
        assert not report.failed, collector
        # Its number is only an answer when everything it's made from was read (``judge``).
        assert report.unavailable or REGISTRY[collector].title in report.gaps, collector
        db.execute("ROLLBACK TO before")
        db.execute("RELEASE before")


def test_hidden_names_are_said_and_not_shown_as_nobody(db, two_tenants):
    seed_tenant(db, two_tenants[0], users=USERS, skus=SKUS, usage_kw={**USE, "concealed": True})
    for key in ("use-by-department", "people-use", "desktop-installs", "copilot-holders", "licence-cost-of-use"):
        assert "hides people's names" in _made(db, two_tenants[0], key).unavailable, key


def test_money_is_for_staff_and_each_table_asks_for_the_area_of_everything_in_it(db, everything):
    areas = {"identity": "reports.identity", "email": "reports.email", "devices": "reports.devices"}
    of = {"users": "identity", "user_details": "identity", "admin_roles": "identity"}
    of |= {"mailboxes": "email", "mailbox_usage": "email", "devices": "devices"}
    for key in SOURCES:
        made = registry.SOURCES[key]
        rows = [] if key in HISTORIES else _made(db, everything, key).sections[0].rows
        assert made.staff_only or not any(isinstance(c, Money) for r in rows for c in r), key
        assert "reports.tenant" in made.needs, key
        # The licence reports already say who has what, and whether they're blocked, to anybody who opens those.
        shown = {of[c] for c in made.collectors if c in of} - ({"identity"} if key in IN_LICENCE_REPORTS else set())
        assert {areas[a] for a in shown} <= set(made.needs), key
    assert registry.SOURCES["waste-by-month"].staff_only


IN_LICENCE_REPORTS = {"licensed-mailboxes", "licence-swaps", "spare-licences", "waste-by-month"}


def test_each_way_to_split_the_business_can_be_picked_in_one_report(db, everything):
    ways = {"Department", "Office", "Company", "Job title", "Manager", "Country"}
    for key, needs in (
        ("licences-by-group", ways),
        ("costs-by-group", ways),
        ("use-by-department", ways - {"Job title", "Manager"}),
    ):
        section = _made(db, everything, key).sections[0]
        at = views.column_slugs(section).index("group-by")
        assert {str(row[at]) for row in section.rows} == needs, key


def test_a_number_microsoft_leaves_blank_is_not_an_app_never_installed():
    none, blank = {"windows": 0, "mac": 0, "mobile": 0}, {"windows": None, "mac": 0, "mobile": 0}
    person = {"activations": []}
    said = [
        usage_tables._installed(person, [a], False) for a in (none, blank, {**blank, "mac": 1}, {**none, "mobile": 1})
    ]
    assert said == ["No", "Not known", "Yes", "Yes"]
    said = [usage_tables._installed(who, [], new) for who, new in ((None, False), (person, False), (person, True))]
    assert said == ["Not known", "No", "Not known"]  # not in the report at all, in it with none, given it days ago
    assert (usage_tables._computers([blank]), usage_tables._computers([none]), usage_tables._computers([])) == (
        "Not known",
        0,
        0,
    )


def test_somebody_the_apps_report_leaves_out_is_not_counted_as_not_using_them(db, everything):
    """Hal has a licence for the Office apps and email 3 days ago. Microsoft's report on the apps doesn't list them."""
    ops = {(r[2], r[3]) for r in _rows(db, everything, "use-by-department") if r[0] == "Ops"}
    assert ("Service", "Email") in ops and ("Service", "Office apps") not in ops
    assert not any(kind in ("App", "Where") for kind, _ in ops)
    unused = {r[0].partition("@")[0]: r[6] for r in _rows(db, everything, "people-use")}
    assert "Teams" in unused["hal"] and "Office apps" not in unused["hal"] and "Office apps" in unused["ivy"]


def test_a_licence_given_days_ago_is_not_one_nobody_uses(db, two_tenants):
    sam = _person("Sam", "bp")
    sam["licenseAssignmentStates"][0]["lastUpdatedDateTime"] = ld.days_from_now(-3)
    use = {"active": [ud.active_user("sam@x.com", [PREMIUM])], "apps": [ud.app_user("sam@x.com")]}
    seed_tenant(db, two_tenants[0], users=[sam], usage_kw=use, skus=SKUS)
    (row,) = _rows(db, two_tenants[0], "people-use")
    assert row[4:6] == ["Not known", "Not known"]
    (row,) = [r for r in _rows(db, two_tenants[0], "desktop-installs") if r[1] == "Office"]
    assert row[3] == "Not known"


def test_a_report_that_says_how_it_can_be_split_can_be(everything, db):
    """Its page offers each way the rows are split, under a heading each, and the dearest comes first in a cost."""
    for key in ("licences-by-department", "cost-by-department", "use-by-department"):
        entry = ENTRIES[key]
        shown = as_report(report := _made(db, everything, entry.report), entry, judge(report, entry))
        view = views.table_view(shown, 0, opening(entry), "/")
        assert view.ask and [g.label for g in view.groups][:2] == ["Department", "Office"], key
        assert {"Department", "Office", "Company", "Country"} <= {o.label for o in view.ask.options}, key
    costs = [r[4] for r in _made(db, everything, "costs-by-group").sections[0].rows if r[1] == "Department"]
    costs = [c if isinstance(c, Money) else 0 for c in costs]  # one with nothing priced comes last
    assert len(costs) == 4 and costs == sorted(costs, reverse=True)
