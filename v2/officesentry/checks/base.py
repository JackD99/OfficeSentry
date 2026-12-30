"""The check framework: ``@rule`` registers a check in ``RULES``, ``evaluate()`` runs them all.

Each check returns ``(status, summary, findings)``, where status is
  pass         checked, nothing wrong
  fail         checked, with findings
  unavailable  the data isn't there (collector never ran, or the tenant's
               licence doesn't provide it); the reason says which

and may add advice that replaces the default recommendation (None keeps it),
then the object ids it couldn't check this time (``RuleResult.keep``), whose
stored findings stay as they are, then why there's nothing to check
(``RuleResult.absent``), then whether part of the data was looked at
(``RuleResult.looked``), then the ids in ``keep`` that are no problem after
all (``RuleResult.closed``). ``_unavailable``, ``_absent``, ``_nothing`` and
``_nothing_in_part`` build the unavailable ones. Last come the ids that are
no problem any more only because their access reached its end date
(``RuleResult.ended``). Checks never call Graph; they only read stored
snapshots.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from ..severity import SEVERITIES, SEVERITY_RANK  # noqa: F401
from ..snapshot import TenantSnapshot
from ..text import day, every, verb


@dataclass
class Finding:
    severity: str
    subject: str
    detail: str
    object_id: str = ""
    new: bool = False  # set by reports: first seen (or reopened) in the period
    # The id the same thing was found under before (a computer's Entra ID record, once it's in Intune), so its
    # finding carries on rather than closing and a new one opening.
    former: str = ""
    # Ids the same thing may be open under as something worse. This isn't opened while one of them is: with only
    # part of the data read, it can look less than it is.
    worse: tuple[str, ...] = ()
    # Something that happened although the setting the check reads should stop it (``happened.py``), so evidence and
    # advice can tell it from a setting that's wrong.
    seen: bool = False

    def __post_init__(self):
        # A name read from a damaged stored object may not be text; fall back to the ID so the
        # finding still sorts, shows and syncs.
        if not isinstance(self.object_id, str):
            self.object_id = ""
        if not isinstance(self.subject, str):
            self.subject = self.object_id or "Unknown"


@dataclass
class RuleResult:
    key: str
    title: str
    category: str
    # pass | fail | unavailable, or "accepted" once a report has taken the accepted risks out of a failing
    # check and nothing is left. A check itself never returns "accepted".
    status: str
    summary: str
    recommendation: str = ""
    findings: list[Finding] = field(default_factory=list)
    # Object ids that couldn't be checked: findings left as they are. A finding about one thing on another
    # ("site-1|pat@supplier.com") is left when either its own id or what comes before the "|" is here.
    keep: list[str] = field(default_factory=list)
    # Unavailable because there's nothing to check (no SharePoint licence, no teams), not because it couldn't be
    # read. Evidence still counts some of it as left unchecked (``unchecked``). What was found before stays as it is
    # for "kept", and is gone for "none".
    absent: str = ""
    # Unavailable because only part of the data could be read, and that part showed nothing: for a check that starts
    # quiet, a look at the client all the same.
    looked: bool = False
    # Object ids that were checked after all and aren't a problem, though ``keep`` would leave them: closed.
    closed: list[str] = field(default_factory=list)
    # Object ids that aren't a problem any more only because the access reached its end date: nobody fixed them.
    ended: list[str] = field(default_factory=list)
    # The data sources the check read, or asked about (``findings.sync``).
    read: frozenset[str] = frozenset()
    # Set by ``findings.standing``: none of the findings could be checked again lately, so pages rank it below
    # checks of the same severity that were.
    unconfirmed: bool = False
    # The summary for only some of the findings, from a check that counts more than one kind of thing in it.
    say: Callable[[list[Finding]], str] | None = field(default=None, compare=False, repr=False)

    @property
    def unchecked(self) -> bool:
        """Whether something was left unchecked, so nobody can say that all is well. Having nothing to check isn't."""
        return self.status == "unavailable" and not (self.absent and self.category in SERVICES)

    def summary_of(self, findings: list[Finding]) -> str:
        """The summary once only these findings are left: the rest are accepted risks, or that way on purpose."""
        return self.say(findings) if self.say and findings and len(findings) < len(self.findings) else self.summary

    @property
    def problem(self) -> str:
        """The check's name when something is wrong (``Rule.problem``)."""
        return PROBLEM_NAMES.get(self.key, self.title)

    @property
    def name(self) -> str:
        """The name that fits the result: the problem's when it found one, accepted or not, else the good one."""
        return self.problem if self.status in ("fail", "accepted") else self.title

    def keeps(self, object_id: str) -> bool:
        kept = object_id in self.keep or object_id.split("|", 1)[0] in self.keep
        return kept and object_id not in self.closed

    @property
    def severity(self) -> str | None:
        if not self.findings:
            return None
        return min((f.severity for f in self.findings), key=SEVERITY_RANK.__getitem__)

    @property
    def action(self) -> str:
        """The recommendation cut to one short instruction ("Turn on DKIM for each domain in the Defender
        portal"), to sit under the problem in lists. The full recommendation goes in the report."""
        first = re.split(r"(?<=[.!?])\s+(?=[A-Z])", self.recommendation.strip(), maxsplit=1)[0].rstrip(".")
        return re.split(r" \(|, so | so that | so |: | such as ", first, maxsplit=1)[0].rstrip(",;")


