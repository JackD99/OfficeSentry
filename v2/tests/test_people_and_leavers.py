"""People to look at first and Leavers, fully closed (2.10): two reports put together from what others show.

Microsoft is simulated at the HTTP level (``tests.seed``). Beyond the content, they must say what couldn't be read
instead of showing it as nothing, and must never show somebody a part of a report they can't open, wherever the
report goes: its page, downloads, the comparison across clients, the API, a design, a scheduled email."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime

import pytest

from officesentry import client_portal, delivery, new_lists, report_access, roles, store
from officesentry.collectors import REGISTRY
from officesentry.reports import data_reports, designs, month_changes, precomputed, rollups, timeline
from officesentry.reports.registry import DECLARED, report
from tests import emailthreatsdata as etd
from tests import graphdata as gd
from tests import laptopdata as lap
from tests import phishingdata as phd
from tests.conftest import login, make_user
from tests.devicedata import days_ago
from tests.seed import seed_tenant
from tests.test_api import issue as issue_token
from tests.test_collectors import SKUS, USERS
from tests.test_roles import role_user, store_user
from tests.test_routes_to_admin import world  # noqa: F401

PEOPLE, TODO, LOOKED = "Who to look at", "What to do about each reason", "What was looked at"
OPEN, ITEMS, CLOSED = "Still open", "What's left on each account", "Nothing left open"
NOW, DAMAGE, EASY = "Something looks wrong now", "Could do a lot of damage", "Easy to steal"
REFUSED = (403, {"error": {"code": "Forbidden", "message": "x"}})
DEFENDER = {
    "skuId": "sku-mdo1",
    "skuPartNumber": "ATP_ENTERPRISE",
    "appliesTo": "User",
    "capabilityStatus": "Enabled",
    "prepaidUnits": {"enabled": 10},
    "consumedUnits": 5,
    "servicePlans": [{"servicePlanName": "ATP_ENTERPRISE", "provisioningStatus": "Success"}],
}
P2 = {**SKUS[0], "servicePlans": [*SKUS[0]["servicePlans"], {"servicePlanName": "AAD_PREMIUM_P2"}]}
P2["servicePlans"][-1]["provisioningStatus"] = "Success"
LICENCES = [P2, SKUS[1], phd.LICENCE, DEFENDER]


def person(id_: str, name: str, **fields) -> dict:
    return {
        **phd.staff(id_, name),
        "signInActivity": {"lastSignInDateTime": days_ago(1), "lastSuccessfulSignInDateTime": days_ago(1)},
        "createdDateTime": days_ago(900),
        **fields,
    }


# Priya falls for phishing, signs in with texts, forwards her mail and opens Rosa's mailbox. The scanner has no second
# factor and an old password. Quentin has one thing wrong, which is for its own report. Sam has nothing.
PRIYA = person("p1", "Priya Shah", department="Finance")
QUENTIN = person("p2", "Quentin Day")
ROSA = person("p3", "Rosa Lind", jobTitle="Managing Director")
SAM = person("p4", "Sam Ortiz")
SCANNER = person("p5", "Scanner Old", lastPasswordChangeDateTime=days_ago(6 * 365 + 30))
STAFF = [*USERS, PRIYA, QUENTIN, ROSA, SAM, SCANNER]


def registered(user: dict, *methods: str) -> dict:
    return {
        "id": user["id"],
        "userPrincipalName": user["userPrincipalName"],
        "userDisplayName": user["displayName"],
        "userType": "member",
        "isAdmin": False,
        "isMfaRegistered": bool(methods),
        "isMfaCapable": bool(methods),
        "methodsRegistered": list(methods),
    }


REGISTRATION = [
    gd.REGISTRATION_DETAILS[0],
    registered(PRIYA, "mobilePhone"),
    *(registered(u, "microsoftAuthenticatorPush") for u in (QUENTIN, ROSA, SAM)),
    registered(SCANNER),
]


def mailbox(user: dict, kind: str = "UserMailbox", **fields) -> dict:
    return {
        "ExternalDirectoryObjectId": user["id"],
        "Guid": f"g-{user['id']}",
        "UserPrincipalName": user["userPrincipalName"],
        "PrimarySmtpAddress": user["userPrincipalName"],
        "DisplayName": user["displayName"],
        "RecipientTypeDetails": kind,
        "GrantSendOnBehalfTo": [],
        **fields,
    }


def allow(who: str) -> dict:
    return {"User": who, "AccessRights": ["FullAccess"], "IsInherited": False}


EXCHANGE = {
    **gd.EXCHANGE,
    "Get-Mailbox": [
        *gd.EXCHANGE["Get-Mailbox"],
        mailbox(PRIYA, ForwardingSmtpAddress="smtp:priya@home.example", DeliverToMailboxAndForward=True),
        mailbox(ROSA),
    ],
    "Get-MailboxPermission": {**gd.EXCHANGE["Get-MailboxPermission"], "g-p3": [allow("priya@x.com")]},
    "Get-HostedOutboundSpamFilterPolicy": [{"Name": "Default", "AutoForwardingMode": "On", "IsDefault": True}],
    "Get-SafeLinksDetailReport": etd.clicks(
        [etd.click(d, "priya@x.com", "ClickedEvenBlocked", f"bad{d}.example") for d in (1, 2, 3)]
        + [etd.click(1, "quentin@x.com", "Blocked")]
    ),
}


def seed(db, tenant_id: int, **more) -> None:
    kw = {
        "users": STAFF,
        "skus": LICENCES,
        "registration": REGISTRATION,
        "exchange": EXCHANGE,
        "risky_users": [],
        **more,
    }
    seed_tenant(db, tenant_id, **kw)


def build(db, tenant_id: int, key: str, opens=data_reports.everything):
    return data_reports.build(db, store.get_tenant(db, tenant_id), key, datetime.now(UTC), opens=opens)


def rows(report, title: str) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, map(str, row), strict=True)) for row in section.rows]


def found(report) -> dict[str, dict]:
    return {r["Account"]: r for r in rows(report, PEOPLE)}


def tiles(report) -> dict:
    return {t.label: t.value for t in report.tiles}


def looked(report) -> dict[str, str]:
    return {r["What"]: r["How it went"] for r in rows(report, LOOKED)}


@pytest.fixture(autouse=True)
def every_app_known(monkeypatch):
    """The app that holds a role is one of the client's, so who owns it can be read."""
    app = {"id": "sp1", "appId": "app-sp1", "displayName": "Some app", "appOwnerOrganizationId": "other"}
    monkeypatch.setattr(gd, "SERVICE_PRINCIPALS", [*gd.SERVICE_PRINCIPALS, app])


