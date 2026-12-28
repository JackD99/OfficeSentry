"""The first quarter of an hour of a new install: the address in ``.env``, the link that creates the first admin, and
what a client's page shows until its first collection is in. DNS and the portal's own address are answered at the
socket and HTTP level."""

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
import requests
import responses

from officesentry import address_check, first_run, lifecycle, outbound, store, tenant_health, worker
from officesentry.config import load_config
from officesentry.db import utcnow
from officesentry.exchange import ACCESS_HELP
from officesentry.web import create_app
from tests.conftest import login, make_user

V2 = Path(__file__).resolve().parents[1]
ADDRESS = "https://sentry.northwind-it.co.uk"


@pytest.fixture
def env(monkeypatch, tmp_path):
    for name in ("BASE_URL", "DOMAIN", "TIMEZONE", "INSECURE_COOKIES"):
        monkeypatch.delenv(f"OFFICESENTRY_{name}", raising=False)
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(tmp_path / "data"))
    return lambda **values: [monkeypatch.setenv(f"OFFICESENTRY_{k}", v) for k, v in values.items()]


# -- The address -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "address"),
    [
        ({}, "http://localhost:8000"),
        ({"DOMAIN": "sentry.northwind-it.co.uk"}, ADDRESS),
        ({"DOMAIN": "https://sentry.northwind-it.co.uk/"}, ADDRESS),
        ({"DOMAIN": "localhost"}, "http://localhost:8000"),
        (
            {"DOMAIN": "a.example.net, b.example.net"},
            "http://localhost:8000",
        ),  # Caddy takes a list; it isn't one address
        ({"DOMAIN": "sentry.northwind-it.co.uk", "BASE_URL": ""}, ADDRESS),
        ({"DOMAIN": "other.example.net", "BASE_URL": ADDRESS + "/"}, ADDRESS),  # an install from before 2.10.0
        ({"BASE_URL": "sentry.northwind-it.co.uk"}, ADDRESS),
        ({"BASE_URL": "http://localhost:8000"}, "http://localhost:8000"),
    ],
)
def test_the_domain_is_typed_once(env, settings, address):
    env(**settings)
    assert load_config().base_url == address


def test_the_example_settings_need_only_the_two_at_the_top():
    lines = (V2 / ".env.example").read_text(encoding="utf-8").splitlines()
    settings = [line for line in lines if re.match(r"[A-Z]", line)]
    assert [s.split("=")[0] for s in settings[:3]] == [
        "OFFICESENTRY_DOMAIN",
        "OFFICESENTRY_TIMEZONE",
        "COMPOSE_PROFILES",
    ]
    assert "COMPOSE_PROFILES=https" in settings and not any("BASE_URL" in s for s in settings)
    # The release workflow fills this line in (release.yml).
    assert sum(line.startswith("# OFFICESENTRY_VERSION=") for line in lines) == 1


def test_a_wrong_setting_stops_the_start_with_one_plain_line(env, capsys):
    from officesentry.__main__ import main

    env(TIMEZONE="London")
    for start in (lambda: create_app(), lambda: main(["setup-link"])):
        with pytest.raises(SystemExit) as stopped:
            start()
        said = str(stopped.value)
        assert said.startswith("Office Sentry can't start.") and "OFFICESENTRY_TIMEZONE" in said and "\n" not in said
        assert "Europe/London" in said and ".env" in said and ".." not in said


def test_a_setting_that_is_not_a_number_is_named(env):
    env(TRUSTED_PROXIES="one")
    with pytest.raises(ValueError, match="OFFICESENTRY_TRUSTED_PROXIES is 'one', which isn't a number"):
        load_config()


def _answer(cfg, address=ADDRESS, resolves=("203.0.113.7",)):
    cfg.base_url, cfg.secure_cookies = address, True
    found = (
        patch.object(outbound, "resolve", return_value=list(resolves))
        if resolves
        else patch.object(outbound, "resolve", side_effect=outbound.LookupFailed("x"))
    )
    with found:
        return address_check.test(cfg)


