from datetime import UTC, datetime, timedelta

import pytest

from officesentry import store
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


SOURCE, KEY = "conditional_access", "ca-history"


def policy(db, tenant, state):
    items = [] if state is None else [("one", {"state": state, "displayName": "Staff"})]
    run = collect(db, tenant, {"ca_policy": items})
    store.add_metric(db, run, tenant, "ca.policies_total", len(items))
    return run


def test_reversal_is_two_changes_even_on_one_day(db, two_tenants):
    tenant, other = two_tenants
    for state in ("enabled", "disabled", "enabled"):
        policy(db, tenant, state)
    policy(db, other, "other")
    rows = build(db, tenant).sections[0].rows
    assert len(rows) == 2
    assert [row[3:6] for row in rows] == [
        ["State", "State: Off", "State: On"],
        ["State", "State: On", "State: Off"],
    ]
    assert not build(db, other).sections[0].rows


@pytest.mark.parametrize("gap", ["failed", "skipped", "truncated", "missing", "pruned"])
def test_gaps_reset_the_baseline(db, two_tenants, gap):
    tenant, _ = two_tenants
    first = policy(db, tenant, "enabled")
    if gap == "missing":
        then = datetime.now(UTC) - timedelta(days=3)
        db.execute("UPDATE runs SET finished_at=? WHERE id=?", (then.strftime("%Y-%m-%dT%H:%M:%SZ"), first))
    elif gap == "truncated":
        db.execute("UPDATE runs SET truncated=1 WHERE id=?", (policy(db, tenant, None),))
    elif gap == "pruned":
        db.execute("DELETE FROM objects WHERE run_id=?", (policy(db, tenant, "disabled"),))
    else:
        collect(db, tenant, {}, "failed" if gap == "failed" else "succeeded")
    policy(db, tenant, None)
    changes, gaps = build(db, tenant).sections
    assert not changes.rows and gaps.rows


def test_confirmed_empty_and_restored_policy(db, two_tenants):
    tenant, _ = two_tenants
    for state in ("enabled", None, "enabled"):
        policy(db, tenant, state)
    assert [r[2] for r in build(db, tenant).sections[0].rows] == ["Added", "Removed"]


def test_reordering_is_not_an_edit(db, two_tenants):
    tenant, _ = two_tenants
    for users in (["a", "b"], ["b", "a"], ["c"]):
        collect(
            db,
            tenant,
            {"ca_policy": [("one", {"conditions": {"users": {"includeUsers": users}}, "modifiedDateTime": users[0]})]},
        )
    rows = build(db, tenant).sections[0].rows
    assert len(rows) == 1 and rows[0][3] == "Users included"


def test_past_report_stops_at_requested_date(db, two_tenants):
    tenant, _ = two_tenants
    cutoff = datetime.now(UTC) - timedelta(days=1)
    for i, state in enumerate(("enabled", "disabled", "enabled")):
        stamp = (cutoff + timedelta(hours=i - 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        db.execute("UPDATE runs SET finished_at=? WHERE id=?", (stamp, policy(db, tenant, state)))
    assert len(build(db, tenant, as_of=cutoff).sections[0].rows) == 1
    assert len(build(db, tenant).sections[0].rows) == 2


def test_first_collection_is_a_baseline_even_if_report_clock_is_earlier(db, two_tenants):
    tenant, _ = two_tenants
    earlier = datetime.now(UTC) - timedelta(days=1)
    policy(db, tenant, "enabled")
    report = build(db, tenant, now=earlier)
    assert not report.unavailable and not report.sections[0].rows
    assert build(db, tenant, as_of=earlier).unavailable


def test_settings_are_named_in_words_and_new_ones_by_microsofts_name(db, two_tenants):
    tenant, _ = two_tenants
    for operator, state in (("OR", "enabledForReportingButNotEnforced"), ("AND", "enabled")):
        item = {"state": state, "grantControls": {"operator": operator}, "conditions": {"brandNew": operator}}
        collect(db, tenant, {"ca_policy": [("one", item)]})
    row = build(db, tenant).sections[0].rows[0]
    assert row[3].parts == ("conditions.brandNew", "Grant controls needed (AND is all, OR is any one)", "State")
    assert "State: Report-only" in str(row[4]) and "State: On" in str(row[5])


def test_settings_and_groups_are_in_words(db, two_tenants):
    tenant, _ = two_tenants
    for groups, hours in (([], 1), (["g1"], 4)):
        item = {
            "state": "enabled",
            "displayName": "Staff",
            "conditions": {"users": {"includeGroups": groups}},
            "sessionControls": {"signInFrequency": {"value": hours, "isEnabled": True}},
        }
        run = store.enqueue_run(db, tenant, "groups")
        store.add_objects(db, run, "group", [("g1", {"displayName": "Finance", "memberIds": []})])
        store.finish_run(db, run, "succeeded")
        store.add_metric(db, collect(db, tenant, {"ca_policy": [("one", item)]}), tenant, "ca.policies_total", 1)
    (row,) = build(db, tenant).sections[0].rows
    assert row[3].parts == ("Groups included", "Sign-in frequency (value)")
    assert row[4].parts == ("Groups included: None", "Sign-in frequency (value): 1")
    assert row[5].parts == ("Groups included: Finance", "Sign-in frequency (value): 4")
