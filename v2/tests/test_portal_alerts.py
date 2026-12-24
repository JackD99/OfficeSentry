"""Security alerts about Office Sentry itself: a new sign-in address, a new Administrator, alerts pointed elsewhere,
and the rest of alerts.PORTAL_ALERTS (portal_alerts.py)."""

from __future__ import annotations

import copy
import errno
import json
import sqlite3
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
import responses

from officesentry import (
    alerts,
    backup_copies,
    mailer,
    own_app,
    portal_alerts,
    retention,
    roles,
    schedule,
    system_health,
    tenant_keys,
    worker,
)
from officesentry.db import audit, transaction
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


# -- Whatever is in the database ------------------------------------------------------------------------------------


def _strange_entry(db, number=None, username="'boss'", action="'login'", detail="''", ts=None, ip="'203.0.113.9'"):
    db.execute(
        f"INSERT INTO audit_log (id, ts, username, action, detail, ip) VALUES (?, {ts or '?'}, {username}, {action},"
        f" {detail}, {ip})",
        (number, _iso(NOW)) if ts is None else (number,),
    )


def _state(db) -> dict:
    row = db.execute("SELECT value FROM settings WHERE key = ?", (portal_alerts.STATE_KEY,)).fetchone()
    return json.loads(row[0])


def _set_state(db, value, how="?") -> None:
    db.execute(f"UPDATE settings SET value = {how} WHERE key = ?", (value, portal_alerts.STATE_KEY))


def _both_are_told(db) -> list[str]:
    """A new Administrator and the API turned on are both said. Returns everything that was."""
    make_user(db, "mallory")
    audit(db, "mallory", "api_turned_on")
    said = [subject for _, subject in _look(db)]
    assert "mallory is now an Administrator" in said and "mallory turned the API on" in said, said
    return said


@pytest.mark.parametrize("number", [2**63 - 1, 40_000_000])
def test_a_number_office_sentry_never_gives_doesnt_hide_what_comes_after(db, alex, number):
    _strange_entry(db, number)
    said = _both_are_told(db)
    assert said.count("The activity log has entries with numbers Office Sentry never gives") == 1
    assert _look(db) == []
    audit(db, "alex", "share_links_turned_on")
    assert _look(db) == [("tokens", "alex turned links for auditors on")]
    db.execute("DELETE FROM audit_log WHERE id > 1000000")
    audit(db, "alex", "api_turned_on")
    assert _look(db) == [("tokens", "alex turned the API on")] and "far" not in _state(db)
    _strange_entry(db, number)  # again: it's told again
    assert [kind for kind, _ in _look(db)] == ["alerts"]


def test_it_is_said_when_there_are_too_many_such_numbers_to_read(db, cfg, alex, monkeypatch):
    monkeypatch.setattr(portal_alerts, "MAX_FAR", 3)
    for n in range(5):
        _strange_entry(db, 40_000_000 + n)
    assert [kind for kind, _ in _look(db)] == ["alerts"] and "nothing after them" in _state(db)["pending"][-1]["detail"]
    assert "too many entries" in portal_alerts.trouble(db) and _look(db) == []
    db.execute("DELETE FROM audit_log WHERE id > 1000000")
    _both_are_told(db)
    assert portal_alerts.trouble(db) == ""


@pytest.mark.parametrize("bad", ["x'fffe'", "CAST(x'fffe' AS TEXT)", "CAST(zeroblob(300000) AS TEXT)", "12"])
@pytest.mark.parametrize("column", ["username", "action", "detail", "ip", "ts"])
def test_an_entry_with_anything_in_it_stops_nothing(db, alex, column, bad):
    for action in ("'login'", "'user_updated'", "'access_refused'", "'assistants_client_allowed'"):
        _strange_entry(db, **{"action": action, column: bad})
    _both_are_told(db)
    assert portal_alerts.trouble(db) == ""


