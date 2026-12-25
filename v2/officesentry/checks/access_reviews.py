"""Checks over Entra ID's access reviews: whether admins and guests are reviewed, and whether reviewers act."""

from __future__ import annotations

from datetime import datetime

from .. import access_reviews as ar
from ..snapshot import TenantSnapshot
from .base import Finding, _unavailable, rule

LICENCE = "Access reviews need Entra ID P2 or ID Governance"


def _judge(snap: TenantSnapshot, now: datetime, what: str):
    status = ar.status(snap)
    if status is None:
        return _unavailable("Access reviews haven't been collected yet")
    state = status.get("state")
    if state != "read":
        return _unavailable(
            {
                "waiting": "Waiting for the client to approve reading access reviews (AccessReview.Read.All)",
                "unlicensed": LICENCE,
            }.get(state, "Access reviews couldn't be read")
        )
    how, text = ar.standing(snap, what, now)
    if how == ar.UNREAD:
        return _unavailable(text)
    if how in (ar.DONE, ar.UNDERWAY):
        return ("pass", text, [])
    return ("fail", text, [Finding("low", "Whole organisation", text, f"access-review-{what.lower()}")])


@rule(
    "admin_access_reviews",
    "Admin roles are reviewed regularly",
    "Admin roles aren't reviewed regularly",
    "Identity",
    "Set up an access review of admin roles in the Microsoft Entra admin center (ID Governance, Privileged Identity "
    "Management, Microsoft Entra roles, Access reviews): every quarter, for Global Administrator and the other "
    "privileged roles, with a named reviewer. Remind reviewers who haven't decided before a round ends. The Access "
    "reviews report shows each round.",
    needs=("entra_p2",),
)
def admin_access_reviews(snap: TenantSnapshot, now: datetime):
    return _judge(snap, now, ar.ADMINS)


@rule(
    "guest_access_reviews",
    "Guest access is reviewed regularly",
    "Guest access isn't reviewed regularly",
    "Identity",
    "Set up an access review of guests in the Microsoft Entra admin center (ID Governance, Access reviews): guest "
    "users across all Microsoft 365 groups, every quarter, reviewed by the group owners, removing access when nobody "
    "answers. The Access reviews report shows each round.",
    needs=("entra_p2",),
)
def guest_access_reviews(snap: TenantSnapshot, now: datetime):
    if snap.objects("users", "user") is not None and (none := ar.no_guests(snap)):
        return ("pass", none, [])
    return _judge(snap, now, ar.GUESTS)
