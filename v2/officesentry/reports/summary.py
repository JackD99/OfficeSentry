"""Plain-English executive summaries for client-facing reports.

Written for a business owner, not an IT person: one overall verdict, then a
few short sentences on risk, progress and money. Pure functions over the data
the report builders already return, so the page, PDF and email can share them.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from .. import coverage
from ..first_reports import FIRST
from ..grade_rules import NOW
from ..severity import PROBLEMS
from ..text import lower_first
from .asks import GO_AHEAD, ask_for
from .branding import DEFAULT_NAME, money
from .known import Answer

STARTING_POINT = "Starting point"  # the verdict of a client's first report
PART_SHOWN = "Not the full picture"  # the verdict when what's left out of the copy is worse than what's in it
# What a client's copy says when it leaves out something that was found, wherever its verdict is. Never what it was.
LEFT_OUT = "This copy doesn't list everything we found. Ask us, and we'll go through the rest with you."
NOT_CHECKED = "Not checked yet"  # the verdict when no check could run (the month-end queue flags it)


@dataclass
class Verdict:
    tone: str  # critical | high | medium | ok, or info for one that says nothing good or bad: drives the colour
    label: str  # two or three words for a status pill
    headline: str  # one sentence
    detail: str = ""  # what the headline is about, when one thing stands out ("Most urgent: ...")
    left_out: str = ""  # ``LEFT_OUT``, on a client's copy that leaves something out
    grade: str = ""  # the client's letter, when its copies say it
    said: list[str] = field(default_factory=list)  # and what goes with it: what was done, what's next, what isn't in it


@dataclass
class Action:
    title: str
    why: str
    severity: str
    anchor: str = ""  # id of the section in the report with the detail


@dataclass
class ExecSummary:
    verdict: Verdict
    paragraphs: list[str] = field(default_factory=list)
    actions: list[Action] = field(default_factory=list)
    tally: tuple[str, str] = ("", "")  # the monthly review's counts (``tally``)


def plural(n: int | float, word: str, words: str | None = None) -> str:
    return f"{n:g} {word if n == 1 else (words or word + 's')}"


def possessive(name: str) -> str:
    """ "Alpha Ltd's", but "Northwind Traders'"."""
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def _join(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else text + "."


def _fmt(value: float, unit: str) -> str:
    return f"{value:g}{unit}"


def tally(report) -> tuple[str, str]:
    """How the review's checks came out, in counts that add up: ("66 assessed: 49 need attention, 17 passed",
    "11 more couldn't be assessed"). The second is empty when every check could be."""
    accepted = sum(1 for r in report.results if getattr(r, "status", None) == "accepted")
    failing, missing = len(report.failing), len(report.unavailable)
    ran = len(report.results) - missing
    passed = ran - failing - accepted
    parts = []
    if failing:
        parts.append(f"{failing} {'needs' if failing == 1 else 'need'} attention")
    if passed or not parts:
        parts.append(f"{passed} passed")
    if accepted:
        parts.append(plural(accepted, "accepted risk"))
    absent = not_applying(report)
    left = [f"{missing - absent} more couldn't be assessed"] if missing > absent else []
    if absent:
        left.append(f"{absent} {'doesn' if absent == 1 else 'don'}'t apply")
    scope = "in this report" if report.withheld else "assessed"
    return f"{ran} {scope}: {', '.join(parts)}", ", ".join(left)


def joined(report) -> str:
    """How the review's checks and its findings go together, and what neither count has in it."""
    found = sum(len(r.findings) for r in report.failing)
    n = len(report.failing)
    here = " in this report" if report.withheld else ""
    need = "needs" if n == 1 else "need"
    out = f"The {plural(n, 'check')} that {need} attention{here} found {plural(found, 'thing')}"
    out += ", because one check can find several accounts or settings." if found > n else "."
    aside = []
    if report.accepted:
        aside.append(plural(len(report.accepted), "accepted risk"))
    if earlier := sum(len(r.findings) for r in report.unavailable):
        aside.append(f"{plural(earlier, 'earlier finding')} from checks that couldn't run this time")
    return out + (f" That leaves out {_join(aside)}." if aside else "")


