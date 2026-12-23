"""Personal access tokens for the read-only API (``api_tokens``, migration 0058).

A token belongs to one staff account and stands for that person: each request is checked against their
role, grants and overrides as they are then, so a token never sees more than its owner, and a capability or
client taken away from them stops applying to their tokens at once. Taking away ``api.tokens`` (or disabling
the account) stops every token they have; deleting the account deletes them.

* A token is ``os_api_`` and 43 random URL-safe characters (256 bits, ``secret_tokens.py``). Only its SHA-256
  digest is stored, as for sessions, with its last four characters to tell tokens apart in lists; the token is
  shown once, when it's made. The prefix lets the support package, the logs and secret scanners recognise one.
* Every token expires: ``DEFAULT_DAYS`` unless its owner picks another of ``EXPIRY_DAYS``, a year at most. It
  keeps a name, when it was made, when and from which address it was last used, and when and by whom it was
  revoked. Its owner or an admin revokes it; expired and revoked tokens are deleted ``KEEP_DAYS`` later by the
  daily retention pass (``prune``), so the owner still sees what happened to them for a while.
* ``scopes`` is "read" for every token in 2.7.0. Client accounts get no tokens, and a token whose owner became
  one stops working.
* The API is off until an admin turns it on (``SETTING``); while it's off no token works.
* An address that sends ``REFUSALS_ALLOWED`` tokens that don't work within ``REFUSAL_WINDOW`` is refused for the
  rest of the window (``refused_for``), whatever token it sends; nobody else is affected.

Nothing here reads the request: ``web/bearer.py`` takes the token from the ``Authorization`` header.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .. import secret_tokens
from ..db import audit, try_write

# What a token is for (migration 0070): the API and the MCP server as its owner, as every token was before; one
# person's AI assistant (the MCP server only, as its owner); or a connection the team shares (the MCP server only,
# with access of its own: api/connections.py).
API, ASSISTANT, TEAM = "api", "assistant", "team"
PURPOSES = (API, ASSISTANT, TEAM)
# Each has a prefix of its own (secret_tokens kind: os_api_, os_mcp_, os_team_), so code that only knows API tokens,
# an older version included, can't take a team connection's token for its holder's own.
KIND_OF = {API: "api", ASSISTANT: "mcp", TEAM: "team"}
AT_API = ("api",)  # the kinds the read-only API accepts
AT_MCP = ("api", "mcp", "team")  # and the MCP server
MAX_TEAM = 20  # team connections that are neither expired nor revoked, whoever holds them
SETTING = "api.enabled"
ASSISTANTS = "api.assistants"
EXPIRY_DAYS = (30, 90, 180, 365)
DEFAULT_DAYS = 90
MAX_DAYS = 365
MAX_ACTIVE = 20  # a person's tokens that are neither expired nor revoked
NAME_MAX = 60
SCOPES = ("read",)
KEEP_DAYS = 30  # an expired or revoked token is listed this long, then deleted
TOUCH_EVERY = timedelta(minutes=1)  # don't write on every request
REFUSAL_WINDOW = timedelta(minutes=15)
REFUSALS_ALLOWED = 20
USE_WINDOW = timedelta(hours=1)  # one activity log row per token, address and hour
PER_MINUTE = 120  # requests a token may make each minute

ISO = "%Y-%m-%dT%H:%M:%SZ"


class TokenError(ValueError):
    """Why a token couldn't be made, in words for the page."""


def _iso(dt: datetime) -> str:
    return dt.strftime(ISO)


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# -- The switch ---------------------------------------------------------------------------------------------


def _is_on(conn, setting: str) -> bool:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (setting,)).fetchone()
    return bool(row) and row[0] == "1"


def _set(conn, setting: str, on: bool) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (setting, "1" if on else "0"),
    )


def enabled(conn) -> bool:
    """Whether an admin turned the API on (Settings → API). Off by default."""
    return _is_on(conn, SETTING)


