"""Connected apps: what each can reach, who agreed, secrets and certificates, registrations, AI tools and agents."""

from __future__ import annotations

from ..unused_apps import NONE as NEVER
from ..unused_apps import OVER, RECENT
from .categories import topic

IN_DETAIL, AGREED = "app-details", "app-agreements"

# -- Connected apps ------------------------------------------------------------------------------

every = topic("connected-apps").family(
    "Connected apps", "Every app that can get into this organisation.", IN_DETAIL, "connected-apps"
)
every.add(
    "apps", "All", "All connected apps", "What each can reach, and when it was last used.",
    words="enterprise applications service principals oauth inventory",
)  # fmt: skip
every.add(
    "apps-suppliers", "Suppliers'", "Apps from suppliers", "Made outside this organisation and not by Microsoft.",
    only={"kind": "From a supplier"}, words="third party vendor external saas",
)  # fmt: skip
every.add(
    "apps-ours", "Made here", "Apps made in this organisation", "Usually for a script or a link between two systems.",
    only={"kind": "Made here"}, words="custom internal own integration",
)  # fmt: skip
every.add(
    "apps-microsoft", "Microsoft's", "Microsoft apps that were given extra access",
    "Such as Graph Explorer. Check that somebody still needs it.", only={"kind": "Microsoft's"},
    words="graph explorer powershell first party consent",
)  # fmt: skip
every.add(
    "apps-managed-identities", "Managed identities", "Managed identities in Azure",
    "Azure resources that sign in as themselves, with no secret to look after.", only={"kind": "Managed identity"},
    words="msi azure system assigned", also=("azure-access",),
)  # fmt: skip
every.add(
    "apps-unverified", "Maker not checked", "Apps whose maker Microsoft hasn't checked",
    "Look the maker up before you trust the name.", only={"maker-checked-by-microsoft": "No"},
    words="unverified publisher phishing consent",
)  # fmt: skip
every.add(
    "apps-no-maker", "No maker", "Apps that don't say who made them", "Remove it if nobody knows what it is.",
    only={"maker-checked-by-microsoft": "It doesn't say who made it"}, words="unknown publisher blank",
)  # fmt: skip
every.add(
    "apps-same-name", "Same name", "Apps that share a name with another", "One can be a copy made to fool people.",
    only={"another-has-its-name": "Yes"}, sort="app", words="duplicate fake lookalike",
)  # fmt: skip
every.add(
    "apps-off", "Switched off", "Apps that are switched off", "Nobody can sign in to these.",
    only={"switched-on": "No"}, words="disabled blocked",
)  # fmt: skip
every.add(
    "apps-off-access", "Off, still has access", "Switched-off apps that kept their access",
    "Switch one on again and it's back in. Remove what you don't need.",
    only={"switched-on": "No", "access": "Reaches data"}, words="disabled permissions clean up",
)  # fmt: skip

used = topic("connected-apps").family(
    "When apps were last used", "Which apps are in use, and which can go.", IN_DETAIL, "connected-apps"
)
used.add(
    "apps-in-use", "In use", "Apps used in the last 30 days", "Ask before you change any of these.",
    only={"activity": RECENT}, sort="-last-used", words="active sign-ins",
)  # fmt: skip
used.add(
    "apps-unused", "Not used", "Apps nobody has used for 90 days", "Remove them, or ask whoever added them.",
    only={"activity": [OVER, NEVER], "kind": ["From a supplier", "Made here"], "switched-on": "Yes"},
    sort="last-used", words="inactive stale clean up cleanup",
)  # fmt: skip
used.add(
    "apps-unused-access", "Not used, has access", "Unused apps that can still reach data",
    "The first ones to remove: all risk and no use.",
    only={"activity": [OVER, NEVER], "access": "Reaches data", "switched-on": "Yes"}, sort="last-used",
    words="inactive stale permissions", also=("app-access",),
)  # fmt: skip
used.add(
    "apps-never-used", "Never used", "Apps with no sign-in on record", "Never, or not for a long time.",
    only={"activity": NEVER}, words="never signed in stale",
)  # fmt: skip
used.add(
    "apps-running-alone", "Run by themselves", "Apps that sign in with nobody there",
    "Backups, scripts and links between systems.", has={"used": "On its own"}, sort="-last-used",
    words="daemon service background app-only",
)  # fmt: skip
used.add(
    "apps-off-lately", "Off, used lately", "Switched-off apps somebody used in the last 30 days",
    "Somebody may be stuck without it.", only={"switched-on": "No", "activity": RECENT}, sort="-last-used",
    words="disabled broken",
)  # fmt: skip

