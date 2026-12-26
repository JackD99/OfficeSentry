"""Licences and usage: what's bought, who holds it, what it costs, what's wasted, and how much Microsoft 365 is used.

People are listed here so somebody can help them, fix something or free a licence. Nothing puts them in order of how
much they do.
"""

from __future__ import annotations

from .categories import topic

# -- What's bought ---------------------------------------------------------------------------------

LIVE = ["Active", "Trial", "Grace period"]  # a suspended licence has none left either, and buying more won't help

bought = topic("bought").family(
    "Licences and how many are left", "Every licence here, how many are given out and how many are spare.",
    "subscriptions", "subscriptions",
)  # fmt: skip
bought.add(
    "licences-bought", "All", "Every licence and how many are left", "Check here before promising one to a starter.",
    words="licenses skus products subscriptions seats available owned",
)  # fmt: skip
bought.add(
    "licences-none-left", "None left", "Licences with none left",
    "The next starter can't have one until more are bought.",
    only={"status": LIVE}, most={"available": 0}, sort="available", words="run out full exhausted all assigned",
)  # fmt: skip
bought.add(
    "licences-short", "Too many given out", "More licences given out than bought",
    "Somebody's licence has stopped working, or soon will.", only={"status": LIVE}, most={"available": -1},
    sort="available",
    words="over assigned overallocated short negative more people than licences",
)  # fmt: skip
bought.add(
    "licences-nearly-gone", "One or two left", "Licences with only one or two left",
    "Buy more before the next starter.",
    only={"status": LIVE}, least={"available": 1}, most={"available": 2}, sort="available",
    words="running low almost out few left",
)  # fmt: skip
bought.add(
    "licences-spare", "Spare", "Paid licences nobody has", "Give them out, or drop them at the next renewal.",
    only={"status": ["Active", "Grace period"]}, least={"available": 1},
    but={"price-month": ["Free", "Trial"]}, sort="-available",
    words="unassigned unused available surplus extra seats", also=("waste",),
)  # fmt: skip
bought.add(
    "licences-free", "Free", "Free licences", "They cost nothing, and people often sign up for them on their own.",
    only={"price-month": "Free"}, sort="-assigned", words="self service sign-up viral trial flow power bi",
)  # fmt: skip
bought.add(
    "licences-company-wide", "For the whole company", "Licences for the company, not for people",
    "Storage, capacity and the like. Nobody is given one.", only={"assigned": ""},
    words="tenant level capacity storage add-on not per user",
)  # fmt: skip

months = topic("bought").family(
    "Licences month by month", "How many were bought and given out at the end of each month.",
    "licence-changes", "licences-by-month",
)  # fmt: skip
months.add(
    "licences-by-month", "All", "Licences bought and given out by month",
    "This month is so far. History starts when Office Sentry first read this client.",
    words="history trend growth licence count over time billing",
)  # fmt: skip
months.add(
    "licences-month-up", "More given out", "Months when more licences were given out",
    "Compare these with the starters you know about.", least={"change-in-assigned": 1}, words="increase growth history",
)  # fmt: skip
months.add(
    "licences-month-down", "Fewer given out", "Months when fewer licences were given out",
    "Check the number bought came down too.", most={"change-in-assigned": -1},
    words="decrease reduction history leavers",
)  # fmt: skip
months.add(
    "licences-month-new", "First seen", "Licences that were new that month",
    "Bought or started since the month before.",
    only={"change-in-assigned": "New"}, words="added product first time history",
)  # fmt: skip
months.add(
    "licences-month-full", "None spare", "Months with no spare licences", "How often this client runs out.",
    most={"available": 0}, words="ran out full history short",
)  # fmt: skip

# -- Renewals and dates ----------------------------------------------------------------------------

