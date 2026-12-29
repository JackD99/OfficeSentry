"""Rows for the report library's reports on computers and phones: each device with all that's known about it in one row,
its makes and models, its Entra ID record, how far behind it is, and whose it is.

Devices, Laptop protection and Laptop replacement answer a question each. These put what they read side by side, through
the same functions, so a device has the same problems and the same protection wherever it's shown. Nothing here calls
Microsoft, and no row says what software is on somebody's device.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime

from ... import devices, laptops, weaknesses
from ...licences import last_sign_in
from ...snapshot import TenantSnapshot
from ...values import as_text
from ..data_reports import (
    COMPLIANCE,
    JOIN_TYPES,
    SUPPORT,
    DataReport,
    Section,
    _device_problems,
    _seen,
    device_link,
    people_index,
)
from ..laptop_protection import person_of
from ..registry import source

ACCESS, IDENTITY = "reports.devices", "reports.identity"
EVERY, MODELS, SPEED = "Managed devices in detail", "Makes and models", "How each computer runs"
RECORDS, BEHIND, SENSORS = "Device records in detail", "Versions compared", "Defender for Endpoint"
TAGS, ORDERS = "Autopilot group tags", "Autopilot purchase orders"
WHOSE, PEOPLE = "Devices and who has them", "People and their devices"
NOT_COLLECTED = "Devices haven't been collected yet. Refresh Devices on the client page."
NO_INTUNE = "This client has no Intune licence, so there are no managed devices to report."
NOT_KNOWN = "Not known"

COMPUTER, LAPTOP, DESKTOP = "Computer", "Laptop", "Desktop"
MOBILE, SERVER, VIRTUAL, CLOUD_PC, OTHER = "Phone or tablet", "Server", "Virtual machine", "Cloud PC", "Something else"
MANAGED_BY = {
    "mdm": "Intune",
    "easmdm": "Intune",
    "intuneclient": "Intune",
    "easintuneclient": "Intune",
    "intuneaosp": "Intune",
    "eas": "Exchange only",
    "configurationmanagerclient": "Configuration Manager",
    "configurationmanagerclientmdm": "Intune and Configuration Manager",
    "configurationmanagerclientmdmeas": "Intune and Configuration Manager",
    "jamf": "Jamf",
    "mssense": "Microsoft Defender",
    "microsoft365managedmdm": "Microsoft 365",
    "googleclouddevicepolicycontroller": "Google",
}
_MAKES = (
    ("dell", "Dell"),
    ("hp", "HP"),
    ("hewlett", "HP"),
    ("lenovo", "Lenovo"),
    ("microsoft", "Microsoft"),
    ("apple", "Apple"),
    ("samsung", "Samsung"),
    ("google", "Google"),
    ("asus", "ASUS"),
    ("acer", "Acer"),
    ("motorola", "Motorola"),
    ("vmware", "VMware"),
)
# The names Windows makes up: DESKTOP- and 7 characters, LAPTOP- and 8, WIN- and 11. A word and a number is somebody's.
_MADE_UP = re.compile(r"(DESKTOP-[A-Z0-9]{7}|LAPTOP-[A-Z0-9]{8}|WIN-[A-Z0-9]{11})", re.IGNORECASE)
_WORD = re.compile(r"[A-Z]+-[A-Z]+\d*", re.IGNORECASE)
# What some makers leave in place of a serial number.
_NO_SERIAL = {
    "",
    "0",
    "none",
    "unknown",
    "default string",
    "defaultstring",
    "system serial number",
    "not applicable",
} | {
    "to be filled by o.e.m.",
    "invalid",
    "n/a",
}


def made_up(name: str) -> bool:
    return bool(_MADE_UP.fullmatch(name)) and not _WORD.fullmatch(name)


def serial(device: dict) -> str:
    text = as_text(device.get("serialNumber")).strip()
    return "" if text.lower() in _NO_SERIAL else text


def kind(device: dict) -> str:
    """What sort of thing a device is, as far as its system and model say."""
    if devices.is_server(device):
        return SERVER
    if devices.is_computer(device):
        if re.search(r"cloud ?pc", as_text(device.get("model")), re.IGNORECASE):
            return CLOUD_PC
        if laptops.virtual(device):
            return VIRTUAL
        return {laptops.LAPTOP: LAPTOP, laptops.DESKTOP: DESKTOP}.get(laptops.kind(device), COMPUTER)
    system = as_text(device.get("operatingSystem")).lower()
    if system.startswith(("ios", "ipados", "android", "iphone", "ipad")):
        return MOBILE
    return COMPUTER if system.startswith("linux") else OTHER


def _low(value) -> str:
    return as_text(value).lower()


def _yes(value: bool | None) -> str:
    return NOT_KNOWN if value is None else "Yes" if value else "No"


class Reading:
    """What each collection says about the client's devices, read once for all the tables."""

    def __init__(self, snap: TenantSnapshot, now: datetime):
        self.snap, self.now, self.read = snap, now, snap.read_at("devices", now)
        self.entra = devices.objects(snap, "entra_device") or []
        self.managed = laptops.managed(snap) if laptops.intune(snap) else []
        self.keys = devices.recovery_keys(snap) if devices.bitlocker_state(snap) == "read" else None
        self.joins = {_low(e.get("deviceId")): e.get("trustType") for e in self.entra if e.get("deviceId")}
        self.people = people_index(snap)
        status = (snap.objects("autopilot", "autopilot_status") or [{}])[0]
        self.autopilot = (
            snap.objects("autopilot", "autopilot_device") or [] if status.get("autopilot") == "read" else None
        )
        self.health = laptops.status(snap) or {}
        seen = (snap.objects(weaknesses.COLLECTOR, "weakness_status") or [{}])[0].get("parts") or {}
        self.defender = (
            snap.objects(weaknesses.COLLECTOR, "weakness_device") or []
            if seen.get(weaknesses.DEVICES) == weaknesses.READ
            else None
        )

    def problems(self, device: dict) -> list[str]:
        return [p for p, _ in _device_problems(device, self.now, self.keys, self.joins, self.read)]

    def in_autopilot(self, device: dict) -> bool | None:
        if self.autopilot is None:
            return None
        if not hasattr(self, "_autopilot"):
            self._autopilot = {_low(a.get("managedDeviceId")) for a in self.autopilot} | {
                _low(a.get("serial")) for a in self.autopilot
            } - {""}
        return _low(device.get("_id")) in self._autopilot or _low(serial(device)) in self._autopilot

    def protections(self) -> dict[str, str]:
        """Each Windows computer's protection by its Intune ID, as Laptop protection has it. Empty when not read."""
        if self.health.get(laptops.ANTIVIRUS) != laptops.READ:
            return {}
        reports = {_low(r.get("_id")): r for r in self.snap.objects(laptops.COLLECTOR, "antivirus_state") or []}
        dirty = {
            _low(t.get("deviceId"))
            for t in self.snap.objects(laptops.COLLECTOR, "device_threat") or []
            if laptops.happened(t)[1]
        }
        read = self.snap.read_at(laptops.COLLECTOR, self.now)
        return {
            d["_id"]: laptops.protection(d, reports.get(_low(d["_id"]), {}), _low(d["_id"]) in dirty, read)[0]
            for d in self.managed
            if laptops.is_pc(d) and laptops.has_antivirus(d)
        }

    @property
    def unprotected(self) -> tuple[str, ...]:
        return () if self.health.get(laptops.ANTIVIRUS) == laptops.READ else ("Protection",)


