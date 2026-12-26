"""Exchange Online: mailboxes, forwarding, delegated access and org mail settings.

Uses the read-only Exchange admin API (see ``officesentry/exchange.py``).
"""

from __future__ import annotations

from .. import store
from ..exchange import ExchangeAccessDenied, ExchangeError
from ..mailprotection import text_list
from ..text import plain_text, plural
from . import mailbox_window
from .base import Collector, RunContext, register

MAILBOX_FIELDS = (
    "ExternalDirectoryObjectId",
    "Guid",
    "UserPrincipalName",
    "PrimarySmtpAddress",
    "DisplayName",
    "RecipientTypeDetails",
    "ForwardingSmtpAddress",
    "ForwardingAddress",
    "DeliverToMailboxAndForward",
    "GrantSendOnBehalfTo",
    "HiddenFromAddressListsEnabled",
    "AuditEnabled",
    "WhenMailboxCreated",
    "Name",
    "Alias",
    "ArchiveStatus",
    "LitigationHoldEnabled",
    "InPlaceHolds",  # retention policies and eDiscovery holds on the mailbox (mail_compliance)
    "IssueWarningQuota",
    "ProhibitSendQuota",
    "ProhibitSendReceiveQuota",
    # What it may send and receive, and who may write to it.
    "MaxSendSize",
    "MaxReceiveSize",
    "RecipientLimits",
    "RequireSenderAuthenticationEnabled",
    "AcceptMessagesOnlyFromSendersOrMembers",
    "RejectMessagesFromSendersOrMembers",
)
# Kept only when Exchange says something (``_extras``): off, "none" and empty are left out, so an ordinary mailbox
# stays small. ``NEW_FIELDS`` marks a mailbox these were read for: one without it was stored by an earlier version.
NEW_FIELDS = "RetainDeletedItemsFor"
EXTRA_FIELDS = (
    NEW_FIELDS,
    "AutoExpandingArchiveEnabled",
    # Whether the mailbox keeps a copy of what others send as it, or on its behalf.
    "MessageCopyForSentAsEnabled",
    "MessageCopyForSendOnBehalfEnabled",
    "ModerationEnabled",
    "ModeratedBy",
    # Legal hold, and what stops a mailbox being deleted after one ends.
    "LitigationHoldDate",
    "LitigationHoldOwner",
    "LitigationHoldDuration",
    "DelayHoldApplied",
    "DelayReleaseHoldApplied",
    "ComplianceTagHoldApplied",
    # Tidying: the policy that moves and deletes old mail, and whether it's paused.
    "SingleItemRecoveryEnabled",
    "RetentionPolicy",
    "RetentionHoldEnabled",
    "StartDateForRetentionHold",
    "EndDateForRetentionHold",
    "ElcProcessingDisabled",
    "AuditLogAgeLimit",
    "SharingPolicy",
)
ON_BY_DEFAULT = {"SingleItemRecoveryEnabled"}  # the one switch worth storing when it's off
CUSTOM_FIELDS = range(1, 16)
AUDITED = ("Owner", "Delegate", "Admin")
ADDRESSES_KEPT = 200  # Exchange allows a mailbox 400
NAMES_KEPT = 200  # approvers of one mailbox
TIP_LIMIT = 300  # characters of the note shown to people writing to a mailbox
# Per-mailbox client access: which old protocols and SMTP AUTH each mailbox allows.
CAS_FIELDS = (
    "ExternalDirectoryObjectId",
    "Guid",
    "PrimarySmtpAddress",
    "SmtpClientAuthenticationDisabled",
    "PopEnabled",
    "ImapEnabled",
    "ActiveSyncEnabled",
    "EwsEnabled",
    "MAPIEnabled",
    "OWAEnabled",
    "OwaMailboxPolicy",
    "ActiveSyncMailboxPolicy",
)
OUTBOUND_FIELDS = (
    "Name",
    "AutoForwardingMode",
    "IsDefault",
    "RecipientLimitExternalPerHour",
    "RecipientLimitInternalPerHour",
    "RecipientLimitPerDay",
    "ActionWhenThresholdReached",
    "NotifyOutboundSpam",
    "NotifyOutboundSpamRecipients",
)
REMOTE_FIELDS = (
    "Name",
    "DomainName",
    "AutoForwardEnabled",
    "AllowedOOFType",
    "AutoReplyEnabled",
    "DeliveryReportEnabled",
    "NDREnabled",
    "TNEFEnabled",
)
# Settings for the whole organisation, from Get-OrganizationConfig and Get-TransportConfig. A setting Exchange gave
# no value for is kept as None, and one it never mentioned isn't kept: neither is the same as off.
ORG_FIELDS = (
    "RejectDirectSend",
    "CustomerLockboxEnabled",
    "OAuth2ClientProfileEnabled",
    "MailTipsExternalRecipientsTipsEnabled",
    "ActivityBasedAuthenticationTimeoutEnabled",
    "ActivityBasedAuthenticationTimeoutInterval",
    "MessageRecallEnabled",
    "SendFromAliasEnabled",
    "FocusedInboxOn",
    "ShortenEventScopeDefault",
    "AutoExpandingArchiveEnabled",
    "DefaultAuthenticationPolicy",
)
TRANSPORT_FIELDS = ("AllowLegacyTLSClients", "MaxSendSize", "MaxReceiveSize")
# Mailboxes that were deleted: those that can still be brought back, and those a hold keeps for the record.
GONE_FIELDS = (
    "DisplayName",
    "PrimarySmtpAddress",
    "RecipientTypeDetails",
    "WhenMailboxCreated",
    "WhenSoftDeleted",
    "LitigationHoldEnabled",
    "InPlaceHolds",
    "ComplianceTagHoldApplied",
    "DelayHoldApplied",
)
GONE_KEPT = 2000  # of each kind, the newest first
DELETED_ACCOUNT = "S-1-5-21-"  # how Exchange names somebody whose account no longer exists
SELF = "NT AUTHORITY\\SELF"
# Built-in Exchange objects whose permissions aren't people's access: the Discovery Search
# mailbox, the role group that owns it, and the per-plan "ExchangeOnline*" objects
# that grant Send As to NULL SID.
SYSTEM_MAILBOX_TYPES = {
    "DiscoveryMailbox",
    "ArbitrationMailbox",
    "AuditLogMailbox",
    "MonitoringMailbox",
    "AuxAuditLogMailbox",
    "SupervisoryReviewPolicyMailbox",
}
SYSTEM_TRUSTEES = {"NULL SID", "Discovery Management", "NT AUTHORITY\\SYSTEM", "NT AUTHORITY\\NETWORK SERVICE"}


