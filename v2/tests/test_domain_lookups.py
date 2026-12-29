"""Asking the registries: what's sent and to whom, what an answer can't do, who is asked about at all, and the page
that switches it on."""

import json
import re
import socket

import pytest
import requests
import responses

from officesentry import client_settings, dnscheck, domain_lookups, gate, rdap, store
from officesentry import domain_names as names
from officesentry.collectors import REGISTRY, domain_registration, for_tenant
from officesentry.worker import execute_run
from tests import domaindata as dd
from tests.conftest import PASSWORD, login, make_user
from tests.seed import graph_factory

COM = "https://rdap.verisign.com/com/v1/domain/"
UK = "https://rdap.nominet.uk/uk/domain/"
ORG = "https://rdap.publicinterestregistry.org/rdap/domain/"
ANY = re.compile(r"https://.*")


class Clock:
    """A clock that only moves when somebody waits."""

    def __init__(self):
        self.now, self.slept = 1000.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(rdap, "PACE", rdap.Pace(clock, clock.sleep))
    public = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("52.1.2.3", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: public)
    monkeypatch.setattr(dnscheck, "lookup", lambda name, kind: [])
    return clock


@pytest.fixture
def alpha(db, two_tenants):
    dd.switch_on(db)
    return two_tenants[0]


def give(db, tenant_id, *domains, unverified=()):
    """What Microsoft says the client's domains are."""
    listed = [{"name": d} for d in ("contoso.onmicrosoft.com", *domains, *unverified)]
    for collector, kind, rows in (
        ("tenant_profile", "organization", [("org", {"verifiedDomains": listed})]),
        ("directory_sync", "domain", [(d, {"isVerified": d not in unverified}) for d in (*domains, *unverified)]),
    ):
        run = store.enqueue_run(db, tenant_id, collector)
        store.add_objects(db, run, kind, rows)
        store.finish_run(db, run, "succeeded", None)


def collect(db, tenant_id) -> tuple[str, dict]:
    db.execute("DELETE FROM runs WHERE status = 'queued'")
    store.enqueue_run(db, tenant_id, names.COLLECTOR)
    status = execute_run(db, store.claim_next_run(db), graph_factory, None)
    run = store.latest_run(db, tenant_id, names.COLLECTOR)
    return status, {r["_id"]: r for r in store.run_objects(db, run["id"], names.KIND)} if run else {}


def logged(db) -> str:
    return " ".join(r["message"] for r in db.execute("SELECT message FROM run_events"))


# -- What's sent --


@responses.activate
def test_only_registered_names_are_sent_and_nothing_else(db, alpha):
    give(db, alpha, "contoso.com", "mail.contoso.com", "secret-project.contoso.co.uk", "contoso.ie", "contoso.de")
    responses.get(f"{COM}contoso.com", json=dd.answer("contoso.com"))
    responses.get(f"{UK}contoso.co.uk", json=dd.answer("contoso.co.uk"))
    status, rows = collect(db, alpha)
    assert status == "succeeded" and len(responses.calls) == 2
    assert set(rows) == {"contoso.com", "contoso.co.uk", "contoso.ie", "contoso.de"}
    assert rows["contoso.com"]["names"] == ["contoso.com", "mail.contoso.com"]
    for call in responses.calls:
        sent = call.request
        assert sent.method == "GET" and not sent.body and "Cookie" not in sent.headers
        assert sent.headers["User-Agent"] == "rdap-client"
        assert not re.search("sentry|secret-project|onmicrosoft|alpha", f"{sent.url} {sent.headers}", re.I)
    assert "Priya" not in json.dumps(rows)


@responses.activate
def test_an_unverified_domain_is_never_asked_about(db, alpha):
    give(db, alpha, unverified=("somebody-elses.com",))
    assert collect(db, alpha) == ("succeeded", {}) and not responses.calls