def owners(actions, msp: str, client: str) -> dict[str, str]:
    """Who has each check the month's recommendations are about, and by when if that's been said. One nobody has
    planned anything for isn't here: its owner is still to be confirmed, and no date is made up."""
    us = "Your IT provider" if msp == DEFAULT_NAME else msp
    out = {}
    for a in actions:
        if a["status"] == "done" or not a.get("rule_key") or a["rule_key"] in out:
            continue
        target = f", for {a['target_label']}" if a.get("target_label") else ""
        waiting = a["status"] == "waiting"
        out[a["rule_key"]] = f"{client}, to decide{target}" if waiting else f"{us}, {a['status_label'].lower()}{target}"
    return out


def not_applying(report) -> int:
    """How many checks couldn't run because the client has none of what they're about, not because of missing data."""
    return sum(1 for r in report.unavailable if getattr(r, "absent", ""))


def starts(report) -> bool:
    """Whether a review is the client's first, set out as a starting point."""
    return report.stage is not None and report.stage.kind == FIRST and bool(report.ran)


def _starting_point(report, whose: str, by_sev: dict) -> Verdict:
    """What a first report opens with: the same findings as any other, as where things stand today."""
    failing = report.failing
    worst = [(len(by_sev["critical"]), "critical"), (len(by_sev["high"]), "high-risk")]
    worst = [f"{n} {word}" for n, word in worst if n]
    if worst:
        one = len(by_sev["critical"]) + len(by_sev["high"]) == 1
        found = f", with {_join(worst)} {'gap' if one else 'gaps'} to close"
    elif failing:
        found = f", with {plural(len(failing), 'smaller item')} to tidy up"
    elif report.withheld:
        found = ""
    else:
        found = " and no security check that could run needs attention"
    partly = ""
    if len(report.unavailable) > report.ran:
        partly = (
            f" Only {report.ran} of {len(report.results)} security checks could run, so it isn't the full picture yet."
        )
    return Verdict("info", STARTING_POINT, f"This is where {whose} Microsoft 365 stands today{found}.{partly}")


def _in_words(graded, report, whose: str, accepted: list) -> Verdict:
    """What the client's letter says, in the review's words, so that the two never disagree. A copy that leaves
    something out doesn't say that the rest is fine."""
    left = f"{whose} Microsoft 365"
    if graded.letter == "E":
        return Verdict("critical", "Action needed", f"{left} has a critical security gap that should be fixed now.")
    if graded.letter == "D":
        said = "has" if report.withheld else "is broadly working, with some"
        return Verdict("high", "Needs attention", f"{left} {said} important gaps to close.")
    if graded.letter == "C":
        said = "has" if report.withheld else "is mostly in good shape, with"
        return Verdict("medium", "Some gaps to close", f"{left} {said} some gaps to close.")
    if report.failing:
        return Verdict("ok", "In good shape", f"{left} is in good shape, with a few smaller items to tidy up.")
    if accepted:
        named = _join([f"“{r.problem}”" for r in accepted[:3]])
        risks = f"{plural(len(accepted), 'accepted risk')}, including {named}"
        return Verdict("ok", "In good shape", f"{left} is in good shape. It has {risks}, so this isn't a full pass.")
    return Verdict("ok", "In good shape", f"{left} passed every security check we could run.")


def _most_urgent(report) -> str:
    """The one thing a verdict names: the worst of what holds the grade there first, then anything else that's urgent.
    What's that way on purpose isn't one."""
    urgent = [r for r in report.failing if r.severity in ("critical", "high") and not on_purpose(r, report)]
    if not urgent:
        return ""
    holding = {p.key for p in report.graded.to_fix} if graded_by_letter(report) else ()
    first = next((r for r in urgent if r.key in holding), urgent[0])
    ask = ask_for(first)
    # Without what's left out on purpose, so that the line isn't about an account nobody needs to fix.
    answer = _answer(first, report) if ask and ask.by_design else None
    return answer.found if answer and answer.found else first.summary


def graded_by_letter(report) -> bool:
    """Whether the verdict comes from the client's letter: not before the install's grades count everything serious
    (``grade_rules``), when a review and a grade could still disagree, nor for a client without a letter."""
    return report.graded is not None and report.graded.letter is not None and report.graded.rules == NOW


