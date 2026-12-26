"""The library's email entries on settings read since 2.28 (``mailbox_details_tables.py``, ``mail_policies_tables.py``):
each finds what it should in made-up data and leaves out what it shouldn't, and says so when it can't tell."""

from __future__ import annotations

from datetime import timedelta

import pytest

from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests.seed import seed_tenant
from tests.test_specific_mail import BOX, LIST, NOW, SIZE, USER, ago
from tests.test_specific_mail_joined import GROUPS, own, user
from tests.test_specific_mail_rules import DOMAIN, POLICY, RULE, STATUS, flow, policy, read

GB = 1024**3
SETTINGS, CAS = ("mailboxes", "mail_settings"), ("mailboxes", "cas_mailbox")
ARCHIVE, LEFT = ("mailbox_usage", "archive_size"), ("mailboxes", "mailbox_permission_deleted")
DELETED, INACTIVE = ("mailboxes", "deleted_mailbox"), ("mailboxes", "inactive_mailbox")
GONE_READ, REMOTE = ("mailboxes", "gone_mailbox_status"), ("mailboxes", "remote_domain")
OUTBOUND, REGION = ("mailboxes", "outbound_spam_policy"), ("auto_replies", "mailbox_region")
USED, USED_READ = ("m365_usage", "shared_mailbox_usage"), ("m365_usage", "usage_status")
DYNAMIC, CONTACT = ("distribution_lists", "dynamic_list"), ("distribution_lists", "mail_contact")
ROOMS, BOOK_READ = ("distribution_lists", "room_list"), ("distribution_lists", "address_book_status")
APP, APP_CAN = ("app_consents", "service_principal"), ("app_consents", "app_permission")
HELD, HELD_READ = ("quarantine", "quarantine_message"), ("quarantine", "quarantine_status")
DAYS, HITS = ("mail_flow", "mail_flow_day"), ("mail_flow", "mail_rule_hit_day")
HISTORY_READ, READ = ("mail_flow", "mail_history_status"), ("mail_policies", "mail_policies_status")
KINDS = (
    "app_mailbox_scope", "outbound_spam_rule", "webmail_policy", "phone_mail_policy", "old_sign_in_policy",
    "phone_mail_default", "phone_mail_rule", "dkim_key", "stopped_sender", "stopped_connector", "connection_filter",
    "spoof_entry", "quarantine_policy", "report_button", "external_label", "trusted_sealer", "journal_rule",
    "tidy_policy", "tidy_tag", "sharing_policy", "organisation_link",
)  # fmt: skip


def p(kind):
    return ("mail_policies", kind)


def parts(cut=None, **changed):
    return {"_id": "status", "available": True, "parts": dict.fromkeys(KINDS, "read") | changed, "cut": cut or {}}


def box(name, **more):
    return own(name) | {"Name": name, "RetainDeletedItemsFor": "30.00:00:00"} | more


def shared(name, **more):
    return box(name, RecipientTypeDetails="SharedMailbox", WhenMailboxCreated=ago(900)) | more


def rows(*found, **every):
    return [{"_id": f"r{i}"} | every | r for i, r in enumerate(found)]


def dlist(name, **more):
    return {"_id": name, "Name": name, "DisplayName": name, "PrimarySmtpAddress": f"{name.lower()}@x.com",
            "OtherAddresses": [], "RequireSenderAuthenticationEnabled": True, "members": []} | more  # fmt: skip


BASE = {
    BOX: [box("ann"), box("bob")], USER: [user("ann"), user("bob", accountEnabled=False)], GROUPS: [], LIST: [],
    DOMAIN: [{"DomainName": "x.com", "DomainType": "Authoritative", "Default": True}],
    SETTINGS: [{"_id": "s", "AuditDisabled": False, "RejectDirectSend": True,
        "MaxSendSize": "35 MB (36,700,160 bytes)"}],
    CAS: [], ARCHIVE: [], LEFT: [], DELETED: [], INACTIVE: [], SIZE: [], REMOTE: [], OUTBOUND: [], REGION: [],
    GONE_READ: [{"read": {"deleted_mailbox": True, "inactive_mailbox": True}, "cut": {}}],
    USED: [], USED_READ: [{"read": {"mailboxes": True}}], DYNAMIC: [], CONTACT: [], ROOMS: [],
    BOOK_READ: [{"read": {"dynamic_list": True, "mail_contact": True, "room_list": True}, "cut": {}}],
    APP: [], APP_CAN: [], HELD: [], HELD_READ: [{"available": True, "states": {}}],
    DAYS: [], HITS: [], HISTORY_READ: [{"read": {"mail_flow_day": True, "mail_rule_hit_day": True}, "cut": 0}],
    READ: [parts()], STATUS: [read()], POLICY: [], RULE: [],
} | {p(k): [] for k in KINDS}  # fmt: skip


def report_of(db, tenant_id, key, data, without=()):
    seed_tenant(db, tenant_id)
    tenant = store.get_tenant(db, tenant_id)
    for collector in without:
        db.execute("UPDATE runs SET status = 'failed' WHERE tenant_id = ? AND collector = ?", (tenant_id, collector))
    db.commit()
    snap = TenantSnapshot(db, tenant)
    for (collector, kind), found in (BASE | data).items():
        if collector not in without:
            snap._objects[(collector, kind)] = rows(*found)
    return data_reports.build(db, tenant, ENTRIES[key].report, NOW, snap=snap, opens=data_reports.everything)


