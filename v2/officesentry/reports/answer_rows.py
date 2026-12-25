"""What the answers of the email, files and Teams reports share: names for the addresses a row holds, words that open
exactly the rows they're about, and an id for rows whose table hasn't one, so what is new can be told from what was
only renamed. ``answers`` has the rules the words follow."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..snapshot import TenantSnapshot
from .answers import ACCEPTED, DAYS, NEW, NEW_HERE, Asked, _follow, _joined, _n, _s, _sentence, day
from .data_reports import Answer, Part, Rows, Section, people_index
from .matters import ACCOUNTS, GLOBAL_ADMIN, HAS_LEFT, mark
from .views import values_of

NAMED = 2  # how many are named before they're counted instead
MARK_WORDS = {GLOBAL_ADMIN: "a Global Administrator", HAS_LEFT: "who has left"}


class CantOpen(Exception):
    """No filter opens exactly the rows a number counts, so the report keeps its description."""


def answer(make: Callable[[Asked, TenantSnapshot], Answer | None]) -> Callable:
    """An answer that is left out when one of its numbers couldn't open its rows, or when it has nothing to say."""

    def made(asked: Asked, snap: TenantSnapshot) -> Answer | None:
        try:
            found = make(asked, snap)
        except CantOpen:
            return None
        if not found or not (found.first or found.then):
            return None
        return Answer(_address_first(found.first), _address_first(found.then))

    return made


def _address_first(sentence: tuple[Part, ...]) -> tuple[Part, ...]:
    """A sentence that starts with an address keeps the address as it is, without a capital."""
    if sentence and "@" in sentence[0].text.split(" ", 1)[0]:
        first = sentence[0]
        return (Part(first.text[:1].lower() + first.text[1:], first.rows), *sentence[1:])
    return sentence


def owned(name: str) -> str:
    return f"{name}'" if name.endswith("s") else f"{name}'s"


# -- Rows ---------------------------------------------------------------------------------------------


def table(section: Section) -> list[dict[str, str]]:
    """The rows as text by column, with each one's flag under "flag" and where its first cell leads under "href"."""
    return [
        {
            **{c: str(v) for c, v in zip(section.columns, row, strict=False)},
            "flag": flag or "",
            "href": getattr(row[0], "href", "").lower().rstrip("/"),
        }
        for row, flag in zip(section.rows, section.flags, strict=True)
    ]


def at(section: Section, keep: Callable[[dict[str, str]], bool]) -> list[int]:
    return [i for i, row in enumerate(table(section)) if keep(row)]


def only(section: Section, rows: list[int], *columns: str) -> Rows:
    """What opens exactly these rows: the whole table, or a filter on one of the columns, or on them all."""
    if len(rows) == len(section.rows):
        return Rows(section.title)
    for tried in [*((c,) for c in columns), columns]:
        places = [section.columns.index(c) for c in tried]
        where = {
            c: list(dict.fromkeys(v for i in rows for v in values_of(section.rows[i][p])))
            for c, p in zip(tried, places, strict=True)
        }
        if not rows or any("" in values for values in where.values()):
            continue
        kept = [
            i
            for i, row in enumerate(section.rows)
            if all(set(values_of(row[p])) & set(where[c]) for c, p in zip(tried, places, strict=True))
        ]
        if kept == sorted(rows):
            return Rows(section.title, where)
    raise CantOpen


# -- Names --------------------------------------------------------------------------------------------


def before(asked: Asked, snap: TenantSnapshot) -> TenantSnapshot:
    """What was known at the start of the period, as the report was built from it."""
    found = TenantSnapshot(snap.conn, snap.tenant, as_of=asked.report.generated_at - timedelta(days=DAYS), whole=True)
    found.memo = snap.memo
    return found


def ids(snap: TenantSnapshot) -> dict[str, str]:
    """Microsoft's id for each account and mailbox, by lower-cased address."""
    found = dict(people_index(snap))
    for m in snap.objects("mailboxes", "mailbox") or []:
        for key in ("PrimarySmtpAddress", "UserPrincipalName"):
            if isinstance(m.get(key), str) and m[key]:
                found.setdefault(m[key].lower(), m.get("ExternalDirectoryObjectId") or m["_id"])
    return found


@dataclass
class Names:
    """What to call whoever a cell names by address, for a reader who may be told."""

    asked: Asked
    snap: TenantSnapshot
    ids: dict[str, str] = field(default_factory=dict)
    guests: dict[str, str] = field(default_factory=dict)  # a guest's own address, by id

    def __post_init__(self):
        self.ids = ids(self.snap)
        if self.asked.opens and self.asked.opens(ACCOUNTS):  # their own address is in the list of accounts too
            self.guests = {
                u["_id"]: u.get("mail") or ""
                for u in self.snap.objects("users", "user") or []
                if u.get("userType") == "Guest"
            }

    def of(self, address: str) -> str:
        """Their name, or the whole address of someone from outside. Nothing for a copy that's sent, or for an id or
        a name Microsoft hid: neither says who it is."""
        if self.asked.matters is None:
            return ""
        found = self.ids.get(address.lower())
        if found in self.guests:
            return self.guests[found]
        name = self.asked.matters.names.get(found or "", "")
        return name or (address if "@" in address and "#EXT#" not in address else "")

    def mark(self, address: str) -> str:
        """ "a Global Administrator" or "who has left", when the reader may know."""
        if self.asked.matters is None:
            return ""
        return MARK_WORDS.get(self.asked.matters.marks.get(self.ids.get(address.lower(), ""), ""), "")


