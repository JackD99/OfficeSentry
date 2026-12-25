"""Links and access that end by themselves: a file is only read again when it changes, and an end date passing isn't a
change, so everything that lists shared files works out what has ended from the dates it holds (item_access.py)."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import closing, findings, home, store
from officesentry.collectors.sharepoint import describe_permissions
from officesentry.findings import ENDED
from officesentry.item_access import current
from officesentry.reports import data_reports, month_changes, monthly_review, timeline, who_would_notice
from officesentry.snapshot import TenantSnapshot
from tests import sharepoint_data as sd
from tests.conftest import login, make_user
from tests.seed import seed_tenant

FIELDS = ("exposure", "links", "people", "externalPeople", "internalPeople", "anyoneLinks", "orgLinks", "neverExpires")
CHECKS = ("anyone_links", "outside_edit_access")


def _in(days: int) -> str:
    return sd.days_ago(-days) + "T00:00:00Z"


@pytest.fixture
def shared(db, two_tenants, monkeypatch):
    """A client with an anyone link that ends in 10 days, somebody outside who can edit a file until then, and another
    anyone link with no end."""
    alpha, _ = two_tenants
    holiday = {**sd.PERMISSIONS["it-holiday"][0], "expirationDateTime": _in(10)}
    guest = {"id": "g1", "roles": ["write"], "grantedToV2": {"user": {"email": "g@other.com"}}}
    monkeypatch.setitem(sd.PERMISSIONS, "it-holiday", [holiday])
    monkeypatch.setitem(sd.PERMISSIONS, "it-policy", [{**guest, "expirationDateTime": _in(10)}])
    seed_tenant(db, alpha)
    findings.sync(db, store.get_tenant(db, alpha))
    return alpha


def _states(db, tenant_id) -> dict:
    return {
        (r["rule_key"], r["subject"].split(" (")[0]): (r["resolved_at"] is None, r["check_update"])
        for r in db.execute("SELECT * FROM findings WHERE tenant_id = ?", (tenant_id,))
        if r["rule_key"] in CHECKS
    }


def test_an_item_reads_as_it_would_if_microsoft_were_asked_again():
    now = datetime(2026, 6, 1, tzinfo=UTC)
    soon, later = "2026-06-05T00:00:00Z", "2026-07-01T00:00:00Z"

    def link(scope, kind, expires, *people):
        sent = [{"user": {"email": p}} for p in people]
        return {
            "roles": ["read"],
            "link": {"scope": scope, "type": kind},
            "expirationDateTime": expires,
            "grantedToIdentitiesV2": sent,
        }

    def given(who, expires=None):
        return {"roles": ["write"], "grantedToV2": {"user": {"email": who}}, "expirationDateTime": expires}

    perms = [
        link("anonymous", "edit", soon),
        link("organization", "view", later),
        link("users", "edit", soon, "p@other.com", "ann@x.com"),
        given("g@other.com", soon),
        given("twice@other.com", soon),
        given("twice@other.com") | {"roles": ["read"]},  # they can still open it, not edit it
        given("bob@x.com"),
    ]
    stored = describe_permissions(perms, {"x.com"}, now)
    assert stored["exposure"] == "anyone" and current(stored, now) is stored
    for days in (5, 40):
        at = now + timedelta(days=days)
        asked = describe_permissions(perms, {"x.com"}, at)
        assert {k: current(stored, at)[k] for k in FIELDS} == {k: asked[k] for k in FIELDS}
    assert current(stored, now + timedelta(days=5))["externalPeople"] == ["twice@other.com"]
    assert current({"name": "x", "expires": soon}, now + timedelta(days=5))["exposure"] is None  # an old scan's


def test_shared_files_leaves_out_what_has_ended(db, shared):
    tenant, now = store.get_tenant(db, shared), datetime.now(UTC)

    def tiles(at):
        report = data_reports.build(db, tenant, "shared-files", now=at)
        rows = {s.title: len(s.rows) for s in report.sections}
        shown = {t.label: t.value for t in report.tiles}
        assert shown["Shared with anyone"] == rows["Shared with anyone"]
        assert shown["Shared with people outside"] == rows["Shared with people outside the organisation"]
        return shown["Shared with anyone"], shown["Shared with people outside"]

    assert tiles(now) == (2, 2)
    assert tiles(now + timedelta(days=11)) == (1, 0)
    # Nor do the pages that repeat it, such as OneDrive's.
    onedrive = data_reports.build(db, tenant, "onedrive", now=now + timedelta(days=11))
    assert next(t.value for t in onedrive.tiles if t.label == "Files shared outside") == 0


def test_links_that_have_all_ended_arent_ones_the_scan_missed(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    for item in ("it-clients", "it-holiday"):
        ending = [{**p, "expirationDateTime": _in(10)} for p in sd.PERMISSIONS[item]]
        monkeypatch.setitem(sd.PERMISSIONS, item, ending)
    seed_tenant(db, alpha)
    later = datetime.now(UTC) + timedelta(days=11)
    report = data_reports.build(db, store.get_tenant(db, alpha), "shared-files", now=later)
    assert next(t.value for t in report.tiles if t.label == "Shared with anyone") == 0
    assert "scan found none" not in (report.notice or "")


def test_what_turning_links_off_would_stop_leaves_out_ended_ones(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    ended = {**sd.PERMISSIONS["it-holiday"][0], "expirationDateTime": _in(10)}
    monkeypatch.setitem(sd.PERMISSIONS, "it-holiday", [ended])
    seed_tenant(db, alpha)
    later = datetime.now(UTC) + timedelta(days=11)

    def told():
        snap = TenantSnapshot(db, store.get_tenant(db, alpha))
        return who_would_notice._anyone_links(who_would_notice._Source(snap, later, "shared_files"))

    assert "2 files and folders had" in told()
    read = later.strftime(findings.ISO)
    db.execute("UPDATE runs SET finished_at = ? WHERE collector = 'shared_files'", (read,))
    assert "1 file or folder had" in told()


def test_a_finding_closes_as_ended_and_nobody_is_told_it_was_fixed(client, db, shared):
    tenant, now = store.get_tenant(db, shared), datetime.now(UTC)
    before = _states(db, shared)
    assert before == {
        ("anyone_links", "Clients"): (True, None),
        ("anyone_links", "holiday.jpg"): (True, None),
        ("outside_edit_access", "Policy.docx"): (True, None),
    }
    # A client that's been here a while, whose findings would be news.
    db.execute("UPDATE findings SET severity = 'high', first_seen = '2026-01-01T00:00:00Z'")
    db.execute("DELETE FROM findings WHERE rule_key NOT IN (?, ?)", CHECKS)
    db.execute(
        "INSERT INTO runs (id, tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (-1, ?, 'users', 'succeeded', 'schedule', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
        (shared,),
    )
    later = now + timedelta(days=11)
    stats = findings.sync(db, tenant, now=later)
    assert stats["ended"] == 2 and stats["resolved"] == 0
    assert _states(db, shared) == {
        ("anyone_links", "Clients"): (True, None),
        ("anyone_links", "holiday.jpg"): (False, ENDED),
        ("outside_edit_access", "Policy.docx"): (False, ENDED),
    }
    # Nobody put it right, though the files are still there.
    how = {r["resolved_how"] for r in db.execute("SELECT resolved_how FROM findings WHERE check_update = 'ended'")}
    assert how == {closing.NOT_APPLICABLE}
    # Not on Today or its email, in the review's counts, or among What changed's fixed findings, which says why.
    since = (now - timedelta(days=1)).strftime(findings.ISO)
    assert findings.resolved_since(db, shared, since) == []
    assert not [e for e in home.today(db, [tenant], later).entries if e.kind == "fixed"]
    assert sum(m.fixed or 0 for m in monthly_review.found_and_fixed(db, shared, later, "2026-01-02T00:00:00Z")) == 0
    changed = month_changes.build(db, tenant, 30, now=later)
    note = next(n for n in changed.notes if n.startswith(month_changes.ENDED_ACCESS))
    assert "2 findings closed" in note and not changed.fixed_findings
    # It counts findings, so it goes with them for whoever can't open them, and from a client's own copy.
    assert note not in month_changes.only(changed, lambda key: False).notes
    assert note not in month_changes.without_checks(changed, frozenset(CHECKS)).notes
    months = timeline.build(db, tenant, now=later).months
    entries = [e for m in months for e in m.entries if e.kind in ("fixed", "ended")]
    assert {e.kind for e in entries} == {"ended"} and all("Nobody fixed it" in e.detail for e in entries)
    # The finding itself says so, on the Resolved page and on its own.
    make_user(db, "admin")
    login(client, "admin")
    assert "reached its end date" in client.get(f"/tenants/{shared}/findings/resolved").get_data(as_text=True)
    row = db.execute("SELECT id FROM findings WHERE check_update = 'ended'").fetchone()
    sheet = client.get(f"/findings/{row['id']}/sheet").get_data(as_text=True)
    assert "because the link or access reached its end date" in sheet


def test_a_link_somebody_removed_still_counts_as_fixed(db, shared, monkeypatch):
    from tests.test_sharepoint import _calls

    monkeypatch.setattr(sd, "DELTA_CHANGES", {"drv-ann": [dict(sd._item("it-holiday", "holiday.jpg", "root-ann"))]})
    monkeypatch.setitem(sd.PERMISSIONS, "it-holiday", [])
    _calls(db, shared)
    findings.sync(db, store.get_tenant(db, shared))
    assert _states(db, shared)[("anyone_links", "holiday.jpg")] == (False, None)


def test_trends_keep_an_ended_link_as_open_until_it_ended(db, shared):
    """Unlike what a changed check drops, it was a real problem on the days before."""
    tenant, now = store.get_tenant(db, shared), datetime.now(UTC)
    findings.sync(db, tenant, now=now + timedelta(days=11))
    kept = db.execute(f"SELECT COUNT(*) FROM findings WHERE check_update = '{ENDED}' AND {findings.WAS_OPEN}")
    assert kept.fetchone()[0] == 2
