"""Reporting-trust fixes: incomplete collection, grades, metrics, across-client rows, licence money."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime

from officesentry import findings, month_end, store
from officesentry.changes import admin_changes
from officesentry.checks.identity import unread_admin_role_groups
from officesentry.grades import BY_KEY, grade
from officesentry.licences import licence_summary
from officesentry.reports import evidence, questionnaires, schemes, summary, tables
from officesentry.reports.evidence_base import NOT_KNOWN
from officesentry.reports.monthly_review import build
from officesentry.rules import evaluate
from officesentry.snapshot import TenantSnapshot
from officesentry.web import appearance
from tests import graphdata as gd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import EVERYONE, USERS
from tests.test_grades import _all_pass, _result

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)


def _tenant(db, tenant_id):
    return store.get_tenant(db, tenant_id)


def _results(db, tenant_id):
    return {r.key: r for r in evaluate(TenantSnapshot(db, _tenant(db, tenant_id)), NOW)}


def _replace_objects(db, run_id, kind, items):
    db.execute("DELETE FROM objects WHERE run_id = ? AND kind = ?", (run_id, kind))
    store.add_objects(db, run_id, kind, items)


def _partial_admin_group(db, tenant_id):
    """A later admin-role run that stored the group assignment and could not read its members."""
    previous = store.latest_run(db, tenant_id, "admin_roles")
    rows = store.run_objects(db, previous["id"], "role_assignment")
    group = {
        "_id": "a-grp",
        "principalId": "rg1",
        "principalType": "group",
        "displayName": "Tenant admins",
        "roleName": "Global Administrator",
        "privileged": True,
        "assignment": "active",
        "membersRead": False,
    }
    member = next((r for r in rows if r.get("viaGroupId") == "rg1" or r.get("principalId") == "u6"), None)
    run_id = store.enqueue_run(db, tenant_id, "admin_roles")
    store.claim_next_run(db)
    _replace_objects(db, run_id, "role_assignment", [("a-grp", group)])
    store.finish_run(db, run_id, "partial", "Couldn't read the members of Tenant admins")
    return previous, member


# -- 1. Partial admin-role and MFA collection ---------------------------------------------


def test_unread_admin_group_members_make_admin_checks_unavailable(db, two_tenants, monkeypatch):
    from tests import groupdata as grp
    from tests.test_rules import ROLE_GROUP

    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, ROLE_GROUP])
    monkeypatch.setitem(
        grp.MEMBERS,
        "rg1",
        [
            {
                "@odata.type": "#microsoft.graph.user",
                "id": "u6",
                "userPrincipalName": "carl@x.com",
                "accountEnabled": True,
            }
        ],
    )
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    findings.sync(db, _tenant(db, alpha), NOW)
    open_before = {
        row["object_id"]
        for row in db.execute(
            "SELECT object_id FROM findings WHERE tenant_id = ? AND rule_key = 'admin_mfa' AND resolved_at IS NULL",
            (alpha,),
        )
    }
    assert open_before
    previous, member = _partial_admin_group(db, alpha)
    snap = TenantSnapshot(db, _tenant(db, alpha))
    assert unread_admin_role_groups(snap)
    results = _results(db, alpha)
    for key in ("admin_mfa", "global_admin_count", "guest_admins", "admins_ca_mfa", "admin_phishing_resistant"):
        assert results[key].status == "unavailable", key
        assert "weren't read" in results[key].summary
    findings.sync(db, _tenant(db, alpha), NOW)
    still_open = {
        row["object_id"]
        for row in db.execute(
            "SELECT object_id FROM findings WHERE tenant_id = ? AND rule_key = 'admin_mfa' AND resolved_at IS NULL",
            (alpha,),
        )
    }
    assert still_open == open_before
    before = previous["finished_at"]
    changes = admin_changes(db, alpha, before)
    assert not any(c.kind == "removed" and "Tenant admins" in (c.detail or "") for c in changes)
    if member:
        assert not any(c.kind == "removed" and member.get("userPrincipalName") in (c.subject or "") for c in changes)


def test_users_missing_from_mfa_registration_are_not_a_pass(db, two_tenants):
    alpha, _ = two_tenants
    carl = {
        "id": "u6",
        "displayName": "Carl",
        "userPrincipalName": "carl@x.com",
        "userType": "Member",
        "accountEnabled": True,
        "assignedLicenses": [],
        "licenseAssignmentStates": [],
        "usageLocation": "GB",
    }
    seed_tenant(db, alpha, users=USERS + [carl], registration=gd.REGISTRATION_DETAILS)
    run = store.latest_run(db, alpha, "mfa_registration")
    kept = [r for r in store.run_objects(db, run["id"], "mfa_registration") if r["_id"] != "u6"]
    _replace_objects(db, run["id"], "mfa_registration", [(r["_id"], r) for r in kept])
    result = _results(db, alpha)["users_mfa_registered"]
    assert result.status == "unavailable"
    assert "1 enabled member" in result.summary
    assert "u6" in result.keep


def test_month_end_is_not_ready_for_partial_admin_roles_or_unavailable_mfa(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = _tenant(db, alpha)
    report = build(db, tenant, NOW)
    facts = month_end.facts_of(report)
    assert not facts.incomplete
    db.execute("UPDATE runs SET status = 'partial' WHERE tenant_id = ? AND collector = 'admin_roles'", (alpha,))
    facts = month_end.facts_of(build(db, tenant, NOW))
    assert "Admin roles collection is partial" in facts.incomplete
    _, flags = month_end.flags_for(db, tenant, facts, "2026-10", NOW)
    assert "Admin roles collection is partial" in flags
    db.execute("UPDATE runs SET status = 'succeeded' WHERE tenant_id = ? AND collector = 'admin_roles'", (alpha,))
    run = store.latest_run(db, alpha, "mfa_registration")
    kept = [r for r in store.run_objects(db, run["id"], "mfa_registration") if r["_id"] != "u1"]
    _replace_objects(db, run["id"], "mfa_registration", [(r["_id"], r) for r in kept])
    facts = month_end.facts_of(build(db, tenant, NOW))
    assert "User MFA couldn't be checked" in facts.incomplete


# -- 2. No A, Pass, or every check passed on incomplete evidence --------------------------


def test_open_critical_finding_on_an_ungraded_part_cannot_be_an_a():
    missing = {k: _result(k, "unavailable", summary="Needs data") for k in BY_KEY["admins"].checks if k != "admin_mfa"}
    results = _all_pass(admin_mfa=_result("admin_mfa", "fail", ["critical"], "1 admin without MFA"), **missing)
    g = grade(results)
    admins = next(p for p in g.parts if p.key == "admins")
    assert admins.grade is None
    assert g.letter == "E"
    assert "not graded" in g.sentence("Alpha")
    assert "every check that could run passed" not in g.sentence("Alpha")


def test_strict_control_with_a_required_check_unavailable_is_not_collected(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, defaults=True)
    db.execute("UPDATE runs SET status = 'failed' WHERE tenant_id = ? AND collector = 'mailboxes'", (alpha,))
    control = schemes.assess(db, _tenant(db, alpha), "cyber-essentials").by_key["m365_services"]
    assert control.verdict == schemes.UNKNOWN


def test_override_not_known_stays_not_collected_even_with_a_note(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    from officesentry.reports import evidence_answers

    evidence_answers.set_override(db, alpha, "firewall_boundary", NOT_KNOWN, "Waiting on the client", NOT_KNOWN, "lead")
    judged = schemes.assess(db, _tenant(db, alpha), "cyber-essentials").by_key["firewall_boundary"]
    assert judged.verdict == schemes.UNKNOWN
    evidence_answers.set_override(db, alpha, "firewall_boundary", NOT_KNOWN, "", NOT_KNOWN, "lead")
    judged = schemes.assess(db, _tenant(db, alpha), "cyber-essentials").by_key["firewall_boundary"]
    assert judged.verdict == schemes.UNKNOWN
    row = next(
        r
        for r in questionnaires.sheet(evidence.build(db, _tenant(db, alpha)), "cyber-essentials").rows
        if r.item.topic == "firewall_boundary"
    )
    assert row.state == questionnaires.INPUT


def test_accepted_risks_are_not_a_full_pass(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = build(db, _tenant(db, alpha), NOW)
    for r in report.results:
        if r.status == "fail":
            r.status = "accepted"
            r.findings = []
    es = summary.monthly(report)
    assert "passed every security check" not in es.verdict.headline
    assert "accepted" in es.verdict.headline.lower() or "accepted" in " ".join(es.paragraphs).lower()


# -- 3. Metrics bound to the source run ---------------------------------------------------


def test_empty_successful_mfa_run_does_not_keep_the_previous_percentage(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=EVERYONE)
    snap = TenantSnapshot(db, _tenant(db, alpha))
    assert snap.metric("mfa.registered_pct") == 33.3
    run_id = store.enqueue_run(db, alpha, "mfa_registration")
    store.claim_next_run(db)
    store.add_metric(db, run_id, alpha, "mfa.users_checked", 0)
    store.finish_run(db, run_id, "succeeded")
    snap = TenantSnapshot(db, _tenant(db, alpha))
    assert snap.metric("mfa.users_checked") == 0
    assert snap.metric("mfa.registered_pct") is None
    kpis = {k.key: k for k in build(db, _tenant(db, alpha), NOW).kpis}
    assert kpis["mfa.registered_pct"].value is None


def test_failed_run_metrics_do_not_replace_the_published_figure(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    published = TenantSnapshot(db, _tenant(db, alpha)).metric("mfa.registered_pct")
    run_id = store.enqueue_run(db, alpha, "mfa_registration")
    store.claim_next_run(db)
    store.add_metric(db, run_id, alpha, "mfa.registered_pct", 10.0)
    store.finish_run(db, run_id, "failed", "Graph 500")
    assert TenantSnapshot(db, _tenant(db, alpha)).metric("mfa.registered_pct") == published
    history = store.metric_history(db, alpha, "mfa.registered_pct")
    assert any(row["value"] == 10.0 for row in history)


# -- 4. Across-client rows ----------------------------------------------------------------


def test_a_cut_csv_says_so_in_one_cell():
    """The cut notice's commas (10,000) don't split it across cells, and the table follows it."""
    notice = "Only the first 10,000 of 12,345 matching rows are included. Open each client's own report for the rest."
    body = tables.to_csv(tables.Table("Widgets", ["Client", "Widget"], [["Alpha Ltd", "w1"]]), notice=notice)
    rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
    assert rows == [[notice], ["Client", "Widget"], ["Alpha Ltd", "w1"]]


# -- 5. Money and MFA figures -------------------------------------------------------------


def test_unpriced_licence_waste_is_not_zero(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('prices.list', 'off')")
    db.execute("DELETE FROM sku_prices")
    report = build(db, _tenant(db, alpha), NOW)
    waste = next(k for k in report.kpis if k.key == "waste")
    assert report.licences.monthly_waste is None
    assert waste.value is None
    assert waste.note == "Not priced"
    text = " ".join(summary.monthly(report).paragraphs)
    assert "not priced" in text.lower()
    assert "£0.00" not in text and "£0 a month" not in text


def test_clients_says_not_priced_in_both_designs(client, db, two_tenants):
    """The Clients page shows unpriced waste as words, in Compare and inspect and in Previous UI."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('prices.list', 'off')")
    db.execute("DELETE FROM sku_prices")
    make_user(db, "admin")
    login(client, "admin")
    for design in ("compare", "previous"):
        client.set_cookie(appearance.COOKIE, design)
        page = client.get("/")
        assert page.status_code == 200, design
        assert "Not priced" in page.get_data(as_text=True), design


