"""The licences and usage entries of the report library, each held to one client that has a case of everything they
ask about: a lapsed subscription, a licence nobody could be given, Copilot nobody uses, a phone-only worker."""

from __future__ import annotations

from datetime import UTC, datetime

from officesentry import store
from officesentry.reports import data_reports, views
from officesentry.reports.specific import ENTRIES, Family, licences
from officesentry.reports.specific.judge import judge
from tests import azuredata as az
from tests import licencedata as ld
from tests import phonedata as pnd
from tests import usagedata as ud
from tests.seed import seed_tenant
from tests.test_copilot import COPILOT_SKU
from tests.test_copilot_charges import _bought
from tests.test_copilot_charges import _sku as copilot_business
from tests.test_licence_changes import _backdate_all, _collect

BP, COPILOT, VISIO = "Microsoft 365 Business Premium", "Microsoft 365 Copilot", "Visio Plan 2"


def _sku(key, part, enabled, used, *, state="Enabled", applies="User", warning=0, plans=()):
    return {
        "skuId": key,
        "skuPartNumber": part,
        "appliesTo": applies,
        "capabilityStatus": state,
        "prepaidUnits": {"enabled": enabled, "warning": warning, "suspended": 0, "lockedOut": 0},
        "consumedUnits": used,
        "servicePlans": [
            {"servicePlanId": f"id-{p}", "servicePlanName": p, "provisioningStatus": "Success"} for p in plans
        ],
    }


SUITE = ("AAD_PREMIUM", "INTUNE_A", "EXCHANGE_S_STANDARD", "SHAREPOINTSTANDARD")
SKUS = [
    _sku("sku-bp", "SPB", 10, 10, plans=SUITE),
    _sku("sku-pbi", "POWER_BI_PRO", 1, 3),  # more given out than bought
    _sku("sku-few", "PROJECTPROFESSIONAL", 5, 4),
    _sku("sku-p2", "AAD_PREMIUM_P2", 6, 0, plans=("AAD_PREMIUM_P2",)),  # bought for a feature, given to nobody
    _sku("sku-exo", "EXCHANGESTANDARD", 5, 1, plans=("EXCHANGE_S_STANDARD",)),
    _sku("sku-visio", "VISIOCLIENT", 0, 3, state="Warning", warning=3),
    _sku("sku-old", "PROJECT_P1", 0, 1, state="Suspended"),
    _sku("sku-store", "SHAREPOINTSTORAGE", 1, 0, applies="Company"),
    _sku("sku-flow", "FLOW_FREE", 10000, 4),
    _sku("sku-eea", "Office_365_E3_(no_Teams)", 4, 1),
    _sku("sku-std", "O365_BUSINESS_PREMIUM", 1, 1),
    pnd.CALLING_PLAN,
    {**COPILOT_SKU, "prepaidUnits": {"enabled": 4}},
    copilot_business(),
]
SUBSCRIPTIONS = [
    ld.subscription("s-bp", "sku-bp", "SPB", total=10, ends_in=300),
    ld.subscription("s-pbi", "sku-pbi", "POWER_BI_PRO", trial=True, total=1, ends_in=12),
    ld.subscription("s-few", "sku-few", "PROJECTPROFESSIONAL", total=5, ends_in=80),
    ld.subscription("s-p2", "sku-p2", "AAD_PREMIUM_P2", total=6, ends_in=None),
    ld.subscription("s-exo", "sku-exo", "EXCHANGESTANDARD", total=5, ends_in=-3),
    ld.subscription("s-visio", "sku-visio", "VISIOCLIENT", "Warning", total=3, ends_in=25),
    ld.subscription("s-old", "sku-old", "PROJECT_P1", "Suspended", total=1, ends_in=40),
    ld.subscription("s-gone", "sku-gone", "INTUNE_A", "Deleted", total=2, ends_in=-90),
    ld.subscription("s-eea", "sku-eea", "Office_365_E3_(no_Teams)", total=4, created=ld.days_from_now(-5)[:10]),
    _bought(),
]
ERRORS = {
    "Dan": "CountViolation",
    "Fay": "DependencyViolation",
    "Gus": "MutuallyExclusiveViolation",
    "Hal": "ProhibitedInUsageLocationViolation",
    "Ivy": "UniquenessViolation",
}
USERS = [
    ld.user("u1", "Ann", [ld.state("sku-bp"), ld.state("sku-bp", "l1"), ld.state("sku-cop")]),
    ld.user("u2", "Bob", [ld.state("sku-bp"), ld.state("sku-cop")], enabled=False),
    ld.user("u4", "Carol", [ld.state("sku-bp"), ld.state("sku-exo"), ld.state("sku-cop")]),
    ld.user("u5", "Eve", [ld.state("sku-bp", "l1"), ld.state("sku-old")], location=None),
    ld.user("u6", "Joe", [ld.state("sku-bp"), ld.state("sku-cop")]),
    ld.user("u7", "Kim", [ld.state("sku-eea"), ld.state("sku-plan")]),
    ld.user("u13", "Pat", [ld.state("sku-std")]),
    ld.user("u12", "Ned", [ld.state("sku-bp")]),
    ld.user("u11", "Mia", [ld.state("sku-bp"), ld.state("sku-cop")]),
    {**ld.user("u8", "Lee", [ld.state("sku-bp")]), "userType": "Guest"},
    *(
        ld.user(f"e{n}", name, [ld.state("sku-few", "l3", "Error", code)])
        for n, (name, code) in enumerate(ERRORS.items())
    ),
]
PEOPLE = {u["displayName"]: u for u in USERS}
PEOPLE["Kim"] |= {
    "department": "Sales",
    "manager": {"id": "u1", "displayName": "Ann", "userPrincipalName": "ann@x.com"},
}
PEOPLE["Lee"]["createdDateTime"] = ld.days_from_now(-3)
for _user, _last in (("Kim", None), ("Joe", ld.days_from_now(-500))):
    PEOPLE[_user]["signInActivity"] = {"lastSignInDateTime": _last}


