"""Security data read through the day (``daytime.py``): that it shows and alerts soon after it happens, once each
whoever finds it; that a read which didn't get everything changes nothing; and that history, trends and the night's own
reading are as they'd be without it.

Microsoft is simulated at the HTTP level (``Microsoft``), honouring the filters asked for and publishing each event when
the test says. Tests move the time themselves: the night is now, and the day is what follows.
"""

from __future__ import annotations

import dataclasses
import json
import re
import socket
from datetime import UTC, datetime, timedelta
from functools import partial
from urllib.parse import parse_qs, urlsplit

import pytest
import responses

from officesentry import (
    activity_alerts,
    alerts,
    change_ledger,
    client_settings,
    day_pictures,
    daytime,
    events,
    extra_data,
    finding_history,
    findings,
    gate,
    lifecycle,
    ratelimit,
    store,
    worker,
)
from officesentry.checks import RULES, evaluate
from officesentry.collectors.base import RunContext
from officesentry.devices import parse_ts
from officesentry.graph import GraphClient
from officesentry.reports import data_reports, month_changes
from officesentry.snapshot import TenantSnapshot
from tests import adminactivitydata as ad
from tests import securitydata as sec
from tests import test_api as api
from tests.conftest import login, make_user

V1 = "https://graph.microsoft.com/v1.0"
HOOK = "https://hooks.example.com/workflows/abc/triggers/manual/run?sig=TOPSECRETSIG"
SECURITY = tuple(s for s in daytime.SOURCES if s != daytime.FOLLOWED)  # sign-ins are in test_sign_ins_by_day.py
MINUTE, HOUR = timedelta(minutes=1), timedelta(hours=1)


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    monkeypatch.delenv(alerts.ALLOW_PRIVATE_ENV, raising=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("52.1.2.3", port))],
    )


