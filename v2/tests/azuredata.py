"""A client's Azure as Azure Resource Manager answers it: shapes from Microsoft's REST documentation (December 2026).
Nobody has recorded a real one yet, so what's here is only as good as those pages.

``Azure`` holds what each address answers and serves it over HTTP, a page at a time, the way Microsoft does: it wants a
token and the version each call is documented with, and only knows GET."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, unquote, urlsplit

import requests
import responses

from officesentry import azure, endpoints, store
from officesentry.graph import GraphClient
from officesentry.worker import execute_run

ROOT = "https://management.azure.com"
DIRECTORY = "aaaaaaaa-0000-4000-8000-000000000001"
PARTNER = "bbbbbbbb-0000-4000-8000-000000000002"
LIVE = "11111111-2222-4333-8444-555555555501"
TEST = "11111111-2222-4333-8444-555555555502"
PAGE = 2
OWNER, CONTRIBUTOR, READER, ACCESS_ADMIN, VM_LOGIN = (
    "8e3af657-a8ff-443c-a75c-2fe8c4bcb635",
    "b24988ac-6180-42a0-ab88-20f7382dd24c",
    azure.READER,
    "18d7d88d-d35e-4fb5-a5c3-7773c20a72d9",
    "1c0163c0-47e6-4577-8991-ea5c82e286e4",
)


def ago(days: float = 0, hours: float = 0) -> str:
    """A time as Azure writes one, with seven decimals."""
    return (datetime.now(UTC) - timedelta(days=days, hours=hours)).strftime("%Y-%m-%dT%H:%M:%S.0000000Z")


def rid(kind: str, name: str, group: str = "rg-main", sub: str = LIVE) -> str:
    """An ID: ``Microsoft.Sql/servers/databases`` and ``srv/sales`` make ``…/servers/srv/databases/sales``."""
    provider, *kinds = kind.split("/")
    pairs = "/".join(f"{k}/{n}" for k, n in zip(kinds, name.split("/"), strict=True))
    return f"/subscriptions/{sub}/resourceGroups/{group}/providers/{provider}/{pairs}"


def subscription(sid: str, name: str, *, directory: str = DIRECTORY, state: str = "Enabled", managed_by=()) -> dict:
    return {
        "id": f"/subscriptions/{sid}",
        "subscriptionId": sid,
        "tenantId": directory,
        "displayName": name,
        "state": state,
        "subscriptionPolicies": {"quotaId": "PayAsYouGo_2014-09-01", "spendingLimit": "Off"},
        "managedByTenants": [{"tenantId": t} for t in managed_by],
    }


def resource(kind: str, name: str, *, group="rg-main", sub=LIVE, created=400, sku=None) -> dict:
    out = {
        "id": rid(kind, name, group, sub),
        "name": name,
        "type": kind,
        "location": "uksouth",
        "createdTime": ago(created),
        "changedTime": ago(3),
    }
    return {**out, "sku": {"name": sku}} if sku else out


def budget(
    name: str, amount: float, spent: float, *, sub=LIVE, group="", grain="Monthly", filtered=False, forecast=None
):
    scope = f"/subscriptions/{sub}" + (f"/resourceGroups/{group}" if group else "")
    p = {
        "category": "Cost",
        "amount": amount,
        "timeGrain": grain,
        "timePeriod": {"startDate": "2026-01-01T00:00:00Z", "endDate": "2036-01-01T00:00:00Z"},
        "currentSpend": {"amount": spent, "unit": "GBP"},
        "notifications": {},
    }
    if forecast is not None:
        p["forecastSpend"] = {"amount": forecast, "unit": "GBP"}
    if filtered:
        p["filter"] = {"dimensions": {"name": "ResourceId", "operator": "In", "values": ["x"]}}
    return {
        "id": f"{scope}/providers/Microsoft.Consumption/budgets/{name}",
        "name": name,
        "type": "Microsoft.Consumption/budgets",
        "properties": p,
    }


def advice(
    key: str, target: str, problem: str, solution: str, *, category="Cost", impact="Medium", dismissed=False, **more
):
    named = target.split("/")
    return {
        "id": f"{target}/providers/Microsoft.Advisor/recommendations/{key}",
        "name": key,
        "type": "Microsoft.Advisor/recommendations",
        "properties": {
            "category": category,
            "impact": impact,
            "impactedField": "/".join(named[6:8]) if len(named) > 8 else "Microsoft.Subscriptions/subscriptions",
            "impactedValue": named[-1],
            "lastUpdated": ago(1),
            "recommendationTypeId": key,
            "shortDescription": {"problem": problem, "solution": solution},
            "extendedProperties": more,
            "resourceMetadata": {"resourceId": target},
            "suppressionIds": ["48b2ed7c-9d5f-4c6b-8f3a-1a0c4b8a6a11"] if dismissed else None,
        },
    }


def saving(key, target, problem, year, **more):
    return advice(
        key,
        target,
        problem,
        problem,
        annualSavingsAmount=str(year),
        savingsAmount=str(round(year / 12, 2)),
        savingsCurrency="GBP",
        **more,
    )


def retiring(key, target, service, day, **more):
    return advice(
        key,
        target,
        f"{service} is being retired",
        "Move to its replacement",
        category="HighAvailability",
        impact="High",
        recommendationControl="ServiceUpgradeAndRetirement",
        retirementDate=day,
        retirementFeatureName=service,
        **more,
    )


def server(name: str, *, system="Windows", group="rg-main", sub=LIVE, scale_set="", mode="AutomaticByPlatform") -> dict:
    config = "windowsConfiguration" if system == "Windows" else "linuxConfiguration"
    p = {
        "vmId": f"vm-{name}",
        "hardwareProfile": {"vmSize": "Standard_D2s_v5"},
        "provisioningState": "Succeeded",
        "storageProfile": {"osDisk": {"osType": system, "name": f"{name}-os"}},
        "osProfile": {"computerName": name, config: {"patchSettings": {"patchMode": mode}}},
        "timeCreated": ago(300),
    }
    if scale_set:
        p["virtualMachineScaleSet"] = {"id": rid("Microsoft.Compute/virtualMachineScaleSets", scale_set, group, sub)}
    # Azure writes a server's own ID with its group in capitals in this list.
    found = rid("Microsoft.Compute/virtualMachines", name, group.upper(), sub)
    return {
        "id": found,
        "name": name,
        "type": "Microsoft.Compute/virtualMachines",
        "location": "uksouth",
        "properties": p,
    }


def view(power="running", *, security=0, other=0, restart=False, checked=1.0, status="Succeeded") -> dict:
    out = {
        "computerName": "x",
        "osName": "Windows Server 2022 Datacenter",
        "osVersion": "10.0.20348",
        "statuses": [
            {"code": "ProvisioningState/succeeded", "level": "Info"},
            {"code": f"PowerState/{power}", "level": "Info", "displayStatus": f"VM {power}"},
        ],
    }
    if checked is not None:
        out["patchStatus"] = {
            "availablePatchSummary": {
                "status": status,
                "rebootPending": restart,
                "criticalAndSecurityPatchCount": security,
                "otherPatchCount": other,
                "startTime": ago(checked),
                "lastModifiedTime": ago(checked),
            },
            "lastPatchInstallationSummary": {"status": "Succeeded", "lastModifiedTime": ago(9)},
        }
    return out


def vault(name: str, *, group="rg-main", sub=LIVE, soft="Enabled", immutable="Disabled", newer=False) -> dict:
    kind = "Microsoft.DataProtection/BackupVaults" if newer else "Microsoft.RecoveryServices/vaults"
    settings = {"state": soft} if newer else {"softDeleteState": soft, "softDeleteRetentionPeriodInDays": 14}
    security = {"softDeleteSettings": settings, "immutabilitySettings": {"state": immutable}} if soft else {}
    return {
        "id": rid(kind, name, group, sub),
        "name": name,
        "type": kind,
        "location": "uksouth",
        "sku": {"name": "Standard"},
        "properties": {"provisioningState": "Succeeded", "securitySettings": security},
    }


def item(of: str, server_name: str, *, last="Completed", at=0.4, state="Protected", group="rg-main", sub=LIVE, **more):
    """A server in a Recovery Services vault. Azure writes the server's ID its own way here too."""
    return {
        "id": f"{of}/backupFabrics/Azure/protectionContainers/c;{server_name}/protectedItems/VM;{server_name}",
        "name": f"VM;iaasvmcontainerv2;{group};{server_name}",
        "properties": {
            "protectedItemType": "Microsoft.Compute/virtualMachines",
            "backupManagementType": "AzureIaasVM",
            "workloadType": "VM",
            "friendlyName": server_name,
            "virtualMachineId": rid("Microsoft.Compute/virtualMachines", server_name, group, sub),
            "sourceResourceId": rid("Microsoft.Compute/virtualMachines", server_name, group, sub),
            "protectionStatus": "Healthy",
            "protectionState": state,
            "healthStatus": "Passed",
            "lastBackupStatus": last,
            "lastBackupTime": ago(at) if at is not None else "0001-01-01T00:00:00Z",
            "lastRecoveryPoint": ago(at) if at is not None else None,
            "policyName": "Daily",
            **more,
        },
    }


