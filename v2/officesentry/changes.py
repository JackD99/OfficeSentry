"""What changed between two snapshots of a tenant (e.g. now vs 30 days ago, or between any two dates).

Each feed compares the data held at ``before`` with the latest data, or with the data held at ``until``
when that's given. Runs whose snapshot retention removed are read from the daily history
(``state_history``)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from . import adminactivity, expected_changes, outsiders, store
from .devices import clean as clean_device
from .devices import parse_ts
from .formatting import day
from .licences import is_free, sku_name


@dataclass
class Change:
    area: str
    kind: str  # added | removed | changed
    subject: str
    detail: str


def _baseline_run(conn, tenant_id: int, collector: str, before: str):
    from .state_history import READABLE

    return conn.execute(
        "SELECT * FROM runs WHERE tenant_id = ? AND collector = ? AND status IN ('succeeded', 'partial')"
        # Skip runs that can't be read: retention removed their objects and the daily history doesn't have them.
        f" AND finished_at <= ? AND {READABLE} ORDER BY finished_at DESC, id DESC LIMIT 1",
        (tenant_id, collector, before),
    ).fetchone()


def _end_run(conn, tenant_id: int, collector: str, until: str | None):
    """The run compared against the baseline: the latest, or the last one by ``until``."""
    return (
        store.latest_run(conn, tenant_id, collector)
        if until is None
        else _baseline_run(conn, tenant_id, collector, until)
    )


def _pair(conn, tenant_id: int, collector: str, kind: str, before: str, until: str | None = None):
    from .state_history import objects_of, whole

    latest = whole(conn, _end_run(conn, tenant_id, collector, until))
    base = whole(conn, _baseline_run(conn, tenant_id, collector, before))
    if latest is None or base is None or latest["id"] == base["id"]:
        return None
    old = objects_of(conn, base["id"], kind)
    new = objects_of(conn, latest["id"], kind)
    return {o["_id"]: o for o in old}, {o["_id"]: o for o in new}


def _who(o: dict) -> str:
    return o.get("userPrincipalName") or o.get("displayName") or o.get("_id", "?")


def admin_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    pair = _pair(conn, tenant_id, "admin_roles", "role_assignment", before, until)
    if pair is None:
        return []

    def keyed(rows):
        return {
            (o.get("principalId"), o.get("roleName")): o
            for o in rows.values()
            if o.get("privileged") and o.get("assignment") == "active" and o.get("principalId") and o.get("roleName")
        }

    old, new = keyed(pair[0]), keyed(pair[1])
    out = [Change("Admins", "added", _who(o), f"Now holds {o['roleName']}") for k, o in new.items() if k not in old]
    unread = _unread_role_groups(pair[1])
    for k, o in old.items():
        if k in new:
            continue
        # A member missing because the group's members weren't read is not a removal.
        if o.get("viaGroupId") and o["viaGroupId"] in unread:
            continue
        out.append(Change("Admins", "removed", _who(o), f"No longer holds {o['roleName']}"))
    return out


def _unread_role_groups(rows: dict) -> set[str]:
    """Group IDs whose members weren't in this snapshot."""
    held = {o.get("viaGroupId") for o in rows.values() if o.get("viaGroupId")}
    unread = set()
    for o in rows.values():
        if o.get("principalType") != "group" or not o.get("privileged") or not o.get("principalId"):
            continue
        read = o.get("membersRead")
        if read is False or (read is None and o["principalId"] not in held):
            unread.add(o["principalId"])
    return unread


_KINDS = {
    outsiders.GUEST: "guest account",
    outsiders.OUTSIDE_MEMBER: "account for a member from outside",
    outsiders.MEMBER: "member account",
}


def user_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    pair = _pair(conn, tenant_id, "users", "user", before, until)
    if pair is None:
        return []
    old, new = pair
    out = []
    for uid, u in new.items():
        if uid not in old:
            out.append(Change("Accounts", "added", _who(u), f"New {_KINDS[outsiders.kind(u)]}"))
        elif old[uid].get("accountEnabled") and not u.get("accountEnabled"):
            out.append(Change("Accounts", "changed", _who(u), "Disabled"))
        elif not old[uid].get("accountEnabled") and u.get("accountEnabled"):
            out.append(Change("Accounts", "changed", _who(u), "Re-enabled"))
    out += [Change("Accounts", "removed", _who(u), "Deleted") for uid, u in old.items() if uid not in new]
    return out


