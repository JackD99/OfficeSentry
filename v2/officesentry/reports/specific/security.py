"""Security and the tenant itself: Secure Score, Defender's alerts, data protection, domain names, service health,
Microsoft's changes, settings, other organisations and Azure."""

from __future__ import annotations

from ... import alert_items
from . import security_tables  # noqa: F401  (the rows of the families at the end)
from .categories import topic

# -- Secure Score --------------------------------------------------------------------------------

points = topic("secure-score").family(
    "Points still to win", "What Microsoft scores that isn't fully in place.", "secure-score", "where-the-points-are"
)
points.add(
    "score-points",
    "All",
    "Secure Score points still to win",
    "Every control that isn't fully in place, biggest gain first.",
    words="improve recommendations controls microsoft",
)
points.add(
    "score-quick-wins",
    "Quick wins",
    "Secure Score quick wins",
    "Little work and little disruption, by Microsoft's own rating.",
    only={"user-impact": "Low", "effort": "Low"},
    words="easy improve low effort recommendations",
)
points.add(
    "score-people-notice",
    "People will notice",
    "Secure Score changes people will notice",
    "Tell people first, and pick a good day.",
    but={"user-impact": ["Low", ""]},
    words="user impact plan recommendations",
)
points.add(
    "score-half-done",
    "Half done",
    "Secure Score controls only partly in place",
    "Somebody started these. Finish them for the rest of the points.",
    least={"points-now": 0.01},
    words="partial incomplete recommendations",
)
moved = topic("secure-score").family(
    "What moved the score", "Controls whose points changed lately.", "secure-score", "changes-in-the-last-30-days"
)
moved.add(
    "score-changes",
    "All",
    "What moved the Secure Score",
    "Every control whose points changed in the last 30 days.",
    words="history trend difference",
)
moved.add(
    "score-lost",
    "Lost points",
    "Secure Score controls that lost points",
    "Something was switched off, or new computers aren't set up yet.",
    only={"what-happened": ["Lost points", "More computers counted"]},
    words="dropped fell worse regression",
)
moved.add(
    "score-gained",
    "Gained points",
    "Secure Score controls that gained points",
    "What the work of the last month earned.",
    only={"what-happened": "Gained points"},
    words="improved better progress",
)
moved.add(
    "score-microsoft-changed",
    "Microsoft's doing",
    "Secure Score controls Microsoft added or removed",
    "The score moved because the list did, not the client.",
    only={"what-happened": ["Microsoft started counting it", "Microsoft stopped counting it"]},
    words="new retired deprecated list",
)
months = topic("secure-score").family(
    "Secure Score by month", "Where the score stood at each month's end.", "secure-score", "month-by-month"
)
months.add(
    "score-months", "All", "Secure Score by month", "The last score of each month.", words="history trend over time secure score graph"
)

# -- Alerts and incidents ------------------------------------------------------------------------

flagged = topic("alerts").family(
    "Open security alerts", "What Microsoft Defender flagged and nobody has closed.", "security-alerts", "open-alerts"
)
flagged.add(
    "alerts-open",
    "All",
    "Open security alerts",
    "Everything not resolved in Defender yet.",
    words="defender threats suspicious soc",
)
flagged.add(
    "alerts-high",
    "High severity",
    "High severity alerts still open",
    "Start with these.",
    only={"severity": "High"},
    words="defender critical serious urgent",
)
flagged.add(
    "alerts-not-picked-up",
    "Not picked up",
    "Alerts nobody has picked up",
    "Still new, and assigned to nobody.",
    only={"picked-up": "No"},
    words="defender unassigned untouched new triage",
)
flagged.add(
    "alerts-old",
    "Over 30 days",
    "Alerts open for more than 30 days",
    "Deal with each one or close it, so new ones stand out.",
    age={"created-utc": "gt30"},
    sort="created-utc",
    words="defender stale old forgotten backlog",
)
flagged.add(
    "alerts-naming-people",
    "Name a person",
    "Open alerts that name a person",
    "Check their sign-ins, inbox rules and MFA methods.",
    but={"accounts": ""},
    words="defender user account compromised",
)
flagged.add(
    "alerts-naming-devices",
    "Name a device",
    "Open alerts that name a device",
    "Check what Defender found on each one.",
    but={"devices": ""},
    words="defender computer laptop endpoint malware",
    also=("protection",),
)
closed = topic("past-alerts").family(
    "Alerts resolved lately", "Closed in the last 30 days, and how each ended.", "security-alerts", "recently-resolved"
)
closed.add(
    "alerts-resolved",
    "All",
    "Alerts resolved in the last 30 days",
    "What was dealt with, and what it turned out to be.",
    words="defender closed history",
)
closed.add(
    "alerts-real",
    "Real threats",
    "Alerts that turned out to be real threats",
    "Check everything each one touched was put right.",
    has={"outcome": "Real threat"},
    words="defender true positive attack breach",
)
closed.add(
    "alerts-false",
    "False alarms",
    "Alerts that turned out to be false alarms",
    "If the same one keeps coming, tune it in Defender.",
    has={"outcome": "False alarm"},
    words="defender false positive noise",
)
closed.add(
    "alerts-no-outcome",
    "Nobody said",
    "Alerts closed without saying what they were",
    "Nobody can tell later whether it was an attack.",
    only={"outcome": ""},
    words="defender classification missing verdict",
)
grouped = topic("incidents").family(
    "Open incidents", "Related alerts, grouped so one attack shows once.", "security-alerts", "open-incidents"
)
grouped.add(
    "incidents-open",
    "All",
    "Open security incidents",
    "Every attack Defender is tracking now.",
    words="defender xdr soc",
)
grouped.add(
    "incidents-unassigned",
    "Nobody assigned",
    "Incidents assigned to nobody",
    "Give each one to somebody.",
    only={"assigned-to": ""},
    words="defender unowned triage",
)
grouped.add(
    "incidents-old",
    "Over 30 days",
    "Incidents open for more than 30 days",
    "Finished but never closed, or never started?",
    age={"created-utc": "gt30"},
    sort="created-utc",
    words="defender stale old backlog",
)

# -- Data loss rules -----------------------------------------------------------------------------

