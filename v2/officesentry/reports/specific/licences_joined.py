"""The licence and usage entries that put two or more kinds of data together: who has what in each department, what
that costs, who's covered, and what people do with what they're licensed for. Their rows are in ``licences_tables.py``
and ``usage_tables.py``, and the ones a detail report already answers are in ``licences.py``.
"""

from __future__ import annotations

from . import licences  # noqa: F401  (so its families come first in each topic)
from .categories import topic

# -- Who holds what --------------------------------------------------------------------------------

licensed = topic("holders").family(
    "Licensed people", "Everyone with a paid licence, and what goes with it.", "licensed-people", "licensed-people",
)  # fmt: skip
licensed.add(
    "licensed-people", "All", "Everyone with a paid licence", "Their main plan, and what they have beside it.",
    words="licenses users list assigned staff",
)  # fmt: skip
licensed.add(
    "licensed-people-several", "Two or more", "People with two or more paid licences", "Check each is still wanted.",
    least={"paid-licences": 2}, sort="-paid-licences", words="multiple licences several add-ons stacked",
)  # fmt: skip
licensed.add(
    "licensed-people-no-main", "No main plan", "People with a licence but no main plan",
    "Visio or Power BI on its own is fine. An add-on on its own may do nothing.", only={"main-plan": ""},
    words="add-on only orphan standalone base licence",
)  # fmt: skip
licensed.add(
    "licensed-admins", "Admins", "Admins with a paid licence",
    "An account used only for admin work rarely needs a mailbox or Office.", but={"admin-roles": ""},
    show=("admin-roles",), words="administrator privileged role separate admin account", also=("admins",),
)  # fmt: skip
licensed.add(
    "licensed-outsiders", "From outside", "People from outside with a paid licence",
    "Guests rarely need one of yours.", but={"type": "Member"}, show=("type",),
    words="guest external member contractor b2b",
)  # fmt: skip
licensed.add(
    "licensed-country-differs", "Country differs", "People whose licence country isn't their address",
    "Some services depend on the licence's country. Check it's right.", only={"countries": "Different"},
    show=("licence-country", "address-country"), words="usage location mismatch country region wrong",
    also=("given-out",),
)  # fmt: skip

split = topic("holders").family(
    "Licences by department and more", "How many of each licence each part of the business has.",
    "licences-by-group", "licences-by-department",
)  # fmt: skip
for _key, _by, _title, _about, _words in (
    ("department", "Department", "Licences by department", "To share the bill, or plan a change.", "team cost centre"),
    ("office", "Office", "Licences by office", "What each place has.", "site branch location building"),
    (
        "company",
        "Company",
        "Licences by company",
        "For clients with several companies in one tenant.",
        "subsidiary group",
    ),
    ("job-title", "Job title", "Licences by job title", "Who does the same job on a different plan.", "role position"),
    ("manager", "Manager", "Licences by manager", "What each manager's people have.", "team reports line manager"),
    ("country", "Country", "Licences by country", "Going by the country set on the licence.", "usage location region"),
):
    split.add(
        f"licences-by-{_key}", _by, _title, _about, only={"group-by": _by}, words=f"split breakdown {_words}",
    )  # fmt: skip
split.add(
    "licences-odd-one-out", "Odd ones out", "Licences only a few people with a job title have",
    "Four or more people do the job, and a quarter or fewer have this. Meant, or left over?",
    only={"group-by": "Job title"}, but={"name": "Not set"}, least={"licensed-people-there": 4}, most={"share": "25%"},
    words="inconsistent different standard licence same job",
)  # fmt: skip

boxes = topic("holders").family(
    "Shared mailboxes, rooms and equipment", "Which of them have a licence, and which need one.", "licensed-mailboxes",
    "shared-mailboxes-rooms-and-equipment", also=("shared-mailboxes",),
)  # fmt: skip
boxes.add(
    "shared-licence-not-needed", "Shared, not needed", "Shared mailboxes whose licence isn't needed",
    "Under 50 GB, with no archive or hold. Take the licence back.",
    only={"kind": "Shared", "needs-one": "No"}, but={"paid-licences": ""},
    words="free up licence saving waste", also=("waste",),
)  # fmt: skip
boxes.add(
    "shared-licence-missing", "Shared, none", "Shared mailboxes that need a licence and have none",
    "Over 50 GB, or with an archive or a hold.", only={"kind": "Shared", "needs-one": "Yes", "paid-licences": ""},
    words="unlicensed compliance 50 gb archive litigation hold",
)  # fmt: skip
boxes.add(
    "rooms-with-licence", "Rooms, equipment", "Rooms and equipment with a person's licence",
    "Booking a room or a van needs no licence.", only={"kind": ["Room", "Equipment"], "room-licence": "No"},
    but={"paid-licences": ""}, words="resource mailbox meeting room waste", also=("waste",),
)  # fmt: skip
boxes.add(
    "rooms-with-room-licence", "Teams Rooms", "Rooms with a Teams Rooms licence", "Each should have a device in it.",
    only={"room-licence": "Yes"}, words="mtr meeting room pro basic device",
)  # fmt: skip

