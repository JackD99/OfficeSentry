"""The admin changes in the audit log's feed that ``auditlog/operations.py`` leaves out: sites, lists and labels,
mailboxes, distribution lists, and the settings of Exchange and its filters.

Microsoft sends them among the records that are read anyway. They're kept here unless it's switched off for the client,
and only those from then on, in a store of their own: the audit log's own report, alerts and totals are the same with or
without.

An Exchange record has the name and value of every parameter of the command, a password or the words of an automatic
reply among them. So what's kept of one is what it was done to and the names of the parameters. A value is kept where
its parameter is in ``VALUES`` and it's yes, no, a number, a size, a length of time or a single word.
"""

from __future__ import annotations

import re
import zlib
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from ..auditlog import operations
from ..devices import parse_ts
from .entries import (
    APP,
    FAILED,
    MICROSOFT,
    NOT_KNOWN,
    PERSON,
    TARGETS_MOST,
    WORKED,
    Change,
    Entry,
    changed,
    name,
)

STORE, ITEM = "adminrecords", "admin_records"  # in ``events.ADMIN_STORES`` and ``extra_data.ITEMS``
ID_MOST = 128
ADDRESS_MOST = 400  # letters kept of a file's or a site's address

# -- What's kept, by Microsoft's name for it ----------------------------------------------------------------

SITES, SITE_GROUPS, REQUESTS, INVITED = "Sites", "Site groups", "Access requests", "Blocked invitations"
SITE_RULES, ACCESS_RULES, SYNC, HUBS = "Site sharing options", "SharePoint access rules", "Blocked sync", "Hub sites"
LISTS, ITEMS, VERSIONS, MIGRATED = "Lists", "List items", "Old versions", "Migrations"
FILE_LABELS, SITE_LABELS, RECORDS = "Labels on files", "Labels on sites", "Records"
SHAREPOINT = (
    *(SITES, SITE_GROUPS, REQUESTS, INVITED, SITE_RULES, ACCESS_RULES, SYNC, HUBS, LISTS, ITEMS),
    *(VERSIONS, MIGRATED, FILE_LABELS, SITE_LABELS, RECORDS),
)
MAILBOXES, SETTINGS, HOLDS = "Mailboxes added and removed", "Mailbox settings", "Holds and archives"
WAYS_IN, REPLIES, DELEGATES = "Ways in", "Automatic replies", "Calendar delegates"
RULES, PHONES, ROOMS, AUDITING = "Inbox rules", "Phones", "Rooms", "Mailbox auditing"
MAIL_LISTS, CONTACTS = "Distribution lists", "Contacts"
ADMINS, FILTERS, ALLOWED, CONNECTORS = "Exchange admins", "Email protection", "Allowed and blocked", "Connectors"
DOMAINS, EVERYBODY, KEEPING = "Domains", "Settings for everybody", "Journaling and retention"


@dataclass(frozen=True)
class Op:
    part: str
    label: str  # what happened, in words


