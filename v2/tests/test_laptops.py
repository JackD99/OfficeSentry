"""Laptop replacement plan and Laptop protection (2.10): the collector, both reports, and the price they use. Graph is
simulated at the HTTP level (``tests.seed``, ``tests.laptopdata``). Whatever Microsoft doesn't say must show as not
known, never as zero or as fine."""

from datetime import UTC, date, datetime

import pytest

from officesentry import laptops, store
from officesentry.reports import data_reports, month_changes, rollups
from officesentry.web.filters import NO_ROUTE, run_error
from tests import devicedata as dd
from tests import laptopdata as lap
from tests.conftest import login, make_user
from tests.devicedata import days_ago
from tests.seed import seed_tenant

ERROR = (500, {"error": {"code": "InternalServerError", "message": "x"}})
REFUSED = (403, {"error": {"code": "Forbidden", "message": "x"}})
PLAN, BUDGET, EVERY, FOUND = "Every laptop", "Budget", "Every computer", "Threats found"
ENDPOINTS = {
    "v1.0 /deviceManagement/managedDevices",
    "v1.0 /deviceManagement/managedDevices/{id}/windowsProtectionState",
    "v1.0 /deviceManagement/managedDevices/{id}/windowsProtectionState/detectedMalwareState",
    "v1.0 /deviceManagement/userExperienceAnalyticsDevicePerformance",
    "beta /deviceManagement/userExperienceAnalyticsWorkFromAnywhereMetrics/{id}/metricDevices",
}


def pc(id_, name, enrolled=100, seen=1, model="Latitude 7450", os="Windows", version="10.0.26200.6584", **fields):
    return {
        "id": id_,
        "deviceName": name,
        "operatingSystem": os,
        "osVersion": version,
        "complianceState": "compliant",
        "isEncrypted": True,
        "lastSyncDateTime": days_ago(seen),
        "enrolledDateTime": days_ago(enrolled) if enrolled is not None else "0001-01-01T00:00:00Z",
        "userPrincipalName": "ann@x.com",
        "managedDeviceOwnerType": "company",
        "manufacturer": "Dell",
        "model": model,
        "azureADDeviceId": f"aad-{id_}",
        **fields,
    }


def _report(db, tenant_id, key):
    return data_reports.build(db, store.get_tenant(db, tenant_id), key, datetime.now(UTC))


def plan(db, tenant_id):
    return _report(db, tenant_id, "laptop-replacement")


def protection(db, tenant_id):
    return _report(db, tenant_id, "laptop-protection")


def table(report, title) -> dict[str, dict]:
    section = next(s for s in report.sections if s.title == title)
    return {str(row[0]): dict(zip(section.columns, row, strict=True)) for row in section.rows}


def tiles(report) -> dict:
    return {t.label: t.value for t in report.tiles}


def _run(db, tenant_id):
    return db.execute(
        "SELECT * FROM runs WHERE tenant_id = ? AND collector = 'device_health' ORDER BY id DESC LIMIT 1", (tenant_id,)
    ).fetchone()


def set_price(db, price="850", years=None):
    for key, value in ((laptops.PRICE_KEY, price), (laptops.YEARS_KEY, years)):
        if value:
            db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))


def use(monkeypatch, *computers):
    monkeypatch.setattr(dd, "MANAGED_DEVICES", list(computers))


# -- Collector ---------------------------------------------------------------------------------------


