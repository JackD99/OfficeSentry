"""Apple certificates and tokens in Intune: the collector, Coming up and the Autopilot and enrolment report, with the
states a client without the permission, without Intune or with a failed read is in."""

from datetime import UTC, datetime

from officesentry import enrolment, store, upcoming
from officesentry.reports import data_reports
from officesentry.snapshot import TenantSnapshot
from tests import deadlinesdata as dld
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import SKUS

ERROR = (500, {"error": {"code": "InternalServerError", "message": "x"}})
DENIED = (403, {"error": {"code": "Forbidden", "message": "Insufficient privileges"}})
NO_INTUNE = [{**SKUS[0], "servicePlans": [{"servicePlanName": "AAD_PREMIUM", "provisioningStatus": "Success"}]}]
TITLE = "Apple certificates and tokens"


def _snap(db, tenant_id):
    return TenantSnapshot(db, store.get_tenant(db, tenant_id))


def _coming_up(db, tenant_id):
    return upcoming.collect(db, [store.get_tenant(db, tenant_id)])


def _items(up):
    return [i for i in up.items if i.type == upcoming.APPLE]


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "autopilot", datetime.now(UTC))


def _section(report):
    return next((s for s in report.sections if s.title == TITLE), None)


def test_keeps_dates_and_never_the_certificate_or_token(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    assert store.latest_run(db, alpha, "apple_tokens")["status"] == "succeeded"
    snap = _snap(db, alpha)
    links = enrolment.apple_links(snap)
    assert [(r["kind"], r["name"], r["account"]) for r in links] == [
        (enrolment.PUSH, None, "apple@x.com"),
        (enrolment.ENROLMENT, "Contoso phones", "apple@x.com"),
        (enrolment.APPS, "Contoso", "apps@x.com"),
    ]
    assert "KEEP-ME-OUT" not in str(links) and "com.apple.mgmt" not in str(links)


def test_coming_up_lists_what_runs_out_within_90_days(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    push, enrol = _items(_coming_up(db, alpha))  # the app token lasts 200 days
    assert push.title == "Apple push certificate" and push.severity == "high" and push.days in (19, 20)
    assert "the same Apple account (apple@x.com)" in push.detail and "enrolled again" in push.detail
    assert enrol.title == "Apple enrolment token “Contoso phones”" and enrol.severity == "medium"
    make_user(db, "admin")
    login(client, "admin")
    assert b"Apple push certificate" in client.get("/upcoming").data
    page = client.get(push.href).get_data(as_text=True)
    assert "Apple app purchase token" in page and "Runs out" in page


def test_expired_and_invalid_ones(db, two_tenants):
    alpha, _ = two_tenants
    apps = [dld.apps_token("v1", "Old", -300, "expired"), dld.apps_token("v2", "Moved", 200, "invalid")]
    seed_tenant(db, alpha, deadlines_kw={"push": dld.push(-3), "apps": apps, "enrolment": []})
    items = _items(_coming_up(db, alpha))
    assert [(i.title, i.window) for i in items] == [("Apple push certificate", upcoming.NOW)]  # not one long gone
    section = _section(_report(db, alpha))
    rows = {r[1] or r[0]: (r[4], flag) for r, flag in zip(section.rows, section.flags, strict=True)}
    assert rows["Apple push certificate"] == ("Expired", "high") and rows["Old"] == ("Expired", "high")
    assert rows["Moved"][1] == "high" and "no longer valid" in str(section.rows)


def test_no_apple_devices_is_not_a_failure(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, deadlines_kw={"push": {}, "apps": [], "enrolment": []})  # Microsoft answers 404
    assert store.latest_run(db, alpha, "apple_tokens")["status"] == "succeeded"
    assert enrolment.apple_status(_snap(db, alpha)) == dict.fromkeys(enrolment.APPLE, "read")
    section = _section(_report(db, alpha))
    assert section.rows == [] and "isn't linked to Apple" in section.empty


def test_one_that_fails_keeps_the_others_and_says_so(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, deadlines_kw={"status": {dld.ENROLMENT_URL: ERROR}})
    assert store.latest_run(db, alpha, "apple_tokens")["status"] == "partial"
    up = _coming_up(db, alpha)
    assert [i.title for i in _items(up)] == ["Apple push certificate"]
    assert "Apple certificates and tokens couldn't be read" in " ".join(upcoming.report(up).notes)
    report = _report(db, alpha)
    assert any("enrolment tokens" in n for n in report.notes) and _section(report).rows


def test_a_list_microsoft_wont_answer_is_never_shown_as_none(db, two_tenants):
    alpha, _ = two_tenants
    refused = (400, {"error": {"code": "BadRequest", "message": "Request not valid"}})
    seed_tenant(db, alpha, deadlines_kw={"push": {}, "enrolment": [], "status": {dld.APPS_URL: refused}})
    assert enrolment.apple_status(_snap(db, alpha))[enrolment.APPS] == "unavailable"
    report = _report(db, alpha)
    assert any("app purchase tokens" in n for n in report.notes)
    assert _section(report).empty == "None in what could be read."


def test_waiting_for_the_permission(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, our_app={"missing": (enrolment.PERMISSION,)})
    assert store.latest_run(db, alpha, "apple_tokens")["status"] == "succeeded"
    assert set(enrolment.apple_status(_snap(db, alpha)).values()) == {"waiting"}
    up = _coming_up(db, alpha)
    assert _items(up) == [] and up.apple_waiting == 1
    assert "aren't listed for 1 client that hasn't approved" in " ".join(upcoming.report(up).notes)
    seed_tenant(db, alpha, our_app={"missing": (enrolment.PERMISSION,)}, deadlines_kw={"status": {}})
    refused = {url: DENIED for url in (dld.PUSH_URL, dld.APPS_URL, dld.ENROLMENT_URL)}
    seed_tenant(db, alpha, deadlines_kw={"status": refused})  # approved, so the refusal is Intune's
    assert set(enrolment.apple_status(_snap(db, alpha)).values()) == {"unavailable"}


def test_without_intune(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=NO_INTUNE)
    assert set(enrolment.apple_status(_snap(db, alpha)).values()) == {"unavailable"}
    up = _coming_up(db, alpha)
    assert _items(up) == [] and up.apple_waiting == 0
