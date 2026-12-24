"""Azure's hourly look for the roles clients have been asked for (``azure.py``). Apart from it because the collectors
use that module, and the schedule uses them."""

from __future__ import annotations

from datetime import UTC

from . import azure
from .schedule import periodic


@periodic("azure_checks")
def _check_job(ctx) -> None:
    now = ctx.now if ctx.now.tzinfo else ctx.now.replace(tzinfo=UTC)
    for tenant_id in azure.due(ctx.conn, now):
        azure.queue_check(ctx.conn, tenant_id)
