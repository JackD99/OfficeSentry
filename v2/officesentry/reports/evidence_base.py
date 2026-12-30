"""The parts of an evidence answer: answers, questions, sources and the helpers that build them.

``evidence_answers`` (the core topics, overrides) and ``evidence_topics`` (the
rest) both build on this module.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from .. import coverage, formatting, happened, our_name, outsiders, phishing
from ..checks import RuleResult
from ..checks.base import _names
from ..checks.identity import _ca_data, _privileged_users, mfa_for_all_policies, role_gaps
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from .views import anchor, slug

YES, PARTLY, NO, NOT_KNOWN = "Yes", "Partly", "No", "Not known"
ANSWERS = (YES, PARTLY, NO, NOT_KNOWN)
MAX_NOTE = 1000
OLD = "Over a year old, so check it's still right before anyone signs."
BLANK = re.compile(r"\[[^\[\]]+\]")  # a [part to fill in] in a template or a saved answer


NONE_SAVED = "none"


def saved_version(*parts) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:24]


@dataclass(frozen=True)
class Source:
    """Where the evidence for an answer is: a detail report's table, or a control further down the pack."""

    label: str
    report: str = ""  # data_reports key
    table: str = ""  # section title in that report
    control: str = ""  # evidence.CONTROLS key

    @property
    def anchor(self) -> str:
        return anchor(slug(self.table)) if self.table else ""


@dataclass(frozen=True)
class Override:
    answer: str
    note: str
    set_by: str
    set_at: str
    suggested: str  # what Office Sentry suggested when it was set
    confirmed_by: str = ""  # who last said it's still right, and when
    confirmed_at: str = ""
    standard: bool = False  # the MSP's standard answer (standard_answers.py), not one saved for this client
    old: bool = False  # nobody has written or confirmed it for over a year
    ours: str = our_name.UNNAMED  # what a client is told in place of whoever wrote or confirmed it

    def who(self, verb: str, day: Callable[[str], str] = formatting.day, named: bool = False) -> str:
        """Who gave the answer and when: "Set by Harbour IT on 3 Mar 2026, confirmed on 1 Apr 2027". ``named``, for the
        team alone: "Set by ann on 3 Mar 2026, confirmed by bob on 1 Apr 2027"."""
        by, again = (self.set_by, f" by {self.confirmed_by}") if named else (self.ours, "")
        said = f"{'Standard answer, written' if self.standard else verb} by {by} on {day(self.set_at)}"
        return said + (f", confirmed{again} on {day(self.confirmed_at)}" if self.confirmed_by else "")

    def cell(self, day: Callable[[str], str]) -> str:
        """The same for a spreadsheet's column."""
        said = f"{our_name.starting(self.ours)}, {day(self.set_at)}" + (" (standard answer)" if self.standard else "")
        if self.confirmed_by:
            said += f"; confirmed {day(self.confirmed_at)}"
        return said + (f". {OLD}" if self.old else "")


@dataclass(frozen=True)
class Standard:
    """One of the MSP's standard answers (``standard_answers.py``)."""

    key: str
    answer: str
    note: str
    new_clients: bool
    written_by: str
    written_at: str
    confirmed_by: str
    confirmed_at: str
    old: bool
    used: bool = False  # for the client it was loaded for
    ours: str = our_name.UNNAMED  # as ``Override.ours``

    def as_override(self, suggested: str) -> Override:
        """This answer standing in for one saved for the client, marked as the standard one."""
        return Override(
            self.answer,
            self.note,
            self.written_by,
            self.written_at,
            suggested,
            self.confirmed_by,
            self.confirmed_at,
            standard=True,
            ours=self.ours,
        )

    @property
    def said(self) -> str:
        """Who wrote it and when, and who confirmed it, for the team."""
        return self.as_override("").who("", named=True)

    @property
    def version(self) -> str:
        """The words and who stands by them: what somebody confirming it was looking at."""
        return saved_version(
            self.answer, self.note, self.written_by, self.written_at, self.confirmed_by, self.confirmed_at
        )


@dataclass(frozen=True)
class Seen:
    """What the data does show for a question it can't answer in full, for the engineer to finish."""

    said: str  # a sentence for whoever fills the answer in
    text: str = ""  # the text to paste, with the [parts] left to fill in; blank keeps the question's template
    worry: bool = False  # it argues against a Yes


