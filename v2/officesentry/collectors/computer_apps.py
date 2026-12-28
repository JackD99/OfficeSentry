"""Which apps are on each company-owned computer, with its memory and Windows edition.

Only for a client who has been told (``extra_data``). Until then nothing is asked and nothing is stored, and once it's
switched off the next collection stores nothing, which takes the last one's rows with it (``retention.LATEST_ONLY``).

Microsoft lists a device's apps one device at a time, and Intune renews most of them weekly, so each night reads the
computers that have waited longest (``computer_apps.nightly``) and carries the rest over. One that hasn't checked in
since it was last read is left alone: its answer can't have changed.

Company-owned computers only. Phones and tablets are never asked about. Who owns a computer is checked in the list of
devices and again in the answer itself, and one that isn't the company's any more loses its rows the same night.
"""

from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import quote

from .. import computer_apps as ca
from .. import extra_data, store
from ..devices import is_company, parse_ts
from ..graph import GraphError, LicenseRequired, PermissionMissing, unanswered
from ..snapshot import TenantSnapshot
from ..text import plural
from ..values import trimmed_or_none
from .base import Collector, RunContext, register

MANAGED = "/deviceManagement/managedDevices"
# Always with $select: without it Microsoft can answer with ``deviceActionResults``, which can hold a new passcode.
FIELDS = "id,managedDeviceOwnerType,physicalMemoryInBytes,skuFamily,skuNumber"
APP_FIELDS = "id,displayName,version,publisher,platform"
GIVE_UP = 5  # refusals in a row, with no answer yet, before the night's reading stops

Key = tuple[str, str, str, str]


class _Names:
    """A number for each app version, the same one every night, so a computer's row is short."""

    def __init__(self, stored: list[dict]):
        self.numbers: dict[Key, int] = {}
        for row in stored:
            if str(row.get("_id")).isdigit():
                self.numbers[self._key(row, "name")] = int(row["_id"])
        self.last = max(self.numbers.values(), default=0)

    @staticmethod
    def _key(app: dict, name: str) -> Key:
        return tuple(trimmed_or_none(app.get(k)) or "" for k in (name, "version", "publisher", "platform"))

    def number(self, app: dict) -> int | None:
        key = self._key(app, "displayName")
        if not key[0]:
            return None
        if key not in self.numbers:
            self.last += 1
            self.numbers[key] = self.last
        return self.numbers[key]

    def rows(self, used: set[int]) -> list[tuple[str, dict]]:
        fields = ("name", "version", "publisher", "platform")
        return [(str(n), dict(zip(fields, key, strict=True))) for key, n in self.numbers.items() if n in used]


