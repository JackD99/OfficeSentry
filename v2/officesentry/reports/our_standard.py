"""Every client against its own standard: the checks the MSP promised to keep passing (``standards.py``).

Each promised check is one of these for a client, from the same results as the check matrix (``rollups.check_matrix``):

* **met**: it passed, and everything it's about was read lately;
* **missing**: it found something nobody agreed to leave;
* **exception**: everything it found is an accepted risk, until that risk's review date;
* **unread**: it couldn't run, or it passed without all of it having been read (``rollups.unsure``). Never met;
* **nothing**: the client has none of the service it's about, so it's left out of the count.

It **slipped** when it's missing now and was met or an exception ``MONTH`` ago, judged with today's checks on the data
held that day. A day that can't be read says nothing. The grade isn't involved, and nothing is stored but the rows of
``summary_cache``.

A promised check of our own (``own_checks.py``) is read from its stored results. Only somebody who opens all of its
report at that client is told about it: to anybody else it's "One of our own checks", as unread, so it's never counted
as met. It has no slip, and the client's review only counts it among those the review doesn't cover.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from .. import own_checks, standards
from ..checks import SEVERITY_RANK, evaluate
from ..findings import ISO, acceptances, accepted_at, by_key
from ..snapshot import TenantSnapshot
from ..text import listed, plural, verb
from . import precomputed, registry, rollups
from .precomputed import MONTH, MONTH_AGO, PENDING, Rows
from .tables import Table

MET, MISSING, EXCEPTION, UNREAD, NOTHING = "met", "missing", "exception", "unread", "nothing"
STATES = {
    MISSING: "Missing",
    UNREAD: "Couldn't be read",
    EXCEPTION: "Exception",
    MET: "Met",
    NOTHING: "Nothing to check",
}
BELOW, UNSURE, MEETS, WITHOUT, WAITING = "below", "unsure", "meets", "without", "waiting"
RESULTS = {
    BELOW: "Below standard",
    UNSURE: "Can't tell yet",
    MEETS: "Meets it",
    WITHOUT: "No standard",
    WAITING: PENDING,
}
SLIPPED = "slipped"
NOT_LISTED = "No result for this check yet"
OWN_AREA = "Our own checks"
OWN_STATES = {
    own_checks.PASS: MET,
    own_checks.FAIL: MISSING,
    own_checks.ACCEPTED: EXCEPTION,
    own_checks.UNAVAILABLE: UNREAD,
    own_checks.WAITING: UNREAD,
}
Opens = Callable[[int], Callable[[str], bool]]  # by client: whether the reader opens a report there


def _nothing(_tenant_id: int) -> Callable[[str], bool]:
    return lambda _key: False


@dataclass(frozen=True)
class Agreed:
    """One accepted risk behind an exception."""

    subject: str
    by: str
    note: str
    at: str
    until: str | None  # when to look at it again


@dataclass
class Item:
    """One promised check at one client."""

    key: str  # "" for one of our own that the reader can't open
    title: str
    category: str
    state: str
    summary: str = ""  # what was found, or why it couldn't be read
    severity: str | None = None
    count: int = 0  # accounts or items to put right
    slipped: bool = False
    agreed: list[Agreed] = field(default_factory=list)

    @property
    def label(self) -> str:
        return STATES[self.state]

    @property
    def own(self) -> bool:
        return self.category == OWN_AREA


@dataclass
class ClientRow:
    tenant: dict
    held_to: list[standards.Standard]
    items: list[Item] = field(default_factory=list)
    note: str = ""  # why there are no results
    waiting: bool = False  # the worker is still working them out

    @property
    def result(self) -> str:
        if not self.held_to:
            return WITHOUT
        if self.waiting:
            return WAITING
        if self.having(MISSING):
            return BELOW
        if self.note or self.having(UNREAD) or not self.total:
            return UNSURE
        return MEETS

    @property
    def label(self) -> str:
        return RESULTS[self.result]

    @property
    def standard(self) -> str:
        return " and ".join(s.name for s in self.held_to)

    def having(self, state: str) -> list[Item]:
        """The checks in one state, in the checks' own order; what's missing, the worst first."""
        items = [i for i in self.items if i.state == state]
        return sorted(items, key=lambda i: SEVERITY_RANK.get(i.severity, 9)) if state == MISSING else items

    @property
    def slipped(self) -> list[Item]:
        return [i for i in self.items if i.slipped]

    @property
    def total(self) -> int:
        """The promised checks there's something to check for."""
        return sum(1 for i in self.items if i.state != NOTHING)

    @property
    def sentence(self) -> str:
        """The client in a line: what's missing, what couldn't be read, and what's agreed."""
        if self.note:
            return f"Nothing can be said about {self.standard} yet: {self.note[0].lower()}{self.note[1:].rstrip('.')}."
        met, missing, unread, agreed = (len(self.having(s)) for s in (MET, MISSING, UNREAD, EXCEPTION))
        if not self.total:
            return f"There's nothing to check here for {self.standard}."
        parts = [f"{met} of {plural(self.total, 'check')} in {self.standard} {verb(met, 'is', 'are')} met"]
        if missing:
            parts.append(f"{missing} {verb(missing, 'is', 'are')} missing")
        if unread:
            parts.append(f"{unread} couldn't be read")
        if agreed:
            parts.append(f"{agreed} {verb(agreed, 'is an agreed exception', 'are agreed exceptions')}")
        return listed(parts, len(parts)) + "."