def assistants_enabled(conn) -> bool:
    """Whether an admin also let AI assistants in (the MCP server, ``web/mcp.py``). Off by default, since what one
    reads goes to the company that provides it, which nobody chose by turning the API on for their own scripts."""
    return enabled(conn) and _is_on(conn, ASSISTANTS)


def switch(conn, on: bool, actor: str) -> bool:
    """Turn the API on or off for everyone. Returns whether anything changed. Off turns AI assistants off too, so
    turning the API back on never lets them in again unasked."""
    if on == enabled(conn):
        return False
    if not on:
        switch_assistants(conn, False, actor)
    _set(conn, SETTING, on)
    audit(conn, actor, "api_turned_on" if on else "api_turned_off")
    return True


def switch_assistants(conn, on: bool, actor: str) -> bool:
    """Let AI assistants in, or not. Returns whether anything changed: they can't be let in while the API is off."""
    if on == assistants_enabled(conn) or not enabled(conn):
        return False
    _set(conn, ASSISTANTS, on)
    audit(conn, actor, "api_assistants_turned_on" if on else "api_assistants_turned_off")
    return True


# -- Whether anything reaches the MCP server at all ---------------------------------------------------------

KNOCK = "api.assistants.knock"
KNOCK_EVERY = timedelta(minutes=1)


def note_knock(conn, now: datetime | None = None) -> None:
    """Note that a request with no token reached the MCP server: when, and nothing else. An assistant asks the
    address what's there before it has been given a token, so this tells "it can't reach this server" from "it
    hasn't sent its token" on the page that sets one up. One value, written at most once a minute and never
    waited for, whoever asks and however often."""
    now = now or datetime.now(UTC)
    last = last_knock(conn)
    if last is None or now - last >= KNOCK_EVERY:
        try_write(
            conn,
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (KNOCK, _iso(now)),
        )


def last_knock(conn) -> datetime | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (KNOCK,)).fetchone()
    try:
        return _parse(row[0]) if row else None
    except ValueError:
        return None


# -- Tokens -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Token:
    id: int
    user_id: int
    username: str
    name: str
    hint: str
    scopes: tuple[str, ...]
    created_at: str
    expires_at: str
    last_used_at: str | None
    last_address: str | None
    revoked_at: str | None
    revoked_by: str | None
    purpose: str = API
    mcp_used_at: str | None = None

    def state(self, now: datetime | None = None) -> str:
        """The token's state now: active, expired or revoked."""
        if self.revoked_at is not None:
            return "revoked"
        if _parse(self.expires_at) <= (now or datetime.now(UTC)):
            return "expired"
        return "active"

    @property
    def active(self) -> bool:
        return self.state() == "active"


def _token(row) -> Token:
    return Token(
        row["id"],
        row["user_id"],
        row["username"],
        row["name"],
        row["hint"],
        tuple((row["scopes"] or "").split()),
        row["created_at"],
        row["expires_at"],
        row["last_used_at"],
        row["last_address"],
        row["revoked_at"],
        row["revoked_by"],
        row["purpose"],
        row["mcp_used_at"],
    )


_SELECT = (
    "SELECT t.id, t.user_id, u.username, t.name, t.hint, t.scopes, t.created_at, t.expires_at, t.last_used_at,"
    " t.last_address, t.revoked_at, t.revoked_by, t.purpose, t.mcp_used_at"
    " FROM api_tokens t JOIN users u ON u.id = t.user_id"
)


def for_user(conn, user_id: int) -> list[Token]:
    """A person's tokens, newest first: the active ones, then expired and revoked ones still kept."""
    rows = conn.execute(f"{_SELECT} WHERE t.user_id = ? ORDER BY t.id DESC", (user_id,)).fetchall()
    return sorted((_token(r) for r in rows), key=lambda t: t.state() != "active")


def everyone(conn) -> list[Token]:
    """Every token there is (for an admin), active ones first, then by owner and newest first."""
    rows = conn.execute(f"{_SELECT} ORDER BY u.username COLLATE NOCASE, t.id DESC").fetchall()
    return sorted((_token(r) for r in rows), key=lambda t: t.state() != "active")