@responses.activate
def test_the_link_says_what_stops_it_opening(cfg, env, monkeypatch):
    health = ADDRESS + "/health"
    # Settled from the settings alone: nothing is looked up or asked.
    assert "example's address" in _answer(cfg, "https://sentry.example.com").text
    assert "Set OFFICESENTRY_DOMAIN in .env" in _answer(cfg, "https://sentry.example.com").text
    env(BASE_URL="https://sentry.example.com")  # it wins over the domain
    assert "Set OFFICESENTRY_BASE_URL to" in _answer(cfg, "https://sentry.example.com").text
    monkeypatch.delenv("OFFICESENTRY_BASE_URL")
    assert "isn't https" in _answer(cfg, "http://sentry.northwind-it.co.uk").text
    assert _answer(cfg, "http://localhost:8000").works
    assert not responses.calls

    assert "isn't in DNS yet" in _answer(cfg, resolves=()).text
    assert "Point it at this server's address" in _answer(cfg, resolves=("127.0.0.1",)).text
    with responses.RequestsMock() as rsps:
        rsps.get(health, body=requests.exceptions.SSLError("unknown authority"))
        said = _answer(cfg)
        assert not said.works and "no valid certificate" in said.text and "ports 80 and 443" in said.text
    with responses.RequestsMock() as rsps:
        rsps.get(health, body=requests.exceptions.ConnectionError("refused"))
        said = _answer(cfg)
        assert not said.works and "203.0.113.7" in said.text and "nothing answered" in said.text
    with responses.RequestsMock() as rsps:
        rsps.get(health, body=OSError("Could not find a suitable TLS CA certificate bundle"))
        assert not _answer(cfg).works
    for reply in ({"body": "<h1>Welcome to nginx</h1>"}, {"json": {"ok": True}}, {"status": 302}, {"json": ["ok"]}):
        with responses.RequestsMock() as rsps:
            rsps.get(health, **reply)
            assert "something other than Office Sentry" in _answer(cfg).text
    with responses.RequestsMock() as rsps:
        rsps.get(health, json={"ok": True, "version": "2.10.0"})
        assert _answer(cfg).works


def test_setup_link_prints_the_link_whatever_the_check_says(cfg, db, capsys):
    from officesentry.__main__ import main

    cfg.base_url = "https://sentry.example.com"
    with patch("officesentry.__main__.load_config", return_value=cfg):
        main(["setup-link"])
    out = capsys.readouterr().out
    assert re.search(r"^  https://sentry\.example\.com/setup\?token=\S+$", out, re.M)
    assert "It doesn't open from this server yet." in out and "OFFICESENTRY_DOMAIN" in out


def test_setup_link_waits_for_the_certificate_but_not_for_a_wrong_setting(cfg):
    cfg.base_url, cfg.secure_cookies = ADDRESS, True
    no, yes = address_check.Answer(False, "no certificate yet"), address_check.Answer(True, "opens")
    said = []
    with patch.object(address_check.time, "sleep") as slept:
        with patch.object(address_check, "test", side_effect=[no, no, yes]):
            assert address_check.wait(cfg, 60, said.append) == yes
        assert slept.call_count == 2 and len(said) == 1 and ADDRESS in said[0]
        with patch.object(address_check, "test", return_value=no) as asked:
            assert address_check.wait(cfg, 0, said.append) == no  # setup-link on its own answers at once
            cfg.base_url = "https://sentry.example.com"
            assert address_check.wait(cfg, 60, said.append) == no
        assert asked.call_count == 2 and slept.call_count == 2 and len(said) == 1


# -- The first minutes -------------------------------------------------------------------------------


def test_the_worker_has_a_moment_to_start_before_pages_say_it_has_not(cfg, db):
    make_user(db, "admin")
    warning = "The background worker isn't running."
    with patch("officesentry.web.time.monotonic", return_value=1000.0) as clock:
        client = create_app(cfg).test_client()
        login(client, "admin")
        assert warning not in client.get("/today").get_data(as_text=True)
        clock.return_value = 1000.0 + 121
        assert warning in client.get("/today").get_data(as_text=True)
        # One that ran and then stopped answering is said at once.
        clock.return_value = 1001.0
        long_ago = datetime.now(UTC) - timedelta(hours=1)
        with patch.object(worker, "last_seen", return_value=long_ago):
            assert warning in client.get("/today").get_data(as_text=True)


def _run(db, tenant_id, collector="tenant_profile", status="succeeded", created=None, error=None, trigger="manual"):
    db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at, error)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (tenant_id, collector, status, trigger, created or utcnow(), utcnow(), error),
    )


@pytest.fixture
def alpha(db, connection_id):
    a = store.create_tenant(db, "Alpha Ltd", "alpha.onmicrosoft.com", connection_id)
    db.execute("UPDATE tenants SET consented_at = ? WHERE id = ?", (utcnow(), a))
    return a


def test_get_started_stays_until_the_first_collection_has_finished(client, db, connection_id, alpha):
    make_user(db, "admin")
    login(client, "admin")
    _run(db, alpha)
    _run(db, alpha, "users", "queued")
    # A source Exchange refused, with Global Reader still to come, doesn't bring the figures out early.
    _run(db, alpha, "mailboxes", "failed", error=ACCESS_HELP)
    for path in ("/today", "/clients"):
        page = client.get(path).get_data(as_text=True)
        assert "Get started" in page and "Collecting now: 2 of 3 data sources done" in page, path
    assert 'id="ledger"' not in client.get("/today").get_data(as_text=True)

    db.execute("UPDATE runs SET status = 'succeeded' WHERE status = 'queued'")
    # Each source has been tried: one being tried again doesn't bring the list back.
    _run(db, alpha, "mailboxes", "queued", trigger="schedule")
    page = client.get("/today").get_data(as_text=True)
    assert "Get started" not in page and 'id="ledger"' in page