def stamp(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def grant(eid: str, upn: str, at: datetime, role: str = "Global Administrator") -> dict:
    who = ad.target("User", None, upn, [ad.prop("Role.DisplayName", role)])
    return ad.event(eid, "RoleManagement", "Add member to role", stamp(at), ad.by_user(ad.ADMIN), [who])


def risky(uid: str, at: datetime, state: str = "atRisk", level: str = "high") -> dict:
    return {
        "id": uid,
        "userPrincipalName": f"{uid}@x.com",
        "userDisplayName": uid,
        "riskLevel": level,
        "riskState": state,
        "riskDetail": "none",
        "riskLastUpdatedDateTime": stamp(at),
        "isDeleted": False,
        "isProcessing": False,
    }


def detection(did: str, at: datetime) -> dict:
    return {"id": did, "riskEventType": "leakedCredentials", "riskState": "atRisk", "detectedDateTime": stamp(at)}


class Microsoft:
    """One client's security data, as Graph answers for it at ``now``."""

    def __init__(self, now: datetime):
        self.now = now
        self.audits: list[tuple[datetime, dict]] = []  # (published, event)
        self.alerts: dict[str, dict] = {}
        self.incidents: dict[str, dict] = {}
        self.risky: list[dict] = []
        self.detections: list[dict] = []
        self.issues: list[dict] = []
        self.services: list[dict] = [{"id": "Exchange", "service": "Exchange Online", "status": "serviceOperational"}]
        self.posts: list[dict] = []
        self.answers: dict[str, tuple[int, dict]] = {}  # a path that's answered with an error instead
        self.asked: list[tuple[str, dict]] = []

    def publish(self, event: dict, late: timedelta = 5 * MINUTE) -> None:
        self.audits.append((parse_ts(event["activityDateTime"]) + late, event))

    def alert(self, aid: str, at: datetime, status: str = "new", severity: str = "high") -> None:
        old = self.alerts.get(aid) or sec._alert(aid, f"Alert {aid}", severity, status, "azureAdIdentityProtection", "")
        created = old["createdDateTime"] or stamp(at)
        self.alerts[aid] = {**old, "status": status, "createdDateTime": created, "lastUpdateDateTime": stamp(at)}

    def answer(self, request):
        parts = urlsplit(request.url)
        path, query = parts.path.removeprefix("/v1.0"), {k: v[0] for k, v in parse_qs(parts.query).items()}
        assert request.method == "GET"
        self.asked.append((path, query))
        if path in self.answers:
            status, body = self.answers[path]
            return status, {}, json.dumps(body)
        found = {
            "/auditLogs/directoryAudits": [e for at, e in self.audits if at <= self.now],
            "/security/alerts_v2": list(self.alerts.values()),
            "/security/incidents": list(self.incidents.values()),
            "/identityProtection/riskyUsers": self.risky,
            "/identityProtection/riskDetections": self.detections,
            "/admin/serviceAnnouncement/issues": self.issues,
            "/admin/serviceAnnouncement/healthOverviews": self.services,
            "/admin/serviceAnnouncement/messages": self.posts,
        }[path]
        for field, op, value in re.findall(r"(\w+) (ge|le) (\S+)", query.get("$filter", "")):
            edge = parse_ts(value)
            found = [f for f in found if (parse_ts(f[field]) >= edge if op == "ge" else parse_ts(f[field]) <= edge)]
        return 200, {}, json.dumps({"value": found})


class Portal:
    """A client, a webhook, and the worker's night and day to run by hand."""

    def __init__(self, db, vault, cfg, app, ids, monkeypatch):
        self.db, self.cfg = db, cfg
        self.a, self.b = ids
        self.began = datetime.now(UTC).replace(microsecond=0)
        self.ms = Microsoft(self.began)
        self.hook = 202
        for tenant_id in ids:
            store.set_capabilities(db, tenant_id, {"entra_p1": True, "entra_p2": True})
        alerts.save_settings(
            db, {"alerts.enabled": "1", "alerts.format": "generic", "alerts.url_enc": vault.encrypt(HOOK)}
        )
        self.alerting = alerts.Alerting(cfg.base_url, vault, app)
        self.rebuilt: list[int] = []
        self.reader = self.restart()
        monkeypatch.setattr(events, "clock", lambda: self.ms.now)

    def graph(self, tenant, connection):
        return GraphClient(lambda: "t", sleep=lambda s: None, max_retries=1)

    def restart(self) -> daytime.Reader:
        self.reader = daytime.Reader(
            self.cfg,
            self.alerting,
            self.graph,
            partial(worker._sync_by_day, self.alerting),
            lambda conn, tenant_id: self.rebuilt.append(tenant_id),
            partial(worker._send_findings, self.alerting),
        )
        return self.reader

    def _with_microsoft(self, do) -> list[dict]:
        self.ms.asked = []
        with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
            mock.add_callback(responses.GET, re.compile(re.escape(V1)), self.ms.answer)
            mock.add(responses.POST, HOOK, status=self.hook)
            do()
            return [json.loads(c.request.body) for c in mock.calls if c.request.url == HOOK]

    def night(self, after: timedelta = timedelta(), sources=SECURITY) -> list[dict]:
        """The night's collection of the first client, ``after`` the start. Returns what was posted."""
        self.ms.now = self.began + after

        def collect():
            for key in sources:
                store.enqueue_run(self.db, self.a, key, trigger="schedule")
            while (run := store.claim_next_run(self.db)) is not None:
                worker._execute(self.db, run, self.graph, None, self.alerting, worker.Liveness())

        return self._with_microsoft(collect)

    def day(self, after: timedelta) -> list[dict]:
        """Everything due by day, ``after`` the start. Returns what was posted."""
        self.ms.now = self.began + after

        def read():
            while self.reader.step(self.db, self.ms.now):
                pass

        return self._with_microsoft(read)

    def at(self, after: timedelta) -> datetime:
        return self.began + after

    @property
    def snap(self) -> TenantSnapshot:
        return TenantSnapshot(self.db, store.get_tenant(self.db, self.a))

    def ids(self, collector: str, kind: str) -> list[str]:
        return sorted(o["_id"] for o in self.snap.objects(collector, kind))

    def row(self, collector: str):
        return self.db.execute(
            "SELECT * FROM day_reads WHERE tenant_id = ? AND collector = ?", (self.a, collector)
        ).fetchone()

    def open(self) -> list[tuple[str, str]]:
        rows = self.db.execute(
            "SELECT rule_key, object_id FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (self.a,)
        )
        return sorted((r["rule_key"], r["object_id"]) for r in rows)


@pytest.fixture
def portal(db, vault, cfg, app, two_tenants, monkeypatch):
    return Portal(db, vault, cfg, app, two_tenants, monkeypatch)


def texts(posts: list[dict]) -> list[str]:
    return sorted(i.get("text") or i.get("subject") for p in posts for i in p.get("changes") or p.get("findings") or [])


# -- It shows, and alerts, soon after ------------------------------------------------------------------------------


def test_what_happens_by_day_shows_and_alerts_within_the_half_hour_and_never_again(portal):
    assert portal.night() == []
    assert portal.day(16 * MINUTE) == []
    portal.ms.publish(grant("g1", "eve@x.com", portal.at(20 * MINUTE)))
    portal.ms.alert("d1", portal.at(20 * MINUTE))
    portal.ms.risky.append(risky("bob", portal.at(20 * MINUTE)))
    portal.ms.detections.append(detection("r1", portal.at(20 * MINUTE)))

    posts = portal.day(32 * MINUTE)
    assert texts(posts) == ["Alert d1", "bob@x.com", "eve@x.com made Global Administrator"]
    assert portal.ids("admin_activity", "admin_event") == ["Directory_g1"]
    assert portal.ids("security_alerts", "security_alert") == ["d1"]
    assert portal.ids("risky_users", "risky_user") == ["bob"]
    assert portal.ids("risk_detections", "risk_detection") == ["r1"]
    assert portal.open() == [("defender_alerts", "d1"), ("risky_users", "bob")]
    assert portal.snap.metric("risky_users.at_risk") == 1 and portal.snap.metric("defender.alerts_open") == 1

    assert portal.day(48 * MINUTE) == []
    assert portal.night(12 * HOUR) == [], "the night finds the same things and says nothing"
    assert portal.day(12 * HOUR + 16 * MINUTE) == []
    assert portal.ids("admin_activity", "admin_event") == ["Directory_g1"]


def app_event(eid: str, at: datetime, *props: dict) -> dict:
    """A key or a permission given to one supplier's app, as ``props`` say."""
    given = "ServicePrincipal.ObjectID" in json.dumps(props)
    did = "Add app role assignment to service principal" if given else "Add service principal credentials"
    app = ad.target("ServicePrincipal", "Microsoft Graph" if given else "Zoom", props=list(props), tid="sp-1")
    event = ad.event(eid, "ApplicationManagement", did, stamp(at), ad.by_user(ad.ADMIN), [app])
    return {**event, "additionalDetails": [{"key": "AppId", "value": "5f3c1a52-0b1d-4c6e-9a77-1d2e3f405162"}]}


def test_a_change_to_an_app_microsoft_logs_in_parts_is_told_once_across_reads(portal):
    def added(eid, at):
        key = "[KeyIdentifier=k1,KeyType=Password,KeyUsage=Verify,DisplayName=x]"
        return app_event(eid, at, ad.prop("KeyDescription", json.dumps([key]), "[]", raw=True))

    def given(eid, at, permission):
        names = {"AppRole.Value": permission, "ServicePrincipal.DisplayName": "Zoom", "ServicePrincipal.ObjectID": "z"}
        return app_event(eid, at, *(ad.prop(k, v) for k, v in names.items()))

    portal.ms.publish(grant("g0", "old@x.com", portal.at(-HOUR)))
    portal.night()
    portal.ms.publish(added("k2", portal.at(12 * MINUTE)))
    portal.ms.publish(given("p1", portal.at(11 * MINUTE), "Mail.Read"))
    portal.ms.publish(given("p2", portal.at(12 * MINUTE), "Files.Read.All"))
    told = texts(portal.day(20 * MINUTE))
    assert len(told) == 2 and any("Files.Read.All" in t and "Mail.Read" in t for t in told)
    # The same key again, logged earlier but published later, and a third permission that turned up since.
    portal.ms.publish(added("k1", portal.at(11 * MINUTE)), late=25 * MINUTE)
    portal.ms.publish(given("p3", portal.at(13 * MINUTE), "User.ReadWrite.All"), late=20 * MINUTE)
    [more] = texts(portal.day(50 * MINUTE))
    assert "User.ReadWrite.All" in more and "Mail.Read" not in more
    assert texts(portal.day(80 * MINUTE)) == [] == texts(portal.night(5 * HOUR))


def test_the_api_says_when_each_source_was_last_read_by_day_too(portal, client):
    """A read by day isn't a run, so ``finished_at`` alone calls data read this afternoon a day old."""
    _, header = api.issue(portal.db, make_user(portal.db, "manager"))

    def sources() -> dict[str, dict]:
        answer = client.get(f"{api.BASE}/clients/{portal.a}", headers=header)
        return {s["source"]: s for s in answer.json["data"]["data_sources"]}

    portal.night()
    night = sources()["admin_activity"]
    assert night["last_read_at"] == night["finished_at"]
    portal.day(16 * MINUTE)  # nothing changed
    day = sources()
    assert day["admin_activity"]["last_read_at"] == stamp(portal.at(16 * MINUTE))
    assert day["admin_activity"]["finished_at"] == night["finished_at"]
    assert (day["users"]["status"], day["users"]["last_read_at"]) == ("never", None)

    portal.ms.answers["/auditLogs/directoryAudits"] = (500, {"error": {"code": "x", "message": "no"}})
    portal.night(60 * MINUTE, sources=("admin_activity",))
    failed = sources()["admin_activity"]
    assert failed["status"] == "failed" and failed["last_read_at"] == stamp(portal.at(16 * MINUTE))


def test_one_or_two_requests_a_source_and_only_reads(portal):
    portal.night()
    portal.day(16 * MINUTE)
    assert sorted(path for path, _ in portal.ms.asked) == [
        "/admin/serviceAnnouncement/healthOverviews",
        "/admin/serviceAnnouncement/issues",
        "/auditLogs/directoryAudits",
        "/identityProtection/riskDetections",
        "/identityProtection/riskyUsers",
        "/security/alerts_v2",
        "/security/incidents",
    ]
    assert portal.db.execute("SELECT TOTAL(requests) FROM day_reads").fetchone()[0] == 7


def test_an_event_microsoft_publishes_hours_late_is_found_by_the_night(portal):
    portal.night()
    portal.ms.publish(grant("slow", "eve@x.com", portal.at(1 * HOUR)), late=8 * HOUR)
    for quarter in range(1, 40):
        assert portal.day(quarter * 16 * MINUTE) == []
    assert texts(portal.night(12 * HOUR)) == ["eve@x.com made Global Administrator"]


def test_an_event_published_an_hour_or_two_late_is_found_by_day(portal):
    portal.night()
    portal.ms.publish(grant("slow", "eve@x.com", portal.at(1 * HOUR)), late=2 * HOUR)
    assert portal.day(2 * HOUR + 50 * MINUTE) == []
    assert texts(portal.day(3 * HOUR + 6 * MINUTE)) == ["eve@x.com made Global Administrator"]


def test_an_alert_that_was_resolved_closes_its_finding_and_the_rest_of_the_list_stays(portal):
    portal.ms.alert("old", portal.at(-3 * HOUR))
    portal.ms.alert("other", portal.at(-3 * HOUR))
    portal.night()
    portal.ms.alert("old", portal.at(10 * MINUTE), status="resolved")
    assert portal.day(16 * MINUTE) == []
    ((_, query),) = [a for a in portal.ms.asked if a[0] == "/security/alerts_v2"]
    assert query["$filter"].startswith("lastUpdateDateTime ge ")
    assert portal.ids("security_alerts", "security_alert") == ["old", "other"]
    assert portal.open() == [("defender_alerts", "other")]


def test_extra_data_switched_off_during_a_read_is_not_kept_by_it(portal, db, monkeypatch):
    """Whatever the collector was told when it began."""
    portal.night()
    item = dataclasses.replace(extra_data.ITEMS[0], built=True, kinds=("security_alert",))
    monkeypatch.setattr(extra_data, "ITEMS", (item, *extra_data.ITEMS[1:]))
    portal.ms.alert("d1", portal.at(10 * MINUTE))
    monkeypatch.setattr(RunContext, "keeps_extra", lambda self, key: True)
    extra_data.stop(db, portal.a, "priya")
    portal.day(16 * MINUTE)
    base = {"security_alerts": {"id": portal.row("security_alerts")["base_run_id"]}}
    kept = day_pictures.of(db, portal.a, base)["security_alerts"].objects
    assert "security_alert" not in kept and "security_alert_status" in kept


def test_someone_back_at_risk_within_the_day_keeps_their_finding_and_alerts_nobody_twice(portal):
    portal.ms.risky = [risky("bob", portal.at(-HOUR))]
    portal.night()
    first = portal.db.execute("SELECT id FROM findings WHERE rule_key = 'risky_users'").fetchone()["id"]
    portal.ms.risky = [risky("bob", portal.at(10 * MINUTE), "dismissed")]
    portal.day(16 * MINUTE)
    assert portal.open() == []
    portal.ms.risky = [risky("bob", portal.at(20 * MINUTE))]
    assert portal.day(32 * MINUTE) == []
    row = portal.db.execute("SELECT * FROM findings WHERE rule_key = 'risky_users'").fetchone()
    assert row["id"] == first and row["resolved_at"] is None and row["reopened_at"] is None


def test_when_it_happened_is_between_the_last_two_reads(portal):
    """``opened_after`` and ``resolved_after`` are the read before, by day or by night."""

    def when(user):
        return portal.db.execute(
            "SELECT opened_after, resolved_after FROM findings WHERE object_id = ?", (user,)
        ).fetchone()

    portal.night()
    for quarter in (1, 2):
        portal.day(quarter * 16 * MINUTE)
    portal.ms.risky = [risky("bob", portal.at(40 * MINUTE))]
    portal.day(48 * MINUTE)
    assert when("bob")["opened_after"] == stamp(portal.at(32 * MINUTE))
    portal.day(64 * MINUTE)
    portal.ms.risky = [risky("bob", portal.at(70 * MINUTE), "remediated"), risky("eve", portal.at(75 * MINUTE))]
    portal.day(80 * MINUTE)
    assert when("bob")["resolved_after"] == stamp(portal.at(64 * MINUTE))
    portal.day(96 * MINUTE)
    portal.ms.risky.append(risky("sam", portal.at(100 * MINUTE)))
    portal.night(2 * HOUR)
    assert when("sam")["opened_after"] == stamp(portal.at(96 * MINUTE))
    assert when("eve")["opened_after"] == stamp(portal.at(64 * MINUTE))


def test_each_time_one_was_open_is_kept(portal, db):
    portal.ms.risky = [risky("bob", portal.at(-HOUR))]
    portal.night()
    for after, state in ((10, "dismissed"), (30, "atRisk")):
        portal.ms.risky = [risky("bob", portal.at(after * MINUTE), state)]
        portal.day((after + 7) * MINUTE)
    ((_, (first, now)),) = finding_history.spells(db, [portal.a]).items()
    assert first.resolved_at and now.resolved_at is None and len(finding_history.problems([first, now])) == 1


def test_someone_back_and_worse_does_alert(portal):
    portal.ms.risky = [risky("bob", portal.at(-HOUR), level="low")]
    portal.night()
    portal.ms.risky = []
    portal.day(16 * MINUTE)
    portal.ms.risky = [risky("bob", portal.at(20 * MINUTE), level="high")]
    assert texts(portal.day(32 * MINUTE)) == ["bob@x.com"]


# -- A read that didn't get everything changes nothing --------------------------------------------------------------


ERRORS = {
    "server error": (503, {"error": {"code": "serviceUnavailable", "message": "Try later"}}),
    "throttled": (429, {"error": {"code": "TooManyRequests", "message": "Slow down"}}),
    "refused": (403, {"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}}),
}


@pytest.mark.parametrize("error", ERRORS)
@pytest.mark.parametrize(
    "path",
    [
        "/auditLogs/directoryAudits",
        "/security/alerts_v2",
        "/security/incidents",
        "/identityProtection/riskyUsers",
        "/identityProtection/riskDetections",
    ],
)
def test_a_failed_read_closes_nothing_shows_nothing_and_says_nothing(portal, path, error):
    portal.ms.alert("d1", portal.at(-HOUR))
    portal.ms.risky = [risky("bob", portal.at(-HOUR))]
    portal.ms.detections = [detection("r1", portal.at(-HOUR))]
    portal.ms.publish(grant("g1", "eve@x.com", portal.at(-HOUR)))
    portal.night()
    before = (portal.open(), {c: portal.snap.objects(c, k) for c, s in daytime.SOURCES.items() for k in s.data})
    runs = portal.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    portal.ms.answers[path] = ERRORS[error]
    assert portal.day(16 * MINUTE) == []
    assert (
        portal.open(),
        {c: portal.snap.objects(c, k) for c, s in daytime.SOURCES.items() for k in s.data},
    ) == before
    assert portal.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == runs
    failed = [r for r in portal.db.execute("SELECT * FROM day_reads") if r["failures"]]
    assert len(failed) == 1 and failed[0]["error"] and failed[0]["read_at"] is None


@pytest.mark.parametrize("path", ["/security/alerts_v2", "/security/incidents"])
def test_a_whole_read_by_day_puts_right_a_night_that_got_only_part(portal, path):
    """A finding stays open for a few days when the night couldn't read it (``findings._keep_unread``), but not once
    a read by day has read everything."""
    portal.ms.alert("d1", portal.at(-3 * HOUR))
    portal.ms.alert("d2", portal.at(-3 * HOUR))
    portal.night()
    portal.ms.answers[path] = ERRORS["server error"]
    portal.ms.alert("d1", portal.at(10 * HOUR), status="resolved")
    portal.night(12 * HOUR)
    assert ("defender_alerts", "d2") in portal.open()
    portal.day(12 * HOUR + 16 * MINUTE)
    assert ("defender_alerts", "d2") in portal.open() and portal.row("security_alerts")["failures"] == 1
    portal.ms.answers.clear()
    assert portal.day(13 * HOUR) == []
    assert portal.open() == [("defender_alerts", "d2")] and portal.ids("security_alerts", "security_alert") == [
        "d1",
        "d2",
    ]
    assert portal.snap.read_in_full() is None


def test_a_night_microsoft_didnt_answer_doesnt_stop_the_reads_by_day(portal):
    portal.night()
    portal.ms.answers["/identityProtection/riskyUsers"] = ERRORS["throttled"]
    portal.night(12 * HOUR)
    portal.ms.answers.clear()
    portal.ms.risky = [risky("bob", portal.at(12 * HOUR + 5 * MINUTE))]
    portal.day(12 * HOUR + 16 * MINUTE)
    assert portal.open() == [("risky_users", "bob")]


def test_a_list_too_long_to_read_isnt_taken_for_all_of_it(portal, monkeypatch):
    from officesentry.collectors import risky_users

    portal.ms.risky = [risky("bob", portal.at(-HOUR))]
    portal.night()
    monkeypatch.setattr(risky_users, "MAX_PAGES", 0)
    portal.day(16 * MINUTE)
    assert portal.open() == [("risky_users", "bob")] and portal.row("risky_users")["failures"] == 1


def test_it_waits_longer_each_time_and_starts_over_after_the_night(portal):
    portal.night(sources=("risky_users",))
    portal.ms.answers["/identityProtection/riskyUsers"] = ERRORS["server error"]
    tries = []
    for minute in range(0, 16 * 60, 5):
        portal.day(minute * MINUTE)
        if portal.ms.asked:
            tries.append(minute)
    assert [b - a for a, b in zip(tries, tries[1:], strict=False)] == [30, 60, 120, 240, 240, 240]
    portal.ms.answers.clear()
    portal.night(16 * HOUR, sources=("risky_users",))
    assert portal.row("risky_users")["failures"] == 0


def test_a_worker_that_stopped_before_saying_anything_says_it_next_time(portal, monkeypatch):
    portal.night()
    portal.ms.publish(grant("g1", "eve@x.com", portal.at(5 * MINUTE)))
    with monkeypatch.context() as m:
        m.setattr(activity_alerts, "note_by_day", lambda *a: 1 / 0)
        assert portal.day(16 * MINUTE) == []
    assert "Directory_g1" not in portal.ids("admin_activity", "admin_event")  # it all goes in together, or not at all
    portal.restart()
    assert texts(portal.day(50 * MINUTE)) == ["eve@x.com made Global Administrator"]


def test_an_alert_no_destination_took_is_tried_again_and_not_doubled_by_the_night(portal):
    portal.night()
    portal.ms.publish(grant("g1", "eve@x.com", portal.at(5 * MINUTE)))
    portal.hook = 500
    portal.day(16 * MINUTE)
    assert len(change_ledger.waiting(portal.db, portal.a)) == 1
    portal.hook = 202
    assert texts(portal.day(2 * HOUR)) == ["eve@x.com made Global Administrator"]
    assert portal.night(12 * HOUR) == []


def test_a_new_findings_alert_no_destination_took_is_tried_again(portal, db):
    portal.night()
    portal.ms.risky = [risky("bob", portal.at(5 * MINUTE))]
    portal.hook = 500
    assert len(portal.day(16 * MINUTE)) == 1  # tried
    portal.hook = 202
    assert portal.day(17 * MINUTE) == []  # not yet
    assert texts(portal.day(50 * MINUTE)) == ["bob@x.com"]
    assert portal.day(2 * HOUR) == [] and not findings.unsent_alerts(db, portal.a, portal.at(9 * HOUR))


def test_a_new_findings_alert_is_given_up_on_after_days(portal, db):
    portal.night()
    portal.ms.risky = [risky("bob", portal.at(5 * MINUTE))]
    portal.hook = 500
    portal.day(16 * MINUTE)
    db.execute("UPDATE finding_alerts SET failing_since = '2026-01-01T00:00:00Z'")
    portal.day(50 * MINUTE)
    assert not db.execute("SELECT 1 FROM finding_alerts").fetchone()
    said = db.execute("SELECT detail FROM audit_log WHERE action = 'alert_dropped'").fetchone()["detail"]
    assert said.startswith("findings.new: 1 finding given up on after 3 days")


# -- History and the night are as they'd be without it --------------------------------------------------------------


def test_reads_by_day_leave_no_runs_metrics_or_history(portal):
    portal.night()

    def counts():
        tables = ("runs", "metrics", "objects", "run_events", "run_requests", "state_runs", "state_versions")
        return {t: portal.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}

    before = counts()
    for quarter in range(1, 30):
        portal.ms.risky = [risky(f"user{quarter}", portal.at(quarter * 16 * MINUTE))]
        portal.ms.publish(grant(f"g{quarter}", "eve@x.com", portal.at(quarter * 16 * MINUTE)))
        portal.day(quarter * 16 * MINUTE)
    assert counts() == before
    assert portal.db.execute("SELECT COUNT(*) FROM day_pictures").fetchone()[0] == 2
    assert portal.db.execute("SELECT COUNT(*) FROM day_reads").fetchone()[0] == 5
    yesterday = TenantSnapshot(portal.db, store.get_tenant(portal.db, portal.a), as_of=portal.at(HOUR))
    assert yesterday.objects("risky_users", "risky_user") == []  # a past date is what the night read


def test_the_next_run_takes_over_from_the_picture(portal):
    portal.night()
    portal.ms.risky = [risky("bob", portal.at(5 * MINUTE))]
    portal.day(16 * MINUTE)
    assert portal.ids("risky_users", "risky_user") == ["bob"]
    portal.ms.risky = []
    portal.night(HOUR, sources=("risky_users",))
    assert portal.ids("risky_users", "risky_user") == [] and portal.snap.pictures == {}


def test_the_night_reads_the_whole_day_again(portal):
    portal.night()
    night = events.coverage(portal.db, portal.a, "audits").read_to
    portal.day(16 * MINUTE)
    portal.day(5 * HOUR)
    assert events.coverage(portal.db, portal.a, "audits").read_to == night
    assert events.so_far(portal.db, portal.a, "audits").read_to == int(portal.at(5 * HOUR).timestamp())
    portal.night(12 * HOUR)
    ((_, query),) = [a for a in portal.ms.asked if a[0] == "/auditLogs/directoryAudits"]
    asked_from = parse_ts(re.search(r"ge (\S+)", query["$filter"])[1])
    assert asked_from == datetime.fromtimestamp(night, UTC) - 6 * HOUR


def test_a_quiet_day_rebuilds_nothing_and_a_busy_one_once_an_hour(portal):
    portal.night()
    for quarter in range(1, 5):
        portal.day(quarter * 16 * MINUTE)
    assert portal.rebuilt == []
    for quarter in range(5, 13):
        portal.ms.risky = [risky(f"user{quarter}", portal.at(quarter * 16 * MINUTE))]
        portal.day(quarter * 16 * MINUTE)
    assert portal.rebuilt == [portal.a, portal.a]


# -- Checks ---------------------------------------------------------------------------------------------------------


def test_only_the_checks_it_can_answer_are_judged(portal):
    portal.night()
    portal.db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, 'mfa_registration', 'x', 'high', 'x', '', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
        (portal.a,),
    )
    judged = findings.judged_at(portal.db, portal.a, portal.at(HOUR))
    portal.ms.risky = [risky("bob", portal.at(5 * MINUTE))]
    portal.day(16 * MINUTE)
    assert ("mfa_registration", "x") in portal.open() and ("risky_users", "bob") in portal.open()
    assert findings.judged_at(portal.db, portal.a, portal.at(HOUR)) == judged


def test_checks_judged_by_day_read_only_what_is_read_by_day(portal):
    portal.night()
    for rule in RULES:
        snap = portal.snap
        evaluate(snap, only={rule.key})
        by_day = bool(snap.asked) and snap.asked <= daytime.SOURCES.keys()
        assert rule.by_day == by_day, f"{rule.key} reads {sorted(snap.asked)}"


# -- Which clients, and when ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("why", ["setting", "own setting", "paused", "archived", "queued", "lockdown"])
def test_not_read_by_day(portal, why):
    db = portal.db
    portal.night()
    if why == "setting":
        daytime.save_setting(db, daytime.NIGHT)
    elif why == "own setting":
        client_settings.save(db, portal.a, daytime.SETTING, daytime.NIGHT, "admin")
    elif why == "paused":
        db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (portal.a,))
    elif why == "archived":
        lifecycle.archive(db, store.get_tenant(db, portal.a), "admin")
    elif why == "queued":
        store.enqueue_run(db, portal.a, "users")
    else:
        gate.close(portal.cfg.data_dir, gate.LOCKDOWN, "admin", collect=False)
    portal.day(HOUR)
    assert portal.ms.asked == []


def test_one_client_can_be_read_by_day_when_the_rest_arent(portal):
    portal.night()
    daytime.save_setting(portal.db, daytime.NIGHT)
    client_settings.save(portal.db, portal.a, daytime.SETTING, daytime.STANDARD, "admin")
    portal.day(HOUR)
    assert portal.ms.asked


def test_only_one_thread_goes_on_while_the_night_is(portal):
    portal.night()
    store.enqueue_run(portal.db, portal.b, "users", trigger="schedule")
    now = portal.at(HOUR)
    assert portal._with_microsoft(lambda: portal.reader.step(portal.db, now, first=False)) == []
    assert portal.ms.asked == []
    portal._with_microsoft(lambda: portal.reader.step(portal.db, now, first=True))
    assert portal.ms.asked


def test_what_the_night_couldnt_get_isnt_asked_for_by_day(portal):
    store.set_capabilities(portal.db, portal.a, {"entra_p1": True, "entra_p2": False})
    portal.ms.answers["/security/alerts_v2"] = portal.ms.answers["/security/incidents"] = ERRORS["refused"]
    refused = (403, {"error": {"code": "Authorization_RequestDenied", "message": "no"}})
    portal.ms.answers["/admin/serviceAnnouncement/issues"] = refused
    portal.ms.answers["/admin/serviceAnnouncement/healthOverviews"] = refused
    portal.night()
    portal.day(16 * MINUTE)
    assert [path for path, _ in portal.ms.asked] == ["/auditLogs/directoryAudits"]


def test_clients_collected_before_the_upgrade_are_read_too(portal):
    portal.night()
    portal.db.execute("DELETE FROM day_reads")
    daytime.plan_all(portal.db)
    assert portal.db.execute("SELECT COUNT(*) FROM day_reads").fetchone()[0] == 5


def test_a_lockdown_holds_the_alerts_and_they_go_afterwards(portal):
    portal.night()
    portal.ms.publish(grant("g1", "eve@x.com", portal.at(5 * MINUTE)))
    gate.close(portal.cfg.data_dir, gate.LOCKDOWN, "admin", collect=True)
    assert portal.day(16 * MINUTE) == []
    gate.lift(portal.cfg.data_dir, gate.LOCKDOWN)
    assert texts(portal.day(17 * MINUTE)) == ["eve@x.com made Global Administrator"]


@pytest.mark.parametrize("after", [17 * MINUTE, 5 * 24 * HOUR])
def test_a_lockdown_holds_a_new_findings_alert_too(portal, after):
    portal.night()
    portal.ms.risky = [risky("bob", portal.at(5 * MINUTE))]
    gate.close(portal.cfg.data_dir, gate.LOCKDOWN, "admin", collect=True)
    assert portal.day(16 * MINUTE) == [] and portal.open() == [("risky_users", "bob")]
    gate.lift(portal.cfg.data_dir, gate.LOCKDOWN)
    assert texts(portal.day(after)) == ["bob@x.com"]
    assert portal.day(after + HOUR) == []


def test_a_lockdown_doesnt_count_towards_giving_up(portal, db):
    portal.night()
    portal.ms.risky = [risky("bob", portal.at(5 * MINUTE))]
    portal.hook = 500
    portal.day(16 * MINUTE)
    gate.close(portal.cfg.data_dir, gate.LOCKDOWN, "admin", collect=True)
    portal.day(HOUR)
    gate.lift(portal.cfg.data_dir, gate.LOCKDOWN)
    portal.day(4 * 24 * HOUR)
    assert db.execute("SELECT 1 FROM finding_alerts").fetchone()
    portal.hook = 202
    assert texts(portal.day(5 * 24 * HOUR)) == ["bob@x.com"]


def shut(portal, how):
    if how == "lockdown":
        gate.close(portal.cfg.data_dir, gate.LOCKDOWN, "admin", collect=True)
    else:
        gate.hold(portal.cfg.data_dir, "admin", "r1")


def reopen(portal, how):
    assert gate.lift(portal.cfg.data_dir, gate.LOCKDOWN) if how == "lockdown" else gate.let_go(portal.cfg.data_dir)


@pytest.mark.parametrize("how", ["lockdown", "after a restore"])
@pytest.mark.parametrize("setting", [daytime.STANDARD, daytime.NIGHT])
def test_what_the_night_found_while_nothing_could_be_sent_goes_once_afterwards(portal, how, setting):
    daytime.save_setting(portal.db, setting)
    portal.night()
    shut(portal, how)
    portal.ms.risky = [risky("bob", portal.at(HOUR)), risky("eve", portal.at(HOUR))]
    assert portal.night(24 * HOUR) == [] and portal.day(25 * HOUR) == []
    portal.ms.risky = [risky("bob", portal.at(HOUR))]  # eve's is over before anybody could be told
    assert portal.night(48 * HOUR) == []
    portal.ms.risky = [risky("bob", portal.at(HOUR)), risky("amy", portal.at(50 * HOUR))]
    assert portal.night(72 * HOUR) == []
    reopen(portal, how)
    said = json.dumps(portal.day(73 * HOUR))
    assert (said.count("bob@x.com"), said.count("amy@x.com"), said.count("eve@x.com")) == (1, 1, 0)
    assert portal.day(74 * HOUR) == [] and portal.night(96 * HOUR) == []


def test_a_finding_that_came_back_while_alerts_waited_is_told_once(portal, monkeypatch):
    monkeypatch.setattr(findings, "BACK_WITHIN", timedelta())
    portal.night()
    shut(portal, "lockdown")
    for night, there in ((1, True), (2, False), (3, True)):
        portal.ms.risky = [risky("bob", portal.at(HOUR))] if there else []
        portal.night(night * 24 * HOUR)
    assert portal.db.execute("SELECT COUNT(*) FROM finding_alerts").fetchone()[0] == 2
    reopen(portal, "lockdown")
    assert json.dumps(portal.day(73 * HOUR)).count("bob@x.com") == 1


def run_of(portal, status, retry_at=None):
    run_id = portal.db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at, retry_at, error)"
        " VALUES (?, 'mailboxes', ?, 'schedule', '2026-12-01', '2026-12-01T02:00:00Z', ?, 'refused')",
        (portal.a, status, retry_at),
    ).lastrowid
    return portal._with_microsoft(lambda: alerts.after_run(portal.db, portal.alerting, run_id, status))