guarded = topic("data-loss").family(
    "Protection in each place",
    "Email, files, Teams, computers and Copilot, one line each.",
    "data-protection",
    "what-s-protected-where",
)
guarded.add(
    "protection-by-place",
    "All",
    "How data is protected in each place",
    "Data loss rules, automatic labels and retention, side by side.",
    words="dlp purview coverage",
    also=("labels", "retention"),
)
guarded.add(
    "dlp-places-open",
    "Nothing stops it",
    "Places where nothing stops data leaving",
    "No rule there, or only ones that watch.",
    only={"data-loss-rules": ["Nothing", "Testing only", "Warns or reports only"]},
    words="dlp purview gaps unprotected",
)
guarded.add(
    "retention-places-none",
    "No retention",
    "Places with no retention at all",
    "Once something there is deleted for good, it's gone.",
    only={"how-long-it-s-kept": "Nothing"},
    words="retention purview gaps",
    also=("retention",),
)
loss = topic("data-loss").family(
    "Data loss policies", "What stops sensitive data from leaving.", "data-protection", "data-loss-policies"
)
loss.add(
    "dlp-policies", "All", "All data loss policies", "What each covers, and the most it does.", words="dlp purview"
)
loss.add(
    "dlp-policies-not-on",
    "Off or testing",
    "Data loss policies that aren't switched on",
    "They stop nothing. Switch them on, or remove them.",
    only={"state": ["Testing only", "Off"]},
    words="dlp purview disabled simulation audit",
)
loss.add(
    "dlp-policies-block-nothing",
    "Block nothing",
    "Data loss policies that block nothing",
    "They warn or keep a record, and the data still goes.",
    only={"strongest-action": ["Warns or reports only", "No rule is on"]},
    words="dlp purview audit only",
)
loss.add(
    "dlp-policies-some-left-out",
    "Some left out",
    "Data loss policies that leave somebody out",
    "Check each exception is still needed.",
    has={"covers": "all but"},
    words="dlp purview excluded exceptions",
)
loss.add(
    "dlp-policies-only-chosen",
    "Only some covered",
    "Data loss policies that cover only chosen people or sites",
    "Anybody new isn't covered until they're added.",
    has={"covers": "chosen"},
    words="dlp purview scoped pilot",
)
acts = topic("data-loss").family(
    "Data loss rules",
    "What each rule looks for, and what it does.",
    "data-protection",
    "what-each-data-loss-rule-does",
)
acts.add(
    "dlp-rules",
    "All",
    "All data loss rules",
    "Card numbers, passports and the rest, rule by rule.",
    words="dlp purview sensitive information types",
)
acts.add(
    "dlp-rules-only-watch",
    "Only watch",
    "Data loss rules that stop nothing",
    "They notice, and the data still goes.",
    but={
        "what-it-does": [
            "Blocks everyone but the owner",
            "Blocks people outside",
            "Blocks anyone links",
            "Encrypts it",
            "Holds the email",
            "Blocks copying or printing",
            "Keeps it from Copilot",
        ]
    },
    words="dlp purview audit notify",
)
acts.add(
    "dlp-rules-override",
    "Can be overridden",
    "Data loss rules people can override",
    "One click, and it goes. Fine for low risk data only.",
    only={"what-it-does": "People can override"},
    words="dlp purview bypass exception",
)
acts.add(
    "dlp-rules-tell-nobody",
    "Tell nobody",
    "Data loss rules that tell nobody",
    "Neither the person nor an admin hears about it.",
    but={"what-it-does": ["Tells the person", "Alerts an admin"]},
    words="dlp purview silent alert notify",
)
acts.add(
    "dlp-rules-off",
    "Switched off",
    "Data loss rules that are switched off",
    "Their policy may be on, but these do nothing.",
    only={"on": "No"},
    words="dlp purview disabled",
)
acts.add(
    "dlp-rules-copilot",
    "Copilot",
    "Data loss rules that keep things from Copilot",
    "What Copilot isn't allowed to use in an answer.",
    only={"what-it-does": "Keeps it from Copilot"},
    words="dlp purview ai",
    also=("copilot",),
)

# -- Sensitivity labels --------------------------------------------------------------------------

labels = topic("labels").family(
    "Sensitivity labels",
    "The labels there are, and who is offered each.",
    "data-protection",
    "sensitivity-labels",
)
labels.add(
    "labels",
    "All",
    "All sensitivity labels",
    "What each is for, and whether it encrypts.",
    words="purview mip aip classification confidential",
)
labels.add(
    "labels-nobody-has",
    "Nobody has it",
    "Sensitivity labels nobody can use",
    "No policy gives them to anyone.",
    only={"who-can-use-it": "Nobody"},
    words="purview unpublished unused",
)
labels.add(
    "labels-off",
    "Switched off",
    "Sensitivity labels that are switched off",
    "Still there, but nobody can choose them.",
    only={"who-can-use-it": "Switched off"},
    words="purview disabled",
)
labels.add(
    "labels-encrypt",
    "Encrypt",
    "Sensitivity labels that encrypt",
    "Test that the right people outside can still open them.",
    only={"encrypts": "Yes"},
    words="purview encryption rights protection",
)
offered = topic("labels").family(
    "Who is given labels", "Label policies: who gets what, and the rules.", "data-protection", "who-is-given-labels"
)
offered.add(
    "label-policies",
    "All",
    "Who is given which labels",
    "Each label policy, its people and its labels.",
    words="purview published policy",
)
offered.add(
    "label-policies-optional",
    "Don't have to",
    "Label policies where nobody has to choose",
    "Files and emails can go without a label.",
    only={"must-choose-one": "No"},
    words="purview mandatory optional required",
)
offered.add(
    "label-policies-no-reason",
    "No reason asked",
    "Label policies that let people lower a label without a reason",
    "Nobody can tell later why it was changed.",
    only={"must-say-why-to-lower-it": "No"},
    words="purview downgrade justification",
)
offered.add(
    "labels-automatic",
    "Automatic",
    "Labels put on automatically",
    "What's labelled without anybody having to remember.",
    table="labels-put-on-automatically",
    words="purview auto-labelling auto labeling",
)

# -- Retention and compliance alerts -------------------------------------------------------------

kept = topic("retention").family(
    "Retention policies", "How long things are kept, and what happens then.", "data-protection", "retention-policies"
)
kept.add(
    "retention-policies",
    "All",
    "All retention policies",
    "What each covers, and for how long.",
    words="purview keep hold records archive",
)
kept.add(
    "retention-that-deletes",
    "Delete things",
    "Retention policies that delete things",
    "Make sure the client knows what goes, and when.",
    has={"what-happens": "deleted"},
    words="purview disposal removed automatically",
)
kept.add(
    "retention-off",
    "Switched off",
    "Retention policies that are switched off",
    "They keep nothing and delete nothing.",
    only={"state": "Off"},
    words="purview disabled",
)
kept.add(
    "retention-only-chosen",
    "Only some covered",
    "Retention policies for only chosen people or sites",
    "Anybody new isn't covered until they're added.",
    has={"covers": "chosen"},
    words="purview scoped",
)
kept.add(
    "retention-some-left-out",
    "Some left out",
    "Retention policies that leave somebody out",
    "What they delete isn't kept.",
    has={"covers": "all but"},
    words="purview excluded exceptions",
)
kept.add(
    "retention-locked",
    "Locked",
    "Locked retention policies",
    "Nobody can shorten these or switch them off again.",
    only={"locked": "Yes"},
    words="purview preservation lock regulatory",
)
stamps = topic("retention").family(
    "Retention labels", "Labels that keep one item for its own time.", "data-protection", "retention-labels"
)
stamps.add(
    "retention-labels", "All", "All retention labels", "What each keeps, and for how long.", words="purview records"
)
stamps.add(
    "retention-records",
    "Records",
    "Retention labels that make a record",
    "Once it's on, the item can't be changed or deleted.",
    only={"makes-it-a-record": "Yes"},
    words="purview regulatory immutable",
)
warns = topic("compliance-alerts").family(
    "Alert rules", "What Microsoft 365 warns about, and who it emails.", "data-protection", "alert-rules"
)
warns.add(
    "alert-rules",
    "All",
    "All Microsoft 365 alert rules",
    "What sets each one off, and who hears.",
    words="purview alert policies notifications",
)
warns.add(
    "alert-rules-off",
    "Switched off",
    "Alert rules that are switched off",
    "Nobody is told when these happen.",
    only={"on": "No"},
    words="purview alert policies disabled",
)
warns.add(
    "alert-rules-email-nobody",
    "Email nobody",
    "Alert rules that email nobody",
    "The alert is raised, and nobody is told.",
    only={"emails": "Nobody"},
    words="purview alert policies notification recipients",
)
warns.add(
    "alert-rules-own",
    "Made here",
    "Alert rules an admin made",
    "Not Microsoft's own. Is each still wanted?",
    only={"set-up-by": "An admin"},
    words="purview alert policies custom",
)

