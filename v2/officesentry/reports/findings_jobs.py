"""The open findings as jobs: one for each problem, with what to do about it and the people or devices it's about.

A second drawing of the Findings page's first table. It takes the groups the table has with the view's filters on
(``views.TableView.groups``), so a job is exactly the rows under that heading, and every count, filter and link means
the same on both. Worst first, then what couldn't be checked again, then the most findings: the order of *To fix* on
the client's overview.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime

from ..checks import RULES, SEVERITY_RANK
from ..findings import judged_at, not_rechecked, standing, with_note
from ..snapshot import TenantSnapshot
from .finding_groups import Opens, Things, nobody
from .finding_sheet import steps
from .findings_report import CHECK, OPEN
from .views import TableView, View, slug

ROWS = 25  # how many of a job's findings it lists; the full list has the rest


@dataclass
class About:
    """One finding of a job: who or what it's about."""

    id: int
    name: str
    detail: str
    since: str  # when it was first seen
    severity: str
    href: str = ""  # the page of the person, device or group, when there is one


@dataclass
class Job:
    key: str  # the check
    title: str  # what's wrong, in the overview's words while the job has all of its findings
    severity: str
    count: int
    steps: list[str]
    ids: list[int]  # every one of its findings, for handing them on
    rows: list[About] = field(default_factory=list)
    unconfirmed: bool = False
    rest: str = ""  # the full list with this problem alone, when there's more than ``rows``

    @property
    def anchor(self) -> str:
        return f"check-{self.key}"


def shows(view: View) -> bool:
    """Whether the view can be drawn as jobs: it only says which findings to show. A sort, a choice of columns or
    another grouping asks for the table."""
    return not (
        view.sorts
        or view.hidden
        or view.shown
        or view.tops
        or view.omitted
        or view.orders
        or view.by
        or view.counts
        or view.borrowed
    )


def build(
    conn, tenant, tv: TableView, view: View, found: Collection, now: datetime, path: str, opens: Opens = nobody
) -> list[Job]:
    """The jobs in the table as the view leaves it. ``found`` are the client's findings (rows of the table), ``path``
    the page with the full list."""
    by_id = {f["id"]: f for f in found}
    snap = TenantSnapshot(conn, tenant)
    judged = judged_at(conn, tenant["id"], now)
    results = {r.key: r for r in standing(snap, now)}
    advice = {r.key: r.recommendation for r in RULES}
    things = Things(snap, now, opens)
    jobs = []
    for group in tv.groups:
        rows = [by_id[key] for _, _, key in group.rows if key in by_id]
        if not rows:
            continue
        key = rows[0]["rule_key"]
        result = results.get(key)
        whole = result is not None and result.status == "fail" and len(result.findings) == len(rows)
        rows.sort(key=lambda f: SEVERITY_RANK.get(f["severity"], 9))
        jobs.append(
            Job(
                key,
                result.summary.rstrip(".") if whole else group.label,
                rows[0]["severity"],
                len(rows),
                steps((result.recommendation if result else "") or advice.get(key, "")),
                [f["id"] for f in rows],
                [
                    About(
                        f["id"],
                        f["subject"],
                        with_note(f["detail"], not_rechecked(f["last_seen"], judged)),
                        (f["first_seen"] or "")[:10],
                        f["severity"],
                        things.href(things.itself(f)) or "",
                    )
                    for f in rows[:ROWS]
                ],
                whole and result.unconfirmed,
                _only(view, group.label, path) if len(rows) > ROWS else "",
            )
        )
    return sorted(jobs, key=lambda j: (SEVERITY_RANK.get(j.severity, 9), j.unconfirmed, -j.count))


def _only(view: View, check: str, path: str) -> str:
    """The full list with the view's filters and this problem alone."""
    alone = View.parse(view.params())
    alone.filters[(slug(OPEN), slug(CHECK))] = [check]
    return f"{path}{'&' if '?' in path else '?'}{alone.query()}"


def who_has(holders: list[int | None], names: dict[int, str]) -> str:
    """Who has a job, from who holds each of its findings: "you", "sam", "sam (3), nobody (2)", or "" for nobody."""
    counts = Counter(names.get(h, "a deleted account") if h else "nobody" for h in holders)
    if set(counts) <= {"nobody"}:
        return ""
    if len(counts) == 1:
        return next(iter(counts))
    return ", ".join(f"{who} ({n:,})" for who, n in sorted(counts.items(), key=lambda c: (c[0] == "nobody", -c[1])))
