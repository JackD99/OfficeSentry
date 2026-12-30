"""Devices: collector, checks, Windows support dates and the Devices report."""

import json
from datetime import UTC, date, datetime, timedelta
from io import BytesIO

import pytest
import responses
from openpyxl import load_workbook
from responses.matchers import query_param_matcher

from officesentry import devices, store
from officesentry.changes import all_changes
from officesentry.collectors.devices import ENTRA_FIELDS
from officesentry.devices import WINDOWS_RELEASES, WindowsRelease, windows_support
from officesentry.graph import GraphClient
from officesentry.reports import data_reports, evidence, evidence_topics, rollups, views
from officesentry.rules import evaluate
from officesentry.snapshot import TenantSnapshot
from tests import devicedata as dd
from tests import intunedata as idata
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import SKUS, V1, _metrics, _run


@pytest.fixture
def factory():
    return lambda tenant, connection: GraphClient(lambda: "t", sleep=lambda s: None)


def _results(db, tenant_id):
    return {r.key: r for r in evaluate(TenantSnapshot(db, store.get_tenant(db, tenant_id)))}


# -- Windows lifecycle ------------------------------------------------------------------


def test_windows_support_by_build():
    today = date(2026, 10, 2)
    assert windows_support("10.0.19045.5011", today).status == "ended"  # Windows 10
    assert windows_support("10.0.22621.4317", today).status == "ended"  # 22H2, all editions
    assert windows_support("10.0.22631.4317", today).status == "pro_ended"  # 23H2: Enterprise until Nov 2026
    assert windows_support("10.0.26100.1", today).status == "ending"  # 24H2 Home/Pro: 13 Oct 2026
    assert windows_support("10.0.26200.1", today).status == "supported"  # 25H2
    assert windows_support("10.0.26100.1", date(2026, 6, 1)).status == "supported"
    assert windows_support("6.3.9600", today).status == "unknown"
    assert windows_support(None, today).status == "unknown"
    assert "Extended Security Updates" in windows_support("10.0.19045.1", today).detail


def test_windows_26h1_and_26h2():
    today = date(2026, 12, 23)
    h2, h1 = windows_support("10.0.26300.10253", today), windows_support("10.0.28000.3784", today)
    assert (h2.release, h2.status, h2.end) == ("Windows 11 26H2", "supported", date(2028, 10, 10))
    assert (h1.release, h1.status, h1.end) == ("Windows 11 26H1", "supported", date(2028, 3, 14))
    assert windows_support("10.0.26200.10253", today).release == "Windows 11 25H2"
    # Home and Pro stop a year before Enterprise and Education.
    assert windows_support("10.0.28000.1", date(2028, 3, 15)).status == "pro_ended"
    assert windows_support("10.0.28000.1", date(2029, 3, 14)).status == "ended"
    assert windows_support("10.0.26300.1", date(2029, 10, 9)).status == "pro_ended"
    assert windows_support("10.0.26300.1", date(2029, 10, 10)).status == "ended"


@pytest.mark.parametrize("build", [26400, 27900, 28100, 30000])
def test_a_newer_build_isnt_given_the_last_known_release(build):
    support = windows_support(f"10.0.{build}.1", date(2026, 12, 23))
    assert (support.release, support.status, support.end) == (f"Windows 11 build {build}", "unknown", None)
    assert "newer than the releases Office Sentry knows" in support.detail


def test_a_newer_build_shows_as_unknown_rather_than_supported(db, two_tenants, monkeypatch):
    alpha, bravo = two_tenants
    ann = dd.MANAGED_DEVICES[0]
    newer = {**ann, "id": "md-new", "deviceName": "LAPTOP-NEW", "osVersion": "10.0.30000.1"}
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [ann, newer])
    monkeypatch.setattr(dd, "ENTRA_DEVICES", dd.ENTRA_DEVICES[:1])
    seed_tenant(db, alpha)
    result = _results(db, alpha)["supported_windows"]
    assert result.status == "pass" and result.summary == (
        "1 of 2 Windows computers on a supported release; 1 on a version whose support dates Office Sentry doesn't know"
    )
    report = data_reports.build(db, store.get_tenant(db, alpha), "devices")
    systems = {str(r[0]): r for r in next(s for s in report.sections if s.title == "Operating systems").rows}
    name, _, state, meaning = systems["Windows 11 build 30000"]
    assert state == "Unknown" and str(meaning).startswith("Newer than the releases Office Sentry knows")
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [newer])
    monkeypatch.setattr(dd, "ENTRA_DEVICES", [])
    seed_tenant(db, bravo)
    assert _results(db, bravo)["supported_windows"].status == "unavailable"


