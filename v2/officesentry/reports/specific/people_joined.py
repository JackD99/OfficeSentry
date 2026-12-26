"""The entries about admin rights and signing in that go further than ``people.py``: everybody with admin rights once
each, each admin role, MFA by department, and what policies, places and sync are set to. The rows no detail report has
are in ``people_tables.py``.
"""

from __future__ import annotations

from . import people  # noqa: F401  (so its families come first in each topic)
from .categories import topic

# -- Admin rights ----------------------------------------------------------------------------------

person = topic("admins").family(
    "Every admin, once each", "All the rights each person has, wherever they got them.", "admin-people",
    "everybody-with-admin-rights",
)  # fmt: skip
person.add(
    "admin-people", "All", "Everybody with admin rights, once each", "In Entra ID, Exchange and Intune together.",
    words="administrators list privileged roles holders",
)  # fmt: skip
person.add(
    "admin-people-most-roles", "Four roles or more", "People with four admin roles or more",
    "Roles pile up. Keep the ones they use.", least={"roles-held": 4}, sort="-roles-held",
    words="too many excessive privileged",
)  # fmt: skip
person.add(
    "admin-people-hidden", "Not in Entra ID", "Admins you won't find in Entra ID",
    "Their rights are only in Exchange or Intune, where few people look.", 
    but={"admin-in": ["Entra ID", "One part of the company"]},
    words="hidden exchange intune rbac role groups", also=("ways-to-admin",),
)  # fmt: skip
person.add(
    "admin-people-phishable", "Can be phished", "Admins a fake sign-in page could catch",
    "They have MFA, but not a passkey, a security key or Windows Hello.",
    only={"mfa-set-up": "Yes", "phishing-resistant": "No", "sign-in": "Allowed"}, show=("phishing-resistant",),
    words="phishing resistant fido2 passkey authenticator weak", also=("sign-in-methods",),
)  # fmt: skip
person.add(
    "admin-people-blocked", "Blocked", "Blocked accounts that still have admin rights",
    "Take the rights off, so nobody gets them back by unblocking the account.", only={"sign-in": "Blocked"},
    words="disabled leavers", also=("leavers",),
)  # fmt: skip
person.add(
    "admin-people-new", "New accounts", "Admins whose account is under 30 days old",
    "Attackers make accounts like this. Did you expect each one?", age={"created": "lt30"}, show=("created",),
    sort="-created", words="recent created suspicious",
)  # fmt: skip

role = topic("admins").family(
    "Admin roles", "Each role, and how many hold it.", "admin-roles-held", "admin-roles-in-use",
)  # fmt: skip
role.add(
    "admin-roles", "All", "Every admin role somebody holds", "How many people, apps and groups have each.",
    words="directory roles assignments count",
)  # fmt: skip
role.add(
    "admin-roles-unprotected", "Without MFA", "Powerful roles held by somebody with no MFA",
    "One stolen password gives all of it away.", only={"powerful": "Yes"}, least={"no-mfa": 1}, sort="-no-mfa",
    words="unprotected 2fa privileged",
)  # fmt: skip
role.add(
    "admin-roles-outside", "Held from outside", "Admin roles held by people from outside",
    "Which roles, and how many hold them.", least={"from-outside": 1}, words="guests external",
    also=("guest-access",),
)  # fmt: skip
role.add(
    "admin-roles-always-on", "Always on", "Powerful roles that are always on",
    "With Entra ID P2, people can switch these on when they need them.", only={"powerful": "Yes"},
    least={"always-on": 1}, sort="-always-on", words="permanent standing pim eligible just in time",
    also=("temporary-admin",),
)  # fmt: skip

exchange = topic("admins").family(
    "Exchange's own admins", "People added to an admin group inside Exchange.", "admins", "exchange-s-own-admin-groups",
)  # fmt: skip
exchange.add(
    "exchange-admins", "All", "People in Exchange's own admin groups", "And what each group lets them do.",
    words="role groups organization management recipient management rbac",
)  # fmt: skip
exchange.add(
    "exchange-admins-search", "Can search mail", "People who can search everybody's mail",
    "They can read any mailbox. Keep this to who needs it.", only={"group": "Discovery Management"},
    words="discovery management ediscovery read all mailboxes privacy", also=("mailbox-access",),
)  # fmt: skip
exchange.add(
    "exchange-admins-no-mfa", "No MFA", "Exchange admins with no MFA set up",
    "Their mail rights are one stolen password away.", only={"mfa-set-up": "No"}, words="unprotected 2fa",
    also=("mfa",),
)  # fmt: skip

