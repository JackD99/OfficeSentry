"""Activity: who did what. These are the changes made in the directory; ``activity_tables.py`` has their rows."""

from __future__ import annotations

from . import activity_tables  # noqa: F401  (declares the rows)
from .categories import topic

# -- Accounts ------------------------------------------------------------------------------------

accounts = topic("changes-accounts").family(
    "Accounts added and removed",
    "Who created, deleted, restored, blocked or unblocked an account.",
    "log-accounts",
    "accounts-added-and-removed",
)
accounts.add(
    "changes-accounts", "All", "Accounts added, removed and blocked",
    "Every account created, deleted, restored, blocked or unblocked, and who did it.", words="audit log user history",
)  # fmt: skip
accounts.add(
    "changes-accounts-created", "Created", "Who created each account",
    "Check there's a starter or a guest behind each.",
    only={"change": "Created"}, words="new users added audit",
)  # fmt: skip
accounts.add(
    "changes-accounts-deleted", "Deleted", "Who deleted each account",
    "A deleted account can be brought back for 30 days.", only={"change": "Deleted"}, words="removed users audit",
)  # fmt: skip
accounts.add(
    "changes-accounts-deleted-for-good", "Deleted for good", "Accounts that can't be brought back",
    "Deleted a second time, by a person or by Microsoft after 30 days.", only={"change": "Deleted for good"},
    words="hard delete purged permanently",
)  # fmt: skip
accounts.add(
    "changes-accounts-restored", "Restored", "Deleted accounts that were brought back",
    "Check a leaver's account wasn't restored by mistake.", only={"change": "Restored"}, words="undelete recovered",
)  # fmt: skip
accounts.add(
    "changes-accounts-blocked", "Blocked", "When accounts were blocked, and by whom",
    "For showing a leaver's access stopped on the right day.", only={"change": "Blocked"},
    words="disabled sign-in off leaver evidence", also=("leavers",),
)  # fmt: skip
accounts.add(
    "changes-accounts-unblocked", "Unblocked", "Blocked accounts that were switched back on",
    "Ask why, if the person has left.", only={"change": "Unblocked"}, words="enabled re-enabled sign-in on",
    also=("leavers",),
)  # fmt: skip
accounts.add(
    "changes-guests-deleted", "Guests deleted", "Who deleted each guest", "Outside people whose account was removed.",
    only={"change": "Deleted", "account-type": "Guest"}, words="external users removed", also=("guests",),
)  # fmt: skip
accounts.add(
    "changes-accounts-short", "Didn't last", "Accounts created and deleted within a week",
    "Often a mistake or a test. If nobody knows about it, look at who made it.", table="accounts-that-didn-t-last",
    words="temporary short lived suspicious",
)  # fmt: skip
accounts.add(
    "changes-accounts-by-app", "By an app", "Accounts an app created, deleted or blocked",
    "An app that can do this can lock everybody out. Know which ones do.", only={"done-by": "App"},
    words="automation service principal hr provisioning",
)  # fmt: skip
accounts.add(
    "changes-accounts-by-sync", "By directory sync", "Accounts directory sync added or removed",
    "What came from the client's own servers.", only={"done-by": "Directory sync"},
    words="entra connect active directory hybrid", also=("directory-sync",),
)  # fmt: skip
accounts.add(
    "changes-accounts-sync-deleted", "Deleted by sync", "Accounts directory sync deleted",
    "Somebody deleted or moved these on the server. Many at once is worth a call.",
    only={"done-by": "Directory sync", "change": "Deleted"}, words="entra connect active directory ou scope",
    also=("directory-sync",),
)  # fmt: skip
accounts.add(
    "changes-accounts-failed", "Failed", "Account changes that didn't work",
    "What was tried on an account and refused, and why.", table="account-changes-that-failed", words="denied errors",
)  # fmt: skip

