"""Windows 365 Cloud PCs: who has each, its plan and state, and when it was last used.

Needs CloudPC.Read.All, added in Office Sentry 2.8 (``permission_batch``): until the client approves it, nothing is
read and the status says waiting, so the run doesn't fail. The list is read from beta, which is the only place
Microsoft gives a Cloud PC's state and last sign-in; when beta doesn't answer, v1.0's shorter list is read and the
report says last use isn't available. Microsoft offers Windows 365 through Graph in the commercial cloud and GCC
High only (``clouds.CLOUDS``' ``missing``).
"""

from __future__ import annotations

from ..cloud_pcs import PERMISSION
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..text import plural
from .base import Collector, RunContext, register
from .connection import awaiting, granted

PATH = "/deviceManagement/virtualEndpoint/cloudPCs"
FIELDS = (
    "id",
    "displayName",
    "userPrincipalName",
    "servicePlanName",
    "provisioningPolicyName",
    "provisioningType",
    "imageDisplayName",
    "managedDeviceName",
    "gracePeriodEndDateTime",
)
# Only beta has these, and the last one only when it's asked for by name.
USE_FIELDS = ("status", "productType", "provisionedDateTime", "lastLoginResult", "lastLogoffDateTime")
GONE = (400, 404)  # Microsoft answers these where Windows 365 was never set up


def _text(value) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def cloud_pc(p: dict) -> dict:
    login = p.get("lastLoginResult")
    return {
        "name": _text(p.get("displayName")),
        "user": _text(p.get("userPrincipalName")),
        "plan": _text(p.get("servicePlanName")),
        "policy": _text(p.get("provisioningPolicyName")),
        "type": _text(p.get("provisioningType")),
        "image": _text(p.get("imageDisplayName")),
        "deviceName": _text(p.get("managedDeviceName")),
        "graceEnds": _text(p.get("gracePeriodEndDateTime")),
        "status": _text(p.get("status")),
        "product": _text(p.get("productType")),
        "provisioned": _text(p.get("provisionedDateTime")),
        "lastLogin": _text(login.get("time")) if isinstance(login, dict) else None,
        "lastLogoff": _text(p.get("lastLogoffDateTime")),
    }


@register
class CloudPcs(Collector):
    key = "cloud_pcs"
    title = "Windows 365 Cloud PCs"
    description = "Every Cloud PC, who it belongs to, its plan and state, and when it was last used."
    permissions = (PERMISSION,)

    def collect(self, ctx: RunContext) -> None:
        if awaiting(ctx, PERMISSION):
            ctx.log(f"Waiting for the client to approve {PERMISSION}; Cloud PCs are skipped")
            self._status(ctx, "waiting")
            return
        try:
            found, last_use = self._list(ctx)
        except LicenseRequired as exc:
            ctx.log(f"The tenant has no Windows 365: {exc.message}")
            self._status(ctx, "unavailable")
            return
        except PermissionMissing as exc:
            if granted(ctx, PERMISSION):  # approved, so the refusal is Windows 365's: the tenant doesn't have it
                ctx.log(f"The tenant has no Windows 365: {exc.message}")
                self._status(ctx, "unavailable")
            else:
                ctx.log(f"Cloud PCs skipped: {PERMISSION} isn't approved yet ({exc.message})")
                self._status(ctx, "waiting")
            return
        except GraphError as exc:
            if exc.status in GONE:
                ctx.log(f"The tenant has no Windows 365: {exc.message}")
                self._status(ctx, "unavailable")
            else:
                ctx.warn(f"Cloud PCs weren't readable: {exc.message}")
                self._status(ctx, "failed")
            return
        rows = [(p["id"], cloud_pc(p)) for p in found if isinstance(p, dict) and isinstance(p.get("id"), str)]
        ctx.objects("cloud_pc", rows)
        ctx.metric("cloud_pcs.count", len(rows))
        ctx.log(plural(len(rows), "Cloud PC"))
        self._status(ctx, "read", lastUse=last_use)

    @staticmethod
    def _list(ctx: RunContext) -> tuple[list, bool]:
        """Every Cloud PC, and whether Microsoft said when each was last used."""
        try:
            params = {"$select": ",".join(FIELDS + USE_FIELDS)}
            return ctx.paged(ctx.graph.get_all(PATH, params=params, version="beta")), True
        except (LicenseRequired, PermissionMissing):
            raise
        except GraphError as exc:
            ctx.log(f"Reading Cloud PCs from v1.0, without when each was last used: {exc.message}")
            return ctx.paged(ctx.graph.get_all(PATH, params={"$select": ",".join(FIELDS)})), False

    @staticmethod
    def _status(ctx: RunContext, state: str, **extra) -> None:
        ctx.objects("cloud_pc_status", [("status", {"state": state, **extra})])
