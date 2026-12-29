"""What changed at a client, each thing said once.

``changes.all_changes`` lists changes report by report, so one new starter is an account, a licence and a laptop. Here
they're put together:

* ``things``: the changes by the person, device, policy, app or group they're about;
* ``days``: the same changes by the day each came;
* ``sentences``: the few that matter in words, most important first, for a list of clients, the weekly email and the
  month's review. The rest are one counted line, so nothing is hidden.

Changes are put together on Microsoft's id and never on a name: two people can share one. Nothing here is added, dropped
or counted twice, so the number of changes stays what the list of them says. How many things they're about is a second
figure with words of its own.

Every number in a sentence counts things, and opens exactly those: a sentence's ``key`` is what the client's What
changed page takes as ``?only=``, and ``chosen`` picks them for both. Whoever asks passes only the changes the reader
may see (``month_changes.only``, ``narrowed``).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from datetime import date
from functools import cached_property

from .. import changes as c
from .. import closing, state_history
from ..changes import Change
from ..formatting import local
from ..text import listed, plural, verb

SEVERE = ("critical", "high")
NAMED = 2  # as many as this are named in a sentence, and more are counted
MOST = 3  # subjects a client's line covers before the rest are counted
REST = "rest"  # the key of that count, followed by what was said before it

Opens = Callable[[str], bool]


# -- By what they're about ----------------------------------------------------------------------------


@dataclass
class Thing:
    """One person, device, policy, app or group, and what changed about it."""

    about: str
    name: str
    changes: list[Change] = field(default_factory=list)

    @cached_property  # asked for each sentence there could be, once all its changes are in
    def acts(self) -> set[str]:
        return {ch.act for ch in self.changes if ch.act}

    @property
    def kind(self) -> str:
        """added or removed when that's all that happened to it, else changed."""
        kinds = {ch.kind for ch in self.changes}
        return kinds.pop() if len(kinds) == 1 else "changed"


def things(changes: Iterable[Change]) -> list[Thing]:
    """The changes by what they're about, in the order the first of each came. A device goes with the person it belongs
    to when something of theirs changed too, and what an admin did goes with what it was done to."""
    changes = list(changes)
    theirs = {ch.about for ch in changes if ch.about and not ch.owner}
    out: dict[str, Thing] = {}
    for ch in changes:
        about = ch.about or f"{ch.area}:{ch.subject}"
        if ch.owner and f"user:{ch.owner}" in theirs:
            about = f"user:{ch.owner}"
        elif not ch.about and ch.ids:
            known = [f"{kind}:{i}" for i in ch.ids for kind in ("user", "policy", "app", "group", "device")]
            about = next((k for k in known if k in theirs), f"ids:{ch.ids[0]}")
        thing = out.get(about)
        if thing is None:
            thing = out[about] = Thing(about, "")
        thing.changes.append(ch)
        if not thing.name and (not ch.owner or about == ch.about):
            thing.name = ch.name
    for thing in out.values():
        thing.name = thing.name or thing.changes[0].subject
    return list(out.values())


def worst_first(found: list[Thing]) -> list[Thing]:
    """The things a sentence would start with first, else in the order they came."""
    order = {act: n for n, s in enumerate(SUBJECTS) for act in s.acts}
    return sorted(found, key=lambda t: min((order[a] for a in t.acts), default=len(SUBJECTS)))


# -- In a sentence ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Subject:
    """What a sentence can be about: the acts that count, and its words for the team and for the client."""

    key: str
    acts: frozenset[str]
    says: Callable[[list[Thing]], str]
    client: Callable[[int], str] | None = None  # no names and no setting names, only how many
    urgent: bool = False
    joins: str = ""  # subjects with the same word here share a sentence: "2 accounts added, one deleted"


@dataclass(frozen=True)
class Said:
    """One clause: its words, how many things it's about and the key that opens them."""

    text: str
    key: str
    n: int
    urgent: bool = False
    client: str = ""  # the same for the client, "" when it's not for them


def _n(n: int, noun: str, many: str | None = None) -> str:
    return f"one {noun}" if n == 1 else f"{n:,} {plural(n, noun, many).split(' ', 1)[1]}"


def _who(found: list[Thing], noun: str, many: str | None = None, quoted: bool = False) -> str:
    """Their names when there are few, else how many. A thing with no name but its id is counted."""
    names = [t.name for t in found]
    if len(found) <= NAMED and all(names) and not any(t.about.partition(":")[2] == t.name for t in found):
        return listed([f"“{n}”" for n in names] if quoted else names)
    return _n(len(found), noun, many)