risky = topic("app-access").family(
    "Apps by how much they can do", "Which apps could do the most harm.", IN_DETAIL, "connected-apps"
)
risky.add(
    "apps-high-risk", "High risk", "High-risk apps", "Powerful access, from a maker nobody has checked.",
    only={"risk": "High"}, words="dangerous permissions",
)  # fmt: skip
risky.add(
    "apps-medium-risk", "Medium risk", "Medium-risk apps", "A checked maker, or only what each person can open.",
    only={"risk": "Medium"}, words="permissions",
)  # fmt: skip
risky.add(
    "apps-alone", "Work by themselves", "Apps with access while nobody is signed in",
    "They can reach everybody's data, day and night.", only={"works-by-itself": "Yes"},
    words="application permissions app-only daemon",
)  # fmt: skip
risky.add(
    "apps-everyone", "Agreed for everyone", "Apps an admin agreed to for everyone",
    "Nobody else is asked when they start to use one.", only={"agreed-for": "For everyone"},
    words="admin consent tenant-wide all principals", also=("app-consent",),
)  # fmt: skip
risky.add(
    "apps-spreading", "Spreading", "Apps three or more people connected themselves",
    "Decide once for everybody: approve it or block it.", least={"people": 3}, sort="-people",
    show=("people",), words="user consent popular shadow it", also=("app-consent",),
)  # fmt: skip
risky.add(
    "apps-sign-in-only", "Only sign people in", "Apps that only sign people in",
    "They learn a name and an email address, and no more.", only={"access": "Only signs people in"},
    words="sso openid low risk",
)  # fmt: skip
risky.add(
    "apps-not-read", "Not read", "Apps whose access couldn't be read", "Don't count these as safe.",
    only={"access": "Not read"}, words="unknown incomplete",
)  # fmt: skip

# -- What apps may do ----------------------------------------------------------------------------

held = topic("app-access").family(
    "Every permission", "One row for each thing an app is allowed to do.", IN_DETAIL, "what-each-app-may-do"
)
held.add(
    "permissions", "All", "Every permission given to an app", "The full list, for an audit.",
    show=("service",), words="graph api scopes oauth grants",
)  # fmt: skip
held.add(
    "permissions-alone", "By itself", "Permissions apps use with nobody signed in", "Over everybody's data.",
    only={"how": "By itself"}, words="application permissions app roles app-only",
)  # fmt: skip
held.add(
    "permissions-powerful", "Powerful", "Powerful permissions held by apps", "Check that each app needs it.",
    only={"powerful": "Yes"}, words="high risk privileged dangerous",
)  # fmt: skip
held.add(
    "permissions-takeover", "Could take over", "Permissions that could take over the organisation",
    "With one of these an app can make itself, or anybody, an admin.", only={"could-take-over": "Yes"},
    words="global admin escalation role assignment directory", also=("ways-to-admin",),
)  # fmt: skip
held.add(
    "permissions-change", "Can change things", "Permissions that let an app change things",
    "Everything but reading: edit, send, delete.", only={"can-change-things": "Yes"}, words="write readwrite",
)  # fmt: skip
held.add(
    "permissions-new", "New this month", "Permissions given in the last 30 days",
    "For apps that work by themselves. Did somebody here ask for each one?",
    only={"how": "By itself"}, age={"given": "lt30"}, sort="-given", words="recent added granted",
)  # fmt: skip
held.add(
    "permissions-everyone", "For everyone", "Permissions agreed for everyone", "An admin said yes for everybody.",
    only={"how": "For everyone"}, words="admin consent delegated tenant-wide", also=("app-consent",),
)  # fmt: skip
held.add(
    "permissions-old-style", "All or nothing", "Older permissions that open everything",
    "Newer ones can be kept to a few mailboxes or sites. Ask the maker.",
    only={
        "permission": [
            "full_access_as_app", "full_access_as_user", "EWS.AccessAsUser.All", "Sites.FullControl.All",
            "Exchange.ManageAsApp", "Directory.AccessAsUser.All",
        ]
    },
    words="ews exchange web services full control legacy",
)  # fmt: skip
held.add(
    "permissions-stay", "Stays signed in", "Apps that stay connected when people sign out",
    "They keep working for that person until somebody removes them.", only={"permission": "offline_access"},
    words="offline access refresh token",
)  # fmt: skip
held.add(
    "permissions-unknown", "Not known", "Permissions we can't put a name to",
    "Microsoft gave only an ID. Look it up before you trust it.", only={"reaches": "Not known"},
    words="guid unresolved unknown",
)  # fmt: skip

