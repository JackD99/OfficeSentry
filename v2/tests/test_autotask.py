"""Autotask PSA: the connection, each client's company, and a ticket for the alerts the MSP chooses."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import requests
import responses

from officesentry import alerts, autotask, store
from officesentry.db import utcnow
from tests.conftest import login, make_user
from tests.test_alerts import add_finding, add_run, audit_rows, public_dns  # noqa: F401

API = "https://webservices5.autotask.net/ATServicesRest/"
WEB = "https://ww5.autotask.net/"
TICKETS = f"{API}v1.0/Tickets"
NOTES = f"{API}v1.0/TicketNotes"
SECRET = "AtSecret*4kq9"
CODE = "TRACKINGID12345"
CHOICES = {
    "status": [[1, "New", True], [5, "Complete", False], [8, "In Progress", False]],
    "priority": [[4, "Critical", False], [1, "High", False], [2, "Medium", True], [3, "Low", False]],
    "queueID": [[29682833, "Monitoring Alert", False], [29683354, "Level I Support", False]],
    "ticketType": [[1, "Service Request", True], [5, "Alert", False]],
    "source": [[8, "Monitoring Alert", False], [2, "Phone", True]],
    "note.noteType": [[1, "Task Summary", True], [13, "Workflow Rule Note", False]],
    "note.publish": [[1, "All Autotask Users", True], [2, "Internal Project Team", False]],
}


@pytest.fixture
def alerting(cfg, vault):
    return alerts.Alerting(cfg.base_url, vault)


def connect(db, vault, **values):
    """Autotask connected, checked and turned on, with tickets for every alert it offers."""
    autotask.save_settings(
        db,
        {
            "autotask.enabled": "1",
            "autotask.username": "officesentry@msp.example",
            "autotask.secret_enc": vault.encrypt(SECRET),
            "autotask.code_enc": vault.encrypt(CODE),
            "autotask.zone_api": API,
            "autotask.zone_web": WEB,
            "autotask.checked_at": utcnow(),
            "autotask.choices": json.dumps(CHOICES),
            "autotask.status": "1",
            "autotask.priority_critical": "4",
            "autotask.priority_high": "1",
            "autotask.priority_medium": "2",
            "autotask.priority_low": "3",
            "autotask.queue": "29682833",
            **values,
        },
    )


def companies(db, *rows):
    db.executemany("INSERT INTO autotask_company_list (company_id, name, company_type) VALUES (?, ?, 1)", rows)


def created(rsps, i=-1) -> dict:
    return json.loads(rsps.calls[i].request.body)


def finds(*items):
    """What Autotask answers when a ticket is looked for by its external ID: ``items``, or none."""
    return responses.get(f"{TICKETS}/query", json={"items": list(items), "pageDetails": {}})


def tickets(db) -> list:
    return db.execute("SELECT * FROM autotask_tickets ORDER BY id").fetchall()


def accepts_tickets(ticket_id=9001, number="T20261024.0001"):
    responses.post(TICKETS, json={"itemId": ticket_id})
    responses.get(f"{TICKETS}/{ticket_id}", json={"item": {"id": ticket_id, "ticketNumber": number}})


def names_company(company_id=174, name="Alpha Ltd"):
    """What Autotask calls an active company now, read before each ticket for a matched client."""
    items = [{"id": company_id, "companyName": name}] if name else []
    return responses.get(f"{API}v1.0/Companies/query", json={"items": items, "pageDetails": {}})


# -- Connecting ------------------------------------------------------------------


def _fields(*fields):
    return {
        "fields": [
            {
                "name": name,
                "isPickList": True,
                "picklistValues": [
                    {"value": str(v), "label": label, "isDefaultValue": default, "sortOrder": i, "isActive": True}
                    for i, (v, label, default) in enumerate(values)
                ]
                + [{"value": "99", "label": "Retired", "isDefaultValue": False, "sortOrder": 0, "isActive": False}],
            }
            for name, values in fields
        ]
        + [{"name": "title", "isPickList": False}]
    }


@responses.activate
def test_checking_finds_the_zone_and_reads_choices_and_companies(db, vault):
    autotask.save_settings(
        db,
        {
            "autotask.username": "officesentry@msp.example",
            "autotask.secret_enc": vault.encrypt(SECRET),
            "autotask.code_enc": vault.encrypt(CODE),
        },
    )
    zone = responses.get(
        autotask.ZONE_LOOKUP,
        json={"zoneName": "America East 3", "url": API, "webUrl": WEB, "ci": 5},
        match=[responses.matchers.query_param_matcher({"user": "officesentry@msp.example"})],
    )
    ticket_fields = [(f, CHOICES[f]) for f in ("status", "priority", "queueID", "ticketType", "source")]
    responses.get(f"{TICKETS}/entityInformation/fields", json=_fields(*ticket_fields))
    responses.get(
        f"{NOTES}/entityInformation/fields",
        json=_fields(("noteType", CHOICES["note.noteType"]), ("publish", CHOICES["note.publish"])),
    )
    second = f"{API}v1.0/Companies/query/next?paging=abc"
    responses.get(
        f"{API}v1.0/Companies/query",
        json={
            "items": [{"id": 0, "companyName": "Harbour IT", "companyType": 5}, {"id": 174, "companyName": "Alpha"}],
            "pageDetails": {"count": 2, "nextPageUrl": second},
        },
    )
    responses.get(second, json={"items": [{"id": 175, "companyName": "Bravo Inc"}], "pageDetails": {"count": 1}})

    checked = autotask.check(db, vault)

    assert (checked.companies, checked.queues) == (3, 2)
    assert zone.call_count == 1 and "Secret" not in responses.calls[0].request.headers  # the lookup needs none
    sent = responses.calls[1].request.headers
    assert (sent["Username"], sent["Secret"], sent["ApiIntegrationCode"]) == ("officesentry@msp.example", SECRET, CODE)
    query = json.loads(responses.calls[3].request.params["search"])
    assert query == {
        "filter": [{"op": "eq", "field": "isActive", "value": True}],
        "IncludeFields": ["id", "companyName", "companyType"],
    }
    s = autotask.settings(db)
    assert (s["autotask.zone_api"], s["autotask.zone_web"]) == (API, WEB)
    assert autotask.choices(s) == {k: v for k, v in CHOICES.items()}  # the inactive choice is left out
    # What nobody chose yet: Autotask's default status and the priorities named like each severity.
    assert s["autotask.status"] == "1"
    assert [s[f"autotask.priority_{p}"] for p in autotask.PRIORITY_SEVERITIES] == ["4", "1", "2", "3"]
    assert [tuple(r) for r in autotask.company_list(db)] == [
        (174, "Alpha", None),
        (175, "Bravo Inc", None),
        (0, "Harbour IT", 5),
    ]


@responses.activate
def test_a_zone_outside_autotask_is_refused(db, vault):
    autotask.save_settings(
        db,
        {
            "autotask.username": "u@x",
            "autotask.secret_enc": vault.encrypt("s"),
            "autotask.code_enc": vault.encrypt("c"),
        },
    )
    responses.get(autotask.ZONE_LOOKUP, json={"url": "https://evil.example/ATServicesRest/", "webUrl": WEB})
    with pytest.raises(autotask.AutotaskError, match="outside autotask.net"):
        autotask.check(db, vault)
    responses.get(autotask.ZONE_LOOKUP, json={"url": "http://webservices5.autotask.net/x/", "webUrl": WEB})
    with pytest.raises(autotask.AutotaskError, match="outside autotask.net"):
        autotask.check(db, vault)
    assert len(responses.calls) == 2  # nothing was sent anywhere else
    assert autotask.settings(db)["autotask.zone_api"] == ""


@responses.activate
def test_a_refused_api_user_says_why_without_its_secret(db, vault):
    connect(db, vault)
    responses.get(autotask.ZONE_LOOKUP, json={"url": API, "webUrl": WEB})
    responses.get(f"{TICKETS}/entityInformation/fields", status=401)
    with pytest.raises(autotask.AutotaskError, match="HTTP 401") as caught:
        autotask.check(db, vault)
    assert SECRET not in str(caught.value) and CODE not in str(caught.value)


# -- Tickets ---------------------------------------------------------------------


@responses.activate
def test_new_findings_make_a_ticket_in_the_clients_company(db, vault, alerting, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault, **{"autotask.min_severity": "medium", "autotask.due_hours": "24"})
    companies(db, (174, "Alpha Ltd"))
    autotask.set_company(db, alpha, {"company_id": 174, "name": "Alpha Ltd"}, "admin")
    accepts_tickets()
    names_company()
    ids = [add_finding(db, alpha, severity=s, object_id=s) for s in ("low", "high", "medium")]
    before = datetime.now(UTC)

    assert alerts.after_sync(db, alerting, store.get_tenant(db, alpha), {"opened": ids}) is True

    asked = json.loads(responses.calls[0].request.params["search"])["filter"]
    assert asked == [{"op": "eq", "field": "id", "value": 174}, {"op": "eq", "field": "isActive", "value": True}]
    ticket = created(responses, 1)
    due = datetime.strptime(ticket.pop("dueDateTime"), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    assert before + timedelta(hours=23, minutes=59) < due < before + timedelta(hours=24, minutes=1)
    description = ticket.pop("description")
    assert ticket.pop("externalID").startswith("officesentry-")
    assert ticket == {
        "companyID": 174,
        "title": "Alpha Ltd: 2 new findings",  # the low one is below Autotask's own severity
        "status": 1,
        "priority": 1,  # high, the worst of them
        "queueID": 29682833,
    }
    assert description.splitlines() == [
        "Office Sentry found 2 new or returning issues rated medium or worse.",
        "",
        f"Open in Office Sentry: {alerting.base_url.rstrip('/')}/tenants/{alpha}",
        "",
        "- High: ann@x.com: No MFA method registered",
        "  Check: Every admin has MFA registered",
        "- Medium: ann@x.com: No MFA method registered",
        "  Check: Every admin has MFA registered",
        "",
        "Created by Office Sentry.",
    ]
    (row,) = tickets(db)
    assert (row["ticket_id"], row["ticket_number"], row["company_id"], row["tenant_id"]) == (
        9001,
        "T20261024.0001",
        174,
        alpha,
    )
    assert row["error"] is None and row["retry_at"] is None and row["attempts"] == 1
    (sent,) = audit_rows(db, "alert_sent")
    assert sent["detail"] == "findings.new via autotask, 2 findings"
    assert autotask.ticket_link(autotask.settings(db), 9001) == (
        f"{WEB}Autotask/AutotaskExtend/ExecuteCommand.aspx?Code=OpenTicketDetail&TicketID=9001"
    )


@responses.activate
def test_a_client_without_a_company_uses_your_own_or_none(db, vault, alerting, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault)
    accepts_tickets()
    fid = add_finding(db, alpha, severity="critical")
    tenant = store.get_tenant(db, alpha)
    assert alerts.after_sync(db, alerting, tenant, {"opened": [fid]}) is True
    assert created(responses, 0)["companyID"] == autotask.OWN_COMPANY == 0
    assert created(responses, 0)["priority"] == 4

    autotask.save_settings(db, {"autotask.unmapped": "skip"})
    calls = len(responses.calls)
    fid = add_finding(db, alpha, severity="critical", object_id="u2")
    assert alerts.after_sync(db, alerting, tenant, {"opened": [fid]}) is None
    assert len(responses.calls) == calls and len(tickets(db)) == 1


@responses.activate
def test_only_the_chosen_alerts_make_tickets(db, vault, alerting, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault, **{"autotask.events": "collection.failed"})
    fid = add_finding(db, alpha, severity="critical")
    assert alerts.after_sync(db, alerting, store.get_tenant(db, alpha), {"opened": [fid]}) is None
    autotask.save_settings(db, {"autotask.enabled": "0", "autotask.events": ",".join(autotask.EVENTS)})
    assert not alerts.wanted(db)
    assert alerts.after_sync(db, alerting, store.get_tenant(db, alpha), {"opened": [fid]}) is None
    assert not responses.calls and not tickets(db)


@responses.activate
def test_a_failing_collection_makes_one_ticket_and_its_recovery_a_note(db, vault, alerting, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault)
    alerts.save_settings(db, {"alerts.on_failures": "1", "alerts.on_recovery": "1"})
    accepts_tickets()
    responses.post(NOTES, json={"itemId": 77})
    add_run(db, alpha, "succeeded")
    first = add_run(db, alpha, "failed", error="Graph said no")
    assert alerts.after_run(db, alerting, first, "failed") is True
    ticket = created(responses, 0)
    assert ticket["title"] == "Alpha Ltd: a collection failed" and ticket["priority"] == 2  # medium

    # Failing again the next night isn't a new failure, so it isn't alerted.
    assert alerts.after_run(db, alerting, add_run(db, alpha, "failed", error="Graph said no"), "failed") is None
    assert len([c for c in responses.calls if c.request.method == "POST"]) == 1

    fixed = add_run(db, alpha, "succeeded")
    assert alerts.after_run(db, alerting, fixed, "succeeded") is True
    note = created(responses)
    assert note["ticketID"] == 9001 and (note["noteType"], note["publish"]) == (1, 1)
    assert note["title"] == "Alpha Ltd: the problem has cleared"
    assert "Added by Office Sentry." in note["description"]
    (row,) = tickets(db)
    assert row["resolved_at"] is not None and row["alert_key"] == f"collection:{alpha}:users"

    # Failing again after that is a new problem: a new ticket.
    again = add_run(db, alpha, "failed", error="Graph said no")
    assert alerts.after_run(db, alerting, again, "failed") is True
    assert len(tickets(db)) == 2


@responses.activate
def test_a_collection_that_recovered_without_an_alert_gets_a_new_ticket_next_time(db, vault, alerting, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault)
    alerts.save_settings(db, {"alerts.on_failures": "1", "alerts.on_recovery": "0"})
    accepts_tickets()
    add_run(db, alpha, "succeeded")
    assert alerts.after_run(db, alerting, add_run(db, alpha, "failed", error="x"), "failed") is True
    assert alerts.after_run(db, alerting, add_run(db, alpha, "succeeded"), "succeeded") is None  # not alerted
    assert alerts.after_run(db, alerting, add_run(db, alpha, "failed", error="x"), "failed") is True
    first, second = tickets(db)
    assert first["resolved_at"] is not None and second["resolved_at"] is None
    assert not [c for c in responses.calls if c.request.url == NOTES]


@responses.activate
def test_problems_with_office_sentry_go_to_your_own_company_once(db, vault, alerting):
    connect(db, vault)
    accepts_tickets()
    problem = alerts.Message(
        "system.backups",
        "Last night's backup failed",
        "The disk is full.",
        "https://os.example/admin/status",
        severity="high",
        key="system:backups",
    )
    assert alerts.deliver(db, alerting, problem) is True
    assert (created(responses, 0)["companyID"], created(responses, 0)["priority"]) == (0, 1)
    assert alerts.deliver(db, alerting, problem) is None  # the daily reminder: still the one ticket
    assert len(tickets(db)) == 1


@responses.activate
def test_a_ticket_autotask_didnt_take_is_tried_again(db, vault, alerting, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault)
    responses.post(TICKETS, status=503)
    fid = add_finding(db, alpha, severity="high")
    assert alerts.after_sync(db, alerting, store.get_tenant(db, alpha), {"opened": [fid]}) is False
    (failed,) = audit_rows(db, "alert_failed")
    assert failed["detail"] == "findings.new via autotask: Autotask answered HTTP 503. Trying again in 5 minutes."
    (row,) = tickets(db)
    assert row["ticket_id"] is None and row["attempts"] == 1 and row["retry_at"] is not None

    now = datetime.now(UTC)
    assert autotask.retry_due(db, vault, now) == 0  # not due yet
    looked = finds()
    responses.replace(responses.POST, TICKETS, json={"itemId": 9002})
    responses.get(f"{TICKETS}/9002", json={"item": {"ticketNumber": "T20261024.0002"}})
    assert autotask.retry_due(db, vault, now + timedelta(minutes=6)) == 1
    (row,) = tickets(db)
    assert (row["ticket_id"], row["ticket_number"], row["retry_at"], row["attempts"]) == (
        9002,
        "T20261024.0002",
        None,
        2,
    )
    assert audit_rows(db, "alert_sent")[-1]["detail"] == "findings.new via autotask, tried again: T20261024.0002"
    reference = json.loads(row["payload"])["externalID"]
    assert looked.call_count == 1 and reference in looked.calls[0].request.params["search"]
    # The payload sent again is the one recorded: no secret in it.
    assert SECRET not in row["payload"] and CODE not in row["payload"]


@responses.activate
def test_an_alert_tried_again_leaves_the_ticket_to_its_own_tries(db, vault, alerting, two_tenants):
    """Both destinations failed, so the alert is sent again, and by then one of its findings is fixed."""
    alpha, _ = two_tenants
    connect(db, vault)
    companies(db, (174, "Alpha Ltd"))
    autotask.set_company(db, alpha, {"company_id": 174, "name": "Alpha Ltd"}, "admin")
    names_company()
    responses.post(TICKETS, status=503)
    stats = {"opened": [add_finding(db, alpha, object_id=o) for o in ("u1", "u2")]}
    tenant = store.get_tenant(db, alpha)
    assert alerts.after_sync(db, alerting, tenant, stats, None, "findings:1") is False
    db.execute("UPDATE findings SET resolved_at = ? WHERE object_id = 'u2'", (utcnow(),))
    assert alerts.after_sync(db, alerting, tenant, stats, None, "findings:1") is None
    (row,) = tickets(db)
    assert row["title"] == "Alpha Ltd: 2 new findings" and row["retry_at"]


@responses.activate
def test_a_ticket_whose_answer_was_lost_is_found_and_not_made_twice(db, vault, alerting, two_tenants):
    connect(db, vault)
    responses.post(TICKETS, body=requests.ReadTimeout())
    for n in range(3):
        fid = add_finding(db, two_tenants[0], severity="high", object_id=f"u{n}")
        alerts.after_sync(db, alerting, store.get_tenant(db, two_tenants[0]), {"opened": [fid]})
    references = [json.loads(r["payload"])["externalID"] for r in tickets(db)]
    assert len(set(references)) == 3
    # The first is there. The second search is refused. The third was recorded before tickets had a reference, so it's
    # sent again, but with one now.
    db.execute(
        "UPDATE autotask_tickets SET payload = json_remove(payload, '$.externalID') WHERE id = ?",
        (tickets(db)[2]["id"],),
    )
    finds({"id": 9003, "ticketNumber": "T1", "externalID": references[0]})
    responses.get(f"{TICKETS}/query", status=500, json={"errors": ["Not queryable"]})
    responses.replace(responses.POST, TICKETS, json={"itemId": 9004})
    responses.get(f"{TICKETS}/9004", json={"item": {"ticketNumber": "T2"}})
    assert autotask.retry_due(db, vault, datetime.now(UTC) + timedelta(minutes=6)) == 3
    one, two, three = tickets(db)
    assert (one["ticket_id"], one["ticket_number"]) == (9003, "T1") and three["ticket_id"] == 9004
    assert two["ticket_id"] is None and "so it wasn't sent again" in two["error"]
    assert sum(1 for c in responses.calls if c.request.method == "POST") == 4  # three lost, and the third again
    assert json.loads(three["payload"])["externalID"].startswith("officesentry-")


@pytest.mark.parametrize("pressed", [False, True])
@responses.activate
def test_a_ticket_from_before_references_is_sent_once_more_at_most(db, vault, pressed):
    """One waiting, or failed, from before 2.13 has no reference. Its next try gets one, saved before it's sent."""
    connect(db, vault)
    db.execute(
        "INSERT INTO autotask_tickets (event, title, company_id, payload, attempts, retry_at, created_at)"
        " VALUES ('security.x', 'x', 0, '{\"title\":\"x\"}', 1, ?, ?)",
        (None if pressed else "2000-01-01T00:00:00Z", utcnow()),
    )
    responses.post(TICKETS, body=requests.ReadTimeout())
    if pressed:
        with pytest.raises(autotask.AutotaskError):
            autotask.DESK.retry_one(db, vault, tickets(db)[0]["id"])
    else:
        assert autotask.retry_due(db, vault) == 1
    reference = json.loads(tickets(db)[0]["payload"])["externalID"]
    assert reference.startswith("officesentry-") and created(responses)["externalID"] == reference
    finds({"id": 9005, "ticketNumber": "T5", "externalID": reference})  # that one arrived: it's found
    assert autotask.retry_due(db, vault, datetime.now(UTC) + timedelta(hours=1)) == 1
    assert tickets(db)[0]["ticket_id"] == 9005
    assert sum(1 for c in responses.calls if c.request.method == "POST") == 1


