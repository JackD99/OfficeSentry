"""Microsoft's announced dates, and who and what at a client each one affects.

Each ``Deadline`` is a change Microsoft has dated: when, what stops, what to do, the page of Microsoft's that says
so and the day it was last checked, with a ``match`` that finds what it affects in the client's stored data. A match
is one of four things, and "couldn't be checked" is never shown as "nothing affected":

* ``AFFECTED``: something here stops or changes, named in ``rows``.
* ``CHECK``: it applies here, but the last step is one only a person can see.
* ``CLEAR``: looked at, and nothing here is affected.
* ``UNKNOWN``: the data it needs hasn't been read, or the client's licence doesn't give it.

For a client with Azure switched on, the Azure services being retired that it still uses are here too (``in_azure``).
Those come from Azure Advisor, which names what uses each one, not from a page read by hand.

The Microsoft deadlines report draws these. Reads stored snapshots only. When Microsoft moves a date, change it here
with its ``checked`` date; a new release of Windows is dated in ``devices.WINDOWS_RELEASES``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from datetime import date, datetime

from . import azure, azure_facts, clouds, copilot_charges, devices, hybrid, onedrive_limits, phone_codes
from .authmethods import RESET_ONLY, strength
from .coverage import policy_name
from .licences import sku_name
from .snapshot import TenantSnapshot
from .text import counted, day, verb
from .values import as_text

AFFECTED, CHECK, CLEAR, UNKNOWN = "affected", "check", "clear", "unknown"
CHECKED = date(2026, 12, 23)  # the day every page below was last read


@dataclass(frozen=True)
class Affected:
    """One person, app, group or thing a deadline affects."""

    name: str
    kind: str  # "Person", "App"
    why: str


@dataclass(frozen=True)
class Match:
    state: str
    summary: str  # "3 people", what was looked at, or why it couldn't be
    rows: tuple[Affected, ...] = ()
    size: int = 0  # how many are affected, or may be, where they can be counted (change_plan.py adds them up)
    noun: str = ""  # and what they are: "person"


@dataclass(frozen=True)
class Deadline:
    key: str
    title: str
    when: date
    stops: str  # what happens on the date
    action: str  # what to do before it
    source: str  # Microsoft's page
    match: Callable[[TenantSnapshot, datetime], Match]
    said: str = ""  # how Microsoft gives the date, when it isn't a day: "March 2027"
    checked: date = field(default=CHECKED)
    every_cloud: bool = False  # Microsoft gives the date for its government and China clouds too

    @property
    def date_text(self) -> str:
        return self.said or day(self.when.isoformat())

    @property
    def ref(self) -> str:
        """What staff's work on it is kept under. The next Windows release to end is another piece of work."""
        return f"{self.key}:{self.when.isoformat()}" if self.key == "windows" else self.key


def _unknown(why: str) -> Match:
    return Match(UNKNOWN, why)


def _people(rows: list[Affected]) -> str:
    return counted(len(rows), "person", "people")


# -- Groups --------------------------------------------------------------------------------------------------

# ``user.memberOf -any (group.objectId -in ['...'])``, or device.memberOf. Its replacement has the same syntax.
MEMBER_OF = re.compile(r"\b(user|device)\.memberof\b", re.IGNORECASE)
MOVED = "standard"  # dynamicMembershipPriority of a group moved to MemberOf Next (the others are High)


def uses_member_of(rule) -> bool:
    return bool(MEMBER_OF.search(as_text(rule)))


def old_member_of(group: dict) -> bool | None:
    """Whether a group's rule still uses the memberOf preview that stopped on 3 November 2026. None when its rule
    uses memberOf, but whether it was moved to the replacement couldn't be read."""
    if not uses_member_of(group.get("rule")):
        return False
    priority = group.get("rulePriority")
    return priority.lower() != MOVED if isinstance(priority, str) and priority else None


