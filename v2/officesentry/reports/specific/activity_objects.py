"""Activity: what was changed besides accounts, which ``activity.py`` has. ``activity_tables.py`` has the rows."""

from __future__ import annotations

from . import activity_tables  # noqa: F401  (declares the rows)
from .categories import topic

# -- Conditional Access and other sign-in rules --
policies = topic("changes-sign-in").family(
    "Conditional Access changes",
    "Who changed a policy or a named location.",
    "log-conditional-access",
    "conditional-access-changes",
)
policies.add(
    "changes-ca",
    "All",
    "Changes to Conditional Access",
    "Who changed a policy, and what it said before and after.",
    words="audit policy edits history who changed this",
    also=("conditional-access",),
)
policies.add(
    "changes-ca-added",
    "Added",
    "Conditional Access policies that were added",
    "Check each was meant to be on.",
    only={"change": "Policy added"},
    words="new policy created",
)
policies.add(
    "changes-ca-off",
    "Switched off",
    "Conditional Access policies switched off",
    "Nobody was protected by it from then on.",
    only={"change": "Switched off"},
    words="disabled policy",
    also=("conditional-access",),
)
policies.add(
    "changes-ca-report-only",
    "Report-only",
    "Policies set to report-only",
    "It only watches. Nobody is stopped.",
    only={"change": "Set to report-only"},
    words="audit mode disabled",
)
policies.add(
    "changes-ca-on",
    "Switched on",
    "Conditional Access policies switched on",
    "When the protection started.",
    only={"change": "Switched on"},
    words="enabled enforced",
)
policies.add(
    "changes-ca-deleted",
    "Deleted",
    "Conditional Access policies that were deleted",
    "Make sure another policy does its job.",
    only={"change": "Policy deleted"},
    words="removed policy",
    also=("conditional-access",),
)
policies.add(
    "changes-ca-exceptions",
    "More left out",
    "Policies that leave more people or apps out",
    "Exceptions tend to stay for ever. Ask when this one ends.",
    only={"change": "More left out"},
    words="exclusions excluded exceptions bypass",
    also=("conditional-access",),
)
policies.add(
    "changes-ca-times-off",
    "Times off",
    "How long policies were off",
    "From when it stopped to when it was back.",
    table="times-a-policy-was-off",
    words="gap disabled duration protection",
)
policies.add(
    "changes-ca-still-off",
    "Still off",
    "Policies that were on and are off now",
    "Nobody has put these back.",
    table="times-a-policy-was-off",
    only={"off-for": "Still off"},
    words="disabled forgotten",
)
policies.add(
    "changes-ca-places",
    "Named places",
    "Named locations that changed",
    "A trusted address can let people past MFA.",
    only={"change": ["Place added", "Place changed", "Place deleted"]},
    words="trusted ip country named location",
    also=("conditional-access",),
)
policies.add(
    "changes-ca-failed",
    "Failed",
    "Changes to policies that didn't work",
    "What was tried and refused, and why.",
    table="policy-changes-that-failed",
    words="denied errors",
)

