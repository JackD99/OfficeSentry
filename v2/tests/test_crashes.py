"""Office Sentry stopped part way through something: what was under way carries on, no email goes twice, and no
alert is lost.

The first half kills a real worker process at a chosen moment (``tests/crashing.py``) and starts it again. The
second half is about an email nobody can say arrived."""

import json
import shutil
import signal
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import requests
import responses

from officesentry import (
    alerts,
    autotask,
    carry_over,
    delivery,
    findings,
    mailer,
    month_end,
    once,
    store,
    tasks,
    worker,
)
from officesentry import db as database
from officesentry.certs import generate_certificate
from officesentry.config import load_config
from officesentry.crypto import Vault
from officesentry.db import connect, migrate
from tests import crashing
from tests.conftest import approve, had_reports, login, make_user
from tests.seed import seed_tenant
from tests.test_check_updates import _before_the_upgrade
from tests.test_email import (  # noqa: F401 (autouse fixture)
    FakeSMTP,
    _collected,
    _configure,
    _row,
    _schedule,
    _smtp_ready,
    fake_smtp,
    sends,
)
from tests.test_month_end import _plan, work

LONG_AGO = "2026-01-01T00:00:00Z"


# -- A worker killed -----------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def install(tmp_path_factory):
    """A client nothing was collected for yet, with everything that leaves the server set up: a webhook, an alert
    email to the team and a monthly report to the client's contact, due at once."""
    folder = tmp_path_factory.mktemp("crash") / "data"
    cfg = load_config(data_dir=folder, testing=True, secure_cookies=False, require_mfa="off", backup_cron="")
    db = connect(cfg.db_path)
    migrate(db)
    vault = Vault(cfg.encryption_keys)
    app_id = "11111111-2222-3333-4444-555555555555"
    connection = store.create_connection(db, vault, "Test app", generate_certificate("test"), client_id=app_id)
    alpha = store.create_tenant(db, "Alpha Ltd", "alpha.onmicrosoft.com", connection)
    db.execute("UPDATE tenants SET consented_at = ?", (LONG_AGO,))
    settings = {
        "brand_name": "Harbour IT",  # a client's first report waits for it
        "smtp_host": "smtp.example.com",
        "smtp_from": "reports@msp.example",
        "smtp_security": "none",
        "alerts.enabled": "1",
        "alerts.format": "generic",
        "alerts.url_enc": vault.encrypt("https://hooks.example.com/x"),
        "alerts.on_reports": "1",
    }
    db.executemany("INSERT INTO settings (key, value) VALUES (?, ?)", settings.items())
    team = delivery.add_contact(db, None, "Team", "team@msp.example")
    ann = delivery.add_contact(db, alpha, "Ann", "ann@alpha.example")
    alert = db.execute(
        "INSERT INTO email_alerts (tenant_id, min_severity, created_at) VALUES (NULL, 'high', ?)", (LONG_AGO,)
    ).lastrowid
    delivery.set_recipients(db, "alert", alert, [team])
    report = db.execute(
        "INSERT INTO email_schedules (kind, tenant_id, reports, include_xlsx, frequency, day_of_month, hour, timezone,"
        " created_at) VALUES ('report', ?, '[\"review\"]', 0, 'monthly', 1, 0, 'UTC', ?)",
        (alpha, LONG_AGO),
    ).lastrowid
    delivery.set_recipients(db, "schedule", report, [ann])
    # A client's very first findings aren't emailed, so it has had one before.
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen,"
        " resolved_at) VALUES (?, 'old_check', 'o', 'low', 'Old', '', ?, ?, ?)",
        (alpha, LONG_AGO, LONG_AGO, LONG_AGO),
    )
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    return folder


@pytest.fixture
def crash(install, tmp_path):
    return Crash(shutil.copytree(install, tmp_path / "data"))


