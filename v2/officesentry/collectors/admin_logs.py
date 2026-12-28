"""Who changed what in Intune, on Cloud PCs, and in the systems Entra creates accounts in (``adminlogs/``).

Only for a client who has been told each of them is kept (``extra_data.py``), so it isn't collected at all for anybody
else, and saying nothing about the shared app's consent it's an ``addon``. The changes go in the activity history, never
in this run: it only holds how each log answered.
"""

from __future__ import annotations

from .. import clouds, extra_data
from ..adminlogs import read
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..text import plural
from .base import Collector, NothingToRead, RunContext, register
from .connection import awaiting, granted

KIND = "admin_log_status"
GONE = (400, 404)  # what Microsoft answers where Intune or Windows 365 was never set up


@register
class AdminLogs(Collector):
    key = "admin_logs"
    title = "Intune, Cloud PC and provisioning logs"
    description = (
        "Who changed what in Intune and on Cloud PCs, and the accounts Entra created or removed in other systems. Only "
        "for clients who have been told."
    )
    permissions = tuple(log.permission for log in read.LOGS)
    addon = True

    @classmethod
    def applies(cls, conn, tenant) -> bool:
        return bool({log.item for log in read.LOGS} & extra_data.kept(conn, tenant["id"]))

    def collect(self, ctx: RunContext) -> None:
        wanted = [log for log in read.LOGS if ctx.keeps_extra(log.item)]
        if not wanted:
            raise NothingToRead("The client hasn't been told about these logs, so Microsoft wasn't asked for them")
        # A row for each, whatever came of it: retention never clears a run that holds nothing.
        ctx.objects(KIND, [(log.store, {"state": self._read(ctx, log)}) for log in wanted])

    @staticmethod
    def _read(ctx: RunContext, log: read.Log) -> str:
        """How the log answered: read, waiting (for its permission), unavailable, failed, or off once it isn't kept."""
        if log is read.CLOUD_PCS and clouds.missing(clouds.of(ctx.tenant), "cloud_pcs"):
            return "unavailable"
        if awaiting(ctx, log.permission):
            ctx.log(f"{log.title}: waiting for the client to approve {log.permission}")
            return "waiting"
        try:
            got = read.Reader(ctx, log).run()
        except LicenseRequired as exc:
            ctx.log(f"{log.title}: the client's licences don't have it ({exc.message})")
            return "unavailable"
        except PermissionMissing as exc:
            if granted(ctx, log.permission):  # approved, so what's refused is the product
                ctx.log(f"{log.title}: the client doesn't have it ({exc.message})")
                return "unavailable"
            ctx.log(f"{log.title}: {log.permission} isn't approved yet ({exc.message})")
            return "waiting"
        except GraphError as exc:
            if exc.status in GONE:
                ctx.log(f"{log.title}: the client doesn't have it ({exc.message})")
                return "unavailable"
            ctx.warn(f"{log.title} couldn't be read: {exc.message}")
            return "failed"
        if got.stopped:
            ctx.log(f"{log.title}: switched off for this client on the way")
            return "off"
        if got.unclear:
            ctx.warn(
                f"{log.title}: {plural(got.unclear, 'record')} couldn't be understood, and nothing of them is kept"
            )
        if got.cut:
            ctx.warn(f"{log.title}: {plural(got.cut, 'hour')} held too much to read all of it")
        if got.failed is not None and not got.pages:
            ctx.warn(f"{log.title} couldn't be read: {got.failed.message}")
            return "failed"
        if got.failed is not None:
            ctx.warn(f"{log.title}: Microsoft didn't answer for part of it, which is read next time")
        ctx.log(f"{log.title}: {plural(got.new, 'new change')} from {plural(got.pages, 'page')}")
        return "read"