@pytest.fixture
def alpha(db, two_tenants):
    seed(db, two_tenants[0])
    return two_tenants[0]


# -- People to look at first ----------------------------------------------------------------------------------


def test_the_reasons_are_in_words(db, alpha):
    report = build(db, alpha, "people-first")
    assert report.unavailable is None and not report.notes
    people = found(report)
    priya = people["priya@x.com"]
    assert priya["Name"] == "Priya Shah" and priya["Department"] == "Finance" and priya["Why first"] == NOW
    for reason in (
        "Sends a copy of every email outside, to priya@home.example.",
        "Clicked 3 dangerous links and may have gone past the warning.",
        "Can open the mailbox of Rosa Lind (Managing Director).",
        "Text message or phone call codes only.",
        "Fell for 2 phishing tests in the last year.",
    ):
        assert reason in priya["What stands out"]
    scanner = people["scanner@x.com"]
    assert scanner["Why first"] == EASY
    assert "Password is 6 years old and still in use." in scanner["What stands out"]
    assert "Hasn't set up the second factor they're asked for" in scanner["What stands out"]
    # A guest, somebody who has left, and people with one thing or nothing to fix aren't here.
    assert not {"bob@x.com", "g#EXT#@x.com", "quentin@x.com", "rosa@x.com", "sam@x.com"} & people.keys()
    assert not any("score" in c.lower() for s in report.sections for c in s.columns)


def test_a_service_account_isnt_told_to_do_what_a_person_would(db, two_tenants):
    """MFA coverage and Findings already say what suits it."""
    scanner = {**SCANNER, "displayName": "Scanner service account"}
    seed(db, two_tenants[0], users=[*(u for u in STAFF if u is not SCANNER), scanner])
    report = build(db, two_tenants[0], "people-first")
    said = found(report)["scanner@x.com"]["What stands out"]
    assert (
        "Looks like a service account, which can't answer an MFA prompt: move what uses it to an app of its own."
        in said
    )
    todo = {r["Reason"]: r["What to do"] for r in rows(report, TODO)}
    assert todo["No second factor"].endswith("do what its row says instead.")
    assert "instead" not in todo["An old password"]


def test_the_figures_open_exactly_their_rows(db, alpha):
    report = build(db, alpha, "people-first")
    people = rows(report, PEOPLE)
    assert tiles(report)["People to look at first"] == len(people)
    for tile in report.tiles[1:]:
        assert tile.value == sum(r["Why first"] == tile.rows.where["Why first"] for r in people), tile.label
    assert [r["Why first"] for r in people] == sorted((r["Why first"] for r in people), key=[NOW, DAMAGE, EASY].index)
    for todo in rows(report, TODO):
        assert todo["What to do"] and int(todo["People above"]) <= len(people)


