"""Every row of each client's reports, as the worker keeps them (reports/kept_rows.py): the same as building them,
for whoever may open them, and never from before something that would change what they may say."""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import azure, backups, lifecycle, roles, store
from officesentry import permissions as p
from officesentry.reports import data_reports, kept_rows, precomputed, rollups, views
from officesentry.snapshot import TenantSnapshot
from officesentry.web.reports import report_capability
from tests.conftest import login, make_user
from tests.seed import seed_tenant

EVERYTHING = data_reports.everything


def _tenants(db, ids):
    return [store.get_tenant(db, t) for t in ids]


def _refresh(db, *ids):
    for tenant in _tenants(db, ids):
        precomputed.refresh(db, tenant)


@pytest.fixture
def clients(app, db, two_tenants):
    """Two clients with every source collected and their rows kept; the second has people the first doesn't."""
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo, mark="Zephyr")
    _refresh(db, alpha, bravo)
    return alpha, bravo


def _never_built(monkeypatch, *but):
    """Building a report fails the test, except for these clients."""
    real = data_reports.build

    def build(conn, tenant, key, *args, **kwargs):
        assert tenant["id"] in but, f"built {key} for {tenant['name']}"
        return real(conn, tenant, key, *args, **kwargs)

    monkeypatch.setattr(data_reports, "build", build)


def _said(value):
    """A cell with everything it carries, not only its text."""
    return type(value).__name__, value, sorted(getattr(value, "__dict__", {}).items())


def _stacked(db, tenants, key, table, kept=None):
    return rollups.all_rows(
        db, tenants, key, href=lambda t: f"/t/{t['id']}", opens=lambda _: EVERYTHING, table=table, kept=kept
    )


def test_every_table_of_every_report_is_what_building_it_gives(db, clients, monkeypatch):
    tenants, compared = _tenants(db, clients), 0
    keys = [k for k in data_reports.REPORTS if k not in kept_rows.NOT_KEPT]
    built = {}
    for key in keys:
        whole = _stacked(db, tenants, key, None)
        for slug in views.table_slugs(whole.report) or [""]:
            built[key, slug] = _stacked(db, tenants, key, slug)
    _never_built(monkeypatch)
    for (key, slug), live in built.items():
        got = _stacked(db, tenants, key, slug, kept_rows.Kept(db, key, tenants, wait=0))
        assert not got.older and not got.late, key
        assert (got.totals, got.without, got.left_out) == (live.totals, live.without, live.left_out), (key, slug)
        assert (got.report.sources, got.report.notes) == (live.report.sources, live.report.notes), (key, slug)
        for a, b in zip(got.report.sections, live.report.sections, strict=True):
            for part in (
                "title",
                "columns",
                "flags",
                "intro",
                "empty",
                "compare",
                "chart",
                "optional",
                "private",
                "about",
            ):
                assert getattr(a, part) == getattr(b, part), (key, a.title, part)
            assert [[_said(v) for v in row] for row in a.rows] == [[_said(v) for v in row] for row in b.rows], (
                key,
                a.title,
            )
            compared += len(a.rows)
    assert compared > 1000


# What a report may read besides what was collected, and where a change to it is noticed.
IN_THE_FINGERPRINT = {
    "runs",
    "objects",
    "metrics",
    "day_pictures",
    "day_reads",
    "state_runs",  # the daily history, which moves when a collection ends
    "secure_score_days",
    "event_cursors",
    "event_tenants",
    "app_connections",
    "sku_prices",
    "expected_changes",
}
# kept_rows.choices, the last three by way of client_settings.given
CHOSEN = {
    "azure_access",
    "allowed_ai_tools",
    "client_settings",
    "group_settings",
    "tenant_groups",
    "tenant_group_members",
}