# -- Changes ---------------------------------------------------------------------------------------

changed = topic("bought").family(
    "When the number changed", "Each time more or fewer licences were bought.", "licence-number-changes",
    "when-the-number-of-licences-changed",
)  # fmt: skip
changed.add(
    "licence-numbers", "All", "Every change in the number of licences", "Check them against your orders.",
    words="quantity seats purchased history increase decrease",
)  # fmt: skip
changed.add(
    "licence-numbers-up", "Bought more", "Times more licences were bought", "Did somebody ask for them?",
    least={"difference": 1}, words="increase added seats history",
)  # fmt: skip
changed.add(
    "licence-numbers-down", "Cut down", "Times the number of licences was cut", "Check nobody was left without one.",
    most={"difference": -1}, words="decrease reduced seats removed history",
)  # fmt: skip
changed.add(
    "licence-numbers-month", "Past 30 days", "Licence numbers changed in the last 30 days", "For this month's bill.",
    age={"seen": "lt30"}, words="recent quantity billing reconcile",
)  # fmt: skip

swaps = topic("holders").family(
    "People moved to another licence", "Lost one paid licence and got another.", "licence-swaps",
    "people-moved-to-another-licence",
)  # fmt: skip
swaps.add(
    "licence-swaps", "All", "People moved from one licence to another", "Who changed plan, and when.",
    words="upgrade downgrade changed plan swapped switched",
)  # fmt: skip
swaps.add(
    "licence-swaps-month", "Past 30 days", "People moved to another licence in the last 30 days",
    "Did each move keep what they needed?", age={"seen": "lt30"}, words="upgrade downgrade recent changed plan",
)  # fmt: skip

spare = topic("waste").family(
    "How long licences have been spare", "Since when, the fewest there have been, and how fast they go.",
    "spare-licences", "how-long-licences-have-been-spare", also=("bought",),
)  # fmt: skip
spare.add(
    "spare-since", "All", "How long licences have been spare", "And how fast they're given out.",
    words="unused idle surplus pace forecast",
)  # fmt: skip
spare.add(
    "spare-never-needed", "Never needed", "Licences nobody has needed for 90 days",
    "At least one was spare the whole time. Renew for fewer.", least={"fewest-spare": 1, "days-looked-at": 90},
    sort="-fewest-spare", words="overbought reduce renewal surplus saving",
)  # fmt: skip
spare.add(
    "spare-long", "Over 90 days", "Licences spare for over 90 days", "A starter's licence shouldn't wait this long.",
    age={"spare-since": "gt90"}, sort="spare-since", words="unused idle months old",
)  # fmt: skip
spare.add(
    "spare-running-out", "Running out", "Licences that will run out within 3 months",
    "At the pace they've been given out lately.", least={"spare": 1}, most={"months-left": 3}, sort="months-left",
    words="forecast run out buy more growth",
)  # fmt: skip

# -- What it costs ---------------------------------------------------------------------------------

