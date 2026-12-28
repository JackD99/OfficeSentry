"""Rows for the report library's reports on which apps are on which company computer, what each is missing, and its
memory and Windows edition.

Company-owned computers only, for our own team only, and unless it's switched off for the client (``extra_data``). Every
table starts from an app or a computer, and none with apps in it says whose computer it is, so no list or search answers
with what one person has installed. Nothing here calls Microsoft.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import datetime

from ... import ai_tools, extra_data, installed_apps
from ... import computer_apps as ca
from ...snapshot import TenantSnapshot
from ...text import plural, verb
from ...values import as_count, as_text
from ..data_reports import DataReport, Section, device_link
from ..laptop_protection import person_of
from ..registry import source
from .devices_tables import ACCESS, NOT_KNOWN, Reading, _name
from .software_tables import (
    ANTIVIRUS,
    BROWSER,
    CHAT,
    CLOUD,
    GAMES,
    HACKING,
    PASSWORDS,
    RUNTIME,
    TORRENT,
    VPN,
    software_kind,
)

APPS, VERSIONS, COMPUTERS = "Apps and the computers that have them", "Versions on each computer", "Each computer"
CHECK, SHORT, HARDWARE = "Software to check", "What each computer is missing", "Memory and Windows edition"
REMOTE, AI = "Remote access", "AI tool"
WORTH_A_LOOK = (REMOTE, HACKING, TORRENT, AI, GAMES, VPN, CLOUD, PASSWORDS, ANTIVIRUS, RUNTIME, BROWSER, CHAT)
SEVERE = (REMOTE, HACKING, TORRENT)

HOME, PRO, ENTERPRISE, EDUCATION = "Home", "Pro", "Enterprise", "Education"
# Windows' own number for its edition (GetProductInfo).
EDITIONS = {
    **dict.fromkeys((98, 99, 100, 101), HOME),
    **dict.fromkeys((48, 49), PRO),
    **dict.fromkeys((161, 162), "Pro for Workstations"),
    164: "Pro Education",
    **dict.fromkeys((4, 27, 125, 175), ENTERPRISE),
    **dict.fromkeys((121, 122), EDUCATION),
    188: "IoT Enterprise",
    203: "SE",
}

USUAL, FEWEST = 0.8, 5  # an app on this share of the computers read is usual there, when there are this many to go by
_PACKAGE = re.compile(r"[\w-]+(?:\.[\w-]+)+")  # what comes with Windows: "Microsoft.WindowsCalculator"
_PART = re.compile(
    r"webview2|redistributable|runtime|\.net\b|update health|update(?:r| helper| service)|language pack|driver"
    r"|click-to-run",
    re.IGNORECASE,
)


def kind_of(app: ca.App) -> str:
    """What sort of software an app is, or "" for one that isn't on a list."""
    if installed_apps.remote_tool(app.name):
        return REMOTE
    if ai_tools.on_device(app.name, app.publisher):
        return AI
    return software_kind(app.name)


def edition(row: dict, windows: bool) -> str:
    """The edition of Windows on a computer, "" on a Mac."""
    if not windows:
        return ""
    if named := EDITIONS.get(as_count(row.get("sku"))):
        return named
    said = as_text(row.get("edition"))
    return HOME if re.search(r"\b(home|core)\b", said, re.IGNORECASE) else said or NOT_KNOWN


class Read:
    """What was read of the client's company computers, with each app's name and kind worked out once."""

    def __init__(self, snap: TenantSnapshot, now: datetime):
        self.devices = Reading(snap, now)
        self.snap = snap
        self.of = {d["_id"]: d for d in self.devices.managed if ca.eligible(d)}
        self.rows = {i: row for i, row in ca.computers(snap).items() if i in self.of}
        self.apps = ca.names(snap)
        self.kinds = {n: kind_of(a) for n, a in self.apps.items()}
        self.plain = {n: ca.plain_name(a.name) for n, a in self.apps.items()}
        self.platforms = {n: installed_apps.platform(a.platform) for n, a in self.apps.items()}
        self.having: dict[int, list[str]] = defaultdict(list)  # the computers with each app version
        self.order = sorted(self.of, key=lambda i: (_name(self.of[i]).lower(), i))
        self.place = {ident: n for n, ident in enumerate(self.order)}
        for ident in self.order:
            for n in self.rows.get(ident, {}).get("apps", ()):
                if n in self.apps:
                    self.having[n].append(ident)
        self.together: dict[tuple[str, str], list[int]] = defaultdict(list)  # the versions of each app
        for n in self.having:
            self.together[self.plain[n], self.platforms[n]].append(n)

    def name(self, ident: str) -> str:
        return device_link(self.snap, self.of[ident], "Unnamed computer")

    def names(self, idents) -> list[str]:
        """Computers by name, in the order they're always in. Two can share one."""
        return [_name(self.of[i]) or "Unnamed computer" for i in sorted(idents, key=self.place.__getitem__)]

    def with_any(self, numbers: list[int]) -> set[str]:
        return {i for n in numbers for i in self.having[n]}

    def versions(self, numbers: list[int]) -> list[str]:
        return sorted({v for n in numbers if (v := self.apps[n].version)}, key=installed_apps.version_key)

    def read_on(self, ident: str) -> str:
        return as_text(self.rows[ident].get("read"))[:10] if ident in self.rows else ""


