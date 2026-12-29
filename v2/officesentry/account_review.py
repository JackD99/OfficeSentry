"""After an account may have been broken into: what it did in the last 30 days, and what it left that goes on working
once the account is disabled (Settings → Something's wrong). From the activity log and what is still there now."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from . import delivery, share_links, sso
from .api import tokens
from .db import audit, transaction
from .desks import DESKS
from .sso import NO_PASSWORD
from .text import plural
from .times import ISO

DAYS = 30


@dataclass(frozen=True)
class Left:
    """One thing the account made or changed that is still there: what it is, and the page that undoes it."""

    kind: str
    name: str
    at: str
    endpoint: str
    args: dict = field(default_factory=dict)
    tenant_id: int | None = None


# Settings with one page each: the last time the account changed one is listed, to be checked there. Every action
# here is written by the page named (tests/test_account_review.py checks the pages exist).
SETTINGS = {
    "alert_settings_updated": ("Where alerts go", "alerts.settings"),
    "alert_address_changed": ("Security alert address", "alerts.settings"),
    "email_settings_updated": ("How email is sent", "email.settings"),
    "mail_certificate_created": ("How email is sent", "email.settings"),
    "api_turned_on": ("API", "api_pages.settings"),
    "api_assistants_turned_on": ("AI assistants", "assistant_pages.settings"),
    "assistants_client_allowed": ("AI assistants", "assistant_pages.settings"),
    "assistants_new_clients_allowed": ("AI assistants", "assistant_pages.settings"),
    # One it made goes with its other tokens when the account is secured; one of somebody else's that it let read
    # more is still there, reading more.
    "assistant_team_connection_widened": ("AI assistants: what a team connection reads", "assistant_pages.settings"),
    "share_links_turned_on": ("Auditor links", "share.settings"),
    "staff_sign_in_changed": ("Microsoft sign-in", "sso.settings_page"),
    "sign_in_app_saved": ("Microsoft sign-in", "sso.settings_page"),
    "sign_in_app_created": ("Microsoft sign-in", "sso.settings_page"),
    "sign_in_certificate_switched": ("Microsoft sign-in", "sso.settings_page"),
    "role_created": ("Roles", "roles.index"),
    "role_updated": ("Roles", "roles.index"),
    "backup_schedule_updated": ("Backup schedule", "backups.index"),
    "backup_cloud_connected": ("Where backups go", "backups.index"),
    "backup_cloud_changed": ("Where backups go", "backups.index"),
    "backup_cloud_disconnected": ("Where backups go", "backups.index"),
    "backup_cloud_stopped": ("Where backups go", "backups.index"),
    "backup_cloud_log_on": ("Copy of the activity log", "backups.index"),
    "backup_cloud_log_off": ("Copy of the activity log", "backups.index"),
    "backup_recovery_key_changed": ("Recovery key for cloud backups", "backups.index"),
    "data_collection_changed": ("Data collection", "data_collection.settings"),
    "connection_created": ("App connections", "admin.connections"),
    "connection_client_id_set": ("App connections", "admin.connections"),
    "certificate_switched": ("App connections", "admin.connections"),
    "health_token_created": ("Monitoring token", "system.status"),
    "report_plan_created": ("Report plans", "reporting.plans"),
    "report_plan_saved": ("Report plans", "reporting.plans"),
    "autotask_settings_updated": ("Autotask", "autotask.settings"),
    # Until 2.12, every client's match in one entry (since then, _MATCHES).
    "autotask_companies_mapped": ("Where clients' tickets go in Autotask", "autotask.settings"),
    "connectwise_settings_updated": ("ConnectWise PSA", "connectwise.settings"),
    "halopsa_settings_updated": ("HaloPSA", "halopsa.settings"),
    "hudu_settings_saved": ("Hudu", "documentation.settings"),
    "itglue_settings_saved": ("IT Glue", "documentation.settings"),
    "documentation_parts_updated": ("Hudu and IT Glue", "documentation.settings"),
    "group_setting_changed": ("A client group's settings", "groups.index"),
    "group_setting_cleared": ("A client group's settings", "groups.index"),
    "group_settings_order_changed": ("Which client group comes first", "groups.index"),
    "tenant_group_updated": ("Who is in a client group", "groups.index"),
    "tenant_group_deleted": ("A client group it deleted", "groups.index"),
    "documentation_leftover_dismissed": ("Hudu and IT Glue", "documentation.settings"),
}
_PEOPLE = {
    "user_created": "Account it made",
    "user_updated": "Account it changed",
    "user_access_changed": "Account it changed",
    "user_password_reset": "Account it set a password for",
    "user_two_step_reset": "Account it reset two-step sign-in for",
}
# Settings that are one client's, or every client's when the log row names none: (label, client's page, everyone's or
# None where there are only clients' own).
_CLIENTS = {
    "client_portal_changed": ("What clients see", "client_portal.client", "client_portal.settings"),
    "email_schedule_updated": ("Scheduled emails", "email.tenant_emails", "email.overview"),
    "report_stationery_changed": ("Report covers and wording", "stationery.client", "stationery.settings"),
    "retention_shortened": ("Data retention", "client_overrides.page", "retention.settings"),
    "client_setting_changed": ("A client's own settings", "client_overrides.page", None),
    "extra_data_on": ("Extra detail kept for a client", "extra_data.client", None),
    "documentation_on": ("Its record in Hudu or IT Glue", "documentation.client", None),
    "documentation_off": ("Its record in Hudu or IT Glue", "documentation.client", None),
    "documentation_decided": ("Its record in Hudu or IT Glue", "documentation.client", None),
    "documentation_matched": ("Its record in Hudu or IT Glue", "documentation.client", None),
    "client_setup_not_needed": ("What it doesn't need set up", "tenant_admin.manage", None),
    "client_setting_cleared": ("A client's own settings", "client_overrides.page", None),
    "tenant_groups_changed": ("Which groups a client is in", "tenant_admin.manage", None),
}
# The company one client's tickets go to, in each PSA: (label, the page with every client on it, at that client).
_MATCHES = {f"{d.key}_company_matched": (f"Where its tickets go in {d.name}", d.endpoint) for d in DESKS}


def since(now: datetime | None = None) -> str:
    return ((now or datetime.now(UTC)) - timedelta(days=DAYS)).strftime(ISO)


def _rows(conn, username: str, after: str, actions) -> list:
    return conn.execute(
        "SELECT action, tenant_id, detail, ts FROM audit_log WHERE username = ? COLLATE NOCASE AND ts >= ?"
        f" AND action IN ({','.join('?' * len(actions))}) ORDER BY id DESC",
        (username, after, *actions),
    ).fetchall()


def _people(conn, username: str, after: str) -> list[Left]:
    """Accounts it made or changed that still exist, each once, as made if it made it."""
    now = {u["username"].lower(): u for u in conn.execute("SELECT id, username FROM users")}
    found: dict[int, Left] = {}
    for r in _rows(conn, username, after, _PEOPLE):
        # "sam (Administrator)" or "sam: role=…": a username has no space or colon in it.
        user = now.get((r["detail"] or "").split(" ")[0].rstrip(":").lower())
        if user is None or user["username"].lower() == username.lower():
            continue
        if user["id"] not in found or r["action"] == "user_created":
            found[user["id"]] = Left(
                _PEOPLE[r["action"]], user["username"], r["ts"], "admin.edit_user", {"user_id": user["id"]}
            )
    return list(found.values())


def _emails_page(tenant_id: int | None) -> tuple[str, dict]:
    return ("email.tenant_emails", {"tenant_id": tenant_id}) if tenant_id else ("email.overview", {})


def _emails(conn, username: str, after: str) -> list[Left]:
    """People added to emails, scheduled emails and alert emails: each sends data out until it is removed."""
    page = _emails_page
    found = []
    seen = set()
    for r in _rows(conn, username, after, ("contact_added",)):
        there = conn.execute(
            "SELECT id FROM contacts WHERE email = ? AND tenant_id IS ?", (r["detail"], r["tenant_id"])
        ).fetchone()
        if there and there["id"] not in seen:
            seen.add(there["id"])
            found.append(Left("Email contact it added", r["detail"], r["ts"], *page(r["tenant_id"]), r["tenant_id"]))
    for table, kind in (("email_schedules", "Scheduled email it made"), ("email_alerts", "Alert email it made")):
        for r in conn.execute(
            f"SELECT * FROM {table} WHERE created_by = ? COLLATE NOCASE AND created_at >= ? AND enabled = 1"
            " ORDER BY id DESC",
            (username, after),
        ):
            what = {"report": "Reports", "digest": "Summary of every client"}.get(
                r["kind"] if table == "email_schedules" else "", "New findings"
            )
            found.append(Left(kind, what, r["created_at"], *page(r["tenant_id"]), r["tenant_id"]))
    return found


def _addressed(conn, username: str) -> list[Left]:
    """Its own address among the contacts, whoever added it and whenever: emails go on being sent there."""
    user = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    return [
        Left("Address still on emails", c["email"], c["created_at"], *_emails_page(c["tenant_id"]), c["tenant_id"])
        for c in (delivery.contacts_of(conn, user) if user else ())
    ]


def _settings(conn, username: str, after: str) -> list[Left]:
    found: dict[tuple, Left] = {}
    for r in _rows(conn, username, after, (*SETTINGS, *_CLIENTS, *_MATCHES)):
        tenant_id, args = None, {}
        if r["action"] in SETTINGS:
            label, endpoint = SETTINGS[r["action"]]
        else:
            tenant_id = r["tenant_id"]
            if tenant_id and not conn.execute("SELECT 1 FROM tenants WHERE id = ?", (tenant_id,)).fetchone():
                continue
            if r["action"] in _MATCHES:
                label, page = _MATCHES[r["action"]]
                endpoint, args = page if tenant_id else None, {"_anchor": f"client-{tenant_id}"}
            else:
                label, one, every = _CLIENTS[r["action"]]
                endpoint, args = one if tenant_id else every, {"tenant_id": tenant_id} if tenant_id else {}
            if endpoint is None:  # the client has been deleted since
                continue
        found.setdefault((label, tenant_id), Left("Setting it changed", label, r["ts"], endpoint, args, tenant_id))
    return list(found.values())


def _links(conn, username: str, after: str) -> list[Left]:
    """Auditor links it made that still work: each opens a client's evidence to whoever has it."""
    return [
        Left("Auditor link it made", f"{x.title} for {x.name}", x.created_at, "share.settings", {}, x.tenant_id)
        for x in share_links.everyone(conn)
        if x.active and x.created_by.lower() == username.lower() and x.created_at >= after
    ]