def test_a_count_that_isnt_a_number_or_a_time_long_ago_stops_nothing(db, alex):
    for detail in ("\u00b2 attempts", "9" * 5000, ""):
        _row(db, "access_refused", detail=detail)
    _row(db, "login")
    _row(db, "login", ip="203.0.113.9", at=datetime(1, 1, 2, tzinfo=UTC))
    _both_are_told(db)
    assert portal_alerts.trouble(db) == ""


def test_downloads_by_someone_whose_name_cant_be_read_are_noticed(db, alex):
    for _ in range(portal_alerts.DOWNLOADS_AT):
        _strange_entry(db, username="CAST(x'61ff' AS TEXT)", action="'report_downloaded'")
    assert _look(db) == [("downloads", "a\ufffd downloaded 40 files in 24 hours")]


def test_an_administrator_whose_name_cant_be_read_is_noticed_and_the_others_still_told(db, channels, alex):  # noqa: F811
    db.execute("UPDATE users SET alert_email = 'alex@msp.example' WHERE id = ?", (alex,))
    _look(db)
    uid = make_user(db, "mallory")
    db.execute("UPDATE users SET username = CAST(x'6dff' AS TEXT), alert_email = x'ff' WHERE id = ?", (uid,))
    assert _look(db) == [("powers", "m\ufffd is now an Administrator")]
    assert portal_alerts.recipients(db) == ["alex@msp.example"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("cursor", "x"),
        ("cursor", 2**70),
        ("cursor", None),
        ("holders", []),
        ("holders", {"x": "admin"}),
        ("admins", {"9" * 30: "sam"}),
        ("told", ["a@msp.example"]),
        ("also", [1]),
        ("refused", ["x"]),
        ("downloads", {"sam": 3}),
        ("pending", [1]),
        ("pending", {"a": 1}),
        ("pending", [{"severity": "high"}]),
        ("retry_at", 5),
    ],
)
def test_a_state_of_the_wrong_shape_is_said_and_stops_nothing(db, alex, key, value):
    _set_state(db, json.dumps(_state(db) | {key: value}))
    said = _both_are_told(db)
    assert any("so it started over" in s for s in said)
    assert _look(db) == [] and portal_alerts.trouble(db) == ""


@pytest.mark.parametrize("how", ["?", "x'ff'", "CAST(x'ff' AS TEXT)", "'[]'", "'" + "[" * 100_000 + "'"])
def test_a_state_that_cant_be_read_is_said_and_everyone_is_listed_again(db, alex, how):
    db.execute(
        "UPDATE settings SET value = " + how + " WHERE key = ?", ("",) * how.count("?") + ("portal_alerts.state",)
    )
    said = _both_are_told(db)
    assert any("so it started over" in s for s in said) and "alex is now an Administrator" in said


def test_what_the_worker_notices_meanwhile_doesnt_hide_a_damaged_state(db, cfg, alex):
    _set_state(db, "{")
    portal_alerts.tell(db, cfg, "backups", "high", "Cloud backups were turned on", "by alex", "one")
    assert any("so it started over" in s for s in _both_are_told(db))
    assert "Cloud backups were turned on" in str(_state(db)["pending"])


def _pass(app, db, vault, cfg, at=NOW) -> None:
    portal_alerts._job(schedule.TickContext(app, db, vault, cfg, at))


@responses.activate
def test_a_wait_that_would_never_end_is_ignored(app, db, vault, cfg, channels, alex):  # noqa: F811
    responses.post(HOOK, json={})
    responses.post(SEND_MAIL, status=202)
    _set_state(db, json.dumps(_state(db) | {"retry_at": "2999-01-01T00:00:00Z"}))
    _both_are_told(db)
    _pass(app, db, vault, cfg)
    assert _calls(responses, HOOK) and not _state(db).get("pending")


