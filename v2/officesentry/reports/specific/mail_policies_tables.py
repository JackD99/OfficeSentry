"""Email settings with a list of their own (``collectors/mail_policies.py``), in words: what webmail and phones may do,
who may forward outside, whom the filter lets past, what people can do with held mail, and what's kept or shared."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from datetime import datetime

from ... import mailprotection as mp
from ...devices import iso_day, parse_ts
from ...mailflow import is_personal_address, size_bytes, tenant_domains
from ...snapshot import TenantSnapshot
from ...values import as_text, to_int
from ..data_reports import DataReport, Section
from ..mail_reports import _no_exchange
from ..quarantine import KIND_NAMES
from ..registry import source
from .mail_tables import BOTH, NO_EXCHANGE, NOT_KNOWN, _Known
from .mailbox_details_tables import Names, days_of, yes

POLICIES = "mail_policies"
EMAIL = ("reports.email",)
NOT_READ = "Email policies haven't been read yet. The next collection reads them."
UNREAD = {
    "failed": "Not known: Exchange didn't answer this last time.",
    "refused": "Not known: Exchange wouldn't let Office Sentry read this here.",
}


class _Policies:
    """What was read of the lists, and what an empty table can say about each."""

    def __init__(self, snap: TenantSnapshot, status: dict):
        self.snap, self.parts, self.cut = snap, status.get("parts") or {}, status.get("cut") or {}

    def rows(self, kind: str) -> list[dict]:
        return self.snap.objects(POLICIES, kind) or [] if self.read(kind) else []

    def read(self, *kinds: str) -> bool:
        return all(self.parts.get(k) == "read" for k in kinds)

    def none(self, kind: str, words: str) -> str:
        return words if self.read(kind) else UNREAD.get(self.parts.get(kind, ""), UNREAD["failed"])

    def intro(self, *kinds: str) -> str:
        cut = [f"{self.cut[k]:,}" for k in kinds if self.cut.get(k)]
        return f"There are {' and '.join(cut)} of these, and only the first are kept." if cut else ""


def _policies(snap: TenantSnapshot, out: DataReport) -> _Policies | None:
    status = (snap.objects(POLICIES, "mail_policies_status") or [None])[0]
    if status is None:
        out.unavailable = NOT_READ
    elif status.get("available") is False or _no_exchange(snap):
        out.unavailable = NO_EXCHANGE
    else:
        return _Policies(snap, status)
    return None


def _items(value) -> list[str]:
    return [as_text(v) for v in mp.text_list(value) if as_text(v)]


# -- Apps that can reach mailboxes -----------------------------------------------------------------

# Application permissions that reach every mailbox unless Exchange holds the app back.
REACHES = {
    "Mail.Read": "Read mail",
    "Mail.ReadBasic.All": "Read who mail is from and to",
    "Mail.ReadBasic": "Read who mail is from and to",
    "Mail.ReadWrite": "Read, change and delete mail",
    "Mail.Send": "Send as anybody",
    "Calendars.Read": "Read calendars",
    "Calendars.ReadBasic.All": "Read who is busy when",
    "Calendars.ReadWrite": "Read and change calendars",
    "Contacts.Read": "Read contacts",
    "Contacts.ReadWrite": "Read and change contacts",
    "MailboxSettings.Read": "Read mailbox settings",
    "MailboxSettings.ReadWrite": "Change mailbox settings",
    "full_access_as_app": "Open every mailbox",
    "EWS.AccessAsUser.All": "Open every mailbox",
    "IMAP.AccessAsApp": "Open mailboxes over IMAP",
    "POP.AccessAsApp": "Open mailboxes over POP",
    "SMTP.SendAsApp": "Send over SMTP",
}


@source(
    "mail-app-limits",
    "Apps that can reach mailboxes, and how far",
    "Each app allowed into mail without anybody signing in, and whether Exchange holds it to certain mailboxes.",
    (POLICIES, "app_consents"),
    needs=("reports.email", "reports.devices"),
)
def mail_app_limits(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (got := _policies(snap, out)) is None:
        return
    if (principals := snap.objects("app_consents", "service_principal")) is None:
        out.unavailable = "Apps haven't been collected yet."
        return
    if not got.read("app_mailbox_scope"):
        out.unavailable = got.none("app_mailbox_scope", "")
        return
    can: dict[str, set[str]] = {}
    for p in snap.objects("app_consents", "app_permission") or []:
        if (name := as_text(p.get("permission"))) in REACHES:
            can.setdefault(as_text(p.get("clientId")), set()).add(REACHES[name])
    by_app = {as_text(p.get("appId")).lower(): p for p in principals if p.get("appId")}
    limits: dict[str, list[dict]] = {}
    for r in got.rows("app_mailbox_scope"):
        limits.setdefault(as_text(r.get("AppId")).lower(), []).append(r)
    table = Section(
        "Apps that can reach mailboxes",
        ["App", "What it can do", "Reaches", "Mailboxes named", "App ID"],
        empty="No app can reach mailboxes by itself.",
        intro="Exchange can also limit an app with a role of its own, which isn't read here. Check there before you "
        "tell anybody an app has the run of every mailbox.",
        optional=("App ID",),
        about=("App",),
    )
    reach = {app for app, p in by_app.items() if p["_id"] in can} | limits.keys()
    for app in sorted(reach, key=lambda a: as_text((by_app.get(a) or {}).get("displayName")).lower()):
        principal = by_app.get(app) or {}
        mine = limits.get(app, [])
        only = any(as_text(r.get("AccessRight")) == "RestrictAccess" for r in mine)
        never = any(as_text(r.get("AccessRight")) == "DenyAccess" for r in mine)
        names = sorted({as_text(r.get("ScopeName")) or as_text(r.get("ScopeIdentity")) for r in mine} - {""})
        does = sorted(can.get(as_text(principal.get("_id")), ()))
        if not does:
            does = NOT_KNOWN if principal.get("permissionsUnread") else "Nothing now"
        table.add(
            [
                as_text(principal.get("displayName")) or "An app that isn't here any more",
                does,
                "Only some mailboxes" if only else "All but some mailboxes" if never else "Every mailbox",
                names or "",
                app,
            ]
        )
    if any(p.get("permissionsUnread") for p in principals):
        out.notes.append("What some apps can do couldn't be read, so an app may be missing here.")
    out.sections = [table]


# -- Mail going out --------------------------------------------------------------------------------

FORWARDS = {"On": "Allowed", "Off": "Blocked", "Automatic": "Blocked"}  # "Automatic" is Microsoft's choice: blocked
WHEN_OVER = {
    "BlockUser": "Stopped until an admin lets them send",
    "BlockUserForToday": "Stopped until tomorrow",
    "Alert": "Nothing, but an alert is raised",
}
USUAL = "Microsoft's usual limit"


@source(
    "mail-outgoing",
    "Limits on mail going out, and who is an exception",
    "How much anybody can send before they're stopped, who may forward outside, and whom Microsoft has stopped.",
    (POLICIES, "mailboxes", "distribution_lists"),
    needs=EMAIL,
)
def mail_outgoing(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (got := _policies(snap, out)) is None:
        return
    policies = snap.objects("mailboxes", "outbound_spam_policy") or []
    rules = {as_text(r.get("HostedOutboundSpamFilterPolicy")): r for r in got.rows("outbound_spam_rule")}
    limits = Section(
        "Limits on outgoing mail",
        ["Policy", "In use", "Forwarding outside", "Outside people an hour", "Colleagues an hour", "People a day"]
        + ["What happens over the limit", "Who is told"],
        empty="The outgoing mail policies haven't been read.",
        about=("Policy",),
    )
    exceptions = Section(
        "Who each outgoing policy is for",
        ["Who", "Kind", "Policy", "Forwarding outside", "In use"],
        empty=got.none("outbound_spam_rule", "Everybody has the default policy, so nobody is an exception."),
        intro=got.intro("outbound_spam_rule"),
        about=("Who", "Policy"),
    )
    for p in sorted(policies, key=lambda p: (not p.get("IsDefault"), as_text(p.get("Name")).lower())):
        name, default = as_text(p.get("Name")), p.get("IsDefault") is True
        rule = rules.get(name)
        if default:
            used = "Yes"
        elif not got.read("outbound_spam_rule"):
            used = NOT_KNOWN
        else:
            used = "Yes" if rule and rule.get("State") == "Enabled" else "No"
        forwards = FORWARDS.get(as_text(p.get("AutoForwardingMode")), NOT_KNOWN)
        numbers = [
            NOT_KNOWN if not isinstance(p.get(f), int) else p[f] or USUAL
            for f in ("RecipientLimitExternalPerHour", "RecipientLimitInternalPerHour", "RecipientLimitPerDay")
        ]
        over = WHEN_OVER.get(as_text(p.get("ActionWhenThresholdReached")), NOT_KNOWN)
        told = _items(p.get("NotifyOutboundSpamRecipients")) if p.get("NotifyOutboundSpam") else []
        limits.add([name, used, forwards, *numbers, over, told or "Nobody by this policy"])
        if rule:
            for field, kind in (("From", "Person"), ("FromMemberOf", "Group"), ("SenderDomainIs", "Domain")):
                for who in _items(rule.get(field)):
                    exceptions.add([who, kind, name, forwards, used])
                for who in _items(rule.get(f"ExceptIf{field}")):
                    exceptions.add([who, f"{kind} left out", name, "The default policy decides", used])
    out.sections = [limits, exceptions, _stopped(snap, got)]


def _stopped(snap: TenantSnapshot, got: _Policies) -> Section:
    table = Section(
        "Stopped from sending",
        ["Who", "Kind", "Since", "Spam in a day", "Mail in a day"],
        empty="Microsoft hasn't stopped anybody from sending."
        if got.read("stopped_sender", "stopped_connector")
        else got.none("stopped_sender" if not got.read("stopped_sender") else "stopped_connector", ""),
        about=("Who",),
    )
    names = {
        as_text(c.get("_id")).lower(): as_text(c.get("Name"))
        for c in snap.objects("mail_protection", "connector") or []
    }
    for kind, field, words in (
        ("stopped_sender", "SenderAddress", "Mailbox"),
        ("stopped_connector", "ConnectorId", "Connector"),
    ):
        for r in got.rows(kind):
            who = as_text(r.get(field))
            # "OutboundSpamLast24Hours=364;OutboundMailLast24Hours=369;...", as Exchange explains itself.
            why = dict(p.split("=", 1) for p in as_text(r.get("Reason")).split(";") if "=" in p)
            counts = [
                int(v) if (v := why.get(f, "").strip()).isdigit() else ""
                for f in ("OutboundSpamLast24Hours", "OutboundMailLast24Hours")
            ]
            table.add([names.get(who.lower(), who), words, iso_day(r.get("CreatedDatetime")) or NOT_KNOWN, *counts])
    return table


# -- Webmail and phones ----------------------------------------------------------------------------

LEVELS = {"Allow": "Lets it in", "Block": "Turns it away", "Quarantine": "Holds it for an admin"}


OLD_WAYS = {"Imap": "IMAP", "Pop": "POP", "Smtp": "SMTP", "Mapi": "MAPI", "Rpc": "RPC"}  # the rest are words


def _users_of(snap: TenantSnapshot, field: str, policies: list[dict]) -> Callable[[dict], object]:
    """How many mailboxes have each policy. One with none named has the default."""
    boxes = snap.objects("mailboxes", "cas_mailbox")
    if boxes is None or not any(field in b for b in boxes):
        return lambda policy: NOT_KNOWN
    default = next((as_text(p.get("Name")) for p in policies if p.get("IsDefault") is True), "")
    count = Counter(as_text(b.get(field)) or default for b in boxes)
    return lambda policy: count[as_text(policy.get("Name"))]


@source(
    "mail-client-policies",
    "What webmail and phones may do",
    "The rules for webmail and for phones that sync mail, how many mailboxes each covers, and what a new phone meets.",
    (POLICIES, "mailboxes"),
    needs=EMAIL,
)
def mail_client_policies(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (got := _policies(snap, out)) is None:
        return
    found = got.rows("webmail_policy")
    using = _users_of(snap, "OwaMailboxPolicy", found)
    webmail = Section(
        "What webmail lets people do",
        ["Policy", "Mailboxes", "Download attachments", "On computers that aren't managed", "Dropbox and others"]
        + ["Personal accounts", "Work offline"],
        empty=got.none("webmail_policy", "There are no webmail policies."),
    )
    for p in found:
        limited = as_text(p.get("ConditionalAccessPolicy"))
        unmanaged = {"Off": "The same", "ReadOnly": "View only", "ReadOnlyPlusAttachmentsBlocked": "No attachments"}
        offline = {"AllComputers": "Yes", "PrivateComputersOnly": "Private computers only", "NoComputers": "No"}
        webmail.add(
            [
                as_text(p.get("Name")),
                using(p),
                yes(p.get("DirectFileAccessOnPrivateComputersEnabled")),
                unmanaged.get(limited, NOT_KNOWN),
                yes(p.get("AdditionalStorageProvidersAvailable")),
                yes(p.get("PersonalAccountsEnabled")),
                offline.get(as_text(p.get("AllowOfflineOn")), NOT_KNOWN),
            ]
        )
    webmail.intro = "What an unmanaged computer gets also needs a Conditional Access policy that asks for it."

    found = got.rows("phone_mail_policy")
    using = _users_of(snap, "ActiveSyncMailboxPolicy", found)
    phones = Section(
        "What a phone needs before mail syncs",
        ["Policy", "Mailboxes", "PIN", "Shortest PIN", "Encryption", "Wrong PINs before a wipe"]
        + ["Locks after", "Phones that can't comply"],
        empty=got.none("phone_mail_policy", "There are no phone policies."),
    )
    for p in found:
        tries = as_text(p.get("MaxPasswordFailedAttempts")) or str(p.get("MaxPasswordFailedAttempts") or "")
        length = p.get("MinPasswordLength")
        phones.add(
            [
                as_text(p.get("Name")),
                using(p),
                {"Yes": "Needed", "No": "Not needed"}.get(yes(p.get("PasswordEnabled")), NOT_KNOWN),
                length if isinstance(length, int) else "",
                {"Yes": "Needed", "No": "Not needed"}.get(yes(p.get("RequireDeviceEncryption")), NOT_KNOWN),
                "" if tries in ("", "Unlimited") else tries,
                _minutes(p.get("MaxInactivityTimeLock")),
                {"Yes": "Let in", "No": "Turned away"}.get(yes(p.get("AllowNonProvisionableDevices")), NOT_KNOWN),
            ]
        )

    new = Section(
        "What happens when a new phone connects",
        ["Phone", "What Exchange does", "Who is told"],
        empty=got.none("phone_mail_default", "Exchange hasn't said what happens."),
        about=("Phone",),
    )
    for p in got.rows("phone_mail_default"):
        level = LEVELS.get(as_text(p.get("DefaultAccessLevel")), NOT_KNOWN)
        new.add(["Any phone without a rule below", level, _items(p.get("AdminMailRecipients")) or "Nobody"])
    for r in got.rows("phone_mail_rule"):
        what = f"{as_text(r.get('QueryString'))} ({_spaced(as_text(r.get('Characteristic')))})"
        new.add([what, LEVELS.get(as_text(r.get("AccessLevel")), NOT_KNOWN), ""])
    if new.rows and not got.read("phone_mail_rule"):
        out.notes.append("The rules for particular phones couldn't be read.")

    old = Section(
        "Old ways to sign in to Exchange",
        ["Policy", "The default", "Ways it still allows"],
        empty=got.none(
            "old_sign_in_policy", "No policy: Microsoft has turned these off for everybody, except sending over SMTP."
        ),
    )
    settings = (snap.objects("mailboxes", "mail_settings") or [{}])[0]
    for p in got.rows("old_sign_in_policy"):
        name = as_text(p.get("Name"))
        allowed = sorted(f.removeprefix("AllowBasicAuth") for f, v in p.items() if f.startswith("Allow") and v is True)
        is_default = NOT_KNOWN
        if "DefaultAuthenticationPolicy" in settings:
            is_default = "Yes" if as_text(settings["DefaultAuthenticationPolicy"]) == name else "No"
        old.add([name, is_default, [OLD_WAYS.get(a, _spaced(a)) for a in allowed] or "None"])
    out.sections = [webmail, phones, new, old]


def _minutes(value) -> str:
    found = re.match(r"(\d\d):(\d\d):\d\d$", as_text(value))
    if not found:
        return "Never" if as_text(value) == "Unlimited" else ""
    n = int(found[1]) * 60 + int(found[2])
    return f"{n} minute{'' if n == 1 else 's'}"


def _spaced(name: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).lower().capitalize()


# -- What gets past the filter ---------------------------------------------------------------------


@source(
    "mail-filter-exceptions",
    "What gets past the email filter",
    "Servers, senders, links and services the filter is told to trust, and who isn't marked as outside.",
    (POLICIES, "mail_protection", "mailboxes"),
    needs=EMAIL,
)
def mail_filter_exceptions(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (got := _policies(snap, out)) is None:
        return
    servers = Section(
        "Servers the filter treats specially",
        ["Address", "Allowed or blocked", "Computers it covers"],
        empty=got.none("connection_filter", "No server is allowed past the filter or blocked by it."),
        about=("Address",),
    )
    for p in got.rows("connection_filter"):
        for field, word in (("IPAllowList", "Allowed"), ("IPBlockList", "Blocked")):
            for ip in _items(p.get(field)):
                servers.add([ip, word, _covers(ip)])
            if p.get(f"{field}Count"):
                servers.intro = f"Only the first {len(_items(p.get(field)))} of {p[f'{field}Count']} are kept."
        if p.get("EnableSafeList") is True:
            servers.add(["Microsoft's list of senders it trusts", "Allowed", ""])

    spoofs = Section(
        "Senders allowed or stopped from using somebody else's address",
        ["Shown as", "Really from", "Whose address", "Allowed or blocked"],
        empty=got.none("spoof_entry", "Nobody is listed."),
        intro=got.intro("spoof_entry"),
        about=("Shown as", "Really from"),
    )
    for r in got.rows("spoof_entry"):
        whose = {"Internal": "The client's own", "External": "Somebody else's"}.get(as_text(r.get("SpoofType")), "")
        action = {"Allow": "Allowed", "Block": "Blocked"}.get(as_text(r.get("Action")), NOT_KNOWN)
        spoofs.add([as_text(r.get("SpoofedUser")), as_text(r.get("SendingInfrastructure")), whose, action])

    parts = mp.parts(snap)
    links = Section(
        "Links that aren't checked",
        ["Link", "Policy"],
        empty={
            "read": "Every link is checked where Safe Links is on.",
            "unlicensed": "Needs Defender for Office 365, which this client doesn't have.",
        }.get(parts.get("safe_links", ""), "Not known: the Safe Links policies haven't been read."),
        about=("Link", "Policy"),
    )
    for p in mp.objects(snap, "protection_policy") if parts.get("safe_links") == "read" else []:
        if p.get("kind") == "safe_links":
            for url in _items(p.get("DoNotRewriteUrls")):
                links.add([url, mp.policy_name(p)])

    label = Section(
        "The External mark in Outlook",
        ["Setting", "Now"],
        empty=got.none("external_label", "Exchange hasn't said whether it's on."),
        about=("Setting",),
    )
    for p in got.rows("external_label"):
        label.add(["Mail from outside is marked External", yes(p.get("Enabled"))])
        for who in _items(p.get("AllowList")):
            label.add([f"{who} isn't marked", "Yes"])

    sealers = Section(
        "Services trusted to change mail on its way",
        ["Service"],
        empty=got.none("trusted_sealer", "No service is trusted to change mail and still pass."),
    )
    for p in got.rows("trusted_sealer"):
        for value in _items(p.get("ArcTrustedSealers")):
            for domain in filter(None, (d.strip() for d in value.split(","))):
                sealers.add([domain])
    out.sections = [servers, spoofs, links, label, sealers]


def _covers(ip: str) -> int | str:
    found = re.search(r"/(\d+)$", ip)
    return 1 if not found else 2 ** (32 - int(found[1])) if ":" not in ip and int(found[1]) <= 32 else ""


# -- What people can do with held mail -------------------------------------------------------------

CAN = {
    "PermissionToRelease": (4, "Release it"),
    "PermissionToRequestRelease": (8, "Ask for it"),
    "PermissionToPreview": (2, "Preview it"),
    "PermissionToDelete": (1, "Delete it"),
    "PermissionToBlockSender": (16, "Block the sender"),
    "PermissionToAllowSender": (32, "Allow the sender"),
}
TAGS = {  # the reason mail is held, by the setting that names what people can do with it
    "anti_spam": {
        "HighConfidencePhishQuarantineTag": ("High confidence phishing", "HighConfidencePhishAction"),
        "PhishQuarantineTag": ("Phishing", "PhishSpamAction"),
        "HighConfidenceSpamQuarantineTag": ("High confidence spam", "HighConfidenceSpamAction"),
        "SpamQuarantineTag": ("Spam", "SpamAction"),
        "BulkQuarantineTag": ("Bulk mail", "BulkSpamAction"),
    },
    "anti_phish": {"SpoofQuarantineTag": ("A faked sender", "AuthenticationFailAction")},
    "anti_malware": {"QuarantineTag": ("Malware", "")},
}

# Microsoft never lets people release these themselves: a policy that says they may only lets them ask.
ONLY_ASK = ("High confidence phishing", "Malware")


def _allowed(policy: dict) -> set[str] | None:
    """What a quarantine policy lets people do. Exchange answers in text, "[PermissionToRelease: True ...]", as fields,
    or as one number with a bit for each."""
    given, number = policy.get("EndUserQuarantinePermissions"), policy.get("EndUserQuarantinePermissionsValue")
    if isinstance(given, dict):
        return {k for k in CAN if given.get(k) is True}
    if found := dict(re.findall(r"(PermissionTo\w+)\W+(True|False)", as_text(given))):
        return {k for k in CAN if found.get(k) == "True"}
    if isinstance(number, int) and not isinstance(number, bool):
        return {k for k, (bit, _) in CAN.items() if number & bit}
    return None


@source(
    "mail-held-rights",
    "What people can do with held mail",
    "Whether staff can release phishing or spam themselves, where a reported message goes, and requests refused.",
    (POLICIES, "mail_protection", "quarantine", "mailboxes"),
    needs=EMAIL,
)
def mail_held_rights(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (got := _policies(snap, out)) is None:
        return
    rules = {as_text(p.get("Name")): p for p in got.rows("quarantine_policy")}
    table = Section(
        "What people can do with held mail",
        ["Held as", "Policy", "Goes to quarantine", "Release it themselves", "Ask for it", "Are told about it"]
        + ["Everything they can do", "Quarantine policy"],
        empty=got.none("quarantine_policy", "Not known: the filter's policies haven't been read with this yet."),
        optional=("Everything they can do", "Quarantine policy"),
        about=("Held as", "Policy"),
    )
    for p in mp.objects(snap, "protection_policy") if rules else []:
        for tag, (reason, action) in TAGS.get(as_text(p.get("kind")), {}).items():
            if not (name := as_text(p.get(tag))):
                continue
            rule = rules.get(name)
            can = _allowed(rule) if rule else None
            if can and reason in ONLY_ASK and "PermissionToRelease" in can:
                can = can - {"PermissionToRelease"} | {"PermissionToRequestRelease"}
            held = "Yes" if not action or as_text(p.get(action)) == "Quarantine" else "No"
            told = yes(rule.get("ESNEnabled")) if rule else NOT_KNOWN
            table.add(
                [
                    reason,
                    mp.policy_name(p),
                    held if not action or p.get(action) else NOT_KNOWN,
                    NOT_KNOWN if can is None else "Yes" if "PermissionToRelease" in can else "No",
                    NOT_KNOWN if can is None else "Yes" if "PermissionToRequestRelease" in can else "No",
                    told,
                    NOT_KNOWN if can is None else [words for k, (_, words) in CAN.items() if k in can] or "Nothing",
                    name,
                ]
            )

    button = Section(
        "What the Report button does",
        ["Setting", "Now"],
        empty=got.none("report_button", "Nobody has set it up, so Microsoft's defaults apply."),
        about=("Setting",),
    )
    for p in got.rows("report_button"):
        other = p.get("EnableThirdPartyAddress") is True
        phish, junk = p.get("ReportPhishToCustomizedAddress"), p.get("ReportJunkToCustomizedAddress")
        button.add(["Which button", "Another company's" if other else "Microsoft's"])
        button.add(["Reports go to Microsoft", yes(p.get("EnableReportToMicrosoft"))])
        to = _items(p.get("ThirdPartyReportAddresses")) if other else []
        to += _items(p.get("ReportPhishAddresses")) if phish and not other else []
        button.add(["Reported phishing also goes to", sorted(set(to)) or "Nobody here"])
        if not other:
            into = _items(p.get("ReportJunkAddresses")) if junk else []
            button.add(["Reported junk also goes to", into or "Nobody here"])

    asked = snap.objects("quarantine", "quarantine_message")
    status = (snap.objects("quarantine", "quarantine_status") or [{}])[0]
    refused = Section(
        "Release requests that were refused",
        ["Asked by", "From", "Held as", "Received", "Policy"],
        empty="Nobody's request was refused in the last 30 days."
        if asked is not None and status.get("available")
        else "Not known: the quarantine couldn't be read.",
        compare=False,
        about=("Asked by", "From", "Received"),
    )
    states = status.get("states") or {}
    denied = [m for m in asked or [] if m.get("state") == "denied"]
    if states.get("denied") and not denied:
        refused.empty = f"{states['denied']} refused. The next collection of Quarantine reads which."
    for m in sorted(denied, key=lambda m: as_text(m.get("received")), reverse=True):
        to = _items(m.get("recipients"))
        why = KIND_NAMES.get(as_text(m.get("kind")), "Other")
        when = iso_day(m.get("received")) or NOT_KNOWN
        refused.add([to or NOT_KNOWN, as_text(m.get("sender")) or NOT_KNOWN, why, when, as_text(m.get("policy"))])
    out.sections = [table, button, refused]


# -- Signing keys ----------------------------------------------------------------------------------

STATES = {
    "Valid": "Working",
    "CnameMissing": "DNS records missing",
    "NoDKIMKeys": "No keys yet",
    "NotSigningDKIMSignatures": "Not signing",
}


@source(
    "mail-signing-keys",
    "The keys that sign each domain's mail",
    "Whether each domain's mail is signed, how strong its key is, and when it was last changed.",
    (POLICIES, "mailboxes"),
    needs=EMAIL,
)
def mail_signing_keys(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (got := _policies(snap, out)) is None:
        return
    if not got.read("dkim_key"):
        out.unavailable = got.none("dkim_key", "")
        return
    table = Section(
        "Signing keys",
        ["Domain", "Signing", "State", "Key in use", "Key size", "Last changed", "Next change"],
        empty="No domain has signing keys.",
        about=("Domain",),
        intro=got.intro("dkim_key"),
    )
    for k in sorted(got.rows("dkim_key"), key=lambda k: as_text(k.get("Domain") or k["_id"])):
        turns = parse_ts(k.get("RotateOnDate"))
        waiting = turns is not None and turns > now
        in_use = as_text(k.get("SelectorBeforeRotateOnDate" if waiting else "SelectorAfterRotateOnDate"))
        size = k.get("Selector2KeySize" if in_use == "selector2" else "Selector1KeySize")
        made = parse_ts(k.get("KeyCreationTime"))
        # While a change is under way the key in use is the one from before, and nobody says when that was made.
        changed = NOT_KNOWN if waiting else (turns or made).date().isoformat() if turns or made else NOT_KNOWN
        state = as_text(k.get("Status"))
        table.add(
            [
                as_text(k.get("Domain")) or k["_id"],
                yes(k.get("Enabled")),
                STATES.get(state, _spaced(state) if state else NOT_KNOWN),
                in_use or NOT_KNOWN,
                size if isinstance(size, int) else NOT_KNOWN,
                changed,
                turns.date().isoformat() if waiting else "Not planned",
            ]
        )
    out.sections = [table]


# -- Copies, tidying and sharing -------------------------------------------------------------------


@source(
    "mail-copies",
    "Copies of mail sent to a journal",
    "Each rule that copies every message somewhere, whose mail it copies, and where to.",
    (POLICIES, "mailboxes"),
    needs=EMAIL,
)
def mail_copies(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (got := _policies(snap, out)) is None:
        return
    domains = tenant_domains(snap)
    table = Section(
        "Journal rules",
        ["Rule", "On", "Whose mail", "Which mail", "Copied to", "Leaves the organisation"],
        empty=got.none("journal_rule", "Nothing copies mail to a journal."),
        intro=got.intro("journal_rule"),
        about=("Rule",),
    )
    for r in got.rows("journal_rule"):
        to = as_text(r.get("JournalEmailAddress"))
        domain = to.rpartition("@")[2].lower()
        scope = {"Global": "All", "Internal": "Between colleagues", "External": "To or from outside"}
        outside = NOT_KNOWN if not domains or not domain else "No" if domain in domains else "Yes"
        which = scope.get(as_text(r.get("Scope")), NOT_KNOWN)
        name = as_text(r.get("Name")) or r["_id"]
        table.add([name, yes(r.get("Enabled")), as_text(r.get("Recipient")) or "Everybody", which, to, outside])
    out.sections = [table]


FOLDERS = {"All": "Everything without a rule of its own", "Personal": "What people choose it for"}
THEN = {
    "MoveToArchive": "Moved to the archive",
    "DeleteAndAllowRecovery": "Deleted, but can be got back for a while",
    "PermanentlyDelete": "Purged",
    "MoveToDeletedItems": "Moved to Deleted Items",
    "MarkAsPastRetentionLimit": "Marked as old, and kept",
}


@source(
    "mail-tidy-policies",
    "What each tidy-up policy does to old mail",
    "When mail moves to the archive or is deleted, by folder, and how many mailboxes follow each policy.",
    (POLICIES, "mailboxes"),
    needs=EMAIL,
)
def mail_tidy_policies(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (got := _policies(snap, out)) is None:
        return
    if not got.read("tidy_policy", "tidy_tag"):
        out.unavailable = got.none("tidy_policy" if not got.read("tidy_policy") else "tidy_tag", "")
        return
    tags = {as_text(t.get("Name")): t for t in got.rows("tidy_tag")}
    boxes = [m for m in _Known(snap).boxes if "RetainDeletedItemsFor" in m]
    using = Counter(as_text(m.get("RetentionPolicy")) for m in boxes)
    table = Section(
        "What happens to old mail",
        ["Policy", "Mailboxes", "Which mail", "After days", "What happens", "On", "Tag"],
        empty="There are no tidy-up policies, so old mail stays where it is.",
        about=("Policy", "Tag"),
    )
    for p in sorted(got.rows("tidy_policy"), key=lambda p: as_text(p.get("Name")).lower()):
        name = as_text(p.get("Name"))
        for link in _items(p.get("RetentionPolicyTagLinks")) or [""]:
            tag = tags.get(link) or {}
            kind, days = as_text(tag.get("Type")), days_of(tag.get("AgeLimitForRetention"))
            table.add(
                [
                    name,
                    using[name] if boxes else NOT_KNOWN,
                    (FOLDERS.get(kind) or _spaced(kind)) if kind else NOT_KNOWN if link else "Nothing",
                    days if days is not None else "Never" if tag else "",
                    THEN.get(as_text(tag.get("RetentionAction")), NOT_KNOWN if link else "Nothing"),
                    yes(tag.get("RetentionEnabled")) if tag else "",
                    link,
                ]
            )
    out.sections = [table]


DETAIL = {
    "CalendarSharingFreeBusySimple": "Only when they're busy",
    "CalendarSharingFreeBusyDetail": "When they're busy, with subjects and places",
    "CalendarSharingFreeBusyReviewer": "Everything in the calendar",
    "ContactsSharing": "Contacts",
    "AvailabilityOnly": "Only when they're busy",
    "LimitedDetails": "When they're busy, with subjects and places",
    "None": "Nothing",
}


@source(
    "mail-sharing",
    "Calendars shared outside",
    "How much of their calendar people may show to outsiders, and which organisations can see when they're free.",
    (POLICIES, "mailboxes"),
    needs=EMAIL,
)
def mail_sharing(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if (got := _policies(snap, out)) is None:
        return
    policies = got.rows("sharing_policy")
    default = next((as_text(p.get("Name")) for p in policies if p.get("Default") is True), "")
    boxes = [m for m in _Known(snap).boxes if "RetainDeletedItemsFor" in m]
    using = Counter(as_text(m.get("SharingPolicy")) or default for m in boxes)
    table = Section(
        "What people may share from their calendar",
        ["Policy", "On", "Mailboxes", "With whom", "How much"],
        empty=got.none("sharing_policy", "There is no sharing policy, so nobody can share outside."),
        about=("Policy", "With whom"),
    )
    for p in policies:
        name = as_text(p.get("Name"))
        for item in _items(p.get("Domains")) or [":None"]:
            whom, _, what = item.partition(":")
            who = {"Anonymous": "Anybody with the link", "*": "Any other organisation", "": "Nobody"}.get(whom, whom)
            much = [DETAIL.get(w.strip(), _spaced(w.strip())) for w in what.split(",")]
            table.add([name, yes(p.get("Enabled")), using[name] if boxes else NOT_KNOWN, who, much])
    links = Section(
        "Organisations that can see when people are free",
        ["Organisation", "Domains", "On", "How much they see", "Of whom", "Sees mail tips"],
        empty=got.none("organisation_link", "No other organisation is linked."),
        about=("Organisation",),
    )
    for r in got.rows("organisation_link"):
        sees = r.get("FreeBusyAccessEnabled")
        much = DETAIL.get(as_text(r.get("FreeBusyAccessLevel")), NOT_KNOWN) if sees else "Nothing"
        links.add(
            [
                as_text(r.get("Name")),
                _items(r.get("DomainNames")) or "",
                yes(r.get("Enabled")),
                much,
                as_text(r.get("FreeBusyAccessScope")) or ("Everybody" if sees else "Nobody"),
                yes(r.get("MailTipsAccessEnabled")),
            ]
        )
    out.sections = [table, links]


# -- Settings for the whole organisation -----------------------------------------------------------

# (field, what it is, what's recommended, why). What's recommended is None for a choice with no right answer.
SAFETY = (
    ("RejectDirectSend", "Refuse mail that claims to be from here but isn't signed in", True,
     "Anybody can send as a colleague without a password while this is off. Move scanners to a connector first."),
    ("AllowLegacyTLSClients", "Let old programs send with TLS 1.0 and 1.1", False,
     "Old encryption can be read by somebody in between."),
    ("OAuth2ClientProfileEnabled", "Modern sign-in for Outlook", True, "MFA can't protect Outlook without it."),
    ("MailTipsExternalRecipientsTipsEnabled", "Warn people who are writing to somebody outside", True,
     "It stops mail going to the wrong person."),
    ("ActivityBasedAuthenticationTimeoutEnabled", "Sign out of webmail when it's left alone", True,
     "Somebody else can sit down at an open mailbox."),
    ("AuditDisabled", "Mailbox auditing turned off for everybody", False,
     "Without it nobody can tell what an intruder read."),
)  # fmt: skip
CHOICES = (
    ("MaxSendSize", "Largest message anybody can send", "A mailbox can have a limit of its own."),
    ("MaxReceiveSize", "Largest message anybody can receive", "A mailbox can have a limit of its own."),
    ("MessageRecallEnabled", "People can recall a message", "Works for colleagues, not for people outside."),
    ("SendFromAliasEnabled", "People can send from their extra addresses", "Off, replies come from the main address."),
    ("FocusedInboxOn", "Focused Inbox to start with", "Each person can change it."),
    ("ShortenEventScopeDefault", "Meetings end early or start late", "Each person can change it."),
    ("AutoExpandingArchiveEnabled", "Archives grow by themselves", "Off, an archive stops at its limit."),
    ("CustomerLockboxEnabled", "Microsoft asks before its engineers open anything", "Needs Microsoft 365 E5."),
)


@source(
    "mail-settings-all",
    "Settings for all mail",
    "The organisation-wide settings, which are weaker than they should be, and how mail to each domain is handled.",
    ("mailboxes",),
    needs=EMAIL,
)
def mail_settings_all(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if _no_exchange(snap):
        out.unavailable = NO_EXCHANGE
        return
    settings = (snap.objects("mailboxes", "mail_settings") or [None])[0]
    if settings is None or not any(field in settings for field in ("RejectDirectSend", *(c[0] for c in CHOICES))):
        out.unavailable = "These settings haven't been read yet. The next collection of Mailboxes reads them."
        return
    safety = Section(
        "Security settings",
        ["Setting", "Now", "Recommended", "To review", "Why"],
        about=("Setting",),
        empty="Exchange hasn't said how these are set.",
    )
    for field, what, wanted, why in SAFETY:
        value = settings.get(field)
        review = NOT_KNOWN if not isinstance(value, bool) else "No" if value is wanted else "Yes"
        safety.add([what, yes(value), "Yes" if wanted else "No", review, why], "medium" if review == "Yes" else None)
    choices = Section(
        "Limits and features",
        ["Setting", "Now", "What to know"],
        about=("Setting",),
        empty="Exchange hasn't said how these are set.",
    )
    for field, what, why in CHOICES:
        value = settings.get(field)
        if field.startswith("Max"):
            size = size_bytes(value)
            said = f"{size // 1024**2} MB" if size else "No limit here" if value == "Unlimited" else NOT_KNOWN
        elif field == "ShortenEventScopeDefault":
            said = {"None": "No", "EndEarly": "End early", "StartLate": "Start late"}.get(as_text(value), NOT_KNOWN)
        else:
            # Exchange gives no value for one nobody has touched, which leaves Microsoft's default.
            said = "Not set: Microsoft's default" if value is None and field in settings else yes(value)
        choices.add([what, said, why])

    domains = Section(
        "Mail to outside domains",
        ["Domain", "Out-of-office replies", "Automatic replies", "Automatic forwarding", "Delivery receipts"]
        + ["Failure notices", "Outlook's own format"],
        about=("Domain",),
        empty="The settings for outside domains haven't been read.",
    )
    oof = {"External": "The outside one", "None": "Never sent", "InternalLegacy": "The inside one"}
    oof |= {"ExternalLegacy": "The outside one"}
    for d in snap.objects("mailboxes", "remote_domain") or []:
        name = as_text(d.get("DomainName"))
        tnef = d.get("TNEFEnabled")
        domains.add(
            [
                "Every other domain" if name == "*" else name,
                oof.get(as_text(d.get("AllowedOOFType")), NOT_KNOWN),
                *(
                    yes(d.get(f))
                    for f in ("AutoReplyEnabled", "AutoForwardEnabled", "DeliveryReportEnabled", "NDREnabled")
                ),
                "Each person decides" if tnef is None and "TNEFEnabled" in d else yes(tnef),
            ]
        )
    out.sections = [safety, choices, domains]


# -- 90 days of mail -------------------------------------------------------------------------------

ENDED = {
    "GoodMail": "Delivered",
    "EdgeBlockSpam": "Turned away at the door",
    "SpamDetections": "Caught as spam",
    "EmailPhish": "Caught as phishing",
    "EmailMalware": "Caught as malware",
    "TransportRules": "Stopped by a mail flow rule",
}
WAYS = {"Inbound": "Coming in", "Outbound": "Going out", "IntraOrg": "Between colleagues"}


@source(
    "mail-history",
    "Ninety days of mail, and what each rule did",
    "How all mail ended up each day, by Microsoft's count, and how often each mail flow rule was used.",
    ("mail_flow", "mail_protection", "mailboxes"),
    needs=EMAIL,
    dated=False,
)
def mail_history(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if _no_exchange(snap):
        out.unavailable = NO_EXCHANGE
        return
    status = (snap.objects("mail_flow", "mail_history_status") or [None])[0]
    if status is None:
        out.unavailable = "Microsoft's daily counts haven't been read yet. The next collection reads them."
        return
    read = status.get("read") or {}
    unread = "Not known: Microsoft didn't give these counts last time."
    found = snap.objects("mail_flow", "mail_flow_day") or [] if read.get("mail_flow_day") else []
    days = Section(
        "Mail each day",
        ["Date", "Coming in", "Going out", "Between colleagues", "Stopped", "Stopped out of all"],
        empty="Microsoft counted no mail." if read.get("mail_flow_day") else unread,
        compare=False,
        about=(),
    )
    totals: Counter = Counter()
    for d in sorted(found, key=lambda d: as_text(d.get("day")), reverse=True):
        way, stopped, total = Counter(), 0, 0
        for direction, event, n in d.get("counts") or []:
            n = to_int(n)
            totals[(direction, event)] += n
            way[direction] += n
            total += n
            stopped += n if event != "GoodMail" else 0
        share = f"{round(100 * stopped / total)}%" if total else ""
        days.add([d.get("day"), way["Inbound"], way["Outbound"], way["IntraOrg"], stopped, share])
    ends = Section(
        "How mail ended up",
        ["What happened", "Which mail", "Messages"],
        empty=days.empty,
        compare=False,
        about=(),
    )
    for (direction, event), n in totals.most_common():
        ends.add([ENDED.get(event, _spaced(event)), WAYS.get(direction, NOT_KNOWN), n])
    out.sections = [days, ends, _rule_use(snap, bool(read.get("mail_rule_hit_day")), status, unread)]


def _rule_use(snap: TenantSnapshot, read: bool, status: dict, unread: str) -> Section:
    table = Section(
        "How often each mail flow rule is used",
        ["Rule", "On", "Used", "Messages in 90 days", "Messages in 30 days", "Last used"],
        about=("Rule",),
        drifts=("Messages in 90 days", "Messages in 30 days", "Last used"),
    )
    rules = snap.objects("mail_protection", "transport_rule")
    if not read or rules is None:
        table.empty = unread if not read else "Mail flow rules haven't been read yet."
        return table
    table.empty = "There are no mail flow rules."
    if status.get("cut"):
        table.intro = "This client has more counts than Office Sentry keeps, so older ones may be missing."
    hits: dict[str, Counter] = {}
    for h in snap.objects("mail_flow", "mail_rule_hit_day") or []:
        hits.setdefault(as_text(h.get("rule")), Counter())[as_text(h.get("day"))] += to_int(h.get("messages"))
    read_at = parse_ts(snap.runs["mail_flow"]["finished_at"])
    for r in sorted(rules, key=lambda r: as_text(r.get("Name")).lower()):
        mine = hits.get(as_text(r.get("Name")), Counter())
        used = [d for d, n in mine.items() if n]
        recent = sum(n for d, n in mine.items() if (when := parse_ts(d)) and (read_at - when).days <= 30)
        on = {"Enabled": "Yes", "Disabled": "No"}.get(as_text(r.get("State")), NOT_KNOWN)
        # A count that was cut short can't say a rule was never used.
        ever = "Yes" if used else NOT_KNOWN if status.get("cut") else "No"
        table.add([as_text(r.get("Name")), on, ever, mine.total(), recent, max(used, default="Never")])
    return table


# -- Lists and the address book --------------------------------------------------------------------


@source(
    "list-writers",
    "Who can write to each distribution list",
    "Whose mail each list takes, who approves it, and whose needs no approval.",
    ("distribution_lists", "mailboxes", "users"),
    needs=BOTH,
)
def list_writers(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    lists = snap.objects("distribution_lists", "distribution_list")
    if _no_exchange(snap):
        out.unavailable = NO_EXCHANGE
        return
    if lists is None or lists and not any("OtherAddresses" in g for g in lists):
        out.unavailable = "Who can write to each list hasn't been read yet. The next collection reads it."
        return
    names = Names(_Known(snap))
    table = Section(
        "Who can write to each list",
        ["List", "Address", "Mail from outside", "Limited to some people", "Only from", "Never from"]
        + ["Waits for approval", "Approvers", "Approvers who can't sign in", "Needs no approval from"],
        empty="No distribution lists.",
        optional=("Address", "Only from", "Never from", "Approvers", "Approvers who can't sign in")
        + ("Needs no approval from",),
        about=("List", "Address"),
    )
    for g in sorted(lists, key=lambda g: as_text(g.get("DisplayName")).lower()):
        only, never = g.get("AcceptMessagesOnlyFromSendersOrMembers"), g.get("RejectMessagesFromSendersOrMembers")
        closed, moderated = g.get("RequireSenderAuthenticationEnabled"), g.get("ModerationEnabled") is True
        # With nobody named, a list's owners approve.
        by = g.get("ModeratedBy") or g.get("ManagedBy")
        table.add(
            [
                as_text(g.get("DisplayName")) or as_text(g.get("Name")),
                as_text(g.get("PrimarySmtpAddress")),
                NOT_KNOWN if not isinstance(closed, bool) else "Refused" if closed else "Accepted",
                "Yes" if only or never else "No",
                names.labels(only),
                names.labels(never),
                "Yes" if moderated else "No",
                names.labels(by) or NOT_KNOWN if moderated else "",
                names.left(by) if moderated else "",
                names.labels(g.get("BypassModerationFromSendersOrMembers")) if moderated else "",
            ]
        )
    out.sections = [table]


@source(
    "address-book",
    "Dynamic lists, outside contacts and room lists",
    "What else is in the address book: lists that fill themselves, people outside, and rooms by building.",
    ("distribution_lists", "mailboxes", "users"),
    needs=BOTH,
    dated=False,
)
def address_book(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if _no_exchange(snap):
        out.unavailable = NO_EXCHANGE
        return
    status = (snap.objects("distribution_lists", "address_book_status") or [None])[0]
    if status is None:
        out.unavailable = "The address book hasn't been read yet. The next collection of Distribution lists reads it."
        return
    read, cut = status.get("read") or {}, status.get("cut") or {}
    known = _Known(snap)
    names = Names(known)

    def table(kind: str, title: str, columns: list[str], none: str, **more) -> Section:
        section = Section(title, columns, **more)
        section.empty = none if read.get(kind) else "Not known: Exchange didn't give this list last time."
        if cut.get(kind):
            section.intro = f"The first of {cut[kind]:,}: the rest aren't kept."
        return section

    dynamic = table(
        "dynamic_list",
        "Lists that fill themselves",
        ["List", "Address", "Who is on it", "Mail from outside", "Owner", "Hidden", "The rule"],
        "No list fills itself.",
        about=("List", "Address"),
        optional=("Hidden", "The rule"),
    )
    for g in snap.objects("distribution_lists", "dynamic_list") or []:
        closed = g.get("RequireSenderAuthenticationEnabled")
        dynamic.add(
            [
                as_text(g.get("DisplayName")),
                as_text(g.get("PrimarySmtpAddress")),
                _who_is_on(g),
                NOT_KNOWN if not isinstance(closed, bool) else "Refused" if closed else "Accepted",
                names.labels(g.get("ManagedBy")) or "Nobody",
                yes(g.get("HiddenFromAddressListsEnabled")),
                as_text(g.get("RecipientFilter")),
            ]
        )

    guests = {
        as_text(u.get("mail")).lower(): u
        for u in known.users.values()
        if u.get("mail") and as_text(u.get("userType")).lower() == "guest"
    }
    on_lists: dict[str, list[str]] = {}
    for g in snap.objects("distribution_lists", "distribution_list") or []:
        for m in g.get("members") or []:
            on_lists.setdefault(as_text(m.get("address")).lower(), []).append(as_text(g.get("DisplayName")))
    contacts = table(
        "mail_contact",
        "Outside contacts",
        ["Contact", "Address", "Domain", "Personal address", "Also a guest", "On lists", "Added", "Hidden"],
        "There are no outside contacts in the address book.",
        about=("Contact", "Address"),
        optional=("Hidden", "Domain"),
    )
    for c in snap.objects("distribution_lists", "mail_contact") or []:
        address = as_text(c.get("ExternalEmailAddress"))
        contacts.add(
            [
                as_text(c.get("DisplayName")) or address,
                address,
                address.rpartition("@")[2],
                "Yes" if is_personal_address(address) else "No",
                ("Yes" if address in guests else "No") if snap.has("users") else NOT_KNOWN,
                sorted(on_lists.get(address, [])) or "",
                iso_day(c.get("WhenCreatedUTC")) or NOT_KNOWN,
                yes(c.get("HiddenFromAddressListsEnabled")),
            ]
        )

    rooms = table(
        "room_list",
        "Rooms and their lists",
        ["Room", "Address", "Room lists"],
        "There are no meeting rooms.",
        about=("Room", "Address"),
    )
    lists = snap.objects("distribution_lists", "room_list") or []
    within: dict[str, list[str]] = {}
    for g in lists:
        for r in g.get("rooms") or []:
            within.setdefault(as_text(r.get("address")).lower(), []).append(as_text(g.get("name")))
    whole = all(g.get("rooms") is not None for g in lists) and not cut.get("room_list")
    for m in known.boxes:
        if m.get("RecipientTypeDetails") == "RoomMailbox":
            address = as_text(m.get("PrimarySmtpAddress"))
            found = sorted(within.get(address.lower(), []))
            rooms.add([as_text(m.get("DisplayName")) or address, address, found or ("None" if whole else NOT_KNOWN)])
    out.sections = [dynamic, contacts, rooms]


ON_IT = {
    "AllRecipients": "Everybody",
    "MailboxUsers": "People with a mailbox",
    "MailUsers": "People with an outside address",
    "MailContacts": "Outside contacts",
    "MailGroups": "Lists",
    "Resources": "Rooms and equipment",
}


def _who_is_on(g: dict) -> list[str] | str:
    """A dynamic list's rule in words, or that it's one somebody wrote themselves."""
    kinds = [w for part in _items(g.get("IncludedRecipients")) for k, w in ON_IT.items() if k in part.split(", ")]
    where = [
        f"{word} is {' or '.join(values)}"
        for field, word in (
            ("ConditionalDepartment", "department"),
            ("ConditionalCompany", "company"),
            ("ConditionalStateOrProvince", "county or state"),
        )
        if (values := _items(g.get(field)))
    ]
    if not kinds:
        return "Whoever matches the rule"
    said = " and ".join(kinds)
    return f"{said} whose {' and '.join(where)}" if where else said