def monthly(report, framed: bool = True) -> ExecSummary:
    """Summary of a ``monthly_review.Report``. A client's first one is a starting point, unless it's for the team's own
    pages (``framed`` False), which judge every client alike."""
    name = report.tenant["name"]
    whose = possessive(name)
    failing = report.failing
    by_sev = {s: [r for r in failing if r.severity == s] for s in PROBLEMS}
    ran = len(report.results) - len(report.unavailable)
    accepted = [r for r in report.results if getattr(r, "status", None) == "accepted"]
    passing = [r for r in report.results if getattr(r, "status", "pass") == "pass"]

    if not ran:
        verdict = Verdict(
            "medium", NOT_CHECKED, f"Nothing has been collected for {name} yet, so no security checks could run."
        )
    elif by_sev["critical"]:
        verdict = Verdict(
            "critical", "Action needed", f"{whose} Microsoft 365 has a critical security gap that should be fixed now."
        )
    elif len(report.unavailable) > ran:
        # Most checks couldn't run (a first collection still going, or most data missing): saying it's in good
        # shape would be a claim the data can't back, so say how much was checked instead.
        found = f" {plural(len(failing), 'of them needs', 'of them need')} attention." if failing else ""
        verdict = Verdict(
            "high" if by_sev["high"] else "medium",
            "Partly checked",
            f"Only {ran} of {len(report.results)} security checks could run for {name}, so this isn't the full "
            f"picture yet.{found}",
        )
    elif by_sev["high"]:
        verdict = Verdict(
            "high", "Needs attention", f"{whose} Microsoft 365 is broadly working, with some important gaps to close."
        )
    elif failing:
        verdict = Verdict(
            "medium", "In good shape", f"{whose} Microsoft 365 is in good shape, with a few smaller items to tidy up."
        )
    elif accepted and not failing:
        named = _join([f"“{getattr(r, 'title', r)}”" for r in accepted[:3]])
        verdict = Verdict(
            "medium",
            "Accepted risks",
            f"{whose} Microsoft 365 has {plural(len(accepted), 'accepted risk')}"
            f"{', including ' + named if named else ''}, so this isn't a full pass.",
        )
    else:
        verdict = Verdict("ok", "In good shape", f"{whose} Microsoft 365 passed every security check we could run.")

    lettered = graded_by_letter(report)
    if lettered and ran and verdict.label != "Partly checked":
        verdict = _in_words(report.graded, report, whose, accepted)

    # Never better than what was found: something left out that's worse than anything shown changes the verdict.
    shown_worst = failing[0].severity if failing else None
    if lettered and report.withheld:
        # By the letter and what's shown alone: words that also went by what was left out would tell it apart from the
        # rest, such as that it's serious and isn't in the grade.
        worse = report.graded.letter in ("A", "B") or not report.graded.explained_by(shown_worst)
    else:
        worse = report.withheld is not None and report.withheld.worse_than(shown_worst)
    if worse and ran and verdict.label != "Partly checked":
        if by_sev["high"]:
            verdict = Verdict("high", "Needs attention", f"{whose} Microsoft 365 has important gaps to close.")
        else:
            verdict = Verdict(
                "medium", PART_SHOWN, f"This report doesn't cover everything we found in {whose} Microsoft 365."
            )

    first = framed and starts(report)
    if first:
        verdict = _starting_point(report, whose, by_sev)
    if report.withheld:
        verdict.left_out = LEFT_OUT

    # The verdict names the most urgent item, so the summary under it doesn't repeat it.
    urgent = _most_urgent(report) if ran else ""
    if urgent:
        verdict.detail = f"Most urgent: {_sentence(urgent)}"
    if lettered and report.grade_shown:
        shown = {r.key for r in report.results}
        verdict.grade = report.graded.letter
        less = report.withheld is not None
        if not report.as_approved:
            told = report.progress.text("you" if framed else name, shown, less) if report.progress else ""
            # The most urgent item has just been named, so what holds the grade doesn't say it all again.
            same = f": {lower_first(urgent)}" if urgent else ""
            if same and same in told:
                told = told.replace(same, ": the most urgent one above", 1)
            verdict.said = [text for text in (told, *report.graded.beside(shown, less)) if text]

    paragraphs = []
    # The counts first, so they add up at a glance; the checks that couldn't be assessed are directly under them.
    if ran and report.withheld:
        paragraphs.append(f"{tally(report)[0]}.")
    elif ran and not failing and not accepted:
        every = "it" if ran == 1 else "all of them"
        paragraphs.append(f"We assessed {plural(ran, 'security check')} and {every} passed.")
    elif ran:
        outcomes = []
        if failing:
            outcomes.append(f"{len(failing)} {'needs' if len(failing) == 1 else 'need'} attention")
        if passed := ran - len(failing) - len(accepted):
            outcomes.append(f"{passed} passed")
        if accepted:
            outcomes.append(f"{len(accepted)} {'is an accepted risk' if len(accepted) == 1 else 'are accepted risks'}")
        paragraphs.append(f"We assessed {plural(ran, 'security check')}: {_join(outcomes)}.")
    if report.unavailable:
        absent = not_applying(report)
        missing = len(report.unavailable) - absent
        if missing:
            more = f"{missing} more" if ran else plural(missing, "check")
            it = "it needs" if missing == 1 else "they need"
            paragraphs.append(f"{more} couldn't be assessed, because the data or a licence {it} is missing.")
        if absent:
            does = "doesn't" if absent == 1 else "don't"
            paragraphs.append(f"{plural(absent, 'check')} {does} apply, because of the licences and setup {name} has.")
    if failing:
        parts = [f"{len(by_sev[s])} {s}" for s in PROBLEMS if by_sev[s]]
        paragraphs.append(f"Of the checks that need attention, by priority: {_join(parts)}.")
        if passing := report.passing:
            named = _join([f"“{r.title}”" for r in passing[:3]])
            paragraphs.append(f"Those that passed include {named}." if len(passing) > 1 else f"{named} passed.")

    kpis = {k.key: k for k in report.kpis}
    progress = []
    for key, what in (("secure_score.pct", "Microsoft Secure Score"), ("mfa.registered_pct", "users with MFA")):
        k = kpis.get(key)
        if k and k.delta:
            direction = "rose" if k.delta > 0 else "fell"
            progress.append(f"{what} {direction} from {_fmt(k.previous, k.unit)} to {_fmt(k.value, k.unit)}")
    if report.resolved:
        progress.append(f"{plural(len(report.resolved), 'issue was', 'issues were')} fixed")
    if report.new_count:
        progress.append(f"{plural(report.new_count, 'new item', 'new items')} came up")
    start = report.period_start
    since = f"{start.day} {start:%B}" if start else "last month"
    if progress:
        paragraphs.append(f"Since {since}, {_join(progress)}.")
    elif first:
        pass  # said below, whatever has changed
    elif not report.changes and report.first_report and not getattr(report, "never_read", False):
        paragraphs.append(
            "This is the first report with this data, so there's nothing to compare yet. "
            "From next month it shows what changed."
        )
    elif not report.changes and ran and not report.withheld:
        paragraphs.append(f"Since {since}, nothing new came up, nothing was fixed and no key setting changed.")

    if first:
        paragraphs.append("This is the starting point. The next report shows what has improved since.")

    waste = report.licences.monthly_waste if report.licences.lines else None
    if report.licences.lines and not report.licences.users_known:
        paragraphs.append(
            "Licence waste isn't worked out yet, because the list of users hasn't been collected: which "
            "licences sit on disabled or inactive accounts isn't known."
        )
    elif waste:
        paragraphs.append(
            f"About {money(waste, report.currency)} a month ({money(waste * 12, report.currency)} a year) "
            "goes on licences that are unused or assigned to disabled or inactive accounts."
        )
    elif report.licences.lines and report.licences.wasted_units:
        if not report.licences.trials_known:
            paragraphs.append(
                f"{plural(report.licences.wasted_units, 'licence')} look unused, but trial status wasn't read, "
                "so that waste isn't priced."
            )
        elif waste is None:
            paragraphs.append(
                f"{plural(report.licences.wasted_units, 'unused licence')} "
                f"{'is' if report.licences.wasted_units == 1 else 'are'} not priced, so the monthly waste "
                "isn't shown as zero."
            )

    return ExecSummary(verdict, paragraphs, tally=tally(report))


