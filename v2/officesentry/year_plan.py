"""A year's plan for one client: what falls in each quarter, what it costs, and the version the client may see.

**A line is its record.** Every line is worked out each time from something Office Sentry already has: a laptop on the
*Laptop replacement plan*, a subscription in *Renewals to prepare*, one of *Microsoft's changes* or a recommended
project. ``year_plan_lines`` (migration 0125) keeps only what the MSP said about it, under the record's own key, so the
same laptop or renewal can't be on a plan twice, and moving a line never makes another. Lines the MSP adds are kept
whole. Laptops with the same quarter, price and choices are drawn as one ``Entry``, each still with a row of its own.

**When a record goes**, its line leaves the plan and the totals, and is named until somebody clears it (``Plan.gone``).
One whose report couldn't be read isn't gone: the plan says what couldn't be read (``Plan.problems``).

**Money.** A cost is worked out from *Licence prices* or the laptop price, or it's the client's price somebody typed
here. The first may be what the MSP itself pays, so it never leaves the pages for staff. No price is "not priced",
never 0, and every ``Total`` says how many lines it leaves out. The distributor's bill isn't read here.

**What reaches the client** is ``ClientPlan``: the lines ticked, and of their prices only typed ones that were ticked
too. It has no field for a cost that was worked out, who holds a line, or a note for staff.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from . import change_plan, deadlines, devices, item_states, laptops, licences, projects, renewals, upcoming
from .db import utcnow
from .formatting import money
from .reports import data_reports, laptop_replacement, views
from .reports.data_reports import Rows
from .snapshot import TenantSnapshot
from .text import counted, day, one_line, plural, verb

LAPTOP, RENEWAL, CHANGE, PROJECT, OWN = "laptop", "renewal", "change", "project", "own"
SOURCES = {
    LAPTOP: "Laptop replacement plan",
    RENEWAL: "Renewals",
    CHANGE: "Microsoft's changes",
    PROJECT: "Recommended projects",
    OWN: "Added by your team",
}
QUARTERS = 4  # in a plan
AHEAD = 8  # quarters a line can be put in, counting this one
STARTS = 4  # quarters a plan can start from, counting this one
NEARLY_OVER = 30  # with fewer days of this quarter left, a plan starts with the next
TITLE_MAX, DETAIL_MAX = 120, 300
PRICE_MAX = 10_000_000
MOST_NAMED = 60  # laptops a link can name; past that it opens the whole report
ONE_PAGE = 18  # lines that fit on the client's page
HARDWARE = "windows_upgrade"  # the project that may replace the same computers
ONCE = "{} may cover computers that are in the laptop lines too, so price each once."
NOT_COLLECTED = "Nothing has been collected for this client yet."
PAUSED = "They aren't worked out while the client is paused."


# -- Quarters -------------------------------------------------------------------------------------------


@dataclass(frozen=True, order=True)
class Quarter:
    year: int
    n: int

    @classmethod
    def of(cls, when: date) -> Quarter:
        return cls(when.year, (when.month + 2) // 3)

    @classmethod
    def parse(cls, key: str) -> Quarter | None:
        found = re.fullmatch(r"(20[0-9]{2})-Q([1-4])", key or "")
        return cls(int(found[1]), int(found[2])) if found else None

    @property
    def key(self) -> str:
        return f"{self.year}-Q{self.n}"

    def plus(self, quarters: int) -> Quarter:
        at = self.year * 4 + self.n - 1 + quarters
        return Quarter(at // 4, at % 4 + 1)

    @property
    def first(self) -> date:
        return date(self.year, self.n * 3 - 2, 1)

    @property
    def last(self) -> date:
        return self.plus(1).first - timedelta(days=1)

    @property
    def label(self) -> str:
        return f"{self.first:%B} to {self.last:%B %Y}"


def default_start(today: date) -> Quarter:
    this = Quarter.of(today)
    return this if (this.last - today).days >= NEARLY_OVER else this.plus(1)


def starts(today: date) -> list[Quarter]:
    return [Quarter.of(today).plus(n) for n in range(STARTS)]


def places(today: date) -> list[Quarter]:
    """The quarters a line can be put in."""
    return [Quarter.of(today).plus(n) for n in range(AHEAD)]


# -- What was said about a line -------------------------------------------------------------------------


@dataclass(frozen=True)
class Said:
    """A row of ``year_plan_lines``."""

    source: str
    ref: str
    title: str = ""
    detail: str = ""
    due: str = ""
    quarter: str = ""
    price: float | None = None
    basis: int | None = None
    shown: bool = False
    price_shown: bool = False
    agreed_by: str = ""
    agreed_at: str = ""

    @property
    def token(self) -> str:
        return f"{self.source}:{self.ref}"

    @property
    def empty(self) -> bool:
        """Whether it says nothing that isn't so without it."""
        kept = self.quarter or self.price is not None or self.shown or self.price_shown or self.agreed_at
        return self.source != OWN and not kept


