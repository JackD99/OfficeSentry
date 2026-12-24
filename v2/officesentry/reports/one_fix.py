"""What one fix answers: the line on a group of findings that says several of them are one piece of work.

A short list written by hand. Each entry is tested by making that one change in stored data and running every check
again (``tests/test_one_fix.py``): exactly the findings it names close, and nothing new opens. One that fails is taken
off the list, so most groups have no line, and that's right.

A finding the last collections couldn't check again never counts towards what a fix answers: nobody knows whether it's
still there.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass

from .. import coverage
from .finding_groups import PERSON, Things, Together
from .matters import HAS_LEFT

# What somebody leaves behind on their own account and on others'. Together they're one leaver to close, and only when
# the Leavers report says the person has left: a blocked account alone isn't one.
LEFT_BEHIND = frozenset({"licensed_disabled", "ownerless_groups", "blocked_manager"})


def _takes_a_key(things: Things, uid: str) -> bool:
    """Somebody signs in with it by hand. A service account, or the one directory sync uses, can't use a key."""
    user = things.users[uid]
    return not coverage.care(user, "mfa") or bool(coverage.BREAK_GLASS_NAME.search(_names(user)))


def _names(user: dict) -> str:
    return " ".join(str(user.get(k) or "") for k in ("userPrincipalName", "displayName"))


def _can_be_blocked(things: Things, uid: str) -> bool:
    """Blocking it leaves nothing else to put right: no licence on a blocked account, nobody reporting to one and no
    group without an owner. Never an account whose name says something may depend on it."""
    return not things.users[uid].get("licensed") and _nothing_depends_on(things, uid)


def _licensed(things: Things, uid: str) -> bool:
    return bool(things.users[uid].get("licensed")) and _nothing_depends_on(things, uid)


def _nothing_depends_on(things: Things, uid: str) -> bool:
    return not coverage.care(things.users[uid], "inactive") and uid not in things.answered_for


@dataclass(frozen=True)
class Fix:
    key: str
    says: str  # "{}" is what it answers: "both", "all 3", "3 of the 6"
    closes: frozenset[str]  # the checks whose finding on the account it closes
    only_with: str  # the check that has to be one of them
    fits: Callable[[Things, str], bool]
    unless: str = ""  # a check whose finding on it makes this the wrong thing to say


FIXES = (
    Fix(
        "shared_mailbox",
        "Blocking sign-in to this shared mailbox answers {}.",
        frozenset({"shared_mailbox_signin", "stale_users", "users_mfa_registered", "phone_only_mfa"}),
        "shared_mailbox_signin",
        _can_be_blocked,
    ),
    Fix(
        "guest",
        "If this guest isn't needed any more, removing them answers {}.",
        frozenset({"pending_guests", "stale_users"}),
        "pending_guests",
        lambda things, uid: uid not in things.answered_for,
    ),
    Fix(
        "unused",
        "If nobody needs this account, blocking it answers {}.",
        frozenset({"stale_users", "users_mfa_registered", "phone_only_mfa"}),
        "stale_users",
        _can_be_blocked,
    ),
    Fix(
        "unused_licensed",
        "If nobody needs this account, blocking it and removing its licence answers {}.",
        frozenset({"stale_users", "users_mfa_registered", "phone_only_mfa"}),
        "stale_users",
        _licensed,
        unless="shared_mailbox_signin",  # its licence may be what its size needs
    ),
    Fix(
        "security_key",
        "A security key on this account answers {}.",
        frozenset({"admin_mfa", "users_mfa_registered", "admin_phishing_resistant", "phone_only_mfa"}),
        "admin_phishing_resistant",
        _takes_a_key,
    ),
)


def _of(n: int, total: int) -> str:
    return ("both" if n == 2 else f"all {n}") if n == total else f"{n} of the {total}"


def answers(things: Things, group: Together, unchecked: Collection[int] = ()) -> tuple[Fix | None, list]:
    """The fix that answers most of a group's findings, and the findings it answers: two or more, or none at all.
    ``unchecked`` are the ids of findings that couldn't be checked again lately."""
    best: tuple[Fix | None, list] = (None, [])
    if group.thing.kind != PERSON:
        return best
    rows = [r for r in group.rows if r["id"] not in unchecked and things.itself(r) == group.thing]
    flagged = {r["rule_key"] for r in group.rows}
    for fix in FIXES:
        closed = [r for r in rows if r["rule_key"] in fix.closes]
        if (
            len(closed) > max(1, len(best[1]))
            and fix.only_with in {r["rule_key"] for r in closed}
            and fix.unless not in flagged
            and fix.fits(things, group.thing.id)
        ):
            best = (fix, closed)
    return best


def line(things: Things, group: Together, unchecked: Collection[int] = ()) -> str:
    """ "A security key on this account answers 3 of the 6.", "4 loose ends from one person leaving.", or "" when
    nothing can be said that's known to be true."""
    total = len(group.rows)
    if group.thing.kind == PERSON and things.marks.get(group.thing.id) == HAS_LEFT:
        left = sum(r["rule_key"] in LEFT_BEHIND and r["id"] not in unchecked for r in group.rows)
        if left > 1:
            of = f"{left} loose ends" if left == total else f"{left} of the {total} are loose ends"
            return f"{of} from one person leaving."
    fix, closed = answers(things, group, unchecked)
    return fix.says.format(_of(len(closed), total)) if fix else ""
