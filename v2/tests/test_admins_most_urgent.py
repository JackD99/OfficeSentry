"""Which admin a client reads about first: the one who really got in with only a password, not the emergency account."""

from dataclasses import replace

import pytest

from officesentry import emergency, findings, grades
from officesentry.reports import monthly_review, summary
from officesentry.reports.review_papers import how_many
from tests.test_what_happened import ANN, GLASS, NOW, client, mfa, past  # noqa: F401 (client is a fixture)

KEY = "admins_ca_mfa"
GOT_IN = "1 admin signed in with only a password despite an MFA policy, last on "
OTHER = ", and 1 other admin isn't covered by MFA"
LEAVES_OUT = {"includeUsers": ["All"], "excludeUsers": [GLASS]}


@pytest.fixture
def both(client):  # noqa: F811
    """Ann got in with only a password. The emergency account is left out of the policy, has no mailbox and has a
    second step."""
    client.people((GLASS, "breakglass@x.com", "Member"))
    roles = [
        (
            f"r-{who}",
            {
                "principalId": who,
                "principalType": "user",
                "roleName": "Global Administrator",
                "roleDefinitionId": "62e90394-69f5-4237-9190-012177145e10",
                "privileged": True,
                "assignment": "active",
                "userPrincipalName": name,
            },
        )
        for who, name in ((ANN, "ann@x.com"), (GLASS, "breakglass@x.com"))
    ]
    client.put("admin_roles", role_assignment=roles)
    client.put(
        "mfa_registration",
        mfa_registration=[
            (who, {"userPrincipalName": name, "isMfaRegistered": True, "isMfaCapable": True, "isAdmin": True})
            for who, name in ((ANN, "ann@x.com"), (GLASS, "breakglass@x.com"))
        ],
    )
    rule = mfa(users=LEAVES_OUT)
    client.policies(rule, days=20)
    client.policies(rule)
    client.got_in(past("mfa", ANN, "ann@x.com"), asked=[rule])
    return client


def _review(client):  # noqa: F811
    """The monthly review with only this check failing, so that it's what's most urgent."""
    report = monthly_review.build(client.db, client.tenant, NOW)
    return monthly_review.leave_out(report, {f"check:{r.key}" for r in report.failing if r.key != KEY})


def test_whoever_got_in_comes_first_and_the_heading_adds_up_to_the_list(both):
    r = both.results()[KEY]
    assert r.summary.startswith(GOT_IN) and r.summary.endswith(OTHER)
    assert [f.subject for f in r.findings] == ["ann@x.com", "breakglass@x.com"]
    report = _review(both)
    assert summary.monthly(report).verdict.detail.startswith(f"Most urgent: {GOT_IN}")
    [shown] = report.failing
    assert [f.subject for f in shown.findings] == ["ann@x.com", "breakglass@x.com"]
    assert how_many(shown) == "2 accounts"


def test_a_confirmed_emergency_account_isnt_in_the_line_at_all(both):
    assert emergency.confirm(both.db, both.id, GLASS, "engineer")
    said = summary.monthly(_review(both)).verdict.detail
    assert said.startswith(f"Most urgent: {GOT_IN}") and "other admin" not in said and ".." not in said


@pytest.mark.parametrize("gone, left", [(GLASS, GOT_IN), (ANN, "1 admin not covered by MFA")])
def test_an_accepted_risk_is_no_longer_counted(both, gone, left):
    findings.sync(both.db, both.tenant, NOW)
    both.db.execute(
        "UPDATE findings SET accepted_at = ?, accepted_by = 'engineer' WHERE rule_key = ? AND object_id = ?",
        (NOW.strftime("%Y-%m-%dT%H:%M:%SZ"), KEY, gone),
    )
    [shown] = _review(both).failing
    assert shown.summary.startswith(left) and "other admin" not in shown.summary
    lifecycle = findings.lifecycle_map(both.db, both.id, NOW)
    [graded] = [r for r in grades.active([both.results()[KEY]], lifecycle) if r.key == KEY]
    assert graded.summary == shown.summary


def test_an_answer_for_an_insurer_counts_who_got_in_once(both):
    why = both.answer("mfa_privileged").why
    assert f"But {GOT_IN}" in why and why.count("not covered") + why.count("Not covered") == 1 and OTHER not in why


def test_everybody_a_policys_gap_let_in_is_counted(both):
    r = both.results()[KEY]
    seen, other = r.findings
    assert r.summary_of([replace(seen, object_id="places:MFA for all")]).startswith(GOT_IN)
    assert r.summary_of([other]) == "1 admin not covered by MFA" and r.summary_of(r.findings) == r.summary
