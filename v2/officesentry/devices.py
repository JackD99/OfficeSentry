"""Device helpers shared by the device checks and the Devices report.

Windows support dates come from Microsoft's lifecycle pages. Graph doesn't
say which edition a device runs, so both dates are kept: Home and Pro (what
most small businesses run) and Enterprise and Education, which get a year more.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from urllib.parse import quote

STALE_DAYS = 90  # an Entra device not seen for this long is probably gone
NO_SYNC_DAYS = 30  # an Intune device that hasn't checked in for this long isn't getting policy
BITLOCKER = "BitlockerKey.ReadBasic.All"  # lists which devices have a recovery key saved (added in 2.2)
LAPS = "DeviceLocalCredential.ReadBasic.All"  # lists which devices back up a local admin password (added in 2.4)


@dataclass(frozen=True)
class WindowsRelease:
    name: str
    min_build: int
    pro_end: date  # Home, Pro, Pro for Workstations, Business
    enterprise_end: date  # Enterprise, Education, IoT Enterprise (non-LTSC)


# From https://learn.microsoft.com/windows/release-health/windows11-release-information (checked 23 Dec 2026).
# Highest build first; a build belongs to the first release whose min_build it reaches. Builds between the last
# Windows 10 and the first Windows 11 (20348 is Windows Server 2022) are no PC release.
LAST_WINDOWS_10 = 19045
WINDOWS_RELEASES = (
    # Only on new devices from early 2026: not an update for others, so 26H2 is the later one for them.
    WindowsRelease("Windows 11 26H1", 28000, date(2028, 3, 14), date(2029, 3, 13)),
    WindowsRelease("Windows 11 26H2", 26300, date(2028, 10, 10), date(2029, 10, 9)),
    WindowsRelease("Windows 11 25H2", 26200, date(2027, 10, 12), date(2028, 10, 10)),
    WindowsRelease("Windows 11 24H2", 26100, date(2026, 10, 13), date(2027, 10, 12)),
    WindowsRelease("Windows 11 23H2", 22631, date(2025, 11, 11), date(2026, 11, 10)),
    WindowsRelease("Windows 11 22H2", 22621, date(2024, 10, 8), date(2025, 10, 14)),
    WindowsRelease("Windows 11 21H2", 22000, date(2023, 10, 10), date(2024, 10, 8)),
    WindowsRelease("Windows 10", 10240, date(2025, 10, 14), date(2025, 10, 14)),
)

# A release keeps its build number, so one this far past a release from 26H2 on is a release this list doesn't have
# yet: it's named by its build, rather than given the last known release's name and dates.
NEXT_RELEASE = 100
LISTED_TO = 26300

SOON_DAYS = 90


@dataclass(frozen=True)
class OsSupport:
    release: str
    status: str  # supported | ending | pro_ended | ended | unknown
    end: date | None
    detail: str


def windows_build(version: str | None) -> int | None:
    """Build number from an OS version like ``10.0.22631.4317``."""
    parts = (version or "").split(".")
    if len(parts) < 3 or parts[0] != "10":
        return None
    try:
        return int(parts[2])
    except ValueError:
        return None


def windows_support(version: str | None, today: date) -> OsSupport:
    release = _release(version)
    build = windows_build(version)
    if release and build >= max(LISTED_TO, release.min_build) + NEXT_RELEASE:
        name = f"Windows 11 build {build}"
        return OsSupport(
            name,
            "unknown",
            None,
            f"{name}: newer than the releases Office Sentry knows, so its end of support isn't shown.",
        )
    if release is None:
        return OsSupport("Windows", "unknown", None, f"Unrecognised Windows version {version or '(none)'}")
    if release.enterprise_end < today:
        extra = (
            " Extended Security Updates or LTSC can cover it; otherwise upgrade."
            if release.name == "Windows 10"
            else ""
        )
        return OsSupport(
            release.name,
            "ended",
            release.enterprise_end,
            f"{release.name} stopped getting security updates on {release.enterprise_end:%d %b %Y}." + extra,
        )
    if release.pro_end < today:
        return OsSupport(
            release.name,
            "pro_ended",
            release.pro_end,
            f"{release.name}: updates for Home and Pro ended {release.pro_end:%d %b %Y} "
            f"(Enterprise and Education: {release.enterprise_end:%d %b %Y}).",
        )
    if (release.pro_end - today).days <= SOON_DAYS:
        return OsSupport(
            release.name,
            "ending",
            release.pro_end,
            f"{release.name}: updates for Home and Pro end {release.pro_end:%d %b %Y}.",
        )
    return OsSupport(release.name, "supported", release.pro_end, f"{release.name}, supported")


BOOL_FIELDS = frozenset({"accountEnabled", "isCompliant", "isManaged", "isEncrypted", "isSupervised", "available"})
SIZE_FIELDS = frozenset({"totalStorageSpaceInBytes", "freeStorageSpaceInBytes"})


def clean(record: dict) -> dict:
    """A stored device record with wrongly typed values treated as missing.

    Every device field is text apart from the flags in ``BOOL_FIELDS`` and the sizes in ``SIZE_FIELDS``, so a
    value of the wrong type (a list where Graph should have sent a name, say) becomes ``None`` instead of
    breaking a check, the Devices report or "what changed".
    """
    return {k: v if _right_type(k, v) else None for k, v in record.items()}


def _right_type(field: str, value) -> bool:
    if field in SIZE_FIELDS:
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, bool if field in BOOL_FIELDS else str)


def objects(snap, kind: str) -> list[dict] | None:
    """``snap.objects("devices", kind)``, cleaned once for a snapshot: a dozen checks and reports each ask for the
    same devices. The records are shared, so don't change one."""
    rows = snap.objects("devices", kind)
    if rows is None:
        return None
    key = ("devices", kind, snap.as_of)
    if key not in snap.memo:
        snap.memo[key] = [clean(r) for r in rows if isinstance(r, dict)]
    return list(snap.memo[key])


