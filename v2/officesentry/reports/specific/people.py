"""People and sign-ins: accounts, guests, admins, MFA, groups and how everyone signs in."""

from __future__ import annotations

from .categories import topic

# -- Accounts ------------------------------------------------------------------------------------


everyone = topic("accounts").family(
    "All accounts", "Every account, its licences and manager.", "all-users", "every-account"
)
everyone.add("accounts", "All", "All accounts", "Everyone with an account here, staff and guests.", words="users list")
everyone.add(
    "accounts-staff", "Staff", "Staff accounts", "Every member account, without the guests.",
    only={"type": "Member"}, words="members employees users",
)  # fmt: skip
everyone.add(
    "accounts-blocked", "Blocked", "Accounts blocked from signing in", "Sign-in is off, and the account is kept.",
    only={"sign-in": "Blocked"}, words="disabled users",
)  # fmt: skip
everyone.add(
    "accounts-blocked-licensed", "Blocked, with a licence", "Blocked accounts that still have a licence",
    "A licence somebody else could use, unless it keeps a mailbox.",
    only={"sign-in": "Blocked"}, but={"licences": ""}, words="disabled users waste",
    also=("waste",),
)  # fmt: skip
everyone.add(
    "accounts-no-licence", "No licence", "Staff who can sign in but have no licence",
    "They can sign in, but have no mailbox or Office apps of their own.",
    only={"type": "Member", "sign-in": "Allowed", "licences": ""}, words="unlicensed users",
)  # fmt: skip
everyone.add(
    "accounts-from-ad", "From Active Directory", "Accounts synced from Active Directory",
    "Changes to these are made on your own server, not in Microsoft 365.",
    but={"source": "Cloud"}, only={"type": "Member"}, show=("source",), words="hybrid on-premises entra connect ad",
    also=("directory-sync",),
)  # fmt: skip
everyone.add(
    "accounts-new-month", "New this month", "Accounts created in the last 30 days", "Who was added lately.",
    age={"created": "lt30"}, show=("created",), sort="-created", words="new users recently added joiners",
)  # fmt: skip

details = topic("missing-details").family(
    "Missing details", "Accounts with gaps in what the directory says about them.", "all-users", "every-account"
)
details.add(
    "accounts-no-manager", "No manager", "Staff with no manager set", "Approvals and reviews have nobody to go to.",
    only={"type": "Member", "manager": ""}, show=("manager",), sort="department",
)  # fmt: skip
details.add(
    "accounts-no-department", "No department", "Staff with no department set",
    "Missing from every list or group that goes by department.",
    only={"type": "Member", "department": ""},
)  # fmt: skip
details.add(
    "accounts-no-job-title", "No job title", "Staff with no job title set", "What they do isn't filled in.",
    only={"type": "Member", "job-title": ""}, show=("job-title",), sort="department",
)  # fmt: skip

signed = topic("last-use").family(
    "Last sign-in", "When each account was last used, from the latest list of accounts.", "all-users", "every-account"
)
signed.add(
    "accounts-never-signed-in", "Never", "Accounts that have never been signed in to",
    "Set up, and never used once.", only={"sign-in": "Allowed"}, age={"last-sign-in": "none"},
    show=("created",), sort="created", words="unused users",
)  # fmt: skip
signed.add(
    "accounts-quiet-30", "30 days", "No sign-in for 30 days", "Might be holiday or long leave: ask before you act.",
    only={"sign-in": "Allowed"}, age={"last-sign-in": "gt30"}, sort="last-sign-in", words="inactive users stale",
)  # fmt: skip
signed.add(
    "accounts-quiet-90", "90 days", "No sign-in for 90 days", "Probably not in use. Block it, then free the licence.",
    only={"sign-in": "Allowed"}, age={"last-sign-in": "gt90"}, sort="last-sign-in", words="inactive users stale",
)  # fmt: skip
signed.add(
    "accounts-quiet-180", "6 months", "No sign-in for 6 months", "Not in use by anybody. Agree a date to remove them.",
    only={"sign-in": "Allowed"}, age={"last-sign-in": "gt180"}, sort="last-sign-in", words="inactive stale 180 days",
)  # fmt: skip
signed.add(
    "accounts-quiet-licensed", "90 days, licensed", "Licensed accounts not used for 90 days",
    "Paid for, and nobody signs in.", only={"sign-in": "Allowed"}, but={"licences": ""},
    age={"last-sign-in": "gt90"}, sort="last-sign-in", words="inactive users waste unused licence",
    also=("waste",),
)  # fmt: skip

