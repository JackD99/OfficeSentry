"""Laptop helpers shared by the replacement plan and the protection report: which computers count, when each is due
to be replaced and what's wrong with it, and what Microsoft Defender Antivirus says about it.

``collectors/device_health.py`` stores Endpoint analytics and antivirus data; the computers themselves are the
Devices collection's. Anything Microsoft didn't give is said to be not known, never counted as fine.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime

from . import client_settings, devices
from .snapshot import TenantSnapshot
from .values import as_text

COLLECTOR = "device_health"
READ, EMPTY, UNLICENSED, FAILED = "read", "empty", "unlicensed", "failed"
PARTIAL = "partial"  # read for some computers only: what was found is true, but there may be more
NOT_OFFERED = "not offered"  # Microsoft doesn't answer at the addresses that should have it: nobody's to fix
# The parts the collection reads, each on its own.
ANTIVIRUS, THREATS, PERFORMANCE, READINESS = "antivirus", "threats", "performance", "readiness"

# -- Settings: one price and one age for every client ------------------------------------------------

PRICE_KEY = "laptops.price"
YEARS_KEY = "laptops.replace_years"
SETTINGS = (PRICE_KEY, YEARS_KEY)
DEFAULT_YEARS = 4
YEARS_MIN, YEARS_MAX = 2, 10
PRICE_MAX = 100_000


def parse_price(value) -> float | None:
    """A price as entered ("850", "1,150.00"), or None when it's blank, zero or out of range."""
    try:
        price = round(float(str(value).replace(",", "").strip()), 2)
    except (TypeError, ValueError):
        return None
    return price if 0 < price <= PRICE_MAX else None


def parse_years(value) -> int | None:
    try:
        years = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return years if YEARS_MIN <= years <= YEARS_MAX else None


def _setting(conn, key: str, tenant_id: int | None = None) -> str | None:
    if tenant_id is not None:
        own = client_settings.given(conn, tenant_id, (key,)).get(key)
        if own is not None and (parse_price if key == PRICE_KEY else parse_years)(own) is not None:
            return own
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def price(conn, tenant_id: int | None = None) -> float | None:
    """What the MSP budgets for a new laptop (for this client), in its currency; None until it sets one."""
    return parse_price(_setting(conn, PRICE_KEY, tenant_id))


def replace_years(conn, tenant_id: int | None = None) -> int:
    """How many years after it was enrolled a laptop (of this client's) is due to be replaced."""
    return parse_years(_setting(conn, YEARS_KEY, tenant_id)) or DEFAULT_YEARS


# -- What was collected --------------------------------------------------------------------------------


def status(snap: TenantSnapshot) -> dict | None:
    """Each part's state, as the last collection left it; None when never collected."""
    rows = snap.objects(COLLECTOR, "device_health_status")
    if rows is None:
        return None
    return rows[0] if rows and isinstance(rows[0], dict) else {}


def intune(snap: TenantSnapshot) -> bool | None:
    """Whether the Devices collection read Intune's devices; None when it has never run."""
    rows = devices.objects(snap, "intune_status")
    if rows is None:
        return None
    return bool(rows and rows[0].get("available"))


def managed(snap: TenantSnapshot) -> list[dict]:
    return devices.objects(snap, "managed_device") or []


def number(value) -> int | None:
    """A count Microsoft gave, or None. It gives -1 for one it doesn't have."""
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return None
    return int(value)


# -- Which computers -----------------------------------------------------------------------------------

_VIRTUAL = re.compile(r"virtual|vmware|\bkvm\b|qemu|parallels|cloud ?pc", re.IGNORECASE)
_LAPTOP = re.compile(
    r"macbook|latitude|xps 1[3-7]|thinkpad|thinkbook|ideapad|yoga|elitebook|probook|zbook|dragonfly|notebook|laptop|"
    r"mobile workstation|surface (pro|book|go)|travelmate|swift|lifebook|zenbook|vivobook|expertbook|tecra|"
    r"port[eé]g[eé]",
    re.IGNORECASE,
)
_DESKTOP = re.compile(
    r"optiplex|thinkcentre|thinkstation|elitedesk|prodesk|eliteone|proone|esprimo|veriton|imac|mac ?mini|mac ?studio|"
    r"mac ?pro|\bnuc|all[- ]in[- ]one|\btower\b|\bdesktop\b",
    re.IGNORECASE,
)
LAPTOP, DESKTOP, UNKNOWN_KIND = "Laptop", "Desktop", "Not known"