# -- Domain names --------------------------------------------------------------------------------

names = topic("domains").family(
    "Domain renewals", "When each name runs out, and who it's registered with.", "domain-names", "every-domain-name"
)
names.add(
    "domain-names",
    "All",
    "All domain names and when they run out",
    "What needs somebody first, then the soonest to run out.",
    words="registrar renewal expiry expires whois",
)
names.add(
    "domain-names-ending",
    "Run out soon",
    "Domain names that run out within 90 days",
    "Check who pays for each, and that it will renew.",
    only={"renewal": "Runs out soon"},
    sort="days-left",
    words="registrar renewal expiring expiry domains about to expire renew",
    also=("renewals",),
)
names.add(
    "domain-names-stopped",
    "Ran out or on hold",
    "Domain names that ran out or are on hold",
    "Email and websites on them may have stopped.",
    only={"renewal": ["Ran out", "On hold", "No record of it"]},
    words="expired lapsed suspended redemption",
)
names.add(
    "domain-names-check-paid",
    "Check it's paid",
    "Domain names to check are paid for",
    "The registry extended them, but that can be undone.",
    only={"renewal": "Check it's paid for"},
    words="auto renew grace period invoice",
)
names.add(
    "domain-names-no-date",
    "No date",
    "Domain names with no end date to go by",
    "Look these up at the registrar yourself.",
    only={"renewal": ["No date published", "No public lookup", "Couldn't check", "Not checked yet"]},
    words="unknown whois unchecked",
)
names.add(
    "domain-names-moved",
    "Name servers changed",
    "Domain names whose name servers changed",
    "They decide where mail goes, so check it was meant.",
    but={"name-servers-changed": ""},
    show=("name-servers-before",),
    sort="-name-servers-changed",
    words="nameserver dns moved hijack",
)
added = topic("domains").family(
    "Domains in Microsoft 365", "Every domain added here, and what it's used for.", "hybrid", "domains"
)
added.add(
    "m365-domains",
    "All",
    "All domains in Microsoft 365",
    "How people on each one sign in, and what it's for.",
    words="accepted verified default onmicrosoft",
)
added.add(
    "m365-domains-unverified",
    "Not verified",
    "Domains nobody finished adding",
    "Prove they're the client's, or remove them.",
    only={"verified": "No"},
    words="unverified pending",
)
added.add(
    "m365-domains-federated",
    "Sign in elsewhere",
    "Domains whose sign-in happens somewhere else",
    "If that system is down, or taken over, so is Microsoft 365.",
    only={"sign-in": "Federated"},
    words="federated adfs okta identity provider",
    also=("directory-sync",),
)
added.add(
    "m365-domains-unused",
    "Used for nothing",
    "Domains no Microsoft 365 service uses",
    "Added once. Is it still needed?",
    only={"used-for": ""},
    words="unused spare parked",
)

# -- Service health ------------------------------------------------------------------------------

outages = topic("service-health").family(
    "Problems at Microsoft now", "What Microsoft is fixing at the moment.", "service-health", "open-issues"
)
outages.add(
    "health-open",
    "All",
    "Problems Microsoft is working on",
    "Look here before you troubleshoot.",
    words="outage down incident advisory status is microsoft problem not working today service",
)
outages.add(
    "health-incidents",
    "Outages",
    "Microsoft outages open now",
    "The serious ones. Tell people before they ring you.",
    only={"kind": "Incident"},
    words="down incident status is microsoft outage problem not working today service",
)
outages.add(
    "health-long",
    "Over 30 days",
    "Microsoft problems open for more than 30 days",
    "Not going away soon. Agree another way of working.",
    age={"started-utc": "gt30"},
    sort="started-utc",
    words="long running outage advisory",
)
outages.add(
    "health-services",
    "Every service",
    "Status of every Microsoft service",
    "Anything with a problem comes first.",
    table="status-now",
    words="up down operational",
)
outages.add(
    "health-services-trouble",
    "Services in trouble",
    "Microsoft services with a problem now",
    "Not fully working at the moment.",
    table="status-now",
    only={"flag": "medium"},
    words="down degraded",
)
over = topic("service-health").family(
    "Problems that are over", "What Microsoft fixed in the last 30 days.", "service-health", "recently-resolved"
)
over.add(
    "health-resolved",
    "All",
    "Microsoft problems fixed lately",
    "For explaining what somebody saw last week.",
    words="outage incident serious history past resolved",
)

# -- Microsoft's deadlines and changes -----------------------------------------------------------

ending = topic("deadlines").family(
    "What Microsoft is ending",
    "Each change with a date, and how much here depends on it.",
    "microsoft-deadlines",
    "changes-that-affect-this-client",
)
ending.add(
    "deadlines",
    "All",
    "Microsoft deadlines that affect this client",
    "What stops, when, and what to do first.",
    words="retirement end of support deprecated",
)
ending.add(
    "deadlines-90",
    "Within 90 days",
    "Microsoft deadlines within 90 days",
    "Start these now. Dates already past have their own button.",
    most={"days-left": 90},
    sort="days-left",
    words="retirement soon urgent",
)
ending.add(
    "deadlines-passed",
    "Date has passed",
    "Microsoft deadlines that have passed",
    "Something here still depends on what ended.",
    only={"days-left": "Passed"},
    words="retired overdue late",
)
ending.add(
    "deadlines-to-check",
    "Check by hand",
    "Microsoft deadlines somebody has to check",
    "They apply here, but the last step can't be seen from outside.",
    only={"here": "Check it"},
    words="retirement manual",
)
ending.add(
    "deadlines-unknown",
    "Couldn't check",
    "Microsoft deadlines that couldn't be checked",
    "They may still affect this client. This says why.",
    table="couldn-t-be-checked",
    words="retirement unknown",
)
ending.add(
    "deadlines-clear",
    "Nothing to do",
    "Microsoft deadlines that don't affect this client",
    "Checked, and nothing here depends on them.",
    table="nothing-to-do",
    words="retirement clear unaffected",
)
behind = topic("deadlines").family(
    "Who and what is affected",
    "Everybody and everything behind those dates.",
    "microsoft-deadlines",
    "who-and-what-is-affected",
)
behind.add(
    "deadlines-everything",
    "All",
    "Everything a Microsoft deadline affects",
    "One line each. OneDrives that are too full are only in the full report.",
    words="retirement impact list",
)
behind.add(
    "deadlines-computers",
    "Computers",
    "Computers a Microsoft deadline affects",
    "Their version of Windows stops getting updates.",
    only={"kind": "Computer"},
    words="windows end of support retirement",
    also=("updates",),
)
behind.add(
    "deadlines-other",
    "Everything else",
    "Apps, groups and policies a Microsoft deadline affects",
    "What has to be changed rather than explained.",
    but={"kind": ["Person", "Account", "Computer"]},
    words="retirement impact",
)

