"""Security alerts about Office Sentry itself: a new sign-in address, a new Administrator, alerts pointed elsewhere,
and the rest of alerts.PORTAL_ALERTS (portal_alerts.py)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import responses

from officesentry import alerts, mailer, portal_alerts, retention, roles, worker
from officesentry.db import audit
from tests.conftest import PASSWORD, login, make_user
from tests.test_system_health import HOOK, SEND_MAIL, channels, public_dns  # noqa: F401

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def _iso(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(db, action, username="alex", detail="", ip="198.51.100.1", at=NOW, tenant_id=None) -> int:
    return db.execute(
        "INSERT INTO audit_log (ts, username, action, tenant_id, detail, ip) VALUES (?, ?, ?, ?, ?, ?)",
        (_iso(at), username, action, tenant_id, detail, ip),
    ).lastrowid


def _look(db, at=NOW) -> list[tuple[str, str]]:
    return [(i.data["kind"], i.subject) for i in portal_alerts.look(db, at)]


def _start_over(db) -> None:
    """Things as they stand now are what the next pass compares with, and nothing is waiting."""
    db.execute("DELETE FROM settings WHERE key = ?", (portal_alerts.STATE_KEY,))
    assert portal_alerts.look(db, NOW) == []


@pytest.fixture
def alex(db):
    """An Administrator, with where things stand noted."""
    uid = make_user(db, "alex")
    assert portal_alerts.look(db, NOW) == []
    return uid


def _to(call) -> list[str]:
    return [r["emailAddress"]["address"] for r in json.loads(call.request.body)["message"]["toRecipients"]]


def _calls(rsps, url) -> list:
    return [c for c in rsps.calls if c.request.url == url]


# -- Noticing ----------------------------------------------------------------------------------------------------


def test_an_upgrade_doesnt_alert_on_what_happened_before_it(db):
    make_user(db, "alex")
    _row(db, "login")
    _row(db, "login", ip="203.0.113.7")
    _row(db, "user_two_step_reset", detail="sam")
    assert _look(db) == []
    assert _look(db) == []


def test_a_sign_in_from_a_new_address_is_alerted_once(db, alex):
    _row(db, "login")
    assert _look(db) == []  # their first of all: every address is new
    _row(db, "login")
    assert _look(db) == []
    _row(db, "login", ip="203.0.113.7")
    assert _look(db) == [("new_address", "alex signed in from 203.0.113.7")]
    _row(db, "login", ip="203.0.113.7")
    assert _look(db) == []


def test_an_address_not_used_for_90_days_is_new_again(db, alex):
    _row(db, "login", at=NOW - timedelta(days=100))
    _row(db, "login", ip="198.51.100.2", at=NOW - timedelta(days=5))
    _look(db)
    _row(db, "login")
    assert _look(db) == [("new_address", "alex signed in from 198.51.100.1")]


def test_an_ipv6_device_changing_its_own_half_isnt_new(db, alex):
    _row(db, "login", ip="2001:db8:1:2::10")
    _row(db, "login", ip="2001:db8:1:2:aaaa::99")
    assert _look(db) == []
    _row(db, "login", ip="2001:db8:1:3::10")
    assert _look(db) == [("new_address", "alex signed in from 2001:db8:1:3::10")]


def test_a_clients_person_moving_about_isnt_alerted(db, alex, two_tenants):
    make_user(db, "pat", role="client", tenants=(two_tenants[0],))
    _row(db, "login", "pat")
    _row(db, "login", "pat", ip="203.0.113.7")
    assert _look(db) == []


def test_a_new_administrator_is_noticed_however_they_became_one(db, alex):
    sam = make_user(db, "sam", role="analyst")
    assert _look(db) == []
    # Through the portal: the activity log says who.
    make_user(db, "mallory")
    audit(db, "alex", "user_created", detail="mallory (Administrator)")
    (one,) = portal_alerts.look(db, NOW)
    assert (one.subject, one.severity) == ("mallory is now an Administrator", "critical")
    assert one.detail.startswith("by alex")
    # Straight in the database, with nothing in the log.
    db.execute("UPDATE users SET role = 'admin', role_id = NULL WHERE id = ?", (sam,))
    (two,) = portal_alerts.look(db, NOW)
    assert two.subject == "sam is now an Administrator" and "doesn't say who" in two.detail
    # Disabled and enabled again counts: someone brought a dormant Administrator back.
    db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (sam,))
    assert _look(db) == [("powers", "sam's account was disabled")]
    db.execute("UPDATE users SET disabled = 0 WHERE id = ?", (sam,))
    assert _look(db) == [("powers", "sam is now an Administrator")]


def test_powers_given_without_the_administrator_role_are_noticed(db, alex):
    sam = make_user(db, "sam", role="analyst", all_tenants=True)
    _look(db)
    db.execute(
        "INSERT INTO user_access (user_id, capability, allow, created_at) VALUES (?, 'settings.manage', 1, '')", (sam,)
    )
    audit(db, "alex", "user_access_changed", detail="sam: +settings.manage")
    assert _look(db) == [("powers", "sam can now change settings")]
    assert roles.access_for(db, db.execute("SELECT * FROM users WHERE id = ?", (sam,)).fetchone()).is_admin is False


def test_weaker_sign_in_and_api_access(db, alex):
    _row(db, "user_two_step_reset", detail="sam")
    _row(db, "two_step_disabled")
    _row(db, "recovery_code_used")
    _row(db, "api_turned_on", "cli", ip=None)
    _row(db, "api_token_created", detail="backup script, expires 2027-01-01")
    assert _look(db) == [
        ("sign_in", "alex reset two-step sign-in for sam"),
        ("sign_in", "alex turned off their two-step sign-in"),
        ("sign_in", "alex signed in with a recovery code"),
        ("tokens", "Someone turned the API on"),
        ("tokens", "alex made an API token: backup script, expires 2027-01-01"),
    ]


def test_many_refused_pages_alert_once_an_hour(db, alex):
    row = _row(db, "access_refused", "sam", "24 attempts, last GET /tenants/2")
    assert _look(db) == []
    db.execute("UPDATE audit_log SET detail = '25 attempts, last GET /tenants/3' WHERE id = ?", (row,))
    assert _look(db) == [("refused", "sam was refused 25 pages within an hour")]
    db.execute("UPDATE audit_log SET detail = '90 attempts, last GET /tenants/9' WHERE id = ?", (row,))
    assert _look(db) == []


def test_downloads_are_compared_with_the_persons_own_busiest_day(db, alex, two_tenants):
    for _ in range(39):
        _row(db, "report_downloaded", "sam", tenant_id=two_tenants[0])
    assert _look(db) == []
    _row(db, "rollup_downloaded", "sam", tenant_id=two_tenants[1])
    assert _look(db) == [("downloads", "sam downloaded 40 files in 24 hours across 2 clients")]
    _row(db, "report_downloaded", "sam", tenant_id=two_tenants[0])
    assert _look(db) == []  # once a day
    # Someone who did 20 on a day last month needs three times that.
    for _ in range(20):
        _row(db, "report_downloaded", "kim", at=NOW - timedelta(days=30))
    for _ in range(59):
        _row(db, "report_downloaded", "kim")
    assert _look(db) == []
    _row(db, "report_downloaded", "kim")
    assert _look(db) == [("downloads", "kim downloaded 60 files in 24 hours")]


def test_an_unticked_kind_isnt_sent(db, alex):
    alerts.save_settings(db, {"alerts.portal": "tokens"})
    _row(db, "user_two_step_reset", detail="sam")
    _row(db, "api_turned_on")
    make_user(db, "mallory")
    assert _look(db) == [("tokens", "alex turned the API on")]


def test_retention_counts_only_when_something_is_kept_for_less_time():
    old = retention.Policy(keep_daily=30, keep_monthly=12)
    assert retention.shortened(old, retention.Policy(keep_daily=60, keep_monthly=None)) == []
    assert len(retention.shortened(old, retention.Policy(keep_daily=7, keep_monthly=None, issued_days=400))) == 2


# -- Sending -----------------------------------------------------------------------------------------------------


@responses.activate
def test_one_message_a_pass_to_every_administrator_and_the_webhook(app, db, vault, cfg, channels, alex):  # noqa: F811
    responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    make_user(db, "sam")
    db.execute("UPDATE users SET alert_email = 'alex@msp.com' WHERE username = 'alex'")
    db.execute("UPDATE users SET entra_upn = 'sam@msp.com' WHERE username = 'sam'")
    _start_over(db)
    _row(db, "user_two_step_reset", detail="sam")
    _row(db, "api_turned_on")
    portal_alerts.look(db, NOW)
    assert portal_alerts.send_pending(app, db, vault, cfg, NOW) is True
    (mail,), (post,) = _calls(responses, SEND_MAIL), _calls(responses, HOOK)
    assert _to(mail) == ["alex@msp.com", "sam@msp.com"]
    html = json.loads(mail.request.body)["message"]["body"]["content"]
    assert "alex reset two-step sign-in for sam" in html and "alex turned the API on" in html
    body = json.loads(post.request.body)
    assert body["event"] == "security.portal" and body["alerts_total"] == 2 and body["severity"] == "high"
    assert portal_alerts.send_pending(app, db, vault, cfg, NOW) is None  # nothing left


@responses.activate
def test_what_no_channel_took_is_tried_again(app, db, vault, cfg, channels, alex):  # noqa: F811
    refused = responses.post(SEND_MAIL, status=403)
    down = responses.post(HOOK, status=500)
    _row(db, "api_turned_on")
    portal_alerts.look(db, NOW)
    assert portal_alerts.send_pending(app, db, vault, cfg, NOW) is False
    assert portal_alerts.send_pending(app, db, vault, cfg, NOW + timedelta(minutes=1)) is None
    assert (refused.call_count, down.call_count) == (1, 1)
    responses.replace(responses.POST, HOOK, json={})
    assert portal_alerts.send_pending(app, db, vault, cfg, NOW + timedelta(minutes=16)) is True
    assert portal_alerts.send_pending(app, db, vault, cfg, NOW + timedelta(minutes=17)) is None


def test_the_team_contacts_get_them_until_an_administrator_has_an_address(db, channels, alex):  # noqa: F811
    team = [r["email"] for r in db.execute("SELECT email FROM contacts WHERE tenant_id IS NULL ORDER BY name, email")]
    assert team and portal_alerts.recipients(db) == team
    db.execute("UPDATE users SET alert_email = 'alex@msp.com'")
    assert portal_alerts.recipients(db) == ["alex@msp.com"]
    db.execute("UPDATE users SET disabled = 1")
    assert portal_alerts.recipients(db) == team


def test_the_worker_runs_it():
    assert "officesentry.portal_alerts" in worker.JOB_MODULES


# -- Changing where alerts go --------------------------------------------------------------------------------------


def _alert_form(**changes) -> dict:
    return {
        "enabled": "1",
        "format": "generic",
        "min_severity": "high",
        "portal": list(alerts.PORTAL_ALERTS),
        **changes,
    }


@responses.activate
@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"url": "https://hooks.example.com/mine"}, "alex changed the webhook alerts are posted to"),
        ({"enabled": "0"}, "alex turned off alerts to the webhook"),
        ({"portal": ["tokens"]}, "alex turned off security alerts for: "),
    ],
)
def test_changing_the_alerts_is_said_through_the_old_webhook(client, db, channels, alex, changes, said):  # noqa: F811
    responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    login(client, "alex")
    client.post("/admin/alerts", data=_alert_form())
    assert not _calls(responses, HOOK)  # nothing about where they go changed
    client.post("/admin/alerts", data=_alert_form(**changes))
    (post,) = _calls(responses, HOOK)
    assert json.loads(post.request.body)["title"].startswith(said)
    assert len(_calls(responses, SEND_MAIL)) == 1


@responses.activate
def test_changing_the_mail_settings_is_said_the_old_way(client, db, channels, alex):  # noqa: F811
    sent = responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    login(client, "alex")
    form = {
        "mail_transport": "smtp",
        "smtp_host": "mail.example.com",
        "smtp_port": "587",
        "smtp_security": "starttls",
        "smtp_from": "x@example.com",
    }
    client.post("/admin/email", data=form)
    assert sent.call_count == 1 and mailer.mail_settings(db)["mail_transport"] == "smtp"


@responses.activate
def test_a_warning_the_old_way_refused_goes_the_new_way(app, client, db, vault, cfg, channels, alex):  # noqa: F811
    responses.post(SEND_MAIL, status=403)
    responses.post(HOOK, status=410)
    new = responses.post("https://hooks.example.com/new", json={})
    login(client, "alex")
    client.post("/admin/alerts", data=_alert_form(url="https://hooks.example.com/new"))
    assert new.call_count == 0
    now = datetime.now(UTC)
    portal_alerts.look(db, now)
    assert portal_alerts.send_pending(app, db, vault, cfg, now) is True
    assert new.call_count == 1


@responses.activate
def test_an_administrators_own_address(client, db, channels, alex):  # noqa: F811
    sent = responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    db.execute("UPDATE users SET alert_email = 'old@msp.com' WHERE id = ?", (alex,))
    _start_over(db)
    login(client, "alex")
    assert b"old@msp.com" in client.get("/account").data

    def address():
        return db.execute("SELECT alert_email FROM users WHERE id = ?", (alex,)).fetchone()[0]

    client.post("/admin/alerts/address", data={"address": "not an address", "password": PASSWORD})
    assert address() == "old@msp.com" and sent.call_count == 0
    client.post("/admin/alerts/address", data={"address": "new@msp.com", "password": PASSWORD})
    assert address() == "new@msp.com" and sent.call_count == 1
    assert _to(_calls(responses, SEND_MAIL)[0]) == ["old@msp.com"]
    assert _look(db) == []  # they have just heard, so the next pass doesn't say it again


def test_only_an_administrator_has_an_address(client, db):
    make_user(db, "sam", role="analyst", all_tenants=True)
    login(client, "sam")
    assert client.post("/admin/alerts/address", data={"address": "a@b.co", "password": PASSWORD}).status_code == 403
    assert b"security-alerts" not in client.get("/account").data


def test_the_alerts_page_says_who_gets_them(client, db, alex):
    login(client, "alex")
    assert b"nobody yet" in client.get("/admin/alerts").data
    make_user(db, "sam")
    db.execute("UPDATE users SET alert_email = 'alex@msp.com' WHERE id = ?", (alex,))
    page = client.get("/admin/alerts").get_data(as_text=True)
    assert "alex@msp.com" in page and "No address yet for sam" in page


# -- Who is no longer told ------------------------------------------------------------------------------------------


def test_who_took_an_administrator_away_and_how_is_said(db, alex):
    sam, jo, kim = (make_user(db, name) for name in ("sam", "jo", "kim"))
    _start_over(db)
    db.execute("UPDATE users SET role = 'analyst', role_id = NULL WHERE id = ?", (sam,))
    _row(db, "user_updated", detail="sam: role=Analyst (changed)")
    db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (jo,))
    db.execute("DELETE FROM users WHERE id = ?", (kim,))
    found = {i.subject: i.detail for i in portal_alerts.look(db, NOW)}
    assert set(found) == {"sam is no longer an Administrator", "jo's account was disabled", "kim's account was deleted"}
    assert found["sam is no longer an Administrator"] == "by alex, from 198.51.100.1"
    assert _look(db) == []


@responses.activate
def test_someone_disabled_a_moment_ago_still_hears_what_comes_next(client, app, db, vault, cfg, channels, alex):  # noqa: F811
    """Alex changes their own address (sam is told, as every Administrator is) and then disables sam, all before the
    worker's next pass: sam is still told, once, and not again after that."""
    responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    make_user(db, "sam")
    db.execute("UPDATE users SET alert_email = username || '@msp.com'")
    _start_over(db)
    login(client, "alex")
    client.post("/admin/alerts/address", data={"address": "new@msp.com"})
    db.execute("UPDATE users SET disabled = 1 WHERE username = 'sam'")
    client.post("/admin/alerts", data=_alert_form(url="https://hooks.example.com/mine"))
    assert "sam@msp.com" in _to(_calls(responses, SEND_MAIL)[-1])
    portal_alerts.look(db, NOW)
    portal_alerts.send_pending(app, db, vault, cfg, NOW)
    assert "sam@msp.com" in _to(_calls(responses, SEND_MAIL)[-1])
    _row(db, "api_turned_on")
    portal_alerts.look(db, NOW)
    portal_alerts.send_pending(app, db, vault, cfg, NOW)
    assert _to(_calls(responses, SEND_MAIL)[-1]) == ["new@msp.com"]


def test_a_clients_person_changing_their_password_isnt_alerted(db, alex, two_tenants):
    make_user(db, "pat", role="client", tenants=(two_tenants[0],))
    _look(db)
    _row(db, "password_changed", "pat")
    _row(db, "password_changed", "alex", detail="replaced the password an admin set")
    assert _look(db) == []
    _row(db, "password_changed", "alex")
    assert _look(db) == [("sign_in", "alex changed their password")]


def test_letting_assistants_read_clients_is_one_alert_however_many(db, alex, two_tenants):
    for name in ("Alpha", "Bravo"):
        _row(db, "assistants_client_allowed", detail=name, tenant_id=two_tenants[0])
    _row(db, "assistants_client_left_out", detail="Charlie")
    assert _look(db) == [("tokens", "alex let AI assistants read 2 clients")]
    _row(db, "assistants_client_allowed", detail="Charlie")
    _row(db, "assistants_new_clients_allowed")
    assert _look(db) == [
        ("tokens", "alex let AI assistants read clients added from now on"),
        ("tokens", "alex let AI assistants read Charlie"),
    ]
