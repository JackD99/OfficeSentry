"""Who can do what in a client's Azure, what of it the internet can reach, and what Defender for Cloud says.

Only for clients Azure is switched on for (``azure.py``), read with ordinary GETs through ``arm.py`` and the Reader
role the client gave.

* Roles: everyone given a role on a subscription or anything in it, or on the management groups above it, which count
  too. How much a role allows is worked out from its definition (``azure_facts.level``), since a client can make its
  own. Names of people and groups come from the client's directory, which other data sources already read. Office
  Sentry's own role is looked for on the way: it should be Reader and nothing more.
* The internet: every public address, what it's on, and the ports the network's rules leave open to anyone
  (``azure_facts.let_in``). Rules are followed for servers; what a load balancer or a firewall lets through isn't.
* Defender for Cloud: its score, its paid plans, and what it recommends, added up by recommendation."""

from __future__ import annotations

from .. import arm, azure, store
from .. import azure_facts as facts
from .azure_parts import Reading, inside, number, props, text, when
from .base import Collector, RunContext, register

AFFECTED_KEPT = 200
SECURITY_PAGES = 300  # a row for each recommendation on each resource
# What a public address is on, by the type of resource its settings belong to.
ATTACHED = {
    "networkinterfaces": "server",
    "loadbalancers": "load balancer",
    "applicationgateways": "application gateway",
    "virtualnetworkgateways": "VPN gateway",
    "azurefirewalls": "firewall",
    "bastionhosts": "Bastion",
    "natgateways": "NAT gateway",
}


def _provider(sub: str, path: str) -> str:
    return f"/subscriptions/{sub}/providers/{path}"


