"""Checks on the software on devices, from Microsoft Defender for Endpoint: known attacks an update would stop, and
software past its support date."""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from .. import clouds, devices, weaknesses
from ..snapshot import TenantSnapshot
from ..text import counted, plural, verb
from ..values import as_text, positive
from .base import Finding, _absent, _nothing_in_part, _too_old, _unavailable, rule

ATTACK, ENDED = "attack", "ended"  # what a finding's ID starts with, so all of a check's can be kept at once
COMPONENT = "It's part of other programs, so update or remove the ones that use it"


def _status(snap: TenantSnapshot) -> dict | None:
    rows = snap.objects(weaknesses.COLLECTOR, "weakness_status")
    return rows[0] if rows and isinstance(rows[0], dict) else None


def _part(snap: TenantSnapshot, part: str) -> str | None:
    parts = (_status(snap) or {}).get("parts")
    return parts.get(part) if isinstance(parts, dict) else None


def _cut(snap: TenantSnapshot, part: str) -> bool:
    """Whether there was more of a part than is read at once."""
    return part in ((_status(snap) or {}).get("cut") or [])


def _why_not(snap: TenantSnapshot, now: datetime, part: str, what: str) -> tuple | None:
    """Why a part of what Defender knows can't be judged, or None when it was read lately."""
    if why := clouds.missing(clouds.of(snap.tenant), weaknesses.COLLECTOR):
        return _absent(why)
    if _status(snap) is None:
        return _unavailable("Software weaknesses haven't been collected yet")
    state = _part(snap, part)
    if state == weaknesses.UNLICENSED:
        return _absent("The licences don't include Defender for Business or Defender for Endpoint Plan 2")
    if state == weaknesses.WAITING:
        return _unavailable("Waiting for the client to approve read-only access to Defender for Endpoint")
    if state == weaknesses.EMPTY:
        return _unavailable("Defender for Endpoint lists no software on any device")
    if state != weaknesses.READ:
        return _unavailable(f"{what} couldn't be read from Defender for Endpoint")
    if old := _too_old(snap, now, weaknesses.COLLECTOR):
        return _unavailable(old)
    return None


def _objects(snap: TenantSnapshot, kind: str) -> list[dict]:
    return [o for o in snap.objects(weaknesses.COLLECTOR, kind) or [] if isinstance(o, dict)]


def _names(value) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def software_name(s: dict) -> str:
    return weaknesses.software_name(as_text(s.get("vendor")), as_text(s.get("name")), as_text(s.get("title")))


def _known_by(s: dict) -> str:
    return weaknesses.known_by(as_text(s.get("vendor")), as_text(s.get("name")), as_text(s.get("title")))


def looked_at(snap: TenantSnapshot) -> str:
    """ "on the 12 devices Defender reports on", or without the number when it isn't known."""
    n = sum(positive(d.get("software")) > 0 for d in _objects(snap, "weakness_device"))
    return f"on the {plural(n, 'device')} Defender lists software for" if n else "on the devices Defender protects"


def systems(snap: TenantSnapshot) -> set[str]:
    """The names of the operating systems Defender lists as out of support, or soon to be."""
    return {software_name(e) for e in _objects(snap, "software_ending") if weaknesses.operating_system(e)}


def updates_waiting(snap: TenantSnapshot, systems_too: bool = True) -> tuple[list[dict], int, bool]:
    """The software with a critical or high-risk weakness that an update closes, worst first, how many devices need one,
    and whether that's all of it. Counts say how many weaknesses have no update, not which, so software is only here
    when that can't be all its critical and high-risk ones. Windows and other systems are left out on request."""
    waiting, whole = [], not _cut(snap, weaknesses.WEAKNESSES)
    for s in _objects(snap, "weak_software"):
        serious = positive(s.get("critical")) + positive(s.get("high"))
        if not serious or weaknesses.component(s) or (weaknesses.operating_system(s) and not systems_too):
            continue
        if s.get("excepted") is not True and serious > positive(s.get("unfixed")):
            waiting.append(s)
        elif positive(s.get("weaknesses")) > positive(s.get("unfixed")):
            whole = False  # one of them may have an update, or the client has decided to wait
    waiting.sort(key=lambda s: (-positive(s.get("critical")), -positive(s.get("high")), software_name(s).lower()))
    return waiting, len({d for s in waiting for d in _names(s.get("devices"))}), whole


def _attacks_can_be_stopped(software: dict, attacks: list[dict]) -> bool:
    """Whether an update is out for at least one weakness with a published attack in this software. Microsoft says so
    for each weakness on each device; what's kept are counts, so it takes one that has an update everywhere, or more
    with an attack than there are without an update."""
    if positive(software.get("withAttack")) > positive(software.get("unfixed")):
        return True
    return any(not positive(a.get("unfixed")) for a in attacks)


def _weaknesses_read_in_full(snap: TenantSnapshot) -> bool:
    return _part(snap, weaknesses.WEAKNESSES) == weaknesses.READ and not _cut(snap, weaknesses.WEAKNESSES)


