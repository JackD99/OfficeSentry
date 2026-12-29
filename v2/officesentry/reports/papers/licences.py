"""Papers about licences: what's bought, who has it and what nobody uses."""

from __future__ import annotations

import re

from ...text import plural
from .. import cover_pictures as pictures
from .. import cover_pictures_people as drawn
from ..cells import display
from .model import Answer, Ask, Bit, Block, Owner, Paper, Read, Story, Table, Where, amount, blank, number
from .people import LEARN, column_is, flagged, listing, some, within

WASTE = (  # as facts["licences"]["waste"] names them, the block's colour and the words for an owner
    ("on inactive accounts", "red", "Not signed in for 90 days"),
    ("on disabled accounts", "critical", "Belongs to a closed account"),
    ("unassigned", "amber", "Never given to anybody"),
)


def _answer(r: Read) -> Answer | None:
    f, waste, year = r.facts.get("licences"), r.said("Waste per month"), r.said("Waste per year")
    if not f or not f["bought"] or not f["waste"]:
        return None
    lost = f["unassigned"] + f["disabled"] + f["inactive"]
    if not lost or lost > f["bought"]:
        return None
    bits = [
        Bit("In use", f"{f['bought'] - lost:,}", f["bought"] - lost, "blue"),
        Bit("On inactive accounts", f"{f['inactive']:,}", f["inactive"], "red"),
        Bit("On disabled accounts", f"{f['disabled']:,}", f["disabled"], "critical"),
        Bit("Not assigned", f"{f['unassigned']:,}", f["unassigned"], "amber"),
    ]
    say = f"{plural(lost, 'licence')} of {f['bought']:,} aren't used. That's {year} a year if nothing changes."
    said = ("Waste per month", "Waste per year", "Unused licences")
    return Answer(f"{waste} a month", say, [b for b in bits if b.amount], said)


def _worth(which: str):
    def made(report) -> str:
        f = report.facts.get("licences")
        found = f and (f["held"] if which == "held" else f["waste"].get(which))
        return f"{found} a month" if found else ""

    return made


def _owner(r: Read) -> Owner | None:
    f, waste = r.facts.get("licences"), r.said("Waste per month")
    unused = r.count("Unused licences")
    if not f or not unused or not re.search(r"[1-9]", waste):
        return None
    year = r.said("Waste per year")
    held, spare = f["held"], f["waste"].get("unassigned")
    accounts = len(r.rows("Accounts to review"))
    text = [
        f"You pay for {f['bought']:,} Microsoft licences. {number(unused)} of them {'does' if unused == 1 else 'do'} "
        f"nothing for you, and {'it costs' if unused == 1 else 'together they cost'} {waste} every month."
    ]
    if f["inactive"] or f["disabled"]:
        who = []
        if f["inactive"]:
            be = "is" if f["inactive"] == 1 else "are"
            who.append(f"{f['inactive']} {be} held by people who haven't signed in for three months")
        if f["disabled"]:
            closed = "belongs to an account that's" if f["disabled"] == 1 else "belong to accounts that are"
            who.append(f"{f['disabled']} {closed} already closed")
        text.append(
            f"{' and '.join(who).capitalize()}. Some of those people may be on leave, so nobody loses anything until "
            "you've said who has left."
        )
    if f["unassigned"]:
        text.append(
            f"The other {f['unassigned']} {'was' if f['unassigned'] == 1 else 'were'} bought and never given to "
            "anybody. They can go to new starters first, or come off the bill at the next renewal."
        )
    asks = []
    if amount(held) and accounts:
        asks.append(
            Ask(
                "Take back what nobody uses",
                f"{number(accounts)} {'account holds' if accounts == 1 else 'accounts hold'} licences worth {held} a "
                "month. We'd keep the mailbox and files of anybody who has left before we remove theirs.",
                "Look at the names below and tell us who has left, and who is only away.",
            )
        )
    if spare and amount(spare):
        asks.append(
            Ask(
                "Buy fewer at renewal",
                f"{number(f['unassigned'])} spare {'licence costs' if f['unassigned'] == 1 else 'licences cost'} "
                f"{spare} a month.",
                "Tell us about anybody starting soon, so we keep enough for them.",
            )
        )
    seen = lambda x: "Account closed" if x["Status"] == "Disabled" else str(x["Last sign-in"])  # noqa: E731
    rows = [(str(x["Account"]), seen(x), str(x["Cost / month"])) for x in r.rows("Accounts to review")]
    whole = sum(f["waste"].values()) or 1
    blocks = [(words, str(f["waste"][k]), f["waste"][k] / whole, c) for k, c, words in WASTE if f["waste"].get(k)]
    return Owner(
        Story(
            f"{unused:,} unused {'licence' if unused == 1 else 'licences'}",
            f"Nobody uses {unused:,} of the licences you pay for.",
            lambda ink: pictures.seats(ink, unused),
            "What you pay for and nobody uses",
        ),
        f"That's {year} a year if nothing changes.",
        text,
        [(waste, "a month on unused licences", ""), (f"{unused:,} of {f['bought']:,}", "licences not used", "")],
        blocks,
        asks,
        Table(
            "Who has them",
            ("Account", "Last signed in", "Cost a month"),
            rows,
            "The {shown} that cost most, of {all}. We can send you them all.",
        )
        if rows
        else None,
    )


# -- Licences and subscriptions --------------------------------------------------------------------------------------

LAPSING = ("Trial", "Grace period", "Suspended", "Locked out")


def _of(said: str) -> tuple[int, int] | None:
    """The two numbers in "77 of 83"."""
    found = re.match(r"([\d,]+) of ([\d,]+)", said)
    return (int(found[1].replace(",", "")), int(found[2].replace(",", ""))) if found else None


def _small(r: Read, label: str) -> str:
    """The small words under a figure."""
    return next((str(t.foot or "") for t in (*r.report.tiles, *r.report.highlights) if t.label == label), "")


def _bought(r: Read) -> list[tuple[str, float, int]]:
    """(licence, what it costs a month, how many) for each that's paid for, the dearest first."""
    out = [
        (str(x["Licence"]), amount(x.get("Cost / month")) or 0, int(amount(x["Purchased"]) or 0))
        for x in r.rows("Subscriptions")
        if x["Trial"] != "Yes" and amount(x["Purchased"])
    ]
    return sorted(out, key=lambda x: (-x[1], -x[2]))


def _subscriptions_answer(r: Read) -> Answer | None:
    used, cost = _of(r.said("Licences in use")), r.said("Monthly cost")
    if not used or not used[1]:
        return None
    if not amount(cost):
        bits = [
            Bit("With somebody", f"{used[0]:,}", used[0], "blue"),
            Bit("Not assigned", f"{used[1] - used[0]:,}", used[1] - used[0], "amber"),
        ]
        return Answer(f"{used[0]:,} of {plural(used[1], 'licence')} in use", "", bits, ("Licences in use",))
    rows, colours = (
        [x for x in r.rows("Subscriptions") if amount(x.get("Cost / month"))],
        ("blue", "teal", "slate", "amber"),
    )
    rows.sort(key=lambda x: -amount(x["Cost / month"]))
    bits = [
        Bit(str(x["Licence"]), str(x["Cost / month"]), amount(x["Cost / month"]), c)
        for x, c in zip(rows, colours, strict=False)
    ]
    say = f"{used[0]:,} of {plural(used[1], 'paid licence')} are with somebody."
    if len(rows) > len(colours):
        say += f" The {len(colours)} that cost most:"
    return Answer(f"{cost} a month", say, bits, ("Monthly cost", "Licences in use"))


