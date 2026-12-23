"""What a client's people are really shown (``web/portal_people.py``): asked of the access checks as each account,
so a role, an override or another company's sign-in counts, and nothing worked out for one person is used for
another."""

import re

import pytest
from flask import g

from officesentry import client_portal as portal
from officesentry import roles
from officesentry.db import utcnow
from officesentry.web import access, portal_people
from tests.conftest import confirmed, login, make_user

ALL = portal.Choice(frozenset({"review", "findings", "users", "emails"}), frozenset({"mfa", "mailboxes"}), frozenset())


def _user(db, uid):
    return db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


@pytest.fixture
def asked_by_admin(app, db):
    """A request of the administrator's, as every page that asks this is."""
    admin = make_user(db, "admin")
    with app.test_request_context("/"):
        g.db, g.user = db, _user(db, admin)
        yield


def _deny(db, uid, capability, tenant_id=None):
    db.execute(
        "INSERT INTO user_access (user_id, tenant_id, capability, allow, created_at) VALUES (?, ?, ?, 0, ?)",
        (uid, tenant_id, capability, utcnow()),
    )


def test_an_override_on_one_account_shows_as_kept_back_for_that_account_only(asked_by_admin, db, two_tenants):
    alpha, bravo = two_tenants
    portal.save(db, ALL, "admin", tenant_id=alpha)
    make_user(db, "ann", role="client", tenants=[alpha])
    bob = make_user(db, "bob", role="client", tenants=[alpha])
    make_user(db, "cat", role="client", tenants=[alpha])
    make_user(db, "elsewhere", role="client", tenants=[bravo])
    _deny(db, bob, "reports.email", alpha)

    both, one = sorted(portal_people.seen(alpha), key=lambda s: -len(s.names))
    assert both.names == ["ann", "cat"] and one.names == ["bob"]
    assert ("report", "mailboxes") in both.shown and not both.kept_back
    assert ("report", "mailboxes") in one.kept_back and ("report", "mfa") in one.shown


def test_it_agrees_with_what_each_account_can_open(client, app, asked_by_admin, db, two_tenants):
    """The same answer as signing in and opening the pages."""
    alpha, _ = two_tenants
    portal.save(db, ALL, "admin", tenant_id=alpha)
    ann = make_user(db, "ann", role="client", tenants=[alpha])
    _deny(db, ann, "reports.identity")
    (seen,) = portal_people.seen(alpha)
    pages = {
        ("report", "mfa"): f"/tenants/{alpha}/data/mfa",
        ("report", "mailboxes"): f"/tenants/{alpha}/data/mailboxes",
        ("page", "findings"): f"/tenants/{alpha}/findings",
        ("page", "review"): f"/tenants/{alpha}/report",
        ("page", "emails"): f"/tenants/{alpha}/schedules",
    }
    theirs = app.test_client()
    login(theirs, "ann")
    for item, url in pages.items():
        assert (theirs.get(url).status_code == 200) == (item in seen.shown), item


def test_someone_signing_in_from_another_company_is_shown_nothing(asked_by_admin, db, two_tenants):
    alpha, _ = two_tenants
    portal.save(db, ALL, "admin", tenant_id=alpha)
    ann = make_user(db, "ann", role="client", tenants=[alpha])
    db.execute("UPDATE users SET entra_tid = 'ffffffff-0000-0000-0000-000000000000' WHERE id = ?", (ann,))
    (seen,) = portal_people.seen(alpha)
    assert not seen.shown and seen.kept_back


def test_accounts_that_are_turned_off_arent_counted(asked_by_admin, db, two_tenants):
    alpha, _ = two_tenants
    ann = make_user(db, "ann", role="client", tenants=[alpha])
    db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (ann,))
    assert portal_people.seen(alpha) == []


def test_asking_as_someone_else_leaves_nothing_behind(asked_by_admin, db, two_tenants):
    alpha, _ = two_tenants
    portal.save(db, portal.NOTHING, "admin", tenant_id=alpha)
    ann = _user(db, make_user(db, "ann", role="client", tenants=[alpha]))
    url = {"tenant_id": alpha, "key": "mfa"}
    assert access.can_open("reports.data_report", **url)
    before = dict(vars(g._get_current_object()))
    with access.as_person(ann):
        assert g.user["username"] == "ann" and not access.is_staff()
        assert not access.can_open("reports.data_report", **url)
    assert dict(vars(g._get_current_object())) == before
    assert access.can_open("reports.data_report", **url) and access.current().is_admin
    with pytest.raises(RuntimeError), access.as_person(ann):
        raise RuntimeError
    assert access.current().is_admin


def test_account_names_are_for_those_who_manage_users(client, app, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "ann@alpha.example", role="client", tenants=[alpha])
    make_user(db, "admin")
    make_user(db, "tech", role="analyst", all_tenants=True)
    for who, named in (("admin", True), ("tech", False)):
        person = app.test_client()
        login(person, who)
        page = person.get(f"/tenants/{alpha}/client-portal").get_data(as_text=True)
        assert "people see now" in page
        assert ("ann@alpha.example" in page) is named and ("1 person" in page) is not named


def test_the_review_step_says_what_a_role_still_keeps_back(client, db, two_tenants):
    alpha, _ = two_tenants
    ann = make_user(db, "ann", role="client", tenants=[alpha])
    make_user(db, "admin")
    portal.save(db, portal.Choice(frozenset({"findings"}), frozenset(), frozenset()), "admin", tenant_id=alpha)
    _deny(db, ann, "reports.email")
    login(client, "admin")
    form = {
        "action": "save",
        "pages": ["review"],
        "reports_mode": "pick",
        "reports": ["mfa", "mailboxes"],
        "schemes_mode": "pick",
    }
    url = f"/tenants/{alpha}/client-portal"
    asked = client.post(url, data=form)
    page = re.sub(r"\s+", " ", asked.get_data(as_text=True))
    new = re.search(r'data-label="Newly shown">([^<]*)', page)[1]
    assert new.startswith("Monthly review, ") and "MFA coverage" in new and "Mail forwarding" in new
    assert re.search(r"Their role still keeps back: Mail forwarding", page)
    assert re.search(r'data-label="No longer shown">Findings<', page)
    assert confirmed(client, asked, url, form).status_code == 302
    assert portal.for_tenant(db, alpha).shows_report("mfa") and roles.role_of(db, _user(db, ann)).kind == "client"
