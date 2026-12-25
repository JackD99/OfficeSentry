"""Why devices aren't compliant, when their management certificate runs out, and sync clashes: what Microsoft is asked,
what's kept, and what the reports, findings and device page say, with Microsoft simulated at the HTTP level."""

import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
import responses

from officesentry import compliance, permission_batch, store
from officesentry.collectors import compliance_reasons
from officesentry.graph import GraphClient
from officesentry.reports import data_reports, device_page, month_changes, views
from officesentry.rules import evaluate
from officesentry.snapshot import TenantSnapshot
from tests import devicedata as dd
from tests import graphdata as gd
from tests import hybriddata as hd
from tests.seed import SETTING_STATES, mock_compliance_reasons, seed_tenant
from tests.test_collectors import V1, _run

BITLOCKER, OLD = dd.COMPLIANCE_FAILS["md2"][0][0], dd.COMPLIANCE_FAILS["md2"][1][0]
REFUSED = (403, {"error": {"code": "Forbidden", "message": "Application is not authorized"}})
ADMIN = "S-1-ADMIN"


@pytest.fixture
def factory():
    return lambda tenant, connection: GraphClient(lambda: "t", sleep=lambda s: None)


def _device(n, state="noncompliant", **more):
    return {**dd.MANAGED_DEVICES[0], "id": f"m{n}", "deviceName": f"PC-{n}", "complianceState": state, **more}


def _collect(db, tenant_id, factory, managed, fails=None, **answers):
    """One Devices run, and the URLs it asked for."""
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        rsps.get(f"{V1}/devices", json={"value": []})
        rsps.get(f"{V1}/informationProtection/bitlocker/recoveryKeys", json={"value": []})
        rsps.get(f"{V1}/directory/deviceLocalCredentials", json={"value": []})
        rsps.get(f"{V1}/deviceManagement/managedDevices", json={"value": managed})
        mock_compliance_reasons(rsps, fails or {}, managed, **answers)
        run_id, status = _run(db, tenant_id, "devices", factory)
        return run_id, status, [c.request.url for c in rsps.calls]


def _asked(urls):
    return [unquote(u) for u in urls if u.startswith(SETTING_STATES)]


def _snap(db, tenant_id):
    return TenantSnapshot(db, store.get_tenant(db, tenant_id))


def _why(db, tenant_id):
    snap = _snap(db, tenant_id)
    return {d["deviceName"]: compliance.why(snap, d) for d in snap.objects("devices", "managed_device")}


def _report(db, tenant_id, key="devices"):
    report = data_reports.build(db, store.get_tenant(db, tenant_id), key, datetime.now(UTC))
    return report, {s.title: s for s in report.sections}


def _details(db, tenant_id, check):
    result = next(r for r in evaluate(_snap(db, tenant_id)) if r.key == check)
    return {f.object_id: f.detail for f in result.findings}


def _states(*rows):
    """A setting's answer, as rows of (device, user, state)."""
    return 200, {
        "value": [
            {"deviceId": d, "userId": u, "userEmail": "who@x.com", "userName": "Who", "state": s} for d, u, s in rows
        ]
    }


# -- What's asked -------------------------------------------------------------------------


def test_reads_why_each_device_fails(db, two_tenants, factory):
    alpha, _ = two_tenants
    managed = [_device(1), _device(2), _device(3, "compliant"), _device(4, "inGracePeriod")]
    fails = {
        "m1": [(BITLOCKER, "nonCompliant"), (OLD, "nonCompliant")],
        "m2": [(BITLOCKER, "nonCompliant")],
        "m4": [("macOSCompliancePolicy.FirewallEnabled", "nonCompliant")],
    }
    run_id, status, urls = _collect(db, alpha, factory, managed, fails)
    assert status == "succeeded"
    assert _why(db, alpha) == {
        "PC-1": ["BitLocker isn't on", "System is older than the policy allows"],
        "PC-2": ["BitLocker isn't on"],
        "PC-3": [],
        "PC-4": ["Firewall is off"],
    }
    lists = {u.split("?")[0] for u in _asked(urls)}
    assert len(lists) == 4  # the settings, then the three that somebody fails: not one for each device
    assert all(
        "NOT(state eq 'compliant')".replace(" ", "+") in u for u in _asked(urls) if "deviceComplianceSettingStates" in u
    )
    stored = json.dumps(store.run_objects(db, run_id, compliance.REASONS))
    assert "Somebody" not in stored and "@" not in stored  # Microsoft's answer names people; none are kept


