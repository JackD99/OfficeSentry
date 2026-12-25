"""Who is from outside: the one rule for telling somebody who signs in with another organisation's account.

Microsoft marks most of them as guests, but an outside account can also be set up as a member, which gives it the
same standing as staff. Companies with several tenants do it on purpose, to share people between them. So a report
that only goes by the guest mark misses some. Every page that counts or names guests counts from here, so they agree.

What Microsoft itself decides by the mark (which Conditional Access policies cover someone, say) still goes by
``userType``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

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


def address(user: dict) -> str:
    """The address somebody from outside is known by: "ann@theirs.com" for ann_theirs.com#EXT#@ours.com."""
    given = str(user.get("mail") or user.get("userPrincipalName") or "")
    at, _, domain = given.partition("#EXT#")[0].rpartition("_")
    return f"{at}@{domain}" if "#EXT#" in given and at and "." in domain else given


def outside_members(snap) -> set[str]:
    """The ids of the accounts set up as members that are from outside. A role or a group doesn't say as much about
    its people as the account does, so check the account too."""
    return {u["_id"] for u in snap.objects("users", "user") or [] if is_outside_member(u)}


def marked_guests(group: dict) -> int:
    """How many of a collected group's people from outside are guests, not members: what a page marks as worth a
    look."""
    return max((group.get("guestCount") or 0) - (group.get("outsideMemberCount") or 0), 0)


GUESTS_KEPT = 50  # guest addresses kept per group and per site, as the collectors do


def _with(row: dict, addresses: set[str], unnamed: int = 0) -> dict:
    """A collected group or site with these people counted among its guests, if they aren't already. ``unnamed`` more
    are there too, whose addresses weren't kept."""
    listed = [g for g in row.get("guests") or [] if isinstance(g, str)]
    known = {g.lower() for g in listed}
    added = [a for a in addresses if a.lower() not in known]
    return row | {
        "guests": sorted([*listed, *added])[:GUESTS_KEPT],
        "guestCount": (row.get("guestCount") or 0) + len(added) + unnamed,
    }


def counted_in_groups(
    groups: list[dict], users: list[dict], next_read: Callable[[str], dict | None] = lambda group_id: None
) -> list[dict]:
    """Collected groups with their members from outside among their guests, as they're stored since 2.13. Groups read
    before that counted only guests, so next to newer ones everybody else from outside would look newly added. Their
    members were stored, so who was from outside then is worked out from the accounts read with them. For a
    group whose member list was too long to store whole, it's who ``next_read`` found there: the group as it was first
    read since. Until it has been, it stays as it was."""
    outside = {
        u.get("_id"): str(u.get("mail") or u.get("userPrincipalName") or "") for u in users if is_outside_member(u)
    }
    out = []
    for g in groups:
        if not g.get("examined") or "outsideMemberCount" in g:
            out.append(g)
            continue
        found = {outside[i] for i in g.get("memberIds") or [] if outside.get(i)}
        unnamed = 0
        if not g.get("memberIdsComplete"):
            since = next_read(g["_id"])
            if since is None:
                out.append(g)
                continue
            listed = {str(a).lower() for a in since.get("guests") or []}
            found |= {a for a in outside.values() if a and a.lower() in listed}
            if (since.get("guestCount") or 0) > len(listed):  # only the first were kept
                unnamed = max((since.get("outsideMemberCount") or 0) - len(found), 0)
        count = {"outsideMemberCount": len(found) + unnamed, "outsideMembers": sorted(found)}
        out.append(_with(g, found, unnamed) | count)
    return out


def counted_in_sites(sites: list[dict], groups: list[dict]) -> list[dict]:
    """The same for collected sites, whose guests include those of the site's Microsoft 365 group: ``groups`` as
    ``counted_in_groups`` gives them."""
    added = {g.get("_id"): g["outsideMembers"] for g in groups if g.get("outsideMembers")}
    of = lambda s: added.get((s.get("group") or {}).get("id")) if isinstance(s.get("group"), dict) else None  # noqa: E731
    return [_with(s, {a.lower() for a in found}) if (found := of(s)) else s for s in sites]


def as_members(n: int) -> str:
    """ "1 set up as a member", for beside a count of guests. "" when there are none."""
    return f"{n} set up as {'a member' if n == 1 else 'members'}" if n else ""


def counted(users: Iterable[dict], noun: str = "guest") -> str:
    """ "3 guests", or "3 guests (1 set up as a member)", of the people from outside among these."""
    found = [u for u in users if from_outside(u)]
    said = as_members(sum(is_outside_member(u) for u in found))
    return plural(len(found), noun) + (f" ({said})" if said else "")
