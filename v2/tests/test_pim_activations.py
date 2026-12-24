from datetime import UTC, datetime, timedelta

from officesentry import adminactivity, store
from officesentry.reports import data_reports


def collect(db, tenant, objects, status="succeeded"):
    run = store.enqueue_run(db, tenant, SOURCE)
    for kind, items in objects.items():
        store.add_objects(db, run, kind, items)
    store.finish_run(db, run, status)
    return run


def build(db, tenant, **kwargs):
    result = data_reports.build(db, store.get_tenant(db, tenant), KEY, **kwargs)
    assert "couldn't be built" not in (result.unavailable or "")
    return result


SOURCE, KEY = "admin_activity", "pim-activations"


def test_only_successful_completed_activations(db, two_tenants):
    tenant, other = two_tenants
    at = datetime.now(UTC) - timedelta(days=1)
    event = adminactivity.normalise(
        {
            "activityDateTime": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "category": "RoleManagement",
            "activityDisplayName": "Add member to role completed (PIM activation)",
            "result": "success",
            "initiatedBy": {"app": {"displayName": "PIM service"}},
            "targetResources": [
                {"type": "User", "userPrincipalName": "staff@example.test"},
                {"type": "Role", "displayName": "Exchange Administrator"},
            ],
        }
    )
    collect(
        db,
        tenant,
        {
            "admin_event": [
                ("ok", event),
                ("failed", {**event, "result": "failure"}),
                ("permanent", {**event, "kind": "role_grant"}),
                ("future", {**event, "time": "2099-01-01T00:00:00Z"}),
            ]
        },
    )
    assert build(db, tenant).sections[0].rows == [
        [at.strftime("%Y-%m-%d %H:%M:%S"), "staff@example.test", "Exchange Administrator", "PIM service"]
    ]
    assert build(db, other).unavailable


def test_gaps_and_unavailable_are_explicit(db, two_tenants):
    tenant, _ = two_tenants
    collect(db, tenant, {"audit_window": [("window", {"capped": True})]})
    assert "missing" in build(db, tenant).notes[0]
    collect(db, tenant, {"audit_window": [("window", {"available": False})]})
    assert build(db, tenant).unavailable


def test_history_deduplicates_snapshot_and_marks_missing_ranges(db, two_tenants, monkeypatch):
    from types import SimpleNamespace

    tenant, _ = two_tenants
    now = datetime.now(UTC)
    at = now - timedelta(days=1)
    record = {
        "kind": "role_activation",
        "result": "success",
        "targets": ["Alex"],
        "detail": "Reader",
        "time": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    collect(db, tenant, {"admin_event": [("seen", record)]})
    coverage = SimpleNamespace(
        detailed_from=(at - timedelta(days=1)).timestamp(),
        read_to=now.timestamp(),
        missing=lambda start, end: [(start, start + 1)],
    )

    def history(conn, tenant_id, start, end, kinds=None):
        assert (tenant_id, kinds) == (tenant, ("role_activation",))
        return [record], coverage

    monkeypatch.setattr(adminactivity, "from_history", history)
    report = build(db, tenant)
    assert len(report.sections[0].rows) == 1
    assert "gaps" in report.notes[-1]


def test_no_activations_without_p2_says_why(db, two_tenants):
    tenant, _ = two_tenants
    collect(db, tenant, {"audit_window": [("window", {"available": True, "days": 30})]})
    store.set_capabilities(db, tenant, {"entra_p2": False})
    report = build(db, tenant)
    assert (report.highlights[0].value, report.highlights[0].foot) == ("Not available", "Needs Entra ID P2")
    assert "needs Entra ID P2" in report.sections[0].empty
    store.set_capabilities(db, tenant, {"entra_p2": True})
    assert build(db, tenant).highlights[0].value == 0
