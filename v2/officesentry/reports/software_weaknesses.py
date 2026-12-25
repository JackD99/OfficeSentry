"""Software weaknesses: which updates would close the most known weaknesses, which software is no longer supported,
and where, led by a summary a client can read.

Reads ``collectors/software_weaknesses.py`` (Microsoft Defender for Endpoint), and Devices for who uses each computer.
One weakness here is one CVE in one piece of software on one device, so every table and figure adds up to the same
number. Whatever couldn't be read, or came back empty when it shouldn't have, is said to be not known and never shown
as nought. Nothing here calls Microsoft.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime

from .. import clouds, devices
from .. import weaknesses as w
from ..snapshot import TenantSnapshot
from ..text import counted, verb
from ..values import as_text, positive
from .data_reports import (
    Chart,
    DataReport,
    Link,
    Many,
    Rows,
    Section,
    Tile,
    device_link,
    metric_trend,
    people_index,
)
from .laptop_protection import person_of
from .registry import report
from .set_aside import NoLicence

SUMMARY = "In short"
UPDATES = "Updates that close the most"
ENDED = "No longer supported"
ATTACKS = "Weaknesses with a known attack"
DEVICES = "Every device"

TITLE = "Software weaknesses"
NOT_COLLECTED = f'{TITLE} haven\'t been collected yet. Refresh "{TITLE}" on the client page.'
NO_LICENCE = NoLicence(
    "This client's licences don't include it. Microsoft gives known weaknesses with Defender for Business (part of "
    "Microsoft 365 Business Premium) or Defender for Endpoint Plan 2."
)
# Not ``permission_batch.waiting_text``: Defender for Endpoint is approved apart from the other permissions, since
# Microsoft refuses the whole approval in a client that has never had it.
WAITING = (
    "Waiting for {client} to approve read-only access to Defender for Endpoint. It has an approval link of its own, "
    "apart from Office Sentry's other permissions: an admin sends it from Settings > Defender for Endpoint. This fills "
    "in after the next collection once it's approved."
)
NOT_READ = f"Office Sentry couldn't read this client's software weaknesses; see the {TITLE} collection's log."
NO_DEVICES = (
    "No device has reported to Defender for Endpoint, so nothing is known about the software here. Set devices up "
    "with it in the Defender portal (Settings > Endpoints > Onboarding)."
)
NO_SOFTWARE = (
    "Defender for Endpoint listed devices but no software on them, so whether they have weaknesses isn't known. A "
    "newly added device can take a day to show any; otherwise check that the client's licence includes vulnerability "
    "management."
)

NOT_KNOWN = "Not known"
LEVELS = {"ExploitIsInKit": "In an attack kit", "ExploitIsVerified": "Proven to work", "ExploitIsPublic": "Published"}
NO_ATTACK = "None known"
FIRST, SOME, NONE = "Fix first", "Has weaknesses", "None found"
STATES = (FIRST, SOME, NOT_KNOWN, NONE)
OVER, SOON = "No longer supported", "Support ends soon"
REPLACE = "Replace it or remove it: no version is supported"
MOVE = "Move to a supported version"
COMPONENT = "It's part of other programs: update or remove the ones that use it"
INSTRUCTIONS = ("update", "upgrade", "uninstall", "remove", "replace", "install", "move", "migrate", "apply")
SEVERITIES = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}
CVE = re.compile(r"CVE-\d{4}-\d{4,}")
MOST = 5  # updates the summary names at most, or fewer once they close ENOUGH of what can be closed
ENOUGH = 0.8


def _names(value) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _objects(snap: TenantSnapshot, kind: str) -> list[dict]:
    return [o for o in snap.objects(w.COLLECTOR, kind) or [] if isinstance(o, dict)]


def _percent(part: int, whole: int) -> str:
    """Rounded down, so only everything is 100%, and a little is never 0%."""
    if not whole:
        return ""
    return "Under 1%" if 0 < part * 100 < whole else f"{part * 100 // whole}%"


def _listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _why_not(snap: TenantSnapshot, status: dict, parts: dict) -> str | None:
    """The sentence to show instead of the report, when neither the software nor its weaknesses are known."""
    states = {parts.get(w.SOFTWARE), parts.get(w.WEAKNESSES)}
    if w.READ in states:
        return None
    if w.WAITING in states:
        return WAITING.format(client=snap.tenant["name"])
    if w.UNLICENSED in states:
        return NO_LICENCE
    if states == {w.EMPTY}:
        if parts.get(w.DEVICES) == w.READ and not _objects(snap, "weakness_device"):
            return NO_LICENCE if status.get("licensed") is False else NO_DEVICES
        return NO_SOFTWARE
    return NOT_READ


@report(
    "software-weaknesses",
    TITLE,
    "Which updates would close the most known weaknesses, which have a published attack, and which software is no "
    "longer supported.",
    ("software_weaknesses", "devices"),
    group="devices",
    order=12,
    keywords="vulnerabilities vulnerability cve exploit patch patching missing updates defender for endpoint tvm "
    "exposure end of life end of support eos unsupported outdated software security holes cyber essentials insurance",
    uses=("insurance",),
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why := clouds.missing(clouds.of(snap.tenant), w.COLLECTOR):
        out.unavailable = why
        return
    status = (snap.objects(w.COLLECTOR, "weakness_status") or [None])[0]
    if not isinstance(status, dict):
        out.unavailable = NOT_COLLECTED
        return
    parts = {k: v for k, v in (status.get("parts") or {}).items() if isinstance(v, str)}
    out.parts = parts
    if why := _why_not(snap, status, parts):
        out.unavailable = why
        return

    known = parts.get(w.WEAKNESSES) == w.READ
    software = [s for s in _objects(snap, "weak_software") if positive(s.get("weaknesses"))] if known else []
    software.sort(key=lambda s: (-w.fixes(s), -positive(s.get("weaknesses")), _name(s).lower()))
    seen = _devices(snap)

    ended = _ended(snap, seen, software, now.date())
    updates = _updates(software, _unsupported(ended))
    if not known:
        updates.empty = attacks_empty = "Weaknesses couldn't be read, so which updates to install isn't known."
    else:
        attacks_empty = "No weakness here has a published attack."
    attacks = _attacks(snap if known else None, software, attacks_empty)
    table = _device_table(software, seen, parts)

    out.facts = {
        "software": {
            as_text(s.get("_id")): {
                "name": _name(s),
                "fixes": w.fixes(s),
                "attack": as_text(s.get("attack")) in LEVELS,
                "component": w.component(s),
            }
            for s in software
        },
        "total": sum(positive(s.get("weaknesses")) for s in software) if known else None,
        "cut": bool(_names(status.get("cut"))),
        "devices": {id_: _state(d, known) for id_, d in seen.items()},
    }
    _tiles(snap, now, out, parts, updates, ended, table)
    different = 0 if "attacks" in _names(status.get("cut")) else len(attacks.rows)  # with some left out, not known
    summary = _summary(software, updates, ended, table, parts, different)
    out.sections = [summary, updates]
    if parts.get(w.SOFTWARE) == w.READ:
        out.sections.append(ended)
    out.sections += [attacks, table]
    ready = sum(
        as_text(d.get("onboarding")).lower() == "canbeonboarded" and d.get("_id") not in seen
        for d in _objects(snap, "weakness_device")
    )
    _notes(out, parts, status, seen, ready, snap.read_at(w.COLLECTOR, now))
    out.footnote = (
        "From Microsoft Defender for Endpoint, once a night. One weakness is one CVE in one piece of software on one "
        "device, so the same CVE on five devices counts five times; Microsoft's portal counts it once. A known attack "
        "means somebody has published or proven a way to use the weakness, not that it has been used here. Office "
        "Sentry only reads this: updates are installed with Intune, Windows Update or the software itself."
    )


def _name(s: dict) -> str:
    return w.software_name(as_text(s.get("vendor")), as_text(s.get("name")), as_text(s.get("title")))


def _devices(snap: TenantSnapshot) -> dict[str, dict]:
    """The devices Defender protects, by its own ID: not those it has only noticed on the network. One Intune
    manages too has its name there, as in the other device reports, and its ``user``."""
    managed = {
        d["azureADDeviceId"].lower(): d
        for d in devices.objects(snap, "managed_device") or []
        if d.get("azureADDeviceId")
    }
    out, people = {}, people_index(snap)
    for d in _objects(snap, "weakness_device"):
        joined = as_text(d.get("onboarding")).lower() in ("", "onboarded")
        if joined or positive(d.get("software")) or positive(d.get("weaknesses")):
            known = managed.get(as_text(d.get("entraId")).lower(), {})
            name = known.get("deviceName") or as_text(d.get("name")).split(".")[0]  # without Defender's domain
            name = device_link(snap, {"_id": d.get("entraId"), "deviceName": name})
            out[as_text(d.get("_id"))] = {
                **d,
                "name": name,
                "user": known.get("userPrincipalName") or "",
                "person": person_of(known, people),
            }
    return out


def _on(ids, seen: dict[str, dict]) -> Many:
    return Many(sorted((_device_name(seen.get(i, {})) for i in _names(ids)), key=str.lower))


def _device_name(d: dict) -> str:
    return d.get("name") or "Unnamed device"


# -- What to update ---------------------------------------------------------------------------------


def _instruction(s: dict) -> str:
    """Microsoft's own advice, when it says what to do."""
    advice = as_text(s.get("advice"))
    return w.proper(advice) if advice.partition(" ")[0].lower() in INSTRUCTIONS else ""