def _microsoft(conn, username: str, after: str) -> list[Left]:
    """The Microsoft account it connected and still signs in with: enabled again, the account opens to it."""
    user = conn.execute("SELECT id, entra_oid, entra_upn FROM users WHERE username = ?", (username,)).fetchone()
    rows = _rows(conn, username, after, ("microsoft_connected",))
    if user is None or not user["entra_oid"] or not rows:
        return []
    page = ("admin.edit_user", {"user_id": user["id"]})
    return [Left("Microsoft account it connected", user["entra_upn"] or "", rows[0]["ts"], *page)]


def left_behind(conn, username: str, after: str) -> list[Left]:
    return (
        _microsoft(conn, username, after)
        + _links(conn, username, after)
        + _people(conn, username, after)
        + _emails(conn, username, after)
        + _addressed(conn, username)
        + _settings(conn, username, after)
    )


def downloads(conn, username: str, after: str) -> list:
    """(client name or None, files) it downloaded, most first."""
    return conn.execute(
        "SELECT t.name, COUNT(*) AS files FROM audit_log a LEFT JOIN tenants t ON t.id = a.tenant_id"
        " WHERE a.username = ? COLLATE NOCASE AND a.ts >= ? AND a.action LIKE '%\\_downloaded' ESCAPE '\\'"
        " GROUP BY t.id ORDER BY files DESC, t.name",
        (username, after),
    ).fetchall()


