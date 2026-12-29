"""Laptop replacement plan: which laptops are due to be replaced, when, and what to budget.

A laptop is due when it reaches the age the MSP replaces at (Settings, Licence prices), or now if its processor can't
run Windows 11. Microsoft doesn't give a purchase or warranty date, so age counts from the day it was enrolled in
Intune, and the report says so. Reads the Devices collection and Laptop health (through ``laptops``); nothing here
calls Microsoft.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from .. import devices, laptops
from ..licences import currency as currency_of
from ..snapshot import TenantSnapshot
from ..text import plural
from .data_reports import Chart, DataReport, Rows, Section, Tile, device_link, people_index
from .identity_reports import Money
from .laptop_protection import person_of
from .registry import report
from .set_aside import NoLicence

BUDGET = "Budget"
PLAN = "Every laptop"
NOT_COLLECTED = "Devices haven't been collected yet. Refresh Devices and Laptop health on the client page."
NO_INTUNE = NoLicence(
    "The laptop replacement plan comes from Intune, which this tenant doesn't have (or hasn't set up)."
)
AGE = (
    "Microsoft doesn't give a purchase or warranty date, so age counts from the day a laptop was enrolled in Intune. "
    "One bought before that, or wiped and enrolled again, is older than it looks."
)
FLAGS = {laptops.NOW: "high", laptops.SOON: "medium", laptops.UNSEEN: "low", laptops.NO_AGE: "low"}


def _gigabytes(size: int) -> str:
    return f"{size / 10**9:,.0f} GB"


def _model(device: dict) -> str:
    """The make and model, and whether the name leaves room for doubt that it's a laptop."""
    name = " ".join(v for v in (device.get("manufacturer"), device.get("model")) if v) or "Not known"
    return f"{name} (may be a desktop)" if laptops.kind(device) == laptops.UNKNOWN_KIND else name


def _start(seconds: int | None) -> str:
    if seconds is None:
        return "Not known"
    return f"{seconds // 60} min {seconds % 60:02d} s" if seconds >= 60 else f"{seconds} s"


def _order(years: int) -> list[str]:
    """Every answer to when, soonest first, then the ones nobody can plan for yet."""
    return [
        laptops.NOW,
        laptops.SOON,
        *(laptops.later(n) for n in range(1, years)),
        laptops.NO_AGE,
        laptops.UNSEEN,
    ]


def _table(snap: TenantSnapshot, found: list[laptops.Laptop], order: list[str]) -> Section:
    table = Section(
        PLAN,
        [
            "Laptop",
            "User",
            "Model",
            "Replace",
            "Why",
            "Problems",
            "Enrolled",
            "Windows 11",
            "Start-up",
            "Blue screens, 30 days",
            "Free storage",
            "Serial number",
        ],
        intro=f"{AGE} Problems are worth a look before you spend money: some can be fixed.",
        empty="Intune manages no company laptops here.",
        optional=("Start-up", "Blue screens, 30 days", "Free storage", "Serial number"),
        drifts=("Start-up", "Blue screens, 30 days", "Free storage"),
        filter_columns=("Replace", "Problems", "Windows 11"),
        chart=Chart("Replace", title="When laptops are due", ranked=False),
    )

    def key(p: laptops.Laptop):
        return order.index(p.when), not p.problems, (p.device.get("deviceName") or "").lower()

    for p in sorted(found, key=key):
        d = p.device
        space = laptops.storage(d)
        crashes = laptops.crashes(p.performance)
        table.add(
            [
                device_link(snap, d, "Unnamed laptop"),
                d.get("userPrincipalName") or "",
                _model(d),
                p.when,
                p.why,
                p.problems,
                day.isoformat() if (day := devices.parse_day(d.get("enrolledDateTime"))) else "Not known",
                p.windows_11,
                _start(p.start_seconds),
                "Not known" if crashes is None else crashes,
                f"{_gigabytes(space[0])} of {_gigabytes(space[1])}" if space else "Not known",
                d.get("serialNumber") or "Not known",
            ],
            FLAGS.get(p.when) or ("low" if p.problems else None),
            key=d["_id"],
        )
    return table


def _budget(counts: Counter, order: list[str], price: float | None, currency: str) -> Section:
    table = Section(
        BUDGET,
        ["Replace", "Laptops", *(["Cost"] if price else [])],
        intro=f"At {Money(price, currency)} a laptop." if price else "",
        empty="Intune manages no company laptops here.",
        review=False,
        about=(),
    )
    for when in order:
        n = counts[when]
        if not n and when not in (laptops.NOW, laptops.SOON):
            continue
        row = [when, n]
        if price:
            row.append("Not planned" if when in (laptops.NO_AGE, laptops.UNSEEN) else Money(n * price, currency))
        table.add(row)
    return table


