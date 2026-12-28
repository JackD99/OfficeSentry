"""What's in the client's libraries, the versions they keep, and the settings behind them (the rows:
``libraries_tables.py``)."""

from __future__ import annotations

from .categories import topic

kinds = topic("file-kinds").family(
    "Kinds of file", "What people keep in SharePoint, and where.", "file-kinds", "kinds-of-file", also=("storage",)
)
kinds.add("file-kinds", "All", "Kinds of file in SharePoint", "How many, and how much room.", words="types extensions")
kinds.add(
    "file-kinds-sites", "By site", "Kinds of file on each site", "What each site is mostly used for.",
    table="kinds-of-file-on-each-site", words="types extensions",
)  # fmt: skip
kinds.add(
    "file-kinds-media", "Video, sound, pictures", "Sites with the most video, sound and pictures",
    "Often the quickest space to get back.", table="kinds-of-file-on-each-site",
    only={"kind": ["Video", "Audio", "Pictures"]}, sort="-size", words="media mp4 photos recordings",
)  # fmt: skip
kinds.add(
    "file-kinds-old-office", "Old Office files", "Sites with old Office files",
    "Saved as .doc, .xls or .ppt. Two people can't work in one together.", table="kinds-of-file-on-each-site",
    only={"kind": "Old Office files"}, sort="-files", words="legacy 97 2003 convert coauthoring autosave",
)  # fmt: skip
kinds.add(
    "file-kinds-mail", "Mail archives", "Sites with Outlook data files",
    "Whole mailboxes saved as a PST or OST. Bring them back into Outlook, then delete them.",
    table="kinds-of-file-on-each-site", only={"kind": "Mail archives"}, sort="-size", words="pst ost import",
)  # fmt: skip
kinds.add(
    "file-kinds-backups", "Backups", "Sites with backups and disk images",
    "Large, never opened, and better kept in backup storage.", table="kinds-of-file-on-each-site",
    only={"kind": "Backups and disk images"}, sort="-size", words="bak vhdx iso vmdk",
)  # fmt: skip
kinds.add(
    "file-kinds-zip", "Zipped files", "Sites with zipped files", "Often a copy of files that are there already.",
    table="kinds-of-file-on-each-site", only={"kind": "Zipped files"}, sort="-size", words="zip rar 7z compressed",
)  # fmt: skip
kinds.add(
    "file-kinds-programs", "Programs and scripts", "Sites with programs and scripts",
    "Files that can run. Check somebody means to share them this way.", table="kinds-of-file-on-each-site",
    only={"kind": ["Programs", "Scripts"]}, sort="-files", words="exe msi ps1 bat malware installer",
)  # fmt: skip
kinds.add(
    "file-kinds-databases", "Databases", "Sites with database files",
    "Access, QuickBooks and the like. They get damaged when two people open a synced copy.",
    table="kinds-of-file-on-each-site", only={"kind": "Databases"}, sort="-files", words="accdb mdb qbw sql",
)  # fmt: skip
kinds.add(
    "file-kinds-drawings", "Drawings", "Sites with drawings and design files",
    "CAD files often link to each other, and the links can break when they're synced.",
    table="kinds-of-file-on-each-site", only={"kind": "Drawings and design"}, sort="-size", words="cad dwg autocad",
)  # fmt: skip
kinds.add(
    "file-endings", "Every ending", "Every file ending in SharePoint", "Such as .docx and .pdf, commonest first.",
    table="file-endings", words="extensions types",
)  # fmt: skip
kinds.add(
    "file-endings-odd", "Unusual endings", "Unusual file endings",
    "Usually from one trade's own program. A lot of one you've never seen can be a sign of ransomware.",
    table="file-endings", only={"kind": "Everything else"}, sort="-files", words="unknown extensions encrypted",
)  # fmt: skip

ages = topic("big-old-files").family(
    "Age and size of files", "How much is old, and what the space is made of.", "file-ages", "files-by-age",
    also=("storage",),
)  # fmt: skip
ages.add("files-by-age", "By age", "Files by age", "By when each was last changed.", words="old stale years archive")
ages.add(
    "files-by-size", "By size", "Files by size", "Many small ones, or a few very large?", table="files-by-size",
    words="large small",
)  # fmt: skip
ages.add(
    "libraries-mostly-old", "Mostly old", "Libraries that are mostly old files",
    "Over half the space hasn't been changed for three years.", table="age-size-and-paths-in-each-library",
    least={"share-of-the-space": "51%"}, sort="-not-changed-for-3-years", words="stale archive retention",
    also=("libraries",),
)  # fmt: skip
ages.add(
    "libraries-seven-years", "Over 7 years", "Libraries with files over seven years old",
    "Past the time many records have to be kept. Check yours before anything goes.",
    table="age-size-and-paths-in-each-library", least={"files-that-old": 1}, sort="-not-changed-for-7-years",
    words="retention gdpr delete old", also=("libraries",),
)  # fmt: skip
ages.add(
    "libraries-empty-files", "Empty files", "Libraries with empty files", "They may be uploads that failed.",
    table="age-size-and-paths-in-each-library", least={"empty-files": 1}, sort="-empty-files", words="zero 0 bytes kb",
    also=("libraries",),
)  # fmt: skip