@dataclass
class OurStandard:
    rows: list[ClientRow]
    since: datetime  # what slipped is counted from here
    generated_at: datetime

    def having(self, show: str) -> list[ClientRow]:
        """The clients behind a figure: a result, or ``SLIPPED``."""
        return [r for r in self.rows if (r.slipped if show == SLIPPED else r.result == show)]

    @property
    def held(self) -> int:
        """How many clients have a standard."""
        return sum(1 for r in self.rows if r.held_to)

    @property
    def sentence(self) -> str:
        below, unsure = len(self.having(BELOW)), len(self.having(UNSURE))
        whole = plural(self.held, "client")
        if below:
            text = f"{below} of {whole} {verb(below, 'is', 'are')} below what you promised."
        elif self.having(MEETS):
            text = "No client is known to be below what you promised."
        else:
            text = "Nothing can be said yet."
        if unsure:
            text += f" {plural(unsure, 'client')} can't be judged until everything has been read."
        return text

    def to_tables(self) -> list[Table]:
        """Every client, every promised check, and every risk agreed behind an exception."""
        clients, checks, agreed = [], [], []
        for r in self.rows:
            name = r.tenant["name"]
            counts = [len(r.having(s)) for s in (MET, MISSING, EXCEPTION, UNREAD, NOTHING)]
            told = bool(r.items)
            clients.append(
                [name, r.tenant["tenant_ref"], r.standard, r.label]
                + ([*counts, len(r.slipped)] if told else [""] * 6)
                + [r.note]
            )
            for i in r.items:
                checks.append(
                    [name, i.category, i.title, i.label, "Yes" if i.slipped else "", i.summary, i.count or ""]
                )
                agreed += [
                    [name, i.title, a.subject, a.by, a.note, a.at[:10], (a.until or "")[:10] or "No date"]
                    for a in i.agreed
                ]
        slipped = f"Slipped since {self.since:%Y-%m-%d}"
        return [
            Table(
                "Clients",
                ["Client", "Tenant ID", "Standard", "Result", "Met", "Missing", "Exceptions", "Couldn't be read"]
                + ["Nothing to check", slipped, "Note"],
                clients,
            ),
            Table("Checks", ["Client", "Area", "Check", "Result", slipped, "What was found", "To put right"], checks),
            Table(
                "Exceptions",
                ["Client", "Check", "Account or item", "Agreed by", "Why", "Agreed on", "Look again"],
                agreed,
            ),
        ]


RULES = {r.key: r for r in standards.RULES}
# Where a check with nothing to look at really has nothing: no mailboxes, no SharePoint, no teams. Anywhere else (no
# Intune, no Conditional Access, no computers enrolled) what was promised still isn't known to be so, and it's unread.
SERVICES = frozenset({"Email", "Storage", "Sharing", "Groups"})


def _state(key: str, cell: rollups.CheckCell) -> str:
    if cell.status == "fail":
        return MISSING
    if cell.status == "accepted":
        return EXCEPTION
    if cell.status == "pass":
        return UNREAD if cell.unsure else MET
    return NOTHING if cell.absent and RULES[key].category in SERVICES else UNREAD


def _name(key: str, state: str) -> str:
    """What to call a check in this state: by its problem while there is one, agreed or not."""
    return RULES[key].problem if state in (MISSING, EXCEPTION) else RULES[key].title


def _agreed(conn, tenant_ids: Collection[int], now: datetime) -> dict[tuple[int, str], list[Agreed]]:
    """The risks accepted now, by client and check, the soonest to look at again first."""
    out: dict[tuple[int, str], list[Agreed]] = {}
    marks = ",".join("?" * len(tenant_ids))
    for r in conn.execute(
        "SELECT * FROM findings WHERE resolved_at IS NULL AND accepted_at IS NOT NULL"
        f" AND (accepted_until IS NULL OR accepted_until > ?) AND tenant_id IN ({marks})"
        " ORDER BY accepted_until IS NULL, accepted_until, subject COLLATE NOCASE",
        (now.strftime(ISO), *tenant_ids),
    ):
        out.setdefault((r["tenant_id"], r["rule_key"]), []).append(
            Agreed(
                r["subject"], r["accepted_by"] or "", r["accepted_note"] or "", r["accepted_at"], r["accepted_until"]
            )
        )
    return out