def _positive(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


@register
class ComputerApps(Collector):
    key = ca.COLLECTOR
    title = "Apps on company computers"
    description = (
        "Which apps are on each company-owned computer, with its memory and Windows edition, for clients who have been "
        "told. Never phones, tablets or personal devices (needs Intune)."
    )
    permissions = ("DeviceManagementManagedDevices.Read.All",)
    needs = ("intune",)

    def collect(self, ctx: RunContext) -> None:
        if not ctx.keeps_extra(ca.EXTRA):
            self._status(ctx, ca.OFF)  # a run that stores nothing at all would count as one to compare with for good
            return
        if ctx.capabilities.get("intune") is False:
            ctx.log("Tenant has no Intune licence; there are no computers to read apps from")
            self._status(ctx, ca.UNAVAILABLE)
            return
        snap = TenantSnapshot(ctx.conn, ctx.tenant)
        managed = snap.objects("devices", "managed_device")
        if managed is None:
            ctx.log("Intune's devices haven't been read, so it isn't known which computers to ask about")
            self._status(ctx, ca.FAILED)
            return
        computers = {d["_id"]: d for d in managed if ca.eligible(d)}
        # Nothing is carried on from a reading somebody has asked to have deleted. It can still be there when the
        # client was told again straight away.
        gone = extra_data.why_not(snap, ca.EXTRA, self.key)
        last = None if gone else store.latest_run(ctx.conn, ctx.tenant["id"], self.key)
        earlier = store.run_objects(ctx.conn, last["id"], ca.APPS) if last else []
        kept = {
            d["_id"]: {k: v for k, v in d.items() if not k.startswith("_")}
            for d in earlier
            if d["_id"] in computers and isinstance(d.get("apps"), list)
        }
        self.names = _Names(store.run_objects(ctx.conn, last["id"], ca.NAMES) if last else [])
        self.expands = True
        state = self._read(ctx, computers, kept)
        ctx.objects(ca.APPS, list(kept.items()))
        ctx.objects(ca.NAMES, self.names.rows({n for d in kept.values() for n in d["apps"]}))
        self._status(ctx, state, computers=len(computers), read=len(kept))
        ctx.log(f"Apps are known for {len(kept)} of {plural(len(computers), 'company computer')}")

    @staticmethod
    def _status(ctx: RunContext, state: str, **counts: int) -> None:
        ctx.objects(ca.STATUS, [("status", {"state": state, **counts})])

    @staticmethod
    def _due(computers: dict[str, dict], kept: dict[str, dict]) -> list[str]:
        """Tonight's computers: those never read, then those read longest ago that have checked in since."""
        due = []
        for ident, device in computers.items():
            read = parse_ts(kept[ident].get("read")) if ident in kept else None
            seen = parse_ts(device.get("lastSyncDateTime"))
            if read is None or seen is None or seen > read:
                due.append((read is not None, read or datetime.min.replace(tzinfo=UTC), ident))
        return [ident for *_, ident in sorted(due)][: ca.nightly(len(computers))]

    def _read(self, ctx: RunContext, computers: dict[str, dict], kept: dict[str, dict]) -> str:
        """Ask about tonight's computers, and put what they answer in ``kept``. One that fails keeps its last answer
        and its date, so it's first in line the next night."""
        refused, answered, refusal = 0, 0, None
        for ident in self._due(computers, kept):
            if refused >= GIVE_UP and not answered:
                break
            now = datetime.now(UTC).isoformat(timespec="seconds")
            try:
                device, apps = self._ask(ctx, ident)
            except GraphError as exc:
                if exc.status == 404:  # it left Intune since the list was read
                    kept.pop(ident, None)
                    continue
                refused, refusal = refused + 1, exc
                if isinstance(exc, PermissionMissing | LicenseRequired):
                    break  # the same answer for every one
                ctx.missed("computer's apps", exc)
                continue
            answered += 1
            if not is_company(device):
                kept.pop(ident, None)
                continue
            found = {n for a in apps if isinstance(a, dict) and (n := self.names.number(a)) is not None}
            kept[ident] = {
                "read": now,
                "memory": _positive(device.get("physicalMemoryInBytes")),
                "edition": trimmed_or_none(device.get("skuFamily")),
                "sku": _positive(device.get("skuNumber")),
                "apps": sorted(found),
            }
        if isinstance(refusal, LicenseRequired) and not answered:
            ctx.log(f"The tenant's licences don't include the apps on each computer ({refusal.message})")
            return ca.UNAVAILABLE
        if refusal is not None and not unanswered(refusal):
            ctx.warn(f"Couldn't read the apps on {plural(refused, 'computer')}: {refusal.message}")
        return ca.FAILED if refusal is not None and not answered else ca.READ

    def _ask(self, ctx: RunContext, ident: str) -> tuple[dict, list[dict]]:
        """A computer and its apps: in one request, or in two where Microsoft won't answer both at once."""
        path = f"{MANAGED}/{quote(ident, safe='')}"
        if self.expands:
            try:
                expand = f"detectedApps($select={APP_FIELDS})"
                device = self._one(ctx, path, {"$select": FIELDS, "$expand": expand})
            except GraphError as exc:
                if exc.status != 400:
                    raise
            else:
                apps = device.get("detectedApps")
                if isinstance(apps, list) and not device.get("detectedApps@odata.nextLink"):
                    return device, apps
            self.expands = False
        device = self._one(ctx, path, {"$select": FIELDS})
        if not is_company(device):
            return device, []
        return device, ctx.paged(
            ctx.graph.get_all(f"{path}/detectedApps", params={"$select": APP_FIELDS}, version="beta")
        )

    @staticmethod
    def _one(ctx: RunContext, path: str, params: dict) -> dict:
        body = ctx.graph.get(path, params=params, version="beta")
        # Microsoft's page shows a device inside "value"; it usually comes without it.
        return body["value"] if isinstance(body.get("value"), dict) else body
