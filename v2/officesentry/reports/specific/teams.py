"""Teams, channels, the apps in them, and phones."""

from __future__ import annotations

from .categories import topic

# -- Teams ---------------------------------------------------------------------------------------

teams = topic("teams").family("All teams", "Every team, its channels, apps and last use.", "teams", "every-team")
teams.add("teams", "All", "All teams", "Channels, guests, apps and last use.", words="microsoft teams list")
teams.add(
    "teams-public", "Public", "Public teams", "Any member of staff can join and read everything.",
    only={"privacy": "Public"}, words="open visibility",
)  # fmt: skip
teams.add(
    "teams-new", "New this month", "Teams created in the last 30 days", "Newest first.",
    age={"created": "lt30"}, show=("created",), sort="-created", words="recent",
)  # fmt: skip
teams.add(
    "teams-busiest", "Busiest", "The busiest teams", "Most active people in 90 days.",
    least={"active-people-90-days": 1}, sort="-active-people-90-days", top=25, words="active usage adoption",
)  # fmt: skip
teams.add(
    "teams-most-channels", "Most channels", "Teams with the most channels", "Hard to follow once there are dozens.",
    sort="-channels", top=25, words="sprawl", also=("channels",),
)  # fmt: skip
teams.add(
    "teams-general-only", "One channel", "Teams with only one channel", "A group chat might do the job.",
    least={"channels": 1}, most={"channels": 1}, words="general sprawl", also=("channels",),
)  # fmt: skip
idle = topic("teams").family("Unused teams", "Teams nobody has used for 90 days.", "teams", "inactive-teams")
idle.add(
    "teams-unused", "90 days", "Teams not used for 90 days", "Ask the owner, then archive.",
    words="inactive stale dormant sprawl",
)  # fmt: skip
idle.add(
    "teams-unused-year", "Over a year old", "Unused teams made over a year ago",
    "They've had their chance: start with these.", age={"created": "gt365"}, sort="created",
    words="inactive stale old archive",
)  # fmt: skip
deleted = topic("teams").family(
    "Deleted teams", "Teams that can still be brought back.", "deleted-items", "deleted-teams-and-groups"
)
deleted.add(
    "teams-deleted", "Teams", "Deleted teams that can be restored", "With their files and conversations.",
    only={"kind": "Team"}, sort="days-left", words="recycle bin recover restore",
)  # fmt: skip

# -- Who is in teams -----------------------------------------------------------------------------

members = topic("team-people").family("Team members", "Who is in each team.", "group-membership", "every-membership")
members.add(
    "team-members", "Everyone", "Who is in each team", "One line for each person in each team.",
    only={"team": "Yes"}, words="membership people list",
)  # fmt: skip
members.add(
    "team-owners", "Owners", "Who owns each team", "Who to ask about it.",
    only={"team": "Yes", "owner": "Yes"}, words="ownership",
)  # fmt: skip
members.add(
    "team-guests", "Guests", "Guests in each team", "They can read the whole team, except its private channels.",
    only={"team": "Yes", "type": "Guest"}, words="external outside", also=("guest-access",),
)  # fmt: skip
members.add(
    "team-blocked", "Blocked accounts", "Blocked accounts still in a team", "Tidy up after leavers.",
    only={"team": "Yes", "account-status": "Disabled"}, words="disabled left leavers", also=("leavers",),
)  # fmt: skip
sizes = topic("team-people").family(
    "Team size and guests", "How many people and guests each team has.", "groups", "teams-and-groups"
)
sizes.add(
    "teams-largest", "Largest", "The largest teams", "A message here reaches the most people.",
    only={"team": "Yes"}, sort="-members", top=25, words="biggest members",
)  # fmt: skip
sizes.add(
    "teams-one-person", "One person or none", "Teams with one person or nobody in them",
    "Nobody to talk to. Usually safe to remove.", only={"team": "Yes"}, most={"members": 1},
    words="empty single member", also=("teams",),
)  # fmt: skip
sizes.add(
    "teams-with-guests", "With guests", "Teams that have guests", "Most guests first.",
    only={"team": "Yes"}, least={"guests": 1}, sort="-guests", words="external outside", also=("guest-access",),
)  # fmt: skip
sizes.add(
    "teams-public-with-guests", "Public, with guests", "Public teams that have guests",
    "What staff post there, people outside can read.", only={"team": "Yes", "visibility": "Public"},
    least={"guests": 1}, words="external outside open", also=("guest-access",),
)  # fmt: skip
problems = topic("team-people").family(
    "Team owner problems", "Teams with nobody, or one person, in charge.", "groups", "needs-attention"
)
problems.add(
    "teams-owner-problems", "All", "Teams with an owner problem", "No owner, one owner, or one who has left.",
    only={"type": "Team"}, words="ownerless orphaned",
)  # fmt: skip
problems.add(
    "teams-no-owner", "No owner", "Teams with no owner", "Nobody can let people in or change its settings.",
    only={"type": "Team", "problem": "No owner"}, words="ownerless orphaned",
)  # fmt: skip
problems.add(
    "teams-one-owner", "One owner", "Teams with only one owner", "One leaver away from having none.",
    only={"type": "Team", "problem": "Single owner"}, words="single",
)  # fmt: skip
problems.add(
    "teams-owner-left", "Owner has left", "Teams whose owners have all left",
    "It looks owned, but nobody is there.", only={"type": "Team"}, has={"problem": "disabled"},
    words="blocked disabled leaver ownerless", also=("leavers",),
)  # fmt: skip

