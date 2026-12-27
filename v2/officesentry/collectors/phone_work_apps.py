"""Work apps on phones: each app an app protection policy looks after, who uses it, on what sort of phone and when it
last checked in with Intune.

Only for a client who has been told (``extra_data``). Until then nothing is asked and nothing is stored, and once it's
switched off the next collection stores nothing, which takes the last one's rows with it (``retention.LATEST_ONLY``).

Most of these phones are people's own, so what a phone is called is never asked for, and never kept if Microsoft sends
it anyway. The tag Microsoft gives a phone is only used to tell a person's phones apart: a number is stored in its
place, and its ID in Intune only when it's a device Intune manages.
"""

from __future__ import annotations

from ..devices import parse_ts
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..phone_work_apps import COLLECTOR, EXTRA, FAILED, OFF, READ, RECORDS, STATUS, UNAVAILABLE, WAITING
from ..snapshot import TenantSnapshot
from ..text import plural
from ..values import as_text, trimmed_or_none
from .base import Collector, RunContext, register
from .connection import awaiting, granted
from .intune_apps import GONE, IDENTIFIERS
from .intune_policies import APPS as PERMISSION

PATH = "/deviceAppManagement/managedAppRegistrations"
# Never ``deviceName``: a phone's name is its owner's choice, and often their own name.
FIELDS = (
    "id,userId,appIdentifier,applicationVersion,deviceType,platformVersion,deviceTag,managedDeviceId,azureADDeviceId,"
    "createdDateTime,lastSyncDateTime,flaggedReasons"
)
MAX_PAGES = 200


def platform(app: dict) -> str:
    """What the phone runs, going by the kind of app ID, or by the phone where Microsoft doesn't say."""
    said = f"{as_text((app.get('appIdentifier') or {}).get('@odata.type'))} {as_text(app.get('@odata.type'))}".lower()
    kind = as_text(app.get("deviceType")).lower()
    if "ios" in said or kind.startswith(("iphone", "ipad", "ipod")):
        return "iOS"
    if "android" in said or "android" in kind:
        return "Android"
    return "Windows" if "windows" in said or "windows" in kind else ""


def record(app: dict, phone: int, device: str | None) -> dict:
    found = app.get("appIdentifier") if isinstance(app.get("appIdentifier"), dict) else {}
    ident = next((i for f in (*IDENTIFIERS, "windowsAppId") if (i := trimmed_or_none(found.get(f)))), None)
    flagged = app.get("flaggedReasons")
    return {
        "app": ident,
        "version": trimmed_or_none(app.get("applicationVersion")),
        "platform": platform(app),
        "user": trimmed_or_none(app.get("userId")),
        "phone": phone,
        "type": trimmed_or_none(app.get("deviceType")),
        "system": trimmed_or_none(app.get("platformVersion")),
        "device": device,
        "since": trimmed_or_none(app.get("createdDateTime")),
        "last": trimmed_or_none(app.get("lastSyncDateTime")),
        "flags": [f for f in flagged if isinstance(f, str) and f != "none"] if isinstance(flagged, list) else None,
    }


@register
class PhoneWorkApps(Collector):
    key = COLLECTOR
    title = "Work apps on phones"
    description = (
        "Which work apps people use on phones under an app protection policy, the kind of phone and when each app last "
        "checked in, for clients who have been told. Never the phone's name or its other apps (needs Intune)."
    )
    permissions = (PERMISSION,)
    needs = ("intune",)

    def collect(self, ctx: RunContext) -> None:
        if not ctx.keeps_extra(EXTRA):
            self._status(ctx, OFF)  # a run that stores nothing at all would count as one to compare with for good
            return
        if ctx.capabilities.get("intune") is False:
            ctx.log("Tenant has no Intune licence; there are no protected work apps")
            self._status(ctx, UNAVAILABLE)
            return
        if awaiting(ctx, PERMISSION):
            ctx.log(f"Waiting for the client to approve {PERMISSION}; work apps on phones are skipped")
            self._status(ctx, WAITING)
            return
        try:
            result = self._list(ctx)
        except LicenseRequired as exc:
            ctx.log(f"Work apps on phones aren't available (Intune isn't set up): {exc.message}")
            self._status(ctx, UNAVAILABLE)
            return
        except PermissionMissing as exc:
            if granted(ctx, PERMISSION):  # approved, so the refusal is Intune's: it isn't set up
                ctx.log(f"Work apps on phones aren't available (Intune isn't set up): {exc.message}")
                self._status(ctx, UNAVAILABLE)
            else:
                ctx.log(f"Work apps on phones skipped: {PERMISSION} isn't approved yet ({exc.message})")
                self._status(ctx, WAITING)
            return
        except GraphError as exc:
            if exc.status in GONE:
                ctx.log(f"Work apps on phones aren't available for this tenant: {exc.message}")
                self._status(ctx, UNAVAILABLE)
            else:
                ctx.warn(f"Work apps on phones weren't readable: {exc.message}")
                self._status(ctx, FAILED)
            return
        rows = self._rows(ctx, [a for a in ctx.paged(result) if isinstance(a, dict) and trimmed_or_none(a.get("id"))])
        ctx.objects(RECORDS, rows)
        ctx.log(f"{plural(len(rows), 'work app')} on phones, for {plural(len({r['user'] for _, r in rows}), 'person')}")
        self._status(ctx, READ, truncated=result.truncated)

    @staticmethod
    def _status(ctx: RunContext, state: str, **extra) -> None:
        ctx.objects(STATUS, [("status", {"state": state, **extra})])

    @staticmethod
    def _list(ctx: RunContext):
        """Every record, asking by name for what's kept, or for all of it where Microsoft won't take that."""
        try:
            return ctx.graph.get_all(PATH, params={"$select": FIELDS}, version="beta", max_pages=MAX_PAGES)
        except LicenseRequired:
            raise
        except GraphError as exc:
            if exc.status != 400:
                raise
        return ctx.graph.get_all(PATH, version="beta", max_pages=MAX_PAGES)

    @staticmethod
    def _rows(ctx: RunContext, apps: list[dict]) -> list[tuple[str, dict]]:
        managed = TenantSnapshot(ctx.conn, ctx.tenant).objects("devices", "managed_device") or []
        by_id = {d["_id"].lower(): d["_id"] for d in managed}
        by_id.update({as_text(d.get("azureADDeviceId")).lower(): d["_id"] for d in managed if d.get("azureADDeviceId")})
        phones: dict[tuple[str, str], int] = {}
        newest: dict[tuple, tuple[str, dict]] = {}
        for app in sorted(apps, key=lambda a: a["id"]):
            # An app without a tag can't be told from the same person's others, so it's counted as one phone.
            tag = (as_text(app.get("userId")), as_text(app.get("deviceTag")) or as_text(app.get("deviceType")))
            phone = phones.setdefault(tag, len(phones) + 1)
            ids = (as_text(app.get(k)).lower() for k in ("managedDeviceId", "azureADDeviceId"))
            row = record(app, phone, next((by_id[i] for i in ids if i in by_id), None))
            # An app put back on the same phone leaves its earlier record behind: only the latest is about now.
            same = (row["app"], row["user"], phone)
            if same not in newest or _when(row) >= _when(newest[same][1]):
                newest[same] = (app["id"], row)
        return list(newest.values())


def _when(row: dict) -> float:
    last = parse_ts(row["last"])
    return last.timestamp() if last else 0.0