def licence_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    """Paid licences each account was given or lost (the Licence changes report has every one, with dates)."""
    from .state_history import objects_of

    pair = _pair(conn, tenant_id, "users", "user", before, until)
    if pair is None:
        return []
    run = _end_run(conn, tenant_id, "tenant_profile", until)
    skus = {
        s["skuId"]: s
        for s in (objects_of(conn, run["id"], "subscribed_sku") if run else [])
        if isinstance(s.get("skuId"), str)
    }

    def held(u: dict | None) -> set[str]:
        ids = (u or {}).get("skuIds")
        if not isinstance(ids, list):
            return set()
        return {s for s in ids if isinstance(s, str) and not (s in skus and is_free(skus[s]))}

    def names(ids: set[str]) -> str:
        return ", ".join(
            sorted(
                sku_name(skus[s].get("skuPartNumber")) if s in skus else "a licence the tenant no longer has"
                for s in ids
            )
        )

    old, new = pair
    out = []
    for uid in sorted(old.keys() | new.keys()):
        gained, lost = held(new.get(uid)) - held(old.get(uid)), held(old.get(uid)) - held(new.get(uid))
        parts = [f"Given {names(gained)}"] if gained else []
        if lost:
            parts.append(f"{'lost' if gained else 'Lost'} {names(lost)}")
        if parts:
            kind = "changed" if gained and lost else ("added" if gained else "removed")
            out.append(Change("Licences", kind, _who(new.get(uid) or old[uid]), "; ".join(parts)))
    return out


STATE_NAMES = {"enabled": "on", "disabled": "off", "enabledForReportingButNotEnforced": "report-only"}


def ca_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    pair = _pair(conn, tenant_id, "conditional_access", "ca_policy", before, until)
    if pair is None:
        return []
    old, new = pair
    out = []
    for pid, p in new.items():
        name = p.get("displayName") or pid
        if pid not in old:
            state = STATE_NAMES.get(p.get("state"), p.get("state"))
            out.append(Change("Conditional Access", "added", name, f"New policy ({state})"))
        elif old[pid].get("state") != p.get("state"):
            out.append(
                Change(
                    "Conditional Access",
                    "changed",
                    name,
                    f"Switched {STATE_NAMES.get(old[pid].get('state'), '?')} → {STATE_NAMES.get(p.get('state'), '?')}",
                )
            )
        elif old[pid].get("modifiedDateTime") != p.get("modifiedDateTime"):
            out.append(Change("Conditional Access", "changed", name, "Policy edited"))
    out += [
        Change("Conditional Access", "removed", p.get("displayName") or pid, "Policy deleted")
        for pid, p in old.items()
        if pid not in new
    ]
    return out


def forwarding_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    from .mailflow import mailbox_forwarding

    pair = _pair(conn, tenant_id, "mailboxes", "mailbox", before, until)
    if pair is None:
        return []
    old, new = pair
    out = []
    for mid, m in new.items():
        target, was = mailbox_forwarding(m), mailbox_forwarding(old.get(mid) or {})
        name = m.get("PrimarySmtpAddress") or mid
        if target and target != was:
            out.append(Change("Mail", "added", name, f"Now forwards to {target}"))
        elif was and not target:
            out.append(Change("Mail", "removed", name, f"Stopped forwarding to {was}"))
    return out


def app_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    from .state_history import objects_of

    pair = _pair(conn, tenant_id, "app_consents", "app_permission", before, until)
    if pair is None:
        return []
    latest = _end_run(conn, tenant_id, "app_consents", until)
    names = {o["_id"]: o.get("displayName") for o in objects_of(conn, latest["id"], "service_principal")}

    def keyed(rows):
        return {
            (o.get("clientId"), o.get("permission")) for o in rows.values() if o.get("clientId") and o.get("permission")
        }

    added: dict[str, list[str]] = {}
    for client, perm in sorted(keyed(pair[1]) - keyed(pair[0])):
        added.setdefault(client, []).append(perm)
    return [Change("Apps", "added", names.get(c) or c, f"Granted {', '.join(p)}") for c, p in added.items()]


COMPLIANCE_WORDS = {"compliant": "compliant", "noncompliant": "not compliant", "inGracePeriod": "in grace period"}


def _device_pair(conn, tenant_id: int, kind: str, before: str, until: str | None = None):
    pair = _pair(conn, tenant_id, "devices", kind, before, until)
    return None if pair is None else tuple({k: clean_device(d) for k, d in side.items()} for side in pair)


