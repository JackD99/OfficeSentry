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
    words="mailbox history created litigation hold archive pop imap smtp auth disabled",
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
    "noticed-ways-in-on",
    "Ways in opened",
    "Older ways into mailboxes that were switched on",
    "POP, IMAP and sending with a password can get round MFA.",
    only={"change": seen.WAY_ON},
    words="pop imap smtp auth basic legacy protocol enabled",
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
    words="delegate permissions full access send as on behalf removed",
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
    words="mailbox rules history new created edited modified deleted removed disabled gone",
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
    words="mailing list members joined left owners bounce",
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
    words="anti-spam anti-phishing malware safe links attachments policies",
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
    words="dns mx spf dmarc dkim gateway policy selector",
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
    words="unshared link removed anonymous anyone open links external guest outside people",
    also=("shared-files",),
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
    words="deleted created sharepoint external",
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
    words="permissions members guests removed joined",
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
    words="deleted created channels private apps uninstalled",
    also=("teams",),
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
    words="tenant external sharing setting sharepoint anyone links allowed looser restricted blocked tighter",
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
    words="enrolled joined retired wiped unenrolled compliance noncompliant bitlocker filevault",
    also=("devices",),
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
    "noticed-antivirus-off",
    "Antivirus off",
    "Computers whose antivirus was switched off",
    "Protection that was on one night and off the next.",
    only={"change": (seen.ANTIVIRUS_OFF, seen.REAL_TIME_OFF, seen.TAMPER_OFF)},
    table="antivirus-changes",
    words="defender real-time tamper protection disabled",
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
    words="intune policy configuration history new created added deleted removed gone edited setting",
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
    words="intune role rbac history assigned removed",
    also=("intune-admins",),
)

# -- Sign-in, and the client as a whole -----------------------------------------------------------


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
    words="dlp loss retention sensitivity classification labels",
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
    words="teams phone calling plan history reassigned moved",
    also=("phone-numbers",),
)
