"""The report library's reports on computers and phones: each one the demo data has nothing for is seen finding the rows
it should, and only those. The rest show their rows on the demo install."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest

from officesentry import devices, store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests.devicedata import days_ago
from tests.seed import seed_tenant

FOREVER_AGO = "2020-01-01T10:00:00Z"

# What Microsoft says instead about one thing (its kind, then its ID), and the names of the rows it should then find.
CASES = {
    "devices-macs": ({"managed_device": {"md1": {"operatingSystem": "macOS", "osVersion": "15.6"}}}, ["LAPTOP-ANN"]),
    "devices-android": (
        {"managed_device": {"md3": {"operatingSystem": "Android", "osVersion": "16"}}},
        ["Ann's iPhone"],
    ),
    "devices-new": ({"managed_device": {"md1": {"enrolledDateTime": days_ago(3)}}}, ["LAPTOP-ANN"]),
    "devices-no-user": ({"managed_device": {"md1": {"userPrincipalName": ""}}}, ["LAPTOP-ANN"]),
    "devices-quiet-90": ({"managed_device": {"md2": {"lastSyncDateTime": days_ago(100)}}}, ["LAPTOP-BOB"]),
    "devices-quiet-180": ({"managed_device": {"md2": {"lastSyncDateTime": days_ago(200)}}}, ["LAPTOP-BOB"]),
    "devices-jailbroken": ({"managed_device": {"md3": {"jailBroken": "True"}}}, ["Ann's iPhone"]),
    "device-records-off": ({"entra_device": {"ed3": {"accountEnabled": False}}}, ["OLD-PC"]),
    "device-records-new": ({"entra_device": {"ed4": {"registrationDateTime": days_ago(2)}}}, ["DESK-RECEPTION"]),
    "compliance-grace": ({"managed_device": {"md1": {"complianceState": "inGracePeriod"}}}, ["LAPTOP-ANN"]),
    "compliance-unknown": (
        {"managed_device": {"md1": {"complianceState": "unknown"}, "md3": {"complianceState": "error"}}},
        ["Ann's iPhone", "LAPTOP-ANN"],
    ),
    "compliance-failing-personal": ({"managed_device": {"md3": {"complianceState": "noncompliant"}}}, ["Ann's iPhone"]),
    "compliance-not-encrypted": ({"managed_device": {"md1": {"isEncrypted": False}}}, ["LAPTOP-ANN"]),
    "compliance-quiet": ({"managed_device": {"md1": {"lastSyncDateTime": days_ago(40)}}}, ["LAPTOP-ANN"]),
    "update-rings-slow": (
        {"configuration_profile": {"ring-broad": {"settings": {"qualityUpdatesDeferralPeriodInDays": 8}}}},
        ["Update ring Broad"],
    ),
    "update-rings-no-deadline": ({"configuration_profile": {"ring-broad": {"settings": {}}}}, ["Update ring Broad"]),
    "compliance-policies-empty": ({"compliance_policy": {"cp-win": {"settings": {}}}}, ["Windows baseline"]),
    "compliance-policies-old": (
        {"compliance_policy": {"cp-win": {"lastModifiedDateTime": FOREVER_AGO}}},
        ["Windows baseline"],
    ),
    "profiles-custom": (
        {"configuration_profile": {"mac-restrict": {"type": "macOSCustomConfiguration"}}},
        ["Mac restrictions"],
    ),
    "profiles-usb": (
        {"configuration_profile": {"ep-win": {"settings": {"storageBlockRemovableStorage": True}}}},
        ["Windows firewall"],
    ),
    "profiles-changed": (
        {"configuration_profile": {"ep-win": {"lastModifiedDateTime": days_ago(4)}}},
        ["Windows firewall"],
    ),
    "profiles-old": (
        {"configuration_profile": {"ep-win": {"lastModifiedDateTime": FOREVER_AGO}}},
        ["Windows firewall"],
    ),
    "security-policies-firewall": (
        {"settings_policy": {"sc-av": {"templateFamily": "endpointSecurityFirewall"}}},
        ["Defender antivirus"],
    ),
    "security-policies-attack-surface": (
        {"settings_policy": {"sc-av": {"templateFamily": "endpointSecurityAttackSurfaceReduction"}}},
        ["Defender antivirus"],
    ),
    "autopilot-no-tag": ({"autopilot_device": {"ap-box": {"groupTag": ""}}}, ["PF4K1M2N"]),
    "apple-links-ended": ({"apple_link": {"push certificate": {"expires": days_ago(5)}}}, ["Apple push certificate"]),
    "antivirus-cleaning": ({"antivirus_state": {"md1": {"deviceState": "rebootPending"}}}, ["LAPTOP-ANN"]),
    "laptops-can-upgrade": (
        {"windows_readiness": {"md2": {"eligibility": "capable", "failed": []}}},
        ["LAPTOP-BOB"],
    ),
    "laptops-windows-11-unknown": ({"windows_readiness": {"md2": {"eligibility": "unknown"}}}, ["LAPTOP-BOB"]),
    "threats-allowed": ({"device_threat": {"2147694406:md1": {"state": "allowed"}}}, ["LAPTOP-ANN"]),
    "threats-ransomware": ({"device_threat": {"2147735503:md2": {"category": "ransomware"}}}, ["LAPTOP-BOB"]),
    "weak-software-oldest": (
        {"weak_software": {"va-_-foxit-_-pdf_reader": {"first": days_ago(120)[:10]}}},
        ["Foxit PDF Reader"],
    ),
    "installed-apps-no-publisher": ({"detected_app": {"app5": {"publisher": None}}}, ["AnyDesk"]),
}


# These have rows in the tests' own data.
THERE = {"cloud-pcs-failed": ["Broken Cloud PC"], "cloud-pcs-leaving": ["Leaver's Cloud PC"]}


@pytest.fixture
def seeded(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return store.get_tenant(db, two_tenants[0])


@pytest.fixture
def told(monkeypatch):
    """Has Microsoft say something else about the things named."""

    def tell(changes):
        real = TenantSnapshot.objects

        def objects(snap, collector, kind):
            rows, new = real(snap, collector, kind), changes.get(kind)
            if not rows or not new:
                return rows
            assert new.keys() <= {r["_id"] for r in rows}
            return [{**r, **new.get(r["_id"], {})} for r in rows]

        monkeypatch.setattr(TenantSnapshot, "objects", objects)

    return tell


def _found(db, tenant, key, now=None) -> list[str]:
    """The names of an entry's rows, which are never all of its table's."""
    entry = ENTRIES[key]
    built = data_reports.build(db, tenant, entry.report, now or datetime.now(UTC), opens=data_reports.everything)
    found = judge(built, entry)
    assert not found.problem, found.problem
    assert len(found.rows) < len(found.section.rows)
    return sorted(str(found.section.rows[r][0]) for r in found.rows)


@pytest.mark.parametrize("key", CASES)
def test_a_report_the_demo_has_nothing_for_finds_its_rows_and_no_others(db, seeded, told, key):
    changes, names = CASES[key]
    assert _found(db, seeded, key) == []
    told(changes)
    assert _found(db, seeded, key) == names


@pytest.mark.parametrize("key", THERE)
def test_a_report_with_rows_in_the_test_data_finds_them_and_no_others(db, seeded, key):
    assert _found(db, seeded, key) == THERE[key]


def test_a_windows_version_is_ending_soon_only_as_its_date_comes_near(db, seeded):
    ann = next(r for r in devices.WINDOWS_RELEASES if r.min_build == 26200)  # LAPTOP-ANN's
    near = datetime.combine(ann.pro_end, time(), UTC) - timedelta(days=devices.SOON_DAYS)
    assert _found(db, seeded, "systems-ending", near - timedelta(days=1)) == []
    assert _found(db, seeded, "systems-ending", near) == ["Windows 11 25H2"]