def cells(db, tenant_id, key, data, *columns, without=()):
    section = judge(report_of(db, tenant_id, key, data, without), ENTRIES[key]).section
    return [[str(row[section.columns.index(c)]) for c in columns] for row in section.rows]


def quarantine_policy(name, *can, told=True):
    every = ("PermissionToRelease", "PermissionToRequestRelease", "PermissionToPreview", "PermissionToDelete")
    said = " ".join(f"{k}: {k in can}" for k in every)
    return {"Name": name, "EndUserQuarantinePermissions": f"[{said}]", "ESNEnabled": told}


FULL = quarantine_policy("Full", "PermissionToRelease", "PermissionToPreview")
ASKS = quarantine_policy("Asks", "PermissionToRequestRelease")
SILENT = quarantine_policy("Silent", told=False)
SPAM = policy("anti_spam", "Ours", None, HighConfidencePhishQuarantineTag="Silent", PhishQuarantineTag="Full",
              PhishSpamAction="Quarantine", SpamQuarantineTag="Full", SpamAction="MoveToJmf",
              HighConfidencePhishAction="Quarantine")  # fmt: skip
OLD_KEY = {"Domain": "old.com", "Enabled": True, "Status": "Valid", "Selector1KeySize": 1024, "Selector2KeySize": 2048,
           "SelectorAfterRotateOnDate": "selector1", "RotateOnDate": ago(800), "KeyCreationTime": ago(900)}  # fmt: skip
NEW_KEY = OLD_KEY | {"Domain": "new.com", "Selector1KeySize": 2048, "RotateOnDate": ago(20)}

