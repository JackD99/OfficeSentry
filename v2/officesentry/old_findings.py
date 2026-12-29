"""Old findings (page in ``web/old_findings.py``): what's been open for over ``DAYS`` days, by check, at every client,
and what the team decided about it.

An old finding needs a decision until it has one of these, and has it only for as long as it's true:

* **with someone** (``HELD``): it was handed to somebody who can still open it (``findings.handed_to``, as on My work);
* **in a project** (``PLANNED``): its check is among the reasons for a project that's proposed or agreed at the client
  (``projects.py``). A project that's declined, or that no longer has enough work in it, plans nothing;
* **not part of our service** (``OUTSIDE``): somebody said so (``findings.outside_at``).

The fourth, accepting the risk, takes a finding off the open ones until its review date, here as everywhere else.

**What isn't part of the service is still a problem.** That's a note for the team. The finding stays open, and the
grade, our standard, the reviews, the insurance answers and every count of findings are worked out without reading it.
Clients aren't told.

"Over 90 days" is counted as the Findings page's own "Open over 90 days" counts it, so the two agree.

A **decision** is made once for one check's findings at the clients somebody ticked, and kept (``finding_decisions``)
with what each finding said before, so that it can be undone as one. What has changed since is left as it is.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cached_property

from . import findings, jobs, projects, roles, standards, store
from .checks import RULES, SEVERITY_RANK
from .text import counted, day

DAYS = 90
HELD, PLANNED, OUTSIDE, NEEDS = "held", "planned", "outside", "needs"
STATES = {
    NEEDS: "Need a decision",
    HELD: "With someone",
    PLANNED: "In a project",
    OUTSIDE: "Not part of our service",
}
HAND, PROJECT, ACCEPT, OUT = "hand", "project", "accept", "outside"  # what can be decided
SEVERE = findings.NEEDS_OWNER
OPENS = "reports.security"  # what somebody needs at a client to be handed its findings
PLANS = ("proposed", "agreed")  # a project somebody has taken up
RECENT = 10  # decisions listed, newest first
_RULES = {r.key: r for r in RULES}


def title_of(rule_key: str) -> str:
    return _RULES[rule_key].problem if rule_key in _RULES else rule_key


@dataclass
class Old:
    """One old finding, and what was decided about it."""

    row: dict
    tenant: dict
    state: str
    said: str = ""  # who has it, which project, or who said it's outside the service
    project: str = ""  # the project it could go in or is in, by key

    @property
    def id(self) -> int:
        return self.row["id"]

    @property
    def severe(self) -> bool:
        return self.row["severity"] in SEVERE


def _worst(found: Iterable[Old]) -> str:
    return min((o.row["severity"] for o in found), key=lambda s: SEVERITY_RANK.get(s, len(SEVERITY_RANK)))


@dataclass
class AtClient:
    """A check's old findings at one client."""

    tenant: dict
    found: list[Old]
    beyond: str = ""  # the client's standard, when it leaves the check out

    @cached_property
    def severity(self) -> str:
        return _worst(self.found)

    @cached_property
    def oldest(self) -> str:
        return min(o.row["first_seen"] for o in self.found)

    @property
    def said(self) -> list[str]:
        return list(dict.fromkeys(o.said for o in self.found if o.said))


@dataclass
class Group:
    """One check's old findings, at every client that has some."""

    key: str
    clients: list[AtClient]

    @property
    def title(self) -> str:
        return title_of(self.key)

    @property
    def category(self) -> str:
        return _RULES[self.key].category if self.key in _RULES else ""

    @cached_property
    def found(self) -> list[Old]:
        return [o for c in self.clients for o in c.found]

    @cached_property
    def severity(self) -> str:
        return _worst(self.found)

    @cached_property
    def oldest(self) -> str:
        return min(c.oldest for c in self.clients)

    @property
    def beyond(self) -> list[AtClient]:
        """The clients whose standard leaves this check out: a hint that it may not be part of what they pay for."""
        return [c for c in self.clients if c.beyond]


