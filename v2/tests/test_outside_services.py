"""What every service the MSP connects shares (``outside_services.py``): keys only the worker opens, addresses that
are never internal unless the server names them, a fixed list of requests, and telling the administrators."""

import json
import os
import socket
import ssl
from dataclasses import replace

import pytest
import requests
import responses
import urllib3

from officesentry import gate, outbound, outside_services, portal_alerts, support, tasks, tenant_keys
from officesentry.__main__ import reencrypt_all
from officesentry.crypto import Vault
from officesentry.db import audit
from officesentry.outside_services import Call, Connection, ServiceError
from tests.test_outbound import HOST as TLS_HOST
from tests.test_outbound import certificate, serve  # noqa: F401 (fixtures)

SECRET = "docs-api-key-9f8e7d6c"
HOST = "docs.msp.example"
ADDRESS = f"https://{HOST}"
CALLS = (
    Call("GET", "api/companies", params=("page",)),
    Call("GET", "api/companies/#/assets"),
    Call("POST", "api/assets", fields=("asset.name", "asset.fields", "asset.company.id")),
)


@pytest.fixture(autouse=True)
def service(monkeypatch):
    monkeypatch.setattr(outside_services, "SERVICES", {})
    monkeypatch.setattr(outside_services, "ACTIONS", {})
    return outside_services.register(
        outside_services.Service("docs", "Docs", ("Make a new key there.",), "system.status", "The Docs API key")
    )


@pytest.fixture
def lookup(monkeypatch):
    """What names resolve to: a public address until a test says otherwise."""
    found = {HOST: ["52.1.2.3"]}

    def getaddrinfo(host, port, *args, **kwargs):
        if host not in found:
            raise socket.gaierror("no such name")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in found[host]]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.delenv(outside_services.PRIVATE_ENV, raising=False)
    return found


@pytest.fixture
def connection(lookup):
    return Connection("Docs", ADDRESS, CALLS)


@pytest.fixture
def worker(db, cfg):
    """The worker's vault, with its public key published for the portal."""
    vault = Vault(cfg.encryption_keys, tenant_keys.TenantKeys([tenant_keys.new_key()]))
    tenant_keys.reseal(db, vault)
    return vault


# -- Keys ----------------------------------------------------------------------------------------------------------


@pytest.fixture
def told(db, cfg):
    """Every Administrator was told about the connection there is now."""
    return lambda: outside_services.notice(db, cfg)


def test_the_portal_saves_a_key_that_only_the_worker_opens(db, vault, worker, told):
    outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, SECRET)
    stored = db.execute("SELECT value_enc FROM service_keys").fetchone()[0]
    assert tenant_keys.is_sealed(stored) and SECRET not in stored
    assert outside_services.saved(db, "docs", ADDRESS) == {"api_key"}
    told()
    assert outside_services.keys(db, worker, "docs", ADDRESS) == {"api_key": SECRET}
    with pytest.raises(ServiceError, match="Enter it again"):
        outside_services.keys(db, vault, "docs", ADDRESS)


def test_a_key_does_not_open_beside_another_address_service_or_name(db, vault, worker, told):
    for change in ("address = 'https://evil.example'", "service = 'other'", "name = 'other'"):
        outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, SECRET)
        db.execute(f"UPDATE service_keys SET {change}")
        row = db.execute("SELECT service, address FROM service_keys").fetchone()
        told()
        with pytest.raises(ServiceError, match="can't be opened"):
            outside_services.keys(db, worker, *row)
        db.execute("DELETE FROM service_keys")


def test_a_new_address_drops_the_keys_for_the_old_one(db, vault, worker, told):
    outside_services.save_key(db, vault, "docs", "public", ADDRESS, "p")
    outside_services.save_key(db, vault, "docs", "private", ADDRESS, "s")
    outside_services.save_key(db, vault, "docs", "public", "https://new.example", "p2")
    told()
    assert outside_services.saved(db, "docs", ADDRESS) == frozenset()
    assert outside_services.keys(db, worker, "docs", "https://new.example") == {"public": "p2"}
    outside_services.forget(db, "docs")
    assert outside_services.connected(db) == []


