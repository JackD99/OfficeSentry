"""What keeps the largest clients' pages and nightly work quick, checked by what's read and built rather than by the
clock, and that none of it changes a figure."""

from __future__ import annotations

import dataclasses
import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import adminactivity, coverage, devices, events, month_end, state_history, store
from officesentry.reports import data_reports, month_changes, monthly_review, precomputed, rollups, views
from officesentry.reports.registry import DECLARED
from officesentry.snapshot import TenantSnapshot
from officesentry.web import access
from tests.adminactivitydata import DIRECTORY_AUDITS
from tests.auditdata import addon_on, collect, iso, sample
from tests.conftest import login, make_user
from tests.seed import USERS, seed_tenant
from tests.test_rollups import _backdate


@pytest.fixture
def two_nights(db, two_tenants):
    """A client collected 35 days ago and today."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _backdate(db, alpha, 35)
    seed_tenant(db, alpha)
    return store.get_tenant(db, alpha)


def test_a_report_says_whether_what_changed_compares_it(db, two_nights):
    """``compared=False`` and the tables' own ``compare`` agree, or a report's changes would be missed, or it would
    be built as it stood at the start of the period for nothing."""
    snap = TenantSnapshot(db, two_nights)
    for key, declared in DECLARED.items():
        report = data_reports.build(db, two_nights, key, snap=snap, opens=data_reports.everything)
        if report.sections:
            assert declared.compared == any(s.compare for s in report.sections), key


def test_what_changed_only_looks_back_for_reports_it_compares(db, two_nights, monkeypatch):
    built, build = [], data_reports.build

    def noted(conn, tenant, key, **kwargs):
        built.append((key, "as_of" in kwargs))
        return build(conn, tenant, key, **kwargs)

    monkeypatch.setattr(data_reports, "build", noted)
    changes = month_changes.build(db, two_nights, 30)
    then = {key for key, past in built if past}
    assert {"mfa", "devices", "shared-files"} <= then
    assert not then & {key for key, d in DECLARED.items() if not d.compared}
    assert not next(r for r in changes.reports if r.key == "admin-activity").note


def test_the_worker_builds_each_log_once_and_lets_it_go(db, two_nights, monkeypatch):
    """A year of admin changes and a month of file activity aren't kept in memory while the other reports are
    compared, and the rows stored are what they'd be anyway."""
    logs = {key for key, d in DECLARED.items() if not d.compared}
    built, held = [], []
    build, compare = data_reports.build, month_changes.compare_report

    def noted(conn, tenant, key, *args, **kwargs):
        built.append(key)
        return build(conn, tenant, key, *args, **kwargs)

    def comparing(*args):
        held.append({key: report for key, report in args[-1].items() if key in logs})
        return compare(*args)

    monkeypatch.setattr(data_reports, "build", noted)
    monkeypatch.setattr(month_changes, "compare_report", comparing)
    precomputed.refresh(db, two_nights, rebuild=True)
    assert {key: built.count(key) for key in logs} == dict.fromkeys(logs, 1)
    assert held and all(set(h) == logs and not any(r.sections for r in h.values()) for h in held)
    monkeypatch.undo()
    for days in month_changes.PERIODS:
        stored = month_changes.across(db, [two_nights], days)[0]
        live = month_changes.across(db, [two_nights], days, now=datetime.now(UTC))[0]
        assert (stored.changes, stored.areas) == (live.changes, live.areas)


