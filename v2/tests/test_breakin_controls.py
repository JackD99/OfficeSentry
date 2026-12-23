"""How the controls for a break-in hold together: Confirm it's you, lockdown, resetting every sign-in and who gets the
security alerts. Each on its own is in test_confirm_first.py, test_lockdown.py and test_portal_alerts.py."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta

import pytest
import responses

from officesentry import account_review, alerts, permissions, portal_alerts, roles, sso
from officesentry.db import audit
from tests.conftest import PASSWORD, login, make_user
from tests.test_confirm_first import NEW, _app, _asked, _users
from tests.test_login_security import enrol
from tests.test_portal_alerts import _alert_form, _calls, _to
from tests.test_system_health import HOOK, SEND_MAIL, channels, public_dns  # noqa: F401

NEW_PASSWORD = "Kettle-Drum-Orchard-42"


def _id(db, name):
    return db.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _copy_cookie(app, source):
    """Another browser with the session cookie ``source`` has now."""
    other = app.test_client()
    name = app.config["SESSION_COOKIE_NAME"]
    other.set_cookie(name, source.get_cookie(name).value)
    return other


def _pass(app, db, vault, cfg):
    now = datetime.now(UTC)
    portal_alerts.look(db, now)
    portal_alerts.send_pending(app, db, vault, cfg, now)


def _mailed(rsps) -> list[str]:
    return [a for c in _calls(rsps, SEND_MAIL) for a in _to(c)]


# -- A new cookie for this browser ------------------------------------------------------------------------


@pytest.fixture
def owner_and_copy(cfg, db):
    portal = _app(cfg, require_mfa="off")
    make_user(db, "boss")
    owner = portal.test_client()
    login(owner, "boss")
    return owner, _copy_cookie(portal, owner)


def test_confirming_counts_for_this_browser_and_not_an_earlier_cookie(owner_and_copy, db):
    owner, copy = owner_and_copy
    assert _asked(copy.post("/admin/users", data=NEW))
    owner.post("/admin/users", data={**NEW, "username": "colleague", "confirm_password": PASSWORD})
    copy.post("/admin/users", data=NEW)
    assert _users(db) == ["boss", "colleague"]


def test_locking_down_ends_an_earlier_cookie(owner_and_copy):
    owner, copy = owner_and_copy
    owner.post("/admin/trouble/lock", data={"only": "1", "confirm_password": PASSWORD})
    assert owner.get("/account").status_code == 200
    assert copy.get("/account").status_code != 200


def test_changing_your_password_ends_an_earlier_cookie(owner_and_copy):
    owner, copy = owner_and_copy
    owner.post("/account/password", data={"current": PASSWORD, "password": NEW_PASSWORD, "confirm": NEW_PASSWORD})
    assert owner.get("/account").status_code == 200
    assert copy.get("/account").status_code != 200


# -- Reset every sign-in ----------------------------------------------------------------------------------------


def test_after_a_reset_no_old_password_works(app, db, vault):
    make_user(db, "boss")
    make_user(db, "dormant")
    db.execute(
        "UPDATE users SET totp_enabled_at = 'x', totp_secret_enc = ? WHERE username = 'dormant'", (vault.encrypt("s"),)
    )
    boss = app.test_client()
    login(boss, "boss")
    assert login(app.test_client(), "dormant").headers["Location"].endswith("/login/code")  # two-step stops them
    boss.post("/admin/trouble/reset-sign-ins")
    browser = app.test_client()
    login(browser, "dormant")
    browser.post("/login/new-password", data={"password": NEW_PASSWORD, "confirm": NEW_PASSWORD})
    assert browser.get("/admin/users").status_code != 200


# -- Unlocking --------------------------------------------------------------------------------------------------


def test_unlocking_an_account_asks_first(cfg, db):
    portal = _app(cfg, require_mfa="off")
    make_user(db, "boss")
    boss = portal.test_client()
    login(boss, "boss")
    until = "2099-01-01T00:00:00Z"
    db.execute("UPDATE users SET failed_logins = 5, locked_until = ?", (until,))
    url = f"/admin/users/{_id(db, 'boss')}/unlock"
    assert _asked(boss.post(url))
    assert db.execute("SELECT locked_until FROM users").fetchone()[0] == until
    boss.post(url, data={"confirm_password": PASSWORD})
    assert db.execute("SELECT locked_until FROM users").fetchone()[0] is None


# -- Who gets the alerts ----------------------------------------------------------------------------------------


@responses.activate
@pytest.mark.parametrize("how", ["disable", "demote", "delete", "shut out"])
def test_an_administrator_taken_off_the_alerts_hears(app, client, db, vault, cfg, channels, how):  # noqa: F811
    responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    make_user(db, "alex")
    make_user(db, "sam")
    db.execute("UPDATE users SET alert_email = username || '@msp.com'")
    portal_alerts.look(db, datetime.now(UTC))
    login(client, "alex")
    uid = _id(db, "sam")
    admin, analyst = (roles.by_key(db, permissions.UPGRADE_ROLE[r]).id for r in ("admin", "analyst"))
    path, form = {
        "disable": (f"/admin/users/{uid}", {"role": str(admin), "disabled": "1"}),
        "demote": (f"/admin/users/{uid}", {"role": str(analyst)}),
        "delete": (f"/admin/users/{uid}/delete", {}),
        "shut out": (f"/admin/trouble/account/{uid}/secure", {}),
    }[how]
    client.post(path, data=form)
    assert portal_alerts.recipients(db) == ["alex@msp.com"]  # it worked
    _pass(app, db, vault, cfg)
    assert "sam@msp.com" in _mailed(responses)


@responses.activate
def test_team_contacts_hear_when_an_administrator_replaces_them(app, db, vault, cfg, channels):  # noqa: F811
    """While no Administrator has an address the team contacts get the alerts. One connecting a Microsoft account
    becomes the only recipient."""
    responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    make_user(db, "alex")
    portal_alerts.look(db, datetime.now(UTC))
    assert portal_alerts.recipients(db) == ["ops@msp.com"]
    sso.link(db, _id(db, "alex"), sso.Identity(oid="o" * 8, tid="t" * 8, upn="jo@msp.com", name="M", email=""))
    audit(db, "alex", "microsoft_connected", detail="jo@msp.com")
    assert portal_alerts.recipients(db) == ["jo@msp.com"]
    _pass(app, db, vault, cfg)
    assert "ops@msp.com" in _mailed(responses)


@responses.activate
@pytest.mark.parametrize("changes", [{"format": "teams"}, {"secret": "x" * 40}], ids=lambda c: next(iter(c)))
def test_a_change_to_how_the_webhook_is_posted_to_is_said_first(client, db, channels, changes):  # noqa: F811
    responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    make_user(db, "alex")
    login(client, "alex")
    client.post("/admin/alerts", data=_alert_form(**changes))
    assert len(_calls(responses, HOOK)) == 1


@responses.activate
def test_a_webhook_for_critical_findings_only_still_gets_every_security_alert(app, db, vault, cfg, channels):  # noqa: F811
    """The lowest severity is about findings (alerts.at_least), so raising it holds nothing back here."""
    responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    make_user(db, "alex")
    portal_alerts.look(db, datetime.now(UTC))
    alerts.save_settings(db, {"alerts.min_severity": "critical"})
    audit(db, "alex", "api_token_created", detail="a medium one")
    _pass(app, db, vault, cfg)
    assert len(_calls(responses, HOOK)) == 1


# -- What else counts --------------------------------------------------------------------------------


@responses.activate
def test_many_small_alerts_dont_push_out_the_worst_one(app, db, vault, cfg, channels):  # noqa: F811
    responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    make_user(db, "alex")
    portal_alerts.look(db, datetime.now(UTC))
    audit(db, "alex", "locked_down", detail="only they can sign in")
    for i in range(120):
        audit(db, "alex", "api_token_created", detail=f"t{i}")
    _pass(app, db, vault, cfg)
    (post,) = _calls(responses, HOOK)
    assert "locked Office Sentry down" in json.dumps(json.loads(post.request.body))


def test_shutting_out_ends_or_lists_a_microsoft_account_connected_to_it(db):
    make_user(db, "boss")
    make_user(db, "alex")
    db.execute("UPDATE users SET entra_oid = 'x', entra_tid = 't', entra_upn = 'm@msp.com' WHERE username = 'alex'")
    audit(db, "alex", "microsoft_connected", detail="m@msp.com")
    account_review.secure(db, "boss", db.execute("SELECT * FROM users WHERE username = 'alex'").fetchone())
    linked = db.execute("SELECT entra_oid FROM users WHERE username = 'alex'").fetchone()[0]
    left = account_review.left_behind(db, "alex", account_review.since())
    assert linked is None or any("Microsoft" in x.kind + x.name for x in left)


def test_changing_a_password_asks_for_the_code_too(cfg, db, vault):
    portal = _app(cfg)
    make_user(db, "boss")
    boss = portal.test_client()
    enrol(boss, db, vault, "boss")
    form = {"current": PASSWORD, "password": NEW_PASSWORD, "confirm": NEW_PASSWORD}
    resp = boss.post("/account/password", data=form)
    assert _asked(resp) and 'name="confirm_code"' in resp.get_data(as_text=True)
    assert db.execute("SELECT 1 FROM audit_log WHERE action = 'password_changed'").fetchone() is None


def test_widening_a_group_someone_is_granted_asks_first(cfg, db, two_tenants):
    from officesentry import tenant_groups

    portal = _app(cfg, require_mfa="off")
    make_user(db, "boss")
    make_user(db, "sam", role="analyst")
    values, _ = tenant_groups.clean("North", "", "")
    group = tenant_groups.create(db, values, "boss")
    tenant_groups.set_user_groups(db, _id(db, "sam"), {group})
    boss, sam = portal.test_client(), portal.test_client()
    login(boss, "boss")
    login(sam, "sam")
    assert sam.get(f"/tenants/{two_tenants[1]}").status_code == 404
    boss.post(f"/admin/groups/{group}", data={"name": "North", "tenants": [str(two_tenants[1])]})
    assert sam.get(f"/tenants/{two_tenants[1]}").status_code == 404


def test_a_request_already_on_its_way_doesnt_sign_the_browser_out(cfg, db):
    """The page sent for just before the person confirmed answers after it, and mustn't put the old cookie back."""
    portal = _app(cfg, require_mfa="off")
    make_user(db, "boss")
    owner = portal.test_client()
    login(owner, "boss")
    owner.get("/account")  # its first page writes the form token
    late = _copy_cookie(portal, owner)
    assert "Set-Cookie" not in owner.get("/account").headers
    owner.post("/admin/users", data={**NEW, "confirm_password": PASSWORD})
    assert "Set-Cookie" not in late.get("/account").headers
    assert owner.get("/account").status_code == 200