@register
class AzureSecurity(Collector):
    key = "azure_security"
    title = "Azure security"
    description = "Who can change the client's Azure, what the internet can reach, and Defender for Cloud's advice."
    addon = True

    @classmethod
    def applies(cls, conn, tenant) -> bool:
        return azure.active(conn, tenant)

    def collect(self, ctx: RunContext) -> None:
        reading = Reading(ctx)
        subs = reading.subscriptions()
        ours = self._roles(ctx, reading, subs)
        self._addresses(ctx, reading, subs)
        self._defender(ctx, reading, subs)
        reading.finish(own=ours)

    # -- Roles --------------------------------------------------------------------------------------

    @staticmethod
    def _roles(ctx: RunContext, reading: Reading, subs: list[str]) -> list[dict]:
        definitions: dict[str, dict] = {}
        for sub in subs:
            for d in reading.items(facts.ROLE_NAMES, sub, _provider(sub, "Microsoft.Authorization/roleDefinitions")):
                p = props(d)
                definitions[_role_id(d.get("id") or d.get("name"))] = {
                    "name": text(p.get("roleName")),
                    "level": facts.level(p.get("permissions")),
                    "custom": text(p.get("type")).lower() == "customrole",
                }
        rows: dict[str, dict] = {}
        for part, path, eligible in (
            (facts.ROLES, "Microsoft.Authorization/roleAssignments", False),
            (facts.ELIGIBLE, "Microsoft.Authorization/roleEligibilityScheduleInstances", True),
        ):
            for sub in subs:
                for a in reading.items(part, sub, _provider(sub, path)):
                    p, key = props(a), arm.key(a.get("id"))
                    who = text(p.get("principalId")).lower()
                    if not key or not who or key in rows:
                        continue  # one given above the subscriptions is listed under each of them
                    role = _role_id(p.get("roleDefinitionId"))
                    said = inside(p, "expandedProperties")
                    known = definitions.get(role, {})
                    rows[key] = {
                        "who": who,
                        "sort": text(p.get("principalType")),
                        "named": text(inside(said, "principal").get("displayName")),
                        "role": known.get("name") or text(inside(said, "roleDefinition").get("displayName")),
                        "roleId": role,
                        "level": known.get("level", facts.UNKNOWN),
                        "custom": bool(known.get("custom")),
                        **_scope(text(p.get("scope")), reading.names),
                        "eligible": eligible,
                        "ends": when(p.get("endDateTime")),
                        "limited": bool(p.get("condition")),
                        "since": when(p.get("createdOn")),
                    }
        ctx.objects("azure_role", list(rows.items()))
        return _own(ctx, rows)

    # -- The internet -------------------------------------------------------------------------------

    @staticmethod
    def _addresses(ctx: RunContext, reading: Reading, subs: list[str]) -> None:
        found, cards, groups = [], {}, {}
        unread: set[str] = set()  # subscriptions whose rules or connections weren't read
        by_subnet: dict[str, str] = {}
        for sub in subs:
            for ip in reading.items(facts.ADDRESSES, sub, _provider(sub, "Microsoft.Network/publicIPAddresses")):
                if arm.key(ip.get("id")):
                    found.append((sub, ip))
            for nic in reading.items(facts.CONNECTIONS, sub, _provider(sub, "Microsoft.Network/networkInterfaces")):
                cards[arm.key(nic.get("id"))] = props(nic)
            for nsg in reading.items(facts.RULES, sub, _provider(sub, "Microsoft.Network/networkSecurityGroups")):
                p, key = props(nsg), arm.key(nsg.get("id"))
                rules = [r for f in ("securityRules", "defaultSecurityRules") for r in _list(p, f)]
                groups[key] = {"name": text(nsg.get("name")), "rules": rules}
                for subnet in _list(p, "subnets"):
                    by_subnet[arm.key(subnet.get("id"))] = key
            if reading.unread(sub, facts.CONNECTIONS, facts.RULES):
                unread.add(sub)
        rows = {}
        for sub, ip in found:
            p, on = props(ip), arm.key(inside(ip, "properties", "ipConfiguration").get("id"))
            named = arm.Resource.parse(on)
            kind = named.kind.split("/")[0].lower() if named else ""
            gateway = arm.key(inside(p, "natGateway").get("id"))
            row = {
                "name": text(ip.get("name")),
                "address": text(p.get("ipAddress")),
                "group": getattr(arm.Resource.parse(ip.get("id")), "group", ""),
                "subscription": sub,
                "size": text(inside(ip, "sku").get("name")) or "Basic",
                "on": ATTACHED.get(kind, "something else" if on else "NAT gateway" if gateway else ""),
                "onName": named.parent if named else gateway.rsplit("/", 1)[-1],
                "server": "",
                "guard": "",
                "open": {},
                "by": [],
            }
            if kind == "networkinterfaces":
                card = cards.get(on.split("/ipconfigurations/")[0])
                row.update(_exposed(row["size"], on, card, groups, by_subnet, sub in unread))
            elif kind == "virtualmachinescalesets":
                row.update(on="scale set", onName=on.split("/virtualmachinescalesets/")[1].split("/")[0])
            rows[arm.key(ip["id"])] = row
        ctx.objects("azure_address", list(rows.items()))

    # -- Defender for Cloud -------------------------------------------------------------------------

    @staticmethod
    def _defender(ctx: RunContext, reading: Reading, subs: list[str]) -> None:
        rows, advice, points = [], {}, [0.0, 0.0]
        about: dict[str, dict] = {}
        for sub in subs:
            row: dict = {"name": reading.names[sub], "score": None, "on": [], "off": []}
            for s in reading.items(facts.SCORE, sub, _provider(sub, "Microsoft.Security/secureScores")):
                score = inside(props(s), "score")
                if text(s.get("name")).lower() == "ascscore" and number(score.get("max")):
                    now, most = number(score.get("current")) or 0, number(score.get("max"))
                    row["score"], row["points"], row["most"] = round(100 * now / most, 1), now, most
                    points = [points[0] + now, points[1] + most]
            for plan in reading.items(facts.PLANS, sub, _provider(sub, "Microsoft.Security/pricings")):
                p, name = props(plan), text(plan.get("name"))
                if name and p.get("deprecated") is not True:
                    row["on" if text(p.get("pricingTier")).lower() == "standard" else "off"].append(name)
            rows.append((sub, row))
            unhealthy = [
                a
                for a in reading.items(
                    facts.SECURITY,
                    sub,
                    _provider(sub, "Microsoft.Security/assessments"),
                    max_pages=SECURITY_PAGES,
                )
                if text(inside(props(a), "status").get("code")).lower() == "unhealthy"
            ]
            if unhealthy and not about:  # the same list whichever subscription is asked
                about = AzureSecurity._about(ctx, sub)
            for a in unhealthy:
                _add(advice, about, a, sub)
        ctx.objects("azure_defender", rows)
        ctx.objects(
            "azure_security_advice",
            [
                (
                    key,
                    {
                        **row,
                        "count": len(row["on"]),
                        "on": sorted(row["on"])[:AFFECTED_KEPT],
                        "subs": sorted(row["subs"]),
                    },
                )
                for key, row in advice.items()
            ],
        )
        if points[1]:
            ctx.metric("azure.defender_score", round(100 * points[0] / points[1], 1))

    @staticmethod
    def _about(ctx: RunContext, sub: str) -> dict[str, dict]:
        """How serious each recommendation is. Without it they're listed with no severity."""
        try:
            found = ctx.arm.get_all(_provider(sub, "Microsoft.Security/assessmentMetadata"))
        except arm.ArmError as exc:
            if exc.status == 401:
                raise
            ctx.log(f"How serious Defender for Cloud's recommendations are wasn't readable: {exc.message}")
            return {}
        return {text(m.get("name")).lower(): props(m) for m in found.items}