def test_a_long_what_changed_draws_its_first_rows_and_a_link_to_them_all(client, db, two_tenants, monkeypatch):
    """A 6,000-account client's page was 13 MB. Counts and downloads still cover every change."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _backdate(db, alpha, 40)
    new = [
        {**USERS[0], "id": f"new{n}", "userPrincipalName": f"new{n}@x.com", "mail": f"new{n}@x.com"} for n in range(5)
    ]
    seed_tenant(db, alpha, users=[*USERS, *new])
    make_user(db, "admin")
    login(client, "admin")
    url = f"/tenants/{alpha}/changes?days=30"
    assert "Showing the first" not in client.get(url).get_data(as_text=True)

    monkeypatch.setattr(views, "PAGE_ROWS", 3)
    page = client.get(url).get_data(as_text=True)
    users = page.split('id="in-all-users"', 1)[1].split("</section>", 1)[0]
    assert users.count('<td class="wrap">new') == 3 and "Showing the first 3 of 5 rows. Show them all" in users
    assert f'href="/tenants/{alpha}/changes?days=30&amp;rows=all#in-all-users"' in users
    assert '<span class="count-badge">7</span>' in users

    whole = client.get(f"{url}&rows=all").get_data(as_text=True)
    assert "Showing the first" not in whole and all(whole.count(f"new{n}@x.com") >= 2 for n in range(5))
    assert all(u["mail"] in client.get(f"/tenants/{alpha}/changes.csv?days=30").get_data(as_text=True) for u in new)


def test_a_report_that_isnt_compared_still_says_why_it_cant_be_built(db, two_nights, monkeypatch):
    def refused(snap, now, report):
        report.unavailable = "Admin activity isn't available for this client."

    title, description, collectors, _ = data_reports.REPORTS["admin-activity"]
    monkeypatch.setitem(data_reports.REPORTS, "admin-activity", (title, description, collectors, refused))
    changes = month_changes.build(db, two_nights, 30)
    assert next(r for r in changes.reports if r.key == "admin-activity").note.startswith("Admin activity isn't")


def test_rows_that_share_a_name_are_matched_one_for_one():
    def table(*rows):
        return data_reports.Section("People", ["Name", "Role", "Site"], [list(r) for r in rows])

    old = table(("Jo", "Owner", "A"), ("Jo", "Owner", "A"), ("Jo", "Owner", "B"), ("Al", "Member", "C"))
    new = table(("Jo", "Owner", "A"), ("Jo", "Owner", "C"), ("Jo", "Owner", "C"), ("Al", "Member", "C"))
    found = [(c.kind, c.row[2]) for c in month_changes.compare_sections(old, new).changes]
    assert found == [("added", "C"), ("added", "C"), ("removed", "A"), ("removed", "B")]


def test_thousands_of_rows_that_share_a_name_dont_take_minutes():
    """Each is looked up, not searched for: 40,000 took about a minute."""
    rows = [["Everyone", "Read", f"Site {n}"] for n in range(40_000)]
    old = data_reports.Section("Access", ["Who", "Access", "Site"], rows)
    new = data_reports.Section("Access", ["Who", "Access", "Site"], rows[::-1])
    began = datetime.now(UTC)
    assert month_changes.compare_sections(old, new).changes == []
    assert (datetime.now(UTC) - began).total_seconds() < 20


def test_a_list_of_audit_records_leaves_the_full_records_unread(db, vault, two_tenants, monkeypatch):
    """They're most of what the add-on stores: only an account's page, which shows them, unpacks them."""
    alpha, _ = two_tenants
    now = datetime.now(UTC)
    addon_on(db, vault, [alpha], started_at=iso(now - timedelta(hours=3)))
    collect(db, alpha, sample(now), now)
    span = (now - timedelta(days=8), now + timedelta(days=1))
    full = list(events.activity_between(db, alpha, *span, records=True))
    assert full and all(a.record and a.id == a.record["Id"] for a in full)

    guid = "0a1b2c3d-4e5f-6071-8293-a4b5c6d7e8f9"
    assert [events._unpack_id(events._pack_id(i)) for i in (guid, "Directory_1")] == [guid, "Directory_1"]

    monkeypatch.setattr(json, "loads", lambda *a, **k: pytest.fail("a full record was read"))
    assert list(events.activity_between(db, alpha, *span)) == [dataclasses.replace(a, record=None) for a in full]


def test_only_the_admin_changes_asked_for_are_unpacked(db, two_tenants, monkeypatch):
    """A page about role activations doesn't read a year of account changes, and what's left out is never something
    it would have shown."""
    alpha, _ = two_tenants
    now = datetime.now(UTC)
    events.add_audits(events.root(db), events.tenant_key(db, alpha, create=True), DIRECTORY_AUDITS)
    cov = events.coverage(db, alpha, "audits")
    cov.since, cov.read_to = int((now - timedelta(days=60)).timestamp()), int(now.timestamp())
    events.save_coverage(db, alpha, cov)
    span = (now - timedelta(days=60), now)
    every, _ = adminactivity.from_history(db, alpha, *span)
    assert {e["kind"] for e in every if adminactivity.review(e)} <= adminactivity.REVIEWED
    assert len({e["kind"] for e in every}) > len(adminactivity.REVIEWED)

    read, normalise = [], adminactivity.normalise
    monkeypatch.setattr(adminactivity, "normalise", lambda e: read.append(e) or normalise(e))
    grants, _ = adminactivity.from_history(db, alpha, *span, ("role_grant",))
    assert grants == [e for e in every if e["kind"] == "role_grant"] and len(read) == len(grants) > 0


def test_every_row_of_changes_to_review_reads_only_those_and_counts_the_rest(client, db, two_tenants, monkeypatch):
    """The page over every client opens on the changes to review. The others are counted without being read, and the
    counts are the same as when they are."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha, audits=DIRECTORY_AUDITS)  # in the snapshot and in the history
    now = datetime.now(UTC)
    cov = events.coverage(db, alpha, "audits")
    assert cov.detailed_from is not None
    tenant, normalise, read = store.get_tenant(db, alpha), adminactivity.normalise, []
    for since in (cov.detailed_from, int((now - timedelta(days=2)).timestamp())):  # and some only in the snapshot
        cov = events.coverage(db, alpha, "audits")
        cov.since = since
        events.save_coverage(db, alpha, cov)
        whole = data_reports.build(db, tenant, "admin-activity", now)
        read.clear()
        with monkeypatch.context() as mp:
            mp.setattr(adminactivity, "normalise", lambda e: read.append(normalise(e)) or read[-1])
            one = data_reports.build(db, tenant, "admin-activity", now, only="changes-to-review")
        review, *others = whole.sections
        assert review.rows and one.sections[0] == review
        assert [(s.title, s.columns, s.unmade) for s in one.sections[1:]] == [
            (s.title, s.columns, len(s.rows)) for s in others
        ]
        assert read and {e["kind"] for e in read} <= adminactivity.REVIEWED

    everything = rollups.all_rows(db, [tenant], "admin-activity", now)
    assert rollups.all_rows(db, [tenant], "admin-activity", now, table="changes-to-review").totals == everything.totals
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/admin-activity/rows/changes-to-review").get_data(as_text=True)
    tabs = page.split('aria-label="Tables in this report"', 1)[1].split("</nav>", 1)[0]
    assert re.findall(r'<span class="faint">(\d+)</span>', tabs) == [str(n) for n in everything.totals.values()]


