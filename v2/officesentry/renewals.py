"""Renewals to prepare: every renewal in the next 90 days, how many licences to renew, and what that costs.

A renewal is everything one client has that renews on the same day. For each licence in it the page shows how many
there are, how many nobody uses, and a suggestion, which somebody can change and save with a reason
(``renewal_plans``, migration 0106).

**Where the numbers come from.** The unused ones are ``licences.licence_summary``'s, as on *Licence waste*; people who
could move and people given a licence lately are rows of *Licence right-sizing* and *Licence changes*, built by those
reports. Nothing here counts them again in a way of its own.

**The suggestion** is the licences in use: the ones assigned, less those on blocked accounts and on accounts nobody has
signed in to for 90 days, less what the client's other subscriptions for the same licence cover. A client's renewals
are worked out in date order, so spare licences come off the first one only. It never counts on anyone moving to a
cheaper licence unless somebody asks to see the numbers with those moves.

**What isn't known** is said, never guessed: a licence whose use can't be counted has no suggestion, one with no price
is left out of the cost by name, and a date Microsoft doesn't give, or gives in the past, is a renewal with no date.

**What reaches a client** is ``ClientCopy``: licences, numbers and reasons, with no field a price could be put in. What
the MSP charges or pays, the suggestion and who saved it stay on pages for staff (``web/renewals.py``).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta

from . import licences
from .db import utcnow
from .devices import parse_ts
from .licences import PriceBook, sku_name
from .reports import data_reports, precomputed, usage_reports
from .reports.data_reports import Section
from .reports.leavers import partly_read
from .reports.licence_changes import ASSIGNED, CHANGES
from .snapshot import TenantSnapshot
from .text import day, listed, one_line, plural, verb

KIND = "renewals"  # the summary_cache kind
HORIZON = 90  # days ahead, as Coming up
LATELY = 90  # days back that a licence given or taken away is worth knowing about
OLD_DAYS = 7  # numbers read longer ago than this are said to be old
REASON_MAX = 300
QUANTITY_MAX = 1_000_000
NO_DATE = "unknown"  # in an address, for the renewal whose date isn't known
ADD = "add:"  # starts the key of a licence to add, before its part number
LAPSED = {"Warning": "Grace period", "Suspended": "Suspended", "LockedOut": "Locked out"}
WORKING = ("Enabled", "Warning")  # states whose licences people can use, and which are paid for
SAVED, SUGGESTED, MOVES = "saved", "suggested", "moves"  # which numbers the page starts from

NOT_READ = "Licences haven't been read yet."
NO_DATES = "Renewal dates come with the next collection of Tenant profile and licences."
REFUSED = "Microsoft didn't return this client's subscriptions when they were last read, so its renewals aren't known."
# What reads as money in a reason, which the client reads: £1,200, 12.50, 5 euros, 1200 a year, 15 per licence.
MONEY = re.compile(
    r"[£$€¥]\s*\d[\d.,]*|\d[\d.,]*\s*[£$€¥]"
    r"|\b(?:GBP|USD|EUR|AUD|NZD|CAD)\s*\d[\d.,]*|\d[\d.,]*\s*(?:GBP|USD|EUR|AUD|NZD|CAD)\b"
    r"|\b\d[\d.,]*\s*(?:pounds?|quid|euros?|dollars?|pence|cents?|p|k)\b"
    r"|\b\d[\d.,]*\s*(?:each\b(?!\s+(?:day|week|month|year))|p/?[amu]\b|pcm\b"
    r"|(?:an?\s|per\s|every\s|each\s|/)\s*(?:month|year|yr|annum|quarter|seat|licen[cs]e|user|head)\b)"
    r"|(?<![\d.,])\d[\d,]*[.,]\d\d\b(?![.,]?\d)"
    r"|\b(?:margin|mark-?up)\b",
    re.I,
)
A_COUNT = 100  # a whole number below this is more likely people than money, even when it's also a price


# -- What was decided -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    """The number somebody saved for one subscription, or for a licence to add."""

    subscription: str
    part: str
    was: int | None
    suggested: int | None
    quantity: int
    reason: str
    by: str = ""
    at: str = ""

    @property
    def key(self) -> str:
        return self.subscription or ADD + self.part


Plans = dict[str, list[Plan]]  # by date, "" for no date


def plans(conn, tenant_ids: Iterable[int]) -> dict[int, Plans]:
    """Every saved number of these clients."""
    ids = list(tenant_ids)
    out: dict[int, Plans] = {t: {} for t in ids}
    for start in range(0, len(ids), 500):
        some = ids[start : start + 500]
        rows = conn.execute(
            f"SELECT * FROM renewal_plans WHERE tenant_id IN ({','.join('?' * len(some))}) ORDER BY id", some
        )
        for r in rows:
            found = Plan(
                r["subscription"],
                r["part"],
                r["was"],
                r["suggested"],
                r["quantity"],
                r["reason"],
                r["set_by"],
                r["set_at"],
            )
            out[r["tenant_id"]].setdefault(r["due"], []).append(found)
    return out


def save(conn, tenant_id: int, due: str, chosen: list[Plan], user: str) -> None:
    """Keep the numbers for one renewal in place of any saved before, in the caller's transaction."""
    clear(conn, tenant_id, due)
    conn.executemany(
        "INSERT INTO renewal_plans (tenant_id, due, subscription, part, was, suggested, quantity, reason, set_by,"
        " set_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (tenant_id, due, p.subscription, p.part, p.was, p.suggested, p.quantity, p.reason, user, utcnow())
            for p in chosen
        ],
    )


