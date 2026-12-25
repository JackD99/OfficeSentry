"""Risk detections (2.8): the collector, the report and every reason it can have nothing to show. Graph is
simulated at the HTTP level (``tests.identitydata``)."""

from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import pytest
import responses

from officesentry import store
from officesentry.graph import GraphClient
from officesentry.reports import data_reports
from officesentry.worker import execute_run
from tests import identitydata as idd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_risky_users import P2_SKUS

PERMISSION = "IdentityRiskEvent.Read.All"


def _run(db, tenant_id, p2=True):
    store.set_capabilities(db, tenant_id, {"entra_p1": True, "entra_p2": p2})
    store.enqueue_run(db, tenant_id, "risk_detections")
    run = store.claim_next_run(db)
    return run["id"], execute_run(db, run, lambda t, c: GraphClient(lambda: "t", sleep=lambda s: None))


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "risk-detections", datetime.now(UTC))


def _rows(report, title) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, r, strict=True)) for r in section.rows]


@responses.activate
def test_collector_reads_the_last_90_days(db, two_tenants):
    alpha, _ = two_tenants
    responses.get(idd.DETECTIONS_URL, json={"value": [*idd.RISK_DETECTIONS, {"id": None}, "damaged"]})
    run_id, status = _run(db, alpha)
    assert status == "succeeded"
    query = parse_qs(urlsplit(responses.calls[0].request.url).query)
    assert query["$filter"][0].startswith("detectedDateTime ge ") and query["$top"] == ["500"]
    assert "riskEventType" in query["$select"][0]
    rows = {r["_id"]: r for r in store.run_objects(db, run_id, "risk_detection")}
    assert set(rows) == {"rd1", "rd2", "rd3", "rd4"}
    assert (rows["rd1"]["kind"], rows["rd1"]["city"], rows["rd1"]["country"]) == ("unfamiliarFeatures", "Paris", "FR")
    assert rows["rd2"]["ip"] is None and rows["rd2"]["city"] is None  # a leaked password has no place


def test_report_leads_with_what_is_still_open(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=P2_SKUS)
    report = _report(db, alpha)
    assert report.unavailable is None
    kinds = _rows(report, "What was detected")
    assert [k["What was seen"] for k in kinds] == [
        "Leaked password",
        "Unfamiliar place or device",
        "Password spraying",
    ]
    assert kinds[0]["What to do"].startswith("Reset the password") and kinds[1]["What to do"].startswith("Ask")
    assert (kinds[1]["Detections"], kinds[1]["Still open"], kinds[1]["Accounts"]) == (2, 1, 1)
    every = _rows(report, "Every detection")
    assert [r["Account"] for r in every] == ["ann@x.com", "bob@x.com", "info@x.com", "ann@x.com"]  # newest first
    assert every[0]["Place"] == "Paris, FR" and every[2]["How it ended"] == "The person reset their password securely"
    figures = {h.label: h.value for h in report.highlights}
    assert figures == {"Detections still open": 2, "Accounts affected": 2, "Detections": 4}


def test_a_kind_microsoft_adds_later_still_reads_as_words(db, two_tenants):
    alpha, _ = two_tenants
    new = {**idd.RISK_DETECTIONS[0], "riskEventType": "brandNewKind"}
    seed_tenant(db, alpha, skus=P2_SKUS, risk_detections=[new])
    assert _rows(_report(db, alpha), "What was detected")[0]["What was seen"] == "Brand new kind"


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        ((403, {"error": {"code": "Forbidden", "message": "Missing scopes"}}), PERMISSION),
        ((400, {"error": {"code": "BadRequest", "message": "Broken"}}), "couldn't read"),
    ],
)
def test_refused_or_failed(db, two_tenants, answer, says):
    alpha, _ = two_tenants
    with responses.RequestsMock() as rsps:
        rsps.get(idd.DETECTIONS_URL, status=answer[0], json=answer[1])
        _run(db, alpha)
    report = _report(db, alpha)
    assert says in report.unavailable and not report.sections


def test_without_p2_nothing_is_asked(db, two_tenants):
    alpha, _ = two_tenants
    with responses.RequestsMock() as rsps:  # any call would fail
        _, status = _run(db, alpha, p2=False)
        assert len(rsps.calls) == 0
    assert status == "succeeded"
    assert "needs Entra ID P2" in _report(db, alpha).unavailable


def test_never_collected_and_a_cloud_without_it(db, two_tenants):
    alpha, _ = two_tenants
    assert "haven't been collected yet" in _report(db, alpha).unavailable
    db.execute("UPDATE tenants SET cloud = 'china' WHERE id = ?", (alpha,))
    assert "21Vianet" in _report(db, alpha).unavailable


def test_page_opens(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=P2_SKUS)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/data/risk-detections", follow_redirects=True)  # on the Risky users page
    assert page.status_code == 200 and "Leaked password" in page.get_data(as_text=True)