intune = topic("intune-admins").family(
    "Who can manage devices", "People who can lock, wipe or change devices.", "intune-admins",
    "people-who-can-manage-devices",
)  # fmt: skip
intune.add(
    "intune-admins", "All", "Everybody who can manage devices", "Through Intune's own roles, or Entra ID.",
    words="endpoint administrators wipe rbac",
)  # fmt: skip
intune.add(
    "intune-admins-own-roles", "Intune's own roles", "People with one of Intune's own roles",
    "These don't show with the other admin roles.", only={"from": "Intune"}, words="help desk operator custom rbac",
)  # fmt: skip
intune.add(
    "intune-admins-no-mfa", "No MFA", "People who can wipe devices and have no MFA",
    "A stolen password could wipe every computer.", only={"mfa-set-up": "No"}, words="unprotected 2fa",
    also=("mfa",),
)  # fmt: skip
intune.add(
    "intune-roles", "Roles in use", "Intune roles in use", "Each role, who holds it and which devices it covers.",
    table="intune-roles-in-use", words="custom built-in scope groups",
)  # fmt: skip

units = topic("limited-admins").family(
    "Parts of the company", "Units with admins of their own.", "admin-units", "every-unit",
)  # fmt: skip
units.add(
    "admin-units", "All", "Parts of the company with their own admins", "Who and what is in each, and who runs it.",
    words="administrative units au branch region",
)  # fmt: skip
units.add(
    "admin-units-no-admin", "No admin", "Parts of the company nobody runs",
    "The unit is set up, but no admin was given to it.", only={"scoped-admins": "0"},
    words="administrative units empty unused",
)  # fmt: skip
units.add(
    "admin-units-members", "Members", "Who is in each part of the company", "People and groups in each unit.",
    table="members", words="administrative units users groups",
)  # fmt: skip

# -- Users -----------------------------------------------------------------------------------------

first = topic("accounts").family(
    "People to look at first", "Everything that stands out about each person, together.", "people-first",
    "who-to-look-at", also=("risky-people",),
)  # fmt: skip
first.add(
    "people-first", "All", "People to look at first", "And why, worst first.",
    words="priority risk watch list suspicious",
)  # fmt: skip
first.add(
    "people-first-wrong-now", "Looks wrong now", "People with something that looks wrong now",
    "Look at these today. Their mail or account may be in somebody else's hands.",
    only={"why-first": "Something looks wrong now"}, words="compromised hacked breach urgent",
)  # fmt: skip

parts = topic("managers").family(
    "People by department and more", "Staff who can sign in, split the way you choose.", "people-by-group",
    "people-by-department-and-more",
)  # fmt: skip
parts.add(
    "people-by-office", "People", "People by office, job title, company or country",
    "Pick what to split by in the filter.", only={"group-by": "Office"}, hide=("no-mfa", "share-with-mfa", "with-mfa"),
    words="headcount location site branch role position subsidiary region city",
)  # fmt: skip
parts.add(
    "mfa-by-department", "MFA", "MFA by department", "How many in each have set it up.",
    only={"group-by": "Department"}, sort="share-with-mfa", hide=("not-signed-in-for-90-days",),
    words="coverage percentage rollout 2fa team", also=("mfa",),
)  # fmt: skip
parts.add(
    "mfa-by-office", "MFA by office", "Offices where people still need MFA",
    "Where to go to help people set it up.", only={"group-by": "Office"}, least={"no-mfa": 1}, sort="-no-mfa",
    hide=("not-signed-in-for-90-days",), words="coverage rollout 2fa site branch location", also=("mfa",),
)  # fmt: skip
parts.add(
    "quiet-by-department", "Not signing in", "Departments where people have stopped signing in",
    "People there who can sign in and haven't for 90 days.", only={"group-by": "Department"},
    least={"not-signed-in-for-90-days": 1}, sort="-not-signed-in-for-90-days",
    hide=("no-mfa", "share-with-mfa", "with-mfa"), words="inactive stale unused team", also=("last-use",),
)  # fmt: skip

