"""Asking a Microsoft Graph list for more fields than Office Sentry needs.

One field a client's Microsoft 365 doesn't take refuses the whole request, so the fields a report could do without
are asked for in groups that can be left out. What's stored then says which groups were answered: a field that's
there and empty means Microsoft has nothing for it, and one that isn't there means it was never read.
"""

from __future__ import annotations

import logging

from ..graph import GraphError, LicenseRequired
from .base import RunContext

log = logging.getLogger(__name__)


def read(ctx: RunContext, path: str, *groups: str, **params: str) -> tuple[list[dict], tuple[str, ...]]:
    """The list at ``path`` with every group of fields, or without the last of them if Microsoft refuses that, down
    to the first group alone. Returns the rows and the names of the fields that were answered."""
    for take in range(len(groups), 0, -1):
        fields = ",".join(groups[:take])
        try:
            return ctx.paged(ctx.graph.get_all(path, params={"$select": fields, **params})), tuple(fields.split(","))
        except LicenseRequired:
            raise
        except GraphError as exc:
            if exc.status != 400 or take == 1:
                raise
            log.warning("Tenant %s: reading %s without %s: %s", ctx.tenant["id"], path, groups[take - 1], exc)
    raise AssertionError("nothing to ask for")
