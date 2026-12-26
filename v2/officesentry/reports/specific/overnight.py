"""Activity: what was noticed overnight, comparing one night's read with the next. ``overnight_tables.py`` has the rows.

These sit beside what the directory's log says somebody did (``activity.py``), for the things no log Office Sentry reads
has: a mailbox, a site, a computer."""

from __future__ import annotations

from ... import overnight as seen
from . import overnight_tables  # noqa: F401  (declares the rows)
from .categories import topic

# -- Mail -----------------------------------------------------------------------------------------

mailboxes = topic("activity-mail").family(
    "Mailboxes that changed",
    "Forwarding, holds and ways in that changed from one night to the next.",
    "night-mailboxes",
    "mailbox-changes",
)
mailboxes.add(
    "noticed-mailboxes",
    "All",
    "Mailbox changes noticed overnight",
    "Everything about a mailbox that differed from the night before.",
    words="mailbox history before after",
)
mailboxes.add(
    "noticed-forwarding",
    "Forwarding",
    "Forwarding that started or changed",
    "Ask the person whether they set it. It is the first thing an intruder does.",
    only={"change": (seen.FORWARDING_ON, seen.FORWARDING_MOVED)},
    words="forward redirect compromised bec",
    also=("forwarding",),
)
mailboxes.add(
    "noticed-forwarding-outside",
    "Forwarding outside",
    "Forwarding that started going outside the company",
    "Mail leaving to another company or a personal address.",
    only={"stands-out": seen.OUTSIDE},
    words="external forward exfiltration personal address",
    also=("forwarding",),
)
mailboxes.add(
    "noticed-forwarding-stopped",
    "Forwarding stopped",
    "Forwarding that stopped",
    "For a leaver, check somebody still reads the mail.",
    only={"change": seen.FORWARDING_OFF},
    words="forward removed ended",
    also=("forwarding",),
)
mailboxes.add(
    "noticed-mailboxes-added",
    "Added",
    "Mailboxes that appeared",
    "New since the night before.",
    only={"change": seen.MAILBOX_ADDED},
    words="new mailbox created",
    also=("mailboxes",),
)
mailboxes.add(
    "noticed-mailboxes-gone",
    "Gone",
    "Mailboxes that went",
    "A deleted mailbox can usually be brought back for 30 days.",
    only={"change": seen.MAILBOX_GONE},
    words="deleted mailbox removed recover",
    also=("mailboxes",),
)
mailboxes.add(
    "noticed-mailboxes-type",
    "Changed type",
    "Mailboxes that became shared, or stopped being",
    "A shared mailbox usually needs no licence.",
    only={"change": seen.MAILBOX_TYPE},
    words="convert shared user room licence",
    also=("shared-mailboxes",),
)
mailboxes.add(
    "noticed-holds-off",
    "Holds off",
    "Mailboxes that lost a hold",
    "Mail that had to be kept may now be deleted.",
    only={"change": seen.HOLD_OFF},
    words="litigation hold retention legal ended",
    also=("mail-keeping",),
)
mailboxes.add(
    "noticed-holds-on",
    "Holds on",
    "Mailboxes put on hold",
    "Everything in them is kept, even what is deleted.",
    only={"change": seen.HOLD_ON},
    words="litigation hold retention legal started",
    also=("mail-keeping",),
)
mailboxes.add(
    "noticed-archives",
    "Archives",
    "Archives switched on or off",
    "An online archive that was added to a mailbox, or taken away.",
    only={"change": (seen.ARCHIVE_ON, seen.ARCHIVE_OFF)},
    words="online archive in-place",
    also=("mail-keeping",),
)
mailboxes.add(
    "noticed-ways-in-on",
    "Ways in opened",
    "Older ways into mailboxes that were switched on",
    "POP, IMAP and sending with a password can get round MFA.",
    only={"change": seen.WAY_ON},
    words="pop imap smtp auth basic legacy protocol enabled",
    also=("mail-apps",),
)
mailboxes.add(
    "noticed-ways-in-off",
    "Ways in closed",
    "Ways into mailboxes that were switched off",
    "A scanner or an old mail app may have stopped working.",
    only={"change": seen.WAY_OFF},
    words="pop imap smtp auth disabled protocol",
    also=("mail-apps",),
)