def _what_to_do(s: dict, unsupported: set[str]) -> str:
    if s.get("excepted") is True:
        return "Nothing: an exception is set in Defender"
    if _name(s) in unsupported:
        return REPLACE
    if w.component(s):
        return COMPONENT
    if not w.fixes(s):
        return "No update yet: watch for one, or remove it"
    if advice := _instruction(s):
        return advice
    update, version = as_text(s.get("update")), as_text(s.get("version"))
    return f"Install {update}" if update else f"Update to version {version}" if version else "Update it"


def _updates(software: list[dict], unsupported: set[str]) -> Section:
    table = Section(
        UPDATES,
        [
            "Software",
            "What to do",
            "Known attack",
            "Weaknesses",
            "Share of all",
            "Critical",
            "High",
            "Devices",
            "With a known attack",
            "No update yet",
            "Different weaknesses",
            "Oldest found",
        ],
        intro="Software with known weaknesses, starting with the updates that close the most. "
        f"{DEVICES} shows which devices need each one.",
        empty="Defender found no known weaknesses in the software on these devices.",
        filter_columns=("Known attack",),
        optional=("With a known attack", "No update yet", "Different weaknesses", "Oldest found"),
        optional_across=("Share of all", "High"),
        # New weaknesses and new versions come out every week: only software joining or leaving, or an attack being
        # published, counts as a change.
        drifts=(
            "What to do",
            "Weaknesses",
            "Share of all",
            "Critical",
            "High",
            "Devices",
            "With a known attack",
            "No update yet",
            "Different weaknesses",
            "Oldest found",
        ),
        chart=Chart(
            "Software",
            ("Critical", "High"),
            total="Weaknesses",
            rest="Medium and low",
            title="Known weaknesses by software",
            tones=("bad", "2"),
        ),
    )
    total = sum(positive(s.get("weaknesses")) for s in software)
    for s in software:
        attack = LEVELS.get(as_text(s.get("attack")), NO_ATTACK)
        critical = positive(s.get("critical"))
        flag = "high" if attack != NO_ATTACK else "medium" if critical else "low" if positive(s.get("high")) else None
        table.add(
            [
                _name(s),
                _what_to_do(s, unsupported),
                attack,
                positive(s.get("weaknesses")),
                _percent(positive(s.get("weaknesses")), total),
                critical,
                positive(s.get("high")),
                len(_names(s.get("devices"))),
                positive(s.get("withAttack")),
                positive(s.get("unfixed")),
                positive(s.get("cves")),
                as_text(s.get("first")),
            ],
            None if s.get("excepted") is True else flag,
            key=as_text(s.get("_id")),
        )
    return table


