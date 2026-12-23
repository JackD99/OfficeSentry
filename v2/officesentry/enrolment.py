"""Windows Autopilot and Intune enrolment helpers shared by the report and the check.

``collectors/autopilot.py`` stores the computers registered with Autopilot and the policies that say who may enrol a
device; the functions here say where each computer has got to and what the default policy lets people do.
"""

from __future__ import annotations

from .devices import parse_ts
from .snapshot import TenantSnapshot

COLLECTOR = "autopilot"
PERMISSION = "DeviceManagementServiceConfig.Read.All"  # added in 2.8
AUTOPILOT, RESTRICTIONS = "autopilot", "restrictions"  # the two parts, read separately

# Platform keys as stored, in the order they're shown.
PLATFORMS = {
    "windows": "Windows",
    "mac": "macOS",
    "ios": "iOS and iPadOS",
    "androidForWork": "Android (work profile)",
    "android": "Android (device administrator)",
    "linux": "Linux",
    "allPlatforms": "Every platform",
}

# Intune's links to Apple (``collectors/apple_tokens.py``): the parts read, and how each is named.
PUSH, APPS, ENROLMENT = "push certificate", "app purchase tokens", "enrolment tokens"
APPLE = {PUSH: "Apple push certificate", APPS: "Apple app purchase token", ENROLMENT: "Apple enrolment token"}
APPLE_ENDS = {
    PUSH: "Intune stops managing every iPhone, iPad and Mac until it's renewed, and Apple allows 30 days after the "
    "date to do it",
    APPS: "Intune can no longer hand out or update apps bought through Apple Business Manager",
    ENROLMENT: "New iPhones, iPads and Macs stop setting themselves up through Apple Business Manager",
}

SET_UP = "Set up"
NEVER = "Never set up"
GONE = "No longer in Intune"
RESET = "Waiting for a reset"
BLOCKED = "Blocked"
FAILED = "Failed"
NO_DEVICE = "00000000-0000-0000-0000-000000000000"


def status(snap: TenantSnapshot) -> dict | None:
    """The state of each part (read, waiting, unavailable or failed); None when never collected."""
    rows = snap.objects(COLLECTOR, "autopilot_status")
    if rows is None:
        return None
    return rows[0] if rows and isinstance(rows[0], dict) else {}


def apple_status(snap: TenantSnapshot) -> dict[str, str] | None:
    """The state of each of Apple's parts (read, waiting, unavailable or failed); None when never collected."""
    rows = snap.objects("apple_tokens", "apple_status")
    if rows is None:
        return None
    return {part: str((rows[0] if rows else {}).get(part)) for part in APPLE}


def apple_links(snap: TenantSnapshot) -> list[dict]:
    """Every Apple certificate and token Intune holds, those that run out first at the top."""
    rows = [r for r in snap.objects("apple_tokens", "apple_link") or [] if r.get("kind") in APPLE]
    return sorted(rows, key=lambda r: (str(r.get("expires") or "9"), str(r.get("name") or "").lower()))


def renew(link: dict) -> str:
    """How to renew one. Apple only accepts the account that made a push certificate: with another, every device
    has to be enrolled again."""
    account = link.get("account")
    if link["kind"] == PUSH:
        same = f"the same Apple account ({account})" if account else "the Apple account it was made with"
        return f"Renew it in Intune with {same}: with another one, every device has to be enrolled again."
    return (
        "Download a new one from Apple Business Manager"
        + (f" as {account}" if account else "")
        + (" and upload it to Intune.")
    )


def managed_id(device: dict) -> str | None:
    """The Intune device this registration became, if it has. Microsoft gives an all-zero ID for none."""
    value = device.get("managedDeviceId")
    return value.lower() if isinstance(value, str) and value and value != NO_DEVICE else None


def progress(device: dict) -> str:
    """Where a registered computer has got to, in words."""
    state = device.get("state")
    if state == "failed":
        return FAILED
    if state == "blocked":
        return BLOCKED
    if state == "pendingReset":
        return RESET
    if state == "enrolled" or managed_id(device):
        return SET_UP
    # Intune heard from it once, so it was set up, and its Intune record has gone since: retired or wiped.
    return GONE if parse_ts(device.get("lastContact")) else NEVER


def policies(snap: TenantSnapshot) -> list[dict]:
    """Every platform restriction policy: group policies in the order Intune applies them, the default last."""
    rows = [p for p in snap.objects(COLLECTOR, "enrolment_policy") or [] if isinstance(p.get("platforms"), dict)]

    def order(p: dict):
        priority = p.get("priority")
        return (
            bool(p.get("default")),
            priority if isinstance(priority, int) else 0,
            str(p.get("name") or "").lower(),
        )

    return sorted(rows, key=order)


def personal_allowed(platforms: dict) -> list[str]:
    """The platforms (as shown) a policy lets people enrol their own devices on. One Microsoft gives no answer
    for isn't listed."""
    return [
        label
        for key, label in PLATFORMS.items()
        if isinstance(rule := platforms.get(key), dict)
        and rule.get("blocked") is False
        and rule.get("personalBlocked") is False
    ]


def default_policy(snap: TenantSnapshot) -> dict | None:
    return next((p for p in policies(snap) if p.get("default")), None)