mailbox_access = topic("activity-mail").family(
    "Who can open mailboxes changed",
    "Access to a mailbox that was given or taken away.",
    "night-mailbox-access",
    "mailbox-access-changes",
)
mailbox_access.add(
    "noticed-mailbox-access",
    "All",
    "Mailbox access that changed overnight",
    "Every right to open or send from a mailbox that came or went.",
    words="full access send as on behalf permission history",
    also=("mailbox-access",),
)
mailbox_access.add(
    "noticed-mailbox-access-given",
    "Given",
    "People who gained access to a mailbox",
    "Check the owner of the mailbox knows.",
    only={"change": seen.ACCESS_GIVEN},
    words="delegate permission added full access",
    also=("mailbox-access",),
)
mailbox_access.add(
    "noticed-mailbox-access-taken",
    "Taken away",
    "People who lost access to a mailbox",
    "For showing that access ended when somebody moved or left.",
    only={"change": seen.ACCESS_TAKEN},
    words="delegate permission removed leaver",
    also=("mailbox-access",),
)
mailbox_access.add(
    "noticed-mailbox-opens",
    "Can open it",
    "Who gained or lost the right to open a mailbox",
    "They can read everything in it.",
    only={"what-it-allows": seen.OPENS},
    words="full access read mailbox",
    also=("mailbox-access",),
)
mailbox_access.add(
    "noticed-mailbox-sends",
    "Can send from it",
    "Who gained or lost the right to send as a mailbox",
    "Mail they send looks as if it came from somebody else.",
    only={"what-it-allows": (seen.SENDS_AS, seen.SENDS_FOR)},
    words="send as on behalf impersonate",
    also=("mailbox-access",),
)

rules = topic("activity-mail").family(
    "Inbox rules that changed",
    "Rules that appeared, went or do something else now.",
    "night-inbox-rules",
    "inbox-rule-changes",
)
rules.add(
    "noticed-rules",
    "All",
    "Inbox rules that changed overnight",
    "Every rule that differed from the night before.",
    words="mailbox rules history",
    also=("inbox-rules",),
)
rules.add(
    "noticed-rules-added",
    "New",
    "Inbox rules that appeared",
    "New rules, and what each does.",
    only={"change": seen.RULE_ADDED},
    words="new rule created mailbox",
    also=("inbox-rules",),
)
rules.add(
    "noticed-rules-outside",
    "Sends mail outside",
    "New or changed inbox rules that send mail outside",
    "Ring the person. If they did not make it, somebody else is in the mailbox.",
    only={"stands-out": seen.SENDS_OUT},
    but={"change": (seen.RULE_GONE, seen.RULE_OFF)},
    words="forward external redirect compromised bec",
    also=("inbox-rules",),
)
rules.add(
    "noticed-rules-hiding",
    "Hides mail",
    "New or changed inbox rules that hide mail",
    "Rules that delete or bury mail, as an intruder does to hide replies.",
    only={"stands-out": seen.HIDES},
    but={"change": (seen.RULE_GONE, seen.RULE_OFF)},
    words="delete mark read rss conversation history compromised",
    also=("inbox-rules",),
)
rules.add(
    "noticed-rules-changed",
    "Changed",
    "Inbox rules that do something else now",
    "The same rule, with other mail or another action.",
    only={"change": seen.RULE_CHANGED},
    words="edited modified rule",
    also=("inbox-rules",),
)
rules.add(
    "noticed-rules-gone",
    "Gone",
    "Inbox rules that went",
    "What each did before it was removed or switched off.",
    only={"change": (seen.RULE_GONE, seen.RULE_OFF)},
    words="deleted removed disabled rule",
    also=("inbox-rules",),
)

