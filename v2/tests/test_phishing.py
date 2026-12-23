"""Phishing simulations and training (2.8): the collector, its report and check, the evidence answer it can give, and
the states a client without the permission, the licence or any simulations is in. Graph is simulated at the HTTP
level (``tests.seed``, ``tests.phishingdata``)."""

import json
from datetime import UTC, datetime

import pytest

from officesentry import checks, phishing, store
from officesentry.reports import data_reports, evidence, schemes
from officesentry.reports.evidence_base import NOT_KNOWN, PARTLY, YES
from officesentry.snapshot import TenantSnapshot
from tests import intunedata as idata
from tests import phishingdata as phd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import SKUS, USERS

ERROR = (500, {"error": {"code": "InternalServerError", "message": "x"}})
SIMULATIONS, KEEP, TO_DO, EVERYONE = (
    "Simulations",
    "People who keep falling for simulations",
    "Training still to do",
    "Everyone tested",
)
BOB = USERS[1]


def _seed(db, tenant_id, *, staff=phd.STAFF, licensed=True, **kw):
    skus = [*SKUS, phd.LICENCE] if licensed else SKUS
    seed_tenant(db, tenant_id, skus=skus, users=[*staff, BOB], phishing_kw=kw)


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "phishing-training", datetime.now(UTC))


def _table(report, title) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, row, strict=True)) for row in section.rows]


def _tiles(report) -> dict:
    return {t.label: t.value for t in report.tiles}


