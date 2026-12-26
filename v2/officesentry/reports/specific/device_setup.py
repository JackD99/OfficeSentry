"""Computers and phones: how each came in, what phones say about themselves, which Defender each computer has and what
enrolment asks of people."""

from __future__ import annotations

from .categories import topic

REPORT = "device-setup"

# -- How they came in ------------------------------------------------------------------------------

enrolled = topic("policies").family(
    "How devices were enrolled", "The way each device came into Intune.", REPORT, "how-each-device-was-enrolled"
)
enrolled.add(
    "device-enrolment", "All", "How each device was enrolled", "By its user, by Autopilot, by Apple or by an admin.",
    count="how-it-was-enrolled",
    words="enrollment type method automatic manual bulk provisioning package dem profile name byod zero touch",
)  # fmt: skip
enrolled.add(
    "device-enrolment-manager", "Enrolment manager", "Devices enrolled with an enrolment manager account",
    "One account enrolled them all, so none has a person of its own and some protection can't be set.",
    only={"how-it-was-enrolled": "Enrolment manager account"}, words="dem device enrollment manager shared kiosk",
)  # fmt: skip
enrolled.add(
    "device-enrolment-unsupervised", "Not supervised", "Company iPhones and iPads that aren't supervised",
    "Much less can be managed. It only changes when the phone is wiped and set up again through Apple.",
    only={"owner": "Company", "supervised": "No"}, show=("supervised", "enrolment-profile"),
    words="ios ipados supervision apple business manager ade dep corporate",
)  # fmt: skip
enrolled.add(
    "device-enrolment-no-category", "No category", "Devices with no category",
    "If your groups go by category, these get none of their apps or policies.", only={"category": "None"},
    words="uncategorised device category missing unknown",
)  # fmt: skip
categories = topic("devices").family(
    "Device categories", "Devices by the category they were given.", REPORT, "device-categories"
)
categories.add(
    "device-categories", "All", "Devices by category", "How many are in each, and how many of those need a look.",
    words="category group department warehouse drivers kiosk",
)  # fmt: skip

# -- Phones ----------------------------------------------------------------------------------------

phones = topic("devices").family(
    "Phones and tablets", "What each phone says about itself.", REPORT, "phones-and-tablets"
)
phones.add(
    "phones", "All", "Phones and tablets in Intune", "Each with its system, its mobile network and who has it.",
    words="mobile mobiles ios iphone ipad android carrier operator network vodafone ee o2 three sim list",
)  # fmt: skip
phones.add(
    "phones-old-patch", "Old security patch", "Android phones with a security patch over 90 days old",
    "Update them. If there's no update, the maker may have stopped making them.", age={"security-patch": "gt90"},
    sort="security-patch", words="android security patch level outdated unsupported update", also=("updates",),
)  # fmt: skip
phones.add(
    "phones-at-risk", "At risk", "Phones their security app says are at risk",
    "From Defender, Lookout or whichever app Intune is connected to. Look at each one now.",
    only={"phone-security-app-says": ["Medium risk", "High risk", "Compromised"]},
    words="mobile threat defense mtd lookout zimperium partner compromised malware", also=("protection",),
)  # fmt: skip

# -- Protection ------------------------------------------------------------------------------------

versions = topic("protection").family(
    "Defender versions", "The antivirus app and engine on each computer.", REPORT, "defender-versions"
)
versions.add(
    "defender-versions", "All", "Defender version on each computer", "Beside the newest one here.",
    sort="-months-behind", words="antivirus antimalware client platform engine version windows",
)  # fmt: skip
versions.add(
    "defender-versions-old", "Too old for support", "Computers whose Defender is three months behind or more",
    "Microsoft doesn't support one that old. Check that it gets Windows updates.", least={"months-behind": 3},
    sort="-months-behind", words="antivirus platform engine outdated unsupported n-2",
)  # fmt: skip

risk = topic("protection").family(
    "Risk of each device", "What Defender for Endpoint makes of each device.", "device-risk", "risk-of-each-device"
)
risk.add(
    "device-risk", "All", "How risky and exposed each device is",
    "The worst come first. A risk of None means no alerts are open, not that the device is safe.",
    words="risk level score exposure level defender endpoint machine alerts vulnerable",
)  # fmt: skip
risk.add(
    "device-risk-high", "High risk", "Devices Defender says are at high risk",
    "There's a serious alert open on each. Look at it today.", only={"risk": "High"},
    words="alerts compromised urgent critical",
)  # fmt: skip
risk.add(
    "device-risk-exposed", "Highly exposed", "Devices Defender says are highly exposed",
    "Many or serious fixes are missing. Start with their updates.", only={"exposure": "High"},
    words="vulnerable unpatched weaknesses recommendations",
)  # fmt: skip

# -- What enrolment asks for -----------------------------------------------------------------------

settings = topic("policies").family(
    "Enrolment settings", "What Intune asks when somebody sets up a device.", "enrolment-settings", "device-limits"
)
settings.add(
    "enrolment-limits", "Device limits", "How many devices each person may enrol",
    "Somebody at the limit can't set up a new one until an old one is taken off.",
    words="device limit restriction maximum quota enrollment",
)  # fmt: skip
settings.add(
    "enrolment-setup-screen", "Setup screen", "What a new computer waits for before it can be used",
    "The apps it installs first, and what happens when one fails.", table="setup-screens",
    words="enrollment status page esp autopilot progress timeout blocking apps",
)  # fmt: skip
settings.add(
    "enrolment-hello", "Windows Hello", "Windows Hello for people setting up a computer",
    "The PIN, face or fingerprint Windows asks for, and who gets which rule.", table="windows-hello-settings",
    words="windows hello for business whfb pin biometrics fingerprint face passwordless tpm",
)  # fmt: skip

# -- Whose name a record is in ---------------------------------------------------------------------

records = topic("device-people").family(
    "Whose each device record is", "Who joined or registered each device in Entra ID.", "device-record-people",
    "whose-each-record-is",
)  # fmt: skip
records.add(
    "device-record-owners-left", "Person left", "Device records of people who left",
    "Get the device back, then delete the record.", only={"account": ["Blocked", "No longer here"]},
    sort="last-seen", words="leavers registered owner entra blocked deleted disabled",
)  # fmt: skip
records.add(
    "device-record-no-owner", "Nobody's", "Device records with nobody's name on them",
    "Normal for computers joined by a server or set up in bulk. Check any others.", only={"account": "Nobody"},
    words="registered owner missing orphan unowned",
)  # fmt: skip
