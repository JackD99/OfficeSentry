"""Giving memory back after a large page, PDF or background job.

What a process used at its busiest stays with it unless something hands it back, for two reasons. A laid-out PDF is
hundreds of thousands of objects that point at each other, so they wait for Python's rarest sweep, which may be hours
away. And what Python has let go of stays with the C library, in case it's wanted again. One PDF of a client with
thousands of accounts left 400 MB behind, in a process that otherwise takes 100.

``give_back`` does both, once a process has grown enough to be worth the fraction of a second it takes.
"""

from __future__ import annotations

import ctypes
import gc
import os
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

WORTH_IT = 64 * 1024 * 1024  # how much a process has to have grown by before it gives any back

_STATM = Path("/proc/self/statm")
_giving = threading.Lock()
# What this process held after it last gave memory back: with nothing else going on, and at any time. While a large page
# is being made for someone else its memory is still wanted, and looking through it all again after each small page
# would only slow everybody down.
_at_rest = _last = 0


def in_use() -> int | None:
    """The bytes this process has to itself, or None where the system doesn't say (only Linux does)."""
    try:
        _size, resident, shared, *_rest = _STATM.read_text(encoding="utf-8").split()
        return (int(resident) - int(shared)) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError):
        return None


def _trim() -> None:
    try:
        ctypes.CDLL(None).malloc_trim(0)
    except (AttributeError, OSError, TypeError):  # not glibc: the C library keeps it
        pass


def give_back(at_rest: bool = False) -> bool:
    """Hand back what this process has finished with, if it has grown enough. ``at_rest`` says nothing else is going on
    in it, so what's left is what it needs. True when it did."""
    global _at_rest, _last
    used = in_use()
    if used is None or used - (_at_rest if at_rest else _last) < WORTH_IT:
        return False
    if not _giving.acquire(blocking=False):
        return False  # another thread is at it
    try:
        gc.collect()
        _trim()
        _last = in_use() or 0
        if at_rest:
            _at_rest = _last
        return True
    finally:
        _giving.release()


class GivesBack:
    """A WSGI app that gives memory back after an answer has been sent."""

    def __init__(self, app: Callable):
        self.app = app
        self._busy = 0
        self._lock = threading.Lock()

    def _done(self) -> None:
        with self._lock:
            self._busy -= 1
            at_rest = not self._busy
        give_back(at_rest)

    def __call__(self, environ: dict, start_response: Callable) -> Iterable[bytes]:
        from werkzeug.wsgi import ClosingIterator

        with self._lock:
            self._busy += 1
        try:
            body = self.app(environ, start_response)
        except BaseException:
            self._done()
            raise
        if isinstance(body, environ.get("wsgi.file_wrapper", ())):  # the server sends a file its own, quicker way
            self._done()
            return body
        return ClosingIterator(body, self._done)