renewals = topic("renewals").family(
    "Subscriptions and their dates", "When each subscription next renews, ends or is deleted.",
    "subscriptions", "renewals-and-expiry",
)  # fmt: skip
renewals.add(
    "renewals", "All", "Every subscription and its next date", "The soonest first.",
    sort="next-renewal-or-end", words="expiry expiring renewal date billing calendar subscriptions list",
)  # fmt: skip
renewals.add(
    "renewals-30", "Next 30 days", "Subscriptions with a date in the next 30 days",
    "Change the number of licences before the date, not after.", only={"ends-within": "30 days"},
    sort="next-renewal-or-end", words="expiring soon due this month renew",
)  # fmt: skip
renewals.add(
    "renewals-90", "Next 90 days", "Subscriptions with a date in the next 90 days", "Time to plan any changes.",
    only={"ends-within": ["30 days", "60 days", "90 days"]}, sort="next-renewal-or-end",
    words="upcoming renewals quarter due",
)  # fmt: skip
renewals.add(
    "renewals-passed", "Date has passed", "Subscriptions whose date has passed",
    "Check in Microsoft what happened to each.",
    only={"ends-within": "Passed"}, sort="next-renewal-or-end", words="overdue expired missed late",
)  # fmt: skip
renewals.add(
    "trials-running", "Trials", "Trials running now", "Buy it before the date, or people lose what it gave them.",
    only={"status": "Trial"}, sort="next-renewal-or-end", words="trial evaluation free test",
)  # fmt: skip
renewals.add(
    "trials-ending", "Trials ending soon", "Trials that end in the next 30 days", "Decide on each one now.",
    only={"status": "Trial", "ends-within": "30 days"}, sort="next-renewal-or-end", words="trial expiring evaluation",
)  # fmt: skip
renewals.add(
    "subscriptions-grace", "Grace period", "Subscriptions that lapsed but still work",
    "Renew before the date, or people lose access.", only={"status": "Grace period"}, sort="next-renewal-or-end",
    words="expired warning lapsed payment",
)  # fmt: skip
renewals.add(
    "subscriptions-suspended", "Stopped", "Subscriptions that have stopped working",
    "After the date, Microsoft deletes it and the data with it.", only={"status": ["Suspended", "Locked out"]},
    sort="next-renewal-or-end", words="suspended disabled locked expired deleted data loss",
)  # fmt: skip
renewals.add(
    "subscriptions-ended", "Ended", "Subscriptions that have ended", "What this client no longer has.",
    only={"status": "Ended"}, sort="-next-renewal-or-end", words="cancelled expired deleted past old",
)  # fmt: skip
renewals.add(
    "subscriptions-new", "Started lately", "Subscriptions started in the last 30 days", "Check them against the order.",
    age={"started": "lt30"}, sort="-started", words="new purchase bought recently added",
)  # fmt: skip
renewals.add(
    "subscriptions-old", "Over a year old", "Active subscriptions started over a year ago",
    "Renewed at least once. Check the number still fits.", only={"status": "Active"}, age={"started": "gt365"},
    sort="started", words="long running review old renewed",
)  # fmt: skip
renewals.add(
    "subscriptions-no-date", "No date", "Subscriptions with no renewal date",
    "Microsoft gives no date for these. Look in the billing pages or Partner Center.",
    but={"status": "Ended"}, age={"next-renewal-or-end": "none"}, words="missing unknown date perpetual",
)  # fmt: skip

# -- Who holds what --------------------------------------------------------------------------------

holders = topic("holders").family(
    "Who has which licence", "One row for each licence each account holds.", "subscriptions", "who-has-which-licence"
)
holders.add(
    "licence-holders", "All", "Who has which licence", "Pick a licence in the filter to see everyone who has it.",
    words="users with license assigned list holders sku", also=("given-out",),
)  # fmt: skip
holders.add(
    "licence-holders-direct", "Given by hand", "Licences given by hand",
    "Nobody takes these back when someone changes job. A group would.", only={"assigned": "Directly"},
    words="direct assignment manual individually", also=("given-out",),
)  # fmt: skip
holders.add(
    "licence-holders-group", "Given by a group", "Licences that come from a group",
    "To take one away, take the person out of the group.", only={"assigned": "By group"},
    words="group based licensing inherited", also=("given-out",),
)  # fmt: skip
holders.add(
    "licence-holders-no-teams", "Without Teams", "People on a plan sold without Teams",
    "They need a Teams licence as well to use it.", has={"licence": "(no Teams)"}, words="eea europe no teams edition",
)  # fmt: skip
holders.add(
    "licence-holders-stopped", "Stopped working", "People whose licence has stopped working",
    "What it came with is suspended, so they've lost what it gave them.", only={"state": "Subscription suspended"},
    words="suspended expired lost access affected",
)  # fmt: skip

gaps = topic("holders").family(
    "Licensed accounts to check", "Accounts with a licence and something odd about them.", "all-users", "every-account"
)
gaps.add(
    "licensed-guests", "Guests", "Guests with a licence", "Guests rarely need one. Check who asked for it.",
    only={"type": "Guest"}, but={"licences": ""}, words="external b2b waste", also=("waste", "guests"),
)  # fmt: skip
gaps.add(
    "licensed-no-department", "No department", "Licensed people with no department",
    "Their licence can't be charged to a part of the business.", only={"type": "Member", "department": ""},
    but={"licences": ""}, words="cost centre recharge missing blank", also=("missing-details",),
)  # fmt: skip
gaps.add(
    "licensed-no-manager", "No manager", "Licensed people with no manager",
    "Nobody to ask whether the licence is still needed.", only={"type": "Member", "manager": ""},
    but={"licences": ""}, words="missing blank approver",
)  # fmt: skip
gaps.add(
    "licensed-new", "New this month", "Licensed accounts created in the last 30 days",
    "Starters who are ready to work.",
    age={"created": "lt30"}, but={"licences": ""}, show=("created",), sort="-created",
    words="joiners starters new users", also=("starters",),
)  # fmt: skip

# -- How they're given out -------------------------------------------------------------------------

