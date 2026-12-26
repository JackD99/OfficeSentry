"""Exchange's own admin groups on Admins and roles: who was put in one there, not through an Entra ID role."""

import copy
from datetime import UTC, datetime

from officesentry import store
from officesentry.reports import data_reports, views
from tests import exchangedata as xd
from tests import graphdata as gd
from tests.seed import seed_tenant
from tests.test_collectors import SKUS, USERS

TITLE = "Exchange's own admin groups"
NOW = datetime.now(UTC)


def collect(db, tenant_id, groups=xd.ROLE_GROUPS, members=xd.ROLE_GROUP_MEMBERS, users=USERS, **kwargs):
    """Seed the tenant, and return which admin groups' members were asked for."""
    asked = []

    def answer(params):
        asked.append(params["Identity"])
        return members[params["Identity"]]

    data = copy.copy(gd.EXCHANGE) | {"Get-RoleGroup": groups, "Get-RoleGroupMember": answer}
    seed_tenant(db, tenant_id, exchange=data, users=users, **kwargs)
    return asked


def admins(db, tenant_id):
    report = data_reports.build(db, store.get_tenant(db, tenant_id), "admins", NOW)
    section = next((s for s in report.sections if s.title == TITLE), None)
    return report, section, next((h for h in report.highlights if h.label == TITLE), None)


def test_people_added_in_exchange_are_listed_with_what_the_group_allows(db, two_tenants):
    alpha, _ = two_tenants
    # Empty groups and those Exchange keeps in step with Entra ID need no call of their own.
    assert collect(db, alpha) == ["rg-org", "rg-disc", "rg-own"]
    report, section, figure = admins(db, alpha)
    rows = {(str(r[0]), r[2]): r for r in section.rows}
    assert set(rows) == {
        ("ann@x.com", "Discovery Management"),
        ("ann@x.com", "Branch managers"),
        ("m1@x.com", "Branch managers"),
    }
    assert rows["ann@x.com", "Discovery Management"][3] == "Search the contents of everyone's mailbox"
    assert rows["ann@x.com", "Branch managers"][3] == "Mail Recipients and Move Mailboxes"
    view, _ = views.rows_view(report, figure.rows)
    opened = next(s for s in views.apply(report, view).sections if s.title == TITLE)
    assert figure.value == 1 and {str(r[0]) for r in opened.rows} == {"ann@x.com"}


def test_somebody_without_mfa_or_from_outside_is_flagged(db, two_tenants):
    alpha, _ = two_tenants
    guest = {
        "id": "gx7",
        "userPrincipalName": "sam_out.com#EXT#@x.com",
        "mail": "sam@out.com",
        "userType": "Guest",
        "accountEnabled": True,
    }
    members = xd.ROLE_GROUP_MEMBERS | {"rg-disc": [xd._role_member("gx7", "Sam", "sam@out.com", "GuestMailUser")]}
    collect(db, alpha, members=members, users=[*USERS, guest])
    _, section, _ = admins(db, alpha)
    row = next(i for i, r in enumerate(section.rows) if r[2] == "Discovery Management")
    assert section.flags[row] == "high" and "Account from outside" in section.rows[row][6]


def test_a_group_that_could_not_be_read_is_said_and_never_empty(db, two_tenants):
    alpha, _ = two_tenants
    refused = (400, {"error": {"code": "BadRequest", "message": "no"}})
    collect(db, alpha, groups=[xd.ROLE_GROUPS[2]], members={"rg-disc": refused})
    report, section, figure = admins(db, alpha)
    assert not section.rows and figure.value == "Not checked"
    assert any("Discovery Management" in n and "wasn't read" in n for n in report.notes)


def test_before_it_is_read_it_says_so(db, two_tenants):
    alpha, _ = two_tenants
    collect(db, alpha)
    db.execute("DELETE FROM runs WHERE collector = 'exchange_admins'")
    _, section, figure = admins(db, alpha)
    assert figure.value == "Not checked" and not section.rows
    assert "Nobody has been added" not in section.empty


def test_a_client_without_exchange_has_no_such_table(db, two_tenants):
    alpha, _ = two_tenants
    plans = [{"servicePlanName": "AAD_PREMIUM", "provisioningStatus": "Success"}]
    collect(db, alpha, skus=[{**SKUS[0], "servicePlans": plans}])
    assert admins(db, alpha)[1:] == (None, None)
