"""SharePoint and OneDrive: sites, who can open them, libraries, storage, and everyone's OneDrive."""

from __future__ import annotations

from .categories import topic

# -- Sites ---------------------------------------------------------------------------------------

sites = topic("sites").family("All sites", "Every site, its owner, size and last use.", "sharepoint", "all-sites")
sites.add(
    "sites", "All", "All SharePoint sites", "Every site, largest first.", words="spo team communication list",
)  # fmt: skip
sites.add(
    "sites-no-group", "Without a group", "Team sites without a Microsoft 365 group",
    "Older sites. Who can open them is set on each site, not by a group.",
    only={"type": "Team site (no group)"}, words="classic standalone",
)  # fmt: skip
sites.add(
    "sites-communication", "Communication", "Communication sites", "Usually the intranet: few write, everybody reads.",
    only={"type": "Communication site"}, words="intranet news",
)  # fmt: skip
sites.add(
    "sites-empty", "No files", "Sites with no files in them", "Set up, and never filled. Check before you remove one.",
    but={"type": "System"}, most={"files": 0}, words="empty unused",
)  # fmt: skip
sites.add(
    "sites-growing", "Growing", "Sites that grew the most this month", "Where the space is going.",
    least={"30-day-change": "1 MB"}, sort="-30-day-change", top=25, words="growth storage increase bigger",
    also=("storage",),
)  # fmt: skip
sites.add(
    "sites-shrinking", "Shrinking", "Sites that got smaller this month",
    "Tidying up, or something deleted by mistake? Files stay in the recycle bin for 93 days.",
    most={"30-day-change": "-1 MB"}, sort="30-day-change", words="deleted smaller decrease loss",
)  # fmt: skip

unused = topic("sites").family(
    "Unused sites", "Sites nobody has opened or changed for a while.", "sharepoint", "inactive-sites"
)
unused.add(
    "sites-unused", "90 days", "Sites not used for 90 days", "Never used counts too. Ask the owner before you archive.",
    words="inactive stale quiet dormant",
)  # fmt: skip
unused.add(
    "sites-unused-180", "6 months", "Sites not used for 6 months", "Agree with the owner what to keep.",
    age={"last-activity": "gt180"}, sort="last-activity", words="inactive stale 180 days",
)  # fmt: skip
unused.add(
    "sites-unused-year", "A year", "Sites not used for a year", "Ready to archive, once somebody says so.",
    age={"last-activity": "gt365"}, sort="last-activity", words="inactive stale archive old",
)  # fmt: skip
unused.add(
    "sites-never-used", "No use recorded", "Sites with no use recorded", "Microsoft has no last use for these.",
    age={"last-activity": "none"}, words="never inactive empty",
)  # fmt: skip
unused.add(
    "sites-unused-shared", "Still open outside", "Unused sites that can still be shared outside",
    "Nobody would notice who gets in. Turn sharing off.", table="all-sites",
    only={"external-sharing-on": "Yes"}, age={"last-activity": "gt90"}, sort="last-activity",
    words="inactive external stale", also=("sharing-settings",),
)  # fmt: skip

# -- Owners and administrators -------------------------------------------------------------------

owners = topic("site-owners").family(
    "Site owners", "Sites with nobody, or only one person, in charge.", "site-access", "sites-needing-an-owner"
)
owners.add(
    "sites-owner-problems", "All", "Sites that need an owner", "No owner, or only one.", words="ownerless orphaned",
)  # fmt: skip
owners.add(
    "sites-no-owner", "No owner", "Sites with no owner", "Nobody to approve access or say what can go.",
    only={"problem": "No owner"}, words="ownerless orphaned left",
)  # fmt: skip
owners.add(
    "sites-one-owner", "One owner", "Sites with only one owner", "One leaver away from having none.",
    only={"problem": "One owner"}, words="single",
)  # fmt: skip
owners.add(
    "sites-no-owner-quiet", "No owner, unused", "Unused sites with no owner",
    "Nobody uses it and nobody owns it: the first to archive.",
    only={"problem": "No owner"}, age={"last-activity": "gt90"}, sort="last-activity", words="ownerless inactive stale",
)  # fmt: skip
masters = topic("site-owners").family(
    "Site administrators", "Who has full control of whole sites.", "site-access", "site-administrators"
)
masters.add(
    "site-admins", "All", "Site administrators", "They can open and change everything on the site.",
    words="site collection admins full control",
)  # fmt: skip
masters.add(
    "site-admins-several", "Of several sites", "Who administers more than one site",
    "One stolen account would reach all of them.", least={"sites": 2}, sort="-sites",
    words="site collection admins full control most",
)  # fmt: skip

