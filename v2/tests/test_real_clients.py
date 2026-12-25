"""Ready for real clients (real_clients.py): it ticks what's really so, asks about the rest, takes a tick away when it
stops being true, and never shows a key."""

from __future__ import annotations

import dataclasses
import json
import os
import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import (
    alerts,
    backup_copies,
    backups,
    cloud_backups,
    delivery,
    first_run,
    real_clients,
    system_health,
    tenant_keys,
)
from officesentry.db import audit, utcnow
from officesentry.web import public_demo
from tests.conftest import login, make_user
from tests.test_key_checklist import _cloud
from tests.test_system_health import channels, public_dns  # noqa: F401 (fixtures)

KEYS = ["keys", "elsewhere", "restore", "disk", "admin", "warnings", "watching"]
READY = "/health/ready"


@pytest.fixture(autouse=True)
def plain_disk(monkeypatch):
    """Whatever the computer running the tests has."""
    monkeypatch.setattr(real_clients, "disk_encrypted", lambda path: False)


def _line(db, cfg, key, now=None) -> real_clients.Line:
    return next(x for x in real_clients.lines(db, cfg, now) if x.item.key == key)


def _state(db, cfg, key, now=None) -> str:
    return _line(db, cfg, key, now).state


def _publish(db, now, **cloud):
    """What the worker says of cloud storage that has two weeks of copies, with ``cloud`` over it."""
    _cloud(db, recovery="age1y93htg4qnnsh45t5u5ktwyx7vu9a5qay2xcprl3wsf0wr2dmju2sfnyvn2")
    copies = [{"name": "officesentry-20261001-033000.db.gz", "made_at": now.strftime(system_health.ISO), "state": "ok"}]
    copies[0]["bytes"] = 9
    at = (now - timedelta(days=30)).strftime(system_health.ISO)
    told = {
        "for": cloud_backups.fingerprint(cloud_backups.destination(db)),
        "copies": copies,
        "check": {"ok": True, "protected": True, "at": at},
        "last": {"ok": True, "at": copies[0]["made_at"]},
        "test": None,
        "since": at,
        "wait_from": at,
        "ready": True,
        "reader": None,
        "recovery": "x",
    }
    found = {"copies": copies, "last": {"ok": True}, "signed": True, "signer": "S1", "cloud": told | cloud}
    backup_copies.store_setting(db, backup_copies.PUBLISHED, json.dumps(found))


# -- What Office Sentry sees for itself ----------------------------------------------------------------------------


def test_a_new_install_has_everything_left(db, cfg):
    make_user(db, "admin")
    assert [x.item.key for x in real_clients.lines(db, cfg)] == KEYS
    assert {x.state for x in real_clients.lines(db, cfg)} == {real_clients.OPEN}


def test_a_backup_on_the_same_server_is_not_one_somewhere_else(db, cfg):
    backups.record_status(cfg.data_dir, "local", True)
    assert system_health.check_backup(db, cfg, datetime.now(UTC)).status == "ok"
    assert _state(db, cfg, "elsewhere") == real_clients.OPEN


def test_an_offsite_copy_ticks_it_until_it_fails_or_stops(db, cfg):
    now = datetime.now(UTC)
    backups.record_status(cfg.data_dir, "offsite", True)
    assert _state(db, cfg, "elsewhere") == real_clients.DONE
    late = _line(db, cfg, "elsewhere", now + timedelta(days=3))
    assert late.state == real_clients.OPEN and "Nothing has gone to your off-site storage since" in late.item.seen.text
    backups.record_status(cfg.data_dir, "offsite", False, error="no room")
    failed = _line(db, cfg, "elsewhere")
    assert failed.state == real_clients.OPEN and failed.item.seen.blocks
    with pytest.raises(real_clients.AnswerError):  # nobody can say it's fine while it can be seen failing
        real_clients.answer(db, cfg, "elsewhere", real_clients.DONE, "admin")
    # Not set up at all isn't a failure.
    backups.record_status(cfg.data_dir, "offsite", True, off=True)
    assert not _line(db, cfg, "elsewhere").item.seen.blocks