@dataclass
class Answer:
    key: str
    question: str
    suggested: str
    why: str
    source: Source | None = None
    override: Override | None = None
    topic: Question | None = None
    as_of: str | None = None  # when the data behind the suggestion was collected (the oldest run it uses)
    seen: Seen | None = None  # the part the data does show, when the rest is the engineer's to answer
    left_out: bool = False  # this copy doesn't have what the data shows (evidence_devices.leave_out)
    standard: Standard | None = None  # the MSP's standard answer to this, whether or not this client's forms use it

    @property
    def answer(self) -> str:
        return self.override.answer if self.override else self.suggested

    @property
    def own(self) -> Override | None:
        """The answer somebody saved for this client."""
        return self.override if self.override and not self.override.standard else None

    @property
    def own_version(self) -> str:
        """Which saved answer a page showed, "none" without one, so a later save can't replace one nobody saw."""
        o = self.own
        return saved_version(o.answer, o.note, o.set_by, o.set_at, o.confirmed_at) if o else NONE_SAVED

    @property
    def standard_waits(self) -> str:
        """Why the standard answer chosen for this client isn't filled in: "old" or "data" (what Microsoft 365 shows
        argues against it). "" when it's used, or wouldn't be anyway."""
        if self.standard is None or not self.standard.used or self.override or not self.needs_input or self.left_out:
            return ""
        return "data" if self.seen and self.seen.worry else "old" if self.standard.old else ""

    @property
    def needs_confirming(self) -> bool:
        """An answer over a year old is on this form, or kept off it until somebody confirms it."""
        return bool(self.override and self.override.old) or self.standard_waits == "old"

    @property
    def data_changed(self) -> bool:
        """The suggestion now differs from the one the override was set against."""
        return bool(self.override) and self.override.suggested != self.suggested

    @property
    def needs_input(self) -> bool:
        """Microsoft 365 can't answer this (or hasn't yet), and nobody has answered it for this tenant."""
        if self.override or self.topic is None:
            return False
        return self.topic.outside or (self.suggested == NOT_KNOWN and bool(self.topic.template))

    @property
    def text(self) -> str:
        """What to paste into the form: the saved answer, the fill-in template, or the wording plus the evidence."""
        if self.override and self.override.note:
            return self.override.note
        if self.needs_input:
            return (self.seen.text if self.seen else "") or self.topic.template
        lead = self.topic.lead.get(self.answer, "") if self.topic else ""
        if self.override and self.override.answer != self.suggested:
            return lead  # the evidence argued for a different answer
        return " ".join(p for p in (lead, self.why) if p)

    @property
    def blanks(self) -> list[str]:
        """The [parts] of the text still to fill in."""
        return BLANK.findall(self.text)


@dataclass(frozen=True)
class Question:
    """One topic questionnaires ask about. Question sets (``questionnaires.SETS``) word it their own way."""

    key: str
    question: str
    answer: Callable  # (snap, results by rule key) -> (answer, justification), and Seen when it's only part
    source: Source | None = None
    lead: dict = field(default_factory=dict)  # answer -> the opening sentence of the text to paste, in form wording
    beyond: str = ""  # the part of the question Microsoft 365 can't show, for the engineer to check
    template: str = ""  # the engineer's text to fill in when the data can't answer: [parts] in brackets
    collectors: tuple[str, ...] = ()  # where the data comes from, for the evidence date
    kind: str = "yesno"  # or "text": the form asks for a list or a description, not a yes or no
    outside: bool = False  # Microsoft 365 can't answer this at all


# -- Helpers -------------------------------------------------------------------------------


def _sentence(text: str) -> str:
    text = (text or "").strip()
    return (text[:1].upper() + text[1:] + ("" if text.endswith(".") else ".")) if text else ""


def _quoted(names) -> str:
    return ", ".join(f'"{n}"' for n in names)


def _not_checked(r: RuleResult) -> str:
    title = r.title if r.title[1:2].isupper() else r.title[:1].lower() + r.title[1:]  # "SMTP AUTH" keeps its capital
    return f"Not checked: {title} ({r.summary.rstrip('.')})."


