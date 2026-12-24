"""Outside organisations (2.13): which other companies can still reach something here, and through what.

Microsoft is simulated at the HTTP level (``tests.seed``). The ways in come from ten other reports, so somebody who
can't open one of those mustn't see its part here, and what wasn't read must be said rather than shown as nothing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import store
from officesentry.mailflow import is_personal_address
from officesentry.reports import data_reports, library
from officesentry.reports.outside_organisations import address_of
from officesentry.reports.registry import DECLARED
from tests import graphdata as gd
from tests import groupdata as grp
from tests import teamsdata as td
from tests.conftest import login, make_user
from tests.devicedata import days_ago
from tests.seed import seed_tenant
from tests.test_collectors import SKUS, USERS
from tests.test_people_and_leavers import EXCHANGE, reader

KEY = "outside-organisations"
ORGANISATIONS, PERSONAL, ITEMS = "Outside organisations", "Personal addresses", "What each person has"
SENT, ADMIN = "Gets mail automatically", "Holds an admin role"
IDLE, ACTIVE = "No account used for 90 days", "Used or invited in the last 90 days"
NO_DATES, NO_ACCOUNT = "Sign-in dates not known", "No account here"
STOPPED = "Exchange stops mail going there"
BLOCKED = [{"Name": "Default", "AutoForwardingMode": "Off", "IsDefault": True}]


def guest(id_: str, address: str, name: str, *, invited: int = 400, last: int | None = None, **fields) -> dict:
    """A guest account invited ``invited`` days ago that last signed in ``last`` days ago (None: never)."""
    seen = {"lastSignInDateTime": days_ago(last), "lastSuccessfulSignInDateTime": days_ago(last)} if last else {}
    return {
        "id": id_,
        "displayName": name,
        "userPrincipalName": f"{address.replace('@', '_')}#EXT#@x.onmicrosoft.com",
        "mail": address,
        "userType": "Guest",
        "accountEnabled": True,
        "assignedLicenses": [],
        "createdDateTime": days_ago(invited),
        "signInActivity": seen,
        "externalUserState": "Accepted",
        **fields,
    }


PAT = guest("gx1", "pat@supplier.com", "Pat Supplier", last=200)
LEE = guest("gx2", "lee@partner.org", "Lee Partner", last=3, mail=None)  # known only by the sign-in name
ZOE = guest("gx3", "zoe@builders.example", "Zoe Builder", externalUserState="PendingAcceptance")
NEW = guest("gx4", "new@fresh.example", "Nell Fresh", invited=5)
IVY = guest("gx5", "ivy@itfirm.example", "Ivy Admin", last=1)
OWN = guest("gx6", "twin@x.com", "Twin Own", last=1)  # one of the client's own domains
GIL = guest("gx7", "gil@gmail.com", "Gil Home", last=2)
GUESTS = [PAT, LEE, ZOE, NEW, IVY, OWN, GIL]


@pytest.fixture
def microsoft(monkeypatch):
    role = {**gd.ROLE_ASSIGNMENTS[0], "id": "ra-ivy", "principalId": "gx5"}
    role["principal"] = {**role.get("principal", {}), "id": "gx5", "displayName": "Ivy Admin"}
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, role])


def seed(db, tenant_id: int, **more) -> None:
    seed_tenant(db, tenant_id, **{"users": [*USERS, *GUESTS], "skus": SKUS, "exchange": EXCHANGE, **more})


def build(db, tenant_id: int, opens=data_reports.everything):
    return data_reports.build(db, store.get_tenant(db, tenant_id), KEY, datetime.now(UTC), opens=opens)


def rows(report, title: str) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, map(str, row), strict=True)) for row in section.rows]


def organisations(report) -> dict[str, dict]:
    return {r["Organisation"]: r for r in rows(report, ORGANISATIONS)}


def has(report, address: str) -> dict[str, dict]:
    return {r["Through"]: r for r in rows(report, ITEMS) if r["Who"] == address}


def tiles(report) -> dict:
    return {t.label: t.value for t in report.tiles}


@pytest.fixture
def alpha(db, two_tenants, microsoft):
    seed(db, two_tenants[0])
    return two_tenants[0]


def test_each_company_once_with_every_way_in(db, alpha):
    report = build(db, alpha)
    assert report.unavailable is None
    found = organisations(report)
    assert {n: r["Status"] for n, r in found.items()} == {
        "home.example": SENT,
        "itfirm.example": ADMIN,
        "supplier.com": IDLE,
        "builders.example": IDLE,
        "partner.org": ACTIVE,
        "fresh.example": ACTIVE,
        "other.com": NO_ACCOUNT,
        "partner.example": NO_ACCOUNT,
    }
    assert list(found)[:2] == ["home.example", "itfirm.example"]  # the worst first
    assert found["supplier.com"]["Through"] == "Teams and groups, Account here"
    assert found["supplier.com"]["Last sign-in"] == days_ago(200)[:10]
    assert found["builders.example"]["Last sign-in"] == "Never"
    assert found["other.com"]["Last sign-in"] == "Not known"
    assert (found["other.com"]["Files and folders"], found["other.com"]["Of them, can edit"]) == ("1", "0")
    assert found["partner.example"]["People"] == "2"
    assert "x.com" not in found  # the client's own people aren't outside, guest account or not


def test_what_one_person_has(db, alpha):
    report = build(db, alpha)
    pat = has(report, "pat@supplier.com")
    assert pat["Teams and groups"]["What"] == "Project Phoenix, Sales"
    assert pat["Account here"]["What"] == "Pat Supplier"
    assert "last signed in" in pat["Account here"]["Details"]
    assert "invitation not accepted" in has(report, "zoe@builders.example")["Account here"]["Details"]
    assert has(report, "partner@other.com")["Files and folders"]["What"] == "Budget.xlsx"
    assert set(has(report, "pat@partner.example")) == {"Private and shared channels", "Email lists"}
    assert set(has(report, "lee@partner.org")) == {"Teams and groups", "Account here"}  # matched by the sign-in name
    assert "Admin role" in has(report, "ivy@itfirm.example")


def as_member(account: dict, **fields) -> dict:
    """The same outside account set up as a member, by an admin or by cross-tenant sync."""
    return {**account, "userType": "Member", **fields}


def test_an_outside_account_made_a_member_is_still_outside(db, two_tenants, microsoft, monkeypatch):
    """Where somebody comes from decides it, not the Guest mark: an outside admin made a member mustn't disappear."""
    monkeypatch.setattr(
        grp, "MEMBERS", {**grp.MEMBERS, "g1": [*grp.MEMBERS["g1"], {**grp._member("gx5"), "userType": "Member"}]}
    )
    channel = [*td.MEMBERS["c2"], td._member("Ivy Admin", "ivy@itfirm.example")]
    monkeypatch.setattr(td, "MEMBERS", {**td.MEMBERS, "c2": channel})
    given_one_here = as_member(
        LEE, mail="lee@x.com"
    )  # an address of the client's own; the sign-in name says partner.org
    everyone = [*USERS, *(g for g in GUESTS if g not in (IVY, LEE)), as_member(IVY), given_one_here]
    seed(db, two_tenants[0], users=everyone)
    report = build(db, two_tenants[0])
    assert organisations(report)["itfirm.example"]["Status"] == ADMIN
    ivy = has(report, "ivy@itfirm.example")
    assert set(ivy) == {"Admin role", "Teams and groups", "Private and shared channels", "Account here"}
    assert ivy["Account here"]["Details"].startswith("Set up as a member, added ")
    assert "member" not in has(report, "zoe@builders.example")["Account here"]["Details"]
    assert "Account here" in has(report, "lee@partner.org")
    assert not {"x.com"} & set(organisations(report))

    # Members are in All users, not in Guests and sharing. Somebody who can't open it still sees the admin role.
    report = build(db, two_tenants[0], opens=lambda key: key != "all-users")
    assert "Admin role" in has(report, "ivy@itfirm.example")
    assert "Account here" not in has(report, "ivy@itfirm.example")
    assert "Account here" in has(report, "zoe@builders.example")
    assert NO_ACCOUNT not in {r["Status"] for r in rows(report, ORGANISATIONS)}


