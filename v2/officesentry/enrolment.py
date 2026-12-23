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
