"""Evidence packs by scheme: the certification, framework or form a client is going for, judged control by control.

A ``Scheme`` (Cyber Essentials, a cyber insurance proposal, ISO 27001's
Microsoft 365 controls, ...) is its requirement set, paraphrased and cited
with its version, grouped into the scheme's own themes. Each ``Control`` says
which checks evidence it, or which questionnaire topic answers it when the
data can't (firewalls, patch timing, backups), and what Microsoft 365 can and
can't show for it.

``assess()`` judges every control for one tenant from the stored data and the
check results: **Pass**, **Fail** (or **Partly** where the scheme allows a
partial answer), **Your evidence** (outside what Microsoft 365 shows; the
engineer's saved answer fills it) or **Not collected**. A certification scheme
is ``strict``: any gap in a control Microsoft 365 can judge is a Fail, since
the assessor won't take "mostly". Failing controls carry the exact figures and
the fix. The engineer's saved answers (``evidence_answers`` overrides, audited)
win over the suggestion, so a documented exception can turn a Fail into a
Pass with the justification on record.

``compare()`` judges the same scheme as the data stood on an earlier day, so a
renewal shows which controls changed since the last submission.

A scheme of settings (Microsoft's baseline) has controls judged straight from the snapshot (``Control.reads``), says
Met rather than Pass (``Scheme.words``), names what Office Sentry can't read (``Scheme.unread``) and, for whoever opens
the report it comes from, who turning a setting on would reach (``Reach``).

Schemes are data: a module registers one with ``register()``, which refuses a
check, topic or question set that doesn't exist, so a mistake fails at import.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from .. import coverage, state_history
from ..checks import RULES, RuleResult, evaluate
from ..devices import parse_ts
from ..findings import ISO, acceptances, accepted_at, finding_key, may_miss, too_old, unsure
from ..snapshot import TenantSnapshot
from ..text import WHOLE_ORGANISATION, plural
from . import evidence_answers, evidence_devices, questionnaires, standard_answers, story
from .evidence_base import NO, NOT_KNOWN, YES, Answer, _not_checked
from .evidence_base import PARTLY as PARTLY_ANSWER
from .monthly_review import build as build_review
from .summary import Verdict

log = logging.getLogger(__name__)

PASS, FAIL, PARTLY, MANUAL, UNKNOWN = "Pass", "Fail", "Partly", "Your evidence", "Not collected"
VERDICTS = (PASS, FAIL, PARTLY, MANUAL, UNKNOWN)
TONE = {PASS: "ok", FAIL: "bad", PARTLY: "warn", MANUAL: "accent", UNKNOWN: ""}
REPORT_TONE = {PASS: "ok", FAIL: "critical", PARTLY: "medium", MANUAL: "none", UNKNOWN: "none"}
RULE_KEYS = {r.key for r in RULES}
NEEDS = {r.key: r.needs for r in RULES}  # the licences each check needs
NOTHING_HERE = "Nothing here"  # a reading's state when the client has none of what a setting is about
GAP_LIMIT = 5  # specific gaps listed under a control before "and N more"

# Schemes are grouped on the client's Evidence page, in this order.
GROUPS = (
    ("uk", "UK certification"),
    ("forms", "Insurance and supplier questionnaires"),
    ("privacy", "Data protection"),
    ("international", "Frameworks and benchmarks"),
)


@dataclass(frozen=True)
class Reach:
    """Who turning a setting on would reach, as far as the client's data says. Shown only to somebody who opens the
    report it comes from."""

    report: str  # that report's key; "" when it says nothing of the client's own data
    said: str  # a sentence with its count, and what isn't known
    names: tuple[str, ...] = ()


@dataclass(frozen=True)
class Reading:
    """What a snapshot says of one setting."""

    state: str  # PASS | FAIL | PARTLY | UNKNOWN | NOTHING_HERE
    said: str  # what was found, or why it couldn't be read, or why it doesn't apply
    gaps: tuple[str, ...] = ()  # what stands between it and Met, with counts rather than names
    reach: Reach | None = None
    missed: Reach | None = None  # who it's not on for yet


@dataclass(frozen=True)
class NotRead:
    """A setting of the scheme Office Sentry can't read, so nobody takes its absence for a Pass."""

    title: str
    area: str
    why: str
    where: str  # where to look instead


@dataclass(frozen=True)
class Control:
    """One requirement of a scheme and how Microsoft 365 data speaks to it."""

    key: str
    ref: str  # the scheme's own reference ("A7.17", "5.1.2")
    title: str  # the requirement in a few words, as a goal ("MFA for every user of cloud services")
    requirement: str  # what the scheme asks for, paraphrased
    rules: tuple[str, ...] = ()  # checks whose results decide the verdict
    topic: str = ""  # evidence_answers topic: its text is what to paste, and it decides the verdict without rules
    # Checks that decide the verdict too, but only for a client whose licences let them run. Without the licence
    # they're left out, so a client isn't marked down (or "Not collected") for a feature it doesn't own.
    licensed: tuple[str, ...] = ()
    support: tuple[str, ...] = ()  # checks shown as supporting evidence that don't decide the verdict
    scope: str = ""  # what Microsoft 365 can and can't show for this control
    report: str = ""  # detail report (data_reports key) with the rows behind the verdict
    table: str = ""  # section title in that report
    fix: str = ""  # what to do when it fails, for a control judged by its topic rather than checks
    autofail: bool = False  # the scheme fails outright on this control
    strict: bool | None = None  # any gap is a Fail; None follows the scheme
    figures: Callable | None = None  # (Context) -> [(label, value)], the exact numbers to quote
    reads: Callable[[TenantSnapshot, datetime], Reading] | None = None  # judged from the snapshot, not from checks


