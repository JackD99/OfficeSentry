"""One count of who has MFA (mfa_people.py): the check, the MFA report, the monthly review and the trend say the same,
and an account Microsoft lists that isn't in the directory is said in words."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import findings, mfa_people, mfa_recount, store
from officesentry.checks import evaluate
from officesentry.reports import data_reports, monthly_review, review_papers
from officesentry.snapshot import TenantSnapshot
from tests.conftest import login, make_user
from tests.seed import seed_tenant

ASIDE = "1 more account without MFA is in Microsoft's MFA list but not in the directory, so it can't be counted"


def person(uid: str, **more) -> dict:
    return {
        "id": uid,
        "displayName": uid.title(),
        "userPrincipalName": f"{uid}@x.com",
        "userType": "Member",
        "accountEnabled": True,
        "assignedLicenses": [],
        "licenseAssignmentStates": [],
        "usageLocation": "GB",
        **more,
    }


def row(uid: str, mfa: bool, kind: str = "member") -> dict:
    return {
        "id": uid,
        "userPrincipalName": f"{uid}@x.com",
        "userDisplayName": uid.title(),
        "userType": kind,
        "isAdmin": False,
        "isMfaRegistered": mfa,
        "isMfaCapable": mfa,
        "methodsRegistered": ["microsoftAuthenticatorPush"] if mfa else [],
    }


# Three of the client's own people, one of them without MFA. A guest, a blocked account and a leaver aren't counted.
PEOPLE = [
    person("ready"),
    person("steady"),
    person("without"),
    person("visitor", userType="Guest"),
    person("blocked", accountEnabled=False),
]
ROWS = [
    row("ready", True),
    row("steady", True),
    row("without", False),
    row("visitor", False, "guest"),
    row("blocked", False),
    row("leaver", False),
]


@pytest.fixture
def client_of(db, two_tenants):
    def collected(users=PEOPLE, registration=ROWS):
        seed_tenant(db, two_tenants[0], users=users, registration=registration)
        return store.get_tenant(db, two_tenants[0])

    return collected


def check(db, tenant):
    return next(r for r in evaluate(TenantSnapshot(db, tenant)) if r.key == "users_mfa_registered")


def without_in_report(report) -> list[str]:
    gaps = next(s for s in report.sections if s.title == "Accounts with a gap")
    return [r[0] for r in gaps.rows if r[gaps.columns.index("MFA set up")] in (False, "No")]


def test_every_place_counts_the_same_people(app, db, client_of):
    tenant = client_of()
    result = check(db, tenant)
    assert [f.subject for f in result.findings] == ["without@x.com"]
    assert result.summary == f"1 user without MFA. {ASIDE}"

    report = data_reports.build(db, tenant, "mfa")
    assert without_in_report(report) == ["without@x.com"]
    figure = next(h for h in report.highlights if h.label == "Users with MFA")
    assert figure.value == "66.7%" and figure.foot.startswith("2 of 3 enabled members")
    assert any(ASIDE in n and "leaver@x.com" in n for n in report.notes)

    review = monthly_review.build(db, tenant)
    kpi = next(k for k in review.kpis if k.key == "mfa.registered_pct")
    assert kpi.value == 66.7 and kpi.note == ASIDE and kpi.history[-1][1] == 66.7
    foot = next(f for _, label, f in review_papers.Month(review, None, "").kpis() if label == kpi.label)
    assert foot.endswith("1 more account can't be counted")

    client = app.test_client()
    make_user(db, "admin", role="admin")
    login(client, "admin")
    assert ASIDE.replace("'", "&#39;") in client.get(f"/tenants/{tenant['id']}/data/mfa").get_data(as_text=True)


def test_everyone_having_mfa_passes_beside_a_leaver(db, client_of):
    result = check(db, client_of(registration=[*ROWS[:2], row("without", True), *ROWS[3:]]))
    assert result.status == "pass" and result.summary == f"All 3 checked users have MFA registered. {ASIDE}"


@pytest.mark.parametrize("change", ["truncated = 1", "finished_at = :old"])
def test_an_account_the_directory_may_have_missed_isnt_a_pass_or_a_fix(db, client_of, change):
    """Read in part, or long before the MFA list: somebody it doesn't have may be new, not gone."""
    tenant = client_of(users=[*PEOPLE, person("leaver")])
    findings.sync(db, tenant)
    run = store.latest_run(db, tenant["id"], "users")
    db.execute("DELETE FROM objects WHERE run_id = ? AND kind = 'user'", (run["id"],))
    store.add_objects(db, run["id"], "user", [(u["id"], u) for u in PEOPLE])
    old = (datetime.now(UTC) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(f"UPDATE runs SET {change} WHERE id = :id", {"id": run["id"], "old": old})
    findings.sync(db, tenant)
    still = db.execute("SELECT object_id FROM findings WHERE rule_key = 'users_mfa_registered' AND resolved_at IS NULL")
    assert {r["object_id"] for r in still} == {"without", "leaver"}

    tenant = client_of(registration=[*ROWS[:2], row("without", True), *ROWS[3:]])
    run = store.latest_run(db, tenant["id"], "users")
    db.execute(f"UPDATE runs SET {change} WHERE id = :id", {"id": run["id"], "old": old})
    result = check(db, tenant)
    assert result.status == "unavailable" and result.summary == ASIDE and result.keep == ["leaver"]


def test_the_figure_follows_the_directory_when_its_read_again(db, client_of):
    """Somebody deleted during the day leaves the check's count when Users is refreshed, and the percentage with it."""
    tenant = client_of()
    before = store.latest_run(db, tenant["id"], "mfa_registration")
    users = store.run_objects(db, store.latest_run(db, tenant["id"], "users")["id"], "user")
    run_id = store.enqueue_run(db, tenant["id"], "users")
    store.claim_next_run(db)
    store.add_objects(db, run_id, "user", [(u["_id"], u) for u in users if u["_id"] != "without"])
    store.finish_run(db, run_id, "succeeded")
    mfa_people.restate(db, tenant["id"])
    snap = TenantSnapshot(db, tenant)
    assert snap.runs["mfa_registration"]["id"] == before["id"]
    assert snap.metric("mfa.registered_pct") == 100 and check(db, tenant).status == "pass"


def test_earlier_figures_are_counted_again_once(db, client_of):
    """An update from a version that counted every row must not read as people setting MFA up."""
    client_of(registration=[row("ready", True), row("steady", False), *ROWS[2:]])
    # A night apart: read within the same second, neither night's directory would come before the other's list.
    night_before = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE runs SET finished_at = ?", (night_before,))
    db.execute("UPDATE state_runs SET finished_at = ?", (night_before,))
    tenant = client_of()
    for run in db.execute("SELECT id FROM runs WHERE collector = 'mfa_registration'").fetchall():
        db.execute("UPDATE metrics SET value = 12.5 WHERE run_id = ? AND key = 'mfa.registered_pct'", (run["id"],))
    db.execute(
        "INSERT OR REPLACE INTO rollup_cache (tenant_id, fingerprint, data, built_at) VALUES (?, 'x', '{}', 'x')",
        (tenant["id"],),
    )
    times = [at for at, _ in TenantSnapshot(db, tenant).history("mfa.registered_pct")]
    ctx = type("Ctx", (), {"conn": db})()
    mfa_recount._recount_job(ctx)
    history = TenantSnapshot(db, tenant).history("mfa.registered_pct")
    assert [v for _, v in history] == [33.3, 66.7] and [at for at, _ in history] == times
    assert not db.execute("SELECT 1 FROM rollup_cache").fetchone()
    db.execute("UPDATE metrics SET value = 1 WHERE key = 'mfa.registered_pct'")
    mfa_recount._recount_job(ctx)
    assert TenantSnapshot(db, tenant).metric("mfa.registered_pct") == 1  # done once


def test_a_night_that_cant_be_counted_again_isnt_compared(db, client_of):
    """Its figure is kept under another name, so the review and the trend start at the first night that could be."""
    client_of()
    tenant = client_of()
    first = db.execute("SELECT MIN(id) FROM runs WHERE collector = 'mfa_registration'").fetchone()[0]
    db.execute("UPDATE metrics SET value = 40 WHERE run_id = ? AND key = 'mfa.registered_pct'", (first,))
    db.execute("DELETE FROM state_runs WHERE run_id = ?", (first,))
    db.execute("DELETE FROM objects WHERE run_id = ?", (first,))
    long_ago = (datetime.now(UTC) - timedelta(days=40)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE runs SET finished_at = ? WHERE id = ?", (long_ago, first))
    db.execute("UPDATE metrics SET captured_at = ? WHERE run_id = ?", (long_ago, first))
    mfa_recount.recount(db, tenant["id"])
    assert [v for _, v in TenantSnapshot(db, tenant).history("mfa.registered_pct")] == [66.7]
    assert db.execute("SELECT value FROM metrics WHERE key = 'earlier.mfa.registered_pct'").fetchone()["value"] == 40
    kpi = next(k for k in monthly_review.build(db, tenant).kpis if k.key == "mfa.registered_pct")
    assert kpi.value == 66.7 and kpi.previous is None
