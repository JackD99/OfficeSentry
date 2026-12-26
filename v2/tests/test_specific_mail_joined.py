"""The library's joined email entries (``mail_tables.py``): each finds what it should in made-up data and leaves out
what it shouldn't, and none of them says "none" when something it needs was never read."""

from __future__ import annotations

import pytest

from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports.registry import source_of
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests.seed import seed_tenant
from tests.test_specific_mail import BOX, LIST, NOW, PHONE, RIGHTS, RULE, SHARED, SIZE, USER, ago, box, size

GB = 1024**3
SEND_AS, ROLE = ("mailboxes", "send_as"), ("admin_roles", "role_assignment")
MFA, PERSON = ("mfa_registration", "mfa_registration"), ("user_details", "person")
REPLY, REPLIES = ("auto_replies", "auto_reply"), ("auto_replies", "auto_reply_coverage")
RULES_READ, RIGHTS_READ = ("inbox_rules", "inbox_rule_coverage"), ("mailboxes", "mailbox_permission_coverage")
WAYS, FLOW = ("mailboxes", "cas_mailbox"), ("mail_protection", "transport_rule")
HELD, CLICK = ("quarantine", "quarantine_person"), ("email_threats", "link_click")
DOMAIN, GROUPS = ("mailboxes", "accepted_domain"), ("groups", "group")

NOTHING = {
    key: [] for key in (SEND_AS, ROLE, MFA, PERSON, REPLY, REPLIES, RULE, RULES_READ, RIGHTS, RIGHTS_READ, FLOW, GROUPS)
} | {DOMAIN: [{"DomainName": "x.com"}, {"DomainName": "x.onmicrosoft.com"}]}


def user(name, **more):
    return {
        "_id": name, "userPrincipalName": f"{name}@x.com", "mail": f"{name}@x.com", "displayName": name,
        "accountEnabled": True, "userType": "Member", "licensed": True, "onPremisesSyncEnabled": False,
    } | more  # fmt: skip


def own(name, address="", **more):
    address = address or f"{name}@x.com"
    return box(address) | {
        "_id": name, "ExternalDirectoryObjectId": name, "Guid": f"g-{name}", "Name": name, "Alias": name,
        "UserPrincipalName": f"{name}@x.com", "RecipientTypeDetails": "UserMailbox", "ForwardingAddress": None,
        "ForwardingRecipient": None, "GrantSendOnBehalfTo": [], "HiddenFromAddressListsEnabled": False,
        "WhenMailboxCreated": ago(400),
    } | more  # fmt: skip


def opens(person, name, *rights):
    return {"_id": f"{name}|{person}", "User": f"{person}@x.com", "mailbox": f"{name}@x.com", "mailboxId": name,
            "AccessRights": list(rights or ("FullAccess",))}  # fmt: skip


def sends(person, name):
    return {"_id": f"{name}|{person}|s", "Identity": name, "Trustee": f"{person}@x.com", "AccessRights": ["SendAs"]}


def admin(name):
    return {"_id": f"r-{name}", "principalId": name, "principalType": "user", "privileged": True,
            "roleName": "Global Administrator", "assignment": "active"}  # fmt: skip


def rule(name, whose, does, looks=None, **more):
    return {"_id": f"{whose}:{name}", "displayName": name, "mailbox": f"{whose}@x.com", "mailboxId": whose,
            "mailboxType": "UserMailbox", "actions": does, "conditions": looks or {}, "exceptions": {},
            "isEnabled": True, "hasError": False, "sequence": 1, "moveToFolderName": None} | more  # fmt: skip


def on_to(name, address):
    return own(name, ForwardingSmtpAddress=f"smtp:{address}")


def to(*addresses):
    return {"forwardTo": [{"emailAddress": {"address": a}} for a in addresses]}


def lists(name, *people, **more):
    members = [{"id": p, "name": p, "address": f"{p}@x.com", "type": "UserMailbox"} for p in people]
    return {"_id": name, "Guid": name, "ExternalDirectoryObjectId": name, "DisplayName": name, "Name": name,
            "PrimarySmtpAddress": f"{name}@x.com".lower(), "members": members, "memberCount": len(members),
            "membersRead": True, "ManagedBy": []} | more  # fmt: skip


def phone(name, whose, **more):
    return {"_id": name, "Guid": name, "DeviceId": name, "FriendlyName": name, "mailbox": f"{whose}@x.com",
            "mailboxId": whose, "mailboxGone": False} | more  # fmt: skip


