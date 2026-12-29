"""The public demo's settings: what a visitor sees on Harbour IT's settings pages (web/public_demo.py lists them).

Everything here is made up. Each address is on a domain nobody can register, each secret is random and thrown
away with the night's data, and nothing says anything about the server the demo runs on. Alerts and tickets have
nowhere real to go, and the demo has no worker and no way out to the internet to send them with.
"""

from __future__ import annotations

import json
import secrets

from demo_world import iso

from officesentry import (
    alerts,
    autotask,
    client_settings,
    delivery,
    mailer,
    outside_services,
    permissions,
    roles,
    updates,
)
from officesentry.certs import generate_certificate
from officesentry.documentation import settings as documentation
from officesentry.documentation import sync
from officesentry.reports import defaults

DOMAIN = "harbourit.example"
MAIL_APP = "44444444-3333-4222-8111-000000000001"
MSP_TENANT = "44444444-3333-4222-8111-000000000002"


def _save(db, values: dict[str, str]) -> None:
    db.executemany(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        list(values.items()),
    )


def mail(db, vault) -> None:
    """Email goes out from the MSP's own mailbox, through its own mail app with a certificate."""
    cert = generate_certificate("Harbour IT mail")
    values = {
        "mail_transport": "graph",
        "msp_name": "Harbour IT",
        "graph_tenant": MSP_TENANT,
        "graph_client_id": MAIL_APP,
        "graph_sender": f"reports@{DOMAIN}",
        "graph_auth": "certificate",
        "graph_cloud": "global",
        "graph_cert_pem": cert.cert_pem,
        "graph_key_enc": vault.encrypt(cert.key_pem),
        "graph_thumbprint": cert.thumbprint,
        "graph_cert_not_after": cert.not_after.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "graph_scoped_at": iso(320),
        "graph_scoped_by": "sam.lead",
    }
    unknown = set(values) - set(mailer.SETTING_KEYS)
    if unknown:
        raise KeyError(f"mail settings the portal doesn't have: {sorted(unknown)}")
    _save(db, values)
    for name, who in (("Sam (service desk lead)", "sam"), ("Priya", "priya"), ("Service desk", "help")):
        delivery.add_contact(db, None, name, f"{who}@{DOMAIN}")


def support(db) -> None:
    """Who a client's people should contact, and a release check that found nothing newer."""
    _save(
        db,
        {
            "brand_support_name": "Harbour IT service desk",
            "brand_support_email": f"help@{DOMAIN}",
            "brand_support_phone": "0161 496 0000",
            updates.CHECKED_KEY: iso(0.3),
            updates.RELEASES_KEY: "[]",
        },
    )


def alerting(db, vault) -> None:
    alerts.save_settings(
        db,
        {
            "alerts.enabled": "1",
            "alerts.format": "teams",
            "alerts.min_severity": "high",
            "alerts.on_reports": "1",
            "alerts.url_enc": vault.encrypt(f"https://hooks.{DOMAIN}/{secrets.token_urlsafe(24)}"),
        },
    )


QUEUES = ["Service desk", "Security", "Projects", "Renewals"]