def virtual(device: dict) -> bool:
    return bool(_VIRTUAL.search(f"{as_text(device.get('manufacturer'))} {as_text(device.get('model'))}"))


def kind(device: dict) -> str:
    """Laptop or desktop, by its model's name: Microsoft says which only in beta."""
    model = as_text(device.get("model"))
    if _LAPTOP.search(model):
        return LAPTOP
    return DESKTOP if _DESKTOP.search(model) else UNKNOWN_KIND


def is_pc(device: dict) -> bool:
    """A Windows or Mac computer that isn't a server."""
    return devices.is_computer(device) and not devices.is_server(device)


# -- Replacement ---------------------------------------------------------------------------------------

NOW = "Now"
SOON = "Within 12 months"
NO_AGE = "Age not known"
UNSEEN = "Not seen lately"
YEAR = 365.25
SLOW_START = 180  # seconds to start up and sign in
CRASHES = 3  # blue screens in 30 days
LOW_STORAGE = 0.1  # of the drive

RUNS, CAN, CANNOT, UNKNOWN = "Runs it", "Can upgrade", "Can't upgrade", "Not known"
NOT_WINDOWS = "Not a Windows PC"
# What fails Microsoft's check for Windows 11. A processor can't be changed in a laptop; the others sometimes can.
PROCESSOR = ("processorFamily", "processor64Bit", "processorCoreCount", "processorSpeed")
CHECKS = {
    "processorFamily": "processor too old",
    "processor64Bit": "processor isn't 64-bit",
    "processorCoreCount": "too few processor cores",
    "processorSpeed": "processor too slow",
    "tpm": "no TPM 2.0 security chip",
    "secureBoot": "Secure Boot not available",
    "ram": "not enough memory",
    "storage": "not enough storage",
    "os": "Windows version can't be upgraded",
}

HARD_DISK = "Hard disk instead of an SSD"
CRASHING = "Keeps crashing"
SLOW = "Slow to start"
FULL = "Storage nearly full"
OLD_WINDOWS = "Windows no longer supported"
FIXABLE = "Fails a Windows 11 check"


def later(years: int) -> str:
    """When, for a laptop due in ``years`` to ``years + 1`` years."""
    return f"In {years} to {years + 1} years"


@dataclass
class Laptop:
    device: dict
    when: str
    why: str
    windows_11: str
    problems: list[str] = field(default_factory=list)
    performance: dict = field(default_factory=dict)

    @property
    def start_seconds(self) -> int | None:
        return start_seconds(self.performance)


def start_seconds(performance: dict) -> int | None:
    """Seconds to start up and sign in; None unless Microsoft measured both."""
    boot, login = number(performance.get("bootMs")), number(performance.get("loginMs"))
    return round((boot + login) / 1000) if boot and login else None


def crashes(performance: dict) -> int | None:
    """Blue screens in 30 days. Microsoft gives 0 before it has enough data too, so that 0 isn't an answer."""
    found = number(performance.get("blueScreens"))
    return None if found == 0 and performance.get("health") not in ("needsAttention", "meetingGoals") else found


def storage(device: dict) -> tuple[int, int] | None:
    """(free, total) bytes. Intune's default for free is 0, so 0 is no answer."""
    free = number(device.get("freeStorageSpaceInBytes"))
    total = number(device.get("totalStorageSpaceInBytes"))
    return (free, total) if free and total and free <= total else None


def by_device(rows: list[dict] | None, computers: list[dict]) -> dict[str, dict]:
    """Endpoint analytics rows by Intune device ID: by the ID they carry, else by a name only one computer (and
    one row) has, since Microsoft doesn't promise that the ID is the device's."""
    ids = {as_text(d.get("_id")).lower() for d in computers} - {""}
    names = Counter(as_text(d.get("deviceName")).lower() for d in computers)
    rows = [r for r in rows or [] if isinstance(r, dict)]
    row_names = Counter(as_text(r.get("name")).lower() for r in rows)
    named = {as_text(d.get("deviceName")).lower(): as_text(d.get("_id")).lower() for d in computers}
    out: dict[str, dict] = {}
    for r in rows:
        name = as_text(r.get("name")).lower()
        for given in (r.get("deviceId"), r.get("_id")):
            if as_text(given).lower() in ids:
                out[as_text(given).lower()] = r
                break
        else:
            if name and names.get(name) == 1 and row_names[name] == 1 and named[name]:
                out.setdefault(named[name], r)
    return out


