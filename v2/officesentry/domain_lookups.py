"""Whether clients' domain names are looked up at their registries, and for which clients.

Off until an admin switches it on (Settings, Domain lookups), because it tells each registry which names one server asks
about. One switch covers every client, and a client can be left out on its *Defaults and overrides* page
(``client_settings.LOOKUP_KEY``). While it's off nothing is asked and the report isn't there.
"""

from __future__ import annotations

from . import client_settings, domain_names
from .db import audit, transaction

SETTING = "domain_lookups"
OUT = "off"  # a client's own value: left out


def enabled(conn) -> bool:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTING,)).fetchone()
    return bool(row) and row[0] == "1"


def left_out(conn, tenant_id: int) -> bool:
    key = client_settings.LOOKUP_KEY
    return client_settings.own(conn, tenant_id, (key,)).get(key) == OUT


def shown(conn, tenant=None) -> bool:
    """Whether the report is there: for one client, or (without one) for any."""
    return enabled(conn) and (tenant is None or not left_out(conn, tenant["id"]))


def switch(conn, on: bool, actor: str) -> bool:
    """Turn lookups on or off for every client. Returns whether anything changed."""
    if on == enabled(conn):
        return False
    with transaction(conn, immediate=True):
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (SETTING, "1" if on else "0"),
        )
        stop(conn) if not on else _rebuild(conn)
        audit(conn, actor, "domain_lookups_turned_on" if on else "domain_lookups_turned_off")
    return True


def stop(conn, tenant_id: int | None = None) -> None:
    """Take out the lookups waiting to run, for one client or all of them, and what pages kept of the answers."""
    where, args = _of(tenant_id)
    conn.execute(f"DELETE FROM runs WHERE status = 'queued' AND collector = ?{where}", (domain_names.COLLECTOR, *args))
    _rebuild(conn, tenant_id)


def _rebuild(conn, tenant_id: int | None = None) -> None:
    """Forget the stored rows a client's names are in (``reports/precomputed.py``): their fingerprints are about what
    was collected, not about this switch."""
    where, args = _of(tenant_id)
    kinds = "(kind IN ('upcoming', 'rollup:domain-names') OR kind LIKE 'changes:%')"
    conn.execute(f"DELETE FROM summary_cache WHERE {kinds}{where}", args)


def _of(tenant_id: int | None) -> tuple[str, tuple]:
    return ("", ()) if tenant_id is None else (" AND tenant_id = ?", (tenant_id,))
