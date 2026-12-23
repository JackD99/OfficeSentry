"""Settings → Something's wrong: the lockdown (gate.py, web/gate.py), resetting every sign-in, the recovery sheet, and
cutting one client off."""

from __future__ import annotations

import inspect
import re
from datetime import UTC, datetime

import pytest
import responses

from officesentry import alerts, gate, mailer, portal_alerts, recovery, schedule, store, tasks, tenant_keys, worker
from officesentry.__main__ import main
from officesentry.api import tokens
from officesentry.crypto import Vault
from tests.conftest import login, make_user
from tests.test_share_links import _no_pdf, make, shared  # noqa: F401
from tests.test_system_health import HOOK, SEND_MAIL, channels, public_dns  # noqa: F401


@pytest.fixture
def boss(app, db):
    make_user(db, "boss")
    browser = app.test_client()
    login(browser, "boss")
    return browser


def _signed_in(app, db, username, **kwargs):
    make_user(db, username, **kwargs)
    browser = app.test_client()
    login(browser, username)
    return browser


def _in(browser) -> bool:
    return browser.get("/account").status_code == 200


def _actions(db) -> list[str]:
    return [r["action"] for r in db.execute("SELECT action FROM audit_log ORDER BY id")]


# -- Who gets in -----------------------------------------------------------------------------------


def test_locking_down_signs_everyone_out_and_lets_only_administrators_back(app, boss, db, cfg, two_tenants):
    second = _signed_in(app, db, "second")
    sam = _signed_in(app, db, "sam", role="analyst", all_tenants=True)
    pat = _signed_in(app, db, "pat", role="client", tenants=(two_tenants[0],))
    assert all(map(_in, (boss, second, sam, pat)))

    assert boss.post("/admin/trouble/lock").status_code == 302
    assert _in(boss)
    assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
    for browser in (sam, pat):
        login(browser, "sam" if browser is sam else "pat")
        resp = browser.get("/")
        assert resp.status_code == 503 and "Closed for now" in resp.get_data(as_text=True)
        assert not _in(browser)
    assert "Only Administrators can sign in" in sam.get("/login").get_data(as_text=True)
    login(second, "second")
    assert _in(second)
    assert "Office Sentry is locked down" in second.get("/").get_data(as_text=True)

    # Any Administrator lifts it, not only the one who pressed it.
    second.post("/admin/trouble/lift")
    assert gate.closed(cfg.data_dir) == {}
    login(sam, "sam")
    assert _in(sam)
    assert [a for a in _actions(db) if "lock" in a] == ["locked_down", "lockdown_lifted"]


def test_narrowed_to_one_person_until_they_cant_sign_in(app, boss, db, cfg):
    second = _signed_in(app, db, "second")
    boss.post("/admin/trouble/lock", data={"only": "1"})
    login(second, "second")
    assert not _in(second) and _in(boss)
    last = db.execute("SELECT detail FROM audit_log WHERE username = 'second' ORDER BY id DESC").fetchone()
    assert last["detail"] == "turned away: locked down"
    # That account is disabled, deleted or demoted: the lockdown opens to every Administrator, never to nobody.
    for change in ("disabled = 1", "disabled = 0, role = 'analyst'"):
        db.execute(f"UPDATE users SET {change} WHERE username = 'boss'")
        login(second, "second")
        assert _in(second), change
        last = db.execute("SELECT action, detail FROM audit_log WHERE username = 'second' ORDER BY id DESC").fetchone()
        assert tuple(last) == ("login", None)
    db.execute("DELETE FROM users WHERE username = 'boss'")
    assert _in(second)
    assert gate.LOCKDOWN in gate.closed(cfg.data_dir)


def test_the_server_can_always_lift_it(app, db, cfg, monkeypatch, capsys):
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    sam = _signed_in(app, db, "sam", role="analyst")
    main(["lockdown"])
    assert "isn't locked down" in capsys.readouterr().out
    main(["lockdown", "--on", "--stop-collecting"])
    assert "is locked down" in capsys.readouterr().out
    assert not _in(sam) and not gate.collecting(cfg.data_dir)
    main(["lockdown", "--off"])
    login(sam, "sam")
    assert _in(sam)
    # Even with the state file damaged, which keeps it closed.
    (cfg.data_dir / gate.FOLDER / "lockdown.json").write_text("{not json", encoding="utf-8")
    assert not _in(sam)
    main(["lockdown", "--off"])
    login(sam, "sam")
    assert _in(sam)


