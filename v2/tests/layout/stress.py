"""Data that stresses page layouts, added to the demo site from scripts/screenshots.py.

* A client with a very long name, people with long names and long sign-in addresses, every display name
  longer (``seed_tenant(mark=...)``), and Conditional Access policies with long names that include and
  exclude sixteen admin roles, several groups and people: the long lists in a cell that once pushed the
  Conditional Access table off the screen.
* A tenant group, a report plan, a month-end recommendation, a staff account and a client contact, all with
  long names, so the pages that list them get long text too.
* A client user who sees only the stress client, so the client's own pages get the same data.
* The audit log add-on switched on for the stress client, with three days of its file and mailbox records
  (``audit_addon()``), so the add-on's pages and report are checked too.
* Azure switched on for the stress client (``azure()``), so its three reports are checked with long names too.
* Registries' answers about its domain names (``domain_names()``), one of them as long as a name can be.
* Hudu connected (``documentation()``), with a record of every part for the stress client that somebody edited, and an
  old one still to empty, so its settings page and the client's page show everything they can.

Empty states come from the demo's client still being onboarded (no data yet) and from ``empty_site()``: a new
install with an admin and nothing else.
"""

from __future__ import annotations

import copy
import json
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

from werkzeug.security import generate_password_hash

NAME = "Harrington, Okonkwo-Fitzgerald & Vanderbilt-Lindqvist Chartered Accountants (Northern Region) LLP"
CLIENT_USER = "stress.client"
STAFF_USER = "alexandra.konstantinopoulou-whitfield@harbourit-managedservices.example"
# Added to every person's, group's, device's, mailbox's and site's display name (tests/seed.mark_names).
MARK = "(Audit & Tax, Manchester)"

# Long, but names a real client could have: a sign-in address runs to about 65 characters.
TENANT = dict(
    name=NAME,
    base="harrington-fitzgerald-accountants",
    tld="example",
    staff=64,
    mfa=(0.35, 0.38),
    inactive=9,
    score=(18.0, 21.5),
    storage=(0.93, 0.98),
    sites="dental",
    forwards=3,
    people={
        "ann": "Anastasia Wolfe-Bergerdorff",
        "bob": "Bartholomew Fitzwilliam-Okonkwo",
        "carl": "Carlos de la Fuente-Vanderbilt",
        "carol": "Carolina Konstantinopoulou",
        "erin": "Erin Ní Fhaoláin-Ó Súilleabháin",
        "eve": "Evangeline Abernathy-Ravenscroft",
        "dan": "Daniel Lindqvist-Featherstonehaugh",
        "mallory": "Mallory Oyelaran-Thistlethwaite",
    },
)

# The admin roles a careful tenant's policies name: the fixture's own role ids first, so its role
# assignments still resolve.
ROLES = [
    ("role-ga", "Global Administrator"),
    ("role-exch", "Exchange Administrator"),
    ("role-security", "Security Administrator"),
    ("role-sharepoint", "SharePoint Administrator"),
    ("role-ca", "Conditional Access Administrator"),
    ("role-apps", "Application Administrator"),
    ("role-cloudapps", "Cloud Application Administrator"),
    ("role-password", "Password Administrator"),
    ("role-privauth", "Privileged Authentication Administrator"),
    ("role-privrole", "Privileged Role Administrator"),
    ("role-helpdesk", "Helpdesk Administrator"),
    ("role-users", "User Administrator"),
    ("role-billing", "Billing Administrator"),
    ("role-teams", "Teams Administrator"),
    ("role-intune", "Intune Administrator"),
    ("role-authadmin", "Authentication Administrator"),
]
ROLE_IDS = [rid for rid, _ in ROLES]
GROUPS = ["grp-breakglass", "grp-exclude-device-compliance", "grp-service-accounts", "grp-travellers"]
PEOPLE = ["bg", "u1", "u2", "u3", "u4", "u5", "u6"]


def _policy(n: int, name: str, users: dict, *, state="enabled", grant=("mfa",), operator="OR", **conditions) -> dict:
    return {
        "id": f"stress-ca{n}",
        "displayName": f"CA{n:03d} — {name}",
        "state": state,
        "conditions": {
            "users": users,
            "applications": conditions.pop("applications", {"includeApplications": ["All"]}),
            "clientAppTypes": conditions.pop("clientAppTypes", ["all"]),
            **conditions,
        },
        "grantControls": {"operator": operator, "builtInControls": list(grant)},
    }