problems = topic("given-out").family(
    "Licence problems",
    "Licences that didn't arrive, and what to do about each.",
    "subscriptions",
    "assignment-problems",
)
problems.add(
    "licence-problems", "All", "Every licence problem", "Each one says what it means and what to do.",
    words="assignment errors issues failed",
)  # fmt: skip
problems.add(
    "licence-errors", "Errors", "Licences Microsoft couldn't give out",
    "The person has gone without all or part of it.", only={"problem": "Licence error"},
    words="licence errors failed group licensing assignment",
)  # fmt: skip
problems.add(
    "licence-errors-none-left", "None left", "People waiting because no licence is left",
    "Buy more, or take one back from someone else.", only={"problem": "Licence error"},
    has={"what-it-means": "Not enough licences"}, words="count violation waiting queue short",
)  # fmt: skip
problems.add(
    "licence-errors-clash", "Two that clash", "People with two licences that can't be combined",
    "Take one of the two away.", only={"problem": "Licence error"}, has={"what-it-means": "can't be combined"},
    words="conflict mutually exclusive incompatible",
)  # fmt: skip
problems.add(
    "licence-errors-needs-another", "Needs another first", "Add-ons without the plan they need",
    "The add-on does nothing until the main licence is there.", only={"problem": "Licence error"},
    has={"what-it-means": "Needs another licence"}, words="dependency violation missing base plan addon",
)  # fmt: skip
problems.add(
    "licence-errors-country", "Not sold there", "Licences not sold in the person's country",
    "Often the country on the account is wrong.", only={"problem": "Licence error"},
    has={"what-it-means": "Isn't sold for use"}, words="usage location prohibited region",
)  # fmt: skip
problems.add(
    "licence-errors-address", "Same address twice", "Licences stopped by an address used twice",
    "Two accounts have the same email address.", only={"problem": "Licence error"},
    has={"what-it-means": "Clashes with another account"}, words="proxy address uniqueness duplicate email",
)  # fmt: skip
problems.add(
    "licence-given-twice", "Given twice", "Licences given by hand and by a group",
    "Leaving the group won't take it away, which is how leavers keep licences.",
    only={"problem": "Directly and by group"}, words="duplicate direct and inherited both",
)  # fmt: skip
problems.add(
    "licence-no-country", "No country set", "Licensed people with no country set",
    "Microsoft needs one before it can give a licence by hand.", only={"problem": "No usage location"},
    words="usage location missing blank region", also=("missing-details",),
)  # fmt: skip

givers = topic("given-out").family(
    "Groups that give out licences", "Join the group, get the licence.", "subscriptions", "groups-that-assign-licences"
)
givers.add(
    "licence-groups", "All", "Groups that give out licences", "Whoever can add people to these can spend money.",
    words="group based licensing", also=("special-groups",),
)  # fmt: skip
givers.add(
    "licence-groups-errors", "With errors", "Groups that couldn't give everyone a licence",
    "Somebody in the group has gone without.",
    least={"errors": 1}, sort="-errors", words="failed problem group licensing",
)  # fmt: skip
givers.add(
    "licence-groups-nobody", "Nobody licensed", "Licence groups that give nobody a licence",
    "Left over, or not working. Check before removing one.", most={"people-licensed-through-it": 0},
    words="empty unused group",
)  # fmt: skip
givers.add(
    "licence-groups-rule", "By a rule", "Licence groups that fill themselves by a rule",
    "A wrong department on an account can cost a licence.", only={"membership": "Dynamic"}, words="dynamic membership",
)  # fmt: skip
givers.add(
    "licence-groups-ad", "From Active Directory", "Licence groups run from Active Directory",
    "Who gets a licence is decided on the client's own server.", only={"membership": "Synced from AD"},
    words="synced on-premises hybrid", also=("directory-sync",),
)  # fmt: skip
givers.add(
    "licence-groups-by-hand", "Filled by hand", "Licence groups filled by hand",
    "Leavers stay in these until somebody takes them out.", only={"membership": "Assigned"},
    words="static manual members",
)  # fmt: skip

# -- What it costs ---------------------------------------------------------------------------------

costs = topic("costs").family(
    "What each licence costs", "Licences at the prices on the Licence prices page.", "subscriptions", "subscriptions"
)
costs.add(
    "licence-costs", "All paid", "What each licence costs a month", "The dearest first, at your prices.",
    but={"cost-month": ["", "Not priced"]}, show=("price-month",), sort="-cost-month",
    words="monthly cost spend bill price money",
)  # fmt: skip
costs.add(
    "licence-costs-no-price", "No price", "Licences with no price", "Every total leaves these out until you add one.",
    only={"price-month": "Not priced"}, but={"status": ["Suspended", "Locked out", "Ended"]},
    words="unpriced missing price not counted",
)  # fmt: skip

# -- Waste and savings -----------------------------------------------------------------------------

