"""What's read since 2.29 about licences and use, and the library entries made from it. One made-up client, answered as
Microsoft does, has a case of each and somebody each one mustn't list."""

from __future__ import annotations

import pytest

from officesentry import clouds, service_plans, store
from officesentry.collectors import tenant_profile
from officesentry.collectors import usage as collector
from officesentry.collectors.base import REGISTRY
from officesentry.recording import Scrubber
from officesentry.reports import registry
from officesentry.reports.specific import Family, detail_tables, licences_read
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests import licencedata as ld
from tests import usagedata as ud
from tests.conftest import login, make_user
from tests.library_rows import entry_of
from tests.seed import seed_tenant
from tests.test_specific_licences import _found, _sku, _wrong
from tests.test_specific_licences_joined import _made, _person, _rows

OPS, FINANCE = ("Ops", "", "", "", ""), ("Finance", "", "", "", "")
SKUS = [
    _sku("bp", "SPB", 9, 8, plans=("TEAMS1", "EXCHANGE_S_STANDARD", "FORMS_PLAN_E1", "NEW_THING")),
    _sku("exo", "EXCHANGESTANDARD", 2, 1, plans=("EXCHANGE_S_STANDARD",)),
]
IDS = {p["servicePlanName"]: p["servicePlanId"] for p in SKUS[0]["servicePlans"]}


def _less(user, *plans):
    """Somebody with these services switched off in their first licence."""
    first, *rest = user["assignedLicenses"]
    return {**user, "assignedLicenses": [{**first, "disabledPlans": [IDS[p] for p in plans]}, *rest]}


USERS = [
    _person("Ann", "bp"),
    _person("Bob", "bp", enabled=False),
    _less(_person("Cat", "bp"), "TEAMS1", "NEW_THING"),
    _person("Dan", "exo", at=OPS),
    _person("Eve", "bp", at=OPS),
    _person("Fay", "bp", at=OPS),
    _person("Gus", "bp", at=FINANCE),
]
EVERYONE = [u["userPrincipalName"] for u in USERS]
ACTIVE = [
    {
        **ud.active_user(u, ["MICROSOFT 365 BUSINESS PREMIUM"], exchange=1, teams=1),
        "hasYammerLicense": u != "dan@x.com",
        "yammerLastActivityDate": ud.days_ago(9) if u == "ann@x.com" else None,
    }
    for u in EVERYONE
]
TEAMS = [
    ud.teams_user("ann@x.com", meetings=4, organised=2, minutes=(90, 30, 0), shared_with="Org;Fabrikam"),
    ud.teams_user("bob@x.com"),
    ud.teams_user("cat@x.com", meetings=2, minutes=(30, 0, 60), shared_with="Fabrikam"),
    ud.teams_user("dan@x.com", meetings=6),
    ud.teams_user("eve@x.com", meetings=1),
    ud.teams_user("fay@x.com", meetings=3),
    ud.teams_user("gus@x.com", meetings=50),
]
DEVICES = [
    ud.teams_device_user("ann@x.com", 1, "Windows", "iOS"),
    ud.teams_device_user("cat@x.com", 2, "AndroidPhone"),
    ud.teams_device_user("dan@x.com"),
    ud.teams_device_user("eve@x.com", 2, "Web"),
    {**ud.teams_device_user("fay@x.com", 2, "iOS"), "usedWindows": None},
]
ONEDRIVE = [
    ud.files_user("ann@x.com", 1, 8, 20, 2, 1),
    ud.files_user("cat@x.com"),
    {**ud.files_user("eve@x.com", 1, 3), "sharedExternallyFileCount": None},
]
SHAREPOINT = [ud.files_user("gus@x.com", 1, 3, 0, 0, 5, pages=7)]
PARTNER = "5e000009-0000-4000-8000-000000000009"
SUBSCRIPTIONS = [
    {**ld.subscription("s1", "bp", "SPB", total=5, ends_in=50), "ownerTenantId": PARTNER.upper()},
    {**ld.subscription("s2", "bp", "SPB", total=4, ends_in=90), "ownerTenantId": "someone-else"},
    {**ld.subscription("s3", "exo", "EXCHANGESTANDARD", total=2, ends_in=90), "ownerTenantId": None},
]
GROUPS = [
    {"id": "g1", "displayName": "Front desk", "assignedLicenses": [{"skuId": "bp", "disabledPlans": [IDS["TEAMS1"]]}]},
    {"id": "g2", "displayName": "Office", "assignedLicenses": [{"skuId": "bp", "disabledPlans": []}]},
]