def get(conn, token_id: int) -> Token | None:
    row = conn.execute(f"{_SELECT} WHERE t.id = ?", (token_id,)).fetchone()
    return _token(row) if row else None


def create(conn, user, name: str, days: int, now: datetime | None = None, purpose: str = API) -> tuple[Token, str]:
    """Make a token for ``user`` (a staff account) and return it with the token itself, which is never stored
    and can't be shown again. Raises ``TokenError`` with words for the page."""
    if purpose not in PURPOSES:
        raise ValueError(f"unknown purpose {purpose!r}")
    now = now or datetime.now(UTC)
    name = " ".join((name or "").split())
    if user["role"] == "client":
        raise TokenError("Client accounts can't have API tokens.")
    if not name or len(name) > NAME_MAX:
        raise TokenError(f"Give the token a name of up to {NAME_MAX} characters, saying where it's used.")
    if days not in EXPIRY_DAYS or days > MAX_DAYS:
        raise TokenError("Pick when the token expires.")
    if purpose == TEAM:  # the team's, so they don't count as the holder's own, and their names are the team's
        teams = [t for t in everyone(conn) if t.purpose == TEAM and t.state(now) == "active"]
        if any(t.name.lower() == name.lower() for t in teams):
            raise TokenError("There's a team connection with that name already. Pick another, or turn the old one off.")
        if len(teams) >= MAX_TEAM:
            raise TokenError(f"There are {MAX_TEAM} team connections already. Turn off one that isn't used first.")
    else:
        mine = [t for t in for_user(conn, user["id"]) if t.purpose != TEAM and t.state(now) == "active"]
        if any(t.name.lower() == name.lower() for t in mine):
            raise TokenError("You already have a token with that name. Pick another, or revoke the old one first.")
        if len(mine) >= MAX_ACTIVE:
            raise TokenError(f"You have {MAX_ACTIVE} tokens already. Revoke one you no longer use first.")
    issued = secret_tokens.issue(KIND_OF[purpose])
    expires = now + timedelta(days=days)
    cur = conn.execute(
        "INSERT INTO api_tokens (user_id, name, token_hash, hint, scopes, created_at, expires_at, purpose)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (user["id"], name, issued.digest, issued.hint, " ".join(SCOPES), _iso(now), _iso(expires), purpose),
    )
    what = {API: "api_token_created", ASSISTANT: "assistant_connection_created"}.get(purpose)
    if what:  # a team connection's maker says what it reads (connections.create)
        audit(conn, user["username"], what, detail=f"{name}, expires {expires:%Y-%m-%d}")
    return get(conn, cur.lastrowid), issued.secret


def revoke(conn, token_id: int, actor: str, owner_id: int | None = None, now: datetime | None = None) -> Token | None:
    """Revoke a token at once (only one of ``owner_id``'s, when given). Returns it, or None if there was no
    such token still active."""
    token = get(conn, token_id)
    if token is None or token.revoked_at or (owner_id is not None and token.user_id != owner_id):
        return None
    conn.execute(
        "UPDATE api_tokens SET revoked_at = ?, revoked_by = ? WHERE id = ? AND revoked_at IS NULL",
        (_iso(now or datetime.now(UTC)), actor, token_id),
    )
    whose = "" if actor == token.username else f" of {token.username}"
    audit(conn, actor, "api_token_revoked", detail=f"{token.name}{whose}")
    return get(conn, token_id)