phones = topic("activity-mail").family(
    "Phones on mailboxes that changed",
    "Phones and tablets that started or stopped getting mail.",
    "night-mail-phones",
    "phones-on-mailboxes",
)
phones.add(
    "noticed-mail-phones",
    "All",
    "Phones on mailboxes that changed overnight",
    "Every phone added, gone, allowed or blocked.",
    words="mobile device activesync history",
    also=("mail-apps",),
)
phones.add(
    "noticed-mail-phones-added",
    "Added",
    "Phones that were added to a mailbox",
    "Somebody new to the mailbox shows up here first.",
    only={"change": seen.PHONE_ADDED},
    words="new mobile device outlook activesync",
    also=("mail-apps",),
)
phones.add(
    "noticed-mail-phones-gone",
    "Gone",
    "Phones that were taken off a mailbox",
    "For showing a leaver or a lost phone no longer gets mail.",
    only={"change": seen.PHONE_GONE},
    words="removed wiped mobile device leaver",
    also=("mail-apps",),
)
phones.add(
    "noticed-mail-phones-state",
    "Allowed or blocked",
    "Phones that were allowed or blocked",
    "A phone that could get mail one night and not the next, or the other way.",
    only={"change": seen.PHONE_STATE},
    words="quarantined blocked mobile access state",
    also=("mail-apps",),
)

lists = topic("activity-mail").family(
    "Distribution lists that changed",
    "Who joined, left or owns each list.",
    "night-mail-lists",
    "distribution-list-changes",
)
lists.add(
    "noticed-lists",
    "All",
    "Distribution lists that changed overnight",
    "Every list added, gone or with different people on it.",
    words="mailing list history members",
    also=("mail-lists",),
)
lists.add(
    "noticed-lists-joined",
    "Joined",
    "People who were put on a distribution list",
    "Who gets the mail now and did not before.",
    only={"change": seen.JOINED},
    words="member added mailing list",
    also=("mail-lists",),
)
lists.add(
    "noticed-lists-left",
    "Left",
    "People who were taken off a distribution list",
    "If somebody says they stopped getting mail, look here.",
    only={"change": seen.LEFT},
    words="member removed mailing list missing mail",
    also=("mail-lists",),
)
lists.add(
    "noticed-lists-owners",
    "Owners",
    "Distribution lists whose owners changed",
    "Who may change the list now.",
    only={"change": (seen.OWNER_ADDED, seen.OWNER_GONE)},
    words="managed by manager",
    also=("mail-lists",),
)
lists.add(
    "noticed-lists-added",
    "Added or gone",
    "Distribution lists that appeared or went",
    "Mail to a list that has gone bounces.",
    only={"change": (seen.LIST_ADDED, seen.LIST_GONE)},
    words="created deleted mailing list bounce",
    also=("mail-lists",),
)
lists.add(
    "noticed-lists-opened",
    "Open to outsiders",
    "Distribution lists opened or closed to outside senders",
    "An open list lets anybody write to everyone on it.",
    only={"change": (seen.OPENED, seen.CLOSED)},
    words="external senders authentication spam",
    also=("mail-lists",),
)

