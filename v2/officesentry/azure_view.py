"""One client's stored Azure and what it means: how much of it was read, whether each server is backed up, and what
strangers on the internet can reach. Shared by the Azure reports and the Azure checks, so both say the same. Reads
stored snapshots only."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from . import azure
from . import azure_facts as facts
from .devices import parse_ts
from .snapshot import TenantSnapshot
from .text import listed

NOT_KNOWN = "Not known"
ESTATE, SECURITY = azure.COLLECTORS


def text(value) -> str:
    return value if isinstance(value, str) else ""


def number(value) -> float | None:
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def count(value) -> int:
    found = number(value)
    return int(found) if found and found > 0 else 0


def texts(value) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def objects(snap: TenantSnapshot, collector: str, kind: str) -> list[dict]:
    return [o for o in snap.objects(collector, kind) or [] if isinstance(o, dict)]


class Estate:
    """One collection of a client's Azure, as a report reads it."""

    def __init__(self, snap: TenantSnapshot, collector: str):
        self.snap, self.collector = snap, collector
        self.status = next(iter(objects(snap, collector, "azure_status")), None)
        self.subs = {text(s.get("_id")): s for s in objects(snap, collector, "azure_subscription")}

    def objects(self, kind: str) -> list[dict]:
        return objects(self.snap, self.collector, kind)

    def sub(self, sid) -> str:
        """A subscription's name, or its ID when that's all there is."""
        return text(self.subs.get(text(sid), {}).get("name")) or text(sid)

    def state(self, part: str) -> str:
        return facts.part_state(self.status, part)

    def known(self, *parts: str) -> bool:
        return all(facts.known(self.status, part) for part in parts)

    def some(self, part: str) -> bool:
        """Whether anything was read of ``part``, even if not in every subscription."""
        return self.state(part) in (facts.READ, facts.UNUSED, facts.PARTLY)

    def knows_in(self, sid, *parts: str) -> bool:
        """Whether ``parts`` were read in one subscription."""
        name = self.sub(sid)
        return all(self.some(part) and name not in facts.missing_from(self.status, part) for part in parts)

    def cut(self, *parts: str) -> bool:
        """Whether there was more of any of ``parts`` than is read at once."""
        return bool(set(parts) & set(texts((self.status or {}).get("cut"))))

    def unread(self, *parts: str) -> list[str]:
        """A sentence for each part that couldn't be read everywhere."""
        out = []
        for part in parts:
            state = self.state(part)
            if state in (facts.READ, facts.UNUSED):
                continue
            where = listed(facts.missing_from(self.status, part))
            why = (
                "Office Sentry's role doesn't allow it"
                if state == facts.REFUSED
                else "Azure didn't let Office Sentry read it"
            )
            named = part[0].upper() + part[1:]
            out.append(f"{named}: not known{f' in {where}' if where else ''}. {why}.")
        return out


# -- Backups ----------------------------------------------------------------------------------------

BACKED_UP, BACKUP_FAILED, OLD, STOPPED, FIRST_DUE = (
    "Backed up",
    "Last backup failed",
    "No recent backup",
    "Backups stopped",
    "First backup due",
)
NONE, INSIDE_ONLY, POOL = "No Azure Backup", "Only its databases", "In a scale set"
BAD_BACKUP = (NONE, STOPPED, OLD, BACKUP_FAILED, INSIDE_ONLY)
BACKUP_FLAGS = {
    NONE: "high",
    STOPPED: "high",
    OLD: "high",
    BACKUP_FAILED: "medium",
    INSIDE_ONLY: "medium",
    FIRST_DUE: "low",
}
OLD_DAYS = 8  # a weekly backup is the least often Azure's own schedules make one
ORDER = (BACKED_UP, BACKUP_FAILED, FIRST_DUE, OLD, STOPPED, NOT_KNOWN)


def backup_state(item: dict, read: datetime) -> str:
    """How one thing's backup stands."""
    state, last = text(item.get("state")).lower(), text(item.get("last")).lower()
    point = parse_ts(item.get("point")) or parse_ts(item.get("lastAt") if last.startswith("completed") else None)
    if state in ("protectionstopped", "protectionpaused", "backupssuspended", "backupschedulessuspended"):
        return STOPPED
    if state in ("irpending", "configuringprotection") or (not point and not last and state == "protected"):
        return FIRST_DUE
    if point and (read - point).days >= OLD_DAYS:
        return OLD
    if last == "failed" or state in ("protectionerror", "configuringprotectionfailed"):
        return BACKUP_FAILED
    if text(item.get("health")).lower() in ("actionrequired", "unhealthy"):
        return BACKUP_FAILED
    return BACKED_UP if state in ("protected", "protectionconfigured") else NOT_KNOWN