rules = topic("changes-settings").family(
    "Settings changed", "Who changed a setting for the whole client.", "log-settings", "settings-changed"
)
rules.add(
    "changes-settings",
    "All",
    "Settings changed for everybody",
    "Every rule and setting for the whole client that changed.",
    words="audit tenant configuration",
    also=("tenant-settings",),
)
rules.add(
    "changes-settings-people-may",
    "What people may do",
    "Who changed what people may do",
    "Inviting guests, registering apps and seeing the directory.",
    only={"change": "What people may do"},
    words="authorization policy user permissions guest invite",
    also=("people-may",),
)
rules.add(
    "changes-settings-passwords",
    "Password rules",
    "Password rules that changed",
    "How long passwords last, and whether resets reach the local server.",
    only={"change": "Password rules"},
    words="expiry writeback policy",
    also=("passwords",),
)
rules.add(
    "changes-settings-group-rules",
    "Group rules",
    "Rules for groups that changed",
    "Who can make groups, how they are named and when they run out.",
    only={"change": "Group rules"},
    words="expiration naming policy creation",
)
rules.add(
    "changes-settings-app-rules",
    "App rules",
    "Rules for approving apps that changed",
    "What staff may let an app do without asking.",
    only={"change": "App approval rules"},
    words="consent policy permission grant",
    also=("app-consent",),
)
rules.add(
    "changes-settings-device-rules",
    "Device rules",
    "Rules for joining devices that changed",
    "Who may join a computer, and who becomes its admin.",
    only={"change": "Device joining rules"},
    words="entra join registration policy",
)
rules.add(
    "changes-settings-organisations",
    "Other organisations",
    "Trust with other organisations that changed",
    "What people from another company may do here, and yours there.",
    only={"change": ["Trust with other organisations", "Accounts shared with other organisations"]},
    words="cross-tenant access b2b sync partner",
    also=("other-organisations",),
)
rules.add(
    "changes-settings-sign-in-page",
    "Sign-in page",
    "Changes to the sign-in page",
    "The logo and words people trust when they type a password.",
    only={"change": "Sign-in page"},
    words="company branding logo",
    also=("contacts",),
)
rules.add(
    "changes-settings-sync",
    "Directory sync",
    "Directory sync switched on or off",
    "And its limit on deleting many accounts at once.",
    only={"change": "Directory sync"},
    words="entra connect dirsync hybrid threshold",
    also=("directory-sync",),
)
rules.add(
    "changes-settings-local-sign-in",
    "Local server",
    "Changes to signing in through the local server",
    "Where passwords are checked.",
    only={"change": "Sign-in through the local server"},
    words="pass-through authentication seamless sso staged rollout",
    also=("directory-sync",),
)
rules.add(
    "changes-settings-company",
    "Company details",
    "The client's own details that changed",
    "Its name, contacts and where its data is kept.",
    only={"change": "Company details"},
    words="organisation information technical contact",
    also=("contacts",),
)
rules.add(
    "changes-settings-directory",
    "Directory settings",
    "Directory-wide settings that changed",
    "Settings with no page of their own.",
    only={"change": "Directory settings"},
    words="company settings feature",
)
rules.add(
    "changes-settings-advice",
    "Advice dismissed",
    "Microsoft's advice that somebody dismissed",
    "Check it was dismissed for a reason.",
    only={"change": "Microsoft's advice dismissed"},
    words="recommendation postponed completed",
)
rules.add(
    "changes-settings-failed",
    "Failed",
    "Setting changes that didn't work",
    "What was tried and refused, and why.",
    table="setting-changes-that-failed",
    words="denied errors",
)

domains = topic("changes-settings").family(
    "Domains and partners changed",
    "Who added a domain, changed how it signs in, or let a partner in.",
    "log-settings",
    "settings-changed",
)
domains.add(
    "changes-domains-added",
    "Added",
    "Domains added and proved",
    "A domain nobody knows about is worth a call.",
    only={"change": "Domain added"},
    words="verified unverified new domain",
    also=("domains",),
)
domains.add(
    "changes-domains-removed",
    "Removed",
    "Domains that were removed",
    "Mail and sign-ins to it stop.",
    only={"change": "Domain removed"},
    words="deleted domain",
    also=("domains",),
)
domains.add(
    "changes-domains-sign-in",
    "How it signs in",
    "Domains whose sign-in was changed",
    "Done wrongly, this lets somebody sign in as anyone. Check every one.",
    only={"change": "How a domain signs in"},
    words="federation federated managed adfs backdoor",
    also=("domains",),
)
domains.add(
    "changes-partners",
    "Partners",
    "Partners added and removed",
    "Another IT company that was let in, or shut out.",
    only={"change": "Partners"},
    words="gdap reseller csp delegated admin",
)

