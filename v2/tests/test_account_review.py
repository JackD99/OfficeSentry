"""Shutting out an account that may have been broken into, and what it left (account_review.py, web/trouble.py)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import account_review, permissions, roles, store
from officesentry.api import tokens
from officesentry.db import audit
from officesentry.desks import DESKS
from tests.conftest import login, make_user
from tests.test_share_links import _no_pdf, make, shared  # noqa: F401

LONG_AGO = "2020-01-01T00:00:00Z"


@pytest.fixture
def boss(app, db):
    make_user(db, "boss")
    browser = app.test_client()
    login(browser, "boss")
    return browser


@pytest.fixture
def intruder(app, db):
    make_user(db, "alex")
    browser = app.test_client()
    login(browser, "alex")
    return browser


def _id(db, username):
    return db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()[0]


def _left(db, username="alex"):
    return {(x.kind, x.name, x.tenant_id) for x in account_review.left_behind(db, username, account_review.since())}


def test_one_button_ends_every_way_in(app, boss, intruder, db, vault):
    tokens.switch(db, True, "boss")
    _, secret = tokens.create(db, db.execute("SELECT * FROM users WHERE username = 'alex'").fetchone(), "x", 30)
    uid = _id(db, "alex")
    db.execute("UPDATE users SET totp_enabled_at = 'x', totp_secret_enc = ? WHERE id = ?", (vault.encrypt("s"), uid))
    page = boss.get(f"/admin/trouble/account?user={uid}").get_data(as_text=True)
    assert "Shut alex out" in page
    resp = boss.post(f"/admin/trouble/account/{uid}/secure", follow_redirects=True).get_data(as_text=True)
    assert "alex is shut out: signed out of 1 browser, 1 API token and 0 auditor links revoked" in resp
    assert "Shut alex out" not in resp and "Let them back in" in resp
    assert intruder.get("/account").status_code == 302
    assert app.test_client().get("/api/v1/me", headers={"Authorization": f"Bearer {secret}"}).status_code == 401
    # Enabling the account again isn't enough: the password the intruder knew is gone too.
    db.execute("UPDATE users SET disabled = 0 WHERE id = ?", (uid,))
    login(intruder, "alex")
    assert intruder.get("/account").status_code == 302
    assert "has no password" in boss.get(f"/admin/users/{uid}").get_data(as_text=True)
    new = "Kettle-Drum-Orchard-42"
    admin = roles.by_key(db, permissions.UPGRADE_ROLE["admin"])
    boss.post(f"/admin/users/{uid}", data={"role": str(admin.id), "password": new})
    assert login(intruder, "alex", new).headers["Location"].endswith("/login/new-password")
    assert "user_secured" in [r[0] for r in db.execute("SELECT action FROM audit_log")]


def test_you_cant_shut_yourself_out(boss, db):
    uid = _id(db, "boss")
    assert "This is your own account" in boss.get(f"/admin/trouble/account?user={uid}").get_data(as_text=True)
    boss.post(f"/admin/trouble/account/{uid}/secure")
    assert boss.get("/account").status_code == 200
    assert db.execute("SELECT disabled FROM users WHERE id = ?", (uid,)).fetchone()[0] == 0


def test_only_an_administrator(app, db):
    make_user(db, "sam", role="analyst", all_tenants=True)
    browser = app.test_client()
    login(browser, "sam")
    uid = _id(db, "sam")
    assert browser.get(f"/admin/trouble/account?user={uid}").status_code == 403
    assert browser.post(f"/admin/trouble/account/{uid}/secure").status_code == 403


def test_an_unknown_account_is_not_found(boss):
    assert boss.get("/admin/trouble/account?user=999").status_code == 404
    assert boss.get("/admin/trouble/account?user=x").status_code == 404
    assert boss.post("/admin/trouble/account/999/secure").status_code == 404


def test_what_it_left_is_listed_until_it_is_undone(boss, intruder, db, two_tenants):
    """Through the real pages, so the activity log's own wording is what is read back."""
    alpha, _ = two_tenants
    intruder.post("/admin/users", data={"username": "ghost", "role": "admin", "password": "Kettle-Drum-Orchard-42"})
    intruder.post(f"/tenants/{alpha}/contacts", data={"name": "Eve", "email": "eve@evil.example"})
    intruder.post("/admin/api", data={"enabled": "1"})
    db.execute(
        "INSERT INTO email_schedules (kind, tenant_id, frequency, hour, created_by, created_at)"
        " VALUES ('report', ?, 'monthly', 7, 'alex', ?)",
        (alpha, datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")),
    )
    assert _left(db) >= {
        ("Account it made", "ghost", None),
        ("Email contact it added", "eve@evil.example", alpha),
        ("Scheduled email it made", "Reports", alpha),
    }
    page = boss.get(f"/admin/trouble/account?user={_id(db, 'alex')}").get_data(as_text=True)
    assert "eve@evil.example" in page and f"/admin/users/{_id(db, 'ghost')}" in page and "Alpha" in page
    # Undone, or gone with the client: no longer listed.
    db.execute("DELETE FROM users WHERE username = 'ghost'")
    db.execute("DELETE FROM contacts")
    db.execute("UPDATE email_schedules SET enabled = 0")
    assert not {x for x in _left(db) if "it made" in x[0] or "added" in x[0]}


def test_a_change_to_one_clients_own_settings_leads_to_that_client(boss, intruder, db, two_tenants):
    alpha, bravo = two_tenants
    url = f"/tenants/{alpha}/overrides"
    intruder.post(url, data={"key": "alerts.min_severity", "action": "save", "value": "critical"})
    intruder.post(url, data={"key": "retention.findings_days", "action": "save", "findings_days": "30"})
    changed = "Setting it changed"
    assert _left(db) >= {(changed, "A client's own settings", alpha), (changed, "Data retention", alpha)}
    for action, tenant in (("tenant_groups_changed", alpha), ("tenant_group_updated", None)):
        audit(db, "alex", action, tenant)  # a group's settings are its clients' too
    assert _left(db) >= {(changed, "Which groups a client is in", alpha), (changed, "Who is in a client group", None)}
    page = boss.get(f"/admin/trouble/account?user={_id(db, 'alex')}").get_data(as_text=True)
    assert url in page
    audit(db, "alex", "client_setting_cleared")  # that client has been deleted since
    assert (changed, "A client's own settings", None) not in _left(db)


@pytest.mark.parametrize("desk", DESKS, ids=lambda d: d.key)
def test_where_it_sent_a_clients_tickets_leads_to_that_client(boss, intruder, db, two_tenants, desk):
    """Matched on the real page, so what the activity log says is what's read back."""
    alpha, bravo = two_tenants
    named = store.get_tenant(db, alpha)["name"]
    db.execute(f"INSERT INTO {desk.key}_company_list (company_id, name) VALUES (174, ?)", (named,))
    intruder.post(f"/admin/{desk.key}/companies", data={f"company-{alpha}": f"{named} (#174)"})
    assert desk.mappings(db)[alpha]["company_id"] == 174
    what = f"Where its tickets go in {desk.name}"
    assert _left(db) == {("Setting it changed", what, alpha)}
    page = boss.get(f"/admin/trouble/account?user={_id(db, 'alex')}").get_data(as_text=True)
    assert what in page and f'href="/admin/{desk.key}#client-{alpha}"' in page
    assert f'<tr id="client-{alpha}">' in boss.get(f"/admin/{desk.key}").get_data(as_text=True)

    audit(db, "alex", f"{desk.key}_company_matched", bravo, "none, was Bravo (#9)")  # taking one out counts too
    audit(db, "alex", f"{desk.key}_company_matched", None, "none to Gone (#7)")  # that client has been deleted since
    assert _left(db) == {("Setting it changed", what, alpha), ("Setting it changed", what, bravo)}


def test_autotask_matches_from_before_each_had_its_own_entry(db):
    audit(db, "alex", "autotask_companies_mapped", detail="Alpha: Alpha Ltd; Bravo: none")
    assert _left(db) == {("Setting it changed", "Where clients' tickets go in Autotask", None)}


def test_only_this_account_and_only_lately(db):
    audit(db, "alex", "alert_settings_updated")
    audit(db, "sam", "email_settings_updated")
    audit(db, "alex", "role_created", detail="Old role")
    db.execute("UPDATE audit_log SET ts = ? WHERE action = 'role_created'", (LONG_AGO,))
    assert _left(db) == {("Setting it changed", "Where alerts go", None)}


def test_an_account_it_made_then_changed_is_listed_once(db):
    make_user(db, "ghost")
    audit(db, "alex", "user_created", detail="ghost (Administrator)")
    audit(db, "alex", "user_access_changed", detail="ghost: +users.manage@1")
    audit(db, "alex", "user_updated", detail="alex: role=Administrator")  # itself: not left behind
    assert _left(db) == {("Account it made", "ghost", None)}


def test_downloads_and_addresses(db, two_tenants):
    alpha, bravo = two_tenants
    for tenant in (alpha, alpha, bravo):
        audit(db, "alex", "report_downloaded", tenant, "findings.csv")
    audit(db, "alex", "rollup_downloaded")
    for ip in ("203.0.113.7", "203.0.113.7", "198.51.100.1"):
        audit(db, "alex", "login")
        db.execute("UPDATE audit_log SET ip = ? WHERE id = (SELECT MAX(id) FROM audit_log)", (ip,))
    after = account_review.since()
    got = {r["name"]: r["files"] for r in account_review.downloads(db, "alex", after)}
    assert sorted(got.values()) == [1, 1, 2] and None in got
    assert {r["ip"]: r["times"] for r in account_review.addresses(db, "alex", after)} == {
        "203.0.113.7": 2,
        "198.51.100.1": 1,
    }


def test_every_page_it_links_to_exists(app):
    named = {e for _, e in account_review.SETTINGS.values()} | {
        e for _, one, every in account_review._CLIENTS.values() for e in (one, every) if e
    }
    named |= {page for _, page in account_review._MATCHES.values()}
    assert named <= set(app.view_functions)


def test_its_auditor_links_are_listed_then_end_for_good(app, client, db, shared):  # noqa: F811
    make_user(db, "alex")
    alex, stranger = app.test_client(), app.test_client()
    login(alex, "alex")
    theirs, others = make(alex, shared[0]), make(client, shared[0])
    [(kind, name, tenant)] = [x for x in _left(db) if "link" in x[0]]
    assert kind == "Auditor link it made" and name.endswith("for Northgate Insurance") and tenant == shared[0]
    client.post(f"/admin/trouble/account/{_id(db, 'alex')}/secure")
    db.execute("UPDATE users SET disabled = 0 WHERE username = 'alex'")
    assert stranger.get(theirs).status_code == 404 and stranger.get(others).status_code == 200
    assert not [x for x in _left(db) if "link" in x[0]]