def said(conn, tenant_id: int) -> dict[str, Said]:
    """Everything said about this client's lines, by ``Said.token``."""
    out = {}
    for r in conn.execute("SELECT * FROM year_plan_lines WHERE tenant_id = ? ORDER BY rowid", (tenant_id,)):
        row = Said(
            r["source"],
            r["ref"],
            r["title"],
            r["detail"],
            r["due"],
            r["quarter"],
            r["price"],
            r["basis"],
            bool(r["shown"]),
            bool(r["price_shown"]),
            r["agreed_by"] or "",
            r["agreed_at"] or "",
        )
        out[row.token] = row
    return out


def keep(conn, tenant_id: int, rows: Iterable[Said], user: str) -> None:
    """Save what was said of these lines in place of what was said before, in the caller's transaction."""
    for r in rows:
        if r.empty:
            forget(conn, tenant_id, [r.token])
            continue
        conn.execute(
            "INSERT INTO year_plan_lines (tenant_id, source, ref, title, detail, due, quarter, price, basis, shown,"
            " price_shown, agreed_by, agreed_at, set_by, set_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (tenant_id, source, ref) DO UPDATE SET title = excluded.title, detail = excluded.detail,"
            " due = excluded.due, quarter = excluded.quarter, price = excluded.price, basis = excluded.basis,"
            " shown = excluded.shown, price_shown = excluded.price_shown, agreed_by = excluded.agreed_by,"
            " agreed_at = excluded.agreed_at, set_by = excluded.set_by, set_at = excluded.set_at",
            (
                *(tenant_id, r.source, r.ref, r.title, r.detail, r.due, r.quarter, r.price, r.basis),
                *(int(r.shown), int(r.price_shown), r.agreed_by or None, r.agreed_at or None, user, utcnow()),
            ),
        )


def forget(conn, tenant_id: int, tokens: Iterable[str]) -> int:
    """Forget what was said of these lines; one of the MSP's own goes with it. How many there were."""
    gone = 0
    for token in tokens:
        source, _, ref = token.partition(":")
        gone += conn.execute(
            "DELETE FROM year_plan_lines WHERE tenant_id = ? AND source = ? AND ref = ?", (tenant_id, source, ref)
        ).rowcount
    return gone


def new_ref() -> str:
    """The key of a new line of the MSP's own, never used again."""
    return secrets.token_hex(8)


# -- A line ---------------------------------------------------------------------------------------------


