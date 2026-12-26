"""Teams, channels, apps and phone numbers, put together with files, use and people (the rows: ``teams_tables.py``)."""

from __future__ import annotations

from .categories import topic

teams = topic("teams").family(
    "Teams in use", "Each team's files, people and use together.", "team-overview", "teams-their-files-and-their-use"
)
teams.add("teams-use", "All", "Teams, their files and their use", "Storage, members and use.", words="overview")
teams.add(
    "teams-same-name", "Same name", "Teams with nearly the same name", "People will post in the wrong one.",
    but={"same-name-as": ""}, words="duplicate similar confusing",
)  # fmt: skip
teams.add(
    "teams-storage", "Most storage", "Teams that use the most storage", "The files behind each team.",
    sort="-storage-used", top=25, words="size files space", also=("storage",),
)  # fmt: skip
teams.add(
    "teams-few-active", "Few take part", "Teams where few members take part",
    "Ten members or more, and under a fifth of them active in 90 days.", least={"members": 10},
    most={"share-taking-part": "19%"}, sort="share-taking-part", words="adoption quiet participation",
)  # fmt: skip
teams.add(
    "teams-unused-guests", "Unused, with guests", "Unused teams that still have guests",
    "Nobody has used it for 90 days, but guests can still open it.",
    only={"used-in-90-days": "No"}, least={"guests": 1}, sort="-guests",
    words="forgotten external inactive", also=("guest-access",),
)  # fmt: skip

people = topic("team-people").family(
    "People and their teams",
    "What each person is in, and what they own.",
    "team-people",
    "what-each-person-has-in-teams",
)
people.add("team-people", "All", "How many teams each person is in", "And how many they own.", words="membership")
people.add(
    "team-owners-only", "Only owner", "People who are a team's only owner", "Add a second owner before they leave.",
    least={"only-owner-of": 1}, sort="-only-owner-of", words="single sole risk",
)  # fmt: skip
people.add(
    "team-owners-most", "Own the most", "People who own the most teams", "Ask if somebody could share the work.",
    least={"owner-of": 2}, sort="-owner-of", top=25, words="ownership workload",
)  # fmt: skip
people.add(
    "staff-no-team", "In no team", "Licensed staff who are in no team", "They may miss what everybody else sees.",
    only={"type": "Member", "account": "Can sign in", "licensed": "Yes"}, most={"teams": 0}, sort="department",
    words="left out without",
)  # fmt: skip
people.add(
    "team-guests-quiet", "Quiet guests", "Guests in a team who haven't signed in for 90 days",
    "Ask the team's owner, then remove them.", but={"type": "Member"}, least={"teams": 1}, age={"last-sign-in": "gt90"},
    sort="last-sign-in", words="external inactive stale", also=("guest-access",),
)  # fmt: skip

channels = topic("channels").family(
    "People in channels", "Who is in each private and shared channel.", "channel-people",
    "who-is-in-private-and-shared-channels",
)  # fmt: skip
channels.add("channel-people", "All", "Who is in each private and shared channel", "One line each.", words="members")
channels.add(
    "channels-owners-left", "Owners have left", "Channels whose owners have all left", "Nobody can let anyone in.",
    only={"role": "Owner"}, most={"owners-who-can-sign-in": 0}, words="orphaned leavers blocked", also=("leavers",),
)  # fmt: skip
channels.add(
    "channel-people-left", "Left", "People who have left but are still in a channel",
    "Their account is blocked or gone.",
    only={"account": ["Blocked", "Deleted"]}, words="leavers disabled", also=("leavers",),
)  # fmt: skip

apps = topic("team-apps").family(
    "Apps by number of teams", "How far each app has spread.", "team-app-use", "how-many-teams-each-app-is-in"
)
apps.add("team-apps-spread", "All", "How many teams each app is in", "The most common first.", words="popular used")
apps.add(
    "team-apps-versions", "Mixed versions", "Apps with a different version in some teams",
    "Update the teams that are behind.", least={"versions": 2}, sort="-versions", words="old outdated update",
)  # fmt: skip

numbers = topic("phone-numbers").family(
    "Numbers by place and person", "Where your numbers are, and who has several.", "phone-number-places",
    "phone-numbers-by-place",
)  # fmt: skip
numbers.add(
    "phone-numbers-places", "By place", "Phone numbers by country and city",
    "How many are in use, and how many are free.",
    words="location area code",
)  # fmt: skip
numbers.add(
    "phone-numbers-several", "More than one", "People with more than one phone number", "One may be a spare.",
    table="phone-numbers-by-person", least={"numbers": 2}, words="two extra", also=("waste",),
)  # fmt: skip
