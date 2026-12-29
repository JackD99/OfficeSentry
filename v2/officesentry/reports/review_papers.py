"""The monthly review's two PDFs, from the review itself (``monthly_review.Report``) and what the MSP added to the month
(``month_end.report_context``): ``owner`` for the Summary, and ``detailed``, where each check that needs attention is a
job. What the MSP left out of the client's copy stays out of both.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from .. import coverage, first_reports
from ..checks.base import SEVERITY_RANK
from ..formatting import date_text, money
from ..text import listed, plural, subject_label
from . import paper_names, review_words, stories, summary
from .charts import line_chart
from .detailed import Detailed, Grid, Group, Piece, Row, Shaded, Sheet, shade
from .paper_links import Links
from .papers.model import Answer, Ask, Bit, Owner, Table, counted, number
from .views import shares

BANDS = (  # severity, heading, for the links at the top, colour, findings to print of each check
    ("critical", "Fix now", "Fix now", "critical", 40),
    ("high", "Fix next", "Fix next", "red", 12),
    ("medium", "Then these", "Then these", "amber", 5),
    ("low", "When there's time", "Later", "blue", 4),
)
SERIOUS = ("critical", "high")
CHART = (400, 118)  # as wide as half a page once printed, so its words are as large as the text
AREAS = {  # grades.PARTS, for somebody who doesn't work in IT
    "admins": "who has administrator rights",
    "accounts": "how people sign in",
    "mail": "your email",
    "devices": "your computers",
    "sharing": "what's shared outside",
}
FOR_OWNER = {  # the key figures that mean something to them, in their words
    "secure_score.pct": "Microsoft's own security score",
    "mfa.registered_pct": "of people have a second sign-in step",
    "waste": "a month on licences nobody uses",
}
WHOLE = {"tenant", "organisation", "whole organisation"}


@dataclass
class Month:
    """The month, as both PDFs read it."""

    report: object
    me: dict | None
    msp: str
    es: summary.ExecSummary = field(init=False)
    off: list = field(init=False)
    asked: summary.Decisions = field(init=False)
    apart: bool = field(init=False)

    def __post_init__(self):
        me = self.me or {}
        self.es = summary.monthly(self.report)
        self.off = list(me.get("hidden") or [])
        actions = me.get("actions") or []
        fixes = summary.fix_first(self.report, actions)
        self.asked = fixes or summary.decisions(self.report, actions, waiting=bool(me.get("waiting")))
        self.apart = bool(fixes)  # what the MSP recommends follows what's serious, under a heading of its own
        self.since = date_text(self.report.period_start) if self.report.period_start else ""

    def on(self, part: str) -> bool:
        return f"part:{part}" not in self.off

    @property
    def lead(self) -> list:
        return self.asked.lead if self.on("next") else []

    @property
    def ours(self) -> list:
        """What the MSP recommends besides, when ``lead`` is what's serious: as many as it opens with."""
        return self.asked.rest[: summary.LEAD] if self.apart and self.on("next") else []

    @property
    def ours_heading(self) -> str:
        return summary.ASKED if any(d.status == "waiting" for d in self.ours) else "What else we recommend"

    @property
    def deciding(self) -> int:
        """How many of those are waiting on the client."""
        if self.apart:
            return sum(d.status == "waiting" for d in [*self.lead, *self.ours])
        return len(self.lead) if self.asked.heading == summary.ASKED else 0

    def failed(self, key: str) -> bool:
        return any(r.key == key for r in self.report.failing)

    @property
    def done(self) -> list[str]:
        """What the MSP recommended and has finished, by title."""
        return [a["title"] for a in (self.me or {}).get("actions") or [] if a["status"] == "done"] if self.did else []

    @property
    def did(self) -> bool:
        return self.on("did")

    @property
    def fixed(self) -> list:
        return self.report.fixed if self.did else []

    @property
    def promised(self):
        """The client against its standard (``our_standard.InReview``), when its review is to say so."""
        held_to = self.report.standard if self.on("standard") else None
        return held_to if held_to and held_to.items else None

    @property
    def since_first(self):
        """What has changed since the client's first report, in its second (``first_reports.progress``)."""
        return first_reports.progress(self.report, (self.me or {}).get("actions") or []) if self.did else None

    @property
    def charts(self) -> list[tuple[str, tuple[str, str] | None, str, str]]:
        """(title, legend, drawing, what it counts), each small enough for two to fit side by side."""
        out, report = [], self.report
        if self.on("month_chart") and (drawn := report.months_columns(width=CHART[0], height=CHART[1])):
            known = [m for m in report.months if m.found is not None]
            said = (
                f"{sum(m.found for m in known):,} found and {sum(m.fixed for m in known):,} fixed since "
                f"{known[0].month:%B %Y}. Those that came back count as found."
            )
            out.append(("Problems found and fixed each month", ("Found", "Fixed"), drawn, said))
        score = line_chart(report.secure_score, label="Secure Score over time", width=CHART[0], height=CHART[1])
        if self.on("secure_score") and score:
            said = "Microsoft's own mark for how safely things are set up. Higher is better."
            out.append(("Microsoft Secure Score", None, score, said))
        return out

    @property
    def commentary(self) -> list[str]:
        said = (self.me or {}).get("commentary") or ""
        return [p.strip() for p in said.split("\n\n") if p.strip()]

    def kpis(self, names: dict | None = None) -> list[tuple[str, str, str]]:
        """(value, label, what it was) for the key figures that have a value."""
        if not self.on("kpis"):
            return []
        out = []
        for k in self.report.kpis:
            if k.value is None or (names and k.key not in names):
                continue
            was = f"{self._said(k, k.previous)} on {self.since}" if k.delta else "The same" if k.unchanged else ""
            if k.key == "mfa.registered_pct" and k.note:  # monthly_review._mfa_note; the MFA report says who and why
                was = ". ".join(x for x in (was, f"{k.note.split(' without ')[0]} can't be counted") if x)
            out.append((self._said(k, k.value), names[k.key] if names else k.label, was))
        return out

    def _said(self, k, value) -> str:
        return money(value, self.report.currency, 2) if k.unit == "currency" else f"{value:g}{k.unit}"


