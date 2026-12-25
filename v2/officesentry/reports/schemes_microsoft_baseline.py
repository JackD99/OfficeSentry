"""Microsoft's own recommended security settings, Baseline Security Mode, compared with each client.

The list, its four areas and its order are Microsoft's, as its page stood on 25 December 2026 (``SOURCE_URL``); the
wording is ours. 46 settings: ``baseline_readings`` judges 16 from what's collected, and ``UNREAD`` lists the other 30
with why Office Sentry can't read them and where to look. Together they must stay the whole of Microsoft's list, so
that a setting nobody checked is never taken for one that's met (``tests/test_microsoft_baseline.py`` counts them).

Microsoft lists MFA for enrolling a device twice, under Authentication and Room devices. It's here once.
"""

from __future__ import annotations

from . import baseline_readings as read
from .schemes import FAIL, PARTLY, PASS, UNKNOWN, Control, NotRead, Scheme, Theme, register

KEY = "microsoft-baseline"
READ_ON = "25 December 2026"
SOURCE_URL = "https://learn.microsoft.com/microsoft-365/baseline-security-mode/baseline-security-mode-settings"

ADMIN_CENTRE = "Microsoft 365 admin centre, Settings, Org settings, Baseline security mode"
OFFICE_WHERE = f"{ADMIN_CENTRE}, or the policies at config.office.com"
OFFICE = "This is a policy inside the Office apps, which Microsoft doesn't give to a reporting tool."
SHAREPOINT = "Microsoft only gives this through SharePoint's own admin tools, which Office Sentry doesn't use."
TEAMS = "Microsoft only gives this through the Teams admin tools, which Office Sentry doesn't use."
CONDITIONAL_ACCESS = "Conditional Access in the Microsoft Entra admin centre"

AUTHENTICATION = Theme(
    "authentication",
    "Authentication",
    "How people, admins and apps sign in, and the old ways in that are turned off.",
    (
        Control(
            "admin_phishing_resistant",
            "",
            "Admins sign in with something that can't be phished",
            "Admin centres only open with a passkey, a security key, Windows Hello or a certificate.",
            reads=read.phishing_resistant_admins,
            report="auth-methods",
            scope="Covers the 14 admin roles Microsoft names, including people who can switch one on when needed. "
            "Other roles aren't counted.",
            fix="Give each admin a passkey or security key, then require phishing-resistant MFA for admin roles in "
            f"{CONDITIONAL_ACCESS}. Leave one emergency account out.",
        ),
        Control(
            "legacy_auth",
            "",
            "Old sign-ins are blocked",
            "Sign-ins that can't ask for MFA, such as old mail apps, are blocked for every account.",
            reads=read.legacy_sign_ins,
            report="legacy-auth",
            scope="Accounts that can't sign in at all aren't counted.",
            fix=f"Block legacy authentication for all users in {CONDITIONAL_ACCESS}, once anything still using it is "
            "moved.",
        ),
        Control(
            "app_passwords",
            "",
            "Apps can't be given new passwords",
            "Apps can't be given new passwords or shared keys, and use a certificate or managed identity instead.",
            reads=read.app_passwords,
            report="apps",
            scope="Passwords apps already have keep working. This doesn't say they've been replaced.",
            fix="Move apps to certificates or managed identities, then block new passwords in the app management "
            "policies in the Microsoft Entra admin centre.",
        ),
        Control(
            "user_consent",
            "",
            "People can only approve safe apps for themselves",
            "People can approve only Microsoft 365 certified apps and the client's own, for low-risk access.",
            reads=read.user_consent,
            report="apps",
            scope="Access people have already approved stays until somebody removes it.",
            fix="Limit user consent in the Microsoft Entra admin centre, under Enterprise applications, Consent and "
            "permissions, and turn on admin consent requests so people can ask.",
        ),
        Control(
            "multi_tenant_apps",
            "",
            "New apps name the organisations that can use them",
            "A new app can't be open to every organisation without a list of the ones allowed.",
            reads=read.multi_tenant_apps,
            report="apps",
            scope="Apps that are already open to every organisation aren't affected.",
            fix="Turn on the restriction for multi-tenant apps in the app management policies in the Microsoft Entra "
            "admin centre.",
        ),
        Control(
            "sharepoint_legacy_auth",
            "",
            "Old apps can't sign in to SharePoint and OneDrive",
            "Apps signing in to SharePoint and OneDrive the old way (IDCRL) are blocked.",
            reads=read.sharepoint_old_sign_ins,
            report="tenant-settings",
            scope="Office Sentry can't see which apps still sign in this way.",
            fix="Turn off apps that don't use modern authentication in the SharePoint admin centre, under Access "
            "control.",
        ),
        Control(
            "ews_off",
            "",
            "Exchange Web Services is off",
            "The older way for apps to read mail, calendars and contacts is off for the whole organisation.",
            reads=read.exchange_web_services,
            report="microsoft-deadlines",
            scope="Microsoft can turn it off for single mailboxes too, which isn't counted here.",
            fix="Move each app that uses it to Microsoft Graph, then turn Exchange Web Services off for the "
            "organisation.",
        ),
        Control(
            "intune_mfa",
            "",
            "Intune admins always need MFA",
            "Everyone who can administer Intune is asked for MFA every time they sign in to it.",
            reads=read.intune_mfa,
            report="conditional-access",
            scope="Covers Global Administrators, Intune Administrators and holders of Intune's own roles.",
            fix=f"Require MFA for all users and all apps in {CONDITIONAL_ACCESS}, or at least for Intune admins.",
        ),
        Control(
            "intune_second_admin",
            "",
            "A second admin approves risky Intune changes",
            "Wiping or deleting a device, changing roles, scripts and apps needs another admin to approve it.",
            reads=read.second_admin,
            report="intune-admins",
            scope="Shows which kinds of change need approval, not whether the approvers look before they approve.",
            fix="Add access policies in the Intune admin centre, under Tenant administration, Multi Admin Approval.",
        ),
        Control(
            "intune_compliant_device",
            "",
            "Intune only opens on a compliant device",
            "Admins can administer Intune only from a device that meets the client's compliance policies.",
            reads=read.intune_compliant_device,
            report="devices",
            scope="A device counts as compliant when it meets the client's own policies, however strict those are.",
            fix=f"Require a compliant device for Intune admins in {CONDITIONAL_ACCESS}, once each has one.",
        ),
        Control(
            "enrolment_mfa",
            "",
            "Enrolling a device needs MFA",
            "People are asked for MFA to enrol a device in Intune. Microsoft lists this under Room devices too.",
            reads=read.enrolment_mfa,
            report="conditional-access",
            scope="Devices enrolled before this was on aren't checked again.",
            fix=f"Require MFA for the Microsoft Intune Enrollment app in {CONDITIONAL_ACCESS}.",
        ),
        Control(
            "power_platform_mfa",
            "",
            "Power Platform admins need MFA",
            "Everyone who can administer Power Platform is asked for MFA.",
            reads=read.power_platform_mfa,
            report="conditional-access",
            scope="Covers Global, Power Platform and Dynamics 365 Administrators. Roles inside one Power Platform "
            "environment aren't read.",
            fix=f"Require MFA for these admin roles on all apps in {CONDITIONAL_ACCESS}.",
        ),
    ),
)