def _sharepoint() -> Iterable[tuple[str, Op]]:
    for part, some in {
        SITES: {
            "SiteCollectionCreated": "Site created",
            "SiteDeleted": "Site deleted",
            "SiteRestored": "Site brought back",
            "SitePermanentlyDeleted": "Site deleted for good",
            "SiteRenamed": "Site's address changed",
        },
        SITE_GROUPS: {
            "AddedToGroup": "Added to a site group",
            "RemovedFromGroup": "Removed from a site group",
            "GroupAdded": "Site group created",
            "GroupUpdated": "Site group changed",
            "GroupRemoved": "Site group deleted",
        },
        REQUESTS: {
            "AccessRequestCreated": "Access asked for",
            "AccessRequestAccepted": "Access request accepted",
            "AccessRequestDenied": "Access request refused",
            "AccessRequestUpdated": "Access request changed",
        },
        INVITED: {"SharingInvitationBlocked": "Invitation blocked"},
        SITE_RULES: {
            "WebMembersCanShareModified": "Whether members can share",
            "WebRequestAccessModified": "Who gets access requests",
            "SitePermissionsModified": "Site permissions changed",
        },
        ACCESS_RULES: {
            "DeviceAccessPolicyChanged": "What unmanaged devices may do",
            "NetworkAccessPolicyChanged": "Which networks may open it",
        },
        SYNC: {"UnmanagedSyncClientBlocked": "Computer kept from syncing"},
        HUBS: {
            "HubSiteRegistered": "Made a hub site",
            "HubSiteUnregistered": "No longer a hub site",
            "HubSiteJoined": "Joined a hub site",
            "HubSiteUnjoined": "Left a hub site",
            "HubSiteOrphanHubDeleted": "Hub without a site deleted",
        },
        LISTS: {"ListCreated": "List created", "ListDeleted": "List deleted", "ListRestored": "List brought back"},
        ITEMS: {
            "ListItemRecycled": "Item deleted",
            "ListItemDeleted": "Item deleted",
            "List Item Deleted": "Item deleted",
            "ListItemRestored": "Item brought back",
        },
        VERSIONS: {
            "FileVersionRecycled": "Version deleted",
            "FileVersionsAllRecycled": "Every old version deleted",
            "FileVersionsAllMinorsRecycled": "Every draft version deleted",
            "FileVersionBulkDeletionStarted": "Clear-out of old versions started",
            "FileVersionBulkExpirationByScheduleStarted": "Expiry of old versions started",
            "TenantApplyFileVersionPolicyStarted": "Version limit applied everywhere",
            "DocumentLibraryVersionPolicyBulkUpdateStarted": "Version limits of libraries changed",
        },
        MIGRATED: {"MigrationJobCompleted": "Migration finished"},
        FILE_LABELS: {
            "FileSensitivityLabelApplied": "Label added",
            "FileSensitivityLabelChanged": "Label changed",
            "FileSensitivityLabelRemoved": "Label removed",
        },
        SITE_LABELS: {
            "SiteSensitivityLabelApplied": "Label added",
            "SiteSensitivityLabelChanged": "Label changed",
            "SiteSensitivityLabelRemoved": "Label removed",
        },
        RECORDS: {
            "UnlockRecord": "Record unlocked",
            "LockRecord": "Record locked",
            "RecordDelete": "Record deleted",
            "ComplianceSettingChanged": "Retention label changed",
        },
    }.items():
        yield from ((op, Op(part, label)) for op, label in some.items())


_DONE = {
    "New": "Created",
    "Set": "Changed",
    "Remove": "Deleted",
    "Enable": "Switched on",
    "Disable": "Switched off",
    "Add": "Added",
    "Update": "Changed",
    "Clear": "Wiped",
    "Undo": "Brought back",
}


