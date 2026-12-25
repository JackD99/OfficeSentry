"""Is it Microsoft, or is it us? (``shared_faults.py``) Microsoft is simulated over HTTP: it answers each client by the
token it's asked with. When it changes something for everyone, there's one calm message and one alert. When one client
fails, that's still the client's problem."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest
import requests
import responses

from officesentry import (
    alerts,
    faults,
    home,
    my_work,
    shared_faults,
    store,
    support,
    system_alerts,
    tenant_health,
    worker,
)
from officesentry.exchange import ExchangeAccessDenied
from officesentry.graph import GraphClient, GraphError, LicenseRequired
from officesentry.reports import library
from officesentry.times import ISO
from tests.conftest import login, make_user

GRAPH = "https://graph.microsoft.com/v1.0"
SLOT = "2026-12-24T02:00:00Z"
SOURCE = "groups"  # "Groups and Teams": /groups, then two parts it can do without
UNITS = "/directory/administrativeUnits"


class Microsoft:
    """Answers like Graph. ``broken[tenant ref, or None for all][path]`` is (status, code, message) or a body."""

    def __init__(self):
        self.broken: dict = {}

    def breaks(self, path: str, status: int, code: str, message: str = "It changed.", at=None) -> None:
        self.broken.setdefault(at, {})[path] = (status, code, message)

    def answer(self, request):
        ref = request.headers["Authorization"].removeprefix("Bearer ")
        path = request.url.split("?")[0].removeprefix(GRAPH)
        for who in (ref, None):
            wrong = self.broken.get(who, {}).get(path)
            if isinstance(wrong, dict):
                return 200, {}, json.dumps(wrong)
            if wrong:
                status, code, message = wrong
                error = {"code": code, "message": message.format(ref=ref)}
                return status, {}, json.dumps({"error": error})
        return 200, {}, json.dumps({"value": []})


@pytest.fixture
def microsoft():
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        it = Microsoft()
        rsps.add_callback(responses.GET, re.compile(re.escape(GRAPH)), it.answer)
        yield it


@pytest.fixture
def clients(db, two_tenants, connection_id):
    """Five of them, connected."""
    ids = [
        *two_tenants,
        *(store.create_tenant(db, f"Client {n}", f"client{n}.example", connection_id) for n in range(3, 6)),
    ]
    db.execute("UPDATE tenants SET consented_at = '2026-01-01T00:00:00Z'")
    return ids


@pytest.fixture
def told(monkeypatch):
    """The alerts that would have been sent."""
    sent = []
    monkeypatch.setattr(alerts, "deliver", lambda conn, alerting, message, *a, **k: sent.append(message) or True)
    monkeypatch.setattr(alerts, "wanted", lambda conn, s=None: True)
    return sent


def ref(db, tenant_id: int) -> str:
    return store.get_tenant(db, tenant_id)["tenant_ref"]


def graph(tenant, connection) -> GraphClient:
    return GraphClient(lambda: tenant["tenant_ref"], sleep=lambda s: None)


def queue(db, ids, source=SOURCE, slot=SLOT) -> None:
    for tenant_id in ids:
        store.enqueue_run(db, tenant_id, source, trigger="schedule", scheduled_for=slot)


def work(db, alerting=None, most: int | None = None) -> None:
    while most != 0 and (run := store.claim_next_run(db)):
        status = worker.execute_run(db, run, graph)
        alerts.after_run(db, alerting, run["id"], status)
        most = None if most is None else most - 1


def night(db, ids, alerting=None, source=SOURCE) -> None:
    queue(db, ids, source)
    work(db, alerting)


def approved(db, tenant_id: int, *, missing=(), reader=True) -> None:
    """What the connection check found: the app's permissions and role are in place, less ``missing``."""
    from officesentry.entra import PERMISSIONS

    run_id = store.enqueue_run(db, tenant_id, "connection")
    result = {
        "permissions_checked": True,
        "granted": [p for p in PERMISSIONS if p not in missing],
        "missing": list(missing),
        "roles_checked": True,
        "global_reader": reader,
        "client_id": "app",
        "app_found": True,
    }
    store.add_objects(db, run_id, "connection", [("connection", result)])
    store.finish_run(db, run_id, "succeeded", faults="[]")


