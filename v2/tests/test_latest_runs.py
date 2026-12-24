"""Each data source's latest collection, which every report starts from (``store.latest_runs_sql``)."""

from __future__ import annotations

from datetime import datetime

from officesentry import store, tenant_health
from officesentry.snapshot import TenantSnapshot


def _run(db, tenant_id: int, collector: str, day: int, status: str = "succeeded", ended: int | None = None) -> int:
    """A run created on a day of March 2026, that finished the same day unless told otherwise."""
    at = f"2026-03-{day:02}T06:00:00Z"
    finished = None if status in ("queued", "running") else f"2026-03-{ended or day:02}T06:05:00Z"
    run_id = db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, ?, ?, 'schedule', ?, ?)",
        (tenant_id, collector, status, at, finished),
    ).lastrowid
    if finished:
        store.add_objects(db, run_id, "thing", [("a", {"day": day})])
    return run_id


def _runs(db, tenant_id: int, day: int | None = None) -> dict[str, int]:
    tenant = store.get_tenant(db, tenant_id)
    as_of = datetime(2026, 3, day, 12) if day else None
    return {k: r["id"] for k, r in TenantSnapshot(db, tenant, as_of=as_of).runs.items()}


def test_a_snapshot_reads_the_newest_run_of_each_source_that_could_be_read(db, two_tenants):
    alpha, bravo = two_tenants
    _run(db, alpha, "users", 1)
    users = _run(db, alpha, "users", 2, "partial")
    _run(db, alpha, "users", 3, "failed")
    _run(db, alpha, "users", 4, "running")
    devices = _run(db, alpha, "devices", 1)
    _run(db, alpha, "alerts", 1, "failed")  # never read, so there's no data rather than nothing found
    theirs = _run(db, bravo, "users", 9)
    assert _runs(db, alpha) == {"users": users, "devices": devices}
    assert _runs(db, bravo) == {"users": theirs}


def test_a_past_day_has_the_runs_finished_by_then(db, two_tenants):
    alpha, _ = two_tenants
    first = _run(db, alpha, "users", 1)
    late = _run(db, alpha, "users", 3, ended=5)  # began on the 3rd, and wasn't there to read until the 5th
    cleared = _run(db, alpha, "users", 7)
    db.execute("DELETE FROM objects WHERE run_id = ?", (cleared,))
    db.execute("UPDATE runs SET object_count = 1 WHERE id = ?", (cleared,))
    _run(db, alpha, "devices", 6)
    assert _runs(db, alpha, 2) == {"users": first}
    assert _runs(db, alpha, 4) == {"users": first}
    assert _runs(db, alpha, 5) == {"users": late}
    assert _runs(db, alpha, 8)["users"] == late  # the 7th's was tidied away, so the one before it


def test_collection_health_reads_the_newest_run_whatever_became_of_it(db, two_tenants):
    alpha, _ = two_tenants
    _run(db, alpha, "users", 1)
    failed = _run(db, alpha, "users", 2, "failed")
    assert {k: r["id"] for k, r in tenant_health.latest_runs(db, alpha).items()} == {"users": failed}


def test_a_client_never_collected_has_no_runs(db, two_tenants):
    assert _runs(db, two_tenants[0]) == {} == _runs(db, two_tenants[0], 5)
