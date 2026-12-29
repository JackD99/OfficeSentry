"""The PDFs of pages that aren't reports (``reports/documents.py``), and of one person, computer, mailbox, group or
site (``as_report`` on their pages)."""

from __future__ import annotations

from collections.abc import Callable

from ...text import listed, plural
from .. import cover_pictures_access as drawn
from .. import cover_pictures_people as people_drawn
from .model import Answer, Ask, Bit, Block, Owner, Paper, Read, Story, Table, counted, number

SERIOUS = ("critical", "high")
SEVERITIES = (*SERIOUS, "medium", "low")


def _changes_owner(r: Read) -> Owner | None:
    tc = r.facts["changes"]
    figures = [(r.said(t.label), t.label, t.foot) for t in r.report.highlights]
    if not tc.has_baseline:
        return Owner(Story("Nothing to compare yet", r.report.notice or r.report.description), "", [], figures)
    new, fixed, matter = len(tc.new_findings), len(tc.fixed_findings), tc.key_changes
    severe = sum(f["severity"] in SERIOUS for f in tc.new_findings)
    text, headline = [], f"{plural(tc.total, 'change')} found" if tc.total else "Nothing changed"
    if tc.findings_shown and (new or fixed):
        headline = f"{new:,} new, {fixed:,} fixed"
        text.append(
            f"{counted(new, 'new problem')} came up in this time, and {number(fixed).lower() if fixed < 10 else fixed} "
            f"{'was' if fixed == 1 else 'were'} put right."
            + (f" {number(severe)} of the new ones {'is' if severe == 1 else 'are'} serious." if severe else "")
        )
    better = [f.label for f in tc.figures if f.trend == "better"]
    worse = [f.label for f in tc.figures if f.trend == "worse"]
    if better:
        text.append(f"Getting better: {listed(better)}.")
    if worse:
        text.append(f"Getting worse: {listed(worse)}. We'd look at {'this' if len(worse) == 1 else 'these'} first.")
    if matter:
        areas = list(dict.fromkeys(c.area for c in matter))
        text.append(
            f"{counted(len(matter), 'change')} we'd want you to know about, in {listed(areas[:3])}"
            f"{' and more' if len(areas) > 3 else ''}. Tell us about any you don't recognise."
        )
    moved = [f for f in tc.figures if f.delta]
    rows = [tuple(x[c] for c in x if c != "flag") for x in r.rows("Key figures")]
    rows = [row for row, f in zip(rows, tc.figures, strict=True) if f in moved]
    table = Table("What moved", r.section("Key figures").columns, rows, "{shown} of {all}.") if rows else None
    of = new + fixed
    done = round(min(of, 24) * fixed / of) if of else 0
    picture = (lambda ink: drawn.checklist(ink, min(of, 24), done)) if of else None
    return Owner(
        Story(headline, r.report.description, picture, r.report.title),
        "",
        text,
        figures,
        [],
        [],
        table,
    )


def _changes_answer(r: Read) -> Answer | None:
    """Every new finding, by how serious it is."""
    rows = r.rows("New findings")
    bits = [Bit(k.capitalize(), f"{n:,}", n, TONES[k]) for k in SEVERITIES if (n := sum(x["flag"] == k for x in rows))]
    said = ("New findings",)
    return Answer(f"{len(rows):,} new", "findings since the date it starts from.", bits, said) if rows else None


def _timeline_owner(r: Read) -> Owner | None:
    tl = r.facts["timeline"]
    figures = [(r.said(t.label), t.label, t.foot) for t in r.report.highlights]
    if tl.empty:
        return None
    score = next((m for m in tl.measures if m.delta), None)
    headline = f"{tl.total:,} things happened" if tl.total != 1 else "One thing happened"
    if score:
        way = "up" if score.delta > 0 else "down"
        headline = f"{score.label} {way} {abs(score.delta):g}{' points' if score.unit else ''}"
    text = [f"{m.label}: {', '.join(m.summary)}." for m in tl.months[:4] if m.summary]
    return Owner(Story(headline, r.report.description, None, "Month by month"), "", text, figures)


