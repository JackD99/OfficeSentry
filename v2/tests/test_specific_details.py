"""The report library's own rows on computers, phones, policies and software: each report the demo data has nothing for
is seen finding the rows it should, and only those, and a device has the same answers here as in its other reports."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports.specific.devices_tables import kind, made_up
from officesentry.reports.specific.software_tables import software_kind
from tests.devicedata import days_ago
from tests.seed import seed_tenant
from tests.specificdata import some, tell

ANN, BOB, PHONE = "LAPTOP-ANN", "LAPTOP-BOB", "Ann's iPhone"
TO_ALL = [{"kind": "all_devices", "groupId": None, "filter": None}]


def _to(*groups: str, kind: str = "group") -> list[dict]:
    return [{"kind": kind, "groupId": g, "filter": None} for g in groups]


def _mac(version: str = "15.6", **more) -> dict:
    return {"operatingSystem": "macOS", "osVersion": version, "manufacturer": "Apple", "model": "MacBook Pro"} | more


def _phone(name: str, system: str, version: str) -> dict:
    return {"like": "md3", "deviceName": name, "operatingSystem": system, "osVersion": version}


def _app(name: str) -> dict:
    return {"detected_app": {"new": {"like": "app5", "name": name}}}


# What Microsoft says instead about one thing (its kind, then its ID), and the names of the rows it should then find.
CASES = {
    "device-details-virtual": ({"managed_device": {"md1": {"model": "Virtual Machine"}}}, [ANN]),
    "device-details-servers": (
        {"managed_device": {"md1": {"operatingSystem": "Windows Server", "osVersion": "10.0.20348.1"}}},
        [ANN],
    ),
    "device-details-not-returned": (
        {"managed_device": {"md2": {"enrolledDateTime": days_ago(30), "lastSyncDateTime": days_ago(30)}}},
        [BOB],
    ),
    "device-details-exchange": ({"managed_device": {"md3": {"managementAgent": "eas"}}}, [PHONE]),
    "device-details-config-manager": (
        {
            "managed_device": {
                "md1": {"managementAgent": "configurationManagerClientMdm"},
                "md2": {"managementAgent": "mdm"},
            }
        },
        [ANN],
    ),
    "device-makes-unknown": ({"managed_device": {"md2": {"manufacturer": ""}}}, [BOB]),
    "device-names-default": (
        {
            "managed_device": {
                "md1": {"deviceName": "DESKTOP-4F7K2QX"},
                "md2": {"deviceName": "DESKTOP-HUGHES1"},  # seven letters too, but somebody's name
            }
        },
        ["DESKTOP-4F7K2QX"],
    ),
    "device-names-shared": (
        {"managed_device": {"again": {"like": "md1", "serialNumber": "OTHER"}}},
        [ANN, ANN],
    ),
    "device-serials-shared": (
        {"managed_device": {"again": {"like": "md1", "deviceName": "NEW-NAME"}}},
        [ANN, "NEW-NAME"],
    ),
    "device-space-small": (
        {"managed_device": {"md1": {"totalStorageSpaceInBytes": 128 * 10**9, "freeStorageSpaceInBytes": 10**10}}},
        [ANN],
    ),
    "computer-speed-never-restarted": ({"device_performance": {"md1": {"restarts": 0}}}, [ANN]),
    "computer-speed-unknown": ({"device_performance": {"md1": {"bootMs": -1, "loginMs": -1}}}, [ANN]),
    "encryption-off-macs": ({"managed_device": {"md1": _mac(isEncrypted=False)}}, [ANN]),
    "encryption-off-personal": ({"managed_device": {"md2": {"managedDeviceOwnerType": "personal"}}}, [BOB]),
    "defender-missing": (
        {"weakness_device": {"m-ann": {"entraId": "somebody-else", "name": "other-computer"}}},
        [ANN],
    ),
    "defender-broken": ({"weakness_device": {"m-ann": {"health": "ImpairedCommunication"}}}, [ANN]),
    "versions-behind-mac": (
        {"managed_device": {"md1": _mac("15.6"), "md2": _mac("15.6.1")}},
        [ANN],
    ),
    "versions-behind-iphone": ({"managed_device": {"new": _phone("New iPhone", "iOS", "18.6.2")}}, [PHONE]),
    "versions-behind-android": (
        {"managed_device": {"a": _phone("Old", "Android", "15"), "b": _phone("New", "Android", "16.0")}},
        ["Old"],
    ),
    "versions-behind-whole": (
        {"managed_device": {"a": _phone("New", "iOS", "19.1"), "b": _phone("Newish", "iOS", "19.0")}},
        [PHONE],
    ),
    "versions-behind-two": (
        {"managed_device": {"a": _phone("New", "iOS", "20.0"), "b": _phone("Newish", "iOS", "19.0")}},
        [PHONE],
    ),
    # Nobody has used either for 200 days, and one still holds a recovery key.
    "device-tidy-safe": (
        {"entra_device": {"ed6": {"like": "ed3", "deviceId": "d-older", "displayName": "OLDER-PC"}}},
        ["OLDER-PC"],
    ),
    "device-tidy-autopilot": (
        {
            "entra_device": {
                "ed6": {"like": "ed3", "deviceId": "d-older", "displayName": "PF4K1M2N"},  # named by its serial number
            }
        },
        ["PF4K1M2N"],
    ),
    "device-tidy-same-name": (
        {"entra_device": {"ed6": {"like": "ed3", "deviceId": "d-older"}}},
        ["OLD-PC", "OLD-PC"],
    ),
    "device-tidy-unfinished": ({"entra_device": {"ed4": {"registrationDateTime": None}}}, ["DESK-RECEPTION"]),
    "device-tidy-disagree": ({"entra_device": {"ed2": {"isCompliant": True}}}, [BOB]),
    "device-tidy-personal": ({"entra_device": {"ed3": {"trustType": "Workplace"}}}, ["OLD-PC"]),
    "device-owners-left-active": ({"managed_device": {"md2": {"lastSyncDateTime": days_ago(1)}}}, [BOB]),
    "device-owners-guests": ({"user": {"u1": {"userType": "Guest"}}}, [PHONE, ANN]),
    "people-devices-two-computers": ({"managed_device": {"again": {"like": "md1"}}}, ["ann@x.com"]),
    "people-devices-two-phones": ({"managed_device": {"again": {"like": "md3"}}}, ["ann@x.com"]),
    "people-devices-none": (
        {"user": {"u9": {"like": "u1", "userPrincipalName": "cat@x.com"}}},
        ["cat@x.com"],
    ),
    "people-devices-phone-only": (
        {"managed_device": {"md1": {"userId": "u2", "userPrincipalName": "bob@x.com"}}},
        ["ann@x.com"],
    ),
    "every-policy-reaches-nobody": (
        {"compliance_policy": {"cp-win": {"assignments": _to("gone", "gone-too")}}},
        ["Windows baseline"],
    ),
    "every-policy-new": (
        {"compliance_policy": {"cp-win": {"createdDateTime": days_ago(3)}}},
        ["Windows baseline"],
    ),
    "every-policy-changed": (
        {"compliance_policy": {"cp-win": {"lastModifiedDateTime": days_ago(3)}}},
        ["Windows baseline"],
    ),
    "every-policy-old": (
        {"compliance_policy": {"cp-win": {"lastModifiedDateTime": "2020-01-01T10:00:00Z"}}},
        ["Windows baseline"],
    ),
    "every-policy-same-name": (
        {"settings_policy": {"sc-av": {"name": "windows baseline "}}},
        ["Windows baseline", "windows baseline "],
    ),
    "policy-groups-empty": (
        {"group": {"g4": {"memberCount": 0}}},
        ["Update ring Pilot"],
    ),
    "policy-groups-deleted": (
        {"compliance_policy": {"cp-win": {"assignments": _to("gone")}}},
        ["Windows baseline"],
    ),
    "compliance-asks-some": (
        {"compliance_policy": {"second": {"like": "cp-win", "settings": {"bitLockerEnabled": True}}}},
        ["Antivirus", "Oldest version allowed", "Password", "Secure Boot"],
    ),
    "policy-clashes": (
        {
            "configuration_profile": {
                "second": {
                    "like": "ep-win",
                    "settings": {"bitLockerEncryptDevice": True, "firewallProfilePublic": "blocked"},
                }
            }
        },
        ["Firewall on public networks"],
    ),
    "app-protection-gaps-saving": (
        {"app_protection": {"T_ios-office": {"settings": {"saveAsBlocked": False}}}},
        ["iOS Outlook and Teams"],
    ),
    "app-protection-gaps-encryption": (
        {"app_protection": {"T_android-outlook": {"settings": {"encryptAppData": False, "pinRequired": False}}}},
        ["Android Outlook"],
    ),
    "app-protection-gaps-screenshots": (
        {"app_protection": {"T_android-outlook": {"settings": {"screenCaptureBlocked": False, "pinRequired": False}}}},
        ["Android Outlook"],
    ),
    "software-storage": (_app("Dropbox"), ["Dropbox"]),
    "software-vpn": (_app("NordVPN 7.12"), ["NordVPN 7.12"]),
    "software-torrents": (_app("qBittorrent 4.6.2"), ["qBittorrent 4.6.2"]),
    "software-hacking": (_app("Wireshark 4.2.0 x64"), ["Wireshark 4.2.0 x64"]),
    "software-games": (_app("Steam"), ["Steam"]),
    "software-passwords": (_app("KeePassXC"), ["KeePassXC"]),
    "software-antivirus": (_app("McAfee LiveSafe"), ["McAfee LiveSafe"]),
    "software-runtimes": (_app("Java 8 Update 401 (64-bit)"), ["Java 8 Update 401 (64-bit)"]),
    "software-databases": (_app("MySQL Server 8.0"), ["MySQL Server 8.0"]),
    "software-developer": (_app("Git"), ["Git"]),
    "software-paid": (_app("Adobe Photoshop 2025"), ["Adobe Photoshop 2025"]),
}


@pytest.fixture
def seeded(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return store.get_tenant(db, two_tenants[0])


def _table(db, tenant, report: str, title: str) -> dict[str, dict]:
    built = data_reports.build(db, tenant, report, datetime.now(UTC), opens=data_reports.everything)
    found = next(s for s in built.sections if s.title == title)
    return {str(row[0]): dict(zip(found.columns, row, strict=True)) for row in found.rows}


@pytest.mark.parametrize("key", CASES)
def test_a_report_the_demo_has_nothing_for_finds_its_rows_and_no_others(db, seeded, monkeypatch, key):
    changes, names = CASES[key]
    before = some(db, seeded, key) if key not in ("policy-clashes",) else []  # nothing is set twice at first
    assert before == []
    tell(monkeypatch, changes)
    assert some(db, seeded, key) == names


def test_a_device_has_the_answers_its_own_reports_give(db, seeded):
    here = _table(db, seeded, "device-details", "Managed devices in detail")
    whose = _table(db, seeded, "device-people", "Devices and who has them")
    there = _table(db, seeded, "devices", "Managed devices")
    guarded = _table(db, seeded, "laptop-protection", "Every computer")
    assert here.keys() == there.keys() == whose.keys() == {ANN, BOB, PHONE}
    for name, row in here.items():
        for column in ("Compliance", "Last check-in"):
            assert row[column] == there[name][column] == whose[name][column]
        assert row["Problems"] == whose[name]["Problems"]
        assert row["Protection"] == whose[name]["Protection"] == guarded.get(name, {"Protection": ""})["Protection"]


@pytest.mark.parametrize("lost", ["bitlocker", "autopilot"])
def test_no_record_is_safe_to_delete_while_something_it_could_hold_is_unread(db, seeded, monkeypatch, lost):
    """A saved key or an Autopilot registration goes with the record, so what wasn't read is never taken for nothing."""
    tell(monkeypatch, CASES["device-tidy-safe"][0])
    assert some(db, seeded, "device-tidy-safe") == ["OLDER-PC"]
    if lost == "bitlocker":
        tell(monkeypatch, {"bitlocker_status": {"status": {"state": "waiting"}}})
    else:
        tell(monkeypatch, {"autopilot_status": {"status": {"autopilot": "waiting"}}})
    assert _table(db, seeded, "device-details", "Device records in detail")["OLDER-PC"]["Safe to delete"] == "Not known"


