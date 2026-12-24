"""A night when Microsoft doesn't answer for part of SharePoint: what was read last stays, so nothing is called fixed
or no longer shared, and nothing is news again the night after."""

import json
import re

import pytest
import responses

from officesentry import findings, store
from officesentry.graph import GraphClient
from officesentry.snapshot import TenantSnapshot
from officesentry.worker import execute_run
from tests import sharepoint_data as sd
from tests.seed import mock_tenant, seed_tenant

FILES, STORAGE = "shared_files", "sharepoint_storage"
KINDS = {
    FILES: ("shared_item",),
    STORAGE: ("site_storage", "library_storage", "large_file", "version_file", "large_folder", "recycle_item"),
}
ERRORS = {503: "ServiceUnavailable", 429: "TooManyRequests", 404: "itemNotFound", 423: "notAllowed"}


def night(db, tenant_id, collector, broken="", status=503) -> dict:
    """Collect once with ``status`` as Microsoft's answer to every address ``broken`` matches: what's stored after."""

    def answering(answer):
        def callback(request):
            if broken and re.search(broken, request.url):
                return status, {}, json.dumps({"error": {"code": ERRORS[status], "message": "No"}})
            return answer(request)

        return callback

    # The lookups of the collections just before would be used again, so nothing would be asked for.
    db.execute("UPDATE runs SET finished_at = '2026-01-01T00:00:00Z' WHERE collector LIKE 's%'")
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_tenant(rsps)
        for r in rsps.registered():
            if isinstance(r, responses.CallbackResponse):
                r.callback = answering(r.callback)
        store.enqueue_run(db, tenant_id, collector)
        execute_run(db, store.claim_next_run(db), lambda *_: GraphClient(lambda: "t", sleep=lambda s: None))
    snap = TenantSnapshot(db, store.get_tenant(db, tenant_id))
    return {kind: {o["_id"]: o for o in snap.objects(collector, kind) or []} for kind in KINDS[collector]}


@pytest.fixture
def alpha(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return two_tenants[0]


@pytest.mark.parametrize("status", [503, 429])
@pytest.mark.parametrize("full", [False, True])
@pytest.mark.parametrize(
    "broken",
    [
        r"/sites/[^/]+/drives",
        r"/drives/drv-fin/root/delta",
        r"/items/[^/]+/permissions",
        r"/users/[^/]+/drive\b",
    ],
)
def test_sharing_that_was_not_read_stays_as_it_was(db, alpha, monkeypatch, broken, full, status):
    if full:
        monkeypatch.setattr("officesentry.collectors.sharepoint.FULL_SCAN_DAYS", 0)
    if "/users/" in broken:  # Ann's OneDrive isn't among the sites, so it's looked up from her account
        monkeypatch.setattr(sd, "SITES", [s for s in sd.SITES if not s.get("isPersonalSite")])
    before = night(db, alpha, FILES)
    assert {i["personal"] for i in before["shared_item"].values()} == {True, False}
    open_before = {f["id"] for f in findings.open_findings(db, alpha)}
    after = night(db, alpha, FILES, broken, status)
    if "/sites/" in broken:  # Ann's account gives the address of her library, not of her site
        after["shared_item"]["drv-ann:it-holiday"] = before["shared_item"]["drv-ann:it-holiday"]
    assert after == before
    run = store.latest_run(db, alpha, FILES)
    if full or "permissions" not in broken:  # with changes only, nothing's sharing had to be asked for
        assert run["status"] == "partial" and "what was read last is kept" in run["error"]
    stats = findings.sync(db, store.get_tenant(db, alpha))
    assert stats["resolved"] == 0 and {f["id"] for f in findings.open_findings(db, alpha)} == open_before
    assert night(db, alpha, FILES) == before
    assert store.latest_run(db, alpha, FILES)["status"] == "succeeded"
    assert findings.sync(db, store.get_tenant(db, alpha))["opened"] == []


@pytest.mark.parametrize("status", [404, 423])
def test_a_site_that_is_gone_or_locked_leaves_the_list(db, alpha, status):
    before = night(db, alpha, FILES)["shared_item"]
    after = night(db, alpha, FILES, r"/sites/[^/]+/drives", status)["shared_item"]
    assert set(after) < set(before) and not [i for i in after.values() if not i["personal"]]


@pytest.mark.parametrize(
    "broken", [r"/sites/[^/]+/drive\b(?!/)", r"/sites/[^/]+/lists\b(?!/)", r"/lists/[^/]+/items", r"/recycleBin/"]
)
def test_storage_that_was_not_read_stays_as_it_was(db, alpha, broken):
    before = night(db, alpha, STORAGE)
    assert all(before.values())
    assert night(db, alpha, STORAGE, broken) == before
    assert night(db, alpha, STORAGE) == before