# -- Summary --------------------------------------------------------------------------------------------------------


def owner(report, me: dict | None, msp: str) -> Owner:
    month = Month(report, me, msp)
    es, failing = month.es, report.failing
    story = stories.review(report, month.asked if month.lead else None, es.verdict)
    serious = [r for r in failing if r.severity in SERIOUS]
    text = [*month.commentary]
    if month.on("summary") and len("".join(text)) < 700:
        text += _so_far(month, serious)
    found = {r.key: r for r in failing}
    asks = [Ask(d.title, _why(d, found.get(d.check)), d.request) for d in month.lead]
    wanted = {d.check for d in month.lead}
    left = [r for r in (serious or failing) if r.key not in wanted]
    table = Table(
        "Also on the list",
        ("What we found", "How many"),
        [(plainly(r), how_many(r) or "–") for r in left],
        "{shown} of {all}. The detailed report has them all.",
        most=8,
    )
    counts = [
        ("to fix first", len(serious), "red"),
        ("smaller things", len(failing) - len(serious), "amber"),
        ("checks passed", len(report.passing), "teal"),
    ]
    whole = sum(n for _, n, _ in counts) if month.on("breakdown") else 0
    feet = [(f"Grade {es.verdict.grade}", es.verdict.label)] if es.verdict.grade else []
    if serious and whole:
        feet.append((f"{len(serious)} to fix first", f"and {plural(len(failing) - len(serious), 'smaller thing')}"))
    elif whole:
        feet.append((f"{len(report.passing)} checks passed", f"{len(failing)} to look at"))
    asked = month.asked.heading == summary.ASKED and not month.asked.from_msp
    if month.apart and month.deciding:
        feet.append((f"{number(month.deciding)} to decide", "What we need from you"))
    elif asks:
        in_order = all(d.severity for d in month.lead)  # what somebody typed is in the order they chose
        foot = "In order, the most serious first" if in_order else "What we recommend"
        feet.append((f"{number(len(asks))} to {'decide' if asked else 'do next'}", foot))
    many = f"{number(len(asks))} {'thing' if len(asks) == 1 else 'things'}" if asks else "Nothing"
    return Owner(
        story,
        es.verdict.headline if story.deck != es.verdict.headline else es.verdict.left_out,
        text,
        [k for k in month.kpis(FOR_OWNER)],
        [(label, str(n), n / whole, c) for label, n, c in counts if n] if whole else [],
        asks,
        table if left else None,
        asking=f"{many} to decide" if asked else month.asked.heading,
        asking_for=month.asked.intro,
        feet=feet,
        lists=[x for x in (_did(month), _owed(month)) if x],
        then=(month.ours_heading, [Ask(d.title, d.found, d.request) for d in month.ours]) if month.ours else None,
        typed=len(month.commentary),
    )


