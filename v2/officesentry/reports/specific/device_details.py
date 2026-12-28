"""Computers and phones, one by one: what each is, what it runs, whose it is and which records are left over."""

from __future__ import annotations

from .categories import topic

REPORT, EVERY, RECORDS = "device-details", "managed-devices-in-detail", "device-records-in-detail"

# -- What each device is ---------------------------------------------------------------------------

kinds = topic("devices").family(
    "Every device in detail", "Everything known about each managed device, in one row.", REPORT, EVERY
)
kinds.add(
    "device-details", "All", "Every managed device in detail",
    "Make, model, serial number, protection and problems, side by side.",
    words="asset register inventory hardware full list export windows mac macs macos iphone ipad android phones tablets who has person owner laptops desktops virtual machines company healthy of all devices computers serial",
)  # fmt: skip
kinds.add(
    "device-details-servers", "Servers", "Servers in Intune",
    "Intune isn't made for servers. Check that each one is meant to be there.", only={"kind": "Server"},
    words="windows server",
)  # fmt: skip
kinds.add(
    "device-details-not-returned", "Never came back", "Devices that never checked in after they were set up",
    "Enrolled over a week ago and not heard from since that day. Setting them up may have failed.",
    only={"never-came-back": "Yes"}, show=("enrolled",), words="failed enrolment stuck never synced",
    also=("compliance",),
)  # fmt: skip
kinds.add(
    "device-details-exchange", "Exchange only", "Devices only Exchange manages",
    "Old mail rules look after these, not Intune, so Intune's policies don't reach them.",
    only={"managed-by": "Exchange only"}, show=("managed-by",), words="eas activesync",
)  # fmt: skip
kinds.add(
    "device-details-config-manager", "Configuration Manager", "Computers Configuration Manager also manages",
    "Two systems share these. Check which one looks after updates.",
    has={"managed-by": "Configuration Manager"}, show=("managed-by",), words="sccm co-management comanaged",
)  # fmt: skip


models = topic("devices").family(
    "Makes and models", "Which models you have, and how many of each.", REPORT, "makes-and-models"
)
models.add(
    "device-models", "All", "Makes and models in use", "How many there are of each, most first.",
    words="hardware standardise fleet dell hp lenovo thinkpad microsoft surface apple samsung maker "
    "manufacturer warranty recall oldest", also=("costs",),
)  # fmt: skip
models.add(
    "device-models-problems", "Most problems", "Models with the most devices needing attention",
    "If one model is always on this list, buy something else next time.",
    least={"with-a-problem": 1}, sort="-with-a-problem", words="unreliable faulty", also=("health",),
)  # fmt: skip

names = topic("devices").family(
    "Names and serial numbers", "Devices that are hard to tell apart or can't be traced.", REPORT, EVERY
)
names.add(
    "device-names-default", "Named by Windows", "Computers with a name Windows made up",
    "DESKTOP-4F7K2QX tells nobody whose it is.", only={"name-made-up-by-windows": "Yes"},
    words="desktop- laptop- default naming rename",
)  # fmt: skip
names.add(
    "device-serials-shared", "Same serial number", "Devices enrolled more than once",
    "One serial number with two or more records. Retire the ones that stopped checking in.",
    only={"another-has-its-serial-number": "Yes"}, sort="serial-number", words="duplicate twice reset rebuilt",
)  # fmt: skip


# -- Storage and speed -----------------------------------------------------------------------------

space = topic("health").family("Free space", "Computers and phones that are filling up.", REPORT, EVERY)
space.add(
    "device-space-10", "Under 10%", "Devices with less than 10% free", "Windows updates start to fail about here.",
    most={"free-space": "9%"}, sort="free-space", show=("free-space", "drive-gb"), words="disk storage full low",
    also=("updates",),
)  # fmt: skip
space.add(
    "device-space-small", "Small drives", "Devices with a drive of 128 GB or less",
    "Little room for Windows, email and synced files.",
    most={"drive-gb": 130}, sort="drive-gb", show=("free-space", "drive-gb"), words="disk size ssd",
)  # fmt: skip

speed = topic("health").family(
    "Starting up and crashing", "How long each Windows computer takes to start, and how often it crashes.", REPORT,
    "how-each-computer-runs",
)  # fmt: skip
speed.add(
    "computer-speed", "All", "How each computer runs", "Start-up, sign-in, crashes and restarts for each.",
    words="endpoint analytics performance slow boot",
)  # fmt: skip
speed.add(
    "computer-speed-start", "Slow to start", "Computers that take over a minute to start",
    "Look at the drive first, then at what starts with Windows.",
    least={"start-seconds": 61}, sort="-start-seconds", words="boot slow startup slowest",
)  # fmt: skip
speed.add(
    "computer-speed-sign-in", "Slow sign-in", "Computers that take over 30 seconds to sign in",
    "Often sign-in scripts, policies or too many programs that start by themselves.",
    least={"sign-in-seconds": 31}, sort="-sign-in-seconds", words="logon login slow",
)  # fmt: skip
speed.add(
    "computer-speed-crashes", "Crashed", "Computers with a blue screen in the last 30 days",
    "One can be bad luck. Several means a driver or a fault.",
    least={"blue-screens-30-days": 1}, sort="-blue-screens-30-days", words="bsod stop error crash",
)  # fmt: skip
speed.add(
    "computer-speed-restarts", "Many restarts", "Computers restarted over 20 times in 30 days",
    "Somebody may be putting up with a problem.",
    least={"restarts-30-days": 21}, sort="-restarts-30-days", words="reboot often",
)  # fmt: skip
speed.add(
    "computer-speed-never-restarted", "Never restarted", "Computers not restarted in 30 days",
    "Updates only finish after a restart.", only={"restarts-30-days": "0"}, words="reboot uptime", also=("updates",),
)  # fmt: skip
speed.add(
    "computer-speed-hard-disk", "Hard disk", "Computers with a hard disk",
    "Changing it for a solid state drive helps more than anything else.", only={"disk": "Hard disk"}, words="hdd slow",
)  # fmt: skip