def test_collects_with_the_permission_already_held(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    run = _run(db, alpha)
    assert run["status"] == "succeeded"
    asked = {r["endpoint"] for r in db.execute("SELECT endpoint FROM run_requests WHERE run_id = ?", (run["id"],))}
    assert asked == ENDPOINTS
    # Only Windows PCs are asked about, so not the iPhone.
    assert {o["_id"] for o in store.run_objects(db, run["id"], "antivirus_state")} == {"md1", "md2"}


def test_no_licence_asks_nothing(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=[])
    run = _run(db, alpha)
    assert run["requests"] in (0, None)
    for report in (plan(db, alpha), protection(db, alpha)):
        assert "which this tenant doesn't have" in report.unavailable and not report.sections and not report.tiles


def test_a_state_inside_value_reads_the_same(db, two_tenants):
    """Microsoft's page shows the state wrapped in "value"; other single objects come bare."""
    alpha, _ = two_tenants
    states = {"md1": {"value": lap.antivirus("md1")}, "md2": lap.antivirus("md2")}
    seed_tenant(db, alpha, laptops_kw={"antivirus": states, "threats": []})
    assert tiles(protection(db, alpha)) == {"Protected": 2, "Computers needing attention": 0, "Threats to deal with": 0}


# -- Replacement plan --------------------------------------------------------------------------------


def test_replacement_plan(client, db, two_tenants):
    alpha, _ = two_tenants
    set_price(db)
    seed_tenant(db, alpha)
    report = plan(db, alpha)
    assert report.unavailable is None and report.notes == []
    assert tiles(report) == {"Replace now": 1, "Within 12 months": 0, "Budget, next 12 months": 850.0}
    rows = table(report, PLAN)
    assert list(rows) == ["LAPTOP-BOB", "LAPTOP-ANN"]
    bob, ann = rows["LAPTOP-BOB"], rows["LAPTOP-ANN"]
    assert (bob["Replace"], bob["Windows 11"], bob["Serial number"]) == ("Now", "Can't upgrade", "5CD8291KTR")
    assert bob["Why"] == "Can't run Windows 11: processor too old, no TPM 2.0 security chip"
    assert list(bob["Problems"].parts) == [
        "Windows no longer supported",
        "Hard disk instead of an SSD",
        "Keeps crashing",
        "Slow to start",
        "Storage nearly full",
    ]
    assert (ann["Replace"], ann["Windows 11"], ann["Problems"], ann["Start-up"]) == (
        "In 3 to 4 years",
        "Runs it",
        "",
        "35 s",
    )
    assert [str(c) for c in table(report, BUDGET)["Now"].values()] == ["Now", "1", "£850.00"]
    assert "counts from the day a laptop was enrolled" in next(s for s in report.sections if s.title == PLAN).intro

    make_user(db, "admin")
    login(client, "admin")
    for key in ("laptop-replacement", "laptop-protection"):
        for ext in ("", ".csv", ".xlsx"):
            assert client.get(f"/tenants/{alpha}/data/{key}{ext}").status_code == 200


def test_no_price_leaves_the_cost_out(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = plan(db, alpha)
    assert "Budget, next 12 months" not in tiles(report)
    assert next(s for s in report.sections if s.title == BUDGET).columns == ["Replace", "Laptops"]
    assert "£" not in str(report)
    assert any("no price per laptop is set" in n for n in report.notes)


def test_age_decides_when_and_no_age_is_never_fine(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    set_price(db, "1000")
    use(
        monkeypatch,
        pc("a", "FIVE-YEARS", enrolled=5 * 366),
        pc("b", "NEARLY-FOUR", enrolled=1300),
        pc("c", "TWO-YEARS", enrolled=800),
        pc("d", "NO-DATE", enrolled=None),
        pc("e", "GONE-QUIET", enrolled=5 * 366, seen=200),
    )
    seed_tenant(db, alpha, laptops_kw={"readiness": [], "performance": []})
    report = plan(db, alpha)
    assert {name: row["Replace"] for name, row in table(report, PLAN).items()} == {
        "FIVE-YEARS": "Now",
        "NEARLY-FOUR": "Within 12 months",
        "TWO-YEARS": "In 1 to 2 years",
        "NO-DATE": "Age not known",
        "GONE-QUIET": "Not seen lately",
    }
    # The two nobody can plan for are counted apart, and never put in the budget.
    assert tiles(report) == {
        "Replace now": 1,
        "Within 12 months": 1,
        "Budget, next 12 months": 2000.0,
        "Can't be planned yet": 2,
    }
    budget = table(report, BUDGET)
    assert budget["Age not known"]["Cost"] == budget["Not seen lately"]["Cost"] == "Not planned"

    set_price(db, "1000", years="3")
    assert table(plan(db, alpha), PLAN)["NEARLY-FOUR"]["Replace"] == "Now"


def test_endpoint_analytics_not_collecting_is_said_not_guessed(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, laptops_kw={"readiness": [], "performance": []})
    assert _run(db, alpha)["status"] == "succeeded"
    report = plan(db, alpha)
    assert report.parts == {"readiness": "empty", "performance": "empty"}
    bob = table(report, PLAN)["LAPTOP-BOB"]
    assert bob["Replace"] == "In 1 to 2 years" and bob["Windows 11"] == "Not known"
    assert "Whether it can run Windows 11 isn't known" in bob["Why"]
    assert {bob[c] for c in ("Start-up", "Blue screens, 30 days")} == {"Not known"}
    assert report.notes[0].startswith("Endpoint analytics has no data for this client, so whether each laptop can run")


def test_endpoint_analytics_off_is_no_failure(db, two_tenants):
    """With it off Microsoft may not know the metric: nothing to retry or look into, so the collection isn't partial
    and reports don't say something could be missing."""
    alpha, _ = two_tenants
    refused = {lap.READINESS_URL: (404, {"error": {"code": "ResourceNotFound", "message": "x"}})}
    seed_tenant(db, alpha, laptops_kw={"performance": [], "status": refused})
    assert store.latest_run(db, alpha, "device_health")["status"] == "succeeded"
    report = data_reports.build(db, store.get_tenant(db, alpha), "laptop-replacement")
    assert report.parts == {"readiness": "empty", "performance": "empty"}
    assert not any("couldn't be read" in n for n in report.notes)
    # The same answer when it's on, or no answer at all, is a failure.
    for kw in ({"status": refused}, {"performance": [], "status": {lap.READINESS_URL: ERROR}}):
        seed_tenant(db, alpha, laptops_kw=kw)
        assert store.latest_run(db, alpha, "device_health")["status"] == "partial"


def test_readiness_microsoft_doesnt_offer_is_said_and_isnt_an_error(db, two_tenants):
    alpha, _ = two_tenants
    no = lap.no_route("userExperienceAnalyticsWorkFromAnywhereMetrics('allDevices')/metricDevices")
    seed_tenant(db, alpha, laptops_kw={"status": {lap.READINESS_URL: no}})
    assert _run(db, alpha)["status"] == "succeeded"
    report = plan(db, alpha)
    assert report.parts == {"readiness": "not offered", "performance": "read"}
    assert table(report, PLAN)["LAPTOP-BOB"]["Windows 11"] == "Not known"
    assert any("so whether each laptop can run Windows 11 isn't known here" in n for n in report.notes)


@pytest.mark.parametrize("answer", [ERROR, REFUSED])
def test_endpoint_analytics_failing_is_said(db, two_tenants, answer):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, laptops_kw={"status": {lap.READINESS_URL: answer, lap.PERFORMANCE_URL: answer}})
    assert _run(db, alpha)["status"] == "partial"
    report = plan(db, alpha)
    assert report.notes[0].startswith("Endpoint analytics couldn't be read")
    assert table(report, PLAN)["LAPTOP-BOB"]["Windows 11"] == "Not known"


def test_a_windows_11_check_that_can_be_fixed_doesnt_condemn_a_laptop(db, two_tenants):
    alpha, _ = two_tenants
    ready = [lap.readiness("md2", "LAPTOP-BOB", "notCapable", "storage", "secureBoot")]
    seed_tenant(db, alpha, laptops_kw={"readiness": ready})
    bob = table(plan(db, alpha), PLAN)["LAPTOP-BOB"]
    assert bob["Replace"] == "In 1 to 2 years" and "Fails a Windows 11 check" in bob["Problems"].parts
    assert bob["Why"].endswith("which may be fixable: Secure Boot not available, not enough storage")


def test_only_company_laptops_are_planned(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    use(
        monkeypatch,
        pc("a", "LAPTOP"),
        pc("b", "LENOVO", model="20XW004AUK"),
        pc("c", "DESK", model="OptiPlex 7010"),
        pc("d", "OWN", managedDeviceOwnerType="personal"),
        pc("e", "VM", manufacturer="Microsoft Corporation", model="Virtual Machine"),
        pc("f", "SERVER", os="Windows Server", version="10.0.20348.1"),
        pc("g", "MAC", os="macOS", version="15.6", model="MacBook Pro"),
    )
    seed_tenant(db, alpha)
    report = plan(db, alpha)
    assert set(table(report, PLAN)) == {"LAPTOP", "LENOVO", "MAC"}
    assert "Not in this plan: 1 desktop, 1 personal computer and 1 virtual computer." in report.notes
    assert any(
        n.startswith("1 computer is counted as a laptop though its model name can't confirm it") for n in report.notes
    )
    assert table(report, PLAN)["MAC"]["Windows 11"] == "Not a Windows PC"


@pytest.mark.parametrize(
    "model,kind",
    [
        ("Latitude 7450", "Laptop"),
        ("MacBook Pro (14-inch)", "Laptop"),
        ("HP ZBook Fury 16 G9 Mobile Workstation PC", "Laptop"),
        ("Surface Pro 9", "Laptop"),
        ("OptiPlex 7010", "Desktop"),
        ("Mac mini", "Desktop"),
        ("Mac Pro", "Desktop"),
        ("HP Z2 Tower G9 Workstation Desktop PC", "Desktop"),
        ("20XW004AUK", "Not known"),
        ("", "Not known"),
    ],
)
def test_laptop_or_desktop(model, kind):
    assert laptops.kind({"model": model}) == kind


def test_analytics_match_by_name_only_when_one_computer_has_it():
    computers = [
        {"_id": "a", "deviceName": "ONE"},
        {"_id": "b", "deviceName": "TWIN"},
        {"_id": "c", "deviceName": "TWIN"},
    ]
    rows = [{"_id": "x1", "name": "one"}, {"_id": "x2", "name": "TWIN"}, {"_id": "C", "name": "TWIN"}]
    assert {k: v["_id"] for k, v in laptops.by_device(rows, computers).items()} == {"a": "x1", "c": "C"}


def test_numbers_microsoft_doesnt_have_are_not_zero():
    assert laptops.crashes({"blueScreens": -1, "health": "meetingGoals"}) is None
    assert laptops.crashes({"blueScreens": 0, "health": "insufficientData"}) is None
    assert laptops.crashes({"blueScreens": 0, "health": "meetingGoals"}) == 0
    assert laptops.start_seconds({"bootMs": 0, "loginMs": 9000}) is None
    assert laptops.storage({"totalStorageSpaceInBytes": 100, "freeStorageSpaceInBytes": 0}) is None


def test_enrolled_on_a_leap_day():
    assert laptops.due_on(date(2024, 2, 29), 3) == date(2027, 2, 28)


# -- Protection --------------------------------------------------------------------------------------


def test_laptop_protection(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = protection(db, alpha)
    assert report.unavailable is None and report.notes == []
    assert tiles(report) == {"Protected": 1, "Computers needing attention": 1, "Threats to deal with": 1}
    rows = table(report, EVERY)
    assert list(rows) == ["LAPTOP-BOB", "LAPTOP-ANN"]
    assert rows["LAPTOP-BOB"]["Protection"] == "Threat to deal with" and rows["LAPTOP-BOB"]["Up to date"] == "No"
    assert rows["LAPTOP-ANN"]["Protection"] == "Protected"
    assert rows["LAPTOP-ANN"]["Last full scan"] == "None recorded"
    assert rows["LAPTOP-ANN"]["Full scan overdue"] == "Yes"  # and still Protected: Microsoft recommends quick scans
    # The threat on a computer that has left Intune isn't listed.
    found = table(report, FOUND)
    assert {name: str(r["What happened"]) for name, r in found.items()} == {
        "LAPTOP-BOB": "Couldn't be removed",
        "LAPTOP-ANN": "Quarantined",
    }
    assert found["LAPTOP-ANN"]["Kind"] == "Unwanted software"


@pytest.mark.parametrize(
    "fields,state",
    [
        ({}, "Protected"),
        ({"malwareProtectionEnabled": False}, "Defender is off"),
        ({"realTimeProtectionEnabled": False}, "Defender is off"),
        ({"productStatus": "serviceNotRunning"}, "Defender is off"),
        ({"signatureUpdateOverdue": True}, "Out of date"),
        ({"productStatus": "noFullScanHappenedForSpecifiedPeriod,platformOutOfDate"}, "Out of date"),
        ({"quickScanOverdue": True}, "Scan overdue"),
        ({"deviceState": "rebootPending"}, "Clean-up not finished"),
        ({"malwareProtectionEnabled": None}, "Not known"),
        ({"signatureUpdateOverdue": None}, "Not known"),
        ({"quickScanOverdue": None}, "Not known"),
        ({"lastReportedDateTime": days_ago(45)}, "Not known"),
    ],
)
def test_protected_takes_every_answer(db, two_tenants, monkeypatch, fields, state):
    alpha, _ = two_tenants
    use(monkeypatch, pc("a", "ONE"))
    seed_tenant(db, alpha, laptops_kw={"antivirus": {"a": lap.antivirus("a", **fields)}, "threats": []})
    report = protection(db, alpha)
    assert table(report, EVERY)["ONE"]["Protection"] == state
    assert tiles(report)["Protected"] == (state == "Protected")
    assert any("Another antivirus product may be protecting" in n for n in report.notes) == (state == "Defender is off")


@pytest.mark.parametrize(("overdue", "says"), [(True, "Yes"), (False, "No"), (None, "Not known")])
def test_says_whether_a_full_scan_is_overdue(db, two_tenants, monkeypatch, overdue, says):
    alpha, _ = two_tenants
    use(monkeypatch, pc("a", "ONE"))
    seed_tenant(db, alpha, laptops_kw={"antivirus": {"a": lap.antivirus("a", fullScanOverdue=overdue)}, "threats": []})
    assert table(protection(db, alpha), EVERY)["ONE"]["Full scan overdue"] == says


def test_no_reports_at_all_isnt_a_clean_bill_of_health(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, laptops_kw={"antivirus": {}, "threats": []})
    assert _run(db, alpha)["status"] == "succeeded"
    report = protection(db, alpha)
    assert tiles(report) == {
        "Protected": 0,
        "Computers needing attention": 0,
        "Not known": 2,
        "Threats to deal with": "Not known",
    }
    assert {r["Protection"] for r in table(report, EVERY).values()} == {"Not known"}


def test_antivirus_that_cant_be_read_is_said(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, laptops_kw={"antivirus": {"md1": REFUSED, "md2": REFUSED}})
    assert _run(db, alpha)["status"] == "partial"
    report = protection(db, alpha)
    assert tiles(report) == {"Threats to deal with": 1} and [s.title for s in report.sections] == [FOUND]
    assert report.notes[0].startswith("Whether antivirus is on isn't known")

    seed_tenant(db, bravo, laptops_kw={"antivirus": {**lap.ANTIVIRUS, "md2": ERROR}})
    report = protection(db, bravo)
    assert "Antivirus state couldn't be read for 1 computer last time." in report.notes
    assert tiles(report)["Protected"] == 1


@pytest.mark.parametrize(
    "broken,status,part",
    [
        ({"malware": {"md1": ERROR, "md2": ERROR}}, "partial", "failed"),
        ({"malware": {"md1": REFUSED}}, "partial", "failed"),
        ({"malware": {"md1": None, "md2": None}}, "succeeded", "failed"),
        ({"refused": ("v1.0", "beta")}, "succeeded", "not offered"),
    ],
)
def test_threats_that_cant_be_read_are_not_known(db, two_tenants, broken, status, part):
    """Nobody can fix an address Microsoft doesn't have, so the report says so and the collection isn't an error."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha, laptops_kw=broken)
    assert _run(db, alpha)["status"] == status
    report = protection(db, alpha)
    assert report.parts["threats"] == part
    assert tiles(report)["Threats to deal with"] == "Not known" and [s.title for s in report.sections] == [EVERY]
    assert any("aren't known" in n for n in report.notes)


def test_threats_are_read_from_beta_when_v1_has_no_address(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, laptops_kw={"refused": ("v1.0",)})
    run = _run(db, alpha)
    assert run["status"] == "succeeded" and tiles(protection(db, alpha))["Threats to deal with"] == 1
    asked = {
        r["endpoint"].split(" ")[0]: r["calls"]
        for r in db.execute("SELECT * FROM run_requests WHERE run_id = ? AND endpoint LIKE '%Malware%'", (run["id"],))
    }
    assert asked == {"v1.0": 1, "beta": 2}  # v1.0 isn't asked again for the second computer


def test_threats_read_for_some_computers_say_there_may_be_more(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, laptops_kw={"malware": {"md1": ERROR}})
    report = protection(db, alpha)
    tile = next(t for t in report.tiles if t.label == "Threats to deal with")
    assert (tile.value, tile.foot) == (1, "Couldn't be read for 1 computer, so there may be more")
    assert report.parts["threats"] == "partial" and list(table(report, FOUND)) == ["LAPTOP-BOB"]
    # The one that wasn't read is the one with the threat: nothing found isn't none.
    seed_tenant(db, bravo, laptops_kw={"malware": {"md2": ERROR}})
    report = protection(db, bravo)
    assert tiles(report)["Threats to deal with"] == "Not known"
    assert any("there may be threats that aren't listed here" in n for n in report.notes)


def test_microsofts_message_is_under_a_plain_sentence(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    raw = lap.no_route("windowsMalwareInformation('1')/deviceMalwareStates")[1]["error"]["message"]
    text = f"Couldn't read which computers a threat was on: {raw}; Couldn't read apps: Too busy"
    assert (
        run_error(text)
        == f"Couldn't read which computers a threat was on: {NO_ROUTE[:-1]}; Couldn't read apps: Too busy"
    )
    run = _run(db, alpha)["id"]
    db.execute("UPDATE runs SET status = 'partial', error = ? WHERE id = ?", (text, run))
    make_user(db, "admin")
    login(client, "admin")
    for page in (f"/tenants/{alpha}/collection", f"/runs/{run}"):
        body = client.get(page).get_data(as_text=True)
        assert "There&#39;s nothing for you to fix" in body
        assert body.count("No OData route") == 1 and "<summary>Microsoft&#39;s message</summary>" in body.replace(
            "Microsoft's", "Microsoft&#39;s"
        )


def test_macs_are_named_as_not_covered(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    use(monkeypatch, pc("a", "ONE"), pc("m", "MAC", os="macOS", version="15.6", model="MacBook Air"))
    seed_tenant(db, alpha, laptops_kw={"antivirus": {"a": lap.antivirus("a")}, "threats": []})
    report = protection(db, alpha)
    assert list(table(report, EVERY)) == ["ONE"]
    assert report.notes == ["1 Mac isn't covered here: Intune reports antivirus for Windows only."]


def test_kinds_of_threat_in_words():
    words = {"trojanDownloader": "Trojan downloader", "ransom": "Ransomware", "invalid": "", "worm": "Worm"}
    assert {k: laptops.category(k) for k in words} == words and laptops.category(None) == ""


# -- Settings, All clients and What changed ------------------------------------------------------------


def test_saving_the_price(client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    assert 'name="years"' in client.get("/admin/prices").get_data(as_text=True)
    client.post("/admin/prices/laptops", data={"price": "1,150", "years": "5"})
    assert (laptops.price(db), laptops.replace_years(db)) == (1150.0, 5)
    for bad in ({"price": "lots", "years": "5"}, {"price": "0", "years": "5"}, {"price": "900", "years": "99"}):
        client.post("/admin/prices/laptops", data=bad)
        assert (laptops.price(db), laptops.replace_years(db)) == (1150.0, 5)
    # The licence prices form leaves it alone.
    client.post("/admin/prices", data={"currency": "GBP"})
    assert laptops.price(db) == 1150.0
    client.post("/admin/prices/laptops", data={"price": "", "years": "4"})
    assert (laptops.price(db), laptops.replace_years(db)) == (None, 4)
    log = db.execute("SELECT detail FROM audit_log WHERE action = 'laptop_price_changed' ORDER BY id").fetchall()
    assert [r["detail"] for r in log] == [
        "1150.00 a laptop, replaced after 5 years",
        "no price, replaced after 4 years",
    ]


def test_only_settings_managers_set_the_price(client, db, two_tenants):
    make_user(db, "analyst", role="analyst")
    login(client, "analyst")
    assert client.post("/admin/prices/laptops", data={"price": "1", "years": "4"}).status_code == 403


def test_a_new_price_reaches_all_clients(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)

    def row():
        return str(rollups.data_rollup(db, [tenant], "laptop-replacement").rows)

    assert "850" not in row()
    set_price(db)
    assert "850" in row()


def test_a_night_that_changes_nothing_shows_no_change(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    before = {k: _report(db, alpha, k) for k in ("laptop-replacement", "laptop-protection")}
    later = [
        lap.performance("md1", "LAPTOP-ANN", boot=21_000, restarts=6),
        lap.performance("md2", "LAPTOP-BOB", boot=165_000, login=66_000, blue=6, restarts=20, disk="hdd"),
    ]
    seed_tenant(db, alpha, laptops_kw={"performance": later})
    for key, old in before.items():
        new = _report(db, alpha, key)
        for a, b in zip(old.sections, new.sections, strict=True):
            found = month_changes.compare_sections(a, b)
            assert found is None or not found.changes, a.title
