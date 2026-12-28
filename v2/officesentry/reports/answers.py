"""What a report says: a sentence or two under its title, in place of the line that describes it.

The first says what matters now, the second what changed since the start of the period (``DAYS``). A report has one
when it's in ``ANSWERS``; the rest keep their description, and so does any report whose data can't support a sentence.

Every number in a sentence opens the rows it counts, so what is counted here is marked on the rows as well
(``Section.who`` and ``Section.moved``), and a filter on those is where the number leads. The rules the words follow:

* Only what the stored values prove. Something not known then and known now isn't a change, and a row that has gone
  from a table isn't fixed until the full list says so.
* "Because" is for arithmetic only.
* Nothing about the change when the start of the period can't be compared (``month_changes.then``).
* When nothing is wrong, what was checked, and only if all of it was read.
* Nothing from a report the reader can't open (``matters``), and never leading with what somebody has already decided.

``build`` is ``data_reports.build`` with the answer, for whatever shows a report on its own: its page, its downloads,
an email or the API. What changed, the reports across clients and the pages about one person never ask, so they don't
pay for it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from ..coverage import BREAK_GLASS_NAME
from ..devices import NO_SYNC_DAYS
from ..findings import is_snoozed
from ..snapshot import TenantSnapshot
from ..text import verb
from . import data_reports, month_changes
from .data_reports import REPORTS, Answer, DataReport, Opens, Part, Rows, Section
from .identity_reports import GAP_TEXT, SCORE_CHANGES, SCORE_MOVES, _privileged_names, _roles
from .matters import GLOBAL_ADMIN, HAS_LEFT, Matters, mark, of
from .views import CHANGED

DAYS = month_changes.DEFAULT_DAYS

# What happened to a row since the start of the period, as the Filter menu says it.
NEW = "New"  # it wasn't there at all
NEW_HERE = "New here"  # it was, but not on this table
FIXED = "Fixed"
SET_UP = "Set up MFA"
NOW_ASKED = "Now asked for MFA"
NOT_ASKED = "No longer asked for MFA"

LONG = 135  # an answer much longer than this is a paragraph
LONG_NAME = 70  # a control's name longer than this would be the whole sentence


@dataclass
class Asked:
    """What a report's sentence is made from."""

    report: DataReport
    old: DataReport | None  # the same report at ``since``, or None when they can't be compared
    since: date
    matters: Matters | None  # None when the sentence leaves the client's people out: a copy that's sent
    decided: dict[str, str]  # what somebody accepted, put off or handed on, by id: ``ACCEPTED`` or ""
    whole: bool  # everything it's made from was read
    opens: Opens | None  # which reports the reader can open, for a sentence that joins two; None for a copy that's sent

    def section(self, title: str) -> Section | None:
        return next((s for s in self.report.sections if s.title == title), None)

    def then(self, title: str) -> Section | None:
        return next((s for s in self.old.sections if s.title == title), None) if self.old else None


def day(d: date) -> str:
    return f"{d.day} {d:%B}"


def _s(text: str, *rows: Rows) -> Part:
    return Part(text, rows)


def _joined(parts: list[list[Part]]) -> list[Part]:
    """Clauses as a list in words: "a, b and c"."""
    out: list[Part] = []
    for i, clause in enumerate(parts):
        if i:
            out.append(_s(" and " if i == len(parts) - 1 else ", "))
        out += clause
    return out


def _sentence(*parts: Part | list[Part]) -> tuple[Part, ...]:
    """Parts as one sentence, plain words run together: it ends with a full stop and starts with a capital."""
    flat = [p for part in parts for p in (part if isinstance(part, list) else [part]) if p.text]
    out: list[Part] = []
    for p in [*flat, _s(".")]:
        if out and not p.rows and not out[-1].rows:
            out[-1] = _s(out[-1].text + p.text)
        else:
            out.append(p)
    first = out[0]
    out[0] = Part(first.text[:1].upper() + first.text[1:], first.rows)
    return tuple(out)


