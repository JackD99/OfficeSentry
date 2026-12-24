"""What Azure's answers mean: which ports a network's rules leave open to anyone, how much a role allows, and how much
of each part could be read. Plain functions over plain data, used by the Azure collectors and reports."""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from fnmatch import fnmatchcase

# -- How much of a part was read ----------------------------------------------------------------------------------

READ = "read"  # every subscription answered
PARTLY = "partly"  # some did
REFUSED = "refused"  # Office Sentry's role doesn't allow it
FAILED = "failed"  # Azure didn't answer
UNUSED = "unused"  # no subscription has ever used the service, so there's none of it

# The parts, as the run's log and the reports name them.
RESOURCES = "resources"
BUDGETS = "budgets"
ADVICE = "Azure Advisor's recommendations"
SERVERS = "servers"
UPDATES = "updates on servers"
VAULTS = "backup vaults"
BACKUPS = "what's backed up"
ROLES = "roles people hold"
ROLE_NAMES = "what each role allows"
ELIGIBLE = "roles people can switch on"
ADDRESSES = "public addresses"
CONNECTIONS = "network connections"
RULES = "network security rules"
SCORE = "Defender for Cloud's score"
PLANS = "Defender for Cloud's plans"
SECURITY = "Defender for Cloud's recommendations"


def part_state(status: dict | None, part: str) -> str:
    """How much of ``part`` the last collection read, from its ``azure_status``."""
    found = ((status or {}).get("parts") or {}).get(part)
    state = found.get("state") if isinstance(found, dict) else None
    return state if state in (READ, PARTLY, REFUSED, UNUSED) else FAILED


def known(status: dict | None, part: str) -> bool:
    """Whether finding none of something in ``part`` means there is none."""
    return part_state(status, part) in (READ, UNUSED)


def missing_from(status: dict | None, part: str) -> list[str]:
    """The names of the subscriptions ``part`` couldn't be read in."""
    found = ((status or {}).get("parts") or {}).get(part)
    names = found.get("missing") if isinstance(found, dict) else None
    return [str(n) for n in names] if isinstance(names, list) else []


# -- Ports open to the internet -----------------------------------------------------------------------------------

LAST_PORT = 65535
EVERYTHING = [(0, LAST_PORT)]
PROTOCOLS = ("TCP", "UDP")
Ports = list[tuple[int, int]]

# Ways to control a server, or to its files and databases: what attackers look for first.
MANAGEMENT = {
    22: "SSH",
    23: "Telnet",
    135: "Windows RPC",
    139: "Windows file sharing",
    445: "Windows file sharing",
    3389: "Remote Desktop",
    5900: "VNC",
    5985: "Windows remote management",
    5986: "Windows remote management",
}
DATABASES = {
    1433: "SQL Server",
    1521: "Oracle",
    3306: "MySQL",
    5432: "PostgreSQL",
    6379: "Redis",
    9200: "Elasticsearch",
    27017: "MongoDB",
}
WEB = {80: "web", 443: "web"}


def _texts(properties: dict, one: str, many: str) -> list[str]:
    """A rule's ``destinationPortRange`` and ``destinationPortRanges`` as one list."""
    found = properties.get(many)
    values = [*(found if isinstance(found, list) else []), properties.get(one)]
    return [v.strip() for v in values if isinstance(v, str) and v.strip()]


def _network(text: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    try:
        return ipaddress.ip_network(text, strict=False)
    except ValueError:
        return None


def anyone(prefix: str) -> bool:
    """Whether a rule's source means the whole internet. Half of it (``0.0.0.0/1``) counts: two of those are a way of
    writing all of it."""
    if prefix.lower() in ("*", "internet", "any"):
        return True
    network = _network(prefix)
    return network is not None and network.prefixlen <= 1


def _reaches(properties: dict, private_ip: str, groups: set[str]) -> bool:
    """Whether a rule is about this address: its destination is everything, holds the address, or names a group of
    servers (an application security group) it's in."""
    named = properties.get("destinationApplicationSecurityGroups")
    if isinstance(named, list) and named:
        return any(isinstance(g, dict) and str(g.get("id") or "").strip("/").lower() in groups for g in named)
    prefixes = _texts(properties, "destinationAddressPrefix", "destinationAddressPrefixes")
    if not prefixes:
        return True
    address = _network(private_ip)
    for prefix in prefixes:
        if prefix.lower() in ("*", "any", "virtualnetwork", "internet"):
            return True
        network = _network(prefix)
        if network is None or address is None:
            continue
        if network.version == address.version and address.subnet_of(network):
            return True
    return False


def _ports(properties: dict) -> Ports:
    out = []
    for text in _texts(properties, "destinationPortRange", "destinationPortRanges"):
        if text in ("*", "Any"):
            return EVERYTHING
        first, _, last = text.partition("-")
        if first.strip().isdigit() and (last.strip() or first).strip().isdigit():
            low, high = int(first), int(last or first)
            if 0 <= low <= high <= LAST_PORT:
                out.append((low, high))
    return out


def together(ports: Iterable[tuple[int, int]]) -> Ports:
    """Ranges sorted, with those that touch joined."""
    out: Ports = []
    for low, high in sorted(ports):
        if out and low <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], high))
        else:
            out.append((low, high))
    return out


