"""Reading what a permission batch added, for the collectors that need nothing else.

Until a client approves the batch, a collector must store why there's nothing rather than fail, and tell that apart
from a licence the tenant doesn't have and from a read that went wrong. ``read_all`` answers the list and one of the
states below; the report turns the state into words (``reports/batch_states.py``).
"""

from __future__ import annotations

from .. import clouds
from ..graph import GraphError, LicenseRequired, PermissionMissing
from .base import RunContext
from .connection import awaiting

READ, WAITING, UNLICENSED, UNAVAILABLE, FAILED = "read", "waiting", "unlicensed", "unavailable", "failed"


def read_all(ctx: RunContext, permission: str, what: str, path: str, params: dict, max_pages: int):
    """``(items, state, truncated)`` for a list that needs ``permission``. ``what`` names it in the run's log."""
    if awaiting(ctx, permission):
        ctx.log(f"Waiting for the client to approve {permission}; {what} skipped")
        return [], WAITING, False
    try:
        result = ctx.graph.get_all(path, params=params, max_pages=max_pages)
    except LicenseRequired as exc:
        ctx.log(f"The tenant's licences don't include {what} ({exc.message})")
        return [], UNLICENSED, False
    except PermissionMissing as exc:  # a new permission, so a refusal means it isn't approved yet
        if permission in clouds.of(ctx.tenant).no_permissions:  # or, in a cloud without it, never asked for
            ctx.log(f"This cloud doesn't offer {what} ({exc.message})")
            return [], UNAVAILABLE, False
        ctx.log(f"{permission} isn't approved yet; {what} skipped ({exc.message})")
        return [], WAITING, False
    except GraphError as exc:
        ctx.warn(f"Couldn't read {what}: {exc.message}")
        return [], FAILED, False
    return [i for i in ctx.paged(result) if isinstance(i, dict)], READ, result.truncated
