"""Restoring a backup from the app (restoring.py, carry_over.py): the worker's part."""

import copy as copying
import json
import shutil
from contextlib import closing
from datetime import UTC, datetime

import pytest

from officesentry import __main__ as cli
from officesentry import (
    activity_alerts,
    alerts,
    backup_copies,
    carry_over,
    change_ledger,
    client_settings,
    cloud_backups,
    cloud_log,
    domain_lookups,
    download_limits,
    events,
    findings,
    first_reports,
    gate,
    key_checklist,
    once,
    outside_services,
    phone_numbers,
    restoring,
    share_links,
    store,
    tasks,
    tenant_keys,
    updates,
)
from officesentry import db as db_module
from officesentry import worker as worker_module
from officesentry.api import tokens
from officesentry.crypto import Vault
from officesentry.db import audit, connect, utcnow
from officesentry.desks import DESKS
from tests.conftest import make_user
from tests.test_backup_copies import worker  # noqa: F401 (a fixture)
from tests.test_cloud_backups import cloud  # noqa: F401 (a fixture)
from tests.test_cloud_log import Log

LATER = "2099-01-01T00:00:00Z"  # after any copy


class Install:
    """A portal and its worker, whose database can be backed up and restored."""

    def __init__(self, cfg, db, monkeypatch, own):
        self.cfg, self.db, self.own = cfg, db, own
        self.vault = Vault(cfg.encryption_keys, tenant_keys.read(own))
        self.backups = 0
        self.patch = monkeypatch

    def backup(self) -> str:
        self.backups += 1  # two in one second would have one name
        from officesentry import backups

        self.patch.setattr(backups, "_stamp", lambda: f"20261223-0{self.backups}0000")
        return backup_copies.make(self.db, self.own, "asked")[0].name

    def start(self) -> bool:
        with closing(connect(self.cfg.db_path)) as conn:
            return restoring.at_start(conn, self.own, self.vault)

    def restore(self, name, why=carry_over.LOST, bring_back=(), by="boss") -> dict:
        restoring.ask(self.cfg, name, why, by, bring_back)
        if self.start():
            assert gate.RESTORE in gate.closed(self.cfg.data_dir)  # closed until the worker is back
            assert self.start() is False
        assert not gate.closed(self.cfg.data_dir) and not restoring.busy(self.cfg.data_dir)
        assert not list(backup_copies.folder(self.cfg).glob(".restore-*"))
        return restoring.read(self.cfg.data_dir)

    def value(self, sql, *params):
        return self.db.execute(sql, params).fetchone()[0]

    def names(self, sql, *params) -> list:
        return [r[0] for r in self.db.execute(sql, params)]

    def user(self, name):
        return self.db.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()


@pytest.fixture
def install(cfg, db, two_tenants, monkeypatch, tmp_path):
    own = copying.copy(cfg)
    own.tenant_keys_file = tmp_path / "tenant-keys" / tenant_keys.FILE_NAME
    tenant_keys.write_file(own.tenant_keys_file, [tenant_keys.new_key()])
    own.is_worker = True
    make_user(db, "boss")
    install = Install(cfg, db, monkeypatch, own)
    tenant_keys.seal_everything(db, install.vault)
    return install


def test_a_restore_puts_the_copy_back_and_keeps_todays_as_a_safety_copy(install, db, two_tenants):
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Before')")
    name = install.backup()
    db.execute("UPDATE settings SET value = 'After' WHERE key = 'brand_name'")
    db.execute("UPDATE tenants SET name = 'Renamed' WHERE id = ?", (two_tenants[0],))
    audit(db, "boss", "something_since")
    outcome = install.restore(name)
    assert outcome["state"] == "done", outcome
    assert install.value("SELECT value FROM settings WHERE key = 'brand_name'") == "Before"
    assert "Renamed" not in install.names("SELECT name FROM tenants")
    # The activity log is today's, and says what happened.
    actions = install.names("SELECT action FROM audit_log ORDER BY id")
    assert "something_since" in actions and actions[-1] == "backup_restored"
    # Nothing goes out, and the sign-in to each client is tried.
    assert gate.holding(install.cfg.data_dir) and gate.quiet(db)
    assert install.value("SELECT COUNT(*) FROM tasks WHERE kind = 'restore_sign_ins'") == 1
    (safety,) = backup_copies.look(db, install.own)["safety"]
    assert safety["name"] == outcome["safety"] and safety["restored"] == outcome["made_at"]
    assert safety["name"] not in [o["name"] for o in backup_copies.published(db)["others"]]
    # Undoing it is a restore of that.
    assert install.restore(safety["name"], carry_over.UNDO)["state"] == "done"
    assert install.value("SELECT value FROM settings WHERE key = 'brand_name'") == "After"
    assert "Renamed" in install.names("SELECT name FROM tenants")
    assert install.names("SELECT action FROM audit_log ORDER BY id")[-2:] == ["backup_restored", "backup_restored"]


def test_a_copy_that_was_changed_or_isnt_the_workers_is_never_restored(install, db):
    name = install.backup()
    path = backup_copies.folder(install.cfg) / name
    path.write_bytes(path.read_bytes() + b"x")
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Mine')")
    for asked, says in (
        (name, "was changed"),
        ("officesentry-20300101-000000.db.gz", "isn't in"),
        ("../x", "isn't in"),
    ):
        outcome = install.restore(asked)
        assert outcome["state"] == "failed" and says in outcome["error"] and "Nothing was changed" in outcome["error"]
        assert install.value("SELECT value FROM settings WHERE key = 'brand_name'") == "Mine"
        assert not gate.holding(install.cfg.data_dir)
    assert install.names("SELECT action FROM audit_log ORDER BY id").count("backup_restore_failed") == 3