def _attacks(snap: TenantSnapshot | None, software: list[dict], empty: str) -> Section:
    names = {as_text(s.get("_id")): _name(s) for s in software}
    table = Section(
        ATTACKS,
        ["Weakness", "Known attack", "Severity", "Score", "Software", "Devices", "Update"],
        intro="Somebody has published a way to use each of these, so they matter most. In an attack kit means it's "
        "packaged for criminals to use; proven to work means it has been tested.",
        empty=empty,
        filter_columns=("Known attack", "Severity"),
        drifts=("Devices", "Update", "Score"),
    )
    rows = []
    for a in _objects(snap, "weakness_attack") if snap else []:
        cve, level = as_text(a.get("_id")), as_text(a.get("attack"))
        if level not in LEVELS:
            continue
        severity = as_text(a.get("severity")).lower()
        score = a.get("score")
        row = [
            Link(cve, f"https://www.cve.org/CVERecord?id={cve}") if CVE.fullmatch(cve) else cve,
            LEVELS[level],
            SEVERITIES.get(severity, NOT_KNOWN),
            score if isinstance(score, int | float) and not isinstance(score, bool) else "",
            Many(sorted({names[k] for k in _names(a.get("software")) if k in names})),
            positive(a.get("devices")),
            "Not yet for some" if positive(a.get("unfixed")) else "Available",
        ]
        rank = list(SEVERITIES).index(severity) if severity in SEVERITIES else len(SEVERITIES)
        flag = "high" if severity in ("critical", "high") else "medium"
        rows.append((-w.ATTACKS.index(level), rank, -row[5], cve, row, flag))
    for *_, row, flag in sorted(rows, key=lambda r: r[:4]):
        table.add(row, flag)
    return table