def test_one_maker_has_one_name(db, seeded, monkeypatch):
    """Intune passes on whatever each device says its maker is."""
    makers = {"md1": "Dell Inc.", "md2": "Hewlett-Packard", "md3": "SAMSUNG"}
    tell(monkeypatch, {"managed_device": {i: {"manufacturer": m} for i, m in makers.items()}})
    rows = _table(db, seeded, "device-details", "Managed devices in detail")
    assert {name: row["Make"] for name, row in rows.items()} == {ANN: "Dell", BOB: "HP", PHONE: "Samsung"}


def test_a_group_is_only_called_deleted_when_the_groups_were_read(db, seeded, monkeypatch):
    real = data_reports.TenantSnapshot.objects
    monkeypatch.setattr(
        data_reports.TenantSnapshot,
        "objects",
        lambda snap, collector, kind: None if collector in ("groups", "group_nesting") else real(snap, collector, kind),
    )
    goes = _table(db, seeded, "policy-details", "Who each policy goes to")
    assert {row["Group state"] for row in goes.values()} == {"Everybody", "Not known"}
    assert _table(db, seeded, "policy-details", "Every policy")["Android Outlook"]["Goes to"] == "Not read"


@pytest.mark.parametrize(
    ("name", "windows_made_it"),
    [
        ("DESKTOP-4F7K2QX", True),
        ("LAPTOP-9QK2M1TZ", True),
        ("WIN-3F8KQ2LM9ZX", True),
        ("LAPTOP-HUGHES16", False),
        ("DESKTOP-FINANCE", False),
        ("DESK-RECEPTION", False),
    ],
)
def test_a_name_windows_made_up_is_told_from_one_somebody_chose(name, windows_made_it):
    assert made_up(name) is windows_made_it