def test_a_step_of_signing_in_needs_an_account_that_was_asked_for_it(app, db):
    """Just after every sign-in is reset nobody has a password or two-step sign-in, and only the Administrator who did
    it is asked to choose one."""
    uid = make_user(db, "alex")
    db.execute("UPDATE users SET password_hash = '!' WHERE id = ?", (uid,))
    for step, page in (("enroll", "/two-step/setup"), ("change", "/login/new-password")):
        browser = app.test_client()
        with browser.session_transaction() as s:
            marker = {"uid": uid, "sv": 0, "at": int(time.time()), "enroll": False, "change": False}
            marker["sv"] = db.execute("SELECT session_version FROM users WHERE id = ?", (uid,)).fetchone()[0]
            s["pending"] = marker | {step: True}
        assert browser.get(page).headers.get("Location", "").endswith("/login"), page


def test_a_group_with_a_scheduled_email_asks_before_covering_more(cfg, db, two_tenants):
    from officesentry import tenant_groups

    portal = _app(cfg, require_mfa="off")
    make_user(db, "boss")
    values, _ = tenant_groups.clean("North", "", "")
    group = tenant_groups.create(db, values, "boss")
    boss = portal.test_client()
    login(boss, "boss")
    form = {"name": "North", "tenants": [str(two_tenants[0])]}
    assert boss.post(f"/admin/groups/{group}", data=form).status_code == 302  # nobody gets anything through it
    db.execute("UPDATE sessions SET confirmed_at = NULL")
    db.execute(
        "INSERT INTO email_schedules (kind, group_id, frequency, hour, created_by, created_at)"
        " VALUES ('digest', ?, 'weekly', 8, 'boss', 'x')",
        (group,),
    )
    assert boss.post(f"/admin/groups/{group}", data=form).status_code == 302  # the same clients as before
    assert _asked(boss.post(f"/admin/groups/{group}", data={**form, "tenants": [str(t) for t in two_tenants]}))
    assert _asked(boss.post(f"/tenants/{two_tenants[1]}/groups", data={"groups": str(group)}))
    assert _asked(boss.post(f"/admin/groups/{group}/delete"))