def _member_of(snap: TenantSnapshot, now: datetime) -> Match:
    groups = snap.objects("group_nesting", "group")
    if groups is None:
        return _unknown("Group nesting hasn't been collected yet")
    old, unsure = [], []
    for g in groups:
        verdict = old_member_of(g)
        name = as_text(g.get("displayName")) or g["_id"]
        if verdict:
            old.append(Affected(name, "Dynamic group", "Its rule uses memberOf, and it wasn't moved to MemberOf Next"))
        elif verdict is None:
            unsure.append(
                Affected(name, "Dynamic group", "Its rule uses memberOf. Whether it was moved couldn't be read")
            )
    for u in snap.objects("admin_units", "admin_unit") or []:  # Microsoft doesn't say whether one was moved
        if uses_member_of(u.get("rule")):
            why = "Its rule uses memberOf. Check it was moved to MemberOf Next"
            unsure.append(Affected(as_text(u.get("displayName")) or u["_id"], "Administrative unit", why))
    if old:
        return Match(AFFECTED, counted(len(old), "group"), tuple(old + unsure), len(old), "group")
    if unsure:
        return Match(CHECK, f"{len(unsure):,} to check", tuple(unsure), len(unsure), "group")
    dynamic = sum(bool(g.get("dynamic")) for g in groups)
    return Match(
        CLEAR,
        (f"Looked at {counted(dynamic, 'dynamic group')}: no old rules" if dynamic else "No dynamic groups")
        + ". Access packages aren't checked",
    )


# -- Email ---------------------------------------------------------------------------------------------------

SMTP = "Authenticated SMTP"


def _no_exchange(snap: TenantSnapshot) -> bool:
    status = snap.objects("mailboxes", "exchange_status")
    return bool(status) and not status[0].get("available")


def _organisation(snap: TenantSnapshot) -> dict | None:
    rows = snap.objects("mailboxes", "mail_settings")
    return rows[0] if rows else None


def _smtp_allowed(snap: TenantSnapshot) -> list[Affected] | None:
    """What may send with a password today. Mailboxes that follow an organisation setting that's on are one row."""
    boxes, org = snap.objects("mailboxes", "cas_mailbox"), _organisation(snap)
    if boxes is None or org is None or (not boxes and snap.objects("mailboxes", "mailbox")):
        return None  # each mailbox's own setting is read on its own, and may have failed
    own = sorted(
        as_text(b.get("PrimarySmtpAddress")) or b["_id"]
        for b in boxes
        if b.get("SmtpClientAuthenticationDisabled") is False
    )
    rows = [Affected(name, "Mailbox", "SMTP AUTH is turned on for this mailbox") for name in own]
    follow = sum(b.get("SmtpClientAuthenticationDisabled") is None for b in boxes)
    if org.get("SmtpClientAuthenticationDisabled") is False and follow:
        why = f"SMTP AUTH is on for the organisation, so {counted(follow, 'mailbox', 'mailboxes')} can use it"
        rows.insert(0, Affected("Whole organisation", "Setting", why))
    return rows


def _smtp_auth(snap: TenantSnapshot, now: datetime) -> Match:
    if _no_exchange(snap):
        return Match(CLEAR, "No Exchange Online here")
    status = (snap.objects("legacy_signins", "legacy_signin_status") or [{}])[0]
    read = status.get("available") is True
    used = [
        Affected(
            as_text(s.get("user")) or "Unknown account",
            "Account",
            f"Sent with SMTP AUTH in the last 30 days, last on {day(as_text(s.get('lastSuccess')))}",
        )
        for s in snap.objects("legacy_signins", "legacy_signin") or []
        if read and s.get("client") == SMTP and s.get("succeeded")
    ]
    if used:
        used.sort(key=lambda r: r.name.lower())
        return Match(AFFECTED, f"{counted(len(used), 'account')} sending", tuple(used), len(used), "account")
    allowed = _smtp_allowed(snap)
    if allowed == []:
        return Match(CLEAR, "SMTP AUTH is already off for every mailbox")
    run = snap.runs.get("legacy_signins")
    if read and run["status"] == "succeeded":
        return Match(CLEAR, "Nothing sent with SMTP AUTH in the last 30 days")
    if allowed is None:
        return _unknown("Legacy sign-ins and Mailboxes haven't both been read")
    why = "the sign-in log was only partly read" if read else "that needs the sign-in log (Entra ID P1)"
    return Match(CHECK, f"Allowed here. Whether anything uses it isn't known: {why}", tuple(allowed))


