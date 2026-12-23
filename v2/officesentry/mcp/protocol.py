"""MCP's messages over HTTP, as JSON-RPC 2.0: reading one, checking it, and wrapping the answer.

Two generations of clients are served from the one address, neither with a session:

* **Modern** (``MODERN``, 2026-07-28 and later): every request names its version and what the client can do in
  ``params._meta``, and repeats the version, the method and the tool's name in headers, which must match the
  body. ``server/discover`` says what the server offers.
* **Legacy** (``LEGACY``): the client says ``initialize`` first. No session id is handed out, so the next request
  stands on its own too: signing in is the token's job, on every request.

``read`` turns a body into a ``Message`` and ``check`` settles which generation it speaks; both raise ``Refusal``
with the HTTP status and JSON-RPC error the specification asks for. Messages come one to a request: the lists of
messages that only 2025-03-26 allowed are refused, so one request is always one call to the rate limit.

Specification: https://modelcontextprotocol.io/specification/2026-07-28
"""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass, field

MODERN = ("2026-07-28",)
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26")
VERSIONS = MODERN + LEGACY  # newest first

MAX_BODY = 64 * 1024  # bytes: a call is a tool's name and a few arguments
MAX_ID = 200  # characters of a request id, which is sent back

META = "io.modelcontextprotocol/"
CACHE_MS = 60 * 60 * 1000  # how long a client may keep the list of tools, which only changes with a release

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022


class Refusal(Exception):
    """A message that gets a JSON-RPC error: ``status`` is the HTTP status it goes out with."""

    def __init__(self, status: int, code: int, message: str, data: dict | None = None, id=None):
        super().__init__(message)
        self.status, self.code, self.message, self.data, self.id = status, code, message, data, id


@dataclass
class Message:
    method: str
    id: str | int | None  # None for a notification, which gets no answer
    params: dict = field(default_factory=dict)
    modern: bool = False

    @property
    def meta(self) -> dict:
        found = self.params.get("_meta")
        return found if isinstance(found, dict) else {}


def sendable(text: str) -> bool:
    """Whether ``text`` can be written as UTF-8 (JSON can spell half of a surrogate pair, which can't)."""
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


def _no_constant(name: str):
    raise ValueError(name)  # NaN and Infinity aren't JSON


def read(raw: bytes) -> Message:
    """The one message in a request's body."""
    try:
        body = json.loads(raw.decode("utf-8"), parse_constant=_no_constant)
    except (ValueError, RecursionError):  # not UTF-8, not JSON, a number with thousands of digits, nested too deep
        raise Refusal(400, PARSE_ERROR, "The body isn't valid JSON.") from None
    if isinstance(body, list):
        raise Refusal(400, INVALID_REQUEST, "Send one message in each request.")
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not isinstance(body.get("method"), str):
        raise Refusal(400, INVALID_REQUEST, "The body isn't a JSON-RPC 2.0 request.")
    mid = body.get("id")
    if "id" in body and not (
        (isinstance(mid, int) and not isinstance(mid, bool))
        or (isinstance(mid, str) and len(mid) <= MAX_ID and sendable(mid))
    ):
        raise Refusal(400, INVALID_REQUEST, "A request's id is a whole number or a short string.")
    params = body.get("params", {})
    if not isinstance(params, dict):
        raise Refusal(400, INVALID_PARAMS, "params is an object.", id=mid)
    return Message(body["method"], mid, params)


def _decoded(value: str | None) -> str | None:
    """A header's value, decoded when it was sent as ``=?base64?...?=`` (a name that isn't plain ASCII)."""
    if value is None or not (value.startswith("=?base64?") and value.endswith("?=")):
        return value
    try:
        return base64.b64decode(value[9:-2], validate=True).decode()
    except (binascii.Error, ValueError):
        return None


def check(message: Message, version: str | None, method: str | None, name: str | None) -> None:
    """Settle which generation of the protocol ``message`` speaks (``message.modern``), from its body and its
    ``MCP-Protocol-Version``, ``Mcp-Method`` and ``Mcp-Name`` headers, or raise ``Refusal``."""
    named = message.meta.get(META + "protocolVersion")
    if named is None and version not in MODERN:
        # ``initialize`` settles the version, so whatever header came with it doesn't matter yet.
        if version is not None and version not in LEGACY and message.method != "initialize":
            raise _unsupported(version, message.id)
        return
    if message.id is None:
        message.modern = True
        return  # no headers are defined for a notification, and none of them does anything here
    if named is None or not isinstance(named, str):
        raise Refusal(400, INVALID_PARAMS, f"params._meta must name the {META}protocolVersion.", id=message.id)
    if version != named:
        raise _mismatch("MCP-Protocol-Version", message.id)
    if named not in VERSIONS:
        raise _unsupported(named, message.id)
    if named in LEGACY:
        return
    if method != message.method:
        raise _mismatch("Mcp-Method", message.id)
    if not isinstance(message.meta.get(META + "clientCapabilities"), dict):
        raise Refusal(400, INVALID_PARAMS, f"params._meta must give the {META}clientCapabilities.", id=message.id)
    if message.method == "tools/call" and (name is None or _decoded(name) != message.params.get("name")):
        raise _mismatch("Mcp-Name", message.id)
    message.modern = True


def _mismatch(header: str, mid) -> Refusal:
    return Refusal(400, HEADER_MISMATCH, f"The {header} header is missing or doesn't match the body.", id=mid)


def _unsupported(asked: str, mid) -> Refusal:
    data = {"supported": list(VERSIONS), "requested": asked[:40]}
    return Refusal(400, UNSUPPORTED_VERSION, "Unsupported protocol version", data, id=mid)


def error(refusal: Refusal) -> dict:
    """``refusal`` as the JSON-RPC answer, without an id when the request's wasn't read."""
    body: dict = {"code": refusal.code, "message": refusal.message}
    if refusal.data is not None:
        body["data"] = refusal.data
    return {"jsonrpc": "2.0", **({} if refusal.id is None else {"id": refusal.id}), "error": body}


def result(message: Message, body: dict, server: dict) -> dict:
    """``body`` as the answer to ``message``; a modern client is also told which server answered."""
    if message.modern:
        body = {"resultType": "complete", **body, "_meta": {META + "serverInfo": server}}
    return {"jsonrpc": "2.0", "id": message.id, "result": body}


def cacheable(message: Message, body: dict) -> dict:
    """``body``, the same for everyone until the next release, with how long a modern client may keep it."""
    return {**body, "ttlMs": CACHE_MS, "cacheScope": "public"} if message.modern else body


def negotiated(params: dict) -> str:
    """The version ``initialize`` settles on: the client's when it's served, else the newest that starts so."""
    asked = params.get("protocolVersion")
    return asked if isinstance(asked, str) and asked in LEGACY else LEGACY[0]
