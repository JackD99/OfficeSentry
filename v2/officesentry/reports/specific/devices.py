"""Computers and phones: devices, compliance, encryption, updates, policies and enrolment."""

from __future__ import annotations

from .categories import topic

# -- Devices -------------------------------------------------------------------------------------

managed = topic("devices").family(
    "Managed devices", "Every computer and phone in Intune.", "devices", "managed-devices"
)
managed.add(
    "devices-personal", "Personal", "People's own devices in Intune",
    "They belong to the person, so be careful what you wipe.",
    only={"owner": "Personal"}, show=("enrolled",), words="byod personally owned", also=("device-people",),
)  # fmt: skip
managed.add(
    "devices-new", "New this month", "Devices enrolled in the last 30 days", "Is each one expected?",
    age={"enrolled": "lt30"}, sort="-enrolled", words="recently added new computers",
)  # fmt: skip
managed.add(
    "devices-no-user", "Nobody's", "Devices with no main user",
    "A shared or spare device, or one that was never handed over.",
    only={"user": ""}, words="unassigned primary user", also=("device-people",),
)  # fmt: skip

quiet = topic("devices").family(
    "Devices gone quiet", "Managed devices that stopped checking in with Intune.", "devices", "managed-devices"
)
quiet.add(
    "devices-quiet-30", "30 days", "Devices not checked in for 30 days",
    "Lost, broken or in a drawer. They get no new policies or apps.",
    age={"last-check-in": "gt30"}, sort="last-check-in", words="stale inactive not syncing missing",
)  # fmt: skip
quiet.add(
    "devices-quiet-90", "90 days", "Devices not checked in for 90 days", "Probably gone. Find out, then retire them.",
    age={"last-check-in": "gt90"}, sort="last-check-in", words="180 stale inactive lost",
)  # fmt: skip
quiet.add(
    "devices-certificates", "Certificate ends", "Devices whose management certificate ends first",
    "A device can't check in after this date. It renews by itself if it's switched on and online.",
    but={"certificate-runs-out": ""}, sort="certificate-runs-out", top=25, words="expiry mdm certificate",
)  # fmt: skip

wrong = topic("devices").family(
    "Devices with a problem", "Managed devices that need something done.", "devices", "needs-attention"
)
wrong.add(
    "devices-problems", "All", "Devices with a problem", "What's wrong with each one, worst first.",
    words="issues attention health worst serious",
)  # fmt: skip
wrong.add(
    "devices-jailbroken", "Tampered with", "Jailbroken or rooted phones",
    "Its built-in protection is off. Take work data off it.",
    only={"problems": "Jailbroken or rooted"}, words="jailbreak root hacked", also=("protection",),
)  # fmt: skip

records = topic("devices").family(
    "Device records in Entra ID", "Everything that ever joined or registered, managed or not.",
    "devices", "entra-id-device-records",
)  # fmt: skip
records.add(
    "device-records", "All", "All device records in Entra ID", "Managed or not, the longest unseen first.",
    words="azure ad registered joined objects entra joined hybrid registered",
)  # fmt: skip
records.add(
    "device-records-unmanaged", "Joined, not managed", "Joined computers nobody manages",
    "No policies, and nothing says whether they're safe. Enrol them.",
    only={"join-type": ["Entra joined", "Hybrid joined"], "managed-by-mdm": "No", "enabled": "Yes"},
    words="unmanaged not in intune not enrolled", also=("compliance",),
)  # fmt: skip
records.add(
    "device-records-quiet-90", "Unseen for 90 days", "Device records not used for 90 days",
    "Switch them off first, then delete them if nobody asks.",
    only={"enabled": "Yes"}, age={"last-seen": "gt90"}, sort="last-seen", words="180 stale clean up cleanup inactive",
)  # fmt: skip
records.add(
    "device-records-off", "Switched off", "Device records that are switched off",
    "Nobody can sign in from these. Delete the ones nobody missed.", only={"enabled": "No"}, words="disabled blocked",
)  # fmt: skip
records.add(
    "device-records-new", "New this month", "Devices joined or registered in the last 30 days",
    "An unexpected one can be somebody setting up their own way in.",
    age={"registered": "lt30"}, sort="-registered", words="recently added new",
)  # fmt: skip

# -- Compliance ----------------------------------------------------------------------------------

