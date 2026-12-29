"""What evidence packs say about antivirus, supported software and updates (2.14): a problem that was seen is a gap,
what can't be seen is left for the engineer and never counted as fine, and a client's people read none of it unless
they were given the report it comes from."""

from datetime import UTC, datetime

import pytest

from officesentry import client_portal as portal
from officesentry import delivery, findings, store
from officesentry.reports import data_reports, evidence, evidence_answers, schemes
from officesentry.reports.evidence_base import NO, NOT_KNOWN, PARTLY, YES
from officesentry.reports.schemes import FAIL, MANUAL, PASS
from tests.conftest import login, make_user
from tests.test_newer_checks import LATE, OFF, OLD, computers, stored, weak, weaknesses

SOURCES = ("laptop-protection", "software-weaknesses")


@pytest.fixture
def alpha(db, two_tenants):
    return two_tenants[0]


def answer(db, tenant_id, key):
    return schemes.context(db, store.get_tenant(db, tenant_id)).answers[key]


def control(db, tenant_id, key, scheme="cyber-essentials", **kw):
    return schemes.assess(db, store.get_tenant(db, tenant_id), scheme, **kw).by_key[key]


def accept(db, tenant_id, rule_key, like="%") -> None:
    findings.sync(db, store.get_tenant(db, tenant_id))
    rows = db.execute(
        "SELECT id FROM findings WHERE tenant_id = ? AND rule_key = ? AND object_id LIKE ?", (tenant_id, rule_key, like)
    ).fetchall()
    assert rows
    for r in rows:
        findings.accept(db, r["id"], "admin", "Known", None)


def ending(name, status="EOS Software", **more) -> dict:
    return {"name": name, "status": status, "date": "2024-01-01", **more}


# -- Antivirus ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "states, suggested, why",
    [
        (({}, {}, {}), YES, "is on and up to date on all 3 Windows computers in Intune."),
        (({}, {}, LATE), YES, "is on and up to date on all 3 Windows computers in Intune."),  # a late scan isn't off
        ((OFF, {}, {}, OLD), PARTLY, "is off on 1 and out of date on 1 of 4 Windows computers in Intune."),
        (
            (OFF, {}, {}, None),
            PARTLY,
            "is off on 1 of 4 Windows computers in Intune. 1 more has no recent and complete",
        ),
        ((OLD, OLD), NO, "is out of date on 2 of 2 Windows computers in Intune."),
    ],
)
def test_antivirus_answered_from_every_windows_computer(db, alpha, states, suggested, why):
    computers(db, alpha, *states)
    a = answer(db, alpha, "anti_malware")
    assert a.suggested == suggested and f"Microsoft Defender Antivirus {why}" in a.why
    c = control(db, alpha, "anti_malware")
    assert c.verdict == (PASS if suggested == YES else FAIL)
    assert bool(c.fix) == (suggested != YES) and "Laptop protection" in c.control.fix


def test_computers_that_were_not_heard_from_are_left_to_the_engineer(db, alpha):
    computers(db, alpha, {}, {}, None)
    a = answer(db, alpha, "anti_malware")
    assert a.suggested == NOT_KNOWN and a.needs_input
    assert a.text == (
        "Microsoft Defender Antivirus is on and up to date on 2 of 3 Windows computers in Intune. "
        "[Say how the other 1 Windows computer and any servers are protected]."
    )
    c = control(db, alpha, "anti_malware")
    assert c.verdict == MANUAL and c.evidence[0].endswith("2 of 3 Windows computers in Intune.")