# Staff training, as every scheme asks about it. Even a strict scheme doesn't fail it on a gap in the simulations:
# the client may well train people elsewhere too.
TRAINING = {
    "topic": "training",
    "report": "phishing-training",
    "strict": False,
    "scope": "Judged only where the client runs phishing simulations and training in Microsoft Defender. Otherwise, "
    "answer from the training provider's records.",
    "fix": "Run a phishing simulation for everyone at least every quarter, and follow up training people haven't "
    "finished.",
}


# Malware protection and software, as every scheme asks about them. The data shows some of the devices, so a gap there
# is a gap, and the rest is the engineer's to answer (evidence_devices.py).
ANTI_MALWARE = {
    "topic": "anti_malware",
    "report": "laptop-protection",
    "scope": "Phones, Macs, servers and other antivirus products. Windows computers in Intune are judged by what "
    "Microsoft Defender Antivirus reports. Meeting an Intune compliance policy says nothing about malware unless the "
    "policy asks for protection from it.",
    "fix": evidence_devices.ANTIVIRUS_FIX,
}
SUPPORTED_SOFTWARE = {
    "topic": "software_supported",
    "report": "software-weaknesses",
    "scope": "Whether software is licensed, and what's on devices Microsoft Defender for Endpoint doesn't protect. On "
    "those it does, an application past its support date is a gap.",
    "fix": evidence_devices.SOFTWARE_FIX,
}
UPDATES_SCOPE = (
    "When an update was installed, so whether 14 days was met is yours to show. Where Microsoft Defender for Endpoint "
    "is licensed and approved, the updates still waiting are listed."
)


@dataclass(frozen=True)
class Theme:
    key: str
    title: str
    intro: str  # the theme in the scheme's words
    controls: tuple[Control, ...]


@dataclass(frozen=True)
class Audit:
    """What an auditor or assessor tests on site, and what Microsoft 365 shows for it ahead of time."""

    title: str
    what: str
    m365: str
    controls: tuple[str, ...] = ()  # control keys whose verdicts predict the test's result


@dataclass(frozen=True)
class Scheme:
    key: str
    title: str
    short: str  # for the switch at the top of the page
    body: str  # who sets the scheme (NCSC and IASME, the insurer, ISO)
    group: str  # GROUPS key
    intro: str  # one or two sentences for the page
    themes: tuple[Theme, ...]
    version: str = ""  # the requirement set's version and date
    source: str = ""  # where the requirements come from, cited
    source_url: str = ""
    strict: bool = False  # a certification: any gap is a Fail
    questions: str = ""  # questionnaires.SETS key: the form's own questions, answered to paste
    audit: tuple[Audit, ...] = ()  # the on-site tests (Cyber Essentials Plus)
    notes: tuple[str, ...] = ()  # what the engineer should know before using the pack
    renewal: str = ""  # how often it's renewed, for the "since" comparison ("12 months")
    numbered: bool = True  # controls cite the scheme's question numbers (False where they change between versions)
    goal: str = ""  # what a strict scheme's gaps stand in the way of, when it isn't applied for ("reaching ...")
    order: int = 100  # place within its group on the Evidence page (most asked for first), then as registered
    words: tuple[tuple[str, str], ...] = ()  # what this scheme calls a verdict, where it isn't the usual word
    noun: str = "control"
    places: tuple[str, ...] = ()  # the countries it's for, by Microsoft's code; none for one used anywhere
    unread: tuple[NotRead, ...] = ()  # its settings Office Sentry can't read, for any client

    @property
    def unread_by_reason(self) -> list[tuple[str, str, list[NotRead]]]:
        """What can't be read as (why, where to look, the settings), since many share both."""
        out: dict[tuple[str, str], list[NotRead]] = {}
        for s in self.unread:
            out.setdefault((s.why, s.where), []).append(s)
        return [(why, where, found) for (why, where), found in out.items()]

    def say(self, verdict: str) -> str:
        """A verdict in this scheme's words."""
        return dict(self.words).get(verdict, verdict)

    @property
    def controls(self) -> list[Control]:
        return [c for t in self.themes for c in t.controls]

    @property
    def fix_heading(self) -> str:
        """The heading over the controls to fix: before applying for a certification, else the gaps."""
        if self.unread:
            return "Settings to change"
        if not self.strict:
            return "Gaps to close"
        return "Fix these first" if self.goal else "Fix before you apply"

    @property
    def control(self) -> dict[str, Control]:
        return {c.key: c for c in self.controls}


SCHEMES: dict[str, Scheme] = {}


def register(scheme: Scheme) -> Scheme:
    """Add a scheme to the page and exports, after checking every reference it makes."""
    if scheme.key in SCHEMES:
        raise ValueError(f"scheme {scheme.key!r} already exists")
    if scheme.group not in dict(GROUPS):
        raise ValueError(f"scheme {scheme.key!r} is in unknown group {scheme.group!r}")
    keys = [c.key for c in scheme.controls]
    if len(keys) != len(set(keys)):
        raise ValueError(f"scheme {scheme.key!r} repeats a control key")
    for c in scheme.controls:
        unknown = sorted(set(c.rules + c.licensed + c.support) - RULE_KEYS)
        if unknown:
            raise ValueError(f"scheme {scheme.key!r} control {c.key!r} names unknown checks: {', '.join(unknown)}")
        if c.topic and c.topic not in evidence_answers.KEYS:
            raise ValueError(f"scheme {scheme.key!r} control {c.key!r} names unknown topic {c.topic!r}")
        if not c.rules and not c.topic and not c.reads:
            raise ValueError(f"scheme {scheme.key!r} control {c.key!r} has no checks and no topic")
    if scheme.questions and scheme.questions not in questionnaires.SETS:
        raise ValueError(f"scheme {scheme.key!r} names unknown question set {scheme.questions!r}")
    for a in scheme.audit:
        unknown = sorted(set(a.controls) - set(keys))
        if unknown:
            raise ValueError(f"scheme {scheme.key!r} audit {a.title!r} names unknown controls: {', '.join(unknown)}")
    SCHEMES[scheme.key] = scheme
    return scheme