def build(
    conn, tenants, now: datetime | None = None, wait: float | None = None, opens: Opens = _nothing
) -> OurStandard:
    """Every client of ``tenants`` against its standard, those below first. ``now`` and ``wait`` are
    ``rollups.check_matrix``'s: without ``now`` the stored rows are used while they're current. ``opens`` is what the
    reader opens at each client, for our own checks: without it they're only said to be there."""
    live, now = now is None, now or datetime.now(UTC)
    since = now - MONTH
    held_to = standards.of_clients(conn, [t["id"] for t in tenants])
    judged = [t for t in tenants if t["id"] in held_to]
    late: list = []
    if live and wait is not None:
        judged, late = precomputed.ready(conn, judged, ("checks", MONTH_AGO), wait)
    matrix = rollups.check_matrix(conn, judged, None if live else now)
    earlier = before(conn, judged, None if live else now)
    agreed = _agreed(conn, [t["id"] for t in judged], now)
    ours = own_checks.results(conn, [t["id"] for t in judged], now)
    known = {c.key: c for c in own_checks.every(conn)}
    rows = []
    for found in matrix.rows:
        tid = found.tenant["id"]
        row = ClientRow(found.tenant, held_to[tid], note=found.note)
        if not found.note:
            then = earlier.get(tid, {})
            own = {r.check.key: r for r in ours.get(tid, ())}
            for key in standards.promised(row.held_to):
                if key in known:
                    row.items.append(_own_item(known[key], own.get(key), opens(tid)))
                    continue
                row.items.append(_item(key, found.cells.get(key), then.get(key), agreed.get((tid, key), [])))
        rows.append(row)
    rows += [ClientRow(dict(t), held_to[t["id"]], note=PENDING, waiting=True) for t in late]
    rows += [ClientRow(dict(t), []) for t in tenants if t["id"] not in held_to]
    order = list(RESULTS)
    rows.sort(key=lambda r: (order.index(r.result), -len(r.having(MISSING)), r.tenant["name"].lower()))
    return OurStandard(rows, since, now)


def _item(key: str, cell: rollups.CheckCell | None, then: str | None, agreed: list[Agreed]) -> Item:
    rule = RULES[key]
    if cell is None:
        return Item(key, rule.title, rule.category, UNREAD, NOT_LISTED)
    state = _state(key, cell)
    slipped = state == MISSING and then in (MET, EXCEPTION)
    held = agreed if state in (MISSING, EXCEPTION) else []
    return Item(
        key,
        _name(key, state),
        rule.category,
        state,
        cell.unsure or cell.summary,
        cell.severity,
        cell.count,
        slipped,
        held,
    )


def _own_item(check: own_checks.Check, found: own_checks.Result | None, opens: Callable[[str], bool]) -> Item:
    if not registry.opens_all(check.report, opens):
        return Item("", "One of our own checks", OWN_AREA, UNREAD, "You can't open the report it's made from")
    if found is None:
        return Item(
            check.key, check.title, OWN_AREA, UNREAD, f"This check isn't for this client. It's for: {check.who}"
        )
    agreed = [
        Agreed(f["subject"], f["accepted_by"] or "", f["accepted_note"] or "", f["accepted_at"], f["accepted_until"])
        for f in sorted(found.accepted, key=lambda f: f["accepted_until"] or "9999")
    ]
    state = OWN_STATES[found.state]
    return Item(
        check.key,
        check.problem if state in (MISSING, EXCEPTION) else check.title,
        OWN_AREA,
        state,
        found.summary,
        check.severity if state == MISSING else None,
        len(found.open),
        agreed=agreed if state in (MISSING, EXCEPTION) else [],
    )


# -- In the client's own review --------------------------------------------------------------------


@dataclass(frozen=True)
class Promise:
    """One promised check as the client reads it. Who agreed an exception, and why, isn't here."""

    key: str
    title: str
    state: str
    summary: str = ""
    until: str | None = None  # the first of its accepted risks to look at again


