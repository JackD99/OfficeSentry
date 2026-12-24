"""The demo's Azure: one client with a few things wrong and one whose Azure is well kept.

Used by ``demo_data.py``, which has Azure switched on for those two and leaves the others without it, as a real MSP's
clients would be. Every name is made up, and every address is one kept for documentation (RFC 5737).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from officesentry import store
from tests import azuredata as az

VM, DISK, IP, NIC = (
    "Microsoft.Compute/virtualMachines",
    "Microsoft.Compute/disks",
    "Microsoft.Network/publicIPAddresses",
    "Microsoft.Network/networkInterfaces",
)
STORAGE = "Microsoft.Storage/storageAccounts"
MONITOR = "749f88d5-cbae-40b8-bcfc-e573ddc772fa"
BACKUP = "5e467623-bb1f-42f4-a55d-6e525e11384b"
ROLES = [
    *az.ROLES,
    az.definition(MONITOR, "Monitoring Contributor", ["*/read", "Microsoft.Insights/*"]),
    az.definition(BACKUP, "Backup Contributor", ["Microsoft.RecoveryServices/*", "*/read"]),
]


def _day(ahead: int) -> str:
    return (datetime.now(UTC) + timedelta(days=ahead)).date().isoformat()


def _resources(sub: str, rows) -> list[dict]:
    return [az.resource(kind, name, group=group, sub=sub, created=made) for kind, name, group, made in rows]


def busy(ids: dict[str, str]) -> az.Azure:
    """Two subscriptions: a budget nearly gone, a server open to the internet, one never backed up, and a leaver
    who still has a role. ``ids`` are the client's own people by the part they play."""
    names = ["app-01", "sql-01", "file-01", "web-01", "rds-01", "print-01"]
    servers = [az.server(n, group="rg-servers") for n in names]
    app, sql, files, web, rds, printer = servers
    dev = az.server("dev-01", group="rg-dev", sub=az.TEST, mode="AutomaticByOS")
    main, old = az.vault("rsv-backup", group="rg-backup"), az.vault("rsv-old", group="rg-backup", soft="Disabled")
    out = az.Azure(az.subscription(az.LIVE, "Production"), az.subscription(az.TEST, "Development"))
    live = f"/subscriptions/{az.LIVE}"
    out.put(
        resources=_resources(
            az.LIVE,
            [(VM, n, "rg-servers", 700 - 60 * i) for i, n in enumerate(names)]
            + [(DISK, f"{n}-os", "rg-servers", 700 - 60 * i) for i, n in enumerate(names)]
            + [(NIC, f"{n}-nic", "rg-servers", 700 - 60 * i) for i, n in enumerate(names)]
            + [
                (DISK, "old-data", "rg-servers", 900),
                (IP, "web-01-ip", "rg-network", 400),
                (IP, "rds-01-ip", "rg-network", 350),
                (IP, "vpn-ip", "rg-network", 710),
                ("Microsoft.Network/virtualNetworks", "vnet-main", "rg-network", 720),
                ("Microsoft.Network/virtualNetworkGateways", "vpn-office", "rg-network", 710),
                ("Microsoft.Network/networkSecurityGroups", "nsg-servers", "rg-network", 720),
                ("Microsoft.Network/networkSecurityGroups", "nsg-rds", "rg-network", 350),
                (STORAGE, "scans", "rg-storage", 600),
                (STORAGE, "archive", "rg-storage", 500),
                ("Microsoft.KeyVault/vaults", "kv-main", "rg-security", 640),
                ("Microsoft.Web/sites", "bookings", "rg-web", 21),
                ("Microsoft.Web/serverFarms", "plan-bookings", "rg-web", 21),
                ("Microsoft.RecoveryServices/vaults", "rsv-backup", "rg-backup", 690),
                ("Microsoft.RecoveryServices/vaults", "rsv-old", "rg-backup", 890),
            ],
        ),
        budgets=[
            az.budget("Production monthly", 1400, 1283.4, forecast=1655),
            az.budget("Servers", 900, 702.15, group="rg-servers"),
        ],
        advice=[
            az.saving("s1", files["id"], "Right-size or shut down servers that are barely used", 1104),
            az.saving(
                "s2", az.rid(DISK, "old-data", "rg-servers"), "Delete disks that aren't attached to anything", 216
            ),
            az.saving("s3", live, "Buy reserved servers to save over pay as you go", 2380, term="P1Y"),
            az.saving("s4", live, "Buy a savings plan", 2105, term="P3Y"),
            az.retiring("r1", az.rid(IP, "vpn-ip", "rg-network"), "VPN Gateway: Basic public IP addresses", _day(52)),
            az.retiring("r2", az.rid(STORAGE, "archive", "rg-storage"), "TLS 1.0 and 1.1 for storage", _day(140)),
        ],
        servers=servers,
        vaults=[main, old],
        newer_vaults=az.never_used("Microsoft.DataProtection"),
        definitions=ROLES,
        assignments=[
            az.assignment(ids["admin"], az.OWNER),
            az.assignment(ids["admin"], az.ACCESS_ADMIN, scope="/"),
            az.assignment(ids["second"], az.OWNER),
            az.assignment(ids["tech"], az.CONTRIBUTOR),
            az.assignment(ids["leaver"], az.CONTRIBUTOR, scope=f"{live}/resourceGroups/rg-servers"),
            az.assignment(ids["guest"], az.CONTRIBUTOR, scope=f"{live}/resourceGroups/rg-web"),
            az.assignment("0c8d1f6e-6a0f-4a54-9d7c-3c1f2f0e7a55", az.CONTRIBUTOR, sort="Unknown"),
            az.assignment(ids["tech"], BACKUP, scope=f"{live}/resourceGroups/rg-backup"),
            az.assignment("our-app", az.READER, sort="ServicePrincipal", scope="/"),
        ],
        eligible=[],
        scores=[az.score(21, 54)],
        plans=[
            az.plan(n, n == "VirtualMachines")
            for n in ("VirtualMachines", "StorageAccounts", "KeyVaults", "AppServices")
        ],
        assessments=[
            az.assessment("d1", "Management ports should be closed on your virtual machines", rds["id"]),
            az.assessment("d2", "Machines should have a vulnerability assessment solution", app["id"]),
            az.assessment("d2", "Machines should have a vulnerability assessment solution", sql["id"]),
            az.assessment("d2", "Machines should have a vulnerability assessment solution", printer["id"]),
            az.assessment("d3", "Azure Backup should be enabled for virtual machines", printer["id"]),
            az.assessment(
                "d4", "Storage accounts should restrict network access", az.rid(STORAGE, "scans", "rg-storage")
            ),
            az.assessment("d5", "Subscriptions should have a contact email address for security issues", live),
        ],
        about=[
            az.about("d1", "Management ports", "High"),
            az.about("d2", "Vulnerability assessment", "Medium"),
            az.about("d3", "Azure Backup", "Low"),
            az.about("d4", "Storage accounts", "Medium", "Moderate"),
            az.about("d5", "Contact email", "Low"),
        ],
        addresses=[
            az.address("web-01-ip", "203.0.113.20", "networkInterfaces/web-01-nic"),
            az.address("rds-01-ip", "203.0.113.24", "networkInterfaces/rds-01-nic"),
            az.address("vpn-ip", "203.0.113.4", "virtualNetworkGateways/vpn-office", sku="Basic"),
        ],
        rules=[
            az.network_rules("nsg-servers", [az.rule(100, ["80", "443"])], subnets=["servers"]),
            az.network_rules(
                "nsg-rds", [az.rule(100, "443"), az.rule(110, "3389", name="Remote access")], subnets=["rds"]
            ),
        ],
        connections=[
            az.connection("web-01-nic", server_name="web-01", ip="web-01-ip"),
            az.connection("rds-01-nic", server_name="rds-01", ip="rds-01-ip", in_subnet="rds"),
        ],
    )
    out.look(app, az.view()).look(sql, az.view(security=2, other=1)).look(files, az.view(other=3))
    out.look(web, az.view()).look(rds, az.view(security=5, restart=True)).look(printer, az.view(checked=None))
    out.backed_up(
        main,
        [
            az.item(main["id"], "sql-01", group="rg-servers", last="Failed", at=3),
            *(az.item(main["id"], n, group="rg-servers") for n in ("app-01", "file-01", "web-01")),
        ],
    )
    out.backed_up(old, [az.item(old["id"], "rds-01", group="rg-servers", state="ProtectionStopped", at=120)])
    out.put(
        az.TEST,
        resources=_resources(az.TEST, [(VM, "dev-01", "rg-dev", 160), (DISK, "dev-01-os", "rg-dev", 160)]),
        servers=[dev],
        vaults=az.never_used(),
        newer_vaults=az.never_used("Microsoft.DataProtection"),
        definitions=ROLES,
        assignments=[az.assignment(ids["tech"], az.OWNER, scope=f"/subscriptions/{az.TEST}")],
        eligible=[],
        scores=az.NO_SECURITY,
        plans=az.NO_SECURITY,
        assessments=az.NO_SECURITY,
    )
    return out.look(dev, az.view("deallocated", other=6))