waste = topic("waste").family(
    "Waste by licence", "Paid licences nobody uses, and what they cost.", "licences", "waste-by-subscription"
)
waste.add(
    "waste", "All", "Waste for each paid licence", "Spares, and those on blocked or quiet accounts.",
    words="unused licenses saving money cost", also=("costs",),
)  # fmt: skip
waste.add(
    "waste-some", "Some waste", "Licences with some going to waste", "The most costly first.",
    only={"flag": ["medium", "low"]}, sort="-waste-month", words="unused saving money",
)  # fmt: skip
waste.add(
    "waste-spare", "Nobody has them", "Licences paid for and given to nobody",
    "The safest to drop at the next renewal.",
    least={"unassigned": 1}, sort="-unassigned", words="unassigned spare surplus",
)  # fmt: skip
waste.add(
    "waste-blocked", "On blocked accounts", "Licences with some on blocked accounts",
    "Check each mailbox and OneDrive is kept before you take one back.", least={"on-disabled-accounts": 1},
    sort="-on-disabled-accounts", words="disabled leavers",
)  # fmt: skip
waste.add(
    "waste-quiet", "On quiet accounts", "Licences with some on accounts nobody uses",
    "Nobody has signed in for 90 days. Ask before you take one back.", least={"on-inactive-accounts": 1},
    sort="-on-inactive-accounts", words="inactive stale",
)  # fmt: skip
waste.add(
    "waste-no-price", "No price", "Wasted licences with no price", "Add a price to see what they cost.",
    only={"flag": "low"}, words="unpriced not counted",
)  # fmt: skip
waste.add(
    "waste-none", "Fully used", "Paid licences with no waste", "Every one is given to somebody who uses it.",
    least={"purchased": 1},
    most={"unassigned": 0, "on-disabled-accounts": 0, "on-inactive-accounts": 0}, words="efficient all used",
)  # fmt: skip

review = topic("waste").family(
    "Accounts to take a licence from", "Blocked or quiet accounts that cost money.", "licences", "accounts-to-review"
)
review.add(
    "waste-accounts", "All", "Accounts holding a licence nobody uses",
    "Shared mailboxes that need their licence are left out.", words="disabled inactive reclaim cost waste",
)  # fmt: skip
review.add(
    "waste-accounts-never", "Never used", "Licensed accounts nobody has ever signed in to",
    "Paid for since the day it was given.", only={"status": "Never signed in"}, words="unused new never logged in",
)  # fmt: skip
review.add(
    "waste-accounts-year", "Over a year", "Licensed accounts not used for over a year",
    "The longest waits first.", age={"last-sign-in": "gt365"}, sort="last-sign-in", words="stale dormant long",
)  # fmt: skip

overlaps = topic("waste").family(
    "Licences paid for twice", "One licence already includes the other.", "licences", "overlapping-licences"
)
overlaps.add(
    "licence-overlaps", "All", "People whose second licence adds nothing", "Take the smaller one away.",
    words="overlapping duplicate redundant included bundle", also=("holders",),
)  # fmt: skip

moves = topic("waste").family(
    "People who could have a cheaper licence", "Judged on what each person used in the last 30 days.",
    "licence-rightsizing", "could-move-to-a-cheaper-licence",
)  # fmt: skip
moves.add(
    "cheaper-licences", "All", "People who could have a cheaper licence", "The biggest savings first.",
    words="cheaper plan rightsizing downgrade optimise saving", also=("costs",),
)  # fmt: skip
moves.add(
    "cheaper-licences-nothing", "Uses nothing", "People who sign in but use nothing they're paid for",
    "Ask what the account is for before you take the licence back.", has={"why": "No activity in"},
    words="remove licence inactive unused zero use",
)  # fmt: skip
moves.add(
    "cheaper-licences-email", "Only email", "People who only use email", "A mailbox-only licence may be enough.",
    has={"why": "Only used email"}, words="exchange online plan 1 mailbox downgrade",
)  # fmt: skip
moves.add(
    "cheaper-licences-desktop", "No desktop apps", "People with desktop Office who don't use it",
    "They work on the web or a phone. Ask before you move them.", has={"why": "desktop Office apps"},
    words="web only business basic downgrade word excel", also=("office-apps",),
)  # fmt: skip
moves.add(
    "cheaper-licences-still-mail", "Mail still arrives", "People who use nothing but still get email",
    "A shared mailbox keeps the mail with no licence.", has={"why": "still received"},
    words="convert shared mailbox unread",
)  # fmt: skip
moves.add(
    "cheaper-licences-protection", "Would lose protection", "Cheaper licences that take security away",
    "Intune, Conditional Access and Defender would go with it.", has={"why": "It also includes Intune"},
    words="security downgrade risk business premium",
)  # fmt: skip

cloud = topic("waste").family(
    "Cloud PCs nobody uses", "Windows 365 PCs that are paid for and idle.", "cloud-pcs", "cloud-pcs-nobody-uses",
    also=("cloud-pcs",),
)  # fmt: skip
cloud.add(
    "cloud-pcs-unused", "All", "Cloud PCs nobody uses", "Taking the licence back deletes the PC and what's on it.",
    words="windows 365 idle unused cost virtual desktop",
)  # fmt: skip
cloud.add(
    "cloud-pcs-unused-quiet", "Not used lately", "Cloud PCs not used for 30 days or more",
    "The person is still here. Ask whether they need it.", has={"why": "Not used since"}, sort="last-used",
    words="windows 365 idle inactive",
)  # fmt: skip
cloud.add(
    "cloud-pcs-unused-left", "Person has gone", "Cloud PCs whose person is blocked or gone",
    "Save anything that's needed first.", has={"why": "Its user's account"},
    words="windows 365 leaver disabled deleted",
)  # fmt: skip

