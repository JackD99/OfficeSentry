"""My work (page in ``web/my_work.py``): everything handed to someone on the team, at every client, whatever its age.

A **job** is one thing handed on: the findings of one check at one client, one thing on Coming up, a client's collection
or access that needs someone, or a client's reply. It's on the list from when it's handed on until it's done: the
finding closes or is accepted as a risk, the renewal goes through, the collection works. Nothing is stored for the list.
Findings say who holds them (``findings.handed_to``), everything else does in ``item_state`` (``item_states.py``), and
Today and Coming up read the same. Something on Coming up and the finding about it are one job (``jobs.py``), so it's
here once: as what's coming up, which has the date, or as the finding for somebody who doesn't open that.

The list is the same for the person themselves and for whoever looks after the team, so their totals agree. Only what
the reader may open is in it: ``shows(kind, tenant id)`` is Today's own rule. A job stays listed when its holder can't
do it any more, because their account has been deleted or switched off or they can no longer open it: ``Work.stuck``.

One of Microsoft's changes can be handed on before Coming up lists it (``change_plan.py``). It leaves the list when it's
marked as finished on the plan, and comes back if that's undone while it still affects the client.

Paused clients are left out, as on Today, and named.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from . import change_plan, findings, home, item_states, upcoming
from .checks import PROBLEM_NAMES
from .formatting import parse
from .severity import SEVERITY_RANK
from .text import plural, subject_label, verb

NAMED = 3  # findings named on a job before "and 4 more"
SOON = timedelta(days=7)  # a date this near puts a job before the ones without
LONGEST = timedelta(days=366)  # how far ahead a job's date can be
_NOT_LISTED = len(SEVERITY_RANK)
_LEVELS = {"critical": 0, "bad": 1, "high": 2, "now": 3, "warn": 4, "medium": 5, "low": 6}


@dataclass
class Job:
    line: home.Entry  # what Today would say of it, which also knows where it points
    held_at: str  # when it was handed on (ISO, UTC)
    do_by: date | None = None  # the day the team set for it
    items: list[upcoming.Item] = field(default_factory=list)  # when it's from Coming up: one, or mailboxes nearly full
    severity: str = ""  # its finding's, when it has one
    also: int | None = None  # who else had been handed it (jobs.py)
    planned: bool = False  # one of Microsoft's changes, marked as planned (change_plan.py)
    other: str = ""  # that person's name
    stuck: str = ""  # why its holder can't do it, set by the page, which knows who may open what

    @property
    def tenant(self) -> dict:
        return self.line.tenant

    @property
    def item(self) -> upcoming.Item | None:
        """What's coming up, the soonest when it's several."""
        return self.items[0] if self.items else None

    @property
    def holder(self) -> int | None:
        return self.line.handed_to

    @property
    def need(self) -> str:
        """What its reader, and whoever holds it, has to be able to open (``home.need_of``)."""
        return self.line.need

    @property
    def kinds(self) -> tuple[str, ...]:
        """The kinds of line it can be seen as. Its holder needs only one of them."""
        return ("due", "finding") if self.items and self.severity else (self.need,)

    @property
    def id(self) -> str:
        """Names the job in a form: its client and line, and what else sets it apart, since two people can share a
        check."""
        apart = f"{self.holder or ''}|{int(self.snoozed)}{int(self.line.in_hand)}{self.also or ''}"
        return f"{self.tenant['id']}|{apart}|{self.line.key}"

    @property
    def snoozed(self) -> bool:
        return bool(self.line.snoozed_until)

    @property
    def severe(self) -> bool:
        return self.severity in ("critical", "high")

    def late(self, today: date) -> bool:
        return self.do_by is not None and self.do_by < today

    def order(self, today: date) -> tuple:
        """Past its date first, then what's to be done this week, both soonest first, then the rest, worst first."""
        when = self.do_by or (self.item.due if self.item else None)
        place = 0 if self.late(today) else 1 if when and when <= today + SOON else 2
        level = min(_LEVELS.get(level, len(_LEVELS)) for level in (self.line.level, self.severity))
        first = (level, when or date.max) if place == 2 else (when, level)
        return place, *first, self.held_at, self.tenant["name"].lower(), self.line.key