@dataclass
class Decision:
    """One thing the client is asked to decide, or one the MSP recommends, as every copy of the month words it."""

    item: str  # check:<rule key> | action:<report_actions id>: what replies and "Leave out" are kept against
    title: str
    found: str = ""  # what was found, or the MSP's own words
    matters: str = ""  # what could happen if nothing is done
    request: str = ""  # the one thing asked of the client
    severity: str = ""
    status: str = ""  # the MSP's own recommendations only: planned | in_progress | waiting
    status_label: str = ""
    target: str = ""  # "January 2027"
    anchor: str = ""  # id of the section of the review with the evidence
    checked: str | None = None  # when that evidence was collected
    check: str | None = None  # the check behind it
    added: str | None = None  # when the MSP added it, for one with no check behind it
    marked: tuple[str, tuple[str, ...]] | None = None  # which of the check's findings it's about, and why
    yes_no: bool = False  # the client can answer the request with a yes or a no


@dataclass
class Decisions:
    """What a month's review, its PDF and email, and the client's home page open with (``decisions``)."""

    heading: str
    intro: str = ""
    lead: list[Decision] = field(default_factory=list)
    rest: list[Decision] = field(default_factory=list)  # the MSP's other recommendations, not in ``lead``
    from_msp: bool = False  # the MSP's own list, not what the checks found
    notes: list[str] = field(default_factory=list)  # what would have been asked, and why it needn't be

    @property
    def keys(self) -> dict[str, int]:
        """The section of the review each decision's evidence is in, and the decision's number."""
        return {d.anchor: n for n, d in enumerate(self.lead, 1) if d.anchor}

    @property
    def marked(self) -> dict[str, tuple[str, tuple[str, ...]]]:
        """For each of those sections, which of the findings in it the decision is about, and why."""
        return {d.anchor: d.marked for d in self.lead if d.anchor and d.marked}


