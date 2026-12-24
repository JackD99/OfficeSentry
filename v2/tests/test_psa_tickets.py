"""Tickets in ConnectWise PSA and HaloPSA: what both do alike (``ticketing.py``), and each one's own requests. The
services are stand-ins written from their documentation (``psadata.py``). Autotask's are in ``test_autotask.py``."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
import requests
import responses

from officesentry import (
    alerts,
    connectwise,
    gate,
    halopsa,
    outbound,
    outside_services,
    store,
    support,
    tasks,
    tenant_keys,
    ticketing,
)
from officesentry.crypto import Vault
from officesentry.db import audit, utcnow
from tests import psadata
from tests.conftest import login, make_user
from tests.test_alerts import add_finding, add_run, audit_rows, public_dns  # noqa: F401

SERVICES = {"connectwise": (connectwise.DESK, psadata.ConnectWise), "halopsa": (halopsa.DESK, psadata.HaloPSA)}
OWN = 250


@pytest.fixture
def web():
    with responses.RequestsMock(assert_all_requests_are_fired=False) as mock, pytest.MonkeyPatch.context() as patch:
        patch.setattr(responses, "add_callback", mock.add_callback)
        yield mock


@pytest.fixture(params=list(SERVICES))
def key(request):
    return request.param


@pytest.fixture
def desk(key):
    return SERVICES[key][0]


@pytest.fixture
def service(web, key, two_tenants):
    made = SERVICES[key][1]()
    made.companies = {OWN: ("Harbour IT", True), 174: ("Alpha Ltd", True), 175: ("Bravo Inc", True)}
    return made


@pytest.fixture
def worker(db, cfg):
    """The worker's vault: only it opens the services' keys."""
    vault = Vault(cfg.encryption_keys, tenant_keys.TenantKeys([tenant_keys.new_key()]))
    tenant_keys.reseal(db, vault)
    return vault


@pytest.fixture
def alerting(cfg, worker):
    return alerts.Alerting(cfg.base_url, worker)


def setting(desk, **values) -> dict:
    return {f"{desk.key}.{k}": v for k, v in values.items()}


@pytest.fixture
def on(db, cfg, vault, worker, desk, service, two_tenants):
    """Connected, checked, turned on and told, with Alpha matched to its company."""
    values = {"site": service.address, "own_company": str(OWN)}
    if desk.key == "connectwise":
        values |= {"company": service.company, "board": "2", "status": "21", "source": "51"}
    else:
        values |= {"ticket_type": "11"}
    desk.save_settings(db, setting(desk, **values))
    for name, secret in service.keys.items():
        outside_services.save_key(db, vault, desk.key, name, service.address, secret)
    outside_services.notice(db, cfg)
    desk.check(db, worker)
    desk.save_settings(db, setting(desk, enabled="1"))
    desk.set_company(db, two_tenants[0], {"company_id": 174, "name": "Alpha Ltd"}, "admin")
    service.requests.clear()
    return service


def rows(db, desk) -> list:
    return db.execute(f"SELECT * FROM {desk.key}_tickets ORDER BY id").fetchall()


def new_finding(db, alerting, tenant_id, **values):
    fid = add_finding(db, tenant_id, **{"severity": "critical", **values})
    return alerts.after_sync(db, alerting, store.get_tenant(db, tenant_id), {"opened": [fid]})


def later(**ago) -> datetime:
    return datetime.now(UTC) + timedelta(**ago)


# -- Connecting ----------------------------------------------------------------------------------------------------


def _drain(app, db, worker, cfg):
    tasks.drain(app, db, worker, cfg)


def test_connecting_from_the_page(client, app, db, cfg, worker, desk, service):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/admin/{desk.key}").get_data(as_text=True)
    assert "New, and not yet tried on a real" in page and "Not set up" in page
    form = {"min_severity": "high", "unmapped": "own", "events": list(ticketing.EVENTS), "enabled": "1"}
    form |= {"site": service.host.upper() + "/", **service.keys}
    if desk.key == "connectwise":
        form["company"] = service.company
    went = client.post(f"/admin/{desk.key}", data=form)
    # The portal has saved the keys, can't read them, and has asked for nothing itself.
    assert not service.requests and set(outside_services.saved(db, desk.key, service.address)) == set(service.keys)
    assert all(tenant_keys.is_sealed(r[0]) for r in db.execute("SELECT value_enc FROM service_keys"))
    page = client.get(went.headers["Location"]).get_data(as_text=True)
    assert "Waiting for the background worker" in page and "Tickets stay off until you choose the connection" in page
    progress = re.search(r'data-progress="([^"]+)"', page)[1]
    assert client.get(progress).get_json()["finished"] is False

    _drain(app, db, worker, cfg)

    assert client.get(progress).get_json()["finished"] is True
    page = client.get(went.headers["Location"]).get_data(as_text=True)
    assert f"Connected to {desk.name}: 3 active {'companies' if desk.key == 'connectwise' else 'clients'}" in page
    assert not [v for v in service.keys.values() if v in page]
    s = desk.settings(db)
    assert s[f"{desk.key}.enabled"] == "0" and desk.connected(s)
    (told,) = db.execute("SELECT detail FROM audit_log WHERE action = ?", (f"{desk.key}_settings_updated",)).fetchall()
    assert "changed=site," in told[0] and service.host not in told[0]  # never the address, and never a key
    everything = "\n".join(db.iterdump())
    assert not [v for v in service.keys.values() if v in everything]

    # What came back is offered, and tickets can be turned on once it's chosen.
    choose = {"own_company": f"Harbour IT (#{OWN})", "enabled": "1", "text": "all"}
    choose |= {f"priority_{p}": s[f"{desk.key}.priority_{p}"] for p in ticketing.PRIORITY_SEVERITIES}
    choose |= {"board": "2"} if desk.key == "connectwise" else {"ticket_type": "11"}
    blank = {name: "" for name in service.keys}
    went = client.post(f"/admin/{desk.key}", data=form | blank | choose | {"site": service.address})
    assert desk.ready(desk.settings(db))
    if desk.key == "connectwise":  # another board has its own statuses, so they're read
        _drain(app, db, worker, cfg)
        assert [c[1] for c in desk.choices(desk.settings(db))["statuses"]] == ["New"]
    else:
        assert went.headers["Location"].endswith("/admin/halopsa")  # nothing to read again


def test_a_new_address_needs_the_keys_again_and_forgets_the_old_account(client, db, desk, on, two_tenants, alerting):
    make_user(db, "admin")
    login(client, "admin")
    new_finding(db, alerting, two_tenants[0])
    form = {"min_severity": "high", "unmapped": "own", "site": "psa.other.example"}
    form |= {"company": on.company} if desk.key == "connectwise" else {}
    page = client.post(f"/admin/{desk.key}", data=form, follow_redirects=True).get_data(as_text=True)
    assert f"To connect to another account or address, enter its {desk.keys_word} as well." in page
    assert desk.settings(db)[f"{desk.key}.site"] == on.address

    before = outside_services.connected(db)[0]["change"]
    client.post(f"/admin/{desk.key}", data=form | on.keys)
    (now,) = outside_services.connected(db)
    assert (now["address"], now["change"] != before) == ("https://psa.other.example", True)
    assert not desk.mappings(db) and not desk.company_list(db)
    s = desk.settings(db)
    assert s[f"{desk.key}.enabled"] == "0" and s[f"{desk.key}.own_company"] == ""
    # The old account's tickets are listed, without a link that would open somebody else's.
    page = client.get(f"/admin/{desk.key}").get_data(as_text=True)
    assert "#7001" in page and desk.ticket_link(s, 7001) not in page.replace("&amp;", "&")

    client.post(f"/admin/{desk.key}", data=form | {"disconnect": "1"})
    assert not outside_services.connected(db) and not desk.credentials_saved(desk.settings(db))


def test_a_key_that_cannot_be_one_saves_nothing(client, db, desk, service):
    make_user(db, "admin")
    login(client, "admin")
    form = {"min_severity": "high", "unmapped": "own", "site": service.address, **service.keys}
    form |= {"company": "harbourit"} if desk.key == "connectwise" else {}
    last = desk.credentials[-1].field
    page = client.post(f"/admin/{desk.key}", data=form | {last: "\u201cabc\u201d"}, follow_redirects=True).get_data(
        as_text=True
    )
    assert "curly quote" in page and "settings saved" not in page
    assert not outside_services.connected(db) and desk.settings(db)[f"{desk.key}.site"] == ""


# -- Tickets -------------------------------------------------------------------------------------------------------


def test_new_findings_make_one_ticket_in_the_clients_company(db, desk, on, alerting, two_tenants):
    assert new_finding(db, alerting, two_tenants[0]) is True
    (ticket,) = on.tickets.values()
    assert ticket[on.title] == "Alpha Ltd: 1 new finding" and on.company_of(7001) == 174
    assert "ann@x.com" in on.details(7001) and "No MFA method registered" in on.details(7001)
    (row,) = rows(db, desk)
    assert (row["ticket_id"], row["company_id"], row["error"], row["retry_at"], row["details"]) == (
        7001,
        174,
        None,
        None,
        None,
    )
    assert audit_rows(db, "alert_sent")[-1]["detail"] == f"findings.new via {desk.key}, 1 finding"
    everything = "\n".join(db.iterdump())
    assert not [v for v in on.keys.values() if v in everything]


def test_a_client_without_a_company_uses_your_own_or_none(db, desk, on, alerting, two_tenants):
    bravo = two_tenants[1]
    assert new_finding(db, alerting, bravo) is True and on.company_of(7001) == OWN
    desk.save_settings(db, setting(desk, unmapped="skip"))
    assert new_finding(db, alerting, bravo, object_id="u2") is None and len(on.tickets) == 1


def test_a_problem_that_lasts_makes_one_ticket_and_a_private_note_when_it_clears(db, desk, on, alerting):
    problem = alerts.Message(
        "system.backups", "Last night's backup failed", "Disk full.", "https://os/x", severity="high", key="b"
    )
    assert alerts.deliver(db, alerting, problem) is True
    assert alerts.deliver(db, alerting, problem) is None
    assert len(on.tickets) == 1 and on.company_of(7001) == OWN
    assert on.tickets[7001][on.title] == "Office Sentry: 1 problem to check"
    on.notes.clear()
    cleared = alerts.Message(
        "system.backups", "Backups work again", "All good.", "https://os/x", key="b", resolves=True
    )
    assert alerts.deliver(db, alerting, cleared) is True
    (note,) = on.notes
    assert "All good." in json.dumps(note) and rows(db, desk)[0]["resolved_at"]


def test_a_title_never_says_what_happened(db, desk, on, alerting, two_tenants):
    """One change is its own alert title, with the names in it."""
    tenant = dict(store.get_tenant(db, two_tenants[0]))
    secret = "Pat Reyes was made a Global Administrator"
    for n, event in enumerate(("activity.changes", "audit.activity"), 1):
        item = alerts.Item("high", secret, "pat@alpha.example", "by eve@evil.example")
        message = alerts.Message(event, f"Alpha Ltd: {secret}", secret, "https://os/x", tenant, [item], 1)
        assert alerts.deliver(db, alerting, message) is True
        ticket = on.tickets[7000 + n]
        assert ticket[on.title] in ("Alpha Ltd: 1 change to check", "Alpha Ltd: 1 file or mailbox alert to check")
        assert secret in on.details(7000 + n) and "eve@evil.example" in on.details(7000 + n)
    assert not [r for r in rows(db, desk) if "Pat" in r["title"]]


def test_only_the_title_and_the_link(db, desk, on, alerting, two_tenants):
    desk.save_settings(db, setting(desk, text="link"))
    new_finding(db, alerting, two_tenants[0])
    said = json.dumps([on.tickets[7001], on.notes])
    assert f"/tenants/{two_tenants[0]}" in said and "Alpha Ltd: 1 new finding" in said
    assert "ann@x.com" not in said and "MFA" not in said and not on.notes


# -- Trying again --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer", [(503, ""), (201, "<html>"), requests.ReadTimeout(), requests.ConnectionError("cut")]
)
def test_a_ticket_whose_answer_was_lost_is_not_made_twice(db, desk, on, alerting, two_tenants, answer):
    on.fail("POST", on.ticket_path, answer, after=True)
    assert new_finding(db, alerting, two_tenants[0]) is False
    (row,) = rows(db, desk)
    assert row["ticket_id"] is None and row["retry_at"] and len(on.tickets) == 1
    assert desk.retry_due(db, alerting.vault, datetime.now(UTC)) == 0  # not due yet
    assert desk.retry_due(db, alerting.vault, later(minutes=6)) == 1
    (row,) = rows(db, desk)
    assert (row["ticket_id"], row["retry_at"], row["details"]) == (7001, None, None) and len(on.tickets) == 1
    assert "ann@x.com" in on.details(7001)


def test_a_ticket_that_never_arrived_is_sent_again(db, desk, on, alerting, two_tenants):
    on.fail("POST", on.ticket_path, (429, {"message": "Too many"}))
    assert new_finding(db, alerting, two_tenants[0]) is False
    assert "Trying again in 5 minutes" in audit_rows(db, "alert_failed")[-1]["detail"]
    desk.retry_due(db, alerting.vault, later(minutes=6))
    assert len(on.tickets) == 1 and rows(db, desk)[0]["ticket_id"] == 7001


@pytest.mark.parametrize("how", ["refused", "ignored"])
def test_when_it_cannot_tell_it_does_not_send_a_second_ticket(db, desk, on, alerting, two_tenants, how):
    """The search is refused, or answers with tickets that have nothing to do with the question."""
    on.fail("POST", on.ticket_path, (503, ""), after=True)
    new_finding(db, alerting, two_tenants[0])
    other = [{"id": 1, "summary": "Printer"}]
    ignored = other if desk.key == "connectwise" else {"record_count": 1, "tickets": other}
    on.fail("GET", on.ticket_path, (400, "") if how == "refused" else (200, ignored))
    desk.retry_due(db, alerting.vault, later(minutes=6))
    (row,) = rows(db, desk)
    assert len(on.tickets) == 1 and row["ticket_id"] is None and row["retry_at"] is None
    assert row["error"].startswith("Couldn't look for a ticket an earlier try made, so it wasn't sent again")


def test_a_ticket_it_refuses_is_not_tried_again(db, desk, on, alerting, two_tenants):
    on.fail("POST", on.ticket_path, (400, {"message": "The type field is required."}))
    assert new_finding(db, alerting, two_tenants[0]) is False
    (row,) = rows(db, desk)
    assert row["retry_at"] is None and "HTTP 400: The type field is required." in row["error"]


def test_nothing_is_sent_during_a_lockdown_and_the_ticket_waits(db, cfg, desk, on, alerting, two_tenants):
    on.fail("POST", on.ticket_path, (429, ""))
    new_finding(db, alerting, two_tenants[0])
    on.requests.clear()
    gate.close(cfg.data_dir, gate.LOCKDOWN, "boss")
    assert desk.retry_due(db, alerting.vault, later(minutes=6)) == 0
    assert not on.requests and rows(db, desk)[0]["retry_at"]
    gate.lift(cfg.data_dir, gate.LOCKDOWN)
    desk.retry_due(db, alerting.vault, later(minutes=6))
    assert len(on.tickets) == 1


# -- A match that turned out wrong ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "said"),
    [(("Contoso Ltd", True), "is now Contoso Ltd"), (("Alpha Ltd", False), "any more"), (None, "any more")],
)
def test_a_ticket_is_held_when_the_company_is_not_the_one_matched(
    client, app, db, cfg, desk, on, alerting, two_tenants, now, said
):
    alpha = two_tenants[0]
    if now:
        on.companies[174] = now
    else:
        del on.companies[174]
    assert new_finding(db, alerting, alpha) is False
    (row,) = rows(db, desk)
    assert not on.tickets and row["error"].startswith(ticketing.HELD) and said in row["error"]
    assert row["retry_at"] is None and "ann@x.com" not in row["error"]
    make_user(db, "admin")
    login(client, "admin")
    assert "Waiting for you" in client.get(f"/admin/{desk.key}").get_data(as_text=True)

    # Matched to the right one, it goes there by itself.
    desk.set_company(db, alpha, {"company_id": 175, "name": "Bravo Inc"}, "admin")
    assert desk.retry_due(db, alerting.vault, later()) == 1
    assert on.company_of(7001) == 175 and rows(db, desk)[0]["company_id"] == 175


def test_a_renamed_company_is_confirmed_on_the_page(client, app, db, cfg, worker, desk, on, two_tenants):
    alpha = two_tenants[0]
    on.companies[174] = ("Alpha Holdings", True)
    desk.check(db, worker)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/admin/{desk.key}").get_data(as_text=True)
    assert "Renamed" in page and "It&#39;s called Alpha Holdings now" in page.replace("It's", "It&#39;s")
    box = {f"company-{alpha}": "Alpha Ltd (#174)"}
    client.post(f"/admin/{desk.key}/companies", data=box)  # saved without the tick: nothing's confirmed
    assert desk.mappings(db)[alpha]["company_name"] == "Alpha Ltd"
    client.post(f"/admin/{desk.key}/companies", data=box | {f"use-{alpha}": "174"})
    assert desk.mappings(db)[alpha]["company_name"] == "Alpha Holdings"


def test_a_match_that_could_be_a_mistake_is_asked_about(client, db, desk, on, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "admin")
    login(client, "admin")
    url = f"/admin/{desk.key}/companies"
    # Already somebody else's, and another name. The page asks, and saves nothing yet.
    page = client.post(url, data={f"company-{bravo}": "Alpha Ltd (#174)"}).get_data(as_text=True)
    assert "Are these matches right?" in page and "already matched to Alpha Ltd" in page and "not Bravo Inc" in page
    assert bravo not in desk.mappings(db)
    # Not ticked, or ticked for another company than the one asked about: left as it is.
    asked = {f"company-{bravo}": "Alpha Ltd (#174)", "asked": "1"}
    for sure in ({}, {f"sure-{bravo}": "175"}):
        client.post(url, data=asked | sure)
        assert bravo not in desk.mappings(db)
    client.post(url, data=asked | {f"sure-{bravo}": "174"})
    assert desk.mappings(db)[bravo]["company_id"] == 174
    assert "Shared with Bravo Inc" in client.get(f"/admin/{desk.key}").get_data(as_text=True)
    # The right name needs no second question. Two clients in one post are checked against each other too.
    client.post(url, data={f"company-{bravo}": "Bravo Inc (#175)"})
    assert desk.mappings(db)[bravo]["company_id"] == 175
    client.post(url, data={f"company-{alpha}": "", f"company-{bravo}": ""})
    page = client.post(
        url, data={f"company-{alpha}": "Alpha Ltd (#174)", f"company-{bravo}": "Alpha Ltd (#174)"}
    ).get_data(as_text=True)
    assert "already matched to Alpha Ltd" in page and desk.mappings(db).keys() == {alpha}


def test_tickets_made_in_the_wrong_company_are_listed_and_left_alone(client, db, desk, on, alerting, two_tenants):
    alpha = two_tenants[0]
    new_finding(db, alerting, alpha)
    before = json.dumps(on.tickets)
    s = desk.settings(db)
    assert not desk.elsewhere(db, s)
    desk.set_company(db, alpha, {"company_id": 175, "name": "Bravo Inc"}, "admin")
    on.requests.clear()
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/admin/{desk.key}").get_data(as_text=True)
    part = page.split('id="elsewhere"')[1].split("</section>")[0]
    assert "Alpha Ltd (#174)" in part and "#7001" in part and desk.ticket_link(s, 7001) in part.replace("&amp;", "&")
    assert json.dumps(on.tickets) == before and not on.requests


def test_details_never_follow_a_ticket_into_the_wrong_company(client, db, web, on, alerting, two_tenants, desk):
    """HaloPSA's details are a note of their own. When the match was put right before it was added, it stays here."""
    if not desk.details_in_note:
        pytest.skip("its details are in the ticket")
    on.fail("POST", on.note_path, (429, ""))
    new_finding(db, alerting, two_tenants[0])
    assert on.company_of(7001) == 174 and rows(db, desk)[0]["details"]
    desk.set_company(db, two_tenants[0], {"company_id": 175, "name": "Bravo Inc"}, "admin")
    desk.retry_due(db, alerting.vault, later(minutes=6))
    (row,) = rows(db, desk)
    assert not on.notes and len(on.tickets) == 1
    assert row["details"] is None and row["retry_at"] is None and "isn't the client's match any more" in row["error"]
    assert [r["ticket_id"] for r in desk.elsewhere(db, desk.settings(db))] == [7001]
    make_user(db, "admin")
    login(client, "admin")
    recent = client.get(f"/admin/{desk.key}").get_data(as_text=True).split('id="tickets"')[1].split("</section>")[0]
    assert "Without its details" in recent and "Try again" not in recent


