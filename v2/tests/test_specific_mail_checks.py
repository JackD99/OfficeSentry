"""The library's email entries that join several sources (``mail_checks_tables.py``) and those on phishing tests
(``mail_tests_tables.py``): each finds what it should in made-up data, leaves out what it shouldn't, and says so when it
can't tell."""

from __future__ import annotations

import pytest

from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests.seed import seed_tenant
from tests.test_specific_mail import NOW, ago
from tests.test_specific_mail_joined import admin, click, lists, on_to, opens, own, phone, rule, to, user

BOX, ACCESS, WAYS = ("mailboxes", "mailbox"), ("mailboxes", "mailbox_permission"), ("mailboxes", "cas_mailbox")
ACCESS_READ, SENDS = ("mailboxes", "mailbox_permission_coverage"), ("mailboxes", "send_as")
USER, PERSON, ROLE = ("users", "user"), ("user_details", "person"), ("admin_roles", "role_assignment")
RULE, RULES_READ = ("inbox_rules", "inbox_rule"), ("inbox_rules", "inbox_rule_coverage")
LIST, PHONE = ("distribution_lists", "distribution_list"), ("mobile_devices", "mobile_device")
REPLY, REPLY_READ = ("auto_replies", "auto_reply"), ("auto_replies", "auto_reply_coverage")
RISK, RISK_READ = ("risky_users", "risky_user"), ("risky_users", "risky_user_status")
OLD, OLD_READ = ("legacy_signins", "legacy_signin"), ("legacy_signins", "legacy_signin_status")
CLICK, CLICK_READ = ("email_threats", "link_click"), ("email_threats", "email_threats_status")
FLOW, CONNECTOR = ("mail_protection", "transport_rule"), ("mail_protection", "connector")
MFA, SKU = ("mfa_registration", "mfa_registration"), ("tenant_profile", "subscribed_sku")
PARTS = ("mail_protection", "mail_protection_status")
TEST, RESULT = ("phishing_training", "phishing_simulation"), ("phishing_training", "phishing_result")
TRAINING, TESTS_READ = ("phishing_training", "phishing_training"), ("phishing_training", "phishing_status")
REPEAT = ("phishing_training", "phishing_repeat")

GONE = user("gone", accountEnabled=False, lastSignInDateTime=ago(90), signInActivityAvailable=True)
NAMES = ("ann", "bob", "cat", "gone")
ALL_READ = [{"_id": "checked", "checkedAt": {n: ago(1) for n in NAMES}}]


def read_whole(**more):
    return [
        {"_id": "status", "state": "read", "results": "read", "repeat": "read", "training": "read", "total": 2} | more
    ]


def sent_out(name, days, people=3, fell=0, reported=0):
    return {"_id": name, "name": name, "technique": "credentialHarvesting", "status": "succeeded",
            "launched": ago(days), "people": people, "clicked": fell, "compromised": fell,
            "reported": reported}  # fmt: skip


def result(test, who, **did):
    return {"_id": f"{test}:{who}", "simulation": test, "userId": who, "email": f"{who}@x.com", "name": who,
            "clicked": False, "compromised": False, "compromisedAt": None, "reported": False} | did  # fmt: skip


FELL = {"clicked": True, "compromised": True, "compromisedAt": ago(9)}
STAFF = [user(n, skuIds=["e3"], createdDateTime=ago(500)) for n in ("ann", "bob", "cat")]
BASE = {
    USER: [*STAFF, GONE], BOX: [own(n) for n in NAMES], ACCESS: [], ACCESS_READ: ALL_READ, SENDS: [], WAYS: [],
    PERSON: [], ROLE: [], RULE: [], RULES_READ: ALL_READ, LIST: [], PHONE: [], REPLY: [], REPLY_READ: ALL_READ,
    RISK: [], RISK_READ: [{"available": True}], OLD: [], OLD_READ: [{"available": True}], CLICK: [],
    CLICK_READ: [{"available": True, "parts": {"clicks": "read"}}], FLOW: [], CONNECTOR: [], MFA: [],
    PARTS: [{"available": True, "parts": {"rules": "read", "connectors": "read"}}],
    SKU: [{"skuId": "e3", "skuPartNumber": "SPE_E3", "servicePlans": [{"servicePlanName": "EXCHANGE_S_ENTERPRISE"}]},
          {"skuId": "tv", "skuPartNumber": "VISIOCLIENT", "servicePlans": [{"servicePlanName": "VISIO"},
                                                                      {"servicePlanName": "EXCHANGE_S_FOUNDATION"}]}],
    TESTS_READ: read_whole(), TEST: [sent_out("May", 60, fell=2), sent_out("June", 9, fell=1)], RESULT: [],
    TRAINING: [], REPEAT: [],
}  # fmt: skip
HIDES = {"delete": True}
WARNS = {"subjectContains": ["password"]}
DEPT = [{"_id": n, "department": "Sales"} for n in ("ann", "bob", "cat")]