def test_whatever_a_report_reads_is_checked_before_its_kept_rows_are_used(db, clients):
    tenant, tables, settings = store.get_tenant(db, clients[0]), {}, {}
    for key in data_reports.REPORTS:
        if key in kept_rows.NOT_KEPT:
            continue
        said: list[str] = []

        def note(action, table, *_, key=key):
            if action == sqlite3.SQLITE_READ and not table.startswith("sqlite_"):
                tables.setdefault(table, set()).add(key)
            return sqlite3.SQLITE_OK

        db.set_authorizer(note)
        db.set_trace_callback(said.append)
        snap = TenantSnapshot(db, tenant)
        try:
            data_reports.build(db, tenant, key, snap=snap, opens=EVERYTHING)
        finally:
            db.set_authorizer(None)
            db.set_trace_callback(None)
        for sql in said:
            if "FROM settings" in sql:
                asked = re.findall(r"'([a-z_]+(?:\.[a-z_]+)*)'", sql.split("WHERE")[1])
                assert asked, sql
                for name in asked:
                    settings.setdefault(name, set()).add(key)
    known = IN_THE_FINGERPRINT | CHOSEN | {"settings", "tenants"}
    assert {t: keys for t, keys in tables.items() if t not in known} == {}
    known = {s for s in settings if s in kept_rows.SETTINGS or s.startswith(("retention.", "prices."))}
    assert {s: keys for s, keys in settings.items() if s not in known} == {}
    assert len(tables) > 8 and len(settings) > 5  # it saw them


def test_rows_kept_under_the_msps_old_name_are_not_shown(db, clients):
    tenant = store.get_tenant(db, clients[0])
    kept = kept_rows.Kept(db, "admin-activity", [tenant])
    assert kept.current(tenant)
    before = kept.stamps(tenant)[0]
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    assert kept_rows.Kept(db, "admin-activity", [tenant]).stamps(tenant)[0] != before


def _rows_page(client, address="/across/mfa/rows/users-without-mfa"):
    resp = client.get(address, follow_redirects=True)
    assert resp.status_code == 200, address
    return resp.get_data(as_text=True)


def _a_page_with_people(client, clients) -> str:
    """An Every row page with somebody of each client on it."""
    address = "/across/all-users/rows"
    page = _rows_page(client, address)
    assert "Zephyr" in page and f"/tenants/{clients[0]}/users/" in page
    return address


def test_the_page_reads_kept_rows_and_only_the_clients_its_reader_opens(client, db, clients, monkeypatch):
    alpha, bravo = clients
    make_user(db, "admin")
    make_user(db, "ana", role="analyst", tenants=[alpha])
    _never_built(monkeypatch)
    login(client, "admin")
    address = _a_page_with_people(client, clients)
    client.post("/logout")
    login(client, "ana")
    for extra in ("", "?rows=all", "?find=tbl-all-users:zephyr"):
        page = _rows_page(client, address + extra)
        assert f"/tenants/{alpha}/" in page and f"/tenants/{bravo}/" not in page
        assert "Zephyr" not in page


def test_somebody_who_cannot_open_all_a_report_draws_on_never_gets_kept_rows(db, clients):
    """What's kept is the report of somebody who opens everything. Checked for every report that draws on others."""
    tenants, checked = _tenants(db, clients), 0
    for key in data_reports.REPORTS:
        for other in data_reports._draws_on(key) or ():
            opens = lambda k, other=other: k != other  # noqa: E731
            made = []
            kept = kept_rows.Kept(db, key, tenants, wait=0)

            def build(made=made, key=key, opens=opens):
                made.append(1)
                return data_reports.build(db, tenants[0], key, opens=opens)

            report = kept.report(tenants[0], opens, build)
            assert made and not any(s.kept for s in report.sections), (key, other)
            checked += 1
    assert checked > 5


def test_a_role_without_a_report_cannot_open_its_kept_rows(client, db, clients):
    capability = report_capability("all-users")
    mine = [c for c in p.SEE if c != capability]
    role = roles.get(db, roles.create(db, "setup", "Fewer reports", "", p.STAFF, p.GRANTED, mine))
    roles.assign(db, make_user(db, "ana", role="analyst", tenants=clients), role)
    login(client, "ana")
    for address in ("/across/all-users/rows", "/across/all-users/rows/every-account"):
        resp = client.get(address)
        assert resp.status_code == 403 and "Zephyr" not in resp.get_data(as_text=True)


# -- Out of date ----------------------------------------------------------------------------------