@dataclass
class Line:
    """One record on the plan, with what was said about it."""

    source: str
    ref: str
    title: str
    client_title: str
    detail: str = ""  # for staff
    client_detail: str = ""
    due: date | None = None  # what the record says; None when it gives no date
    quantity: int | None = None  # licences to renew
    worked_out: float | None = None  # what it costs by the MSP's own prices. Never for the client
    before_margin: float | None = None  # and before any margin
    ends: bool = False  # a subscription nobody will renew, so there's nothing to pay
    lapsed: bool = False
    href: str = ""
    note: str = ""  # a warning for staff
    waits: str = ""  # why it isn't on the plan until somebody puts it there
    too_old: bool = False  # a laptop that can't run Windows 11
    status: str = ""  # a project's
    status_by: str = ""
    status_at: str = ""
    item: upcoming.Item | None = None  # one of Microsoft's changes, as it's handed on
    said: Said | None = None

    @property
    def token(self) -> str:
        return f"{self.source}:{self.ref}"

    @property
    def stale(self) -> bool:
        """Whether its price was typed for another number of licences."""
        return bool(self.said and self.said.price is not None and self.said.basis != self.quantity)

    @property
    def price(self) -> float | None:
        """The client's price, as typed."""
        return self.said.price if self.said and not self.stale and not self.ends else None

    @property
    def cost(self) -> float | None:
        if self.ends:
            return 0.0
        return self.price if self.price is not None else self.worked_out

    @property
    def agreed(self) -> bool:
        return self.status == "agreed" if self.source == PROJECT else bool(self.said and self.said.agreed_at)

    @property
    def agreed_by(self) -> str:
        return self.status_by if self.source == PROJECT else self.said.agreed_by if self.said else ""

    @property
    def agreed_at(self) -> str:
        return self.status_at if self.source == PROJECT else self.said.agreed_at if self.said else ""

    @property
    def shown(self) -> bool:
        return bool(self.said and self.said.shown)

    @property
    def price_shown(self) -> bool:
        return bool(self.said and self.said.price_shown)

    @property
    def quarter(self) -> Quarter | None:
        moved = Quarter.parse(self.said.quarter) if self.said else None
        return moved or (Quarter.of(self.due) if self.due else None)

    @property
    def moved(self) -> bool:
        return bool(self.said and self.said.quarter)

    def saying(self, **changes) -> Said:
        """What's said of it, with ``changes``, to save."""
        now = self.said or Said(self.source, self.ref)
        kept = {f: getattr(now, f) for f in ("detail", "quarter", "price", "basis", "shown", "price_shown")}
        kept |= {"agreed_by": now.agreed_by, "agreed_at": now.agreed_at}
        due = self.due.isoformat() if self.source == RENEWAL and self.due else ""
        return Said(self.source, self.ref, **({"title": self.title, "due": due} | kept | changes))


@dataclass
class Entry:
    """A line as it's drawn: one record, or the laptops of a quarter that everything said is the same about."""

    lines: list[Line]

    @property
    def first(self) -> Line:
        return self.lines[0]

    @property
    def source(self) -> str:
        return self.first.source

    @property
    def id(self) -> str:
        return self.first.token

    @property
    def tokens(self) -> list[str]:
        return [x.token for x in self.lines]

    @property
    def href(self) -> str:
        """The record in the report it came from; for laptops, that report with exactly these."""
        if self.source != LAPTOP:
            return self.first.href
        path, _, _ = self.first.href.partition("?")
        table = views.slug(laptop_replacement.PLAN)
        names = list(dict.fromkeys(x.title for x in self.lines))
        view = views.View(filters={(table, "laptop"): names} if len(names) <= MOST_NAMED else {})
        return views.link(path, view, f"t-{table}")

    @property
    def title(self) -> str:
        return self._replace() if self.source == LAPTOP else self.first.title

    @property
    def client_title(self) -> str:
        return self._replace() if self.source == LAPTOP else self.first.client_title

    def _replace(self) -> str:
        return f"Replace {plural(len(self.lines), 'laptop')}"

    @property
    def detail(self) -> str:
        return self._why() if self.source == LAPTOP else self.first.detail

    @property
    def client_detail(self) -> str:
        return self._why() if self.source == LAPTOP else self.first.client_detail

    def _why(self) -> str:
        old, n = sum(x.too_old for x in self.lines), len(self.lines)
        if old == n:
            return f"{verb(n, 'It', 'They')} can't run Windows 11."
        aged = f"{verb(n, 'It reaches', 'They reach')} the age laptops are replaced at."
        return aged if not old else f"{old:,} can't run Windows 11. The rest reach the age laptops are replaced at."

    @property
    def cost(self) -> float | None:
        costs = [x.cost for x in self.lines]
        return None if any(c is None for c in costs) else round(sum(costs), 2)

    @property
    def price(self) -> float | None:
        """The client's price for all of it."""
        prices = [x.price for x in self.lines]
        return None if any(p is None for p in prices) else round(sum(prices), 2)

    @property
    def worked_out(self) -> float | None:
        costs = [x.worked_out for x in self.lines]
        return None if any(c is None for c in costs) else round(sum(costs), 2)

    @property
    def below(self) -> bool:
        """Whether the client's price is no more than the MSP's own before any margin."""
        before = [x.before_margin for x in self.lines]
        return self.price is not None and None not in before and self.price <= round(sum(before), 2)