@dataclass
class Backlog:
    found: list[Old]
    beyond: dict[tuple[int, str], str]  # the client's standard, by client and check, where it leaves the check out
    now: datetime
    accepted: int = 0  # as old, and accepted as risks: they aren't open, so they're in none of the figures
    unplanned: list[dict] = field(default_factory=list)  # clients whose projects couldn't be worked out

    def having(self, state: str) -> list[Old]:
        return [o for o in self.found if o.state == state]

    def count(self, state: str) -> int:
        return len(self.having(state))

    @property
    def severe(self) -> int:
        """How many critical and high ones still need a decision."""
        return sum(o.severe for o in self.having(NEEDS))

    def groups(self, state: str = NEEDS) -> list[Group]:
        """By check: the worst first, then the oldest."""
        by_check: dict[str, dict[int, list[Old]]] = {}
        for o in self.having(state):
            by_check.setdefault(o.row["rule_key"], {}).setdefault(o.tenant["id"], []).append(o)
        out = []
        for key, at in by_check.items():
            clients = [AtClient(own[0].tenant, own, self.beyond.get((tid, key), "")) for tid, own in at.items()]
            clients.sort(key=lambda c: (_rank(c.severity), c.oldest, c.tenant["name"].lower()))
            out.append(Group(key, clients))
        return sorted(out, key=lambda grp: (_rank(grp.severity), grp.oldest, grp.title.lower()))


def _rank(severity: str) -> int:
    return SEVERITY_RANK.get(severity, len(SEVERITY_RANK))


def before(now: datetime) -> str:
    """The first day that isn't old: a finding first seen before it has been open for over ``DAYS`` days."""
    return (now.date() - timedelta(days=DAYS)).isoformat()


def _holds(conn) -> Callable[[int | None, int], bool]:
    """Whether somebody a finding was handed to can still look after it at a client. Each is looked up once."""
    can: dict[tuple[int, int], bool] = {}

    def holds(user_id: int | None, tenant_id: int) -> bool:
        if user_id is None:
            return False
        if (user_id, tenant_id) not in can:
            can[user_id, tenant_id] = roles.on_the_team(conn, user_id, OPENS, tenant_id)
        return can[user_id, tenant_id]

    return holds


def with_plans(conn, tenants) -> list:
    """The clients with a project somebody has taken up: the only ones whose projects say anything of a finding."""
    taken = conn.execute(f"SELECT tenant_id FROM project_status WHERE status IN ({','.join('?' * len(PLANS))})", PLANS)
    ids = {r["tenant_id"] for r in taken}
    return [t for t in tenants if t["id"] in ids]


def to_decide(conn, tenants, now: datetime | None = None) -> int:
    """How many checks have old findings that still need a decision, which is how many decisions there are to make:
    ``len(collect(...).groups(NEEDS))``, for a page that shows only that figure, without reading each finding."""
    now = now or datetime.now(UTC)
    ids = [t["id"] for t in tenants]
    rows = conn.execute(
        "SELECT DISTINCT tenant_id, rule_key, handed_to FROM findings"
        f" WHERE tenant_id IN ({','.join('?' * len(ids))}) AND {findings.IS_OPEN} AND first_seen < ?"
        " AND outside_at IS NULL",
        (*ids, now.strftime(findings.ISO), before(now)),
    ).fetchall()
    places, _ = _projects(conn, with_plans(conn, tenants))
    planned = {at for at, rec in places.items() if rec.status in PLANS}
    holds = _holds(conn)
    return len(
        {
            r["rule_key"]
            for r in rows
            if (r["tenant_id"], r["rule_key"]) not in planned and not holds(r["handed_to"], r["tenant_id"])
        }
    )