def test_asks_nothing_when_every_device_is_compliant(db, two_tenants, factory):
    alpha, _ = two_tenants
    _, status, urls = _collect(db, alpha, factory, [_device(1, "compliant"), _device(2, "unknown")])
    assert status == "succeeded" and not _asked(urls)
    _, sections = _report(db, alpha)
    assert compliance.state(_snap(db, alpha)) == compliance.NOT_ASKED
    assert data_reports.WHY not in sections and "Why" not in sections["Managed devices"].columns
    assert sections["Managed devices"].absent == ("Why",)  # tools still find the column, empty


def test_the_filter_is_dropped_when_microsoft_refuses_it(db, two_tenants, factory):
    alpha, _ = two_tenants
    fails = {"m1": [(BITLOCKER, "nonCompliant"), (OLD, "nonCompliant")]}
    _, status, urls = _collect(db, alpha, factory, [_device(1)], fails, filters=False)
    assert status == "succeeded" and len(_why(db, alpha)["PC-1"]) == 2
    assert sum("$filter" in u for u in _asked(urls)) == 1  # refused once, then not tried again


@pytest.mark.parametrize(
    ("answer", "state"),
    [
        (REFUSED, compliance.REFUSED),
        ((400, {"error": {"code": "BadRequest", "message": "Request not applicable to target tenant."}}), "refused"),
        ((404, {"error": {"code": "ResourceNotFound", "message": "Not found"}}), compliance.REFUSED),
        ((503, {"error": {"code": "ServiceUnavailable", "message": "Busy"}}), compliance.FAILED),
    ],
)
def test_a_client_microsoft_refuses_keeps_todays_report(db, two_tenants, factory, answer, state):
    alpha, _ = two_tenants
    managed = [_device(1, lastSyncDateTime=dd.days_ago(1)), _device(2, "inGracePeriod")]
    _, status, _ = _collect(db, alpha, factory, managed, status=answer)
    assert status == "succeeded"
    assert compliance.state(_snap(db, alpha)) == state
    _, sections = _report(db, alpha)
    assert data_reports.WHY not in sections
    assert sections["Needs attention"].columns == ["Device", "User", "Operating system", "Problems"]
    assert _details(db, alpha, "device_compliance")["m1"] == "Not compliant"


