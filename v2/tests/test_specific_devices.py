"""The report library's reports on computers and phones: each one the demo data has nothing for is seen finding the rows
it should, and only those. The rest show their rows on the demo install."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest

from officesentry import devices, store
from tests.devicedata import days_ago
from tests.seed import seed_tenant
from tests.specificdata import some, tell

FOREVER_AGO = "2020-01-01T10:00:00Z"

# What Microsoft says instead about one thing (its kind, then its ID), and the names of the rows it should then find.
CASES = {
    "devices-new": ({"managed_device": {"md1": {"enrolledDateTime": days_ago(3)}}}, ["LAPTOP-ANN"]),
    "devices-no-user": ({"managed_device": {"md1": {"userPrincipalName": ""}}}, ["LAPTOP-ANN"]),
    "devices-quiet-90": ({"managed_device": {"md2": {"lastSyncDateTime": days_ago(100)}}}, ["LAPTOP-BOB"]),
    "devices-jailbroken": ({"managed_device": {"md3": {"jailBroken": "True"}}}, ["Ann's iPhone"]),
    "device-records-off": ({"entra_device": {"ed3": {"accountEnabled": False}}}, ["OLD-PC"]),
    "device-records-new": ({"entra_device": {"ed4": {"registrationDateTime": days_ago(2)}}}, ["DESK-RECEPTION"]),
    "compliance-grace": ({"managed_device": {"md1": {"complianceState": "inGracePeriod"}}}, ["LAPTOP-ANN"]),
    "compliance-unknown": (
        {"managed_device": {"md1": {"complianceState": "unknown"}, "md3": {"complianceState": "error"}}},
        ["Ann's iPhone", "LAPTOP-ANN"],
    ),
    "compliance-not-encrypted": ({"managed_device": {"md1": {"isEncrypted": False}}}, ["LAPTOP-ANN"]),
    "compliance-quiet": ({"managed_device": {"md1": {"lastSyncDateTime": days_ago(40)}}}, ["LAPTOP-ANN"]),
    "update-rings-slow": (
        {"configuration_profile": {"ring-broad": {"settings": {"qualityUpdatesDeferralPeriodInDays": 8}}}},
        ["Update ring Broad"],
    ),
    "update-rings-no-deadline": ({"configuration_profile": {"ring-broad": {"settings": {}}}}, ["Update ring Broad"]),
    "compliance-policies-empty": ({"compliance_policy": {"cp-win": {"settings": {}}}}, ["Windows baseline"]),
    "profiles-custom": (
        {"configuration_profile": {"mac-restrict": {"type": "macOSCustomConfiguration"}}},
        ["Mac restrictions"],
    ),
    "profiles-usb": (
        {"configuration_profile": {"ep-win": {"settings": {"storageBlockRemovableStorage": True}}}},
        ["Windows firewall"],
    ),
    "autopilot-no-tag": ({"autopilot_device": {"ap-box": {"groupTag": ""}}}, ["PF4K1M2N"]),
    "antivirus-cleaning": ({"antivirus_state": {"md1": {"deviceState": "rebootPending"}}}, ["LAPTOP-ANN"]),
    "laptops-can-upgrade": (
        {"windows_readiness": {"md2": {"eligibility": "capable", "failed": []}}},
        ["LAPTOP-BOB"],
    ),
    "threats-allowed": ({"device_threat": {"2147694406:md1": {"state": "allowed"}}}, ["LAPTOP-ANN"]),
    "threats-ransomware": ({"device_threat": {"2147735503:md2": {"category": "ransom"}}}, ["LAPTOP-BOB"]),
    "weak-software-oldest": (
        {"weak_software": {"va-_-foxit-_-pdf_reader": {"first": days_ago(120)[:10]}}},
        ["Foxit PDF Reader"],
    ),
}


# These have rows in the tests' own data.
THERE = {"cloud-pcs-failed": ["Broken Cloud PC"], "cloud-pcs-leaving": ["Leaver's Cloud PC"]}
# This one has rows as a date comes near.
NEAR = {"systems-ending": ["Windows 11 25H2"]}


@pytest.fixture
def seeded(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return store.get_tenant(db, two_tenants[0])


@pytest.mark.parametrize("key", CASES)
def test_a_report_the_demo_has_nothing_for_finds_its_rows_and_no_others(db, seeded, monkeypatch, key):
    changes, names = CASES[key]
    assert some(db, seeded, key) == []
    tell(monkeypatch, changes)
    assert some(db, seeded, key) == names


@pytest.mark.parametrize("key", THERE)
def test_a_report_with_rows_in_the_test_data_finds_them_and_no_others(db, seeded, key):
    assert some(db, seeded, key) == THERE[key]


@pytest.mark.parametrize("key", NEAR)
def test_a_windows_version_is_ending_soon_only_as_its_date_comes_near(db, seeded, key):
    ann = next(r for r in devices.WINDOWS_RELEASES if r.min_build == 26200)  # LAPTOP-ANN's
    near = datetime.combine(ann.pro_end, time(), UTC) - timedelta(days=devices.SOON_DAYS)
    assert some(db, seeded, key, near - timedelta(days=1)) == []
    assert some(db, seeded, key, near) == NEAR[key]