def policies() -> list[dict]:
    """Eleven policies like a real tenant's, several naming every admin role."""
    everyone_but_admins = {
        "includeUsers": ["All"],
        "excludeUsers": ["bg"],
        "excludeGroups": GROUPS[:2],
        "excludeRoles": ROLE_IDS,
    }
    admins = {"includeRoles": ROLE_IDS, "excludeUsers": ["bg"]}
    return [
        _policy(1, "Admins: Require Phishing-Resistant MFA", admins),
        _policy(2, "All Users: Require MFA", everyone_but_admins),
        _policy(
            3,
            "Block Legacy Authentication",
            {"includeUsers": ["All"], "excludeUsers": ["bg"]},
            grant=("block",),
            clientAppTypes=["exchangeActiveSync", "other"],
        ),
        _policy(
            4,
            "All Users: Require Compliant or Hybrid-Joined Device",
            {"includeUsers": ["All"], "excludeUsers": PEOPLE, "excludeGroups": GROUPS},
            grant=("compliantDevice", "domainJoinedDevice"),
            platforms={"includePlatforms": ["windows", "macOS", "iOS", "android"]},
        ),
        _policy(
            5,
            "Block Sign-ins from Countries Outside the United Kingdom and the European Economic Area",
            {"includeUsers": ["All"], "excludeUsers": ["bg"], "excludeGroups": GROUPS[3:]},
            grant=("block",),
            locations={"includeLocations": ["All"], "excludeLocations": ["loc-uk", "loc-eea", "loc-office"]},
        ),
        _policy(
            6,
            "Require MFA for Azure Management",
            {"includeUsers": ["All"], "excludeUsers": ["bg"]},
            applications={"includeApplications": ["797f4846-ba00-4fd7-ba43-dac1f8f63013"]},
        ),
        _policy(7, "Admins: No Persistent Browser, 8h Sign-In Frequency", admins),
        _policy(8, "All Users: 8h Sign-In Frequency", everyone_but_admins),
        _policy(
            9,
            "Require MFA for Device Registration",
            {"includeUsers": ["All"], "excludeUsers": ["bg"]},
            applications={"includeUserActions": ["urn:user:registerdevice"]},
        ),
        _policy(
            10,
            "Insider Risk: Step-Up MFA (P2)",
            {"includeUsers": ["All"], "excludeUsers": ["bg"], "excludeRoles": ROLE_IDS},
            state="enabledForReportingButNotEnforced",
            userRiskLevels=["high", "medium"],
        ),
        _policy(
            11,
            "High Sign-In Risk: Block (P2)",
            {"includeUsers": ["All"], "excludeUsers": ["bg"], "excludeRoles": ROLE_IDS},
            state="disabled",
            grant=("block",),
            signInRiskLevels=["high"],
        ),
    ]