def tickets(db, vault, ids: dict[str, int]) -> None:
    """Autotask, connected, with most clients matched to a company and a few tickets made."""

    def listed(*labels: str, default: int = 0) -> list:
        return [[str(n + 1), label, n == default] for n, label in enumerate(labels)]

    values = {
        "autotask.enabled": "1",
        "autotask.username": f"officesentry@{DOMAIN}",
        "autotask.secret_enc": vault.encrypt(secrets.token_urlsafe(24)),
        "autotask.code_enc": vault.encrypt(secrets.token_urlsafe(24)),
        "autotask.zone_api": "https://autotask.example/",
        "autotask.zone_web": "https://autotask.example/",
        "autotask.checked_at": iso(3.2),
        "autotask.choices": json.dumps(
            {
                "queueID": listed(*QUEUES),
                "status": listed("New", "In progress", "Waiting client", "Complete"),
                "priority": listed("Critical", "High", "Medium", "Low", default=2),
                "ticketType": listed("Service request", "Incident", "Problem", "Alert", default=3),
                "source": listed("Email", "Phone", "Monitoring alert", default=2),
            }
        ),
        "autotask.queue": "2",
        "autotask.status": "1",
        "autotask.ticket_type": "4",
        "autotask.source": "3",
        "autotask.due_hours": "24",
        **{f"autotask.priority_{s}": str(n + 1) for n, s in enumerate(autotask.PRIORITY_SEVERITIES)},
    }
    autotask.save_settings(db, values)
    companies = {name: 30_100 + 7 * n for n, name in enumerate(ids)}
    db.executemany(
        "INSERT INTO autotask_company_list (company_id, name, company_type) VALUES (?, ?, 1)",
        [(0, "Harbour IT"), *((number, name) for name, number in companies.items())],
    )
    # The last two are new enough that nobody has matched them yet: the page suggests a company for each.
    for name, number in list(companies.items())[:-2]:
        autotask.set_company(db, ids[name], {"company_id": number, "name": name}, "sam.lead")
    found = db.execute(
        "SELECT f.tenant_id, t.name, f.subject, f.first_seen, f.resolved_at FROM findings f"
        " JOIN tenants t ON t.id = f.tenant_id WHERE f.severity IN ('critical', 'high') AND f.first_seen > ?"
        " GROUP BY f.tenant_id ORDER BY f.first_seen DESC LIMIT 8",
        (iso(60),),
    ).fetchall()
    db.executemany(
        "INSERT INTO autotask_tickets (tenant_id, event, title, company_id, payload, ticket_id, ticket_number,"
        " attempts, created_at, sent_at, resolved_at) VALUES (?, 'findings.new', ?, ?, '{}', ?, ?, 1, ?, ?, ?)",
        [
            (
                r["tenant_id"],
                f"{r['name']}: 1 new finding",
                companies[r["name"]],
                88_100 + n,
                f"T2026{88_100 + n:08d}",
                r["first_seen"],
                r["first_seen"],
                r["resolved_at"],
            )
            for n, r in enumerate(reversed(found))
        ],
    )


def records(db, vault, ids: dict[str, int]) -> None:
    """Hudu, connected, with a record kept for most clients. Somebody there has edited one of them."""
    address = f"https://docs.{DOMAIN}"
    outside_services.save_key(db, vault, "hudu", documentation.API_KEY, address, secrets.token_urlsafe(24))
    c = outside_services.connected(db)[0]
    _save(db, {outside_services.TOLD: json.dumps({"hudu": [c["address"], c["change"]]})})
    documentation.save(
        db,
        {
            "documentation.tool": "hudu",
            "documentation.address": address,
            "documentation.checked_at": iso(3.1),
            "documentation.type_id": "41",
            "documentation.install": secrets.token_hex(8),
        },
    )
    companies = {name: str(210 + 3 * n) for n, name in enumerate(ids)}
    documentation.keep_companies(db, [("201", "Harbour IT"), *((number, name) for name, number in companies.items())])
    # The last two are matched to nothing yet, and the two before them aren't switched on.
    for n, name in enumerate(list(ids)[:-2]):
        documentation.match(db, ids[name], {"company_id": companies[name], "name": name}, "sam.lead")
        if n >= len(ids) - 4:
            continue
        kept = {"record_id": str(900 + n), "record_url": f"{address}/a/record-{900 + n}", "seen": "demo"}
        sync.update(db, ids[name], on_at=iso(40), on_by="sam.lead", sent_at=iso(0.3), checked_at=iso(0), **kept)
        if n == 2:
            why = "Somebody edited its record in Hudu."
            sync.update(db, ids[name], stopped=sync.EDITED, problem=why, sent_at=iso(6.3))


VIEWS = {
    "devices": "hide=managed-devices/enrolled&sort=managed-devices/last-check-in:asc",
    "licences": "sort=accounts-to-review/cost-month:desc",
}


def roles_and_views(db) -> None:
    """A role of the MSP's own, and the views its team opens two reports with."""
    see = ("reports.identity", "reports.devices", "reports.people", "reports.security", "clients.compare")
    roles.create(
        db,
        "sam.lead",
        "Apprentice",
        "Shadows the service desk: looks things up, downloads nothing.",
        permissions.STAFF,
        permissions.GRANTED,
        see,
    )
    for report, view in VIEWS.items():
        if not defaults.store(db, report, view, "sam.lead"):
            raise ValueError(f"the default view for {report} changes nothing")