calling = topic("waste").family(
    "Calling Plans with no number", "Paid for every month, and no number to use it with.", "phone-numbers",
    "calling-plans-without-a-number", also=("phone-numbers",),
)  # fmt: skip
calling.add(
    "calling-plans-no-number", "All", "People with a Calling Plan and no number",
    "Give them a number, or take it back.",
    words="teams phone pstn domestic calling plan unused",
)  # fmt: skip

# -- What they cover -------------------------------------------------------------------------------

covers = topic("covers").family(
    "Features you're licensed for", "Security and management features, and which licence brings each.",
    "licence-features", "what-your-licences-cover",
)  # fmt: skip
covers.add(
    "licence-features", "All", "Which features the licences bring", "And how many people each one covers.",
    words="entra id p1 p2 intune defender included plans capabilities",
)  # fmt: skip
covers.add(
    "licence-features-missing", "Not covered", "Features no licence here brings", "What a bigger plan would add.",
    only={"covered": "No"}, words="missing gap upgrade entra intune defender",
)  # fmt: skip
covers.add(
    "licence-features-nobody", "Covers nobody", "Features paid for that cover nobody",
    "The licence is there, and no active person has it.", only={"covered": "Yes"}, most={"people-covered": 0},
    words="unused security licence unassigned",
)  # fmt: skip

inside = topic("covers").family(
    "What each licence includes", "The features inside each licence this client has.",
    "licence-features", "what-each-licence-includes",
)  # fmt: skip
inside.add(
    "licence-contents", "All", "What each licence includes", "Find the licence to change when a feature is missing.",
    words="service plans features inside compare",
)  # fmt: skip
inside.add(
    "licence-contents-nobody", "Nobody has it", "Licences with features and nobody using them",
    "Bought for a feature, and not given to anyone.", most={"assigned": 0}, words="unassigned unused",
)  # fmt: skip

without = topic("covers").family(
    "What we can't check without a bigger licence", "Reports and checks that need something this client hasn't got.",
    "licence-features", "what-your-licences-leave-out",
)  # fmt: skip
without.add(
    "licence-gaps", "All", "Reports and checks the licences leave out",
    "Useful when you're making the case to upgrade.",
    words="missing blocked unavailable needs upgrade", also=("what-we-read",),
)  # fmt: skip
without.add(
    "licence-gaps-reports", "Reports", "Reports that need a bigger licence", "They stay empty until it's bought.",
    only={"kind": "Report"}, words="missing blocked unavailable",
)  # fmt: skip
without.add(
    "licence-gaps-checks", "Checks", "Checks that need a bigger licence", "They count as unknown, not as passed.",
    only={"kind": "Check"}, words="missing blocked unavailable security",
)  # fmt: skip
without.add(
    "licence-gaps-p1", "Entra ID P1", "What Entra ID P1 would let you see", "It comes with Business Premium.",
    only={"needs": "Entra ID P1"}, words="azure ad premium conditional access upgrade",
)  # fmt: skip
without.add(
    "licence-gaps-p2", "Entra ID P2", "What Entra ID P2 would let you see",
    "Risky sign-ins and admin roles on request.",
    only={"needs": "Entra ID P2"}, words="azure ad premium pim identity protection upgrade",
)  # fmt: skip
without.add(
    "licence-gaps-intune", "Intune", "What Intune would let you see", "Computers, phones and how they're set up.",
    only={"needs": "Intune"}, words="devices mdm endpoint upgrade",
)  # fmt: skip
without.add(
    "licence-gaps-defender", "Defender", "What Defender for Office 365 would let you see",
    "Dangerous links and files in email, and phishing tests.", has={"needs": "Defender for Office 365"},
    words="atp safe links attachments upgrade",
)  # fmt: skip

# -- Microsoft 365 use -----------------------------------------------------------------------------

services = topic("usage").family(
    "Use of each service", "How many licensed people used it in the last 30 days.", "usage", "usage-by-service"
)
services.add(
    "service-use", "All", "How many people use each service", "Email, Teams, OneDrive, SharePoint and Office apps.",
    words="adoption active users share percentage",
)  # fmt: skip
services.add(
    "service-use-low", "Used by under half", "Services used by half the people or fewer",
    "Where some training would go furthest.", most={"active-share": "50%"}, sort="active-share",
    words="low adoption underused training",
)  # fmt: skip

