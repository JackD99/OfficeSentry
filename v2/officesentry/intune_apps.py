"""The apps Intune sends out (``collectors/intune_apps.py``), in words: what kind each is, what it runs on, who it
goes to, and the names of the phone apps a protection policy covers."""

from __future__ import annotations

from .snapshot import TenantSnapshot

COLLECTOR = "intune_apps"
# The parts, read separately, as they're named in the collection's log.
APPS, SETTINGS, COVERED = "apps in Intune", "app settings policies", "apps under protection"

ANY = "Any"
WINDOWS, MAC, APPLE, ANDROID = "Windows", "macOS", "iOS and iPadOS", "Android"
# Microsoft's type -> what it is, and what it runs on.
KINDS = {
    "win32LobApp": ("Windows installer", WINDOWS),
    "win32CatalogApp": ("From Intune's catalogue", WINDOWS),
    "windowsMobileMSI": ("Windows installer (MSI)", WINDOWS),
    "windowsUniversalAppX": ("Windows app package", WINDOWS),
    "windowsAppX": ("Windows app package", WINDOWS),
    "winGetApp": ("Microsoft Store", WINDOWS),
    "windowsStoreApp": ("Microsoft Store", WINDOWS),
    "microsoftStoreForBusinessApp": ("Microsoft Store for Business", WINDOWS),
    "officeSuiteApp": ("Microsoft 365 apps", WINDOWS),
    "windowsMicrosoftEdgeApp": ("Microsoft Edge", WINDOWS),
    "windowsWebApp": ("Web link", WINDOWS),
    "macOSOfficeSuiteApp": ("Microsoft 365 apps", MAC),
    "macOSMicrosoftEdgeApp": ("Microsoft Edge", MAC),
    "macOSMicrosoftDefenderApp": ("Microsoft Defender", MAC),
    "macOSLobApp": ("Mac installer", MAC),
    "macOSDmgApp": ("Mac installer", MAC),
    "macOSPkgApp": ("Mac installer", MAC),
    "macOsVppApp": ("Bought from Apple", MAC),
    "macOSWebClip": ("Web link", MAC),
    "iosVppApp": ("Bought from Apple", APPLE),
    "iosStoreApp": ("App Store", APPLE),
    "iosLobApp": ("Your own app", APPLE),
    "iosiPadOSWebClip": ("Web link", APPLE),
    "managedIOSStoreApp": ("App Store", APPLE),
    "managedIOSLobApp": ("Your own app", APPLE),
    "androidManagedStoreApp": ("Google Play", ANDROID),
    "androidManagedStoreWebApp": ("Web link", ANDROID),
    "androidStoreApp": ("Google Play", ANDROID),
    "androidForWorkApp": ("Google Play", ANDROID),
    "androidLobApp": ("Your own app", ANDROID),
    "managedAndroidStoreApp": ("Google Play", ANDROID),
    "managedAndroidLobApp": ("Your own app", ANDROID),
    "webApp": ("Web link", ANY),
}
INTENTS = {
    "required": "Installed",
    "available": "Offered",
    "availableWithoutEnrollment": "Offered",
    "uninstall": "Removed",
}

# The phone apps people open work email and files in, by their store IDs: Apple's and Android's.
PHONE_APPS = {
    "Outlook": ("com.microsoft.office.outlook", "com.microsoft.office.outlook"),
    "Teams": ("com.microsoft.skype.teams", "com.microsoft.teams"),
    "OneDrive": ("com.microsoft.skydrive", "com.microsoft.skydrive"),
    "SharePoint": ("com.microsoft.sharepoint", "com.microsoft.sharepoint"),
    "Edge": ("com.microsoft.msedge", "com.microsoft.emmx"),
    "Microsoft 365 Copilot": ("com.microsoft.officemobile", "com.microsoft.office.officehubrow"),
    "Word": ("com.microsoft.office.word", "com.microsoft.office.word"),
    "Excel": ("com.microsoft.office.excel", "com.microsoft.office.excel"),
    "PowerPoint": ("com.microsoft.office.powerpoint", "com.microsoft.office.powerpoint"),
    "OneNote": ("com.microsoft.onenote", "com.microsoft.office.onenote"),
    "To Do": ("com.microsoft.to-do", "com.microsoft.todos"),
    "Planner": ("com.microsoft.planner", "com.microsoft.planner"),
    "Loop": ("com.microsoft.loop", "com.microsoft.loop"),
    "Power BI": ("com.microsoft.powerbimobile", "com.microsoft.powerbim"),
}
PLATFORMS = ("iOS", "Android")  # as an app protection policy is stored, in the order of the IDs above


def status(snap: TenantSnapshot) -> dict[str, str] | None:
    """The state of each part (read, waiting, unavailable or failed); None when never collected."""
    rows = snap.objects(COLLECTOR, "intune_app_status")
    if rows is None:
        return None
    return {part: str((rows[0] if rows else {}).get(part)) for part in (APPS, SETTINGS, COVERED)}


def kind(app: dict) -> tuple[str, str]:
    """What an app is and what it runs on."""
    return KINDS.get(app.get("type"), ("Another kind", ANY))


def phone_app(identifier: str, platform: str) -> str:
    """A phone app's name from its store ID, or the ID itself for one that isn't in the list."""
    at = PLATFORMS.index(platform) if platform in PLATFORMS else 0
    return next((name for name, ids in PHONE_APPS.items() if ids[at] == identifier.lower()), identifier)