reach = topic("app-access").family(
    "What apps can get to", "Which apps can reach each kind of data.", IN_DETAIL, "what-each-app-may-do"
)
reach.add(
    "apps-email", "Email", "Apps that can reach email", "By itself means every mailbox, not only one person's.",
    only={"reaches": "Email"}, words="mail read mailbox exchange imap", also=("mailbox-access",),
)  # fmt: skip
reach.add(
    "apps-send-email", "Send email", "Apps that can send email", "Somebody can be written to as if from your people.",
    only={"can-send-email": "Yes"}, words="mail.send smtp spoof", also=("mail-apps",),
)  # fmt: skip
reach.add(
    "apps-files", "Files", "Apps that can reach files", "In SharePoint, OneDrive and Teams.",
    only={"reaches": "Files"}, words="sharepoint onedrive sites documents", also=("site-access",),
)  # fmt: skip
reach.add(
    "apps-calendars", "Calendars", "Apps that can reach calendars", "Who meets whom, where and about what.",
    only={"reaches": "Calendar"}, words="calendars meetings appointments",
)  # fmt: skip
reach.add(
    "apps-contacts", "Contacts", "Apps that can reach contacts", "People's own address books.",
    only={"reaches": "Contacts"}, words="address book",
)  # fmt: skip
reach.add(
    "apps-chats", "Teams messages", "Apps that can reach Teams messages", "Chats and posts in channels.",
    only={"reaches": "Teams messages"}, words="chat channel messages", also=("team-apps",),
)  # fmt: skip
reach.add(
    "apps-meetings", "Meetings and calls", "Apps that can reach meetings and calls",
    "Some can read what was said, or join.", only={"reaches": "Meetings and calls"},
    words="recording transcript notetaker online meetings",
)  # fmt: skip
reach.add(
    "apps-directory", "Change people", "Apps that can change people and groups",
    "Accounts, groups and who is in them.", only={"reaches": "People and groups", "can-change-things": "Yes"},
    words="users directory write create accounts provisioning",
)  # fmt: skip
reach.add(
    "apps-devices", "Devices", "Apps that can reach devices", "Those that can change things may be able to wipe one.",
    only={"reaches": "Devices"}, words="intune device management wipe lock",
)  # fmt: skip
reach.add(
    "apps-security", "Security settings", "Apps that can reach sign-in and security settings",
    "Sign-in rules, alerts, logs and domain names.", only={"reaches": "Sign-in and security settings"},
    words="conditional access policy audit log alerts",
)  # fmt: skip
reach.add(
    "apps-admin-rights", "Admin rights", "Apps that can reach admin rights and other apps",
    "Who is an admin, and what other apps may do.", only={"reaches": "Admin rights and apps"},
    words="role management application write", also=("ways-to-admin",),
)  # fmt: skip

# -- Who agreed ----------------------------------------------------------------------------------

