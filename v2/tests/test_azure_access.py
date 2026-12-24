"""Azure, one client at a time (azure.py, web/azure_client.py): off until somebody switches it on, on only once the
client's role is seen, only ever the client's own subscriptions, and gone when it's switched off."""

import json
from datetime import UTC, datetime, timedelta

import pytest
import responses

from officesentry import arm, azure, clouds, store, tasks
from officesentry.collectors import REGISTRY
from officesentry.db import utcnow
from officesentry.reports import benchmark, precomputed
from tests import azuredata as az
from tests.conftest import login, make_user

NOW = datetime.now(UTC)


def _tenant(db, tenant_id):
    return store.get_tenant(db, tenant_id)


def _look(db, vault, tenant_id, answers=None, status=200):
    """The worker's look at a client's Azure, against ``answers`` (nothing given: no role yet)."""
    client = arm.ArmClient(lambda: "tok", sleep=lambda s: None, max_retries=0)
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        if status != 200:
            rsps.get(f"{az.ROOT}/subscriptions", status=status, json={"error": {"code": "X", "message": "No"}})
        else:
            (answers or az.Azure()).serve(rsps)
        return azure.confirm(db, vault, _tenant(db, tenant_id), client)


@pytest.fixture
def alpha(db, two_tenants):
    db.execute("UPDATE tenants SET tenant_ref = ? WHERE id = ?", (az.DIRECTORY, two_tenants[0]))
    return two_tenants[0]


def test_nothing_happens_until_its_switched_on(db, vault, alpha):
    t = _tenant(db, alpha)
    assert azure.state_for(db, alpha).key == "off"
    assert not azure.shown(db, t) and not azure.shown(db, None) and not azure.active(db, t)
    assert not _look(db, vault, alpha, az.estate())
    for key in azure.COLLECTORS:
        assert REGISTRY[key].addon and not REGISTRY[key].applies(db, t)
        assert store.enqueue_run(db, alpha, key)  # asked for by hand, it still asks Azure nothing
    db.execute("DELETE FROM runs")
    answers = az.estate()
    assert az.collect(db, alpha, answers) == ["failed", "failed"] and answers.asked == []


def test_on_only_once_the_clients_role_is_seen(db, vault, alpha):
    azure.switch_on(db, _tenant(db, alpha), "admin")
    assert azure.state_for(db, alpha).key == "waiting" and tasks.pending(db, f"azure_check:{alpha}")
    # With no role Azure answers with an empty list, which says nothing about what the client has.
    assert not _look(db, vault, alpha)
    row = azure.row_for(db, alpha)
    assert row["check_error"] == azure.NO_ROLE and not azure.shown(db, _tenant(db, alpha))
    assert _look(db, vault, alpha, az.estate())
    state = azure.state_for(db, alpha)
    assert state.key == "on" and "2 subscriptions" in state.detail
    queued = {r["collector"] for r in db.execute("SELECT collector FROM runs WHERE status = 'queued'")}
    assert queued == set(azure.COLLECTORS)
    said = [r["action"] for r in db.execute("SELECT action FROM audit_log WHERE action LIKE 'azure%' ORDER BY id")]
    assert said == ["azure_switched_on", "azure_confirmed"]


def test_another_organisations_subscriptions_are_left_alone(db, vault, alpha):
    other = az.subscription(az.TEST, "Partner's own", directory=az.PARTNER)
    azure.switch_on(db, _tenant(db, alpha), "admin")
    assert not _look(db, vault, alpha, az.Azure(other))
    assert "another organisation" in azure.row_for(db, alpha)["check_error"]
    answers = az.Azure(az.subscription(az.LIVE, "Live"), other)
    assert _look(db, vault, alpha, answers) and azure.row_for(db, alpha)["subscriptions"] == 1
    az.collect(db, alpha, answers)
    assert not [path for path in answers.asked if az.TEST in path]
    run = store.latest_run(db, alpha, "azure_estate")
    assert [s["name"] for s in store.run_objects(db, run["id"], "azure_subscription")] == ["Live"]


def test_a_role_taken_away_keeps_the_last_reports_and_says_so(db, vault, alpha):
    az.switched_on(db, alpha)
    assert az.collect(db, alpha) == ["succeeded", "partial"]
    before = store.latest_run(db, alpha, "azure_estate")["id"]
    assert az.collect(db, alpha, az.Azure(), only=("azure_estate",)) == ["failed"]
    assert store.latest_run(db, alpha, "azure_estate")["id"] == before
    state = azure.state_for(db, alpha)
    assert state.key == "problem" and azure.shown(db, _tenant(db, alpha))
    assert az.collect(db, alpha, only=("azure_estate",)) == ["succeeded"]
    assert azure.state_for(db, alpha).key == "on"