@pytest.mark.parametrize("name", ["_refusals", "_downloads", "_dropped", "_from_log"])
def test_a_part_that_fails_doesnt_stop_the_others_and_is_said_once(db, cfg, alex, monkeypatch, name):
    def fail(*_):
        raise RuntimeError("no")

    with monkeypatch.context() as patched:
        patched.setattr(portal_alerts, name, fail)
        make_user(db, "mallory")
        audit(db, "mallory", "api_turned_on")
        said = [subject for _, subject in _look(db)]
        assert "mallory is now an Administrator" in said
        assert "Some of Office Sentry's security alerts aren't working" in said
        assert ("mallory turned the API on" in said) == (name != "_from_log")
        assert _look(db) == []
        monkeypatch.setattr(worker, "is_alive", lambda *_: True)
        monkeypatch.setattr(worker, "last_seen", lambda _: datetime.now(UTC))
        found = system_health.check_worker(db, cfg, datetime.now(UTC))
        assert found.status == "warn" and "couldn't look at" in found.fix
    later = [subject for _, subject in _look(db)]
    assert ("mallory turned the API on" in later) == (name == "_from_log")  # nothing is lost
    assert portal_alerts.trouble(db) == ""


@responses.activate
def test_a_pass_that_fails_altogether_is_said_and_what_was_waiting_goes(
    app,
    db,
    vault,
    cfg,
    channels,  # noqa: F811
    alex,
    monkeypatch,
):
    responses.post(HOOK, json={})
    responses.post(SEND_MAIL, status=202)

    def fail(*_):
        raise RuntimeError("no")

    monkeypatch.setattr(portal_alerts, "look", fail)
    for _ in range(3):
        _pass(app, db, vault, cfg)
    assert len(_calls(responses, HOOK)) == 1
    assert "aren't working" in _calls(responses, HOOK)[0].request.body.decode()


@responses.activate
def test_email_that_fails_doesnt_stop_the_webhook(app, db, vault, cfg, channels, alex, monkeypatch):  # noqa: F811
    responses.post(HOOK, json={})
    monkeypatch.setattr(portal_alerts, "_email", lambda *_: 1 / 0)
    _both_are_told(db)
    _pass(app, db, vault, cfg)
    assert len(_calls(responses, HOOK)) == 1


@responses.activate
def test_a_subject_is_one_line(app, db, vault, cfg, channels, alex):  # noqa: F811
    responses.post(HOOK, json={})
    responses.post(SEND_MAIL, status=202)
    _row(db, "api_token_created", detail="night\r\nly")
    _look(db)
    _pass(app, db, vault, cfg)
    [mail] = _calls(responses, SEND_MAIL)
    assert json.loads(mail.request.body)["message"]["subject"] == "Security alert: alex made an API token: night ly"


def _a_minute(app, db, vault, cfg) -> list[str]:
    """What the worker's minute adds to what is waiting, when nothing can be sent."""
    make_user(db, "mallory")
    audit(db, "mallory", "api_turned_on")
    with patch.object(portal_alerts, "send", return_value=False):
        worker._housekeeping(app, db, vault, cfg)
    return [i["subject"] for i in _state(db)["pending"]]


def test_a_client_whose_name_cant_be_read_doesnt_stop_them(app, db, vault, cfg, alex, two_tenants):
    db.execute("UPDATE tenants SET name = CAST(x'ff' AS TEXT), consented_at = ?", (_iso(NOW),))
    with pytest.raises(sqlite3.OperationalError):
        db.execute("SELECT * FROM tenants").fetchall()
    said = _a_minute(app, db, vault, cfg)
    assert "mallory is now an Administrator" in said and "mallory turned the API on" in said


@pytest.mark.parametrize(
    "where", ["worker.expire_leases", "worker.schedule_tick", "store.queue_retries", "formatting.display_for"]
)
def test_an_earlier_step_of_the_minute_that_fails_doesnt_stop_them(app, db, vault, cfg, alex, monkeypatch, where):
    def fail(*_, **__):
        db.execute("BEGIN IMMEDIATE")
        raise RuntimeError("no")

    monkeypatch.setattr(f"officesentry.{where}", fail)
    said = _a_minute(app, db, vault, cfg)
    assert "mallory is now an Administrator" in said and "mallory turned the API on" in said


