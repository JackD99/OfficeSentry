"""What changed between two snapshots of a tenant (e.g. now vs 30 days ago, or between any two dates).

Each feed compares the data held at ``before`` with the latest data, or with the data held at ``until``
when that's given. Runs whose snapshot retention removed are read from the daily history
(``state_history``).

A change also says what it's about by Microsoft's id, and which of the things worth a sentence it is (``act``), so that
``reports/said_once.py`` can put the changes to one person together and say each client's in a sentence."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from . import adminactivity, expected_changes, outsiders, store
from .authmethods import mfa_set_up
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
    # What it's about: "user:<id>", "device:<id>", "policy:<id>", "app:<id>" or "group:<id>", and what to call it in a
    # sentence, "" when only its id is known.
    about: str = field(default="", repr=False, compare=False)
    name: str = field(default="", repr=False, compare=False)
    act: str = field(default="", repr=False, compare=False)  # one of the codes below, "" for none
    words: str = field(default="", repr=False, compare=False)  # what a sentence adds: the role, where mail goes
    owner: str = field(default="", repr=False, compare=False)  # the id of the account a device belongs to
    ids: tuple = field(default=(), repr=False, compare=False)  # every id an admin's change names
    # What another report says about it: (that report's key, the words), for whoever can open that one.
    also: tuple = field(default=(), repr=False, compare=False)
    at: str = field(default="", repr=False, compare=False)  # when, where Microsoft says so
    seen: Seen | None = field(default=None, repr=False, compare=False)  # else where to look for it


@dataclass
class Seen:
    """What to look for in the nightly reads to tell between which two of them a change came."""

    collector: str
    kind: str
    object_id: str
    test: Callable[[dict | None], bool]  # whether an object as it was read, None when it wasn't there, has the change
    first: bool = False  # it counts from the first read that has it, not from the last one that didn't


# What a change did, where that's worth a sentence of its own.
POLICY_OFF, POLICY_REPORT_ONLY, POLICY_DELETED, POLICY_ON = "policy_off", "policy_report", "policy_gone", "policy_on"
ADMIN_ADDED, ADMIN_REMOVED, APP_ADMIN = "admin", "not_admin", "app_admin"
FORWARDS_OUT, FORWARDS_IN = "forwards_out", "forwards"
APP_GRANTED = "app"
MFA_SET_UP, MFA_GONE = "mfa", "no_mfa"
ACCOUNT_ADDED, GUEST_ADDED, ACCOUNT_DELETED, ACCOUNT_BLOCKED = "account", "guest", "deleted", "blocked"
GROUP_ADDED, GROUP_OWNERLESS = "group", "ownerless"
DEVICE_ADDED, DEVICE_REMOVED, NOT_COMPLIANT, NOT_ENCRYPTED = "device", "device_gone", "not_compliant", "not_encrypted"


def _there(o: dict | None) -> bool:
    return o is not None


def _gone(o: dict | None) -> bool:
    return o is None


def _within(value, before: str, until: str | None) -> str:
    """A time Microsoft gives for a change, when it falls in the period: an account that was deleted and brought back
    was made long before it was there again."""
    at, start, end = parse_ts(value), parse_ts(before), parse_ts(until)
    return value if at and start and start <= at and (end is None or at <= end) else ""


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


def compared_runs(conn, tenant_id: int, collector: str, before: str, until: str | None = None):
    """The two runs of a data source that are compared, or None when there aren't two."""
    from .state_history import whole

    latest = whole(conn, _end_run(conn, tenant_id, collector, until))
    base = whole(conn, _baseline_run(conn, tenant_id, collector, before))
    return None if latest is None or base is None or latest["id"] == base["id"] else (base, latest)


def _pair(conn, tenant_id: int, collector: str, kind: str, before: str, until: str | None = None):
    from .state_history import objects_of

    runs = compared_runs(conn, tenant_id, collector, before, until)
    if runs is None:
        return None
    base, latest = runs
    old = objects_of(conn, base["id"], kind)
    new = objects_of(conn, latest["id"], kind)
    return {o["_id"]: o for o in old}, {o["_id"]: o for o in new}


