"""Everyone, for the People tab."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime

from ... import outsiders
from ...findings import open_findings
from ...licences import is_stale, last_sign_in, never_signed_in
from ...snapshot import TenantSnapshot
from ...text import fold
from ...text import plural as _plural
from ..data_reports import Highlight
from ..identity_reports import Enforcement, Registration, _roles
from .base import INACTIVE_DAYS, _day
from .mfa import wrong_kind


@dataclass
class DirectoryRow:
    id: str
    name: str
    upn: str
    kind: str  # Guest, Member from outside or Member
    enabled: bool
    last_sign_in: str  # "3 Sep 2026", "Never" or "Not checked"
    last_sign_in_sort: str
    mfa: str
    mfa_tone: str | None
    roles: list[str]
    licences: int
    findings: int | None  # None for someone who can't open findings


def directory(
    conn, tenant, now: datetime | None = None, without: Collection[str] = (), findings: bool = True
) -> tuple[list[DirectoryRow], list[Highlight]] | None:
    """Every account with the few facts that tell you where to look. None before Users is collected.
    ``without`` and ``findings``: as in ``build``."""
    now = now or datetime.now(UTC)
    snap = TenantSnapshot(conn, tenant)
    users = snap.objects("users", "user")
    if users is None:
        return None
    reg, enf = Registration(snap), Enforcement(snap)
    roles = _roles(snap) or {}
    counts: dict[str, int] = {}
    labels: dict[str, str] = {}
    for u in users:
        for k in (u.get("userPrincipalName"), u.get("mail")):
            if isinstance(k, str) and k:
                labels.setdefault(k.lower(), u["_id"])
    ids = {u["_id"] for u in users}
    for r in open_findings(conn, snap.tenant["id"], without) if findings else ():
        uid = r["object_id"] if r["object_id"] in ids else labels.get((r["subject"] or "").lower())
        if uid:
            counts[uid] = counts.get(uid, 0) + 1

    rows = []
    no_mfa, inactive = set(), set()
    read = snap.read_at("users", now)
    for u in users:
        uid = u["_id"]
        guest = (u.get("userType") or "Member") == "Guest"
        enabled = bool(u.get("accountEnabled"))
        if not u.get("signInActivityAvailable"):
            seen, seen_sort = "Not checked", ""
        else:
            last = last_sign_in(u)
            seen, seen_sort = (_day(last), last.isoformat()) if last else (never_signed_in(u), "0")
            if enabled and is_stale(u, read, INACTIVE_DAYS):
                inactive.add(uid)
        label = u.get("userPrincipalName") or u.get("displayName") or uid
        registered = reg.registered(uid)
        sources, _ = enf.for_user(uid, label, "Guest" if guest else "Member") if enf.known else ([], [])
        required = bool(sources) if enf.known else None
        if guest:
            mfa, tone = (
                ("Required", "ok")
                if required
                else (("Not required", "warn") if required is False else ("Unknown", None))
            )
        elif registered and required and wrong_kind(reg, enf, uid, label, "Member"):
            mfa, tone = "Not the kind required", "warn"
        elif registered and required:
            mfa, tone = "Protected", "ok"
        elif required is False and registered is False:
            mfa, tone = "No MFA", "bad"
        elif required is False:
            mfa, tone = "Not required", "warn"
        elif required and registered is False:
            mfa, tone = "Not set up", "warn"
        else:
            mfa, tone = "Unknown", None
        if enabled and not guest and mfa == "No MFA":
            no_mfa.add(uid)
        r = roles.get(uid)
        rows.append(
            DirectoryRow(
                uid,
                u.get("displayName") or label,
                u.get("userPrincipalName") or "",
                outsiders.kind(u),
                enabled,
                seen,
                seen_sort,
                mfa if enabled else "–",
                tone if enabled else None,
                (r["active"] + [f"{n} (eligible)" for n in r["eligible"]]) if r else [],
                len(u.get("skuIds") or []),
                counts.get(uid, 0) if findings else None,
            )
        )
    rows.sort(key=lambda r: (-(r.findings or 0), not r.roles, fold(r.name)))
    members = sum(r.kind == outsiders.MEMBER for r in rows)
    blocked = frozenset(r.id for r in rows if not r.enabled)
    admins = frozenset(r.id for r in rows if r.roles)
    seen_at_all = any(u.get("signInActivityAvailable") for u in users)
    tiles = [
        Highlight("Accounts", len(rows), f"{_plural(members, 'member')}, {outsiders.counted(users)}"),
        Highlight("Sign-in blocked", len(blocked), "Can't sign in", ids=blocked),
        Highlight(
            "No MFA at all",
            len(no_mfa) if enf.known and not reg.note else "Not checked",
            "Not set up and not required",
            "bad" if no_mfa else None,
            ids=frozenset(no_mfa) if enf.known and not reg.note else None,
        ),
        Highlight("Admins", len(admins), "Hold an admin role", ids=admins),
        Highlight(
            f"Inactive {INACTIVE_DAYS}+ days",
            len(inactive) if seen_at_all else "Not checked",
            "Enabled, no recent sign-in",
            "warn" if inactive else None,
            ids=frozenset(inactive) if seen_at_all else None,
        ),
    ]
    return rows, tiles
