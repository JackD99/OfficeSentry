"""The page for one account, put together from the parts."""

from __future__ import annotations

import logging
from collections.abc import Collection
from datetime import UTC, datetime

from ... import devices
from ...checks import PROBLEM_NAMES
from ...findings import judged_at, not_rechecked, open_findings, with_note
from ...licences import last_sign_in
from ...snapshot import TenantSnapshot
from ..data_reports import Highlight, Opens
from ..identity_reports import P1
from .base import ATTENTION_CLOSED, PARTS, SEVERITY_RANK, Person, Profile, _day, _when, build_part
from .history import history
from .licences import _skus
from .stolen import look


def find_user(snap: TenantSnapshot, user_id: str) -> dict | None:
    return next((u for u in snap.objects("users", "user") or [] if u["_id"] == user_id), None)


def _findings(snap: TenantSnapshot, person: Person, without: Collection[str]) -> list[dict]:
    judged = judged_at(snap.conn, snap.tenant["id"], person.now)
    out = [
        dict(
            r,
            title=PROBLEM_NAMES.get(r["rule_key"], r["rule_key"]),
            detail=with_note(r["detail"], not_rechecked(r["last_seen"], judged)),
        )
        for r in open_findings(snap.conn, snap.tenant["id"], without)
        if r["object_id"] == person.id or person.named(r["subject"])
    ]
    out.sort(key=lambda f: (SEVERITY_RANK.get(f["severity"], 4), f["title"]))
    return out


def _account_facts(p: Person) -> list[tuple[str, object]]:
    u = p.user
    facts: list[tuple[str, object]] = [("Name", u.get("displayName") or ""), ("Sign-in name", p.upn)]
    if u.get("mail") and u["mail"].lower() != p.upn.lower():
        facts.append(("Email", u["mail"]))
    kind = p.kind
    if p.outside and u.get("externalUserState"):
        kind += {"PendingAcceptance": ", invitation not accepted", "Accepted": ", invitation accepted"}.get(
            u["externalUserState"], ""
        )
    facts.append(("Account type", kind))
    facts.append(("Sign-in", "Allowed" if p.enabled else "Blocked"))
    facts.append(("Source", "Synced from on-premises AD" if u.get("onPremisesSyncEnabled") else "Cloud-only"))
    if u.get("createdDateTime"):
        facts.append(("Created", _when(u["createdDateTime"], p.now)))
    if u.get("lastPasswordChangeDateTime"):
        facts.append(("Password last changed", _when(u["lastPasswordChangeDateTime"], p.now)))
    facts.append(
        (
            "Password expires",
            "Never (set to never expire)" if u.get("passwordNeverExpires") else "Follows the organisation's policy",
        )
    )
    return facts


def _account_attention(p: Person) -> None:
    u = p.user
    if not p.enabled:
        return
    stale = p.inactive
    last, read = last_sign_in(u), p.snap.read_at("users", p.now)
    if stale and last:
        p.flag(
            "medium" if u.get("licensed") else "low",
            f"No sign-in for {(read - last).days} days. If they've left, block sign-in and reclaim the licences.",
            "activity",
            "If they've left, block sign-in and reclaim the licences.",
        )
    elif stale:
        p.flag(
            "low",
            f"Has never signed in (created {_day(u.get('createdDateTime')) or 'a while ago'}).",
            "activity",
            "Block sign-in if nobody needs the account.",
        )
    if p.outside and u.get("externalUserState") == "PendingAcceptance":
        created = devices.parse_ts(u.get("createdDateTime"))
        if created and (read - created).days > 30:
            todo = "Remove the invitation if it's not needed."
            p.flag("low", f"Invited {_day(created)} and never accepted. {todo}", todo=todo)