@pytest.mark.parametrize(
    "before, during, told",
    [
        ("succeeded", ["failed"], ["collection.failed"]),
        ("succeeded", ["failed", "failed"], ["collection.failed"]),
        ("succeeded", ["failed", "succeeded"], []),
        ("failed", ["succeeded"], ["collection.recovered"]),
        ("failed", ["succeeded", "failed"], []),
        ("failed", ["failed"], []),
    ],
)
def test_a_source_that_stopped_working_while_nothing_could_be_sent(portal, before, during, told):
    alerts.save_settings(portal.db, {"alerts.on_failures": "1", "alerts.on_recovery": "1"})
    run_of(portal, before)
    shut(portal, "lockdown")
    assert [run_of(portal, status) for status in during] == [[] for _ in during]
    portal.day(HOUR)
    reopen(portal, "lockdown")
    assert [m["event"] for m in portal.day(2 * HOUR)] == told
    assert portal.day(3 * HOUR) == [] and run_of(portal, during[-1]) == []


def test_a_run_that_ends_before_what_was_held_went_doesnt_tell_it_twice(portal):
    alerts.save_settings(portal.db, {"alerts.on_failures": "1", "alerts.on_recovery": "1"})
    run_of(portal, "succeeded")
    shut(portal, "lockdown")
    run_of(portal, "failed")
    reopen(portal, "lockdown")
    assert run_of(portal, "succeeded") == [] and portal.day(HOUR) == []


