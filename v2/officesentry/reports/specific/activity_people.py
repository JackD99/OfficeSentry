"""Activity: who makes the changes, which of them stand out, access people ask for, and what the history covers.
``activity_people_tables.py`` and ``access_tables.py`` have the rows."""

from __future__ import annotations

from ... import directory_access as access
from ... import directory_people as people
from . import access_tables, activity_people_tables  # noqa: F401  (declares the rows)
from .categories import topic

# -- Who makes the changes ------------------------------------------------------------------------

who = topic("activity-people").family(
    "Who makes the changes",
    "Everybody and everything that changed the directory, and how much.",
    "log-who",
    "who-makes-changes",
)
who.add(
    "changes-who",
    "Everybody",
    "Who makes changes",
    "One line for each person, app and service.",
    words="busiest administrators msp technicians guests former automation scripts entra connect sync",
)

# -- Changes that stand out -----------------------------------------------------------------------

CHANGES = "changes-by-people-and-apps"
stand_out = topic("activity-people").family(
    "Changes that stand out",
    "Changes made at an odd time, from an odd place, or by somebody you wouldn't expect.",
    "log-who",
    CHANGES,
)
stand_out.add(
    "changes-late",
    "Out of hours",
    "Changes made out of hours",
    "At night or at the weekend. Check with the person that it was them.",
    only={"time": people.LATE},
    hide=("address", "place", "first-change"),
    words="weekend night evening unusual time",
)
stand_out.add(
    "changes-new-address",
    "New address",
    "Changes from an address the person hadn't used",
    "They may be travelling, or somebody else may be signed in as them.",
    only={"address": people.NEW},
    hide=("time", "first-change"),
    words="new ip unfamiliar location network",
)
stand_out.add(
    "changes-abroad",
    "From abroad",
    "Changes from a country that isn't usual here",
    "Compared with where this client's people sign in from.",
    only={"place": people.ABROAD},
    hide=("time", "first-change"),
    words="foreign country travel location unusual",
)
stand_out.add(
    "changes-first",
    "First change",
    "People who changed something for the first time",
    "A new admin, or an account that never did this before.",
    only={"first-change": people.YES},
    hide=("time", "address", "place"),
    words="new admin never before",
)
stand_out.add(
    "changes-by-emergency",
    "Emergency accounts",
    "Changes made with an emergency account",
    "These accounts are for when nobody else can get in. Each use needs a reason.",
    only={"who-they-are": people.EMERGENCY},
    hide=("time", "address", "place", "first-change"),
    words="break-glass break glass",
)
stand_out.add(
    "changes-by-former",
    "Former staff",
    "Changes by accounts that are now blocked or gone",
    "What somebody changed before their account was switched off or deleted.",
    only={"who-they-are": (people.BLOCKED, people.GONE)},
    hide=("time", "address", "place", "first-change"),
    words="leavers disabled deleted",
)
stand_out.add(
    "changes-by-guests",
    "By guests",
    "What guests changed",
    "Everything somebody from outside changed in this directory.",
    only={"who-they-are": people.GUEST},
    hide=("time", "address", "place", "first-change"),
    words="external outsiders b2b",
)
stand_out.add(
    "changes-by-partners",
    "By IT partners",
    "What IT partners changed",
    "Our own staff's work here, and anybody else's who manages this client.",
    only={"who-they-are": people.PARTNER},
    hide=("time", "address", "place", "first-change"),
    words="msp gdap technician delegated what we did",
)
stand_out.add(
    "changes-by-no-role",
    "No admin role",
    "Changes by people with no admin role",
    "Group owners can do some of this. Anybody else had a role and lost it.",
    only={"who-they-are": people.NO_ROLE},
    hide=("time", "address", "place", "first-change"),
    words="former admins ordinary users",
)
stand_out.add(
    "changes-by-apps",
    "By apps",
    "What apps changed",
    "Everything changed by an app that isn't known to be Microsoft's.",
    only={"who-they-are": (people.APP, people.UNLISTED)},
    hide=("time", "address", "place", "first-change"),
    words="automation scripts service principals third-party",
)

# -- Many at once ---------------------------------------------------------------------------------

many = topic("activity-people").family(
    "Many changes at once",
    "Times when one person or app changed or deleted a lot in a short while.",
    "log-who",
    "many-at-once",
)
many.add(
    "changes-many",
    "All",
    "Many changes in a short time",
    "A script, a big tidy-up, or somebody doing damage.",
    words="burst spike mass bulk script deletion sabotage",
)

failed = topic("activity-people").family(
    "Changes that failed",
    "Everything somebody tried to change and couldn't.",
    "log-who",
    "changes-that-failed",
)
failed.add(
    "changes-failed",
    "All",
    "Every change that failed",
    "What was tried, by whom, and why Microsoft refused.",
    words="errors denied attempts privilege escalation broken permission",
)

# -- What the history covers ----------------------------------------------------------------------

covers = topic("activity-people").family(
    "Changes by month and area",
    "How much changed each month, and in what.",
    "log-history",
    "changes-by-month",
)
covers.add(
    "changes-by-month",
    "All",
    "How much changed each month",
    "Every area, for a year. A month that jumps is worth a look.",
    words="trend totals statistics",
)
covers.add(
    "changes-gaps",
    "Not read",
    "Times nobody read the directory's log",
    "Reports about who changed what can't speak for these times.",
    table="times-nobody-read",
    words="missing history coverage audit gaps",
)

# -- Access people ask for ------------------------------------------------------------------------