def _from_checks(results: dict[str, RuleResult], keys: tuple[str, ...]) -> tuple[str, str]:
    """All checks pass: Yes; all fail: No; some of each: Partly. Not known when none could run, or when those that
    ran pass but another couldn't: that isn't a Yes, and nothing was found that would make it a Partly."""
    found = [results[k] for k in keys if k in results]
    ran = [r for r in found if r.status != "unavailable"]
    if not ran:
        reason = found[0].summary if found else "The data hasn't been collected yet"
        return NOT_KNOWN, _sentence(reason)
    good = [r for r in ran if r.status in ("pass", "accepted")]
    bad = [r for r in ran if r.status not in ("pass", "accepted")]
    # Set as it should be, with somebody who got past it all the same: some of it is in place.
    partly = [r for r in bad if r.findings and all(f.seen for f in r.findings)]
    parts = [
        _sentence(r.summary) if r.status == "pass" else f"{r.title}: exceptions accepted as a documented risk."
        for r in good
    ] + [_sentence(r.summary) for r in bad]
    missed = [r for r in found if r.unchecked]
    parts += [_not_checked(r) for r in missed]
    answer = PARTLY if bad and (good or partly) else NO if bad else NOT_KNOWN if missed else YES
    return answer, " ".join(parts)


def got_past(r: RuleResult) -> str:
    """What happened although the setting a check reads should stop it (``Finding.seen``), as a sentence that counts who
    it was ("But 2 accounts still signed in with ..."), or "" when nothing did. An answer goes to auditors and insurers,
    who don't open the client's sign-ins, so who it was stays in the check's findings."""
    if r.status != "fail" or not any(f.seen for f in r.findings):
        return ""
    if r.say and not all(f.seen for f in r.findings):
        said = r.summary_of([f for f in r.findings if f.seen])
        return f"But {said}."
    _, _, happened_all_the_same = r.summary.rpartition(", but ")
    return f"But {happened_all_the_same.rstrip('.')}."


def _users(snap: TenantSnapshot) -> dict[str, dict]:
    return {u["_id"]: u for u in snap.objects("users", "user") or [] if u.get("_id")}


def _excluded(label: str, glass: bool) -> str:
    return f"{label} (break-glass)" if glass else label


# -- The questions -------------------------------------------------------------------------


def _mfa_everyone(snap: TenantSnapshot, results: dict[str, RuleResult]):
    r = results.get("mfa_enforced")
    defaults, policies = _ca_data(snap)
    if r is None or r.status == "unavailable" or defaults is None:
        return NOT_KNOWN, _sentence(r.summary if r else "Conditional Access data hasn't been collected yet")
    if defaults:
        said = "Security Defaults are on, which require MFA for every user signing in to email and cloud apps"
        return YES, said + happened.alone("they decide when to ask") + "."
    covering = mfa_for_all_policies(policies)
    pct = snap.metric("mfa.registered_pct")
    registered = f" {pct:g}% of checked users can do MFA." if pct is not None else ""
    if not covering:
        report_only = [p for p in policies if p.get("state") == "enabledForReportingButNotEnforced"]
        tail = f" {plural(len(report_only), 'policy')} only in report-only mode." if report_only else ""
        left_out = coverage.apps_left_out(policies, "mfa", _names(snap))
        return NO, (
            "No enabled Conditional Access policy requires MFA for all users and apps, and Security "
            "Defaults are off." + (f" {left_out}" if left_out else "") + tail + registered
        )
    names = _names(snap)
    people, groups = {}, {}
    for p in covering:
        spec = (p.get("conditions") or {}).get("users") or {}
        for uid in spec.get("excludeUsers") or []:
            if uid == "GuestsOrExternalUsers":
                groups.setdefault("guests", "Guests and external users")
            else:
                people.setdefault(uid, names.get(uid, uid))
        for gid in spec.get("excludeGroups") or []:
            groups.setdefault(gid, f"{names.get(gid, gid)} (group)")
        if spec.get("excludeGuestsOrExternalUsers"):
            groups.setdefault("guests", "Guests and external users")
    by = f"Enforced by Conditional Access ({_quoted(coverage.policy_name(p) for p in covering)})"
    # As the check: leaving out admin roles is a gap only for the people no other policy requires MFA of.
    for g in role_gaps(snap, covering, policies, names):
        groups[f"roles:{g.policy.get('id')}"] = f"{', '.join(g.people)} (through the {', '.join(g.roles)} role)"
    if past := got_past(r):
        left = f", with {plural(len(people) + len(groups), 'exclusion')} to review" if people or groups else ""
        return PARTLY, f"{by}{left}. {past}"
    if not people and not groups:
        if any(((p.get("conditions") or {}).get("users") or {}).get("excludeRoles") for p in covering):
            return YES, f"{by} for all users and apps. The admin roles it leaves out are covered by another policy."
        return YES, f"{by} for all users and apps, with no exclusions.{_rests_on(r)}"
    glass = coverage.break_glass(snap, people)
    listed = [_excluded(label, uid in glass) for uid, label in sorted(people.items(), key=lambda kv: kv[1].lower())]
    listed += sorted(groups.values(), key=str.lower)
    others = len(people.keys() - glass)
    exclusions = plural(len(people) + len(groups), "exclusion")
    if groups or others:  # Yes only when every exclusion is a break-glass account
        return PARTLY, f"{by}, but with {exclusions} to review: {', '.join(listed)}."
    return YES, f"{by} for everyone except {plural(len(listed), 'named exclusion')}: {', '.join(listed)}."