def test_its_state_survives_a_restored_database(app, boss, db, cfg):
    boss.post("/admin/trouble/lock")
    for table in ("settings", "sessions", "audit_log"):
        db.execute(f"DELETE FROM {table}")
    sam = _signed_in(app, db, "sam", role="analyst")
    assert not _in(sam)


def test_two_reasons_at_once(app, boss, db, cfg):
    """A restore that ends during a lockdown leaves the lockdown on, and nobody gets in while it runs."""
    gate.close(cfg.data_dir, gate.LOCKDOWN, "boss", only=None, collect=True)
    gate.close(cfg.data_dir, gate.RESTORE, "worker")
    resp = boss.get("/")
    assert resp.status_code == 503 and "being restored" in resp.get_data(as_text=True)
    assert boss.get("/login").status_code == 503
    assert boss.get("/health").status_code == 200
    assert not gate.collecting(cfg.data_dir) and gate.open_tasks(cfg.data_dir) == ()
    assert gate.lift(cfg.data_dir, gate.RESTORE) and not gate.lift(cfg.data_dir, gate.RESTORE)
    assert set(gate.closed(cfg.data_dir)) == {gate.LOCKDOWN}
    login(boss, "boss")
    assert _in(boss)


def test_every_page_is_closed_to_someone_signed_out_or_not_an_administrator(app, db, cfg, two_tenants):
    """Every route, so one added later is closed too: only health, drawing the page and signing in answer."""
    from officesentry.web.gate import ALWAYS, SIGN_IN

    uid = make_user(db, "sam", role="analyst", all_tenants=True)
    gate.close(cfg.data_dir, gate.LOCKDOWN, "boss", only=None, collect=True)
    nobody = app.test_client()
    for rule in app.url_map.iter_rules():
        if rule.endpoint in ALWAYS + SIGN_IN:
            continue
        url = re.sub(r"<(?:int:)?\w+>", "1", rule.rule)
        method = "GET" if "GET" in rule.methods else "POST"
        assert nobody.open(url, method=method).status_code == 503, rule.endpoint
    sam = app.test_client()
    login(sam, "sam")
    assert sam.get("/").status_code == 503
    assert db.execute("SELECT COUNT(*) FROM sessions WHERE user_id = ?", (uid,)).fetchone()[0] == 0


def test_only_an_administrator_opens_the_page(app, db):
    sam = _signed_in(app, db, "sam", role="analyst", all_tenants=True)
    assert sam.get("/admin/trouble").status_code == 403
    for url in ("recovery-sheet.pdf", "lock", "lift", "reset-sign-ins"):
        assert sam.post(f"/admin/trouble/{url}").status_code == 403


# -- What stops ------------------------------------------------------------------------------------


def test_downloads_and_the_api_stop_even_for_an_administrator(app, boss, db, cfg, two_tenants):
    tokens.switch(db, True, "boss")
    tokens.switch_assistants(db, True, "boss")
    user = db.execute("SELECT * FROM users WHERE username = 'boss'").fetchone()
    _, secret = tokens.create(db, user, "script", 30)
    bearer = {"Authorization": f"Bearer {secret}"}
    alpha = two_tenants[0]
    files = (f"/tenants/{alpha}/findings.csv", "/across/checks.csv", f"/tenants/{alpha}/report.xlsx")
    opened = [f for f in files if boss.get(f).headers.get("Content-Disposition", "").startswith("attachment")]
    assert opened
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    assert app.test_client().get("/api/v1/me", headers=bearer).status_code == 200
    assert app.test_client().post("/mcp", headers=bearer, json=ping).status_code == 200
    boss.post("/admin/trouble/lock")
    for url in opened:
        resp = boss.get(url)
        assert resp.status_code == 503 and "Content-Disposition" not in resp.headers, url
    resp = app.test_client().get("/api/v1/me", headers=bearer)
    assert resp.status_code == 503 and resp.is_json
    resp = app.test_client().post("/mcp", headers=bearer, json=ping)  # an AI assistant
    assert resp.status_code == 503 and resp.is_json
    # The evidence, and what puts things right, still come out.
    assert boss.get("/admin/activity.csv").headers["Content-Disposition"].startswith("attachment")
    boss.post("/admin/trouble/lift")
    assert app.test_client().get("/api/v1/me", headers=bearer).status_code == 200


