"""Every PSA Office Sentry can make tickets in (``ticketing.Desk``), in the order they're shown."""

from __future__ import annotations

from . import autotask, connectwise, halopsa
from .ticketing import Desk

DESKS: tuple[Desk, ...] = (autotask.DESK, connectwise.DESK, halopsa.DESK)
CLIENT_KEYS = tuple(key for desk in DESKS for key in desk.client_keys)
ENCRYPTED_KEYS = tuple(key for desk in DESKS for key in desk.encrypted_keys)


def connected(conn) -> list[Desk]:
    """Those whose keys are saved, whether or not tickets are on."""
    return [d for d in DESKS if d.credentials_saved(d.settings(conn))]