def _who(o: dict) -> str:
    return o.get("userPrincipalName") or o.get("displayName") or o.get("_id", "?")


def _name(o: dict) -> str:
    """What a sentence calls an account: its name, or the whole address of somebody from outside. Never an id."""
    given = outsiders.address(o) if outsiders.from_outside(o) else o.get("displayName") or o.get("userPrincipalName")
    return str(given or "")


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

    def held(rows) -> set:  # every privileged role somebody has or can switch on
        return {o.get("principalId") for o in rows.values() if o.get("privileged")}

    old, new = keyed(pair[0]), keyed(pair[1])
    before_, after = held(pair[0]), held(pair[1])

    def act(o, had: set, became: str) -> str:
        """Only for somebody who had no such role at all on the other day: one more or one less isn't becoming an
        admin or stopping being one, and nor is switching on a role that was theirs to switch on."""
        if o["principalId"] in had:
            return ""
        if o.get("principalType") == "user":
            return became
        return APP_ADMIN if became == ADMIN_ADDED and o.get("principalType") == "servicePrincipal" else ""

    def about(o) -> dict:
        kind = {"servicePrincipal": "app", "group": "group"}.get(o.get("principalType"), "user")
        return {"about": f"{kind}:{o['principalId']}", "name": _name(o), "words": str(o["roleName"])}

    out = [
        Change(
            "Admins",
            "added",
            _who(o),
            f"Now holds {o['roleName']}",
            act=act(o, before_, ADMIN_ADDED),
            seen=Seen("admin_roles", "role_assignment", o["_id"], _there, first=True),
            **about(o),
        )
        for k, o in new.items()
        if k not in old
    ]
    unread = _unread_role_groups(pair[1])
    for k, o in old.items():
        if k in new:
            continue
        # A member missing because the group's members weren't read is not a removal.
        if o.get("viaGroupId") and o["viaGroupId"] in unread:
            continue
        out.append(
            Change(
                "Admins",
                "removed",
                _who(o),
                f"No longer holds {o['roleName']}",
                act="" if unread else act(o, after, ADMIN_REMOVED),
                seen=Seen("admin_roles", "role_assignment", o["_id"], _gone),
                **about(o),
            )
        )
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
    shared, out = _shared_mailboxes(conn, tenant_id, until), []

    def change(uid, u, kind: str, detail: str, act: str = "", at: str = "", **seen) -> Change:
        return Change(
            "Accounts",
            kind,
            _who(u),
            detail,
            about=f"user:{uid}",
            name=_name(u),
            act=act,
            also=("mailboxes", "a shared mailbox") if uid in shared else (),
            at=at,
            seen=Seen("users", "user", uid, **seen),
        )

    for uid, u in new.items():
        if uid not in old:
            act = GUEST_ADDED if outsiders.from_outside(u) else ACCOUNT_ADDED
            made = _within(u.get("createdDateTime"), before, until)
            detail = f"New {_KINDS[outsiders.kind(u)]}"
            out.append(change(uid, u, "added", detail, act, made, test=_there, first=True))
        elif old[uid].get("accountEnabled") and not u.get("accountEnabled"):
            blocked = lambda o: o is not None and not o.get("accountEnabled")  # noqa: E731
            out.append(change(uid, u, "changed", "Disabled", ACCOUNT_BLOCKED, test=blocked))
        elif not old[uid].get("accountEnabled") and u.get("accountEnabled"):
            allowed = lambda o: o is not None and bool(o.get("accountEnabled"))  # noqa: E731
            out.append(change(uid, u, "changed", "Re-enabled", test=allowed))
    out += [
        change(uid, u, "removed", "Deleted", ACCOUNT_DELETED, test=_gone) for uid, u in old.items() if uid not in new
    ]
    return out


def _shared_mailboxes(conn, tenant_id: int, until: str | None) -> set[str]:
    """The ids of the accounts that come with a shared mailbox."""
    from .state_history import objects_of, whole

    run = whole(conn, _end_run(conn, tenant_id, "mailboxes", until))
    return {
        str(m.get("ExternalDirectoryObjectId") or "")
        for m in (objects_of(conn, run["id"], "mailbox") if run else [])
        if m.get("RecipientTypeDetails") == "SharedMailbox"
    }


