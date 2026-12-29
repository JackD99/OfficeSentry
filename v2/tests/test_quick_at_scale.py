"""Work that grew with a client's history or with the number of clients, and what replaced it gives the same answers."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import state_history, store, tasks
from officesentry.reports import data_reports, precomputed
from officesentry.snapshot import TenantSnapshot
from tests.test_state_history import _collect


def _statements(db, ask) -> tuple[object, int]:
    ran = []
    db.set_trace_callback(ran.append)
    try:
        return ask(), len(ran)
    finally:
        db.set_trace_callback(None)


def _group(night: int, **more) -> tuple[str, dict]:
    return "g", {"displayName": "Everyone", "examined": True, "lastActivity": f"2026-10-{night:02}", **more}


@pytest.mark.parametrize("nights", [3, 25])
def test_a_large_groups_first_count_is_found_without_reading_every_night(db, two_tenants, nights):
    """Each large group read before 2.13 rebuilt itself for every night there was, which took a client of 6,000
    accounts most of an hour while every other client's figures waited."""
    alpha, _ = two_tenants
    for night in range(1, nights):
        _collect(db, alpha, {"group": [_group(night)]}, collector="groups")
    _collect(db, alpha, {"group": [_group(nights, outsideMemberCount=4, guests=["a@x.com"])]}, collector="groups")
    counted = lambda g: "outsideMemberCount" in g  # noqa: E731
    found, asked = _statements(db, lambda: state_history.first_like(db, alpha, "groups", "group", "g", counted))
    copies = state_history.object_copies(db, alpha, "groups", "group", "g")
    first = next(g for _, g in copies if counted(g))
    assert found == {k: v for k, v in first.items() if k != "lastActivity"}
    assert asked < 12  # however many nights there are


def test_a_group_never_counted_has_no_first_count(db, two_tenants):
    alpha, _ = two_tenants
    _collect(db, alpha, {"group": [_group(1)]}, collector="groups")
    assert state_history.first_like(db, alpha, "groups", "group", "g", lambda g: "outsideMemberCount" in g) is None


def test_a_page_opens_while_a_data_source_is_read_for_the_first_time(db, two_tenants):
    """The source finished between the two looks at what's held, and Clients answered with an error."""
    alpha, _ = two_tenants
    run = _collect(db, alpha, {"user": [("a", {"displayName": "Ann"})]})
    db.execute("UPDATE runs SET status = 'partial' WHERE id = ?", (run,))
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    assert set(snap.runs) == {"users"}
    _collect(db, alpha, {"group": [_group(1)]}, collector="groups")
    assert snap.read_in_full() is None


def test_the_library_asks_the_same_of_every_report_as_one_at_a_time(db, two_tenants):
    tenants = db.execute("SELECT * FROM tenants").fetchall()
    now, facts = datetime.now(UTC), {}
    for key in data_reports.REPORTS:
        kind = precomputed.SPECIFIC + key
        together, alone = (precomputed.Rows(db, kind, tenants, now, facts=f) for f in (facts, None))
        for t in tenants:
            assert together.fingerprint(t) == alone.fingerprint(t), key


def test_a_very_large_clients_figures_wait_for_everybody_elses(db, two_tenants):
    large, small = two_tenants
    _collect(db, large, {"user": [("u1", {"displayName": "Ann"})]})
    db.execute("UPDATE runs SET object_count = 6000 WHERE tenant_id = ?", (large,))
    precomputed.queue(db, large)
    precomputed.queue(db, small)
    order = []
    while task := tasks.claim_next(db):
        order.append(task["tenant_id"])
        db.execute("UPDATE tasks SET status = 'succeeded' WHERE id = ?", (task["id"],))
    assert order == [small, large]