# -- Who can open sites --------------------------------------------------------------------------

reach = topic("site-access").family(
    "Access to each site", "Owners, members and guests of every site.", "site-access", "who-can-access-each-site"
)
reach.add(
    "site-access-all", "All", "Who can open each site", "How many people, and who's in charge.",
    words="permissions members access who has to a sharepoint site",
)  # fmt: skip
reach.add(
    "sites-open-to-everyone", "Open to everyone", "Sites open to everyone in the company",
    "Any member of staff can open what's in them.",
    only={"everyone-in-the-organisation": ["Yes", "Yes, including guests"]},
    words="all users except external public permissions",
)  # fmt: skip
reach.add(
    "sites-open-to-guests-too", "Everyone and guests", "Sites open to everyone, guests included",
    "Every guest you have can open these, whatever they were invited for.",
    only={"everyone-in-the-organisation": "Yes, including guests"}, words="all users external",
    also=("guest-access",),
)  # fmt: skip
reach.add(
    "sites-with-guests", "With guests", "Sites that guests can open", "Most guests first.",
    least={"guests": 1}, sort="-guests", words="external outside", also=("guest-access",),
)  # fmt: skip
reach.add(
    "sites-guests-sharing-off", "Guests, sharing off", "Sites that still have guests with sharing turned off",
    "Sharing was closed, but the people let in before it are still listed.",
    only={"external-sharing-on": "No"}, least={"guests": 1}, sort="-guests", words="external outside leftover",
    also=("guest-access",),
)  # fmt: skip
reach.add(
    "sites-access-unknown", "Not known", "Sites where we can't tell if everyone can get in",
    "Microsoft didn't say. Check these by hand.", only={"everyone-in-the-organisation": "Unknown"},
    words="unread missing",
)  # fmt: skip

grants = topic("site-access").family(
    "What each site grants", "Every person, group and link a site lets in.", "site-access", "access-by-site"
)
grants.add(
    "site-grants", "All", "Everything each site grants", "One line for each person, group or link.",
    words="permissions access",
)  # fmt: skip
grants.add(
    "site-grants-people", "One by one", "People given access to a site one by one",
    "Easy to forget, because no group lists them.", only={"how": ["Person", "Guest"]},
    words="direct individual unique permissions",
)  # fmt: skip
grants.add(
    "site-grants-groups", "Other groups", "Other groups that open a site",
    "Whoever is added to the group gets the site too.", only={"how": "Microsoft 365 or security group"},
    words="security group",
)  # fmt: skip
grants.add(
    "site-grants-links", "By link", "Sites opened by a sharing link", "Whoever has the link gets in this way.",
    only={"how": "Sharing link"}, words="share", also=("open-links",),
)  # fmt: skip
grants.add(
    "site-grants-outside", "Outside", "Access each site gives to people outside",
    "Guests, links and groups with guests in them.", only={"outside-the-organisation": "Yes"},
    words="external guests", also=("guest-access",),
)  # fmt: skip