def held(name, **kinds):
    return {"_id": f"{name}@x.com", "address": f"{name}@x.com", "days": {ago(2)[:10]: kinds}}


def click(person, days, outcome="blocked", site="bad.example"):
    return {"_id": f"{person}{days}{outcome}", "person": f"{person}@x.com", "at": ago(days), "outcome": outcome,
            "domain": site, "app": "Email client", "byAdmin": False}  # fmt: skip


TWO = [user("ann"), user("bob")]
GONE = user("gone", accountEnabled=False)
STAFF = [*TWO, GONE]

# Each entry, the data it's given (rows like the seeded one, with these fields instead), and the first cell of every
# row it should find. The other rows are there to be left out.
JOINED = [
    ("mailboxes-new", {BOX: [own("ann", WhenMailboxCreated=ago(3)), own("bob")]}, ["ann@x.com"]),
    ("mailboxes-no-licence",
     {USER: [user("ann", licensed=False), user("bob"), user("info", licensed=False)],
      BOX: [own("ann"), own("bob"), own("info", **SHARED)]},
     ["ann@x.com"]),
    ("mailboxes-hidden", {BOX: [own("ann", HiddenFromAddressListsEnabled=True), own("bob")]}, ["ann@x.com"]),
    ("leavers-in-address-list",
     {USER: [*STAFF, user("hid", accountEnabled=False)],
      BOX: [own("ann"), own("gone"), own("hid", HiddenFromAddressListsEnabled=True)]},
     ["gone@x.com"]),
    ("mailboxes-other-sign-in-name", {BOX: [own("ann", "ann.p@x.com"), own("bob", "BOB@x.com")]}, ["ann.p@x.com"]),
    ("mailboxes-onmicrosoft", {BOX: [own("ann", "ann@x.onmicrosoft.com"), own("bob")]}, ["ann@x.onmicrosoft.com"]),
    ("mailboxes-same-name",
     {BOX: [own("ann", DisplayName="Ann Lee"), own("bob", DisplayName="ann lee "), own("cat")]},
     ["ann@x.com", "bob@x.com"]),
    ("mailboxes-synced", {USER: [user("ann", onPremisesSyncEnabled=True), user("bob")], BOX: [own("ann"), own("bob")]},
     ["ann@x.com"]),
    ("mailboxes-admins", {ROLE: [admin("ann"), admin("bob") | {"privileged": False}]}, ["ann@x.com"]),
    ("mailboxes-way-in-off",
     {WAYS: [{"_id": "ann", "OWAEnabled": False}, {"_id": "bob", "OWAEnabled": True, "ActiveSyncEnabled": True,
                                                  "MAPIEnabled": True, "EwsEnabled": True}]},
     ["ann@x.com"]),
    ("leavers-no-reply",
     {USER: [*STAFF, *(user(n, accountEnabled=False) for n in ("told", "sent"))],
      BOX: [own("ann"), own("gone"), own("told"), on_to("sent", "ann@x.com")],
      REPLY: [{"_id": "told", "mailboxId": "told", "status": "alwaysEnabled"}]},
     ["gone@x.com"]),
    ("mailboxes-smaller-limit",
     {BOX: [own(n) for n in ("a", "b", "c", "d", "e")],
      SIZE: [*(size(n, mailboxId=n) for n in ("a", "b", "c")), size("d", mailboxId="d", sendQuotaBytes=50 * GB),
             size("e", mailboxId="e", sendQuotaBytes=200 * GB)]},
     ["d@x.com"]),
    ("mailboxes-larger-limit",
     {BOX: [own(n) for n in ("a", "b", "c", "d", "e")],
      SIZE: [*(size(n, mailboxId=n) for n in ("a", "b", "c")), size("d", mailboxId="d", sendQuotaBytes=50 * GB),
             size("e", mailboxId="e", sendQuotaBytes=200 * GB)]},
     ["e@x.com"]),
    ("shared-mailboxes-nobody",
     {BOX: [own("empty", **SHARED), own("info", **SHARED), own("ann")], RIGHTS: [opens("ann", "info")]},
     ["empty@x.com"]),
    ("shared-mailboxes-one-person",
     {BOX: [own("one", **SHARED), own("two", **SHARED), own("none", **SHARED)], USER: STAFF,
      RIGHTS: [opens("ann", "one"), opens("gone", "one"), opens("ann", "two"), opens("bob", "two"),
               opens("gone", "none")]},
     ["one@x.com"]),
    ("mailboxes-many-people",
     {BOX: [own("busy", **SHARED), own("four", **SHARED)],
      RIGHTS: [*(opens(f"p{n}", "busy") for n in range(5)), *(opens(f"p{n}", "four") for n in range(4))]},
     ["busy@x.com"]),
    ("booking-pages", {BOX: [own("visits", RecipientTypeDetails="SchedulingMailbox"), own("ann")]}, ["visits@x.com"]),
    ("mailboxes-most-rules",
     {RULE: [*(rule(f"r{n}", "ann", {"markAsRead": True}) for n in range(10)),
             *(rule(f"r{n}", "bob", {"markAsRead": True}) for n in range(9))]},
     ["ann@x.com"]),
    ("mailbox-access-to-admins", {ROLE: [admin("ann")], RIGHTS: [opens("bob", "ann"), opens("ann", "bob")]},
     ["ann@x.com"]),
    ("mailbox-access-by-admins", {ROLE: [admin("ann")], RIGHTS: [opens("bob", "ann"), opens("ann", "bob")]},
     ["bob@x.com"]),
    ("mailbox-access-no-mfa",
     {MFA: [{"_id": "ann", "isMfaCapable": False}, {"_id": "bob", "isMfaCapable": True}],
      RIGHTS: [opens("bob", "ann"), opens("ann", "bob")]},
     ["bob@x.com"]),
    ("mailbox-access-departments",
     {USER: [*TWO, user("cat")], BOX: [own("ann"), own("bob"), own("info", **SHARED)],
      PERSON: [{"_id": n, "department": d} for n, d in (("ann", "Sales"), ("bob", "Finance"), ("cat", "Sales"))],
      RIGHTS: [opens("bob", "ann"), opens("cat", "ann"), opens("bob", "info")]},
     ["ann@x.com"]),
    ("mailbox-access-groups",
     {GROUPS: [{"_id": "g", "displayName": "Team", "mail": "team@x.com", "memberCount": 7}],
      RIGHTS: [opens("team", "ann"), opens("ann", "bob")]},
     ["ann@x.com"]),
    ("mailbox-access-odd-rights",
     {RIGHTS: [opens("bob", "ann", "ChangeOwner"), opens("ann", "bob"), opens("cat", "info", "ReadPermission")]},
     ["ann@x.com"]),
    ("mailbox-access-outsiders",  # seeing who has access is no way in
     {RIGHTS: [opens("eve", "ann", "ChangePermission") | {"User": "eve@evil.com"}, opens("cat", "bob"),
               opens("sam", "info", "ReadPermission") | {"User": "sam@evil.com"}]},
     ["ann@x.com"]),
    ("mailbox-access-cant-send",
     {BOX: [own("info", **SHARED), own("team", **SHARED), own("ann")],
      RIGHTS: [opens("bob", "info"), opens("bob", "team"), opens("bob", "ann")], SEND_AS: [sends("bob", "team")]},
     ["info@x.com"]),
    ("mailbox-access-cant-open", {RIGHTS: [opens("ann", "bob")], SEND_AS: [sends("ann", "bob"), sends("bob", "ann")]},
     ["ann@x.com"]),
    ("mail-sent-to-personal",
     {BOX: [on_to("ann", "a@gmail.com"), on_to("bob", "b@other.example")],
      RULE: [rule("Home", "bob", to("bob@hotmail.co.uk")), rule("Was", "bob", to("bob@yahoo.com"), isEnabled=False)]},
     ["ann@x.com", "bob@x.com"]),
    ("mail-sent-on-leavers",
     {USER: STAFF, BOX: [on_to("gone", "ann@x.com"), on_to("ann", "bob@x.com")]},
     ["gone@x.com"]),
    ("mail-sent-to-leavers",
     {USER: [*STAFF, user("info", accountEnabled=False)],
      BOX: [on_to("ann", "gone@x.com"), on_to("bob", "info@x.com"),
            own("gone"), own("info", **SHARED)]},
     ["ann@x.com"]),
    ("mail-sent-nowhere",
     {BOX: [own("ann", ForwardingAddress="Old Person"), own("bob", ForwardingAddress="ann",
                                                          ForwardingRecipient={"PrimarySmtpAddress": "ann@x.com"})]},
     ["ann@x.com"]),
    ("mail-sent-on-chains",
     {USER: [*TWO, user("cat"), user("dan")],
      BOX: [on_to("ann", "bob@x.com"), on_to("bob", "cat@x.com"), own("cat")]},
     ["ann@x.com"]),
    ("mail-sent-on-admins",
     {ROLE: [admin("ann")], BOX: [on_to("ann", "bob@x.com"), on_to("bob", "ann@x.com")]},
     ["ann@x.com"]),
    ("inbox-rules-hide-warnings",
     {RULE: [rule("Hide", "ann", {"delete": True}, {"subjectContains": ["Password reset"]}),
             rule("Tidy", "bob", {"delete": True}, {"subjectContains": ["Lunch menu"]}),
             rule("Keep", "bob", to("ann@x.com"), {"subjectContains": ["Password reset"]})]},
     ["ann@x.com"]),
    ("inbox-rules-to-leavers",
     {USER: STAFF, BOX: [own("ann"), own("bob"), own("gone")],
      RULE: [rule("Old", "ann", to("gone@x.com")), rule("New", "bob", to("ann@x.com"))]},
     ["ann@x.com"]),
    ("inbox-rules-broken",
     {RULE: [rule("Bad", "ann", {"markAsRead": True}, hasError=True), rule("Good", "bob", {"markAsRead": True})]},
     ["ann@x.com"]),
    ("inbox-rules-stop-others",
     {RULE: [rule("First", "ann", {"stopProcessingRules": True}), rule("Next", "ann", {"delete": True}, sequence=2),
             rule("Only", "bob", {"stopProcessingRules": True})]},
     ["ann@x.com"]),
    ("list-people-leavers", {USER: STAFF, LIST: [lists("Staff", "ann", "gone")]}, ["gone@x.com"]),
    ("lists-anybody-joins",
     {LIST: [lists("Social", MemberJoinRestriction="Open"), lists("Pay", MemberJoinRestriction="Closed")]}, ["Social"]),
    ("lists-approval",
     {LIST: [lists("Board", ModerationEnabled=True), lists("Staff", ModerationEnabled=False)]}, ["Board"]),
    ("lists-same-people",
     {LIST: [lists("A", "ann", "bob"), lists("B", "bob", "ann"), lists("C", "ann", "cat"), lists("D", "ann")]},
     ["A", "B"]),
    ("mail-phones-several",
     {PHONE: [*(phone(f"a{n}", "ann") for n in range(3)), *(phone(f"b{n}", "bob") for n in range(2)),
              phone("old", "bob", mailboxGone=True)]},
     ["ann@x.com"] * 3),
    ("mail-phones-shared",
     {PHONE: [phone("p1", "ann"), phone("p2", "bob", DeviceId="P1"), phone("p3", "bob")]}, ["ann@x.com", "bob@x.com"]),
    ("mail-phones-not-managed", {PHONE: [phone("p1", "ann", IsManaged=False), phone("p2", "bob", IsManaged=True)]},
     ["ann@x.com"]),
    ("mail-phones-wipes",
     {PHONE: [phone("p1", "ann", DeviceWipeRequestTime=ago(1)), phone("p2", "bob")]}, ["ann@x.com"]),
    ("attacked-people-no-mfa",
     {MFA: [{"_id": "ann", "isMfaCapable": False}, {"_id": "bob", "isMfaCapable": True}],
      HELD: [held("ann", phish=1), held("bob", phish=1)]},
     ["ann@x.com"]),
    ("attacked-admins", {ROLE: [admin("ann")], HELD: [held("ann", phish=2), held("bob", phish=1)]}, ["ann@x.com"]),
    ("held-mail-attachments", {HELD: [held("ann", file_type=2, spam=1), held("bob", spam=1)]}, ["ann@x.com"]),
    ("held-mail-own-rules", {HELD: [held("ann", rule=2), held("bob", dlp=1, bulk=2)]}, ["ann@x.com", "bob@x.com"]),
    ("link-clickers-repeat", {CLICK: [click("ann", 2), click("ann", 9), click("bob", 3)]}, ["ann@x.com"]),
    ("link-clickers-old-password",
     {USER: [user("ann", lastPasswordChangeDateTime=ago(50)), user("bob", lastPasswordChangeDateTime=ago(1)),
             user("cat", lastPasswordChangeDateTime=ago(50))],
      CLICK: [click("ann", 5, "went_past"), click("bob", 5, "went_past"), click("cat", 5)]},
     ["ann@x.com"]),
    ("mailboxes-refuse-outside",
     {BOX: [own("ann", RequireSenderAuthenticationEnabled=True, MaxReceiveSize="36 MB"),
            own("bob", MaxReceiveSize="50 MB"), own("cat", MaxReceiveSize="36 MB")]},
     ["ann@x.com"]),
]  # fmt: skip


