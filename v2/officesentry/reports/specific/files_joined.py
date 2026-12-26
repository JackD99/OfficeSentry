"""Sites, storage, OneDrives and sharing, put together with whose they are (the rows: ``files_tables.py``)."""

from __future__ import annotations

from .categories import topic

owners = topic("site-owners").family(
    "Who owns each site", "Each owner, their department and if they still work here.", "site-owner-people",
    "owners-of-each-site",
)  # fmt: skip
owners.add("site-owners", "All", "Who owns each site", "One line for each owner.", words="ownership department manager")
owners.add(
    "site-owners-left", "Left", "Site owners who have left",
    "Their account is blocked or gone. Ask their manager who takes over.",
    only={"account": ["Blocked", "Deleted"]}, words="leavers disabled handover", also=("leavers",),
)  # fmt: skip
owners.add(
    "site-owners-outside", "From outside", "Sites owned by someone from outside", "They can let other people in.",
    only={"account": ["From outside", "No account here"]}, words="guest external owner", also=("guest-access",),
)  # fmt: skip
owners.add(
    "site-owners-only", "Only owner", "People who are a site's only owner", "Add a second owner before they leave.",
    table="people-who-own-sites", least={"only-owner-of": 1}, sort="-only-owner-of", words="single sole risk",
)  # fmt: skip

admins = topic("site-owners").family(
    "Administrators of each site", "Who has full control, and if they still work here.", "site-admin-people",
    "administrators-of-each-site",
)  # fmt: skip
admins.add(
    "site-admins-each", "All", "Administrators of each site", "One line for each.", words="full control collection"
)
admins.add(
    "site-admins-left", "Left", "Site administrators who have left", "Take them off before the account is used again.",
    only={"account": ["Blocked", "Deleted"]}, words="leavers disabled", also=("leavers",),
)  # fmt: skip
admins.add(
    "site-admins-outside", "From outside", "Site administrators from outside", "They have full control of the site.",
    only={"account": ["From outside", "No account here"]}, words="guest external", also=("guest-access",),
)  # fmt: skip
admins.add(
    "site-admins-groups", "Groups", "Groups that administer a site", "Everyone in the group has full control.",
    only={"kind": "Group or role"}, words="security group role nested",
)  # fmt: skip

protection = topic("sharing-settings").family(
    "How each site is protected", "Labels, sharing, and what personal computers can do.", "site-protection",
    "how-each-site-is-protected",
)  # fmt: skip
protection.add("site-protection", "All", "How each site is protected", "Its label, and its rules.", words="security")
protection.add(
    "sites-no-label", "No label", "Sites with no sensitivity label", "Label the ones that hold private files first.",
    only={"sensitivity-label": "None"}, words="unlabelled purview classification",
)  # fmt: skip
protection.add(
    "sites-labelled-shared", "Label, and shared", "Labelled sites that can be shared outside",
    "Check the label is meant to allow it.", only={"sensitivity-label": "Set"}, but={"external-sharing": "Off"},
    words="purview classification external",
)  # fmt: skip
protection.add(
    "sites-any-computer", "Any computer", "Sites whose files can be saved on any computer",
    "People can download and sync them at home.", only={"on-devices-you-don-t-manage": "Full access"},
    words="unmanaged personal device byod download",
)  # fmt: skip

space = topic("storage").family(
    "Space you could get back", "Old versions and recycle bins on each site.", "site-space", "space-you-could-get-back"
)
space.add(
    "space-to-free", "By site", "Space you could get back on each site", "Without losing a file as it is now.",
    words="clean up reclaim quota full versions recycle bin", also=("old-versions", "recycle-bins"),
)  # fmt: skip
space.add(
    "storage-by-kind", "By kind of site", "Storage by kind of site", "Teams' sites, communication sites and the rest.",
    table="storage-by-kind-of-site", words="type template team communication",
)  # fmt: skip