coming = topic("microsoft-changes").family(
    "Posts to act on", "Message centre posts with a date to act by.", "service-health", "changes-needing-action"
)
coming.add(
    "posts-to-act-on",
    "All",
    "Microsoft posts with a date to act by",
    "The soonest first.",
    sort="act-by",
    words="message center centre deadline announcement upcoming microsoft changes coming up roadmap",
)
coming.add(
    "posts-due-month",
    "Within 30 days",
    "Microsoft posts to act on within 30 days",
    "Do these, or decide they don't matter here.",
    only={"flag": "medium"},
    sort="act-by",
    words="message center centre deadline soon",
)
coming.add(
    "posts-major",
    "Major, no date",
    "Major Microsoft changes with no date to act by",
    "People will notice these, so tell the helpdesk.",
    table="major-changes",
    words="message center centre announcement",
)
coming.add(
    "posts-other",
    "Other posts",
    "Other Microsoft posts from the last 30 days",
    "Worth a skim once a month.",
    table="other-recent-posts",
    words="message center centre news announcement",
)
edited = topic("microsoft-changes").family(
    "Posts that changed", "What Microsoft altered after it was posted.", "message-revisions", "revisions"
)
edited.add(
    "posts-changed",
    "All",
    "Microsoft posts that changed",
    "What each said before, and what it says now.",
    words="message center centre revised updated",
)
edited.add(
    "posts-date-moved",
    "Date moved",
    "Microsoft posts whose act-by date moved",
    "Change your own plan to match.",
    has={"before": "Action due"},
    words="message center centre postponed delayed deadline",
)
edited.add(
    "posts-removed",
    "No longer listed",
    "Microsoft posts that are no longer listed",
    "Expired or taken down. The work may still need doing.",
    table="listing-changes",
    only={"change": "No longer listed"},
    words="message center centre withdrawn expired",
)

# -- Settings ------------------------------------------------------------------------------------

chosen = topic("tenant-settings").family(
    "Tenant settings", "What people can do without an admin.", "tenant-settings", "settings"
)
chosen.add(
    "tenant-settings",
    "All",
    "Tenant settings and what's recommended",
    "How it is now, beside how it should be.",
    words="entra defaults configuration",
)
chosen.add(
    "tenant-settings-to-change",
    "Not as recommended",
    "Tenant settings that aren't as recommended",
    "Most are one switch each.",
    only={"flag": ["medium", "low"]},
    words="entra defaults hardening weak",
)
chosen.add(
    "tenant-settings-unknown",
    "Not reported",
    "Tenant settings Microsoft didn't report",
    "Look at these in the admin centre.",
    only={"value": "Not reported"},
    words="entra defaults unknown missing",
)
allowed = topic("people-may").family(
    "What staff may do", "Things anybody here can do by default.", "tenant-settings", "settings"
)
allowed.add(
    "staff-may",
    "Everything",
    "What staff can do without asking an admin",
    "Create tenants, apps and groups, start trials, and look each other up.",
    only={
        "setting": [
            "Users can create tenants",
            "Users can register apps",
            "Users can create security groups",
            "Users can sign up for trials and free subscriptions",
            "Users can look up other users in the directory",
        ]
    },
    words="allowed default permissions register self-service signup directory",
)

# -- Other organisations -------------------------------------------------------------------------

abroad = topic("other-organisations").family(
    "Rules for other organisations",
    "What other companies' people may do here, and yours there.",
    "trusted-access",
    "organisations-with-their-own-settings",
)
abroad.add(
    "other-orgs",
    "Own settings",
    "Organisations with settings of their own",
    "They don't follow the default. Is each still a partner?",
    words="cross-tenant b2b partner external",
)
abroad.add(
    "other-orgs-default",
    "Everybody else",
    "Default rules for every other organisation",
    "What applies to a company nobody has set up.",
    table="default-for-other-organisations",
    words="cross-tenant b2b external",
)
abroad.add(
    "other-orgs-mfa",
    "MFA trusted",
    "Organisations whose MFA is trusted",
    "If their MFA is weak, so is yours for their people.",
    only={"trusts-their-mfa": "Yes"},
    words="cross-tenant b2b inbound trust 2fa",
    also=("mfa",),
)
abroad.add(
    "other-orgs-devices",
    "Devices trusted",
    "Organisations whose devices are trusted",
    "Their computers pass your rules on their word.",
    but={"trusts-their-devices": ["No", "Default"]},
    words="cross-tenant b2b compliant hybrid",
)
abroad.add(
    "other-orgs-automatic",
    "Let in automatically",
    "Organisations whose invitations are accepted automatically",
    "Their people, or yours there, are never asked.",
    but={"invitations-redeemed-automatically": "No"},
    words="cross-tenant b2b redeem consent sync",
)
abroad.add(
    "other-orgs-providers",
    "Service providers",
    "Organisations set up as a service provider",
    "Usually whoever looks after Microsoft 365. Know every one.",
    only={"relationship": "Service provider"},
    words="cross-tenant msp partner gdap",
)

# -- Azure ---------------------------------------------------------------------------------------