@responses.activate
def test_a_ticket_whose_problem_ended_while_tickets_were_off_isnt_sent(db, vault, two_tenants):
    """Nobody tells the desk that a problem cleared while it's off, or while it asks which Autotask this is."""
    alpha, bravo = two_tenants
    connect(db, vault, **{"autotask.before": json.dumps({"username": "old", "zone": API, "on": True})})
    keys = [f"collection:{alpha}:users", f"collection:{bravo}:users", "system:disk", "system:backup", "certificate:x"]
    for key in keys:
        db.execute(
            "INSERT INTO autotask_tickets (event, alert_key, title, company_id, payload, attempts, retry_at,"
            " created_at) VALUES ('system.x', ?, 'x', 0, '{}', 1, '2000-01-01T00:00:00Z', ?)",
            (key, utcnow()),
        )
    add_run(db, alpha, "failed")
    add_run(db, alpha, "succeeded")
    add_run(db, bravo, "succeeded")
    add_run(db, bravo, "failed")
    db.execute("INSERT INTO settings (key, value) VALUES ('system_alert.backup', '{}')")  # still going on
    assert autotask.retry_due(db, vault) == 0  # it waits for the answer
    autotask.save_settings(db, {"autotask.before": ""})
    accepts_tickets()
    finds()
    assert autotask.retry_due(db, vault) == 3
    sent = {r["alert_key"]: bool(r["ticket_id"]) for r in tickets(db)}
    assert sent == dict(zip(keys, [False, True, False, True, True], strict=True))
    assert all(r["resolved_at"] and not r["retry_at"] for r in tickets(db) if not r["ticket_id"])

    db.execute(  # and one that failed for good, by its button
        "INSERT INTO autotask_tickets (event, alert_key, title, company_id, payload, created_at)"
        " VALUES ('system.x', 'system:disk', 'x', 0, '{}', ?)",
        (utcnow(),),
    )
    with pytest.raises(autotask.AutotaskError, match="has cleared"):
        autotask.DESK.retry_one(db, vault, tickets(db)[-1]["id"])
    assert tickets(db)[-1]["resolved_at"]


