"""Software weakness helpers shared by the collection (``collectors/software_weaknesses.py``) and its report: the parts
it reads and how each one went, and what Defender's words mean.
"""

from __future__ import annotations

from datetime import date

from . import devices

COLLECTOR = "software_weaknesses"
# The parts the collection reads, each on its own and with a permission of its own.
DEVICES, SOFTWARE, WEAKNESSES, ADVICE = "devices", "software", "weaknesses", "advice"
# How reading one went. "empty": Microsoft answered with nothing where there should have been something.
READ, WAITING, UNLICENSED, EMPTY, FAILED = "read", "waiting", "unlicensed", "empty", "failed"

# Defender's levels for an attack that has been published, the least worrying first. "NoExploit" is left out.
ATTACKS = ("ExploitIsPublic", "ExploitIsVerified", "ExploitIsInKit")

SILENT_DAYS = 30  # a device not heard from for this long: what's known about it may be out of date


def worse(one: str, other: str) -> str:
    """The more worrying of two attack levels; "" is none."""
    levels = ("", *ATTACKS)
    return max(one, other, key=levels.index)


def software_name(vendor: str, name: str, title: str = "") -> str:
    """How people know it: ``title`` is Defender's own ("Google Chrome"), else made from its codes ("google",
    "chrome")."""
    if title:
        return title
    vendor, name = (v.replace("_", " ").strip() for v in (vendor, name))
    whole = name if not vendor or name.lower().startswith(vendor.lower()) else f"{vendor} {name}"
    return " ".join(word[:1].upper() + word[1:] for word in whole.split()) or "Not named"


def support_ended(status: str, day: date | None, today: date) -> bool:
    """Whether support has ended, from Defender's status ("EOS Version", "Upcoming EOS Software") and date. One it
    called upcoming has ended once its date has passed."""
    if status.lower().startswith("upcoming"):
        return day is not None and day < today
    return True


def silent(last_seen: str, now) -> bool:
    days = devices.days_since(last_seen, now)
    return days is not None and days > SILENT_DAYS