def _group(gid, name, sku, **more):
    kind = {"groupTypes": [], "mailEnabled": False, "securityEnabled": True}
    return {"id": gid, "displayName": name, **kind, "assignedLicenses": [{"skuId": sku, "disabledPlans": []}], **more}


GROUPS = [
    _group("l1", "By hand", "sku-bp"),
    _group("l2", "By rule", "sku-exo", groupTypes=["DynamicMembership"], membershipRule="(user.city -eq 1)"),
    _group("l3", "Synced", "sku-few", onPremisesSyncEnabled=True),
]
PREMIUM, STANDARD = "MICROSOFT 365 BUSINESS PREMIUM", "MICROSOFT 365 BUSINESS STANDARD"
ACTIVE = [
    ud.active_user("ann@x.com", [PREMIUM], exchange=1),
    ud.active_user("bob@x.com", [PREMIUM]),
    ud.active_user("mia@x.com", [PREMIUM], exchange=1),
    ud.active_user("carol@x.com", [PREMIUM], exchange=2, teams=3, onedrive=100, sharepoint=2),
    ud.active_user("eve@x.com", [PREMIUM], exchange=120, teams=95, onedrive=3, sharepoint=95),
    ud.active_user("joe@x.com", [PREMIUM]),
    ud.active_user("ned@x.com", [PREMIUM]),
    ud.active_user("pat@x.com", [STANDARD], exchange=1, teams=1),
    ud.active_user("kim@x.com", ["OFFICE 365 E3"], teams=1),
]
APPS = [
    ud.app_user("ann@x.com", 1, outlook=("Web",)),
    ud.app_user("mia@x.com", 1, outlook=("Mobile", "Web")),
    ud.app_user("carol@x.com", 3, word=("Mobile",)),
    ud.app_user("eve@x.com", 100),
    ud.app_user("joe@x.com"),
    ud.app_user("ned@x.com"),
    ud.app_user("pat@x.com", 1, word=("Web",)),
    ud.app_user("kim@x.com", 1, word=("Windows", "Mac"), teams=("Web",)),
]


def _installed(name, product, last, *, windows=1, mac=0, ios=0, shared=False):
    row = {"productType": product, "lastActivatedDate": ud.days_ago(last), "windows": windows, "mac": mac}
    row |= {"windows10Mobile": 0, "ios": ios, "android": 0, "activatedOnSharedComputer": shared}
    who = {"reportRefreshDate": ud.REFRESHED, "userPrincipalName": f"{name.lower()}@x.com", "displayName": name}
    return {**who, "userActivationCounts": [row]}