def report_of(db, tenant_id, key, data, without=()):
    seed_tenant(db, tenant_id)
    for collector in without:
        db.execute("UPDATE runs SET status = 'failed' WHERE tenant_id = ? AND collector = ?", (tenant_id, collector))
    db.commit()
    tenant = store.get_tenant(db, tenant_id)
    snap = TenantSnapshot(db, tenant)
    for (collector, kind), rows in (BASE | data).items():
        if collector not in without:
            snap._objects[(collector, kind)] = [dict(r) for r in rows]
    return data_reports.build(db, tenant, ENTRIES[key].report, NOW, snap=snap, opens=data_reports.everything)


def found(db, tenant_id, key, data, *columns, **more):
    report = report_of(db, tenant_id, key, data, **more)
    assert not report.unavailable, report.unavailable
    answer = judge(report, ENTRIES[key])
    lines, names = answer.section.rows, answer.section.columns
    pick = [names.index(c) for c in columns] or [0]
    rows = [[", ".join(v) if isinstance(v := lines[i][c], list) else str(v) for c in pick] for i in answer.rows]
    return sorted(r if columns else r[0] for r in rows)


# An entry, data with rows it should find and rows it shouldn't, and the first cell of each it should.
CASES = [
    ("mail-break-in-signs",
     {BOX: [on_to("ann", "me@gmail.com"), on_to("bob", "ann@x.com"), own("cat")],
      RISK: [{"_id": "bob", "userId": "bob", "state": "dismissed"},
             {"_id": "cat", "userId": "cat", "state": "atRisk"}],
      CLICK: [click("bob", 2)], OLD: [{"_id": "b", "user": "bob@x.com", "userId": "bob", "succeeded": 0}]},
     ["ann@x.com", "cat@x.com"]),
    ("mail-break-in-several",
     {BOX: [on_to("ann", "me@gmail.com"), own("bob")],
      RULE: [rule("R", "ann", HIDES, WARNS), rule("S", "bob", HIDES, WARNS)]},
     ["ann@x.com"]),
    ("leavers-mail-loose-ends",
     {USER: [GONE, GONE | {"_id": "left", "userPrincipalName": "left@x.com", "mail": "left@x.com"}],
      BOX: [own("gone"), on_to("left", "ann@x.com")],
      REPLY: [{"_id": "gone", "mailboxId": "gone", "status": "alwaysEnabled"}]},
     ["left@x.com"]),
    ("leavers-mail-nobody",
     {USER: [*STAFF, GONE, GONE | {"_id": "left", "userPrincipalName": "left@x.com", "mail": "left@x.com"}],
      BOX: [own("gone"), own("left")], ACCESS: [opens("ann", "left")],
      ACCESS_READ: [{"_id": "checked", "checkedAt": {"gone": ago(1), "left": ago(1)}}]},
     ["gone@x.com"]),
    ("mailbox-depended-on-blocked", {LIST: [lists("Staff", "ann", "gone")]}, ["gone@x.com"]),
    ("licensed-no-mailbox",
     {USER: [*STAFF, user("visio", skuIds=["tv"]), user("none", skuIds=["e3"])], BOX: [own(n) for n in NAMES]},
     ["none@x.com"]),
    ("mailboxes-set-up-differently",
     {BOX: [own(f"p{n}", LitigationHoldEnabled=n > 0, ArchiveStatus="Active" if n > 4 else "None") for n in range(12)]},
     ["p0@x.com"]),
    ("phishing-tests-each-fell", {RESULT: [result("May", "ann", **FELL), result("May", "bob", reported=True)]},
     ["ann@x.com"]),
    ("phishing-tests-clicked-only", {RESULT: [result("May", "ann", **FELL), result("May", "bob", clicked=True)]},
     ["bob@x.com"]),
    ("phishing-tests-admins",
     {RESULT: [result("May", "ann", **FELL), result("May", "bob", **FELL), result("May", "cat", reported=True)],
      ROLE: [admin("bob"), admin("cat")]}, ["bob@x.com"]),
    ("phishing-tests-never", {RESULT: [result("May", "ann"), result("June", "bob")]}, ["cat@x.com"]),
    ("phishing-tests-never-reported",
     {RESULT: [result("May", "ann"), result("June", "ann", reported=True), result("June", "bob")]}, ["bob@x.com"]),
    ("phishing-training-finished",
     {TRAINING: [{"_id": "ann", "userId": "ann", "trainings": [
         {"name": "Links", "status": "completed", "assigned": ago(20), "completed": ago(12)},
         {"name": "Files", "status": "assigned", "assigned": ago(20), "completed": None}]}]}, ["ann@x.com"]),
]  # fmt: skip