@responses.activate
def test_nothing_is_sent_while_its_off(db, two_tenants):
    alpha, beta = two_tenants
    tenants = [store.get_tenant(db, t) for t in two_tenants]
    for t in two_tenants:
        give(db, t, "contoso.com")
    assert not any(names.COLLECTOR in for_tenant(db, t) for t in tenants)
    assert collect(db, alpha)[0] == "failed"  # asked for by hand
    dd.switch_on(db)
    dd.leave_out(db, beta)
    assert [names.COLLECTOR in for_tenant(db, t) for t in tenants] == [True, False]
    assert collect(db, beta)[0] == "failed"
    db.execute("INSERT INTO settings (key, value) VALUES ('public_demo', '1')")
    assert collect(db, alpha)[0] == "failed" and not REGISTRY[names.COLLECTOR].applies(db, tenants[0])
    assert not responses.calls


def close(cfg, how: str) -> None:
    if how == "locked down":
        gate.close(cfg.data_dir, gate.LOCKDOWN, "boss", collect=True)
    else:
        gate.hold(cfg.data_dir, "boss", "a restore")


@responses.activate
@pytest.mark.parametrize("how", ["locked down", "restored"])
def test_nobody_is_asked_while_nothing_may_go_out(db, cfg, alpha, how):
    """Clients are still collected in both, so the collection itself doesn't stop."""
    give(db, alpha, "contoso.com")
    close(cfg, how)
    assert gate.collecting(cfg.data_dir) and names.COLLECTOR not in for_tenant(db, store.get_tenant(db, alpha))
    assert collect(db, alpha)[0] == "failed" and not responses.calls
    assert domain_lookups.shown(db, store.get_tenant(db, alpha))  # what's known stays on the page
    gate.lift(cfg.data_dir, gate.LOCKDOWN if how == "locked down" else gate.HOLD)
    responses.get(f"{COM}contoso.com", json=dd.answer("contoso.com"))
    assert collect(db, alpha)[0] == "succeeded" and len(responses.calls) == 1


@pytest.mark.parametrize("how", ["switched off", "left out", "paused", "locked down", "restored"])
def test_a_run_under_way_stops_when_its_told_to(db, cfg, alpha, how, monkeypatch):
    give(db, alpha, "a-one.com", "b-two.com", "c-three.com")

    asked = []

    def ask(found):
        asked.append(found.name)
        if how == "switched off":
            domain_lookups.switch(db, False, "admin")
        elif how == "left out":
            domain_lookups.leave_out(db, alpha, True, "admin")
        elif how == "paused":
            db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (alpha,))
        else:
            close(cfg, how)
        return names.read(dd.answer(found.name), found.name)

    monkeypatch.setattr(rdap, "ask", ask)
    collect(db, alpha)
    assert len(asked) == 1


# -- What an answer can't do --


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ({"status": 301, "headers": {"Location": "https://169.254.169.254/"}}, "elsewhere"),
        ({"status": 302, "headers": {"Location": f"{COM}other.com"}}, "elsewhere"),
        ({"status": 403}, "refused"),
        ({"status": 500}, "unreachable"),
        ({"body": "<html>"}, "unreadable"),
        ({"body": "[" * 200_000}, "unreadable"),
        ({"body": b"\xff\xfe"}, "unreadable"),
        ({"body": b" " * (rdap.MAX_BYTES + 1)}, "unreadable"),
        ({"json": dd.answer("somebody-else.com")}, "unreadable"),
        ({"json": []}, "unreadable"),
        ({"body": requests.exceptions.ConnectionError()}, "unreachable"),
        ({"body": requests.exceptions.SSLError()}, "unreachable"),
    ],
)
def test_bad_answers_only_say_it_couldnt_be_checked(db, alpha, reply, reason):
    give(db, alpha, "contoso.com")
    with responses.RequestsMock() as rsps:
        rsps.get(f"{COM}contoso.com", **reply)
        status, rows = collect(db, alpha)
        assert len(rsps.calls) == 1  # nothing followed, nothing tried again
    row = rows["contoso.com"]
    assert (status, row["outcome"], row["reason"]) == ("succeeded", names.FAILED, reason)
    assert "contoso.com" not in logged(db) and "rdap.verisign.com: 1 name not answered" in logged(db)


@responses.activate
def test_an_internal_address_is_never_asked(db, alpha, monkeypatch):
    give(db, alpha, "contoso.com")
    inside = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: inside)
    assert collect(db, alpha)[1]["contoso.com"]["reason"] == "private" and not responses.calls