# -- What is no longer supported --------------------------------------------------------------------


def _unsupported(ended: Section) -> set[str]:
    """The software with no supported version left."""
    rows = zip(_column(ended, "Software"), _column(ended, "What to do"), strict=True)
    return {name for name, to_do in rows if to_do == REPLACE}


def _version_order(version: str) -> list[tuple[int, str]]:
    """Version 8 comes before version 10."""
    return [(int(part), "") if part.isdecimal() else (0, part) for part in re.split(r"[.\s-]", version)]


def _ended(snap: TenantSnapshot, seen: dict[str, dict], software: list[dict], today: date) -> Section:
    """One row for each piece of software and state, however many of its versions are in it."""
    table = Section(
        ENDED,
        ["Software", "Support", "What to do", "Ended or ends", "Devices", "Versions", "Which devices"],
        intro="Microsoft lists these as out of support, or about to be. After support ends, new weaknesses in them "
        "are never fixed.",
        empty="Microsoft lists none of the software on these devices as out of support, or about to be.",
        optional=("Versions", "Which devices"),
        filter_columns=("Support",),
        drifts=("What to do", "Devices", "Versions", "Which devices"),  # the version to update to moves every week
    )
    weak = {_name(s): s for s in software if s.get("excepted") is not True}
    found: dict[tuple[str, bool], dict] = {}
    for e in _objects(snap, "software_ending"):
        day, status = devices.parse_day(e.get("date")), as_text(e.get("status"))
        key = (w.software_name(as_text(e.get("vendor")), as_text(e.get("name"))), w.support_ended(status, day, today))
        one = found.setdefault(key, {"days": set(), "versions": set(), "on": set(), "all": False})
        if day:
            one["days"].add(day)
        one["versions"].update(_names(e.get("versions")))
        one["on"].update(_names(e.get("devices")))
        one["all"] |= "software" in status.lower()
    for (name, over), one in sorted(found.items(), key=lambda f: (not f[0][1], -len(f[1]["on"]), f[0][0].lower())):
        known = weak.get(name, {})
        if one["all"]:
            to_do = REPLACE if over else "Plan to replace it: every version is ending"
        elif w.component(known):
            to_do = COMPONENT
        else:  # the same words as in Updates that close the most
            to_do = (_instruction(known) if w.fixes(known) else "") or (MOVE if over else "Move to a newer version")
        table.add(
            [
                name,
                OVER if over else SOON,
                to_do,
                min(one["days"]).isoformat() if one["days"] else NOT_KNOWN,
                len(one["on"]),
                Many(sorted(one["versions"], key=_version_order)),
                _on(sorted(one["on"]), seen),
            ],
            "high" if over else "low",
        )
    return table


