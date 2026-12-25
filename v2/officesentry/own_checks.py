"""Our own checks: a report's table with a filter that should leave no rows, made by the MSP (migration 0127).

A check has a name for how things should be and one for the problem, like the built-in ones, and is for every client or
for client groups. It holds a filter and nothing that runs. ``own_check_runs.py`` looks at the clients; this module
keeps the checks, what each look found, and what was said about it.

Its findings have a table of their own, ``own_findings``. Whatever reads ``findings`` (grades, reviews, forms, projects,
the API) never sees one, so an own check is only shown, counted or sent where that was written on purpose. Each of those
places asks two things first:

* ``registry.opens_all(check.report, opens)``: whether the reader opens everything the report is made from, at that
  client. Not even the check's name goes to anybody else;
* for a client's own people, ``check.shared``.

A client's result is only good for the version of the check it was made with, and for ``TOO_OLD`` after the data was
read (``state_of``). Without a good one the check couldn't run; it never passes.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from .db import utcnow
from .severity import SEVERITY_RANK
from .text import plural
from .times import ISO

PREFIX = "own:"  # a check's key where built-in ones have a word: "own:12"
SEVERITIES = ("critical", "high", "medium", "low")
NAME_MAX, ADVICE_MAX, NOTE_MAX = 120, 1000, 500
TOO_OLD = timedelta(days=8)  # as for a standard's checks (``rollups.TOO_OLD``): a week, and a day to spare

PASS, FAIL, UNAVAILABLE = "pass", "fail", "unavailable"  # what a look at a client says
ACCEPTED, WAITING = "accepted", "waiting"  # and what's made of it here
LABELS = {
    FAIL: "Needs attention",
    UNAVAILABLE: "Couldn't run",
    WAITING: "Not checked yet",
    ACCEPTED: "Accepted risk",
    PASS: "Passed",
}


@dataclass(frozen=True)
class Check:
    id: int
    title: str
    problem: str
    severity: str
    advice: str
    report: str
    table: str  # its slug
    table_title: str
    query: str
    columns: dict[str, str] = field(hash=False)
    everyone: bool
    groups: tuple[tuple[int, str], ...]  # (id, name), by name
    alerts: bool
    shared: bool
    version: int
    updated_by: str
    updated_at: str

    @property
    def key(self) -> str:
        return f"{PREFIX}{self.id}"

    @property
    def who(self) -> str:
        """Which clients it's for, in words."""
        if self.everyone:
            return "Every client"
        return ", ".join(name for _, name in self.groups) or "No client group yet"


def id_of(key: str) -> int | None:
    """The number in an own check's key, or None for a built-in check's."""
    number = key.removeprefix(PREFIX)
    return int(number) if key.startswith(PREFIX) and number.isascii() and number.isdecimal() else None


# -- The checks ------------------------------------------------------------------------------------


def every(conn) -> list[Check]:
    """Every check, the most serious first, then by name."""
    groups: dict[int, list[tuple[int, str]]] = {}
    for r in conn.execute(
        "SELECT o.check_id, g.id, g.name FROM own_check_groups o JOIN tenant_groups g ON g.id = o.group_id"
        " ORDER BY g.name COLLATE NOCASE"
    ):
        groups.setdefault(r["check_id"], []).append((r["id"], r["name"]))
    found = [
        Check(
            r["id"],
            r["title"],
            r["problem"],
            r["severity"],
            r["advice"],
            r["report_key"],
            r["table_slug"],
            r["table_title"],
            r["query"],
            json.loads(r["columns"]),
            bool(r["everyone"]),
            tuple(groups.get(r["id"], ())),
            bool(r["alerts"]),
            bool(r["shared"]),
            r["version"],
            r["updated_by"] or "",
            r["updated_at"],
        )
        for r in conn.execute("SELECT * FROM own_checks ORDER BY problem COLLATE NOCASE")
    ]
    return sorted(found, key=lambda c: SEVERITY_RANK[c.severity])


def get(conn, check_id: int | None) -> Check | None:
    return next((c for c in every(conn) if c.id == check_id), None)