@responses.activate
def test_no_record_is_only_urgent_on_a_second_day_without_dns(db, alpha, monkeypatch):
    give(db, alpha, "contoso.com")
    responses.get(f"{COM}contoso.com", status=404)
    row = collect(db, alpha)[1]["contoso.com"]
    assert (row["outcome"], row["reason"]) == (names.FAILED, "not_found")
    earlier = {**row, "triedAt": dd.at(-1).strftime(dd.ISO), "missingSince": dd.at(-1).date().isoformat()}
    for answer, outcome in ((["ns1.dns.example"], names.FAILED), (None, names.FAILED), ([], names.MISSING)):
        dd.store_rows(db, alpha, {"contoso.com": earlier})

        def lookup(name, kind, answer=answer):
            if answer is None:
                raise dnscheck.DnsError("timed out")
            return answer

        monkeypatch.setattr(dnscheck, "lookup", lookup)
        assert collect(db, alpha)[1]["contoso.com"]["outcome"] == outcome


# -- How often --


@responses.activate
def test_collecting_again_asks_nobody_twice(db, alpha):
    give(db, alpha, "contoso.com", "contoso.org")
    responses.get(f"{COM}contoso.com", json=dd.answer("contoso.com", ends=5))
    responses.get(f"{ORG}contoso.org", status=500)
    first = collect(db, alpha)[1]
    assert collect(db, alpha)[1] == first and len(responses.calls) == 2


def test_a_run_that_breaks_off_doesnt_start_again(db, alpha, monkeypatch):
    """The worker is killed while it waits for the second answer."""
    give(db, alpha, "a-one.com", "b-two.com", "c-three.com")
    asked = []

    def ask(found):
        asked.append(found.name)
        if len(asked) == 2:
            raise KeyboardInterrupt
        return names.read(dd.answer(found.name), found.name)

    monkeypatch.setattr(rdap, "ask", ask)
    with pytest.raises(KeyboardInterrupt):
        collect(db, alpha)
    db.execute("UPDATE runs SET lease_until = '2020-01-01T00:00:00Z' WHERE status = 'running'")
    assert store.expire_run_leases(db) == 1
    status, rows = collect(db, alpha)
    first, second, third = asked  # and nobody twice
    assert status == "succeeded" and len(rows) == 3
    assert [rows[n]["outcome"] for n in (first, second, third)] == [names.READ, names.FAILED, names.READ]
    monkeypatch.setattr("officesentry.collectors.domain_registration.DAILY", 3)
    give(db, alpha, "a-one.com", "b-two.com", "c-three.com", "d-four.com")
    collect(db, alpha)
    assert len(asked) == 3  # the one that got no answer counts towards the day


@responses.activate
def test_a_clients_share_of_a_day_is_capped(db, alpha):
    give(db, alpha, *(f"name{n}.com" for n in range(60)))
    responses.get(ANY, status=500)
    rows = collect(db, alpha)[1]
    assert len(responses.calls) == domain_registration.DAILY and len(rows) == 60
    collect(db, alpha)  # Collect now, over and over
    assert len(responses.calls) == domain_registration.DAILY


@responses.activate
def test_a_busy_registry_is_left_alone_for_every_client(db, alpha, two_tenants, clock):
    give(db, alpha, "a-one.com", "b-two.com", "contoso.org")
    give(db, two_tenants[1], "c-three.com")
    responses.get(re.compile(f"{re.escape(COM)}.*"), status=429, headers={"Retry-After": "7200"})
    responses.get(f"{ORG}contoso.org", json=dd.answer("contoso.org"))
    rows = collect(db, alpha)[1]
    assert sorted(r["outcome"] for r in rows.values()) == [names.FAILED, names.READ, names.WAITING]
    collect(db, two_tenants[1])
    assert len(responses.calls) == 2
    clock.now += 7300
    collect(db, two_tenants[1])
    assert len(responses.calls) == 3


def test_requests_are_spaced_out_and_counted(clock):
    pace = rdap.Pace(clock, clock.sleep)
    assert all(pace.turn("a.example", 60) for _ in range(3)) and pace.turn("b.example", 0)
    assert clock.slept == [rdap.APART, rdap.APART]
    pace.turn("a.example", 60)
    assert pace.turn("a.example", 60) and not pace.turn("a.example", 1)  # no patience for the wait
    for _ in range(rdap.DAILY):
        pace.turn("a.example", 60)
    clock.now += 100
    assert not pace.turn("a.example", 60) and pace.turn("b.example", 60)
    clock.now += 86400
    assert pace.turn("a.example", 60)