def _exchange() -> Iterable[tuple[str, Op]]:
    """The commands, by the thing each is about: what it's called, and the verbs that change it."""
    for part, some in {
        MAILBOXES: {
            "Mailbox": ("Mailbox", "New Enable Disable Remove"),
            "SoftDeletedMailbox": ("Mailbox", "Undo"),
            "RemoteMailbox": ("Mailbox", "New Enable Disable Remove"),
        },
        WAYS_IN: {
            "CASMailbox": ("Ways into a mailbox", "Set"),
            "AuthenticationPolicy": ("Authentication policy", "New Set Remove"),
        },
        PHONES: {
            "MobileDevice": ("Phone", "Clear Remove"),
            "ActiveSyncDeviceAccessRule": ("Phone access rule", "New Set Remove"),
            "ActiveSyncOrganizationSettings": ("Phone access settings", "Set"),
            "MobileDeviceMailboxPolicy": ("Phone mail policy", "New Set Remove"),
        },
        ROOMS: {"CalendarProcessing": ("Booking rules", "Set"), "Place": ("Room details", "Set")},
        MAIL_LISTS: {
            "DistributionGroup": ("Distribution list", "New Set Remove Enable Disable"),
            "DynamicDistributionGroup": ("Dynamic distribution list", "New Set Remove"),
            "DistributionGroupMember": ("Member", "Add Remove Update"),
        },
        CONTACTS: {
            "MailContact": ("Contact", "New Set Remove Enable Disable"),
            "MailUser": ("Mail user", "New Set Remove"),
        },
        ADMINS: {
            "RoleGroup": ("Admin group", "New Set Remove"),
            "RoleGroupMember": ("Admin group member", "Add Remove Update"),
            "ManagementRoleAssignment": ("Admin role", "New Set Remove"),
            "ManagementRole": ("Admin role", "New Remove"),
            "ManagementScope": ("Admin scope", "New Set Remove"),
            "ApplicationAccessPolicy": ("App access policy", "New Set Remove"),
            "ServicePrincipal": ("App", "New Set Remove"),
        },
        FILTERS: {
            "HostedContentFilterPolicy": ("Spam policy", "New Set Remove"),
            "HostedContentFilterRule": ("Who a spam policy is for", "New Set Remove Enable Disable"),
            "HostedOutboundSpamFilterPolicy": ("Outgoing spam policy", "New Set Remove"),
            "HostedOutboundSpamFilterRule": ("Who an outgoing spam policy is for", "New Set Remove Enable Disable"),
            "AntiPhishPolicy": ("Phishing policy", "New Set Remove"),
            "AntiPhishRule": ("Who a phishing policy is for", "New Set Remove Enable Disable"),
            "MalwareFilterPolicy": ("Malware policy", "New Set Remove"),
            "MalwareFilterRule": ("Who a malware policy is for", "New Set Remove Enable Disable"),
            "SafeLinksPolicy": ("Safe Links policy", "New Set Remove"),
            "SafeLinksRule": ("Who a Safe Links policy is for", "New Set Remove Enable Disable"),
            "SafeAttachmentPolicy": ("Safe Attachments policy", "New Set Remove"),
            "SafeAttachmentRule": ("Who a Safe Attachments policy is for", "New Set Remove Enable Disable"),
            "AtpPolicyForO365": ("Safe Attachments for files", "Set"),
            "EOPProtectionPolicyRule": ("Preset protection", "New Set Remove Enable Disable"),
            "ATPProtectionPolicyRule": ("Preset protection", "New Set Remove Enable Disable"),
            "QuarantinePolicy": ("Quarantine policy", "New Set Remove"),
            "ReportSubmissionPolicy": ("How people report email", "New Set Remove"),
        },
        ALLOWED: {
            "TenantAllowBlockListItems": ("Entry", "New Set Remove"),
            "TenantAllowBlockListSpoofItems": ("Lookalike sender", "New Set Remove"),
            "HostedConnectionFilterPolicy": ("Allowed and blocked addresses", "Set"),
            "ExternalInOutlook": ("External sender tag", "Set"),
        },
        CONNECTORS: {
            "InboundConnector": ("Connector for incoming mail", "New Set Remove"),
            "OutboundConnector": ("Connector for outgoing mail", "New Set Remove"),
        },
        DOMAINS: {
            "RemoteDomain": ("Rules for another domain", "New Set Remove"),
            "AcceptedDomain": ("Email domain", "New Set Remove"),
            "DkimSigningConfig": ("DKIM", "New Set"),
        },
        EVERYBODY: {
            "OrganizationConfig": ("Exchange settings", "Set"),
            "TransportConfig": ("Mail sending settings", "Set"),
            "SharingPolicy": ("Calendar sharing policy", "New Set Remove"),
            "OwaMailboxPolicy": ("Outlook on the web policy", "New Set Remove"),
            "OrganizationRelationship": ("Link with another organisation", "New Set Remove"),
            "IRMConfiguration": ("Email encryption", "Set"),
            "OMEConfiguration": ("Encrypted email template", "New Set Remove"),
        },
        KEEPING: {
            "JournalRule": ("Journal rule", "New Set Remove Enable Disable"),
            "RetentionPolicy": ("Retention policy", "New Set Remove"),
            "RetentionPolicyTag": ("Retention tag", "New Set Remove"),
        },
    }.items():
        for thing, (called, verbs) in some.items():
            for verb in verbs.split():
                yield f"{verb}-{thing}", Op(part, f"{called}: {_DONE[verb].lower()}")
    yield "Set-Mailbox", Op(SETTINGS, "Mailbox settings: changed")
    yield "Set-MailboxAutoReplyConfiguration", Op(REPLIES, "Automatic replies: changed")
    yield "UpdateCalendarDelegation", Op(DELEGATES, "Calendar delegates: changed")
    yield "Disable-InboxRule", Op(RULES, "Inbox rule: switched off")


OPERATIONS: dict[str, Op] = {op.lower(): what for op, what in (*_sharepoint(), *_exchange())}

# -- Values that may be kept -----------------------------------------------------------------------------------