sign_in_rules = topic("changes-sign-in").family(
    "Sign-in rules changed", "Who changed how people prove who they are.", "log-settings", "settings-changed"
)
sign_in_rules.add(
    "changes-rules-methods",
    "Methods allowed",
    "Changes to which sign-in methods are allowed",
    "A weaker method switched on is a way in.",
    only={"change": "Sign-in methods allowed"},
    words="authentication methods policy sms fido2",
    also=("sign-in-methods",),
)
sign_in_rules.add(
    "changes-rules-strengths",
    "MFA strengths",
    "Changes to what counts as strong MFA",
    "Policies that ask for a strength follow it straight away.",
    only={"change": "MFA strengths"},
    words="authentication strength combination",
)
sign_in_rules.add(
    "changes-rules-defaults",
    "Security defaults",
    "Security defaults switched on or off",
    "Off means Conditional Access has to do the job.",
    only={"change": "Security defaults"},
    words="baseline protection",
    also=("mfa",),
)
sign_in_rules.add(
    "changes-rules-certificates",
    "Certificates",
    "Changes to signing in with a certificate",
    "Whoever runs an added authority can sign in as anyone.",
    only={"change": "Certificate sign-in"},
    words="cba certificate authority pki backdoor",
)
sign_in_rules.add(
    "changes-rules-risk",
    "Risk policies",
    "Changes to what a risky sign-in does",
    "Whether it is blocked, or asked for more.",
    only={"change": "Risk policies"},
    words="identity protection user risk",
)
sign_in_rules.add(
    "changes-rules-cut-off",
    "Cutting off access",
    "Changes to how fast access is cut off",
    "And to what a sensitive site or action asks for.",
    only={"change": "How fast access is cut off"},
    words="continuous access evaluation authentication context",
)
sign_in_rules.add(
    "changes-rules-web",
    "Web access",
    "Web and private access rules that changed",
    "For clients with Global Secure Access.",
    only={"change": "Web and private access"},
    words="global secure access filtering forwarding",
)
sign_in_rules.add(
    "changes-terms",
    "Terms of use",
    "Terms of use that were changed",
    "Which version people were agreeing to, and when.",
    only={"change": "Terms of use"},
    words="published edited terms",
)
sign_in_rules.add(
    "changes-terms-accepted",
    "Terms accepted",
    "Who agreed to the terms of use",
    "For showing somebody agreed, and when.",
    only={"change": "Terms accepted"},
    words="acceptance evidence",
)
sign_in_rules.add(
    "changes-terms-declined",
    "Terms declined",
    "Who refused the terms of use",
    "They were kept out of what the terms cover.",
    only={"change": "Terms declined"},
    words="refused",
)

role_rules = topic("changes-admin").family(
    "Rules for admin roles changed", "Who changed how admin rights are given out.", "log-settings", "settings-changed"
)
role_rules.add(
    "changes-role-rules-pim",
    "PIM settings",
    "Changes to how a role is switched on",
    "Whether it asks for approval, a reason or MFA.",
    only={"change": "PIM settings"},
    words="privileged identity management role settings",
    also=("temporary-admin",),
)
role_rules.add(
    "changes-role-rules-custom",
    "Custom roles",
    "Changes to the client's own admin roles",
    "Check a small role was not given more.",
    only={"change": "Custom roles"},
    words="role definition permissions",
)
role_rules.add(
    "changes-role-rules-warnings",
    "PIM warnings",
    "PIM warnings raised and dismissed",
    "See who waved one away.",
    only={"change": "PIM warnings"},
    words="pim alert",
    also=("temporary-admin",),
)
role_rules.add(
    "changes-role-rules-azure",
    "All of Azure",
    "Who took admin rights over all of Azure",
    "A Global Administrator can do this alone. It should be rare, and undone after.",
    only={"change": "Admin of all Azure"},
    words="elevate access user access administrator subscriptions",
    also=("azure-access",),
)
role_rules.add(
    "changes-role-rules-units",
    "Admin units",
    "Changes to administrative units",
    "Which people a limited admin looks after.",
    only={"change": "Administrative units"},
    words="administrative unit scoped",
    also=("limited-admins",),
)

