"""Autopilot and enrolment: computers registered with Windows Autopilot and whether each was ever set up, and who
may enrol a device in Intune, personal ones included.

Reads what ``collectors/autopilot.py`` stores (through ``enrolment``) and the devices Intune manages, so nothing
here calls Microsoft. A computer that was registered but never set up is usually still in its box, or was set up
without Autopilot and so without the policies it brings.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from .. import devices, enrolment
from ..devices import iso_day
from ..permission_batch import waiting_text
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from .data_reports import Chart, DataReport, Rows, Section, Tile, device_link, metric_trend
from .registry import report
from .set_aside import NoLicence

COMPUTERS = "Autopilot computers"
WHO = "Who may enrol"
PERSONAL = "Personal devices in Intune"
APPLE = "Apple certificates and tokens"
APPLE_SOON, APPLE_NEAR = 30, 90  # days left that flag one
EVERYONE = "Everyone else"  # whom the default policy applies to
NOT_COLLECTED = (
    'Autopilot and enrolment haven\'t been collected yet. Refresh "Autopilot and enrolment" on the client page.'
)
NO_INTUNE = NoLicence("Autopilot and enrolment come from Intune, which this tenant doesn't have (or hasn't set up).")
FAILED = "Autopilot and enrolment couldn't be read; see the Autopilot and enrolment collection's log."
# What needs doing first, and how much it matters.
FLAGS = {
    enrolment.FAILED: "medium",
    enrolment.BLOCKED: "medium",
    enrolment.NEVER: "low",
    enrolment.GONE: "low",
    enrolment.RESET: None,
    enrolment.SET_UP: None,
}


def _computers(snap: TenantSnapshot, now: datetime) -> tuple[Section, list[Tile]]:
    names = {
        d["_id"].lower(): device_link(snap, d)
        for d in devices.objects(snap, "managed_device") or []
        if isinstance(d.get("_id"), str)
    }
    table = Section(
        COMPUTERS,
        [
            "Serial number",
            "Make",
            "Model",
            "Group tag",
            "State",
            "Assigned to",
            "Last contact",
            "Name in Intune",
            "Purchase order",
        ],
        intro="Every computer registered with Windows Autopilot. One that was never set up is still in its box, or "
        "was set up without Autopilot; one no longer in Intune was retired or wiped, but its registration remains.",
        empty="No devices registered with Windows Autopilot.",
        optional=("Purchase order",),
        chart=Chart("State"),
    )
    rows = []
    for d in snap.objects(enrolment.COLLECTOR, "autopilot_device") or []:
        progress = enrolment.progress(d)
        rows.append(
            (
                (list(FLAGS).index(progress), str(d.get("serial") or "").lower()),
                [
                    d.get("serial") or "No serial number",
                    d.get("manufacturer") or "",
                    d.get("model") or "",
                    d.get("groupTag") or "",
                    progress,
                    d.get("user") or "",
                    iso_day(d.get("lastContact")),
                    names.get(enrolment.managed_id(d) or "") or "",
                    d.get("purchaseOrder") or "",
                ],
                FLAGS[progress],
            )
        )
    for _, row, flag in sorted(rows, key=lambda r: r[0]):
        table.add(row, flag)
    found = Counter(row[4] for _, row, _ in rows)
    never, broken = found[enrolment.NEVER], found[enrolment.FAILED] + found[enrolment.BLOCKED]
    tiles = [
        Tile(
            COMPUTERS,
            len(rows),
            f"{found[enrolment.SET_UP]} set up" if rows else "None registered",
            rows=Rows(COMPUTERS),
            trend=metric_trend(snap, "autopilot.devices", now),
        ),
        Tile(
            "Never set up",
            never,
            "Registered but not enrolled" if never else ("Every one has been" if rows else "None registered"),
            "warn" if never else "ok",
            Rows(COMPUTERS, {"State": enrolment.NEVER}),
        ),
    ]
    if broken:
        tiles.append(
            Tile(
                "Failed or blocked",
                broken,
                "Couldn't finish setting up",
                "bad",
                Rows(COMPUTERS, {"State": [enrolment.FAILED, enrolment.BLOCKED]}),
            )
        )
    return table, tiles


def _versions(rule: dict) -> str:
    low, high = rule.get("min"), rule.get("max")
    if low and high:
        return f"{low} to {high}"
    if low:
        return f"{low} or later"
    return f"Up to {high}" if high else "Any"


def _answer(blocked) -> str:
    return {True: "Blocked", False: "Allowed"}.get(blocked if isinstance(blocked, bool) else None, "Not known")


def _who(snap: TenantSnapshot) -> tuple[Section, Tile]:
    table = Section(
        WHO,
        ["Policy", "Applies to", "Platform", "Enrolment", "Personal devices", "OS versions"],
        intro="What Intune lets people enrol. The default policy applies to everyone no other policy is assigned "
        "to; a person in several policies' groups gets the one with the highest priority. Platforms where the "
        "default lets personal devices in are flagged.",
        empty="Microsoft gave no enrolment restrictions.",
        about=("Policy", "Applies to", "Platform"),
    )
    for p in enrolment.policies(snap):
        default = bool(p.get("default"))
        personal = enrolment.personal_allowed(p["platforms"])
        applies = EVERYONE if default else "Chosen groups"
        if not default and isinstance(p.get("priority"), int):
            applies += f" (priority {p['priority']})"
        for key, label in enrolment.PLATFORMS.items():
            rule = p["platforms"].get(key)
            if not isinstance(rule, dict):
                continue
            blocked = rule.get("blocked") is True
            table.add(
                [
                    p.get("name") or ("All users" if default else "Unnamed policy"),
                    applies,
                    label,
                    _answer(rule.get("blocked")),
                    "Blocked" if blocked else _answer(rule.get("personalBlocked")),
                    "" if blocked else _versions(rule),
                ],
                "low" if default and label in personal else None,
            )
    default = enrolment.default_policy(snap)
    if default is None:
        return table, Tile("Personal devices may enrol", "Not known", "The default policy wasn't read", None, Rows(WHO))
    allowed = enrolment.personal_allowed(default["platforms"])
    return table, Tile(
        "Personal devices may enrol",
        "Yes" if allowed else "No",
        f"By default on {plural(len(allowed), 'platform')}" if allowed else "Blocked by default",
        "warn" if allowed else "ok",
        Rows(WHO, {"Applies to": EVERYONE, "Personal devices": "Allowed"}) if allowed else Rows(WHO),
    )


def _personal(snap: TenantSnapshot) -> Section | None:
    """People's own devices that are enrolled now; None when Intune's devices weren't read."""
    status = devices.objects(snap, "intune_status")
    if not status or not status[0].get("available"):
        return None
    table = Section(
        PERSONAL,
        ["Device", "User", "Operating system", "Enrolled"],
        intro="People's own devices, enrolled in Intune now. A policy that blocks personal devices stops new ones; "
        "it doesn't remove these.",
        empty="No personal devices are enrolled.",
    )
    own = [d for d in devices.objects(snap, "managed_device") or [] if d.get("managedDeviceOwnerType") == "personal"]
    for d in sorted(own, key=lambda d: (d.get("deviceName") or "").lower()):
        table.add(
            [
                device_link(snap, d, "Unnamed device"),
                d.get("userPrincipalName") or "",
                devices.os_label(d),
                iso_day(d.get("enrolledDateTime")),
            ]
        )
    return table


