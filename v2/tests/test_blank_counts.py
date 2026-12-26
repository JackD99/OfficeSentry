"""Microsoft's usage reports can leave a site's or OneDrive's count or size blank. That isn't 0: it's stored, shown,
added up and checked as not known. Microsoft is simulated at the HTTP level (``tests.seed``)."""

from __future__ import annotations

import pytest

from officesentry import onedrive_limits, store
from officesentry.checks import evaluate
from officesentry.collectors.sharepoint import onedrive_row, site_row
from officesentry.reports import data_reports, site_page
from officesentry.reports.sharepoint import NOT_KNOWN
from officesentry.snapshot import TenantSnapshot
from officesentry.values import int_or_none
from tests import sharepoint_data as sd
from tests.conftest import login, make_user
from tests.seed import seed_tenant

SITE_COUNTS = {
    "fileCount": "files",
    "activeFileCount": "activeFiles",
    "pageViewCount": "pageViews",
    "storageUsedInBytes": "storageUsed",
    "storageAllocatedInBytes": "storageAllocated",
    "anonymousLinkCount": "anyoneLinks",
    "companyLinkCount": "companyLinks",
    "secureLinkForGuestCount": "guestLinks",
    "secureLinkForMemberCount": "memberLinks",
}
BLANK = dict.fromkeys(SITE_COUNTS)
NO_SCAN = {"scan_status": [("status", {"available": False, "reason": "permission"})]}


@pytest.fixture
def seed(db, two_tenants, monkeypatch):
    def run(sites=None, drives=None):
        monkeypatch.setattr(sd, "ONEDRIVE_USAGE", drives or sd.ONEDRIVE_USAGE)
        seed_tenant(db, two_tenants[0], sharepoint_kw={"sites": sites or sd.SITE_USAGE})
        return TenantSnapshot(db, store.get_tenant(db, two_tenants[0]))

    return run


def _table(db, snap, key: str, title: str) -> tuple[data_reports.DataReport, dict[str, dict]]:
    report = data_reports.build(db, snap.tenant, key)
    section = next(s for s in report.sections if s.title == title)
    return report, {str(r[0]): dict(zip(section.columns, map(str, r), strict=True)) for r in section.rows}


def _tile(report, label: str):
    return next(t for t in report.tiles if t.label == label)


def _check(snap, key: str):
    return next(r for r in evaluate(snap) if r.key == key)


@pytest.mark.parametrize(("given", "kept"), [(None, None), ("", None), ("n/a", None), (True, None), (0, 0), ("7", 7)])
def test_a_blank_is_kept_as_not_known_and_a_0_as_0(given, kept):
    assert int_or_none(given) == kept
    site = site_row({**sd.SITE_USAGE[0], **dict.fromkeys(SITE_COUNTS, given)})
    assert {site[k] for k in SITE_COUNTS.values()} == {kept}
    drive = onedrive_row({**sd.ONEDRIVE_USAGE[0], **dict.fromkeys(SITE_COUNTS, given)})
    assert {drive[k] for k in ("files", "activeFiles", "storageUsed", "storageAllocated")} == {kept}


def test_a_field_microsoft_does_not_send_at_all_is_not_known():
    left = {k: v for k, v in sd.SITE_USAGE[0].items() if k not in SITE_COUNTS}
    assert {site_row(left)[k] for k in SITE_COUNTS.values()} == {None}


def test_a_sites_blank_counts_are_not_known_in_the_report_and_its_totals(db, seed):
    """Finance has 5 GB and two anyone links; Microsoft says nothing of Old projects."""
    snap = seed([sd.SITE_USAGE[0], {**sd.SITE_USAGE[1], **BLANK}])
    report, rows = _table(db, snap, "sharepoint", "All sites")
    assert (rows["Old Projects"]["Files"], rows["Old Projects"]["Storage"]) == (NOT_KNOWN, NOT_KNOWN)
    assert rows["Finance"]["Files"] == "10"
    assert _tile(report, "SharePoint storage used").value == "At least 5.0 GB"
    assert (_tile(report, "Anyone links").value, _tile(report, "Anyone links").tone) == ("At least 2", "bad")
    assert any("the number of files for 1 site" in n for n in report.notes)
    _, idle = _table(db, snap, "sharepoint", "Inactive sites")
    assert idle["Old Projects"]["Files"] == NOT_KNOWN


def test_no_links_known_is_not_no_links(db, seed):
    snap = seed([{**sd.SITE_USAGE[1], **BLANK}])
    report, rows = _table(db, snap, "sharepoint", "Sites shared outside the organisation")
    for label in ("Anyone links", "Guest links", "SharePoint storage used"):
        assert (_tile(report, label).value, _tile(report, label).tone) == (NOT_KNOWN, None), label
    assert not rows and "isn't known" in next(s for s in report.sections if s.title.startswith("Sites shared")).empty


def test_a_total_with_part_of_it_missing_leaves_a_gap_in_the_history(db, seed):
    snap = seed([sd.SITE_USAGE[0], {**sd.SITE_USAGE[1], "storageUsedInBytes": None}])
    assert snap.metric("sharepoint.storage_bytes") is None
    assert snap.metric("sharepoint.links.anyone") == 2 and snap.metric("sharepoint.sites") == 2