def instance(of: str, name: str, *, state="ProtectionConfigured", kind="Microsoft.Compute/disks") -> dict:
    return {
        "id": f"{of}/backupInstances/{name}",
        "name": name,
        "type": "Microsoft.DataProtection/backupVaults/backupInstances",
        "properties": {
            "friendlyName": name,
            "dataSourceInfo": {"datasourceType": kind, "resourceID": rid(kind, name), "resourceName": name},
            "policyInfo": {"policyId": f"{of}/backupPolicies/disks"},
            "protectionStatus": {"status": state},
            "currentProtectionState": state,
        },
    }


def definition(role: str, name: str, actions, *, barred=(), data=(), custom=False, sub=LIVE) -> dict:
    return {
        "id": f"/subscriptions/{sub}/providers/Microsoft.Authorization/roleDefinitions/{role}",
        "name": role,
        "type": "Microsoft.Authorization/roleDefinitions",
        "properties": {
            "roleName": name,
            "type": "CustomRole" if custom else "BuiltInRole",
            "permissions": [
                {"actions": list(actions), "notActions": list(barred), "dataActions": list(data), "notDataActions": []}
            ],
        },
    }


ROLES = [
    definition(OWNER, "Owner", ["*"]),
    definition(
        CONTRIBUTOR,
        "Contributor",
        ["*"],
        barred=["Microsoft.Authorization/*/Delete", "Microsoft.Authorization/*/Write"],
    ),
    definition(READER, "Reader", ["*/read"]),
    definition(
        ACCESS_ADMIN,
        "User Access Administrator",
        ["*/read", "Microsoft.Authorization/*", "Microsoft.Support/*"],
    ),
    definition(
        VM_LOGIN,
        "Virtual Machine Administrator Login",
        ["Microsoft.Compute/virtualMachines/*/read"],
        data=["Microsoft.Compute/virtualMachines/loginAsAdmin/action"],
    ),
]