def _apple(snap: TenantSnapshot, now: datetime, out: DataReport) -> Section | None:
    """Intune's links to Apple and when each runs out; None when they weren't read, with a note saying so."""
    states = enrolment.apple_status(snap)
    if states is None:
        out.notes.append(f'{APPLE} haven\'t been collected yet. Refresh "{APPLE}" on the client page.')
        return None
    if failed := [part for part, state in states.items() if state != "read"]:
        out.notes.append(
            f"Couldn't read every one of Intune's links to Apple ({', '.join(failed)}); see the {APPLE} "
            "collection's log."
        )
        if len(failed) == len(states):
            return None
    table = Section(
        APPLE,
        ["What", "Name", "Apple account", "Runs out", "Days left", "What stops", "How to renew"],
        intro="Intune manages iPhones, iPads and Macs through these. Each lasts a year and has to be renewed by hand.",
        empty="None in what could be read."
        if failed
        else "Intune isn't linked to Apple, so it manages no iPhones, iPads or Macs.",
        about=("What", "Name"),
    )
    for link in enrolment.apple_links(snap):
        end = devices.parse_ts(link.get("expires"))
        days = (end.date() - now.date()).days if end else None
        invalid = link.get("state") == "invalid"
        out.facts.setdefault("apple", []).append(
            {"kind": link["kind"], "ends": end.date() if end else None, "days": days, "invalid": invalid}
        )
        table.add(
            [
                enrolment.APPLE[link["kind"]],
                link.get("name") or "",
                link.get("account") or "",
                iso_day(link.get("expires")) or "Not known",
                "" if days is None else days if days >= 0 else "Expired",
                ("Apple says it's no longer valid. " if invalid else "") + enrolment.APPLE_ENDS[link["kind"]] + ".",
                enrolment.renew(link),
            ],
            "high"
            if invalid or (days is not None and days <= APPLE_SOON)
            else "medium"
            if days is not None and days <= APPLE_NEAR
            else None,
        )
    return table


