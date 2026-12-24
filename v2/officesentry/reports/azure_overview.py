"""Azure on a page: what a client has there, what it has spent against its budgets, what it could stop paying for, and
what Microsoft is retiring under it.

Reads ``collectors/azure_estate.py``, only for clients Azure is switched on for. Money is only ever a budget's own
figure or Azure Advisor's own estimate: nothing here works a price out. Advisor says its suggestions overlap (buying a
reservation and shrinking the same server both count the same money), so savings are never added up across kinds."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from .. import azure
from .. import azure_facts as facts
from ..devices import parse_day
from ..snapshot import TenantSnapshot
from ..text import counted, day, verb
from .azure_common import ESTATE, NOT_KNOWN, Estate, kind_name, listed, number, ready, text
from .branding import money
from .data_reports import Chart, DataReport, Many, Rows, Section, Tile, metric_trend
from .identity_reports import Money
from .registry import report

TITLE = "Azure on a page"
SUMMARY = "In short"
SUBSCRIPTIONS = "Subscriptions"
BUDGETS = "Budgets"
SAVINGS = "Ways to spend less"
RETIRING = "What Microsoft is retiring"
EVERYTHING = "Every resource"

OVER, HEADING_OVER, NEARLY, WITHIN = "Over", "On course to go over", "Nearly used", "Within"
TOO_NEW = "Not worked out yet"  # Azure hasn't said what has been spent against it
NEARLY_USED = 0.8
STOP, AHEAD = "Stop or shrink it", "Pay ahead"
SOON_DAYS, URGENT_DAYS = 180, 60
NEW_DAYS = 30

# How a subscription is bought, from the name of its plan at Microsoft ("PayAsYouGo_2014-09-01").
OFFERS = (
    ("csp", "Through a partner"),
    ("payasyougo", "Pay as you go"),
    ("enterpriseagreement", "Enterprise Agreement"),
    ("msdn", "Visual Studio"),
    ("freetrial", "Free trial"),
    ("sponsored", "Sponsorship"),
    ("azurepass", "Azure Pass"),
    ("azureforstudents", "Student"),
    ("mcaplan", "Microsoft Customer Agreement"),
)


def _offer(value) -> str:
    found = text(value).lower().replace("_", "")
    return next((name for start, name in OFFERS if found.startswith(start)), text(value).split("_")[0])


@report(
    "azure-overview",
    TITLE,
    "What the client has in Azure: each subscription, spending against its budgets, ways to spend less, and services "
    "Microsoft is retiring.",
    (ESTATE,),
    group="tenant",
    order=60,
    keywords="azure subscription subscriptions cloud cost costs spend spending budget budgets savings advisor "
    "reservation resources resource groups virtual machines retirement retiring",
    uses=("quarterly",),
    shown=azure.shown,
    comes_from="Azure",
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    estate = ready(snap, out, ESTATE, TITLE)
    if estate is None:
        return
    budgets = _budgets(estate)
    covering = _covering(estate)
    spent = {sid: b for sid, b in covering.items() if _monthly(b) and not _waiting(b)}
    savings = _savings(estate)
    retiring = _retiring(estate, now)
    there = _everything(estate)
    subs = _subscriptions(estate, covering, spent)
    _tiles(snap, now, out, estate, covering, spent, savings, retiring, there)
    out.sections = [
        _summary(estate, covering, spent, savings, retiring, there, now),
        subs,
        budgets,
        savings,
        retiring,
        there,
    ]
    out.notes += estate.unread(facts.RESOURCES, facts.BUDGETS, facts.ADVICE)
    if hidden := sorted(estate.sub(sid) for sid in estate.subs if _bought_through_partner(estate, sid)):
        out.notes.append(
            f"{listed(hidden)} {verb(len(hidden), 'is', 'are')} bought through a partner. Azure shows spending there "
            "only if the partner allows it, and at Microsoft's list price, not what's on the bill."
        )
    out.footnote = (
        "Read once a night from Azure. Spending is what the client's own budgets say, which can run a day behind the "
        "bill; Office Sentry can't see it where no budget is set. Savings are Azure Advisor's own estimates and "
        "overlap, so don't add them up. Azure Advisor doesn't list every service being retired."
    )


def _bought_through_partner(estate: Estate, sid: str) -> bool:
    return text(estate.subs[sid].get("offer")).lower().startswith("csp")


# -- Money ------------------------------------------------------------------------------------------


def _monthly(b: dict) -> bool:
    return text(b.get("every")).lower() == "monthly"


def _waiting(b: dict) -> bool:
    """Whether Azure hasn't worked the budget's spending out. A new one comes with none, or with 0 and no currency:
    neither says that nothing has been spent."""
    spent = number(b.get("spent"))
    return spent is None or not (spent or text(b.get("currency")))


def _covering(estate: Estate) -> dict[str, dict]:
    """The budget that covers all of each subscription. One by the month comes first, since it says what this month has
    cost; then one whose spending is known; then the smallest, which is the one it runs into first."""
    out: dict[str, dict] = {}
    for b in sorted(
        estate.objects("azure_budget"),
        key=lambda b: (not _monthly(b), _waiting(b), number(b.get("amount")) or 0),
    ):
        if not b.get("filtered") and not b.get("group"):
            out.setdefault(text(b.get("subscription")), b)
    return out


def _state(b: dict) -> str:
    amount, spent, forecast = (number(b.get(k)) for k in ("amount", "spent", "forecast"))
    if _waiting(b):
        return TOO_NEW
    if not amount:
        return NOT_KNOWN
    if spent > amount:
        return OVER
    if forecast is not None and forecast > amount:
        return HEADING_OVER
    return NEARLY if spent >= amount * NEARLY_USED else WITHIN


def _money(value, currency) -> object:
    found = number(value)
    return Money(found, text(currency) or "USD") if found is not None and text(currency) else NOT_KNOWN


def _amount(b: dict) -> object:
    """What the budget is for. Azure only gives the currency with the spending, so a new budget is a bare number."""
    amount = number(b.get("amount"))
    if amount is None or text(b.get("currency")):
        return _money(amount, b.get("currency"))
    return f"{amount:,.2f} (currency not known yet)"


def _used(b: dict) -> object:
    amount, spent = number(b.get("amount")), number(b.get("spent"))
    return f"{round(100 * spent / amount)}%" if amount and not _waiting(b) else NOT_KNOWN


FLAGS = {OVER: "high", HEADING_OVER: "medium", NEARLY: "low"}
PERIODS = {
    "monthly": "Month",
    "quarterly": "Quarter",
    "annually": "Year",
    "billingmonth": "Billing month",
    "billingquarter": "Billing quarter",
    "billingannual": "Billing year",
}


def _every(b: dict) -> str:
    return PERIODS.get(text(b.get("every")).lower(), text(b.get("every")))


def _budgets(estate: Estate) -> Section:
    table = Section(
        BUDGETS,
        ["Budget", "Covers", "State", "Spent so far", "Budget amount", "Used", "Expected", "Every"],
        intro="The budgets the client has set in Azure. A budget warns people: by itself it never stops anything "
        "being used. Expected is Azure's own forecast, for budgets that warn on one. Azure takes a while to work out "
        "what's been spent against a new budget.",
        empty="No budget is set in any subscription, so nobody is told when spending runs over."
        if estate.known(facts.BUDGETS)
        else "Budgets couldn't be read.",
        drifts=("Spent so far", "Used", "Expected"),
        filter_columns=("State",),
        about=("Budget", "Covers"),
    )
    order = [OVER, HEADING_OVER, NEARLY, NOT_KNOWN, TOO_NEW, WITHIN]
    for b in sorted(
        estate.objects("azure_budget"), key=lambda b: (order.index(_state(b)), text(b.get("name")).lower())
    ):
        sub, group = estate.sub(b.get("subscription")), text(b.get("group"))
        covers = f"{group} in {sub}" if group else sub
        table.add(
            [
                text(b.get("name")),
                f"Part of {covers}" if b.get("filtered") else covers,
                _state(b),
                NOT_KNOWN if _waiting(b) else _money(b.get("spent"), b.get("currency")),
                _amount(b),
                _used(b),
                _money(b.get("forecast"), b.get("currency")) if number(b.get("forecast")) is not None else "",
                _every(b),
            ],
            FLAGS.get(_state(b)),
        )
    return table


def _subscriptions(estate: Estate, covering: dict[str, dict], spent: dict[str, dict]) -> Section:
    counts: dict[str, int] = defaultdict(int)
    for r in estate.objects("azure_resource"):
        counts[text(r.get("subscription"))] += 1
    table = Section(
        SUBSCRIPTIONS,
        ["Subscription", "State", "Resources", "Spent this month", "Budget", "Bought", "Managed by", "ID"],
        intro="Every subscription Office Sentry has been given its role on. One the client left out isn't here.",
        empty="No subscription was read.",
        optional=("Managed by", "ID"),
        drifts=("Resources", "Spent this month"),
    )
    for sid, s in sorted(estate.subs.items(), key=lambda i: text(i[1].get("name")).lower()):
        b, paid, state = covering.get(sid), spent.get(sid), text(s.get("state"))
        known = estate.knows_in(sid, facts.BUDGETS)
        budget = _amount(b) if b else "None set" if known else NOT_KNOWN
        if b and not _monthly(b):
            budget = f"{budget} a {_every(b).lower()}"
        managers = s.get("managedBy") if isinstance(s.get("managedBy"), list) else []
        table.add(
            [
                text(s.get("name")),
                {"Enabled": "On", "PastDue": "Payment overdue", "Warned": "Payment overdue"}.get(state, state),
                counts[sid] if estate.knows_in(sid, facts.RESOURCES) else NOT_KNOWN,
                _money(paid.get("spent"), paid.get("currency")) if paid else NOT_KNOWN,
                budget,
                _offer(s.get("offer")),
                f"{counted(len(managers), 'other organisation')} too" if managers else "",
                sid,
            ],
            "high" if state in ("PastDue", "Warned") else "low" if state != "Enabled" or budget == "None set" else None,
        )
    return table


def _pays_ahead(a: dict) -> bool:
    """A suggestion to commit for a year or more rather than to stop paying for something."""
    words = f"{text(a.get('problem'))} {text(a.get('solution'))}".lower()
    return bool(text(a.get("term"))) or "reserved" in words or "reservation" in words or "savings plan" in words


def _savings(estate: Estate) -> Section:
    table = Section(
        SAVINGS,
        ["Suggestion", "For", "What it takes", "Could save a year", "For how long", "Subscription", "Dismissed"],
        intro=f"Azure Advisor's suggestions. {STOP} saves money on something nobody uses, or that's "
        f"bigger than it needs to be. {AHEAD} costs less a month in return for a promise to keep paying.",
        empty="Azure Advisor has no suggestions for spending less."
        if estate.known(facts.ADVICE)
        else "Azure Advisor's suggestions couldn't be read.",
        optional=("Dismissed",),
        filter_columns=("What it takes", "Dismissed"),
        drifts=("Could save a year",),
        about=("Suggestion", "For"),
    )
    rows = [a for a in estate.objects("azure_advice") if a.get("what") == "saving"]
    rows.sort(key=lambda a: (bool(a.get("dismissed")), _pays_ahead(a), -(_yearly(a) or 0), text(a.get("name")).lower()))
    for a in rows:
        whole = kind_name(a.get("type")) == "Whole subscription" or not a.get("group")
        table.add(
            [
                text(a.get("problem")) or text(a.get("solution")) or "Spend less",
                f"All of {estate.sub(a.get('subscription'))}" if whole else text(a.get("name")),
                AHEAD if _pays_ahead(a) else STOP,
                _money(_yearly(a), a.get("currency")),
                {"P1Y": "1 year", "P3Y": "3 years", "P5Y": "5 years"}.get(
                    text(a.get("term")).upper(), text(a.get("term"))
                ),
                estate.sub(a.get("subscription")),
                "Yes" if a.get("dismissed") else "No",
            ],
            None if a.get("dismissed") or _pays_ahead(a) else "low",
        )
    return table


def _yearly(a: dict) -> float | None:
    year, month = number(a.get("savesYear")), number(a.get("savesMonth"))
    return year if year is not None else month * 12 if month is not None else None


# -- What's being retired ---------------------------------------------------------------------------


def _retiring(estate: Estate, now: datetime) -> Section:
    table = Section(
        RETIRING,
        ["Service", "Stops", "Days left", "Used by", "Which", "What to do"],
        intro="Services Microsoft is switching off that something here still uses, soonest first, from Azure Advisor.",
        empty="Azure Advisor lists nothing here that Microsoft is retiring."
        if estate.known(facts.ADVICE)
        else "Azure Advisor's list couldn't be read.",
    )
    for (retires, service, to_do), on in facts.retiring(estate.objects("azure_advice")).items():
        names = [text(a.get("name")) or estate.sub(a.get("subscription")) for a in on]
        stops = parse_day(retires)
        left = (stops - now.date()).days if stops else None
        flag = "low" if left is None or left > SOON_DAYS else "medium" if left > URGENT_DAYS else "high"
        table.add(
            [
                service,
                stops.isoformat() if stops else NOT_KNOWN,
                NOT_KNOWN if left is None else left if left >= 0 else "Passed",
                len(names),
                Many(sorted(names, key=str.lower)),
                to_do,
            ],
            flag,
        )
    return table


# -- Everything -------------------------------------------------------------------------------------


def _everything(estate: Estate) -> Section:
    table = Section(
        EVERYTHING,
        ["Name", "Kind", "Group", "Subscription", "Made", "Where", "Size"],
        intro="Everything in the subscriptions, newest first.",
        empty="There's nothing in these subscriptions."
        if estate.known(facts.RESOURCES)
        else "What's in the subscriptions couldn't be read.",
        optional=("Where", "Size"),
        filter_columns=("Kind", "Group", "Subscription"),
        chart=Chart("Kind", title="Resources by kind"),
        about=("Name", "Kind", "Group", "Subscription"),
    )
    rows = sorted(estate.objects("azure_resource"), key=lambda r: text(r.get("name")).lower())
    for r in sorted(rows, key=lambda r: text(r.get("created"))[:10], reverse=True):
        table.add(
            [
                text(r.get("name")),
                kind_name(r.get("type")),
                text(r.get("group")),
                estate.sub(r.get("subscription")),
                text(r.get("created"))[:10],
                text(r.get("location")),
                text(r.get("size")),
            ]
        )
    return table


# -- The answer first -------------------------------------------------------------------------------


def _totals(spent: dict[str, dict], field: str) -> dict[str, float]:
    """What the budgets add up to, by currency."""
    out: dict[str, float] = defaultdict(float)
    for b in spent.values():
        out[text(b.get("currency"))] += number(b.get(field)) or 0
    return out


def _sums(totals: dict[str, float]) -> str:
    return " and ".join(money(v, c) for c, v in sorted(totals.items()))


def _worth(savings: Section, takes: str) -> tuple[int, dict[str, float]]:
    """How many suggestions of one kind there are, and what they could save a year, by currency."""
    totals: dict[str, float] = defaultdict(float)
    n = 0
    for row in savings.rows:
        if row[2] == takes and row[6] == "No":
            n += 1
            if isinstance(row[3], Money):
                totals[row[3].currency] += float(row[3])
    return n, {c: v for c, v in totals.items() if v}


def _tiles(
    snap, now, out, estate: Estate, covering, spent, savings: Section, retiring: Section, there: Section
) -> None:
    subs = len(estate.subs)
    over = [sid for sid, b in spent.items() if _state(b) == OVER]
    if spent:
        some = f"In {len(spent)} of {counted(subs, 'subscription')}" if len(spent) < subs else ""
        foot = f"Over budget in {listed(sorted(map(estate.sub, over)))}" if over else some or "Within budget"
        tone = "bad" if over else None if some else "ok"
        spending = Tile("Spent this month", _sums(_totals(spent, "spent")), foot, tone, Rows(SUBSCRIPTIONS))
    else:
        foot = (
            "Azure hasn't worked it out yet"
            if any(_monthly(b) for b in covering.values())
            else "No monthly budget covers a whole subscription"
            if covering
            else "No budget covers a whole subscription"
            if estate.known(facts.BUDGETS)
            else "Budgets couldn't be read"
        )
        spending = Tile("Spent this month", NOT_KNOWN, foot, None, Rows(BUDGETS))
    n, worth = _worth(savings, STOP)
    saving = Tile(
        "Could stop paying a year",
        _sums(worth) if worth else 0 if not n and estate.known(facts.ADVICE) else NOT_KNOWN,
        f"{counted(n, 'suggestion')} from Azure Advisor"
        if n
        else "Azure Advisor found nothing unused"
        if estate.known(facts.ADVICE)
        else "Azure Advisor couldn't be read",
        "warn" if n else "ok" if estate.known(facts.ADVICE) else None,
        Rows(SAVINGS, {"What it takes": STOP, "Dismissed": "No"}) if n else Rows(SAVINGS),
    )
    soon = [row for row in retiring.rows if row[2] == "Passed" or (isinstance(row[2], int) and row[2] <= SOON_DAYS)]
    services = len(retiring.rows)
    ending = Tile(
        "Services being retired",
        services if services or estate.known(facts.ADVICE) else NOT_KNOWN,
        f"{len(soon):,} within six months"
        if soon
        else "None within six months"
        if services
        else "None listed"
        if estate.known(facts.ADVICE)
        else "Azure Advisor couldn't be read",
        "bad" if "high" in retiring.flags else "warn" if services else "ok" if estate.known(facts.ADVICE) else None,
        Rows(RETIRING),
    )
    whole = estate.state(facts.RESOURCES) == facts.READ
    resources = Tile(
        "Resources",
        len(there.rows) if there.rows or whole else NOT_KNOWN,
        f"In {counted(subs, 'subscription')}" + ("" if whole else ", at least"),
        None,
        Rows(EVERYTHING),
        metric_trend(snap, "azure.resources", now),
    )
    out.tiles = [spending, saving, ending, resources]


def _summary(
    estate: Estate, covering, spent, savings: Section, retiring: Section, there: Section, now: datetime
) -> Section:
    section = Section(SUMMARY, ["Question", "Answer", "What to do"], compare=False)
    subs = [estate.sub(sid) for sid in estate.subs]
    new = sum((made := parse_day(row[4])) is not None and (now.date() - made).days <= NEW_DAYS for row in there.rows)
    if estate.some(facts.RESOURCES):
        kinds = len({row[1] for row in there.rows})
        answer = f"{counted(len(there.rows), 'resource')} of {counted(kinds, 'kind')}, in {listed(sorted(subs))}."
        if new:
            answer += f" {new:,} {verb(new, 'was', 'were')} added in the last {NEW_DAYS} days."
        section.add(["What's in Azure?", answer, "Check that anything new was expected." if new else ""])
    else:
        section.add(["What's in Azure?", "Not known: it couldn't be read.", ""])
    section.add(["What has it cost this month?", *_cost(estate, covering, spent)])
    if estate.some(facts.ADVICE):
        n, worth = _worth(savings, STOP)
        ahead, ahead_worth = _worth(savings, AHEAD)
        if n:
            much = f"up to {_sums(worth)} a year" if worth else "a little"
            answer = f"Yes: {much}, on things nobody uses or that are bigger than they need to be."
        else:
            answer = "Azure Advisor found nothing unused or too big."
        if ahead:
            most = max((float(r[3]) for r in savings.rows if r[2] == AHEAD and isinstance(r[3], Money)), default=0)
            currency = next(iter(ahead_worth), "")
            answer += " Paying ahead could save more" + (f", up to {money(most, currency)} a year." if most else ".")
        to_do = "Start with the biggest under Ways to spend less." if n else ""
        section.add(["Could it cost less?", answer, to_do])
        if retiring.rows:
            first = retiring.rows[0]
            when = f", on {day(first[1])}" if first[1] != NOT_KNOWN else ""
            passed = " (passed)" if first[2] == "Passed" else ""
            answer = f"Yes: {counted(len(retiring.rows), 'service')}. First is {first[0]}{when}{passed}."
            section.add(["Is Microsoft retiring anything it uses?", answer, "Plan the moves, soonest first."])
        else:
            section.add(["Is Microsoft retiring anything it uses?", "Nothing that Azure Advisor lists.", ""])
    else:
        section.add(["Could it cost less?", "Not known: Azure Advisor couldn't be read.", ""])
    return section


def _cost(estate: Estate, covering: dict[str, dict], spent: dict[str, dict]) -> tuple[str, str]:
    """The answer about money, and what to do about it."""
    waiting = sorted(estate.sub(sid) for sid, b in covering.items() if _monthly(b) and sid not in spent)
    longer = sorted(estate.sub(sid) for sid, b in covering.items() if not _monthly(b))
    without = sorted(estate.sub(sid) for sid in estate.subs if sid not in covering)
    unread = [name for name in without if name in facts.missing_from(estate.status, facts.BUDGETS)]
    if not covering:
        if not estate.some(facts.BUDGETS):
            return "Not known: budgets couldn't be read.", ""
        return (
            "Not known: no budget covers a whole subscription.",
            "Set a monthly budget on each subscription. It's free, and shows the spending here.",
        )
    if spent:
        answer = f"{_sums(_totals(spent, 'spent'))} so far, against {verb(len(spent), 'a budget', 'budgets')} of "
        answer += f"{_sums(_totals(spent, 'amount'))}."
    else:
        answer = "Not known yet."
    over = sorted(estate.sub(sid) for sid, b in spent.items() if _state(b) == OVER)
    heading = sorted(estate.sub(sid) for sid, b in spent.items() if _state(b) == HEADING_OVER)
    if over:
        answer += f" {listed(over)} {verb(len(over), 'is', 'are')} over."
    if heading:
        answer += f" {listed(heading)} {verb(len(heading), 'is', 'are')} on course to go over."
    if waiting:
        answer += f" {listed(waiting)} {verb(len(waiting), 'has', 'have')} a budget, but Azure hasn't worked out "
        answer += "what's been spent against it."
    if longer:
        answer += f" {listed(longer)} {verb(len(longer), 'has', 'have')} a budget, but not by calendar month."
    if without:
        why = "couldn't be read" if unread else f"{verb(len(without), 'has', 'have')} no budget"
        answer += f" {listed(without)} {why}, so what {verb(len(without), 'it costs', 'they cost')} isn't known."
    if over or heading:
        return answer, "Find what changed, or agree a bigger budget."
    needed = sorted([*longer, *without])
    return answer, f"Set a monthly budget on {listed(needed)}." if needed and not unread else ""