def _list(p: dict, field: str) -> list[dict]:
    found = p.get(field)
    return [i for i in found if isinstance(i, dict)] if isinstance(found, list) else []


def _role_id(value) -> str:
    return arm.key(value).rsplit("/", 1)[-1]


def _scope(scope: str, names: dict[str, str]) -> dict:
    """Where a role was given, and what it reaches: ``at`` is the kind of place and ``place`` its name."""
    key, named = arm.key(scope), arm.Resource.parse(scope)
    parts = scope.strip("/").split("/")
    sub = parts[1].lower() if len(parts) > 1 and parts[0].lower() == "subscriptions" else ""
    if not scope:
        at, place = "somewhere", ""
    elif not key:
        at, place = "everything", ""
    elif "/managementgroups/" in f"/{key}/":
        at, place = "management group", parts[-1]
    elif named:
        at, place = "resource", named.name
    elif len(parts) > 3 and parts[2].lower() == "resourcegroups":
        at, place = "resource group", parts[3]
    else:
        at, place = "subscription", names.get(sub, sub)
    return {"at": at, "place": place, "subscription": sub}


def _own(ctx: RunContext, rows: dict[str, dict]) -> list[dict]:
    """The roles Office Sentry's own app holds that let it do more than read."""
    run = store.latest_run(ctx.conn, ctx.tenant["id"], "connection")
    found = store.run_objects(ctx.conn, run["id"], "connection") if run else []
    me = text(found[0].get("service_principal_id")).lower() if found else ""
    return [
        {"role": r["role"] or r["roleId"], "at": r["at"], "place": r["place"]}
        for r in rows.values()
        if me and r["who"] == me and r["level"] not in (facts.READS, facts.UNKNOWN)
    ]


def _exposed(size: str, on: str, card: dict | None, groups: dict, by_subnet: dict, unread: bool) -> dict:
    """What anyone can reach on a server's public address. Traffic has to pass the subnet's rules and then the
    connection's own; with neither, a Standard address is shut and a Basic one open."""
    if card is None:
        return {"guard": "unknown"}
    config = next((c for c in _list(card, "ipConfigurations") if arm.key(c.get("id")) == on), {})
    p = props(config)
    server = arm.key(inside(card, "virtualMachine").get("id"))
    named = arm.Resource.parse(server)
    out = {"on": "server" if server else "network connection", "server": server}
    if named:
        out["onName"] = named.name
    of = [
        by_subnet.get(arm.key(inside(p, "subnet").get("id")), ""),
        arm.key(inside(card, "networkSecurityGroup").get("id")),
    ]
    of = [key for key in of if key]
    if any(key not in groups for key in of) or (unread and not of):
        return {**out, "guard": "unknown"}
    if not of:
        if size.lower() == "basic":
            return {**out, "guard": "none", "open": dict.fromkeys(facts.PROTOCOLS, facts.EVERYTHING)}
        return {**out, "guard": "shut"}
    inside_of = [arm.key(g.get("id")) for g in _list(p, "applicationSecurityGroups")]
    ports = dict.fromkeys(facts.PROTOCOLS, facts.EVERYTHING)
    for key in of:
        passed = facts.let_in(groups[key]["rules"], text(p.get("privateIPAddress")), inside_of)
        ports = {protocol: facts.both(ports[protocol], passed[protocol]) for protocol in facts.PROTOCOLS}
    return {
        **out,
        "guard": "rules",
        "open": {protocol: found for protocol, found in ports.items() if found},
        "by": [groups[key]["name"] for key in of],
    }


def _add(advice: dict[str, dict], about: dict[str, dict], a: dict, sub: str) -> None:
    p, key = props(a), text(a.get("name")).lower()
    if not key:
        return
    known, details = about.get(key, {}), inside(p, "resourceDetails")
    target = arm.key(
        details.get("id")
        or details.get("Id")
        or str(a.get("id") or "").lower().split("/providers/microsoft.security/")[0]
    )
    row = advice.setdefault(
        key,
        {
            "title": text(p.get("displayName")) or text(known.get("displayName")) or key,
            "severity": text(known.get("severity")),
            "effort": text(known.get("implementationEffort")),
            "on": set(),
            "subs": set(),
        },
    )
    row["on"].add(target)
    row["subs"].add(sub)
