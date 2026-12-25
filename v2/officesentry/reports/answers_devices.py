"""What the device and app reports say under their titles (``answers``): one function for each, added to ``ANSWERS``
when this is loaded. The words and helpers that Tenant and licences uses too are here, and imported from here.

A number opens the rows it counts, and anything named opens its own row. What can't open its rows (an app that has
lost its access has none) is named, or said without a number.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence
from datetime import date, timedelta

from .. import azure_view as azure
from .. import enrolment, laptops
from ..app_access import HIGH_RISK_PERMISSIONS
from ..checks.apps import app_risks
from ..checks.software import ATTACK
from ..snapshot import TenantSnapshot
from ..text import verb
from . import (
    agents,
    ai_tools,
    autopilot,
    azure_backup,
    installed_apps,
    intune_policies,
    laptop_protection,
    laptop_replacement,
    software_weaknesses,
    unused_apps,
)
from .answers import ANSWERS, CHECKS, DAYS, NEW, NEW_HERE, Asked, _follow, _joined, _n, _s, _sentence, _with, day
from .data_reports import Answer, Part, Rows, Section
from .matters import GLOBAL_ADMIN, HAS_LEFT, mark
from .views import values_of

FAR = 300  # days: a date further off than this says its year
NAMED = 2  # things a sentence names; more than this are counted


# -- Words ----------------------------------------------------------------------------------------------------------


def on_day(d: date, today: date) -> str:
    """ "14 January", with the year when it could be taken for another one."""
    return day(d) if abs((d - today).days) < FAR else f"{day(d)} {d.year}"


def of_all(n: int, noun: str, many: str | None = None) -> str:
    """ "both computers", "all 12 computers", "the one computer"."""
    many = many or noun + "s"
    return f"the one {noun}" if n == 1 else f"both {many}" if n == 2 else f"all {n:,} {many}"


def none_of(n: int, noun: str, many: str | None = None) -> str:
    """ "none of the 12 apps", "neither app": for two or more."""
    return f"neither {noun}" if n == 2 else f"none of the {n:,} {many or noun + 's'}"


def quoted(name: str) -> str:
    return f"“{name}”"


def cell(section: Section, row: Sequence, column: str) -> str:
    """What a filter calls a cell."""
    return values_of(row[section.columns.index(column)])[0]


def things(
    section: Section,
    rows: Sequence[int],
    column: str,
    count: tuple[str, str],
    where: Rows,
    *,
    quote: bool = False,
    named: bool = True,
) -> list[Part]:
    """The rows at these places, named when there are few and each name is one row's, else counted. ``where`` is what
    opens all of them. ``named`` is False in a copy that's sent, for what somebody at the client named (an app, a
    policy, a server), as that can have a person's name in it."""
    names = Counter(cell(section, r, column) for r in section.rows)
    mine = [cell(section, section.rows[i], column) for i in rows]
    if named and len(mine) <= NAMED and all(name and names[name] == 1 for name in mine):
        said = [quoted(name) if quote else name for name in mine]
        links = [Rows(section.title, {column: name}) for name in mine]
        return _joined([[_s(words, link)] for words, link in zip(said, links, strict=True)])
    return [_s(_n(len(mine), *count), where)]


def gone(names: Collection[str], *, quote: bool = False) -> str:
    """What isn't in a table any more, which no link can open, so never a count: "A", "A and B", "A, B and others"."""
    told = [quoted(n) if quote else n for n in sorted(names, key=str.lower)]
    if len(told) <= NAMED:
        return " and ".join(told)
    return f"{', '.join(told[:NAMED])} and others"


def follow(asked: Asked, extra: dict[str, dict[str, list[str]]] | None = None) -> None:
    """Mark what is new or changed in every table that keeps ids, if the start of the period can be compared."""
    if asked.old:
        _follow(asked, {k for s in asked.old.sections for k in s.keys}, extra)


def since(asked: Asked) -> str:
    return f" since {day(asked.since)}"


def places(section: Section, *moved: str) -> list[int]:
    return [i for i, said in enumerate(section.moved) if set(said) & set(moved)]