# -- Apps --
apps = topic("changes-apps").family(
    "App changes", "Who approved, registered, changed or removed an app.", "log-apps", "app-changes"
)
apps.add(
    "changes-apps",
    "All",
    "Changes to apps",
    "Everything done to an app, and who did it.",
    words="audit enterprise application service principal",
)
apps.add(
    "changes-apps-for-all",
    "Approved for all",
    "Apps approved for everyone",
    "An admin let these in for the whole company.",
    only={"change": "Approved for everyone"},
    words="admin consent tenant-wide",
    also=("app-consent",),
)
apps.add(
    "changes-apps-for-one",
    "Approved for one",
    "Apps people approved for themselves",
    "Check nobody was tricked into it.",
    only={"change": "Approved for one person"},
    words="user consent phishing illicit",
    also=("app-consent",),
)
apps.add(
    "changes-apps-own-access",
    "Access of its own",
    "Apps that were let in without a person",
    "It works day and night, with nobody signed in.",
    only={"change": "Given access of its own"},
    words="application permission app role assignment",
    also=("app-access",),
)
apps.add(
    "changes-apps-powerful",
    "Powerful",
    "Apps that were given a powerful permission",
    "Such as reading all mail, or changing accounts.",
    only={"stands-out": "Powerful permission"},
    words="high risk mail.read directory",
    also=("app-access",),
)
apps.add(
    "changes-apps-permission-gone",
    "Permission removed",
    "App permissions that were taken away",
    "If an app stopped working, look here.",
    only={"change": "Permission removed"},
    words="revoked consent",
)
apps.add(
    "changes-apps-secrets",
    "Secret added",
    "Secrets and certificates added to apps",
    "Whoever holds one can sign in as the app.",
    only={"change": "Secret or certificate added"},
    words="credential key password backdoor",
    also=("app-secrets",),
)
apps.add(
    "changes-apps-secrets-gone",
    "Secret removed",
    "Secrets and certificates removed from apps",
    "An app still using the old one stops.",
    only={"change": "Secret or certificate removed"},
    words="credential key rotated",
    also=("app-secrets",),
)
apps.add(
    "changes-apps-owners",
    "Owners",
    "App owners added and removed",
    "An owner can add a secret and use the app's access.",
    only={"change": ["Owner added", "Owner removed"]},
    words="ownership",
    also=("app-registrations",),
)
apps.add(
    "changes-apps-registered",
    "Registered",
    "Apps registered and deleted here",
    "The client's own apps: made, removed and restored.",
    only={
        "change": ["Registered here", "Registration deleted", "Registration deleted for good", "Registration restored"]
    },
    words="app registration created",
    also=("app-registrations",),
)
apps.add(
    "changes-apps-first",
    "First used",
    "When each app first appeared",
    "And when it was removed or put back.",
    only={"change": ["First used here", "Removed from here", "Removed from here for good", "Put back here"]},
    words="new enterprise application service principal added",
    also=("connected-apps",),
)
apps.add(
    "changes-apps-addresses",
    "Reply addresses",
    "Apps whose reply address changed",
    "Sign-ins are sent there. Check the client owns each address.",
    only={"change": "Reply address changed"},
    show=("before", "after"),
    words="redirect uri url",
    also=("app-registrations",),
)
apps.add(
    "changes-apps-opened",
    "Opened or blocked",
    "Apps opened to outsiders, or switched on or off",
    "Who can sign in to it changed.",
    only={"change": ["Opened to other organisations", "App switched on", "App switched off"]},
    words="multitenant audience disabled enabled",
)
apps.add(
    "changes-apps-failed",
    "Failed",
    "App changes that didn't work",
    "What was tried and refused, and why.",
    table="app-changes-that-failed",
    words="denied errors",
)

app_people = topic("changes-apps").family(
    "People given apps", "Who was given an app, or had it taken away.", "log-apps", "people-given-apps"
)
app_people.add(
    "changes-app-people",
    "All",
    "Who was given or lost an app",
    "People and groups, and who did it.",
    words="app role assignment",
    also=("app-people",),
)
app_people.add(
    "changes-app-people-given",
    "Given",
    "People and groups who were given an app",
    "Check a paid app went to the right people.",
    only={"change": "Given"},
    words="assigned access",
    also=("app-people",),
)
app_people.add(
    "changes-app-people-taken",
    "Taken away",
    "People and groups who had an app taken away",
    "For showing access ended, and when.",
    only={"change": "Taken away"},
    words="unassigned removed access evidence",
    also=("app-people",),
)

