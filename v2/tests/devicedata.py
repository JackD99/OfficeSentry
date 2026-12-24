"""Device fixtures, with dates relative to now so ages stay stable."""

from datetime import UTC, datetime, timedelta


def days_ago(n: int) -> str:
    return (datetime.now(UTC) - timedelta(days=n)).strftime("%Y-%m-%dT%H:%M:%SZ")


ENTRA_DEVICES = [
    {
        "id": "ed1",
        "deviceId": "d-ann",
        "displayName": "LAPTOP-ANN",
        "operatingSystem": "Windows",
        "operatingSystemVersion": "10.0.26200.6584",
        "trustType": "AzureAd",
        "isManaged": True,
        "isCompliant": True,
        "accountEnabled": True,
        "approximateLastSignInDateTime": days_ago(1),
        "registrationDateTime": days_ago(300),
    },
    {
        "id": "ed2",
        "deviceId": "d-bob",
        "displayName": "LAPTOP-BOB",
        "operatingSystem": "Windows",
        "operatingSystemVersion": "10.0.19045.5011",
        "trustType": "AzureAd",
        "isManaged": True,
        "isCompliant": False,
        "accountEnabled": True,
        "approximateLastSignInDateTime": days_ago(45),
        "registrationDateTime": days_ago(900),
    },
    {
        "id": "ed3",
        "deviceId": "d-old",
        "displayName": "OLD-PC",
        "operatingSystem": "Windows",
        "operatingSystemVersion": "10.0.19045.3000",
        "trustType": "AzureAd",
        "isManaged": False,
        "accountEnabled": True,
        "approximateLastSignInDateTime": days_ago(200),
        "registrationDateTime": days_ago(1500),
    },
    {
        "id": "ed4",
        "deviceId": "d-desk",
        "displayName": "DESK-RECEPTION",
        "operatingSystem": "Windows",
        "operatingSystemVersion": "10.0.26200.100",
        "trustType": "ServerAd",
        "isManaged": False,
        "accountEnabled": True,
        "approximateLastSignInDateTime": days_ago(2),
        "registrationDateTime": days_ago(400),
    },
    {
        "id": "ed5",
        "deviceId": "d-phone",
        "displayName": "Ann's iPhone",
        "operatingSystem": "iOS",
        "operatingSystemVersion": "18.6",
        "trustType": "Workplace",
        "isManaged": True,
        "accountEnabled": True,
        "approximateLastSignInDateTime": days_ago(0),
        "registrationDateTime": days_ago(100),
    },
]

MANAGED_DEVICES = [
    {
        "id": "md1",
        "deviceName": "LAPTOP-ANN",
        "operatingSystem": "Windows",
        "osVersion": "10.0.26200.6584",
        "complianceState": "compliant",
        "isEncrypted": True,
        "lastSyncDateTime": days_ago(1),
        "managementCertificateExpirationDate": days_ago(-240),
        "complianceGracePeriodExpirationDateTime": "9999-12-31T23:59:59Z",
        "enrolledDateTime": days_ago(300),
        "userPrincipalName": "ann@x.com",
        "managedDeviceOwnerType": "company",
        "manufacturer": "Dell",
        "model": "Latitude 7450",
        "jailBroken": "Unknown",
        "azureADDeviceId": "d-ann",
        "serialNumber": "7GQ2ZX3",
        "totalStorageSpaceInBytes": 510_000_000_000,
        "freeStorageSpaceInBytes": 312_000_000_000,
    },
    {
        "id": "md2",
        "deviceName": "LAPTOP-BOB",
        "operatingSystem": "Windows",
        "osVersion": "10.0.19045.5011",
        "complianceState": "noncompliant",
        "isEncrypted": False,
        "lastSyncDateTime": days_ago(45),
        "managementCertificateExpirationDate": days_ago(-40),
        "complianceGracePeriodExpirationDateTime": "9999-12-31T23:59:59Z",
        "enrolledDateTime": days_ago(900),
        "userPrincipalName": "bob@x.com",
        "managedDeviceOwnerType": "company",
        "manufacturer": "HP",
        "model": "EliteBook 840 G5",
        "jailBroken": "Unknown",
        "azureADDeviceId": "d-bob",
        "serialNumber": "5CD8291KTR",
        "totalStorageSpaceInBytes": 255_000_000_000,
        "freeStorageSpaceInBytes": 9_000_000_000,
    },
    {
        "id": "md3",
        "deviceName": "Ann's iPhone",
        "operatingSystem": "iOS",
        "osVersion": "18.6",
        "complianceState": "compliant",
        "isEncrypted": True,
        "lastSyncDateTime": days_ago(0),
        "managementCertificateExpirationDate": days_ago(-265),
        "complianceGracePeriodExpirationDateTime": "9999-12-31T23:59:59Z",
        "enrolledDateTime": days_ago(100),
        "userPrincipalName": "ann@x.com",
        "managedDeviceOwnerType": "personal",
        "manufacturer": "Apple",
        "model": "iPhone 15",
        "jailBroken": "False",
        "azureADDeviceId": "d-phone",
    },
]

