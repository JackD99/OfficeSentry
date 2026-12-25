"""Random secrets that stand for a person: shown once, stored as a digest, recognisable when they leak.

A secret is ``os_<kind>_`` and 43 URL-safe characters (256 bits). Only its SHA-256 digest is stored, and lookups
are by digest, so nothing compares secrets character by character. ``PATTERN`` finds any kind in free text, for
the support package and the logs.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass

KINDS = ("api", "inv", "link", "mcp", "team")
PATTERN = re.compile(r"os_(api|inv|link|mcp|team)_[A-Za-z0-9_-]{43}")
# The signed address of the page a client reads before approving (web/onboarding.page), which needs no account.
_APPROVAL = re.compile(r"(/approval/)[0-9]+-[0-9]+\.[A-Za-z0-9_-]+")
_EXACT = re.compile(r"^os_(api|inv|link|mcp|team)_[A-Za-z0-9_-]{43}$")


@dataclass(frozen=True)
class Issued:
    secret: str
    digest: str
    hint: str  # the last four characters, for lists


def issue(kind: str) -> Issued:
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}")
    secret = f"os_{kind}_{secrets.token_urlsafe(32)}"
    return Issued(secret, digest(secret), secret[-4:])


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def kind_of(secret: str | None) -> str | None:
    """The secret's kind, or None for anything malformed (so a lookup never runs on junk)."""
    match = _EXACT.match(secret or "")
    return match.group(1) if match else None


def bearer(request) -> str | None:
    """The token from ``Authorization: Bearer <token>`` only: never a query string, form, cookie or other header."""
    scheme, _, value = (request.headers.get("Authorization") or "").strip().partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


def redact(text: str) -> str:
    text = _APPROVAL.sub(r"\1[address removed]", text)
    return PATTERN.sub(lambda m: f"[os_{m.group(1)} removed]", text)
