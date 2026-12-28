"""The Clients page's one table (clients_list.html): the filters over it, and what each row says.

The page used to total its clients in tiles, compare them in one table and list every figure in a second. Now it's a
row for each client with every figure, and each count above it is a filter that shows exactly the clients it counts.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..reports.rollups import Rollup, RollupRow

LOW_MFA = 75  # percent of users with MFA; below it a client is worth a look before its findings are read


@dataclass(frozen=True)
class Filter:
    key: str
    label: str
    n: int
    on: bool
    tone: str = ""


def _number(row: RollupRow, key: str, of: dict) -> float | None:
    value = of.get(key)
    return value if isinstance(value, (int, float)) and not row.note else None


def narrowed(data: Rollup, health: dict, asked: str) -> tuple[Rollup, list[Filter]]:
    """The table with only the clients the filter ``asked`` for, and every filter with how many it shows. ``data`` is
    already without the cells this person can't open, so a filter never tells what a cell keeps back."""

    def urgent(row: RollupRow) -> bool:
        counts = row.values.get("open") or {}
        return not row.note and bool(counts.get("critical") or counts.get("high"))

    def fell(row: RollupRow) -> bool:
        return (_number(row, "secure_score.pct", row.deltas) or 0) < 0

    def low(row: RollupRow) -> bool:
        share = _number(row, "mfa.registered_pct", row.values)
        return share is not None and share < LOW_MFA

    def behind(row: RollupRow) -> bool:
        return health.get(row.tenant["id"], ("ok",))[0] != "ok"

    has = {c.key for c in data.columns}
    tests: list[tuple[str, str, Callable, str, str]] = [
        ("urgent", "Critical or high", urgent, "bad", "open"),
        ("fell", "Score fell", fell, "warn", "secure_score.pct"),
        ("low-mfa", f"MFA under {LOW_MFA}%", low, "warn", "mfa.registered_pct"),
        ("behind", "Not up to date", behind, "warn", ""),
    ]
    tests = [t for t in tests if not t[4] or t[4] in has]
    asked = asked if asked in {t[0] for t in tests} else ""
    filters = [Filter("", "All", len(data.rows), not asked)]
    for key, label, test, tone, _ in tests:
        n = sum(test(r) for r in data.rows)
        filters.append(Filter(key, label, n, key == asked, tone if n else ""))
    if asked:
        test = next(t[2] for t in tests if t[0] == asked)
        data.rows = [r for r in data.rows if test(r)]
    return data, filters
