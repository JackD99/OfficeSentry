"""Email settings that live in small lists of their own: what webmail and phones are allowed, how long mail is kept,
who may forward it outside, what people can do with held mail, and whom Microsoft has stopped from sending.

One read-only ``Get-`` command for each (``PARTS``), read on its own: one that fails or that Exchange refuses is
stored as such in ``mail_policies_status`` and the others still show, so a list nobody could read is never taken
for an empty one. Only the fields named here are kept. Each list has a limit, and the status says which were cut.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..exchange import ExchangeAccessDenied, ExchangeError
from .base import Collector, RunContext, register

READ, FAILED, REFUSED = "read", "failed", "refused"
# What Exchange answers Get-ApplicationAccessPolicy with in a client that has none: it looks for everything under the
# client's own unit ("...DC=COM\*") and says that it can't find that. Microsoft documents no answer for it. A moderator
# of theirs got the same one in a tenant without a policy, and whoever asked got a list once they had made a policy:
# learn.microsoft.com/answers/a/1249681. Anything else that isn't found, such as a named object, is still a failure.
NONE_THERE = re.compile(
    r"\|Microsoft\.Exchange\.Configuration\.Tasks\.ManagementObjectNotFoundException\|.*\bobject '"
    r"OU=[^',]+,OU=Microsoft Exchange Hosted Organizations,DC=[^'\\]+\\\*'",
    re.IGNORECASE,
)
LIMIT = 500  # rows kept of a list, unless it says otherwise
ITEMS = 200  # items kept of a setting that is itself a list
TEXT = 300  # characters kept of a setting that is text


@dataclass(frozen=True)
class Part:
    """``kind`` is what the rows are stored as and ``key`` the fields that name one, the first that's filled in."""

    kind: str
    cmdlet: str
    fields: tuple[str, ...]
    key: tuple[str, ...] = ("Name",)
    limit: int = LIMIT
    none_there: bool = False  # Exchange answers with an error when a client has none (``NONE_THERE``)


_SCOPE = ("From", "FromMemberOf", "SenderDomainIs")
_BASIC = (
    "ActiveSync",
    "Autodiscover",
    "Imap",
    "Mapi",
    "OfflineAddressBook",
    "OutlookService",
    "Pop",
    "Powershell",
    "ReportingWebServices",
    "Rpc",
    "Smtp",
    "WebServices",
)
PARTS = (
    Part(
        "app_mailbox_scope",
        "Get-ApplicationAccessPolicy",
        ("AppId", "AccessRight", "ScopeName", "ScopeIdentity", "Description"),
        ("Identity",),
        none_there=True,
    ),
    Part(
        "outbound_spam_rule",
        "Get-HostedOutboundSpamFilterRule",
        (
            "Name",
            "HostedOutboundSpamFilterPolicy",
            "State",
            "Priority",
            *_SCOPE,
            *(f"ExceptIf{f}" for f in _SCOPE),
        ),
    ),
    Part(
        "webmail_policy",
        "Get-OwaMailboxPolicy",
        (
            "Name",
            "IsDefault",
            "DirectFileAccessOnPublicComputersEnabled",
            "DirectFileAccessOnPrivateComputersEnabled",
            "ConditionalAccessPolicy",
            "AdditionalStorageProvidersAvailable",
            "PersonalAccountsEnabled",
            "AdditionalAccountsEnabled",
            "AllowOfflineOn",
        ),
    ),
    Part(
        "phone_mail_policy",
        "Get-MobileDeviceMailboxPolicy",
        (
            "Name",
            "IsDefault",
            "PasswordEnabled",
            "MinPasswordLength",
            "AlphanumericPasswordRequired",
            "AllowSimplePassword",
            "MaxInactivityTimeLock",
            "MaxPasswordFailedAttempts",
            "RequireDeviceEncryption",
            "AllowNonProvisionableDevices",
        ),
    ),
    Part(
        "old_sign_in_policy",
        "Get-AuthenticationPolicy",
        ("Name", *(f"AllowBasicAuth{f}" for f in _BASIC)),
    ),
    Part(
        "phone_mail_default",
        "Get-ActiveSyncOrganizationSettings",
        ("DefaultAccessLevel", "AdminMailRecipients"),
        ("Name", "Identity"),
    ),
    Part(
        "phone_mail_rule",
        "Get-ActiveSyncDeviceAccessRule",
        ("Name", "QueryString", "Characteristic", "AccessLevel"),
        ("Identity", "Name"),
    ),
    # When signing keys were made and which one is in use: never the keys, public ones included.
    Part(
        "dkim_key",
        "Get-DkimSigningConfig",
        (
            "Domain",
            "Enabled",
            "Status",
            "Selector1KeySize",
            "Selector2KeySize",
            "KeyCreationTime",
            "RotateOnDate",
            "SelectorBeforeRotateOnDate",
            "SelectorAfterRotateOnDate",
        ),
        ("Domain", "Name"),
        1000,
    ),
    Part(
        "stopped_sender",
        "Get-BlockedSenderAddress",
        ("SenderAddress", "Reason", "CreatedDatetime", "ChangedDatetime"),
        ("SenderAddress",),
    ),
    Part(
        "stopped_connector",
        "Get-BlockedConnector",
        ("ConnectorId", "Reason", "CreatedDatetime", "ChangedDatetime"),
        ("ConnectorId",),
    ),
    Part(
        "connection_filter",
        "Get-HostedConnectionFilterPolicy",
        ("Name", "IsDefault", "IPAllowList", "IPBlockList", "EnableSafeList"),
    ),
    Part(
        "spoof_entry",
        "Get-TenantAllowBlockListSpoofItems",
        ("SpoofedUser", "SendingInfrastructure", "SpoofType", "Action"),
        ("Identity",),
        1024,
    ),
    Part(
        "quarantine_policy",
        "Get-QuarantinePolicy",
        ("Name", "EndUserQuarantinePermissions", "EndUserQuarantinePermissionsValue", "ESNEnabled"),
    ),
    Part(
        "report_button",
        "Get-ReportSubmissionPolicy",
        (
            "EnableReportToMicrosoft",
            "EnableThirdPartyAddress",
            "ThirdPartyReportAddresses",
            "ReportJunkToCustomizedAddress",
            "ReportJunkAddresses",
            "ReportPhishToCustomizedAddress",
            "ReportPhishAddresses",
        ),
        ("Name", "Identity"),
    ),
    Part("external_label", "Get-ExternalInOutlook", ("Enabled", "AllowList"), ("Identity",)),
    Part("trusted_sealer", "Get-ArcConfig", ("ArcTrustedSealers",), ("Name", "Identity")),
    Part(
        "journal_rule",
        "Get-JournalRule",
        ("Name", "Enabled", "Scope", "Recipient", "JournalEmailAddress"),
        ("Name", "Identity"),
    ),
    Part("tidy_policy", "Get-RetentionPolicy", ("Name", "IsDefault", "RetentionPolicyTagLinks")),
    Part(
        "tidy_tag",
        "Get-RetentionPolicyTag",
        ("Name", "Type", "AgeLimitForRetention", "RetentionAction", "RetentionEnabled"),
    ),
    Part("sharing_policy", "Get-SharingPolicy", ("Name", "Enabled", "Default", "Domains")),
    Part(
        "organisation_link",
        "Get-OrganizationRelationship",
        (
            "Name",
            "Enabled",
            "DomainNames",
            "FreeBusyAccessEnabled",
            "FreeBusyAccessLevel",
            "FreeBusyAccessScope",
            "MailTipsAccessEnabled",
            "MailTipsAccessLevel",
            "MailboxMoveEnabled",
        ),
    ),
)
KINDS = tuple(p.kind for p in PARTS)
STATUS = "mail_policies_status"