@dataclass
class Work:
    jobs: list[Job]
    today: date  # in the MSP's time zone
    paused: list[tuple[dict, set[int | None]]] = field(default_factory=list)  # paused clients, and who holds work there
    without: list[tuple[dict, str]] = field(default_factory=list)  # parts of Coming up that couldn't be read
    elsewhere: list[Job] = field(default_factory=list)  # what one person was handed too, and somebody else now has

    def of(self, user_id: int) -> Work:
        """One person's list: what they hold and can still do."""
        jobs = [j for j in self.jobs if j.holder == user_id and not j.stuck]
        paused = [(t, who) for t, who in self.paused if user_id in who]
        elsewhere = [j for j in self.jobs if j.also == user_id and j.holder != user_id]
        return Work(jobs, self.today, paused, self.without, elsewhere)

    def at(self, tenant_ids: Collection[int]) -> Work:
        """The same list for some clients only."""
        return Work(
            [j for j in self.jobs if j.tenant["id"] in tenant_ids],
            self.today,
            [(t, who) for t, who in self.paused if t["id"] in tenant_ids],
            [(t, part) for t, part in self.without if t["id"] in tenant_ids],
            [j for j in self.elsewhere if j.tenant["id"] in tenant_ids],
        )

    @property
    def stuck(self) -> Work:
        return Work([j for j in self.jobs if j.stuck], self.today)

    @property
    def to_do(self) -> list[Job]:
        return [j for j in self.jobs if not j.line.in_hand and not j.snoozed]

    @property
    def in_hand(self) -> list[Job]:
        return [j for j in self.jobs if j.line.in_hand and not j.snoozed]

    @property
    def snoozed(self) -> list[Job]:
        return [j for j in self.jobs if j.snoozed]

    @property
    def late(self) -> int:
        return sum(j.late(self.today) for j in self.jobs)

    @property
    def severe(self) -> int:
        return sum(j.severe for j in self.jobs)

    @property
    def clients(self) -> int:
        return len({j.tenant["id"] for j in self.jobs})

    @property
    def oldest(self) -> str:
        return min((j.held_at for j in self.jobs if j.held_at), default="")

    @property
    def next(self) -> date | None:
        """The next day something should be done by, today included."""
        return min((j.do_by for j in self.jobs if j.do_by and j.do_by >= self.today), default=None)

    def sentence(self, day: Callable[[date], str]) -> str:
        """The page's opening line. ``day`` writes a date the way the MSP does."""
        n = len(self.jobs)
        if not n:
            return "No jobs."
        text = [f"{plural(n, 'job')} at {plural(self.clients, 'client')}."]
        if self.late:
            text.append(f"{self.late} {verb(self.late, 'is', 'are')} past {verb(self.late, 'its', 'their')} date.")
        if self.next and self.next > self.today:
            text.append(f"The next is to be done by {day(self.next)}.")
        elif self.next:
            due = sum(j.do_by == self.today for j in self.jobs)
            text.append(f"{due} {verb(due, 'is', 'are')} for today.")
        return " ".join(text)


def build(
    conn,
    tenants: Iterable,
    shows: Callable[[str, int], bool],
    today: date | None = None,
    now: datetime | None = None,
    holder: int | None = None,
) -> Work:
    """Every job on ``tenants`` that the reader may open, or only what ``holder`` was handed: ``Work.of`` then tells
    what they hold from what somebody else has now."""
    now = now or datetime.now(UTC)
    today = today or now.date()
    clients = {t["id"]: dict(t) for t in tenants if not t["archived_at"]}
    rows = _handed_findings(conn, list(clients), now)
    rows = [r for r in rows if holder in (None, r["handed_to"], r["also_handed"]) and shows("finding", r["tenant_id"])]
    states = item_states.load(conn, clients)
    held = {place: row for place, row in states.items() if item_states.is_held(row)}
    held = {
        (t, k): r
        for (t, k), r in held.items()
        if holder in (None, r["handed_to"], r["also_handed"]) and shows(home.need_of(k), t)
    }
    paused: dict[int, set] = {}
    for r in (*rows, *held.values()):
        if not clients[r["tenant_id"]]["enabled"]:
            paused.setdefault(r["tenant_id"], set()).add(r["handed_to"])
    rows = [r for r in rows if r["tenant_id"] not in paused]
    about = {(r["tenant_id"], findings.name_of(r["rule_key"], r["object_id"])): r for r in rows}
    jobs, once = [], set()  # once: the findings whose job is listed as what's coming up
    # Only the clients with something handed on are looked at again.
    waiting = [clients[i] for i in dict.fromkeys(t for t, k in held if _kind(k) != "due") if i not in paused]
    for line in home.other_lines(conn, waiting, now) if waiting else ():
        if row := held.get((line.tenant["id"], line.key)):
            _say_held(line, row, now)
            jobs.append(Job(line, row["handed_at"] or "", _day(row["do_by"])))
    coming = [clients[i] for i in dict.fromkeys(t for t, k in held if _kind(k) == "due") if i not in paused]
    up = upcoming.collect(conn, coming, leavers=lambda t: shows(home.LEAVER, t)) if coming else None
    listed = list(up.items) if up else []
    if theirs := change_plan.held((t, k) for t, k in held if t not in paused):
        listed += change_plan.items(conn, [clients[i] for i in sorted(theirs)], listed)
    plan = change_plan.places(conn, theirs)
    groups: dict[tuple, list] = {}
    for item in listed:
        if item.tenant and plan.get((item.tenant["id"], item.key)) == change_plan.FINISHED:
            continue
        row = item_states.of(states, item)
        if row is None or (row["tenant_id"], row["item_key"]) not in held:
            continue
        apart = item.key
        if item.type == upcoming.QUOTA:  # a client's nearly full mailboxes are one job for whoever has them
            snoozed = (row["snoozed_until"] or "") > now.strftime(findings.ISO)
            apart = (row["handed_to"], bool(row["in_hand_at"]), snoozed, row["also_handed"])
        groups.setdefault((item.tenant["id"], item.type, apart), []).append((item, row))
    for found in groups.values():
        items, said = [i for i, _ in found], [r for _, r in found]
        tenant, item = items[0].tenant, items[0]
        (line,) = home.due_lines(tenant, [item], now, states, now)
        line.key = item.key
        if len(items) > 1:
            line.text = upcoming.mailboxes_full(len(items), item.window)
            line.detail, line.count = home.named([i.title for i in items]), len(items)
        same = [about[place] for i in items if (place := (tenant["id"], i.finding)) in about]
        once |= {(tenant["id"], i.finding) for i in items}
        jobs.append(
            Job(
                line,
                min(r["handed_at"] or "" for r in said),
                _day(min((r["do_by"] for r in said if r["do_by"]), default=None)),
                items,
                min((r["severity"] for r in same), key=lambda s: SEVERITY_RANK.get(s, _NOT_LISTED), default=""),
                said[0]["also_handed"],
                (tenant["id"], item.key) in plan,
            )
        )
    jobs += _finding_jobs([r for place, r in about.items() if place not in once], clients, now)
    names = home.usernames(conn, {who for j in jobs for who in (j.holder, j.also) if who})
    for j in jobs:
        j.line.holder, j.other = names.get(j.holder, ""), names.get(j.also, "")
    jobs.sort(key=lambda j: j.order(today))
    left = sorted(((clients[i], who) for i, who in paused.items()), key=lambda p: p[0]["name"].lower())
    return Work(jobs, today, left, up.without if up else [])


