"""Windows 365 Cloud PC helpers shared by the report and the check: when each was last used, whether it's going to
waste, and what it costs.

A Cloud PC counts as not being used when its last sign-in was ``UNUSED_DAYS`` or more ago, or its user's account is
blocked or gone. One Microsoft has no sign-in for isn't counted: it may be new, or Microsoft may not have said.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from .devices import parse_ts
from .snapshot import TenantSnapshot
from .text import day

COLLECTOR = "cloud_pcs"
PERMISSION = "CloudPC.Read.All"  # added in 2.8
UNUSED_DAYS = 30

STATUS = {
    "notProvisioned": "Not set up",
    "pendingProvision": "Waiting to be set up",
    "preparing": "Being set up",
    "provisioning": "Being set up",
    "provisioned": "Ready",
    "provisionedWithWarnings": "Ready, with warnings",
    "inGracePeriod": "In its grace period",
    "deprovisioning": "Being removed",
    "failed": "Failed",
    "resizing": "Resizing",
    "resizePendingLicense": "Waiting for a licence to resize",
    "restoring": "Being restored",
    "movingRegion": "Moving region",
}
CHANGING = "Changing"  # a state Microsoft added since, or a short-lived one
NOT_KNOWN = "Not known"
FAILED, GRACE = STATUS["failed"], STATUS["inGracePeriod"]

# What the user's account has to do with it.
BLOCKED, MISSING = "blocked", "missing"


def status(snap: TenantSnapshot) -> dict | None:
    """What the last collection read: ``state`` and whether last use came with it. None when never collected."""
    rows = snap.objects(COLLECTOR, "cloud_pc_status")
    if rows is None:
        return None
    return rows[0] if rows and isinstance(rows[0], dict) else {}


@dataclass(frozen=True)
class Size:
    kind: str  # enterprise | business | shared
    cpus: int
    memory: int  # GB
    disk: int  # GB


_KINDS = {
    "e": "enterprise",
    "enterprise": "enterprise",
    "b": "business",
    "business": "business",
    "s": "shared",
    "shared": "shared",
    "f": "shared",
    "frontline": "shared",
}
# "Cloud PC Enterprise 2vCPU/4GB/64GB", and the licences' part numbers: "CPC_E_2C_4GB_64GB",
# "CPC_B_2C_4RAM_64GB_WHB", "Windows_365_S_2vCPU_4GB_64GB" and "Windows_365_Business_16_vCPU,_64_GB,_1_TB".
_SIZE = re.compile(
    r"(?:^|[\s_])(e|enterprise|b|business|s|shared|f|frontline)(?:[\s_]+use)?[\s_]+"
    r"(\d+)[\s_]*(?:vcpu|c)[\s_,/]+(\d+)[\s_]*(?:gb|ram)[\s_,/]+(\d+)[\s_]*(gb|tb)",
    re.IGNORECASE,
)


def size(name) -> Size | None:
    """The size in a Cloud PC's plan name or a Windows 365 licence's part number, or None for anything else."""
    found = _SIZE.search(name) if isinstance(name, str) else None
    if found is None:
        return None
    kind, cpus, memory, disk, unit = found.groups()
    return Size(_KINDS[kind.lower()], int(cpus), int(memory), int(disk) * (1024 if unit.lower() == "tb" else 1))


def licence_name(part_number: str) -> str:
    """A Windows 365 licence's name from its part number ("CPC_B_2C_8GB_128GB" is "Windows 365 Business 2 vCPU, 8 GB,
    128 GB"), or "" for any other licence."""
    if not part_number.startswith(("CPC_", "Windows_365_")) or (s := size(part_number)) is None:
        return ""
    disk = f"{s.disk // 1024} TB" if s.disk >= 1024 else f"{s.disk} GB"
    name = f"Windows 365 {s.kind.title()} {s.cpus} vCPU, {s.memory} GB, {disk}"
    return name + (" (Windows Hybrid Benefit)" if part_number.endswith("_WHB") else "")


