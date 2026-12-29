"""The report library's own tables about admins and people, with Microsoft simulated at the HTTP level."""

from datetime import UTC, datetime

from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from tests import exchangedata as xd
from tests import test_said_once as said_once
from tests.seed import seed_tenant
from tests.test_collectors import USERS
from tests.test_exchange_admins import collect


def _build(db, tenant_id, key):
    tenant = store.get_tenant(db, tenant_id)
    return data_reports.build(db, tenant, key, datetime.now(UTC), opens=data_reports.everything)


def _rows(report):
    section = report.sections[0]
    return {str(r[0]): dict(zip(section.columns, r, strict=True)) for r in section.rows}


def test_an_admin_is_listed_once_with_all_they_hold_everywhere(db, two_tenants):
    alpha, _ = two_tenants
    collect(db, alpha)
    report = _build(db, alpha, "admin-people")
    accounts = [str(r[0]) for r in report.sections[0].rows]
    assert len(accounts) == len(set(accounts))
    ann = _rows(report)["ann@x.com"]
    places, roles = ann["Admin in"].split(", "), ann["Roles"].split(", ")
    assert {"Entra ID", "Exchange"} <= set(places) and ann["Places"] == len(places)
    assert "Discovery Management (Exchange)" in roles and ann["Roles held"] == len(roles)


def test_somebody_with_rights_only_in_exchange_is_found(db, two_tenants):
    alpha, _ = two_tenants
    new = {"id": "ux9", "userPrincipalName": "zoe@x.com", "mail": "zoe@x.com", "accountEnabled": True}
    members = xd.ROLE_GROUP_MEMBERS | {"rg-disc": [xd._role_member("ux9", "Zoe", "zoe@x.com", "UserMailbox")]}
    collect(db, alpha, members=members, users=[*USERS, new])
    report = _build(db, alpha, "admin-people")
    found = judge(report, ENTRIES["admin-people-hidden"])
    listed = {str(found.section.rows[r][0]) for r in found.rows}
    assert "zoe@x.com" in listed and "ann@x.com" not in listed  # Ann is an admin in Entra ID too


def test_nobody_is_called_the_only_admins_when_a_group_could_not_be_read(db, two_tenants):
    alpha, _ = two_tenants
    refused = (400, {"error": {"code": "BadRequest", "message": "no"}})
    collect(db, alpha, groups=[xd.ROLE_GROUPS[2]], members={"rg-disc": refused})
    report = _build(db, alpha, "admin-people")
    assert any("somebody may be missing" in n and "Discovery Management" in n for n in report.notes)
    found = judge(report, ENTRIES["admin-people-hidden"])
    assert found.rows or not found.known  # "none" isn't an answer


def test_who_is_left_out_is_said_with_how_many(db, two_tenants):
    alpha, _ = two_tenants
    gone = [xd._role_member("ux8", "Gone", "gone@x.com"), xd._role_member("", "Stray", "stray@x.com")]
    collect(db, alpha, members=xd.ROLE_GROUP_MEMBERS | {"rg-disc": gone})
    report = _build(db, alpha, "admin-people")
    assert not {"gone@x.com", "stray@x.com"} & _rows(report).keys()
    notes = " ".join(report.notes)
    assert "2 people with admin rights" in notes and "gone@x.com and stray@x.com" in notes
    assert "1 group or app with admin rights" in notes and "m1@x.com" in notes  # a mail group in one of them
    assert judge(report, ENTRIES["admin-people-hidden"]).partly  # so "none" isn't an answer


def test_a_role_counts_each_holder_once_and_leaves_out_blocked_accounts(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    holders = _build(db, alpha, "admins").facts["roles"]
    live = {
        p["label"]
        for p in holders.values()
        if p["enabled"] is not False and "Global Administrator" in [*p["active"], *p["eligible"]]
    }
    row = _rows(_build(db, alpha, "admin-roles-held"))["Global Administrator"]
    assert set(row["Who"].split(", ")) == live and row["People"] + row["Apps"] + row["Groups"] == len(live)
    assert row["Always on"] + row["Switched on when needed"] == len(live)


def test_each_split_counts_the_same_people(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = _build(db, alpha, "people-by-group")
    totals = {}
    for by, _, people, with_mfa, _, without, _ in report.sections[0].rows:
        totals.setdefault(by, []).append(people)
        assert with_mfa == "Unknown" or with_mfa + without <= people
    assert set(totals) == {"Department", "Office", "Job title", "Company", "Country"}
    assert len({sum(n) for n in totals.values()}) == 1
    accounts = _build(db, alpha, "all-users").sections[0]
    at = {c: i for i, c in enumerate(accounts.columns)}
    staff = [r for r in accounts.rows if r[at["Type"]] == "Member" and r[at["Sign-in"]] == "Allowed"]
    assert sum(totals["Office"]) == len(staff)


def test_nothing_read_is_said_and_not_shown_as_nobody(db, two_tenants):
    alpha, _ = two_tenants
    for key in ("admin-people", "admin-roles-held", "people-by-group"):
        assert "hasn't been collected" in str(_build(db, alpha, key).unavailable)


def test_people_whose_last_sign_in_isnt_known_arent_counted_as_away(db, two_tenants):
    alpha, _ = two_tenants
    known = {"signInActivityAvailable": True, "lastSignInDateTime": "2020-01-01T00:00:00Z"}
    people = {"ann": ("Sales", known), "bob": ("Sales", {"signInActivityAvailable": False}), "cat": ("IT", {})}
    users = [
        {"_id": uid, "id": uid, "userPrincipalName": f"{uid}@x.com", "accountEnabled": True, "userType": "Member"}
        | more
        for uid, (_, more) in people.items()
    ]
    said_once.collect(db, alpha, "users", 0, user=users)
    details = [{"_id": uid, "id": uid, "department": team} for uid, (team, _) in people.items()]
    said_once.collect(db, alpha, "user_details", 0, person=details)
    away = {
        name: row["Not signed in for 90 days"] for name, row in _named(_build(db, alpha, "people-by-group")).items()
    }
    assert away["Sales"] == 1 and away["IT"] == "Unknown"


def _named(report):
    section = report.sections[0]
    return {r[1]: dict(zip(section.columns, r, strict=True)) for r in section.rows if r[0] == "Department"}