def _apps(r: Read) -> Section:
    table = Section(
        APPS,
        ["App", "Kind", "Made by", "Runs on", "Computers", "Share", "On", "Versions", "Newest version"],
        intro="Every app found on a company computer, and which computers have it.",
        empty="No apps were found on the computers read so far.",
        optional=("Made by", "Newest version"),
        about=("App", "Runs on"),
        drifts=("Computers", "Share"),
    )
    size = Counter(as_text(r.of[i].get("operatingSystem")).lower().startswith("windows") for i in r.rows)
    for (name, platform), numbers in sorted(r.together.items(), key=lambda t: (t[0][0].lower(), t[0][1])):
        on, versions = r.with_any(numbers), r.versions(numbers)
        of = size[platform != "macOS"]
        kind = next((k for n in numbers if (k := r.kinds[n])), "")
        table.add(
            [
                name,
                kind,
                next((p for n in numbers if (p := r.apps[n].publisher)), ""),
                platform,
                len(on),
                f"{min(100, round(100 * len(on) / of))}%" if of else "",
                r.names(on),
                len(versions),
                versions[-1] if versions else "",
            ],
            "medium" if kind in SEVERE else None,
            key=f"{name}|{platform}",
        )
    return table


def _versions(r: Read) -> Section:
    table = Section(
        VERSIONS,
        ["App", "Version", "Newest here", "Behind", "Computers", "On", "Runs on"],
        intro="Each version of each app, beside the newest version found on another of this client's computers. "
        "There may be a newer one still that nobody here has.",
        empty="No apps were found on the computers read so far.",
        optional=("Runs on",),
        about=("App", "Version", "Runs on"),
        drifts=("Computers",),
    )
    for (name, platform), numbers in sorted(r.together.items(), key=lambda t: (t[0][0].lower(), t[0][1])):
        versions = r.versions(numbers)
        for version in reversed(versions):
            on = r.with_any([n for n in numbers if r.apps[n].version == version])
            behind = "No" if version == versions[-1] else "Yes"
            table.add([name, version, versions[-1], behind, len(on), r.names(on), platform], key=f"{name}|{version}")
    return table


def _computers(r: Read) -> Section:
    table = Section(
        COMPUTERS,
        ["Computer", "System", "Apps", "What's on it", "Read"],
        intro="Every company computer, and the apps on it when it was last read.",
        empty="Intune has no computers marked as the company's.",
        about=("Computer",),
        drifts=("Apps", "Read"),
    )
    for ident in r.order:
        read = ident in r.rows
        found = sorted({r.plain[n] for n in r.rows[ident]["apps"] if n in r.apps}, key=str.lower) if read else []
        table.add(
            [
                r.name(ident),
                as_text(r.of[ident].get("operatingSystem")),
                len(found) if read else "Not read yet",
                found if read else "Not read yet",
                r.read_on(ident),
            ],
            key=ident,
        )
    return table


def _to_check(r: Read) -> Section:
    table = Section(
        CHECK,
        ["Computer", "App", "Kind", "Version", "Made by", "Read"],
        intro="Apps we know by name, on each computer that has one. Anything we don't know isn't here.",
        empty="None of the software on our lists is on the computers read so far.",
        optional=("Made by",),
        about=("Computer", "App"),
        drifts=("Read",),
    )
    for ident in r.order:
        found: dict[tuple[str, str], list[int]] = defaultdict(list)
        for n in r.rows.get(ident, {}).get("apps", ()):
            if r.kinds.get(n) in WORTH_A_LOOK:
                found[r.kinds[n], r.plain[n]].append(n)
        for (kind, name), numbers in sorted(found.items()):
            maker = next((p for n in numbers if (p := r.apps[n].publisher)), "")
            table.add(
                [r.name(ident), name, kind, r.versions(numbers), maker, r.read_on(ident)],
                "medium" if kind in SEVERE else None,
                key=f"{ident}|{name}",
            )
    table.worst_first()
    return table