def _best(items: list[dict], read: datetime) -> dict:
    """The backup that counts when a server is in more than one vault: the one in the best state."""
    return min(items, key=lambda i: ORDER.index(backup_state(i, read)))


def last_backup(item: dict | None) -> str:
    """The last day there was something to restore."""
    found = item and (parse_ts(item.get("point")) or parse_ts(item.get("lastAt")))
    return found.date().isoformat() if found else ""


@dataclass
class ServerBackup:
    server: dict
    state: str
    best: dict | None = None  # the backup of the whole server that counts


def server_backups(estate: Estate, read: datetime) -> list[ServerBackup]:
    """Every server and whether Azure Backup is really backing it up."""
    mine: dict[str, list[dict]] = defaultdict(list)
    for item in estate.objects("azure_backup"):
        if not item.get("deleting") and text(item.get("source")):
            mine[text(item["source"])].append(item)
    out = []
    for s in estate.objects("azure_server"):
        found = mine.get(text(s.get("_id")), [])
        whole = [i for i in found if text(i.get("what")).lower() == "vm"]
        best = _best(whole, read) if whole else None
        if best:
            state = backup_state(best, read)
        elif s.get("scaleSet"):
            state = POOL
        elif not estate.knows_in(s.get("subscription"), facts.VAULTS, facts.BACKUPS):
            state = NOT_KNOWN
        else:
            state = INSIDE_ONLY if found else NONE
        out.append(ServerBackup(s, state, best))
    return out


# -- The internet -----------------------------------------------------------------------------------

ANYTHING, CONTROL, DATABASE, OTHER_PORTS, WEB_ONLY, SHUT, BEHIND = (
    "Every port",
    "Remote control",
    "Databases",
    "Other ports",
    "Web only",
    "Nothing",
    "Depends what's behind it",
)
UNUSED = "Not in use"
RISKY = (ANYTHING, CONTROL, DATABASE)


@dataclass
class Reached:
    """What anyone on the internet can reach at one public address."""

    address: dict
    state: str
    ports: str  # "Remote Desktop (3389), web (80, 443)"
    opened: dict[str, list[tuple[int, int]]] = field(default_factory=dict)


def reached(address: dict) -> Reached:
    opened = _open(address)
    return Reached(address, _exposure(address, opened), _ports(opened), opened)


def _open(address: dict) -> dict[str, list[tuple[int, int]]]:
    """The ports anyone can reach, by protocol, as pairs."""
    found = address.get("open") if isinstance(address.get("open"), dict) else {}
    return {
        protocol: [(int(p[0]), int(p[1])) for p in ports if isinstance(p, list | tuple) and len(p) == 2]
        for protocol, ports in found.items()
        if isinstance(ports, list | tuple) and ports
    }


def _exposure(address: dict, opened: dict) -> str:
    guard = text(address.get("guard"))
    if guard == "unknown":
        return NOT_KNOWN
    if not guard:
        return BEHIND if text(address.get("on")) else UNUSED
    if not opened:
        return SHUT
    if any(low <= 1 and high == facts.LAST_PORT for ports in opened.values() for low, high in ports):
        return ANYTHING
    tcp = opened.get("TCP", [])
    names = {port for low, high in tcp for port in facts.named_ports(low, high)}
    if names & set(facts.MANAGEMENT):
        return CONTROL
    if names & set(facts.DATABASES):
        return DATABASE
    web = all(low == high and low in facts.WEB for ports in opened.values() for low, high in ports)
    return WEB_ONLY if web else OTHER_PORTS


def _ports(opened: dict) -> str:
    """``Remote Desktop (3389), web (80, 443)``: ports people know by name, then the rest."""
    said: dict[str, list[str]] = {}
    for protocol, ports in opened.items():
        if any(low <= 1 and high == facts.LAST_PORT for low, high in ports):
            said.setdefault("Every port", []).append(protocol)
            continue
        for low, high in ports:
            known = facts.named_ports(low, high) if protocol == "TCP" or low == high == 443 else {}
            for port, name in known.items():
                said.setdefault(name[0].upper() + name[1:], []).append(str(port))
            if low != high or not known:
                said.setdefault("Ports" if protocol == "TCP" else protocol, []).append(facts.ports_text([(low, high)]))
    return ", ".join(f"{name} ({', '.join(dict.fromkeys(of))})" for name, of in said.items())
