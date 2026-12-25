"""The sign-in log read through the day (``daytime.py``): what's new reaches the activity history soon, the week's
summary, its check and its alert follow a few times a day, nothing is missed or stored twice however late Microsoft
lists it, and it gives way to the night and to Microsoft.

Microsoft is ``tests/test_daytime.py``'s, answering for the sign-in log as well: each sign-in can be listed late, and
listed again with more in it."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
import responses

from officesentry import (
    client_settings,
    day_pictures,
    daytime,
    events,
    gate,
    lifecycle,
    ratelimit,
    refreshing,
    retention,
    store,
)
from officesentry.collectors import sign_ins
from officesentry.devices import parse_ts
from officesentry.graph import GraphClient
from officesentry.snapshot import TenantSnapshot
from tests import test_daytime as by_day
from tests.test_daytime import HOUR, MINUTE, stamp, texts

BETA = "https://graph.microsoft.com/beta/auditLogs/signIns"
SOURCES = ("sign_ins",)
QUARTER = 16 * MINUTE
MFA, PASSWORD = "multiFactorAuthentication", "singleFactorAuthentication"
public_dns = by_day.public_dns


def signin(sid: str, at: datetime, upn: str = "eve@x.com", **said) -> dict:
    return {
        "id": sid,
        "createdDateTime": stamp(at),
        "userPrincipalName": upn,
        "userId": f"id-{upn}",
        "appDisplayName": "Outlook",
        "ipAddress": "81.2.69.142",
        "location": {"countryOrRegion": "GB", "city": "Leeds"},
        "status": {"errorCode": 0},
        "authenticationRequirement": MFA,
        "riskLevelDuringSignIn": "none",
        "riskState": "none",
        "isInteractive": True,
        **said,
    }


class Portal(by_day.Portal):
    """``test_daytime.Portal`` whose clients are only read for sign-ins."""

    def __init__(self, *args):
        super().__init__(*args)
        self.listed: list[tuple[datetime, dict]] = []  # (when Microsoft lists it, the sign-in)
        self.refuse: tuple[int, dict, dict] | None = None  # what every request is answered with instead
        self.page = 1000
        self.asked: list[str] = []  # the filter of each request for the log
        self.limited = False  # with the shared limiter, as in the worker

    def list(self, sign_in: dict, late: timedelta = 5 * MINUTE) -> None:
        self.listed.append((parse_ts(sign_in["createdDateTime"]) + late, sign_in))

    def _answer(self, request):
        assert request.method == "GET"
        query = {k: v[0] for k, v in parse_qs(urlsplit(request.url).query).items()}
        self.asked.append(query["$filter"])
        if self.refuse:
            status, headers, body = self.refuse
            return status, headers, json.dumps(body)
        now = {s["id"]: s for at, s in sorted(self.listed, key=lambda x: x[0]) if at <= self.ms.now}
        found = sorted(now.values(), key=lambda s: s["createdDateTime"], reverse=True)
        for op, value in re.findall(r"createdDateTime (ge|le) (\S+)", query["$filter"]):
            found = [
                s for s in found if (s["createdDateTime"] >= value if op == "ge" else s["createdDateTime"] <= value)
            ]
        skip = int(query.get("$skiptoken", 0))
        body = {"value": found[skip : skip + self.page]}
        if len(found) > skip + self.page:
            body["@odata.nextLink"] = f"{BETA}?$filter={query['$filter']}&$skiptoken={skip + self.page}"
        return 200, {}, json.dumps(body)

    def graph(self, tenant, connection):
        limiter = ratelimit.Limiter(sleep=lambda s: None, clock=iter(range(0, 10**9, 1000)).__next__)
        limiter = limiter if self.limited else None
        ref = str(tenant["id"])
        return GraphClient(lambda: "t", sleep=lambda s: None, max_retries=1, limiter=limiter, app="app", tenant=ref)

    def _with_microsoft(self, do) -> list[dict]:
        self.asked = []
        with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
            mock.add_callback(responses.GET, BETA, self._answer)
            mock.add(responses.POST, by_day.HOOK, status=self.hook)
            do()
            return [json.loads(c.request.body) for c in mock.calls if c.request.url == by_day.HOOK]

    def night(self, after: timedelta = timedelta(), sources=SOURCES) -> list[dict]:
        return super().night(after, sources)

    def days(self, until: timedelta, since: timedelta = timedelta()) -> list[str]:
        """Every quarter of an hour from ``since`` to ``until``. Returns what was alerted to."""
        out, at = [], since + QUARTER
        while at <= until:
            out += texts(self.day(at))
            at += QUARTER
        return out

    @property
    def log(self) -> dict[str, dict]:
        rows = list(events.signins_between(self.db, self.a, self.at(-40 * 24 * HOUR), self.at(40 * 24 * HOUR)))
        assert max(Counter(r["id"] for r in rows).values(), default=1) == 1
        return {r["id"]: r for r in rows}

    def account(self, upn: str = "eve@x.com") -> dict:
        return next((a for a in self.snap.objects("sign_ins", "sign_in_account") if a["user"] == upn), {})

    def by_days(self) -> int:
        """The sign-ins in the daily summaries."""
        return sum(r.sign_ins for r in events.daily_between(self.db, self.a, "2000-01-01", "2100-01-01"))

    @property
    def pace(self) -> int | None:
        return self.row("sign_ins")["every"]


@pytest.fixture
def portal(db, vault, cfg, app, two_tenants, monkeypatch):
    return Portal(db, vault, cfg, app, two_tenants, monkeypatch)


# -- It shows soon, and the summary follows --------------------------------------------------------------------------


def test_a_sign_in_is_in_the_history_within_the_half_hour_and_in_the_report_a_few_hours_later(portal):
    portal.list(signin("before", portal.at(-HOUR)))
    portal.night()
    portal.list(signin("new", portal.at(20 * MINUTE)))
    portal.days(32 * MINUTE)
    assert set(portal.log) == {"before", "new"} and portal.by_days() == 2
    assert portal.account()["signIns"] == 1 and portal.snap.pictures == {}
    assert portal.snap.last_read("sign_ins") == portal.snap.runs["sign_ins"]["finished_at"], "as old as its figures"

    portal.days(daytime.SUMMARY + QUARTER, since=32 * MINUTE)
    assert portal.account()["signIns"] == 2 and portal.snap.metric("signins.total") == 2
    status = portal.snap.objects("sign_ins", "sign_in_status")[0]
    assert status["signIns"] == 2 and not status["truncated"]
    assert parse_ts(portal.snap.last_read("sign_ins")) >= portal.at(daytime.SUMMARY)


def test_the_figures_are_rebuilt_after_a_summary_and_not_after_a_read(portal):
    portal.night()
    for quarter in range(1, 45):  # 11 hours and 44 minutes, a sign-in in each
        portal.list(signin(f"s{quarter}", portal.at(quarter * QUARTER - 10 * MINUTE)))
        portal.day(quarter * QUARTER)
    assert len(portal.log) == 44 and portal.rebuilt == [portal.a, portal.a]


def test_a_risky_sign_in_alerts_once_whoever_finds_it(portal):
    portal.night()
    portal.list(signin("bad", portal.at(HOUR), riskLevelDuringSignIn="high", riskState="atRisk"))
    assert portal.days(9 * HOUR) == ["eve@x.com"]
    assert portal.open() == [("risky_sign_ins", "id-eve@x.com")]
    assert portal.night(24 * HOUR) == [] and portal.days(33 * HOUR, since=24 * HOUR) == []


def test_refresh_now_summarises_at_once_and_the_reads_go_on_from_it(portal, db):
    portal.night()
    portal.list(signin("new", portal.at(HOUR)))
    portal.days(2 * HOUR)
    assert portal.account() == {}
    tenant = store.get_tenant(db, portal.a)
    assert refreshing.offer(db, tenant, SOURCES, portal.at(2 * HOUR)).due == SOURCES, "a read of the log isn't one"
    portal.night(2 * HOUR)
    assert portal.account()["signIns"] == 1
    portal.day(2 * HOUR + QUARTER)
    assert len(portal.asked) == 1 and portal.row("sign_ins")["read_at"] is None


# -- Nothing missed, nothing twice -----------------------------------------------------------------------------------


@pytest.mark.parametrize("late", [40 * MINUTE, 3 * HOUR, 5 * HOUR])
def test_one_listed_late_is_found_by_the_next_summary(portal, late):
    portal.night()
    portal.list(signin("slow", portal.at(HOUR)), late=late)
    portal.days(HOUR + late + daytime.SUMMARY + 2 * QUARTER)
    assert set(portal.log) == {"slow"} and portal.account()["signIns"] == 1


def test_one_listed_later_than_the_day_looks_back_is_found_by_the_night(portal):
    portal.night()
    portal.list(signin("slow", portal.at(HOUR)), late=14 * HOUR)
    portal.days(23 * HOUR)
    assert portal.log == {}
    portal.night(24 * HOUR)
    assert set(portal.log) == {"slow"} and portal.account()["signIns"] == portal.by_days() == 1


def test_the_night_goes_back_as_far_as_it_would_have(portal):
    portal.night()
    night = events.coverage(portal.db, portal.a, "signins").read_to
    portal.days(9 * HOUR)
    assert events.coverage(portal.db, portal.a, "signins").read_to == night
    portal.night(24 * HOUR)
    assert parse_ts(portal.asked[0].split()[2]) == datetime.fromtimestamp(night, UTC) - 6 * HOUR


def test_it_looks_back_an_hour_and_before_a_summary_as_far_as_the_night(portal):
    portal.night()
    portal.day(QUARTER)
    portal.day(2 * QUARTER)
    assert parse_ts(portal.asked[0].split()[2]) == portal.at(QUARTER) - HOUR
    portal.day(daytime.SUMMARY + MINUTE)
    assert len(portal.asked) == 1
    began = parse_ts(portal.snap.runs["sign_ins"]["started_at"])
    assert parse_ts(portal.asked[0].split()[2]) == began - 6 * HOUR


# -- What Microsoft adds to a sign-in afterwards ---------------------------------------------------------------------


def test_what_microsoft_adds_later_is_filled_in_and_counts_once(portal):
    portal.night()
    first = signin("s", portal.at(HOUR), authenticationRequirement=None, riskLevelDuringSignIn=None, riskState=None)
    portal.list(first)
    portal.days(HOUR + 2 * QUARTER)
    assert portal.log["s"]["authenticationRequirement"] is None
    assert events.daily_between(portal.db, portal.a, "2000-01-01", "2100-01-01")[0].mfa == 0

    portal.list(signin("s", portal.at(HOUR), riskLevelDuringSignIn="high", riskState="atRisk"), late=100 * MINUTE)
    alerted = portal.days(9 * HOUR, since=HOUR + 2 * QUARTER)
    assert alerted == ["eve@x.com"], "raised later, told once"
    assert portal.log["s"]["riskLevelDuringSignIn"] == "high" and portal.log["s"]["authenticationRequirement"] == MFA
    (day,) = events.daily_between(portal.db, portal.a, "2000-01-01", "2100-01-01")
    assert (day.sign_ins, day.mfa) == (1, 1) and portal.account()["signIns"] == portal.account()["mfa"] == 1
    assert portal.night(24 * HOUR) == [] and portal.by_days() == 1


def test_a_blank_or_hidden_answer_never_replaces_what_is_known(portal):
    portal.list(
        signin(
            "s",
            portal.at(-HOUR),
            status={"errorCode": 50126, "failureReason": "Wrong password"},
            riskLevelDuringSignIn="high",
            riskState="atRisk",
            riskEventTypes_v2=["leakedCredentials"],
        )
    )
    portal.night()
    known = portal.log["s"]
    vague = signin("s", portal.at(-HOUR), authenticationRequirement=None, status={}, riskEventTypes_v2=[])
    portal.list({**vague, "riskLevelDuringSignIn": "hidden", "riskState": "hidden"}, late=HOUR + 5 * MINUTE)
    portal.night(HOUR)
    assert portal.log["s"] == known


def test_a_sign_in_that_turned_out_to_succeed_loses_its_failure_reason(portal):
    failed = {"errorCode": 50074, "failureReason": "Strong authentication is required"}
    portal.list(signin("s", portal.at(-HOUR), status=failed))
    portal.night()
    portal.list(signin("s", portal.at(-HOUR)), late=HOUR + 5 * MINUTE)
    portal.day(QUARTER)
    assert portal.log["s"]["status"] == {"errorCode": 0, "failureReason": None}
    assert events.daily_between(portal.db, portal.a, "2000-01-01", "2100-01-01")[0].succeeded == 1


# -- Which clients, and when -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("why", ["setting", "own setting", "paused", "archived", "lockdown", "no licence", "a night"])
def test_the_log_isnt_read_by_day(portal, why):
    db = portal.db
    if why == "no licence":
        store.set_capabilities(db, portal.a, {"entra_p1": False})
    portal.night()
    if why == "setting":
        daytime.save_setting(db, daytime.NIGHT)
    elif why == "own setting":
        client_settings.save(db, portal.a, daytime.SETTING, daytime.NIGHT, "admin")
    elif why == "paused":
        db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (portal.a,))
    elif why == "archived":
        lifecycle.archive(db, store.get_tenant(db, portal.a), "admin")
    elif why == "lockdown":
        gate.close(portal.cfg.data_dir, gate.LOCKDOWN, "admin", collect=False)
    elif why == "a night":  # another client's, which this one's log would slow down
        store.enqueue_run(db, portal.b, "users", trigger="schedule")
    portal.day(5 * HOUR)
    assert portal.asked == []


def test_a_queue_reads_what_alerts_first_and_the_logs_in_the_end(portal, db):
    portal.night()
    row = "INSERT INTO day_reads (tenant_id, collector, base_run_id, next_read_at) VALUES (?, ?, 1, ?)"
    db.execute("DELETE FROM day_reads")
    now = portal.at(HOUR)
    db.execute(row, (portal.a, "sign_ins", stamp(now - 5 * MINUTE)))
    db.execute(row, (portal.b, "risky_users", stamp(now - MINUTE)))
    assert daytime._due(db, now) == [(portal.b, False), (portal.a, True)]
    db.execute("UPDATE day_reads SET next_read_at = ? WHERE collector = 'sign_ins'", (stamp(now - 12 * MINUTE),))
    assert daytime._due(db, now) == [(portal.a, True), (portal.b, False)]


# -- When Microsoft pushes back, or doesn't answer -------------------------------------------------------------------


def too_many(scope: str) -> tuple:
    headers = {"Retry-After": "5", **({"x-ms-throttle-scope": f"{scope}/ReadOnly/app/t"} if scope else {})}
    return 429, headers, {"error": {"code": "TooManyRequests", "message": "Slow down"}}


@pytest.mark.parametrize("scope", ["Tenant_Application", ""])
def test_a_client_microsoft_holds_back_is_read_less_often_and_then_more_often_again(portal, scope):
    portal.limited = True
    portal.night()
    at, seen = QUARTER, []
    portal.refuse = too_many(scope)
    for _ in range(4):
        portal.day(at)
        seen.append(portal.pace)
        at = parse_ts(portal.row("sign_ins")["next_read_at"]) - portal.began
    assert seen == [30, 60, 120, 240] and daytime._app_pace(portal.db) is None
    assert daytime.status(portal.db, portal.at(at)).slowed == 1
    portal.refuse, paces = None, []
    portal.list(signin("meanwhile", portal.at(HOUR)))
    for _ in range(4 * daytime.EASE):
        portal.day(at)
        assert len(portal.asked) == 1
        paces.append(portal.pace)
        at = parse_ts(portal.row("sign_ins")["next_read_at"]) - portal.began
    assert paces[daytime.EASE - 1 :: daytime.EASE] == [120, 60, 30, None]
    assert set(portal.log) == {"meanwhile"}


def test_when_the_whole_app_is_held_back_every_client_is_read_less_often(portal):
    portal.limited = True
    portal.night()
    portal.refuse = too_many("Application")
    portal.day(QUARTER)
    assert daytime._app_pace(portal.db) == 30 and portal.pace is None
    assert daytime.status(portal.db, portal.at(QUARTER)).sign_ins_every == 30 * MINUTE
    portal.refuse = None
    portal.day(QUARTER + 31 * MINUTE)
    assert len(portal.asked) == 1
    portal.day(QUARTER + 50 * MINUTE)
    assert portal.asked == [], "still every half hour"
    for n in range(3, 8):
        portal.day(QUARTER + n * 31 * MINUTE)
    assert daytime._app_pace(portal.db) is None


@pytest.mark.parametrize("after", [QUARTER, daytime.SUMMARY + QUARTER])
def test_a_read_that_fails_changes_nothing_and_the_next_gets_it(portal, after):
    portal.list(signin("before", portal.at(-HOUR), riskLevelDuringSignIn="high", riskState="atRisk"))
    portal.night()
    before = portal.open(), portal.account(), portal.snap.last_read("sign_ins")
    portal.list(signin("new", portal.at(MINUTE)))
    portal.refuse = (503, {}, {"error": {"code": "serviceUnavailable", "message": "Try later"}})
    assert portal.day(after) == []
    assert (portal.open(), portal.account(), portal.snap.last_read("sign_ins")) == before
    assert portal.row("sign_ins")["failures"] == 1 and portal.pace is None
    portal.refuse = None
    portal.day(after + 31 * MINUTE)
    assert set(portal.log) == {"before", "new"} and portal.row("sign_ins")["failures"] == 0


def test_more_than_one_read_can_take_is_carried_on_with(portal, monkeypatch):
    portal.night()
    monkeypatch.setattr(sign_ins, "DAY_PAGES", 2)
    portal.page = 2
    for n in range(7):
        portal.list(signin(f"s{n}", portal.at(n * MINUTE)))
    at = daytime.SUMMARY + QUARTER
    portal.day(at)
    assert len(portal.log) == 4 and portal.snap.pictures == {}, "no summary of part of it"
    monkeypatch.setattr(sign_ins, "DAY_PAGES", 20)
    portal.day(at + QUARTER)
    portal.day(at + 2 * QUARTER)
    assert len(portal.log) == 7 and portal.account()["signIns"] == 7


def test_a_week_the_night_hasnt_finished_reading_isnt_summarised_by_day(portal, monkeypatch):
    monkeypatch.setattr(sign_ins, "SIGNIN_PAGES", 1)
    portal.page = 2
    for n in range(6):
        portal.list(signin(f"old{n}", portal.at(-n * 24 * HOUR - HOUR)))
    portal.night()
    assert portal.snap.objects("sign_ins", "sign_in_status")[0]["truncated"]
    portal.page = 1000
    portal.list(signin("new", portal.at(HOUR)))
    portal.days(5 * HOUR)
    assert "new" in portal.log and portal.snap.pictures == {} and portal.row("sign_ins")["failures"] == 0
    assert parse_ts(portal.asked[0].split()[2]) > portal.at(3 * HOUR), "no further back than usual"


# -- What's kept -----------------------------------------------------------------------------------------------------


def test_it_leaves_no_runs_or_history_and_its_picture_goes_with_the_next_run(portal, db):
    portal.night()

    def counts():
        return [db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("runs", "metrics", "objects")]

    before = counts()
    portal.list(signin("new", portal.at(HOUR)))
    portal.days(5 * HOUR)
    assert counts() == before and day_pictures.over(db, portal.a, portal.snap.runs) == {"sign_ins"}
    assert TenantSnapshot(db, store.get_tenant(db, portal.a), as_of=portal.at(HOUR)).metric("signins.total") == 0
    portal.night(24 * HOUR)
    assert db.execute("SELECT COUNT(*) FROM day_pictures").fetchone()[0] == 0
    assert portal.account()["signIns"] == 1


def test_a_picture_of_sign_ins_is_kept_no_longer_than_sign_in_detail(portal, db):
    portal.night()
    portal.list(signin("new", portal.at(HOUR)))
    portal.days(5 * HOUR)
    retention.prune_signin_detail(db, 30, now=portal.at(20 * 24 * HOUR))
    assert db.execute("SELECT COUNT(*) FROM day_pictures").fetchone()[0] == 1
    retention.prune_signin_detail(db, 30, now=portal.at(40 * 24 * HOUR))
    assert db.execute("SELECT COUNT(*) FROM day_pictures").fetchone()[0] == 0


def test_two_clients_with_the_same_sign_in_stay_apart(portal, db):
    portal.list(signin("same", portal.at(-HOUR)))
    portal.night()
    assert portal.log and not list(events.signins_between(db, portal.b, portal.at(-48 * HOUR), portal.at(HOUR)))