@dataclass
class Suggestion:
    """One thing the review suggests, for a client's page: the Summary's words (``Ask``) with what goes beside them."""

    ask: Ask
    decision: summary.Decision
    terms: list[tuple[str, str]]  # who does it, what's needed from the client and what it costs


@dataclass
class Page:
    """The top of the review as a client reads it on a screen: the Summary PDF's own text (``owner``), in the order a
    page is read."""

    paper: Owner
    found: list[str]  # how things stand
    better: list[str]
    did: tuple[str, list[str], str] | None
    owed: tuple[str, list[str], str] | None
    first: list[Suggestion]
    then: list[Suggestion]
    then_heading: str
    month: Month

    @property
    def bar(self) -> list[tuple[str, int, str]]:
        """``Owner.blocks`` for a bar on a page: (label, how many, colour)."""
        tones = {"red": "high", "amber": "medium", "teal": "ok"}
        return [(label, int(value), tones[colour]) for label, value, _, colour in self.paper.blocks]


def page(report, me: dict | None, msp: str, names: dict[str, str]) -> Page:
    """``names``: the client's people by address (``paper_names.of``), as the Summary has them."""
    month = Month(report, me, msp)
    made = paper_names.say(owner(report, me, msp), names)
    serious = [r for r in report.failing if r.severity in SERIOUS]
    beside = lambda asks, ds: [Suggestion(a, d, summary.terms(d, msp)) for a, d in zip(asks, ds, strict=True)]  # noqa: E731
    # The Summary has room for these only in a month that opens with what's serious. The Detailed one lists them all.
    first = month.asked.heading == summary.FIRST_STEPS
    next_ones = month.ours or (month.asked.rest[: summary.LEAD] if month.on("next") else [])
    after = made.then[1] if made.then else [Ask(d.title, d.found, d.request) for d in next_ones]
    return Page(
        made,
        [*_open(month, serious), *_costs(month)] if month.on("summary") else [],
        _better(month) if month.on("summary") else [],
        _did(month),
        _owed(month),
        beside(made.asks, month.lead),
        beside(after, next_ones),
        month.ours_heading if month.ours else summary.PLANNED if first else summary.RECOMMENDED,
        month,
    )


def _did(month: Month) -> tuple[str, list[str], str] | None:
    """What was done this month, in up to four lines. A problem that has gone doesn't say who put it right, so without
    work of the MSP's own the heading doesn't either."""
    lines = [f"{title.rstrip('.')}." for title in month.done]
    for g in month.fixed:
        words = review_words.CHECKS.get(g.key)
        left = f", {g.still_open:,} still to do" if g.still_open else ""
        lines.append(f"{words.owner if words else g.title}: {len(g.subjects):,} put right{left}.")
    if not lines:
        return None
    more = len(lines) - 4
    title = "What we did this month" if month.done else "Put right this month"
    return title, lines[:4], f"And {more:,} more, in the detailed report." if more > 0 else ""


def _owed(month: Month) -> tuple[str, list[str], str] | None:
    """What the MSP promised and hasn't finished."""
    missing = month.promised.having("missing") if month.promised else []
    if not missing:
        return None
    more = len(missing) - 4
    words = [review_words.CHECKS.get(i.key) for i in missing[:4]]
    lines = [f"{(w.owner if w else i.title).rstrip('.')}." for w, i in zip(words, missing, strict=False)]
    return "Promised, and not right yet", lines, f"And {more:,} more, in the detailed report." if more > 0 else ""


def plainly(r) -> str:
    words = review_words.CHECKS.get(r.key)
    return words.owner if words else r.name