def test_every_row_that_names_someone_links_to_them():
    """However many rows do, in each table, and however the name is spelt."""
    names = ["jo@contoso.com", "Jo@Contoso.com", "jo@contoso.com", "al@contoso.com", "nobody@contoso.com"]
    tables = [data_reports.Section(t, ["Who", "Group"], [[n, "Sales"] for n in names]) for t in ("One", "Two")]
    data_reports.link_people(tables, 7, {"jo@contoso.com": "a/1", "al@contoso.com": "a2"})
    data_reports.link_pages(
        tables,
        [({"sales": "/groups/1"}, lambda title, column: title == "One"), ({"sales": "/sites/1"}, None)],
    )
    for table, group in zip(tables, ("/groups/1", "/sites/1"), strict=True):
        assert [str(r[0]) for r in table.rows] == names
        assert [getattr(r[0], "page_href", "") for r in table.rows] == [
            "/tenants/7/users/a%2F1",
            "/tenants/7/users/a%2F1",
            "/tenants/7/users/a%2F1",
            "/tenants/7/users/a2",
            "",
        ]
        assert {r[1].page_href for r in table.rows} == {group}


def test_objects_read_together_share_their_field_names(db, two_nights):
    """A client's 6,000 accounts each held their own copy of every field's name, a third of the memory they took."""
    first = db.execute("SELECT id FROM runs WHERE collector = 'users' ORDER BY id").fetchone()["id"]
    assert state_history.recorded(db, first)
    for read in (store.run_objects, state_history.run_objects):
        users = read(db, first, "user")
        assert len(users) > 2
        names = [k for u in users for k in u if k == "userPrincipalName"]
        assert len(names) == len(users) and len({id(k) for k in names}) == 1
        assert users == [
            {**json.loads(line)[1], "_kind": "user", "_id": oid}
            for oid, line in store.stored_lines(db, first, "user").items()
        ]