def report_of(db, tenant_id, key, data):
    seed_tenant(db, tenant_id)
    tenant = store.get_tenant(db, tenant_id)
    snap = TenantSnapshot(db, tenant)
    for (collector, kind), rows in (NOTHING | {USER: TWO, BOX: [own("ann"), own("bob")]} | data).items():
        like = (snap.objects(collector, kind) or [{}])[0]
        snap._objects[(collector, kind)] = [like | row for row in rows]
    return data_reports.build(db, tenant, ENTRIES[key].report, NOW, snap=snap, opens=data_reports.everything)


@pytest.mark.parametrize(("key", "data", "expected"), JOINED, ids=[c[0] for c in JOINED])
def test_a_joined_entry_finds_its_rows_and_no_others(db, two_tenants, key, data, expected):
    found = judge(report_of(db, two_tenants[0], key, data), ENTRIES[key])
    assert not found.problem
    assert sorted(str(found.section.rows[r][0]) for r in found.rows) == expected
    assert len(found.section.rows) > len(expected)  # there was something to leave out


# What each joined source can't tell without a collector: an entry, and the collector it needs.
UNREAD = [
    ("mailboxes-admins", ROLE), ("mailbox-access-to-admins", ROLE), ("mail-sent-on-admins", ROLE),
    ("inbox-rules-admins", ROLE), ("attacked-admins", ROLE), ("mailbox-access-no-mfa", MFA),
    ("attacked-people-no-mfa", MFA), ("mailbox-access-departments", PERSON), ("mailboxes-smaller-limit", SIZE),
    ("leavers-no-reply", REPLY), ("mailboxes-most-rules", RULE), ("mailboxes-by-department", PERSON),
    ("mail-sent-to-personal", FLOW), ("mail-phones-shared", PHONE), ("list-people-leavers", LIST),
]  # fmt: skip