person = topic("costs").family(
    "What each person costs", "Their licences, at your prices.", "people-costs", "what-each-person-costs",
)  # fmt: skip
person.add(
    "cost-people", "All", "What each person's licences cost", "At the prices you set.",
    words="per user price monthly spend",
)  # fmt: skip
person.add(
    "cost-admins", "Admins", "What admins' licences cost", "Could some of them do without?", but={"admin-roles": ""},
    show=("admin-roles",), words="administrator accounts price",
)  # fmt: skip
person.add(
    "cost-blocked", "Blocked", "What blocked accounts cost", "Paid for, and nobody can sign in.",
    only={"sign-in": "Blocked"}, least={"cost-month": 0.01}, words="leavers disabled wasted price", also=("waste",),
)  # fmt: skip
person.add(
    "cost-starters", "New", "What new accounts have added to the bill", "Created in the last 30 days.",
    age={"created": "lt30"}, show=("created",), words="starters joiners growth price",
)  # fmt: skip
person.add(
    "cost-extras", "Extras", "What people's extra licences cost", "Everything besides their main plan.",
    least={"beside-the-main-plan-month": 0.01}, show=("beside-the-main-plan-month",),
    sort="-beside-the-main-plan-month", words="add-ons visio project copilot price",
)  # fmt: skip
person.add(
    "cost-calling", "Calling", "What each person's phone licences cost", "Teams Phone and Calling Plans.",
    least={"calling-month": 0.01}, show=("calling-month",), sort="-calling-month",
    words="telephony pstn calling plan price", also=("phone-numbers",),
)  # fmt: skip
person.add(
    "cost-people-not-priced", "Not all priced", "People whose cost leaves something out",
    "One of their licences has no price yet.", but={"not-priced": ""}, show=("not-priced",),
    words="missing price incomplete total",
)  # fmt: skip

parts = topic("costs").family(
    "What each department costs", "Licences people have, at your prices.", "costs-by-group",
    "what-each-department-costs",
)  # fmt: skip
for _key, _by, _title, _about, _words in (
    ("department", "Department", "Licence cost by department", "For sharing the bill out.", "recharge cost centre"),
    ("office", "Office", "Licence cost by office", "What each place costs.", "site branch location"),
    (
        "company",
        "Company",
        "Licence cost by company",
        "For splitting one bill between companies.",
        "subsidiary recharge",
    ),
    ("job-title", "Job title", "Licence cost by job title", "What one more of each would add.", "role position hire"),
    ("manager", "Manager", "Licence cost by manager", "What each manager's people cost.", "team budget"),
    ("country", "Country", "Licence cost by country", "Going by the country set on the licence.", "region"),
):
    parts.add(
        f"cost-by-{_key}", _by, _title, _about, only={"group-by": _by}, sort="-cost-month",
        words=f"split spend price {_words}",
    )  # fmt: skip

priced = topic("costs").family(
    "Where each price comes from", "Yours, Microsoft's list price, or none.", "licence-price-sources",
    "where-each-price-comes-from",
)  # fmt: skip
priced.add(
    "price-sources", "All", "Where each licence price comes from", "And each one's share of the bill.",
    words="margin list price markup biggest cost",
)  # fmt: skip
priced.add(
    "price-sources-list", "List price", "Licences at Microsoft's list price", "Enter your own if you charge another.",
    only={"price-is-from": "List price"}, words="default rrp margin",
)  # fmt: skip
priced.add(
    "price-sources-yours", "Your price", "Licences at a price you entered", "Check they're up to date.",
    only={"price-is-from": "Your price"}, words="custom own price margin",
)  # fmt: skip

renewing = topic("costs").family(
    "What renews and what it costs", "Subscriptions still to renew, at your prices.", "renewal-costs",
    "what-renews-and-what-it-costs", also=("renewals",),
)  # fmt: skip
renewing.add(
    "renewal-costs", "All", "What each renewal will cost", "The soonest first.",
    words="budget forecast annual renewal price",
)  # fmt: skip
renewing.add(
    "renewal-costs-90", "Next 90 days", "What renewals in the next 90 days will cost", "Agree the numbers first.",
    only={"within": ["30 days", "60 days", "90 days"]}, words="budget upcoming quarter",
)  # fmt: skip
renewing.add(
    "renewals-fewer", "For fewer", "Renewals that could be for fewer licences", "Some are spare today.",
    only={"renew-for": "Fewer"}, sort="-spare", words="reduce quantity saving true down",
)  # fmt: skip
renewing.add(
    "renewals-more", "For more", "Renewals that need more licences", "More are given out than bought.",
    only={"renew-for": "More"}, words="increase quantity short true up",
)  # fmt: skip
renewing.add(
    "renewals-split", "Bought twice", "Licences split over several subscriptions",
    "Several dates to remember. Could they be one?", least={"subscriptions-of-it": 2}, show=("subscriptions-of-it",),
    words="duplicate subscription co-term merge same licence",
)  # fmt: skip

using = topic("costs").family(
    "What a licence costs for those who use it", "Main plans, shared between the people who used them.",
    "licence-cost-of-use", "what-each-licence-costs-for-the-people-who-use-it", also=("usage",),
)  # fmt: skip
using.add(
    "cost-of-use", "All", "What each plan costs for each person who uses it", "Unused licences push this up.",
    words="value for money per active user price",
)  # fmt: skip