def test_without_a_key_file_the_portals_key_is_used_and_the_worker_seals_it_later(db, vault, cfg, told):
    outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, SECRET)
    told()
    assert outside_services.keys(db, vault, "docs", ADDRESS) == {"api_key": SECRET}
    change = outside_services.connected(db)[0]["change"]
    worker = Vault(cfg.encryption_keys, tenant_keys.TenantKeys([tenant_keys.new_key()]))
    tenant_keys.seal_everything(db, worker)
    assert tenant_keys.is_sealed(db.execute("SELECT value_enc FROM service_keys").fetchone()[0])
    assert outside_services.keys(db, worker, "docs", ADDRESS) == {"api_key": SECRET}
    assert outside_services.connected(db)[0]["change"] == change  # nobody changed the key


def test_new_keys_for_the_worker_and_the_portal_leave_it_open(db, vault, worker, cfg, told):
    outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, SECRET)
    told()
    fresh = tenant_keys.new_key()
    both = Vault(cfg.encryption_keys, tenant_keys.TenantKeys([fresh, *worker.tenant_keys.stored()]))
    tenant_keys.reseal(db, both)
    reencrypt_all(db, vault)  # leaves a sealed one alone
    only_new = Vault(cfg.encryption_keys, tenant_keys.TenantKeys([fresh]))
    assert outside_services.keys(db, only_new, "docs", ADDRESS) == {"api_key": SECRET}


def test_the_log_gets_neither_the_services_own_words_nor_its_address():
    """An activity log entry and a task's error are both in the support package."""
    theirs = ServiceError('Docs says: "Contoso Holdings is taken"', brief="Docs answered HTTP 422.")
    assert outside_services.for_log(theirs, "Docs", ADDRESS) == "Docs answered HTTP 422."
    named = ServiceError(f"The address of Docs ({HOST}) is on an internal network.")
    assert HOST not in outside_services.for_log(named, "Docs", ADDRESS)
    plain = ServiceError("Docs refused the key.")
    assert outside_services.for_log(plain, "Docs", ADDRESS) == "Docs refused the key."


def test_the_support_package_does_not_name_the_service_address(db, vault):
    outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, SECRET)
    assert support.names_to_hide(db)[HOST] == "[service]"


# -- Addresses -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "kept"),
    [
        (" Docs.MSP.example/ ", ADDRESS),
        ("https://docs.msp.example:443", ADDRESS),
        ("docs.msp.example:8443", f"{ADDRESS}:8443"),
        ("https://hudu", "https://hudu"),
    ],
)
def test_an_address_is_kept_tidy(typed, kept):
    assert outside_services.tidy_address(typed) == (kept, None)


@pytest.mark.parametrize(
    "typed",
    [
        "",
        "http://docs.msp.example",
        "https://user:pass@docs.msp.example",
        "https://@docs.msp.example",
        "https://docs.msp.example/api",
        "https://docs.msp.example?x=1",
        "https://docs.msp.example#x",
        "https://docs.msp.example:0",
        "https://docs.msp.example:99999",
        "https://docs msp.example",
        "https://[::1]",
        "https://-x.example",
        "https://docs.msp.example\\@evil.example",
        "file:///etc/passwd",
    ],
)
def test_anything_else_is_not_an_address(typed):
    kept, problem = outside_services.tidy_address(typed)
    assert kept == "" and problem


@pytest.mark.parametrize("address", ["10.0.0.5", "127.0.0.1", "169.254.169.254", "192.168.1.9", "100.64.0.1"])
@responses.activate
def test_an_internal_address_is_refused_however_it_is_reached(connection, lookup, monkeypatch, address):
    lookup[HOST] = ["52.1.2.3", address]
    monkeypatch.setenv(outside_services.PRIVATE_ENV, "another.msp.local")
    with pytest.raises(ServiceError, match="OFFICESENTRY_PRIVATE_SERVICES") as failed:
        connection.call("GET", "api/companies")
    assert address in str(failed.value) and not failed.value.retry
    assert len(responses.calls) == 0


