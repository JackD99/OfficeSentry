"""The recovery sheet: what an Administrator needs when Office Sentry itself can't be opened or trusted.

One PDF to print or keep in a password manager, from Settings -> Something's wrong. It names the apps to deactivate in
the MSP's own Entra and their certificates, what else to replace, and who to call at each client. No key, password,
webhook URL or token is on it. ``state`` says whether the one last saved still matches (``mark_saved``).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

from . import clouds, defender_app, mailer, sso, store
from .auditlog import addon
from .db import utcnow

SAVED_KEY = "recovery_sheet.saved"  # {"digest", "at", "by"}


@dataclass(frozen=True)
class App:
    """An app registration in the MSP's own Entra that Office Sentry signs in as."""

    name: str
    why: str  # what stops when it's deactivated
    client_id: str
    admin_centre: str
    thumbprint: str = ""  # "" for an app that signs in with a secret
    expires: str = ""


def apps(conn) -> list[App]:
    """Every app Office Sentry can sign in with, the ones that read clients first."""
    found = []
    for c in store.list_connections(conn, None):
        if not c["client_id"]:
            continue
        name, why = {
            store.AUDIT: (addon.AUDIT_NAME, "reads clients' audit logs"),
            store.DEFENDER: (defender_app.NAME, "reads clients' Defender for Endpoint"),
        }.get(c["kind"], (c["name"], "reads every client"))
        found.append(
            App(
                name,
                why,
                c["client_id"],
                clouds.get(c["cloud"]).admin_centre,
                c["thumbprint"],
                c["not_after"],
            )
        )
    s = sso.settings(conn)
    if s.get("sso_client_id"):
        found.append(
            App(
                s.get("sso_app_name") or sso.DEFAULT_NAME,
                "signs people in to Office Sentry",
                s["sso_client_id"],
                sso.cloud(s).admin_centre,
                s.get("sso_thumbprint") or "",
                s.get("sso_cert_not_after") or "",
            )
        )
    m = mailer.mail_settings(conn)
    if mailer.transport(m) == "graph" and m.get("graph_client_id"):
        certificate = mailer.graph_auth(m) == "certificate"
        found.append(
            App(
                "The mail app",
                "sends Office Sentry's email",
                m["graph_client_id"],
                mailer.graph_cloud(m).admin_centre,
                m.get("graph_thumbprint") or "" if certificate else "",
                m.get("graph_cert_not_after") or "" if certificate else "",
            )
        )
    return found


def clients(conn) -> list[dict]:
    """Every client, with who to tell: the contact from onboarding, else the first who gets its emails."""
    return [
        dict(r)
        for r in conn.execute(
            "SELECT t.name, t.tenant_ref, t.archived_at,"
            " COALESCE(NULLIF(o.contact_name, ''), c.name, '') AS contact_name,"
            " COALESCE(NULLIF(o.contact_email, ''), c.email, '') AS contact_email"
            " FROM tenants t LEFT JOIN onboarding o ON o.tenant_id = t.id"
            " LEFT JOIN contacts c ON c.id = (SELECT MIN(id) FROM contacts WHERE tenant_id = t.id)"
            " ORDER BY t.name COLLATE NOCASE"
        )
    ]


def also_replace(conn, cfg) -> list[str]:
    """What else a copied server gives away here, in words."""
    from . import alerts, autotask, outside_services

    m = mailer.mail_settings(conn)
    held = [
        "The encryption keys (secrets.json, and the worker's tenant-keys.json if there is one), made new on the new "
        "server",
        "Every staff password and two-step code",
    ]
    if mailer.transport(m) == "smtp" and m.get("smtp_password_enc"):
        held.append(f"The password for {m.get('smtp_user') or 'the mail account'} on {m.get('smtp_host')}")
    if mailer.transport(m) == "graph" and mailer.graph_auth(m) == "secret" and m.get("graph_secret_enc"):
        held.append("The mail app's client secret")
    if alerts.settings(conn)["alerts.url_enc"]:
        held.append("The Teams, Slack or other webhook alerts are posted to")
    if autotask.credentials_saved(autotask.settings(conn)):
        held.append("The Autotask API user")
    held += [c["service"].held for c in outside_services.connected(conn)]
    return [
        *held,
        "The monitoring token, if an uptime checker uses one",
        "The server's SSH keys, and the key to the backup storage",
        "Passwords for the hosting account, and any deploy key kept on the server",
    ]


def digest(conn, cfg) -> str:
    """Changes when anything on the sheet someone would act on does."""
    facts = [cfg.base_url, [asdict(a) for a in apps(conn)], clients(conn), also_replace(conn, cfg)]
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()


def saved(conn) -> dict | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (SAVED_KEY,)).fetchone()
    return json.loads(row["value"]) if row else None


def mark_saved(conn, cfg, by: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SAVED_KEY, json.dumps({"digest": digest(conn, cfg), "at": utcnow(), "by": by})),
    )


def state(conn, cfg) -> tuple[str, dict | None]:
    """("never" | "current" | "changed", who last saved one and when)."""
    last = saved(conn)
    if last is None:
        return "never", None
    return ("current" if last["digest"] == digest(conn, cfg) else "changed"), last
