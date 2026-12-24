"""What the three Azure reports share: whether there's anything to show, names for subscriptions and kinds of
resource, and who holds which role."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .. import arm, azure, outsiders
from .. import azure_facts as facts
from ..snapshot import TenantSnapshot
from ..text import counted, verb
from .data_reports import DataReport

NOT_KNOWN = "Not known"
OFF = "Azure isn't switched on for this client."  # clients read it too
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


def listed(names: list[str], most: int = 3) -> str:
    """``A, B and C``, or the first ``most`` and how many more."""
    if len(names) > most:
        return f"{', '.join(names[:most])} and {len(names) - most:,} more"
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}" if names else ""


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


def ready(snap: TenantSnapshot, out: DataReport, collector: str, title: str) -> Estate | None:
    """The client's Azure as last read, or None with the reason on the report."""
    row = azure.row_for(snap.conn, snap.tenant["id"])
    if not azure.shown(snap.conn, snap.tenant):  # wherever it's built from: a design's table, a rollup, a saved view
        out.unavailable = OFF
        return None
    estate = Estate(snap, collector)
    if estate.status is None:
        out.unavailable = f"{title} hasn't been read yet. It's read every night with everything else."
        return None
    if row["check_error"]:
        out.notice = "Office Sentry can't read this client's Azure any more, so this is from the last time it could."
    out.parts = {part: found["state"] for part, found in (estate.status.get("parts") or {}).items() if found}
    if others := count(estate.status.get("others")):
        out.notes.append(
            f"{counted(others, 'more subscription')} that Office Sentry can see "
            f"{verb(others, 'belongs', 'belong')} to another organisation, so {verb(others, 'it was', 'they were')} "
            "left out."
        )
    if cut := texts(estate.status.get("cut")):
        out.notes.append(f"There was more than Office Sentry reads at once of {listed(cut)}, so some is missing here.")
    return estate


# -- Kinds of resource ------------------------------------------------------------------------------

KINDS = {
    "microsoft.compute/virtualmachines": "Server",
    "microsoft.compute/virtualmachines/extensions": "Server extension",
    "microsoft.compute/virtualmachinescalesets": "Scale set",
    "microsoft.compute/disks": "Disk",
    "microsoft.compute/snapshots": "Disk snapshot",
    "microsoft.compute/images": "Server image",
    "microsoft.compute/availabilitysets": "Availability set",
    "microsoft.compute/sshpublickeys": "SSH key",
    "microsoft.storage/storageaccounts": "Storage account",
    "microsoft.sql/servers": "SQL server",
    "microsoft.sql/servers/databases": "SQL database",
    "microsoft.sql/managedinstances": "SQL managed instance",
    "microsoft.dbforpostgresql/flexibleservers": "PostgreSQL server",
    "microsoft.dbformysql/flexibleservers": "MySQL server",
    "microsoft.documentdb/databaseaccounts": "Cosmos DB account",
    "microsoft.cache/redis": "Redis cache",
    "microsoft.web/sites": "Web or function app",
    "microsoft.web/serverfarms": "App Service plan",
    "microsoft.web/staticsites": "Static website",
    "microsoft.web/connections": "Logic app connection",
    "microsoft.logic/workflows": "Logic app",
    "microsoft.containerservice/managedclusters": "Kubernetes cluster",
    "microsoft.containerregistry/registries": "Container registry",
    "microsoft.app/containerapps": "Container app",
    "microsoft.keyvault/vaults": "Key vault",
    "microsoft.recoveryservices/vaults": "Backup vault",
    "microsoft.dataprotection/backupvaults": "Backup vault",
    "microsoft.network/virtualnetworks": "Network",
    "microsoft.network/networkinterfaces": "Network connection",
    "microsoft.network/networksecuritygroups": "Network security rules",
    "microsoft.network/publicipaddresses": "Public address",
    "microsoft.network/loadbalancers": "Load balancer",
    "microsoft.network/applicationgateways": "Application gateway",
    "microsoft.network/virtualnetworkgateways": "VPN gateway",
    "microsoft.network/localnetworkgateways": "VPN site",
    "microsoft.network/connections": "VPN connection",
    "microsoft.network/bastionhosts": "Bastion",
    "microsoft.network/azurefirewalls": "Firewall",
    "microsoft.network/natgateways": "NAT gateway",
    "microsoft.network/routetables": "Route table",
    "microsoft.network/privatednszones": "Private DNS zone",
    "microsoft.network/privateendpoints": "Private endpoint",
    "microsoft.network/dnszones": "DNS zone",
    "microsoft.network/networkwatchers": "Network watcher",
    "microsoft.insights/components": "Application Insights",
    "microsoft.insights/actiongroups": "Alert group",
    "microsoft.insights/metricalerts": "Alert rule",
    "microsoft.operationalinsights/workspaces": "Log workspace",
    "microsoft.managedidentity/userassignedidentities": "Managed identity",
    "microsoft.automation/automationaccounts": "Automation account",
    "microsoft.desktopvirtualization/hostpools": "Virtual desktop host pool",
    "microsoft.desktopvirtualization/workspaces": "Virtual desktop workspace",
    "microsoft.desktopvirtualization/applicationgroups": "Virtual desktop app group",
    "microsoft.cognitiveservices/accounts": "AI service",
    "microsoft.subscriptions/subscriptions": "Whole subscription",
}


