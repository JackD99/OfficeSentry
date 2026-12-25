"""Signing in with an API token instead of a browser's session.

Requests to the read-only API (``web/api.py``) and the MCP server for AI assistants (``web/mcp.py``) never read or
set the session cookie and aren't checked for a CSRF token: the only way in is a personal access token
(``api/tokens.py``) in an ``Authorization: Bearer <token>`` header (``secret_tokens.bearer``), never in the address,
since addresses end up in logs. ``access.load_user`` calls ``sign_in`` for them instead of reading the session or
signing in the public demo's visitor, so ``g.user`` is the token's owner or nobody, and ``@needs``, ``can()`` and
``tenant_or_404`` answer exactly as they would on that person's own pages.

When nobody is signed in, ``g.api_refusal`` says why: ``off`` (an admin hasn't turned the API on, or AI assistants
for the MCP server, or this is the public demo, where neither ever is), ``origin`` (another website's page sent it
to the MCP server), ``throttled`` (this address sent too many tokens that didn't work; ``g.api_retry_after``
seconds) or ``token`` (missing, wrong, expired, revoked, or its account is disabled, gone or a client's: one answer
for all, so a guess learns nothing).
A token that didn't work is counted per address (``tokens.note_refusal``) and in the activity log per address and
hour (``api_token_refused``); the token itself is never stored or logged. Each request that works is counted per
token, address and hour (``api_used``).
"""

from __future__ import annotations

from urllib.parse import urlsplit

from flask import current_app, g, has_request_context, request

from .. import secret_tokens
from ..api import connections, tokens
from ..db import audit_counted

PATHS = ("/api/",)
MCP_PATH = "/mcp"
LINK_PATH = "/shared/"  # links for auditors (web/share.py), which open on the secret in the address and nothing else
APPROVAL_PATH = "/approval/"  # the page a client reads before approving (web/onboarding.py), on a signed address
_PORTS = {"http": 80, "https": 443}


def is_token_path(path: str) -> bool:
    return path == MCP_PATH or path.startswith(PATHS)


def for_assistant() -> bool:
    """Whether an AI assistant sent this request, so ``access.py`` leaves out the clients an admin keeps from
    them (``api/assistants.py``)."""
    return has_request_context() and request.path == MCP_PATH


def _origin(url: str) -> tuple | None:
    """The scheme, host and port of an address, or None when it isn't one."""
    try:
        parts = urlsplit(url)
        port = parts.port or _PORTS.get(parts.scheme)
    except ValueError:
        return None
    return (parts.scheme, parts.hostname, port) if parts.scheme in _PORTS and parts.hostname else None


def foreign_origin() -> bool:
    """Whether a page of another website sent this request. Browsers name the page's site in ``Origin``; tools
    send none. A site that points its own name at this server (DNS rebinding) still names itself there, so the
    header is compared with the portal's own address, never with the request's ``Host``."""
    sent = request.headers.get("Origin")
    own = _origin(current_app.extensions["officesentry.config"].base_url)
    return sent is not None and (own is None or _origin(sent) != own)


def is_link_path(path: str) -> bool:
    """A page sent to somebody without an account: an auditor's pack, or what a client is asked to approve."""
    return path.startswith((LINK_PATH, APPROVAL_PATH))


def ignores_session(path: str) -> bool:
    """Whether requests to this path never read or set the session cookie: the API, the MCP server, links for
    auditors and the page a client reads before approving."""
    return is_token_path(path) or is_link_path(path)


def address() -> str:
    return (request.remote_addr or "")[:64]


def sign_in() -> None:
    """Who this request's token belongs to (``g.user``, ``g.api_token``), or why nobody (``g.api_refusal``)."""
    g.session_row = g.user = g.api_token = g.api_refusal = None
    on = tokens.assistants_enabled if request.path == MCP_PATH else tokens.enabled
    raw = secret_tokens.bearer(request)
    if g.get("public_demo"):
        g.api_refusal = "off"
        return
    if request.path == MCP_PATH and foreign_origin():
        g.api_refusal = "origin"  # before its token is looked at, so a page can't use up this address's tries
        return
    if request.path == MCP_PATH and (not raw or not on(g.db)) and not request.cookies:
        # Something got this far: the setup page says so (assistant_pages.reach). Never for a browser's request,
        # which is the only kind with cookies: a page that posts here for someone signed in changes nothing.
        tokens.note_knock(g.db)
    if not on(g.db):
        g.api_refusal = "off"
        return
    ip = address()
    path = secret_tokens.redact(request.path)
    # The token is looked up before the address is asked about: an assistant's provider sends every customer's
    # requests from the same few addresses, so a stranger's wrong tokens mustn't stop a token that works.
    here, elsewhere = (tokens.AT_MCP, ()) if request.path == MCP_PATH else (tokens.AT_API, tokens.AT_MCP)
    found = tokens.verify(g.db, raw, here) if raw else None
    if found is not None and found[0]["purpose"] == tokens.TEAM and not connections.stands(g.db, found[1]):
        found, raw = None, None  # its holder no longer vouches for it: refused, but nobody guessed anything
    elif found is None and raw and tokens.verify(g.db, raw, elsewhere):
        raw = None  # a real token in the wrong place is a mistake, not a guess
    if found is None:
        if (wait := tokens.refused_for(g.db, ip)) is not None:
            g.api_refusal, g.api_retry_after = "throttled", wait
            return
        g.api_refusal = "token"
        if raw:  # no token at all is a mistake, not a guess
            tokens.note_refusal(g.db, ip)
            audit_counted(g.db, "api_token_refused", ip, None, f"{request.method} {path}")
        return
    token, user = found
    tokens.touch(g.db, token, ip, assistant=request.path == MCP_PATH)
    if token["purpose"] == tokens.TEAM:
        # Never its holder: a stand-in that reads only what the connection was given (api/connections.py), with
        # the access that goes with it, worked out here once and never from a role.
        user = connections.principal(g.db, token)
        g.access = connections.access(g.db, token, user)
    tokens.count_use(g.db, token, user["username"], ip, f"{request.method} {path}")
    g.user, g.api_token = user, token