def addresses(conn, username: str, after: str) -> list:
    """(address, first and last seen) it signed in from, newest first."""
    return conn.execute(
        "SELECT ip, MIN(ts) AS first, MAX(ts) AS last, COUNT(*) AS times FROM audit_log"
        " WHERE username = ? COLLATE NOCASE AND ts >= ? AND action = 'login' AND ip IS NOT NULL"
        " GROUP BY ip ORDER BY last DESC LIMIT 20",
        (username, after),
    ).fetchall()


def secure(conn, actor: str, user) -> dict[str, int]:
    """Disable an account and end everything it can get in or give out with: browsers, API tokens, auditor links, the
    password and two-step sign-in, which whoever got in may know or have replaced, and a Microsoft account connected
    to it, which may be theirs. An account that only ever signed in with Microsoft keeps that. Its history and settings
    stay.
    Letting the person back in is setting a new password and enabling the account."""
    with transaction(conn):
        browsers = conn.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],)).rowcount
        revoked = tokens.revoke_all(conn, user["id"], actor, "account secured")
        # They already stop while their maker is disabled; revoked, they don't start again when the person is back.
        links = share_links.revoke_every(conn, actor, made_by=user["id"])
        sso.unlink(conn, user["id"])  # before the password goes: without one it's the only way in, and stays
        conn.execute(
            "UPDATE users SET disabled = 1, password_hash = ?, totp_secret_enc = NULL, totp_pending_enc = NULL,"
            " totp_enabled_at = NULL, totp_last_step = NULL, session_version = session_version + 1 WHERE id = ?",
            (NO_PASSWORD, user["id"]),
        )
        conn.execute("DELETE FROM user_recovery_codes WHERE user_id = ?", (user["id"],))
        audit(
            conn,
            actor,
            "user_secured",
            detail=f"{user['username']}: {plural(browsers, 'browser')} signed out, {plural(revoked, 'API token')}"
            f" and {plural(links, 'auditor link')} revoked",
        )
    return {"browsers": browsers, "tokens": revoked, "links": links}
