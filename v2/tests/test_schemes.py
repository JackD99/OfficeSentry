"""Evidence packs by scheme: certifications, frameworks and forms judged control by control from Microsoft 365 data."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import checks, store
from officesentry.checks.base import SERVICES
from officesentry.reports import data_reports, evidence_answers, evidence_backups, evidence_devices, schemes
from officesentry.reports import schemes_cyber_essentials as ce
from officesentry.reports import schemes_forms as forms
from officesentry.reports import schemes_iasme as iasme
from officesentry.reports import schemes_iso27001 as iso
from officesentry.reports import schemes_uk_gdpr as gdpr
from officesentry.reports.schemes import FAIL, MANUAL, PARTLY, PASS, UNKNOWN
from officesentry.snapshot import TenantSnapshot
from tests import devicedata as dd
from tests import graphdata as gd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import USERS


def _assess(db, tenant_id, key="cyber-essentials", **kw):
    return schemes.assess(db, store.get_tenant(db, tenant_id), key, **kw)


def test_registered_schemes_name_real_checks_topics_and_questions():
    assert {"cyber-essentials", "cyber-essentials-plus"} <= set(schemes.SCHEMES)
    for s in schemes.SCHEMES.values():
        assert s.version and s.source and s.intro and s.themes
        for c in s.controls:
            assert c.title and c.requirement and c.scope, c.key
            # a certification's control names the question it answers, unless the numbers change between versions
            assert c.ref or not (s.strict and s.numbered), c.key
            assert set(c.rules + c.licensed + c.support) <= schemes.RULE_KEYS
            assert not c.topic or c.topic in evidence_answers.KEYS
    assert ce.CYBER_ESSENTIALS.strict and ce.CYBER_ESSENTIALS_PLUS.audit
    assert [k for k, _ in schemes.grouped()] == [
        "UK certification",
        "Insurance and supplier questionnaires",
        "Data protection",
        "Frameworks and benchmarks",
    ]
    assert not forms.INSURANCE.strict and forms.INSURANCE.questions == "insurance"
    assert not forms.SUPPLIER.strict and forms.SUPPLIER.questions == "supplier"


def test_register_refuses_a_bad_scheme():
    import pytest

    good = ce.THEMES
    with pytest.raises(ValueError, match="already exists"):
        schemes.register(schemes.Scheme("cyber-essentials", "x", "x", "x", "uk", "x", good))
    bad = (schemes.Theme("t", "T", "", (schemes.Control("c", "1", "T", "R", rules=("no_such_check",)),)),)
    with pytest.raises(ValueError, match="unknown checks"):
        schemes.register(schemes.Scheme("x", "x", "x", "x", "uk", "x", bad))
    empty = (schemes.Theme("t", "T", "", (schemes.Control("c", "1", "T", "R"),)),)
    with pytest.raises(ValueError, match="no checks and no topic"):
        schemes.register(schemes.Scheme("x", "x", "x", "x", "uk", "x", empty))
    assert "x" not in schemes.SCHEMES


def test_cyber_essentials_is_all_or_nothing(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=USERS + [gd.INFO_USER])
    r = _assess(db, alpha)
    by = r.by_key
    # One shared mailbox allows sign-in: a few accounts, but Cyber Essentials takes no "mostly", so a Fail.
    assert by["unique_accounts"].verdict == FAIL and "info@x.com" in " ".join(by["unique_accounts"].gaps)
    assert by["unique_accounts"].fix.startswith("Block sign-in")
    # MFA enforced for everyone but a named break-glass account passes, with the exception on record.
    assert by["mfa_admins"].verdict == PASS and "break-glass" in by["mfa_admins"].text
    assert by["mfa_admins"].control.autofail
    assert by["mfa_users"].figures and any("MFA" in label for label, _ in by["mfa_users"].figures)
    assert (
        by["supported_os"].verdict == FAIL and ("Windows computers out of support", "1") in by["supported_os"].figures
    )
    assert by["firewall_boundary"].verdict == MANUAL and "[" in by["firewall_boundary"].text
    assert by["passwords"].verdict == PASS and "Entra ID" in by["passwords"].text
    assert by["needed_accounts"].verdict == PARTLY  # a control the scheme judges less strictly
    assert by["m365_services"].text.startswith("Legacy authentication is allowed.")  # the gaps, when nothing passed
    assert r.headline.tone == "critical" and "to fix before applying" in r.headline.headline
    assert r.to_fix and r.to_fix == sorted(r.to_fix, key=lambda c: not c.control.autofail)
    assert r.sheet is not None and r.sheet.qset.key == "cyber-essentials"
    assert sum(r.counts.values()) == len(ce.CYBER_ESSENTIALS.controls)
    assert all(c.verdict in schemes.VERDICTS for c in r.controls)
    for t in r.themes:
        assert t.verdict in schemes.VERDICTS


def test_a_failing_check_gives_the_figures_and_the_fix(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=USERS + [gd.INFO_USER])
    r = _assess(db, alpha)
    failing = [c for c in r.controls if c.verdict == FAIL and c.control.rules]
    for c in failing:
        assert c.fix and c.fix_detail and c.gaps, c.control.key


def test_nothing_collected_is_not_collected(db, two_tenants):
    alpha, _ = two_tenants
    r = _assess(db, alpha)
    assert r.headline.label == "Not collected yet"
    assert all(c.verdict in (UNKNOWN, MANUAL) for c in r.controls)
    assert r.counts[UNKNOWN] > 0


def test_the_engineers_saved_answer_decides_the_verdict(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=USERS + [gd.INFO_USER])
    t = store.get_tenant(db, alpha)
    evidence_answers.set_override(
        db, alpha, "firewall_boundary", "Yes", "A Fortinet 60F firewall protects the office.", "Not known", "lead"
    )
    evidence_answers.set_override(db, alpha, "mfa_privileged", "Partly", "Two admins still to enrol.", "No", "lead")
    r = schemes.assess(db, t, "cyber-essentials")
    fw, mfa = r.by_key["firewall_boundary"], r.by_key["mfa_admins"]
    assert fw.verdict == PASS and fw.set_by == "your IT provider" and fw.text.startswith("A Fortinet")
    assert mfa.verdict == FAIL  # Partly is still a Fail for a certification
    strict_off = schemes.Scheme("tmp", "t", "t", "t", "uk", "t", ce.THEMES, strict=False)
    ctx = schemes.context(db, t)
    assert schemes.judge(ce.ACCESS.controls[-2], strict_off, ctx).verdict == PARTLY


def test_ce_plus_shares_the_controls_and_predicts_each_test(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=USERS + [gd.INFO_USER])
    r = _assess(db, alpha, "cyber-essentials-plus")
    assert [c.control.key for c in r.controls] == [c.key for c in ce.CYBER_ESSENTIALS.controls]
    for a in ce.CE_PLUS_TESTS:
        assert all(k in r.by_key for k in a.controls)


def test_an_earlier_day_is_judged_with_that_days_accepted_risks_and_licences(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    now = datetime.now(UTC)
    day = now - timedelta(days=60)
    iso = lambda when: when.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    db.execute("UPDATE runs SET finished_at = ?, started_at = ?", (iso(now - timedelta(days=90)),) * 2)
    t = store.get_tenant(db, alpha)
    rule = next(k for k, r in schemes.context(db, t, day, as_of=day).results.items() if r.status == "fail")

    def status(accepted_at, until=None, resolved_at=None):
        db.execute(
            "UPDATE findings SET accepted_by = 'jo', accepted_at = ?, accepted_until = ?, resolved_at = ?"
            " WHERE tenant_id = ? AND rule_key = ?",
            (iso(accepted_at), until and iso(until), resolved_at and iso(resolved_at), alpha, rule),
        )
        return schemes.context(db, t, day, as_of=day).results[rule].status

    assert status(now - timedelta(days=10)) == "fail"  # accepted since: a gap on that day
    assert status(now - timedelta(days=70)) == "accepted"
    assert status(now - timedelta(days=70), until=now - timedelta(days=65)) == "fail"  # its review date had passed
    assert status(now - timedelta(days=70), until=now - timedelta(days=30)) == "accepted"  # and has passed since
    assert status(now - timedelta(days=70), resolved_at=now - timedelta(days=5)) == "accepted"  # fixed since

    # A licence bought or lost since doesn't change what could be checked then.
    then = TenantSnapshot(db, t, day).capabilities
    store.set_capabilities(db, alpha, {k: not v for k, v in then.items()})
    t = store.get_tenant(db, alpha)
    assert TenantSnapshot(db, t, day).capabilities == then != TenantSnapshot(db, t).capabilities


def test_compare_shows_what_changed_since_an_earlier_day(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=USERS + [gd.INFO_USER])
    t = store.get_tenant(db, alpha)
    now = datetime.now(UTC)
    r = schemes.assess(db, t, "cyber-essentials", since=now - timedelta(days=365))
    assert r.since is not None and not r.since.available and "oldest data" in r.since.note
    # Pretend the first collection was a year ago, then collect again with the admin now covered by MFA.
    db.execute("UPDATE runs SET finished_at = ?, started_at = ?", ((now - timedelta(days=400)).isoformat(),) * 2)
    db.commit()
    seed_tenant(db, alpha, users=USERS)  # the info user (a guest admin) is gone
    r = schemes.assess(db, t, "cyber-essentials", since=now - timedelta(days=365))
    assert r.since.available and r.since.data_from
    assert sum(r.since.counts_then.values()) == len(r.controls)
    for c in r.since.changes:
        assert c.before != c.after


def test_assess_all_judges_every_scheme_once(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    results = schemes.assess_all(db, store.get_tenant(db, alpha))
    assert [r.scheme.key for r in results] == list(schemes.SCHEMES)


def test_forms_judge_gaps_as_partly_and_keep_the_forms_answers(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    r = _assess(db, alpha, "insurance")
    by = r.by_key
    assert by["legacy_auth"].verdict in (FAIL, PARTLY) and by["mfa_all"].figures  # judged, never strict
    assert by["backups"].verdict == MANUAL and "[" in by["backups"].text
    assert r.headline.label in ("Gaps to close", "Mostly in place") and "applying" not in r.headline.headline
    assert r.sheet is not None and r.sheet.qset.key == "insurance"
    supplier = _assess(db, alpha, "supplier")
    assert supplier.by_key["shared_accounts"].verdict in (PASS, FAIL, PARTLY)
    assert {c.control.topic for c in supplier.controls} >= {"policies", "data_location", "vulnerability_scanning"}


def test_old_links_land_on_the_scheme_pages(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    for query, scheme in (
        ("?set=insurance", "insurance"),
        ("?set=supplier", "supplier"),
        ("?set=cyber-essentials", "cyber-essentials"),
        ("?set=controls", "insurance"),
        ("?set=nope", "insurance"),
    ):
        resp = client.get(f"/tenants/{alpha}/evidence{query}")
        assert resp.status_code == 302 and resp.headers["Location"].endswith(f"/tenants/{alpha}/evidence/{scheme}")
    for ext in ("pdf", "xlsx", "txt", "csv"):
        resp = client.get(f"/tenants/{alpha}/evidence.{ext}?set=supplier")
        assert resp.status_code == 302 and resp.headers["Location"].endswith(f"/evidence/supplier.{ext}")
        assert client.get(f"/tenants/{bravo}/evidence.{ext}").status_code == 404
    assert client.get(f"/tenants/{alpha}/evidence.pdf").headers["Location"].endswith("/evidence/insurance.pdf")
    assert client.get(f"/tenants/{alpha}/evidence.doc").status_code == 404


def test_a_gap_summary_says_for_example_only_before_something_named():
    control = ce.THEMES[0].controls[0]
    named = schemes.ControlResult(control, FAIL, gaps=["2 accounts.", "  ann@x.example: no MFA."])
    named.named.add(named.gaps[1])
    assert named.gap_summary == "2 accounts. For example ann@x.example: no MFA."
    whole = schemes.ControlResult(control, FAIL, gaps=["Legacy sign-in allowed.", "  no enabled policy blocks it."])
    assert whole.gap_summary == "Legacy sign-in allowed. No enabled policy blocks it."
    assert schemes.ControlResult(control, FAIL, gaps=["Only this."]).gap_summary == "Only this."


def test_every_control_links_a_real_report():
    from officesentry.reports.data_reports import REPORTS

    for s in schemes.SCHEMES.values():
        for c in s.controls:
            assert not c.report or c.report in REPORTS, (s.key, c.key, c.report)


NEW = ("iasme-cyber-assurance", "iso-27001", "uk-gdpr", "cis-m365", "nist-csf", "soc2", "essential-eight", "hipaa")


@pytest.mark.parametrize("typed", ["hipaa", "soc 2", "iso 27001", "gdpr", "nist", "essential eight", "cis"])
def test_searching_for_a_scheme_finds_the_evidence_page(typed):
    from officesentry.reports import library

    (entry,) = [e for e in library.catalogue()[0].entries if e.key == "evidence"]
    assert typed in entry.search  # the Change report menu and the Reports page search these words


def test_frameworks_list_the_most_asked_for_first():
    found = dict(schemes.grouped())["Frameworks and benchmarks"]
    assert [s.key for s in found] == [
        "iso-27001",
        "cis-m365",
        "microsoft-baseline",
        "nist-csf",
        "soc2",
        "essential-eight",
    ]


def test_new_schemes_judge_what_microsoft_365_shows_and_ask_for_the_rest(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    assert iasme.CYBER_ASSURANCE.strict and not iasme.CYBER_ASSURANCE.numbered
    assert not iso.ISO_27001.strict and not gdpr.UK_GDPR.strict
    for key in NEW:
        r = _assess(db, alpha, key)
        assert all(c.verdict in schemes.VERDICTS for c in r.controls)
        judged = [c for c in r.controls if c.control.rules]
        assert judged and all(c.verdict in (PASS, FAIL, PARTLY, UNKNOWN) for c in judged), key
        # the processes Microsoft 365 can't see are left for the engineer, with text to complete
        outside = [c for c in r.controls if not c.control.rules and c.answer and c.answer.topic.outside]
        assert all(c.verdict == MANUAL and "[" in c.text for c in outside), key
        assert outside or key == "cis-m365", key
    iso_r = _assess(db, alpha, "iso-27001")
    assert iso_r.by_key["8_5"].figures  # MFA figures to quote
    assert _assess(db, alpha, "uk-gdpr").by_key["d1_breaches"].text.count("72 hours") == 1
    assert _assess(db, alpha, "uk-gdpr").by_key["dpia"].verdict == MANUAL
    cis = _assess(db, alpha, "cis-m365")
    assert all(c.verdict != MANUAL for c in cis.controls)  # a benchmark of settings: all judged from the data
    e8 = _assess(db, alpha, "essential-eight")
    assert e8.scheme.strict and [c.control.ref for c in e8.controls] == [str(n) for n in range(1, 9)]


def test_new_scheme_pages_and_downloads(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    login(client, "analyst")
    overview = client.get(f"/tenants/{alpha}/evidence").get_data(as_text=True)
    for key in NEW:
        assert schemes.SCHEMES[key].title in overview
    for key in NEW:
        page = client.get(f"/tenants/{alpha}/evidence/{key}")
        assert page.status_code == 200, key
        assert client.get(f"/tenants/{bravo}/evidence/{key}").status_code == 404
        for ext in ("docx", "txt", "xlsx", "csv"):
            assert client.get(f"/tenants/{alpha}/evidence/{key}.{ext}").status_code == 200, (key, ext)
    text = client.get(f"/tenants/{alpha}/evidence/iso-27001.txt").get_data(as_text=True)
    assert "8.5" in text and "Secure authentication" in text


def test_hipaa_says_which_safeguards_are_required_and_judges_the_technical_ones(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    assert [s.key for s in dict(schemes.grouped())["Data protection"]] == ["uk-gdpr", "hipaa"]
    scheme = schemes.SCHEMES["hipaa"]
    assert not scheme.strict  # an addressable specification can be met another way
    assert [t.key for t in scheme.themes] == ["administrative", "physical", "technical"]
    for c in scheme.controls:
        assert c.ref.startswith("164.3"), c.key
        assert c.requirement.endswith(" Required.") or "Addressable" in c.requirement, c.key
    r = _assess(db, alpha, "hipaa")
    technical = [c for c in r.controls if c.control.key in ("authentication", "audit_controls", "encryption_at_rest")]
    assert all(c.verdict in (PASS, FAIL, PARTLY, UNKNOWN) for c in technical)
    assert r.by_key["authentication"].figures  # MFA figures to quote
    assert r.by_key["training"].verdict == MANUAL


# -- What wasn't checked ---------------------------------------------------------------------------------------


def _ruled(key, status="pass", summary="Fine", absent=""):
    return checks.RuleResult(key, key.replace("_", " ").capitalize(), "Email", status, summary, "", [], [], absent)


def _judge(scheme, *results, strict=False):
    control = schemes.Control("c", "1", "Title", "What it asks", rules=tuple(r.key for r in results))
    ctx = schemes.Context({}, None, datetime.now(UTC), {r.key: r for r in results}, {}, None)
    return schemes.judge(control, replace(schemes.SCHEMES[scheme], strict=strict), ctx)


def test_a_control_isnt_met_while_a_check_it_rests_on_couldnt_run():
    ran = _ruled("mfa_enforced")
    missing = _ruled("smtp_auth", "unavailable", "Exchange data hasn't been collected yet")
    partly = _judge("nist-csf", ran, missing)
    assert partly.verdict == PARTLY and partly.gaps == [
        "Not checked: smtp auth (Exchange data hasn't been collected yet)."
    ]
    assert partly.fix == "Check by hand: smtp auth" and "couldn't check everything" in partly.fix_detail
    # A certification says pass or fail, so it's Not collected there.
    assert _judge("cyber-essentials", ran, missing, strict=True).verdict == UNKNOWN
    # Nothing to check isn't something left unchecked.
    none = _ruled("smtp_auth", "unavailable", "The tenant has no Exchange Online licence", "kept")
    assert _judge("nist-csf", ran, none).verdict == PASS
    assert _judge("cyber-essentials", ran, none, strict=True).verdict == PASS


def test_a_forms_control_never_says_partly_over_its_own_no():
    """Every check behind a question failing on a few accounts reads as Partly, but the answer to paste is No."""
    few = replace(
        _ruled("smtp_auth", "fail", "2 mailboxes allow it"),
        findings=[checks.Finding("low", "ann@x.com", "Allowed")],
    )
    control = schemes.Control("c", "1", "Title", "What it asks", rules=("smtp_auth",), topic="legacy_auth")

    def verdict(scheme, suggested, override=None):
        answer = evidence_answers.Answer("legacy_auth", "Is it off?", suggested, "Because", None, override)
        ctx = schemes.Context({}, None, datetime.now(UTC), {"smtp_auth": few}, {"legacy_auth": answer}, None)
        return schemes.judge(control, schemes.SCHEMES[scheme], ctx).verdict

    assert verdict("insurance", "No") == verdict("supplier", "No") == FAIL
    assert verdict("insurance", "Partly") == PARTLY
    # What an engineer saved is still what counts, and in a standard the answer is only part of the control.
    saved = evidence_answers.Override("Partly", "Two left", "lead", "2026-10-01T00:00:00Z", "No")
    assert verdict("insurance", "No", saved) == PARTLY
    assert verdict("iso-27001", "No") == PARTLY


def test_a_pack_never_says_something_isnt_read_when_a_report_shows_it():
    """Antivirus, app versions, Defender for Endpoint, Intune profiles and retention policies each have a report. Where
    the pack has no answer from them, it says where to look, and that not every client has them."""
    unanswered = [q for q in evidence_answers.QUESTIONS if q.outside or q in evidence_devices.QUESTIONS]
    told = {q.key: q.answer(None, {})[1] for q in unanswered if q.key != "backups"}
    told["backups"] = evidence_backups.UNREAD
    told.update((f"{s.key}:{c.key}", c.scope) for s in schemes.SCHEMES.values() for c in s.controls)
    for where, text in told.items():
        for wrong in (
            "read Microsoft Defender",
            "read anti-malware",
            "read device configuration",
            "read Microsoft 365 retention",
            "application versions",
            "report what's installed",
            "a permission the app doesn't hold",
        ):
            assert wrong not in text, where
    for key, report in {
        "anti_malware": "Laptop protection",
        "edr": "Software weaknesses",
        "software_supported": "Installed apps",
        "app_updates": "Software weaknesses",
        "software_firewall": "Intune policies",
        "device_lock": "Intune policies",
        "removable_media": "Intune policies",
        "data_retention": "Data protection",
    }.items():
        assert f"licences and permissions allow, the {report} report" in told[key], key
        assert report in {title for title, *_ in data_reports.REPORTS.values()}


def test_a_form_never_passes_encryption_nobody_checked(db, two_tenants, monkeypatch):
    """A client whose only enrolled computer is somebody's own: the other three checks behind the control pass on it."""
    alpha, _ = two_tenants
    own = {**dd.MANAGED_DEVICES[0], "managedDeviceOwnerType": "personal", "isEncrypted": False}
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [own])
    monkeypatch.setattr(dd, "ENTRA_DEVICES", [dd.ENTRA_DEVICES[0]])
    seed_tenant(db, alpha)
    insurance = _assess(db, alpha, "insurance").by_key["devices"]
    assert insurance.verdict == PARTLY
    assert len(insurance.gaps) == 1 and insurance.gaps[0].startswith(
        "Not checked: company computers are encrypted (No "
    )
    assert _assess(db, alpha, "supplier").by_key["devices_encrypted"].verdict == UNKNOWN