def is_system_entry(identity: str | None, trustee: str | None) -> bool:
    trustee = trustee or ""
    return (
        trustee in SYSTEM_TRUSTEES
        or trustee.startswith("S-1-5-")
        or (identity or "").startswith(("ExchangeOnline", "DiscoverySearchMailbox"))
    )


def _pick(row: dict, fields) -> dict:
    return {f: row.get(f) for f in fields}


def _said(row: dict, fields) -> dict:
    """The fields Exchange's answer has, whatever their value."""
    return {f: row[f] for f in fields if f in row}


def _extras(m: dict) -> dict:
    """What's kept of a mailbox beyond ``MAILBOX_FIELDS``: only what's set. Never what's in a custom field, or the
    words of a retention comment: only that there is something."""
    out = {}
    for f in EXTRA_FIELDS:
        value = m.get(f)
        if value is False and f in ON_BY_DEFAULT:
            out[f] = False
        elif value not in (None, "", False, []) and not (f == "LitigationHoldDuration" and value == "Unlimited"):
            out[f] = value[:NAMES_KEPT] if isinstance(value, list) else value
    out[NEW_FIELDS] = m.get(NEW_FIELDS)
    main = str(m.get("PrimarySmtpAddress") or "").lower()
    others = sorted(
        {a for a in addresses(m.get("EmailAddresses")) if a != main and not a.endswith(".mail.onmicrosoft.com")}
    )
    if others:
        out["OtherAddresses"] = others[:ADDRESSES_KEPT]
    if tip := plain_text(m.get("MailTip"), TIP_LIMIT):
        out["MailTip"] = tip
    if used := [n for n in CUSTOM_FIELDS if m.get(f"CustomAttribute{n}") not in (None, "")]:
        out["CustomFieldsUsed"] = used
    if m.get("RetentionComment"):
        out["RetentionCommentGiven"] = True
    default = m.get("DefaultAuditSet")
    if isinstance(default, list):  # what's recorded, kept only where it isn't Microsoft's own list
        chosen = {who: sorted(text_list(m.get(f"Audit{who}"))) for who in AUDITED if who not in default}
        if chosen:
            out["AuditChosen"] = chosen
    return out