def words(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


def today(db):
    return home.today(db, db.execute("SELECT * FROM tenants").fetchall())


# -- Done when: one calm message instead of dozens --------------------------------------------------------------------


def test_a_change_of_microsofts_is_one_message_and_no_clients_problem(client, db, clients, microsoft):
    night(db, clients)
    night(db, clients, source="admin_units")
    assert not shared_faults.find(db)
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients)

    (fault,) = shared_faults.find(db).faults
    assert (fault.collector, fault.whole, set(fault.clients)) == (SOURCE, True, set(clients))
    assert (fault.what, fault.where) == ("Graph 400 BadRequest", "v1.0 /groups")

    data = today(db)
    assert not [e for e in data.entries if e.kind == "collection"]
    assert "apart from Groups and Teams" in data.coverage and not data.unread
    for tenant_id in clients:
        health = tenant_health.assess(db, store.get_tenant(db, tenant_id))
        assert not health.failing and not [c for c in health.checks if c.problem and c.key in ("sources", "sign_in")]
        assert "probably Microsoft" in health.check("shared").summary

    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    page = client.get("/today").text
    assert page.count('class="callout info shared-faults"') == 1
    said = words(page)
    assert "This is probably Microsoft, not your setup." in said
    assert "Groups and Teams hasn't been read at all 5 clients since" in said
    assert "There's nothing to fix here or at your clients." in said
    assert "work as usual" in said and "couldn't be read" not in said
    here = words(client.get(f"/tenants/{clients[0]}").text)
    assert "can't be read, here and at most other clients" in here
    assert "failed" not in words(client.get("/board").text)


def test_a_collection_handed_to_someone_isnt_their_job_while_its_microsofts(client, db, clients, microsoft):
    """My work has what Today has: one client's failure is a job, and the same at most of them is nobody's."""
    make_user(db, "boss", all_tenants=True)
    boss = db.execute("SELECT id FROM users WHERE username = 'boss'").fetchone()[0]
    db.execute(
        "INSERT INTO item_state (tenant_id, item_key, handed_to, handed_by, handed_at)"
        " VALUES (?, 'collection', ?, 'x', '2026-01-01T00:00:00Z')",
        (clients[0], boss),
    )

    def jobs():
        return my_work.build(db, db.execute("SELECT * FROM tenants").fetchall(), lambda *_: True).jobs

    login(client, "boss")
    night(db, clients)
    microsoft.breaks("/groups", 400, "BadRequest", at=ref(db, clients[0]))
    night(db, clients)
    assert [j.line.text for j in jobs()] == ["1 collection failed"]
    assert "1 collection failed" in words(client.get("/my-work").text)
    microsoft.breaks("/groups", 400, "BadRequest")
    microsoft.broken.pop(ref(db, clients[0]))
    night(db, clients)
    assert shared_faults.find(db) and not jobs()
    assert client.get("/my-work").status_code == 200


def test_the_reports_it_counts_are_those_the_reports_page_counts(db, clients, microsoft):
    night(db, clients)
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients)
    found = shared_faults.find(db)
    shown = [e for area in library.catalogue() for e in area.entries if e.kind == "data"]
    rest = re.search(r"The other (\d+) reports work as usual", found.works)
    assert set(found.reports) <= {e.title for e in shown}
    assert int(rest[1]) + len(found.reports) == sum(not library.from_addon(e.key) for e in shown)


