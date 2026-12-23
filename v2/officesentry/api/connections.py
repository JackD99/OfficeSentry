"""Connections for AI assistants: every token an assistant uses, and the ones a whole team shares.

A **personal** connection is a token (``api/tokens.py``, purpose ``ASSISTANT``) that only works at the MCP server
and reads as its owner, exactly as an API token does there. A **team** connection (purpose ``TEAM``) is for one
assistant everybody uses, such as a connector an organisation's owner adds for all its members. It reads as nobody:

* It holds the report areas an administrator ticked for it (``AREAS``) and what every connection needs
  (``ALWAYS``), kept on the connection itself, so changing a role never changes what it reads. It never holds
  anything else: no settings, no accounts, nothing that changes anything.
* It reads the clients ticked for it (``api_token_tenants``), or, when an administrator chose so, every client
  assistants may read. Either way a client left out of AI assistants (``api/assistants.py``) isn't there, and nor
  is an archived one.
* Its token row belongs to the administrator who made it, the only person who has seen the token. It stops when
  that account is deleted, disabled or no longer an administrator (``stands``, asked on every request), and goes
  with their other tokens when their account is secured. Another administrator carries it on with a new token
  (``replace``).

``web/bearer.py`` signs a team connection in as a ``Principal``, never as its holder, with the ``roles.Access``
``access`` builds; ``web/access.py`` reads its clients from the principal. Nothing here reads the request.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from .. import permissions as p
from .. import roles
from ..db import audit
from ..store import atomic
from . import tokens
from .tokens import TokenError

# What an administrator may tick for a team connection: each report area, in the order the role editor has them.
AREAS: tuple[str, ...] = tuple(c.key for c in p.CAPABILITIES if c.key.startswith("reports."))
# What every team connection holds besides: using a token at all, report data leaving the portal (all it is for)
# and one answer about several of its own clients.
ALWAYS: frozenset[str] = frozenset({"api.tokens", "export", "clients.compare"})


class Principal(dict):
    """Who a team connection's requests come from: a stand-in for an account, with every column of ``users`` empty
    and no id, so anything that looks a person up finds nobody. ``clients`` is the ids it reads, or None for every
    client assistants may read."""

    def __init__(self, conn, token, clients: frozenset[int] | None):
        columns = [c[0] for c in conn.execute("SELECT * FROM users LIMIT 0").description]
        super().__init__(dict.fromkeys(columns))
        self["username"] = f"Team connection: {token['name']}"
        self["role"] = p.ROLE_COLUMN[p.STAFF]
        self.token_id = token["id"]
        self.clients = clients

    def __hash__(self) -> int:  # one per request, told apart by which it is
        return id(self)


@dataclass(frozen=True)
class Team:
    """What a team connection reads."""

    areas: tuple[str, ...]
    every_client: bool
    clients: frozenset[int]


def _areas(raw: str | None) -> tuple[str, ...]:
    """The areas stored on a connection: only ones there still are. Anything unreadable is no area."""
    try:
        stored = json.loads(raw or "[]")
    except ValueError:
        return ()
    return tuple(a for a in AREAS if isinstance(stored, list) and a in stored)


def team(conn, token_id: int) -> Team:
    """What this team connection reads now."""
    row = conn.execute("SELECT areas, every_client FROM api_tokens WHERE id = ?", (token_id,)).fetchone()
    held = conn.execute("SELECT tenant_id FROM api_token_tenants WHERE token_id = ?", (token_id,))
    return Team(_areas(row["areas"]), bool(row["every_client"]), frozenset(r[0] for r in held))


def stands(conn, holder) -> bool:
    """Whether a team connection's holder still vouches for it: an account that's there, enabled and an
    administrator."""
    return holder is not None and not holder["disabled"] and roles.access_for(conn, holder).is_admin


def principal(conn, token) -> Principal:
    reads = team(conn, token["id"])
    return Principal(conn, token, None if reads.every_client else reads.clients)


def access(conn, token, who: Principal) -> roles.Access:
    """The access a team connection's requests have: staff, only the clients it's given, its areas and nothing an
    override could add."""
    held = frozenset(team(conn, token["id"]).areas) | ALWAYS
    role = roles.Role(0, None, "Team connection", "", p.STAFF, p.GRANTED, held)
    return roles.Access(who, role, p.STAFF, p.GRANTED, held)


def _checked(conn, areas: Collection[str], clients: Collection[int], every_client: bool) -> tuple[list[str], list[int]]:
    unknown = set(areas) - set(AREAS)
    if unknown:
        raise ValueError(f"not a report area: {sorted(unknown)}")
    if not areas:
        raise TokenError("Tick at least one kind of report for it to read.")
    known = {r[0] for r in conn.execute("SELECT id FROM tenants")}
    chosen = sorted(set(clients) & known)
    if not every_client and not chosen:
        raise TokenError("Tick at least one client for it to read.")
    return [a for a in AREAS if a in areas], [] if every_client else chosen


def _reads(areas: Collection[str], clients: Collection[int], every_client: bool) -> str:
    n = len(areas)
    whom = (
        "every client assistants may read"
        if every_client
        else f"{len(clients)} client{'' if len(clients) == 1 else 's'}"
    )
    return f"{n} report area{'' if n == 1 else 's'} on {whom}"


def _store(conn, token_id: int, areas: list[str], clients: list[int], every_client: bool) -> None:
    conn.execute(
        "UPDATE api_tokens SET areas = ?, every_client = ? WHERE id = ?",
        (json.dumps(areas), int(every_client), token_id),
    )
    conn.execute("DELETE FROM api_token_tenants WHERE token_id = ?", (token_id,))
    conn.executemany(
        "INSERT INTO api_token_tenants (token_id, tenant_id) VALUES (?, ?)", [(token_id, c) for c in clients]
    )


def create(
    conn,
    admin,
    name: str,
    days: int,
    areas: Collection[str],
    clients: Collection[int],
    every_client: bool = False,
    now: datetime | None = None,
) -> tuple[tokens.Token, str]:
    """Make a team connection held by ``admin`` and return it with its token, which is shown once. Raises
    ``TokenError`` with words for the page."""
    with atomic(conn):
        kept, chosen = _checked(conn, areas, clients, every_client)
        made, secret = tokens.create(conn, admin, name, days, now, tokens.TEAM)
        _store(conn, made.id, kept, chosen, every_client)
        audit(
            conn,
            admin["username"],
            "assistant_team_connection_created",
            detail=f"{made.name}: {_reads(kept, chosen, every_client)}, expires {made.expires_at[:10]}",
        )
    return made, secret


def widens(conn, token_id: int, areas: Collection[str], clients: Collection[int], every_client: bool) -> bool:
    """Whether a change would let this connection read anything it can't now."""
    now = team(conn, token_id)
    if set(areas) - set(now.areas):
        return True
    if every_client:
        return not now.every_client
    return not now.every_client and not set(clients) <= now.clients