details = topic("changes-accounts").family(
    "Account details changed",
    "Who changed a sign-in name, a job, an address or the type of an account.",
    "log-account-details",
    "account-details-changed",
)
details.add(
    "changes-details", "All", "Changes to people's details", "What it said before and after, and who changed it.",
    words="user attributes properties edited audit",
)  # fmt: skip
details.add(
    "changes-sign-in-names", "Sign-in names", "Sign-in names that changed",
    "Why somebody's saved sign-in may have stopped working.", only={"change": "Sign-in name"},
    words="upn renamed username",
)  # fmt: skip
details.add(
    "changes-names", "Names", "People whose name was changed", "A new surname, or an account handed to somebody else.",
    only={"change": "Name"}, words="display name renamed reused",
)  # fmt: skip
details.add(
    "changes-jobs", "Jobs", "People who moved job, office or manager",
    "Check they still need the groups and files from the last one.", only={"change": "Job details"},
    words="department title mover transfer",
)  # fmt: skip
details.add(
    "changes-email-addresses", "Email addresses", "Email addresses added to or taken off accounts",
    "Where mail for an old address goes now.", only={"change": "Email addresses"}, words="alias proxy smtp primary",
)  # fmt: skip
details.add(
    "changes-phones", "Phones and recovery", "Phone and recovery details that were changed",
    "Somebody who gets in often changes these first. The numbers aren't shown.",
    only={"change": "Phone or recovery details"}, words="mobile number alternate email takeover", also=("mfa",),
)  # fmt: skip
details.add(
    "changes-guest-to-member", "Guest to member", "Guests who were made full members",
    "A member can see much more of the directory than a guest.", only={"change": "Guest made a member"},
    words="external user type converted", also=("guests",),
)  # fmt: skip
details.add(
    "changes-member-to-guest", "Member to guest", "Members who were made guests",
    "Often somebody who has left and still helps out.", only={"change": "Member made a guest"},
    words="external user type converted", also=("guests",),
)  # fmt: skip
details.add(
    "changes-details-by-app", "By an app", "People's details changed by an app", "Which app edits accounts, and what.",
    only={"done-by": "App"}, words="automation hr service principal",
)  # fmt: skip
details.add(
    "changes-details-by-sync", "By directory sync", "People's details changed by directory sync",
    "What came over from the client's own servers.", only={"done-by": "Directory sync"},
    words="entra connect active directory hybrid", also=("directory-sync",),
)  # fmt: skip

# -- Passwords and sign-in methods ---------------------------------------------------------------

passwords = topic("changes-sign-in").family(
    "Password changes", "Who reset, changed or unlocked a password.", "log-sign-in", "password-changes"
)
passwords.add(
    "changes-passwords", "All", "Password changes", "Every reset and change, and who did it.", words="audit log history"
)
passwords.add(
    "changes-passwords-admin", "Reset by an admin", "Passwords an admin reset for somebody",
    "Who reset whose. Each should have a call or a ticket behind it.", only={"change": "Reset by an admin"},
    words="helpdesk password reset audit",
)  # fmt: skip
passwords.add(
    "changes-passwords-self", "Reset themselves", "People who reset their own password",
    "Calls the helpdesk didn't have to take.", only={"change": "Reset by the person"}, words="sspr self-service",
)  # fmt: skip
passwords.add(
    "changes-passwords-changed", "Changed", "People who changed their own password",
    "They knew the old one. Look for it after a reset.", only={"change": "Changed by the person"}, words="new password",
)  # fmt: skip
passwords.add(
    "changes-passwords-must-change", "Must change", "People told to pick a new password",
    "Set to choose a new one when they next sign in.", only={"change": "Must be changed at next sign-in"},
    words="force change expired",
)  # fmt: skip
passwords.add(
    "changes-passwords-unlocked", "Unlocked", "People who unlocked their own account",
    "Often an old password saved on a phone.", only={"change": "Unlocked by the person"},
    words="lockout locked out sspr",
)  # fmt: skip
passwords.add(
    "changes-passwords-stopped", "Stopped from resetting", "People blocked from resetting their password",
    "Too many tries. It may not have been them.", only={"change": "Blocked from resetting it"},
    words="sspr lockout attempts",
)  # fmt: skip
passwords.add(
    "changes-signed-out", "Signed out", "People signed out everywhere",
    "Done after a stolen password or a lost phone. A password reset can do it by itself.",
    only={"change": "Signed out everywhere"}, words="revoke sessions tokens compromised incident",
)  # fmt: skip
passwords.add(
    "changes-app-passwords", "App passwords", "App passwords created and deleted",
    "One of these signs in without MFA.", only={"change": ["App password created", "App password deleted"]},
    words="mfa bypass legacy", also=("mfa",),
)  # fmt: skip
passwords.add(
    "changes-passwords-failed", "Failed", "Password resets and changes that didn't work",
    "Who tried, and what stopped them.", table="password-changes-that-failed", words="sspr errors policy",
)  # fmt: skip