def _name(device: dict) -> str:
    return as_text(device.get("deviceName") or device.get("displayName")) or "Unnamed device"


def _make(device: dict) -> str:
    """Who made it, under one name: Intune passes on whatever each computer says ("Dell Inc.", "LENOVO")."""
    said = as_text(device.get("manufacturer")).strip()
    return next((name for start, name in _MAKES if said.lower().startswith(start)), said) or NOT_KNOWN


def _model(device: dict) -> str:
    return as_text(device.get("model")) or NOT_KNOWN


# -- Every managed device --------------------------------------------------------------------------


def _every(r: Reading) -> Section:
    table = Section(
        EVERY,
        ["Device", "User", "Kind", "Make", "Model", "Serial number", "System", "Last check-in", "Problems"]
        + ["How many problems", "Compliance", "Encrypted", "Protection", "Owner", "Enrolled", "Managed by"]
        + ["Free space", "Drive (GB)", "In Autopilot", "Name made up by Windows", "Another has its name"]
        + ["Another has its serial number", "Never came back"],
        intro="Everything known about each device in Intune, side by side.",
        empty="No devices are enrolled in Intune.",
        optional=("How many problems", "Compliance", "Encrypted", "Protection", "Owner", "Enrolled", "Managed by")
        + ("Free space", "Drive (GB)", "In Autopilot", "Name made up by Windows", "Another has its name")
        + ("Another has its serial number", "Never came back"),
        drifts=("Free space",),
        unread=(*r.unprotected, *(() if r.autopilot is not None else ("In Autopilot",))),
    )
    names = Counter(_name(d).lower() for d in r.managed)
    serials = Counter(serial(d).lower() for d in r.managed)
    protections = r.protections()
    for d in sorted(r.managed, key=lambda d: _name(d).lower()):
        problems, space, number = r.problems(d), laptops.storage(d), serial(d)
        enrolled, last = devices.parse_ts(d.get("enrolledDateTime")), devices.parse_ts(d.get("lastSyncDateTime"))
        settled = enrolled and (r.read - enrolled).days >= 7
        table.add(
            [
                device_link(r.snap, d),
                d.get("userPrincipalName") or "",
                kind(d),
                _make(d),
                _model(d),
                number,
                devices.os_label(d),
                _seen(d.get("lastSyncDateTime"), r.read, r.now),
                problems,
                len(problems),
                COMPLIANCE.get(d.get("complianceState"), d.get("complianceState") or "Unknown"),
                _yes(d.get("isEncrypted")) if devices.is_computer(d) else "",
                protections.get(d["_id"], ""),
                as_text(d.get("managedDeviceOwnerType")).capitalize(),
                devices.iso_day(d.get("enrolledDateTime")),
                MANAGED_BY.get(_low(d.get("managementAgent")), NOT_KNOWN),
                f"{round(100 * space[0] / space[1])}%" if space else NOT_KNOWN,
                round(space[1] / 1e9) if space else NOT_KNOWN,
                _yes(r.in_autopilot(d)) if devices.is_windows(d) else "",
                made_up(_name(d)),
                names[_name(d).lower()] > 1,
                bool(number) and serials[number.lower()] > 1,
                bool(settled and (last is None or (last - enrolled).days < 1)),
            ],
            "high" if len(problems) >= 3 else "medium" if len(problems) == 2 else None,
            key=d["_id"],
            person=person_of(d, r.people),
        )
    return table


