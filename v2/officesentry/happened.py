"""What happened, next to what a setting says.

A check that reads a setting passes when the setting looks right. Where Office Sentry also holds a record of the thing
the setting should stop, the two are compared here, and a check with somebody who got past it doesn't pass
(``Finding.seen``). To say that, it has to be true that the setting was in force at the time:

* A sign-in that was blocked, or failed, is the setting working. Only what succeeded counts.
* Something from before the setting was switched on proves nothing. ``Then`` reads the setting as Office Sentry stored
  it on the last read ``GRACE`` before and the first read after. Where nothing that old is held, the date Microsoft says
  the setting last changed stands in for it. Without either it isn't known, and isn't counted.

A pass says what it rests on: that nobody got past it, or that it comes from the setting alone and why.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import coverage, past_policy
from .devices import parse_ts
from .snapshot import TenantSnapshot
from .text import day, plural
from .times import ISO

GRACE = timedelta(hours=24)  # Microsoft: a new policy, or a change to who's in a group, can take a day to count
DAYS = 30

BLOCKED, BEFORE, UNKNOWN = "in force", "before", "unknown"  # what the setting was when something happened


def alone(why: str = "") -> str:
    """What ends the summary of a pass that nothing recorded backs up."""
    return f" (from the setting alone{': ' + why if why else ''})"


class Then:
    """A client's settings around an earlier time, from what was stored then. One for each data source, kept with the
    snapshot: many checks and people ask about the same few nights."""

    def __init__(self, snap: TenantSnapshot, collector: str):
        self.snap, self.collector = snap, collector
        rows = snap.conn.execute(
            "SELECT finished_at FROM runs WHERE tenant_id = ? AND collector = ? AND finished_at IS NOT NULL"
            " AND status IN ('succeeded', 'partial')" + (" AND finished_at <= ?" if snap.as_of else "") + " ORDER BY 1",
            (snap.tenant["id"], collector, *((snap.as_of,) if snap.as_of else ())),
        )
        self.reads = [r["finished_at"] for r in rows]
        self._held: dict[str, TenantSnapshot] = {}

    @classmethod
    def of(cls, snap: TenantSnapshot, collector: str) -> Then:
        key = ("happened", collector, snap.as_of)
        if key not in snap.memo:
            snap.memo[key] = cls(snap, collector)
        return snap.memo[key]

    def _at(self, read: str) -> TenantSnapshot | None:
        if read not in self._held:
            self._held[read] = TenantSnapshot(self.snap.conn, self.snap.tenant, as_of=parse_ts(read))
        held = self._held[read]
        return held if self.collector in held.runs else None

    def around(self, when: datetime) -> tuple[TenantSnapshot | None, TenantSnapshot]:
        """The settings as last read ``GRACE`` before ``when`` (None when nothing that old is held), and as first read
        after it."""
        i = bisect_right(self.reads, (when - GRACE).strftime(ISO))
        j = bisect_left(self.reads, when.strftime(ISO))
        before = self._at(self.reads[i - 1]) if i else None
        after = self._at(self.reads[j]) if j < len(self.reads) - 1 else None
        return before, after or self.snap

    def was(
        self,
        when: datetime | None,
        holds: Callable[[TenantSnapshot], bool],
        changed: Callable[[TenantSnapshot], datetime | None] = lambda snap: None,
    ) -> str:
        """Whether a setting was in force ``when`` something happened: ``holds`` says whether it is in a snapshot, and
        ``changed`` when Microsoft says it last changed."""
        if when is None:
            return UNKNOWN
        before, after = self.around(when)
        if not holds(after):
            return BEFORE  # or switched off since
        since = changed(after)
        if before is None:
            return BLOCKED if since is not None and since <= when - GRACE else UNKNOWN
        if not holds(before):
            return BEFORE
        # Changed around then: it may have been off for an hour, and nothing stored shows it.
        return UNKNOWN if since is not None and since > when - GRACE else BLOCKED


# -- Conditional Access as it was ------------------------------------------------------------------------


def _policies(snap: TenantSnapshot) -> list[dict]:
    return snap.objects("conditional_access", "ca_policy") or []


def _directory(snap: TenantSnapshot) -> coverage.Directory | None:
    """Who is in which group and holds which role. Kept with the snapshot, since it's asked of each person."""
    key = ("happened directory", snap.as_of)
    if key not in snap.memo:
        snap.memo[key] = coverage.directory(snap, names=False)
    return snap.memo[key]