def _subscriptions_owner(r: Read) -> Owner | None:
    used, cost, held = _of(r.said("Licences in use")), r.said("Monthly cost"), _bought(r)
    if not used or not used[1] or not held:
        return None
    priced, spare = bool(amount(cost)), used[1] - used[0]
    lapsing = [x for x in r.rows("Renewals and expiry") if x["Status"] in LAPSING]
    coming = sorted(
        (x for x in r.rows("Renewals and expiry") if x["Status"] == "Active" and not blank(x["Next renewal or end"])),
        key=lambda x: str(x["Next renewal or end"]),
    )
    text = [
        "Each person who works in Microsoft 365 needs a licence, and some need more than one. You pay for every one "
        "you hold, whether or not somebody has it."
    ]
    if spare > 0:
        text.append(
            f"{some(spare, 'licence isn', 'licences aren')}'t with anybody. A few spare are handy when somebody "
            "joins, and more than that is money you could keep."
        )
    asks = []
    if lapsing:
        names = listing([str(x["Licence"]) for x in lapsing[:3]])
        text.append(
            f"{names} {'is' if len(lapsing) == 1 else 'are'} on trial or already lapsing. After the date in the list, "
            "the licence stops and what was kept in it can go too."
        )
        asks.append(
            Ask(
                "Decide on what's about to stop",
                "Doing nothing is a decision here, because it ends by itself.",
                f"Tell us whether anybody still needs {names}.",
            )
        )
    if coming:
        when = display(coming[0]["Next renewal or end"])
        text.append(f"The next date to know is {when}, when a licence renews or ends. That's when you can buy fewer.")
        asks.append(
            Ask(
                "Plan the renewal with us",
                f"We'd check what's used a few weeks before {when}, so you renew what you need and no more.",
                "Tell us about anybody you expect to join or leave before then.",
            )
        )
    sizes = [c for _, c, _ in held] if priced else [float(n) for *_, n in held]
    most = held[0][0]
    whole = sum(sizes) or 1
    colours = ("blue", "teal", "slate", "amber")
    said = {str(x["Licence"]): str(x["Cost / month"]) for x in r.rows("Subscriptions") if "Cost / month" in x}
    blocks = [
        (name, said[name] if priced else f"{n:,}", size / whole, c)
        for (name, _, n), size, c in zip(held, sizes, colours, strict=False)
        if size
    ]
    uses = f"{used[0]:,} of your {plural(used[1], 'licence')} {'is' if used[0] == 1 else 'are'} with somebody"
    if used[1] == 1:
        uses = "You pay for one licence, and it " + ("is with somebody" if used[0] else "isn't with anybody")
    return Owner(
        Story(
            f"{cost} a month" if priced else f"{used[0]:,} of {used[1]:,} licences used",
            f"{uses}. Most of the money goes on one of them."
            if priced and len(held) > 1 and sizes[0] * 2 > whole
            else f"{uses}.",
            lambda ink: drawn.coins(ink, sizes),
            "Where the money goes" if priced else "What you hold",
        ),
        f"{most} is the largest part of it." if priced and len(held) > 1 else "",
        text,
        [
            *([(cost, "a month, at our prices", "")] if priced else []),
            (f"{used[0]:,} of {used[1]:,}", "licences with somebody", ""),
        ],
        blocks if len(blocks) > 1 else [],
        asks,
        Table(
            "What's coming up",
            ("Licence", "How many", "Date", ""),
            [
                (
                    str(x["Licence"]),
                    str(x["Licences"]),
                    str(x["Next renewal or end"]),
                    "Renews or ends" if x["Status"] == "Active" else str(x["Status"]),
                )
                for x in (*lapsing, *coming)
            ],
        )
        if lapsing or coming
        else None,
    )


# -- Licence right-sizing --------------------------------------------------------------------------------------------

MOVES, DROP = "Could move to a cheaper licence", "Remove the licence"


def _moves(r: Read) -> tuple[list[dict], list[dict]]:
    rows = r.rows(MOVES)
    return [x for x in rows if x["Could move to"] == DROP], [x for x in rows if x["Could move to"] != DROP]


def _sizing_answer(r: Read) -> Answer | None:
    n, month, year = r.count("People who could move"), r.said("Saving / month"), r.said("Saving / year")
    if n is None:
        return None
    gone, swapped = _moves(r)
    if not n:
        return Answer(
            "Every licence fits", "Nobody could do the same work on a cheaper one.", [], ("People who could move",)
        )
    bits = [
        Bit("Licences nobody used", f"{len(gone):,}", len(gone), "red"),
        Bit("Larger than they need", f"{len(swapped):,}", len(swapped), "amber"),
    ]
    said = ("Saving / month", "Saving / year", "People who could move")
    if not amount(month):
        return Answer(f"{plural(n, 'person', 'people')} could move", "", [b for b in bits if b.amount], said[2:])
    return Answer(
        f"{month} a month to save",
        f"That's {year} a year, from {plural(n, 'person', 'people')}.",
        [b for b in bits if b.amount],
        said,
    )


def _sizing_owner(r: Read) -> Owner | None:
    n, month, year = r.count("People who could move"), r.said("Saving / month"), r.said("Saving / year")
    if n is None:
        return None
    if not n:
        return Owner(
            Story(
                "No cheaper licences found",
                "Nobody here could do the same work on a cheaper licence.",
                lambda ink: drawn.parcels(ink, 0),
                "What we compared",
            ),
            "",
            [
                "We compared what each person's licence includes with what they used in the last 30 days.",
                "Everybody we could check uses what sets their licence apart from the cheaper ones, so there's "
                "nothing for you to do.",
            ],
        )
    gone, swapped = _moves(r)
    text = [
        "Microsoft sells the same email and Teams in several sizes. The larger ones add things like the full Office "
        "apps, which not everybody opens."
    ]
    if swapped:
        text.append(
            f"{some(len(swapped), 'licence is', 'licences are')} larger than the person using it needs, going by the "
            "last 30 days. They'd keep their email and files, and see little difference."
        )
    if gone:
        text.append(f"{some(len(gone), 'licence wasn', 'licences weren')}'t used at all in that time.")
    if amount(month):
        text.append("The saving starts at your next renewal, or as soon as somebody else needs the licence.")
    asks = []
    if swapped:
        asks.append(
            Ask(
                "Move people to the size they use",
                "We'd do it one person at a time, and put it back if they miss anything.",
                "Check with them first. Thirty days can miss a job somebody does once a quarter.",
            )
        )
    if gone:
        asks.append(
            Ask(
                "Take back the ones nobody used",
                "We'd keep the email and files, and give the licence to the next person who joins.",
                "Tell us whether the person is away, or has moved on.",
            )
        )
    rows = [
        (
            str(x["Person"]),
            str(x["Has"]),
            "No licence" if x["Could move to"] == DROP else str(x["Could move to"]),
            *([str(x["Saving / month"])] if amount(month) else []),
        )
        for x in (*swapped, *gone)
    ]
    figures = [(f"{n:,}", "people could move" if n > 1 else "person could move", "")]
    if amount(month):
        figures = [(month, "a month to save", ""), (year, "a year", ""), *figures]
    return Owner(
        Story(
            f"{month} a month to save" if amount(month) else some(n, "licence to change", "licences to change"),
            f"{some(n, 'person has', 'people have')} a larger licence than their work calls for."
            if not gone
            else f"{some(n, 'person has', 'people have')} a licence that's larger than they need, or not used.",
            lambda ink: drawn.parcels(ink, n),
            "Licences larger than the work needs" if swapped else "Licences nobody used",
        ),
        "",
        text,
        figures,
        [],
        asks,
        Table(
            "Who could move",
            ("Person", "Has now", "Would have", *(["Saves a month"] if amount(month) else [])),
            rows,
        ),
    )


# -- Licence features ------------------------------------------------------------------------------------------------