ASKED = "What needs a decision"
RECOMMENDED = "What we recommend next"
FIRST_STEPS = "What to do first"  # a client's first report
PLANNED = "What else we plan to do"  # and the rest of what the MSP plans, in it
FIX_FIRST = "What to fix first"  # before what the MSP recommends, in a month with something serious open
ATTENTION = "What needs attention"  # before anyone at the MSP has approved the month: findings, and nothing asked
LEAD = 3  # decisions a review opens with: more than this and none of them is first


def decisions(report, actions=(), limit: int = LEAD, anchors: bool = True, waiting: bool = False) -> Decisions:
    """What the client has to decide this month, first things first.

    The MSP's own recommendations (``actions``, from ``month_end.report_context``) come before what the checks
    found: those waiting on the client are the decisions, and with none waiting their next steps lead instead,
    saying so. Without any, the worst failing checks are, worded for the client (``asks``). ``report`` has already
    lost what the reviewer left out (``monthly_review.leave_out``). Without ``anchors`` (no detail to point to)
    nothing links to its evidence. While the month is ``waiting`` for the MSP's approval, the same checks lead as
    what was found and what to do about it, and the client isn't asked for anything."""
    heading = ATTENTION if waiting else ASKED
    failing = {r.key: r for r in report.failing}
    open_actions = [a for a in actions if a["status"] != "done"]
    if starts(report) and not waiting:
        return _first_steps(report, open_actions, failing, limit, anchors)
    if open_actions:
        asked = [a for a in open_actions if a["status"] == "waiting"]
        lead = (asked or open_actions)[:limit]
        rest = [a for a in open_actions if a not in lead]
        return Decisions(
            ASKED if asked else RECOMMENDED,
            "" if asked else "Nothing is waiting on a decision from you.",
            [_planned(a, report, failing, anchors) for a in lead],
            [_planned(a, report, failing, anchors) for a in rest],
            from_msp=True,
        )
    if report.failing:
        return _from_checks(heading, report, limit, anchors, waiting)
    return Decisions(heading, _nothing(report))


def _nothing(report) -> str:
    """What's said in place of a list when there's nothing to decide."""
    if not report.ran or report.withheld:  # nothing in what's shown, which isn't nothing
        return ""
    if report.unavailable:
        return (
            f"Nothing so far. {plural(len(report.unavailable), 'check')} couldn't run, so this isn't the full picture."
        )
    return "Nothing this month."


def _answer(r, report):
    """What the client's other reports already say about what a failing check asks (``known.Answer``), or None."""
    ask = ask_for(r)
    return report.known.about(r, ask.known) if ask and report.known else None


def on_purpose(r, report) -> bool:
    """Whether what a check found is meant to be that way, so no copy for the client calls it a problem to fix."""
    ask = ask_for(r)
    answer = _answer(r, report) if ask and ask.by_design else None
    return bool(answer and answer.on_purpose)


