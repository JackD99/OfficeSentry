"""Why a device isn't compliant, in words: the settings Intune says it fails, and what puts each right.

Intune names a setting by its policy type and property (``Windows10CompliancePolicy.BitLockerEnabled``). ``WORDS`` has
the ones Microsoft documents; any other (a custom compliance script's, or one Microsoft adds) is shown by its own name.
The reasons are read by ``collectors/compliance_reasons.py`` in the same run as the devices.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from . import devices
from .snapshot import TenantSnapshot
from .text import listed

STATUS = "compliance_reasons_status"  # one object, "status": {"state": one of the below}
REASONS = "compliance_reason"  # one per device, by its Intune ID: {"fails": [{"setting", "name", "state"}]}
READ, PART, NOT_ASKED, REFUSED, FAILED = "read", "part", "not_asked", "refused", "failed"
SHOWN = (READ, PART, NOT_ASKED)  # the states in which a report says why

FAILS = "nonCompliant"
FAILING = (FAILS, "error", "conflict")  # after a week in error Intune calls the device not compliant
NOT_MET = ("noncompliant", "inGracePeriod")  # a device's own state (``complianceState``)
CERTIFICATE_OUT = "Management certificate has run out"

_ANTIVIRUS = "Turn on Microsoft Defender Antivirus, or check that the antivirus in use reports to Windows Security."
_PIN = "Ask the person to set one that meets the policy. Their device asks for it at the next check-in."
_UPDATE = "Update the device. If it can't take the update, plan to replace it."
_PLAY = "Update Google Play services and restart. A device that still fails may be rooted or altered."
# property, lower case: (what it's about, what's wrong, what puts it right)
WORDS: dict[str, tuple[str, str, str]] = {
    "bitlockerenabled": (
        "BitLocker",
        "BitLocker isn't on",
        "Turn BitLocker on. If it's already on, restart the computer: Windows only reports it when it starts.",
    ),
    "storagerequireencryption": (
        "Encryption",
        "Storage isn't encrypted",
        "Turn on encryption (BitLocker or FileVault) and let it finish.",
    ),
    "securebootenabled": (
        "Secure Boot",
        "Secure Boot is off",
        "Turn Secure Boot on in the computer's firmware, then restart it.",
    ),
    "codeintegrityenabled": (
        "Code integrity",
        "Code integrity is off",
        "Restart the computer. If it still fails, look for test signing or an old driver.",
    ),
    "tpmrequired": ("The security chip (TPM)", "No security chip (TPM)", "Turn the TPM on in the computer's firmware."),
    "osminimumversion": ("The system version", "System is older than the policy allows", _UPDATE),
    "osminimumbuildversion": ("The system version", "System is older than the policy allows", _UPDATE),
    "mobileosminimumversion": ("The system version", "System is older than the policy allows", _UPDATE),
    "validoperatingsystembuildranges": ("The system version", "System version isn't one the policy allows", _UPDATE),
    "osmaximumversion": (
        "The system version",
        "System is newer than the policy allows",
        "Raise the highest version in the compliance policy.",
    ),
    "osmaximumbuildversion": (
        "The system version",
        "System is newer than the policy allows",
        "Raise the highest version in the compliance policy.",
    ),
    "minandroidsecuritypatchlevel": ("Android's security patch", "Android security patch is too old", _UPDATE),
    "passwordrequired": ("The password or PIN", "No password or PIN", _PIN),
    "passcoderequired": ("The password or PIN", "No password or PIN", _PIN),
    "activefirewallrequired": ("The firewall", "Firewall is off", "Turn the firewall on for every network."),
    "firewallenabled": ("The firewall", "Firewall is off", "Turn the firewall on."),
    "defenderenabled": ("Microsoft Defender Antivirus", "Microsoft Defender Antivirus is off", _ANTIVIRUS),
    "antivirusrequired": ("Antivirus", "Antivirus is off", _ANTIVIRUS),
    "antispywarerequired": ("Antispyware", "Antispyware is off", _ANTIVIRUS),
    "rtpenabled": ("Real-time protection", "Real-time protection is off", "Turn real-time protection back on."),
    "signatureoutofdate": (
        "Antivirus updates",
        "Antivirus updates are out of date",
        "Update Microsoft Defender Antivirus on the computer.",
    ),
    "devicethreatprotectionrequiredsecuritylevel": (
        "The threat level",
        "Threat level is higher than the policy allows",
        "Deal with the open threats on it in Microsoft Defender or your mobile threat product.",
    ),
    "devicethreatprotectionenabled": (
        "The threat level",
        "Threat level is higher than the policy allows",
        "Deal with the open threats on it in Microsoft Defender or your mobile threat product.",
    ),
    "securityblockjailbrokendevices": (
        "Whether it's jailbroken or rooted",
        "Jailbroken or rooted",
        "Reset the device before it's used for work again.",
    ),
    "systemintegrityprotectionenabled": (
        "System Integrity Protection",
        "System Integrity Protection is off",
        "Turn System Integrity Protection back on from macOS Recovery.",
    ),
    "gatekeeperallowedappsource": (
        "Gatekeeper",
        "Gatekeeper lets in apps from anywhere",
        "Set the Mac to allow apps from the App Store, or from known developers too.",
    ),
    "securitypreventinstallappsfromunknownsources": (
        "Apps from unknown sources",
        "Apps can be installed from unknown sources",
        "Turn off installing apps from unknown sources.",
    ),
    "securitydisableusbdebugging": ("USB debugging", "USB debugging is on", "Turn off USB debugging."),
    "securityrequiresafetynetattestationbasicintegrity": (
        "Google's integrity check",
        "Fails Google's integrity check",
        _PLAY,
    ),
    "securityrequiresafetynetattestationcertifieddevice": (
        "Google's integrity check",
        "Fails Google's integrity check",
        _PLAY,
    ),
    "managedemailprofilerequired": (
        "The managed email profile",
        "No managed email profile",
        "Remove the email account the person added by hand, so Intune can set it up.",
    ),
    "configurationmanagercompliancerequired": (
        "Configuration Manager",
        "Configuration Manager says it isn't compliant",
        "Look the computer up in Configuration Manager to see what it fails.",
    ),
    # Intune's own three, in force for every device whatever the policies say.
    "requireremaincontact": (
        "Contact with Intune",
        "Hasn't been in contact with Intune",
        "Turn it on, connect it to the internet and sync it. If it's gone, retire it.",
    ),
    "requiredevicecompliancepolicyassigned": (
        "Whether a compliance policy covers it",
        "No compliance policy covers it",
        "Assign a compliance policy for this kind of device to the person or the device.",
    ),
    "requireuserexistence": (
        "The person it's enrolled to",
        "Enrolled to someone who has gone or has no Intune licence",
        "Give it to someone with a licence, or retire it.",
    ),
}
_PIN_WORDS = ("The password or PIN", "Password or PIN doesn't meet the policy", _PIN)
_OWN_FIX = "Open the device in Intune to see what the policy asks for."


def _property(setting: dict) -> str:
    return str(setting.get("setting") or setting.get("name") or "").rsplit(".", 1)[-1]


def _words(setting: dict) -> tuple[str, str, str]:
    key = _property(setting).lower()
    if key in WORDS:
        return WORDS[key]
    if key.startswith(("password", "passcode")):
        return _PIN_WORDS
    name = str(setting.get("name") or "").strip()
    if not name or re.fullmatch(r"\w+(\.\w+)+", name):  # Microsoft often repeats the setting as its name
        name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", _property(setting))
    name = name[:80] or "A setting Intune doesn't name"
    return name, f"Fails: {name}", _OWN_FIX


def says(setting: dict) -> str:
    """What's wrong, short enough for a table's cell: "BitLocker isn't on"."""
    about, wrong, _ = _words(setting)
    if setting.get("state") == "error":
        return f"{about} couldn't be checked"
    if setting.get("state") == "conflict":
        return f"{about}: two policies disagree"
    return wrong


def fix(setting: dict) -> str:
    if setting.get("state") == "error":
        return "Sync the device. If it still can't be checked after a restart, look at the setting in Intune."
    if setting.get("state") == "conflict":
        return "Give the setting the same value in both compliance policies, or leave it in only one."
    return _words(setting)[2]


def state(snap: TenantSnapshot) -> str | None:
    """How the latest Devices run read the reasons, or None from a run before Office Sentry asked."""
    rows = snap.objects("devices", STATUS)
    found = rows[0].get("state") if rows and isinstance(rows[0], dict) else None
    return found if isinstance(found, str) else None


def reasons(snap: TenantSnapshot) -> dict[str, list[dict]]:
    """The settings each device fails, by its Intune ID. Empty when they weren't read."""
    key = (REASONS, snap.as_of)
    if key not in snap.memo:
        snap.memo[key] = {
            r["_id"]: [f for f in r["fails"] if isinstance(f, dict)]
            for r in snap.objects("devices", REASONS) or []
            if isinstance(r, dict) and isinstance(r.get("_id"), str) and isinstance(r.get("fails"), list)
        }
    return snap.memo[key]