@dataclass
class CloudPc:
    id: str
    name: str
    user: str
    plan: str
    row: dict = field(repr=False)
    account: str = ""  # "", BLOCKED or MISSING
    sku_ids: tuple = ()  # the licences its user holds

    @property
    def last_used(self) -> datetime | None:
        """The later of the last sign-in and sign-out Microsoft gives; None when it gives neither."""
        times = [t for t in (parse_ts(self.row.get("lastLogin")), parse_ts(self.row.get("lastLogoff"))) if t]
        return max(times, default=None)

    @property
    def state(self) -> str:
        value = self.row.get("status")
        if not isinstance(value, str) or value == "unknown":
            return NOT_KNOWN
        return STATUS.get(value, CHANGING)

    @property
    def usable(self) -> bool:
        """Somebody could be signing in to it: it isn't still being set up, failed or on its way out."""
        return self.row.get("status") in (None, "unknown", "provisioned", "provisionedWithWarnings")

    @property
    def shared(self) -> bool:
        """A Frontline Cloud PC, whose licence covers several: there's no price for this one alone."""
        return str(self.row.get("type") or "").startswith("shared") or self.row.get("product") == "frontline"

    @property
    def leaving(self) -> datetime | None:
        """When Microsoft removes it, while it's in its grace period."""
        return parse_ts(self.row.get("graceEnds")) if self.state == GRACE or self.row.get("status") is None else None

    def unused(self, now: datetime) -> str:
        """Why nobody needs it as it is, or "" when somebody does, it isn't known or it's already going."""
        if self.leaving or self.state in (GRACE, STATUS["deprovisioning"]):
            return ""
        if self.account == BLOCKED:
            return "Its user's account is blocked"
        if self.account == MISSING:
            return "Its user's account no longer exists"
        used = self.last_used
        if used is None or (now - used).days < UNUSED_DAYS:
            return ""
        return f"Not used since {day(used.date().isoformat())}"


def cloud_pcs(snap: TenantSnapshot) -> list[CloudPc]:
    """Every Cloud PC, by name, with what Users says about the person it belongs to."""
    users = snap.objects("users", "user")
    people = {
        u["userPrincipalName"].lower(): u
        for u in users or []
        if isinstance(u.get("userPrincipalName"), str) and u["userPrincipalName"]
    }
    out = []
    for r in snap.objects(COLLECTOR, "cloud_pc") or []:
        upn = r.get("user") if isinstance(r.get("user"), str) else ""
        person = people.get(upn.lower())
        account, skus = "", ()
        if person is not None:
            account = BLOCKED if person.get("accountEnabled") is False else ""
            held = person.get("skuIds")
            skus = tuple(held) if isinstance(held, list) else ()
        elif upn and people:
            account = MISSING
        name = r.get("name") or r.get("deviceName") or "Unnamed Cloud PC"
        out.append(CloudPc(r["_id"], name, upn, r.get("plan") or "", r, account, skus))
    return sorted(out, key=lambda c: (c.name.lower(), c.id))


def price(pc: CloudPc, skus: list[dict], prices: dict[str, float]) -> float | None:
    """What the licence behind a Cloud PC costs a month: the subscribed licence of its size, the one its user holds
    where the tenant has two (with and without Windows Hybrid Benefit). None when there's no telling."""
    wanted = size(pc.plan)
    # Dev Box and Power Automate machines are in the same list, but aren't billed as Windows 365.
    if wanted is None or pc.shared or pc.row.get("product") not in (None, "enterprise", "business"):
        return None
    same = [s for s in skus if size(s.get("skuPartNumber")) == wanted]
    held = [s for s in same if s.get("skuId") in pc.sku_ids]
    found = {prices.get(s["skuPartNumber"]) for s in held or same}
    return found.pop() if len(found) == 1 else None
