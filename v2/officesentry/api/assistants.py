"""Which clients AI assistants may read, for a client that objects to its data reaching one.

An admin says it for each client, and what happens to clients added later, when turning assistants on (Settings →
API) and any time after, there or on the client's own Manage page. ``web/access.py`` asks ``choice`` on every
request to the MCP server and leaves out the rest, whoever the token belongs to, as if they didn't exist. The
read-only API isn't affected.

Kept in ``settings``: ``SETTING`` for new clients and ``SETTING.<client id>`` for each client, ``ALLOWED`` or
``LEFT_OUT``. Only ``ALLOWED`` lets an assistant in, so a client is left out when nobody has chosen yet or a value
can't be read. Saving the choice gives every client a value of its own, so what's chosen for new clients never
changes one that's already here. A client's value goes when it's deleted (``forget``).
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from ..db import audit
from ..store import atomic

SETTING = "api.assistants.clients"
ALLOWED = "allowed"
LEFT_OUT = "left_out"
CHOICES = (ALLOWED, LEFT_OUT)


@dataclass(frozen=True)
class Choice:
    """``new`` is the choice for clients without one of their own, None until an admin has made it."""

    new: str | None
    own: dict[int, str]

    def reads(self, tenant_id: int) -> bool:
        """Whether an assistant may read this client."""
        return self.own.get(tenant_id, self.new) == ALLOWED


def choice(conn, settings: str = "settings") -> Choice:
    """``settings`` is the table, for a restore that has two databases open."""
    new, own = None, {}
    for key, value in conn.execute(
        f"SELECT key, value FROM {settings} WHERE key = ? OR (key > ? AND key < ?)",
        (SETTING, SETTING + ".", SETTING + "/"),
    ):
        if key == SETTING:
            new = value if value in CHOICES else None
        elif (tid := key.removeprefix(SETTING + ".")).isdecimal():
            own[int(tid)] = value
    return Choice(new, own)


def _save(conn, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def _set(conn, before: Choice, tenant, allowed: bool, actor: str) -> None:
    value = ALLOWED if allowed else LEFT_OUT
    if before.own.get(tenant["id"]) != value:
        _save(conn, f"{SETTING}.{tenant['id']}", value)
    if before.reads(tenant["id"]) != allowed:
        audit(conn, actor, f"assistants_client_{value}", tenant["id"], tenant["name"])


def set_client(conn, tenant, allowed: bool, actor: str) -> None:
    """Let assistants read one client, or leave it out."""
    with atomic(conn):
        _set(conn, choice(conn), tenant, allowed, actor)


def save(conn, new: str, allowed: Collection[int], shown: Collection[int], actor: str) -> None:
    """The whole choice, from a page that listed the clients in ``shown`` and had those in ``allowed`` ticked. A
    client the page didn't list, such as one added since, keeps what it had."""
    if new not in CHOICES:
        raise ValueError(f"unknown choice {new!r}")
    with atomic(conn):
        before = choice(conn)
        for tenant in conn.execute("SELECT id, name FROM tenants ORDER BY id").fetchall():
            tid = tenant["id"]
            _set(conn, before, tenant, tid in allowed if tid in shown else before.reads(tid), actor)
        if new != before.new:
            _save(conn, SETTING, new)
            audit(conn, actor, f"assistants_new_clients_{new}")


def forget(conn, tenant_id: int) -> None:
    conn.execute("DELETE FROM settings WHERE key = ?", (f"{SETTING}.{tenant_id}",))
