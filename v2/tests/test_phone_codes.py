"""Microsoft's text and voice codes ending (``phone_codes``): each person's date, and one count on the report,
across clients, in Coming up and on the account page."""

from datetime import UTC, date, datetime

import pytest

from officesentry import phone_codes, store, upcoming
from officesentry.reports import data_reports, rollups, views
from officesentry.reports.auth_methods import CODES
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_auth_methods import _reg, _user

FEB, JULY = "2027-02-01", "2027-07-01"
FEB_LABEL, JULY_LABEL = "Codes end 1 Feb 2027", "Codes end 1 Jul 2027"
NOW = datetime(2026, 12, 23, tzinfo=UTC)
WHEN = "2026-01-01T00:00:00Z"


def _guest(uid, upn, **extra):
    return _user(uid, uid, upn, WHEN) | {"userType": "Guest", "assignedLicenses": []} | extra


# Ann holds Global Administrator all the time and Eve can activate it (``graphdata``).
USERS = [
    _user("u1", "Ann", "ann@x.com", WHEN),
    _user("u5", "Eve", "eve@x.com", WHEN),
    _user("u6", "Carl", "carl@x.com", WHEN),
    _user("u8", "Dana", "dana@x.com", WHEN),
    _user("u9", "Left", "left@x.com", WHEN) | {"accountEnabled": False},
    _guest("g1", "pat_fabrikam.com#EXT#@x.com", externalUserState="Accepted"),
    _guest("g2", "temp@x.com"),
    _user("m1", "Partner", "kim_fabrikam.com#EXT#@x.com", WHEN),  # another organisation's account, as a member
]
PHONE = ["mobilePhone", "email"]
REGISTRATION = [
    _reg("u1", "ann@x.com", ["mobilePhone"], admin=True),
    _reg("u5", "eve@x.com", ["officePhone"]),
    _reg("u6", "carl@x.com", PHONE),
    _reg("u8", "dana@x.com", ["mobilePhone", "softwareOneTimePasscode"]),
    _reg("u9", "left@x.com", PHONE),
    _reg("g1", "pat_fabrikam.com#EXT#@x.com", PHONE),
    _reg("g2", "temp@x.com", PHONE),
    _reg("m1", "kim_fabrikam.com#EXT#@x.com", PHONE),
]


@pytest.fixture
def tenant(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=USERS, registration=REGISTRATION, ca=[gd.CA_MFA_ALL])
    return store.get_tenant(db, alpha)


def _report(db, tenant, now=NOW):
    return data_reports.build(db, tenant, "auth-methods", now)


def _figures(report):
    return {h.label: h.value for h in report.highlights}


def _codes(db, tenant, now):
    return [i for i in upcoming.collect(db, [tenant], now).items if i.type == upcoming.CODES]


def test_each_person_gets_the_date_for_their_group(db, tenant):
    found = {p.user["_id"]: (p.group, p.ends.isoformat()) for p in phone_codes.people(TenantSnapshot(db, tenant))}
    assert found == {
        "u1": (phone_codes.GLOBAL_ADMIN, JULY),
        "u5": (phone_codes.MEMBER, FEB),  # only eligible: Microsoft's later date is for an active role
        "u6": (phone_codes.MEMBER, FEB),
        "g1": (phone_codes.EXTERNAL, JULY),
        "g2": (phone_codes.INTERNAL_GUEST, FEB),
        "m1": (phone_codes.EXTERNAL, JULY),
    }  # not Dana, who also has an app, nor the blocked account


def test_an_activated_role_doesnt_earn_the_later_date():
    class Snap:
        def objects(self, collector, kind):
            row = {"roleName": "Global Administrator", "principalId": "u5", "directoryScopeId": "/"}
            return [row | {"assignment": "active"}, row | {"assignment": "eligible"}]

    assert phone_codes.global_admins(Snap()) == set()