def test_personal_addresses_are_kept_apart(db, alpha):
    report = build(db, alpha)
    found = {r["Address"]: r for r in rows(report, PERSONAL)}
    assert set(found) == {"gil@gmail.com", "ann@gmail.com", "ann.home@gmail.com"}
    assert found["gil@gmail.com"]["Name"] == "Gil Home" and found["gil@gmail.com"]["Status"] == ACTIVE
    assert found["ann@gmail.com"]["Status"] == SENT
    assert "gmail.com" not in organisations(report)
    assert {r["Organisation"] for r in rows(report, ITEMS) if r["Who"].endswith("gmail.com")} == {"Personal address"}


def test_what_cannot_be_put_down_to_a_company_is_counted(db, alpha):
    said = build(db, alpha).footnote
    assert "shared with anyone who has the link, so nobody can say which organisations open them" in said
    assert "Microsoft gives only a name for 1 person from outside" in said


def test_the_figures_open_their_rows(db, alpha):
    report = build(db, alpha)
    assert tiles(report) == {
        "Outside organisations": 8,
        "To look at first": 4,
        "Not used for 90 days": 2,
        "Personal addresses": 3,
    }
    flags = next(s for s in report.sections if s.title == ORGANISATIONS).flags
    assert flags.count("high") == flags.count("medium") == 2