@pytest.mark.parametrize("absent", ["", "kept", "none"])
def test_no_scheme_passes_a_control_with_a_check_left_out(absent):
    """Every control of every scheme, with each of its checks unavailable in turn and the rest passing."""
    checked = 0
    for scheme in schemes.SCHEMES.values():
        for control in (c for c in scheme.controls if c.rules):
            for left_out in control.rules:
                results = {
                    r.key: checks.RuleResult(r.key, r.title, r.category, "pass", "Fine")
                    for r in checks.RULES
                    if r.key != left_out
                }
                rule = next(r for r in checks.RULES if r.key == left_out)
                if absent and rule.category in SERVICES:
                    continue  # no mailboxes or no SharePoint: nothing to check there
                results[left_out] = checks.RuleResult(
                    left_out, rule.title, rule.category, "unavailable", "Not read", absent=absent
                )
                ctx = schemes.Context({}, None, datetime.now(UTC), results, {}, None)
                assert schemes.judge(replace(control, figures=None), scheme, ctx).verdict != PASS, (
                    scheme.key,
                    control.key,
                    left_out,
                )
                checked += 1
    assert checked > 50


def test_a_check_the_client_has_the_licence_for_isnt_quietly_dropped():
    class Snap:
        def __init__(self, p2):
            self.capabilities = {"entra_p2": p2}

    control = schemes.Control(
        "c", "1", "Title", "What it asks", rules=("pending_guests",), licensed=("guest_access_reviews",)
    )
    results = {
        "pending_guests": _ruled("pending_guests"),
        "guest_access_reviews": _ruled("guest_access_reviews", "unavailable", "Waiting for the client to approve it"),
    }

    def verdict(p2):
        ctx = schemes.Context({}, Snap(p2), datetime.now(UTC), results, {}, None)
        return schemes.judge(control, schemes.SCHEMES["cis-m365"], ctx).verdict

    assert verdict(True) == verdict(None) == PARTLY
    assert verdict(False) == PASS  # not owned, so not marked down for it


def test_a_pass_on_data_that_was_partly_read_or_is_old_isnt_one(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    passed = [k for k, r in schemes.context(db, tenant).results.items() if r.status == "pass" and r.read]
    assert passed
    later = datetime.now(UTC) + timedelta(days=9)
    old = schemes.context(db, tenant, later).results
    assert not [k for k in passed if old[k].status == "pass"]
    assert "too long ago" in old[passed[0]].summary


def test_a_question_isnt_passed_on_old_data_either(db, two_tenants):
    """The form's MFA questions rest on an answer alone, with no check behind them."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    now = datetime.now(UTC)
    assert schemes.assess(db, tenant, "insurance", now).by_key["mfa_all"].verdict == PASS
    old = schemes.assess(db, tenant, "insurance", now + timedelta(days=9)).by_key["mfa_all"]
    assert old.verdict == UNKNOWN and "too long ago" in old.reason