def revoke_all(conn, user_id: int, actor: str, why: str = "", now: datetime | None = None) -> int:
    """Revoke every active token of one person: their own "Revoke all", or an admin resetting an account that may
    be compromised (its password, two-step sign-in or sessions). Returns how many."""
    now = now or datetime.now(UTC)
    rows = conn.execute(
        "SELECT t.name, u.username FROM api_tokens t JOIN users u ON u.id = t.user_id"
        " WHERE t.user_id = ? AND t.revoked_at IS NULL AND t.expires_at > ?",
        (user_id, _iso(now)),
    ).fetchall()
    if not rows:
        return 0
    conn.execute(
        "UPDATE api_tokens SET revoked_at = ?, revoked_by = ? WHERE user_id = ? AND revoked_at IS NULL",
        (_iso(now), actor, user_id),
    )
    whose = "" if actor == rows[0]["username"] else f" of {rows[0]['username']}"
    detail = f"{len(rows)} token{'' if len(rows) == 1 else 's'}{whose}" + (f" ({why})" if why else "")
    audit(conn, actor, "api_tokens_revoked", detail=detail)
    return len(rows)


def verify(conn, raw: str | None, kinds: tuple[str, ...], now: datetime | None = None):
    """``(token row, user row)`` for a token that works now, or None: the shape of one of the ``kinds`` its caller
    accepts (``AT_API``, ``AT_MCP``), a stored digest whose purpose is that kind's, not revoked or expired, and an
    account that still exists, isn't disabled and isn't a client's. Whether the account may use the API
    (``api.tokens``) is the access check's question, asked on every request; whose access a team connection has
    is ``web/bearer.py``'s."""
    kind = secret_tokens.kind_of(raw)
    if kind is None or kind not in kinds:
        return None
    token = conn.execute("SELECT * FROM api_tokens WHERE token_hash = ?", (secret_tokens.digest(raw),)).fetchone()
    if token is None or KIND_OF.get(token["purpose"]) != kind:
        return None
    if token["revoked_at"] is not None or _parse(token["expires_at"]) <= (now or datetime.now(UTC)):
        return None
    user = conn.execute("SELECT * FROM users WHERE id = ?", (token["user_id"],)).fetchone()
    if user is None or user["disabled"] or user["role"] == "client":
        return None
    return token, user


# -- Addresses that keep sending tokens that don't work -------------------------------------------------------


def refused_for(conn, address: str, now: datetime | None = None) -> int | None:
    """Seconds until this address may try a token again, or None when it may now."""
    now = now or datetime.now(UTC)
    rows = conn.execute(
        "SELECT ts FROM api_refusals WHERE ip = ? AND ts >= ? ORDER BY ts DESC LIMIT ?",
        (address, _iso(now - REFUSAL_WINDOW), REFUSALS_ALLOWED),
    ).fetchall()
    if len(rows) < REFUSALS_ALLOWED:
        return None
    # The oldest of the last REFUSALS_ALLOWED has to leave the window first.
    return max(1, int((_parse(rows[-1]["ts"]) + REFUSAL_WINDOW - now).total_seconds()) + 1)


def note_refusal(conn, address: str, now: datetime | None = None) -> None:
    """Count a token that didn't work from this address, and forget ones older than the window."""
    now = now or datetime.now(UTC)
    # Best effort, as below: the answer is a 401 either way, and it never waits for the write lock.
    if try_write(conn, "INSERT INTO api_refusals (ip, ts) VALUES (?, ?)", (address, _iso(now))):
        try_write(conn, "DELETE FROM api_refusals WHERE ts < ?", (_iso(now - REFUSAL_WINDOW),))


# -- Requests per token -------------------------------------------------------------------------------------


def spend(conn, token_id: int, per_minute: int = PER_MINUTE, now: datetime | None = None) -> int | None:
    """Count one request for this token in this minute: seconds until the next minute when the token is past
    ``per_minute``, else None. When the database is too busy to count, the request goes ahead."""
    now = now or datetime.now(UTC)
    minute = now.strftime("%Y-%m-%dT%H:%M")
    if not try_write(
        conn,
        "INSERT INTO api_usage (token_id, minute, requests) VALUES (?, ?, 1)"
        " ON CONFLICT(token_id, minute) DO UPDATE SET requests = requests + 1",
        (token_id, minute),
    ):
        return None
    used = conn.execute(
        "SELECT requests FROM api_usage WHERE token_id = ? AND minute = ?", (token_id, minute)
    ).fetchone()[0]
    if used == 1:  # the token's first request this minute: forget its earlier minutes
        try_write(conn, "DELETE FROM api_usage WHERE token_id = ? AND minute < ?", (token_id, minute))
    return 60 - now.second if used > per_minute else None


