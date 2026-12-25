"""Last read and Refresh now on a client's report (``refreshing.py``, ``web/reports.refresh_report``)."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import permissions, refreshing, roles, store
from officesentry.times import ISO

from .conftest import login, make_user


def ago(**kw):
    return (datetime.now(UTC) - timedelta(**kw)).strftime(ISO)


def ran(db, tenant_id, collector, at, status="succeeded", requests=2, trigger="schedule"):
    return db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, started_at, finished_at, requests)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (tenant_id, collector, status, trigger, at, at, at, requests),
    ).lastrowid


@pytest.fixture
def clients(db, two_tenants):
    db.execute("UPDATE tenants SET consented_at = ?", (ago(days=30),))
    return two_tenants


def url(tenant_id, key="risky-users"):
    return f"/tenants/{tenant_id}/data/{key}"


def queued(db, tenant_id):
    return [
        r["collector"]
        for r in db.execute("SELECT collector FROM runs WHERE tenant_id = ? AND status = 'queued'", (tenant_id,))
    ]


def offer(db, tenant_id, *collectors):
    return refreshing.offer(db, store.get_tenant(db, tenant_id), collectors, datetime.now(UTC))


def test_a_quick_source_can_be_read_again_after_five_minutes_and_a_costly_one_after_an_hour(db, clients):
    one = clients[0]
    ran(db, one, "risky_users", ago(minutes=6))
    ran(db, one, "mailboxes", ago(minutes=6), requests=51)
    ran(db, one, "groups", ago(minutes=4))
    ran(db, one, "users", ago(minutes=59), requests=3)
    found = offer(db, one, "risky_users", "mailboxes", "groups", "users")
    assert found.due == ("risky_users",) and {k for k, _ in found.waiting} == {"mailboxes", "groups", "users"}
    db.execute("UPDATE runs SET finished_at = ?", (ago(minutes=61),))
    assert len(offer(db, one, "risky_users", "mailboxes", "groups", "users").due) == 4


def test_a_read_by_day_counts_as_the_last_one(db, clients):
    run = ran(db, clients[0], "risky_users", ago(hours=9))
    db.execute(
        "INSERT INTO day_reads (tenant_id, collector, base_run_id, read_at, next_read_at)"
        " VALUES (?, 'risky_users', ?, ?, ?)",
        (clients[0], run, ago(minutes=2), ago(minutes=-13)),
    )
    assert not offer(db, clients[0], "risky_users").due


def test_only_the_reports_own_sources_are_read_and_only_once(client, db, clients):
    make_user(db, "tech", "analyst", tenants=[clients[0]])
    login(client, "tech")
    assert "Refresh now" in client.get(url(clients[0])).get_data(as_text=True)
    resp = client.post(url(clients[0], "risky-users/refresh?q=ann"))
    assert resp.headers["Location"].endswith("/data/risky-users?q=ann")
    asked = queued(db, clients[0])
    assert "risky_users" in asked and "mailboxes" not in asked
    client.post(url(clients[0], "risky-users/refresh"))
    assert queued(db, clients[0]) == asked
    page = client.get(url(clients[0])).get_data(as_text=True)
    assert "Reading it again now" in page and "Refresh now" not in page
    assert client.get(url(clients[0], "risky-users/refresh")).json == {"done": False}
    db.execute("UPDATE runs SET status = 'succeeded', finished_at = ?", (ago(minutes=1),))
    assert client.get(url(clients[0], "risky-users/refresh")).json == {"done": True}
    page = client.get(url(clients[0])).get_data(as_text=True)
    assert "Can be read again in 4 minutes" in page and "Refresh now" not in page.split("<span hidden>")[0]
    assert page.count("Refresh now") == 1  # hidden until the time comes (app.js)
    client.post(url(clients[0], "risky-users/refresh"))
    assert not queued(db, clients[0])  # the limit is the server's, not only the button's


def test_nobody_refreshes_a_client_or_report_they_cannot_open(client, db, clients):
    make_user(db, "tech", "analyst", tenants=[clients[0]])
    make_user(db, "customer", "client", tenants=[clients[0]])
    login(client, "tech")
    assert client.post(url(clients[1], "risky-users/refresh")).status_code == 404
    assert client.get(url(clients[1], "risky-users/refresh")).status_code == 404
    assert client.post(url(clients[0], "nothing/refresh")).status_code == 404
    assert client.post(url(clients[0], "phone-calls/refresh")).status_code == 403  # analysts can't open it
    assert client.get(url(clients[0], "phone-calls/refresh")).status_code == 403
    client.post("/logout")
    login(client, "customer")
    assert client.post(url(clients[0], "risky-users/refresh")).status_code in (403, 404)
    assert not queued(db, clients[0]) and not queued(db, clients[1])


def test_someone_who_only_reads_the_report_is_not_offered_it(client, db, clients):
    held = permissions.TEMPLATE_BY_KEY["second_line"].capabilities - {"collect"}
    reads = roles.create(db, "boss", "Reads only", "", permissions.STAFF, permissions.GRANTED, held)
    roles.assign(db, make_user(db, "reader", "analyst", tenants=[clients[0]]), roles.get(db, reads))
    login(client, "reader")
    page = client.get(url(clients[0]))
    assert page.status_code == 200 and "Refresh now" not in page.get_data(as_text=True)
    assert client.post(url(clients[0], "risky-users/refresh")).status_code == 403
    assert client.get(url(clients[0], "risky-users/refresh")).status_code == 403
    assert not queued(db, clients[0])


def test_nothing_is_offered_where_nothing_would_be_collected(client, db, clients):
    make_user(db, "boss")
    login(client, "boss")
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (clients[0],))
    assert "Refresh now" not in client.get(url(clients[0])).get_data(as_text=True)
    client.post(url(clients[0], "risky-users/refresh"))
    assert not queued(db, clients[0])


def test_a_lockdown_that_stops_collections_stops_this(client, db, clients, monkeypatch):
    make_user(db, "boss")
    login(client, "boss")
    monkeypatch.setattr("officesentry.gate.collecting", lambda data_dir: False)
    assert "Refresh now" not in client.get(url(clients[0])).get_data(as_text=True)
    client.post(url(clients[0], "risky-users/refresh"))
    assert not queued(db, clients[0])


def test_the_nights_own_run_is_brought_forward(db, clients):
    store.enqueue_run(db, clients[0], "risky_users", trigger="schedule")
    tenant = store.get_tenant(db, clients[0])
    assert refreshing.ask(db, tenant, ["risky_users"], "tech", datetime.now(UTC)).due == ("risky_users",)
    assert offer(db, clients[0], "risky_users").reading == ("risky_users",)
    assert len(queued(db, clients[0])) == 1


def test_a_refresh_that_failed_says_so_and_keeps_the_older_time(client, db, clients):
    make_user(db, "boss")
    login(client, "boss")
    ran(db, clients[0], "risky_users", ago(hours=9))
    ran(db, clients[0], "risky_users", ago(minutes=8), status="failed", trigger="manual")
    page = client.get(url(clients[0])).get_data(as_text=True)
    assert "Couldn&#39;t be read again" in page or "Couldn't be read again" in page
    assert "9 hours ago" in page and "Refresh now" in page


def test_last_read_is_the_read_by_day_and_names_the_oldest_part(client, db, clients):
    make_user(db, "boss")
    login(client, "boss")
    run = ran(db, clients[0], "risky_users", ago(hours=9))
    ran(db, clients[0], "risk_detections", ago(hours=9))
    db.execute(
        "INSERT INTO day_reads (tenant_id, collector, base_run_id, read_at, next_read_at)"
        " VALUES (?, 'risky_users', ?, ?, ?)",
        (clients[0], run, ago(minutes=12), ago(minutes=-3)),
    )
    page = client.get(url(clients[0])).get_data(as_text=True)
    scope = page.split('class="report-scope"')[1].split("</div>")[0]
    assert "12 minutes ago" in scope and "the oldest part" in scope and "9 hours ago" in scope
