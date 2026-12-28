"""Sharing: links, shared files, who shares, and which people and companies outside can get in."""

from __future__ import annotations

from .categories import topic

# -- Open links ----------------------------------------------------------------------------------

anyone = topic("open-links").family(
    "Links anyone can open", "Files and folders open to whoever has the link.", "shared-files", "shared-with-anyone"
)
anyone.add(
    "anyone-links", "All", "Everything shared with an anyone link", "No sign-in needed, and links get passed on.",
    words="anonymous public external files anyone can open links sharepoint onedrive",
)  # fmt: skip
anyone.add(
    "anyone-links-edit", "Can edit", "Anyone links that allow editing", "A stranger could change or replace the file.",
    only={"access": "Edit"}, words="anonymous public external write",
)  # fmt: skip
anyone.add(
    "anyone-links-forever", "Never expire", "Anyone links that never expire", "Set an end date on each one.",
    only={"expires": "Never"}, words="anonymous public no expiry",
)  # fmt: skip
anyone.add(
    "anyone-links-no-password", "No password", "Anyone links with no password", "Having the link is enough.",
    only={"password": "No"}, words="anonymous public unprotected",
)  # fmt: skip
anyone.add(
    "anyone-links-folders", "Whole folders", "Whole folders shared with an anyone link",
    "Whatever is added later is shared too.", has={"file-or-folder": "(folder)"}, words="anonymous public",
)  # fmt: skip
anyone.add(
    "anyone-links-old-files", "Old files", "Anyone links to files not changed for a year",
    "Probably finished with. Remove the link.", age={"last-modified": "gt365"}, sort="last-modified",
    words="anonymous stale forgotten",
)  # fmt: skip
anyone.add(
    "anyone-links-onedrive", "In OneDrive", "Anyone links to files in someone's OneDrive",
    "They outlast the project, and sometimes the person.", has={"location": "OneDrive of"},
    words="anonymous personal", also=("onedrive",),
)  # fmt: skip

ending = topic("open-links").family(
    "Links with an end date", "Sharing that stops soon, or already has.", "file-permissions", "links-expiring"
)
ending.add(
    "links-ending", "All", "Links that end soon or have ended", "The next 30 days, and those already over.",
    words="expiring expiry expired",
)  # fmt: skip
ending.add(
    "links-ending-week", "Within 7 days", "Links that end within 7 days", "Does anybody still need it?",
    only={"status": "Expires soon"}, most={"days-left": 7}, sort="days-left", words="expiring expiry",
)  # fmt: skip
ending.add(
    "links-ended", "Ended", "Links that have ended", "They open nothing now. Remove them to keep the list honest.",
    only={"status": "Expired"}, words="expired cleanup",
)  # fmt: skip

company = topic("open-links").family(
    "Links for the whole company", "What any member of staff can open with the link.", "shared-files",
    "shared-with-the-whole-organisation",
)  # fmt: skip
company.add(
    "company-links", "All", "Everything shared with the whole company", "Fine for policies, not for payroll.",
    words="organisation-wide internal everyone",
)  # fmt: skip
company.add(
    "company-links-edit", "Can edit", "Company links that allow editing", "Any member of staff could change it.",
    only={"access": "Edit"}, words="organisation-wide internal write",
)  # fmt: skip

# -- Shared files --------------------------------------------------------------------------------

items = topic("shared-files").family(
    "Shared files and folders", "Everything that has been shared by itself.", "file-permissions", "files-and-folders"
)
items.add(
    "shared-items", "All", "Every shared file and folder", "Who it's shared with, by whom and since when.",
    words="permissions access",
)  # fmt: skip
items.add(
    "shared-folders", "Folders", "Shared folders", "Everything put in them later is shared too.",
    has={"file-or-folder": "(folder)"}, words="permissions directory",
)  # fmt: skip
items.add(
    "shared-items-onedrive", "In OneDrive", "Files shared from someone's OneDrive",
    "Work that may belong on a shared site.", has={"location": "OneDrive of"}, words="personal",
    also=("onedrive",),
)  # fmt: skip
items.add(
    "shared-items-old", "Over a year ago", "Files shared over a year ago", "Is it still needed?",
    age={"shared-on": "gt365"}, sort="shared-on", words="stale old review",
)  # fmt: skip

