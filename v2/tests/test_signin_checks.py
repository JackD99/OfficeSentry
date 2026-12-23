"""The sign-in checks the worker does for a page: what the task carries, who sees it, and that the portal
itself never signs in as an app."""

import json
import re

import pytest
import responses

from officesentry import cert_lifecycle, connection_check, signin_checks, store, tasks
from officesentry.connection_check import CheckResult
from officesentry.crypto import Vault
from officesentry.graph import GRAPH_ROOT
from tests.conftest import login, make_user

HOME = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
CLIENT_ID = "11111111-2222-3333-4444-555555555555"
TOKEN = "a-token-that-must-stay-in-the-worker"


@pytest.fixture
def signed_in(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


def _press(client, db, two_tenants, connection_id, what):
    """Press the button for one check, and return where its page is."""
    alpha, _ = two_tenants
    if what == signin_checks.CLIENT:
        return client.post(f"/tenants/{alpha}/test-connection").headers["Location"]
    if what == signin_checks.CLIENT_ID:
        data = {"client_id": CLIENT_ID, "home_tenant": HOME}
        return client.post(f"/admin/connections/{connection_id}/client-id", data=data).headers["Location"]
    client.post(f"/admin/connections/{connection_id}/replace")
    return client.post(
        f"/admin/connections/{connection_id}/replace/test", data={"tenant_ref": "alpha.onmicrosoft.com"}
    ).headers["Location"]


KINDS = (signin_checks.CLIENT, signin_checks.CLIENT_ID, signin_checks.REPLACEMENT)


@pytest.mark.parametrize("what", KINDS)
def test_the_worker_signs_in_and_the_task_never_holds_a_secret(
    signed_in, app, db, vault, cfg, two_tenants, connection_id, monkeypatch, what
):
    keys = []

    def provider(tenant, client_id, key_pem, *rest):
        keys.append(key_pem)
        return lambda: TOKEN

    monkeypatch.setattr(connection_check, "certificate_token_provider", provider)
    # The portal opens no key: its own vault refuses for the length of the request.
    with monkeypatch.context() as portal, responses.RequestsMock():
        portal.setattr(Vault, "decrypt", lambda *a: pytest.fail("the portal opened a stored secret"))
        page = _press(signed_in, db, two_tenants, connection_id, what)
    task = db.execute("SELECT * FROM tasks WHERE kind = 'signin_check'").fetchone()
    assert task["status"] == "queued" and task["priority"] == tasks.PRIORITY_WAITING and not keys
    assert set(json.loads(task["payload"])) <= {"what", "connection_id", "tenant_ref"}

    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        rsps.get(f"{GRAPH_ROOT}/v1.0/organization", json={"value": [{"displayName": "Alpha Ltd"}]})
        rsps.get(re.compile(r"https://login\.microsoftonline\.com/.*"), status=404)
        assert tasks.drain(app, db, vault, cfg) == 1
    assert len(keys) == 1 and "PRIVATE KEY" in keys[0]
    row = " ".join(str(v) for v in tuple(db.execute("SELECT * FROM tasks WHERE id = ?", (task["id"],)).fetchone()))
    shown = signed_in.get(page).get_data(as_text=True)
    assert "Connected to Alpha Ltd." in shown and "data-progress=" not in shown
    for where in (row, shown):
        assert TOKEN not in where and "PRIVATE KEY" not in where


def test_a_checks_progress_and_result_only_show_on_what_it_checked(
    signed_in, app, db, vault, cfg, two_tenants, connection_id, monkeypatch
):
    alpha, bravo = two_tenants
    page = _press(signed_in, db, two_tenants, connection_id, signin_checks.CLIENT)
    task = int(page.rsplit("=", 1)[1])
    progress = signed_in.get(f"/tenants/{alpha}/check/{task}").get_json()
    assert progress == {"pending": 1, "finished": False, "text": "Waiting for the background worker…"}
    monkeypatch.setattr(connection_check, "check", lambda *a: CheckResult(False, "No such app.", "Do this."))
    tasks.drain(app, db, vault, cfg)
    assert signed_in.get(f"/tenants/{alpha}/check/{task}").get_json()["finished"] is True
    assert "No such app. Do this." in signed_in.get(page).get_data(as_text=True)
    # Under another client, or an app connection, that task isn't there.
    assert signed_in.get(f"/tenants/{bravo}/check/{task}").status_code == 404
    assert signed_in.get(f"/admin/connections/{connection_id}/check/{task}").status_code == 404
    for elsewhere in (f"/tenants/{bravo}/manage?check={task}", f"/admin/connections?check={task}"):
        assert "No such app." not in signed_in.get(elsewhere).get_data(as_text=True)
    # Nor does any other kind of task show as one.
    other = tasks.enqueue(db, "consent_check", key=f"{signin_checks.client_scope(alpha)}x", tenant_id=alpha)
    assert signed_in.get(f"/tenants/{alpha}/check/{other}").status_code == 404


def test_pressing_twice_joins_the_check_and_a_new_client_id_starts_another(signed_in, db, two_tenants, connection_id):
    first = _press(signed_in, db, two_tenants, connection_id, signin_checks.CLIENT)
    assert _press(signed_in, db, two_tenants, connection_id, signin_checks.CLIENT) == first
    db.execute("UPDATE app_connections SET client_id = ?", (HOME,))
    assert _press(signed_in, db, two_tenants, connection_id, signin_checks.CLIENT) != first


def test_a_replacement_cancelled_while_its_test_runs_isnt_marked_tested(
    signed_in, app, db, vault, cfg, two_tenants, connection_id, monkeypatch
):
    _press(signed_in, db, two_tenants, connection_id, signin_checks.REPLACEMENT)

    def meanwhile(*args):
        cert_lifecycle.cancel(db, connection_id, "admin")
        cert_lifecycle.start(db, vault, connection_id, "admin")
        return CheckResult(True, "Connected.")

    monkeypatch.setattr(connection_check, "check", meanwhile)
    tasks.drain(app, db, vault, cfg)
    assert store.get_connection(db, connection_id)["next_checked_at"] is None


def test_a_check_overtaken_by_events_says_why(signed_in, app, db, vault, cfg, two_tenants, connection_id):
    page = _press(signed_in, db, two_tenants, connection_id, signin_checks.REPLACEMENT)
    cert_lifecycle.cancel(db, connection_id, "admin")
    tasks.drain(app, db, vault, cfg)
    assert "no replacement certificate to test" in signed_in.get(page).get_data(as_text=True)
