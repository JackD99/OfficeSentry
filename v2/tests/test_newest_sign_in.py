"""The newest known sign-in wins everywhere: the directory's own dates are read once a night and can be a day behind,
the sign-in log every hour (``licences.last_sign_in``)."""

import copy
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import store
from officesentry.checks import evaluate
from officesentry.licences import last_sign_in
from officesentry.reports import data_reports, people_first, user_profile
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests.seed import seed_tenant
from tests.test_collectors import USERS

NOW = datetime.now(UTC).replace(microsecond=0)
LONG_AGO = (NOW - timedelta(days=120)).strftime("%Y-%m-%dT%H:%M:%SZ")
YESTERDAY = (NOW - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
SUCCEEDED, WRONG_PASSWORD, STOPPED_AT_MFA = 0, 50126, 50074


def signin(code: int) -> dict:
    return {
        **copy.deepcopy(gd.SIGNINS[0]),
        "id": f"s-{code}",
        "createdDateTime": YESTERDAY,
        "userId": "u1",
        "userPrincipalName": "ann@x.com",
        "status": {"errorCode": code},
    }


def seeded(db, tenant_id, code: int, **activity):
    ann = {**USERS[0], "createdDateTime": "2020-01-01T00:00:00Z", "signInActivity": activity}
    seed_tenant(db, tenant_id, users=[ann, *USERS[1:]], signins=[signin(code)])
    return store.get_tenant(db, tenant_id)


def named(db, tenant) -> dict[str, bool]:
    """Who says Ann is inactive."""
    snap = TenantSnapshot(db, tenant)
    stale = next(r for r in evaluate(snap) if r.key == "stale_users")

    def rows(key, title):
        report = data_reports.build(db, tenant, key, opens=data_reports.everything)
        return [str(r) for s in report.sections if s.title == title for r in s.rows]

    page = user_profile.build(db, tenant, "u1")
    return {
        "check": "ann@x.com" in {f.subject for f in stale.findings},
        "inactive accounts": any("ann@x.com" in r for r in rows("inactive", "Inactive members")),
        "licence waste": any("ann@x.com" in r for r in rows("licences", "Accounts to review")),
        "look at first": any(
            "not used" in r.lower() and "ann@x.com" in r for r in rows("people-first", people_first.PEOPLE)
        ),
        "their page": any("sign" in a.text.lower() and "days" in a.text for a in page.attention),
    }


@pytest.mark.parametrize(
    "activity",
    [
        {"lastSignInDateTime": LONG_AGO, "lastSuccessfulSignInDateTime": LONG_AGO},
        {"lastSignInDateTime": YESTERDAY, "lastSuccessfulSignInDateTime": None},
        {},
    ],
    ids=["back since the directory was read", "Microsoft left the date blank", "Microsoft sent no dates"],
)
def test_somebody_who_signed_in_isnt_inactive_anywhere(db, two_tenants, activity):
    tenant = seeded(db, two_tenants[0], SUCCEEDED, **activity)
    assert not any(named(db, tenant).values())
    ann = next(u for u in TenantSnapshot(db, tenant).objects("users", "user") if u["_id"] == "u1")
    assert last_sign_in(ann).strftime("%Y-%m-%dT%H:%M:%SZ") == YESTERDAY


@pytest.mark.parametrize("code", [WRONG_PASSWORD, STOPPED_AT_MFA])
def test_a_try_that_failed_doesnt_count(db, two_tenants, code):
    tenant = seeded(db, two_tenants[0], code, lastSignInDateTime=YESTERDAY, lastSuccessfulSignInDateTime=LONG_AGO)
    said = named(db, tenant)
    assert all(said.values()), said


def test_the_directorys_date_stays_when_its_newer(db, two_tenants):
    now = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    tenant = seeded(db, two_tenants[0], SUCCEEDED, lastSignInDateTime=now, lastSuccessfulSignInDateTime=now)
    ann = next(u for u in TenantSnapshot(db, tenant).objects("users", "user") if u["_id"] == "u1")
    assert last_sign_in(ann) == NOW
