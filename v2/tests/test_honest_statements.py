"""What a page says when there's little or nothing to show: an empty scan, sizes Microsoft didn't return, a client
nothing was read for. None of them may read as "all clear", and none may promise what the data doesn't show."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

import pytest

from officesentry import grades, store
from officesentry.checks import evaluate
from officesentry.checks.base import Finding, RuleResult
from officesentry.licences import SHARED_FREE_BYTES, why_licensed
from officesentry.reports import data_reports, findings_report, monthly_review, summary, views
from officesentry.reports.sharepoint import storage_points
from officesentry.snapshot import TenantSnapshot
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_grades import _all_pass, _result

NOW = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
AT = "2026-11-20T03:00:00Z"


def _run(db, tenant_id, collector, status="succeeded", **kinds):
    run = db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at, object_count)"
        " VALUES (?, ?, ?, 'schedule', ?, ?, ?)",
        (tenant_id, collector, status, AT, AT, sum(len(rows) for rows in kinds.values())),
    ).lastrowid
    for kind, rows in kinds.items():
        store.add_objects(db, run, kind, list(rows))


def _status(**over):
    return {
        "available": True,
        "drives": 40,
        "items": 0,
        "scanned_drives": 40,
        "full_scans": 0,
        "at": "2026-11-20T03:00:00Z",
    } | over


def _shared(db, tenant_id, status, items=(), cursors=(), **kw):
    _run(db, tenant_id, "shared_files", scan_status=[("status", status)], shared_item=items, drive_cursor=cursors, **kw)
    tenant = store.get_tenant(db, tenant_id)
    return data_reports.build(db, tenant, "shared-files"), {r.key: r for r in evaluate(TenantSnapshot(db, tenant), NOW)}


# -- Shared files -----------------------------------------------------------------------------------


def test_a_quiet_night_says_what_the_scan_covers(db, two_tenants):
    """Nothing changed overnight, so the scan read no file: every library was still asked, and nothing is shared."""
    report, checks = _shared(db, two_tenants[0], _status(), cursors=[("d1", {"fullScanAt": "2026-11-01T03:00:00Z"})])
    assert "40 libraries and OneDrives" in report.footnote and "only what changed" in report.footnote
    assert "1 Nov 2026" in report.footnote and "Scanned 0" not in report.footnote
    assert report.sections[0].empty == "Nothing is shared with an anyone link."
    assert checks["anyone_links"].status == "pass"
    assert checks["anyone_links"].summary == "No anyone links in 40 libraries and OneDrives"


def test_a_scan_that_missed_libraries_is_not_all_clear(db, two_tenants):
    report, _ = _shared(db, two_tenants[0], _status(scanned_drives=31))
    assert "31 of 40" in report.footnote
    assert "9 of 40 libraries and OneDrives weren't read this time" in report.sections[0].empty
    assert report.tiles[0].tone is None  # no green 0


def test_a_scan_that_found_nowhere_to_look_is_not_a_pass(db, two_tenants):
    report, checks = _shared(db, two_tenants[0], _status(drives=0, scanned_drives=0))
    assert checks["anyone_links"].status == "unavailable"
    assert "no library or OneDrive was found" in report.sections[0].empty and report.tiles[0].tone is None


# -- Leavers' mailboxes -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("box", "size", "why"),
    [
        ({}, None, []),
        ({"ArchiveStatus": "None", "LitigationHoldEnabled": False}, {"totalBytes": 10}, []),
        ({"LitigationHoldEnabled": True}, None, ["it's on litigation hold"]),
        ({"ArchiveStatus": "Active"}, None, ["it has an archive"]),
        ({}, {"totalBytes": SHARED_FREE_BYTES + 1}, ["it's over 50 GB"]),
    ],
)
def test_what_keeps_a_licence_on_a_shared_mailbox(box, size, why):
    assert why_licensed(box, size) == why


# -- Mailbox sizes --------------------------------------------------------------------------------------


def test_mailboxes_without_sizes_are_not_no_mailboxes(db, two_tenants):
    alpha, _ = two_tenants
    boxes = [(f"m{i}", {"_id": f"m{i}", "PrimarySmtpAddress": f"m{i}@x.com"}) for i in range(3)]
    _run(db, alpha, "mailboxes", mailbox=boxes, exchange_status=[("status", {"available": True})])
    _run(db, alpha, "mailbox_usage")
    tenant = store.get_tenant(db, alpha)
    for key in ("mailbox-size", "mailbox-trend"):
        assert (
            "Microsoft returned no sizes for the client's 3 mailboxes"
            in data_reports.build(db, tenant, key).unavailable
        )
    check = next(r for r in evaluate(TenantSnapshot(db, tenant), NOW) if r.key == "mailbox_quota")
    assert check.status == "unavailable" and "no sizes" in check.summary


def test_no_growth_is_claimed_without_an_earlier_size(db, two_tenants):
    alpha, _ = two_tenants
    size = {"mailbox": "ann@x.com", "totalBytes": 10**9, "sendQuotaBytes": 50 * 10**9}
    _run(db, alpha, "mailbox_usage", mailbox_size=[("m1", size)])
    report = data_reports.build(db, store.get_tenant(db, alpha), "mailbox-trend")
    tiles = {t.label: t for t in report.tiles}
    assert tiles["Fastest growing"].value == "Not yet" and tiles["Full within 90 days"].tone is None
    assert "forecast to fill" not in report.sections[0].intro


# -- MFA ------------------------------------------------------------------------------------------------


def test_users_with_mfa_is_the_same_figure_on_the_report_it_opens(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    review = next(k for k in monthly_review.build(db, tenant).kpis if k.key == "mfa.registered_pct")
    first = data_reports.build(db, tenant, "mfa").highlights[0]
    assert (first.label, first.value) == ("Users with MFA", f"{review.value:g}%")


# -- Grades ----------------------------------------------------------------------------------------------


def test_an_a_says_what_it_rests_on():
    accepted = _result("dkim_enabled", "accepted")
    missing = _result("tls_rpt", "unavailable", summary="Needs data")
    g = grades.grade(_all_pass(dkim_enabled=accepted, tls_rpt=missing))
    assert g.letter == "A"
    said = g.sentence("Alpha")
    assert "1 check found risks that have been accepted" in said and f"1 of {g.total} couldn't run" in said


# -- The review -------------------------------------------------------------------------------------------


def test_a_check_with_more_to_fix_says_so_beside_what_was_fixed():
    still = [Finding("medium", "b@x.com", ""), Finding("medium", "c@x.com", "")]
    result = RuleResult("stale_users", "No inactive accounts", "Identity", "fail", "2 accounts", "", still)
    rows = [{"rule_key": "stale_users", "subject": "a@x.com", "severity": "medium"}]
    (group,) = monthly_review.fixed_groups(rows, [result])
    assert len(group.subjects) == 1 and group.still_open == 2


def test_checks_that_dont_apply_are_not_missing_data(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = monthly_review.build(db, store.get_tenant(db, alpha))
    for i, r in enumerate(report.unavailable):
        r.absent = "kept" if i == 0 else ""
    left = len(report.unavailable) - 1
    text = " ".join(summary.monthly(report).paragraphs)
    assert f"{left} more couldn't be assessed" in text and "1 check doesn't apply" in text


@pytest.fixture
def staff(client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    return client


def test_a_client_nothing_was_read_for_has_no_starting_point(staff, two_tenants):
    alpha, _ = two_tenants
    home = staff.get(f"/tenants/{alpha}").text
    assert "Collection for this client started" not in home
    review = staff.get(f"/tenants/{alpha}/report").text
    assert "Collection for your organisation started" not in review
    changes = staff.get(f"/tenants/{alpha}/changes").text
    assert "Nothing has been collected for this client yet" in changes and "Try a shorter period" not in changes
    assert "Nothing to compare yet." in changes and "Nothing changed" not in changes


# -- A count and what it opens ----------------------------------------------------------------------------


def test_recent_findings_are_counted_as_the_date_filter_counts_them(db, two_tenants):
    """30 days ago to the hour before now is still "in 30 days" to the filter, which counts whole days."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    edge = (NOW - timedelta(days=30, hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE findings SET first_seen = ? WHERE tenant_id = ?", (edge, alpha))
    report = findings_report.build(db, store.get_tenant(db, alpha), now=NOW)
    tile = next(t for t in report.tiles if t.label == "First seen in 30 days")
    column = report.sections[0].columns.index("First seen")
    shown = [r for r in report.sections[0].rows if views.is_age(views.as_date(r[column]), "lt30", NOW.date())]
    assert tile.value == len(shown) > 0