last = topic("usage").family(
    "When each person last used each service", "Email, Teams, OneDrive, SharePoint and Office apps.",
    "usage", "last-active-in-each-service",
)  # fmt: skip
last.add(
    "last-used-services", "All", "When each person last used each service",
    "Blank means their licence doesn't include it.",
    words="last activity date active users usage",
)  # fmt: skip
last.add(
    "last-used-nothing", "Nothing lately", "Licensed people who used nothing for 30 days",
    "Away, or no longer needing it. Ask before you take a licence back.", only={"flag": "low"},
    words="inactive idle unused no activity", also=("waste",),
)  # fmt: skip
for _key, _name, _column, _never, _stopped, _words in (
    ("email", "Email", "last-email", "Check it's a person's mailbox, not one for a shared address.",
     "They may have moved to another mailbox.", "exchange outlook mailbox"),
    ("teams", "Teams", "last-teams", "They may be missing messages meant for them.",
     "Messages sent to them may go unread.", "chat meetings"),
    ("onedrive", "OneDrive", "last-onedrive", "Their files may only be on their computer, with no copy.",
     "Check their files are still being saved somewhere safe.", "files backup sync"),
    ("sharepoint", "SharePoint", "last-sharepoint", "They may not know where the shared files are.",
     "They may be working from old copies of files.", "sites files intranet"),
    ("office", "Office apps", "last-office-apps", "Check they have the apps, and know they can use them.",
     "They may have changed how they work, or what they work on.", "word excel powerpoint"),
):  # fmt: skip
    last.add(
        f"{_key}-never-used", f"Never: {_name}", f"People who have never used {_name}" if _key != "email"
        else "People who have never used their email", _never, only={_column: "Never"},
        words=f"not using no activity adoption {_words}",
        also={"onedrive": ("onedrive",), "office": ("office-apps",)}.get(_key, ()),
    )  # fmt: skip
    last.add(
        f"{_key}-stopped", f"Stopped: {_name}", f"People who haven't used {_name} for 90 days" if _key != "email"
        else "People who haven't used their email for 90 days", _stopped, age={_column: "gt90"}, sort=_column,
        words=f"stopped using dropped off inactive {_words}",
    )  # fmt: skip

some = topic("usage").family(
    "Services people have and don't use", "Active people, and what they left alone in the last 30 days.",
    "licence-rightsizing", "licensed-but-not-used",
)  # fmt: skip
some.add(
    "services-unused", "All", "Active people who don't use every service", "Who to show what else they have.",
    words="adoption training unused features",
)  # fmt: skip
some.add(
    "services-unused-one", "Uses one only", "People who use only one service", "They have several, and use one.",
    only={"uses": ["Email", "Teams", "OneDrive", "SharePoint", "Office apps"]}, words="single service just email",
    also=("waste",),
)  # fmt: skip
for _key, _name, _about in (
    ("email", "Email", "They use something else here, and not their mailbox."),
    ("teams", "Teams", "Colleagues may think they've seen a message."),
    ("onedrive", "OneDrive", "Their files may only be on their computer."),
    ("sharepoint", "SharePoint", "They may not be using the shared files."),
    ("office", "Office apps", "Their licence includes Word, Excel and the rest."),
):
    some.add(
        f"services-unused-{_key}", f"Not {_name}", f"Active people who didn't use {_name} in the last 30 days", _about,
        only={"not-used-in-the-last-30-days": _name}, words="adoption training not using",
    )  # fmt: skip

counts = topic("usage").family(
    "Mailboxes nobody answers from", "Email comes in, and none goes out.", "usage", "activity-counts"
)
counts.add(
    "email-in-none-out", "Gets email, sends none", "People who get email and haven't sent any for 30 days",
    "Customers may be waiting for an answer. Check somebody reads it.", least={"emails-received": 1},
    most={"emails-sent": 0}, hide=("teams-messages", "calls", "meetings"),
    words="unread unanswered mailbox receive only",
    also=("mailboxes",),
)  # fmt: skip

# -- Office apps -----------------------------------------------------------------------------------

apps = topic("office-apps").family(
    "Office apps and where they're used", "People using each app, on each kind of device.",
    "usage", "office-apps-by-platform",
)  # fmt: skip
apps.add(
    "office-apps", "All", "How many people use each Office app", "On Windows, Mac, phones and the web.",
    words="word excel powerpoint outlook onenote teams platform adoption",
)  # fmt: skip

where = topic("office-apps").family(
    "Where people use Office", "Windows, Mac, phone or the web, in the last 30 days.",
    "usage", "last-active-in-each-service",
)  # fmt: skip
where.add(
    "office-used", "Anywhere", "Where each person uses Office", "Everyone who used an Office app, and on what.",
    but={"office-apps-on": ["None", "Not known"]}, words="platform windows mac mobile web",
)  # fmt: skip
where.add(
    "office-web-only", "Web only", "People who only use Office on the web", "A web-only licence may be enough.",
    only={"office-apps-on": "Web"}, words="browser online downgrade", also=("waste",),
)  # fmt: skip
where.add(
    "office-phone-only", "Phone only", "People who only use Office on a phone or tablet",
    "Often staff who are out on the road.", only={"office-apps-on": "Mobile"}, words="mobile tablet frontline",
)  # fmt: skip
where.add(
    "office-on-mac", "On a Mac", "People who use Office on a Mac", "Useful before a change that differs on Macs.",
    has={"office-apps-on": "Mac"}, words="apple macos",
)  # fmt: skip
where.add(
    "office-on-windows", "On Windows", "People who use Office on Windows", "Useful before an Office or Windows change.",
    has={"office-apps-on": "Windows"}, words="pc desktop",
)  # fmt: skip
where.add(
    "office-on-phone", "On a phone", "People who use Office on a phone or tablet",
    "Work files are open on these, so check the phones are protected.", has={"office-apps-on": "Mobile"},
    words="mobile ios android tablet byod",
)  # fmt: skip
where.add(
    "office-on-web", "On the web", "People who use Office on the web", "In a browser, on any computer.",
    has={"office-apps-on": "Web"}, words="browser online",
)  # fmt: skip