def clear(conn, tenant_id: int, due: str) -> bool:
    """Forget the numbers saved for one renewal. Whether there were any."""
    done = conn.execute("DELETE FROM renewal_plans WHERE tenant_id = ? AND due = ?", (tenant_id, due))
    return done.rowcount > 0


def parse_quantity(raw: str) -> int | None:
    text = raw.strip().replace(",", "")
    if not re.fullmatch(r"[0-9]{1,7}", text):
        return None
    return int(text) if int(text) <= QUANTITY_MAX else None


# -- What Microsoft says --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Sku:
    """How one licence is used across the whole client."""

    part: str
    paid: int  # licences paid for that work, a trial's left out
    assigned: int | None
    disabled: int = 0  # assigned to blocked accounts
    inactive: int = 0  # and to accounts nobody has signed in to for 90 days
    trial: int = 0
    per_user: bool = True

    @property
    def unassigned(self) -> int:
        return max(self.paid - (self.assigned or 0), 0)

    @property
    def unused(self) -> int | None:
        """As *Licence waste* counts them."""
        if self.assigned is None or not self.per_user:
            return None
        return min(self.unassigned + self.disabled + self.inactive, self.paid)

    @property
    def need(self) -> int | None:
        """The licences in use. While some are a trial's nobody can say who'd be left without one when it ends, so it
        never asks for more than are paid for."""
        if self.assigned is None or not self.per_user:
            return None
        used = max(self.assigned - self.disabled - self.inactive, 0)
        return min(used, self.paid) if self.trial else used