def add(db, ids: list[int]) -> dict:
    """Add the stress data to the demo site's database. ``ids`` are the demo's tenant ids (showcase first,
    the one being onboarded last). Returns {"tenant": id, "client_password": ...}."""
    import demo_bills
    import demo_data
    import demo_renewals
    import demo_seats
    import demo_year_plan
    import screenshots

    from officesentry import client_portal, delivery, month_end, roles, share_links, tenant_groups
    from officesentry.db import utcnow
    from tests import graphdata

    now = datetime.now(UTC)
    connection = db.execute("SELECT id FROM app_connections ORDER BY id LIMIT 1").fetchone()[0]
    definitions = [{"id": rid, "displayName": n, "isBuiltIn": True, "templateId": rid} for rid, n in ROLES]
    with demo_data.Swapped({graphdata: {"ROLE_DEFINITIONS": definitions}}):
        tenant = demo_data.add_tenant(db, connection, TENANT, now, mark=MARK, ca=policies())
    demo_seats.fill(db, [tenant])
    demo_bills.fill(db, [tenant])
    demo_renewals.fill(db, tenant)
    demo_year_plan.fill(db, tenant)
    screenshots.add_email(db, tenant)
    delivery.add_contact(
        db, tenant, "Practice and Finance Director (Audit, Tax & Advisory)", "finance.director.northern@" + _domain()
    )

    db.execute(
        "INSERT INTO own_app_signs (tenant_id, client_id, kind, subject, detail, first_seen, last_seen)"
        " VALUES (?1, ?2, 'secret', ?4, ?5, ?3, ?3)",
        (
            tenant,
            graphdata.OUR_APP,
            utcnow(),
            "8f1c2d3e-4b5a-6789-90ab-cdef01234567",
            json.dumps({"place": "client", "name": "Northern Mutual security operations centre (temporary access)"}),
        ),
    )

    group = tenant_groups.create(
        db,
        {
            "name": "Professional services: accountancy, legal and financial advisers (North West and Yorkshire)",
            "category": "Sector and region",
            "description": "Partnerships that hold client money, so insurers ask about MFA, devices and email.",
        },
        "demo",
    )
    tenant_groups.set_members(db, group, [tenant, ids[0]])

    plan = month_end.save_plan(
        db,
        {
            "name": "Monthly security and licensing review for Managed+ clients, sent once approved after the call",
            "reports": ["review", "evidence", "data:conditional-access", "data:licence-rightsizing"],
            "include_xlsx": 1,
            "day_of_month": 2,
            "hour": 8,
            "timezone": "Europe/London",
            "subject": "{client}: Monthly Security & Licensing Review, {month}",
            "message": "Your monthly review is attached. Give us a call if anything needs a hand.",
            "mode": "approval",
            "delivery": "email",
            "bcc_team": 1,
        },
        "demo",
    )
    month_end.apply_plan(db, month_end.get_plan(db, plan), [tenant, ids[0]], "demo", "Europe/London", now)
    month_end.add_action(
        db,
        tenant,
        "Move the remaining fourteen partners and their assistants to phishing-resistant sign-in "
        "(FIDO2 security keys or Windows Hello for Business) before the insurance renewal in January",
        "The cyber insurer's proposal form now asks whether every account with access to client money signs "
        "in with phishing-resistant MFA; today only the IT administrators do.",
        "demo",
    )

    role = roles.by_key(db, "second_line")
    db.execute(
        "INSERT INTO users (username, password_hash, role, role_id, all_tenants, created_at) VALUES (?, ?, ?, ?, 1, ?)",
        (STAFF_USER, generate_password_hash(secrets.token_urlsafe(32)), role.column, role.id, utcnow()),
    )
    password = secrets.token_urlsafe(12)
    uid = db.execute(
        "INSERT INTO users (username, password_hash, role, all_tenants, created_at) VALUES (?, ?, 'client', 0, ?)",
        (CLIENT_USER, generate_password_hash(password), utcnow()),
    ).lastrowid
    db.execute("INSERT INTO user_tenants (user_id, tenant_id) VALUES (?, ?)", (uid, tenant))
    # Links for auditors are off until an admin turns them on.
    share_links.switch(db, True, "demo")
    # Include the wide Conditional Access report used by the client layout sweep.
    client_portal.save(db, client_portal.EVERYTHING, "layout", tenant_id=tenant)
    return {"tenant": tenant, "client_password": password}


def audit_addon(db, vault, tenant: int) -> None:
    """Switch the audit log add-on on for ``tenant`` and collect three days of its records, with the stress
    client's long sign-in addresses and site in place of the sample's."""
    from tests import auditdata

    now = datetime.now(UTC).replace(second=0, microsecond=0)
    auditdata.addon_on(db, vault, [tenant], started_at=auditdata.iso(now - timedelta(days=3)))
    batches = {}
    for kind, records in (
        ("Audit.SharePoint", auditdata.sharepoint_records),
        ("Audit.Exchange", auditdata.exchange_records),
    ):
        batches[kind] = []
        for hours in (50, 26, 3):
            at = (now - timedelta(hours=hours)).replace(tzinfo=None)
            text = json.dumps(records(at)).replace("contoso.com", _domain()).replace("contoso", TENANT["base"])
            rows = json.loads(text)
            for row in rows:  # each batch's records are new ones
                row["Id"] = f"{row['Id'][:8]}{hours:04d}{row['Id'][12:]}"
            batches[kind].append((at + timedelta(minutes=20), rows))
    status, _ = auditdata.collect(db, tenant, batches, now)
    assert status == "succeeded", f"the stress client's audit records weren't collected ({status})"


def azure(db, tenant: int) -> None:
    """Switch Azure on for ``tenant``, with the demo's busier Azure and the stress client's own people in it."""
    from scripts import demo_azure

    demo_azure.fill(db, {tenant: demo_azure.busy})