# -- Channels ------------------------------------------------------------------------------------

channels = topic("channels").family(
    "Private and shared channels", "Channels with a member list of their own.", "teams", "private-and-shared-channels"
)
channels.add(
    "channels", "All", "Private and shared channels", "Being in the team isn't enough to see these.",
    words="teams members",
)  # fmt: skip
channels.add(
    "channels-private", "Private", "Private channels", "Hidden from the rest of the team.",
    only={"type": "Private"}, words="teams hidden",
)  # fmt: skip
channels.add(
    "channels-shared", "Shared", "Shared channels", "People can be in it without being in the team.",
    only={"type": "Shared"}, words="teams connect external",
)  # fmt: skip
channels.add(
    "channels-no-owner", "No owner", "Private and shared channels with no owner",
    "Nobody can add or remove people.", most={"owners": 0}, words="teams ownerless orphaned",
)  # fmt: skip
channels.add(
    "channels-one-owner", "One owner", "Private and shared channels with one owner",
    "One leaver away from having none.", least={"owners": 1}, most={"owners": 1}, words="teams single",
)  # fmt: skip
channels.add(
    "channels-new", "New this month", "Private and shared channels made in the last 30 days", "Newest first.",
    age={"created": "lt30"}, sort="-created", words="teams recent",
)  # fmt: skip
channels.add(
    "channels-not-read", "Not read", "Channels whose members we couldn't read", "Check these in Teams.",
    only={"members": "Not read"}, words="teams unread unknown",
)  # fmt: skip
others = topic("channels").family(
    "People outside in channels", "Guests and other companies' people.", "teams",
    "guests-and-people-from-other-organisations", also=("guest-access",),
)  # fmt: skip
others.add(
    "channel-outsiders", "All", "People outside in each channel", "Who they are, and which channel.",
    words="teams external guests",
)  # fmt: skip
others.add(
    "channel-guests", "Guests", "Guests in private and shared channels", "They have a guest account here.",
    only={"who": "Guest"}, words="teams external",
)  # fmt: skip
others.add(
    "channel-other-companies", "Other companies", "People from other companies in shared channels",
    "They have no guest account, so no list of guests shows them.",
    only={"who": "From another organisation"}, words="teams external b2b direct connect",
)  # fmt: skip

# -- Apps in teams -------------------------------------------------------------------------------

apps = topic("team-apps").family("Apps in teams", "Which apps were added to which team.", "teams", "apps-in-teams")
apps.add("team-apps", "All", "Apps in each team", "One line for each app in each team.", words="add-ins bots tabs")
apps.add(
    "team-apps-uploaded", "Uploaded", "Apps somebody uploaded to a team",
    "Not from the store or your company's app list. Ask who added it.", only={"source": "Custom upload"},
    words="sideloaded custom unapproved",
)  # fmt: skip
apps.add(
    "team-apps-own", "Your own", "Your company's own apps in teams", "From the company's own app list.",
    only={"source": "Your organisation"}, words="custom line of business",
)  # fmt: skip
apps.add(
    "team-apps-store", "From the store", "Store apps in teams", "Each one can see some of what's in the team.",
    only={"source": "Teams store"}, words="third-party",
)  # fmt: skip