def test_sharing_that_has_ended_opens_nothing(db, alpha):
    assert not has(build(db, alpha), "old@other.com")  # a link that ran out three days ago
    later = datetime.now(UTC) + timedelta(days=12)  # and the other person's has by then
    report = data_reports.build(db, store.get_tenant(db, alpha), KEY, later)
    assert "other.com" not in organisations(report)


def test_mail_exchange_stops_is_not_access(db, two_tenants, microsoft):
    seed(db, two_tenants[0], exchange={**EXCHANGE, "Get-HostedOutboundSpamFilterPolicy": BLOCKED})
    report = build(db, two_tenants[0])
    assert organisations(report)["home.example"]["Status"] == STOPPED
    way = has(report, "priya@home.example")["Mail forwarding"]
    assert way["Details"] == "Exchange is set not to let it leave"


def test_without_sign_in_dates_nobody_is_called_idle(db, two_tenants, microsoft):
    basic = {**SKUS[0], "skuId": "sku-e1", "skuPartNumber": "STANDARDPACK", "servicePlans": []}
    seed(db, two_tenants[0], skus=[basic])  # no Entra ID P1, so Microsoft doesn't say
    report = build(db, two_tenants[0])
    found = organisations(report)
    assert found["supplier.com"]["Status"] == NO_DATES and found["supplier.com"]["Last sign-in"] == "Not known"
    assert tiles(report)["Not used for 90 days"] == "Not known"


def test_a_part_that_was_not_read_is_said(db, alpha):
    db.execute("DELETE FROM runs WHERE collector IN ('groups', 'shared_files')")
    report = build(db, alpha)
    note = next(n for n in report.notes if n.startswith("Not checked"))
    assert "shared files" in note and "groups" in note
    assert organisations(report)["supplier.com"]["Files and folders"] == "Not known"


def test_a_channel_that_could_not_be_read_is_said(db, two_tenants, microsoft):
    seed(db, two_tenants[0], users=USERS, teams_kw={"gone": ("c2", "g4")})
    report = build(db, two_tenants[0])
    note = next(n for n in report.notes if n.startswith("Not everybody"))
    assert "1 channel" in note and "1 team" in note and "email list" not in note
    assert "gail@partner.example" in str(rows(report, ITEMS))  # what was read is still there


