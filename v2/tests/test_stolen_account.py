"""A person's page opens with "This account may be stolen" whenever Microsoft's signs say so, and never otherwise."""

import re
from html import unescape
from io import BytesIO

import pytest
from openpyxl import load_workbook

from officesentry import client_portal as portal
from officesentry import identity_protection, store
from officesentry.reports import data_reports, glance, problems, ticket_text
from officesentry.reports import profile as profiles
from officesentry.reports.profile.stolen import LEAD
from tests import graphdata as gd
from tests import identitydata as idd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import USERS
from tests.test_risky_users import P2_SKUS


def _person(db, tenant_id, user_id, opens=data_reports.everything):
    page = profiles.build(db, store.get_tenant(db, tenant_id), user_id, opens=opens)
    problems.once(page)
    return page


def _collect(db, tenant_id, **answers):
    seed_tenant(db, tenant_id, users=[*USERS, gd.INFO_USER], skus=P2_SKUS, **answers)


def _seed(db, tenant_id, users=(), detections=()):
    _collect(db, tenant_id, risky_users=list(users), risk_detections=list(detections))


def _detection(kind, state="atRisk", level="medium", days=2):
    found = dict(idd.RISK_DETECTIONS[0], id="d-1", userId="u1", userPrincipalName="ann@x.com")
    at = gd._days_ago(days)
    return found | dict(riskEventType=kind, riskState=state, riskLevel=level, detectedDateTime=at, activityDateTime=at)


@pytest.mark.parametrize(
    ("users", "detections", "warned"),
    [
        ([gd._risky_user("u1", "ann@x.com", "high", "atRisk")], [], "Microsoft rates it high risk"),
        ([gd._risky_user("u1", "ann@x.com", "low", "confirmedCompromised")], [], "An admin confirmed"),
        ([], [_detection("leakedCredentials")], "Its password was found in a leak on "),
        ([gd._risky_user("u1", "ann@x.com", "medium", "atRisk")], [], None),
        ([gd._risky_user("u1", "ann@x.com", "none", "remediated")], [], None),
        ([], [_detection("unlikelyTravel")], None),
        ([], [_detection("leakedCredentials", "remediated")], None),
        # Put right since it was detected, though the detection itself still says it's open.
        ([gd._risky_user("u1", "ann@x.com", "none", "remediated", days=1)], [_detection("leakedCredentials")], None),
        ([], [], None),
    ],
)
def test_only_the_signs_of_theft_bring_the_warning(db, two_tenants, users, detections, warned):
    _seed(db, two_tenants[0], users, detections)
    told = glance.person(_person(db, two_tenants[0], "u1"))
    assert told.lead.startswith(LEAD) == bool(warned)
    assert not warned or warned in told.lead


def test_nothing_that_reads_as_fine_is_above_the_steps(client, db, two_tenants):
    _seed(db, two_tenants[0], [gd._risky_user("u1", "ann@x.com", "high", "atRisk")])
    make_user(db, "sam", "admin")
    login(client, "sam")
    page = client.get(f"/tenants/{two_tenants[0]}/users/u1").text
    top = page[page.index('id="answer"') : page.index('id="attention"')]
    assert LEAD in top and "Block sign-in" in top and "Revoke their sessions" in top
    assert "Sign-in is allowed" not in top and "MFA" not in re.sub(r"Remove any MFA method", "", top)
    ticket = ticket_text.person(db, _person(db, two_tenants[0], "u1"))
    assert ticket.index(LEAD) < ticket.index("Sign-in:")


def test_every_account_microsoft_rates_high_is_warned_about_and_no_other(db, two_tenants):
    _collect(db, two_tenants[0])
    tenant = store.get_tenant(db, two_tenants[0])
    snap = profiles.page.TenantSnapshot(db, tenant)
    high = {
        r["userId"]
        for r in identity_protection.rows(snap)
        if identity_protection.open_risk(r) and identity_protection.severity(r) == "high"
    }
    certain = {"leakedCredentials", "adminConfirmedUserCompromised", "attackerinTheMiddle"}
    high |= {
        r["userId"]
        for r in snap.objects("risk_detections", "risk_detection")
        if r["kind"] in certain and identity_protection.open_risk(r)
    }
    users = [u["_id"] for u in snap.objects("users", "user")]
    warned = {u for u in users if glance.person(_person(db, two_tenants[0], u)).stolen}
    assert warned == high & set(users) and warned and len(warned) < len(users)


def test_whoever_cant_open_the_risk_reports_isnt_told(db, two_tenants):
    _seed(db, two_tenants[0], [gd._risky_user("u1", "ann@x.com", "high", "atRisk")], [_detection("leakedCredentials")])
    shut = {"risky-users", "risk-detections", "sign-ins"}
    page = _person(db, two_tenants[0], "u1", opens=lambda key: key not in shut)
    assert page.stolen is None and "stolen" not in glance.person(page).lead
    # And it's named as left out for an account with no risk too, so the page doesn't give it away.
    other = _person(db, two_tenants[0], "u7", opens=lambda key: key not in shut)
    assert {"Risky users", "Risk detections"} <= set(page.closed) and {"Risky users", "Risk detections"} <= set(
        other.closed
    )


def test_a_blocked_account_is_told_to_stay_blocked(db, two_tenants):
    _collect(db, two_tenants[0])
    page = _person(db, two_tenants[0], "u2")  # confirmed compromised, and blocked
    assert page.stolen.steps[0].text.startswith("Sign-in is already blocked.")


@pytest.mark.parametrize("named", [True, False])
def test_a_client_is_told_who_to_contact_and_the_team_keeps_the_steps(client, db, two_tenants, named):
    alpha = two_tenants[0]
    _seed(db, alpha, [gd._risky_user("u1", "ann@x.com", "high", "atRisk")])
    if named:
        for key, value in {"name": "Harbour desk", "phone": "01234 567890", "email": "help@harbour.example"}.items():
            db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (f"brand_support_{key}", value))
    make_user(db, "sam", "admin")
    make_user(db, "reader", role="client", tenants=[alpha])

    portal.save(db, portal.Choice(frozenset({"users"})), "sam", tenant_id=alpha)

    def seen(who):
        client.post("/logout")
        login(client, who)
        page = client.get(f"/tenants/{alpha}/users/u1").text
        sheets = load_workbook(BytesIO(client.get(f"/tenants/{alpha}/users/u1.xlsx").data))
        first = page[page.index('id="answer"') : page.index('id="attention"')]
        ticket = unescape(re.search(r'data-copy-text="([^"]*)"', page)[1])
        cells = [str(c) for sheet in sheets for row in sheet.iter_rows(values_only=True) for c in row if c]
        return first, ticket, " ".join(c for c in cells if LEAD in c)

    admin_steps = (
        "Block sign-in in the",
        "Reset the password, and",
        "Revoke their sessions in Entra",
        "When it's safe",
    )
    top, *copies = seen("reader")
    for text in map(unescape, (top, *copies)):
        assert LEAD in text and "Microsoft rates it high risk" in text
        assert f"Get in touch now with {'Harbour desk' if named else 'your IT provider'}." in text
        assert not any(step in text for step in admin_steps)
        assert ("01234 567890" in text and "help@harbour.example" in text) == named
    assert ('href="tel:01234567890"' in top) == named
    for text in map(unescape, seen("sam")):
        assert all(step in text for step in admin_steps)
        assert "Get in touch now" not in text and "01234 567890" not in text
