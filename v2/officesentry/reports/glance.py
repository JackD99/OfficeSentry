"""The answer at the top of a person's or a device's page, for whoever has them on the phone: can they sign in, is
anything wrong, what do they use, and what changed lately.

It's read out of the finished page (``Profile``, ``ObjectPage``), so it says nothing the page doesn't, and a part the
reader can't open or that couldn't be read is said to be that. "Nothing needs attention" is only said when everything
the page looks at was read.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..happenings import Happening
from ..text import day, listed, plural
from .object_page import ObjectPage
from .profile.base import NOT_KNOWN, Part, Profile
from .profile.timeline import TIMELINE_DAYS

LATELY = 3  # changes shown at the top; the rest are under History and Timeline
NAMED = 3  # licences, or devices, before "and 2 more"
READ_LATELY = timedelta(days=2)  # what's older is said to be from its day: it's read every night
NOT_THEIRS = ("Done by this account",)  # on somebody's timeline, but about somebody else
BAD = ("critical", "high")


@dataclass(frozen=True)
class Fact:
    """One thing at the top. ``part`` is the part of the page with the detail."""

    label: str
    value: object
    part: str = ""
    tone: str | None = None
    cells: tuple = ()  # names that open their own pages, before ``value``


@dataclass
class Glance:
    lead: str  # the answer in a sentence or two
    tone: str  # ok | warn | bad, or "" when it can't be called fine
    facts: list[Fact] = field(default_factory=list)  # straight under it
    uses_title: str = ""
    uses: list[Fact] = field(default_factory=list)
    lately: list[Happening] = field(default_factory=list)
    lately_said: str = ""  # when there's nothing in it, or not everything could be looked at


def _unsure(page: Profile | ObjectPage) -> bool:
    """Whether something the page looks at wasn't read, or isn't for this reader."""
    found = page.followed
    return bool(
        page.closed
        or page.cut
        or page.findings is None
        or (found and (found.waiting or found.unchecked or found.closed))
        or any(p.unavailable or p.partly or p.summary == NOT_KNOWN for p in page.parts)
    )


def _wrong(page: Profile | ObjectPage) -> tuple[str, str]:
    """What's wrong, in a sentence, and its tone. The number is the length of *Needs attention*."""
    if n := len(page.attention):
        worst = page.attention[0].severity
        needs = "1 thing needs attention" if n == 1 else f"{n} things need attention, the worst"
        return f"{needs}{':' if n == 1 else ''} {worst}.", "bad" if worst in BAD else "warn"
    if _unsure(page):
        return "Nothing stands out in what could be checked.", ""
    return "Nothing needs attention.", "ok"


def _lately(events: list[Happening], now: datetime, gaps: bool) -> tuple[list[Happening], str]:
    """The newest changes, each said once, and what to say of the rest."""
    first, seen, out = now - timedelta(days=TIMELINE_DAYS), set(), []
    for e in sorted(events, key=lambda e: e.at, reverse=True):
        if e.at >= first and e.area not in NOT_THEIRS and (key := (e.day, e.area, e.text)) not in seen:
            seen.add(key)
            out.append(e)
    said = "" if out else f"Nothing recorded in the last {TIMELINE_DAYS} days."
    if gaps:
        said = f"{said} Not everything could be looked at.".strip()
    return out[:LATELY], said


def _short(part: Part) -> str:
    """Why a part has no answer, in two words."""
    return "Not included here" if part.left_out else "Not checked"


def _first_cells(part: Part, title: str) -> list:
    """The first column of one of a part's tables."""
    table = next((t for t in part.tables if t.title == title), None)
    return [row[0] for row in table.rows] if table else []


# -- A person ----------------------------------------------------------------------------


def _failed(profile: Profile, parts: dict[str, Part]) -> Fact:
    label, part = "Failed sign-ins", parts.get("signins")
    found = profile.failed
    if part is None:
        return Fact(label, NOT_KNOWN)
    if part.unavailable or found is None:
        return Fact(label, _short(part), "signins")
    since = f"in {found.days} days"
    if profile.generated_at - found.until > READ_LATELY:
        since = f"in the {found.days} days to {day(found.until.isoformat())}"
    if not found.count:
        return Fact(label, f"None {since}", "signins")
    last = f". Last on {day(found.last)}: {found.why[:1].lower()}{found.why[1:]}" if found.last and found.why else ""
    return Fact(label, f"{found.count:,} {since}{last}", "signins", part.tone)


def _used(parts: dict[str, Part], key: str, label: str, fact: str = "") -> Fact | None:
    """What a part comes to: one of its facts in full where there's nothing wrong, else its summary."""
    part = parts.get(key)
    if part is None:
        return None
    if part.unavailable:
        return Fact(label, _short(part), key)
    said = dict(part.facts).get(fact) if part.tone not in ("warn", "bad") else None
    return Fact(label, said or part.summary or "None", key, part.tone)