EWS_PERMISSIONS = {"full_access_as_app", "full_access_as_user", "ews.accessasuser.all"}


def _ews(snap: TenantSnapshot, now: datetime) -> Match:
    """Apps that can still use Exchange Web Services. While the setting is on, that's only the ones on Exchange's own
    list (since October 2026); while it's Microsoft's default, any app with the permission."""
    if _no_exchange(snap):
        return Match(CLEAR, "No Exchange Online here")
    org = _organisation(snap)
    if org is None or "EwsEnabled" not in org:
        return _unknown("Whether Exchange Web Services is on hasn't been read. Refresh Mailboxes")
    if org["EwsEnabled"] is False:
        return Match(CLEAR, "Exchange Web Services is already off")
    apps = snap.objects("app_consents", "service_principal")
    if org["EwsEnabled"]:
        allowed = org.get("EwsAllowedAppIDs")
        if not isinstance(allowed, list):
            return _unknown("Exchange didn't say which apps may use Exchange Web Services")
        named = {as_text(a.get("appId")).lower(): as_text(a.get("displayName")) for a in apps or []}
        rows = [Affected(named.get(i) or i, "App", "On Exchange's list of apps allowed to use it") for i in allowed]
        nothing = "Exchange already blocks it for every app"
    elif apps is None:
        return _unknown("Apps and consents hasn't been collected yet")
    else:
        rows = _ews_permitted(snap, {a["_id"]: a for a in apps})
        nothing = "No app has permission to use it"
    if rows:
        rows.sort(key=lambda r: r.name.lower())
        return Match(AFFECTED, counted(len(rows), "app"), tuple(rows), len(rows), "app")
    return Match(CLEAR, nothing)


def _ews_permitted(snap: TenantSnapshot, apps: dict[str, dict]) -> list[Affected]:
    found: dict[str, list[str]] = {}
    for kind, why in (
        ("app_permission", "Has permission to open every mailbox through it"),
        ("delegated_grant", "Has permission to use it for the people who sign in"),
    ):
        for grant in snap.objects("app_consents", kind) or []:
            held = [grant.get("permission"), *(grant.get("scopes") or [])]
            app = apps.get(grant.get("clientId")) or {}
            if app.get("accountEnabled") is False or not any(as_text(p).lower() in EWS_PERMISSIONS for p in held):
                continue
            reasons = found.setdefault(as_text(app.get("displayName")) or str(grant.get("clientId")), [])
            if why not in reasons:
                reasons.append(why)
    return [Affected(name, "App", ". ".join(why)) for name, why in found.items()]


# -- Signing in ----------------------------------------------------------------------------------------------


def _codes(ends: date):
    def match(snap: TenantSnapshot, now: datetime) -> Match:
        found = phone_codes.people(snap)
        if found is None:
            return _unknown("Users and MFA registration haven't both been read")
        rows = [
            Affected(
                as_text(p.user.get("userPrincipalName")) or p.user["_id"],
                "Person",
                f"{p.group}. Only has {', '.join(p.methods)}",
            )
            for p in found
            if p.ends == ends
        ]
        if rows:
            return Match(AFFECTED, _people(rows), tuple(rows), len(rows), "person")
        return Match(CLEAR, "Nobody depends on a text or call")

    return match