def _mfa_admins(snap: TenantSnapshot, results: dict[str, RuleResult]):
    r = results.get("admins_ca_mfa")
    defaults, policies = _ca_data(snap)
    admins = _privileged_users(snap)
    if r is None or r.status == "unavailable" or defaults is None or admins is None:
        return NOT_KNOWN, _sentence(r.summary if r else "Needs Conditional Access and admin role data")
    if defaults:
        return YES, "Security Defaults are on, which require MFA for every admin role" + happened.alone() + "."
    d = coverage.directory(snap)
    seen, missing = {}, []
    for a in admins:
        pid = a["principalId"]
        if a.get("principalType") != "user" or pid in seen or a.get("accountEnabled") is False:
            continue
        label = a.get("userPrincipalName") or a.get("displayName") or pid
        c = coverage.coverage_for(pid, label, a.get("userType") or "Member", policies, d)
        seen[pid] = c
        if not c.mfa:
            missing.append((pid, c))
    if not seen:
        return NOT_KNOWN, "No active admin accounts were found to check."
    policy_names = sorted({n for c in seen.values() for n in c.mfa_policies})
    by = f" by {_quoted(policy_names)}" if policy_names else ""
    covered = len(seen) - len(missing)
    past = got_past(r)
    if not missing:
        required = f"All {plural(len(seen), 'active admin account')} are required to use MFA{by}."
        return (PARTLY, f"{required} {past}") if past else (YES, required + _rests_on(r))
    glass = coverage.break_glass(snap, {pid: c.label for pid, c in missing})

    def why(pid, c, mark: bool) -> str:
        where = f"excluded from {_quoted(c.excluded_from)}" if c.excluded_from else "no MFA policy applies"
        return f"{c.label} ({'break-glass, ' if mark and pid in glass else ''}{where})"

    if len(glass) == len(missing) and covered and not past:
        return YES, (
            f"{covered} of {plural(len(seen), 'active admin account')} are required to use MFA{by}; "
            f"the exception is {plural(len(missing), 'break-glass account')}: "
            f"{', '.join(why(pid, c, False) for pid, c in missing)}."
        )
    named = [why(pid, c, True) for pid, c in missing]
    answer = PARTLY if covered else NO
    return answer, (
        f"{covered} of {plural(len(seen), 'active admin account')} are required to use MFA{by}. "
        f"Not covered: {', '.join(named)}." + (f" {past}" if past else "")
    )


def _rests_on(r: RuleResult) -> str:
    """The end of a passing check's summary that says whether anything recorded backs the setting up."""
    said = r.summary.partition(" (from the setting alone")[2]
    return f" This comes from the setting alone{said.removesuffix(')')}." if said else ""