def covering(
    snap: TenantSnapshot, test: Callable[[dict], bool], uid: str = "", user_type: str = "Member"
) -> list[dict]:
    """The policies that are on and pass ``test``, only those meant for one person when ``uid`` is given."""
    found = [p for p in _policies(snap) if p.get("state") == "enabled" and test(p)]
    if not uid or not found:
        return found
    d = _directory(snap)
    return [p for p in found if d and coverage.applies(p, uid, user_type, d)]


def _defaults_on(snap: TenantSnapshot) -> bool:
    rows = snap.objects("conditional_access", "security_defaults")
    return bool(rows and rows[0].get("isEnabled"))


def policy_was(
    snap: TenantSnapshot,
    when: datetime | None,
    test: Callable[[dict], bool],
    uid: str = "",
    user_type: str = "Member",
    defaults: bool = False,
) -> str:
    """Whether a policy that passes ``test`` was in force then, for one person when ``uid`` is given. ``defaults``:
    Security Defaults do the same."""

    def holds(then: TenantSnapshot) -> bool:
        return (defaults and _defaults_on(then)) or bool(covering(then, test, uid, user_type))

    def changed(then: TenantSnapshot) -> datetime | None:
        if defaults and _defaults_on(then):
            return None  # Microsoft doesn't say when they were switched on
        dates = [
            parse_ts(p.get("modifiedDateTime")) or parse_ts(p.get("createdDateTime"))
            for p in covering(then, test, uid, user_type)
        ]
        return min((d for d in dates if d), default=None)  # one of them that's older is enough

    return Then.of(snap, "conditional_access").was(when, holds, changed)


# -- Who got past a setting ------------------------------------------------------------------------------


@dataclass
class Person:
    """Somebody who did what a setting should stop, as recorded."""

    label: str
    uid: str
    n: int
    last: str
    how: list[str] = field(default_factory=list)  # with which protocols, in which apps
    left_out: bool = False  # the policy leaves them out

    @property
    def when(self) -> datetime | None:
        return parse_ts(self.last)

    @property
    def often(self) -> str:
        """ "4 times in the last 30 days, last on 23 Dec 2026"."""
        return f"{'once' if self.n == 1 else plural(self.n, 'time')} in the last {DAYS} days, last on {day(self.last)}"


@dataclass
class Compared:
    """A setting next to what's recorded."""

    past: list[Person] = field(default_factory=list)  # got past it while it was in force
    before: list[Person] = field(default_factory=list)  # did it before it was
    unsure: list[Person] = field(default_factory=list)  # did it, and whether it was in force then isn't known
    unread: str = ""  # why there's no whole record to go by
    noun: str = "account"

    def add(self, person: Person, was: str) -> None:
        {BLOCKED: self.past, BEFORE: self.before, UNKNOWN: self.unsure}[was].append(person)

    def but(self, did: str) -> str:
        """What to add to a failing check's setting: ", but 2 accounts still signed in with ...". A summary goes into
        evidence for auditors and insurers too, so it counts them and the check's findings name them."""
        return f", but {plural(len(self.past), self.noun)} still {did}, last on {day(max(p.last for p in self.past))}"

    def backed(self, nobody: str, did: str) -> str:
        """What to add to a passing one. ``nobody``: "nobody has signed in with an old protocol"; ``did``: "signed in
        that way", of the people who did before the setting was on: counted, since they did nothing it stopped."""
        for people, why in (
            (self.unsure, "Office Sentry can't tell whether it was on by then"),
            (self.before, "before it was on"),
        ):
            if not people:
                continue
            said = f"{plural(len(people), self.noun)} last {did} on {day(max(p.last for p in people))}"
            if people is self.unsure:
                return alone(f"{said}, and {why}")
            return f". {said}, {why}" + (alone(self.unread) if self.unread else "")
        return alone(self.unread) if self.unread else f", and {nobody} in the last {DAYS} days"


def _label(uid: str, users: dict[str, dict], user: str) -> str:
    known = users.get(uid) or {}
    return user or known.get("userPrincipalName") or known.get("displayName") or uid or "Unknown"