@pytest.mark.parametrize(("key", "source"), UNREAD, ids=[u[0] for u in UNREAD])
def test_nothing_is_said_to_be_none_when_what_it_needs_was_never_read(db, two_tenants, key, source):
    seed_tenant(db, two_tenants[0])
    db.execute("UPDATE runs SET status = 'failed' WHERE tenant_id = ? AND collector = ?", (two_tenants[0], source[0]))
    db.commit()
    tenant = store.get_tenant(db, two_tenants[0])
    snap = TenantSnapshot(db, tenant)
    assert not snap.has(source[0])
    for kind, rows in (NOTHING | {USER: TWO, BOX: [own("ann"), own("bob")]}).items():
        if snap.has(kind[0]):
            like = (snap.objects(*kind) or [{}])[0]
            snap._objects[kind] = [like | row for row in rows]
    made = data_reports.build(db, tenant, ENTRIES[key].report, NOW, snap=snap, opens=data_reports.everything)
    found = judge(made, ENTRIES[key])
    assert not found.rows and not found.known


def cells(db, tenant_id, key, data, *columns):
    section = judge(report_of(db, tenant_id, key, data), ENTRIES[key]).section
    return [[str(row[section.columns.index(c)]) for c in columns] for row in section.rows]


def test_a_mailbox_not_asked_about_yet_has_nobody_counted(db, two_tenants):
    data = {BOX: [own("info", **SHARED), own("new", **SHARED)], RIGHTS_READ: [{"checkedAt": {"info": ago(1)}}]}
    found = judge(report_of(db, two_tenants[0], "shared-mailboxes-nobody", data), ENTRIES["shared-mailboxes-nobody"])
    assert [found.section.rows[r][0] for r in found.rows] == ["info@x.com"]
    assert found.unsure == 1  # the one that wasn't