@report(
    "autopilot",
    "Autopilot and enrolment",
    "Computers registered with Windows Autopilot and which were never set up, who may enrol a device in Intune, "
    "the personal devices enrolled now, and when Intune's Apple certificates and tokens run out.",
    ("autopilot", "devices", "apple_tokens"),
    group="devices",
    order=14,
    keywords="windows autopilot zero touch registered hardware hash serial number group tag enrollment enrolment "
    "restrictions byod personal devices platform intune never enrolled new computers stock apple push certificate "
    "apns mdm vpp volume purchase token dep ade enrolment program iphone ipad mac",
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    status = enrolment.status(snap)
    if status is None:
        out.unavailable = NOT_COLLECTED
        return
    names = {enrolment.AUTOPILOT: "Autopilot computers", enrolment.RESTRICTIONS: "Enrolment restrictions"}
    states = {part: status.get(part) for part in names}
    apple = enrolment.apple_status(snap) or {}
    out.parts = {part: str(state) for part, state in (*states.items(), *apple.items())}
    if "read" not in states.values():
        if "waiting" in states.values():
            out.unavailable = waiting_text(snap.tenant["name"], [enrolment.PERMISSION])
        else:
            out.unavailable = FAILED if "failed" in states.values() else NO_INTUNE
        return
    for part, what in names.items():
        if states[part] != "read":
            out.notes.append(f"{what} couldn't be read; see the Autopilot and enrolment collection's log.")

    if states[enrolment.AUTOPILOT] == "read":
        table, tiles = _computers(snap, now)
        out.sections.append(table)
        out.tiles += tiles
    if states[enrolment.RESTRICTIONS] == "read":
        table, tile = _who(snap)
        out.sections.append(table)
        out.tiles.append(tile)
        if unread := status.get("unread"):
            out.notes.append(
                f"Couldn't read every restriction policy: Microsoft gave {plural(unread, 'policy')} without "
                f"{verb(unread, 'its', 'their')} settings, so {verb(unread, 'it is', 'they are')} left out."
            )
    if (personal := _personal(snap)) is not None:
        out.sections.append(personal)
        out.tiles.append(Tile(PERSONAL, len(personal.rows), "Enrolled now", rows=Rows(PERSONAL)))
    if (table := _apple(snap, now, out)) is not None:
        out.sections.append(table)
        soon = sum(flag is not None for flag in table.flags)
        out.tiles.append(
            Tile(
                APPLE,
                len(table.rows),
                (f"{soon} to renew within {APPLE_NEAR} days" if soon else "None run out soon")
                if table.rows
                else "None",
                ("bad" if "high" in table.flags else "warn") if soon else None,
                Rows(APPLE),
            )
        )
    out.footnote = (
        "From Microsoft Intune. Set up and remove Autopilot computers and enrolment restrictions in the Intune admin "
        "center (Devices > Enrollment); Office Sentry only reads them."
    )