def _models(r: Reading) -> Section:
    table = Section(
        MODELS,
        ["Model", "Make", "Kind", "Devices", "With a problem", "Not compliant", "First enrolled", "Last enrolled"],
        intro="How many there are of each. A problem is anything the Devices report asks you to look at.",
        empty="No devices are enrolled in Intune.",
        about=("Model", "Make"),
    )
    held: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for d in r.managed:
        held[_model(d), _make(d), kind(d)].append(d)
    for (model, make, sort), of in sorted(held.items(), key=lambda i: (-len(i[1]), i[0])):
        days = sorted(filter(None, (devices.iso_day(d.get("enrolledDateTime")) for d in of)))
        table.add(
            [
                model,
                make,
                sort,
                len(of),
                sum(bool(r.problems(d)) for d in of),
                sum(d.get("complianceState") == "noncompliant" for d in of),
                days[0] if days else "",
                days[-1] if days else "",
            ],
            key=f"{make}:{model}:{sort}",
        )
    return table


# -- How each computer runs ------------------------------------------------------------------------


def _speed(r: Reading) -> Section | None:
    if r.health.get(laptops.PERFORMANCE) != laptops.READ:
        return None
    table = Section(
        SPEED,
        ["Computer", "User", "Start and sign in (seconds)", "Start (seconds)", "Sign in (seconds)"]
        + ["Blue screens, 30 days", "Restarts, 30 days", "Disk", "Model", "Measured"],
        intro="How long each Windows computer takes to start and sign in, and how often it crashes, from Endpoint "
        "analytics.",
        empty="Intune manages no Windows computers here.",
        drifts=("Start and sign in (seconds)", "Start (seconds)", "Sign in (seconds)")
        + ("Blue screens, 30 days", "Restarts, 30 days"),
        optional=("Model", "Measured"),
    )
    pcs = [d for d in r.managed if devices.is_windows(d)]
    found = laptops.by_device(r.snap.objects(laptops.COLLECTOR, "device_performance"), pcs)
    for d in sorted(pcs, key=lambda d: _name(d).lower()):
        p = found.get(_low(d.get("_id"))) or {}
        boot, login = laptops.number(p.get("bootMs")), laptops.number(p.get("loginMs"))
        crashes, restarts = laptops.crashes(p) if p else None, laptops.number(p.get("restarts"))
        both = laptops.start_seconds(p)
        table.add(
            [
                device_link(r.snap, d),
                d.get("userPrincipalName") or "",
                NOT_KNOWN if both is None else both,
                round(boot / 1000) if boot else NOT_KNOWN,
                round(login / 1000) if login else NOT_KNOWN,
                NOT_KNOWN if crashes is None else crashes,
                NOT_KNOWN if restarts is None else restarts,
                {"hdd": "Hard disk", "ssd": "Solid state"}.get(_low(p.get("disk")), NOT_KNOWN),
                " ".join(filter(None, (_make(d) if d.get("manufacturer") else "", as_text(d.get("model"))))),
                bool(boot or login),
            ],
            "medium" if (crashes or 0) >= laptops.CRASHES or (both or 0) >= laptops.SLOW_START else None,
            key=d["_id"],
            person=person_of(d, r.people),
        )
    return table


