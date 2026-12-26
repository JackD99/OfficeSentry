"""Activity: who makes the changes, which of them stand out, access people ask for, and what the history covers.
``people_tables.py`` and ``access_tables.py`` have the rows."""

from __future__ import annotations

from ... import directory_access as access
from ... import directory_people as people
from . import access_tables, people_tables  # noqa: F401  (declares the rows)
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
    words="most active admins actors audit",
)
who.add(
    "changes-who-admins",
    "Admins",
    "How much each admin changes",
    "An admin who isn't here changed nothing in this time, so may not need the role.",
    only={"who-they-are": people.ADMIN},
    words="administrators busiest unused roles",
)
who.add(
    "changes-who-partners",
    "IT partners",
    "What partners' staff change",
    "Our own technicians, and any other company that manages this client.",
    only={"who-they-are": people.PARTNER},
    words="msp gdap technician delegated our team",
)
who.add(
    "changes-who-guests",
    "Guests",
    "Guests who changed something",
    "Someone from outside is running part of this directory.",
    only={"who-they-are": people.GUEST},
    words="external outsiders b2b",
)
who.add(
    "changes-who-no-role",
    "No admin role",
    "People with no admin role who made changes",
    "Group owners can do some of this. Anybody else had a role and lost it.",
    only={"who-they-are": people.NO_ROLE},
    words="former admins ordinary users owners",
)
who.add(
    "changes-who-apps",
    "Apps",
    "Apps that make changes",
    "Each has a permission to write here. An unidentified one may be Microsoft's, or gone since.",
    only={"who-they-are": (people.APP, people.UNLISTED)},
    words="automation scripts service principals third-party",
)
who.add(
    "changes-who-microsoft",
    "Microsoft",
    "What Microsoft's own services change",
    "Normal work by Microsoft 365 itself.",
    only={"who-they-are": people.MICROSOFT},
    words="first-party services system",
)
who.add(
    "changes-who-sync",
    "Directory sync",
    "How much directory sync changes",
    "Accounts and groups copied from the client's own servers.",
    only={"who-they-are": people.SYNC},
    words="hybrid entra connect on-premises",
)
who.add(
    "changes-who-failed",
    "Failing",
    "Who keeps being refused",
    "A script that lost its access, or somebody trying their luck.",
    least={"failed": 5},
    sort="-failed",
    words="errors denied attempts",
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
    "changes-by-blocked",
    "Now blocked",
    "Changes by accounts that are blocked now",
    "What somebody changed before their account was switched off.",
    only={"who-they-are": people.BLOCKED},
    hide=("time", "address", "place", "first-change"),
    words="leavers former disabled",
)
stand_out.add(
    "changes-by-gone",
    "Now gone",
    "Changes by accounts that aren't there any more",
    "What somebody changed before their account was deleted.",
    only={"who-they-are": people.GONE},
    hide=("time", "address", "place", "first-change"),
    words="leavers former deleted",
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
    words="burst spike mass bulk",
)
many.add(
    "changes-many-quickly",
    "Changes",
    "20 or more changes in 10 minutes",
    "Too fast for a person working by hand.",
    only={"what": people.MANY},
    words="burst script mass bulk",
)
many.add(
    "changes-many-deleted",
    "Deletions",
    "10 or more things deleted in an hour",
    "Accounts, groups and devices can be brought back for 30 days, but not if they're deleted for good.",
    only={"what": people.MANY_DELETED},
    words="mass deletion sabotage burst",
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
    words="errors denied attempts",
)
failed.add(
    "changes-failed-roles",
    "Admin roles",
    "Admin role changes that were refused",
    "Somebody may have tried to give themselves more rights.",
    only={"area": "Admin roles"},
    words="privilege escalation denied",
)
failed.add(
    "changes-failed-apps",
    "By apps",
    "Changes apps tried and couldn't make",
    "The app may have lost a permission it needs.",
    only={"who-they-are": (people.APP, people.UNLISTED)},
    words="automation broken permission",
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
for _key, _button, _title, _about in (
    ("accounts", "Accounts", "Account changes each month", "Starters, leavers and details."),
    ("groups", "Groups", "Group changes each month", "Groups made, and people put in and taken out."),
    ("apps", "Apps", "App changes each month", "Apps approved, registered and changed."),
    ("admin-roles", "Admin roles", "Admin role changes each month", "Roles given, switched on and taken away."),
    ("policies", "Policies", "Policy changes each month", "Conditional Access and other rules."),
    ("devices", "Devices", "Device changes each month", "Joining a device isn't counted, because people do that."),
):
    covers.add(
        f"changes-by-month-{_key}",
        _button,
        _title,
        _about,
        only={"area": _button},
        words="trend totals",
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
    words="entitlement management requests",
)
asked.add(
    "access-packages-asked",
    "Asked for",
    "Who asked for access",
    "Each needs an answer from whoever approves it.",
    only={"change": (access.ASKED, "Asked for longer")},
    words="entitlement requests",
)
asked.add(
    "access-packages-decided",
    "Approved or refused",
    "Who approved or refused access",
    "What each approver decided.",
    only={"change": ("Approved", "Approved automatically", "Refused")},
    words="entitlement approvals denied",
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
    "access-packages-given",
    "Given",
    "Access that was given",
    "When people got what a package holds, by a request, a rule or a longer stay.",
    only={"change": ("Given", "Given by a rule", "Made longer")},
    words="entitlement delivered",
)
asked.add(
    "access-packages-ended",
    "Ended",
    "Access that was given up or taken away",
    "By the person, an admin or a rule.",
    only={"change": ("Given up", "Taken away by an admin", "Taken away by a rule", "Cancelled")},
    words="entitlement removed expired",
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
    words="entitlement management catalog policy",
)
package_settings.add(
    "access-package-settings-gives",
    "What they give",
    "Packages added, changed and deleted",
    "Anybody who has the package gets what was added.",
    only={"change": ("Package added", "Package changed", "Package deleted", "Catalogue changed")},
    words="entitlement catalog resources",
)
package_settings.add(
    "access-package-settings-who",
    "Who may ask",
    "Changes to who may ask for a package",
    "Look for one opened to people outside the company.",
    only={
        "change": ("Who may ask changed", "Outside organisation changed", "Package admins changed", "Settings changed")
    },
    words="entitlement policy connected organization sponsors",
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
    words="certification attestation",
)
reviews.add(
    "access-reviews-kept",
    "Kept",
    "Access reviewers kept",
    "Somebody said this person still needs it.",
    only={"change": "Access kept"},
    words="approved certification",
)
reviews.add(
    "access-reviews-refused",
    "To be taken away",
    "Access reviewers said to take away",
    "It stays until the review's result is applied.",
    only={"change": "Access to be taken away"},
    words="denied certification",
)
reviews.add(
    "access-reviews-unsure",
    "Not sure",
    "Access nobody could decide on",
    "The reviewer didn't know, took it back, or left it to a rule.",
    only={"change": ("Reviewer wasn't sure", "Decision taken back", "Decided automatically")},
    words="don't know undecided",
)
reviews.add(
    "access-reviews-applied",
    "Applied",
    "When a review's result was applied",
    "This is when access really goes.",
    only={"change": "Result applied"},
    words="enforced removed",
)
reviews.add(
    "access-reviews-changed",
    "Reviews changed",
    "Reviews added, changed, deleted and ended",
    "Look for one that was deleted before it finished.",
    only={"change": ("Review added", "Review changed", "Review deleted", "Review ended")},
    words="settings cancelled",
)

# -- Joiners and leavers --------------------------------------------------------------------------

workflows = topic("changes-accounts").family(
    "Joiner and leaver workflows",
    "Workflows that run when somebody starts, moves or leaves.",
    "log-access",
    "workflows",
)
workflows.add(
    "changes-workflows",
    "All",
    "Joiner and leaver workflows",
    "Every change to one, and every time one ran.",
    words="lifecycle offboarding onboarding automation",
)
workflows.add(
    "changes-workflows-ran",
    "Ran",
    "When joiner and leaver workflows ran",
    "By hand or on a schedule.",
    only={"change": ("Started by hand", "Finished, started by hand", "Finished, on its schedule")},
    words="lifecycle runs offboarding onboarding",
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
    "changes-lists",
    "All",
    "Lists downloaded and bulk jobs",
    "Everything done to many accounts, groups or devices in one go.",
    words="export csv import",
)
lists.add(
    "changes-lists-downloaded",
    "Downloaded",
    "Who downloaded a list from the directory",
    "The staff list, the groups or the admins: useful to somebody planning an attack.",
    only={"change": access.DOWNLOADS},
    words="export csv exfiltration users groups",
)
lists.add(
    "changes-lists-people",
    "Staff and admins",
    "Who downloaded the staff or admin list",
    "The two an intruder wants most.",
    only={"change": ("Accounts downloaded", "Role holders downloaded", "Sign-in methods downloaded")},
    words="export csv users administrators reconnaissance",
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
    words="identity protection risk",
)
risk.add(
    "changes-risk-dismissed",
    "Dismissed",
    "Who waved away a risky account",
    "Policies that act on risk leave the account alone from then on.",
    only={"change": ("Risk dismissed", "Said to be safe")},
    words="identity protection ignored safe",
)
risk.add(
    "changes-risk-confirmed",
    "Broken into",
    "Accounts somebody said were broken into",
    "Check the password was changed and everybody was signed out.",
    only={"change": "Said to be broken into"},
    words="identity protection compromised confirmed",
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
    words="lockbox support engineer access",
)
support.add(
    "changes-support-given",
    "Let in",
    "Who let Microsoft's support in",
    "There should be a support case behind each.",
    only={"change": ("Request approved", "Access given")},
    words="lockbox approved engineer",
)
support.add(
    "changes-support-asked",
    "Asked",
    "What Microsoft's support asked to see",
    "Each needs a yes or a no from an admin here.",
    only={"change": "Microsoft asked"},
    words="lockbox request engineer",
)
support.add(
    "changes-support-ended",
    "Ended",
    "Support access that was refused or ended",
    "Refused, cancelled, or finished with.",
    only={"change": ("Refused", "Cancelled", "Access ended")},
    words="lockbox rejected removed",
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
    words="self-service membership approval",
)
join.add(
    "changes-group-requests-asked",
    "Asked",
    "Who asked to join a group",
    "The group's owner has to answer.",
    only={"change": "Asked to join"},
    words="self-service membership pending",
)
join.add(
    "changes-group-requests-answered",
    "Answered",
    "Requests to join that were let in or refused",
    "What each group's owner decided.",
    only={"change": ("Let in", "Refused")},
    words="self-service membership approved rejected",
)
homes = topic("changes-groups").family(
    "Where invited guests are from",
    "Each organisation guests were invited from, and how many accepted.",
    "log-guests",
    "organisations-invited",
)
homes.add(
    "changes-organisations",
    "All",
    "Organisations guests were invited from",
    "One line for each, the newest first.",
    words="domains companies external b2b",
)
homes.add(
    "changes-organisations-new",
    "New",
    "Organisations invited for the first time",
    "Nobody from there was a guest before.",
    only={"new": "Yes"},
    words="domains companies external first b2b",
)
homes.add(
    "changes-organisations-waiting",
    "Not accepted",
    "Organisations where nobody accepted",
    "Look for a mistyped address, or mail that never arrived.",
    only={"accepted": "0"},
    words="domains pending unanswered invitations b2b",
)
sync = topic("changes-apps").family(
    "Account sync and remote access",
    "Accounts copied to and from other apps, and apps on the client's own servers opened to the internet.",
    "log-apps",
    "account-sync-and-remote-access",
)
sync.add(
    "changes-app-sync",
    "All",
    "Changes to account sync and remote access",
    "Everything about both, and who did it.",
    words="provisioning scim application proxy",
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