APPLICATIONS = Theme(
    "applications",
    "Applications",
    "What apps, add-ins and macros are allowed to reach.",
    (
        Control(
            "exchange_app_access",
            "",
            "Apps only reach the mailboxes Exchange gives them",
            "Apps read mail through roles given in Exchange, not through a permission to every mailbox.",
            reads=read.exchange_apps,
            report="apps",
            scope="Some apps need every mailbox, such as backup and email security. Exchange can still give them that.",
            fix="Give each app a role for the mailboxes it needs in Exchange Online, then remove its Microsoft Graph "
            "mail permission.",
        ),
    ),
)

ROOMS = Theme(
    "rooms",
    "Room devices and enrolment",
    "Meeting room devices and the accounts they sign in with, and how devices join Intune.",
    (
        Control(
            "rooms_compliant_device",
            "",
            "Room accounts only sign in on compliant devices",
            "The account a Teams Room uses can't sign in from anything but a managed, compliant device.",
            reads=read.rooms_need_compliant_device,
            report="devices",
            scope="Room accounts are found by their Teams Rooms licence. One without a licence isn't counted.",
            fix=f"Require a compliant device for room accounts in {CONDITIONAL_ACCESS}.",
        ),
        Control(
            "compliance_policy_required",
            "",
            "A device with no compliance policy isn't trusted",
            "Intune counts a device that has no compliance policy as not compliant.",
            reads=read.compliance_policy_required,
            report="intune-policies",
            scope="Says nothing about how strict the client's compliance policies are.",
            fix="Give every platform a compliance policy, then mark devices without one as not compliant in the Intune "
            "admin centre, under Devices, Compliance.",
        ),
        Control(
            "enrolment_notices",
            "",
            "People are told when a device is enrolled in their name",
            "Intune sends everyone a notice when a new device is enrolled with their account.",
            reads=read.enrolment_notices,
            report="autopilot",
            scope="Shows that notices are set up, not that anybody read one.",
            fix="Add enrolment notifications for every platform in the Intune admin centre, under Devices, Enrolment.",
        ),
    ),
)