# An entry, data with rows it should find and rows it shouldn't, and the first cell of each it should.
CASES = [
    ("mail-addresses-extra",
     {BOX: [box("ann", OtherAddresses=["a.smith@old.com"])], LIST: [dlist("Team", OtherAddresses=["crew@x.com"])]},
     ["a.smith@old.com", "crew@x.com"]),
    ("mail-domains-no-addresses",
     {DOMAIN: [{"DomainName": d, "Default": d == "x.com"} for d in ("x.com", "old.com", "spare.com")],
      BOX: [box("ann", OtherAddresses=["ann@old.com"])]}, ["spare.com"]),
    ("mailbox-writers-limited",
     {BOX: [box("ann", AcceptMessagesOnlyFromSendersOrMembers=["bob"]),
            box("bob", RejectMessagesFromSendersOrMembers=["ann"]), box("cat")]}, ["ann@x.com", "bob@x.com"]),
    ("mailbox-writers-approval",
     {BOX: [box("ann", ModerationEnabled=True, ModeratedBy=["bob"]), box("bob")]}, ["ann@x.com"]),
    ("mailbox-approvers-left",
     {BOX: [box("ann", ModerationEnabled=True, ModeratedBy=["bob"]), box("bob"),
            box("cat", ModerationEnabled=True, ModeratedBy=["ann"]),
            box("dan", ModerationEnabled=False, ModeratedBy=["bob"])]}, ["ann@x.com"]),
    ("mailbox-notes", {BOX: [box("ann", MailTip="Closed on Fridays"), box("bob")]}, ["ann@x.com"]),
    ("mailboxes-locked",
     {SIZE: [{"mailboxId": "ann", "locked": True}, {"mailboxId": "bob", "locked": False}]}, ["ann@x.com"]),
    ("shared-mailboxes-no-sent-copy",
     {BOX: [box("ann"), shared("info"), shared("help", MessageCopyForSentAsEnabled=True)]}, ["info@x.com"]),
    ("mailbox-keeping-short",
     {BOX: [box("ann", RetainDeletedItemsFor="14.00:00:00"), box("bob"), box("cat", RetainDeletedItemsFor=None)]},
     ["ann@x.com"]),
    ("mailbox-keeping-purge", {BOX: [box("ann", SingleItemRecoveryEnabled=False), box("bob")]}, ["ann@x.com"]),
    ("mailbox-tidying-paused",
     {BOX: [box("ann", RetentionHoldEnabled=True), box("bob", ElcProcessingDisabled=True), box("cat"),
            box("dan", RetentionHoldEnabled=True, EndDateForRetentionHold=ago(3)),
            box("eve", RetentionHoldEnabled=True, StartDateForRetentionHold=ago(-3))]}, ["ann@x.com", "bob@x.com"]),
    ("mailbox-recorded-own", {BOX: [box("ann", AuditChosen={"Owner": ["HardDelete"]}), box("bob")]}, ["ann@x.com"]),
    ("mailbox-legal-holds-orphaned",
     {BOX: [box("ann", LitigationHoldEnabled=True, LitigationHoldOwner="bob@x.com"),
            box("bob", LitigationHoldEnabled=True, LitigationHoldOwner="ann@x.com"),
            box("cat", LitigationHoldEnabled=True, LitigationHoldOwner="somebody else")]}, ["ann@x.com"]),
    ("mailbox-legal-holds-let-go",
     {BOX: [box("ann", LitigationHoldEnabled=True, LitigationHoldDuration="365.00:00:00"),
            box("bob", LitigationHoldEnabled=True, LitigationHoldDuration="Unlimited")]}, ["ann@x.com"]),
    ("mail-archives-full",
     {BOX: [box(n, ArchiveStatus="Active", ArchiveQuota="100 GB (107,374,182,400 bytes)") for n in ("ann", "bob")]
      + [box("cat", ArchiveStatus="Active", ArchiveQuota="100 GB (107,374,182,400 bytes)",
             AutoExpandingArchiveEnabled=True)],
      ARCHIVE: [{"_id": n, "totalBytes": s * GB, "itemCount": 9} for n, s in (("ann", 95), ("bob", 20), ("cat", 99))]},
     ["ann@x.com"]),
    ("mail-archives-empty",
     {BOX: [box(n, ArchiveStatus="Active") for n in ("ann", "bob", "cat")] + [box("dan")],
      ARCHIVE: [{"_id": "ann", "totalBytes": 0, "itemCount": 0}, {"_id": "bob", "totalBytes": GB, "itemCount": 9}]},
     ["ann@x.com"]),
    ("mail-archives-nothing-moves",
     {BOX: [box("ann", ArchiveStatus="Active"), box("bob", ArchiveStatus="Active", RetentionPolicy="Default")]},
     ["ann@x.com"]),
    ("mailboxes-deleted-last-week",
     {DELETED: [{"DisplayName": n, "WhenSoftDeleted": ago(d)} for n, d in (("Late", 25), ("Early", 3), ("Past", 40))]},
     ["Late"]),
    ("shared-mailboxes-unused",
     {BOX: [box("ann"), shared("old"), shared("busy"), shared("never"), shared("absent"),
            shared("new", WhenMailboxCreated=ago(5))],
      USED: [{"_id": "old", "lastActivity": ago(200)}, {"_id": "busy", "lastActivity": ago(2)},
             {"_id": "never", "lastActivity": None}, {"_id": "new", "lastActivity": None}]},
     ["never@x.com", "old@x.com"]),
    ("mailbox-region-odd",
     {BOX: [box(n) for n in ("ann", "bob", "cat", "dan")],
      REGION: [{"mailboxId": n, "mailbox": n, "timeZone": z, "language": w} for n, z, w in (
          ("ann", "GMT", "English"), ("bob", "GMT", "English"), ("cat", "Pacific", "English"), ("dan", "GMT", None))]},
     ["cat@x.com", "dan@x.com"]),
    ("list-writers-limited",
     {LIST: [dlist("Board", AcceptMessagesOnlyFromSendersOrMembers=["ann"]), dlist("All")]}, ["Board"]),
    ("list-approvers-left",
     {LIST: [dlist("Stuck", ModerationEnabled=True, ModeratedBy=["bob"]),
             dlist("Owned", ModerationEnabled=True, ManagedBy=["bob"]),
             dlist("Fine", ModerationEnabled=True, ModeratedBy=["ann"], ManagedBy=["bob"]),
             dlist("Open", ManagedBy=["bob"])]}, ["Owned", "Stuck"]),
    ("mail-contacts-personal",
     {CONTACT: [{"DisplayName": "Pat", "ExternalEmailAddress": "pat@gmail.com"},
                {"DisplayName": "Supplier", "ExternalEmailAddress": "sales@supplier.com"}]}, ["Pat"]),
    ("mail-contacts-guests",
     {CONTACT: [{"DisplayName": "Pat", "ExternalEmailAddress": "pat@y.com"},
                {"DisplayName": "Supplier", "ExternalEmailAddress": "sales@supplier.com"}],
      USER: [user("pat", mail="Pat@y.com", userType="Guest"), user("s", mail="sales@supplier.com")]}, ["Pat"]),
    ("rooms-no-list",
     {BOX: [box("oak", RecipientTypeDetails="RoomMailbox"), box("elm", RecipientTypeDetails="RoomMailbox")],
      ROOMS: [{"name": "Leeds", "rooms": [{"name": "Oak", "address": "OAK@x.com"}]}]}, ["elm@x.com"]),
    ("mail-app-limits-none",
     {APP: [{"_id": n, "appId": f"id-{n}", "displayName": n} for n in ("Free", "Held", "Kept", "Other")],
      APP_CAN: [{"clientId": n, "permission": "Mail.Read"} for n in ("Free", "Held", "Kept")]
      + [{"clientId": "Other", "permission": "User.Read.All"}],
      p("app_mailbox_scope"): [{"AppId": "id-Held", "AccessRight": "RestrictAccess", "ScopeName": "Scanners"},
                               {"AppId": "id-Kept", "AccessRight": "DenyAccess", "ScopeName": "Board"}]}, ["Free"]),
    ("forwarding-allowed-people",
     {OUTBOUND: [{"Name": "Default", "IsDefault": True, "AutoForwardingMode": "Off"},
                 {"Name": "Lets", "AutoForwardingMode": "On"}, {"Name": "Paused", "AutoForwardingMode": "On"},
                 {"Name": "Tight", "AutoForwardingMode": "Off"}],
      p("outbound_spam_rule"): [
          {"HostedOutboundSpamFilterPolicy": "Lets", "State": "Enabled", "From": ["ann@x.com"],
           "ExceptIfFrom": ["bob@x.com"]},
          {"HostedOutboundSpamFilterPolicy": "Paused", "State": "Disabled", "From": ["cat@x.com"]},
          {"HostedOutboundSpamFilterPolicy": "Tight", "State": "Enabled", "FromMemberOf": ["Sales"]}]},
     ["ann@x.com"]),
    ("mail-phone-policies-no-pin",
     {p("phone_mail_policy"): [{"Name": "Default", "PasswordEnabled": False}, {"Name": "Strict",
         "PasswordEnabled": True}]},
     ["Default"]),
    ("mail-servers-allowed-many",
     {p("connection_filter"): [{"IPAllowList": ["198.51.100.0/24", "203.0.113.9"], "IPBlockList": ["192.0.2.0/24"]}]},
     ["198.51.100.0/24"]),
    ("mail-faked-senders-own",
     {p("spoof_entry"): [
         {"SpoofedUser": "x.com", "SendingInfrastructure": "a", "SpoofType": "Internal", "Action": "Allow"},
         {"SpoofedUser": "sub.x.com", "SendingInfrastructure": "b", "SpoofType": "Internal", "Action": "Block"},
         {"SpoofedUser": "y.com", "SendingInfrastructure": "c", "SpoofType": "External", "Action": "Allow"}]},
     ["x.com"]),
    ("held-mail-release-phishing", {POLICY: [SPAM], p("quarantine_policy"): [FULL, ASKS, SILENT]}, ["Phishing"]),
    ("held-mail-not-told", {POLICY: [SPAM], p("quarantine_policy"): [FULL, ASKS, SILENT]},
     ["High confidence phishing"]),
    ("mail-signing-keys-weak", {p("dkim_key"): [OLD_KEY, NEW_KEY]}, ["old.com"]),
    ("mail-signing-keys-old", {p("dkim_key"): [OLD_KEY, NEW_KEY]}, ["old.com"]),
    ("mail-journal-outside",
     {p("journal_rule"): [{"Name": "Out", "Enabled": True, "JournalEmailAddress": "in@archive.example"},
                          {"Name": "In", "Enabled": True, "JournalEmailAddress": "journal@x.com"}]}, ["Out"]),
    ("mail-tidy-deletes",
     {p("tidy_policy"): [{"Name": "Ours", "RetentionPolicyTagLinks": ["Bin", "Move", "Off"]}],
      p("tidy_tag"): [
          {"Name": "Bin", "Type": "DeletedItems", "AgeLimitForRetention": "30.00:00:00",
           "RetentionAction": "DeleteAndAllowRecovery", "RetentionEnabled": True},
          {"Name": "Move", "Type": "All", "AgeLimitForRetention": "730.00:00:00", "RetentionAction": "MoveToArchive",
           "RetentionEnabled": True},
          {"Name": "Off", "Type": "Inbox", "AgeLimitForRetention": "30.00:00:00",
           "RetentionAction": "PermanentlyDelete", "RetentionEnabled": False}]}, ["Ours"]),
    ("calendar-sharing-anybody",
     {p("sharing_policy"): [
         {"Name": "Open", "Enabled": True, "Domains": ["Anonymous:CalendarSharingFreeBusyReviewer",
             "*:CalendarSharingFreeBusySimple"]},
         {"Name": "Off", "Enabled": False, "Domains": ["Anonymous:CalendarSharingFreeBusySimple"]}]}, ["Open"]),
    ("mail-security-settings-weak",
     {SETTINGS: [{"_id": "s", "RejectDirectSend": False, "AllowLegacyTLSClients": False,
         "OAuth2ClientProfileEnabled": None}]},
     ["Refuse mail that claims to be from here but isn't signed in"]),
    ("flow-rules-never-used",
     {RULE: [flow("Idle"), flow("Busy"), flow("Off", State="Disabled")],
      HITS: [{"rule": "Busy", "day": ago(60)[:10], "messages": 4}]}, ["Idle"]),
]  # fmt: skip

