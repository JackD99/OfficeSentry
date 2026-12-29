"""What the server itself can do to a night: a disk with no room left, and a database someone else keeps locked. The
work waits and carries on by itself, nothing says it's fine that isn't, and an administrator is told in plain words.

A full disk is a real one to SQLite: ``fill`` gives a connection no more pages than the file has. A worker that's
killed is in ``test_crashes.py``."""

import contextlib
import sqlite3
from datetime import timedelta

import pytest
import responses

from officesentry import findings, gate, once, share_links, store, system_alerts, system_health, tasks, web, worker
from officesentry.collectors import REGISTRY
from officesentry.db import is_full, is_locked
from officesentry.reports import export
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_api import issue
from tests.test_daytime import MINUTE, Portal, risky, texts
from tests.test_share_links import make as share
from tests.test_system_health import HOOK, NOW, SEND_MAIL, _disk, _sent, channels, public_dns  # noqa: F401 (fixtures)

LOCKED = sqlite3.OperationalError("database is locked")
LONG_AGO = "2026-01-01T00:00:00Z"


class Graph:
    """A client nothing is asked of."""

    telemetry = sign_in_error = None


def fill(conn) -> None:
    """From here on this connection finds the disk full."""
    conn.execute("VACUUM")
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    conn.execute(f"PRAGMA max_page_count = {pages}")
    with pytest.raises(sqlite3.OperationalError) as refused:
        conn.execute("CREATE TABLE filler (x)")
        conn.execute("INSERT INTO filler VALUES (zeroblob(1000000))")
    assert is_full(refused.value) and not is_locked(refused.value)


def empty(conn) -> None:
    conn.execute("PRAGMA max_page_count = 1000000")


@pytest.fixture
def no_room(monkeypatch):
    monkeypatch.setattr(gate, "_free", lambda folder: 30 * 2**20)
    return lambda free: monkeypatch.setattr(gate, "_free", lambda folder: free)


def _says(monkeypatch, exc):
    def collect(self, ctx):
        raise exc

    monkeypatch.setattr(REGISTRY["users"], "collect", collect)


def _last(db):
    return db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()


# -- A full disk ---------------------------------------------------------------------------------------------------


def test_clients_wait_in_the_queue_until_theres_room(db, cfg, two_tenants, no_room):
    alpha, _ = two_tenants
    store.enqueue_run(db, alpha, "users", trigger="schedule")
    assert worker._claim(db, cfg) is None and _last(db)["status"] == "queued"
    check = system_health.assess(db, cfg, only=("disk",)).check("disk")
    assert check.status == "fail" and "carries on by itself" in check.summary
    no_room(300 * 2**20)
    assert worker._claim(db, cfg)["tenant_id"] == alpha
    assert system_health.assess(db, cfg, only=("disk",)).check("disk").status == "ok"


def test_room_inside_the_database_counts(db, monkeypatch):
    """Deleting old data frees pages in the file, not on the disk. That has to be enough to carry on."""
    monkeypatch.setattr(gate, "_free", lambda folder: 60 * 2**20)
    monkeypatch.setattr(gate, "ROOM", 62 * 2**20)
    assert gate.room(db) is None
    db.execute("CREATE TABLE filler (x)")
    db.execute("INSERT INTO filler VALUES (zeroblob(5000000))")
    db.execute("DROP TABLE filler")
    assert gate.room(db) > 62 * 2**20


def test_a_reading_the_disk_had_no_room_for_says_so_and_is_tried_again(db, two_tenants, monkeypatch):
    _says(monkeypatch, sqlite3.OperationalError("database or disk is full"))
    store.enqueue_run(db, two_tenants[0], "users", trigger="schedule")
    assert worker.execute_run(db, store.claim_next_run(db), lambda *a: Graph()) == "failed"
    run = _last(db)
    assert run["status"] == "failed" and "disk is full" in run["error"] and "OperationalError" not in run["error"]
    assert run["retry_at"]


