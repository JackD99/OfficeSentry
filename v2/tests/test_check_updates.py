"""An upgrade that changes a check opens and closes findings without it reading as a change at the client: nobody is
alerted, and no page counts them as new or fixed."""

from datetime import UTC, datetime, timedelta

from officesentry import azure, delivery, findings, store
from officesentry.reports import findings_report, month_changes, monthly_review, over_time, timeline
from officesentry.rules import RULES
from officesentry.snapshot import TenantSnapshot
from tests import devicedata as dd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import USERS
from tests.test_outside_organisations import as_member, guest

NOW = datetime.now(UTC)
WEEK_AGO = (NOW - timedelta(days=7)).strftime(findings.ISO)
LONG_AGO = (NOW - timedelta(days=200)).strftime(findings.ISO)


def _find(db, tenant_id, rule_key):
    return db.execute(
        "SELECT * FROM findings WHERE tenant_id = ? AND rule_key = ? ORDER BY id", (tenant_id, rule_key)
    ).fetchall()


def _sync(db, tenant_id):
    return findings.sync(db, store.get_tenant(db, tenant_id))


def _before_the_upgrade(db, tenant_id):
    """The client as an earlier release left it: Bob's old Windows wasn't found, and a personal PC was."""
    seed_tenant(db, tenant_id)
    db.execute("UPDATE findings SET first_seen = ? WHERE tenant_id = ?", (LONG_AGO, tenant_id))
    db.execute("DELETE FROM findings WHERE tenant_id = ? AND rule_key = 'supported_windows'", (tenant_id,))
    db.execute("DELETE FROM check_revisions WHERE tenant_id = ?", (tenant_id,))
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, 'device_encryption', 'md-home', 'high', 'HOME-PC', 'Not encrypted', ?, ?)",
        (tenant_id, LONG_AGO, LONG_AGO),
    )


def test_an_upgrade_marks_what_a_changed_check_opens_and_closes_and_alerts_nobody(db, two_tenants):
    alpha, _ = two_tenants
    _before_the_upgrade(db, alpha)
    stats = _sync(db, alpha)
    assert stats == {"new": 0, "reopened": 0, "resolved": 0, "ended": 0, "updated": 2, "opened": []}
    assert delivery.alert_items(db, alpha, stats["opened"], "high") == []
    (bob,) = _find(db, alpha, "supported_windows")
    assert (bob["check_update"], bob["severity"], bob["resolved_at"]) == ("opened", "high", None)
    home = next(f for f in _find(db, alpha, "device_encryption") if f["object_id"] == "md-home")
    assert home["check_update"] == "closed" and home["resolved_at"]
    assert _sync(db, alpha)["updated"] == 0  # once only


def test_no_page_counts_them_as_new_or_fixed(client, db, two_tenants):
    alpha, _ = two_tenants
    _before_the_upgrade(db, alpha)
    tenant = store.get_tenant(db, alpha)
    severe = "('critical', 'high')"
    before = db.execute(f"SELECT COUNT(*) FROM findings WHERE resolved_at IS NULL AND severity IN {severe}").fetchone()[
        0
    ]
    _sync(db, alpha)

    assert month_changes._new_findings(db, alpha, WEEK_AGO) == [] == month_changes._fixed(db, alpha, WEEK_AGO, None)
    note = month_changes._updated_checks(db, alpha, WEEK_AGO, None)
    assert "opened 1 finding and closed 1 finding" in note and "without anything changing at the client" in note
    assert not any(life.is_new_since(WEEK_AGO) for life in findings.lifecycle_map(db, alpha).values())
    assert findings.resolved_since(db, alpha, WEEK_AGO) == []
    row = monthly_review.rollup_row(db, tenant)
    assert (row["new"], row["resolved"]) == (0, 0)

    (bob,) = _find(db, alpha, "supported_windows")
    home = next(f for f in _find(db, alpha, "device_encryption") if f["object_id"] == "md-home")
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/findings/{bob['id']}").get_data(as_text=True)
    assert "an update to Office Sentry changed this check" in page
    assert "when this check changed or was switched off" in client.get(
        f"/tenants/{alpha}/findings/{home['id']}"
    ).get_data(as_text=True)
    tiles = {t.label: t for t in findings_report.build(db, tenant).tiles}
    assert "1 because a check changed, not the client" in tiles["First seen in 30 days"].foot
    after = db.execute(f"SELECT COUNT(*) FROM findings WHERE resolved_at IS NULL AND severity IN {severe}").fetchone()
    assert after[0] == before  # one opened, one closed