@dataclass
class Rule:
    key: str
    title: str  # how things should be ("No inactive accounts"): for lists of what passed, was promised or didn't run
    # What's wrong when it isn't ("Accounts nobody uses are still switched on"), in words a client understands: for
    # anything found. It has to read as a problem by itself, and be true of one finding as well as of many.
    problem: str
    category: str
    recommendation: str
    check: Callable[[TenantSnapshot, datetime], RuleResult | tuple]
    # Licence capabilities (``capabilities.FLAGS``) without which this check can't run, so pages can say
    # which licence a client is missing rather than only that the check is unavailable.
    needs: tuple[str, ...] = ()
    # The release that added this check or last changed what it finds ("2.10"). The first time a client is judged
    # with it, what opens and closes isn't news about the client (``findings.sync``).
    revised: str = ""
    # For a changed check whose data takes several nights to be read again: whether this client's has been. Until
    # then every judgement counts as the first one, or the later nights would read as news about the client
    # (``findings.SETTLE_DAYS`` at most).
    settled: Callable[[TenantSnapshot], bool] | None = None
    # A pass that's only good for so long after its data was read, so pages judge this check by the time now, even
    # when nothing has been collected since (``findings.judge``).
    lapses: bool = False
    # A check for what's new: what it finds the first time it can judge a client is where that client starts, also
    # for a client added later, so it's stored and nobody is alerted. Needs ``revised``.
    starts_quiet: bool = False
    # The data it judges is read through the day as well (``daytime.SOURCES``), so it's judged again after such a
    # read. One that also needs data only the night reads must not say so.
    by_day: bool = False


RULES: list[Rule] = []
# Each check's problem name by its key, for a list of findings. The key names the check wherever something is stored,
# linked or matched, so either name can be reworded.
PROBLEM_NAMES: dict[str, str] = {}


def rule(
    key: str,
    title: str,
    problem: str,
    category: str,
    recommendation: str,
    *,
    needs: tuple[str, ...] = (),
    revised: str = "",
    settled: Callable[[TenantSnapshot], bool] | None = None,
    lapses: bool = False,
    starts_quiet: bool = False,
    by_day: bool = False,
):
    def decorator(fn):
        PROBLEM_NAMES[key] = problem
        RULES.append(
            Rule(
                key,
                title,
                problem,
                category,
                recommendation,
                fn,
                needs,
                revised,
                settled,
                lapses=lapses,
                starts_quiet=starts_quiet,
                by_day=by_day,
            )
        )
        return fn

    return decorator


def _unavailable(reason: str) -> tuple:
    return ("unavailable", reason, [])


def _absent(reason: str) -> tuple:
    """Unavailable because the client has none of what this check is about. Earlier findings stay, in case the
    licence or the data comes back."""
    return ("unavailable", reason, [], None, [], "kept")


def _nothing(reason: str) -> tuple:
    """Like ``_absent``, but earlier findings are closed: the check no longer applies to what they were about."""
    return ("unavailable", reason, [], None, [], "none")


def _nothing_in_part(reason: str, keep: list[str], closed: list[str]) -> tuple:
    """Unavailable because only part of the data could be read, and that part showed nothing. Earlier findings stay,
    but for those in ``closed``."""
    return ("unavailable", reason, [], None, keep, "", True, closed)