def both(a: Ports, b: Ports) -> Ports:
    """The ports in both."""
    return together((max(x[0], y[0]), min(x[1], y[1])) for x in a for y in b if max(x[0], y[0]) <= min(x[1], y[1]))


def without(a: Ports, b: Ports) -> Ports:
    """The ports in ``a`` that aren't in ``b``."""
    left = list(a)
    for low, high in b:
        cut = []
        for x, y in left:
            if y < low or x > high:
                cut.append((x, y))
                continue
            if x < low:
                cut.append((x, low - 1))
            if y > high:
                cut.append((high + 1, y))
        left = cut
    return together(left)


def let_in(rules: list, private_ip: str = "", groups: Iterable[str] = ()) -> dict[str, Ports]:
    """The ports one network security group lets anyone on the internet reach at an address, by protocol.

    Azure takes the inbound rules in order of priority, and the first that matches decides. Only rules about the whole
    internet are followed: one that lets in a few named addresses doesn't leave a port open to anyone, and one that
    keeps a few out doesn't close it."""
    inbound = []
    for rule in rules:
        properties = rule.get("properties") if isinstance(rule, dict) else None
        if not isinstance(properties, dict) or str(properties.get("direction") or "").lower() != "inbound":
            continue
        priority = properties.get("priority")
        inbound.append((priority if isinstance(priority, int) else LAST_PORT, properties))
    inbound.sort(key=lambda pair: pair[0])
    mine = {str(g).strip("/").lower() for g in groups}
    out: dict[str, Ports] = {}
    for protocol in PROTOCOLS:
        undecided, opened = EVERYTHING, []
        for _, rule in inbound:
            if str(rule.get("protocol") or "*").upper() not in (protocol, "*", "ANY"):
                continue
            if not any(anyone(p) for p in _texts(rule, "sourceAddressPrefix", "sourceAddressPrefixes")):
                continue
            if not _reaches(rule, private_ip, mine):
                continue
            matched = both(undecided, together(_ports(rule)))
            if str(rule.get("access") or "").lower() == "allow":
                opened += matched
            undecided = without(undecided, matched)
        out[protocol] = together(opened)
    return out


def named_ports(low: int, high: int) -> dict[int, str]:
    """The ports in a range people know by name."""
    return {p: name for p, name in {**MANAGEMENT, **DATABASES, **WEB}.items() if low <= p <= high}


def ports_text(ports: list) -> str:
    """``3389, 8000 to 8100``, or ``every port``."""
    if any(tuple(p) == (0, LAST_PORT) or tuple(p) == (1, LAST_PORT) for p in ports):
        return "every port"
    return ", ".join(str(low) if low == high else f"{low} to {high}" for low, high in ports)


# -- What a role allows -------------------------------------------------------------------------------------------

FULL = "full"  # change anything, and decide who else can (Owner)
ACCESS = "access"  # decide who can do what, which can be turned into anything
CHANGE = "change"  # change anything but who has access (Contributor)
SOME = "some"  # change some kinds of thing
DATA = "data"  # change what's stored in things, not the things
READS = "read"
UNKNOWN = "unknown"
LEVELS = (FULL, ACCESS, CHANGE, SOME, DATA, UNKNOWN, READS)  # most powerful first
STRONG = (FULL, ACCESS, CHANGE)
GIVE_ACCESS = "microsoft.authorization/roleassignments/write"


def _listed(permission: dict, field: str) -> list[str]:
    found = permission.get(field)
    return [a.lower() for a in found if isinstance(a, str)] if isinstance(found, list) else []


def _only_reads(action: str) -> bool:
    """An action that changes nothing. Asking Microsoft for support counts: nearly every role has it, readers' too."""
    return action.endswith("/read") or action == "read" or action.startswith("microsoft.support/")


def level(permissions) -> str:
    """How much a role allows, from its definition rather than its name: a client can make roles of its own."""
    if not isinstance(permissions, list) or not permissions:
        return UNKNOWN
    everything = gives = some = data = False
    for permission in permissions:
        if not isinstance(permission, dict):
            continue
        actions, barred = _listed(permission, "actions"), _listed(permission, "notActions")
        everything |= "*" in actions
        gives |= any(fnmatchcase(GIVE_ACCESS, a) for a in actions) and not any(
            fnmatchcase(GIVE_ACCESS, b) for b in barred
        )
        some |= any(not _only_reads(a) for a in actions)
        data |= any(not _only_reads(a) for a in _listed(permission, "dataActions"))
    if gives:
        return FULL if everything else ACCESS
    if everything:
        return CHANGE
    return SOME if some else DATA if data else READS


# -- What Microsoft is retiring -----------------------------------------------------------------------------------


def retiring(advice: Iterable[dict]) -> dict[tuple[str, str, str], list[dict]]:
    """Azure Advisor's retirements, by the day the service stops ("" when it doesn't say), what's stopping and what to
    do about it: what here still uses it. Soonest first, and any with no day last."""
    out: dict[tuple[str, str, str], list[dict]] = {}
    for a in advice:
        if a.get("what") == "retiring":
            service = a.get("service") or a.get("problem") or "A service in use here"
            out.setdefault((a.get("retires") or "", service, a.get("solution") or ""), []).append(a)
    return dict(sorted(out.items(), key=lambda f: (f[0][0] or "9999", f[0][1].lower())))