def windows_11(device: dict, readiness: dict | None) -> str:
    """Whether a computer runs Windows 11 or could."""
    if not devices.is_windows(device):
        return NOT_WINDOWS
    build = devices.windows_build(device.get("osVersion"))
    if build is not None and build > devices.LAST_WINDOWS_10:
        return RUNS
    answer = (readiness or {}).get("eligibility")
    return {"upgraded": RUNS, "capable": CAN, "notCapable": CANNOT}.get(
        answer if isinstance(answer, str) else "", UNKNOWN
    )


def failed_checks(readiness: dict | None) -> list[str]:
    failed = (readiness or {}).get("failed")
    return [c for c in CHECKS if isinstance(failed, list) and c in failed]


def due_on(enrolled: date, years: int) -> date:
    """The day a laptop enrolled then reaches the age it's replaced at."""
    try:
        return enrolled.replace(year=enrolled.year + years)
    except ValueError:  # 29 February
        return enrolled.replace(year=enrolled.year + years, day=28)


def assess(
    device: dict, readiness: dict | None, performance: dict | None, years: int, read: datetime, now: datetime
) -> Laptop:
    """When a laptop is due to be replaced and why, and what else is wrong with it."""
    performance = performance or {}
    eleven = windows_11(device, readiness)
    failed = failed_checks(readiness) if eleven == CANNOT else []
    # Microsoft says no without saying why, or because of the processor: nothing to fix.
    beyond = eleven == CANNOT and (not failed or any(c in PROCESSOR for c in failed))
    problems = []
    if devices.is_windows(device):
        support = devices.windows_support(device.get("osVersion"), now.date())
        if support.status == "ended":
            problems.append(OLD_WINDOWS)
    if eleven == CANNOT and not beyond:
        problems.append(FIXABLE)
    if performance.get("disk") == "hdd":
        problems.append(HARD_DISK)
    if (crashes(performance) or 0) >= CRASHES:
        problems.append(CRASHING)
    if (start_seconds(performance) or 0) >= SLOW_START:
        problems.append(SLOW)
    if (space := storage(device)) and space[0] < space[1] * LOW_STORAGE:
        problems.append(FULL)

    found = Laptop(device, NO_AGE, "", eleven, problems, performance)
    enrolled = devices.parse_day(device.get("enrolledDateTime"))
    unseen = devices.days_since(device.get("lastSyncDateTime"), read)
    if unseen is not None and unseen > devices.STALE_DAYS:
        found.when = UNSEEN
        found.why = f"No check-in for more than {devices.STALE_DAYS} days: find out if it's still used before budgeting"
        return found
    if beyond:
        reasons = [CHECKS[c] for c in failed]
        found.when = NOW
        found.why = "Can't run Windows 11" + (f": {', '.join(reasons)}" if reasons else "")
        return found
    notes = []
    if enrolled is None or enrolled > now.date():
        notes.append("Intune gives no enrolment date")
    else:
        due = due_on(enrolled, years)
        left = (due - now.date()).days
        if left <= 0:
            found.when = NOW
            notes.append(f"Enrolled {years} or more years ago")
        elif left <= 365:
            found.when = SOON
            notes.append(f"Reaches {years} years in {due:%B %Y}")
        else:
            found.when = later(min(int(left / YEAR), years - 1) or 1)
    if failed:
        notes.append(
            f"Fails Microsoft's Windows 11 check, which may be fixable: {', '.join(CHECKS[c] for c in failed)}"
        )
    elif eleven == CAN and OLD_WINDOWS in problems:
        notes.append("Can run Windows 11, so upgrade it whether or not it's replaced")
    elif eleven == UNKNOWN and OLD_WINDOWS in problems:
        notes.append("Whether it can run Windows 11 isn't known")
    found.why = ". ".join(notes)
    return found


# -- Protection ----------------------------------------------------------------------------------------

REPORT_DAYS = 30  # an antivirus report older than this says nothing about today

PROTECTED = "Protected"
THREAT = "Threat to deal with"
CLEANUP = "Clean-up not finished"
OFF = "Defender is off"
OUTDATED = "Out of date"
OVERDUE = "Scan overdue"
SILENT = "Not known"
STATES = (THREAT, CLEANUP, OFF, OUTDATED, OVERDUE, SILENT, PROTECTED)  # what needs doing first
FLAGS = {
    THREAT: "critical",
    CLEANUP: "high",
    OFF: "high",
    OUTDATED: "medium",
    OVERDUE: "medium",
    SILENT: "low",
    PROTECTED: None,
}