ALERTED = ("2 findings", "1 finding", "3 findings", "1 finding")


def team(db) -> None:
    """Everyone uses two-step sign-in, and last signed in when the activity log says."""
    db.execute(
        "UPDATE users SET totp_enabled_at = ?, last_login_at ="
        " (SELECT MAX(ts) FROM audit_log a WHERE a.username = users.username AND a.action = 'login')"
        " WHERE username IN (SELECT username FROM audit_log)",
        (iso(395),),
    )


def overrides(db, ids: dict[str, int]) -> None:
    """A few clients that don't follow the settings for all of them."""
    account_manager = {"name": "Alex, your account manager", "email": f"alex@{DOMAIN}", "phone": "0161 496 0012"}
    for name, key, value in (
        ("Contoso Legal LLP", client_settings.SUPPORT_KEY, json.dumps(account_manager)),
        ("Contoso Legal LLP", "retention.history_audit_years", "10"),
        ("Contoso Legal LLP", "alerts.min_severity", "medium"),
        ("Fabrikam Dental Group", "alerts.min_severity", "critical"),
        ("Wexmoor Wealth", "retention.keep_monthly", "36"),
    ):
        if name in ids:
            client_settings.save(db, ids[name], key, value, "sam.lead")
    db.execute("UPDATE client_settings SET updated_at = ?", (iso(47),))
    # Two client groups with settings of their own, so a client in both shows which one comes first.
    groups = dict(db.execute("SELECT name, id FROM tenant_groups").fetchall())
    for name, key, value in (
        ("Healthcare", "retention.history_audit_years", "10"),
        ("Managed+", "retention.history_audit_years", "8"),
        ("Managed+", "alerts.on_recovery", "1"),
    ):
        if name in groups:
            client_settings.save(db, client_settings.InGroup(groups[name]), key, value, "sam.lead")
    db.execute("UPDATE group_settings SET updated_at = ?", (iso(47),))


def activity(db, ids: dict[str, int]) -> None:
    """A few months of who did what, so the activity log reads like a team's."""
    names = list(ids)

    def client(n: int) -> int:
        return ids[names[n % len(names)]]

    rows = [
        (290, "sam.lead", "branding_updated", None, None),
        (288, "sam.lead", "email_settings_updated", None, "graph"),
        (270, "sam.lead", "user_created", None, "jordan.desk: First line"),
        (268, "sam.lead", "role_created", None, "Apprentice"),
        (96, "sam.lead", "retention_updated", None, None),
        (61, "alex.accounts", "prices_updated", None, None),
    ]
    if legal := ids.get("Contoso Legal LLP"):
        rows.append((47, "sam.lead", "client_setting_changed", legal, "Directory audit history: 10 years"))
    for week in range(12):
        day = 7 * week
        rows += [
            (day + 0.35, "sam.lead", "login", None, None),
            (day + 0.42, "priya.tech", "login", None, None),
            (day + 0.51, "priya.tech", "collect_requested", client(5 * week + 1), None),
            (day + 1.31, "jordan.desk", "login", None, None),
            (day + 1.4, "alex.accounts", "login", None, None),
            (day + 1.44, "alex.accounts", "report_downloaded", client(3 * week), "monthly review (PDF)"),
            (day + 2.4, "priya.tech", "finding_accepted", client(7 * week + 2), "Break-glass account, reviewed"),
            (day + 3.6, "sam.lead", "tenant_updated", client(4 * week + 3), None),
            (day + 5.1, None, "alert_sent", client(3 * week + 1), f"findings.new via teams, {ALERTED[week % 4]}"),
        ]
    db.executemany(
        "INSERT INTO audit_log (ts, username, action, tenant_id, detail) VALUES (?, ?, ?, ?, ?)",
        [(iso(days), who, action, tid, detail) for days, who, action, tid, detail in sorted(rows, reverse=True)],
    )


def fill(db, vault, ids: dict[str, int]) -> None:
    mail(db, vault)
    support(db)
    alerting(db, vault)
    tickets(db, vault, ids)
    records(db, vault, ids)
    roles_and_views(db)
    overrides(db, ids)
    db.execute("DELETE FROM audit_log")  # what making the demo did, all in the last minute
    activity(db, ids)
    team(db)