_ACTIONS = (
    *("SpamAction", "HighConfidenceSpamAction", "PhishSpamAction", "HighConfidencePhishAction", "BulkSpamAction"),
    *("AuthenticationFailAction", "TargetedUserProtectionAction", "TargetedDomainProtectionAction", "Action"),
    *("MailboxIntelligenceProtectionAction", "DmarcQuarantineAction", "DmarcRejectAction", "FileTypeAction"),
    *("ActionWhenThresholdReached", "RetentionAction"),
)
VALUES: dict[str, str] = {
    s.lower(): s
    for s in (
        # Mailboxes
        *(
            "Type",
            "LitigationHoldEnabled",
            "LitigationHoldDuration",
            "RetentionHoldEnabled",
            "ComplianceTagHoldApplied",
        ),
        *("SingleItemRecoveryEnabled", "RetainDeletedItemsFor", "HiddenFromAddressListsEnabled", "AuditEnabled"),
        *("AuditLogAgeLimit", "MessageCopyForSentAsEnabled", "MessageCopyForSendOnBehalfEnabled", "Archive"),
        *("AutoExpandingArchive", "MaxSendSize", "MaxReceiveSize", "ProhibitSendQuota", "IssueWarningQuota"),
        *("ProhibitSendReceiveQuota", "UseDatabaseQuotaDefaults", "AccountDisabled", "Shared", "Room", "Equipment"),
        *("PopEnabled", "ImapEnabled", "MAPIEnabled", "OWAEnabled", "ActiveSyncEnabled", "EwsEnabled"),
        *("SmtpClientAuthenticationDisabled", "OutlookMobileEnabled", "OWAforDevicesEnabled", "PermanentlyDelete"),
        *("AutoReplyState", "ExternalAudience", "AccountOnly", "AccessLevel", "DefaultAccessLevel"),
        # Rooms
        *("AutomateProcessing", "AllowConflicts", "AllowRecurringMeetings", "BookingWindowInDays"),
        *("MaximumDurationInMinutes", "AllBookInPolicy", "AllRequestInPolicy", "AllRequestOutOfPolicy"),
        *("ProcessExternalMeetingMessages", "DeleteSubject", "AddOrganizerToSubject", "RemovePrivateProperty"),
        *("Capacity", "IsWheelChairAccessible"),
        # Lists and contacts
        *("RequireSenderAuthenticationEnabled", "MemberJoinRestriction", "MemberDepartRestriction"),
        *("ModerationEnabled", "SendModerationNotifications"),
        # Filters
        *_ACTIONS,
        *("Enabled", "Enable", "State", "BulkThreshold", "MarkAsSpamBulkMail", "QuarantineRetentionPeriod"),
        *("ZapEnabled", "SpamZapEnabled", "PhishZapEnabled", "InlineSafetyTipsEnabled", "PhishThresholdLevel"),
        *("AutoForwardingMode", "RecipientLimitExternalPerHour", "RecipientLimitInternalPerHour"),
        *("RecipientLimitPerDay", "EnableMailboxIntelligence", "EnableMailboxIntelligenceProtection"),
        *("EnableSpoofIntelligence", "EnableTargetedUserProtection", "EnableOrganizationDomainsProtection"),
        *("EnableTargetedDomainsProtection", "EnableFirstContactSafetyTips", "EnableUnauthenticatedSender"),
        *("EnableViaTag", "HonorDmarcPolicy", "EnableFileFilter", "EnableSafeLinksForEmail", "ScanUrls"),
        *("EnableSafeLinksForTeams", "EnableSafeLinksForOffice", "EnableForInternalSenders", "TrackClicks"),
        *("DeliverMessageAfterScan", "AllowClickThrough", "DisableUrlRewrite", "Redirect"),
        *("EnableATPForSPOTeamsODB", "EnableSafeDocs", "AllowSafeDocsOpen", "EnableSafeList"),
        # Allowed and blocked, connectors, domains
        *("Allow", "Block", "Permit", "ListType", "ListSubType", "NoExpiration", "SpoofType", "RemoveAfter"),
        *("RequireTls", "TlsSettings", "ConnectorType", "ConnectorSource", "CloudServicesMailEnabled"),
        *("RestrictDomainsToIPAddresses", "RestrictDomainsToCertificate", "UseMXRecord", "IsTransportRuleScoped"),
        *("RouteAllMessagesViaOnPremises", "AllAcceptedDomains", "AutoForwardEnabled", "AutoReplyEnabled"),
        *("DeliveryReportEnabled", "NDREnabled", "AllowedOOFType", "DomainType", "MatchSubDomains", "KeySize"),
        # Everybody
        *("OAuth2ClientProfileEnabled", "AuditDisabled", "RejectDirectSend", "SendFromAliasEnabled"),
        *("CustomerLockboxEnabled", "FocusedInboxOn", "SmtpActionableMessagesEnabled", "BookingsEnabled"),
        *("MailTipsAllTipsEnabled", "MailTipsExternalRecipientsTipsEnabled", "AllowLegacyTLSClients"),
        *("AutoExpandingArchiveEnabled", "MaxRecipientEnvelopeLimit", "ExternalSharingEnabled", "Default"),
        *("AzureRMSLicensingEnabled", "SimplifiedClientAccessEnabled", "OTPEnabled", "SocialIdSignIn"),
        # Keeping
        *("RetentionEnabled", "AgeLimitForRetention", "Scope"),
    )
}
VALUES |= {f"allowbasicauth{p.lower()}": f"AllowBasicAuth{p}" for p in (
    *("ActiveSync", "Autodiscover", "Imap", "Mapi", "OfflineAddressBook", "OutlookService", "Pop"),
    *("ReportingWebServices", "Rpc", "Smtp", "WebServices", "Powershell"),
)}  # fmt: skip
_VALUE = re.compile(
    r"(?i:\$?true|\$?false)"
    r"|\d{1,9}(?:\.\d{1,3})?(?: ?[KMGT]?B(?: \([\d,]{1,20} bytes\))?)?"  # a number, or a size
    r"|(?:\d{1,5}\.)?\d\d:\d\d:\d\d"  # a length of time
    r"|[A-Za-z]{1,40}"  # one of Microsoft's words, such as Quarantine
)
# What the command was run with, that changes nothing.
_NOT_SETTINGS = frozenset(
    "identity confirm force erroraction warningaction domaincontroller organization whatif debug verbose".split()
)
_REPORTED = {  # kept with the add-on's own records, so they aren't said twice
    "set-mailbox": frozenset(s.lower() for s in operations.FORWARDING),
    "set-organizationconfig": frozenset({"auditdisabled"}),
}
# Parameters that name who or what it was done to, beside the thing itself. ``Entries`` only where it's a sender.
_ABOUT = ("member", "members", "user", "delegate", "delegates", "app", "securitygroup", "role", "spoofeduser")
_SENDER = re.compile(r"[\w.+*@-]{3,200}")
_GROUP = re.compile(r"<Group>([^<]{1,200})</Group>")
_LABEL_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
LABEL = "Label"