def test_clients_deleted_since_stay_deleted_unless_asked_for(install, db, two_tenants):
    first, second = two_tenants
    for t in two_tenants:
        events.tenant_key(db, t, create=True)
    name = install.backup()
    db.execute("DELETE FROM tenants WHERE id = ?", (second,))
    third = store.create_tenant(db, "New since", "33333333-3333-3333-3333-333333333333", None)
    key = events.tenant_key(db, third, create=True)
    assert install.restore(name)["said"]["deleted"] == [{"id": second, "name": "Bravo Inc"}]
    assert install.names("SELECT id FROM tenants") == [first]
    # The next client gets neither the lost one's number nor what's left of its activity history on the disk.
    fourth = store.create_tenant(db, "Next", "44444444-4444-4444-4444-444444444444", None)
    assert fourth > third and events.tenant_key(db, fourth, create=True) > key
    db.execute("DELETE FROM tenants WHERE id = ?", (fourth,))
    install.restore(name, bring_back=[second])
    assert install.names("SELECT id FROM tenants ORDER BY id") == [first, second]


def test_what_was_closed_since_stays_closed(install, db, two_tenants):
    """Accounts, tokens, clients and ways in: a restore never reopens one on its own."""
    first, second = two_tenants
    for person in ("left", "disabled", "demoted"):
        make_user(db, person)
    make_user(db, "narrowed", role="analyst", tenants=two_tenants)
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (tokens.SETTING,))
    for who in ("kept", "ended", "gone"):
        db.execute(
            "INSERT INTO api_tokens (user_id, name, token_hash, hint, scopes, created_at, expires_at)"
            " VALUES (?, ?, ?, 'x', '[]', ?, ?)",
            (install.user("boss")["id"], who, who, utcnow(), LATER),
        )
    name = install.backup()
    db.execute("DELETE FROM users WHERE username = 'left'")
    db.execute("UPDATE users SET disabled = 1, password_hash = 'new' WHERE username = 'disabled'")
    db.execute("UPDATE users SET role = 'analyst', password_hash = 'new' WHERE username = 'demoted'")
    db.execute("DELETE FROM user_tenants WHERE tenant_id = ?", (second,))
    db.execute("UPDATE api_tokens SET revoked_at = ?, revoked_by = 'boss' WHERE name = 'ended'", (utcnow(),))
    db.execute("DELETE FROM api_tokens WHERE name = 'gone'")
    db.execute("UPDATE settings SET value = '0' WHERE key = ?", (tokens.SETTING,))
    db.execute("UPDATE tenants SET enabled = 0, connection_id = NULL WHERE id = ?", (second,))
    db.execute("INSERT INTO sessions (token_hash, user_id, session_version, created_at, last_seen_at, expires_at)"
               " VALUES ('s', 1, 1, ?, ?, ?)", (utcnow(), utcnow(), LATER))  # fmt: skip
    outcome = install.restore(name)
    assert outcome["said"]["disabled"] == ["left"] and install.user("left")["disabled"] == 1
    assert install.user("disabled")["disabled"] == 1 and install.user("disabled")["password_hash"] == "new"
    assert install.user("demoted")["role"] == "analyst" and outcome["said"]["regained"] == []
    narrowed = install.user("narrowed")["id"]
    assert install.names("SELECT tenant_id FROM user_tenants WHERE user_id = ?", narrowed) == [first]
    open_tokens = install.names("SELECT name FROM api_tokens WHERE revoked_at IS NULL")
    assert open_tokens == ["kept"] and not tokens.enabled(db)
    row = store.get_tenant(db, second)
    assert row["enabled"] == 0 and row["connection_id"] is None
    assert install.value("SELECT COUNT(*) FROM sessions") == 0


@pytest.mark.parametrize("why", [carry_over.LOST, carry_over.BROKE_IN, carry_over.UNDO])
def test_a_service_disconnected_since_stays_disconnected(install, db, monkeypatch, why):
    docs = outside_services.Service("docs", "Docs", (), "system.status", "The Docs API key")
    monkeypatch.setitem(outside_services.SERVICES, "docs", docs)
    outside_services.save_key(db, install.vault, "docs", "api_key", "https://old.example", "k")
    outside_services.notice(db, install.own)
    name = install.backup()
    outside_services.forget(db, "docs")
    outside_services.notice(db, install.own)
    assert install.restore(name, why)["state"] == "done"
    assert outside_services.connected(db) == []


@pytest.mark.parametrize("why", [carry_over.LOST, carry_over.BROKE_IN, carry_over.UNDO])
def test_an_address_a_restore_brings_back_is_told(install, db, monkeypatch, why):
    docs = outside_services.Service("docs", "Docs", (), "system.status", "The Docs API key")
    monkeypatch.setitem(outside_services.SERVICES, "docs", docs)
    outside_services.save_key(db, install.vault, "docs", "api_key", "https://old.example", "k")
    outside_services.notice(db, install.own)
    name = install.backup()
    outside_services.save_key(db, install.vault, "docs", "api_key", "https://new.example", "k")
    outside_services.notice(db, install.own)
    assert install.restore(name, why)["state"] == "done"
    todays = why != carry_over.BROKE_IN  # undoing a copy that isn't the last restore's counts as after a break-in
    assert outside_services.connected(db)[0]["address"] == f"https://{'new' if todays else 'old'}.example"
    assert outside_services.notice(db, install.own) == (0 if todays else 1)