# -- Collector ---------------------------------------------------------------------------


@responses.activate
def test_collects_entra_and_intune_devices(db, two_tenants, factory):
    alpha, _ = two_tenants
    responses.get(f"{V1}/devices", json={"value": dd.ENTRA_DEVICES})
    responses.get(f"{V1}/informationProtection/bitlocker/recoveryKeys", json={"value": dd.RECOVERY_KEYS})
    responses.get(f"{V1}/directory/deviceLocalCredentials", json={"value": dd.LAPS_BACKUPS})
    responses.get(f"{V1}/deviceManagement/managedDevices", json={"value": dd.MANAGED_DEVICES})
    run_id, status = _run(db, alpha, "devices", factory)
    assert status == "succeeded"
    m = _metrics(db, run_id)
    assert (m["devices.entra_total"], m["devices.entra_stale"]) == (5, 1)
    assert (m["devices.managed"], m["devices.compliant"], m["devices.noncompliant"]) == (3, 2, 1)
    assert (m["devices.unencrypted_computers"], m["devices.not_synced"], m["devices.unsupported_windows"]) == (1, 1, 1)
    assert m["devices.recovery_keys_saved"] == 2  # LAPTOP-ANN and OLD-PC
    managed = next(c for c in responses.calls if "managedDevices" in c.request.url)
    assert "select=id%2CdeviceName" in managed.request.url  # only the fields we use


def _entra_devices(db, tenant_id):
    snap = TenantSnapshot(db, store.get_tenant(db, tenant_id))
    return {d["_id"]: d for d in snap.objects("devices", "entra_device")}


def _other_device_lists():
    responses.get(f"{V1}/informationProtection/bitlocker/recoveryKeys", json={"value": []})
    responses.get(f"{V1}/directory/deviceLocalCredentials", json={"value": []})
    responses.get(f"{V1}/deviceManagement/managedDevices", json={"value": []})


@responses.activate
def test_keeps_only_the_id_and_sign_in_name_of_who_set_a_device_up(db, two_tenants, factory):
    alpha, _ = two_tenants
    owner = {
        "@odata.type": "#microsoft.graph.user",
        "id": "u-ann",
        "displayName": "Ann",
        "userPrincipalName": "ann@x.com",
        "mobilePhone": "07700 900123",
    }
    first, second, third = dd.ENTRA_DEVICES[:3]
    responses.get(
        f"{V1}/devices",
        json={"value": [{**first, "registeredOwners": [owner]}, {**second, "registeredOwners": []}, third]},
    )
    _other_device_lists()
    _, status = _run(db, alpha, "devices", factory)
    assert status == "succeeded"
    kept = _entra_devices(db, alpha)
    assert kept[first["id"]]["registeredOwners"] == [{"id": "u-ann", "userPrincipalName": "ann@x.com"}]
    assert kept[second["id"]]["registeredOwners"] == []  # nobody is recorded
    assert "registeredOwners" not in kept[third["id"]]  # not known
    assert "07700" not in json.dumps(kept)


@responses.activate
def test_devices_are_read_without_owners_when_microsoft_refuses_the_question(db, two_tenants, factory):
    alpha, _ = two_tenants
    refused = {"error": {"code": "Request_UnsupportedQuery", "message": "Unsupported expand."}}
    responses.get(
        f"{V1}/devices",
        status=400,
        json=refused,
        match=[query_param_matcher({"$expand": "registeredOwners"}, strict_match=False)],
    )
    responses.get(
        f"{V1}/devices",
        json={"value": dd.ENTRA_DEVICES},
        match=[query_param_matcher({"$select": ENTRA_FIELDS, "$top": "999"})],
    )
    _other_device_lists()
    _, status = _run(db, alpha, "devices", factory)
    assert status == "succeeded"
    kept = _entra_devices(db, alpha)
    assert len(kept) == len(dd.ENTRA_DEVICES)
    assert not any("registeredOwners" in d for d in kept.values())