def _with_ended(result: tuple, ended: list[str]) -> tuple:
    """A pass or fail, with the ids that are only no problem because their access has ended."""
    return (*result, None, [], "", False, [], ended)


# Where a check with nothing to look at really has nothing: no mailboxes, no SharePoint, no teams. Anywhere else (no
# Intune, no company computers enrolled, no Conditional Access) what a pass would say still isn't known to be so.
SERVICES = frozenset({"Email", "Storage", "Sharing", "Groups"})

READ_LATELY = timedelta(days=2)  # after two missed nights, what was fine may not be any more


def _too_old(snap: TenantSnapshot, now: datetime, *collectors: str) -> str:
    """Why what ``collectors`` last read is too old to say how things are now, or "". For a check whose answer goes
    out of date by itself, together with ``lapses``."""
    read = min(snap.read_at(c, now) for c in collectors)
    if now - read <= READ_LATELY:
        return ""
    return f"Last read on {day(read.isoformat())}, which is too long ago to say how things are now"


def _open_now(snap: TenantSnapshot, key: str) -> set[str]:
    """The IDs of a check's findings that are open, for one that must know what it said before."""
    sql = "SELECT object_id FROM findings WHERE tenant_id = ? AND rule_key = ? AND resolved_at IS NULL"
    return {r["object_id"] for r in snap.conn.execute(sql, (snap.tenant["id"], key))}


def _subjects(findings: list[Finding]) -> int:
    """How many different things (domains, say) the findings are about."""
    return len({f.subject for f in findings})


def _all_are(n: int, noun: str) -> str:
    """ "All 4 admins are", or "The 1 admin is"."""
    return f"{every(n, noun, start=True)} {verb(n, 'is', 'are')}"


def _label(row: dict) -> str:
    return row.get("userPrincipalName") or row.get("displayName") or row.get("_id", "?")


def _names(snap: TenantSnapshot) -> dict[str, str]:
    """Best available label for any object ID seen in the tenant's snapshots."""
    names: dict[str, str] = {}
    for rows in (
        snap.objects("conditional_access", "ca_group"),
        snap.objects("admin_roles", "role_assignment"),
        snap.objects("mfa_registration", "mfa_registration"),
        snap.objects("users", "user"),
    ):
        for r in rows or []:
            key = r.get("principalId") or r["_id"]
            label = r.get("userPrincipalName") or r.get("displayName")
            if label:
                names[key] = label
    return names


def evaluate(snap: TenantSnapshot, now: datetime | None = None, only: set[str] | None = None) -> list[RuleResult]:
    """Run every check (or just the keys in ``only``) against the snapshot, in ``RULES`` order."""
    now = now or datetime.now(UTC)
    results = []
    for r in RULES:
        if only is not None and r.key not in only:
            continue
        asked_before = set(snap.asked)
        snap.asked.clear()
        # A check returns (status, summary, findings) and may add advice that replaces the default, and end with a
        # function that words the summary for some of the findings (``RuleResult.say``).
        try:
            status, summary, findings, *extra = r.check(snap, now)
            say = extra.pop() if extra and callable(extra[-1]) else None
            # What somebody really did comes before what a setting only allows.
            findings.sort(key=lambda f: (SEVERITY_RANK[f.severity], not f.seen, f.subject.lower()))
        except Exception as exc:  # one broken check mustn't blank the whole report
            logging.getLogger(__name__).exception("Check %s failed", r.key)
            status, summary, findings, extra = "unavailable", f"This check couldn't run: {type(exc).__name__}", [], []
            say = None
        read = frozenset(snap.asked)
        snap.asked.update(asked_before)
        advice = extra[0] if extra and extra[0] is not None else r.recommendation
        results.append(
            RuleResult(
                r.key,
                r.title,
                r.category,
                status,
                summary,
                advice,
                findings,
                list(extra[1]) if len(extra) > 1 else [],
                extra[2] if len(extra) > 2 and status == "unavailable" else "",
                bool(len(extra) > 3 and extra[3] and status == "unavailable"),
                list(extra[4]) if len(extra) > 4 else [],
                list(extra[5]) if len(extra) > 5 else [],
                read=read,
                say=say,
            )
        )
    return results