installs = topic("office-apps").family(
    "Where Office is installed", "Computers and phones each person has put Office on.", "usage", "office-installs"
)
installs.add(
    "office-installs", "All", "Where each person has installed Office", "Microsoft allows five of each kind.",
    words="activations devices microsoft 365 apps",
)  # fmt: skip
installs.add(
    "office-installs-pcs", "Four or more PCs", "People near the limit for PCs",
    "Microsoft allows five. Sign out of the old ones.",
    least={"pcs": 4}, sort="-pcs", words="activation limit too many windows",
)  # fmt: skip
installs.add(
    "office-installs-macs", "Four or more Macs", "People near the limit for Macs",
    "Microsoft allows five. Sign out of the old ones.",
    least={"macs": 4}, sort="-macs", words="activation limit too many apple",
)  # fmt: skip
installs.add(
    "office-installs-phones", "Four or more phones", "People near the limit for phones and tablets",
    "Microsoft allows five. Sign out of the old ones.", least={"phones-and-tablets": 4}, sort="-phones-and-tablets",
    words="activation limit too many mobile",
)  # fmt: skip
installs.add(
    "office-installs-old", "Over a year ago", "People who last installed Office over a year ago",
    "Often still on an old computer.", age={"last-activated": "gt365"}, sort="last-activated",
    words="stale activation outdated",
)  # fmt: skip
installs.add(
    "office-installs-shared", "Shared computers", "People using Office on a shared computer",
    "Remote desktops and front desks. These don't count towards the five.", only={"shared-computer": "Yes"},
    words="shared computer activation rds terminal server avd",
)  # fmt: skip
installs.add(
    "office-installs-visio", "Visio", "Who has installed Visio", "Compare with who has the licence.",
    has={"product": "Visio"}, words="diagram activation", also=("other-software",),
)  # fmt: skip
installs.add(
    "office-installs-project", "Project", "Who has installed Project", "Compare with who has the licence.",
    has={"product": "Project"}, words="planner activation", also=("other-software",),
)  # fmt: skip

# -- Copilot ---------------------------------------------------------------------------------------

copilot = topic("copilot").family(
    "People with Copilot", "Everyone with a Copilot licence, and when they last used it.",
    "copilot", "people-with-copilot",
)  # fmt: skip
copilot.add(
    "copilot-people", "All", "Everyone with Copilot", "And the apps they used it in.",
    words="microsoft 365 copilot licence users ai", also=("holders",),
)  # fmt: skip
copilot.add(
    "copilot-used", "Used this month", "People who used Copilot in the last 30 days", "Ask them what it's good for.",
    age={"last-used-copilot": "lt30"}, words="active ai adoption",
)  # fmt: skip
copilot.add(
    "copilot-stopped", "Stopped", "People who tried Copilot and stopped", "Find out why before the renewal.",
    age={"last-used-copilot": "gt30"}, sort="last-used-copilot", words="gave up inactive ai dropped",
)  # fmt: skip
copilot.add(
    "copilot-week-none", "Not this week", "People who haven't used Copilot for a week",
    "They may need a reminder of what it can do.", most={"days-used-last-7-days": 0}, words="inactive ai idle",
)  # fmt: skip
copilot.add(
    "copilot-not-reported", "Not reported yet", "People Microsoft's Copilot report doesn't list yet",
    "Usually a new licence. Look again in a few days.", only={"last-used-copilot": "Not in Microsoft's report yet"},
    words="new missing unknown ai",
)  # fmt: skip

idle = topic("copilot").family(
    "Copilot licences nobody uses", "Licences to move to someone else, or drop.", "copilot", "unused-copilot-licences",
    also=("waste",),
)  # fmt: skip
idle.add(
    "copilot-unused", "All", "Copilot licences nobody uses", "Those given in the last 14 days are left out.",
    words="waste cost ai reassign",
)  # fmt: skip
idle.add(
    "copilot-unused-never", "Never used", "Copilot licences never used once",
    "Show them how, or give it to someone else.",
    only={"why": "Never used"}, words="waste ai",
)  # fmt: skip
idle.add(
    "copilot-unused-blocked", "Blocked accounts", "Copilot licences on blocked accounts",
    "Nobody can use these. Move them.",
    only={"why": "Account blocked from sign-in"}, words="waste ai leavers disabled",
)  # fmt: skip

by_app = topic("copilot").family(
    "Copilot in each app", "How many people used it in each app.", "copilot", "copilot-in-each-app"
)
by_app.add(
    "copilot-apps", "All", "Which apps Copilot is used in", "In the last 30 days.",
    words="word excel teams outlook chat ai adoption",
)  # fmt: skip
by_app.add(
    "copilot-apps-none", "Used by nobody", "Apps where nobody uses Copilot", "Something to show people next.",
    most={"people-who-used-it": 0}, words="unused ai training",
)  # fmt: skip