def for_clients(conn, tenant_ids: Collection[int]) -> dict[int, list[Check]]:
    """The checks each of these clients is judged by. One with none isn't in it."""
    checks = every(conn)
    if not checks:
        return {}
    member: dict[int, set[int]] = {}
    for tenant_id, group_id in conn.execute("SELECT tenant_id, group_id FROM tenant_group_members"):
        member.setdefault(tenant_id, set()).add(group_id)
    out = {}
    for t in tenant_ids:
        mine = member.get(t, set())
        if held := [c for c in checks if c.everyone or any(g in mine for g, _ in c.groups)]:
            out[t] = held
    return out


def covered(conn, check: Check) -> set[int]:
    """The clients a check is for, archived ones too."""
    ids = [r["id"] for r in conn.execute("SELECT id FROM tenants")]
    return {t for t, checks in for_clients(conn, ids).items() if any(c.id == check.id for c in checks)}


@dataclass
class Draft:
    """A check as the form has it, before it's kept."""

    title: str = ""
    problem: str = ""
    severity: str = "medium"
    advice: str = ""
    report: str = ""
    table: str = ""
    table_title: str = ""
    query: str = ""
    columns: dict[str, str] = field(default_factory=dict)
    everyone: bool = False
    groups: set[int] = field(default_factory=set)
    alerts: bool = True
    shared: bool = False


def problem_with(conn, draft: Draft, check_id: int | None = None) -> str:
    """What's wrong with a draft's words, or "". Whether its filter can be a check is ``own_check_runs.why_not``."""
    if not draft.title or not draft.problem:
        return "Give it both names: how things should be, and what's wrong when they aren't."
    if draft.title.casefold() == draft.problem.casefold():
        return "The two names have to differ: one says how things should be, the other what's wrong."
    if not draft.advice:
        return "Say what to do about it, for whoever picks it up."
    if draft.severity not in SEVERITIES:
        return "Choose how serious it is."
    taken = conn.execute("SELECT 1 FROM own_checks WHERE title = ? AND id IS NOT ?", (draft.title, check_id)).fetchone()
    return f"There's already a check called “{draft.title}”." if taken else ""


def save(conn, draft: Draft, user: str, before: Check | None = None) -> tuple[int, str]:
    """Keep a check, new or changed. Call it in a transaction. Returns its id, and what changed for the activity log
    ("" when nothing did). What it found at clients it's no longer for goes at once. When what it looks for changed,
    ``version`` goes up, and the next look sorts out what it found before (``own_check_runs.keep``)."""
    now = utcnow()
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM tenant_groups")}
    groups = set() if draft.everyone else draft.groups & names.keys()
    row = {
        "title": draft.title,
        "problem": draft.problem,
        "severity": draft.severity,
        "advice": draft.advice,
        "report_key": draft.report,
        "table_slug": draft.table,
        "table_title": draft.table_title,
        "query": draft.query,
        "columns": json.dumps(draft.columns, ensure_ascii=False),
        "everyone": int(draft.everyone),
        "alerts": int(draft.alerts),
        "shared": int(draft.shared),
    }
    if before is None:
        row |= {"created_by": user, "created_at": now, "updated_by": user, "updated_at": now}
        check_id = conn.execute(
            f"INSERT INTO own_checks ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values())
        ).lastrowid
        said = ["for every client" if draft.everyone else f"for {_named(names, groups) or 'no client group yet'}"]
        if draft.shared:
            said.append("shared with clients")
    else:
        check_id, said = before.id, _changes(before, draft, groups, names)
        if not said:
            return before.id, ""
        looks_for = (before.report, before.table, before.query) != (draft.report, draft.table, draft.query)
        row |= {"version": before.version + looks_for, "updated_by": user, "updated_at": now}
        conn.execute(
            f"UPDATE own_checks SET {', '.join(f'{c} = ?' for c in row)} WHERE id = ?", (*row.values(), before.id)
        )
        conn.execute("DELETE FROM own_check_groups WHERE check_id = ?", (before.id,))
    conn.executemany(
        "INSERT INTO own_check_groups (check_id, group_id) VALUES (?, ?)", [(check_id, g) for g in sorted(groups)]
    )
    if before is not None:
        forget(conn, get(conn, check_id))
    return check_id, f"{draft.title}: {'. '.join(said)}"


def _named(names: dict[int, str], groups: Iterable[int]) -> str:
    return ", ".join(sorted(names[g] for g in groups))


