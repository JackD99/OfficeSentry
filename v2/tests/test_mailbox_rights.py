"""What each mailbox permission lets somebody do, on every page that names it.

Exchange can give more than full access: changing who has access, who owns a mailbox, deleting it, or only seeing who
has access. Each has its own words, and no page may call one full access."""

import copy
from datetime import UTC, datetime

import pytest

from officesentry import store
from officesentry.reports import mailbox_page
from officesentry.reports.data_reports import build, everything
from officesentry.reports.mail_reports import can, mailbox_rights
from officesentry.reports.profile import build as profile
from officesentry.reports.profile.leavers import Stored
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests.seed import seed_tenant
from tests.test_collectors import SKUS, USERS

BOB = next(u for u in USERS if u["id"] == "u2")["userPrincipalName"]
TAKES = "Change who has access"


def _seed(db, tenant_id, *rows):
    """``rows``: (mailbox, who, rights), instead of the usual permissions."""
    exchange = copy.deepcopy(gd.EXCHANGE)
    perms = {"g-u1": [], "g-u7": []}
    for box, who, rights in rows:
        perms[box].append({"User": who, "AccessRights": rights, "IsInherited": False})
    exchange["Get-MailboxPermission"], exchange["Get-RecipientPermission"] = perms, []
    for box in exchange["Get-Mailbox"]:
        box["GrantSendOnBehalfTo"] = []
    seed_tenant(db, tenant_id, users=[*USERS, gd.INFO_USER], skus=SKUS, exchange=exchange)
    return store.get_tenant(db, tenant_id)


def _table(db, tenant, title):
    report = build(db, tenant, "mailbox-permissions")
    assert not report.unavailable, report.unavailable
    table = next(s for s in report.sections if s.title == title)
    return [dict(zip(table.columns, row, strict=True)) for row in table.rows], table


@pytest.mark.parametrize(
    "stored, words",
    [
        (["FullAccess"], ["Full access"]),
        (["ChangePermission"], [TAKES]),
        (["ChangeOwner"], ["Change who owns it"]),
        (["DeleteItem"], ["Delete the mailbox"]),
        (["ReadPermission"], ["See who has access"]),
        (["FullAccess, ReadPermission"], ["Full access", "See who has access"]),
        (["SomethingNew"], ["SomethingNew"]),
        ([], ["Full access"]),  # not said: the safe reading
    ],
)
def test_words_for_each_right(stored, words):
    assert mailbox_rights({"AccessRights": stored}) == words


def test_the_report_names_each_right(db, two_tenants):
    t = _seed(db, two_tenants[0], ("g-u7", "ann@x.com", ["ChangePermission"]), ("g-u7", BOB, ["ReadPermission"]))
    people, table = _table(db, t, "By person")
    assert [(p["Person"], p["Mailboxes"], p["Full access"], p["Other rights"]) for p in people] == [
        ("ann@x.com", 1, "", f"info@x.com: {TAKES}")
    ]
    assert "1 person can change who has access" in table.intro and "give themselves full access" in table.intro
    assert not table.optional  # on the page, since somebody has one
    boxes, _ = _table(db, t, "By mailbox")
    assert [(b["Mailbox"], b["Full access"], b["Other rights"]) for b in boxes] == [
        ("info@x.com", "", f"ann@x.com: {TAKES}")
    ]
    every, _ = _table(db, t, "Every permission")
    assert {(e["Person"], e["Access"]) for e in every} == {("ann@x.com", TAKES), (BOB, "See who has access")}


def test_with_only_the_usual_rights_the_extra_column_stays_off_the_page(db, two_tenants):
    t = _seed(db, two_tenants[0], ("g-u7", "ann@x.com", ["FullAccess"]))
    people, table = _table(db, t, "By person")
    assert people[0]["Full access"] == "info@x.com" and people[0]["Other rights"] == ""
    assert table.optional == ("Other rights",) and "give themselves" not in table.intro


def test_an_outsider_who_can_take_access_is_flagged_like_one_who_has_it(db, two_tenants):
    t = _seed(
        db, two_tenants[0],
        ("g-u7", "eve@evil.com", ["ChangePermission"]), ("g-u7", "sam@evil.com", ["ReadPermission"]),
    )  # fmt: skip
    _, people = _table(db, t, "By person")
    assert people.flags == ["high"]
    every, table = _table(db, t, "Every permission")
    flags = dict(zip([e["Person"] for e in every], table.flags, strict=True))
    assert flags == {"eve@evil.com": "high", "sam@evil.com": "low"}


def test_a_line_for_each_right_loses_none(db, two_tenants):
    """Exchange can answer with more than one line for a person: the last one used to replace the rest."""
    t = _seed(db, two_tenants[0], ("g-u7", "ann@x.com", ["FullAccess"]), ("g-u7", "ann@x.com", ["ReadPermission"]))
    people, _ = _table(db, t, "By person")
    assert people[0]["Full access"] == "info@x.com"


def test_the_mailbox_page_says_what_they_can_do(db, two_tenants):
    t = _seed(db, two_tenants[0], ("g-u7", "eve@evil.com", ["ChangePermission"]), ("g-u7", BOB, ["ReadPermission"]))
    page = mailbox_page.build(db, t, "u7")
    part = next(p for p in page.parts if p.key == "access")
    assert [r[:2] for r in part.tables[0].rows] == [["eve@evil.com", TAKES]]
    assert any(
        "can change who has access to this mailbox, so they can give themselves" in str(f) for f in page.attention
    )
    rows, _ = mailbox_page.directory(db, t)
    assert {r.address: r.access for r in rows}["info@x.com"] == 1


def test_a_person_and_a_leaver_agree_with_the_report(db, two_tenants):
    t = _seed(db, two_tenants[0], ("g-u7", BOB, ["ChangePermission"]), ("g-u1", BOB, ["ReadPermission"]))
    mail = next(a for a in profile(db, t, "u2").parts if a.key == "mailbox")
    held = next(s for s in mail.tables if s.title == "Mailboxes this person can open or send from")
    assert [(r[0], r[2]) for r in held.rows] == [("info@x.com", TAKES)]
    stored = Stored(TenantSnapshot(db, t), datetime.now(UTC))
    box = next(b for b in stored.snap.objects("mailboxes", "mailbox") if b["_id"] == "u7")
    assert stored.who_opens(box) == [BOB]


def test_people_first_says_they_could_let_themselves_in(db, two_tenants):
    t = _seed(db, two_tenants[0], ("g-u1", "info@x.com", ["ChangePermission"]))
    said = str(build(db, t, "people-first", opens=everything).sections)
    assert "Can give themselves access to the mailbox of Ann" in said and "Can open the mailbox of" not in said


def test_every_right_reads_as_something_a_person_can_do():
    assert can("Full access") == "has full access to this mailbox"
    assert can("Delete the mailbox") == "can delete this mailbox"
    assert can("SomethingNew") == "has the right SomethingNew on this mailbox"