# An unfiltered entry's table, and a row it should have in full (or as far as it's given).
WHOLE = [
    ("mail-addresses", {BOX: [box("ann")], USER: []}, ["ann@x.com", "x.com", "Main address", "ann@x.com"]),
    ("mail-domains-in-use", {BOX: [box("ann", OtherAddresses=["a@x.com"])]}, ["x.com", "Yes", "1", "1", "2", "Yes"]),
    ("mailbox-writers", {BOX: [box("ann", RequireSenderAuthenticationEnabled=True)]},
     ["ann@x.com", "User", "Active", "Refused", "No", "", "", "No"]),
    ("mailbox-custom-fields",
     {BOX: [box("ann", CustomFieldsUsed=[1, 12]), box("bob", CustomFieldsUsed=[1])],
      DYNAMIC: [{"DisplayName": "Leeds", "RecipientFilter": "(CustomAttribute1 -eq 'Leeds')"}]},
     ["Custom field 1", "2", "Leeds"]),
    ("mailbox-keeping", {BOX: [box("ann", RetentionPolicy="Default")]},
     ["ann@x.com", "User", "Active", "30", "Yes", "Default", "Running"]),
    ("mailbox-recorded", {BOX: [box("ann")]}, ["ann@x.com", "User", "Active", "The usual actions"]),
    ("mailbox-legal-holds",
     {BOX: [box("ann", LitigationHoldEnabled=True, LitigationHoldOwner="ann@x.com",
                LitigationHoldDate="2024-03-04T00:00:00Z")]},
     ["ann@x.com", "User", "Active", "2024-03-04", "ann@x.com", "Yes", "Ever", "Kept"]),
    ("mailboxes-held-back", {BOX: [box("ann", DelayHoldApplied=True), box("bob")]},
     ["ann@x.com", "User", "Active", "A hold was taken off in the last 30 days"]),
    ("mail-archives",
     {BOX: [box("ann", ArchiveStatus="Active", ArchiveQuota="50 GB (53,687,091,200 bytes)")],
      ARCHIVE: [{"_id": "ann", "totalBytes": 25 * GB, "itemCount": 9}]},
     ["ann@x.com", "User", "Active", "25.0 GB", "9", "50.0 GB", "50%", "No", "None"]),
    ("mailboxes-deleted", {DELETED: [{"DisplayName": "Cat", "PrimarySmtpAddress": "cat@x.com",
        "WhenSoftDeleted": ago(10),
                                      "RecipientTypeDetails": "UserMailbox"}]}, ["Cat", "cat@x.com", "User"]),
    ("mailboxes-inactive",
     {INACTIVE: [{"DisplayName": "Cat", "InPlaceHolds": ["UniH123"], "LitigationHoldEnabled": True}]},
     ["Cat", "", "", "Not known", "Legal hold, Retention policy or eDiscovery hold"]),
    ("mailbox-access-deleted", {LEFT: [{"mailbox": "ann@x.com", "mailboxId": "ann", "account": "S-1-5-21-9",
                                        "rights": ["FullAccess"]}]}, ["ann@x.com", "User", "Open it", "S-1-5-21-9"]),
    ("shared-mailboxes-last-used", {BOX: [shared("info")], USED: [{"_id": "info", "lastActivity": ago(2)}]},
     ["info@x.com", "Shared", "Yes", ago(2)[:10]]),
    ("mailbox-region", {REGION: [{"mailboxId": "ann", "mailbox": "ann", "timeZone": "GMT", "language": "English"}]},
     ["ann@x.com", "User", "Active", "GMT", "English", "Yes"]),
    ("list-writers", {LIST: [dlist("Team", BypassModerationFromSendersOrMembers=["ann"], ModerationEnabled=True,
                                   ModeratedBy=["ann"])]},
     ["Team", "team@x.com", "Refused", "No", "", "", "Yes", "ann@x.com", "", "ann@x.com"]),
    ("lists-dynamic",
     {DYNAMIC: [{"DisplayName": "Leeds", "PrimarySmtpAddress": "leeds@x.com", "IncludedRecipients": "MailboxUsers",
                 "ConditionalDepartment": ["Sales", "Service"], "ManagedBy": "ann"}]},
     ["Leeds", "leeds@x.com", "People with a mailbox whose department is Sales or Service", "Not known", "ann@x.com"]),
    ("mail-contacts",
     {CONTACT: [{"DisplayName": "Pat", "ExternalEmailAddress": "pat@y.com", "WhenCreatedUTC": "2024-01-02T00:00:00Z"}],
      LIST: [dlist("Team", members=[{"address": "Pat@y.com"}])]},
     ["Pat", "pat@y.com", "y.com", "No", "No", "Team", "2024-01-02"]),
    ("room-lists", {BOX: [box("oak", RecipientTypeDetails="RoomMailbox")],
                    ROOMS: [{"name": "Leeds", "rooms": [{"address": "oak@x.com"}]}]}, ["oak@x.com", "oak@x.com",
                        "Leeds"]),
    ("mail-app-limits",
     {APP: [{"_id": "a", "appId": "ID", "displayName": "Scan"}], APP_CAN: [{"clientId": "a",
         "permission": "Mail.Send"}],
      p("app_mailbox_scope"): [{"AppId": "id", "AccessRight": "RestrictAccess", "ScopeName": "Scanners"}]},
     ["Scan", "Send as anybody", "Only some mailboxes", "Scanners", "id"]),
    ("mail-outgoing-limits",
     {OUTBOUND: [{"Name": "Default", "IsDefault": True, "AutoForwardingMode": "Automatic", "RecipientLimitPerDay": 500,
                  "RecipientLimitExternalPerHour": 0, "ActionWhenThresholdReached": "BlockUser"}]},
     ["Default", "Yes", "Blocked", "Microsoft's usual limit", "Not known", "500",
      "Stopped until an admin lets them send", "Nobody by this policy"]),
    ("mail-outgoing-people",
     {OUTBOUND: [{"Name": "Ours", "AutoForwardingMode": "On"}],
      p("outbound_spam_rule"): [{"HostedOutboundSpamFilterPolicy": "Ours", "State": "Enabled",
          "FromMemberOf": ["Sales"]}]},
     ["Sales", "Group", "Ours", "Allowed", "Yes"]),
    ("mail-stopped-senders",
     {p("stopped_sender"): [{"SenderAddress": "ann@x.com", "CreatedDatetime": "2026-12-01T09:00:00Z",
                             "Reason": "OutboundSpamLast24Hours=364;OutboundMailLast24Hours=369"}]},
     ["ann@x.com", "Mailbox", "2026-12-01", "364", "369"]),
    ("mail-webmail-policies",
     {p("webmail_policy"): [{"Name": "Default", "IsDefault": True, "DirectFileAccessOnPrivateComputersEnabled": True,
                             "ConditionalAccessPolicy": "ReadOnly", "AllowOfflineOn": "NoComputers"}],
      CAS: [{"OwaMailboxPolicy": "Default"}, {}]}, ["Default", "2", "Yes", "View only", "Not known", "Not known",
          "No"]),
    ("mail-phone-policies",
     {p("phone_mail_policy"): [{"Name": "Strict", "PasswordEnabled": True, "MinPasswordLength": 6,
                                "MaxInactivityTimeLock": "00:15:00", "MaxPasswordFailedAttempts": "8"}]},
     ["Strict", "Not known", "Needed", "6", "Not known", "8", "15 minutes"]),
    ("mail-new-phones", {p("phone_mail_default"): [{"DefaultAccessLevel": "Quarantine",
        "AdminMailRecipients": ["it@x.com"]}]},
     ["Any phone without a rule below", "Holds it for an admin", "it@x.com"]),
    ("mail-old-sign-in-policies", {p("old_sign_in_policy"): [{"Name": "Old", "AllowBasicAuthImap": True,
        "AllowBasicAuthPop": False}],
                                   SETTINGS: [{"DefaultAuthenticationPolicy": "Old"}]}, ["Old", "Yes", "IMAP"]),
    ("mail-servers-listed", {p("connection_filter"): [{"IPAllowList": ["203.0.113.9"]}]}, ["203.0.113.9", "Allowed",
        "1"]),
    ("mail-faked-senders",
     {p("spoof_entry"): [{"SpoofedUser": "y.com", "SendingInfrastructure": "203.0.113.0/24", "SpoofType": "External",
                          "Action": "Block"}]}, ["y.com", "203.0.113.0/24", "Somebody else's", "Blocked"]),
    ("safe-links-skipped", {POLICY: [policy("safe_links", "Ours", None, DoNotRewriteUrls=["https://y.com/*"])]},
     ["https://y.com/*"]),
    ("mail-external-mark", {p("external_label"): [{"Enabled": True, "AllowList": ["y.com"]}]},
     ["Mail from outside is marked External", "Yes"]),
    ("mail-trusted-sealers", {p("trusted_sealer"): [{"ArcTrustedSealers": ["filter.example, sign.example"]}]},
     ["filter.example"]),
    ("held-mail-rights", {POLICY: [policy("anti_malware", "Ours", None, QuarantineTag="Asks")],
        p("quarantine_policy"): [ASKS]},
     ["Malware", "Ours", "Yes", "No", "Yes", "Yes", "Ask for it", "Asks"]),
    ("mail-report-button", {p("report_button"): [{"EnableReportToMicrosoft": True}]}, ["Which button", "Microsoft's"]),
    ("held-mail-refused",
     {HELD: [{"state": "denied", "recipients": ["ann@x.com"], "sender": "a@y.com", "received": "2026-12-20T09:00:00Z"},
             {"state": "waiting", "recipients": ["bob@x.com"], "received": "2026-12-21T09:00:00Z"}]},
     ["ann@x.com", "a@y.com", "Other", "2026-12-20"]),
    ("mail-signing-keys", {p("dkim_key"): [OLD_KEY | {"RotateOnDate": ago(-3),
        "SelectorBeforeRotateOnDate": "selector2"}]},
     ["old.com", "Yes", "Working", "selector2", "2048", "Not known", ago(-3)[:10]]),
    ("mail-journal-rules", {p("journal_rule"): [{"Name": "All", "Enabled": True, "Scope": "Global",
                                                 "JournalEmailAddress": "j@x.com"}]},
     ["All", "Yes", "Everybody", "All", "j@x.com", "No"]),
    ("mail-tidy-policies",
     {BOX: [box("ann", RetentionPolicy="Ours")], p("tidy_policy"): [{"Name": "Ours",
         "RetentionPolicyTagLinks": ["Gone"]}]},
     ["Ours", "1", "Not known", "", "Not known", "", "Gone"]),
    ("calendar-sharing-policies",
     {p("sharing_policy"): [{"Name": "Default", "Default": True, "Enabled": True,
                             "Domains": ["*:CalendarSharingFreeBusyDetail, ContactsSharing"]}]},
     ["Default", "Yes", "2", "Any other organisation", "When they're busy, with subjects and places, Contacts"]),
    ("calendar-linked-organisations",
     {p("organisation_link"): [{"Name": "Merger", "DomainNames": ["y.com"], "Enabled": True,
         "FreeBusyAccessEnabled": True,
                                "FreeBusyAccessLevel": "LimitedDetails", "MailTipsAccessEnabled": False}]},
     ["Merger", "y.com", "Yes", "When they're busy, with subjects and places", "Everybody", "No"]),
    ("mail-security-settings", {}, ["Refuse mail that claims to be from here but isn't signed in", "Yes", "Yes", "No"]),
    ("mail-features", {}, ["Largest message anybody can send", "35 MB"]),
    ("mail-remote-domains",
     {REMOTE: [{"DomainName": "*", "AllowedOOFType": "External", "AutoReplyEnabled": True, "AutoForwardEnabled": False,
                "DeliveryReportEnabled": True, "NDREnabled": True, "TNEFEnabled": None}]},
     ["Every other domain", "The outside one", "Yes", "No", "Yes", "Yes", "Each person decides"]),
    ("mail-ninety-days",
     {DAYS: [{"day": "2026-12-20", "counts": [["Inbound", "GoodMail", 75], ["Inbound", "EmailPhish", 25]]}]},
     ["2026-12-20", "100", "0", "0", "25", "25%"]),
    ("mail-ended-up", {DAYS: [{"day": "2026-12-20", "counts": [["Outbound", "GoodMail", 5]]}]},
     ["Delivered", "Going out", "5"]),
    ("flow-rules-used",
     {RULE: [flow("Busy")], HITS: [{"rule": "Busy", "day": ago(d)[:10], "messages": 4} for d in (60, 2)]},
     ["Busy", "Yes", "Yes", "8", "4", ago(2)[:10]]),
]  # fmt: skip