inside = topic("site-access").family(
    "People in site groups", "Who is in each site's own groups.", "site-permissions", "who-has-access-to-each-site"
)
inside.add(
    "site-people", "All", "Everyone in each site's groups", "One line for each person or group.",
    words="sharepoint permissions members",
)  # fmt: skip
inside.add(
    "site-people-owners", "Owners", "Who is in each site's Owners group", "They decide who else gets in.",
    only={"role-on-the-site": "Owners"}, words="sharepoint full control", also=("site-owners",),
)  # fmt: skip
inside.add(
    "site-people-outside-owners", "Outside owners", "People outside who own a site",
    "They can let in anybody else. Move them to Members.",
    only={"role-on-the-site": "Owners", "outside-the-organisation": "Yes"}, words="external guests full control",
    also=("guest-access", "site-owners"),
)  # fmt: skip
inside.add(
    "site-people-everyone", "Everyone", "Site groups that let everyone in",
    "Which group on which site, and what it lets them do.", only={"type": "Everyone"},
    words="all users except external public",
)  # fmt: skip
inside.add(
    "site-people-security-groups", "Security groups", "Security groups used in site groups",
    "Check who is in the group as well.", only={"type": "Security group"}, words="nested access",
)  # fmt: skip
inside.add(
    "site-people-other-groups", "Extra groups", "People in extra groups made on a site",
    "Not the site's Owners, Members or Visitors. The name rarely says what it allows.",
    only={"role-on-the-site": "Other group"}, words="custom sharepoint permissions",
)  # fmt: skip

person = topic("site-access").family(
    "Sites for each person", "How many sites each person is in, and which.", "site-permissions", "access-by-person"
)
person.add(
    "sites-by-person", "All", "Which sites each person can open", "Through the sites' own groups.",
    words="user access permissions",
)  # fmt: skip
person.add(
    "sites-by-person-outside", "Outside", "Which sites each person outside can open",
    "Take off the ones whose work is done.", only={"outside-the-organisation": "Yes"}, words="external guests",
    also=("guest-access",),
)  # fmt: skip
person.add(
    "sites-by-person-most", "Most sites", "People who can open the most sites",
    "Access piles up as people move around.", sort="-sites", top=25, words="access creep",
)  # fmt: skip
person.add(
    "sites-by-person-owners", "Owners", "People who own a site, and which", "Who to ask about each one.",
    only={"highest-role": "Owners"}, sort="-sites", words="full control", also=("site-owners",),
)  # fmt: skip

groups = topic("site-access").family(
    "Site groups", "The groups inside SharePoint, and how many are in each.", "site-permissions", "sharepoint-groups"
)
groups.add(
    "site-groups", "All", "Every SharePoint group", "Its site, its role and who looks after it.", words="permissions",
)  # fmt: skip
groups.add(
    "site-groups-empty", "Empty", "SharePoint groups with nobody in them", "Usually safe to remove.",
    most={"people-and-groups-in-it": 0}, words="unused no members",
)  # fmt: skip
groups.add(
    "site-groups-hidden", "Hidden", "SharePoint groups that hide who is in them",
    "Only its owner can see. Change the group's setting to check it.",
    only={"people-and-groups-in-it": "Hidden by the group"}, words="membership unread",
)  # fmt: skip
groups.add(
    "site-groups-guests", "With guests", "SharePoint groups that have guests",
    "And which guests they are.", but={"guests": ["None", "Unknown"]}, words="external outside",
    also=("guest-access",),
)  # fmt: skip

# -- Libraries and lists -------------------------------------------------------------------------

libraries = topic("libraries").family(
    "All libraries", "Every document library, its size and last change.", "sharepoint-storage", "libraries"
)
libraries.add(
    "libraries", "All", "All document libraries", "Largest first.", words="folders documents storage",
)  # fmt: skip
libraries.add(
    "libraries-empty", "Empty", "Libraries with no files in them", "Made, and never used.",
    most={"files": 0}, words="unused",
)  # fmt: skip
libraries.add(
    "libraries-many-files", "Too big to sync", "Libraries too big to sync well",
    "300,000 files or more: Microsoft recommends syncing fewer.",
    least={"files": "300,000"}, sort="-files", words="onedrive sync slow limit items",
)  # fmt: skip
libraries.add(
    "libraries-untouched", "Unchanged for a year", "Libraries nobody has changed for a year",
    "People may still read them. Ask before you archive.",
    age={"last-change": "gt365"}, sort="last-change", words="stale old archive",
)  # fmt: skip
own = topic("libraries").family(
    "Own permissions", "What stopped following its site's permissions.", "site-permissions",
    "lists-and-libraries-with-their-own-permissions",
)  # fmt: skip
own.add(
    "libraries-own-permissions", "All", "Libraries and lists with their own permissions",
    "The site's groups don't say who can open these.", words="unique broken inheritance",
    also=("site-access",),
)  # fmt: skip
own.add(
    "subsites-own-permissions", "Subsites", "Subsites with their own permissions",
    "Older sites inside a site, with a door of their own.", table="subsites-with-their-own-permissions",
    words="unique broken inheritance classic",
)  # fmt: skip