def test_nothing_is_asked_while_the_client_is_still_to_approve_the_permission(db, two_tenants, factory, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(permission_batch, "awaiting", lambda result, *asked: list(asked))
    _, status, urls = _collect(db, alpha, factory, [_device(1)], {"m1": [(BITLOCKER, "nonCompliant")]})
    assert status == "succeeded" and not _asked(urls)
    assert _why(db, alpha) == {"PC-1": []}


def test_one_setting_that_cant_be_read_leaves_the_others(db, two_tenants, factory):
    alpha, _ = two_tenants
    fails = {"m1": [(BITLOCKER, "nonCompliant"), (OLD, "nonCompliant")]}
    _, status, _ = _collect(db, alpha, factory, [_device(1)], fails, settings_status={OLD: REFUSED})
    assert status == "succeeded" and _why(db, alpha) == {"PC-1": ["BitLocker isn't on"]}
    _, sections = _report(db, alpha)
    assert compliance.state(_snap(db, alpha)) == compliance.PART
    assert "a count may be low" in sections[data_reports.WHY].intro


def test_stops_at_the_page_limit_with_the_commonest_settings_read(db, two_tenants, factory, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(compliance_reasons, "MOST_PAGES", 6)
    managed = [_device(n) for n in range(4)]
    fails = {f"m{n}": [(BITLOCKER, "nonCompliant")] for n in range(4)}
    fails["m0"] += [(f"Custom.Setting{n}", "nonCompliant") for n in range(9)]
    _, status, urls = _collect(db, alpha, factory, managed, fails)
    assert status == "succeeded" and len(_asked(urls)) <= 6 + 1
    assert compliance.state(_snap(db, alpha)) in (compliance.PART, compliance.FAILED)


# -- Which rows count ---------------------------------------------------------------------


def test_somebody_elses_old_state_isnt_the_reason(db, two_tenants, factory):
    alpha, _ = two_tenants
    managed = [_device(1, userId="ann"), _device(2, userId="bob"), _device(3, "compliant", userId="cat")]
    fails = {"m1": [(BITLOCKER, "nonCompliant"), (OLD, "nonCompliant")]}
    given = {
        BITLOCKER: _states(("m1", "ann", "nonCompliant"), ("m3", ADMIN, "nonCompliant"), ("mX", "x", "nonCompliant")),
        OLD: _states(("m1", ADMIN, "nonCompliant"), ("m2", ADMIN, "nonCompliant")),
    }
    _collect(db, alpha, factory, managed, fails, settings_status=given)
    assert _why(db, alpha) == {
        "PC-1": ["BitLocker isn't on"],  # its own person's explains it, so an old admin's doesn't count
        "PC-2": ["System is older than the policy allows"],  # nothing else explains it
        "PC-3": [],  # compliant, whatever an old state says
    }


def test_a_setting_that_couldnt_be_checked_counts_only_when_none_is_failed(db, two_tenants, factory):
    alpha, _ = two_tenants
    fails = {"m1": [(BITLOCKER, "error"), (OLD, "nonCompliant")], "m2": [(BITLOCKER, "error"), (OLD, "conflict")]}
    _collect(db, alpha, factory, [_device(1), _device(2)], fails)
    assert _why(db, alpha) == {
        "PC-1": ["System is older than the policy allows"],
        "PC-2": ["BitLocker couldn't be checked", "The system version: two policies disagree"],
    }


@pytest.mark.parametrize(
    ("setting", "name", "said"),
    [
        ("Windows10CompliancePolicy.PasswordMinimumLength", None, "Password or PIN doesn't meet the policy"),
        ("iosCompliancePolicy.passcodeRequired", "x", "No password or PIN"),
        ("Windows10CompliancePolicy.SomethingNewEnabled", "a.b", "Fails: Something New Enabled"),
        ("Custom.1", "Printer driver is current", "Fails: Printer driver is current"),
        ("", "", "Fails: A setting Intune doesn't name"),
        (None, 5, "Fails: 5"),
    ],
)
def test_a_setting_in_words(setting, name, said):
    fail = {"setting": setting, "name": name, "state": "nonCompliant"}
    assert compliance.says(fail) == said and compliance.fix(fail)


# -- What's said ---------------------------------------------------------------------------


def test_each_reason_opens_exactly_the_devices_it_counts(db, two_tenants, factory):
    alpha, _ = two_tenants
    managed = [_device(1), _device(2), _device(3), _device(4, "compliant")]
    managed[1]["deviceName"] = "PC-1"  # two devices with one name are still two
    fails = {
        "m1": [(BITLOCKER, "nonCompliant"), ("Windows10CompliancePolicy.OsMinimumVersion", "nonCompliant")],
        "m2": [(BITLOCKER, "nonCompliant"), ("Windows10CompliancePolicy.MobileOsMinimumVersion", "nonCompliant")],
    }
    _collect(db, alpha, factory, managed, fails)
    report, sections = _report(db, alpha)
    table = sections[data_reports.WHY]
    assert [r[:2] for r in table.rows] == [["BitLocker isn't on", 2], ["System is older than the policy allows", 2]]
    assert all(r[2] for r in table.rows) and "gave no reason for 1 device." in table.intro
    for name, n, _ in table.rows:
        shown = views.apply(report, views.rows_view(report, table.behind[name])[0])
        assert len(next(s for s in shown.sections if s.title == "Managed devices").rows) == n


def test_the_finding_and_the_device_page_say_why(db, two_tenants, factory):
    alpha, _ = two_tenants
    until = "2027-01-03T09:00:00Z"
    managed = [
        _device(1),
        _device(2, "inGracePeriod", complianceGracePeriodExpirationDateTime=until),
        _device(3, "inGracePeriod", complianceGracePeriodExpirationDateTime="9999-12-31T23:59:59Z"),
    ]
    _collect(db, alpha, factory, managed, {d: [(BITLOCKER, "nonCompliant")] for d in ("m1", "m2")})
    assert _details(db, alpha, "device_compliance") == {
        "m1": "Not compliant: BitLocker isn't on",
        "m2": "Not compliant, in grace period until 3 Jan 2027: BitLocker isn't on",
        "m3": "Not compliant, in grace period",
    }
    page = device_page.build(db, store.get_tenant(db, alpha), "m1", lambda key: True)
    assert "Not compliant: BitLocker isn't on." in [a.text for a in page.attention]


def test_a_certificate_that_has_run_out(db, two_tenants, factory):
    alpha, _ = two_tenants
    ran_out = dd.days_ago(10)
    managed = [
        _device(1, "compliant", lastSyncDateTime=dd.days_ago(60), managementCertificateExpirationDate=ran_out),
        # Checked in since, so it has a new one whatever the date says.
        _device(2, "compliant", lastSyncDateTime=dd.days_ago(1), managementCertificateExpirationDate=ran_out),
        _device(3, "compliant", lastSyncDateTime=dd.days_ago(60), managementCertificateExpirationDate=dd.days_ago(-90)),
        _device(4, "compliant", lastSyncDateTime=dd.days_ago(60), managementCertificateExpirationDate=None),
    ]
    _collect(db, alpha, factory, managed)
    found = _details(db, alpha, "device_checkin")
    assert set(found) == {"m1", "m3", "m4"}
    assert "it can't check in until it's enrolled again" in found["m1"] and found["m3"] == found["m4"]
    _, sections = _report(db, alpha)
    every = sections["Managed devices"]
    rows = {r[0]: dict(zip(every.columns, r, strict=True)) for r in every.rows}
    assert [n for n, r in rows.items() if r["Why"]] == ["PC-1"]
    assert rows["PC-1"]["Certificate runs out"] == ran_out[:10] and rows["PC-4"]["Certificate runs out"] == ""
    assert {"Why", "Certificate runs out"} <= set(every.optional)


def test_devices_are_read_without_their_dates_when_microsoft_refuses_them(db, two_tenants, factory):
    alpha, _ = two_tenants

    def callback(request):
        if "managementCertificateExpirationDate" in request.url:
            return 400, {}, json.dumps({"error": {"code": "BadRequest", "message": "Could not find a property"}})
        return 200, {}, json.dumps({"value": [_device(1, "compliant")]})

    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        for path in ("devices", "informationProtection/bitlocker/recoveryKeys", "directory/deviceLocalCredentials"):
            rsps.get(f"{V1}/{path}", json={"value": []})
        rsps.add_callback(responses.GET, f"{V1}/deviceManagement/managedDevices", callback=callback)
        assert _run(db, alpha, "devices", factory)[1] == "succeeded"
    assert len(_snap(db, alpha).objects("devices", "managed_device")) == 1


def test_the_first_reasons_arent_a_change(db, two_tenants, factory):
    alpha, _ = two_tenants
    _collect(db, alpha, factory, [_device(1)], status=REFUSED)
    _, before = _report(db, alpha)
    _collect(db, alpha, factory, [_device(1)], {"m1": [(BITLOCKER, "nonCompliant")]})
    _, after = _report(db, alpha)
    for title in ("Needs attention", "Managed devices", data_reports.WHY):
        for old, new in ((before, after), (after, before)):
            diff = month_changes.compare_sections(old.get(title), new.get(title))
            assert diff is None or not diff.changes, title


# -- Sync clashes ---------------------------------------------------------------------------


@pytest.fixture
def synced(monkeypatch):
    monkeypatch.setattr(gd, "ORGANIZATION", hd.ORGANIZATION)
    clashes = {
        "users": [
            hd.clash("u6", "Carl", "carl@x.com", "UserPrincipalName", userPrincipalName="carl4821@x.onmicrosoft.com"),
            hd.clash("u5", "Eve", "SMTP:Ann@x.com", userPrincipalName="eve@x.com"),
        ],
        "groups": [hd.clash("g9", "Sales", "smtp:sales@x.com")],
        "contacts": [hd.clash("c1", "A supplier", "smtp:ann@x.com")],
    }
    monkeypatch.setattr(hd, "CLASHES", clashes)


def test_sync_clashes_say_what_clashes_and_who_has_it(db, two_tenants, synced):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=hd.USERS)
    report, sections = _report(db, alpha, "hybrid")
    table = sections["Sync clashes"]
    assert [r[:5] for r in table.rows] == [
        ["A supplier", "Contact", "Email address", "ann@x.com", "ann@x.com"],
        # Its own old sign-in name isn't who it clashes with.
        ["Carl", "Account", "Sign-in name", "carl@x.com", "Not an account's main address"],
        ["Eve", "Account", "Email address", "Ann@x.com", "ann@x.com"],
        ["Sales", "Group", "Email address", "sales@x.com", "Not an account's main address"],
    ]
    assert table.rows[2][0].page_href.startswith(f"/tenants/{alpha}/users/")
    assert len(set(table.keys)) == 4 and table.flagged == 4
    tile = next(t for t in report.tiles if t.label == "Sync clashes")
    shown = views.apply(report, views.rows_view(report, tile.rows)[0])
    assert tile.value == 4 == len(next(s for s in shown.sections if s.title == "Sync clashes").rows)


def _sync(db, tenant_id, factory, clashes, org=hd.ORGANIZATION):
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        rsps.get(f"{V1}/organization", json={"value": [org]})
        rsps.get(f"{V1.replace('v1.0', 'beta')}/organization", json={"value": [org]})
        rsps.get(f"{V1}/domains", json={"value": hd.HYBRID_DOMAINS})
        for kind in ("users", "groups", "contacts"):
            status, body = clashes.get(kind, (200, {"value": []}))
            rsps.get(f"{V1}/{kind}", status=status, json=body)
        _, status = _run(db, tenant_id, "directory_sync", factory)
        return status, [c.request.url for c in rsps.calls]


def test_clashes_take_one_filtered_request_a_list_and_none_without_sync(db, two_tenants, factory):
    alpha, bravo = two_tenants
    status, urls = _sync(db, alpha, factory, {})
    asked = [u for u in urls if urlsplit(u).path.rsplit("/", 1)[-1] in ("users", "groups", "contacts")]
    assert status == "succeeded" and len(asked) == 3
    assert all("PropertyConflict" in parse_qs(urlsplit(u).query)["$filter"][0] for u in asked)
    status, urls = _sync(db, bravo, factory, {}, org=gd.ORGANIZATION)
    assert status == "succeeded" and len(urls) == 2
    assert "Sync clashes" not in _report(db, bravo, "hybrid")[1]


@pytest.mark.parametrize("answer", [REFUSED, (400, {"error": {"code": "Request_UnsupportedQuery", "message": "No"}})])
def test_clashes_microsoft_refuses_arent_shown_as_none(db, two_tenants, factory, answer):
    alpha, _ = two_tenants
    status, _ = _sync(db, alpha, factory, {"contacts": answer})
    assert status == "succeeded"
    report, sections = _report(db, alpha, "hybrid")
    assert "haven't been read" in sections["Sync clashes"].empty and not sections["Sync clashes"].rows
    assert not any(t.label == "Sync clashes" for t in report.tiles)
    unread = sections["Sync clashes"]
    found = {"value": [hd.clash("c1", "A supplier", "smtp:ann@x.com")]}
    _sync(db, alpha, factory, {"contacts": (200, found)})
    read = _report(db, alpha, "hybrid")[1]["Sync clashes"]
    assert len(read.rows) == 1 and not month_changes.compare_sections(unread, read).changes  # not new, just readable