@pytest.mark.parametrize(("key", "data", "expected"), CASES, ids=[c[0] for c in CASES])
def test_an_entry_finds_its_rows_and_no_others(db, two_tenants, key, data, expected):
    found = judge(report_of(db, two_tenants[0], key, data), ENTRIES[key])
    assert not found.problem
    assert sorted(str(found.section.rows[r][0]) for r in found.rows) == expected
    assert len(found.section.rows) > len(expected)  # there was something to leave out


@pytest.mark.parametrize(("key", "data", "first"), WHOLE, ids=[c[0] for c in WHOLE])
def test_a_table_has_the_row(db, two_tenants, key, data, first):
    found = judge(report_of(db, two_tenants[0], key, data), ENTRIES[key])
    assert not found.problem
    assert [str(c) for c in found.section.rows[found.rows[0]]][: len(first)] == first


OF_POLICIES = [
    ("mail-app-limits-none", "app_mailbox_scope"), ("mail-outgoing-people", "outbound_spam_rule"),
    ("mail-stopped-senders", "stopped_sender"), ("mail-stopped-senders", "stopped_connector"),
    ("mail-webmail-policies", "webmail_policy"), ("mail-phone-policies-no-pin", "phone_mail_policy"),
    ("mail-new-phones", "phone_mail_default"), ("mail-old-sign-in-policies", "old_sign_in_policy"),
    ("mail-servers-allowed-many", "connection_filter"), ("mail-faked-senders", "spoof_entry"),
    ("mail-external-mark", "external_label"), ("mail-trusted-sealers", "trusted_sealer"),
    ("held-mail-release-phishing", "quarantine_policy"), ("mail-report-button", "report_button"),
    ("mail-signing-keys-old", "dkim_key"), ("mail-journal-rules", "journal_rule"),
    ("mail-tidy-deletes", "tidy_policy"), ("mail-tidy-deletes", "tidy_tag"),
    ("calendar-sharing-anybody", "sharing_policy"), ("calendar-linked-organisations", "organisation_link"),
]  # fmt: skip