@pytest.mark.parametrize("desk", DESKS, ids=lambda d: d.key)
@pytest.mark.parametrize("why", [carry_over.LOST, carry_over.BROKE_IN, carry_over.UNDO])
def test_a_match_put_right_since_stays_right(install, db, two_tenants, desk, why):
    alpha, bravo = two_tenants
    desk.set_company(db, alpha, {"company_id": 303, "name": "Somebody Else Ltd"}, "boss")
    desk.set_company(db, bravo, {"company_id": 175, "name": "Bravo Inc"}, "boss")
    name = install.backup()
    desk.set_company(db, alpha, {"company_id": 174, "name": "Alpha Ltd"}, "boss")
    desk.save_settings(db, {f"{desk.key}.unmapped": "skip"})
    assert install.restore(name, why)["state"] == "done"
    matched = {t: m["company_id"] for t, m in desk.mappings(db).items()}
    todays = why != carry_over.BROKE_IN
    assert matched == ({alpha: 174, bravo: 175} if todays else {bravo: 175})
    assert desk.settings(db)[f"{desk.key}.unmapped"] == ("skip" if todays else "own")


@pytest.mark.parametrize("desk", DESKS, ids=lambda d: d.key)
@pytest.mark.parametrize("moved", [True, False])
def test_todays_tickets_arent_mistaken_for_ones_in_the_account_that_comes_back(install, db, two_tenants, desk, moved):
    def account(value):
        desk.save_settings(db, dict.fromkeys(desk.account_settings, value))

    account("https://one.example")
    desk.set_company(db, two_tenants[0], {"company_id": 174, "name": "Alpha Ltd"}, "boss")
    name = install.backup()
    if moved:
        account("https://two.example")
    db.execute(
        f"INSERT INTO {desk.key}_tickets (tenant_id, event, alert_key, title, company_id, payload, ticket_id,"
        " created_at) VALUES (?, 'collection.failed', 'c:1', 'x', 174, '{}', 7001, '2026-12-01T00:00:00Z')",
        (two_tenants[0],),
    )
    assert install.restore(name, carry_over.BROKE_IN)["state"] == "done"
    ticket = db.execute(f"SELECT old_account, resolved_at FROM {desk.key}_tickets").fetchone()
    assert (ticket["old_account"], bool(ticket["resolved_at"])) == (int(moved), moved)
    assert bool(desk.mappings(db)) == (not moved)


def test_after_a_break_in_nothing_an_intruder_set_is_kept(install, db, two_tenants):
    make_user(db, "colleague")
    before = install.user("colleague")["password_hash"]
    name = install.backup()
    db.execute("UPDATE users SET password_hash = 'theirs' WHERE username = 'colleague'")
    make_user(db, "intruder")
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (tokens.SETTING,))
    mine = install.user("boss")["password_hash"]
    outcome = install.restore(name, carry_over.BROKE_IN)
    assert outcome["state"] == "done"
    assert install.names("SELECT username FROM users ORDER BY id") == ["boss", "colleague"]
    assert install.user("colleague")["password_hash"] not in (before, "theirs")
    assert install.user("boss")["password_hash"] != mine and install.user("boss")["must_change_password"]
    assert not tokens.enabled(db)
    assert "every_sign_in_reset" in install.names("SELECT action FROM audit_log ORDER BY id")


@pytest.mark.parametrize("why", [carry_over.LOST, carry_over.BROKE_IN])
def test_whoever_asked_can_always_sign_in_afterwards(install, db, why):
    """Even with an account that's newer than the copy, whose name was someone else's then."""
    make_user(db, "newer")
    name = install.backup()
    db.execute("DELETE FROM users WHERE username = 'newer'")
    db.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('Newer', 'now', 'admin', ?)",
               ("2026-12-23T10:00:00Z",))  # fmt: skip
    assert install.restore(name, why, by="Newer")["state"] == "done"
    me = install.db.execute("SELECT * FROM users WHERE username = 'Newer'").fetchone()
    assert (me["username"], me["role"], me["disabled"]) == ("Newer", "admin", 0)
    others = install.db.execute("SELECT username, disabled FROM users WHERE username LIKE 'newer (%'").fetchall()
    assert [r["disabled"] for r in others] == [1]


@pytest.mark.parametrize("why", carry_over.REASONS)
@pytest.mark.parametrize(("copy", "today"), [("1", "0"), ("1", None), ("0", "1"), (None, "1"), ("1", "1")])
def test_phone_numbers_are_shown_in_full_only_if_the_copy_and_today_say_so(install, db, why, copy, today):
    def choose(value):
        db.execute("DELETE FROM settings WHERE key = ?", (phone_numbers.FULL_KEY,))
        if value is not None:
            db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (phone_numbers.FULL_KEY, value))

    choose(copy)
    name = install.backup()
    choose(today)
    assert install.restore(name, why)["state"] == "done"
    assert phone_numbers.show_full(install.db) is (copy == today == "1")


@pytest.mark.parametrize("why", carry_over.REASONS)
@pytest.mark.parametrize(("copy", "today"), [("1", "0"), ("1", None), (None, "1"), ("1", "1")])
def test_registries_are_asked_only_if_the_copy_and_today_say_so(install, db, why, copy, today):
    def choose(value):
        db.execute("DELETE FROM settings WHERE key = ?", (domain_lookups.SETTING,))
        if value is not None:
            db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (domain_lookups.SETTING, value))

    choose(copy)
    name = install.backup()
    choose(today)
    assert install.restore(name, why)["state"] == "done"
    assert domain_lookups.enabled(install.db) is (copy == today == "1")


@pytest.mark.parametrize("why", carry_over.REASONS)
def test_a_client_left_out_of_domain_lookups_stays_out(install, db, two_tenants, why):
    alpha, beta = two_tenants
    domain_lookups.switch(db, True, "boss")
    domain_lookups.leave_out(db, beta, True, "boss")
    name = install.backup()
    domain_lookups.leave_out(db, alpha, True, "boss")
    assert install.restore(name, why)["state"] == "done"
    assert domain_lookups.enabled(install.db)
    assert domain_lookups.left_out(install.db, alpha) and domain_lookups.left_out(install.db, beta)