asked = topic("changes-groups").family(
    "Access people asked for",
    "Access packages asked for, approved, refused and given.",
    "log-access",
    "access-asked-for",
)
asked.add(
    "access-packages",
    "All",
    "Access packages asked for and given",
    "Every step, from asking to having it taken away.",
    words="entitlement management requests approvals denied removed expired",
)
asked.add(
    "access-packages-by-admin",
    "Given by an admin",
    "Access an admin gave without a request",
    "Nobody had to approve it, so ask why.",
    only={"change": access.GIVEN_BY_ADMIN},
    words="entitlement direct assignment bypass",
)
asked.add(
    "access-packages-stuck",
    "Never given",
    "Access that was approved but never given",
    "The person is still waiting, or has only part of it.",
    only={"change": ("Never given", "Only partly given")},
    words="entitlement failed delivery partial",
)
package_settings = topic("changes-groups").family(
    "Access package settings",
    "Who changed what a package gives, or who may ask for it.",
    "log-access",
    "access-package-settings",
)
package_settings.add(
    "access-package-settings",
    "All",
    "Access packages that were changed",
    "Everything that decides who can get what.",
    words="entitlement management catalog policy connected organization sponsors",
)
reviews = topic("changes-groups").family(
    "Access reviews",
    "What reviewers decided, and what was done about it.",
    "log-access",
    "access-reviews",
)
reviews.add(
    "access-reviews",
    "All",
    "Everything in access reviews",
    "Each review, each decision and what came of it.",
    words="certification attestation approved kept undecided removed applied cancelled",
)
reviews.add(
    "access-reviews-refused",
    "To be taken away",
    "Access reviewers said to take away",
    "It stays until the review's result is applied.",
    only={"change": "Access to be taken away"},
    words="denied certification",
)

# -- Joiners and leavers --------------------------------------------------------------------------

workflows = topic("changes-accounts").family(
    "Joiner and leaver workflows",
    "Workflows that run when somebody starts, moves or leaves.",
    "log-access",
    "workflows",
)
workflows.add(
    "changes-workflows-ran",
    "Ran",
    "When joiner and leaver workflows ran",
    "By hand or on a schedule.",
    only={"change": ("Started by hand", "Finished, started by hand", "Finished, on its schedule")},
    words="lifecycle runs offboarding onboarding automation",
)
workflows.add(
    "changes-workflows-changed",
    "Changed",
    "Who changed a joiner or leaver workflow",
    "One change can alter what happens to everybody who leaves.",
    only={
        "change": (
            *("Workflow added", "Workflow changed", "Workflow deleted", "Workflow restored"),
            *("Workflow switched on", "Workflow switched off"),
        )
    },
    words="lifecycle settings offboarding",
)
lists = topic("changes-accounts").family(
    "Lists downloaded and bulk jobs",
    "Lists saved from the admin centre, and jobs that changed many things from a file.",
    "log-watch",
    "lists-downloaded-and-bulk-jobs",
)
lists.add(
    "changes-lists-downloaded",
    "Downloaded",
    "Who downloaded a list from the directory",
    "The staff list, the groups or the admins: useful to somebody planning an attack.",
    only={"change": access.DOWNLOADS},
    words="export csv exfiltration reconnaissance users groups administrators",
)
lists.add(
    "changes-lists-jobs",
    "Bulk jobs",
    "Who changed many things from a file",
    "Accounts, guests and group members added or removed in one go.",
    only={"change": access.JOBS},
    words="csv import mass create delete invite",
)

# -- Risk, and Microsoft's support ----------------------------------------------------------------

risk = topic("changes-sign-in").family(
    "Risky accounts settled",
    "What somebody decided about an account Microsoft thought was at risk.",
    "log-watch",
    "risky-accounts-settled",
)
risk.add(
    "changes-risk",
    "All",
    "Who settled each risky account",
    "Every decision, safe or not.",
    words="identity protection dismissed ignored compromised confirmed",
)
support = topic("changes-admin").family(
    "Microsoft's support",
    "When Microsoft's support asked to see this client's directory, and who let them.",
    "log-watch",
    "microsoft-s-support",
)
support.add(
    "changes-support",
    "All",
    "When Microsoft's support asked for access",
    "Each request, and what was said.",
    words="lockbox support engineer access approved rejected removed",
)

# -- Joining groups, where guests come from, and account sync -------------------------------------

join = topic("changes-groups").family(
    "Requests to join groups",
    "Who asked to join a group, and whether anybody answered.",
    "log-groups",
    "requests-to-join-groups",
)
join.add(
    "changes-group-requests",
    "All",
    "Requests to join groups",
    "Each request, and what came of it.",
    words="self-service membership approval pending approved rejected",
)
sync = topic("changes-apps").family(
    "Account sync and remote access",
    "Accounts copied to and from other apps, and apps on the client's own servers opened to the internet.",
    "log-apps",
    "account-sync-and-remote-access",
)
sync.add(
    "changes-app-sync-settings",
    "Sync changed",
    "Who changed how accounts are copied to an app",
    "A paused sync leaves leavers with their account in the other app.",
    only={
        "change": (
            *("Sync set up", "Sync removed", "Sync paused", "Sync started"),
            *("What's copied changed", "Sync settings changed"),
        )
    },
    words="provisioning scim mapping credentials",
)
sync.add(
    "changes-app-sync-trouble",
    "Sync in trouble",
    "Apps that stopped getting accounts",
    "Microsoft slowed the sync down because it kept failing.",
    only={"change": "Sync in trouble"},
    words="provisioning scim quarantine errors",
)
sync.add(
    "changes-remote-access",
    "Remote access",
    "Who opened an inside app to the internet",
    "Application proxy, its connectors and certificates.",
    only={
        "change": (
            *("Way in from outside switched on", "Way in from outside switched off"),
            *("Connector changed", "Certificate changed"),
        )
    },
    words="application proxy connector publish",
)