def test_to_review_counts_the_rows_a_filter_leaves(staff, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)

    def counts(query=""):
        page = staff.get(f"/tenants/{alpha}/findings?list=1{query}").text.split('id="t-open-findings"')[1]
        page = page.split("</section>")[0]
        rows, review = re.search(r'count-badge" title="[^"]*">(\d+)', page), re.search(r"(\d+) to review", page)
        return int(rows[1]), int(review[1]) if review else 0

    rows, review = counts()
    cut, left = counts("&f=open-findings/flag:critical")
    assert 0 < cut < rows and left in (0, cut) and cut < review  # all of them to review: the rows say so


def test_a_past_days_storage_chart_ends_on_that_day(db, two_tenants):
    alpha, _ = two_tenants
    points = [("2026-11-18", 1.0), ("2026-11-19", 2.0), ("2026-11-20", 3.0), ("2026-11-21", 4.0)]
    _run(db, alpha, "sharepoint_usage", storage_history=[("sharepoint", {"points": points})])
    tenant = store.get_tenant(db, alpha)
    past = TenantSnapshot(db, tenant, as_of=datetime(2026, 11, 20, 23, 59, 59, tzinfo=UTC))
    assert max(storage_points(past, "sharepoint")) == (date(2026, 11, 20), 3.0)
    assert len(storage_points(TenantSnapshot(db, tenant), "sharepoint")) == 4