# The compliance settings each device fails, by its Intune ID, as (setting, state). ``compliance_settings`` and
# ``compliance_states`` turn them into Microsoft's answers.
COMPLIANCE_FAILS = {
    "md2": [
        ("Windows10CompliancePolicy.BitLockerEnabled", "nonCompliant"),
        ("Windows10CompliancePolicy.OsMinimumVersion", "nonCompliant"),
    ],
}
COMPLIANCE_SETTINGS = (
    "Windows10CompliancePolicy.BitLockerEnabled",
    "Windows10CompliancePolicy.SecureBootEnabled",
    "Windows10CompliancePolicy.OsMinimumVersion",
    "IosCompliancePolicy.PasscodeRequired",
    "DefaultDeviceCompliancePolicy.RequireRemainContact",
    "DefaultDeviceCompliancePolicy.RequireDeviceCompliancePolicyAssigned",
)


def compliance_settings(fails: dict[str, list[tuple[str, str]]]) -> list[dict]:
    """Every compliance setting with how many devices fail it (deviceCompliancePolicySettingStateSummary)."""
    states = [f for found in fails.values() for f in found]
    return [
        {
            "id": setting,
            "setting": setting,
            "settingName": setting,
            "platformType": "windows10AndLater",
            "compliantDeviceCount": 2,
            "nonCompliantDeviceCount": states.count((setting, "nonCompliant")),
            "errorDeviceCount": states.count((setting, "error")),
            "conflictDeviceCount": states.count((setting, "conflict")),
        }
        for setting in dict.fromkeys([*COMPLIANCE_SETTINGS, *(s for s, _ in states)])
    ]


def compliance_states(setting: str, fails: dict[str, list[tuple[str, str]]], managed: list[dict]) -> list[dict]:
    """One setting's state on each device (deviceComplianceSettingState)."""
    return [
        {
            "id": f"{setting}_{d['id']}",
            "setting": setting,
            "settingName": setting,
            "deviceId": d["id"],
            "deviceName": d.get("deviceName"),
            "userId": d.get("userId"),
            "userName": "Somebody",
            "userPrincipalName": d.get("userPrincipalName"),
            "state": dict(fails.get(d["id"], ())).get(setting, "compliant"),
        }
        for d in managed
    ]


# Saved BitLocker recovery keys (the list never carries the key). LAPTOP-ANN has two for its system drive;
# DESK-RECEPTION, hybrid joined and outside Intune, has none; OLD-PC's is left from long ago.
RECOVERY_KEYS = [
    {"id": "k1", "createdDateTime": days_ago(290), "deviceId": "d-ann", "volumeType": "1"},
    {"id": "k2", "createdDateTime": days_ago(20), "deviceId": "d-ann", "volumeType": "1"},
    {"id": "k3", "createdDateTime": days_ago(20), "deviceId": "d-ann", "volumeType": "2"},
    {"id": "k4", "createdDateTime": days_ago(1400), "deviceId": "d-old", "volumeType": "1"},
]

# Windows LAPS backups (the list never carries the password). LAPTOP-ANN's is under its device ID in capitals,
# LAPTOP-BOB's under an ID that isn't its device's (matched by name); DESK-RECEPTION, hybrid joined, may back
# its password up to on-premises Active Directory; OLD-PC's is left from long ago.
LAPS_BACKUPS = [
    {"id": "D-ANN", "deviceName": "LAPTOP-ANN", "lastBackupDateTime": days_ago(3), "refreshDateTime": days_ago(-27)},
    {"id": "b0b-1", "deviceName": "LAPTOP-BOB", "lastBackupDateTime": days_ago(40), "refreshDateTime": days_ago(10)},
    {"id": "d-old", "deviceName": "OLD-PC", "lastBackupDateTime": days_ago(400), "refreshDateTime": days_ago(370)},
]