def _legacy(snap: TenantSnapshot, results: dict[str, RuleResult]):
    r, smtp = results.get("legacy_auth_blocked"), results.get("smtp_auth")
    if r is None or r.status == "unavailable":
        return NOT_KNOWN, _sentence(r.summary if r else "Conditional Access data hasn't been collected yet")
    if got_past(r):  # the summary has it
        return PARTLY, _sentence(r.summary) + (f" {_sentence(smtp.summary)}" if smtp and got_past(smtp) else "")
    if r.status == "fail":
        return NO, _sentence(r.summary) + " No enabled policy blocks legacy sign-in for all users."
    why = _sentence(r.summary)
    if smtp and got_past(smtp):
        return PARTLY, f"{why} {_sentence(smtp.summary)}"
    if smtp and smtp.status == "fail":
        return PARTLY, f"{why} SMTP AUTH (password-only mail sending) is still allowed: {smtp.summary.rstrip('.')}."
    if smtp and smtp.status == "accepted":
        return YES, f"{why} SMTP AUTH exceptions are accepted as a documented risk."
    if smtp and smtp.status == "pass":
        return YES, f"{why} {_sentence(smtp.summary)}"
    if smtp and smtp.unchecked:
        return NOT_KNOWN, f"{why} {_not_checked(smtp)}"
    return YES, why


def _separate_admins(snap: TenantSnapshot, results: dict[str, RuleResult]):
    """An admin account that holds a licence (not a free one) or a user mailbox looks like someone's everyday
    account."""
    admins = _privileged_users(snap)
    users = snap.objects("users", "user")
    if admins is None or users is None:
        return NOT_KNOWN, "Admin role and user data haven't been collected yet."
    by_id = {u["_id"]: u for u in users}
    mailboxes, free = coverage.user_mailboxes(snap), coverage.free_skus(snap)
    people = {
        a["principalId"]: a.get("userPrincipalName") or a.get("displayName") or a["principalId"]
        for a in admins
        if a.get("principalType") == "user" and a.get("accountEnabled") is not False and a.get("userType") != "Guest"
    }
    if not people:
        return NOT_KNOWN, "No active admin accounts were found to check."
    daily = sorted(
        label for pid, label in people.items() if coverage.licensed(by_id.get(pid) or {}, free) or pid in mailboxes
    )
    if not daily:
        return YES, (
            f"None of the {plural(len(people), 'admin account')} holds a licence or a mailbox, so they "
            "aren't used for everyday work."
        )
    answer = NO if len(daily) == len(people) else PARTLY
    one = len(daily) == 1
    looks = "it looks like an everyday account" if one else "they look like everyday accounts"
    return answer, (
        f"{len(daily)} of {plural(len(people), 'admin account')} also {'has' if one else 'have'} a "
        f"licence or mailbox, so {looks}: {', '.join(daily)}."
    )


def _forwarding(snap: TenantSnapshot, results: dict[str, RuleResult]):
    policy, forwards = results.get("auto_forward_policy"), results.get("external_forwarding")
    if policy is None or policy.status == "unavailable":
        return _from_checks(results, ("auto_forward_policy", "external_forwarding"))
    if policy.status == "fail":
        return NO, _sentence(policy.summary) + (
            f" {_sentence(forwards.summary)}" if forwards and forwards.status == "fail" else ""
        )
    if forwards and forwards.status == "fail":
        return PARTLY, f"{_sentence(policy.summary)} But {forwards.summary[:1].lower() + forwards.summary[1:]} found."
    if forwards and forwards.unchecked:
        return NOT_KNOWN, f"{_sentence(policy.summary)} {_not_checked(forwards)}"
    return YES, " ".join(_sentence(r.summary) for r in (policy, forwards) if r and r.status in ("pass",)) or _sentence(
        policy.summary
    )


def _checks(*keys: str):
    return lambda snap, results: _from_checks(results, keys)


def _guests(snap: TenantSnapshot, results: dict[str, RuleResult]):
    """Evidence that guest access is reviewed: no long-inactive guests, no forgotten invitations and, where the
    licence includes access reviews, one that covers guests and is acted on."""
    answer, why = _guests_kept_up(snap, results)
    reviewed = results.get("guest_access_reviews")
    if reviewed is None or reviewed.status not in ("pass", "fail") or not _has_guests(snap):
        return answer, why
    if reviewed.status == "fail" and answer == YES:
        answer = PARTLY
    return answer, f"{why} {_sentence(reviewed.summary)}"


def _has_guests(snap: TenantSnapshot) -> bool:
    return any(outsiders.is_guest(u) for u in snap.objects("users", "user") or [])