@responses.activate
def test_a_missing_permission_for_devices_is_not_asked_twice(db, two_tenants, factory):
    alpha, _ = two_tenants
    denied = {"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}}
    responses.get(f"{V1}/devices", status=403, json=denied)
    _, status = _run(db, alpha, "devices", factory)
    assert status == "failed"
    assert sum("/v1.0/devices" in c.request.url for c in responses.calls) == 1


@responses.activate
def test_tenant_without_intune_collects_entra_only(db, two_tenants, factory):
    alpha, _ = two_tenants
    no_intune = [
        {**s, "servicePlans": [p for p in s["servicePlans"] if p["servicePlanName"] != "INTUNE_A"]} for s in SKUS
    ]
    responses.get(f"{V1}/organization", json={"value": [{"id": "org1", "displayName": "Alpha"}]})
    responses.get(f"{V1}/subscribedSkus", json={"value": no_intune})
    responses.get(f"{V1}/directory/subscriptions", json={"value": []})
    # Hybrid-joined servers: Windows Server 2022 and 2025, and one of each whose record just says "Windows".
    servers = [
        {
            **dd.ENTRA_DEVICES[3],
            "id": f"srv{n}",
            "deviceId": f"d-srv{n}",
            "displayName": f"SRV-{n}",
            "operatingSystem": os_name,
            "operatingSystemVersion": version,
        }
        for n, (os_name, version) in enumerate(
            (
                ("Windows Server", "10.0.20348.2700"),
                ("Windows Server 2025", "10.0.26100.1"),
                ("Windows", "10.0.20348.2700"),
                ("Windows", "10.0.26100.32522"),
            )
        )
    ]
    responses.get(f"{V1}/devices", json={"value": dd.ENTRA_DEVICES + servers})
    responses.get(f"{V1}/informationProtection/bitlocker/recoveryKeys", json={"value": []})
    responses.get(f"{V1}/directory/deviceLocalCredentials", json={"value": dd.LAPS_BACKUPS})
    assert _run(db, alpha, "tenant_profile", factory)[1] == "succeeded"
    assert _run(db, alpha, "devices", factory)[1] == "succeeded"
    assert not any("managedDevices" in c.request.url for c in responses.calls)
    r = _results(db, alpha)
    assert r["device_compliance"].status == r["device_encryption"].status == "unavailable"
    assert "Intune" in r["device_compliance"].summary
    # Without Intune, Windows support comes from devices active in Entra (OLD-PC is stale, so skipped).
    assert r["supported_windows"].status == "fail"
    assert [f.subject for f in r["supported_windows"].findings] == ["LAPTOP-BOB"]  # no server is "Windows 10"
    report = data_reports.build(db, store.get_tenant(db, alpha), "devices")
    systems = {row[0]: row[1] for row in report.sections[0].rows}
    assert systems["Windows Server 2022"] == systems["Windows Server 2025"] == 2 and "Windows" not in systems
    assert devices.os_label(servers[3]) == "Windows Server 2025 (10.0.26100.32522)"
    assert devices.is_windows({"operatingSystem": "Windows", "operatingSystemVersion": "10.0.26100.7623"})  # a PC
    assert "Windows 10" in systems and systems["Windows 10"] == 1  # LAPTOP-BOB only


@responses.activate
def test_intune_forbidden_is_partial_not_failed(db, two_tenants, factory):
    alpha, _ = two_tenants
    responses.get(f"{V1}/devices", json={"value": dd.ENTRA_DEVICES})
    responses.get(f"{V1}/informationProtection/bitlocker/recoveryKeys", json={"value": dd.RECOVERY_KEYS})
    responses.get(f"{V1}/directory/deviceLocalCredentials", json={"value": dd.LAPS_BACKUPS})
    responses.get(
        f"{V1}/deviceManagement/managedDevices",
        status=403,
        json={"error": {"code": "Forbidden", "message": "Application is not authorized"}},
    )
    assert _run(db, alpha, "devices", factory)[1] == "partial"
    r = _results(db, alpha)
    assert r["device_compliance"].status == "unavailable"
    assert r["stale_devices"].status == "fail"


# -- Checks ------------------------------------------------------------------------------


def test_device_checks(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    r = _results(db, alpha)
    assert r["device_compliance"].status == "fail"
    assert [(f.severity, f.subject) for f in r["device_compliance"].findings] == [("medium", "LAPTOP-BOB (bob@x.com)")]
    assert [f.severity for f in r["device_encryption"].findings] == ["high"]
    assert r["device_encryption"].summary == "1 of 2 computers not encrypted"  # the iPhone isn't a computer
    assert [(f.severity, f.subject) for f in r["supported_windows"].findings] == [("high", "LAPTOP-BOB (bob@x.com)")]
    assert [f.subject for f in r["intune_enrolled"].findings] == ["DESK-RECEPTION"]
    assert "Hybrid joined" in r["intune_enrolled"].findings[0].detail
    assert [f.subject for f in r["device_checkin"].findings] == ["LAPTOP-BOB (bob@x.com)"]
    assert [f.subject for f in r["stale_devices"].findings] == ["OLD-PC"]
    assert all(r[k].category == "Devices" for k in ("device_compliance", "stale_devices"))


def test_windows_summary_names_the_computers_reaching_end_of_support_too(client, db, two_tenants, monkeypatch):
    """Overview shows the summary beside the number of computers found, so it counts every one of them."""
    alpha, _ = two_tenants
    today = datetime.now(UTC).date()
    # A release whose Home and Pro updates end in a month, whatever day this runs.
    soon = WindowsRelease("Windows 11 (test)", 26300, today + timedelta(days=30), today + timedelta(days=395))
    monkeypatch.setattr("officesentry.devices.WINDOWS_RELEASES", (soon, *WINDOWS_RELEASES))
    _, bob, phone = dd.MANAGED_DEVICES  # Bob's laptop is on Windows 10
    desks = [{**bob, "id": f"md-desk{n}", "deviceName": f"DESK-{n}", "osVersion": "10.0.26300.1"} for n in (1, 2)]
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [bob, phone, *desks])
    monkeypatch.setattr(dd, "ENTRA_DEVICES", dd.ENTRA_DEVICES[1:2])
    seed_tenant(db, alpha)
    r = _results(db, alpha)["supported_windows"]
    assert r.summary == "1 of 3 Windows computers past end of support, 2 more reaching it within 90 days"
    assert [f.severity for f in r.findings] == ["high", "low", "low"]
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}").get_data(as_text=True)
    row = page.split(f">{r.summary}</a>")[1].split("</li>")[0]
    assert '<span class="row-figure"><strong>3</strong>' in row
    # Past it, nothing to come: the summary says only that.
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [bob, phone])
    seed_tenant(db, alpha)
    assert _results(db, alpha)["supported_windows"].summary == "1 of 1 Windows computer past end of support"