@pytest.mark.parametrize("state", ["failed", "refused"])
@pytest.mark.parametrize(("key", "kind"), OF_POLICIES)
def test_a_list_exchange_did_not_give_is_never_an_empty_one(db, two_tenants, key, kind, state):
    found = judge(report_of(db, two_tenants[0], key, {READ: [parts(**{kind: state})]}), ENTRIES[key])
    assert not found.rows and not found.known


OLD = {BOX: [own("ann")]}  # a mailbox stored before 2.28
NOT_READ = [
    *((key, OLD, ()) for key in (
        "mail-addresses-extra", "mailbox-notes", "mailbox-keeping-purge", "mailbox-recorded-own", "mailboxes-held-back",
        "mail-archives-empty")),
    ("mail-domains-no-addresses", {}, ("distribution_lists",)),
    ("mailbox-access-deleted", {GONE_READ: []}, ("mailboxes",)),
    ("mailboxes-deleted", {GONE_READ: [{"read": {"deleted_mailbox": False}, "cut": {}}]}, ()),
    ("mailboxes-inactive", {GONE_READ: [{"read": {}, "cut": {}}]}, ()),
    ("shared-mailboxes-unused", {USED_READ: [{"read": {}}]}, ()),
    ("shared-mailboxes-unused", {USED_READ: [{"read": {"mailboxes": True}, "concealed": True}]}, ()),
    ("mailbox-region-odd", {}, ("auto_replies",)),
    ("list-writers-limited", {LIST: [{"_id": "a", "DisplayName": "A"}]}, ()),
    ("lists-dynamic", {BOOK_READ: [{"read": {}, "cut": {}}]}, ()),
    ("rooms-no-list", {BOOK_READ: [{"read": {}, "cut": {}}]}, ()),
    ("mail-security-settings-weak", {SETTINGS: [{"_id": "s", "AuditDisabled": False}]}, ()),
    ("mail-ninety-days", {HISTORY_READ: [{"read": {}, "cut": 0}]}, ()),
    ("flow-rules-never-used", {HISTORY_READ: [{"read": {}, "cut": 0}], RULE: [flow("A")]}, ()),
    ("held-mail-refused", {HELD_READ: [{"available": False}]}, ()),
    ("mail-journal-rules", {READ: []}, ("mail_policies",)),
    ("safe-links-skipped", {STATUS: [read(safe_links="failed")]}, ()),
]  # fmt: skip