@pytest.mark.parametrize(("key", "data", "finds"), CASES, ids=[c[0] for c in CASES])
def test_an_entry_finds_what_it_should_and_leaves_the_rest(db, two_tenants, key, data, finds):
    assert found(db, two_tenants[0], key, data) == finds


def test_the_signs_of_a_break_in_are_named_with_the_first_thing_to_do(db, two_tenants):
    data = {
        BOX: [on_to("ann", "me@gmail.com")], RISK: [{"_id": "ann", "userId": "ann", "state": "confirmedCompromised"}],
        RULE: [rule("R", "ann", HIDES, WARNS), rule("Off", "ann", to("me@gmail.com"), isEnabled=False)],
    }  # fmt: skip
    assert found(db, two_tenants[0], "mail-break-in-signs", data, "Signs", "What they are", "What to do first") == [[
        "3", "Microsoft says the account is at risk, An inbox rule hides warnings, Mail forwarded outside",
        "Reset the password, sign them out everywhere and check their sign-ins",
    ]]  # fmt: skip


def test_signs_that_were_not_looked_for_are_named(db, two_tenants):
    unread = {RISK_READ: [{"available": False}], CLICK_READ: [{"parts": {"clicks": "unlicensed"}}]}
    report = report_of(db, two_tenants[0], "mail-break-in-signs", unread, without=("inbox_rules",))
    said = " ".join(report.notes)
    assert "at risk" in said and "dangerous links" in said and "inbox rules" in said and "older mail apps" not in said
    assert judge(report, ENTRIES["mail-break-in-signs"]).problem


def test_signs_and_admins_who_fell_for_a_test_are_for_staff_only():
    held = [k for k in ENTRIES if k.startswith("mail-break-in-")] + ["phishing-tests-admins"]
    assert len(held) == 3 and all(ENTRIES[k].staff_only and not ENTRIES[k].sent for k in held)


def test_a_leavers_mailbox_shows_everything_left_open(db, two_tenants):
    data = {
        BOX: [on_to("gone", "me@gmail.com"), own("ann")], RULE: [rule("R", "gone", to("ann@x.com"))],
        LIST: [lists("Staff", "ann", "gone")], PHONE: [phone("P", "gone"), phone("Q", "gone", mailboxGone=True)],
        ACCESS: [opens("ann", "gone")],
    }  # fmt: skip
    columns = ("Loose ends", "Rules sending mail on", "Who can open it", "Lists", "Phones", "Automatic reply")
    assert found(db, two_tenants[0], "leavers-mail", data, *columns) == [["4", "1", "ann@x.com", "Staff", "1", "Off"]]


def test_a_leavers_mailbox_not_asked_about_is_not_called_closed(db, two_tenants):
    some = [{"_id": "checked", "checkedAt": {"ann": ago(1)}}]
    data = {ACCESS_READ: some, RULES_READ: some, REPLY_READ: some, LIST: [lists("L", "ann", memberCount=900)]}
    columns = ("Rules sending mail on", "Who can open it", "Lists", "Automatic reply")
    assert found(db, two_tenants[0], "leavers-mail", data, *columns) == [["Not known"] * 4]
    assert found(db, two_tenants[1], "leavers-mail-nobody", data) == []


def test_everything_that_uses_a_mailbox_is_listed(db, two_tenants):
    data = {
        BOX: [own("ann"), on_to("bob", "ann@x.com"), own("cat")], RULE: [rule("Fwd", "cat", to("ann@x.com"))],
        FLOW: [{"_id": "f", "Name": "Copies", "State": "Enabled", "Mode": "Enforce", "BlindCopyTo": ["ann@x.com"]}],
        LIST: [lists("Staff", "ann", ManagedBy=["ann"])], ACCESS: [opens("cat", "ann")],
    }  # fmt: skip
    assert found(db, two_tenants[0], "mailbox-depended-on", data, "Mailbox", "How", "What or who") == [
        ["ann@x.com", "A mail flow rule sends to it", "Copies"],
        ["ann@x.com", "An inbox rule sends to it", "cat@x.com: Fwd"],
        ["ann@x.com", "Gets a mailbox's forwarded mail", "bob@x.com"],
        ["ann@x.com", "On a distribution list", "Staff"],
        ["ann@x.com", "Others use it: Full access", "cat@x.com"],
        ["ann@x.com", "Owns a distribution list", "Staff"],
    ]


