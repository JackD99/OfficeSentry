"""What else Microsoft says of a sign-in (its session, device, browser and network), kept beside it in the event files
(``events.SIGNIN_DETAILS``): asked for over HTTP, stored once, and gone with its sign-in."""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import responses

from officesentry import events, lifecycle, retention, store, tasks
from officesentry.collectors import sign_ins
from officesentry.db import connect
from officesentry.graph import GRAPH_ROOT, GraphClient
from tests import graphdata as gd

URL = f"{GRAPH_ROOT}/beta/auditLogs/signIns"
NOW = datetime(2026, 10, 9, 17, 0, tzinfo=UTC)
SESSION = "00aa2c54-0f3b-4f1e-9c3d-1f2f6f4d5a01"
CORRELATION = "5c1a4b7e-3f0d-4f4e-8f43-6f3b1a2c9d10"
TOKEN = "TGxWOVd2ZEtLRUtBNmZ3Zg"  # 16 bytes
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Edg/128.0.0.0"
DETAILS = {
    "sessionId": SESSION,
    "correlationId": CORRELATION,
    "uniqueTokenIdentifier": TOKEN,
    "autonomousSystemNumber": 64500,
    "userAgent": AGENT,
    "authenticationProtocol": "deviceCode",
    "originalTransferMethod": "deviceCodeFlow",
}
DEVICE = {"deviceId": "d-1", "isManaged": True, "isCompliant": False}


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr(events, "clock", lambda: NOW)


