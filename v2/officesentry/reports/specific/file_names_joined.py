"""Files by name and who last changed them, for staff alone (the rows: ``file_names_tables.py``)."""

from __future__ import annotations

from .categories import topic

changed = topic("sites").family(
    "Who last changed the files", "And which sites rest on people who have left.", "site-last-changed",
    "who-last-changed-the-files-on-each-site",
)  # fmt: skip
changed.add(
    "site-last-changed", "All", "Who last changed the files on each site",
    "Who to ask about a site. It says who changed each file last, not everybody who worked on it.",
    words="editors authors modified active busy who uses",
)  # fmt: skip
changed.add(
    "site-last-changed-left", "Left", "Sites that rest on people who have left",
    "They were the last to change half its files or more. Find each site a new owner, or archive it.",
    table="how-much-of-each-site-rests-on-people-who-have-left",
    least={"share-of-the-files": "50%"}, sort="-share-of-the-files",
    words="leavers abandoned orphaned former staff", also=("big-old-files",),
)  # fmt: skip

secrets = topic("file-kinds").family(
    "Names like passwords", "Where logins may be written down.", "library-secret-names",
    "files-named-like-passwords-or-keys",
)  # fmt: skip
secrets.add(
    "library-secret-names", "All", "Files in SharePoint named like passwords or keys",
    "Everybody who can open the site can open them. Going by the name, in English.",
    words="credentials logins secrets keepass certificate written down",
)  # fmt: skip
secrets.add(
    "library-secret-sites", "By site", "Sites with files named like passwords or keys", "Start with the most.",
    table="sites-with-files-named-like-passwords-or-keys", sort="-files", words="credentials logins secrets count",
)  # fmt: skip

files = topic("file-kinds").family(
    "Files worth a look", "Which ones, where, and who last changed them.", "notable-files",
    "largest-programs-archives-and-databases", also=("big-old-files",),
)  # fmt: skip
files.add(
    "notable-files", "All", "Largest programs, archives and databases", "What rarely belongs in SharePoint.",
    words="exe pst bak accdb which files",
)  # fmt: skip
files.add(
    "notable-files-programs", "Programs", "Largest programs and scripts in SharePoint",
    "Check that whoever put each one there meant to.", only={"kind": ["Programs", "Scripts"]}, sort="-size",
    words="exe msi ps1 bat installer malware",
)  # fmt: skip
files.add(
    "notable-files-archives", "Archives", "Largest mail archives and backups in SharePoint",
    "Bring a PST back into Outlook, and move a backup to backup storage.",
    only={"kind": ["Mail archives", "Backups and disk images"]}, sort="-size",
    words="pst ost bak vhdx iso space", also=("storage",),
)  # fmt: skip
files.add(
    "notable-files-databases", "Databases", "Largest databases in SharePoint",
    "Two people opening a synced copy can damage one. Ask who still uses it.", only={"kind": "Databases"},
    sort="-size", words="access accdb quickbooks qbw",
)  # fmt: skip
files.add(
    "files-long-paths", "Long paths", "Files with paths over 400 letters",
    "They may not open, sync or move. Shorten the folder names.", table="files-with-paths-over-400-letters",
    sort="-letters", words="file name length limit sync error", also=("libraries",),
)  # fmt: skip
