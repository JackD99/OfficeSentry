"""What Routes to admin (2.13) counts as a way to admin rights, compared with Microsoft's own pages, and what it says
when a part it needs wasn't read: never "Looked at", and never an empty page that reads as safe.

Microsoft is simulated at the HTTP level (``tests.seed``)."""

from __future__ import annotations

import re

import pytest

from officesentry import admin_routes as ar
from officesentry import store
from tests import graphdata as gd
from tests import groupdata as grp
from tests.adminroutesdata import owner
from tests.seed import seed_tenant
from tests.test_routes_to_admin import (  # noqa: F401
    APPS,
    DINA,
    FULL,
    MO,
    OLLIE,
    SOME,
    build,
    flags,
    found,
    group,
    looked,
    owns,
    role,
    rows,
    world,
)

NOBODY = {"grants": {}, "owners": {}}
UNITS = "Who is in the administrative units a role covers"
OWNERS = "Who owns those apps"


@pytest.fixture
def give(monkeypatch):
    """Give somebody a built-in role, by its name; with ``later``, one they can switch on."""

    def _give(name: str, who: dict, scope: str = "/", later: bool = False) -> None:
        rid = "role-" + name.lower().replace(" ", "-")
        made = {"id": rid, "displayName": name, "isBuiltIn": True, "templateId": rid}
        monkeypatch.setattr(gd, "ROLE_DEFINITIONS", [*gd.ROLE_DEFINITIONS, made])
        where = "ROLE_ELIGIBILITY" if later else "ROLE_ASSIGNMENTS"
        monkeypatch.setattr(gd, where, [*getattr(gd, where), role(f"given-{rid}", rid, who, scope)])

    return _give


@pytest.fixture
def read(db, two_tenants, world):  # noqa: F811
    """Collect the client, with other apps than ``world`` has, and build the report."""

    def _read(**apps):
        kw = {**world["admin_apps_kw"], **apps}
        seed_tenant(db, two_tenants[0], **{**world, "admin_apps_kw": kw})
        return build(db, two_tenants[0])

    return _read


def apps(report) -> dict[str, dict]:
    return {r["App"]: r for r in rows(report, APPS)}


# -- Roles -------------------------------------------------------------------------------------------------------


def test_the_list_is_microsofts_own():
    assert len(ar.PRIVILEGED) == 35 and re.fullmatch(r"20\d\d-\d\d-\d\d", ar.COMPARED)
    assert set(ar.ROLE_POWERS) <= ar.PRIVILEGED


@pytest.mark.parametrize(
    ("name", "can"),
    [
        ("Security Administrator", "change how everyone at the client's domains signs in"),
        ("Partner Tier1 Support", "act as any app the client has, Mail Sync Pro included"),
    ],
)
def test_roles_that_reach_further_than_their_name(give, read, name, can):
    give(name, MO)
    mo = found(read())["mo@x.com"]
    assert mo["Could reach"] == FULL and f"Holds {name}, which can {can}." in mo["How"]


@pytest.mark.parametrize("name", ["Password Administrator", "Directory Writers", "Identity Governance Administrator"])
def test_every_role_microsoft_calls_privileged_can_be_switched_on(give, read, name):
    give(name, DINA, later=True)
    report = read(owners={})
    assert f"Can switch on {name}" in found(report)["dina@x.com"]["How"]
    # The admin roles report doesn't read what these ask for, so that isn't "Looked at".
    assert looked(report)["What switching on a role asks for"] == f"Not for {name}"


def test_owning_a_group_that_holds_any_privileged_role(give, read, monkeypatch):
    give("Password Administrator", OLLIE)
    held = {**gd.ROLE_ASSIGNMENTS[-1], "principalId": "rg2", "principal": group("rg2", "Mail team")}
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS[:-1], held])
    assert "Password Administrator" in found(read())["gwen@x.com"]["How"]


def test_a_holder_with_no_details_is_listed_and_said(db, two_tenants, give, read):
    give("Security Administrator", MO)
    gd.ROLE_ASSIGNMENTS[-1].pop("principal")
    gd.ROLE_ASSIGNMENTS[-1]["principalId"] = "nobody-knows"
    report = read()
    assert found(report)["nobody-knows"]["Kind"] == "Not known"
    assert looked(report)["Who holds admin roles"] == "Microsoft gave no details of who holds Security Administrator"


def test_somebody_from_outside_set_up_as_a_member_is_named_as_outside(read, world):  # noqa: F811
    partner = {**DINA, "userPrincipalName": "dina_partner.com#EXT#@x.onmicrosoft.com", "userType": "Member"}
    world["users"] = [partner if u["id"] == DINA["id"] else u for u in world["users"]]
    people = found(read())
    assert people[partner["userPrincipalName"]]["Kind"] == "Member from outside"
    assert people["gwen@x.com"]["Kind"] == "Guest" and people["ollie@x.com"]["Kind"] == "Person"