def _run(db, tenant_id):
    return db.execute(
        "SELECT * FROM runs WHERE tenant_id = ? AND collector = 'phishing_training' ORDER BY id DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()


def _check(db, tenant_id):
    results = checks.evaluate(TenantSnapshot(db, store.get_tenant(db, tenant_id)), datetime.now(UTC))
    return next(r for r in results if r.key == "phishing_training")


def _answer(db, tenant_id):
    pack = evidence.build(db, store.get_tenant(db, tenant_id))
    return next(a for a in pack.answers if a.key == "training")


def test_report(client, db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    assert _run(db, alpha)["status"] == "succeeded"
    report = _report(db, alpha)
    assert report.unavailable is None and report.notes == []

    ran = _table(report, SIMULATIONS)  # newest first, without the draft and the one from two years ago
    assert [r["Simulation"] for r in ran] == ["Password expiring", "Shared invoice", "Parcel delivery"]
    parcel = ran[2]
    assert (parcel["People"], parcel["Clicked"], parcel["Fell for it"], parcel["Reported"]) == (5, 3, 2, 1)
    assert parcel["Share who fell"] == "40%" and parcel["Technique"] == "Fake sign-in page"
    assert ran[0]["State"] == "Still running"

    (priya,) = _table(report, KEEP)  # Bob, caught twice, has left
    assert (priya["Person"], priya["Times caught"], priya["Fell for, last 12 months"]) == ("Priya Shah", 4, 2)
    assert priya["Training"] == "1 of 2 finished"
    assert [(r["Person"], r["Training"], r["Status"]) for r in _table(report, TO_DO)] == [
        ("Priya Shah", "Attachments", "Overdue"),
        ("Sam Ortiz", "Passwords", "Not started"),
    ]
    everyone = {r["Person"]: r for r in _table(report, EVERYONE)}
    assert everyone["Bob"]["Account"] == "Left" and everyone["Rosa Lind"]["Fell for"] == 0
    assert everyone["Rosa Lind"]["Training"] == "None given"
    assert _tiles(report) == {
        "Simulations": 3,
        "Fell for one": "38.5%",  # 5 of 13
        "Reported one": "30.8%",
        "Keep falling for them": 1,
        "Training to finish": 2,
    }

    make_user(db, "admin")
    login(client, "admin")
    for ext in ("", ".csv", ".xlsx"):
        assert client.get(f"/tenants/{alpha}/data/phishing-training{ext}").status_code == 200


def test_addresses_and_browsers_are_not_kept(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    kept = json.dumps(store.run_objects(db, _run(db, alpha)["id"]))
    assert "Priya Shah" in kept and "203.0.113.9" not in kept and "Edge" not in kept


def test_check(db, two_tenants):
    alpha, bravo = two_tenants
    _seed(db, alpha)
    result = _check(db, alpha)
    assert result.summary == "2 of 3 people who fell for a simulation have training to finish or be given"
    assert {(f.subject, f.severity, f.detail) for f in result.findings} == {
        (
            "priya@x.com",
            "medium",
            "Fell for 2 simulations in the last 12 months and hasn't finished 1 of 2 training courses",
        ),
        ("sam@x.com", "low", "Fell for 1 simulation in the last 12 months and hasn't finished 1 of 1 training course"),
    }
    _seed(db, bravo, training=[])  # none given: only the person who keeps falling needs some
    assert [(f.subject, f.severity) for f in _check(db, bravo).findings] == [("priya@x.com", "medium")]


def test_check_passes_when_training_is_finished(db, two_tenants):
    alpha, _ = two_tenants
    done = [phd.training(p, ("Phishing basics", "completed", 90, 80)) for p in (phd.PRIYA, phd.QUENTIN, phd.SAM)]
    _seed(db, alpha, training=done)
    result = _check(db, alpha)
    assert (result.status, result.findings) == ("pass", [])
    answer = _answer(db, alpha)
    assert (answer.suggested, answer.needs_input) == (YES, False)
    assert answer.why == (
        "3 phishing simulations in the last 12 months reached 4 of 4 licensed accounts, and 3 of 3 assigned training "
        "courses were finished."
    )
    assert answer.text.startswith("Staff are sent simulated phishing emails through the year")


def test_evidence_answers_partly_with_gaps(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    answer = _answer(db, alpha)
    assert answer.suggested == PARTLY and "2 of 4 assigned training courses were finished" in answer.why
    # A gap in simulations never fails a certification: people may be trained elsewhere too.
    iasme = schemes.assess(db, store.get_tenant(db, alpha), "iasme-cyber-assurance")
    assert iasme.by_key["training"].verdict == schemes.PARTLY


@pytest.mark.parametrize(
    ("kw", "staff", "why"),
    [
        ({"simulations": []}, phd.STAFF, "No phishing simulations were run"),
        ({"simulations": phd.SIMULATIONS[:1]}, phd.STAFF, "too few to show regular training"),
        ({}, phd.STAFF + [phd.staff(f"x{n}", f"New{n} Person") for n in range(9)], "4 of 13 licensed accounts"),
        ({"status": {phd.TRAINING_URL: ERROR}}, phd.STAFF, "isn't visible"),
        ({"status": {phd.SIMULATIONS_URL: ERROR}}, phd.STAFF, "isn't visible"),
    ],
)
def test_evidence_stays_the_clients_own_when_it_shows_too_little(db, two_tenants, kw, staff, why):
    alpha, _ = two_tenants
    _seed(db, alpha, staff=staff, **kw)
    answer = _answer(db, alpha)
    assert (answer.suggested, answer.needs_input) == (NOT_KNOWN, True) and why in answer.why
    assert "[training provider or platform]" in answer.text


def test_without_the_licence_nothing_is_asked(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha, licensed=False)
    run = _run(db, alpha)
    assert run["status"] == "succeeded"
    assert not db.execute("SELECT 1 FROM run_requests WHERE run_id = ?", (run["id"],)).fetchall()
    assert "needs Defender for Office 365 Plan 2" in _report(db, alpha).unavailable
    assert _check(db, alpha).status == "unavailable" and _answer(db, alpha).needs_input


def test_waits_for_the_client_to_approve(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=[*SKUS, phd.LICENCE], our_app={"missing": (phishing.PERMISSION,)})
    assert _run(db, alpha)["status"] == "succeeded"
    unavailable = _report(db, alpha).unavailable
    assert unavailable.startswith("Waiting for Alpha Ltd to approve") and "2.8" in unavailable
    assert "Waiting" in _check(db, alpha).summary


@pytest.mark.parametrize("answer", [(403, idata.DENIED), (404, {"error": {"code": "NotFound", "message": "x"}})])
def test_refused_although_approved_is_the_licence(db, two_tenants, answer):
    alpha, _ = two_tenants
    _seed(db, alpha, status={phd.SIMULATIONS_URL: answer})
    assert _run(db, alpha)["status"] == "succeeded"
    assert "Plan 2" in _report(db, alpha).unavailable


def test_no_simulations(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha, simulations=[], repeat=[], training=[])
    report = _report(db, alpha)
    assert report.unavailable is None
    assert next(s for s in report.sections if s.title == SIMULATIONS).empty == (
        "No phishing simulations in the last 12 months."
    )
    assert _tiles(report)["Simulations"] == 0 and _tiles(report)["Fell for one"] == "Not known"
    assert _check(db, alpha).summary == "No phishing simulations in the last 12 months"


def test_a_part_that_fails_keeps_the_rest(db, two_tenants):
    alpha, bravo = two_tenants
    _seed(db, alpha, status={phd.TRAINING_URL: ERROR, phd.results_url("s2"): ERROR})
    assert _run(db, alpha)["status"] == "partial"
    report = _report(db, alpha)
    rows = {r["Simulation"]: r for r in _table(report, SIMULATIONS)}
    assert rows["Shared invoice"]["People"] == "Not read" and rows["Parcel delivery"]["People"] == 5
    assert _tiles(report)["Training to finish"] == "Not read"
    assert any("1 simulation couldn't be read" in n for n in report.notes)
    assert any(n.startswith("Training couldn't be read") for n in report.notes)
    assert _check(db, alpha).summary == "Phishing simulations couldn't be read"
    _seed(db, bravo, status={phd.SIMULATIONS_URL: ERROR})
    assert "couldn't be read; see" in _report(db, bravo).unavailable


@pytest.mark.parametrize("cloud", ["gcc_high", "dod", "china"])
def test_clouds_without_attack_simulation(db, two_tenants, cloud):
    alpha, _ = two_tenants
    db.execute("UPDATE tenants SET cloud = ? WHERE id = ?", (cloud, alpha))
    assert "Microsoft doesn't offer Attack simulation training" in _report(db, alpha).unavailable
    assert "Microsoft doesn't offer Attack simulation training" in _check(db, alpha).summary


def test_tenants_only_see_their_own(db, two_tenants):
    alpha, bravo = two_tenants
    _seed(db, alpha)
    _seed(db, bravo, simulations=phd.SIMULATIONS[:1], repeat=[], training=[])
    assert len(_table(_report(db, alpha), SIMULATIONS)) == 3
    assert len(_table(_report(db, bravo), SIMULATIONS)) == 1 and not _table(_report(db, bravo), TO_DO)