@responses.activate
def test_a_host_the_server_names_may_be_on_the_msps_own_network(connection, lookup, monkeypatch):
    lookup[HOST] = ["10.0.0.5"]
    monkeypatch.setenv(outside_services.PRIVATE_ENV, f"hudu.local, {HOST.upper()}")
    responses.get(f"{ADDRESS}/api/companies", json=[])
    assert connection.call("GET", "api/companies").data == []


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "0.0.0.0",  # noqa: S104
        "169.254.169.254",
        "168.63.129.16",
        "fd00:ec2::254",
        "::1",
        "::ffff:127.0.0.1",
        "224.0.0.1",
    ],
)
def test_even_a_named_host_is_never_this_machine_or_the_clouds_own(monkeypatch, address):
    monkeypatch.setattr(outbound, "resolve", lambda host, port: ["10.0.0.5", address])
    with pytest.raises(outbound.NotPublic):
        outbound.service_address("hudu.local", 443, {"hudu.local"})


def test_an_address_of_this_machines_own_network_card_is_this_machine(monkeypatch):
    monkeypatch.setattr(outbound, "resolve", lambda host, port: ["10.0.0.5"])
    assert outbound.service_address("hudu.local", 443, {"hudu.local"}) == "10.0.0.5"
    monkeypatch.setattr(outbound, "_this_machine", lambda address: address == "10.0.0.5")
    with pytest.raises(outbound.NotPublic):
        outbound.service_address("hudu.local", 443, {"hudu.local"})
    monkeypatch.undo()
    assert outbound._this_machine("127.0.0.1") and not outbound._this_machine("192.0.2.77")


# -- Requests ------------------------------------------------------------------------------------------------------


@responses.activate
def test_only_the_listed_requests_are_sent(connection):
    refused = [
        ("DELETE", "api/assets", {}),
        ("PUT", "api/assets", {}),
        ("GET", "api/asset_passwords", {}),
        ("GET", "api/companies/1/../2/assets", {}),
        ("GET", "api/companies/x/assets", {}),
        ("GET", "api/companies/1/assets\n", {}),
        ("GET", "api/companies?page=2", {}),
        ("GET", "api/companies", {"params": {"q": "x"}}),
        ("GET", "api/companies", {"body": {"asset": {"name": "x"}}}),
        ("POST", "api/assets", {"body": {"id": 5, "asset": {"name": "x"}}}),
        ("POST", "api/assets", {"body": [{"asset": {"name": "x"}}, {"asset": {"id": 5}}]}),
        ("POST", "api/assets", {"body": {"asset": {"name": "x", "password": {}}}}),
        ("POST", "api/assets", {"body": {"asset": {"company": [{"id": 1, "name": "x"}]}}}),
        ("POST", "api/assets", {"body": "text"}),
        ("POST", "api/assets", {"body": 5}),
        ("POST", "api/assets", {"body": [1, 2]}),
        ("GET", "api/companies", {"body": "text"}),
        ("GET", "api/companies", {"body": {}}),
    ]
    for method, path, extra in refused:
        with pytest.raises(ServiceError, match="doesn't send that"):
            connection.call(method, path, **extra)
    assert len(responses.calls) == 0


@responses.activate
def test_a_request_as_it_is_sent(connection):
    responses.post(f"{ADDRESS}/api/assets", json={"asset": {"id": 7}}, status=201, headers={"X-Left": "3"})
    body = {"asset": {"name": "x", "fields": [], "company": {"id": 1}}}
    got = connection.call("POST", "api/assets", headers={"x-api-key": SECRET}, body=body)
    assert (got.status, got.data, got.headers["x-left"]) == (201, {"asset": {"id": 7}}, "3")
    sent = responses.calls[0].request
    assert json.loads(sent.body) == body and sent.headers["Host"] == HOST and sent.headers["x-api-key"] == SECRET
    form = Connection("Docs", ADDRESS, (Call("POST", "token", fields=("grant",)),))
    responses.post(f"{ADDRESS}/token", body="[" * 200_000)  # deep enough to stop a JSON reader
    assert form.call("POST", "token", body={"grant": "x"}, form=True).data is None
    assert responses.calls[1].request.body == "grant=x"


