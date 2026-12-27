"""The apps on each computer, and the work apps people use on phones, in Microsoft's documented shapes:
https://learn.microsoft.com/graph/api/resources/intune-shared-manageddevice (its ``detectedApps``) and
https://learn.microsoft.com/graph/api/resources/intune-mam-managedappregistration"""

from __future__ import annotations

import json
import re
from urllib.parse import unquote

from tests.devicedata import days_ago

BETA = "https://graph.microsoft.com/beta"
PASSCODE = "KEEP-ME-OUT"  # in what Microsoft sends when nobody says which fields to send, and never stored
PHONE_NAME = "Ann Smith's own iPhone"  # nor is this
GB = 2**30


def found(name: str, version: str = "1.0", publisher: str = "Contoso", platform: str = "windows") -> dict:
    ident = f"{name}|{version}".lower().replace(" ", "-")
    return {
        "id": ident,
        "displayName": name,
        "version": version,
        "publisher": publisher,
        "platform": platform,
        "sizeInByte": 1,
        "deviceCount": 9,
    }


CHROME = found("Google Chrome", "143.0.7499.41", "Google LLC")
OLD_CHROME = found("Google Chrome", "139.0.7258.67", "Google LLC")
ZIP = found("7-Zip 24.09 (x64)", "24.09", "Igor Pavlov")
ANYDESK = found("AnyDesk", "9.0.5", "AnyDesk Software GmbH")
STEAM = found("Steam", "2.10.91.91", "Valve Corporation")


def computer(ident: str, *apps: dict, memory: int = 16 * GB, sku: int = 48, owner: str = "company", **more) -> dict:
    """One of Intune's devices as its own request answers."""
    return {
        "id": ident,
        "managedDeviceOwnerType": owner,
        "physicalMemoryInBytes": memory,
        "skuFamily": "Professional",
        "skuNumber": sku,
        "detectedApps": list(apps),
        **more,
    }


COMPUTERS = [
    computer("md1", CHROME, ZIP, STEAM),
    computer("md2", OLD_CHROME, ANYDESK, memory=4 * GB, sku=101),
]


def used(ident: str, user: str, app: str, phone: str, *, system="ios", days=1, flagged=False, **more) -> dict:
    """An app that checked in with its protection policy."""
    field = "bundleId" if system == "ios" else "packageId"
    return {
        "@odata.type": f"#microsoft.graph.{system}ManagedAppRegistration",
        "id": ident,
        "userId": user,
        "appIdentifier": {"@odata.type": f"#microsoft.graph.{system}MobileAppIdentifier", field: app},
        "applicationVersion": "5.2541.0",
        "deviceType": "iPhone" if system == "ios" else "Android",
        "deviceName": PHONE_NAME,
        "platformVersion": "26.1" if system == "ios" else "16",
        "deviceTag": phone,
        "managedDeviceId": "",
        "azureADDeviceId": "",
        "createdDateTime": days_ago(200),
        "lastSyncDateTime": days_ago(days),
        "flaggedReasons": ["rootedDevice"] if flagged else ["none"],
        "version": "1",
        **more,
    }


PHONES = [
    used("reg1", "u1", "com.microsoft.Office.Outlook", "tag-1", managedDeviceId="md3"),
    used("reg2", "u1", "com.microsoft.skype.teams", "tag-1", azureADDeviceId="d-phone"),
    used("reg3", "u2", "com.microsoft.office.outlook", "tag-2", system="android", days=120),
]


def _error(status: int) -> tuple[int, dict, str]:
    return status, {}, json.dumps({"error": {"code": "Error", "message": f"Microsoft answered {status}"}})


def mock(rsps, *, computers=None, phones=None, status=None, asked=None) -> None:
    """Both, as Microsoft answers. ``status`` gives an error instead: for a computer by its ID, for its apps in a
    request of their own by "<ID>/detectedApps", for asking both at once by "expand", for every computer by "*", and
    for the phones by "phones". Each request's address is added to ``asked``."""
    status = status or {}
    known = {c["id"]: c for c in (COMPUTERS if computers is None else computers)}

    def one(request):
        if asked is not None:
            asked.append(unquote(request.url))
        path = unquote(request.url.split("?")[0]).split("/managedDevices/")[1]
        ident, _, part = path.partition("/")
        wants = request.params.get("$expand", "")
        for key in (path, "*", *(["expand"] if wants else [])):
            if key in status:
                return _error(status[key])
        if ident not in known:
            return _error(404)
        apps = known[ident]["detectedApps"]
        if part:
            return 200, {}, json.dumps({"value": apps})
        fields = request.params.get("$select", "").split(",")
        body = {k: v for k, v in known[ident].items() if k in fields}
        if "$select" not in request.params:
            body = {**known[ident], "deviceActionResults": [{"actionName": "resetPasscode", "passcode": PASSCODE}]}
        return 200, {}, json.dumps({**body, **({"detectedApps": apps} if wants else {})})

    rsps.add_callback(
        "GET",
        re.compile(re.escape(f"{BETA}/deviceManagement/managedDevices/") + r"[^/?]+(/detectedApps)?(\?.*)?$"),
        callback=one,
        content_type="application/json",
    )

    def registrations(request):
        if asked is not None:
            asked.append(unquote(request.url))
        if "phones" in status:
            return _error(status["phones"])
        fields = request.params.get("$select")
        if fields and "phone fields" in status:
            return _error(status["phone fields"])
        rows = PHONES if phones is None else phones
        keep = set((fields or "").split(",")) | {"@odata.type"}
        return 200, {}, json.dumps({"value": [{k: v for k, v in r.items() if not fields or k in keep} for r in rows]})

    rsps.add_callback(
        "GET",
        re.compile(re.escape(f"{BETA}/deviceAppManagement/managedAppRegistrations") + r"(\?.*)?$"),
        callback=registrations,
        content_type="application/json",
    )