# -- Microsoft's own -------------------------------------------------------------------------------------------

BUCKETS = 20  # of one kind of change by Microsoft or an app, the most kept of a day: some come in thousands


def _by(record: dict) -> str:
    kind, who = record.get("UserType"), operations.actor(record)
    if operations.by_a_person(record):
        return PERSON
    if kind in (5, 6):
        return APP
    if kind in (3, 4, 7, 8) or operations._system_account(who) or who.lower().startswith(("app@", "sharepoint\\")):
        return MICROSOFT
    return NOT_KNOWN


def _sampled(e: Entry) -> Entry:
    """The same day, change and share of what it was done to give the same entry, so a day has ``BUCKETS`` of them at
    the most, whichever way round the records come."""
    day = f"{e.at:%Y-%m-%d}"
    share = zlib.crc32(e.target.lower().encode()) % BUCKETS
    midnight = datetime.fromisoformat(day).replace(tzinfo=UTC)
    return replace(e, id=f"{day}/{e.action}/{share}"[:ID_MOST], ts=int(midnight.timestamp()))


# -- One record ------------------------------------------------------------------------------------------------


def _address(value) -> str:
    """Where a site or a file is, without what follows a question mark, and nothing of a sharing link
    (``/:w:/s/site/E…``): either can be as good as a key."""
    text = re.split(r"[?#]", value.strip())[0] if isinstance(value, str) else ""
    return "" if re.search(r"[\x00-\x1f]|/:[a-z]:/", text, re.IGNORECASE) else text[:ADDRESS_MOST]


def _last(value: str) -> str:
    """An Exchange object's own name: Microsoft writes ``EURPR01A001.PROD.OUTLOOK.COM/…/contoso.com/ann``."""
    return name(value.rstrip("/").rpartition("/")[2] or value)


