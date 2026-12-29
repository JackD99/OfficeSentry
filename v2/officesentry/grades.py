"""A grade for every client: A to E, the worst of five parts, with the rules published.

The rules, which the grade page and ``docs/client-grades.md`` publish so an MSP can explain a grade to a
client:

* The checks are grouped into five **parts** (``PARTS``): admin accounts, sign-in and accounts, mail, devices,
  and sharing and apps. Checks about cost, capacity and housekeeping (licences, storage quotas, a blocked
  manager) don't count towards a grade (``UNGRADED``).
* A few checks can only look at some clients (``Part.serious``): software with known attacks, antivirus, directory
  sync, routes to admin and Azure. What they find counts when it's critical or high, and is left out below that, so
  a client is never marked down for something small nobody could look for at another. When software or antivirus
  couldn't be looked at, the grade says so (``Grade.unlooked``).
* A **part's grade** is its worst open finding: a critical finding makes it an E, a high finding a D, a
  medium a C, only low findings a B, and a part whose every check passed is an A. Accepted risks are set
  aside first, so a risk the client has signed off doesn't count against them. An "info" finding is a note,
  not a problem, and doesn't count either.
* A part is only graded when at least half its checks could run; otherwise it says why (no Intune, no
  Entra ID P1, nothing collected yet) and the grade is the worst of the parts that were. A critical or high
  problem found in it counts all the same.
* The **grade** is the worst part, so one critical gap keeps a client out of A and B, and each part says
  what would move it: fix the checks at its worst severity and the part takes its next grade.
* The last three came in 2.22. ``grade_rules`` says whether an install that's older than that has started them; until
  then ``grade(rules=BEFORE)`` grades as it did, and ``Grade.other`` is the grade by the other rules.
* **History** is the grade on each month-end for the last twelve months, worked out from the findings open
  then (first seen by then, not resolved, not an accepted risk), with each finding's current severity and
  the parts graded today, from the client's first collection on. Nothing extra is stored for it.
* The **comparison** on the Grade page (staff only) sets a client beside the other clients that person sees, of
  about the same size (``BANDS`` by licensed users, or every other client when fewer than ``MIN_PEERS`` are in
  the band): the median grade and figures, and how many the client is better than. No other client is ever
  named, and nothing leaves the install. What a client may be shown is ``reports/benchmark.py``, which needs
  more clients and says less.

The grade is a client's one verdict: the words on its review come from the letter (``reports/summary.py``), and
``story()`` sets it beside our standard in one sentence. ``Progress`` is what was fixed, also when the letter stayed.

``grade()`` is a pure function of check results with accepted risks set aside; ``of()`` picks the rules;
``assess()`` evaluates a
tenant's stored snapshot and grades it; ``rows()`` is each tenant's stored grade for the lists (a
``summary_cache`` kind, ``reports/precomputed.py``). Nothing here calls Microsoft.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from statistics import median

from . import client_settings, first_read, grade_rules
from .checks import RULES, SEVERITY_RANK, Finding, RuleResult
from .findings import (
    IS_FIXED,
    OPEN_FROM,
    WAS_OPEN,
    acceptances,
    accepted_at,
    finding_key,
    lifecycle_map,
    standing,
)
from .grade_rules import BEFORE, NOW
from .reports.precomputed import Rows, stored_rows
from .snapshot import TenantSnapshot
from .text import day, listed, plural, verb

log = logging.getLogger(__name__)

ISO = "%Y-%m-%dT%H:%M:%SZ"
KIND = "grade"  # the summary_cache kind
LETTERS = "ABCDE"
# What a part's worst open finding makes it. "info" isn't here: a note, not a problem, it doesn't count.
SEVERITY_GRADE = {"critical": "E", "high": "D", "medium": "C", "low": "B"}
GRADE_SEVERITY = {v: k for k, v in SEVERITY_GRADE.items()}
NO_DATA = "no data has been collected yet"  # why a client nothing was ever read for has no grade
MONTHS = 12  # months of history
SERIOUS = ("critical", "high")
NAMED_LENGTH = 140  # characters
CHANGED_FOR = timedelta(days=92)  # how long a grade that moved because the rules did says so
MIN_PEERS = 2  # other clients a comparison needs before anything is said
# Shown in the client's monthly review unless the MSP switches it off (Settings → Branding).
SHOW_SETTING = "grade.in_reports"
COMPARE_SETTING = "grade.compare_in_reports"


@dataclass(frozen=True)
class Part:
    key: str
    title: str
    covers: str  # what it's about, in a line, for the published rules
    checks: tuple[str, ...]
    # Checks that can only look at some clients: a critical or high problem they find counts, and nothing below it.
    serious: tuple[str, ...] = ()


PARTS: tuple[Part, ...] = (
    Part(
        "admins",
        "Admin accounts",
        "Who holds admin roles: whether every admin has MFA registered, uses a phishing-resistant method and is "
        "covered by a policy that requires MFA, how many Global Administrators there are, guests and apps with "
        "admin roles, whether admins are cloud-only, and changes to how domains sign in.",
        (
            "admin_mfa",
            "admins_ca_mfa",
            "admin_phishing_resistant",
            "global_admin_count",
            "guest_admins",
            "service_principal_admins",
            "cloud_only_admins",
            "domain_federation_changed",
        ),
        ("admin_routes",),
    ),
    Part(
        "signin",
        "Sign-in and accounts",
        "Everyone else's sign-in: whether MFA is enforced and registered, legacy sign-in methods, text or call as "
        "the only second factor, risky sign-ins and at-risk accounts, inactive accounts, password hash sync, and "
        "open Defender alerts.",
        (
            "mfa_enforced",
            "users_mfa_registered",
            "legacy_auth_blocked",
            "phone_only_mfa",
            "risky_sign_ins",
            "risky_users",
            "stale_users",
            "password_hash_sync",
            "defender_alerts",
        ),
        ("directory_sync_running",),
    ),
    Part(
        "mail",
        "Mail",
        "Forwarding outside the organisation and inbox rules that hide mail, mail flow rules, spam, spoof and "
        "malware filtering, the audit log and mailbox auditing, SMTP AUTH, shared mailbox sign-in, and each "
        "domain's SPF, DKIM, DMARC, MTA-STS and TLS-RPT.",
        (
            "external_forwarding",
            "suspicious_inbox_rules",
            "auto_forward_policy",
            "shared_mailbox_signin",
            "audit_log",
            "mailbox_auditing",
            "smtp_auth",
            "mail_rule_spam_bypass",
            "mail_rule_external_copy",
            "spam_allowed_domains",
            "spoof_protection",
            "malware_file_filter",
            "spf_record",
            "dkim_enabled",
            "dmarc_policy",
            "mta_sts",
            "tls_rpt",
        ),
    ),
    Part(
        "devices",
        "Devices",
        "Intune enrolment, compliance policies and whether devices meet them, encryption and saved BitLocker "
        "keys, Windows versions still getting updates, devices checking in, old devices left in Entra ID, "
        "LAPS, and personal devices kept out by default. Conditional Access must require a compliant or "
        "hybrid-joined device.",
        (
            "ca_device_required",
            "device_compliance",
            "device_encryption",
            "supported_windows",
            "intune_enrolled",
            "device_checkin",
            "stale_devices",
            "bitlocker_keys",
            "laps_backups",
            "intune_compliance_coverage",
            "personal_enrolment",
        ),
        ("software_attacks", "software_supported", "antivirus_on", "azure_open_to_internet"),
    ),
    Part(
        "sharing",
        "Sharing and apps",
        "Anyone links and sharing outside the organisation, site owners and guests with full control, who can "
        "invite guests and create groups, ownerless groups and group expiry, what users may do with apps and "
        "registrations, and third-party apps' permissions and credentials.",
        (
            "anyone_links",
            "site_owners",
            "site_guest_full_control",
            "outside_edit_access",
            "sharepoint_sharing",
            "guest_invites",
            "pending_guests",
            "guest_owners",
            "ownerless_groups",
            "group_creation",
            "group_expiration",
            "guest_access_level",
            "email_verified_join",
            "tenant_creation",
            "app_registration",
            "admin_consent_workflow",
            "user_consent",
            "risky_app_permissions",
            "app_credentials",
        ),
    ),
)
# Checks about cost, capacity and housekeeping, which say nothing about how exposed a client is, and checks that only
# some clients can fail.
UNGRADED = frozenset(
    {
        "licensed_disabled",
        "unassigned_licences",
        "licence_assignment_errors",
        "subscriptions_lapsing",
        "cloud_pcs_unused",
        "mailbox_quota",
        "onedrive_quota",
        "sharepoint_storage_space",
        "blocked_manager",
        "phishing_training",  # only clients who test their staff can fail it: it would grade them below the rest
        "admin_access_reviews",
        "guest_access_reviews",
        "device_code_blocked",  # added in 2.15: grading it would lower most clients the night they update
        "dlp_test_mode",
        "azure_server_backup",
    }
)
PART_OF: dict[str, str] = {check: part.key for part in PARTS for check in part.checks}
SERIOUS_OF: dict[str, str] = {check: part.key for part in PARTS for check in part.serious}
# What an MSP is asked about most that needs a licence not every client has: a grade says when it wasn't looked at.
LOOKED_FOR = {"software_attacks": "software", "software_supported": "software", "antivirus_on": "antivirus"}
BY_KEY: dict[str, Part] = {part.key: part for part in PARTS}


def article(letter: str) -> str:
    """ "an A", "a B"."""
    return "an" if letter in "AE" else "a"


def worse(a: str | None, b: str | None) -> str | None:
    """The worse of two grades (E is worst); None is no grade."""
    if a is None or b is None:
        return a or b
    return max(a, b)


# -- Grading ---------------------------------------------------------------------------------------


@dataclass
class Pull:
    """A failing check that pulls its part down."""

    key: str
    title: str
    summary: str  # what was found
    action: str  # the recommendation's first instruction
    severity: str
    count: int  # accounts or items affected (after accepted risks)

    @property
    def grade(self) -> str:
        return SEVERITY_GRADE[self.severity]


@dataclass
class PartGrade:
    key: str
    title: str
    grade: str | None  # None: not graded (see reason)
    ran: int  # checks that could run
    total: int
    pulls: list[Pull] = field(default_factory=list)  # failing checks, worst first
    reason: str = ""  # why it isn't graded
    why: list[str] = field(default_factory=list)  # the unavailable checks' reasons, distinct
    always: tuple[str, ...] = SERIOUS  # the severities that count in a part that isn't graded

    @property
    def counting(self) -> list[Pull]:
        """The failing checks that hold the grade down: all of them, or in a part that isn't graded the serious ones."""
        return self.pulls if self.grade is not None else [p for p in self.pulls if p.severity in self.always]

    @property
    def letter(self) -> str | None:
        """What the part brings to the client's grade: its own, or what was found in one that isn't graded."""
        if self.grade is not None:
            return self.grade
        return self.counting[0].grade if self.counting else None

    @property
    def worst(self) -> str | None:
        return self.counting[0].severity if self.counting else None

    @property
    def moves(self) -> list[Pull]:
        """The checks at the part's worst severity: fixing them moves the part to ``next_grade``."""
        return [p for p in self.counting if p.severity == self.worst]

    @property
    def next_grade(self) -> str | None:
        """What the part becomes once ``moves`` are fixed. None for one that then brings nothing."""
        rest = [p for p in self.counting if p.severity != self.worst]
        if rest:
            return rest[0].grade
        return "A" if self.grade is not None and self.pulls else None

    @property
    def partial(self) -> bool:
        return self.grade is not None and self.ran < self.total