@responses.activate
def test_a_redirect_is_not_followed(connection):
    responses.get(f"{ADDRESS}/api/companies", status=302, headers={"Location": "https://evil.example/"})
    with pytest.raises(ServiceError, match="redirect"):
        connection.call("GET", "api/companies")
    assert len(responses.calls) == 1


def _bad_certificate() -> Exception:
    """As ``requests`` raises it, with the reason three deep."""
    inner = urllib3.exceptions.SSLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))
    return requests.exceptions.SSLError(urllib3.exceptions.MaxRetryError(None, "/", inner))


@pytest.mark.parametrize(
    ("raised", "said", "unsure"),
    [
        (outbound.TooSlow(), "didn't answer within 30 seconds", True),
        (requests.ReadTimeout(f"{ADDRESS}?key={SECRET}"), "didn't answer within 30 seconds", True),
        (requests.ConnectionError(f"{ADDRESS}?key={SECRET}"), "The connection to Docs failed", True),
        (outbound.TooLarge(HOST), "too long", True),
        (requests.exceptions.SSLError("EOF occurred"), "The connection to Docs failed", True),
        (ssl.SSLError("bad record mac"), "The connection to Docs failed", True),
        (_bad_certificate(), "no valid certificate", False),
        (ValueError("Invalid IPv6 URL"), "answer couldn't be read", True),
        (outbound.LookupFailed(HOST), "Couldn't look up", False),
    ],
)
def test_a_write_that_was_cut_off_may_have_happened(connection, monkeypatch, raised, said, unsure):
    def request(*args, **kwargs):
        raise raised

    monkeypatch.setattr(outbound, "request", request)
    for method, path, body, expected in (
        ("POST", "api/assets", {"asset": {"name": "x"}}, unsure),
        ("GET", "api/companies", None, False),
    ):
        with pytest.raises(ServiceError, match=said) as failed:
            connection.call(method, path, body=body)
        assert failed.value.unsure is expected and SECRET not in str(failed.value)
        assert ("may still have got what was sent" in str(failed.value)) is expected


def test_a_connection_that_breaks_after_the_request_may_have_got_it(serve):  # noqa: F811
    """A real server, which reads the request and then sends something that isn't TLS."""

    def breaks(secure):
        with socket.socket(fileno=os.dup(secure.fileno())) as raw:
            raw.sendall(b"\x17\x03\x03\x00\x20" + b"x" * 32)

    address = serve(breaks).removesuffix("/x")
    with pytest.raises(ServiceError, match="may still have got") as failed:
        Connection("Docs", address, CALLS).call("POST", "api/assets", body={"asset": {"name": "x"}})
    assert failed.value.unsure and failed.value.retry


def test_a_redirect_after_a_write_may_have_happened(serve):  # noqa: F811
    """Even one to something that isn't an address, which ``requests`` takes apart before it gives the answer."""
    for location in (b"https://elsewhere.example/", b"https://[::bad"):

        def redirects(secure, location=location):
            secure.sendall(b"HTTP/1.1 302 Found\r\nContent-Length: 0\r\nLocation: " + location + b"\r\n\r\n")

        address = serve(redirects).removesuffix("/x")
        with pytest.raises(ServiceError, match="may still have got") as failed:
            Connection("Docs", address, CALLS).call("POST", "api/assets", body={"asset": {"name": "x"}})
        assert failed.value.unsure