def how_many(r) -> str:
    """How many things a check found, in the owner's words; "" when it's one setting for everybody."""
    named = [f for f in r.findings if f.subject.lower() not in WHOLE]
    words = review_words.CHECKS.get(r.key)
    return plural(len(named), words.unit) if words and words.unit and named else ""


def _why(d, r) -> str:
    """Why it matters, with what was found in the owner's words. What an MSP wrote stays as it is."""
    if r is None or r.key not in review_words.CHECKS:
        return " ".join(x for x in (d.found, d.matters) if x)
    many = how_many(r)
    return " ".join(x for x in (f"{plainly(r)}{f': {many}' if many else ''}.", d.matters) if x)


def _so_far(month: Month, serious: list) -> list[str]:
    """What got better, what's left and what it costs, in that order: a paragraph each, for those there are."""
    out = _better(month) + _open(month, serious)
    if n := month.deciding:
        out.append(f"{number(n)} {'needs' if n == 1 else 'need'} a decision from you, on the next page.")
    return out + _costs(month)


def _better(month: Month) -> list[str]:
    """What has got better since the client's first report and since the start of the period."""
    report, out = month.report, []
    better = []
    if first := month.since_first:
        out.append(f"Since your first report, on {_day(first.since)}: {first.headline[0].lower()}{first.headline[1:]}")
    if month.on("did") and report.fixed:
        n = sum(len(g.subjects) for g in report.fixed)
        better.append(f"{plural(n, 'problem')} {'was' if n == 1 else 'were'} put right")
    if month.on("kpis"):
        for key, words in (
            ("secure_score.pct", "Microsoft's own security score"),
            ("mfa.registered_pct", "the share of people with a second sign-in step"),
        ):
            k = next((k for k in report.kpis if k.key == key and k.delta), None)
            if k:
                better.append(f"{words} {'rose' if k.delta > 0 else 'fell'} from {k.previous:g}% to {k.value:g}%")
    if better:
        said = better[0] if len(better) == 1 else f"{', '.join(better[:-1])} and {better[-1]}"
        out.append(f"Since {month.since}, {said}.")
    return out


def _open(month: Month, serious: list) -> list[str]:
    """How much is still open, and what it's about. A copy that leaves something out counts only what's in it, never
    says that nothing serious is open, and names no area for what was left out."""
    report, out = month.report, []
    here = " in this report" if report.withheld else ""
    if serious:
        areas, keys = [], {r.key for r in serious}
        for p in report.graded.parts if report.graded else []:
            if any(x.key in keys for x in p.pulls) and p.key in AREAS:
                areas.append(AREAS[p.key])
        about = (
            f" They're about {', '.join(areas[:-1]) + ' and ' + areas[-1] if len(areas) > 1 else areas[0]}."
            if areas
            else ""
        )
        one = len(serious) == 1
        out.append(
            f"{number(len(serious))} serious {'problem' if one else 'problems'}{here}"
            f" {'is' if one else 'are'} still open." + ("" if one else about)
        )
    elif report.failing:
        less = counted(len(report.failing), "smaller thing")
        out.append(
            f"{less}{here} could be tidied up." if here else f"Nothing serious is open. {less} could be tidied up."
        )
    return out


def _costs(month: Month) -> list[str]:
    report, out = month.report, []
    waste = report.licences.monthly_waste if report.licences and month.on("licences") else None
    if waste:
        out.append(f"About {money(waste, report.currency, 2)} a month goes on licences nobody uses.")
    if report.unavailable and month.on("not_checked") and report.never_read:
        out.append("Nothing has been read from your Microsoft 365 yet, so there's nothing to say about it.")
    return out


# -- Detailed -------------------------------------------------------------------------------------------------------