def test_an_admin_is_listed_only_with_a_reason(db, two_tenants):
    """A Global Administrator with nothing else wrong is what Admins and roles is for."""
    alpha, bravo = two_tenants
    calm = {**gd.EXCHANGE, "Get-Mailbox": [mailbox(USERS[0])], "Get-InboxRule": {}}
    seed(db, alpha, exchange=calm)
    db.execute("DELETE FROM objects WHERE kind = 'inbox_rule'")
    assert "ann@x.com" not in found(build(db, alpha, "people-first"))
    states = {"md1": lap.antivirus("md1", signatureUpdateOverdue=True), "md2": lap.antivirus("md2")}
    seed(db, bravo, exchange=calm, laptops_kw={"antivirus": states, "threats": []})
    db.execute("DELETE FROM objects WHERE kind = 'inbox_rule'")
    ann = found(build(db, bravo, "people-first"))["ann@x.com"]
    assert ann["Why first"] == DAMAGE
    assert "Global Administrator, on their everyday account." in ann["What stands out"]
    assert "LAPTOP-ANN: virus definitions or Defender itself out of date." in ann["What stands out"]


# -- What other reports already flag ------------------------------------------------------------------------------


def rule(name: str = "Tidy up", *, words=(), enabled=True, **actions) -> dict:
    conditions = {"bodyOrSubjectContains": list(words)} if words else {}
    return {"displayName": name, "isEnabled": enabled, "conditions": conditions, "actions": actions, "sequence": 1}


@pytest.mark.parametrize(
    ("made", "folder", "says"),
    [
        (rule(words=["invoice", "payment"]), "RSS Feeds", "moves mail mentioning invoice and payment to RSS Feeds"),
        (rule(words=["invoice"], delete=True), None, "deletes mail mentioning invoice"),
        (rule("."), "Archive", "moves mail to Archive, and has a name made to look blank"),
        (
            rule(words=["invoice"], moveToFolder="f1"),
            None,
            "moves mail mentioning invoice to a folder whose name isn't",
        ),
        (rule(words=["invoice"], enabled=False), "RSS Feeds", ""),  # switched off
        (rule(words=["invoice"]), "Suppliers", ""),
        (rule(words=["newsletter"], markAsRead=True), "Archive", ""),  # tidying up
        (rule(".", stopProcessingRules=True), None, ""),
    ],
)
def test_a_rule_that_hides_mail(db, alpha, made, folder, says):
    made = {**made, "mailbox": "sam@x.com", "moveToFolderName": folder}
    put(db, alpha, "inbox_rules", inbox_rule=[("r1", made)])
    sam = found(build(db, alpha, "people-first")).get("sam@x.com")
    if says:
        assert sam["Why first"] == NOW and f"An inbox rule {says}" in sam["What stands out"]
        without = build(db, alpha, "people-first", opens=lambda key: key != "inbox-rules")
        assert "sam@x.com" not in found(without) and "hides mail" not in str([s.rows for s in without.sections])
    else:
        assert sam is None


def put(db, tenant_id: int, collector: str, **kinds) -> None:
    """A newer collection of one source."""
    run = store.enqueue_run(db, tenant_id, collector)
    db.execute("UPDATE runs SET status = 'running' WHERE id = ?", (run,))
    for kind, items in kinds.items():
        store.add_objects(db, run, kind, items)
    store.finish_run(db, run, "succeeded")


def legacy(db, tenant_id: int, who: str, succeeded: int = 4) -> None:
    seen = {"user": who, "client": "IMAP4", "succeeded": succeeded, "failed": 9}
    status = [("status", {"available": True})]
    put(db, tenant_id, "legacy_signins", legacy_signin_status=status, legacy_signin=[("l1", seen)])


def test_signing_in_with_only_a_password(db, alpha):
    words = "only a password through an old mail app in the last 30 days (IMAP4)."
    legacy(db, alpha, "scanner@x.com")
    assert words in found(build(db, alpha, "people-first"))["scanner@x.com"]["What stands out"]
    without = build(db, alpha, "people-first", opens=lambda key: key != "legacy-auth")
    assert words not in str([s.rows for s in without.sections])
    legacy(db, alpha, "scanner@x.com", succeeded=0)  # somebody guessing, and getting nowhere
    assert words not in str([s.rows for s in build(db, alpha, "people-first").sections])
    legacy(db, alpha, "rosa@x.com")  # one thing alone is for its own report
    assert "rosa@x.com" not in found(build(db, alpha, "people-first"))
    legacy(db, alpha, "sam@x.com")  # and one failed phishing test makes two
    assert found(build(db, alpha, "people-first"))["sam@x.com"]["Why first"] == EASY


@pytest.fixture
def routed(db, two_tenants, world):  # noqa: F811
    """Ollie owns a group that hands out any role and Dina an app that does. Neither has a second factor."""
    seed_tenant(db, two_tenants[0], **world)
    return two_tenants[0]


