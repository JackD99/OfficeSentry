"""Precomputed cross-tenant rows: What changed and the check matrix read each tenant's stored row
(``reports/precomputed.py``), which must say exactly what the live build says, follow new data, and
never show anyone a tenant they can't open."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import (
    client_settings,
    findings,
    laptops,
    lifecycle,
    month_end,
    projects,
    retention,
    roles,
    search_index,
    seats,
    store,
    tasks,
    tenant_groups,
    upcoming,
    worker,
)
from officesentry.reports import data_reports, kept_rows, month_changes, monthly_review, precomputed, rollups
from officesentry.reports.identity_reports import Money
from officesentry.reports.registry import SOURCES
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific import counts as specific_counts
from officesentry.snapshot import TenantSnapshot
from tests import deadlinesdata as dld
from tests import devicedata as dd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collection_performance import _plan
from tests.test_collectors import USERS
from tests.test_laptops import pc
from tests.test_rollups import _backdate

NEWCOMER = {
    "id": "u9",
    "displayName": "Visitor",
    "userPrincipalName": "v#EXT#@y.com",
    "mail": "v@y.com",
    "userType": "Guest",
    "accountEnabled": True,
    "assignedLicenses": [],
    "createdDateTime": "2026-09-20T00:00:00Z",
}


@pytest.fixture
def history(db, two_tenants):
    """Alpha with a collection 40 days ago and one now (an account gone, a guest added, an accepted
    risk); Bravo collected only now."""
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    _backdate(db, alpha, 40)
    db.execute(
        "UPDATE findings SET first_seen = ?", ((datetime.now(UTC) - timedelta(days=40)).strftime("%Y-%m-%dT%H:%M:%SZ"),)
    )
    seed_tenant(db, alpha, users=[u for u in USERS if u["id"] != "u3"] + [NEWCOMER], precompute=True)
    seed_tenant(db, bravo, precompute=True)
    target = db.execute(
        "SELECT id FROM findings WHERE tenant_id = ? AND resolved_at IS NULL ORDER BY id LIMIT 1", (alpha,)
    ).fetchone()
    findings.accept(db, target["id"], "admin", "known", None)
    return alpha, bravo


def _tenants(db):
    return db.execute("SELECT * FROM tenants ORDER BY id").fetchall()


def _summaries(summaries) -> list:
    return [
        (
            s.tenant["id"],
            s.changes,
            s.new_findings,
            s.new_severe,
            s.fixed,
            s.has_baseline,
            s.areas,
            s.error,
            {k: (f.before, f.after, f.delta) for k, f in s.figures.items()},
        )
        for s in summaries
    ]


def _stored(db, kind: str) -> dict[int, dict]:
    return {
        r["tenant_id"]: json.loads(r["data"])
        for r in db.execute("SELECT tenant_id, data FROM summary_cache WHERE kind = ?", (kind,))
    }


# -- Parity -------------------------------------------------------------------------------------


@pytest.mark.parametrize("days", month_changes.PERIODS)
def test_stored_change_rows_match_the_live_build(db, history, days):
    first = month_changes.across(db, _tenants(db), days)  # builds and stores each row
    assert set(_stored(db, f"changes:{days}")) == set(history)
    stored = month_changes.across(db, _tenants(db), days)
    live = month_changes.across(db, _tenants(db), days, now=datetime.now(UTC))
    assert _summaries(first) == _summaries(stored) == _summaries(live)
    alpha = next(s for s in stored if s.tenant["id"] == history[0])
    if days < 40:  # there's something to compare
        assert alpha.has_baseline and alpha.changes and "Accounts" in alpha.areas
    else:
        assert not alpha.has_baseline
    assert month_changes.across_table(stored, days).rows == month_changes.across_table(live, days).rows


def test_stored_check_rows_match_the_live_build(db, history):
    first = rollups.check_matrix(db, _tenants(db))
    assert set(_stored(db, "checks")) == set(history)
    stored = rollups.check_matrix(db, _tenants(db))
    live = rollups.check_matrix(db, _tenants(db), now=datetime.now(UTC))
    assert first.to_table().rows == stored.to_table().rows == live.to_table().rows
    assert any(r.count("accepted") for r in stored.rows) and any(r.count("fail") for r in stored.rows)


def test_pages_read_the_stored_rows(client, db, history):
    alpha, _ = history
    make_user(db, "admin")
    login(client, "admin")
    client.get("/changes")
    client.get("/across/checks")
    db.execute(
        "UPDATE summary_cache SET data = json_set(data, '$.key', '', '$.areas', json_array('Stored area'))"
        " WHERE kind = 'changes:30' AND tenant_id = ?",
        (alpha,),
    )
    some_check = next(iter(_stored(db, "checks")[alpha]["cells"]))
    db.execute(
        "UPDATE summary_cache SET data = json_set(data, ?, json_array('fail', 'Stored summary', 'high', 7))"
        " WHERE kind = 'checks' AND tenant_id = ?",
        (f"$.cells.{some_check}", alpha),
    )
    assert "Stored area" in client.get("/changes").get_data(as_text=True)
    assert "Stored area" in client.get("/changes.csv").get_data(as_text=True)
    assert "Stored summary" in client.get("/across/checks").get_data(as_text=True)
    assert "Fail (high, 7)" in client.get("/across/checks.csv").get_data(as_text=True)


# -- Following the data -------------------------------------------------------------------------


def _change_count(db, tenant_id: int, days: int = 30) -> int:
    return next(s.changes for s in month_changes.across(db, _tenants(db), days) if s.tenant["id"] == tenant_id)


def test_rows_follow_new_collections_accepted_risks_and_findings(db, history):
    alpha, bravo = history
    month_changes.across(db, _tenants(db), 30)
    before = _change_count(db, alpha)
    seed_tenant(db, alpha, users=USERS + [NEWCOMER])  # u3 is back
    live = month_changes.across(db, _tenants(db), 30, now=datetime.now(UTC))
    assert _change_count(db, alpha) == next(s.changes for s in live if s.tenant["id"] == alpha) != before

    def cell(key):
        row = next(r for r in rollups.check_matrix(db, _tenants(db)).rows if r.tenant["id"] == bravo)
        return row.cells[key]

    open_ = db.execute(
        "SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL ORDER BY id LIMIT 1", (bravo,)
    ).fetchone()
    others = db.execute(
        "SELECT COUNT(*) FROM findings WHERE tenant_id = ? AND resolved_at IS NULL AND rule_key = ?",
        (bravo, open_["rule_key"]),
    ).fetchone()[0]
    assert cell(open_["rule_key"]).status == "fail"
    for f in db.execute(
        "SELECT id FROM findings WHERE tenant_id = ? AND rule_key = ? AND resolved_at IS NULL",
        (bravo, open_["rule_key"]),
    ).fetchall():
        findings.accept(db, f["id"], "admin", "known", None)
    assert cell(open_["rule_key"]).status == "accepted", others
    findings.unaccept(db, open_["id"])
    assert cell(open_["rule_key"]).status == "fail"
    # An acceptance that runs out counts as of now, without anything else changing.
    past = (datetime.now(UTC) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(
        "UPDATE findings SET accepted_until = ? WHERE tenant_id = ? AND rule_key = ?", (past, bravo, open_["rule_key"])
    )
    assert cell(open_["rule_key"]).status == "fail"


def test_a_row_built_yesterday_isnt_used_today(db, history):
    alpha, _ = history
    month_changes.across(db, _tenants(db), 30)
    yesterday = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    row = db.execute(
        "SELECT fingerprint FROM summary_cache WHERE tenant_id = ? AND kind = 'changes:30'", (alpha,)
    ).fetchone()
    parts = json.loads(row["fingerprint"])
    parts[1] = yesterday
    db.execute(
        "UPDATE summary_cache SET fingerprint = ?, data = json_set(data, '$.changes', 4242)"
        " WHERE tenant_id = ? AND kind = 'changes:30'",
        (json.dumps(parts), alpha),
    )
    assert _change_count(db, alpha) != 4242


def test_apple_dates_follow_the_next_collection(db, two_tenants):
    """A renewed certificate leaves Coming up with the next collection, and a client whose Apple dates couldn't
    be read is still named when its row comes from the store."""

    def apple():
        up = upcoming.collect(db, _tenants(db))
        return [i.title for i in up.items if i.type == upcoming.APPLE], [t["id"] for t, _ in up.without]

    alpha, bravo = two_tenants
    seed_tenant(db, alpha, deadlines_kw={"push": dld.push(20), "apps": [], "enrolment": []})
    failed = {dld.ENROLMENT_URL: (500, {"error": {"code": "InternalServerError", "message": "x"}})}
    seed_tenant(db, bravo, deadlines_kw={"push": {}, "apps": [], "status": failed})
    precomputed.warm(db, _tenants(db))
    assert {t: row["apple"] for t, row in _stored(db, "upcoming").items()} == {
        alpha: ["read"],
        bravo: ["failed", "read"],
    }
    assert apple() == (["Apple push certificate"], [bravo])
    seed_tenant(db, alpha, deadlines_kw={"push": dld.push(300), "apps": [], "enrolment": []})
    assert apple() == ([], [bravo])


def test_a_new_laptop_price_or_age_is_used_at_once(db, two_tenants, monkeypatch):
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [pc("md1", "TWO-YEARS", enrolled=700)])
    seed_tenant(db, two_tenants[0])

    def figures():
        return _rollup_rows(rollups.data_rollup(db, _tenants(db), "laptop-replacement"))

    before = figures()
    for key, value in ((laptops.PRICE_KEY, "850"), (laptops.YEARS_KEY, "2")):
        db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (key, value))
        after = figures()
        assert after != before, key
        before = after


def test_one_clients_own_margin_rebuilds_only_its_rows(db, history):
    alpha, bravo = history
    for tenant in _tenants(db):
        precomputed.refresh(db, tenant)
    kinds = {r[0] for r in db.execute("SELECT kind FROM summary_cache WHERE kind NOT IN ('search', 'peers', 'places')")}
    assert kinds >= {"changes:30", "changes-detail:30", "projects", "upcoming", "rollup:licences"}
    db.execute("UPDATE tenants SET price_margin = 40 WHERE id = ?", (alpha,))
    counted = specific_counts._Stored(db, _tenants(db))
    for kind in kinds:
        if kind.startswith(precomputed.SPECIFIC):
            rows = counted.rows(kind.removeprefix(precomputed.SPECIFIC))
            current = {t["id"]: rows.get(t, counted.stamp(rows, t)) is not None for t in _tenants(db)}
            assert current == {alpha: False, bravo: True}, kind
            continue
        rows = precomputed.Rows(db, kind, _tenants(db), datetime.now(UTC))
        days = int(kind.rpartition(":")[2]) if kind.startswith("changes") else None
        since = datetime.now(UTC) - timedelta(days=days) if days else None
        current = {t["id"]: rows.get(t, rows.fingerprint(t, since)) is not None for t in _tenants(db)}
        assert current == {alpha: False, bravo: True}, kind


def test_one_clients_shorter_history_rebuilds_what_was_worked_out_from_it(cfg, db, history):
    """Its own retention periods (client_settings) remove the data its What changed compares with."""
    alpha, _ = history
    db.execute("UPDATE state_runs SET finished_at = (SELECT finished_at FROM runs WHERE id = run_id)")  # _backdate

    def shorten(**periods):
        for key, value in periods.items():
            client_settings.save(db, alpha, f"retention.{key}", retention.stored_value(key, value), "admin")
        db.execute("DELETE FROM tasks")
        worker._daily(db, cfg)
        queued = db.execute("SELECT payload FROM tasks WHERE kind = 'precompute' AND tenant_id = ?", (alpha,))
        assert json.loads(queued.fetchone()["payload"])["rebuild"], periods
        precomputed.refresh(db, store.get_tenant(db, alpha), rebuild=True)
        return next(s for s in month_changes.across(db, _tenants(db), 30) if s.tenant["id"] == alpha)

    before = _change_count(db, alpha)
    after = shorten(keep_daily=1, keep_monthly=0)  # the recorded states still say how it was
    assert after.has_baseline and after.changes == before > 0
    after = shorten(state_months=1)
    assert not after.has_baseline and after.areas == ["Admin activity"]  # which compares with nothing


def test_the_start_of_the_period_is_part_of_the_row(db, two_tenants):
    """A collection moving out past the start of the period changes what the period starts from,
    though the tenant's latest run is the same."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _backdate(db, alpha, 25)
    first = [r["id"] for r in db.execute("SELECT id FROM runs WHERE tenant_id = ?", (alpha,))]
    seed_tenant(db, alpha, users=[u for u in USERS if u["id"] != "u3"])
    assert not month_changes.across(db, _tenants(db), 30)[0].has_baseline  # stored: nothing 30 days old
    old = (datetime.now(UTC) - timedelta(days=35)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(f"UPDATE runs SET finished_at = ? WHERE id IN ({','.join('?' * len(first))})", (old, *first))
    stored = month_changes.across(db, _tenants(db), 30)
    assert _summaries(stored) == _summaries(month_changes.across(db, _tenants(db), 30, now=datetime.now(UTC)))
    assert stored[0].has_baseline and stored[0].changes


def test_rebuild_ignores_rows_that_look_current(db, history):
    alpha, _ = history
    precomputed.refresh(db, store.get_tenant(db, alpha))
    db.execute(
        "UPDATE summary_cache SET data = json_set(data, '$.changes', 4242) WHERE tenant_id = ?"
        " AND kind LIKE 'changes:%'",
        (alpha,),
    )
    precomputed.refresh(db, store.get_tenant(db, alpha))
    assert _stored(db, "changes:30")[alpha]["changes"] == 4242  # still matches: left alone
    precomputed.refresh(db, store.get_tenant(db, alpha), rebuild=True)
    assert _stored(db, "changes:30")[alpha]["changes"] != 4242


# -- Worker ----------------------------------------------------------------------------------------


def test_a_tenants_collection_queues_its_rows(cfg, db, history):
    alpha, bravo = history
    queued = db.execute("SELECT key, priority FROM tasks WHERE kind = 'precompute' AND status = 'queued'").fetchall()
    assert {r["key"] for r in queued} == {f"precompute:{alpha}", f"precompute:{bravo}"}  # once each
    assert all(r["priority"] < tasks.PRIORITY_BACKGROUND for r in queued)
    tasks.drain(None, db, None, cfg)
    for kind in ("changes:7", "changes:30", "changes:90", "checks"):
        assert set(_stored(db, kind)) == {alpha, bravo}, kind


def test_the_daily_pass_queues_every_tenant_and_rebuilds_after_pruning(cfg, db, history, monkeypatch):
    alpha, bravo = history
    archived = store.create_tenant(db, "Gone Ltd", "gone.onmicrosoft.com", None)
    lifecycle.archive(db, store.get_tenant(db, archived), "admin")
    db.execute("DELETE FROM tasks")
    monkeypatch.setattr(worker, "prune", lambda conn, cfg: 0)
    worker._daily(db, cfg)
    rows = db.execute("SELECT tenant_id, payload FROM tasks WHERE kind = 'precompute'").fetchall()
    assert {r["tenant_id"] for r in rows} == {alpha, bravo}
    # The home pages are ready before those tasks start.
    for kind in ("checks", "evidence", "review", "projects", "grade", "upcoming", "microsoft", "search"):
        assert set(_stored(db, kind)) == {alpha, bravo}, kind
    assert not _stored(db, "changes:30")
    assert all(not json.loads(r["payload"]).get("rebuild") for r in rows)
    monkeypatch.setattr(worker, "prune", lambda conn, cfg: 3)
    worker._daily(db, cfg)  # the queued tasks are reused, now rebuilding
    rows = db.execute("SELECT payload FROM tasks WHERE kind = 'precompute'").fetchall()
    assert len(rows) == 2 and all(json.loads(r["payload"])["rebuild"] for r in rows)


def test_a_rebuild_asked_for_while_the_tenants_refresh_runs_isnt_lost(cfg, db, history):
    """The daily pass asks for every row again after retention pruned something. A tenant whose refresh a task
    thread is running at that moment read its payload when it started, so the rebuild is queued behind it."""
    alpha, bravo = history
    running = tasks.claim_next(db)
    assert running["kind"] == "precompute"
    precomputed.queue_all(db, rebuild=True)
    queued = db.execute(
        "SELECT tenant_id, key, payload FROM tasks WHERE kind = 'precompute' AND status = 'queued'"
    ).fetchall()
    assert {r["tenant_id"] for r in queued} == {alpha, bravo}
    assert all(json.loads(r["payload"])["rebuild"] for r in queued)
    assert sum(r["key"].endswith(":again") for r in queued) == 1  # behind the running one; the other was waiting
    precomputed.queue_all(db, rebuild=True)  # asked twice: still one each
    assert db.execute("SELECT COUNT(*) FROM tasks WHERE kind = 'precompute' AND status = 'queued'").fetchone()[0] == 2
    tasks.finish(db, running["id"], "succeeded")
    assert tasks.drain(None, db, None, cfg) == 2
    for kind in ("changes:7", "changes:30", "changes:90", "checks"):
        assert set(_stored(db, kind)) == {alpha, bravo}, kind


def test_new_lookups_use_an_index(db, two_tenants):
    db.execute("ANALYZE")
    for sql, args in [
        (
            "SELECT finished_at, id FROM runs WHERE tenant_id = ? AND finished_at IS NOT NULL AND finished_at <= ?"
            " ORDER BY finished_at DESC, id DESC LIMIT 1",
            (1, "2026-01-01T00:00:00Z"),
        ),
        ("SELECT COUNT(*) FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (1,)),
        (
            "SELECT tenant_id, fingerprint, data FROM summary_cache WHERE kind = ? AND tenant_id IN (?, ?)",
            ("checks", 1, 2),
        ),
    ]:
        plan = _plan(db, sql, *args)
        assert "SCAN runs" not in plan and "SCAN findings" not in plan and "SCAN summary_cache" not in plan, sql


def test_deleting_a_tenant_deletes_its_rows(db, history):
    alpha, _ = history
    month_changes.across(db, _tenants(db), 30)
    lifecycle.delete_tenant(db, store.get_tenant(db, alpha), "admin")
    assert alpha not in _stored(db, "changes:30")


# -- Who sees what -----------------------------------------------------------------------------------


def test_stored_rows_only_reach_people_who_see_the_tenant(client, db, history):
    alpha, bravo = history
    make_user(db, "admin")
    login(client, "admin")
    for path in ("/changes", "/across/checks"):  # stores both tenants' rows
        page = client.get(path).get_data(as_text=True)
        assert "Alpha Ltd" in page and "Bravo Inc" in page
    client.post("/logout")

    make_user(db, "ann", role="analyst", tenants=[alpha])  # granted one tenant
    gold = tenant_groups.create(db, {"name": "Gold", "category": "", "description": ""}, "test")
    tenant_groups.set_members(db, gold, [bravo])
    ben = make_user(db, "ben", role="analyst")  # granted a group
    tenant_groups.set_user_groups(db, ben, [gold])
    for user, sees, hidden in (("ann", "Alpha Ltd", "Bravo Inc"), ("ben", "Bravo Inc", "Alpha Ltd")):
        login(client, user)
        for path in ("/changes", "/changes.csv", "/changes?days=7", "/across/checks", "/across/checks.csv"):
            page = client.get(path).get_data(as_text=True)
            assert sees in page and hidden not in page, (user, path)
        client.post("/logout")

    login(client, "admin")
    client.get(f"/?group={gold}")  # the group picker narrows the stored rows too
    for path in ("/changes", "/across/checks"):
        page = client.get(path).get_data(as_text=True)
        assert "Bravo Inc" in page and "Alpha Ltd" not in page, path


# -- The other kinds: evidence, report rollups, the month-end queue, projects ---------------------------


def _rollup_rows(rollup) -> list:
    return [(r.tenant["id"], r.note, r.values, r.tones, r.links, r.attention) for r in rollup.rows]


def test_stored_evidence_rows_match_the_live_build(db, history):
    first = rollups.evidence_rollup(db, _tenants(db))  # builds and stores each row
    assert set(_stored(db, "evidence")) == set(history)
    stored = rollups.evidence_rollup(db, _tenants(db))
    live = rollups.evidence_rollup(db, _tenants(db), now=datetime.now(UTC))
    assert _rollup_rows(first) == _rollup_rows(stored) == _rollup_rows(live)
    assert first.to_table().rows == live.to_table().rows
    assert any(r.values.get("in_place") for r in stored.rows) and any(r.tones for r in stored.rows)


def test_stored_report_rollups_match_the_live_build(db, history):
    tenants = _tenants(db)
    whole = {
        "opens": lambda _tenant_id: data_reports.everything
    }  # only what somebody who opens all of it sees is stored
    for key in data_reports.REPORTS:
        first = rollups.data_rollup(db, tenants, key, **whole)
        assert set(_stored(db, f"rollup:{key}")) == set(history), key
        stored = rollups.data_rollup(db, tenants, key, **whole)
        live = rollups.data_rollup(db, tenants, key, now=datetime.now(UTC), **whole)
        assert _rollup_rows(first) == _rollup_rows(stored) == _rollup_rows(live), key
        assert [c.label for c in stored.columns] == [c.label for c in live.columns], key
        assert stored.to_table().rows == live.to_table().rows, key
    # Money comes back as money, with its currency; other headline values as they were.
    back = rollups._decode(rollups._encode(Money(12.5, "EUR")))
    assert isinstance(back, Money) and back == 12.5 and back.currency == "EUR"
    assert [rollups._decode(rollups._encode(v)) for v in (3, "4 of 9", None, 0.5)] == [3, "4 of 9", None, 0.5]


def test_stored_review_facts_and_projects_match_the_live_build(db, history):
    tenants = _tenants(db)
    first = month_end.review_facts(db, tenants)
    assert set(_stored(db, "review")) == set(history)
    stored = month_end.review_facts(db, tenants)
    live = month_end.review_facts(db, tenants, now=datetime.now(UTC))
    assert first == stored == live
    assert stored[history[0]].verdict.label and stored[history[0]].oldest

    def rows(pipeline):
        return [
            (r.tenant["id"], r.note, [asdict(rec) for rec in r.recommendations], r.quick_fixes) for r in pipeline.rows
        ]

    first = projects.pipeline(db, tenants)
    assert set(_stored(db, "projects")) == set(history)
    assert (
        rows(first)
        == rows(projects.pipeline(db, tenants))
        == rows(projects.pipeline(db, tenants, now=datetime.now(UTC)))
    )
    assert any(r.recommendations for r in first.rows)
    # What the account manager sets on a project is part of the row.
    rec = next(rec for r in first.rows for rec in r.recommendations)
    owner = next(r.tenant["id"] for r in first.rows if r.recommendations)
    projects.set_status(db, owner, rec.project.key, "declined", "Not now", "admin")
    again = projects.pipeline(db, tenants)
    assert any(rec.status == "declined" and rec.note == "Not now" for r in again.rows for rec in r.recommendations)
    assert rows(again) == rows(projects.pipeline(db, tenants, now=datetime.now(UTC)))


def test_the_other_pages_read_the_stored_rows(client, db, history):
    alpha, _ = history
    make_user(db, "admin")
    login(client, "admin")
    client.get("/across/evidence")
    client.get("/across/mfa")
    client.get("/projects")
    some_control = next(iter(_stored(db, "evidence")[alpha]["controls"]))
    db.execute(
        "UPDATE summary_cache SET data = json_set(data, ?, 'Stored status') WHERE kind = 'evidence' AND tenant_id = ?",
        (f"$.controls.{some_control}", alpha),
    )
    db.execute(
        "UPDATE summary_cache SET data = json_set(data, '$.headlines[0][1]', 'Stored figure')"
        " WHERE kind = 'rollup:mfa' AND tenant_id = ?",
        (alpha,),
    )
    db.execute(
        "UPDATE summary_cache SET data = json_set(data, '$.projects[0].size', 'Stored size')"
        " WHERE kind = 'projects' AND tenant_id = ?",
        (alpha,),
    )
    assert "Stored status" in client.get("/across/evidence.csv").get_data(as_text=True)
    assert "Stored figure" in client.get("/across/mfa").get_data(as_text=True)
    assert "Stored figure" in client.get("/across/mfa.csv").get_data(as_text=True)
    assert "Stored size" in client.get("/projects.csv").get_data(as_text=True)


def _on_a_plan(db, *tenant_ids: int) -> str:
    """Put the clients on a monthly plan that waits for approval. Returns this month's period."""
    values = {
        "name": "Monthly",
        "reports": ["review"],
        "include_xlsx": 1,
        "day_of_month": 1,
        "hour": 8,
        "timezone": "UTC",
        "subject": "{client} report",
        "message": "",
        "mode": "approval",
        "delivery": "portal",
        "bcc_team": 0,
    }
    plan = month_end.get_plan(db, month_end.save_plan(db, values, "admin"))
    month_end.apply_plan(db, plan, list(tenant_ids), "admin", "UTC")
    return month_end.current_period("UTC")


def test_the_month_end_queue_reads_the_stored_rows(client, db, history):
    alpha, bravo = history
    make_user(db, "admin")
    login(client, "admin")
    period = _on_a_plan(db, alpha, bravo)
    queue = {r.tenant["id"]: r for r in month_end.queue(db, _tenants(db), period)}
    live = {r.tenant["id"]: r for r in month_end.queue(db, _tenants(db), period, now=datetime.now(UTC))}
    assert {t: (r.verdict, r.flags, r.new_severe) for t, r in queue.items()} == {
        t: (r.verdict, r.flags, r.new_severe) for t, r in live.items()
    }
    assert set(_stored(db, "review")) == {alpha, bravo}
    db.execute(
        "UPDATE summary_cache SET data = json_set(data, '$.verdict[1]', 'Stored verdict') WHERE kind = 'review'"
        " AND tenant_id = ?",
        (alpha,),
    )
    assert "Stored verdict" in client.get(f"/reporting/{period}").get_data(as_text=True)
    # The review screen builds the report itself and never shows a stored verdict.
    assert "Stored verdict" not in client.get(f"/reporting/{period}/{alpha}").get_data(as_text=True)


def test_refresh_builds_every_kind_and_the_search_index(db, history):
    alpha, _ = history
    db.execute("DELETE FROM summary_cache")
    precomputed.refresh(db, store.get_tenant(db, alpha))
    kinds = {r["kind"] for r in db.execute("SELECT kind FROM summary_cache WHERE tenant_id = ?", (alpha,))}
    expected = {"changes:7", "changes:30", "changes:90", "checks", "evidence", "review", "projects", "grade", "search"}
    expected |= {f"rollup:{key}" for key in data_reports.REPORTS}
    this = seats.month_of(datetime.now(UTC))
    expected |= {"about", "about:marks", "baseline", "lines", "upcoming", "microsoft", "places", "renewals"}
    expected |= {f"seats:{this}", f"seats:{seats.shift(this, -1)}"}
    expected |= {f"changes-detail:{days}" for days in month_changes.PERIODS}
    asked = {e.report for e in ENTRIES.values() if kept_rows.keeps(e.report)}
    off = {
        k for k in asked if k in SOURCES and SOURCES[k].shown and not SOURCES[k].shown(db, store.get_tenant(db, alpha))
    }
    # Neither domain lookups nor the audit log add-on is switched on here.
    assert off == {"domain-companies", "site-admin-log", "exchange-admin-log"}
    asked -= off
    expected |= {f"{precomputed.SPECIFIC}{key}" for key in asked}
    assert kinds == expected
    assert db.execute("SELECT COUNT(*) FROM search_index WHERE tenant_id = ?", (alpha,)).fetchone()[0] > 0
    assert alpha in search_index.current(db, _tenants(db))


# -- Speed with a long history -------------------------------------------------------------------


def test_an_older_snapshot_goes_back_to_the_last_run_it_can_read(db, two_tenants):
    """The latest run by the date when it can be read, else that collector's last one that can."""
    alpha, bravo = two_tenants

    def run(tenant, collector, day, objects, *, status="succeeded", held=False):
        when = f"2026-09-{day:02}T02:00:00Z"
        rid = db.execute(
            "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at, object_count)"
            " VALUES (?, ?, ?, 'schedule', ?, ?, ?)",
            (tenant, collector, status, when, when, objects),
        ).lastrowid
        if held:  # in the daily history, though retention removed its snapshot
            db.execute("INSERT INTO state_runs VALUES (?, ?, ?, ?, ?)", (rid, tenant, collector, when, objects))
        return rid

    kept = run(alpha, "users", 1, 5, held=True)
    run(alpha, "users", 2, 5)  # its objects are gone and the history never had them
    run(alpha, "users", 3, 0, status="failed")
    empty = run(alpha, "groups", 2, 0, status="partial")  # it stored nothing, so nothing is missing
    run(alpha, "devices", 2, 9)  # nothing of this collector can be read
    run(alpha, "groups", 9, 0)  # after the date
    run(bravo, "users", 2, 0)
    tenant = store.get_tenant(db, alpha)
    runs = TenantSnapshot(db, tenant, as_of=datetime(2026, 9, 5, tzinfo=UTC)).runs
    assert {k: r["id"] for k, r in runs.items()} == {"users": kept, "groups": empty}
    assert TenantSnapshot(db, tenant).runs["devices"]["object_count"] == 9  # the latest data needs no such look


def test_what_changed_leaves_the_rows_it_has_no_time_for_to_the_worker(client, db, history, monkeypatch):
    """After an upgrade no row is current: the page says so rather than build every client's while you wait."""
    from officesentry.web import across

    alpha, bravo = history
    make_user(db, "admin")
    login(client, "admin")
    db.execute("DELETE FROM summary_cache")
    db.execute("DELETE FROM tasks")
    live = month_changes.across(db, _tenants(db), 30, now=datetime.now(UTC))
    monkeypatch.setattr(across, "CHANGES_WAIT", 0)
    page = client.get("/changes").get_data(as_text=True)
    assert "2 clients still being worked out." in page and page.count("Not compared: still being worked out") == 2
    assert "Nothing to compare yet." in page
    csv = client.get("/changes.csv").get_data(as_text=True)
    assert csv.count(month_changes.PENDING) == 2
    assert "changes:30" not in {r["kind"] for r in db.execute("SELECT kind FROM summary_cache")}
    # Findings and scores are read live, so they're right already.
    late = month_changes.across(db, _tenants(db), 30, wait=0)
    assert [(s.new_findings, s.fixed, s.has_baseline) for s in late] == [
        (s.new_findings, s.fixed, s.has_baseline) for s in live
    ]
    queued = db.execute("SELECT tenant_id FROM tasks WHERE kind = 'precompute' ORDER BY tenant_id").fetchall()
    assert [r["tenant_id"] for r in queued] == [alpha, bravo]  # once each, however often the page is opened

    # With time to spare a page builds what's missing itself, but never a very large client's.
    db.execute("UPDATE runs SET object_count = 5000 WHERE tenant_id = ? AND collector = 'users'", (alpha,))
    waited = month_changes.across(db, _tenants(db), 30, wait=60)
    assert {s.tenant["id"] for s in waited if s.pending} == {alpha}

    for tenant in _tenants(db):
        precomputed.refresh(db, tenant)
    page = client.get("/changes").get_data(as_text=True)
    assert "still being worked out" not in page and "Not ready yet" not in page
    # Bravo is too new to compare, so only Alpha counts as changed: never "2 of 1 compared clients".
    assert "1 compared client changed. Across every client, " in " ".join(page.split())
    assert _summaries(month_changes.across(db, _tenants(db), 30, wait=0)) == _summaries(live)


@pytest.mark.parametrize("layout", ["compare", "previous"])
def test_the_clients_page_leaves_the_rows_it_has_no_time_for_to_the_worker(client, db, history, monkeypatch, layout):
    """The same for the Dashboard and for the reports picked on it: a client not ready is never counted as nothing."""

    alpha, bravo = history
    make_user(db, "admin")
    login(client, "admin")
    client.set_cookie("officesentry_design", layout)
    for tenant in _tenants(db):
        precomputed.refresh(db, tenant)
    pages = ["/", "/across/evidence", "/across/mfa"]
    ready = {page: client.get(page).text for page in pages}
    csv = client.get("/across/mfa.csv").text

    def outdate(*tenants) -> None:
        for tenant_id in tenants:
            db.execute("DELETE FROM summary_cache WHERE tenant_id = ?", (tenant_id,))
            db.execute("DELETE FROM rollup_cache WHERE tenant_id = ?", (tenant_id,))

    outdate(bravo)
    db.execute("DELETE FROM tasks")
    monkeypatch.setattr(precomputed, "ROWS_WAIT", 0)
    for page in pages:
        text = client.get(page).text
        assert "1 client still being worked out." in text and "Not ready yet" in text, page
        assert "still being worked out" not in ready[page] and "Not ready yet" not in ready[page], page
        assert "without data" not in text  # it has data: only the page's own row of it is missing
    assert ">All clients</th>" in ready["/"] and "total-row" not in client.get("/").text  # nothing is added up from one
    queued = db.execute("SELECT tenant_id FROM tasks WHERE kind = 'precompute'").fetchall()
    assert [r["tenant_id"] for r in queued] == [bravo]  # once, however many pages asked

    # Nothing ready at all: every page still opens, and the figures left out were not stored as if they were known.
    outdate(alpha, bravo)
    for page in pages:
        assert "2 clients still being worked out." in client.get(page).text, page
    assert not db.execute("SELECT 1 FROM rollup_cache").fetchone()
    assert not db.execute("SELECT 1 FROM summary_cache WHERE kind IN ('evidence', 'rollup:mfa')").fetchone()

    # A download is a record to keep, so it waits for every client.
    assert client.get("/across/mfa.csv").text == csv

    for tenant in _tenants(db):
        precomputed.refresh(db, tenant)
    for page in pages:
        assert "still being worked out" not in client.get(page).text, page


@pytest.mark.parametrize("layout", ["compare", "previous"])
def test_the_findings_total_says_how_many_clients_it_counts(client, db, history, monkeypatch, layout):
    """Someone kept out of Alpha's findings has a total of Bravo's alone, and the line under the table says so."""

    alpha, bravo = history
    make_user(db, "sam", role="analyst", all_tenants=True)
    login(client, "sam")
    client.set_cookie("officesentry_design", layout)
    assert "whose findings you can open" not in client.get("/").text
    sam = db.execute("SELECT * FROM users WHERE username = 'sam'").fetchone()
    roles.set_overrides(db, "admin", sam, [roles.Override("reports.security", alpha, False)])
    login(client, "sam")  # a change to what someone may open signs them out
    assert "Findings are added up for the 1 client whose findings you can open." in client.get("/").text
    # Alpha is ready and Bravo isn't: none of the ready clients is in the total.
    db.execute("DELETE FROM rollup_cache WHERE tenant_id = ?", (bravo,))
    monkeypatch.setattr(precomputed, "ROWS_WAIT", 0)
    assert "Findings are added up for the 0 clients whose findings you can open." in client.get("/").text


def test_the_dashboards_totals_leave_out_the_clients_not_ready(db, history):
    now = datetime.now(UTC)
    third = store.create_tenant(db, "Charlie Ltd", "charlie.onmicrosoft.com", _tenants(db)[0]["connection_id"])
    db.execute("UPDATE tenants SET consented_at = '2026-01-01T00:00:00Z' WHERE id = ?", (third,))
    seed_tenant(db, third)
    tenants = _tenants(db)
    built = {t["id"]: monthly_review.rollup_row(db, t, cached=True) for t in tenants}
    part = rollups.review_rollup(db, tenants, now, built=built | {third: None})
    assert (part.pending, part.without_data) == (1, 1)
    waiting = next(r for r in part.rows if r.tenant["id"] == third)
    assert waiting.pending and waiting.note == rollups.PENDING and not waiting.values
    ready = rollups.review_rollup(db, [t for t in tenants if t["id"] != third], now, built=built)
    assert part.total_row().values == ready.total_row().values
    assert part.total_row().values != rollups.review_rollup(db, tenants, now, built=built).total_row().values


OVER_EVERY_CLIENT = {
    "/clients": ("review", "projects", "upcoming"),
    "/across/checks": ("checks",),
    "/projects": ("projects",),
    "/reporting/{period}": ("review",),
}


@pytest.mark.parametrize("page", OVER_EVERY_CLIENT)
def test_a_page_over_every_client_leaves_the_rows_it_has_no_time_for_to_the_worker(
    client, db, history, monkeypatch, page
):
    """The same for Renewals and costs, Checks, Projects and Reviews."""

    alpha, bravo = history
    period = _on_a_plan(db, alpha, bravo)
    make_user(db, "admin")
    login(client, "admin")
    for tenant in _tenants(db):
        precomputed.refresh(db, tenant)
    monkeypatch.setattr(precomputed, "ROWS_WAIT", 0)
    path = page.format(period=period)
    ready = client.get(path).text
    assert "still being worked out" not in ready.lower() and "Not ready yet" not in ready

    db.execute("DELETE FROM tasks")
    db.execute("DELETE FROM summary_cache WHERE tenant_id = ?", (bravo,))
    late = client.get(path).text
    assert f"1 {'review' if 'reporting' in page else 'client'} still being worked out." in late
    assert "Alpha Ltd" in late
    if page == "/across/checks":  # which lists problems, and the clients in its squares
        late = client.get(f"{path}?view=squares").text
    if page != "/projects":  # which lists projects, not clients
        assert "Bravo Inc" in late and "Not ready yet" in late
    queued = db.execute("SELECT tenant_id FROM tasks WHERE kind = 'precompute'").fetchall()
    assert [r["tenant_id"] for r in queued] == [bravo]
    kinds = ",".join("?" * len(OVER_EVERY_CLIENT[page]))
    missing = f"SELECT kind FROM summary_cache WHERE tenant_id = ? AND kind IN ({kinds})"
    assert not db.execute(missing, (bravo, *OVER_EVERY_CLIENT[page])).fetchall()

    db.execute("DELETE FROM summary_cache")  # nothing ready at all: the page still opens
    assert f"2 {'reviews' if 'reporting' in page else 'clients'} still being worked out." in client.get(path).text

    monkeypatch.setattr(
        precomputed, "ROWS_WAIT", 60
    )  # with time to spare it builds what's missing, all of each client's
    text = client.get(path).text
    assert "still being worked out" not in text.lower() and "Not ready yet" not in text
    assert len(db.execute(missing, (bravo, *OVER_EVERY_CLIENT[page])).fetchall()) == len(OVER_EVERY_CLIENT[page])


def test_a_review_not_worked_out_yet_is_never_ready_to_approve(client, db, history, monkeypatch, nothing_unpicked):
    """Nobody should approve a month before the page can say what needs their eyes."""

    alpha, bravo = history
    period = _on_a_plan(db, alpha, bravo)
    make_user(db, "admin")
    login(client, "admin")
    monkeypatch.setattr(precomputed, "ROWS_WAIT", 0)
    rows = {r.tenant["id"]: r for r in month_end.queue(db, _tenants(db), period, wait=60)}
    assert not any(r.pending for r in rows.values())
    db.execute("DELETE FROM summary_cache WHERE tenant_id = ?", (bravo,))
    late = {r.tenant["id"]: r for r in month_end.queue(db, _tenants(db), period, wait=0)}
    assert late[bravo].pending and not late[bravo].ready and late[bravo].state == rows[bravo].state == "draft"
    assert late[alpha].verdict == rows[alpha].verdict and late[alpha].flags == rows[alpha].flags
    page = client.get(f"/reporting/{period}").text
    ticks = re.findall(r'name="tenants" value="(\d+)"', page)
    assert str(bravo) not in ticks and str(alpha) in ticks
    assert "2 of 2 reviews still need a look." in page  # its state is known, so it's counted there


def test_downloads_of_checks_and_projects_wait_for_every_client(client, db, history, monkeypatch):

    make_user(db, "admin")
    login(client, "admin")
    monkeypatch.setattr(precomputed, "ROWS_WAIT", 0)
    for path in ("/across/checks.csv", "/projects.csv"):
        whole = client.get(path).text
        db.execute("DELETE FROM summary_cache")
        assert client.get(path).text == whole and precomputed.PENDING not in whole


def test_an_allowance_stops_building_once_its_time_has_gone(monkeypatch):
    clock = iter([0, 2, 10, 12])
    monkeypatch.setattr(precomputed, "monotonic", lambda: next(clock))
    allowance = precomputed.Allowance(3)
    assert [allowance.build({"id": i}, lambda i=i: {"row": i}) for i in range(4)] == [
        {"row": 0},
        {"row": 1},
        None,
        None,
    ]
    assert allowance.late == [2, 3]  # the time between them (2 to 10) wasn't spent building


def _shown(tc) -> tuple:
    """What the page, PDF and spreadsheet show of a change report."""
    rows = [
        (r.key, r.title, r.note, [(s.title, s.columns[0], [(c.kind, c.subject, c.detail) for c in s.changes])])
        for r in tc.reports
        for s in r.sections or [month_changes.SectionChanges("", [""])]
    ]
    return rows, tc.key_changes, tc.figures, [dict(f) for f in tc.new_findings], tc.notes, tc.baseline, tc.total


@pytest.mark.parametrize("days", month_changes.PERIODS)
def test_a_clients_change_page_reads_the_changes_the_worker_stored(db, history, days, monkeypatch):
    tenant = store.get_tenant(db, history[0])
    live = month_changes.build(db, tenant, days)
    precomputed.refresh(db, tenant)
    compared = []
    monkeypatch.setattr(month_changes, "compare_report", lambda *a: compared.append(a))
    stored = month_changes.report_for(db, tenant, days)
    assert not compared and _shown(stored) == _shown(live)
    if days < 40:
        assert stored.report_changes
    assert month_changes.to_tables(stored)[4].rows == month_changes.to_tables(live)[4].rows


def test_a_clients_change_page_follows_new_data(db, history):
    alpha, _ = history
    tenant = store.get_tenant(db, alpha)
    before = month_changes.report_for(db, tenant, 30)  # built and stored
    seed_tenant(db, alpha)
    after = month_changes.report_for(db, store.get_tenant(db, alpha), 30)
    live = month_changes.build(db, store.get_tenant(db, alpha), 30)
    assert _shown(after) == _shown(live) and after.report_changes != before.report_changes


def test_the_daily_pass_is_done_even_if_the_database_is_busy_at_the_end(db, cfg, monkeypatch):
    """The statistics are only a help to the next queries: failing to update them mustn't undo the rest."""

    class Busy:
        def __init__(self, conn):
            self.conn = conn

        def __getattr__(self, name):
            return getattr(self.conn, name)

        def execute(self, sql, *args):
            if sql == "PRAGMA optimize":
                raise sqlite3.OperationalError("database is locked")
            return self.conn.execute(sql, *args)

    monkeypatch.setattr(
        worker.retention, "apply", lambda conn, cfg: {"snapshots": 1, "signin_days": 1, "state_months": 1}
    )
    assert worker.prune(Busy(db), cfg) == 3