@pytest.mark.parametrize("why", ["paused", "archived", "deleted", "own setting", "lockdown"])
def test_a_client_that_stops_half_way_isnt_asked_for_the_rest(portal, monkeypatch, why):
    db = portal.db
    portal.night()
    read = daytime.Reader._read

    def once_more(self, conn, tenant, *args):
        out = read(self, conn, tenant, *args)
        if why == "paused":
            db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (portal.a,))
        elif why == "archived":
            lifecycle.archive(db, store.get_tenant(db, portal.a), "admin")
        elif why == "deleted":
            lifecycle.delete_tenant(db, store.get_tenant(db, portal.a), "admin")
        elif why == "own setting":
            client_settings.save(db, portal.a, daytime.SETTING, daytime.NIGHT, "admin")
        else:
            gate.close(portal.cfg.data_dir, gate.LOCKDOWN, "admin", collect=False)
        return out

    monkeypatch.setattr(daytime.Reader, "_read", once_more)
    portal.day(16 * MINUTE)
    assert {path for path, _ in portal.ms.asked} == {"/auditLogs/directoryAudits"}


# -- Its share of Microsoft's limits --------------------------------------------------------------------------------


def test_reads_by_day_use_a_quarter_of_what_all_clients_share():
    now = [0.0]
    limiter = ratelimit.Limiter(clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    pacer = daytime.Pacer(limiter)
    app_wide = ratelimit.Claim("logs|app", 100, 10, scope="app")
    for _ in range(25):
        assert pacer.acquire([app_wide]) == 0
    assert pacer.acquire([app_wide]) > 0
    assert limiter.acquire([app_wide]) == 0  # the night still has the rest


def test_status_says_when_it_cant_keep_up(portal):
    portal.night()
    portal.day(16 * MINUTE)
    ok = daytime.status(portal.db, portal.at(20 * MINUTE))
    assert (ok.clients, ok.failing, ok.every, ok.requests) == (1, 0, None, 7)
    assert daytime.status(portal.db, portal.at(76 * MINUTE)).every == HOUR


# -- Settings, Data collection --------------------------------------------------------------------------------------

URL = "/admin/data-collection"


def test_the_setting_for_every_client(portal, client):
    make_user(portal.db, "boss")
    login(client, "boss")
    portal.night()
    portal.day(16 * MINUTE)
    page = client.get(URL).text
    assert "Security data through the day" in page and "None: every client follows this page" in page
    assert re.search(r'value="standard" checked', page)
    client.post(URL, data={"value": "night"})
    assert daytime.setting(portal.db) == daytime.NIGHT
    client.post(URL, data={"value": "night"})
    said = portal.db.execute("SELECT detail FROM audit_log WHERE action = 'data_collection_changed'").fetchall()
    assert [r["detail"] for r in said] == ["Nightly only"]
    assert client.post(URL, data={"value": "hourly"}).status_code == 400
    assert "No client is read by day" in client.get(URL).text


def test_a_clients_own_choice(portal, client):
    make_user(portal.db, "boss")
    login(client, "boss")
    page = f"/tenants/{portal.a}/overrides"
    assert "How often it&#39;s read" in client.get(page).text
    client.post(page, data={"key": daytime.SETTING, "action": "save", "value": "night"})
    assert (daytime.choice(portal.db, portal.a), daytime.choice(portal.db, portal.b)) == ("night", "standard")
    listed = client.get(URL).text
    assert "Clients with their own choice" in listed and "How often it&#39;s read: <strong>Nightly only" in listed
    assert client.post(page, data={"key": daytime.SETTING, "action": "save", "value": "hourly"}).status_code == 400
    client.post(page, data={"key": daytime.SETTING, "action": "clear"})
    assert daytime.choice(portal.db, portal.a) == "standard"


def test_system_status_says_how_often(portal, client):
    make_user(portal.db, "boss")
    login(client, "boss")
    assert "Security data" not in client.get("/admin/status").text
    portal.night()
    assert "Security data for 1 of them about every 15 minutes" in client.get("/admin/status").text


def test_somebody_who_sees_one_client_sees_only_its_picture(portal, client):
    portal.night()
    portal.ms.risky = [risky("bob", portal.at(5 * MINUTE))]
    portal.day(16 * MINUTE)
    make_user(portal.db, "some", role="analyst", tenants=[portal.b])
    login(client, "some")
    assert client.get(f"/tenants/{portal.a}/data/risky-users").status_code == 404
    assert "bob@x.com" not in client.get(f"/tenants/{portal.b}/data/risky-users").text
    assert client.get(URL).status_code == 403 and client.post(URL, data={"value": "night"}).status_code == 403
    assert daytime.setting(portal.db) == daytime.STANDARD


def test_the_report_shows_what_was_read_by_day(portal, client):
    make_user(portal.db, "boss")
    login(client, "boss")
    portal.night()
    address = f"/tenants/{portal.a}/data/risky-users"
    assert "bob@x.com" not in client.get(address).text
    portal.ms.risky = [risky("bob", portal.at(5 * MINUTE))]
    portal.day(16 * MINUTE)
    assert "bob@x.com" in client.get(address).text


def test_what_changed_and_an_answer_compare_with_what_was_read_by_day(portal):
    portal.night()
    portal.ms.risky = [risky("bob", portal.at(5 * MINUTE))]
    portal.day(16 * MINUTE)
    now, since = portal.at(17 * MINUTE), portal.at(MINUTE)
    tenant = store.get_tenant(portal.db, portal.a)
    old = TenantSnapshot(portal.db, tenant, as_of=since, whole=True)
    assert old.runs["risky_users"]["id"] == portal.snap.runs["risky_users"]["id"], "no run since"
    found = month_changes.compare_report(portal.db, tenant, "risky-users", since, now, old, portal.snap)
    assert [c.kind for s in found.sections for c in s.changes] == ["added"]

    new = data_reports.build(portal.db, tenant, "risky-users", now, snap=portal.snap, opens=data_reports.everything)
    then, why = month_changes.then(portal.db, tenant, new, since, portal.snap)
    assert why == "" and then is not new, "the report as it was, not today's compared with itself"


def test_a_deleted_client_leaves_nothing_behind(portal):
    portal.night()
    portal.ms.publish(grant("g1", "eve@x.com", portal.at(5 * MINUTE)))
    portal.day(16 * MINUTE)
    lifecycle.delete_tenant(portal.db, store.get_tenant(portal.db, portal.a), "admin")
    for table in ("day_reads", "day_pictures", "change_alerts", "event_cursors"):
        assert not portal.db.execute(f"SELECT 1 FROM {table} WHERE tenant_id = ?", (portal.a,)).fetchone(), table


# -- What a source ignores -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("key", ["admin_activity", "security_alerts", "risky_users", "risk_detections"])
def test_the_security_sources_count_every_change_as_news(key):
    """``Source.ignores`` is for service health. These four judge a read exactly as they did without it."""
    source = daytime.SOURCES[key]
    assert source.ignores == ()
    for kind in source.data:
        held = {kind: {"1": {"title": "a", "updated": "x", "impact": "y"}}}
        for field in ("title", "updated", "impact"):
            after = {kind: {"1": held[kind]["1"] | {field: "other"}}}
            assert source.changed(held, after) and not source.edited(held, after)
        assert source.changed(held, {kind: held[kind] | {"2": {}}})
        assert source.changed(held, {kind: {}}) is not source.fades
        assert not source.changed(held, held) and not source.edited(held, held)


# -- Microsoft's outages ----------------------------------------------------------------------------------------------


def outage(portal, start: timedelta, updated: timedelta | None = None, **fields) -> dict:
    row = sec._issue("EX1", "Delayed mail", "Exchange Online", "incident", "investigating", "", impact="Slow.")
    began = stamp(portal.at(start))
    return row | {"startDateTime": began, "lastModifiedDateTime": stamp(portal.at(updated or start))} | fields


def issue(portal) -> dict:
    (row,) = portal.snap.objects("service_health", "service_issue")
    return row


def fingerprint(portal) -> str | None:
    return day_pictures.stamp(portal.db, portal.a)


def test_an_outage_shows_and_ends_by_day_and_the_message_centre_is_the_nights(portal):
    portal.ms.posts = [{"id": "MC1", "title": "A change", "actionRequiredByDateTime": stamp(portal.at(99 * HOUR))}]
    portal.night()
    portal.ms.posts = []
    portal.ms.issues = [outage(portal, 10 * MINUTE)]
    portal.ms.services = [portal.ms.services[0] | {"status": "serviceDegradation"}]
    assert portal.day(16 * MINUTE) == []  # nobody is alerted
    assert issue(portal)["title"] == "Delayed mail" and not issue(portal)["resolved"]
    assert portal.snap.objects("service_health", "service_status")[0]["status"] == "serviceDegradation"
    assert portal.ids("service_health", "service_message") == ["MC1"]
    assert portal.snap.metric("service_health.incidents_open") == 1
    assert portal.snap.metric("service_messages.action_required") == 1
    assert "/admin/serviceAnnouncement/messages" not in [path for path, _ in portal.ms.asked]
    ended = stamp(portal.at(20 * MINUTE))
    portal.ms.issues = [outage(portal, 10 * MINUTE, isResolved=True, endDateTime=ended, status="serviceRestored")]
    portal.day(32 * MINUTE)
    assert issue(portal)["resolved"] and issue(portal)["end"] == ended
    assert portal.snap.metric("service_health.incidents_open") == 0


def test_microsofts_new_wording_is_kept_but_is_no_news(portal):
    """Every client has the same open issues, so their stored figures mustn't all go out of date with each edit."""
    portal.ms.issues = [outage(portal, -HOUR)]
    portal.night()
    before, rebuilt = fingerprint(portal), list(portal.rebuilt)
    portal.ms.issues = [outage(portal, -HOUR, 10 * MINUTE, impactDescription="Slower.")]
    portal.day(16 * MINUTE)
    assert (issue(portal)["impact"], issue(portal)["updated"]) == ("Slower.", stamp(portal.at(10 * MINUTE)))
    assert fingerprint(portal) == before and portal.rebuilt == rebuilt

    portal.ms.issues = [outage(portal, -HOUR, 20 * MINUTE, status="restoringService")]
    portal.day(32 * MINUTE)
    news = fingerprint(portal)
    assert news != before and len(portal.rebuilt) == len(rebuilt) + 1
    portal.ms.issues = [outage(portal, -HOUR, 40 * MINUTE, status="restoringService", impactDescription="Better.")]
    portal.day(48 * MINUTE)
    assert issue(portal)["impact"] == "Better." and fingerprint(portal) == news


@pytest.mark.parametrize(
    "field, value",
    [("status", "extendedRecovery"), ("service", "Microsoft Teams"), ("endDateTime", "2026-01-01T00:00:00Z")]
    + [("isResolved", True), ("classification", "advisory"), ("title", "Other"), ("startDateTime", "2026-01-01")],
)
def test_anything_else_microsoft_changes_about_an_outage_is_news(portal, field, value):
    portal.ms.issues = [outage(portal, -HOUR)]
    portal.night()
    before = fingerprint(portal)
    portal.ms.issues = [outage(portal, -HOUR, **{field: value})]
    portal.day(16 * MINUTE)
    assert fingerprint(portal) != before


def test_an_outage_that_cant_be_read_by_day_stays_as_it_was(portal):
    portal.ms.issues = [outage(portal, -HOUR)]
    portal.night()
    portal.ms.issues = []
    portal.ms.answers["/admin/serviceAnnouncement/issues"] = (503, {"error": {"code": "x", "message": "busy"}})
    portal.day(16 * MINUTE)
    assert issue(portal)["title"] == "Delayed mail" and portal.row("service_health")["failures"] == 1


def test_an_old_issue_doesnt_go_by_day(portal):
    """It passed the 30 days it's kept for since the night: that isn't news, so the night drops it."""
    ended = {"isResolved": True, "endDateTime": stamp(portal.at(timedelta(days=-29, hours=-23)))}
    portal.ms.issues = [outage(portal, timedelta(days=-31), **ended)]
    portal.night()
    assert portal.ids("service_health", "service_issue") == ["EX1"]
    portal.ms.issues[0]["endDateTime"] = stamp(portal.at(timedelta(days=-31)))
    portal.day(16 * MINUTE)
    assert portal.ids("service_health", "service_issue") == ["EX1"]