class Crash:
    def __init__(self, folder):
        self.folder = folder
        self.cfg = load_config(data_dir=folder, testing=True, secure_cookies=False, require_mfa="off", backup_cron="")

    def __call__(self, kill: str, rounds: int = 2) -> None:
        """Kill the worker at ``kill``, then let another do ``rounds`` rounds once the dead one's leases have run
        out."""
        assert crashing.run(self.folder, kill) == -signal.SIGKILL, "it never got to " + kill
        self.carry_on(rounds)

    def carry_on(self, rounds: int = 1) -> None:
        for _ in range(rounds):
            with connect(self.cfg.db_path) as db:
                db.execute("UPDATE runs SET lease_until = ? WHERE lease_until IS NOT NULL", (LONG_AGO,))
                db.execute("UPDATE tasks SET lease_until = ? WHERE lease_until IS NOT NULL", (LONG_AGO,))
                db.execute("UPDATE once SET at = ? WHERE state = 'started'", (LONG_AGO,))
                soon = (datetime.now(UTC) - timedelta(minutes=1)).strftime(store.ISO)
                db.execute("UPDATE runs SET retry_at = ? WHERE retry_at IS NOT NULL", (soon,))
            db.close()
            assert crashing.run(self.folder) == 0

    def rows(self, sql: str) -> list[tuple]:
        db = connect(self.cfg.db_path)
        try:
            return [tuple(r) for r in db.execute(sql)]
        finally:
            db.close()

    def mail(self, to: str) -> int:
        return sum(to in m["to"] for m in crashing.sent(self.folder, "mail"))

    def posts(self, event: str) -> int:
        return sum(p["event"] == event for p in crashing.sent(self.folder, "post"))

    def nothing_left(self) -> None:
        assert self.rows("SELECT id FROM runs WHERE status IN ('queued', 'running') OR follow_up > 0") == []
        assert self.rows("SELECT id FROM tasks WHERE status IN ('queued', 'running')") == []
        assert self.rows("SELECT id FROM finding_alerts") == []
        assert self.rows("SELECT key FROM once WHERE state = 'started'") == []


REPORT, TEAM = "ann@alpha.example", "team@msp.example"


@pytest.mark.parametrize(
    ("kill", "posts"),
    [
        ("officesentry.findings:sync:before:1", 1),
        ("officesentry.findings:sync:after:1", 1),
        ("officesentry.alerts:_deliver_to:after:1", 1),
        ("officesentry.alerts:post:after:1", 2),  # nothing can say the webhook took it, and a repeat beats a miss
        ("officesentry.delivery:send_alert:before:1", 1),
        ("officesentry.store:followed_up:before:4", 1),
        ("officesentry.precomputed:refresh:before:1", 1),
        ("officesentry.retention:apply:before:1", 1),
    ],
)
def test_a_worker_killed_around_the_findings_still_alerts_on_them_once(crash, kill, posts):
    if "precomputed" in kill:
        kill = kill.replace("officesentry.precomputed", "officesentry.reports.precomputed")
    crash(kill)
    assert crash.mail(TEAM) == 1 and crash.posts("findings.new") == posts
    assert crash.mail(REPORT) == 1 and crash.posts("report.ready") == 1
    assert crash.rows("SELECT COUNT(*) FROM findings WHERE rule_key <> 'old_check'")[0][0] > 0
    crash.nothing_left()


def test_a_worker_killed_after_the_alert_email_went_says_it_isnt_confirmed(crash):
    crash("officesentry.mailer:send:after:1")
    assert crash.mail(TEAM) == 1 and crash.mail(REPORT) == 1
    status, error, to, retry_at = crash.rows(
        "SELECT status, error, recipients, retry_at FROM email_deliveries WHERE kind = 'alert'"
    )[0]
    assert status == "failed" and mailer.not_confirmed(error) and to == TEAM and retry_at is None
    crash.nothing_left()