@dataclass
class Grade:
    letter: str | None
    parts: list[PartGrade]
    ran: int  # graded checks that could run, across every part
    total: int
    reason: str = ""  # why there's no grade
    aside: int = 0  # graded checks that only pass because everything they found is an accepted risk
    severe_aside: int = 0  # accepted critical and high risks among the graded checks: found, and not in the letter
    outside: list[Pull] = field(default_factory=list)  # critical and high problems that aren't about security
    unlooked: list[str] = field(default_factory=list)  # of ``LOOKED_FOR``, what couldn't be looked at
    rules: str = NOW  # the rules it was worked out by (``grade_rules``)
    # By the rules before 2.22, the findings that weren't there yet: a setting somebody got past (``Finding.seen``).
    later: set[tuple[str, str]] = field(default_factory=set)
    other: Grade | None = None  # by the other rules, on an install that has had both (``of``)
    since: str = ""  # when the new rules were started there; "" while they wait, or always applied

    @property
    def unsaid(self) -> str:
        """What an A leaves out: checks passing on accepted risks, and checks that couldn't run. "" for neither."""
        out = []
        if self.aside:
            out.append(f"{plural(self.aside, 'check')} found risks that have been accepted")
        if self.ran < self.total:
            out.append(f"{self.total - self.ran} of {self.total} couldn't run")
        return " and ".join(out)

    @property
    def worst_parts(self) -> list[PartGrade]:
        """The parts that hold the letter there, also one that isn't graded and has a problem that counts anyway."""
        return [p for p in self.parts if p.letter == self.letter] if self.letter else []

    @property
    def graded(self) -> list[PartGrade]:
        return [p for p in self.parts if p.grade is not None]

    @property
    def ungraded(self) -> list[PartGrade]:
        return [p for p in self.parts if p.grade is None]

    @property
    def partial(self) -> bool:
        """Fewer than half the graded checks could run: worth saying beside the letter."""
        return self.letter is not None and self.ran * 2 < self.total

    @property
    def next_letter(self) -> str | None:
        """The grade once each worst part's ``moves`` are fixed: what the client gets for the next step."""
        if self.letter is None or self.letter == "A":
            return None
        best: str | None = None
        for p in self.parts:
            best = worse(best, p.next_grade if p.letter == self.letter else p.letter)
        return best

    @property
    def to_fix(self) -> list[Pull]:
        """Every check the next step is made of, worst part first."""
        return [pull for p in self.worst_parts for pull in p.moves]

    def sentence(self, name: str) -> str:
        """The page's opening line: the grade and what holds it there."""
        if self.letter is None:
            return f"{name} isn't graded yet: {self.reason}."
        worst = self.worst_parts
        if self.letter == "A":
            if not self.unsaid:
                return f"{name} is an A: every check passed."
            return f"{name} is an A: nothing that counts is open, though {self.unsaid}."
        names = _join([p.title for p in worst])
        first = worst[0].counting[0]
        extra = ""
        ungraded = [p.title for p in worst if p.grade is None]
        if ungraded:
            extra = (
                f" {_join(ungraded)} {'is' if len(ungraded) == 1 else 'are'} not graded,"
                " and the open finding still counts."
            )
        return f"{name} is {article(self.letter)} {self.letter} because of {names}: {_lower(first.summary)}.{extra}"

    def beside(self, shown: Collection[str] | None = None, less: bool = False) -> list[str]:
        """What the letter doesn't say by itself: what couldn't be looked at, and what's serious but isn't security.
        ``shown``: the checks a copy for the client has, so nothing else is named, and ``less``: whether it leaves an
        open problem out, which what couldn't be looked at would narrow down."""
        out, outside = [], [p for p in self.outside if shown is None or p.key in shown]
        told = {what for key, what in LOOKED_FOR.items() if not less or key in shown}
        if unlooked := [what for what in self.unlooked if what in told]:
            what = listed(unlooked)
            out.append(f"{what[0].upper()}{what[1:]} couldn't be looked at, so a problem there isn't in the grade.")
        if outside:
            out.append(f"Urgent, but not in the grade because it isn't about security: {_named(outside)}.")
        return out

    def explained_by(self, severity: str | None) -> bool:
        """Whether a problem of ``severity`` is as bad as the letter says (None: there's no problem)."""
        return self.letter is not None and SEVERITY_GRADE.get(severity, "A") >= self.letter

    def next_step(self, name: str) -> str:
        """What moves the grade, in a line; "" for an A or an ungraded client."""
        nxt = self.next_letter
        if nxt is None:
            return ""
        return (
            f"Fix {plural(len(self.to_fix), 'check')} in {_join([p.title for p in self.worst_parts])} "
            f"and {name} is {article(nxt)} {nxt}."
        )


