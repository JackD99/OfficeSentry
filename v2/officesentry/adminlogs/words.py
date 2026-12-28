"""What a kept record says in words: which device action it was, which kind of setting, and what became of it.

Microsoft has no list of the words Intune and Windows 365 write, so each is told by a part of it. One nobody has seen
yet is ``OTHER`` with Microsoft's own words beside it, never a guess.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from datetime import timedelta

from .entries import Entry

OTHER = "Something else"
_CAPITALS = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_NOT_LETTERS = re.compile(r"[^a-z0-9]")


def _squash(text: str) -> str:
    return _NOT_LETTERS.sub("", text.lower())


def plain(text: str) -> str:
    """Microsoft's run-together words with spaces between them: ``NotEffectivelyEntitled``."""
    said = " ".join(_CAPITALS.sub(" ", text.replace("_", " ")).split())
    return said[:1].upper() + said[1:].lower()


def parts(e: Entry) -> tuple[str, str, str, str, str]:
    """Category, component, resource type, kind of operation and activity, as Microsoft wrote them."""
    category, component, kind = (*e.area.split("\n"), "", "", "")[:3]
    operation, activity = (*e.action.split("\n"), "", "")[:2]
    return category, component, kind, operation, activity


# -- Devices ---------------------------------------------------------------------------------------------------

WIPED, RETIRED, DELETED = "Wiped", "Retired", "Deleted from Intune"
LOCKED, LOCATED, PASSCODE = "Locked", "Located", "Passcode reset"
RESTARTED, SHUT_DOWN, SYNCED, RENAMED = "Restarted", "Shut down", "Synced", "Renamed"
KEY_ROTATED, PASSWORD_ROTATED = "BitLocker key changed", "Local admin password changed"
SCANNED, OTHER_ACTION = "Scanned for viruses", "Another action"
GONE = (WIPED, RETIRED, DELETED)
# The first that's in what was done wins, so the longer ones come first.
_ON_DEVICE = (
    ("rotatebitlocker", KEY_ROTATED),
    ("rotatelocaladmin", PASSWORD_ROTATED),
    ("cleanwindowsdevice", WIPED),
    ("wipe", WIPED),
    ("retire", RETIRED),
    ("resetpasscode", PASSCODE),
    ("removepasscode", PASSCODE),
    ("remotelock", LOCKED),
    ("lostmode", LOCKED),
    ("locatedevice", LOCATED),
    ("reboot", RESTARTED),
    ("restart", RESTARTED),
    ("shutdown", SHUT_DOWN),
    ("syncdevice", SYNCED),
    ("setdevicename", RENAMED),
    ("renamedevice", RENAMED),
    ("defenderscan", SCANNED),
)


def on_device(e: Entry) -> str:
    """What was done to a computer or phone, or "" for a record about a setting."""
    _, _, kind, operation, activity = parts(e)
    last = _squash(kind.rpartition(".")[2])
    words = activity.split()
    if last not in ("manageddevice", "windowsmanageddevice") and (
        last or not words or _squash(words[-1]) != "manageddevice"
    ):
        return ""
    did = _squash(activity)
    if found := next((said for part, said in _ON_DEVICE if part in did), ""):
        return found
    return DELETED if "delete" in did or _squash(operation) == "delete" else OTHER_ACTION


MANY_IS, MANY_WITHIN = 10, timedelta(hours=1)


def many_gone(found: Iterable[Entry]) -> Iterator[list[Entry]]:
    """Each time one person or app wiped, retired or deleted ``MANY_IS`` devices or more within an hour, oldest first.
    A device counts once: it's often wiped and then deleted."""
    by: dict[str, list[Entry]] = {}
    for e in sorted(found, key=lambda e: e.ts):
        if on_device(e) in GONE:
            by.setdefault(e.who, []).append(e)
    for some in by.values():
        i = 0
        while i < len(some):
            j = i
            while j < len(some) and some[j].at - some[i].at <= MANY_WITHIN:
                j += 1
            run = some[i:j]
            if len({t.lower() for e in run for t in e.targets}) >= MANY_IS:
                yield run
                i = j
            else:
                i += 1


# -- Intune's policies and settings ----------------------------------------------------------------------------