control = topic("azure-access").family(
    "People who can change Azure", "The most each person may do, and where.", "azure-security",
    "people-who-can-change-things",
)  # fmt: skip
control.add(
    "azure-people",
    "All",
    "People who can change things in Azure",
    "Counted one by one, even inside groups.",
    words="rbac roles owner contributor access",
)
control.add(
    "azure-full-control",
    "Full control",
    "People with full control in Azure",
    "Microsoft says no more than three owners.",
    only={"allowed-to": ["Do anything, and decide who else can", "Decide who has access"]},
    words="rbac owner user access administrator",
)
control.add(
    "azure-outsiders",
    "From outside",
    "People from outside who can change Azure",
    "Do they still work with the client?",
    but={"account": ["Person", "Blocked"]},
    words="rbac guest external",
    also=("guest-access",),
)
control.add(
    "azure-blocked-people",
    "Blocked accounts",
    "Blocked accounts that still have Azure access",
    "Take the role away, not only the sign-in.",
    has={"account": "Blocked"},
    words="rbac leavers disabled",
    also=("leavers",),
)
control.add(
    "azure-switched-on",
    "Only when needed",
    "People who switch their Azure access on when they need it",
    "Safer than having it all the time.",
    only={"when": "When switched on"},
    words="rbac pim eligible just in time",
)
given = topic("azure-access").family(
    "Azure roles given out", "Each role, to a person, group or app.", "azure-security", "every-role-given-out"
)
given.add(
    "azure-roles", "All", "Every Azure role given out", "The strongest first.", words="rbac assignments permissions iam"
)
given.add(
    "azure-roles-odd",
    "To look at",
    "Azure roles that shouldn't be there",
    "Deleted accounts, other companies, and control left on.",
    but={"to-look-at": ""},
    words="rbac orphaned elevate access lighthouse",
)
given.add(
    "azure-roles-apps",
    "Apps",
    "Apps with an Azure role",
    "Apps never use MFA, so give each as little as it needs.",
    only={"what-they-are": "App"},
    words="rbac service principal managed identity",
    also=("app-access",),
)
given.add(
    "azure-roles-groups",
    "Groups",
    "Groups with an Azure role",
    "Whoever can add members decides who gets in.",
    only={"what-they-are": "Group"},
    words="rbac",
)
given.add(
    "azure-roles-custom",
    "Made here",
    "Azure roles the client made",
    "Check what each allows: Microsoft doesn't keep these up to date.",
    has={"role": "(their own)"},
    words="rbac custom role",
)
given.add(
    "azure-roles-ending",
    "With an end date",
    "Azure roles with an end date",
    "Renew the ones still needed before they stop.",
    but={"ends": ""},
    sort="ends",
    words="rbac expiring temporary",
)
reached = topic("azure-exposure").family(
    "Open to the internet",
    "Every public address, and what strangers can reach there.",
    "azure-security",
    "what-the-internet-can-reach",
)
reached.add(
    "azure-addresses",
    "All",
    "Everything in Azure with a public address",
    "The most exposed first.",
    words="public ip internet exposed firewall nsg",
)
reached.add(
    "azure-exposed",
    "Risky",
    "Risky Azure ports open to the internet",
    "Remote control, databases or every port. Close these first.",
    only={"anyone-can-reach": ["Every port", "Remote control", "Databases"]},
    words="rdp ssh sql open ports internet exposed",
)
reached.add(
    "azure-no-rules",
    "No rules",
    "Azure addresses with no network rules",
    "Nothing in Azure stands in the way.",
    only={"let-through-by": "No rules at all"},
    words="nsg firewall unprotected",
)
reached.add(
    "azure-addresses-unused",
    "Not in use",
    "Azure public addresses not in use",
    "Often still paid for. Remove them.",
    only={"anyone-can-reach": "Not in use"},
    words="public ip unattached waste",
    also=("azure-spending",),
)
cloud = topic("azure-exposure").family(
    "Defender for Cloud", "Its score, its advice and what's paid for.", "azure-security", "defender-for-cloud"
)
cloud.add(
    "azure-defender",
    "By subscription",
    "Defender for Cloud in each subscription",
    "The lowest score first.",
    words="azure security center score plans",
)
cloud.add(
    "azure-defender-unused",
    "Not used",
    "Subscriptions that don't use Defender for Cloud",
    "The score and advice are free. Switch it on.",
    only={"score": "Not used"},
    words="azure security center off",
)
cloud.add(
    "azure-defender-plans-off",
    "Protection off",
    "Subscriptions with paid protection switched off",
    "Nothing watches these for attacks.",
    but={"paid-protection-off": ["", "Not known"]},
    words="azure security center plans cwpp",
)
cloud.add(
    "azure-advice",
    "What to fix",
    "What Defender for Cloud says to fix",
    "Most serious first.",
    table="what-defender-for-cloud-recommends",
    words="azure security center recommendations",
)
cloud.add(
    "azure-advice-high",
    "Serious ones",
    "Serious problems Defender for Cloud found",
    "Fix these first.",
    table="what-defender-for-cloud-recommends",
    only={"severity": "High"},
    words="azure security center recommendations high",
)
machines = topic("azure-backup").family(
    "Azure servers", "Whether each is backed up and up to date.", "azure-backup", "every-server"
)
machines.add(
    "azure-servers",
    "All",
    "All Azure servers, their backups and updates",
    "What needs somebody comes first.",
    words="vm virtual machine patch",
)
machines.add(
    "azure-servers-no-backup",
    "No backup",
    "Azure servers with no backup of the whole server",
    "Unless another product backs them up, they'd be lost.",
    only={"backup": ["No Azure Backup", "Only its databases"]},
    words="vm virtual machine unprotected vms machines not backed up",
)
machines.add(
    "azure-servers-backup-trouble",
    "Backup trouble",
    "Azure servers whose backup isn't working",
    "Failed, stopped, or nothing lately.",
    only={"backup": ["Last backup failed", "No recent backup", "Backups stopped"]},
    words="vm virtual machine failed",
)
machines.add(
    "azure-servers-security-updates",
    "Security updates",
    "Azure servers waiting for security updates",
    "Install them, then restart.",
    only={"updates": "Security updates waiting"},
    sort="-security-updates",
    words="vm virtual machine patch missing",
    also=("updates",),
)
machines.add(
    "azure-servers-restart",
    "Need a restart",
    "Azure servers that need a restart",
    "Updates aren't finished until they do.",
    only={"updates": "Restart needed"},
    words="vm virtual machine reboot pending",
)
machines.add(
    "azure-servers-unchecked",
    "Updates not checked",
    "Azure servers nobody has checked for updates",
    "Not lately, or never.",
    only={"updates": ["Never checked", "Not checked lately"]},
    words="vm virtual machine patch unknown",
)
saved = topic("azure-backup").family(
    "Azure backups", "What's backed up, and how safe the copies are.", "azure-backup", "everything-backed-up"
)
saved.add(
    "azure-backups",
    "All",
    "Everything Azure backs up",
    "Servers, databases, disks and file shares.",
    words="recovery services restore",
)
saved.add(
    "azure-backups-trouble",
    "Not working",
    "Azure backups that failed or are late",
    "A restore today would lose recent work.",
    only={"state": ["Last backup failed", "No recent backup"]},
    words="recovery services error",
)
saved.add(
    "azure-backups-stopped",
    "Stopped",
    "Azure backups that were stopped or are being deleted",
    "If nobody meant it, turn them back on now.",
    only={"state": ["Backups stopped", "Being deleted"]},
    words="recovery services ransomware removed",
)
saved.add(
    "azure-vaults",
    "Vaults",
    "Where Azure backups are kept",
    "How long deleted ones are held, and what's locked.",
    table="where-backups-are-kept",
    words="recovery services vault",
)
saved.add(
    "azure-vaults-deletable",
    "Can be wiped",
    "Backup vaults that keep nothing once it's deleted",
    "An attacker deletes the backups first. Turn on soft delete.",
    table="where-backups-are-kept",
    only={"deleted-backups-are-kept": "No"},
    words="recovery services soft delete ransomware",
)
saved.add(
    "azure-vaults-unlocked",
    "Not locked",
    "Backup vaults that aren't locked against changes",
    "An admin, or somebody with their password, can shorten what's kept.",
    table="where-backups-are-kept",
    only={"locked-against-changes": ["No", "Yes, but it can be undone"]},
    words="recovery services immutable ransomware",
)

