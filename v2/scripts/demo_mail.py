"""Mailbox settings and email policies for the demo clients (``demo_data.py``, ``demo_world.py``): how long mail stays,
who can write to whom, deleted mailboxes, contacts, signing keys and ninety days of mail. A client is well run (2), in
between (1) or neglected (0), and everything else follows from the names of what it already has."""

from __future__ import annotations

import copy
import zlib
from datetime import datetime, timedelta

from tests import exchangedata, mailpoliciesdata

GB = 1024**3
RETENTION_COMMENT = "Moving offices"  # the collector must never keep this


def _pick(*what) -> int:
    """A number that's always the same for the same thing."""
    return zlib.crc32("|".join(map(str, what)).encode())


def _size(gb: float) -> str:
    return f"{gb:.1f} GB ({int(gb * GB):,} bytes)"


def add(exchange: dict, domain: str, tenant: str, now: datetime, care: int) -> list[dict]:
    """Put the settings into one client's Exchange answers, and return Microsoft's usage report on its mailboxes."""

    def day(days: float) -> str:
        return (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    boxes = exchange["Get-Mailbox"] = copy.deepcopy(exchange["Get-Mailbox"])
    stats = {k: [{"IsQuarantined": False} | r for r in v] for k, v in exchange["Get-MailboxStatistics"].items()}
    people = [b for b in boxes if b["RecipientTypeDetails"] == "UserMailbox"]
    shared = [b for b in boxes if b["RecipientTypeDetails"] == "SharedMailbox"]
    archives, usage = {}, []
    for b in boxes:
        n, address = _pick("mailbox", b["PrimarySmtpAddress"]), b["PrimarySmtpAddress"]
        local, person = address.split("@")[0], b["RecipientTypeDetails"] == "UserMailbox"
        b.update(
            RetainDeletedItemsFor="30.00:00:00" if care == 2 or n % 3 == 0 else "14.00:00:00",
            SingleItemRecoveryEnabled=not (care == 0 and n % 9 == 1),
            RetentionPolicy="Default MRM Policy" if care or n % 4 else None,
            DefaultAuditSet=["Admin", "Delegate", "Owner"],
            ArchiveQuota="100 GB (107,374,182,400 bytes)",
            EmailAddresses=[f"SMTP:{address}", f"smtp:{local}@{tenant}.onmicrosoft.com"],
        )
        if person and n % 5 == 0 and "." in local:  # the address they had before
            b["EmailAddresses"].append(f"smtp:{local.replace('.', '')}@{domain}")
        if n % 7 == 2:
            b["CustomAttribute1"] = ("Leeds", "Bristol")[n % 2]
        if person and care < 2 and n % 17 == 5:
            b.update(RetentionHoldEnabled=True, RetentionComment=RETENTION_COMMENT)
        if person and care == 0 and n % 11 == 3:
            b.update(DefaultAuditSet=["Admin", "Delegate"], AuditOwner=["HardDelete", "SoftDelete", "Update"])
        if b.get("LitigationHoldEnabled"):
            b.update(LitigationHoldDate=day(120 + n % 700), LitigationHoldOwner=people[n % min(3, len(people))]["Name"])
            b["LitigationHoldDuration"] = "2555.00:00:00" if n % 3 == 0 else "Unlimited"
        if b.get("ArchiveStatus") == "Active":
            filled = 0 if n % 6 == 0 else 91.5 if care < 2 and n % 6 == 1 else 2 + n % 40
            archives[b["Guid"]] = [{"TotalItemSize": _size(filled), "ItemCount": int(filled * 2100)}]
        idle = b["RecipientTypeDetails"] == "SharedMailbox" and care < 2 and b is shared[-1]
        last = None if b["RecipientTypeDetails"] == "RoomMailbox" else day(190 if idle else 2 + n % 6)[:10]
        usage.append(
            {
                "userPrincipalName": b["UserPrincipalName"],
                "isDeleted": False,
                "lastActivityDate": last,
                "reportRefreshDate": day(2)[:10],
            }
        )
    for b, local in ((b, b["PrimarySmtpAddress"].split("@")[0]) for b in shared):
        b["MessageCopyForSentAsEnabled"] = b["MessageCopyForSendOnBehalfEnabled"] = care == 2 or b is shared[0]
        if b is shared[0]:
            b["MailTip"] = "<html><body>We reply within one working day.</body></html>"
        if local.startswith("acc"):
            b["MailTip"] = "Send invoices as a PDF, one to an email."
    if len(people) > 2:
        people[0]["AcceptMessagesOnlyFromSendersOrMembers"] = [p["Name"] for p in people[1:3]]
        # Approved by whoever is first in the second client's list, which is a leaver.
        if shared and care < 2:
            shared[0].update(ModerationEnabled=True, ModeratedBy=[people[1]["Name"]])
        if care < 2:
            people[2]["DelayHoldApplied"] = True
    exchange["Get-MailboxStatistics"] = stats
    exchange["Get-MailboxStatistics -Archive"] = archives
    exchange["Get-Mailbox -SoftDeletedMailbox"] = _deleted(domain, day, care)
    exchange["Get-Mailbox -InactiveMailboxOnly"] = _inactive(domain, day, care)
    if care < 2:
        exchange["Get-MailboxPermission"] = _left_behind(exchange["Get-MailboxPermission"], shared[:1])
    _address_book(exchange, domain, day, care, people)
    _policies(exchange, domain, day, care, people)
    _settings(exchange, care)
    _named(exchange, domain, day, care, people)
    _history(exchange, now, len(people), care)
    return usage


def _deleted(domain: str, day, care: int) -> list[dict]:
    gone = [("Harriet Cole", "harriet.cole", 26), ("Old scanner", "scanner", 9)][: 2 - (care == 2)]
    return [
        {
            "Guid": f"gone-{local}",
            "DisplayName": name,
            "PrimarySmtpAddress": f"{local}@{domain}",
            "RecipientTypeDetails": "UserMailbox",
            "WhenSoftDeleted": day(days),
        }
        for name, local, days in gone
    ]


def _inactive(domain: str, day, care: int) -> list[dict]:
    if care == 0:
        return []
    return [
        {
            "Guid": "inactive-1",
            "DisplayName": "Martin Webb",
            "PrimarySmtpAddress": f"martin.webb@{domain}",
            "RecipientTypeDetails": "UserMailbox",
            "WhenSoftDeleted": day(410),
            "LitigationHoldEnabled": True,
            "InPlaceHolds": [],
        }
    ]


def _left_behind(permissions: dict, shared: list[dict]) -> dict:
    """An entry for an account that's gone, which Exchange shows by its old identifier."""
    found = dict(permissions)
    for b in shared:
        old = f"S-1-5-21-{_pick('sid', b['Guid'])}-1044525330-725345543-1187"
        found[b["Guid"]] = [
            *found.get(b["Guid"], []),
            {"User": old, "AccessRights": ["FullAccess"], "IsInherited": False},
        ]
    return found


def _address_book(exchange: dict, domain: str, day, care: int, people: list[dict]) -> None:
    lists = exchange["Get-DistributionGroup"] = copy.deepcopy(exchange.get("Get-DistributionGroup", []))
    for n, g in enumerate(lists):
        g["EmailAddresses"] = [f"SMTP:{g['PrimarySmtpAddress']}"]
        if n == 0 and len(people) > 1:  # only some people may write to everybody
            g["AcceptMessagesOnlyFromSendersOrMembers"] = [p["Name"] for p in people[:2]]
        if n == 1 and care < 2:
            g.update(ModerationEnabled=True, ModeratedBy=[people[1 % len(people)]["Name"]])
    rooms = [b for b in exchange["Get-Mailbox"] if b["RecipientTypeDetails"] == "RoomMailbox"]
    if rooms and care:
        lists.append({"Guid": "rooms-1", "DisplayName": "Head office", "RecipientTypeDetails": "RoomList"})
        exchange["Get-DistributionGroupMember"] = {
            **exchange.get("Get-DistributionGroupMember", {}),
            "rooms-1": [{k: rooms[0][k] for k in ("DisplayName", "PrimarySmtpAddress", "RecipientTypeDetails")}],
        }
    exchange["Get-DynamicDistributionGroup"] = [
        {
            "Guid": "dynamic-1",
            "DisplayName": "Everybody in Leeds",
            "PrimarySmtpAddress": f"leeds@{domain}",
            "ManagedBy": people[0]["Name"],
            "RequireSenderAuthenticationEnabled": True,
            "HiddenFromAddressListsEnabled": False,
            "RecipientFilter": "((RecipientType -eq 'UserMailbox') -and (CustomAttribute1 -eq 'Leeds'))",
        },
        {
            "Guid": "dynamic-2",
            "DisplayName": "Finance people",
            "PrimarySmtpAddress": f"finance-people@{domain}",
            "ManagedBy": None if care < 2 else people[0]["Name"],
            "RequireSenderAuthenticationEnabled": care > 0,
            "HiddenFromAddressListsEnabled": False,
            "IncludedRecipients": "MailboxUsers",
            "ConditionalDepartment": ["Finance"],
            "RecipientFilter": "((RecipientType -eq 'UserMailbox') -and (Department -eq 'Finance'))",
        },
    ]
    exchange["Get-MailContact"] = [
        {
            "Guid": f"contact-{n}",
            "DisplayName": name,
            "ExternalEmailAddress": f"SMTP:{address}",
            "RecipientTypeDetails": "MailContact",
            "WhenCreatedUTC": day(300 + 170 * n),
            "HiddenFromAddressListsEnabled": False,
        }
        for n, (name, address) in enumerate(
            (
                ("Ledgerline Bookkeeping", "team@ledgerline.example"),
                ("Courier desk", "billing@courier.example"),
            )
        )
    ]


def _policies(exchange: dict, domain: str, day, care: int, people: list[dict]) -> None:
    answers = copy.deepcopy(dict(mailpoliciesdata.CLEAN))
    webmail, phones = answers["Get-OwaMailboxPolicy"][0], answers["Get-MobileDeviceMailboxPolicy"][0]
    key = answers["Get-DkimSigningConfig"][0]
    key.update(Domain=domain, Name=domain, KeyCreationTime=day(900), RotateOnDate=day(900))
    if care == 2:
        webmail.update(ConditionalAccessPolicy="ReadOnly", AdditionalStorageProvidersAvailable=False)
        phones.update(PasswordEnabled=True, MinPasswordLength=6, RequireDeviceEncryption=True)
        phones.update(MaxInactivityTimeLock="00:05:00", MaxPasswordFailedAttempts="10")
        key.update(Selector1KeySize=2048, Selector2KeySize=2048, RotateOnDate=day(120))
        answers["Get-ExternalInOutlook"][0]["Enabled"] = True
        answers["Get-ActiveSyncOrganizationSettings"][0].update(
            DefaultAccessLevel="Quarantine", AdminMailRecipients=[people[0]["PrimarySmtpAddress"]]
        )
        answers["Get-ArcConfig"] = [{"Name": "Default", "ArcTrustedSealers": "mailfilter.example"}]
        answers["Get-ReportSubmissionPolicy"][0].update(
            ReportPhishToCustomizedAddress=True, ReportPhishAddresses=[f"security@{domain}"]
        )
        answers["Get-ApplicationAccessPolicy"] = [
            {"Identity": "scope-1", "AppId": "app-evil", "AccessRight": "RestrictAccess", "ScopeName": "Scanned mail"}
        ]
    if care < 2:
        answers["Get-HostedConnectionFilterPolicy"][0]["IPAllowList"] = ["203.0.113.40"]
        answers["Get-TenantAllowBlockListSpoofItems"] = [
            _spoof("spoof-1", domain, "mailings.example", "Internal", "Allow"),
            _spoof("spoof-2", "courier.example", "198.51.100.0/24", "External", "Block"),
        ]
        answers["Get-HostedOutboundSpamFilterRule"] = [
            {
                "Name": "People who may forward",
                "HostedOutboundSpamFilterPolicy": "People who may forward",
                "State": "Enabled",
                "Priority": 0,
                "From": [people[0]["PrimarySmtpAddress"]],
            }
        ]
        answers["Get-OrganizationRelationship"] = [
            {
                "Name": "Clientco (2021 merger)",
                "Enabled": True,
                "DomainNames": ["clientco.example"],
                "FreeBusyAccessEnabled": True,
                "FreeBusyAccessLevel": "LimitedDetails",
                "FreeBusyAccessScope": None,
                "MailTipsAccessEnabled": False,
            }
        ]
    if care == 0:
        answers["Get-HostedConnectionFilterPolicy"][0]["IPAllowList"].append("198.51.100.0/24")
        answers["Get-JournalRule"] = [
            {
                "Name": "Everything to the archive",
                "Enabled": True,
                "Scope": "Global",
                "Recipient": None,
                "JournalEmailAddress": "journal@mailarchive.example",
            }
        ]
        answers["Get-RetentionPolicy"][0]["RetentionPolicyTagLinks"].append("Deleted Items 30 days")
        answers["Get-RetentionPolicyTag"].append(
            {
                "Name": "Deleted Items 30 days",
                "Type": "DeletedItems",
                "AgeLimitForRetention": "30.00:00:00",
                "RetentionAction": "PermanentlyDelete",
                "RetentionEnabled": True,
            }
        )
        answers["Get-AuthenticationPolicy"] = [{"Name": "Old scanners", "AllowBasicAuthSmtp": True}]
        if len(people) > 6:
            answers["Get-BlockedSenderAddress"] = [
                {
                    "SenderAddress": people[6]["PrimarySmtpAddress"],
                    "Reason": "OutboundSpamLast24Hours=364;OutboundMailLast24Hours=369;OutboundSpamPercent=986",
                    "CreatedDatetime": day(1),
                }
            ]
    exchange.update(answers)
    default = {
        "Name": "Default",
        "IsDefault": True,
        "AutoForwardingMode": "Automatic",
        "RecipientLimitExternalPerHour": 500 if care == 2 else 0,
        "RecipientLimitInternalPerHour": 1000 if care == 2 else 0,
        "RecipientLimitPerDay": 1000 if care == 2 else 0,
        "ActionWhenThresholdReached": "BlockUser" if care == 2 else "BlockUserForToday",
    }
    if care < 2:
        named = default | {"Name": "People who may forward", "IsDefault": False, "AutoForwardingMode": "On"}
        # The default policy as the client already has it: whether forwarding gets out is decided there.
        mine = [default | p for p in exchange.get("Get-HostedOutboundSpamFilterPolicy") or [{}]]
        exchange["Get-HostedOutboundSpamFilterPolicy"] = [*mine, named]
    else:
        mine = exchange.get("Get-HostedOutboundSpamFilterPolicy") or [{}]
        exchange["Get-HostedOutboundSpamFilterPolicy"] = [default | p for p in mine]
    asks = "AdminOnlyAccessPolicy" if care == 2 else "DefaultFullAccessPolicy"
    told = "DefaultFullAccessWithNotificationPolicy" if care else "DefaultFullAccessPolicy"
    for command, tags in (
        (
            "Get-HostedContentFilterPolicy",
            {
                "HighConfidencePhishQuarantineTag": "AdminOnlyAccessPolicy",
                "PhishQuarantineTag": asks,
                "HighConfidenceSpamQuarantineTag": told,
                "SpamQuarantineTag": told,
                "BulkQuarantineTag": told,
            },
        ),
        ("Get-AntiPhishPolicy", {"SpoofQuarantineTag": told, "AuthenticationFailAction": "MoveToJmf"}),
        ("Get-MalwareFilterPolicy", {"QuarantineTag": "AdminOnlyAccessPolicy"}),
    ):
        if command in exchange:
            exchange[command] = [tags | p for p in exchange[command]]


def _named(exchange: dict, domain: str, day, care: int, people: list[dict]) -> None:
    """The people and senders only a client who has been told is asked about (``collectors/mail_extras.py``)."""
    first = people[: 2 + care]
    seen = [
        (f"news@{domain}", "newsletters.example", 212, "Internal", "Allow"),
        (people[0]["PrimarySmtpAddress"], "198.51.100.0/24", 9, "Internal", "Block"),
        ("courier.example", "mailings.example", 46, "External", "Allow"),
        ("bank.example", "203.0.113.0/24", 31, "External", "Block"),
    ]
    exchange["Get-SpoofIntelligenceInsight"] = [
        {
            "SpoofedUser": shown,
            "SendingInfrastructure": by,
            "MessageCount": messages,
            "LastSeen": day(1 + n),
            "SpoofType": whose,
            "Action": action,
        }
        for n, (shown, by, messages, whose, action) in enumerate(seen[1:] if care == 2 else seen)
    ]
    exchange["Get-User"] = [
        {k: b.get(k) for k in ("UserPrincipalName", "ExternalDirectoryObjectId", "DisplayName")} for b in first
    ]
    if care and "Get-AntiPhishPolicy" in exchange:  # the last of them was forgotten
        named = [f"{b['DisplayName']};{b['PrimarySmtpAddress']}" for b in first[:-1]]
        named.append("Ledgerline Bookkeeping;team@ledgerline.example")
        guards = {"EnableTargetedUserProtection": True, "TargetedUsersToProtect": named}
        exchange["Get-AntiPhishPolicy"] = [p | guards for p in exchange["Get-AntiPhishPolicy"]]


def _spoof(key: str, shown: str, by: str, whose: str, action: str) -> dict:
    return {"Identity": key, "SpoofedUser": shown, "SendingInfrastructure": by, "SpoofType": whose, "Action": action}


def _settings(exchange: dict, care: int) -> None:
    organisation = {
        "AuditDisabled": False,
        "RejectDirectSend": care == 2,
        "CustomerLockboxEnabled": False,
        "OAuth2ClientProfileEnabled": True,
        "MailTipsExternalRecipientsTipsEnabled": care > 0,
        "ActivityBasedAuthenticationTimeoutEnabled": True,
        "ActivityBasedAuthenticationTimeoutInterval": "06:00:00",
        "MessageRecallEnabled": None,
        "SendFromAliasEnabled": care == 2,
        "FocusedInboxOn": None,
        "ShortenEventScopeDefault": "EndEarly" if care == 2 else "None",
        "AutoExpandingArchiveEnabled": care == 2,
        "DefaultAuthenticationPolicy": None,
    }
    before = exchange["Get-OrganizationConfig"]
    if callable(before):
        exchange["Get-OrganizationConfig"] = lambda asked: [organisation | r for r in before(asked)]
    else:
        exchange["Get-OrganizationConfig"] = [organisation | r for r in before]
    sizes = {"MaxSendSize": "35 MB (36,700,160 bytes)", "MaxReceiveSize": "36 MB (37,748,736 bytes)"}
    old = {"AllowLegacyTLSClients": care == 0}
    exchange["Get-TransportConfig"] = [sizes | old | r for r in exchange.get("Get-TransportConfig") or [{}]]
    everyone = {
        "DomainName": "*",
        "Name": "Default",
        "AllowedOOFType": "External",
        "AutoReplyEnabled": True,
        "AutoForwardEnabled": True,
        "DeliveryReportEnabled": True,
        "NDREnabled": True,
        "TNEFEnabled": None,
    }
    exchange["Get-RemoteDomain"] = [everyone | r for r in exchange.get("Get-RemoteDomain") or [{}]]


def _history(exchange: dict, now: datetime, people: int, care: int) -> None:
    """Ninety days of mail by Microsoft's count, quieter at weekends, and what each mail flow rule was used for."""
    rows, hits = [], []
    rules = [r["Name"] for r in exchange.get("Get-TransportRule", []) if r.get("State") == "Enabled"]
    for back in range(2, 92):
        when = now - timedelta(days=back)
        date, much = when.strftime("%Y-%m-%dT00:00:00"), people * (3 if when.weekday() > 4 else 14)
        jitter = _pick("mail", date, people) % 30 / 100 + 0.85
        for way, event, share in (
            ("Inbound", "GoodMail", 1.0),
            ("Inbound", "EdgeBlockSpam", 0.32),
            ("Inbound", "SpamDetections", 0.11),
            ("Inbound", "EmailPhish", 0.02),
            ("Outbound", "GoodMail", 0.45),
            ("IntraOrg", "GoodMail", 0.7),
        ):
            count = int(much * share * jitter)
            rows.append({"Date": date, "Direction": way, "EventType": event, "MessageCount": count})
        # Every rule but the last is used; a client with one uses it.
        for n, rule in enumerate(rules[:-1] or rules):
            if n == 0 or _pick(rule, date) % 6 == 0:
                count = int(much * jitter) if n == 0 else 1 + _pick(rule, date) % 4
                hits.append(
                    {"Date": date, "Direction": "Inbound", "TransportRule": rule, "MessageCount": count, "Domain": "x"}
                )
    exchange["Get-MailFlowStatusReport"] = mailpoliciesdata.flow_status(rows)
    exchange["Get-MailTrafficPolicyReport"] = hits


def regions(replies: dict[str, dict], care: int) -> None:
    """Somebody whose mailbox was made with the wrong time zone, and one never opened."""
    known = sorted(replies)
    if care < 2 and len(known) > 4:
        pacific = {"locale": "en-US", "displayName": "English (United States)"}
        replies[known[2]] = exchangedata.in_region(replies[known[2]], "Pacific Standard Time", pacific)
        replies[known[4]] = exchangedata.in_region(replies[known[4]], None, None)