def test_refusals_are_explained(db, vault, alpha):
    azure.switch_on(db, _tenant(db, alpha), "admin")
    _look(db, vault, alpha, status=403)
    assert "taken its Reader role away" in azure.row_for(db, alpha)["check_error"]
    _look(db, vault, alpha, status=500)
    assert "couldn't answer" in azure.row_for(db, alpha)["check_error"]
    never = arm.ArmAccessDenied(401, "invalid_resource", "AADSTS500011: The resource principal was not found")
    assert "never used Azure" in azure.why(never)
    assert "couldn't reach" in azure.why(arm.ArmError(0, "network_error", "reset"))


def test_the_clients_directory_is_found_from_what_is_known(db, alpha, two_tenants):
    _, bravo = two_tenants
    assert azure.own_directory(db, _tenant(db, alpha)) == az.DIRECTORY
    login_host = clouds.get(None).login
    with responses.RequestsMock() as rsps:
        rsps.get(
            f"{login_host}/bravo.onmicrosoft.com/v2.0/.well-known/openid-configuration",
            json={"issuer": f"{login_host}/{az.PARTNER}/v2.0", "token_endpoint": f"{login_host}/{az.PARTNER}/x"},
        )
        assert azure.own_directory(db, _tenant(db, bravo)) == az.PARTNER
    az.stored(db, bravo, "tenant_profile", "organization", [(az.TEST, {"displayName": "Bravo"})])
    assert azure.own_directory(db, _tenant(db, bravo)) == az.TEST  # and Microsoft isn't asked
    with pytest.raises(azure.AzureProblem, match="which directory"):
        azure.subscriptions(None, None)


def test_a_waiting_client_is_looked_at_every_hour_for_a_month(db, alpha):
    azure.switch_on(db, _tenant(db, alpha), "admin")
    assert azure.due(db, NOW) == [alpha]
    azure.note(db, alpha, azure.NO_ROLE)
    assert azure.due(db, NOW) == [] and azure.due(db, NOW + timedelta(hours=2)) == [alpha]
    assert azure.due(db, NOW + timedelta(days=31)) == []
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (alpha,))
    assert azure.due(db, NOW + timedelta(hours=2)) == []


def test_switching_off_stops_reading_and_can_delete_everything(app, db, vault, cfg, alpha, two_tenants):
    _, bravo = two_tenants
    az.switched_on(db, alpha)
    az.collect(db, alpha)
    az.switched_on(db, bravo, directory=az.PARTNER)
    for key in azure.COLLECTORS:
        az.stored(db, bravo, key, "azure_subscription", [(az.TEST, {"name": "Bravo"})])
    store.enqueue_run(db, alpha, "azure_estate")
    azure.switch_off(db, _tenant(db, alpha), "admin")
    t = _tenant(db, alpha)
    assert azure.state_for(db, alpha).key == "off" and not azure.shown(db, t) and not azure.active(db, t)
    assert azure.shown(db, None)  # Bravo still has it
    assert not db.execute("SELECT 1 FROM runs WHERE tenant_id = ? AND status = 'queued'", (alpha,)).fetchone()
    assert store.latest_run(db, alpha, "azure_estate")  # kept unless they ask

    azure.switch_on(db, t, "admin")
    azure.switch_off(db, t, "admin", delete=True)
    tasks.drain(app, db, vault, cfg)
    for key in azure.COLLECTORS:
        assert store.latest_run(db, alpha, key, successful=False) is None
        assert store.latest_run(db, bravo, key) is not None
    assert not db.execute(
        "SELECT 1 FROM state_series WHERE tenant_id = ? AND collector LIKE 'azure%'", (alpha,)
    ).fetchone()