def _join(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _lower(text: str) -> str:
    """A check's summary inside a sentence: "MFA is not enforced" keeps its capital, "No files..." doesn't."""
    text = text.strip().rstrip(".")
    if not text or text[0].islower() or (len(text) > 1 and text[1].isupper()):
        return text
    return text[0].lower() + text[1:]


def _named(pulls: list[Pull]) -> str:
    """What the checks found, the first three at most and fewer when they're long: a report's cover holds so much."""
    said = [_lower(pulls[0].summary)]
    for p in pulls[1:3]:
        if len("; ".join(said)) + len(p.summary) > NAMED_LENGTH:
            break
        said.append(_lower(p.summary))
    left = len(pulls) - len(said)
    return "; ".join(said) + (f"; and {plural(left, 'more check')}" if left else "")


def active(results: list[RuleResult], lifecycle: dict | None) -> list[RuleResult]:
    """The results with accepted risks set aside (as the monthly review and the check matrix do): a check
    whose every finding is accepted no longer fails. Without a lifecycle map the results are taken as they
    are (the monthly review has already applied it)."""
    if lifecycle is None:
        return results
    out = []
    for r in results:
        kept = [f for f in r.findings if not ((life := lifecycle.get((r.key, finding_key(f)))) and life.accepted)]
        status = "accepted" if r.status == "fail" and r.findings and not kept else r.status
        summary = r.summary_of(kept)
        out.append(
            RuleResult(r.key, r.title, r.category, status, summary, r.recommendation, kept, r.keep, say=r.say),
        )
    return out


def _pull(r: RuleResult, severities: Collection[str]) -> Pull | None:
    """A failing check as what pulls its part down, counting only its findings of ``severities``."""
    counted = [f for f in r.findings if f.severity in severities] if r.status == "fail" else []
    if not counted:
        return None
    worst = min((f.severity for f in counted), key=SEVERITY_RANK.__getitem__)
    return Pull(r.key, r.problem, r.summary, r.action, worst, len(counted))


Accepted = Collection[tuple[str, Finding]]  # accepted risks, each with its check's key


def _before_seen(results: list[RuleResult]) -> tuple[list[RuleResult], set[tuple[str, str]]]:
    """The results without what checks found by looking at what happened (``Finding.seen``), and what that was."""
    out, later = [], set()
    for r in results:
        kept = [f for f in r.findings if not f.seen]
        if len(kept) < len(r.findings):
            later |= {(r.key, finding_key(f)) for f in r.findings if f.seen}
            r = replace(r, findings=kept, summary=r.summary_of(kept), status=r.status if kept else "pass")
        out.append(r)
    return out, later


def grade(results: list[RuleResult], lifecycle: dict | None = None, rules: str = NOW, accepted: Accepted = ()) -> Grade:
    """Grade a tenant from its check results, accepted risks set aside (``lifecycle``, from
    ``findings.lifecycle_map``, or already applied: ``accepted`` then has them)."""
    later: set[tuple[str, str]] = set()
    accepted = [*accepted, *_accepted(results, lifecycle or {})]
    results = active(results, lifecycle)
    if rules == BEFORE:
        results, later = _before_seen(results)
    by_key = {r.key: r for r in results}
    always = ("critical",) if rules == BEFORE else SERIOUS
    parts, unlooked = [], []
    for part in PARTS:
        pulls, why = [], []
        ran = 0
        for key in part.checks:
            r = by_key.get(key)
            if r is None or r.status == "unavailable":
                if r is not None and r.summary and r.summary not in why:
                    why.append(r.summary)
                continue
            ran += 1
            if pull := _pull(r, SEVERITY_GRADE):
                pulls.append(pull)
        for key in part.serious if rules == NOW else ():
            if (r := by_key.get(key)) is None:
                continue
            if r.status == "unavailable" and key in LOOKED_FOR and LOOKED_FOR[key] not in unlooked:
                unlooked.append(LOOKED_FOR[key])
            if pull := _pull(r, SERIOUS):
                pulls.append(pull)
        pulls.sort(key=lambda p: (SEVERITY_RANK[p.severity], -p.count, p.title))
        total = len(part.checks)
        if ran * 2 < total:
            reason = "No check could run" if not ran else f"Only {ran} of {total} checks could run"
            parts.append(PartGrade(part.key, part.title, None, ran, total, pulls, reason, why[:3], always))
        else:
            letter = SEVERITY_GRADE[pulls[0].severity] if pulls else "A"
            parts.append(PartGrade(part.key, part.title, letter, ran, total, pulls, "", why[:3], always))
    ran = sum(p.ran for p in parts)
    total = sum(p.total for p in parts)
    if not any(p.grade for p in parts):
        reason = "too few checks could run" if results else NO_DATA
        return Grade(None, parts, ran, total, reason, rules=rules, later=later)
    letter = max(p.letter for p in parts if p.letter)
    judged = {**PART_OF, **SERIOUS_OF} if rules == NOW else PART_OF
    aside = sum(1 for key in judged if key in by_key and by_key[key].status == "accepted")
    outside = [p for r in results if r.key in UNGRADED and (p := _pull(r, SERIOUS))] if rules == NOW else []
    outside.sort(key=lambda p: (SEVERITY_RANK[p.severity], p.title))
    return Grade(
        letter,
        parts,
        ran,
        total,
        aside=aside,
        severe_aside=_severe_aside(accepted, judged, rules),
        outside=outside,
        unlooked=unlooked,
        rules=rules,
        later=later,
    )


def _accepted(results: list[RuleResult], lifecycle: dict) -> Accepted:
    return [
        (r.key, f)
        for r in results
        for f in r.findings
        if (life := lifecycle.get((r.key, finding_key(f)))) and life.accepted
    ]


def _severe_aside(accepted: Accepted, judged: Collection[str], rules: str) -> int:
    """How many accepted critical and high risks the checks that count in the letter found."""
    return sum(1 for key, f in accepted if key in judged and f.severity in SERIOUS and not (rules == BEFORE and f.seen))


def of(conn, results: list[RuleResult], lifecycle: dict | None = None, accepted: Accepted = ()) -> Grade:
    """``grade`` by the rules in force on this install, with the grade by the other rules beside it (``Grade.other``)
    when it has had both."""
    since = grade_rules.since(conn)
    if since is None:
        return grade(results, lifecycle, accepted=accepted)
    before, now = (grade(results, lifecycle, rules, accepted) for rules in (BEFORE, NOW))
    before.since = now.since = since
    out, other = (now, before) if since else (before, now)
    out.other = other
    return out


def held_down_by(now: Grade, before: Grade) -> list[Pull]:
    """Why a client's grade is lower by the new rules: the checks that hold it there and didn't by the old ones."""
    counted = {p.key: p.severity for part in before.parts for p in part.counting}
    new = [p for p in now.to_fix if SEVERITY_RANK[p.severity] < SEVERITY_RANK.get(counted.get(p.key), 9)]
    return new or now.to_fix


def assess(conn, tenant, now: datetime | None = None, results: list[RuleResult] | None = None) -> Grade:
    """Grade a tenant from its stored data: evaluate every check (or take ``results`` already evaluated, with
    accepted risks still in them) and set accepted risks aside."""
    now = now or datetime.now(UTC)
    if results is None:
        snap = TenantSnapshot(conn, tenant)
        if not snap.runs:
            return Grade(None, grade([]).parts, 0, sum(len(p.checks) for p in PARTS), NO_DATA)
        results = standing(snap, now)
    return of(conn, results, lifecycle_map(conn, tenant["id"], now))


# -- History -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SentGrade:
    """The grade in the client's copy when a month's reports were approved or sent."""

    letter: str
    ran: int
    total: int


def keep_sent(conn, tenant_id: int, period: str, graded: Grade | None, at: str) -> None:
    """Keep the client's grade as it is in the copy of ``period`` that's going out, in the transaction that records it.
    Only a calendar month's: a weekly report isn't on any month-end."""
    if graded is None or graded.letter is None or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period):
        return
    conn.execute(
        "INSERT INTO sent_grades (tenant_id, period, letter, ran, total, sent_at) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (tenant_id, period) DO UPDATE SET letter = excluded.letter, ran = excluded.ran,"
        " total = excluded.total, sent_at = excluded.sent_at",
        (tenant_id, period, graded.letter, graded.ran, graded.total, at),
    )