@pytest.mark.parametrize(
    ("kill", "went"),
    [
        ("officesentry.mailer:send:before:2", 1),  # not handed over yet: simply sent by the next worker
        ("officesentry.once:start:after:3", 0),  # about to be: may have gone, as far as anyone can tell
        ("officesentry.mailer:send:after:2", 1),
        ("officesentry.alerts:report_ready:before:1", 1),
        ("officesentry.tasks:finish:before:2", 1),
    ],
)
def test_a_report_email_never_goes_twice(crash, kill, went):
    with closing(connect(crash.cfg.db_path)) as db:
        had_reports(db)  # a first one waits for the collection, so it would go a round later
    crash(kill, rounds=3)
    assert crash.mail(REPORT) == went and crash.mail(TEAM) == 1
    status, error, to = crash.rows("SELECT status, error, recipients FROM email_deliveries WHERE kind = 'report'")[-1]
    sure = "once" not in kill and "send:after" not in kill
    assert (status == "sent") is sure and mailer.not_confirmed(error) is not sure and to == REPORT
    assert crash.posts("report.ready") == int(sure)
    assert crash.rows("SELECT last_status FROM email_schedules") == [("sent" if sure else "failed",)]
    crash.nothing_left()


@pytest.mark.parametrize(
    ("kill", "went", "posts"),
    [
        ("officesentry.month_end:freeze:after:1", 1, 1),
        ("officesentry.delivery:send_frozen:before:1", 1, 1),
        ("officesentry.mailer:send:after:2", 1, 0),
        ("officesentry.delivery:send_frozen:after:1", 1, 1),
        ("officesentry.alerts:report_ready:after:1", 1, 1),
    ],
)
def test_an_approved_month_never_goes_twice(crash, kill, went, posts):
    with closing(connect(crash.cfg.db_path)) as db:
        db.execute("DELETE FROM email_schedules")
        plan = dict.fromkeys(month_end.PLAN_COLUMNS, "") | {
            "name": "Monthly",
            "reports": ["review"],
            "include_xlsx": 0,
            "day_of_month": 1,
            "hour": 0,
            "mode": "approval",
            "delivery": "email",
            "bcc_team": 0,
        }
        plan_id = month_end.save_plan(db, plan, "admin")
        month_end.apply_plan(db, month_end.get_plan(db, plan_id), [1], "admin", "UTC")
        period = month_end.current_period("UTC")
        month_end.queue_approval(db, store.get_tenant(db, 1), period, "admin")
    crash(kill)
    assert crash.mail(REPORT) == went and crash.posts("report.ready") == posts
    state, error = crash.rows("SELECT state, error FROM report_reviews")[0]
    assert state == ("sent" if posts else "approved") and mailer.not_confirmed(error) is not bool(posts)
    assert crash.rows("SELECT COUNT(DISTINCT version) FROM issued_reports") == [(1,)]
    [(source, facts)] = crash.rows("SELECT source, facts FROM first_reports")  # it was the client's first
    assert source == "sent" and json.loads(facts)["failing"]
    crash.nothing_left()


def test_what_follows_a_run_isnt_tried_for_ever(crash):
    """Something in it may be what stops the worker."""
    kill = "officesentry.findings:sync:before:1"
    assert crashing.run(crash.folder, kill) == -signal.SIGKILL
    for _ in range(store.FOLLOW_UP_TRIES):
        with connect(crash.cfg.db_path) as db:
            db.execute("UPDATE runs SET lease_until = ? WHERE lease_until IS NOT NULL", (LONG_AGO,))
        db.close()
        crashing.run(crash.folder, kill)
    crash.carry_on()
    crash.nothing_left()


# -- What a run leaves behind --------------------------------------------------------------------------------------


def _finished(db, tenant_id, follow_up=True) -> int:
    run_id = store.enqueue_run(db, tenant_id, "users")
    store.claim_next_run(db)
    store.finish_run(db, run_id, "succeeded", follow_up=follow_up)
    return run_id


