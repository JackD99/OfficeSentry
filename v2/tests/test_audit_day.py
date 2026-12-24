"""The audit log add-on's reads through the day (``auditlog/day.py``): what alerts straight away and what waits for
the night, that nothing found is ever lost or left uncounted, and that a client is read only when it should be.

Microsoft's feed and the webhook are simulated with ``responses``. Times are fixed: each test moves them itself.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
import requests
import responses

from officesentry import alerts, audit_alerts, client_settings, events, gate, lifecycle, retention, store, worker
from officesentry.auditlog import addon, day, feed, ledger, operations, reading, watch
from officesentry.auditlog.feed import FeedClient
from officesentry.reports import rollups
from tests.auditdata import FEED, SITE, TENANT, _ex, _params, _sp, addon_on, collect, iso, mock_feed

HOOK = "https://hooks.example.com/workflows/abc/triggers/manual/run?sig=TOPSECRETSIG"
OTHER = "d1d1d1d1-aaaa-bbbb-cccc-dddddddddddd"
EXCHANGE, SHAREPOINT = "Audit.Exchange", "Audit.SharePoint"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    monkeypatch.delenv(alerts.ALLOW_PRIVATE_ENV, raising=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("52.1.2.3", port))],
    )


@pytest.fixture
def start():
    """Ten in the morning yesterday, so an hour's records stay in one clock hour."""
    return (datetime.now(UTC) - timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)


class Clients:
    """Clients with the add-on on, a webhook, and the day reader to run by hand."""

    def __init__(self, db, vault, cfg, app, ids, start):
        self.db, self.cfg, self.vault = db, cfg, vault
        self.a, self.b = ids
        self.tenants = {self.a: TENANT, self.b: OTHER}
        self.batches: dict[int, dict] = {}
        self.hook = 200
        self.requests: list = []
        addon_on(db, vault, [self.a], started_at=iso(start - timedelta(hours=3)))
        alerts.save_settings(
            db,
            {"alerts.enabled": "1", "alerts.format": "generic", "alerts.url_enc": vault.encrypt(HOOK)},
        )
        self.alerting = alerts.Alerting(cfg.base_url, vault, app)
        self.day = day.Day(cfg, self.alerting, self.client)

    def client(self, conn, tenant):
        return FeedClient(self.tenants[tenant["id"]], lambda: "t", sleep=lambda s: None, max_retries=1)

    def made(self, when: datetime, records: list[dict], content: str = EXCHANGE, client: int | None = None) -> None:
        """Microsoft makes a batch of records available."""
        mine = self.batches.setdefault(client or self.a, {})
        mine.setdefault(content, []).append((when.replace(tzinfo=None), records))

    def steps(self, now: datetime, feed_answer=None) -> list[dict]:
        """Everything due at ``now``, as the day threads would do it. Returns what was posted to the webhook."""
        with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
            for tenant_id, guid in self.tenants.items():
                if feed_answer is not None:
                    feed_answer(mock, guid)
                else:
                    mock_feed(mock, guid, self.batches.get(tenant_id, {}))
            mock.add(responses.POST, HOOK, status=self.hook)
            while self.day.step(self.db, now):
                pass
            self.requests = [c.request for c in mock.calls if c.request.url.startswith(FEED)]
            assert {r.method for r in self.requests} <= {"GET"}  # it only ever reads
            return [json.loads(c.request.body) for c in mock.calls if c.request.url == HOOK]

    def night(self, now: datetime) -> list[dict]:
        """The night's collection of the first client, and what it posted."""
        assert collect(self.db, self.a, self.batches.get(self.a, {}), now)[0] in ("succeeded", "partial")
        run = self.db.execute("SELECT MAX(id) FROM runs WHERE tenant_id = ?", (self.a,)).fetchone()[0]
        with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
            mock.add(responses.POST, HOOK, status=self.hook)
            audit_alerts.after_run(self.db, self.alerting, run, "succeeded")
            return [json.loads(c.request.body) for c in mock.calls]

    def row(self, client: int | None = None):
        return addon.row_for(self.db, client or self.a)