def why(snap: TenantSnapshot, device: dict) -> list[str]:
    """Why this device isn't compliant, or [] for one that is, or that Microsoft gives no reason for."""
    if device.get("complianceState") not in NOT_MET:
        return []
    return list(dict.fromkeys(says(f) for f in reasons(snap).get(device.get("_id"), [])))


def in_a_sentence(found: list[str]) -> str:
    """ "BitLocker isn't on and Firewall is off" reads wrong, so: "BitLocker isn't on, Firewall is off"."""
    return ", ".join(found) if len(found) <= 3 else listed(found)


def grace_ends(device: dict) -> date | None:
    """The day a device in its grace period stops counting as compliant. Microsoft sends the year 9999 for never."""
    if device.get("complianceState") != "inGracePeriod":
        return None
    day = devices.parse_day(device.get("complianceGracePeriodExpirationDateTime"))
    return day if day and day.year < 9999 else None


def certificate_ends(device: dict) -> date | None:
    """The day Intune's certificate on the device runs out, unless it's renewed first. It renews by itself while the
    device checks in."""
    day = devices.parse_day(device.get("managementCertificateExpirationDate"))
    return day if day and day.year < 9999 else None


def certificate_out(device: dict, read: datetime) -> date | None:
    """The day it ran out, for a device that can't check in again until it's enrolled again. One that has checked in
    since then has a new certificate, whatever the date says."""
    ends = devices.parse_ts(device.get("managementCertificateExpirationDate"))
    if ends is None or ends > read:
        return None
    seen = devices.parse_ts(device.get("lastSyncDateTime"))
    return None if seen and seen > ends else ends.date()