def _devices(parts: dict[str, Part]) -> Fact | None:
    fact, part = _used(parts, "devices", "Devices"), parts.get("devices")
    names = _first_cells(part, "Devices") if part else []
    if not names:
        return fact
    more = f"and {len(names) - NAMED} more" if len(names) > NAMED else ""
    return Fact("Devices", more, "devices", part.tone, tuple(names[:NAMED]))


def _licences(parts: dict[str, Part]) -> Fact | None:
    fact, part = _used(parts, "licences", "Licences"), parts.get("licences")
    names = _first_cells(part, "Licences") if part else []
    return Fact("Licences", listed([str(n) for n in names], NAMED), "licences", part.tone) if names else fact


def person(profile: Profile) -> Glance:
    parts = {p.key: p for p in profile.parts}
    allowed = "allowed" if profile.user.get("accountEnabled") else "blocked"
    read = profile.read_at
    if read and profile.generated_at - read > READ_LATELY:
        lead = f"Sign-in was {allowed} when last read, on {day(read.isoformat())}."
    else:
        lead = f"Sign-in is {allowed}."
    wrong, tone = _wrong(profile)
    out = Glance(f"{lead} {wrong}", "bad" if allowed == "blocked" else tone, uses_title="What they use")
    signed_in = next((t for t in profile.tiles if t.label == "Sign-in"), None)
    if signed_in:
        said = str(signed_in.foot)
        if said.startswith("Last sign-in "):
            said = said.removeprefix("Last sign-in ").capitalize()
        elif said.startswith("Sign-in dates"):
            said = f"{NOT_KNOWN}. {said}"
        out.facts.append(Fact("Last sign-in", said, "activity" if "activity" in parts else "", signed_in.tone))
    mfa = next((t for t in profile.tiles if t.label == "MFA"), None)
    if mfa:
        out.facts.append(Fact("MFA", f"{mfa.value}{f'. {mfa.foot}' if mfa.foot else ''}", "mfa", mfa.tone))
    out.facts.append(_failed(profile, parts))
    uses = (
        _devices(parts),
        _used(parts, "usage", "Used lately"),
        _licences(parts),
        _used(parts, "mailbox", "Mailbox", "Size"),
        _used(parts, "onedrive", "OneDrive", "Storage used"),
    )
    out.uses = [f for f in uses if f]
    timeline = parts.get("timeline")
    gaps = bool(profile.history_unavailable or profile.happened is None or timeline is None or timeline.partly)
    events = [*profile.history, *(profile.happened or [])]
    out.lately, out.lately_said = _lately(events, profile.generated_at, gaps)
    return out


# -- A device ----------------------------------------------------------------------------


def device(page: ObjectPage) -> Glance:
    parts = {p.key: p for p in page.parts}
    intune = parts["intune"]
    if intune.unavailable:
        lead = "Only its Entra ID record is known."
    elif intune.summary == "Not enrolled":
        lead = "Not managed by Intune."
    else:
        lead = f"{intune.summary} in Intune."
    disabled = any(text == "Disabled" for text, _ in page.badges)
    if disabled:
        lead = f"Disabled in Entra ID. {lead}"
    wrong, tone = _wrong(page)
    out = Glance(f"{lead} {wrong}", "bad" if disabled else tone, uses_title="This device")
    known = dict(intune.facts)
    entra = dict(parts["entra"].facts) if "entra" in parts else {}
    if seen := known.get("Last check-in"):
        out.facts.append(Fact("Last check-in", seen, "intune"))
    elif seen := entra.get("Last seen"):
        out.facts.append(Fact("Last seen", seen, "entra", parts["entra"].tone))
    for key in ("updates", "antivirus", "weaknesses"):
        if p := parts.get(key):
            out.facts.append(Fact(p.title, _short(p) if p.unavailable else p.summary, key, p.tone))
    out.uses = [Fact(label, value) for label, value in page.about]
    if "keys" in parts:
        out.uses.append(Fact("If it's locked", parts["keys"].summary, "keys", parts["keys"].tone))
    out.lately, out.lately_said = _lately(page.history, page.generated_at, False)
    return out


def folded(page: Profile | ObjectPage) -> tuple[list[Part], list[Part]]:
    """The parts with something in them, or that couldn't be read, and those with nothing to show."""
    return [p for p in page.parts if not p.nothing], [p for p in page.parts if p.nothing]


def checked(found) -> str:
    """What the fold about other reports holds, in a line: what couldn't be checked is said without opening it."""
    if found is None:
        return ""
    if found.waiting:
        return "Other reports are still being worked out"
    said = [f"Named in {plural(len(found.named), 'report')}" if found.named else "Named in no other report"]
    if found.checked:
        said.append(f"not in {len(found.checked)} that were checked")
    if found.unchecked:
        said.append(f"{len(found.unchecked)} couldn't be checked")
    return ", ".join(said)