protection = topic("activity-mail").family(
    "Mail protection that changed",
    "Spam settings, mail flow rules, connectors and what gets past them.",
    "night-mail-protection",
    "mail-protection-changes",
)
protection.add(
    "noticed-protection",
    "All",
    "Mail protection that changed overnight",
    "Every policy, mail flow rule and connector that differed.",
    words="spam phishing malware settings history",
    also=("mail-protection",),
)
protection.add(
    "noticed-protection-policies",
    "Policies",
    "Spam, phishing and malware settings that changed",
    "What each setting was, and what it is now.",
    but={"what": (seen.MAIL_RULE, seen.CONNECTOR)},
    words="anti-spam anti-phishing safe links attachments policy",
    also=("mail-protection",),
)
protection.add(
    "noticed-mail-rules",
    "Mail flow rules",
    "Mail flow rules that changed",
    "A rule can copy, redirect or let through mail for everybody.",
    only={"what": seen.MAIL_RULE},
    words="transport rule exchange",
    also=("mail-rules",),
)
protection.add(
    "noticed-connectors",
    "Connectors",
    "Connectors that changed",
    "Mail may be going out, or coming in, another way.",
    only={"what": seen.CONNECTOR},
    words="smart host relay inbound outbound",
    also=("connectors",),
)
protection.add(
    "noticed-allowed",
    "Allowed",
    "Who was newly let past the mail filters",
    "Each skips checks that catch most phishing. Keep the list short.",
    only={"change": seen.ALLOWED},
    table="let-past-the-filters",
    words="allow list whitelist sender domain added",
    also=("mail-protection",),
)
protection.add(
    "noticed-allowed-ended",
    "No longer allowed",
    "Who is no longer let past the mail filters",
    "Mail from them may start landing in Junk.",
    only={"change": seen.NOT_ALLOWED},
    table="let-past-the-filters",
    words="allow list whitelist removed expired",
    also=("mail-protection",),
)

records = topic("activity-mail").family(
    "Email records that changed",
    "Each domain's public email records, before and after.",
    "night-mail-records",
    "email-record-changes",
)
records.add(
    "noticed-records",
    "All",
    "Email records that changed overnight",
    "If mail stopped arriving, or started landing in Junk, look here first.",
    words="dns spf dkim dmarc mx history",
    also=("mail-domains",),
)
records.add(
    "noticed-records-mx",
    "MX",
    "When mail started arriving another way",
    "MX records say where mail for a domain is delivered.",
    only={"record": seen.MX},
    words="mx dns delivery gateway",
    also=("mail-domains",),
)
records.add(
    "noticed-records-spf",
    "SPF",
    "When an SPF record changed",
    "SPF lists who may send mail for a domain.",
    only={"record": seen.SPF},
    words="spf dns sender",
    also=("mail-domains",),
)
records.add(
    "noticed-records-dmarc",
    "DMARC",
    "When a DMARC record changed",
    "DMARC says what happens to mail that pretends to be from the domain.",
    only={"record": seen.DMARC},
    words="dmarc dns policy reject quarantine",
    also=("mail-domains",),
)
records.add(
    "noticed-records-dkim",
    "DKIM",
    "When DKIM signing records changed",
    "Without them, mail can fail its checks at the other end.",
    only={"record": seen.DKIM},
    words="dkim dns selector signing",
    also=("mail-domains",),
)

# -- Files and Teams ------------------------------------------------------------------------------

shared = topic("activity-files").family(
    "Sharing that ended",
    "Files that are no longer shared.",
    "night-shared-files",
    "sharing-that-ended",
)
shared.add(
    "noticed-sharing-ended",
    "All",
    "Files that are no longer shared",
    "The sharing was stopped, or the file was deleted or moved.",
    words="unshared link removed",
    also=("shared-files",),
)
shared.add(
    "noticed-sharing-ended-anyone",
    "Open links",
    "Open links that went",
    "Anybody with the link could open these.",
    only={"who-could-open-it": seen.SHARED_WITH["anyone"]},
    words="anonymous anyone link removed",
    also=("open-links",),
)
shared.add(
    "noticed-sharing-ended-outside",
    "Outside people",
    "Files outside people can no longer open",
    "For showing a client or an auditor that sharing was cleared up.",
    only={"who-could-open-it": seen.SHARED_WITH["external"]},
    words="external guest sharing removed",
    also=("outside-people",),
)