teams = topic("managers").family("Managers", "Who reports to whom.", "all-users", "managers")
teams.add(
    "managers",
    "All",
    "Managers and their people",
    "Each manager, and who reports to them.",
    words="direct reports span most people largest",
)
teams.add(
    "managers-blocked", "Blocked", "Managers who can't sign in",
    "Their people's requests go to an account nobody reads.", only={"sign-in": "Blocked"}, words="left disabled",
)  # fmt: skip
units = topic("managers").family("Departments", "How many people each department has.", "all-users", "departments")
units.add(
    "departments", "All", "People by department", "Members, licences and gaps for each department.", words="headcount"
)
units.add(
    "departments-missing-managers", "Missing managers", "Departments where people have no manager",
    "Where filling in managers would help most.", least={"no-manager": 1}, sort="-no-manager",
)  # fmt: skip

# -- Joining and leaving -------------------------------------------------------------------------

starters = topic("starters").family(
    "New starters", "Who joined lately, and what they still need.", "new-starters", "new-starters"
)
starters.add(
    "starters", "All", "New starters", "Accounts added lately, and whether they're set up.", words="joiners onboarding"
)
starters.add(
    "starters-not-ready", "Something left to do", "New starters who aren't fully set up",
    "Compared with the people they work with.", only={"status": "Something left to do"}, words="onboarding joiners",
)  # fmt: skip
starters.add(
    "starters-never-signed-in", "Not signed in yet", "New starters who haven't signed in",
    "Did they get their details?", age={"last-sign-in": "none"}, words="onboarding joiners first login",
)  # fmt: skip
starters.add(
    "starters-to-do", "What's missing", "What each new starter still needs", "One line for each thing left to do.",
    table="what-s-left-for-each-person", words="onboarding licence groups mfa",
)  # fmt: skip
leaving = topic("leavers").family(
    "Leavers", "Blocked accounts, and what was left behind on each.", "leavers", "what-s-left-on-each-account"
)
leaving.add(
    "leavers-left-open",
    "Everything",
    "What's still open after people left",
    "Every loose end, one line each.",
    words="offboarding ex-employees",
)
leaving.add(
    "leavers-licences", "Licences", "Leavers who still have a licence", "Remove it once mailbox and files are kept.",
    only={"what": "Licence"}, words="offboarding waste",
    also=("waste",),
)  # fmt: skip
leaving.add(
    "leavers-admin", "Admin roles", "Leavers who still hold an admin role", "A role on an account nobody watches.",
    only={"what": ["Admin role", "Azure role"]}, words="offboarding privileged",
    also=("admins",),
)  # fmt: skip
leaving.add(
    "leavers-groups", "Groups they own", "Groups only a leaver owns", "Give each one another owner.",
    only={"what": ["Group owner", "List owner"]}, words="offboarding ownerless",
    also=("group-owners",),
)  # fmt: skip
leaving.add(
    "leavers-devices", "Devices", "Phones and computers leavers still have", "Get it back, or wipe work data from it.",
    only={"what": ["Device", "Phone"]}, words="offboarding laptop return",
    also=("device-people",),
)  # fmt: skip
leaving.add(
    "leavers-mailbox-access", "Mailbox access", "Leavers with access to other people's mailboxes",
    "Take their access off each mailbox.", only={"what": "Mailbox access"}, words="offboarding full access send as",
    also=("mailbox-access",),
)  # fmt: skip
leaving.add(
    "leavers-files", "Mailbox and OneDrive", "Leavers' mailboxes and OneDrives still to deal with",
    "Hand them over before they're deleted.", only={"what": ["Mailbox", "OneDrive"]}, words="offboarding files",
    also=("onedrive",),
)  # fmt: skip
gone = topic("deleted-accounts").family(
    "Deleted accounts", "Accounts that can still be brought back, and until when.", "deleted-items", "deleted-users"
)
gone.add(
    "deleted-accounts",
    "All",
    "Deleted accounts",
    "Deleted in the last 30 days.",
    sort="days-left",
    words="recycle bin restore recover users",
)
gone.add(
    "deleted-accounts-week", "Last week to restore", "Deleted accounts gone for good within 7 days",
    "Restore now, or lose the mailbox and files.", most={"days-left": 7}, sort="days-left", words="restore recover",
)  # fmt: skip
gone.add(
    "deleted-guests", "Guests", "Deleted guests", "Guests removed in the last 30 days.",
    only={"type": "Guest"}, sort="-deleted-on", words="external restore",
    also=("guests",),
)  # fmt: skip