def test_an_install_already_in_use_never_goes_back_to_get_started(db, connection_id, alpha):
    last_month = (datetime.now(UTC) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # One client, with its nightly collection running as the portal is updated.
    _run(db, alpha, created=last_month)
    _run(db, alpha, "users", "running", trigger="schedule")
    assert first_run.pending(db) is None
    # Two clients, both added today.
    db.execute("UPDATE runs SET created_at = ?", (utcnow(),))
    assert first_run.pending(db) is not None
    bravo = store.create_tenant(db, "Bravo Ltd", "bravo.onmicrosoft.com", connection_id)
    _run(db, bravo)
    assert first_run.pending(db) is None


def test_a_clients_page_is_its_checklist_until_there_is_data(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    _run(db, alpha, "users", "queued")
    page = client.get(f"/tenants/{alpha}").get_data(as_text=True)
    assert "Set up Alpha Ltd" in page and f'data-progress="/tenants/{alpha}/setup-progress"' in page
    assert "No data yet" not in page and 'id="to-fix-name"' not in page
    # What to do in Entra: where, and the app's exact name.
    assert 'href="https://entra.microsoft.com/alpha.onmicrosoft.com"' in page
    name = db.execute("SELECT name FROM app_connections").fetchone()["name"]
    assert f"Search for <strong>{name}</strong>" in page

    said = client.get(f"/tenants/{alpha}/setup-progress").get_json()
    assert said["finished"] is False and said["done"] == 0 and said["total"] > 20
    db.execute("DELETE FROM runs")
    _run(db, alpha, "users")
    said = client.get(f"/tenants/{alpha}/setup-progress").get_json()
    assert said["finished"] is True and said["done"] == 1
    assert 'id="to-fix-name"' in client.get(f"/tenants/{alpha}").get_data(as_text=True)


def test_the_count_never_goes_back_and_says_what_waits_for_global_reader(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    for source in ("users", "devices", "mailboxes", "mail_flow"):
        _run(db, alpha, source, "failed", error="Graph 503" if source == "devices" else ACCESS_HELP)
    db.execute("UPDATE runs SET status = 'succeeded', error = NULL WHERE collector = 'users'")
    progress = f"/tenants/{alpha}/setup-progress"
    assert client.get(progress).get_json()["done"] == 4
    store.enqueue_run(db, alpha, "devices", trigger="schedule")
    assert client.get(progress).get_json()["done"] == 4
    store.enqueue_run(db, alpha, "users")  # someone pressed Collect everything now
    assert client.get(progress).get_json()["done"] == 3

    with patch.object(tenant_health, "nightly_collectors", return_value=["users", "devices", "mailboxes", "mail_flow"]):
        db.execute("DELETE FROM runs WHERE status = 'queued'")
        page = client.get(f"/tenants/{alpha}").get_data(as_text=True)
        assert "3 data sources of 4 couldn't be collected, 2 of them because they need Global Reader." in page
        db.execute("DELETE FROM runs WHERE collector = 'devices'")
        db.execute("UPDATE runs SET collector = 'devices' WHERE collector = 'mail_flow'")
        _run(db, alpha, "mail_flow")
        db.execute("UPDATE runs SET status = 'succeeded' WHERE collector = 'devices'")
        page = client.get(f"/tenants/{alpha}").get_data(as_text=True)
        assert "1 data source of 4 couldn't be collected, because it needs Global Reader." in page
        db.execute("UPDATE runs SET status = 'failed' WHERE collector = 'devices'")
        page = client.get(f"/tenants/{alpha}").get_data(as_text=True)
        assert "2 data sources of 4 couldn't be collected, because they need Global Reader." in page


def test_check_again_collects_what_exchange_had_refused(db, alpha):
    _run(db, alpha, "users")
    _run(db, alpha, "mailboxes", "failed", error=ACCESS_HELP)
    _run(db, alpha, "devices", "failed", error="Graph 503")
    _run(db, alpha, "quarantine", "failed", error=ACCESS_HELP)
    _run(db, alpha, "quarantine", "succeeded")  # it has worked since
    assert lifecycle.queue_mailbox_collection(db, alpha) == 1
    queued = db.execute("SELECT collector FROM runs WHERE status = 'queued'").fetchall()
    assert [r["collector"] for r in queued] == ["mailboxes"]