DOES = {  # what each feature does, for an owner
    "Entra ID P1": "Decides where and how people can sign in",
    "Entra ID P2": "Spots a sign-in that looks like a thief",
    "Intune": "Looks after computers and phones from one place",
    "Defender for Office 365 P1": "Checks links and attachments before they're opened",
    "Defender for Office 365 P2": "Sends practice phishing emails, so people learn to spot them",
    "Exchange Online": "Email and calendars",
    "SharePoint Online": "Shared files and team sites",
}
COVERS = "What your licences cover"


def _yes(row: dict) -> bool:
    return str(row.get("Covered")) in ("Yes", "True")


def _features_answer(r: Read) -> Answer | None:
    found = _of(r.said("Features covered"))
    if not found:
        return None
    have, n = found
    bits = [Bit("Covered", f"{have:,}", have, "teal"), Bit("Not in your licences", f"{n - have:,}", n - have, "slate")]
    return Answer(
        f"{have:,} of {plural(n, 'feature')} covered",
        "" if have == n else "A gap isn't a fault. It says what a different licence would add.",
        [b for b in bits if b.amount],
        ("Features covered",),
    )


def _features_owner(r: Read) -> Owner | None:
    found, rows = _of(r.said("Features covered")), r.rows(COVERS)
    if not found or len(rows) != found[1]:
        return None
    have, n = found
    gaps = [x for x in rows if not _yes(x)]
    does = lambda x: DOES.get(str(x["Feature"]), str(x["Feature"]))  # noqa: E731
    if not gaps:
        return Owner(
            Story(
                f"All {within(number(n))} tools included",
                f"Your licences include all {within(number(n))} of the Microsoft tools we look at.",
                lambda ink: drawn.pegboard(ink, n, 0),
                "What your licences cover",
            ),
            "",
            [
                "Between them, your licences cover email and files, sign-in, and looking after computers and phones, "
                "along with Microsoft's stronger protection against stolen passwords and bad emails.",
                "You're already paying for these. Our other reports say which of them are switched on and used.",
            ],
            [(f"{have:,} of {n:,}", "tools included", "")],
        )
    return Owner(
        Story(
            f"{number(len(gaps))} {'tool' if len(gaps) == 1 else 'tools'} not included",
            f"Your licences cover {within(number(have))} of the {within(number(n))} Microsoft tools we look at.",
            lambda ink: drawn.pegboard(ink, n, len(gaps)),
            "What you have, and what you don't",
        ),
        "",
        [
            "Microsoft sells its protection and management tools in layers, and which ones you have depends on the "
            "licences you buy. This is a list of what's there, and not a list of faults.",
            "Plenty of businesses your size run well without all of them. It's worth knowing about a gap before an "
            "insurer or a customer asks.",
            "Where you don't have a tool, we also can't check what it would have seen. Our other reports say so when "
            "that matters.",
        ],
        [(f"{have:,} of {n:,}", "tools included", "")],
        [],
        [
            Ask(
                "Decide whether a gap matters to you",
                "We'd look at what you'd use, and price only that. Some can be bought for a few people and not "
                "everybody.",
                "Tell us if your insurer, a customer or a contract asks for any of the tools in the list.",
            )
        ],
        Table(
            "What you don't have", ("What it does", "Microsoft calls it"), [(does(x), str(x["Feature"])) for x in gaps]
        ),
    )


# -- Licence changes -------------------------------------------------------------------------------------------------

CHANGED = "Assigned and removed"


def _then(r: Read) -> tuple[int, int, str] | None:
    """(licences bought now, how many before, and when that was), once there's a month to compare."""
    found = re.match(r"([\d,]+) now, ([\d,]+) on ([^,]+)", _small(r, "Change in licences bought"))
    return (int(found[1].replace(",", "")), int(found[2].replace(",", "")), found[3]) if found else None


def _changes_answer(r: Read) -> Answer | None:
    then = _then(r)
    if not then:
        return None
    now, before, when = then
    more, cost = now - before, r.said("Change in monthly cost")
    big = (
        f"{abs(more):,} {'more' if more > 0 else 'fewer'} {'licence' if abs(more) == 1 else 'licences'}"
        if more
        else "No more, no fewer"
    )
    say = f"{now:,} bought now, and {before:,} on {when}."
    if amount(cost.lstrip("+-")):
        say += f" That's {cost.lstrip('+-')} a month {'more' if cost.startswith('+') else 'less'}."
    return Answer(big, say, [], ("Change in licences bought", "Change in monthly cost"))


def _changes_owner(r: Read) -> Owner | None:
    then = _then(r)
    given, taken = r.count("Assigned in the last 30 days"), r.count("Removed in the last 30 days")
    if not then or given is None or taken is None:
        return None
    now, before, when = then
    more, cost = now - before, r.said("Change in monthly cost")
    moved = cost.lstrip("+-") if amount(cost.lstrip("+-")) else ""
    size = f"{within(number(abs(more)))} {'more' if more > 0 else 'fewer'}"
    bill = f", and {moved} a month {'more' if cost.startswith('+') else 'less'}" if moved else ""
    text = [
        "The number of licences you pay for tends to creep up. Somebody joins and one is bought. Somebody leaves and "
        "nobody hands one back."
    ]
    if taken and not given:
        text.append(
            f"In the last 30 days, {within(some(taken, 'licence was', 'licences were'))} taken back, and none was "
            "given out."
        )
    elif given:
        text.append(
            f"In the last 30 days, {plural(given, 'licence was', 'licences were')} given to somebody and "
            f"{within(some(taken, 'was', 'were'))} taken back."
            if taken
            else f"In the last 30 days, {within(some(given, 'licence was', 'licences were'))} given out, and none was "
            "taken back."
        )
    else:
        text.append("In the last 30 days, nobody was given a licence and nobody lost one.")
    asks = []
    rows = [
        (str(x["Account"]), str(x["Licence"]), "Given" if x["Change"] == "Assigned" else "Taken back", str(x["Seen"]))
        for x in r.rows(CHANGED)
    ]
    if given or taken:
        asks.append(
            Ask(
                "Check that you know every name",
                "A licence for somebody you've never heard of is worth a question, and so is one for a person who "
                "has left.",
                "Look at the list, and tell us about any that surprise you.",
            )
        )
    if more:
        up = more > 0
        story = Story(
            f"{number(abs(more))} {'more' if up else 'fewer'} {'licence' if abs(more) == 1 else 'licences'}",
            f"You pay for {plural(now, 'licence')}. That's {size} than on {when}{bill}.",
            lambda ink: drawn.tickets(ink, now, abs(more) if up else 0),
            "Who the new ones are for" if up else "Fewer to pay for",
        )
    else:
        text.append("You pay for the same number as before, so your bill changes only if the price does.")
        story = Story(
            "Same number of licences",
            f"You pay for {plural(now, 'licence')}, the same as on {when}.",
            lambda ink: drawn.tickets(ink, now, 0),
        )
    figures = [(f"{now:,}", "licences now" if now != 1 else "licence now", "")]
    if moved:
        figures.append((cost, "a month", ""))
    return Owner(
        story,
        "",
        text,
        figures,
        [],
        asks,
        Table("Who they went to, newest first", ("Account", "Licence", "", "Seen"), rows) if rows else None,
    )


# -- Microsoft 365 usage ---------------------------------------------------------------------------------------------

SERVICES = {
    "Email": "Email",
    "Teams": "Teams, for chat and meetings",
    "OneDrive": "OneDrive, for your own files",
    "SharePoint": "SharePoint, for shared files",
    "Office apps": "Word, Excel and the other Office apps",
}


def _usage_answer(r: Read) -> Answer | None:
    found = _of(_small(r, "Active people"))
    if not found or not found[1]:
        return None
    active, n = found
    bits = [
        Bit("Used something", f"{active:,}", active, "teal"),
        Bit("Used nothing", f"{n - active:,}", n - active, "red"),
    ]
    return Answer(
        f"{active:,} of {plural(n, 'person', 'people')} active",
        "Everybody with a licence, over the last 30 days.",
        [b for b in bits if b.amount],
        ("Active people",),
    )