def addresses(value) -> list[str]:
    """The email addresses in Exchange's EmailAddresses ("SMTP:" the main one, "smtp:" the others), in lower case:
    not the X.500, SIP and SharePoint ones beside them."""
    found = [a.partition(":") for a in value if isinstance(a, str)] if isinstance(value, list) else []
    return [address.strip().lower() for kind, _, address in found if kind.lower() == "smtp" and address.strip()]


def is_deleted_account(trustee: str | None) -> bool:
    return (trustee or "").startswith(DELETED_ACCOUNT)


def _mailbox_id(m: dict) -> str:
    return m.get("ExternalDirectoryObjectId") or m.get("Guid") or m.get("PrimarySmtpAddress") or "?"


@register
class Mailboxes(Collector):
    key = "mailboxes"
    title = "Mailboxes"
    description = "Mailboxes, forwarding, delegated access and organisation mail settings (needs Global Reader)."
    permissions = ("Exchange.ManageAsApp",)
    needs = ("exchange",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("exchange") is False:
            ctx.log("Tenant has no Exchange Online licence; nothing to collect")
            ctx.objects("exchange_status", [("status", {"available": False})])
            return
        exo = ctx.exchange
        domains = exo.invoke("Get-AcceptedDomain")
        ctx.objects(
            "accepted_domain",
            [
                (
                    d.get("DomainName", "?").lower(),
                    {
                        "DomainName": (d.get("DomainName") or "").lower(),
                        "DomainType": d.get("DomainType"),
                        "Default": d.get("Default"),
                    },
                )
                for d in domains
            ],
        )

        mailboxes = exo.invoke("Get-Mailbox", {"ResultSize": "Unlimited"})
        rows = []
        for m in mailboxes:
            row = _pick(m, MAILBOX_FIELDS)
            row |= _extras(m)
            row["GrantSendOnBehalfTo"] = list(row["GrantSendOnBehalfTo"] or [])
            row["ForwardingRecipient"] = None
            if row["ForwardingAddress"]:
                row["ForwardingRecipient"] = self._recipient(ctx, row["ForwardingAddress"])
            rows.append((_mailbox_id(m), row))
        ctx.objects("mailbox", rows)

        given = exo.invoke("Get-RecipientPermission", {"ResultSize": "Unlimited"})
        left = [
            (
                f"send|{p.get('Identity')}|{p.get('Trustee')}",
                {"mailbox": p.get("Identity"), "account": p.get("Trustee"), "rights": text_list(p.get("AccessRights"))},
            )
            for p in given
            if is_deleted_account(p.get("Trustee")) and not p.get("IsInherited")
        ]
        self._full_access(ctx, [r for _, r in rows], left)
        send_as = [
            p
            for p in given
            if p.get("Trustee") != SELF
            and not p.get("IsInherited")
            and not is_system_entry(p.get("Identity"), p.get("Trustee"))
        ]
        ctx.objects(
            "send_as",
            [
                (
                    f"{p.get('Identity')}|{p.get('Trustee')}",
                    {
                        "Identity": p.get("Identity"),
                        "Trustee": p.get("Trustee"),
                        "AccessRights": p.get("AccessRights") or [],
                    },
                )
                for p in send_as
            ],
        )

        self._client_access(ctx)
        self._gone(ctx)

        org = (exo.invoke("Get-OrganizationConfig") or [{}])[0]
        transport = (exo.invoke("Get-TransportConfig") or [{}])[0]
        ctx.objects(
            "mail_settings",
            [
                (
                    "org",
                    {
                        "AuditDisabled": org.get("AuditDisabled"),
                        # Retention policies for every mailbox; None when Exchange didn't say.
                        "InPlaceHolds": org.get("InPlaceHolds") if isinstance(org.get("InPlaceHolds"), list) else None,
                        "SmtpClientAuthenticationDisabled": transport.get("SmtpClientAuthenticationDisabled"),
                        "UnifiedAuditLogIngestionEnabled": self._audit_log(ctx),
                        **self._web_services(ctx, org),
                        **_said(org, ORG_FIELDS),
                        **_said(transport, TRANSPORT_FIELDS),
                    },
                )
            ],
        )
        ctx.objects(
            "outbound_spam_policy",
            [
                (p.get("Name", "?"), _pick(p, OUTBOUND_FIELDS[:3]) | _said(p, OUTBOUND_FIELDS))
                for p in exo.invoke("Get-HostedOutboundSpamFilterPolicy")
            ],
        )
        ctx.objects(
            "remote_domain",
            [
                (d.get("Name", "?"), _pick(d, REMOTE_FIELDS[:3]) | _said(d, REMOTE_FIELDS))
                for d in exo.invoke("Get-RemoteDomain")
            ],
        )

        data = [r for _, r in rows]
        ctx.metric("mailboxes.total", len(data))
        ctx.metric("mailboxes.shared", sum(r["RecipientTypeDetails"] == "SharedMailbox" for r in data))
        ctx.metric(
            "mailboxes.forwarding", sum(bool(r["ForwardingSmtpAddress"] or r["ForwardingAddress"]) for r in data)
        )

    @staticmethod
    def _web_services(ctx: RunContext, org: dict) -> dict:
        """Whether Exchange Web Services is on (None: Microsoft's default), and the apps allowed to use it while
        it is (None: not readable). Exchange only gives that list when asked for it by name."""
        if "EwsEnabled" not in org:
            return {}
        enabled = org["EwsEnabled"] if isinstance(org["EwsEnabled"], bool) else None
        out = {"EwsEnabled": enabled}
        if enabled:
            try:
                answer = ctx.exchange.invoke("Get-OrganizationConfig", {"RetrieveEwsOperationAccessPolicy": True})
            except ExchangeError as exc:
                ctx.log(f"The apps allowed to use Exchange Web Services weren't readable: {exc.message}")
                return out | {"EwsAllowedAppIDs": None}
            if not answer or "EwsAllowedAppIDs" not in answer[0]:  # not said, which isn't the same as no apps
                return out | {"EwsAllowedAppIDs": None}
            ids = answer[0]["EwsAllowedAppIDs"]
            parts = ids if isinstance(ids, list) else str(ids or "").split(",")
            out["EwsAllowedAppIDs"] = sorted({str(i).strip().lower() for i in parts if str(i).strip()})
        return out

    @staticmethod
    def _audit_log(ctx: RunContext) -> bool | None:
        """Whether the Microsoft 365 (unified) audit log is on, or None when Exchange wouldn't say. Only Exchange
        Online PowerShell reports it truly (Security & Compliance PowerShell always says False). Not knowing
        doesn't make the run partial: the check and the onboarding tracker say it's not known."""
        try:
            config = (ctx.exchange.invoke("Get-AdminAuditLogConfig") or [{}])[0]
        except ExchangeError as exc:
            ctx.log(f"Could not read whether the Microsoft 365 audit log is on: {exc.message}", "warning")
            return None
        value = config.get("UnifiedAuditLogIngestionEnabled")
        return value if isinstance(value, bool) else None

    @staticmethod
    def _gone(ctx: RunContext) -> None:
        """Deleted mailboxes that can still be brought back (Exchange keeps them 30 days), and inactive ones: a
        leaver's mail that a hold keeps without a licence. Each list is stored only when it was read."""
        read, cut, kept = {}, {}, {}
        for kind, switch in (("inactive_mailbox", "InactiveMailboxOnly"), ("deleted_mailbox", "SoftDeletedMailbox")):
            try:
                found = ctx.exchange.invoke("Get-Mailbox", {switch: True, "ResultSize": "Unlimited"})
            except ExchangeError as exc:  # a refusal included: the mailboxes in use have been read by now
                read[kind] = False
                ctx.log(f"The {kind.replace('_', ' ')} list wasn't readable: {exc.message}", "warning")
                continue
            read[kind] = True
            rows = {}
            for m in found:
                # ``ExchangeGuid`` first: an address or an account can have had more than one mailbox.
                key = str(m.get("ExchangeGuid") or m.get("Guid") or m.get("PrimarySmtpAddress") or "?")
                if m.get("RecipientTypeDetails") in SYSTEM_MAILBOX_TYPES:
                    continue
                # Exchange counts inactive mailboxes among the deleted ones, but they don't run out in 30 days.
                if kind == "deleted_mailbox" and (m.get("IsInactiveMailbox") is True or key in kept):
                    continue
                rows[key] = _pick(m, GONE_FIELDS)
            newest = sorted(rows.items(), key=lambda r: str(r[1].get("WhenSoftDeleted") or ""), reverse=True)
            cut[kind] = len(newest) if len(newest) > GONE_KEPT else 0
            if kind == "inactive_mailbox":
                kept = rows
            ctx.objects(kind, newest[:GONE_KEPT])
        ctx.objects("gone_mailbox_status", [("status", {"read": read, "cut": cut})])

    @staticmethod
    def _client_access(ctx: RunContext) -> None:
        try:
            cas = ctx.exchange.invoke("Get-CASMailbox", {"ResultSize": "Unlimited"})
        except ExchangeAccessDenied:
            raise
        except ExchangeError as exc:
            ctx.warn(f"Could not read mailbox protocol settings: {exc.message}")
            return
        ctx.objects(
            "cas_mailbox", [(_mailbox_id(c), _pick(c, CAS_FIELDS)) for c in cas if c.get("ExternalDirectoryObjectId")]
        )  # system mailboxes have none

    @staticmethod
    def _recipient(ctx: RunContext, identity: str) -> dict | None:
        try:
            found = ctx.exchange.invoke("Get-Recipient", {"Identity": identity})
        except ExchangeAccessDenied:
            raise
        except ExchangeError as exc:
            ctx.log(f"Could not resolve forwarding recipient {identity}: {exc.message}", "warning")
            return None
        if not found:
            return None
        r = found[0]
        return {
            "PrimarySmtpAddress": r.get("PrimarySmtpAddress"),
            "RecipientType": r.get("RecipientType"),
            "ExternalEmailAddress": r.get("ExternalEmailAddress"),
        }

    def _full_access(self, ctx: RunContext, mailboxes: list[dict], left: list[tuple[str, dict]]) -> None:
        """Who can open each mailbox. ``left``: Send As held by deleted accounts, stored with the same accounts'
        access to mailboxes as a kind of their own, so no count of who has access includes them."""
        mailboxes = [m for m in mailboxes if m.get("RecipientTypeDetails") not in SYSTEM_MAILBOX_TYPES]
        window = mailbox_window.plan(ctx, self.key, "mailbox_permission", mailboxes, _mailbox_id, "mailbox permissions")
        rows, failed = [], 0
        unread: set[str] = set()
        for m in window.mailboxes:
            ident = m.get("Guid") or m.get("PrimarySmtpAddress")
            try:
                perms = ctx.exchange.invoke("Get-MailboxPermission", {"Identity": ident})
            except ExchangeAccessDenied:
                raise
            except ExchangeError:
                failed += 1
                unread.add(_mailbox_id(m))
                continue
            held: dict[str, dict] = {}
            for p in perms:
                user = p.get("User") or ""
                if is_deleted_account(user) and not p.get("IsInherited") and not p.get("Deny"):
                    left.append(
                        (
                            f"open|{_mailbox_id(m)}|{user}",
                            {
                                "mailboxId": _mailbox_id(m),
                                "mailbox": m.get("PrimarySmtpAddress"),
                                "account": user,
                                "rights": text_list(p.get("AccessRights")),
                            },
                        )
                    )
                if user == SELF or p.get("IsInherited") or p.get("Deny") or is_system_entry(None, user):
                    continue
                given = text_list(p.get("AccessRights"))
                if (same := held.get(user)) is not None:  # Exchange can answer with a line for each right
                    same["AccessRights"] += [r for r in given if r not in same["AccessRights"]]
                    continue
                held[user] = {
                    "mailboxId": _mailbox_id(m),
                    "mailbox": m.get("PrimarySmtpAddress"),
                    "mailboxType": m.get("RecipientTypeDetails"),
                    "User": user,
                    "AccessRights": given,
                }
            rows += [(f"{_mailbox_id(m)}|{user}", row) for user, row in held.items()]
        if failed:
            kept = window.keep_unread(ctx, unread)
            ctx.warn(f"Could not read permissions on {plural(failed, 'mailbox')}" + mailbox_window.kept_note(kept))
        ctx.objects("mailbox_permission", rows + window.carried)
        checked = {_mailbox_id(m) for m in window.mailboxes} - unread
        left += self._left_before(ctx, {_mailbox_id(m) for m in mailboxes} - checked)
        ctx.objects("mailbox_permission_deleted", list(dict(left).items()))
        window.save(ctx)

    def _left_before(self, ctx: RunContext, mailboxes: set[str]) -> list[tuple[str, dict]]:
        """The last run's entries of deleted accounts for ``mailboxes``, which weren't read this time."""
        previous = store.latest_run(ctx.conn, ctx.tenant["id"], self.key) if mailboxes else None
        return [
            (r["_id"], {k: v for k, v in r.items() if k not in ("_id", "_kind")})
            for r in (store.run_objects(ctx.conn, previous["id"], "mailbox_permission_deleted") if previous else [])
            if r.get("mailboxId") in mailboxes
        ]
