"""The monthly review a client last had approved, kept as it was built.

A client whose reviews wait for approval sees the last approved one until the next is approved, so approving stores the
whole review (``approved_reviews``, migration 0139) and ``month_end.client_sees`` says when a client's pages use it. It
comes back as the same ``Report``: every page, file and email then works from it as from one built now.

What's kept is everything that was found, before anything was left out. ``monthly_review.client_copy`` takes that out
each time it's shown, with the month's approved copy, and so does whatever the client's portal has stopped showing
since. Only the types below are ever written or read back, by name.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import zlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, fields, is_dataclass, replace
from datetime import date, datetime

from .. import changes, client_portal, findings, first_reports, grades, licences, standards
from ..checks import base
from . import asks, known, monthly_review, our_standard

log = logging.getLogger(__name__)

TYPE = "~"  # marks an object in the JSON as one of these, or as a value JSON has no word for


@dataclass
class KeptAnswers:
    """``known.Known`` with every answer worked out when the review was approved: what it was worked out from has
    changed since. ``said`` has, for each check, the reports its answer rests on and the answer."""

    said: dict = field(default_factory=dict)
    opens: Callable[[str], bool] | None = None

    def only(self, opens: Callable[[str], bool]) -> KeptAnswers:
        mine = self.opens
        return replace(self, opens=(lambda key: mine(key) and opens(key)) if mine else opens)

    def about(self, result, ask) -> known.Answer | None:
        if ask is None or result.unconfirmed or result.key not in self.said:
            return None
        rests_on, answer = self.said[result.key]
        # For somebody who doesn't open one of those reports, the request keeps its ordinary words.
        return answer if self.opens is None or all(self.opens(key) for key in rests_on) else None


TYPES = {
    cls.__name__: cls
    for cls in (
        monthly_review.Report,
        monthly_review.Kpi,
        monthly_review.Freshness,
        monthly_review.MonthCount,
        monthly_review.FixedGroup,
        base.RuleResult,
        base.Finding,
        licences.LicenceSummary,
        licences.SkuLine,
        licences.WastePart,
        changes.Change,
        findings.Lifecycle,
        first_reports.Stage,
        grades.Grade,
        grades.PartGrade,
        grades.Pull,
        grades.Progress,
        grades._Held,
        our_standard.InReview,
        our_standard.Promise,
        known.Answer,
        KeptAnswers,
    )
}
# Working parts that can't be kept, and that nothing asks for once the review is built. ``read_at`` and ``known`` are
# worked out first (``_settled``).
# The client's own row (its name, the team's notes on it) is always the one it has now.
NOT_KEPT = {
    ("RuleResult", "say"),
    ("Change", "seen"),
    ("KeptAnswers", "opens"),
    ("Report", "withheld"),
    ("Report", "tenant"),
}


def _settled(report: monthly_review.Report) -> monthly_review.Report:
    """The review with what it would look up later looked up now."""
    said = {}
    for r in report.results:
        ask = asks.ASKS.get(r.key)
        if r.status != "fail" or report.known is None or ask is None or ask.known is None:
            continue
        rests_on: set[str] = set()

        def opens(key: str, rests_on=rests_on) -> bool:
            rests_on.add(key)
            return report.known.opens(key)

        if (answer := replace(report.known, opens=opens, said={}).about(r, ask.known)) is not None:
            # A report nobody picked for the client changed nothing, so the answer doesn't rest on it.
            said[r.key] = (sorted(key for key in rests_on if report.known.opens(key)), answer)
    read = {r.key: report.read_at(r.key) for r in report.results} if report.read_at else {}
    return replace(report, known=KeptAnswers(said), read_at=read)


def _out(value):
    if value is None or isinstance(value, (str, int, float)):
        return value
    if isinstance(value, datetime):
        return {TYPE: "datetime", "v": value.isoformat()}
    if isinstance(value, date):
        return {TYPE: "date", "v": value.isoformat()}
    if is_dataclass(value) and type(value).__name__ in TYPES:
        name = type(value).__name__
        kept = {f.name: _out(getattr(value, f.name)) for f in fields(value) if (name, f.name) not in NOT_KEPT}
        return {TYPE: name, "v": kept}
    if isinstance(value, sqlite3.Row):
        value = dict(value)
    if isinstance(value, dict):
        kind = "Counter" if isinstance(value, Counter) else "dict"
        return {TYPE: kind, "v": [[_out(k), _out(v)] for k, v in value.items()]}
    if isinstance(value, list):
        return [_out(v) for v in value]
    if isinstance(value, tuple):
        return {TYPE: "tuple", "v": [_out(v) for v in value]}
    if isinstance(value, (set, frozenset)):
        return {TYPE: type(value).__name__, "v": sorted((_out(v) for v in value), key=str)}
    raise TypeError(f"A review can't keep a {type(value).__name__}")


_PLAIN = {
    "datetime": datetime.fromisoformat,
    "date": date.fromisoformat,
    "tuple": lambda v: tuple(map(_in, v)),
    "set": lambda v: set(map(_in, v)),
    "frozenset": lambda v: frozenset(map(_in, v)),
    "dict": lambda v: {_in(k): _in(x) for k, x in v},
    "Counter": lambda v: Counter({_in(k): _in(x) for k, x in v}),
}


def _in(value):
    if isinstance(value, list):
        return [_in(v) for v in value]
    if not isinstance(value, dict):
        return value
    name, inside = value[TYPE], value["v"]
    if name in _PLAIN:
        return _PLAIN[name](inside)
    cls = TYPES[name]
    # One kept by an earlier or a later version may have parts this one doesn't.
    named = {f.name for f in fields(cls)}
    return cls(**{k: _in(v) for k, v in inside.items() if k in named})


def pack(report: monthly_review.Report) -> bytes:
    """The review as it's stored. Slow enough (it looks up when each check's data was read) to be done before the
    approval's write starts."""
    return zlib.compress(json.dumps(_out(_settled(report)), separators=(",", ":")).encode(), 6)