def test_a_certificate_for_another_name_is_said_plainly(serve):  # noqa: F811
    address = serve(lambda secure: None).removesuffix("/x").replace(TLS_HOST, "docs.other.example")
    with pytest.raises(ServiceError, match="is for another name, not docs.other.example") as failed:
        Connection("Docs", address, CALLS).call("POST", "api/assets", body={"asset": {"name": "x"}})
    assert not failed.value.unsure


# -- Work for the worker -------------------------------------------------------------------------------------------


def test_the_worker_does_what_somebody_pressed(app, db, vault, cfg):
    seen = []

    @outside_services.action("docs", "check")
    def check(ctx):
        seen.append(ctx.payload["company"])
        if len(seen) > 1:
            raise ServiceError("Docs refused the key.")
        return "Docs answered."

    first = outside_services.queue(db, "docs", "check", "boss", company=5)
    assert outside_services.queue(db, "docs", "check", "boss", company=5) == first
    assert outside_services.queue(db, "docs", "check", "boss", company=6) == first + 1
    waiting = outside_services.view(db, first, "docs", "boss")
    assert waiting["pending"] and waiting["ok"] is None and waiting["what"] == "check"
    tasks.drain(app, db, vault, cfg)
    assert outside_services.view(db, first, "docs", "boss") == {
        **waiting,
        "pending": False,
        "ok": True,
        "text": "Docs answered.",
    }
    after = outside_services.view(db, first + 1, "docs", "boss")
    assert (after["ok"], after["text"], seen) == (False, "Docs refused the key.", [5, 6])
    assert outside_services.view(db, first, "other", "boss") is None
    assert outside_services.view(db, None, "docs", "boss") is None


def test_nobody_sees_what_somebody_else_asked_for(app, db, vault, cfg):
    outside_services.action("docs", "read")(lambda ctx: f"Company {ctx.payload['company']}")
    asked = {(who, n): outside_services.queue(db, "docs", "read", who, company=n) for who in "ab" for n in (5, 6)}
    assert len(set(asked.values())) == 4
    tasks.drain(app, db, vault, cfg)
    for (who, n), task in asked.items():
        assert outside_services.view(db, task, "docs", who)["text"] == f"Company {n}"
        assert outside_services.view(db, task, "docs", "b" if who == "a" else "a") is None


def test_nothing_is_done_during_a_lockdown_or_the_hold_after_a_restore(app, db, vault, cfg):
    done = []
    outside_services.action("docs", "check")(lambda ctx: done.append(1) or "ok")
    waiting = outside_services.queue(db, "docs", "check", "boss")
    for start, stop in (
        (lambda: gate.close(cfg.data_dir, gate.LOCKDOWN, "boss"), lambda: gate.lift(cfg.data_dir, gate.LOCKDOWN)),
        (lambda: gate.hold(cfg.data_dir, "boss", "x"), lambda: gate.let_go(cfg.data_dir)),
    ):
        start()
        with pytest.raises(ServiceError):
            outside_services.queue(db, "docs", "check", "boss")
        tasks.drain(app, db, vault, cfg)
        assert not done and gate.why_quiet(db) in outside_services.view(db, waiting, "docs", "boss")["text"]
        stop()
    tasks.drain(app, db, vault, cfg)
    assert done == [1]


@responses.activate
def test_work_under_way_stops_when_a_lockdown_starts(db, vault, cfg, told, lookup):
    outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, SECRET)
    told()
    companies = responses.get(f"{ADDRESS}/api/companies", json=[])
    connection, _ = outside_services.open_connection(db, vault, "docs", ADDRESS, CALLS)
    connection.call("GET", "api/companies")
    gate.close(cfg.data_dir, gate.LOCKDOWN, "boss")
    with pytest.raises(ServiceError) as refused:
        connection.call("GET", "api/companies")
    assert refused.value.retry and str(refused.value) == f"{gate.why_quiet(db)}."
    assert companies.call_count == 1
    gate.lift(cfg.data_dir, gate.LOCKDOWN)
    assert connection.call("GET", "api/companies").data == []