def test_one_failing_client_is_still_that_clients_problem(client, db, clients, microsoft):
    night(db, clients)
    microsoft.breaks("/groups", 400, "BadRequest", at=ref(db, clients[0]))
    night(db, clients)
    assert not shared_faults.find(db)
    (line,) = [e for e in today(db).entries if e.kind == "collection"]
    assert line.tenant["id"] == clients[0] and line.word == "Failed"
    assert tenant_health.assess(db, store.get_tenant(db, clients[0])).failing
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    assert "shared-faults" not in client.get("/today").text


def test_a_client_with_a_problem_of_its_own_beside_the_shared_one_keeps_its_line(db, clients, microsoft):
    night(db, clients)
    microsoft.breaks("/groups", 400, "BadRequest")
    microsoft.breaks(UNITS, 400, "BadRequest", at=ref(db, clients[0]))
    night(db, clients)
    night(db, clients, source="admin_units")
    (line,) = [e for e in today(db).entries if e.kind == "collection"]
    assert line.tenant["id"] == clients[0]
    assert "Groups" not in line.detail and line.text == "1 collection failed"


def test_most_means_more_than_half_and_three_at_least(db, clients, microsoft):
    for tenant_id in clients[:3]:
        microsoft.breaks("/groups", 400, "BadRequest", at=ref(db, tenant_id))
    night(db, clients[:2])
    assert not shared_faults.find(db)  # both of two
    night(db, clients)
    assert len(shared_faults.find(db).faults[0].clients) == 3  # three of five
    sixth = store.create_tenant(db, "Client 6", "client6.example", 1)
    db.execute("UPDATE tenants SET consented_at = '2026-01-01T00:00:00Z' WHERE id = ?", (sixth,))
    night(db, [sixth])
    assert not shared_faults.find(db)  # three of six


def test_different_failures_arent_one_fault(db, clients, microsoft):
    for n, tenant_id in enumerate(clients):
        microsoft.breaks("/groups", 400 + n * 5, f"Code{n}", at=ref(db, tenant_id))
    night(db, clients)
    assert not shared_faults.find(db)


# -- What's never Microsoft's -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "exc",
    [
        GraphError(401, "invalid_client", "AADSTS700027: the certificate isn't on the app"),
        LicenseRequired(403, "AadPremiumLicenseRequired", "needs a premium license"),
        GraphError(429, "TooManyRequests", "slow down"),
        OSError("no space left on device"),
        worker.NotConnected("no app connection"),
    ],
)
def test_whats_ours_to_put_right_isnt_kept(exc):
    assert faults.of(exc) is None


def test_a_refusal_counts_only_where_it_worked_and_the_permission_is_still_there(db, clients, microsoft):
    microsoft.breaks("/groups", 403, "Forbidden", "No.")
    for tenant_id in clients:
        approved(db, tenant_id)
    night(db, clients)
    assert not shared_faults.find(db)  # it never worked
    microsoft.broken.clear()
    night(db, clients)
    microsoft.breaks("/groups", 403, "Forbidden", "No.")
    night(db, clients)
    assert shared_faults.find(db).faults[0].kind == faults.REFUSED
    for tenant_id in clients:
        approved(db, tenant_id, missing=("Directory.Read.All",))
    assert not shared_faults.find(db)  # somebody took it away


def test_exchange_refusing_an_app_without_its_role_is_the_clients(db, clients):
    kept = faults.packed([faults.of(ExchangeAccessDenied(403, "unknown", "no role"))])
    for tenant_id in clients:
        approved(db, tenant_id, reader=False)
        for status, found in (("succeeded", "[]"), ("failed", kept)):
            store.finish_run(db, store.enqueue_run(db, tenant_id, "mail_flow"), status, faults=found)
    assert not shared_faults.find(db)
    for tenant_id in clients:
        approved(db, tenant_id)
    assert shared_faults.find(db)