def grouped() -> list[tuple[str, list[Scheme]]]:
    """Every scheme by group, in GROUPS order, leaving out empty groups."""
    out = []
    for key, title in GROUPS:
        found = sorted((s for s in SCHEMES.values() if s.group == key), key=lambda s: s.order)
        if found:
            out.append((title, found))
    return out


UK = ("GB", "GG", "IM", "JE")


def country_of(conn, tenant) -> str:
    """The country the client is in, by Microsoft's code (GB): where its Microsoft 365 is registered, else where most
    of its people's licences are used. "" when neither is known."""
    snap = TenantSnapshot(conn, tenant)
    orgs = snap.objects("tenant_profile", "organization") or [{}]
    if code := orgs[0].get("countryLetterCode"):
        return str(code).upper()
    used = Counter(u["usageLocation"] for u in snap.objects("users", "user") or [] if u.get("usageLocation"))
    return str(used.most_common(1)[0][0]).upper() if used else ""


def elsewhere(scheme: Scheme, country: str) -> bool:
    """Whether a scheme is for other countries than this one. Never when the client's isn't known."""
    return bool(country and scheme.places and country not in scheme.places)


# -- The data for one tenant ---------------------------------------------------------------


@dataclass
class Context:
    """Everything a scheme is judged from, built once per tenant and shared by every scheme."""

    tenant: dict
    snap: TenantSnapshot
    generated_at: datetime
    results: dict[str, RuleResult]
    answers: dict[str, Answer]
    oldest_data: str | None

    def names(self) -> dict[str, str]:
        from ..checks.base import _names

        return _names(self.snap)


def context(
    conn, tenant, now: datetime | None = None, as_of: datetime | None = None, held_back: Collection[str] = ()
) -> Context:
    """The latest data (``as_of`` None), or the data as it stood at ``as_of``: the runs finished by then
    and the checks judged as of then, with the licences and accepted risks of that day. The engineer's
    saved answers are today's in both cases, so a comparison shows what the client changed, not what
    someone wrote since. ``held_back`` checks are left out, as if they had never run: those a client's own people
    aren't shown (``client_portal.checks_held_back``)."""
    now = now or datetime.now(UTC)
    if as_of is None:
        review = build_review(conn, tenant, now)
        snap = TenantSnapshot(conn, tenant)
        results = {r.key: r for r in review.results}
        generated_at = review.generated_at
    else:
        snap = TenantSnapshot(conn, tenant, as_of)
        results = {r.key: r for r in _accepted(evaluate(snap, as_of), _accepted_on(conn, tenant["id"], as_of))}
        generated_at = as_of
    results = {key: _in_full(r, snap, generated_at) for key, r in results.items() if key not in held_back}
    today = now if as_of is None else datetime.now(UTC)  # an earlier day is compared with today's answers
    answers = evidence_answers.apply_answers(
        evidence_devices.leave_out(_lately(evidence_answers.suggest(snap, results), generated_at), held_back),
        evidence_answers.overrides(conn, tenant["id"], today),
        standard_answers.for_tenant(conn, tenant["id"], today),
    )
    finished = snap.last_reads()
    return Context(dict(tenant), snap, generated_at, results, {a.key: a for a in answers}, min(finished, default=None))


def _in_full(r: RuleResult, snap: TenantSnapshot, now: datetime) -> RuleResult:
    """A check that passed on part of the data, or on data from too long ago, counts here as one that wasn't checked:
    a form that says Pass goes to an insurer or an auditor. The answers about devices say themselves which part of the
    data they rest on (``evidence_devices``), and never more."""
    why = "" if r.key in evidence_devices.CHECKS.values() else unsure(snap, r, now)
    return replace(r, status="unavailable", summary=why) if why else r


def _lately(answers: list[Answer], now: datetime) -> list[Answer]:
    """The suggested answers, with a Yes from data read too long ago left Not known, as ``unsure`` does for a check: a
    form's question on MFA rests on the answer alone. A No stands, and so does a list, which has its date beside it."""
    for a in answers:
        if a.suggested == YES and a.topic.kind == "yesno" and (old := too_old(a.as_of or "", now)):
            a.suggested, a.why = NOT_KNOWN, f"{old}. {a.why}"
    return answers


def _licensed(r: RuleResult, snap: TenantSnapshot) -> bool:
    """Whether the client owns what this check is about, as far as anyone knows."""
    return not any(snap.capabilities.get(need) is False for need in NEEDS[r.key])


def _accepted_on(conn, tenant_id: int, day: datetime) -> set[tuple[str, str]]:
    """The findings accepted as risks on ``day``, by (check, account or item): not those accepted since, and with
    those fixed, renewed or withdrawn since."""
    at = day.strftime(ISO)
    spans = acceptances(conn, [tenant_id])
    return {
        (r["rule_key"], r["object_id"])
        for r in conn.execute(
            "SELECT id, rule_key, object_id FROM findings WHERE tenant_id = ?"
            " AND (resolved_at IS NULL OR resolved_at > ?)",
            (tenant_id, at),
        )
        if accepted_at(spans.get(r["id"], ()), at)
    }