def people(snap: TenantSnapshot) -> dict[str, dict]:
    return {u["_id"]: u for u in snap.objects("users", "user") or []}


OLD_NAMES = {"Authenticated SMTP": "SMTP AUTH", "IMAP4": "IMAP", "POP3": "POP", "Other clients": "an old mail app"}


def old_sign_ins(snap: TenantSnapshot, wanted: Callable[[str], bool] = bool) -> tuple[list[Person], str]:
    """Who signed in with an old protocol in the last 30 days, and why the record of it isn't whole ("" when it is).
    Only sign-ins that succeeded: the others were blocked, or somebody guessing."""
    status = (snap.objects("legacy_signins", "legacy_signin_status") or [None])[0]
    if status is None:
        return [], "old sign-ins haven't been read yet"
    if status.get("available") is not True:
        return [], "this client's sign-in log can't be read"
    users = people(snap)
    ids = {str(u.get("userPrincipalName") or "").lower(): uid for uid, u in users.items()}
    found: dict[str, Person] = {}
    for r in snap.objects("legacy_signins", "legacy_signin") or []:
        user, client = str(r.get("user") or ""), str(r.get("client") or "")
        n = r.get("succeeded")
        if not isinstance(n, int) or n <= 0 or not wanted(client):
            continue
        uid = r["userId"] if isinstance(r.get("userId"), str) else ids.get(user.lower(), "")
        p = found.setdefault(uid or user.lower(), Person(_label(uid, users, user), uid, 0, ""))
        p.n += n
        p.last = max(p.last, str(r.get("lastSuccess") or ""))
        if (name := OLD_NAMES.get(client, client)) not in p.how:
            p.how.append(name)
    part = snap.runs["legacy_signins"]["status"] == "partial"
    return list(found.values()), "part of the sign-in log couldn't be read" if part else ""


def slipped(snap: TenantSnapshot, what: str, policies: Iterable[dict]) -> tuple[list[dict], str]:
    """The stored sign-ins that got in without a policy of a kind (``past_policy``), and why they aren't the whole
    record for ``policies`` ("" when they are)."""
    status = (snap.objects("sign_ins", "past_policy_status") or [None])[0]
    if status is None:
        log = (snap.objects("sign_ins", "sign_in_status") or [None])[0]
        unread = log is not None and log.get("available") is not True
        return [], "this client's sign-in log can't be read" if unread else "sign-ins haven't been compared yet"
    rows = [r for r in snap.objects("sign_ins", "past_policy_sign_in") or [] if r.get("what") == what]
    asked = set((status.get("asked") or {}).get(what) or [])
    since, known_from = parse_ts(status.get("since")), parse_ts((status.get("knownFrom") or {}).get(what))
    why = ""
    if any(p.get("excludeApplications") for p in _apps(policies)):
        why = "a policy that leaves an app out can be skipped at other sign-ins too, and Microsoft doesn't say when"
    elif {p["_id"] for p in policies} - asked:
        why = "a policy is newer than the sign-ins last read"
    elif known_from is None:
        why = "no sign-in in the last 30 days says enough to compare"
    elif status.get("missing"):
        why = "some of the sign-in log hasn't been read yet"
    elif since and known_from > since + timedelta(days=2) and _older(snap, known_from):
        why = f"sign-ins have only been compared since {day(known_from.strftime(ISO))}"
    return rows, why


def _apps(policies: Iterable[dict]) -> list[dict]:
    return [(p.get("conditions") or {}).get("applications") or {} for p in policies]


def _older(snap: TenantSnapshot, known_from: datetime) -> bool:
    """Whether there were sign-ins before the first that could be compared, rather than nobody signing in."""
    status = (snap.objects("sign_ins", "sign_in_policy_status") or [{}])[0]
    first = parse_ts(status.get("knownFrom"))
    return first is not None and first < known_from - timedelta(days=1)


def past_policies(snap: TenantSnapshot, what: str, accounts: dict[str, tuple[str, str]]) -> Compared:
    """The people among ``accounts`` (id: their name and type) who got in without the policies that ask them for
    ``what``. Somebody no such policy covers isn't among them: that's a gap in the setting, which the check has."""

    def asks(policy: dict) -> bool:
        return past_policy.asks(policy, what)

    policies = covering(snap, past_policy.KINDS[what])
    rows, unread = slipped(snap, what, policies)
    out = Compared(unread=unread)
    for r in rows:
        uid = r.get("userId")
        if uid not in accounts:
            continue
        label, user_type = accounts[uid]
        if covering(snap, asks, uid, user_type):
            person = Person(label, uid, r.get("signIns") or 0, r.get("last") or "", list(r.get("apps") or []))
            out.add(person, policy_was(snap, person.when, asks, uid, user_type))
    return out


