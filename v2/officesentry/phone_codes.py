"""Who can no longer use a text or call to sign in, and from when.

Microsoft is retiring the text and voice codes Entra ID sends itself: on 1 February 2027 for everyone except
Global Administrators and external users, who follow on 1 July 2027. Guests whose account belongs to the
client's own tenant go in February. From then on, someone with no other second factor has to register a
passkey before they can sign in.
https://learn.microsoft.com/en-us/entra/identity/authentication/concept-sms-voice-retirement

The Passwords and sign-in methods report, its figures across clients, Coming up and the account page all
count from here, so they agree. Reads stored snapshots only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from . import clouds
from .authmethods import strength
from .snapshot import TenantSnapshot

MOST = date(2027, 2, 1)
LATER = date(2027, 7, 1)  # Global Administrators and external users
DATES = (MOST, LATER)

MEMBER = "Member"
GLOBAL_ADMIN = "Global Administrator"
EXTERNAL = "External user"
INTERNAL_GUEST = "Guest with an account here"

# Office Sentry can't read this, so it's always said rather than assumed either way.
PROVIDER = (
    "A client that has set up its own telephony provider in Entra ID can keep using texts and calls. "
    "Office Sentry can't see whether it has."
)


def applies(tenant) -> bool:
    """The dates are for Microsoft's public cloud (GCC included). It hasn't given any for the others."""
    return clouds.of(tenant).key == clouds.DEFAULT


def is_external(user: dict) -> bool:
    """Someone who signs in with another organisation's account, whether a guest or a member here."""
    return bool(user.get("externalUserState")) or "#ext#" in str(user.get("userPrincipalName") or "").lower()


def global_admins(snap: TenantSnapshot) -> set[str] | None:
    """Who holds Global Administrator all the time. Microsoft's later date is only for the role while it's
    active, so someone who has to activate it (PIM) has everyone else's date. None before roles are read."""
    rows = snap.objects("admin_roles", "role_assignment")
    if rows is None:
        return None
    held: dict[str, set[str]] = {"active": set(), "eligible": set()}
    for r in rows:
        if r.get("roleName") == GLOBAL_ADMIN and r.get("directoryScopeId") in (None, "/") and r.get("principalId"):
            held["active" if r.get("assignment") == "active" else "eligible"].add(r["principalId"])
    return held["active"] - held["eligible"]


def group_of(user: dict, admins: set[str] | None) -> str:
    if is_external(user):
        return EXTERNAL
    if user["_id"] in (admins or ()):
        return GLOBAL_ADMIN
    return INTERNAL_GUEST if user.get("userType") == "Guest" else MEMBER


def ends(group: str) -> date:
    return LATER if group in (GLOBAL_ADMIN, EXTERNAL) else MOST


@dataclass(frozen=True)
class Person:
    user: dict
    group: str
    ends: date
    methods: tuple[str, ...]


def people(snap: TenantSnapshot) -> list[Person] | None:
    """Enabled accounts whose only second factor is a text or call, soonest first. None when that can't be
    told: users or sign-in methods not read yet, or a cloud Microsoft hasn't given a date for."""
    users = snap.objects("users", "user")
    registration = {r["_id"]: r for r in snap.objects("mfa_registration", "mfa_registration") or []}
    if users is None or not registration or not applies(snap.tenant):
        return None
    admins = global_admins(snap)
    found = []
    for u in users:
        s = strength(registration.get(u["_id"]))
        if u.get("accountEnabled") and s is not None and s.phone_only:
            group = group_of(u, admins)
            found.append(Person(u, group, ends(group), tuple(s.labels)))
    return sorted(found, key=lambda p: (p.ends, p.group, str(p.user.get("userPrincipalName") or "").lower()))
