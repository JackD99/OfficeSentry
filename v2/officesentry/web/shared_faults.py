"""What stopped the same way at most clients (``shared_faults.py``), said once where the team works (drawn by
``_shared_faults.html``): Today, the board, a client's Overview and Data collection, a run and a report that needs it.

For everyone on the team, like Microsoft's outages (``web/outages.py``), counted over the clients they're granted. A
client's own people never get it.
"""

from __future__ import annotations

from collections.abc import Iterable

from flask import g

from .. import shared_faults, support
from .access import can_open, is_staff

KNOWN_URL = "https://github.com/JackD99/OfficeSentry/blob/main/v2/docs/known-problems.md"


def everywhere() -> shared_faults.Found:
    """All of it, over every client: for judging one client's state, never for showing. Worked out once a request."""
    if "shared_faults" not in g:
        g.shared_faults = shared_faults.find(g.db)
    return g.shared_faults


def across(tenants) -> shared_faults.Found:
    """What to show of it over ``tenants``, which must be ones the person is granted."""
    return everywhere().only(t["id"] for t in tenants) if is_staff() else shared_faults.Found()


def at_client(tenant, collectors: Iterable[str] | None = None) -> shared_faults.Found:
    """What to show of it on one client's page, or on a report there that reads ``collectors``."""
    found = across([tenant])
    return found if collectors is None else found.reading(collectors)


def links() -> dict:
    """Where the message sends people: the public list, and the report to post for whoever can make one."""
    return {"known": KNOWN_URL, "report": can_open("support.index")}


def to_post(cfg, version: str) -> tuple[str, str] | None:
    """The ready-written public report of it (title, text), or None when nothing's stopped."""
    found = everywhere()
    return shared_faults.written(found, support.Redactor(support.names_to_hide(g.db, cfg)), version) if found else None