def _n(n: int, noun: str = "", many: str | None = None) -> str:
    """A count in a sentence: "one", "one device", "3 devices"."""
    if not noun:
        return "one" if n == 1 else f"{n:,}"
    return f"one {noun}" if n == 1 else f"{n:,} {many or noun + 's'}"


# -- What happened to each row ------------------------------------------------------------------------


def _follow(asked: Asked, known: set, extra: dict[str, dict[str, list[str]]] | None = None) -> None:
    """Mark each row of the tables that keep an id for each with what happened to it: new to the client (its id isn't
    in ``known``), new to its table, or changed, with what the cells that changed said then. ``extra`` adds what only
    this report can tell, by table and id."""
    for section in asked.report.sections:
        old = asked.then(section.title)
        ids = month_changes._ids(section)
        if not section.rows or not ids or not section.compare:
            continue
        before = month_changes._ids(old)
        if before is None:
            continue
        half_read = old is not None and old.unread != section.unread
        diff = month_changes.compare_sections(old, section)
        changed = {id(c.row): c.diffs for c in diff.changes if c.kind == "changed"}
        columns = {name: i for i, name in enumerate(section.columns)}
        then, more = set(before), (extra or {}).get(section.title, {})
        section.moved, section.was = [], []
        section.since = f"{asked.since.day} {asked.since:%b}"
        for key, row in zip(ids, section.rows, strict=True):
            said = list(more.get(key, ()))
            if key not in then and not half_read and None not in said:
                said.append(NEW if key not in known else NEW_HERE)
            diffs = changed.get(id(row), [])
            if diffs:
                said.append(CHANGED)
            section.moved.append(tuple(v for v in said if v))
            section.was.append({columns[c]: was for c, was, _now in diffs})


def _with(section: Section, *values: str) -> int:
    return sum(bool(set(v) & set(values)) for v in section.moved)


# -- Devices ------------------------------------------------------------------------------------------

ATTENTION, MANAGED = "Needs attention", "Managed devices"
KNOWN = ("compliant", "noncompliant", "inGracePeriod")  # what Intune says when it knows


def _learned(then: dict, now: dict) -> bool:
    """Whether a device is only listed because Intune says something now that it didn't say then."""
    return (then["compliance"] not in KNOWN and now["compliance"] == "noncompliant") or (
        then["encrypted"] is None and now["encrypted"] is False
    )


def _put_right(then: dict, now: dict) -> bool:
    """Whether what was wrong with a device that's off the list is known to be right, not just no longer known."""
    return (then["compliance"] != "noncompliant" or now["compliance"] == "compliant") and (
        then["encrypted"] is not False or now["encrypted"] is True
    )


def devices(asked: Asked) -> Answer | None:
    attention, managed = asked.section(ATTENTION), asked.section(MANAGED)
    if attention is None or managed is None or not managed.rows:
        return None  # no Intune: only Entra ID's records, which say nothing about how a device is
    facts, n = asked.report.facts, len(attention.rows)
    old = asked.then(ATTENTION)
    then: list[Part] = []
    if old is not None and old.unread == attention.unread:
        before, was, on_it = asked.old.facts, set(old.keys), set(attention.keys)
        fixed = {k for k in was - on_it if k in facts and k in before and _put_right(before[k], facts[k])}
        learned = {k for k in on_it - was if k in before and _learned(before[k], facts[k])}
        entra = {k for s in asked.old.sections for k in s.keys}
        _follow(
            asked,
            set(before) | entra,
            {MANAGED: {k: [FIXED] for k in fixed}, ATTENTION: {k: [None] for k in learned}},
        )
        enrolled, more = _with(attention, NEW), _with(attention, NEW, NEW_HERE)
        then = _devices_since(asked.since, n, more, enrolled, len(fixed), was == on_it)
    elif old is not None:
        _follow(asked, set(asked.old.facts) | {k for s in asked.old.sections for k in s.keys})
    if asked.matters:
        for section in (attention, managed):
            mark(section, asked.matters, asked.decided if section is attention else ())
    if n:
        return Answer(_whose(asked, attention), tuple(then))
    return Answer(_all_well(facts) if asked.whole else (), tuple(then))