@pytest.mark.parametrize(("key", "data", "without"), NOT_READ, ids=[c[0] for c in NOT_READ])
def test_none_is_never_said_when_it_was_not_read(db, two_tenants, key, data, without):
    found = judge(report_of(db, two_tenants[0], key, data, without), ENTRIES[key])
    assert not found.rows and not found.known


def test_two_mailboxes_with_one_name_are_not_mixed_up(db, two_tenants):
    """Exchange names an approver by the name of their mailbox. With two of that name, nobody can say who can't sign
    in."""
    data = {
        BOX: [box("ann", ModerationEnabled=True, ModeratedBy=["Sam"]), box("bob", Name="Sam"), box("cat", Name="Sam")]
    }
    assert cells(db, two_tenants[0], "mailbox-writers", data, "Approvers", "Approvers who can't sign in")[0] == [
        "Sam",
        "",
    ]


def test_what_a_mailbox_does_not_record(db, two_tenants):
    usual = ["ApplyRecord", "Create", "HardDelete", "MailItemsAccessed", "MoveToDeletedItems", "Send", "SoftDelete",
             "Update", "UpdateCalendarDelegation", "UpdateFolderPermissions", "UpdateInboxRules"]  # fmt: skip
    chosen = {
        "Owner": [a for a in usual if a not in ("Send", "UpdateInboxRules")],
        "Admin": [*usual, "SendAs", "SendOnBehalf"],
    }
    data = {BOX: [box("ann", AuditChosen=chosen), box("oak", RecipientTypeDetails="RoomMailbox", AuditChosen=chosen)]}
    columns = ("What's recorded", "Not recorded for the owner", "Not recorded for admins")
    assert cells(db, two_tenants[0], "mailbox-recorded", data, *columns) == [
        ["Its own list", "Changing inbox rules, Sending", ""], ["Nothing", "", ""]
    ]  # fmt: skip
    off = data | {SETTINGS: [{"AuditDisabled": True}]}
    assert cells(db, two_tenants[0], "mailbox-recorded", off, "What's recorded") == [["Nothing"], ["Nothing"]]


