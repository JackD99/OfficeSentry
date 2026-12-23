"""Windows Autopilot and Intune enrolment (the 2.8 permission batch), with dates relative to now: a computer in use,
one still in its box, one whose setup failed, one waiting for a reset and one retired since; and enrolment
restrictions made both ways Microsoft makes them, one policy for every platform and one per platform."""

from __future__ import annotations

from tests.devicedata import days_ago

GRAPH = "https://graph.microsoft.com"
COMPUTERS_URL = f"{GRAPH}/v1.0/deviceManagement/windowsAutopilotDeviceIdentities"
POLICIES_URL = f"{GRAPH}/beta/deviceManagement/deviceEnrollmentConfigurations"
POLICIES_V1_URL = f"{GRAPH}/v1.0/deviceManagement/deviceEnrollmentConfigurations"
NO_DEVICE = "00000000-0000-0000-0000-000000000000"
EVERY_PLATFORM = "#microsoft.graph.deviceEnrollmentPlatformRestrictionsConfiguration"
ONE_PLATFORM = "#microsoft.graph.deviceEnrollmentPlatformRestrictionConfiguration"


def computer(id_, serial, state, managed=NO_DEVICE, contact=None, user="", make="Dell Inc.", model="Latitude 7450"):
    return {
        "id": id_,
        "groupTag": "Office",
        "purchaseOrderIdentifier": "PO-1042",
        "serialNumber": serial,
        "productKey": "XXXXX-KEEP-ME-OUT",
        "manufacturer": make,
        "model": model,
        "enrollmentState": state,
        "lastContactedDateTime": days_ago(contact) if contact is not None else "0001-01-01T00:00:00Z",
        "addressableUserName": "",
        "userPrincipalName": user,
        "azureActiveDirectoryDeviceId": NO_DEVICE,
        "managedDeviceId": managed,
        "displayName": "",
    }


COMPUTERS = [
    computer("ap-ann", "7GQ2ZX3", "enrolled", managed="md1", contact=1, user="ann@x.com"),
    computer("ap-box", "PF4K1M2N", "notContacted", make="LENOVO", model="ThinkPad T14 Gen 5"),
    computer("ap-failed", "5CG4210XYZ", "failed", contact=3, make="HP", model="HP EliteBook 840 G10"),
    computer("ap-reset", "8HT5BB2", "pendingReset", contact=20),
    computer("ap-gone", "9JK7CC1", "notContacted", contact=400),
]


def limits(blocked=False, personal=False, low="", high="") -> dict:
    return {
        "platformBlocked": blocked,
        "personalDeviceEnrollmentBlocked": personal,
        "osMinimumVersion": low,
        "osMaximumVersion": high,
        "blockedManufacturers": [],
        "blockedSkus": [],
    }


DEFAULT = {
    "@odata.type": EVERY_PLATFORM,
    "id": "7f1c_DefaultPlatformRestrictions",
    "displayName": "All users and all devices",
    "description": "This is the default Device Type Restriction applied with the lowest priority to all users",
    "priority": 0,
    "deviceEnrollmentConfigurationType": "platformRestrictions",
    "windowsRestriction": limits(personal=True, low="10.0.22631"),
    "windowsHomeSkuRestriction": limits(),
    "windowsMobileRestriction": limits(blocked=True),
    "macOSRestriction": limits(personal=True),
    "macRestriction": None,
    "iosRestriction": limits(low="17.0"),
    "androidForWorkRestriction": limits(),
    "androidRestriction": limits(blocked=True),
}

POLICIES = [
    DEFAULT,
    {
        "@odata.type": ONE_PLATFORM,
        "id": "a1b2_SinglePlatformRestriction",
        "displayName": "Directors' own laptops",
        "priority": 1,
        "deviceEnrollmentConfigurationType": "singlePlatformRestriction",
        "platformType": "windows",
        "platformRestriction": limits(low="10.0.22631", high="10.0.26200"),
    },
    # Others in the same list that aren't about which devices may enrol.
    {
        "@odata.type": "#microsoft.graph.deviceEnrollmentLimitConfiguration",
        "id": "7f1c_DefaultLimit",
        "displayName": "All users and all devices",
        "priority": 0,
        "deviceEnrollmentConfigurationType": "limit",
        "limit": 5,
    },
    {
        "@odata.type": "#microsoft.graph.deviceEnrollmentWindowsHelloForBusinessConfiguration",
        "id": "7f1c_DefaultWindowsHelloForBusiness",
        "displayName": "All users and all devices",
        "priority": 0,
        "deviceEnrollmentConfigurationType": "windowsHelloForBusiness",
        "pinMinimumLength": 6,
    },
]


def as_v1(p: dict) -> dict:
    """The policy as v1.0 answers it: no Android work profiles, and one platform's policy without its settings."""
    if p.get("@odata.type") == ONE_PLATFORM:
        return {k: p[k] for k in ("id", "displayName", "priority") if k in p}
    left_out = ("androidForWorkRestriction", "windowsHomeSkuRestriction", "macRestriction")
    return {k: v for k, v in p.items() if k not in (*left_out, "deviceEnrollmentConfigurationType")}