def _word(thing: Thing, *acts: str) -> str:
    return next((ch.words for ch in thing.changes if ch.act in acts), "")


def _stopped(found: list[Thing]) -> str:
    who, n = _who(found, "policy", quoted=True), len(found)
    acts = {a for t in found for a in t.acts} & {c.POLICY_OFF, c.POLICY_REPORT_ONLY, c.POLICY_DELETED}
    if acts == {c.POLICY_REPORT_ONLY}:
        return f"{who} {verb(n, 'was', 'were')} put back to report-only, so {verb(n, 'it stops', 'they stop')} nobody"
    if acts == {c.POLICY_OFF}:
        return f"{who} {verb(n, 'was', 'were')} switched off"
    if acts == {c.POLICY_DELETED}:
        return f"{who}, which {verb(n, 'was', 'were')} on, {verb(n, 'was', 'were')} deleted"
    return f"{who} {verb(n, 'is', 'are')} no longer on"


def _admins(found: list[Thing]) -> str:
    n = len(found)
    if {ch.words for t in found for ch in t.changes if ch.act == c.ADMIN_ADDED} == {"Global Administrator"}:
        return f"{_who(found, 'person')} became {verb(n, 'a Global Administrator', 'Global Administrators')}"
    return f"{_who(found, 'person')} became {verb(n, 'an admin', 'admins')}"


def _forwards(act: str) -> Callable[[list[Thing]], str]:
    where = " outside the organisation" if act == c.FORWARDS_OUT else ""

    def says(found: list[Thing]) -> str:
        if len(found) == 1:
            return f"{_who(found, 'mailbox')} now forwards mail to {_word(found[0], act)}{where and ','}{where}"
        return f"{_n(len(found), 'mailbox')} now forward mail{where}"

    return says


def _simply(noun: str, one: str, more: str, many: str | None = None, quoted: bool = False):
    return lambda found: f"{_who(found, noun, many, quoted)} {verb(len(found), one, more)}"


def _count(noun: str, what: str, many: str | None = None):
    return lambda found: f"{_n(len(found), noun, many)} {what}"


def _teams(found: list[Thing]) -> str:
    kinds = {_word(t, c.GROUP_ADDED) for t in found}
    return f"{_n(len(found), kinds.pop() if len(kinds) == 1 else 'team or group')} added"


def _subject(key: str, says, client=None, *, acts: Collection[str] = (), urgent=False, joins="") -> Subject:
    return Subject(key, frozenset(acts or (key,)), says, client, urgent, joins)


def _told(noun: str, one: str, more: str | None = None, many: str | None = None) -> Callable[[int], str]:
    return lambda n: f"{_n(n, noun, many)} {one if n == 1 else more or one}"