def _with_sent(conn, tenant_id: int, months: list[MonthGrade]) -> list[MonthGrade]:
    kept = {
        r["period"]: SentGrade(r["letter"], r["ran"], r["total"])
        for r in conn.execute("SELECT * FROM sent_grades WHERE tenant_id = ?", (tenant_id,))
    }
    for m in months:
        if not m.current:
            m.sent = kept.get(f"{m.month:%Y-%m}")
    return months


@dataclass
class MonthGrade:
    month: date  # the first day of the month
    letter: str | None  # None before the first collection
    current: bool = False  # this month, so far
    parts: dict[str, str] = field(default_factory=dict)  # each graded part's own, by its key
    sent: SentGrade | None = None  # what it was when the month's reports went out, if that was kept

    @property
    def shown(self) -> str | None:
        """The letter for the month: the one that went out, where there is one. ``trend`` compares ``letter``, so a
        change in how grades are worked out never reads as the client getting better or worse."""
        return self.sent.letter if self.sent else self.letter

    @property
    def text(self) -> str:
        """ "November 2026: C, when its reports went out (40 of 52 checks could run). Worked out today: D"."""
        if self.current:
            return f"{self.name}, so far: {self.letter or 'not graded'}"
        if not self.sent:
            return f"{self.name}: {f'{self.letter}, worked out today' if self.letter else 'not graded'}"
        out = f"{self.name}: {self.sent.letter} when its reports went out ({self.sent.ran} of {self.sent.total} checks"
        out += " could run)"
        return out + (f". Worked out today: {self.letter}" if self.letter not in (None, self.sent.letter) else "")

    @property
    def label(self) -> str:
        return f"{self.month:%b}"

    @property
    def name(self) -> str:
        return f"{self.month:%B %Y}"