# -- What people did for themselves -----------------------------------------------------------------------


def did_themselves(snap: TenantSnapshot, what: str) -> tuple[list[Person], str]:
    """Who registered an app, made a group or invited a guest in the last 30 days (``adminactivity.self_service``),
    leaving out whoever holds an admin role: the settings are about everybody else."""
    rows, unread = _audited(snap, "self_service")
    if not unread and not _window(snap).get("selfService"):
        unread = "who did it hasn't been read yet"
    return _not_admins(
        snap,
        [
            Person(
                r.get("user") or r["userId"], r["userId"], r.get("times") or 1, r.get("last") or "", r.get("made") or []
            )
            for r in rows
            if r.get("what") == what and r.get("userId")
        ],
        unread,
    )


def approved_apps(snap: TenantSnapshot, powerful: bool) -> tuple[list[Person], str]:
    """Who approved an app for themselves in the last 30 days, or only the powerful ones, but for admins and Office
    Sentry's own app."""
    rows, unread = _audited(snap, "admin_event")
    found: dict[str, Person] = {}
    for e in rows:
        uid = e.get("actor_id")
        if (
            e.get("kind") != "consent"
            or e.get("result") != "success"
            or e.get("actor_type") != "user"
            or not uid
            or str(e.get("consent") or "").startswith("Admin consent")  # given with an admin role, though only for one
            or str(e.get("for_id") or "").lower() != str(uid).lower()
            or (powerful and not e.get("personal"))
            or {str(a).lower() for a in e.get("app_ids") or []} & snap.own_app_ids
        ):
            continue
        p = found.setdefault(uid, Person(e.get("actor") or uid, uid, 0, ""))
        p.n += 1
        p.last = max(p.last, e.get("time") or "")
        p.how += [t for t in e.get("targets") or [] if t not in p.how]
    return _not_admins(snap, list(found.values()), unread)


def _window(snap: TenantSnapshot) -> dict:
    return (snap.objects("admin_activity", "audit_window") or [{}])[0]


def _audited(snap: TenantSnapshot, kind: str) -> tuple[list[dict], str]:
    window = _window(snap)
    if not snap.has("admin_activity"):
        return [], "the audit log hasn't been read yet"
    if window.get("available") is not True:
        return [], "this client's audit log can't be read"
    return snap.objects("admin_activity", kind) or [], "part of the audit log hasn't been read" if window.get(
        "capped"
    ) else ""


def _not_admins(snap: TenantSnapshot, found: list[Person], unread: str) -> tuple[list[Person], str]:
    roles = snap.objects("admin_roles", "role_assignment")
    if roles is None and found:
        return [], "who holds an admin role hasn't been read"
    admins = {r.get("principalId") for r in roles or []}
    others = [p for p in found if p.uid not in admins]
    if others and any(r.get("principalType") == "group" and r.get("membersRead") is not True for r in roles or []):
        return [], "who holds an admin role through a group isn't known"
    return others, unread


def compare(snap: TenantSnapshot, record: tuple[list[Person], str], collector: str, holds) -> Compared:
    """``record`` next to a setting that Microsoft gives no date for: ``holds`` says whether a snapshot has it on."""
    found = Compared(unread=record[1])
    for p in record[0]:
        found.add(p, Then.of(snap, collector).was(p.when, holds))
    return found


def compared(snap: TenantSnapshot) -> bool:
    """Whether this client's sign-ins have been compared at all, or can't be: until then a check that compares them is
    having its first look (``Rule.settled``)."""
    log = (snap.objects("sign_ins", "sign_in_status") or [None])[0]
    return log is None or log.get("available") is not True or bool(snap.objects("sign_ins", "past_policy_status"))


def audited(snap: TenantSnapshot) -> bool:
    """The same for what people did for themselves."""
    return (
        not snap.has("admin_activity") or _window(snap).get("available") is not True or "selfService" in _window(snap)
    )