def _accepted(results: list[RuleResult], accepted: set[tuple[str, str]]) -> list[RuleResult]:
    """Leave accepted risks out, as the monthly review does: a check whose every finding is accepted is
    ``accepted``, not failing."""
    for r in results:
        if r.status != "fail":
            continue
        active = [f for f in r.findings if (r.key, finding_key(f)) not in accepted]
        if not active:
            r.status = "accepted"
        r.findings = active
    return results


# -- Judging one control --------------------------------------------------------------------


@dataclass
class ControlResult:
    control: Control
    verdict: str
    evidence: list[str] = field(default_factory=list)  # what the data shows, with its figures
    gaps: list[str] = field(default_factory=list)  # the things wrong, named
    named: set[str] = field(default_factory=set)  # the gap lines that name an account, device or site
    figures: list[tuple[str, str]] = field(default_factory=list)  # (label, value)
    fix: str = ""  # the first thing to do
    fix_detail: str = ""  # the full recommendation
    answer: Answer | None = None  # the topic's answer: text to paste, the engineer's saved answer
    reason: str = ""  # why it's Not collected
    reach: Reach | None = None  # who turning it on would reach
    missed: Reach | None = None  # who it's not on for yet

    @property
    def people(self) -> list[tuple[str, Reach]]:
        """Who a setting is about, as (heading, who), for a reader who opens the report each comes from."""
        both = (("Not covered yet", self.missed), ("Who would be affected", self.reach))
        return [(heading, who) for heading, who in both if who is not None]

    @property
    def tone(self) -> str:
        return TONE[self.verdict]

    @property
    def needs_input(self) -> bool:
        return self.verdict == MANUAL

    @property
    def set_by(self) -> str:
        """Who decided the verdict, as a client is told it, when it was the engineer (or the MSP's standard answer)."""
        return self.answer.override.ours if self.answer and self.answer.override else ""

    @property
    def text(self) -> str:
        """What to paste or quote for this control: the saved or suggested wording, else the evidence."""
        if self.answer is not None and (self.answer.override or self.answer.text):
            return self.answer.text
        found = [e for e in self.evidence if not e.startswith(("Supporting: ", "But: "))]
        return " ".join(found + [g for g in self.gaps if not g.startswith("  ")]) or self.reason

    @property
    def gap_summary(self) -> str:
        """The first gap and, when the next line names something, that as an example."""
        if not self.gaps:
            return ""
        first = self.gaps[0].strip()
        if len(self.gaps) < 2 or not self.gaps[1].startswith("  "):
            return first
        detail = self.gaps[1].strip().rstrip(".")
        return f"{first} For example {detail}." if self.gaps[1] in self.named else f"{first} {_sentence(detail)}"

    @property
    def blanks(self) -> list[str]:
        return self.answer.blanks if self.answer and self.text == self.answer.text else []

    @property
    def segments(self) -> list[tuple[str, bool]]:
        """The text in pieces, each [part to fill in] marked, for the page to highlight."""
        from .evidence_base import BLANK

        text, out, at = self.text, [], 0
        for m in BLANK.finditer(text):
            out += [(text[at : m.start()], False), (m.group(0), True)]
            at = m.end()
        return [(t, blank) for t, blank in out + [(text[at:], False)] if t]


def _sentence(text: str) -> str:
    text = (text or "").strip()
    return (text[:1].upper() + text[1:] + ("" if text.endswith(".") else ".")) if text else ""


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:] if text else text


def _from_rules(ran: list[RuleResult], strict: bool) -> str:
    bad = [r for r in ran if r.status not in ("pass", "accepted")]
    if not bad:
        return PASS
    if strict:
        return FAIL
    if not any(r.status in ("pass", "accepted") for r in ran):
        failing = [f for r in bad for f in r.findings]
        if any(f.severity in ("critical", "high") or f.subject in WHOLE_ORGANISATION for f in failing):
            return FAIL
    return PARTLY


def _from_answer(answer: str, strict: bool) -> str:
    if answer == YES:
        return PASS
    if answer == NO:
        return FAIL
    if answer == PARTLY_ANSWER:
        return FAIL if strict else PARTLY
    return MANUAL


NOT_ALL_CHECKED = (
    "Office Sentry couldn't check everything this control asks for, so it can't say it's met. Collect what's missing "
    "(the reason is beside each check), or show it another way: another tool's records, or a review you've done."
)


def _describe(r: RuleResult, evidence: list[str], gaps: list[str], named: set[str]) -> None:
    if r.status in ("pass",):
        evidence.append(_sentence(r.summary))
    elif r.status == "accepted":
        evidence.append(f"{r.title}: the exceptions are accepted as a documented risk.")
    elif r.status == "unavailable":
        evidence.append(_not_checked(r))
    else:
        gaps.append(_sentence(r.summary))
        # Who got past a setting that's on is counted in the summary: what they did is the client's own sign-ins.
        findings = [f for f in r.findings if not f.seen]
        for f in findings[:GAP_LIMIT]:
            if f.subject in WHOLE_ORGANISATION:
                gaps.append(f"  {f.detail}")
            else:
                gaps.append(f"  {f.subject}: {f.detail}")
                named.add(gaps[-1])
        if len(findings) > GAP_LIMIT:
            gaps.append(f"  and {len(findings) - GAP_LIMIT} more")