def _security_questions(snap: TenantSnapshot, now: datetime) -> Match:
    users = snap.objects("users", "user")
    registered = {r["_id"]: r for r in snap.objects("mfa_registration", "mfa_registration") or []}
    if users is None or not registered:
        return _unknown("Users and MFA registration haven't both been read")
    # Reading people one by one (without Entra ID P1) doesn't return security questions.
    if not any(r.get("source") == "registration_report" for r in registered.values()):
        return _unknown("Needs Microsoft's registration report, which comes with Entra ID P1")
    rows = []
    for u in users:
        reg = registered.get(u["_id"])
        methods = reg.get("methodsRegistered") if reg else None
        if not u.get("accountEnabled") or not isinstance(methods, list):
            continue
        if not any(as_text(m).lower() == "securityquestion" for m in methods):
            continue
        others = [
            label
            for label, tier in strength(reg).methods
            if label != "Security questions" and (tier != RESET_ONLY or label == "Email")
        ]
        why = f"Also has {', '.join(others)}" if others else "Nothing else set up to reset a password with"
        rows.append((bool(others), Affected(as_text(u.get("userPrincipalName")) or u["_id"], "Person", why)))
    if rows:
        ordered = [r for _, r in sorted(rows, key=lambda r: (r[0], r[1].name.lower()))]
        return Match(AFFECTED, _people(ordered), tuple(ordered), len(ordered), "person")
    return Match(CLEAR, "Nobody has security questions set up")


def _custom_controls(snap: TenantSnapshot, now: datetime) -> Match:
    policies = snap.objects("conditional_access", "ca_policy")
    if policies is None:
        return _unknown("Conditional Access hasn't been collected yet")
    states = {"enabled": "On", "enabledForReportingButNotEnforced": "Report-only", "disabled": "Off"}
    rows = []
    for p in policies:
        controls = (p.get("grantControls") or {}).get("customAuthenticationFactors")
        if isinstance(controls, list) and controls:
            state = states.get(p.get("state"), "Unknown state")
            names = ", ".join(str(c) for c in controls)
            rows.append(Affected(policy_name(p), "Conditional Access policy", f"{state}. Uses {names}"))
    if rows:
        rows.sort(key=lambda r: r.name.lower())
        return Match(AFFECTED, counted(len(rows), "policy", "policies"), tuple(rows), len(rows), "sign-in policy")
    if snap.capabilities.get("entra_p1") is False:
        return Match(CLEAR, "No Conditional Access here (it needs Entra ID P1)")
    if not policies:
        return Match(CLEAR, "No Conditional Access policies")
    return Match(CLEAR, f"Looked at {counted(len(policies), 'policy', 'policies')}: no custom controls")


SYNC_APP = "ConnectSyncProvisioning_"  # the app Entra Connect makes for itself: ConnectSyncProvisioning_<server>_...
SYNC_VERSION = "2.6.84.0"


def _connect_sync(snap: TenantSnapshot, now: datetime) -> Match:
    status = hybrid.sync_status(snap)
    if status is None:
        return _unknown("Directory sync hasn't been collected yet")
    if not status.get("enabled"):
        return Match(CLEAR, "Accounts aren't synced from Active Directory")
    apps = snap.objects("app_consents", "application")
    ours = sorted(n for a in apps or [] if (n := as_text(a.get("displayName"))).startswith(SYNC_APP))
    if ours:
        rows = [
            Affected(name, "Sync server's app", f"Signs in as an app already. Check it runs {SYNC_VERSION} or later")
            for name in ours
        ]
    else:
        why = f"Check the server runs {SYNC_VERSION} or later and signs in as an app"
        if apps is not None:
            why += ". No app made by Entra Connect was found, so it may still use a password"
        rows = [Affected("Entra Connect server", "Server", why)]
    return Match(CHECK, "Directory sync is on. Microsoft 365 doesn't say which version", tuple(rows))


# -- Devices and licences ------------------------------------------------------------------------------------


def _computers(snap: TenantSnapshot, now: datetime) -> list[tuple[dict, str]] | None:
    """The Windows computers the Devices report counts (``devices.in_use``), each with its version. None before
    devices are read."""
    found = devices.in_use(snap, now)
    return None if found is None else [(d, as_text(devices.version(d))) for d in found if devices.is_windows(d)]


