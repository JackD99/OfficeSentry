"""Laptop protection: whether Microsoft Defender Antivirus is on, up to date and scanning on every Windows computer
Intune manages, and what it found.

A computer only counts as protected when a recent antivirus report answers every question; one with no report is "Not
known". Reads the Devices collection and Laptop health (through ``laptops``); nothing here calls Microsoft.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from .. import laptops
from ..devices import iso_day
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from .data_reports import Chart, DataReport, Rows, Section, Tile, device_link, people_index
from .registry import report
from .set_aside import NoLicence

EVERY = "Every computer"
FOUND = "Threats found"
NOT_COLLECTED = "Laptop protection hasn't been collected yet. Refresh Devices and Laptop health on the client page."
NO_INTUNE = NoLicence("Laptop protection comes from Intune, which this tenant doesn't have (or hasn't set up).")
NOT_READ = "Office Sentry couldn't read antivirus state from Intune; see the Laptop health collection's log."
OPEN = [words for words, needed in laptops.THREAT_STATES.values() if needed] + ["Not known"]
ATTENTION = [s for s in laptops.STATES if s not in (laptops.PROTECTED, laptops.SILENT)]
SEVERITIES = {"severe": "Severe", "high": "High", "moderate": "Moderate", "low": "Low"}


def _off(antivirus: dict) -> bool | None:
    """Whether antivirus or its real-time protection is off; None unless Intune answered for both."""
    on = antivirus.get("enabled"), antivirus.get("realTime")
    return True if False in on else False if on == (True, True) else None


def _scan(antivirus: dict, field: str) -> str:
    """The day of a scan. Microsoft gives the year 1 when there has been none, which isn't the same as no answer."""
    value = antivirus.get(field)
    return iso_day(value) or ("None recorded" if isinstance(value, str) and value.startswith("0001-") else "Not known")


def _answer(value, yes: str = "Yes", no: str = "No") -> str:
    return {True: yes, False: no}.get(value if isinstance(value, bool) else None, "Not known")


def _threats(snap: TenantSnapshot, rows: list[dict], names: dict[str, dict]) -> Section:
    table = Section(
        FOUND,
        [
            "Computer",
            "User",
            "Threat",
            "Kind",
            "Severity",
            "What happened",
            "First found",
            "Last change",
            "Times found",
        ],
        intro="What Microsoft Defender Antivirus found on these computers, the ones that still need someone first.",
        empty="Microsoft Defender Antivirus hasn't reported any threats.",
        optional=("Severity", "Times found"),
        optional_across=("Kind",),
        drifts=("Times found",),
        filter_columns=("What happened",),
        about=("Computer", "Threat"),
    )

    def key(r: dict):
        return not laptops.happened(r)[1], _reversed(iso_day(r.get("changed")))

    for r in sorted(rows, key=key):
        words, needed = laptops.happened(r)
        d = names.get(_id(r.get("deviceId")), {})
        name, threat, severity = r.get("name"), r.get("threat"), r.get("severity")
        times = laptops.number(r.get("times"))
        table.add(
            [
                device_link(snap, d, name if isinstance(name, str) and name else "Unnamed computer"),
                d.get("userPrincipalName") or "",
                threat if isinstance(threat, str) and threat else "Not named",
                laptops.category(r.get("category")),
                SEVERITIES.get(severity if isinstance(severity, str) else "", "Not known"),
                words,
                iso_day(r.get("first")),
                iso_day(r.get("changed")),
                "Not known" if times is None else times,
            ],
            "critical" if needed else None,
        )
    return table


def _reversed(day: str) -> int:
    """Sorts the newest day first."""
    return -int(day.replace("-", "") or 0)


def person_of(device: dict, people: dict[str, str]) -> str | None:
    """The id of the account a device in Intune belongs to."""
    return device.get("userId") or people.get((device.get("userPrincipalName") or "").lower())


def _id(value) -> str:
    return value.lower() if isinstance(value, str) else ""