def assignment(who: str, role: str, *, sort="User", scope=f"/subscriptions/{LIVE}", condition=None) -> dict:
    found = f"{scope.rstrip('/')}/providers/Microsoft.Authorization/roleAssignments/{who}-{role[:8]}"
    return {
        "id": found,
        "name": found.rsplit("/", 1)[-1],
        "type": "Microsoft.Authorization/roleAssignments",
        "properties": {
            "roleDefinitionId": f"/subscriptions/{LIVE}/providers/Microsoft.Authorization/roleDefinitions/{role}",
            "principalId": who,
            "principalType": sort,
            "scope": scope,
            "condition": condition,
            "createdOn": ago(200),
        },
    }


def eligible(who: str, role: str, name: str, *, scope=f"/subscriptions/{LIVE}", ends=None) -> dict:
    p = assignment(who, role, scope=scope)["properties"]
    return {
        "id": f"{scope}/providers/Microsoft.Authorization/RoleEligibilityScheduleInstances/{who}-{role[:8]}",
        "name": f"{who}-{role[:8]}",
        "properties": {
            **p,
            "status": "Provisioned",
            "memberType": "Direct",
            "startDateTime": ago(100),
            "endDateTime": ends,
            "expandedProperties": {
                "scope": {"id": scope, "displayName": "Live", "type": "subscription"},
                "roleDefinition": {"id": p["roleDefinitionId"], "displayName": "Contributor", "type": "BuiltInRole"},
                "principal": {"id": who, "displayName": name, "type": "User"},
            },
        },
    }