@dataclass(frozen=True)
class InReview:
    """How a client stands against its standard, for its monthly review: nothing about anybody else, and no notes."""

    standard: str
    items: tuple[Promise, ...]
    left_out: int = 0  # promised checks the reviewer, or the client portal's choices, keep out of this copy

    def having(self, state: str) -> list[Promise]:
        return [i for i in self.items if i.state == state]

    @property
    def total(self) -> int:
        return sum(1 for i in self.items if i.state != NOTHING)

    @property
    def counted(self) -> str:
        """ "12 are met, 3 are missing and 1 couldn't be read"."""
        met, missing, unread, agreed = (len(self.having(s)) for s in (MET, MISSING, UNREAD, EXCEPTION))
        parts = [f"{met} {verb(met, 'is', 'are')} met"]
        if missing:
            parts.append(f"{missing} {verb(missing, 'is', 'are')} missing")
        if agreed:
            parts.append(f"{agreed} {verb(agreed, 'is an agreed exception', 'are agreed exceptions')}")
        if unread:
            parts.append(f"{unread} couldn't be read")
        return listed(parts, len(parts))

    def without(self, checks: Collection[str]) -> InReview:
        kept = tuple(i for i in self.items if i.key not in checks)
        return replace(self, items=kept, left_out=self.left_out + len(self.items) - len(kept))


def _rank(result) -> int:
    failing = result is not None and result.status == "fail"
    return SEVERITY_RANK.get(result.severity, 9) if failing else 9


def for_review(conn, snap: TenantSnapshot, results, accepted, now: datetime) -> InReview | None:
    """What a monthly review says about the client's standard, or None when it isn't to say anything. ``results`` and
    ``accepted`` are the review's own, with the accepted risks already set aside, so the two never disagree."""
    held_to = standards.in_review(conn, snap.tenant["id"])
    if not held_to:
        return None
    by_key = {r.key: r for r in results}
    until: dict[str, list[str]] = {}
    for r, _, life in accepted:
        until.setdefault(r.key, []).append(life.accepted_until or "")
    items = []
    keys = standards.promised(held_to)
    built_in = [k for k in keys if k in RULES]  # one of our own is made from a report the reader may not open
    # What's missing is read the worst first, as on the team's page.
    worst = sorted(built_in, key=lambda k: _rank(by_key.get(k)))
    for key in worst:
        r = by_key.get(key)
        if r is None:
            items.append(Promise(key, RULES[key].title, UNREAD, NOT_LISTED))
            continue
        absent = r.status == "unavailable" and bool(r.absent)
        cell = rollups.CheckCell(r.status, r.summary, absent=absent, unsure=rollups.unsure(snap, r, now))
        state = _state(key, cell)
        dates = [d for d in until.get(key, ()) if d] if state == EXCEPTION else []
        # What a check found can name what the exception is for, so the review only says there is one.
        said = "" if state == EXCEPTION else cell.unsure or r.summary
        items.append(Promise(key, _name(key, state), state, said, min(dates, default=None)))
    return InReview(" and ".join(s.name for s in held_to), tuple(items), len(keys) - len(built_in))


# -- A month ago -------------------------------------------------------------------------------


def before(conn, tenants, now: datetime | None = None, rebuild: bool = False) -> dict[int, dict[str, str]]:
    """What each check was at each client ``MONTH`` ago (``_state``), by the client's id: {} with nothing read by
    then. Stored like the check matrix (``precomputed``), since each takes an evaluation of every check."""
    live, now = now is None, now or datetime.now(UTC)
    stored = Rows(conn, MONTH_AGO, tenants, now, rebuild) if live else None
    out = {}
    for tenant in tenants:
        fingerprint = stored.fingerprint(tenant) if stored else ""
        states = stored.get(tenant, fingerprint) if stored else None
        if states is None:
            try:
                states = _then(conn, tenant, now - MONTH)
            except Exception:  # what slipped isn't known, and the rest of the page still is
                logging.getLogger(__name__).exception("Checks a month ago failed for tenant %s", tenant["id"])
                states = {}
            else:
                if stored:
                    stored.save(tenant, fingerprint, states)
        out[tenant["id"]] = states
    return out


def _then(conn, tenant, day: datetime) -> dict[str, str]:
    snap = TenantSnapshot(conn, tenant, as_of=day, whole=True)
    if not snap.runs:
        return {}
    at = day.strftime(ISO)
    spans = acceptances(conn, [tenant["id"]])
    accepted = {
        (r["rule_key"], r["object_id"])
        for r in conn.execute("SELECT id, rule_key, object_id FROM findings WHERE tenant_id = ?", (tenant["id"],))
        if accepted_at(spans.get(r["id"], ()), at)
    }
    out = {}
    for r in evaluate(snap, day):
        status = r.status
        if status == "fail" and r.findings and all((r.key, key) in accepted for key in by_key(r.findings)):
            status = "accepted"
        cell = rollups.CheckCell(status, "", absent=bool(r.absent), unsure=rollups.unsure(snap, r, day))
        out[r.key] = _state(r.key, cell)
    return out