def collect(conn, tenants, now: datetime | None = None, rule_key: str = "") -> Backlog:
    """Every old finding of ``tenants``, or those of one check, with what was decided. Callers pass only the clients
    whose findings the person may open."""
    now = now or datetime.now(UTC)
    clients = {t["id"]: dict(t) for t in tenants}
    if not clients:
        return Backlog([], {}, now)
    marks = ",".join("?" * len(clients))
    rows = conn.execute(
        f"SELECT * FROM findings WHERE tenant_id IN ({marks}) AND {findings.IS_OPEN} AND first_seen < ?"
        + (" AND rule_key = ?" if rule_key else "")
        + " ORDER BY first_seen, id",
        (*clients, now.strftime(findings.ISO), before(now), *([rule_key] if rule_key else [])),
    ).fetchall()
    accepted = conn.execute(
        f"SELECT COUNT(*) FROM findings WHERE tenant_id IN ({marks}) AND resolved_at IS NULL AND first_seen < ?"
        f" AND NOT ({findings.IS_OPEN})",
        (*clients, before(now), now.strftime(findings.ISO)),
    ).fetchone()[0]
    having = {r["tenant_id"] for r in rows}
    places, unplanned = _projects(conn, [t for t in tenants if t["id"] in having])
    names = {r["id"]: r["username"] for r in conn.execute("SELECT id, username FROM users")}
    holds = _holds(conn)
    found = []
    for r in rows:
        old = Old(r, clients[r["tenant_id"]], NEEDS)
        rec = places.get((r["tenant_id"], r["rule_key"]))
        old.project = rec.project.key if rec else ""
        if holds(r["handed_to"], r["tenant_id"]):
            old.state = HELD
            old.said = names[r["handed_to"]] + (f", by {day(r['do_by'])}" if r["do_by"] else ", no date")
        elif r["outside_at"]:
            old.state = OUTSIDE
            why = f": {r['outside_note']}" if r["outside_note"] else ""
            old.said = f"{r['outside_by']}, {day(r['outside_at'])}{why}"
        elif rec and rec.status in PLANS:
            old.state, old.said = PLANNED, f"{rec.project.title} ({rec.status_label.lower()})"
        found.append(old)
    return Backlog(found, _beyond(conn, having, {r["rule_key"] for r in rows}), now, accepted, unplanned)


def _projects(conn, tenants) -> tuple[dict[tuple[int, str], projects.Recommendation], list[dict]]:
    """The project each check is a reason for, by client and check, and the clients they aren't known for."""
    out, without = {}, []
    for row in projects.pipeline(conn, tenants).rows if tenants else ():
        if row.note:
            without.append(row.tenant)
        for rec in row.recommendations:
            for reason in rec.reasons:
                if reason.check:
                    out[row.tenant["id"], reason.check] = rec
    return out, without


def _beyond(conn, tenant_ids: Collection[int], keys: Collection[str]) -> dict[tuple[int, str], str]:
    out = {}
    for tenant_id, held_to in standards.of_clients(conn, tenant_ids).items():
        promised = set(standards.promised(held_to))
        name = " and ".join(s.name for s in held_to)
        out |= {(tenant_id, key): name for key in keys if key not in promised}
    return out


def also_planned(backlog: Backlog, covered: Iterable[Old]) -> int:
    """How many old findings of other checks a project would take along: they're reasons for the same one."""
    going = {(o.tenant["id"], o.project) for o in covered}
    mine = {o.id for o in covered}
    return sum(1 for o in backlog.having(NEEDS) if o.id not in mine and (o.tenant["id"], o.project) in going)


# -- Deciding ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Choice:
    """What somebody decided. Whether they may, and whether ``who`` can open the clients, is the caller's check."""

    kind: str
    note: str = ""  # why. A client reads it when it's the reason for accepting a risk
    who: dict | None = None  # who it's handed to, or who looks after the accepted risk
    until: str = ""  # YYYY-MM-DD: do it by, or look at the risk again

    @property
    def said(self) -> str:
        name = self.who["username"] if self.who else ""
        if self.kind == HAND:
            return f"Handed to {name}, to do by {day(self.until)}"
        if self.kind == ACCEPT:
            return f"Risk accepted until {day(self.until)}" + (f", looked after by {name}" if name else "")
        return "Planned as a project" if self.kind == PROJECT else STATES[OUTSIDE]


