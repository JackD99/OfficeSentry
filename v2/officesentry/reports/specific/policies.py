"""Computers and phones: Intune policies of every kind, who gets each, and what nobody has set up."""

from __future__ import annotations

from .categories import topic

REPORT = "policy-details"

every = topic("policies").family("Every Intune policy", "Policies of every kind in one list.", REPORT, "every-policy")
every.add(
    "every-policy", "All", "Every Intune policy",
    "Compliance, settings, updates, security and app protection together.",
    words="intune configuration baseline list windows mac macos iphone ipad ios android linux platform "
    "antivirus firewall encryption attack surface asr endpoint security settings catalog assigned filter "
    "excluded new",
)  # fmt: skip
every.add(
    "every-policy-reaches-nobody", "Reaches nobody", "Policies that look in use but reach nobody",
    "Every group they go to is empty or was deleted.", only={"in-use": "Yes", "reaches-somebody": "No"},
    words="empty group deleted broken",
)  # fmt: skip
every.add(
    "every-policy-everybody", "Everybody", "Policies that go to everybody", "A mistake in one of these is everywhere.",
    only={"goes-to": ["All devices", "All users"]}, words="all devices all users",
)  # fmt: skip
every.add(
    "every-policy-changed", "Changed lately", "Policies changed in the last 30 days",
    "Look here first when something suddenly stopped working.", age={"last-changed": "lt30"}, sort="-last-changed",
    words="recent edited modified",
)  # fmt: skip
every.add(
    "every-policy-old", "Not changed in a year", "Policies not changed for a year", "Check they still fit.",
    age={"last-changed": "gt365"}, sort="last-changed", words="stale outdated review",
)  # fmt: skip
every.add(
    "every-policy-same-name", "Same name", "Policies that share a name",
    "Easy to change the wrong one. Rename them.", least={"others-with-its-name": 1}, sort="policy",
    show=("others-with-its-name",), words="duplicate",
)  # fmt: skip

given = topic("policies").family(
    "Who gets each policy", "Each policy with the groups it goes to.", REPORT, "who-each-policy-goes-to"
)
given.add(
    "policy-groups", "All", "Who gets each policy", "A row for each group, or for everybody.",
    words="assignments assigned targets",
)  # fmt: skip
given.add(
    "policy-groups-left-out", "Left out", "Groups left out of a policy", "Who doesn't get it, and how many they are.",
    only={"gets-it-or-left-out": "Left out"}, words="exclude excluded exceptions",
)  # fmt: skip
given.add(
    "policy-groups-deleted", "Deleted groups", "Policies given to a deleted group", "Take the group off the policy.",
    only={"group-state": "Deleted"}, words="missing gone orphan",
)  # fmt: skip

groups = topic("policies").family(
    "Groups policies go to", "What each group gets from Intune.", REPORT, "groups-policies-go-to"
)
groups.add(
    "policy-group-list", "All", "Groups that Intune policies use", "Look here before you delete a group.",
    show=("policies",), words="assignments members most biggest left out excluded",
)  # fmt: skip

asked = topic("compliance").family(
    "What compliance asks for", "Each thing a policy can ask for, by kind of device.", REPORT,
    "what-compliance-asks-for", also=("policies",),
)  # fmt: skip
asked.add(
    "compliance-asks", "All", "What your compliance policies ask for", "Each requirement on each kind of device.",
    words="requirements matrix password encryption oldest version minimum",
)  # fmt: skip
asked.add(
    "compliance-asks-missing", "Not asked for", "What compliance doesn't ask for",
    "On the kinds of device you have. A device can fail at these and still pass.",
    only={"asked-for": "No"}, least={"devices": 1}, words="gaps missing requirements",
)  # fmt: skip
asked.add(
    "compliance-asks-some", "Only some", "What only some compliance policies ask for",
    "The same kind of device is held to two standards.", only={"asked-for": "By some policies"},
    words="inconsistent different",
)  # fmt: skip
twice = topic("policies").family(
    "Settings that clash", "The same setting in more than one profile.", REPORT, "settings-set-more-than-once"
)
twice.add(
    "policy-clashes", "They disagree", "Settings two profiles disagree on",
    "A device that gets both may get neither.", only={"they-disagree": "Yes"}, words="conflict clash error",
)  # fmt: skip

protections = topic("policies").family(
    "Protection set up in Intune", "Which kinds of endpoint security you use.", REPORT, "kinds-of-protection",
    also=("protection",),
)  # fmt: skip
protections.add(
    "protection-kinds", "All", "Kinds of protection in Intune", "What each does, and if you use it.",
    words="endpoint security checklist missing not set up antivirus firewall bitlocker",
)  # fmt: skip

gaps = topic("policies").family(
    "Gaps in app protection", "What app protection policies on phones still let people do.", REPORT,
    "gaps-in-app-protection",
)  # fmt: skip
gaps.add(
    "app-protection-gaps", "All", "Gaps in app protection policies", "Each thing a policy could stop and doesn't.",
    words="mam phone outlook data leak pin copy paste backup screenshots encryption save sharing",
)  # fmt: skip

written = topic("policies").family(
    "Settings written by hand", "Custom settings, one by one.", REPORT, "settings-written-by-hand"
)
written.add(
    "profiles-custom", "All", "Custom settings written by hand",
    "Check that somebody knows what each is for. Many have a proper setting in Intune by now.",
    words="oma-uri csp custom configuration profile policy path",
)  # fmt: skip