def test_phones_and_macs_stop_it_being_a_yes(db, alpha):
    computers(db, alpha, {}, {})
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    seen = {"accountEnabled": True, "approximateLastSignInDateTime": now}
    entra = [
        ("mac", {**seen, "displayName": "MAC-1", "deviceId": "mac", "operatingSystem": "MacOS"}),
        ("ph1", {**seen, "displayName": "Phone 1", "deviceId": "ph1", "operatingSystem": "iOS"}),
        ("ph2", {**seen, "displayName": "Phone 2", "deviceId": "ph2", "operatingSystem": "Android"}),
    ]
    pcs = [
        (f"pc{i}", {"deviceName": f"PC-{i}", "operatingSystem": "Windows", "lastSyncDateTime": now}) for i in range(2)
    ]
    status = ("intune_status", [("status", {"available": True})])
    stored(db, alpha, "devices", status, ("managed_device", pcs), ("entra_device", entra))
    a = answer(db, alpha, "anti_malware")
    assert a.needs_input and "on all 2 Windows computers in Intune" in a.text
    assert "1 computer not covered by this, 2 phones, tablets and other devices and any servers" in a.text


def test_defender_off_on_most_computers_asks_what_protects_them(db, alpha):
    computers(db, alpha, OFF, OFF, OFF, {})
    a = answer(db, alpha, "anti_malware")
    assert a.needs_input and "is off on 3 of 4 Windows computers" in a.why and "Say what protects them" in a.why
    assert a.text == a.topic.template
    assert control(db, alpha, "anti_malware").evidence[0].startswith("But: Microsoft Defender Antivirus is off on 3")


def test_an_accepted_risk_is_neither_a_gap_nor_protection(db, alpha):
    computers(db, alpha, OFF, {}, {})
    accept(db, alpha, "antivirus_on")
    a = answer(db, alpha, "anti_malware")
    assert a.needs_input and "is off on 1 of 3" in a.why
    computers(db, alpha, OFF, OLD, {}, {})
    a = answer(db, alpha, "anti_malware")
    assert a.suggested == PARTLY and "is out of date on 1 of 4" in a.why and "It's off on 1 more" in a.why
    computers(db, alpha, OLD, {}, {})
    accept(db, alpha, "antivirus_on")
    assert "on 2 of 3 Windows computers" in answer(db, alpha, "anti_malware").text


@pytest.mark.parametrize("state", ["failed", "unlicensed"])
def test_antivirus_that_was_not_read_is_not_answered(db, alpha, state):
    computers(db, alpha, {}, {}, parts={"antivirus": state})
    a = answer(db, alpha, "anti_malware")
    assert a.needs_input and a.text == a.topic.template and a.seen is None
    assert "the Laptop protection report shows" in a.why


# -- Software and updates --------------------------------------------------------------------------------------------


def test_software_past_its_support_date_is_a_gap(db, alpha):
    weaknesses(db, alpha, ending=[ending("office"), ending("reader")])
    a = answer(db, alpha, "software_supported")
    assert a.suggested == PARTLY
    assert a.why == "2 applications past their support date: Acme Office and Acme Reader."
    c = control(db, alpha, "supported_software")
    assert c.verdict == FAIL and c.control.report == "software-weaknesses" and c.fix


def test_nothing_past_its_support_date_still_leaves_licences_to_the_engineer(db, alpha):
    weaknesses(db, alpha, [weak("part", advice="Attention required")], ending=[ending("part", "EOS Version")])
    a = answer(db, alpha, "software_supported")
    assert a.needs_input and "It doesn't say what's licensed." in a.why
    assert "Parts of other programs that are: Acme Part." in a.why  # nobody can replace it, so it's no gap
    assert a.text.startswith(
        "Microsoft Defender for Endpoint lists no application past its support date on the 1 device"
    )
    assert "[browser and version]" in a.text
    assert control(db, alpha, "supported_software").verdict == MANUAL


def test_accepted_software_is_the_engineers_to_explain(db, alpha):
    weaknesses(db, alpha, ending=[ending("office")])
    accept(db, alpha, "software_supported")
    a = answer(db, alpha, "software_supported")
    assert a.needs_input and "1 application past support is accepted as a documented risk" in a.why
    windows = ending("windows_10", vendor="microsoft")  # a gap of its own doesn't make the accepted one go away
    weaknesses(db, alpha, ending=[ending("office"), windows])
    a = answer(db, alpha, "software_supported")
    assert a.needs_input and "accepted as a documented risk" in a.why and a.seen.worry
    weaknesses(db, alpha, ending=[ending("office"), ending("reader")])
    assert answer(db, alpha, "software_supported").why == "1 application past its support date: Acme Reader."