@dataclass
class Trend:
    """How today's grade compares with earlier month-ends: "Rose from D to C in July"."""

    direction: str  # up | down | same | new
    previous: str | None = None  # the grade before the change
    month: date | None = None  # when the current grade first showed (a month-end), or the first graded month
    current: str | None = None  # today's grade
    rules: bool = False  # it moved because grades began to count more, on ``month`` (a day), not at the client

    @property
    def text(self) -> str:
        if self.rules:
            return f"{self.previous} until {day(self.month.isoformat())}, when grades began to count more"
        when = f"{self.month:%B}" if self.month else ""
        if self.direction == "up":
            return f"Rose from {self.previous} to {self.current} in {when}"
        if self.direction == "down":
            return f"Dropped from {self.previous} to {self.current} in {when}"
        if self.direction == "same":
            return f"Unchanged since {when}"
        return "First graded this month"


def _month_starts(now: datetime, count: int) -> list[date]:
    first = date(now.year, now.month, 1)
    out = [first]
    while len(out) < count:
        d = out[-1]
        out.append(date(d.year - (d.month == 1), 12 if d.month == 1 else d.month - 1, 1))
    return out[::-1]


def month_end(month: date) -> str:
    """The last instant of the month, as stored timestamps compare."""
    nxt = date(month.year + (month.month == 12), 1 if month.month == 12 else month.month + 1, 1)
    return (datetime(nxt.year, nxt.month, 1, tzinfo=UTC) - timedelta(seconds=1)).strftime(ISO)


@dataclass
class _Held:
    """One stored finding, for the grade on an earlier day."""

    key: str
    severity: str
    seen: str
    resolved: str | None
    accepted: tuple

    def open_at(self, at: str) -> bool:
        return self.seen <= at and not (self.resolved and self.resolved <= at) and not accepted_at(self.accepted, at)


def _held(conn, tenant_id: int, graded: Grade, since: str) -> list[_Held]:
    """The findings open at some time from ``since`` on that count by the rules of ``graded``."""
    rows = conn.execute(
        f"SELECT id, rule_key, object_id, severity, {OPEN_FROM}, resolved_at FROM findings"
        f" WHERE tenant_id = ? AND (resolved_at IS NULL OR resolved_at >= ?) AND {WAS_OPEN}",
        (tenant_id, since),
    ).fetchall()
    accepted = acceptances(conn, [tenant_id])
    judged = {p.key for p in graded.parts if p.grade is not None}

    def counts(key: str, severity: str) -> bool:
        if PART_OF.get(key) in judged:
            return severity in SEVERITY_GRADE
        return graded.rules == NOW and (key in PART_OF or key in SERIOUS_OF) and severity in SERIOUS

    return [
        _Held(r["rule_key"], r["severity"], r["first_seen"], r["resolved_at"], accepted.get(r["id"], ()))
        for r in rows
        if counts(r["rule_key"], r["severity"]) and (r["rule_key"], r["object_id"]) not in graded.later
    ]


def _parts_at(found: list[_Held], graded: Grade, at: str) -> tuple[str, dict[str, str]]:
    """The grade at a moment, and each part's that's graded today."""
    worst: dict[str, str] = {}
    for f in found:
        if f.open_at(at):
            part = PART_OF.get(f.key) or SERIOUS_OF[f.key]
            worst[part] = max(worst.get(part, "A"), SEVERITY_GRADE[f.severity])
    own = {p.key: worst.get(p.key, "A") for p in graded.parts if p.grade is not None}
    return max([*own.values(), *worst.values()]), own


def _first_run(conn, tenant_id: int) -> str | None:
    return conn.execute(
        "SELECT MIN(finished_at) FROM runs WHERE tenant_id = ? AND status IN ('succeeded', 'partial')", (tenant_id,)
    ).fetchone()[0]


def history(conn, tenant_id: int, graded: Grade, now: datetime | None = None, months: int = MONTHS):
    """The grade on each of the last ``months`` month-ends (this month so far), from the findings open then.
    Parts not graded today aren't graded then either, and months before the first collection have no grade.
    ``graded`` is today's grade, whose rules the earlier ones are worked out by and which the last entry repeats.
    A month whose reports went out also has the grade they went out with (``MonthGrade.sent``)."""
    now = now or datetime.now(UTC)
    starts = _month_starts(now, months)
    first = _first_run(conn, tenant_id)
    today = MonthGrade(
        starts[-1], graded.letter, current=True, parts={p.key: p.grade for p in graded.parts if p.grade is not None}
    )
    out = [MonthGrade(m, None) for m in starts[:-1]] + [today]
    if first is None or not today.parts:
        return _with_sent(conn, tenant_id, out)
    found = _held(conn, tenant_id, graded, datetime(starts[0].year, starts[0].month, 1, tzinfo=UTC).strftime(ISO))
    for i, month in enumerate(starts[:-1]):
        if (at := month_end(month)) >= first:
            letter, parts = _parts_at(found, graded, at)
            out[i] = MonthGrade(month, letter, parts=parts)
    return _with_sent(conn, tenant_id, out)


def trend(months: list[MonthGrade], graded: Grade | None = None, now: datetime | None = None) -> Trend | None:
    """Today's grade against the month-ends before it, or None without a grade. With ``graded``, one that only the new
    rules moved says that for ``CHANGED_FOR``, since the month-ends are all worked out by today's."""
    if not months or months[-1].letter is None:
        return None
    today = months[-1].letter
    if graded and graded.rules == NOW and graded.other and graded.other.letter not in (None, today):
        started = datetime.fromisoformat(graded.since.replace("Z", "+00:00"))
        if (now or datetime.now(UTC)) - started < CHANGED_FOR:
            was = graded.other.letter
            return Trend("down" if today > was else "up", was, started.date(), today, rules=True)
    earlier = [m for m in months[:-1] if m.letter is not None]
    if not earlier:
        return Trend("new", current=today)
    changed = next((m for m in reversed(earlier) if m.letter != today), None)
    if changed is None:
        return Trend("same", today, earlier[0].month, today)
    after = next(m for m in months if m.month > changed.month)
    return Trend("up" if changed.letter > today else "down", changed.letter, after.month, today)


# -- What was done, whether or not the letter moved -----------------------------------------------