def test_a_finished_run_is_taken_over_only_when_its_worker_has_gone(db, two_tenants):
    run_id = _finished(db, two_tenants[0])
    assert store.claim_follow_up(db) is None  # its worker is on it
    later = datetime.now(UTC) + store.LEASE + timedelta(minutes=1)
    store.renew_run_leases(db, [run_id], later)
    assert store.claim_follow_up(db, later) is None
    later += store.LEASE + timedelta(minutes=1)
    assert store.claim_follow_up(db, later)["id"] == run_id
    assert store.claim_follow_up(db, later) is None  # one worker takes it
    store.followed_up(db, run_id)
    assert store.claim_follow_up(db, later + timedelta(days=1)) is None


def test_a_worker_that_dies_collecting_leaves_the_findings_to_the_next(db, two_tenants):
    run_id = store.enqueue_run(db, two_tenants[0], "users")
    store.claim_next_run(db)
    later = datetime.now(UTC) + store.LEASE + timedelta(minutes=1)
    assert store.expire_run_leases(db, later) == 1
    assert store.claim_follow_up(db, later)["id"] == run_id


def test_the_upgrade_sends_nothing_for_what_was_there_before(tmp_path, monkeypatch):
    """Findings and runs from the release before aren't alerted on."""
    files = database.migration_files()
    with closing(connect(tmp_path / "old.db")) as old:
        with monkeypatch.context() as m:
            m.setattr(database, "migration_files", lambda: [f for f in files if f[0] < 71])
            m.setattr(database, "latest_version", lambda: 70)
            migrate(old, backup=False)
        tenant = old.execute(
            "INSERT INTO tenants (name, tenant_ref, created_at) VALUES ('A', 'a.example', ?)", (LONG_AGO,)
        ).lastrowid
        old.execute(
            "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
            " VALUES (?, 'users', 'succeeded', 'schedule', ?, ?)",
            (tenant, LONG_AGO, LONG_AGO),
        )
        old.execute(
            "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
            " VALUES (?, 'old_check', 'o', 'critical', 'Old', '', ?, ?)",
            (tenant, LONG_AGO, LONG_AGO),
        )
        migrate(old, backup=False)
        assert store.claim_follow_up(old) is None
        assert findings.unsent_alerts(old, tenant) == []


def test_what_a_changed_check_opens_stays_quiet_after_a_crash_too(db, two_tenants, vault, monkeypatch):
    """An upgrade's first look with a changed check isn't news, so there's nothing to send, now or later."""
    alpha, _ = two_tenants
    _before_the_upgrade(db, alpha)
    told = []
    monkeypatch.setattr(worker.alerts, "after_sync", lambda *args: told.append(args))
    worker._sync(db, store.get_tenant(db, alpha), 1, alerts.Alerting("https://portal.example", vault))
    assert db.execute("SELECT COUNT(*) FROM findings WHERE check_update = 'opened'").fetchone()[0] == 1
    assert told == [] and findings.unsent_alerts(db, alpha) == []


def test_a_clean_up_that_stopped_has_the_stored_figures_rebuilt(db, cfg, two_tenants, monkeypatch):
    """What it deleted may be what they were worked out from, and the next clean-up finds nothing to delete."""
    asked = []
    monkeypatch.setattr(worker.precomputed, "queue_all", lambda conn, rebuild=False: asked.append(rebuild))
    worker._daily(db, cfg)
    assert asked == [False] and once.state(db, worker.CLEAN_UP) is None

    def deletes_then_dies(conn, cfg):
        raise Killed

    with monkeypatch.context() as m:
        m.setattr(worker, "prune", deletes_then_dies)
        with pytest.raises(Killed):
            worker._daily(db, cfg)
    worker._daily(db, cfg)
    worker._daily(db, cfg)
    assert asked == [False, True, False]