def _everyone_owner(r: Read) -> Owner | None:
    first = r.rows("People to look at first")
    figures = [(r.said(t.label), t.label, t.foot) for t in r.report.highlights if len(r.said(t.label)) <= 22][:4]
    n, everyone = len(first), len(r.rows("Everyone"))
    if r.section("People to look at first") is None:
        return None
    if not n:
        return Owner(
            Story("Nobody stands out", r.report.description, None, "Everybody with an account"), "", [], figures
        )
    rows = [(str(x["Name"]), str(x["Why first"])) for x in first]
    deck = f"{counted(n, 'account')} {'has' if n == 1 else 'have'} something to look at."
    picture = lambda ink: people_drawn.people(ink, everyone, n)  # noqa: E731
    return Owner(
        Story(f"{plural(n, 'person', 'people')} to look at first", deck, picture, "Who to look at first"),
        "",
        [],
        figures,
        [],
        [],
        Table("Who, and why", ("Name", "Why"), rows, "{shown} of {all}, the most serious first.", 12),
    )


def _one_owner(r: Read) -> Owner | None:
    """One person, computer, mailbox, group or site: what needs doing about it."""
    todo = r.rows("Needs attention")
    figures = [(r.said(t.label), t.label, t.foot) for t in r.report.highlights if len(r.said(t.label)) <= 22][:4]
    n = len(todo)
    if not n:
        empty = r.section("Needs attention").empty
        return Owner(Story(r.report.title, empty, None, "What we looked at"), "", [], figures)
    worst = sum(x["flag"] in SERIOUS for x in todo)
    deck = f"{counted(n, 'thing')} {'needs' if n == 1 else 'need'} attention" + (
        f", and {number(worst).lower()} {'is' if worst == 1 else 'are'} serious." if worst and n > 1 else "."
    )
    asks = [Ask(str(x["What"]).split(". ")[0].rstrip("."), ". ".join(str(x["What"]).split(". ")[1:])) for x in todo[:3]]
    rest = [(str(x["What"]), str(x["Area"])) for x in todo[3:]]
    table = Table("Also on the list", ("What", "Area"), rest, "{shown} of {all}.", 4) if rest else None
    return Owner(
        Story(r.report.title, deck, None, "How things stand"), "", [], figures, [], asks, table, "", "What we found"
    )


def _clients_answer(r: Read) -> Answer | None:
    n, of = r.count("Clients to review"), r.count("Clients")
    return Answer(f"{n:,} of {of:,}", "clients to review.", said=("Clients to review", "Clients")) if n else None


def _clients_owner(r: Read) -> Owner | None:
    n, of = r.count("Clients to review"), r.count("Clients")
    figures = [(r.said(t.label), t.label, t.foot) for t in r.report.highlights]
    section = r.section("Clients")
    rows = [
        tuple(str(x[c]) for c in section.columns[:4]) for x in sorted(r.rows("Clients"), key=lambda x: not x["flag"])
    ]
    headline = f"{plural(n, 'client')} to review" if n else "No clients to review"
    table = Table("Who to look at first", section.columns[:4], rows, "{shown} of {all}.", 14) if rows else None
    picture = lambda ink: drawn.windows(ink, of, n)  # noqa: E731
    return Owner(Story(headline, r.report.description, picture, r.report.title), "", [], figures, [], [], table)


def _all_changes_owner(r: Read) -> Owner | None:
    t = r.facts["totals"]
    figures = [(r.said(x.label), x.label, x.foot) for x in r.report.highlights]
    rows = [(x["Client"], str(x["New"]), str(x["Critical or high"]), str(x["Fixed"])) for x in r.rows("Clients")]
    table = Table("By client", ("Client", "New", "Critical or high", "Fixed"), rows, "{shown} of {all}.", 14)
    return Owner(
        Story(f"{t['new']:,} new, {t['fixed']:,} fixed", r.report.description, None, r.report.title),
        "",
        [],
        figures,
        [],
        [],
        table if rows else None,
    )