def _judge_reading(c: Control, snap: TenantSnapshot, now: datetime) -> ControlResult:
    """A setting judged from the snapshot. One that couldn't be worked out is never Met."""
    try:
        found = c.reads(snap, now)
    except Exception:  # damaged stored data
        log.exception("Reading %s failed", c.key)
        found = Reading(UNKNOWN, "What was collected couldn't be understood, so this wasn't judged.")
    out = ControlResult(c, found.state, gaps=list(found.gaps))
    if found.state in (UNKNOWN, NOTHING_HERE):
        out.reason = found.said
    else:
        out.evidence.append(_sentence(found.said))
    if found.state in (FAIL, PARTLY):
        out.fix = out.fix_detail = c.fix
        out.reach, out.missed = found.reach, found.missed
    return out


def settings(snap: TenantSnapshot, now: datetime, scheme: Scheme) -> dict[str, ControlResult]:
    """Every setting of a scheme judged only from the snapshot, by key. Nobody is named: there's no saying here which
    reports the reader opens."""
    found = {c.key: _judge_reading(c, snap, now) for c in scheme.controls}
    for c in found.values():
        c.reach = c.missed = None
    return found


def judge(c: Control, scheme: Scheme, ctx: Context) -> ControlResult:
    if c.reads:
        return _judge_reading(c, ctx.snap, ctx.generated_at)
    strict = scheme.strict if c.strict is None else c.strict
    answer = ctx.answers.get(c.topic) if c.topic else None
    out = ControlResult(c, MANUAL, answer=answer)
    results = [ctx.results[k] for k in c.rules if k in ctx.results]
    results += [
        r for k in c.licensed if (r := ctx.results.get(k)) and (r.status != "unavailable" or _licensed(r, ctx.snap))
    ]
    ran = [r for r in results if r.status != "unavailable"]
    if c.rules:
        for r in results:
            _describe(r, out.evidence, out.gaps, out.named)
        if not ran:
            out.verdict = UNKNOWN
            out.reason = _sentence(results[0].summary) if results else "The data hasn't been collected yet."
        else:
            failing = [r for r in ran if r.status not in ("pass", "accepted")]
            # Pass needs every check it rests on to have run, apart from those about a service the client doesn't
            # have. A certification is then Not collected; elsewhere the control is Partly shown by what did run.
            missing = [r for r in results if r.unchecked]
            if strict and missing and not failing:
                out.verdict = UNKNOWN
                out.reason = _sentence(missing[0].summary)
            elif missing and not failing:
                out.verdict = PARTLY
                out.gaps = [_not_checked(r) for r in missing]
                out.evidence = [e for e in out.evidence if e not in out.gaps]
                out.fix = f"Check by hand: {_lower(missing[0].title)}"
                out.fix_detail = NOT_ALL_CHECKED
            else:
                out.verdict = _from_rules(ran, strict)
            if failing:
                worst = max(failing, key=lambda r: (r.severity or "") == "critical", default=failing[0])
                out.fix, out.fix_detail = worst.action, worst.recommendation
            if scheme.group == "forms" and out.verdict == PARTLY and answer is not None and answer.suggested == NO:
                # A form's control is its question, with the answer to paste under it, so the two can't disagree: the
                # stricter one stands. (In a standard, the answer is only part of what the control asks.)
                out.verdict = FAIL
                if not failing:
                    out.gaps.insert(0, _sentence(answer.why))
    elif answer is not None:
        if answer.needs_input:
            out.verdict = MANUAL
            if answer.left_out:
                out.evidence.append(answer.why)
            if answer.seen:
                out.evidence.append(("But: " if answer.seen.worry else "") + answer.seen.said)
        elif answer.suggested == NOT_KNOWN:
            out.verdict, out.reason = UNKNOWN, answer.why
        else:
            out.verdict = _from_answer(answer.suggested, strict)
            (out.evidence if out.verdict == PASS else out.gaps).append(_sentence(answer.why))
    if answer is not None and answer.override:  # the engineer's decision, on record with who and when
        if answer.override.answer == NOT_KNOWN:
            # Not known stays Not collected, even with a note. A Yes override with a note can still Pass.
            out.verdict, out.reason = UNKNOWN, answer.override.note or answer.why
        else:
            out.verdict = _from_answer(answer.override.answer, strict)
            if out.verdict == MANUAL:
                out.verdict = UNKNOWN if not answer.override.note else PASS  # a saved text with no yes or no
    if out.verdict in (FAIL, PARTLY) and not out.fix:
        out.fix = out.fix_detail = c.fix
    for k in c.support:
        r = ctx.results.get(k)
        if r is not None and r.status != "unavailable":
            out.evidence.append(("Supporting: " if r.status == "pass" else "But: ") + _sentence(r.summary))
    if c.figures:
        try:
            out.figures = [(label, str(value)) for label, value in c.figures(ctx)]
        except Exception:  # damaged stored data: the verdict stands without the figures
            log.exception("Figures for %s failed", c.key)
    return out


# -- A scheme judged for one tenant ----------------------------------------------------------


def left_out_for(scheme: Scheme, held_back: Collection[str]) -> int:
    """The controls of a scheme that a copy without these checks leaves out what the data shows for."""
    return sum(evidence_devices.CHECKS.get(c.topic) in held_back for c in scheme.controls)


