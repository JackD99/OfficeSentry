"""Peer comparison: how one client stands against the MSP's other clients, without saying anything about any of them.

Each figure (grade, Secure Score, users with MFA, privileged accounts, open critical and high findings, licence
waste per user) is set beside the usual range of the other clients: the middle half of them (the quartiles) and
the median. A client can be shown this, so what it says is kept to what can't give another client away:

* a figure needs ``MIN_OTHERS`` other clients that have it, not counting the client itself; with fewer it says
  there aren't enough clients to compare;
* no client is named or counted, and there is never a lowest, a highest or a place in a list;
* the other clients' figures are rounded (``_rounded``): percentages to a whole number, counts to the nearest 5
  from 10 up, waste per user to the nearest half;
* the other clients' figures are kept once a month (``freeze``) and stay as they were until the next month, so
  nobody can watch the range move from one day to the next as a client's data changes.

The cohort is every client that isn't paused or archived and had a collection in the last ``FRESH_DAYS`` days
when the month's figures were kept. A client archived or deleted since is left out at once. Each client's figures
are a ``summary_cache`` row of kind ``KIND``, so they go with the client when it's deleted.

It's shown in three places, and to a client only where the MSP chose it: the "Compared with other clients" block of
a report design (``designs.py``, in no starting design), the client portal's page of the same name
(``client_portal.py``, off until picked) and, for staff, a line on the client's Overview. Staff limited to some
clients see ranges that include clients they can't open; like everyone, they only ever get the range.

The Grade page's own comparison (``grades.compare``) is for staff: it's live, by size and only of clients that
person sees.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from statistics import quantiles

from .. import grades
from ..db import transaction, utcnow

KIND = "peers"  # the summary_cache kind: one client's figures as kept for the month (its fingerprint)
MIN_OTHERS = 5
FRESH_DAYS = 31
ISO = "%Y-%m-%dT%H:%M:%SZ"

AHEAD, USUAL, BEHIND = "ahead", "usual", "behind"
STANDINGS = {AHEAD: "Ahead of most", USUAL: "In the usual range", BEHIND: "Behind most"}


@dataclass(frozen=True)
class Measure:
    key: str  # a ``grades.Peer`` field
    label: str
    phrase: str  # inside a sentence
    unit: str  # grade | % | count | currency
    better: str  # up | down (a grade: earlier in the alphabet)
    area: str  # the capability that shows this figure elsewhere
    report: str = ""  # the detail report behind it


MEASURES: tuple[Measure, ...] = (
    Measure("letter", "Grade", "grade", "grade", "down", "reports.security"),
    Measure("score", "Microsoft Secure Score", "Secure Score", "%", "up", "reports.tenant", "secure-score"),
    Measure("mfa", "Users with MFA", "users with MFA", "%", "up", "reports.identity", "mfa"),
    Measure("admins", "Privileged accounts", "privileged accounts", "count", "down", "reports.identity", "admins"),
    Measure(
        "severe",
        "Open critical and high findings",
        "open critical and high findings",
        "count",
        "down",
        "reports.security",
    ),
    Measure(
        "waste_per_user",
        "Licence waste per user, a month",
        "licence waste",
        "currency",
        "down",
        "reports.tenant",
        "licences",
    ),
)


@dataclass(frozen=True)
class Figure:
    """One figure of this client beside the others' usual range, or without one when too few of them have it."""

    measure: Measure
    value: object  # this client's, as its other pages show it
    low: object = None  # the ends of the middle half, and the median: rounded, None with too few clients
    median: object = None
    high: object = None

    @property
    def compared(self) -> bool:
        return self.median is not None

    @property
    def standing(self) -> str:
        """Against the range as shown (this client's figure rounded the same way), so it never says more about the
        others than the range does."""
        if not self.compared:
            return ""
        value = _rounded(self.value, self.measure.unit)
        if self.low <= value <= self.high:
            return USUAL
        return AHEAD if (value > self.high) == (self.measure.better == "up") else BEHIND

    @property
    def standing_label(self) -> str:
        return STANDINGS.get(self.standing, "Not enough clients to compare")


@dataclass(frozen=True)
class Benchmark:
    month: date  # whose figures the other clients' are
    figures: tuple[Figure, ...]

    @property
    def compared(self) -> bool:
        return any(f.compared for f in self.figures)

    @property
    def sentence(self) -> str:
        """The answer in a line: "Ahead of most on Secure Score and grade, behind most on privileged accounts, and in
        the usual range on users with MFA."."""
        parts = []
        for standing, words in (
            (AHEAD, "ahead of most on"),
            (BEHIND, "behind most on"),
            (USUAL, "in the usual range on"),
        ):
            found = [f.measure.phrase for f in self.figures if f.standing == standing]
            if found:
                parts.append(f"{words} {_join(found)}")
        if not parts:
            return ""
        text = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", and " + parts[-1]
        return text[0].upper() + text[1:] + "."

    def only(self, shows) -> Benchmark:
        """With only the figures whose measure ``shows`` says this person may see."""
        return Benchmark(self.month, tuple(f for f in self.figures if shows(f.measure)))


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _nearest(value: float, step: float) -> float:
    return math.floor(value / step + 0.5) * step


