"""A night when Microsoft doesn't answer for part of what a collection reads: the run says so, and What changed compares
the last data read in full, so nothing looks taken away that night or new the night after."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import changes, findings, store
from officesentry.reports import month_changes, precomputed
from officesentry.snapshot import TenantSnapshot
from officesentry.times import ISO
from tests import graphdata
from tests.seed import seed_tenant
from tests.unanswered import collect

NOW = datetime.now(UTC)
PARTS = {
    "groups": (r"/groups/[^/]+/(members|owners)", "groups"),
    "group_nesting": (r"/groups/[^/]+/(members|owners)", "group-membership"),
    "teams": (r"/teams/[^/]+/(channels|installedApps)", "teams"),
    "app_consents": (r"/appRoleAssignments", "apps"),
    "admin_units": (r"/administrativeUnits/[^/]+/members", "admin-units"),
    "site_access": (r"/drive/root/permissions", "site-access"),
}


@pytest.fixture
def alpha(db, two_tenants):
    """A client whose data was read in full two days ago."""
    seed_tenant(db, two_tenants[0])
    db.execute("UPDATE runs SET finished_at = ?", ((NOW - timedelta(days=2)).strftime(ISO),))
    return two_tenants[0]


def changed(db, tenant_id, key):
    built = month_changes.build(db, store.get_tenant(db, tenant_id), 1)
    (report,) = [r for r in built.reports if r.key == key]
    assert not report.note
    return [(s.title, c.kind, c.subject) for s in report.sections for c in s.changes], built.notes


def aged(db, run, hours: int) -> None:
    db.execute(
        "UPDATE runs SET finished_at = ? WHERE id = ?", ((NOW - timedelta(hours=hours)).strftime(ISO), run["id"])
    )


@pytest.mark.parametrize("collector", PARTS)
def test_what_was_not_answered_is_neither_gone_nor_new(db, alpha, collector):
    broken, report = PARTS[collector]
    aged(db, collect(db, alpha, collector), 30)
    run = collect(db, alpha, collector, broken)
    assert run["status"] == "partial" and "Microsoft didn't answer for" in run["error"]
    found, notes = changed(db, alpha, report)
    assert found == [] and any("couldn't be read in full at the last collection" in n for n in notes)
    # The night after, compared with that one.
    aged(db, run, 26)
    assert collect(db, alpha, collector)["status"] == "succeeded"
    found, notes = changed(db, alpha, report)
    assert found == [] and not any("couldn't be read in full" in n for n in notes)


def test_one_that_is_gone_is_an_answer(db, alpha):
    run = collect(db, alpha, "groups", PARTS["groups"][0], 404)
    assert (run["status"], run["error"]) == ("succeeded", None)


def test_a_source_only_ever_read_in_part_is_compared_as_it_is(db, alpha):
    broken, _ = PARTS["groups"]
    db.execute("DELETE FROM runs WHERE collector = 'groups'")
    aged(db, collect(db, alpha, "groups", broken), 30)
    last = collect(db, alpha, "groups", broken)
    assert TenantSnapshot(db, store.get_tenant(db, alpha), whole=True).runs["groups"]["id"] == last["id"]
    _, notes = changed(db, alpha, "groups")
    assert not any("couldn't be read in full" in n for n in notes)


def test_an_older_full_one_does_not_stand_in_for_long(db, alpha):
    db.execute("UPDATE runs SET finished_at = ?", ((NOW - timedelta(days=5)).strftime(ISO),))
    last = collect(db, alpha, "groups", PARTS["groups"][0])
    tenant = store.get_tenant(db, alpha)
    assert TenantSnapshot(db, tenant, whole=True).runs["groups"]["id"] == last["id"]


def test_the_stored_rows_and_the_key_changes_use_it_too(db, alpha):
    aged(db, collect(db, alpha, "app_consents"), 30)
    since = (NOW - timedelta(days=1)).strftime(ISO)
    collect(db, alpha, "app_consents", PARTS["app_consents"][0])
    assert {c.area for c in changes.all_changes(db, alpha, since)} <= {"Admin activity"}
    tenant = store.get_tenant(db, alpha)
    current = month_changes.Current(TenantSnapshot(db, tenant))
    for days in (1, 7):
        built = month_changes.build(db, tenant, days, current=current)
        assert not [r for r in built.reports if r.key == "apps" and r.sections]
    assert current.whole and not current.reports  # nothing built from what was read in part
    precomputed.refresh(db, tenant)


def service_principals(db, tenant_id):
    return TenantSnapshot(db, store.get_tenant(db, tenant_id)).objects("app_consents", "service_principal")


def is_open(db, tenant_id, rule_key="risky_app_permissions"):
    rows = db.execute(
        "SELECT object_id FROM findings WHERE tenant_id = ? AND rule_key = ? AND resolved_at IS NULL",
        (tenant_id, rule_key),
    )
    return {r[0] for r in rows}


@pytest.fixture
def no_grants(monkeypatch):
    """The apps hold only what an administrator gave them, which is asked for app by app."""
    monkeypatch.setattr(graphdata, "DELEGATED_GRANTS", [])


@pytest.mark.usefixtures("no_grants")
def test_a_finding_does_not_close_when_microsoft_did_not_answer_for_it(db, alpha):
    tenant = store.get_tenant(db, alpha)
    aged(db, collect(db, alpha, "app_consents"), 30)
    findings.sync(db, tenant)
    before = is_open(db, alpha)
    assert before
    run = collect(db, alpha, "app_consents", PARTS["app_consents"][0])
    stats = findings.sync(db, tenant, alert=True)
    assert is_open(db, alpha) == before and not stats["resolved"]
    (shown,) = [r for r in findings.standing(TenantSnapshot(db, tenant)) if r.key == "risky_app_permissions"]
    assert {f.object_id for f in shown.findings} == before and shown.status == "fail"  # the pages say the same
    # It answers again: nothing is new. And after days without an answer, what was read is all there is to go by.
    aged(db, run, 5)
    collect(db, alpha, "app_consents")
    assert not findings.sync(db, tenant, alert=True)["opened"]
    db.execute("UPDATE runs SET finished_at = ?", ((NOW - timedelta(days=4)).strftime(ISO),))
    collect(db, alpha, "app_consents", PARTS["app_consents"][0])
    findings.sync(db, tenant)
    assert not is_open(db, alpha) & before


@pytest.mark.usefixtures("no_grants")
def test_what_another_source_says_is_fixed_still_closes(db, alpha, monkeypatch):
    tenant = store.get_tenant(db, alpha)
    aged(db, collect(db, alpha, "app_consents"), 30)
    findings.sync(db, tenant)
    assert is_open(db, alpha)
    collect(db, alpha, "app_consents", PARTS["app_consents"][0])
    monkeypatch.setattr(TenantSnapshot, "own_app_ids", {a["appId"] for a in service_principals(db, alpha)})
    findings.sync(db, tenant)
    assert not is_open(db, alpha)