def _work_owner(r: Read) -> Owner | None:
    work = r.facts["work"]
    figures = [(r.said(t.label), t.label, t.foot) for t in r.report.highlights]
    fixed, clients = work.fixed, len(work.worked)
    if not work.worked:
        return Owner(Story("Nothing fixed yet", r.report.description), "", [], figures)
    deck = f"We put right {plural(fixed, 'security problem')} for {plural(clients, 'client')} from {work.label}."
    if work.so_far:
        deck = f"{deck[:-1]} so far."
    text = []
    if work.severe:
        text.append(f"{work.severe:,} of them {'was' if work.severe == 1 else 'were'} critical or high.")
    if work.accepted:
        said = "risk was" if work.accepted == 1 else "risks were"
        text.append(f"{number(work.accepted)} {said} talked through and accepted by the client instead.")
    rows = [(x["Check"], str(x["Fixed"]), str(x["Clients"])) for x in r.rows("What was fixed")]
    table = Table("What was fixed", ("Problem", "Fixed", "Clients"), rows, "{shown} of {all}.", 12) if rows else None
    lit = min(fixed, 24)
    return Owner(
        Story(f"{plural(fixed, 'problem')} fixed", deck, lambda ink: drawn.checklist(ink, lit, lit), r.report.title),
        "",
        text,
        figures,
        [],
        [],
        table,
    )


ATTENTION = Block(
    "Needs attention",
    "Put these right",
    "The most serious first.",
    noun="thing",
    name="What",
    under=("Area",),
    ungrouped=True,
)

LATELY = Block("What happened lately")
DETAILS = Block("Details", name="Detail", under=("Value",), group="Part", most=300, facts=True)


TONES = {"ok": "teal", "low": "blue", "medium": "amber", "high": "red", "critical": "critical", "none": "slate"}


def _to_do(r: Read) -> Answer | None:
    """How many things need attention: every row of that list, as its figure counts them."""
    rows = r.rows("Needs attention")
    if not rows:
        return None
    bits = [
        Bit(words, f"{n:,}", n, TONES[key])
        for key, words in (("critical", "Critical"), ("high", "High"), ("medium", "Medium"), ("low", "Low"))
        if (n := sum(row["flag"] == key for row in rows))
    ]
    if rest := len(rows) - sum(b.amount for b in bits):
        bits.append(Bit("To know about", f"{rest:,}", rest, "slate"))
    return Answer(f"{len(rows):,} to look at", "The most serious first.", bits)


def _everyone_answer(r: Read) -> Answer | None:
    mfa = r.facts["mfa"]
    asked = sum(n for _, n, _ in mfa)
    if not asked:
        return None
    bits = [Bit(words, f"{n:,}", n, TONES.get(tone, "slate")) for words, n, tone in mfa if n]
    safe = sum(n for _, n, tone in mfa if tone == "ok")
    return Answer(f"{safe:,} of {asked:,}", "members who can sign in are protected by MFA.", bits)


def _one(about: str) -> Paper:
    return Paper(
        letter=f"It shows what we know about {about}, and what needs attention.",
        answer=_to_do,
        blocks=(ATTENTION, LATELY, DETAILS),
        owner=_one_owner,
    )


# When something falls due (upcoming.py's own words), what to do about it, and its colour.
DUE = (
    ("Act now", "Do these today", "It has stopped working, or stops by tomorrow.", "critical"),
    ("This week", "Do these this week", "Due in the next 7 days.", "red"),
    ("This month", "Plan these this month", "Due in the next 30 days.", "amber"),
    ("Later", "Know these are coming", "Due after that, in the next 90 days.", "blue"),
    ("No date", "Fit these in", "Nothing stops if they wait.", "slate"),
)


def _coming_answer(r: Read) -> Answer | None:
    rows = r.rows("Coming up")
    bits = [Bit(w, f"{n:,}", n, tone) for w, _, _, tone in DUE if (n := sum(x["When"] == w for x in rows))]
    said = tuple(w for w, *_ in DUE)
    return Answer(f"{len(rows):,} coming up", "in the next 90 days, the soonest first.", bits, said) if rows else None


def _coming_owner(r: Read) -> Owner | None:
    rows = r.rows("Coming up")
    if not rows:
        return Owner(Story("Nothing due", "Nothing needs doing in the next 90 days."), "", [], [])
    figures = [(f"{n:,}", w, how) for w, _, how, _ in DUE if (n := sum(x["When"] == w for x in rows))][:4]
    soon = sum(x["When"] in ("Act now", "This week") for x in rows)
    headline = f"{plural(soon, 'thing')} due this week" if soon else f"{plural(len(rows), 'thing')} coming up"
    deck = f"{plural(len(rows), 'thing')} across our clients will need doing in the next 90 days."
    listing = [(str(x["Due"]) or "No date", str(x["Client"]), str(x["What"])) for x in rows]
    table = Table("Soonest first", ("Due", "Client", "What"), listing, "{shown} of {all}.", 14)
    return Owner(Story(headline, deck, None, "What's coming up"), "", [], figures, [], [], table)