def test_a_server_that_lost_its_connection_doesnt_blame_microsoft(db, clients):
    gone = faults.packed([faults.of(GraphError(0, "network_error", "no route"))])

    def fail(source):
        for tenant_id in clients:
            store.finish_run(db, store.enqueue_run(db, tenant_id, source), "failed", faults=gone)

    fail("groups")
    assert shared_faults.find(db).lead.startswith("Microsoft isn't answering")  # one call, while the rest work
    for source in ("users", "admin_units", "service_health"):
        fail(source)
    assert not shared_faults.find(db)


def test_a_proxys_error_page_isnt_microsofts():
    assert faults.of(GraphError(502, "unknown", "<html>Bad gateway</html>"))["kind"] == faults.SILENT
    assert faults.of(GraphError(503, "serviceUnavailable", "Busy"))["kind"] == faults.DOWN


# -- Part of a source, and an answer that changed shape ---------------------------------------------------------------


def test_a_part_that_stopped_is_shared_and_one_that_never_worked_isnt(db, clients, microsoft):
    microsoft.breaks("/groupSettings", 404, "NotFound")
    night(db, clients)
    assert not shared_faults.find(db)
    microsoft.breaks("/groupLifecyclePolicies", 404, "NotFound")
    night(db, clients)
    (fault,) = shared_faults.find(db).faults
    assert fault.where == "v1.0 /groupLifecyclePolicies" and not fault.whole
    assert "has only been read in part" in fault.sentence()


def test_runs_from_before_this_was_kept_dont_say_a_part_worked(db, clients, microsoft):
    microsoft.breaks("/groupSettings", 404, "NotFound")
    night(db, clients)
    db.execute("UPDATE runs SET faults = NULL, app_version = NULL")
    night(db, clients)
    assert not shared_faults.find(db)


def test_an_answer_we_cant_read_says_where_not_what(db, clients, microsoft):
    night(db, clients)
    microsoft.broken[None] = {"/groups": {"value": [{"displayName": "Secret Ltd"}]}}  # no id any more
    night(db, clients)
    (fault,) = shared_faults.find(db).faults
    assert fault.kind == faults.OURS and re.fullmatch(r"collectors/groups\.py, line \d+", fault.where)
    assert "Secret" not in db.execute("SELECT faults FROM runs ORDER BY id DESC").fetchone()[0]


def test_an_answer_that_isnt_json_is_kept():
    try:
        raise requests.exceptions.JSONDecodeError("Expecting value", "<html>", 0)
    except ValueError as exc:
        assert faults.of(exc)["kind"] == faults.OURS


def test_what_starts_with_an_update_is_said_to(db, clients, microsoft, monkeypatch):
    monkeypatch.setattr(store, "__version__", "2.20.0")
    night(db, clients)
    monkeypatch.setattr(store, "__version__", "2.21.0")
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients)
    assert shared_faults.find(db).lead == "This started with the update to 2.21.0, not with your setup"
    night(db, clients)
    assert "2.21.0" in shared_faults.find(db).lead  # the next night too


# -- Alerts: one for all, and one client's own still told -------------------------------------------------------------


def tell_all(app, db, vault, cfg, now=None):
    return system_alerts.update(app, db, vault, cfg, ("shared",), now or datetime.now(UTC))


def test_one_alert_when_it_starts_and_one_when_it_ends(app, db, vault, cfg, clients, microsoft, told):
    alerting = alerts.Alerting(cfg.base_url, vault, app)
    alerts.save_settings(db, {"alerts.on_recovery": "1"})
    night(db, clients, alerting)
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients, alerting)
    assert not alerts.send_held(db, alerting) and not told
    assert tell_all(app, db, vault, cfg) == [("shared", "start")]
    assert tell_all(app, db, vault, cfg, datetime.now(UTC) + timedelta(days=2)) == []  # nothing to do, so no nagging
    (message,) = told
    assert message.title.startswith("This is probably Microsoft, not your setup: Groups and Teams hasn't been read")
    assert not any(store.get_tenant(db, t)["name"] in message.title + message.text for t in clients)

    microsoft.broken.clear()
    night(db, clients, alerting)
    assert tell_all(app, db, vault, cfg) == [("shared", "resolved")]
    while alerts.send_held(db, alerting):
        pass
    assert len(told) == 2  # nobody was told each client had failed, so nobody's told each works again