# -- Guests --------------------------------------------------------------------------------------

visitors = topic("guests").family(
    "Guest accounts", "Everyone from outside with an account here.", "guests", "guest-accounts"
)
visitors.add(
    "guests",
    "All",
    "All guest accounts",
    "Everyone from outside with an account here.",
    words="external users b2b",
    also=("accounts",),
)
visitors.add(
    "guests-never-accepted", "Never accepted", "Guests who never accepted their invitation",
    "Remove the ones nobody is waiting for.", only={"invitation": "Not accepted"}, sort="invited",
    words="external pending unredeemed",
)  # fmt: skip
visitors.add(
    "guests-never-signed-in", "Never signed in", "Guests who have never signed in",
    "Invited, and never used it. Often safe to remove.", age={"last-sign-in": "none"}, sort="invited",
    words="external unused",
)  # fmt: skip
visitors.add(
    "guests-quiet-90", "Not used for 90 days", "Guests who haven't signed in for 90 days",
    "The project may be over. Ask whoever invited them.", age={"last-sign-in": "gt90"}, sort="last-sign-in",
    words="external inactive stale",
)  # fmt: skip
visitors.add(
    "guests-new", "Invited this month", "Guests invited in the last 30 days", "Who was let in lately.",
    age={"invited": "lt30"}, sort="-invited", words="external new recent",
)  # fmt: skip
visitors.add(
    "guests-over-a-year", "Over a year old", "Guests invited over a year ago", "Do they still need to be here?",
    age={"invited": "gt365"}, sort="invited", words="external old review",
)  # fmt: skip
visitors.add(
    "guests-blocked", "Blocked", "Guests blocked from signing in", "Turned off, but never removed.",
    only={"sign-in-allowed": "No"}, words="external disabled",
)  # fmt: skip
guest_access = topic("guest-access").family(
    "What guests can get to", "Teams, groups and roles that guests are in.", "groups", "guests-in-teams-and-groups"
)
guest_access.add(
    "guests-in-groups",
    "Teams and groups",
    "Teams and groups each guest is in",
    "One line for each guest in each group.",
    words="external members access",
    also=("group-members",),
)
guest_access.add(
    "groups-with-guests", "Groups with guests", "Teams and groups that have guests", "Most guests first.",
    table="teams-and-groups", least={"guests": 1}, sort="-guests", words="external members",
    also=("groups", "team-people"),
)  # fmt: skip
guest_access.add(
    "public-groups-with-guests", "Public, with guests", "Public teams and groups that have guests",
    "Everything in them is open to all staff and these guests.", table="teams-and-groups",
    only={"visibility": "Public"}, least={"guests": 1}, words="external members",
    also=("groups", "teams"),
)  # fmt: skip
rules = topic("guest-rules").family(
    "Rules for guests",
    "Who can invite guests, and what other companies are trusted with.",
    "guests",
    "external-access-settings",
)
rules.add(
    "guest-settings",
    "Settings",
    "Settings for guests and sharing",
    "What your settings let people from outside do.",
    words="invite policy external collaboration",
)

# -- MFA -----------------------------------------------------------------------------------------

