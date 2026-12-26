"""What SharePoint doesn't say about a site's or OneDrive's storage, and what Microsoft's Teams activity report leaves
blank, is stored, shown, added up and checked as not known, never 0. Microsoft is simulated at the HTTP level."""

from __future__ import annotations

import pytest

from officesentry import store
from officesentry.checks import evaluate
from officesentry.collectors.sharepoint_storage import quota_row
from officesentry.collectors.teams import activity_rows
from officesentry.findings import open_findings
from officesentry.reports import data_reports
from officesentry.reports.sharepoint import NOT_KNOWN
from officesentry.snapshot import TenantSnapshot
from officesentry.storage import GB, sites_unsized, tenant_used
from tests import sharepoint_data as sd
from tests import teamsdata
from tests.seed import seed_tenant

FIN = sd.SITE_QUOTA["site-fin"]
OLD = {**sd.SITE_QUOTA["site-old"], "used": 3 * GB, "deleted": 2 * GB}
BLANK = {"used": None, "deleted": None, "total": 27487790694400, "state": "normal"}


@pytest.fixture
def seed(db, two_tenants):
    def run(quota):
        seed_tenant(db, two_tenants[0], sharepoint_kw={"site_quota": quota})
        return TenantSnapshot(db, store.get_tenant(db, two_tenants[0]))

    return run


def _built(db, snap, key: str, title: str):
    report = data_reports.build(db, snap.tenant, key)
    section = next(s for s in report.sections if s.title == title)
    return report, section, {str(r[0]): dict(zip(section.columns, map(str, r), strict=True)) for r in section.rows}


def _tiles(report) -> dict:
    return {t.label: t for t in report.tiles}


def _check(snap):
    return next(r for r in evaluate(snap) if r.key == "sharepoint_storage_space")


def test_a_blank_quota_is_not_known_and_a_0_is_0():
    for quota in (None, {}, {"quota": None}, {"quota": BLANK}, {"quota": {}}):
        assert (quota_row(quota)["used"], quota_row(quota)["recycleBin"]) == (None, None), quota
    assert (quota_row({"quota": {"used": 0, "deleted": 0}})["used"]) == 0


def test_a_site_with_no_figure_is_not_known_in_the_report_its_totals_and_its_history(db, seed):
    snap = seed({"site-fin": FIN, "site-old": BLANK})
    assert (tenant_used(snap), sites_unsized(snap)) == (5 * GB, 1)
    report, section, rows = _built(db, snap, "sharepoint-storage", "Sites by storage")
    assert (rows["Old Projects"]["Storage used"], rows["Old Projects"]["Recycle bin"]) == (NOT_KNOWN, NOT_KNOWN)
    assert rows["Finance"]["Storage used"] == "5.0 GB" and section.chart.total == ""
    tiles = _tiles(report)
    assert tiles["Storage limit used"].value.startswith("At least ") and tiles["Storage limit used"].tone is None
    assert tiles["Free space"].value.startswith("At most ") and tiles["Recycle bins"].value == "At least 1.0 GB"
    assert "the storage used for 1 site or the recycle bin's size for 1 site" in " ".join(report.notes)
    _, _, parts = _built(db, snap, "sharepoint-storage", "Where the space goes")
    assert "Lists, pages and other" not in parts
    assert {p["Share of storage"] for p in parts.values()} == {NOT_KNOWN}
    assert snap.metric("sharepoint.storage.used_bytes") is None
    assert snap.metric("sharepoint.storage.recycle_bin_bytes") is None
    assert snap.metric("sharepoint.storage.versions_bytes") is not None
    result = _check(snap)
    assert result.status == "pass" and "didn't say what 1 site uses" in result.summary


def test_every_figure_given_says_nothing_of_gaps(db, seed):
    snap = seed({"site-fin": FIN, "site-old": OLD})
    report, section, _ = _built(db, snap, "sharepoint-storage", "Sites by storage")
    assert not any("At" in str(t.value) for t in report.tiles) and section.chart.total == "Storage used"
    assert snap.metric("sharepoint.storage.used_bytes") == 8 * GB
    assert not any("didn't give" in n for n in report.notes) and "At least" not in _check(snap).summary


def test_no_figure_at_all_is_not_an_empty_recycle_bin(db, seed):
    snap = seed({"site-fin": BLANK, "site-old": BLANK})
    report, bins, _ = _built(db, snap, "sharepoint-storage", "Largest items in recycle bins")
    assert _tiles(report)["Recycle bins"].value == NOT_KNOWN and "isn't known" in bins.empty


def test_a_site_with_no_library_keeps_no_files(seed):
    """SharePoint answers 404 for the default library of a site that has none: that's an answer, and not a gap."""
    snap = seed({"site-fin": FIN})
    old = next(s for s in snap.objects("sharepoint_storage", "site_storage") if s["_id"] == "site-old")
    assert (old["used"], old["recycleBin"], sites_unsized(snap)) == (0, 0, 0)


def test_a_full_tenant_is_not_called_fixed_when_its_largest_site_goes_blank(db, seed):
    full = {"used": 1100 * GB, "deleted": 0, "total": 1200 * GB, "state": "critical"}
    assert _check(seed({"site-fin": full, "site-old": OLD})).status == "fail"
    snap = seed({"site-fin": {**full, "used": None}, "site-old": OLD})
    assert _check(snap).status == "pass"
    assert "tenant" in {f["object_id"] for f in open_findings(db, snap.tenant["id"], ())}


def test_a_onedrive_with_no_figure_is_not_called_fine(db, two_tenants, monkeypatch):
    drives = {k: {**v, "quota": {}} for k, v in sd.USER_DRIVES.items()}
    monkeypatch.setattr(sd, "USER_DRIVES", drives)
    seed_tenant(db, two_tenants[0])
    snap = TenantSnapshot(db, store.get_tenant(db, two_tenants[0]))
    _, full, rows = _built(db, snap, "sharepoint-storage", "OneDrives nearly full")
    assert not rows and "isn't known" in full.empty


def _activity(**blank) -> list[dict]:
    sales, *rest = teamsdata.ACTIVITY
    return [{**sales, "details": [{**sales["details"][0], **blank}]}, *rest]


def test_what_the_activity_report_leaves_out_is_not_known():
    row = activity_rows(_activity(activeUsers=None, replyMessages=None, meetingsOrganized=None))["g1"]
    assert (row["activeUsers"], row["messages"], row["meetings"]) == (None, None, None)
    given = activity_rows(teamsdata.ACTIVITY)
    assert (given["g1"]["messages"], given["g4"]["activeUsers"], given["g4"]["messages"]) == (120, 0, 0)


def test_a_team_with_no_count_of_active_people_says_so(db, two_tenants, monkeypatch):
    monkeypatch.setattr(teamsdata, "ACTIVITY", _activity(activeUsers=None))
    seed_tenant(db, two_tenants[0])
    snap = TenantSnapshot(db, store.get_tenant(db, two_tenants[0]))
    _, section, rows = _built(db, snap, "teams", "Every team")
    column = next(c for c in section.columns if c.startswith("Active people"))
    assert (rows["Sales"][column], rows["Board"][column]) == (NOT_KNOWN, "0")