def test_deleting_leaves_no_figures_or_stored_rows(db, alpha, two_tenants):
    _, bravo = two_tenants
    az.switched_on(db, alpha)
    az.collect(db, alpha)
    precomputed.refresh(db, _tenant(db, alpha))
    for table, column, value in (("metrics", "key", "azure.%"), ("summary_cache", "kind", "rollup:azure%")):
        assert db.execute(f"SELECT 1 FROM {table} WHERE tenant_id = ? AND {column} LIKE ?", (alpha, value)).fetchone()
    store.add_metric(db, None, alpha, "users.total", 5)
    store.add_metric(db, None, bravo, "azure.servers", 5)
    azure.forget(db, alpha)
    left = db.execute("SELECT tenant_id, key FROM metrics ORDER BY tenant_id").fetchall()
    assert [tuple(r) for r in left] == [(alpha, "users.total"), (bravo, "azure.servers")]
    assert not db.execute("SELECT 1 FROM summary_cache WHERE tenant_id = ?", (alpha,)).fetchone()


def test_deleting_keeps_the_months_comparison_and_builds_the_rest_again(app, db, vault, cfg, alpha):
    """The comparison is worked out once a month, so taking it out would leave a gap until the next one. The grade in
    the client's header is only ever read, so it has to be put back."""
    az.switched_on(db, alpha)
    az.collect(db, alpha)
    precomputed.refresh(db, _tenant(db, alpha))
    db.execute(
        "INSERT INTO summary_cache (tenant_id, kind, fingerprint, data, built_at) VALUES (?, ?, '2026-12', '{}', ?)",
        (alpha, benchmark.KIND, utcnow()),
    )
    azure.switch_off(db, _tenant(db, alpha), "admin", delete=True)
    tasks.drain(app, db, vault, cfg)
    rows = {r["kind"]: r["data"] for r in db.execute("SELECT * FROM summary_cache WHERE tenant_id = ?", (alpha,))}
    assert rows[benchmark.KIND] == "{}" and "grade" in rows
    assert not [kind for kind, data in rows.items() if az.LIVE in data]


def test_a_rebuild_already_running_puts_nothing_back(app, db, vault, cfg, alpha, monkeypatch):
    """Two tasks run at once. A refresh that read the client's Azure before the delete may store its rows after the
    delete and the rebuild behind it have both ended."""
    az.switched_on(db, alpha)
    az.collect(db, alpha)
    db.execute("DELETE FROM tasks")
    precomputed.queue(db, alpha)
    running = tasks.claim_next(db)
    save, deleted = precomputed.Rows.save, []

    def slow(self, tenant, fingerprint, data):
        if self.kind == "rollup:azure-security" and not deleted:
            deleted.append(bool(data["first"]))
            azure.switch_off(db, _tenant(db, alpha), "admin", delete=True)
            tasks.drain(app, db, vault, cfg)  # what the other thread does meanwhile
        return save(self, tenant, fingerprint, data)

    monkeypatch.setattr(precomputed.Rows, "save", slow)
    tasks.run(app, db, vault, cfg, running)
    assert deleted == [True]  # the row being stored did name something in Azure
    row = db.execute("SELECT data FROM summary_cache WHERE kind = 'rollup:azure-security'").fetchone()
    assert "isn't switched on" in json.loads(row["data"])["note"] and not json.loads(row["data"])["first"]


def test_only_the_clients_own_subscriptions_are_ever_asked_about(db, alpha):
    """Even if an answer about one of them named a server or a vault somewhere else."""
    elsewhere = "99999999-9999-9999-9999-999999999999"
    az.switched_on(db, alpha)
    answers = az.estate()
    for name, odd in (("servers", az.server("odd", sub=elsewhere)), ("vaults", az.vault("odd", sub=elsewhere))):
        answers.answers[f"/subscriptions/{az.LIVE}/{az.LISTS[name]}".lower()].append(odd)
    assert "failed" not in az.collect(db, alpha, answers)
    assert answers.asked and not [path for path in answers.asked if elsewhere in path]


def test_deleting_waits_if_its_switched_back_on(app, db, vault, cfg, alpha):
    az.switched_on(db, alpha)
    az.collect(db, alpha)
    azure.switch_off(db, _tenant(db, alpha), "admin", delete=True)
    azure.switch_on(db, _tenant(db, alpha), "admin")
    db.execute("DELETE FROM tasks WHERE kind = 'azure_check'")
    tasks.drain(app, db, vault, cfg)
    assert store.latest_run(db, alpha, "azure_estate")


# -- The page -----------------------------------------------------------------------------------------------


def _page(client, tenant_id):
    return client.get(f"/tenants/{tenant_id}/azure").get_data(as_text=True)