# What each entry has to list for that client, and nothing else: what its rows say in the first column, each once.
FINDS = {
    "who-sold-each": "Exchange Online (Plan 1), Microsoft 365 Business Premium",
    "services-switched-off": "cat",
    "licence-set-up-differently": "Microsoft 365 Business Premium",
    "groups-switching-off": "Front desk",
    "teams-by-device": "ann, cat, eve, fay",
    "teams-only-on-phone": "cat",
    "meetings-each-department": "The rest, United Kingdom",
    "teams-other-organisations": "Fabrikam",
    "onedrive-use": "ann, cat, eve",
    "sharepoint-use": "gus",
    "shared-outside-lately": "ann, gus",
    "viva-engage-use": "ann, bob, cat, eve, fay, gus",
    "active-people-by-day": ", ".join(sorted(ud.days_ago(2 + back) for back in range(3))),
}


@pytest.fixture
def answers(monkeypatch):
    for name, rows in (("TEAMS", TEAMS), ("TEAMS_ON", DEVICES), ("ONEDRIVE", ONEDRIVE), ("SHAREPOINT", SHAREPOINT)):
        monkeypatch.setattr(ud, name, rows)


def _seed(db, tenant_id, **more):
    use = {"active": ACTIVE, **more.pop("usage_kw", {})}
    seed_tenant(
        db,
        tenant_id,
        **{"users": USERS, "skus": SKUS, "subscriptions": SUBSCRIPTIONS, "groups": GROUPS} | more,
        usage_kw=use,
    )
    return TenantSnapshot(db, store.get_tenant(db, tenant_id))


@pytest.fixture
def everything(db, two_tenants, answers):
    _seed(db, two_tenants[0])
    return two_tenants[0]


def _mine():
    return [
        e for f in {id(f): f for f in vars(licences_read).values() if isinstance(f, Family)}.values() for e in f.entries
    ]


SOURCES = sorted({e.report for e in _mine()})
BY_USE = ["teams-devices", "meetings-by-department", "teams-shared-with", "file-use", "engage-use"]


# -- What's kept ----------------------------------------------------------------------------------


def test_security_phone_numbers_are_kept_as_yes_or_no():
    said = {"id": "t", "technicalNotificationMails": [], "securityComplianceNotificationPhones": ["+44 20 7946 0000"]}
    kept = tenant_profile.organization(
        {**said, "privacyProfile": {"contactEmail": None, "statementUrl": "https://x.com/privacy", "other": 1}}
    )
    assert kept == {
        "id": "t",
        "technicalNotificationMails": [],
        "securityPhoneSet": True,
        "privacyProfile": {"contactEmail": None, "statementUrl": "https://x.com/privacy"},
    }
    assert tenant_profile.organization({"securityComplianceNotificationPhones": []}) == {"securityPhoneSet": False}
    assert tenant_profile.organization({"id": "t"}) == {"id": "t"}  # not sent isn't the same as empty


def test_no_phone_number_is_stored_or_recorded(db, two_tenants, monkeypatch):
    number, page = "+44 7700 900123", "https://fabrikam-group.example/privacy"
    org = {**gd.ORGANIZATION, "securityComplianceNotificationPhones": [number]}
    org |= {"privacyProfile": {"contactEmail": "dpo@x.com", "statementUrl": page}}
    monkeypatch.setattr(gd, "ORGANIZATION", org)
    snap = _seed(db, two_tenants[0])
    (kept,) = snap.objects("tenant_profile", "organization")
    assert kept["securityPhoneSet"] is True and number not in str(kept)
    scrubbed = str(Scrubber("5e000001-0000-4000-8000-000000000001", ["x.com"], {}).walk(org))
    assert number not in scrubbed and "dpo@x.com" not in scrubbed and "fabrikam" not in scrubbed


def test_services_switched_off_are_kept_by_licence():
    assert service_plans.switched_off([{"skuId": "a", "disabledPlans": ["P2", "P1"]}, {"skuId": "b"}]) == {
        "a": ["p1", "p2"]
    }
    assert service_plans.switched_off(None) == service_plans.switched_off([{"skuId": "a", "disabledPlans": []}]) == {}
    assert [service_plans.name(p) for p in ("TEAMS1", "FORMS_PLAN_E3", "NEW_THING")] == ["Teams", "Forms", "NEW_THING"]


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        ("PT0S", 0),
        ("PT1H2M3S", 3723),
        ("P1DT2H", 93600),
        ("PT4.5S", 4),
        ("01:02:03", 3723),
        ("", None),
        (None, None),
        ("P", None),
        (5, None),
    ],
)
def test_a_length_of_time_is_read_or_not_known(said, kept):
    assert collector.seconds(said) == kept