def unpack(data: bytes, tenant) -> monthly_review.Report:
    kept = json.loads(zlib.decompress(data))
    kept["v"]["tenant"] = {TYPE: "dict", "v": [[key, _out(value)] for key, value in dict(tenant).items()]}
    report = _in(kept)
    return replace(report, read_at=report.read_at.get)


def keep(conn, tenant_id: int, period: str, approved_at: str, data: bytes) -> None:
    """Keep the review just approved. An earlier month issued again doesn't take the place of a later one."""
    conn.execute(
        "INSERT INTO approved_reviews (tenant_id, period, approved_at, report) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (tenant_id) DO UPDATE SET period = excluded.period, approved_at = excluded.approved_at,"
        " report = excluded.report WHERE excluded.period >= approved_reviews.period",
        (tenant_id, period, approved_at, data),
    )


def when(conn, tenant_id: int):
    """The row's ``period`` and ``approved_at``, or None."""
    return conn.execute("SELECT period, approved_at FROM approved_reviews WHERE tenant_id = ?", (tenant_id,)).fetchone()


def is_kept(report: monthly_review.Report) -> bool:
    """Whether a review is one that was approved and kept, rather than built now."""
    return isinstance(report.known, KeptAnswers)


def _still_shown(conn, tenant, report: monthly_review.Report) -> monthly_review.Report:
    """The kept review less what the MSP has stopped showing this client since. Nothing is added that wasn't in it."""
    portal = client_portal.for_tenant(conn, tenant["id"])
    return replace(
        report,
        known=report.known.only(portal.shows_report),
        grade_shown=report.grade_shown and portal.shows_page("grade") and grades.shown_to_clients(conn),
        standard=report.standard if standards.in_review(conn, tenant["id"]) else None,
    )


def load(conn, tenant) -> monthly_review.Report | None:
    """The client's kept review, or None when there isn't one or it can't be read."""
    row = conn.execute("SELECT report FROM approved_reviews WHERE tenant_id = ?", (tenant["id"],)).fetchone()
    if row is None:
        return None
    try:
        return _still_shown(conn, tenant, unpack(row["report"], tenant))
    except Exception:  # never the review as it is now instead: nobody has approved that one
        log.exception("The approved review kept for tenant %s can't be read", tenant["id"])
        return None