def test_nothing_that_was_waiting_or_sent_goes_out_again(install, db, two_tenants):
    db.execute(
        "INSERT INTO email_schedules (kind, tenant_id, reports, frequency, day_of_month, day_of_week, hour, timezone,"
        " last_period, created_at, created_by)"
        " VALUES ('report', ?, '[]', 'monthly', 1, 0, 8, 'UTC', '2026-11', ?, 'x')",
        (two_tenants[0], utcnow()),
    )
    tasks.enqueue(db, "restore_sign_ins", key="was-waiting")
    store.enqueue_run(db, two_tenants[0], "users", trigger="manual")
    name = install.backup()
    db.execute("UPDATE email_schedules SET last_period = '2026-12', last_sent_at = ?", (utcnow(),))
    install.restore(name)
    assert install.names("SELECT last_period FROM email_schedules") == ["2026-12"]
    assert install.names("SELECT status FROM tasks WHERE key = 'was-waiting'") == ["failed"]
    assert install.names("SELECT status FROM runs") == ["failed"]


def test_a_first_report_given_since_the_backup_isnt_given_again(install, db, two_tenants):
    alpha, beta = two_tenants
    db.execute("DELETE FROM first_reports")
    name = install.backup()
    first_reports.given(db, alpha, "2026-12", {"failing": {"mfa": 3}}, datetime(2026, 12, 1, 8, tzinfo=UTC))
    install.restore(name)
    assert not first_reports.is_first(install.db, alpha) and first_reports.is_first(install.db, beta)
    assert '"mfa": 3' in install.names("SELECT facts FROM first_reports")[0]


def test_a_change_that_alerted_since_the_backup_isnt_told_again(install, db, two_tenants):
    def note(event):
        change = activity_alerts._alert("ca_off", "high", "Policy turned off", {"_id": event, "time": utcnow()})
        change_ledger.note(db, two_tenants[0], [change], datetime.now(UTC))

    note("before")
    name = install.backup()
    note("since")
    change_ledger.sent(db, change_ledger.waiting(db, two_tenants[0])[1:], datetime.now(UTC))
    install.restore(name)
    rows = install.db.execute("SELECT event_id, state FROM change_alerts ORDER BY id")
    assert [tuple(r) for r in rows] == [("before", "waiting"), ("since", "sent")]


def test_a_findings_alert_that_still_waits_today_is_kept(install, db, two_tenants):
    for ids in ("[1]", "[2]"):
        db.execute(
            "INSERT INTO finding_alerts (tenant_id, finding_ids, created_at) VALUES (?, ?, ?)",
            (two_tenants[0], ids, utcnow()),
        )
    name = install.backup()
    db.execute("DELETE FROM finding_alerts WHERE finding_ids = '[1]'")  # it went out since
    install.restore(name)
    assert install.names("SELECT finding_ids FROM finding_alerts") == ["[2]"]


def _finding(db, tenant_id, subject) -> int:
    return db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, 'x', ?, 'high', ?, '', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')",
        (tenant_id, subject, subject),
    ).lastrowid


def test_a_kept_alert_leaves_out_what_is_over_and_never_goes_twice(install, db, two_tenants, monkeypatch):
    """Before the restore the first had gone to one destination of two."""
    sent = []

    def to(name):
        return lambda conn, alerting, message, s: sent.append((name, [i.subject for i in message.items]))

    both = [alerts.Destination(name, lambda conn, s: True, to(name)) for name in ("one", "two")]
    monkeypatch.setattr(alerts, "DESTINATIONS", both)
    here, deleted = two_tenants
    waiting = []
    for tenant_id, subjects in ((here, ["ann"]), (here, ["bob", "eve"]), (deleted, ["gone"])):
        ids = json.dumps([_finding(db, tenant_id, s) for s in subjects])
        waiting.append(
            db.execute(
                "INSERT INTO finding_alerts (tenant_id, finding_ids, created_at) VALUES (?, ?, ?)",
                (tenant_id, ids, utcnow()),
            ).lastrowid
        )
    name = install.backup()
    once.done(db, f"findings:{waiting[0]}:findings.new:one", here)
    db.execute("UPDATE findings SET resolved_at = ? WHERE subject = 'eve'", (utcnow(),))
    db.execute("DELETE FROM tenants WHERE id = ?", (deleted,))
    install.restore(name)
    alerting = alerts.Alerting("https://localhost", install.vault)
    tenant = store.get_tenant(db, here)
    worker_module._send_findings(alerting, db, tenant)
    assert not sent and gate.holding(install.cfg.data_dir)
    gate.let_go(install.cfg.data_dir)
    assert findings.alerts_to_retry(db, datetime.now(UTC)) == [here]
    worker_module._send_findings(alerting, db, tenant)
    assert sent == [("two", ["ann"]), ("one", ["bob"]), ("two", ["bob"])]


