"""Who is from outside: the one rule for telling somebody who signs in with another organisation's account.

Microsoft marks most of them as guests, but an outside account can also be set up as a member, which gives it the
same standing as staff. Companies with several tenants do it on purpose, to share people between them. So a report
that only goes by the guest mark misses some. Every page that counts or names guests counts from here, so they agree.

What Microsoft itself decides by the mark (which Conditional Access policies cover someone, say) still goes by
``userType``.
"""

from __future__ import annotations

from collections.abc import Iterable

from .text import plural

GUEST = "Guest"
OUTSIDE_MEMBER = "Member from outside"
MEMBER = "Member"
OUTSIDE = (GUEST, OUTSIDE_MEMBER)  # the kinds that are from outside, for a figure that opens them


def signs_in_elsewhere(user: dict) -> bool:
    """Someone who signs in with another organisation's account, whether a guest or a member here."""
    return bool(user.get("externalUserState")) or "#ext#" in str(user.get("userPrincipalName") or "").lower()


def is_guest(user: dict) -> bool:
    """Whether Microsoft marks the account as a guest."""
    return str(user.get("userType") or "").lower() == "guest"


def is_outside_member(user: dict) -> bool:
    return not is_guest(user) and signs_in_elsewhere(user)


def from_outside(user: dict) -> bool:
    return is_guest(user) or signs_in_elsewhere(user)


def kind(user: dict) -> str:
    """What a Type column says: Guest, Member from outside or Member."""
    return GUEST if is_guest(user) else OUTSIDE_MEMBER if signs_in_elsewhere(user) else MEMBER


def outside_members(snap) -> set[str]:
    """The ids of the accounts set up as members that are from outside. A role or a group doesn't say as much about
    its people as the account does, so check the account too."""
    return {u["_id"] for u in snap.objects("users", "user") or [] if is_outside_member(u)}


def marked_guests(group: dict) -> int:
    """How many of a collected group's people from outside are guests, not members: what a page marks as worth a
    look."""
    return max((group.get("guestCount") or 0) - (group.get("outsideMemberCount") or 0), 0)


def as_members(n: int) -> str:
    """ "1 set up as a member", for beside a count of guests. "" when there are none."""
    return f"{n} set up as {'a member' if n == 1 else 'members'}" if n else ""


def counted(users: Iterable[dict], noun: str = "guest") -> str:
    """ "3 guests", or "3 guests (1 set up as a member)", of the people from outside among these."""
    found = [u for u in users if from_outside(u)]
    said = as_members(sum(is_outside_member(u) for u in found))
    return plural(len(found), noun) + (f" ({said})" if said else "")
