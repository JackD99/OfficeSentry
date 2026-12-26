"""Computers and phones, continued: antivirus, weaknesses, health, software and Cloud PCs. Devices are in devices.py."""

from __future__ import annotations

from .categories import topic

# -- Antivirus and weaknesses --------------------------------------------------------------------

antivirus = topic("protection").family(
    "Antivirus", "Whether Microsoft Defender protects each Windows computer.", "laptop-protection", "every-computer"
)
antivirus.add(
    "antivirus", "All", "Antivirus on every Windows computer", "Whether it's on, up to date and scanning.",
    words="microsoft defender av protection",
)  # fmt: skip
antivirus.add(
    "antivirus-off", "Switched off", "Computers with Defender switched off",
    "Check whether another antivirus is there. If not, turn it on.", only={"protection": "Defender is off"},
    words="disabled av unprotected",
)  # fmt: skip
antivirus.add(
    "antivirus-outdated", "Out of date", "Computers with out-of-date antivirus",
    "It won't know the newest viruses.", only={"up-to-date": "No"}, words="definitions signatures old av",
)  # fmt: skip
antivirus.add(
    "antivirus-overdue", "Scan overdue", "Computers overdue a quick scan", "Often just switched off a lot.",
    has={"why": "Quick scan overdue"}, sort="last-quick-scan", words="not scanned av",
)  # fmt: skip
antivirus.add(
    "antivirus-unknown", "No report", "Computers with no recent antivirus report",
    "Nobody knows if these are protected. Don't count them as fine.", only={"protection": "Not known"},
    words="unknown not reporting silent av",
)  # fmt: skip
antivirus.add(
    "antivirus-tamper", "Tamper protection off", "Computers with tamper protection off",
    "An attacker's program can switch antivirus off.", only={"tamper-protection": "Off"}, words="defender setting",
)  # fmt: skip
antivirus.add(
    "antivirus-cleaning", "Clean-up not finished", "Computers that need help to finish a clean-up",
    "It needs a restart, a scan, or somebody at the computer.", only={"protection": "Clean-up not finished"},
    words="reboot offline scan pending",
)  # fmt: skip
antivirus.add(
    "antivirus-fine", "Protected", "Computers with working antivirus", "Proof for an insurer or an audit.",
    only={"protection": "Protected"}, words="evidence healthy",
)  # fmt: skip

threats = topic("protection").family(
    "Threats found", "What Microsoft Defender found on Windows computers.", "laptop-protection", "threats-found",
    also=("alerts",),
)  # fmt: skip
threats.add(
    "threats", "All", "Threats found on computers", "What was found, where, and what happened to it.",
    words="virus malware detections",
)  # fmt: skip
threats.add(
    "threats-open", "Still there", "Threats that still need dealing with",
    "Defender couldn't finish by itself. The report says what each one needs.",
    only={"flag": "critical"}, words="active virus malware not removed",
)  # fmt: skip
threats.add(
    "threats-allowed", "Allowed", "Threats somebody allowed", "Somebody told Defender to leave it. Ask them why.",
    only={"what-happened": "Allowed by someone"}, words="exception excluded malware",
)  # fmt: skip
threats.add(
    "threats-ransomware", "Ransomware", "Ransomware found on computers",
    "Even if it was removed, find out how it got in.", only={"kind": "Ransomware"}, words="ransom encrypt malware",
)  # fmt: skip
threats.add(
    "threats-unwanted", "Unwanted software", "Unwanted software found on computers",
    "Adverts and add-ons that come with free downloads.", only={"kind": "Unwanted software"}, words="pua adware",
)  # fmt: skip
threats.add(
    "threats-new", "New this month", "Threats first found in the last 30 days", "What's getting through lately.",
    age={"first-found": "lt30"}, sort="-first-found", words="recent virus malware",
)  # fmt: skip
threats.add(
    "threats-repeat", "Keeps coming back", "Threats found three times or more on one computer",
    "Something puts it back. Look for the file or the habit behind it.", least={"times-found": 3},
    sort="-times-found", words="recurring repeat malware",
)  # fmt: skip

updates = topic("protection").family(
    "Updates that fix weaknesses", "Software with known weaknesses, and the update for each.", "software-weaknesses",
    "updates-that-close-the-most", also=("updates",),
)  # fmt: skip
updates.add(
    "weak-software", "All", "Software with known weaknesses", "Work down from the top: it fixes the most.",
    words="vulnerabilities cve patch update vulnerable",
)  # fmt: skip
updates.add(
    "weak-software-attacked", "Known attack", "Software with a known attack",
    "Somebody has published how to break in through these. Update them first.",
    but={"known-attack": "None known"}, words="exploit vulnerabilities cve",
)  # fmt: skip
updates.add(
    "weak-software-critical", "Critical", "Software with critical weaknesses", "The most serious kind.",
    least={"critical": 1}, sort="-critical", words="vulnerabilities cve severity",
)  # fmt: skip
updates.add(
    "weak-software-no-update", "No update yet", "Software with a weakness nobody has fixed",
    "Watch for an update, or remove it until there is one.", least={"no-update-yet": 1}, sort="-no-update-yet",
    words="unpatched zero day vulnerability",
)  # fmt: skip
updates.add(
    "weak-software-oldest", "Waiting longest", "Software with a weakness open for over 90 days",
    "Its update should have gone out long ago.", age={"oldest-found": "gt90"}, sort="oldest-found",
    words="old unpatched overdue vulnerability",
)  # fmt: skip