# -- One administrative unit -------------------------------------------------------------------------------------


@pytest.mark.parametrize("later", [False, True])
def test_changing_how_admins_in_a_unit_sign_in(give, read, later):
    give(ar.UNIT_ROLE, DINA, "/administrativeUnits/au-sales", later)  # Ann, a Global Administrator, is in Sales
    report = read(owners={})
    dina = found(report)["dina@x.com"]
    assert dina["Could reach"] == FULL and "the administrative unit Sales" in dina["How"]
    assert "Global Administrators or their equals included" in dina["How"]
    assert looked(report)[UNITS] == "Looked at"


def test_a_unit_with_no_admin_in_it_leads_nowhere(give, read):
    give(ar.UNIT_ROLE, DINA, "/administrativeUnits/au-desk")
    assert "dina@x.com" not in found(read(owners={}))


def test_a_unit_that_was_not_read_is_said(db, two_tenants, give, read):
    give(ar.UNIT_ROLE, DINA, "/administrativeUnits/au-sales")
    read(owners={})
    db.execute("DELETE FROM runs WHERE collector = 'admin_units'")
    report = build(db, two_tenants[0])
    dina = found(report)["dina@x.com"]
    assert dina["Could reach"] == SOME and "Whether that includes admins isn't known" in dina["How"]
    assert looked(report)[UNITS] == "Not collected yet" and any(UNITS in n for n in report.notes)
    closed = build(db, two_tenants[0], opens=lambda key: key != "admin-units")
    assert looked(closed)[UNITS].startswith("Left out") and "Sales" not in str([s.rows for s in closed.sections])


def test_a_unit_role_through_a_group_or_an_app(give, read, monkeypatch):
    give(ar.UNIT_ROLE, OLLIE, "/administrativeUnits/au-sales")
    base = gd.ROLE_ASSIGNMENTS[-1]
    bot = {"@odata.type": "#microsoft.graph.servicePrincipal", "id": "sp-bot", "displayName": "Deploy bot"}
    held = [
        {**base, "id": "unit1", "principalId": "rg2", "principal": group("rg2", "Mail team")},
        {**base, "id": "unit2", "principalId": "sp-bot", "principal": bot},
    ]
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS[:-1], *held])
    report = read(owners={"sp-bot": [owns(DINA)]})
    assert found(report)["gwen@x.com"]["Could reach"] == FULL
    assert found(report)["dina@x.com"]["Could reach"] == FULL and apps(report)["Deploy bot"]["Could reach"] == FULL


# -- What apps may do --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("permission", "reach", "can"),
    [
        ("PrivilegedAssignmentSchedule.ReadWrite.EntraAppRole", FULL, "give itself any other permission"),
        ("PrivilegedEligibilitySchedule.ReadWrite.EntraAppRole", FULL, "give itself any other permission"),
        ("UserAuthMethod-TAP.ReadWrite.All", FULL, "change how anyone signs in, Global Administrators included"),
        ("UserAuthMethod-Passkey.ReadWrite.All", FULL, "change how anyone signs in, Global Administrators included"),
        ("UserAuthMethod-Password.ReadWrite.All", FULL, "change how anyone signs in, Global Administrators included"),
        ("UserAuthMethod-Phone.ReadWrite.All", SOME, "change a second factor for anyone"),
        ("EntitlementManagement.ReadWrite.All", SOME, "change who gets any access package"),
        ("Policy.ReadWrite.PermissionGrant", SOME, "change who may approve what apps ask for"),
        ("Organization.ReadWrite.All", SOME, "change which certificates people can sign in with"),
        ("PublicKeyInfrastructure.ReadWrite.All", SOME, "change which certificates people can sign in with"),
        (
            "User-PasswordProfile.ReadWrite.All",
            SOME,
            "reset people's passwords together with a role such as User Administrator",
        ),
        (
            "RoleManagement-Authorization.ReadWrite.All",
            SOME,
            "change what admin roles allow and give them out over several scopes",
        ),
    ],
)
def test_permissions_that_lead_to_admin_rights(read, permission, reach, can):
    report = read(grants={"sp-evil": [permission]})
    app = apps(report)["Mail Sync Pro"]
    assert (app["Could reach"], app["What it can do"].lower()) == (reach, f"can {can}.".lower())
    assert found(report)["dina@x.com"]["Could reach"] == reach  # who owns the app
    assert found(report)["priya@x.com"]["Could reach"] == reach  # and who can act as any


