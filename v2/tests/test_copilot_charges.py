"""Copilot Business's extra charges (copilot_charges.py): who has the licence, whether any was bought since the change,
and the most it could add, on the Copilot report and in Microsoft's changes. Nobody without it is ever listed."""

from __future__ import annotations

import pytest

from officesentry import change_plan, copilot_charges, deadlines, store
from officesentry.reports import data_reports, rollups
from officesentry.reports.copilot import CHARGES, MOST
from officesentry.snapshot import TenantSnapshot
from tests import licencedata as ld
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_copilot import COPILOT_PLANS, COPILOT_SKU, E7_SKU
from tests.test_microsoft_deadlines import NOW

BUSINESS = "MICROSOFT_365_COPILOT_BUSINESS"
PAGE = "/microsoft-changes/copilot-charges"


def _sku(part=BUSINESS, bought=25, *plans, key="sku-cb"):
    names = [{"servicePlanName": p, "provisioningStatus": "Success"} for p in plans]
    return {
        **COPILOT_SKU,
        "skuId": key,
        "skuPartNumber": part,
        "prepaidUnits": {"enabled": bought},
        "servicePlans": COPILOT_PLANS + names,
    }


def _bought(created="2026-06-01", total=25, key="sku-cb", part=BUSINESS, **kw):
    return ld.subscription(f"s-{key}-{created}", key, part, total=total, created=created, **kw)


def _charges(db, tenant_id):
    return copilot_charges.of(TenantSnapshot(db, store.get_tenant(db, tenant_id)))


def _match(db, tenant_id):
    results = deadlines.check(TenantSnapshot(db, store.get_tenant(db, tenant_id)), NOW)
    return next(r.match for r in results if r.deadline.key == "copilot-charges")


def _report(db, tenant_id):
    report = data_reports.build(db, store.get_tenant(db, tenant_id), "copilot")
    return next((s for s in report.sections if s.title == CHARGES), None), {t.label: t for t in report.tiles}


@pytest.mark.parametrize(
    ("sku", "business"),
    [
        (_sku(), True),
        (_sku("MICROSOFT_365_COPILOT_FOR_BUSINESS"), True),
        (_sku("Microsoft_365_Business_Basic_and_Copilot", 5, "EXCHANGE_S_STANDARD"), True),
        (_sku("SOME_NEW_BUNDLE", 5, "EXCHANGE_S_STANDARD"), True),  # a part number nobody has seen yet
        (COPILOT_SKU, False),
        (_sku("MICROSOFT_COPILOT"), False),
        (E7_SKU, False),
        (_sku("MICROSOFT_365_COPILOT_BUSINESS_NONPROFIT"), False),
        ({**_sku("O365_BUSINESS_PREMIUM"), "servicePlans": [{"servicePlanName": "EXCHANGE_S_STANDARD"}]}, False),
    ],
)
def test_which_licences_are_copilot_business(sku, business):
    assert copilot_charges.is_business(sku) is business


def test_a_client_without_copilot_business_is_never_flagged(db, two_tenants):
    alpha, _ = two_tenants
    new = _bought("2027-02-01", key="sku-cop", part="Microsoft_365_Copilot")
    seed_tenant(db, alpha, skus=[COPILOT_SKU, E7_SKU], subscriptions=[new])
    section, tiles = _report(db, alpha)
    assert section is None and MOST not in tiles
    assert _match(db, alpha).state == deadlines.CLEAR


def test_licences_bought_before_the_change_are_to_check(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=[_sku()], subscriptions=[_bought("2026-12-31")])
    section, tiles = _report(db, alpha)
    row = dict(zip(section.columns, section.rows[0], strict=True))
    assert (row["Paid licences"], row["Newest bought"]) == (25, "31 Dec 2026")
    assert (
        row["Credits at the standard limit"] == 100_000 and str(row["Cost at the standard limit (US$)"]) == "$1,000.00"
    )
    assert row["Why check"].startswith("Bought before") and section.flags == ["low"]
    assert row["Where to check"].safe_href == copilot_charges.COST_MANAGEMENT
    assert str(tiles[MOST].value) == "$1,000.00" and tiles[MOST].tone is None
    found = _match(db, alpha)
    assert (found.state, found.size, found.noun) == (deadlines.CHECK, 25, "licence")
    assert "Up to $1,000 (US) a month" in found.summary


def test_a_purchase_since_the_change_covers_the_older_licences_too(db, two_tenants):
    alpha, _ = two_tenants
    old = "MICROSOFT_365_COPILOT_FOR_BUSINESS"
    seed_tenant(
        db,
        alpha,
        skus=[_sku(bought=10), _sku(old, 5, key="sku-old")],
        subscriptions=[_bought("2027-01-01", 10), _bought("2026-02-01", 5, "sku-old", old)],
    )
    section, tiles = _report(db, alpha)
    assert section.flags == ["medium", "medium"]
    whys = {r[2]: r[3] for r in section.rows}
    assert whys["1 Jan 2027"].startswith("Bought since") and whys["1 Feb 2026"].startswith("Other licences")
    assert float(tiles[MOST].value) == 600 and tiles[MOST].tone == "warn"
    assert _match(db, alpha).state == deadlines.AFFECTED


def test_a_trial_doesnt_count_and_a_missing_date_is_said(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, skus=[_sku()], subscriptions=[_bought("2027-02-01", trial=True)])
    assert _charges(db, alpha).licences == () and _match(db, alpha).state == deadlines.CLEAR
    seed_tenant(db, bravo, skus=[_sku()], subscriptions=[])
    section, _ = _report(db, bravo)
    assert section.rows[0][2] == "Not known" and "isn't known" in section.rows[0][3]
    assert section.flags == ["medium"] and _match(db, bravo).state == deadlines.CHECK


def test_a_whole_client_stops_at_microsofts_own_limit():
    assert copilot_charges.credits(300) == copilot_charges.credits(900) == copilot_charges.CLIENT_LIMIT


def test_licences_nobody_read_are_not_a_pass(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=[_sku()])
    db.execute("UPDATE runs SET status = 'failed' WHERE tenant_id = ? AND collector = 'tenant_profile'", (alpha,))
    assert _charges(db, alpha) is None and _match(db, alpha).state == deadlines.UNKNOWN
    section, tiles = _report(db, alpha)
    assert section is not None and not section.rows and MOST not in tiles


def test_every_client_to_check_is_on_one_page(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, skus=[_sku()], subscriptions=[_bought()])
    seed_tenant(db, bravo, skus=[COPILOT_SKU])
    tenants = db.execute("SELECT * FROM tenants ORDER BY id").fetchall()
    change = change_plan.build(db, tenants, NOW).get("copilot-charges")
    assert [ln.tenant["id"] for ln in change.to_check] == [alpha]
    assert [ln.tenant["id"] for ln in change.clear] == [bravo] and not change.unchecked
    across = rollups.all_rows(db, tenants, "copilot").report
    section = next(s for s in across.sections if s.title == CHARGES)
    assert [str(r[0]) for r in section.rows] == [store.get_tenant(db, alpha)["name"]]
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"{PAGE}?client={alpha}").get_data(as_text=True)
    assert "25 Copilot Business licences. Up to $1,000 (US) a month" in page
    assert "this may affect 25 licences" in page