def detailed(report, me: dict | None, msp: str, links: Links) -> tuple[Detailed, Month]:
    month, made = Month(report, me, msp), Detailed()
    failing = report.failing
    bits, shown = [], month.on("breakdown")
    for severity, _, _, colour, _ in BANDS if shown else ():
        if n := sum(1 for r in failing if r.severity == severity):
            bits.append(Bit(severity.capitalize(), str(n), n, colour))
    if report.passing and shown:
        bits.append(Bit("Passed", str(len(report.passing)), len(report.passing), "teal"))
    if bits:
        grade = month.es.verdict.grade
        said = f"{len(failing)} to fix"
        made.answer = Answer(f"Grade {grade}, {said}" if grade else said, "", bits)
    for n, (severity, title, short, colour, most) in enumerate(BANDS):
        checks = [r for r in failing if (r.severity or "low") == severity]
        if severity == "low":
            checks += [r for r in failing if r.severity not in SEVERITY_RANK or r.severity == "info"]
        if checks:
            made.jobs.append(_band(f"b{n}", checks, title, short, colour, most, links, month))
    made.grid = _areas(report, month) if shown else None
    ours = (_work(month), _promises(month), _first(month), _planned(month))
    made.sheets = [s for s in (*ours, _changed(month, links), _licences(month), *_plain(month)) if s]
    return made, month


def _band(key: str, checks: list, title: str, short: str, colour: str, most: int, links: Links, month: Month) -> Sheet:
    made = Sheet(key, title, title, short, [], len(checks), colour, True, count=plural(len(checks), "check"))
    owners = _who_has_it(month)
    for r in checks:
        named = [f for f in r.findings if f.subject.lower() not in WHOLE]
        details = {f.detail for f in named}
        once = named[0].detail if len(named) > 2 and len(details) == 1 else ""
        rows = [
            Row(f.severity or "", [Piece(subject_label(f.subject), links.finding(r, f))], _detail(f, once))
            for f in named[:most]
        ]
        words = review_words.CHECKS.get(r.key)
        # The heading counts them already, so what was found is said only when it says more than that.
        more = not named or "," in r.summary or " but " in r.summary
        say = [f"{r.summary.rstrip('.')}." if more and r.summary != r.name else ""]
        if once:
            say.append(f"All of them: {once.rstrip('.')}.")
        if asked := month.asked.marked.get(f"check-{r.key}") if month.on("next") else None:
            say.append(f"{asked[0]}: {listed(list(asked[1]), 30)}.")
        if r.key in owners:
            say.append(f"Who has it: {owners[r.key]}.")
        opens = [Piece(words, href) for words, href in [links.check(r.key)] if href]
        if apart := coverage.apart(r.findings):
            say.insert(1, apart)
        for n in (month.me or {}).get("notes", {}).get(r.key, []):
            if n["visibility"] != "staff":
                say.append(f"{n['body'].rstrip('.')}.")
        made.groups.append(
            Group(
                [Piece(r.name)],
                str(len(named)) if named else "",
                opens,
                rows,
                len(named) - len(rows),
                do=words.do if words else r.recommendation,
                why=words.why if words else "",
                say=" ".join(x for x in say if x),
                key=f"check-{r.key}",
            )
        )
    made.how = [Piece("Tick each one off as it's put right. The link beside a heading opens where it's done.")]
    made.whole = not any(g.more for g in made.groups)
    return made


def _detail(f, once: str = "") -> list[Piece]:
    said = [x for x in ("" if once else f.detail, "new this month" if f.new else "") if x]
    return [Piece(" · ".join(said))] if said else []


def _who_has_it(month: Month) -> dict[str, str]:
    me = month.me or {}
    if me.get("waiting") or not month.on("next"):
        return {}
    return summary.owners(me.get("actions") or [], month.msp, str(month.report.tenant["name"]))


def _areas(report, month: Month) -> Grid | None:
    """The areas of the grade, each with how many of its checks need attention, by how serious they are."""
    if not report.graded:
        return None
    shown = [b for b in BANDS[:3]]
    rows, letters = [], bool(month.es.verdict.grade)
    open_ones = {r.key: r.severity for r in report.failing}
    for p in report.graded.parts:
        found = [open_ones[x.key] for x in p.pulls if x.key in open_ones]
        cells = [Shaded(p.grade or "–")] if letters else []
        for severity, _, _, colour, _ in shown:
            n = found.count(severity)
            back = shade(colour, min(n / 6, 1)) if n else ""
            cells.append(Shaded(str(n), f"#b{[b[0] for b in BANDS].index(severity)}" if n else "", back))
        rows.append((Piece(p.title), cells))
    if not any(c.back for _, cells in rows for c in cells):
        return None
    heads = ["Area", *(["Grade"] if letters else []), *(s.capitalize() for s, *_ in shown)]
    return Grid("Where it is", heads, rows)


