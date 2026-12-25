"""What the newer reports say about this one person: why they're among the people to look at first, what a new starter
still needs, a route to admin rights, the protection on their computers, and what a report-only policy would do.

Each part is read out of its report, built for whoever is reading the page (``Person.report``). So it uses the same
words and the same rules, and says nothing to somebody who can't open that report. Nothing found is only ever "none
found" when everything the report reads was read lately; otherwise it's "Not known", with what's missing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from ... import devices, laptops
from ...snapshot import TenantSnapshot
from ...text import plural, verb
from ..data_reports import DataReport, Opens, Section
from .base import Part, Person, part

OLD_DAYS = 7  # collected nightly: after this long, nothing found says little about today
NOT_KNOWN = "Not known"
NONE_FOUND = "None found"


def _table(report: DataReport, title: str) -> Section:
    """One of a report's tables, or an empty one when it left it out."""
    return next((s for s in report.sections if s.title == title), Section(title, []))


def _rows(table: Section, mine) -> list[tuple[dict, str | None]]:
    """The rows that are about this person, by column, each with its flag."""
    found = []
    for row, flag in zip(table.rows, table.flags, strict=True):
        cells = dict(zip(table.columns, row, strict=True))
        if mine(cells):
            found.append((cells, flag))
    return found


def _row(table: Section, person: str) -> tuple[dict, str | None] | None:
    """The row of a table whose rows are known by whose they are."""
    if person not in table.keys:
        return None
    i = table.keys.index(person)
    return dict(zip(table.columns, table.rows[i], strict=True)), table.flags[i]


def _cut(title: str, columns: tuple[str, ...], rows: list[tuple[dict, str | None]]) -> Section:
    table = Section(title, list(columns), compare=False)
    for cells, flag in rows:
        table.add([cells[c] for c in columns], flag)
    return table


def _not_read(p: Person, report: DataReport) -> list[str]:
    """What the report reads that was never collected, or not lately."""
    said = []
    for title, at in report.sources:
        read = devices.parse_ts(at)
        if read is None:
            said.append(f"{title} hasn't been collected yet")
        elif (days := (p.now - read).days) > OLD_DAYS:
            said.append(f"{title} was last read {plural(days, 'day')} ago")
    return said


def _looked(report: DataReport, title: str) -> list[str]:
    """What a report's own table of what it looked at lists as missing."""
    return [
        f"{c['What']}: {c['How it went'][:1].lower()}{c['How it went'][1:]}"
        for c, f in _rows(_table(report, title), bool)
        if f
    ]


def _note(*sentences: str, missing: list[str] = ()) -> str:
    gaps = f"Not everything could be looked at. {'. '.join(missing)}." if missing else ""
    return " ".join(filter(None, (*sentences, gaps)))


# What to do about somebody on the list, by why they're on it (``people_first``).
FIRST_TODO = {
    "Something looks wrong now": "Ask them about it today.",
    "Could do a lot of damage": "Deal with this account before others: a stolen one would reach a long way.",
    "Easy to steal": "Deal with the rest of this list, one by one.",
}


@part(2, "look_first", "People to look at first")
def look_first_part(p: Person) -> Part | None:
    from .. import people_first as first

    if not p.enabled or p.guest:  # the report is about the client's own people who can sign in
        return None
    report = p.report("people-first")
    if report is None:
        return None
    result = Part("look_first", "People to look at first", reports=("people-first",))
    if report.unavailable:
        result.unavailable = report.unavailable
        return result
    missing = _looked(report, first.LOOKED) + _not_read(p, report)
    found = _row(_table(report, first.PEOPLE), p.id)
    if found is None:
        result.summary = NOT_KNOWN if missing else "Not on the list"
        result.empty = "Nothing that was looked at puts them on the list."
    else:
        why, flag = found
        result.summary, result.tone = why["Why first"], "bad" if flag == "high" else "warn"
        result.facts = [("Why first", why["Why first"]), ("What stands out", why["What stands out"])]
        said = f"One of the people to look at first. {why['Why first']}."
        p.flag(flag or "medium", said, "look_first", FIRST_TODO.get(why["Why first"], ""))
    result.note = _note(missing=missing)
    return result


@part(4, "starter", "New starter")
def starter_part(p: Person) -> Part | None:
    from .. import new_starters as starters

    created = devices.parse_ts(p.user.get("createdDateTime"))
    if p.guest or not created or (p.snap.read_at("users", p.now) - created).days > starters.DAYS:
        return None
    report = p.report("new-starters")
    if report is None:
        return None
    result = Part("starter", "New starter", reports=("new-starters",))
    if report.unavailable:
        result.unavailable = report.unavailable
        return result
    found = _row(_table(report, starters.PEOPLE), p.id)
    if found is None:  # a shared mailbox, or somebody who has already left
        return None
    cells, flag = found
    items = _rows(_table(report, starters.ITEMS), lambda c: c["Account"] == p.label)
    old = _not_read(p, report)
    status = cells["Status"]
    if status in (starters.READY, starters.UNSURE):
        status = starters.UNSURE if old else status
        result.empty = "Nothing is missing in what was looked at."
        if status == starters.UNSURE:
            result.summary = NOT_KNOWN
        else:
            result.summary, result.tone = status, "ok"
    else:
        result.summary = f"{plural(len(items), 'thing')} left to do" if items else status
        result.tone = "warn" if status == starters.TO_DO else None
        result.empty = "They haven't signed in yet." if status == starters.WAITING else "Nothing to set up here."
    if items:
        result.tables = [_cut("What's left", ("What", "What's missing", "What to do"), items)]
    if status == starters.TO_DO:
        text = f"New starter with {plural(len(items), 'thing')} left to do."
        p.flag(flag or "low", text, "starter", "Work through what's left, under New starter.")
    result.note = _note(*report.notes, missing=old)
    return result