def _usage_owner(r: Read) -> Owner | None:
    found, rows = _of(_small(r, "Active people")), r.rows("Usage by service")
    if not found or not found[1] or not rows:
        return None
    active, n = found
    idle = n - active
    text = [
        "You pay for the same set of tools for most people: email, Teams, shared files and the Office apps. This is "
        "who opened them in the last 30 days."
    ]
    known = [x for x in rows if amount(x["Active share"]) is not None]
    low = min(known, key=lambda x: amount(x["Active share"]), default=None)
    asks = []
    if idle:
        text.append(
            f"{some(idle, 'person with a licence', 'people with a licence')} used none of it. They may be on leave, "
            "or it may be an account nobody needs."
        )
        asks.append(
            Ask(
                "Find out why some people use nothing",
                "If they've left, we take the licence back. If they can't get in, we help them.",
                "Ask us for the names, and tell us who is away.",
            )
        )
    if low and amount(low["Active share"]) < 70 and str(low["Service"]) in SERVICES:
        name = str(low["Service"])
        text.append(
            f"The least used is {SERVICES[name]}. {low['Active share']} of the people who could use it did. The rest "
            "may be sending files by email or keeping them on their own computer, where nobody else can find them."
            if name in ("OneDrive", "SharePoint")
            else f"The least used is {SERVICES[name]}. {low['Active share']} of the people who could use it did."
        )
        asks.append(
            Ask(
                "Show people what they already have",
                "Half an hour with one team often does more than a new product.",
                "Tell us which team would gain most, and we'll start there.",
            )
        )
    if idle:
        story = Story(
            some(idle, "person uses nothing", "people use nothing"),
            f"{active:,} of your {n:,} people with a licence used Microsoft 365 in the last 30 days.",
            lambda ink: drawn.mugs(ink, n, idle),
            "Who uses what you pay for",
        )
    else:
        story = Story(
            "Everybody uses Microsoft 365",
            f"{'Your one person' if n == 1 else f'All {n:,} people'} with a licence used Microsoft 365 in the last 30 "
            "days.",
            lambda ink: drawn.mugs(ink, n, 0),
            "What gets used",
        )
    return Owner(
        story,
        "",
        text,
        [(f"{active:,} of {n:,}", "people used something", ""), *([(f"{idle:,}", "used nothing", "")] if idle else [])],
        [],
        asks,
        Table(
            "What gets used",
            ("", "People who used it", "Share"),
            [
                (
                    SERVICES.get(str(x["Service"]), str(x["Service"])),
                    f"{x['Active']} of {x['Licensed']}",
                    str(x["Active share"]),
                )
                for x in rows
            ],
        ),
    )


# -- Microsoft 365 Copilot -------------------------------------------------------------------------------------------

UNUSED, NEXT, CHARGES = "Unused Copilot licences", "Who could use Copilot next", "Copilot Business extra charges"


def _copilot_answer(r: Read) -> Answer | None:
    n, used = r.count("People with Copilot"), _of(_small(r, "Using Copilot"))
    if n is None:
        return None
    if not n:
        said = ("People with Copilot", "Using Copilot", "Copilot actions, last 7 days", "Unused Copilot licences")
        return Answer("Nobody has Copilot yet", "", [], (*said, "Unused Copilot cost / month"))
    if not used or not used[1]:
        return None
    active, all_ = used
    bits = [Bit("Used it", f"{active:,}", active, "teal"), Bit("Didn't", f"{all_ - active:,}", all_ - active, "red")]
    say = "Everybody with a licence, over the last 30 days."
    return Answer(
        f"{active:,} of {all_:,} used Copilot",
        say,
        [b for b in bits if b.amount],
        ("People with Copilot", "Using Copilot"),
    )


def _copilot_owner(r: Read) -> Owner | None:
    n, used = r.count("People with Copilot"), _of(_small(r, "Using Copilot"))
    if n is None:
        return None
    what = (
        "Copilot is Microsoft's assistant inside Word, Outlook, Teams and Excel. It drafts, sums up and finds "
        "things, using the email and files the person asking can already open."
    )
    busy = r.rows(NEXT)
    listed = [(str(x["Person"]), str(x["Meetings"]), str(x["Teams messages"]), str(x["Emails sent"])) for x in busy]
    table = (
        Table(
            "Who would get most from it",
            ("Person", "Meetings", "Teams messages", "Emails sent"),
            listed,
            "The {shown} busiest of the {all} we looked at.",
        )
        if listed
        else None
    )
    if not n:
        text = [
            what,
            "It's bought for each person, on top of the licence they have. So it's worth trying with a few people "
            "whose days are full of meetings and email, before you buy it for more.",
        ]
        if listed:
            text.append("If you'd like to try it, the busiest people in the last 30 days are a good place to start.")
        text.append("Our report called Ready for Copilot says what to tidy up first.")
        return Owner(
            Story(
                "Nobody has Copilot yet",
                "Nobody here has Microsoft Copilot, so there's nothing here you're paying for.",
                lambda ink: drawn.planes(ink, 1, 0),
                "Is it worth a try?",
            ),
            "",
            text,
            [("0", "people with Copilot", "")],
            table=table,
        )
    if not used or not used[1]:
        return None
    active, all_ = used
    idle, cost = all_ - active, r.said("Unused Copilot cost / month")
    text = [what]
    asks = []
    if idle:
        text.append(
            f"{some(idle, 'person who has it hasn', 'people who have it haven')}'t used it in the last 30 days."
            + (f" Licences nobody uses come to {cost} a month." if amount(cost) else "")
        )
        text.append(
            "That's common. People open it once, ask it something vague and don't go back. An hour with somebody who "
            "uses it well usually changes that."
        )
        asks += [
            Ask(
                "Give the quiet ones one more try",
                "We'd show them two or three things that fit their own work, and look again in a month.",
                "Tell us what takes up most of their week.",
            ),
            Ask(
                "Then pass the licence on",
                "Somebody busier may get more from it, and it costs you nothing extra.",
                "Pick who should have it next. The list has the busiest people without one."
                if listed
                else "Pick who should have it next.",
            ),
        ]
    else:
        text.append("Everybody who has it used it in the last 30 days, so there's nothing for you to do.")
    if r.rows(CHARGES):
        text.append(
            "Microsoft can now charge extra when Copilot is used past a limit. We'd check that limit is set where "
            "you want it."
        )
        asks.append(
            Ask(
                "Set a limit on extra charges",
                "It stops a surprise on the bill.",
                "Tell us the most you'd be happy to pay in a month.",
            )
        )
    return Owner(
        Story(
            some(idle, "person isn't using Copilot", "people aren't using Copilot")
            if idle
            else "Everybody with Copilot uses it",
            (
                "The only person with Copilot hasn't used it in the last 30 days."
                if all_ == 1
                else f"Not one of the {within(number(all_))} people with Copilot has used it in the last 30 days."
                if idle == all_
                else f"{number(idle)} of the {within(number(all_))} people with Copilot "
                f"{'hasn' if idle == 1 else 'haven'}'t used it in the last 30 days."
            )
            if idle
            else f"{'The only person' if all_ == 1 else f'All {all_:,}'} with Copilot used it in the last 30 days.",
            lambda ink: drawn.planes(ink, all_, idle),
            "Paid for, and not used" if idle else "Nothing going to waste",
        ),
        "",
        text,
        [
            (f"{active:,} of {all_:,}", "people used it", ""),
            *([(cost, "a month not used", "")] if idle and amount(cost) else []),
        ],
        [],
        asks,
        table if idle else None,
    )


