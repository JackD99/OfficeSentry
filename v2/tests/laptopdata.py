"""Made-up answers for the laptop reports: antivirus on each computer, what it found, and Endpoint analytics.

LAPTOP-ANN is healthy and runs Windows 11. LAPTOP-BOB runs Windows 10 on a processor Windows 11 doesn't support, on a
hard disk, with antivirus out of date and a threat it couldn't remove. Dates are relative to now."""

from __future__ import annotations

import json
import re

import responses

from tests.devicedata import days_ago

GRAPH = "https://graph.microsoft.com/v1.0/deviceManagement"
MANAGED_URL = f"{GRAPH}/managedDevices"
MALWARE_URL = f"{GRAPH}/windowsMalwareInformation"
PERFORMANCE_URL = f"{GRAPH}/userExperienceAnalyticsDevicePerformance"
METRICS_URL = f"{GRAPH}/userExperienceAnalyticsWorkFromAnywhereMetrics"
CHECKS = (
    "ram",
    "storage",
    "processorCoreCount",
    "processorSpeed",
    "tpm",
    "secureBoot",
    "processorFamily",
    "processor64Bit",
    "os",
)


def antivirus(id_: str, reported: int | None = 0, **fields) -> dict:
    """One computer's windowsProtectionState: healthy unless ``fields`` say otherwise."""
    when = days_ago(reported) if reported is not None else "0001-01-01T00:00:00Z"
    return {
        "id": id_,
        "malwareProtectionEnabled": True,
        "deviceState": "clean",
        "realTimeProtectionEnabled": True,
        "networkInspectionSystemEnabled": True,
        "quickScanOverdue": False,
        "fullScanOverdue": True,
        "signatureUpdateOverdue": False,
        "rebootRequired": False,
        "fullScanRequired": False,
        "engineVersion": "1.1.25110.1",
        "signatureVersion": "1.443.512.0",
        "antiMalwareVersion": "4.18.25110.5",
        "lastQuickScanDateTime": when,
        "lastFullScanDateTime": "0001-01-01T00:00:00Z",
        "lastQuickScanSignatureVersion": "1.443.512.0",
        "lastFullScanSignatureVersion": "",
        "lastReportedDateTime": when,
        "productStatus": "noStatusFlagsSet",
        "isVirtualMachine": False,
        "tamperProtectionEnabled": True,
        **fields,
    }


def threat(id_: str, name: str, category: str = "trojan", severity: str = "severe") -> dict:
    return {
        "id": id_,
        "displayName": name,
        "additionalInformationUrl": "https://go.microsoft.com/fwlink/?linkid=37020",
        "severity": severity,
        "category": category,
        "lastDetectionDateTime": days_ago(2),
    }


def infected(device: str, name: str, state: str, first: int = 3, changed: int = 2, times: int = 1) -> dict:
    """One computer a threat was found on (malwareStateForWindowsDevice, whose ID is the device's)."""
    return {
        "id": device,
        "deviceName": name,
        "executionState": "blocked",
        "threatState": state,
        "initialDetectionDateTime": days_ago(first),
        "lastStateChangeDateTime": days_ago(changed),
        "detectionCount": times,
    }


def performance(id_: str, name: str, boot=20_000, login=15_000, blue=0, restarts=4, disk="ssd", health="meetingGoals"):
    return {
        "id": id_,
        "deviceName": name,
        "model": "",
        "manufacturer": "",
        "diskType": disk,
        "operatingSystemVersion": "10.0.26200.6584",
        "bootScore": 80,
        "coreBootTimeInMs": boot,
        "groupPolicyBootTimeInMs": 0,
        "healthStatus": health,
        "loginScore": 80,
        "coreLoginTimeInMs": login,
        "groupPolicyLoginTimeInMs": 0,
        "deviceCount": 1,
        "responsiveDesktopTimeInMs": 5_000,
        "blueScreenCount": blue,
        "restartCount": restarts,
        "averageBlueScreens": float(blue),
        "averageRestarts": float(restarts),
        "startupPerformanceScore": 80.0,
        "modelStartupPerformanceScore": 80.0,
    }