sites = topic("activity-files").family(
    "Sites that changed",
    "Sites that appeared, went, or can be shared another way.",
    "night-sites",
    "site-changes",
)
sites.add(
    "noticed-sites",
    "All",
    "Site changes noticed overnight",
    "Sites added and gone, and outside sharing switched on or off.",
    words="sharepoint site history",
    also=("sites",),
)
sites.add(
    "noticed-sites-gone",
    "Gone",
    "Sites that went",
    "A deleted site can be brought back for 93 days.",
    only={"change": seen.SITE_GONE},
    words="deleted sharepoint site restore",
    also=("sites",),
)
sites.add(
    "noticed-sites-opened",
    "Outside sharing on",
    "Sites that were opened to outside sharing",
    "Files in them can now be shared with people outside.",
    only={"change": seen.SHARES_ON},
    words="external sharing enabled sharepoint",
    also=("sharing-settings",),
)
sites.add(
    "noticed-sites-closed",
    "Outside sharing off",
    "Sites that were closed to outside sharing",
    "Outside people who used them can no longer get in.",
    only={"change": seen.SHARES_OFF},
    words="external sharing disabled sharepoint",
    also=("sharing-settings",),
)

site_access = topic("activity-files").family(
    "Who can open sites changed",
    "Who gained or lost a site.",
    "night-sites",
    "site-access-changes",
)
site_access.add(
    "noticed-site-access",
    "All",
    "Site access that changed overnight",
    "Every admin, guest and group that came to a site or left one.",
    words="sharepoint permission history",
    also=("site-access",),
)
site_access.add(
    "noticed-site-access-gained",
    "Gained",
    "Who gained access to a site",
    "New admins, guests and groups.",
    only={"change": seen.GAINED},
    words="sharepoint permission added",
    also=("site-access",),
)
site_access.add(
    "noticed-site-access-lost",
    "Lost",
    "Who lost access to a site",
    "For showing that access ended.",
    only={"change": seen.LOST},
    words="sharepoint permission removed",
    also=("site-access",),
)
site_access.add(
    "noticed-site-admins",
    "Site admins",
    "Site admins who changed",
    "A site admin can open and share everything in it.",
    only={"as": seen.SITE_ADMIN},
    words="sharepoint owner collection administrator",
    also=("site-owners",),
)
site_access.add(
    "noticed-site-guests",
    "Guests",
    "Guests who gained or lost a site",
    "Outside people, and the site each could open.",
    only={"as": seen.SITE_GUEST},
    words="external sharepoint guest",
    also=("guest-access",),
)

teams = topic("activity-files").family(
    "Teams that changed",
    "Teams, channels and apps that appeared or went.",
    "night-teams",
    "team-changes",
)
teams.add(
    "noticed-teams",
    "All",
    "Team changes noticed overnight",
    "Every team, channel and app added or gone.",
    words="microsoft teams history",
    also=("teams",),
)
teams.add(
    "noticed-teams-gone",
    "Teams gone",
    "Teams that went",
    "A deleted team can be brought back for 30 days.",
    only={"change": seen.TEAM_GONE},
    words="deleted team restore",
    also=("teams",),
)
teams.add(
    "noticed-teams-added",
    "Teams added",
    "Teams that appeared",
    "Each brings a site, a mailbox and a group with it.",
    only={"change": seen.TEAM_ADDED},
    words="new team created",
    also=("teams",),
)
teams.add(
    "noticed-channels-gone",
    "Channels gone",
    "Channels that went",
    "A deleted channel can be brought back for 30 days.",
    only={"change": seen.CHANNEL_GONE},
    words="deleted channel restore",
    also=("channels",),
)
teams.add(
    "noticed-channels-added",
    "Channels added",
    "Channels that appeared",
    "New channels, and the team each is in.",
    only={"change": seen.CHANNEL_ADDED},
    words="new channel created",
    also=("channels",),
)
teams.add(
    "noticed-team-apps",
    "Apps added",
    "Apps that were added to a team",
    "An app in a team may read what is said there.",
    only={"change": seen.APP_ADDED},
    words="teams app installed connector bot",
    also=("team-apps",),
)
teams.add(
    "noticed-team-apps-gone",
    "Apps removed",
    "Apps that were taken out of a team",
    "If a tab stopped working, look here.",
    only={"change": seen.APP_GONE},
    words="teams app uninstalled",
    also=("team-apps",),
)