def _entries(lines: Iterable[Line], start: Quarter) -> list[Entry]:
    """``lines`` as they're drawn. Laptops due before the plan starts are with those of its first quarter."""
    groups: dict[tuple, list[Line]] = {}
    for x in lines:
        q = max(x.quarter, start) if x.quarter else None
        alike = (q, x.price, x.agreed, x.shown, x.price_shown) if x.source == LAPTOP else (x.ref,)
        groups.setdefault((x.source, *alike), []).append(x)
    order = list(SOURCES)
    out = [Entry(g) for g in groups.values()]
    return sorted(out, key=lambda e: (e.first.due or date.max, order.index(e.source), e.title.casefold()))


# -- Totals ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Total:
    amount: float | None  # None when nothing has a price
    unpriced: int
    agreed: float | None = None

    @classmethod
    def of(cls, entries: Iterable[Entry]) -> Total:
        entries = list(entries)
        known = [e.cost for e in entries if e.cost is not None]
        agreed = [e.cost for e in entries if e.cost is not None and e.first.agreed]
        return cls(
            round(sum(known), 2) if known else None,
            len(entries) - len(known),
            round(sum(agreed), 2) if agreed else None,
        )


# -- Each source ----------------------------------------------------------------------------------------


@dataclass
class Found:
    lines: list[Line] = field(default_factory=list)
    problem: str = ""  # why it couldn't be read, so nothing is known to have gone
    notes: list[tuple[str, str]] = field(default_factory=list)  # (what to know, where to look)


# What makers leave where a serial number should be.
_NO_SERIAL = re.compile(r"(.)\1*|0*123456789?0?|UNKNOWN|INVALID")
_FILLER = ("SYSTEM SERIAL", "TO BE FILLED", "DEFAULT STRING", "NOT KNOWN", "NOT AVAILABLE", "NOT SPECIFIED")
_LONG_AGO = datetime.min.replace(tzinfo=UTC)