def test_a_ticket_in_the_wrong_company_is_only_told_that_it_cleared(db, desk, on, alerting, two_tenants):
    tenant = store.get_tenant(db, two_tenants[0])
    failed = alerts.Message("collection.failed", "x", "ann@x.com broke it", "https://os.example", tenant, key="c:1")
    assert alerts.deliver(db, alerting, failed) is True
    desk.set_company(db, tenant["id"], {"company_id": 175, "name": "Bravo Inc"}, "admin")
    on.notes.clear()
    again = alerts.Message("collection.recovered", "x", "ann@x.com fixed it", "https://os.example", tenant, key="c:1")
    again.resolves = True
    assert alerts.deliver(db, alerting, again) is True
    said = json.dumps(on.notes)
    assert len(on.notes) == 1 and "has cleared" in said and "ann@x.com" not in said


def test_a_ticket_found_after_two_matches_is_listed_where_it_is(db, desk, on, alerting, two_tenants):
    """The first try never arrives. The second is made in the wrong company, and its answer is lost."""
    alpha = two_tenants[0]
    on.fail("POST", on.ticket_path, (429, ""))
    new_finding(db, alerting, alpha)
    desk.set_company(db, alpha, {"company_id": 175, "name": "Bravo Inc"}, "admin")
    on.fail("POST", on.ticket_path, (503, ""), after=True)
    desk.retry_due(db, alerting.vault, later(minutes=6))
    desk.set_company(db, alpha, {"company_id": 174, "name": "Alpha Ltd"}, "admin")
    desk.retry_due(db, alerting.vault, later(hours=3))
    (row,) = rows(db, desk)
    assert len(on.tickets) == 1 and (row["ticket_id"], row["company_id"]) == (7001, 175)
    assert [r["ticket_id"] for r in desk.elsewhere(db, desk.settings(db))] == [7001]
    assert not on.notes  # HaloPSA's details