def test_a_restore_forgets_what_the_copy_was_in_the_middle_of(db, two_tenants, tmp_path):
    """It was done, and its emails and alerts sent, after the copy was made."""
    run_id = _finished(db, two_tenants[0])
    db.execute("INSERT INTO finding_alerts (tenant_id, finding_ids, created_at) VALUES (?, '[1]', ?)", (1, LONG_AGO))
    once.start(db, "report:1:2026-12")
    live = connect(tmp_path / "live.db")
    migrate(live)
    live.close()
    db.execute("ATTACH ? AS today", (str(tmp_path / "live.db"),))
    carry_over._nothing_twice(db)
    db.execute("DETACH today")
    assert _row(db, "runs", run_id)["follow_up"] == 0 and _row(db, "runs", run_id)["lease_until"] is None
    assert not db.execute("SELECT 1 FROM finding_alerts UNION ALL SELECT 1 FROM once").fetchall()


def test_steps_are_forgotten_after_a_month(db):
    once.done(db, "new")
    once.done(db, "old")
    once.start(db, "unsettled")
    db.execute("UPDATE once SET at = ? WHERE key <> 'new'", (LONG_AGO,))
    assert once.prune(db) == 1
    assert [once.state(db, k) for k in ("new", "old", "unsettled")] == [once.DONE, None, once.STARTED]


def test_an_interrupted_ticket_is_tried_again(db, two_tenants):
    """The row is written before Autotask is asked, so a worker that stops there leaves a ticket due a retry."""
    message = alerts.Message("findings.new", "T", "", "", dict(store.get_tenant(db, two_tenants[0])), [], key="k")
    ticket_id = autotask._record(db, message, {"title": "T", "companyID": 1}, datetime.now(UTC))
    ticket = _row(db, "autotask_tickets", ticket_id)
    assert ticket["retry_at"] > database.utcnow() and ticket["error"] is None


# -- An email nobody can say arrived -------------------------------------------------------------------------------


class Killed(BaseException):
    """The process went, at the moment the mail server had taken the email."""


@pytest.fixture
def dies_sending(monkeypatch):
    real = FakeSMTP.send_message

    def send_message(self, *args, **kwargs):
        real(self, *args, **kwargs)
        raise Killed

    with monkeypatch.context() as m:
        m.setattr(FakeSMTP, "send_message", send_message)
        yield m


def _month(client, db, alpha, **plan):
    make_user(db, "admin")
    login(client, "admin")
    _smtp_ready(db)
    _collected(db, alpha)
    delivery.add_contact(db, alpha, "IT", "it@alpha.com")
    assert _plan(client, [alpha], include_xlsx="", **plan).status_code == 302
    return month_end.current_period("UTC")


def _interrupted_approval(client, db, alpha, dies_sending) -> str:
    period = _month(client, db, alpha, mode="approval")
    approve(client, f"/reporting/{period}/{alpha}/approve")
    with pytest.raises(Killed):
        work(client)
    dies_sending.undo()
    tasks.expire_leases(db, datetime.now(UTC) + store.LEASE + timedelta(minutes=1))
    assert work(client) == 1
    assert len(sends()) == 1 and month_end.state_of(db, alpha, period) == "approved"
    return period


def test_an_approved_month_interrupted_while_sending_waits_for_a_person(client, db, two_tenants, dies_sending):
    alpha, _ = two_tenants
    period = _interrupted_approval(client, db, alpha, dies_sending)
    page = client.get(f"/reporting/{period}/{alpha}").get_data(as_text=True)
    assert "Approved, but the email may not have arrived." in page and "Not confirmed: Office Sentry stopped" in page
    assert "It arrived" in page and "Send again" in page
    queue = client.get(f"/reporting/{period}").get_data(as_text=True)
    assert "Not confirmed" in queue and f'name="tenants" value="{alpha}"' not in queue
    # Approving everything ticked doesn't send it either: it's looked at on its own page.
    approve(client, f"/reporting/{period}/approve", data={"tenants": [str(alpha)]})
    assert work(client) == 0 and len(sends()) == 1

    page = client.post(f"/reporting/{period}/{alpha}/arrived", follow_redirects=True).get_data(as_text=True)
    assert "Marked as sent." in page and "may not have arrived" not in page
    assert month_end.state_of(db, alpha, period) == "sent" and len(sends()) == 1
    assert {f["recipients"] for f in db.execute("SELECT recipients FROM issued_reports")} == {"it@alpha.com"}
    schedule = db.execute("SELECT last_period, last_status FROM email_schedules").fetchone()
    assert tuple(schedule) == (period, "sent")