def _laptops(conn, tenant, now: datetime, snap: TenantSnapshot) -> Found:
    report = data_reports.build(conn, tenant, "laptop-replacement", now=now, snap=snap)
    if report.unavailable:
        return Found(problem=report.unavailable)
    table = next(s for s in report.sections if s.title == laptop_replacement.PLAN)
    path = f"/tenants/{tenant['id']}/data/laptop-replacement"
    price, years = laptops.price(conn, tenant["id"]), laptops.replace_years(conn, tenant["id"])
    seen = {d.get("_id"): devices.parse_ts(d.get("lastSyncDateTime")) for d in laptops.managed(snap)}
    rows = [(key, dict(zip(table.columns, row, strict=True))) for key, row in zip(table.keys, table.rows, strict=True)]
    models: dict[str, set[str]] = {}
    for _, row in rows:
        models.setdefault(_serial(row), set()).add(str(row["Model"]))
    picked: dict[str, tuple[str, dict]] = {}
    twice = 0
    for key, row in rows:
        serial = _serial(row)
        # One number on two models is a placeholder nobody listed yet, not one laptop.
        ref = serial if serial and len(models[serial]) == 1 else key
        if ref in picked:
            twice += 1
            if (seen.get(key) or _LONG_AGO) <= (seen.get(picked[ref][0]) or _LONG_AGO):
                continue
        picked[ref] = (key, row)
    out = Found()
    unknown = []
    for ref, (key, row) in picked.items():
        when, facts = row["Replace"], report.facts[key]
        name, enrolled = str(row["Laptop"]), devices.parse_day(row["Enrolled"])
        waits, due = "", None
        if when in (laptops.NO_AGE, laptops.UNSEEN):
            waits = when
            unknown.append(name)
        elif when == laptops.NOW:
            due = now.date()
        elif enrolled:
            due = laptops.due_on(enrolled, years)
        who = f"{row['User']}, " if row["User"] else ""
        out.lines.append(
            Line(
                LAPTOP,
                ref,
                name,
                "Replace 1 laptop",
                f"{who}{row['Model']}. {row['Why'] or 'Due ' + str(when).lower()}",
                due=due,
                worked_out=price,
                href=path,
                waits=waits,
                too_old=facts["too_old"],
            )
        )
    if twice:
        it = "it's" if twice == 1 else "each is"
        out.notes.append(
            (f"{plural(twice, 'laptop')} enrolled in Intune more than once: {it} on this plan once.", path)
        )
    if unknown:
        rest = Rows(laptop_replacement.PLAN, {"Replace": [laptops.NO_AGE, laptops.UNSEEN]})
        said_so = f"{plural(len(unknown), 'laptop')} can't be planned: no age is known, or it hasn't been seen lately."
        out.notes.append((said_so, views.rows_link(report, rest, path)))
    return out


def _serial(row: dict) -> str:
    text = one_line(str(row["Serial number"])).upper()
    return "" if len(text) < 5 or _NO_SERIAL.fullmatch(text) or text.startswith(_FILLER) else text


def _renewals(conn, tenant, now: datetime, snap: TenantSnapshot) -> Found:
    today = now.date()
    ahead = (places(today)[-1].last - today).days
    facts = renewals.facts(conn, tenant, now, snap, ahead)
    if problem := facts.get("problem"):
        return Found(problem=problem)
    decided = renewals.plans(conn, [tenant["id"]])[tenant["id"]]
    base = f"/tenants/{tenant['id']}"
    out, used = Found(), set()
    for r in renewals.work_out(facts, decided, licences.price_book(conn, tenant), today):
        near = r.days is None or r.days <= renewals.HORIZON
        for x in r.lines:
            ref = x.subscription or f"{renewals.ADD}{x.part}:{r.stored}"
            while ref in used:  # two with no ID of their own from Microsoft
                ref += "+"
            used.add(ref)
            n, price = x.quantity, x.price
            when = f"{'Decide by' if x.lapsed else 'Renews on'} {day(r.key)}" if r.due else "Date to be confirmed"
            number = "The number to renew isn't known" if n is None else f"Renew {plural(n, 'licence')}"
            if n == 0:
                number = "Let it end"
            elif x.added:
                number = f"Add {plural(n, 'licence')}"
            many = "" if n is None else f"{number} for 12 months." if n else f"{number}."
            out.lines.append(
                Line(
                    RENEWAL,
                    ref,
                    x.name,
                    x.name,
                    f"{when}. {number}{'' if x.saved or n is None else ', as suggested'}. Cost for 12 months.",
                    f"{when}. {many}".strip(),
                    r.due,
                    n,
                    round(x.cost_then * 12, 2) if x.cost_then is not None else None,
                    round(n * price.base * 12, 2) if n is not None and price else None,
                    ends=n == 0,
                    lapsed=bool(x.lapsed),
                    href=f"{base}/renewals?on={r.key}" if near else f"{base}/data/subscriptions",
                    note="Microsoft gives no renewal date for it." if not r.due else "",
                )
            )
    out.notes += [(note, "") for note in facts.get("notes", [])]
    return out


