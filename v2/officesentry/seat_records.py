"""What was agreed with each client, what was decided by hand and what was billed, beside the counts of ``seats.py``.

* **Agreements** (``seat_agreements``): the number of seats and the price of one a month, from a month on. The one in
  force is the latest from that month or before, so changing next year's leaves this year's alone.
* **Choices** (``seat_choices``): one account or computer someone said to always count, or never to.
* **Recorded months** (``seat_months``): the count as it was billed, with what was agreed then, the rules in words and
  everyone counted or left out. Nothing changes a recorded month. Recording it again adds a version beside the first,
  with why. Its names go after ``retention.seat_months`` (``seats.prune_names``); its figures stay.

What was agreed and its price are the MSP's own business. They're read only by ``web/seats.py``, whose pages need
``billing.view``: never by a report, the API, an AI assistant, an email or anything a client's own people open. The
activity log says that they were changed, never to what.

The rows of All clients come from ``facts``, which ``reports/precomputed.py`` keeps between collections. They hold
counts only, and agreed numbers and recorded months are read as they are.
"""

from __future__ import annotations

import hashlib
import json
import re
import zlib
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from . import licences, seats
from .db import utcnow
from .reports import precomputed
from .seats import Choice, Item, LineCount, Rules

MONTH_RE = re.compile(r"20\d\d-(0[1-9]|1[0-2])")
SEATS_MAX = 1_000_000
PRICE_MAX_MINOR = 10_000_000  # 100,000.00 a seat
NOTE_MAX = 300
BACK = 12  # months before this one that can be opened, besides recorded ones
AHEAD = 12  # months from now that a new agreement can start in


# -- What was agreed ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Agreement:
    line: str
    from_month: str
    agreed: int | None
    price_minor: int | None
    by: str = ""
    at: str = ""
    id: int = 0


def agreements(conn, tenant_ids: Iterable[int]) -> dict[int, list[Agreement]]:
    """Every agreement of these clients, the latest first."""
    ids = list(tenant_ids)
    out: dict[int, list[Agreement]] = {t: [] for t in ids}
    for some in _chunks(ids):
        rows = conn.execute(
            f"SELECT * FROM seat_agreements WHERE tenant_id IN ({','.join('?' * len(some))})"
            " ORDER BY from_month DESC, line",
            some,
        )
        for r in rows:
            out[r["tenant_id"]].append(
                Agreement(r["line"], r["from_month"], r["agreed"], r["price_minor"], r["set_by"], r["set_at"], r["id"])
            )
    return out


def _chunks(ids: list[int], size: int = 500):
    for i in range(0, len(ids), size):
        yield ids[i : i + size]


def in_force(found: list[Agreement], line: str, month: str) -> Agreement | None:
    """The agreement for one line in a month; None when nothing was agreed by then."""
    return max((a for a in found if a.line == line and a.from_month <= month), key=lambda a: a.from_month, default=None)


def agree(conn, tenant_id: int, line: str, from_month: str, agreed: int | None, price: int | None, user: str) -> bool:
    """Set what's agreed from a month on, in the caller's transaction. Whether it changed anything."""
    now = in_force(agreements(conn, [tenant_id])[tenant_id], line, from_month)
    if (now.agreed, now.price_minor) == (agreed, price) if now else agreed is None and price is None:
        return False
    conn.execute(
        "INSERT INTO seat_agreements (tenant_id, line, from_month, agreed, price_minor, set_by, set_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(tenant_id, line, from_month) DO UPDATE SET"
        " agreed = excluded.agreed, price_minor = excluded.price_minor, set_by = excluded.set_by,"
        " set_at = excluded.set_at",
        (tenant_id, line, from_month, agreed, price, user, utcnow()),
    )
    return True