@dataclass
class ThemeResult:
    theme: Theme
    controls: list[ControlResult]

    @property
    def verdict(self) -> str:
        """The theme's worst verdict: a Fail anywhere, else a gap to review, else something not collected,
        else evidence still to write; Pass only when every control passes."""
        for v in (FAIL, PARTLY, UNKNOWN, MANUAL):
            if any(c.verdict == v for c in self.controls):
                return v
        return PASS

    @property
    def tone(self) -> str:
        return TONE[self.verdict]

    @property
    def counts(self) -> dict[str, int]:
        return {v: sum(1 for c in self.controls if c.verdict == v) for v in VERDICTS}


@dataclass
class Change:
    control: Control
    before: str
    after: str

    @property
    def better(self) -> bool:
        order = (FAIL, PARTLY, UNKNOWN, MANUAL, PASS)
        return order.index(self.after) > order.index(self.before)


@dataclass
class Comparison:
    """The same scheme judged from the data as it stood on an earlier day."""

    since: datetime
    available: bool
    note: str = ""  # why there's nothing to compare
    data_from: str | None = None  # the oldest run the earlier verdicts rest on
    changes: list[Change] = field(default_factory=list)
    counts_then: dict[str, int] = field(default_factory=dict)
    caveat: str = ""  # accepted risks that may be missing from that day's verdicts

    @property
    def improved(self) -> list[Change]:
        return [c for c in self.changes if c.better]

    @property
    def worsened(self) -> list[Change]:
        return [c for c in self.changes if not c.better]


@dataclass
class SchemeResult:
    scheme: Scheme
    tenant: dict
    generated_at: datetime
    oldest_data: str | None
    themes: list[ThemeResult]
    sheet: questionnaires.Sheet | None = None  # the form's questions answered, when the scheme has one
    since: Comparison | None = None
    all_year: story.AllYear | None = None  # whether the policies its controls rest on were on all year
    nothing_here: list[ControlResult] = field(default_factory=list)  # about something the client doesn't have

    @property
    def not_read(self) -> list[ControlResult]:
        """The settings Office Sentry reads elsewhere and couldn't here."""
        return [c for c in self.controls if c.verdict == UNKNOWN]

    @property
    def tally(self) -> list[tuple[str, str, int]]:
        """Every verdict found as (verdict, its word, count). What a scheme lists as unread is counted as that."""
        n = self.counts
        n[UNKNOWN] += len(self.scheme.unread)
        return [(v, self.scheme.say(v), n[v]) for v in VERDICTS if n[v]]

    @property
    def controls(self) -> list[ControlResult]:
        return [c for t in self.themes for c in t.controls]

    @property
    def by_key(self) -> dict[str, ControlResult]:
        return {c.control.key: c for c in self.controls}

    @property
    def counts(self) -> dict[str, int]:
        return {v: sum(1 for c in self.controls if c.verdict == v) for v in VERDICTS}

    @property
    def to_fix(self) -> list[ControlResult]:
        """Failing controls, auto-fail ones first."""
        return sorted((c for c in self.controls if c.verdict == FAIL), key=lambda c: not c.control.autofail)

    @property
    def to_review(self) -> list[ControlResult]:
        return [c for c in self.controls if c.verdict == PARTLY]

    @property
    def manual(self) -> list[ControlResult]:
        return [c for c in self.controls if c.verdict == MANUAL]

    @property
    def judged(self) -> int:
        """Controls Microsoft 365 could judge."""
        return sum(1 for c in self.controls if c.verdict in (PASS, FAIL, PARTLY))

    @property
    def left_out(self) -> int:
        """The controls this copy leaves out what the data shows for."""
        return sum(c.verdict == MANUAL and c.answer is not None and c.answer.left_out for c in self.controls)

    @property
    def headline(self) -> Verdict:
        """The verdict, and that this copy leaves something out when it does: it can't say all is well then."""
        v = self._verdict
        if not self.left_out:
            return v
        controls = plural(self.left_out, "control")
        said = f"This copy leaves out what the data shows for {controls}. Your IT provider has the full pack."
        if self.counts[FAIL] or self.counts[PARTLY] or not self.judged:
            return Verdict(v.tone, v.label, v.headline, said)
        passes = f"Every control judged in this copy passes for {self.tenant['name']}"
        if n := self.counts[UNKNOWN]:
            passes += f"; {plural(n, 'control')} couldn't be checked yet"
        return Verdict("info", "Not a full copy", f"{passes}.", said)

    @property
    def _settings_verdict(self) -> Verdict:
        """For a scheme that lists what isn't read: how many are met of those that were read, and always how many
        weren't, so that it can't be taken for the whole of it."""
        n, name, s = self.counts, self.tenant["name"], self.scheme
        more = f"{len(s.unread)} more"
        where = "The settings Office Sentry can't read are listed under their own heading."
        if not self.judged:
            said = f"None of Microsoft's settings have been read for {name} yet, and {more} can't be read at all."
            return Verdict("medium", "Not read yet", said, where)
        parts = [f"{n[v]} {s.say(v).lower()}" for v in (FAIL, PARTLY) if n[v]]
        if n[UNKNOWN]:
            parts.append(f"{n[UNKNOWN]} couldn't be read this time")
        parts.append(f"{more} can't be read by Office Sentry")
        met = f"{name} meets {n[PASS]} of the {plural(len(self.controls), s.noun)} Office Sentry can check"
        headline = f"{met}: {', '.join(parts[:-1])}, and {parts[-1]}." if parts[1:] else f"{met}, and {parts[0]}."
        if n[FAIL]:
            return Verdict("high", "Settings to change", headline, where)
        if n[PARTLY]:
            return Verdict("medium", "Partly met", headline, where)
        return Verdict("info", "Met where read", headline, where)

    @property
    def _verdict(self) -> Verdict:
        if self.scheme.unread:
            return self._settings_verdict
        n, name, short = self.counts, self.tenant["name"], self.scheme.short
        if n[FAIL]:
            what = plural(n[FAIL], "control")
            if self.scheme.strict:
                goal = self.scheme.goal or f"applying for {short}"
                return Verdict("critical", "Not ready", f"{name} has {what} to fix before {goal}.")
            return Verdict("critical" if n[FAIL] > 2 else "high", "Gaps to close", f"{name} has {what} not in place.")
        if n[PARTLY]:
            label = "Nearly ready" if self.scheme.strict else "Mostly in place"
            return Verdict("medium", label, f"{name} has {plural(n[PARTLY], 'control')} with gaps to review.")
        if n[UNKNOWN] and not n[PASS]:
            return Verdict("medium", "Not collected yet", f"Nothing has been collected for {name} yet.")
        if n[UNKNOWN]:
            return Verdict(
                "medium",
                "Nearly there",
                f"Every control Microsoft 365 could judge passes for {name}; "
                f"{plural(n[UNKNOWN], 'control')} couldn't be checked yet.",
            )
        tail = f", and {plural(n[MANUAL], 'control')} need evidence from outside Microsoft 365" if n[MANUAL] else ""
        return Verdict("ok", "Passes", f"Every control Microsoft 365 can judge passes for {name}{tail}.")

    @property
    def breakdown(self) -> list[tuple[str, int, str]]:
        """Every control once, for the PDF's bar: (label, count, report.css tone)."""
        n = {v: count for v, _, count in self.tally}
        return [(self.scheme.say(v), n.get(v, 0), REPORT_TONE[v]) for v in VERDICTS if n.get(v) or v in (PASS, FAIL)]