# -- Storage -------------------------------------------------------------------------------------

space = topic("storage").family(
    "Storage by site", "What each site uses, and on what.", "sharepoint-storage", "sites-by-storage"
)
space.add(
    "site-storage", "All", "Storage used by each site", "Files, older versions and recycle bin.",
    words="space quota size gb sharepoint storage running out full",
)  # fmt: skip
space.add(
    "site-storage-own-limit", "Own limit", "Sites with a storage limit of their own",
    "They fill up before the company's storage does.", but={"site-limit": "Tenant storage"}, words="quota full",
)  # fmt: skip
space.add(
    "storage-parts", "What fills it", "What SharePoint storage is used for", "And how to get each part back.",
    table="where-the-space-goes", words="space quota free up breakdown sharepoint storage running out full",
)  # fmt: skip

old_versions = topic("old-versions").family(
    "Old versions",
    "Space used by earlier copies of files.",
    "sharepoint-storage",
    "files-with-the-most-version-history",
)
old_versions.add(
    "versions-files", "Files", "Files with the most space in old versions", "Often saved by AutoSave all day long.",
    words="version history space",
)  # fmt: skip
old_versions.add(
    "versions-files-500", "500 versions or more", "Files with 500 versions or more",
    "Set a version limit on their library.", least={"version": 500}, sort="-version", words="version history limit",
)  # fmt: skip
old_versions.add(
    "versions-libraries", "Libraries", "Libraries with over 1 GB of old versions", "Where a version limit frees most.",
    table="libraries", least={"older-versions": "1 GB"}, sort="-older-versions", words="version history limit space",
)  # fmt: skip
old_versions.add(
    "versions-sites", "Sites", "Sites with over 1 GB of old versions", "Largest first.",
    table="sites-by-storage", least={"older-versions": "1 GB"}, sort="-older-versions", words="version history space",
)  # fmt: skip

big = topic("big-old-files").family(
    "Largest files", "The files that take the most room.", "sharepoint-storage", "largest-files"
)
big.add(
    "files-largest", "All", "The largest files", "With who changed each one last.", words="biggest huge space over 1 gb"
)
big.add(
    "files-largest-zip", "ZIP files", "Large ZIP files", "Often a backup or an old copy of what's already here.",
    has={"file": ".zip"}, words="archive compressed backup",
)  # fmt: skip
big.add(
    "files-largest-pst", "Outlook files", "Large Outlook data files",
    "Old mailboxes saved as a PST. They sync badly, and nobody can search them.",
    has={"file": ".pst"}, words="pst email archive mail",
)  # fmt: skip
big.add(
    "files-largest-video", "Videos", "Large videos", "MP4 files, such as meeting recordings.",
    has={"file": ".mp4"}, words="mp4 recording media",
)  # fmt: skip
big.add(
    "folders-largest", "Folders", "The largest folders", "A folder inside another counts in both.",
    table="largest-folders", words="biggest directory space",
)  # fmt: skip
stale = topic("big-old-files").family(
    "Old files", "Large files nobody has changed for two years.", "sharepoint-storage",
    "largest-files-untouched-for-2-years",
)  # fmt: skip
stale.add(
    "files-untouched", "Files", "Large files not changed for two years", "Archive or delete, once the owner agrees.",
    words="stale old archive cleanup",
)  # fmt: skip
stale.add(
    "files-untouched-1gb", "Over 1 GB", "Files over 1 GB not changed for two years", "The quickest space to get back.",
    least={"size": "1 GB"}, sort="-size", words="stale old archive cleanup",
)  # fmt: skip
stale.add(
    "sites-untouched", "Sites", "Sites with over 1 GB of old files", "Not changed for two years. Largest first.",
    table="sites-by-storage", least={"untouched-2-years": "1 GB"}, sort="-untouched-2-years",
    words="stale old archive cleanup",
)  # fmt: skip