methods = topic("changes-sign-in").family(
    "Sign-in method changes",
    "Who added or removed a phone, an app, a passkey or a temporary pass.",
    "log-sign-in",
    "sign-in-method-changes",
)
methods.add(
    "changes-methods", "All", "Changes to people's sign-in methods", "What was added, removed or changed, and by whom.",
    words="mfa security info registration audit", also=("mfa",),
)  # fmt: skip
methods.add(
    "changes-methods-added", "Added themselves", "Sign-in methods people added",
    "A new phone or app. Ask, if the person didn't get one.", only={"change": "Added by the person"},
    words="mfa registered authenticator phone",
)  # fmt: skip
methods.add(
    "changes-methods-admin", "Added by an admin", "Sign-in methods an admin added for somebody",
    "Whoever holds that phone can sign in as them.", only={"change": "Added by an admin"}, words="mfa registered",
)  # fmt: skip
methods.add(
    "changes-methods-removed", "Removed", "Sign-in methods taken off accounts",
    "Check the person still has one that works.", only={"change": ["Removed by the person", "Removed by an admin"]},
    words="mfa deleted reset lost phone",
)  # fmt: skip
methods.add(
    "changes-methods-after-reset", "After a reset", "Methods added soon after a password reset",
    "What somebody does who has talked the helpdesk into a reset. Check with the person.",
    only={"stands-out": "Within a day of a password reset"}, words="takeover social engineering suspicious mfa",
)  # fmt: skip
methods.add(
    "changes-methods-swapped", "Swapped", "Methods swapped within an hour",
    "A new phone, or somebody else taking over. Check with the person.",
    only={"stands-out": "One added and one removed within an hour"}, words="takeover replaced suspicious mfa",
)  # fmt: skip
methods.add(
    "changes-methods-pass", "Temporary passes", "Temporary passes that were issued",
    "A pass signs in without any other method until it runs out.", only={"change": "Temporary pass issued"},
    words="tap temporary access pass",
)  # fmt: skip
methods.add(
    "changes-methods-default", "Default changed", "People who changed how they're asked",
    "They get a different prompt from now on.", only={"change": "Default method changed"}, words="default mfa method",
)  # fmt: skip
methods.add(
    "changes-methods-passwordless", "Passwordless added", "Passkeys and other passwordless sign-in set up",
    "How passwordless sign-in is catching on.", only={"change": "Passwordless sign-in added"},
    words="fido2 windows hello passkey phone sign-in",
)  # fmt: skip
methods.add(
    "changes-methods-passwordless-gone", "Passwordless removed", "Passkeys and other passwordless sign-in removed",
    "They may be back to a password.", only={"change": "Passwordless sign-in removed"},
    words="fido2 windows hello passkey phone sign-in deleted",
)  # fmt: skip
methods.add(
    "changes-per-user-mfa", "Per-user MFA", "Per-user MFA switched on or off",
    "The older setting. Conditional Access does this better.", only={"change": "Per-user MFA changed"},
    words="legacy enforced enabled disabled",
)  # fmt: skip
methods.add(
    "changes-mfa-asked-again", "Asked again", "People made to prove MFA on every device again",
    "Remembered devices were forgotten.", only={"change": "Asked for MFA on every device again"},
    words="remembered devices reset",
)  # fmt: skip
methods.add(
    "changes-prompts-reported", "Prompts reported", "People who said a prompt wasn't theirs",
    "Somebody else has their password. Reset it if nobody has.", only={"change": "Reported a prompt"},
    words="fraud suspicious mfa fatigue bombing", also=("risky-people",),
)  # fmt: skip
methods.add(
    "changes-mfa-bypass", "Let past or blocked", "People let past MFA, or blocked from it",
    "A one-time pass round MFA should be rare.", only={"change": "MFA bypass or block"}, words="one-time bypass",
)  # fmt: skip