def test_a_job_that_fails_in_a_transaction_doesnt_stop_them(app, db, vault, cfg, alex, monkeypatch):
    def fail(ctx):
        ctx.conn.execute("BEGIN IMMEDIATE")
        raise RuntimeError("no")

    worker._load_modules()
    monkeypatch.setattr(schedule, "PERIODIC", {"first": fail, "portal_alerts": portal_alerts._job})
    assert "mallory is now an Administrator" in _a_minute(app, db, vault, cfg)


# -- The worker's own file -------------------------------------------------------------------------------------------


@pytest.fixture
def own(cfg, db, alex, tmp_path):
    """The worker's configuration, with a folder the portal (``cfg``) can't write to, and where things stand noted."""
    made = copy.copy(cfg)
    made.tenant_keys_file = tmp_path / "tenant-keys" / tenant_keys.FILE_NAME
    tenant_keys.write_file(made.tenant_keys_file, [tenant_keys.new_key()])
    assert portal_alerts.look(db, NOW, made) == []
    portal_alerts._publish(db, made)
    return made


def _waiting(db, own) -> list[str]:
    return [i["subject"] for i in portal_alerts._load(db, own).get("pending", [])]


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM settings WHERE key = 'portal_alerts.state'",
        "UPDATE settings SET value = x'ff' WHERE key = 'portal_alerts.state'",
        'UPDATE settings SET value = \'{"pending": [], "cursor": 999999, "holders": {}}\''
        " WHERE key = 'portal_alerts.state'",
        'UPDATE settings SET value = \'{"pending": [1], "told": 3, "broke": 5}\' WHERE key = \'portal_alerts.state\'',
    ],
)
def test_a_row_that_changed_or_went_loses_no_alert(db, own, change):
    assert (own.tenant_keys_file.parent / portal_alerts.OWN).exists() and "cursor" not in _state(db)
    portal_alerts.tell(db, own, "backups", "high", "Cloud backups were turned on", "by alex", "one")
    db.execute(change)
    make_user(db, "morgan")
    audit(db, "morgan", "api_turned_on")
    portal_alerts.look(db, NOW, own)
    db.execute(change)
    said = _waiting(db, own)
    assert said == ["Cloud backups were turned on", "morgan turned the API on", "morgan is now an Administrator"]
    portal_alerts._publish(db, own)
    assert set(_state(db)) == {"told"}  # and what the portal needs is put right


def test_what_was_kept_in_the_database_is_taken_over(db, cfg, alex, tmp_path):
    _row(db, "api_turned_on")
    _look(db)
    made = copy.copy(cfg)
    made.tenant_keys_file = tmp_path / "tenant-keys" / tenant_keys.FILE_NAME
    tenant_keys.write_file(made.tenant_keys_file, [tenant_keys.new_key()])
    _row(db, "share_links_turned_on")
    assert [i.subject for i in portal_alerts.look(db, NOW, made)] == ["alex turned links for auditors on"]
    assert _waiting(db, made) == ["alex turned the API on", "alex turned links for auditors on"]
    # And a whole state that comes with a restored backup isn't.
    _set_state(
        db, json.dumps({"cursor": 1, "pending": [asdict(portal_alerts.item("alerts", "high", "old", "x", "x"))]})
    )
    assert portal_alerts.look(db, NOW, made) == [] and "old" not in _waiting(db, made)


def test_the_portals_own_warnings_are_taken_in_and_cant_push_out_the_workers(db, own):
    portal_alerts.tell(db, own, "backups", "medium", "from the worker", "x", "one")
    for n in range(12):
        left = [asdict(portal_alerts.item("channels", "critical", f"{n}-{i}", "x", f"{n}-{i}")) for i in range(100)]
        _set_state(db, json.dumps({"pending": left, "warned": ["a@msp.example"]}))
        portal_alerts.look(db, NOW, own)
    said = _waiting(db, own)
    assert "from the worker" in said and "0-0" in said and len(said) <= portal_alerts.MAX_PENDING // 2