compliance = topic("compliance").family(
    "Compliance", "Whether each managed device passes its compliance policy.", "devices", "managed-devices"
)
compliance.add(
    "compliance-failing", "Not compliant", "Devices that aren't compliant", "Which ones, and why they fail.",
    only={"compliance": "Not compliant"}, show=("why",), words="noncompliant non-compliant failing",
)  # fmt: skip
compliance.add(
    "compliance-grace", "Grace period", "Devices in their grace period",
    "Failing already, but still let in for now. Fix them before that ends.",
    only={"compliance": "Grace period"}, show=("why",), words="in grace period about to fail",
)  # fmt: skip
compliance.add(
    "compliance-unknown", "Not checked", "Devices with no compliance answer",
    "Not checked yet, or the check went wrong, so nobody knows if they pass.",
    only={"compliance": ["Unknown", "Error", "Conflict"]}, words="unknown error conflict not evaluated",
)  # fmt: skip

reasons = topic("compliance").family(
    "Why devices fail", "The settings that make devices fail, and how to fix each.", "devices",
    "why-devices-aren-t-compliant",
)  # fmt: skip
reasons.add(
    "compliance-reasons", "All", "Why devices aren't compliant", "Each setting, how many fail it, and what to do.",
    words="noncompliant reasons settings policy",
)  # fmt: skip

trust = topic("compliance").family(
    "Passes to question", "Devices that get past the policy with something still wrong.", "devices",
    "managed-devices",
)  # fmt: skip
trust.add(
    "compliance-not-encrypted", "Not encrypted", "Compliant computers that aren't encrypted",
    "The policy doesn't ask for encryption. It should.",
    only={"compliance": "Compliant", "encrypted": "No"}, words="bitlocker filevault gap", also=("encryption",),
)  # fmt: skip
trust.add(
    "compliance-quiet", "Not heard from", "Compliant devices not heard from for 30 days",
    "That answer is old. Nobody knows how they are now.",
    only={"compliance": "Compliant"}, age={"last-check-in": "gt30"}, sort="last-check-in", words="stale inactive",
)  # fmt: skip
trust.add(
    "compliance-old-windows", "Old Windows", "Computers past Windows support that don't fail compliance",
    "Set an oldest allowed version in the policy.", table="needs-attention",
    but={"problems": "Not compliant"}, has={"problems": "past support"}, words="unsupported end of life",
    also=("updates",),
)  # fmt: skip

# -- Encryption and recovery ---------------------------------------------------------------------

encryption = topic("encryption").family(
    "BitLocker recovery keys", "Whether each joined Windows computer's recovery key is saved.", "devices",
    "bitlocker-recovery-keys",
)  # fmt: skip
encryption.add(
    "recovery-keys", "All", "BitLocker recovery keys saved in Entra ID",
    "Whether there's a key, never the key itself.", words="escrow backup bitlocker recovery password",
)  # fmt: skip
encryption.add(
    "recovery-keys-missing", "Encrypted, no key", "Encrypted computers with no recovery key saved",
    "If one asks for its key, everything on it is lost. Save it now.",
    only={"encrypted": "Yes", "recovery-key-saved": "No"}, words="missing bitlocker escrow locked out",
)  # fmt: skip
encryption.add(
    "recovery-keys-many", "Several keys", "Computers with several recovery keys",
    "Each time it's encrypted again, another is saved. Use the newest.",
    least={"keys-saved": 3}, sort="-keys-saved", words="duplicate bitlocker keys",
)  # fmt: skip
encrypted = topic("encryption").family(
    "Encryption", "Which computers would give up their files if stolen.", "devices", "managed-devices"
)
encrypted.add(
    "encryption-off", "Not encrypted", "Computers that aren't encrypted",
    "Anyone who steals one can read what's on it.",
    only={"encrypted": "No"}, show=("model",),
    words="bitlocker filevault unencrypted disk laptops macs personal stolen lost",
)  # fmt: skip
laps = topic("encryption").family(
    "Local admin passwords", "Whether each computer has its own local admin password.", "devices",
    "local-admin-passwords",
)  # fmt: skip
laps.add(
    "laps", "All", "Local admin passwords saved by Windows LAPS", "Whether one is saved, never the password.",
    words="laps local administrator backup",
)  # fmt: skip
laps.add(
    "laps-missing", "Not backed up", "Computers with no local admin password saved",
    "Every computer may share one password, so one leak opens them all.",
    only={"join-type": "Entra joined", "password-backed-up": "No"}, words="laps local administrator missing",
)  # fmt: skip
laps.add(
    "laps-old", "Not changed lately", "Local admin passwords not changed for 30 days",
    "Windows changes them every 30 days unless the policy says otherwise.",
    age={"last-backed-up": "gt30"}, sort="last-backed-up", words="laps rotation overdue stale",
)  # fmt: skip