def domain_names(db, tenant: int) -> None:
    """Registries' answers about ``tenant``'s domain names, with a name and a registrar as long as they can be."""
    from tests import domaindata as dd

    longest = f"{'northern-mutual-managed-services-' * 2}{'x' * 5}.example"
    registrar = "Northern Mutual Internet Domain Name Registration and Brand Protection Services International Limited"
    extended = {"ends": 350, "status": ("auto renew period",), "registrar": registrar}
    rows = {
        longest: dd.row(longest, servers=("ns1", "ns2", "ns3", "ns4"), **extended),
        "stress.example": dd.row("stress.example", ends=12),
        "gone.example": dd.gone("gone.example"),
    }
    dd.store_rows(db, tenant, rows)


def documentation(db, vault, tenant: int) -> None:
    """Hudu connected, with the stress client's record stopped, its company renamed and an old record left behind."""
    from officesentry import outside_services, store
    from officesentry.db import transaction, utcnow
    from officesentry.documentation import content, settings, sync

    address = "https://documentation.harbourit-managedservices.example"
    outside_services.save_key(db, vault, "hudu", settings.API_KEY, address, secrets.token_urlsafe(24))
    settings.save(
        db,
        {
            "documentation.tool": "hudu",
            "documentation.address": address,
            "documentation.checked_at": utcnow(),
            "documentation.type_id": "41",
            "documentation.parts": ",".join(content.PARTS),
            "documentation.problem": "Hudu refused the API key (HTTP 401). Check it's still active, what it may do, "
            "and whether it only works from certain IP addresses.",
        },
    )
    old, new = {"company_id": "11", "name": f"{NAME} (old)"}, {"company_id": "12", "name": NAME}
    settings.keep_companies(db, [("11", old["name"]), ("12", f"{NAME}, formerly Harrington & Co")])
    record = {"record_url": f"{address}/a/record", "seen": "x", "sent_at": utcnow(), "checked_at": utcnow()}
    t = store.get_tenant(db, tenant)
    settings.match(db, tenant, old, STAFF_USER)
    sync.switch_on(db, t, STAFF_USER)
    sync.update(db, tenant, record_id="501", **record)
    sync.set_company(db, t, new, STAFF_USER)
    why = "Somebody added to its record in Hudu (“Engineer’s notes about the northern offices”, “Next review”)."
    sync.update(db, tenant, record_id="502", stopped=sync.OTHERS, problem=why, **record)
    with transaction(db):
        db.execute("UPDATE documentation_leftovers SET problem = ?, retry_at = NULL", (f"{why} It was left as it is.",))


def backups(db, cfg) -> None:
    """A backup made by the worker, and cloud storage with a long name connected a moment ago, so that the Backups
    page is full and the page behind the button in the alert about it opens."""
    from officesentry import backup_copies, cloud_backups, tenant_keys
    from officesentry.crypto import Vault

    own = copy.copy(cfg)
    own.is_worker, own.tenant_keys_file = True, cfg.data_dir.parent / "worker" / tenant_keys.FILE_NAME
    tenant_keys.write_file(own.tenant_keys_file, [tenant_keys.new_key()])
    vault = Vault(cfg.encryption_keys, tenant_keys.read(own))
    tenant_keys.seal_everything(db, vault)
    backup_copies.make(db, own, "nightly")
    storage = {
        "provider": "b2",
        "endpoint": "https://s3.eu-central-003.backblazeb2.com",
        "region": "eu-central-003",
        "bucket": "northern-mutual-managed-services-office-sentry-backups",
        "key_id": "0031234567890ab0000000001",
        "recovery_public": cloud_backups.new_identity()[1],
    }
    cloud_backups.save(db, vault, storage, secrets.token_urlsafe(30), "demo")
    cloud_backups.notice(db, own, cloud_backups.destination(db))
    _widest_copies(db)


def _widest_copies(db) -> None:
    """Copies whose every column on the Backups page is at its widest, so that Restore after them has the least
    room: locked in the cloud as well as here, unusually small, tested, with a long release and many clients."""
    from officesentry import backup_copies, cloud_backups
    from officesentry.schedule import iso

    told, now = backup_copies.published(db), datetime.now(UTC)
    first = told["copies"][0]
    first["small"] = True
    wide = {"release": "2.10.10.dev10", "clients": 1250, "bytes": 1_023_400_000}
    until = iso(now + cloud_backups.LOCKED)
    older = [
        first | wide | {"name": f"officesentry-older-{n}.db.gz", "made_at": iso(now - timedelta(days=n))}
        for n in range(1, 4)
    ]
    told["copies"] += older[:1]
    told["cloud"]["copies"] = [{**c, "until": until} for c in (first, *older)]
    told["cloud"]["test"] = {"ok": True, "at": iso(now), "name": older[0]["name"]}
    db.execute("UPDATE settings SET value = ? WHERE key = ?", (json.dumps(told), backup_copies.PUBLISHED))