def test_another_way_to_admin_rights(db, routed):
    report = build(db, routed, "people-first")
    people = found(report)
    assert people["ollie@x.com"]["Why first"] == people["dina@x.com"]["Why first"] == DAMAGE
    assert "Owns the group Tenant admins, whose members hold Privileged" in people["ollie@x.com"]["What stands out"]
    assert "Owns the app Mail Sync Pro, which can" in people["dina@x.com"]["What stands out"]
    assert "Reference" not in str([s.rows for s in report.sections])
    assert not {"gwen@x.com", "bob@x.com"} & people.keys()  # a guest, and somebody whose sign-in is blocked


# What only Routes to admin reads: naming it would tell somebody there's more to see.
ROUTES_ONLY = set(DECLARED["routes-to-admin"].collectors) - set(DECLARED["people-first"].collectors)


def routes_told(text: str) -> bool:
    """Whether a page or file says there's a reason about routes to admin, or that it was left out."""
    return any(w in text for w in ("Tenant admins", "Mail Sync Pro", "Other ways to get admin rights"))


def routes_in(report) -> bool:
    sources = {title for title, _ in report.sources} & {REGISTRY[c].title for c in ROUTES_ONLY}
    said = str([report.notes, report.gaps])
    named = "Routes to admin" in said or any(REGISTRY[c].title in said for c in ROUTES_ONLY)
    return bool(sources) or named or routes_told(str([s.rows for s in report.sections]))


@pytest.mark.parametrize("closed", ["routes-to-admin", *DECLARED["routes-to-admin"].draws_on])
def test_nothing_says_the_routes_were_left_out(db, routed, closed):
    """The reason needs every report the routes come from. Without one it's as if it didn't exist."""
    db.execute("UPDATE runs SET status = 'partial' WHERE collector = 'group_nesting'")  # which a note would say
    db.execute("DELETE FROM runs WHERE collector = 'admin_units'")
    whole = build(db, routed, "people-first")
    assert routes_in(whole)
    report = build(db, routed, "people-first", opens=lambda key: key != closed)
    assert report.unavailable is None and "Second factor" in looked(report)
    assert not routes_in(report)
    unmentioned = closed not in DECLARED["people-first"].draws_on
    assert data_reports.whole("people-first", lambda key: key != closed) is unmentioned
    assert report.sees_all is unmentioned and not data_reports.fullest("people-first", lambda key: key != closed)


def test_nobody_loses_the_report_over_the_routes(client, app, db, routed):
    """Somebody without the Files area keeps the report everywhere, and gets it by email."""
    reader(db, "nofiles", routed, "reports.files", role="team_leader")
    reader(db, "all", routed, role="team_leader")
    pages = [f"/tenants/{routed}/data/people-first{ext}" for ext in ("", ".xlsx")]
    pages += ["/across/people-first", "/across/people-first/rows/who-to-look-at"]
    precomputed.refresh(db, store.get_tenant(db, routed))  # a stored row holds everything
    db.commit()
    for who, sees in (("nofiles", False), ("all", True)):
        login(client, who)
        for page in pages:
            got = client.get(page)
            assert got.status_code == 200, page
            said = _xlsx_text(got.data) if page.endswith(".xlsx") else got.text
            assert "incomplete for" not in said and "you can't open" not in said, (who, page)
            assert sees or not routes_told(said), (who, page)
        assert routes_told(client.get(pages[0]).text) is sees
        assert 'value="data:people-first"' in client.get(f"/tenants/{routed}/schedules/new").text
        client.post("/logout")
    assert "reports.files" not in report_access.whole_report_capabilities("people-first")


def test_an_email_never_has_the_routes(app, db, routed):
    """One file goes to everybody who gets it, and none of them was asked whether they may open the routes."""
    client_portal.save(db, client_portal.Choice(client_portal.EVERYTHING.pages, frozenset(DECLARED)), "admin", routed)
    view = delivery.ScheduledView("people-first", "People", "", "xlsx")
    tenant, now = store.get_tenant(db, routed), datetime.now(UTC)
    reports = [
        delivery.view_report(db, tenant, view, now),
        new_lists._report(db, tenant, view, now),
        designs.Context(db, tenant).report("people-first"),
    ]
    for r in reports:
        assert "Second factor" in looked(r) and not routes_in(r)
    files = delivery._attachments(app, db, tenant, ["data:people-first"], True, now)
    files = [data for name, _, data in files if name.endswith(".xlsx")]
    assert files and not any(routes_told(_xlsx_text(data)) for data in files)
    assert not routes_told(str(delivery.views_data(db, [view], None, now)))
    # The routes' own report, which somebody chose to send, is as it was.
    own = delivery.view_report(db, tenant, delivery.ScheduledView("routes-to-admin", "R", "", "xlsx"), now)
    assert "Tenant admins" in str([s.rows for s in own.sections])