def _kind(key: str) -> str:
    return key.partition(":")[0]


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _handed_findings(conn, tenant_ids: list[int], now: datetime) -> list:
    """Today's rule for what's handed on (``findings.IS_HANDED``), of every severity, with those whose holder's
    account has been deleted, which leaves only when it was handed on."""
    if not tenant_ids:
        return []
    return conn.execute(
        f"SELECT * FROM findings WHERE handed_at IS NOT NULL AND tenant_id IN ({','.join('?' * len(tenant_ids))})"
        f" AND {findings.IS_OPEN} ORDER BY handed_at, id",
        (*tenant_ids, now.strftime(findings.ISO)),
    ).fetchall()


def _finding_jobs(rows: list, clients: dict[int, dict], now: datetime) -> list[Job]:
    """One job for the findings of a check at a client that one person holds."""
    groups: dict[tuple, list] = {}
    for r in rows:
        apart = (r["handed_to"], findings.is_snoozed(r, now), bool(r["in_hand_at"]), r["also_handed"])
        groups.setdefault((r["tenant_id"], r["rule_key"], *apart), []).append(r)
    jobs = []
    for (tenant_id, rule_key, holder, snoozed, in_hand, also), found in groups.items():
        found.sort(key=lambda r: (SEVERITY_RANK.get(r["severity"], _NOT_LISTED), r["subject"].lower()))
        severity, title = found[0]["severity"], PROBLEM_NAMES.get(rule_key, rule_key)
        if len(found) == 1:
            text, detail = findings.said(rule_key, found[0]["subject"], found[0]["detail"]), f"Check: {title}"
        else:
            named, more = [subject_label(r["subject"]) for r in found[:NAMED]], len(found) - NAMED
            text = f"{plural(len(found), 'finding')}: {' · '.join(named)}{f' and {more} more' if more > 0 else ''}"
            detail = f"Check: {title}"
        line = home.Entry(
            "finding",
            severity,
            severity.capitalize(),
            parse(max(r["reopened_at"] or r["first_seen"] for r in found)) or now,
            clients[tenant_id],
            text,
            detail,
            target="findings",
            anchor=f"#check-{rule_key}",
            count=len(found),
            key=f"finding:{rule_key}",
            ids=[r["id"] for r in found],
            handed_to=holder,
            handed_by=found[0]["handed_by"] or "",
            snoozed_until=max(r["snoozed_until"] for r in found) if snoozed else "",
            in_hand=in_hand,
        )
        days = [r["do_by"] for r in found if r["do_by"]]
        day = _day(min(days, default=None))
        jobs.append(Job(line, min(r["handed_at"] for r in found), day, severity=severity, also=also))
    return jobs


def _say_held(line: home.Entry, row: dict, now: datetime) -> None:
    line.handed_to, line.handed_by = row["handed_to"], row["handed_by"] or ""
    if (row["snoozed_until"] or "") > now.strftime(findings.ISO):
        line.snoozed_until = row["snoozed_until"]


def parse_day(text: str, today: date) -> date | None:
    """The day a form gives, from today to a year ahead, or None when it isn't one."""
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return None
    return day if today <= day <= today + LONGEST else None