attacks = topic("protection").family(
    "Weaknesses with a known attack", "Each weakness somebody has published an attack for.", "software-weaknesses",
    "weaknesses-with-a-known-attack",
)  # fmt: skip
attacks.add(
    "attacks", "All", "Weaknesses with a known attack", "By number, with the software and how many devices.",
    words="cve exploit vulnerabilities lookup",
)  # fmt: skip
attacks.add(
    "attacks-kit", "In an attack kit", "Weaknesses criminals can buy an attack for",
    "No skill needed to use these, so fix them today.", only={"known-attack": "In an attack kit"},
    words="cve exploit kit",
)  # fmt: skip
attacks.add(
    "attacks-widest", "On most devices", "Known attacks that work on the most devices", "The widest open doors first.",
    sort="-devices", top=10, words="cve exploit spread",
)  # fmt: skip

ended = topic("software").family(
    "Software out of support", "Programs that get no more fixes, or soon won't.", "software-weaknesses",
    "no-longer-supported", also=("protection",),
)  # fmt: skip
ended.add(
    "software-support", "All", "Software out of support, or soon to be", "What to do, and by when.",
    words="end of life eol unsupported",
)  # fmt: skip
ended.add(
    "software-support-ended", "Ended", "Software that gets no more fixes", "Replace it or remove it.",
    only={"support": "No longer supported"}, words="end of life eol unsupported",
)  # fmt: skip
ended.add(
    "software-support-soon", "Ending soon", "Software whose support ends soon", "Plan the move now.",
    only={"support": "Support ends soon"}, sort="ended-or-ends", words="end of life eol",
)  # fmt: skip

# -- Health and replacement ----------------------------------------------------------------------

plan = topic("health").family(
    "When to replace laptops", "How old each laptop is, and when it's due.", "laptop-replacement", "every-laptop"
)
plan.add(
    "laptops", "All", "Laptop replacement plan", "When each is due, and why.", words="refresh age lifecycle budget"
)
plan.add(
    "laptops-now", "Now", "Laptops to replace now", "Too old, or can't run a supported Windows.",
    only={"replace": "Now"}, show=("serial-number",), words="refresh old due",
)  # fmt: skip
plan.add(
    "laptops-year", "Within 12 months", "Laptops to replace within 12 months", "Put these in next year's budget.",
    only={"replace": "Within 12 months"}, sort="enrolled", words="refresh budget next year",
)  # fmt: skip
plan.add(
    "laptops-no-windows-11", "Can't run Windows 11", "Laptops that can't run Windows 11",
    "No update will help. They need replacing.", only={"windows-11": "Can't upgrade"},
    words="tpm processor incompatible", also=("updates",),
)  # fmt: skip
plan.add(
    "laptops-can-upgrade", "Can upgrade", "Laptops ready to move to Windows 11",
    "They pass Microsoft's checks and are still on Windows 10.", only={"windows-11": "Can upgrade"},
    words="eligible compatible upgrade", also=("updates",),
)  # fmt: skip
plan.add(
    "laptops-windows-11-unknown", "Not tested", "Laptops never tested for Windows 11",
    "Turn on Endpoint analytics in Intune to find out.", only={"windows-11": "Not known"},
    words="unknown readiness", also=("updates",),
)  # fmt: skip

trouble = topic("health").family(
    "Laptops that give trouble", "Slow, full and crashing laptops.", "laptop-replacement", "every-laptop"
)
trouble.add(
    "laptops-crashing", "Crashing", "Laptops that keep crashing", "Three or more blue screens in 30 days.",
    has={"problems": "Keeps crashing"}, sort="-blue-screens-30-days", words="bsod blue screen unstable",
)  # fmt: skip
trouble.add(
    "laptops-slow", "Slow to start", "Laptops that are slow to start", "Three minutes or more to start and sign in.",
    has={"problems": "Slow to start"}, show=("start-up",), words="boot login performance",
)  # fmt: skip
trouble.add(
    "laptops-full", "Nearly full", "Laptops that are nearly full", "Updates fail when there's no room.",
    has={"problems": "Storage nearly full"}, show=("free-storage",), words="disk space low storage",
)  # fmt: skip
trouble.add(
    "laptops-hard-disk", "Hard disk", "Laptops with an old-style hard disk",
    "A solid-state drive makes one feel new, if it's worth keeping.",
    has={"problems": "Hard disk instead of an SSD"}, words="hdd ssd slow upgrade",
)  # fmt: skip
trouble.add(
    "laptops-trouble-young", "Not due yet", "Laptops with a problem that aren't due for replacement",
    "Worth fixing, because you'll have them for a while.",
    but={"problems": ""}, has={"replace": "years"}, words="repair warranty faulty",
)  # fmt: skip
budget = topic("health").family(
    "Replacement budget", "How many laptops are due each year.", "laptop-replacement", "budget", also=("costs",)
)
budget.add(
    "laptop-budget", "All", "Laptop replacement budget", "How many are due when, with the cost if a price is set.",
    words="forecast spend refresh money",
)  # fmt: skip