def test_the_alert_about_a_full_disk_goes_once_though_nothing_can_be_kept(
    cfg,
    db,
    vault,
    channels,  # noqa: F811
    no_room,
    monkeypatch,
):
    monkeypatch.setattr(system_alerts, "_unsaved", {})
    _disk(monkeypatch, 100)
    fill(db)

    def save(*args):  # a row this small may still fit in a page that's there already
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(system_alerts, "_save", save)
    with responses.RequestsMock() as rsps:
        rsps.post(HOOK, status=202)
        rsps.post(SEND_MAIL, status=202)
        for minute in range(3):
            system_alerts.update(web.create_app(cfg), db, vault, cfg, ("disk",), NOW + timedelta(minutes=minute))
        mails, hooks = _sent(rsps)
    assert len(mails) == len(hooks) == 1
    assert "stopped reading clients because its disk is full" in hooks[0]["title"]
    assert "Free some space" in hooks[0]["text"]

    monkeypatch.undo()  # there's room again
    empty(db)
    monkeypatch.setattr(system_alerts, "_unsaved", {"disk": NOW})
    monkeypatch.setattr(system_health, "disk_usage", lambda path: (90.0, 10 * 2**30, 100 * 2**30))
    assert system_alerts.update(None, db, vault, cfg, ("disk",), NOW + timedelta(minutes=5)) == []  # told already
    assert "disk" in system_alerts.states(db) and system_alerts._unsaved == {}


