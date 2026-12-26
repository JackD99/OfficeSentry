"""Where people look for a report: the library's categories and the topics in each, in the order they're shown.

A category is a place somebody looks, not whose data it is or which module an entry is written in. So an entry names
only its topic, by key (``topic("leavers")``), and everything about where that topic shows is here: moving a topic to
another category, renaming it or changing the order is a change to this file alone, and no address, pin or schedule
has either in it. A topic nothing is in yet isn't shown.

They're named as the detail reports' groups are (``registry.SECTIONS``) wherever both have one, so somebody who knows
one of the two lists knows the other.
"""

from __future__ import annotations

from .entry import CATEGORIES, TOPICS, Category, Topic

# (key, title, about, icon, topics as (key, title))
_ALL: tuple[tuple[str, str, str, str, tuple[tuple[str, str], ...]], ...] = (
    (
        "users",
        "Users",
        "Accounts, new starters and leavers.",
        "users",
        (
            ("accounts", "Accounts"),
            ("last-use", "Last use"),
            ("starters", "New starters"),
            ("leavers", "Leavers"),
            ("deleted-accounts", "Deleted accounts"),
            ("missing-details", "Missing details"),
            ("managers", "Managers, departments"),
            ("accounts-elsewhere", "Accounts in other apps"),
        ),
    ),
    (
        "sign-in",
        "Sign-in and MFA",
        "How people prove who they are, and from where.",
        "lock",
        (
            ("mfa", "MFA"),
            ("sign-in-methods", "Sign-in methods"),
            ("passwords", "Passwords"),
            ("sign-ins", "Sign-ins"),
            ("places", "Countries and places"),
            ("signed-in-to", "Apps signed in to"),
            ("conditional-access", "Conditional Access"),
            ("older-sign-ins", "Older sign-ins"),
            ("directory-sync", "Directory sync"),
        ),
    ),
    (
        "admin-rights",
        "Admin rights",
        "Who can change what, and how they got it.",
        "shield",
        (
            ("admins", "Who has admin rights"),
            ("ways-to-admin", "Ways to become an admin"),
            ("temporary-admin", "Temporary admin rights"),
            ("emergency-accounts", "Emergency accounts"),
            ("limited-admins", "Limited admins"),
            ("intune-admins", "Intune admins"),
            ("access-reviews", "Access reviews"),
            ("access-packages", "Access packages"),
        ),
    ),
    (
        "security",
        "Security and alerts",
        "What needs a look, and how well it's protected.",
        "alert",
        (
            ("alerts", "Open alerts"),
            ("past-alerts", "Past alerts"),
            ("incidents", "Incidents"),
            ("risky-people", "Risky people"),
            ("secure-score", "Secure Score"),
            ("data-loss", "Data loss rules"),
            ("labels", "Sensitivity labels"),
            ("retention", "Retention"),
            ("compliance-alerts", "Compliance alerts"),
        ),
    ),
    (
        "outside",
        "Sharing and outside access",
        "Guests, shared files and other companies.",
        "external",
        (
            ("guests", "Guests"),
            ("guest-access", "What guests can get to"),
            ("guest-rules", "Rules for guests"),
            ("open-links", "Open links"),
            ("shared-files", "Shared files"),
            ("who-shares", "Who shares"),
            ("outside-people", "Outside people"),
            ("other-organisations", "Other organisations"),
            ("sharing-settings", "Sharing settings"),
        ),
    ),
    (
        "sites",
        "SharePoint and OneDrive",
        "Sites, who can open them, and storage.",
        "doc",
        (
            ("sites", "Sites"),
            ("site-owners", "Site owners"),
            ("site-access", "Who can open sites"),
            ("libraries", "Libraries and lists"),
            ("storage", "Storage"),
            ("old-versions", "Old versions"),
            ("big-old-files", "Big and old files"),
            ("file-kinds", "What's in the files"),
            ("recycle-bins", "Recycle bins and holds"),
            ("onedrive", "OneDrive"),
        ),
    ),
    (
        "teams",
        "Teams, groups and phones",
        "Teams, every kind of group, numbers and calls.",
        "tenants",
        (
            ("teams", "Teams"),
            ("team-people", "Who is in teams"),
            ("channels", "Channels"),
            ("team-apps", "Apps in teams"),
            ("groups", "Groups"),
            ("group-owners", "Group owners"),
            ("group-members", "Group members"),
            ("special-groups", "Special groups"),
            ("phone-numbers", "Phone numbers"),
            ("calls", "Calls"),
        ),
    ),
    (
        "mailboxes",
        "Mailboxes",
        "Size, who can open them, forwarding and lists.",
        "mail",
        (
            ("mailboxes", "Mailboxes"),
            ("mailbox-size", "Size and limits"),
            ("mailbox-access", "Who can open mailboxes"),
            ("forwarding", "Forwarding"),
            ("inbox-rules", "Inbox rules"),
            ("auto-replies", "Automatic replies"),
            ("shared-mailboxes", "Shared, rooms, equipment"),
            ("mail-lists", "Distribution lists"),
            ("mail-apps", "Mail apps and phones"),
            ("mail-keeping", "Keeping and recovering"),
        ),
    ),
    (
        "mail-security",
        "Email security and delivery",
        "What's blocked, what gets through, and why.",
        "send",
        (
            ("mail-threats", "Threats and quarantine"),
            ("mail-protection", "Protection settings"),
            ("mail-exceptions", "Allowed and blocked"),
            ("phishing-tests", "Phishing tests"),
            ("mail-domains", "Email domains"),
            ("mail-rules", "Mail flow rules"),
            ("connectors", "Connectors"),
            ("mail-traffic", "Mail traffic"),
            ("mail-settings", "Settings for everybody"),
        ),
    ),
    (
        "computers",
        "Computers and phones",
        "Every device, its updates, protection and software.",
        "device",
        (
            ("devices", "Devices"),
            ("device-people", "People's devices"),
            ("compliance", "Compliance"),
            ("encryption", "Encryption, recovery"),
            ("updates", "Windows and updates"),
            ("policies", "Policies and enrolment"),
            ("protection", "Antivirus, weaknesses"),
            ("health", "Health and replacement"),
            ("software", "Software"),
            ("cloud-pcs", "Cloud PCs"),
        ),
    ),
    (
        "apps",
        "Apps and Copilot",
        "Connected apps, their secrets, Copilot and other AI.",
        "grid",
        (
            ("connected-apps", "Connected apps"),
            ("app-access", "What apps can reach"),
            ("app-people", "Who uses each app"),
            ("app-consent", "Who agreed"),
            ("app-secrets", "Secrets"),
            ("app-registrations", "App registrations"),
            ("ai-tools", "AI tools"),
            ("copilot", "Copilot"),
        ),
    ),
    (
        "licences",
        "Licences and usage",
        "What's bought, what it costs and what's used.",
        "price",
        (
            ("bought", "What's bought"),
            ("renewals", "Renewals and dates"),
            ("holders", "Who holds what"),
            ("given-out", "How they're given out"),
            ("costs", "What it costs"),
            ("waste", "Waste and savings"),
            ("covers", "What they cover"),
            ("usage", "Microsoft 365 use"),
            ("office-apps", "Office apps"),
            ("other-software", "Other apps bought"),
        ),
    ),
    (
        "settings",
        "Settings and service health",
        "Domains, tenant settings and what Microsoft changes.",
        "settings",
        (
            ("service-health", "Service health"),
            ("deadlines", "Microsoft's deadlines"),
            ("microsoft-changes", "Microsoft's changes"),
            ("domains", "Domain names"),
            ("tenant-settings", "Tenant settings"),
            ("people-may", "What people may do"),
            ("contacts", "Contacts and branding"),
            ("what-we-read", "What we can read"),
        ),
    ),
    (
        "azure",
        "Azure",
        "Who can reach it, backups and spending.",
        "columns",
        (
            ("azure-access", "Access"),
            ("azure-exposure", "Open to the internet"),
            ("azure-backup", "Backup"),
            ("azure-spending", "Spending"),
        ),
    ),
    (
        "activity",
        "Activity",
        "Who changed, opened or deleted what, and when.",
        "clock",
        (
            ("changes-accounts", "Accounts and licences"),
            ("changes-admin", "Admin rights"),
            ("changes-sign-in", "Sign-in and MFA"),
            ("changes-groups", "Groups and guests"),
            ("changes-apps", "Apps"),
            ("changes-devices", "Devices"),
            ("changes-settings", "Settings and domains"),
            ("activity-files", "Files and sharing"),
            ("activity-mail", "Mailboxes"),
            ("activity-people", "Who did what"),
        ),
    ),
)

for _key, _title, _about, _icon, _topics in _ALL:
    _category = Category(_key, _title, _about, _icon)
    CATEGORIES.append(_category)
    for _topic, _name in _topics:
        _category.topic(_topic, _name)


def topic(key: str) -> Topic:
    """Where a family belongs. A new topic, or a change to one, is a line above."""
    return TOPICS[key]