def _whose(asked: Asked, section: Section) -> tuple[Part, ...]:
    """ "Of the 23 devices that need attention, 2 belong to Global Administrators and one to Dylan Lindqvist, who
    has left." Or how many there are, when nobody who matters stands out."""
    total = len(asked.section(MANAGED).rows)
    if total == 1:
        return _sentence(_s("the one managed device needs attention"))
    needs = f" {verb(len(section.rows), 'needs', 'need')} attention"
    found: dict[str, list[str]] = {}
    for who, person in zip(section.who, section.people, strict=False):
        for value in who:
            found.setdefault(value, []).append(person)
    clauses = []
    for value, about, many in (
        (GLOBAL_ADMIN, ", a Global Administrator", "Global Administrators"),
        (HAS_LEFT, ", who has left", "people who have left"),
    ):
        if not (owners := found.get(value)):
            continue
        name = asked.matters.names.get(owners[0], "")
        named = name if len(set(owners)) == 1 else ""
        belongs = "" if clauses else f" {verb(len(owners), 'belongs', 'belong')}"
        words = f"{_n(len(owners))}{belongs} to {named or many}"
        clauses.append([_s(words, Rows(section.title, who=(value,))), _s(about if named else "")])
    if not clauses:
        return _sentence(_s(f"{_n(len(section.rows))} of the {total:,} devices", Rows(section.title)), _s(needs))
    every = _s(f"the {len(section.rows):,} devices", Rows(section.title))
    return _sentence(_s("of "), every, _s(" that need attention, "), _joined(clauses))


def _devices_since(since: date, n: int, more: int, enrolled: int, fixed: int, same: bool) -> list[Part]:
    listed = Rows(ATTENTION, moved=(NEW, NEW_HERE))
    right = Rows(MANAGED, moved=(FIXED,))
    if same:
        none = "it hasn't" if n == 1 else "neither has" if n == 2 else "none of them has"
        return list(_sentence(_s(f"{none} been fixed since {day(since)}"))) if n else []
    clauses = []
    if more and more == enrolled:
        clauses.append([_s(_n(more, "newly enrolled device"), listed), _s(f" {verb(more, 'needs', 'need')} attention")])
    elif more:
        clauses.append([_s(_n(more, "more device"), listed), _s(f" {verb(more, 'needs', 'need')} attention")])
    if fixed:
        words = _n(fixed) if clauses or n else _n(fixed, "device")
        clauses.append([_s(f"{words} {verb(fixed, 'has', 'have')} been fixed", right)])
    return list(_sentence(_s(f"since {day(since)}, "), _joined(clauses))) if clauses else []


def _all_well(facts: dict) -> tuple[Part, ...]:
    """ "All 18 devices are compliant and checking in, and all 17 computers are encrypted." Nothing unless every one
    is: a device in its grace period isn't on the list, and isn't compliant either."""
    every = list(facts.values())
    computers = [d for d in every if d["computer"]]
    if not all(d["compliance"] == "compliant" and d["days"] is not None and d["days"] <= NO_SYNC_DAYS for d in every):
        return ()
    if not all(d["encrypted"] is True for d in computers):
        return ()
    n, c = len(every), len(computers)
    rows = Rows(MANAGED)
    if n == 1:
        what = "computer is compliant, encrypted" if c else "device is compliant"
        return _sentence(_s(f"the one managed {what} and checking in"))
    count = f"{'both' if n == 2 else f'all {n:,}'} "
    if c == n:
        return _sentence(_s(f"{count}computers", rows), _s(" are compliant, encrypted and checking in"))
    said = [_s(f"{count}devices", rows), _s(" are compliant and checking in")]
    if c:
        them = "the one computer is" if c == 1 else f"{'both' if c == 2 else f'all {c:,}'} computers are"
        said.append(_s(f", and {them} encrypted"))
    return _sentence(said)


