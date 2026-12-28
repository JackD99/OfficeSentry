"""Activity: who changed what in Intune, on Cloud PCs and in the systems Entra creates accounts in, for clients who have
been told it's kept. ``admin_log_tables.py`` has the rows."""

from __future__ import annotations

from ...adminlogs import words
from . import admin_log_tables  # noqa: F401  (declares the rows)
from .categories import topic

# -- Devices in Intune ---------------------------------------------------------------------------------------------

actions = topic("changes-devices").family(
    "Device actions in Intune",
    "Who wiped, locked, restarted or retired a device.",
    "intune-log-devices",
    "device-actions",
)
actions.add(
    "intune-devices", "All", "What was done to devices in Intune",
    "Every action on a computer or phone, and who asked for it.", words="audit log remote actions", also=("devices",),
)  # fmt: skip
actions.add(
    "intune-devices-wiped", "Wiped", "Devices wiped, and by whom", "Everything on it is gone. Check they meant to.",
    only={"change": words.WIPED}, words="erase factory reset fresh start lost stolen",
)  # fmt: skip
actions.add(
    "intune-devices-retired", "Retired or deleted", "Devices taken out of Intune, and by whom",
    "Nobody can wipe or update them now.", only={"change": [words.RETIRED, words.DELETED]},
    words="removed unmanaged offboard",
)  # fmt: skip
actions.add(
    "intune-devices-locked", "Locked or located", "Devices locked, located or given a new passcode",
    "What was done about a lost phone, and when.", only={"change": [words.LOCKED, words.LOCATED, words.PASSCODE]},
    words="lost mode stolen find pin remote lock",
)  # fmt: skip
actions.add(
    "intune-devices-restarted", "Restarted or synced", "Devices restarted, synced or renamed from Intune",
    "Who did what to this computer, and when.",
    only={"change": [words.RESTARTED, words.SHUT_DOWN, words.SYNCED, words.RENAMED]}, words="reboot shut down name",
)  # fmt: skip
actions.add(
    "intune-devices-keys", "Keys changed", "Recovery keys and local passwords changed from Intune",
    "Should follow whenever somebody has read one.", only={"change": [words.KEY_ROTATED, words.PASSWORD_ROTATED]},
    words="bitlocker rotated laps local admin", also=("encryption",),
)  # fmt: skip
actions.add(
    "intune-devices-many", "Many at once", "Many devices wiped, retired or deleted at once",
    "Ten or more in an hour. If nobody planned it, call the client now.", table="many-devices-at-once",
    words="mass bulk attack destructive",
)  # fmt: skip
actions.add(
    "intune-devices-failed", "Failed", "Device actions that didn't work", "What was asked for and refused.",
    table="device-actions-that-failed", words="errors denied",
)  # fmt: skip

# -- Intune's policies, apps and settings --------------------------------------------------------------------------

