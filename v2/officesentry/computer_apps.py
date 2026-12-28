"""Which apps are on each company-owned computer (``collectors/computer_apps.py``), as the report library reads it: the
rows as they're stored, how much has been read so far, and what an app is called without its version.

Company-owned computers only. Phones, tablets and personal devices, and any whose owner isn't known, are never asked
about, so nothing here can say what's on them.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from . import devices
from .snapshot import TenantSnapshot
from .values import as_text

COLLECTOR = "computer_apps"
EXTRA = "computer_apps"  # what the client has to have been told (``extra_data``)
APPS, NAMES, STATUS = "device_apps", "device_app_name", "computer_apps_status"
READ, UNAVAILABLE, FAILED = "read", "unavailable", "failed"
OFF = "off"  # the client hasn't been told, so nothing was asked

A_NIGHT, NIGHTS = 50, 7  # computers read each night: this many, or a seventh of them if that's more


def nightly(computers: int) -> int:
    """How many computers are read in one night."""
    return max(A_NIGHT, math.ceil(computers / NIGHTS))


def eligible(device: dict) -> bool:
    """A computer the company owns, by Intune's own mark. One that isn't known counts as personal."""
    return devices.is_company(device) and devices.is_computer(device)


# What installers add after a product's name: "7-Zip 23.01 (x64)", "Zoom (64-bit)", "Java 8 Update 401".
_EXTRA = re.compile(
    r"[\s,-]*(?:\((?:user|machine|x64|x86|arm64|64-bit|32-bit|x64 edition|(?:64|32)-bit x(?:64|86)"
    r"|(?:x64|x86) [a-z]{2}(?:-[a-z]{2})?|[a-z]{2}-[a-z]{2})\)|(?:64|32)-bit|x64|x86|(?:version\s+|v)?\d+(?:\.\d+)+)$",
    re.IGNORECASE,
)


def plain_name(name: str) -> str:
    """An app's name without the version and build an installer puts after it."""
    while (shorter := _EXTRA.sub("", name)) != name and shorter.strip():
        name = shorter
    return name.strip()


@dataclass(frozen=True)
class App:
    name: str
    version: str
    publisher: str
    platform: str


@dataclass(frozen=True)
class Status:
    state: str
    computers: int = 0  # how many the company owns
    read: int = 0  # and how many of them have been read, now or on an earlier night


def status(snap: TenantSnapshot) -> Status | None:
    rows = snap.objects(COLLECTOR, STATUS)
    if not rows or not isinstance(rows[0], dict):
        return None
    counts = (rows[0].get(k) for k in ("computers", "read"))
    return Status(as_text(rows[0].get("state")), *(n if isinstance(n, int) else 0 for n in counts))


def names(snap: TenantSnapshot) -> dict[int, App]:
    """Each app version by the number the computers' rows give it."""
    return {
        int(n["_id"]): App(*(as_text(n.get(k)) for k in ("name", "version", "publisher", "platform")))
        for n in snap.objects(COLLECTOR, NAMES) or []
        if as_text(n.get("_id")).isdigit()
    }


def computers(snap: TenantSnapshot) -> dict[str, dict]:
    """What was read of each computer, by its Intune ID."""
    return {d["_id"]: d for d in snap.objects(COLLECTOR, APPS) or [] if isinstance(d.get("apps"), list)}
