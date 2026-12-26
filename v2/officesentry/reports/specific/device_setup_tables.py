"""Rows for the report library's reports on how devices came into Intune and what a phone says about itself, the version
of Defender on each computer, what enrolment asks of people, and whose name each Entra ID record is in.

A field Microsoft wouldn't answer for is missing from what's stored, not empty, so it reads "Not read" here. Nothing
here calls Microsoft.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime

from ... import devices, laptops, weaknesses
from ...snapshot import TenantSnapshot
from ...values import as_text
from ..data_reports import JOIN_TYPES, DataReport, Section, _seen, device_link
from ..laptop_protection import person_of
from ..registry import source
from .devices_tables import (
    ACCESS,
    BLOCKED,
    ENABLED,
    GONE,
    IDENTITY,
    MOBILE,
    NO_INTUNE,
    NOBODY,
    NOT_COLLECTED,
    NOT_KNOWN,
    Reading,
    _low,
    _name,
    _yes,
    kind,
)
from .policies_tables import NOT_READ
from .policies_tables import Reading as Policies

ENROLLED, CATEGORIES, PHONES = "How each device was enrolled", "Device categories", "Phones and tablets"
VERSIONS = "Defender versions"
LIMITS, SETUP, HELLO = "Device limits", "Setup screens", "Windows Hello settings"
RECORDS, RISK = "Whose each record is", "Risk of each device"
NONE = "None"

MANAGER = "Enrolment manager account"
WAYS = {
    "userenrollment": "By its user",
    "deviceenrollmentmanager": MANAGER,
    "applebulkwithuser": "Apple's automatic enrolment",
    "applebulkwithoutuser": "Apple's automatic enrolment, no user",
    "windowsazureadjoin": "Joined to Entra ID",
    "windowsbulkuserless": "Windows bulk enrolment",
    "windowsautoenrollment": "Automatically, when signed in",
    "windowsbulkazuredomainjoin": "Windows bulk enrolment",
    "windowscomanagement": "From Configuration Manager",
    "windowsazureadjoinusingdeviceauth": "Autopilot, no user",
    "appleuserenrollment": "Apple user enrolment",
    "appleuserenrollmentwithserviceaccount": "Apple user enrolment",
    "azureadjoinusingazurevmextension": "From Azure",
    "androidenterprisededicateddevice": "Android, for one job",
    "androidenterprisefullymanaged": "Android, fully managed",
    "androidenterprisecorporateworkprofile": "Android, company phone with a work profile",
    "androidaospuserowneddeviceenrollment": "Android without Google",
    "androidaospuserlessdeviceenrollment": "Android without Google, no user",
}
THREATS = {
    "activated": "Set up, no answer yet",
    "deactivated": "Switched off",
    "secured": "Safe",
    "lowseverity": "Low risk",
    "mediumseverity": "Medium risk",
    "highseverity": "High risk",
    "unresponsive": "Not answering",
    "compromised": "Compromised",
    "misconfigured": "Set up wrongly",
}
AT_RISK = ("Medium risk", "High risk", "Compromised")


def _said(device: dict, field: str) -> str | None:
    """What a device says in one of the fields read since 2.28: None when Microsoft wasn't asked or wouldn't answer."""
    if field not in device:
        return None
    text = as_text(device.get(field)).strip()
    return "" if text.lower() in ("", "unknown", "none", "n/a") else text


def _is_apple_phone(device: dict) -> bool:
    return _low(device.get("operatingSystem")).startswith(("ios", "ipados", "iphone", "ipad"))


def _unread(managed: list[dict], columns: dict[str, str]) -> tuple[str, ...]:
    """The columns nothing was read for, by the field each is from."""
    return tuple(c for c, f in columns.items() if managed and not any(f in d for d in managed))


# -- How they came in ------------------------------------------------------------------------------


def _enrolled(r: Reading) -> tuple[Section, Section | None]:
    fields = {"How it was enrolled": "deviceEnrollmentType", "Category": "deviceCategoryDisplayName"}
    fields |= {"Enrolment profile": "enrollmentProfileName", "Supervised": "isSupervised"}
    table = Section(
        ENROLLED,
        ["Device", "User", "Kind", "System", "How it was enrolled", "Enrolled", "Owner", "Category"]
        + ["Enrolment profile", "Supervised"],
        intro="Supervised is Apple's word for an iPhone or iPad the company set up itself, so more can be managed.",
        empty="No devices are enrolled in Intune.",
        optional=("Enrolment profile", "Supervised"),
        unread=_unread(r.managed, fields),
    )
    held: dict[str, list[dict]] = defaultdict(list)
    for d in sorted(r.managed, key=lambda d: _name(d).lower()):
        way, category, profile = (_said(d, f) for f in list(fields.values())[:3])
        if category is not None:
            held[category or NONE].append(d)
        supervised = NOT_READ if "isSupervised" not in d else _yes(d["isSupervised"])
        company = _low(d.get("managedDeviceOwnerType")) == "company"
        table.add(
            [
                device_link(r.snap, d),
                d.get("userPrincipalName") or "",
                kind(d),
                devices.os_label(d),
                NOT_READ if way is None else WAYS.get(way.lower(), way) or NOT_KNOWN,
                devices.iso_day(d.get("enrolledDateTime")),
                as_text(d.get("managedDeviceOwnerType")).capitalize(),
                NOT_READ if category is None else category or NONE,
                NOT_READ if profile is None else profile,
                supervised if _is_apple_phone(d) else "",
            ],
            "low" if _is_apple_phone(d) and company and supervised == "No" else None,
            key=d["_id"],
            person=person_of(d, r.people),
        )
    categories = Section(
        CATEGORIES,
        ["Category", "Devices", "Computers", "Phones and tablets", "Not compliant", "Not seen for 30 days"],
        intro="The categories people pick from when they enrol, or an admin sets.",
        empty="No devices are enrolled in Intune.",
    )
    for name, of in sorted(held.items(), key=lambda i: (i[0] == NONE, -len(i[1]), i[0].lower())):
        quiet = (devices.days_since(d.get("lastSyncDateTime"), r.read) for d in of)
        categories.add(
            [
                name,
                len(of),
                sum(devices.is_computer(d) for d in of),
                sum(kind(d) == MOBILE for d in of),
                sum(d.get("complianceState") == "noncompliant" for d in of),
                sum(days is not None and days > 30 for days in quiet),
            ],
            key=name,
        )
    return table, categories if held or not r.managed else None  # none known isn't no devices


def _phones(r: Reading) -> Section:
    fields = {"Mobile network": "subscriberCarrier", "Security patch": "androidSecurityPatchLevel"}
    fields |= {"Phone security app says": "partnerReportedThreatState"}
    phones = [d for d in r.managed if kind(d) == MOBILE]
    table = Section(
        PHONES,
        ["Device", "User", "Model", "System", "Security patch", "Mobile network", "Phone security app says"]
        + ["Owner", "Last check-in"],
        intro="Only Android phones have a security patch of their own. An iPhone's comes with its version.",
        empty="No phones or tablets are enrolled in Intune.",
        unread=_unread(phones, fields),
    )
    for d in sorted(phones, key=lambda d: _name(d).lower()):
        network, patch, threat = (_said(d, f) for f in fields.values())
        android = _low(d.get("operatingSystem")).startswith("android")
        said = NOT_READ if threat is None else THREATS.get(threat.lower(), threat)
        table.add(
            [
                device_link(r.snap, d),
                d.get("userPrincipalName") or "",
                as_text(d.get("model")) or NOT_KNOWN,
                devices.os_label(d),
                "" if not android else NOT_READ if patch is None else devices.iso_day(patch) or NOT_KNOWN,
                NOT_READ if network is None else network,
                said,
                as_text(d.get("managedDeviceOwnerType")).capitalize(),
                _seen(d.get("lastSyncDateTime"), r.read, r.now),
            ],
            "high" if said in AT_RISK else None,
            key=d["_id"],
            person=person_of(d, r.people),
        )
    return table


# -- Which Defender --------------------------------------------------------------------------------


def _month(version: str) -> int | None:
    """The month a Defender version came out, counted from year 0: "4.18.25080.5" is August 2025."""
    found = re.fullmatch(r"\d+\.\d+\.(\d\d)(0[1-9]|1[0-2])\d*(?:\.\d+)*", version)
    return int(found[1]) * 12 + int(found[2]) if found else None


def _versions(r: Reading) -> Section | None:
    if r.health.get(laptops.ANTIVIRUS) != laptops.READ:
        return None
    states = {_low(s.get("_id")): s for s in r.snap.objects(laptops.COLLECTOR, "antivirus_state") or []}
    held = [(d, states.get(_low(d["_id"])) or {}) for d in r.managed if laptops.is_pc(d) and laptops.has_antivirus(d)]
    asked = not states or any("app" in s for s in states.values())
    table = Section(
        VERSIONS,
        ["Device", "User", "Defender app", "Newest app here", "Months behind", "Defender engine", "Newest engine here"]
        + ["Virus definitions", "Last report"],
        optional=("Virus definitions",),
        intro="Defender gets a new app and a new engine about once a month. Microsoft helps only with the newest and "
        "the two before it.",
        empty="No Windows computers are enrolled in Intune.",
        drifts=("Newest app here", "Newest engine here"),
        unread=()
        if asked
        else ("Defender app", "Newest app here", "Months behind", "Defender engine", "Virus definitions"),
    )
    parts = {f: [v for _, s in held if _month(v := as_text(s.get(f))) is not None] for f in ("app", "engine")}
    newest = {f: max(found, key=lambda v: tuple(map(int, v.split("."))), default="") for f, found in parts.items()}
    for d, s in sorted(held, key=lambda h: _name(h[0]).lower()):
        months = [_month(newest[f]) - m for f in parts if (m := _month(as_text(s.get(f)))) is not None]
        behind = max(months, default=None)
        table.add(
            [
                device_link(r.snap, d),
                d.get("userPrincipalName") or "",
                as_text(s.get("app")) or NOT_KNOWN,
                newest["app"],
                NOT_KNOWN if behind is None else behind,
                as_text(s.get("engine")) or NOT_KNOWN,
                newest["engine"],
                as_text(s.get("signatureVersion")) or NOT_KNOWN,
                devices.iso_day(s.get("lastReported")),
            ],
            "medium" if behind and behind >= 3 else None,
            key=d["_id"],
            person=person_of(d, r.people),
        )
    return table


# -- What enrolment asks for -----------------------------------------------------------------------

EVERYBODY = "Everybody else"  # the one Intune falls back on
_STATES = {"enabled": "On", "disabled": "Off", "notConfigured": "Not set"}
_NEEDS = {"enabled": "Yes", "disabled": "No", "notConfigured": "Not set"}


def _set(settings: dict, field: str) -> str:
    value = settings.get(field)
    return NOT_KNOWN if value is None else _yes(value) if isinstance(value, bool) else _NEEDS.get(value, as_text(value))


@source(
    "enrolment-settings",
    "Enrolment settings in detail",
    "How many devices people may enrol, what a new computer waits for, and Windows Hello, with who gets each.",
    ("autopilot", "groups", "group_nesting"),
    needs=(ACCESS,),
)
def enrolment_settings(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    found = [s for s in snap.objects("autopilot", "enrolment_setting") or [] if isinstance(s.get("settings"), dict)]
    if not found:  # Intune always has a default of each kind, so none stored means they weren't read
        out.unavailable = (
            "Enrolment settings haven't been read yet. Refresh Autopilot and enrolment on the client page."
        )
        return
    who = Policies(snap)
    end = ("Goes to", "Order", "Last changed")

    def add(table: Section, setting: dict, cells: list, flag: str | None = None) -> None:
        default = setting.get("default") is True
        table.add(
            [
                as_text(setting.get("name")) or "Unnamed setting",
                *cells,
                EVERYBODY if default else NOT_READ if "assignments" not in setting else who.goes_to(setting),
                "Last" if default else setting.get("priority") or "",
                devices.iso_day(setting.get("modified")),
            ],
            flag,
            key=setting["_id"],
        )

    def order(setting: dict) -> tuple[bool, int]:
        return setting.get("default") is True, setting.get("priority") or 0

    of = {k: sorted((s for s in found if s.get("kind") == k), key=order) for k in ("limit", "setup", "hello")}
    rule = "Somebody who is in more than one gets the first."
    limits = Section(LIMITS, ["Setting", "Devices each person may enrol", *end], intro=rule)
    for s in of["limit"]:
        add(limits, s, [s["settings"].get("limit") or NOT_KNOWN])
    setup = Section(
        SETUP,
        ["Setting", "Shows progress", "Gives up after (minutes)", "Can be used if setup fails", "Can be reset"]
        + ["Autopilot only", "Apps it waits for", *end],
        intro=f"What a new Windows computer waits for before somebody can use it. {rule}",
        optional=("Can be reset", "Autopilot only", "Order"),
    )
    for s in of["setup"]:
        kept, shows = s["settings"], _set(s["settings"], "showInstallationProgress")
        fields = ("allowDeviceUseOnInstallFailure", "allowDeviceResetOnInstallFailure")
        apps = s.get("apps")
        waits = len(apps) if apps else "All given to it" if isinstance(apps, list) else NOT_KNOWN
        rest = [
            kept.get("installProgressTimeoutInMinutes") or NOT_KNOWN,
            *(_set(kept, f) for f in fields),
            _set(kept, "trackInstallProgressForAutopilotOnly"),
            waits,
        ]
        add(setup, s, [shows, *(rest if shows != "No" else [""] * len(rest))])
    hello = Section(
        HELLO,
        ["Setting", "Windows Hello", "Shortest PIN", "PIN lasts (days)", "Needs a TPM chip", "Face or fingerprint"]
        + ["Security keys", *end],
        intro="What Windows asks for when somebody first sets up a computer. Endpoint security policies can change it "
        "later.",
        optional=("PIN lasts (days)", "Security keys", "Order"),
    )
    for s in of["hello"]:
        kept, state = s["settings"], as_text(s["settings"].get("state"))
        rest = [
            kept.get("pinMinimumLength") or NOT_KNOWN,
            kept.get("pinExpirationInDays") or "For ever",
            _set(kept, "securityDeviceRequired"),
            _set(kept, "unlockWithBiometricsEnabled"),
            _set(kept, "securityKeyForSignIn"),
        ]
        add(hello, s, [_STATES.get(state, NOT_KNOWN), *(rest if state == "enabled" else [""] * len(rest))])
    out.sections = [t for t in (limits, setup, hello) if t.rows]


@source(
    "device-setup",
    "How devices are set up",
    "How each device came into Intune, what phones say about themselves, and Defender versions.",
    ("devices", "device_health"),
    needs=(ACCESS,),
)
def device_setup(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if devices.objects(snap, "entra_device") is None:
        out.unavailable = NOT_COLLECTED
        return
    if not laptops.intune(snap):
        out.unavailable = NO_INTUNE
        return
    r = Reading(snap, now)
    out.sections = [s for s in (*_enrolled(r), _phones(r), _versions(r)) if s is not None]


# -- Whose name a record is in ---------------------------------------------------------------------


@source(
    "device-record-people",
    "Whose each device record is",
    "Each device in Entra ID beside the people it's registered to.",
    ("devices", "users"),
    needs=(ACCESS, IDENTITY),
)
def device_record_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    # As stored: the cleaned records keep only text, and the owners are a list.
    records, users = snap.objects("devices", "entra_device"), snap.objects("users", "user")
    if records is None or users is None:
        out.unavailable = NOT_COLLECTED if records is None else "People haven't been collected yet. Refresh Users."
        return
    known, read = {u["_id"]: u for u in users}, snap.read_at("devices", now)
    table = Section(
        RECORDS,
        ["Device", "Registered to", "Account", "System", "Join type", "Last seen", "In Intune", "Switched on"],
        intro="Who joined or registered each device. A record keeps their name after they leave.",
        empty="No devices are registered in Entra ID.",
    )
    managed = {_low(d.get("azureADDeviceId")) for d in devices.objects(snap, "managed_device") or []} - {""}
    lost = 0
    for raw in sorted(records, key=lambda e: _name(devices.clean(e)).lower()):
        e, owners = devices.clean(raw), raw.get("registeredOwners")
        if not isinstance(owners, list):
            lost += 1
        for o in owners if isinstance(owners, list) and owners else [None]:
            user = known.get(o["id"]) if o else None
            if o is None:
                name, state = (NOT_READ, NOT_READ) if not isinstance(owners, list) else ("", NOBODY)
            elif user is None:
                name, state = as_text(o.get("userPrincipalName")) or o["id"], GONE
            else:
                name = user.get("userPrincipalName") or user.get("displayName") or o["id"]
                state = BLOCKED if user.get("accountEnabled") is False else ENABLED
            table.add(
                [
                    device_link(snap, e),
                    name,
                    state,
                    devices.os_label(e),
                    JOIN_TYPES.get(e.get("trustType"), e.get("trustType") or "Unknown"),
                    _seen(e.get("approximateLastSignInDateTime"), read, now),
                    _low(e.get("deviceId")) in managed,
                    e.get("accountEnabled") is not False,
                ],
                "medium" if state in (BLOCKED, GONE) else None,
                key=f"{e['_id']}:{o['id'] if o else ''}",
                person=o["id"] if user else None,
            )
    if records and lost == len(records):
        table.unread = ("Registered to", "Account")
    out.sections = [table]


# -- How risky Defender says each one is -----------------------------------------------------------

_LEVELS = ("riskScore", "exposureLevel")


@source(
    "device-risk",
    "How risky each device is",
    "How risky and how exposed Defender for Endpoint says each device is.",
    ("software_weaknesses", "devices"),
    needs=(ACCESS, "reports.tenant"),  # the risk is about alerts, which are in the tenant's area
    staff_only=True,  # a list of whose computers are the easiest to attack
    dated=False,  # both change by the hour, and only the last answer means anything
)
def device_risk(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    r = Reading(snap, now)
    if r.defender is None:
        out.unavailable = "Defender for Endpoint's devices couldn't be read, or this client doesn't have it."
        return
    table = Section(
        RISK,
        ["Device", "User", "Risk", "Exposure", "Last seen by Defender"],
        intro="Risk goes by the alerts open on a device, so None means no open alerts, not that it's safe. Exposure "
        "goes by the security fixes it still needs. No data means Defender hasn't heard from it for a while, or can't "
        "check its system.",
        empty="Defender for Endpoint knows no devices.",
        meanings={
            "Risk": {"None": "No alerts are open on it. That doesn't mean it's safe."},
            "Exposure": {"No data": "Defender hasn't heard from it for a while, or can't check its system."},
        },
    )
    by_id, by_name = {}, defaultdict(list)
    for d in r.managed:
        by_id[_low(d.get("azureADDeviceId"))] = d
        by_name[_name(d).lower()].append(d)
    by_id.pop("", None)
    levels = {level: n for n, level in enumerate(weaknesses.RISKS)}
    found = [(as_text(d.get("name")).split(".")[0] or "Unnamed device", d) for d in r.defender]
    for name, d in sorted(found, key=lambda f: (-max(levels.get(f[1].get(k), 0) for k in _LEVELS), f[0].lower())):
        same = by_name.get(name.lower(), [])
        own = by_id.get(_low(d.get("entraId"))) or (same[0] if len(same) == 1 else None)
        risk = d.get("riskScore") if d.get("riskScore") in weaknesses.RISKS else NOT_KNOWN
        exposure = d.get("exposureLevel") if d.get("exposureLevel") in weaknesses.EXPOSURES else NOT_KNOWN
        table.add(
            [
                device_link(snap, own) if own else name,
                own.get("userPrincipalName") or "" if own else "",
                risk,
                "No data" if exposure == "None" else exposure,
                devices.iso_day(d.get("lastSeen")),
            ],
            "high" if "High" in (risk, exposure) else "medium" if "Medium" in (risk, exposure) else None,
            key=d["_id"],
            person=person_of(own, r.people) if own else None,
        )
    if r.defender and not any(k in d for d in r.defender for k in _LEVELS):
        table.unread = ("Risk", "Exposure")
    out.sections = [table]