# -- Protection ------------------------------------------------------------------------------------


passes = topic("compliance").family(
    "Compliant, but not protected", "Devices the policy passes that it shouldn't.", REPORT, EVERY,
    also=("protection",),
)  # fmt: skip
passes.add(
    "compliance-antivirus-off", "Antivirus", "Compliant computers whose antivirus isn't working",
    "Add antivirus to your compliance policy.",
    only={"compliance": "Compliant"}, but={"protection": ["Protected", "", "Not known"]},
    show=("compliance", "protection"), words="defender off out of date",
)  # fmt: skip

defender = topic("protection").family(
    "Defender for Endpoint", "Which computers it watches, and which it doesn't.", REPORT, "defender-for-endpoint"
)
defender.add(
    "defender-coverage", "All", "Computers in Defender for Endpoint", "Every computer, and if Defender hears from it.",
    words="mde edr onboarding sensor coverage",
)  # fmt: skip
defender.add(
    "defender-missing", "Not in Defender", "Computers that aren't in Defender for Endpoint",
    "Intune manages these, but nobody would see an attack on them.",
    only={"defender": "Not in Defender"}, words="mde not onboarded unprotected gap",
)  # fmt: skip
defender.add(
    "defender-silent", "Stopped reporting", "Computers Defender hears little or nothing from",
    "Switched off for a long time, or something is in the sensor's way.",
    only={"defender": ["Stopped reporting", "Not sending everything"]}, sort="last-seen-by-defender",
    words="inactive sensor mde",
)  # fmt: skip
defender.add(
    "defender-waiting", "Not added", "Devices Defender has seen but doesn't watch",
    "It noticed these on your network. Add the ones that are yours.",
    only={"defender": "Seen, not added"}, words="discovered can be onboarded unmanaged mde",
)  # fmt: skip
defender.add(
    "defender-unmanaged", "Not in Intune", "Computers in Defender but not in Intune",
    "Watched for attacks, but Intune's policies don't reach them.", only={"in-intune": "No"},
    words="unmanaged servers mde",
)  # fmt: skip

# -- Versions --------------------------------------------------------------------------------------

behind = topic("updates").family(
    "Behind the rest", "Devices on an older version than others here.", REPORT, "versions-compared"
)
behind.add(
    "versions-behind", "All behind", "Devices on an older version than others here",
    "Another device here already has something newer.", only={"behind": "Yes"},
    words="outdated update patch macs macos iphone ipad ios android latest newest",
)  # fmt: skip
behind.add(
    "versions-behind-windows", "Windows", "Windows computers behind on monthly updates",
    "Another computer on the same release has a later update.", only={"behind": "Yes"}, has={"system": "Windows"},
    words="patch tuesday cumulative security update build",
)  # fmt: skip
behind.add(
    "versions-behind-whole", "A whole version", "Phones, tablets and Macs a whole version behind",
    "iOS 17 when others have iOS 18, for example.", least={"whole-versions-behind": 1},
    sort="-whole-versions-behind", words="major outdated ios macos android two versions",
)  # fmt: skip

# -- Entra ID's records ----------------------------------------------------------------------------