sharing_rules = topic("activity-files").family(
    "Sharing rules that changed",
    "The client's own limits on sharing files.",
    "night-sharing-rules",
    "sharing-rule-changes",
)
sharing_rules.add(
    "noticed-sharing-rules",
    "All",
    "SharePoint sharing rules that changed overnight",
    "Every limit on sharing that differed from the night before.",
    words="tenant external sharing setting sharepoint",
    also=("sharing-settings",),
)
sharing_rules.add(
    "noticed-sharing-rules-looser",
    "Looser",
    "When file sharing was opened up",
    "More people outside can be sent a file than before.",
    only={"change": seen.LOOSER},
    words="anyone links external sharing allowed",
    also=("sharing-settings",),
)
sharing_rules.add(
    "noticed-sharing-rules-tighter",
    "Tighter",
    "When file sharing was closed down",
    "Links people already sent may have stopped working.",
    only={"change": seen.TIGHTER},
    words="external sharing restricted blocked",
    also=("sharing-settings",),
)

# -- Computers ------------------------------------------------------------------------------------

computers = topic("changes-devices").family(
    "Devices that changed overnight",
    "Devices that joined or left Intune, or stopped meeting the rules.",
    "night-computers",
    "device-changes",
)
computers.add(
    "noticed-computers",
    "All",
    "Device changes noticed overnight",
    "Every device that joined, left or changed.",
    words="intune computer history",
    also=("devices",),
)
computers.add(
    "noticed-computers-joined",
    "Joined",
    "Devices that joined Intune",
    "New computers and phones, and whose they are.",
    only={"change": seen.COMPUTER_ADDED},
    words="enrolled new laptop intune",
    also=("devices",),
)
computers.add(
    "noticed-computers-left",
    "Left",
    "Devices that left Intune",
    "Nobody manages these now. Check each was retired on purpose.",
    only={"change": seen.COMPUTER_GONE},
    words="retired wiped deleted unenrolled intune",
    also=("devices",),
)
computers.add(
    "noticed-computers-failing",
    "Stopped meeting rules",
    "Devices that stopped meeting the rules",
    "They may be locked out of mail and files until it is put right.",
    only={"change": seen.FAILS},
    words="noncompliant compliance failed",
    also=("compliance",),
)
computers.add(
    "noticed-computers-meeting",
    "Meets them again",
    "Devices that meet the rules again",
    "For showing that what was wrong was put right.",
    only={"change": seen.MEETS},
    words="compliant fixed recovered",
    also=("compliance",),
)
computers.add(
    "noticed-encryption-off",
    "Encryption off",
    "Devices that lost their encryption",
    "Anybody who has one of these can read what is on it.",
    only={"change": seen.NOT_ENCRYPTED},
    words="bitlocker filevault unencrypted disk",
    also=("encryption",),
)
computers.add(
    "noticed-encryption-on",
    "Encryption on",
    "Devices that were encrypted",
    "When each disk was first seen to be encrypted.",
    only={"change": seen.ENCRYPTED},
    words="bitlocker filevault encrypted disk",
    also=("encryption",),
)
computers.add(
    "noticed-antivirus-off",
    "Antivirus off",
    "Computers whose antivirus was switched off",
    "Protection that was on one night and off the next.",
    only={"change": (seen.ANTIVIRUS_OFF, seen.REAL_TIME_OFF, seen.TAMPER_OFF)},
    table="antivirus-changes",
    words="defender real-time tamper protection disabled",
    also=("protection",),
)
computers.add(
    "noticed-antivirus-on",
    "Antivirus on",
    "Computers whose antivirus came back on",
    "For showing that a gap was closed.",
    only={"change": (seen.ANTIVIRUS_ON, seen.REAL_TIME_ON, seen.TAMPER_ON)},
    table="antivirus-changes",
    words="defender real-time tamper protection enabled",
    also=("protection",),
)

