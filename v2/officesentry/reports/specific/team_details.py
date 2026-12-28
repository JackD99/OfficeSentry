"""How each team, channel and phone number is set up and used (the rows: ``team_details_tables.py``)."""

from __future__ import annotations

from .categories import topic

active = topic("teams").family(
    "Channels and guests in use", "What's used in each team, not just there.", "team-activity",
    "who-and-what-is-active-in-each-team",
)  # fmt: skip
active.add(
    "teams-active", "All", "Who and what is active in each team", "Channels, guests and other companies.",
    words="usage adoption",
)  # fmt: skip
active.add(
    "teams-guests-active", "Active guests", "Teams where guests are active", "Work with people outside that's live.",
    least={"active-guests": 1}, sort="-active-guests", words="external outside", also=("guest-access",),
)  # fmt: skip
active.add(
    "teams-companies-active", "Other companies", "Teams where people from other companies are active",
    "In shared channels, with no guest account.", least={"active-people-from-other-companies": 1},
    sort="-active-people-from-other-companies", words="external shared channel b2b direct connect",
    also=("guest-access",),
)  # fmt: skip
active.add(
    "teams-few-channels-used", "Few channels used", "Teams that use under half their channels",
    "Four channels or more. Ask which could be archived.", least={"channels": 4}, most={"share-used": "49%"},
    sort="share-used", words="sprawl unused quiet", also=("channels",),
)  # fmt: skip
active.add(
    "teams-shared-channels-idle", "Shared, not used", "Teams with shared channels nobody seems to use",
    "Microsoft can miss some with people from outside, so ask first.", least={"shared-channels": 1},
    most={"shared-channels-used": 0}, words="unused external", also=("channels",),
)  # fmt: skip

rules = topic("teams").family(
    "Team settings", "What members and guests can change.", "teams", "what-members-and-guests-can-change"
)
rules.add("teams-settings", "All", "Settings of every team", "Side by side, to spot the odd one out.", words="compare")
rules.add(
    "teams-archived", "Archived", "Archived teams", "Nobody can post or change files until one is restored.",
    only={"archived": "Yes"}, words="read-only closed",
)  # fmt: skip
rules.add(
    "teams-guests-delete", "Guests delete channels", "Teams where guests can delete channels",
    "Turn this off: they hardly ever need it.", only={"guests-delete-channels": "Yes"}, words="external remove",
    also=("guest-access", "channels"),
)  # fmt: skip
rules.add(
    "teams-guests-add", "Guests add channels", "Teams where guests can add channels", "And rename them.",
    only={"guests-add-channels": "Yes"}, words="external create", also=("guest-access", "channels"),
)  # fmt: skip
rules.add(
    "teams-members-apps", "Members add apps", "Teams where any member can add apps",
    "Each app may see what's in the team.", only={"members-add-apps": "Yes"}, words="install bots",
    also=("team-apps",),
)  # fmt: skip
rules.add(
    "teams-members-delete", "Members delete channels", "Teams where any member can delete channels",
    "A deleted channel can be restored for 30 days.", only={"members-delete-channels": "Yes"}, words="remove",
    also=("channels",),
)  # fmt: skip

messages = topic("teams").family(
    "Messages", "Who can change or delete what was said.", "team-messages", "what-can-be-done-to-messages-in-each-team"
)
messages.add(
    "teams-messages", "All", "What can be done to messages in each team", "Edit, delete, and owners' say.",
    words="chat posts settings",
)  # fmt: skip
messages.add(
    "teams-messages-delete", "People delete", "Teams where people can delete their messages",
    "The record of what was agreed can go.", only={"people-delete-their-own": "Yes"}, words="chat posts evidence",
)  # fmt: skip
messages.add(
    "teams-messages-owners", "Owners can't", "Teams whose owners can't delete a message",
    "Only whoever wrote it can take it down, if they may.", only={"owners-delete-anybody-s": "No"},
    words="chat posts moderate remove",
)  # fmt: skip

channels = topic("channels").family("Every channel", "Every channel in every team.", "channel-list", "every-channel")
channels.add("channels-all", "All", "Every channel in every team", "Standard, private and shared.", words="list")
channels.add(
    "channels-archived", "Archived", "Archived channels", "Closed, but still there to read.",
    only={"archived": "Yes"}, words="read-only closed",
)  # fmt: skip
channels.add(
    "channels-email", "Email address", "Channels with an email address",
    "Mail sent there is posted in the channel. Check each still needs one.", only={"has-an-email-address": "Yes"},
    words="inbound mail post external",
)  # fmt: skip

numbers = topic("phone-numbers").family(
    "How numbers are set up", "Emergency addresses, moves and uses.", "phone-number-details",
    "what-each-phone-number-is-set-up-for",
)  # fmt: skip
numbers.add(
    "phone-numbers-setup", "All", "What each phone number is set up for", "And what it can be given to.",
    words="capabilities emergency porting",
)  # fmt: skip
numbers.add(
    "phone-numbers-no-address", "No emergency address", "Phone numbers with no emergency address recorded",
    "Microsoft has none. Ask your phone company if it does.", only={"emergency-address": "None recorded"},
    words="999 112 911 e911 location",
)  # fmt: skip
numbers.add(
    "phone-numbers-moving", "Being moved in", "Phone numbers on their way from another provider",
    "Don't cancel the old line until these are done.", only={"moved-from-another-provider": "On its way, date agreed"},
    words="port porting transfer",
)  # fmt: skip
numbers.add(
    "phone-numbers-for-menus", "Free, for menus", "Free numbers a menu or queue can have",
    "Not every number can be one.", only={"used-for": "Nobody"}, has={"can-be-given-to": "menu or queue"},
    words="auto attendant call queue service toll-free",
)  # fmt: skip