@rule(
    "software_attacks",
    "No software has a known attack and an update waiting",
    "Software with a known attack is waiting for an update",
    "Devices",
    "Install the update for each one on every device that needs it: Software weaknesses lists them. Set updates to "
    "install by themselves (Intune: Update rings for Windows, and the software's own updater) so the next one doesn't "
    "wait. If one can't be updated yet, accept the risk with a date to look again.",
    revised="2.14",
    settled=_weaknesses_read_in_full,
    lapses=True,
    starts_quiet=True,
)
def software_attacks(snap: TenantSnapshot, now: datetime):
    if why := _why_not(snap, now, weaknesses.WEAKNESSES, "Known weaknesses"):
        return why
    behind: dict[str, list[dict]] = {}
    for a in _objects(snap, "weakness_attack"):
        for key in _names(a.get("software")):
            behind.setdefault(key, []).append(a)
    findings, no_update = [], 0
    for s in _objects(snap, "weak_software"):
        level = as_text(s.get("attack"))
        if level not in weaknesses.ATTACKS or s.get("excepted") is True or weaknesses.component(s):
            continue
        if not _attacks_can_be_stopped(s, behind.get(as_text(s.get("_id")), [])):
            no_update += 1
            continue
        on, n = len(_names(s.get("devices"))), positive(s.get("withAttack"))
        said = "Attack kits use" if level == weaknesses.ATTACKS[-1] else "An attack is published for"
        findings.append(
            Finding(
                "medium" if level == weaknesses.ATTACKS[0] else "high",
                software_name(s),
                f"On {counted(on, 'device')}. {said} {verb(n, 'a weakness', 'weaknesses')} an update closes",
                f"{ATTACK}|{s.get('_id')}",
            )
        )
    waiting = (
        f"; {no_update} more {verb(no_update, 'has', 'have')} a known attack and no update everywhere yet"
        if no_update
        else ""
    )
    cut = _cut(snap, weaknesses.WEAKNESSES)
    if findings:
        n = len(findings)
        summary = f"{n} {verb(n, 'piece', 'pieces')} of software with a known attack and an update waiting{waiting}"
        return ("fail", summary, findings, None, [ATTACK] if cut else [])
    if cut:
        return _nothing_in_part("There are more weaknesses than Office Sentry reads at once", [ATTACK], [])
    return ("pass", f"None with a known attack and an update waiting {looked_at(snap)}{waiting}", [])


def _software_read_in_full(snap: TenantSnapshot) -> bool:
    return _part(snap, weaknesses.SOFTWARE) == weaknesses.READ and not _cut(snap, weaknesses.SOFTWARE)


def ended(snap: TenantSnapshot, now: datetime) -> list[Finding]:
    """The software past its support date, a finding for each."""
    today = snap.read_at(weaknesses.COLLECTOR, now).date()
    parts = {_known_by(s) for s in _objects(snap, "weak_software") if weaknesses.component(s)}
    found: dict[str, dict] = {}
    for e in _objects(snap, "software_ending"):
        status, day = as_text(e.get("status")), devices.parse_day(e.get("date"))
        if not weaknesses.support_ended(status, day, today):
            continue
        one = found.setdefault(_known_by(e), {"name": software_name(e), "on": set(), "versions": set(), "all": False})
        one["on"].update(_names(e.get("devices")))
        one["versions"].update(_names(e.get("versions")))
        one["all"] |= "software" in status.lower()  # not only some of its versions
    findings, named = [], Counter(one["name"] for one in found.values())
    for known_by, one in found.items():
        on = f"On {counted(len(one['on']), 'device')}"
        if one["all"]:
            severity, detail = "high", f"{on}. No version of it is supported any more"
        elif known_by in parts:
            severity, detail = "low", f"{on}. {COMPONENT}"
        else:
            n = len(one["versions"])
            old = f"{counted(n, 'version')} there {verb(n, 'is', 'are')}" if n else "Versions there are"
            severity, detail = "medium", f"{on}. {old} no longer supported; newer ones are"
        name = one["name"] if named[one["name"]] == 1 else known_by  # two makers' products can have one name
        findings.append(Finding(severity, name, detail, f"{ENDED}|{known_by.lower()}"))
    return findings


@rule(
    "software_supported",
    "No software is past its support date",
    "Software is past its support date",
    "Devices",
    "Move each one to a version its maker still supports, or remove it: Software weaknesses says which devices have "
    "it. New weaknesses in it are never fixed.",
    revised="2.14",
    settled=_software_read_in_full,
    lapses=True,
    starts_quiet=True,
)
def software_supported(snap: TenantSnapshot, now: datetime):
    if why := _why_not(snap, now, weaknesses.SOFTWARE, "Which software is out of support"):
        return why
    findings = ended(snap, now)
    cut = _cut(snap, weaknesses.SOFTWARE)
    if findings:
        n = len(findings)
        summary = f"{n} {verb(n, 'piece', 'pieces')} of software past {verb(n, 'its', 'their')} support date"
        return ("fail", summary, findings, None, [ENDED] if cut else [])
    if cut:
        return _nothing_in_part("There is more software than Office Sentry reads at once", [ENDED], [])
    return ("pass", f"Microsoft lists none as out of support {looked_at(snap)}", [])
