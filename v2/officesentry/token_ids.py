"""The IDs of the tokens Microsoft gives this server, so that its own sign-ins can be told from anyone else's
(``own_app.py``).

Microsoft gives every token an ID and puts the same one in the client's sign-in log. It opens nothing, and nothing
else of a token is read or kept. ``note`` remembers one in memory, wherever a token is asked for; ``keep`` writes them
down, on a thread that has a database open. One lost when the worker stops only means that its sign-in is judged by
its address instead.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import threading
import uuid
from datetime import UTC, datetime, timedelta

from .db import iso, transaction, utcnow

KEPT = timedelta(days=10)  # longer than the collector looks back
MOST = 20_000  # waiting to be written down

_noted: dict[str, str] = {}  # ID -> when
_lock = threading.Lock()


def same_id(value) -> str | None:
    """A token's or sign-in's ID as one form, or None for anything else. Microsoft writes the same 16 bytes as a GUID
    (a sign-in's ``id``), as base64 of them (a token's ``uti``) and as base64 of the GUID's text
    (``uniqueTokenIdentifier``)."""
    if not isinstance(value, str) or not value:
        return None
    if guid := _guid(value):
        return guid
    try:
        raw = base64.b64decode(value.replace("-", "+").replace("_", "/") + "=" * (-len(value) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(raw) == 16:
        return str(uuid.UUID(bytes_le=raw))
    return _guid(raw.decode("ascii", "replace"))


def _guid(text: str) -> str | None:
    return text.lower() if re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", text) else None


def note(token: str) -> None:
    """Remember the ID of a token Microsoft has just given us. Never raises: Microsoft promises nothing about what's
    in one, and a sign-in mustn't fail over this."""
    try:
        body = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        token_id = same_id(claims.get("uti"))
    except Exception:
        return
    if token_id:
        with _lock:
            if len(_noted) < MOST:
                _noted[token_id] = utcnow()


def keep(conn) -> None:
    """Write down the IDs noted since the last call."""
    with _lock:
        waiting = dict(_noted)
    if not waiting:
        return
    with transaction(conn, immediate=True):
        conn.executemany("INSERT OR IGNORE INTO own_app_tokens (token_id, issued_at) VALUES (?, ?)", waiting.items())
    with _lock:
        for token_id in waiting:
            _noted.pop(token_id, None)


def prune(conn, now: datetime | None = None) -> None:
    before = (now or datetime.now(UTC)) - KEPT
    conn.execute("DELETE FROM own_app_tokens WHERE issued_at < ?", (iso(before),))