# -- Ready for Copilot -----------------------------------------------------------------------------------------------

FIRST, SITES = "Before you switch it on", "Sites anyone here can open"
FILES, OWNERLESS = "Files shared with everyone", "Sites nobody looks after"
SECRET = ("Sensitivity labels", "Data loss rules for Copilot")


def _to_fix(r: Read) -> tuple[int, int, int] | None:
    """(things to put right first, those in order, and those that couldn't be read)."""
    rows = r.rows(FIRST)
    if not rows:
        return None
    unread = sum(str(x["Where it stands"]).startswith("Not known") for x in rows)
    todo = sum(bool(x["flag"]) for x in rows)
    return todo, len(rows) - todo - unread, unread


def _ready_answer(r: Read) -> Answer | None:
    found = _to_fix(r)
    if not found:
        return None
    todo, fine, unread = found
    bits = [
        Bit("To put right", f"{todo:,}", todo, "red"),
        Bit("In order", f"{fine:,}", fine, "teal"),
        Bit("Not known", f"{unread:,}", unread, "slate"),
    ]
    say = "Copilot opens nothing new. It finds what people could already open and never came across."
    big = f"{plural(todo, 'thing')} to do first" if todo else "Ready" if not unread else "Nothing found so far"
    return Answer(big, say, [b for b in bits if b.amount])


def _ready_owner(r: Read) -> Owner | None:
    found, sites, files = _to_fix(r), r.count("Sites anyone here can open"), r.count("Files shared with everyone")
    owners = r.count("Sites with no owner")
    if not found or sites is None or files is None or owners is None:
        return None
    todo, _, unread = found
    text = [
        "Copilot answers from whatever the person asking can already open. A pay review left in a folder that "
        "everybody can reach was safe while nobody knew it was there. Copilot would find it in a second."
    ]
    asks = []
    if sites or files:
        parts = [within(some(sites, "site", "sites"))] if sites else []
        parts += [within(some(files, "file or folder", "files and folders"))] if files else []
        text.append(f"Today, everybody here can open {listing(parts)}, and some of that may be on purpose.")
        asks.append(
            Ask(
                "Close what shouldn't be open to everybody",
                "We'd go through the list with you, and leave the ones that are meant for all your staff.",
                "Look at the names, and mark anything that isn't for everybody.",
            )
        )
    if owners:
        text.append(
            f"{some(owners, 'site has', 'sites have')} nobody looking after {'it' if owners == 1 else 'them'}, so "
            "there's nobody to ask."
        )
        asks.append(
            Ask(
                "Put somebody in charge of each site",
                "They know what's in it, and who should see it.",
                "Give us a name for each one.",
            )
        )
    if any(x["flag"] and x["What to check"] in SECRET for x in r.rows(FIRST)):
        text.append("There's also no complete way yet to mark a file as confidential and have Copilot leave it alone.")
        asks.append(
            Ask(
                "Agree what counts as confidential",
                "We'd set up the marks, and a rule that follows them where your licences allow it.",
                "Tell us the three or four kinds of file you'd never want passed round.",
            )
        )
    if todo:
        story = Story(
            "Tidy up before Copilot",
            f"We found {within(some(todo, 'thing', 'things'))} to put right before you switch Copilot on.",
            lambda ink: drawn.drawers(ink, todo),
            "What to put right first",
        )
    else:
        text.append(
            "We couldn't check everything, so this is only what we could see."
            if unread
            else "Nothing we checked needs doing first."
        )
        story = Story(
            "Nothing found to fix first",
            "We found nothing that has to be put right before you switch Copilot on.",
            lambda ink: drawn.drawers(ink, 0),
        )
    rows = [
        *((str(x["Site"]), "Site", "To check first" if not blank(x["Check first"]) else "") for x in r.rows(SITES)),
        *(
            (
                str(x["File or folder"]).rsplit("/", 1)[-1],
                "File or folder",
                "To check first" if not blank(x["Check first"]) else "",
            )
            for x in r.rows(FILES)
        ),
    ]
    rows.sort(key=lambda x: not x[2])
    figures = [
        (f"{n:,}", w, "")
        for n, w in ((sites, "open sites"), (files, "open files and folders"), (owners, "sites with no owner"))
        if n
    ]
    return Owner(
        story,
        "",
        text,
        figures,
        [],
        asks,
        Table("Meant for everybody?", ("Name", "What it is", ""), rows) if rows else None,
    )


# -- Teams phone numbers ---------------------------------------------------------------------------------------------

IDLE, NO_NUMBER, NUMBERS = "Numbers nobody uses", "Calling Plans without a number", "Phone numbers"
FREE = "Not assigned to anyone"


def _numbers_answer(r: Read) -> Answer | None:
    n, idle = r.count("Phone numbers"), r.count("Unused phone numbers")
    if not n or idle is None:
        return None
    free = sum(x["Why"] == FREE for x in r.rows(IDLE))
    bits = [
        Bit("In use", f"{n - idle:,}", n - idle, "blue"),
        Bit("With a blocked or deleted account", f"{idle - free:,}", idle - free, "red"),
        Bit("Not assigned", f"{free:,}", free, "amber"),
    ]
    return Answer(
        f"{idle:,} of {plural(n, 'number')} not used" if idle else f"{plural(n, 'number')}, all in use",
        "",
        [b for b in bits if b.amount],
        ("Phone numbers", "Unused phone numbers"),
    )


def _numbers_owner(r: Read) -> Owner | None:
    n, idle, without = (r.count(x) for x in ("Phone numbers", "Unused phone numbers", NO_NUMBER))
    if n is None or idle is None:
        return None
    if not n:
        return Owner(
            Story(
                "No phone numbers here",
                "Nobody has a phone number in Microsoft Teams.",
                lambda ink: drawn.phones(ink, 1, 0),
            ),
            "",
            [
                "Teams can take the place of an office phone system. If you'd like to know what that would involve, "
                "ask us."
            ],
        )
    text = [
        "Teams can make and take ordinary phone calls. Each number belongs to a person or a menu, and somebody has "
        "to notice when it stops belonging to anyone."
    ]
    asks = []
    if idle:
        text.append(
            f"{some(idle, 'number isn', 'numbers aren')}'t used by anybody. Keep a few for people who join. Before "
            "one is given up, check it isn't printed on a van or an old invoice, because you may not get it back."
        )
        asks.append(
            Ask(
                "Decide which spare numbers to keep",
                "We'd point any that customers still know at your main line, and give up the rest.",
                "Look at the list, and tell us if you recognise any.",
            )
        )
    if without:
        money = next(iter(re.findall(r"^(.+?) a month", _small(r, NO_NUMBER))), "")
        cost = f", which comes to {money} a month" if amount(money) else ""
        text.append(
            f"{some(without, 'person has', 'people have')} a licence for phone calls and no number to call "
            f"from{cost}. {'It does' if without == 1 else 'They do'} nothing until that's put right."
        )
        asks.append(
            Ask(
                "Give them a number, or stop paying",
                "Either takes a few minutes. A spare number from the list would do."
                if idle
                else "Either takes a few minutes.",
                "Tell us whether each of them needs to ring people outside.",
            )
        )
    if idle:
        story = Story(
            f"{number(idle)} spare {'number' if idle == 1 else 'numbers'}",
            f"You have {plural(n, 'phone number')}, and {within(some(idle, 'isn', 'aren'))}'t used by anybody.",
            lambda ink: drawn.phones(ink, n, idle),
            "Numbers that belong to nobody",
        )
    else:
        if not without:
            text.append("Every number belongs to somebody who can use it, so there's nothing for you to do.")
        story = Story(
            "Every number is used",
            f"You have {plural(n, 'phone number')}, and none is going spare.",
            lambda ink: drawn.phones(ink, n, 0),
            "Nothing going spare",
        )
    rows = [(str(x["Number"]), str(x["Was used by"] or "Nobody"), str(x["Place"])) for x in r.rows(IDLE)]
    figures = [
        (f"{n:,}", "phone numbers" if n > 1 else "phone number", ""),
        *([(f"{idle:,}", "not used", "")] if idle else []),
    ]
    if without:
        figures.append((f"{without:,}", "paying for calls, with no number", ""))
    return Owner(
        story,
        "",
        text,
        figures,
        [],
        asks,
        Table("Do you know these numbers?", ("Number", "Was used by", "Place"), rows) if rows else None,
    )