# Most important first. A subject's key is an act's when it's only about that one.
SUBJECTS: tuple[Subject, ...] = (
    _subject(
        "stopped",
        _stopped,
        _told("sign-in protection", "is no longer switched on", "are no longer switched on"),
        acts=(c.POLICY_OFF, c.POLICY_REPORT_ONLY, c.POLICY_DELETED),
        urgent=True,
    ),
    _subject(
        c.FORWARDS_OUT,
        _forwards(c.FORWARDS_OUT),
        _told("mailbox", "now forwards its mail outside the organisation", "now forward their mail outside it"),
        urgent=True,
    ),
    _subject(c.ADMIN_ADDED, _admins, _told("person", "was given admin rights", "were given admin rights")),
    _subject(
        c.APP_ADMIN,
        lambda found: f"{_who(found, 'app')} {verb(len(found), 'was', 'were')} given an admin role",
        _told("app", "was given admin rights", "were given admin rights"),
    ),
    _subject(
        c.MFA_GONE,
        _simply("person", "no longer has MFA set up", "no longer have MFA set up"),
        _told("person", "no longer has a second step at sign-in", "no longer have a second step at sign-in"),
    ),
    _subject(
        c.POLICY_ON,
        _simply("policy", "was switched on", "were switched on", quoted=True),
        _told("sign-in protection", "was switched on", "were switched on"),
    ),
    _subject(
        c.APP_GRANTED,
        _simply("app", "was given more access", "were given more access"),
        _told("app", "was given more access", "were given more access"),
    ),
    _subject(
        c.ADMIN_REMOVED,
        _simply("person", "stopped being an admin", "stopped being admins"),
        _told("person", "no longer has admin rights", "no longer have admin rights"),
    ),
    _subject(
        c.MFA_SET_UP,
        _simply("person", "set up MFA", "set up MFA"),
        _told("person", "set up a second step at sign-in"),
    ),
    _subject(
        c.FORWARDS_IN,
        _forwards(c.FORWARDS_IN),
        _told("mailbox", "now forwards its mail to another address", "now forward their mail to another address"),
    ),
    _subject(
        c.ACCOUNT_ADDED,
        _count("account", "added"),
        _told("account", "was added", "were added"),
        joins="accounts",
    ),
    _subject(c.GUEST_ADDED, _count("guest", "added"), _told("guest", "was added", "were added"), joins="accounts"),
    _subject(
        c.ACCOUNT_DELETED,
        _count("account", "deleted"),
        _told("account", "was deleted", "were deleted"),
        joins="accounts",
    ),
    _subject(
        c.ACCOUNT_BLOCKED,
        _count("account", "blocked"),
        _told("account", "was blocked", "were blocked"),
        joins="accounts",
    ),
    _subject(c.GROUP_OWNERLESS, _simply("team or group", "lost its last owner", "lost their last owner")),
    _subject(
        c.NOT_ENCRYPTED,
        _count("computer", "no longer encrypted"),
        _told("computer", "is no longer encrypted", "are no longer encrypted"),
        joins="devices",
    ),
    _subject(
        c.NOT_COMPLIANT,
        _count("device", "no longer compliant"),
        _told("device", "no longer meets your rules", "no longer meet your rules"),
        joins="devices",
    ),
    _subject(
        c.DEVICE_ADDED,
        _count("device", "added"),
        _told("device", "was added", "were added"),
        joins="devices",
    ),
    _subject(
        c.DEVICE_REMOVED,
        _count("device", "removed"),
        _told("device", "was removed", "were removed"),
        joins="devices",
    ),
    _subject(c.GROUP_ADDED, _teams),
)
BY_KEY = {s.key: s for s in SUBJECTS}


def _counted(found: list[Thing], subject: Subject) -> list[Thing]:
    return [t for t in found if t.acts & subject.acts]


def _capital(text: str) -> str:
    """With a capital, unless it starts with an address, which is given as it's written."""
    return text if "@" in text.split(" ", 1)[0] else text[:1].upper() + text[1:]


def sentences(changes: Iterable[Change], most: int | None = MOST) -> list[list[Said]]:
    """What changed in words: a sentence each, most important first, of one or more clauses. After ``most`` subjects
    the things not in any are counted in one more. No limit lists every subject, and leaves that count out."""
    found = things(changes)
    out: dict[str, list[Said]] = {}
    for s in SUBJECTS:
        about = _counted(found, s)
        if not about or (most is not None and len(out) == most and (s.joins or s.key) not in out):
            continue
        told = _capital(s.client(len(about))) + "." if s.client else ""
        out.setdefault(s.joins or s.key, []).append(Said(s.says(about), s.key, len(about), s.urgent, told))
    said = list(out.values())
    if most is not None and found:
        keys = [clause.key for sentence in said for clause in sentence]
        key = ",".join([REST, *keys])
        if left := len(chosen(found, key)):
            words = _left(left, " other") if said else f"changes to {_n(left, 'thing')}"
            said.append([Said(words, key, left)])
    return said


def _left(n: int, other: str) -> str:
    return f"changes to{' one' if n == 1 else f' {n:,}'}{other} {plural(n, 'thing').split(' ', 1)[1]}"


def only_rest(said: list[list[Said]]) -> bool:
    """Whether all there is to say is how many things changed."""
    return len(said) == 1 and said[0][0].key == REST


def parts(said: list[list[Said]]) -> list[list[tuple[str, Said | None]]]:
    """Each sentence as words and the clause that opens from them, None for what's between: with its capital and its
    full stop."""
    out = []
    for sentence in said:
        line: list[tuple[str, Said | None]] = []
        for i, clause in enumerate(sentence):
            if i:
                line.append((", ", None))
            line.append((clause.text if i else _capital(clause.text), clause))
        out.append([*line, (".", None)])
    return out


def text(said: list[list[Said]]) -> str:
    return " ".join("".join(words for words, _ in line) for line in parts(said))