def test_the_history_names_who_the_unconfirmed_email_was_for(client, db, two_tenants, dies_sending):
    alpha, _ = two_tenants
    period = _interrupted_approval(client, db, alpha, dies_sending)
    failed = dict(db.execute("SELECT * FROM email_deliveries WHERE status = 'failed'").fetchone())
    later = failed | {"id": None, "recipients": "someone.else@alpha.com", "error": "connection refused"}
    db.execute(  # another of the client's schedules fails afterwards
        f"INSERT INTO email_deliveries ({', '.join(later)}) VALUES ({', '.join('?' * len(later))})", [*later.values()]
    )
    client.post(f"/reporting/{period}/{alpha}/arrived")
    assert month_end.state_of(db, alpha, period) == "sent"
    assert {f["recipients"] for f in db.execute("SELECT recipients FROM issued_reports")} == {"it@alpha.com"}


def test_a_person_can_send_the_month_again(client, db, two_tenants, dies_sending):
    alpha, _ = two_tenants
    period = _interrupted_approval(client, db, alpha, dies_sending)
    client.post(f"/reporting/{period}/{alpha}/send")
    assert work(client) == 1
    assert len(sends()) == 2 and month_end.state_of(db, alpha, period) == "sent"
    client.post(f"/reporting/{period}/{alpha}/arrived")  # an old page: nothing is waiting to be confirmed
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'report_arrived'").fetchone()[0] == 0


def test_a_month_whose_email_was_refused_cant_be_marked_as_arrived(client, db, two_tenants):
    alpha, _ = two_tenants
    period = _month(client, db, alpha, mode="approval")
    FakeSMTP.fail_with = OSError("connection refused")
    approve(client, f"/reporting/{period}/{alpha}/approve")
    work(client)
    page = client.get(f"/reporting/{period}/{alpha}").get_data(as_text=True)
    assert "the email didn't send" in page.replace("&#39;", "'") and "It arrived" not in page
    client.post(f"/reporting/{period}/{alpha}/arrived")
    assert month_end.state_of(db, alpha, period) == "approved"


def test_a_portal_that_stops_while_sending_doesnt_send_it_from_the_timer(
    client, app, db, two_tenants, vault, cfg, dies_sending
):
    alpha, _ = two_tenants
    make_user(db, "admin")
    login(client, "admin")
    _smtp_ready(db)
    _collected(db, alpha)
    sid = _schedule(db, alpha, [delivery.add_contact(db, alpha, "", "a@x.com")], hour=0)
    with pytest.raises(Killed):
        client.post(f"/schedules/{sid}/send", data={"from": "preview"})
    dies_sending.undo()
    assert len(sends()) == 1
    page = client.post(f"/schedules/{sid}/send", data={"from": "preview"}, follow_redirects=True).get_data(as_text=True)
    assert "being sent right now" in page and len(sends()) == 1  # for all it knows, someone else is at it

    db.execute("UPDATE once SET at = ?", (LONG_AGO,))
    db.execute("UPDATE tenants SET connection_id = NULL")
    db.execute("UPDATE email_schedules SET created_at = ?, last_period = NULL", (LONG_AGO,))
    delivery.tick(app, db, vault, cfg)
    delivery.tick(app, db, vault, cfg, datetime.now(UTC) + timedelta(hours=3))
    assert len(sends()) == 1
    failed = db.execute("SELECT * FROM email_deliveries ORDER BY id DESC").fetchone()
    assert mailer.not_confirmed(failed["error"]) and failed["recipients"] == "a@x.com"
    page = client.get(f"/tenants/{alpha}/schedules").get_data(as_text=True)
    assert "Not confirmed" in page and "email may not have arrived" in page

    client.post(f"/deliveries/{failed['id']}/retry")  # a person decides
    assert len(sends()) == 2 and _row(db, "email_schedules", sid)["last_status"] == "sent"