fresh = topic("shared-files").family(
    "Shared lately", "What was shared in the last 30 days.", "file-permissions", "newly-shared"
)
fresh.add("shared-lately", "All", "Files shared in the last 30 days", "Newest first.", words="new recent")
fresh.add(
    "shared-lately-outside", "Outside", "Files shared with people outside in the last 30 days",
    "Did each one mean to?", has={"shared-with": "(outside)"}, words="new recent external",
    also=("outside-people",),
)  # fmt: skip
fresh.add(
    "shared-lately-anyone", "Anyone", "New anyone links in the last 30 days", "Open to whoever gets the link.",
    has={"shared-with": "Anyone with the link"}, words="new recent anonymous public", also=("open-links",),
)  # fmt: skip

access = topic("shared-files").family(
    "Who can open each file", "One line for each person, group or link.", "file-permissions", "who-can-access-what"
)
access.add(
    "file-access", "All", "Who can open each shared file", "How they got in, and what they can do.",
    words="permissions grants who can open this file has access",
)  # fmt: skip
access.add(
    "file-access-direct", "Without a link", "Access given to a file without a link",
    "Given by name on the file itself, so removing the link changes nothing.", only={"how": "Direct"},
    words="permissions direct grants",
)  # fmt: skip
access.add(
    "file-access-edit", "Can edit", "Everyone who can edit a shared file", "People, groups and links.",
    only={"can": "Edit"}, words="permissions write change",
)  # fmt: skip
access.add(
    "file-access-outside-edit", "Outside, can edit", "People outside who can edit a file",
    "Could they manage with viewing it?", only={"can": "Edit", "outside": "Yes"}, words="external write permissions",
    also=("outside-people",),
)  # fmt: skip
access.add(
    "file-access-outside-forever", "Outside, no end", "Access from outside that never ends",
    "Set an end date, or take it away.", only={"outside": "Yes", "expires": "Never"}, words="external expiry",
    also=("outside-people",),
)  # fmt: skip

named = topic("shared-files").family(
    "Shared with people outside", "Files sent to named people outside.", "shared-files",
    "shared-with-people-outside-the-organisation",
)  # fmt: skip
named.add(
    "shared-outside", "All", "Files shared with named people outside", "Check each one still needs it.",
    words="external guests",
)  # fmt: skip
named.add(
    "shared-outside-folders", "Folders", "Folders shared with named people outside",
    "They see whatever is added later.", has={"file-or-folder": "(folder)"}, words="external guests directory",
)  # fmt: skip
named.add(
    "shared-outside-old", "Old files", "Files shared outside and not changed for a year",
    "The work is probably over.", age={"last-modified": "gt365"}, sort="last-modified", words="external stale",
)  # fmt: skip

# -- Who shares, and where -----------------------------------------------------------------------

sharers = topic("who-shares").family(
    "Sharing from OneDrive", "Who shares files out of their own OneDrive.", "onedrive", "sharing-by-person",
    also=("onedrive",),
)  # fmt: skip
sharers.add(
    "onedrive-sharers", "All", "What each person shares from OneDrive", "Links, people outside and company-wide.",
    words="user sharing",
)  # fmt: skip
sharers.add(
    "onedrive-sharers-anyone", "Anyone links", "People with anyone links in their OneDrive",
    "Ask them to share with named people.", least={"anyone-links": 1}, sort="-anyone-links",
    words="anonymous public user",
)  # fmt: skip
sharers.add(
    "onedrive-sharers-outside", "Outside", "People who share their OneDrive files outside",
    "And who they share with.", but={"people-outside": "None"}, words="external user",
)  # fmt: skip
where = topic("who-shares").family(
    "Sharing links by site", "How many links each shared site has.", "sharepoint",
    "sites-shared-outside-the-organisation",
)  # fmt: skip
where.add(
    "site-links", "All", "Sites shared outside, and their links", "As Microsoft counts them.",
    words="external links count", also=("sites",),
)  # fmt: skip
where.add(
    "site-links-anyone", "Anyone links", "Sites with anyone links", "Most links first.",
    least={"anyone-links": 1}, sort="-anyone-links", words="anonymous public count", also=("open-links",),
)  # fmt: skip
where.add(
    "site-links-guests", "Guest links", "Sites with links for guests", "Most links first.",
    least={"guest-links": 1}, sort="-guest-links", words="external count",
)  # fmt: skip