def test_a_group_with_access_leaves_what_is_missing_unsaid(db, two_tenants):
    data = {
        GROUPS: [{"_id": "g", "displayName": "Team", "mail": "team@x.com", "memberCount": 7}],
        BOX: [own("info", **SHARED)],
        RIGHTS: [opens("ann", "info")],
        SEND_AS: [sends("team", "info")],
    }
    columns = ("Person", "What's missing", "People in the group")
    assert cells(db, two_tenants[0], "mailbox-access-cant-send", data, *columns) == [
        ["ann@x.com", "Not known", ""],
        ["Team", "", "7"],
    ]


def test_forwarding_that_comes_back_round_says_so(db, two_tenants):
    boxes = [on_to("ann", "bob@x.com"), on_to("bob", "ann@x.com"), on_to("cat", "ann@x.com")]
    data = {USER: [*TWO, user("cat")], BOX: boxes}
    assert cells(db, two_tenants[0], "mail-sent-on", data, "Mailbox", "Steps", "Ends up at") == [
        ["ann@x.com", "2", "Goes round in a loop"],
        ["bob@x.com", "2", "Goes round in a loop"],
        ["cat@x.com", "3", "Goes round in a loop"],
    ]


def test_outside_domains_say_who_sends_there_and_how(db, two_tenants):
    data = {
        BOX: [on_to("ann", "a@gmail.com"), on_to("bob", "b@other.example")],
        RULE: [rule("Home", "bob", to("bob@gmail.com"), isEnabled=False)],
        FLOW: [{"_id": "f", "Name": "Copy", "State": "Enabled", "Mode": "Enforce", "BlindCopyTo": ["c@other.example"],
                "RedirectMessageTo": [], "AddToRecipients": [], "CopyTo": []}],
    }  # fmt: skip
    columns = ("Domain", "Whose it is", "Sent from", "How")
    assert cells(db, two_tenants[0], "mail-sent-on-domains", data, *columns) == [
        ["gmail.com", "Anybody can have an address", "ann@x.com, bob@x.com", "Inbox rule, Mailbox setting"],
        ["other.example", "An organisation", "bob@x.com, Mail the rule picks", "Mail flow rule, Mailbox setting"],
    ]


