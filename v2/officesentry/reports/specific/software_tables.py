"""Rows for the report library's reports on what software is about: each app by the kind of software it is, and who
makes it. Counts only: no row says whose device an app is on. Nothing here calls Microsoft."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime

from ... import installed_apps
from ...snapshot import TenantSnapshot
from ...values import as_text
from ..data_reports import DataReport, Section
from ..registry import source

ACCESS, NOT_KNOWN = "reports.devices", "Not known"
KINDS, MAKERS = "Software by kind", "Software by maker"
BROWSER, CHAT, CLOUD, VPN, TORRENT = "Browser", "Chat and meetings", "Cloud storage", "VPN", "File sharing"
GAMES, HACKING, PASSWORDS, ANTIVIRUS = "Games", "Hacking tools", "Password manager", "Other antivirus"
RUNTIME, DATABASE, DEVELOPER, PAID = "Old runtime", "Database", "Developer tools", "Design and other paid software"
# By whole words in the name the installer gives. Each list is of products known by that name, so a word other products
# use ("Signal", "Edge") is only here with more around it. The first kind that fits is the app's.
_KINDS: tuple[tuple[str, str], ...] = (
    (
        TORRENT,
        r"[µu]torrent|bittorrent|qbittorrent|deluge|transmission-qt|vuze|tixati|biglybt|emule|soulseek\w*"
        r"|frostwire",
    ),
    (
        HACKING,
        r"nmap|zenmap|wireshark|mimikatz|cain ?& ?abel|hashcat|john the ripper|metasploit\w*|burp suite"
        r"|advanced ip scanner|angry ip scanner|advanced port scanner|netcat|ncat|process hacker"
        r"|softperfect network scanner|kms\w*spico|kmsauto",
    ),
    (
        GAMES,
        r"steam|epic games launcher|roblox\w*|minecraft\w*|battle\.net|riot client|league of legends"
        r"|valorant|ea app|ubisoft connect|gog galaxy|fortnite|candy crush\w*|xbox",
    ),
    (
        VPN,
        r"nordvpn|expressvpn|surfshark|protonvpn|proton vpn|cyberghost|tunnelbear|windscribe|mullvad\w*"
        r"|hotspot shield|private internet access|ipvanish|openvpn\w*|wireguard|tailscale|zerotier\w*"
        r"|hamachi|globalprotect|forticlient\w*|cisco anyconnect[^,]*|cisco secure client[^,]*"
        r"|sonicwall[^,]*(?:vpn|netextender)|netextender|pulse secure",
    ),
    (
        CLOUD,
        r"dropbox|google drive|box sync|box drive|^box$|mega(?:sync)?|pcloud\w*|icloud\w*|sync\.com"
        r"|nextcloud|owncloud|amazon drive|idrive|wetransfer",
    ),
    (
        PASSWORDS,
        r"1password|lastpass|bitwarden|keepass\w*|dashlane|nordpass|roboform|enpass"
        r"|keeper(?: password manager| desktop)?|proton pass",
    ),
    (
        ANTIVIRUS,
        r"mcafee|norton|avast|avg|bitdefender|kaspersky|sophos|eset|malwarebytes|trend micro|webroot|avira"
        r"|panda dome|sentinelone|sentinel agent|crowdstrike|cylance\w*|f-secure|bullguard|huntress\w*",
    ),
    (
        BROWSER,
        r"google chrome|microsoft edge|mozilla firefox|firefox|opera|opera gx|brave|vivaldi|tor browser"
        r"|chromium|safari|duckduckgo|arc|waterfox|maxthon\w*",
    ),
    (
        CHAT,
        r"zoom(?: workplace)?|slack|whatsapp\w*|telegram\w*|discord|skype|webex|cisco webex\w*|ringcentral"
        r"|viber|wechat|gotomeeting|goto|bluejeans|signal desktop|facebook messenger|element desktop",
    ),
    (
        RUNTIME,
        r"java(?: \(tm\))? ?(?:se runtime environment )?[5-8]|java [5-8] update|adobe flash player"
        r"|microsoft silverlight|adobe shockwave\w*|adobe air|microsoft visual c\+\+ 20(?:05|08|10|12|13)"
        r"|quicktime|python 2\.\d",
    ),
    (
        DATABASE,
        r"microsoft sql server(?! management studio)(?! \d{4} native client)|mysql server|mariadb"
        r"|postgresql|mongodb|oracle database|sqlite|redis",
    ),
    (
        DEVELOPER,
        r"microsoft visual studio code|visual studio(?: community| professional| enterprise)?|git"
        r"|github desktop|node\.js|docker desktop|python|pycharm|intellij idea|android studio|eclipse"
        r"|putty|winscp|filezilla(?: client)?|notepad\+\+|postman|microsoft sql server management studio"
        r"|xcode|anaconda\w*",
    ),
    (
        PAID,
        r""
        r"adobe (?:acrobat(?! reader)|photoshop|illustrator|indesign|premiere|creative cloud|after effects|lightroom)"
        r"|autocad|autodesk|revit|sketchup|solidworks|coreldraw|sage|quickbooks|winzip|winrar"
        r"|microsoft visio|microsoft project|camtasia|snagit|foxit (?:pdf editor|phantompdf)|nitro pro"
        r"|bluebeam",
    ),
)
_COMPILED = tuple((k, re.compile(rf"(?<![\w.])(?:{words})(?![\w])", re.IGNORECASE)) for k, words in _KINDS)
_NOT_ITSELF = re.compile(  # what comes with another product: a helper, not the product
    r"webview2|update(?:r| helper| service)|plug-?in|add-?in|extension|language pack|redistributable package updater"
    r"|outlook connector",
    re.IGNORECASE,
)


def software_kind(name: str) -> str:
    """What sort of software an installed app is by its name, or "" for one that isn't on a list."""
    if _NOT_ITSELF.search(name):
        return ""
    # A name starts with the product or its maker, so a word later on is most likely about something else.
    return next((k for k, found in _COMPILED if (m := found.search(name)) and m.start() <= 12), "")