def _changes(conn, tenant, now: datetime, live: bool) -> Found:
    if not tenant["enabled"]:
        return Found(problem=PAUSED)
    plan = change_plan.build(conn, [tenant], None if live else now)
    out, unchecked = Found(), 0
    until = places(now.date())[-1].last
    for c in plan.changes:
        d, line = c.deadline, c.lines[0]
        if line.status == change_plan.FINISHED:
            continue
        if not line.on_plan:
            unchecked += line.found.state == deadlines.UNKNOWN and now.date() <= d.when <= until
            continue
        dated = f"Microsoft's date{' was' if d.when < now.date() else ''}: {d.date_text}"
        passed = "Date was" if d.when < now.date() else "Date"
        check = "To check. " if line.found.state == deadlines.CHECK else ""
        out.lines.append(
            Line(
                CHANGE,
                d.ref,
                d.title,
                d.title,
                f"{check}{line.found.summary}. {dated}.",
                f"A Microsoft change. {passed}: {d.date_text}. {_affects(line.found)}",
                d.when,
                href=line.item.href,
                item=line.item,
                note=ONCE.format("This") if d.ref.startswith("windows") else "",
            )
        )
    if unchecked:
        out.notes.append(
            (
                f"{plural(unchecked, 'Microsoft change')} in this time couldn't be checked for this client.",
                f"/tenants/{tenant['id']}/data/microsoft-deadlines",
            )
        )
    return out


def _affects(here) -> str:
    """What one of Microsoft's changes touches, for the client: they know whose plan it is, so it's short."""
    if here.state == deadlines.CHECK:
        return f"May affect {here.amount}, and we're checking." if here.amount else "We're checking what it affects."
    return f"Affects {here.amount}." if here.amount else "It affects you."


def _projects(conn, tenant, now: datetime, snap: TenantSnapshot) -> Found:
    if not snap.runs:
        return Found(problem=NOT_COLLECTED)
    out = Found()
    for r in projects.recommend(conn, tenant, now, snap):
        p = r.project
        out.lines.append(
            Line(
                PROJECT,
                p.key,
                p.title,
                p.title,
                f"{r.effort} of work{f' for {r.size}' if r.size else ''}. {plural(len(r.reasons), 'reason')} for it.",
                re.split(r"(?<=\.)\s", p.pitch, maxsplit=1)[0],
                href=f"/tenants/{tenant['id']}/projects#project-{p.key}",
                note=ONCE.format("This project") if p.key == HARDWARE else "",
                waits="Declined" if r.status == "declined" else "",
                status=r.status,
                status_by=r.updated_by or "",
                status_at=r.updated_at or "",
            )
        )
    return out


# -- The plan -------------------------------------------------------------------------------------------


@dataclass
class Part:
    """The entries of one quarter."""

    quarter: Quarter
    label: str
    entries: list[Entry]

    @property
    def total(self) -> Total:
        return Total.of(self.entries)


