"""Access reviews (Entra ID Governance): what each one covers, its rounds, and whether reviewers act.

``collectors/access_reviews.py`` reads the reviews with the helpers here that make sense of Microsoft's scopes. The
report, the checks and the evidence answers read what's stored through ``reviews`` and ``standing``, so all three
say the same thing about a client.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import unquote_plus

from .devices import parse_ts
from .outsiders import is_guest, is_outside_member
from .snapshot import TenantSnapshot
from .text import plural, verb

ADMINS, GUESTS, GROUPS, APPS, PACKAGES = "Admin roles", "Guests", "Groups and teams", "Apps", "Access packages"
OTHER = "Something else"
FINISHED = {"Completed", "Completing", "AutoReviewing", "AutoReviewed", "Applied", "Applying"}
DECIDED = ("Approve", "Deny", "DontKnow")
FRESH_DAYS = 365  # a review of access is expected at least once a year
MOSTLY = 0.5  # reviewers acted when they decided at least this share of a round


# -- What a review covers, from Microsoft's scopes --------------------------------------------------


def queries(scope) -> list[str]:
    """Every query in an access review's scope, however it's nested, as plain lower-case text."""
    if isinstance(scope, dict):
        own = scope.get("query")
        found = [unquote_plus(own).lower()] if isinstance(own, str) else []
        return found + [q for k, v in scope.items() if k != "query" for q in queries(v)]
    if isinstance(scope, list):
        return [q for item in scope for q in queries(item)]
    return []


def covers(*scopes) -> list[str]:
    """What a review looks at, from its scope and the scope that lists what it runs over."""
    asked = [q for s in scopes for q in queries(s)]
    text = " ".join(asked)
    out = []
    if "/rolemanagement/directory" in text and "microsoft.graph.serviceprincipal" not in text:
        out.append(ADMINS)
    if "usertype eq 'guest'" in text:
        out.append(GUESTS)
    if re.search(r"/(groups|teams)\b", text):
        out.append(GROUPS)
    if "accesspackageassignments" in text:
        out.append(PACKAGES)
    if "/serviceprincipals" in text or "microsoft.graph.serviceprincipal" in text:
        out.append(APPS)
    return out or [OTHER]


def group_ids(*scopes) -> list[str]:
    """The groups a review names one by one."""
    found = [g for s in scopes for q in queries(s) for g in re.findall(r"/(?:groups|teams)/([^/?&\s]+)", q)]
    return list(dict.fromkeys(found))


# -- What's stored -----------------------------------------------------------------------------------


@dataclass
class Round:
    """One time a review ran. A review over every group runs once per group: those are one round."""

    start: str
    end: str
    finished: bool
    approved: int = 0
    denied: int = 0
    unsure: int = 0
    waiting: int = 0  # not reviewed
    unread: bool = False  # some of its decisions couldn't be read
    reviewers: list[str] = field(default_factory=list)

    @property
    def decided(self) -> int:
        return self.approved + self.denied + self.unsure

    @property
    def total(self) -> int:
        return self.decided + self.waiting

    @property
    def acted(self) -> bool:
        """Reviewers decided on at least half of the access in front of them."""
        return self.total == 0 or self.decided / self.total >= MOSTLY


@dataclass
class Review:
    id: str
    name: str
    covers: list[str]
    groups: list[str]
    reviewers: str
    often: str
    status: str
    rounds: list[Round]  # newest first

    @property
    def last(self) -> Round | None:
        """The latest round that has finished."""
        return next((r for r in self.rounds if r.finished), None)

    @property
    def running(self) -> bool:
        return any(not r.finished for r in self.rounds) and self.status not in FINISHED


def status(snap: TenantSnapshot) -> dict | None:
    """How reading them went: None when never collected, else ``state`` (``collectors/batch_reads.py``)."""
    rows = snap.objects("access_reviews", "access_review_status")
    if rows is None:
        return None
    return rows[0] if rows and isinstance(rows[0], dict) else {}


def _count(row: dict, key: str) -> int:
    value = (row.get("counts") or {}).get(key) if isinstance(row.get("counts"), dict) else 0
    return value if isinstance(value, int) else 0


def reviews(snap: TenantSnapshot, now: datetime) -> list[Review]:
    """Every access review with its rounds, newest first, as they stood when they were read."""
    now = snap.read_at("access_reviews", now)
    by_review: dict[str, dict[str, Round]] = {}
    for i in snap.objects("access_reviews", "access_review_round") or []:
        start, end = parse_ts(i.get("start")), parse_ts(i.get("end"))
        if start is None or start > now:  # scheduled, not started
            continue
        day = start.date().isoformat()
        finished = i.get("status") in FINISHED or (end is not None and end <= now)
        r = by_review.setdefault(str(i.get("reviewId")), {}).setdefault(day, Round(day, "", True))
        r.finished &= finished
        r.end = max(r.end, end.date().isoformat() if end else "")
        r.approved += _count(i, "Approve")
        r.denied += _count(i, "Deny")
        r.unsure += _count(i, "DontKnow")
        r.waiting += _count(i, "NotReviewed")
        r.unread |= i.get("counts") is None
        r.reviewers += [n for n in i.get("reviewedBy") or [] if isinstance(n, str) and n not in r.reviewers]
    out = []
    for d in snap.objects("access_reviews", "access_review") or []:
        rounds = by_review.get(str(d.get("_id")), {})
        out.append(
            Review(
                str(d.get("_id")),
                d.get("name") if isinstance(d.get("name"), str) and d["name"] else "Unnamed review",
                [c for c in d.get("covers") or [] if isinstance(c, str)],
                [g for g in d.get("groups") or [] if isinstance(g, str)],
                d.get("reviewers") if isinstance(d.get("reviewers"), str) else "",
                d.get("often") if isinstance(d.get("often"), str) else "",
                d.get("status") if isinstance(d.get("status"), str) else "",
                [rounds[day] for day in sorted(rounds, reverse=True)],
            )
        )
    return out


def role_groups(snap: TenantSnapshot) -> set[str]:
    """The groups that hold an admin role: reviewing who is in one reviews admins."""
    return {
        r["principalId"].lower()
        for r in snap.objects("admin_roles", "role_assignment") or []
        if r.get("principalType") == "group" and isinstance(r.get("principalId"), str)
    }


def covering(snap: TenantSnapshot, found: list[Review], what: str) -> list[Review]:
    """The reviews that look at ``what`` (``ADMINS`` or ``GUESTS``)."""
    held = role_groups(snap) if what == ADMINS else set()
    return [r for r in found if what in r.covers or held & set(r.groups)]


# -- Whether something is reviewed --------------------------------------------------------------------

DONE, UNDERWAY, IGNORED, OLD, NEVER, UNREAD = "done", "underway", "ignored", "old", "never", "unread"
_BEST = (DONE, UNREAD, UNDERWAY, IGNORED, OLD)


def _day(iso: str) -> str:
    at = datetime.fromisoformat(iso)
    return f"{at.day} {at:%b %Y}"


def _one(review: Review, now: datetime) -> tuple[str, str]:
    last = review.last
    fresh = (now - timedelta(days=FRESH_DAYS)).date().isoformat()
    if last is None:
        if review.running or review.status not in FINISHED:
            return UNDERWAY, f'"{review.name}" is set up, but its first round hasn\'t finished'
        return OLD, f'"{review.name}" hasn\'t run in the last year'
    if (last.end or last.start) < fresh:
        return OLD, f'"{review.name}" last finished on {_day(last.end or last.start)}, more than a year ago'
    when = f"on {_day(last.end or last.start)}"
    if last.unread:
        return UNREAD, f'"{review.name}" finished {when}, but its decisions couldn\'t be read'
    if not last.acted:
        return IGNORED, (
            f'Reviewers decided on only {last.decided} of {last.total} in "{review.name}", which finished {when}'
        )
    if not last.total:
        return DONE, f'"{review.name}" finished {when} with nobody to review'
    removed = f", {last.denied} to be removed" if last.denied else ""
    return DONE, f'"{review.name}" finished {when}: {last.decided} of {plural(last.total, "decision")} made{removed}'


def no_guests(snap) -> str:
    """ "There are no guest accounts to review" when nobody is marked as a guest, and "" when somebody is. A review of
    guests goes by the mark, so it says when others from outside are set up as members, which one wouldn't cover."""
    users = snap.objects("users", "user") or []
    if any(is_guest(u) for u in users):
        return ""
    n = sum(is_outside_member(u) for u in users)
    said = f". {plural(n, 'account')} from outside {verb(n, 'is', 'are')} set up as {verb(n, 'a member', 'members')}, "
    return "There are no guest accounts to review" + (f"{said}which a review of guests doesn't cover" if n else "")


def standing(snap: TenantSnapshot, what: str, now: datetime) -> tuple[str, str]:
    """How the review of ``what`` stands (``DONE`` and so on) and a sentence saying so, from the best of the
    reviews that cover it. Only for a client whose reviews were read."""
    now = snap.read_at("access_reviews", now)
    found = [_one(r, now) for r in covering(snap, reviews(snap, now), what)]
    if not found:
        return NEVER, f"No access review covers {'admin roles' if what == ADMINS else 'guests'}"
    return min(found, key=lambda f: _BEST.index(f[0]))