def test_an_app_that_changes_role_groups_counts_for_whoever_can_act_as_it(read):
    report = read(grants={"sp-evil": ["PrivilegedAssignmentSchedule.ReadWrite.AzureADGroup"]})
    assert apps(report)["Mail Sync Pro"]["Could reach"] == FULL
    priya = found(report)["priya@x.com"]
    assert priya["Could reach"] == FULL and "Mail Sync Pro included" in priya["How"]


def test_going_round_ends_when_apps_only_reach_each_other(read):
    can = ["Application.ReadWrite.All"]
    report = read(grants={"sp-evil": can, "sp-zoom": can})
    assert {a["Could reach"] for a in apps(report).values()} == {SOME}


def test_the_owner_of_an_app_that_owns_a_strong_one(read):
    ends = {"sp-evil": [owner("sp-bot", "Deploy bot", None)], "sp-bot": [owner("sp-zoom", "Zoom", None)]}
    report = read(owners={**ends, "sp-zoom": [owns(DINA)]})
    dina = found(report)["dina@x.com"]
    assert dina["Could reach"] == FULL and "Owns the app Zoom, which can act as Deploy bot." in dina["How"]
    assert "Zoom" not in apps(report) and looked(report)[OWNERS] == "Looked at"  # it has no rights of its own


def test_the_owner_of_an_app_that_owns_a_role_group(read, monkeypatch):
    monkeypatch.setattr(grp, "OWNERS", {**grp.OWNERS, "rg1": [owner("sp-bot", "Deploy bot", None)]})
    report = read(owners={"sp-bot": [owns(DINA)]})
    dina = found(report)["dina@x.com"]
    assert dina["Could reach"] == FULL and "Deploy bot, which can put anyone in Tenant admins." in dina["How"]
    priya = found(read(grants={}, owners={}))["priya@x.com"]  # and whoever can act as any app
    assert priya["Could reach"] == FULL and "any app the client has, Deploy bot included" in priya["How"]


def test_apps_that_own_each_other_are_read_once(read):
    ends = {"sp-evil": [owner("sp-bot", "Deploy bot", None)], "sp-bot": [owner("sp-evil", "Mail Sync Pro", None)]}
    assert looked(read(owners=ends))[OWNERS] == "Looked at"


# -- Gaps that may not read as safe ------------------------------------------------------------------------------


def _own(monkeypatch, **fields):
    here = {"id": "sp-own", "appId": "a-gone", "displayName": "House app", "servicePrincipalType": "Application"}
    monkeypatch.setattr(gd, "SERVICE_PRINCIPALS", [*gd.SERVICE_PRINCIPALS, {**here, **fields}])
    return {"grants": {"sp-own": ["RoleManagement.ReadWrite.Directory"]}}


@pytest.mark.parametrize("made_by", [None, gd.ORGANIZATION["id"]])
def test_an_app_whose_registration_is_not_known(read, monkeypatch, made_by):
    report = read(**_own(monkeypatch, appOwnerOrganizationId=made_by), owners={"sp-own": [owns(DINA)]})
    assert looked(report)[OWNERS] == "Couldn't be read for House app"
    assert list(apps(report)["House app"]["Owners here"].parts) == ["dina@x.com", "Others not read"]


def test_a_managed_identity_has_no_registration_to_miss(read, monkeypatch):
    report = read(**_own(monkeypatch, servicePrincipalType="ManagedIdentity"), owners={})
    assert looked(report)[OWNERS] == "Looked at"


def test_an_app_that_is_not_in_the_list_of_apps(read, monkeypatch):
    monkeypatch.setattr(gd, "SERVICE_PRINCIPALS", [s for s in gd.SERVICE_PRINCIPALS if s["id"] != "sp1"])
    report = read()
    assert looked(report)[OWNERS] == "Couldn't be read for Some app"
    assert apps(report)["Some app"]["Owners here"] == "Not read"


@pytest.mark.parametrize("roles", [[], [{"id": "x", "value": "Something.Else"}]])
def test_an_empty_list_of_permissions_is_a_failure(db, two_tenants, read, monkeypatch, roles):
    monkeypatch.setattr(gd, "RESOURCE_APP_ROLES", {**gd.RESOURCE_APP_ROLES, "sp-graph": {"appRoles": roles}})
    report = read()
    assert store.latest_run(db, two_tenants[0], "admin_apps")["status"] == "partial"
    assert looked(report)["What apps are allowed to do"] == "Couldn't be read"
    assert any("What apps are allowed to do" in n for n in report.notes)


def test_the_page_says_what_it_does_not_look_at(read):
    said = read().footnote
    for part in ("access packages", "on behalf of", "partners", "own servers", "an app runs", "isn't proof"):
        assert part in said
