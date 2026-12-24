"""Scheduled emails and the people who lose their access: whose address still gets them, and who can still change
what they send."""

from __future__ import annotations

from html import unescape

import pytest

from officesentry import account_review, delivery, roles
from officesentry.web import saved_views
from tests.conftest import login, make_user

BEFORE, AFTER = "sort=mailboxes%2Fname", "hide=mailboxes%2Fname"


@pytest.fixture
def boss(app, db):
    make_user(db, "boss")
    browser = app.test_client()
    login(browser, "boss")
    return browser


def _user_form(role: str = "analyst", **values) -> dict:
    return {"role": role, **values}


def _text(resp) -> str:
    assert resp.status_code == 200
    return unescape(resp.get_data(as_text=True))


STILL = "is still a contact of"


@pytest.mark.parametrize("how", ["disabled", "lost a client", "deleted"])
def test_an_account_that_loses_access_says_its_address_still_gets_emails(boss, db, two_tenants, how):
    alpha, bravo = two_tenants
    uid = make_user(db, "sam@msp.com", role="analyst", tenants=[alpha, bravo])
    url, both = f"/admin/users/{uid}", {"tenants": [str(alpha), str(bravo)]}
    lost = {"disabled": {**both, "disabled": "1"}, "lost a client": {"tenants": [str(alpha)]}, "deleted": {}}[how]

    def change() -> str:
        if how == "deleted":
            return _text(boss.post(f"{url}/delete", follow_redirects=True))
        return _text(boss.post(url, data=_user_form(**lost), follow_redirects=True))

    if how != "deleted":  # nobody's contact: nothing to say
        page = change()
        assert "Saved." in page and STILL not in page and "a contact of" not in page
        boss.post(url, data=_user_form(**both))
    delivery.add_contact(db, None, "Sam", "Sam@MSP.com")
    delivery.add_contact(db, bravo, "", "sam@msp.com")
    if how != "deleted":  # nothing lost: nothing to say, but the account's page does
        page = _text(boss.post(url, data=_user_form(**both), follow_redirects=True))
        assert STILL not in page and 'is a contact of <a href="/emails#team">your team</a>' in page
    page = change()
    assert STILL in page and '<a href="/emails#team">your team</a>' in page
    assert f'<a href="/tenants/{bravo}/schedules">Bravo Inc</a>' in page
    assert db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 2  # said, not done


def test_somebody_who_manages_accounts_is_not_told_of_clients_they_do_not_see(app, boss, db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, "sam@msp.com", role="analyst", tenants=[alpha, bravo])
    lead = make_user(db, "lead", role="analyst", tenants=[alpha])
    who = db.execute("SELECT * FROM users WHERE id = ?", (lead,)).fetchone()
    roles.set_overrides(db, "boss", who, [roles.Override("users.manage", None, True)])
    delivery.add_contact(db, bravo, "", "sam@msp.com")
    browser = app.test_client()
    login(browser, "lead")
    page = _text(browser.get(f"/admin/users/{uid}"))
    assert "Bravo" not in page and "a contact of" not in page


def test_the_page_for_an_account_that_was_broken_into_lists_its_address(db, two_tenants):
    make_user(db, "sam@msp.com")
    delivery.add_contact(db, None, "", "sam@msp.com")
    delivery.add_contact(db, two_tenants[0], "", "someone@alpha.com")
    left = account_review.left_behind(db, "sam@msp.com", account_review.since())
    assert [(x.kind, x.name, x.endpoint) for x in left] == [
        ("Address that still gets emails", "sam@msp.com", "email.overview")
    ]


# -- Saved views -------------------------------------------------------------------------------------------------


@pytest.fixture
def emailed(app, db, two_tenants):
    """Sam's saved view of Mailboxes, which three scheduled emails send: Alpha's, Bravo's, and one for every client."""
    alpha, bravo = two_tenants
    uid = make_user(db, "sam", role="analyst", all_tenants=True)
    view = saved_views.store(db, uid, "mailboxes", "Big ones", BEFORE)
    ids = {}
    for name, kind, tenant in (("alpha", "report", alpha), ("bravo", "report", bravo), ("every", "digest", None)):
        ids[name] = db.execute(
            "INSERT INTO email_schedules (kind, tenant_id, reports, frequency, hour, created_by, created_at)"
            " VALUES (?, ?, ?, 'weekly', 8, 'boss', '2026-01-01T00:00:00Z')",
            (kind, tenant, '["views"]' if kind == "digest" else "[]"),
        ).lastrowid
        chosen = delivery.ScheduledView("mailboxes", "Big ones", BEFORE, "csv", view)
        delivery.set_schedule_views(db, ids[name], [chosen])
    browser = app.test_client()
    login(browser, "sam")

    def save() -> tuple[str, dict]:
        """Save the view again, then rename it. What the page said, and what each email sends now."""
        data = {"name": "Big ones", "query": AFTER, "tenant_id": alpha}
        said = _text(browser.post("/reports/mailboxes/views", data=data, follow_redirects=True))
        browser.post(f"/views/{view}/rename", data={"name": "Renamed"})
        rows = {n: delivery.schedule_views(db, i)[0] for n, i in ids.items()}
        assert db.execute("SELECT name, query FROM saved_views").fetchone()[:] == ("Renamed", AFTER)
        return said, {n: (v.name, v.query) for n, v in rows.items()}

    save.uid, save.alpha, save.bravo = uid, alpha, bravo
    return save


OLD, NEW = ("Big ones", BEFORE), ("Renamed", AFTER)


def test_a_view_saved_again_changes_only_the_emails_its_owner_can_change(db, emailed):
    said, sends = emailed()  # an analyst sets up a client's emails, not those across every client
    assert sends == {"alpha": NEW, "bravo": NEW, "every": OLD}
    assert "The emails that send it will use the new version. 1 email you can't change keeps the version" in said


def test_an_email_of_a_client_they_lost_keeps_its_version(db, emailed):
    db.execute("UPDATE users SET all_tenants = 0 WHERE id = ?", (emailed.uid,))
    db.execute("INSERT INTO user_tenants (user_id, tenant_id) VALUES (?, ?)", (emailed.uid, emailed.alpha))
    said, sends = emailed()
    assert sends == {"alpha": NEW, "bravo": OLD, "every": OLD}
    assert "2 emails you can't change keep the version from before" in said


@pytest.mark.parametrize("lost", ["emails.manage", "reports.email"])
def test_nor_one_they_may_no_longer_set_up_or_whose_report_they_lost(db, emailed, lost):
    db.execute(
        "INSERT INTO user_access (user_id, tenant_id, capability, allow, created_at) VALUES (?, ?, ?, 0, '2026-01-01')",
        (emailed.uid, emailed.bravo, lost),
    )
    assert emailed()[1] == {"alpha": NEW, "bravo": OLD, "every": OLD}


def test_an_admins_emails_all_follow(db, emailed):
    db.execute("UPDATE users SET role = 'admin', role_id = NULL WHERE id = ?", (emailed.uid,))
    said, sends = emailed()
    assert set(sends.values()) == {NEW} and "you can't change" not in said