@report(
    "laptop-protection",
    "Laptop protection",
    "Whether antivirus is on, up to date and scanning on every Windows computer, and the threats it found.",
    ("devices", "device_health"),
    group="devices",
    order=11,
    keywords="antivirus anti-virus microsoft defender malware virus ransomware threats real-time protection signatures "
    "definitions out of date scan tamper protection endpoint insurance av computers pcs",
    uses=("insurance",),
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    available, status = laptops.intune(snap), laptops.status(snap)
    if available is False:
        out.unavailable = NO_INTUNE
        return
    if available is None or status is None:
        out.unavailable = NOT_COLLECTED
        return
    antivirus_read = status.get(laptops.ANTIVIRUS) == laptops.READ
    threats_state = status.get(laptops.THREATS)
    threats_read = threats_state in (laptops.READ, laptops.PARTIAL)
    unread = (laptops.number(status.get("threatsUnread")) or 0) if threats_state == laptops.PARTIAL else 0
    out.parts = {part: str(status.get(part)) for part in (laptops.ANTIVIRUS, laptops.THREATS)}
    if not antivirus_read and not threats_read:
        states = {status.get(laptops.ANTIVIRUS), status.get(laptops.THREATS)}
        out.unavailable = NO_INTUNE if states == {laptops.UNLICENSED} else NOT_READ
        return

    computers = [d for d in laptops.managed(snap) if laptops.is_pc(d)]
    pcs = [d for d in computers if laptops.has_antivirus(d)]
    reports = {_id(r.get("_id")): r for r in snap.objects(laptops.COLLECTOR, "antivirus_state") or []}
    names = {_id(d.get("_id")): d for d in pcs}
    # Only threats on a computer Intune still manages: a computer that has gone has nothing left to clean.
    threats = [r for r in snap.objects(laptops.COLLECTOR, "device_threat") or [] if _id(r.get("deviceId")) in names]
    dirty = {_id(r.get("deviceId")) for r in threats if laptops.happened(r)[1]}

    table = Section(
        EVERY,
        [
            "Computer",
            "User",
            "Protection",
            "Why",
            "Antivirus on",
            "Up to date",
            "Last quick scan",
            "Last full scan",
            "Full scan overdue",
            "Last reported",
            "Real-time protection",
            "Tamper protection",
            "Owner",
        ],
        intro="Every Windows laptop and desktop that Intune manages. Protected means antivirus and real-time "
        f"protection are on, up to date and scanning, in a report from the last {laptops.REPORT_DAYS} days. Microsoft "
        "recommends quick scans, and says most computers never need a full one, so a full scan that's overdue is shown "
        "but isn't counted as a problem.",
        empty="Intune manages no Windows computers here.",
        optional=(
            "Last full scan",
            "Full scan overdue",
            "Last reported",
            "Real-time protection",
            "Tamper protection",
            "Owner",
        ),
        filter_columns=("Protection", "Why", "Full scan overdue"),
        chart=Chart("Protection"),
    )
    rows, read, people = [], snap.read_at(laptops.COLLECTOR, now), people_index(snap)
    for d in pcs:
        key = _id(d.get("_id"))
        a = reports.get(key, {})
        state, problems = laptops.protection(d, a, key in dirty, read)
        overdue = a.get("signaturesOverdue")
        name = device_link(snap, d, "Unnamed computer")
        rows.append(
            (
                (laptops.STATES.index(state), name.lower()),
                [
                    name,
                    d.get("userPrincipalName") or "",
                    state,
                    problems,
                    _answer(a.get("enabled")),
                    _answer(not overdue if isinstance(overdue, bool) else None),
                    _scan(a, "lastQuickScan"),
                    _scan(a, "lastFullScan"),
                    _answer(a.get("fullScanOverdue")),
                    iso_day(a.get("lastReported")) or "Not known",
                    _answer(a.get("realTime"), "On", "Off"),
                    _answer(a.get("tamper"), "On", "Off"),
                    (d.get("managedDeviceOwnerType") or "").capitalize(),
                ],
                laptops.FLAGS[state],
                d["_id"],
                person_of(d, people),
            )
        )
        out.facts[d["_id"]] = {"state": state, "off": _off(a)}
    for _, row, flag, key, person in sorted(rows, key=lambda r: r[0]):
        table.add(row, flag, key=key, person=person)

    counts = Counter(row[2] for _, row, *_ in rows)
    good, silent, open_threats = (
        counts[laptops.PROTECTED],
        counts[laptops.SILENT],
        len([r for r in threats if laptops.happened(r)[1]]),
    )
    wrong = len(rows) - good - silent
    out.sections = [table]
    if antivirus_read:
        out.tiles = [
            Tile(
                laptops.PROTECTED,
                good,
                f"Of {plural(len(rows), 'Windows computer')}" if rows else "No Windows computers",
                ("ok" if good == len(rows) else "warn") if rows else None,
                Rows(EVERY, {"Protection": laptops.PROTECTED}),
            ),
            Tile(
                "Computers needing attention",
                wrong,
                "Off, out of date, not scanning or with a threat" if wrong else "None that Intune has a report for",
                "bad" if wrong else None,
                Rows(EVERY, {"Protection": ATTENTION}),
            ),
        ]
        if silent:
            out.tiles.append(
                Tile(
                    laptops.SILENT,
                    silent,
                    "No recent or complete antivirus report",
                    "warn",
                    Rows(EVERY, {"Protection": laptops.SILENT}),
                )
            )
    else:
        out.sections = []
        out.notes.append(
            "Whether antivirus is on isn't known: Office Sentry couldn't read it. See the Laptop health "
            "collection's log."
        )
    if threats_read:
        out.sections.append(_threats(snap, threats, names))
        # Nothing found means nothing when no computer reports.
        heard = bool(open_threats) or (not unread and (bool(threats) or len(rows) > silent))
        foot = f"{plural(len(threats), 'threat')} found in all" if heard else "No computer has reported"
        if unread:
            foot = f"Couldn't be read for {plural(unread, 'computer')}" + (", so there may be more" if heard else "")
        out.tiles.append(
            Tile(
                "Threats to deal with",
                open_threats if heard else laptops.SILENT,
                foot,
                "bad" if open_threats else "warn" if unread else None,
                Rows(FOUND, {"What happened": OPEN}),
            )
        )
        if unread:
            out.notes.append(
                f"What Defender found couldn't be read for {plural(unread, 'computer')} last time, so there may be "
                "threats that aren't listed here."
            )
            if not threats:
                out.sections[-1].empty = "None on the computers that could be read."
    elif threats_state == laptops.NOT_OFFERED:
        out.tiles.append(Tile("Threats to deal with", laptops.SILENT, "Microsoft doesn't give these to apps", "warn"))
        out.notes.append(
            "The threats Defender found aren't known here: Microsoft doesn't give them to apps like Office "
            "Sentry. See them in the Intune admin center (Endpoint security > Antivirus)."
        )
    else:
        out.tiles.append(Tile("Threats to deal with", laptops.SILENT, "What Defender found couldn't be read", "warn"))
        out.notes.append(
            "The threats Defender found aren't known: Office Sentry couldn't read them. See the Laptop health "
            "collection's log."
        )
    out.notes += _notes(status, counts, len(computers) - len(pcs))
    out.footnote = (
        "From Microsoft Intune, which reports Microsoft Defender Antivirus on Windows only. It names the threat, not "
        "the file it was in; open the computer in the Intune admin center for more. Office Sentry only reads this."
    )


def _notes(status: dict, counts: Counter, macs: int) -> list[str]:
    notes = []
    if off := counts[laptops.OFF]:
        notes.append(
            f"Microsoft Defender is off on {plural(off, 'computer')}. Another antivirus product may be protecting "
            f"{verb(off, 'it', 'them')} instead: Intune doesn't say, so check there before raising the alarm."
        )
    unread = laptops.number(status.get("unread"))
    if unread:
        notes.append(f"Antivirus state couldn't be read for {plural(unread, 'computer')} last time.")
    if macs:
        are = verb(macs, "isn't", "aren't")
        notes.append(f"{plural(macs, 'Mac')} {are} covered here: Intune reports antivirus for Windows only.")
    return notes