def test_nothing_is_given_out_that_the_full_disk_cant_note(app, client, db, two_tenants, monkeypatch):
    """The API and an auditor's link answer strangers' programs and browsers, so each use is counted and in the activity
    log. A disk can stay full for days: until there's room, they're refused rather than answered without a trace."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    monkeypatch.setattr(export, "pdf_available", lambda: False)  # drawing one takes seconds
    make_user(db, "boss", "admin")
    login(client, "boss")
    share_links.switch(db, True, "boss")
    link, stranger = share(client, alpha), app.test_client()
    _, header = issue(db, make_user(db, "owner"))
    asked = (("/api/v1/clients", header), (link, {}), (f"{link}pack.csv", {}))
    real = web.connect

    def full(*args, **kwargs):
        conn = real(*args, **kwargs)
        conn.execute(f"PRAGMA max_page_count = {conn.execute('PRAGMA page_count').fetchone()[0]}")
        return conn

    fill(db)
    with contextlib.suppress(sqlite3.OperationalError):
        while True:  # and no room left inside the activity log's own pages
            db.execute("INSERT INTO audit_log (ts, action) VALUES (?, 'x')", (LONG_AGO,))
    monkeypatch.setattr(web, "connect", full)
    for path, headers in asked:
        refused = stranger.get(path, headers=headers)
        assert refused.status_code == 503 and "Alpha" not in refused.text and "disk" not in refused.text, path
    assert stranger.get(asked[0][0], headers=header).is_json
    monkeypatch.setattr(web, "connect", real)
    empty(db)
    for path, headers in asked:
        assert stranger.get(path, headers=headers).status_code == 200, path


def test_pages_open_on_a_full_disk_and_say_what_cant_be_saved(client, db, cfg, two_tenants, monkeypatch):
    make_user(db, "boss", "admin")
    login(client, "boss")
    db.execute("DELETE FROM rollup_cache")
    db.execute("UPDATE sessions SET last_seen_at = ?", (LONG_AGO,))
    fill(db)
    real = web.connect

    def full(*args, **kwargs):
        conn = real(*args, **kwargs)
        conn.execute(f"PRAGMA max_page_count = {conn.execute('PRAGMA page_count').fetchone()[0]}")
        return conn

    monkeypatch.setattr(web, "connect", full)
    for path in ("/", "/today", "/clients", "/admin/status"):
        assert client.get(path, follow_redirects=True).status_code == 200, path

    def refuse():
        raise sqlite3.OperationalError("database or disk is full")

    client.application.view_functions["system.status"] = refuse
    page = client.get("/admin/status")
    assert page.status_code == 503 and "disk is full" in page.text and "frees some space" in page.text


# -- A locked database ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("path", ["", "/manage"])
def test_a_clients_pages_open_while_the_database_is_busy(client, db, cfg, two_tenants, monkeypatch, path):
    make_user(db, "boss", "admin")
    login(client, "boss")
    address = f"/tenants/{two_tenants[0]}{path}"
    monkeypatch.setattr(web, "WEB_BUSY_TIMEOUT_MS", 50)

    def links() -> int:  # opening either page as an admin records a consent link
        return db.execute("SELECT COUNT(*) FROM consent_requests").fetchone()[0]

    assert client.get(address).status_code == 200 and links() == 1
    with contextlib.closing(sqlite3.connect(cfg.db_path, isolation_level=None)) as night:
        night.execute("BEGIN IMMEDIATE")
        page = client.get(address)
        assert page.status_code == 200
        assert "/adminconsent" not in page.text  # a link nobody recorded would be refused when they came back
    assert client.get(address).status_code == 200 and links() == 2


def test_findings_a_locked_database_kept_from_being_updated_are_updated_later(db, two_tenants, monkeypatch):
    """The reading had finished, so nothing would have looked at the client again until the next night."""
    alpha, _ = two_tenants
    monkeypatch.setattr(REGISTRY["users"], "collect", lambda self, ctx: ctx.metric("users.total", 1))
    store.enqueue_run(db, alpha, "users", trigger="schedule")
    looked = []
    real = findings.sync

    def sync(conn, tenant, **kwargs):
        looked.append(tenant["id"])
        if len(looked) == 1:
            raise LOCKED
        return real(conn, tenant, **kwargs)

    monkeypatch.setattr(findings, "sync", sync)

    run = store.claim_next_run(db)
    with pytest.raises(sqlite3.OperationalError):  # the collector thread logs it and goes on
        worker.execute_run(db, run, lambda *a: Graph())
    assert _last(db)["status"] == "succeeded" and _last(db)["follow_up"]
    db.execute("UPDATE runs SET lease_until = ?", (LONG_AGO,))
    worker._resume(db, store.claim_follow_up(db), None, worker.Liveness())
    assert looked == [alpha, alpha] and not _last(db)["follow_up"]


def test_a_failure_is_recorded_though_the_database_was_locked_as_it_failed(db, two_tenants, monkeypatch):
    """It used to stay "running" until its lease ran out, then say that the worker had stopped."""
    _says(monkeypatch, LOCKED)
    monkeypatch.setattr("officesentry.db.BUSY_WAIT", 0)
    refused = []
    real = store.log_event

    def log_event(conn, run_id, level, message):
        if level == "error" and not refused:
            refused.append(message)
            raise LOCKED
        real(conn, run_id, level, message)

    monkeypatch.setattr(store, "log_event", log_event)
    store.enqueue_run(db, two_tenants[0], "users", trigger="schedule")

    assert worker.execute_run(db, store.claim_next_run(db), lambda *a: Graph()) == "failed"
    run = _last(db)
    assert refused and run["status"] == "failed" and "busy for too long" in run["error"] and run["retry_at"]


@pytest.mark.parametrize(
    ("refusal", "says"), [("database is locked", "busy for too long"), ("database or disk is full", "disk is full")]
)
def test_background_work_the_database_refused_is_done_again_then_says_why(app, db, vault, cfg, refusal, says):
    tries = []

    @tasks.handler("refused")
    def run(ctx):
        tries.append(ctx.payload)
        if len(tries) != ctx.payload["works_at"]:
            raise sqlite3.OperationalError(refusal)

    try:
        first = tasks.enqueue(db, "refused", payload={"works_at": 2})
        tasks.drain(app, db, vault, cfg)
        task = db.execute("SELECT * FROM tasks WHERE id = ?", (first,)).fetchone()
        assert (len(tries), task["status"], task["error"]) == (2, "succeeded", None)
        tries.clear()
        never = tasks.enqueue(db, "refused", payload={"works_at": 0})
        tasks.drain(app, db, vault, cfg)
        task = db.execute("SELECT * FROM tasks WHERE id = ?", (never,)).fetchone()
        assert len(tries) == tasks.MAX_ATTEMPTS and task["status"] == "failed" and says in task["error"]
    finally:
        tasks.HANDLERS.pop("refused")


# -- A worker that stopped between a read by day and its findings ----------------------------------------------------


@pytest.mark.usefixtures("public_dns")
@pytest.mark.parametrize("stopped_by", [KeyboardInterrupt(), LOCKED])
def test_what_a_read_by_day_found_is_told_though_the_worker_stopped(
    db, vault, cfg, app, two_tenants, monkeypatch, stopped_by
):
    """What was read is stored by then, so the next read finds nothing changed: it waited for the night."""
    portal = Portal(db, vault, cfg, app, two_tenants, monkeypatch)
    portal.night()
    portal.ms.risky.append(risky("bob", portal.at(10 * MINUTE)))

    def stops(conn, tenant):
        raise stopped_by

    portal.reader.sync = stops
    with pytest.raises(type(stopped_by)):
        portal.day(20 * MINUTE)
    assert portal.ids("risky_users", "risky_user") == ["bob"] and portal.open() == []

    portal.restart()
    assert texts(portal.day(21 * MINUTE)) == ["bob@x.com"]
    assert portal.open() == [("risky_users", "bob")]
    assert db.execute("SELECT 1 FROM once WHERE state = ?", (once.STARTED,)).fetchone() is None
    assert portal.day(40 * MINUTE) == []