def _windows(ends: date):
    def match(snap: TenantSnapshot, now: datetime) -> Match:
        found = _computers(snap, now)
        if found is None:
            return _unknown("Devices hasn't been collected yet")
        if not found:
            return Match(CLEAR, "No Windows computers")
        editions = {}
        for r in devices.WINDOWS_RELEASES:
            if ends in (r.pro_end, r.enterprise_end):
                pro, enterprise = r.pro_end == ends, r.enterprise_end == ends
                editions[r.name] = (
                    "every edition" if pro and enterprise else "Home and Pro" if pro else "Enterprise and Education"
                )
        rows = []
        for d, version in found:
            release = devices.windows_support(version, now.date()).release
            if release in editions:
                name = as_text(d.get("deviceName")) or as_text(d.get("displayName")) or d["_id"]
                rows.append(Affected(name, "Computer", f"{release}, whose updates end for {editions[release]}"))
        if rows:
            rows.sort(key=lambda r: (r.why, r.name.lower()))
            return Match(AFFECTED, counted(len(rows), "computer"), tuple(rows), len(rows), "computer")
        return Match(CLEAR, f"Looked at {counted(len(found), 'Windows computer')}: none on these versions")

    return match


# Sold on their own; SharePoint and OneDrive inside a Microsoft 365 plan aren't affected.
STANDALONE = ("SHAREPOINTSTANDARD", "SHAREPOINTENTERPRISE", "WACONEDRIVESTANDARD", "WACONEDRIVEENTERPRISE")


def _standalone_plans(snap: TenantSnapshot, now: datetime) -> Match:
    skus = snap.objects("tenant_profile", "subscribed_sku")
    if skus is None:
        return _unknown("Tenant profile hasn't been collected yet")
    subscriptions = snap.objects("tenant_profile", "company_subscription") or []
    rows = []
    for sku in skus:
        part = sku.get("skuPartNumber")
        if part not in STANDALONE:
            continue
        bought = [s for s in subscriptions if s.get("skuPartNumber") == part and s.get("status") == "Enabled"]
        if not bought and not ((sku.get("prepaidUnits") or {}).get("enabled") or 0):
            continue
        for s in bought or [{}]:
            total = s.get("totalLicenses") or (sku.get("prepaidUnits") or {}).get("enabled")
            size = counted(total, "licence") if isinstance(total, int) else "Licences"
            ends = as_text(s.get("nextLifecycleDateTime"))
            term = f"The current term ends on {day(ends)}" if ends else "When its term ends isn't known"
            rows.append(Affected(sku_name(part), "Subscription", f"{size}. {term}"))
    if rows:
        return Match(AFFECTED, counted(len(rows), "subscription"), tuple(rows), len(rows), "subscription")
    return Match(CLEAR, "None of these plans here")


def _onedrive_limits(snap: TenantSnapshot, now: datetime) -> Match:
    """People whose OneDrive is over the limit it goes back to, or close to it. Those with room to spare lose nothing
    they use, so they're only counted."""
    found = onedrive_limits.shrinking(snap)
    if isinstance(found, str):
        return _unknown(found)
    people, unread = found
    size = onedrive_limits.amount
    sure, unsure = [], []
    for s in people:
        if not (s.over or s.near):
            continue
        room = f"{size(s.used - s.limit)} over" if s.over else "Close to" if s.used < s.limit else "At"
        why = f"{room} the new limit. Stores {size(s.used)}, and the new limit is {size(s.limit)}"
        if not s.sure:
            why += ". Which licence gives them 1 TB now isn't clear, so check it"
        (sure if s.sure else unsure).append(Affected(s.upn, "Person", why))
    also = f"{counted(unread, 'person', 'people')} couldn't be checked: a licence or their storage couldn't be read"
    if sure:
        over = sum(s.over and s.sure for s in people)
        split = [
            f"{n:,} {what}"
            for n, what in ((over, "over the new limit"), (len(sure) - over, "close to the new limit"))
            if n
        ]
        return Match(
            AFFECTED,
            f"{_people(sure)}: {', '.join(split)}"
            + (f". {len(unsure):,} more to check" if unsure else "")
            + (f". {also}" if unread else ""),
            tuple(sure + unsure),
            len(sure),
            "person",
        )
    if unsure:
        said = f"{len(unsure):,} to check" + (f". {also}" if unread else "")
        return Match(CHECK, said, tuple(unsure), len(unsure), "person")
    if unread:
        return _unknown(also)
    if people:
        return Match(CLEAR, f"{counted(len(people), 'OneDrive')} may get smaller, with room to spare in each")
    return Match(CLEAR, "No OneDrive here has more than its plan allows")


