"""Access reviews (2.8): the collector, the report, the two checks and the evidence judged from them. Graph is
simulated at the HTTP level (``tests.identitydata``)."""

from datetime import UTC, datetime

import pytest
import responses

from officesentry import access_reviews as ar
from officesentry import store
from officesentry.checks import evaluate
from officesentry.collectors import access_reviews as collector
from officesentry.graph import GraphClient
from officesentry.reports import data_reports, evidence_answers, schemes
from officesentry.snapshot import TenantSnapshot
from officesentry.worker import execute_run
from tests import identitydata as idd
from tests.seed import mock_access_reviews, seed_tenant
from tests.test_risky_users import P2_SKUS

FORBIDDEN = (403, {"error": {"code": "Forbidden", "message": "Missing scopes"}})
BROKEN = (400, {"error": {"code": "BadRequest", "message": "Broken"}})


def _run(db, tenant_id, p2=True):
    store.set_capabilities(db, tenant_id, {"entra_p1": True, "entra_p2": p2})
    store.enqueue_run(db, tenant_id, "access_reviews")
    run = store.claim_next_run(db)
    return run["id"], execute_run(db, run, lambda t, c: GraphClient(lambda: "t", sleep=lambda s: None))


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "access-reviews", datetime.now(UTC))


def _rows(report, title) -> dict[str, dict]:
    section = next(s for s in report.sections if s.title == title)
    return {str(r[0]): dict(zip(section.columns, r, strict=True)) for r in section.rows}


def _checks(db, tenant_id):
    found = {r.key: r for r in evaluate(TenantSnapshot(db, store.get_tenant(db, tenant_id)))}
    return found["admin_access_reviews"], found["guest_access_reviews"]


def _seed(db, tenant_id, reviews, rounds, decisions):
    seed_tenant(
        db, tenant_id, skus=P2_SKUS, access_reviews={"reviews": reviews, "rounds": rounds, "decisions": decisions}
    )


# -- Reading Microsoft's scopes -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scopes", "covers"),
    [
        ((idd.ROLE_SCOPE,), [ar.ADMINS]),
        ((idd.GUEST_SCOPE, idd.EVERY_GROUP), [ar.GUESTS, ar.GROUPS]),
        (({"query": "/groups/G1/transitiveMembers"},), [ar.GROUPS]),
        (({"query": "/v1.0/groups/G1/transitiveMembers/?%24filter=(userType%20eq%20%27Guest%27)"},),
         [ar.GUESTS, ar.GROUPS]),
        (({"resourceScopes": [{"query": "/v1.0/servicePrincipals/app1"}]},), [ar.APPS]),
        (({"query": "/identityGovernance/entitlementManagement/accessPackageAssignments?$filter=x"},), [ar.PACKAGES]),
        # Apps that hold a role aren't the admins an auditor asks about.
        (({"query": "/roleManagement/directory/roleAssignmentScheduleInstances?$expand=principal&$filter=(isof("
           "principal,'microsoft.graph.servicePrincipal'))"},), [ar.APPS]),
        ((None, {}), [ar.OTHER]),
    ],
)  # fmt: skip
def test_what_a_review_covers(scopes, covers):
    assert ar.covers(*scopes) == covers


def test_how_often_and_who_reviews():
    def pattern(kind, interval):
        return {"recurrence": {"pattern": {"type": kind, "interval": interval}}}

    assert [collector.often(s) for s in (None, {"recurrence": None})] == ["Once", "Once"]
    assert collector.often(pattern("weekly", 1)) == "Every week"
    assert collector.often(pattern("absoluteMonthly", 3)) == "Every quarter"
    assert collector.often(pattern("absoluteMonthly", 12)) == "Every year"
    assert collector.often(pattern("absoluteMonthly", 6)) == "Every 6 months"
    assert collector.reviewers([]) == "Each person reviews their own"
    assert collector.reviewers([{"query": "./manager"}, {"query": "/groups/g/transitiveMembers"}]) == (
        "Managers, Members of a group"
    )


# -- Collector ------------------------------------------------------------------------------------------


@responses.activate
def test_collector_counts_decisions_and_who_made_them(db, two_tenants):
    alpha, _ = two_tenants
    mock_access_reviews(responses)
    run_id, status = _run(db, alpha)
    assert status == "succeeded"
    rounds = {r["_id"]: r for r in store.run_objects(db, run_id, "access_review_round")}
    assert rounds["ar-admins:i1"]["counts"] == {"Approve": 2, "Deny": 1}
    assert rounds["ar-admins:i1"]["reviewedBy"] == ["Ann"]
    assert rounds["ar-guests:i4"]["counts"] == {"NotReviewed": 5} and rounds["ar-guests:i4"]["reviewedBy"] == []
    # Nothing about the people reviewed is asked for or kept.
    asked = [c.request.url for c in responses.calls if "/decisions" in c.request.url]
    assert asked and not any("principal" in u for u in asked)


@responses.activate
def test_old_and_future_rounds_are_left_out(db, two_tenants):
    alpha, _ = two_tenants
    rounds = {"ar-admins": [idd.ran("old", 600, 590), idd.ran("next", -30, -44, "NotStarted"), idd.ran("i1", 100, 86)]}
    mock_access_reviews(responses, reviews=idd.ACCESS_REVIEWS[:1], rounds=rounds)
    run_id, _ = _run(db, alpha)
    assert [r["_id"] for r in store.run_objects(db, run_id, "access_review_round")] == ["ar-admins:i1"]