def build(
    conn,
    tenant,
    user_id: str,
    now: datetime | None = None,
    leaver: bool = False,
    without: Collection[str] = (),
    findings: bool = True,
    opens: Opens | None = None,
) -> Profile | None:
    """The page for one account, or None when the latest Users snapshot doesn't have it. ``without`` is the
    checks whose findings the reader doesn't see (``findings.open_findings``), and ``findings`` is False for one
    who can't open findings here at all: the profile then has None. ``opens`` is which detail reports they can
    open: what one says about the person, and what the page repeats from a log or from shared files, is only here
    for somebody who can (``from_reports.py``, ``base.CLOSED``)."""
    now = now or datetime.now(UTC)
    snap = TenantSnapshot(conn, tenant)
    user = find_user(snap, user_id)
    if user is None:
        return None
    p = Person(snap, user, now, opens=opens)
    user = p.user
    p.leaver = leaver  # show the leaver checklist even though sign-in is allowed
    profile = Profile(dict(tenant), user_id, user, now, user.get("displayName") or p.label, p.upn)
    _account_attention(p)
    profile.parts = [x for x in (build_part(p, entry) for entry in PARTS) if x is not None]
    profile.failed, profile.happened, profile.read_at = p.failed, p.happened, snap.read_at("users", now)
    profile.account = _account_facts(p)
    try:
        profile.stolen = look(p, {x.key: x for x in profile.parts})
    except Exception:  # odd data: what the parts flag from the same rows is still under Needs attention
        logging.getLogger(__name__).exception("Whether an account may be stolen couldn't be worked out")
    profile.closed, profile.cut = p.closed if opens else [], bool(without)
    profile.attention = sorted(p.attention, key=lambda a: SEVERITY_RANK.get(a.severity, 4))
    profile.findings = _findings(snap, p, without) if findings else None
    try:
        profile.history, profile.history_since = history(snap, user_id, _skus(snap))
    except Exception as exc:
        logging.getLogger(__name__).exception("The history on the person page failed")
        profile.history_unavailable = f"The history couldn't be built: {type(exc).__name__}"

    parts = {x.key: x for x in profile.parts}
    profile.badges = [
        (p.kind, None),
        ("Sign-in allowed", "ok") if p.enabled else ("Sign-in blocked", "bad"),
        ("Synced from AD" if user.get("onPremisesSyncEnabled") else "Cloud-only", None),
    ]
    try:
        admin = p.admin
    except Exception:  # odd role data: MFA says it couldn't be checked, so this only leaves the badge out
        admin = False
    if admin:
        profile.badges.append(("Admin", "warn"))
    last = last_sign_in(user)
    sign_in_foot = (
        (f"Last sign-in {_when(last, now).split(' (')[-1].rstrip(')')}" if last else "Never signed in")
        if user.get("signInActivityAvailable")
        else f"Sign-in dates need {P1}"
    )
    stale = p.enabled and p.inactive
    worst = profile.attention[0].severity if profile.attention else None
    still_open = profile.outstanding
    profile.tiles = [
        Highlight(
            "Needs attention",
            len(profile.attention),
            f"Worst: {worst}"
            if worst
            else still_open or (ATTENTION_CLOSED if p.closed or profile.cut else "Nothing to do"),
            "bad"
            if worst in ("critical", "high")
            else "warn"
            if worst or still_open
            else None
            if p.closed or profile.cut
            else "ok",
            part="attention",
        ),
        Highlight(
            "Sign-in",
            "Allowed" if p.enabled else "Blocked",
            sign_in_foot,
            "warn" if stale else None,
            part=next((k for k in ("signins", "activity") if k in parts), ""),
        ),
    ]
    for key, label in (("mfa", "MFA"), ("roles", "Admin roles"), ("licences", "Licences"), ("devices", "Devices")):
        x = parts.get(key)
        if x is None:
            continue
        value = "Not checked" if x.unavailable else (x.summary or "None")
        foot = ""
        if key == "licences" and "," in value:
            value, foot = value.split(", ", 1)
        elif key == "devices" and "," in value:
            value, foot = value.split(", ", 1)
        elif key == "roles" and not x.unavailable and x.summary != "None":
            n = len(x.tables[0].rows) if x.tables else 0
            value, foot = str(n), x.summary
        elif key == "mfa" and p.password_only:  # said here too, or "Protected" would argue with Needs attention
            foot = "Not asked for at {} of {:,} sign-ins".format(*p.password_only)
        tone = "warn" if key == "mfa" and p.password_only and x.tone == "ok" else x.tone
        profile.tiles.append(Highlight(label, value, foot, tone, part=key))
    sources = (
        "users",
        "mfa_registration",
        "conditional_access",
        "admin_roles",
        "groups",
        "group_nesting",
        "mailboxes",
        "inbox_rules",
        "mailbox_usage",
        "devices",
        "sharepoint_usage",
        "shared_files",
        "app_consents",
        "legacy_signins",
        "sign_ins",
        "admin_activity",
    )
    from ...collectors import REGISTRY

    profile.sources = [(REGISTRY[c].title, snap.last_read(c)) for c in sources if c in REGISTRY]
    known = {title for title, _ in profile.sources}
    profile.sources += [(title, at) for title, at in p.sources.items() if title not in known]
    return profile