def for_client(said: list[list[Said]]) -> list[str]:
    """The same in the client's words, a sentence each: how many, and never who or which setting."""
    return [clause.client for sentence in said for clause in sentence if clause.client]


def month(report, changes: Iterable[Change], findings: bool, figures: bool) -> list[str]:
    """What happened at a client in a month's review, ready to send to them: ``for_client``, then what was fixed and
    where MFA stands. ``report`` is already without what's left out of their copy (``monthly_review.leave_out``)."""
    out = for_client(sentences(changes, None))
    if findings and report.resolved:
        n, severe = len(report.resolved), sum(f["severity"] in SEVERE for f in report.resolved)
        of = "" if not severe else ", and it was urgent" if n == 1 else f", {severe:,} of them urgent"
        out.append(f"{_capital(_n(n, 'security issue'))} {verb(n, 'was', 'were')} fixed{of}.")
    mfa = next((k for k in report.kpis if figures and k.key == "mfa.registered_pct"), None)
    if mfa is not None and mfa.value is not None:
        was, moved = mfa.previous, ""
        if was is not None and was != mfa.value:
            moved = f", {'up' if mfa.value > was else 'down'} from {was:g}%"
        out.append(f"{mfa.value:g}% of people have a second step at sign-in{moved}.")
    return out


def chosen(found: list[Thing], key: str) -> list[Thing]:
    """The things a clause counts, by its key. Of an unknown one, all of them."""
    first, *others = key.split(",")
    if first == REST:
        said = [BY_KEY[k] for k in others if k in BY_KEY]
        return [t for t in found if not any(t.acts & s.acts for s in said)]
    return _counted(found, BY_KEY[first]) if first in BY_KEY else found


def heading(key: str, n: int) -> str:
    """What the things ``chosen`` picked are, over the list of them."""
    if key.split(",")[0] == REST:
        return "The other changes"
    return _capital(HEADINGS.get(key, "")) if key in BY_KEY else ""


HEADINGS = {
    "stopped": "policies no longer on",
    c.FORWARDS_OUT: "mail forwarded outside",
    c.ADMIN_ADDED: "new admins",
    c.APP_ADMIN: "apps given an admin role",
    c.MFA_GONE: "people without MFA any more",
    c.POLICY_ON: "policies switched on",
    c.APP_GRANTED: "apps given more access",
    c.ADMIN_REMOVED: "no longer admins",
    c.MFA_SET_UP: "people who set up MFA",
    c.FORWARDS_IN: "mail forwarded",
    c.ACCOUNT_ADDED: "accounts added",
    c.GUEST_ADDED: "guests added",
    c.ACCOUNT_DELETED: "accounts deleted",
    c.ACCOUNT_BLOCKED: "accounts blocked",
    c.GROUP_OWNERLESS: "teams and groups without an owner",
    c.NOT_ENCRYPTED: "computers no longer encrypted",
    c.NOT_COMPLIANT: "devices no longer compliant",
    c.DEVICE_ADDED: "devices added",
    c.DEVICE_REMOVED: "devices removed",
    c.GROUP_ADDED: "teams and groups added",
}


# -- Kept for the page of every client ----------------------------------------------------------------


def pack(changes: Iterable[Change]) -> list:
    """What ``things`` and ``sentences`` need of each change, to store."""
    return [[ch.area, ch.subject, ch.about, ch.name, ch.act, ch.words, ch.owner, list(ch.ids)] for ch in changes]


def unpack(rows: list) -> list[Change]:
    return [
        Change(area, "", subject, "", about=about, name=name, act=act, words=words, owner=owner, ids=tuple(ids))
        for area, subject, about, name, act, words, owner, ids in rows
    ]


# -- By day -------------------------------------------------------------------------------------------


@dataclass
class Day:
    """The changes of one day, or that came between two nightly reads."""

    first: date
    last: date
    things: list[Thing]

    @property
    def exact(self) -> bool:
        return self.first == self.last

    @property
    def count(self) -> int:
        return sum(len(t.changes) for t in self.things)

    @property
    def said(self) -> str:
        """ "2 accounts added, one device added": what the day was, in a line."""
        subjects = [(s, about) for s in SUBJECTS if (about := _counted(self.things, s))]
        said = [s.says(about) for s, about in subjects]
        if left := sum(not any(t.acts & s.acts for s, _ in subjects) for t in self.things):
            said.append(_left(left, " other" if said else ""))
        return _capital(", ".join(said))