following = topic("copilot").family(
    "Who could use Copilot next", "Busy people on a plan that can have it.", "copilot", "who-could-use-copilot-next"
)
following.add(
    "copilot-next", "All", "People who'd get the most from Copilot",
    "Who to offer an unused licence. It isn't a score of anyone's work.", words="candidates pilot rollout ai recommend",
)  # fmt: skip

plans = topic("copilot").family(
    "Copilot licences and cost", "What's bought, given out and used.", "copilot", "copilot-licences", also=("costs",)
)
plans.add(
    "copilot-licences", "All", "Copilot licences bought and used", "And what the unused ones cost a month.",
    words="cost price ai seats",
)  # fmt: skip
plans.add(
    "copilot-licences-spare", "Spare", "Copilot licences given to nobody", "Give them out, or drop them at renewal.",
    least={"not-assigned": 1}, sort="-not-assigned", words="unassigned ai waste",
)  # fmt: skip

charges = topic("copilot").family(
    "Copilot charges on top", "Pay-as-you-go charges Copilot Business can add.",
    "copilot", "copilot-business-extra-charges", also=("costs",),
)  # fmt: skip
charges.add(
    "copilot-charges", "All", "Copilot licences that could cost extra",
    "The most it could be, not what's been spent. Check it in Microsoft's Cost Management.",
    words="credits pay as you go usage based billing limit ai",
)  # fmt: skip
charges.add(
    "copilot-charges-may-be-on", "May be on now", "Copilot licences whose extra charges may be on",
    "Bought since the change, or we can't tell when.", only={"flag": "medium"},
    words="credits pay as you go billing ai",
)  # fmt: skip

# -- Azure spending --------------------------------------------------------------------------------

azure = topic("azure-spending").family(
    "Azure subscriptions and spending", "What each has cost this month.", "azure-overview", "subscriptions"
)
azure.add(
    "azure-spending", "All", "Azure spending this month", "For each subscription, against its budget.",
    words="cost bill cloud spend",
)  # fmt: skip
azure.add(
    "azure-no-budget", "No budget", "Azure subscriptions with no budget", "Nobody would be told about a big bill.",
    only={"budget": "None set"}, words="unlimited alert missing",
)  # fmt: skip
azure.add(
    "azure-payment-overdue", "Payment overdue", "Azure subscriptions with a payment overdue",
    "Microsoft can switch them off.", only={"state": "Payment overdue"}, words="past due unpaid bill",
)  # fmt: skip
azure.add(
    "azure-subscriptions-off", "Not on", "Azure subscriptions that aren't on",
    "Nothing in them runs, and what's stored may be deleted.", but={"state": ["On", "Payment overdue"]},
    words="disabled deleted expired",
)  # fmt: skip

budgets = topic("azure-spending").family("Azure budgets", "What was planned, and spent.", "azure-overview", "budgets")
budgets.add(
    "azure-budgets", "All", "Every Azure budget", "A budget warns people. It never stops the spending.",
    words="limit alert cost forecast",
)  # fmt: skip
budgets.add(
    "azure-budgets-over", "Over", "Azure budgets already passed", "Find what changed, or agree a bigger budget.",
    only={"state": "Over"}, words="exceeded overspent",
)  # fmt: skip
budgets.add(
    "azure-budgets-heading-over", "Heading over", "Azure budgets on course to be passed",
    "There's still time to change something.", only={"state": "On course to go over"},
    words="forecast exceed overspend",
)  # fmt: skip
budgets.add(
    "azure-budgets-nearly", "Mostly spent", "Azure budgets at least 80% spent",
    "Fine at the end of a month, not at the start.",
    least={"used": "80%"}, sort="-used", words="nearly close limit",
)  # fmt: skip

savings = topic("azure-spending").family(
    "Ways to spend less on Azure", "Microsoft's own suggestions.", "azure-overview", "ways-to-spend-less"
)
savings.add(
    "azure-savings", "All", "Ways to spend less on Azure", "What each could save in a year.",
    words="advisor cost optimise recommendations",
)  # fmt: skip
savings.add(
    "azure-savings-stop", "Stop or shrink", "Azure things to stop or make smaller",
    "Nobody uses them, or they're bigger than they need to be.", only={"what-it-takes": "Stop or shrink it",
    "dismissed": "No"},
    words="unused idle right-size waste",
)  # fmt: skip
savings.add(
    "azure-savings-ahead", "Pay ahead", "Azure costs that drop if you pay ahead",
    "Cheaper by the month, in return for a promise of a year or more.",
    only={"what-it-takes": "Pay ahead", "dismissed": "No"}, words="reservation reserved instance savings plan",
)  # fmt: skip
savings.add(
    "azure-savings-dismissed", "Dismissed", "Azure savings somebody turned down", "Check the reason still holds.",
    only={"dismissed": "Yes"}, show=("dismissed",), words="ignored postponed rejected",
)  # fmt: skip