# -- Every device -----------------------------------------------------------------------------------


def _state(d: dict, known: bool) -> str:
    if known and (positive(d.get("critical")) or positive(d.get("attack"))):
        return FIRST
    if known and positive(d.get("weaknesses")):
        return SOME
    # No weaknesses only means something when Defender listed what's on it.
    return NONE if known and positive(d.get("software")) else NOT_KNOWN


def _device_table(software: list[dict], seen: dict[str, dict], parts: dict) -> Section:
    known = parts.get(w.WEAKNESSES) == w.READ
    to_update = defaultdict(list)
    for s in software:
        for id_ in _names(s.get("devices")):
            to_update[id_].append(_name(s))
    table = Section(
        DEVICES,
        [
            "Device",
            "User",
            "State",
            "Weaknesses",
            "Critical",
            "With a known attack",
            "Software to update",
            "Last seen",
            "System",
            "High",
        ],
        intro="Every device that reports to Defender for Endpoint. Fix first means it has a critical weakness, or one "
        "with a known attack.",
        empty="Defender for Endpoint lists no devices here.",
        optional=("System", "High"),
        filter_columns=("State", "Software to update"),
        drifts=("Weaknesses", "Critical", "High", "With a known attack", "Software to update"),
    )
    rows = []
    for id_, d in seen.items():
        state = _state(d, known)
        unknown = state == NOT_KNOWN
        numbers = {
            k: NOT_KNOWN if unknown else positive(d.get(k)) for k in ("weaknesses", "critical", "attack", "high")
        }
        last = devices.parse_day(d.get("lastSeen"))
        name = _device_name(d)
        rows.append(
            (
                (STATES.index(state), -positive(d.get("weaknesses")), name.lower(), id_),
                [
                    name,
                    d["user"],
                    state,
                    numbers["weaknesses"],
                    numbers["critical"],
                    numbers["attack"],
                    Many(to_update[id_]),
                    last.isoformat() if last else NOT_KNOWN,
                    " ".join(filter(None, (_system(as_text(d.get("os"))), as_text(d.get("version"))))),
                    numbers["high"],
                ],
                {FIRST: "high", SOME: "low", NOT_KNOWN: "low"}.get(state),
            )
        )
    for (*_, id_), row, flag in sorted(rows, key=lambda r: r[0]):
        table.add(row, flag, key=id_, person=seen[id_]["person"])
    return table


def _system(name: str) -> str:
    """``Windows11`` as people write it."""
    return re.sub(r"^(Windows(?:Server)?)(\d)", r"\1 \2", name).replace("WindowsServer", "Windows Server")


# -- The answer first -------------------------------------------------------------------------------


def _column(table: Section, name: str) -> list:
    i = table.columns.index(name)
    return [row[i] for row in table.rows]


def update_first(report: DataReport, cells: dict[str, object]) -> str:
    """Which of a device's software (a row of ``DEVICES``) makes it "Fix first": it has a weakness with a known attack,
    or else a critical one. All that needs an update when the other table doesn't say."""
    mine = cells["Software to update"]
    updates = next((s for s in report.sections if s.title == UPDATES), None)
    if updates is None:
        return str(mine)
    attacked = cells["With a known attack"]
    worst = {
        name
        for name, attack, critical in zip(
            *(_column(updates, c) for c in ("Software", "Known attack", "Critical")), strict=True
        )
        if (attack != NO_ATTACK if attacked else critical)
    }
    return str(Many([name for name in getattr(mine, "parts", ()) if name in worst]) or mine)