COMPLIANCE, SETTINGS, SECURITY = "Compliance rules", "Device settings", "Security settings"
APPS, SCRIPTS, UPDATES = "Apps", "Scripts", "Windows updates"
PROTECTION, ENROLMENT, ROLES = "App protection", "Enrolment and Autopilot", "Intune roles"
LINKS, APPROVAL = "Apple and Android links", "Second admin approval"
# In the order they're looked for: a script for macOS is in the device settings category, and an app protection policy
# among the apps.
_KINDS = (
    (APPROVAL, ("operationapproval", "multiadminapproval")),
    (SCRIPTS, ("script", "remediation", "healthscript")),
    (
        LINKS,
        ("applepush", "pushnotificationcertificate", "vpptoken", "deponboarding", "androidmanagedstore")
        + ("managedgoogleplay", "androidforwork"),
    ),
    (PROTECTION, ("appprotection", "managedapppolicy", "windowsinformationprotection")),
    (UPDATES, ("windowsupdate", "updatering", "featureupdate", "qualityupdate", "driverupdate", "softwareupdate")),
    (ENROLMENT, ("enrollment", "autopilot", "importeddeviceidentity", "devicecategory")),
    (COMPLIANCE, ("compliance",)),
    (SECURITY, ("deviceintent", "securitybaseline", "endpointsecurity", "firewall", "antivirus", "diskencryption")),
    (ROLES, ("roledefinition", "roleassignment", "rolescopetag", "devicemanagementrole")),
    (APPS, ("mobileapp", "managedapp", "officesuite", "win32lob", "appconfiguration", "ebook")),
    (SETTINGS, ("deviceconfiguration", "configurationpolicy", "grouppolicy", "deviceconfig", "settingscatalog")),
)
_BY_CATEGORY = {
    "compliance": COMPLIANCE,
    "deviceconfiguration": SETTINGS,
    "devicesetupconfiguration": SETTINGS,
    "application": APPS,
    "ebookmanagement": APPS,
    "enrollment": ENROLMENT,
    "role": ROLES,
    "softwareupdates": UPDATES,
    "deviceintent": SECURITY,
    "deviceintentsetting": SECURITY,
    "devicesecurity": SECURITY,
    "endpointprivilegemgmt": SECURITY,
}
_PROTECTS = ("iosmanagedappprotection", "androidmanagedappprotection", "defaultmanagedappprotection")


def kind(e: Entry) -> str:
    """Which part of Intune a record is about."""
    category, component, resource, _, activity = parts(e)
    said = _squash(f"{resource} {activity} {component}")
    if any(p in said for p in _PROTECTS):
        return PROTECTION
    if found := next((k for k, some in _KINDS if any(p in said for p in some)), ""):
        return found
    return _BY_CATEGORY.get(_squash(category), OTHER)


ADDED, CHANGED, REMOVED, WHO_FOR, LOOKED = "Added", "Changed", "Deleted", "Who it's for", "Looked at"
_OPERATIONS = {
    "create": ADDED,
    "delete": REMOVED,
    "patch": CHANGED,
    "update": CHANGED,
    "setreference": CHANGED,
    "removereference": CHANGED,
    "get": LOOKED,
    "search": LOOKED,
}


def change(e: Entry) -> str:
    """What became of it. A policy's assignments say who it's for, whichever way they were changed. A role's are who has
    the role, which are added and deleted like anything else."""
    _, _, resource, operation, activity = parts(e)
    if "assign" in _squash(f"{activity} {resource}") and kind(e) != ROLES:
        return WHO_FOR
    if found := _OPERATIONS.get(_squash(operation)):
        return found
    first = _squash(activity.split()[0]) if activity.split() else ""
    return _OPERATIONS.get(first, OTHER)


# -- Windows 365 -----------------------------------------------------------------------------------------------

REBUILT, RESIZED, PUT_BACK, POWER = "Rebuilt", "Resized", "Put back to an earlier time", "Turned on or off"
GRACE_ENDED, SNAPSHOT = "Grace period ended early", "Restore point"
_ON_CLOUD_PC = (
    ("reprovision", REBUILT),
    ("resize", RESIZED),
    ("snapshot", SNAPSHOT),
    ("restorepoint", SNAPSHOT),
    ("restore", PUT_BACK),
    ("graceperiod", GRACE_ENDED),
    ("rename", RENAMED),
    ("reboot", RESTARTED),
    ("restart", RESTARTED),
    ("poweron", POWER),
    ("poweroff", POWER),
    ("start", POWER),
    ("stop", POWER),
)
PLAN, IMAGE, NETWORK, MAY = "Provisioning policy", "Image", "Network connection", "What people may do"
_CLOUD_PC_SETTINGS = (
    ("provisioningpolicy", PLAN),
    ("deviceimage", IMAGE),
    ("galleryimage", IMAGE),
    ("onpremisesconnection", NETWORK),
    ("usersetting", MAY),
    ("policy", "Another policy"),
    ("setting", "Another setting"),
)


def cloud_pc_setting(e: Entry) -> str:
    """Which kind of Windows 365 setting a record is about, or "" for one about a Cloud PC."""
    _, component, resource, _, activity = parts(e)
    said = _squash(f"{resource} {activity} {component}")
    return next((k for part, k in _CLOUD_PC_SETTINGS if part in said), "")


def on_cloud_pc(e: Entry) -> str:
    did = _squash(parts(e)[4])
    return next((said for part, said in _ON_CLOUD_PC if part in did), OTHER_ACTION)


# -- Accounts in other systems ---------------------------------------------------------------------------------

MADE, SWITCHED_OFF, MARKED, TAKEN_OUT = "Created", "Switched off", "Marked for deletion", "Deleted"
_PROVISIONED = {"create": MADE, "disable": SWITCHED_OFF, "stageddelete": MARKED, "delete": TAKEN_OUT, "update": CHANGED}
# https://learn.microsoft.com/entra/identity/app-provisioning/application-provisioning-config-problem-no-users-provisioned
_WHY = {
    "noteffectivelyentitled": "Not assigned to the app, or left out by its rules",
    "duplicatesourceentries": "More than one account here matches",
    "duplicatetargetentries": "More than one account in the app matches",
}


def provisioned(e: Entry) -> str:
    return _PROVISIONED.get(e.action.lower(), OTHER)


def why(e: Entry) -> str:
    """Why an account didn't get there, from Microsoft's code for it."""
    return _WHY.get(e.why.lower()) or (plain(e.why) if e.why else "Microsoft gave no reason")