# -- Who is told, between two passes ------------------------------------------------------------------------------

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def _reset(db):
    db.execute("DELETE FROM settings WHERE key = ?", (portal_alerts.STATE_KEY,))
    portal_alerts.look(db, NOW)


@responses.activate
def test_each_contact_dropped_is_told_even_after_another_was_removed(client, app, db, vault, cfg, channels):  # noqa: F811
    """Removing contact a tells both a and b about a. When b then drops off, before the next pass, b hears that too."""
    responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    boss = make_user(db, "boss")
    db.execute("DELETE FROM contacts")
    for a in ("a@msp.com", "b@msp.com"):
        db.execute("INSERT INTO contacts (email, created_at) VALUES (?, 'x')", (a,))
    _reset(db)
    assert set(portal_alerts.recipients(db)) == {"a@msp.com", "b@msp.com"}
    login(client, "boss")
    contact = db.execute("SELECT id FROM contacts WHERE email = 'a@msp.com'").fetchone()[0]
    client.post(f"/contacts/{contact}/delete")
    assert db.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 1
    db.execute("UPDATE users SET entra_upn = 'sam@msp.com' WHERE id = ?", (boss,))
    before = len(_calls(responses, SEND_MAIL))
    portal_alerts.look(db, NOW)
    portal_alerts.send_pending(app, db, vault, cfg, NOW)
    told = [a for c in _calls(responses, SEND_MAIL)[before:] for a in _to(c)]
    assert "b@msp.com" in told