def test_routes_are_only_for_a_client_given_them_by_name(client, db, routed):
    client_portal.save(db, client_portal.EVERYTHING, "admin", routed)
    make_user(db, "jo", role="client", tenants=[routed])
    login(client, "jo")
    page = f"/tenants/{routed}/data/people-first"
    assert client.get(page).status_code == 200 and not routes_told(client.get(page).text)
    assert not routes_told(_xlsx_text(client.get(f"{page}.xlsx").data))
    said = build(db, routed, "people-first", opens=None)  # nobody said who is reading
    assert not routes_in(said)
    picked = client_portal.Choice(client_portal.EVERYTHING.pages, frozenset(DECLARED))
    client_portal.save(db, picked, "admin", routed)
    assert routes_told(client.get(page).text)


def test_risk_and_mfa_nobody_has_to_use(db, two_tenants):
    alpha, _ = two_tenants
    seed(db, alpha, risky_users=None, ca=[])
    people = found(build(db, alpha, "people-first"))
    assert (
        "Microsoft thinks someone else may be using this account (medium risk)."
        in (people["ann@x.com"]["What stands out"])
    )
    assert "No second factor, so the password alone gets in." in people["scanner@x.com"]["What stands out"]


def test_what_was_not_read_is_never_a_clean_answer(db, two_tenants):
    alpha, bravo = two_tenants
    nobody = data_reports.build(db, store.get_tenant(db, alpha), "people-first", opens=data_reports.everything)
    assert "hasn't been collected" in nobody.unavailable

    alone = {"users": [SAM], "registration": [registered(SAM, "fido2SecurityKey")]}
    seed(db, alpha, **alone, phishing_kw={"status": {phd.SIMULATIONS_URL: REFUSED}})
    db.execute("DELETE FROM runs WHERE collector IN ('admin_roles', 'risky_users', 'inbox_rules')")
    report = build(db, alpha, "people-first")
    assert not rows(report, PEOPLE)
    went = looked(report)
    assert went["Admin roles"] == went["Sign-in risk"] == went["Inbox rules"] == "Not collected yet"
    assert went["Second factor"] == "Looked at"
    assert set(tiles(report).values()) == {"Not known"} and all(t.tone is None for t in report.tiles)
    assert any("Somebody could be missing" in n and "Admin roles" in n for n in report.notes)

    # Not licensed isn't a gap in the answer, and says which licence.
    seed_tenant(db, bravo, **alone, exchange=EXCHANGE)
    report = build(db, bravo, "people-first")
    went = looked(report)
    assert went["Sign-in risk"] == "Not licensed: needs Entra ID P2"
    assert went["Dangerous links clicked"] == "Not licensed: needs Defender for Office 365"
    assert went["Phishing tests"].startswith("Not licensed")
    assert tiles(report)["People to look at first"] == 0


def test_a_forward_the_client_blocks_says_so(db, two_tenants):
    alpha, _ = two_tenants
    off = [{"Name": "Default", "AutoForwardingMode": "Off", "IsDefault": True}]
    seed(db, alpha, exchange={**EXCHANGE, "Get-HostedOutboundSpamFilterPolicy": off})
    words = found(build(db, alpha, "people-first"))["priya@x.com"]["What stands out"]
    assert "though the client's mail settings block it" in words and "Sends a copy" not in words


# -- Leavers, fully closed --------------------------------------------------------------------------------------

LEFT = {"accountEnabled": False}
GONE = {**PRIYA, **LEFT}  # Priya's account with everything still on it, once she has left
CLOSED_ONE = person("c1", "Carol Done", **LEFT, assignedLicenses=[])
STARTER = person("n1", "Nia New", **LEFT, assignedLicenses=[], createdDateTime=days_ago(5), signInActivity={})
ROOM = person("r1", "Boardroom", **LEFT, assignedLicenses=[], signInActivity={})
ONCE = person("o1", "Omar Once", **LEFT, assignedLicenses=[])  # his mailbox is shared now


@pytest.fixture
def leavers(db, two_tenants):
    alpha, _ = two_tenants
    db.execute("INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('SPB', 18.1, '2026-10-01')")
    boxes = [
        *EXCHANGE["Get-Mailbox"],
        mailbox(ROOM, "RoomMailbox"),
        mailbox(ONCE, "SharedMailbox"),
    ]
    seed(
        db,
        alpha,
        users=[*USERS, GONE, QUENTIN, ROSA, SAM, CLOSED_ONE, STARTER, ROOM, ONCE],
        exchange={**EXCHANGE, "Get-Mailbox": boxes},
    )
    return alpha


