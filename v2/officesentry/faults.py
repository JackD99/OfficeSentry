"""What stopped a collection, or part of it, kept with the run (``runs.faults``) so that the same failure at another
client can be recognised (``shared_faults.py``): Microsoft's answer and the call it was to, or where our own code gave
up on an answer. What only the client or this server can put right isn't kept.
"""

from __future__ import annotations

import json
import re
import sqlite3
import traceback
from collections.abc import Iterable
from pathlib import Path

import requests

from .graph import LicenseRequired

SAID = 300  # characters of Microsoft's message that are kept
CHANGED, REFUSED, DOWN, SILENT, OURS = "changed", "refused", "down", "silent", "ours"
PACKAGE = Path(__file__).parent


def of(exc: BaseException) -> dict | None:
    """What to keep of a failure that another client could share, or None for one that's this client's or this
    server's to put right."""
    status = getattr(exc, "status", None)
    if isinstance(status, int) and isinstance(getattr(exc, "code", None), str):  # one of Microsoft's answers
        if isinstance(exc, LicenseRequired) or type(exc).__name__ in ("DefenderUnlicensed", "ArmNotRegistered"):
            return None
        kind = _kind(status, exc.code)
        if kind is None:
            return None
        what = str(exc).split(": ", 1)[0]  # "Graph 400 BadRequest"
        return {"kind": kind, "what": what, "where": getattr(exc, "asked", ""), "said": _said(exc)}
    if isinstance(exc, requests.exceptions.JSONDecodeError):
        pass  # an OSError by descent, but it's an answer that wasn't JSON
    elif isinstance(exc, (sqlite3.Error, OSError, MemoryError)):
        return None
    if type(exc).__module__.startswith("officesentry"):
        return None  # one of ours that says what's missing (no app connection, nothing to read)
    return {"kind": OURS, "what": type(exc).__name__, "where": _place(exc), "said": ""}


def _kind(status: int, code: str) -> str | None:
    if status == 401 or status == 429:  # sign-in, or this app's own number of requests
        return None
    if status == 403:
        return REFUSED
    if status == 0:
        return SILENT
    if status >= 500:
        # A proxy in between answers without Microsoft's error, and is this server's.
        return SILENT if code == "unknown" else DOWN
    return CHANGED


def _said(exc) -> str:
    return re.sub(r"\s+", " ", str(getattr(exc, "message", ""))).strip()[:SAID]


def _place(exc: BaseException) -> str:
    """Where in our code it stopped, as "collectors/groups.py, line 120": never what it held, which is a client's."""
    ours = [f for f in traceback.extract_tb(exc.__traceback__) if Path(f.filename).is_relative_to(PACKAGE)]
    frame = next((f for f in reversed(ours) if "collectors" in Path(f.filename).parts), ours[-1] if ours else None)
    if frame is None:
        return ""
    return f"{Path(frame.filename).relative_to(PACKAGE).as_posix()}, line {frame.lineno}"


def key(fault: dict) -> str:
    """What makes two faults the same one."""
    return f"{fault['what']} · {fault['where']}"


def packed(faults: Iterable[dict]) -> str:
    """For ``runs.faults``: each different one once."""
    return json.dumps(list({key(f): {"key": key(f), **f} for f in faults}.values()))


def kept(run) -> list[dict]:
    try:
        found = json.loads(run["faults"] or "[]")
    except ValueError:
        return []
    return [f for f in found if isinstance(f, dict) and f.get("key")] if isinstance(found, list) else []