def test_windows_is_not_an_application(db, alpha):
    names = ("windows_10", "windows_11", "windows_server_2012_r2", "mac_os", "Linux")
    weaknesses(db, alpha, [weak("windows_11", every=5, critical=2)], ending=[ending(n) for n in names])
    a = answer(db, alpha, "software_supported")
    assert a.needs_input and "lists no application past its support date" in a.why
    assert "no application with a critical or high-risk weakness" in answer(db, alpha, "app_updates").why
    assert "1 piece of software" in answer(db, alpha, "patching_14_days").why
    weaknesses(db, alpha, ending=[ending("windows_admin_center")])
    assert answer(db, alpha, "software_supported").suggested == PARTLY


def test_a_list_cut_short_or_unclear_says_nothing_is_fine(db, alpha):
    weaknesses(db, alpha, ending=[ending("windows_10")], cut=["software"])
    a = answer(db, alpha, "software_supported")
    assert a.needs_input and a.seen is None and a.text == a.topic.template
    unclear = weak("maybe", every=5, critical=1, high=0, unfixed=1)
    waits = weak("known", every=5, critical=1, excepted=True)  # the client decided in Defender to live with it
    for found, cut in (([unclear], ()), ([waits], ()), ([], ["weaknesses"])):
        weaknesses(db, alpha, found, cut=cut)
        a = answer(db, alpha, "app_updates")
        assert a.needs_input and a.seen is None and "no application" not in a.why


def test_updates_are_listed_and_never_judged(db, alpha):
    found = [
        weak("chrome", every=9, critical=2, high=3, unfixed=1),
        weak("viewer", every=4, critical=1, high=0, unfixed=0, devices=["d1", "d2"]),
        weak("stuck", every=2, critical=1, high=1, unfixed=2),  # nothing to install
        weak("minor", every=5, critical=0, high=0),
        weak("part", every=5, critical=5, advice="Attention required"),
    ]
    weaknesses(db, alpha, found)
    said = " with a critical or high-risk weakness have an update waiting, on 2 devices: Acme Chrome and Acme Viewer."
    for key, scheme, name in (
        ("patching_14_days", "cyber-essentials", "os_updates_14_days"),
        ("app_updates", "cyber-essentials", "app_updates_14_days"),
        ("app_updates", "essential-eight", "patch_applications"),
        ("patching_14_days", "insurance", "patching_14_days"),
    ):
        a = answer(db, alpha, key)
        assert a.suggested == NOT_KNOWN and a.text == a.topic.template
        assert said in a.why and "Office Sentry can't see when an update was installed." in a.why
        c = control(db, alpha, name, scheme)
        what = "2 applications" if key == "app_updates" else "2 pieces of software"
        assert c.verdict == MANUAL and f"But: {what}{said}" in c.evidence
    weaknesses(db, alpha, found, cut=["weaknesses"])
    assert "At least 2 applications" in answer(db, alpha, "app_updates").why


def test_no_update_waiting_is_not_a_yes(db, alpha):
    weaknesses(db, alpha)
    a = answer(db, alpha, "app_updates")
    assert a.needs_input and "shows no application with a critical" in a.why and a.text == a.topic.template
    weaknesses(db, alpha, weaknesses="waiting")
    a = answer(db, alpha, "app_updates")
    assert a.needs_input and a.seen is None and "approve read-only access" in a.why


# -- Who reads them ---------------------------------------------------------------------------------------------------

SECRETS = ("Acme Office", "Acme Chrome", "is off on 1", "1 application past", "an update waiting, on")


def found_out(db, tenant_id) -> None:
    computers(db, tenant_id, OFF, {}, {})
    weaknesses(db, tenant_id, [weak("chrome", every=9, critical=2)], ending=[ending("office")])


