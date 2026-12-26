"""Computers and phones: Intune policies of every kind, who gets each, and what nobody has set up."""

from __future__ import annotations

from .categories import topic

REPORT = "policy-details"

every = topic("policies").family("Every Intune policy", "Policies of every kind in one list.", REPORT, "every-policy")
every.add(
    "every-policy", "All", "Every Intune policy",
    "Compliance, settings, updates, security and app protection together.",
    words="intune configuration baseline list",
)  # fmt: skip
every.add(
    "every-policy-used", "In use", "Intune policies in use", "Everything that's given to somebody.",
    only={"in-use": "Yes"}, words="assigned active",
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
    "every-policy-left-out", "Leaves some out", "Policies that leave a group out",
    "Check that each exception is still needed.", only={"leaves-out-a-group": "Yes"}, words="exclude excluded",
)  # fmt: skip
every.add(
    "every-policy-filters", "Uses a filter", "Policies narrowed by a filter",
    "They reach fewer devices than the group suggests.", only={"uses-a-filter": "Yes"}, words="assignment filters",
)  # fmt: skip
every.add(
    "every-policy-new", "New", "Policies made in the last 30 days", "Did you expect each one?",
    age={"created": "lt30"}, sort="-created", show=("created",), words="recent added",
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

platforms = topic("policies").family(
    "Policies by system", "What applies to each kind of device.", REPORT, "every-policy"
)
for key, label, platform, words in (
    ("windows", "Windows", "Windows", "pc computer"),
    ("mac", "Mac", "macOS", "macos apple"),
    ("iphone", "iPhone and iPad", "iOS/iPadOS", "ios ipados apple"),
    ("android", "Android", "Android", "samsung pixel"),
    ("linux", "Linux", "Linux", "ubuntu"),
):
    platforms.add(
        f"policies-for-{key}", label, f"Policies for {label}", "Every kind of policy, and who gets it.",
        only={"platform": platform}, words=words,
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
    "policy-groups-empty", "Empty groups", "Policies given to an empty group", "Nobody in the group gets it.",
    only={"group-state": "Empty"}, words="no members nobody",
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
    show=("policies",), words="assignments members",
)  # fmt: skip
groups.add(
    "policy-group-most", "Most policies", "The groups with the most policies", "Changing who's in one matters most.",
    sort="-policies-it-gets", top=10, show=("policies",), words="biggest",
)  # fmt: skip
groups.add(
    "policy-group-only-out", "Only left out", "Groups used only to leave people out",
    "Anybody added to one of these loses a protection.",
    only={"policies-it-gets": "0"}, show=("policies",), words="exclusion exception risk",
)  # fmt: skip

asked = topic("compliance").family(
    "What compliance asks for", "Each thing a policy can ask for, by kind of device.", REPORT,
    "what-compliance-asks-for", also=("policies",),
)  # fmt: skip
asked.add(
    "compliance-asks", "All", "What your compliance policies ask for", "Each requirement on each kind of device.",
    words="requirements matrix",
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
for key, label, what in (
    ("encryption", "Encryption", "Encryption"),
    ("version", "Oldest version", "Oldest version allowed"),
    ("password", "Password", "Password"),
):
    asked.add(
        f"compliance-asks-{key}", label, f"Where compliance asks for this: {what.lower()}",
        "By kind of device, and how many of each you have.", only={"requirement": what}, show=("value",),
        words="requirement minimum",
    )  # fmt: skip

twice = topic("policies").family(
    "Settings that clash", "The same setting in more than one profile.", REPORT, "settings-set-more-than-once"
)
twice.add(
    "policy-clashes", "They disagree", "Settings two profiles disagree on",
    "A device that gets both may get neither.", only={"they-disagree": "Yes"}, words="conflict clash error",
)  # fmt: skip
twice.add(
    "policy-repeats", "All", "Settings more than one profile sets", "Put each in one place, so there's one to change.",
    words="duplicate overlap conflict",
)  # fmt: skip

protections = topic("policies").family(
    "Protection set up in Intune", "Which kinds of endpoint security you use.", REPORT, "kinds-of-protection",
    also=("protection",),
)  # fmt: skip
protections.add(
    "protection-kinds", "All", "Kinds of protection in Intune", "What each does, and if you use it.",
    words="endpoint security checklist",
)  # fmt: skip
protections.add(
    "protection-kinds-missing", "Not set up", "Kinds of protection nobody set up",
    "Your licence may already include these.", only={"set-up": "No"}, words="gaps unused endpoint security",
)  # fmt: skip

gaps = topic("policies").family(
    "Gaps in app protection", "What app protection policies on phones still let people do.", REPORT,
    "gaps-in-app-protection",
)  # fmt: skip
gaps.add(
    "app-protection-gaps", "All", "Gaps in app protection policies", "Each thing a policy could stop and doesn't.",
    words="mam phone outlook data leak",
)  # fmt: skip
for key, label, title, gap in (
    ("copying", "Copying", "App protection that lets people copy work text out", "Copying to any app"),
    ("saving", "Saving copies", "App protection that lets people save copies anywhere", "Saving copies"),
    ("encryption", "Encryption", "App protection that doesn't encrypt work data", "No encryption"),
    ("screenshots", "Screenshots", "App protection that allows screenshots", "Screenshots"),
):
    gaps.add(
        f"app-protection-gaps-{key}", label, title, "Which policies, and who gets them.", only={"leaves-open": gap},
        words="mam phone data leak",
    )  # fmt: skip