def usual(r: Read) -> dict[str, list[tuple[str, set[str]]]]:
    """The apps most computers have, by what they run on, each with the computers that have it."""
    out: dict[str, list[tuple[str, set[str]]]] = {}
    for platform in ("Windows", "macOS"):
        read = {i for i in r.rows if _system(r.of[i]) == platform}
        if len(read) < FEWEST:
            continue
        out[platform] = [
            (name, on)
            for (name, runs_on), numbers in sorted(r.together.items(), key=lambda t: t[0][0].lower())
            if runs_on == platform
            and not _PACKAGE.fullmatch(name)
            and not _PART.search(name)
            and len(on := r.with_any(numbers)) >= math.ceil(USUAL * len(read))
        ]
    return out


def _system(device: dict) -> str:
    return "Windows" if as_text(device.get("operatingSystem")).lower().startswith("windows") else "macOS"


def _short(r: Read) -> Section:
    table = Section(
        SHORT,
        ["Computer", "Missing", "What's missing", "Usual apps", "Read"],
        intro=f"Beside the apps that at least {round(USUAL * 100)}% of this client's computers have. What comes with "
        "Windows isn't counted.",
        empty=f"Not known: what's usual shows once {FEWEST} computers of one kind have been read, and most of them "
        "have an app in common.",
        about=("Computer",),
        drifts=("Read",),
    )
    wanted = usual(r)
    for ident in r.order:
        expected = wanted.get(_system(r.of[ident]))
        if not expected:
            continue
        read = ident in r.rows
        missing = [name for name, on in expected if ident not in on]
        table.add(
            [
                r.name(ident),
                len(missing) if read else "Not read yet",
                missing if read else "Not read yet",
                len(expected),
                r.read_on(ident),
            ],
            key=ident,
        )
    return table


def _hardware(r: Read) -> Section:
    table = Section(
        HARDWARE,
        ["Computer", "User", "Memory (GB)", "Windows edition", "Make", "Model", "Read"],
        intro="Company computers that have been read, with the memory and edition Intune has for each.",
        empty="No company computer has been read yet.",
        about=("Computer",),
        drifts=("Read",),
    )
    for ident in r.order:
        device, row = r.of[ident], r.rows.get(ident)
        memory = as_count(row.get("memory")) if row else 0
        runs = edition(row, _system(device) == "Windows") if row else "Not read yet"
        table.add(
            [
                r.name(ident),
                device.get("userPrincipalName") or "",
                round(memory / 2**30) if memory else NOT_KNOWN if row else "Not read yet",
                runs,
                as_text(device.get("manufacturer")),
                as_text(device.get("model")),
                r.read_on(ident),
            ],
            "medium" if runs == HOME else None,
            key=ident,
            person=person_of(device, r.devices.people),
        )
    return table


@source(
    "computer-apps",
    "Apps on company computers",
    "Which apps are on each company computer, which it's missing, and its memory and Windows edition.",
    (ca.COLLECTOR, "devices"),
    needs=(ACCESS,),
    staff_only=True,  # what's on one person's computer
    across=False,
    dated=False,  # only the latest reading is kept
    kept=False,
)
def computer_apps(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why := extra_data.why_not(snap, ca.EXTRA, ca.COLLECTOR):
        out.unavailable = why
        return
    status = ca.status(snap)
    if status is None:
        out.unavailable = "Apps on company computers haven't been collected yet. They come with the next collection."
        return
    if status.state == ca.UNAVAILABLE:
        out.unavailable = "This client doesn't have Intune, which is where the apps on each computer come from."
        return
    r = Read(snap, now)
    if not r.rows and status.state == ca.FAILED:
        out.unavailable = "The apps on each computer couldn't be read; see the collection's log on the client page."
        return
    left = len(r.of) - len(r.rows)
    if left:
        nights, havent = math.ceil(left / ca.nightly(len(r.of))), verb(left, "hasn't", "haven't")
        out.notes.append(
            f"Apps have been read on {len(r.rows)} of {plural(len(r.of), 'company computer')}. The other {left} "
            f"{havent} been read yet, and should be within {plural(nights, 'night')}."
        )
    if status.state == ca.FAILED:
        out.notes.append("The last reading didn't finish, so some computers show an earlier one.")
    out.notes.append(
        "Company computers only. Phones, personal devices and devices whose owner Intune doesn't know are never named."
    )
    out.sections = [_apps(r), _versions(r), _computers(r), _to_check(r), _short(r), _hardware(r)]