# -- Rows put together for the library (security_tables.py) ----------------------------------------

named = topic("alerts").family(
    "People in alerts", "Everybody Defender's alerts name.", "alert-people", "people-in-alerts"
)
named.add(
    "alert-people",
    "All",
    "People named in security alerts",
    "The most open alerts first.",
    words="defender users accounts targeted attacked",
)
named.add(
    "alert-people-admins",
    "Admins",
    "Admins named in security alerts",
    "An attacker with one of these accounts could do anything. Start here.",
    but={"admin-roles": ""},
    words="defender privileged global administrator",
    also=("admins",),
)
named.add(
    "alert-people-again",
    "More than once",
    "People named in more than one alert",
    "Check their MFA methods, and whether they need training.",
    least={"alerts": 2},
    words="defender repeat targeted",
)
named.add(
    "alert-people-high",
    "High severity",
    "People named in a high severity alert",
    "Including alerts already resolved.",
    only={"highest-severity": "High"},
    words="defender serious",
)
named.add(
    "alert-people-strangers",
    "Not an account here",
    "Names in alerts that aren't an account here",
    "A computer's own account, or one that's been deleted.",
    only={"account-now": "Not an account here"},
    words="defender local deleted unknown",
)
machines_named = topic("alerts").family(
    "Devices in alerts", "Every device Defender's alerts name.", "alert-devices", "devices-in-alerts"
)
machines_named.add(
    "alert-devices",
    "All",
    "Devices named in security alerts",
    "The most open alerts first.",
    words="defender computers laptops endpoint",
    also=("protection",),
)
machines_named.add(
    "alert-devices-again",
    "More than once",
    "Devices named in more than one alert",
    "If it keeps happening, wipe it and start again.",
    least={"alerts": 2},
    words="defender repeat infected",
)
machines_named.add(
    "alert-devices-unmanaged",
    "Not in Intune",
    "Devices in alerts that aren't in Intune",
    "You can't set rules for these, or wipe them, from here.",
    only={"in-intune": "No"},
    words="defender unmanaged unenrolled",
)
machines_named.add(
    "alert-devices-failing",
    "Not compliant",
    "Devices in alerts that don't meet your rules",
    "Fix what they fail before closing the alert.",
    only={"compliant": "Not compliant"},
    words="defender compliance",
)

patterns = topic("alerts").family(
    "Where alerts come from", "Counts by source and by kind.", "alert-patterns", "alerts-by-source"
)
patterns.add(
    "alerts-by-source",
    "By source",
    "Security alerts by source",
    "Which Microsoft product raised them.",
    words="defender office endpoint identity count",
)
patterns.add(
    "alerts-by-kind",
    "By kind",
    "Security alerts by kind",
    "Phishing, malware, stolen accounts and the rest.",
    table="alerts-by-kind",
    words="defender category type count",
)
patterns.add(
    "alerts-repeated",
    "Keep coming",
    "Security alerts that keep coming back",
    "Fix the cause, or tune the alert.",
    table="alerts-raised-again",
    words="defender recurring repeated noise",
)
speed = topic("past-alerts").family(
    "How long alerts took", "From raised to resolved.", "alert-patterns", "how-long-alerts-took"
)
speed.add(
    "alerts-time",
    "All",
    "How long each alert took to resolve",
    "The slowest first.",
    words="defender response time mttr sla days",
)
speed.add(
    "alerts-time-slow",
    "Over a week",
    "Alerts that took over a week to resolve",
    "Were they seen late, or hard to fix?",
    least={"days": 7},
    words="defender response time slow sla",
)
held = topic("incidents").family(
    "What's in each incident",
    "Its alerts, people and devices, and how it ended.",
    "incident-contents",
    "every-incident",
)
held.add(
    "incidents-inside",
    "All",
    "Every incident and what's in it",
    "Open ones first.",
    words="defender xdr alerts accounts devices",
)
held.add(
    "incidents-closed",
    "Closed",
    "Incidents closed in the last 30 days",
    "How each one ended.",
    only={"status": "Resolved"},
    show=("outcome",),
    words="defender xdr resolved outcome history",
)

controls = topic("secure-score").family(
    "Secure Score controls", "Everything Microsoft scores, done or not.", "score-detail", "every-control"
)
controls.add(
    "score-controls", "All", "Every Secure Score control", "What isn't in place comes first.", words="list microsoft"
)
controls.add(
    "score-controls-done",
    "In place",
    "Secure Score controls fully in place",
    "What this client already does well.",
    only={"in-place": "Yes"},
    words="complete finished done",
)
controls.add(
    "score-controls-none",
    "Not started",
    "Secure Score controls with no points at all",
    "Nothing has been done about these yet.",
    only={"in-place": "No"},
    words="zero missing",
)
controls.add(
    "score-areas",
    "By area",
    "Secure Score by area",
    "Accounts, devices, apps and data, one line each.",
    table="points-by-area",
    words="category identity device data apps",
)
daily = topic("secure-score").family("Secure Score by day", "Every day on record.", "score-detail", "day-by-day")
daily.add("score-days", "All", "Secure Score by day", "The newest first.", words="history daily trend")
daily.add(
    "score-days-down",
    "It fell",
    "Days the Secure Score fell",
    "Then look at what moved the score.",
    most={"change": -0.1},
    words="history drop dropped decrease",
)

looked = topic("data-loss").family(
    "What rules look for",
    "Each kind of information, and the rules that spot it.",
    "protection-detail",
    "what-rules-look-for",
)
looked.add(
    "dlp-kinds",
    "All",
    "What data loss rules look for",
    "Card numbers, passports and the rest.",
    words="dlp purview sensitive information types",
)
looked.add(
    "dlp-kinds-idle",
    "No working rule",
    "Information no working rule looks for",
    "Each has a rule, but it or its policy is off or testing.",
    only={"working-rules": "0"},
    words="dlp purview disabled testing",
)
placed = topic("retention").family(
    "Where retention labels are used",
    "Which policies offer each label, or put it on.",
    "protection-detail",
    "where-retention-labels-are-used",
)
placed.add(
    "retention-labels-used",
    "All",
    "Where each retention label is used",
    "And what it does.",
    words="purview published policy",
)
placed.add(
    "retention-labels-unused",
    "Nobody has it",
    "Retention labels nobody can use",
    "No working policy offers them or puts them on.",
    only={"offered-or-put-on-by": "Nobody"},
    words="purview unpublished",
)
told = topic("compliance-alerts").family(
    "Who gets the emails", "Every address the alert rules email.", "alert-recipients", "who-gets-the-emails"
)
told.add(
    "alert-recipients",
    "All",
    "Who Microsoft 365's alerts go to",
    "The most rules first.",
    words="purview notification recipients email",
)
told.add(
    "alert-recipients-blocked",
    "Blocked accounts",
    "Alerts that go to a blocked account",
    "A shared mailbox is fine. A leaver isn't.",
    only={"account": "Blocked"},
    words="purview notification leaver",
    also=("leavers",),
)
told.add(
    "alert-recipients-others",
    "Not a person here",
    "Alerts that go to an address with no account here",
    "A group, a supplier, or somebody who left.",
    only={"account": "Not a person here"},
    words="purview notification external deleted",
)