def _value(value):
    if isinstance(value, list):
        return [_value(v) for v in value[:ITEMS]]
    return value[:TEXT] if isinstance(value, str) else value


def _rows(part: Part, found: list[dict]) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for n, item in enumerate(found):
        key = next((str(item[k]) for k in part.key if item.get(k) not in (None, "")), str(n))
        row = {f: _value(item[f]) for f in part.fields if item.get(f) is not None}
        for f in part.fields:
            if isinstance(item.get(f), list) and len(item[f]) > ITEMS:
                row[f"{f}Count"] = len(item[f])
        rows[key if key not in rows else f"{key}#{n}"] = row
    return rows


@register
class MailPolicies(Collector):
    key = "mail_policies"
    title = "Email policies and limits"
    description = (
        "What webmail and phones are allowed to do with mail, how long mail is kept, who may forward it outside, "
        "what people can do with held mail, and accounts Microsoft has stopped from sending (needs Global Reader)."
    )
    permissions = ("Exchange.ManageAsApp",)
    needs = ("exchange",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("exchange") is False:
            ctx.log("Tenant has no Exchange Online licence; nothing to collect")
            ctx.objects(STATUS, [("status", {"available": False, "parts": {}, "cut": {}})])
            return
        parts, cut, refused, answered = {}, {}, None, False
        for part in PARTS:
            try:
                rows = _rows(part, ctx.exchange.invoke(part.cmdlet))
            except ExchangeAccessDenied as exc:
                # One command can be outside what Global Reader may ask, and asking again tomorrow won't change it, so
                # that's no warning: the reports say it couldn't be read.
                parts[part.kind], refused = REFUSED, exc
                ctx.log(f"Exchange refused {part.cmdlet}: {exc.message}")
                continue
            except ExchangeError as exc:
                if not (part.none_there and NONE_THERE.search(exc.message)):
                    parts[part.kind] = FAILED
                    ctx.warn(f"Couldn't read {part.cmdlet}: {exc.message}")
                    continue
                rows = {}
            parts[part.kind], answered = READ, True
            if len(rows) > part.limit:
                cut[part.kind] = len(rows)
            ctx.objects(part.kind, list(rows.items())[: part.limit])
        if refused is not None and not answered:
            raise refused  # Exchange answers this app nothing: the role or the consent is missing
        ctx.objects(STATUS, [("status", {"available": True, "parts": parts, "cut": cut})])
