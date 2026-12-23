"""The sign-in checks the worker does for a page: what the task carries, who sees it, and that the portal
itself never signs in as an app."""

import json
import logging
import re

import pytest
import responses

from officesentry import cert_lifecycle, connection_check, logs, signin_checks, store, tasks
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


@pytest.mark.parametrize("refused", [False, True])
@pytest.mark.parametrize("what", KINDS)
def test_nothing_that_signs_in_is_kept(
    signed_in, app, db, vault, cfg, two_tenants, connection_id, what, refused, monkeypatch
):
    """The whole sign-in, with Microsoft simulated at the HTTP level: afterwards the key, the signed request and
    the token are nowhere in the data folder, even when Microsoft's error quotes them back."""
    page = _press(signed_in, db, two_tenants, connection_id, what)
    column = "next_key_enc" if what == signin_checks.REPLACEMENT else "key_enc"
    pem = vault.decrypt(store.get_connection(db, connection_id)[column])
    token, sent = "eyJ0b2tlbg.eyJmb3IiOiJ0aGUgd29ya2VyIn0.c2lnbmVkLWJ5LW1pY3Jvc29mdA", []
    login_host = "https://login.microsoftonline.com"

    def discovery(request):
        base = login_host + "/" + request.url.split("/")[3]
        found = {"token_endpoint": f"{base}/oauth2/v2.0/token", "authorization_endpoint": f"{base}/authorize"}
        return 200, {}, json.dumps({**found, "issuer": f"{base}/v2.0"})

    def answer(request):
        sent.append(dict(p.split("=", 1) for p in request.body.split("&"))["client_assertion"])
        if refused:
            said = f"AADSTS999999: Sent {sent[-1]} and {token} with {pem}"
            return 401, {}, json.dumps({"error": "invalid_client", "error_description": said})
        return 200, {}, json.dumps({"access_token": token, "expires_in": 3600, "token_type": "Bearer"})

    root = logging.getLogger()
    before, level = root.handlers[:], root.level
    try:
        logs.setup(cfg.data_dir, "worker")
        with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
            where = re.escape(login_host) + r"/[^/]+"
            rsps.add_callback(responses.GET, re.compile(where + r"/v2\.0/\.well-known/.*"), callback=discovery)
            rsps.add_callback(responses.POST, re.compile(where + r"/oauth2/v2\.0/token"), callback=answer)
            rsps.get(re.compile(where + "/discovery/instance"), json={"metadata": []})  # MSAL, after a refusal
            rsps.get(f"{GRAPH_ROOT}/v1.0/organization", json={"value": [{"displayName": "Alpha Ltd"}]})
            assert tasks.drain(app, db, vault, cfg) == 1
            hosts = {c.request.url.split("/")[2] for c in rsps.calls}
        logging.getLogger("officesentry.worker").warning("the log is being kept")
    finally:
        for handler in [h for h in root.handlers if h not in before]:
            root.removeHandler(handler)
            handler.close()
        logs._installed.pop("worker", None)
        root.setLevel(level)
    assert sent and hosts <= {"login.microsoftonline.com", "graph.microsoft.com"}
    shown = signed_in.get(page).get_data(as_text=True)
    assert ("Microsoft refused the sign-in" if refused else "Connected to Alpha Ltd.") in shown
    kept = {p: p.read_bytes() for p in cfg.data_dir.rglob("*") if p.is_file() and p.name != "secrets.json"}
    assert b"the log is being kept" in kept[logs.log_file(cfg.data_dir, "worker")]
    secret = [token, *sent, pem.splitlines()[1], pem.splitlines()[5]]
    # A signed request is header.claims.signature: no part of one either.
    secret += [part for jwt in (token, *sent) for part in jwt.split(".")[1:]]
    for name, data in {**kept, "the page": shown.encode()}.items():
        assert not [s[:12] for s in secret if s.encode() in data], name


@pytest.mark.parametrize("ref", ["alpha.example/../common", "evil.example@x", "a b", "alpha.example\n", "common", ""])
def test_the_worker_checks_the_tenant_itself(app, db, vault, cfg, connection_id, ref):
    """The portal checks what's typed, but the task's row is something it can write."""
    db.execute("UPDATE app_connections SET client_id = ? WHERE id = ?", (CLIENT_ID, connection_id))
    task = signin_checks.queue_client_id(db, connection_id, CLIENT_ID, ref, "admin")
    with responses.RequestsMock():  # it asks nobody anything
        tasks.drain(app, db, vault, cfg)
    said = signin_checks.view(db, task, signin_checks.connection_scope(connection_id))
    assert not said["ok"] and "isn't a tenant ID or a domain" in said["text"]
