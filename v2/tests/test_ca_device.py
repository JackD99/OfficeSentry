import pytest

from officesentry import grades, store
from officesentry.checks import evaluate
from officesentry.reports import data_reports
from officesentry.snapshot import TenantSnapshot


def collect(db, tenant, objects, source="conditional_access"):
    run = store.enqueue_run(db, tenant, source)
    for kind, items in objects.items():
        store.add_objects(db, run, kind, items)
    store.finish_run(db, run, "succeeded")
    return run


def build(db, tenant, **kwargs):
    result = data_reports.build(db, store.get_tenant(db, tenant), KEY, **kwargs)
    assert "couldn't be built" not in (result.unavailable or "")
    return result


KEY = "conditional-access"
CHECK = "ca_device_required"


def setup(db, tenant, controls, operator="OR", state="enabled", excluded=(), intune=True, p1=True):
    store.set_capabilities(db, tenant, {"intune": intune, "entra_p1": p1})
    collect(
        db,
        tenant,
        {
            "user": [
                ("one", {"accountEnabled": True}),
                ("two", {"accountEnabled": True}),
                ("inactive", {"accountEnabled": False}),
            ]
        },
        "users",
    )
    collect(db, tenant, {"intune_status": [("intune", {"available": intune})]}, "devices")
    policy = {
        "displayName": "Staff devices",
        "state": state,
        "grantControls": {"operator": operator, "builtInControls": controls},
        "conditions": {
            "applications": {"includeApplications": ["All"]},
            "users": {"includeUsers": ["All"], "excludeUsers": list(excluded)},
        },
    }
    collect(db, tenant, {"ca_policy": [("policy", policy)]})
    snap = TenantSnapshot(db, store.get_tenant(db, tenant))
    result = evaluate(snap, only={CHECK})[0]
    section = next(s for s in build(db, tenant).sections if s.title == "Device requirements")
    return result, section


@pytest.mark.parametrize(
    ("controls", "operator", "state", "status"),
    [
        (["compliantDevice"], "OR", "enabled", "pass"),
        (["domainJoinedDevice"], "OR", "enabled", "pass"),
        (["compliantDevice", "domainJoinedDevice"], "OR", "enabled", "pass"),
        (["compliantDevice", "mfa"], "AND", "enabled", "pass"),
        (["compliantDevice", "mfa"], "OR", "enabled", "fail"),
        (["compliantDevice"], "OR", "enabledForReportingButNotEnforced", "fail"),
        (["domainJoinedDevice"], "OR", "disabled", "fail"),
        (["compliantApplication"], "OR", "enabled", "fail"),
    ],
)
def test_enforced_device_grants(db, two_tenants, controls, operator, state, status):
    result, table = setup(db, two_tenants[0], controls, operator, state)
    assert result.status == status
    assert len(table.rows) == 2 and table.flagged == (2 if status == "fail" else 0)
    assert CHECK in next(p for p in grades.PARTS if p.key == "devices").checks


def test_account_exclusion(db, two_tenants):
    result, table = setup(db, two_tenants[0], ["compliantDevice"], excluded=["one"])
    assert [f.object_id for f in result.findings] == ["one"]
    assert table.flagged == 1


@pytest.mark.parametrize("missing", ["intune", "p1"])
def test_missing_licences_are_not_a_pass(db, two_tenants, missing):
    result, table = setup(db, two_tenants[0], ["compliantDevice"], **{missing: False})
    assert result.status == "unavailable"
    assert not table.rows and "Unavailable" in table.empty


@pytest.mark.parametrize("available", [True, None])
def test_damaged_role_or_intune_data_does_not_grade_as_covered(db, two_tenants, available):
    tenant, _ = two_tenants
    setup(db, tenant, ["compliantDevice"])
    collect(db, tenant, {"intune_status": [("intune", {"available": available})]}, "devices")
    collect(db, tenant, {"role_definition": [("role", {"templateId": ["invalid"]})]}, "admin_roles")
    snap = TenantSnapshot(db, store.get_tenant(db, tenant))
    result = evaluate(snap, only={CHECK})[0]
    assert result.status == "unavailable" and not result.findings
    assert "role data" in build(db, tenant).unavailable
    assert ("role data" if available else "Intune") in result.summary
    part = next(p for p in grades.grade([result]).parts if p.key == "devices")
    assert part.grade is None and part.ran == 0 and not part.pulls
