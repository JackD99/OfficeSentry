"""New starters, fully set up (2.13): who joined lately, and what each still needs.

Microsoft is simulated at the HTTP level (``tests.seed``). What somebody should have is what most of their department
has, so there's a settled Finance team here for the newcomers to be compared with."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import store
from officesentry.reports import data_reports, library, rollups
from officesentry.reports.registry import DECLARED
from tests import devicedata as dd
from tests import graphdata as gd
from tests import groupdata as grp
from tests.conftest import login, make_user
from tests.devicedata import days_ago
from tests.seed import seed_tenant
from tests.test_collectors import SKUS
from tests.test_people_and_leavers import EXCHANGE, mailbox, reader, registered
from tests.test_people_and_leavers import person as someone

PEOPLE, ITEMS = "New starters", "What's left for each person"
TO_DO, WAITING, READY = "Something left to do", "Not started yet", "All set"
UNSURE = "Nothing found, but not everything was checked"
BOSS = {
    "@odata.type": "#microsoft.graph.user",
    "id": "a1",
    "displayName": "Ada Boss",
    "userPrincipalName": "ada@x.com",
    "accountEnabled": True,
}


def person(id_: str, name: str, days: int, **fields) -> dict:
    """Somebody in Finance whose account was added ``days`` ago, with a licence and a manager unless told otherwise."""
    return someone(id_, name, **{"createdDateTime": days_ago(days), "department": "Finance", "manager": BOSS, **fields})


NEVER = {"signInActivity": {}}
NO_LICENCE = {"assignedLicenses": []}
TEAM = [person(f"a{i}", n, 900) for i, n in enumerate(("Ada Boss", "Ben Old", "Cat Old", "Dan Old"), 1)]
NIA = person("n1", "Nia Ready", 20)
MAX = person("n2", "Max Bare", 10, manager=None)
UNA = person("n3", "Una Absent", 40, **NEVER)
WES = person("n4", "Wes Soon", 3, accountEnabled=False, **NEVER, **NO_LICENCE)
ZED = person("n5", "Zed Admin", 2, **NEVER, **NO_LICENCE)
FAY = person("n6", "Fay Locked", 1, signInActivity={"lastSignInDateTime": days_ago(0)})
FAY["signInActivity"]["lastSuccessfulSignInDateTime"] = None
ROOM = person("n7", "Room Two", 5, **NO_LICENCE)
LEFT = person("n8", "Lou Left", 60, accountEnabled=False)
GUEST = person("n9", "Gus Guest", 5, userType="Guest")
SYNC = person("n10", "Sync_SERVER_1", 5, **NO_LICENCE)
SYNC["userPrincipalName"] = "Sync_SERVER_1@x.onmicrosoft.com"
STARTERS = [NIA, MAX, UNA, WES, ZED, FAY]
EVERYONE = [*TEAM, *STARTERS, ROOM, LEFT, GUEST, SYNC]
IN_TEAM = (*TEAM, NIA, UNA, FAY)
ADDED = [
    {
        "id": "add-max",
        "category": "UserManagement",
        "activityDisplayName": "Add user",
        "activityDateTime": days_ago(10),
        "result": "success",
        "initiatedBy": {"user": {"userPrincipalName": "ada@x.com"}, "app": None},
        "targetResources": [{"id": "n2", "type": "User", "userPrincipalName": "max@x.com", "modifiedProperties": []}],
    }
]


@pytest.fixture
def microsoft(monkeypatch):
    monkeypatch.setattr(
        grp, "GROUPS", [grp._group("g1", "Finance team", team=True), grp._group("g2", "Five-a-side", team=True)]
    )
    members = {"g1": [grp._member(u["id"]) for u in IN_TEAM], "g2": [grp._member("a2")]}
    monkeypatch.setattr(grp, "MEMBERS", members)
    monkeypatch.setattr(grp, "OWNERS", {})
    laptops = [
        {**dd.MANAGED_DEVICES[0], "id": f"md-{u['id']}", "userPrincipalName": u["userPrincipalName"]}
        for u in (*TEAM, NIA)
    ]
    monkeypatch.setattr(dd, "MANAGED_DEVICES", laptops)
    role = {**gd.ROLE_ASSIGNMENTS[0], "id": "ra-zed", "principalId": "n5"}
    role["principal"] = {**role.get("principal", {}), "id": "n5", "displayName": "Zed Admin"}
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [role])


def seed(db, tenant_id: int, **more) -> None:
    kw = {
        "users": EVERYONE,
        "skus": SKUS,
        "registration": [
            *(registered(u, "microsoftAuthenticatorPush") for u in (*TEAM, NIA)),
            *(registered(u) for u in (MAX, UNA, ZED, FAY)),
        ],
        "exchange": {**EXCHANGE, "Get-Mailbox": [mailbox(NIA), mailbox(ROOM, "RoomMailbox")]},
        "audits": ADDED,
        **more,
    }
    seed_tenant(db, tenant_id, **kw)


def build(db, tenant_id: int, opens=data_reports.everything):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "new-starters", datetime.now(UTC), opens=opens)


def rows(report, title: str) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, map(str, row), strict=True)) for row in section.rows]


def people(report) -> dict[str, dict]:
    return {r["Name"]: r for r in rows(report, PEOPLE)}


def missing(report, account: str) -> dict[str, str]:
    return {r["What"]: r["What's missing"] for r in rows(report, ITEMS) if r["Account"] == account}


def tiles(report) -> dict:
    return {t.label: t.value for t in report.tiles}


@pytest.fixture
def alpha(db, two_tenants, microsoft):
    seed(db, two_tenants[0])
    return two_tenants[0]


@pytest.fixture
def admin(client, db):
    make_user(db, "boss", role="admin")
    login(client, "boss")
    return client


def test_everyone_who_joined_and_where_they_are(db, alpha):
    report = build(db, alpha)
    assert report.unavailable is None and not report.notes
    found = people(report)
    assert {n: r["Status"] for n, r in found.items()} == {
        "Zed Admin": TO_DO,
        "Fay Locked": TO_DO,
        "Max Bare": TO_DO,
        "Una Absent": TO_DO,
        "Wes Soon": WAITING,
        "Nia Ready": READY,
    }
    assert list(found)[0] == "Zed Admin"  # the worst first
    assert found["Max Bare"]["Added"] == days_ago(10)[:10] and found["Max Bare"]["Department"] == "Finance"
    assert "1 new account belongs to shared mailboxes" in report.footnote
    assert "1 person added in this time is blocked again" in report.footnote


def test_what_is_missing_is_what_the_department_has(db, alpha):
    report = build(db, alpha)
    max_ = missing(report, "max@x.com")
    assert max_["Second factor"] == "No second factor set up"
    assert max_["Teams and groups"] == "Not in Finance team (everyone else in Finance is)"
    assert max_["Directory details"] == "No manager"
    assert "Device" in max_ and "Licence" not in max_
    assert "Five-a-side" not in str(rows(report, ITEMS))  # one person's group isn't the team's
    assert missing(report, "wes@x.com")["Licence"].startswith("No licence. ")
    assert "which everyone else in Finance has" in missing(report, "wes@x.com")["Licence"]
    assert not missing(report, "nia@x.com")


def test_first_sign_ins(db, alpha):
    report = build(db, alpha)
    una = missing(report, "una@x.com")
    assert una["First sign-in"] == "Never signed in, 40 days after the account was added"
    # They haven't been able to do these yet, so they aren't left undone.
    assert not {"Second factor", "Device"} & una.keys()
    assert missing(report, "fay@x.com")["First sign-in"] == "Somebody has tried to sign in, and never managed to"


def test_a_new_admin_is_never_waiting_or_left_out(db, alpha):
    """A Global Administrator with no mailbox or licence is what an emergency account looks like, and what somebody
    who broke in makes."""
    report = build(db, alpha)
    assert missing(report, "zed@x.com")["Admin role"].startswith("Already holds Global Administrator")
    section = report.sections[0]
    assert section.flags[[str(r[1]) for r in section.rows].index("Zed Admin")] == "high"


def test_who_added_them(db, alpha):
    found = people(build(db, alpha))
    assert found["Max Bare"]["Added by"] == "ada@x.com" and found["Nia Ready"]["Added by"] == ""
    db.execute("DELETE FROM event_tenants")
    report = build(db, alpha)
    assert "Added by" not in report.sections[0].columns and report.sections[0].absent == ("Added by",)


def test_the_figures_open_their_rows(db, alpha):
    report = build(db, alpha)
    figures = tiles(report)
    assert figures["New starters"] == len(rows(report, PEOPLE)) == 6
    for tile in report.tiles:
        listed = rows(report, tile.rows.table)
        assert tile.value == sum(all(r[c] == v for c, v in tile.rows.where.items()) for r in listed), tile.label
    assert figures["No second factor set up"] == 1


def test_a_different_licence_from_the_team(db, two_tenants, microsoft):
    alpha, _ = two_tenants
    other = next(s for s in SKUS if s["skuId"] != "sku-bp")
    paid = {**other, "skuId": "sku-e1", "skuPartNumber": "STANDARDPACK"}
    ned = person("n20", "Ned Cheap", 9, assignedLicenses=[{"skuId": "sku-e1"}])
    seed(db, alpha, users=[*TEAM, ned], skus=[*SKUS, paid])
    said = missing(build(db, alpha), "ned@x.com")["Licence"]
    assert said.startswith("Has Office 365 E1, not Microsoft 365 Business Premium, which everyone else in Finance has")


def test_a_team_too_small_says_nothing(db, two_tenants, microsoft):
    alpha, _ = two_tenants
    seed(db, alpha, users=[*TEAM[:2], MAX])
    assert "Teams and groups" not in missing(build(db, alpha), "max@x.com")


def test_what_was_not_read_is_never_all_set(db, alpha):
    db.execute("DELETE FROM runs WHERE collector = 'groups'")
    report = build(db, alpha)
    assert people(report)["Nia Ready"]["Status"] == UNSURE
    assert any("couldn't be read: groups" in n for n in report.notes)
    assert next(t for t in report.tiles if t.label == "With something left to do").foot.startswith("At least")
    db.execute("DELETE FROM runs WHERE collector = 'mfa_registration'")
    assert tiles(build(db, alpha))["No second factor set up"] == "Not known"
    db.execute("DELETE FROM runs WHERE collector = 'users'")
    assert "hasn't been collected" in build(db, alpha).unavailable


def test_a_client_that_moved_to_microsoft_365_lately(db, two_tenants, microsoft):
    alpha, _ = two_tenants
    seed(db, alpha, users=[person(f"m{i}", f"Mover{i} New", 30) for i in range(12)], registration=[])
    assert any("moved to Microsoft 365" in n for n in build(db, alpha).notes)


def test_nobody_new(db, two_tenants, microsoft):
    alpha, _ = two_tenants
    seed(db, alpha, users=TEAM)
    report = build(db, alpha)
    assert tiles(report)["New starters"] == 0 and not report.sections[0].rows
    assert next(t for t in report.tiles if t.label == "With something left to do").foot == "Nobody has joined"


def test_only_what_the_reader_can_open(client, db, alpha):
    declared = DECLARED["new-starters"]
    assert set(declared.draws_on) <= DECLARED.keys()
    reader(db, "nofiles", alpha, "reports.files", role="team_leader")
    login(client, "nofiles")
    for path in ("data/new-starters", "data/new-starters.csv?section=2"):
        text = client.get(f"/tenants/{alpha}/{path}").get_data(as_text=True)
        assert "Max" in text or "max@x.com" in text
        assert "Finance team" not in text
    page = client.get(f"/tenants/{alpha}/data/new-starters").get_data(as_text=True)
    assert "All set" not in page  # not for somebody who can't see whether anything is missing


def test_across_clients(admin, db, two_tenants, microsoft):
    for tenant_id in two_tenants:
        seed(db, tenant_id, audits=ADDED if tenant_id == two_tenants[0] else [])
    page = admin.get("/across/new-starters")
    assert page.status_code == 200
    line = rollups.data_rollup(db, [store.get_tenant(db, two_tenants[0])], "new-starters").rows[0].values
    assert 6 in line.values()
    every = admin.get("/across/new-starters/rows/new-starters.csv").get_data(as_text=True)
    assert every.count("Max Bare") == 2 and "Added by" in every


def test_it_is_a_job_on_the_reports_page(admin, two_tenants):
    assert "new-starters" in next(u for u in library.USES if u.key == "onboarding").reports
    assert "Is a new starter ready to work?" in admin.get("/reports?by=question").get_data(as_text=True)
    page = admin.get(f"/reports/for/onboarding?tenant={two_tenants[0]}").get_data(as_text=True)
    assert f"/tenants/{two_tenants[0]}/data/new-starters" in page


def test_somebody_from_outside_is_named_and_not_given_a_licence(db, two_tenants, microsoft, monkeypatch):
    """Companies share people between their tenants as members: their own organisation gives them what they need."""

    def outside(id_: str, name: str, days: int) -> dict:
        account = person(id_, name, days, **NEVER, **NO_LICENCE)
        address = f"{name.split()[0].lower()}@sister.example"
        return {**account, "mail": address, "userPrincipalName": f"{address.replace('@', '_')}#EXT#@x.onmicrosoft.com"}

    ola, ike = outside("s1", "Ola Sister", 30), outside("s2", "Ike Sister", 4)
    role = {**gd.ROLE_ASSIGNMENTS[0], "id": "ra-ike", "principalId": "s2"}
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [role])
    seed(db, two_tenants[0], users=[*EVERYONE, ola, ike])
    report = build(db, two_tenants[0])
    found = people(report)
    assert found["Ola Sister"]["Status"] == "From outside, nothing to set up"
    assert not missing(report, ola["userPrincipalName"])
    # An admin role matters wherever they come from, and nothing else about them does.
    assert found["Ike Sister"]["Status"] == TO_DO
    assert list(missing(report, ike["userPrincipalName"])) == ["Admin role"]
    assert "another organisation's account" in missing(report, ike["userPrincipalName"])["Admin role"]
    figure = next(t for t in report.tiles if t.label == "New starters")
    assert figure.value == len(STARTERS) + 1 and figure.foot.endswith("and 1 from outside")
    assert sum(r["Status"] in figure.rows.where["Status"] for r in rows(report, PEOPLE)) == figure.value