def whose(asked: Asked, section: Section, one: str, many: str, tail: str, where: dict) -> tuple[Part, ...]:
    """ "Of the 9 computers that need attention, one belongs to Eilidh Cholmondeley, a Global Administrator." Only when
    it picks a few of them out: ``tail`` has the words for one of them and for several ("needs|need attention")."""
    if not asked.matters or not section.rows:
        return ()
    mark(section, asked.matters, asked.decided)
    listed = [i for i, row in enumerate(section.rows) if _fits(section, row, where)]
    marked = [i for i in listed if section.who[i]]
    if not marked or 2 * len(marked) >= len(listed):
        return ()
    clauses = []
    for value, about, someone, several in (
        (GLOBAL_ADMIN, ", a Global Administrator", "a Global Administrator", "Global Administrators"),
        (HAS_LEFT, ", who has left", "somebody who has left", "people who have left"),
    ):
        if not (at := [i for i in marked if value in section.who[i]]):
            continue
        owners = {section.people[i] for i in at}
        name = asked.matters.names.get(next(iter(owners)), "") if len(owners) == 1 else ""
        belongs = "" if clauses else f" {verb(len(at), 'belongs', 'belong')}"
        rows = Rows(section.title, dict(where), who=(value,))
        clauses.append(
            [
                _s(f"{_n(len(at))}{belongs} to {name or (several if len(owners) > 1 else someone)}", rows),
                _s(about if name else ""),
            ]
        )
    every = _s(f"the {_n(len(listed), one, many)}", Rows(section.title, dict(where)))
    return _sentence(_s("of "), every, _s(f" {tail}, "), _joined(clauses))


def _fits(section: Section, row: Sequence, where: dict) -> bool:
    for column, wanted in where.items():
        if not set(values_of(row[section.columns.index(column)])) & set(
            [wanted] if isinstance(wanted, str) else wanted
        ):
            return False
    return True


# -- Laptop protection ----------------------------------------------------------------------------------------------

SWITCHED_OFF, PROTECTED_AGAIN = "Switched off", "Protected again"