bins = topic("recycle-bins").family(
    "Recycle bins", "What's been deleted and still takes space.", "sharepoint-storage",
    "largest-items-in-recycle-bins",
)  # fmt: skip
bins.add(
    "recycled-files", "Largest items", "The largest things in recycle bins",
    "They leave by themselves 93 days after they were deleted.", words="deleted restore recover file files get back undelete lost",
)  # fmt: skip
bins.add(
    "recycled-files-lately", "Deleted lately", "Large things deleted in the last 30 days",
    "Was it meant? It can still be restored.", age={"deleted": "lt30"}, sort="-deleted",
    words="restore recover recent deleted a file files get back undelete lost",
)  # fmt: skip
bins.add(
    "recycled-files-going", "Going soonest", "Large deleted files that go for good soonest",
    "93 days after they were deleted, nobody can get them back.", sort="deleted", top=25,
    words="restore recover expire last chance",
)  # fmt: skip
bins.add(
    "recycled-sites", "Sites", "Sites with over 1 GB in the recycle bin", "Empty it to get the space back now.",
    table="sites-by-storage", least={"recycle-bin": "1 GB"}, sort="-recycle-bin", words="deleted space free up",
)  # fmt: skip
bins.add(
    "libraries-on-hold", "Kept by a hold", "Libraries kept by a retention hold",
    "Copies kept for a retention policy. They can't just be deleted.",
    table="libraries", has={"library": "Preservation Hold"}, words="legal retention preservation purview",
    also=("retention",),
)  # fmt: skip

# -- OneDrive ------------------------------------------------------------------------------------

drives = topic("onedrive").family(
    "All OneDrives", "Every OneDrive, its size and last use.", "onedrive", "all-onedrives"
)
drives.add("onedrives", "All", "All OneDrives", "Largest first.", words="personal storage files")
drives.add(
    "onedrives-empty", "Empty", "OneDrives with no files", "Are they saving everything on their computer?",
    most={"files": 0}, words="unused adoption",
)  # fmt: skip
drives.add(
    "onedrives-quiet", "90 days", "OneDrives not used for 90 days",
    "The person may have left, or save files somewhere else.",
    only={"account": "Enabled"}, age={"last-activity": "gt90"}, sort="last-activity", words="inactive unused stale",
)  # fmt: skip
drives.add(
    "onedrives-no-activity", "No active files", "OneDrives with no files used this month",
    "Nothing opened, changed or synced in 30 days.",
    only={"account": "Enabled"}, most={"active-files-30-days": 0}, words="inactive adoption",
)  # fmt: skip
drives.add(
    "onedrives-too-big-to-sync", "Too big to sync", "OneDrives too big to sync well",
    "300,000 files or more: Microsoft recommends syncing fewer.", least={"files": "300,000"}, sort="-files",
    words="sync slow limit items",
)  # fmt: skip
left = topic("onedrive").family(
    "OneDrives of people who left", "Files nobody is looking after.", "onedrive", "onedrives-of-people-who-ve-left",
    also=("leavers",),
)  # fmt: skip
left.add(
    "onedrives-leavers", "All", "OneDrives of people who have left", "Move what's needed before the account goes.",
    words="offboarding disabled deleted leaver",
)  # fmt: skip
left.add(
    "onedrives-deleted-people", "Account deleted", "OneDrives whose owner's account is deleted",
    "Microsoft deletes these after a set time. Act first.", only={"account": "Deleted"},
    words="offboarding retention leaver",
)  # fmt: skip
full = topic("onedrive").family(
    "Nearly full", "OneDrives about to run out of room.", "sharepoint-storage", "onedrives-nearly-full"
)
full.add(
    "onedrives-nearly-full", "People", "OneDrives that are nearly full", "New files stop syncing when it's full.",
    words="quota limit space 80",
)  # fmt: skip
full.add(
    "onedrives-nearly-full-files", "What fills them", "Largest files in nearly full OneDrives",
    "What to move or delete first.", table="largest-files-in-nearly-full-onedrives", words="quota space",
)  # fmt: skip
