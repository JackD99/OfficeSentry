"""Cyber-insurance evidence pack."""

from io import BytesIO

from openpyxl import load_workbook

from officesentry import findings, store
from officesentry.reports import evidence, evidence_answers, monthly_review, rollups, schemes
from officesentry.reports.export import pdf_available
from tests import graphdata as gd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import EVERYONE, USERS


def _by_key(pack):
    return {c.control.key: c for c in pack.controls}


def test_controls_answered_from_checks(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=USERS + [gd.INFO_USER])
    pack = evidence.build(db, store.get_tenant(db, alpha))
    c = _by_key(pack)
    # Required of every admin by policy; the break-glass account hasn't set it up, which the evidence says.
    assert c["mfa_admins"].status == evidence.IN_PLACE
    assert any(e.startswith("But: ") and "without MFA" in e for e in c["mfa_admins"].evidence)
    # Some gaps only, but every check behind the question fails, so the form's answer is No and so is this.
    assert c["email_auth"].status == evidence.NOT_IN_PLACE
    assert c["logging"].status == evidence.IN_PLACE
    assert c["backups"].status == c["training"].status == evidence.NOT_ASSESSED
    assert any("enabled accounts are covered" in e for e in c["mfa_all"].evidence)
    assert sum(pack.counts.values()) == len(evidence.CONTROLS)


def test_a_control_whose_only_check_fails_for_the_organisation_is_not_in_place(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setitem(gd.EXCHANGE, "Get-OrganizationConfig", [{"AuditDisabled": True}])  # a medium finding
    seed_tenant(db, alpha)
    pack = evidence.build(db, store.get_tenant(db, alpha))
    assert _by_key(pack)["logging"].status == evidence.NOT_IN_PLACE
    answer = next(a for a in pack.answers if a.key == "audit_logs")
    assert answer.answer == "No"


def _same_as_the_form(db, tenant_id):
    """Every control on Insurance evidence, across clients, against the same control on the client's own form."""
    tenant = store.get_tenant(db, tenant_id)
    form = schemes.assess(db, tenant, "insurance").by_key
    said = {"Pass": evidence.IN_PLACE, "Partly": evidence.PARTLY, "Fail": evidence.NOT_IN_PLACE}
    row = rollups.evidence_rollup(db, [tenant]).rows[0].values
    for c in evidence.CONTROLS:
        if not c.outside_scope:
            assert row[c.key] == said.get(form[c.key].verdict, evidence.NOT_ASSESSED), c.key
    return row


def test_the_page_across_clients_says_what_the_clients_form_says(db, two_tenants):
    """The question is whether MFA is required. Somebody who hasn't set it up is evidence, not a No."""
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, users=EVERYONE, defaults=True)
    tenant = store.get_tenant(db, alpha)
    review = {r.key: r.status for r in monthly_review.build(db, tenant).results}
    assert review["mfa_enforced"] == "pass" and review["users_mfa_registered"] == review["admin_mfa"] == "fail"
    row = _same_as_the_form(db, alpha)
    assert row["mfa_all"] == row["mfa_admins"] == evidence.IN_PLACE
    everyone = _by_key(evidence.build(db, tenant))["mfa_all"]
    assert any(e.startswith("But: ") and "without MFA" in e for e in everyone.evidence)
    _same_as_the_form(db, bravo)  # nothing collected


def test_an_engineers_saved_answer_counts_across_clients_at_once(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    before = _same_as_the_form(db, alpha)["legacy_auth"]
    assert before != evidence.IN_PLACE
    evidence_answers.set_override(db, alpha, "legacy_auth", "Yes", "Blocked at the firewall.", "No", "jack")
    assert _same_as_the_form(db, alpha)["legacy_auth"] == evidence.IN_PLACE  # the stored row isn't used
    evidence_answers.clear_override(db, alpha, "legacy_auth", "jack")
    assert _same_as_the_form(db, alpha)["legacy_auth"] == before


def test_never_collected_is_not_assessed(db, two_tenants):
    _, bravo = two_tenants
    pack = evidence.build(db, store.get_tenant(db, bravo))
    assert all(c.status == evidence.NOT_ASSESSED for c in pack.controls)


def test_accepted_risk_counts_as_documented(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    for row in db.execute("SELECT id FROM findings WHERE rule_key = 'smtp_auth'").fetchall():
        findings.accept(db, row["id"], "jack", "Scanner needs SMTP", None)
    c = _by_key(evidence.build(db, store.get_tenant(db, alpha)))
    assert any("accepted" in e for e in c["legacy_auth"].evidence)


def test_pages(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    assert client.get(f"/tenants/{bravo}/evidence").status_code == 404
    overview = client.get(f"/tenants/{alpha}/evidence").get_data(as_text=True)
    assert "Cyber Essentials" in overview and "Cyber insurance proposal" in overview
    page = client.get(f"/tenants/{alpha}/evidence/insurance").get_data(as_text=True)
    assert "Is multi-factor authentication (MFA) enforced for all users accessing email" in page
    assert "MFA for every user, on email and cloud apps" in page
    wb = load_workbook(BytesIO(client.get(f"/tenants/{alpha}/evidence/insurance.xlsx").data))
    assert wb["Controls"].max_row == len(schemes.SCHEMES["insurance"].controls) + 1
    if pdf_available():
        resp = client.get(f"/tenants/{alpha}/evidence/insurance.pdf")
        assert resp.data[:4] == b"%PDF"


def test_schemes_of_other_countries_are_behind_a_link(client, db, two_tenants):
    from tests.stored import unpack

    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    unpack(db)
    make_user(db, "admin")
    login(client, "admin")
    for country, first, behind in (
        ("GB", "UK GDPR", "HIPAA"),
        ("US", "HIPAA", "UK GDPR"),
        ("GB", "NIST", "Essential Eight"),
    ):
        db.execute(
            "UPDATE objects SET data = json_set(data, '$.countryLetterCode', ?) WHERE kind = 'organization'", (country,)
        )
        shown, rest = client.get(f"/tenants/{alpha}/evidence").get_data(as_text=True).split('id="elsewhere"')
        assert first in shown and behind not in shown and behind in rest, country
    db.execute("UPDATE objects SET data = json_remove(data, '$.countryLetterCode') WHERE kind = 'organization'")
    db.execute("UPDATE objects SET data = json_remove(data, '$.usageLocation') WHERE kind = 'user'")
    page = client.get(f"/tenants/{alpha}/evidence").get_data(as_text=True)  # not known: nothing is put aside
    assert "HIPAA" in page and "UK GDPR" in page and 'id="elsewhere"' not in page