def change(conn, token: tokens.Token, areas: Collection[str], clients: Collection[int], every_client: bool, actor: str):
    """Change what a team connection reads, from its next request. Raises ``TokenError`` with words for the page."""
    with atomic(conn):
        kept, chosen = _checked(conn, areas, clients, every_client)
        before = team(conn, token.id)
        if (tuple(kept), every_client, frozenset(chosen)) == (before.areas, before.every_client, before.clients):
            return
        _store(conn, token.id, kept, chosen, every_client)
        audit(
            conn,
            actor,
            "assistant_team_connection_changed",
            detail=f"{token.name}: {_reads(kept, chosen, every_client)}",
        )


def replace(conn, token: tokens.Token, admin, days: int, now: datetime | None = None) -> tuple[tokens.Token, str]:
    """A team connection carried on with a new token, held by ``admin``: the old token stops, and the new one reads
    what the old one did. For a token that may have leaked, or whose holder has left."""
    with atomic(conn):
        reads = team(conn, token.id)
        tokens.revoke(conn, token.id, admin["username"], now=now)
        return create(conn, admin, token.name, days, reads.areas, reads.clients, reads.every_client, now)


def listed(conn, user_id: int | None = None) -> list[tokens.Token]:
    """The connections there are, for the page: every token made for an assistant, and every API token one has used.
    ``user_id`` keeps only that person's own, which never includes a team connection."""
    every = tokens.everyone(conn) if user_id is None else tokens.for_user(conn, user_id)
    return [
        t for t in every if (t.purpose != tokens.API or t.mcp_used_at) and (user_id is None or t.purpose != tokens.TEAM)
    ]