def test_a_client_reads_them_only_with_the_reports_they_come_from(app, db, alpha):
    found_out(db, alpha)
    make_user(db, "jo", role="client", tenants=[alpha])
    make_user(db, "admin")
    base = f"/tenants/{alpha}/evidence"
    pages = [f"{base}/{s}{ext}" for s in ("cyber-essentials", "insurance") for ext in ("", ".txt", ".csv")]

    people = {name: app.test_client() for name in ("jo", "admin")}
    for name, browser in people.items():
        login(browser, name)

    def told(who) -> list[str]:
        text = "".join(people[who].get(p).text for p in [*pages, f"{base}/cyber-essentials?since=1m"])
        assert "Anti-malware on every computer" in text
        return [s for s in SECRETS if s in text]

    everything = portal.Choice(portal.EVERYTHING.pages, frozenset(), None)
    portal.save(db, everything, "admin", alpha)
    assert told("jo") == []
    assert {"Acme Office", "Acme Chrome", "is off on 1"} <= set(told("admin"))
    people["admin"].post(f"/tenants/{alpha}/client-portal/preview")  # the client's own view, for staff
    assert told("admin") == []
    people["admin"].post("/client-portal/exit")
    portal.save(db, portal.Choice(portal.EVERYTHING.pages, frozenset({"software-weaknesses"}), None), "admin", alpha)
    now = told("jo")
    assert "Acme Office" in now and "Acme Chrome" in now and "is off on 1" not in now


def test_the_evidence_page_counts_nothing_a_client_is_not_told(client, db, alpha):
    found_out(db, alpha)
    portal.save(db, portal.Choice(portal.EVERYTHING.pages, frozenset(), None), "admin", alpha)
    tenant = store.get_tenant(db, alpha)
    full = {r.scheme.key: r.counts[FAIL] for r in schemes.assess_all(db, tenant)}
    held = {
        r.scheme.key: r.counts[FAIL]
        for r in schemes.assess_all(db, tenant, held_back=portal.checks_held_back(db, alpha))
    }
    assert full["cyber-essentials"] == held["cyber-essentials"] + 2


def test_what_is_sent_leaves_them_out_too(app, db, alpha, monkeypatch):
    found_out(db, alpha)
    portal.save(db, portal.Choice(portal.EVERYTHING.pages, frozenset(), None), "admin", alpha)
    tenant, kept = store.get_tenant(db, alpha), []
    monkeypatch.setattr(delivery, "_pdf", lambda app, template, *a, **kw: kept.append(kw["r"]) or b"")
    delivery._attachments(app, db, tenant, ["evidence"], False, datetime.now(UTC))
    (sent,) = kept
    assert sent.scheme.key == "insurance" and sent.by_key["patching_14_days"].verdict == MANUAL
    assert not any(s in " ".join([c.text, *c.evidence, *c.gaps]) for c in sent.controls for s in SECRETS)
    assert not any(s in row.answer.why for _, rows in sent.sheet.parts for row in rows for s in SECRETS)
    pack = evidence.build(db, tenant, held_back=portal.checks_held_back(db, alpha))
    assert not any(s in a.why + a.text for a in pack.answers for s in SECRETS)
    assert any("Acme Office" in a.why for a in evidence.build(db, tenant).answers)


def test_every_control_about_them_leads_to_its_report():
    for s in schemes.SCHEMES.values():
        for c in s.controls:
            if c.topic in ("anti_malware", "software_supported"):
                assert c.report in SOURCES and c.report in data_reports.REPORTS and c.fix, f"{s.key}:{c.key}"
            elif c.topic in ("app_updates", "patching_14_days"):
                assert c.report == "software-weaknesses" and "When an update was installed" in c.scope