@pytest.mark.parametrize("why", carry_over.REASONS)
def test_a_source_isnt_told_to_have_stopped_by_a_run_the_copy_put_back(install, db, two_tenants, monkeypatch, why):
    sent = []
    where = alerts.Destination("one", lambda conn, s: True, lambda conn, alerting, message, s: sent.append(message))
    monkeypatch.setattr(alerts, "DESTINATIONS", [where])
    alerting = alerts.Alerting("https://localhost", install.vault)

    def ran(day, status, follow=True):
        at = f"2026-12-{day:02}T02:00:00Z"
        run_id = db.execute(
            "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
            " VALUES (?, 'mailboxes', ?, 'schedule', ?, ?)",
            (two_tenants[0], status, at, at),
        ).lastrowid
        return alerts.after_run(db, alerting, run_id, status) if follow else None

    ran(1, "failed", follow=False)
    name = install.backup()
    ran(2, "succeeded", follow=False)
    gate.close(install.cfg.data_dir, gate.LOCKDOWN, "boss", collect=True)
    ran(3, "failed")
    ran(4, "succeeded")
    gate.lift(install.cfg.data_dir, gate.LOCKDOWN)
    install.restore(name, why)
    gate.let_go(install.cfg.data_dir)
    assert not alerts.send_held(db, alerting) and not sent
    ran(5, "failed")  # and this is told, once
    assert alerts.send_held(db, alerting) and not alerts.send_held(db, alerting)
    assert [m.event for m in sent] == ["collection.failed"]


def _address(db, address, proven=None, confirmed=None):
    db.execute(
        "INSERT OR REPLACE INTO own_app_addresses VALUES (?, '2026-12-01', '2026-12-23', ?, ?, ?)",
        (address, proven, confirmed, confirmed and "boss"),
    )


def _sign(db, tenant_id, subject, known=None):
    db.execute(
        "INSERT INTO own_app_signs"
        " (tenant_id, client_id, kind, subject, first_seen, last_seen, known_at, known_by, note)"
        " VALUES (?1, 'app', 'secret', ?2, 'a', 'b', ?3, ?3, ?3)"
        " ON CONFLICT DO UPDATE SET known_at = ?3, known_by = ?3, note = ?3",
        (tenant_id, subject, known),
    )


@pytest.mark.parametrize("why", carry_over.REASONS)
def test_an_old_servers_address_isnt_trusted_after_a_restore(install, db, why):
    """It may be broken into and still running. Undoing a restore keeps what the copy and today both have."""
    for address, at in (("both", "x"), ("copy only", "x"), ("proven since", None)):
        _address(db, address, at, "x" if address == "both" else None)
    db.execute("INSERT INTO own_app_tokens VALUES ('both', 'x'), ('copy', 'x')")
    name = install.backup()
    db.execute("DELETE FROM own_app_addresses WHERE address = 'copy only'")
    for address in ("proven since", "today only"):
        _address(db, address, "x", "x")
    db.execute("UPDATE own_app_tokens SET token_id = 'today' WHERE token_id = 'copy'")
    install.restore(name, why)
    rows = install.db.execute("SELECT address, proven_at, confirmed_at, confirmed_by FROM own_app_addresses")
    undo = why == carry_over.UNDO
    assert [tuple(r) for r in rows] == ([("both", "x", "x", "boss")] if undo else [])
    assert install.names("SELECT token_id FROM own_app_tokens ORDER BY 1") == (["both", "today"] if undo else [])


@pytest.mark.parametrize("why", carry_over.REASONS)
def test_a_restore_never_explains_what_was_found_about_our_app(install, db, two_tenants, why):
    first, second = two_tenants
    for subject, known in (("both", "x"), ("explained then", "x"), ("explained since", None), ("wiped", None)):
        _sign(db, first, subject, known)
    _sign(db, first, "gone since", None)
    _sign(db, second, "of a client that's back", "x")
    name = install.backup()
    _sign(db, first, "explained then", None)
    _sign(db, first, "explained since", "x")
    _sign(db, first, "new", "x")
    db.execute("DELETE FROM own_app_signs WHERE subject = 'wiped'")
    db.execute("UPDATE own_app_signs SET gone_at = 'x' WHERE subject = 'gone since'")
    db.execute("DELETE FROM tenants WHERE id = ?", (second,))
    install.restore(name, why, bring_back=[second])
    rows = install.db.execute("SELECT * FROM own_app_signs").fetchall()
    assert {r["subject"]: (r["known_at"], r["known_by"], r["note"]) for r in rows if r["known_at"]} == {
        "both": ("x", "x", "x")
    }
    assert {r["subject"] for r in rows if not r["known_at"] and not r["gone_at"]} == {
        "explained then",
        "explained since",
        "wiped",
        "gone since",
        "new",
        "of a client that's back",
    }


@pytest.mark.parametrize("why", carry_over.REASONS)
@pytest.mark.parametrize(
    ("copy", "today", "after"),
    [((25, 600), (10, 300), (10, 300)), ((10, 0), (250, 600), (10, 600)), ((0, 0), (0, 0), (0, 0))],
)
def test_the_lower_download_limit_stays(install, db, why, copy, today, after):
    def choose(values):
        for key, value in zip(download_limits.KEYS, values, strict=True):
            db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))

    choose(copy)
    name = install.backup()
    choose(today)
    install.restore(name, why)
    now = download_limits.limits(install.db)
    assert (now.ask, now.stop) == after


@pytest.mark.parametrize("why", [carry_over.LOST, carry_over.BROKE_IN])
def test_the_key_checklist_is_todays_and_a_reset_before_a_restore_proves_nothing(install, db, two_tenants, why):
    def state(key):
        return next((x.state for x in key_checklist.lines(db, key_checklist.current(db)) if x.step.key == key), None)

    db.execute("INSERT INTO settings (key, value) VALUES ('health.token_hash', 'h')")
    name = install.backup()
    key_checklist.start(db, key_checklist.SERVER, "boss")
    db.execute("UPDATE key_replacements SET started_at = '2026-01-01T00:00:00Z'")
    db.execute(
        "INSERT INTO key_replacement_steps"
        " SELECT id, 'ssh', 'done', '2026-01-02T00:00:00Z', 'boss' FROM key_replacements"
    )
    for action in ("every_sign_in_reset", "health_token_created"):
        audit(db, "boss", action)
    db.execute("UPDATE audit_log SET ts = '2026-01-02T00:00:00Z'")
    assert state("sign_ins") == state("monitoring") == state("ssh") == "done"
    install.restore(name, why)
    assert state("ssh") == "done"
    # A break-in reset them again, and took the monitoring token away: there's none to replace.
    assert (state("sign_ins"), state("monitoring")) == (
        ("done", None) if why == carry_over.BROKE_IN else ("open", "open")
    )