def _tiles(
    snap: TenantSnapshot, now: datetime, out: DataReport, parts: dict, updates: Section, ended: Section, table: Section
) -> None:
    if parts.get(w.WEAKNESSES) == w.READ:
        total, critical = sum(_column(updates, "Weaknesses")), sum(_column(updates, "Critical"))
        states = _column(table, "State")
        weak = sum(s in (FIRST, SOME) for s in states)
        attacked = [a for a in _column(updates, "Known attack") if a != NO_ATTACK]
        unknown = states.count(NOT_KNOWN)
        out.tiles = [
            Tile(
                "Known weaknesses",
                total,
                f"{critical:,} critical" if total else "In the software Defender listed",
                "bad" if critical else "warn" if total else "ok",
                Rows(UPDATES, by="update"),
                metric_trend(snap, "software_weaknesses.open", now),
            ),
            Tile(
                "Software with a known attack",
                len(attacked),
                "Update these first" if attacked else "No published attack for any of them",
                "bad" if attacked else "ok",
                Rows(UPDATES, {"Known attack": list(LEVELS.values())}) if attacked else Rows(UPDATES),
            ),
            Tile(
                "Devices with weaknesses",
                weak,
                f"Of {counted(len(states), 'device')}" + (f", {unknown:,} not known" if unknown else ""),
                "warn" if weak or unknown else "ok",
                Rows(DEVICES, {"State": [FIRST, SOME]}) if weak else Rows(DEVICES),
            ),
        ]
    else:
        out.tiles = [Tile("Known weaknesses", NOT_KNOWN, "Couldn't be read", "warn")]
    if parts.get(w.SOFTWARE) == w.READ:
        support = _column(ended, "Support")
        over, soon = support.count(OVER), support.count(SOON)
        out.tiles.append(
            Tile(
                "Unsupported software",
                over,
                f"{soon:,} more ending soon" if soon else "No more security updates" if over else "None found",
                "bad" if over else "warn" if soon else "ok",
                Rows(ENDED, {"Support": OVER}) if over else Rows(ENDED),
            )
        )
    else:
        out.tiles.append(Tile("Unsupported software", NOT_KNOWN, "Installed software couldn't be read", "warn"))


def _best(software: list[dict]) -> tuple[list[str], int]:
    """The fewest updates that close most of what can be closed, and how many weaknesses that is."""
    software = [s for s in software if not w.component(s)]  # there's no update for the part itself
    closable = sum(map(w.fixes, software))
    names, closed = [], 0
    for s in software[:MOST]:  # the ones that close the most come first
        if not w.fixes(s) or closed >= closable * ENOUGH:
            break
        names.append(_name(s))
        closed += w.fixes(s)
    return names, closed