def test_the_foot_says_which_ways_in_are_not_counted(db, alpha):
    report = build(db, alpha)
    assert "delegated admin access (GDAP)" in report.footnote and "Apps and consents" in report.footnote
    assert not [n for n in report.notes if n.startswith("Not everybody")]


def test_nothing_collected_is_not_nobody(db, two_tenants):
    assert build(db, two_tenants[0]).unavailable


@pytest.mark.parametrize(
    ("hidden", "way", "who"),
    [
        ("file-permissions", "Files and folders", "partner@other.com"),
        ("group-membership", "Teams and groups", "pat@supplier.com"),
        ("teams", "Private and shared channels", "gail@partner.example"),
        ("mailboxes", "Mail forwarding", "priya@home.example"),
        ("distribution-lists", "Email lists", "pat@partner.example"),
        ("admins", "Admin role", "ivy@itfirm.example"),
        ("guests", "Account here", "zoe@builders.example"),
    ],
)
def test_nobody_sees_a_part_of_a_report_they_cannot_open(db, alpha, hidden, way, who):
    assert way in has(build(db, alpha), who)
    report = build(db, alpha, opens=lambda key: key != hidden)
    assert way not in has(report, who)
    if way != "Mail forwarding":  # which inbox rules, a report of their own, have a part in too
        shown = [r["Through"] for title in (ORGANISATIONS, PERSONAL, ITEMS) for r in rows(report, title)]
        assert way not in str(shown)
    if hidden == "guests":  # an account that can't be shown isn't the same as no account
        assert NO_ACCOUNT not in {r["Status"] for r in rows(report, ORGANISATIONS)}


def test_a_member_of_staff_sees_only_their_areas(client, db, alpha):
    reader(db, "nofiles", alpha, "reports.files", role="team_leader")
    login(client, "nofiles")
    for path in (KEY, f"{KEY}.csv?section=3"):
        text = client.get(f"/tenants/{alpha}/data/{path}").get_data(as_text=True)
        assert "supplier.com" in text
        assert "Budget.xlsx" not in text and "other.com" not in text


def test_every_part_is_declared():
    spec = DECLARED[KEY]
    assert not spec.compared and set(spec.draws_on) <= set(DECLARED)
    assert KEY in library.ADDED["2.13"]


def test_page_and_all_clients(client, db, alpha, two_tenants):
    make_user(db, "boss", role="admin")
    login(client, "boss")
    page = client.get(f"/tenants/{alpha}/data/{KEY}").get_data(as_text=True)
    assert "supplier.com" in page and "Personal addresses" in page
    assert client.get(f"/tenants/{alpha}/data/{KEY}.xlsx").status_code == 200
    assert client.get(f"/across/{KEY}").status_code == 200
    assert "supplier.com" in client.get(f"/across/{KEY}/rows/{KEY}").get_data(as_text=True)


@pytest.mark.parametrize(
    ("given", "address"),
    [
        ("Pat@Supplier.com", "pat@supplier.com"),
        ("jo_smith_supplier.com#EXT#@x.onmicrosoft.com", "jo_smith@supplier.com"),
        ("i:0#.f|membership|jo_supplier.com#ext#@x.onmicrosoft.com", "jo@supplier.com"),
        ("i:0#.f|membership|urn:spo:guest#jo@supplier.com", "jo@supplier.com"),
        ("Pat Supplier", ""),
        ("@supplier.com", ""),
        (None, ""),
    ],
)
def test_addresses_are_read_from_whatever_microsoft_gives(given, address):
    assert address_of(given) == address


def test_personal_providers():
    for yes in ("a@gmail.com", "a@Hotmail.co.uk", "a@yahoo.fr", "a@outlook.com", "a@btinternet.com", "a@yahoo.com.au"):
        assert is_personal_address(yes), yes
    for no in ("a@supplier.com", "a@outlook.supplier.com", "a@notgmail.com", "a@gmail.com.example", "a@live.example"):
        assert not is_personal_address(no), no