def test_another_source_joining_it_is_told(app, db, vault, cfg, clients, microsoft, told):
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients)
    tell_all(app, db, vault, cfg)
    microsoft.breaks(UNITS, 400, "BadRequest")
    night(db, clients, source="admin_units")
    assert tell_all(app, db, vault, cfg) == [("shared", "start")]
    assert tell_all(app, db, vault, cfg) == []


def test_the_first_to_fail_waits_until_the_others_say_whose_it_is(app, db, vault, cfg, clients, microsoft, told):
    alerting = alerts.Alerting(cfg.base_url, vault, app)
    night(db, clients, alerting)
    microsoft.breaks("/groups", 400, "BadRequest", at=ref(db, clients[0]))
    queue(db, clients)
    work(db, alerting, most=1)
    assert not told and not alerts.send_held(db, alerting)  # it could be everyone's
    work(db, alerting)
    assert alerts.send_held(db, alerting) and not alerts.send_held(db, alerting)
    assert [m.title for m in told] == [
        f"{store.get_tenant(db, clients[0])['name']}: Groups and Teams collection failed"
    ]


def test_nobody_waits_longer_than_three_hours(db, clients, microsoft):
    microsoft.breaks("/groups", 400, "BadRequest", at=ref(db, clients[0]))
    queue(db, clients)
    work(db, most=1)
    run = store.latest_run(db, clients[0], SOURCE, successful=False)
    night_before = (datetime.now(UTC) - timedelta(hours=5)).strftime(ISO)
    for other in clients[1:]:
        db.execute(
            "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
            " VALUES (?, ?, 'queued', 'schedule', ?, NULL)",
            (other, "users", night_before),
        )
    now = datetime.now(UTC)
    assert shared_faults.verdict(db, run, now=now + shared_faults.WAIT * 2) == shared_faults.THEIR_OWN


def test_the_client_left_failing_when_the_rest_recover_is_told_then(app, db, vault, cfg, clients, microsoft, told):
    alerting = alerts.Alerting(cfg.base_url, vault, app)
    night(db, clients, alerting)
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients, alerting)
    microsoft.broken = {ref(db, clients[0]): microsoft.broken[None]}
    night(db, clients, alerting)
    while alerts.send_held(db, alerting):
        pass
    assert [m.tenant["id"] for m in told] == [clients[0]]


def test_without_the_alert_for_them_all_each_client_is_still_told(app, db, vault, cfg, clients, microsoft, told):
    alerting = alerts.Alerting(cfg.base_url, vault, app)
    alerts.save_settings(db, {"alerts.system": "0"})
    night(db, clients, alerting)
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients, alerting)
    assert len(told) == len(clients)


def test_each_client_is_told_of_when_the_alert_for_them_all_has_nowhere_to_go(
    app, db, vault, cfg, clients, microsoft, monkeypatch
):
    """Such as a service desk that takes tickets about clients and not about Office Sentry, and no email."""
    sent = []

    def deliver(conn, alerting, message, *a, **k):
        return None if message.event.startswith("system.") else sent.append(message) or True

    monkeypatch.setattr(alerts, "deliver", deliver)
    monkeypatch.setattr(alerts, "wanted", lambda conn, s=None: True)
    alerting = alerts.Alerting(cfg.base_url, vault, app)
    night(db, clients, alerting)
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients, alerting)
    system_alerts.update(app, db, vault, cfg, ("shared",))
    while alerts.send_held(db, alerting):
        pass
    assert {m.tenant["id"] for m in sent} == set(clients)