@responses.activate
def test_only_security_alerts_are_sent(app, db, vault, cfg, channels, two_tenants):  # noqa: F811
    responses.post(SEND_MAIL, status=202)
    responses.post(HOOK, json={})
    gate.close(cfg.data_dir, gate.LOCKDOWN, "boss", only=None, collect=True)
    report = mailer.Email(to=["client@example.com"], subject="Your report", text="x")
    with pytest.raises(mailer.MailError, match="locked down"):
        mailer.send(db, vault, report)
    alerting = alerts.Alerting(cfg.base_url, vault, app)
    new = alerts.Message("findings.new", "3 new findings", "x", cfg.base_url, severity="critical")
    assert alerts.deliver(db, alerting, new) is None
    assert len(responses.calls) == 0
    one = portal_alerts.item("tokens", "high", "alex made an API token", "from 203.0.113.7", "k")
    assert portal_alerts.send(app, db, vault, cfg.base_url, [one]) is True
    assert len(responses.calls) == 2


def test_every_administrator_is_told_whatever_is_ticked(boss, db):
    now = datetime.now(UTC)
    portal_alerts.look(db, now)
    alerts.save_settings(db, {"alerts.portal": ""})
    boss.post("/admin/trouble/lock", data={"only": "1"})
    (one,) = portal_alerts.look(db, now)
    assert one.subject == "boss locked Office Sentry down: only they can sign in" and one.severity == "critical"


def test_the_worker_keeps_collecting_but_runs_nothing_that_sends(app, db, vault, cfg, two_tenants, monkeypatch):
    worker._load_modules()
    ran = []
    monkeypatch.setattr(schedule, "PERIODIC", {n: lambda ctx, n=n: ran.append(n) for n in ("portal_alerts", "updates")})
    store.enqueue_run(db, two_tenants[0], "users")
    tasks.enqueue(db, "send_schedule", tenant_id=two_tenants[0])
    backup = tasks.enqueue(db, "backup")
    tasks.enqueue(db, "signin_check")  # putting a new certificate to work is part of recovering

    gate.close(cfg.data_dir, gate.LOCKDOWN, "boss", only=None, collect=False)
    assert worker._claim(db, cfg) is None
    gate.close(cfg.data_dir, gate.LOCKDOWN, "boss", only=None, collect=True)
    worker.housekeeping(app, db, vault, cfg)
    assert ran == ["portal_alerts"]
    assert worker._claim(db, cfg)["collector"] == "users"
    assert tasks.claim_next(db, gate.open_tasks(cfg.data_dir))["kind"] == "backup", backup
    assert tasks.claim_next(db, gate.open_tasks(cfg.data_dir))["kind"] == "signin_check"
    assert tasks.claim_next(db, gate.open_tasks(cfg.data_dir)) is None  # the email waits
    gate.lift(cfg.data_dir, gate.LOCKDOWN)
    assert tasks.claim_next(db, gate.open_tasks(cfg.data_dir))["kind"] == "send_schedule"


def test_every_kept_name_is_real(app):
    """The lists of what goes on during a lockdown name things that exist."""
    from officesentry.web import gate as web_gate

    worker._load_modules()
    assert set(gate.OPEN_JOBS) <= set(schedule.PERIODIC)
    assert set(gate.OPEN_TASKS) <= set(tasks.HANDLERS)
    named = web_gate.ALWAYS + web_gate.SIGN_IN + web_gate.KEPT_DOWNLOADS + web_gate.OTHER_DOWNLOADS
    assert set(named) <= set(app.view_functions)


def test_every_download_is_refused_before_its_written_down(app):
    """What the activity log calls a download left: during a lockdown the page is refused before it says so."""
    from officesentry.web import gate as web_gate

    known = web_gate.KEPT_DOWNLOADS + web_gate.OTHER_DOWNLOADS
    logs = {n: v for n, v in app.view_functions.items() if '_downloaded"' in inspect.getsource(inspect.unwrap(v))}
    assert len(logs) > 20
    assert not {n for n, v in logs.items() if "export" not in getattr(v, "needs", ()) and n not in known}