# -- Teams phone calls -----------------------------------------------------------------------------------------------

CALLERS, COUNTRIES = "Who made the calls", "Where calls went"
SILENT, RUNG = "Numbers with no calls", "Unassigned numbers people still ring"


def _calls_answer(r: Read) -> Answer | None:
    cost, under, made = r.said("Cost last month"), _small(r, "Cost last month"), r.said("Calls made")
    if amount(cost) is not None:
        return Answer(f"{cost} last month", f"{under}." if under else "", [], ("Cost last month",))
    if r.count("Calls made"):
        return Answer(
            f"{plural(r.count('Calls made'), 'call')} made", f"{_small(r, 'Calls made')}.", [], ("Calls made",)
        )
    return Answer("No calls yet", "", [], ("Calls made",)) if made == "0" else None


def _calls_owner(r: Read) -> Owner | None:
    made, cost = r.count("Calls made"), r.said("Cost last month")
    callers = [x for x in r.rows(CALLERS) if amount(x["Calls made"])]
    since = _small(r, "Calls made").partition(" since ")[2]
    if not made or not callers or not since:
        return None
    n, abroad = len(callers), [x for x in callers if amount(x.get("Calls abroad"))]
    paid, traced = bool(amount(cost)), "Calls abroad" in callers[0]  # neither is there when Microsoft can't say
    month = _small(r, "Cost last month").partition(";")[0]
    text = [f"Your people made {plural(made, 'call')} to outside numbers since {since}."]
    if paid:
        text[0] += (
            f" Most plans include calls at home, and the rest is charged by the minute. In {month} that came to "
            f"{cost}, before tax."
        )
    places = [x for x in r.rows(COUNTRIES) if amount(x.get("Cost"))]
    if places:
        top = max(places, key=lambda x: amount(x["Cost"]))
        text.append(f"The most went on calls to {top['Country']}, at {top['Cost']} since {since}.")
    asks = []
    rung = [x for x in r.rows(RUNG) if amount(x["Calls"])]
    if rung:
        text.append(
            f"{some(len(rung), 'number still gets', 'numbers still get')} calls and "
            f"{'belongs' if len(rung) == 1 else 'belong'} to nobody, so whoever rings gets no answer."
        )
        asks.append(
            Ask(
                "Answer the number people still ring",
                "We'd point it at your main line or a short message, so nobody gives up on you.",
                "Tell us who should pick up.",
            )
        )
    if r.count(SILENT):
        quiet = r.count(SILENT)
        text.append(f"{some(quiet, 'number was', 'numbers were')} never used in that time.")
        asks.append(
            Ask(
                "Check the numbers nobody uses",
                "One that isn't needed can go to somebody who joins.",
                "Tell us if any is kept on purpose, such as a lift or an alarm.",
            )
        )
    who = f"{some(n, 'person', 'people')} rang outside numbers since {since}"
    rows = [
        (
            str(x["Name"] or x["Person"]),
            str(x["Calls made"]),
            *([str(x["Calls abroad"])] if traced else []),
            *([str(x["Cost in all"])] if paid else []),
        )
        for x in callers
    ]
    figures = [(cost, "last month", "")] if paid else []
    figures += [
        (f"{made:,}", "calls made", ""),
        *([(f"{len(abroad):,}", "people rang abroad", "")] if len(abroad) > 1 else []),
    ]
    return Owner(
        Story(
            f"{cost} on calls" if paid else f"{plural(made, 'phone call')} made",
            f"{who}, and {'all' if len(abroad) == n else within(number(len(abroad)))} of them called abroad."
            if abroad and n > 1
            else f"{who}, and none of the calls went abroad."
            if all(amount(x.get("Calls abroad")) == 0 for x in callers)
            else f"{who}.",
            lambda ink: drawn.wires(ink, n, len(abroad)),
            "Who rang, and what it cost" if paid else "Who rang, and how often",
        ),
        "",
        text,
        figures,
        [],
        asks,
        Table(
            "Who makes the calls",
            ("Person", "Calls made", *(["Of them, abroad"] if traced else []), *(["Cost in all"] if paid else [])),
            rows,
            "The first {shown} of {all}. We can send you them all.",
        ),
    )