def protection(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    every, found = asked.section(laptop_protection.EVERY), asked.section(laptop_protection.FOUND)
    if every is None or not every.rows:
        return None
    facts = asked.report.facts
    then: tuple[Part, ...] = ()
    if asked.old:
        before = asked.old.facts
        both = [k for k in facts if k in before]
        off = [k for k in both if before[k]["off"] is False and facts[k]["off"] is True]
        well = [
            k
            for k in both
            if before[k]["state"] in laptop_protection.ATTENTION and facts[k]["state"] == laptops.PROTECTED
        ]
        marks = {k: [SWITCHED_OFF] for k in off} | {k: [PROTECTED_AGAIN] for k in well}
        follow(asked, {every.title: marks})
        clauses = []
        if off:
            clauses.append(
                [
                    _s("antivirus has been switched off on "),
                    _s(_n(len(off), "computer"), Rows(every.title, moved=(SWITCHED_OFF,))),
                ]
            )
        if well:
            words = _n(len(well)) if off else _n(len(well), "computer")
            clauses.append(
                [
                    _s(words, Rows(every.title, moved=(PROTECTED_AGAIN,))),
                    _s(f" {verb(len(well), 'is', 'are')} protected again"),
                ]
            )
        then = _sentence(_s(f"since {day(asked.since)}, "), _joined(clauses)) if clauses else ()
    return Answer(_protected_now(asked, every, found), then)


def _protected_now(asked: Asked, every: Section, found: Section | None) -> tuple[Part, ...]:
    if found:
        needing = [r for r in found.rows if cell(found, r, "What happened") in laptop_protection.OPEN]
        if needing:
            on = {cell(found, r, "Computer") for r in needing}
            rows = Rows(found.title, {"What happened": laptop_protection.OPEN})
            left = _s(_n(len(needing), "threat"), rows)
            where = f"{next(iter(on))}" if len(on) == 1 and asked.matters else ""
            where = where or ("one computer" if len(on) == 1 else "more than one computer")
            return _sentence(left, _s(f" still {verb(len(needing), 'needs', 'need')} dealing with, on {where}"))
    wrong = {"Protection": laptop_protection.ATTENTION}
    if said := whose(asked, every, "computer", "computers", "that need attention", wrong):
        return said
    n = len(every.rows)
    if not asked.whole or found is None or any(f["state"] != laptops.PROTECTED for f in asked.report.facts.values()):
        return ()
    macs = next((note.split(" ")[0] for note in asked.report.notes if "covered here" in note), "")
    also = f". The {'one Mac' if macs == '1' else f'{macs} Macs'} can't be checked" if macs else ""
    return _sentence(
        _s(of_all(n, "Windows computer"), Rows(every.title)), _s(f" {verb(n, 'is', 'are')} protected{also}")
    )


# -- Software weaknesses --------------------------------------------------------------------------------------------

NEW_ATTACK, ATTACKED = "New known attack", "With a known attack"
SHARE = 10  # percent: an update that closes less than this isn't where to start


def weaknesses(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    facts = asked.report.facts
    updates, table = asked.section(software_weaknesses.UPDATES), asked.section(software_weaknesses.DEVICES)
    if not facts or facts["total"] is None or updates is None or table is None:
        return None
    then: tuple[Part, ...] = ()
    software = facts["software"]
    if asked.old and asked.old.facts.get("total") is not None:
        before = asked.old.facts["software"]
        fresh = [k for k, s in software.items() if s["attack"] and not before.get(k, {}).get("attack")]
        follow(asked, {updates.title: {k: [NEW_ATTACK] for k in fresh}})
        if fresh and not facts["cut"] and not asked.old.facts["cut"]:
            what = things(
                updates,
                places(updates, NEW_ATTACK),
                "Software",
                ("more piece of software", "more pieces of software"),
                Rows(updates.title, moved=(NEW_ATTACK,)),
            )
            has = verb(len(fresh), "has", "have")
            then = _sentence(_s(f"since {day(asked.since)}, "), what, _s(f" {has} a known attack"))
    if not facts["total"]:
        sure = asked.whole and not facts["cut"] and table.rows
        if not sure or software_weaknesses.NOT_KNOWN in facts["devices"].values():
            return Answer((), then)
        rows = _s(of_all(len(table.rows), "device"), Rows(table.title))
        return Answer(_sentence(_s("Defender found no known weaknesses on "), rows), then)
    # Its numbers rather than "not blank": a device Defender knows nothing of says so there, and isn't one of them.
    counts = {cell(table, r, ATTACKED) for r in table.rows}
    open_to = {ATTACKED: sorted((c for c in counts if c.isdigit() and c != "0"), key=int)}
    attacked = whose(asked, table, "device", "devices", "open to a known attack", open_to)
    best = _best_update(asked, updates)
    return Answer(best or attacked, (attacked if best else ()) or then)


def _best_update(asked: Asked, updates: Section) -> tuple[Part, ...]:
    """ "Updating Windows 11 would close 44% of the known weaknesses."""
    facts = asked.report.facts
    able = [(k, s) for k, s in facts["software"].items() if not s["component"] and f"{ATTACK}|{k}" not in asked.decided]
    if facts["cut"] or not able:
        return ()
    key, most = max(able, key=lambda s: s[1]["fixes"])
    share = most["fixes"] * 100 // facts["total"]
    if share < SHARE or most["name"] not in [cell(updates, r, "Software") for r in updates.rows]:
        return ()
    name = most["name"].removeprefix("Microsoft ")
    of = "every known weakness" if most["fixes"] == facts["total"] else f"{share}% of the known weaknesses"
    return _sentence(
        _s("updating "), _s(name, Rows(updates.title, {"Software": most["name"]})), _s(f" would close {of}")
    )


# -- Installed apps -------------------------------------------------------------------------------------------------


def installed(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    remote, apps = asked.section(installed_apps.REMOTE), asked.section(installed_apps.APPS)
    if remote is None or apps is None or not apps.rows:
        return None
    follow(asked)
    then: tuple[Part, ...] = ()
    if new := places(remote, NEW, NEW_HERE):
        what = things(
            remote, new, "App", ("remote access tool", "remote access tools"), Rows(remote.title, moved=(NEW,))
        )
        then = _sentence(what, _s(f" {verb(len(new), 'has', 'have')} appeared{since(asked)}"))
    n = len(remote.rows)
    if n:
        what = things(remote, range(n), "App", ("app", "apps"), Rows(remote.title))
        return Answer(_sentence(what, _s(f" {verb(n, 'lets', 'let')} someone control a computer from elsewhere")), then)
    if not asked.whole or asked.report.facts["cut"] or len(apps.rows) < 2:
        return Answer((), then)
    rows = _s(none_of(len(apps.rows), "app"), Rows(apps.title))
    return Answer(_sentence(rows, _s(" lets someone control a computer from elsewhere")), then)


# -- Autopilot and enrolment ----------------------------------------------------------------------------------------

STOPS = {
    enrolment.PUSH: "Intune then stops managing every iPhone, iPad and Mac",
    enrolment.APPS: "Intune then can't install or update apps bought through Apple",
    enrolment.ENROLMENT: "New iPhones, iPads and Macs then stop setting themselves up",
}


def enrolling(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    links, table = asked.report.facts.get("apple", []), asked.section(autopilot.APPLE)
    due = [a for a in links if a["invalid"] or (a["days"] is not None and a["days"] <= autopilot.APPLE_NEAR)]
    if table is not None and due:
        # The push certificate matters most: without it every Apple device is lost, not only new ones.
        worst = min(due, key=lambda a: (list(STOPS).index(a["kind"]), a["days"] if a["days"] is not None else -1))
        what = enrolment.APPLE[worst["kind"]]
        rows = Rows(table.title, {"What": what})
        only = sum(a["kind"] == worst["kind"] for a in links) == 1
        if worst["invalid"]:
            state = "is no longer valid, Apple says"
        else:
            state = "ran out" if worst["days"] < 0 else "runs out"
            state += f" on {on_day(worst['ends'], asked.report.generated_at.date())}"
        subject = _s(f"the {what}", rows) if only else _s(f"an {what}")
        stops = STOPS[worst["kind"]]
        if worst["invalid"] or worst["days"] < 0:
            stops = "Renew it before anything else" if worst["kind"] == enrolment.PUSH else "Renew it"
        return Answer(_sentence(subject, _s(f" {state}. {stops}")))
    computers = asked.section(autopilot.COMPUTERS)
    if not asked.whole or computers is None or not computers.rows:
        return None
    if any(cell(computers, r, "State") != enrolment.SET_UP for r in computers.rows):
        return None
    n = len(computers.rows)
    rows = _s(of_all(n, "Autopilot computer"), Rows(computers.title))
    return Answer(_sentence(rows, _s(f" {verb(n, 'has', 'have')} been set up")))


# -- Intune policies ------------------------------------------------------------------------------------------------

ADDED, PAUSED = NEW, "Paused"
POLICY_TABLES = (
    intune_policies.COMPLIANCE,
    intune_policies.PROFILES,  # update rings are in here too, so their own table isn't counted again
    intune_policies.CATALOG,
    intune_policies.APP_PROTECTION,
)


def policies(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    report = asked.report
    if not report.facts:
        return None
    then: tuple[Part, ...] = ()
    tables = [s for title in POLICY_TABLES if (s := asked.section(title)) and s.rows]
    if asked.old and asked.old.facts.get("parts") == report.facts["parts"]:
        then = _policies_since(asked, tables)
    coverage, attention = asked.section(intune_policies.COVERAGE), asked.section(intune_policies.ATTENTION)
    if coverage is None or attention is None:
        return Answer((), then)
    bare = [
        i
        for i, r in enumerate(coverage.rows)
        if coverage.flags[i] and f"platform:{cell(coverage, r, 'Platform')}" not in asked.decided
    ]
    if bare:
        what = things(coverage, bare, "Platform", ("platform", "platforms"), Rows(coverage.title, flagged=True))
        said = _sentence(_s("no compliance policy reaches the "), what, _s(" devices enrolled here"))
        return Answer(said, then)
    idle = [
        i for i, r in enumerate(attention.rows) if cell(attention, r, "What to check") == intune_policies.UNASSIGNED
    ]
    if idle:
        rows = Rows(attention.title, {"What to check": intune_policies.UNASSIGNED})
        what = things(attention, idle, "Policy", ("policy", "policies"), rows, quote=True, named=bool(asked.matters))
        one = len(idle) == 1
        does = "is given to nobody, so it does nothing" if one else "are given to nobody, so they do nothing"
        return Answer(_sentence(what, _s(f" {does}")), then)
    n = sum(len(s.rows) for s in tables)
    if n < 2 or attention.rows or not asked.whole or set(report.facts["parts"].values()) != {"read"}:
        return Answer((), then)
    rows = _s(of_all(n, "policy", "policies"), *(Rows(s.title) for s in tables))
    return Answer(_sentence(rows, _s(" are in use, and every platform here has a compliance policy")), then)


def _policies_since(asked: Asked, tables: list[Section]) -> tuple[Part, ...]:
    running, before = asked.report.facts["running"], asked.old.facts["running"]
    rings = asked.section(intune_policies.RINGS)
    paused = [k for k, on in running.items() if before.get(k) and not on and _is_paused(rings, k)]
    follow(asked, {rings.title: {k: [PAUSED] for k in paused}} if rings else None)
    clauses = []
    if paused:
        what = things(
            rings,
            places(rings, PAUSED),
            "Ring",
            ("update ring", "update rings"),
            Rows(rings.title, moved=(PAUSED,)),
            named=bool(asked.matters),
        )
        clauses.append([*what, _s(f" {verb(len(paused), 'has', 'have')} been paused")])
    with_new = [s for s in tables if _with(s, ADDED)]
    if n := sum(_with(s, ADDED) for s in with_new):
        link = _s(_n(n, "policy", "policies"), *(Rows(s.title, moved=(ADDED,)) for s in with_new))
        clauses.append([link, _s(f" {verb(n, 'has', 'have')} been added")])
    now = {k for s in tables for k in s.keys}
    lost = {
        cell(s, r, s.columns[0])
        for t in POLICY_TABLES
        if (s := asked.then(t))
        for k, r in zip(s.keys, s.rows, strict=True)
        if k not in now
    }
    if lost and asked.matters:
        clauses.append([_s(f"{gone(lost, quote=True)} {verb(len(lost), 'has', 'have')} been removed")])
    return _sentence(_s(f"since {day(asked.since)}, "), _joined(clauses[:2])) if clauses else ()


def _is_paused(rings: Section | None, key: str) -> bool:
    return rings is not None and any(
        k == key and cell(rings, r, "Paused") != "No" for k, r in zip(rings.keys, rings.rows, strict=True)
    )


# -- Laptop replacement plan ----------------------------------------------------------------------------------------

TROUBLE = {  # worst first
    laptops.CRASHING: "keeps crashing",
    laptops.OLD_WINDOWS: "runs a Windows that gets no more updates",
    laptops.HARD_DISK: "still has a hard disk",
    laptops.SLOW: "is slow to start",
    laptops.FULL: "is nearly full",
}


def replacing(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    facts, plan = asked.report.facts, asked.section(laptop_replacement.PLAN)
    if plan is None or not plan.rows:
        return None
    due = [k for k in plan.keys if facts[k]["when"] == laptops.NOW and k not in asked.decided]
    if not due:
        n = len(plan.rows)
        planned = {laptops.NOW, laptops.SOON, laptops.NO_AGE, laptops.UNSEEN}
        if n < 2 or not asked.whole or any(f["when"] in planned for f in facts.values()):
            return None
        rows = _s(none_of(n, "laptop"), Rows(plan.title))
        return Answer(_sentence(rows, _s(" needs replacing in the next 12 months")))
    trouble = lambda k: [words for p, words in TROUBLE.items() if p in facts[k]["problems"]]  # noqa: E731
    first = max(due, key=lambda k: (facts[k]["too_old"], len(trouble(k))))
    if not facts[first]["too_old"] and not trouble(first):
        return None  # they're only old: the page has the list
    said = (["can't run Windows 11"] if facts[first]["too_old"] else []) + trouble(first)
    model = facts[first]["model"].removeprefix("Microsoft ") or "laptop"
    where = Rows(plan.title, {"Laptop": cell(plan, plan.rows[plan.keys.index(first)], "Laptop")})
    if sum(cell(plan, r, "Laptop") == where.where["Laptop"] for r in plan.rows) > 1:
        return None
    if asked.matters:
        owner = asked.matters.names.get(facts[first]["person"] or "", "")
        what = f"{owner}'s {model}" if owner else f"the {model}, {where.where['Laptop']}"
        return Answer(_sentence(_s("start with "), _s(what, where), _s(f": it {' and '.join(said[:2])}")))
    if sum(f["model"] == facts[first]["model"] for f in facts.values()) > 1:
        return None  # which one can't be said without saying whose
    return Answer(_sentence(_s("start with "), _s(f"the {model}", where), _s(f": it {' and '.join(said[:2])}")))


# -- Apps and consents ----------------------------------------------------------------------------------------------

THIRD, REGISTERED = "Third-party apps with access", "App registrations and their credentials"


def apps(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table, registered = asked.section(THIRD), asked.section(REGISTERED)
    risks = app_risks(snap)
    if table is None or registered is None or risks is None or len(risks) != len(table.rows):
        return None
    table.keys = [a["id"] for a in risks]  # its rows are these, in this order
    then: tuple[Part, ...] = ()
    if asked.old:
        old = asked.then(THIRD)
        before = risks if asked.old is asked.report else app_risks(as_of(snap, asked))
        if old is not None and before is not None and len(before) == len(old.rows):
            old.keys = [a["id"] for a in before]
            follow(asked)
            then = _access_since(asked, table, {a["id"]: a["name"] for a in before})
    risky = [i for i, a in enumerate(risks) if a["severity"] == "high" and a["id"] not in asked.decided]
    if risky:
        rows = Rows(table.title, {table.flag_name: "high"})
        everything = sum(a["severity"] == "high" for a in risks) == len(risky)
        if len(risky) <= NAMED or everything:
            what = things(table, risky, "App", ("app", "apps"), rows, named=bool(asked.matters))
            does, them = verb(len(risky), "is", "are"), verb(len(risky), "it", "them")
            return Answer(_sentence(what, _s(f" {does} rated high risk: check who still needs {them}")), then)
        return Answer((), then)
    n = len(risks)
    ending = {cell(registered, r, "Status") for r in registered.rows} & {
        "Expiring soon",
        "One expiring soon",
        "All expired",
    }
    if not asked.whole or n < 2 or any(a["severity"] for a in risks) or ending:
        return Answer((), then)
    more = " is rated risky"
    more += ", and no app's password or certificate is about to run out" if registered.rows else ""
    return Answer(_sentence(_s(none_of(n, "outside app"), Rows(table.title)), _s(more)), then)


def as_of(snap: TenantSnapshot, asked: Asked) -> TenantSnapshot:
    """The client as it was at the start of the period, for a report whose own builder keeps no ids."""
    return TenantSnapshot(snap.conn, snap.tenant, as_of=asked.report.generated_at - timedelta(days=DAYS), whole=True)


def _access_since(asked: Asked, table: Section, before: dict[str, str]) -> tuple[Part, ...]:
    clauses = []
    if new := places(table, NEW, NEW_HERE):
        what = things(
            table,
            new,
            "App",
            ("more app", "more apps"),
            Rows(table.title, moved=(NEW, NEW_HERE)),
            named=bool(asked.matters),
        )
        clauses.append([*what, _s(f" {verb(len(new), 'has', 'have')} been given access")])
    lost = {name for key, name in before.items() if key not in table.keys}
    if lost and asked.matters:
        clauses.append([_s(f"{gone(lost)} no longer {verb(len(lost), 'has', 'have')} any")])
        if not new:
            clauses[-1] = [_s(f"{gone(lost)} no longer {verb(len(lost), 'has', 'have')} access")]
    return _sentence(_s(f"since {day(asked.since)}, "), _joined(clauses)) if clauses else ()


# -- Unused apps ----------------------------------------------------------------------------------------------------

REACHES = (  # what an app can reach by itself, by how its permissions start, the most private first
    ("mail", ("Mail.", "MailboxSettings.", "full_access_as_app")),
    ("files", ("Files.", "Sites.")),
)


def unused(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table = asked.section(unused_apps.APPS)
    if table is None or not table.rows:
        return None
    follow(asked)
    at = table.columns.index("Application permissions")
    left = [i for i, r in enumerate(table.rows) if table.flags[i] == "medium" and table.keys[i] not in asked.decided]
    for reach, starts in REACHES:
        held = {
            p for i in left for p in values_of(table.rows[i][at]) if p in HIGH_RISK_PERMISSIONS and p.startswith(starts)
        }
        found = [i for i in left if held & set(values_of(table.rows[i][at]))]
        rows = Rows(table.title, {"Application permissions": sorted(held)}, flagged=True)
        opened = sum(
            f in ("critical", "high", "medium") and bool(held & set(values_of(r[at])))
            for r, f in zip(table.rows, table.flags, strict=True)
        )
        if found and (len(found) <= NAMED or opened == len(found)):
            what = things(table, found, "App", ("app", "apps"), rows, named=bool(asked.matters))
            havent = verb(len(found), "hasn't", "haven't")
            idle = f" {havent} been used for over {unused_apps.UNUSED_DAYS} days"
            return Answer(_sentence(what, _s(f"{idle}, and can still reach everyone's {reach}")))
    live = [r for r in table.rows if cell(table, r, "Enabled") == "Yes"]
    if len(live) < 2 or not asked.whole or any(cell(table, r, "Activity") in unused_apps.UNUSED for r in live):
        return None
    words = _s(of_all(len(live), "app"), Rows(table.title, {"Enabled": "Yes"}))
    return Answer(
        _sentence(words, _s(f" that can sign in {verb(len(live), 'has', 'have')} been used lately or just added"))
    )


# -- AI agents ------------------------------------------------------------------------------------------------------


def ai_agents(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table = asked.section(agents.AGENTS)
    if table is None or not table.rows:
        return None
    follow(asked)
    then: tuple[Part, ...] = ()
    if new := places(table, NEW):
        what = things(
            table,
            new,
            "Agent",
            ("agent", "agents"),
            Rows(table.title, moved=(NEW,)),
            quote=True,
            named=bool(asked.matters),
        )
        then = _sentence(what, _s(f" {verb(len(new), 'has', 'have')} been added{since(asked)}"))
    if held := [i for i, r in enumerate(table.rows) if cell(table, r, "Admin roles")]:
        what = things(
            table,
            held,
            "Agent",
            ("agent", "agents"),
            Rows(table.title, some=("Admin roles",)),
            quote=True,
            named=bool(asked.matters),
        )
        roles = values_of(table.rows[held[0]][table.columns.index("Admin roles")])
        role = f"has the {roles[0]} role" if len(held) == len(roles) == 1 else "has an admin role"
        return Answer(_sentence(what, _s(f" {role if len(held) == 1 else 'have admin roles'}")), then)
    if not asked.whole or asked.report.facts["unread"] or any(table.flags) or len(table.rows) < 2:
        return Answer((), then)
    rows = _s(none_of(len(table.rows), "agent"), Rows(table.title))
    return Answer(_sentence(rows, _s(" has an admin role, or can reach mail or files by itself")), then)


# -- AI tools ---------------------------------------------------------------------------------------------------------


def ai_reach(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """Which AI tools can reach the client's data. A tool's name is its maker's, so a copy that's sent has it too."""
    table = asked.section(ai_tools.TOOLS)
    if table is None:
        return None
    follow(asked)
    then: tuple[Part, ...] = ()
    if new := places(table, NEW):
        what = things(table, new, "Tool", ("AI tool", "AI tools"), Rows(table.title, moved=(NEW,)))
        then = _sentence(what, _s(f" {verb(len(new), 'has', 'have')} appeared{since(asked)}"))
    reach = [i for i, r in enumerate(table.rows) if cell(table, r, "Access") == ai_tools.DATA]
    if not reach:
        if (
            not asked.whole
            or asked.report.facts["unread"]
            or asked.report.facts["state"] not in ("read", "unavailable")
        ):
            return Answer((), then)
        said = "No AI tool Office Sentry recognises can reach the organisation's data"
        if not table.rows:
            said += ". It can't see one used in a browser without connecting an account"
        return Answer(_sentence(_s(said)), then)
    what = things(table, reach, "Tool", ("AI tool", "AI tools"), Rows(table.title, {"Access": ai_tools.DATA}))
    left = [i for i in reach if cell(table, table.rows[i], "Decision") != ai_tools.ALLOWED]
    if len(left) == len(reach):
        tail = _s(f", and {verb(len(left), 'is', 'are')}n't marked as allowed")
        return Answer(_sentence(what, _s(" can reach the organisation's data"), tail), then)
    if not left:
        return Answer(
            _sentence(
                what, _s(f" can reach the organisation's data, and {verb(len(reach), 'is', 'are')} marked as allowed")
            ),
            then,
        )
    where = Rows(table.title, {"Access": ai_tools.DATA, "Decision": [ai_tools.UNDECIDED, ai_tools.MORE]})
    others = things(table, left, "Tool", ("of them", "of them"), where)
    isnt = f" {verb(len(left), 'is', 'are')}n't marked as allowed"
    return Answer(_sentence(what, _s(" can reach the organisation's data. "), others, _s(isnt)), then)


# -- Azure servers and backup ---------------------------------------------------------------------------------------

STOPPED = "Backup stopped"


def backups(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    table = asked.section(azure_backup.SERVERS)
    if table is None or not table.rows:
        return None
    state = lambda s: {k: cell(s, r, "Backup") for k, r in zip(s.keys, s.rows, strict=True)}  # noqa: E731
    now, then = state(table), ()
    if asked.old and (old := asked.then(table.title)):
        before = state(old)
        stopped = [k for k, v in now.items() if v in azure.BAD_BACKUP and before.get(k) == azure.BACKED_UP]
        follow(asked, {table.title: {k: [STOPPED] for k in stopped}})
        if stopped:
            what = things(
                table,
                places(table, STOPPED),
                "Server",
                ("server", "servers"),
                Rows(table.title, moved=(STOPPED,)),
                named=bool(asked.matters),
            )
            does = verb(len(stopped), "has", "have")
            then = _sentence(_s(f"since {day(asked.since)}, "), what, _s(f" {does} stopped being backed up"))
    none = (azure.NONE, azure.INSIDE_ONLY)
    bare = [i for i, k in enumerate(table.keys) if now[k] in none]
    left = [i for i in bare if table.keys[i] not in asked.decided]
    if left and (len(left) == len(bare) or len(left) <= NAMED):
        what = things(
            table,
            left,
            "Server",
            ("server", "servers"),
            Rows(table.title, {"Backup": list(none)}),
            named=bool(asked.matters),
        )
        return Answer(_sentence(what, _s(f" {verb(len(left), 'has', 'have')} no backup in Azure")), then)
    if asked.whole and len(now) > 1 and set(now.values()) == {azure.BACKED_UP}:
        rows = _s(of_all(len(now), "server"), Rows(table.title))
        return Answer(_sentence(rows, _s(" have a working backup")), then)
    return Answer((), then)


ANSWERS |= {
    "laptop-protection": protection,
    "software-weaknesses": weaknesses,
    "installed-apps": installed,
    "autopilot": enrolling,
    "intune-policies": policies,
    "laptop-replacement": replacing,
    "apps": apps,
    "unused-apps": unused,
    "agents": ai_agents,
    "ai-tools": ai_reach,
    "azure-backup": backups,
}
CHECKS |= {
    "laptop-protection": ("antivirus_on",),
    "software-weaknesses": ("software_attacks",),
    "intune-policies": ("intune_compliance_coverage",),
    "laptop-replacement": ("supported_windows",),
    "apps": ("risky_app_permissions",),
    "unused-apps": ("risky_app_permissions",),
    "azure-backup": ("azure_server_backup",),
}