def days(conn, tenant_id: int, changes: list[Change], before: str, until: str | None = None) -> tuple[list[Day], list]:
    """The changes by day, latest first, and the things whose changes can't be placed. A change only the nightly reads
    show came between two of them, unless an admin's change of the same thing in that time says when."""
    placed = _placed(conn, tenant_id, changes, before, until)
    logged: dict[str, list] = {}
    for ch in changes:
        if ch.ids and ch.at:
            for i in ch.ids:
                logged.setdefault(i, []).append(local(ch.at))
    by_day: dict[tuple[date, date], list[Change]] = {}
    unplaced = []
    for n, ch in enumerate(changes):
        start = end = local(ch.at) if ch.at else None
        if start is None and n in placed:
            start, end = map(local, placed[n])
            within = [at for at in logged.get(ch.about.partition(":")[2], ()) if at and start <= at <= end]
            if ch.area in ("Admins", "Conditional Access", "Apps") and len(within) == 1:
                start = end = within[0]
        if start is None or end is None:
            unplaced.append(ch)
        else:
            by_day.setdefault((start.date(), end.date()), []).append(ch)
    order = sorted(by_day, key=lambda d: (d[1], d[0]), reverse=True)
    return [Day(*d, worst_first(things(by_day[d]))) for d in order], worst_first(things(unplaced))


def _placed(conn, tenant_id: int, changes: list[Change], before: str, until: str | None) -> dict[int, tuple[str, str]]:
    asked: dict[tuple[str, str], dict[str, list[int]]] = {}
    for n, ch in enumerate(changes):
        if ch.seen and not ch.at:
            asked.setdefault((ch.seen.collector, ch.seen.kind), {}).setdefault(ch.seen.object_id, []).append(n)
    out = {}
    for (collector, kind), objects in asked.items():
        runs = c.compared_runs(conn, tenant_id, collector, before, until)
        if runs is None:
            continue
        wanted = {i: [(changes[n].seen.test, changes[n].seen.first) for n in ns] for i, ns in objects.items()}
        found = state_history.came_between(conn, tenant_id, collector, kind, wanted, runs[0]["id"], runs[1]["id"])
        out |= {objects[i][place]: between for (i, place), between in found.items()}
    return out


# -- Findings -----------------------------------------------------------------------------------------

HOW = {closing.PUT_RIGHT: "Put right", closing.REMOVED: "Removed", closing.NOT_APPLICABLE: "No longer relevant"}
UNTOLD = "Not known how"


def how(finding) -> str:
    return HOW.get(finding["resolved_how"], UNTOLD)


def how_fixed(findings: Iterable) -> list[tuple[str, int]]:
    """How many findings closed in each way, in a fixed order and adding up to all of them."""
    n = Counter(how(f) for f in findings)
    return [(way, n[way]) for way in (*HOW.values(), UNTOLD) if n[way]]


# The lists of what can be new in itself. A forwarding rule or an app's permission somebody added is a change to what
# was there, and so is a policy, so a finding on one isn't "only on something new".
ARRIVES = frozenset({"user", "managed_device", "entra_device", "group", "domain", "site", "cloud_pc"})


def on_new_things(conn, tenant_id: int, findings: Iterable, before: str) -> set[int]:
    """The ids of the findings about something that wasn't there at the start of the period: a computer, an account or a
    domain that isn't set up yet, not one that got worse. Only where the check's things are in a list that was read by
    then (``closing.WAYS``); of the rest nobody can say, so they aren't in it."""
    asked: dict[tuple[str, str], dict[str, list[int]]] = {}
    for f in findings:
        way = closing.WAYS.get(f["rule_key"])
        thing = way and f["object_id"] and (way.thing(f["object_id"]) or f["object_id"])
        if not thing or (f["rule_key"], f["object_id"]) in closing.TENANT:
            continue
        if any(kind not in ARRIVES for _collector, kind in way.lists):
            continue
        for listed_in in way.lists:
            asked.setdefault(listed_in, {}).setdefault(thing, []).append(f["id"])
    new, old = set(), set()
    for (collector, kind), objects in asked.items():
        base = c._baseline_run(conn, tenant_id, collector, before)
        first = state_history.first_runs(conn, tenant_id, collector, kind, objects)
        for thing, ids in objects.items():
            if base is None or (thing in first and first[thing] <= base["id"]):
                old.update(ids)
            elif thing in first:
                new.update(ids)
    return new - old