agreed = topic("app-consent").family(
    "What people agreed to", "Apps people connected to their own account.", AGREED, "what-people-agreed-to"
)
agreed.add(
    "consents", "All", "Apps people connected themselves", "Who, which app, and what it can reach for them.",
    words="user consent oauth delegated",
)  # fmt: skip
agreed.add(
    "consents-powerful", "Powerful", "Powerful access people gave to apps",
    "Their email, files or more. Ask what it's for.", only={"powerful": "Yes"}, show=("permissions",),
    words="risky consent phishing mail files",
)  # fmt: skip
agreed.add(
    "consents-leavers", "Leavers", "App access left by people who are gone",
    "The app may still hold a copy of their data.", only={"account": ["Blocked", "No longer here"]},
    words="blocked disabled deleted left", also=("leavers",),
)  # fmt: skip
agreed.add(
    "consents-admins", "Admins", "Apps connected by people with an admin role",
    "An app can do what the person can, so an admin's reaches further.", only={"admin": "Yes"},
    words="privileged role consent", also=("admins",),
)  # fmt: skip
agreed.add(
    "consents-guests", "Guests", "Apps connected by guests", "Somebody from outside let an app in.",
    only={"type": "Guest"}, words="external consent", also=("guest-access",),
)  # fmt: skip
who = topic("app-consent").family(
    "Who connects apps", "How many apps each person connected.", AGREED, "people-who-connected-apps"
)
who.add(
    "consenters", "All", "People who connected an app", "And how many each has.", words="user consent count"
)  # fmt: skip
who.add(
    "consenters-most", "Most apps", "People who connected the most apps", "Start here when you talk about app rules.",
    sort="-apps", top=10, words="user consent shadow it",
)  # fmt: skip
who.add(
    "consenters-powerful", "Powerful apps", "People who gave an app powerful access",
    "How many of their apps can reach email, files or more.", least={"powerful-apps": 1}, sort="-powerful-apps",
    words="risky consent",
)  # fmt: skip

# -- Secrets and certificates --------------------------------------------------------------------

ending = topic("app-secrets").family(
    "Secrets and certificates running out", "When each app's way in ends.", IN_DETAIL, "secrets-and-certificates"
)
ending.add(
    "secrets", "All", "All app secrets and certificates", "What every app signs in with, and until when.",
    sort="ends", words="credentials keys client secret expiry",
)  # fmt: skip
ending.add(
    "secrets-30", "30 days", "App secrets and certificates ending within 30 days",
    "Make a new one and give it to the app before the date.", only={"state": "Working"}, most={"days-left": 30},
    sort="days-left", words="expiring renew soon credentials", also=("renewals",),
)  # fmt: skip
ending.add(
    "secrets-90", "90 days", "App secrets and certificates ending within 90 days", "Plan them now.",
    only={"state": "Working"}, most={"days-left": 90}, sort="days-left", words="expiring renew quarter credentials",
    also=("renewals",),
)  # fmt: skip
ending.add(
    "secrets-no-spare", "Nothing to follow", "Apps that stop within 30 days with nothing to take over",
    "No newer secret or certificate is there, so the app stops that day.",
    only={"state": "Working", "another-works-until": ""}, most={"days-left": 30}, sort="days-left",
    words="outage expiring break",
)  # fmt: skip
ending.add(
    "secrets-expired", "Ended", "App secrets and certificates that have ended", "Delete them to keep the list short.",
    only={"state": "Expired"}, sort="-ends", words="expired credentials clean up",
)  # fmt: skip
ending.add(
    "secrets-expired-in-use", "Ended, app in use", "Apps in use whose secret has ended",
    "It may sign in another way, or part of it has stopped.",
    only={"state": "Expired", "another-works-until": "", "activity": RECENT}, sort="-ends", words="expired broken",
)  # fmt: skip
ending.add(
    "sign-in-certificates", "Sign-in certificates", "Certificates that sign people in to other apps",
    "On the day one ends, nobody gets in to that app.", only={"kind": "Sign-in certificate"}, sort="ends",
    words="saml sso single sign-on certificate expiry", also=("renewals",),
)  # fmt: skip