def test_counting_members_from_outside_alerts_nobody(db, two_tenants):
    """2.13 looks at everyone from outside, not only guests: what was there all along isn't news about the client."""
    alpha, _ = two_tenants
    ivy = as_member(guest("gx1", "ivy@itfirm.example", "Ivy", invited=60, externalUserState="PendingAcceptance"))
    seed_tenant(db, alpha, users=[*USERS, ivy])
    assert _find(db, alpha, "guest_admins") and _find(db, alpha, "pending_guests")
    for key in ("guest_admins", "pending_guests"):  # as 2.12 left it
        db.execute("DELETE FROM findings WHERE rule_key = ?", (key,))
        db.execute("DELETE FROM check_revisions WHERE rule_key = ?", (key,))
    stats = _sync(db, alpha)
    assert (stats["new"], stats["opened"]) == (0, []) and stats["updated"] >= 2
    marks = [f["check_update"] for key in ("guest_admins", "pending_guests") for f in _find(db, alpha, key)]
    assert set(marks) == {"opened"}


def test_guests_with_full_control_waits_for_the_groups_to_be_read_again(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    rule = next(r for r in RULES if r.key == "site_guest_full_control")
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    assert rule.revised == "2.13" and rule.settled(snap)
    next(g for g in snap.objects("groups", "group") if g.get("examined")).pop("outsideMemberCount")
    assert not rule.settled(snap)


def test_what_changes_after_the_upgrade_is_news_again(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    _before_the_upgrade(db, alpha)
    _sync(db, alpha)
    ann, bob, phone = dd.MANAGED_DEVICES
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [ann, {**bob, "osVersion": ann["osVersion"]}, phone])
    seed_tenant(db, alpha)
    assert "supported_windows" in {r["rule_key"] for r in findings.resolved_since(db, alpha, WEEK_AGO)}
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [ann, bob, phone])
    seed_tenant(db, alpha)
    (back,) = _find(db, alpha, "supported_windows")
    assert back["reopened_at"] and back["resolved_at"] is None and back["check_update"] is None
    assert findings.lifecycle_map(db, alpha)[("supported_windows", back["object_id"])].is_new_since(WEEK_AGO)