@dataclass(frozen=True)
class Pages:
    """Which page each device has (``reports/device_page.py``). A device both services know has one page, under its
    Intune ID; one only Entra ID knows has its record's."""

    by_id: dict[str, str]  # any of a device's IDs, lower case: Intune's, its Entra ID record's or its ``deviceId``
    by_name: dict[str, str]  # its name, lower case, unless another device in the same service has it too


def pages(snap) -> Pages:
    """The page of every device, worked out once for a snapshot."""
    key = ("device_pages", snap.as_of)
    if key in snap.memo:
        return snap.memo[key]
    status = objects(snap, "intune_status") or []
    managed = (objects(snap, "managed_device") or []) if status and status[0].get("available") else []
    ids: dict[str, str] = {}
    names: dict[str, set[str]] = {}
    for d in (d for d in managed if d.get("_id")):
        ids[d["_id"].lower()] = d["_id"]
        if d.get("azureADDeviceId"):
            ids.setdefault(d["azureADDeviceId"].lower(), d["_id"])
        names.setdefault((d.get("deviceName") or "").lower(), set()).add(d["_id"])
    enrolled = set(names)
    for d in (d for d in objects(snap, "entra_device") or [] if d.get("_id")):
        joined = (d.get("deviceId") or "").lower()
        page = ids.get(joined) if joined else None
        ids[d["_id"].lower()] = page = page or d["_id"]
        if joined:
            ids.setdefault(joined, page)
        # A computer set up again leaves its old Entra ID record behind: the name means the one in Intune.
        if (name := (d.get("displayName") or "").lower()) not in enrolled:
            names.setdefault(name, set()).add(page)
    found = Pages(ids, {name: next(iter(of)) for name, of in names.items() if name and len(of) == 1})
    snap.memo[key] = found
    return found


def page_path(tenant_id: int, page: str) -> str:
    return f"/tenants/{tenant_id}/devices/{quote(page, safe='')}"


def page_of(snap, device: dict) -> str:
    """The path of a stored device's own page, or "" for a record that has none."""
    page = pages(snap).by_id.get(str(device.get("_id") or "").lower())
    return page_path(snap.tenant["id"], page) if page else ""


