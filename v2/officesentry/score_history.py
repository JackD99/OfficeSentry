"""Which Secure Score controls changed on which day.

Microsoft gives 90 days of daily scores, each with every control. A client has some hundred controls and few change on
a day, so a control has a row only on the days it differs from the day before (``secure_score_changes``). The days
read are in ``secure_score_days``: a day in there without changes really had none.

The rows are kept as long as the daily history (``retention.py``, ``state_months``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .db import transaction
from .store import EVERYONE, Whose

DAY = re.compile(r"\d{4}-\d\d-\d\d")
TEXT_LENGTH = 1000  # Microsoft's words about a control are a sentence or two


@dataclass(frozen=True)
class Control:
    score: float | None
    percentage: float | None
    status: str | None  # implementationStatus


@dataclass(frozen=True)
class Change:
    day: str
    control: str
    before: Control | None  # None: Microsoft didn't list it
    after: Control | None


def _number(value) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _controls(score: dict) -> dict[str, Control]:
    out = {}
    for c in score.get("controlScores") or []:
        if isinstance(c, dict) and isinstance(c.get("controlName"), str) and c["controlName"]:
            status = c.get("implementationStatus")
            out[c["controlName"]] = Control(
                _number(c.get("score")),
                _number(c.get("scoreInPercentage")),
                status[:TEXT_LENGTH] if isinstance(status, str) and status else None,
            )
    return out


def _by_day(scores: list[dict]) -> dict[str, dict]:
    """The scores that say something of the controls, oldest day first, with a day's latest where it has several."""
    out: dict[str, dict] = {}
    for s in sorted(scores, key=lambda s: str(s.get("createdDateTime"))):
        day = str(s.get("createdDateTime"))[:10]
        if DAY.fullmatch(day) and _controls(s):
            out[day] = s
    return out


def keep(conn, tenant_id: int, scores: list[dict]) -> int:
    """Store the daily scores Microsoft gave that aren't stored yet. The last day stored is done again, since Microsoft
    may have changed it. Returns how many days were new."""
    by_day = _by_day(scores)
    with transaction(conn, immediate=True):
        last = conn.execute("SELECT MAX(day) FROM secure_score_days WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]
        days = [d for d in by_day if last is None or d >= last]
        if not days:
            return 0
        if last in days:
            conn.execute("DELETE FROM secure_score_changes WHERE tenant_id = ? AND day = ?", (tenant_id, last))
        known = controls_on(conn, tenant_id, days[0])
        for day in days:
            now = _controls(by_day[day])
            conn.executemany(
                "INSERT INTO secure_score_changes (tenant_id, control, day, score, percentage, status, gone)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    *(
                        (tenant_id, name, day, c.score, c.percentage, c.status, 0)
                        for name, c in now.items()
                        if known.get(name) != c
                    ),
                    *((tenant_id, name, day, None, None, None, 1) for name in known.keys() - now.keys()),
                ],
            )
            conn.execute(
                "INSERT INTO secure_score_days (tenant_id, day, current_score, max_score) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (tenant_id, day) DO UPDATE"
                " SET current_score = excluded.current_score, max_score = excluded.max_score",
                (tenant_id, day, _number(by_day[day].get("currentScore")), _number(by_day[day].get("maxScore"))),
            )
            known = now
    return len(days) - (last in days)


def _control(row) -> Control | None:
    return None if row["gone"] else Control(row["score"], row["percentage"], row["status"])


def controls_on(conn, tenant_id: int, day: str) -> dict[str, Control]:
    """Every control as it was on ``day``, or on the last day read before it."""
    return _standing(conn, tenant_id, "day <= ?", day)


def _standing(conn, tenant_id: int, when: str, day: str) -> dict[str, Control]:
    rows = conn.execute(  # with MAX, SQLite gives the other columns of that same row
        "SELECT control, score, percentage, status, gone, MAX(day) FROM secure_score_changes"
        f" WHERE tenant_id = ? AND {when} GROUP BY control",
        (tenant_id, day),
    )
    return {r["control"]: c for r in rows if (c := _control(r)) is not None}


def changes(conn, tenant_id: int, start: str, end: str) -> list[Change]:
    """What changed from ``start`` to ``end`` (days, inclusive), oldest first. The first day kept isn't a change: it's
    where the history starts."""
    first = conn.execute("SELECT MIN(day) FROM secure_score_days WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]
    if first is None:
        return []
    known = _standing(conn, tenant_id, "day < ?", start) if start > first else controls_on(conn, tenant_id, first)
    out = []
    for r in conn.execute(
        "SELECT * FROM secure_score_changes WHERE tenant_id = ? AND day > ? AND day BETWEEN ? AND ?"
        " ORDER BY day, control",
        (tenant_id, first, start, end),
    ).fetchall():
        after = _control(r)
        out.append(Change(r["day"], r["control"], known.get(r["control"]), after))
        known[r["control"]] = after
    return out


def prune(conn, before: str, whose: Whose = EVERYONE) -> int:
    """Delete the days before ``before`` (a day), and return how many. The first day kept then says how every control
    stood, and a client's last day always stays."""
    deleted = 0
    rows = conn.execute(
        f"SELECT DISTINCT tenant_id FROM secure_score_days WHERE day < ? AND {whose.sql}", (before, *whose.args)
    )
    tenant_ids = [r["tenant_id"] for r in rows.fetchall()]
    for tid in tenant_ids:
        with transaction(conn, immediate=True):
            first = conn.execute(
                "SELECT IFNULL(MIN(CASE WHEN day >= ? THEN day END), MAX(day)) FROM secure_score_days"
                " WHERE tenant_id = ?",
                (before, tid),
            ).fetchone()[0]
            n = conn.execute(
                "DELETE FROM secure_score_days WHERE tenant_id = ? AND day < ?", (tid, first or "")
            ).rowcount
            if n:
                standing = controls_on(conn, tid, first)
                conn.execute("DELETE FROM secure_score_changes WHERE tenant_id = ? AND day <= ?", (tid, first))
                conn.executemany(
                    "INSERT INTO secure_score_changes (tenant_id, control, day, score, percentage, status)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    [(tid, name, first, c.score, c.percentage, c.status) for name, c in standing.items()],
                )
            deleted += n
    return deleted