# -- Admin rights --------------------------------------------------------------------------------

roles = topic("changes-admin").family(
    "Admin role changes", "Who was given an admin role, lost one or switched one on.", "log-roles", "admin-role-changes"
)
roles.add(
    "changes-roles", "All", "Changes to admin roles", "Every role given, taken away or activated, and who did it.",
    words="audit administrator pim history", also=("admins",),
)  # fmt: skip
roles.add(
    "changes-roles-given", "Given", "Who was made an admin, and by whom", "Each should be somebody you agreed to.",
    only={"change": "Given"}, words="assigned granted role administrator who gave admin rights to someone made",
)  # fmt: skip
roles.add(
    "changes-roles-global", "Global admin", "Who was made a Global Administrator",
    "The role that can do everything. Keep it to a few.",
    only={"change": ["Given", "Made eligible"], "role": "Global Administrator"}, words="assigned granted full control",
)  # fmt: skip
roles.add(
    "changes-roles-taken", "Taken away", "Who stopped being an admin", "For showing access was removed, and when.",
    only={"change": "Taken away"}, words="removed role administrator evidence",
)  # fmt: skip
roles.add(
    "changes-roles-eligible", "Who may activate", "Who may switch on an admin role, and what changed",
    "They can become an admin when they need to.",
    only={"change": ["Made eligible", "No longer eligible", "Extension approved", "Extension refused"]},
    words="pim eligible assignment extend renew",
)  # fmt: skip
roles.add(
    "changes-roles-guests", "Guests", "Guests who were given an admin role",
    "Somebody outside the company is an admin.",
    only={"change": ["Given", "Made eligible"], "account-type": "Guest"}, words="external user partner",
    also=("guests",),
)  # fmt: skip
roles.add(
    "changes-roles-apps", "Apps", "Apps that were given an admin role",
    "The app is an admin day and night, with no MFA.",
    only={"change": ["Given", "Made eligible"], "account-type": "App"},
    words="service principal enterprise application",
)  # fmt: skip
roles.add(
    "changes-roles-groups", "Groups", "Groups that were given an admin role",
    "Everybody in the group is an admin, and so is whoever joins later.",
    only={"change": ["Given", "Made eligible"], "account-type": "Group"}, words="role-assignable group",
)  # fmt: skip
roles.add(
    "changes-roles-outside-pim", "Outside PIM", "Admin roles given outside PIM",
    "Given for good, without the approval PIM asks for.", only={"stands-out": "Given outside PIM"},
    words="privileged identity management bypass permanent",
)  # fmt: skip
roles.add(
    "changes-roles-brief", "Less than a day", "Admin roles given and taken away within a day",
    "A quick job, or somebody covering their tracks.", only={"stands-out": "Taken away within a day"},
    words="temporary short suspicious",
)  # fmt: skip
roles.add(
    "changes-roles-activated", "Activated", "Admin roles people switched on",
    "Who became an admin for a while, and when.",
    only={"change": "Activated"}, words="pim activation elevated just in time",
)  # fmt: skip
roles.add(
    "changes-roles-approved", "Approved", "Role activations somebody approved", "Who said yes.",
    only={"change": "Activation approved"}, words="pim approver request",
)  # fmt: skip
roles.add(
    "changes-roles-refused", "Not granted", "Role activations nobody granted",
    "Refused, cancelled, or never answered.",
    only={"change": ["Activation refused", "Activation cancelled", "Activation not answered"]},
    words="pim denied expired request",
)  # fmt: skip
roles.add(
    "changes-roles-failed", "Failed", "Admin role changes that didn't work",
    "Somebody tried and wasn't allowed to. Ask what they were doing.", table="role-changes-that-failed",
    words="denied attempt privilege escalation",
)  # fmt: skip