@pytest.mark.parametrize(
    ("value", "seconds"),
    [("120", 120), (None, rdap.PAUSE), ("soon", rdap.PAUSE), ("-5", rdap.PAUSE), ("Thu, 01 Jan 1970 00:00:00 GMT", 0)],
)
def test_how_long_a_busy_registry_asks_for(value, seconds):
    assert rdap._wait_asked(value) == seconds
    assert rdap._wait_asked("9" * 5000) > rdap.LONGEST_PAUSE  # and no more than a day of it is believed


# -- The settings page --

URL = "/admin/domain-lookups"


def test_the_page_says_who_would_be_asked_before_anything_is(db, client, two_tenants):
    make_user(db, "boss")
    login(client, "boss")
    give(db, two_tenants[0], "contoso.co.uk", "contoso.ie")
    page = client.get(URL).text
    assert (
        "Domain lookups are off" in page
        and "<strong>rdap.nominet.uk</strong>" in page
        and "rdap.verisign.com" not in page
    )
    # Left out in the same step that switches it on, so it's never asked about.
    client.post(URL, data={"enabled": "on", "clients": [two_tenants[1]]})
    assert domain_lookups.enabled(db) and domain_lookups.left_out(db, two_tenants[0])
    assert domain_lookups.asks(db, two_tenants[1]) and not domain_lookups.asks(db, two_tenants[0])
    assert "rdap.nominet.uk" not in client.get(URL).text
    client.post(URL, data={"enabled": "off"})
    assert not domain_lookups.enabled(db)
    said = [r["action"] for r in db.execute("SELECT action FROM audit_log ORDER BY id")]
    assert "domain_lookups_turned_on" in said and "domain_lookups_turned_off" in said
    assert client.post(URL, data={"enabled": "maybe"}).status_code == 400


@pytest.mark.parametrize("role", ["analyst", "client"])
def test_somebody_who_sees_only_some_clients_cant_open_it(db, client, two_tenants, role):
    make_user(db, "some", role=role, tenants=[two_tenants[0]])
    if role == "analyst":  # and is given settings all the same: it never counts without every client
        db.execute(
            "INSERT INTO user_access (user_id, capability, allow, created_at)"
            " SELECT id, 'settings.manage', 1, created_at FROM users WHERE username = 'some'"
        )
    login(client, "some", PASSWORD)
    assert client.get(URL).status_code == 403
    assert client.post(URL, data={"enabled": "on"}).status_code == 403 and not domain_lookups.enabled(db)


def test_a_client_is_left_out_on_its_own_page_too(db, client, alpha):
    make_user(db, "boss")
    login(client, "boss")
    url = f"/tenants/{alpha}/overrides"
    store.enqueue_run(db, alpha, names.COLLECTOR)
    assert "Its domain names" in client.get(url).text
    client.post(url, data={"key": client_settings.LOOKUP_KEY, "action": "save"})
    assert domain_lookups.left_out(db, alpha)
    assert not db.execute("SELECT 1 FROM runs WHERE status = 'queued'").fetchone()
    client.post(url, data={"key": client_settings.LOOKUP_KEY, "action": "clear"})
    assert domain_lookups.asks(db, alpha)


def test_putting_a_client_back_asks_who_you_are(db, client, alpha, confirming):
    """Its names go out again, as when lookups are turned on. Leaving one out never waits for a password."""
    make_user(db, "boss")
    login(client, "boss")
    db.execute("UPDATE sessions SET confirmed_at = NULL")
    url = f"/tenants/{alpha}/overrides"
    client.post(url, data={"key": client_settings.LOOKUP_KEY, "action": "save"})
    assert domain_lookups.left_out(db, alpha)
    back = {"key": client_settings.LOOKUP_KEY, "action": "clear"}
    asked = client.post(url, data=back)
    assert "or kept for one client" in asked.text and domain_lookups.left_out(db, alpha)
    client.post(url, data={**back, "confirm_password": PASSWORD})
    assert domain_lookups.asks(db, alpha)
