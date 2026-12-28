"""Computers and phones: the apps Intune sends out, who gets each, and what's installed that didn't come from there."""

from __future__ import annotations

from .categories import topic

REPORT = "intune-app-details"

apps = topic("software").family("Apps in Intune", "The apps somebody added to Intune.", REPORT, "apps-in-intune")
apps.add(
    "intune-apps", "All", "Every app in Intune", "What each is, and who it's installed for or offered to.",
    words="deployed applications win32 msi store vpp packages deployment company portal assigned publisher",
)  # fmt: skip
apps.add(
    "intune-apps-nobody", "Nobody gets", "Apps in Intune that nobody gets", "Give each to somebody, or delete it.",
    only={"in-use": "No"}, words="unassigned not assigned unused clean up",
)  # fmt: skip
apps.add(
    "intune-apps-reach-nobody", "Empty groups", "Apps given only to groups with nobody in them",
    "It looks as if it's going out, and it isn't.", only={"in-use": "Yes", "reaches-somebody": "No"},
    words="empty deleted group broken assignment",
)  # fmt: skip
apps.add(
    "intune-apps-everyone", "Installed for all", "Apps Intune installs on everything",
    "A bad version of one of these is everywhere at once.", has={"installed-for": "All "},
    words="all devices all users required mandatory",
)  # fmt: skip
apps.add(
    "intune-apps-not-ready", "Not ready", "Apps in Intune that can't be installed yet",
    "Their file never finished uploading. Upload it again.", only={"ready-to-install": "No"},
    show=("ready-to-install",), words="failed upload content not published processing",
)  # fmt: skip
apps.add(
    "intune-apps-old", "Not changed in a year", "Installers in Intune not changed for a year",
    "Store apps update themselves. These stay on the version somebody uploaded.",
    only={
        "kind": ["Windows installer", "Windows installer (MSI)", "Windows app package", "Mac installer"]
        + ["Your own app", "From Intune's catalogue"]
    },
    age={"last-changed": "gt365"}, sort="last-changed", show=("version",), words="stale outdated old package",
)  # fmt: skip
sent = topic("software").family(
    "Versions sent by Intune", "What Intune installs, beside what computers have.", REPORT,
    "versions-sent-and-installed",
)  # fmt: skip
sent.add(
    "intune-apps-old-version", "Old version", "Apps Intune still sends an old version of",
    "Some computers here already have a newer one. Upload it, or new computers start out of date.",
    only={"older-than-installed": "Yes"}, words="outdated package win32 update version behind",
)  # fmt: skip
elsewhere = topic("software").family(
    "Software Intune doesn't send", "Widely used, and put there by hand or another tool.", REPORT,
    "software-intune-doesn-t-send",
)  # fmt: skip
elsewhere.add(
    "software-not-in-intune", "All", "Common software that Intune doesn't send",
    "Add the ones people need, so every computer gets the same version.",
    words="unmanaged installed by hand candidates package deploy win32",
)  # fmt: skip

given = topic("software").family("Who gets each app", "Each app with its groups.", REPORT, "who-gets-each-app")
given.add(
    "intune-app-groups", "All", "Who gets each app from Intune", "A row for each group, or for everybody.",
    words="assignments assigned required available uninstall targets",
)  # fmt: skip
given.add(
    "intune-app-groups-removed", "Removed", "Apps Intune takes off devices", "Who for, and whether that's still meant.",
    only={"what-happens": "Removed"}, words="uninstall remove block",
)  # fmt: skip
given.add(
    "intune-app-groups-deleted", "Deleted groups", "Apps given to a deleted group", "Take the group off the app.",
    only={"group-state": "Deleted"}, words="missing gone orphan",
)  # fmt: skip
groups = topic("software").family(
    "What each group gets", "The apps that come with being in a group.", REPORT, "groups-that-get-apps"
)
groups.add(
    "intune-app-group-list", "All", "Apps each group gets from Intune", "Look here before you change who's in one.",
    words="group membership assignment required available",
)  # fmt: skip

licences = topic("software").family(
    "Apple licences", "Apps bought in Apple Business Manager.", REPORT, "apple-licences"
)
licences.add(
    "apple-licences", "All", "Apple app licences bought and used", "Free apps need licences too.",
    words="vpp volume purchase apple business manager apps and books token",
)  # fmt: skip
licences.add(
    "apple-licences-short", "Running out", "Apple apps with five licences left or fewer",
    "Get more in Apple Business Manager before the next new phone.", most={"left": 5}, sort="left",
    words="vpp none left shortage exhausted", also=("renewals",),
)  # fmt: skip

settings = topic("policies").family(
    "Settings pushed into apps", "How Intune sets up an app before somebody opens it.", REPORT,
    "settings-pushed-into-apps",
)  # fmt: skip
settings.add(
    "app-settings", "All", "Settings Intune pushes into apps", "Which app, which settings, and who gets them.",
    words="app configuration policies managed devices managed apps outlook email profile edge homepage",
)  # fmt: skip
covered = topic("policies").family(
    "Phone apps and protection", "Which work apps a protection policy covers.", REPORT, "phone-apps-and-protection"
)
covered.add(
    "phone-apps-protected", "All", "Work apps on phones and what protects them",
    "On iPhones and on Android, with the policy that covers each.",
    words="mam app protection policy covered outlook teams onedrive edge office byod",
)  # fmt: skip
covered.add(
    "phone-apps-unprotected", "Not protected", "Work apps on phones that no policy protects",
    "Add them to an app protection policy, Outlook, Teams and OneDrive first.", only={"protected": "No"},
    words="mam missing app protection gap leak outlook teams onedrive",
)  # fmt: skip