companies = topic("domains").family(
    "Who looks after the names",
    "Where they're registered, and who runs their name servers.",
    "domain-companies",
    "by-company",
)
companies.add(
    "domain-registrars",
    "Registered with",
    "Domain names by who they're registered with",
    "Where you'd sign in to renew them.",
    words="registrar company godaddy",
)
companies.add(
    "domain-hosts",
    "Name servers",
    "Domain names by who runs their name servers",
    "Where you'd go to change a DNS record.",
    table="by-name-servers",
    words="dns host nameserver cloudflare",
)
used = topic("domains").family(
    "People on each domain",
    "Who signs in with it or has their email on it.",
    "domain-people",
    "people-on-each-domain",
)
used.add(
    "domain-people", "All", "How many people use each domain", "The most used first.", words="users upn addresses count"
)
used.add(
    "domain-people-none",
    "Nobody",
    "Domains nobody signs in with or has as their main address",
    "Second addresses aren't counted, so check for those too.",
    only={"sign-in-with-it": "0", "main-address-on-it": "0"},
    words="unused remove empty upn",
)
used.add(
    "domain-passwords-end",
    "Passwords run out",
    "Domains where passwords run out",
    "Microsoft now says to leave them alone, and use MFA.",
    but={"passwords-run-out-after": ["Never", "Set elsewhere", "Not known"]},
    words="password expiry expire policy",
    also=("passwords",),
)

posts = topic("microsoft-changes").family(
    "Every post", "The message centre, with Microsoft's own tags.", "message-posts", "every-post"
)
posts.add("posts", "All", "Every Microsoft post", "The newest first.", words="message center centre announcement")
posts.add(
    "posts-late",
    "Date has passed",
    "Microsoft posts whose act-by date has passed",
    "Was it done?",
    only={"date-passed": "Yes"},
    sort="act-by",
    words="message center centre missed overdue late",
)
posts.add(
    "posts-retiring",
    "Being retired",
    "What Microsoft is retiring",
    "Check whether anybody uses it.",
    only={"tags": "Retirement"},
    words="message center centre removed ending deprecated",
)
posts.add(
    "posts-people-notice",
    "People will notice",
    "Microsoft changes people will notice",
    "Expect calls about these.",
    only={"tags": "User impact"},
    words="message center centre helpdesk users upcoming changes coming up tell staff",
)
once = topic("deadlines").family(
    "People, once each", "Every deadline that affects each person.", "deadline-people", "people-affected"
)
once.add(
    "deadline-people",
    "All",
    "People and the Microsoft deadlines that affect them",
    "Who to talk to, the most deadlines first.",
    words="users people retirement impact",
)
once.add(
    "deadline-people-several",
    "More than one",
    "People affected by more than one Microsoft deadline",
    "Sort it all out in one call.",
    least={"changes": 2},
    words="users retirement several",
)

# -- From the details kept since 2.28 ------------------------------------------------------------

OPEN_INCIDENTS = ["Active", "In progress", "Awaiting action"]

held.add(
    "incidents-by-priority",
    "By priority",
    "Open incidents in Microsoft's order",
    "Which to open first, if you can only do one.",
    only={"status": OPEN_INCIDENTS},
    sort="-priority",
    words="defender xdr priority score triage",
)
held.add(
    "incidents-top-priority",
    "Top priority",
    "Open incidents Microsoft puts top",
    "It scores these over 85 out of 100.",
    only={"status": OPEN_INCIDENTS},
    least={"priority": 86},
    sort="-priority",
    words="defender xdr urgent critical priority score",
)
automatic = topic("alerts").family(
    "What Defender did by itself",
    "Its own investigations, and where one needs you.",
    "alert-causes",
    "automatic-investigations",
)
automatic.add(
    "alerts-investigated",
    "All",
    "Alerts Defender investigated by itself",
    "The ones that need somebody come first.",
    words="automated investigation remediation air",
)
automatic.add(
    "alerts-fix-waiting",
    "Waiting for approval",
    "Automatic fixes waiting for approval",
    "Defender knows what to do. Say yes or no in its Action center.",
    only={"result": "Waiting for approval"},
    words="automated investigation remediation pending action center",
)
automatic.add(
    "alerts-fix-failed",
    "Failed",
    "Automatic fixes that failed",
    "Defender tried and couldn't finish, so finish it by hand.",
    only={"result": ["Failed", "Stopped", "Partly done"]},
    words="automated investigation remediation error terminated partial",
)
automatic.add(
    "alerts-not-investigated",
    "Not investigated",
    "Alerts Defender couldn't investigate",
    "An old system, or a kind of alert it doesn't cover.",
    only={"result": "Not investigated"},
    words="automated investigation unsupported",
)
automatic.add(
    "alerts-fixed",
    "Fixed",
    "Alerts Defender fixed by itself",
    "Worth showing a client what they pay for.",
    only={"result": "Fixed"},
    words="automated investigation remediated value",
)
sooner = topic("past-alerts").family(
    "Time before an alert",
    "How long it was going on before Defender said so.",
    "alert-causes",
    "from-first-sign-to-alert",
)
sooner.add(
    "alerts-delay",
    "All",
    "How long before each alert was raised",
    "The longest first.",
    words="dwell time detection delay first activity",
)
sooner.add(
    "alerts-delay-day",
    "Over a day",
    "Alerts raised more than a day after it started",
    "Look at what happened in between, not only the alert.",
    least={"hours-before": 24},
    words="dwell time detection delay slow late",
)
means = topic("past-alerts").family("Attack methods", "What attackers tried here.", "alert-causes", "attack-methods")
means.add(
    "attack-methods",
    "All",
    "Attack methods seen",
    "The most used first.",
    words="mitre att&ck technique tactics",
)
means.add(
    "attack-methods-open",
    "Still open",
    "Attack methods in open alerts",
    "What somebody may be trying now.",
    least={"open": 1},
    words="mitre att&ck technique current",
)
means.add(
    "attack-methods-people",
    "Several people",
    "Attack methods used on several people",
    "Worth warning everybody about.",
    least={"people": 2},
    words="mitre att&ck technique campaign training",
)
called = topic("past-alerts").family(
    "Named malware and attackers", "Threats Microsoft knew by name.", "alert-causes", "named-malware-and-attackers"
)
called.add(
    "named-threats",
    "All",
    "Malware and attackers Defender named",
    "The most alerts first.",
    words="threat family actor virus ransomware",
)
called.add(
    "named-attackers",
    "Attackers",
    "Attackers Microsoft named",
    "A group it follows, so it's rarely a one-off.",
    only={"what-it-is": "Attacker"},
    words="threat actor group nation state",
)
called.add(
    "named-threats-open",
    "Still open",
    "Named malware and attackers in open alerts",
    "Not dealt with yet.",
    least={"open": 1},
    words="threat family actor virus current",
)

