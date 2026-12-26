"""Apps Intune sends out, in Microsoft's documented shapes: https://learn.microsoft.com/graph/api/resources/intune-shared-mobileapp"""

from __future__ import annotations

import base64
import json
import re

from tests.intunedata import ALL_DEVICES, _target

GRAPH = "https://graph.microsoft.com"
SECRET = "KEEP-ME-OUT"  # in every note and value, and never stored


def app(id_, kind, name, publisher="Contoso", assigned=True, created="2025-03-01T09:00:00Z", changed=None, **more):
    return {
        "@odata.type": f"#microsoft.graph.{kind}",
        "id": id_,
        "displayName": name,
        "description": name,
        "publisher": publisher,
        "createdDateTime": created,
        "lastModifiedDateTime": changed or created,
        "notes": SECRET,
        "publishingState": "published",
        "isAssigned": assigned,
        **more,
    }


def group(id_):
    return _target("groupAssignmentTarget", id_)


def to(intent, id_=None):
    """Who an app goes to: a group, or every device."""
    return {"intent": intent, **(group(id_) if id_ else ALL_DEVICES)}


APPS = [
    app("app-chrome", "win32LobApp", "Google Chrome", "Google", displayVersion="140.0.7339.80"),
    app("app-7zip", "win32LobApp", "7-Zip", "Igor Pavlov", displayVersion="24.09"),
    app("app-office", "officeSuiteApp", "Microsoft 365 Apps for Windows 10 and later", "Microsoft"),
    app("app-vlc", "winGetApp", "VLC media player", "VideoLAN", packageIdentifier="XPDM1ZW6815MQM"),
    app("app-old", "windowsMobileMSI", "Old Reader", "Contoso", assigned=False, productVersion="11.0.0"),
    app("app-broken", "win32LobApp", "Payroll Client", assigned=False, publishingState="notPublished"),
    app(
        "app-outlook-ios",
        "iosVppApp",
        "Microsoft Outlook",
        "Microsoft",
        bundleId="com.microsoft.Office.Outlook",
        totalLicenseCount=50,
        usedLicenseCount=48,
        vppTokenAppleId="apple@contoso.com",
        vppTokenOrganizationName="Contoso",
    ),
    app(
        "app-teams-android",
        "androidManagedStoreApp",
        "Microsoft Teams",
        "Microsoft",
        packageId="com.microsoft.teams",
        totalLicenseCount=0,
        usedLicenseCount=0,
    ),
    # One of the public apps Intune lists for everybody. Nobody added it.
    app("app-everyones", "managedIOSStoreApp", "Adobe Acrobat", "Adobe", assigned=False, appAvailability="global"),
]
ASSIGNED = {
    "app-chrome": [to("required")],
    "app-7zip": [to("available", "g-sales"), to("uninstall", "g-old-team")],
    "app-office": [to("required", "g-sales")],
    "app-vlc": [to("available")],
    "app-outlook-ios": [to("required", "g-sales")],
    "app-teams-android": [to("available", "g-sales")],
}

DEVICE_SETTINGS = [
    {
        "@odata.type": "#microsoft.graph.iosMobileAppConfiguration",
        "id": "set-outlook-ios",
        "displayName": "Outlook on company iPhones",
        "createdDateTime": "2025-03-01T09:00:00Z",
        "lastModifiedDateTime": "2025-06-01T09:00:00Z",
        "targetedMobileApps": ["app-outlook-ios"],
        "encodedSettingXml": None,
        "settings": [
            {"appConfigKey": "com.microsoft.outlook.EmailProfile", "appConfigKeyValue": SECRET},
            {"appConfigKey": "IntuneMAMAllowedAccountsOnly", "appConfigKeyValue": "Enabled"},
        ],
    },
    {
        "@odata.type": "#microsoft.graph.androidManagedStoreAppConfiguration",
        "id": "set-teams-android",
        "displayName": "Teams on Android",
        "createdDateTime": "2025-03-01T09:00:00Z",
        "lastModifiedDateTime": "2025-03-01T09:00:00Z",
        "targetedMobileApps": ["app-teams-android"],
        "payloadJson": base64.b64encode(
            json.dumps({"managedProperty": [{"key": "sign_in", "valueString": SECRET}]}).encode()
        ).decode(),
    },
]
APP_SETTINGS = [
    {
        "@odata.type": "#microsoft.graph.targetedManagedAppConfiguration",
        "id": "A_edge",
        "displayName": "Edge on any phone",
        "createdDateTime": "2025-03-01T09:00:00Z",
        "lastModifiedDateTime": "2025-03-01T09:00:00Z",
        "customSettings": [{"name": "com.microsoft.intune.mam.managedbrowser.homepage", "value": SECRET}],
    }
]
COVERED = {  # what each policy covers: protection policies (intunedata) and app settings
    "T_ios-office": ["com.microsoft.office.outlook", "com.microsoft.skype.teams", "com.contoso.jobs"],
    "T_android-outlook": ["com.microsoft.office.outlook"],
    "A_edge": ["com.microsoft.msedge"],
}
GIVEN = {"set-outlook-ios": [group("g-sales")], "set-teams-android": [], "A_edge": [group("g-sales")]}


def mock(rsps, paged, *, apps=None, assigned=None, device_settings=None, app_settings=None, covered=None, **more):
    """Apps, settings and what each policy covers. ``given`` is who each settings policy goes to, and ``status`` maps a
    path under deviceAppManagement to an (HTTP status, body) answer instead."""
    status, settings_given = more.get("status") or {}, more.get("given", GIVEN)
    under = {
        "assignments": {**(ASSIGNED if assigned is None else assigned), **settings_given},
        "apps": {
            key: [{"id": i, "mobileAppIdentifier": {"packageId" if "android" in key else "bundleId": i}} for i in ids]
            for key, ids in (COVERED if covered is None else covered).items()
        },
    }
    for name, items, seeded in (
        ("mobileApps", apps, APPS),
        ("mobileAppConfigurations", device_settings, DEVICE_SETTINGS),
        ("targetedManagedAppConfigurations", app_settings, APP_SETTINGS),
    ):
        url = f"{GRAPH}/beta/deviceAppManagement/{name}"
        if name in status:
            rsps.get(url, status=status[name][0], json=status[name][1])
        else:
            paged(rsps, url, seeded if items is None else items)

    def callback(request):
        *_, ident, part = request.path_url.split("?")[0].split("/")
        if (answer := status.get(f"{ident}/{part}")) is not None:
            return answer[0], {}, json.dumps(answer[1])
        return 200, {}, json.dumps({"value": under[part].get(ident, [])})

    rsps.add_callback(
        "GET",
        re.compile(re.escape(f"{GRAPH}/v1.0/deviceAppManagement/") + r"[A-Za-z]+/[^/?]+/(assignments|apps)(\?.*)?$"),
        callback=callback,
        content_type="application/json",
    )