def test_what_microsoft_may_yet_answer_isnt_alerted(app, db, vault, cfg, clients, microsoft, told):
    microsoft.breaks("/groups", 503, "serviceUnavailable")
    night(db, clients)
    found = shared_faults.find(db)
    assert found and not found.settled
    assert "trying again by itself" in found.advice
    assert tell_all(app, db, vault, cfg) == []


# -- The report to post -----------------------------------------------------------------------------------------------


def post(db, cfg) -> str:
    title, text = shared_faults.written(
        shared_faults.find(db), support.Redactor(support.names_to_hide(db, cfg)), "2.20"
    )
    return f"{title}\n{text}"


def test_the_report_names_no_client_and_not_how_many(db, cfg, clients, microsoft):
    microsoft.breaks("/groups", 400, "BadRequest", "Tenant {ref} is on ring 1: 'groups' has moved.")
    night(db, clients)
    said = post(db, cfg)
    assert "Graph 400 BadRequest" in said and "v1.0 /groups" in said
    for tenant_id in clients:
        t = store.get_tenant(db, tenant_id)
        assert t["name"] not in said and t["tenant_ref"] not in said
    assert "has moved" not in said and "5" not in said.replace("2026-12-25", "")


def test_words_that_are_the_same_at_every_client_are_in_it(db, cfg, clients, microsoft):
    microsoft.breaks("/groups", 400, "BadRequest", "The segment 'groups' has moved.")
    night(db, clients)
    assert "The segment 'groups' has moved." in post(db, cfg)


def test_support_offers_the_report_and_posts_nothing_itself(client, db, clients, microsoft):
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    assert 'id="shared-text"' not in client.get("/admin/support").text
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients)
    page = unescape(client.get("/admin/support").text)
    assert 'id="shared-text"' in page and "names no client" in page
    assert "https://github.com/JackD99/OfficeSentry/issues/new?template=bug.yml&title=Groups+and+Teams" in page
    assert "/admin/support#shared" in client.get("/today").text


# -- Who sees it ------------------------------------------------------------------------------------------------------


def test_someone_with_one_client_is_told_nothing_of_the_others(client, db, clients, microsoft):
    night(db, clients)
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients)
    make_user(db, "ann", role="analyst", tenants=[clients[0]])
    login(client, "ann")
    said = words(client.get("/today").text)
    assert "hasn't been read at your client since" in said and "5 clients" not in said
    assert "Report it" not in said  # that page is for whoever looks after the server


def test_a_clients_own_people_never_see_it(client, db, clients, microsoft, full_client_portal):
    night(db, clients)
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients)
    make_user(db, "theirs", role="client", tenants=[clients[0]])
    login(client, "theirs")
    for path in (f"/tenants/{clients[0]}", f"/tenants/{clients[0]}/data/groups"):
        page = client.get(path, follow_redirects=True)
        assert page.status_code == 200 and "shared-faults" not in page.text


def test_a_report_that_needs_it_says_so_and_another_doesnt(client, db, clients, microsoft):
    night(db, clients)
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients)
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    reports = shared_faults.find(db).reports
    assert reports
    from officesentry.reports.data_reports import REPORTS

    needs = next(k for k, r in REPORTS.items() if SOURCE in r[2])
    without = next(k for k, r in REPORTS.items() if SOURCE not in r[2])
    assert "shared-faults" in client.get(f"/tenants/{clients[0]}/data/{needs}").text
    assert "shared-faults" not in client.get(f"/tenants/{clients[0]}/data/{without}").text


def test_system_status_doesnt_say_its_about_those_clients(client, db, clients, microsoft):
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    night(db, clients)
    microsoft.breaks("/groups", 400, "BadRequest")
    night(db, clients)
    said = words(client.get("/admin/status").text)
    assert "This is probably Microsoft, not your setup" in said and "had something fail to collect" not in said
    microsoft.breaks(UNITS, 400, "BadRequest", at=ref(db, clients[0]))
    night(db, clients, source="admin_units")
    assert "1 client had something fail to collect" in words(client.get("/admin/status").text)