def test_every_leaver_with_what_is_left(db, leavers):
    report = build(db, leavers, "leavers")
    still = {r["Account"]: r for r in rows(report, OPEN)}
    assert still.keys() == {"bob@x.com", "priya@x.com"}
    items = [(r["Account"], r["What"], r["What's left"]) for r in rows(report, ITEMS)]
    forwards = "Sends a copy of every email to priya@home.example, outside the organisation"
    assert ("priya@x.com", "Forwarding", forwards) in items
    assert ("priya@x.com", "Mailbox access", "Can open or send from rosa@x.com") in items
    assert ("bob@x.com", "Phone") in {i[:2] for i in items} and ("bob@x.com", "Device") in {i[:2] for i in items}
    assert ("bob@x.com", "Group owner", "Only owner of Project Phoenix (team)") in items
    assert any(i[0] == "bob@x.com" and i[1] == "List owner" and "Sales" in i[2] for i in items)
    assert ("bob@x.com", "Admin role", "Directory Readers") in items
    assert still["bob@x.com"]["Licences a month"] == "£18.10"
    assert "1 licence" in still["bob@x.com"]["Still open"]
    # Omar's mailbox was turned into a shared one, which is the end of the job, not a room's blocked account.
    assert {r["Account"] for r in rows(report, CLOSED)} == {"carol@x.com", "omar@x.com"}
    everyone = {str(r[0]) for s in report.sections for r in s.rows}
    assert not everyone & {"boardroom@x.com", "nia@x.com", "ann@x.com", "g#EXT#@x.com"}
    assert "starter" in report.footnote and "shared mailbox, room" in report.footnote and not report.notes


def test_the_leavers_figures_open_their_rows(db, leavers):
    report = build(db, leavers, "leavers")
    figures = tiles(report)
    assert figures["Leavers with something open"] == len(rows(report, OPEN)) == 2
    assert figures["Leavers fully closed"] == len(rows(report, CLOSED)) == 2
    assert figures["Leavers' licences a month"] == pytest.approx(36.2)
    outward = next(t for t in report.tiles if t.label == "Forwarding and shared files")
    assert outward.value == sum(r["What"] in outward.rows.where["What"] for r in rows(report, ITEMS)) == 1


def test_the_report_and_the_persons_own_sheet_agree(db, leavers):
    from officesentry.reports import profile

    report = build(db, leavers, "leavers")
    listed = [(r["What"], r["What's left"]) for r in rows(report, ITEMS) if r["Account"] == "bob@x.com"]
    sheet = profile.leaver_sheet(db, store.get_tenant(db, leavers), "u2").checklist
    assert sorted(listed) == sorted((i.area, i.found) for i in sheet.items)


def test_nobody_is_fully_closed_while_something_is_unread(db, leavers):
    db.execute("DELETE FROM runs WHERE collector IN ('mobile_devices', 'devices')")
    report = build(db, leavers, "leavers")
    assert tiles(report)["Leavers fully closed"] == "Not known"
    assert next(t for t in report.tiles if t.label == "Leavers with something open").foot.startswith("At least")
    assert any("phones and tablets, devices" in n for n in report.notes)

    db.execute("DELETE FROM runs WHERE collector = 'users'")
    assert "hasn't been collected" in build(db, leavers, "leavers").unavailable


def test_no_licence_is_needed(db, two_tenants):
    """No Exchange, SharePoint or Intune is nothing left there, not something unread."""
    alpha, _ = two_tenants
    basic = {**SKUS[0], "servicePlans": [{"servicePlanName": "AAD_BASIC", "provisioningStatus": "Success"}]}
    seed_tenant(db, alpha, users=[USERS[0], CLOSED_ONE], skus=[basic])
    report = build(db, alpha, "leavers")
    assert report.unavailable is None
    assert not any("couldn't be read" in n for n in report.notes), report.notes
    assert tiles(report)["Leavers fully closed"] == 1


def test_a_shared_mailbox_that_needs_its_licence_is_not_left_open(db, two_tenants):
    alpha, _ = two_tenants
    held = {**ONCE, "assignedLicenses": [{"skuId": "sku-bp"}]}
    box = mailbox(held, "SharedMailbox", LitigationHoldEnabled=True)
    seed(db, alpha, users=[USERS[0], held], exchange={**EXCHANGE, "Get-Mailbox": [box]})
    report = build(db, alpha, "leavers")
    assert [r["Account"] for r in rows(report, CLOSED)] == ["omar@x.com"]


# -- Only what the reader can open ------------------------------------------------------------------------------

KEYS = ("people-first", "leavers")
# From the email reports; nothing else in either report says these.
EMAIL_ONLY = ("priya@home.example", "Rosa Lind (Managing Director)", "dangerous links and may", "phishing tests in")


def reader(db, name: str, tenant_id: int, *denied: str, role: str = "second_line") -> int:
    """Staff who can open everything on the client but the areas named."""
    uid = role_user(db, name, role, tenants=[tenant_id])
    taken = [roles.Override(cap, tenant_id, False) for cap in denied]
    roles.set_overrides(db, "admin", store_user(db, uid), taken)
    return uid


@pytest.mark.parametrize("key", KEYS)
def test_every_source_is_a_report(key):
    declared = DECLARED[key]
    assert declared.draws_on and set(declared.draws_on) <= DECLARED.keys() and key not in declared.draws_on


