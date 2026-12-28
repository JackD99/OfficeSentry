"""Subscriptions for the demos' licences, renewing at different times, and the number one client has already agreed.
Northwind's email and Office licences renew together in a few weeks, which is what the page to prepare them is for."""

from __future__ import annotations

from datetime import UTC, datetime

from officesentry import licences, renewals, store
from officesentry.snapshot import TenantSnapshot
from tests import licencedata

# Days until each licence renews, by client; the rest renew in REST days.
DUE = {
    "northwindtraders": {"SPB": 24, "O365_BUSINESS_ESSENTIALS": 24, "AAD_PREMIUM_P2": 71},
    "fabrikam": {"SPB": 52, "O365_BUSINESS_ESSENTIALS": 52},
    "contoso": {"O365_BUSINESS_ESSENTIALS": 80},
}
USUAL = {"SPB": 38, "O365_BUSINESS_ESSENTIALS": 38, "AAD_PREMIUM_P2": 66}  # for any other client
REST = 150
SELLER = "5e000009-0000-4000-8000-000000000009"  # the partner that sold Business Premium
REASON = "Two people start next month, so we'd keep a licence ready for each of them."


def subscriptions(base: str, skus: list[dict]) -> list[dict]:
    """A subscription for each of the client's licences, as many as it has, and the fixtures' old one."""
    due = DUE.get(base, USUAL)
    bought = [
        {
            **licencedata.subscription(
                f"sub-{s['skuId'].removeprefix('sku-')}",
                s["skuId"],
                s["skuPartNumber"],
                total=s["prepaidUnits"]["enabled"],
                ends_in=due.get(s["skuPartNumber"], REST),
            ),
            "ownerTenantId": SELLER if s["skuPartNumber"] == "SPB" else None,
        }
        for s in skus
        if s["prepaidUnits"].get("enabled")
    ]
    return [*bought, licencedata.SUBSCRIPTIONS[1]]


def fill(db, tenant_id: int, user: str = "demo", now: datetime | None = None) -> None:
    """Save numbers for this client's soonest renewal: two more than suggested of the first licence in it."""
    now = now or datetime.now(UTC)
    tenant = store.get_tenant(db, tenant_id)
    found = renewals.facts(db, tenant, now, TenantSnapshot(db, tenant))
    first = next(iter(renewals.work_out(found, {}, licences.price_book(db, tenant), now.date())), None)
    if first is None or first.quantity is None:
        return
    chosen = [
        renewals.Plan(x.subscription, x.part, x.was, x.suggested, x.suggested + 2, REASON)
        if x is first.lines[0]
        else renewals.Plan(x.subscription, x.part, x.was, x.suggested, x.suggested, x.why)
        for x in first.lines
    ]
    renewals.save(db, tenant_id, first.stored, chosen, user)