def in_use(snap, now: datetime) -> list[dict] | None:
    """Every device in use, once: those enrolled in Intune, and those that aren't but signed in to Entra ID in the
    last ``STALE_DAYS`` days. None before devices are collected. Intune's records name their device ``deviceName``
    and ``osVersion``, Entra ID's ``displayName`` and ``operatingSystemVersion`` (``version``)."""
    entra = objects(snap, "entra_device")
    status = objects(snap, "intune_status") or []
    managed = (objects(snap, "managed_device") or []) if status and status[0].get("available") else []
    if entra is None and not managed:
        return None
    return [*managed, *not_enrolled(entra or [], managed, snap.read_at("devices", now))]


def not_enrolled(entra: list[dict], managed: list[dict], now: datetime) -> list[dict]:
    """The Entra ID records of devices Intune doesn't have, leaving out disabled ones and those not seen lately."""
    ids = {(d.get("azureADDeviceId") or "").lower() for d in managed} - {""}
    names = {(d.get("deviceName") or "").lower() for d in managed} - {""}
    return [
        d
        for d in entra
        if d.get("accountEnabled")
        and (days_since(d.get("approximateLastSignInDateTime"), now) or 0) <= STALE_DAYS
        and (d.get("deviceId") or "").lower() not in ids
        and (d.get("displayName") or "").lower() not in names
    ]


def version(device: dict) -> str | None:
    return device.get("osVersion") or device.get("operatingSystemVersion")


def is_personal(device: dict) -> bool:
    """An Intune device marked as its user's own."""
    return (device.get("managedDeviceOwnerType") or "").lower() == "personal"


def is_company(device: dict) -> bool:
    """An Intune device marked as the company's. One whose owner isn't known isn't."""
    owner = device.get("managedDeviceOwnerType")
    return isinstance(owner, str) and owner.lower() == "company"


def is_server(device: dict) -> bool:
    """Windows Server, which Entra ID often records as just "Windows", as it does for domain controllers."""
    return "server" in (device.get("operatingSystem") or "").lower() or bool(_server_by_build(version(device)))


def _server_by_build(number: str | None) -> str:
    """The Windows Server release only a server can have this build of, or "". Windows Server 2025 has Windows 11 24H2's
    build, but since January 2026 its updates are numbered from 32230 (Windows 11's were at 7623 then), so a record that
    doesn't name it can still be told apart."""
    parts = (number or "").split(".")
    if parts[:3] == ["10", "0", "20348"]:
        return "Windows Server 2022"
    if parts[:3] == ["10", "0", "26100"] and len(parts) == 4 and parts[3].isdigit() and int(parts[3]) >= 32000:
        return "Windows Server 2025"
    return ""


def system_name(device: dict) -> str:
    """What a device runs, without its version: as Microsoft names it, or which server a plain "Windows" is."""
    return _server_by_build(version(device)) or device.get("operatingSystem") or "Unknown"


def is_windows(device: dict) -> bool:
    """Windows on a PC. Windows Server shares Windows 10 and 11 build numbers but not their support dates."""
    return (device.get("operatingSystem") or "").lower().startswith("windows") and not is_server(device)


def is_computer(device: dict) -> bool:
    return (device.get("operatingSystem") or "").lower().startswith(("windows", "macos", "mac os"))


def parse_ts(value) -> datetime | None:
    """An ISO timestamp from Graph as an aware datetime; None for missing, "0001-01-01" or unreadable values."""
    if not isinstance(value, str) or not value or value.startswith("0001-"):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def parse_day(value) -> date | None:
    """The date of an ISO date or timestamp; None for missing, "0001-01-01" or unreadable values."""
    if not isinstance(value, str) or value.startswith("0001-"):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def iso_day(value) -> str:
    """The day of a timestamp as "2026-10-01"; "" for one that's missing or unreadable."""
    when = parse_ts(value)
    return when.date().isoformat() if when else ""


def days_since(value: str | None, now: datetime) -> int | None:
    dt = parse_ts(value)
    return None if dt is None else max((now - dt).days, 0)


def os_label(device: dict) -> str:
    os_name = device.get("operatingSystem") or "Unknown"
    number = version(device) or ""
    if server := _server_by_build(number):
        return f"{server} ({number})"
    release = _release(number) if is_windows(device) else None
    if release:
        return f"{release.name} ({number})"
    return f"{os_name} {number}".strip()