def test_a_new_clients_first_findings_are_ordinary_ones(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    assert not db.execute("SELECT 1 FROM findings WHERE check_update IS NOT NULL").fetchone()
    held = {r["rule_key"]: r["revised"] for r in db.execute("SELECT * FROM check_revisions")}
    # One that starts from what was there waits until everything was read, and here an app's owners weren't all read.
    assert held.pop("admin_routes").startswith("2.13 since ")
    # The Azure ones haven't had a look: it isn't switched on.
    assert held == {r.key: r.revised for r in RULES if r.revised and r.key not in ("admin_routes", *azure.CHECKS)}


def test_a_computer_keeps_its_finding_when_it_enrols_in_intune(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    everyone = dd.MANAGED_DEVICES
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [everyone[0], everyone[2]])  # Bob's PC is only in Entra ID
    seed_tenant(db, alpha)
    db.execute("UPDATE findings SET first_seen = ? WHERE tenant_id = ?", (LONG_AGO, alpha))
    (before,) = _find(db, alpha, "supported_windows")
    monkeypatch.setattr(dd, "MANAGED_DEVICES", everyone)
    seed_tenant(db, alpha)
    (after,) = _find(db, alpha, "supported_windows")
    assert before["object_id"] != after["object_id"] == "md2"
    assert (after["id"], after["first_seen"], after["resolved_at"]) == (before["id"], LONG_AGO, None)


def test_a_check_with_nothing_left_to_judge_closes_its_findings(db, two_tenants, monkeypatch):
    """Every computer turning out to be someone's own is different from Intune not answering."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    assert _find(db, alpha, "device_encryption")[0]["resolved_at"] is None
    own = [{**d, "managedDeviceOwnerType": "personal"} for d in dd.MANAGED_DEVICES]
    monkeypatch.setattr(dd, "MANAGED_DEVICES", own)
    seed_tenant(db, alpha)
    assert _find(db, alpha, "device_encryption")[0]["resolved_at"]
    tenant = store.get_tenant(db, alpha)
    result = {r.key: r for r in findings.standing(findings.TenantSnapshot(db, tenant))}["device_encryption"]
    assert (result.status, result.absent, result.findings) == ("unavailable", "none", [])
    assert "2 computers in Intune marked as personal aren't counted" in result.summary


def test_trends_dont_jump_on_the_day_of_an_upgrade(db, two_tenants):
    """Bob's old Windows counts on the earlier days too, and what the check stopped reporting on none of them."""
    alpha, _ = two_tenants
    _before_the_upgrade(db, alpha)
    db.execute("UPDATE runs SET finished_at = ? WHERE collector = 'users'", (LONG_AGO,))
    _sync(db, alpha)
    ends = [(NOW - timedelta(days=d)).strftime(findings.ISO) for d in (90, 60, 30)] + ["9999"]
    counts = over_time._open_severe(db, [alpha], ends)[alpha]
    assert counts[-1] and len(set(counts)) == 1
    rows = db.execute("SELECT * FROM findings WHERE tenant_id = ?", (alpha,)).fetchall()
    earlier, now = (timeline._open_severe(rows, end, {}) for end in (NOW - timedelta(days=30), NOW + timedelta(days=1)))
    assert earlier == now == counts[-1]


def test_a_check_waits_for_every_library_to_be_read_again(db, two_tenants):
    """After 2.10 a large client's libraries are read whole again over several nights: what each night finds is the
    upgrade's doing until the last one is done."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    run = store.latest_run(db, alpha, "shared_files")["id"]
    keys = ("anyone_links", "outside_edit_access")
    db.execute(f"DELETE FROM findings WHERE tenant_id = ? AND rule_key IN {keys}", (alpha,))
    db.execute("DELETE FROM check_revisions WHERE tenant_id = ?", (alpha,))

    def scan(files, **left):
        db.execute("DELETE FROM objects WHERE run_id = ? AND kind IN ('scan_status', 'shared_item')", (run,))
        store.add_objects(db, run, "scan_status", [("status", {"available": True, "items": 9, **left})])
        item = {"exposure": "anyone", "grants": [], "site": "Finance", "library": "Documents"}
        store.add_objects(db, run, "shared_item", [(f"d:{name}", {**item, "path": name}) for name in files])
        return _sync(db, alpha)

    def judged():
        rows = db.execute("SELECT rule_key FROM check_revisions WHERE tenant_id = ? AND revised = '2.10'", (alpha,))
        return {r["rule_key"] for r in rows}

    # What 2.8 left, then a night that got part of the way, then the last of them.
    assert scan(["a.docx"])["opened"] == [] and not judged() & set(keys)
    assert scan(["a.docx", "b.docx"], outdated=3)["opened"] == [] and not judged() & set(keys)
    assert scan(["a.docx", "b.docx", "c.docx"], outdated=0)["opened"] == [] and set(keys) <= judged()
    assert {f["check_update"] for f in _find(db, alpha, "anyone_links")} == {"opened"}
    # From then on a new link is news.
    assert len(scan(["a.docx", "b.docx", "c.docx", "d.docx"], outdated=0)["opened"]) == 1


def test_a_check_doesnt_wait_for_ever(db, two_tenants):
    """While it waits, a link that's really new is quiet too, so a library that never gets read can't hold it up."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    run = store.latest_run(db, alpha, "shared_files")["id"]
    db.execute("DELETE FROM findings WHERE tenant_id = ? AND rule_key = 'anyone_links'", (alpha,))
    db.execute("DELETE FROM check_revisions WHERE tenant_id = ?", (alpha,))
    db.execute("DELETE FROM objects WHERE run_id = ? AND kind IN ('scan_status', 'shared_item')", (run,))
    store.add_objects(db, run, "scan_status", [("status", {"available": True, "items": 9, "outdated": 1})])

    def look(name, days):
        item = {"exposure": "anyone", "grants": [], "site": "Finance", "library": "Documents", "path": name}
        store.add_objects(db, run, "shared_item", [(f"d:{name}", item)])
        findings.sync(db, store.get_tenant(db, alpha), NOW + timedelta(days=days))
        return next(f["check_update"] for f in _find(db, alpha, "anyone_links") if f["object_id"] == f"d:{name}")

    assert [look("a.docx", 0), look("b.docx", 13), look("c.docx", 14), look("d.docx", 15)] == [
        "opened",
        "opened",
        None,
        None,
    ]