def _office(area: str, *titles: str) -> tuple[NotRead, ...]:
    return tuple(NotRead(t, area, OFFICE, OFFICE_WHERE) for t in titles)


UNREAD = (
    *_office(
        "Authentication",
        "Office doesn't prompt for a basic sign-in",
        "Office doesn't open files over insecure connections",
        "Office doesn't open files with FrontPage's old protocol",
    ),
    NotRead(
        "Browsers can't sign in to SharePoint and OneDrive the old way",
        "Authentication",
        "Microsoft retired this kind of sign-in in October 2025, so the setting no longer does anything.",
        "Nothing to check",
    ),
    NotRead("Custom scripts can't be added to SharePoint", "Authentication", SHAREPOINT, ADMIN_CENTRE),
    NotRead("The Microsoft Store is off for SharePoint", "Authentication", SHAREPOINT, ADMIN_CENTRE),
    NotRead("Other apps don't get SharePoint links that skip sign-in", "Authentication", SHAREPOINT, ADMIN_CENTRE),
    NotRead("Free Teams accounts can't start a chat", "Authentication", TEAMS, "Teams admin centre, External access"),
    NotRead(
        "Trial organisations can't reach people in Teams",
        "Authentication",
        TEAMS,
        "Teams admin centre, External access",
    ),
    NotRead(
        "People from outside wait in the meeting lobby",
        "Authentication",
        TEAMS,
        "Teams admin centre, Meeting policies",
    ),
    NotRead(
        "Power Platform apps and flows can't connect to other organisations",
        "Applications",
        "Microsoft only gives this through Power Platform's own admin tools, which Office Sentry doesn't use.",
        "Power Platform admin centre, Tenant isolation",
    ),
    *_office(
        "Applications",
        "Office only runs add-ins on an approved list",
        "Office macros are locked down",
        "Excel functions can't use insecure connections",
        "Excel can't look up DDE servers",
        "Excel 4.0 macros are off",
        "Excel doesn't open untrusted Microsoft Query files",
    ),
    NotRead(
        "People can't change their name in a meeting",
        "Applications",
        TEAMS,
        "Teams admin centre, Meeting policies",
    ),
    NotRead("Classic SharePoint pages can't be made", "Applications", SHAREPOINT, ADMIN_CENTRE),
    NotRead("Other apps don't have full access to files and sites", "Applications", SHAREPOINT, ADMIN_CENTRE),
    NotRead(
        "New guests can't be given an eDiscovery role",
        "Applications",
        "Microsoft doesn't give this setting to a reporting tool.",
        "Microsoft Purview portal, Role groups",
    ),
    *_office(
        "Files",
        "Very old Office files open in Protected View, without editing",
        "Old Office files open in Protected View",
        "ActiveX controls are blocked in Office",
        "Old graph and organisation chart objects are blocked in Office",
        "Excel can't start DDE servers",
        "Microsoft Publisher is blocked",
    ),
    NotRead(
        "Room accounts can't open files in Microsoft 365",
        "Room devices and enrolment",
        SHAREPOINT,
        ADMIN_CENTRE,
    ),
    NotRead(
        "Room accounts can't sign in to Microsoft 365 apps on other devices",
        "Room devices and enrolment",
        "It depends on a label the client puts on its room devices, which Office Sentry can't recognise.",
        CONDITIONAL_ACCESS,
    ),
    NotRead(
        "People can only enrol a few devices",
        "Room devices and enrolment",
        "Microsoft doesn't say how many is few enough, so Office Sentry doesn't judge it.",
        "Intune admin centre, Devices, Enrolment, Device limit restriction",
    ),
)

BASELINE = register(
    Scheme(
        KEY,
        "Microsoft's security baseline",
        "Microsoft baseline",
        "Microsoft",
        "international",
        "The settings Microsoft recommends for every Microsoft 365 plan, which it calls Baseline Security Mode.",
        (AUTHENTICATION, APPLICATIONS, ROOMS),
        version=f"Baseline Security Mode, as Microsoft listed it on {READ_ON}",
        source="Settings from Microsoft Learn, in our words.",
        source_url=SOURCE_URL,
        numbered=False,
        order=25,
        words=((PASS, "Met"), (FAIL, "Not met"), (PARTLY, "Partly met"), (UNKNOWN, "Not read")),
        noun="setting",
        unread=UNREAD,
        notes=(
            "Office Sentry only reads. It can't turn any of these settings on, and nothing here says it's safe to.",
            "Who would be affected comes from what's already been collected. Somebody missing from a list may still be "
            "affected.",
            "This isn't a certification, and meeting it doesn't mean Microsoft has checked the organisation.",
        ),
    )
)