def people(names: Names, section: Section, rows: list[int], column: str, noun: str, many: str, *more: str):
    """Who these rows are about, each name or the count opening its rows, and how many they are: "Ann Lee, a Global
    Administrator,", "Ann Lee and Carl Roe" or "5 people"."""
    said = table(section)
    whose: dict[str, list[int]] = {}
    for i in rows:
        whose.setdefault(said[i][column], []).append(i)
    called = {a: names.of(a) for a in whose}
    if len(whose) <= NAMED and all(called.values()) and len(set(called.values())) == len(whose):
        parts = [[_s(called[a], only(section, found, column, *more))] for a, found in whose.items()]
        if len(whose) == 1 and (known := names.mark(next(iter(whose)))):
            parts[0].append(_s(f", {known},"))
        return _joined(parts), len(whose)
    if len(whose) != len(rows):
        raise CantOpen  # "5 people" would open more than 5 rows
    out = [_s(_n(len(rows), noun, many), only(section, rows, column, *more))]
    known = [a for a in whose if names.mark(a) and called[a]]
    if len(known) == 1 and len(whose) > 1:
        a = known[0]
        one = _s(called[a], only(section, whose[a], column, *more))
        out += [_s(", one of them "), one, _s(f", {names.mark(a)},")]
    return out, len(whose)


def things(asked: Asked, section: Section, rows: list[int], column: str, noun: str, many: str, *more: str, name=str):
    """The same for what isn't a person: a file, a site, a team."""
    said = table(section)
    if asked.matters and len(rows) <= NAMED and len({said[i][column] for i in rows}) == len(rows):
        return _joined([[_s(name(said[i][column]), only(section, [i], column, *more))] for i in rows])
    return [_s(_n(len(rows), noun, many), only(section, rows, column, *more))]


# -- Since the start of the period --------------------------------------------------------------------


def by_address(*columns: str) -> Callable:
    """Ids for ``give_ids`` in a table about accounts or mailboxes: whose each address is, and what else a row says."""

    def make(index: dict[str, str], _known: TenantSnapshot) -> Callable:
        return lambda row: " ".join(index.get(row[c].lower(), row[c].lower()) for c in columns)

    return make


def give_ids(asked: Asked, snap: TenantSnapshot, title: str, make: Callable, person: str = "") -> TenantSnapshot | None:
    """Give each row of a table an id that survives a rename, then and now: ``make(ids, snap)`` gives what makes it
    from the row's text, or "" when it can't tell. That, or an id two rows share, leaves the table without any, so
    nothing in it is called new. With ``person`` its rows are marked with who matters. Gives what was known then, or
    None when it can't be compared."""
    old = before(asked, snap) if asked.old is not None and asked.old is not asked.report else None
    for section, known in ((asked.section(title), snap), (asked.then(title), old)):
        if section is None or known is None:
            continue
        index = ids(known)
        section.keys = list(map(make(index, known), table(section)))
        if person:
            section.people = [index.get(row[person].lower()) for row in table(section)]
    now, was = asked.section(title), asked.then(title)
    if person and asked.matters and now is not None and now.rows:
        mark(now, asked.matters)
    for section in (now, was):
        if section is not None and "" in section.keys:
            section.keys = []  # one it couldn't tell: nothing in the table can be called new
    return old


def follow(asked: Asked, *titles: str, extra: dict | None = None) -> dict[str, list[int]]:
    """Mark what happened to each row and give the rows that are new in each of these tables."""
    if asked.old is None or asked.old is asked.report:
        return {t: [] for t in titles}
    _follow(asked, {k for s in asked.old.sections for k in s.keys}, extra)
    out = {}
    for title in titles:
        section = asked.section(title)
        marked = section.moved if section is not None else []
        out[title] = [i for i, said in enumerate(marked) if {NEW, NEW_HERE} & set(said)]
    return out


def new(title: str) -> Rows:
    return Rows(title, moved=(NEW, NEW_HERE))


def since(asked: Asked, *parts: Part | list[Part]) -> tuple[Part, ...]:
    return _sentence(_s(f"since {day(asked.since)}, "), *parts)


def on(asked: Asked, text: str) -> str:
    """ "2026-09-30 10:21" as "30 September", with the year when it isn't this one."""
    try:
        d = date.fromisoformat(text[:10])
    except ValueError:
        raise CantOpen from None
    return day(d) if d.year == asked.report.generated_at.year else f"{day(d)} {d.year}"


# -- What somebody has decided ------------------------------------------------------------------------


def undecided(asked: Asked, rows: list[int], found: dict[int, str]):
    """The rows nobody has decided about, and when that's none of them, whether all are accepted risks. ``found`` is
    each row's finding."""
    left = [i for i in rows if found.get(i) not in asked.decided]
    accepted = bool(rows) and not left and all(asked.decided[found[i]] == ACCEPTED for i in rows)
    return left, accepted


def apart_from(section: Section, rows: list[int], clean: str, *columns: str) -> tuple[Part, ...]:
    """ "No shared mailbox can be signed in to, apart from one you've accepted." """
    return _sentence(
        _s(f"{clean}, apart from "), _s(_n(len(rows)), only(section, rows, *columns)), _s(" you've accepted")
    )
