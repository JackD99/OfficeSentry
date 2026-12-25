"""What the demos' first client has on its year plan: lines ticked for it, most priced, and one of the MSP's own."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from officesentry import store, year_plan
from officesentry.year_plan import CHANGE, LAPTOP, OWN, PROJECT, RENEWAL

LAPTOP_PRICE = 950.0  # to the client, for each
PROJECT_PRICES = (1800.0, None, 2400.0)  # one is left with no price, as it often is
MARGIN = 1.15
FIREWALL = ("New office firewall", "The maker stops supporting the one you have.", 1450.0)


def fill(db, tenant_id: int, user: str = "demo", now: datetime | None = None) -> None:
    tenant = store.get_tenant(db, tenant_id)
    plan = year_plan.build(db, tenant, now=now)
    rows, projects = [], 0
    for entry in plan.everything:
        x = entry.first
        if entry.source == LAPTOP:
            rows += [one.saying(price=LAPTOP_PRICE, shown=True, price_shown=True) for one in entry.lines]
        elif entry.source == RENEWAL and x.worked_out:
            price = round(x.worked_out * MARGIN, 2)
            rows.append(x.saying(price=price, basis=x.quantity, shown=True, price_shown=True))
        elif entry.source == PROJECT and projects < len(PROJECT_PRICES):
            price = PROJECT_PRICES[projects]
            projects += 1
            quarter = plan.start.plus(projects).key
            rows.append(x.saying(quarter=quarter, price=price, shown=True, price_shown=price is not None))
        elif entry.source == CHANGE and x.quarter and x.quarter >= plan.start:
            rows.append(x.saying(shown=True))
    title, detail, price = FIREWALL
    agreed = {"agreed_by": user, "agreed_at": plan.today.isoformat()}
    quarter = plan.start.plus(1).key
    own = year_plan.Said(
        OWN, year_plan.new_ref(), title, detail, quarter=quarter, price=price, shown=True, price_shown=True
    )
    year_plan.keep(db, tenant_id, [*rows, replace(own, **agreed)], user)