def test_cloud_copies_and_their_weekly_test_tick_theirs(db, cfg):
    now = datetime.now(UTC)
    _publish(db, now)
    assert _state(db, cfg, "elsewhere") == real_clients.DONE and _state(db, cfg, "restore") == real_clients.OPEN
    at = (now - timedelta(days=2)).strftime(system_health.ISO)
    _publish(db, now, test={"ok": True, "at": at, "error": ""})
    assert _state(db, cfg, "restore") == real_clients.DONE
    assert _state(db, cfg, "restore", now + timedelta(days=10)) == real_clients.OPEN  # tests have stopped
    _publish(db, now, test={"ok": False, "at": at, "error": "damaged"})
    audit(db, "admin", "backup_restored")  # an older success doesn't hide a failing test
    assert _line(db, cfg, "restore").item.seen.blocks


def test_a_restore_counts_for_a_year(db, cfg):
    audit(db, "admin", "backup_restored", detail="The copy from 1 October")
    assert _state(db, cfg, "restore") == real_clients.DONE
    assert _state(db, cfg, "restore", datetime.now(UTC) + timedelta(days=366)) == real_clients.OPEN


def test_a_second_administrator_counts_once_they_have_signed_in(db, cfg):
    first, second = make_user(db, "admin"), make_user(db, "sam")
    db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (utcnow(), first))
    line = _line(db, cfg, "admin")
    assert line.state == real_clients.OPEN and line.item.seen.text == "sam has never signed in"
    db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (utcnow(), second))
    assert _state(db, cfg, "admin") == real_clients.DONE
    db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (second,))
    assert _state(db, cfg, "admin") == real_clients.OPEN


def test_warnings_need_somewhere_to_go(db, cfg, channels):  # noqa: F811
    assert _state(db, cfg, "warnings") == real_clients.DONE
    alerts.save_settings(db, {"alerts.enabled": "0"})
    assert _line(db, cfg, "warnings").item.seen.text == "They go to 1 team contact by email"
    delivery.record(
        db, kind="alert", email=None, subject="x", error="refused", transport=None, trigger="schedule", user=None
    )
    assert _state(db, cfg, "warnings") == real_clients.OPEN  # email is all there is, and it doesn't go
    alerts.save_settings(db, {"alerts.enabled": "1"})
    assert _state(db, cfg, "warnings") == real_clients.DONE
    alerts.save_settings(db, {"alerts.system": "0"})
    assert _line(db, cfg, "warnings").item.seen.text == "Turned off under Alerts"


def _device(root, name, uuid=None, slaves=()):
    device = root / "devices" / name
    (device / "slaves").mkdir(parents=True)
    if uuid:
        (device / "dm").mkdir()
        (device / "dm" / "uuid").write_text(uuid, encoding="utf-8")
    for s in slaves:
        (device / "slaves" / s.name).symlink_to(s)
    return device


@pytest.mark.skipif(not hasattr(os, "major"), reason="Linux's own list of disks")
def test_an_encrypted_disk_is_seen_only_when_all_of_it_is(tmp_path, monkeypatch):
    monkeypatch.undo()  # the real one
    number = os.stat(tmp_path).st_dev
    listed = tmp_path / "block"
    listed.mkdir()
    link = listed / f"{os.major(number)}:{os.minor(number)}"
    plain = _device(tmp_path, "sda")
    locked = _device(tmp_path, "dm-0", "CRYPT-LUKS2-0a1b-root", [plain])
    volume = _device(tmp_path, "dm-1", "LVM-abc", [locked])
    half = _device(tmp_path, "dm-2", "LVM-def", [locked, plain])
    part = plain / "sda1"
    part.mkdir()
    (part / "partition").write_text("1", encoding="utf-8")
    for device, encrypted in ((plain, False), (locked, True), (volume, True), (half, False), (part, False)):
        link.unlink(missing_ok=True)
        link.symlink_to(device)
        assert real_clients.disk_encrypted(tmp_path, listed) is encrypted, device.name
    link.unlink()
    assert real_clients.disk_encrypted(tmp_path, listed) is False