def withdraw(conn, tenant_id: int, agreement_id: int) -> Agreement | None:
    """Delete one agreement, so the one before it is in force again. Returns what it was."""
    found = next((a for a in agreements(conn, [tenant_id])[tenant_id] if a.id == agreement_id), None)
    if found is not None:
        conn.execute("DELETE FROM seat_agreements WHERE id = ? AND tenant_id = ?", (agreement_id, tenant_id))
    return found


def parse_seats(raw: str) -> tuple[int | None, str | None]:
    """An agreed number as typed ("" for none), or the error to show."""
    raw = (raw or "").strip().replace(",", "")
    if not raw:
        return None, None
    if not re.fullmatch(r"[0-9]{1,9}", raw) or int(raw) > SEATS_MAX:
        return None, f"Enter a whole number up to {SEATS_MAX:,}, or leave it blank."
    return int(raw), None


def parse_price(raw: str) -> tuple[int | None, str | None]:
    """A price as typed, in hundredths ("12.50" is 1250; "" for none), or the error to show."""
    raw = re.sub(r"^[^\w,.\-]+", "", (raw or "").strip())  # a currency sign
    if not raw:
        return None, None
    wrong = "Enter a price like 12.50, or leave it blank."
    if not re.fullmatch(r"[0-9,]{0,20}(\.[0-9]{0,20})?", raw):
        return None, wrong
    if re.fullmatch(r"[0-9]{1,20},[0-9]{1,2}", raw):  # 12,50
        raw = raw.replace(",", ".")
    try:
        minor = Decimal(raw.replace(",", "")) * 100
    except InvalidOperation:
        minor = Decimal("-1")
    if not minor.is_finite() or minor != minor.to_integral_value() or not 0 <= minor <= PRICE_MAX_MINOR:
        return None, wrong
    return int(minor), None


# -- What was decided by hand ---------------------------------------------------------------------------


def choices(conn, tenant_id: int) -> seats.Choices:
    rows = conn.execute("SELECT * FROM seat_choices WHERE tenant_id = ? ORDER BY name, id", (tenant_id,))
    return {
        (r["line"], r["object_id"]): Choice(
            r["line"], r["object_id"], r["name"], bool(r["counts"]), r["note"], r["set_by"], r["set_at"]
        )
        for r in rows
    }


def choose(conn, tenant_id: int, item: Item, line: str, counts: bool, note: str, user: str) -> None:
    """Always count one account, computer or mailbox, or never. Call it in a transaction."""
    conn.execute(
        "INSERT INTO seat_choices (tenant_id, line, object_id, name, counts, note, set_by, set_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(tenant_id, line, object_id) DO UPDATE SET"
        " name = excluded.name, counts = excluded.counts, note = excluded.note, set_by = excluded.set_by,"
        " set_at = excluded.set_at",
        (tenant_id, line, item.key, item.name, int(counts), note, user, utcnow()),
    )


def forget(conn, tenant_id: int, line: str, key: str) -> bool:
    """Go back to the rules for one."""
    where = "tenant_id = ? AND line = ? AND object_id = ?"
    return conn.execute(f"DELETE FROM seat_choices WHERE {where}", (tenant_id, line, key)).rowcount > 0


# -- One line, as pages show it -------------------------------------------------------------------------


@dataclass
class Figure:
    """One line of a month: the count, what was agreed and how it moved, frozen for a recorded month."""

    line: str
    count: int | None = None
    problem: str = ""
    as_of: str = ""
    known: int | None = None
    known_on: str = ""
    before: int | None = None  # the month before's count, when it's known
    added: int | None = None
    gone: int | None = None
    agreed: int | None = None
    price_minor: int | None = None

    @property
    def difference(self) -> int | None:
        """How many more there are than agreed (fewer: below zero); None unless both are known."""
        return None if self.count is None or self.agreed is None else self.count - self.agreed

    @property
    def worth(self) -> float | None:
        """What the difference comes to a month."""
        return None if self.difference is None or self.price_minor is None else self.difference * self.price_minor / 100

    @property
    def total(self) -> float | None:
        """What the count comes to a month at the agreed price."""
        return None if self.count is None or self.price_minor is None else self.count * self.price_minor / 100

    @property
    def price(self) -> float | None:
        return None if self.price_minor is None else self.price_minor / 100