def rule(priority: int, ports, *, access="Allow", source="*", protocol="Tcp", name="", to="*") -> dict:
    ports = [ports] if isinstance(ports, str) else list(ports)
    sources = [source] if isinstance(source, str) else list(source)
    p = {"priority": priority, "access": access, "direction": "Inbound", "protocol": protocol, "sourcePortRange": "*"}
    p |= {"destinationPortRange": ports[0]} if len(ports) == 1 else {"destinationPortRanges": ports}
    p |= {"sourceAddressPrefix": sources[0]} if len(sources) == 1 else {"sourceAddressPrefixes": sources}
    return {"name": name or f"rule-{priority}", "properties": {**p, "destinationAddressPrefix": to}}


DEFAULT_RULES = [
    rule(65000, "*", source="VirtualNetwork", protocol="*", to="VirtualNetwork"),
    rule(65001, "*", source="AzureLoadBalancer", protocol="*"),
    rule(65500, "*", access="Deny", protocol="*"),
]


def network_rules(name: str, rules, *, subnets=(), group="rg-net", sub=LIVE) -> dict:
    return {
        "id": rid("Microsoft.Network/networkSecurityGroups", name, group, sub),
        "name": name,
        "properties": {
            "securityRules": list(rules),
            "defaultSecurityRules": DEFAULT_RULES,
            "subnets": [{"id": subnet(s, sub)} for s in subnets],
        },
    }


def subnet(name: str, sub: str = LIVE) -> str:
    return rid("Microsoft.Network/virtualNetworks", "vnet", "rg-net", sub) + f"/subnets/{name}"


def connection(
    name: str, *, server_name="", ip="", rules="", in_subnet="servers", private="10.0.0.4", sub=LIVE
) -> dict:
    mine = rid("Microsoft.Network/networkInterfaces", name, "rg-net", sub)
    p = {"privateIPAddress": private, "primary": True, "subnet": {"id": subnet(in_subnet, sub)}}
    if ip:
        p["publicIPAddress"] = {"id": rid("Microsoft.Network/publicIPAddresses", ip, "rg-net", sub)}
    out = {"ipConfigurations": [{"id": f"{mine}/ipConfigurations/ipconfig1", "name": "ipconfig1", "properties": p}]}
    if server_name:
        out["virtualMachine"] = {"id": rid("Microsoft.Compute/virtualMachines", server_name, "rg-main", sub)}
    if rules:
        out["networkSecurityGroup"] = {"id": rid("Microsoft.Network/networkSecurityGroups", rules, "rg-net", sub)}
    return {"id": mine, "name": name, "location": "uksouth", "properties": out}


def address(name: str, ip: str | None, on: str = "", *, sku="Standard", sub=LIVE) -> dict:
    """``on`` is what it's attached to: ``networkInterfaces/nic-web`` or ``loadBalancers/lb``."""
    p = {"publicIPAllocationMethod": "Static", "publicIPAddressVersion": "IPv4"}
    if ip:
        p["ipAddress"] = ip
    if on:
        kind, owner = on.split("/")
        inner = "ipConfigurations/ipconfig1" if kind == "networkInterfaces" else "frontendIPConfigurations/front"
        p["ipConfiguration"] = {"id": rid(f"Microsoft.Network/{kind}", owner, "rg-net", sub) + f"/{inner}"}
    return {
        "id": rid("Microsoft.Network/publicIPAddresses", name, "rg-net", sub),
        "name": name,
        "location": "uksouth",
        "sku": {"name": sku, "tier": "Regional"},
        "properties": p,
    }


def assessment(key: str, title: str, target: str, code="Unhealthy") -> dict:
    return {
        "id": f"{target}/providers/Microsoft.Security/assessments/{key}",
        "name": key,
        "type": "Microsoft.Security/assessments",
        "properties": {
            "displayName": title,
            "status": {"code": code},
            "resourceDetails": {"Source": "Azure", "Id": target},
        },
    }