def test_a_match_nobody_looked_at_is_pointed_out_once(client, db, desk, on, two_tenants):
    alpha, bravo = two_tenants
    desk.set_company(db, bravo, {"company_id": 174, "name": "Alpha Ltd"}, "admin")
    db.execute(f"UPDATE {desk.key}_companies SET checked = 0")  # as every match from before is
    make_user(db, "admin")
    login(client, "admin")

    def page():
        return client.get(f"/admin/{desk.key}").get_data(as_text=True)

    assert "1 match to look at." in page() and page().count("Not the same name") == 1  # Alpha's is called Alpha Ltd
    box = {f"company-{alpha}": "Alpha Ltd (#174)", f"company-{bravo}": "Alpha Ltd (#174)"}
    client.post(f"/admin/{desk.key}/companies", data=box)  # saving the page isn't looking at it
    assert "Not the same name" in page()
    client.post(f"/admin/{desk.key}/companies", data=box | {f"use-{bravo}": "174"})
    assert "Not the same name" not in page()
    assert "looked at, and right" in audit_rows(db, f"{desk.key}_company_matched")[-1]["detail"]


def test_tickets_that_wait_are_counted_where_alerts_go(client, db, desk, on, alerting, two_tenants):
    on.companies[174] = ("Contoso Ltd", True)
    new_finding(db, alerting, two_tenants[0])
    make_user(db, "admin")
    login(client, "admin")
    assert "1 ticket waiting for you" in client.get("/admin/alerts").get_data(as_text=True)