def test_the_packs_for_a_client_arent_written_down_as_downloaded(boss, db, two_tenants):
    boss.post("/admin/trouble/lock")
    for url in ("pack.pdf", "whats-new.pdf"):
        assert boss.get(f"/admin/onboarding/{two_tenants[0]}/{url}").status_code == 503
    assert boss.get("/admin/onboarding/export.csv").status_code == 503
    assert boss.get(f"/tenants/{two_tenants[0]}/audit-addon/pack.pdf").status_code == 503
    assert not [a for a in _actions(db) if a.endswith("_downloaded")]


# -- Resetting every sign-in -----------------------------------------------------------------------


def _copy(app, browser):
    """Another browser with a copy of this one's session cookie."""
    copy = app.test_client()
    name = app.config["SESSION_COOKIE_NAME"]
    copy.set_cookie(name, browser.get_cookie(name).value)
    return copy


def test_resetting_every_sign_in_leaves_only_who_did_it_a_way_back(app, db, vault):
    new = "Kettle-Drum-Orchard-42"
    make_user(db, "other")
    boss = app.test_client()
    make_user(db, "boss")
    login(boss, "boss")
    sam = _signed_in(app, db, "sam", role="analyst")
    make_user(db, "jo", role="analyst")
    db.execute("UPDATE users SET password_hash = '!', entra_oid = 'x' WHERE username = 'jo'")
    db.execute(
        "UPDATE users SET totp_enabled_at = 'x', totp_secret_enc = ? WHERE username = 'sam'", (vault.encrypt("s"),)
    )
    tokens.switch(db, True, "boss")
    user = db.execute("SELECT * FROM users WHERE username = 'sam'").fetchone()
    tokens.create(db, user, "script", 30)

    copy = _copy(app, boss)
    resp = boss.post("/admin/trouble/reset-sign-ins")
    assert not _in(boss) and not _in(sam) and not _in(copy)
    assert db.execute("SELECT COUNT(*) FROM api_tokens WHERE revoked_at IS NULL").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM users WHERE totp_secret_enc IS NOT NULL").fetchone()[0] == 0
    # Nobody's old password works, another Administrator's and their own included.
    for name in ("boss", "sam", "other"):
        login(browser := app.test_client(), name)
        browser.post("/login/new-password", data={"password": new, "confirm": new})
        assert not _in(browser), name
    copy.post("/login/new-password", data={"password": new, "confirm": new})
    assert not _in(copy)
    # They choose a new one on the browser they're on, and only there.
    assert resp.headers["Location"].endswith("/login/new-password")
    page = boss.get("/login/new-password").get_data(as_text=True)
    assert "the only way into your account" in page and "Every sign-in is reset: " in page
    boss.post("/login/new-password", data={"password": new, "confirm": new})
    assert _in(boss)
    # Then sets one for Sam.
    uid = db.execute("SELECT id FROM users WHERE username = 'sam'").fetchone()[0]
    boss.post(f"/admin/users/{uid}", data={"role": "analyst", "password": new})
    assert login(sam, "sam", new).headers["Location"].endswith("/login/new-password")
    assert db.execute("SELECT must_change_password FROM users WHERE username = 'jo'").fetchone()[0] == 0


# -- The recovery sheet ----------------------------------------------------------------------------


def test_the_sheet_has_what_is_needed_and_no_secret(app, boss, db, vault, cfg, two_tenants, monkeypatch):
    from officesentry.reports import export

    monkeypatch.setattr(export, "pdf_available", lambda: False)  # the same page, as HTML
    alpha = two_tenants[0]
    db.execute(
        "INSERT INTO contacts (tenant_id, name, email, created_at) VALUES (?, 'Ann', 'ann@alpha.example', 'x')",
        (alpha,),
    )
    alerts.save_settings(db, {"alerts.url_enc": vault.encrypt(HOOK), "alerts.enabled": "1"})
    assert recovery.state(db, cfg)[0] == "never"
    assert "Not saved yet" in boss.get("/admin/trouble").get_data(as_text=True)
    page = boss.post("/admin/trouble/recovery-sheet.pdf").get_data(as_text=True)
    app_row = store.list_connections(db)[0]
    assert app_row["client_id"] in page and "ann@alpha.example" in page and "Deactivate" in page
    assert "webhook alerts are posted to" in page
    for secret in (HOOK, "TOPSECRET", app_row["key_enc"], "PRIVATE KEY"):
        assert secret not in page
    assert "Up to date" in boss.get("/admin/trouble").get_data(as_text=True)
    db.execute("UPDATE contacts SET email = 'new@alpha.example' WHERE tenant_id = ?", (alpha,))
    assert "Out of date" in boss.get("/admin/trouble").get_data(as_text=True)