def _notes(snap: TenantSnapshot, left_out: Counter, unnamed: int) -> list[str]:
    """What the plan doesn't know or leaves out."""
    notes = []
    status = laptops.status(snap)
    parts = {
        laptops.READINESS: "whether each laptop can run Windows 11",
        laptops.PERFORMANCE: "how long each takes to start and how often it crashes",
    }
    if status is None:
        notes.append(
            "Laptop health hasn't been collected yet, so this plan goes by age alone. Refresh Laptop health on the "
            "client page."
        )
    else:
        for state, why in (
            (
                laptops.EMPTY,
                "Endpoint analytics has no data for this client, so {} isn't known. Turn it on in the "
                "Intune admin center (Reports > Endpoint analytics); laptops then take a day or more to report.",
            ),
            (laptops.UNLICENSED, "This client's licences don't include Endpoint analytics, so {} isn't known."),
            (
                laptops.NOT_OFFERED,
                "Microsoft doesn't give this client's Endpoint analytics answers to apps like Office Sentry, so {} "
                "isn't known here. The Intune admin center may show it (Reports > Endpoint analytics).",
            ),
            (
                laptops.FAILED,
                "Endpoint analytics couldn't be read, so {} isn't known; see the Laptop health collection's log.",
            ),
        ):
            missing = [what for part, what in parts.items() if (status.get(part) or laptops.FAILED) == state]
            if missing:
                notes.append(why.format(" and ".join(missing)))
    names = {"desktop": "desktop", "personal": "personal computer", "virtual": "virtual computer"}
    if left_out:
        listed = [plural(left_out[k], names[k]) for k in names if left_out[k]]
        text = listed[0] if len(listed) == 1 else f"{', '.join(listed[:-1])} and {listed[-1]}"
        notes.append(f"Not in this plan: {text}.")
    if unnamed:
        one = unnamed == 1
        notes.append(
            f"{plural(unnamed, 'computer')} {'is' if one else 'are'} counted as {'a laptop' if one else 'laptops'} "
            f"though {'its model name' if one else 'their model names'} can't confirm it. "
            f"{'It says' if one else 'They say'} “may be a desktop” under Model."
        )
    return notes


@report(
    "laptop-replacement",
    "Laptop replacement plan",
    "Which laptops are due to be replaced, when and why, and what to budget for them.",
    ("devices", "device_health"),
    group="devices",
    order=16,
    keywords="hardware refresh lifecycle age old budget cost new computers windows 10 11 upgrade upgrading "
    "replacing readiness endpoint analytics slow boot blue screen crash storage serial number warranty device pcs",
    uses=("quarterly",),
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    available = laptops.intune(snap)
    if not available:
        out.unavailable = NOT_COLLECTED if available is None else NO_INTUNE
        return
    status = laptops.status(snap)
    out.parts = {
        part: str((status or {}).get(part) or "never collected") for part in (laptops.READINESS, laptops.PERFORMANCE)
    }
    computers = [d for d in laptops.managed(snap) if laptops.is_pc(d)]
    left_out: Counter = Counter()
    planned = []
    for d in computers:
        if laptops.virtual(d):
            left_out["virtual"] += 1
        elif d.get("managedDeviceOwnerType") == "personal":
            left_out["personal"] += 1
        elif laptops.kind(d) == laptops.DESKTOP:
            left_out["desktop"] += 1
        else:
            planned.append(d)
    readiness = laptops.by_device(snap.objects(laptops.COLLECTOR, "windows_readiness"), computers)
    performance = laptops.by_device(snap.objects(laptops.COLLECTOR, "device_performance"), computers)
    years = laptops.replace_years(snap.conn, snap.tenant["id"])
    read = snap.read_at("devices", now)
    found = [
        laptops.assess(d, readiness.get(key), performance.get(key), years, read, now)
        for d in planned
        for key in [(d.get("_id") or "").lower()]
    ]
    order = _order(years)
    counts = Counter(p.when for p in found)
    price, currency = laptops.price(snap.conn, snap.tenant["id"]), currency_of(snap.conn)
    out.sections = [_budget(counts, order, price, currency), _table(snap, found, order)]
    people = people_index(snap)
    out.facts = {
        p.device["_id"]: {
            "when": p.when,
            "problems": p.problems,
            "too_old": p.when == laptops.NOW and p.windows_11 == laptops.CANNOT and p.why.startswith("Can't run"),
            "model": (p.device.get("model") or "").strip(),
            "person": person_of(p.device, people),
        }
        for p in found
    }

    due, soon = counts[laptops.NOW], counts[laptops.SOON]
    unknown = counts[laptops.NO_AGE] + counts[laptops.UNSEEN]
    out.tiles = [
        Tile(
            "Replace now",
            due,
            f"Of {plural(len(found), 'laptop')}: {years} or more years old, or can't run Windows 11"
            if found
            else "No company laptops",
            "bad" if due else None,
            Rows(PLAN, {"Replace": laptops.NOW}),
            needs=(laptops.COLLECTOR,),
        ),
        Tile(
            laptops.SOON,
            soon,
            f"Reaching {years} years old",
            "warn" if soon else None,
            Rows(PLAN, {"Replace": laptops.SOON}),
        ),
    ]
    if price and found:
        out.tiles.append(
            Tile(
                "Budget, next 12 months",
                Money((due + soon) * price, currency),
                f"{plural(due + soon, 'laptop')} at {Money(price, currency)} each",
                None,
                Rows(PLAN, {"Replace": [laptops.NOW, laptops.SOON]}),
            )
        )
    if unknown:
        out.tiles.append(
            Tile(
                "Can't be planned yet",
                unknown,
                "Age not known, or not seen lately",
                "warn",
                Rows(PLAN, {"Replace": [laptops.NO_AGE, laptops.UNSEEN]}),
            )
        )
    out.notes = _notes(snap, left_out, sum(laptops.kind(d) == laptops.UNKNOWN_KIND for d in planned))
    if not price and found:
        out.notes.append("There's no cost here because no price per laptop is set. Add one on the Licence prices page.")
    out.footnote = (
        f"From Microsoft Intune and Endpoint analytics. {AGE} Problems: {laptops.CRASHES} or more blue screens in 30 "
        f"days, {laptops.SLOW_START // 60} minutes or more to start up and sign in, less than a tenth of the storage "
        "free, a hard disk instead of an SSD, a Windows version without security updates, or a failed Windows 11 check "
        "that may be fixable."
    )