gaps = topic("mfa").family(
    "MFA gaps", "Accounts a stolen password would be enough for, or nearly.", "mfa", "accounts-with-a-gap"
)
gaps.add(
    "mfa-gaps",
    "All",
    "Accounts with an MFA gap",
    "Not set up, not required, or neither.",
    words="2fa two-step multi-factor without",
)
gaps.add(
    "mfa-none", "No MFA at all", "Accounts with no MFA at all", "Not set up and not required: the password is enough.",
    only={"gap": "No MFA"}, words="2fa two-step without unprotected",
)  # fmt: skip
gaps.add(
    "mfa-not-set-up", "Required, not set up", "People who still have to set up MFA",
    "They'll be asked next time. Until then a stolen password could set it up for them.",
    only={"gap": "Required, not set up"}, words="2fa unregistered registration",
)  # fmt: skip
gaps.add(
    "mfa-not-required", "Set up, not required", "People with MFA who are never asked for it",
    "It's set up, but nothing makes them use it.", only={"gap": "Set up, not required"},
    words="2fa enforced enforcement",
)  # fmt: skip
gaps.add(
    "mfa-admins-gap", "Admins", "Admins with an MFA gap", "Fix these first.", but={"admin-roles": ""},
    words="2fa privileged administrators without",
    also=("admins",),
)  # fmt: skip
gaps.add(
    "mfa-excluded", "Left out of a policy", "Accounts left out of an MFA policy", "Somebody chose to exempt these.",
    but={"excluded-from": ""}, words="2fa excluded exemption exception",
)  # fmt: skip
gaps.add(
    "mfa-protected",
    "Protected",
    "Accounts protected by MFA",
    "Set up and required.",
    table="protected-accounts",
    words="2fa enabled",
)
methods = topic("sign-in-methods").family(
    "Sign-in methods", "What each person proves it's them with.", "auth-methods", "sign-in-methods-by-person"
)
methods.add(
    "methods",
    "All",
    "Sign-in methods for each person",
    "Every method they have, and the strongest.",
    words="authenticator passkey sms fido windows hello",
)
methods.add(
    "methods-none", "None", "People with no second sign-in method", "Only a password.",
    only={"strongest-method": "None"}, words="mfa unregistered",
)  # fmt: skip
methods.add(
    "methods-phone-only", "Text or call only", "People who only use texts or calls",
    "The weakest second step. Move them to the Authenticator app.",
    only={"strongest-method": "Phone (SMS or voice call)"},
    words="sms voice phone mfa weak",
)  # fmt: skip
methods.add(
    "methods-phishing-resistant", "Phishing-resistant", "People with a phishing-resistant method",
    "A fake sign-in page can't use it.", only={"strongest-method": "Phishing-resistant"},
    words="passkey fido2 security key windows hello strong",
)  # fmt: skip
methods.add(
    "methods-admins-weak", "Admins without one", "Admins without a phishing-resistant method",
    "Give each a passkey or a security key.", only={"admin": "Yes"}, but={"strongest-method": "Phishing-resistant"},
    words="privileged weak fido2 passkey",
    also=("admins",),
)  # fmt: skip
methods.add(
    "methods-no-reset", "Can't reset password", "People who can't reset their own password",
    "They call you when they forget it.", only={"self-service-reset": "No"}, words="sspr self-service helpdesk",
)  # fmt: skip
methods.add(
    "codes-ending", "Losing codes", "People losing text and voice codes", "What they use stops working on this date.",
    table="text-and-voice-codes-ending", words="sms retirement phone",
)  # fmt: skip

# -- Passwords -----------------------------------------------------------------------------------