def _copilot_charges(snap: TenantSnapshot, now: datetime) -> Match:
    """Clients with Copilot Business. Whether its extra charges are on is something only Microsoft shows, so older
    licences are to check, and ones bought since the change are taken as affected."""
    found = copilot_charges.of(snap)
    if found is None:
        return _unknown("Tenant profile hasn't been collected yet")
    if not found.licences:
        return Match(CLEAR, "No paid Copilot Business licences")
    rows = []
    for x in found.licences:
        when = f"Newest bought on {day(x.bought)}" if x.bought else "When they were bought isn't known"
        rows.append(Affected(x.name, "Licence", f"{counted(x.paid, 'licence')}. {when}"))
    return Match(AFFECTED if found.new else CHECK, found.summary, tuple(rows), found.paid, "licence")


# -- The list ------------------------------------------------------------------------------------------------

ONEDRIVE_LIMITS = "onedrive-limits"
LEARN = "https://learn.microsoft.com/en-us/"

DEADLINES: tuple[Deadline, ...] = (
    Deadline(
        "member-of",
        "Dynamic groups using the memberOf preview",
        date(2026, 11, 3),
        "Microsoft stopped updating these groups. Each keeps the members it had that day, so joiners don't get "
        "access and leavers keep it. The same went for access packages that assign themselves by this rule, which "
        "Office Sentry doesn't read.",
        "Set each group's priority to Standard in Entra, which moves it to MemberOf Next and needs Entra ID "
        "Governance, or write its rule another way.",
        LEARN + "entra/identity/users/groups-dynamic-rule-member-of",
        _member_of,
    ),
    Deadline(
        "standalone-plans",
        "SharePoint and OneDrive plans sold on their own",
        date(2027, 1, 1),
        "Plan 1 and Plan 2 can't be renewed. A current subscription runs to the end of its term, and the plans are "
        "retired in December 2029.",
        "Choose a Microsoft 365 plan that includes SharePoint and OneDrive before the current term ends.",
        LEARN + "partner-center/announcements/2026-january",
        _standalone_plans,
        said="January 2027",
    ),
    Deadline(
        ONEDRIVE_LIMITS,
        "OneDrives given 1 TB by mistake",
        date(2027, 1, 1),
        "Microsoft puts each one back to what the person's plan allows, between 2 GB and 100 GB, by late January. A "
        "OneDrive over its new limit becomes read-only: its files can be opened, downloaded and deleted, but not "
        "changed or added to.",
        "Help each person move or delete files until they're under the new limit, then empty the recycle bin. Or give "
        "them a licence with more storage, or a OneDrive storage pack, which adds to the limit shown here. "
        "The dates are in message centre post MC1567261. Microsoft's page explains what happens over the limit.",
        "https://learn.microsoft.com/sharepoint/site-storage-overquota-enforcement-faq",
        _onedrive_limits,
        said="From early January 2027",
    ),
    Deadline(
        "copilot-charges",
        "Copilot Business extra charges on by default",
        copilot_charges.STARTS,
        "When a partner buys a new Copilot Business subscription, Microsoft switches on pay-as-you-go charges for "
        "features such as Cowork, for the client's older Copilot Business licences too. The standard limit is 4,000 "
        "credits, $40 (US), a person a month. Microsoft hasn't given the day.",
        "Office Sentry can't see what's been spent, or whether the limit was changed. In the client's Microsoft 365 "
        "admin center, open Copilot, then Cost Management, to see both, and lower the limit or turn the charges off. "
        "Tell the client before buying more licences.",
        copilot_charges.ANNOUNCED,
        _copilot_charges,
        said="Between January and March 2027",
        checked=date(2026, 12, 25),
    ),
    Deadline(
        "smtp-auth",
        "Sending email with a password (SMTP AUTH)",
        date(2027, 1, 31),
        "Microsoft starts turning it off by default, a few tenants at a time. Printers, scanners and apps that send "
        "with a username and password stop sending.",
        "Move each one to modern sign-in (OAuth) or another way of sending. If one can't move in time, Microsoft's "
        "diagnostic (aka.ms/SMTPBasicAuthDiag) exempts up to 50 mailboxes until 31 March 2027. Turning SMTP AUTH on "
        "for a mailbox doesn't exempt it.",
        "https://techcommunity.microsoft.com/blog/exchange/"
        "reminder-smtp-auth-basic-authentication-will-be-disabled-by-default-soon/4583078",
        _smtp_auth,
        said="From the end of January 2027",
    ),
    Deadline(
        "text-codes",
        "Text and voice codes for most people",
        phone_codes.MOST,
        "Microsoft stops sending sign-in codes by text and phone call. Anyone with nothing else has to register a "
        "passkey before they can sign in.",
        f"Help each person set up a passkey or the Authenticator app first. {phone_codes.PROVIDER}",
        LEARN + "entra/identity/authentication/concept-sms-voice-retirement",
        _codes(phone_codes.MOST),
    ),
    Deadline(
        "security-questions",
        "Security questions for resetting a password",
        date(2027, 3, 1),
        "People can no longer reset their own password by answering security questions.",
        "Help each person add another method, such as the Authenticator app, before then.",
        LEARN + "entra/identity/authentication/concept-authentication-security-questions",
        _security_questions,
        said="March 2027",
    ),
    Deadline(
        "ews",
        "Exchange Web Services",
        date(2027, 4, 1),
        "Exchange Online turns it off for good, with no exceptions. Apps that read mail, calendars or contacts "
        "through it stop working.",
        "Ask each app's supplier for a version that uses Microsoft Graph.",
        LEARN + "exchange/clients-and-mobile-in-exchange-online/deprecation-of-ews-exchange-online",
        _ews,
        every_cloud=True,
    ),
    Deadline(
        "connect-sync",
        "Older versions of Entra Connect Sync",
        date(2027, 4, 7),
        "Sync from Active Directory stops unless the server is up to date and signs in as an app rather than with a "
        "password.",
        f"Upgrade Entra Connect Sync to {SYNC_VERSION} or later and turn on application-based sign-in. A client that "
        "only uses Cloud Sync has nothing to do.",
        LEARN + "entra/identity/hybrid/connect/reference-connect-version-history",
        _connect_sync,
    ),
    Deadline(
        "custom-controls",
        "Conditional Access custom controls",
        date(2027, 5, 1),
        "Microsoft retires custom controls, which send people to another company's MFA. They can't be added or "
        "edited since September 2026.",
        "Move to external MFA, then take the custom control out of each policy. Microsoft's help page still says "
        "early 2027, so don't leave it to May; its message centre post MC1422061 gives May.",
        LEARN + "entra/identity/conditional-access/how-to-migrate-custom-controls-external-mfa",
        _custom_controls,
        said="May 2027",
    ),
    Deadline(
        "text-codes-later",
        "Text and voice codes for Global Administrators and external users",
        phone_codes.LATER,
        "Microsoft stops sending them sign-in codes by text and phone call.",
        f"Help each person set up a passkey or the Authenticator app first. {phone_codes.PROVIDER}",
        LEARN + "entra/identity/authentication/concept-sms-voice-retirement",
        _codes(phone_codes.LATER),
    ),
)


