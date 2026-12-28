"""Activity: the admin changes in the audit log add-on's feed, for clients who have been told they're kept: sites and
labels, mailboxes and lists, and Exchange's settings. ``admin_log_tables.py`` has the rows."""

from __future__ import annotations

from ...adminlogs import addon_records as ar
from . import admin_log_tables  # noqa: F401  (declares the rows)
from .categories import topic

# -- Sites ---------------------------------------------------------------------------------------------------------

sites = topic("activity-files").family(
    "Changes to sites and lists",
    "Who created, deleted or changed a site, its groups or its lists.",
    "site-admin-log",
    "site-changes",
)
sites.add(
    "site-admin", "All", "Everything changed on SharePoint sites", "Sites, groups, lists and who may get in.",
    words="audit log sharepoint admin history",
)  # fmt: skip
sites.add(
    "site-admin-sites", "Sites", "Sites created, deleted and brought back, and by whom",
    "A deleted site can be brought back for 93 days.", only={"part": ar.SITES},
    words="sharepoint removed restored renamed",
    also=("sites",),
)  # fmt: skip
sites.add(
    "site-admin-groups", "Site groups", "Who put somebody in a site's group",
    "The quickest way into everything on a site.", only={"part": ar.SITE_GROUPS},
    words="sharepoint members owners visitors permission", also=("site-access",),
)  # fmt: skip
sites.add(
    "site-admin-requests", "Requests", "Requests to get into files and sites",
    "Who asked, and whether anyone answered.",
    only={"part": ar.REQUESTS}, words="access request approve accepted denied",
)  # fmt: skip
sites.add(
    "site-admin-invitations", "Invitations blocked", "Invitations SharePoint stopped",
    "Who tried to share outside and couldn't. They may need another way.", only={"part": ar.INVITED},
    words="external sharing blocked guest", also=("who-shares",),
)  # fmt: skip
sites.add(
    "site-admin-sharing", "Sharing options", "Who changed whether a site's members can share",
    "And who gets the requests for access.", only={"part": ar.SITE_RULES}, words="members can share site settings",
    also=("sharing-settings",),
)  # fmt: skip
sites.add(
    "site-admin-access-rules", "Access rules", "Who changed what personal computers may open in SharePoint",
    "And which networks people can open it from.", only={"part": ar.ACCESS_RULES},
    words="unmanaged device network location policy", also=("sharing-settings",),
)  # fmt: skip
sites.add(
    "site-admin-sync", "Sync blocked", "Computers kept from syncing files",
    "Somebody tried on a computer that isn't allowed.", only={"part": ar.SYNC},
    words="onedrive unmanaged client domain",
    also=("onedrive",),
)  # fmt: skip
sites.add(
    "site-admin-hubs", "Hub sites", "Sites joined to a hub, or taken off one", "It changes their menu and search.",
    only={"part": ar.HUBS}, words="hub registered associated intranet",
)  # fmt: skip
sites.add(
    "site-admin-lists", "Lists", "Lists created, deleted and brought back", "Who deleted this SharePoint list?",
    only={"part": ar.LISTS}, words="sharepoint list removed restored", also=("libraries",),
)  # fmt: skip
sites.add(
    "site-admin-items", "List items", "Items deleted from a list, and brought back",
    "Who removed rows, and from which.",
    only={"part": ar.ITEMS}, words="sharepoint rows records recycled",
)  # fmt: skip
sites.add(
    "site-admin-versions", "Old versions", "Old versions of files cleared out",
    "What can't be gone back to now. Ransomware does this too.", only={"part": ar.VERSIONS},
    words="version history trimmed limit", also=("old-versions",),
)  # fmt: skip
sites.add(
    "site-admin-migrations", "Migrations", "Files moved in by a migration", "When each job finished, and who ran it.",
    only={"part": ar.MIGRATED}, words="migration job import completed",
)  # fmt: skip

labels = topic("activity-files").family(
    "Changes to labels and records",
    "Who put a label on, changed it or took it off.",
    "site-admin-log",
    "labels-and-records",
    also=("labels",),
)
labels.add(
    "label-changes-files", "Files", "Sensitivity labels changed on files",
    "A label taken off or lowered can let a file out.", only={"part": ar.FILE_LABELS},
    words="downgraded removed confidential purview",
)  # fmt: skip
labels.add(
    "label-changes-sites", "Sites", "Sensitivity labels changed on sites",
    "The label decides whether guests can get in.", only={"part": ar.SITE_LABELS}, words="container purview",
)  # fmt: skip
labels.add(
    "label-changes-records", "Records", "Records unlocked or deleted", "Check a retention rule wasn't got round.",
    only={"part": ar.RECORDS}, words="retention lock compliance unlock", also=("retention",),
)  # fmt: skip

# -- Mailboxes -----------------------------------------------------------------------------------------------------