def _of_site(record: dict, op: Op) -> tuple[str, list[str], tuple[Change, ...]]:
    where = _address(record.get("ObjectId"))
    site = _address(record.get("SiteUrl"))
    if op.part in (SITES, SITE_GROUPS, REQUESTS, SITE_RULES, HUBS) or not where.lower().startswith("http"):
        where = site or where
    about = [name(record.get("TargetUserOrGroupName"))]
    said = record.get("EventData")
    if op.part == SITE_GROUPS and isinstance(said, str) and (found := _GROUP.search(said)):
        about.append(name(found.group(1)))
    changes: tuple[Change, ...] = ()
    if op.part in (FILE_LABELS, SITE_LABELS):
        inside = record.get("SensitivityLabelEventData")
        inside = {**record, **(inside if isinstance(inside, dict) else {})}
        old, new = (
            v if isinstance(v, str) and _LABEL_ID.fullmatch(v) else ""
            for v in (inside.get("OldSensitivityLabelId"), inside.get("SensitivityLabelId"))
        )
        changes = (Change(LABEL, old, new, kept=True),)
    elif isinstance(listed := record.get("ModifiedProperties"), list):
        changes = changed((p.get("Name") for p in listed if isinstance(p, dict)), lambda said: None)
    return where, about, changes


def _of_exchange(record: dict, op: Op, command: str) -> tuple[str, list[str], tuple[Change, ...]]:
    p = operations.params(record)
    target = _last(operations._text(record.get("ObjectId")) or p.get("identity") or p.get("name") or "")
    about = [_last(p[k]) for k in _ABOUT if operations._set(p.get(k, ""))]
    if p.get("listtype", "").lower() != "sender":
        if command.endswith("-tenantallowblocklistitems"):
            target = ""  # it can be the link or the file that was allowed or blocked
    elif op.part == ALLOWED:
        about += [e for e in re.split(r"[;,\s]+", p.get("entries", "")) if _SENDER.fullmatch(e)]
    left = _NOT_SETTINGS | set(_ABOUT) | _REPORTED.get(command, frozenset())
    names = [
        item["Name"]
        for item in record.get("Parameters") or []
        if isinstance(item, dict) and isinstance(item.get("Name"), str) and item["Name"].lower() not in left
    ]

    def keep(said: str) -> tuple[str, str] | None:
        value = p.get(said.lower(), "").strip()
        return ("", value.lstrip("$")) if said.lower() in VALUES and _VALUE.fullmatch(value) else None

    return target, about, changed(names, keep)


_HOLDS = ("litigationhold", "retentionhold", "singleitemrecovery", "retaindeleteditems", "archive", "inplacehold")
_HOLDS += ("retentionpolicy", "compliancetag", "delayhold")


def part(e: Entry) -> str:
    """Which part of Microsoft 365 a kept record is about. One command changes everything about a mailbox, so there
    it's by the settings."""
    found = OPERATIONS.get(e.action.lower())
    if found is None:
        return ""
    names = [c.name.lower() for c in e.changes]
    if e.action.lower() == "set-mailbox":
        if any(n.startswith("audit") for n in names):
            return AUDITING
        if any(n.startswith(_HOLDS) for n in names):
            return HOLDS
        if "type" in names:
            return MAILBOXES
    if found.part == MAILBOXES and any("archive" in n for n in names):
        return HOLDS
    return found.part


def label(e: Entry) -> str:
    found = OPERATIONS.get(e.action.lower())
    if e.action.lower() == "set-mailbox" and (kind := next((c.new for c in e.changes if c.name == "Type"), "")):
        return f"Mailbox: made {'an ordinary one' if kind.lower() == 'regular' else kind.lower()}"
    return found.label if found else e.action


def entry(record: dict) -> Entry | None:
    """What's kept of one record of the feed, or None for one that isn't."""
    command = operations._text(record.get("Operation"))
    op = OPERATIONS.get(command.lower())
    at, rid = parse_ts(record.get("CreationTime")), record.get("Id")
    if op is None or at is None or not isinstance(rid, str) or not rid:
        return None
    site = op.part in SHAREPOINT
    target, about, changes = _of_site(record, op) if site else _of_exchange(record, op, command.lower())
    if command.lower() in ("set-mailbox", "set-organizationconfig") and not changes:
        return None  # only what the add-on keeps anyway
    ended = str(record.get("ResultStatus") or "").strip().lower()
    e = Entry(
        rid[:ID_MOST],
        int(at.timestamp()),
        "SharePoint" if site else "Exchange",
        command,
        FAILED if ended in ("false", "failed") else WORKED,
        name(operations.actor(record)),
        target,
        _by(record),
        others=tuple(dict.fromkeys(a for a in about if a))[:TARGETS_MOST],
        changes=changes,
    )
    return e if e.by in (PERSON, NOT_KNOWN) else _sampled(e)