age = topic("passwords").family("Password age", "When each password was last changed.", "auth-methods", "password-age")
age.add(
    "password-age",
    "All",
    "Password age for each account",
    "Oldest first.",
    sort="password-last-changed",
    words="last changed",
)
age.add(
    "password-year-old", "Over a year", "Passwords not changed for over a year", "Fine with MFA, a risk without.",
    age={"password-last-changed": "gt365"}, sort="password-last-changed", words="old stale",
)  # fmt: skip
age.add(
    "password-old-no-mfa", "Old, no MFA", "Old passwords with no MFA behind them",
    "If one leaked, it still works.", age={"password-last-changed": "gt365"}, only={"mfa-set-up": "No"},
    sort="password-last-changed", words="stale leaked risk",
)  # fmt: skip
age.add(
    "password-changed-lately", "Changed lately", "Passwords changed in the last 30 days", "Newest first.",
    age={"password-last-changed": "lt30"}, sort="-password-last-changed", words="reset recent",
)  # fmt: skip
age.add(
    "password-never-expires", "Never expires", "Accounts whose password never expires",
    "What Microsoft recommends, as long as MFA is on.", only={"never-expires": "Yes"}, words="expiry policy",
)  # fmt: skip
age.add(
    "password-policy",
    "Policy",
    "Password expiry for each domain",
    "How long a password lasts.",
    table="password-expiry-policy",
    words="expire policy",
)

# -- Admins --------------------------------------------------------------------------------------

holders = topic("admins").family(
    "Admin role holders", "Who can change things, and how well each is protected.", "admins", "privileged-role-holders"
)
holders.add(
    "admins",
    "All",
    "Everyone with a powerful admin role",
    "People, apps and groups.",
    words="privileged administrators roles",
)
holders.add(
    "admins-global", "Global admins", "Global administrators", "They can do anything. Microsoft says fewer than five.",
    has={"roles": "Global Administrator"}, words="privileged owner ga",
)  # fmt: skip
holders.add(
    "admins-standing", "Always on", "Admins whose role is always on", "Not switched on only when it's needed.",
    only={"how-assigned": "Permanent"}, words="permanent standing pim eligible",
)  # fmt: skip
holders.add(
    "admins-eligible", "Switch it on", "Admins who switch their role on when they need it", "Eligible in PIM.",
    only={"how-assigned": "Eligible (PIM)"}, words="just in time privileged identity management",
)  # fmt: skip
holders.add(
    "admins-no-mfa", "No MFA", "Admins with no MFA set up", "The first thing to fix.",
    only={"mfa-set-up": "No"}, words="2fa without unprotected",
    also=("mfa",),
)  # fmt: skip
holders.add(
    "admins-guests", "Guests", "Guests with an admin role", "Somebody from outside can change things here.",
    only={"kind": "Guest"}, words="external privileged",
    also=("guest-access",),
)  # fmt: skip
holders.add(
    "admins-apps", "Apps", "Apps with an admin role", "A leaked secret would be enough, with no MFA.",
    only={"kind": "App"}, words="service principal privileged",
    also=("app-access",),
)  # fmt: skip
holders.add(
    "admins-groups", "Groups", "Groups that hold an admin role", "Whoever owns the group decides who is an admin.",
    only={"kind": "Group"}, words="role-assignable privileged",
)  # fmt: skip
holders.add(
    "admins-quiet", "Not used lately", "Admins who haven't signed in for 90 days",
    "Take the role off, or the account away.",
    age={"last-sign-in": "gt90"}, sort="last-sign-in", words="inactive stale privileged",
)  # fmt: skip
holders.add(
    "admins-other-roles",
    "Smaller roles",
    "People with a less powerful admin role",
    "Readers and limited roles.",
    table="other-roles",
    words="reader",
)
emergency = topic("emergency-accounts").family(
    "Emergency accounts", "The accounts kept for when nobody else can sign in.", "admins", "break-glass-accounts"
)
emergency.add(
    "break-glass",
    "All",
    "Emergency access accounts",
    "Which accounts look like one, and what's wrong with each.",
    words="break glass breakglass",
)
routes = topic("ways-to-admin").family(
    "Ways to become an admin",
    "Who could give themselves admin rights without holding them.",
    "routes-to-admin",
    "who-could-end-up-with-admin-rights",
)
routes.add(
    "admin-routes",
    "People",
    "People who could make themselves an admin",
    "Through a group or an app they control.",
    words="escalation attack path privilege",
)
routes.add(
    "admin-routes-apps",
    "Apps",
    "Apps that could hand out admin rights",
    "And who looks after each one.",
    table="apps-that-could-hand-out-admin-rights",
    words="escalation service principal",
)
scoped = topic("limited-admins").family(
    "Limited admins", "Admins of one part of the company or of devices.", "admin-units", "scoped-admins"
)
scoped.add(
    "admins-of-units",
    "All",
    "Admins of one part of the company",
    "What they look after, and which role.",
    words="administrative units scoped delegated",
)