OFFICE = "MICROSOFT 365 APPS FOR ENTERPRISE"
INSTALLS = [
    _installed("Ann", OFFICE, 20, windows=4),
    _installed("Carol", "VISIO PLAN 2", 20, mac=5),
    _installed("Eve", "PROJECT PLAN 3", 400, ios=4),
    _installed("Kim", OFFICE, 30, shared=True),
]
# Ann reads her email and sends none, and Ned's arrives with nobody there.
EMAIL = [
    ud.email_user("ann@x.com", 0, 300),
    ud.email_user("carol@x.com", 12, 80),
    ud.email_user("ned@x.com", 0, 7),
]
COPILOT_USE = [
    ud.copilot_user("ann@x.com", 1, word=1),
    ud.copilot_user("bob@x.com"),
    ud.copilot_user("mia@x.com"),
    ud.copilot_user("carol@x.com", 60, teams=60),
]
WEEK = {0: [ud.copilot_by_date("ann@x.com", 6)]}

# What each entry has to list for that client: its rows' first cells, and no others.
FINDS = {
    "licences-bought": (
        "Domestic Calling Plan, Exchange Online (Plan 1), Microsoft 365 Business Premium, Microsoft 365 "
        "Business Standard, Microsoft 365 Copilot, Microsoft 365 Copilot Business, Microsoft Entra ID P2, "
        "Office 365 E3 (no Teams), PROJECT_P1, Power Automate Free, Power BI Pro, Project Plan 3, "
        "SHAREPOINTSTORAGE, Visio Plan 2"
    ),
    "licences-none-left": (
        "Microsoft 365 Business Premium, Microsoft 365 Business Standard, Microsoft 365 Copilot, Power BI "
        "Pro, Project Plan 3, Visio Plan 2"
    ),
    "licences-short": "Power BI Pro",
    "licences-spare": (
        "Domestic Calling Plan, Exchange Online (Plan 1), Microsoft 365 Copilot Business, Microsoft Entra ID "
        "P2, Office 365 E3 (no Teams), Project Plan 3"
    ),
    "licences-free": "Power Automate Free",
    "licences-company-wide": "SHAREPOINTSTORAGE",
    "renewals": (
        "Exchange Online (Plan 1), Microsoft 365 Business Premium, Microsoft 365 Copilot Business, Microsoft "
        "Entra ID P2, Microsoft Intune Plan 1, Office 365 E3 (no Teams), PROJECT_P1, Power BI Pro, Project "
        "Plan 3, Visio Plan 2"
    ),
    "renewals-90": "PROJECT_P1, Power BI Pro, Project Plan 3, Visio Plan 2",
    "renewals-passed": "Exchange Online (Plan 1)",
    "trials-running": "Power BI Pro",
    "subscriptions-grace": "Visio Plan 2",
    "subscriptions-suspended": "PROJECT_P1",
    "subscriptions-ended": "Microsoft Intune Plan 1",
    "subscriptions-new": "Office 365 E3 (no Teams)",
    "subscriptions-no-date": "Microsoft Entra ID P2",
    "licence-holders": (
        "ann, ann, bob, bob, carol, carol, carol, dan, eve, eve, fay, gus, hal, ivy, joe, joe, kim, kim, lee,"
        " mia, mia, ned, pat"
    ),
    "licence-holders-direct": "ann, bob, bob, carol, carol, carol, eve, joe, joe, kim, kim, lee, mia, mia, ned, pat",
    "licence-holders-no-teams": "kim",
    "licence-holders-stopped": "eve",
    "licensed-guests": "lee",
    "licence-problems": "ann, dan, eve, fay, gus, hal, ivy",
    "licence-errors": "dan, fay, gus, hal, ivy",
    "licence-errors-none-left": "dan",
    "licence-errors-clash": "gus",
    "licence-errors-needs-another": "fay",
    "licence-errors-country": "hal",
    "licence-errors-address": "ivy",
    "licence-given-twice": "ann",
    "licence-no-country": "eve",
    "licence-groups": "By hand, By rule, Synced",
    "licence-groups-errors": "Synced",
    "licence-groups-nobody": "By rule, Synced",
    "licence-groups-by-hand": "By hand",
    "licence-costs": "Microsoft 365 Business Premium",
    "licence-costs-no-price": (
        "Domestic Calling Plan, Exchange Online (Plan 1), Microsoft 365 Business Standard, Microsoft 365 "
        "Copilot, Microsoft 365 Copilot Business, Microsoft Entra ID P2, Office 365 E3 (no Teams), Project "
        "Plan 3, SHAREPOINTSTORAGE, Visio Plan 2"
    ),
    "waste": (
        "Domestic Calling Plan, Exchange Online (Plan 1), Microsoft 365 Business Premium, Microsoft 365 "
        "Business Standard, Microsoft 365 Copilot, Microsoft 365 Copilot Business, Microsoft Entra ID P2, "
        "Office 365 E3 (no Teams), PROJECT_P1, Power BI Pro, Project Plan 3, Visio Plan 2"
    ),
    "waste-accounts": "bob, joe, kim",
    "licence-overlaps": "carol",
    "cheaper-licences": "carol, mia, mia, ned, pat",
    "cheaper-licences-email": "mia",
    "cheaper-licences-desktop": "pat",
    "cheaper-licences-still-mail": "ned",
    "cheaper-licences-protection": "mia",
    "calling-plans-no-number": "kim",
    "licence-features": (
        "Defender for Office 365 P1, Defender for Office 365 P2, Entra ID P1, Entra ID P2, Exchange Online, "
        "Intune, SharePoint Online"
    ),
    "licence-features-missing": "Defender for Office 365 P1, Defender for Office 365 P2",
    "licence-features-nobody": "Entra ID P2",
    "licence-contents": "Exchange Online (Plan 1), Microsoft 365 Business Premium, Microsoft Entra ID P2",
    "licence-gaps": (
        "People who fell for a phishing simulation finished their training, Phishing simulations and training"
    ),
    "service-use": "Email, Office apps, OneDrive, SharePoint, Teams",
    "last-used-services": "ann, carol, eve, joe, kim, mia, ned, pat",
    "last-used-nothing": "joe, ned",
    "email-never-used": "joe, kim, ned",
    "teams-never-used": "ann, joe, mia, ned",
    "onedrive-never-used": "ann, joe, kim, mia, ned, pat",
    "sharepoint-never-used": "ann, joe, kim, mia, ned, pat",
    "office-never-used": "joe, ned",
    "services-unused": "ann, carol, eve, mia, pat",
    "email-in-none-out": "ann, ned",
    "office-apps": "Outlook, Teams, Word",
    "office-used": "ann, carol, kim, mia, pat",
    "office-phone-only": "carol",
    "office-on-phone": "carol, mia",
    "office-installs": "ann, carol, eve, kim",
    "office-installs-pcs": "ann",
    "office-installs-old": "eve",
    "office-installs-shared": "kim",
    "copilot-people": "ann, bob, carol, joe, mia",
    "copilot-used": "ann",
    "copilot-stopped": "carol",
    "copilot-not-reported": "joe",
    "copilot-unused": "bob, carol, mia",
    "copilot-apps": "Copilot Chat, Excel, Loop, OneNote, Outlook, PowerPoint, Teams, Word",
    "copilot-next": "eve, kim, pat",
    "copilot-licences": "Microsoft 365 Copilot, Microsoft 365 Copilot Business",
    "copilot-charges": "Microsoft 365 Copilot Business",
}
# The same, for what that client can't show: a month later, and Azure.
A_MONTH_ON = {
    "licences-month-down": "Visio Plan 2",
    "licences-month-full": "Microsoft 365 Business Premium",
}
AZURE = {
    "azure-spending": "Late, Live, Off",
    "azure-no-budget": "Late, Off",
    "azure-payment-overdue": "Late",
    "azure-subscriptions-off": "Off",
    "azure-budgets": "fine, heading, nearly, over",
    "azure-budgets-over": "over",
    "azure-budgets-heading-over": "heading",
    "azure-savings": "Buy a savings plan, Delete a disk, Shut down a server",
    "azure-savings-stop": "Shut down a server",
    "azure-savings-ahead": "Buy a savings plan",
    "azure-savings-dismissed": "Delete a disk",
}