@pytest.fixture
def clients(db, vault, cfg, app, two_tenants, start):
    return Clients(db, vault, cfg, app, two_tenants, start)


def naive(when: datetime) -> datetime:
    return when.replace(tzinfo=None)


def forwards(n: int, at: datetime, to: str = "smtp:drop@mailbox.example", mailbox: str = "sam@contoso.com") -> dict:
    return _ex(
        n,
        naive(at),
        "Set-Mailbox",
        "admin@contoso.com",
        ObjectId=mailbox,
        Parameters=_params(Identity=mailbox, ForwardingSmtpAddress=to),
    )


def test_a_very_long_list_of_addresses_is_quick_and_counts_as_going_anywhere():
    inside = "sam@contoso.com"
    record = {"Parameters": _params(ForwardingSmtpAddress=f"{inside};" + "a" * 32_000)}
    began = time.monotonic()
    assert set(operations.sends_to(record)) == {inside, ""}  # "": it can't be told, so the alert goes at once
    assert time.monotonic() - began < 0.5


def rule(n: int, at: datetime, name: str = "Newsletters", operation: str = "New-InboxRule", **values) -> dict:
    return _ex(
        n,
        naive(at),
        operation,
        "jo@contoso.com",
        ObjectId=f"jo@contoso.com\\{name}",
        Parameters=_params(Identity="jo@contoso.com", Name=name, **values),
    )


def opened(n: int, at: datetime) -> dict:
    return _ex(n, naive(at), "MailItemsAccessed", "admin@contoso.com", LogonType=1, MailboxOwnerUPN="ceo@contoso.com")


def deletes(first: int, count: int, at: datetime, who: str = "jo@contoso.com") -> list[dict]:
    return [
        _sp(
            first + i,
            naive(at) + timedelta(seconds=i),
            "FileRecycled",
            who,
            ObjectId=f"{SITE}/Shared Documents/File {first + i}.pdf",
        )
        for i in range(count)
    ]


def texts(posts: list[dict]) -> list[str]:
    return [e["text"] for p in posts for e in p["events"]]


def mailbox(db, tenant_id: int, *addresses: str) -> None:
    """The client's mailboxes, as its last collection stored them."""
    run = store.enqueue_run(db, tenant_id, "mailboxes")
    store.add_objects(db, run, "mailbox", [(a, {"PrimarySmtpAddress": a, "UserPrincipalName": a}) for a in addresses])
    db.execute("UPDATE runs SET status = 'succeeded', finished_at = ? WHERE id = ?", (iso(datetime.now(UTC)), run))


# -- What goes straight away, and what waits -----------------------------------------------------------------


def test_forwarding_outside_is_alerted_by_day_and_an_admin_in_a_mailbox_at_night(clients, start):
    clients.made(start + timedelta(minutes=5), [forwards(1, start), opened(2, start)])
    (post,) = clients.steps(start + timedelta(minutes=10))
    assert post["event"] == "audit.activity" and post["tenant"]["name"] == "Alpha Ltd"
    assert texts([post]) == ["Mail forwarding changed on sam@contoso.com"]
    # The night sends the rest, and not the first one again.
    (night,) = clients.night(start + timedelta(hours=12))
    assert texts([night]) == ["ceo@contoso.com's mailbox opened by admin@contoso.com"]
    assert clients.night(start + timedelta(hours=13)) == []


def test_what_waits_for_the_night_goes_anyway_when_no_night_comes(clients, start):
    clients.made(start + timedelta(minutes=5), [opened(1, start)])
    assert clients.steps(start + timedelta(minutes=10)) == []
    assert clients.steps(start + timedelta(hours=20)) == []
    assert len(clients.steps(start + timedelta(hours=27))) == 1