def test_a_day_without_a_figure_is_left_out_of_the_storage_chart(db, seed, monkeypatch):
    monkeypatch.setattr(sd, "SITE_STORAGE", [{**sd.SITE_STORAGE[0], "storageUsedInBytes": None}, *sd.SITE_STORAGE[1:]])
    points = next(h for h in seed().objects("sharepoint_usage", "storage_history") if h["_id"] == "sharepoint")
    assert len(points["points"]) == len(sd.SITE_STORAGE) - 1 and all(v for _, v in points["points"])


def test_a_onedrives_blank_sizes_are_not_known(db, seed):
    ann, bob = sd.ONEDRIVE_USAGE[:2]
    snap = seed(drives=[{**ann, "storageUsedInBytes": None, "fileCount": None}, bob])
    report, rows = _table(db, snap, "onedrive", "All OneDrives")
    ann = rows["ann@x.com"]
    assert (ann["Storage"], ann["Of quota"], ann["Files"]) == (NOT_KNOWN, NOT_KNOWN, NOT_KNOWN)
    assert list(rows) == ["bob@x.com", "ann@x.com"]  # not known comes last, not first
    assert _tile(report, "OneDrive storage used").value == "At least 2.0 GB"
    found = _check(snap, "onedrive_quota")
    assert found.status == "pass" and "didn't say how full 1 more is" in found.summary


def test_no_onedrive_with_a_size_is_not_a_pass(seed):
    snap = seed(drives=[{**sd.ONEDRIVE_USAGE[0], "storageUsedInBytes": None}])
    assert _check(snap, "onedrive_quota").status == "unavailable"


def test_the_anyone_link_check_does_not_pass_on_a_blank_count(db, seed):
    """Without the scan of shared files, the check goes by Microsoft's counts."""

    def by_counts(site):
        snap = seed([site])
        run = snap.runs["shared_files"]["id"]
        db.execute("DELETE FROM objects WHERE run_id = ? AND kind = 'scan_status'", (run,))
        store.add_objects(db, run, "scan_status", NO_SCAN["scan_status"])
        return _check(TenantSnapshot(db, snap.tenant), "anyone_links").status

    assert by_counts({**sd.SITE_USAGE[1], "anonymousLinkCount": 0}) == "pass"
    assert by_counts({**sd.SITE_USAGE[1], "anonymousLinkCount": None}) == "unavailable"


def test_somebody_whose_storage_is_blank_is_counted_as_not_checked(seed, monkeypatch):
    snap = seed(drives=[{**sd.ONEDRIVE_USAGE[0], "storageUsedInBytes": None}])
    plan = next(iter(onedrive_limits.SETS_OFF)), next(iter(onedrive_limits.SMALL))
    held = {"skuId": "s", "servicePlans": [{"servicePlanId": p, "servicePlanName": "X"} for p in plan]}
    real = snap.objects
    given = {"subscribed_sku": [held], "user": [{"userPrincipalName": "ann@x.com", "skuIds": ["s"]}]}
    monkeypatch.setattr(snap, "objects", lambda c, k: given.get(k) or real(c, k))
    assert onedrive_limits.shrinking(snap) == ([], 1)


def test_the_site_pages_say_not_known(client, db, seed):
    """Storage and links as Microsoft counts them, where SharePoint's own storage scan hasn't the site."""
    snap = seed([sd.SITE_USAGE[0], {**sd.SITE_USAGE[1], **BLANK}])
    db.execute("DELETE FROM objects WHERE kind = 'site_storage'")
    rows, tiles, _ = site_page.directory(db, snap.tenant)
    old = next(r for r in rows if r.url == sd.OLD)
    assert (old.storage, old.files, old.anyone, old.guest) == (NOT_KNOWN, None, None, None)
    said = {t.label: str(t.value) for t in tiles}
    assert said["With anyone links"] == "At least 1" and said["SharePoint storage used"] == "At least 5.0 GB"
    make_user(db, "ann", all_tenants=True)
    login(client, "ann")
    assert client.get(f"/tenants/{snap.tenant['id']}/sites").data.count(b"Not known") >= 4
    page = client.get(f"/tenants/{snap.tenant['id']}/sites/{old.key}")
    assert page.status_code == 200 and b"0 bytes" not in page.data
    facts = dict(next(p for p in site_page.build(db, snap.tenant, old.key).parts if p.key == "sharing").facts)
    assert {facts[k] for k in ("Anyone links", "Links for people outside", "Links for named people inside")} == {
        NOT_KNOWN
    }


def test_a_leavers_onedrive_with_nothing_said_about_it_is_still_listed(db, seed):
    from officesentry.reports.profile.leavers import _drive_holds

    assert _drive_holds({"storageUsed": None, "files": None}) == "Microsoft doesn't say how much is in it"
    assert _drive_holds({"storageUsed": 1024**3, "files": None}) == "1.0 GB"
    assert _drive_holds({"storageUsed": 1024**3, "files": 1}) == "1.0 GB in 1 file"