def _collected_again(db, tenant_id):
    """The client's data is read again: what's kept is from before."""
    db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, 'dns', 'failed', 'schedule', ?, ?)",
        (tenant_id, *[(datetime.now(UTC) + timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")] * 2),
    )


def test_a_page_builds_what_is_out_of_date_or_says_how_old_it_is(client, db, clients, monkeypatch):
    alpha, bravo = clients
    make_user(db, "admin")
    login(client, "admin")
    _collected_again(db, alpha)
    with monkeypatch.context() as patch:
        _never_built(patch, alpha)  # there's time to build one
        page = _rows_page(client, "/across/all-users/rows")
        assert "Older rows" not in page and "still being worked out" not in page
    db.execute("DELETE FROM tasks WHERE kind = 'precompute'")
    monkeypatch.setattr(kept_rows, "WAIT", 0)
    _never_built(monkeypatch)
    db.execute("UPDATE kept_reports SET built_at = ? WHERE tenant_id = ?", (_ago(hours=20), alpha))
    page = _rows_page(client, "/across/all-users/rows")
    day = (datetime.now(UTC) - timedelta(hours=20)).strftime("%d %b %Y").lstrip("0")
    assert re.search(rf"Older rows for Alpha Ltd\.</strong> They('|&#39;)re from (<[^>]*>)?{day}", page)
    assert f"/tenants/{alpha}/users/" in page
    queued = [r["tenant_id"] for r in db.execute("SELECT tenant_id FROM tasks WHERE kind = 'precompute'")]
    assert queued == [alpha]  # the worker is asked for the latest


def _ago(**ago) -> str:
    return (datetime.now(UTC) - timedelta(**ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_rows_too_old_to_show_are_left_out_and_the_page_says_so(client, db, clients, monkeypatch):
    alpha, _ = clients
    make_user(db, "admin")
    login(client, "admin")
    _collected_again(db, alpha)
    db.execute("UPDATE kept_reports SET built_at = ? WHERE tenant_id = ?", (_ago(days=3), alpha))
    monkeypatch.setattr(kept_rows, "WAIT", 0)
    page = _rows_page(client, "/across/all-users/rows")
    assert "1 client still being worked out." in page and f"/tenants/{alpha}/users/" not in page


@pytest.mark.parametrize("change", ["hide phone numbers", "code", "azure", "retention", "allowed tool"])
def test_rows_from_before_a_setting_changed_are_never_shown(client, db, clients, monkeypatch, change):
    alpha, _ = clients
    make_user(db, "admin")
    login(client, "admin")
    if change == "hide phone numbers":
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('phone_numbers.full', 'changed')")
    elif change == "code":
        monkeypatch.setattr(precomputed, "_code_version", lambda: "another")
    elif change == "azure":
        db.execute(
            "INSERT INTO azure_access (tenant_id, on_at, off_at, created_at) VALUES (?, 'x', 'y', 'x')", (alpha,)
        )
    elif change == "retention":
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('retention.call_months', '1')")
    else:
        db.execute(
            "INSERT INTO allowed_ai_tools (tenant_id, tool, reached, allowed_by, allowed_at)"
            " VALUES (?, 'x', '[]', 'admin', 'x')",
            (alpha,),
        )
    monkeypatch.setattr(kept_rows, "WAIT", 0)
    _never_built(monkeypatch)
    page = _rows_page(client, "/across/all-users/rows")
    assert "still being worked out." in page and "Older rows" not in page
    assert f"/tenants/{alpha}/users/" not in page


def test_a_download_is_never_older_than_now(db, clients, monkeypatch):
    alpha, bravo = clients
    _collected_again(db, alpha)
    tenants = _tenants(db, clients)
    kept = kept_rows.Kept(db, "all-users", tenants)  # no ``wait``, as a download asks
    _never_built(monkeypatch, alpha)
    got = _stacked(db, tenants, "all-users", None, kept)
    assert (
        not got.older and not got.late and {row[0] for row in got.report.sections[0].rows} == {"Alpha Ltd", "Bravo Inc"}
    )


# -- What goes with it ----------------------------------------------------------------------------


def _held(db, tenant_id) -> tuple[int, int]:
    return tuple(
        db.execute(f"SELECT COUNT(*) FROM {table} WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]
        for table in ("kept_reports", "kept_tables")
    )


def test_a_removed_client_takes_its_kept_rows_with_it(db, clients):
    alpha, bravo = clients
    before = _held(db, bravo)
    assert all(_held(db, alpha)) and all(before)
    lifecycle.delete_tenant(db, store.get_tenant(db, alpha), "admin")
    assert _held(db, alpha) == (0, 0) and _held(db, bravo) == before


def test_an_archived_client_keeps_none_and_nobody_keeps_any_too_old_to_show(db, clients):
    alpha, bravo = clients
    lifecycle.archive(db, store.get_tenant(db, alpha), "admin")
    assert _held(db, alpha) == (0, 0) and all(_held(db, bravo))
    db.execute("UPDATE kept_reports SET built_at = ? WHERE report = 'mfa'", (_ago(days=3),))
    before = _held(db, bravo)
    precomputed.queue_all(db)
    assert _held(db, bravo)[0] == before[0] - 1


@pytest.mark.parametrize("since", ["deleted", "made again"])
def test_rows_that_change_while_a_page_is_made_are_built_for_it(db, clients, since):
    tenants = _tenants(db, clients)
    kept = kept_rows.Kept(db, "all-users", tenants, wait=0)
    if since == "deleted":
        kept_rows.forget(db, clients[0])
    else:
        db.execute(
            "UPDATE kept_reports SET built_at = ?, head = x'00' WHERE tenant_id = ?", (_ago(hours=1), clients[0])
        )
    got, live = _stacked(db, tenants, "all-users", None, kept), _stacked(db, tenants, "all-users", None)
    assert got.totals == live.totals and got.report.sections[0].rows == live.report.sections[0].rows


def test_switching_azure_off_and_deleting_its_data_drops_them(db, clients):
    alpha, bravo = clients
    azure.forget(db, alpha)
    assert _held(db, alpha) == (0, 0) and all(_held(db, bravo))


def test_a_backup_leaves_them_out_and_a_restore_drops_them(db, cfg, clients, tmp_path):
    copy = backups.copy_database(db, tmp_path / "copies" / "officesentry-20260101-000000.db")
    kept = sqlite3.connect(copy)
    assert kept.execute("SELECT COUNT(*) FROM kept_tables").fetchone()[0] == 0
    assert kept.execute("SELECT COUNT(*) FROM objects").fetchone()[0] > 0
    kept.close()
    assert all(_held(db, clients[0]))  # the portal still has them
    db.commit()
    backups._forget_who_is_named(cfg.db_path)
    assert _held(db, clients[0]) == _held(db, clients[1]) == (0, 0)


def test_what_cannot_be_kept_whole_is_not_kept(db, clients, monkeypatch):
    tenant = store.get_tenant(db, clients[0])

    class Odd(str):
        """A kind of cell nothing here knows."""

    def refresh(value):
        report = data_reports.build(db, tenant, "all-users", opens=EVERYTHING)
        report.sections[0].rows[0][1] = value
        snap = TenantSnapshot(db, tenant)
        kept_rows.refresh(db, tenant, "all-users", snap, lambda: report, rebuild=True)
        return db.execute(
            "SELECT COUNT(*) FROM kept_reports WHERE tenant_id = ? AND report = 'all-users'", (tenant["id"],)
        ).fetchone()[0]

    assert refresh("plain") == 1
    assert refresh(Odd("odd")) == 0
    assert refresh("plain") == 1
    monkeypatch.setattr(kept_rows, "MOST", 10)
    assert refresh("plain") == 0


def test_keeping_a_report_leaves_its_own_cells_alone(db, clients):
    """What changed compares them with a month ago's, which have no links."""
    tenant = store.get_tenant(db, clients[0])
    snap = TenantSnapshot(db, tenant)
    for key in ("all-users", "groups", "sharepoint", "admins"):
        report = data_reports.build(db, tenant, key, snap=snap, opens=EVERYTHING, links=False)
        before = [[_said(v) for v in row] for s in report.sections for row in s.rows]
        kept_rows._packed(snap, report)
        assert [[_said(v) for v in row] for s in report.sections for row in s.rows] == before, key
