"""Microsoft 365 usage and licence right-sizing: collector, rules and reports."""

import copy
import hashlib
import io
from datetime import UTC, datetime, timedelta

import pytest
from openpyxl import load_workbook

from officesentry import licences, store, usage
from officesentry.reports import data_reports, month_changes, rollups, views
from officesentry.snapshot import TenantSnapshot
from tests import devicedata as dd
from tests import graphdata as gd
from tests import usagedata as ud
from tests.conftest import login, make_user
from tests.seed import seed_tenant

PRICES = {
    "SPB": 18.10,
    "O365_BUSINESS_PREMIUM": 10.30,
    "O365_BUSINESS_ESSENTIALS": 4.90,
    "EXCHANGESTANDARD": 3.30,
    "ENTERPRISEPACK": 20.00,
}
HASH = "FCE5081112C8B5FD27675CC9AAC4AB09"


def _snap(db, tenant_id):
    return TenantSnapshot(db, store.get_tenant(db, tenant_id))


def _report(db, tenant_id, key):
    return data_reports.build(db, store.get_tenant(db, tenant_id), key)


def _section(report, title):
    return next(s for s in report.sections if s.title == title)


@pytest.fixture
def ann_unmanaged(monkeypatch):
    """Ann without her Global Administrator role and her Intune-managed devices, so her Business Premium can be
    right-sized like anyone's."""
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [a for a in gd.ROLE_ASSIGNMENTS if a["principalId"] != "u1"])
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [d for d in dd.MANAGED_DEVICES if d["userPrincipalName"] != "ann@x.com"])


def _price(db):
    db.executemany(
        "INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES (?, ?, '2026-10-01')",
        list(PRICES.items()),
    )


# -- Collector -------------------------------------------------------------------------------