def _from_checks(heading: str, report, limit: int, anchors: bool, waiting: bool) -> Decisions:
    """The worst of what the checks found. One with nothing left to ask gives its place to the next, and a line
    under the list says why (``Decisions.notes``)."""
    wanted, notes = [], []
    for r in report.failing:
        if on_purpose(r, report):
            notes.append(_answer(r, report).nothing)
        else:
            wanted.append(r)
    lead: list[Decision] = []
    for urgent in (True, False):  # the smaller ones only when there's nothing to say about a critical or high one
        for r in wanted if not lead else ():
            if (r.severity in ("critical", "high")) != urgent or len(lead) == limit:
                continue
            answer = None if waiting else _answer(r, report)
            if answer and answer.nothing:
                notes.append(answer.nothing)
            else:
                lead.append((_found if waiting else _asked)(r, report, anchors))
    return Decisions(heading, "" if lead else _nothing(report), lead, notes=notes)


def _first_steps(report, open_actions: list, failing: dict, limit: int, anchors: bool) -> Decisions:
    """What a client's first report opens with: its worst findings, each with what the MSP plans to do about it and by
    when, then the rest of what the MSP plans. The findings lead whatever is planned, so nothing serious is left for
    the reader to come across. What's that way on purpose isn't one of them, and a line under the list says why."""
    plans: dict[str, dict] = {}
    for a in open_actions:
        plans.setdefault(a.get("rule_key") or "", a)
    lead, used, notes = [], set(), []
    for r in report.failing:
        if on_purpose(r, report):
            notes.append(_answer(r, report).nothing)
            continue
        if len(lead) == limit:
            continue
        d = _asked(r, report, anchors)
        if (answer := _answer(r, report)) and answer.nothing:  # still something to do, with nothing to ask
            d = replace(d, request="", yes_no=False)
        if a := plans.get(r.key):
            used.add(a["id"])
            # What the client is asked for stays only while it's waiting on them: planned work needs no go-ahead.
            d = replace(
                d,
                item=f"action:{a['id']}",
                title=a["title"],
                request=d.request if a["status"] == "waiting" else "",
                marked=d.marked if a["status"] == "waiting" else None,
                yes_no=False,
                status=a["status"],
                status_label=a["status_label"],
                target=a.get("target_label") or "",
            )
        lead.append(d)
    rest = [_planned(a, report, failing, anchors) for a in open_actions if a["id"] not in used]
    if lead:
        return Decisions(FIRST_STEPS, "The most serious first.", lead, rest, notes=notes)
    return Decisions(
        FIRST_STEPS, "" if rest or report.withheld else "Nothing needs doing.", rest[:limit], rest[limit:], notes=notes
    )


def fix_first(report, actions, limit: int = LEAD) -> Decisions | None:
    """For a month with something critical or high open and recommendations the MSP wrote: the most serious findings,
    each with what the MSP plans for it, then the rest of what it wrote (``rest``, those waiting on the client first).
    None for any other month. The MSP asked for nothing about the findings, so neither does this, unless its own
    recommendation for one is waiting on the client."""
    open_actions = [a for a in actions if a["status"] != "done"]
    serious = [r for r in report.failing if r.severity in ("critical", "high") and not on_purpose(r, report)]
    if not open_actions or not serious or starts(report):
        return None
    failing = {r.key: r for r in report.failing}
    made = _first_steps(report, open_actions, failing, min(limit, len(serious)), True)
    lead = [d if d.status == "waiting" else replace(d, request="", yes_no=False, marked=None) for d in made.lead]
    rest = sorted(made.rest, key=lambda d: d.status != "waiting")
    return replace(made, heading=FIX_FIRST, lead=lead, rest=rest, from_msp=False)


def apart(r) -> str:
    """What has to be read before a check's advice: which of what it found needs a decision of its own."""
    return coverage.apart(getattr(r, "findings", ()))


