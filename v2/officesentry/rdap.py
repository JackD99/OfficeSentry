"""Asking a domain registry about one name (RDAP, RFC 9082): a single GET to an address from ``registries.json``.

``ask`` is the only thing here that touches the network. What it may reach and what an answer may do are limited:

* The address is the shipped list's, plus the name, which ``domain_names.lookup`` made sure is only a domain name.
* ``outbound.get`` refuses internal addresses, follows no redirect, and limits an answer's size and the time all of it
  takes. Links in an answer are never followed.
* ``Pace`` spaces requests out over every thread, and leaves a registry alone for as long as it asks to be.

Errors are one of ``domain_names.REASONS``. They never hold the name or any of the answer, so neither reaches a log.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests

from . import outbound
from .domain_names import Lookup, Unreadable, read

SECONDS = 10  # for one request, all of it
MAX_BYTES = 256 * 1024
# A neutral name: ours would tell every registry what runs at this address.
HEADERS = {"User-Agent": "rdap-client", "Accept": "application/rdap+json"}

APART = 2.0  # seconds between two requests to one registry, whichever clients they're for
DAILY = 400  # requests a day to one registry; the strictest limit published is 1,000
PAUSE = 3600.0  # after a 429 that doesn't say how long to wait...
LONGEST_PAUSE = 86400.0  # ...and the most one that does is believed


class NotFound(Exception):
    """The registry has no record of the name."""


class NoAnswer(Exception):
    """``reason`` is a key of ``domain_names.REASONS``."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Pace:
    """When each registry may be asked next. One for the whole process, since registries count by address."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._next: dict[str, float] = {}
        self._paused: dict[str, float] = {}
        self._asked: dict[str, list[float]] = {}

    def turn(self, host: str, patience: float) -> bool:
        """Wait for this registry's next turn, ``patience`` seconds at most. False: not now, so don't ask."""
        with self._lock:
            now = self._clock()
            lately = [at for at in self._asked.get(host, ()) if now - at < 86400]
            at = max(now, self._next.get(host, now))
            if len(lately) >= DAILY or self._paused.get(host, 0) > now or at - now > patience:
                self._asked[host] = lately
                return False
            self._asked[host] = [*lately, at]
            self._next[host] = at + APART
        if at > now:
            self._sleep(at - now)
        return True

    def pause(self, host: str, seconds: float) -> None:
        with self._lock:
            until = self._clock() + min(max(seconds, APART), LONGEST_PAUSE)
            self._paused[host] = max(until, self._paused.get(host, 0))


PACE = Pace()


def host_of(found: Lookup) -> str:
    return urlsplit(found.url).hostname or ""


def _wait_asked(value: str | None) -> float:
    """Seconds a ``Retry-After`` header asks for: a number, or a date."""
    value = (value or "").strip()
    if value.isascii() and value.isdigit():
        return float(value[:9])
    try:
        when = parsedate_to_datetime(value)
        return max(0.0, (when.replace(tzinfo=when.tzinfo or UTC) - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return PAUSE


def ask(found: Lookup) -> dict:
    """What the registry says about ``found.name`` (``domain_names.read``). Raises ``NotFound`` or ``NoAnswer``.
    The caller waits for ``PACE.turn`` first."""
    try:
        answer = outbound.get(f"{found.url}domain/{found.name}", seconds=SECONDS, max_bytes=MAX_BYTES, headers=HEADERS)
    except outbound.NotPublic:
        raise NoAnswer("private") from None
    except outbound.TooLarge:
        raise NoAnswer("unreadable") from None
    except (outbound.LookupFailed, outbound.TooSlow, requests.exceptions.RequestException, OSError, ValueError):
        raise NoAnswer("unreachable") from None
    if answer.status == 404:
        raise NotFound
    if answer.status == 429:
        PACE.pause(host_of(found), _wait_asked(answer.headers.get("retry-after")))
        raise NoAnswer("busy")
    if 300 <= answer.status < 400:
        raise NoAnswer("elsewhere")
    if answer.status != 200:
        raise NoAnswer("refused" if answer.status in (401, 403) else "unreachable")
    try:
        return read(json.loads(answer.body), found.name)
    except (Unreadable, ValueError, RecursionError, TypeError, AttributeError, OverflowError):
        raise NoAnswer("unreadable") from None