def kind_name(value) -> str:
    """``Microsoft.Web/sites`` as people say it. One without a name here is read out of Azure's own:
    ``Microsoft.Purview/accounts`` is "Purview accounts"."""
    found = text(value)
    if not found:
        return "Something else"
    if name := KINDS.get(found.lower()):
        return name
    provider, _, rest = found.partition("/")
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", rest.split("/")[-1]).lower()
    return f"{provider.split('.')[-1]} {words}".strip()


def name_of(resource_id: str) -> str:
    """What a resource is called, from its ID."""
    found = arm.Resource.parse(resource_id)
    return found.name if found else text(resource_id).rstrip("/").rsplit("/", 1)[-1]


# -- Who holds a role -------------------------------------------------------------------------------

PERSON, GUEST, GROUP, APP = "Person", outsiders.GUEST, "Group", "App"
OUTSIDE = outsiders.OUTSIDE  # the kinds of person who are from outside
SOMEBODY = (PERSON, *OUTSIDE)
PARTNER = "Another organisation"
GONE = "Deleted account"
UNSURE = "Not in the directory"

MAY = {
    facts.FULL: "Do anything, and decide who else can",
    facts.ACCESS: "Decide who has access",
    facts.CHANGE: "Change anything",
    facts.SOME: "Change some things",
    facts.DATA: "Use what's stored there",
    facts.READS: "Look only",
    facts.UNKNOWN: NOT_KNOWN,
}
ALWAYS, SWITCHED = "Always", "When switched on"


@dataclass
class Who:
    """Somebody or something with a role."""

    id: str
    name: str
    kind: str
    blocked: bool = False
    members: list[str] = field(default_factory=list)  # for a group, the people in it by ID, nested ones too
    whole: bool = True  # whether that's all of them