def test_a_mail_server_that_drops_the_connection_before_answering(client, app, db, two_tenants, vault, cfg):
    alpha, _ = two_tenants
    _smtp_ready(db)
    _collected(db, alpha)
    db.execute("UPDATE tenants SET connection_id = NULL")
    sid = _schedule(db, alpha, [delivery.add_contact(db, alpha, "", "a@x.com")], hour=8)
    now = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)
    FakeSMTP.lost = True
    delivery.tick(app, db, vault, cfg, now)
    FakeSMTP.lost = False
    for hours in (1, 2, 24):
        delivery.tick(app, db, vault, cfg, now + timedelta(hours=hours))
    assert len(sends()) == 1
    row = db.execute("SELECT * FROM email_deliveries").fetchall()
    assert len(row) == 1 and "the connection to smtp.example.com was lost, so it may have arrived" in row[0]["error"]
    assert _row(db, "email_schedules", sid)["retry_at"] is None


def _graph_mail(db, vault):
    values = {
        "mail_transport": "graph",
        "graph_tenant": "11111111-1111-1111-1111-111111111111",
        "graph_client_id": "22222222-2222-2222-2222-222222222222",
        "graph_sender": "reports@msp.example",
        "graph_secret_enc": vault.encrypt("secret"),
    }
    for key, value in values.items():
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))


@pytest.mark.parametrize(
    ("answer", "sure"),
    [
        ({"body": requests.ReadTimeout("Read timed out.")}, False),
        ({"body": requests.ConnectionError("Connection aborted.")}, False),
        ({"status": 504}, False),
        ({"body": requests.ConnectTimeout("timed out")}, True),
        ({"status": 403, "json": {"error": {"code": "ErrorAccessDenied", "message": "Access is denied."}}}, True),
    ],
)
def test_microsoft_365_not_answering_isnt_a_failure_to_retry(db, vault, monkeypatch, answer, sure):
    _graph_mail(db, vault)
    monkeypatch.setattr(mailer, "_graph_token", lambda s, vault: "token")
    email = mailer.Email(["a@x.com"], "Hello", "<p>Hi</p>", "Hi")
    with responses.RequestsMock() as rsps:
        rsps.post("https://graph.microsoft.com/v1.0/users/reports@msp.example/sendMail", **answer)
        with pytest.raises(mailer.MailError) as failed:
            mailer.send(db, vault, email, once_key="report:1")
        assert isinstance(failed.value, mailer.Unconfirmed) is not sure
        assert once.state(db, "report:1") == (None if sure else once.STARTED)
        if not sure:  # and it isn't handed over again until somebody settles it
            with pytest.raises(mailer.Unconfirmed):
                mailer.send(db, vault, email, once_key="report:1")
            assert len(rsps.calls) == 1


def test_a_sent_email_waits_out_a_busy_database_to_be_recorded(cfg, app, db, two_tenants, vault, monkeypatch):
    """The transaction that records it is tried again: giving up would send the email a second time."""
    alpha, _ = two_tenants
    _smtp_ready(db)
    _collected(db, alpha)
    sid = _schedule(db, alpha, [delivery.add_contact(db, alpha, "", "a@x.com")])
    other = connect(cfg.db_path)
    real = FakeSMTP.send_message

    def lock_then_send(self, *args, **kwargs):
        real(self, *args, **kwargs)
        other.execute("BEGIN IMMEDIATE")

    monkeypatch.setattr(FakeSMTP, "send_message", lock_then_send)
    patient = SimpleNamespace(sleep=lambda seconds: other.rollback(), monotonic=time.monotonic)
    monkeypatch.setattr(database, "time", patient)
    db.execute("PRAGMA busy_timeout = 20")
    with mailer.patient():
        assert delivery.send_schedule(app, db, vault, _row(db, "email_schedules", sid)) is None
    assert _row(db, "email_schedules", sid)["last_status"] == "sent" and len(sends()) == 1
    other.close()