# -- Entra ID's records ----------------------------------------------------------------------------


def _records(r: Reading) -> Section:
    table = Section(
        RECORDS,
        ["Device", "System", "Join type", "Last seen", "Switched on", "In Intune", "Recovery keys", "In Autopilot"]
        + ["Safe to delete", "Others with its name", "Registered", "Joining finished", "Disagrees with Intune"]
        + ["Windows support"],
        intro="Safe to delete means nobody has used it for 90 days, it isn't in Intune or Autopilot, and no BitLocker "
        "key is saved with it.",
        empty="No devices are registered in Entra ID.",
        optional=("Others with its name", "Registered", "Joining finished", "Disagrees with Intune", "Windows support"),
        unread=(
            *(() if r.keys is not None else ("Recovery keys", "Safe to delete")),
            *(() if r.autopilot is not None else ("In Autopilot", "Safe to delete")),
        ),
    )
    enrolled = {_low(d.get("azureADDeviceId")): d for d in r.managed if d.get("azureADDeviceId")}
    names = Counter(_name(e).lower() for e in r.entra)
    serials = {_low(a.get("managedDeviceId")) for a in r.autopilot or []} - {""}
    for e in sorted(r.entra, key=lambda e: as_text(e.get("approximateLastSignInDateTime"))):
        id_ = _low(e.get("deviceId"))
        own = enrolled.get(id_)
        days = devices.days_since(e.get("approximateLastSignInDateTime"), r.read)
        kept = None if r.keys is None else as_number((r.keys.get(id_) or {}).get("keys"))
        ready = None if r.autopilot is None else bool(own and _low(own.get("_id")) in serials) or _named(e, r.autopilot)
        safe = (
            None
            if kept is None or ready is None
            else bool(days is not None and days > devices.STALE_DAYS and not own and not kept and not ready)
        )
        support = devices.windows_support(devices.version(e), r.now.date()) if devices.is_windows(e) else None
        table.add(
            [
                device_link(r.snap, e),
                devices.os_label(e),
                JOIN_TYPES.get(e.get("trustType"), e.get("trustType") or "Unknown"),
                _seen(e.get("approximateLastSignInDateTime"), r.read, r.now),
                e.get("accountEnabled") is not False,
                own is not None,
                NOT_KNOWN if kept is None else kept,
                _yes(ready),
                _yes(safe),
                names[_name(e).lower()] - 1,
                devices.iso_day(e.get("registrationDateTime")),
                not (e.get("trustType") == "ServerAd" and not devices.parse_ts(e.get("registrationDateTime"))),
                _disagrees(e, own),
                SUPPORT.get(support.status, NOT_KNOWN) if support else "",
            ],
            "low" if safe else None,
            key=e["_id"],
        )
    return table