# -- Windows and updates -------------------------------------------------------------------------

systems = topic("updates").family(
    "Operating systems", "Which versions are in use, and which still get updates.", "devices", "operating-systems"
)
systems.add(
    "systems", "All", "Operating systems in use", "How many devices run each, and whether it's supported.",
    words="windows version release os count windows 11 home pro",
)  # fmt: skip
systems.add(
    "systems-ended", "Support ended", "Windows versions that get no more security updates",
    "Every new weakness in these stays open.", only={"security-updates": "Ended"},
    words="end of life eol unsupported windows 10",
)  # fmt: skip
systems.add(
    "systems-ending", "Ending soon", "Windows versions whose support ends soon",
    "Plan the update now, while there's time.", only={"security-updates": "Ending soon"}, words="end of life eol",
)  # fmt: skip
releases = topic("updates").family(
    "Windows by computer", "Which computers run which Windows.", "devices", "managed-devices"
)
releases.add(
    "windows-10", "Windows 10", "Computers still on Windows 10", "Free security updates ended on 14 October 2025.",
    has={"operating-system": "Windows 10"}, show=("model",), words="upgrade end of life win10",
)  # fmt: skip
releases.add(
    "windows-past-support", "Past support", "Computers on a Windows version past support",
    "Some have only ended for Home and Pro: it says which.", table="needs-attention",
    has={"problems": "past support"}, words="unsupported end of life eol outdated",
)  # fmt: skip
rings = topic("updates").family(
    "Windows update rings", "How long each group of computers waits for updates.", "intune-policies",
    "windows-update-rings",
)  # fmt: skip
rings.add(
    "update-rings", "All", "Windows update rings", "How long each waits, and who's in it.",
    words="windows update for business patching deferral drivers",
)  # fmt: skip
rings.add(
    "update-rings-paused", "Paused", "Update rings that are paused",
    "These computers get no updates until somebody resumes them.", but={"paused": "No"}, words="stopped patching",
)  # fmt: skip
rings.add(
    "update-rings-slow", "Slow", "Update rings that wait over a week for security updates",
    "Attackers use a new weakness within days.", least={"security-updates-after-days": 8},
    sort="-security-updates-after-days", words="deferral delay patching late",
)  # fmt: skip
rings.add(
    "update-rings-no-deadline", "No deadline", "Update rings with no restart deadline",
    "People can put off the restart for as long as they like.", only={"restart-deadline-days": ""},
    words="reboot postpone",
)  # fmt: skip

# -- Policies and enrolment ----------------------------------------------------------------------