# -- MFA coverage -------------------------------------------------------------------------------------

GAPS, PROTECTED, GUESTS = "Accounts with a gap", "Protected accounts", "Guests"
OPEN = ("none", "not_required")  # a password alone gets in
OPEN_ROWS = [GAP_TEXT["none"][0], GAP_TEXT["not_required"][0], "Not required"]


def mfa(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    facts = asked.report.facts
    members = facts.get("members") or {}
    if not members:
        return None
    then = _mfa_since(asked) if asked.old else []
    return Answer(_mfa_now(asked, members, facts["guests"], snap), tuple(then))


def _mfa_now(asked: Asked, members: dict, guests: dict, snap: TenantSnapshot) -> tuple[Part, ...]:
    n = len(members)
    by_kind = {k: {i for i, c in members.items() if c.kind == k} for k in (*GAP_TEXT, "protected")}
    if by_kind["unknown"]:
        return ()  # "Not checked" is on the page, with why
    open_ = by_kind["none"] | by_kind["not_required"]
    spare = {i for i in open_ if BREAK_GLASS_NAME.search(members[i].name) or i in asked.decided}
    gap = lambda kinds: Rows(GAPS, {"Gap": kinds})  # noqa: E731

    def admins(ids: set, kinds: list[str]) -> list[Part]:
        count = sum(members[i].admin for i in ids)
        if not count:
            return []
        held = [p for p in (_roles(snap) or {}).values() if p["privileged"]]
        rows = Rows(GAPS, {"Admin roles": _privileged_names(held, eligible=True), "Gap": kinds})
        if count == len(ids):
            return [_s(", " + ("an admin's" if count == 1 else "all of them admins"))]
        return [_s(", "), _s(f"{_n(count)} of them {verb(count, 'an admin', 'admins')}", rows)]

    if open_ - spare:
        k = len(open_)
        what = f"all {n:,} accounts" if k == n > 1 else f"{_n(k)} of the {n:,} accounts" if n > 1 else "the one account"
        return _sentence(_s("a password alone still gets into "), _s(what, gap(OPEN_ROWS)), admins(open_, OPEN_ROWS))

    unasked = [i for i, required in guests.items() if required is False]
    everyone = "everyone" if all(r is not None for r in guests.values()) else "every member"
    but: list[list[Part]] = []
    if spare:
        only = next(iter(spare))
        name = members[only].name if len(spare) == 1 and asked.matters else ""
        if name and BREAK_GLASS_NAME.search(name) and not name.lower().endswith("account"):
            name = f"the {name} account"
        but.append([_s(name or _n(len(spare), "account"), gap(OPEN_ROWS))])
    if unasked:
        but.append([_s(_n(len(unasked), "guest"), Rows(GUESTS, {"Required by": "Nothing"}))])
    waiting, wrong = by_kind["not_registered"], by_kind["wrong_method"]
    if waiting or wrong:
        kind = "not_registered" if waiting else "wrong_method"
        late, title = by_kind[kind], GAP_TEXT[kind][0]
        said = [_s(everyone)] + ([_s(" except "), *_joined(but)] if but else [])
        # Out of those it asks: an account left out just before hasn't set it up either.
        rest, other = n - len(spare), "other " if spare else ""
        whom = f"{_n(len(late))} of the {other}{rest:,} accounts" if rest > 1 else f"the one {other}account"
        todo = f"{verb(len(late), 'has', 'have')}n't set it up" if waiting else "can't use the kind it asks for"
        return _sentence(
            said, _s(" is asked for MFA, but "), _s(whom, gap([title])), _s(f" {todo}"), admins(late, [title])
        )
    if not asked.whole:
        return ()
    if not but:
        if n == 1:
            return _sentence(_s("the one account has set up MFA and is asked for it"))
        both = "both" if n == 2 else f"all {n:,}"
        return _sentence(_s(f"{both} accounts", Rows(PROTECTED)), _s(" have set up MFA and are asked for it"))
    if spare and len(spare) == 1:  # a name says what an account is for, not that somebody left it out on purpose
        why = "an accepted risk" if asked.decided.get(only) == ACCEPTED else "which looks like the emergency account"
        if only not in asked.decided or asked.decided[only] == ACCEPTED:
            but[0].append(_s(f", {why}" + ("," if len(but) > 1 else "")))
    return _sentence(_s(f"{everyone} is asked for MFA except "), _joined(but))


def _mfa_since(asked: Asked) -> list[Part]:
    """What changed for the people here, most important first and two things at most."""
    now, before = asked.report.facts["members"], asked.old.facts.get("members") or {}
    known = asked.old.facts["known"]
    both = [i for i in now if i in before]
    marks: dict[str, list[str]] = {}
    for i in both:
        was, stands = before[i], now[i]
        if was.required is True and stands.required is False:
            marks.setdefault(i, []).append(NOT_ASKED)
        if was.required is False and stands.required is True:
            marks.setdefault(i, []).append(NOW_ASKED)
        if was.registered is False and stands.registered is True:
            marks.setdefault(i, []).append(SET_UP)
    _follow(asked, known, {GAPS: marks, PROTECTED: marks})
    gaps, protected = asked.section(GAPS), asked.section(PROTECTED)

    def where(*values: str, **more) -> list[Rows]:
        return [Rows(s.title, moved=values, **more) for s in (gaps, protected) if _with(s, *values)]

    counted = {v: sum(v in found for found in marks.values()) for v in (NOT_ASKED, NOW_ASKED, SET_UP)}
    clauses = []
    if n := counted[NOT_ASKED]:
        clauses.append([_s(_n(n, "person", "people"), *where(NOT_ASKED)), _s(" stopped being asked for MFA")])
    if n := counted[NOW_ASKED]:
        more = _s(_n(n, "more person", "more people"), *where(NOW_ASKED))
        clauses.append([more, _s(f" {verb(n, 'is', 'are')} asked for MFA")])
    if n := counted[SET_UP]:
        clauses.append([_s(_n(n, "person", "people"), *where(SET_UP)), _s(" set up MFA")])
    without = [i for i, c in now.items() if i not in known and c.registered is False]
    if without:
        n = len(without)
        rows = Rows(GAPS, {"MFA set up": "No"}, moved=(NEW,))
        clauses.append([_s(_n(n, "new account"), rows), _s(f" {verb(n, 'has', 'have')}n't")])
        if not counted[SET_UP]:
            clauses[-1][-1] = _s(f" {verb(n, 'has', 'have')}n't set up MFA")
    if clauses:
        return list(_sentence(_s(f"since {day(asked.since)}, "), _joined(clauses[:2])))
    late = {i for i, c in now.items() if c.kind == "not_registered"}
    still = {i for i in late if i in before and before[i].registered is False}
    if late and still == late:
        same = "it hadn't" if len(late) == 1 else "neither had" if len(late) == 2 else "none of them had"
        return list(_sentence(_s(f"{same} on {day(asked.since)} either")))
    return []


# -- Secure Score trend -------------------------------------------------------------------------------


def secure_score(asked: Asked) -> Answer | None:
    """Why the score moved, by what each control's points did between the two days the report compares."""
    facts = asked.report.facts
    if "moves" not in facts:
        return None
    moves, now, then, since = facts["moves"], facts["pct"], facts["pct_then"], facts["since"]
    if then is None or moves.since != since:
        return Answer(_most_to_gain(asked))
    kinds = {k: [m for m in moves.controls if m.kind == k] for k in SCORE_MOVES}
    clauses = {k: _score_clause(asked, k, found) for k, found in kinds.items() if found}
    if now == then:
        if not clauses:
            return Answer(_most_to_gain(asked))
        moved = [clauses[k] for k in ("gained", "lost", "joined", "added", "retired") if k in clauses][:2]
        return Answer(_sentence(_s(f"no change since {day(since)}: "), _joined(moved)), _most_to_gain(asked))
    fell = now < then
    way = _s(f"{'down' if fell else 'up'} from {then:g}% to {now:g}% since {day(since)}")
    effect = _score_effects(moves, kinds, then)
    helped = [k for k in effect if effect[k] and (effect[k] < 0) == fell]
    if not helped:
        return Answer(_sentence(way), _most_to_gain(asked))
    main = max(helped, key=lambda k: abs(effect[k]))
    # "Because" only when the controls account for the points: Microsoft may have counted something it doesn't list.
    first = _sentence(way, _s(", because " if moves.whole else ", and "), clauses.pop(main))
    if main == "added" and moves.possible and moves.earned >= 0 and not kinds["lost"] and not kinds["joined"]:
        up = f"the total possible went up by {moves.possible:g}"
        earned = f": the client earned {moves.earned:g} more, but {up}" if moves.earned else f", but {up}"
        return Answer(first, _sentence(_s(f"no control lost points{earned}")))
    rest = [clauses[k] for k in ("lost", "joined", "gained", "added", "retired") if k in clauses][:2]
    more = _sentence(_joined(rest)) if rest else () if fell else _most_to_gain(asked)
    if not rest and len(Answer(first, more).text) > LONG:
        more = ()  # where to look next is worth a line, but not a third one
    return Answer(first, more)


def _score_clause(asked: Asked, kind: str, moves: list) -> list[Part]:
    n = len(moves)
    rows = Rows(SCORE_CHANGES, {"What happened": SCORE_MOVES[kind]})
    if kind == "added":
        return [_s("Microsoft started counting "), _s(_n(n, "more control"), rows)]
    if kind == "retired":
        return [_s("Microsoft stopped counting "), _s(_n(n, "control"), rows)]
    if kind == "joined":
        return [
            _s(_n(n, "control"), rows),
            _s(f" now {verb(n, 'counts', 'count')} more computers, some not set up yet"),
        ]
    title = asked.report.facts["titles"][moves[0].name] if n == 1 and asked.matters else ""
    what = f"“{title}”" if title and len(title) <= LONG_NAME else _n(n, "control")
    return [_s(what, rows), _s(f" {'gained' if kind == 'gained' else 'lost'} points")]


def _score_effects(moves, kinds: dict[str, list], then: float) -> dict[str, float]:
    """Roughly what each reason did to the score, in points. A control Microsoft adds is worth what it earned, less what
    it would have had to earn to leave the score where it was."""
    effect = {k: sum(m.change for m in found) for k, found in kinds.items() if k not in ("added", "retired")}
    if moves.possible:
        kind = "added" if moves.possible > 0 else "retired"
        if kinds[kind]:
            effect[kind] = sum(m.change for m in kinds[kind]) - then / 100 * moves.possible
    return effect


def _most_to_gain(asked: Asked) -> tuple[Part, ...]:
    if not (most := asked.report.facts.get("most")):
        return ()
    title, points, ties = most
    table = "Where the points are"
    if ties > 1:
        where = _s(f"{ties} controls", Rows(table, {"Points available": f"{points:g}"}))
        return _sentence(
            _s(f"the biggest gains left are {points:g} {verb(points, 'point', 'points')} each, from "), where
        )
    elif asked.matters and len(title) <= LONG_NAME:
        where = _s(f"“{title}”", Rows(table, {"Control": title}))
    else:
        where = _s("one control", Rows(table, {"Control": title}))
    return _sentence(_s(f"the biggest gain left is {points:g} {verb(points, 'point', 'points')}, from "), where)


ANSWERS: dict[str, Callable] = {
    "devices": lambda asked, snap: devices(asked),
    "mfa": mfa,
    "secure-score": lambda asked, snap: secure_score(asked),
}


# -- Adding it to a report ----------------------------------------------------------------------------


# The checks whose findings are about what each report's first sentence is.
CHECKS = {
    "devices": ("device_compliance", "device_encryption", "supported_windows", "device_checkin", "bitlocker_keys"),
    "mfa": ("admin_mfa", "users_mfa_registered", "admins_ca_mfa"),
}


ACCEPTED = "accepted"


def _decided(conn, tenant_id: int, checks: tuple[str, ...], now: datetime) -> dict[str, str]:
    """What every open finding of these checks about has been accepted, put off or handed on, by its id: ``ACCEPTED``
    when all of them are accepted risks."""
    at = now.strftime(month_changes.ISO)
    found: dict[str, list[str | None]] = {}
    if not checks:
        return {}
    for f in conn.execute(
        "SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL"
        f" AND rule_key IN ({','.join('?' * len(checks))})",
        (tenant_id, *checks),
    ):
        accepted = bool(f["accepted_at"]) and (f["accepted_until"] is None or f["accepted_until"] > at)
        settled = ACCEPTED if accepted else "" if is_snoozed(f, now) or f["handed_to"] is not None else None
        found.setdefault(f["object_id"], []).append(settled)
    return {i: min(how, key=len) for i, how in found.items() if None not in how}


def add(
    report: DataReport,
    conn,
    tenant,
    snap: TenantSnapshot,
    *,
    opens: Opens | None,
    today: bool = True,
    compared: bool = True,
) -> None:
    """Give a report its sentence, and mark its rows with who matters and what changed. ``snap`` is what it was built
    from. ``opens`` says which reports whoever is reading can open; without one, as for a copy that's sent, the
    sentence names nobody and says only what the report itself holds. ``today`` is False for a past day: what has been
    decided is only known as it stands now. Without ``compared`` the report isn't read as it was at the start of the
    period, for a caller that only wants the first sentence."""
    if report.key not in ANSWERS or report.unavailable:
        return
    since = report.generated_at - timedelta(days=DAYS)
    try:
        old, _why = month_changes.then(conn, tenant, report, since, snap) if compared else (None, "")
        sources = REPORTS[report.key][2]
        whole = all((run := snap.runs.get(c)) and run["status"] == "succeeded" for c in sources)
        asked = Asked(
            report,
            old,
            since.date(),
            of(snap, report.generated_at, opens) if opens else None,
            _decided(conn, tenant["id"], CHECKS.get(report.key, ()), datetime.now(UTC))
            if opens and today and opens("findings")
            else {},
            whole,
            opens,
        )
        report.answer = ANSWERS[report.key](asked, snap) or None
    except Exception:  # a sentence that can't be made mustn't take the report's page with it
        logging.getLogger(__name__).exception("The answer of report %s failed", report.key)
        report.answer = None


def build(
    conn, tenant, key: str, now: datetime | None = None, *, as_of=None, opens: Opens | None = None, parts=False
) -> DataReport:
    """One report with its answer. ``opens`` is what the member of staff reading it can open; without it, the report is
    for a copy that's sent, so it holds what everybody who gets it may have and its sentence names nobody. With
    ``parts`` the reports shown on its page come with it (``data_reports.build_joined``)."""
    snap = TenantSnapshot(conn, tenant, as_of=as_of)
    make = data_reports.build_joined if parts else data_reports.build
    report = make(conn, tenant, key, now, as_of=as_of, snap=snap, opens=opens or data_reports.emailed)
    add(report, conn, tenant, snap, opens=opens, today=as_of is None)
    return report