def signin(n=0, days=1.0, **more):
    when = (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = gd._signin(n, when, "ann@x.com", "u1")
    row["deviceDetail"] = {**row["deviceDetail"], **DEVICE}
    return {**row, **DETAILS, **more}


class Microsoft(responses.RequestsMock):
    """The sign-in log: it sends the fields asked for and no others, or refuses the ones in ``refuse``."""

    def __init__(self, rows, refuse=(), status=400):
        super().__init__(assert_all_requests_are_fired=False)
        self.rows, self.refuse, self.status, self.asked = rows, set(refuse), status, []
        self.add_callback(responses.GET, URL, callback=self._answer, content_type="application/json")

    def _answer(self, request):
        query = parse_qs(urlsplit(request.url).query)
        fields = query["$select"][0].split(",")
        self.asked.append(fields)
        if bad := self.refuse & set(fields):
            message = f"Could not find a property named '{min(bad)}' on type 'microsoft.graph.signIn'."
            return self.status, {}, json.dumps({"error": {"code": "BadRequest", "message": message}})
        clauses = [c.split(" ") for c in query["$filter"][0].split(" and ")]
        ops = {"ge": str.__ge__, "le": str.__le__}
        found = [r for r in self.rows if all(ops[op](r["createdDateTime"], v) for _, op, v in clauses)]
        found.sort(key=lambda r: r["createdDateTime"], reverse=True)
        return 200, {}, json.dumps({"value": [{k: v for k, v in r.items() if k in fields} for r in found]})


def ctx(db, tenant_id):
    lines = []
    graph = GraphClient(lambda: "t", sleep=lambda s: None)
    return SimpleNamespace(
        conn=db, tenant={"id": tenant_id}, log=lambda *a: lines.append(a[0]), lines=lines, graph=graph
    )


def read(db, tenant_id, rows, log=events.SIGNIN_LOG, **how):
    c = ctx(db, tenant_id)
    with Microsoft(rows, **how) as ms:
        got = events.ingest(c, log, 30, 100)
    return got, ms, c


def kept(db, tenant_id, **how):
    return list(events.signins_between(db, tenant_id, NOW - timedelta(days=40), NOW, **{"details": True, **how}))


def beside(db, month="2026-10"):
    with closing(connect(events.root(db) / "signins" / f"{month}.db")) as file:
        return file.execute("SELECT COUNT(*) FROM signin_more").fetchone()[0]


def test_each_is_kept_with_its_sign_in_and_a_second_read_adds_nothing(db, two_tenants):
    alpha, bravo = two_tenants
    got, ms, _ = read(db, alpha, [signin(1), signin(2, days=2)])
    assert set(events.SIGNIN_DETAILS) <= set(ms.asked[0]) and got.new == 2
    first = kept(db, alpha)
    assert [{k: s[k] for k in DETAILS} for s in first] == [DETAILS, DETAILS]
    assert first[0]["deviceDetail"].items() >= {**DEVICE, "operatingSystem": "Windows10"}.items()
    got, *_ = read(db, alpha, [signin(1), signin(2, days=2)])
    assert got.new == 0 and kept(db, alpha) == first and beside(db) == 2
    assert kept(db, bravo) == []
    plain = kept(db, alpha, details=False)[0]
    assert not set(DETAILS) & plain.keys() and "deviceId" not in plain["deviceDetail"]


def test_one_persons_sign_ins_with_details_are_theirs_alone(db, two_tenants):
    alpha, _ = two_tenants
    read(db, alpha, [signin(1), signin(2) | {"userPrincipalName": "bob@x.com", "userId": "id-bob"}])
    assert [s["id"] for s in kept(db, alpha, people=["BOB@x.com"])] == ["si-2"]
    assert kept(db, alpha, people=["bob@x.com"])[0]["sessionId"] == DETAILS["sessionId"]
    assert kept(db, alpha, people=[]) == []


def test_the_oldest_first_order_holds_with_details(db, two_tenants):
    alpha, _ = two_tenants
    read(db, alpha, [signin(n, days=n) for n in range(1, 15)])
    newest = [s["id"] for s in kept(db, alpha)]
    assert len(newest) == 14 and [s["id"] for s in kept(db, alpha, oldest_first=True)] == newest[::-1]


def test_a_refused_field_leaves_out_the_new_ones_and_the_sign_ins_still_arrive(db, two_tenants):
    alpha, _ = two_tenants
    got, ms, c = read(db, alpha, [signin(1)], refuse=["sessionId"])
    assert got.new == 1 and got.refused and not got.coverage.gaps
    assert ms.asked[1] == events.SIGNIN_FIELDS.split(",")
    assert any("refused some fields" in line for line in c.lines)
    [s] = kept(db, alpha)
    assert s["userPrincipalName"] == "ann@x.com" and s["sessionId"] is None and s["userAgent"] is None
    assert s["deviceDetail"]["deviceId"] == "d-1"  # it comes with a field that was always asked for
    # A later night Microsoft answers again, and the six hours read twice fill in what was missing.
    read(db, alpha, [signin(1), signin(2, days=0)])
    assert {s["id"]: s["sessionId"] for s in kept(db, alpha)}["si-2"] == SESSION


@pytest.mark.parametrize("status", [401, 403, 404])
def test_any_other_refusal_is_the_logs_own(db, two_tenants, status):
    alpha, _ = two_tenants
    c = ctx(db, alpha)
    with Microsoft([signin(1)], refuse=["sessionId"], status=status) as ms, pytest.raises(events.GraphError):
        events.ingest(c, events.SIGNIN_LOG, 30, 100)
    assert all("sessionId" in fields for fields in ms.asked)


def test_when_even_the_old_fields_are_refused_it_fails_once(db, two_tenants):
    alpha, _ = two_tenants
    c = ctx(db, alpha)
    with Microsoft([signin(1)], refuse=["id"]) as ms, pytest.raises(events.GraphError):
        events.ingest(c, events.SIGNIN_LOG, 30, 100)
    assert len(ms.asked) == 2


def before_215(db, tenant_id, rows):
    """The sign-ins as 2.14 stored them: the files have no table beside, and the log was read to now."""
    read(db, tenant_id, rows)
    for month in events.months(events.root(db), "signins"):
        with closing(connect(events.root(db) / "signins" / f"{month}.db")) as file:
            file.execute("DROP TABLE signin_more")
            file.commit()


def test_a_month_from_before_opens_and_is_read_again_once(db, two_tenants):
    alpha, _ = two_tenants
    rows = [signin(n, days=n) for n in range(1, 25)]  # across two months' files
    before_215(db, alpha, rows)
    old = kept(db, alpha)
    assert len(old) == 24 and {s["sessionId"] for s in old} == {None}
    assert [s["id"] for s in old] == [s["id"] for s in kept(db, alpha, details=False)]
    assert events.read_details(ctx(db, alpha), 30, 100, now=NOW) is None  # nothing says Microsoft gives them yet
    rows = [signin(50, days=0), *rows]
    read(db, alpha, rows)
    with Microsoft(rows) as ms:
        got = events.read_details(ctx(db, alpha), 30, 100, now=NOW)
    assert got.new == 24 and "userPrincipalName" not in ms.asked[0]
    assert {s["sessionId"] for s in kept(db, alpha)} == {SESSION} and len(kept(db, alpha)) == 25
    assert events.read_details(ctx(db, alpha), 30, 100, now=NOW) is None  # done: Microsoft isn't asked again


def test_reading_details_again_never_adds_a_sign_in(db, two_tenants):
    alpha, _ = two_tenants
    read(db, alpha, [signin(1)])
    base, key = events._where(db, alpha)
    added = events.add_details(base, key, [signin(9)])
    assert added.new == 0 and len(kept(db, alpha)) == 1 and beside(db) == 1


def test_the_collector_reads_older_ones_and_a_failure_there_isnt_the_runs(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    before_215(db, alpha, [signin(n, days=n) for n in range(1, 4)])
    rows = [signin(50, days=0), *(signin(n, days=n) for n in range(1, 4))]
    read(db, alpha, rows)
    c = ctx(db, alpha)
    with Microsoft(rows, refuse=["userAgent"]):
        sign_ins.older_details(c, NOW)
    assert "Couldn't read the details of older sign-ins" in c.lines[-1]
    with Microsoft(rows):
        sign_ins.older_details(c, NOW)
    assert c.lines[-1] == "Read the details of 3 older sign-ins"


def test_what_isnt_as_expected_is_cut_or_left_out(db, two_tenants):
    alpha, _ = two_tenants
    odd = {
        "sessionId": "s" * 5000,
        "correlationId": 7,
        "uniqueTokenIdentifier": "not base64!",
        "autonomousSystemNumber": True,
        "userAgent": "A" * 5000,
        "authenticationProtocol": None,
        "originalTransferMethod": ["x"],
    }
    read(db, alpha, [signin(1, **odd, deviceDetail=None), signin(2, days=2, autonomousSystemNumber=-1)])
    one, two = kept(db, alpha)
    assert len(one["sessionId"]) == events.ID_LENGTH and len(one["userAgent"]) == events.AGENT_LENGTH
    assert one["uniqueTokenIdentifier"] == "not base64!" and two["autonomousSystemNumber"] is None
    left_out = ("correlationId", "autonomousSystemNumber", "authenticationProtocol", "originalTransferMethod")
    assert [one[k] for k in left_out] == [None] * 4
    assert one["deviceDetail"]["deviceId"] is None and one["deviceDetail"]["isManaged"] is None


def test_they_go_when_their_sign_ins_go(db, two_tenants, cfg):
    alpha, bravo = two_tenants
    for tenant in (alpha, bravo):
        read(db, tenant, [signin(n, days=n) for n in range(1, 8)])
    assert beside(db) == 14
    retention.prune_history(db, retention.Policy(history_signin_days=30), now=NOW + timedelta(days=26, hours=1))
    left = len(kept(db, alpha))
    assert 0 < left < 7 and beside(db) == 2 * left
    lifecycle.delete_tenant(db, store.get_tenant(db, alpha), "test")
    assert tasks.drain(None, db, None, cfg) == 1
    assert beside(db) == left and len(kept(db, bravo)) == left