paths = topic("libraries").family(
    "Long paths", "Folders and names too long for SharePoint.", "file-ages", "age-size-and-paths-in-each-library"
)
paths.add(
    "libraries-long-paths", "Too long", "Libraries with paths over 400 letters",
    "These files may not open, sync or move. Shorten the folder names.", least={"paths-over-400-letters": 1},
    sort="-paths-over-400-letters", words="file name length limit sync error",
)  # fmt: skip
paths.add(
    "libraries-nearly-long", "Nearly", "Libraries with paths close to 400 letters",
    "One more folder, or a longer name, and they stop working.", least={"paths-of-350-to-400": 1},
    sort="-paths-of-350-to-400", words="file name length limit sync error",
)  # fmt: skip

versions = topic("old-versions").family(
    "Version limits", "How many older copies each library keeps.", "library-versions",
    "how-many-versions-each-library-keeps", also=("libraries",),
)  # fmt: skip
versions.add(
    "library-versions", "All", "How many versions each library keeps", "And whether it uses drafts.",
    words="version history settings limit",
)  # fmt: skip
versions.add(
    "library-versions-off", "None kept", "Libraries that keep no older versions",
    "A file that's overwritten here can't be put back.", only={"keeps-older-versions": "No"},
    words="version history off ransomware",
)  # fmt: skip
versions.add(
    "library-versions-few", "Fewer than 100", "Libraries that keep fewer than 100 versions",
    "Microsoft advises 100 or more. AutoSave can use up a few in a day.",
    only={"keeps-older-versions": "Yes"}, most={"at-most": 99}, sort="at-most", words="history limit ransomware",
)  # fmt: skip
versions.add(
    "library-versions-many", "Over 500", "Libraries that keep over 500 versions",
    "More than Microsoft's usual. Each one takes up storage.", least={"at-most": 501}, sort="-at-most",
    words="version history limit space",
)  # fmt: skip
versions.add(
    "library-versions-drafts", "Drafts", "Libraries that use drafts",
    "“I can't see your file” is often because nobody has published it yet.", only={"drafts": "Yes"},
    words="minor versions publish check in approval",
)  # fmt: skip

settings = topic("sites").family(
    "SharePoint settings", "How SharePoint and OneDrive are set up.", "file-settings",
    "sharepoint-and-onedrive-settings",
)  # fmt: skip
settings.add(
    "file-settings", "All", "SharePoint and OneDrive settings", "And what each one means.", words="admin centre tenant"
)
settings.add(
    "file-settings-sites", "Sites", "Settings for sites", "Who can make one, storage and signing out.",
    only={"area": "Sites"}, words="create site idle sign out storage limit legacy authentication",
)  # fmt: skip
settings.add(
    "file-settings-sync", "Syncing", "Settings for syncing files", "Which computers can sync, and what's left out.",
    only={"area": "Syncing"}, words="onedrive app domain joined mac excluded", also=("onedrive",),
)  # fmt: skip
settings.add(
    "file-settings-onedrive", "OneDrive", "Settings for OneDrive", "Space, and how long a leaver's is kept.",
    only={"area": "OneDrive"}, words="retention quota deleted user", also=("onedrive",),
)  # fmt: skip

kept = topic("onedrive").family(
    "When leavers' OneDrives go", "The day each one is due to be deleted.", "onedrive-kept",
    "leavers-onedrives-and-when-they-go", also=("leavers",),
)  # fmt: skip
kept.add(
    "onedrive-kept", "All", "When each leaver's OneDrive goes", "For accounts deleted in the last 30 days.",
    words="retention offboarding deleted user",
)  # fmt: skip
kept.add(
    "onedrive-kept-week", "This week", "Leavers' OneDrives that go this week", "Move what's needed now.",
    most={"days-left": 7}, sort="days-left", words="retention offboarding deleted user urgent",
)  # fmt: skip