changes = topic("changes-devices").family(
    "Changes made in Intune",
    "Who changed a policy, an app, a script or a role.",
    "intune-log",
    "intune-changes",
)
changes.add(
    "intune-changes", "All", "Everything changed in Intune", "Every policy, app and setting, and who changed it.",
    words="audit log endpoint manager history",
)  # fmt: skip
changes.add(
    "intune-changes-compliance", "Compliance rules", "Who changed the compliance rules",
    "With what each rule was and is. An easier rule lets more devices in.", only={"part-of-intune": words.COMPLIANCE},
    words="policy weaker relaxed", also=("compliance",),
)  # fmt: skip
changes.add(
    "intune-changes-settings", "Device settings", "Who changed the settings devices get",
    "Which profile and which settings. Values are never kept.", only={"part-of-intune": words.SETTINGS},
    words="configuration profile settings catalog group policy", also=("policies",),
)  # fmt: skip
changes.add(
    "intune-changes-security", "Security settings", "Who changed antivirus, firewall or encryption settings",
    "Ask why, if one was deleted.", only={"part-of-intune": words.SECURITY},
    words="endpoint security baseline defender bitlocker",
)  # fmt: skip
changes.add(
    "intune-changes-who-for", "Who it's for", "Policies and apps given to different people",
    "Why a computer got a policy, or lost one.", only={"change": words.WHO_FOR},
    words="assignment assigned groups scope",
)  # fmt: skip
changes.add(
    "intune-changes-apps", "Apps", "Apps added, changed and deleted in Intune", "Who changed what gets installed.",
    only={"part-of-intune": words.APPS}, words="software deployment win32 store", also=("software",),
)  # fmt: skip
changes.add(
    "intune-changes-scripts", "Scripts", "Scripts added, changed and deleted",
    "A script runs on every computer it's given to. Know who wrote each.", only={"part-of-intune": words.SCRIPTS},
    words="powershell shell remediation code",
)  # fmt: skip
changes.add(
    "intune-changes-updates", "Windows updates", "Who changed when computers update",
    "Rings, feature and driver updates.",
    only={"part-of-intune": words.UPDATES}, words="update ring feature quality driver patch", also=("updates",),
)  # fmt: skip
changes.add(
    "intune-changes-app-protection", "App protection", "Who changed how work data is protected on phones",
    "What people can copy, save and open.", only={"part-of-intune": words.PROTECTION}, words="mam ios android byod",
)  # fmt: skip
changes.add(
    "intune-changes-enrolment", "Enrolment", "Who changed how devices are added",
    "Enrolment rules, Autopilot profiles and imported computers.", only={"part-of-intune": words.ENROLMENT},
    words="enrollment autopilot restrictions hardware hash",
)  # fmt: skip
changes.add(
    "intune-changes-roles", "Intune roles", "Who gave out or changed an Intune role",
    "These roles can wipe every device.", only={"part-of-intune": words.ROLES}, words="rbac permissions helpdesk admin",
    also=("changes-admin", "intune-admins"),
)  # fmt: skip
changes.add(
    "intune-changes-links", "Apple and Android", "Who changed the links to Apple and Google",
    "If one of these goes, phones stop being managed.", only={"part-of-intune": words.LINKS},
    words="apns push certificate vpp dep token managed google play",
)  # fmt: skip
changes.add(
    "intune-changes-approval", "Second admin", "Changes that needed a second admin",
    "Who set it up, who asked and who said yes.", only={"part-of-intune": words.APPROVAL},
    words="multi admin approval request approved",
)  # fmt: skip
changes.add(
    "intune-changes-by-app", "By an app", "Intune changes made by an app",
    "Another tool with this much control should be one you know.", only={"done-by": "App"},
    words="automation service principal rmm",
)  # fmt: skip

# -- Accounts in other systems -------------------------------------------------------------------------------------

elsewhere = topic("changes-accounts").family(
    "Accounts in other systems",
    "What Entra did by itself in the apps it creates accounts in.",
    "provisioning-log",
    "accounts-in-other-systems",
    also=("accounts-elsewhere",),
)
elsewhere.add(
    "provisioned-created", "Created", "Accounts Entra created in other apps",
    "Whether a starter got their account in each.", only={"change": words.MADE},
    words="provisioning scim joiner onboarding", also=("starters",),
)  # fmt: skip
elsewhere.add(
    "provisioned-removed", "Removed", "Accounts Entra switched off or removed in other apps",
    "Whether a leaver lost their account there too.",
    only={"change": [words.SWITCHED_OFF, words.MARKED, words.TAKEN_OUT]},
    words="deprovisioning scim leaver offboarding disabled", also=("leavers",),
)  # fmt: skip
elsewhere.add(
    "provisioned-failed", "Failed", "Accounts that couldn't be created or changed in an app",
    "They're missing or out of date there until it's put right.", table="accounts-that-didn-t-get-there",
    only={"what-happened": "Failed"}, words="provisioning errors scim sync",
)  # fmt: skip
elsewhere.add(
    "provisioned-left-out", "Left out", "People an app's sync leaves out",
    "Most aren't assigned to the app. Check nobody's missing who should be.", table="accounts-that-didn-t-get-there",
    only={"what-happened": "Left out"}, words="provisioning skipped scope filter",
)  # fmt: skip

# -- Cloud PCs -----------------------------------------------------------------------------------------------------

cloud = topic("changes-devices").family(
    "Cloud PC changes",
    "Who rebuilt or resized a Cloud PC, or changed how they're set up.",
    "cloud-pc-log",
    "cloud-pc-actions",
    also=("cloud-pcs",),
)
cloud.add(
    "cloud-pc-changes", "Cloud PCs", "What was done to Cloud PCs", "A rebuilt Cloud PC loses what was saved on it.",
    words="windows 365 reprovision resize restore audit",
)  # fmt: skip
cloud.add(
    "cloud-pc-settings-changed", "Settings", "Who changed how Cloud PCs are set up",
    "Policies, images, networks and what people may do.", table="cloud-pc-settings-changed",
    words="windows 365 provisioning policy image network user settings",
)  # fmt: skip