def bitlocker_state(snap) -> str | None:
    """How the latest Devices run read the BitLocker recovery key list: "read", "waiting" (the client hasn't
    approved BitlockerKey.ReadBasic.All yet) or "failed"; None from a run before Office Sentry read it."""
    rows = snap.objects("devices", "bitlocker_status")
    found = rows[0].get("state") if rows and isinstance(rows[0], dict) else None
    return found if isinstance(found, str) else None


def laps_state(snap) -> str | None:
    """How the latest Devices run read Windows LAPS backups: "read", "waiting" (the client hasn't approved
    DeviceLocalCredential.ReadBasic.All yet) or "failed"; None from a run before Office Sentry read them."""
    rows = snap.objects("devices", "laps_status")
    found = rows[0].get("state") if rows and isinstance(rows[0], dict) else None
    return found if isinstance(found, str) else None


def laps_backups(snap) -> dict[str, dict]:
    """Local admin passwords backed up in Entra ID by Windows LAPS, by lower-cased Entra device ID, and by name
    for ``laps_backup``: when the
    password was last backed up (``lastBackupDateTime``) and when it's next changed (``refreshDateTime``).
    Never the password: the list doesn't carry it."""
    out = {}
    for r in snap.objects("devices", "laps_backup") or []:
        if isinstance(r, dict) and isinstance(r.get("_id"), str):
            out[r["_id"].lower()] = r
    for r in list(out.values()):
        if isinstance(r.get("deviceName"), str) and r["deviceName"]:
            out.setdefault(_BY_NAME + r["deviceName"].lower(), r)
    return out


_BY_NAME = "name:"  # an ID never starts with it


def laps_backup(device: dict, backups: dict[str, dict]) -> dict | None:
    """An Entra device's Windows LAPS backup, by its Entra device ID, else by name (Microsoft lists both)."""
    found = backups.get((device.get("deviceId") or "").lower())
    if found is None and device.get("displayName"):
        found = backups.get(_BY_NAME + device["displayName"].lower())
    return found


def recovery_keys(snap) -> dict[str, dict]:
    """Saved BitLocker recovery keys by lower-cased Entra device ID (``deviceId``): how many (``keys``),
    whether one is for the system drive (``osVolume``) and when the newest was saved (``latest``)."""
    out = {}
    for r in snap.objects("devices", "recovery_key") or []:
        if isinstance(r, dict) and isinstance(r.get("_id"), str):
            out[r["_id"].lower()] = r
    return out


def has_recovery_key(device_id, keys: dict[str, dict]) -> bool:
    """Whether a device (by Entra ``deviceId``, or a managed device's ``azureADDeviceId``) has a system drive
    recovery key saved."""
    found = keys.get(device_id.lower()) if isinstance(device_id, str) else None
    return bool(found and found.get("osVolume"))


# Join types (Entra ``trustType``) whose computers can save their BitLocker recovery key in Entra ID: Entra joined
# and hybrid joined. Registered personal devices ("Workplace") can't. Hybrid joined computers often save theirs in
# on-premises Active Directory instead, which Office Sentry can't see.
SAVES_KEYS = ("AzureAd", "ServerAd")
HYBRID = "ServerAd"


def escrows_keys(device: dict, now: datetime) -> bool:
    """A Windows computer joined to Entra ID (or hybrid joined), enabled and seen recently: the devices that
    save their BitLocker recovery key in Entra ID. Registered personal devices don't."""
    return (
        is_windows(device)  # not Windows Server, which isn't on the Windows PC list
        and device.get("trustType") in SAVES_KEYS
        and bool(device.get("accountEnabled"))
        and (days_since(device.get("approximateLastSignInDateTime"), now) or 0) <= STALE_DAYS
    )


def _release(version: str | None) -> WindowsRelease | None:
    build = windows_build(version)
    if build is None or LAST_WINDOWS_10 < build < WINDOWS_RELEASES[-2].min_build:
        return None
    return next((r for r in WINDOWS_RELEASES if build >= r.min_build), None)
