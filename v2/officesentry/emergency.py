"""Emergency accounts: the Global Administrators a client keeps out of its MFA rules on purpose, for when nobody else
can get in.

Office Sentry can only guess which they are (``candidates``), and an attacker can name an account "breakglass" too. So
an engineer confirms each one, once (``confirm``), and only then do the client's reports stop asking about it
(``settled``). A confirmation counts only while the account still looks like one: given a mailbox and a licence, or
no longer left out of a rule, it's asked about again.

Confirming changes nothing at Microsoft, closes no finding and accepts no risk. Staff alone see which account was
confirmed. The reports a client gets still list its administrators without MFA, this one among them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from . import coverage
from .authmethods import mfa_set_up
from .db import utcnow
from .licences import last_sign_in
from .snapshot import TenantSnapshot


@dataclass(frozen=True)
class Candidate:
    """An admin no MFA rule covers who looks like an emergency account, for an engineer to confirm."""

    object_id: str
    name: str
    why: str
    created: str | None
    last_sign_in: datetime | None
    second_step: bool | None  # None when it isn't known
    confirmed_by: str = ""
    confirmed_at: str = ""


def confirmed(conn, tenant_id: int) -> dict[str, tuple[str, str]]:
    """Who confirmed each of a client's emergency accounts and when, by Microsoft's id for the account."""
    rows = conn.execute(
        "SELECT object_id, confirmed_by, confirmed_at FROM emergency_accounts WHERE tenant_id = ?", (tenant_id,)
    )
    return {r["object_id"]: (r["confirmed_by"], r["confirmed_at"]) for r in rows}


def confirm(conn, tenant_id: int, object_id: str, user: str) -> bool:
    """Keep that an account is a client's emergency account. False when that was already so."""
    return (
        conn.execute(
            "INSERT INTO emergency_accounts (tenant_id, object_id, confirmed_by, confirmed_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (tenant_id, object_id) DO NOTHING",
            (tenant_id, object_id, user, utcnow()),
        ).rowcount
        > 0
    )


def undo(conn, tenant_id: int, object_id: str) -> bool:
    return (
        conn.execute(
            "DELETE FROM emergency_accounts WHERE tenant_id = ? AND object_id = ?", (tenant_id, object_id)
        ).rowcount
        > 0
    )


def look_alikes(snap: TenantSnapshot, uncovered) -> dict[str, str]:
    """Which of these findings (admins no MFA rule covers) look like an emergency account, and why, by id. One that no
    rule names or leaves out isn't: nobody chose that."""
    labels = {f.object_id: f.subject for f in uncovered if f.object_id}
    looks = coverage.break_glass(snap, labels)
    if not looks:
        return {}
    known = coverage.directory(snap)
    policies = snap.objects("conditional_access", "ca_policy") or []
    users = {u["_id"]: u for u in snap.objects("users", "user") or [] if u.get("_id")}
    out = {}
    for uid in looks:
        user = users.get(uid) or {}
        if not coverage.coverage_for(uid, labels[uid], user.get("userType") or "Member", policies, known).excluded_from:
            continue
        named = coverage.BREAK_GLASS_NAME.search(f"{labels[uid]} {user.get('displayName') or ''}")
        out[uid] = "Named like one, and has no mailbox" if named else "Has no mailbox and no licence"
    return out


def second_step(snap: TenantSnapshot, object_id: str) -> bool | None:
    """Whether an account has set up a second sign-in step, or None when that isn't known."""
    rows = snap.objects("mfa_registration", "mfa_registration") or []
    return mfa_set_up(next((r for r in rows if r["_id"] == object_id), None))


def candidates(conn, snap: TenantSnapshot, uncovered) -> list[Candidate]:
    """What an engineer is shown to confirm, or to take back, each with what tells a real one from a planted one."""
    said = confirmed(conn, snap.tenant["id"])
    users = {u["_id"]: u for u in snap.objects("users", "user") or [] if u.get("_id")}
    names = {f.object_id: f.subject for f in uncovered}
    return [
        Candidate(
            uid,
            names[uid],
            why,
            users.get(uid, {}).get("createdDateTime"),
            last_sign_in(users.get(uid, {})),
            second_step(snap, uid),
            *said.get(uid, ("", "")),
        )
        for uid, why in sorted(look_alikes(snap, uncovered).items(), key=lambda kv: names[kv[0]].lower())
    ]


def settled(conn, snap: TenantSnapshot, uncovered) -> dict[str, bool | None]:
    """The confirmed emergency accounts among these findings, and whether each has a second step (None: not known).
    One that's known to have none isn't settled: a password alone opens the whole tenant."""
    said = confirmed(conn, snap.tenant["id"])
    if not said:
        return {}
    steps = {uid: second_step(snap, uid) for uid in look_alikes(snap, uncovered) if uid in said}
    return {uid: step for uid, step in steps.items() if step is not False}