def test_a_ticket_that_cleared_during_the_round_is_not_sent(db, desk, on, alerting, two_tenants, monkeypatch):
    for n in range(2):
        on.fail("POST", on.ticket_path, (429, ""))
        new_finding(db, alerting, two_tenants[0], object_id=f"u{n}")
    first, second = (r["id"] for r in rows(db, desk))
    create = type(desk).create_ticket

    def slow(self, client, ticket):
        db.execute(f"UPDATE {desk.key}_tickets SET resolved_at = ?, retry_at = NULL WHERE id = ?", (utcnow(), second))
        return create(self, client, ticket)

    monkeypatch.setattr(type(desk), "create_ticket", slow)
    assert desk.retry_due(db, alerting.vault, later(minutes=6)) == 1
    assert len(on.tickets) == 1 and [r["ticket_id"] for r in rows(db, desk)] == [7001, None]


def test_a_worker_that_restarts_makes_one_test_ticket(db, cfg, app, worker, desk, on, monkeypatch):
    task = outside_services.queue(db, desk.key, "test", "admin")

    class Stopped(BaseException):
        pass

    def stops(self, client, ticket):
        raise Stopped

    with monkeypatch.context() as patch:
        patch.setattr(type(desk), "create_ticket", stops)
        with pytest.raises(Stopped):
            _drain(app, db, worker, cfg)
    db.execute("UPDATE tasks SET status = 'queued', lease_until = NULL WHERE id = ?", (task,))
    _drain(app, db, worker, cfg)
    assert "restarted" in outside_services.view(db, task, desk.key, "admin")["text"] and len(rows(db, desk)) == 1
    desk.retry_due(db, worker, later(minutes=6))
    assert len(on.tickets) == 1 and rows(db, desk)[0]["ticket_id"] == 7001