@pytest.mark.parametrize(
    "given",
    [
        {"EndUserQuarantinePermissions": "[PermissionToRelease: True PermissionToDelete: False]"},
        {"EndUserQuarantinePermissions": {"PermissionToRelease": True, "PermissionToDelete": False}},
        {"EndUserQuarantinePermissionsValue": 4},
    ],
)
def test_what_people_can_do_is_understood_however_exchange_says_it(db, two_tenants, given):
    data = {POLICY: [policy("anti_spam", "Ours", None, SpamQuarantineTag="Q")],
            p("quarantine_policy"): [{"Name": "Q", "ESNEnabled": True} | given]}  # fmt: skip
    assert cells(db, two_tenants[0], "held-mail-rights", data, "Everything they can do") == [["Release it"]]


def test_a_domain_is_not_called_unused_while_some_addresses_are_not_known(db, two_tenants):
    data = {DOMAIN: [{"DomainName": "spare.com"}], BOX: [box("ann"), own("bob")]}
    assert cells(db, two_tenants[0], "mail-domains-in-use", data, "In use") == [["Not known"]]


def test_a_rule_is_not_called_unused_when_the_counts_were_cut_short(db, two_tenants):
    data = {
        RULE: [flow("Idle")],
        HISTORY_READ: [{"read": {"mail_flow_day": True, "mail_rule_hit_day": True}, "cut": 9}],
    }
    assert cells(db, two_tenants[0], "flow-rules-used", data, "Used") == [["Not known"]]


def test_legal_holds_are_for_staff_and_never_emailed():
    held = [e for e in ENTRIES.values() if e.report == "mailbox-legal-holds"]
    assert len(held) == 4 and all(e.staff_only and not e.sent for e in held)


def test_a_deleted_mailbox_counts_down_from_the_day_it_went(db, two_tenants):
    when = (NOW - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = cells(
        db, two_tenants[0], "mailboxes-deleted", {DELETED: [{"DisplayName": "A", "WhenSoftDeleted": when}]}, "Days left"
    )
    assert found in ([["20"]], [["19"]])  # the clock moves between the two


def test_nobody_can_release_what_microsoft_never_lets_them(db, two_tenants):
    """Malware and high confidence phishing: with a policy that lets people release mail, they can only ask."""
    data = {
        POLICY: [
            policy("anti_malware", "Ours", None, QuarantineTag="Full"),
            policy("anti_spam", "Ours", None, HighConfidencePhishQuarantineTag="Full", PhishQuarantineTag="Full"),
        ],
        p("quarantine_policy"): [FULL],
    }
    found = cells(db, two_tenants[0], "held-mail-rights", data, "Held as", "Release it themselves", "Ask for it")
    assert sorted(found) == [
        ["High confidence phishing", "No", "Yes"],
        ["Malware", "No", "Yes"],
        ["Phishing", "Yes", "No"],
    ]


def test_every_address_says_when_the_contacts_are_missing(db, two_tenants):
    """They're only kept for the latest collection, so an earlier day hasn't got them."""
    assert not report_of(db, two_tenants[0], "mail-addresses", {}).notes
    report = report_of(db, two_tenants[0], "mail-addresses", {}, without=("distribution_lists",))
    assert any("Outside contacts aren't here" in n for n in report.notes)
