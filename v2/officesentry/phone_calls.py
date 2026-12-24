"""Teams calls to and from outside phone numbers, kept as totals: what they cost, who made them and which of the
client's own numbers they used.

Microsoft lists every call with both numbers, the person and the time. That's personal data about the client's people
and about whoever they rang, so the collector adds the calls up as it reads them and only totals are ever stored: never
a call, an outside number, a time of day or who rang which country. Three kinds of total:

* ``phone_call_month``: the client's month, by country and by how the calls were carried, for ``MONTHS_KEPT`` months;
* ``phone_call_person``: one person's month;
* ``phone_number_use``: how many calls one of the client's own numbers had in a month.

The last two are about people. They're only kept in the latest collection, for as long as ``retention``'s
``call_months`` says (``first_month_kept``), and never in the daily history.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from . import client_settings
from .snapshot import TenantSnapshot

COLLECTOR = "phone_calls"
PERMISSION = "CallRecord-PstnCalls.Read.All"  # added in 2.10
STATUS, MONTH, PERSON, NUMBER = "phone_calls_status", "phone_call_month", "phone_call_person", "phone_number_use"
CALL_KINDS = (MONTH, PERSON, NUMBER)  # who may open Phone calls may see these, nobody else
ABOUT_PEOPLE = (PERSON, NUMBER)
MONTHS_KEPT = 13  # the client's own totals: a year, and the same month last year
PEOPLE_MONTHS = 3  # those about people, counting the month it is, unless the retention settings say otherwise
PEOPLE_LIMITS = (2, 13)  # last month's bill can always be explained, and nothing is kept forever

CALLING_PLAN, OPERATOR, DIRECT = "Calling Plan", "Operator Connect", "Direct Routing"
UNKNOWN = "Not known"
NOBODY = "-"  # calls no person made or took: auto attendants, call queues, bots


# -- Months ------------------------------------------------------------------------------------------


def month_back(month: str, n: int) -> str:
    """The month ``n`` before ``month`` ("2026-01", 1 -> "2025-12"); a negative ``n`` goes forward."""
    index = int(month[:4]) * 12 + int(month[5:7]) - 1 - n
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def expired(object_id: str, first: str) -> bool:
    """Whether a total (its ID starts with its month) is from before the ``first`` month kept."""
    return object_id[:7] < first


def first_month(months: int, now: datetime | None = None) -> str:
    """The earliest of the last ``months`` months, counting this one."""
    return month_back(f"{now or datetime.now(UTC):%Y-%m}", months - 1)


def first_month_kept(conn, tenant_id: int, now: datetime | None = None) -> str:
    """The earliest month whose totals about people are kept for one client: the collector stores none from before
    it, so nothing waits for the daily prune to go. ``retention`` reads the same setting for the prune (it can't be
    asked here, because it needs the collectors)."""
    key = client_settings.RETENTION + "call_months"
    raw = client_settings.own(conn, tenant_id, (key,)).get(key)
    if raw is None:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        raw = row["value"] if row else PEOPLE_MONTHS
    low, high = PEOPLE_LIMITS
    try:
        return first_month(min(max(int(raw), low), high), now)
    except ValueError:  # as in retention, one that can't be read deletes nothing early
        return first_month(high, now)


# -- Adding calls up ------------------------------------------------------------------------------------


def digits(number) -> str:
    """A number as its digits alone, without an extension, so "+44 1632 960123" and "441632960123" match."""
    return re.sub(r"\D", "", number.lower().partition(";ext=")[0]) if isinstance(number, str) else ""


def received(call_type) -> bool:
    """Whether a call came in ("user_in", "dr_in_bot", "ByotInUcap") rather than went out."""
    kind = call_type.lower() if isinstance(call_type, str) else ""
    return "_in" in kind or kind.startswith("byotin")


def _amount(value) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


def _word(value) -> str:
    return value.strip() if isinstance(value, str) else ""


@dataclass
class Tally:
    """Some calls added up."""

    made: int = 0
    received: int = 0
    seconds: float = 0
    abroad: int = 0
    cost: Counter = field(default_factory=Counter)  # by currency; empty when Microsoft doesn't price the calls

    def add(self, incoming: bool, seconds: float, abroad: bool, charge: float, currency: str) -> None:
        if incoming:
            self.received += 1
        else:
            self.made += 1
            self.abroad += abroad
        self.seconds += seconds
        if currency:
            self.cost[currency] += charge

    def data(self) -> dict:
        return {
            "made": self.made,
            "received": self.received,
            "minutes": round(self.seconds / 60, 1),
            "abroad": self.abroad,
            "cost": {c: round(v, 4) for c, v in sorted(self.cost.items())},
        }


class MonthTotals:
    """One month's calls, added up a page at a time. ``own`` maps the client's own numbers (``digits``) to their IDs:
    only those are ever counted by number, so nobody else's number can end up in a total."""

    def __init__(self, month: str, own: dict[str, str]):
        self.month, self.own = month, own
        self.total = Tally()
        self.countries: dict[str, Tally] = {}
        self.carriers: dict[str, Tally] = {}
        self.people: dict[str, tuple[Tally, str, str]] = {}
        self.numbers: Counter = Counter()
        self._seen: set[str] = set()

    def add_plan_calls(self, rows: Iterable[dict]) -> None:
        """Calls Microsoft carried or billed (``getPstnCalls``)."""
        for r in rows:
            if not self._new(r, "p"):
                continue
            charge = _amount(r.get("charge"))
            operator = _word(r.get("operator"))
            carrier = CALLING_PLAN if charge or operator.lower() in ("", "microsoft") else OPERATOR
            abroad = _word(r.get("destinationContext")).lower() == "international"
            currency = _word(r.get("currency")).upper() or (UNKNOWN if charge else "")
            if carrier != CALLING_PLAN:
                currency = ""  # the operator sends its own bill
            incoming = self._add(r, carrier, abroad, charge, currency)
            if not incoming:
                country = _word(r.get("destinationName")) or UNKNOWN
                self.countries.setdefault(country, Tally()).add(
                    False, _amount(r.get("duration")), abroad, charge, currency
                )

    def add_direct_calls(self, rows: Iterable[dict]) -> None:
        """Calls over the client's own phone line (``getDirectRoutingCalls``), which come with no cost or country."""
        for r in rows:
            if r.get("successfulCall") is not False and self._new(r, "d"):
                self._add(r, DIRECT, False, 0.0, "")

    def _new(self, row: dict, log: str) -> bool:
        """Whether the call is this month's and not counted yet: a page can repeat what the one before it had."""
        started = _word(row.get("startDateTime")) or _word(row.get("endDateTime"))
        if started and started[:7] != self.month:
            return False
        if call := _word(row.get("id")):
            if log + call in self._seen:
                return False
            self._seen.add(log + call)
        return True

    def _add(self, row: dict, carrier: str, abroad: bool, charge: float, currency: str) -> bool:
        incoming, seconds = received(row.get("callType")), _amount(row.get("duration"))
        user = _word(row.get("userId")).lower() or NOBODY
        if user not in self.people:
            self.people[user] = (Tally(), _word(row.get("userDisplayName")), _word(row.get("userPrincipalName")))
        for tally in (self.total, self.carriers.setdefault(carrier, Tally()), self.people[user][0]):
            tally.add(incoming, seconds, abroad, charge, currency)
        if own := self.own.get(digits(row.get("calleeNumber" if incoming else "callerNumber"))):
            self.numbers[own] += 1
        return incoming

    def objects(self, **extra) -> dict[str, list[tuple[str, dict]]]:
        """The totals as stored, by kind. ``extra`` goes on the client's own."""
        month = {
            **self.total.data(),
            "countries": [{"name": n, **t.data()} for n, t in sorted(self.countries.items())],
            "carriers": [{"name": n, **t.data()} for n, t in sorted(self.carriers.items())],
            **extra,
        }
        return {
            MONTH: [(self.month, month)],
            PERSON: [
                (f"{self.month}|{user}", {**tally.data(), **({"name": name, "upn": upn} if user != NOBODY else {})})
                for user, (tally, name, upn) in self.people.items()
            ],
            NUMBER: [(f"{self.month}|{number}", {"calls": n}) for number, n in self.numbers.items()],
        }


# -- Reading the totals ---------------------------------------------------------------------------------


def status(snap: TenantSnapshot) -> dict | None:
    """What the last collection read. None when never collected."""
    rows = snap.objects(COLLECTOR, STATUS)
    if rows is None:
        return None
    return rows[0] if rows and isinstance(rows[0], dict) else {}


def by_month(snap: TenantSnapshot, kind: str) -> dict[str, dict[str, dict]]:
    """{month: {the rest of the ID: total}}, oldest month first."""
    out: dict[str, dict[str, dict]] = {}
    for o in sorted(snap.objects(COLLECTOR, kind) or [], key=lambda o: o["_id"]):
        month, _, rest = o["_id"].partition("|")
        out.setdefault(month, {})[rest] = o
    return out


def add_cost(total: Counter, row: dict) -> Counter:
    """Add a stored total's cost, by currency, to ``total``."""
    cost = row.get("cost")
    for currency, amount in (cost if isinstance(cost, dict) else {}).items():
        total[currency] += _amount(amount)
    return total
