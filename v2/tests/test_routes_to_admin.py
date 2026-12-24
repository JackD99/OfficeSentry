"""Routes to admin (2.13): who could end up with admin rights at a client, by which route, and how to close it.

Microsoft is simulated at the HTTP level (``tests.seed``). Beyond the routes themselves, a part that wasn't read must
be said as such and never shown as clear, and nobody may see a part from a report they can't open."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import pytest
import responses

from officesentry import roles, store
from officesentry.reports import data_reports
from officesentry.reports.registry import DECLARED
from tests import graphdata as gd
from tests import groupdata as grp
from tests import phishingdata as phd
from tests.adminroutesdata import owner
from tests.conftest import login
from tests.deadlinesdata import role_policy
from tests.seed import mock_tenant, seed_tenant
from tests.stored import unpack
from tests.test_api import issue as issue_token
from tests.test_collectors import SKUS, USERS, _run, factory  # noqa: F401
from tests.test_identity_collectors import eligible
from tests.test_roles import role_user, store_user

PEOPLE, APPS, LOOKED = (
    "Who could end up with admin rights",
    "Apps that could hand out admin rights",
    "What was looked at",
)
FULL, SOME = "Full control", "Some admin rights"
REFUSED = (403, {"error": {"code": "Forbidden", "message": "x"}})
PRA, APP_ADMIN = "role-pra", "role-appadmin"
P2 = {**SKUS[0], "servicePlans": [*SKUS[0]["servicePlans"], {"servicePlanName": "AAD_PREMIUM_P2"}]}
P2["servicePlans"][-1]["provisioningStatus"] = "Success"

OLLIE, DINA, PRIYA, MO = (
    phd.staff(f"p{n}", name) for n, name in enumerate(("Ollie Page", "Dina Roy", "Priya Shah", "Mo Ali"), start=1)
)
GWEN = {**phd.staff("p5", "Gwen Fox"), "userType": "Guest"}


def role(rid: str, definition: str, who: dict, scope: str = "/") -> dict:
    return {
        "id": rid,
        "roleDefinitionId": definition,
        "principalId": who["id"],
        "directoryScopeId": scope,
        "principal": {"@odata.type": "#microsoft.graph.user", **who},
    }


def group(gid: str, name: str) -> dict:
    return {"@odata.type": "#microsoft.graph.group", "id": gid, "displayName": name}


def owns(user: dict, **fields) -> dict:
    return owner(user["id"], user["displayName"], user["userPrincipalName"], **fields)


@pytest.fixture
def world(monkeypatch):
    """Two groups that hold a role, an app that can hand out any role, somebody whose role can act as that app, and
    people who can switch a role on."""
    names = {PRA: "Privileged Role Administrator", APP_ADMIN: "Application Administrator"}
    made = [{"id": r, "displayName": n, "isBuiltIn": True, "templateId": r} for r, n in names.items()]
    monkeypatch.setattr(gd, "ROLE_DEFINITIONS", [*gd.ROLE_DEFINITIONS, *made])
    given = [
        role("r1", PRA, group("rg1", "Tenant admins")),
        role("r2", gd.EXCH, group("rg2", "Mail team")),
        role("r3", APP_ADMIN, PRIYA),
    ]
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, *given])
    monkeypatch.setattr(gd, "ROLE_ELIGIBILITY", [*gd.ROLE_ELIGIBILITY, role("e9", gd.EXCH, MO)])
    ann, bob = USERS[0], USERS[1]
    owners = {"rg1": [owns(OLLIE), owns(ann), owns(bob, accountEnabled=False)], "rg2": [owns(GWEN, userType="Guest")]}
    monkeypatch.setattr(grp, "OWNERS", {**grp.OWNERS, **owners})
    monkeypatch.setattr(grp, "MEMBERS", {**grp.MEMBERS, "rg1": [], "rg2": []})
    known = [
        {
            "id": i,
            "appId": f"app-{i}",
            "displayName": n,
            "appOwnerOrganizationId": "other",
            "publisherName": "Unknown Ltd",
        }
        for i, n in (("sp1", "Some app"), ("sp-bot", "Deploy bot"))
    ]
    monkeypatch.setattr(gd, "SERVICE_PRINCIPALS", [*gd.SERVICE_PRINCIPALS, *known])
    locked = {"unified": False, "mail": False, "security": True, "isAssignableToRole": True}
    return {
        "users": [*USERS, OLLIE, DINA, PRIYA, MO, GWEN],
        "skus": [P2, SKUS[1]],
        "groups": [*grp.GROUPS, grp._group("rg1", "Tenant admins", **locked), grp._group("rg2", "Mail team", **locked)],
        "admin_apps_kw": {
            "grants": {"sp-evil": ["RoleManagement.ReadWrite.Directory"], "sp-zoom": ["Mail.Read"]},
            "owners": {"sp-evil": [owns(DINA), owner("sp-bot", "Deploy bot", None)]},
        },
    }


def build(db, tenant_id: int, opens=data_reports.everything):
    tenant = store.get_tenant(db, tenant_id)
    return data_reports.build(db, tenant, "routes-to-admin", datetime.now(UTC), opens=opens)


def rows(report, title: str) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, row, strict=True)) for row in section.rows]


def found(report) -> dict[str, dict]:
    return {r["Account"]: r for r in rows(report, PEOPLE)}


def tiles(report) -> dict:
    return {t.label: t.value for t in report.tiles}


def looked(report) -> dict[str, str]:
    return {r["What"]: r["How it went"] for r in rows(report, LOOKED)}


def flags(report) -> dict[str, str | None]:
    section = next(s for s in report.sections if s.title == PEOPLE)
    return {row[0]: flag for row, flag in zip(section.rows, section.flags, strict=True)}


def _said(how: str) -> str:
    """What a route says without its reference, which is random for each install."""
    said, reference = how.rsplit(" Reference ", 1)
    assert re.fullmatch(r"[A-Z2-7]{8}\.", reference)
    return said


@pytest.fixture
def alpha(db, two_tenants, world):
    seed_tenant(db, two_tenants[0], **world)
    return two_tenants[0]


# -- The routes ------------------------------------------------------------------------------------------------


def test_each_route_says_how_and_what_to_do(db, alpha):
    report = build(db, alpha)
    assert report.unavailable is None and not report.notes and not report.gaps
    people = found(report)

    ollie = people["ollie@x.com"]
    assert (ollie["Kind"], ollie["Could reach"], list(ollie["Route"].parts)) == (
        "Person",
        FULL,
        ["Through a group they control"],
    )
    assert _said(ollie["How"]) == (
        "Owns the group Tenant admins, whose members hold Privileged Role Administrator. "
        "That role can give anyone any admin role."
    )
    assert ollie["What to do"] == "Take them off the owners of Tenant admins."

    dina = people["dina@x.com"]
    assert dina["Could reach"] == FULL and list(dina["Route"].parts) == ["Through an app they control"]
    assert _said(dina["How"]) == "Owns the app Mail Sync Pro, which can give anyone any admin role."
    assert people["Deploy bot"]["Kind"] == "App"

    priya = people["priya@x.com"]
    assert priya["Could reach"] == FULL and list(priya["Route"].parts) == ["Through a role that can do more"]
    assert "act as any app the client has, Mail Sync Pro included" in priya["How"]

    gwen = people["gwen@x.com"]
    assert (gwen["Kind"], gwen["Could reach"]) == ("Guest", SOME) and "Exchange Administrator" in gwen["How"]
    assert people["eve@x.com"]["How"] == "Can switch on Global Administrator, once somebody approves it."
    assert "second factor but nobody's approval" in people["mo@x.com"]["How"]


def test_the_most_serious_come_first(db, alpha):
    report = build(db, alpha)
    order = [f or "" for f in flags(report).values()]
    assert order == sorted(order, key=["high", "medium", "low", ""].index)
    marked = flags(report)
    assert marked["ollie@x.com"] == marked["dina@x.com"] == "high"
    assert marked["priya@x.com"] == marked["gwen@x.com"] == "medium"
    # A blocked account is still a route, but not one for today.
    assert marked["bob@x.com"] == "low" and "if anyone unblocks it" in found(report)["bob@x.com"]["How"]
    assert found(report)["bob@x.com"]["Kind"] == "Person (blocked)"


def test_a_global_administrator_gains_nothing(db, alpha):
    """Ann owns the group too, but already has everything: Admins and roles is about her."""
    report = build(db, alpha)
    assert "ann@x.com" not in found(report)
    assert "Global Administrators all the time aren't listed" in report.sections[0].intro


def test_the_figures_open_exactly_their_rows(db, alpha):
    report = build(db, alpha)
    people = rows(report, PEOPLE)
    values = tiles(report)
    assert values["Could reach full control"] == sum(r["Could reach"] == FULL for r in people) == 6
    for label in ("Through something they control", "Can switch on a role"):
        wanted = next(t for t in report.tiles if t.label == label).rows.where["Route"]
        wanted = {wanted} if isinstance(wanted, str) else set(wanted)
        assert values[label] == sum(bool(wanted & set(r["Route"].parts)) for r in people) > 0, label
    assert values[APPS] == len(rows(report, APPS))


def test_the_apps_and_who_looks_after_them(db, alpha):
    apps = {r["App"]: r for r in rows(build(db, alpha), APPS)}
    assert apps.keys() == {"Mail Sync Pro", "Some app"}  # Zoom reads mail, which isn't admin rights
    sync = apps["Mail Sync Pro"]
    assert sync["What it can do"] == "Can give anyone any admin role." and sync["Made by"] == "Unknown Ltd"
    assert list(sync["Owners here"].parts) == ["dina@x.com", "Deploy bot"]
    assert apps["Some app"]["What it can do"] == "Holds Exchange Administrator."
    assert apps["Some app"]["Could reach"] == SOME


def test_an_app_role_leads_nowhere_without_a_strong_app(db, two_tenants, world):
    """Application Administrator can act as any app: as far as the furthest one, here one that manages Exchange."""
    seed_tenant(db, two_tenants[0], **{**world, "admin_apps_kw": {}})
    report = build(db, two_tenants[0])
    priya = found(report)["priya@x.com"]
    assert priya["Could reach"] == SOME and "any app the client has, Some app included" in priya["How"]
    assert flags(report)["priya@x.com"] == "low" and "dina@x.com" not in found(report)
    assert [r["App"] for r in rows(report, APPS)] == ["Some app"]


def test_an_app_that_changes_role_groups_needs_one_to_change(db, two_tenants, monkeypatch, world):
    alone = {"grants": {"sp-evil": ["PrivilegedAccess.ReadWrite.AzureADGroup"]}}
    seed_tenant(db, two_tenants[0], **{**world, "admin_apps_kw": alone})
    apps = {r["App"]: r for r in rows(build(db, two_tenants[0]), APPS)}
    assert apps["Mail Sync Pro"]["What it can do"] == "Can put anyone in a group that holds an admin role."
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", gd.ROLE_ASSIGNMENTS[:-3])
    seed_tenant(db, two_tenants[1], **{**world, "admin_apps_kw": alone})
    assert "Mail Sync Pro" not in {r["App"] for r in rows(build(db, two_tenants[1]), APPS)}


def test_a_role_for_one_app_controls_that_app(db, two_tenants, monkeypatch, world):
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, role("r9", APP_ADMIN, MO, scope="/sp-evil")])
    seed_tenant(db, two_tenants[0], **world)
    report = build(db, two_tenants[0])
    mo = found(report)["mo@x.com"]
    assert (
        list(mo["Route"].parts) == ["Through an app they control", "Can switch on a role"] and mo["Could reach"] == FULL
    )
    assert mo["How"].startswith("Holds Application Administrator for the app Mail Sync Pro")
    assert flags(report)["mo@x.com"] == "high"


def test_owning_a_role_group_can_be_switched_on_too(db, two_tenants, monkeypatch, world):
    """PIM for groups: Dina can become an owner of one role group, and Ollie a member of the other."""
    later = {
        "rg1": [eligible("s1", "rg1", "p2", "Dina Roy", "dina@x.com", access="owner")],
        "rg2": [eligible("s2", "rg2", "p1", "Ollie Page", "ollie@x.com")],
    }
    monkeypatch.setattr(gd, "GROUP_ELIGIBILITY", later)
    seed_tenant(db, two_tenants[0], **{**world, "admin_apps_kw": {}})
    report = build(db, two_tenants[0])
    dina = found(report)["dina@x.com"]
    assert dina["How"].startswith("Can switch on being an owner of the group Tenant admins")
    assert dina["What to do"] == "Take away their eligible ownership of Tenant admins."
    assert flags(report)["dina@x.com"] == "medium"
    ollie = found(report)["ollie@x.com"]
    assert "Can switch on Exchange Administrator by joining the group Mail team" in ollie["How"]
    assert "What that asks for wasn't read" in ollie["How"]  # the role's own settings aren't the group's
    assert set(ollie["Route"].parts) == {"Through a group they control", "Can switch on a role"}


def test_switching_on_everything_unasked_stands_out(db, two_tenants, world):
    seed_tenant(db, two_tenants[0], **world, deadlines_kw={"roles": [role_policy(gd.GA, asks=())]})
    report = build(db, two_tenants[0])
    assert "with no approval and no second factor asked for" in found(report)["eve@x.com"]["How"]
    assert flags(report)["eve@x.com"] == "medium"
    assert "ask for a second factor" in found(report)["eve@x.com"]["What to do"]


# -- What wasn't read --------------------------------------------------------------------------------------------


def test_nothing_collected_is_not_an_answer(db, two_tenants):
    assert "haven't been collected" in build(db, two_tenants[0]).unavailable


@pytest.mark.parametrize(
    ("status", "went"),
    [
        ({"appRoleAssignedTo": REFUSED}, {"What apps are allowed to do": "Couldn't be read"}),
        ({"owners": REFUSED}, {"Who owns those apps": "Couldn't be read for Mail Sync Pro and Some app"}),
    ],
)
def test_apps_that_could_not_be_read_are_said(db, two_tenants, world, status, went):
    seed_tenant(db, two_tenants[0], **{**world, "admin_apps_kw": {**world["admin_apps_kw"], "status": status}})
    report = build(db, two_tenants[0])
    assert went.items() <= looked(report).items()
    assert "dina@x.com" not in found(report)
    assert "fully looked at" in report.gaps and any("A route could be missing" in n for n in report.notes)
    if "owners" in status:
        assert {r["Owners here"] for r in rows(report, APPS)} == {"Not read"}


def test_a_figure_of_nought_with_a_gap_is_not_known(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", gd.ROLE_ASSIGNMENTS[:1])
    monkeypatch.setattr(gd, "ROLE_ELIGIBILITY", [])
    quiet = {"users": USERS, "skus": [P2, SKUS[1]]}
    seed_tenant(db, alpha, **quiet)
    report = build(db, alpha)
    assert set(tiles(report).values()) == {0} and not report.notes
    assert "isn't proof" in report.sections[0].empty

    db.execute("DELETE FROM runs WHERE collector = 'admin_apps'")
    report = build(db, alpha)
    assert looked(report)["Who owns those apps"] == "Not collected yet"
    values = tiles(report)
    assert values["Could reach full control"] == values["Through something they control"] == values[APPS] == "Not known"
    assert values["Can switch on a role"] == 0
    assert all("be read: see the last table" in s.empty for s in report.sections[:2])


def test_group_owners_that_were_not_read(db, alpha):
    db.execute("DELETE FROM runs WHERE collector IN ('group_nesting', 'groups')")
    report = build(db, alpha)
    assert looked(report)["Owners of groups that hold an admin role"] == "Not collected yet"
    assert "ollie@x.com" not in found(report) and any("Owners of groups" in n for n in report.notes)


def test_a_custom_role_in_use_is_a_gap(db, two_tenants, monkeypatch, world):
    own = {"id": "role-own", "displayName": "Print desk", "isBuiltIn": False, "templateId": "role-own"}
    monkeypatch.setattr(gd, "ROLE_DEFINITIONS", [*gd.ROLE_DEFINITIONS, own])
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, role("r8", "role-own", MO)])
    seed_tenant(db, two_tenants[0], **world)
    assert looked(build(db, two_tenants[0]))["Custom admin roles"] == "Not what they allow: Print desk"


def test_without_p2_switching_on_is_not_a_gap(db, two_tenants, world, monkeypatch):
    monkeypatch.setattr(gd, "ROLE_ELIGIBILITY", [])
    seed_tenant(db, two_tenants[0], **{**world, "skus": SKUS})
    went = looked(build(db, two_tenants[0]))
    assert went["Groups people can join for a while"] == "Not used here: needs Entra ID P2"


def test_data_from_before_this_release(db, alpha):
    """Admin roles stored before it noted how reading eligible roles went: they show it if there are any."""
    unpack(db)
    status = "UPDATE objects SET data = json_remove(data, '$.roles') WHERE kind = 'pim_groups_status'"
    db.execute(status)
    assert looked(build(db, alpha))["Roles people can switch on"] == "Looked at"
    db.execute("DELETE FROM objects WHERE kind = 'role_assignment' AND json_extract(data, '$.assignment') = 'eligible'")
    assert looked(build(db, alpha))["Roles people can switch on"].startswith("Not known until Admin roles")


# -- The collector -----------------------------------------------------------------------------------------------


def test_owners_come_from_the_app_and_its_registration(db, two_tenants, monkeypatch, world, factory):  # noqa: F811
    here = {"id": "sp-own", "appId": "a2", "displayName": "Current connector", "servicePrincipalType": "Application"}
    monkeypatch.setattr(gd, "SERVICE_PRINCIPALS", [*gd.SERVICE_PRINCIPALS, here])
    apps = {
        "grants": {"sp-own": ["AppRoleAssignment.ReadWrite.All"]},
        "owners": {"sp-own": [owns(DINA)], "app2": [owns(DINA), owns(OLLIE)]},
    }
    alpha, _ = two_tenants
    seed_tenant(db, alpha, **{**world, "admin_apps_kw": apps})
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_tenant(rsps, **{**world, "admin_apps_kw": apps})
        run_id, status = _run(db, alpha, "admin_apps", factory)
        calls = [c.request for c in rsps.calls]
    assert status == "succeeded" and {c.method for c in calls} == {"GET"}
    stored = {r["_id"]: r for r in store.run_objects(db, run_id, "admin_app")}
    own = stored["sp-own"]
    assert own["permissions"] == ["AppRoleAssignment.ReadWrite.All"] and own["registrationId"] == "app2"
    assert [o["upn"] for o in own["owners"]] == ["dina@x.com", "ollie@x.com"] and own["ownTenant"]
    # Owners are asked for only for the few apps that matter.
    asked = {c.path_url.split("?")[0].split("/")[3] for c in calls if "/owners" in c.path_url}
    assert asked == {"sp-own", "app2", "sp1"}
    row = next(r for r in rows(build(db, alpha), APPS) if r["App"] == "Current connector")
    assert row["Made by"] == "This client" and row["What it can do"] == "Can give itself any other permission."


# -- Only what the reader can open ---------------------------------------------------------------------------------


def test_every_source_is_a_report_and_the_change_is_left_to_it(db, alpha):
    declared = DECLARED["routes-to-admin"]
    assert set(declared.draws_on) <= DECLARED.keys()
    assert not any(s.compare for s in build(db, alpha).sections)


@pytest.mark.parametrize(
    ("closed", "gone", "what"),
    [
        ("apps", ("Mail Sync Pro", "dina@x.com"), "What apps are allowed to do"),
        ("group-structure", ("Owns the group", "ollie@x.com"), "Owners of groups that hold an admin role"),
        ("admins", ("Tenant admins", "eve@x.com", "Some app"), "Who holds admin roles"),
    ],
)
def test_a_part_you_cannot_open_is_left_out(db, alpha, closed, gone, what):
    report = build(db, alpha, opens=lambda key: key != closed)
    text = str([s.rows for s in report.sections])
    assert not any(words in text for words in gone)
    assert looked(report)[what] == "Left out: you can't open this report"
    assert any("you can't open" in n for n in report.notes)


@pytest.mark.parametrize("area", ["reports.devices", "reports.files"])
def test_the_pages_and_the_api_leave_it_out(client, db, alpha, monkeypatch, area):
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: False)  # the PDF's own HTML
    names = {"reports.devices": "dina@x.com", "reports.files": "ollie@x.com"}
    for who, denied in (("all", False), ("narrow", True)):
        uid = role_user(db, who, "team_leader", tenants=[alpha])
        if denied:
            roles.set_overrides(db, "admin", store_user(db, uid), [roles.Override(area, alpha, False)])
        login(client, who)
        table = "who-could-end-up-with-admin-rights"
        for path in (
            f"/tenants/{alpha}/data/routes-to-admin",
            f"/tenants/{alpha}/data/routes-to-admin.csv",
            f"/tenants/{alpha}/data/routes-to-admin.pdf",
            f"/across/routes-to-admin/rows/{table}",
        ):
            answer = client.get(path)
            assert answer.status_code == 200, path
            assert (names[area] in answer.get_data(as_text=True)) is not denied, (who, path)
        client.post("/logout")
        _, header = issue_token(db, uid)
        body = client.get(f"/api/v1/clients/{alpha}/reports/routes-to-admin", headers=header).get_json()
        assert (names[area] in json.dumps(body)) is not denied, who


def test_somebody_elses_client_is_not_found(client, db, two_tenants, alpha):
    role_user(db, "other", "second_line", tenants=[two_tenants[1]])
    login(client, "other")
    assert client.get(f"/tenants/{alpha}/data/routes-to-admin").status_code == 404