# -- Cutting one client off ------------------------------------------------------------------------


def test_cutting_a_client_off(app, boss, db, two_tenants):
    alpha, bravo = two_tenants
    pat = _signed_in(app, db, "pat", role="client", tenants=(alpha,))
    both = _signed_in(app, db, "both", role="client", tenants=(alpha, bravo))
    store.enqueue_run(db, alpha, "users")
    resp = boss.post(f"/tenants/{alpha}/cut-off")
    assert resp.headers["Location"] == f"/tenants/{alpha}/cut-off"
    assert not _in(pat) and _in(both)
    assert both.get(f"/tenants/{alpha}").status_code == 404 and both.get(f"/tenants/{bravo}").status_code == 200
    t = store.get_tenant(db, alpha)
    assert t["archived_at"] and not t["enabled"]
    assert (
        db.execute("SELECT COUNT(*) FROM runs WHERE tenant_id = ? AND status = 'queued'", (alpha,)).fetchone()[0] == 0
    )
    page = boss.get(f"/tenants/{alpha}/cut-off").get_data(as_text=True)
    assert store.list_connections(db)[0]["client_id"] in page and "to No, and Save" in page
    assert "tenant_cut_off" in _actions(db)
    boss.post(f"/tenants/{alpha}/restore")
    assert "isn't cut off" in boss.get(f"/tenants/{alpha}/cut-off").get_data(as_text=True)


def test_someone_who_doesnt_manage_clients_cant_cut_one_off(app, db, two_tenants):
    sam = _signed_in(app, db, "sam", role="analyst", all_tenants=True)
    assert sam.post(f"/tenants/{two_tenants[0]}/cut-off").status_code == 403


# -- Links for auditors -------------------------------------------------------------------------------------------


def test_auditor_links_stop_while_its_locked_down(app, client, shared):  # noqa: F811
    path, stranger = make(client, shared[0]), app.test_client()
    assert stranger.get(path).status_code == 200
    client.post("/admin/trouble/lock")
    for url in (path, f"{path}pack.csv"):
        resp = stranger.get(url)
        assert resp.status_code == 503 and "Try again later" in resp.text and "Content-Disposition" not in resp.headers
        assert resp.headers["Retry-After"] == "600"
    client.post("/admin/trouble/lift")
    assert stranger.get(path).status_code == 200


@pytest.mark.parametrize("restored", [False, True])
def test_lifting_it_says_whether_emails_go_out_now(boss, cfg, restored):
    if restored:
        gate.hold(cfg.data_dir, "boss", "x")
    boss.post("/admin/trouble/lock")
    page = boss.post("/admin/trouble/lift", follow_redirects=True).get_data(as_text=True)
    assert ("Emails stay paused until the restore has been looked over." in page) is restored
    assert ("Emails that came due go out now." in page) is not restored


def test_cutting_a_client_off_ends_its_links_for_good(app, client, db, shared):  # noqa: F811
    alpha, _ = shared
    path, stranger = make(client, alpha), app.test_client()
    client.post(f"/tenants/{alpha}/cut-off")
    assert stranger.get(path).status_code == 404
    client.post(f"/tenants/{alpha}/restore")
    assert stranger.get(path).status_code == 404
    new = make(client, alpha)
    assert stranger.get(new).status_code == 200
    client.post("/admin/trouble/reset-sign-ins")  # and so does resetting everyone's way in
    assert stranger.get(new).status_code == 404


def test_nothing_is_sealed_into_a_database_being_replaced(app, db, cfg, monkeypatch):
    """The worker seals certificate keys once a minute, but not while a restore swaps the database under it."""
    vault, sealed = Vault(cfg.encryption_keys, tenant_keys.TenantKeys([tenant_keys.new_key()])), []
    monkeypatch.setattr(tenant_keys, "seal_everything", lambda conn, vault: sealed.append(1))
    gate.close(cfg.data_dir, gate.RESTORE, "boss")
    worker.housekeeping(app, db, vault, cfg)
    assert not sealed
    gate.lift(cfg.data_dir, gate.RESTORE)
    worker.housekeeping(app, db, vault, cfg)
    assert sealed