@dataclass
class Plan:
    start: Quarter
    today: date
    currency: str
    parts: list[Part]
    waiting: list[Entry]  # with no quarter yet
    later: list[Entry]
    gone: list[Said]
    problems: list[tuple[str, str]]  # (what isn't on the plan, why)
    closed: list[str]  # sources this person can't open
    notes: list[tuple[str, str]]
    hidden_shown: int = 0  # lines the client's version has from those

    @property
    def end(self) -> Quarter:
        return self.start.plus(QUARTERS - 1)

    @property
    def label(self) -> str:
        """ "January to December 2027"."""
        first, last = self.start.first, self.end.last
        year = "" if first.year == last.year else f" {first.year}"
        return f"{first:%B}{year} to {last:%B %Y}"

    @property
    def entries(self) -> list[Entry]:
        """What the total covers: everything in the four quarters."""
        return [e for p in self.parts for e in p.entries]

    @property
    def total(self) -> Total:
        return Total.of(self.entries)

    @property
    def everything(self) -> list[Entry]:
        return [*self.entries, *self.waiting, *self.later]

    def find(self, token: str) -> Line | None:
        return next((x for e in self.everything for x in e.lines if x.token == token), None)

    @property
    def for_client(self) -> list[Entry]:
        return [e for e in (*self.entries, *self.waiting) if e.first.shown]

    @property
    def later_shown(self) -> int:
        """Lines ticked for the client that fall after this plan, so its version leaves them out."""
        return sum(e.first.shown for e in self.later)


def build(
    conn,
    tenant,
    *,
    opens: Iterable[str] = tuple(SOURCES),
    start: Quarter | None = None,
    now: datetime | None = None,
) -> Plan:
    """The plan from ``start``, with the sources in ``opens``: the ones whoever is looking may open."""
    live, now = now is None, now or datetime.now(UTC)
    today, opens = now.date(), {*opens, OWN}
    start = start or default_start(today)
    snap = TenantSnapshot(conn, tenant)
    rows = said(conn, tenant["id"])
    found = {
        LAPTOP: lambda: _laptops(conn, tenant, now, snap),
        RENEWAL: lambda: _renewals(conn, tenant, now, snap),
        CHANGE: lambda: _changes(conn, tenant, now, live),
        PROJECT: lambda: _projects(conn, tenant, now, snap),
        OWN: lambda: Found([_own(r) for r in rows.values() if r.source == OWN]),
    }
    lines: list[Line] = []
    gone: list[Said] = []
    problems, notes = [], []
    for source, look in found.items():
        if source not in opens:
            continue
        got = look()
        notes += got.notes
        if got.problem:
            ticked = sum(r.shown for r in rows.values() if r.source == source)
            left_out = f" The client's version is missing {plural(ticked, 'line')} from there." if ticked else ""
            problems.append((SOURCES[source], got.problem + left_out))
            continue
        for x in got.lines:
            x.said = r if (r := rows.get(x.token)) and _still_about(r, x) else None
        known = {x.token for x in got.lines}
        gone += [r for r in rows.values() if r.source == source and r.token not in known]
        lines += got.lines
    placed: dict[int, list[Line]] = {n: [] for n in range(QUARTERS)}
    waiting, later, last = [], [], start.plus(QUARTERS - 1)
    end = places(today)[-1]
    for x in lines:
        if x.waits and (x.said is None or x.source == PROJECT):
            continue
        q = x.quarter
        if q is None:
            waiting.append(x)
        elif q > last:
            if q <= end or x.moved:
                later.append(x)
        else:
            placed[max(q.year * 4 + q.n - start.year * 4 - start.n, 0)].append(x)
    parts = []
    for n, mine in placed.items():
        q = start.plus(n)
        early = n == 0 and any(x.quarter < start for x in mine)
        parts.append(Part(q, f"Up to the end of {q.last:%B %Y}" if early else q.label, _entries(mine, start)))
    closed = [s for s in SOURCES if s not in opens]
    return Plan(
        start,
        today,
        licences.currency(conn),
        parts,
        _entries(waiting, start),
        _entries(later, start),
        gone,
        problems,
        closed,
        notes,
        sum(r.shown for r in rows.values() if r.source in closed),
    )


def _own(r: Said) -> Line:
    return Line(OWN, r.ref, r.title, r.title, r.detail, r.detail)


def _still_about(r: Said, x: Line) -> bool:
    """Not when it was said of a subscription's last renewal, by the rule everything handed on goes by."""
    if x.source != RENEWAL or x.lapsed or not r.due or not x.due:
        return True
    return x.due <= date.fromisoformat(r.due) + item_states.NEXT_TIME