drives = topic("onedrive").family(
    "Everybody's OneDrive", "Who has one, and who should.", "onedrive-people", "everybody-s-onedrive"
)
drives.add("onedrive-people", "All", "Everybody's OneDrive", "With their department and manager.", words="staff list")
drives.add(
    "onedrive-none", "None yet", "People with a licence but no OneDrive", "Their files may only be on their computer.",
    only={"onedrive": "No", "account": "Can sign in"}, sort="department", words="never opened not set up backup",
)  # fmt: skip
drives.add(
    "onedrive-no-licence", "No licence", "OneDrives with no licence behind them",
    "Microsoft normally archives these after 93 days. Move what's needed first.",
    only={"onedrive": "Yes", "licence-for-it": "No"}, sort="-storage-used", words="unlicensed archive",
)  # fmt: skip
drives.add(
    "onedrive-own-limit", "Different limit", "OneDrives with more or less space than most", "Check each is on purpose.",
    only={"limit-differs": "Yes"}, sort="-limit", words="quota size",
)  # fmt: skip
drives.add(
    "onedrive-leavers-shared", "Left, still shared", "Leavers' OneDrives still shared outside",
    "People outside can still open these files.", only={"account": ["Blocked", "Deleted"]},
    least={"items-shared-outside": 1}, sort="-items-shared-outside", words="disabled external links",
    also=("leavers", "shared-files"),
)  # fmt: skip
drives.add(
    "onedrive-departments", "By department", "OneDrive use by department", "Where people still need help to start.",
    table="onedrive-by-department", words="adoption uptake",
)  # fmt: skip

sharers = topic("who-shares").family(
    "Who shares files",
    "How much each person shares, inside and outside.",
    "sharing-people",
    "what-each-person-has-shared",
)
sharers.add("sharers", "All", "What each person has shared", "From sites and OneDrive together.", words="sharing staff")
sharers.add(
    "sharers-outside", "Outside", "People who share the most outside", "Ask what they share, and who with.",
    least={"shared-outside": 1}, sort="-shared-outside", words="external top",
)  # fmt: skip
sharers.add(
    "sharers-left", "Left", "Files still shared outside by people who have left", "Nobody is watching these.",
    only={"account": ["Blocked", "Deleted"]}, least={"shared-outside": 1}, sort="-shared-outside",
    words="disabled leavers links", also=("leavers",),
)  # fmt: skip
sharers.add(
    "sharing-departments", "By department", "Sharing by department", "Which parts of the business rely on it.",
    table="sharing-by-department", words="team external",
)  # fmt: skip

blocked = topic("shared-files").family(
    "Shared with blocked accounts", "Files somebody could open again if unblocked.", "blocked-file-access",
    "files-shared-with-blocked-accounts", also=("leavers",),
)  # fmt: skip
blocked.add(
    "files-blocked-accounts", "All", "Files shared with blocked accounts", "Take the access away while you remember.",
    words="disabled leavers permissions",
)  # fmt: skip

places = topic("who-shares").family(
    "Where sharing happens", "Which libraries and sites are shared outside.", "sharing-places", "sharing-by-library"
)
places.add(
    "sharing-libraries", "Libraries", "Libraries with files shared outside", "The busiest first.",
    least={"shared-outside": 1}, sort="-shared-outside", words="external document library",
)  # fmt: skip
places.add(
    "sites-sharing-not-used", "Allowed, not used", "Sites that allow outside sharing but don't use it",
    "Turn it off here and nobody should notice.", table="sites-that-allow-outside-sharing", only={"in-use": "No"},
    words="external disable tighten", also=("sharing-settings",),
)  # fmt: skip

domains = topic("sharing-settings").family(
    "Allowed and blocked domains", "Who files may be shared with.", "sharing-domains", "domains-in-the-sharing-settings"
)
domains.add(
    "sharing-domains", "All", "Domains in the sharing settings", "And what's shared with each.", words="allow list"
)
domains.add(
    "sharing-domains-broken", "Against the rule", "Files shared with a domain the settings rule out",
    "Shared before the rule, and still open.", but={"rule": "Allowed"}, least={"items-shared-with-it": 1},
    words="blocked not allowed external", also=("shared-files",),
)  # fmt: skip