@pytest.mark.parametrize(
    ("to", "soon"),
    [
        ("smtp:drop@mailbox.example", True),
        ("smtp:sam@contoso.com", False),  # one of their own mailboxes
        ("smtp:contact@contoso.com", True),  # their domain, but not a mailbox we know: a contact, a guest
        ("Jo Smith", True),  # the record doesn't say where that is
        ('"sam@contoso.com" [SMTP:drop@mailbox.example]', True),  # named like someone inside
        ("sam@contoso.com;drop@mailbox.example", True),
    ],
)
def test_forwarding_waits_only_when_its_to_the_clients_own_mailbox(clients, db, start, to, soon):
    mailbox(db, clients.a, "sam@contoso.com")
    clients.made(start + timedelta(minutes=5), [rule(1, start, ForwardTo=to)])
    assert bool(clients.steps(start + timedelta(minutes=10))) is soon
    assert len(ledger.waiting(db, clients.a)) == (0 if soon else 1)


@pytest.mark.parametrize(
    ("record", "soon"),
    [
        (dict(DeleteMessage="True"), False),  # a tidy-up rule
        (dict(DeleteMessage="True", SubjectOrBodyContainsWords="invoice;payment"), True),
        (dict(DeleteMessage="True", MarkAsRead="True"), True),
        (dict(DeleteMessage="True", name=".."), True),
        (dict(MoveToFolder="jo@contoso.com:\\RSS Feeds"), True),  # whatever it looks for
        (dict(MoveToFolder="Conversation History"), True),
        (dict(MoveToFolder="Archive", SubjectContainsWords="invoice"), True),
        (dict(MoveToFolder="Archive"), None),
        (dict(MoveToFolder="jo@contoso.com:\\Projects", MarkAsRead="True"), None),
    ],
)
def test_a_rule_that_hides_mail_goes_straight_away_when_it_looks_like_a_hacked_mailbox(
    clients, db, start, record, soon
):
    clients.made(start + timedelta(minutes=5), [rule(1, start, **record)])
    assert bool(clients.steps(start + timedelta(minutes=10))) is bool(soon)
    assert len(ledger.waiting(db, clients.a)) == (1 if soon is False else 0)  # None: nothing worth an alert


def test_rules_made_in_outlook_are_read_the_same_way(clients, db, start):
    def outlook(n, actions, condition=""):
        props = [{"Name": "RuleActions", "Value": actions}, {"Name": "RuleName", "Value": "My rule"}]
        props.append({"Name": "RuleCondition", "Value": condition})
        return _ex(
            n,
            naive(start),
            "UpdateInboxRules",
            f"user{n}@contoso.com",
            MailboxOwnerUPN=f"user{n}@contoso.com",
            OperationProperties=props,
        )

    mailbox(db, clients.a, "sam@contoso.com")
    clients.made(
        start + timedelta(minutes=5),
        [
            outlook(1, json.dumps([{"ActionType": "Forward", "Recipients": ["sam@contoso.com"]}])),
            outlook(2, json.dumps([{"ActionType": "Forward", "Recipients": ["drop@mailbox.example"]}])),
            outlook(3, json.dumps([{"ActionType": "Redirect"}])),  # it doesn't say to whom
            outlook(4, "[forward to sam@contoso.com"),  # nor can this be read
            outlook(5, json.dumps([{"ActionType": "Move", "DestinationFolderId": "AAA"}]), "(Subject invoice)"),
            outlook(6, json.dumps([{"ActionType": "Move", "DestinationFolderId": "AAA"}])),
        ],
    )
    (post,) = clients.steps(start + timedelta(minutes=10))
    assert {e["actor"] for e in post["events"]} == {f"user{n}@contoso.com" for n in (2, 3, 4, 5)}
    assert [r["actor"] for r in ledger.waiting(db, clients.a)] == ["user1@contoso.com"]


# -- Repeats -------------------------------------------------------------------------------------------------


def test_forwarding_set_removed_and_set_again_is_two_alerts(clients, start):
    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    assert len(clients.steps(start + timedelta(minutes=10))) == 1
    clients.made(start + timedelta(minutes=20), [forwards(2, start + timedelta(minutes=15), to="")])
    clients.made(start + timedelta(minutes=35), [forwards(3, start + timedelta(minutes=30))])
    assert texts(clients.steps(start + timedelta(minutes=45))) == ["Mail forwarding changed on sam@contoso.com"]


