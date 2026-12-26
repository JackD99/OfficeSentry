"""What Exchange answers about email policies, deleted mailboxes, the address book and its own daily mail counts, in
Microsoft's documented shape (nobody has recorded them yet), with fields Office Sentry must not keep."""

from datetime import UTC, datetime, timedelta

BIRTHDAY = "born 14 March 1987"  # in a custom field: never stored
COMMENT = "Paused while Ann is on sick leave"  # why tidying was paused: never stored
PUBLIC_KEY = "v=DKIM1; k=rsa; p=MIGfMA0GCSqGSIb3"

CLEAN = [  # a client where nobody has changed anything
    ("Get-ApplicationAccessPolicy", []),
    ("Get-HostedOutboundSpamFilterRule", []),
    (
        "Get-OwaMailboxPolicy",
        [
            {
                "Name": "OwaMailboxPolicy-Default",
                "IsDefault": True,
                "DirectFileAccessOnPublicComputersEnabled": True,
                "DirectFileAccessOnPrivateComputersEnabled": True,
                "ConditionalAccessPolicy": "Off",
                "AdditionalStorageProvidersAvailable": True,
                "PersonalAccountsEnabled": True,
                "AdditionalAccountsEnabled": True,
                "AllowOfflineOn": "AllComputers",
            }
        ],
    ),
    (
        "Get-MobileDeviceMailboxPolicy",
        [
            {
                "Name": "Default",
                "IsDefault": True,
                "PasswordEnabled": False,
                "MinPasswordLength": None,
                "AlphanumericPasswordRequired": False,
                "AllowSimplePassword": True,
                "MaxInactivityTimeLock": "Unlimited",
                "MaxPasswordFailedAttempts": "Unlimited",
                "RequireDeviceEncryption": False,
                "AllowNonProvisionableDevices": True,
            }
        ],
    ),
    ("Get-AuthenticationPolicy", []),
    (
        "Get-ActiveSyncOrganizationSettings",
        [{"Name": "Mobile Mailbox Settings", "DefaultAccessLevel": "Allow", "AdminMailRecipients": []}],
    ),
    ("Get-ActiveSyncDeviceAccessRule", []),
    (
        "Get-DkimSigningConfig",
        [
            {
                "Domain": "x.com",
                "Name": "x.com",
                "Enabled": True,
                "Status": "Valid",
                "Selector1KeySize": 1024,
                "Selector2KeySize": 1024,
                "Selector1PublicKey": PUBLIC_KEY,
                "Selector2PublicKey": PUBLIC_KEY,
                "KeyCreationTime": "2023-01-10T09:00:00Z",
                "RotateOnDate": "2023-01-10T09:00:00Z",
                "SelectorBeforeRotateOnDate": "selector1",
                "SelectorAfterRotateOnDate": "selector1",
            }
        ],
    ),
    ("Get-BlockedSenderAddress", []),
    ("Get-BlockedConnector", []),
    (
        "Get-HostedConnectionFilterPolicy",
        [{"Name": "Default", "IsDefault": True, "IPAllowList": [], "IPBlockList": [], "EnableSafeList": False}],
    ),
    ("Get-TenantAllowBlockListSpoofItems", []),
    (
        "Get-QuarantinePolicy",
        [
            {
                "Name": name,
                "EndUserQuarantinePermissions": "[PermissionToViewHeader: False\nPermissionToDownload: False\n"
                f"PermissionToAllowSender: False\nPermissionToBlockSender: {full}\nPermissionToRequestRelease: {asks}\n"
                f"PermissionToRelease: {full}\nPermissionToPreview: {full}\nPermissionToDelete: {full}\n]",
                "ESNEnabled": notices,
            }
            for name, full, asks, notices in (
                ("AdminOnlyAccessPolicy", False, False, False),
                ("DefaultFullAccessPolicy", True, False, False),
                ("DefaultFullAccessWithNotificationPolicy", True, False, True),
            )
        ],
    ),
    (
        "Get-ReportSubmissionPolicy",
        [
            {
                "Name": "DefaultReportSubmissionPolicy",
                "EnableReportToMicrosoft": True,
                "EnableThirdPartyAddress": False,
                "ThirdPartyReportAddresses": [],
                "ReportJunkToCustomizedAddress": False,
                "ReportJunkAddresses": [],
                "ReportPhishToCustomizedAddress": False,
                "ReportPhishAddresses": [],
            }
        ],
    ),
    ("Get-ExternalInOutlook", [{"Identity": "7c1f", "Enabled": False, "AllowList": []}]),
    ("Get-ArcConfig", []),
    ("Get-JournalRule", []),
    (
        "Get-RetentionPolicy",
        [
            {
                "Name": "Default MRM Policy",
                "IsDefault": True,
                "RetentionPolicyTagLinks": ["Default 2 year move to archive", "Junk Email"],
            }
        ],
    ),
    (
        "Get-RetentionPolicyTag",
        [
            {
                "Name": "Default 2 year move to archive",
                "Type": "All",
                "AgeLimitForRetention": "730.00:00:00",
                "RetentionAction": "MoveToArchive",
                "RetentionEnabled": True,
            },
            {
                "Name": "Junk Email",
                "Type": "JunkEmail",
                "AgeLimitForRetention": "30.00:00:00",
                "RetentionAction": "DeleteAndAllowRecovery",
                "RetentionEnabled": True,
            },
        ],
    ),
    (
        "Get-SharingPolicy",
        [
            {
                "Name": "Default Sharing Policy",
                "Enabled": True,
                "Default": True,
                "Domains": ["Anonymous:CalendarSharingFreeBusyReviewer", "*:CalendarSharingFreeBusySimple"],
            }
        ],
    ),
    ("Get-OrganizationRelationship", []),
]
_day = (datetime.now(UTC) - timedelta(days=2)).strftime("%Y-%m-%dT00:00:00")
FLOW_DAY = [
    {"Date": _day, "Direction": "Inbound", "EventType": "GoodMail", "MessageCount": 120},
    {"Date": _day, "Direction": "Inbound", "EventType": "EdgeBlockSpam", "MessageCount": 40},
]