@responses.activate
def test_a_ticket_autotask_refused_isnt_tried_again(db, vault, alerting, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault)
    responses.post(TICKETS, status=500, json={"errors": ["Missing Required Field: dueDateTime."]})
    fid = add_finding(db, alpha, severity="high")
    assert alerts.after_sync(db, alerting, store.get_tenant(db, alpha), {"opened": [fid]}) is False
    (failed,) = audit_rows(db, "alert_failed")
    assert failed["detail"] == "findings.new via autotask: Autotask answered HTTP 500. Settings, Autotask PSA says why."
    (row,) = tickets(db)
    assert row["retry_at"] is None and row["error"].endswith("dueDateTime.")


def test_retries_stop_when_autotask_is_turned_off(db, vault):
    connect(db, vault)
    db.execute(
        "INSERT INTO autotask_tickets (event, title, company_id, payload, attempts, retry_at, created_at)"
        " VALUES ('system.backups', 'x', 0, '{}', 1, '2000-01-01T00:00:00Z', ?)",
        (utcnow(),),
    )
    autotask.save_settings(db, {"autotask.enabled": "0"})
    assert autotask.retry_due(db, vault) == 0
    (row,) = tickets(db)
    assert row["retry_at"] is None and row["error"] == "Not sent: Autotask was turned off."