# -- Groups and guests --
groups = topic("changes-groups").family(
    "Group changes", "Who created, deleted or changed a group.", "log-groups", "group-changes"
)
groups.add(
    "changes-groups",
    "All",
    "Changes to groups",
    "Every group made, removed or changed, and who did it.",
    words="audit teams microsoft 365 security",
    also=("groups",),
)
groups.add(
    "changes-groups-created",
    "Created",
    "Who created each group",
    "Teams make one too.",
    only={"change": "Created"},
    words="new team added",
    also=("groups",),
)
groups.add(
    "changes-groups-deleted",
    "Deleted",
    "Who deleted each group",
    "A Microsoft 365 group's files and mail go with it after 30 days.",
    only={"change": ["Deleted", "Deleted for good"]},
    words="removed team",
    also=("groups",),
)
groups.add(
    "changes-groups-restored",
    "Restored",
    "Deleted groups that were brought back",
    "With what was in them.",
    only={"change": "Restored"},
    words="undelete recovered team",
)
groups.add(
    "changes-groups-public",
    "Made public",
    "Private groups that were made public",
    "Anybody in the company can now open the files.",
    only={"change": "Made public"},
    words="visibility open team",
    also=("team-people",),
)
groups.add(
    "changes-groups-private",
    "Made private",
    "Public groups that were made private",
    "People who only looked in lost access.",
    only={"change": "Made private"},
    words="visibility closed team",
)
groups.add(
    "changes-groups-owners",
    "Owners",
    "Group owners added and removed",
    "Check the group still has one.",
    only={"change": ["Owner added", "Owner removed"]},
    words="ownership",
    also=("group-owners",),
)
groups.add(
    "changes-groups-renamed",
    "Renamed",
    "Groups with a new name or address",
    "Mail to the old address may come back.",
    only={"change": ["Renamed", "Address changed", "Description changed"]},
    words="details email alias",
)
groups.add(
    "changes-groups-rule",
    "Rule changed",
    "Automatic groups whose rule changed",
    "Members come and go by themselves after this.",
    only={"change": "Membership rule changed"},
    words="dynamic membership",
    also=("special-groups",),
)
groups.add(
    "changes-groups-licences",
    "Licences",
    "Groups whose licences changed",
    "Everybody in the group gained or lost them.",
    only={"change": "Licences changed"},
    words="group-based licensing",
    also=("given-out",),
)
groups.add(
    "changes-groups-labels",
    "Labels",
    "Groups whose sensitivity label changed",
    "A lower label can open it to outsiders.",
    only={"change": "Label changed"},
    words="sensitivity classification",
    also=("labels",),
)
groups.add(
    "changes-groups-renewed",
    "Renewed",
    "Groups that were renewed",
    "Somebody said it is still needed.",
    only={"change": "Renewed"},
    words="expiry expiration",
)
groups.add(
    "changes-groups-by-app",
    "By an app",
    "Groups an app changed",
    "Which apps look after groups, and what they do.",
    only={"done-by": "App"},
    words="automation service",
)
groups.add(
    "changes-groups-failed",
    "Failed",
    "Group changes that didn't work",
    "What was tried and refused, and why.",
    table="group-changes-that-failed",
    words="denied errors",
)

members = topic("changes-groups").family(
    "Who joined and left groups",
    "Who was put in a group or taken out, and by whom.",
    "log-group-members",
    "who-joined-and-left-groups",
)
members.add(
    "changes-members",
    "All",
    "People who joined or left a group",
    "And who put them in or took them out.",
    words="membership added removed audit",
    also=("group-members",),
)
members.add(
    "changes-members-added",
    "Joined",
    "People who were put in a group",
    "They can open what the group can from then on.",
    only={"change": "Added"},
    words="membership added",
)
members.add(
    "changes-members-removed",
    "Left",
    "People who were taken out of a group",
    "For showing access ended, and when.",
    only={"change": "Removed"},
    words="membership removed evidence",
)
members.add(
    "changes-members-guests",
    "Guests joined",
    "Guests who were put in a group",
    "They can now open its files and chats.",
    only={"change": "Added", "account-type": "Guest"},
    words="external user added team",
    also=("guest-access",),
)
members.add(
    "changes-members-admin",
    "Gives admin rights",
    "Changes to groups that give an admin role",
    "Joining one makes somebody an admin.",
    only={"gives": "An admin role"},
    words="role-assignable privileged",
    also=("ways-to-admin",),
)
members.add(
    "changes-members-policy",
    "Escapes a policy",
    "Changes to groups a policy leaves out",
    "Joining one gets somebody out of a Conditional Access rule.",
    only={"gives": "A way round a policy"},
    words="exclusion excluded bypass mfa",
    also=("conditional-access",),
)
members.add(
    "changes-members-licences",
    "Gives licences",
    "Changes to groups that give licences",
    "Who gained or lost a licence by joining or leaving.",
    only={"gives": "Licences"},
    words="group-based licensing",
    also=("given-out",),
)
members.add(
    "changes-members-failed",
    "Failed",
    "Group members that couldn't be changed",
    "What was tried and refused, and why.",
    table="members-that-failed",
    words="denied errors",
)