class Directory:
    """The client's people, groups and apps by ID, from what other data sources already read."""

    def __init__(self, snap: TenantSnapshot):
        users, apps = snap.objects("users", "user"), snap.objects("app_consents", "service_principal")
        self.users = {text(u.get("_id")).lower(): u for u in users or []}
        self.apps = {text(a.get("_id")).lower(): a for a in apps or []}
        # Someone missing from a list that was cut short, or never read, isn't known to be gone.
        self.all_users = users is not None and snap.runs["users"]["status"] == "succeeded"
        self.groups: dict[str, dict] = {}
        for collector in ("group_nesting", "groups"):  # Microsoft 365 groups' members are in the second
            for g in objects(snap, collector, "group"):
                if g.get("examined") or text(g.get("_id")).lower() not in self.groups:
                    self.groups[text(g.get("_id")).lower()] = g

    def person(self, uid: str) -> Who | None:
        u = self.users.get(uid.lower())
        if u is None:
            return None
        guest = outsiders.from_outside(u)
        # A guest's sign-in name is their address rewritten for this directory, so the address itself says more.
        fields = ("mail", "userPrincipalName") if guest else ("userPrincipalName", "mail")
        name = next((text(u.get(f)) for f in (*fields, "displayName") if text(u.get(f))), uid)
        return Who(uid, name, outsiders.kind(u) if guest else PERSON, u.get("accountEnabled") is False)

    def find(self, role: dict) -> Who:
        """Who a role was given to."""
        uid, sort, said = text(role.get("who")), text(role.get("sort")).lower(), text(role.get("named"))
        if found := self.person(uid):
            return found
        if uid.lower() in self.groups or sort == "group":
            group = self.groups.get(uid.lower(), {})
            members, whole = self.members(uid)
            return Who(uid, text(group.get("displayName")) or said or f"Group {uid}", GROUP, False, members, whole)
        if app := self.apps.get(uid.lower()):
            return Who(uid, text(app.get("displayName")) or said or uid, APP, app.get("accountEnabled") is False)
        if sort in ("foreigngroup", "foreignuser"):
            return Who(uid, said or "Another organisation's group", PARTNER)
        if sort == "serviceprincipal":
            return Who(uid, said or f"App {uid}", APP)
        if self.all_users:
            return Who(uid, said or f"Deleted account {uid}", GONE)
        return Who(uid, said or uid, UNSURE)

    def members(self, gid: str) -> tuple[list[str], bool]:
        """The people in a group and in the groups inside it, by ID, and whether that's everyone."""
        people: dict[str, None] = {}
        seen, waiting, whole = set(), [gid.lower()], True
        while waiting:
            current = waiting.pop()
            if current in seen:
                continue
            seen.add(current)
            group = self.groups.get(current)
            if group is None or not group.get("examined"):
                whole = False
                continue
            found = texts(group.get("userIds")) or texts(group.get("memberIds"))
            people.update(dict.fromkeys(uid.lower() for uid in found if uid.lower() in self.users))
            children = [c.lower() for c in texts(group.get("groupIds"))]
            waiting += children
            whole &= group.get("userIdsComplete") is not False and group.get("memberIdsComplete") is not False
            whole &= group.get("membersComplete") is not False and count(group.get("groupCount")) <= len(children)
        return list(people), whole


def where(role: dict, estate: Estate, directory: str = "") -> str:
    """Where a role reaches, in words."""
    at, place = text(role.get("at")), text(role.get("place"))
    if at == "everything" or (at == "management group" and directory and place.lower() == directory):
        return "Every subscription"
    if at == "management group":
        return f"Subscriptions under {place}"
    if at == "subscription":
        return place
    sub = estate.sub(role.get("subscription"))
    return f"{place} in {sub}" if place else sub or NOT_KNOWN


@dataclass
class Held:
    """What one person can do in Azure, however they came by it."""

    who: Who
    level: str
    where: dict[str, None] = field(default_factory=dict)
    roles: dict[str, None] = field(default_factory=dict)
    how: dict[str, None] = field(default_factory=dict)
    always: bool = False


def people(estate: Estate, directory: Directory, tenant_directory: str = "") -> dict[str, Held]:
    """Every person with a role in the client's Azure, in their own name or through a group, by account ID, with the
    most any of their roles lets them do. ``where``, ``roles`` and ``how`` are for that level only, so "Owner" is never
    shown beside a place where they're only a Reader."""
    out: dict[str, Held] = {}
    for role in estate.objects("azure_role"):
        level = text(role.get("level"))
        level = level if level in facts.LEVELS else facts.UNKNOWN
        who = directory.find(role)
        if who.kind in SOMEBODY:
            holders = [(who, "In their own name")]
        elif who.kind == GROUP:
            holders = [(found, f"Through {who.name}") for uid in who.members if (found := directory.person(uid))]
        else:
            continue
        for holder, how in holders:
            uid = holder.id.lower()
            held = out.get(uid)
            if held is None or facts.LEVELS.index(level) < facts.LEVELS.index(held.level):
                held = out[uid] = Held(holder, level)
            elif level != held.level:
                continue
            held.where[where(role, estate, tenant_directory)] = None
            held.roles[text(role.get("role")) or NOT_KNOWN] = None
            held.how[how] = None
            held.always |= not role.get("eligible")
    return out