def _table(
    key: str, title: str, columns: list[str], rows: list[list], how: str = "", numeric=(), short: str = ""
) -> Sheet:
    made = Sheet(key, title, title, short or title, [Piece(how)] if how else [], len(rows), "blue", False)
    made.columns, made.numeric = columns, set(numeric)
    cells = lambda r: [v if isinstance(v, list) else [Piece(str(v))] if str(v) else [] for v in r]  # noqa: E731
    made.groups = [Group([], "", [], [Row("", cells=cells(r)) for r in rows])]
    made.room = "small" if len(rows) < 10 else ""
    return made


def _listed(
    key: str, title: str, short: str, how: str, groups: list[tuple[str, list[Row]]], colour: str = "blue"
) -> Sheet | None:
    """A short list under headings."""
    groups = [(name, rows) for name, rows in groups if rows]
    if not groups:
        return None
    total = sum(len(rows) for _, rows in groups)
    made = Sheet(key, title, title, short, [Piece(how)] if how else [], total, colour, False)
    made.groups = [
        Group([Piece(name)] if name else [], f"{len(rows):,}" if name else "", [], rows) for name, rows in groups
    ]
    made.room = "small" if total < 10 else ""
    return made


def _work(month: Month) -> Sheet | None:
    """What the MSP finished, and what a check no longer finds: it doesn't say who put that right."""
    gone = []
    for g in month.fixed:
        few = f": {', '.join(subject_label(s) for s in g.subjects)}" if len(g.subjects) <= 3 else ""
        left = f", {g.still_open:,} still open" if g.still_open else ""
        gone.append(Row("", [Piece(g.title)], [Piece(f"{len(g.subjects):,} put right{left}{few}")]))
    title = "What we did" if month.done else "What was put right"
    ours = [Row("", [Piece(t)]) for t in month.done]
    return _listed("did", title, "Done", "", [("Done", ours), (f"No longer found since {month.since}", gone)], "teal")


def _promises(month: Month) -> Sheet | None:
    held_to = month.promised
    if not held_to:
        return None
    how = f"{held_to.standard} has {plural(held_to.total, 'check')} for you: {held_to.counted}."
    if held_to.left_out:
        verb = "is" if held_to.left_out == 1 else "are"
        how += f" {plural(held_to.left_out, 'more check')} in it {verb} not listed here."
    groups = []
    for state, name in (("missing", "Still to do"), ("exception", "Agreed exceptions"), ("unread", "Couldn't be read")):
        rows = []
        for i in held_to.having(state):
            until = f"To look at again on {_day(i.until)}" if i.until else ""
            said = until if state == "exception" else i.summary
            rows.append(Row("", [Piece(i.title)], [Piece(said)] if said else []))
        groups.append((name, rows))
    groups.append(("Met", [Row("", [Piece(i.title)]) for i in held_to.having("met")]))
    return _listed("promised", "What we promised", "Promised", how, groups)


def _first(month: Month) -> Sheet | None:
    """What has changed since the client's first report, in its second."""
    first = month.since_first
    if not first:
        return None
    figures = []
    for k in first.figures if month.on("kpis") else ():
        figures.append(
            Row("", [Piece(k.label)], [Piece(f"{month._said(k, k.previous)} then, {month._said(k, k.value)} now")])
        )
    steps = [Row("", [Piece(s.title)], [Piece(s.state)]) for s in first.steps] if month.on("next") else []
    how = f"Compared with your first report, on {_day(first.since)}. {first.headline}"
    lines = [Row("", [Piece(line)]) for line in first.lines]
    title = "Since your starting point"
    return _listed(
        "since",
        title,
        "Since the start",
        how,
        [("What moved", lines), ("What we said to do first", steps), ("Figures", figures)],
    )