def _found(db, tenant_id, keys, column=0):
    """What each entry lists for a client: one cell of each of its rows, or why it can't say."""
    tenant, now, made, out = store.get_tenant(db, tenant_id), datetime.now(UTC), {}, {}
    for key in keys:
        e = ENTRIES[key]
        if e.report not in made:
            made[e.report] = data_reports.build(db, tenant, e.report, now, opens=data_reports.everything)
        found = judge(made[e.report], e)
        out[key] = found.problem or sorted(str(found.section.rows[r][column]) for r in found.rows)
        if not found.problem:
            there = {*views.column_slugs(found.section), views.FLAG}
            assert {c for _, c in (*e.view.reads, *e.view.shown, *e.view.hidden)} <= there, key
    return out


def _mine():
    families = {id(f): f for f in vars(licences).values() if isinstance(f, Family)}
    return [e for f in families.values() for e in f.entries]


def _everything(db, tenant_id, monkeypatch):
    monkeypatch.setattr(ud, "ACTIVATIONS", INSTALLS)
    monkeypatch.setattr(ud, "EMAIL", EMAIL)
    db.execute("INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('SPB', 18, '2026-10-01')")
    use = {"active": ACTIVE, "apps": APPS, "copilot": COPILOT_USE, "by_date": WEEK}
    bought = {"skus": SKUS, "subscriptions": SUBSCRIPTIONS}
    seed_tenant(db, tenant_id, users=USERS, groups=GROUPS, usage_kw=use, **bought)