def _stop_page(db, own) -> str:
    items = [alerts.Item(**i) for i in portal_alerts._load(db, own)["pending"]]
    return portal_alerts.message("https://portal.example", items).link.removeprefix("https://portal.example")


@pytest.mark.parametrize("whole", [False, True])
def test_only_the_worker_says_what_the_button_opens(db, own, whole):
    left = portal_alerts.item("backups", "critical", "from the portal", "x", "left")
    left.data["stop"] = "/admin/backups/stop/" + "0" * 40
    _set_state(db, json.dumps({"pending": [asdict(left)]} | ({"cursor": 1} if whole else {})))
    if whole:  # taken over from the database, on the worker's first pass with a folder of its own
        (own.tenant_keys_file.parent / portal_alerts.OWN).unlink()
    portal_alerts.look(db, NOW, own)
    assert "from the portal" in _waiting(db, own) and _stop_page(db, own) == portal_alerts.HELP_PATH
    page = "/admin/backups/stop/" + "1" * 40
    portal_alerts.tell(db, own, "backups", "high", "from the worker", "x", "one", stop=page)
    _set_state(db, json.dumps({"pending": [asdict(left) | {"key": "later"}]}))
    portal_alerts.look(db, NOW, own)
    assert len(_waiting(db, own)) >= 3 and _stop_page(db, own) == page


@pytest.mark.parametrize("how", ["ROLLBACK, 'no'", "ABORT, 'no'", "FAIL, 'no'", "IGNORE"])
def test_a_database_that_refuses_what_the_alerts_write_changes_nothing(app, db, vault, own, monkeypatch, how):
    sent = []
    monkeypatch.setattr(portal_alerts, "send", lambda _a, _c, _v, _u, items, also=(): sent.extend(items) or True)
    left = asdict(portal_alerts.item("channels", "high", "from the portal", "x", "left"))
    _set_state(db, json.dumps(_state(db) | {"pending": [left]}))
    for what in ("INSERT", "UPDATE"):
        db.execute(
            f"CREATE TRIGGER refuse_{what} BEFORE {what} ON settings WHEN NEW.key = 'portal_alerts.state'"
            f" BEGIN SELECT RAISE({how}); END"
        )
    with transaction(db):
        portal_alerts.tell(db, own, "backups", "high", "from the worker", "x", "one")
        db.execute("UPDATE users SET disabled = 0")
    make_user(db, "morgan")
    audit(db, "morgan", "api_turned_on")
    for _ in range(3):
        _pass(app, db, vault, own)
    assert sorted(i.subject for i in sent) == [
        "from the portal",
        "from the worker",
        "morgan is now an Administrator",
        "morgan turned the API on",
    ]


def test_a_warning_left_while_the_worker_looks_isnt_lost(db, own):
    portal_alerts.look(db, NOW, own)
    left = asdict(portal_alerts.item("channels", "high", "from the portal", "x", "left"))
    _set_state(db, json.dumps(_state(db) | {"pending": [left]}))
    portal_alerts._publish(db, own)
    assert _state(db)["pending"] == [left]
    portal_alerts.look(db, NOW, own)
    portal_alerts._publish(db, own)
    assert "pending" not in _state(db) and _waiting(db, own) == ["from the portal"]


def _another_log(db, days: int, entries: int = 30) -> None:
    """The database of a restored backup, whose newest entry is ``days`` old."""
    db.execute("DELETE FROM audit_log")
    db.execute("DELETE FROM settings WHERE key = ?", (portal_alerts.STATE_KEY,))
    for n in range(entries, 0, -1):
        _row(db, "api_turned_on", at=NOW - timedelta(days=days, minutes=n))


@pytest.mark.parametrize("had", [0, 5, 100])
def test_after_a_restore_with_a_log_of_its_own_only_the_last_day_is_told(db, own, had):
    for _ in range(had):
        _row(db, "report_viewed")
    portal_alerts.look(db, NOW, own)
    _another_log(db, days=3)
    _row(db, "share_links_turned_on", at=NOW - timedelta(hours=2))
    said = [i.subject for i in portal_alerts.look(db, NOW, own)]
    assert said == [
        "The activity log on this server was replaced, or its last entry was changed",
        "alex turned links for auditors on",
        "alex is now an Administrator",
    ]
    assert portal_alerts.look(db, NOW, own) == []