device_policies = topic("changes-devices").family(
    "Device policies that changed",
    "Intune policies added, gone and changed.",
    "night-device-policies",
    "device-policy-changes",
)
device_policies.add(
    "noticed-device-policies",
    "All",
    "Device policies that changed overnight",
    "If many devices went wrong on one day, look here.",
    words="intune policy configuration history",
    also=("policies",),
)
device_policies.add(
    "noticed-device-policies-added",
    "Added",
    "Device policies that appeared",
    "New policies, and who each is for.",
    only={"change": seen.ADDED},
    words="new intune policy created",
    also=("policies",),
)
device_policies.add(
    "noticed-device-policies-gone",
    "Gone",
    "Device policies that went",
    "What they set may stay on devices, but nothing checks it now.",
    only={"change": seen.GONE},
    words="deleted intune policy removed",
    also=("policies",),
)
device_policies.add(
    "noticed-device-policies-changed",
    "Changed",
    "Device policies whose settings changed",
    "Each setting before and after, where it can be read.",
    only={"change": seen.CHANGED},
    words="edited intune policy setting",
    also=("policies",),
)
device_policies.add(
    "noticed-device-policies-people",
    "Who it's for",
    "Device policies that apply to other people now",
    "Groups added to a policy or taken off it.",
    only={"change": seen.WHO_CHANGED},
    words="assignment group intune policy",
    also=("policies",),
)

intune_admins = topic("changes-admin").family(
    "Intune admins who changed",
    "Who gained or lost control of devices.",
    "night-intune-admins",
    "intune-admin-changes",
)
intune_admins.add(
    "noticed-intune-admins",
    "All",
    "Intune admins who changed overnight",
    "Everybody who gained or lost an Intune admin role.",
    words="intune role rbac history",
    also=("intune-admins",),
)
intune_admins.add(
    "noticed-intune-admins-added",
    "Gained",
    "People who became an Intune admin",
    "They may be able to wipe devices or read a recovery key.",
    only={"change": seen.BECAME_ADMIN},
    words="intune role assigned rbac",
    also=("intune-admins",),
)
intune_admins.add(
    "noticed-intune-admins-gone",
    "Lost",
    "People who stopped being an Intune admin",
    "For showing that rights ended.",
    only={"change": seen.NO_LONGER_ADMIN},
    words="intune role removed rbac",
    also=("intune-admins",),
)

# -- Sign-in, and the client as a whole -----------------------------------------------------------

mfa = topic("changes-sign-in").family(
    "MFA that changed",
    "Who set up MFA, and who lost it.",
    "night-mfa",
    "mfa-changes",
)
mfa.add(
    "noticed-mfa",
    "All",
    "MFA changes noticed overnight",
    "Who set up MFA, lost it or changed how they do it.",
    words="multifactor registration history",
    also=("mfa",),
)
mfa.add(
    "noticed-mfa-lost",
    "Lost it",
    "People who had MFA and now do not",
    "They can be signed in as with only a password, unless a policy stops it.",
    only={"change": seen.MFA_OFF},
    words="multifactor removed missing",
    also=("mfa",),
)
mfa.add(
    "noticed-mfa-set-up",
    "Set it up",
    "People who set up MFA",
    "For showing how a rollout is going.",
    only={"change": seen.MFA_ON},
    words="multifactor registered new rollout",
    also=("mfa",),
)
mfa.add(
    "noticed-mfa-methods",
    "Other methods",
    "People whose MFA methods changed",
    "What each could use before, and can use now.",
    only={"change": seen.MFA_METHODS},
    words="authenticator phone passkey method changed",
    also=("sign-in-methods",),
)

score = topic("changes-settings").family(
    "Secure Score steps that moved",
    "Which steps gained or lost points.",
    "night-secure-score",
    "secure-score-changes",
)
score.add(
    "noticed-score",
    "All",
    "Secure Score steps that gained or lost points",
    "Which step moved the score, and on which day.",
    words="secure score history control",
    also=("secure-score",),
)
score.add(
    "noticed-score-lost",
    "Points lost",
    "Secure Score steps that lost points",
    "Start here when the score drops.",
    only={"change": seen.POINTS_DOWN},
    words="secure score dropped fell down",
    also=("secure-score",),
)
score.add(
    "noticed-score-gained",
    "Points gained",
    "Secure Score steps that gained points",
    "What was improved, for a review with the client.",
    only={"change": seen.POINTS_UP},
    words="secure score improved rose up",
    also=("secure-score",),
)