@dataclass
class Progress:
    """What a year's work did to a client's grade: said beside a letter that one problem can hold where it is.

    A client's copy only says what follows from what's in it. ``shown`` is the checks it has, and ``less`` whether it
    leaves an open problem out. Then nothing here may depend on that problem, or the reader could work out where it is,
    how bad it is or how many there are: the words are the same whatever was left out."""

    graded: Grade
    since: str  # the day it's counted from: ``MONTHS`` ago, the first read, or as far back as findings are kept
    fixed: Counter  # problems fixed since then, by check
    accepted: Counter  # and those agreed as a risk instead, which makes a part better too
    held: list[_Held] = field(default_factory=list)  # what was open at some time since then
    young: bool = False  # nothing was there to compare with yet

    def moved(self, shown: Collection[str] | None = None) -> list[tuple[str, str, str]]:
        """(part, its grade then, its grade now) for each graded part that moved, by ``shown``'s findings alone."""
        _, then = _parts_at([f for f in self.held if shown is None or f.key in shown], self.graded, self.since)
        out = []
        for p in self.graded.graded:
            now = next((pull.grade for pull in p.counting if shown is None or pull.key in shown), "A")
            if now != then[p.key]:
                out.append((p.title, then[p.key], now))
        return out

    def done(self, shown: Collection[str] | None = None, less: bool = False) -> str:
        """What was fixed, and which parts moved."""
        n, agreed = (
            sum(count for key, count in counted.items() if shown is None or key in shown)
            for counted in (self.fixed, self.accepted)
        )
        fixed = f"{plural(n, 'problem')} {verb(n, 'was', 'were')} fixed" if n else "nothing was fixed"
        if agreed:
            fixed += f" and {plural(agreed, 'problem')} {verb(agreed, 'was', 'were')} accepted as a risk"
        text = f"Since {day(self.since)}, {fixed}"
        if self.young:
            return f"{text}."
        moved = self.moved(shown)
        better = [f"{title} went from {then} to {now}" for title, then, now in moved if now < then]
        worse = [f"{title} went down from {then} to {now}" for title, then, now in moved if now > then]
        covered = "in what this report covers, " if less else ""
        if better:
            text += f", {'and' if n or agreed else 'but'} {covered}{_join(better)}."
        else:
            text += f", {'but' if n else 'and'} {covered}no part of the grade is better than it was then."
        return f"{text} {_join(worse)}." if worse else text

    def next(self, whom: str, shown: Collection[str] | None = None, less: bool = False) -> str:
        """Exactly what's between the client and its next grade. ``whom``: "you", or the client's name."""
        nxt = self.graded.next_letter
        if less:
            if self.graded.letter == "A":
                return ""  # there's no better one
            away = f"between {whom} and a better grade"
            level = GRADE_SEVERITY.get(self.graded.letter)
            named = [p for part in self.graded.parts for p in part.counting if p.severity == level and p.key in shown]
            if not named:
                return f"Ask us what stands {away}."
            return f"What stands {away}: {_named(named)}. There may be more that isn't in this report."
        if nxt is None:
            return "Nothing that counts is left to fix." if self.graded.letter == "A" else ""
        return f"What stands between {whom} and {article(nxt)} {nxt}: {_named(self.graded.to_fix)}."

    def text(self, whom: str, shown: Collection[str] | None = None, less: bool = False) -> str:
        return " ".join(t for t in (self.done(shown, less), self.next(whom, shown, less)) if t)


def _kept_from(conn, tenant_id: int, now: datetime) -> str:
    """How far back fixed findings go under the client's retention period, or "" when they're kept for good."""
    key = "retention.findings_days"
    kept = client_settings.given(conn, tenant_id, (key,)).get(key)
    if kept is None:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        kept = row["value"] if row else ""
    return (now - timedelta(days=int(kept))).strftime(ISO) if kept.isdecimal() else ""


def progress(conn, tenant_id: int, graded: Grade, now: datetime | None = None) -> Progress | None:
    """What was fixed in the last ``MONTHS`` months and which parts are better or worse than at the start of them, by
    the rules of ``graded``. None without a grade."""
    now = now or datetime.now(UTC)
    if graded.letter is None:
        return None
    began = _month_starts(now, MONTHS)[0]
    window = datetime(began.year, began.month, 1, tzinfo=UTC).strftime(ISO)
    read = first_read.ends(conn, [tenant_id]).get(tenant_id, "")
    since = max(window, read, _kept_from(conn, tenant_id, now))
    rows = conn.execute(
        f"SELECT rule_key, COUNT(*) AS n FROM findings WHERE tenant_id = ? AND resolved_at >= ? AND {IS_FIXED}"
        " GROUP BY rule_key",
        (tenant_id, since),
    )
    spans, today = acceptances(conn, [tenant_id]), now.strftime(ISO)
    agreed = Counter(
        r["rule_key"]
        for r in conn.execute(
            "SELECT id, rule_key FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (tenant_id,)
        )
        if accepted_at(s := spans.get(r["id"], ()), today) and not accepted_at(s, since)
    )
    out = Progress(graded, since, Counter({r["rule_key"]: r["n"] for r in rows}), agreed)
    if since > now.strftime(ISO):  # still its first read
        return None
    if since[:10] == now.strftime(ISO)[:10]:
        out.young = True
        return out
    out.held = _held(conn, tenant_id, graded, since)
    return out


def story(graded: Grade, name: str, held_to=None) -> str:
    """The client in one sentence: its grade and what holds it there, and how it stands against our standard
    (``our_standard.ClientRow``), when it's held to one."""
    said = graded.sentence(name)
    if held_to is None or not held_to.held_to or held_to.waiting or graded.letter is None:
        return said
    missing, total = len(held_to.having("missing")), held_to.total
    if held_to.result == "below":
        more = f"it's below {held_to.standard}, with {missing} of {plural(total, 'promised check')} missing"
    elif held_to.result == "meets":
        short = graded.letter not in ("A", "B")
        more = f"it meets {held_to.standard}" + (", which doesn't promise that" if short else "")
    else:
        more = f"whether it meets {held_to.standard} can't be said until everything has been read"
    return f"{said.rstrip('.')}, and {more}."


# -- Comparison ----------------------------------------------------------------------------------

# Clients of about the same size, by licensed users: (least, most, label).
BANDS: tuple[tuple[int, int | None, str], ...] = (
    (0, 24, "up to 24 users"),
    (25, 99, "25 to 99 users"),
    (100, 499, "100 to 499 users"),
    (500, None, "500 or more users"),
)


def band_of(licensed: float | None) -> tuple[int, int | None, str] | None:
    if licensed is None:
        return None
    for least, most, label in BANDS:
        if licensed >= least and (most is None or licensed <= most):
            return least, most, label
    return None


@dataclass
class Peer:
    """One client's figures for the comparison; never its name."""

    letter: str | None
    licensed: float | None = None
    score: float | None = None  # Secure Score, %
    mfa: float | None = None  # users with MFA, %
    severe: int | None = None  # open critical and high findings
    waste_per_user: float | None = None  # licence waste a month per licensed user
    admins: float | None = None  # privileged accounts

    @property
    def has_figures(self) -> bool:
        """Whether there is anything to compare with (a client nothing was collected from has nothing)."""
        return any(v is not None for v in (self.letter, self.score, self.mfa, self.severe, self.waste_per_user))