# -- What somebody typed --------------------------------------------------------------------------------


def parse_price(raw: str) -> tuple[float | None, str]:
    """A price as typed, None for an empty box, and what's wrong with it."""
    text = raw.strip().lstrip("£$€").replace(",", "").strip()
    if not text:
        return None, ""
    if not re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,2})?", text):
        return None, "Type the price as a number, such as 1200 or 1200.50."
    price = float(text)
    if price == 0:
        return None, "A price can't be 0. Leave it empty if it isn't priced."
    return (price, "") if price <= PRICE_MAX else (None, "That price is too high.")


def money_in(text: str, price: float | None = None) -> str:
    """What reads as money in words the client will see, or "". A 4K screen isn't."""
    if found := renewals.MONEY.search(re.sub(r"\b[458]K\b", "", text, flags=re.I)):
        return found[0].strip()
    if price is None or price < renewals.A_COUNT:
        return ""
    numbers = re.findall(r"\d+(?:,\d{3})*", text)
    return next((n for n in numbers if int(n.replace(",", "")) == int(price)), "")


def check_own(title: str, detail: str, price: float | None) -> tuple[str, str, str]:
    """The words of a line of the MSP's own, tidied, and what's wrong with them."""
    title, detail = one_line(title)[:TITLE_MAX], one_line(detail)[:DETAIL_MAX]
    if not title:
        return title, detail, "Say what it is."
    for words in (title, detail):
        if amount := money_in(words, price):
            return (
                title,
                detail,
                f"The client can read this, so put the price in its own box. “{amount}” looks like one.",
            )
    return title, detail, ""


# -- What the client gets -------------------------------------------------------------------------------


@dataclass(frozen=True)
class ClientLine:
    title: str
    detail: str
    price: float | None  # typed as the client's, and ticked
    ends: bool = False
    agreed: bool = False


@dataclass(frozen=True)
class ClientQuarter:
    label: str
    lines: tuple[ClientLine, ...]


@dataclass(frozen=True)
class ClientPlan:
    """The plan for the client: only what's named here can be on it."""

    client: str
    label: str
    quarters: tuple[ClientQuarter, ...]
    currency: str
    prepared: date

    @property
    def lines(self) -> list[ClientLine]:
        return [x for q in self.quarters for x in q.lines]

    @property
    def total(self) -> float | None:
        prices = [x.price for x in self.lines if x.price is not None]
        return round(sum(prices), 2) if prices else None

    @property
    def unpriced(self) -> int:
        return sum(x.price is None and not x.ends for x in self.lines)


def client_copy(tenant, plan: Plan) -> ClientPlan | None:
    """The lines ticked for the client, or None when none is."""
    quarters = [ClientQuarter(p.label, _for_client(p.entries)) for p in plan.parts]
    quarters.append(ClientQuarter("Date to be agreed", _for_client(plan.waiting)))
    quarters = tuple(q for q in quarters if q.lines)
    return ClientPlan(tenant["name"], plan.label, quarters, plan.currency, plan.today) if quarters else None


def _for_client(entries: list[Entry]) -> tuple[ClientLine, ...]:
    return tuple(
        ClientLine(
            e.client_title,
            e.client_detail,
            e.price if e.first.price_shown else None,
            e.first.ends,
            e.first.agreed,
        )
        for e in entries
        if e.first.shown
    )


def lead(plan: Plan) -> str:
    """The answer in a sentence, for staff."""
    total, n = plan.total, len(plan.entries)
    if not n:
        return f"Nothing is planned for {plan.label} yet."
    if total.amount is None:
        return f"{counted(n, 'line')} for {plan.label}, none of them priced."
    out = f"{money(total.amount, plan.currency, 2)} for {plan.label}"
    return f"{out}, with {plural(total.unpriced, 'line')} not priced." if total.unpriced else f"{out}."