@source(
    "software-kinds",
    "Software by kind",
    "What sort of software is on managed devices, and who makes it.",
    ("detected_apps",),
    needs=(ACCESS,),
)
def software_kinds(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    apps, status = installed_apps.apps(snap), installed_apps.status(snap)
    if apps is None or status is None:
        out.unavailable = "Installed apps haven't been collected yet. Refresh Installed apps on the client page."
        return
    if status.get("state") != "read":
        out.unavailable = "Installed apps couldn't be read; see the Installed apps collection's log."
        return
    if status.get("truncated"):
        out.notes.append("There were more apps than could be read, so some may be missing.")
    table = Section(
        KINDS,
        ["App", "Kind", "Made by", "Platform", "Versions", "Newest version", "Oldest version", "Devices"],
        intro="Apps we know by name. Anything else installed is in Installed apps.",
        empty="None of the software found is on our lists.",
        optional=("Oldest version",),
        about=("App", "Platform"),
    )
    held: dict[tuple[str, str], list[dict]] = defaultdict(list)
    makers: dict[str, list[dict]] = defaultdict(list)
    for a in apps:
        held[a["name"], installed_apps.platform(a.get("platform"))].append(a)
        makers[as_text(a.get("publisher")) or NOT_KNOWN].append(a)
    for (name, platform), of in sorted(held.items(), key=lambda i: i[0][0].lower()):
        if not (sort := software_kind(name)):
            continue
        versions = sorted({as_text(a.get("version")) for a in of}, key=installed_apps.version_key)
        table.add(
            [
                name,
                sort,
                next((a["publisher"] for a in of if a.get("publisher")), ""),
                platform,
                len(versions),
                versions[-1],
                versions[0],
                sum((a.get("devices") or 0) for a in of),
            ],
            "medium" if sort in (TORRENT, HACKING) else None,
        )
    table.worst_first()
    makes = Section(
        MAKERS,
        ["Maker", "Apps", "Times installed"],
        intro="Times installed adds up every app on every device, so a computer with three "
        "of a maker's apps counts three times.",
        empty="No apps found.",
    )
    for maker, of in sorted(makers.items(), key=lambda i: i[0].lower()):
        makes.add([maker, len({a["name"] for a in of}), sum((a.get("devices") or 0) for a in of)])
    out.sections = [table, makes]