def _changes(before: Check, draft: Draft, groups: set[int], names: dict[int, str]) -> list[str]:
    said = []
    if before.title != draft.title:
        said.append(f"was {before.title}")
    if (before.report, before.table, before.query) != (draft.report, draft.table, draft.query):
        said.append("what it looks for changed")  # never the filter itself: it can name people
    if before.severity != draft.severity:
        said.append(f"{before.severity} to {draft.severity}")
    if (before.problem, before.advice) != (draft.problem, draft.advice):
        said.append("wording changed")
    if (before.everyone, {g for g, _ in before.groups}) != (draft.everyone, groups):
        said.append("now for every client" if draft.everyone else f"now for {_named(names, groups) or 'nobody'}")
    if before.alerts != draft.alerts:
        said.append("alerts on" if draft.alerts else "alerts off")
    if before.shared != draft.shared:
        said.append("now shared with clients" if draft.shared else "no longer shared with clients")
    return said


def remove(conn, check: Check) -> None:
    """Delete a check with everything about it: what it found, the risks accepted on that, who had seen it, and its
    place in standards. Nothing is left that could read as fixed. Call it in a transaction."""
    conn.execute("DELETE FROM standard_checks WHERE rule_key = ?", (check.key,))
    _drop_lines(conn, check, None)
    conn.execute("DELETE FROM own_checks WHERE id = ?", (check.id,))


def forget(conn, check: Check) -> None:
    """Drop what a check found at clients it isn't for (now), and who had seen it there."""
    held = {
        r["tenant_id"]
        for table in ("own_check_results", "own_findings")
        for r in conn.execute(f"SELECT DISTINCT tenant_id FROM {table} WHERE check_id = ?", (check.id,))
    }
    for tenant_id in held - covered(conn, check):
        for table in ("own_check_results", "own_findings"):
            conn.execute(f"DELETE FROM {table} WHERE check_id = ? AND tenant_id = ?", (check.id, tenant_id))
        _drop_lines(conn, check, tenant_id)


def forget_read(conn, tenant_id: int, sources: Collection[str]) -> None:
    """Drop what checks found at a client in reports made from these data sources, fixed or not: what was read from
    them has been deleted, and the findings name what was in it. Call it in a transaction."""
    from .reports import data_reports  # the reports import this module

    for check in every(conn):
        report = data_reports.REPORTS.get(check.report)
        if report is None or not set(report[2]) & set(sources):
            continue
        for table in ("own_check_results", "own_findings"):
            conn.execute(f"DELETE FROM {table} WHERE check_id = ? AND tenant_id = ?", (check.id, tenant_id))
        _drop_lines(conn, check, tenant_id)


def _drop_lines(conn, check: Check, tenant_id: int | None) -> None:
    where, args = ("", ()) if tenant_id is None else (" AND tenant_id = ?", (tenant_id,))
    conn.execute(f"DELETE FROM today_seen WHERE item_key = ?{where}", (check.key, *args))


# -- How a client does -----------------------------------------------------------------------------


@dataclass
class Result:
    """One check at one client, as it stands now."""

    check: Check
    tenant_id: int
    state: str = WAITING
    reason: str = ""
    judged_at: str = ""
    read_at: str = ""
    open: list = field(default_factory=list)  # rows of own_findings, the newest first
    accepted: list = field(default_factory=list)

    @property
    def label(self) -> str:
        return LABELS[self.state]

    @property
    def name(self) -> str:
        """The name that fits: the problem's while there is one, else the good one."""
        return self.check.problem if self.open or self.accepted else self.check.title

    @property
    def summary(self) -> str:
        """What was found, or why nothing can be said."""
        if self.state == WAITING:
            return self.reason or "It's looked at after the next collection"
        n = len(self.open)
        if self.state == UNAVAILABLE:
            return self.reason + (f". {plural(n, 'earlier finding')} still open" if n else "")
        if self.state == FAIL:
            return f"{plural(n, 'row')} in {self.check.table_title} shouldn't be there" + self._unsure
        if self.state == ACCEPTED:
            return f"{plural(len(self.accepted), 'accepted risk')}" + self._unsure
        return f"No rows in {self.check.table_title} that shouldn't be there"

    @property
    def for_client(self) -> str:
        """The same for a client, who can't mend a filter or a collection: that it's not known, and not why."""
        if self.state == UNAVAILABLE:
            n = len(self.open)
            return "This couldn't be checked this time" + (f". {plural(n, 'earlier finding')} still open" if n else "")
        return self.summary

    @property
    def _unsure(self) -> str:
        return f". {self.reason}" if self.reason else ""


