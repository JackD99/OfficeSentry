"""Computers and phones: the work apps people use on phones, and who reads work mail on one without protection."""

from __future__ import annotations

from .categories import topic

REPORT = "phone-work-apps"

uses = topic("device-people").family(
    "Work apps on phones", "Who opens company data on a phone, in which app.", REPORT, "work-apps-in-use"
)
uses.add(
    "phone-work-apps", "All", "Work apps people use on phones", "Only apps that a protection policy looks after.",
    words="mam app protection byod personal phone outlook teams onedrive intune registrations", also=("policies",),
)  # fmt: skip
uses.add(
    "phone-work-apps-left", "Left or blocked", "Work apps still on the phones of people who can't sign in",
    "Wipe the company data from these in Intune, under Apps.", only={"account": ["Blocked", "No longer here"]},
    words="leavers selective wipe disabled deleted offboarding company data",
)  # fmt: skip
uses.add(
    "phone-work-apps-quiet", "Quiet", "Work apps that haven't checked in for 90 days",
    "The phone may be lost, sold or in a drawer, with company data on it.", age={"last-checked-in": "gt90"},
    sort="last-checked-in", words="stale inactive old phone lost unused",
)  # fmt: skip
uses.add(
    "phone-work-apps-jailbroken", "Jailbroken", "Work apps on a jailbroken or rooted phone",
    "Block these in the protection policy, and ask whose they are.", only={"its-own-protection": "Taken off"},
    words="rooted jailbreak flagged compromised unsafe", also=("protection",),
)  # fmt: skip
uses.add(
    "phone-work-apps-unmanaged", "Not in Intune", "Company data on phones Intune doesn't manage",
    "The protection policy is all that looks after these.", only={"in-intune": "No"},
    words="personal phones byod unmanaged own device company data",
)  # fmt: skip

people = topic("device-people").family(
    "People with work apps", "How many phones each person has company data on.", REPORT, "people-and-their-phones"
)
people.add(
    "phone-work-app-people", "All", "People with work apps on a phone", "And which apps each of them uses.",
    words="who uses mobile byod personal phone count users",
)  # fmt: skip
people.add(
    "phone-work-app-people-many", "Two or more", "People with work apps on two or more phones",
    "One is often an old phone they gave away. Ask, then wipe it.", least={"phones": 2}, sort="-phones",
    words="second phone tablet old handset multiple",
)  # fmt: skip

mail = topic("device-people").family(
    "Work mail on phones", "Whether a policy protects the mail people read on a phone.", "phone-work-mail",
    "work-mail-on-phones",
)  # fmt: skip
mail.add(
    "phone-work-mail", "All", "Everybody who reads work mail on a phone", "Which app they use, and what protects it.",
    words="mobile email outlook activesync native mail app iphone android",
)  # fmt: skip
mail.add(
    "phone-work-mail-unprotected", "Not protected", "People who read work mail on a phone with nothing protecting it",
    "No protection policy, and the phone isn't in Intune. Move them to Outlook under a policy.",
    only={"outlook-protected": "No", "in-intune": "No"}, sort="-last-synced",
    words="unprotected mam missing native mail app byod gap leak", also=("policies", "protection"),
)  # fmt: skip