def test_the_same_change_logged_three_times_is_one_line_that_says_so(clients, start):
    clients.made(start + timedelta(minutes=5), [forwards(n, start + timedelta(seconds=n)) for n in (1, 2, 3)])
    (post,) = clients.steps(start + timedelta(minutes=10))
    assert [e["count"] for e in post["events"]] == [3]
    assert "3 times, last on" in audit_alerts.item({**post["events"][0], "kind": "forwarding"}).detail


def test_a_second_mass_delete_alerts_when_its_more_than_was_said(clients, start):
    clients.made(start + timedelta(minutes=5), deletes(0, 100, start), SHAREPOINT)
    assert texts(clients.steps(start + timedelta(minutes=10))) == ["jo@contoso.com deleted 100 files within an hour"]
    later = start + timedelta(hours=1)
    clients.made(later + timedelta(minutes=5), deletes(100, 100, later), SHAREPOINT)
    assert clients.steps(later + timedelta(minutes=10)) == []  # as many again: no more than was said
    clients.made(later + timedelta(minutes=35), deletes(200, 1, later + timedelta(minutes=30)), SHAREPOINT)
    (text,) = texts(clients.steps(later + timedelta(minutes=45)))
    assert text.startswith("jo@contoso.com has deleted 201 files since ")


def test_slow_deletes_after_a_mass_delete_count_too_and_another_persons_are_their_own(clients, start):
    clients.made(start + timedelta(minutes=5), deletes(0, 100, start), SHAREPOINT)
    clients.steps(start + timedelta(minutes=10))
    for hour in (1, 2, 3):  # never 100 in an hour again
        at = start + timedelta(hours=hour)
        clients.made(at + timedelta(minutes=5), deletes(hour * 100, 40, at), SHAREPOINT)
    clients.made(start + timedelta(hours=3, minutes=6), deletes(900, 100, start, who="sam@contoso.com"), SHAREPOINT)
    found = texts(clients.steps(start + timedelta(hours=3, minutes=10)))
    assert any(t.startswith("jo@contoso.com has deleted 220 files since ") for t in found)
    assert "sam@contoso.com deleted 100 files within an hour" in found


def test_malware_goes_together_by_person_and_site_but_not_for_a_system_account(clients, start):
    def found(n, who, site=SITE, **extra):
        name = f"{site}/Shared Documents/bad {n}.exe"
        return _sp(n, naive(start), "FileMalwareDetected", who, SiteUrl=site + "/", ObjectId=name, **extra)

    hr = SITE.replace("finance", "hr")
    clients.made(
        start + timedelta(minutes=5),
        [found(1, "jo@contoso.com"), found(2, "jo@contoso.com"), found(3, "jo@contoso.com", site=hr)]
        + [found(n, "app@sharepoint") for n in (4, 5)]
        + [found(6, "someone@contoso.com", UserType=5), found(7, "someone@contoso.com", UserType=5)],
        SHAREPOINT,
    )
    (post,) = clients.steps(start + timedelta(minutes=10))
    assert sum(e["count"] for e in post["events"]) == 7 and len(post["events"]) == 6
    assert f"Malware found in 2 files on {SITE}" in texts([post])


# -- Nothing left out without being counted ------------------------------------------------------------------


def test_one_rule_forwarding_outside_isnt_hidden_by_149_others(clients, db, start):
    alerts.save_settings(db, {"alerts.format": "teams"})
    harmless = [rule(n, start, name=f"Rule {n}", DeleteMessage="True", MarkAsRead="True") for n in range(1, 150)]
    export = _ex(500, naive(start), "New-MailboxExportRequest", "admin@contoso.com", ObjectId="ceo@contoso.com")
    outside = rule(600, start + timedelta(minutes=1), name="Real one", ForwardTo="drop@mailbox.example")
    clients.made(start + timedelta(minutes=5), [*harmless, export, outside])
    (card,) = clients.steps(start + timedelta(minutes=10))
    said = json.dumps(card)
    assert "151 things to check" in said and "And 141 more." in said
    assert "Mailbox export" in said  # one of each kind before a second of any


