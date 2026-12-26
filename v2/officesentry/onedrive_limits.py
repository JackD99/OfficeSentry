"""Whose OneDrive Microsoft makes smaller in January 2027, and who has too much in it for the new limit.

Some plans come with a small OneDrive. Held together with certain plans that have none of their own, such as Copilot
or Clipchamp, Microsoft has been giving 1 TB by mistake. From early January to late January 2027 it puts each one back
to what its plan allows. An OneDrive over its limit is read-only until it's under it again.

Microsoft announced this in message centre post MC1567261 (24 November 2026), which has the limits below. What being
over the limit does is in its FAQ: https://learn.microsoft.com/sharepoint/site-storage-overquota-enforcement-faq

Plans are told apart by ID, because several share a name. Microsoft lists the IDs in its licensing reference and in the
script its post points to: https://pnp.github.io/script-samples/onedrive-overquota-report/README.html
Reads stored snapshots only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .snapshot import TenantSnapshot

GB = 1024**3
MISTAKEN = 1024 * GB  # the limit given by mistake
NEAR = 0.9  # share of the new limit that counts as close to it, as on the OneDrive check

# Plans with a small OneDrive, by service plan ID.
SMALL = {
    "902b47e5-dcb2-4fdc-858b-c63a90a2bdb9": 2 * GB,  # SharePoint Kiosk, in Microsoft 365 F1 and F3
    "7c156078-6e6c-46c7-adb0-83d1a671b591": 2 * GB,
    "4f88d6a3-c0be-4854-89e0-302bacd5b1c7": 2 * GB,
    "da792a53-cbc0-4184-a10d-e544dd34b3c1": 5 * GB,  # OneDrive Basic, in Visio
    "39be5b40-baea-4768-ac2f-c814be691b98": 5 * GB,
    "d2310dc8-4e1a-4c32-ba74-d18a378b0581": 5 * GB,
    "e51b74f5-07d8-46c2-9fad-dfc75a782427": 5 * GB,
    "93839697-a963-4cf8-9cac-fb71c4c07d7b": 5 * GB,
    "bf56428d-a479-4f5b-82cc-f788d6b5d449": 5 * GB,  # OneDrive Basic 3
    "4495894f-534f-41ca-9d3b-0ebf1220a423": 10 * GB,  # OneDrive Basic 2, in Teams Essentials and Teams Enterprise
    "ffa8818c-1a05-44e6-a2c5-0b2a1e2f572d": 10 * GB,  # SharePoint Plan 2A
    "f7e5b77d-f293-410a-bae8-f941f19fe680": 100 * GB,  # OneDrive for Business (Clipchamp)
}
# Plans that set off the mistake. Microsoft names four more (Copilot Stream, Syntex Seat, Viva Amplify and Viva
# Connections Premium) without publishing their IDs, so someone at 1 TB without one of these is to check.
SETS_OFF = {
    "0aedf20c-091d-420b-aadf-30c042609612",  # Microsoft 365 Copilot for SharePoint
    "a1ace008-72f3-4ea0-8dac-33b3a23a2472",  # Microsoft Clipchamp
    "430b908f-78e1-4812-b045-cf83320e7d5d",  # Microsoft Clipchamp Premium
}
# Any other plan with a OneDrive isn't in Microsoft's post, and most give 1 TB by right. Who holds one is left out.
LARGER = re.compile(
    r"SHAREPOINT(STANDARD|ENTERPRISE|LITE|_S_|_L_|ONLINE_MULTIGEO| PLAN)|ONEDRIVE(STANDARD|ENTERPRISE|LITE)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Shrinking:
    """Someone whose OneDrive gets a smaller limit."""

    upn: str
    used: int
    limit: int  # the new one
    sure: bool  # they hold a plan known to set off the mistake

    @property
    def over(self) -> bool:
        return self.used > self.limit

    @property
    def near(self) -> bool:
        return not self.over and self.used >= NEAR * self.limit


def amount(size: float) -> str:
    return f"{size / GB:,.1f} GB".replace(".0 GB", " GB") if size >= GB else f"{max(size / 1024**2, 1):,.0f} MB"


def _id(plan: dict) -> str:
    return str(plan.get("servicePlanId") or "").lower()


def _larger(plans: list[dict]) -> bool:
    return any(LARGER.match(str(p.get("servicePlanName") or "")) and _id(p) not in SMALL for p in plans)


def shrinking(snap: TenantSnapshot) -> tuple[list[Shrinking], int] | str:
    """Everyone whose OneDrive gets smaller, least room first, and how many people's plans or storage couldn't be
    read. Or why nobody's could be worked out."""
    skus, users = snap.objects("tenant_profile", "subscribed_sku"), snap.objects("users", "user")
    if skus is None or users is None:
        return "Users and Tenant profile haven't both been read"
    included = {
        s.get("skuId"): [p for p in s["servicePlans"] if isinstance(p, dict)]
        for s in skus
        if isinstance(s.get("servicePlans"), list)
    }
    held: dict[str, tuple[int, bool]] = {}
    unread = 0  # people whose plans can't be told
    for u in users:
        licences = u.get("skuIds") or []
        plans = [p for sku in licences for p in included.get(sku, ())]
        if _larger(plans):
            continue
        ids = {_id(p) for p in plans}
        known = all(sku in included for sku in licences)
        if small := [SMALL[i] for i in ids if i in SMALL]:
            # A licence that isn't in the client's list may allow more.
            held[str(u.get("userPrincipalName") or "").lower()] = max(small), known and bool(ids & SETS_OFF)
        elif not known:
            unread += 1
    if not held:
        return [], unread
    status = (snap.objects("sharepoint_usage", "usage_status") or [{}])[0]
    if not status.get("available"):
        return "SharePoint and OneDrive usage hasn't been read"
    if status.get("concealed"):
        return "Microsoft is hiding names in its usage reports, so storage can't be matched to people"
    out = []
    for r in snap.objects("sharepoint_usage", "onedrive") or []:
        upn, used, now = r.get("ownerPrincipalName"), r.get("storageUsed"), r.get("storageAllocated")
        if r.get("deleted") or upn not in held:
            continue
        limit, sure = held[upn]
        if now and (now <= limit or (not sure and now < MISTAKEN)):
            continue  # already at its plan's limit, or at one somebody chose
        if not isinstance(used, int | float):
            unread += 1  # Microsoft left it blank
            continue
        out.append(Shrinking(upn, int(used), limit, sure))
    return sorted(out, key=lambda s: (s.limit - s.used, s.upn)), unread
