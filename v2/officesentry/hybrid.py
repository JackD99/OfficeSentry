"""Hybrid identity helpers shared by the directory sync checks and the Hybrid identity report.

Entra Connect syncs every 30 minutes, and with password hash sync on it also
sends password changes and a heartbeat every few minutes. So a last sync more
than a few hours old means the sync server has stopped, and a last password
sync far behind the last directory sync means password hash sync has stopped.

Both are judged by how old the last sync was when it was read (``read_at``), not by the time now: data is
collected nightly, so by the afternoon the last sync Office Sentry knows of is always hours old.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .devices import parse_ts
from .snapshot import TenantSnapshot

SYNC_LATE_HOURS = 3  # several missed 30-minute cycles
SYNC_STOPPED_HOURS = 24  # a day without sync: accounts disabled in AD stay active in the cloud
PASSWORD_SYNC_GAP_HOURS = 24  # password sync this far behind directory sync has stopped
READ_LATELY = timedelta(hours=48)  # after two missed nights, a sync that was running may not be any more
COLLECTOR = "directory_sync"
CLASH = "sync_clash"  # an account, group or contact with an address left out because something else has it
CLASHES_STATUS = "sync_clash_status"


def hours_since(value: str | None, now: datetime) -> float | None:
    dt = parse_ts(value)
    return None if dt is None else max((now - dt).total_seconds() / 3600, 0.0)


def read_at(snap: TenantSnapshot, now: datetime) -> datetime:
    """When the sync times were read from Microsoft."""
    return snap.read_at(COLLECTOR, now)


def read_lately(read: datetime, now: datetime) -> bool:
    return now - read <= READ_LATELY


def _length(hours: float) -> str:
    if hours < 1:
        return "less than an hour"
    if hours < 48:
        return f"{int(hours)} hour{'s' if int(hours) != 1 else ''}"
    return f"{int(hours // 24)} days"


def age(hours: float, read: datetime, now: datetime) -> str:
    """How long before the data was read something happened: "5 hours ago" straight after a collection, and
    "5 hours before the last collection" later on, when it may have happened again since."""
    return f"{_length(hours)} {'ago' if now - read < timedelta(hours=1) else 'before the last collection'}"


def last_read(read: datetime, now: datetime) -> str:
    return f"{_length((now - read).total_seconds() / 3600)} ago"


def sync_status(snap: TenantSnapshot) -> dict | None:
    """The tenant's directory sync status, or None if it hasn't been collected."""
    rows = snap.objects("directory_sync", "sync_status")
    if rows is None:
        return None
    return rows[0] if rows else {}


def sync_problem(status: dict, read: datetime, now: datetime) -> tuple[str, str] | None:
    """(severity, detail) when directory sync was on but not running on schedule at ``read``."""
    hours = hours_since(status.get("lastSyncDateTime"), read)
    if hours is None:
        return "high", "Turned on, but Entra ID has no record of a completed sync"
    if hours > SYNC_STOPPED_HOURS:
        return "critical", (
            f"Last sync {age(hours, read, now)}. Accounts disabled or removed in Active Directory since then "
            "are still active in Microsoft 365"
        )
    if hours > SYNC_LATE_HOURS:
        return "high", f"Last sync {age(hours, read, now)}; Entra Connect normally syncs every 30 minutes"
    return None


def password_sync_problem(status: dict, read: datetime, now: datetime) -> tuple[str, str] | None:
    """(severity, detail) when password hash sync looks off or stopped. Needs the password sync time."""
    password = hours_since(status.get("lastPasswordSyncDateTime"), read)
    if password is None:
        return "medium", "Entra ID has no record of a password hash sync"
    directory = hours_since(status.get("lastSyncDateTime"), read)
    if directory is not None and password - directory > PASSWORD_SYNC_GAP_HOURS:
        return "medium", (
            f"Last password sync {age(password, read, now)}, though directory sync ran {age(directory, read, now)}: "
            "password hash sync has stopped or been turned off"
        )
    return None


@dataclass(frozen=True)
class Clash:
    """One address Microsoft left out of an account, group or contact, because another already has it."""

    object_id: str
    type: str  # user | group | contact
    name: str
    sign_in: bool  # its sign-in name clashes, so it signs in with a made-up one; else one of its email addresses
    address: str
    since: str | None
    holder: str  # the sign-in name of the account that has it, "" when it isn't an account's own


def clashes(snap: TenantSnapshot) -> list[Clash] | None:
    """The sync clashes, by name, or None when they weren't read."""
    status = snap.objects(COLLECTOR, CLASHES_STATUS)
    if not status or status[0].get("state") != "read":
        return None
    holders: dict[str, dict[str, str]] = {}
    for u in snap.objects("users", "user") or []:
        for field in ("userPrincipalName", "mail"):
            if isinstance(u.get(field), str) and u[field]:
                holders.setdefault(u[field].lower(), {})[u["_id"]] = u.get("userPrincipalName") or u[field]
    out = []
    for o in snap.objects(COLLECTOR, CLASH) or []:
        errors = o.get("errors") if isinstance(o.get("errors"), list) else []
        for e in (e for e in errors if isinstance(e, dict) and isinstance(e.get("value"), str)):
            value = e["value"]
            address = value[5:] if value.lower().startswith("smtp:") else value
            others = [upn for uid, upn in holders.get(address.lower(), {}).items() if uid != o["_id"]]
            name = o.get("displayName") or o.get("userPrincipalName") or o.get("mail") or "No name"
            sign_in = e.get("propertyCausingError") == "UserPrincipalName"
            since = e.get("occurredDateTime")
            out.append(Clash(o["_id"], o.get("type"), name, sign_in, address, since, others[0] if others else ""))
    return sorted(out, key=lambda c: (str(c.name).lower(), c.object_id, not c.sign_in, c.address.lower()))