def windows(today: date) -> Deadline | None:
    """The next day a Windows release stops getting security updates, from ``devices.WINDOWS_RELEASES``."""
    ends = min((d for r in devices.WINDOWS_RELEASES for d in (r.pro_end, r.enterprise_end) if d >= today), default=None)
    if ends is None:
        return None
    names = sorted(
        r.name.removeprefix("Windows 11 ") for r in devices.WINDOWS_RELEASES if ends in (r.pro_end, r.enterprise_end)
    )
    return Deadline(
        "windows",
        f"Windows 11 {' and '.join(names)} updates",
        ends,
        "Computers left on "
        + verb(len(names), "this version", "these versions")
        + " stop getting security updates. Office Sentry can't tell which edition a computer runs, so check whether "
        "it's one that ends.",
        "Update each computer to a newer version of Windows 11 first.",
        LEARN + "windows/release-health/windows11-release-information",
        _windows(ends),
        every_cloud=True,
    )


@dataclass(frozen=True)
class Result:
    deadline: Deadline
    match: Match

    @property
    def state(self) -> str:
        return self.match.state


def azure_read(snap: TenantSnapshot) -> bool | None:
    """Whether Azure Advisor's list was read in every subscription, or None for a client without Azure here."""
    if not azure.shown(snap.conn, snap.tenant):
        return None
    status = next(iter(snap.objects("azure_estate", "azure_status") or []), None)
    return azure_facts.known(status, azure_facts.ADVICE)


