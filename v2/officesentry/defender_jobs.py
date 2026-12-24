"""The Defender app's periodic job (registered through ``worker.JOB_MODULES``): it queues a ``defender_check`` task for
each client whose approval is due a look (``defender_app.due``). The task threads do the signing in."""

from __future__ import annotations

from datetime import UTC

from . import defender_app
from .schedule import periodic


@periodic("defender_checks")
def _check_job(ctx) -> None:
    now = ctx.now if ctx.now.tzinfo else ctx.now.replace(tzinfo=UTC)
    for tenant_id in defender_app.due(ctx.conn, now):
        defender_app.queue_check(ctx.conn, tenant_id)