def test_the_log_and_the_support_package_have_no_names_from_the_psa(db, cfg, worker, desk, on, alerting, two_tenants):
    """Why a ticket failed is on the page in full. The activity log says it without the PSA's own words, the names of
    companies or the address, and the package leaves out the companies a client was matched to before."""
    alpha = two_tenants[0]
    theirs = {"message": "Jane Chiefexec isn't allowed"}
    on.fail("POST", on.ticket_path, (400, theirs))
    new_finding(db, alerting, alpha)
    on.companies[174] = ("Zebrafish Holdings", True)
    new_finding(db, alerting, alpha, object_id="u2")
    refused, held = rows(db, desk)
    assert "Jane Chiefexec" in refused["error"] and "Zebrafish Holdings" in held["error"]
    on.companies[174] = ("Alpha Ltd", True)
    for press, given in ((ticketing.press_test, {"base_url": "x"}), (ticketing.press_retry, {"ticket": held["id"]})):
        on.fail("POST", on.ticket_path, (400, theirs))
        with pytest.raises(ticketing.TicketError, match="Jane Chiefexec"):  # said to whoever pressed it
            press(desk, db, worker, "admin", **given)
    on.fail("GET", "/.*", outbound.NotPublic(on.host, "10.0.0.5"))
    with pytest.raises(ticketing.TicketError, match=re.escape(on.host)):
        ticketing.press_check(desk, db, worker, "admin")
    for company in ({"company_id": 175, "name": "Quillfeather Partners"}, None):
        audit(db, "admin", f"{desk.key}_company_matched", alpha, desk.set_company(db, alpha, company, "admin"))
    log = "\n".join(r["detail"] for r in db.execute("SELECT detail FROM audit_log WHERE action LIKE '%failed'"))
    assert log.count("HTTP 400.") == 3 and "another name than when it was matched" in log
    assert f"Couldn't connect to {desk.name}. Its settings page says why." in log
    package = b"".join(support.build(db, cfg).files.values()).decode()
    for word in ("Jane", "Zebrafish", on.host):
        assert word not in log and word not in package
    assert "Quillfeather" not in package


