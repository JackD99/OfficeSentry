"""Signing in with an API token instead of a browser's session.

Requests to ``PATHS`` (the read-only API, ``web/api.py``) never read or set the session cookie and aren't
checked for a CSRF token: the only way in is a personal access token (``api/tokens.py``) in an
``Authorization: Bearer <token>`` header (``secret_tokens.bearer``), never in the address, since addresses end
up in logs. ``access.load_user`` calls ``sign_in`` for them instead of reading the session or signing in the
public demo's visitor, so ``g.user`` is the token's owner or nobody, and ``@needs``, ``can()`` and
``tenant_or_404`` answer exactly as they would on that person's own pages.

When nobody is signed in, ``g.api_refusal`` says why: ``off`` (an admin hasn't turned the API on, or this is
the public demo, where it never is), ``throttled`` (this address sent too many tokens that didn't work;
``g.api_retry_after`` seconds) or ``token`` (missing, wrong, expired, revoked, or its account is disabled, gone
or a client's: one answer for all, so a guess learns nothing). A token that didn't work is counted per address
(``tokens.note_refusal``) and in the activity log per address and hour (``api_token_refused``); the token itself
is never stored or logged. Each request that works is counted per token, address and hour (``api_used``).
"""

from __future__ import annotations

from flask import g, request

from .. import secret_tokens
from ..api import tokens
from ..db import audit_counted

PATHS = ("/api/",)


def is_token_path(path: str) -> bool:
    return path.startswith(PATHS)


def address() -> str:
    return (request.remote_addr or "")[:64]


def sign_in() -> None:
    """Who this request's token belongs to (``g.user``, ``g.api_token``), or why nobody (``g.api_refusal``)."""
    g.session_row = g.user = g.api_token = g.api_refusal = None
    if g.get("public_demo") or not tokens.enabled(g.db):
        g.api_refusal = "off"
        return
    ip = address()
    if (wait := tokens.refused_for(g.db, ip)) is not None:
        g.api_refusal, g.api_retry_after = "throttled", wait
        return
    path = secret_tokens.redact(request.path)
    raw = secret_tokens.bearer(request)
    found = tokens.verify(g.db, raw) if raw else None
    if found is None:
        g.api_refusal = "token"
        if raw:  # no token at all is a mistake, not a guess
            tokens.note_refusal(g.db, ip)
            audit_counted(g.db, "api_token_refused", ip, None, f"{request.method} {path}")
        return
    token, user = found
    tokens.touch(g.db, token, ip)
    tokens.count_use(g.db, token, user["username"], ip, f"{request.method} {path}")
    g.user, g.api_token = user, token