def _guests_kept_up(snap: TenantSnapshot, results: dict[str, RuleResult]):
    users = snap.objects("users", "user")
    pending = results.get("pending_guests")
    stale = results.get("stale_users")
    if users is None:
        return NOT_KNOWN, "User data hasn't been collected yet."
    guests = [u for u in users if outsiders.from_outside(u)]
    ids = {u["_id"] for u in guests}
    stale_guests = [f.subject for f in (stale.findings if stale else []) if f.object_id in ids]
    stale_known = stale is not None and stale.status != "unavailable"
    if not stale_known:
        return (
            NOT_KNOWN,
            f"{outsiders.counted(guests, 'guest account')}; sign-in activity isn't available to show review.",
        )
    problems = []
    if stale_guests:
        problems.append(
            f"{plural(len(stale_guests), 'guest')} inactive for 90+ days or never signed in "
            f"({', '.join(stale_guests[:3])}{', …' if len(stale_guests) > 3 else ''})"
        )
    if pending and pending.status == "fail":
        problems.append(pending.summary[:1].lower() + pending.summary[1:])
    if not guests:
        return YES, "There are no guest accounts."
    if not problems and pending and pending.unchecked:
        return NOT_KNOWN, f"{outsiders.counted(guests, 'guest account')}. {_not_checked(pending)}"
    if not problems:
        return (
            YES,
            f"{outsiders.counted(guests, 'guest account')}, none inactive for 90+ days and no stale invitations.",
        )
    answer = PARTLY if len(stale_guests) < len(guests) else NO
    return answer, f"{outsiders.counted(guests, 'guest account')}: {'; '.join(problems)}."


def _outside(text: str):
    return lambda snap, results: (NOT_KNOWN, text)


def gap(key: str, question: str, why: str, template: str, beyond: str = "", kind: str = "yesno") -> Question:
    """A topic Microsoft 365 can't answer: the engineer fills in ``template`` for each client."""
    return Question(key, question, _outside(why), template=template, beyond=beyond, kind=kind, outside=True)


RECORDS = "Answer from the training provider's records."
ENOUGH = 80  # % of staff reached, and of training finished, for a Yes


def _training(snap: TenantSnapshot, results: dict[str, RuleResult]):
    """Yes or Partly only where Microsoft Defender's simulations show regular training: two or more in the last year
    that reached at least half the staff. Anything less says little about how the client trains people, so the
    engineer answers."""
    status = phishing.status(snap) or {}
    if status.get("state") != "read" or phishing.PART_FAILED in (
        status.get(phishing.RESULTS),
        status.get(phishing.TRAINING),
    ):
        return NOT_KNOWN, f"Training isn't visible in this client's Microsoft 365 data. {RECORDS}"
    ran = phishing.simulations(snap)
    if not ran:
        return NOT_KNOWN, f"No phishing simulations were run from Microsoft Defender in the last 12 months. {RECORDS}"
    people = phishing.people(snap)
    staff = phishing.staff(snap)
    reached = sum(p.staff and p.sent > 0 for p in people)
    sent = (
        f"{plural(len(ran), 'phishing simulation')} in the last 12 months reached {reached} of "
        f"{plural(staff, 'licensed account')}"
    )
    if len(ran) < 2 or not staff or reached < staff / 2:
        return NOT_KNOWN, f"{sent}, too few to show regular training. {RECORDS}"
    given = [t for p in people if not p.left for t in p.trainings]
    done = sum(t.get("status") == phishing.DONE for t in given)
    if not given:
        return PARTLY, f"{sent}. No training was assigned."
    answer = YES if 100 * reached >= ENOUGH * staff and 100 * done >= ENOUGH * len(given) else PARTLY
    return (
        answer,
        f"{sent}, and {done} of {plural(len(given), 'assigned training course')} {verb(done, 'was', 'were')} finished.",
    )


def lead(yes: str = "", partly: str = "", no: str = "") -> dict:
    return {k: v for k, v in ((YES, yes), (PARTLY, partly), (NO, no)) if v}


IDENTITY = ("conditional_access", "admin_roles", "users", "mfa_registration")
M365_ONLY = "This covers Microsoft 365 sign-ins only."