def test_old_ticket_records_are_pruned(db):
    old = (datetime.now(UTC) - timedelta(days=autotask.KEEP_DAYS + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for created_at in (old, utcnow()):
        db.execute(
            "INSERT INTO autotask_tickets (event, title, company_id, payload, created_at)"
            " VALUES ('test', 'x', 0, '{}', ?)",
            (created_at,),
        )
    assert autotask.prune(db) == 1 and len(tickets(db)) == 1


def test_names_match_without_ltd_and_punctuation(db, two_tenants):
    alpha, bravo = two_tenants
    companies(db, (174, "ALPHA LIMITED"), (175, "Bravo, Inc."), (176, "Bravo Inc"))
    found = autotask.suggestions(db, db.execute("SELECT * FROM tenants").fetchall())
    assert found[alpha]["company_id"] == 174
    assert bravo not in found  # two companies match: nobody guesses


def test_deleting_a_client_deletes_its_company_and_tickets(db, two_tenants):
    from officesentry import lifecycle

    alpha, _ = two_tenants
    autotask.set_company(db, alpha, {"company_id": 174, "name": "Alpha Ltd"}, "admin")
    db.execute(
        "INSERT INTO autotask_tickets (tenant_id, event, title, company_id, payload, created_at)"
        " VALUES (?, 'findings.new', 'x', 174, '{}', ?)",
        (alpha, utcnow()),
    )
    lifecycle.delete_tenant(db, store.get_tenant(db, alpha), "admin")
    assert db.execute("SELECT COUNT(*) FROM autotask_companies").fetchone()[0] == 0
    assert not tickets(db)


# -- The settings page ---------------------------------------------------------------


@responses.activate
def test_saving_new_credentials_checks_them_and_keeps_them_encrypted(client, db, vault):
    make_user(db, "admin")
    login(client, "admin")
    responses.get(autotask.ZONE_LOOKUP, json={"url": API, "webUrl": WEB})
    responses.get(
        f"{TICKETS}/entityInformation/fields",
        json=_fields(("status", CHOICES["status"]), ("priority", CHOICES["priority"])),
    )
    responses.get(f"{NOTES}/entityInformation/fields", json=_fields())
    responses.get(
        f"{API}v1.0/Companies/query", json={"items": [{"id": 0, "companyName": "Harbour IT"}], "pageDetails": {}}
    )
    form = {
        "username": "officesentry@msp.example",
        "secret": SECRET,
        "code": CODE,
        "events": list(autotask.EVENTS),
        "min_severity": "high",
        "unmapped": "own",
        "enabled": "1",
    }
    html = client.post("/admin/autotask", data=form, follow_redirects=True).get_data(as_text=True)
    assert "Connected to Autotask: 1 active company and 0 queues read." in html
    assert SECRET not in html and CODE not in html
    s = autotask.settings(db)
    assert vault.decrypt(s["autotask.secret_enc"]) == SECRET and vault.decrypt(s["autotask.code_enc"]) == CODE
    assert s["autotask.enabled"] == "1" and s["autotask.zone_api"] == API
    detail = db.execute("SELECT detail FROM audit_log WHERE action = 'autotask_settings_updated'").fetchone()[0]
    assert "changed=username,secret,code" in detail and SECRET not in detail

    # Saving again without them keeps them, and keeps the connection.
    client.post(
        "/admin/autotask",
        data={
            **form,
            "secret": "",
            "code": "",
            "status": "1",
            "priority_critical": "4",
            "priority_high": "1",
            "priority_medium": "2",
            "priority_low": "3",
        },
    )
    assert autotask.settings(db)["autotask.secret_enc"] == s["autotask.secret_enc"]
    assert len([c for c in responses.calls if "zoneInformation" in c.request.url]) == 1

    # A choice Autotask didn't offer is refused.
    assert client.post("/admin/autotask", data={**form, "secret": "", "code": "", "status": "42"}).status_code == 400


def test_tickets_stay_off_until_the_choices_are_made(client, db, vault):
    make_user(db, "admin")
    login(client, "admin")
    form = {"username": "", "events": [], "min_severity": "high", "unmapped": "own", "enabled": "1"}
    html = client.post("/admin/autotask", data=form, follow_redirects=True).get_data(as_text=True)
    assert "Tickets stay off until you choose the connection" in html
    assert autotask.settings(db)["autotask.enabled"] == "0"


def test_clients_are_matched_to_companies(client, db, vault, two_tenants):
    alpha, bravo = two_tenants
    connect(db, vault)
    companies(db, (174, "Alpha Ltd"), (175, "Contoso"), (176, "Contoso"))
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/admin/autotask").get_data(as_text=True)
    # A name that looks right is offered beside an empty box, not filled in.
    assert f'name="use-{alpha}" value="174"' in page and "checked" not in page.split(f'name="use-{alpha}"')[1][:40]
    assert 'value=""' in page.split(f'name="company-{alpha}"')[1].split(">")[0]
    assert SECRET not in page and CODE not in page

    html = client.post(
        "/admin/autotask/companies",
        data={f"company-{alpha}": "Alpha Ltd (#174)", f"company-{bravo}": "Contoso", "company-99999": "Contoso (#175)"},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "No single Autotask company matches what was typed for Bravo Inc" in html
    assert autotask.mappings(db).keys() == {alpha}

    sure = {f"company-{bravo}": "Contoso (#176)", f"sure-{bravo}": "176", "asked": "1"}
    client.post("/admin/autotask/companies", data=sure)
    assert autotask.mappings(db)[bravo]["company_id"] == 176
    client.post("/admin/autotask/companies", data={f"company-{bravo}": ""})
    assert autotask.mappings(db).keys() == {alpha}
    # One entry for each client, with both companies and their IDs.
    assert [(r["tenant_id"], r["detail"]) for r in audit_rows(db, "autotask_company_matched")] == [
        (alpha, "Alpha Ltd (#174), was none"),
        (bravo, "Contoso (#176), was none"),
        (bravo, "none, was Contoso (#176)"),
    ]


@responses.activate
def test_a_test_ticket_and_trying_a_failed_one_again(client, db, vault, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault)
    make_user(db, "admin")
    login(client, "admin")
    accepts_tickets()
    html = client.post("/admin/autotask/test", follow_redirects=True).get_data(as_text=True)
    assert "Test ticket T20261024.0001 created in your own company." in html
    assert created(responses, 0)["companyID"] == 0 and created(responses, 0)["title"] == "Office Sentry test ticket"

    db.execute(
        "INSERT INTO autotask_tickets (tenant_id, event, title, company_id, payload, attempts, error, created_at)"
        " VALUES (?, 'findings.new', 'Alpha Ltd: 1 new finding', 0, ?, 4, 'Autotask answered HTTP 503.', ?)",
        (alpha, json.dumps({"companyID": 0, "title": "Alpha Ltd: 1 new finding"}), utcnow()),
    )
    failed = db.execute("SELECT id FROM autotask_tickets WHERE ticket_id IS NULL").fetchone()[0]
    page = client.get("/admin/autotask").get_data(as_text=True)
    assert "Try again" in page and "Autotask answered HTTP 503." in page
    html = client.post(f"/admin/autotask/tickets/{failed}/retry", follow_redirects=True).get_data(as_text=True)
    assert "Ticket T20261024.0001 created." in html
    assert db.execute("SELECT ticket_id FROM autotask_tickets WHERE id = ?", (failed,)).fetchone()[0] == 9001
    assert client.post("/admin/autotask/tickets/99999/retry").status_code == 404


def test_the_support_package_hides_a_clients_company_name(db, two_tenants):
    from officesentry import support

    alpha, _ = two_tenants
    autotask.set_company(db, alpha, {"company_id": 174, "name": "Alpha Limited (Leeds)"}, "admin")
    assert support.names_to_hide(db)["Alpha Limited (Leeds)"] == f"[client {alpha}]"


def test_the_alerts_page_points_to_autotask(client, db, vault):
    make_user(db, "admin")
    login(client, "admin")

    def row():
        page = client.get("/admin/alerts").get_data(as_text=True)
        return page.split('href="/admin/autotask">Tickets in Autotask PSA</a>')[1].split("</tr>")[0]

    assert ">Off<" in row()
    connect(db, vault)
    assert ">On<" in row()


# -- Another user name ---------------------------------------------------------------


def _another_user(client, db, vault, alpha, zone=API):
    """Signed in, connected, with Alpha matched and a ticket made; then another user name is saved."""
    make_user(db, "admin")
    login(client, "admin")
    connect(db, vault)
    autotask.set_company(db, alpha, {"company_id": 174, "name": "Alpha Ltd"}, "admin")
    db.execute(
        "INSERT INTO autotask_tickets (tenant_id, event, alert_key, title, company_id, payload, ticket_id, created_at)"
        " VALUES (?, 'collection.failed', 'c:1', 'x', 174, '{}', 9001, ?)",
        (alpha, utcnow()),
    )
    responses.get(autotask.ZONE_LOOKUP, json={"url": zone, "webUrl": WEB})
    names = [("status", CHOICES["status"]), ("priority", CHOICES["priority"]), ("queueID", CHOICES["queueID"])]
    responses.get(f"{zone}v1.0/Tickets/entityInformation/fields", json=_fields(*names))
    responses.get(f"{zone}v1.0/TicketNotes/entityInformation/fields", json=_fields())
    responses.get(f"{zone}v1.0/Companies/query", json={"items": [{"id": 0, "companyName": "Us"}], "pageDetails": {}})
    form = {"username": "another@msp.example", "events": list(autotask.EVENTS), "min_severity": "high"}
    form |= {"unmapped": "own", "enabled": "1", "status": "1", "queue": "29682833"}
    form |= {f"priority_{p}": "1" for p in autotask.PRIORITY_SEVERITIES}
    return client.post("/admin/autotask", data=form, follow_redirects=True).get_data(as_text=True)


@responses.activate
def test_another_user_name_in_another_zone_forgets_the_matches(client, db, vault, two_tenants):
    page = _another_user(client, db, vault, two_tenants[0], "https://webservices6.autotask.net/ATServicesRest/")
    assert not autotask.mappings(db) and tickets(db)[0]["old_account"] == 1 and tickets(db)[0]["resolved_at"]
    s = autotask.settings(db)
    assert "the same Autotask as before" not in page and s["autotask.before"] == ""
    assert (s["autotask.queue"], s["autotask.status"], s["autotask.enabled"]) == ("", "1", "1")  # read again


@pytest.mark.parametrize("same", ["1", "0"])
@responses.activate
def test_another_user_name_in_the_same_zone_is_asked_about(client, db, vault, alerting, two_tenants, same):
    alpha = two_tenants[0]
    page = _another_user(client, db, vault, alpha)
    assert "Is it the same Autotask as before?" in page and "Tickets stay off until" in page
    db.execute("UPDATE autotask_tickets SET retry_at = '2000-01-01T00:00:00Z'")
    sent = len(responses.calls)
    assert autotask.retry_due(db, vault) == 0 and tickets(db)[0]["retry_at"]  # it waits for the answer
    fid = add_finding(db, alpha, severity="high")
    alerts.after_sync(db, alerting, store.get_tenant(db, alpha), {"opened": [fid]})
    assert len(responses.calls) == sent
    client.post("/admin/autotask/account", data={"same": same})
    s = autotask.settings(db)
    assert s["autotask.enabled"] == "1" and not autotask.missing(s)
    assert (alpha in autotask.mappings(db)) == (same == "1")
    assert tickets(db)[0]["old_account"] == (0 if same == "1" else 1)
    assert s["autotask.queue"] == ("29682833" if same == "1" else "")