# -- People and companies outside ----------------------------------------------------------------

strangers = topic("outside-people").family(
    "What people outside have", "Every way in, for each person outside.", "outside-organisations",
    "what-each-person-has",
)  # fmt: skip
strangers.add(
    "outside-people", "All", "Everything each person outside can reach", "One line for each way in.",
    words="external guests supplier contractor access suppliers contractors what can they see",
)  # fmt: skip
strangers.add(
    "outside-people-files", "Files", "People outside who can open files", "And how many each can open.",
    only={"through": "Files and folders"}, words="external shared", also=("shared-files",),
)  # fmt: skip
strangers.add(
    "outside-people-sites", "Sites", "People outside who can open sites", "And which ones.",
    only={"through": "SharePoint sites"}, words="external sharepoint", also=("site-access",),
)  # fmt: skip
strangers.add(
    "outside-people-channels", "Channels", "People outside in private or shared channels",
    "The team's own member list doesn't show them.", only={"through": "Private and shared channels"},
    words="external teams", also=("channels",),
)  # fmt: skip
strangers.add(
    "outside-people-personal", "Personal addresses", "People outside on personal addresses",
    "Gmail, Outlook.com and the like. No company looks after these.", table="personal-addresses",
    words="gmail hotmail yahoo home external",
)  # fmt: skip
opened = topic("outside-people").family(
    "Files each person can open", "How many shared files everyone has.", "file-permissions", "access-by-person"
)
opened.add(
    "files-by-person", "All", "How many shared files each person can open", "People outside first.",
    words="user access permissions", also=("shared-files",),
)  # fmt: skip
opened.add(
    "files-by-person-outside", "Outside", "Shared files each person outside can open",
    "Most files first.", only={"type": "Guest or outside address"}, sort="-files-and-folders",
    words="external guests access",
)  # fmt: skip
opened.add(
    "files-by-person-staff", "Staff", "Shared files each member of staff can open",
    "Only what was shared by itself, not whole sites.", only={"type": "Member"}, sort="-files-and-folders",
    words="user access permissions",
)  # fmt: skip

firms = topic("other-organisations").family(
    "Other organisations", "Which companies can reach something here.", "outside-organisations",
    "outside-organisations",
)  # fmt: skip
firms.add(
    "outside-companies", "All", "Every other organisation with access", "Through accounts, files, teams or email.",
    words="external supplier partner domain",
)  # fmt: skip
firms.add(
    "outside-companies-edit", "Can edit files", "Organisations that can edit files here", "Most files first.",
    least={"of-them-can-edit": 1}, sort="-of-them-can-edit", words="external supplier write",
)  # fmt: skip
firms.add(
    "outside-companies-quiet", "Not used", "Organisations nobody has signed in from for 90 days",
    "The contract may be over. Take their access away.", has={"status": "No account used for"},
    words="external inactive stale",
)  # fmt: skip
firms.add(
    "outside-companies-no-account", "No account", "Organisations let in without a guest account",
    "They won't be in your list of guests.", only={"status": "No account here"}, words="external links supplier",
)  # fmt: skip

# -- Settings ------------------------------------------------------------------------------------

allowed = topic("sharing-settings").family(
    "Sharing on each site", "Which sites can be shared outside at all.", "sharepoint", "all-sites"
)
allowed.add(
    "sites-sharing-on", "Allowed", "Sites that can be shared outside", "Turn it off where nobody needs it.",
    only={"external-sharing-on": "Yes"}, words="external sharing enabled", also=("sites",),
)  # fmt: skip
allowed.add(
    "sites-sharing-off", "Not allowed", "Sites that can't be shared outside", "Closed, whatever the company allows.",
    only={"external-sharing-on": "No"}, words="external sharing disabled blocked",
)  # fmt: skip