# -- Groups --------------------------------------------------------------------------------------

every = topic("groups").family("All groups", "Every group of every kind.", "group-structure", "every-group")
every.add("groups", "All", "All groups", "Security, Microsoft 365, mail-enabled and lists.", words="list")
every.add(
    "groups-security",
    "Security",
    "Security groups",
    "Used to give access.",
    only={"kind": "Security group"},
    words="access permissions",
)
every.add(
    "groups-m365",
    "Microsoft 365",
    "Microsoft 365 groups",
    "With a shared mailbox and files.",
    only={"kind": ["Microsoft 365 group", "Team"]},
    words="unified office 365",
)
every.add(
    "groups-dynamic",
    "Kept by a rule",
    "Groups that fill themselves by a rule",
    "Nobody adds people by hand.",
    only={"membership": "Dynamic"},
    words="dynamic membership automatic",
)
every.add(
    "groups-synced",
    "From Active Directory",
    "Groups synced from Active Directory",
    "Changed on your own server.",
    only={"membership": "Synced from AD"},
    words="on-premises hybrid ad",
    also=("directory-sync",),
)
every.add(
    "groups-empty",
    "Empty",
    "Groups with nobody in them",
    "Usually safe to remove.",
    table="empty-groups",
    words="no members unused",
)
every.add(
    "groups-new",
    "New this month",
    "Groups created in the last 30 days",
    "Newest first.",
    age={"created": "lt30"},
    sort="-created",
    words="recent",
)
every.add(
    "groups-largest",
    "Largest",
    "The largest groups",
    "Most members first.",
    sort="-members",
    top=25,
    words="biggest members",
)
owners = topic("group-owners").family(
    "Group owners", "Teams and groups with too few owners, or the wrong ones.", "groups", "needs-attention",
    also=("team-people",),
)  # fmt: skip
owners.add(
    "groups-owner-problems",
    "All",
    "Teams and groups with an owner problem",
    "No owner, one owner, or one who has left.",
    words="ownerless orphaned",
)
owners.add(
    "groups-no-owner",
    "No owner",
    "Teams and groups with no owner",
    "Nobody to ask, and nobody to approve.",
    only={"problem": "No owner"},
    words="ownerless orphaned",
)
owners.add(
    "groups-one-owner",
    "One owner",
    "Teams and groups with only one owner",
    "One leaver away from having none.",
    only={"problem": "Single owner"},
    words="single",
)
owners.add(
    "groups-owner-left",
    "Owner has left",
    "Teams and groups whose owners have all left",
    "It looks owned, but nobody is there.",
    has={"problem": "disabled"},
    words="blocked owners leavers ownerless",
    also=("leavers",),
)
owners.add(
    "groups-public",
    "Public",
    "Public teams and groups",
    "Any member of staff can open what's in them.",
    table="teams-and-groups",
    only={"visibility": "Public"},
    also=("teams",),
    words="visibility open",
)
members = topic("group-members").family("Group members", "Who is in what.", "group-membership", "every-membership")
members.add(
    "memberships",
    "All",
    "Everyone in every team and group",
    "One line for each person in each group.",
    words="members membership access",
)
members.add(
    "memberships-owners",
    "Owners",
    "Who owns each team and group",
    "One line for each owner.",
    only={"owner": "Yes"},
    words="ownership",
)
members.add(
    "memberships-blocked",
    "Blocked accounts",
    "Blocked accounts still in teams and groups",
    "Tidy up after leavers.",
    only={"account-status": "Disabled"},
    also=("team-people",),
    words="disabled leavers",
)
members.add(
    "people-in-no-group",
    "In no group",
    "People in no team or group",
    "May be missing what their team shares.",
    table="by-person",
    only={"type": "Member", "account-status": "Enabled"},
    most={"teams-and-groups": 0},
    words="without membership",
)
members.add(
    "people-most-groups",
    "In the most groups",
    "People in the most teams and groups",
    "Access piles up as people move around.",
    table="by-person",
    sort="-teams-and-groups",
    top=25,
    words="membership access creep",
)
nested = topic("special-groups").family(
    "Special groups", "Groups that work differently from the rest.", "group-structure", "groups-inside-groups"
)
nested.add(
    "groups-nested",
    "Inside each other",
    "Groups inside other groups",
    "People get access in ways that are hard to see.",
    words="nested",
)
nested.add(
    "groups-expiring-soon",
    "Expiring soon",
    "Teams and groups that expire soon",
    "Deleted on this date unless somebody renews them.",
    table="expiring-soon",
    sort="days-left",
    words="expiration renew",
)
nested.add(
    "groups-give-admin",
    "Give admin rights",
    "Groups that can hold an admin role",
    "Adding somebody can make them an admin.",
    table="role-assignable-groups",
    words="role-assignable privileged",
    also=("ways-to-admin",),
)
nested.add(
    "groups-rule-stopped",
    "Rule has stopped",
    "Groups whose rule has stopped",
    "People aren't added or removed any more.",
    table="dynamic-groups",
    but={"processing": "Running"},
    words="dynamic paused broken",
)