def decide(conn, choice: Choice, covered: list[Old], by: str) -> int:
    """Make the decision for these findings of one check, and keep it. Call it in a transaction, with findings read in
    it that still need one. Returns the decision's id."""
    now = datetime.now(UTC).strftime(findings.ISO)
    decision = conn.execute(
        "INSERT INTO finding_decisions (kind, rule_key, said, note, made_by, made_at) VALUES (?, ?, ?, ?, ?, ?)",
        (choice.kind, covered[0].row["rule_key"], choice.said, choice.note, by, now),
    ).lastrowid
    at: dict[int, list[Old]] = {}
    for o in covered:
        at.setdefault(o.tenant["id"], []).append(o)
    for tenant_id, own in at.items():
        planned = _plan(conn, tenant_id, own[0].project, by) if choice.kind == PROJECT else {}
        for o in own:
            conn.execute(
                "INSERT INTO finding_decision_items (decision_id, finding_id, tenant_id, before) VALUES (?, ?, ?, ?)",
                (decision, o.id, tenant_id, json.dumps(planned or _change(conn, choice, o, by))),
            )
        if choice.kind == HAND:
            jobs.follow(conn, own[0].tenant, [o.id for o in own])  # and what's coming up about the same thing
    return decision


def _change(conn, choice: Choice, o: Old, by: str) -> dict:
    """Decide about one finding. Returns what to put back, and what it says now (``at``), to tell whether it has
    changed since."""
    column, was = "", {}
    if choice.kind == HAND:
        was = {c: o.row[c] for c in jobs.HELD}
        findings.hand(conn, o.id, choice.who["id"], by)
        findings.do_by(conn, o.id, choice.until)
        column = "handed_at"
    elif choice.kind == ACCEPT:
        owner = choice.who["id"] if choice.who else None
        findings.accept_within(conn, o.id, by, choice.note, f"{choice.until}T00:00:00Z", owner)
        column = "accepted_at"
    else:
        findings.outside(conn, o.id, by, choice.note)
        column = "outside_at"
    now = conn.execute(f"SELECT {column} FROM findings WHERE id = ?", (o.id,)).fetchone()[0]
    return {"was": was, "at": now, "who": choice.who["id"] if choice.who else None}


def _plan(conn, tenant_id: int, key: str, by: str) -> dict:
    """Take a project up at a client, keeping the account manager's note."""
    was = projects.statuses(conn, tenant_id).get(key) or {}
    projects.set_status(conn, tenant_id, key, PLANS[0], was.get("note") or "", by)
    now = projects.statuses(conn, tenant_id)[key]
    return {"project": key, "was": {c: was.get(c) for c in ("status", "note")}, "at": now["updated_at"]}


# -- Undoing -----------------------------------------------------------------------------------------------


@dataclass
class Decision:
    """A decision as one person sees it: only the clients whose findings they may open."""

    row: dict
    standing: int  # its findings that are open and still as it left them
    clients: int
    undoable: int = 0  # those at clients where they may undo it

    @property
    def title(self) -> str:
        return title_of(self.row["rule_key"])


def recent(
    conn, tenant_ids: Collection[int], may_undo: Callable[[str, int], bool], limit: int = RECENT
) -> list[Decision]:
    """The latest decisions with something left to undo at these clients, newest first. ``may_undo`` says whether the
    person may undo this kind of decision at a client."""
    if not tenant_ids:
        return []
    out = []
    marks = ",".join("?" * len(tenant_ids))
    for d in conn.execute(
        "SELECT * FROM finding_decisions WHERE id IN (SELECT decision_id FROM finding_decision_items"
        f" WHERE undone_at IS NULL AND tenant_id IN ({marks})) ORDER BY id DESC",
        tuple(tenant_ids),
    ).fetchall():
        left = [i for i in _items(conn, d) if i["tenant_id"] in tenant_ids]
        if left:
            may = sum(may_undo(d["kind"], i["tenant_id"]) for i in left)
            out.append(Decision(dict(d), len(left), len({i["tenant_id"] for i in left}), may))
        if len(out) == limit:
            break
    return out