def about(key: str, title: str, severity: str, effort: str = "Low") -> dict:
    return {
        "id": f"/providers/Microsoft.Security/assessmentMetadata/{key}",
        "name": key,
        "properties": {"displayName": title, "severity": severity, "implementationEffort": effort},
    }


def score(current: float, most: float, sub: str = LIVE) -> dict:
    return {
        "id": f"/subscriptions/{sub}/providers/Microsoft.Security/secureScores/ascScore",
        "name": "ascScore",
        "properties": {
            "displayName": "ASC score",
            "score": {"max": most, "current": current, "percentage": round(current / most, 4)},
            "weight": 60,
        },
    }


def plan(name: str, on: bool) -> dict:
    return {"id": f"/x/{name}", "name": name, "properties": {"pricingTier": "Standard" if on else "Free"}}


def refused(message: str = "The client does not have authorization to perform action") -> tuple[int, dict]:
    return 403, {"error": {"code": "AuthorizationFailed", "message": message}}


def never_used(provider: str = "Microsoft.RecoveryServices") -> tuple[int, dict]:
    said = f"The subscription is not registered to use namespace '{provider}'."
    return 409, {"error": {"code": "MissingSubscriptionRegistration", "message": said}}


NO_SECURITY = (
    404,
    {"error": {"code": "Subscription Not Registered", "message": "Please register to Microsoft.Security"}},
)

# What each kind of list is called in ``Azure.put``.
LISTS = {
    "resources": "resources",
    "budgets": "providers/Microsoft.Consumption/budgets",
    "advice": "providers/Microsoft.Advisor/recommendations",
    "servers": "providers/Microsoft.Compute/virtualMachines",
    "vaults": "providers/Microsoft.RecoveryServices/vaults",
    "newer_vaults": "providers/Microsoft.DataProtection/backupVaults",
    "assignments": "providers/Microsoft.Authorization/roleAssignments",
    "definitions": "providers/Microsoft.Authorization/roleDefinitions",
    "eligible": "providers/Microsoft.Authorization/roleEligibilityScheduleInstances",
    "scores": "providers/Microsoft.Security/secureScores",
    "assessments": "providers/Microsoft.Security/assessments",
    "about": "providers/Microsoft.Security/assessmentMetadata",
    "plans": "providers/Microsoft.Security/pricings",
    "addresses": "providers/Microsoft.Network/publicIPAddresses",
    "rules": "providers/Microsoft.Network/networkSecurityGroups",
    "connections": "providers/Microsoft.Network/networkInterfaces",
}


class Azure:
    """What Azure answers, by address. A list, a single object, or ``(status, body)`` for a refusal."""

    def __init__(self, *subscriptions: dict, root: str = ROOT):
        self.root = root
        self.answers: dict[str, object] = {"/subscriptions": list(subscriptions)}
        self.asked: list[str] = []

    def put(self, sub: str = LIVE, **lists) -> Azure:
        for name, answer in lists.items():
            self.answers[f"/subscriptions/{sub}/{LISTS[name]}".lower()] = answer
        return self

    def backed_up(self, of: dict, items) -> Azure:
        self.answers[f"{of['id']}/backupProtectedItems".lower()] = items
        self.answers[f"{of['id']}/backupInstances".lower()] = items
        return self

    def look(self, of: dict, answer) -> Azure:
        self.answers[f"{of['id']}/instanceView".lower()] = answer
        return self

    def __call__(self, request):
        parts = urlsplit(request.url)
        path, query = unquote(parts.path), parse_qs(parts.query)
        self.asked.append(path)
        endpoint = endpoints.azure(path)
        assert request.method == "GET" and endpoint is not None, path
        assert request.headers["Authorization"].startswith("Bearer "), path
        assert query["api-version"] == [endpoint.versions[0]], path
        found = self.answers.get(path.lower(), [])
        if isinstance(found, tuple):
            return found[0], {}, json.dumps(found[1])
        if isinstance(found, dict):
            return 200, {}, json.dumps(found)
        start = int(query.get("$skiptoken", ["0"])[0])
        body: dict = {"value": found[start : start + PAGE]}
        if start + PAGE < len(found):
            # Azure's own casing, and its habit of writing the port in.
            again = f"{self.root}:443{parts.path.replace('/subscriptions/', '/Subscriptions/')}"
            body["nextLink"] = f"{again}?api-version={endpoint.versions[0]}&%24skiptoken={start + PAGE}"
        return 200, {}, json.dumps(body)

    def serve(self, rsps) -> None:
        rsps.add_callback(responses.GET, re.compile(re.escape(self.root) + "/.*"), callback=self)
        # What Microsoft publishes about a client's domain, for one known by its name rather than its directory ID.
        login = "https://login.microsoftonline.com"
        published = re.compile(re.escape(login) + r"/[^/]+/v2\.0/\.well-known/openid-configuration")
        rsps.get(published, json={"issuer": f"{login}/{DIRECTORY}/v2.0"})


