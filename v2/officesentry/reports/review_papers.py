"""The monthly review's two PDFs, from the review itself (``monthly_review.Report``) and what the MSP added to the month
(``month_end.report_context``): ``owner`` for the Summary, and ``detailed``, where each check that needs attention is a
job. What the MSP left out of the client's copy stays out of both.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from .. import coverage
from ..checks.base import SEVERITY_RANK
from ..formatting import date_text, money
from ..text import plural, subject_label
from . import review_words, stories, summary
from .detailed import Detailed, Grid, Group, Piece, Row, Shaded, Sheet, shade
from .paper_links import Links
from .papers.model import Answer, Ask, Bit, Owner, Table, counted, number
from .views import shares

BANDS = (  # severity, heading, for the links at the top, colour, findings to print of each check
    ("critical", "Fix now", "Fix now", "critical", 40),
    ("high", "Fix next", "Fix next", "red", 12),
    ("medium", "Then these", "Then these", "amber", 5),
    ("low", "When there's time", "When there's time", "blue", 4),
)
SERIOUS = ("critical", "high")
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

    def __post_init__(self):
        me = self.me or {}
        self.es = summary.monthly(self.report)
        self.off = list(me.get("hidden") or [])
        self.asked = summary.decisions(self.report, me.get("actions") or [], waiting=bool(me.get("waiting")))
        self.since = date_text(self.report.period_start) if self.report.period_start else ""

    def on(self, part: str) -> bool:
        return f"part:{part}" not in self.off

    @property
    def lead(self) -> list:
        return self.asked.lead if self.on("next") else []

    def failed(self, key: str) -> bool:
        return any(r.key == key for r in self.report.failing)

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
        [(_plainly(r), _many(r) or "–") for r in left],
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
    if asks:
        feet.append((f"{number(len(asks))} to {'decide' if asked else 'do next'}", "In order, the most serious first"))
    many = number(len(asks))
    return Owner(
        story,
        es.verdict.headline if story.deck != es.verdict.headline else es.verdict.left_out,
        text,
        [k for k in month.kpis(FOR_OWNER)],
        [(label, str(n), n / whole, c) for label, n, c in counts if n] if whole else [],
        asks,
        table if left else None,
        asking=f"{many} {'thing' if len(asks) == 1 else 'things'} to decide" if asked else month.asked.heading,
        asking_for=month.asked.intro,
        feet=feet,
        typed=len(month.commentary),
    )


def _plainly(r) -> str:
    words = review_words.CHECKS.get(r.key)
    return words.owner if words else r.name


def _many(r) -> str:
    """How many things a check found, in the owner's words; "" when it's one setting for everybody."""
    named = [f for f in r.findings if f.subject.lower() not in WHOLE]
    words = review_words.CHECKS.get(r.key)
    return plural(len(named), words.unit) if words and words.unit and named else ""


def _why(d, r) -> str:
    """Why it matters, with what was found in the owner's words. What an MSP wrote stays as it is."""
    if r is None or r.key not in review_words.CHECKS:
        return " ".join(x for x in (d.found, d.matters) if x)
    many = _many(r)
    return " ".join(x for x in (f"{_plainly(r)}{f': {many}' if many else ''}.", d.matters) if x)


def _so_far(month: Month, serious: list) -> list[str]:
    """What got better, what's left and what it costs, in that order: a paragraph each, for those there are."""
    report, out = month.report, []
    better = []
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
    if serious:
        areas = []
        for p in report.graded.parts if report.graded else []:
            if any(x.severity in SERIOUS for x in p.pulls) and p.key in AREAS:
                areas.append(AREAS[p.key])
        about = (
            f" They're about {', '.join(areas[:-1]) + ' and ' + areas[-1] if len(areas) > 1 else areas[0]}."
            if areas
            else ""
        )
        one = len(serious) == 1
        out.append(
            f"{number(len(serious))} serious {'problem is' if one else 'problems are'} still open."
            + ("" if one else about)
        )
    elif report.failing:
        out.append("Nothing serious is open. " + counted(len(report.failing), "smaller thing") + " could be tidied up.")
    if month.lead and month.asked.heading == summary.ASKED:
        n = len(month.lead)
        out.append(f"{number(n)} {'needs' if n == 1 else 'need'} a decision from you, on the next page.")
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
    made.sheets = [s for s in (_changed(month, links), _licences(month), *_plain(month)) if s]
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
    made = Sheet("changed", "What changed", title, "What changed", [], total, "blue", False)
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


def _until(life):
    said = life.accepted_until
    return date.fromisoformat(said[:10]) if said else None