# -- Something watching the server -----------------------------------------------------------------------------------


def _ask(db, now, hours):
    for n in reversed(range(hours)):
        real_clients.note_asked(db, now - timedelta(hours=n))


def test_a_monitor_with_the_token_ticks_it_while_it_goes_on_asking(db, cfg):
    now = datetime.now(UTC)
    _ask(db, now, 2)
    assert _state(db, cfg, "watching", now) == real_clients.OPEN  # tried by hand, say
    _ask(db, now, 3)
    assert _state(db, cfg, "watching", now) == real_clients.DONE
    late = _line(db, cfg, "watching", now + timedelta(hours=5))
    assert late.state == real_clients.OPEN and "last asked on" in late.item.seen.text


def test_a_closed_portal_is_not_told_to_use_a_monitor_on_the_internet(db, cfg):
    said = {}
    for reach in ("internet", "private"):
        item = _line(db, dataclasses.replace(cfg, reach=reach), "watching").item
        said[reach] = item.how[0]
    assert "UptimeRobot" in said["internet"] and "UptimeRobot" not in said["private"]
    assert "in your own network" in said["private"]


def test_what_was_said_does_not_hide_a_monitor_that_stopped_later(db, cfg):
    now = datetime.now(UTC)
    real_clients.answer(db, cfg, "watching", real_clients.DONE, "admin")
    assert _state(db, cfg, "watching", now + timedelta(days=30)) == real_clients.DONE  # one with no token
    _ask(db, now + timedelta(days=1), 4)
    gone = _line(db, cfg, "watching", now + timedelta(days=3))
    assert gone.state == real_clients.OPEN and "last asked on" in gone.note


def _noted(db):
    row = db.execute("SELECT value FROM settings WHERE key = ?", (real_clients.ASKED,)).fetchone()
    return json.loads(row[0])["hours"] if row else []


def test_only_the_token_is_noted_and_once_an_hour(client, db, monkeypatch):
    writes = []
    monkeypatch.setattr(real_clients, "try_write", lambda conn, sql, params: writes.append(conn.execute(sql, params)))
    token = system_health.new_token(db)
    for wrong in ({}, {"Authorization": "Bearer osh_wrong"}, {"X-Token": token}):
        client.get(READY, headers=wrong)
    assert not writes and _noted(db) == []  # a stranger stores nothing
    for _ in range(5):
        client.get(READY, headers={"Authorization": f"Bearer {token}"})
    assert len(writes) in (1, 2)  # two when the hour turns meanwhile
    _ask(db, datetime.now(UTC) + timedelta(days=9), 40)
    assert len(_noted(db)) == 24


def test_an_administrator_looking_is_not_a_monitor(client, db):
    make_user(db, "admin")
    login(client, "admin")
    client.get(READY)
    assert _noted(db) == []