def test_unread_trials_are_not_paid_waste(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    run = store.latest_run(db, alpha, "tenant_profile")
    _replace_objects(db, run["id"], "subscription_status", [("subscriptions", {"available": False})])
    db.execute("DELETE FROM objects WHERE run_id = ? AND kind = 'company_subscription'", (run["id"],))
    report = build(db, _tenant(db, alpha), NOW)
    assert report.licences.trials_known is False
    assert report.licences.monthly_waste is None
    waste = next(k for k in report.kpis if k.key == "waste")
    assert waste.note == "Trial status wasn't read"
    assert _results(db, alpha)["unassigned_licences"].status == "unavailable"


def test_mfa_kpi_uses_who_can_do_mfa(db, two_tenants):
    alpha, _ = two_tenants
    registration = [dict(r, isMfaCapable=False) if r["id"] == "u1" else r for r in gd.REGISTRATION_DETAILS]
    seed_tenant(db, alpha, users=EVERYONE, registration=registration)
    snap = TenantSnapshot(db, _tenant(db, alpha))
    # Ann is registered but cannot do MFA: 0 of 3 capable, not 33.3% registered.
    assert snap.metric("mfa.registered_pct") == 0.0
    assert _results(db, alpha)["admin_mfa"].status == "fail"


def test_licence_summary_without_subscriptions_still_counts_unused_seats():
    skus = [
        {
            "skuId": "sku-bp",
            "skuPartNumber": "SPB",
            "appliesTo": "User",
            "prepaidUnits": {"enabled": 5},
            "consumedUnits": 0,
        }
    ]
    assert licence_summary(skus, None, {"SPB": 10.0}).monthly_waste == 50.0
    unknown = licence_summary(skus, None, {"SPB": 10.0}, trials_known=False)
    assert unknown.monthly_waste is None