@pytest.mark.parametrize("why", carry_over.REASONS)
def test_a_key_checklist_only_the_copy_has_comes_back_with_it(install, db, why):
    """After a restore for a loss or a break-in. What an undo brings back is today's."""
    key_checklist.start(db, key_checklist.SERVER, "boss")
    db.execute(
        "INSERT INTO key_replacement_steps"
        " SELECT id, 'ssh', 'done', '2026-01-02T00:00:00Z', 'boss' FROM key_replacements"
    )
    name = install.backup()
    db.execute("DELETE FROM key_replacements")
    install.restore(name, why)
    now = key_checklist.current(install.db)
    assert (now is None) == (why == carry_over.UNDO)
    if now:
        assert install.names("SELECT step FROM key_replacement_steps") == ["ssh"]


@pytest.mark.parametrize("why", carry_over.REASONS)
def test_a_key_checklist_finished_since_stays_finished(install, db, why):
    key_checklist.start(db, key_checklist.SERVER, "boss")
    name = install.backup()
    db.execute("UPDATE key_replacements SET finished_at = 'x', finished_by = 'boss'")
    install.restore(name, why)
    assert key_checklist.current(install.db) is None
    assert install.names("SELECT finished_by FROM key_replacements") == ["boss"]


def _everything_but_tasks(db) -> list[str]:
    return [line for line in db.iterdump() if '"tasks"' not in line and '"sqlite_sequence"' not in line]


def test_what_would_be_lost_is_said_first_and_nothing_is_changed(install, db, two_tenants):
    name = install.backup()
    store.create_tenant(db, "New since", "33333333-3333-3333-3333-333333333333", None)
    db.execute("DELETE FROM tenants WHERE id = ?", (two_tenants[1],))
    make_user(db, "newcomer")
    before = _everything_but_tasks(db)
    restoring.look_into(db, name, carry_over.LOST, "boss")
    task = tasks.claim_next(db)
    result = restoring._look(tasks.TaskContext(None, db, install.vault, install.own, task, json.loads(task["payload"])))
    assert result["deleted"] == [{"id": two_tenants[1], "name": "Bravo Inc"}] and result["clients"] == 2
    assert "1 client added: New since" in result["lost"] and "1 account" in result["lost"]
    assert _everything_but_tasks(db) == before
    assert not gate.closed(install.cfg.data_dir) and not list(backup_copies.folder(install.cfg).glob("pre-restore*"))


@pytest.mark.parametrize("swapped", [False, True])
def test_a_worker_that_dies_part_way_finds_out_at_its_next_start(install, db, monkeypatch, swapped):
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Before')")
    name = install.backup()
    db.execute("UPDATE settings SET value = 'After' WHERE key = 'brand_name'")
    swap = restoring._swap

    def dies(conn, plain):
        if swapped:
            swap(conn, plain)
        raise KeyboardInterrupt

    monkeypatch.setattr(restoring, "_swap", dies)
    restoring.ask(install.cfg, name, carry_over.LOST, "boss")
    with pytest.raises(KeyboardInterrupt):
        install.start()
    assert gate.RESTORE in gate.closed(install.cfg.data_dir)
    assert install.start() is False
    outcome = restoring.read(install.cfg.data_dir)
    assert outcome["state"] == ("done" if swapped else "failed")
    assert install.value("SELECT value FROM settings WHERE key = 'brand_name'") == ("Before" if swapped else "After")
    assert not gate.closed(install.cfg.data_dir)
    # Emails wait for somebody to look over what was restored, and for nobody when nothing was.
    assert gate.holding(install.cfg.data_dir) is swapped


def test_a_restore_that_fails_leaves_the_hold_of_the_one_before_it(install, db, monkeypatch):
    name = install.backup()
    assert install.restore(name)["state"] == "done"

    def dies(conn, plain):
        raise KeyboardInterrupt

    monkeypatch.setattr(restoring, "_swap", dies)
    restoring.ask(install.cfg, name, carry_over.LOST, "boss")
    with pytest.raises(KeyboardInterrupt):
        install.start()
    install.start()
    assert restoring.read(install.cfg.data_dir)["state"] == "failed" and gate.holding(install.cfg.data_dir)


def test_who_sees_a_client_that_comes_back_is_said(install, db, two_tenants):
    for person in ("helper", "taken off", "disabled"):
        make_user(db, person, role="analyst", tenants=two_tenants)
    db.execute("UPDATE users SET disabled = 1 WHERE username = 'disabled'")
    name = install.backup()
    taken_off = install.user("taken off")["id"]
    db.execute("DELETE FROM user_tenants WHERE tenant_id = ? AND user_id = ?", (two_tenants[1], taken_off))
    db.execute("DELETE FROM tenants WHERE id = ?", (two_tenants[1],))
    assert install.restore(name)["said"]["came_back"] == []
    db.execute("DELETE FROM tenants WHERE id = ?", (two_tenants[1],))
    said = install.restore(name, bring_back=(two_tenants[1],))["said"]
    assert said["came_back"] == [{"client": "Bravo Inc", "people": ["helper", "taken off"]}]