@dataclass
class StarterSheet:
    """What's left to set up for a new starter, on its own, for the PDF to work through."""

    tenant: dict
    user_id: str
    name: str
    upn: str
    created: str
    generated_at: datetime
    checklist: Part
    sources: list[tuple[str, str | None]] = field(default_factory=list)


def starter_sheet(conn, tenant, user_id: str, opens: Opens, now: datetime | None = None) -> StarterSheet | None:
    """None for somebody who isn't a new starter, or when New starters can't be opened or read."""
    from .page import find_user

    now = now or datetime.now(UTC)
    snap = TenantSnapshot(conn, tenant)
    user = find_user(snap, user_id)
    if user is None:
        return None
    p = Person(snap, user, now, opens=opens)
    checklist = starter_part(p)
    if checklist is None or checklist.unavailable:
        return None
    name, created = user.get("displayName") or p.label, (user.get("createdDateTime") or "")[:10]
    return StarterSheet(dict(tenant), user_id, name, p.upn, created, now, checklist, list(p.sources.items()))


@part(32, "routes", "Routes to admin")
def routes_part(p: Person) -> Part | None:
    from ...route_finder import FULL
    from .. import routes_to_admin as routes

    report = p.report("routes-to-admin")
    if report is None:
        return None
    result = Part("routes", "Routes to admin", reports=("routes-to-admin",))
    if report.unavailable:
        result.unavailable = report.unavailable
        return result
    missing = _looked(report, routes.LOOKED) + _not_read(p, report)
    found = _row(_table(report, routes.PEOPLE), p.id)
    if found is not None:
        cells, flag = found
        result.summary, result.tone = cells["Could reach"], {"high": "bad", "medium": "warn"}.get(flag)
        result.facts = [(c, cells[c]) for c in ("Could reach", "Route", "How", "What to do")]
        if flag in ("high", "medium"):
            reach = "full control" if cells["Could reach"] == FULL else "some admin rights"
            p.flag(flag, f"Could end up with {reach} without being given it.", "routes", str(cells["What to do"]))
    elif not missing and p.roles and p.roles["global_admin"]:
        result.summary = "Already a Global Administrator"
        result.empty = "They have full control all the time, so there's nothing more to reach."
    else:
        result.summary = NOT_KNOWN if missing else NONE_FOUND
        result.empty = (
            "No way to more admin rights was found in what was looked at. That isn't proof that there's none: the "
            "report says what isn't looked at."
        )
    result.note = _note(missing=missing)
    return result


def _name(device: dict) -> str:
    return str(device.get("deviceName") or "a computer with no name")


def _names(computers: list[dict]) -> str:
    return ", ".join(sorted(map(_name, computers), key=str.lower))


ANTIVIRUS = ("Computer", "Protection", "Why", "Last quick scan", "Last reported")
WEAKNESSES = ("Device", "State", "With a known attack", "Critical", "Weaknesses", "Software to update", "Last seen")