@responses.activate
def test_governance_without_p2_is_still_read(db, two_tenants):
    """ID Governance can be bought on top of P1, so a tenant without P2 is asked rather than assumed to have none."""
    alpha, _ = two_tenants
    mock_access_reviews(responses)
    _run(db, alpha, p2=False)
    assert _report(db, alpha).unavailable is None


@pytest.mark.parametrize(
    ("p2", "answer", "says"),
    [
        (True, FORBIDDEN, "AccessReview.Read.All"),
        (True, BROKEN, "couldn't read"),
        (False, FORBIDDEN, "This tenant has neither"),
        (False, (200, {"value": []}), "This tenant has neither"),
    ],
)
def test_nothing_to_show(db, two_tenants, p2, answer, says):
    alpha, _ = two_tenants
    with responses.RequestsMock() as rsps:
        rsps.get(idd.REVIEWS_URL, status=answer[0], json=answer[1])
        _run(db, alpha, p2=p2)
    report = _report(db, alpha)
    assert says in report.unavailable and not report.sections
    assert {r.status for r in _checks(db, alpha)} == {"unavailable"}


# -- Report --------------------------------------------------------------------------------------------


def test_report_puts_reviews_nobody_answers_first(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=P2_SKUS)
    report = _report(db, alpha)
    rows = _rows(report, "Access reviews")
    assert list(rows) == ["Guests in every team", "Global Administrators, quarterly"]
    guests, admins = rows.values()
    # Two groups reviewed at the same time are one round: 1 of 10 decided.
    assert guests["Decided"] == "1 of 10" and "less than half" in guests["What to check"]
    assert (admins["Decided"], admins["To be removed"], admins["How often"]) == ("3 of 3", 1, "Every quarter")
    assert admins["What to check"] == "Nothing"
    rounds = next(s for s in report.sections if s.title == "Every round")
    assert [r[3] for r in rounds.rows] == ["Under way", "Finished", "Finished"]
    figures = {h.label: h.value for h in report.highlights}
    assert figures == {
        "Admins reviewed": "Yes",
        "Guests reviewed": "Not acted on",
        "Access reviews": 2,
        "Not acted on": 1,
    }


# -- Checks and evidence --------------------------------------------------------------------------------


def test_checks_judge_admins_and_guests(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=P2_SKUS)
    admins, guests = _checks(db, alpha)
    assert admins.status == "pass" and "3 of 3 decisions made, 1 to be removed" in admins.summary
    assert guests.status == "fail" and "only 1 of 10" in guests.summary


@pytest.mark.parametrize(
    ("rounds", "decisions", "status", "says"),
    [
        ([], {}, "pass", "first round hasn't finished"),
        ([idd.ran("i1", 390, 380)], {"i1": idd.decided(Approve=3)}, "fail", "more than a year ago"),
        ([idd.ran("i1", 40, 26)], {"i1": idd.decided(NotReviewed=3)}, "fail", "only 0 of 3"),
        ([idd.ran("i1", 40, 26)], {"i1": BROKEN}, "unavailable", "couldn't be read"),
    ],
)
def test_admin_review_states(db, two_tenants, rounds, decisions, status, says):
    alpha, _ = two_tenants
    _seed(db, alpha, idd.ACCESS_REVIEWS[:1], {"ar-admins": rounds}, decisions)
    admins, guests = _checks(db, alpha)
    assert admins.status == status and says in admins.summary
    assert guests.status == "fail" and guests.summary == "No access review covers guests"


def test_reviewing_a_group_that_holds_a_role_reviews_admins(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    scope = {"query": "/groups/RG1/transitiveMembers"}
    _seed(db, alpha, [idd.review("r", "Tenant admins", scope)], {"r": [idd.ran("i", 40, 26)]},
          {"i": idd.decided(Approve=2)})  # fmt: skip
    monkeypatch.setattr(ar, "role_groups", lambda snap: {"rg1"})
    assert _checks(db, alpha)[0].status == "pass"


def _evidence(db, tenant_id):
    snap = TenantSnapshot(db, store.get_tenant(db, tenant_id))
    answers = evidence_answers.suggest(snap, {r.key: r for r in evaluate(snap)})
    return {a.key: a for a in answers}


def _control(db, tenant_id, scheme, key):
    result = schemes.assess(db, store.get_tenant(db, tenant_id), scheme)
    return result.by_key[key]


def test_evidence_is_judged_when_the_licence_includes_reviews(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=P2_SKUS)
    answers = _evidence(db, alpha)
    assert answers["admin_review"].suggested == "Yes" and not answers["admin_review"].needs_input
    assert "Global Administrators, quarterly" in answers["admin_review"].text
    assert "only 1 of 10" in answers["guest_review"].why
    control = _control(db, alpha, "iso-27001", "5_18")
    assert any("only 1 of 10" in g for g in control.gaps) and any("3 of 3" in e for e in control.evidence)


def test_no_review_is_a_gap_only_with_the_licence(db, two_tenants):
    alpha, beta = two_tenants
    none = {"reviews": [], "rounds": {}, "decisions": {}}
    seed_tenant(db, alpha, skus=P2_SKUS, access_reviews=none)
    assert _evidence(db, alpha)["admin_review"].suggested == "No"
    assert any("No access review covers admin roles" in g for g in _control(db, alpha, "iso-27001", "5_18").gaps)

    seed_tenant(db, beta, access_reviews=none)  # no Entra ID P2
    answer = _evidence(db, beta)["admin_review"]
    assert answer.suggested == "Not known" and answer.needs_input and "[quarterly]" in answer.text
    control = _control(db, beta, "iso-27001", "5_18")
    assert not any("access review" in line.lower() for line in control.gaps + control.evidence)