def test_a_note_that_cannot_be_made_never_fails_the_answer(client, db, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("no room")

    monkeypatch.setattr(real_clients, "try_write", broken)
    token = system_health.new_token(db)
    assert client.get(READY, headers={"Authorization": f"Bearer {token}"}).json["ok"] is False


# -- What a person says ---------------------------------------------------------------------------------------------


def test_new_keys_want_saving_again(db, cfg, monkeypatch):
    first = tenant_keys.TenantKeys([tenant_keys.new_key()])
    backup_copies.store_setting(db, tenant_keys.PUBLIC_SETTING, _public(first))
    real_clients.answer(db, cfg, "keys", real_clients.DONE, "admin")
    assert (_line(db, cfg, "keys").state, _line(db, cfg, "keys").by) == (real_clients.DONE, "admin")
    _publish(db, datetime.now(UTC))  # a recovery key, and one that signs
    line = _line(db, cfg, "keys")
    assert line.state == real_clients.OPEN and "The keys have changed since admin saved them" in line.note
    real_clients.answer(db, cfg, "keys", real_clients.DONE, "admin")
    db.execute("DELETE FROM backup_destinations")  # a key that's gone needs no saving
    assert _state(db, cfg, "keys") == real_clients.DONE
    backup_copies.store_setting(
        db, tenant_keys.PUBLIC_SETTING, _public(tenant_keys.TenantKeys([tenant_keys.new_key()]))
    )
    assert _state(db, cfg, "keys") == real_clients.OPEN


def _public(keys) -> str:
    import base64

    return base64.b64encode(keys.public).decode()


def test_rotating_the_keys_asks_again(db, cfg):
    real_clients.answer(db, cfg, "keys", real_clients.DONE, "admin")
    db.execute(
        "INSERT INTO audit_log (ts, username, action) VALUES (?, 'cli', 'keys_rotated')",
        ((datetime.now(UTC) + timedelta(seconds=5)).strftime(system_health.ISO),),
    )
    assert _state(db, cfg, "keys") == real_clients.OPEN


def test_what_can_be_seen_wins_over_what_was_said(db, cfg):
    real_clients.answer(db, cfg, "elsewhere", real_clients.DONE, "admin")
    assert _line(db, cfg, "elsewhere").by == "admin"
    backups.record_status(cfg.data_dir, "offsite", True)
    assert _line(db, cfg, "elsewhere").by == ""
    backups.record_status(cfg.data_dir, "offsite", False, error="refused")
    assert _state(db, cfg, "elsewhere") == real_clients.OPEN


def test_only_office_sentry_ticks_some(db, cfg):
    for key in ("admin", "warnings", "nothing"):
        with pytest.raises(real_clients.AnswerError):
            real_clients.answer(db, cfg, key, real_clients.DONE, "admin")
    real_clients.answer(db, cfg, "admin", real_clients.LEFT_OUT, "admin")
    assert _state(db, cfg, "admin") == real_clients.LEFT_OUT
    real_clients.answer(db, cfg, "admin", real_clients.OPEN, "admin")
    assert _state(db, cfg, "admin") == real_clients.OPEN
    said = [r[0] for r in db.execute("SELECT action FROM audit_log ORDER BY id")]
    assert said == ["real_clients_left_out", "real_clients_reopened"]


def test_after_a_restore_from_the_command_line_the_server_is_asked_about_again(db, cfg):
    for key in ("keys", "elsewhere", "disk", "watching"):  # what copied the old server's backups isn't on this one
        real_clients.answer(db, cfg, key, real_clients.DONE, "admin")
    _ask(db, datetime.now(UTC), 4)
    real_clients.after_restore(db)
    assert set(real_clients.answers(db)) == {"keys"} and _noted(db) == []


@pytest.mark.parametrize("bad", ["", "[]", "nonsense", '{"keys": 1, "disk": {"state": "done"}, "hours": [1, "x"]}'])
def test_a_damaged_answer_counts_as_none(db, cfg, bad):
    for key in (real_clients.ANSWERS, real_clients.ASKED):
        backup_copies.store_setting(db, key, bad)
    assert _state(db, cfg, "keys") == _state(db, cfg, "disk") == real_clients.OPEN


# -- The pages ------------------------------------------------------------------------------------------------------


@pytest.fixture
def collected(monkeypatch):
    monkeypatch.setattr(first_run, "pending", lambda conn: None)


def test_the_page_says_what_losing_the_server_would_lose(client, db, cfg):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/admin/real-clients").get_data(as_text=True)
    assert "If this server were lost today, you couldn&#39;t get everything back" in page.replace(
        "couldn't", "couldn&#39;t"
    )
    for key in ("keys", "elsewhere"):
        client.post("/admin/real-clients/answer", data={"item": key, "state": "done"})
    page = client.get("/admin/real-clients").get_data(as_text=True)
    assert "you could get back everything up to the newest copy" in page and "2 of 7 done" in page
    # Left out isn't done: the page doesn't call it safe.
    client.post("/admin/real-clients/answer", data={"item": "keys", "state": "left_out"})
    assert "The keys need saving somewhere else." in client.get("/admin/real-clients").get_data(as_text=True)
    # Backups doesn't say all is well while every copy is on the one server.
    resp = client.post("/admin/real-clients/answer", data={"item": "admin", "state": "done"}, follow_redirects=True)
    assert "A second person can get in: There&#39;s one Administrator" in resp.get_data(as_text=True)


def test_no_step_shares_an_id_with_the_rest_of_the_page(client, db, cfg):
    """The list of keyboard shortcuts, on every page, opens by its id."""
    make_user(db, "admin")
    login(client, "admin")
    ids = re.findall(r'\sid="([^"]+)"', client.get("/admin/real-clients").get_data(as_text=True))
    assert len(ids) == len(set(ids)) and "step-keys" in ids
    resp = client.post("/admin/real-clients/answer", data={"item": "keys", "state": "done"})
    assert resp.headers["Location"].endswith("#step-keys")


def test_no_key_is_on_the_page(client, db, cfg):
    make_user(db, "admin")
    login(client, "admin")
    _publish(db, datetime.now(UTC))
    page = client.get("/admin/real-clients").get_data(as_text=True)
    held = [cfg.secret_key, *cfg.encryption_keys, "age1y93", "S1&", system_health.new_token(db)]
    assert not [k for k in held if k in page]
    client.post("/admin/real-clients/answer", data={"item": "keys", "state": "done"})
    stored = db.execute("SELECT value FROM settings WHERE key = ?", (real_clients.ANSWERS,)).fetchone()[0]
    assert not [k for k in held if k in stored]


def test_the_reminder_is_for_administrators_until_nothing_is_left(app, client, db, cfg, two_tenants, collected):
    make_user(db, "admin")
    make_user(db, "ana", role="analyst", all_tenants=True)
    login(client, "admin")
    for path in ("/today", "/clients"):
        assert "of 7 safety steps left" in client.get(path).get_data(as_text=True), path
    for key in KEYS:
        real_clients.answer(db, cfg, key, real_clients.LEFT_OUT, "admin")
    assert "safety step" not in client.get("/today").get_data(as_text=True)
    real_clients.answer(db, cfg, "disk", real_clients.OPEN, "admin")
    assert "1 of 7 safety steps left" in client.get("/today").get_data(as_text=True)
    client = app.test_client()
    login(client, "ana")
    assert "safety step" not in client.get("/today").get_data(as_text=True)
    assert client.get("/admin/real-clients").status_code == 403
    assert client.post("/admin/real-clients/answer", data={"item": "disk", "state": "done"}).status_code == 403


def test_the_reminder_waits_for_the_setup_steps(client, db, cfg):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/today").get_data(as_text=True)
    assert "Get started" in page and "safety step" not in page and "/admin/real-clients" in page


def test_backups_says_when_every_copy_is_on_this_server(client, db, cfg):
    make_user(db, "admin")
    login(client, "admin")
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('worker_seen_at', ?)", (utcnow(),))
    copy = {
        "name": "officesentry-20261001-033000.db.gz",
        "made_at": utcnow(),
        "state": "ok",
        "bytes": 9,
        "release": "x",
    }
    copy |= {"clients": 1, "why": "scheduled"}
    told = {"copies": [copy], "last": {"ok": True, "at": utcnow()}, "signed": True}
    backup_copies.store_setting(db, backup_copies.PUBLISHED, json.dumps(told))
    assert "but every copy is on this server" in client.get("/admin/backups").get_data(as_text=True)
    real_clients.answer(db, cfg, "elsewhere", real_clients.DONE, "admin")
    page = client.get("/admin/backups").get_data(as_text=True)
    assert "every copy is on this server" not in page and "Your backups are working" in page


def test_the_public_demo_never_shows_it():
    assert "real_clients.index" not in public_demo.SETTINGS_PAGES