def test_jailbroken_device_is_high(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    phone = {**dd.MANAGED_DEVICES[2], "jailBroken": "True"}
    monkeypatch.setattr(dd, "MANAGED_DEVICES", dd.MANAGED_DEVICES[:2] + [phone])
    seed_tenant(db, alpha)
    findings = _results(db, alpha)["device_compliance"].findings
    assert findings[0].severity == "high" and findings[0].detail == "Jailbroken or rooted"


def test_clean_estate_passes(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [dd.MANAGED_DEVICES[0], dd.MANAGED_DEVICES[2]])
    monkeypatch.setattr(dd, "ENTRA_DEVICES", [dd.ENTRA_DEVICES[0], dd.ENTRA_DEVICES[4]])
    seed_tenant(db, alpha)
    r = _results(db, alpha)
    for key in (
        "device_compliance",
        "device_encryption",
        "supported_windows",
        "intune_enrolled",
        "device_checkin",
        "stale_devices",
    ):
        assert r[key].status == "pass", (key, r[key].summary)


def test_never_collected_is_unavailable(db, two_tenants):
    _, bravo = two_tenants
    r = _results(db, bravo)
    assert all(r[k].status == "unavailable" for k in ("device_compliance", "supported_windows", "stale_devices"))


def test_insurance_pack_has_devices_control(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    control = {c.control.key: c for c in evidence.build(db, store.get_tenant(db, alpha)).controls}["devices"]
    assert control.status == evidence.NOT_IN_PLACE  # unencrypted laptop on Windows 10, nothing passes
    assert any("not encrypted" in g for g in control.gaps)


def test_device_changes_since_last_month(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    old = (datetime.now(UTC) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE runs SET finished_at = ?", (old,))
    ann = {**dd.MANAGED_DEVICES[0], "complianceState": "noncompliant", "isEncrypted": False}
    new = {**dd.MANAGED_DEVICES[0], "id": "md9", "deviceName": "LAPTOP-NEW", "userPrincipalName": None}
    bob = {**dd.MANAGED_DEVICES[1], "complianceState": "compliant"}
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [ann, bob, new])  # the iPhone was retired
    seed_tenant(db, alpha)
    since = (datetime.now(UTC) - timedelta(days=28)).strftime("%Y-%m-%dT%H:%M:%SZ")
    got = {(c.kind, c.subject, c.detail) for c in all_changes(db, alpha, since) if c.area == "Devices"}
    assert got == {
        ("added", "LAPTOP-NEW", "Enrolled Windows"),
        ("changed", "LAPTOP-ANN (ann@x.com)", "Now not compliant"),
        ("changed", "LAPTOP-ANN (ann@x.com)", "Disk no longer encrypted"),
        ("changed", "LAPTOP-BOB (bob@x.com)", "Compliant again"),
        ("removed", "Ann's iPhone", "Removed from Intune"),
    }


# -- Report ------------------------------------------------------------------------------


def test_devices_report(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = data_reports.build(db, store.get_tenant(db, alpha), "devices", datetime.now(UTC))
    sections = {s.title: s for s in report.sections}
    assert list(sections) == [
        "Operating systems",
        "Needs attention",
        "Why devices aren't compliant",
        "Managed devices",
        "BitLocker recovery keys",
        "Local admin passwords",
        "Entra ID device records",
    ]
    systems = {row[0]: row for row in sections["Operating systems"].rows}
    # The advice sits once per release here, not in every device's Problems cell.
    assert systems["Windows 10"][1:] == [
        1,
        "Ended",
        "Stopped getting security updates on 14 Oct 2025. Extended Security Updates or LTSC can cover it; "
        "otherwise upgrade.",
    ]
    assert all(row[3] == "" for row in systems.values() if row[2] in ("Supported", ""))  # nothing to say
    attention = sections["Needs attention"]
    assert [row[0] for row in attention.rows] == ["LAPTOP-BOB"]
    assert attention.flags == ["high"]
    problems = attention.rows[0][3]
    assert isinstance(problems, data_reports.Many)  # a list cell: short items, each offered by the filter
    assert problems.parts == ("Not compliant", "Not encrypted", "Windows 10 past support", "No check-in for 45 days")
    assert attention.rows[0][4].parts == ("BitLocker isn't on", "System is older than the policy allows")
    records = sections["Entra ID device records"]
    assert records.rows[0][0] == "OLD-PC" and records.flags[0] == "low"  # least recently seen first
    assert dict(zip(records.columns, records.rows[-1], strict=True))["Join type"] == "Entra registered"


def test_figures_about_lost_devices_open_as_many_rows_once_the_data_is_days_old(db, two_tenants, monkeypatch):
    """A figure counts from when the devices were read, and so does the age filter it opens: one that had checked in
    28 days before then isn't one of them five days later."""
    seen = {"LAPTOP-ANN": 28, "LAPTOP-BOB": 45}
    managed = [
        d | {"lastSyncDateTime": dd.days_ago(5 + seen[d["deviceName"]])}
        for d in dd.MANAGED_DEVICES
        if d["deviceName"] in seen
    ]
    monkeypatch.setattr(dd, "MANAGED_DEVICES", managed)
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    db.execute("UPDATE runs SET finished_at = ?", (dd.days_ago(5),))
    tenant = store.get_tenant(db, alpha)
    report = data_reports.build(db, tenant, "devices")
    tile = next(t for t in report.tiles if t.label == "Not checking in")
    shown = views.apply(report, views.rows_view(report, tile.rows)[0])
    rows = next(s for s in shown.sections if s.title == "Managed devices").rows
    assert tile.value == len(rows) == len(_results(db, alpha)["device_checkin"].findings) == 1
    assert rows[0][0] == "LAPTOP-BOB" and rows[0][6].endswith("(50d)")  # and how long ago it was is still true
    every = rollups.all_rows(db, [tenant], "devices").report  # across clients too
    assert [r[1] for r in views.apply(every, views.rows_view(every, tile.rows)[0]).sections[3].rows] == ["LAPTOP-BOB"]


def test_devices_report_without_data(db, two_tenants):
    _, bravo = two_tenants
    report = data_reports.build(db, store.get_tenant(db, bravo), "devices")
    assert report.unavailable and not report.sections


def test_devices_page_and_xlsx(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/data/devices")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "LAPTOP-BOB" in html and "Needs attention" in html
    resp = client.get(f"/tenants/{alpha}/data/devices.xlsx")
    assert resp.status_code == 200
    wb = load_workbook(BytesIO(resp.data))
    assert wb.sheetnames == [
        "Summary",
        "Operating systems",
        "Needs attention",
        "Why devices aren't compliant",
        "Managed devices",
        "BitLocker recovery keys",
        "Local admin passwords",
        "Entra ID device records",
    ]


def test_a_laps_backup_is_found_by_device_id_then_by_name():
    class Snap:
        def objects(self, collector, kind):
            return [{"_id": "AAA", "deviceName": "PC-1"}, {"_id": "BBB", "deviceName": "PC-1"}, {"_id": "CCC"}]

    backups = devices.laps_backups(Snap())
    assert devices.laps_backup({"deviceId": "bbb", "displayName": "other"}, backups)["_id"] == "BBB"
    assert devices.laps_backup({"deviceId": "zzz", "displayName": "pc-1"}, backups)["_id"] == "AAA"  # the first
    assert devices.laps_backup({"deviceId": "ccc"}, backups)["_id"] == "CCC"
    assert devices.laps_backup({"deviceId": None, "displayName": "PC-9"}, backups) is None


# -- What Intune says, and what it doesn't ---------------------------------------------------


def test_old_windows_is_counted_from_entra_id_and_intune_together(db, two_tenants, monkeypatch):
    """One computer enrolling in Intune doesn't make the ones only Entra ID knows go away."""
    alpha, _ = two_tenants
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [dd.MANAGED_DEVICES[0]])  # Bob's old PC is only in Entra ID
    seed_tenant(db, alpha)
    result = _results(db, alpha)["supported_windows"]
    assert [f.object_id for f in result.findings] == ["ed2"]  # once, and not OLD-PC, unseen for 200 days
    assert result.summary.startswith("1 of 3 Windows computers")
    metric = db.execute("SELECT value FROM metrics WHERE key = 'devices.unsupported_windows'").fetchone()
    assert metric["value"] == 1


def test_compliant_without_a_policy_is_not_compliant(db, two_tenants, monkeypatch):
    """Intune calls a device compliant when no compliance policy asks anything of it."""
    alpha, bravo = two_tenants
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [dd.MANAGED_DEVICES[0], dd.MANAGED_DEVICES[2]])  # both "compliant"
    windows, ios = idata.COMPLIANCE_POLICIES
    seed_tenant(db, alpha, intune_kw={"compliance": []})
    result = _results(db, alpha)["device_compliance"]
    assert (result.status, result.absent) == ("unavailable", "none")
    assert "no compliance policy asks anything of them" in result.summary
    seed_tenant(
        db, bravo, intune_kw={"compliance": [{**windows, "assignments": [idata.ALL_USERS]}, {**ios, "assignments": []}]}
    )
    result = _results(db, bravo)["device_compliance"]
    assert result.status == "pass"
    assert result.summary == (
        "1 of 2 managed devices compliant; 1 has no compliance policy, so nothing was checked on it"
    )


def test_personal_computers_arent_counted_for_encryption(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    ann, bob, phone = dd.MANAGED_DEVICES
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [ann, {**bob, "managedDeviceOwnerType": "personal"}, phone])
    seed_tenant(db, alpha)
    result = _results(db, alpha)["device_encryption"]
    assert result.status == "pass"
    assert result.summary.endswith("; 1 computer in Intune marked as personal isn't counted")


def test_devices_treats_a_personal_computer_as_the_check_does(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    ann, bob, phone = dd.MANAGED_DEVICES
    bare = {**ann, "id": "md-bare", "deviceName": "LAPTOP-BARE", "isEncrypted": False}
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [bare, {**bob, "managedDeviceOwnerType": "personal"}, phone])
    seed_tenant(db, alpha)
    report = data_reports.build(db, store.get_tenant(db, alpha), "devices")
    tile = next(t for t in report.tiles if t.label == "Not encrypted")
    assert (tile.value, tile.foot) == (1, "Of 1 computer, leaving out 1 personal")
    every = next(s for s in report.sections if s.title == "Managed devices")
    rows = [dict(zip(every.columns, r, strict=True)) for r in every.rows]
    assert tile.rows.where["Encrypted"] == "No"
    assert [
        str(r["Device"]) for r in rows if str(r["Encrypted"]) == "No" and r["Owner"] in tile.rows.where["Owner"]
    ] == ["LAPTOP-BARE"]
    problems = {str(r[0]): r[3].parts for r in next(s for s in report.sections if s.title == "Needs attention").rows}
    assert "Not encrypted" in problems["LAPTOP-BARE"]
    assert "Personal computer, not encrypted" in problems["LAPTOP-BOB"]
    assert "Not encrypted" not in problems["LAPTOP-BOB"]


def test_a_computer_only_entra_knows_isnt_just_called_windows(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    ann = dd.MANAGED_DEVICES[0]
    other = {**dd.ENTRA_DEVICES[0], "id": "e-other", "deviceId": "e-other", "displayName": "OTHER-PC"}
    other |= {"operatingSystem": "Windows", "operatingSystemVersion": ""}
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [ann])
    monkeypatch.setattr(dd, "ENTRA_DEVICES", [other])
    seed_tenant(db, alpha)
    report = data_reports.build(db, store.get_tenant(db, alpha), "devices")
    systems = next(s for s in report.sections if s.title == "Operating systems")
    assert "Windows, version not known" in [r[0] for r in systems.rows] and "Windows" not in [
        r[0] for r in systems.rows
    ]
    assert systems.intro.startswith("1 device enrolled in Intune, and 1 other that signed in to Entra ID")


def test_servers_that_are_only_called_windows_are_named(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    servers = [
        {
            **dd.ENTRA_DEVICES[0],
            "id": f"srv{n}",
            "deviceId": f"d-srv{n}",
            "displayName": f"SRV-{n}",
            "operatingSystemVersion": version,
        }
        for n, version in enumerate(("10.0.26100.32522", "10.0.20348.2700"))
    ]
    managed = {**dd.MANAGED_DEVICES[0], "id": "md-srv", "deviceName": "SRV-9", "osVersion": "10.0.26100.32522"}
    managed["azureADDeviceId"] = "d-srv9"
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [managed])
    monkeypatch.setattr(dd, "ENTRA_DEVICES", servers)
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    report = data_reports.build(db, tenant, "devices")
    systems = next(s for s in report.sections if s.title == "Operating systems")
    assert {r[0]: r[1] for r in systems.rows} == {"Windows Server 2025": 2, "Windows Server 2022": 1}
    said = evidence_topics._computers(TenantSnapshot(db, tenant), {})[1]
    assert "running Windows Server 2025" in said and "running Windows Server 2022" in said


@pytest.mark.parametrize(
    ("encrypted", "status", "summary"),
    [
        ([None, None], "unavailable", "Microsoft didn't say whether the computers are encrypted"),
        ([True, None], "pass", "1 of 2 computers encrypted; Microsoft didn't say about 1"),
        ([False, None], "fail", "1 of 2 computers not encrypted; Microsoft didn't say about 1"),
    ],
)
def test_a_computer_microsoft_says_nothing_about_isnt_called_encrypted(
    db, two_tenants, monkeypatch, encrypted, status, summary
):
    alpha, _ = two_tenants
    pcs = [
        {**dd.MANAGED_DEVICES[0], "id": f"md{n}", "deviceName": f"PC-{n}", "azureADDeviceId": f"a{n}", "isEncrypted": e}
        for n, e in enumerate(encrypted)
    ]
    monkeypatch.setattr(dd, "MANAGED_DEVICES", pcs)
    seed_tenant(db, alpha)
    r = _results(db, alpha)["device_encryption"]
    assert (r.status, r.summary) == (status, summary)
    assert r.keep == (["md1"] if status != "unavailable" else [])