def is_accepted(row, now: datetime) -> bool:
    """Accepted and not past its review date, as for the built-in ones."""
    return bool(row["accepted_at"]) and (row["accepted_until"] is None or row["accepted_until"] > now.strftime(ISO))


def state_of(check: Check, row, found: list, now: datetime) -> tuple[str, str]:
    """What a stored result says now, and why. It passes only on a look by this version of the check, at data read
    lately, that found nothing."""
    if row is None or row["version"] != check.version:
        return WAITING, ""
    if row["status"] == UNAVAILABLE:
        return UNAVAILABLE, row["reason"]
    if not row["read_at"] or row["read_at"] < (now - TOO_OLD).strftime(ISO):
        return UNAVAILABLE, "Its report was last read too long ago to say how things are now"
    if any(not is_accepted(f, now) for f in found):
        return FAIL, row["reason"]
    if found:
        return ACCEPTED, row["reason"]
    if row["status"] == PASS:
        return PASS, ""
    return WAITING, ""


def results(conn, tenant_ids: Collection[int], now: datetime | None = None) -> dict[int, list[Result]]:
    """How each of these clients does on the checks it's judged by, in the checks' order. Who may read which is the
    caller's to ask (``registry.opens_all``, ``Check.shared``)."""
    now = now or datetime.now(UTC)
    held = for_clients(conn, tenant_ids)
    if not held:
        return {}
    marks = ",".join("?" * len(held))
    looks = {
        (r["check_id"], r["tenant_id"]): r
        for r in conn.execute(f"SELECT * FROM own_check_results WHERE tenant_id IN ({marks})", tuple(held))
    }
    found: dict[tuple[int, int], list] = {}
    for r in conn.execute(
        f"SELECT * FROM own_findings WHERE resolved_at IS NULL AND tenant_id IN ({marks})"
        " ORDER BY IFNULL(opened_at, first_seen) DESC, subject COLLATE NOCASE",
        tuple(held),
    ):
        found.setdefault((r["check_id"], r["tenant_id"]), []).append(r)
    out: dict[int, list[Result]] = {}
    for tenant_id, checks in held.items():
        for c in checks:
            look = looks.get((c.id, tenant_id))
            # What an earlier version found isn't this one's to say.
            rows = [f for f in found.get((c.id, tenant_id), ()) if f["version"] == c.version]
            state, reason = state_of(c, look, rows, now)
            result = Result(c, tenant_id, state, reason)
            if look is not None and state != WAITING:
                result.judged_at, result.read_at = look["judged_at"], look["read_at"] or ""
                result.open = [f for f in rows if not is_accepted(f, now)]
                result.accepted = [f for f in rows if is_accepted(f, now)]
            out.setdefault(tenant_id, []).append(result)
    return out


def of_client(conn, tenant_id: int, now: datetime | None = None) -> list[Result]:
    return results(conn, [tenant_id], now).get(tenant_id, [])


def finding(conn, finding_id: int):
    return conn.execute("SELECT * FROM own_findings WHERE id = ?", (finding_id,)).fetchone()


def accept(conn, finding_id: int, user: str, note: str, until: str | None, owner: int | None) -> None:
    """Accept the risk. What's needed for a serious one is the caller's check, as for a built-in one."""
    conn.execute(
        "UPDATE own_findings SET accepted_by = ?, accepted_at = ?, accepted_note = ?, accepted_until = ?,"
        " accepted_owner = ? WHERE id = ?",
        (user, utcnow(), note, until, owner, finding_id),
    )


UNACCEPT = "accepted_by = NULL, accepted_at = NULL, accepted_note = NULL, accepted_until = NULL, accepted_owner = NULL"


def unaccept(conn, finding_id: int) -> None:
    conn.execute(f"UPDATE own_findings SET {UNACCEPT} WHERE id = ?", (finding_id,))