def test_a_message_counts_what_it_has_no_room_for(clients, start):
    clients.made(
        start + timedelta(minutes=5), [forwards(n, start, mailbox=f"user{n}@contoso.com") for n in range(1, 251)]
    )
    (post,) = clients.steps(start + timedelta(minutes=10))
    assert (len(post["events"]), post["events_total"], post["events_more"]) == (100, 250, 150)


# -- Crashes -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("broken", ["before the alerts are kept", "before the position is saved"])
def test_a_crash_part_way_loses_nothing_and_repeats_nothing(clients, db, start, monkeypatch, broken):
    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    now = start + timedelta(minutes=10)

    def dies(*a, **k):
        raise KeyboardInterrupt  # the worker is killed: nothing catches it

    real_save, real_coverage = watch.Watch.save, events.save_coverage
    if broken == "before the alerts are kept":
        monkeypatch.setattr(watch.Watch, "save", lambda self: dies() if self.single else real_save(self))
    else:

        def second(conn, tenant_id, cov):  # the first call only notes what there is to read
            done = cov.source.endswith("Exchange") and not cov.gaps
            return dies() if done else real_coverage(conn, tenant_id, cov)

        monkeypatch.setattr(events, "save_coverage", second)
    with pytest.raises(KeyboardInterrupt):
        clients.steps(now)
    monkeypatch.setattr(watch.Watch, "save", real_save)
    monkeypatch.setattr(events, "save_coverage", real_coverage)
    assert events.counts(db, clients.a)["activity"] == 1  # the record was stored, so it isn't new any more
    clients.day = day.Day(clients.cfg, clients.alerting, clients.client)  # a new worker
    posts = clients.steps(now + timedelta(minutes=1))
    assert texts(posts) == ["Mail forwarding changed on sam@contoso.com"]
    assert clients.row()["reading_since"] is None
    assert clients.steps(now + timedelta(hours=1)) == []


# -- Sending -------------------------------------------------------------------------------------------------


def test_what_no_destination_takes_is_tried_again_as_the_same_message(clients, db, start):
    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    clients.hook = 500
    (first,) = clients.steps(start + timedelta(minutes=10))
    # Something new meanwhile doesn't join the message that failed.
    clients.made(start + timedelta(minutes=35), [forwards(2, start, mailbox="pat@contoso.com")])
    clients.hook = 200
    posts = clients.steps(datetime.now(UTC) + timedelta(minutes=40))
    assert sorted(texts(posts)) == [
        "Mail forwarding changed on pat@contoso.com",
        "Mail forwarding changed on sam@contoso.com",
    ]
    assert first["key"] in {p["key"] for p in posts}
    assert ledger.waiting(db, clients.a) == []


def _due_again(db, ago: timedelta) -> None:
    """As if the first try had been this long ago, and the next is due now."""
    at = ledger.iso(datetime.now(UTC) - ago)
    db.execute(
        "UPDATE audit_alerts SET failing_since = CASE WHEN failing_since IS NULL THEN NULL ELSE ? END, try_at = ?"
        " WHERE state = 'waiting'",
        (at, at),
    )


def test_after_three_days_of_failing_its_dropped_and_the_alerts_page_says_so(clients, db, client, start):
    from tests.conftest import login, make_user

    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    clients.hook = 500
    clients.steps(start + timedelta(minutes=10))
    _due_again(db, timedelta(days=2, hours=23))
    clients.steps(datetime.now(UTC))
    assert len(ledger.waiting(db, clients.a)) == 1
    _due_again(db, timedelta(days=3, hours=1))
    clients.steps(datetime.now(UTC))
    assert db.execute("SELECT state FROM audit_alerts").fetchone()["state"] == "dropped"
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/admin/alerts").get_data(as_text=True)
    assert "Given up" in page and "1 alert given up on after 3 days" in page