boxes = topic("activity-mail").family(
    "Changes to mailboxes",
    "Who changed a mailbox, its limits, its holds or the ways into it.",
    "exchange-admin-log",
    "exchange-changes",
)
boxes.add(
    "mailbox-admin-added", "Added and removed", "Mailboxes created, removed and converted, and by whom",
    "Who made this one shared, or deleted it.", only={"part": ar.MAILBOXES},
    words="shared mailbox type user new delete",
    also=("mailboxes",),
)  # fmt: skip
boxes.add(
    "mailbox-admin-settings", "Settings", "Who changed a mailbox's settings",
    "Limits, addresses and whether it shows in the address list.", only={"part": ar.SETTINGS},
    words="quota alias hidden size limit",
)  # fmt: skip
boxes.add(
    "mailbox-admin-holds", "Holds and archives", "Who changed a hold or an archive",
    "With a hold off, deleted mail can go for good.", only={"part": ar.HOLDS},
    words="litigation retention legal archive single item recovery", also=("mail-keeping",),
)  # fmt: skip
boxes.add(
    "mailbox-admin-ways-in", "Ways in", "Who switched on POP, IMAP or older sign-ins for a mailbox",
    "Older apps can sign in with only a password.", only={"part": ar.WAYS_IN},
    words="smtp basic authentication protocols cas activesync", also=("mail-apps", "older-sign-ins"),
)  # fmt: skip
boxes.add(
    "mailbox-admin-auditing", "Auditing", "Mailboxes whose auditing was changed",
    "With it off, nobody can see who opened the mailbox.", only={"part": ar.AUDITING},
    words="audit log disabled bypass",
)  # fmt: skip
boxes.add(
    "mailbox-admin-delegates", "Calendar delegates", "Who was given charge of somebody's calendar",
    "A delegate can answer meetings for them.", only={"part": ar.DELEGATES}, words="diary assistant delegate",
    also=("mailbox-access",),
)  # fmt: skip
boxes.add(
    "mailbox-admin-rules", "Rules switched off", "Inbox rules that were switched off",
    "Still there, and can be switched on again.", only={"part": ar.RULES}, words="disabled inbox rule",
    also=("inbox-rules",),
)  # fmt: skip
boxes.add(
    "mailbox-admin-phones", "Phones", "Phones wiped or removed from mail", "And changes to which phones may have it.",
    only={"part": ar.PHONES}, words="mobile device activesync wipe quarantine", also=("mail-apps",),
)  # fmt: skip
boxes.add(
    "mailbox-admin-rooms", "Rooms", "Meeting rooms whose booking was changed", "Why a room stopped taking bookings.",
    only={"part": ar.ROOMS}, words="room equipment resource calendar", also=("shared-mailboxes",),
)  # fmt: skip
boxes.add(
    "mailbox-admin-replies", "Automatic replies", "Automatic replies set for somebody else",
    "An intruder does this too, to hide or to spread a link.", table="automatic-replies-set",
    only={"whose": "Somebody else's"}, words="out of office oof", also=("auto-replies",),
)  # fmt: skip

lists = topic("activity-mail").family(
    "Changes to lists and contacts",
    "Who changed who gets mail to a list.",
    "exchange-admin-log",
    "exchange-changes",
    also=("mail-lists",),
)
lists.add(
    "list-admin-lists", "Distribution lists", "Who changed a distribution list or its members",
    "Who put this person on the list.", only={"part": ar.MAIL_LISTS}, words="group member added removed",
)  # fmt: skip
lists.add(
    "list-admin-contacts", "Contacts", "Who changed a mail contact", "Mail to it may go somewhere else now.",
    only={"part": ar.CONTACTS}, words="external mail user address",
)  # fmt: skip

# -- Exchange for everybody ------------------------------------------------------------------------------------------

everybody = topic("changes-settings").family(
    "Email settings changed",
    "Who changed a filter, a connector or a setting for everybody's mail.",
    "exchange-admin-log",
    "exchange-changes",
)
everybody.add(
    "mail-admin", "All", "Everything changed in Exchange", "Every mailbox, list and setting, and who changed it.",
    words="audit log exchange admin history powershell",
)  # fmt: skip
everybody.add(
    "mail-admin-admins", "Exchange admins", "Who changed who can run Exchange",
    "Also the apps allowed into mailboxes.", only={"part": ar.ADMINS}, words="role group management assignment rbac",
    also=("changes-admin", "limited-admins"),
)  # fmt: skip
everybody.add(
    "mail-admin-filters", "Email protection", "Who changed the spam, phishing or malware settings",
    "Check nobody made them weaker.", only={"part": ar.FILTERS}, words="defender safe links attachments quarantine",
    also=("mail-protection",),
)  # fmt: skip
everybody.add(
    "mail-admin-allowed", "Allowed and blocked", "Who let a sender through, or blocked one",
    "An allowed sender skips most of the checks.", only={"part": ar.ALLOWED}, words="allow block list whitelist spoof",
    also=("mail-exceptions",),
)  # fmt: skip
everybody.add(
    "mail-admin-connectors", "Connectors", "Who changed a mail connector",
    "It decides where mail comes from and goes. Know every one.", only={"part": ar.CONNECTORS},
    words="inbound outbound relay smart host", also=("connectors",),
)  # fmt: skip
everybody.add(
    "mail-admin-domains", "Domains", "Who changed the email settings of a domain",
    "Forwarding and replies outside, and DKIM.", only={"part": ar.DOMAINS}, words="remote accepted dkim auto forward",
    also=("mail-domains",),
)  # fmt: skip
everybody.add(
    "mail-admin-everybody", "For everybody", "Who changed an Exchange setting for everybody",
    "One change, every mailbox.",
    only={"part": ar.EVERYBODY}, words="organization transport config sharing policy", also=("mail-settings",),
)  # fmt: skip
everybody.add(
    "mail-admin-keeping", "Keeping", "Who changed journaling or how long mail is kept",
    "A journal rule copies mail somewhere. Know where.", only={"part": ar.KEEPING},
    words="journal retention policy tag archive", also=("mail-keeping",),
)  # fmt: skip
everybody.add(
    "mail-admin-failed", "Failed", "Exchange changes that didn't work", "What was tried and refused.",
    table="exchange-changes-that-failed", words="errors denied",
)  # fmt: skip
everybody.add(
    "mail-admin-microsoft", "By Microsoft", "What Microsoft changed in Exchange",
    "Whether it was you, the client or Microsoft.", table="what-microsoft-changed", words="system automatic service",
)  # fmt: skip