def test_the_key_itself_is_refused_while_nothing_may_be_sent(db, vault, cfg, told):
    """Whatever asks for it: a nightly job or an alert's ticket, not only a button."""
    outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, SECRET)
    told()
    gate.close(cfg.data_dir, gate.LOCKDOWN, "boss")
    for lift in (lambda: gate.lift(cfg.data_dir, gate.LOCKDOWN), lambda: gate.let_go(cfg.data_dir)):
        with pytest.raises(ServiceError) as refused:
            outside_services.open_connection(db, vault, "docs", ADDRESS, CALLS)
        assert refused.value.retry and str(refused.value) == f"{gate.why_quiet(db)}."
        lift()
        gate.hold(cfg.data_dir, "boss", "x")
    gate.let_go(cfg.data_dir)
    connection, found = outside_services.open_connection(db, vault, "docs", ADDRESS, CALLS)
    assert (connection.address, found) == (ADDRESS, {"api_key": SECRET})


def test_a_pasted_key_that_cannot_be_one_is_refused(db, vault):
    for typed in ("\u201cabc\u201d", "a b", "a\nb", ""):
        with pytest.raises(ServiceError, match="Copy it again"):
            outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, typed)
    assert outside_services.saved(db, "docs", ADDRESS) == frozenset()


def test_what_cannot_go_in_a_request_is_said_plainly(connection, monkeypatch):
    def request(*args, **kwargs):
        "\u201cabc\u201d".encode("latin-1")

    monkeypatch.setattr(outbound, "request", request)
    with pytest.raises(ServiceError, match="can't be sent"):
        connection.call("GET", "api/companies", headers={"x-api-key": "\u201cabc\u201d"})


# -- Telling every Administrator -----------------------------------------------------------------------------------


def _waiting(db) -> list[str]:
    state = portal_alerts._load(db) or {}
    return [i["subject"] for i in state.get("pending", []) if i["data"]["kind"] == "services"]


def test_every_administrator_is_told_where_client_details_can_go(db, vault, cfg):
    cfg = replace(cfg, tenant_keys_file=None)
    assert outside_services.notice(db, cfg) == 0
    outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, SECRET)
    audit(db, "boss", "docs_settings_saved")
    assert outside_services.notice(db, cfg) == 1 and outside_services.notice(db, cfg) == 0
    outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, SECRET)
    outside_services.notice(db, cfg)
    outside_services.save_key(db, vault, "docs", "api_key", "https://new.example", SECRET)
    outside_services.notice(db, cfg)
    told = _waiting(db)
    assert [t.split(".")[0].split(",")[0] for t in told] == [
        "Docs was connected",
        "The Docs key was changed",
        "Docs is now at another address: https://new",
    ]
    assert not any(SECRET in t for t in told)
    assert "by boss" in str(portal_alerts._load(db)["pending"][0])
    outside_services.forget(db, "docs")
    assert outside_services.notice(db, cfg) == 0
    outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, SECRET)
    assert outside_services.notice(db, cfg) == 1  # connected again


def test_nothing_is_sent_before_the_administrators_are_told(app, db, vault, cfg):
    """Connected, used and disconnected inside a minute: they hear of it all the same."""
    outside_services.save_key(db, vault, "docs", "api_key", ADDRESS, SECRET)
    with pytest.raises(ServiceError, match="told about this connection first") as early:
        outside_services.keys(db, vault, "docs", ADDRESS)
    assert early.value.retry
    seen = []

    @outside_services.action("docs", "check")
    def check(ctx):
        seen.append(_waiting(db))
        return str(sorted(outside_services.keys(ctx.conn, ctx.vault, "docs", ADDRESS)))

    task = outside_services.queue(db, "docs", "check", "boss")
    tasks.drain(app, db, vault, cfg)
    assert outside_services.view(db, task, "docs", "boss")["text"] == "['api_key']"
    outside_services.forget(db, "docs")
    outside_services.notice(db, cfg)
    assert len(seen[0]) == 1 and _waiting(db) == seen[0]