# -- Sign-ins ------------------------------------------------------------------------------------

active = topic("sign-ins").family(
    "Sign-ins by person", "How each account signed in over the last week.", "sign-ins", "every-account"
)
active.add(
    "signins", "All", "Sign-ins for each account", "Successes, failures, places and apps.", words="login activity"
)
active.add(
    "signins-failures",
    "Repeated failures",
    "Accounts with repeated failed sign-ins",
    "Somebody may be guessing the password.",
    table="accounts-with-repeated-failures",
    words="login failed brute force",
)
active.add(
    "signins-locked-out",
    "Locked out",
    "Accounts that were locked out",
    "Too many wrong passwords.",
    table="accounts-with-repeated-failures",
    least={"locked-out": 1},
    words="login lockout smart",
)
active.add(
    "signins-no-mfa",
    "Without MFA",
    "People who signed in without MFA",
    "Only a password was asked for.",
    table="successful-sign-ins-without-mfa",
    words="login single factor 2fa",
)
active.add(
    "signins-never-mfa",
    "Never with MFA",
    "People who never used MFA to sign in",
    "Not once in the last week.",
    table="successful-sign-ins-without-mfa",
    most={"with-mfa": 0},
    words="login single factor 2fa",
)
places = topic("places").family(
    "Where people sign in from", "Countries and addresses.", "sign-ins", "sign-ins-by-country"
)
places.add(
    "signins-countries",
    "By country",
    "Sign-ins by country",
    "How many worked, and how many failed.",
    words="login location geography",
)
places.add(
    "signins-unusual",
    "Unusual countries",
    "Sign-ins from a country that's unusual here",
    "Travelling, or somebody else?",
    table="successful-sign-ins-from-unusual-countries",
    words="login location abroad foreign travel",
)
places.add(
    "signins-first-time",
    "First time there",
    "People signing in from a country for the first time",
    "Nothing from there before.",
    table="successful-sign-ins-from-unusual-countries",
    has={"seen-before": "First time"},
    words="login location new travel",
)
places.add(
    "signins-addresses",
    "Failing addresses",
    "Addresses with many failed sign-ins",
    "One address trying many accounts is an attack.",
    table="addresses-with-many-failures",
    sort="-accounts-tried",
    words="login ip password spray attack",
)
places.add(
    "signins-addresses-in",
    "Failed, then got in",
    "Failing addresses that also got in",
    "Check these accounts today.",
    table="addresses-with-many-failures",
    least={"successful-sign-ins-from-here": 1},
    sort="-failed-sign-ins",
    words="login ip breach compromised attack",
)
apps = topic("signed-in-to").family(
    "What people sign in to", "Apps, and why sign-ins fail.", "sign-ins", "sign-ins-by-app"
)
apps.add(
    "signins-apps",
    "By app",
    "Sign-ins by app",
    "Which apps are used, and how many sign-ins fail.",
    words="login application",
)
apps.add(
    "signins-reasons",
    "Why they fail",
    "Why sign-ins fail",
    "The reasons, most common first.",
    table="failure-reasons",
    sort="-sign-ins",
    words="login error codes",
)
risk = topic("risky-people").family(
    "Risky people and sign-ins",
    "What Microsoft thinks may not be the real person.",
    "risky-users",
    "at-risk-now",
    also=("sign-ins",),
)
risk.add(
    "risky-people",
    "People at risk",
    "People Microsoft marks as at risk",
    "Check each one with the person.",
    words="risk identity protection compromised",
)
risk.add(
    "risky-people-high",
    "High risk",
    "People at high risk",
    "Reset the password and sign them out everywhere.",
    only={"risk-level": "High"},
    words="identity protection compromised",
)
risk.add(
    "risky-people-resolved",
    "Dealt with",
    "Risky people already dealt with",
    "And how each ended.",
    table="recently-resolved",
    words="identity protection remediated dismissed",
)