def _for_admins(policy: dict) -> bool:
    users = (policy.get("conditions") or {}).get("users") or {}
    return coverage.requires_mfa(policy) and bool(users.get("includeRoles"))


# The Conditional Access policies behind a control, by the checks that judge it. Auditors and insurers ask whether these
# were on for the whole year.
YEAR_ROUND: dict[str, Callable[[dict], bool]] = {
    "mfa_enforced": coverage.requires_mfa_everywhere,
    "admins_ca_mfa": _for_admins,
    "legacy_auth_blocked": coverage.blocks_legacy,
    "device_code_blocked": coverage.blocks_device_code,
    "ca_device_required": coverage.requires_device,
}

YEAR_ROUND_TOPICS = {
    "mfa_remote": ("mfa_enforced",),
    "mfa_privileged": ("mfa_enforced", "admins_ca_mfa"),
    "legacy_auth": ("legacy_auth_blocked",),
}


def _all_year(ctx: Context, scheme: Scheme) -> story.AllYear | None:
    """The last 12 months of the policies behind the scheme's controls, or None when it has none. A check this copy
    leaves out isn't in ``ctx.results``, and neither are its policies in this."""
    named = {key for c in scheme.controls for key in (*c.rules, *c.licensed, *YEAR_ROUND_TOPICS.get(c.topic, ()))}
    tests = [test for key, test in YEAR_ROUND.items() if key in named and key in ctx.results]
    if not tests:
        return None
    try:
        return story.all_year(ctx.snap, ctx.generated_at, lambda p: any(test(p) for test in tests))
    except Exception:  # the verdicts don't rest on it
        log.exception("The last 12 months of tenant %s's policies can't be read", ctx.tenant["id"])
        return None


def _build(ctx: Context, scheme: Scheme, opens: Callable[[str], bool] | None = None) -> SchemeResult:
    """``opens`` says which reports the reader opens; without it, nobody a setting would reach is named."""
    themes = [ThemeResult(t, [judge(c, scheme, ctx) for c in t.controls]) for t in scheme.themes]
    nothing_here = [c for t in themes for c in t.controls if c.verdict == NOTHING_HERE]
    if nothing_here:
        for t in themes:
            t.controls = [c for c in t.controls if c.verdict != NOTHING_HERE]
        themes = [t for t in themes if t.controls]

    def shown(who: Reach | None) -> Reach | None:
        return who if who and opens is not None and (not who.report or opens(who.report)) else None

    for c in (c for t in themes for c in t.controls):
        c.reach, c.missed = shown(c.reach), shown(c.missed)
    sheet = None
    if scheme.questions:
        pack = _Pack(ctx)
        sheet = questionnaires.sheet(pack, scheme.questions)
    return SchemeResult(scheme, ctx.tenant, ctx.generated_at, ctx.oldest_data, themes, sheet, nothing_here=nothing_here)


@dataclass
class _Pack:
    """What ``questionnaires.sheet`` needs of an evidence pack."""

    ctx: Context

    @property
    def answers(self) -> list[Answer]:
        return list(self.ctx.answers.values())

    @property
    def tenant(self) -> dict:
        return self.ctx.tenant

    @property
    def generated_at(self) -> datetime:
        return self.ctx.generated_at

    @property
    def oldest_data(self) -> str | None:
        return self.ctx.oldest_data


def assess(
    conn,
    tenant,
    key: str,
    now: datetime | None = None,
    since: datetime | None = None,
    held_back: Collection[str] = (),
    opens: Callable[[str], bool] | None = None,
) -> SchemeResult:
    """Scheme ``key`` judged for ``tenant`` from the latest data; with ``since``, compared with that day. ``opens`` is
    ``_build``'s."""
    scheme = SCHEMES[key]
    ctx = context(conn, tenant, now, held_back=held_back)
    result = _build(ctx, scheme, opens)
    result.all_year = _all_year(ctx, scheme)
    if since is not None:
        result.since = compare(conn, tenant, scheme, result, since, held_back)
    return result