def test_nobodys_own_hours_in_meetings_are_shown(db, everything, client):
    """The collection's own page shows staff its raw rows, but not these: 50 meetings are Gus's alone."""
    make_user(db, "boss", all_tenants=True)
    db.commit()
    login(client, "boss")
    run = store.latest_run(db, everything, "m365_usage")["id"]
    raw = client.get(f"/runs/{run}?kind=user_usage").get_data(as_text=True)
    page = client.get(f"/runs/{run}?kind=user_usage_detail").get_data(as_text=True)
    assert "Raw data" in raw
    assert "about people" in page and "gus@x.com" not in page and "Raw data" not in page


def test_what_each_person_does_is_kept_apart_from_the_rows_with_history(db, everything):
    snap = TenantSnapshot(db, store.get_tenant(db, everything))
    kept = {d["upn"]: d for d in snap.objects("m365_usage", "user_usage_detail")}
    ann = kept["ann@x.com"]
    assert ann["teams"] | {"sharedWith": 0} == {
        "organised": 2,
        "attended": 4,
        "audio": 5400,
        "video": 1800,
        "screen": 0,
        "sharedWith": 0,
    }
    assert ann["devices"]["used"] == ["windows", "iphone"] and ann["devices"]["known"]
    assert ann["onedrive"] == {
        "last": ud.days_ago(1),
        "files": 8,
        "synced": 20,
        "sharedInside": 2,
        "sharedOutside": 1,
    }
    assert ann["sharepoint"] is None and kept["gus@x.com"]["sharepoint"]["pages"] == 7
    assert kept["eve@x.com"]["onedrive"]["sharedOutside"] is None  # blank isn't none
    assert not {"teams", "devices", "engage"} & snap.objects("m365_usage", "user_usage")[0].keys()


def test_a_report_microsoft_refuses_is_said_and_the_rest_is_kept(db, two_tenants, answers):
    snap = _seed(db, two_tenants[0], usage_kw={"detail_status": 403})
    assert len(snap.objects("m365_usage", "user_usage")) == len(USERS)
    for key in ("teams-devices", "file-use", "people-by-day"):
        assert "couldn't be read" in _made(db, two_tenants[0], key).unavailable, key
    assert _rows(db, two_tenants[0], "meetings-by-department")  # from the Teams report, which it gave


def test_china_has_no_viva_engage():
    assert "Viva Engage" in clouds.missing("china", "usage.engage")
    assert not clouds.missing("commercial", "usage.engage")


# -- The entries ----------------------------------------------------------------------------------


def test_every_entry_is_seen_finding_something():
    assert all(FINDS.values()) and {e.key for e in _mine()} == FINDS.keys()


def test_each_entry_finds_what_it_is_named_for(db, everything):
    found = {k: sorted(set(v)) if isinstance(v, list) else v for k, v in _found(db, everything, FINDS).items()}
    assert _wrong(found, FINDS) == {}


def test_a_subscription_is_ours_only_when_our_own_tenant_sold_it(db, everything):
    def sold():
        return {r[1]: r[3] for r in _rows(db, everything, "subscription-sellers")}

    maybe = "A partner, maybe you"  # nobody has said which tenant is ours
    assert sold() == {"5": maybe, "4": maybe, "2": "No partner named"}
    db.execute("INSERT INTO settings (key, value) VALUES ('sso_tenant', ?)", (PARTNER,))
    assert sold() == {"5": "Us", "4": "Another partner", "2": "No partner named"}


def test_services_off_are_named(db, everything):
    (row,) = _rows(db, everything, "services-off")
    assert row[2:5] == ["Microsoft 365 Business Premium", "NEW_THING, Teams", "2"]
    ways = [r[1:5] for r in _rows(db, everything, "licence-setups")]
    assert ways == [["Nothing", "5", "6", "Most common"], ["NEW_THING, Teams", "1", "6", "Less common"]]


def test_a_department_too_small_to_hide_somebody_has_no_meetings_of_its_own(db, everything, monkeypatch):
    """Gus is the only one in Finance, and 50 meetings would be theirs. Leaving them out would give them away too:
    every split adds up to the same people."""
    monkeypatch.setattr(detail_tables, "FEWEST", 3)
    monkeypatch.setattr(detail_tables, "_gives_away", lambda splits: False)
    report = _made(db, everything, "meetings-by-department")
    rows = {(str(r[0]), str(r[1])): [str(c) for c in r[2:]] for r in report.sections[0].rows}
    assert rows["Sales", "Department"] == ["3", "2", "6", "2.0", "2.0", "0.5", "1.0"]
    assert rows["The rest", "Department"][:3] == ["4", "0", "60"]
    assert not {("Finance", "Department"), ("Ops", "Department")} & set(rows)
    for at, all_of_them in ((0, 7), (2, 66)):
        for way in ("Department", "Office", "Company", "Country"):
            assert sum(int(r[at]) for (_, by), r in rows.items() if by == way) == all_of_them, way
    assert all(int(r[0]) >= 3 for r in rows.values())


