"""Software weakness helpers shared by the collection (``collectors/software_weaknesses.py``) and its report: the parts
it reads and how each one went, and what Defender's words mean.
"""

from __future__ import annotations

import re
from datetime import date

from . import devices
from .values import as_text, positive

COLLECTOR = "software_weaknesses"
# The parts the collection reads, each on its own and with a permission of its own.
DEVICES, SOFTWARE, WEAKNESSES, ADVICE = "devices", "software", "weaknesses", "advice"
# How reading one went. "empty": Microsoft answered with nothing where there should have been something.
READ, WAITING, UNLICENSED, EMPTY, FAILED = "read", "waiting", "unlicensed", "empty", "failed"

# Defender's levels for an attack that has been published, the least worrying first. "NoExploit" is left out.
ATTACKS = ("ExploitIsPublic", "ExploitIsVerified", "ExploitIsInKit")

# How risky Defender says a device is, by the alerts open on it, and how exposed, by what's left to fix on it.
RISKS = ("None", "Informational", "Low", "Medium", "High")
EXPOSURES = ("None", "Low", "Medium", "High")

SILENT_DAYS = 30  # a device not heard from for this long: what's known about it may be out of date


def worse(one: str, other: str) -> str:
    """The more worrying of two attack levels; "" is none."""
    levels = ("", *ATTACKS)
    return max(one, other, key=levels.index)


# Defender capitalises the first letter of its own codes ("Openssl"). These are written another way.
WORDS = (
    "7-Zip AMD AnyDesk ASP.NET ASUS AutoCAD AutoHotkey AWS CLI CMake CorelDRAW CPU-Z curl DC DisplayLink "
    "FFmpeg FileZilla FortiClient FreeBSD GeForce GIMP GitHub GitLab GlobalProtect GnuPG GnuTLS HashiCorp HP HTTP IBM "
    "iCloud ImageMagick IntelliJ iOS IrfanView iTunes JDK JetBrains JRE JSON KeePass LibreOffice libcurl macOS "
    "MariaDB MongoDB MySQL .NET NVIDIA OBS ODBC OLE OneDrive OneNote OpenJDK OpenOffice OpenSSH OpenSSL OpenVPN PDF "
    "PDFCreator pgAdmin PHP PostgreSQL PowerPoint PowerShell PowerToys PuTTY PyCharm qBittorrent QuickTime RealVNC "
    "RingCentral SAP SDK SharePoint SonicWall SQL SQLite SSMS SumatraPDF TeamViewer TightVNC TortoiseGit TortoiseSVN "
    "UltraVNC VideoLAN VirtualBox VLC VMware VNC VPN WebView2 WinRAR WinSCP WinZip WSL XML XnView"
).split()
PROPER = {w.lower(): w for w in WORDS} | {"nodejs": "Node.js", "dotnet": ".NET"}
_PROPER = re.compile(rf"(?<![\w.])({'|'.join(sorted(map(re.escape, PROPER), key=len, reverse=True))})(?!\w)", re.I)


def proper(text: str) -> str:
    """Microsoft's words with product names as their makers write them: "Update Openssl" is "Update OpenSSL"."""
    return _PROPER.sub(lambda m: PROPER[m[1].lower()], text)


CVE = re.compile(r"CVE-\d{4}-\d{4,}", re.I)


def update_name(text: str) -> str:
    """The update Microsoft names for a weakness, or "" when it only gives the weakness's own number."""
    return "" if CVE.fullmatch(text.strip()) else text


def _says_maker(vendor: str, name: str) -> bool:
    """Whether a product's name already says who makes it: "openssl" by "openssl", "notepad++" by "notepad plus plus",
    "git" by "git-scm"."""
    vendor, name = vendor.lower(), name.lower()
    return name.startswith((vendor, vendor.replace(" plus", "+"))) or re.split(r"[ -]", vendor)[0] == name


def software_name(vendor: str, name: str, title: str = "") -> str:
    """How people know it, made from Defender's codes ("google", "chrome"), so the same software has one name in every
    table. ``title`` is Defender's own, often without the maker ("Chrome"): only for something with no code."""
    vendor, name = (v.replace("_", " ").strip() for v in (vendor, name))
    if not name:
        return proper(title) or proper(vendor) or "Not named"
    return _titled(name if _says_maker(vendor, name) else f"{vendor} {name}")


def known_by(vendor: str, name: str, title: str = "") -> str:
    """The name its findings are kept under, with the maker unless the product's name starts with it. How it's shown
    can be tidied (``software_name``) without two makers' products ever sharing a finding, or what was decided on it."""
    vendor, name = (v.replace("_", " ").strip() for v in (vendor, name))
    if not name or name.lower().startswith(vendor.lower()):
        return software_name(vendor, name, title)
    return _titled(f"{vendor} {name}")


def _titled(whole: str) -> str:
    return proper(" ".join(word[:1].upper() + word[1:] for word in whole.split()))


def support_ended(status: str, day: date | None, today: date) -> bool:
    """Whether support has ended, from Defender's status ("EOS Version", "Upcoming EOS Software") and date. One it
    called upcoming has ended once its date has passed."""
    if status.lower().startswith("upcoming"):
        return day is not None and day < today
    return True


def silent(last_seen: str, now) -> bool:
    days = devices.days_since(last_seen, now)
    return days is not None and days > SILENT_DAYS


def fixes(software: dict) -> int:
    """How many weaknesses updating a piece of software would close: not those Microsoft says have no update, nor any
    the client has decided in Defender to live with."""
    if software.get("excepted") is True:
        return 0
    return max(positive(software.get("weaknesses")) - positive(software.get("unfixed")), 0)


_SYSTEM = re.compile(
    r"windows_(server(_\w+)?|\d\w*|xp|vista|rt)|mac_?os(_x)?(_\w+)?|(\w+_)?linux(_\w+)?|ubuntu|debian", re.I
)


def operating_system(software: dict) -> bool:
    """Whether it's Windows, macOS or Linux itself, which Defender lists beside the applications on it."""
    return bool(_SYSTEM.fullmatch(as_text(software.get("name")).strip().replace(" ", "_")))


def component(software: dict) -> bool:
    """Whether it's part of other programs, such as OpenSSL. Microsoft calls these "Attention Required": there is
    nothing to install for the part itself."""
    return as_text(software.get("advice")).lower().startswith("attention required")