def _asked(r, report, anchors: bool) -> Decision:
    ask = ask_for(r)
    answer = _answer(r, report) or Answer()
    found = answer.found or _sentence(r.summary)
    if special := apart(r):
        found = f"{_sentence(found)} {special}"
    return Decision(
        f"check:{r.key}",
        answer.title or (ask.title if ask else r.action),
        found,
        answer.matters or (ask.matters if ask else ""),
        answer.request or (ask.request if ask else GO_AHEAD),
        severity=r.severity or "info",
        anchor=f"check-{r.key}" if anchors else "",
        checked=report.checked_on(r),
        check=r.key,
        marked=answer.marked,
        yes_no=answer.yes_no if answer.request else not ask or ask.yes_no,
    )


def _found(r, report, anchors: bool) -> Decision:
    """A failing check as what was found, before the MSP has approved asking the client for anything."""
    asked = _asked(r, report, anchors)
    found = " ".join(t for t in (apart(r), _sentence(r.action)) if t)
    return replace(asked, title=r.summary.rstrip("."), found=found, request="", marked=None, yes_no=False)


COST = "Ask us about the cost."  # nobody has entered a price for the work, and none is ever guessed


def terms(d: Decision, msp: str) -> list[tuple[str, str]]:
    """What goes beside a suggestion for the client: who does it, what they have to do, and what it costs. Only what's
    been said: work nobody has planned has no date."""
    us = "Your IT provider" if msp == DEFAULT_NAME else msp
    target = f" Planned for {d.target}." if d.target else ""
    if d.status == "waiting":
        who = f"{us}, once you've decided.{target}"
    elif d.status:
        who = f"{us}. {'Under way now.' if d.status == 'in_progress' else ''}{target}".replace(".  ", ". ").strip()
    else:
        who = f"{us}, once you've answered." if d.request else f"{us}. We'll agree a date with you."
    need = d.request or ("Your decision." if d.status == "waiting" else "Nothing for now.")
    return [("Who does it", who), ("What we need from you", need), ("Cost", COST)]


# What a client reads the first time MFA is mentioned, wherever somebody who doesn't work in IT reads the review.
MFA = "MFA is a second step when signing in, such as a code on your phone."


def explained(*texts: str | None) -> str:
    """``MFA``, when any of what's about to be read says it without saying what it is."""
    said = " ".join(t for t in texts if t)
    return MFA if "MFA" in said and "second step" not in said and "second sign-in step" not in said else ""


def _planned(a: dict, report, failing: dict, anchors: bool) -> Decision:
    behind = failing.get(a.get("rule_key") or "")
    return Decision(
        f"action:{a['id']}",
        a["title"],
        a.get("detail") or "",
        status=a["status"],
        status_label=a["status_label"],
        target=a.get("target_label") or "",
        anchor=f"check-{behind.key}" if behind and anchors else "",
        checked=report.checked_on(behind) if behind else None,
        check=behind.key if behind else None,
        added=a.get("created_at"),
    )


def evidence(pack) -> ExecSummary:
    """Summary of an ``evidence.EvidencePack``."""
    counts = pack.counts
    total = len(pack.controls)
    in_place, partly, missing, unassessed = counts.values()
    name = pack.tenant["name"]
    if missing:
        verdict = Verdict(
            "critical" if missing > 2 else "high",
            "Gaps to close",
            f"{name} has {plural(missing, 'control')} insurers ask about that "
            f"{'is' if missing == 1 else 'are'} not in place.",
        )
    elif partly:
        verdict = Verdict(
            "medium", "Mostly in place", f"{name} has the controls insurers ask about, with some gaps to tidy up."
        )
    else:
        verdict = Verdict("ok", "In place", f"{name} has every control we could check in place.")

    parts = [
        f"{n} {'is' if n == 1 else 'are'} {label}"
        for n, label in ((in_place, "in place"), (partly, "partly in place"), (missing, "not in place"))
        if n
    ]
    paragraphs = [f"Of the {total} controls cyber insurers usually ask about, {_join(parts)}."]
    if unassessed:
        paragraphs.append(
            f"{plural(unassessed, 'control')} can't be seen in Microsoft 365 data "
            "(such as backups and staff training) and need evidence from elsewhere."
        )
    paragraphs.append(
        "Every answer comes from settings and accounts read directly from Microsoft 365, not from a self-assessment."
    )
    actions = [
        Action(c.control.question, c.gaps[0].strip() if c.gaps else "", "high", f"control-{c.control.key}")
        for c in pack.controls
        if c.status == "Not in place"
    ][:3]
    return ExecSummary(verdict, paragraphs, actions)