PAPERS = {
    "licences": Paper(
        letter="It shows which of the licences you pay for nobody is using, and what they cost.",
        answer=_answer,
        where=Where(
            "Waste by subscription",
            "Licence",
            plain=(("Purchased", "Bought"), ("Waste / month", "Waste a month")),
            shaded=(
                ("On inactive accounts", "On inactive accounts", "red", "Accounts to review"),
                ("On disabled accounts", "On disabled accounts", "critical", "Accounts to review"),
                ("Unassigned", "Not assigned", "amber", "Waste by subscription"),
            ),
            title="Which licences",
        ),
        blocks=(
            Block(
                "Accounts to review",
                "Take back licences from accounts nobody uses",
                "Ask who has left and who is only away. Keep the mailbox and OneDrive of anybody who has left, then "
                "remove the licence. Fill the next request from these before you buy more.",
                short="Accounts to check",
                colour="red",
                worth=_worth("held"),
                noun="account",
                name="Account",
                under=("{Licences}",),
                when="Last sign-in",
                figure="Cost / month",
                group="Status",
            ),
            Block(
                "Waste by subscription",
                "Buy fewer at renewal",
                "Take the licences nobody has off each subscription when it renews.",
                short="Renewals",
                colour="amber",
                worth=_worth("unassigned"),
                noun="subscription",
                columns=("Licence", "Purchased", "Assigned", "Unassigned", "Price / month"),
                only=lambda row: bool(amount(row.get("Unassigned"))),
            ),
            Block(
                "Overlapping licences",
                "Remove licences somebody already has inside another",
                "Check the larger licence is active, then remove the smaller one.",
                short="Overlaps",
                colour="blue",
                noun="account",
                name="Account",
                under=("has {Has}", "already in {Already included in}"),
                figure="Cost / month",
            ),
        ),
        owner=_owner,
    ),
    "subscriptions": Paper(
        letter="It shows what licences you pay for, what they cost, who has them and when they renew or end.",
        answer=_subscriptions_answer,
        figures=(),
        where=Where(
            "Cost by department",
            "Department",
            plain=(("People with a paid licence", "People"), ("Cost / month", "Cost a month")),
            title="By department",
            most=12,
        ),
        beside=("Cost by department",),
        blocks=(
            Block(
                "Renewals and expiry",
                "Decide on these before they stop",
                "Ask who uses each one. Renew it or buy it under "
                f"[Billing]({LEARN}microsoft-365/commerce/renew-your-subscription), or save its data and let it end.",
                short="Lapsing",
                colour="red",
                noun="subscription",
                only=column_is("Status", *LAPSING),
                name="Licence",
                under=("{Status}, licences: {Licences}", "{What happens}"),
                when="Next renewal or end",
                ungrouped=True,
            ),
            Block(
                "Assignment problems",
                "Put these licence assignments right",
                "Each says what to do. Make the change to one account, and check that it still has its licence "
                "before you do the next.",
                short="Assignments",
                colour="amber",
                noun="account",
                name="Account",
                under=("{Licence}", "{What to do}"),
                group="Problem",
            ),
            Block(
                "Renewals and expiry",
                title="What renews, and when",
                how=f"You can [take licences off]({LEARN}microsoft-365/commerce/buy-licenses) in the 7 days after a "
                "renewal, and not before the next one. Check what's used a few weeks ahead.",
                short="Renewals",
                colour="blue",
                noun="subscription",
                only=lambda x: x.get("Status") not in LAPSING,
                name="Licence",
                under=("{Status}, licences: {Licences}", "since {Started}"),
                when="Next renewal or end",
                ungrouped=True,
            ),
            Block(
                "Subscriptions",
                title="What's bought, and what's left",
                how="At your prices. One in its grace period still works, so it's counted.",
                short="Bought",
                colour="blue",
                noun="licence",
                columns=("Licence", "Status", "Purchased", "Assigned", "Available", "Cost / month"),
                widths=(38, 14, 12, 12, 12, 12),
                ungrouped=True,
            ),
            Block(
                "Groups that assign licences",
                how="Adding somebody to one of these gives them the licence. Taking them out removes it.",
                short="By group",
                colour="slate",
                noun="group",
                name="Group",
                under=("{Licences it gives}", "{Membership}"),
                figure="People licensed through it",
                ungrouped=True,
            ),
            Block(
                "Who has which licence",
                title="Who has each licence",
                how="To see somebody's licences, or change them, open their name.",
                short="Who has what",
                colour="slate",
                noun="licence",
                name="Account",
                under=("through {Groups}",),
                group="Licence",
                most=400,
            ),
        ),
        owner=_subscriptions_owner,
    ),
    "licence-rightsizing": Paper(
        letter="It shows whether anybody could do the same work on a cheaper licence.",
        answer=_sizing_answer,
        blocks=(
            Block(
                MOVES,
                "Take back licences nobody used",
                "Ask whether they're away first. Keep the mailbox and files, then take the licence off. Use it for "
                "the next person who joins, or drop it at renewal.",
                short="Not used",
                colour="red",
                noun="person",
                only=column_is("Could move to", DROP),
                name="Person",
                under=("has {Has}", "{Why}"),
                figure="Saving / month",
                ungrouped=True,
            ),
            Block(
                MOVES,
                "Move these people to a cheaper licence",
                "Ask what they do once a quarter, because 30 days can miss it. [Give the new "
                f"licence]({LEARN}microsoft-365/admin/manage/assign-licenses-to-users) and take the old one away in "
                "the same step, so the mailbox never goes without.",
                short="Cheaper licence",
                colour="amber",
                noun="person",
                only=lambda x: x.get("Could move to") != DROP,
                name="Person",
                under=("from {Has} to {Could move to}", "{Why}"),
                figure="Saving / month",
                ungrouped=True,
            ),
            Block(
                "Licensed but not used",
                title="Services people have and don't use",
                how="This is for training, not for taking things away. Look for a service a whole team never opens.",
                short="Services not used",
                colour="slate",
                noun="person",
                name="Person",
                under=("doesn't use {Not used in the last 30 days}", "uses {Uses}"),
                ungrouped=True,
            ),
        ),
        owner=_sizing_owner,
    ),
    "licence-features": Paper(
        letter="It shows which of Microsoft's security and management tools your licences include.",
        answer=_features_answer,
        blocks=(
            Block(
                COVERS,
                title="What isn't covered",
                how="The reports named have less to show, or nothing, until a licence includes it.",
                short="Not covered",
                colour="amber",
                noun="feature",
                only=lambda x: not _yes(x),
                name="Feature",
                under=("{What it is}", "Reports: {Reports it unlocks}"),
                ungrouped=True,
            ),
            Block(
                COVERS,
                title="What's covered, and by which licence",
                how="The number is how many people have a licence that includes it.",
                short="Covered",
                colour="teal",
                noun="feature",
                only=_yes,
                name="Feature",
                under=("from {From these licences}", "{What it is}"),
                figure="People covered",
                ungrouped=True,
            ),
            Block(
                "What each licence includes",
                short="By licence",
                colour="blue",
                noun="licence",
                columns=("Licence", "Purchased", "Assigned", "Features it provides"),
                widths=(32, 10, 10, 48),
                ungrouped=True,
            ),
            Block(
                "What your licences leave out",
                title="Reports and checks that can't run",
                how="They're left out of the score and the reports. They aren't counted as a pass.",
                short="Can't run",
                colour="slate",
                noun="report or check",
                name="Report or check",
                under=("Kind",),
                group="Needs",
            ),
        ),
        owner=_features_owner,
    ),
    "licence-changes": Paper(
        letter="It shows how many licences you pay for, and who was given one or had one taken back.",
        answer=_changes_answer,
        blocks=(
            Block(
                CHANGED,
                title="Who was given a licence, and who lost one",
                how="Compare it with who has joined and left. When a licence comes off, Microsoft deletes that "
                "person's mailbox 30 days later.",
                short="Who",
                colour="blue",
                noun="change",
                ungrouped=True,
                most=160,
            ),
            Block(
                "Licences by month",
                title="Bought and assigned, month by month",
                short="By month",
                colour="slate",
                noun="line",
                ungrouped=True,
            ),
        ),
        owner=_changes_owner,
    ),
    "usage": Paper(
        letter="It shows how many people use the email, Teams, shared files and Office apps you pay for.",
        answer=_usage_answer,
        blocks=(
            Block(
                "Last active in each service",
                "Find out why these people use nothing",
                "Ask whether they've left, are away, or can't get in. Nothing was used in the last 30 days. Licence "
                "waste and Licence right-sizing say what their licences cost.",
                short="Use nothing",
                colour="red",
                noun="person",
                only=flagged,
                name="Person",
                under=("{Licences}", "last email {Last email}"),
                ungrouped=True,
            ),
            Block(
                "Last active in each service",
                title="When everybody else last used each service",
                how="Never means not in the time Microsoft reports on.",
                short="Last used",
                colour="blue",
                noun="person",
                only=lambda x: not flagged(x),
                columns=(
                    "Person",
                    "Last email",
                    "Last Teams",
                    "Last OneDrive",
                    "Last SharePoint",
                    "Last Office apps",
                    "Office apps on",
                ),
                widths=(30, 11, 11, 11, 12, 12, 13),
                ungrouped=True,
                most=400,
            ),
            Block(
                "Office apps by platform",
                title="Which Office apps, and on what",
                short="Office apps",
                colour="slate",
                noun="app",
                ungrouped=True,
            ),
            Block(
                "Office installs",
                title="Where Office is installed",
                short="Installs",
                colour="slate",
                noun="person",
                ungrouped=True,
            ),
        ),
        beside=("Usage by service", "Activity counts"),
        owner=_usage_owner,
    ),
    "copilot": Paper(
        letter="It shows who has Microsoft Copilot, who uses it, and who might get the most from it.",
        answer=_copilot_answer,
        figures=("Copilot actions, last 7 days", "Unused Copilot cost / month"),
        blocks=(
            Block(
                CHARGES,
                "Check whether extra charges are switched on",
                "Look where each line says, and set a spending limit there. The cost is the most it could be at "
                "Microsoft's standard limit, and not what has been spent.",
                short="Extra charges",
                colour="red",
                noun="licence",
                name="Licence",
                under=("{Why check}", "{Where to check}"),
                figure="Cost at the standard limit (US$)",
                ungrouped=True,
            ),
            Block(
                UNUSED,
                "Pass on the licences nobody uses",
                "Offer some help first. If they still don't use it, [move the "
                f"licence]({LEARN}microsoft-365/admin/manage/assign-licenses-to-users) to somebody in the last list, "
                "or drop it at renewal.",
                short="Not used",
                colour="amber",
                noun="person",
                name="Person",
                under=("{Why}", "last signed in {Last signed in}"),
                when="Last used Copilot",
                figure="Cost / month",
                ungrouped=True,
            ),
            Block(
                "People with Copilot",
                short="Who has it",
                colour="blue",
                noun="person",
                columns=(
                    "Person",
                    "Last used Copilot",
                    "Apps used, last 30 days",
                    "Copilot actions, last 7 days",
                    "Days used, last 7 days",
                ),
                widths=(30, 14, 30, 14, 12),
                ungrouped=True,
                most=160,
            ),
            Block(
                "Copilot in each app",
                short="By app",
                colour="blue",
                noun="app",
                name="App",
                under=("{Share of people with Copilot} of people with Copilot",),
                figure="People who used it",
                ungrouped=True,
            ),
            Block("Copilot licences", short="Licences", colour="slate", noun="licence", ungrouped=True),
            Block(
                NEXT,
                title="Who would get most from it",
                how="The busiest people without Copilot in the last 30 days. Ask them whether they'd use it.",
                short="Who's next",
                colour="teal",
                noun="person",
                columns=("Person", "Meetings", "Teams messages", "Emails sent", "Office apps used"),
                widths=(36, 12, 14, 12, 26),
                ungrouped=True,
            ),
        ),
        owner=_copilot_owner,
    ),
    "copilot-ready": Paper(
        letter="It shows what to put right before you switch Copilot on, such as files everybody can open.",
        answer=_ready_answer,
        blocks=(
            Block(
                SITES,
                "Close the sites that aren't for everybody",
                "Leave the ones meant for all staff, such as an intranet. For the rest, take Everyone out of the "
                "site's permissions, or make the team private. To buy time, [keep a site out of "
                f"Copilot]({LEARN}sharepoint/restricted-content-discovery) while you ask.",
                short="Open sites",
                colour="red",
                noun="site",
                name="Site",
                under=("{Why}", "the name suggests {Check first}", "owners: {Owners}"),
                when="Last activity",
                ungrouped=True,
            ),
            Block(
                FILES,
                "Take back files shared with everybody",
                "Open each one, choose Manage access, and remove the link or the group nobody needs. Then make new "
                "links work for named people by default, in the [SharePoint admin centre](sharepoint).",
                short="Shared files",
                colour="amber",
                noun="file or folder",
                name="{File or folder:name}",
                under=("{File or folder:folder}", "{Location}", "{How it's shared}", "the name suggests {Check first}"),
                when="Last modified",
                group="Copilot finds it",
            ),
            Block(
                OWNERLESS,
                "Give each of these sites an owner",
                "Add two people who work in it, [in the SharePoint admin "
                f"centre]({LEARN}sharepoint/manage-site-collection-administrators). Then ask them to look through it.",
                short="No owner",
                colour="blue",
                noun="site",
                name="Site",
                under=("{Type}", "admins: {Admins}", "the name suggests {Check first}"),
                ungrouped=True,
            ),
            Block(
                FIRST,
                "Decide what Copilot should never use",
                f"Agree three or four [labels]({LEARN}purview/create-sensitivity-labels) people will understand. Then "
                "add a [rule that keeps labelled files "
                f"out]({LEARN}purview/dlp-microsoft365-copilot-location-learn-about) of Copilot's answers, if the "
                "licences allow it.",
                short="Confidential files",
                colour="slate",
                noun="thing",
                only=lambda x: flagged(x) and x.get("What to check") in SECRET,
                name="What to check",
                under=("{Where it stands}", "{What to do}"),
                ungrouped=True,
            ),
            Block(
                FIRST,
                title="What's already in order, or couldn't be read",
                how="From the same checklist. The spreadsheet has all of it.",
                short="In order",
                colour="slate",
                noun="thing",
                only=lambda x: not flagged(x),
                name="What to check",
                under=("{Where it stands}", "{What to do}"),
                ungrouped=True,
            ),
        ),
        figures=("People with Copilot",),
        owner=_ready_owner,
    ),
    "phone-numbers": Paper(
        letter="It shows every phone number you have in Teams, who uses it, and which ones are spare.",
        answer=_numbers_answer,
        blocks=(
            Block(
                IDLE,
                "Take numbers back from accounts that are closed",
                "Ask whether customers still ring it. If they do, point it at a colleague or a menu. If they don't, "
                "remove it from the account in the [Teams admin "
                f"centre]({LEARN}microsoftteams/assign-change-or-remove-a-phone-number-for-a-user).",
                short="Closed accounts",
                colour="red",
                noun="number",
                only=lambda x: x.get("Why") != FREE,
                name="Number",
                under=("{Why}", "{Was used by}", "{Provided by}", "{Place}"),
                ungrouped=True,
            ),
            Block(
                NO_NUMBER,
                "Give these people a number, or take the licence back",
                "They pay for outside calls and can't make any. Use a spare number from the next list if they need "
                "one.",
                short="No number",
                colour="amber",
                noun="person",
                name="{Person}",
                under=("{Licence}",),
                figure="Cost / month",
                ungrouped=True,
            ),
            Block(
                IDLE,
                "Keep a few spare numbers, and give up the rest",
                "Check Teams phone calls first: people may still ring a number that belongs to nobody. A number you "
                f"[release]({LEARN}microsoftteams/manage-phone-numbers-landing-page) may not come back.",
                short="Spare numbers",
                colour="blue",
                noun="number",
                only=column_is("Why", FREE),
                name="Number",
                under=("{Provided by}", "{Place}"),
                ungrouped=True,
            ),
            Block(
                NUMBERS,
                title="Every number",
                short="Every number",
                colour="slate",
                noun="number",
                columns=("Number", "Used for", "Used by", "Provided by", "Place", "State"),
                widths=(14, 22, 28, 12, 14, 10),
                ungrouped=True,
                most=160,
            ),
        ),
        owner=_numbers_owner,
    ),
    "phone-calls": Paper(
        letter="It shows how many calls your people make to outside numbers, and what Microsoft charges for them.",
        answer=_calls_answer,
        chart=False,
        blocks=(
            Block(
                RUNG,
                "Answer the numbers people still ring",
                f"Point each one at [a menu or a message]({LEARN}microsoftteams/aa-cq-setup-auto-attendant), or give "
                "it to somebody. Until then, whoever rings gets nothing.",
                short="Still rung",
                colour="red",
                noun="number",
                name="Number",
                under=("{Provided by}",),
                figure="Calls",
                ungrouped=True,
            ),
            Block(
                SILENT,
                "Ask whether these numbers are still needed",
                "Some are kept on purpose, such as a lift, an alarm or a fax. If one isn't needed, take it back in "
                f"the [Teams admin centre]({LEARN}microsoftteams/assign-change-or-remove-a-phone-number-for-a-user) "
                "and give it to the next person who joins.",
                short="No calls",
                colour="amber",
                noun="number",
                name="Number",
                under=("{Used by}", "{Used for}", "{Provided by}"),
                ungrouped=True,
            ),
            Block(
                "Month by month",
                short="By month",
                colour="blue",
                noun="month",
                columns=("Month", "Calls made", "Calls received", "Minutes", "Calls abroad", "Cost"),
                widths=(30, 14, 14, 14, 14, 14),
                ungrouped=True,
            ),
            Block(
                CALLERS,
                title="Who made the calls",
                how="If the cost is a surprise, [limit who can ring "
                f"abroad]({LEARN}microsoftteams/outbound-calling-restriction-policies) for one person or for "
                "everybody.",
                short="Who rang",
                colour="blue",
                noun="person",
                ungrouped=True,
            ),
            Block(COUNTRIES, short="Where to", colour="slate", noun="country", ungrouped=True),
            Block("How calls were carried", short="Carriers", colour="slate", noun="carrier", ungrouped=True),
        ),
        owner=_calls_owner,
    ),
}
