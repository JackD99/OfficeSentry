from contextlib import closing

import pytest

from officesentry import db as database
from officesentry import grades, projects, store
from officesentry.checks import evaluate
from officesentry.reports import data_reports
from officesentry.snapshot import TenantSnapshot
from tests.conftest import make_user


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


def setup(db, tenant, controls, operator="OR", state="enabled", excluded=(), intune=True, p1=True, people=()):
    store.set_capabilities(db, tenant, {"intune": intune, "entra_p1": p1})
    collect(
        db,
        tenant,
        {
            "user": [
                ("one", {"accountEnabled": True}),
                ("two", {"accountEnabled": True}),
                ("inactive", {"accountEnabled": False}),
                *people,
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
    if status == "fail":  # one policy to roll out: one finding, and no row per account
        assert [(f.subject, f.object_id) for f in result.findings] == [("Tenant", "")]
        assert not table.rows and "No enforced policy" in table.empty
    else:
        assert len(table.rows) == 2 and not table.flagged
    assert CHECK in next(p for p in grades.PARTS if p.key == "devices").checks


def test_account_exclusion(db, two_tenants):
    result, table = setup(db, two_tenants[0], ["compliantDevice"], excluded=["one"])
    assert [f.object_id for f in result.findings] == ["one"]
    assert table.flagged == 1


OUTSIDERS = [
    ("guest", {"accountEnabled": True, "userType": "Guest"}),
    ("glass", {"accountEnabled": True, "displayName": "Break glass 1"}),
]
GLOBAL_ADMIN = {
    "principalId": "glass",
    "roleDefinitionId": "62e90394-69f5-4237-9190-012177145e10",
    "roleName": "Global Administrator",
    "assignment": "active",
}
GLASS_ROLE = {"role_assignment": [("ga", GLOBAL_ADMIN)]}


def test_guests_and_break_glass_accounts_are_listed_but_not_flagged(db, two_tenants):
    collect(db, two_tenants[0], GLASS_ROLE, "admin_roles")
    result, table = setup(db, two_tenants[0], ["compliantDevice"], excluded=["guest", "glass"], people=OUTSIDERS)
    assert result.status == "pass" and not result.findings
    assert len(table.rows) == 4 and not table.flagged
    result, table = setup(db, two_tenants[0], ["compliantDevice"], excluded=["one", "glass"], people=OUTSIDERS)
    assert [f.object_id for f in result.findings] == ["one"] and "1 of 2 accounts" in result.summary
    assert table.flagged == 1


def test_a_name_alone_doesnt_excuse_an_account_from_the_device_policy(db, two_tenants):
    result, _ = setup(db, two_tenants[0], ["compliantDevice"], excluded=["glass"], people=OUTSIDERS)
    assert [f.object_id for f in result.findings] == ["glass"]


def test_a_policy_only_guests_meet_is_no_policy_for_staff(db, two_tenants):
    collect(db, two_tenants[0], GLASS_ROLE, "admin_roles")
    result, _ = setup(db, two_tenants[0], ["compliantDevice"], excluded=["one", "two"], people=OUTSIDERS)
    assert [f.subject for f in result.findings] == ["Tenant"]


def test_a_missing_device_policy_is_a_project_not_a_quick_fix(db, two_tenants):
    tenant = two_tenants[0]
    setup(db, tenant, ["mfa"])
    found = {r.project.key: r for r in projects.recommend(db, store.get_tenant(db, tenant))}
    assert CHECK in {reason.check for reason in found["device_management"].reasons}


def test_the_upgrade_drops_the_old_findings_nobody_touched(tmp_path, monkeypatch):
    old = tmp_path / "before"
    old.mkdir()
    for script in database.MIGRATIONS_DIR.glob("*.sql"):
        if int(script.name[:4]) < 60:
            (old / script.name).write_bytes(script.read_bytes())
    when = "2026-12-21T06:00:00Z"
    touched = {
        "accepted": {"accepted_at": when},
        "noted": {"note": "Ask the client"},
        "snoozed": {"snoozed_until": when},
        "handed": {"handed_to": 1},
        "resolved": {"resolved_at": when},
        "untouched": {},
        "other": {"rule_key": "device_compliance"},
    }
    with closing(database.connect(tmp_path / "upgrade.db")) as conn:
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS_DIR", old)
            database.migrate(conn)
        make_user(conn, "ann")
        tenant = store.create_tenant(conn, "Contoso", "contoso.onmicrosoft.com", None)
        for key, extra in touched.items():
            row = {"tenant_id": tenant, "rule_key": CHECK, "object_id": key, "severity": "medium", "subject": key}
            row |= {"detail": "", "first_seen": when, "last_seen": when} | extra
            conn.execute(
                f"INSERT INTO findings ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values())
            )
        conn.commit()
        database.migrate(conn)
        left = {r["object_id"] for r in conn.execute("SELECT object_id FROM findings")}
        assert left == touched.keys() - {"untouched"}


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


def store_policy(db, tenant):
    return dict(TenantSnapshot(db, store.get_tenant(db, tenant)).objects("conditional_access", "ca_policy")[0])


def test_a_policy_for_some_platforms_only_is_named(db, two_tenants):
    """It isn't enough, but saying there's no policy at all would be wrong."""
    alpha, _ = two_tenants
    setup(db, alpha, ["compliantDevice"])
    policy = store_policy(db, alpha)
    policy["conditions"]["platforms"] = {"includePlatforms": ["windows", "macOS"], "excludePlatforms": []}
    collect(db, alpha, {"ca_policy": [("policy", policy)]})
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    result = evaluate(snap, only={CHECK})[0]
    assert result.status == "fail"
    assert '"Staff devices" asks only on Windows and macOS' in result.findings[0].detail