guards = topic("secure-score").family(
    "Secure Score by threat", "Which controls would stop what.", "score-detail", "every-control"
)
guards.add(
    "score-threats",
    "Each threat",
    "Secure Score points left by threat",
    "One control can guard against several of these, so don't add them up.",
    table="points-by-threat",
    words="risk category attack",
)
for _key, _threat, _button, _title, _about in (
    (
        "accounts",
        "Stolen accounts",
        "Stolen accounts",
        "Controls that stop stolen accounts",
        "Do these before anything else.",
    ),
    ("data", "Stolen data", "Stolen data", "Controls that stop data being stolen", "Mostly sharing, apps and devices."),
    (
        "passwords",
        "Guessed passwords",
        "Guessed passwords",
        "Controls that stop guessed passwords",
        "MFA does most of it.",
    ),
    ("insider", "Somebody inside", "Somebody inside", "Controls against somebody inside", "For staff who mean harm."),
    ("deletion", "Deleted data", "Deleted data", "Controls that stop data being deleted", "Check the backups as well."),
    (
        "admin",
        "Gaining admin rights",
        "Gaining admin rights",
        "Controls that stop people gaining admin rights",
        "One small way in shouldn't open everything.",
    ),
):
    guards.add(
        f"score-threat-{_key}",
        _button,
        f"{_title}, not finished",
        _about,
        only={"guards-against": _threat},
        but={"in-place": "Yes"},
        sort="-points-left",
        words="threat risk improve recommendations",
    )
controls.add(
    "score-controls-extra",
    "Beyond the basics",
    "Secure Score controls beyond the basics",
    "Microsoft calls these defense in depth or advanced. Do the core ones first.",
    only={"level": ["Extra", "Advanced"]},
    words="tier defense in depth advanced",
)
others = topic("secure-score").family(
    "Compared with others",
    "This client's points beside Microsoft's averages.",
    "score-detail",
    "compared-with-other-organisations",
)
others.add(
    "score-compared",
    "All",
    "Secure Score against similar organisations",
    "By area. The furthest behind comes first.",
    words="benchmark average peers industry size",
)
others.add(
    "score-behind",
    "Behind",
    "Where the Secure Score is behind similar organisations",
    "A good place to start a conversation.",
    only={"compared": "Behind"},
    words="benchmark average peers below worse",
)
marks = topic("secure-score").family(
    "Marked controls", "What somebody said doesn't need doing.", "score-marks", "marked-controls"
)
marks.add(
    "score-marked",
    "All",
    "Secure Score controls somebody has marked",
    "Who decided, and when. The newest first.",
    words="ignored accepted risk third party exception",
)
marks.add(
    "score-marked-elsewhere",
    "Another product",
    "Controls covered by another product",
    "Check the client still has it.",
    only={"marked": "Covered by another product"},
    words="third party mitigated exception",
)
marks.add(
    "score-marked-ignored",
    "Ignored",
    "Controls the client chose to ignore",
    "Keep a note of why: an insurer may ask.",
    only={"marked": "Ignored"},
    words="accepted risk exception",
)
marks.add(
    "score-marked-old",
    "Over a year ago",
    "Controls marked over a year ago",
    "Ask whether the reason still holds.",
    age={"when-utc": "gt365"},
    words="stale review ignored exception",
)

writes_to = topic("tenant-settings").family(
    "Who Microsoft writes to",
    "The addresses it has for this client, and whose they are.",
    "microsoft-contacts",
    "addresses",
)
writes_to.add(
    "microsoft-contacts",
    "All",
    "Who Microsoft writes to about this client",
    "The ones to check come first.",
    words="technical contact notification email security privacy dpo",
)
writes_to.add(
    "microsoft-contacts-left",
    "To check",
    "Microsoft contacts who may have left",
    "The account is blocked or deleted, or nobody here has the address.",
    only={"whose-it-is": list(security_tables.CHECK)},
    words="technical contact leaver former blocked deleted notification",
    also=("leavers",),
)
writes_to.add(
    "microsoft-contacts-elsewhere",
    "Another company",
    "Microsoft contacts at another company",
    "Is it you, or the support company they had before?",
    only={"whose-it-is": security_tables.ELSEWHERE},
    words="technical contact partner msp supplier external",
)
filled = topic("tenant-settings").family(
    "Contact details Microsoft asks for",
    "Technical, security and privacy, and which are filled in.",
    "microsoft-contacts",
    "what-s-filled-in",
)
filled.add(
    "contact-details",
    "All",
    "Contact details Microsoft asks for",
    "What each is for, and what it's set to.",
    words="technical security privacy contact statement phone",
)
filled.add(
    "contact-details-missing",
    "Not filled in",
    "Contact details nobody has filled in",
    "With no privacy contact, Microsoft tells the global admins instead.",
    only={"filled-in": "No"},
    words="technical security privacy contact missing empty",
)
filled.add(
    "privacy-contact",
    "Privacy",
    "Privacy contact and statement",
    "GDPR audits often ask for both.",
    only={"detail": [security_tables.PRIVACY, "Privacy statement"]},
    words="gdpr dpo data protection officer url policy",
)

behind = topic("alerts").family(
    "What's behind the alerts",
    "The files, links, addresses and apps Microsoft holds to blame.",
    "alert-items",
    "behind-the-alerts",
)
behind.add(
    "alert-items",
    "All",
    "Files, links, addresses and apps in alerts",
    "What's in open alerts comes first.",
    words="evidence indicator ioc hash url domain ip malicious suspicious defender",
)
behind.add(
    "alert-items-repeated",
    "Several alerts",
    "The same thing behind several alerts",
    "One cause, so deal with it once.",
    least={"alerts": 2},
    sort="-alerts",
    words="evidence indicator ioc repeated common campaign",
    also=("past-alerts",),
)
behind.add(
    "alert-items-to-do",
    "To deal with",
    "Threats in open alerts that nobody has dealt with",
    "Defender left it, or is waiting for an answer.",
    only={"what-was-done": list(alert_items.TO_DO)},
    least={"open-alerts": 1},
    words="evidence remediation pending approval active unremediated",
)
for _key, _what, _button, _title, _about, _words in (
    (
        "files",
        alert_items.FILE,
        "Files",
        "Harmful files in alerts",
        "Search for the hash in Defender to see where else it is.",
        "malware hash sha256 virus",
    ),
    (
        "links",
        alert_items.LINK,
        "Links",
        "Harmful links in alerts, by domain",
        "Block the domain if nobody needs it.",
        "phishing url website domain",
    ),
    (
        "addresses",
        alert_items.ADDRESS,
        "Addresses",
        "Attackers' addresses in alerts",
        "Check the sign-ins from each one.",
        "ip attacker sign-in",
    ),
    (
        "apps",
        alert_items.APP,
        "Apps",
        "Harmful apps in alerts",
        "Is the app still allowed here?",
        "oauth consent cloud enterprise",
    ),
):
    behind.add(
        f"alert-items-{_key}",
        _button,
        _title,
        _about,
        only={"what-it-is": alert_items.WHAT[_what]},
        show=("app-id",) if _what == alert_items.APP else (),
        words=f"evidence indicator ioc {_words}",
    )