def touch(conn, token, address: str, now: datetime | None = None, assistant: bool = False) -> None:
    """Note when and from where a token was last used: at most once a minute, or when the address changes, or the
    first time an ``assistant`` uses it (the MCP server). Best effort, like a session's last seen time: a page
    never waits for the write lock for it."""
    now = now or datetime.now(UTC)
    last = token["last_used_at"]
    first = assistant and not token["mcp_used_at"]
    if last and now - _parse(last) < TOUCH_EVERY and token["last_address"] == address and not first:
        return
    try_write(
        conn,
        "UPDATE api_tokens SET last_used_at = ?, last_address = ?,"
        " mcp_used_at = CASE WHEN ? THEN ? ELSE mcp_used_at END WHERE id = ?",
        (_iso(now), address, assistant, _iso(now), token["id"]),
    )


def count_use(conn, token, username: str, address: str, what: str, now: datetime | None = None, more: int = 1) -> None:
    """Count a request in the activity log: one ``api_used`` row per token, address and hour, saying how many
    and the latest (``what``: its method and path, never its query). ``more=0`` only says what the request just
    counted turned out to be (an MCP call's tool). Best effort: a request never waits for the write lock for it,
    as with ``touch``."""
    now = now or datetime.now(UTC)
    tag = f" with token #{token['id']} ("
    row = conn.execute(
        "SELECT id, detail FROM audit_log WHERE action = 'api_used' AND username IS ? AND ip = ? AND ts >= ?"
        " AND instr(detail, ?) > 0 ORDER BY id DESC LIMIT 1",
        (username, address, _iso(now - USE_WINDOW), tag),
    ).fetchone()
    count = max(1, (int((row["detail"] or "0").split(" ", 1)[0] or 0) if row else 0) + more)
    detail = f"{count} request{'' if count == 1 else 's'}{tag}{token['name'][:NAME_MAX]}), last {what[:200]}"
    if row:
        try_write(conn, "UPDATE audit_log SET detail = ? WHERE id = ?", (detail, row["id"]))
    else:
        try_write(
            conn,
            "INSERT INTO audit_log (ts, username, action, detail, ip) VALUES (?, ?, 'api_used', ?, ?)",
            (_iso(now), username, detail, address),
        )


def prune(conn, now: datetime | None = None) -> int:
    """Delete tokens that expired or were revoked more than ``KEEP_DAYS`` ago (the daily retention pass)."""
    cutoff = _iso((now or datetime.now(UTC)) - timedelta(days=KEEP_DAYS))
    return conn.execute("DELETE FROM api_tokens WHERE expires_at < ? OR revoked_at < ?", (cutoff, cutoff)).rowcount


def counts(conn, now: datetime | None = None) -> dict[str, int]:
    """How many tokens there are in each state, and how many people hold an active one: for the support
    package and the settings page. Never their names or owners."""
    now_iso = _iso(now or datetime.now(UTC))
    row = conn.execute(
        "SELECT"
        " SUM(revoked_at IS NULL AND expires_at > :now) AS active,"
        " SUM(revoked_at IS NULL AND expires_at <= :now) AS expired,"
        " SUM(revoked_at IS NOT NULL) AS revoked,"
        " COUNT(DISTINCT CASE WHEN revoked_at IS NULL AND expires_at > :now THEN user_id END) AS people,"
        " SUM(revoked_at IS NULL AND expires_at > :now AND last_used_at IS NOT NULL) AS used"
        " FROM api_tokens",
        {"now": now_iso},
    ).fetchone()
    return {k: int(row[k] or 0) for k in ("active", "expired", "revoked", "people", "used")}