def test_the_count_is_the_same_everywhere(client, db, tenant):
    report = _report(db, tenant)
    assert _figures(report)[FEB_LABEL] == 3 and _figures(report)[JULY_LABEL] == 3
    section = report.sections[0]
    assert section.title == CODES and [r[2] for r in section.rows] == [FEB] * 3 + [JULY] * 3
    assert "telephony provider" in section.intro and "can't see whether it has" in section.intro

    rollup = rollups.build(db, [tenant], "auth-methods", now=NOW)
    names = [c.label for c in rollup.columns]
    assert FEB_LABEL in names and JULY_LABEL in names

    (item,) = _codes(db, tenant, NOW)  # July is further off than Coming up looks
    assert item.title == "3 people with only a text or voice code"
    assert (item.due, item.days, item.severity) == (date(2027, 2, 1), 40, "medium")
    # Both figures and Coming up's link open exactly those people.
    path = f"/tenants/{tenant['id']}/data/auth-methods"
    links = dict(zip(_figures(report), views.headline_links(report, path)["highlights"], strict=True))
    assert links[FEB_LABEL] == item.href
    shown = views.apply(report, views.View.parse(item.href.split("?")[1].split("#")[0])).sections[0]
    assert {r[0] for r in shown.rows} == {"eve@x.com", "carl@x.com", "temp@x.com"}
    make_user(db, "admin")
    login(client, "admin")
    assert client.get(item.href.split("#")[0]).status_code == 200
    assert b"3 people with only a text or voice code" in client.get("/upcoming").data
    assert b"Microsoft stops sending these codes on 1 Feb 2027" in client.get(f"/tenants/{tenant['id']}/users/u6").data
    assert b"Microsoft stops sending these codes on 1 Jul 2027" in client.get(f"/tenants/{tenant['id']}/users/u1").data


@pytest.mark.parametrize(
    ("now", "due", "says"),
    [
        (datetime(2027, 1, 10, tzinfo=UTC), [(FEB, "high", upcoming.DAYS_30)], "Microsoft stops"),
        (datetime(2027, 2, 10, tzinfo=UTC), [(FEB, "high", upcoming.NOW)], "Microsoft stopped"),
        (datetime(2027, 3, 20, tzinfo=UTC), [], ""),
        (datetime(2027, 4, 20, tzinfo=UTC), [(JULY, "medium", upcoming.DAYS_90)], "1 Jul 2027"),
    ],
)
def test_coming_up_as_the_dates_pass(db, tenant, now, due, says):
    items = _codes(db, tenant, now)
    assert [(i.due.isoformat(), i.severity, i.window) for i in items] == due
    assert all(says in i.detail and "telephony provider" in i.detail for i in items)


def test_nobody_affected(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=USERS[3:4], registration=REGISTRATION[3:4])
    tenant = store.get_tenant(db, alpha)
    report = _report(db, tenant)
    assert _figures(report)[FEB_LABEL] == 0 and not report.sections[0].rows
    assert JULY_LABEL not in _figures(report)  # shown only where someone has the later date
    assert _codes(db, tenant, NOW) == []


def test_not_checked_without_registration(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=USERS, registration=[])
    db.execute("DELETE FROM objects WHERE kind = 'mfa_registration'")
    db.commit()
    tenant = store.get_tenant(db, alpha)
    report = _report(db, tenant)
    assert _figures(report)[FEB_LABEL] == "Not checked" and CODES not in [s.title for s in report.sections]
    assert _codes(db, tenant, NOW) == []


def test_other_clouds_have_no_date(db, tenant):
    db.execute("UPDATE tenants SET cloud = 'gcc_high' WHERE id = ?", (tenant["id"],))
    db.commit()
    tenant = store.get_tenant(db, tenant["id"])
    report = _report(db, tenant)
    assert FEB_LABEL not in _figures(report) and any("hasn't given a date" in n for n in report.notes)
    assert _codes(db, tenant, NOW) == []