# -- Software ------------------------------------------------------------------------------------

apps = topic("software").family(
    "Installed apps", "Every app Intune found on managed devices.", "installed-apps", "apps"
)
apps.add(
    "installed-apps", "All", "Installed apps", "Each app, and how many devices have it.",
    show=("publisher",), words="software inventory programs detected",
)  # fmt: skip
apps.add(
    "installed-apps-common", "Most installed", "The most installed apps", "What nearly everybody has.",
    sort="-devices", top=25, words="popular software standard",
)  # fmt: skip
apps.add(
    "installed-apps-rare", "On one device", "Apps on only one device", "Often something nobody approved.",
    most={"devices": 1}, show=("publisher",), words="unusual rare software shadow it",
)  # fmt: skip
apps.add(
    "installed-apps-versions", "Many versions", "Apps with three or more versions in use",
    "The old ones have missed updates.", least={"versions": 3}, sort="-versions", words="outdated patching spread",
)  # fmt: skip
apps.add(
    "installed-apps-no-publisher", "No publisher", "Installed apps that don't say who made them",
    "Check you know what each one is.", only={"publisher": ""}, words="unknown unsigned software",
)  # fmt: skip
apps.add(
    "installed-apps-windows", "Windows", "Apps on Windows computers", "Everything found on Windows.",
    only={"platform": "Windows"}, words="software programs pc",
)  # fmt: skip
apps.add(
    "installed-apps-mac", "Mac", "Apps on Macs", "Everything found on Macs.", only={"platform": "macOS"},
    words="software programs apple",
)  # fmt: skip
apps.add(
    "installed-apps-office", "Microsoft 365 apps", "Microsoft 365 apps installed on computers",
    "Which editions and languages are out there.", has={"app": "Microsoft 365 Apps"}, words="office word excel",
    also=("office-apps",),
)  # fmt: skip
every = topic("software").family(
    "Versions of each app", "Every version, and how many devices have it.", "installed-apps", "every-version"
)
every.add(
    "app-versions", "All", "Every version of every app", "Newest first, to see who's left behind.",
    words="software build numbers outdated",
)  # fmt: skip
remote = topic("software").family(
    "Remote access tools", "Apps that let somebody control a computer from elsewhere.", "installed-apps",
    "remote-access-tools", also=("protection",),
)  # fmt: skip
remote.add(
    "remote-tools", "All", "Remote access tools on computers", "Is each one yours? Attackers use them too.",
    words="anydesk teamviewer screenconnect rmm splashtop",
)  # fmt: skip
remote.add(
    "remote-tools-few", "On a few devices", "Remote access tools on three devices or fewer",
    "Your own tool is on every computer, so an odd one stands out.", most={"devices": 3}, sort="devices",
    words="unexpected rogue anydesk teamviewer",
)  # fmt: skip

# -- Cloud PCs -----------------------------------------------------------------------------------

cloud = topic("cloud-pcs").family("Cloud PCs", "Every Windows 365 Cloud PC.", "cloud-pcs", "cloud-pcs")
cloud.add("cloud-pcs", "All", "All Cloud PCs", "Who has one, its plan and when it was last used.", words="windows 365")
cloud.add(
    "cloud-pcs-failed", "Failed", "Cloud PCs that failed to set up", "Somebody can't work until it's set up again.",
    only={"state": "Failed"}, words="windows 365 error provisioning",
)  # fmt: skip
cloud.add(
    "cloud-pcs-leaving", "About to go", "Cloud PCs about to be removed",
    "Its licence has gone. Save what's on it before the date shown.", has={"state": "In its grace period"},
    words="windows 365 grace period deleted",
)  # fmt: skip
cloud.add(
    "cloud-pcs-never", "Never used", "Cloud PCs with no sign-in recorded", "Set up, and maybe never handed over.",
    only={"last-used": "No sign-in recorded"}, show=("set-up",), words="windows 365 unused waste", also=("waste",),
)  # fmt: skip
idle = topic("cloud-pcs").family(
    "Cloud PCs nobody uses", "Paid for each month, and not needed as they are.", "cloud-pcs",
    "cloud-pcs-nobody-uses", also=("waste",),
)  # fmt: skip
idle.add(
    "cloud-pcs-unused", "All", "Cloud PCs nobody uses", "Not used for 30 days, or its user has gone.",
    words="windows 365 idle waste cost",
)  # fmt: skip
idle.add(
    "cloud-pcs-leavers", "Leavers", "Cloud PCs of people who left", "The account is blocked or gone.",
    only={"why": ["Its user's account is blocked", "Its user's account no longer exists"]},
    words="windows 365 blocked disabled deleted", also=("leavers",),
)  # fmt: skip