records = topic("devices").family(
    "Device records to tidy", "Records in Entra ID that are left over or don't add up.", REPORT, RECORDS
)
records.add(
    "device-tidy-safe", "Safe to delete", "Device records that are safe to delete",
    "Not used for 90 days, not in Intune or Autopilot, and no BitLocker key would be lost.",
    only={"safe-to-delete": "Yes"}, sort="last-seen", words="stale clean up cleanup remove old",
)  # fmt: skip
records.add(
    "device-tidy-keys", "Holds a key", "Old device records that still hold a BitLocker key",
    "Deleting the record deletes the key. Save the key first if you may need the drive.",
    age={"last-seen": "gt90"}, least={"recovery-keys": 1}, sort="last-seen",
    words="stale recovery key bitlocker careful", also=("encryption",),
)  # fmt: skip
records.add(
    "device-tidy-same-name", "Same name", "Device records that share a name",
    "Often one computer that was set up again. The one last seen is the real one.",
    least={"others-with-its-name": 1}, sort="device", show=("others-with-its-name",), words="duplicate twice",
)  # fmt: skip
records.add(
    "device-tidy-unfinished", "Joining not finished", "Hybrid joined computers that never finished joining",
    "They're waiting in Entra ID, so rules that ask for a joined computer don't let them in.",
    only={"joining-finished": "No"}, show=("joining-finished",), words="pending registration hybrid",
    also=("directory-sync",),
)  # fmt: skip
records.add(
    "device-tidy-disagree", "Don't match Intune", "Devices Entra ID and Intune disagree about",
    "Conditional Access goes by what Entra ID says.", but={"disagrees-with-intune": ""},
    show=("disagrees-with-intune",), words="mismatch compliant managed", also=("compliance",),
)  # fmt: skip
records.add(
    "device-tidy-old-windows", "Old Windows", "Computers outside Intune on a Windows with no updates",
    "Nobody manages these and they get no more security updates.",
    only={"in-intune": "No", "windows-support": ["Ended", "Ended (Home/Pro)"]}, show=("windows-support",),
    words="unmanaged windows 10 end of support", also=("updates",),
)  # fmt: skip
records.add(
    "device-tidy-personal", "Personal computers", "Personal computers signed in to work accounts",
    "Registered by the person, and Intune doesn't manage them.",
    only={"in-intune": "No", "join-type": "Entra registered"}, has={"system": "Windows"}, show=("registered",),
    words="byod unmanaged home pc workplace joined",
)  # fmt: skip

# -- Autopilot -------------------------------------------------------------------------------------

ready = topic("policies").family(
    "Autopilot by batch", "Computers registered with Autopilot, by how you grouped them.", REPORT,
    "autopilot-group-tags",
)  # fmt: skip
ready.add(
    "autopilot-tags", "By group tag", "Autopilot computers by group tag", "How many of each are set up.",
    words="grouptag profile",
)  # fmt: skip
ready.add(
    "autopilot-orders", "By purchase order", "Autopilot computers by purchase order",
    "Which orders still have computers in the box.", table="autopilot-purchase-orders", words="po supplier invoice",
    also=("costs",),
)  # fmt: skip
outside = topic("policies").family(
    "Computers outside Autopilot", "Windows computers you'd have to set up by hand.", REPORT, EVERY
)
outside.add(
    "autopilot-missing", "Not registered", "Windows computers not registered with Autopilot",
    "If one is reset, somebody has to set it up by hand.",
    only={"in-autopilot": "No", "kind": ["Laptop", "Desktop", "Computer"]}, show=("in-autopilot",),
    words="hardware hash register",
)  # fmt: skip

# -- Whose they are --------------------------------------------------------------------------------

PEOPLE = "device-people"
whose = topic("device-people").family(
    "Whose each device is", "Every managed device beside the person it belongs to.", PEOPLE,
    "devices-and-who-has-them",
)  # fmt: skip
whose.add(
    "device-owners-left-active", "Left, still in use", "Devices still checking in after their person left",
    "Somebody has it switched on. Find out who.",
    only={"account": ["Blocked", "No longer here"]}, age={"last-check-in": "lt30"},
    words="leavers offboarding stolen kept", also=("leavers",),
)  # fmt: skip
whose.add(
    "device-owners-admins-problems", "Admins, with a problem", "Admins' devices with a problem",
    "Fix these first. They're the way in to everything.",
    only={"admin": "Yes"}, but={"problems": ""}, show=("admin",), words="administrators privileged risk",
    also=("admins", "ways-to-admin"),
)  # fmt: skip
whose.add(
    "device-owners-admins-personal", "Admins' own", "Admins working from their own device",
    "Give admins a company computer to do admin work on.",
    only={"admin": "Yes", "owner": "Personal"}, show=("admin", "owner"), words="byod administrators privileged",
    also=("admins",),
)  # fmt: skip

each = topic("device-people").family(
    "How many devices each person has", "People by the computers and phones Intune says are theirs.", PEOPLE,
    "people-and-their-devices",
)  # fmt: skip
each.add(
    "people-devices", "All", "People and how many devices they have", "Everybody with an account, and their devices.",
    words="count per user two phones only a phone personal byod",
)  # fmt: skip
each.add(
    "people-devices-two-computers", "Two computers", "People with two computers or more",
    "One may be the old one nobody handed back.", least={"computers": 2}, sort="-computers",
    words="multiple spare several", also=("waste",),
)  # fmt: skip
each.add(
    "people-devices-none", "None", "People with a licence and no managed device",
    "They work on something you can't see, or they don't work here.",
    only={"has-a-licence": "Yes", "computers": "0", "phones-and-tablets": "0", "account": "Can sign in"},
    words="no computer unmanaged byod missing", also=("waste",),
)  # fmt: skip
each.add(
    "people-devices-admins-none", "Admins with none", "Admins with no managed device",
    "You can't tell if the computer they do admin work on is safe.",
    only={"admin": "Yes", "computers": "0", "account": "Can sign in"}, show=("admin",),
    words="administrators privileged unmanaged", also=("admins",),
)  # fmt: skip