def test_trying_again_and_a_test_ticket_from_the_page(client, app, db, cfg, worker, desk, on, alerting, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    on.fail("POST", on.ticket_path, (400, {"message": "No."}))
    new_finding(db, alerting, two_tenants[0])
    failed = rows(db, desk)[0]["id"]
    for path, said in ((f"tickets/{failed}/retry", "Ticket #7001 created."), ("test", "Test ticket #7002 created")):
        went = client.post(f"/admin/{desk.key}/{path}")
        _drain(app, db, worker, cfg)
        assert said in client.get(went.headers["Location"]).get_data(as_text=True)
    assert on.company_of(7001) == 174 and on.company_of(7002) == OWN
    assert client.post(f"/admin/{desk.key}/tickets/99999/retry").status_code == 404


# -- ConnectWise's own ---------------------------------------------------------------------------------------------

only_connectwise = pytest.mark.parametrize("key", ["connectwise"], indirect=True)
only_halopsa = pytest.mark.parametrize("key", ["halopsa"], indirect=True)


@only_connectwise
def test_what_connectwise_is_sent(web, db, desk, on, alerting, two_tenants):
    desk.save_settings(db, setting(desk, due_hours="24"))
    new_finding(db, alerting, two_tenants[0])
    ticket = dict(on.tickets[7001])
    text = ticket.pop("initialInternalAnalysis")
    assert text.startswith("Office Sentry found 1 new or returning issue") and "ann@x.com" in text
    assert re.fullmatch(r"officesentry-[0-9a-f]{16}", ticket.pop("externalXRef"))
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", ticket.pop("requiredDate"))
    assert ticket == {  # no contact, and nothing in the discussion, which is what clients see
        "summary": "Alpha Ltd: 1 new finding",
        "company": {"id": 174},
        "board": {"id": 2},
        "status": {"id": 21},
        "source": {"id": 51},
        "priority": {"id": 6},
        "automaticEmailContactFlag": False,
        "automaticEmailCcFlag": False,
    }
    assert web.calls[-1].request.headers["clientId"] == on.keys["client_id"]


@only_connectwise
def test_connectwise_notes_are_internal_only(db, desk, on, alerting, two_tenants):
    alerts.save_settings(db, {"alerts.on_failures": "1", "alerts.on_recovery": "1"})
    add_run(db, two_tenants[0], "succeeded")
    alerts.after_run(db, alerting, add_run(db, two_tenants[0], "failed", error="x"), "failed")
    alerts.after_run(db, alerting, add_run(db, two_tenants[0], "succeeded"), "succeeded")
    (note,) = on.notes
    assert "Added by Office Sentry." in note.pop("text")
    assert note == {
        "ticketId": 7001,
        "internalAnalysisFlag": True,
        "detailDescriptionFlag": False,
        "resolutionFlag": False,
        "processNotifications": False,
    }


@only_connectwise
def test_what_connectwise_offers(db, desk, on, worker):
    found = desk.choices(desk.settings(db))
    assert found["board"] == [[2, "Alerts", False], [1, "Service desk", False]]  # no projects, none that's off
    assert found["statuses"] == [[21, "New", True]] and found["types"] == [[31, "Security", False]]
    # By how severe ConnectWise says each priority is, whatever it's called.
    s = desk.settings(db)
    assert [s[f"connectwise.priority_{p}"] for p in ticketing.PRIORITY_SEVERITIES] == ["6", "7", "8", "9"]
    on.companies |= {n: (f"Client {n}", True) for n in range(1000, 2500)}  # more than a page
    assert desk.check(db, worker).companies == 1503 and on.sent("GET", "/company/companies") == 2


@only_connectwise
def test_connectwise_refusals_say_what_to_check(db, desk, on, alerting, two_tenants):
    for status, body, said in (
        (401, {"code": "Unauthorized"}, "check the company, both keys and the client ID"),
        (403, {"code": "Forbidden", "message": "No rights."}, "check its security role. It said: No rights."),
        (404, "", "check the address"),
    ):
        on.fail("POST", on.ticket_path, (status, body))
        new_finding(db, alerting, two_tenants[0], object_id=str(status))
        assert said in rows(db, desk)[-1]["error"]


# -- HaloPSA's own -------------------------------------------------------------------------------------------------


@only_halopsa
def test_what_halopsa_is_sent(db, desk, on, alerting, two_tenants):
    """Nothing it documents hides a ticket's own text, so what was found is only in the hidden note."""
    new_finding(db, alerting, two_tenants[0])
    ticket = dict(on.tickets[7001])
    reference = ticket.pop("third_party_id_string")
    assert re.fullmatch(r"officesentry-[0-9a-f]{16}", reference)
    text = ticket.pop("details")
    assert text.startswith("Office Sentry has something for you to check.") and f"/tenants/{two_tenants[0]}" in text
    assert "ann@x.com" not in text and "MFA" not in text
    assert ticket == {
        "summary": "Alpha Ltd: 1 new finding",
        "client_id": 174,
        "tickettype_id": 11,
        "priority_id": 1,
        "sendack": False,
    }
    (note,) = on.notes
    assert "ann@x.com" in note["note"] and note["note"].endswith(f"Reference: {reference}")
    assert {k: v for k, v in note.items() if k != "note"} == {
        "ticket_id": 7001,
        "outcome": "Office Sentry",
        "hiddenfromuser": True,
        "sendemail": False,
    }
    assert on.scope == "read:tickets edit:tickets read:customers"


@only_halopsa
@pytest.mark.parametrize("arrived", [True, False])
def test_a_halopsa_note_that_failed_is_tried_again_and_not_the_ticket(db, desk, on, alerting, two_tenants, arrived):
    on.fail("POST", on.note_path, (503, ""), after=arrived)
    assert new_finding(db, alerting, two_tenants[0]) is False
    (row,) = rows(db, desk)
    assert row["ticket_id"] == 7001 and row["error"].startswith("The ticket was created without its details")
    assert row["details"] and row["retry_at"]
    desk.retry_due(db, alerting.vault, later(minutes=6))
    (row,) = rows(db, desk)
    assert row["details"] is None and row["error"] is None
    assert len(on.tickets) == 1 and len(on.notes) == 1


@only_halopsa
def test_nothing_that_would_change_a_halopsa_ticket_can_be_sent(db, cfg, desk, on, worker):
    """A POST with an ``id`` in it changes what has that ID, and a note can carry a new status."""
    client = desk.client_for(db, worker, desk.settings(db))
    for path, body in (
        ("Tickets", [{"id": 7001, "summary": "x"}]),
        ("Tickets", [{"summary": "x"}, {"id": 7001, "summary": "x"}]),
        ("Tickets", {"id": 7001, "summary": "x"}),
        ("Actions", [{"id": 1, "ticket_id": 7001, "outcome": "x", "note": "x"}]),
        ("Actions", [{"ticket_id": 7001, "outcome": "x", "note": "x", "new_status": 9}]),
        ("Actions", [{"ticket_id": 7001, "outcome": "x", "note": "x", "ticket": {"status_id": 9}}]),
        ("Client", [{"id": 174, "name": "x"}]),
    ):
        with pytest.raises(halopsa.HaloError, match="doesn't send that"):
            client._call("POST", path, body=body)
    assert on.sent("POST", "/api/Tickets") == on.sent("POST", "/api/Actions") == 0


@only_halopsa
def test_halopsa_signs_in_again_when_its_token_ran_out(db, desk, on, alerting, two_tenants):
    on.fail("GET", r"/api/Client/\d+", (401, ""))
    assert new_finding(db, alerting, two_tenants[0]) is False
    desk.retry_due(db, alerting.vault, later(minutes=6))
    assert len(on.tickets) == 1 and on.token not in "\n".join(db.iterdump())


@only_halopsa
def test_what_halopsa_offers(db, desk, on):
    found = desk.choices(desk.settings(db))
    assert found["tickettype_id"] == [[11, "Alert", False]] and found["team_id"] == [[41, "Service desk", False]]
    assert [c["name"] for c in desk.company_list(db)] == ["Alpha Ltd", "Bravo Inc", "Harbour IT"]  # and not Unknown


def test_the_record_of_a_ticket_is_kept_from_the_start(db, desk, two_tenants):
    """So a worker that stops before the service answers leaves one that's tried again, after looking for it."""
    message = alerts.Message("findings.new", "T", "", "", dict(store.get_tenant(db, two_tenants[0])), [], key="k")
    desk._record(db, message, {}, datetime.now(UTC))
    assert rows(db, desk)[0]["retry_at"] > utcnow()