wasted = topic("waste").family(
    "Waste month by month", "Spare licences and those on blocked accounts.", "waste-by-month",
    "licence-waste-month-by-month",
)  # fmt: skip
wasted.add(
    "waste-by-month", "All", "Licence waste month by month", "Is it going up or down?",
    words="history trend over time unused cost",
)  # fmt: skip
wasted.add(
    "waste-by-month-up", "Went up", "Months when licence waste went up", "What was left behind that month?",
    least={"from-the-month-before": 1}, words="increase history trend came back",
)  # fmt: skip
wasted.add(
    "waste-by-month-down", "Went down", "Months when licence waste went down", "What you've saved.",
    most={"from-the-month-before": -1}, words="decrease history trend savings cleared",
)  # fmt: skip

# -- What they cover -------------------------------------------------------------------------------

person_covered = topic("covers").family(
    "What each person is covered for", "The features their licences bring.", "people-features",
    "what-each-person-s-licences-cover",
)  # fmt: skip
person_covered.add(
    "covered-people", "All", "What each person's licences cover", "One line for everyone who can sign in.",
    words="entitlement features per user matrix",
)  # fmt: skip
person_covered.add(
    "covered-no-p1", "No Entra ID P1", "People without Entra ID P1",
    "Conditional Access needs it for everyone it applies to.",
    only={"entra-id-p1": "No"}, words="conditional access licence compliance azure ad premium",
    also=("conditional-access",),
)  # fmt: skip
person_covered.add(
    "covered-admins-no-p2", "Admins, no P2", "Admins without Entra ID P2",
    "They need it if you use PIM or risk policies.",
    only={"entra-id-p2": "No"}, but={"admin-roles": ""}, show=("admin-roles",),
    words="pim identity protection licence administrator", also=("admins",),
)  # fmt: skip
person_covered.add(
    "covered-no-intune", "No Intune", "People without Intune", "Their computers and phones can't be managed.",
    only={"intune": "No"}, words="mdm device management licence missing",
)  # fmt: skip
person_covered.add(
    "covered-no-defender", "No email protection", "People with a mailbox and no Defender for Office 365",
    "No Safe Links or Safe Attachments licence.",
    only={"mailbox": "Yes", "defender-for-office-365": "No"}, words="safe links safe attachments atp phishing",
    also=("mail-protection",),
)  # fmt: skip
person_covered.add(
    "covered-no-mailbox", "No mailbox", "People whose licences don't include a mailbox", "Fine for some, not for most.",
    only={"mailbox": "No"}, words="exchange online email missing",
)  # fmt: skip

team_covered = topic("covers").family(
    "What each department is covered for", "Who has each feature in every department.", "department-features",
    "what-each-department-s-licences-cover",
)  # fmt: skip
team_covered.add(
    "covered-departments", "All", "What each department's licences cover", "Everyone, some or nobody.",
    words="features by team entitlement",
)  # fmt: skip
team_covered.add(
    "covered-departments-mixed", "Only some", "Departments where only some people are covered",
    "One person without it can be the way in.", only={"who-has-it": "Some"}, sort="-without-it",
    words="mixed licences inconsistent security gap",
)  # fmt: skip
team_covered.add(
    "covered-departments-nobody", "Nobody", "Departments with a feature nobody has", "Meant, or missed?",
    only={"who-has-it": "Nobody"}, words="none missing security gap",
)  # fmt: skip

owned = topic("covers").family(
    "Licences and managed devices", "Intune and Windows licences next to people's devices.", "licensed-devices",
    "licences-and-managed-devices", also=("device-people",),
)  # fmt: skip
owned.add(
    "intune-no-device", "Intune, no device", "People with Intune and no managed device",
    "Paid for, with nothing enrolled.",
    only={"intune-licence": "Yes"}, most={"managed-devices": 0}, words="unused mdm enrolment not enrolled",
)  # fmt: skip
owned.add(
    "device-no-intune", "Device, no Intune", "People with a managed device and no Intune licence",
    "Most people need one for their device to be managed.", only={"intune-licence": "No"}, least={"managed-devices": 1},
    words="unlicensed mdm compliance",
)  # fmt: skip
owned.add(
    "windows-licence-no-pc", "Windows, no PC", "People with Windows Enterprise and no managed PC",
    "Is their PC missing from Intune?", only={"windows-enterprise": "Yes"}, most={"windows-pcs": 0},
    show=("windows-enterprise", "windows-pcs"), words="e3 e5 upgrade windows licence unused",
)  # fmt: skip