def _due(window: str) -> Callable[[dict], bool]:
    return lambda row: row["When"] == window


PAPERS = {
    "upcoming": Paper(
        letter="It shows what needs doing for our clients in the next 90 days, the soonest first.",
        answer=_coming_answer,
        owner=_coming_owner,
        blocks=tuple(
            Block(
                "Coming up",
                do,
                how,
                short=window,
                colour=colour,
                noun="thing",
                name="What",
                under=("Client", "Type", "Details", "With: {With}"),
                when="Due",
                ungrouped=True,
                only=_due(window),
                most=100,
            )
            for window, do, how, colour in DUE
        ),
    ),
    "changes": Paper(
        letter="It shows what is different in your Microsoft 365 since the date it starts from: new problems, what was "
        "put right, and changes to know about.",
        answer=_changes_answer,
        owner=_changes_owner,
        blocks=(
            Block(
                "New findings",
                "Look at what's new",
                "The most serious first. Each has its steps in the monthly review.",
                short="New",
                noun="finding",
                name="What",
                under=("Detail",),
                when="First seen",
                group="Check",
                most=120,
                each=6,
            ),
            Block(
                "Key changes",
                title="Changes that matter most",
                name="What",
                under=("{Change}: {Detail}",),
                group="Area",
            ),
            Block("Key figures", columns=(), title="Figures then and now"),
            Block(
                "Fixed findings", title="Put right", name="What", under=("How",), when="Fixed on", group="Check", each=8
            ),
            Block(
                "Changes in each report",
                name="What",
                under=("{Change}: {Detail}",),
                group="Report",
                each=5,
                most=90,
            ),
        ),
    ),
    "timeline": Paper(
        letter="It shows what happened in your Microsoft 365 month by month, and how the main figures moved.",
        owner=_timeline_owner,
        blocks=(
            Block("Month by month", columns=("Month", "What it came to"), widths=(18, 82)),
            Block(
                "What happened", name="What", under=("Kind", "Detail"), when="Date", group="Month", most=240, each=60
            ),
        ),
    ),
    "everyone": Paper(
        letter="It shows everybody with an account in your Microsoft 365, and who needs attention first.",
        answer=_everyone_answer,
        owner=_everyone_owner,
        blocks=(
            Block(
                "People to look at first",
                "Look at these people first",
                "What to do about each reason is in the next list.",
                short="Look first",
                noun="person",
                name="Name",
                under=("Sign-in name", "What stands out"),
                group="Why first",
            ),
            Block("What to do about each reason", columns=("Reason", "People", "What to do"), widths=(28, 8, 64)),
            Block(
                "Everyone",
                title="Every account",
                columns=(
                    *(
                        "Name",
                        "Sign-in name",
                        "Department",
                        "Sign-in",
                        "Last sign-in",
                        "MFA",
                        "Admin roles",
                        "Licences",
                    ),
                    *("Licences / month", "Devices"),
                ),
                widths=(11, 16, 9, 6, 9, 8, 12, 17, 7, 5),
                every=True,
                ungrouped=True,
                most=400,
            ),
        ),
    ),
    "user": _one("one person's account"),
    "device": _one("one computer"),
    "mailbox": _one("one mailbox"),
    "group": _one("one group"),
    "site": _one("one site"),
    "rollup": Paper(
        letter="It shows how our clients compare, and which to look at first.",
        answer=_clients_answer,
        owner=_clients_owner,
        blocks=(Block("Clients", ungrouped=True, every=True, most=300),),
    ),
    "all-changes": Paper(
        letter="It shows what changed at every client, and who to look at first.",
        owner=_all_changes_owner,
        blocks=(Block("Clients", ungrouped=True, every=True, most=300, widths=(14, 8, 6, 9, 6, 11, 11, 35)),),
    ),
    "our-work": Paper(letter="It shows what we put right for our clients this quarter.", owner=_work_owner),
}