def _planned(month: Month) -> Sheet | None:
    """The MSP's other recommendations, after those the review opens with."""
    rest = month.asked.rest[len(month.ours) :] if month.on("next") else []
    if not rest:
        return None
    rows = []
    for d in rest:
        said = [d.found, d.status_label, f"Target: {d.target}" if d.target else ""]
        rows.append(Row("", [Piece(d.title)], [Piece(". ".join(x.rstrip(".") for x in said if x))]))
    title = (
        "What else we plan to do"
        if month.asked.heading == summary.FIRST_STEPS
        else "Also recommended"
        if month.ours
        else "What else we recommend"
    )
    return _listed("next", title, "Next", "", [("", rows)])


def _changed(month: Month, links: Links) -> Sheet | None:
    """What was fixed, what's new and what else changed in the period, as one list."""
    report = month.report
    if not month.on("changes"):
        return None
    new = Counter(r.key for r, _ in report.new_findings)
    names = {r.key: r.name for r, _ in report.new_findings}
    fixed = [(f["subject"], f["detail"]) for f in report.resolved]
    other = [(f"{c.area}: {c.subject}", c.detail) for c in report.changes]
    room = shares([len(fixed), len(other)], 60)
    total = len(fixed) + sum(new.values()) + len(other)
    title = f"What changed since {month.since}"
    made = Sheet("changed", "What changed", title, "Changes", [], total, "blue", False)
    for name, found, n in (("Fixed", fixed, room[0]), ("Changed in Microsoft 365", other, room[1])):
        if found:
            rows = [Row("", [Piece(subject_label(a))], [Piece(b)] if b else []) for a, b in found[:n]]
            made.groups.append(Group([Piece(name)], f"{len(found):,}", [], rows, len(found) - n))
    if new:
        rows = [
            Row("", [Piece(names[k], f"#check-{k}" if month.failed(k) else "")], [Piece(f"{n:,} new")])
            for k, n in new.most_common()
        ]
        made.groups.insert(1 if fixed else 0, Group([Piece("New or back")], f"{sum(new.values()):,}", [], rows))
    made.whole = not any(g.more for g in made.groups)
    return made if made.groups else None


def _licences(month: Month) -> Sheet | None:
    lic, cur = month.report.licences, month.report.currency
    paid = [ln for ln in lic.lines if not ln.free] if lic and month.on("licences") else []
    if not paid:
        return None
    stale = lic.users_known and lic.stale_available
    rows = []
    for ln in paid:
        cost = (
            money(ln.monthly_waste, cur, 2) if ln.monthly_waste is not None else "Not priced" if ln.wasted_units else ""
        )
        rows.append(
            [
                ln.name,
                ln.purchased,
                ln.assigned,
                ln.unassigned,
                ln.on_disabled_users if lic.users_known else "Not known",
                ln.on_stale_users if stale else "Not known",
                cost,
            ]
        )
    how = f"{money(lic.monthly_waste, cur, 2)} a month goes on licences nobody uses." if lic.monthly_waste else ""
    columns = [
        "Licence",
        "Bought",
        "Assigned",
        "Not assigned",
        "On disabled accounts",
        "On inactive accounts",
        "Waste a month",
    ]
    return _table("licences", "Licences", columns, rows, how, range(1, 7))


def _plain(month: Month) -> list[Sheet]:
    report, out = month.report, []
    if report.accepted and month.on("accepted"):
        rows = [
            [r.problem, f.subject, date_text(x) if (x := _until(life)) else "", life.accepted_note or ""]
            for r, f, life in report.accepted
        ]
        how = "Reviewed and agreed. They come back into the review when the agreement ends."
        out.append(_table("accepted", "Accepted risks", ["Check", "Account or item", "Until", "Reason"], rows, how))
    if report.unavailable and month.on("not_checked"):
        rows = [[r.title, r.summary] for r in report.unavailable]
        how = "Neither a pass nor a fail: the data or the Microsoft licence they need isn't there."
        out.append(_table("not-checked", "Not checked", ["Check", "Why"], rows, how))
    if report.passing and month.on("passing"):
        made = Sheet("passed", "Passed", "Passed", "Passed", [], len(report.passing), "teal", False)
        made.groups = [Group([], "", [], [Row("", [Piece(r.title)]) for r in report.passing])]
        out.append(made)
    return out


def _day(said: str) -> str:
    return date_text(date.fromisoformat(said[:10]))


def _until(life):
    said = life.accepted_until
    return date.fromisoformat(said[:10]) if said else None