unsafe = topic("app-secrets").family(
    "Secrets to question", "Ways in that somebody could misuse.", IN_DETAIL, "secrets-and-certificates"
)
unsafe.add(
    "secrets-powerful", "Powerful apps", "Working secrets on powerful apps",
    "Whoever copies one gets in with no MFA. Move the app to a certificate.",
    only={"kind": "Secret", "state": "Working", "risk-of-the-app": ["High", "Medium"]}, words="high risk password",
)  # fmt: skip
unsafe.add(
    "secrets-unused", "App not used", "Working secrets on apps nobody uses", "Nobody would miss it. Delete it.",
    only={"state": "Working", "activity": [OVER, NEVER]}, words="stale forgotten credentials",
)  # fmt: skip
unsafe.add(
    "secrets-supplier", "On a supplier's app", "Secrets added here to a supplier's app",
    "Unusual, and a trick attackers use to stay in. Find out who did it.",
    only={"added-to": ["A supplier's app", "Microsoft's app"], "kind": ["Secret", "Certificate"]},
    words="backdoor persistence service principal credential",
)  # fmt: skip
unsafe.add(
    "secrets-year", "Over a year", "Secrets that last for more than a year", "Shorter is safer. A year is plenty.",
    only={"kind": "Secret", "state": "Working"}, least={"runs-for-days": 367}, sort="-runs-for-days",
    show=("runs-for-days",), words="long lifetime",
)  # fmt: skip
unsafe.add(
    "secrets-two-years", "Over two years", "Secrets that last for more than two years",
    "Longer than Microsoft's own page lets you choose, so a script made these.",
    only={"kind": "Secret", "state": "Working"}, least={"runs-for-days": 732}, sort="-runs-for-days",
    show=("runs-for-days",), words="long lifetime never expires",
)  # fmt: skip
unsafe.add(
    "secrets-new", "New this month", "Secrets and certificates added in the last 30 days",
    "Did somebody here add each one?", age={"starts": "lt30"}, sort="-starts", words="recent created credentials",
)  # fmt: skip
unsafe.add(
    "secrets-unnamed", "No name", "Working secrets with no name", "Nobody can tell what these are for.",
    only={"kind": "Secret", "state": "Working", "has-a-name": "No"}, words="description blank",
)  # fmt: skip

# -- Apps registered here ------------------------------------------------------------------------

registered = topic("app-registrations").family(
    "Apps registered here", "Apps somebody set up in this organisation.", IN_DETAIL, "apps-registered-here"
)
registered.add(
    "registrations", "All", "All app registrations", "Each with its secrets, and when it was last used.",
    words="entra azure ad applications",
)  # fmt: skip
registered.add(
    "registrations-new", "New this month", "Apps registered in the last 30 days", "Is each one expected?",
    age={"created": "lt30"}, sort="-created", words="recent added",
)  # fmt: skip
registered.add(
    "registrations-old", "Over a year old", "Apps registered more than a year ago",
    "Check that somebody still looks after each one.", age={"created": "gt365"}, sort="created", words="old legacy",
)  # fmt: skip
registered.add(
    "registrations-unused", "Not used", "Registered apps nobody has used for 90 days",
    "Delete it. It can be brought back for 30 days.", only={"activity": [OVER, NEVER]}, sort="last-used",
    words="stale inactive clean up",
)  # fmt: skip
registered.add(
    "registrations-outside", "Open to others", "Registered apps other organisations can sign in to",
    "Most only need this organisation. Change it unless it's on purpose.",
    only={"who-may-sign-in": ["Any organisation", "Any organisation, and personal accounts"]},
    words="multitenant multi-tenant audience external",
)  # fmt: skip
registered.add(
    "registrations-personal", "Personal accounts", "Registered apps that let personal accounts sign in",
    "Anybody with an Outlook.com or Xbox account.",
    only={"who-may-sign-in": ["Any organisation, and personal accounts", "Personal accounts only"]},
    words="consumer msa outlook.com audience",
)  # fmt: skip
registered.add(
    "registrations-no-way-in", "No way in", "Registered apps with no working secret or certificate",
    "It can't sign in by itself. Fine if it only signs people in.",
    only={"working-secrets": "0", "working-certificates": "0"}, words="no credentials expired",
)  # fmt: skip
registered.add(
    "registrations-several", "Several secrets", "Registered apps with two or more working secrets",
    "Keep the newest and delete the rest.", least={"working-secrets": 2}, sort="-working-secrets",
    words="multiple credentials duplicate",
)  # fmt: skip
registered.add(
    "registrations-not-set-up", "Not set up here", "Registered apps that were never set up here",
    "Registered and then left, or only used by other organisations.", only={"set-up-here": "No"},
    words="no enterprise application service principal orphan",
)  # fmt: skip