def test_a_lockdown_of_four_days_drops_nothing(clients, db, start):
    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    clients.hook = 500
    clients.steps(start + timedelta(minutes=10))  # it was failing already
    gate.close(clients.cfg.data_dir, gate.LOCKDOWN, "admin")
    clients.hook = 200
    clients.made(start + timedelta(hours=1), [forwards(2, start, mailbox="pat@contoso.com")])
    assert clients.steps(start + timedelta(hours=2)) == []  # read, and kept back
    assert len(ledger.waiting(db, clients.a)) == 2
    _due_again(db, timedelta(days=4))
    gate.lift(clients.cfg.data_dir, gate.LOCKDOWN)
    clients.hook = 500
    clients.steps(datetime.now(UTC))
    assert len(ledger.waiting(db, clients.a)) == 2  # the first failure since doesn't end it either
    clients.hook = 200
    assert len(texts(clients.steps(datetime.now(UTC) + timedelta(hours=5)))) == 2


def test_a_lockdown_that_stops_collection_stops_the_day_reads(clients, start):
    gate.close(clients.cfg.data_dir, gate.LOCKDOWN, "admin", collect=False)
    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    clients.steps(start + timedelta(minutes=10))
    assert clients.requests == []
    gate.lift(clients.cfg.data_dir, gate.LOCKDOWN)
    assert len(clients.steps(start + timedelta(minutes=11))) == 1


def test_one_clients_alerts_never_name_or_link_to_another(clients, db, vault, start):
    now = ledger.iso(start)
    db.execute(
        "INSERT INTO audit_feeds (tenant_id, connection_id, sent_at, wanted_at, consented_at, started_at, created_at)"
        " SELECT ?, connection_id, ?, ?, ?, ?, ? FROM audit_feeds WHERE tenant_id = ?",
        (clients.b, now, now, now, iso(start - timedelta(hours=3)), now, clients.a),
    )
    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    # The same record IDs, person and mailbox name in the other client: nothing tells them apart but the client.
    clients.made(start + timedelta(minutes=5), [forwards(1, start), forwards(2, start)], client=clients.b)
    posts = clients.steps(start + timedelta(minutes=10))
    assert {p["tenant"]["name"]: sum(e["count"] for e in p["events"]) for p in posts} == {
        "Alpha Ltd": 1,
        "Bravo Inc": 2,
    }
    for p in posts:
        assert p["url"].endswith(f"/tenants/{p['tenant']['id']}/data/files-and-mailboxes")
        assert ("Bravo" in json.dumps(p)) is (p["tenant"]["id"] == clients.b)
    asked = {r.url.split("/api/v1.0/")[1].split("/")[0] for r in clients.requests}
    assert asked == {TENANT, OTHER}
    ledger.delete(db, clients.b)
    assert [r["tenant_id"] for r in db.execute("SELECT tenant_id FROM audit_alerts")] == [clients.a]


# -- When a client is read -----------------------------------------------------------------------------------


def test_each_client_is_read_every_half_hour_and_a_batch_only_once(clients, start):
    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    clients.steps(start + timedelta(minutes=10))
    assert [r.method for r in clients.requests] == ["GET"] * 3  # two lists and the batch
    clients.steps(start + timedelta(minutes=39))
    assert clients.requests == []
    clients.steps(start + timedelta(minutes=41))
    assert len(clients.requests) == 2  # the lists overlap, and the batch in both isn't downloaded again


def test_nothing_is_read_by_day_when_nobody_would_be_told(clients, db, start):
    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    now = start + timedelta(minutes=10)

    def quiet(**settings) -> bool:
        before = {k: alerts.settings(db)[k] for k in settings}
        alerts.save_settings(db, settings)
        clients.steps(now)
        alerts.save_settings(db, before)
        return clients.requests == []

    assert quiet(**{"alerts.audit_when": "night"})
    assert quiet(**{"alerts.enabled": "0"})
    assert quiet(**{"alerts.audit": "mailbox_opened,anyone_link"})  # these wait for the night anyway
    client_settings.save(db, clients.a, "alerts.audit", "", "admin")
    assert quiet()
    client_settings.clear(db, clients.a, "alerts.audit")
    lifecycle.pause(db, store.get_tenant(db, clients.a), "admin")
    assert quiet()
    lifecycle.resume(db, store.get_tenant(db, clients.a), "admin", "UTC")
    db.execute("UPDATE settings SET value = '0' WHERE key = 'audit_addon'")
    assert quiet()
    db.execute("UPDATE settings SET value = '1' WHERE key = 'audit_addon'")
    assert not quiet() and clients.row()["read_at"]


