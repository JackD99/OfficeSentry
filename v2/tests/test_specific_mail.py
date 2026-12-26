"""The library's email entries the demo has no rows for: each finds what it should, and leaves out what it shouldn't."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests.seed import seed_tenant

GB = 1024**3
NOW = datetime.now(UTC)
SIZE, BOX = ("mailbox_usage", "mailbox_size"), ("mailboxes", "mailbox")
RIGHTS, PHONE = ("mailboxes", "mailbox_permission"), ("mobile_devices", "mobile_device")
RULE, FLOW = ("inbox_rules", "inbox_rule"), ("mail_protection", "transport_rule")
LIST, USER = ("distribution_lists", "distribution_list"), ("users", "user")
CONNECTOR, POLICY = ("mail_protection", "connector"), ("mail_protection", "protection_policy")
THREATS = ("email_threats", "threat_day")


def ago(days):
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def size(name, items=500, full=10, **more):
    return {
        "_id": name,
        "mailbox": name,
        "itemCount": items,
        "sendQuotaBytes": 100 * GB,
        "totalBytes": full * GB,
    } | more


def box(name, **more):
    return {"_id": name, "PrimarySmtpAddress": name, "DisplayName": name, "ForwardingSmtpAddress": None} | more


def opens(person, name, **more):
    return {"_id": f"{name}|{person}", "User": person, "mailbox": name, "mailboxId": name} | more


def rule(name, actions):
    return {"_id": name, "displayName": name, "actions": actions, "moveToFolderName": None, "conditions": {}}


def flow(name, **more):
    kept = ("ApplyHtmlDisclaimerText", "PrependSubject")
    return {"_id": name, "Name": name, "Guid": name} | dict.fromkeys(kept) | more


def group(name, *kinds):
    members = [{"id": f"{name}{n}", "name": f"M{n}", "address": f"m{n}@x.com", "type": k} for n, k in enumerate(kinds)]
    return {"_id": name, "DisplayName": name, "members": members, "memberCount": len(members), "externalCount": 0}


def shared_account(name, last, **more):
    return {"_id": name, "userPrincipalName": name, "accountEnabled": True, "lastSignInDateTime": last} | more


SHARED = {"RecipientTypeDetails": "SharedMailbox"}

# Each entry, the data it's given (rows like the seeded one, with these fields instead), and the first cell of every
# row it should find. The other rows are there to be left out.
CASES = [
    ("mailboxes-full",
     {SIZE: [size("full@x.com", full=100), size("over@x.com", full=103), size("near@x.com", full=99)]},
     ["full@x.com", "over@x.com"]),
    ("mailboxes-almost-empty",
     {SIZE: [size("new@x.com", 3), size("used@x.com", 50), size("shared@x.com", 0, mailboxType="SharedMailbox")]},
     ["new@x.com"]),
    ("mailbox-auditing-off",
     {BOX: [box("off@x.com", AuditEnabled=False), box("on@x.com", AuditEnabled=True), box("unread@x.com")]},
     ["off@x.com"]),
    ("mailboxes-no-account",
     {BOX: [box("ann@x.com"), box("lost@x.com", ExternalDirectoryObjectId="gone")]}, ["lost@x.com"]),
    ("mailbox-access-colleagues",
     {BOX: [box("boss@x.com"), box("info@x.com", **SHARED)], ("mailboxes", "send_as"): [],
      RIGHTS: [opens("ann@x.com", "boss@x.com"), opens("ann@x.com", "info@x.com")]},
     ["boss@x.com"]),
    ("mailbox-access-most",
     {RIGHTS: [*(opens("ann@x.com", f"box{n}@x.com") for n in range(5)),
               *(opens("bob@x.com", f"box{n}@x.com") for n in range(4))],
      ("mailboxes", "send_as"): []},
     ["ann@x.com"]),
    ("shared-mailboxes-signed-in",
     {BOX: [box(f"{n}@x.com", ExternalDirectoryObjectId=n, **SHARED) for n in ("used", "old", "shut")],
      USER: [shared_account("used", ago(3)), shared_account("old", ago(200)),
             shared_account("shut", ago(3), accountEnabled=False)]},
     ["used@x.com"]),
    ("shared-mailboxes-licensed",
     {BOX: [box(f"{n}@x.com", ExternalDirectoryObjectId=n, **SHARED) for n in ("paid", "free")],
      USER: [shared_account("paid", None), shared_account("free", None, licensed=False)]},
     ["paid@x.com"]),
    ("forwarding-gets-out",
     {("mailboxes", "outbound_spam_policy"): [{"AutoForwardingMode": "On"}], RULE: [],
      BOX: [box("out@x.com", ForwardingSmtpAddress="smtp:me@gmail.com"),
            box("in@x.com", ForwardingSmtpAddress="smtp:ann@x.com")]},
     ["out@x.com"]),
    ("inbox-rules-delete",
     {RULE: [rule("Bin it", {"delete": True}), rule("Gone for good", {"permanentDelete": True}),
             rule("Read it", {"markAsRead": True})]},
     ["Bin it", "Gone for good"]),
    ("lists-one-member", {LIST: [group("One", "UserMailbox"), group("Two", *["UserMailbox"] * 2), group("None yet")]},
     ["One"]),
    ("lists-inside-lists",
     {LIST: [group("Outer", "UserMailbox", "MailUniversalDistributionGroup", "GroupMailbox"),
             group("People", "UserMailbox", "MailContact")]},
     ["Outer", "Outer"]),
    ("mail-phones-new",
     {PHONE: [{"_id": "new", "FriendlyName": "New", "FirstSyncTime": ago(2)},
              {"_id": "old", "FriendlyName": "Old", "FirstSyncTime": ago(60)}]},
     ["New"]),
    ("mail-phones-no-mailbox",
     {PHONE: [{"_id": "left", "FriendlyName": "Left", "mailboxGone": True}, {"_id": "here", "FriendlyName": "Here"}]},
     ["Left"]),
    ("threats-sent-from-here",
     {THREATS: [{"_id": ago(2)[:10], "counts": [["in", "phish", "Bulk", 4], ["out", "phish", "Bulk", 1],
                                                ["within", "malware", "Bulk", 2]]}]},
     ["Between people here", "Going out"]),
    ("mail-policies-preset",
     {POLICY: [{"_id": "anti_malware:S", "Name": "Standard Preset", "IsDefault": False,
                "RecommendedPolicyType": "Standard"}, {"_id": "anti_malware:D"}]},
     ["Standard Preset"]),
    ("flow-rules-exceptions", {FLOW: [flow("Some", ExceptIfFrom=["ann@x.com"]), flow("Everybody")]}, ["Some"]),
    ("flow-rules-approval",
     {FLOW: [flow("Ask", ModerateMessageByUser=["ann@x.com"]), flow("Tag", PrependSubject="Hi")]},
     ["Ask"]),
    ("flow-rules-encrypt",
     {FLOW: [flow("Lock", ApplyOME=True), flow("Refuse", RejectMessageReasonText="No")]}, ["Lock"]),
    ("connectors-not-encrypted",
     {CONNECTOR: [{"_id": "in:open", "Name": "Open", "RequireTls": False}, {"_id": "in:tls", "Name": "Encrypted"}]},
     ["Open"]),
]  # fmt: skip
NAMED = {"inbox-rules-delete": 1, "mail-phones-new": 1, "mail-phones-no-mailbox": 1}  # which column has the name


@pytest.mark.parametrize(("key", "data", "expected"), CASES, ids=[c[0] for c in CASES])
def test_an_entry_finds_its_rows_and_no_others(db, two_tenants, key, data, expected):
    seed_tenant(db, two_tenants[0])
    tenant = store.get_tenant(db, two_tenants[0])
    snap = TenantSnapshot(db, tenant)
    for (collector, kind), rows in data.items():
        like = snap.objects(collector, kind)[0]
        snap._objects[(collector, kind)] = [like | row for row in rows]
    entry = ENTRIES[key]
    made = data_reports.build(db, tenant, entry.report, NOW, snap=snap, opens=data_reports.everything)
    found = judge(made, entry)
    assert not found.problem
    assert sorted(str(found.section.rows[r][NAMED.get(key, 0)]) for r in found.rows) == expected
    assert len(found.section.rows) > len(expected)  # there was something to leave out