def test_a_copy_that_leaves_something_out_says_so_and_never_that_all_is_well(app, db, alpha):
    tenant, held = store.get_tenant(db, alpha), portal.checks_held_back
    portal.save(db, portal.Choice(portal.EVERYTHING.pages, frozenset(), None), "admin", alpha)

    def copy(scheme="cyber-essentials"):
        return schemes.assess(db, tenant, scheme, held_back=held(db, alpha))

    before = copy()  # nothing collected yet: it reads the same as when there's a problem, so it hints at neither
    found_out(db, alpha)
    r, full = copy(), schemes.assess(db, tenant, "cyber-essentials")
    assert r.left_out == before.left_out == schemes.left_out_for(r.scheme, held(db, alpha)) > 0
    assert full.left_out == 0 and full.headline.detail == ""
    said = [c for c in r.controls if any("This copy leaves out" in e for e in c.evidence)]
    assert len(said) == r.left_out and all(c.verdict == MANUAL for c in said)
    assert f"leaves out what the data shows for {r.left_out} controls. " in r.headline.detail
    assert [c.text for c in before.controls if c.answer and c.answer.left_out] == [
        c.text for c in r.controls if c.answer and c.answer.left_out
    ]
    for theme in r.themes:  # as if nothing else were wrong
        theme.controls = [c for c in theme.controls if c.verdict == MANUAL]
    r.themes[0].controls.append(schemes.ControlResult(said[0].control, PASS))
    assert (r.headline.label, r.headline.tone) == ("Not a full copy", "info") and "leaves out" in r.headline.detail
    pack = evidence.build(db, tenant, held_back=held(db, alpha))
    assert sum("This copy leaves out" in a.why for a in pack.answers) >= 2
    make_user(db, "jo", role="client", tenants=[alpha])
    jo = app.test_client()
    login(jo, "jo")
    for ext in ("", ".txt", ".csv"):
        page = jo.get(f"/tenants/{alpha}/evidence/cyber-essentials{ext}").text
        assert "This copy leaves out what the Microsoft 365 data shows here" in page, ext
        assert ext == ".csv" or r.headline.detail in page, ext
    assert r.headline.detail in jo.get(f"/tenants/{alpha}/evidence").text


def test_what_the_engineer_saved_is_in_every_copy(db, alpha):
    found_out(db, alpha)
    portal.save(db, portal.Choice(portal.EVERYTHING.pages, frozenset(), None), "admin", alpha)
    evidence_answers.set_override(db, alpha, "anti_malware", YES, "Another product covers it.", PARTLY, "admin")
    c = control(db, alpha, "anti_malware", held_back=portal.checks_held_back(db, alpha))
    assert c.verdict == PASS and "Another product covers it." in c.text


def entra(db, tenant_id, *more, truncated=False) -> None:
    """The computers Intune manages, with these devices beside them in Entra ID."""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    run = db.execute(
        "SELECT id FROM runs WHERE tenant_id = ? AND collector = 'devices' ORDER BY id DESC", (tenant_id,)
    ).fetchone()["id"]
    device = {"accountEnabled": True, "approximateLastSignInDateTime": now}
    store.add_objects(db, run, "entra_device", [(f"x{i}", {**device, **d}) for i, d in enumerate(more)])
    db.execute("UPDATE runs SET truncated = ? WHERE id = ?", (truncated, run))
    db.commit()


def test_servers_and_a_list_cut_short_stop_it_being_a_yes(db, alpha):
    computers(db, alpha, {}, {})
    assert control(db, alpha, "anti_malware").verdict == PASS
    entra(db, alpha, {"operatingSystem": "Windows Server"})
    a = answer(db, alpha, "anti_malware")
    assert control(db, alpha, "anti_malware").verdict == MANUAL and "1 server" in a.why
    computers(db, alpha, {}, {})
    entra(db, alpha, truncated=True)
    a = answer(db, alpha, "anti_malware")
    assert a.suggested == NOT_KNOWN and "devices beyond those Office Sentry reads at once" in a.why


def test_a_late_scan_does_not_make_an_unclear_report_a_good_one(db, alpha):
    computers(db, alpha, {}, LATE, {**LATE, "realTime": None})
    a = answer(db, alpha, "anti_malware")
    assert a.suggested == NOT_KNOWN and "2 of 3 Windows computers" in a.why