data_rules = topic("changes-settings").family(
    "Data protection rules that changed",
    "Data loss, label and retention rules.",
    "night-data-rules",
    "data-rule-changes",
)
data_rules.add(
    "noticed-data-rules",
    "All",
    "Data protection rules that changed overnight",
    "Every rule added, gone, switched on or off, or changed.",
    words="purview compliance dlp retention history",
    also=("data-loss", "retention"),
)
data_rules.add(
    "noticed-data-rules-off",
    "Switched off or gone",
    "Data protection rules that stopped",
    "Data they covered is no longer watched or kept.",
    only={"change": (seen.DATA_OFF, seen.GONE)},
    words="dlp retention label disabled deleted",
    also=("data-loss", "retention"),
)
data_rules.add(
    "noticed-data-loss",
    "Data loss",
    "Data loss rules that changed",
    "What each stopped before, and stops now.",
    only={"what": (seen.DATA_KINDS["dlp_policy"][1], seen.DATA_KINDS["dlp_rule"][1])},
    words="dlp purview",
    also=("data-loss",),
)
data_rules.add(
    "noticed-retention",
    "Retention",
    "Retention rules that changed",
    "How long mail and files are kept, before and after.",
    only={
        "what": (
            seen.DATA_KINDS["retention_policy"][1],
            seen.DATA_KINDS["retention_rule"][1],
            seen.DATA_KINDS["retention_label"][1],
        )
    },
    words="purview keep delete",
    also=("retention",),
)
data_rules.add(
    "noticed-labels",
    "Labels",
    "Sensitivity labels that changed",
    "Labels, and the policies that offer them to people.",
    only={
        "what": (
            seen.DATA_KINDS["sensitivity_label"][1],
            seen.DATA_KINDS["label_policy"][1],
            seen.DATA_KINDS["auto_label_policy"][1],
        )
    },
    words="purview classification",
    also=("labels",),
)

numbers = topic("changes-settings").family(
    "Phone numbers that moved",
    "Who has each number now, and who had it before.",
    "night-phone-numbers",
    "phone-number-changes",
)
numbers.add(
    "noticed-numbers",
    "All",
    "Phone numbers that changed overnight",
    "Numbers added, gone or given to somebody else.",
    words="teams phone calling plan history",
    also=("phone-numbers",),
)
numbers.add(
    "noticed-numbers-moved",
    "Moved",
    "Phone numbers given to somebody else",
    "If calls reach the wrong person, look here.",
    only={"change": seen.NUMBER_MOVED},
    words="teams phone reassigned",
    also=("phone-numbers",),
)

domains = topic("changes-settings").family(
    "Domain names that changed",
    "Registrar, name servers and end date, before and after.",
    "night-domain-names",
    "domain-name-changes",
)
domains.add(
    "noticed-domains",
    "All",
    "Domain name changes noticed overnight",
    "What the public registries said differently from the time before.",
    words="registrar whois rdap history",
    also=("domains",),
)
domains.add(
    "noticed-domains-servers",
    "Name servers",
    "Domains that moved to other name servers",
    "Whoever runs these controls the website and the mail.",
    only={"change": seen.NAME_SERVERS},
    words="dns nameserver hijack moved",
    also=("domains",),
)
domains.add(
    "noticed-domains-registrar",
    "Registrar",
    "Domains that moved to another registrar",
    "Check the client meant to move it, and who pays for it now.",
    only={"change": seen.REGISTRAR},
    words="transfer domain registrar",
    also=("domains",),
)
domains.add(
    "noticed-domains-renewed",
    "End date",
    "Domains whose end date changed",
    "A later date means it was renewed.",
    only={"change": seen.RUNS_OUT},
    words="renewed expiry domain",
    also=("domains",),
)