def flow_status(rows):
    """Microsoft's daily counts, answered for the dates asked for."""

    def answer(params):
        return [r for r in rows if params["StartDate"][:10] <= r["Date"][:10] <= params["EndDate"][:10]]

    return answer


EXCHANGE = {
    **dict(CLEAN),
    "Get-Mailbox -InactiveMailboxOnly": [],
    "Get-Mailbox -SoftDeletedMailbox": [],
    "Get-MailboxStatistics -Archive": [{"TotalItemSize": "2 GB (2,147,483,648 bytes)", "ItemCount": 900}],
    "Get-DynamicDistributionGroup": [],
    "Get-MailContact": [],
    "Get-MailUser": [],
    "Get-MailFlowStatusReport": flow_status(FLOW_DAY),
    "Get-MailTrafficPolicyReport": [],
}

LIVE_STAND_INS = {
    **{name: {"value": rows} for name, rows in CLEAN},
    "Get-Mailbox(InactiveMailboxOnly,ResultSize)": {"value": []},
    "Get-Mailbox(ResultSize,SoftDeletedMailbox)": {"value": []},
    "Get-MailboxStatistics(Archive,Identity)": {"value": EXCHANGE["Get-MailboxStatistics -Archive"]},
    "Get-DynamicDistributionGroup": {"value": []},
    "Get-MailContact": {"value": []},
    "Get-MailUser": {"value": []},
    "Get-MailFlowStatusReport": {"value": []},
    "Get-MailTrafficPolicyReport": {"value": []},
    "/v1.0/users/{id}/mailboxSettings": {
        "timeZone": "GMT Standard Time",
        "language": {"locale": "en-GB", "displayName": "English (United Kingdom)"},
        "workingHours": {"startTime": "07:15:00.0000000", "daysOfWeek": ["monday"]},
        "automaticRepliesSetting": {
            "status": "disabled",
            "externalAudience": "all",
            "internalReplyMessage": "",
            "externalReplyMessage": "",
        },
    },
    "/beta/reports/getMailboxUsageDetail(period='D30')": {"value": []},
}
