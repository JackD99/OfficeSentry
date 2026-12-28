"""How long the Intune, provisioning and Windows 365 logs are kept: 12 months, whatever the settings say, because that's
what clients are told. The add-on's admin changes follow the setting for the rest of what it collects."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import events, extra_data, retention
from officesentry.adminlogs import entries

NOW = datetime(2026, 12, 27, 3, tzinfo=UTC)
YEAR = datetime(2025, 12, 27, 3, tzinfo=UTC)  # where 12 months before then ends
AGES = {"new": NOW - timedelta(days=1), "within": YEAR + timedelta(hours=1), "past": YEAR - timedelta(hours=1)}
OLDER = {"two years": NOW - timedelta(days=740), "ages ago": NOW - timedelta(days=1500)}


def _write(db, tenant_id, log, when=None) -> None:
    key = events.tenant_key(db, tenant_id, create=True)
    found = [
        entries.Entry(name, int(at.timestamp()), "Policy", "Changed", "done", "ann@x.com", name)
        for name, at in (when or AGES | OLDER).items()
    ]
    assert entries.add(events.root(db), log, key, found).new == len(found)


def _left(db, tenant_id, log) -> set[str]:
    return {e.id for e in entries.between(db, tenant_id, log, NOW - timedelta(days=3000), NOW)}


@pytest.mark.parametrize("log", ["intune", "provisioning", "cloudpcs"])
def test_a_log_is_kept_a_year_whatever_is_set(db, cfg, two_tenants, log):
    alpha, bravo = two_tenants
    for tenant_id in two_tenants:
        _write(db, tenant_id, log)
    cov = events.coverage(db, alpha, log)
    cov.since = int(OLDER["two years"].timestamp())
    cov.read_to = int(NOW.timestamp())
    events.save_coverage(db, alpha, cov)
    for key in ("history_activity_months", "history_daily_months", "history_audit_years"):
        db.execute("INSERT INTO settings (key, value) VALUES (?, 'forever')", (f"retention.{key}",))
    assert retention.apply(db, cfg, NOW)["history_fixed"] == 6
    assert _left(db, alpha, log) == _left(db, bravo, log) == {"new", "within"}
    assert events.coverage(db, alpha, log).since == int(YEAR.timestamp())  # nobody's told it goes back further
    assert retention.apply(db, cfg, NOW)["history_fixed"] == 0


def test_what_a_restore_left_out_stays(db, two_tenants):
    alpha, bravo = two_tenants
    for tenant_id in two_tenants:
        _write(db, tenant_id, "intune")
    retention.prune_fixed(db, NOW, keep=[events.tenant_key(db, bravo)])
    assert _left(db, alpha, "intune") == {"new", "within"}
    assert _left(db, bravo, "intune") == {*AGES, *OLDER}


def test_the_add_ons_admin_changes_follow_its_setting(db, two_tenants):
    alpha, bravo = two_tenants
    for tenant_id in two_tenants:
        _write(db, tenant_id, "adminrecords")
    policy = retention.Policy(history_activity_months=24)
    plan = retention.Plan(policy, {bravo: retention.Policy(history_activity_months=12)})
    counted = retention.prune_history(db, plan, NOW, dry_run=True)["history_activity_months"]
    assert _left(db, alpha, "adminrecords") == {*AGES, *OLDER}
    assert retention.prune_history(db, plan, NOW)["history_activity_months"] == counted == 5
    assert _left(db, alpha, "adminrecords") == set(AGES)
    assert _left(db, bravo, "adminrecords") == {"new", "within"}


def test_every_store_has_a_time_and_the_fixed_ones_are_what_clients_are_told():
    by_setting = [kept_in for stores in retention.HISTORY_STORES.values() for kept_in in stores]
    assert sorted([*by_setting, *retention.FIXED_MONTHS]) == sorted(events.STORES)
    assert set(retention.FIXED_MONTHS.values()) == {12}
    told = {log: i.words for i in extra_data.ITEMS if i.built for log in i.logs}
    assert set(retention.FIXED_MONTHS) <= set(told)
    assert all("kept for a year" in told[log] for log in retention.FIXED_MONTHS)
