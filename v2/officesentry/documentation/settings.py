"""The connection to Hudu or IT Glue, and which company each client is matched to (tables in migration 0085).

One tool at a time. Its key is kept as every connected service's is (``outside_services.py``): only the worker can open
it, and a new address drops it. Matching sends nothing: a client's record is only written once somebody switches it on.
"""

from __future__ import annotations

import re
import secrets

from .. import client_settings, outside_services
from ..crypto import Vault
from ..db import utcnow
from . import content, tools

DEFAULTS = {
    "documentation.tool": "",  # a key of tools.TOOLS
    "documentation.address": "",  # Hudu: https://host[:port]. IT Glue: a key of tools.ITGLUE_REGIONS
    "documentation.checked_at": "",  # the connection worked
    "documentation.problem": "",  # why nothing is sent at all: the key was refused, say
    "documentation.type_id": "",  # the record type there, once it's made or found
    "documentation.parts": ",".join(content.SENT_AT_FIRST),
    # Marks this install's records (content.reference). Made once and kept, whatever is connected later.
    "documentation.install": "",
    "documentation.wait_until": "",  # nothing is asked before then: the tool is down, or wants a pause
    "documentation.wait_why": "",
}
NAME_MAX = 300  # characters of a company's name
API_KEY = "api_key"  # its name in service_keys
# Forgotten with the connection.
CONNECTION = tuple(k for k in DEFAULTS if k not in ("documentation.parts", "documentation.install"))
_SUFFIXES = re.compile(
    r"\b(the|ltd|limited|llc|llp|lp|inc|incorporated|plc|gmbh|pty|corp|corporation|co|company|bv|sa|ag)\b"
)


for tool, revoke in (
    (tools.Hudu, "Under Admin > Basic Information > API Keys in Hudu, delete Office Sentry's key and make a new one."),
    (tools.ITGlue, "Under Admin > Settings > API Keys in IT Glue, revoke Office Sentry's key and make a new one."),
):
    outside_services.register(
        outside_services.Service(
            tool.key,
            tool.label,
            revoke=(revoke, "Save it here."),
            page="documentation.settings",
            held=f"The {tool.label} API key",
        )
    )


def load(conn, tenant_id: int | None = None) -> dict:
    """The settings (with one client's own parts, or its groups', over them), and which key is saved for them
    ("key"): another word each time one is saved, "" without one."""
    keys = tuple(DEFAULTS)
    rows = conn.execute(f"SELECT key, value FROM settings WHERE key IN ({','.join('?' * len(keys))})", keys)
    s = {**DEFAULTS, **{r["key"]: r["value"] for r in rows}}
    if tenant_id is not None:
        s |= client_settings.given(conn, tenant_id, (client_settings.PARTS_KEY,))
    sql = "SELECT change FROM service_keys WHERE service = ? AND name = ? AND address = ?"
    row = conn.execute(sql, (s["documentation.tool"], API_KEY, address(s))).fetchone()
    return s | {"key": row["change"] if row else ""}


def save(conn, values: dict) -> None:
    for key, value in values.items():
        if key not in DEFAULTS:
            raise KeyError(key)
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def address(s: dict) -> str:
    """Where the tool is called."""
    if s["documentation.tool"] == tools.ITGlue.key:
        return tools.ITGLUE_REGIONS.get(s["documentation.address"], ("", ""))[1]
    return s["documentation.address"]


def forget_connection(conn) -> None:
    for key in tools.TOOLS:
        outside_services.forget(conn, key)
    save(conn, {k: DEFAULTS[k] for k in CONNECTION})
    conn.execute("DELETE FROM documentation_companies")


def install(conn) -> str:
    """This install's own mark, made the first time it's asked for."""
    if not (mark := load(conn)["documentation.install"]):
        mark = secrets.token_hex(8)
        save(conn, {"documentation.install": mark})
    return mark


def chosen_parts(s: dict) -> tuple[str, ...]:
    chosen = set(s["documentation.parts"].split(","))
    return tuple(k for k in content.PARTS if k in chosen)


def saved(s: dict) -> bool:
    return s["documentation.tool"] in tools.TOOLS and bool(address(s) and s["key"])


def connected(s: dict) -> bool:
    """The connection was saved and worked when it was last checked."""
    return saved(s) and bool(s["documentation.checked_at"])