def test_the_page_walks_through_it(client, db, vault, alpha):
    make_user(db, "admin", all_tenants=True)
    login(client, "admin")
    page = _page(client, alpha)
    assert "Switch on Azure</button>" in page and "Tenant Root Group" not in page
    home = client.get(f"/tenants/{alpha}").get_data(as_text=True)
    assert "azure-overview" not in home

    page = client.post(f"/tenants/{alpha}/azure/on", follow_redirects=True).get_data(as_text=True)
    assert "Azure is on for Alpha Ltd" in page and "Waiting" in page and "Tenant Root Group" in page
    assert "Please give our reports read-only access to your Azure" in page
    assert "Checking now" in page and "az role assignment create" not in page  # the app's ID isn't known yet
    sp = "12121212-0000-4000-8000-000000000003"
    az.stored(db, alpha, "connection", "connection", [("c", {"service_principal_id": sp, "app_name": "Reports"})])
    page = _page(client, alpha)
    assert f"--assignee-object-id {sp}" in page and f"/managementGroups/{az.DIRECTORY}" in page
    assert "search for <strong>Reports</strong>" in page

    db.execute("DELETE FROM tasks")
    _look(db, vault, alpha)
    page = _page(client, alpha)
    assert "Azure answered, but" in page or azure.NO_ROLE in page.replace("&#39;", "'")
    assert "Checking: Office Sentry is asking" in client.post(
        f"/tenants/{alpha}/azure/check", follow_redirects=True
    ).get_data(as_text=True)

    _look(db, vault, alpha, az.estate())
    db.execute("DELETE FROM runs")
    az.collect(db, alpha)
    page = _page(client, alpha)
    assert "First seen" in page and "Can't read" not in page
    for key in ("azure-overview", "azure-backup", "azure-security"):
        assert client.get(f"/tenants/{alpha}/data/{key}").status_code == 200

    page = client.post(f"/tenants/{alpha}/azure/off", data={"delete": "1"}, follow_redirects=True)
    assert "What was collected is being deleted" in page.get_data(as_text=True)


def test_a_role_that_can_change_things_is_called_out(client, db, alpha):
    make_user(db, "admin", all_tenants=True)
    login(client, "admin")
    az.switched_on(db, alpha)
    az.stored(db, alpha, "connection", "connection", [("c", {"service_principal_id": "sp-officesentry"})])
    answers = az.estate()
    own = az.assignment("sp-officesentry", az.CONTRIBUTOR, sort="ServicePrincipal")
    az.collect(db, alpha, answers.put(assignments=[own]))
    assert "Office Sentry has more access than it needs" in _page(client, alpha)
    report = client.get(f"/tenants/{alpha}/data/azure-security").get_data(as_text=True)
    assert "has been given Contributor as well as Reader" in report


def test_only_people_who_manage_the_client_can_switch_it(client, db, alpha, two_tenants):
    _, bravo = two_tenants
    make_user(db, "looker", role="analyst", tenants=(alpha,))
    make_user(db, "elsewhere", role="analyst", tenants=(bravo,))
    for name in ("looker", "elsewhere"):
        login(client, name)
        for path in ("azure/on", "azure/check", "azure/off"):
            assert client.post(f"/tenants/{alpha}/{path}").status_code in (403, 404)
        assert client.get(f"/tenants/{alpha}/azure").status_code in (403, 404)
        client.post("/logout")
    assert azure.row_for(db, alpha) is None


def test_a_client_that_isnt_connected_yet_cant_have_it(client, db, alpha):
    make_user(db, "admin", all_tenants=True)
    login(client, "admin")
    db.execute("UPDATE tenants SET consented_at = NULL WHERE id = ?", (alpha,))
    page = client.post(f"/tenants/{alpha}/azure/on", follow_redirects=True).get_data(as_text=True)
    assert "Connect the client first" in page and azure.row_for(db, alpha) is None


def test_the_check_and_the_clock(app, db, vault, cfg, alpha):
    azure.switch_on(db, _tenant(db, alpha), "admin")
    with responses.RequestsMock() as rsps:  # the certificate's sign-in goes to Microsoft; here there's no answer
        rsps.add_callback(responses.GET, "https://nowhere.example", callback=lambda r: (200, {}, ""))
        rsps.assert_all_requests_are_fired = False
        tasks.drain(app, db, vault, cfg)
    row = azure.row_for(db, alpha)
    assert row["checked_at"] and row["check_error"] and not row["confirmed_at"]
    assert utcnow() >= row["checked_at"]