def _whole(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def facts(
    conn, tenant, now: datetime | None = None, snap: TenantSnapshot | None = None, horizon: int = HORIZON
) -> dict:
    """What a client's renewals are worked out from, as ``summary_cache`` keeps it: no names, no prices and nothing
    anybody decided. ``horizon`` is how many days ahead to look, further for a year's plan (``year_plan.py``)."""
    now, snap = now or datetime.now(UTC), snap or TenantSnapshot(conn, tenant)
    skus = snap.objects("tenant_profile", "subscribed_sku")
    status = (snap.objects("tenant_profile", "subscription_status") or [None])[0]
    if skus is None:
        return {"problem": NOT_READ}
    if status is None:
        return {"problem": NO_DATES}
    if not status.get("available"):
        return {"problem": REFUSED}
    skus = {s["skuId"]: s for s in skus if isinstance(s.get("skuId"), str)}
    subs = snap.objects("tenant_profile", "company_subscription") or []
    due = [found for s in subs if (found := _subscription(s, skus, now.date(), horizon))]
    out = {"read": snap.last_read("tenant_profile"), "subs": due, "skus": {}, "notes": []}
    if not due:
        return out
    users = snap.objects("users", "user")
    summary = licences.licence_summary(
        list(skus.values()),
        users,
        {},
        snap.read_at("users", now),
        subs,
        licences.shared_needing_licence(snap),
    )
    lines = {line.sku_id: line for line in summary.lines}
    for sid, s in skus.items():
        if licences.is_free(s):
            continue
        line = lines.get(sid)
        out["skus"][sid] = {
            "part": s.get("skuPartNumber") or "",
            "paid": licences.paid_units(s, subs),
            "assigned": _whole(s.get("consumedUnits")),
            "disabled": line.on_disabled_users if line else 0,
            "inactive": line.on_stale_users if line else 0,
            "trial": line.trial if line else 0,
            "per_user": s.get("appliesTo") != "Company",
        }
    out["notes"] = _notes(snap, users, summary.stale_available, now)
    return out


def _subscription(s: dict, skus: dict[str, dict], today: date, horizon: int = HORIZON) -> dict | None:
    """A paid subscription that renews within the horizon, has lapsed, or has no date to go by; None for the rest."""
    status, sku = s.get("status"), skus.get(s.get("skuId")) or {}
    part = s.get("skuPartNumber") or sku.get("skuPartNumber") or ""
    if status not in ("Enabled", *LAPSED) or s.get("isTrial") is True:
        return None
    if part in licences.FREE_SKUS or (sku and licences.is_free(sku)):
        return None
    when = parse_ts(s.get("nextLifecycleDateTime"))
    due, passed = when.date() if when else None, None
    if status == "Enabled" and due:
        if due < today:  # Microsoft hasn't moved it on, so when it renews next isn't known
            due, passed = None, due
        elif (due - today).days > horizon:
            return None
    return {
        "id": str(s.get("_id") or s.get("commerceSubscriptionId") or f"{part} subscription"),
        "sku": s.get("skuId") if isinstance(s.get("skuId"), str) else "",
        "part": part,
        "status": status,
        "was": _whole(s.get("totalLicenses")),
        "due": due.isoformat() if due else "",
        "passed": passed.isoformat() if passed else "",
    }


def _notes(snap: TenantSnapshot, users, dated: bool, now: datetime) -> list[str]:
    """What the numbers don't take in, and why."""
    out = []
    if users is None:
        out.append(
            "Accounts haven't been read yet, so licences on blocked or unused accounts aren't taken off the suggestion."
        )
    elif not dated:
        out.append(
            "Sign-in dates need Entra ID P1, so licences on accounts nobody uses aren't taken off the suggestion. "
            "Those on blocked accounts are."
        )
    if some := partly_read(snap, ("tenant_profile", "users", "mailboxes", "mailbox_usage")):
        out.append(some)
    for collector, what in (("tenant_profile", "Licences"), ("users", "Accounts")):
        read = parse_ts(snap.last_read(collector))
        if read and now - read > timedelta(days=OLD_DAYS):
            out.append(f"{what} were last read on {day(read.isoformat())}. Refresh them before you agree a number.")
    return out


# -- One renewal ----------------------------------------------------------------------------------------


@dataclass
class Line:
    """One subscription in a renewal, or a licence to add beside them."""

    subscription: str
    part: str
    status: str = "Enabled"
    was: int | None = None
    passed: str = ""  # the date Microsoft gives, when it has gone by
    sku: Sku | None = None
    suggested: int | None = None
    why: str = ""  # the suggestion in words a client can read
    saved: Plan | None = None
    price: licences.Price | None = None

    @property
    def key(self) -> str:
        return self.subscription or ADD + self.part

    @property
    def name(self) -> str:
        return sku_name(self.part)

    @property
    def lapsed(self) -> str:
        return LAPSED.get(self.status, "")

    @property
    def added(self) -> bool:
        return not self.subscription

    @property
    def quantity(self) -> int | None:
        return self.saved.quantity if self.saved else self.suggested

    @property
    def reason(self) -> str:
        return self.saved.reason if self.saved else self.why

    @property
    def cost_now(self) -> float | None:
        """A month, for what's paid for now: a suspended subscription isn't."""
        if self.price is None or self.was is None:
            return None
        return round(self.was * self.price.monthly, 2) if self.status in WORKING else 0.0

    @property
    def cost_then(self) -> float | None:
        if self.price is None or self.quantity is None:
            return None
        return round(self.quantity * self.price.monthly, 2)


@dataclass
class Cost:
    """What a renewal costs a month, now and as planned, over the lines where both are known."""

    now: float | None
    then: float | None
    unpriced: list[str]  # licences with no price
    uncounted: list[str]  # and those with no number to renew

    @property
    def saving(self) -> float | None:
        return None if self.now is None else round(self.now - self.then, 2)

    @property
    def whole(self) -> bool:
        return not self.unpriced and not self.uncounted


@dataclass
class Renewal:
    due: date | None
    lines: list[Line] = field(default_factory=list)
    today: date = date.min

    @property
    def key(self) -> str:
        return self.due.isoformat() if self.due else NO_DATE

    @property
    def stored(self) -> str:
        return self.due.isoformat() if self.due else ""

    @property
    def days(self) -> int | None:
        return (self.due - self.today).days if self.due else None

    @property
    def when(self) -> str:
        """'in 12 days', 'today', 'tomorrow' or '3 days ago'; '' without a date."""
        if self.days is None:
            return ""
        if self.days < 0:
            return f"{plural(-self.days, 'day')} ago"
        return {0: "today", 1: "tomorrow"}.get(self.days, f"in {plural(self.days, 'day')}")

    @property
    def lapsed(self) -> bool:
        return any(line.lapsed for line in self.lines)

    @property
    def saved(self) -> Plan | None:
        """Any number saved for it, which says who saved them and when."""
        return next((line.saved for line in self.lines if line.saved), None)

    @property
    def prepared(self) -> bool:
        return bool(self.lines) and all(line.saved for line in self.lines)

    @property
    def was(self) -> int | None:
        return _total(line.was for line in self.lines)

    @property
    def quantity(self) -> int | None:
        return _total(line.quantity for line in self.lines)

    @property
    def cost(self) -> Cost:
        known = [x for x in self.lines if x.cost_now is not None and x.cost_then is not None]
        return Cost(
            round(sum(x.cost_now for x in known), 2) if known else None,
            round(sum(x.cost_then for x in known), 2) if known else None,
            _names(x for x in self.lines if x.price is None),
            _names(x for x in self.lines if x.price is not None and x not in known),
        )


def _total(numbers) -> int | None:
    numbers = list(numbers)
    return None if any(n is None for n in numbers) else sum(numbers)


def _names(lines) -> list[str]:
    return list(dict.fromkeys(line.name for line in lines))


@dataclass(frozen=True)
class Move:
    """Somebody who could move to a cheaper licence, or do without theirs (``target`` "")."""

    who: str
    current: str
    target: str


def work_out(
    found: dict,
    saved: Plans,
    book: PriceBook,
    today: date,
    *,
    numbers: tuple[str, str] | None = None,
    moves: Iterable[Move] = (),
) -> list[Renewal]:
    """A client's renewals from its ``facts``, soonest first and the one with no date last. Any further ahead than
    ``HORIZON`` come after that, so looking further never changes the numbers of those within it.

    ``numbers`` is (a renewal's key, which numbers it starts from): ``SUGGESTED`` leaves out what was saved for it, and
    ``MOVES`` takes ``moves`` into account as well. Every other renewal has its saved numbers where there are any."""
    skus = {sid: Sku(**s) for sid, s in found.get("skus", {}).items()}
    left = {sid: s.paid for sid, s in skus.items()}  # each licence's total as the renewals change it, in date order
    by_part = {s.part: sid for sid, s in skus.items()}
    by_due: dict[str, list[dict]] = {}
    for s in found.get("subs", []):
        by_due.setdefault(s["due"], []).append(s)
    near = (today + timedelta(days=HORIZON)).isoformat()
    out = []
    for due in sorted(by_due, key=lambda d: (d > near, not d, d)):
        r = Renewal(date.fromisoformat(due) if due else None, today=today)
        start = numbers[1] if numbers and numbers[0] == r.key else SAVED
        mine = {p.key: p for p in saved.get(due, [])} if start == SAVED else {}
        going, coming = Counter(), Counter()
        if start == MOVES:
            going.update(m.current for m in moves)
            coming.update(m.target for m in moves if m.target)
        groups: dict[str, list[dict]] = {}
        for s in sorted(by_due[due], key=lambda s: (sku_name(s["part"]).lower(), -(s["was"] or 0), s["id"])):
            groups.setdefault(s["sku"] or s["part"], []).append(s)
        for sid, subs in groups.items():
            here = sum(s["was"] or 0 for s in subs if s["status"] in WORKING)
            elsewhere = max(left.get(sid, 0) - here, 0)
            part = subs[0]["part"]
            lines = [Line(s["id"], s["part"], s["status"], s["was"], s["passed"], skus.get(sid)) for s in subs]
            _suggest(lines, elsewhere, going[part], coming[part])
            for line in lines:
                line.saved, line.price = mine.get(line.key), book.get(line.part)
            r.lines += lines
            left[sid] = elsewhere + sum(
                (x.quantity if x.quantity is not None else x.was if x.status in WORKING else 0) or 0 for x in lines
            )
        here_now = {x.part for x in r.lines}
        adding = [p for p in mine.values() if not p.subscription]
        if start == MOVES:
            for part, n in sorted(coming.items(), key=lambda x: sku_name(x[0]).lower()):
                if part not in here_now and (new := _to_add(part, n, skus.get(by_part.get(part)), left, by_part)):
                    adding.append(new)
        for p in adding:
            line = Line("", p.part, was=0, sku=skus.get(by_part.get(p.part)), suggested=p.suggested, why=p.reason)
            line.saved, line.price = p if start == SAVED else None, book.get(p.part)
            r.lines.append(line)
            if p.part in by_part:
                left[by_part[p.part]] += p.quantity
        out.append(r)
    return out


def _to_add(part: str, people: int, sku: Sku | None, left: dict, by_part: dict) -> Plan | None:
    """The licences to buy for people moving to one that isn't in this renewal, after any the client has spare."""
    spare = max(left[by_part[part]] - (sku.assigned or 0), 0) if sku else 0
    if people <= spare:
        return None
    why = f"{plural(people, 'person', 'people')} would move to it from another licence"
    why += f", and {spare:,} {verb(spare, 'is', 'are')} already spare." if spare else "."
    return Plan("", part, 0, people - spare, people - spare, why)


def _suggest(lines: list[Line], elsewhere: int, going: int, coming: int) -> None:
    """Fill in ``suggested`` and ``why`` for one licence's subscriptions in a renewal."""
    sku = lines[0].sku
    if any(line.was is None for line in lines):
        for line in lines:
            line.why = "Microsoft doesn't say how many licences this subscription has."
        return
    if sku is not None and not sku.per_user:
        for line in lines:
            line.suggested = line.was
            line.why = "It covers the whole organisation, so there's nobody to count."
        return
    if sku is None or sku.need is None:
        for line in lines:
            line.why = "Microsoft doesn't say how many of these are assigned."
        return
    wanted = max(sku.need - going + coming, 0)
    remaining = max(wanted - elsewhere, 0)
    why = _why(sku, elsewhere, going, coming)
    for line in lines:
        line.suggested = min(line.was, remaining)
        remaining -= line.suggested
        line.why = why
    lines[0].suggested += remaining  # more in use than there are


def _why(sku: Sku, elsewhere: int, going: int, coming: int) -> str:
    """How the suggestion was reached. A client reads it too, so it has no names and no prices."""
    if sku.assigned > sku.paid:
        first = f"{sku.assigned:,} {verb(sku.assigned, 'is', 'are')} assigned"
        first += f" but only {sku.paid:,} can be used" if sku.paid else ""
    elif sku.assigned == sku.paid:
        first = f"All {sku.paid:,} are assigned" if sku.paid != 1 else "The only one is assigned"
    else:
        first = f"{sku.assigned:,} of {sku.paid:,} {verb(sku.assigned, 'is', 'are')} assigned"
    idle = []
    if sku.disabled:
        idle.append(
            f"{sku.disabled:,} {verb(sku.disabled, 'is on an account', 'are on accounts')} blocked from sign-in"
        )
    if sku.inactive:
        idle.append(
            f"{sku.inactive:,} {verb(sku.inactive, 'is on an account', 'are on accounts')} nobody has signed in to for "
            f"{licences.STALE_DAYS} days"
        )
    out = [first + (f", but {' and '.join(idle)}" if idle else "") + "."]
    if sku.trial:
        out.append(f"{plural(sku.trial, 'trial licence')} {verb(sku.trial, 'is', 'are')} not counted.")
    if elsewhere:
        out.append(f"Another subscription covers {elsewhere:,}.")
    if going:
        out.append(f"{plural(going, 'person', 'people')} can do with a different licence.")
    if coming:
        out.append(f"{plural(coming, 'person', 'people')} would move to this one.")
    return " ".join(out)


# -- Every client ---------------------------------------------------------------------------------------


@dataclass
class Overview:
    renewals: list[tuple[dict, Renewal]]  # soonest first, lapsed ones before the rest
    unknown: list[tuple[dict, str]]  # clients whose renewals aren't known, and why
    late: list[dict]  # and those still being worked out


def read(
    conn, tenants, allowance: precomputed.Allowance | None = None, now: datetime | None = None, rebuild: bool = False
) -> dict[int, dict | None]:
    """Each client's ``facts``, from its stored row while nothing it's built from has moved. None: no time left."""
    stored = precomputed.stored_rows(conn, KIND, tenants, now, rebuild)
    out: dict[int, dict | None] = {}
    for t in tenants:
        fingerprint = stored.fingerprint(t) if stored else ""
        data = stored.get(t, fingerprint) if stored else None
        if data is None:
            data = allowance.build(t, lambda t=t: facts(conn, t, now)) if allowance else facts(conn, t, now)
            if data is not None and stored:
                stored.save(t, fingerprint, data)
        out[t["id"]] = data
    return out


def overview(
    conn, tenants, allowance: precomputed.Allowance | None = None, now: datetime | None = None, rebuild: bool = False
) -> Overview:
    today = (now or datetime.now(UTC)).date()
    known = read(conn, tenants, allowance, now, rebuild)
    saved = plans(conn, known)
    out = Overview([], [], [])
    for t in tenants:
        found = known[t["id"]]
        if found is None:
            out.late.append(t)
        elif problem := found.get("problem"):
            out.unknown.append((t, problem))
        else:
            for r in work_out(found, saved[t["id"]], licences.price_book(conn, t), today):
                out.renewals.append((t, r))
    out.renewals.sort(key=lambda x: (not x[1].lapsed, x[1].due or date.max, x[0]["name"].casefold()))
    return out


# -- Who it's about -------------------------------------------------------------------------------------

COULD_MOVE = "Could move to a cheaper licence"
MAY_NOT_NEED = "Accounts that may not need theirs"
RECENT = "Given or taken away lately"


@dataclass
class People:
    """The rows of the licence reports about a renewal's licences."""

    sections: list[Section] = field(default_factory=list)
    moves: list[Move] = field(default_factory=list)
    hidden: bool = False  # Microsoft hides names, so moves can't be told from accounts already taken off
    not_checked: list[str] = field(default_factory=list)
    given: int = 0
    taken: int = 0

    def usable(self, renewals: list[Renewal], this: Renewal) -> list[Move]:
        """The moves whose numbers can go into this renewal: to a licence that can be named, from one in it that isn't
        in an earlier one, where the spare licence would come off first."""
        if self.hidden:
            return []
        before = {x.part for r in renewals[: renewals.index(this)] for x in r.lines}
        counted = {x.part for x in this.lines if x.suggested is not None and x.sku and x.sku.per_user}
        return [m for m in self.moves if m.current in counted - before]


def people(conn, tenant, renewal: Renewal, now: datetime, snap: TenantSnapshot) -> People:
    """Who could move, whose licence is going spare, and who was given or lost one lately, for its licences."""
    out = People()
    names, parts = {x.name for x in renewal.lines}, {x.part for x in renewal.lines}

    def report(key: str):
        built = data_reports.build(conn, tenant, key, now=now, snap=snap)
        if built.unavailable:
            out.not_checked.append(f"{built.title}: {built.unavailable}")
        return built

    sizes = report("licence-rightsizing")
    if not sizes.unavailable:
        taken = sizes.facts.get("moves", [])
        about = [current in parts for _, current, _ in taken]
        out.hidden = bool(sizes.facts.get("hidden"))
        out.moves = [Move(who, now_on, to) for who, now_on, to in taken if now_on in parts and to is not None]
        intro = "People whose use of Microsoft 365 fits a cheaper licence, from Licence right-sizing."
        out.sections.append(_only(_table(sizes, usage_reports.MOVES), COULD_MOVE, intro, lambda i, row: about[i]))

    waste = report("licences")
    if not waste.unavailable:
        source = _table(waste, "Accounts to review")
        held = source.columns.index("Licences")
        intro = "Blocked accounts, and ones nobody has signed in to for 90 days, from Licence waste."
        out.sections.append(_only(source, MAY_NOT_NEED, intro, lambda i, row: bool(names & _items(row[held]))))

    moved = report("licence-changes")
    if not moved.unavailable:
        source = _table(moved, CHANGES)
        what, seen, change = (source.columns.index(c) for c in ("Licence", "Seen", "Change"))
        since = (now - timedelta(days=LATELY)).strftime("%Y-%m-%d")
        intro = f"Licences given to or taken from people in the last {LATELY} days, from Licence changes."
        section = _only(source, RECENT, intro, lambda i, row: row[what] in names and str(row[seen]) >= since)
        out.given = sum(row[change] == ASSIGNED for row in section.rows)
        out.taken = len(section.rows) - out.given
        out.sections.append(section)
    return out


def _table(report, title: str) -> Section:
    return next(s for s in report.sections if s.title == title)


def _items(cell) -> set[str]:
    return set(getattr(cell, "parts", None) or [str(cell)])


def _only(source: Section, title: str, intro: str, keep) -> Section:
    """The rows of a report's table that ``keep`` says are about this renewal, as a table of its own."""
    kept = [i for i, row in enumerate(source.rows) if keep(i, row)]
    return replace(
        source,
        title=title,
        intro=intro,
        # With no rows at all the report's own words stand: they say when it couldn't be checked.
        empty="Nobody, for these licences." if source.rows else source.empty,
        rows=[source.rows[i] for i in kept],
        flags=[source.flags[i] for i in kept],
        people=[source.people[i] for i in kept] if len(source.people) == len(source.rows) else [],
        keys=[],
        chart=None,
    )


# -- What the client gets -------------------------------------------------------------------------------


@dataclass(frozen=True)
class ClientLine:
    name: str
    was: int | None
    quantity: int
    reason: str

    @property
    def change(self) -> str:
        if self.was is None:
            return ""
        n = self.quantity - self.was
        return "No change" if not n else f"{abs(n):,} {'more' if n > 0 else 'fewer'}"


@dataclass(frozen=True)
class ClientCopy:
    """One renewal for the client to approve: only what's named here can be on it, and nothing here is money."""

    client: str
    due: date | None
    lapsed: bool
    lines: tuple[ClientLine, ...]
    saved_at: str


def client_copy(tenant, renewal: Renewal) -> ClientCopy | None:
    """The saved numbers for the client, or None until every line has one."""
    if not renewal.prepared:
        return None
    lines = tuple(ClientLine(x.name, x.saved.was, x.saved.quantity, x.saved.reason) for x in renewal.lines)
    return ClientCopy(tenant["name"], renewal.due, renewal.lapsed, lines, renewal.saved.at)


def _amount(line: Line, quantity: int, reason: str) -> str:
    """The first thing in a reason that reads as money, or is what the licence costs without saying so. "" for none."""
    if reason == line.why:  # the suggestion's own words, which only count licences
        return ""
    if found := MONEY.search(reason):
        return found[0].strip()
    if line.price is None:
        return ""
    was = line.was or 0
    prices = (line.price.monthly, line.price.base)  # with the margin and before it
    totals = [each * n for each in prices for n in (1, quantity, was, abs(quantity - was))]
    costs = {round(total * months) for total in totals for months in (1, 12)} - {quantity, line.was}
    numbers = re.findall(r"\d+(?:,\d{3})*", reason)
    return next((n for n in numbers if (cost := int(n.replace(",", ""))) >= A_COUNT and cost in costs), "")


def check(line: Line, raw_quantity: str, raw_reason: str) -> tuple[Plan | None, str]:
    """A line as somebody typed it: what to save, or what's wrong with it."""
    quantity, reason = parse_quantity(raw_quantity), one_line(raw_reason)[:REASON_MAX]
    if quantity is None:
        return None, f"{line.name}: type how many to renew, as a whole number. 0 lets it end."
    if amount := _amount(line, quantity, reason):
        return None, (
            f"{line.name}: the client reads the reason, so leave prices out of it. “{amount}” looks like one."
        )
    if quantity != line.suggested and reason in ("", line.why):
        return None, f"{line.name}: say why it's {quantity:,} and not the number suggested."
    return Plan(line.subscription, line.part, line.was, line.suggested, quantity, reason or line.why), ""


def lead(renewal: Renewal) -> str:
    """The answer in a sentence: how many to renew, by when."""
    if unknown := _names(x for x in renewal.lines if x.quantity is None):
        return f"How many to renew isn't known for {listed(unknown)}."
    was, n = renewal.was, renewal.quantity
    word = "Renew" if renewal.prepared else "We suggest renewing"
    if was == n:
        return f"{word} all {plural(n, 'licence')}." if n != 1 else f"{word} the one licence."
    return f"{word} {n:,} {'licence' if n == 1 else 'licences'} in place of {was:,}."