def _summary(
    software: list[dict], updates: Section, ended: Section, table: Section, parts: dict, attacks: int
) -> Section:
    """The report in a few plain answers, for whoever pays for the work. ``attacks`` is how many different weaknesses
    have a known attack, or 0 when that isn't known: every other count here has one for each device."""
    section = Section(SUMMARY, ["Question", "Answer", "What to do"], compare=False)
    states = _column(table, "State")
    if parts.get(w.WEAKNESSES) == w.READ:
        total = sum(_column(updates, "Weaknesses"))
        weak = sum(s in (FIRST, SOME) for s in states)
        if not total:
            section.add(["Are there known weaknesses?", "None in the software Defender listed.", "Keep updates on."])
        else:
            section.add(
                [
                    "Are there known weaknesses?",
                    f"Yes: {total:,}, on {weak:,} of {counted(len(states), 'device')}.",
                    "Install the updates below, from the top.",
                ]
            )
            names, closed = _best(software)
            if names:
                section.add(
                    [
                        "Which updates would help most?",
                        f"Updating {_listed(names)} would close {closed:,} of them ({_percent(closed, total)}).",
                        f"Start with {names[0]}.",
                    ]
                )
            else:
                section.add(
                    ["Which updates would help most?", "There are none to install yet.", "Check again next month."]
                )
            attacked = [row[0] for row in updates.rows if row[2] != NO_ATTACK]
            n = sum(_column(updates, "With a known attack"))
            different = ""
            if 0 < attacks < n:
                different = ", all the same one" if attacks == 1 else f", {attacks:,} different ones"
            section.add(
                [
                    "Is there a known attack for any?",
                    f"Yes, for {n:,} of them{different}{f', in {_some(attacked)}' if attacked else ''}."
                    if n
                    else "No, none has been published.",
                    "Update these first, whatever their place in the list." if n else "",
                ]
            )
    else:
        section.add(["Are there known weaknesses?", "Not known: Office Sentry couldn't read them.", ""])
    if parts.get(w.SOFTWARE) == w.READ:
        rows = list(zip(_column(ended, "Software"), _column(ended, "Support"), strict=True))
        over, soon = ([n for n, s in rows if s == state] for state in (OVER, SOON))
        gone = _unsupported(ended)
        whole, some = [n for n in over if n in gone], [n for n in over if n not in gone]
        said = [_some(whole)] if whole else []
        if some:
            said.append(f"old versions of {_some(some)}")
        answer = f"Yes: {', and '.join(said)}." if over else "No."
        if soon:
            answer += f" Support ends soon for {_some(soon)}."
        if whole:
            to_do = "Replace or remove it: it never gets another fix." if not some else "Replace or update each one."
        else:
            to_do = "Update them: old versions never get another fix." if some else "Plan the change." if soon else ""
        section.add(["Is any software no longer supported?", answer, to_do])
    else:
        section.add(["Is any software no longer supported?", "Not known: Office Sentry couldn't read it.", ""])
    if unknown := states.count(NOT_KNOWN):
        section.add(
            [
                "Is every device covered?",
                f"No: nothing is known about {unknown:,} of {counted(len(states), 'device')}.",
                "Check that they're turned on and set up with Defender.",
            ]
        )
    return section


def _some(names: list[str]) -> str:
    """Up to three names, and how many more."""
    return _listed(names) if len(names) <= 3 else f"{', '.join(names[:3])} and {len(names) - 3:,} more"


def _notes(out: DataReport, parts: dict, status: dict, seen: dict[str, dict], ready: int, read: datetime) -> None:
    why = {
        w.WAITING: "the client hasn't approved the permission for it yet",
        w.UNLICENSED: "this client's licences don't include it",
        w.EMPTY: "Defender for Endpoint answered with nothing",
    }
    missing = {
        w.WEAKNESSES: "Which weaknesses the software has isn't known",
        w.SOFTWARE: "Which software is no longer supported isn't known",
        w.DEVICES: "When each device was last seen isn't known, and devices with no software listed are left out",
        w.ADVICE: "Defender's own advice for each piece of software is missing",
    }
    for part, sentence in missing.items():
        if parts.get(part) != w.READ:
            reason = why.get(parts.get(part), "Office Sentry couldn't read it")
            out.notes.append(f"{sentence}: {reason}.")
    cut = _names(status.get("cut"))
    if {w.DEVICES, w.SOFTWARE, w.WEAKNESSES} & set(cut):
        out.notes.append("There was more than Office Sentry reads at once, so every count here is at least that many.")
    if "attacks" in cut:
        out.notes.append(f"{ATTACKS} shows the worst 1,000. Every count above includes the rest.")
    if ready:
        out.notes.append(
            f"Defender has noticed {counted(ready, 'more device')} on the network that could be set up with it. "
            f"Nothing is known about the software on {verb(ready, 'it', 'them')}."
        )
    if quiet := sum(w.silent(as_text(d.get("lastSeen")), read) for d in seen.values()):
        out.notes.append(
            f"{counted(quiet, 'device')} {verb(quiet, 'has', 'have')} not reported for over {w.SILENT_DAYS} days, so "
            f"what's listed for {verb(quiet, 'it', 'them')} may be out of date."
        )