@dataclass
class Figure:
    key: str
    label: str
    value: object  # this client's: a letter, a number or None
    median: object  # the others'
    unit: str = ""  # grade | % | count | currency
    better: str = "down"  # which way is good: up | down (a grade: earlier in the alphabet)

    @property
    def standing(self) -> str:
        """better | worse | same | "": how this client stands against the median."""
        if self.value is None or self.median is None:
            return ""
        if self.value == self.median:
            return "same"
        if self.unit == "grade":
            return "better" if self.value < self.median else "worse"
        return "better" if (self.value > self.median) == (self.better == "up") else "worse"


@dataclass
class Comparison:
    peers: int  # the other clients compared with
    band: str  # "25 to 99 users", or "" when compared with every other client
    better_than: int  # of them, how many have a worse grade
    graded: int  # of them, how many have a grade
    figures: list[Figure]


def _median_grade(letters: list[str]) -> str | None:
    if not letters:
        return None
    ordered = sorted(letters)
    return ordered[(len(ordered) - 1) // 2]  # the lower middle, so a tie reads as the better grade


def _median(values: list) -> float | None:
    known = [v for v in values if v is not None]
    return round(median(known), 1) if known else None


def compare(mine: Peer, others: list[Peer]) -> Comparison | None:
    """Set a client beside ``others`` (never named): the ones in its size band when at least ``MIN_PEERS`` are,
    else every other client, and none when there are still too few."""
    others = [p for p in others if p.has_figures]  # one with nothing collected is no peer, and isn't counted
    band = band_of(mine.licensed)
    label = ""
    if band is not None:
        least, most, label = band
        same = [
            p for p in others if p.licensed is not None and p.licensed >= least and (most is None or p.licensed <= most)
        ]
        if len(same) >= MIN_PEERS:
            others = same
        else:
            label = ""
    if len(others) < MIN_PEERS:
        return None
    letters = [p.letter for p in others if p.letter is not None]
    figures = [
        Figure("grade", "Grade", mine.letter, _median_grade(letters), "grade"),
        Figure("score", "Secure Score", mine.score, _median([p.score for p in others]), "%", "up"),
        Figure("mfa", "Users with MFA", mine.mfa, _median([p.mfa for p in others]), "%", "up"),
        Figure("severe", "Open critical and high findings", mine.severe, _median([p.severe for p in others]), "count"),
        Figure(
            "waste",
            "Licence waste per user, a month",
            mine.waste_per_user,
            _median([p.waste_per_user for p in others]),
            "currency",
        ),
    ]
    better = sum(1 for p in letters if mine.letter is not None and p > mine.letter)
    return Comparison(len(others), label, better, len(letters), figures)


def peer_of(letter: str | None, kpis: dict, counts: dict) -> Peer:
    """A client's figures from a monthly review's key figures (``monthly_review.Kpi`` by key) and severity
    counts, as the review and the rollup rows carry them. ``counts`` is empty when most checks couldn't run: the
    client then has no figure for findings, rather than a 0 that would read as better than every other client
    and pull their median down."""

    def value(key: str):
        k = kpis.get(key)
        return None if k is None else k.value

    licensed = value("users.licensed")
    waste = value("waste")
    return Peer(
        letter,
        licensed,
        value("secure_score.pct"),
        value("mfa.registered_pct"),
        None if not counts else int(counts.get("critical", 0) + counts.get("high", 0)),
        round(waste / licensed, 2) if waste is not None and licensed else None,
        value("admins.privileged_principals"),
    )


def peers_by_tenant(conn, tenant_ids: list[int]) -> dict[int, Peer]:
    """Clients' stored figures, as last built (the grade rows and the dashboard's rollup rows), in two queries.
    Clients without a stored grade yet are left out, and nothing is rebuilt here."""
    if not tenant_ids:
        return {}
    marks, rules = ",".join("?" * len(tenant_ids)), grade_rules.current(conn)
    letters = {
        r["tenant_id"]: _letter(r["data"], rules)
        for r in conn.execute(
            f"SELECT tenant_id, data FROM summary_cache WHERE kind = ? AND tenant_id IN ({marks})", (KIND, *tenant_ids)
        )
    }
    return {
        r["tenant_id"]: _peer_row(letters[r["tenant_id"]], json.loads(r["data"]))
        for r in conn.execute(f"SELECT tenant_id, data FROM rollup_cache WHERE tenant_id IN ({marks})", tenant_ids)
        if r["tenant_id"] in letters
    }


def _enough(row: dict) -> bool:
    """At least half its checks could run, as a part needs to be graded: with fewer, its findings are too few to
    set beside another client's."""
    checked = row.get("checked", 1)
    return bool(checked) and checked >= row.get("unavailable", 0)


def _peer_row(letter: str | None, data: dict) -> Peer:
    """A peer from a stored rollup row (``monthly_review.rollup_row``: the review's key figures and counts)."""
    kpis = {k["key"]: _Value(k.get("value")) for k in data.get("kpis", [])}
    return peer_of(letter, kpis, (data.get("counts") or {}) if _enough(data) else {})


def comparison(
    conn, tenant_id: int, letter: str | None, others: list[int], opens: Callable[[str, int], bool] = lambda *_: True
) -> Comparison | None:
    """This client, with the grade just worked out and its figures as last stored, beside ``others`` (the
    tenant ids the viewer sees, this one left out). ``opens`` says whether the viewer opens a report area on a
    client: with only a few others, a median says what each of them has. Nothing is rebuilt here."""
    row = conn.execute("SELECT data FROM rollup_cache WHERE tenant_id = ?", (tenant_id,)).fetchone()
    mine = _peer_row(letter, json.loads(row["data"])) if row else Peer(letter)
    stored = peers_by_tenant(conn, [t for t in others if t != tenant_id])
    return compare(mine, [_opened(peer, lambda area, tid=tid: opens(area, tid)) for tid, peer in stored.items()])


# The report area each of a peer's figures belongs to.
PEER_AREAS = {
    "letter": "reports.security",
    "severe": "reports.security",
    "licensed": "reports.tenant",
    "score": "reports.tenant",
    "waste_per_user": "reports.tenant",
    "mfa": "reports.identity",
    "admins": "reports.identity",
}


def _opened(peer: Peer, opens: Callable[[str], bool]) -> Peer:
    """A peer without the figures of the areas the viewer can't open on it."""
    return replace(peer, **{name: None for name, area in PEER_AREAS.items() if not opens(area)})


@dataclass
class _Value:
    value: object


# -- Stored rows (the lists) ---------------------------------------------------------------------


@dataclass
class Summary:
    """A tenant's grade as the lists show it: the letter, each part's, and how it moved."""

    tenant: dict
    letter: str | None
    parts: list[tuple[str, str, str | None]]  # (key, title, grade)
    ran: int
    total: int
    reason: str = ""
    trend: Trend | None = None
    note: str = ""  # why it couldn't be built
    rules: str = NOW  # the rules the letter is by, and the grade by the other ones where there are both
    other: str | None = None
    why: list[tuple[str, str]] = field(default_factory=list)  # what makes the new one lower: (check, what it found)

    @property
    def before_and_now(self) -> tuple[str | None, str | None]:
        return (self.letter, self.other) if self.rules == BEFORE else (self.other, self.letter)

    @property
    def changes(self) -> bool:
        before, now = self.before_and_now
        return None not in (before, now) and before != now

    @property
    def partial(self) -> bool:
        return self.letter is not None and self.ran * 2 < self.total


def summarise(conn, tenant, now: datetime | None = None, graded: Grade | None = None) -> Summary:
    """Build a tenant's summary now (its grade and trend), from ``graded`` when a page has already worked the
    grade out."""
    now = now or datetime.now(UTC)
    g = graded or assess(conn, tenant, now)
    why = []
    if g.other is not None:
        before, new = (g, g.other) if g.rules == BEFORE else (g.other, g)
        if new.letter != before.letter:
            why = [(p.key, p.summary) for p in held_down_by(new, before)]
    return Summary(
        dict(tenant),
        g.letter,
        [(p.key, p.title, p.grade) for p in g.parts],
        g.ran,
        g.total,
        g.reason,
        trend(history(conn, tenant["id"], g, now), g, now),
        rules=g.rules,
        other=g.other.letter if g.other else None,
        why=why,
    )


def _stored(summary: Summary) -> dict:
    t = summary.trend
    return {
        "letter": summary.letter,
        "parts": [list(p) for p in summary.parts],
        "ran": summary.ran,
        "total": summary.total,
        "reason": summary.reason,
        "trend": [t.direction, t.previous, t.month.isoformat() if t.month else None, t.rules] if t else None,
        "rules": summary.rules,
        "other": summary.other,
        "why": [list(w) for w in summary.why],
    }


def _letter(stored: str, rules: str) -> str | None:
    """The letter in a stored row by the rules in force now, also just after they changed."""
    data = json.loads(stored)
    return data.get("letter" if data.get("rules", rules) == rules else "other")


def _from_stored(tenant, data: dict) -> Summary:
    t = data.get("trend")
    return Summary(
        dict(tenant),
        data.get("letter"),
        [tuple(p) for p in data.get("parts", [])],
        data.get("ran", 0),
        data.get("total", 0),
        data.get("reason", ""),
        Trend(t[0], t[1], date.fromisoformat(t[2]) if t[2] else None, data.get("letter"), t[3]) if t else None,
        rules=data.get("rules", NOW),
        other=data.get("other"),
        why=[tuple(w) for w in data.get("why", [])],
    )


def rows(
    conn, tenants, now: datetime | None = None, rebuild: bool = False, graded: dict[int, Grade] | None = None
) -> dict[int, Summary]:
    """Each tenant's summary by id. Without ``now`` (the pages, which show the present), from ``precomputed``
    while that's current, else built and stored (always, with ``rebuild``). ``graded`` is a grade a page has
    already worked out for a tenant (the client overview, from its monthly review), used instead of
    evaluating the checks again."""
    stored = stored_rows(conn, KIND, tenants, now, rebuild)
    now = now or datetime.now(UTC)
    return {t["id"]: _row(conn, t, now, stored, (graded or {}).get(t["id"])) for t in tenants}


def _row(conn, tenant, now: datetime, stored: Rows | None, graded: Grade | None = None) -> Summary:
    fingerprint = stored.fingerprint(tenant) if stored else ""
    if stored and (data := stored.get(tenant, fingerprint)) is not None:
        return _from_stored(tenant, data)
    try:
        summary = summarise(conn, tenant, now, graded)
    except Exception as exc:  # one broken tenant mustn't blank the list
        log.exception("Grade failed for tenant %s", tenant["id"])
        return Summary(dict(tenant), None, [], 0, 0, "", None, f"Couldn't be worked out: {type(exc).__name__}")
    if stored:
        stored.save(tenant, fingerprint, _stored(summary))
    return summary


def stored_letter(conn, tenant_id: int, rules: str | None = None) -> str | None:
    """A tenant's grade as last stored, or None: for places that must never build one (the client header on
    every page). ``rules``: by which ones, when not those in force now."""
    row = conn.execute("SELECT data FROM summary_cache WHERE kind = ? AND tenant_id = ?", (KIND, tenant_id)).fetchone()
    return _letter(row["data"], rules or grade_rules.current(conn)) if row else None


def stored_letters(conn, tenant_ids) -> dict[int, str | None]:
    """Each of these tenants' grade as last stored (None when there's none yet): for the Clients page, which
    lists every client and so never builds a grade or waits to store one."""
    wanted = set(tenant_ids)
    rows = conn.execute("SELECT tenant_id, data FROM summary_cache WHERE kind = ?", (KIND,)).fetchall()
    rules = grade_rules.current(conn)
    found = {r["tenant_id"]: _letter(r["data"], rules) for r in rows if r["tenant_id"] in wanted}
    return {tid: found.get(tid) for tid in wanted}


# -- Settings ------------------------------------------------------------------------------------


def _on(conn, key: str) -> bool:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row is None or row["value"] != "0"


def shown_to_clients(conn) -> bool:
    """Whether the grade goes in the client's monthly review (on unless the MSP switched it off)."""
    return _on(conn, SHOW_SETTING)


def compared_for_clients(conn) -> bool:
    """Whether the review also says how the client compares with similar organisations the MSP looks after."""
    return _on(conn, COMPARE_SETTING)


def set_shown(conn, show: bool, compare: bool) -> None:
    for key, value in ((SHOW_SETTING, show), (COMPARE_SETTING, compare)):
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, "1" if value else "0"),
        )


def check_placement() -> list[str]:
    """Checks in no part and not in ``UNGRADED``, or in more than one: a new check must be placed. Empty when
    every check is placed once (``tests/test_grades.py``)."""
    problems = []
    seen: dict[str, str] = {}
    for part in PARTS:
        for key in part.checks + part.serious:
            if key in seen:
                problems.append(f"{key} is in both {seen[key]} and {part.key}")
            if key in UNGRADED:
                problems.append(f"{key} is in {part.key} and UNGRADED")
            seen[key] = part.key
    known = {r.key for r in RULES}
    for key in list(seen) + sorted(UNGRADED):
        if key not in known:
            problems.append(f"{key} isn't a check")
    for key in sorted(known - set(seen) - UNGRADED):
        problems.append(f"{key} isn't in a part or in UNGRADED")
    return problems