# -- Other apps bought -----------------------------------------------------------------------------

extras = topic("other-software").family(
    "Licences beside the main plan", "Everything people have on top of it.", "extra-licences",
    "licences-beside-the-main-plan",
)  # fmt: skip
extras.add(
    "extras", "All", "Every licence besides a main plan", "Who has it, and what it's for.",
    words="add-ons apps bought standalone",
)  # fmt: skip
for _key, _kind, _title, _about, _words in (
    ("visio", "Visio", "People with a Visio licence", "Does each of them still draw diagrams?", "diagram"),
    ("project", "Project", "People with a Project licence", "Does each of them still plan projects?", "planner gantt"),
    ("power-bi", "Power BI", "People with a Power BI licence", "Pro is only for sharing reports.", "dashboards"),
    (
        "power-platform", "Power Platform", "People with Power Apps or Power Automate", "Paid and free ones.",
        "flow dataverse power pages",
    ),
    ("dynamics", "Dynamics 365", "People with a Dynamics 365 licence", "Often the dearest of all.", "crm erp business"),
    ("calling", "Phone and calling", "People with a phone licence", "Teams Phone and Calling Plans.", "pstn voip"),
    ("security", "Security", "People with a separate security licence", "Check their main plan hasn't got it already.",
     "entra defender intune ems p1 p2"),
):  # fmt: skip
    extras.add(
        f"extras-{_key}", _kind, _title, _about, only={"what-it-s-for": _kind}, words=f"who has {_words}",
    )  # fmt: skip
extras.add(
    "extras-free", "Free", "People with a free licence", "They usually signed up for it themselves.",
    only={"paid-or-free": "Free"}, words="self service sign-up viral trial",
)  # fmt: skip
extras.add(
    "extras-blocked", "Blocked", "Extra licences on blocked accounts", "Take them back.",
    only={"sign-in": "Blocked", "paid-or-free": "Paid"}, words="leavers disabled add-ons waste", also=("waste",),
)  # fmt: skip

# -- How much it's used ----------------------------------------------------------------------------

places = topic("usage").family(
    "Use by department and more", "How many people in each part of the business use what they have.",
    "use-by-department", "use-by-department",
)  # fmt: skip
for _key, _by, _title, _about, _words in (
    ("department", "Department", "Use of each service by department", "Where training would help.", "team"),
    ("office", "Office", "Use of each service by office", "Which places are behind.", "site branch location"),
    ("company", "Company", "Use of each service by company", "For several companies in one tenant.", "subsidiary"),
    ("country", "Country", "Use of each service by country", "Going by the licence's country.", "region"),
):
    places.add(
        f"use-by-{_key}", _by, _title, _about, only={"group-by": _by, "kind": "Service"},
        words=f"adoption active split {_words}",
    )  # fmt: skip
places.add(
    "use-by-department-none", "Not used at all", "Services a department doesn't use at all",
    "Two or more people have it, and nobody used it.",
    only={"group-by": "Department", "kind": "Service"}, least={"licensed": 2}, most={"used-it": 0},
    words="no adoption unused zero",
)  # fmt: skip
places.add(
    "apps-by-department", "Office apps", "Office apps each department uses", "Word, Excel, Outlook and the rest.",
    only={"group-by": "Department", "kind": "App"}, words="word excel powerpoint adoption team training",
    also=("office-apps",),
)  # fmt: skip
places.add(
    "where-by-department", "Where they work", "Where each department uses Office", "Windows, Mac, phone or web.",
    only={"group-by": "Department", "kind": "Where"}, words="platform mobile browser desktop team",
    also=("office-apps",),
)  # fmt: skip
places.add(
    "copilot-by-department", "Copilot", "Use of Copilot by department", "Where it's earning its money.",
    only={"group-by": "Department", "what": "Copilot"}, words="ai adoption team",
    also=("copilot",),
)  # fmt: skip