gaps = topic("policies").family(
    "Policies to fix", "Intune policies that do nothing or leave a gap.", "intune-policies", "needs-attention"
)
gaps.add(
    "policies-to-fix", "All", "Intune policies to fix", "What's wrong with each one.", words="attention problems gaps"
)
gaps.add(
    "policies-nobody", "Nobody gets them", "Intune policies nobody gets", "Assign them, or delete them.",
    has={"what-to-check": "Assigned to nobody"}, words="unassigned unused",
)  # fmt: skip
gaps.add(
    "policies-no-compliance", "No compliance policy", "Kinds of device with no compliance policy",
    "Nothing checks these devices at all.", only={"kind": "Platform"}, words="platform missing", also=("compliance",),
)  # fmt: skip
cover = topic("policies").family(
    "Policies by kind of device", "How many policies cover Windows, Macs and phones.", "intune-policies",
    "coverage-by-platform",
)  # fmt: skip
cover.add(
    "policy-coverage", "All", "Intune policies by kind of device", "Where there are devices but few policies.",
    words="platform coverage windows macos ios android",
)  # fmt: skip
rules = topic("policies").family(
    "Compliance policies", "What a device must have to count as compliant.", "intune-policies",
    "compliance-policies", also=("compliance",),
)  # fmt: skip
rules.add(
    "compliance-policies", "All", "Compliance policies", "What each asks for, and who gets it.", words="requirements"
)
rules.add(
    "compliance-policies-empty", "Ask for nothing", "Compliance policies that ask for nothing",
    "Every device passes, so the answer means nothing.", only={"requires": "Nothing"}, words="blank empty",
)  # fmt: skip
profiles = topic("policies").family(
    "Configuration profiles", "The settings Intune sends to devices.", "intune-policies", "configuration-profiles"
)
profiles.add("profiles", "All", "Configuration profiles", "What each sets, and who gets it.", words="intune settings")
profiles.add(
    "profiles-custom", "Custom", "Configuration profiles with custom settings",
    "Written by hand, so check that somebody knows what they do.", has={"type": "Custom"}, words="oma-uri csp",
)  # fmt: skip
profiles.add(
    "profiles-usb", "USB storage", "Profiles that block USB storage", "Who can't copy files to a USB stick.",
    has={"settings": "Blocks USB storage"}, words="removable storage stick drive",
)  # fmt: skip
phones = topic("policies").family(
    "App protection on phones", "Rules for work data in apps such as Outlook, on any phone.", "intune-policies",
    "app-protection-for-phones",
)  # fmt: skip
phones.add(
    "app-protection", "All", "App protection policies", "What each stops people doing with work data.",
    words="mam byod mobile outlook teams",
)  # fmt: skip
autopilot = topic("policies").family(
    "Autopilot computers", "Computers registered to set themselves up.", "autopilot", "autopilot-computers"
)
autopilot.add(
    "autopilot", "All", "Computers registered with Autopilot", "Each one, and how far it got.",
    words="serial number zero touch deployment",
)  # fmt: skip
autopilot.add(
    "autopilot-never", "Never set up", "Autopilot computers that were never set up",
    "Bought, and maybe still in the box.", only={"state": "Never set up"}, show=("purchase-order",),
    words="unused stock new spare",
)  # fmt: skip
autopilot.add(
    "autopilot-failed", "Failed", "Autopilot setups that failed", "Somebody may be waiting for this computer.",
    only={"state": ["Failed", "Blocked"]}, words="error blocked enrolment",
)  # fmt: skip
autopilot.add(
    "autopilot-gone", "No longer in Intune", "Autopilot computers no longer in Intune",
    "If it was sold, remove it, or it sets itself up as yours again.", only={"state": "No longer in Intune"},
    words="retired wiped sold orphan",
)  # fmt: skip
autopilot.add(
    "autopilot-no-tag", "No group tag", "Autopilot computers with no group tag",
    "If your profiles go by tag, these won't get one.", only={"group-tag": ""}, words="order id profile",
)  # fmt: skip
joining = topic("policies").family(
    "Who may enrol", "Which devices Intune lets people add.", "autopilot", "who-may-enrol"
)
joining.add(
    "enrolment-rules", "All", "Who may enrol devices", "Each rule, and which kinds of device it lets in.",
    words="enrollment restrictions",
)  # fmt: skip
joining.add(
    "enrolment-personal", "Personal allowed", "Where people may enrol their own devices",
    "Block the kinds of device you don't want to look after.", only={"personal-devices": "Allowed"},
    words="byod enrollment restrictions",
)  # fmt: skip
joining.add(
    "enrolment-any-version", "Any version", "Where any old version may enrol",
    "Set an oldest version, so old systems can't join.",
    only={"enrolment": "Allowed", "os-versions": "Any"}, words="minimum version enrollment",
)  # fmt: skip
apple = topic("policies").family(
    "Links to Apple", "The certificates and tokens Intune needs for Apple devices.", "autopilot",
    "apple-certificates-and-tokens",
)  # fmt: skip
apple.add(
    "apple-links", "All", "Apple certificates and tokens", "When each runs out, and how to renew it.",
    sort="runs-out", words="apns push certificate vpp dep abm expiry",
)  # fmt: skip
apple.add(
    "apple-links-soon", "Within 60 days", "Apple certificates and tokens running out within 60 days",
    "Renew a push certificate with the same account, or devices must enrol again.", most={"days-left": 60},
    sort="days-left", words="apns push certificate expiring renew",
)  # fmt: skip
