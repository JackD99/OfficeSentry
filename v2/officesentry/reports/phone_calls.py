"""Teams phone calls: what they cost, who made them, where they went and which numbers nobody rings.

Reads the totals ``collectors/phone_calls.py`` stores (through ``phone_calls``) with the client's numbers, so nothing
here calls Microsoft and no single call can be shown. The tables with a row per person or number are ``private``: the
page and its downloads have them, and anything Office Sentry emails, or keeps a copy of to email, doesn't, because
issued files outlive the months people's totals are kept for. Every table is a running total, so What changed skips it.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime

from .. import clouds
from .. import phone_calls as calls
from .. import phone_numbers as phones
from ..permission_batch import waiting_text
from ..snapshot import TenantSnapshot
from ..text import counted, day
from .data_reports import Chart, DataReport, Rows, Section, Tile
from .identity_reports import Money
from .registry import report
from .set_aside import NoLicence

MONTHS = "Month by month"
PEOPLE = "Who made the calls"
COUNTRIES = "Where calls went"
CARRIERS = "How calls were carried"
COSTS = ("Cost last month", "Cost this month", "Cost in all")  # each person's, when Microsoft bills any call
SILENT = "Numbers with no calls"
RUNG = "Unassigned numbers people still ring"
NOT_COLLECTED = 'Phone calls haven\'t been collected yet. Refresh "Teams phone calls" on the client page.'
NO_PHONE = NoLicence("This tenant doesn't have Teams Phone, so there are no phone calls to show.")
REFUSED = (
    "Microsoft refused to list this client's phone calls, although the permission is approved. See the Teams phone "
    "calls collection's log."
)
FAILED = "Phone calls couldn't be read; see the Teams phone calls collection's log."
ELSEWHERE = "Billed by your carrier"
NOBODY = "Auto attendants, call queues and others"


def _why_not(snap: TenantSnapshot, found: dict | None) -> str | None:
    if why := clouds.missing(clouds.of(snap.tenant), calls.COLLECTOR):
        return why
    if found is None:
        return NOT_COLLECTED
    state = found.get("state")
    if state == "read":
        return None
    if state == "waiting":
        return waiting_text(snap.tenant["name"], [calls.PERMISSION])
    return {"unlicensed": NO_PHONE, "refused": REFUSED}.get(state, FAILED)


def _name(month: str) -> str:
    return f"{date(int(month[:4]), int(month[5:7]), 1):%B %Y}"


def _money(cost: Counter, usual: str) -> object:
    """A cost as money, so it sorts and adds up in a spreadsheet; one in several currencies is written out."""
    charged = {c: v for c, v in cost.items() if v}
    if len(charged) > 1:
        return " + ".join(str(Money(v, c)) for c, v in sorted(charged.items()))
    currency, amount = next(iter(charged.items()), (usual, 0))
    return Money(amount, currency)


def _sum(rows, field: str) -> float:
    return sum(r.get(field) or 0 for r in rows)


def _cost(rows) -> Counter:
    total: Counter = Counter()
    for r in rows:
        calls.add_cost(total, r)
    return total


def _minutes(rows) -> int:
    return round(_sum(rows, "minutes"))


def _grouped(months: list[dict], field: str) -> dict[str, list[dict]]:
    """The totals under ``field`` ("countries") of several months, by name."""
    out: dict[str, list[dict]] = {}
    for month in months:
        for row in month.get(field) or []:
            out.setdefault(row.get("name") or calls.UNKNOWN, []).append(row)
    return out


def _direct_only(rows: list[dict]) -> bool:
    """Whether every call made in these months went over the client's own line, so Microsoft doesn't say where to."""
    by = {name: _sum(found, "made") for name, found in _grouped(rows, "carriers").items()}
    return bool(by.get(calls.DIRECT)) and sum(by.values()) == by[calls.DIRECT]


def _held(months: dict, people: dict, first: str) -> list[str]:
    """The latest months in a row, oldest first, whose totals per person are there: every call of a month is somebody's
    (or ``NOBODY``'s), so one with calls and no people isn't held any more."""
    out: list[str] = []
    for month in sorted(months, reverse=True):
        row = months[month]
        if month < first or ((row.get("made") or row.get("received")) and month not in people):
            break
        out.insert(0, month)
    return out


@report(
    "phone-calls",
    "Teams phone calls",
    "What calls to and from outside numbers cost each month, who made them and which numbers nobody rings.",
    ("phone_calls", "phone_numbers", "users"),
    group="tenant",
    order=59,
    capability="reports.calls",
    uses=("licences",),
    keywords="telephone voice pstn calling plan operator connect direct routing cost bill minutes international abroad "
    "country usage charge call records",
    compared=False,
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why := _why_not(snap, calls.status(snap)):
        out.unavailable = why
        return
    months = {month: rows[""] for month, rows in calls.by_month(snap, calls.MONTH).items() if "" in rows}
    people = calls.by_month(snap, calls.PERSON)
    used = calls.by_month(snap, calls.NUMBER)
    this = f"{now:%Y-%m}"
    # The months people's totals are held for, which every table but the month by month one covers.
    recent = _held(months, people, calls.first_month_kept(snap.conn, snap.tenant["id"], now))
    held = bool(recent)
    recent = recent or sorted(months)[-1:]
    covered = [months[m] for m in recent]
    since = day(f"{recent[0]}-01") if recent else ""
    rang = any(_sum(months.values(), field) for field in ("made", "received"))
    priced = _cost(months.values())  # empty when carriers bill every call: no cost is known then, which isn't zero
    usual = next((c for c, v in priced.items() if v), next(iter(priced), ""))
    direct = calls.DIRECT in _grouped(covered, "carriers")
    traced = not _direct_only(covered)
    cut = [m for m in months if months[m].get("cut")]

    def least(value, over) -> object:
        return f"At least {value}" if any(m in cut for m in over) else value

    charted = "Cost" if len(priced) == 1 else "Minutes"
    history = Section(
        MONTHS,
        ["Month", "Calls made", "Calls received", "Minutes", "Calls abroad", "Cost"],
        intro="Microsoft takes a day or two to list a call, so the last two days can be missing."
        + ("" if priced or not rang else " Your phone company bills these calls, so Microsoft has no cost for them."),
        empty="No calls yet.",
        compare=False,
        chart=Chart("Month", (charted,), title=f"{charted} by month", ranked=False, top=13),
    )
    named = {}
    for month in sorted(months, reverse=True):
        row = months[month]
        name = named[month] = (
            _name(month) + (" so far" if month == this else "") + (" (not all of it)" if month in cut else "")
        )
        history.add(
            [
                name,
                row.get("made") or 0,
                row.get("received") or 0,
                _minutes([row]),
                "Not known" if _direct_only([row]) else row.get("abroad") or 0,
                _money(_cost([row]), usual) if priced else ELSEWHERE if _sum([row], "made") else "",
            ]
        )
    out.sections = [history]

    if held:
        out.sections.append(_people(snap, {m: people.get(m, {}) for m in recent}, this, since, usual, traced))
    elif snap.as_of:
        out.notes.append("Who made the calls is only kept with the latest collection, so a past day can't show it.")

    countries = Section(
        COUNTRIES,
        ["Country", "Calls", "Minutes", *(["Cost"] if priced else [])],
        intro=f"Calls made since {since}. Microsoft doesn't say which country a Direct Routing call went to.",
        empty="No calls made in this time." if traced else "Microsoft doesn't say where Direct Routing calls went.",
        compare=False,
        chart=Chart("Country", ("Minutes",), title="Minutes by country"),
        absent=() if priced else ("Cost",),
    )
    for name, rows in sorted(_grouped(covered, "countries").items(), key=lambda kv: (-_minutes(kv[1]), kv[0])):
        cost = [_money(_cost(rows), usual)] if priced else []
        countries.add([name, _sum(rows, "made"), _minutes(rows), *cost])
    carriers = Section(
        CARRIERS,
        ["Carried by", "Calls made", "Calls received", "Minutes", "Cost"],
        intro=f"Calls since {since}. Microsoft only knows what it charges itself.",
        empty="No calls in this time.",
        compare=False,
    )
    for name, rows in sorted(_grouped(covered, "carriers").items(), key=lambda kv: -_minutes(kv[1])):
        cost = _money(_cost(rows), usual) if name == calls.CALLING_PLAN and priced else ELSEWHERE
        carriers.add([name, _sum(rows, "made"), _sum(rows, "received"), _minutes(rows), cost])
    out.sections += [countries, carriers]

    silent = rung = None
    # Only when every month was read whole and against the client's list of numbers can none mean none.
    if (
        held
        and snap.objects(phones.COLLECTOR, "phone_number") is not None
        and all(m.get("numbers") and not m.get("cut") for m in covered)
    ):
        silent, rung = _numbers(snap, [used.get(m, {}) for m in recent], since)
        out.sections += [silent, rung]

    def adds_up(column: str) -> Rows:
        """The months a figure is the sum of: those covered, less any where ``column`` has nothing or isn't known."""
        known = [m for m in recent if column == "Calls made" or not _direct_only([months[m]])]
        return Rows(
            MONTHS, {} if len(known) == len(named) else {"Month": [named[m] for m in known]}, some=(column,), by="month"
        )

    last = calls.month_back(this, 1)
    so_far = _money(_cost([months[this]]), usual) if this in months else None
    if last in months and priced:
        out.tiles.append(
            Tile(
                "Cost last month",
                least(_money(_cost([months[last]]), usual), [last]),
                _name(last) + (f"; {str(least(so_far, [this])).lower()} so far this month" if this in months else ""),
                rows=Rows(MONTHS),
            )
        )
    made, minutes = _sum(covered, "made"), _minutes(covered)
    out.tiles.append(
        Tile(
            "Calls made",
            least(f"{made:,}" if cut else made, recent),
            f"{counted(minutes, 'minute')} in and out since {since}" if since else "",
            rows=adds_up("Calls made"),
        )
    )
    abroad = _sum(covered, "abroad")
    if traced:
        note = f"Since {since}" if since else ""
        if direct:
            note += ", without Direct Routing calls"
        out.tiles.append(Tile("Calls abroad", least(abroad, recent), note, rows=adds_up("Calls abroad")))
    if silent is not None:
        out.tiles.append(
            Tile(
                SILENT,
                len(silent.rows),
                f"Assigned, with no call in or out since {since}",
                "warn" if silent.rows else "ok",
                Rows(SILENT),
            )
        )
    if cut:
        out.notice = "There were more calls than Office Sentry reads in a month, so totals marked that way are too low."
    out.footnote = (
        "From Microsoft's call logs, added up as they're read. Office Sentry never keeps a call, the outside number or "
        "when it was. Cost is what Microsoft charged, before tax: calls inside a Calling Plan's minutes cost nothing "
        "here, a connection charge isn't included, and carriers bill Operator Connect and Direct Routing calls "
        "themselves. Months are in UTC."
    )


def _people(snap: TenantSnapshot, people: dict, this: str, since: str, usual: str, traced: bool) -> Section:
    last = calls.month_back(this, 1)
    section = Section(
        PEOPLE,
        [
            "Person",
            "Name",
            "Calls made",
            "Calls received",
            "Minutes",
            *(["Calls abroad"] if traced else []),
            *(COSTS if usual else []),
        ],
        intro=f"Each person's calls with outside numbers since {since}, the "
        + ("most expensive first." if usual else "longest first."),
        empty="No calls in this time.",
        compare=False,
        private=True,
        optional=("Calls received",),
        absent=(*(() if traced else ("Calls abroad",)), *(() if usual else COSTS)),
    )
    accounts = {u["_id"].lower(): u for u in snap.objects("users", "user") or [] if isinstance(u.get("_id"), str)}
    theirs: dict[str, dict[str, dict]] = {}
    for month, rows in people.items():
        for user, row in rows.items():
            theirs.setdefault(user, {})[month] = row
    lines = []
    for user, by_month in theirs.items():
        rows = list(by_month.values())
        account, stored = accounts.get(user, {}), rows[-1]
        nobody = user == calls.NOBODY
        upn = "" if nobody else account.get("userPrincipalName") or stored.get("upn") or "Not known"
        name = NOBODY if nobody else account.get("displayName") or stored.get("name") or ""
        cost = _cost(rows)
        costs = ([by_month.get(last)], [by_month.get(this)], rows)
        lines.append(
            (
                (nobody, -sum(cost.values()), -_sum(rows, "minutes"), str(name)),
                [
                    upn,
                    name,
                    _sum(rows, "made"),
                    _sum(rows, "received"),
                    _minutes(rows),
                    *([_sum(rows, "abroad")] if traced else []),
                    *([_money(_cost(filter(None, held)), usual) for held in costs] if usual else []),
                ],
            )
        )
    for _, line in sorted(lines, key=lambda x: x[0]):
        section.add(line)
    return section


def _numbers(snap: TenantSnapshot, used: list[dict], since: str) -> tuple[Section, Section]:
    """The client's assigned numbers with no calls, and the unassigned ones with some."""
    silent = Section(
        SILENT,
        ["Number", "Used for", "Used by", "Provided by"],
        intro=f"Assigned, but nobody rang it or rang out on it since {since}. Someone may still need it: ask before "
        "you take it back.",
        empty="Every assigned number has had a call."
        if any(n.row.get("use") != phones.NOBODY for n in phones.numbers(snap))
        else "No numbers are assigned.",
        compare=False,
        private=True,
    )
    rung = Section(
        RUNG,
        ["Number", "Calls", "Provided by"],
        intro=f"Assigned to nobody, but with calls since {since}, so people outside still have it. Consider pointing "
        "it at an auto attendant.",
        empty="None.",
        compare=False,
        private=True,
    )
    full = phones.show_full(snap.conn, snap.tenant["id"])
    for n in phones.numbers(snap):
        count = sum(int(month.get(n.id, {}).get("calls") or 0) for month in used)
        number = phones.shown(n.number, full)
        if n.row.get("use") == phones.NOBODY:
            if count:
                rung.add([number, count, n.kind], "low")
        elif not count and n.use != phones.UNKNOWN and n.row.get("state") == "activated":
            silent.add([number, n.use, n.holder, n.kind], "low")
    return silent, rung