@part(62, "protection", "Computer protection")
def protection_part(p: Person) -> Part | None:
    from .. import laptop_protection as antivirus
    from .. import software_weaknesses as weak

    computers = [d for d in laptops.managed(p.snap) if laptops.is_pc(d) and p.named(d.get("userPrincipalName"))]
    if not computers:
        return None  # Devices, above this, says which devices they have or that it isn't known
    mine = lambda c: p.named(c["User"])  # noqa: E731
    reports = {k: r for k in ("laptop-protection", "software-weaknesses") if (r := p.report(k)) is not None}
    if not reports:
        return None
    result = Part("protection", "Computer protection", reports=tuple(reports))
    notes, unknown, some, wrong = [], False, False, 0

    if report := reports.get("laptop-protection"):
        rows = _rows(_table(report, antivirus.EVERY), mine)
        old = _not_read(p, report)
        if rows:
            result.tables.append(_cut("Antivirus", ANTIVIRUS, rows))
        elif why := report.unavailable:
            notes.append(why)
        elif any(laptops.has_antivirus(d) for d in computers):
            notes.append("Whether antivirus is on isn't known.")
        if others := [d for d in computers if not laptops.has_antivirus(d)]:
            notes.append(f"Intune reports antivirus for Windows only, so it isn't known for {_names(others)}.")
        infected = any(c["Protection"] == laptops.THREAT for c, _ in rows)
        if report.parts and report.parts.get(laptops.THREATS) != laptops.READ and not infected:
            notes.append("Whether a threat was found isn't known.")
        if any(c["Protection"] == laptops.OFF for c, _ in rows):
            notes.append("Another antivirus product may be on instead of Defender. Intune doesn't say, so check there.")
        notes += [f"{x}." for x in old]
        silent = any(c["Protection"] == laptops.SILENT for c, _ in rows)
        unread = report.parts.get(laptops.THREATS) != laptops.READ
        unknown |= bool(old) or not rows or silent or unread or bool(others)
        for cells, flag in rows:
            if cells["Protection"] in antivirus.ATTENTION:
                wrong += 1
                said = f"{cells['Computer']}: {cells['Why'] or cells['Protection']}."
                p.flag(
                    flag or "medium", said, "protection", "Get antivirus on and up to date, and deal with any threat."
                )

    if report := reports.get("software-weaknesses"):
        rows = _rows(_table(report, weak.DEVICES), mine)
        old = _not_read(p, report)
        if rows:
            result.tables.append(_cut("Known weaknesses", WEAKNESSES, rows))
        else:
            notes.append(report.unavailable or "Defender for Endpoint lists none of their computers.")
        listed = {str(c["Device"]).lower() for c, _ in rows}
        unlisted = [d for d in computers if _name(d).lower() not in listed]
        if rows and unlisted:
            notes.append(f"Defender for Endpoint doesn't list {_names(unlisted)}, so weaknesses there aren't known.")
        notes += [f"{x}." for x in old]
        unknown |= bool(old) or bool(unlisted) or any(c["State"] == weak.NOT_KNOWN for c, _ in rows)
        some = any(c["State"] == weak.SOME for c, _ in rows)
        for cells, _ in rows:
            if cells["State"] == weak.FIRST:  # the report's own rule: a critical weakness, or one with a known attack
                wrong += 1
                if attacks := cells["With a known attack"]:
                    said = f"{plural(attacks, 'known weakness', 'known weaknesses')} with a published attack"
                else:
                    said = plural(cells["Critical"], "critical weakness", "critical weaknesses")
                todo = f"Update {weak.update_first(report, cells) or 'it'}."
                p.flag(
                    "high",
                    f"{cells['Device']} has {said}. {todo}",
                    "protection",
                    todo,
                )

    fine = "Has weaknesses to update" if some else NOT_KNOWN if unknown else "No problem found"
    result.summary = f"{plural(wrong, 'thing')} to fix" if wrong else fine
    result.tone = "bad" if wrong else None if some or unknown or len(reports) < 2 else "ok"
    result.empty, result.note = "Nothing is known about their computers.", " ".join(dict.fromkeys(notes))
    return result


@part(25, "policies", "Report-only policies")
def policies_part(p: Person) -> Part | None:
    from .. import ca_in_practice as practice

    if not p.enabled or not p.opens("ca-in-practice"):  # asked first, so that leaving it out says nothing of them
        return None
    policies = p.snap.objects("conditional_access", "ca_policy")
    if policies is not None and not any(x.get("state") == "enabledForReportingButNotEnforced" for x in policies):
        return None  # nothing is being tried out
    report = p.report("ca-in-practice")
    if report is None:
        return None
    result = Part("policies", "Report-only policies", reports=("ca-in-practice",))
    if report.unavailable:
        result.unavailable = report.unavailable
        return result
    if policies is None:
        result.summary, result.empty = NOT_KNOWN, "Conditional Access hasn't been collected yet."
        return result
    # The sign-in log names people as they were called then.
    log = p.snap.objects("sign_ins", "sign_in_policy_person") or []
    names = p.keys | {str(r["user"]).lower() for r in log if r.get("userId") == p.id and r.get("user")}
    mine = lambda c: c["Account"].lower() in names  # noqa: E731
    stopped = _rows(_table(report, practice.WOULD_STOP), mine)
    asked = _rows(_table(report, practice.WOULD_ASK), mine)
    if stopped:
        result.tables.append(
            _cut("Would be stopped by", ("Policy", "Sign-ins", "Apps", "Devices", "Last (UTC)"), stopped)
        )
        result.summary, result.tone = f"{plural(len(stopped), 'policy', 'policies')} would stop them", "warn"
        n = len(stopped)
        which = "A report-only policy" if n == 1 else f"{n} report-only policies"
        said = f"{which} would stop them if {verb(n, 'it was', 'they were')} switched on."
        p.flag("low", said, "policies", "Sort out what would stop them before switching it on.")
    if asked:
        columns = tuple(c for c in ("Policy", "MFA set up", "Sign-ins", "Apps", "Last (UTC)") if c in asked[0][0])
        result.tables.append(_cut("Would be asked for more by", columns, asked))
        result.summary = result.summary or f"{plural(len(asked), 'policy', 'policies')} would ask them for more"
    old = _not_read(p, report)
    if not result.tables:
        result.summary = NOT_KNOWN if old or report.notes else NONE_FOUND
        result.empty = (
            "Nothing at the sign-ins that were counted shows that a report-only policy would stop them or ask them for "
            "more. It says nothing about somebody who hasn't signed in lately."
        )
    result.note = _note(*report.notes, missing=old)
    return result