guests = topic("changes-groups").family(
    "Guests invited and accepted", "Who let each outsider in.", "log-guests", "guests-invited-and-accepted"
)
guests.add(
    "changes-guests",
    "All",
    "Guests invited, and who invited them",
    "Invitations sent and accepted.",
    words="external user b2b audit",
    also=("guests",),
)
guests.add(
    "changes-guests-invited",
    "Invited",
    "Who invited each guest",
    "Ask them whether the guest is still needed.",
    only={"change": ["Invited", "Invited again"]},
    words="external user invitation sent",
)
guests.add(
    "changes-guests-accepted",
    "Accepted",
    "Guests who accepted, and when",
    "They can sign in from then on.",
    only={"change": "Accepted"},
    words="redeemed invitation",
)
guests.add(
    "changes-guests-by-guests",
    "By a guest",
    "Guests who were invited by another guest",
    "An outsider let another one in. Most clients switch this off.",
    only={"stands-out": "Invited by a guest"},
    words="external inviter",
    also=("guest-rules",),
)
guests.add(
    "changes-guests-new-organisations",
    "New organisations",
    "The first guest from each organisation",
    "A company this client had not worked with before.",
    only={"stands-out": "First from this organisation"},
    words="new domain company",
    also=("outside-people",),
)
guests.add(
    "changes-guests-sponsors",
    "Sponsors",
    "Changes to who answers for a guest",
    "The person to ask when the guest is reviewed.",
    only={"change": ["Sponsor added", "Sponsor removed"]},
    words="sponsor",
)
guests.add(
    "changes-guests-failed",
    "Failed",
    "Invitations that didn't work",
    "Often a setting that stops guests from that company.",
    table="invitations-that-failed",
    words="blocked denied errors",
)

# -- Devices --
devices = topic("changes-devices").family(
    "Device changes",
    "Who added, removed or handed on a device, and who read its keys.",
    "log-devices",
    "device-changes",
)
devices.add(
    "changes-devices",
    "All",
    "Changes to devices in the directory",
    "Every device added, removed or handed on.",
    words="audit computers phones entra",
    also=("devices",),
)
devices.add(
    "changes-devices-added",
    "Added",
    "Devices added, and who added them",
    "A device nobody knows about is worth a call.",
    only={"change": ["Added", "Registered"]},
    words="joined registered new computer phone",
)
devices.add(
    "changes-devices-deleted",
    "Deleted",
    "Devices deleted from the directory",
    "A BitLocker key goes with the computer it was saved for.",
    only={"change": ["Deleted", "Deleted for good", "Unregistered"]},
    words="removed unregistered computer",
)
devices.add(
    "changes-devices-restored",
    "Restored",
    "Deleted devices that were brought back",
    "With their keys.",
    only={"change": "Restored"},
    words="undelete recovered",
)
devices.add(
    "changes-devices-hands",
    "Changed hands",
    "Devices that got a new owner or lost one",
    "Who had it, and who has it now.",
    only={"change": ["Owner added", "Owner removed", "User added", "User removed"]},
    words="reassigned registered owner",
    also=("device-people",),
)
devices.add(
    "changes-devices-not-compliant",
    "Not compliant",
    "When devices stopped meeting the rules",
    "Conditional Access may have kept the person out from then.",
    only={"change": "No longer compliant"},
    words="compliance failed",
    also=("compliance",),
)
devices.add(
    "changes-devices-not-managed",
    "Not managed",
    "When devices stopped being managed",
    "Nobody can wipe or update it now.",
    only={"change": "No longer managed"},
    words="intune unenrolled",
)
devices.add(
    "changes-devices-keys-read",
    "Keys read",
    "Who read a BitLocker key",
    "With the key and the computer, somebody can read the whole disk.",
    only={"change": "BitLocker key read"},
    words="recovery key looked up viewed",
    also=("encryption",),
)
devices.add(
    "changes-devices-keys",
    "Keys saved",
    "BitLocker keys saved and deleted",
    "A computer with no saved key may be lost for good.",
    only={"change": ["BitLocker key saved", "BitLocker key deleted"]},
    words="recovery key backup",
    also=("encryption",),
)
devices.add(
    "changes-devices-local-read",
    "Password read",
    "Who read a local admin password",
    "It should change by itself soon after.",
    only={"change": "Local admin password read"},
    words="laps recovered viewed",
)
devices.add(
    "changes-devices-local-changed",
    "Password changed",
    "Local admin passwords that were changed",
    "Shows Windows LAPS is working.",
    only={"change": "Local admin password changed"},
    words="laps rotated",
)
devices.add(
    "changes-devices-failed",
    "Failed",
    "Device changes that didn't work",
    "What was tried and refused, and why.",
    table="device-changes-that-failed",
    words="denied errors",
)