def test_a_client_s_devices_are_cleaned_once_for_a_page(client, db, two_nights, monkeypatch):
    """The insurance evidence asks for them in dozens of places."""
    cleaned, clean = [], devices.clean
    monkeypatch.setattr(devices, "clean", lambda d: cleaned.append(d["_id"]) or clean(d))
    make_user(db, "admin", "admin")
    login(client, "admin")
    assert client.get(f"/tenants/{two_nights['id']}/evidence").status_code == 200
    snap = TenantSnapshot(db, two_nights)
    held = [d["_id"] for kind in ("managed_device", "entra_device") for d in snap.objects("devices", kind)]
    # Once as they are now, and once as they were at the start of the period the review compares with.
    assert held and max(cleaned.count(d) for d in held) <= 2


def test_mfa_cover_is_worked_out_once_for_a_page(db, two_nights, monkeypatch):
    """The insurance evidence quotes it under every question about MFA."""
    snap = TenantSnapshot(db, two_nights)
    first = coverage.user_coverage(snap)
    monkeypatch.setattr(coverage, "coverage_for", lambda *a: pytest.fail("worked out again"))
    assert first and coverage.user_coverage(snap) == first


def test_a_cleaned_device_list_can_be_filtered_without_changing_the_next(db, two_nights):
    snap = TenantSnapshot(db, two_nights)
    first = devices.objects(snap, "managed_device")
    again = devices.objects(snap, "managed_device")
    assert first and first == again
    first.clear()
    assert devices.objects(snap, "managed_device") == again


def test_a_person_s_page_is_checked_once_however_often_a_table_names_them(client, db, two_nights, monkeypatch):
    asked, opens = [], access._path_opens
    monkeypatch.setattr(access, "_path_opens", lambda path, tenant: asked.append(path) or opens(path, tenant))
    make_user(db, "admin", "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{two_nights['id']}/data/mfa").text
    people = [p for p in asked if "/users/" in p]
    assert people and len(people) == len(set(people))
    assert all(page.count(f'href="{p}"') > 1 for p in people)  # in the table and beside it


def test_a_page_that_needs_two_parts_of_a_review_builds_it_once(client, db, two_nights, monkeypatch):
    """Clients shows each client's figures and whether its month is ready: while a client is being collected both
    are out of date on every visit, and the review is most of the work."""
    built, build = [], monthly_review.build
    monkeypatch.setattr(
        monthly_review, "build", lambda conn, t, *a, **k: built.append(t["id"]) or build(conn, t, *a, **k)
    )
    make_user(db, "admin", "admin")
    login(client, "admin")
    for first in ("/clients", "/"):
        db.execute("DELETE FROM rollup_cache")
        db.execute("DELETE FROM summary_cache")
        assert client.get(first).status_code == client.get("/clients").status_code == client.get("/").status_code == 200
        assert built.count(two_nights["id"]) == 1, first
        built.clear()
    # What's kept is what each would be built as.
    kept = month_end.review_facts(db, [two_nights])[two_nights["id"]]
    row = monthly_review.rollup_row(db, two_nights, cached=True)
    assert not built
    now = datetime.now(UTC)
    assert kept == month_end.review_facts(db, [two_nights], now)[two_nights["id"]]
    assert row == monthly_review.rollup_row(db, two_nights)