COUNTED = ("count", "problem", "as_of", "known", "known_on", "before", "added", "gone")
KEPT = (*COUNTED, "agreed", "price_minor")


def _figure(line: str, stored: dict) -> Figure:
    return Figure(line, **{k: stored.get(k) for k in KEPT if stored.get(k) is not None})


def with_agreed(figures: dict[str, Figure], found: list[Agreement], month: str) -> dict[str, Figure]:
    """The figures with what's agreed for the month beside them."""
    for line, f in figures.items():
        a = in_force(found, line, month)
        f.agreed, f.price_minor = (a.agreed, a.price_minor) if a else (None, None)
    return figures


def agreed_since(kept: dict[str, Figure], found: list[Agreement], month: str) -> dict[str, Figure]:
    """The lines of a recorded month whose agreed number or price is another one now, with the recorded count beside
    what's agreed now. The recorded figures stay as they are."""
    now = with_agreed({line: replace(f) for line, f in kept.items()}, found, month)
    return {
        line: f for line, f in now.items() if (f.agreed, f.price_minor) != (kept[line].agreed, kept[line].price_minor)
    }


# -- Recorded months ------------------------------------------------------------------------------------


@dataclass
class Recorded:
    id: int
    tenant_id: int
    month: str
    version: int
    reason: str
    currency: str
    figures: dict[str, Figure]
    rules: dict[str, str]
    by: str
    at: str
    named: bool  # whether its names are still kept


_RECORD = (
    "id, tenant_id, month, version, reason, currency, figures, rules, recorded_by, recorded_at,"
    " items IS NOT NULL AS named"
)


def _recorded(r) -> Recorded:
    figures = {line: _figure(line, f) for line, f in json.loads(r["figures"]).items() if line in seats.LINES}
    return Recorded(
        r["id"],
        r["tenant_id"],
        r["month"],
        r["version"],
        r["reason"],
        r["currency"],
        figures,
        json.loads(r["rules"]),
        r["recorded_by"],
        r["recorded_at"],
        bool(r["named"]),
    )


def latest(conn, tenant_ids: Iterable[int], month: str) -> dict[int, Recorded]:
    """The month as last recorded for each of these clients that has it."""
    out = {}
    for some in _chunks(list(tenant_ids)):
        rows = conn.execute(
            f"SELECT {_RECORD} FROM seat_months WHERE month = ? AND tenant_id IN ({','.join('?' * len(some))})"
            " ORDER BY version",
            (month, *some),
        )
        out |= {r["tenant_id"]: _recorded(r) for r in rows}
    return out


def history(conn, tenant_id: int) -> list[Recorded]:
    """Every recorded month of a client, each version of it, the newest first."""
    rows = conn.execute(
        f"SELECT {_RECORD} FROM seat_months WHERE tenant_id = ? ORDER BY month DESC, version DESC", (tenant_id,)
    )
    return [_recorded(r) for r in rows]


Moves = dict[str, list[seats.Move]]


@dataclass
class Names:
    """Who and what a month counted and left out, by line (without the lines that aren't known), and how that moved
    since the month before."""

    items: dict[str, list[Item]] = field(default_factory=dict)
    added: Moves = field(default_factory=dict)
    gone: Moves = field(default_factory=dict)

    def packed(self) -> bytes:
        stored = {
            "items": {line: [asdict(i) for i in found] for line, found in self.items.items()},
            "added": {line: [asdict(m) for m in found] for line, found in self.added.items()},
            "gone": {line: [asdict(m) for m in found] for line, found in self.gone.items()},
        }
        return zlib.compress(json.dumps(stored).encode())

    @classmethod
    def unpacked(cls, blob: bytes) -> Names:
        def moves(found: dict) -> Moves:
            return {
                line: [seats.Move(Item(**m["item"]), m["why"], m.get("for_client", "")) for m in ms]
                for line, ms in found.items()
            }

        stored = json.loads(zlib.decompress(blob))
        items = {line: [Item(**i) for i in found] for line, found in stored["items"].items()}
        return cls(items, moves(stored["added"]), moves(stored["gone"]))