def test_a_client_being_collected_is_left_alone(clients, db, start):
    """Two reads at once would each save how far they got over the other's."""
    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    holding, release = threading.Event(), threading.Event()

    def night():
        from officesentry.db import connect

        conn = connect(clients.cfg.db_path)
        with reading.only_one(conn, clients.a):
            holding.set()
            release.wait(10)
        conn.close()

    thread = threading.Thread(target=night)
    thread.start()
    assert holding.wait(10)
    try:
        assert clients.steps(start + timedelta(minutes=10)) == [] and clients.requests == []
    finally:
        release.set()
        thread.join()
    assert len(clients.steps(start + timedelta(minutes=10))) == 1


# -- When Microsoft says no ----------------------------------------------------------------------------------


def _answers(status: int, code: str):
    def answer(mock, guid):
        root = f"{FEED}/api/v1.0/{guid}/activity/feed"
        body = {"error": {"code": code, "message": "No."}}
        mock.add(responses.GET, f"{root}/subscriptions/content", json=body, status=status)
        mock.add(responses.GET, f"{root}/subscriptions/list", json=body, status=status)

    return answer


REFUSED = _answers(403, "AF10001")


def test_refusals_by_day_alert_after_a_few_hours_and_never_switch_the_client_off(clients, db, start):
    clients.steps(start)
    read_at = clients.row()["read_at"]
    posts, tries = [], []
    now = start
    while now < start + timedelta(hours=16):
        now += timedelta(minutes=5)
        got = clients.steps(now, REFUSED)
        if clients.requests:
            tries.append(now)
        posts += [(now, p) for p in got]
    gaps = [b - a for a, b in zip(tries, tries[1:], strict=False)]
    assert gaps[:4] == [timedelta(minutes=m) for m in (30, 60, 120, 240)] and set(gaps[4:]) == {timedelta(hours=4)}
    ((at, post),) = posts  # once, however long it lasts
    assert timedelta(hours=3) <= at - tries[0] <= timedelta(hours=4)
    assert post["title"] == "Alpha Ltd: Office Sentry can't read this client's audit log any more"
    assert post["url"].endswith(f"/tenants/{clients.a}/audit-addon")
    row = clients.row()
    assert addon.is_on(row) and row["consented_at"] and row["read_at"] == read_at
    assert "removed or disabled" in row["read_error"]
    # The night finds the same: it does switch the client off, and doesn't say it again.
    db.execute("UPDATE audit_feeds SET next_read_at = NULL")
    addon.mark_removed(db, clients.a)
    assert clients.steps(now + timedelta(minutes=5)) == []


def test_the_night_finding_the_addon_removed_alerts(clients, db, start):
    clients.steps(start)
    addon.mark_removed(db, clients.a)
    (post,) = clients.steps(datetime.now(UTC) + timedelta(minutes=1))
    assert "can't read this client's audit log any more" in post["title"]


def test_a_problem_at_our_end_or_too_many_requests_is_no_alert(clients, start):
    now = start
    for answer in (_answers(403, "AF429"), _answers(500, "AF50000")):
        for _ in range(8):
            now += timedelta(hours=4, minutes=1)
            assert clients.steps(now, answer) == []
    row = clients.row()
    assert addon.is_on(row) and row["refused_since"] is None and row["read_failures"] == 16


def test_a_read_that_works_clears_what_went_wrong(clients, start):
    clients.steps(start + timedelta(minutes=1), REFUSED)
    assert clients.row()["refused_since"]
    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    assert len(clients.steps(start + timedelta(hours=2))) == 1
    row = clients.row()
    assert (row["refused_since"], row["read_error"], row["read_failures"]) == (None, None, 0)


def test_a_bug_in_one_client_doesnt_stop_the_loop(clients, db, start, monkeypatch):
    clients.made(start + timedelta(minutes=5), [forwards(1, start)])
    monkeypatch.setattr(audit_alerts, "lines", lambda rows: 1 / 0)
    clients.steps(start + timedelta(minutes=10))  # it ends, rather than trying the same one for ever
    assert len(ledger.waiting(db, clients.a)) == 1