def mfa_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    """People who set up MFA, or can't use it any more: those in both reads who aren't guests and can sign in, as MFA
    coverage counts them. Somebody whose sign-in methods weren't read on one of the days hasn't changed."""
    people = _pair(conn, tenant_id, "users", "user", before, until)
    methods = _pair(conn, tenant_id, "mfa_registration", "mfa_registration", before, until)
    if people is None or methods is None:
        return []
    out = []
    for uid, u in people[1].items():
        there = people[0].get(uid)
        if there is None or not all(x.get("accountEnabled") and not outsiders.is_guest(x) for x in (there, u)):
            continue
        was, now = (mfa_set_up(side.get(uid)) for side in methods)
        if was is None or now is None or was == now:
            continue
        out.append(
            Change(
                "MFA",
                "changed",
                _who(u),
                "Set up MFA" if now else "No longer has MFA set up",
                about=f"user:{uid}",
                name=_name(u),
                act=MFA_SET_UP if now else MFA_GONE,
                seen=Seen("mfa_registration", "mfa_registration", uid, lambda o, now=now: mfa_set_up(o) is now),
            )
        )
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
            u, ids = new.get(uid) or old[uid], held(new.get(uid))
            out.append(
                Change(
                    "Licences",
                    kind,
                    _who(u),
                    "; ".join(parts),
                    about=f"user:{uid}",
                    name=_name(u),
                    seen=Seen("users", "user", uid, lambda o, ids=ids: held(o) == ids),
                )
            )
    return out


STATE_NAMES = {"enabled": "on", "disabled": "off", "enabledForReportingButNotEnforced": "report-only"}


def ca_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    pair = _pair(conn, tenant_id, "conditional_access", "ca_policy", before, until)
    if pair is None:
        return []
    old, new = pair
    out = []

    def change(pid, p, kind: str, detail: str, act: str = "", at: str = "", **seen) -> Change:
        name = p.get("displayName") or pid
        return Change(
            "Conditional Access",
            kind,
            name,
            detail,
            about=f"policy:{pid}",
            name=str(p.get("displayName") or ""),
            act=act,
            at=at,
            seen=Seen("conditional_access", "ca_policy", pid, **seen),
        )

    for pid, p in new.items():
        now = p.get("state")
        same = lambda o, now=now: o is not None and o.get("state") == now  # noqa: E731
        if pid not in old:
            made = _within(p.get("createdDateTime"), before, until)
            act = POLICY_ON if now == "enabled" else ""
            detail = f"New policy ({STATE_NAMES.get(now, now)})"
            out.append(change(pid, p, "added", detail, act, made, test=_there, first=True))
        elif (was := old[pid].get("state")) != now:
            act = POLICY_ON if now == "enabled" else ""
            if was == "enabled":
                act = POLICY_OFF if now == "disabled" else POLICY_REPORT_ONLY
            detail = f"Switched {STATE_NAMES.get(was, '?')} → {STATE_NAMES.get(now, '?')}"
            out.append(change(pid, p, "changed", detail, act, test=same))
        elif old[pid].get("modifiedDateTime") != p.get("modifiedDateTime"):
            edited = p.get("modifiedDateTime")
            test = lambda o, edited=edited: o is not None and o.get("modifiedDateTime") == edited  # noqa: E731
            out.append(change(pid, p, "changed", "Policy edited", "", _within(edited, before, until), test=test))
    for pid, p in old.items():
        if pid not in new:
            act = POLICY_DELETED if p.get("state") == "enabled" else ""
            out.append(change(pid, p, "removed", "Policy deleted", act, test=_gone))
    return out


