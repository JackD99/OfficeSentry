"""Microsoft's own outages on the pages the team works from (``outages.py``, drawn by ``_outages.html``): Today, the
board, a client's Overview, a person's page, and the Clients page for someone who has no Today.

For everyone on the team, whether or not their role opens the Service health report, and only ever over the clients
they're granted: callers pass ``scoped_tenants()`` or a client from ``tenant_or_404()``. A client's own people don't
get it: they see service health when the report is shared with them.
"""

from __future__ import annotations

from flask import g

from .. import outages
from .access import is_staff


def across(tenants) -> outages.Across:
    return outages.across(g.db, tenants) if is_staff() else outages.Across()


def at_client(tenant) -> list[outages.Outage]:
    return outages.at_client(g.db, tenant) if is_staff() else []


def for_person(tenant, user: dict) -> list[outages.Outage]:
    return outages.for_person(g.db, tenant, user) if is_staff() else []
