"""Copilot Business's extra charges: which clients have the licence, whether any was bought since Microsoft began
switching pay-as-you-go charges on by default, and what they could come to at Microsoft's standard limit.

Some of Copilot (Cowork, the Work IQ APIs) is paid for by use, in Copilot credits. From early 2027 a partner's new
Copilot Business subscription comes with those charges switched on. Read on Microsoft's pages on 25 December 2026:

* When, and that new purchases switch it on for the client's older licences too: ``ANNOUNCED``. Microsoft gives
  "January-March 2027" and no day, so anything bought from 1 January 2027 may have it.
* The licences it covers, the clients it leaves out, and the limits (4,000 credits a person and 1,200,000 a client each
  month): ``DETAILS``, which Microsoft marks as not final. A trial, or one turned into a paid licence, doesn't count.
* $0.01 a credit, in US dollars only: the Copilot Credits Guide, December 2026 (aka.ms/CopilotCredits/LicensingGuide).

The two pages disagree about adding licences to an older subscription, which is one reason a client whose licences are
all older is still listed to check.

Nothing Office Sentry may read says what was spent, whether charges are on, or whether somebody changed the limit, so
every figure is a ceiling and never a cost. Used by the Copilot report and by ``deadlines.py``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from . import usage
from .devices import parse_day
from .licences import paid_units, sku_name
from .snapshot import TenantSnapshot
from .text import counted

STARTS = date(2027, 1, 1)  # the first day Microsoft may switch it on
ANNOUNCED = "https://learn.microsoft.com/en-us/partner-center/announcements/2026-november"
DETAILS = "https://learn.microsoft.com/en-us/partner-center/pricing/usage-based-billing-copilot"
# Where an admin sees the spending and the limit. It can't name a client, so it opens the one they're signed in to.
COST_MANAGEMENT = "https://admin.cloud.microsoft/#/copilot/costmanagement/overview"

PERSON_LIMIT = 4_000  # credits a month
CLIENT_LIMIT = 1_200_000
CREDITS_PER_DOLLAR = 100
CURRENCY = "USD"

# Microsoft leaves these editions out.
_LEFT_OUT = re.compile(r"NON_?PROFIT|EDU|FACULTY|STUDENT|GCC|GOV", re.IGNORECASE)


def is_business(sku: dict) -> bool:
    """Whether a licence is Copilot Business, on its own or in a bundle with a Business plan. Microsoft's licensing
    reference doesn't list its part numbers yet, so it's told by the Copilot service plan every Copilot licence has,
    with either "Copilot" and "Business" in its part number, or the mailbox (Exchange Online Plan 1) that Business
    plans have and the enterprise suite with Copilot, E7, doesn't."""
    part = str(sku.get("skuPartNumber") or "")
    plans = usage.plan_names(sku)
    if usage.COPILOT_PLAN not in plans or _LEFT_OUT.search(part):
        return False
    return ("COPILOT" in part.upper() and "BUSINESS" in part.upper()) or "EXCHANGE_S_STANDARD" in plans


@dataclass(frozen=True)
class Licence:
    name: str
    paid: int
    bought: str  # the day its newest subscription was bought, "" when Microsoft doesn't say

    @property
    def new(self) -> bool:
        day = parse_day(self.bought)
        return bool(day and day >= STARTS)


@dataclass(frozen=True)
class Charges:
    """A client's Copilot Business licences."""

    licences: tuple[Licence, ...]

    @property
    def paid(self) -> int:
        return sum(x.paid for x in self.licences)

    @property
    def new(self) -> bool:
        """Whether any was bought since the change, which can switch charges on for all of them."""
        return any(x.new for x in self.licences)

    @property
    def credits(self) -> int:
        return credits(self.paid)

    @property
    def dollars(self) -> float:
        return dollars(self.credits)

    @property
    def summary(self) -> str:
        since = ", some bought since 1 January 2027" if self.new else ""
        return (
            f"{counted(self.paid, 'Copilot Business licence')}{since}. Up to ${self.dollars:,.0f} (US) a month at "
            "Microsoft's standard limit"
        )


def credits(paid: int) -> int:
    """The most these licences could use in a month at the standard limits."""
    return min(paid * PERSON_LIMIT, CLIENT_LIMIT)


def dollars(used: int) -> float:
    return used / CREDITS_PER_DOLLAR


def of(snap: TenantSnapshot) -> Charges | None:
    """The client's paid Copilot Business licences, or None when its licences haven't been read."""
    skus = snap.objects("tenant_profile", "subscribed_sku")
    if skus is None:
        return None
    subscriptions = snap.objects("tenant_profile", "company_subscription") or []
    out = []
    for sku in usage.copilot_skus(skus).values():
        paid = paid_units(sku, subscriptions) if is_business(sku) else 0
        if not paid:
            continue
        bought = [
            s["createdDateTime"]
            for s in subscriptions
            if s.get("skuId") == sku["skuId"]
            and s.get("status") in ("Enabled", "Warning")
            and s.get("isTrial") is not True
            and isinstance(s.get("createdDateTime"), str)
        ]
        out.append(Licence(sku_name(sku.get("skuPartNumber")), paid, max(bought, default="")))
    return Charges(tuple(sorted(out, key=lambda x: x.name)))