@pytest.mark.parametrize(
    ("device", "expected"),
    [
        ({"operatingSystem": "Windows", "model": "Cloud PC Enterprise 2vCPU/8GB/128GB"}, "Cloud PC"),
        ({"operatingSystem": "Windows", "model": "VMware7,1"}, "Virtual machine"),
        ({"operatingSystem": "macOS", "model": "MacBook Air"}, "Laptop"),
        ({"operatingSystem": "iPadOS", "model": "iPad Pro"}, "Phone or tablet"),
        ({"operatingSystem": "Linux", "model": "Something nobody knows"}, "Computer"),
        ({"operatingSystem": "tvOS", "model": "Apple TV"}, "Something else"),
    ],
)
def test_what_sort_of_device_it_is(device, expected):
    assert kind(device) == expected


@pytest.mark.parametrize(
    "name",
    [
        "Microsoft Edge WebView2 Runtime",
        "Google Update Helper",
        "Dropbox Update Helper",
        "Zoom Outlook Plugin",
        "Microsoft Visual C++ 2015-2022 Redistributable (x64)",
        "Adobe Acrobat Reader",
        "Microsoft SQL Server 2012 Native Client",
        "Toolbox for Box",
        "Steamline Payroll",
        "Outlook for Android",
        "Boxer",
        "Digital Signage",
    ],
)
def test_software_that_only_sounds_like_a_kind_has_none(name):
    assert software_kind(name) == ""