def _items(conn, decision) -> list[dict]:
    """The findings of a decision that are open and say what it made them say: not those fixed since, or decided
    again."""
    rows = conn.execute(
        "SELECT i.before, f.* FROM finding_decision_items i JOIN findings f ON f.id = i.finding_id"
        " WHERE i.decision_id = ? AND i.undone_at IS NULL AND f.resolved_at IS NULL",
        (decision["id"],),
    ).fetchall()
    out, plans = [], {}
    for r in map(dict, rows):
        r["before"] = json.loads(r["before"])
        at, kind = r["before"]["at"], decision["kind"]
        if kind == PROJECT:
            if r["tenant_id"] not in plans:
                plans[r["tenant_id"]] = projects.statuses(conn, r["tenant_id"])
            now = plans[r["tenant_id"]].get(r["before"]["project"]) or {}
            same = now.get("status") == PLANS[0] and now.get("updated_at") == at
        elif kind == HAND:
            same = r["handed_at"] == at and r["handed_to"] == r["before"]["who"]
        else:
            same = r["accepted_at" if kind == ACCEPT else "outside_at"] == at
        if same:
            out.append(r)
    return out


def undo(conn, decision_id: int, tenant_ids: Collection[int], by: str) -> tuple[dict | None, dict[int, int]]:
    """Take back a decision at these clients, where it still stands. Call it in a transaction. Returns the decision, and
    how many findings it was undone for at each client."""
    decision = conn.execute("SELECT * FROM finding_decisions WHERE id = ?", (decision_id,)).fetchone()
    if decision is None:
        return None, {}
    now = datetime.now(UTC).strftime(findings.ISO)
    at: dict[int, list[dict]] = {}
    for r in _items(conn, decision):
        if r["tenant_id"] in tenant_ids:
            at.setdefault(r["tenant_id"], []).append(r)
    for tenant_id, rows in at.items():
        if decision["kind"] == PROJECT:
            was = rows[0]["before"]["was"]
            projects.set_status(
                conn, tenant_id, rows[0]["before"]["project"], was["status"] or "suggested", was["note"] or "", by
            )
        for r in rows:
            if decision["kind"] == HAND:
                findings.keep(conn, r["id"], **_as_it_was(conn, r["before"]["was"]))
            elif decision["kind"] == ACCEPT:
                findings.unaccept_within(conn, r["id"], by)
            elif decision["kind"] == OUT:
                findings.outside(conn, r["id"], None)
            conn.execute(
                "UPDATE finding_decision_items SET undone_by = ?, undone_at = ?"
                " WHERE decision_id = ? AND finding_id = ?",
                (by, now, decision_id, r["id"]),
            )
        if decision["kind"] in (HAND, ACCEPT):
            jobs.follow(conn, store.get_tenant(conn, tenant_id), [r["id"] for r in rows])
    return dict(decision), {tenant_id: len(rows) for tenant_id, rows in at.items()}


def _as_it_was(conn, was: dict) -> dict:
    """Who had it before, without an account that has been deleted since."""
    there = {r["id"] for r in conn.execute("SELECT id FROM users")}
    return {c: None if c in ("handed_to", "also_handed") and v not in there else v for c, v in was.items()}


def summary(backlog: Backlog) -> str:
    """The page's opening line."""
    total, left = len(backlog.found), backlog.groups(NEEDS)
    if not total:
        return f"Nothing has been open for over {DAYS} days."
    if not left:
        return f"Every old finding has a decision. {counted(total, 'finding')} open for over {DAYS} days."
    severe = sum(any(o.severe for o in g.found) for g in left)
    worst = f", {severe:,} of them critical or high" if severe else ""
    return f"{counted(len(left), 'decision')} to make, one for each check{worst}."