quiet = topic("usage").family(
    "When people last used anything", "Across email, Teams, files and the Office apps.", "people-use",
    "when-people-last-used-microsoft-365",
)  # fmt: skip
quiet.add(
    "use-last", "All", "When each person last used Microsoft 365", "The latest of every service.",
    words="last activity date inactive active",
)  # fmt: skip
quiet.add(
    "use-quiet-30", "30 to 90 days", "People who last used it 30 to 90 days ago", "Away, or gone quiet?",
    only={"quiet-for": "30 to 90 days"}, words="inactive lately month",
)  # fmt: skip
quiet.add(
    "use-quiet-90", "90 to 180 days", "People who last used it 90 to 180 days ago", "Ask before the next renewal.",
    only={"quiet-for": "90 to 180 days"}, words="inactive quarter",
)  # fmt: skip
quiet.add(
    "use-quiet-180", "Over 180 days", "People who last used it over 180 days ago", "Their licence is probably spare.",
    only={"quiet-for": "Over 180 days"}, words="inactive six months half year",
)  # fmt: skip
quiet.add(
    "use-never", "Never", "Licensed people who have never used anything", "Did they ever start?",
    only={"quiet-for": "Never used"}, but={"paid-licences": ""}, words="no activity unused zero",
)  # fmt: skip
quiet.add(
    "use-starters", "Starters", "New starters who haven't used everything yet",
    "Created in the last 30 days, with something still unopened.", age={"created": "lt30"}, but={"not-used-yet": ""},
    show=("not-used-yet", "created"), words="joiners onboarding setup first use", also=("starters",),
)  # fmt: skip
quiet.add(
    "use-blocked", "Blocked, still used", "Blocked accounts used in the last 30 days",
    "Often a shared mailbox. If not, find out who.", only={"sign-in": "Blocked"}, age={"last-used": "lt30"},
    words="disabled leaver activity suspicious", also=("leavers",),
)  # fmt: skip
quiet.add(
    "use-no-licence", "No licence", "People using Microsoft 365 with no paid licence",
    "A licence taken away lately, or a free one.", only={"paid-licences": ""}, age={"last-used": "lt30"},
    words="unlicensed activity",
)  # fmt: skip
quiet.add(
    "use-missing", "Not reported", "Licensed people missing from Microsoft's usage figures",
    "New accounts, and ones Microsoft leaves out. They aren't in any total.",
    only={"quiet-for": "Not in Microsoft's report"}, words="missing incomplete data gap",
)  # fmt: skip

desktop = topic("office-apps").family(
    "Desktop apps bought and installed", "Who installed what they're licensed for.", "desktop-installs",
    "desktop-apps-bought-and-installed", also=("waste",),
)  # fmt: skip
for _key, _app, _title, _about in (
    ("office", "Office", "People with desktop Office who never installed it", "A plan without it costs less."),
    ("visio", "Visio", "People with Visio who never installed it", "The web version comes with most plans."),
    ("project", "Project", "People with Project who never installed it", "Ask whether they still need it."),
):
    desktop.add(
        f"never-installed-{_key}", _app, _title, _about, only={"app": _app, "installed": "No"},
        words="unused not activated licence saving",
    )  # fmt: skip
desktop.add(
    "installed-no-licence", "No licence", "Desktop apps installed without a licence",
    "They stop working soon after a licence is taken away.", only={"installed": "Yes", "licence": ""},
    words="unlicensed activation compliance",
)  # fmt: skip

# -- Copilot ---------------------------------------------------------------------------------------

around = topic("copilot").family(
    "What's around each Copilot licence", "The plan under it, their Outlook and when they got it.", "copilot-holders",
    "people-with-copilot-and-what-s-around-it",
)  # fmt: skip
around.add(
    "copilot-around", "All", "People with Copilot, their department and plan", "How much each one uses it for.",
    words="ai licence holders team",
)  # fmt: skip
around.add(
    "copilot-one-app", "One app only", "People who use Copilot in only one app", "Show them where else it helps.",
    least={"how-many-apps": 1}, most={"how-many-apps": 1}, words="adoption training single",
)  # fmt: skip
around.add(
    "copilot-no-main-plan", "No main plan", "Copilot licences with no main plan under them",
    "It doesn't work without one.", only={"main-plan": ""}, words="prerequisite base licence missing",
)  # fmt: skip
around.add(
    "copilot-old-outlook", "Old Outlook", "People with Copilot on an Outlook out of support",
    "Copilot isn't in it. Move them to the current one.", but={"outlook-out-of-support": ""},
    show=("outlook-out-of-support",), words="version 2016 2019 unsupported",
)  # fmt: skip
around.add(
    "copilot-90-never", "90 days, never used", "Copilot given over 90 days ago and never used",
    "Long enough. Give it to somebody else.", only={"copilot": "Never used"}, age={"given": "gt90"}, show=("given",),
    words="unused waste reassign ai", also=("waste",),
)  # fmt: skip