_OFF = {"serviceNotRunning", "serviceStartedWithoutMalwareProtection", "productExpired"}
_OUTDATED = {"avSignaturesOutOfDate", "platformOutOfDate", "signatureOrPlatformEndOfLifeIsPastOrIsImpending"}
CLEANING = {
    "fullScanPending": "Needs a full scan to finish cleaning",
    "rebootPending": "Needs a restart to finish cleaning",
    "manualStepsPending": "Needs someone to finish cleaning by hand",
    "offlineScanPending": "Needs an offline scan to finish cleaning",
    "critical": "Defender reports a critical failure",
}

# Threat states: what happened, and whether someone still has to do something.
THREAT_STATES = {
    "active": ("Still active", True),
    "actionFailed": ("Couldn't be removed", True),
    "manualStepsRequired": ("Needs steps by hand", True),
    "fullScanRequired": ("Needs a full scan", True),
    "rebootRequired": ("Needs a restart", True),
    "allowed": ("Allowed by someone", True),
    "remediatedWithNonCriticalFailures": ("Removed, with minor problems", False),
    "quarantined": ("Quarantined", False),
    "removed": ("Removed", False),
    "cleaned": ("Cleaned", False),
    "noStatusCleared": ("Cleared", False),
}


def happened(threat: dict) -> tuple[str, bool]:
    """What happened to a threat, and whether it still needs someone. A state Office Sentry doesn't know does."""
    state = threat.get("state")
    return THREAT_STATES.get(state if isinstance(state, str) else "", ("Not known", True))


def has_antivirus(device: dict) -> bool:
    """Whether Intune reports antivirus for this device: Windows PCs only."""
    return devices.is_windows(device)


def protection(device: dict, antivirus: dict | None, open_threat: bool, now: datetime) -> tuple[str, list[str]]:
    """One of ``STATES`` and what's wrong. Protected takes an answer to every question, from a recent report."""
    antivirus = antivirus or {}
    problems = []
    if open_threat:
        problems.append("A threat it found needs dealing with")
    reported = devices.days_since(antivirus.get("lastReported") or device.get("lastSyncDateTime"), now)
    if not antivirus or reported is None or reported > REPORT_DAYS:
        problems.append(
            "Intune has no antivirus report for it"
            if not antivirus or reported is None
            else f"No antivirus report for more than {REPORT_DAYS} days"
        )
        return (THREAT if open_threat else SILENT), problems
    flags = {f.strip() for f in as_text(antivirus.get("productStatus")).split(",")}
    enabled, live = antivirus.get("enabled"), antivirus.get("realTime")
    stale, scan = antivirus.get("signaturesOverdue"), antivirus.get("quickScanOverdue")
    off = enabled is False or live is False or bool(flags & _OFF)
    if enabled is False or flags & _OFF:
        problems.append("Microsoft Defender Antivirus is off")
    elif live is False:
        problems.append("Real-time protection is off")
    old = stale is True or bool(flags & _OUTDATED)
    if old:
        problems.append("Virus definitions or Defender itself out of date")
    if scan is True:
        problems.append("Quick scan overdue")
    cleaning = CLEANING.get(as_text(antivirus.get("deviceState")))
    if cleaning:
        problems.append(cleaning)
    if open_threat or cleaning:
        return (THREAT if open_threat else CLEANUP), problems
    if off:
        return OFF, problems
    if old:
        return OUTDATED, problems
    if scan is True:
        return OVERDUE, problems
    if not (enabled is True and live is True and stale is False and scan is False):
        return SILENT, [*problems, "Intune's antivirus report leaves out part of the answer"]
    if antivirus.get("tamper") is False:
        problems.append("Tamper protection is off")
    return PROTECTED, problems


_CATEGORIES = {
    "potentialUnwantedSoftware": "Unwanted software",
    "enterpriseUnwantedSoftware": "Unwanted software",
    "ransom": "Ransomware",
    "remote_Control_Software": "Remote control software",
    "hipsRule": "Blocked by a rule",
    "aolExploit": "Exploit",
    "icqExploit": "Exploit",
    "invalid": "",
    "unknown": "",
    "known": "",
    "spp": "",
}


def category(value) -> str:
    """Microsoft's kind of threat in words: "trojanDownloader" is "Trojan downloader"."""
    text = as_text(value)
    if text in _CATEGORIES:
        return _CATEGORIES[text]
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).replace("_", " ").capitalize()