def restore(db, cfg) -> None:
    """What the worker says about the backup before it's restored, and after one was: many people and long names."""
    from officesentry import backup_copies, carry_over, restoring, tasks
    from officesentry.db import utcnow

    copy_made = backup_copies.published(db)["copies"][0]
    others = [NAME, "Contoso Dental Group", "Fabrikam Legal", "Northwind Logistics", "Tailspin Architects"]
    regained = [
        {"username": STAFF_USER, "admin": True, "clients": others, "more": 12, "on": [], "portal": []},
        {"username": f"second.{STAFF_USER}", "admin": False, "clients": others, "more": 4, "on": others, "portal": []},
        {"username": CLIENT_USER, "admin": False, "clients": [], "more": 0, "on": [], "portal": [NAME]},
    ]
    found = {
        "clients": 5,
        "lost": [
            f"1 client added: {NAME}",
            f"2 accounts added: {STAFF_USER} and {CLIENT_USER}",
            "14 changes to settings",
        ],
        "deleted": [{"id": n, "name": name} for n, name in enumerate(others, 900)],
        "regained": regained,
        "regained_broke_in": regained[:1],
        "resets": False,
    }
    name = copy_made["name"]
    looked = restoring.look_into(db, name, carry_over.LOST, "demo")
    db.execute(
        "UPDATE tasks SET status = 'succeeded', finished_at = ?, result = ? WHERE id = ?",
        (utcnow(), json.dumps(found), looked),
    )
    assert tasks.latest(db, restoring.look_key(name))["status"] == "succeeded"
    said = {
        "disabled": [STAFF_USER, CLIENT_USER],
        "regained": regained,
        "came_back": [{"client": NAME, "people": [STAFF_USER, CLIENT_USER]}, {"client": others[1], "people": []}],
        "kept_longer": [f"{NAME}: findings and changes, 7 years instead of 13 months"],
        "was_shorter": ["Activity log: 2 years instead of 1 year"],
    }
    when = {"asked_at": utcnow(), "started_at": utcnow(), "finished_at": utcnow(), "made_at": copy_made["made_at"]}
    done = {"id": "layout", "state": restoring.DONE, "why": carry_over.LOST, "by": "demo", "name": name}
    (cfg.data_dir / restoring.FILE).write_text(json.dumps(done | when | {"said": said}), encoding="utf-8")


def assistants(db) -> None:
    """AI assistants turned on for every client, with a connection the team shares and one of the staff member's
    own, each named as long as a name may be, so the list of connections and a connection's page are tried at
    their widest."""
    from officesentry.api import assistants as choice
    from officesentry.api import connections, tokens

    admin = db.execute("SELECT * FROM users WHERE role = 'admin' ORDER BY id LIMIT 1").fetchone()
    staff = db.execute("SELECT * FROM users WHERE username = ?", (STAFF_USER,)).fetchone()
    tokens.switch(db, True, admin["username"])
    choice._save(db, choice.SETTING, choice.ALLOWED)
    tokens.switch_assistants(db, True, admin["username"])
    name = "Assistant for the whole service desk and the out-of-hours escalation team"
    connections.create(db, admin, name[: tokens.NAME_MAX], 365, connections.AREAS, [], every_client=True)
    tokens.create(db, staff, name[: tokens.NAME_MAX], 365, purpose=tokens.ASSISTANT)
    db.commit()


def _domain() -> str:
    return f"{TENANT['base']}.{TENANT['tld']}"


def empty_site(data_dir: Path):
    """A new install: migrated, one admin, nothing else. Returns (config, admin password)."""
    from officesentry.config import load_config
    from officesentry.db import connect, migrate, utcnow

    cfg = load_config(data_dir=data_dir, secure_cookies=False, require_mfa="off")
    db = connect(cfg.db_path)
    try:
        migrate(db)
        password = secrets.token_urlsafe(12)
        db.execute(
            "INSERT INTO users (username, password_hash, role, all_tenants, created_at) VALUES (?, ?, 'admin', 1, ?)",
            ("demo", generate_password_hash(password), utcnow()),
        )
    finally:
        db.close()
    return cfg, password