def names_of(conn, record: Recorded) -> Names | None:
    """Everyone in a recorded month; None once its names are gone."""
    row = conn.execute("SELECT items FROM seat_months WHERE id = ?", (record.id,)).fetchone()
    return None if row is None or row["items"] is None else Names.unpacked(row["items"])


def months(conn, tenant_ids: Iterable[int], now: datetime) -> list[str]:
    """The months worth offering: this one, the ``BACK`` before it, and every recorded one, newest first."""
    this = seats.month_of(now)
    found = {seats.shift(this, -n) for n in range(BACK + 1)}
    for some in _chunks(list(tenant_ids)):
        marks = ",".join("?" * len(some))
        rows = conn.execute(f"SELECT DISTINCT month FROM seat_months WHERE tenant_id IN ({marks})", some)
        found |= {r["month"] for r in rows}
    return sorted(found, reverse=True)


# -- A client's month -----------------------------------------------------------------------------------


@dataclass
class Count:
    """One client's month, counted from its data: everyone in it, the figures and how they moved."""

    month: str
    rules: Rules
    lines: dict[str, LineCount]
    figures: dict[str, Figure]
    names: Names
    since: str = ""  # what the month before is: "recorded" as it was billed, or "counted" from the data kept
    counted: str = ""  # a fingerprint of who was counted


def work_out(conn, tenant, month: str, now: datetime | None = None) -> Count:
    """Count a client's month by its rules as they are now, and compare it with the month before."""
    now = now or datetime.now(UTC)
    tid = tenant["id"]
    r, chosen = seats.rules(conn, tid), choices(conn, tid)
    lines = seats.count(conn, tenant, month, r, chosen, now)
    known = Names({line: c.items for line, c in lines.items() if c.count is not None})
    out = Count(month, r, lines, {}, known, counted=_who(lines, r))
    for line, c in lines.items():
        out.figures[line] = Figure(line, c.count, c.problem, c.as_of, c.known, c.known_on)
    prior = seats.shift(month, -1)
    record = latest(conn, [tid], prior).get(tid)
    if record is not None:
        out.since = "recorded"
        was = {line: f.count for line, f in record.figures.items()}
        items = (names_of(conn, record) or Names()).items
    else:
        earlier = seats.count(conn, tenant, prior, r, chosen, now)
        was = {line: c.count for line, c in earlier.items()}
        items = {line: c.items for line, c in earlier.items() if c.count is not None}
        out.since = "counted" if items else ""
    for line, c in lines.items():
        f = out.figures[line]
        f.before = was.get(line)
        if c.count is None or f.before is None or line not in items:
            continue
        came, went = seats.moves(items[line], c.items, line)
        known.added[line], known.gone[line] = came, went
        f.added, f.gone = len(came), len(went)
    return out


def _who(lines: dict[str, LineCount], r: Rules) -> str:
    """Names who a count is made of, so recording it refuses when that has changed since someone looked."""
    parts = [[line, c.problem, sorted(i.key for i in c.counted)] for line, c in sorted(lines.items())]
    return hashlib.sha256(json.dumps([parts, seats.in_words(r)]).encode()).hexdigest()


def digest(counted: str, figures: dict[str, Figure], currency: str) -> str:
    """What someone agrees to when they record a month: who is counted, and what was agreed for it."""
    agreed = [[line, f.agreed, f.price_minor] for line, f in sorted(figures.items())]
    return hashlib.sha256(json.dumps([counted, agreed, currency]).encode()).hexdigest()[:32]


