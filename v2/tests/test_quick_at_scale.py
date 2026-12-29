"""Work that grew with a client's history or with the number of clients, and what replaced it gives the same answers."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import findings, state_history, store, tasks
from officesentry.reports import data_reports, month_changes, over_time, precomputed
from officesentry.snapshot import TenantSnapshot
from tests.conftest import login, make_user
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


def test_a_page_reads_each_clients_findings_once(client, db, two_tenants, monkeypatch):
    make_user(db, "boss", "admin")
    login(client, "boss")
    asked = []
    real = precomputed._open_findings

    def counted(conn, tenant_id, now):
        asked.append(tenant_id)
        return real(conn, tenant_id, now)

    monkeypatch.setattr(precomputed, "_open_findings", counted)
    for path in ("/clients", f"/reporting/{datetime.now(UTC):%Y-%m}", "/today"):
        asked.clear()
        assert client.get(path).status_code == 200
        assert sorted(asked) == sorted(set(asked)), path
    asked.clear()  # and what one page read isn't kept for the next, or for the worker
    assert client.get("/clients").status_code == 200
    assert asked
    assert precomputed.Rows(db, "review", [], datetime.now(UTC)).facts is None


def test_over_time_counts_accepted_risks_by_when_they_were_accepted(db, two_tenants):
    first, second = two_tenants
    for t in two_tenants:
        _collect(db, t, {"user": [("u1", {"displayName": "Ann"})]}, days_ago=200)

    def finding(tenant_id, name, seen, resolved=None, accepted=None, until=None, severity="high"):
        db.execute(
            "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen,"
            " resolved_at, accepted_at, accepted_until) VALUES (?, 'admin_mfa', ?, ?, ?, '', ?, ?, ?, ?, ?)",
            (tenant_id, name, severity, name, seen, seen, resolved, accepted, until),
        )

    finding(first, "open", "2026-10-10T00:00:00Z")
    finding(first, "fixed", "2026-10-10T00:00:00Z", resolved="2026-12-05T00:00:00Z")
    finding(first, "low", "2026-10-10T00:00:00Z", severity="low")
    finding(first, "accepted", "2026-10-10T00:00:00Z", accepted="2026-11-10T00:00:00Z")
    finding(second, "ran out", "2026-10-10T00:00:00Z", accepted="2026-11-10T00:00:00Z", until="2026-12-10T00:00:00Z")
    ends = ["2026-11-01T00:00:00Z", "2026-12-01T00:00:00Z", "2027-01-01T00:00:00Z"]
    counted = over_time._open_severe(db, [first, second], ends)
    assert counted == {first: [3, 2, 1], second: [1, 0, 1]}


def test_what_changed_counts_the_findings_it_would_list(db, two_tenants):
    tenant_id = two_tenants[0]
    for n, (severity, seen, resolved) in enumerate(
        [
            ("critical", "2026-12-10", None),
            ("low", "2026-12-10", None),
            ("high", "2026-10-10", None),
            ("high", "2026-10-10", "2026-12-12"),
            ("high", "2026-10-10", "2026-11-12"),
        ]
    ):
        db.execute(
            "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen,"
            " resolved_at) VALUES (?, 'admin_mfa', ?, ?, '', '', ?, ?, ?)",
            (tenant_id, str(n), severity, seen, seen, resolved),
        )
    since = "2026-12-01T00:00:00Z"
    assert month_changes._count_new(db, tenant_id, since) == (2, 1)
    assert len(month_changes._new_findings(db, tenant_id, since)) == 2
    assert findings.count_resolved(db, tenant_id, since) == len(findings.resolved_since(db, tenant_id, since)) == 1


@pytest.mark.parametrize("path", ["/", "/clients", "/across/mfa"])
def test_a_page_leaves_a_very_large_client_to_the_worker(client, db, two_tenants, path):
    large, small = two_tenants
    for t in two_tenants:
        _collect(db, t, {"user": [("u1", {"displayName": "Ann"})]})
    db.execute("UPDATE runs SET object_count = 6000 WHERE tenant_id = ?", (large,))
    make_user(db, "boss", "admin")
    login(client, "boss")
    db.execute("DELETE FROM tasks")
    assert client.get(path, follow_redirects=True).status_code == 200
    asked = {r["tenant_id"] for r in db.execute("SELECT tenant_id FROM tasks WHERE kind = ?", (precomputed.KIND,))}
    assert large in asked
    built = {r[0] for r in db.execute("SELECT tenant_id FROM rollup_cache UNION SELECT tenant_id FROM summary_cache")}
    assert small in built and large not in built


def test_a_page_doesnt_ask_for_figures_while_the_client_is_being_read(db, two_tenants):
    """Every data source that finishes puts them out of date, so pages had them worked out again and again through a
    client's collection. The worker asks once the last one is done."""
    alpha, beta = two_tenants
    run = store.enqueue_run(db, alpha, "users", "schedule")
    db.execute("UPDATE runs SET status = 'running' WHERE id = ?", (run,))
    precomputed.queue_missing(db, [alpha, beta])
    asked = "SELECT tenant_id FROM tasks WHERE kind = 'precompute' AND status = 'queued' ORDER BY id"
    assert [r["tenant_id"] for r in db.execute(asked)] == [beta]
    db.execute("UPDATE runs SET status = 'succeeded' WHERE id = ?", (run,))
    precomputed.queue_missing(db, [alpha, beta])
    assert [r["tenant_id"] for r in db.execute(asked)] == [beta, alpha]


def test_what_changed_is_worked_out_while_a_data_source_is_read_for_the_first_time(db, two_tenants, monkeypatch):
    """It finished between the two looks at the client, and the night's figures for What changed failed."""
    alpha, _ = two_tenants
    _collect(db, alpha, {"user": [("a", {"displayName": "Ann"})]})
    real = month_changes.TenantSnapshot

    def snapshot(conn, tenant, as_of=None, whole=False):
        if as_of is None and whole:
            _collect(db, alpha, {"group": [_group(1)]}, collector="groups")
        return real(conn, tenant, as_of=as_of, whole=whole)

    tenant, now = store.get_tenant(db, alpha), datetime.now(UTC)
    current = month_changes.Current(real(db, tenant))
    assert set(current.snap.runs) == {"users"}
    monkeypatch.setattr(month_changes, "TenantSnapshot", snapshot)
    notes = month_changes.build(db, tenant, 30, now, current=current).notes
    assert not any("read in full" in n for n in notes)