def test_a_copy_from_before_the_keys_changed_is_refused(install, db):
    db.execute("INSERT INTO settings (key, value) VALUES ('totp_key_enc', ?)", (install.vault.encrypt("x"),))
    from officesentry.__main__ import ENCRYPTED_SETTINGS

    db.execute("UPDATE settings SET key = ? WHERE key = 'totp_key_enc'", (ENCRYPTED_SETTINGS[0],))
    name = install.backup()
    from cryptography.fernet import Fernet

    install.vault = Vault([Fernet.generate_key().decode()], tenant_keys.read(install.own))
    outcome = install.restore(name)
    assert outcome["state"] == "failed" and "keys this server no longer has" in outcome["error"]


def test_a_request_nobody_took_up_isnt_done_later(install, db):
    name = install.backup()
    restoring.ask(install.cfg, name, carry_over.LOST, "boss")
    found = restoring.read(install.cfg.data_dir) | {"asked_at": "2026-12-01T00:00:00Z"}
    (install.cfg.data_dir / restoring.FILE).write_text(json.dumps(found), encoding="utf-8")
    assert not restoring.busy(install.cfg.data_dir) and install.start() is False
    assert "wasn't running" in restoring.read(install.cfg.data_dir)["error"]


def test_a_restore_by_command_ends_what_the_page_asked_for_and_reuses_no_clients_number(install, db, capsys):
    name = install.backup()
    newer = store.create_tenant(db, "Added since", "33333333-3333-3333-3333-333333333333", None)
    restoring.ask(install.cfg, name, carry_over.LOST, "boss")
    args = type("Args", (), {"file": str(backup_copies.folder(install.cfg) / name), "force": False, "unsigned": False})
    with pytest.raises(SystemExit, match="under way"):
        cli.cmd_restore(args, install.own)
    with pytest.raises(SystemExit, match="being restored"):
        cli.cmd_rotate_keys(type("Args", (), {"new": False}), install.own)
    args.force = True
    db.close()
    cli.cmd_restore(args, install.own)
    assert restoring.read(install.cfg.data_dir) == {} and not gate.closed(install.cfg.data_dir)
    with closing(connect(install.cfg.db_path)) as conn:
        assert store.create_tenant(conn, "Another", "44444444-4444-4444-4444-444444444444", None) == newer + 1


def test_a_copy_from_an_older_version_is_upgraded_as_its_restored(install, db, monkeypatch, tmp_path):
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Before')")
    name = install.backup()
    newer = tmp_path / "migrations"
    shutil.copytree(db_module.MIGRATIONS_DIR, newer)
    (newer / "9999_added_since.sql").write_text("CREATE TABLE added_since (id INTEGER PRIMARY KEY);", encoding="utf-8")
    monkeypatch.setattr(db_module, "MIGRATIONS_DIR", newer)
    db_module.migrate(db)  # the release after the copy
    db.execute("UPDATE settings SET value = 'After' WHERE key = 'brand_name'")
    assert install.restore(name)["state"] == "done"
    assert install.value("SELECT value FROM settings WHERE key = 'brand_name'") == "Before"
    assert install.value("SELECT COUNT(*) FROM added_since") == 0
    assert install.value("PRAGMA user_version") == 9999


def test_a_restore_from_the_cloud_names_the_history_that_didnt_come_back(cloud, db):  # noqa: F811
    make_user(db, "boss")
    assert cloud.night() == []
    (copy,) = cloud.state["copies"]
    (backup_copies.folder(cloud.cfg) / copy["name"]).unlink()
    files = cloud.cfg.data_dir / "events" / "signins"
    # The copy has November. The logs were read from September, and the server has lost October.
    shutil.copy(files / "2026-11.db", files / "2026-09.db")
    since, to = (int(datetime(2026, m, 1, tzinfo=UTC).timestamp()) for m in (9, 12))
    tenant = db.execute("SELECT id FROM tenants").fetchone()[0]
    events.save_coverage(db, tenant, events.Coverage("signins", since, to))
    restoring.ask(cloud.cfg, copy["name"], carry_over.LOST, "boss")
    with closing(connect(cloud.cfg.db_path)) as conn:
        assert restoring.at_start(conn, cloud.own, cloud.vault) is True
    said = restoring.read(cloud.cfg.data_dir)["said"]
    assert said["history_missing"] == "sign-ins for October 2026"


def test_a_copy_thats_only_in_the_cloud_is_fetched_and_restored(cloud, db):  # noqa: F811
    make_user(db, "boss")
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Before')")
    assert cloud.night() == []
    (copy,) = cloud.state["copies"]
    (backup_copies.folder(cloud.cfg) / copy["name"]).unlink()  # gone from the server
    history = cloud.cfg.data_dir / "events" / "signins" / "2026-11.db"
    history.unlink()
    db.execute("UPDATE settings SET value = 'After' WHERE key = 'brand_name'")
    restoring.ask(cloud.cfg, copy["name"], carry_over.LOST, "boss")
    for started in (True, False):
        with closing(connect(cloud.cfg.db_path)) as conn:
            assert restoring.at_start(conn, cloud.own, cloud.vault) is started
    outcome = restoring.read(cloud.cfg.data_dir)
    assert outcome["state"] == "done", outcome
    assert db.execute("SELECT value FROM settings WHERE key = 'brand_name'").fetchone()[0] == "Before"
    assert history.exists()  # the month of activity history came back with it
    # Cloud backups go on to where they went, and the copy is still listed.
    assert cloud_backups.destination(db)["bucket"] == "backups" and len(cloud.state["copies"]) == 1