def tidy(ids: dict[str, str]) -> az.Azure:
    """One subscription, backed up, up to date, inside its budget, with nothing open but the website."""
    names = ["cases-01", "docs-01"]
    servers = [az.server(n, group="rg-practice") for n in names]
    vault = az.vault("rsv-practice", group="rg-practice", soft="AlwaysON", immutable="Locked")
    out = az.Azure(az.subscription(az.LIVE, "Practice systems"))
    out.put(
        resources=_resources(
            az.LIVE,
            [(VM, n, "rg-practice", 420) for n in names]
            + [(DISK, f"{n}-os", "rg-practice", 420) for n in names]
            + [
                (NIC, "cases-01-nic", "rg-practice", 420),
                (IP, "cases-01-ip", "rg-practice", 420),
                ("Microsoft.Network/networkSecurityGroups", "nsg-practice", "rg-practice", 420),
                ("Microsoft.RecoveryServices/vaults", "rsv-practice", "rg-practice", 419),
                ("Microsoft.KeyVault/vaults", "kv-practice", "rg-practice", 300),
            ],
        ),
        budgets=[az.budget("Monthly", 600, 341.75, forecast=495)],
        servers=servers,
        vaults=[vault],
        newer_vaults=az.never_used("Microsoft.DataProtection"),
        definitions=ROLES,
        assignments=[
            az.assignment(ids["admin"], az.OWNER),
            az.assignment("our-app", az.READER, sort="ServicePrincipal", scope="/"),
        ],
        eligible=[],
        scores=[az.score(41, 50)],
        plans=[az.plan(n, True) for n in ("VirtualMachines", "StorageAccounts", "KeyVaults")],
        assessments=[
            az.assessment("d5", "Subscriptions should have a contact email address", f"/subscriptions/{az.LIVE}")
        ],
        about=[az.about("d5", "Contact email", "Low")],
        addresses=[az.address("cases-01-ip", "198.51.100.12", "networkInterfaces/cases-01-nic")],
        rules=[az.network_rules("nsg-practice", [az.rule(100, "443")], subnets=["servers"])],
        connections=[az.connection("cases-01-nic", server_name="cases-01", ip="cases-01-ip")],
    )
    for s in servers:
        out.look(s, az.view())
    return out.backed_up(vault, [az.item(vault["id"], n, group="rg-practice") for n in names])


