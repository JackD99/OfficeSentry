"""Each time a finding was open, not only the last (migration 0092).

A finding's own row holds the time it's open now, or was last: when it opened and closed, when Microsoft was last read
before each (so it happened between the two), and how it closed (``closing.py``). When it comes back, ``findings.sync``
moves the time before to ``past_findings``. Every time is kept, however short. ``problems`` puts those with less than a
day in between together, since a computer that's off one evening isn't a problem fixed and back.

Times from before 2.15 are only known as far as the finding's row had them, and how those closed isn't known.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import timedelta

from . import state_history, store
from .checks.base import RuleResult
from .collectors.base import UNANSWERED
from .devices import parse_ts

SAME_PROBLEM = timedelta(hours=24)  # back within this, it's the problem it was

KEPT_IDS = 50  # more things than this that a check couldn't look at, and it's only noted that there were many

# When a finding's current time began. The last two are for a row an older version wrote, put back by a rollback.
OPENED_AT = "MAX(IFNULL(opened_at, ''), IFNULL(reopened_at, ''), first_seen)"


@dataclass(frozen=True)
class Spell:
    """One time a finding was open."""

    severity: str  # as it is, or was when it closed
    opened_at: str
    opened_after: str | None  # when Microsoft was last read without it; None: not known
    resolved_at: str | None  # None: it's open
    resolved_after: str | None
    how: str | None  # closing.PUT_RIGHT, REMOVED or NOT_APPLICABLE; None: it's open, or that can't be told
    check_update: str | None  # what a changed check did to it (``findings.OPENED``, ``CLOSED``)


def reopening(conn, finding_id: int) -> None:
    """Move the time that ended to ``past_findings``, before a new one takes its place on the finding's row."""
    conn.execute(
        "INSERT INTO past_findings (finding_id, tenant_id, severity, opened_at, opened_after, resolved_at,"
        " resolved_after, resolved_how, check_update)"
        f" SELECT id, tenant_id, severity, {OPENED_AT}, opened_after, resolved_at, resolved_after, resolved_how,"
        " check_update FROM findings WHERE id = ? AND resolved_at IS NOT NULL",
        (finding_id,),
    )


def spells(conn, tenant_ids: Collection[int]) -> dict[int, list[Spell]]:
    """Every time each finding of these clients was open, by the finding's id, oldest first."""
    marks = ",".join("?" * len(tenant_ids))
    out: dict[int, list[Spell]] = {}
    for r in conn.execute(
        "SELECT finding_id, severity, opened_at, opened_after, resolved_at, resolved_after, resolved_how,"
        f" check_update, 0 AS now, id FROM past_findings WHERE tenant_id IN ({marks})"
        f" UNION ALL SELECT id, severity, {OPENED_AT}, opened_after, resolved_at, resolved_after, resolved_how,"
        f" check_update, 1, 0 FROM findings WHERE tenant_id IN ({marks}) ORDER BY now, id",
        (*tenant_ids, *tenant_ids),
    ):
        out.setdefault(r["finding_id"], []).append(
            Spell(
                r["severity"],
                r["opened_at"],
                r["opened_after"],
                r["resolved_at"],
                r["resolved_after"],
                r["resolved_how"],
                r["check_update"],
            )
        )
    return out


def problems(times: Iterable[Spell]) -> list[list[Spell]]:
    """The times a finding was open, those less than ``SAME_PROBLEM`` apart together: each list is one problem, from
    its first time's opening to its last one's closing."""
    out: list[list[Spell]] = []
    for spell in times:
        closed = parse_ts(out[-1][-1].resolved_at) if out else None
        opened = parse_ts(spell.opened_at)
        if closed and opened and opened - closed < SAME_PROBLEM:
            out[-1].append(spell)
        else:
            out.append([spell])
    return out


class Reads:
    """When Microsoft was last read before something showed, so that it can be put between two times.

    A check gave its last answer about a thing on data read by then, and gives another one now. What's changed came
    with a source read since, so it happened after that source's read before: the last one by the earlier answer.
    ``before`` has the sources whose read before is known to the caller; the others are looked up in the runs."""

    def __init__(self, conn, tenant_id: int, runs: Mapping[str, Mapping], before: Mapping[str, str | None] | None):
        self.conn, self.tenant_id, self.runs, self.before = conn, tenant_id, runs, before or {}
        row = conn.execute("SELECT checks FROM checks_answered WHERE tenant_id = ?", (tenant_id,)).fetchone()
        self.answered: dict[str, list] = json.loads(row["checks"]) if row else {}
        self._known: dict[tuple[str, str], tuple[int, str | None] | None] = {}

    def opened(self, result: RuleResult, object_id: str) -> str | None:
        """For something a check has now found. None when the check gave no answer about it before, as with a client's
        first read, or a permission that has only just been approved."""
        when, unchecked = self.answered.get(result.key) or (None, [])
        if when is None or unchecked is None or replace(result, keep=unchecked, closed=[]).keeps(object_id):
            return None
        return self._after(result.read, when)

    def closed(self, result: RuleResult, last_seen: str) -> str | None:
        """For a finding last seen then, that the check no longer has."""
        return self._after(result.read, last_seen)

    def answer(self, result: RuleResult, now: str) -> None:
        self.answered[result.key] = [now, sorted(result.keep) if len(result.keep) <= KEPT_IDS else None]

    def store(self) -> None:
        self.conn.execute(
            "INSERT INTO checks_answered (tenant_id, checks) VALUES (?, ?)"
            " ON CONFLICT (tenant_id) DO UPDATE SET checks = excluded.checks",
            (self.tenant_id, json.dumps(self.answered)),
        )

    def _after(self, sources: Collection[str], answered: str) -> str | None:
        times = []
        for source in sources:
            run = self.runs.get(source)
            if run is None:
                continue
            known = self._by(source, answered)
            if known is None:
                return None
            if known[0] != run["id"] or source in self.before:  # read again by day, it has the same run
                times.append(self.before.get(source) or known[1])
        if None in times:
            return None
        return min(times, default=answered)  # nothing was read since: only time went by

    def _by(self, source: str, answered: str) -> tuple[int, str | None] | None:
        """The run a source's data came from at an earlier answer, and when that data was read. One read in part gives
        way to the last one read in full, as it does for the checks, and without one it isn't known."""
        if (source, answered) not in self._known:
            run = self.conn.execute(
                "SELECT * FROM runs WHERE tenant_id = ? AND collector = ? AND finished_at <= ?"
                " AND status IN ('succeeded', 'partial') ORDER BY id DESC LIMIT 1",
                (self.tenant_id, source, answered),
            ).fetchone()
            found = None
            if run is not None:
                full = state_history.whole(self.conn, run)
                unread = full["status"] == "partial" and store.says(self.conn, full["id"], UNANSWERED)
                found = run["id"], None if unread else full["finished_at"]
            self._known[source, answered] = found
        return self._known[source, answered]
