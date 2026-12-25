"""Peer comparison: how one client stands against the MSP's other clients, without saying anything about any of them.

Each figure (grade, Secure Score, users with MFA, privileged accounts, open critical and high findings, licence
waste per user) is set beside the usual range of the other clients: the middle half of them (the quartiles) and
the median. A client can be shown this, so what it says is kept to what can't give another client away:

* a figure needs ``MIN_OTHERS`` other clients that have it, not counting the client itself; with fewer it says
  there aren't enough clients to compare;
* no client is named or counted, and there is never a lowest, a highest or a place in a list;
* the range is rounded (``_rounded``): percentages to the nearest 5, counts to the nearest 5 from 10 up, waste per
  user to the nearest half. With 5 or 9 others the quartiles and the median are three clients' own figures, so
  this is all that blurs them;
* the range is worked out once a month (``freeze``) and stays as it was until the next, whatever happens to the
  clients behind it: a client's data changing, or a client being archived or deleted, moves nothing, so nobody can
  take one client's figure from the difference;
* someone who can open some of the clients behind a figure but not all of them only gets it when at least
  ``MIN_OTHERS`` are ones they can't open (``Benchmark.seen_by``). Otherwise what they know of the rest would give
  the hidden ones away.

The clients behind a range are every other client that wasn't paused or archived and had a collection in the last
``FRESH_DAYS`` days when it was worked out. What's kept for a client is a ``summary_cache`` row of kind ``KIND``:
each figure's range of the *others*, as rounded, and the ids of the clients behind it, and nothing else about them.
A client added during a month has no row, and no comparison, until the next.

It's shown in three places, and to a client only where the MSP chose it: the "Compared with other clients" block of
a report design (``designs.py``, in no starting design), the client portal's page of the same name
(``client_portal.py``, off until picked) and, for staff, a line on the client's Overview. A file made to be sent
has no viewer, so it holds the range whoever opens it later.

The Grade page's own comparison (``grades.compare``) is for staff: it's live, by size and only of clients that
person sees.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from statistics import quantiles

from .. import grades
from ..db import transaction, utcnow
from ..times import ISO

KIND = "peers"  # the summary_cache kind: the range of a client's others, kept for the month (its fingerprint)
MIN_OTHERS = 5
FRESH_DAYS = 31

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
    behind: tuple[int, ...] = ()  # the clients the range was worked out from, those since deleted left out
    deleted: bool = False  # whether any of them has been deleted since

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
    month: date  # when the ranges were worked out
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

    def seen_by(self, sees: Sees) -> Benchmark:
        """As one person may have it: a figure keeps its range only if they can open every client behind it, or if
        ``MIN_OTHERS`` or more are ones they can't. In between, knowing the others gives the hidden ones away."""
        return Benchmark(self.month, tuple(f if _safe(f, sees) else _alone(f) for f in self.figures))


# Whether a person can open a measure's figure on a client (its id, or None for one since deleted).
Sees = Callable[[Measure, "int | None"], bool]


def _safe(f: Figure, sees: Sees) -> bool:
    hidden = sum(1 for tid in f.behind if not sees(f.measure, tid))
    # A deleted client can't be asked about, so it never helps make up the MIN_OTHERS.
    return hidden >= MIN_OTHERS or (hidden == 0 and (not f.deleted or sees(f.measure, None)))


def _alone(f: Figure) -> Figure:
    """The client's own figure, without the range."""
    return replace(f, low=None, median=None, high=None, behind=(), deleted=False)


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
    return int(_nearest(value, 5))


