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
PERFORMANCE_URL = f"{GRAPH}/userExperienceAnalyticsDevicePerformance"
BETA = GRAPH.replace("/v1.0/", "/beta/")
READINESS_URL = f"{BETA}/userExperienceAnalyticsWorkFromAnywhereMetrics/allDevices/metricDevices"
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


def no_route(path: str) -> tuple[int, dict]:
    """Intune's answer for an address it doesn't have, documented or not (a real tenant's, Dec 2026)."""
    message = (
        "No OData route exists that match template ~/singleton/navigation with http verb GET for request "
        f"/DeviceFE/StatelessDeviceFEService/deviceManagement/{path}."
    )
    return 400, {"error": {"code": "BadRequest", "message": message}}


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
    """One computer a threat was found on, by the threat's ID in ``INFECTED``. ``found_on`` turns these into what
    Intune answers for a computer."""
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
        "id": device,  # Intune's device ID; deviceId comes empty
        "deviceId": None,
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
    "/v1.0/deviceManagement/managedDevices/{id}/windowsProtectionState/detectedMalwareState": {"value": []},
    "/v1.0/deviceManagement/userExperienceAnalyticsDevicePerformance": {"value": []},
    "/beta/deviceManagement/userExperienceAnalyticsWorkFromAnywhereMetrics/{id}/metricDevices": {"value": []},
}


def found_on(device: str, threats: list[dict], infected: dict[str, list[dict]]) -> list[dict]:
    """What Defender found on one computer (windowsDeviceMalwareState, whose ID is the threat's)."""
    return [
        {
            **{k: t[k] for k in ("id", "displayName", "additionalInformationUrl", "severity", "category")},
            **{k: v for k, v in on.items() if k not in ("id", "deviceName")},
            "state": "detected",
        }
        for t in threats
        for on in infected.get(t["id"], [])
        if on["id"] == device
    ]


def mock_laptops(
    rsps,
    *,
    antivirus=None,
    threats=None,
    infected=None,
    malware=None,
    performance=None,
    readiness=None,
    status=None,
    refused=(),
) -> None:
    """Antivirus on each computer (a computer without one answers 404, a tuple is an (HTTP status, body) answer), what
    was found on each, and Endpoint analytics. ``malware`` maps a computer to an answer in place of what was found on
    it, ``status`` a list's URL to an (HTTP status, body) answer, and ``refused`` names the versions that have no
    address for what was found. Addresses Intune is known to refuse answer as it does, in both versions."""
    from tests.seed import paged

    status = status or {}
    states = ANTIVIRUS if antivirus is None else antivirus
    threats = THREATS if threats is None else threats
    on = INFECTED if infected is None else infected

    def answer(found):
        if found is None:
            return 404, {}, json.dumps({"error": {"code": "ResourceNotFound", "message": "Not found"}})
        if isinstance(found, tuple):
            return found[0], {}, json.dumps(found[1])
        return 200, {}, json.dumps(found)

    def malware_on(request):
        _, version, _, _, device, *_ = request.path_url.split("/")
        if version in refused:
            return answer(no_route(f"managedDevices('{device}')/windowsProtectionState/detectedMalwareState"))
        if device in (malware or {}):
            return answer(malware[device])
        return answer({"value": found_on(device, threats, on)})

    managed = r"/(v1\.0|beta)/deviceManagement/managedDevices/[^/]+/windowsProtectionState"
    root = re.escape(GRAPH.split("/v1.0/")[0])
    for pattern, callback in (
        (f"{managed}$", lambda request: answer(states.get(request.path_url.split("/")[4]))),
        (f"{managed}/detectedMalwareState$", malware_on),
        *(
            (rf"/(v1\.0|beta)/deviceManagement/{path}$", lambda request, path=path: answer(no_route(path)))
            for path in (
                r"windowsMalwareInformation/[^/]+/deviceMalwareStates",
                "userExperienceAnalyticsWorkFromAnywhereMetrics",
                "userExperienceAnalyticsWorkFromAnywhereMetrics/allDevices",
            )
        ),
    ):
        rsps.add_callback(responses.GET, re.compile(root + pattern), callback=callback, content_type="application/json")
    # No real answer from v1.0 has been seen, so it refuses here like the list does.
    leaf = "userExperienceAnalyticsWorkFromAnywhereMetrics('allDevices')/metricDevices"
    code, body = no_route(leaf)
    rsps.get(READINESS_URL.replace("/beta/", "/v1.0/"), status=code, json=body)
    for url, given, default in (
        (PERFORMANCE_URL, performance, PERFORMANCE),
        (READINESS_URL, readiness, READINESS),
    ):
        if url in status:
            rsps.get(url, status=status[url][0], json=status[url][1])
        else:
            paged(rsps, url, default if given is None else given)