def test_one_report_opens_without_those_it_draws_on():
    """Anybody who may open its area gets a report that's ``alone``, so whether another may be is worth a review."""
    assert {k for k, d in DECLARED.items() if d.alone} == {"ca-in-practice", "microsoft-deadlines", "subscriptions"}
    with pytest.raises(ValueError, match="draws on no other"):
        report("on-its-own", "On its own", "", (), alone=True)


def test_only_reports_that_say_so_use_anothers(db, alpha):
    report = data_reports.DataReport("people-first", "", "", {}, datetime.now(UTC))
    with pytest.raises(ValueError, match="draws_on"):
        report.may_use("sharepoint")


@pytest.mark.parametrize("key", KEYS)
def test_a_caller_that_names_nobody_gets_its_own_area_only(db, alpha, key):
    """Forgetting to say who is reading shows less, never more."""
    report = build(db, alpha, key, opens=None)
    assert all(DECLARED[k].group == "identity" for k in report.usable) and report.usable
    text = str([s.rows for s in report.sections])
    assert not any(words in text for words in EMAIL_ONLY)
    assert any("you can't open them" in n for n in report.notes)


def test_someone_who_opens_none_of_it_is_told(db, alpha):
    report = build(db, alpha, "people-first", opens=lambda key: False)
    assert report.unavailable == data_reports.NONE_OPEN and not report.sections


# Each report's table with the reasons, as addresses name it.
TABLES = {"people-first": "who-to-look-at", "leavers": "what-s-left-on-each-account"}


def _surfaces(client, tenant_id: int, key: str) -> dict[str, str]:
    out = {}
    for name, path in {
        "page": f"/tenants/{tenant_id}/data/{key}",
        "pdf": f"/tenants/{tenant_id}/data/{key}.pdf",
        "csv 1": f"/tenants/{tenant_id}/data/{key}.csv",
        "csv 2": f"/tenants/{tenant_id}/data/{key}.csv?section=2",
        "every row": f"/across/{key}/rows/{TABLES[key]}",
        "compare": f"/across/{key}",
    }.items():
        resp = client.get(path)
        assert resp.status_code == 200, (name, resp.status_code)
        out[name] = resp.get_data(as_text=True)
    out["xlsx"] = _xlsx_text(client.get(f"/tenants/{tenant_id}/data/{key}.xlsx").data)
    return out


def _xlsx_text(data: bytes) -> str:
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(data))
    return " ".join(str(c) for sheet in book for row in sheet.iter_rows(values_only=True) for c in row if c is not None)


@pytest.mark.parametrize("key", KEYS)
def test_a_part_you_cannot_open_is_left_out_everywhere(client, db, two_tenants, monkeypatch, key):
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: False)  # the PDF's own HTML
    alpha, _ = two_tenants
    seed(db, alpha, users=[*USERS, GONE if key == "leavers" else PRIYA, QUENTIN, ROSA, SAM])
    reader(db, "all", alpha, role="team_leader")
    reader(db, "noemail", alpha, "reports.email", role="team_leader")
    login(client, "all")
    whole = _surfaces(client, alpha, key)
    assert "priya@home.example" in whole["page"] and "priya@home.example" in whole["every row"]
    client.post("/logout")
    login(client, "noemail")
    for name, text in _surfaces(client, alpha, key).items():
        assert not any(words in text for words in EMAIL_ONLY), name
        if not name.startswith("csv"):
            assert "you can't open" in text or "you can&#39;t open" in text, name


def test_the_api_leaves_it_out_too(client, db, alpha):
    uid = reader(db, "noemail", alpha, "reports.email", role="team_leader")
    every = reader(db, "all", alpha, role="team_leader")
    for who, sees in ((every, True), (uid, False)):
        _, header = issue_token(db, who)
        body = client.get(f"/api/v1/clients/{alpha}/reports/people-first", headers=header).get_json()
        assert ("priya@home.example" in json.dumps(body)) is sees
        across = client.get("/api/v1/across/people-first", headers=header).get_json()
        assert across["data"][0]["values"]
        assert ("because you can't open every report it draws on" in across["report"]["footnote"]) is not sees


def test_the_stored_line_is_always_the_whole_report(db, alpha):
    """A narrower reader's figures are built for them: they neither read the stored line nor replace it."""
    tenants = [store.get_tenant(db, alpha)]
    narrow = lambda _tenant_id: lambda key: DECLARED[key].group == "identity"  # noqa: E731
    everyone = lambda _tenant_id: data_reports.everything  # noqa: E731

    def line(opens):
        return rollups.data_rollup(db, tenants, "people-first", opens=opens).rows[0].values

    def stored():
        return db.execute("SELECT data FROM summary_cache WHERE kind = 'rollup:people-first'").fetchall()

    first = line(narrow)
    assert not stored()
    whole = line(everyone)
    kept = stored()
    assert kept and whole != first
    assert line(narrow) == first and line(None) == first and stored() == kept
    precomputed.refresh(db, tenants[0], rebuild=True)
    assert json.loads(stored()[0][0])["flagged"] == whole["_flagged"]