def readiness(device: str, name: str, eligibility: str, *failed: str) -> dict:
    return {
        "id": f"wfa-{device}",
        "deviceId": device,
        "deviceName": name,
        "serialNumber": "",
        "upgradeEligibility": eligibility,
        **{f"{check}CheckFailed": check in failed for check in CHECKS},
        "healthStatus": "meetingGoals",
    }


ANTIVIRUS = {
    "md1": antivirus("md1"),
    "md2": antivirus(
        "md2",
        reported=10,
        signatureUpdateOverdue=True,
        quickScanOverdue=True,
        productStatus="avSignaturesOutOfDate,noQuickScanHappenedForSpecifiedPeriod",
        tamperProtectionEnabled=False,
    ),
}
THREATS = [
    threat("2147735503", "Trojan:Win32/Wacatac.B!ml"),
    threat("2147694406", "PUADlManager:Win32/OfferCore", "potentialUnwantedSoftware", "low"),
]
INFECTED = {
    "2147735503": [infected("md2", "LAPTOP-BOB", "actionFailed", times=4)],
    "2147694406": [
        infected("md1", "LAPTOP-ANN", "quarantined", first=30, changed=30),
        infected("md-gone", "OLD-LAPTOP", "active", first=400, changed=400),  # not in Intune any more
    ],
}
PERFORMANCE = [
    performance("md1", "LAPTOP-ANN"),
    performance(
        "md2", "LAPTOP-BOB", boot=160_000, login=65_000, blue=5, restarts=22, disk="hdd", health="needsAttention"
    ),
]
READINESS = [
    readiness("md1", "LAPTOP-ANN", "upgraded"),
    readiness("md2", "LAPTOP-BOB", "notCapable", "processorFamily", "tpm"),
]

# For the recorded test tenant (tests/test_live_fixture.py), in Microsoft's documented shapes: one healthy computer,
# nothing found, and Endpoint analytics not set up.
LIVE_STAND_INS: dict[str, dict] = {
    "/v1.0/deviceManagement/managedDevices/{id}/windowsProtectionState": antivirus(
        "live", lastReportedDateTime="2026-10-12T09:00:00Z", lastQuickScanDateTime="2026-10-11T12:00:00Z"
    ),
    "/v1.0/deviceManagement/windowsMalwareInformation": {"value": []},
    "/v1.0/deviceManagement/userExperienceAnalyticsDevicePerformance": {"value": []},
    "/v1.0/deviceManagement/userExperienceAnalyticsWorkFromAnywhereMetrics": {"value": []},
    "/v1.0/deviceManagement/userExperienceAnalyticsWorkFromAnywhereMetrics/{id}/metricDevices": {"value": []},
}


def mock_laptops(
    rsps, *, antivirus=None, threats=None, infected=None, performance=None, readiness=None, metrics=None, status=None
) -> None:
    """Antivirus on each computer (a computer without one answers 404, a tuple is an (HTTP status, body) answer), the
    threats and the computers each was on, and Endpoint analytics. ``status`` maps a list's URL to an (HTTP status,
    body) answer instead."""
    from tests.seed import paged

    status = status or {}
    states = ANTIVIRUS if antivirus is None else antivirus
    on = INFECTED if infected is None else infected

    def answer(found):
        if found is None:
            return 404, {}, json.dumps({"error": {"code": "ResourceNotFound", "message": "Not found"}})
        if isinstance(found, tuple):
            return found[0], {}, json.dumps(found[1])
        return 200, {}, json.dumps(found)

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(MANAGED_URL) + r"/[^/]+/windowsProtectionState$"),
        callback=lambda request: answer(states.get(request.path_url.split("/")[4])),
        content_type="application/json",
    )
    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(MALWARE_URL) + r"/[^/]+/deviceMalwareStates$"),
        callback=lambda request: answer(
            found if isinstance(found := on.get(request.path_url.split("/")[4], []), tuple) else {"value": found}
        ),
        content_type="application/json",
    )
    for url, given, default in (
        (MALWARE_URL, threats, THREATS),
        (PERFORMANCE_URL, performance, PERFORMANCE),
        (METRICS_URL, metrics, [{"id": "allDevices"}]),
        (f"{METRICS_URL}/allDevices/metricDevices", readiness, READINESS),
    ):
        if url in status:
            rsps.get(url, status=status[url][0], json=status[url][1])
        else:
            paged(rsps, url, default if given is None else given)