# -- Phones --------------------------------------------------------------------------------------

numbers = topic("phone-numbers").family(
    "Phone numbers", "Every Teams number, and who has it.", "phone-numbers", "phone-numbers"
)
numbers.add("phone-numbers", "All", "All phone numbers", "Who or what each one rings.", words="teams telephone did")
numbers.add(
    "phone-numbers-people", "People", "Phone numbers people have", "One line for each person's number.",
    only={"used-for": "A person"}, words="teams direct dial user",
)  # fmt: skip
numbers.add(
    "phone-numbers-free", "Free", "Phone numbers nobody has", "Ready for the next starter.",
    only={"used-for": "Nobody"}, words="unassigned spare available",
)  # fmt: skip
numbers.add(
    "phone-numbers-menus", "Menus and queues", "Phone numbers for menus and queues", "The main lines.",
    only={"used-for": "Auto attendant or call queue"}, words="ivr reception hunt group",
)  # fmt: skip
numbers.add(
    "phone-numbers-conferences", "Conferences", "Phone numbers for dialling into meetings", "Audio conferencing.",
    only={"used-for": "Audio conferencing"}, words="dial-in bridge",
)  # fmt: skip
numbers.add(
    "phone-numbers-private", "Private lines", "Private phone lines", "A second number only some callers know.",
    only={"line": "Private line"}, show=("line",), words="second line",
)  # fmt: skip
numbers.add(
    "phone-numbers-not-working", "Not working yet", "Phone numbers that aren't working yet",
    "Still being set up, or setting up failed.", but={"state": "Working"}, words="pending failed assignment",
)  # fmt: skip
numbers.add(
    "phone-numbers-calling-plan", "Calling Plan", "Phone numbers bought from Microsoft", "On a Calling Plan.",
    only={"provided-by": "Calling Plan"}, words="carrier",
)  # fmt: skip
numbers.add(
    "phone-numbers-operator", "Your operator", "Phone numbers from a phone company",
    "Through Operator Connect or your own line.", only={"provided-by": ["Operator Connect", "Direct Routing"]},
    words="carrier sbc sip trunk",
)  # fmt: skip
spare = topic("phone-numbers").family(
    "Wasted numbers and plans", "Numbers and calling plans nobody uses.", "phone-numbers", "numbers-nobody-uses",
    also=("waste",),
)  # fmt: skip
spare.add(
    "phone-numbers-unused", "Numbers", "Phone numbers nobody uses", "Not assigned, or their person has left.",
    words="teams unassigned waste",
)  # fmt: skip
spare.add(
    "phone-numbers-leavers", "Of leavers", "Phone numbers held by blocked accounts",
    "Callers get no answer. Move it to somebody else.", only={"why": "Its user's account is blocked"},
    words="disabled left offboarding", also=("leavers",),
)  # fmt: skip
spare.add(
    "calling-plans-no-number", "Plans, no number", "Calling plans without a phone number",
    "Paid for each month, and can't be rung.", table="calling-plans-without-a-number", words="licence waste cost",
)  # fmt: skip

calls = topic("calls").family(
    "Calls", "How much the phones are used, and what it costs.", "phone-calls", "month-by-month"
)
calls.add(
    "calls-by-month", "By month", "Phone calls by month", "Made, received, minutes and cost.", words="teams usage"
)
calls.add(
    "calls-by-country", "By country", "Where phone calls went", "Calls and minutes for each country.",
    table="where-calls-went", words="international abroad destination",
)  # fmt: skip
calls.add(
    "calls-by-carrier", "By carrier", "How phone calls were carried", "By Microsoft, a phone company or your own line.",
    table="how-calls-were-carried", words="calling plan operator connect direct routing",
)  # fmt: skip