def test_a_last_entry_that_isnt_the_one_read_is_said(db, own):
    _row(db, "report_viewed", at=NOW - timedelta(hours=1))
    portal_alerts.look(db, NOW, own)
    db.execute("DELETE FROM audit_log WHERE id = (SELECT MAX(id) FROM audit_log)")
    _row(db, "api_turned_on")
    said = [i.subject for i in portal_alerts.look(db, NOW, own)]
    assert "alex turned the API on" in said and any("its last entry was changed" in s for s in said)


def test_the_last_entry_deleted_for_its_age_is_nothing_to_say(db, own):
    _row(db, "login_failed")
    portal_alerts.look(db, NOW, own)
    db.execute("DELETE FROM audit_log")
    later = NOW + timedelta(days=90)
    assert portal_alerts.look(db, later, own) == []
    _row(db, "api_turned_on", at=later)
    assert [i.subject for i in portal_alerts.look(db, later, own)] == ["alex turned the API on"]


def test_the_workers_file_damaged_is_said(db, own):
    (own.tenant_keys_file.parent / portal_alerts.OWN).write_text("{", encoding="utf-8")
    said = [i.subject for i in portal_alerts.look(db, NOW, own)]
    assert "alex is now an Administrator" in said and any("so it started over" in s for s in said)


def _record(own):
    return own.tenant_keys_file.parent / portal_alerts.OWN