def test_an_alert_email_that_failed_is_retried_and_a_stopped_retry_isnt_lost(
    client, app, db, two_tenants, vault, cfg, dies_sending
):
    alpha, _ = two_tenants
    _smtp_ready(db)
    seed_tenant(db, alpha)
    worker._sync(db, store.get_tenant(db, alpha), 1, None)
    found = [r["id"] for r in db.execute("SELECT id FROM findings WHERE severity IN ('critical', 'high')")]
    assert found
    alert = db.execute(
        "INSERT INTO email_alerts (tenant_id, min_severity, created_at) VALUES (?, 'high', ?)", (alpha, LONG_AGO)
    ).lastrowid
    delivery.set_recipients(db, "alert", alert, [delivery.add_contact(db, None, "", "team@msp.com")])
    failed = db.execute(
        "INSERT INTO email_deliveries (kind, alert_id, tenant_id, subject, recipients, payload, attempt, retry_at,"
        " trigger, status, error, created_at) VALUES ('alert', ?, ?, 'New', 'team@msp.com', ?, 1, ?, 'schedule',"
        " 'failed', 'down', ?)",
        (alert, alpha, json.dumps(found), LONG_AGO, LONG_AGO),
    ).lastrowid
    with pytest.raises(Killed):
        delivery.tick(app, db, vault, cfg)
    dies_sending.undo()
    assert _row(db, "email_deliveries", failed)["retry_at"]  # still owed, until its outcome is written down
    delivery.tick(app, db, vault, cfg)
    delivery.tick(app, db, vault, cfg, datetime.now(UTC) + timedelta(days=1))
    assert len(sends()) == 1
    last = db.execute("SELECT * FROM email_deliveries ORDER BY id DESC").fetchone()
    assert mailer.not_confirmed(last["error"]) and last["retry_at"] is None
    assert _row(db, "email_deliveries", failed)["retry_at"] is None


def test_an_alert_the_locked_database_held_up_is_still_owed(app, db, two_tenants, vault, cfg, monkeypatch):
    """The email couldn't go while the database was locked, and neither could the note that it hadn't: the finding was
    marked as told, and nobody ever was."""
    alpha, _ = two_tenants
    _smtp_ready(db)
    seed_tenant(db, alpha)
    worker._sync(db, store.get_tenant(db, alpha), 1, None)
    found = [r["id"] for r in db.execute("SELECT id FROM findings WHERE severity IN ('critical', 'high')")]
    # A client's very first findings aren't emailed, so it has had one before.
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen,"
        " resolved_at) VALUES (?, 'old_check', 'o', 'low', 'Old', '', ?, ?, ?)",
        (alpha, LONG_AGO, LONG_AGO, LONG_AGO),
    )
    alert = db.execute(
        "INSERT INTO email_alerts (tenant_id, min_severity, created_at) VALUES (?, 'high', ?)", (alpha, LONG_AGO)
    ).lastrowid
    delivery.set_recipients(db, "alert", alert, [delivery.add_contact(db, None, "", "team@msp.com")])
    db.execute("PRAGMA busy_timeout = 20")
    other = connect(cfg.db_path)
    other.execute("BEGIN IMMEDIATE")
    # The first wait for the lock is the one that writes down how the email went.
    monkeypatch.setattr(database, "time", SimpleNamespace(sleep=lambda _: other.rollback(), monotonic=time.monotonic))
    delivery.after_sync(app, db, vault, store.get_tenant(db, alpha), found, once_key="findings:1")
    other.close()
    assert not sends()
    delivery.tick(app, db, vault, cfg, datetime.now(UTC) + timedelta(hours=1))
    assert len(sends()) == 1