people_gone = topic("leavers").family(
    "Leavers, once each", "One line for each person who left.", "leavers", "still-open",
)  # fmt: skip
people_gone.add(
    "leavers-people", "Still open", "Leavers with something still open", "What's left on each, and what it costs.",
    words="offboarding disabled checklist",
)  # fmt: skip
people_gone.add(
    "leavers-done", "All done", "Leavers with nothing left open", "Proof that each was dealt with.",
    table="nothing-left-open", words="offboarding complete finished",
)  # fmt: skip

# -- Signing in ------------------------------------------------------------------------------------

asked = topic("mfa").family(
    "How MFA is asked for", "What makes people use it.", "mfa", "how-mfa-is-required",
)  # fmt: skip
asked.add(
    "mfa-how", "All", "How MFA is required here", "Security defaults, policies, or person by person.",
    words="security defaults per user conditional access enforced",
)  # fmt: skip
asked.add(
    "mfa-guests", "Guests", "What asks each guest for MFA", "And any policy that leaves them out.", table="guests",
    words="external b2b", also=("guest-rules",),
)  # fmt: skip
asked.add(
    "mfa-guests-none", "Guests, never asked", "Guests who are never asked for MFA",
    "You can't see how well they look after their password.", table="guests", only={"required-by": "Nothing"},
    words="external b2b unprotected", also=("guest-rules",),
)  # fmt: skip

kinds = topic("sign-in-methods").family(
    "Methods in use", "How strong they are, and which are allowed.", "auth-methods", "strongest-method",
)  # fmt: skip
kinds.add(
    "methods-strength", "How strong", "How strong people's sign-in is", "People by the best method they have.",
    words="phishing resistant passkey authenticator sms summary",
)  # fmt: skip
kinds.add(
    "methods-in-use", "Each method", "How many people use each sign-in method", "Passkeys, apps, texts and more.",
    table="methods-registered", words="authenticator fido2 windows hello sms registered count",
)  # fmt: skip
kinds.add(
    "methods-allowed", "What's allowed", "Which sign-in methods are switched on", "Beside what's recommended.",
    table="sign-in-methods-policy", words="authentication methods policy settings",
)  # fmt: skip
kinds.add(
    "methods-to-change", "To change", "Sign-in method settings to change", "Where yours aren't as recommended.",
    table="sign-in-methods-policy", but={"flag": "none"}, words="authentication methods policy recommended",
)  # fmt: skip

sessions = topic("conditional-access").family(
    "How long sign-ins last", "Policies that make people sign in again.", "ca-sessions", "session-controls",
)  # fmt: skip
sessions.add(
    "ca-sessions", "All", "How long sign-ins last in each policy", "How often people are asked again, and where.",
    words="session controls sign-in frequency persistent browser",
)  # fmt: skip
sessions.add(
    "ca-sessions-stay", "Stays signed in", "Policies that keep browsers signed in",
    "Fine on a company computer, not on a shared one.", only={"persistent-browser": "Always"},
    words="persistent browser session remember",
)  # fmt: skip
sessions.add(
    "ca-sessions-none", "No limit set", "Policies that don't limit how long a sign-in lasts",
    "People who keep using it may never be asked again.", table="policies-without-session-controls",
    words="session controls sign-in frequency missing",
)  # fmt: skip

moves = topic("conditional-access").family(
    "Policy history", "What was in a policy, before and after.", "ca-history", "policy-changes",
)  # fmt: skip
moves.add(
    "ca-history", "All", "What changed in each policy, before and after", "Seen by comparing one night with the next.",
    words="conditional access history difference compare modified",
)  # fmt: skip