def test_a_record_that_cant_be_read_is_said_and_starts_over(app, db, vault, own, monkeypatch):
    sent = []
    monkeypatch.setattr(portal_alerts, "send", lambda _a, _c, _v, _u, items, also=(): sent.extend(items) or True)
    real, refuse = Path.read_bytes, [True]

    def read_bytes(self):
        if self.name == portal_alerts.OWN and refuse:
            refuse.pop()
            raise PermissionError(13, "Permission denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    for _ in range(3):
        _pass(app, db, vault, own)
    said = [i.subject for i in sent]
    assert len(said) == 2 and "so it started over" in said[0] and said[1] == "alex is now an Administrator"
    assert portal_alerts.trouble(db) == ""


@pytest.fixture
def full(own, monkeypatch):
    """The worker's record can't be written until ``full["disk"]`` is False. Yields that, and has every message."""
    now, real = {"disk": True, "sent": []}, portal_alerts.plainfile.replace

    def replace(path, *args, **kwargs):
        if now["disk"]:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(path, *args, **kwargs)

    def send(_app, _conn, _vault, _url, items, also=()):
        now["sent"].append([i.subject for i in items])
        return now.get("took", True)

    monkeypatch.setattr(portal_alerts.plainfile, "replace", replace)
    monkeypatch.setattr(portal_alerts, "send", send)
    monkeypatch.setattr(portal_alerts, "_held", {})
    return now


CANT = "The worker can't write down which security alerts it has sent"


def _minutes(app, db, vault, own, *minutes, tell=None, stop=""):
    for m in minutes:
        if tell:
            with transaction(db):
                portal_alerts.tell(
                    db, own, "backups", "critical", tell, "by alex", f"cloud:{m}", stop and stop + str(m)
                )
        _pass(app, db, vault, own, NOW + timedelta(minutes=m))


def test_alerts_go_out_once_while_the_record_cant_be_written(app, db, vault, own, full):
    before = _record(own).read_bytes()
    make_user(db, "morgan")
    left = asdict(portal_alerts.item("channels", "high", "from the portal", "x", "left"))
    _set_state(db, json.dumps(_state(db) | {"pending": [left]}))
    _minutes(app, db, vault, own, 0, 1, 2, 3, tell="Cloud backups were turned on")
    assert sorted(s for one in full["sent"] for s in one) == [
        "Cloud backups were turned on",
        CANT,
        "from the portal",
        "morgan is now an Administrator",
    ]
    assert "The worker can't write alerts-record.json" in portal_alerts.trouble(db)
    worker.beat(db)
    check = system_health.check_worker(db, own, datetime.now(UTC))
    assert (check.status, check.summary) == (system_health.WARN, "Security alerts aren't working")
    # It doesn't need the row, and keeps nothing there.
    make_user(db, "eve")
    portal_alerts.look(db, NOW, own)
    db.execute("DELETE FROM settings WHERE key = ?", (portal_alerts.STATE_KEY,))
    _minutes(app, db, vault, own, 4)
    assert full["sent"][-1] == ["eve is now an Administrator"]
    assert not {"cursor", "pending", "holders"} & set(_state(db)) and _record(own).read_bytes() == before
    # Once it can, a new one goes out at once, and nothing goes again.
    full["disk"] = False
    _minutes(app, db, vault, own, 5, tell="Cloud backups were turned on")
    assert full["sent"][-1] == ["Cloud backups were turned on"] and portal_alerts.trouble(db) == ""
    sent = len(full["sent"])
    _minutes(app, db, vault, own, 6, 7)
    assert len(full["sent"]) == sent and not portal_alerts._held


def test_a_worker_that_restarts_meanwhile_tells_it_once_more(app, db, vault, own, full):
    make_user(db, "morgan")
    _minutes(app, db, vault, own, 0, 1)
    portal_alerts._held.clear()
    _minutes(app, db, vault, own, 2, 3)
    assert [sorted(s) for s in full["sent"]] == [[CANT, "morgan is now an Administrator"]] * 2


def test_what_is_noticed_every_minute_doesnt_push_out_the_rest_when_nothing_can_be_sent(app, db, vault, own, full):
    full["took"] = False
    make_user(db, "morgan")
    page = "/admin/backups/stop/" + "0" * 37
    _minutes(app, db, vault, own, *range(100, 100 + portal_alerts.MAX_PENDING + 5), tell="Cloud backups on", stop=page)
    assert sorted(_waiting(db, own)) == ["Cloud backups on", CANT, "morgan is now an Administrator"]
    assert _stop_page(db, own) == page + str(100 + portal_alerts.MAX_PENDING + 4)  # the newest one's


def test_a_disk_that_fills_up_now_and_then_is_said_once_a_day(app, db, vault, own, full):
    for m in range(6):
        full["disk"] = m % 2 == 0
        _minutes(app, db, vault, own, m)
    assert full["sent"] == [[CANT]]


def test_a_transaction_that_cant_be_saved_isnt_left_open(db):
    db.execute("CREATE TABLE a (id INTEGER PRIMARY KEY, b INTEGER REFERENCES a (id) DEFERRABLE INITIALLY DEFERRED)")
    with pytest.raises(sqlite3.IntegrityError), transaction(db):  # refused at its COMMIT, as on a full disk
        db.execute("INSERT INTO a (b) VALUES (5)")
    assert not db.in_transaction and db.execute("SELECT COUNT(*) FROM a").fetchone()[0] == 0


def test_what_was_found_about_our_app_goes_once_when_it_cant_be_marked(app, db, vault, own, full, monkeypatch):
    full["disk"] = False
    told = own_app.Told("critical", "Someone signed in as us", "in Contoso", "own_app:1:1")
    monkeypatch.setattr(own_app, "to_tell", lambda *_: ([told], [1]))
    monkeypatch.setattr(own_app, "told", lambda *_: 1 / 0)
    _minutes(app, db, vault, own, 0, 1, 2)
    assert full["sent"] == [["Someone signed in as us"]] and portal_alerts.trouble(db) == ""


@responses.activate
def test_an_email_that_went_counts_whatever_the_database_says(app, db, vault, cfg, channels, alex):  # noqa: F811
    db.execute("DELETE FROM settings WHERE key LIKE 'alerts.%'")
    responses.post(SEND_MAIL, status=202)
    for table in ("email_deliveries", "audit_log"):
        db.execute(f"CREATE TRIGGER no_{table} BEFORE INSERT ON {table} BEGIN SELECT RAISE(ABORT, 'no'); END")
    portal_alerts.tell(db, cfg, "backups", "high", "Cloud backups were turned on", "x", "one")
    for m in (0, 20, 40):
        _pass(app, db, vault, cfg, NOW + timedelta(minutes=m))
    assert len(_calls(responses, SEND_MAIL)) == 1


def test_the_worker_doesnt_go_back_to_the_database_when_its_folder_cant_be_written(db, own, monkeypatch):
    portal_alerts.tell(db, own, "backups", "high", "from the worker", "x", "one")
    monkeypatch.setattr(backup_copies.os, "access", lambda *_: False)
    assert portal_alerts._own(own) == _record(own) and _waiting(db, own) == ["from the worker"]


def test_the_worker_goes_by_its_own_record_of_whom_it_told(db, own, alex):
    db.execute("UPDATE users SET alert_email = 'alex@msp.example' WHERE id = ?", (alex,))
    portal_alerts.look(db, NOW, own)
    db.execute("UPDATE users SET alert_email = 'new@msp.example' WHERE id = ?", (alex,))
    _set_state(db, json.dumps({"warned": ["alex@msp.example"]}))
    said = [i.subject for i in portal_alerts.look(db, NOW, own)]
    assert said == ["alex's security alerts no longer go to alex@msp.example"]
    assert portal_alerts._load(db, own)["also"] == ["alex@msp.example"]


def test_system_status_shows_what_isnt_working_to_the_portal(db, own, monkeypatch):
    monkeypatch.setattr(portal_alerts, "_refusals", lambda *_: 1 / 0)
    portal_alerts.look(db, NOW, own)
    portal_alerts._publish(db, own)
    assert "refused pages" in portal_alerts.trouble(db)


@responses.activate
def test_an_address_the_mail_service_refuses_doesnt_keep_it_from_the_others(app, db, vault, cfg, channels, alex):  # noqa: F811
    db.execute("UPDATE users SET alert_email = 'alex@msp.example' WHERE id = ?", (alex,))
    db.execute("UPDATE users SET alert_email = 'no@msp.example' WHERE id = ?", (make_user(db, "sam"),))
    _start_over(db)

    def answer(request):
        to = [r["emailAddress"]["address"] for r in json.loads(request.body)["message"]["toRecipients"]]
        return (400, {}, "{}") if "no@msp.example" in to else (202, {}, "")

    responses.add_callback(responses.POST, SEND_MAIL, callback=answer)
    responses.post(HOOK, status=500)
    _row(db, "api_turned_on")
    _look(db)
    assert portal_alerts.send_pending(app, db, vault, cfg, NOW) is True
    assert [_to(c) for c in _calls(responses, SEND_MAIL)][-2:] == [["alex@msp.example"], ["no@msp.example"]]
    kept = db.execute("SELECT recipients, status, error FROM email_deliveries ORDER BY id").fetchall()
    assert [(r["recipients"], r["status"], bool(r["error"])) for r in kept] == [
        ("no@msp.example", "failed", True),
        ("alex@msp.example", "sent", False),
    ]
    said = db.execute("SELECT detail FROM audit_log WHERE action = 'alert_sent' AND detail LIKE '%email%'").fetchone()
    assert said[0].endswith("but 1 of 2 addresses didn't get it")


def test_a_part_of_the_state_nobody_knows_is_left_out(db, alex):
    _set_state(db, json.dumps(_state(db))[:-1] + ', "other": ' + "[" * 600 + "]" * 600 + "}")
    said = _both_are_told(db)
    assert not any("started over" in s for s in said) and "other" not in _state(db)


@pytest.mark.parametrize("address", ["a@b.example\n", "a\x07@b.example", "a@b", ""])
def test_an_address_nothing_could_send_to_isnt_one(address):
    assert not mailer.valid_email(address)