# -- What else it touches ------------------------------------------------------------------------------------


def test_a_day_read_makes_no_run_and_the_report_and_its_all_clients_row_agree(clients, db, start):
    tenants = [store.get_tenant(db, clients.a)]
    clients.night(start)
    key = audit_alerts.KEY

    def anyone_links():
        row = rollups.data_rollup(db, tenants, key).rows[0]
        return row.values["c:Anyone links created"], rollups.data_rollup(db, tenants, key, now=datetime.now(UTC)).rows[
            0
        ].values["c:Anyone links created"]

    assert anyone_links() == (0, 0)
    runs = db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    link = _sp(1, naive(start), "AnonymousLinkCreated", "jo@contoso.com")
    clients.made(start + timedelta(minutes=30), [link], SHAREPOINT)
    clients.steps(start + timedelta(minutes=40))
    assert anyone_links() == (1, 1)
    assert db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == runs


def test_deleting_what_was_collected_or_the_client_deletes_its_alerts(clients, db, start):
    clients.made(start + timedelta(minutes=5), [forwards(1, start), opened(2, start)])
    clients.steps(start + timedelta(minutes=10))
    assert db.execute("SELECT COUNT(*) FROM audit_alerts").fetchone()[0] == 2
    assert reading.delete_all(db, clients.a) == 2
    assert db.execute("SELECT COUNT(*) FROM audit_alerts").fetchone()[0] == 0
    ledger.stopped(db, clients.a, "why")
    db.execute("DELETE FROM tenants WHERE id = ?", (clients.a,))
    assert db.execute("SELECT COUNT(*) FROM audit_alerts").fetchone()[0] == 0


def test_sent_alerts_are_removed_after_a_month_and_waiting_ones_never(clients, db, start):
    clients.made(start + timedelta(minutes=5), [forwards(1, start), opened(2, start)])
    clients.steps(start + timedelta(minutes=10))
    old = ledger.iso(datetime.now(UTC) - timedelta(days=ledger.KEEP_DAYS + 1))
    db.execute("UPDATE audit_alerts SET created_at = ?", (old,))
    retention.apply(db, clients.cfg)
    assert [r["state"] for r in db.execute("SELECT state FROM audit_alerts")] == ["waiting"]


def test_the_worker_starts_the_day_readers_and_stops_them(cfg, monkeypatch):
    seen = threading.Event()
    monkeypatch.setattr(day.Day, "step", lambda self, conn, now=None: seen.set())
    stop = threading.Event()
    thread = threading.Thread(target=worker.run_worker, args=(cfg,), kwargs={"stop": stop})
    thread.start()
    try:
        assert seen.wait(20)
        names = {t.name for t in threading.enumerate()}
        assert {"audit-log-1", "audit-log-2"} <= names
    finally:
        stop.set()
        thread.join(30)
    assert not thread.is_alive() and not {t.name for t in threading.enumerate()} & {"audit-log-1", "audit-log-2"}


def test_the_real_client_reads_with_one_retry(db, vault, two_tenants):
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha])
    db.execute("UPDATE tenants SET tenant_ref = ? WHERE id = ?", (TENANT, alpha))
    made = worker.default_feed_factory(vault, max_retries=1)(db, dict(store.get_tenant(db, alpha)))
    assert isinstance(made, feed.FeedClient) and made._max_retries == 1
    assert isinstance(made._session, requests.Session)


def test_the_clients_page_says_when_its_read_and_why_not(clients, db, client, start):
    from tests.conftest import login, make_user

    make_user(db, "admin")
    login(client, "admin")

    def page():
        return client.get(f"/tenants/{clients.a}/audit-addon").get_data(as_text=True)

    clients.steps(start)
    assert "Read every 30 minutes for" in page() and "through the day and every night" in page()
    clients.steps(start + timedelta(hours=1), REFUSED)
    assert "Trying again" in page() and "removed or disabled" in page()
    alerts.save_settings(db, {"alerts.audit_when": "night"})
    assert "Read every 30 minutes for" not in page() and "Trying again" not in page()