def record(conn, tenant, found: Count, user: str, reason: str = "") -> int:
    """Keep a month as it's billed: a new version of it, in the caller's transaction. Returns the version."""
    tid = tenant["id"]
    was = latest(conn, [tid], found.month).get(tid)
    version = was.version + 1 if was else 1
    figures = with_agreed(found.figures, agreements(conn, [tid])[tid], found.month)
    conn.execute(
        "INSERT INTO seat_months (tenant_id, month, version, reason, currency, figures, rules, items, recorded_by,"
        " recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tid,
            found.month,
            version,
            reason,
            licences.currency(conn),
            json.dumps({line: {k: getattr(f, k) for k in KEPT} for line, f in figures.items()}),
            json.dumps(seats.in_words(found.rules)),
            found.names.packed(),
            user,
            utcnow(),
        ),
    )
    return version


# -- All clients ----------------------------------------------------------------------------------------


@dataclass
class Row:
    """One client on All clients."""

    tenant: dict
    figures: dict[str, Figure] = field(default_factory=dict)
    recorded: Recorded | None = None
    digest: str = ""  # not recorded yet: what recording it agrees to
    late: bool = False  # still being worked out by the worker
    agreed_since: bool = False  # recorded, and what's agreed for the month was changed afterwards

    @property
    def unknown(self) -> bool:
        return any(f.count is None for f in self.figures.values())

    @property
    def ready(self) -> bool:
        """Whether it can be recorded with one tick: everything about it is known."""
        return bool(self.figures) and self.recorded is None and not self.late and not self.unknown


def facts(conn, tenant, month: str, now: datetime | None = None) -> dict:
    """One client's counts for a month as All clients shows them, without a name in them."""
    found = work_out(conn, tenant, month, now)
    figures = {line: {k: getattr(f, k) for k in COUNTED} for line, f in found.figures.items()}
    return {"figures": figures, "counted": found.counted}


def overview(
    conn,
    tenants,
    month: str,
    allowance: precomputed.Allowance | None = None,
    now: datetime | None = None,
    rebuild: bool = False,
) -> list[Row]:
    """A row for each client: as recorded, or counted now (from the stored row while nothing it's built from has
    moved). ``allowance``: how long to spend building; the clients it doesn't get to are ``late``."""
    ids = [t["id"] for t in tenants]
    done, agreed = latest(conn, ids, month), agreements(conn, ids)
    currency = licences.currency(conn)
    stored = precomputed.stored_rows(conn, precomputed.SEATS + month, tenants, now, rebuild)
    out = []
    for t in tenants:
        if t["id"] in done:
            kept = done[t["id"]]
            changed = bool(agreed_since(kept.figures, agreed[t["id"]], month))
            out.append(Row(t, kept.figures, kept, agreed_since=changed))
            continue
        fingerprint = stored.fingerprint(t) if stored else ""
        data = stored.get(t, fingerprint) if stored else None
        if data is None:
            data = (
                allowance.build(t, lambda t=t: facts(conn, t, month, now)) if allowance else facts(conn, t, month, now)
            )
            if data is None:
                out.append(Row(t, late=True))
                continue
            if stored:
                stored.save(t, fingerprint, data)
        figures = {line: _figure(line, f) for line, f in data["figures"].items()}
        with_agreed(figures, agreed[t["id"]], month)
        out.append(Row(t, figures, digest=digest(data["counted"], figures, currency)))
    return out


def refresh(conn, tenant, rebuild: bool = False) -> None:
    """Build this month's row and last month's, the two people bill from, ahead of anyone opening the page."""
    this = seats.month_of(datetime.now(UTC))
    for month in (this, seats.shift(this, -1)):
        overview(conn, [tenant], month, rebuild=rebuild)