@responses.activate
def test_someone_who_left_doesnt_get_a_later_alert(app, db, vault, cfg, channels):  # noqa: F811
    """With the kinds that say who left turned off, nothing goes out then. The next alert, days later, isn't theirs."""
    responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    make_user(db, "boss")
    sam = make_user(db, "sam")
    db.execute("UPDATE users SET alert_email = username || '@msp.com'")
    kinds = alerts.portal_kinds(alerts.settings(db)) - {"powers", "channels"}
    alerts.save_settings(db, {"alerts.portal": ",".join(sorted(kinds))})
    assert alerts.portal_kinds(alerts.settings(db)) == kinds
    _reset(db)
    db.execute("DELETE FROM users WHERE id = ?", (sam,))
    portal_alerts.look(db, NOW)
    portal_alerts.send_pending(app, db, vault, cfg, NOW)
    later = NOW + timedelta(days=9)
    audit(db, "boss", "api_turned_on")
    portal_alerts.look(db, later)
    portal_alerts.send_pending(app, db, vault, cfg, later)
    assert [_to(c) for c in _calls(responses, SEND_MAIL)] == [["boss@msp.com"]]


# -- Requests that aren't forms ------------------------------------------------------------------------------------


def test_only_a_post_changes_the_password(cfg, db, vault):
    make_user(db, "boss")
    boss = _app(cfg).test_client()
    enrol(boss, db, vault, "boss")
    db.execute("UPDATE sessions SET confirmed_at = '2020-01-01T00:00:00Z'")
    before = db.execute("SELECT password_hash FROM users").fetchone()[0]
    boss.open("/account/password", method="HEAD", data={"password": NEW["password"], "confirm": NEW["password"]})
    assert db.execute("SELECT password_hash FROM users").fetchone()[0] == before