def _range(values: list, unit: str) -> tuple | None:
    """The lower quartile, median and upper quartile of the other clients, rounded, or None for fewer than
    ``MIN_OTHERS``. Of grades, which have no halfway, the nearest ones that take in the middle half."""
    if len(values) < MIN_OTHERS:
        return None
    if unit == "grade":
        ordered, last = sorted(values), len(values) - 1
        return ordered[last // 4], ordered[last // 2], ordered[math.ceil(last * 3 / 4)]
    return tuple(_rounded(v, unit) for v in quantiles(values, n=4, method="inclusive"))


def ranges(others: dict[int, grades.Peer]) -> dict[str, dict]:
    """By measure, the range of these clients (by id) and which of them it's from, for the measures enough of them
    have. This is all that's ever kept of them."""
    out = {}
    for m in MEASURES:
        known = {tid: v for tid, p in others.items() if (v := getattr(p, m.key)) is not None}
        if found := _range(list(known.values()), m.unit):
            out[m.key] = {"range": list(found), "behind": sorted(known)}
    return out


def compare(mine: grades.Peer, kept: dict[str, dict], month: date, existing: set[int] | None = None) -> Benchmark:
    """This client beside the ranges kept for it (``ranges``). A figure this client doesn't have is left out.
    ``existing`` are the ids of the clients that haven't been deleted since (None: all of them)."""
    figures = []
    for m in MEASURES:
        value = getattr(mine, m.key)
        if value is None:
            continue
        if m.key not in kept:
            figures.append(Figure(m, value))
            continue
        behind = kept[m.key]["behind"]
        still = tuple(tid for tid in behind if existing is None or tid in existing)
        figures.append(Figure(m, value, *kept[m.key]["range"], behind=still, deleted=len(still) < len(behind)))
    return Benchmark(month, tuple(figures))


# -- The month's ranges ----------------------------------------------------------------------------------


def _judged(peer: grades.Peer) -> grades.Peer:
    """Without a grade too few checks ran to count findings: no findings isn't the same as none found."""
    if peer.letter is None:
        peer.severe = None
    return peer


def _month(when: datetime) -> str:
    return f"{when:%Y-%m}"


def freeze(conn, now: datetime | None = None) -> int:
    """Work out and keep, for every client, the range of its others for this month, unless that's been done already;
    returns how many clients are behind them. The worker's daily pass calls it, so it happens on the first day of
    the month the worker runs. Until there are enough clients for any comparison nothing is kept, and the next day
    tries again, so an MSP adding its first clients doesn't wait for the next month. The figures are the ones last
    stored for the Clients list. A paused client, or one not collected lately, gets a range but is in nobody's."""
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
    peers = {tid: _judged(peer) for tid, peer in grades.peers_by_tenant(conn, ids).items()}
    if len(peers) <= MIN_OTHERS:
        return 0
    everyone = [r["id"] for r in conn.execute("SELECT id FROM tenants WHERE archived_at IS NULL")]
    rows = [
        (tid, KIND, month, json.dumps(ranges({t: p for t, p in peers.items() if t != tid})), utcnow())
        for tid in everyone
    ]
    with transaction(conn):
        conn.execute("DELETE FROM summary_cache WHERE kind = ?", (KIND,))
        conn.executemany(
            "INSERT INTO summary_cache (tenant_id, kind, fingerprint, data, built_at) VALUES (?, ?, ?, ?, ?)", rows
        )
    return len(peers)


def _kept(conn, tenant_id: int, now: datetime) -> tuple[date, dict, set[int]] | None:
    """The ranges kept for this client, this month's or last month's until the worker has worked out this one's, and
    the clients that still exist."""
    row = conn.execute(
        "SELECT fingerprint, data FROM summary_cache WHERE tenant_id = ? AND kind = ?", (tenant_id, KIND)
    ).fetchone()
    if row is None or row["fingerprint"] not in (_month(now), _month(now.replace(day=1) - timedelta(days=1))):
        return None
    existing = {r["id"] for r in conn.execute("SELECT id FROM tenants")}  # an id is never handed out twice
    return date.fromisoformat(f"{row['fingerprint']}-01"), json.loads(row["data"]), existing


def build(conn, report, now: datetime | None = None, sees: Sees | None = None) -> Benchmark | None:
    """How a client stands, from its monthly review (``monthly_review.Report``, already without what the month-end
    reviewer left out, which still counts in its letter) and the ranges kept for it. None before any have been. A copy
    that leaves a problem out has no figure for open findings: a true one would say how many were left out. ``sees`` is
    the person looking (``web.access.sees_behind``): a page always gives it, only a file made to be sent has none."""
    found = _kept(conn, report.tenant["id"], now or datetime.now(UTC))
    if found is None:
        return None
    month, kept, existing = found
    kpis = {k.key: k for k in report.kpis}
    mine = _judged(
        grades.peer_of(
            report.graded.letter,
            kpis,
            {} if report.withheld or report.ran < max(1, len(report.unavailable)) else report.counts,
        )
    )
    compared = compare(mine, kept, month, existing)
    if report.graded.rules == grades.NOW and report.graded.since[:7] >= f"{month:%Y-%m}":
        # The others' range is from before grades counted more: nothing to set this one beside until next month's.
        compared = compared.only(lambda m: m.key != "letter")
    return compared if sees is None else compared.seen_by(sees)