def _groups(*sizes: tuple[int, int]) -> list[tuple[str, list[dict]]]:
    return [(str(n), [{"_id": str(i)} for i in range(*size)]) for n, size in enumerate(sizes)]


def test_a_way_of_splitting_that_gives_one_person_away_beside_another_is_left_out(db, everything, monkeypatch):
    gives = detail_tables._gives_away
    departments = _groups((0, 5), (5, 11))
    assert not gives([departments]) and not gives([departments, departments])
    assert gives([departments, _groups((0, 6), (6, 11))])  # an office of a whole department and one more
    assert not gives([departments, _groups((0, 11))])
    # Two that cross: nobody's own can be worked out from either.
    crossed = [("a", [{"_id": str(i)} for i in (*range(8), 10)]), ("b", [{"_id": str(i)} for i in (8, 9, 11, 12)])]
    assert not gives([_groups((0, 10), (10, 13)), crossed])
    monkeypatch.setattr(detail_tables, "_gives_away", lambda splits: len(splits) > 1)
    report = _made(db, everything, "meetings-by-department")
    assert {str(r[1]) for r in report.sections[0].rows} == {"Department"}
    entry = entry_of("meetings-each-department")
    assert judge(report, entry).partly.startswith("Office can't be shown")  # what the page says above its rows


def test_meetings_of_a_client_with_two_people_are_not_added_up(db, everything, monkeypatch):
    monkeypatch.setattr(detail_tables, "FEWEST", 8)
    assert "too few" in _made(db, everything, "meetings-by-department").unavailable


def test_a_blank_number_is_not_known_and_not_nobody(db, everything):
    files = {(r[0], r[2]): r[4:8] for r in _rows(db, everything, "file-use")}
    assert files["eve@x.com", "OneDrive"] == ["3", "0", "0", "Not known"]
    kinds = {r[0]: r[3] for r in _rows(db, everything, "teams-devices")}
    assert kinds == {
        "ann@x.com": "Phone and computer",
        "cat@x.com": "Phone only",
        "eve@x.com": "Computer only",
        "fay@x.com": "Not known",
    }


@pytest.mark.parametrize("key", SOURCES)
def test_a_client_never_read_is_told_so(db, two_tenants, key):
    assert _made(db, two_tenants[1], key).unavailable


@pytest.mark.parametrize("key", SOURCES)
def test_what_was_never_read_is_not_taken_for_none(db, everything, key):
    for name in registry.SOURCES[key].collectors:
        db.execute("SAVEPOINT before")
        db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector = ?", (everything, name))
        report = _made(db, everything, key)
        assert not report.failed, name
        assert report.unavailable or REGISTRY[name].title in report.gaps, name
        db.execute("ROLLBACK TO before")
        db.execute("RELEASE before")


@pytest.mark.parametrize("key", SOURCES)
def test_what_was_read_before_the_update_says_it_is_not_read_yet(db, everything, monkeypatch, key):
    """A snapshot from 2.27 has none of this. That isn't "none"."""
    whole = TenantSnapshot.objects
    new = {"servicesOff", "ownerTenantId"}

    def before(self, name, kind):
        if kind in ("user_usage_detail", "service_day"):
            return None
        found = whole(self, name, kind)
        if kind == "usage_status":
            return [{**s, "read": {k: v for k, v in s["read"].items() if k != "by_day"}} for s in found]
        return found and [{k: v for k, v in o.items() if k not in new} for o in found]

    monkeypatch.setattr(TenantSnapshot, "objects", before)
    assert "read yet" in _made(db, everything, key).unavailable


def test_hidden_names_are_said_and_not_shown_as_nobody(db, two_tenants, answers):
    _seed(db, two_tenants[0], usage_kw={"concealed": True})
    for key in BY_USE:
        assert "hides people's names" in _made(db, two_tenants[0], key).unavailable, key
    assert _rows(db, two_tenants[0], "people-by-day")  # it names nobody


def test_each_table_asks_for_the_area_of_everything_in_it():
    for key in SOURCES:
        made = registry.SOURCES[key]
        assert "reports.tenant" in made.needs
        assert "reports.identity" in made.needs or "users" not in made.collectors, key
    for key in ("file-use", "teams-shared-with", "groups-services-off"):
        assert "reports.files" in registry.SOURCES[key].needs


def test_nobody_is_put_in_order_of_how_much_they_do():
    for e in _mine():
        assert not e.view.sorts, e.key
