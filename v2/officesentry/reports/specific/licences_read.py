"""The licence and usage entries from what's been read since 2.28. Their rows are in ``detail_tables.py``."""

from __future__ import annotations

from . import licences_joined  # noqa: F401  (so its families come first in each topic)
from .categories import topic

sold = topic("bought").family(
    "Who sold each subscription", "You, another partner, or nobody Microsoft names.", "subscription-sellers",
    "who-sold-each-subscription", also=("renewals",),
)  # fmt: skip
sold.add(
    "who-sold-each", "All", "Who sold each subscription", "Find what a client still buys from somebody else.",
    words="reseller partner distributor csp direct microsoft elsewhere supplier",
)  # fmt: skip

off = topic("holders").family(
    "Services switched off", "Who has a licence with part of it off.", "services-off",
    "services-switched-off-for-people",
)  # fmt: skip
off.add(
    "services-switched-off", "All", "People with part of a licence switched off",
    "One reason somebody with a licence can't open Teams.",
    words="disabled service plans apps turned off missing teams exchange feature",
)  # fmt: skip

ways = topic("holders").family(
    "One licence, set up two ways", "The same licence with different services on.", "licence-setups",
    "the-same-licence-set-up-in-different-ways",
)  # fmt: skip
ways.add(
    "licence-set-up-differently", "All", "The same licence set up in different ways", "Is the difference meant?",
    words="inconsistent service plans disabled options standard",
)  # fmt: skip

by_group = topic("given-out").family(
    "Groups that switch services off", "What a group's licence leaves out.", "groups-services-off",
    "groups-that-switch-services-off", also=("groups",),
)  # fmt: skip
by_group.add(
    "groups-switching-off", "All", "Groups that give a licence with services off",
    "Everybody in the group goes without them.", words="group-based licensing disabled service plans",
)  # fmt: skip

teams = topic("usage").family(
    "What people use Teams on", "Computers, phones and the web.", "teams-devices", "what-people-use-teams-on",
    also=("teams",),
)  # fmt: skip
teams.add(
    "teams-by-device", "All", "What each person uses Teams on", "Windows, a Mac, a phone, a tablet or the web.",
    words="desktop mobile ios android iphone browser platform client",
)  # fmt: skip
teams.add(
    "teams-only-on-phone", "Phone only", "People who only use Teams on a phone",
    "Do they have a computer to work on?", only={"kind": "Phone only"},
    words="mobile frontline ios android never computer",
)  # fmt: skip

meetings = topic("usage").family(
    "Meetings by department", "Never for one person.", "meetings-by-department", "meetings-by-department",
    also=("teams",),
)  # fmt: skip
meetings.add(
    "meetings-each-department", "Meetings", "Teams meetings by department, office or country",
    "Pick what to split by in the filter.", only={"group-by": "Department"},
    words="organised attended joined calls team company adoption",
)  # fmt: skip
meetings.add(
    "meeting-hours", "Hours", "Hours of audio, video and screen sharing by department", "Added up for everyone in it.",
    only={"group-by": "Department"}, show=("audio-hours", "video-hours", "screen-sharing-hours"),
    words="calls camera time duration minutes",
)  # fmt: skip

shared = topic("teams").family(
    "Organisations people share channels with", "Shared channels, not guests.", "teams-shared-with",
    "organisations-people-share-teams-channels-with", also=("usage",),
)  # fmt: skip
shared.add(
    "teams-other-organisations", "All", "Other organisations people share Teams channels with",
    "Who works with whom outside.", words="external companies shared channels b2b direct connect partners",
)  # fmt: skip

files = topic("usage").family(
    "What people do with files", "In OneDrive and on SharePoint sites.", "file-use", "what-people-do-with-files",
    also=("onedrive", "sites"),
)  # fmt: skip
files.add(
    "onedrive-use", "OneDrive", "What each person does in OneDrive", "Files opened, synced and shared in 30 days.",
    only={"where": "OneDrive"}, words="activity sync backup adoption viewed edited",
)  # fmt: skip
files.add(
    "sharepoint-use", "SharePoint", "What each person does in SharePoint",
    "Files opened, synced and shared, and pages visited.", only={"where": "SharePoint"}, show=("pages-visited",),
    words="activity sites intranet viewed edited sync adoption",
)  # fmt: skip
files.add(
    "shared-outside-lately", "Shared outside", "People who shared files outside in the last 30 days",
    "Counts sharing done in those days, not what's shared now.", least={"shared-outside": 1},
    words="external sharing guests anyone link recent",
)  # fmt: skip

engage = topic("usage").family(
    "Who uses Viva Engage", "Once called Yammer.", "engage-use", "who-uses-viva-engage",
)  # fmt: skip
engage.add(
    "viva-engage-use", "All", "Who has Viva Engage and who uses it", "Is anybody there?",
    words="yammer community social network last used",
)  # fmt: skip

daily = topic("usage").family(
    "People using Microsoft 365 each day", "For each service.", "people-by-day",
    "people-using-microsoft-365-each-day",
)  # fmt: skip
daily.add(
    "active-people-by-day", "All", "How many people use Microsoft 365 each day", "Pick a service or a day of the week.",
    words="daily active users busiest quiet weekend trend",
)  # fmt: skip