def forwarding_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    from .mailflow import is_external, mailbox_forwarding
    from .state_history import objects_of

    pair = _pair(conn, tenant_id, "mailboxes", "mailbox", before, until)
    if pair is None:
        return []
    run = compared_runs(conn, tenant_id, "mailboxes", before, until)[1]
    ours = {d["DomainName"] for d in objects_of(conn, run["id"], "accepted_domain") if d.get("DomainName")}

    def change(mid, m, kind: str, detail: str, address: str, act: str = "") -> Change:
        owner = m.get("ExternalDirectoryObjectId")
        return Change(
            "Mail",
            kind,
            m.get("PrimarySmtpAddress") or mid,
            detail,
            about=f"user:{owner}" if owner else f"mailbox:{mid}",
            name=str(m.get("DisplayName") or m.get("PrimarySmtpAddress") or ""),
            act=act,
            words=address if act else "",
            seen=Seen("mailboxes", "mailbox", mid, lambda o: mailbox_forwarding(o or {}) == mailbox_forwarding(m)),
        )

    old, new = pair
    out = []
    for mid, m in new.items():
        target, was = mailbox_forwarding(m), mailbox_forwarding(old.get(mid) or {})
        if target and target != was:
            # Without the client's own domains, nobody can say whether an address is outside.
            act = FORWARDS_OUT if ours and is_external(target, ours) else FORWARDS_IN
            out.append(change(mid, m, "added", f"Now forwards to {target}", target, act))
        elif was and not target:
            out.append(change(mid, m, "removed", f"Stopped forwarding to {was}", was))
    return out


def app_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    from .snapshot import own_app_ids
    from .state_history import objects_of

    pair = _pair(conn, tenant_id, "app_consents", "app_permission", before, until)
    if pair is None:
        return []
    latest = _end_run(conn, tenant_id, "app_consents", until)
    apps = {o["_id"]: o for o in objects_of(conn, latest["id"], "service_principal")}
    ours = own_app_ids(conn)

    def keyed(rows):
        return {
            (o.get("clientId"), o.get("permission")) for o in rows.values() if o.get("clientId") and o.get("permission")
        }

    row_of = {(o.get("clientId"), o.get("permission")): o["_id"] for o in pair[1].values()}
    added: dict[str, list[str]] = {}
    for client, perm in sorted(keyed(pair[1]) - keyed(pair[0])):
        added.setdefault(client, []).append(perm)
    out = []
    for c, p in added.items():
        app = apps.get(c) or {}
        out.append(
            Change(
                "Apps",
                "added",
                app.get("displayName") or c,
                f"Granted {', '.join(p)}",
                about=f"app:{c}",
                name=str(app.get("displayName") or ""),
                # Office Sentry's own app being approved again is never the news.
                act="" if str(app.get("appId") or "").lower() in ours else APP_GRANTED,
                seen=Seen("app_consents", "app_permission", row_of[c, p[-1]], _there, first=True),
            )
        )
    return out


COMPLIANCE_WORDS = {"compliant": "compliant", "noncompliant": "not compliant", "inGracePeriod": "in grace period"}


def _device_pair(conn, tenant_id: int, kind: str, before: str, until: str | None = None):
    pair = _pair(conn, tenant_id, "devices", kind, before, until)
    return None if pair is None else tuple({k: clean_device(d) for k, d in side.items()} for side in pair)