def test_across_clients_each_client_has_its_own_access(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed(db, alpha)
    seed(db, bravo)
    uid = role_user(db, "tl", "team_leader", tenants=[alpha, bravo])
    roles.set_overrides(db, "admin", store_user(db, uid), [roles.Override("reports.email", bravo, False)])
    login(client, "tl")
    page = client.get(f"/across/people-first/rows/{TABLES['people-first']}.csv").get_data(as_text=True)
    told = {}
    for row in csv.reader(io.StringIO(page)):
        told[row[1]] = told.get(row[1], "") + " ".join(row)
    assert "priya@home.example" in told["Alpha Ltd"]
    assert "scanner@x.com" in told["Bravo Inc"] and not any(words in told["Bravo Inc"] for words in EMAIL_ONLY)


def test_a_design_shows_only_what_its_reader_opens(db, alpha):
    context = designs.Context(db, store.get_tenant(db, alpha), opens=lambda key: DECLARED[key].group == "identity")
    text = str([s.rows for s in context.report("people-first").sections])
    assert not any(words in text for words in EMAIL_ONLY)
    # A copy made to be sent isn't narrowed: only someone who opens all of it may set that up.
    whole = designs.Context(db, store.get_tenant(db, alpha)).report("people-first")
    assert "priya@home.example" in str([s.rows for s in whole.sections])


@pytest.mark.parametrize("key", KEYS)
def test_only_someone_who_opens_every_part_can_send_it(client, db, alpha, key):
    """An email isn't narrowed to one person, so setting one up, or taking a file it sent, needs every part."""
    db.execute("UPDATE tenants SET consented_at = '2026-01-01T00:00:00Z'")
    reader(db, "noemail", alpha, "reports.email", role="team_leader")
    reader(db, "all", alpha, role="team_leader")
    for who, offered in (("noemail", False), ("all", True)):
        login(client, who)
        form = client.get(f"/tenants/{alpha}/schedules/new").get_data(as_text=True)
        assert (f'value="data:{key}"' in form) is offered, who
        assert 'value="data:all-users"' in form
        client.post("/logout")


@pytest.mark.parametrize("key", ["people-first", "leavers"])
def test_the_timeline_lists_an_emailed_copy_as_report_history_does(db, key):
    part = DECLARED[key].draws_on[0]
    for kind in (f"data:{key}", f"view:{key}"):
        assert timeline._file_opens(db, kind, data_reports.everything)
        assert not timeline._file_opens(db, kind, lambda k: k != part)
        assert not timeline._file_opens(db, kind, lambda k: k != key)


def test_a_clients_own_people_see_only_their_portals_reports(client, db, alpha):
    """A client's portal can show this report without the ones it draws on; those parts stay out."""
    shown = client_portal.Choice(frozenset({"reports"}), frozenset({"people-first", "mfa", "auth-methods"}))
    client_portal.save(db, shown, "admin", tenant_id=alpha)
    make_user(db, "clare", role="client", tenants=(alpha,))
    login(client, "clare")
    page = client.get(f"/tenants/{alpha}/data/people-first")
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert "scanner@x.com" in text and not any(words in text for words in EMAIL_ONLY)
    assert "Global Administrator" not in text


# These compare what's their own, and not their one table with something from another report (the test after this).
OWN_TABLES = ("microsoft-deadlines", "subscriptions")


@pytest.mark.parametrize("key", [k for k, d in DECLARED.items() if d.draws_on and k not in OWN_TABLES])
def test_what_changed_leaves_the_change_to_each_source(db, alpha, key):
    """Each part's own report says what changed in it, to whoever can open that report."""
    assert not any(s.compare for s in build(db, alpha, key).sections)
    tenant = store.get_tenant(db, alpha)
    assert month_changes.build(db, tenant, 30) is not None


def test_what_changed_never_compares_a_table_somebody_may_not_open(db, alpha):
    """What changed is worked out once for everyone who opens the report, so a table that's left out for somebody who
    can't open the report it draws on can't be in it."""
    report = build(db, alpha, "subscriptions")
    theirs = {s.title for s in build(db, alpha, "subscriptions", opens=lambda key: key == "subscriptions").sections}
    assert [s.title for s in report.sections if s.title not in theirs] == ["Cost by department"]
    assert not any(s.compare for s in report.sections if s.title not in theirs)
    assert any(s.compare for s in report.sections)


def test_an_email_has_the_whole_report(db, alpha):
    view = delivery.ScheduledView("people-first", "Mine", "", "xlsx")
    report = delivery.view_report(db, store.get_tenant(db, alpha), view, datetime.now(UTC))
    assert "priya@home.example" in str([s.rows for s in report.sections])