# -- AI tools and agents -------------------------------------------------------------------------

tools = topic("ai-tools").family("AI tools", "AI tools people connected to their work account.", "ai-tools", "ai-tools")
tools.add(
    "ai-tools", "All", "AI tools in use", "What each can reach, and how many people have it.",
    words="chatgpt claude gemini artificial intelligence shadow ai",
)  # fmt: skip
tools.add(
    "ai-tools-undecided", "Not decided", "AI tools nobody has decided on", "Say yes or no to each, and tell people.",
    only={"decision": "Not decided"}, words="approve policy review",
)  # fmt: skip
tools.add(
    "ai-tools-data", "Reach data", "AI tools that can reach company data", "Email, files, calendars or meetings.",
    only={"access": "Can reach data"}, words="permissions leak",
)  # fmt: skip
tools.add(
    "ai-tools-email", "Email", "AI tools that can reach email", "Everything a person has in their mailbox.",
    has={"can-reach": "Email"}, words="mail inbox",
)  # fmt: skip
tools.add(
    "ai-tools-files", "Files", "AI tools that can reach files", "Everything a person can open.",
    has={"can-reach": "Files"}, words="sharepoint onedrive documents",
)  # fmt: skip
tools.add(
    "ai-tools-meetings", "Meetings", "AI tools that can reach meetings and calls", "Note takers, mostly.",
    has={"can-reach": "Meetings and calls"}, words="notetaker transcript recording",
)  # fmt: skip
tools.add(
    "ai-tools-unused", "Not used", "AI tools not used for 90 days", "They still have their access. Take it away.",
    age={"last-used": "gt90"}, sort="last-used", words="stale inactive",
)  # fmt: skip
people = topic("ai-tools").family(
    "People with an AI tool", "Who connected which tool.", "ai-tools", "people-with-an-ai-tool"
)
people.add(
    "ai-people", "All", "People with an AI tool", "Who has which, and what it can reach.", words="users chatgpt claude"
)  # fmt: skip
people.add(
    "ai-people-email", "Email", "People who let an AI tool into their email", "Ask what they use it for.",
    has={"can-reach": "Email"}, words="mail inbox users",
)  # fmt: skip
people.add(
    "ai-people-files", "Files", "People who let an AI tool into their files", "It can read all they can open.",
    has={"can-reach": "Files"}, words="sharepoint onedrive users",
)  # fmt: skip
agents = topic("ai-tools").family("AI agents", "Agents that have their own account here.", "agents", "ai-agents")
agents.add(
    "ai-agents", "All", "All AI agents", "What made each one, and whether it's on.", words="agent id copilot bots"
)  # fmt: skip
agents.add(
    "ai-agents-new", "New this month", "AI agents made in the last 30 days", "Find out what each one is for.",
    age={"created": "lt30"}, sort="-created", words="recent agent id",
)  # fmt: skip
agents.add(
    "ai-agents-risky", "Look at first", "AI agents to look at first",
    "Powerful access, an admin role, or switched off by Microsoft.", only={"flag": ["high", "medium"]},
    words="risk admin role agent id",
)  # fmt: skip
agents.add(
    "ai-agents-off", "Off", "AI agents that are switched off", "By an admin or by Microsoft.",
    only={"state": ["Off", "Switched off by Microsoft"]}, words="disabled blocked agent id",
)  # fmt: skip
may = topic("ai-tools").family(
    "What AI agents can reach", "One row for each permission.", "agents", "what-agents-can-reach"
)
may.add(
    "ai-agent-access", "All", "What AI agents can reach", "Everything each agent is allowed to do.",
    words="permissions scopes agent id",
)  # fmt: skip
may.add(
    "ai-agent-access-powerful", "Powerful", "Powerful permissions held by AI agents",
    "Email, files or the whole directory.", only={"flag": ["high", "medium"]}, words="risk agent id",
)  # fmt: skip