# -- Conditional Access --------------------------------------------------------------------------

policies = topic("conditional-access").family(
    "Policies", "Every policy, whether it's on, and what it asks for.", "conditional-access", "policies"
)
policies.add(
    "ca-policies", "All", "All Conditional Access policies", "Who each applies to and what it needs.", words="ca rules"
)
policies.add(
    "ca-policies-on",
    "On",
    "Policies that are on",
    "What's really enforced.",
    only={"state": "On"},
    words="ca enabled enforced",
)
policies.add(
    "ca-policies-report-only",
    "Report-only",
    "Policies in report-only",
    "They watch, and stop nothing.",
    only={"state": "Report-only"},
    words="ca test audit",
)
policies.add(
    "ca-policies-exclusions",
    "With exceptions",
    "Policies that leave somebody out",
    "Each exception is a way round.",
    but={"except": ""},
    words="ca excluded exemption",
)
policies.add(
    "ca-policies-block",
    "Blocking",
    "Policies that block sign-ins",
    "And from where.",
    only={"requires": "Block"},
    words="ca deny",
)
policies.add(
    "ca-policies-mfa",
    "Asking for MFA",
    "Policies that ask for MFA",
    "And who they cover.",
    only={"requires": "MFA"},
    words="ca 2fa require",
)
covered = topic("conditional-access").family(
    "Who is covered", "Which accounts no policy protects.", "conditional-access", "coverage-by-account"
)
covered.add(
    "ca-coverage", "All", "What covers each account", "The policies that ask each one for MFA.", words="ca coverage"
)
covered.add(
    "ca-uncovered",
    "Nothing asks for MFA",
    "Accounts no policy asks for MFA",
    "Nothing makes them prove it's them.",
    only={"mfa-required-by": "Nothing"},
    words="ca coverage gap unprotected covered conditional access policy",
)
covered.add(
    "ca-excluded",
    "Left out",
    "Accounts left out of a policy",
    "And which one.",
    but={"excluded-from": ""},
    words="ca excluded exemption exception",
)
covered.add(
    "ca-old-ways",
    "Older sign-ins open",
    "Accounts where older sign-ins aren't blocked",
    "Those skip MFA.",
    only={"legacy-sign-in-blocked": "No"},
    words="ca legacy authentication basic auth",
    also=("older-sign-ins",),
)
effect = topic("conditional-access").family(
    "What policies do in practice",
    "What they stopped, and what they would stop.",
    "ca-in-practice",
    "what-the-other-policies-did",
)
effect.add(
    "ca-effect",
    "What they did",
    "What each policy did lately",
    "Stopped, asked for more, or nothing.",
    words="ca impact result",
)
effect.add(
    "ca-stopped",
    "Who was stopped",
    "People a policy stopped",
    "Blocked by a rule, not by a wrong password.",
    table="who-was-stopped",
    words="ca blocked denied",
)
effect.add(
    "ca-would-stop",
    "Who would be",
    "People a report-only policy would stop",
    "Talk to them before you switch it on.",
    table="who-would-be-stopped",
    words="ca impact report-only",
)