def _wrong(found, wanted):
    return {k: v for k, v in found.items() if ", ".join(v).replace("@x.com", "") != wanted[k]}


def test_every_entry_is_seen_finding_something():
    """One nobody has seen work could say "none" for ever."""
    seen = {**FINDS, **A_MONTH_ON, **AZURE}
    assert all(seen.values())
    assert {e.key for e in _mine()} - seen.keys() == {"licences-by-month"}  # the whole table, so nothing to get wrong


def test_each_entry_finds_what_it_is_named_for(db, two_tenants, monkeypatch):
    _everything(db, two_tenants[0], monkeypatch)
    assert _wrong(_found(db, two_tenants[0], FINDS), FINDS) == {}


def test_months_are_compared_with_the_one_before(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=[_sku("sku-bp", "SPB", 10, 7), _sku("sku-visio", "VISIOCLIENT", 5, 3)])
    _backdate_all(db, alpha, 40)
    changed = [_sku("sku-bp", "SPB", 10, 10), _sku("sku-visio", "VISIOCLIENT", 5, 1)]
    _collect(db, alpha, "tenant_profile", skus=[*changed, _sku("sku-pbi", "POWER_BI_PRO", 2, 1)])
    assert _wrong(_found(db, alpha, A_MONTH_ON, column=1), A_MONTH_ON) == {}


def test_azure_spending(db, two_tenants):
    alpha, _ = two_tenants
    az.switched_on(db, alpha)
    machine = az.rid("Microsoft.Compute/virtualMachines", "old-1")
    answers = az.Azure(
        az.subscription(az.LIVE, "Live"),
        az.subscription(az.TEST, "Late", state="PastDue"),
        az.subscription("11111111-2222-4333-8444-555555555503", "Off", state="Disabled"),
    ).put(
        budgets=[
            az.budget("over", 1000, 1180),
            az.budget("heading", 200, 100, group="a", forecast=300),
            az.budget("nearly", 100, 85, group="b"),
            az.budget("fine", 100, 5, group="c"),
        ],
        advice=[
            az.saving("a1", machine, "Shut down a server", 960),
            az.saving("a2", f"/subscriptions/{az.LIVE}", "Buy a savings plan", 1800, term="P3Y"),
            az.saving("a3", machine, "Delete a disk", 120, dismissed=True),
        ],
    )
    az.collect(db, alpha, answers)
    assert _wrong(_found(db, alpha, AZURE), AZURE) == {}


# What stands for a report of its own, as something to pick in the filter of one report.
FILTERED = {
    "licence-holders": ("licence", "Project Plan 3"),
    "licence-groups": ("membership", "Dynamic"),
    "licence-gaps": ("needs", "Defender for Office 365 P2"),
    "services-unused": ("not-used-in-the-last-30-days", "OneDrive"),
    "office-used": ("office-apps-on", "Web"),
    "office-installs": ("product", "Visio Plan 2"),
    "copilot-unused": ("why", "Never used"),
}


def test_one_report_with_a_filter_stands_for_one_for_each_licence_or_service(db, two_tenants, monkeypatch):
    _everything(db, two_tenants[0], monkeypatch)
    tenant, now = store.get_tenant(db, two_tenants[0]), datetime.now(UTC)
    for key, (column, value) in FILTERED.items():
        e = ENTRIES[key]
        section = judge(data_reports.build(db, tenant, e.report, now, opens=data_reports.everything), e).section
        at = views.column_slugs(section).index(column)
        values = {v for row in section.rows for v in views.values_of(row[at])}
        assert value in values and len(values) <= views.MAX_VALUES, (key, values)