def estate() -> Azure:
    """Two subscriptions with something of everything the reports look for."""
    web, sql, old, lone = server("web-1"), server("sql-1"), server("old-1"), server("lone-1", system="Linux")
    node = server("node_0", scale_set="farm")
    try_out = server("try-1", sub=TEST, group="rg-test")
    main, spare = vault("vault-main", immutable="Unlocked"), vault("vault-spare", soft="Disabled")
    newer = vault("vault-new", soft="AlwaysOn", newer=True)
    out = Azure(subscription(LIVE, "Live", managed_by=[PARTNER]), subscription(TEST, "Test and dev"))
    out.put(
        resources=[
            resource("Microsoft.Compute/virtualMachines", n) for n in ("web-1", "sql-1", "old-1", "lone-1", "node_0")
        ]
        + [
            resource("Microsoft.Storage/storageAccounts", "files", sku="Standard_LRS"),
            resource("Microsoft.Sql/servers/databases", "sql/sales", created=4),
        ],
        budgets=[
            budget("everything", 1000, 1180.5, forecast=1500),
            budget("web only", 200, 50, group="rg-main"),
            budget("one thing", 100, 5, filtered=True),
        ],
        advice=[
            saving("a1", old["id"], "Right-size or shutdown underutilized virtual machines", 960),
            saving("a2", f"/subscriptions/{LIVE}", "Buy a savings plan", 1800, term="P3Y"),
            saving("a3", f"/subscriptions/{LIVE}", "Buy virtual machine reserved instances", 1500, term="P1Y"),
            saving("a4", web["id"], "Delete unattached disks", 120, dismissed=True),
            retiring("a5", rid("Microsoft.Network/loadBalancers", "lb"), "Basic Load Balancer", "2027-03-31"),
            advice("a6", web["id"], "Turn on MFA", "Turn on MFA", category="Security"),
            advice("a7", web["id"], "Use zones", "Use zones", category="HighAvailability"),
        ],
        servers=[web, sql, old, lone, node],
        vaults=[main, spare],
        newer_vaults=[newer],
        definitions=ROLES,
        assignments=[
            assignment("u1", OWNER),
            assignment("u2", CONTRIBUTOR),
            assignment("u3", CONTRIBUTOR, scope=f"/subscriptions/{LIVE}/resourceGroups/rg-main"),
            assignment("gone-1", OWNER, sort="Unknown"),
            assignment("sg-azure", CONTRIBUTOR, sort="Group"),
            assignment("sp-officesentry", READER, sort="ServicePrincipal", scope="/"),
            assignment("u1", ACCESS_ADMIN, scope="/"),
            assignment("u1", VM_LOGIN, scope=web["id"]),
        ],
        eligible=[eligible("u1", CONTRIBUTOR, "Ann", scope=f"/subscriptions/{LIVE}", ends=ago(-60))],
        scores=[score(23.5, 47)],
        plans=[plan("VirtualMachines", True), plan("StorageAccounts", False), plan("KeyVaults", False)],
        assessments=[
            assessment("s1", "Management ports should be closed", web["id"]),
            assessment("s1", "Management ports should be closed", sql["id"]),
            assessment("s2", "Disks should be encrypted", old["id"]),
            assessment("s3", "MFA should be on", f"/subscriptions/{LIVE}", code="Healthy"),
        ],
        about=[
            about("s1", "Management ports should be closed", "High"),
            about("s2", "Disks should be encrypted", "Low", "High"),
        ],
        addresses=[
            address("ip-web", "20.1.1.1", "networkInterfaces/nic-web"),
            address("ip-sql", "20.1.1.2", "networkInterfaces/nic-sql"),
            address("ip-old", "20.1.1.3", "networkInterfaces/nic-old", sku="Basic"),
            address("ip-lone", "20.1.1.4", "networkInterfaces/nic-lone"),
            address("ip-lb", "20.1.1.5", "loadBalancers/lb"),
            address("ip-spare", None),
        ],
        rules=[
            network_rules("nsg-servers", [rule(100, ["443", "3389"]), rule(200, "1433")], subnets=["servers"]),
            network_rules("nsg-web", [rule(100, ["80", "443", "3389"], source="Internet")]),
            network_rules("nsg-sql", [rule(100, "1433", source="51.1.1.0/24"), rule(110, "443", source="0.0.0.0/0")]),
        ],
        connections=[
            connection("nic-web", server_name="web-1", ip="ip-web", rules="nsg-web"),
            connection("nic-sql", server_name="sql-1", ip="ip-sql", rules="nsg-sql"),
            connection("nic-old", server_name="old-1", ip="ip-old", in_subnet="open"),
            connection("nic-lone", server_name="lone-1", ip="ip-lone", in_subnet="open"),
        ],
    )
    out.look(web, view(security=3, other=2, restart=True)).look(sql, view()).look(lone, view(checked=None))
    out.look(old, view("deallocated", checked=40)).look(node, view()).look(try_out, view(other=4))
    out.backed_up(main, [item(main["id"], "web-1"), item(main["id"], "sql-1", last="Failed", at=3)])
    out.backed_up(spare, [item(spare["id"], "old-1", state="ProtectionStopped", at=90)])
    out.backed_up(newer, [instance(newer["id"], "disk-1")])
    out.put(
        TEST,
        servers=[try_out],
        vaults=never_used(),
        newer_vaults=never_used("Microsoft.DataProtection"),
        definitions=ROLES,
        assignments=[assignment("sp-officesentry", READER, sort="ServicePrincipal", scope="/")],
        scores=NO_SECURITY,
        plans=NO_SECURITY,
        assessments=NO_SECURITY,
        eligible=refused(),
    )
    return out