def assess_all(conn, tenant, now: datetime | None = None, held_back: Collection[str] = ()) -> list[SchemeResult]:
    """Every scheme for one tenant, from one evaluation of the checks (the Evidence page's cards)."""
    ctx = context(conn, tenant, now, held_back=held_back)
    return [_build(ctx, s) for s in SCHEMES.values()]


def compare(
    conn, tenant, scheme: Scheme, result: SchemeResult, since: datetime, held_back: Collection[str] = ()
) -> Comparison:
    then = context(conn, tenant, since, as_of=since, held_back=held_back)
    if not then.snap.runs:
        first = state_history.earliest(conn, tenant["id"])
        when = f"{since.day} {since:%B %Y}"
        note = f"No data from {when}: the oldest data held is from {_day(first)}." if first else "No data is held."
        return Comparison(since, False, note)
    before = _build(then, scheme)
    now_by, then_by = result.by_key, before.by_key
    changes = [
        Change(c.control, then_by[k].verdict, c.verdict)
        for k, c in now_by.items()
        if k in then_by and then_by[k].verdict != c.verdict
    ]
    return Comparison(
        since,
        True,
        data_from=then.oldest_data,
        changes=changes,
        counts_then=before.counts,
        caveat=may_miss(conn, since.strftime(ISO)),
    )


def _day(value: str | None) -> str:
    if not value:
        return ""
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return f"{when.day} {when:%B %Y}"


# -- Figures schemes can quote -----------------------------------------------------------------


def figures_mfa_users(ctx: Context) -> list[tuple[str, object]]:
    """MFA registration and enforcement across users, as a form or assessor wants it quoted."""
    out: list[tuple[str, object]] = []
    checked, pct = ctx.snap.metric("mfa.users_checked"), ctx.snap.metric("mfa.registered_pct")
    if pct is not None and checked:
        out.append(("Users who can do MFA", f"{pct:g}% of {int(checked)}"))
    defaults = ctx.snap.objects("conditional_access", "security_defaults")
    if defaults and defaults[0].get("isEnabled"):
        out.append(("Security Defaults", "on (MFA required for everyone)"))
        return out
    cov = coverage.user_coverage(ctx.snap)
    if cov:
        out.append(("Accounts covered by an enforced MFA policy", f"{sum(c.mfa for c in cov)} of {len(cov)}"))
        missing = sorted(c.label for c in cov if not c.mfa)
        if missing:
            out.append(("Not covered", ", ".join(missing[:GAP_LIMIT]) + (" …" if len(missing) > GAP_LIMIT else "")))
    return out


def figures_admins(ctx: Context) -> list[tuple[str, object]]:
    out: list[tuple[str, object]] = []
    admins = ctx.snap.metric("admins.privileged_principals")
    if admins is not None:
        out.append(("Accounts holding privileged roles", int(admins)))
    r = ctx.results.get("admins_ca_mfa")
    if r is not None and r.status == "fail":
        if missing := {f.subject for f in r.findings if not f.seen}:
            out.append(("Admins with no MFA policy", len(missing)))
    r = ctx.results.get("admin_mfa")
    if r is not None and r.status == "fail":
        out.append(("Admins with no MFA method registered", len({f.subject for f in r.findings})))
    return out


def figures_admin_changes(ctx: Context) -> list[tuple[str, object]]:
    """That somebody looks at the changes worth a second look: how many there were in the audit log's last 30 days, and
    how many of them the team confirmed (``expected_changes.py``)."""
    from .. import adminactivity, expected_changes

    found = expected_changes.actions(ctx.snap, ctx.generated_at)
    if found is None:
        return []
    since = ctx.generated_at - timedelta(days=adminactivity.WINDOW_DAYS)
    recent = [a for a in found if a.review and (at := parse_ts(a.time)) and at >= since]
    words = expected_changes.words(ctx.snap.conn, ctx.snap.tenant["id"], ctx.snap.as_of)
    return [
        ("Admin changes worth a second look, last 30 days", len(recent)),
        ("Of which confirmed as expected", sum(words.on(a) is not None for a in recent)),
    ]


def figures_devices(ctx: Context) -> list[tuple[str, object]]:
    from .. import devices

    out: list[tuple[str, object]] = []
    managed = devices.objects(ctx.snap, "managed_device")
    if managed is not None:
        computers = [d for d in managed if devices.is_computer(d)]
        out.append(("Computers managed by Intune", len(computers)))
        # As the check counts them (``device_encryption``): what people own themselves isn't the client's to encrypt.
        if company := [d for d in computers if not devices.is_personal(d)]:
            encrypted = sum(1 for d in company if d.get("isEncrypted"))
            out.append(("Company computers encrypted", f"{encrypted:,} of {len(company):,}"))
    r = ctx.results.get("supported_windows")
    if r is not None and r.status == "fail":
        ended = {f.subject for f in r.findings if f.severity != "low"}
        soon = {f.subject for f in r.findings if f.severity == "low"}
        if ended:
            out.append(("Windows computers out of support", len(ended)))
        if soon:
            out.append((f"Reaching end of support within {devices.SOON_DAYS} days", len(soon)))
    r = ctx.results.get("device_compliance")
    if r is not None and r.status == "fail":
        out.append(("Not compliant", len({f.subject for f in r.findings})))
    return out