def ready(s: dict) -> bool:
    """Records can be written: connected, with the record type made."""
    return connected(s) and bool(s["documentation.type_id"]) and not s["documentation.problem"]


def waiting(s: dict, now: str) -> bool:
    return bool(s["documentation.wait_until"]) and s["documentation.wait_until"] > now


def label(s: dict) -> str:
    return tools.TOOLS[s["documentation.tool"]].label if s["documentation.tool"] in tools.TOOLS else ""


def open_tool(conn, vault: Vault, s: dict) -> tools.Tool:
    """The tool, ready to call. Only in the worker: the portal can't open the key. Raises one that's worth trying
    again soon while nothing may be sent, or before the Administrators were told of the connection."""
    if not saved(s):
        raise tools.ToolError("Connect Hudu or IT Glue first.")
    kind, at = tools.TOOLS[s["documentation.tool"]], address(s)
    try:
        to, keys = outside_services.open_connection(conn, vault, kind.key, at, kind.CALLS, tools.ToolError)
    except tools.ToolError as exc:
        exc.wait = 60
        raise
    if not keys.get(API_KEY):
        raise tools.ToolError("Enter the API key again.")
    return kind(to, keys[API_KEY])


# -- Companies -------------------------------------------------------------------


def keep_companies(conn, found: list[tuple[str, str]]) -> None:
    """The companies read at a check. A match to one that's gone keeps its name, so the page can say so."""
    conn.execute("DELETE FROM documentation_companies")
    conn.executemany("INSERT OR REPLACE INTO documentation_companies (company_id, name) VALUES (?, ?)", found)


def keep_name(conn, company_id: str, name: str) -> None:
    """What one company is called now, read just before a write."""
    conn.execute("INSERT OR REPLACE INTO documentation_companies (company_id, name) VALUES (?, ?)", (company_id, name))


def companies(conn) -> list:
    return conn.execute("SELECT * FROM documentation_companies ORDER BY name COLLATE NOCASE, company_id").fetchall()


def client(conn, tenant_id: int):
    return conn.execute(f"{_CLIENTS} WHERE d.tenant_id = ?", (tenant_id,)).fetchone()


def clients(conn) -> dict[int, object]:
    return {r["tenant_id"]: r for r in conn.execute(_CLIENTS)}


_CLIENTS = (
    "SELECT d.*, c.company_id IS NOT NULL AS listed, c.name AS name_now,"
    " (SELECT COUNT(*) FROM documentation_clients o WHERE o.company_id = d.company_id) AS sharing"
    " FROM documentation_clients d LEFT JOIN documentation_companies c ON c.company_id = d.company_id"
)


def _words(name: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", name.casefold().replace("&", " and ")).split())


def _normalised(name: str) -> str:
    return " ".join(_SUFFIXES.sub(" ", _words(name)).split())


def same_name(one: str, other: str) -> bool:
    """Whether two names are the same but for case and punctuation. "Contoso Ltd" and "Contoso Inc" aren't."""
    return bool(_words(one)) and _words(one) == _words(other)


def suggestions(conn, tenants) -> dict[int, dict]:
    """A company for each unmatched client, where exactly one company's name is the client's once "Ltd", "Inc" and
    punctuation are left out. Only ever offered beside an empty box: a person ticks it."""
    by_name: dict[str, list] = {}
    for row in companies(conn):
        by_name.setdefault(_normalised(row["name"]), []).append(row)
    matched, found = clients(conn), {}
    for tenant in tenants:
        name = _normalised(tenant["name"])
        same = by_name.get(name, []) if name else []
        if tenant["id"] not in matched and len(same) == 1:
            found[tenant["id"]] = dict(same[0])
    return found


def match(conn, tenant_id: int, company, by: str) -> None:
    """Match a client that has no record yet to a company. ``sync.py`` handles one that has."""
    conn.execute(
        "INSERT INTO documentation_clients (tenant_id, company_id, company_name, matched_by, matched_at)"
        " VALUES (?, ?, ?, ?, ?) ON CONFLICT(tenant_id) DO UPDATE SET company_id = excluded.company_id,"
        " company_name = excluded.company_name, matched_by = excluded.matched_by, matched_at = excluded.matched_at",
        (tenant_id, company["company_id"], company["name"], by, utcnow()),
    )