def switched_on(db, tenant_id: int, *, confirmed: bool = True, directory: str | None = DIRECTORY) -> None:
    """Azure on for a client, as if its role had been seen. ``directory`` becomes its ID here; None leaves it."""
    if directory:
        db.execute("UPDATE tenants SET tenant_ref = ? WHERE id = ?", (directory, tenant_id))
    db.execute(
        "INSERT INTO azure_access (tenant_id, on_at, on_by, confirmed_at, subscriptions, created_at)"
        " VALUES (?, ?, 'admin', ?, 2, ?)",
        (tenant_id, ago(1), ago(1) if confirmed else None, ago(1)),
    )


def everywhere(db) -> None:
    """Azure on for every client there is, for tests that open every report."""
    for t in db.execute("SELECT id FROM tenants").fetchall():
        switched_on(db, t["id"], directory=None)


def signed_in(tenant, connection):
    return GraphClient(
        lambda: "graph", session=requests.Session(), sleep=lambda s: None, resource_tokens=lambda r: lambda: f"for {r}"
    )


def collect(db, tenant_id: int, answers: Azure | None = None, only=azure.COLLECTORS) -> list[str]:
    """Collect the client's Azure from ``answers``, as the worker would. Returns how each run ended."""
    out = []
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        (answers or estate()).serve(rsps)
        for key in only:
            store.enqueue_run(db, tenant_id, key)
            out.append(execute_run(db, store.claim_next_run(db), signed_in, None))
    db.execute("DELETE FROM tasks WHERE kind = 'precompute' AND status = 'queued'")
    return out


def stored(db, tenant_id: int, collector: str, kind: str, items: list[tuple[str, dict]]) -> None:
    """A finished collection of something Azure's reports read beside Azure itself."""
    run = store.enqueue_run(db, tenant_id, collector)
    db.execute("UPDATE runs SET status = 'running' WHERE id = ?", (run,))
    store.add_objects(db, run, kind, items)
    store.finish_run(db, run, "succeeded")