trial = topic("conditional-access").family(
    "Policies being tried out", "What would happen if you switched them on.", "ca-in-practice", "report-only-policies",
)  # fmt: skip
trial.add(
    "ca-trial", "All", "What report-only policies would do", "Who they'd stop, and who they'd ask for more.",
    words="report only pilot test impact switch on",
)  # fmt: skip
trial.add(
    "ca-trial-ready", "Safe to switch on", "Policies you could switch on today", "Nobody would notice.",
    only={"if-switched-on": "Nobody would notice"}, words="report only ready enable enforce",
)  # fmt: skip
trial.add(
    "ca-trial-people", "Who'd be asked", "People a policy would ask for more", "Tell them before you switch it on.",
    table="who-would-be-asked-for-more", words="report only impact mfa prompt",
)  # fmt: skip

needed = topic("conditional-access").family(
    "Devices people must use", "Who can only sign in on a managed device.", "conditional-access", "device-requirements",
    also=("compliance",),
)  # fmt: skip
needed.add(
    "ca-device-needed", "All", "Accounts that need a managed device", "And the policy that asks for it.",
    words="compliant hybrid joined require device",
)  # fmt: skip

named = topic("places").family(
    "Places you've named", "Offices and countries your policies know about.", "trusted-access", "named-locations",
    also=("conditional-access",),
)  # fmt: skip
named.add(
    "named-places", "All", "Every named place", "Its addresses or countries, and the policies that use it.",
    words="named locations trusted ip ranges countries offices",
)  # fmt: skip
named.add(
    "named-places-trusted", "Trusted", "Places you trust", "People may skip MFA there. Check each is still yours.",
    only={"trusted": "Yes"}, words="named locations trusted ips office vpn",
)  # fmt: skip
named.add(
    "named-places-unused", "Not used", "Named places no policy uses", "Left over, or a policy forgot them.",
    only={"used-by": "Not used"}, words="named locations unused",
)  # fmt: skip
named.add(
    "named-places-old", "Not changed in a year", "Named places not changed for a year",
    "Offices move, and addresses get passed on.", age={"last-changed": "gt365"}, sort="last-changed",
    words="named locations stale ip outdated",
)  # fmt: skip

unmanaged = topic("signed-in-to").family(
    "Sign-ins from unmanaged devices", "People working from devices nobody looks after.", "sign-ins",
    "sign-ins-from-unmanaged-devices", also=("device-people",),
)  # fmt: skip
unmanaged.add(
    "signins-unmanaged", "All", "People signing in from unmanaged devices", "How often, and to which apps.",
    words="byod personal unregistered non-compliant",
)  # fmt: skip
unmanaged.add(
    "signins-unmanaged-only", "Never on a managed one", "People who never use a managed device",
    "Do they have a company computer at all?", most={"on-managed-devices": 0},
    words="byod personal unregistered contractor",
)  # fmt: skip

synced = topic("directory-sync").family(
    "Directory sync", "Whether accounts come from your own server.", "hybrid", "sync-status",
)  # fmt: skip
synced.add(
    "sync-status", "Is it working", "Whether directory sync is on and working", "And when it last ran.",
    words="azure ad connect entra connect cloud sync status last run password hash",
)  # fmt: skip
synced.add(
    "sync-accounts", "Where accounts live", "How many accounts come from Active Directory",
    "Staff and guests, from your server or only in the cloud.", table="accounts-by-source",
    words="on-premises hybrid cloud only count",
)  # fmt: skip

unused = topic("groups").family(
    "Unused groups", "Groups nobody has used for a while.", "groups", "unused-microsoft-365-groups",
)  # fmt: skip
unused.add(
    "groups-unused", "All", "Microsoft 365 groups with no activity",
    "No email, files or messages. Ask the owner before you delete one.", words="inactive stale 90 days",
)  # fmt: skip
unused.add(
    "groups-unused-no-owner", "No owner either", "Unused groups with no owner", "Nobody uses it and nobody would mind.",
    only={"owners": "None"}, words="inactive ownerless orphaned",
)  # fmt: skip
unused.add(
    "groups-unused-public", "Public", "Unused groups that all staff can open", "Old files anybody here can still read.",
    only={"visibility": "Public"}, words="inactive open visibility",
)  # fmt: skip
rules = topic("groups").family("Rules for groups", "Who may make them, and more.", "groups", "settings")
rules.add(
    "groups-settings", "All", "Settings for all groups", "Who can make them, and what guests and owners may do.",
    words="creation policy expiration naming guests",
)  # fmt: skip