def test_no_restore_starts_during_an_update(install, db, monkeypatch):
    name = install.backup()
    monkeypatch.setattr(restoring, "updating", lambda data_dir: True)
    with pytest.raises(restoring.Problem, match="being updated"):
        restoring.ask(install.cfg, name, carry_over.LOST, "boss")
    assert restoring.read(install.cfg.data_dir) == {} and not gate.closed(install.cfg.data_dir)


def test_no_update_starts_during_a_restore(install, db, monkeypatch):
    """The updater runs on its own and reads the restore's note."""
    name, seen = install.backup(), []

    def held_up() -> bool:
        return updates.restore_under_way(install.cfg.data_dir, datetime.now(UTC))

    ready = restoring._ready

    def while_running(*args, **kwargs):
        seen.append(held_up())
        return ready(*args, **kwargs)

    monkeypatch.setattr(restoring, "_ready", while_running)
    restoring.ask(install.cfg, name, carry_over.LOST, "boss")
    assert held_up() and restoring.busy(install.cfg.data_dir)
    assert install.start() and held_up()  # the new database is in place, and the worker starts again on it
    install.start()
    assert seen == [True] and restoring.read(install.cfg.data_dir)["state"] == "done" and not held_up()


def test_a_worker_key_lost_since_the_copy_doesnt_matter_because_certificates_are_todays(install, db, two_tenants):
    name = install.backup()
    sealed_then = db.execute("SELECT key_enc FROM app_connections").fetchone()[0]
    # tenant-keys.json was lost, and the app got a new certificate under a new key (tenant-keys --lost).
    tenant_keys.write_file(install.own.tenant_keys_file, [tenant_keys.new_key()])
    install.vault = Vault(install.cfg.encryption_keys, tenant_keys.read(install.own))
    db.execute("UPDATE app_connections SET key_enc = ?", (install.vault.encrypt("a new private key"),))
    tenant_keys.seal_everything(db, install.vault)
    sealed_now = db.execute("SELECT key_enc FROM app_connections").fetchone()[0]
    assert tenant_keys.sealed_to(sealed_now) != tenant_keys.sealed_to(sealed_then)
    assert install.restore(name)["state"] == "done"
    assert install.value("SELECT key_enc FROM app_connections") == sealed_now
    assert tenant_keys.missing(install.db, install.vault.tenant_keys) == []


@pytest.mark.parametrize("why", [carry_over.LOST, carry_over.BROKE_IN, carry_over.UNDO])
@pytest.mark.parametrize(("was", "now"), [(True, False), (False, True)])
def test_the_copy_of_the_activity_log_goes_on_where_it_was(cloud, monkeypatch, tmp_path, capsys, why, was, now):  # noqa: F811
    """The log is always today's, so nothing already copied goes again. After a break-in it's copied if the backup or
    today says so. Otherwise it's as today. (Here undoing may bring back what an intruder left: ``over_break_in``.)"""
    cloud.own.is_worker = True
    make_user(cloud.db, "boss")
    log = Log(cloud, tmp_path, monkeypatch, capsys)
    cloud.night()
    log.switch()
    log.minute()
    cloud_log.switch(cloud.db, was)
    install = Install(cloud.cfg, cloud.db, monkeypatch, cloud.own)
    name = install.backup()
    if now != was:
        log.switch(now)
    log.write("since")
    log.minute()
    assert install.restore(name, why)["state"] == "done"
    assert cloud_log.wanted(cloud.db) is (now or why == carry_over.BROKE_IN)
    log.minute()
    if cloud_log.wanted(cloud.db):
        copied = [a for a, _ in log.sent()]
        # Turned off and back on by the restore, it goes again from when it was turned off.
        assert copied.count("since") == (1 if now else 2) and "backup_restored" in copied
        assert "already copied" not in log.told()


@pytest.mark.parametrize("why", [carry_over.LOST, carry_over.BROKE_IN, carry_over.UNDO])
def test_what_one_client_keeps_private_stays_private(install, db, two_tenants, why):
    """Numbers part-hidden and links stopped since the copy for one client don't show or open again."""
    alpha, bravo = two_tenants
    phone_numbers.save_full(db, True)
    client_settings.save(db, bravo, phone_numbers.FULL_KEY, "1", "boss")
    name = install.backup()
    client_settings.save(db, alpha, phone_numbers.FULL_KEY, "0", "boss")
    client_settings.save(db, alpha, client_settings.SHARE_KEY, "off", "boss")
    phone_numbers.save_full(db, False)
    client_settings.clear(db, bravo, phone_numbers.FULL_KEY)
    assert install.restore(name, why)["state"] == "done"
    assert phone_numbers.in_full(db, two_tenants) == set()
    assert share_links.left_out(db, alpha) and not share_links.left_out(db, bravo)


@pytest.mark.parametrize("before", [None, "tenant,admins"])
def test_what_was_left_out_of_one_clients_record_stays_out(install, db, two_tenants, before):
    alpha, _ = two_tenants
    if before:
        client_settings.save(db, alpha, client_settings.PARTS_KEY, before, "boss")
    name = install.backup()
    client_settings.save(db, alpha, client_settings.PARTS_KEY, "tenant", "boss")
    assert install.restore(name)["state"] == "done"
    assert client_settings.own(db, alpha, (client_settings.PARTS_KEY,)) == {client_settings.PARTS_KEY: "tenant"}


def test_a_clients_own_queue_isnt_brought_back_from_another_account(install, db, two_tenants):
    alpha, bravo = two_tenants
    client_settings.save(db, alpha, "autotask.queue", "8", "boss")
    name = install.backup()
    client_settings.clear(db, alpha, "autotask.queue")
    client_settings.save(db, bravo, "autotask.queue", "9", "boss")
    assert install.restore(name)["state"] == "done"
    assert client_settings.every(db, ("autotask.queue",)) == {bravo: {"autotask.queue": "9"}}