def test_only_what_is_sent_as_a_list_is_in_the_table_of_lists(db, two_tenants):
    data = {LIST: [lists("News", "ann"), lists("Staff")], SEND_AS: [sends("ann", "News"), sends("ann", "bob")]}
    found = cells(db, two_tenants[0], "lists-send-as", data, "List", "Person", "Account")
    assert found == [["News", "ann@x.com", "Active"]]


def test_an_alias_of_somebody_here_is_not_called_gone(db, two_tenants):
    """Extra addresses aren't kept, so one that matches nobody isn't known to be nobody's."""
    data = {BOX: [on_to("ann", "sales@x.com"), own("bob")]}
    assert cells(db, two_tenants[0], "mail-sent-on", data, "Goes to", "Who that is", "Their account") == [
        ["sales@x.com", "Colleague", "Not known"]
    ]


def test_mailboxes_are_counted_by_type_department_and_domain(db, two_tenants):
    data = {
        USER: [*TWO, user("cat")],
        BOX: [own("ann"), own("bob"), own("cat", "cat@y.com"), own("info", **SHARED)],
        PERSON: [{"_id": "ann", "department": "Sales"}, {"_id": "bob", "department": "Sales"}],
        SIZE: [size("ann@x.com", full=3, mailboxId="ann"), size("bob@x.com", full=5, mailboxId="bob")],
        DOMAIN: [{"DomainName": "x.com", "Default": True}, {"DomainName": "z.com", "Default": False}],
    }
    tenant = two_tenants[0]
    assert cells(db, tenant, "mailboxes-by-type", data, "Type", "Mailboxes", "Total size", "Largest mailbox") == [
        ["User", "3", "8.0 GB", "bob@x.com"],
        ["Shared", "1", "", ""],
    ]
    assert cells(db, tenant, "mailboxes-by-department", data, "Department", "Mailboxes", "Total size") == [
        ["Sales", "2", "8.0 GB"],
        ["No department", "1", ""],
    ]
    assert cells(db, tenant, "mailboxes-by-domain", data, "Domain", "Mailboxes", "Default domain") == [
        ["x.com", "3", "Yes"],
        ["y.com", "1", ""],
        ["z.com", "0", "No"],
    ]


def test_who_is_attacked_and_who_clicks_is_for_staff_and_never_emailed():
    source = source_of("mail-attacks-people")
    assert source.staff_only and not source.sent
