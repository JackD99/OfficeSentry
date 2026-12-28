"""A year of Intune changes, and the accounts and Cloud PCs beside it, for the demo clients. Read by the real collector
from a stand-in for Microsoft, once somebody has ticked that each client has been told."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import responses

from officesentry import extra_data, store
from officesentry.graph import GraphClient
from officesentry.snapshot import TenantSnapshot
from officesentry.worker import execute_run
from tests import adminlogsdata as ms
from tests import auditdata

ON_DEVICES = (
    *("syncDevice", "syncDevice", "syncDevice", "rebootNow", "remoteLock", "locateDevice", "resetPasscode"),
    *("rotateBitLockerKeys", "rotateLocalAdminPassword", "setDeviceName", "retire", "wipe", "Delete"),
)
# How many days ago, the kind of thing, its name, what was done, Intune's category for it, and what changed.
POLICIES = (
    (
        4,
        "windows10CompliancePolicy",
        "Windows PCs",
        "Patch",
        "Compliance",
        [("PasswordMinimumLength", "10", "8")],
    ),
    (31, "iosCompliancePolicy", "iPhones and iPads", "Patch", "Compliance", [("OsMinimumVersion", "17.0", "18.0")]),
    (118, "windows10CompliancePolicy", "Windows PCs", "Create", "Compliance", [("BitLockerEnabled", "", "True")]),
    (
        9,
        "windows10GeneralConfiguration",
        "Office computers",
        "Patch",
        "DeviceConfiguration",
        [("CameraBlocked", "", "")],
    ),
    (52, "windowsWifiConfiguration", "Office Wi-Fi", "Patch", "DeviceConfiguration", [("PreSharedKey", "", "")]),
    (77, "DeviceManagementConfigurationPolicy", "OneDrive settings", "Create", "DeviceConfiguration", []),
    (16, "DeviceManagementIntent", "Firewall for laptops", "Patch", "DeviceIntent", [("FirewallEnabled", "", "")]),
    (12, "DeviceConfigurationAssignment", "Office PCs", "Create", "DeviceConfiguration", []),
    (6, "MobileApp", "7-Zip", "Create", "Application", []),
    (6, "MobileAppAssignment", "7-Zip", "Create", "Application", []),
    (40, "MobileApp", "Adobe Acrobat Reader", "Patch", "Application", [("DisplayVersion", "", "")]),
    (63, "MobileApp", "Zoom Workplace", "Delete", "Application", []),
    (21, "DeviceManagementScript", "Map network drives", "Patch", "DeviceConfiguration", [("ScriptContent", "", "")]),
    (90, "WindowsUpdateForBusinessConfiguration", "Pilot ring", "Create", "SoftwareUpdates", []),
    (45, "iosManagedAppProtection", "Work apps on phones", "Patch", "Application", [("PinRequired", "", "")]),
    (28, "WindowsAutopilotDeploymentProfile", "New laptops", "Patch", "Enrollment", [("DeviceNameTemplate", "", "")]),
    (70, "RoleAssignment", "Helpdesk operators", "Create", "Role", []),
    (150, "ApplePushNotificationCertificate", "Apple push certificate", "Patch", "Enrollment", []),
)
APPS = ("Slack", "Zoom", "Dropbox Business")


def _at(now: datetime, rng: random.Random, days: float) -> str:
    day = now - timedelta(days=days)
    return f"{min(day.replace(hour=rng.randint(8, 17), minute=rng.randint(0, 59)), now):%Y-%m-%dT%H:%M:%SZ}"


def intune(devices: list[str], admins: list[str], now: datetime, rng: random.Random) -> list[dict]:
    who = [ms.person(a) for a in admins]
    found = [
        ms.record(
            f"device-{n}", f"{did} ManagedDevice", rng.choice(devices), at=_at(now, rng, rng.uniform(1, 300)),
            who=rng.choice(who), operation="Delete" if did == "Delete" else "Action",
        )
        for n, did in enumerate(ON_DEVICES * 3)
        if devices
    ]  # fmt: skip
    found += [
        ms.policy(
            f"policy-{n}", kind, name, operation, category, at=_at(now, rng, days), changed=changed,
            who=ms.app("Datto RMM") if kind == "MobileApp" and days == 40 else rng.choice(who),
        )
        for n, (days, kind, name, operation, category, changed) in enumerate(POLICIES)
    ]  # fmt: skip
    if devices:
        found.append(ms.record("refused", "wipe ManagedDevice", devices[0], at=_at(now, rng, 14), result="Failure"))
    return found


def accounts(people: list[str], now: datetime, rng: random.Random) -> list[dict]:
    found = []
    for n, who in enumerate(rng.sample(people, k=min(9, len(people)))):
        app, at = APPS[n % len(APPS)], _at(now, rng, rng.uniform(1, 27))
        if n < 5:
            found.append(ms.account(f"made-{n}", "create", who, at=at, app=app))
        elif n < 7:
            found.append(
                ms.account(f"no-{n}", "create", who, at=at, app=app, status="failure", code="DuplicateTargetEntries")
            )
        else:
            found.append(
                ms.account(f"out-{n}", "other", who, at=at, app=app, status="skipped", skip="NotEffectivelyEntitled")
            )
    domain = people[0].split("@")[1] if people else "example.com"
    return found + [
        ms.account(f"gone-{n}", "disable", f"{who}@{domain}", at=_at(now, rng, 3 + 8 * n), app=APPS[n])
        for n, who in enumerate(("former.colleague", "summer.intern"))
    ]


def cloud_pcs(names: list[str], admins: list[str], now: datetime, rng: random.Random) -> list[dict]:
    if not names:
        return []
    cloud = {"resource": "CloudPC", "category": "CloudPC", "component": "CloudPC"}
    return [
        *(
            ms.record(f"cpc-{n}", f"{did} CloudPC", names[n % len(names)], at=_at(now, rng, 5 + 17 * n), **cloud,
                      who=ms.person(admins[0]))
            for n, did in enumerate(("Reprovision", "Resize", "Reboot", "Restore"))
        ),
        ms.policy(
            "cpc-plan", "CloudPcProvisioningPolicy", "Office Cloud PCs", at=_at(now, rng, 33), category="CloudPC",
            changed=[("ImageDisplayName", "", "")], who=ms.person(admins[0]),
        ),
    ]  # fmt: skip


def tell(db, ids: list[int], now: datetime | None = None) -> None:
    """Tick that each client has been told of everything, a week ago: what the add-on finds is only kept from then."""
    told = f"{(now or datetime.now(UTC)) - timedelta(days=8):%Y-%m-%dT%H:%M:%SZ}"
    for tenant_id in ids:
        if extra_data.not_told(db, tenant_id):
            extra_data.told(db, tenant_id, [i.key for i in extra_data.offered(db, tenant_id)], "demo")
            db.execute(
                "UPDATE extra_data_told SET told_at = ? WHERE tenant_id = ? AND stopped_at IS NULL", (told, tenant_id)
            )


def from_addon(day: datetime, back: int, sp, ex, host: str, sites: list, admin: str, staff: list[str]) -> tuple:
    """The admin changes in one day of the add-on's feed: SharePoint's records and Exchange's. ``sp`` and ``ex`` make
    one (``demo_data.audit_records``)."""
    at, site, other = day + timedelta(hours=9 + back), sites[0][0], sites[-1][0]
    who, group = staff[back % len(staff)], "<Group>Members</Group>"
    params = auditdata._params

    def on(operation: str, target: str, by: str = admin, **settings) -> dict:
        return ex(at, operation, by, ObjectId=target, Parameters=params(Identity=target, **settings))

    system = "NT AUTHORITY\\SYSTEM (Microsoft.Exchange.Management)"
    files = {
        6: [sp(at, "SiteCollectionCreated", admin, "summer-party", ""), sp(at, "ListCreated", admin, site, "")],
        5: [sp(at, "AddedToGroup", admin, site, "", TargetUserOrGroupName=who, EventData=group)],
        4: [sp(at, "AccessRequestCreated", who, other, ""), sp(at, "SharingInvitationBlocked", who, site, "Plan.docx")],
        3: [sp(at, "WebMembersCanShareModified", admin, other, ""), sp(at, "ListItemRecycled", who, site, "Old row")],
        2: [sp(at, "FileVersionsAllRecycled", who, site, "Price list.xlsx"), sp(at, "SiteDeleted", admin, other, "")],
        1: [sp(at, "UnmanagedSyncClientBlocked", who, site, ""), sp(at, "DeviceAccessPolicyChanged", admin, site, "")],
    }  # fmt: skip
    domain = admin.split("@")[1]
    mail = {
        6: [on("New-Mailbox", f"projects@{domain}", Shared="True"), on("Set-CASMailbox", who, PopEnabled="True")],
        5: [on("Set-Mailbox", who, LitigationHoldEnabled="False"), on("Set-MailContact", "Courier", MailTip="x")],
        4: [on("Add-DistributionGroupMember", f"all.staff@{domain}", Member=who), on("Clear-MobileDevice", who)],
        3: [
            on("Set-HostedContentFilterPolicy", "Default", HighConfidenceSpamAction="Quarantine", BulkThreshold="6"),
            on("New-TenantAllowBlockListItems", "", ListType="Sender", Allow="True", Entries="ap@supplier.example"),
        ],
        2: [
            on("Set-OutboundConnector", "Scanner relay", Enabled="True", RequireTls="False"),
            on("Add-RoleGroupMember", "Organization Management", Member=who),
            on("Set-MailboxAutoReplyConfiguration", who, AutoReplyState="Enabled"),
        ],
        1: [
            on("Set-RemoteDomain", "Default", AutoForwardEnabled="True"),
            on("Set-OrganizationConfig", domain, RejectDirectSend="False"),
            ex(at, "Set-Mailbox", system, UserType=4, ObjectId=who, Parameters=params(MaxSendSize="35 MB")),
        ],
    }  # fmt: skip
    return files.get(back, []), mail.get(back, [])


def fill(db, ids: list[int], now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    tell(db, ids, now)
    for tenant_id in ids:
        tenant = store.get_tenant(db, tenant_id)
        rng = random.Random(f"{tenant['name']} admin logs")  # noqa: S311 (demo data)
        snap = TenantSnapshot(db, tenant)
        people = sorted(
            u["userPrincipalName"]
            for u in snap.objects("users", "user") or []
            if u.get("accountEnabled") and u.get("userType") == "Member"
        )
        admins = sorted({a for a in people if a.split("@")[0] in ("ann", "admin", "it.support")}) or people[:2]
        devices = sorted({n for d in snap.objects("devices", "managed_device") or [] if (n := d.get("deviceName"))})
        pcs = sorted({n for p in snap.objects("cloud_pcs", "cloud_pc") or [] if (n := p.get("name"))})
        with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
            microsoft = ms.Microsoft(add=mock.add_callback)
            microsoft.logs[ms.INTUNE] = intune(devices, admins, now, rng)
            microsoft.logs[ms.PROVISIONING] = accounts(people, now, rng)
            microsoft.logs[ms.CLOUD_PCS] = cloud_pcs(pcs, admins, now, rng)
            for path in (ms.INTUNE, ms.CLOUD_PCS):
                if not (devices if path == ms.INTUNE else pcs):
                    microsoft.answers[path] = (400, ms.refused("BadRequest", "Not applicable to target tenant."))
            run = store.enqueue_run(db, tenant_id, "admin_logs")
            row = db.execute("SELECT * FROM runs WHERE id = ?", (run,)).fetchone()
            status = execute_run(db, row, lambda conn, t: GraphClient(lambda: "token"), None)
        if status != "succeeded":
            raise RuntimeError(f"The demo's admin logs for {tenant['name']} ended {status}")