def federated_domains(snap: TenantSnapshot) -> list[str]:
    return sorted(
        d["_id"] for d in snap.objects("directory_sync", "domain") or [] if d.get("authenticationType") == "Federated"
    )


def _unread_role_groups(snap: TenantSnapshot, roles: list[dict]) -> bool:
    held = {r.get("viaGroupId") for r in roles if r.get("viaGroupId")}
    run = snap.runs.get("admin_roles")
    partial = bool(run and run["status"] == "partial")
    for r in roles:
        if r.get("principalType") != "group" or not r.get("privileged") or not r.get("principalId"):
            continue
        read = r.get("membersRead")
        if read is False or (read is None and partial and r["principalId"] not in held):
            return True
    return False


def privileged_principals(snap: TenantSnapshot) -> set[str] | None:
    """User IDs holding a privileged role, active or eligible."""
    roles = snap.objects("admin_roles", "role_assignment")
    if roles is None or _unread_role_groups(snap, roles):
        return None
    return {r["principalId"] for r in roles if r.get("privileged") and r.get("principalType") == "user"}


def synced_admins(snap: TenantSnapshot) -> list[dict] | None:
    """Privileged role holders (active and eligible) whose account is synced from on-premises AD."""
    roles = snap.objects("admin_roles", "role_assignment")
    users = snap.objects("users", "user")
    if roles is None or users is None or _unread_role_groups(snap, roles):
        return None
    synced = {u["_id"]: u for u in users if u.get("onPremisesSyncEnabled")}
    admins: dict[str, dict] = {}
    for r in roles:
        pid = r.get("principalId")
        if not r.get("privileged") or r.get("principalType") != "user" or pid not in synced:
            continue
        user = synced[pid]
        admin = admins.setdefault(
            pid,
            {
                "principalId": pid,
                "label": r.get("userPrincipalName") or user.get("userPrincipalName") or r.get("displayName") or pid,
                "accountEnabled": bool(user.get("accountEnabled")),
                "roles": [],
            },
        )
        role = (r.get("roleName") or "Unknown role") + (" (eligible)" if r.get("assignment") == "eligible" else "")
        if role not in admin["roles"]:
            admin["roles"].append(role)
    return sorted(admins.values(), key=lambda a: a["label"].lower())
