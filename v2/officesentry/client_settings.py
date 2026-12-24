"""A client's own value for a setting that otherwise applies to all clients (Settings, then the client's
Settings tab, *Defaults and overrides*).

This is the one place that says which settings may differ (``KEYS``) and reads and writes a client's own values
(``client_settings``, migration 0063). A key with no row follows the setting for all clients, one key at a time,
so a later change to the default still reaches everything a client hasn't set. The module that owns a setting
works out the value in force from what's here, and everything else asks that module, naming the client:

* ``retention.load(conn, cfg, tenant_id)``: how long the client's history is kept;
* ``alerts.settings(conn, tenant_id)`` and ``ticketing.Desk.settings(conn, tenant_id)``: which alerts about it go out;
* ``reports.branding.load(conn, tenant_id)``: who its people contact for support;
* ``daytime.choice(conn, tenant_id)``: whether its security data is read through the day as well;
* ``seats.rules(conn, tenant_id)``: which of its people and computers count towards its bill;
* ``standards.in_review(conn, tenant_id)``: which of its standards its monthly review shows.

``tests/test_client_settings.py`` fails when code that has a client in hand loads one without naming it.

What a client doesn't need set up in the MSP's own tools is kept here as well (``NOT_NEEDED_KEYS``).

Two settings differed per client before this and keep their own storage: the client portal's choices
(``client_portal.for_tenant``, which also has a layer for client groups) and the licence margin
(``licences.price_book``).
"""

from __future__ import annotations

from .db import utcnow

RETENTION = "retention."
# Everything kept about one client. Not here: run logs (Office Sentry's working notes) and the activity log (the
# record of who opened a client's data, which one client's terms mustn't shorten).
RETENTION_KEYS = (
    "retention.keep_daily",
    "retention.keep_monthly",
    "retention.state_months",
    "retention.signin_days",
    "retention.history_signin_days",
    "retention.history_daily_months",
    "retention.history_audit_years",
    "retention.history_activity_months",
    "retention.findings_days",
    "retention.issued_days",
    "retention.call_months",
    "retention.seat_months",
)
ALERT_KEYS = ("alerts.min_severity", "alerts.activity", "alerts.audit")
TICKET_KEYS = ("autotask.min_severity", "connectwise.min_severity", "halopsa.min_severity")
# One value, not three: a client's own contact name must never sit beside the default contact's phone number.
SUPPORT_KEY = "support_contact"
DAYTIME_KEY = "collect.daytime"  # whether its security data is read through the day too (daytime.py)
LOOKUP_KEY = "domain_lookups"  # "off" leaves the client out of domain lookups (domain_lookups.py)
# What counts as a person or a computer to bill for. Set on the client's Seats to bill page.
SEAT_KEYS = (
    "seats.lines",
    "seats.people",
    "seats.blocked",
    "seats.guests",
    "seats.shared",
    "seats.services",
    "seats.names",
    "seats.computers",
    "seats.personal",
    "seats.servers",
    "seats.stale_days",
)
# "on" or "off": whether the client's monthly review says how it stands against its standard (standards.in_review). Set
# on the client's Our standard page.
STANDARD_KEY = "standard.in_review"
# Set on a client's setup checklist, not on its Defaults and overrides page, and there's no setting for all clients
# behind them: what this client doesn't need set up (client_tools.py).
NOT_NEEDED = "not_needed."
NOT_NEEDED_KEYS = tuple(NOT_NEEDED + tool for tool in ("autotask", "connectwise", "halopsa", "documentation", "seats"))
KEYS = frozenset(
    (*RETENTION_KEYS, *ALERT_KEYS, *TICKET_KEYS, SUPPORT_KEY, LOOKUP_KEY, DAYTIME_KEY, STANDARD_KEY, *SEAT_KEYS)
)


def not_needed_key(tool: str) -> str:
    return NOT_NEEDED + tool


def own(conn, tenant_id: int, keys) -> dict[str, str]:
    """The client's own stored values among ``keys``; a key it follows the default for is left out."""
    return every(conn, keys, tenant_id).get(tenant_id, {})


def every(conn, keys, tenant_id: int | None = None) -> dict[int, dict[str, str]]:
    """The stored values among ``keys`` of every client that has any (or of just one)."""
    keys = tuple(keys)
    sql = f"SELECT tenant_id, key, value FROM client_settings WHERE key IN ({','.join('?' * len(keys))})"
    args: tuple = keys
    if tenant_id is not None:
        sql, args = sql + " AND tenant_id = ?", (*keys, tenant_id)
    out: dict[int, dict[str, str]] = {}
    for r in conn.execute(sql, args):
        out.setdefault(r["tenant_id"], {})[r["key"]] = r["value"]
    return out


def changed(conn, tenant_id: int) -> dict[str, tuple[str, str]]:
    """Who set each of the client's own values, and when: key -> (username, time)."""
    rows = conn.execute("SELECT key, updated_by, updated_at FROM client_settings WHERE tenant_id = ?", (tenant_id,))
    return {r["key"]: (r["updated_by"] or "", r["updated_at"]) for r in rows}


def save(conn, tenant_id: int, key: str, value: str, user: str) -> None:
    """Give the client its own value (the caller checks and audits it)."""
    if key not in KEYS and key not in NOT_NEEDED_KEYS:
        raise KeyError(key)
    conn.execute(
        "INSERT INTO client_settings (tenant_id, key, value, updated_by, updated_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(tenant_id, key) DO UPDATE SET value = excluded.value, updated_by = excluded.updated_by,"
        " updated_at = excluded.updated_at",
        (tenant_id, key, value, user, utcnow()),
    )


def clear(conn, tenant_id: int, key: str) -> bool:
    """Forget the client's own value, so it follows the setting for all clients again."""
    return conn.execute("DELETE FROM client_settings WHERE tenant_id = ? AND key = ?", (tenant_id, key)).rowcount > 0