def _rounded(value, unit: str):
    if unit == "grade":
        return value
    if unit == "currency":
        return _nearest(value, 0.5)
    if unit == "count":
        whole = _nearest(value, 1)
        return int(whole if whole < 10 else _nearest(value, 5))
    return int(_nearest(value, 1))


def _range(values: list, unit: str) -> tuple | None:
    """The lower quartile, median and upper quartile of the other clients, rounded, or None for fewer than
    ``MIN_OTHERS``. Of grades, which have no halfway, the nearest ones that take in the middle half."""
    if len(values) < MIN_OTHERS:
        return None
    if unit == "grade":
        ordered, last = sorted(values), len(values) - 1
        return ordered[last // 4], ordered[last // 2], ordered[math.ceil(last * 3 / 4)]
    return tuple(_rounded(v, unit) for v in quantiles(values, n=4, method="inclusive"))


def compare(mine: grades.Peer, others: list[grades.Peer], month: date) -> Benchmark:
    """This client beside the others. A figure this client doesn't have is left out."""
    figures = []
    for m in MEASURES:
        value = getattr(mine, m.key)
        if value is None:
            continue
        known = [v for p in others if (v := getattr(p, m.key)) is not None]
        figures.append(Figure(m, value, *(_range(known, m.unit) or ())))
    return Benchmark(month, tuple(figures))


# -- The month's figures ---------------------------------------------------------------------------------


def _judged(peer: grades.Peer) -> grades.Peer:
    """Without a grade too few checks ran to count findings: no findings isn't the same as none found."""
    if peer.letter is None:
        peer.severe = None
    return peer


def _month(when: datetime) -> str:
    return f"{when:%Y-%m}"


def freeze(conn, now: datetime | None = None) -> int:
    """Keep every client's figures for this month, unless they've been kept already; returns how many. The worker's
    daily pass calls it, so it happens on the first day of the month the worker runs. Until enough clients have
    figures for any comparison nothing is kept, and the next day tries again, so an MSP adding its first clients
    doesn't wait for the next month. The figures are the ones last stored for the Clients list."""
    now = now or datetime.now(UTC)
    month = _month(now)
    if conn.execute("SELECT 1 FROM summary_cache WHERE kind = ? AND fingerprint = ? LIMIT 1", (KIND, month)).fetchone():
        return 0
    since = (now - timedelta(days=FRESH_DAYS)).strftime(ISO)
    ids = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM tenants t WHERE enabled = 1 AND archived_at IS NULL AND EXISTS (SELECT 1 FROM runs r"
            " WHERE r.tenant_id = t.id AND r.finished_at >= ? AND r.status IN ('succeeded', 'partial'))",
            (since,),
        )
    ]
    kept = grades.peers_by_tenant(conn, ids)
    if len(kept) <= MIN_OTHERS:
        return 0
    with transaction(conn):
        conn.execute("DELETE FROM summary_cache WHERE kind = ?", (KIND,))
        conn.executemany(
            "INSERT INTO summary_cache (tenant_id, kind, fingerprint, data, built_at) VALUES (?, ?, ?, ?, ?)",
            [
                (tid, KIND, month, json.dumps({m.key: getattr(_judged(peer), m.key) for m in MEASURES}), utcnow())
                for tid, peer in kept.items()
            ],
        )
    return len(kept)


def _others(conn, tenant_id: int, now: datetime) -> tuple[date, list[grades.Peer]] | None:
    """The other clients' figures as last kept: this month's, or last month's until the worker keeps this one's."""
    rows = conn.execute(
        "SELECT c.tenant_id, c.fingerprint, c.data FROM tenants t JOIN summary_cache c ON c.tenant_id = t.id"
        " AND c.kind = ? WHERE t.archived_at IS NULL",
        (KIND,),
    ).fetchall()
    month = max((r["fingerprint"] for r in rows), default="")
    if month not in (_month(now), _month(now.replace(day=1) - timedelta(days=1))):
        return None
    peers = [
        grades.Peer(**json.loads(r["data"])) for r in rows if r["fingerprint"] == month and r["tenant_id"] != tenant_id
    ]
    return date.fromisoformat(f"{month}-01"), peers


def build(conn, report, now: datetime | None = None) -> Benchmark | None:
    """How a client stands, from its monthly review (``monthly_review.Report``, already without what the month-end
    reviewer left out) and the other clients' figures kept for the month. None before any have been kept."""
    found = _others(conn, report.tenant["id"], now or datetime.now(UTC))
    if found is None:
        return None
    month, others = found
    kpis = {k.key: k for k in report.kpis}
    mine = _judged(grades.peer_of(grades.grade(report.results).letter, kpis, report.counts))
    return compare(mine, others, month)