def test_a_new_person_is_compared_with_their_team(db, two_tenants):
    data = {
        USER: [*STAFF, user("new", createdDateTime=ago(3), skuIds=["e3"])], BOX: [own("new"), own("ann")],
        PERSON: [*DEPT, {"_id": "new", "department": "Sales"}],
        LIST: [lists("Sales", "ann", "bob", "cat"), lists("Two", "ann", "bob"), lists("Mine", "new")],
    }  # fmt: skip
    columns = ("Person", "Mailbox", "Lists they're on", "Lists their team is on")
    assert found(db, two_tenants[0], "starters-mail", data, *columns) == [["new@x.com", "Ready", "Mine", "Sales"]]


def test_what_is_usual_is_not_known_with_few_mailboxes(db, two_tenants):
    few = {BOX: [own("ann", LitigationHoldEnabled=True), own("bob"), own("cat")]}
    key = "mailboxes-set-up-differently"
    assert judge(report_of(db, two_tenants[0], key, few), ENTRIES[key]).problem


def test_outside_organisations_are_joined_by_domain(db, two_tenants):
    guest, way_in = "jo_firm#EXT#@x.com", {"direction": "in", "Enabled": True}
    data = {
        USER: [*STAFF, user("jo", mail="jo@firm.example", userType="Guest", userPrincipalName=guest)],
        BOX: [own("ann"), on_to("bob", "al@firm.example")], ACCESS: [opens("jo", "ann") | {"User": guest}],
        CONNECTOR: [way_in | {"_id": "c", "Name": "Firm", "SenderDomains": ["smtp:firm.example;1"]},
                    way_in | {"_id": "d", "Name": "Any", "SenderDomains": ["smtp:*;1"]}],
    }  # fmt: skip
    columns = ("Domain", "Ways in", "Mailboxes they can use", "Mail sent on to them", "Connectors")
    assert found(db, two_tenants[0], "mail-outside-organisations", data, *columns) == [
        ["firm.example", "3", "ann@x.com", "bob@x.com", "Firm"]
    ]


def test_results_are_added_up_by_month_and_by_department(db, two_tenants):
    month = {TEST: [sent_out("A", 0, 10, 4, 1), sent_out("B", 0, 10, 1, 4), sent_out("Lost", 0) | {"people": None}]}
    columns = ("Tests", "Emails sent", "Fell for it", "Share who fell", "Reported", "Share who reported")
    assert found(db, two_tenants[0], "phishing-tests-by-month", month, *columns) == [
        ["2", "20", "5", "25%", "5", "25%"]
    ]
    teams = {
        PERSON: [{"_id": "ann", "department": "Sales"}, {"_id": "bob", "department": "Sales"}],
        RESULT: [result("May", "ann", **FELL), result("June", "ann", **FELL), result("May", "bob", reported=True),
                 result("May", "cat"), result("May", "gone", **FELL)],
    }  # fmt: skip
    columns = ("Department", "People tested", "Fell for one", "Share who fell", "Reported one")
    assert found(db, two_tenants[1], "phishing-tests-by-department", teams, *columns) == [
        ["No department", "1", "0", "0%", "0"], ["Sales", "2", "1", "50%", "1"],
    ]  # fmt: skip


def test_nobody_is_called_never_tested_when_a_tests_results_were_lost(db, two_tenants):
    lost = {TEST: [sent_out("May", 60), sent_out("June", 9) | {"people": None}], RESULT: [result("May", "ann")]}
    said = found(db, two_tenants[0], "phishing-tests-last", lost, "Person", "Never tested", "Reported one")
    assert said == [["ann@x.com", "No", "Not known"], ["bob@x.com", "Not known", "Not known"],
                    ["cat@x.com", "Not known", "Not known"]]  # fmt: skip
    older = {TESTS_READ: read_whole(total=30), RESULT: [result("May", "ann")]}
    assert found(db, two_tenants[1], "phishing-tests-never", older) == []


def test_a_collection_that_failed_is_listed_as_not_read(db, two_tenants):
    rows = found(db, two_tenants[0], "mail-not-read", {}, "Part", "Why", without=("quarantine",))
    assert ["Quarantine", "The collection failed"] in rows