def _people(db, tenant_id: int) -> dict[str, str]:
    """The client's own people for each part in its Azure."""
    run = store.latest_run(db, tenant_id, "users")
    users = sorted(store.run_objects(db, run["id"], "user"), key=lambda u: u["_id"])
    staff = [u["_id"] for u in users if u.get("accountEnabled") and u.get("userType") != "Guest"]
    guests = [u["_id"] for u in users if u.get("accountEnabled") and u.get("userType") == "Guest"]
    left = [u["_id"] for u in users if u.get("accountEnabled") is False and u.get("userType") != "Guest"]
    return {
        "admin": staff[0],
        "second": staff[1],
        "tech": staff[2],
        "guest": (guests or staff)[-1],
        "leaver": (left or staff)[0],
    }


def fill(db, clients: dict[int, object]) -> None:
    """Switch Azure on for each client in ``clients`` and collect what its maker (``busy``, ``tidy``) answers."""
    for tenant_id, make in clients.items():
        az.switched_on(db, tenant_id, directory=None)
        ended = az.collect(db, tenant_id, make(_people(db, tenant_id)))
        if ended != ["succeeded", "succeeded"]:
            raise RuntimeError(f"The demo's Azure collections for client {tenant_id} ended {ended}")
        subscriptions = store.latest_run(db, tenant_id, "azure_estate")
        db.execute(
            "UPDATE azure_access SET subscriptions = ? WHERE tenant_id = ?",
            (len(store.run_objects(db, subscriptions["id"], "azure_subscription")), tenant_id),
        )