def test_collector_merges_reports_per_person(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    snap = _snap(db, alpha)
    people = usage.people(snap)
    assert "left@x.com" not in people  # deleted accounts are skipped
    carol = usage.person(snap, "Carol@X.com")
    assert carol["active"] == {"exchange": True, "teams": True, "onedrive": True, "sharepoint": False, "office": True}
    assert carol["platforms"] == {"windows": False, "mac": False, "mobile": True, "web": True}
    assert carol["apps"] == {"outlook": ["web"], "word": ["web"], "teams": ["mobile", "web"]}
    assert carol["email"] == {"sent": 12, "received": 80, "read": 80}
    assert carol["teamsCounts"] == {"messages": 15, "calls": 1, "meetings": 2}
    assert people["dan@x.com"]["active"]["exchange"] is False  # 120 days ago
    assert people["dan@x.com"]["lastActive"]["exchange"] == ud.days_ago(120)
    erin = people["erin@x.com"]
    assert erin["activations"][0] == {
        "product": "MICROSOFT 365 APPS FOR ENTERPRISE",
        "windows": 1,
        "mac": 1,
        "mobile": 1,
        "shared": False,
        "lastActivated": ud.days_ago(200),
    }
    assert usage.desktop_use(erin) and not usage.desktop_use(carol)
    status = usage.status(snap)
    assert status["available"] and not status["concealed"] and all(status["read"].values())
    assert snap.metric("usage.people") == 4  # Power Automate Free alone isn't a licence; Bob is disabled
    assert snap.metric("usage.active.exchange") == 3
    assert snap.metric("usage.desktop_apps") == 1
    assert snap.runs["m365_usage"]["status"] == "succeeded"


def test_concealed_names_still_line_up(db, two_tenants):
    alpha, _ = two_tenants
    hidden = dict(ud.active_user(HASH, ["MICROSOFT 365 BUSINESS STANDARD"], exchange=1), displayName="A" * 32)
    seed_tenant(db, alpha, usage_kw={"active": [hidden], "apps": [ud.app_user(HASH, 1, outlook=("Web",))]})
    snap = _snap(db, alpha)
    row = usage.person(snap, HASH)
    assert row["concealed"] and row["name"] is None and row["platforms"]["web"]
    assert usage.label(row) == "Hidden name (FCE508)"
    assert usage.status(snap)["concealed"]
    report = _report(db, alpha, "usage")
    assert "Untick" in report.notice and "Display concealed user" in report.notice
    # Licences come from the report's product names when people can't be matched to accounts.
    _price(db)
    moves = _section(_report(db, alpha, "licence-rightsizing"), "Could move to a cheaper licence")
    assert moves.rows[0][:4] == [
        "Hidden name (FCE508)",
        "Microsoft 365 Business Standard",
        "Email",
        "Exchange Online (Plan 1)",
    ]


def test_missing_permission_and_optional_reports(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, usage_kw={"status": 403})
    status = usage.status(_snap(db, alpha))
    assert not status["available"] and status["reason"] == "permission"
    assert "Reports.Read.All" in _report(db, alpha, "usage").unavailable
    assert "hasn't been collected" in _report(db, bravo, "licence-rightsizing").unavailable
    # Copilot's report failing is only logged when nobody holds Copilot.
    seed_tenant(db, bravo, usage_kw={"copilot_status": 400})
    assert _snap(db, bravo).runs["m365_usage"]["status"] == "succeeded"
    assert usage.status(_snap(db, bravo))["read"]["copilot"] is False


# -- Right-sizing rules ----------------------------------------------------------------------


def _row(active=(), platforms=None, apps=None, copilot=None):
    return {
        "active": {k: k in active for k, _ in usage.SERVICES},
        "platforms": platforms,
        "apps": apps or {},
        "copilotActive": copilot,
    }


def test_rules():
    nothing = usage.rightsize(_row(), ["SPB", "Microsoft_365_Copilot"])
    assert [(s.current, s.target) for s in nothing] == [("SPB", ""), ("Microsoft_365_Copilot", "")]
    assert nothing[0].action == "Remove the licence"
    receiving = dict(_row(), email={"received": 36}, licensed={"exchange": True})
    [s] = usage.rightsize(receiving, ["O365_BUSINESS_PREMIUM"])
    assert s.action == "Convert to a shared mailbox" and "received 36" in s.why
    mail = _row(
        {"exchange", "office"}, {"windows": False, "mac": False, "mobile": False, "web": True}, {"outlook": ["web"]}
    )
    [s] = usage.rightsize(mail, ["SPB"])
    assert (s.target, s.action) == ("EXCHANGESTANDARD", "Exchange Online (Plan 1)") and "Intune" in s.caution
    [s] = usage.rightsize(mail, ["O365_BUSINESS_PREMIUM"], {"totalBytes": 48 * 1024**3})
    assert s.target == "EXCHANGEENTERPRISE" and not s.caution  # too big for Plan 1
    web = _row(
        {"exchange", "teams", "office"},
        {"windows": False, "mac": False, "mobile": False, "web": True},
        {"word": ["web"]},
    )
    assert [
        s.target for s in usage.rightsize(web, ["O365_BUSINESS_PREMIUM", "ENTERPRISEPACK", "SPB", "SMB_BUSINESS"])
    ] == ["O365_BUSINESS_ESSENTIALS", "STANDARDPACK", None, ""]
    desktop = _row({"exchange", "office"}, {"windows": True, "mac": False, "mobile": False, "web": False})
    assert usage.rightsize(desktop, ["SPB"]) == []
    unknown = _row({"exchange", "teams"}, None)  # apps report not read: no desktop suggestion
    assert usage.rightsize(unknown, ["O365_BUSINESS_PREMIUM"]) == []
    mail_unknown = _row({"exchange"}, None)  # apps report not read: desktop apps may be in use
    assert usage.rightsize(mail_unknown, ["O365_BUSINESS_PREMIUM"]) == []
    assert usage.rightsize(desktop, ["Microsoft_365_Copilot"]) == []  # Copilot use not known
    desktop["copilotActive"] = False
    copilot = usage.rightsize(desktop, ["SPB", "Microsoft_365_Copilot"])
    assert [(s.current, s.target) for s in copilot] == [("Microsoft_365_Copilot", "")]
    p2 = usage.rightsize(desktop, ["EXCHANGEENTERPRISE"], {"totalBytes": 2 * 1024**3, "archive": False})
    assert [(s.current, s.target) for s in p2] == [("EXCHANGEENTERPRISE", "EXCHANGESTANDARD")]
    assert usage.rightsize(desktop, ["EXCHANGEENTERPRISE"], {"totalBytes": 1, "archive": True}) == []
    assert usage.Suggestion("SPB", "EXCHANGESTANDARD", "").saving(PRICES) == 14.80
    assert usage.Suggestion("SPB", "", "").saving(PRICES) == 18.10
    assert usage.Suggestion("SPB", None, "").saving(PRICES) is None
    assert usage.Suggestion("SPB", "STANDARDPACK", "").saving(PRICES) is None  # target not priced


def test_rules_keep_what_a_person_relies_on():
    mail = _row(
        {"exchange", "office"}, {"windows": False, "mac": False, "mobile": False, "web": True}, {"outlook": ["web"]}
    )
    web = _row({"exchange", "teams", "office"}, {"windows": False, "mac": False, "mobile": False, "web": True})
    # An admin, or someone whose PC Intune manages, keeps a suite with Intune and Entra ID P1.
    assert usage.rightsize(mail, ["SPB"], relies_on_security=True) == []
    assert usage.rightsize(web, ["SPE_E3"], relies_on_security=True) == []
    [s] = usage.rightsize(mail, ["O365_BUSINESS_PREMIUM"], relies_on_security=True)  # no Intune to lose
    assert s.target == "EXCHANGESTANDARD"
    # A big, archived or held mailbox doesn't go to a 50 GB plan without holds, nor from Business Basic to the
    # dearer Exchange Online Plan 2.
    held = {"totalBytes": 80 * 1024**3, "litigationHold": True}
    assert usage.rightsize(web, ["ENTERPRISEPACK", "O365_BUSINESS_PREMIUM"], held) == []
    assert usage.rightsize(mail, ["O365_BUSINESS_ESSENTIALS"], held) == []


def test_plans_sold_without_teams_are_the_same_plans():
    """Microsoft's part numbers and names for the editions without Teams, from its licensing reference."""
    web = _row(
        {"exchange", "onedrive", "office"},
        {"windows": False, "mac": False, "mobile": False, "web": True},
        {"word": ["web"]},
    )
    for part, target in {
        "O365_BUSINESS_PREMIUM_NOTEAMS": "Microsoft_365_Business_Basic_(no Teams)",
        "MICROSOFT_365_BUSINESS_STANDARD_NO_TEAMS": "Microsoft_365_Business_Basic_(no Teams)",
        "Office_365_w/o_Teams_Bundle_Business_Standard": "Microsoft_365_Business_Basic_EEA_(no_Teams)",
        "Microsoft_365_ Business_ Premium_(no Teams)": None,  # its security features would go too
        "Office_365_E3_(no_Teams)": "Office_365_E1_(no_Teams)",
        "O365_w/o_Teams_Bundle_E3": "Office_365_w/o_Teams_Bundle_E1",
        "O365_w/o\N{NO-BREAK SPACE}Teams\N{NO-BREAK SPACE}Bundle_M3": None,
    }.items():
        assert [s.target for s in usage.rightsize(web, [part])] == [target], part
        assert "(no Teams)" in licences.sku_name(part)
    mail = _row({"exchange"}, {"windows": False, "mac": False, "mobile": False, "web": False})
    premium = "Microsoft_365_ Business_ Premium_(no Teams)"
    [s] = usage.rightsize(mail, [premium])
    assert s.target == "EXCHANGESTANDARD" and "Intune" in s.caution
    assert usage.rightsize(mail, [premium], relies_on_security=True) == []
    held = {"totalBytes": 80 * 1024**3}
    assert usage.rightsize(mail, ["Microsoft_365_Business_Basic_(no Teams)"], held) == []
    assert usage.rightsize(web, ["O365_BUSINESS_PREMIUM_NOTEAMS"], held) == []
    # The usage reports name them too, and the prices page asks for the plan right-sizing would suggest.
    assert usage.desktop_licensed({"products": ["MICROSOFT 365 BUSINESS PREMIUM (NO TEAMS)"]})
    assert not usage.desktop_licensed({"products": ["MICROSOFT 365 BUSINESS BASIC EEA (NO TEAMS)"]})
    assert usage.office_licensed({"products": ["MICROSOFT 365 BUSINESS BASIC EEA (NO TEAMS)"]})
    assert "Microsoft_365_Business_Basic_(no Teams)" in usage.targets({"O365_BUSINESS_PREMIUM_NOTEAMS"})
    assert usage.targets({"SPB"}) == set(usage.TARGETS)


# -- Reports ---------------------------------------------------------------------------------


def test_usage_report(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = _report(db, alpha, "usage")
    assert not report.unavailable and not report.notice
    tiles = {t.label: t for t in report.tiles}
    # Ann, Carol and Erin of four licensed: Bob's account is disabled, so he can't use anything.
    assert tiles["Active people"].value == "75%"
    assert tiles["Using email"].value == "75%" and tiles["Using email"].foot == "3 of 4 licensed"
    assert tiles["Desktop Office apps"].foot == "1 of 4 with the desktop apps in their plan used them"
    assert report.notes == [
        "1 disabled account still holding licences is left out, as nobody can sign in to it. "
        "Licence waste counts its licences."
    ]
    service = {r[0]: r for r in _section(report, "Usage by service").rows}
    assert service["Teams"] == ["Teams", 4, 2, 2, "50%"]
    assert "bob@x.com" not in [r[0] for r in _section(report, "Last active in each service").rows]
    last = {r[0]: r for r in _section(report, "Last active in each service").rows}
    assert last["dan@x.com"][1] != "Never" and last["dan@x.com"][2] == "Never"
    assert last["carol@x.com"][6] == "Mobile, Web" and last["erin@x.com"][6] == "Windows, Mac"
    assert last["carol@x.com"][7] == "Microsoft 365 Business Standard"
    flags = dict(
        zip(
            [r[0] for r in _section(report, "Last active in each service").rows],
            _section(report, "Last active in each service").flags,
            strict=True,
        )
    )
    assert flags["dan@x.com"] == "low" and flags["carol@x.com"] is None
    apps = {r[0]: r for r in _section(report, "Office apps by platform").rows}
    assert apps["Excel"] == ["Excel", 1, 1, 1, 0, 0] and apps["Outlook"][1] == 3
    assert _section(report, "Office installs").rows == [
        ["erin@x.com", "Microsoft 365 Apps for enterprise", 1, 1, 1, "No", report.sections[3].rows[0][6]]
    ]
    assert not _section(report, "Activity counts").compare


def test_desktop_apps_count_only_plans_that_include_them(db, two_tenants):
    """Business Basic people can't install the desktop apps, so they aren't counted as not using them."""
    alpha, _ = two_tenants
    basic = ud.active_user("fay@x.com", ["MICROSOFT 365 BUSINESS BASIC"], exchange=1)
    apps = ud.APP_USERS + [ud.app_user("fay@x.com", 1, outlook=("Web",))]
    seed_tenant(db, alpha, usage_kw={"active": ud.ACTIVE_USERS + [basic], "apps": apps})
    tiles = {t.label: t for t in _report(db, alpha, "usage").tiles}
    assert tiles["Desktop Office apps"].foot == "1 of 4 with the desktop apps in their plan used them"
    assert tiles["Active people"].foot == "4 of 5 licensed used Microsoft 365"


def test_desktop_apps_count_plans_without_teams(db, two_tenants):
    alpha, _ = two_tenants
    premium = ud.active_user("fay@x.com", ["MICROSOFT 365 BUSINESS PREMIUM (NO TEAMS)"], exchange=1)
    apps = ud.APP_USERS + [ud.app_user("fay@x.com", 1, outlook=("Windows",))]
    seed_tenant(db, alpha, usage_kw={"active": ud.ACTIVE_USERS + [premium], "apps": apps})
    tiles = {t.label: t for t in _report(db, alpha, "usage").tiles}
    assert tiles["Desktop Office apps"].foot == "2 of 5 with the desktop apps in their plan used them"


def test_rightsizing_report(db, two_tenants, ann_unmanaged):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _price(db)
    report = _report(db, alpha, "licence-rightsizing")
    moves = _section(report, "Could move to a cheaper licence")
    rows = {r[0]: r for r in moves.rows}
    assert "bob@x.com" not in rows  # disabled: in Licence waste
    assert rows["dan@x.com"][1:5] == ["Microsoft 365 Business Standard", "Nothing", "Remove the licence", 10.30]
    assert rows["ann@x.com"][1:5] == ["Microsoft 365 Business Premium", "Email", "Exchange Online (Plan 1)", 14.80]
    assert "Intune" in rows["ann@x.com"][5]
    assert rows["carol@x.com"][3:5] == ["Microsoft 365 Business Basic", 5.40]
    assert "erin@x.com" not in rows
    assert [r[0] for r in moves.rows] == ["ann@x.com", "dan@x.com", "carol@x.com"]  # biggest saving first
    unused = {r[0]: r for r in _section(report, "Licensed but not used").rows}
    assert unused["erin@x.com"][2] == "SharePoint"
    assert unused["ann@x.com"][2] == "Teams, OneDrive, SharePoint"
    assert "dan@x.com" not in unused  # nothing used at all is a move, not an adoption gap
    highlights = {h.label: h for h in report.highlights}
    assert highlights["Saving / month"].value == 30.50
    assert highlights["Saving / year"].value == 366.00
    assert highlights["People who could move"].value == 3
    assert not any("no price" in n for n in report.notes)
    # Each figure opens the table behind it.
    opens = {label: views.rows_view(report, h.rows)[1] for label, h in highlights.items()}
    assert opens["People who could move"].endswith("could-move-to-a-cheaper-licence")
    assert opens["Not using a service"].endswith("licensed-but-not-used")


def test_rightsizing_keeps_admins_and_managed_devices_on_business_premium(db, two_tenants):
    """Ann is a Global Administrator with PCs Intune manages: Exchange Online would take her out of Conditional
    Access and her PCs out of compliance."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _price(db)
    report = _report(db, alpha, "licence-rightsizing")
    rows = {r[0]: r for r in _section(report, "Could move to a cheaper licence").rows}
    assert "ann@x.com" not in rows and set(rows) == {"dan@x.com", "carol@x.com"}
    assert {h.label: h.value for h in report.highlights}["Saving / month"] == 15.70


def test_a_move_that_saves_nothing_isnt_suggested(db, two_tenants, ann_unmanaged):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _price(db)
    db.execute("UPDATE sku_prices SET monthly_price = 4.90 WHERE sku_part_number = 'O365_BUSINESS_PREMIUM'")
    rows = {
        r[0]: r for r in _section(_report(db, alpha, "licence-rightsizing"), "Could move to a cheaper licence").rows
    }
    assert "carol@x.com" not in rows  # Business Standard to Business Basic, at the same price


def test_rightsizing_skips_new_and_inactive_accounts_and_notes_missing_prices(db, two_tenants, ann_unmanaged):
    alpha, _ = two_tenants
    from tests.test_collectors import USERS

    users = USERS + [
        {
            "id": "u8",
            "displayName": "Dan",
            "userPrincipalName": "dan@x.com",
            "userType": "Member",
            "accountEnabled": True,
            "assignedLicenses": [{"skuId": "sku-bp"}],
            "createdDateTime": ud.days_ago(5) + "T00:00:00Z",
            "signInActivity": {},
        },
    ]
    seed_tenant(db, alpha, users=users)
    report = _report(db, alpha, "licence-rightsizing")
    rows = {r[0]: r for r in _section(report, "Could move to a cheaper licence").rows}
    assert "dan@x.com" not in rows  # created five days ago
    assert rows["ann@x.com"][4] == "Not priced"
    assert any("Microsoft 365 Business Premium" in n and "Licence prices" in n for n in report.notes)
    assert report.highlights[0].value == "Not priced"


def test_rightsizing_finds_the_mailbox_by_account_not_address(db, two_tenants, ann_unmanaged):
    """Ann signs in as ann@x.com, but her mailbox's address is ann.smith@x.com and it holds 48 GB with an archive:
    too much for Exchange Online Plan 1, so the cheaper plan to suggest is Plan 2."""
    alpha, _ = two_tenants
    exchange = copy.deepcopy(gd.EXCHANGE)
    exchange["Get-Mailbox"][0].update({"PrimarySmtpAddress": "ann.smith@x.com", "ArchiveStatus": "Active"})
    size = {"TotalItemSize": "48 GB (51,539,607,552 bytes)", "TotalDeletedItemSize": "0 B (0 bytes)", "ItemCount": 9}
    exchange["Get-MailboxStatistics"] = {"g-u1": [size]}
    seed_tenant(db, alpha, exchange=exchange)
    _price(db)
    rows = {
        r[0]: r for r in _section(_report(db, alpha, "licence-rightsizing"), "Could move to a cheaper licence").rows
    }
    assert rows["ann@x.com"][3] == "Exchange Online (Plan 2)"


def test_rightsizing_with_hidden_names_never_suggests_removing_a_licence(db, two_tenants, monkeypatch):
    """With names hidden nobody can be matched to an account, so disabled Bob, whose licence Licence waste already
    counts, looks like anyone else who used nothing. Removing a licence isn't suggested, so nothing is counted
    twice; the cheaper plans still are."""
    alpha, _ = two_tenants

    def code(upn):
        return hashlib.sha256(upn.encode()).hexdigest()[:32].upper()  # as Microsoft hides a name

    def hide(rows):
        return [dict(r, userPrincipalName=code(r["userPrincipalName"])) for r in rows]

    for name in ("EMAIL", "TEAMS", "ACTIVATIONS"):
        monkeypatch.setattr(ud, name, hide(getattr(ud, name)))
    seed_tenant(db, alpha, usage_kw={"active": hide(ud.ACTIVE_USERS), "apps": hide(ud.APP_USERS), "concealed": True})
    _price(db)
    report = _report(db, alpha, "licence-rightsizing")
    moves = _section(report, "Could move to a cheaper licence")
    assert [(r[0], r[3]) for r in moves.rows] == [
        (f"Hidden name ({code('ann@x.com')[:6]})", "Exchange Online (Plan 1)"),
        (f"Hidden name ({code('carol@x.com')[:6]})", "Microsoft 365 Business Basic"),
    ]
    highlights = {h.label: h.value for h in report.highlights}
    assert highlights["Saving / month"] == 20.20 and highlights["People who could move"] == 2
    assert any("removing a licence isn't suggested for 2 people" in n for n in report.notes)


def test_rollup_and_pages(client, db, two_tenants, ann_unmanaged):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    _price(db)
    rollup = rollups.build(
        db, [store.get_tenant(db, t) for t in (alpha, bravo)], "licence-rightsizing", datetime.now(UTC)
    )
    row = next(r for r in rollup.rows if r.tenant["id"] == alpha)
    assert row.values["c:Saving / month"] == 30.50
    assert next(r for r in rollup.rows if r.tenant["id"] == bravo).note
    make_user(db, "admin")
    login(client, "admin")
    for key in ("usage", "licence-rightsizing"):
        page = client.get(f"/tenants/{alpha}/data/{key}")
        assert page.status_code == 200
        wb = load_workbook(io.BytesIO(client.get(f"/tenants/{alpha}/data/{key}.xlsx").data))
        assert "Summary" in wb.sheetnames
        assert client.get(f"/tenants/{bravo}/data/{key}").status_code == 200  # empty state renders
        assert client.get(f"/across/{key}").status_code == 200
    page = client.get(f"/tenants/{alpha}/data/licence-rightsizing").get_data(as_text=True)
    assert "Exchange Online (Plan 1)" in page and "Licensed but not used" in page
    prices = client.get("/admin/prices").get_data(as_text=True)
    assert "EXCHANGESTANDARD" in prices  # cheaper plans can be priced before any tenant holds them


def test_what_changed_doesnt_match_people_across_hidden_names(db, two_tenants):
    """A code for somebody at the start and their name now would read as one person gone and another arrived."""
    alpha, _ = two_tenants
    hidden = dict(ud.active_user(HASH, ["MICROSOFT 365 BUSINESS STANDARD"], exchange=1), displayName="A" * 32)
    seed_tenant(db, alpha, usage_kw={"active": [hidden], "apps": []})
    old = (datetime.now(UTC) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE runs SET finished_at = ?", (old,))
    seed_tenant(db, alpha)
    changed = month_changes.build(db, store.get_tenant(db, alpha), 30)
    notes = {r.key: r.note for r in changed.reports if "hid names" in (r.note or "")}
    assert "usage" in notes and "mail-apps" in notes