def in_azure(snap: TenantSnapshot, now: datetime) -> list[Result]:
    """The Azure services being retired that something at this client uses. One Azure gives no day for isn't dated, so
    it's only in Azure on a page."""
    if azure_read(snap) is None:
        return []
    names = {s.get("_id"): s.get("name") for s in snap.objects("azure_estate", "azure_subscription") or []}
    out = []
    for (retires, service, to_do), on in azure_facts.retiring(
        snap.objects("azure_estate", "azure_advice") or []
    ).items():
        when = devices.parse_day(retires)
        if when is None:
            continue
        rows = []
        for a in on:
            where = names.get(a.get("subscription")) or "a subscription"
            rows.append(Affected(a.get("name") or where, "In Azure", f"Uses it, in {where}"))
        found = Match(AFFECTED, counted(len(rows), "resource"), tuple(rows), len(rows), "resource")
        out.append(Result(azure_deadline(service, when, to_do, now.date(), found), found))
    return out


def azure_deadline(service: str, when: date, to_do: str, read: date, found: Match) -> Deadline:
    """An Azure service's retirement, as Azure Advisor gave it on ``read``."""
    return Deadline(
        f"azure:{service.lower()}:{when.isoformat()}",
        f"{service} in Azure",
        when,
        "Microsoft switches it off, and what uses it stops working or loses support.",
        to_do or "Move to what Microsoft offers instead.",
        LEARN + "azure/advisor/advisor-workbook-service-retirement",
        lambda snap, now: found,
        checked=read,
        every_cloud=True,
    )


URGENT_DAYS, SOON_DAYS = 30, 120


def severity(state: str, days: int) -> str:
    """How pressing a change that is ``AFFECTED`` or ``CHECK`` is, ``days`` before its date."""
    if state == CHECK:
        return "medium" if days <= URGENT_DAYS else "low"
    return "high" if days <= URGENT_DAYS else "medium" if days <= SOON_DAYS else "low"


def check(snap: TenantSnapshot, now: datetime, without: Collection[str] = ()) -> list[Result]:
    """Every deadline with what it means for this client, soonest first, but for those ``without`` names by key."""
    today = now.date()
    elsewhere = clouds.of(snap.tenant).key != clouds.DEFAULT
    found = [d for d in (*DEADLINES, windows(today)) if d is not None and d.key not in without]
    out = []
    for d in sorted(found, key=lambda d: (d.when, d.title)):
        if elsewhere and not d.every_cloud:
            match = _unknown("Microsoft hasn't given a date for this client's cloud")
        else:
            match = d.match(snap, now)
        out.append(Result(d, match))
    return sorted([*out, *in_azure(snap, now)], key=lambda r: (r.deadline.when, r.deadline.title))