def as_number(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _named(record: dict, autopilot: list[dict]) -> bool:
    """Whether an Autopilot computer may be this record: Autopilot makes one named after the serial number."""
    name = _name(record).lower()
    return any(_low(a.get("serial")) == name for a in autopilot if a.get("serial"))


def _disagrees(record: dict, own: dict | None) -> str:
    """What Entra ID says about a device that Intune doesn't, or "" when they agree."""
    if own is None:
        return "Entra ID says it's managed. Intune doesn't have it" if record.get("isManaged") is True else ""
    if record.get("isManaged") is False:
        return "Intune has it. Entra ID says it isn't managed"
    state = own.get("complianceState")
    if record.get("isCompliant") is True and state == "noncompliant":
        return "Entra ID says it's compliant. Intune says it isn't"
    if record.get("isCompliant") is False and state == "compliant":
        return "Intune says it's compliant. Entra ID says it isn't"
    return ""


# -- How far behind --------------------------------------------------------------------------------


def _behind(r: Reading) -> Section:
    """Each device's version beside the newest one here, so there's no list of releases to go out of date."""
    table = Section(
        BEHIND,
        ["Device", "User", "System", "Version", "Newest here", "Behind", "Whole versions behind", "Last check-in"],
        intro="Each device beside the newest version another one here has. Windows computers are compared with "
        "others on the same release, by their monthly update.",
        empty="No devices are enrolled in Intune.",
        drifts=("Newest here",),
    )
    of: dict[str, list[tuple[tuple[int, ...], dict]]] = defaultdict(list)
    for d in r.managed:
        if devices.is_server(d) or (found := _version(devices.version(d))) is None:
            continue
        system = as_text(d.get("operatingSystem"))
        if devices.is_windows(d):
            if len(found) < 4:
                continue
            system = devices.windows_support(devices.version(d), r.now.date()).release
            system = system if system != "Windows" else f"Windows build {found[2]}"
            if system == "Windows 10":  # its releases have a build number each
                system = f"Windows 10 build {found[2]}"
        of[system].append((found, d))
    for system, held in sorted(of.items()):
        newest = max(found for found, _ in held)
        for found, d in sorted(held, key=lambda h: (h[0], _name(h[1]).lower())):
            table.add(
                [
                    device_link(r.snap, d),
                    d.get("userPrincipalName") or "",
                    system,
                    ".".join(map(str, found)),
                    ".".join(map(str, newest)),
                    found < newest,
                    "" if devices.is_windows(d) else newest[0] - found[0],
                    _seen(d.get("lastSyncDateTime"), r.read, r.now),
                ],
                "low" if found < newest else None,
                key=d["_id"],
                person=person_of(d, r.people),
            )
    return table


def _version(text: str | None) -> tuple[int, ...] | None:
    """ "18.6.2 (22G100)" as (18, 6, 2)."""
    found = re.match(r"\d+(\.\d+)*", as_text(text))
    if not found:
        return None
    parts = [int(p) for p in found[0].split(".")]
    while len(parts) > 1 and not parts[-1]:  # 18.0 and 18 are one version
        parts.pop()
    return tuple(parts)


# -- Defender for Endpoint -------------------------------------------------------------------------

REPORTING, SILENT, BROKEN = "Reporting", "Stopped reporting", "Not sending everything"
ABSENT, WAITING = "Not in Defender", "Seen, not added"
_HEALTH = {
    "active": REPORTING,
    "inactive": SILENT,
    "nosensordata": SILENT,
    "impairedcommunication": BROKEN,
    "nosensordataimpairedcommunication": BROKEN,
}


def _sensors(r: Reading) -> Section | None:
    if r.defender is None:
        return None
    table = Section(
        SENSORS,
        ["Device", "User", "Defender", "In Intune", "System", "Last seen by Defender"],
        intro="Every computer Intune manages, and every device Defender for Endpoint knows, once.",
        empty="No computers.",
    )
    known = {_low(d.get("entraId")): d for d in r.defender if d.get("entraId")}
    names: dict[str, list[dict]] = defaultdict(list)
    for d in r.defender:
        names[as_text(d.get("name")).split(".")[0].lower()].append(d)
    used: set[str] = set()
    rows = []
    for d in r.managed:
        if not devices.is_computer(d):
            continue
        same = names.get(_name(d).lower(), [])
        found = known.get(_low(d.get("azureADDeviceId"))) or (same[0] if len(same) == 1 else None)
        if found:
            used.add(found["_id"])
        rows.append((device_link(r.snap, d), d, found, "Yes", devices.os_label(d)))
    for found in r.defender:
        if found["_id"] not in used:
            system = " ".join(filter(None, (as_text(found.get("os")), as_text(found.get("version")))))
            rows.append((as_text(found.get("name")).split(".")[0] or "Unnamed device", {}, found, "No", system))
    for name, d, found, managed, system in sorted(rows, key=lambda x: str(x[0]).lower()):
        state = _sensor(found)
        table.add(
            [
                name,
                d.get("userPrincipalName") or "",
                state,
                managed,
                system,
                devices.iso_day(found.get("lastSeen")) if found else "",
            ],
            "medium" if state in (ABSENT, SILENT, BROKEN) and managed == "Yes" else None,
            key=d.get("_id") or f"defender:{found['_id']}",
            person=person_of(d, r.people) if d else None,
        )
    return table


def _sensor(found: dict | None) -> str:
    if found is None:
        return ABSENT
    if _low(found.get("onboarding")) not in ("", "onboarded"):
        return WAITING
    return _HEALTH.get(_low(found.get("health")), NOT_KNOWN)


# -- Autopilot -------------------------------------------------------------------------------------


def _autopilot(r: Reading, title: str, field: str, what: str) -> Section | None:
    if r.autopilot is None:
        return None
    table = Section(
        title,
        [what, "Computers", "Set up", "Never started", "Failed"],
        intro="Computers registered with Windows Autopilot. Never started means nobody has set it up yet.",
        empty="No computers are registered with Autopilot.",
    )
    held: dict[str, Counter] = defaultdict(Counter)
    for a in r.autopilot:
        held[as_text(a.get(field)) or "None"][a.get("state")] += 1
    for name, states in sorted(held.items(), key=lambda i: (-i[1].total(), i[0])):
        table.add(
            [name, states.total(), states["enrolled"], states["notContacted"], states["failed"] + states["blocked"]]
        )
    return table


@source(
    "device-details",
    "Devices in detail",
    "Every device with all that's known about it, a row for each.",
    ("devices", "device_health", "software_weaknesses", "autopilot"),
    needs=(ACCESS,),
)
def device_details(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if devices.objects(snap, "entra_device") is None:
        out.unavailable = NOT_COLLECTED
        return
    r = Reading(snap, now)
    found = [_records(r)]
    if laptops.intune(snap):
        found = [_every(r), _models(r), _behind(r), _speed(r), *found, _sensors(r)]
        found += [
            _autopilot(r, TAGS, "groupTag", "Group tag"),
            _autopilot(r, ORDERS, "purchaseOrder", "Purchase order"),
        ]
    else:
        out.notes.append(NO_INTUNE)
    out.sections = [s for s in found if s is not None]


# -- Whose they are --------------------------------------------------------------------------------

ENABLED, BLOCKED, GONE, NOBODY = "Can sign in", "Blocked", "No longer here", "Nobody"


@source(
    "device-people",
    "Devices and their people",
    "Whose each managed device is, and how many each person has.",
    ("devices", "device_health", "users", "admin_roles"),
    needs=(ACCESS, IDENTITY),
)
def device_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if devices.objects(snap, "entra_device") is None:
        out.unavailable = NOT_COLLECTED
        return
    if not laptops.intune(snap):
        out.unavailable = NO_INTUNE
        return
    known, roles = snap.objects("users", "user"), snap.objects("admin_roles", "role_assignment")
    if known is None:
        out.unavailable = "People haven't been collected yet. Refresh Users on the client page."
        return
    r = Reading(snap, now)
    users, admins = {u["_id"]: u for u in known}, {a.get("principalId") for a in roles or []}
    lost = () if roles is not None else ("Admin",)
    protections = r.protections()

    def about(person: str | None) -> tuple[str, str, str]:
        user = users.get(person or "")
        if user is None:
            return GONE, NOT_KNOWN, NOT_KNOWN if roles is None else _yes(person in admins)
        state = BLOCKED if user.get("accountEnabled") is False else ENABLED
        type_ = "Guest" if user.get("userType") == "Guest" else "Member"
        return state, type_, NOT_KNOWN if roles is None else _yes(person in admins)

    table = Section(
        WHOSE,
        ["Device", "Person", "Account", "Kind", "Last check-in", "Compliance", "Problems", "Protection"]
        + ["Encrypted", "Type", "Admin", "Owner", "Serial number"],
        intro="Each managed device beside the account it belongs to.",
        empty="No devices are enrolled in Intune.",
        optional=("Encrypted", "Type", "Admin", "Owner", "Serial number"),
        unread=(*r.unprotected, *lost),
    )
    held: dict[str, list[dict]] = defaultdict(list)
    for d in sorted(r.managed, key=lambda d: _name(d).lower()):
        person = person_of(d, r.people)
        if person:
            held[person].append(d)
        named = person or d.get("userPrincipalName")
        state, type_, admin = about(person) if named else (NOBODY, "", "")
        problems = r.problems(d)
        table.add(
            [
                device_link(snap, d),
                d.get("userPrincipalName") or "",
                state,
                kind(d),
                _seen(d.get("lastSyncDateTime"), r.read, r.now),
                COMPLIANCE.get(d.get("complianceState"), d.get("complianceState") or "Unknown"),
                problems,
                protections.get(d["_id"], ""),
                _yes(d.get("isEncrypted")) if devices.is_computer(d) else "",
                type_,
                admin,
                as_text(d.get("managedDeviceOwnerType")).capitalize(),
                serial(d),
            ],
            "medium" if state in (BLOCKED, GONE) or (admin == "Yes" and problems) else None,
            key=d["_id"],
            person=person,
        )

    people = Section(
        PEOPLE,
        ["Person", "Computers", "Phones and tablets", "Not compliant", "Their own", "Account", "Has a licence", "Type"]
        + ["Admin", "Last sign-in"],
        intro="Everybody with an account here, and the devices Intune says are theirs.",
        empty="No accounts.",
        optional=("Type", "Admin", "Last sign-in"),
        unread=lost,
    )
    for id_, user in sorted(users.items(), key=lambda i: as_text(i[1].get("userPrincipalName")).lower()):
        own = held.get(id_, [])
        state, type_, admin = about(id_)
        people.add(
            [
                user.get("userPrincipalName") or user.get("displayName") or id_,
                sum(kind(d) not in (MOBILE, OTHER) for d in own),
                sum(kind(d) == MOBILE for d in own),
                sum(d.get("complianceState") == "noncompliant" for d in own),
                sum(devices.is_personal(d) for d in own),
                state,
                bool(user.get("licensed")),
                type_,
                admin,
                last.date().isoformat() if (last := last_sign_in(user)) else "",
            ],
            key=id_,
            person=id_,
        )
    out.sections = [table, people]