def device_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    """Intune enrolments, retirements and compliance or encryption lost; Entra records without Intune."""
    pair = _device_pair(conn, tenant_id, "managed_device", before, until)
    if pair is not None and (pair[0] or pair[1]):
        old, new = pair

        def change(did, d, kind: str, detail: str, act: str = "", at: str = "", **seen) -> Change:
            name = d.get("deviceName") or did
            user = f" ({d['userPrincipalName']})" if d.get("userPrincipalName") and kind != "removed" else ""
            return Change(
                "Devices",
                kind,
                name + user,
                detail,
                about=f"device:{did}",
                name=str(d.get("deviceName") or ""),
                act=act,
                owner=str(d.get("userId") or ""),
                at=at,
                seen=Seen("devices", "managed_device", did, **seen),
            )

        out = []
        for did, d in new.items():
            if did not in old:
                enrolled = f"Enrolled {d.get('operatingSystem') or ''}".strip()
                at = _within(d.get("enrolledDateTime"), before, until)
                out.append(change(did, d, "added", enrolled, DEVICE_ADDED, at, test=_there, first=True))
                continue
            was, now = old[did].get("complianceState"), d.get("complianceState")
            state = lambda o, now=now: o is not None and clean_device(o).get("complianceState") == now  # noqa: E731
            if was == "compliant" and now != "compliant" and now in COMPLIANCE_WORDS:
                act = NOT_COMPLIANT if now == "noncompliant" else ""
                out.append(change(did, d, "changed", f"Now {COMPLIANCE_WORDS[now]}", act, test=state))
            elif was != "compliant" and now == "compliant" and was in COMPLIANCE_WORDS:
                out.append(change(did, d, "changed", "Compliant again", test=state))
            if old[did].get("isEncrypted") and d.get("isEncrypted") is False:
                bare = lambda o: o is not None and o.get("isEncrypted") is False  # noqa: E731
                out.append(change(did, d, "changed", "Disk no longer encrypted", NOT_ENCRYPTED, test=bare))
        out += [
            change(did, d, "removed", "Removed from Intune", DEVICE_REMOVED, test=_gone)
            for did, d in old.items()
            if did not in new
        ]
        return out
    pair = _device_pair(conn, tenant_id, "entra_device", before, until)
    if pair is None:
        return []
    old, new = pair

    def record(did, d, kind: str, detail: str, act: str, **seen) -> Change:
        return Change(
            "Devices",
            kind,
            d.get("displayName") or did,
            detail,
            about=f"device:{did}",
            name=str(d.get("displayName") or ""),
            act=act,
            seen=Seen("devices", "entra_device", did, **seen),
        )

    out = [
        record(
            did,
            d,
            "added",
            f"New {d.get('operatingSystem') or 'device'} registered",
            DEVICE_ADDED,
            test=_there,
            first=True,
        )
        for did, d in new.items()
        if did not in old
    ]
    return out + [
        record(did, d, "removed", "Removed from Entra ID", DEVICE_REMOVED, test=_gone)
        for did, d in old.items()
        if did not in new
    ]


def group_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    """Teams and Microsoft 365 groups created or deleted, and those left without an enabled owner."""
    pair = _pair(conn, tenant_id, "groups", "group", before, until)
    if pair is None:
        return []
    old, new = ({gid: g for gid, g in rows.items() if g.get("kind") == "microsoft365"} for rows in pair)

    def change(gid, g, kind: str, detail: str, act: str = "", at: str = "", **seen) -> Change:
        return Change(
            "Teams and groups",
            kind,
            g.get("displayName") or gid,
            detail,
            about=f"group:{gid}",
            name=str(g.get("displayName") or ""),
            act=act,
            words="team" if g.get("isTeam") else "group",
            at=at,
            seen=Seen("groups", "group", gid, **seen),
        )

    out = []
    for gid, g in new.items():
        label = "team" if g.get("isTeam") else "Microsoft 365 group"
        if gid not in old:
            visibility = {"Public": "public ", "Private": "private "}.get(g.get("visibility"), "")
            made = _within(g.get("createdDateTime"), before, until)
            out.append(change(gid, g, "added", f"New {visibility}{label}", GROUP_ADDED, made, test=_there, first=True))
        elif old[gid].get("enabledOwnerCount") and g.get("examined") and not g.get("enabledOwnerCount"):
            detail = "Last owner removed" if not g.get("ownerCount") else "Last enabled owner disabled"
            nobody = lambda o: o is not None and not o.get("enabledOwnerCount")  # noqa: E731
            out.append(change(gid, g, "changed", detail, GROUP_OWNERLESS, test=nobody))
    out += [
        change(gid, g, "removed", "Team deleted" if g.get("isTeam") else "Group deleted", test=_gone)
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
        ids = tuple(i for i in a.lead.get("target_ids") or () if isinstance(i, str))
        out.append(Change("Admin activity", "changed", a.targets or "the tenant", detail, ids=ids, at=a.time or ""))
    return out


def all_changes(conn, tenant_id: int, before: str, until: str | None = None) -> list[Change]:
    out: list[Change] = []
    for feed in (
        admin_changes,
        ca_changes,
        user_changes,
        mfa_changes,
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