def device_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    """Intune enrolments, retirements and compliance or encryption lost; Entra records without Intune."""
    pair = _device_pair(conn, tenant_id, "managed_device", before, until)
    if pair is not None and (pair[0] or pair[1]):
        old, new = pair
        out = []
        for did, d in new.items():
            name = d.get("deviceName") or did
            user = f" ({d['userPrincipalName']})" if d.get("userPrincipalName") else ""
            if did not in old:
                enrolled = f"Enrolled {d.get('operatingSystem') or ''}".strip()
                out.append(Change("Devices", "added", name + user, enrolled))
                continue
            was, now = old[did].get("complianceState"), d.get("complianceState")
            if was == "compliant" and now != "compliant" and now in COMPLIANCE_WORDS:
                out.append(Change("Devices", "changed", name + user, f"Now {COMPLIANCE_WORDS[now]}"))
            elif was != "compliant" and now == "compliant" and was in COMPLIANCE_WORDS:
                out.append(Change("Devices", "changed", name + user, "Compliant again"))
            if old[did].get("isEncrypted") and d.get("isEncrypted") is False:
                out.append(Change("Devices", "changed", name + user, "Disk no longer encrypted"))
        out += [
            Change("Devices", "removed", d.get("deviceName") or did, "Removed from Intune")
            for did, d in old.items()
            if did not in new
        ]
        return out
    pair = _device_pair(conn, tenant_id, "entra_device", before, until)
    if pair is None:
        return []
    old, new = pair
    out = [
        Change(
            "Devices", "added", d.get("displayName") or did, f"New {d.get('operatingSystem') or 'device'} registered"
        )
        for did, d in new.items()
        if did not in old
    ]
    return out + [
        Change("Devices", "removed", d.get("displayName") or did, "Removed from Entra ID")
        for did, d in old.items()
        if did not in new
    ]


def group_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    """Teams and Microsoft 365 groups created or deleted, and those left without an enabled owner."""
    pair = _pair(conn, tenant_id, "groups", "group", before, until)
    if pair is None:
        return []
    old, new = ({gid: g for gid, g in rows.items() if g.get("kind") == "microsoft365"} for rows in pair)
    out = []
    for gid, g in new.items():
        name, label = g.get("displayName") or gid, "team" if g.get("isTeam") else "Microsoft 365 group"
        if gid not in old:
            visibility = {"Public": "public ", "Private": "private "}.get(g.get("visibility"), "")
            out.append(Change("Teams and groups", "added", name, f"New {visibility}{label}"))
        elif old[gid].get("enabledOwnerCount") and g.get("examined") and not g.get("enabledOwnerCount"):
            out.append(
                Change(
                    "Teams and groups",
                    "changed",
                    name,
                    "Last owner removed" if not g.get("ownerCount") else "Last enabled owner disabled",
                )
            )
    out += [
        Change(
            "Teams and groups",
            "removed",
            g.get("displayName") or gid,
            "Team deleted" if g.get("isTeam") else "Group deleted",
        )
        for gid, g in old.items()
        if gid not in new
    ]
    return out


def audit_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    """Admin changes worth a second look since ``before`` (until ``until``), each with its own date, from the
    activity history (snapshot comparisons only see what differs between two collections)."""
    since = parse_ts(before)
    if since is None:
        return []
    history = adminactivity.from_history(
        conn, tenant_id, since, parse_ts(until) if until else datetime.now(UTC), adminactivity.REVIEWED
    )
    if history is None:
        return []
    out, words = [], expected_changes.words(conn, tenant_id, until)
    ours = expected_changes.confirmer(conn)
    for a in reversed(adminactivity.actions(history[0])):
        if not a.review:
            continue
        on = day(a.time)  # "6 Oct 2026", as dates read everywhere else
        detail = f"{a.activity} by {a.actor or 'someone'}" + (f" on {on}" if on else "")
        detail += f": {a.detail}" if a.detail else ""
        if word := words.on(a):
            detail += f". Confirmed as expected by {ours}, {day(word.at)}"
        out.append(Change("Admin activity", "changed", a.targets or "the tenant", detail))
    return out


def all_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    out: list[Change] = []
    for feed in (
        admin_changes,
        ca_changes,
        user_changes,
        licence_changes,
        forwarding_changes,
        app_changes,
        device_changes,
        group_changes,
        audit_changes,
    ):
        try:
            out += feed(conn, tenant_id, before, until)
        except Exception:  # one unreadable feed mustn't take the monthly review down
            logging.getLogger(__name__).exception("Change feed %s failed", feed.__name__)
    return out
