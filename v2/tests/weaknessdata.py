"""Made-up answers from Defender for Endpoint's API, in the shapes Microsoft documents: devices, the software on each,
its weaknesses and what Defender recommends.

LAPTOP-ANN has an old Chrome, with one weakness whose attack is in a kit. LAPTOP-BOB has that Chrome too, a PDF reader
with no update out yet, and an Office that lost support. LAPTOP-CAT has nothing wrong, LAPTOP-DAN has told Defender
nothing about its software, and Defender has only noticed PRINTER-1 on the network. Dates are relative to now.

https://learn.microsoft.com/defender-endpoint/api/get-assessment-software-vulnerabilities and its neighbours."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import responses

from tests.devicedata import days_ago

HOST = "https://api.security.microsoft.com"
DEVICES_URL = f"{HOST}/api/machines"
SOFTWARE_URL = f"{HOST}/api/machines/SoftwareInventoryByMachine"
WEAKNESSES_URL = f"{HOST}/api/machines/SoftwareVulnerabilitiesByMachine"
ADVICE_URL = f"{HOST}/api/recommendations"
URLS = (DEVICES_URL, SOFTWARE_URL, WEAKNESSES_URL, ADVICE_URL)
# Microsoft's older name for the same host, which its links to the next page can carry.
OLD_HOST = "https://api.securitycenter.microsoft.com"


def error(status: int, code: str, message: str = "x") -> tuple[int, dict]:
    return status, {"error": {"code": code, "message": message, "target": "|7a1b"}}


REFUSED = error(403, "Forbidden", "The application does not have any of the required application permissions")
UNLICENSED = error(403, "DisabledFeature", "Tenant feature isn't enabled")
NOT_FOUND = error(404, "ResourceNotFound", "No recent machines")
BROKEN = error(400, "BadRequest", "Something was wrong with the request")


def _ago(days: int, form: str = "%Y-%m-%d %H:%M:%S") -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime(form)


def device(id_: str, name: str, entra: str | None = None, seen: int = 0, **fields) -> dict:
    return {
        "id": id_,
        "computerDnsName": name,
        "firstSeen": days_ago(200),
        "lastSeen": days_ago(seen),
        "osPlatform": "Windows11",
        "version": "25H2",
        "osProcessor": "x64",
        "lastIpAddress": "10.0.0.7",
        "lastExternalIpAddress": "203.0.113.7",
        "osBuild": 26200,
        "healthStatus": "Active",
        "onboardingStatus": "onboarded",
        "rbacGroupId": 0,
        "rbacGroupName": None,
        "riskScore": "None",
        "exposureLevel": "Medium",
        "aadDeviceId": entra,
        "machineTags": [],
        **fields,
    }


def installed(
    device: str, vendor: str, name: str, version: str = "1.0", weaknesses: int = 0, ends=None, **fields
) -> dict:
    """One row of the software inventory. ``ends`` is (Microsoft's status, days from now) for software losing
    support."""
    return {
        "deviceId": device,
        "rbacGroupId": 0,
        "rbacGroupName": "Unassigned",
        "deviceName": device,
        "osPlatform": "Windows11",
        "softwareVendor": vendor,
        "softwareName": name,
        "softwareVersion": version,
        "numberOfWeaknesses": weaknesses,
        "diskPaths": [f"C:\\Users\\ann.private\\AppData\\{name}.exe"],
        "registryPaths": ["HKEY_USERS\\S-1-5-21-1111\\SOFTWARE\\Private"],
        "softwareFirstSeenTimestamp": _ago(150),
        "endOfSupportStatus": ends[0] if ends else "None",
        "endOfSupportDate": _ago(-ends[1], "%Y-%m-%dT00:00:00+00:00") if ends else None,
        **fields,
    }


def weakness(
    device: str,
    vendor: str,
    name: str,
    cve: str | None,
    severity: str = "High",
    attack: str = "NoExploit",
    update: str | None = None,
    fixed: bool = True,
    found: int = 20,
    score: float = 8.8,
    **fields,
) -> dict:
    """One row of the weaknesses export: one CVE, or none, in one copy of a piece of software on one device."""
    return {
        "id": f"{device}_{vendor}_{name}_1.0_{cve}",
        "deviceId": device,
        "rbacGroupId": 0,
        "rbacGroupName": "Unassigned",
        "deviceName": device,
        "osPlatform": "Windows11",
        "osVersion": "10.0.26200.6584",
        "osArchitecture": "x64",
        "softwareVendor": vendor,
        "softwareName": name,
        "softwareVersion": "1.0",
        "cveId": cve,
        "vulnerabilitySeverityLevel": severity,
        "recommendedSecurityUpdate": update,
        "recommendedSecurityUpdateId": None,
        "recommendedSecurityUpdateUrl": None,
        "diskPaths": [f"C:\\Users\\ann.private\\AppData\\{name}.exe"],
        "registryPaths": ["HKEY_USERS\\S-1-5-21-1111\\SOFTWARE\\Private"],
        "lastSeenTimestamp": _ago(0),
        "firstSeenTimestamp": _ago(found),
        "endOfSupportStatus": None,
        "endOfSupportDate": None,
        "exploitabilityLevel": attack,
        "recommendationReference": f"va-_-{vendor}-_-{name}",
        "cvssScore": score,
        "securityUpdateAvailable": fixed,
        **fields,
    }


def advice(vendor: str, name: str, title: str, text: str, version: str | None = None, **fields) -> dict:
    return {
        "id": f"va-_-{vendor}-_-{name}",
        "productName": name,
        "recommendationName": text,
        "weaknesses": 2,
        "vendor": vendor,
        "recommendedVersion": version,
        "recommendedVendor": "",
        "recommendedProgram": "",
        "recommendationCategory": "Application",
        "subCategory": "",
        "severityScore": 0,
        "publicExploit": False,
        "activeAlert": False,
        "associatedThreats": [],
        "remediationType": "Update",
        "status": "Active",
        "configScoreImpact": 0,
        "exposureImpact": 3.2,
        "totalMachineCount": 3,
        "exposedMachinesCount": 2,
        "nonProductivityImpactedAssets": 0,
        "relatedComponent": title,
        "hasUnpatchableCve": False,
        **fields,
    }


DEVICES = [
    device("m-ann", "laptop-ann.contoso.com", "d-ann"),
    device("m-bob", "laptop-bob.contoso.com", "d-bob", seen=45, osPlatform="Windows10", version="22H2"),
    device("m-cat", "laptop-cat.contoso.com"),
    device("m-dan", "laptop-dan.contoso.com", healthStatus="NoSensorData"),
    device("m-prn", "printer-1", onboardingStatus="CanBeOnboarded", osPlatform="Linux", version=None),
]
SOFTWARE = [
    installed("m-ann", "google", "chrome", weaknesses=3),
    installed("m-ann", "microsoft", "windows_11"),
    installed("m-bob", "google", "chrome", weaknesses=2),
    installed("m-bob", "foxit", "pdf_reader", weaknesses=1),
    installed("m-bob", "microsoft", "office", "16.0", ends=("EOS Version", -70)),
    installed("m-bob", "microsoft", "office", "15.0", ends=("EOS Version", -900)),
    installed("m-bob", "contoso", "scanner", ends=("Upcoming EOS Software", 60)),
    installed("m-cat", "microsoft", "windows_11"),
]
WEAKNESSES = [
    weakness("m-ann", "google", "chrome", "CVE-2026-1001", "Critical", "ExploitIsInKit", found=40, score=9.6),
    weakness("m-ann", "google", "chrome", "CVE-2026-1002"),
    weakness("m-ann", "google", "chrome", "CVE-2026-1003", "Medium", score=5.4),
    weakness("m-ann", "microsoft", "windows_11", None, None, None, score=None),  # software with none has a row too
    weakness("m-bob", "google", "chrome", "CVE-2026-1001", "Critical", "ExploitIsInKit", score=9.6),
    weakness("m-bob", "google", "chrome", "CVE-2026-1002"),
    weakness("m-bob", "foxit", "pdf_reader", "CVE-2026-2001", "High", fixed=False),
]
ADVICE = [
    advice("google", "chrome", "Google Chrome", "Update Google Chrome to version 143.0.1", "143.0.1"),
    advice("microsoft", "windows_11", "Windows 11", "Update Windows 11"),
]


def pages(url: str, items: list, size: int | None = None):
    """Answers ``items`` a page at a time, with links to the next page as Microsoft gives them."""

    def callback(request):
        from tests.seed import PAGE

        most = size or PAGE
        start = int(parse_qs(urlsplit(request.url).query).get("$skiptoken", ["0"])[0])
        body = {"@odata.context": f"{HOST}/api/$metadata#Items", "value": items[start : start + most]}
        if start + most < len(items):
            body["@odata.nextLink"] = f"{url.replace(HOST, OLD_HOST)}?pagesize={most}&$skiptoken={start + most}"
        return 200, {}, json.dumps(body)

    return callback


def mock_weaknesses(rsps, *, devices=None, software=None, weaknesses=None, advice=None, status=None) -> None:
    """Defender's four lists. ``status`` maps a list's URL to an (HTTP status, body) answer instead."""
    status = status or {}
    for url, given, default in (
        (DEVICES_URL, devices, DEVICES),
        (SOFTWARE_URL, software, SOFTWARE),
        (WEAKNESSES_URL, weaknesses, WEAKNESSES),
        (ADVICE_URL, advice, ADVICE),
    ):
        if url in status:
            rsps.get(url, status=status[url][0], json=status[url][1])
        else:
            rsps.add_callback(
                responses.GET,
                url,
                callback=pages(url, default if given is None else given),
                content_type="application/json",
            )
