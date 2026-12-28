"""Mailboxes, and email security and delivery: size, access, forwarding, rules, lists, apps, threats and domains."""

from __future__ import annotations

from .categories import topic

# -- Mailboxes: size and keeping -----------------------------------------------------------------

size = topic("mailbox-size").family(
    "Mailbox size", "How much each mailbox holds, against its limit.", "mailbox-size", "mailboxes-by-size"
)
size.add("mailbox-sizes", "All", "Every mailbox by size", "What each one holds, and how full it is.", words="storage")
size.add(
    "mailboxes-nearly-full", "Nearly full", "Mailboxes close to their limit",
    "Over 90% full. Turn on the archive or clear old mail before sending stops.",
    only={"flag": ["high", "medium"]}, words="quota running out of space",
)  # fmt: skip
size.add(
    "mailboxes-full", "Full", "Mailboxes too full to send", "These people can't send until there's room.",
    least={"used": "100%"}, words="quota exceeded can't send",
)  # fmt: skip
size.add(
    "mailboxes-most-items", "Most items", "Mailboxes with over 100,000 items",
    "Outlook slows down with this many, whatever the size.", least={"items": 100000}, sort="-items",
    words="slow outlook",
)  # fmt: skip
size.add(
    "mailboxes-deleted-space", "Deleted mail", "Mailboxes holding the most deleted mail",
    "Space in Recoverable Items, which people can't see. A hold makes it grow.", sort="-recoverable-items", top=25,
    words="recoverable items dumpster",
)  # fmt: skip
size.add(
    "mailboxes-almost-empty", "Almost empty", "People's mailboxes with hardly any mail",
    "Under 50 items: somebody new, or a mailbox nobody uses.", only={"type": "User"}, most={"items": 49}, sort="items",
    words="unused inactive",
)  # fmt: skip

kept = topic("mail-keeping").family(
    "Holds and archives", "What keeps each mailbox's mail, and which have an archive.", "mailbox-holds", "every-mailbox"
)
kept.add(
    "mailbox-holds-all", "All", "Holds and archive on every mailbox", "What would survive if somebody deleted it.",
    words="litigation ediscovery retention",
)  # fmt: skip
kept.add(
    "mailboxes-no-hold", "Nothing keeps it", "Mailboxes nothing protects from deletion",
    "No hold or policy found. “Not read” means nobody can say yet.",
    only={"litigation-hold": "No", "retention-or-ediscovery-hold": ["No", "Not read"]},
    words="without litigation retention",
)  # fmt: skip
kept.add(
    "leavers-mail-not-kept", "Leavers, not kept", "Leavers' mail that nothing keeps",
    "It goes 30 days after the licence does. Decide what to keep first.", table="leavers-without-a-hold",
    words="left retention hold", also=("leavers",),
)  # fmt: skip
kept.add(
    "mailboxes-need-archive", "Large, no archive", "Large mailboxes with no archive",
    "Turn the archive on before they fill up.", table="large-mailboxes-without-an-archive", sort="-mailbox-size",
    words="online archive", also=("mailbox-size",),
)  # fmt: skip

audited = topic("mail-keeping").family(
    "Mailbox auditing", "Whether Exchange records what's done in each mailbox.", "mailbox-auditing", "mailbox-settings"
)
audited.add(
    "mailbox-auditing-all", "All", "Auditing on every mailbox", "The organisation's setting, then each mailbox's.",
    words="audit log recorded",
)  # fmt: skip
audited.add(
    "mailbox-auditing-off", "Turned off", "Mailboxes with their own auditing turned off",
    "The organisation's default overrides this while on.", only={"mailbox-flag": "Off"}, words="audit log disabled",
)  # fmt: skip

boxes = topic("mailboxes").family(
    "Every mailbox", "Whose each mailbox is, and how it's set up.", "mailbox-list", "every-mailbox"
)
boxes.add(
    "mailboxes-all", "All", "Every mailbox and whose it is", "Its account, department, size and settings.",
    show=("name", "department"), words="list users exchange",
)  # fmt: skip
boxes.add(
    "mailboxes-new", "New this month", "Mailboxes created in the last 30 days", "Check each one was asked for.",
    age={"created": "lt30"}, show=("licensed",), sort="-created", words="added starters", also=("starters",),
)  # fmt: skip
boxes.add(
    "mailboxes-no-licence", "No licence", "People's mailboxes with no licence",
    "Exchange deletes these about 30 days after the licence goes. Keep what's needed first.",
    only={"type": "User", "licensed": "No"}, show=("licensed", "last-sign-in"), words="unlicensed deleted soon",
)  # fmt: skip
boxes.add(
    "mailboxes-hidden", "Hidden", "Mailboxes hidden from the address list",
    "Colleagues can't find these in Outlook.", only={"hidden-from-the-address-list": "Yes"},
    show=("hidden-from-the-address-list",), words="gal global address book",
)  # fmt: skip
boxes.add(
    "leavers-in-address-list", "Leavers still listed", "Blocked accounts still in the address list",
    "Colleagues still find and email them. Hide each one.",
    only={"type": "User", "account": "Sign-in blocked", "hidden-from-the-address-list": "No"},
    show=("last-sign-in", "hidden-from-the-address-list"), words="gal global address book left",
    also=("leavers",),
)  # fmt: skip
boxes.add(
    "mailboxes-other-sign-in-name", "Different sign-in name", "People whose email address isn't their sign-in name",
    "They'll type the wrong one. Make the two match.",
    only={"type": "User", "address-and-sign-in-name": "Different"}, show=("sign-in-name",),
    words="upn mismatch username",
)  # fmt: skip
boxes.add(
    "mailboxes-onmicrosoft", "On onmicrosoft.com", "Mailboxes whose address ends in onmicrosoft.com",
    "Customers see the address Microsoft made up. Give each a proper one.", has={"address-on": "onmicrosoft.com"},
    words="default domain",
)  # fmt: skip
boxes.add(
    "mailboxes-same-name", "Same name", "Mailboxes that share a name", "People will pick the wrong one in Outlook.",
    only={"same-name-as-another": "Yes"}, show=("name", "department"), sort="name", words="duplicate display names",
)  # fmt: skip
boxes.add(
    "mailboxes-synced", "From your own server", "Mailboxes managed from on-premises Active Directory",
    "Change these on your own server. Microsoft 365 won't let you.", only={"synced-from-ad": "Yes"},
    show=("synced-from-ad",), words="hybrid dirsync ad connect", also=("directory-sync",),
)  # fmt: skip
boxes.add(
    "mailboxes-admins", "Admins", "Admin accounts with a mailbox",
    "One bad link reaches the account that runs everything. Use a separate admin account.",
    only={"admin": "Yes"}, show=("admin-roles",), words="privileged global administrator", also=("admins",),
)  # fmt: skip
boxes.add(
    "mailboxes-way-in-off", "A way in turned off", "Mailboxes with webmail, phones or Outlook turned off",
    "Look here when somebody can't get their mail one way.", only={"a-way-in-is-off": "Yes"}, show=("switched-off",),
    words="owa activesync mapi disabled blocked", also=("mail-apps",),
)  # fmt: skip
boxes.add(
    "leavers-no-reply", "Leavers, no reply", "Blocked accounts whose senders hear nothing back",
    "No automatic reply and no forwarding, so customers think they're ignored.",
    only={"type": "User", "account": "Sign-in blocked", "automatic-reply": "Off", "forwards-to": ""},
    show=("last-sign-in", "automatic-reply"), sort="-last-sign-in", words="left out of office", also=("leavers",),
)  # fmt: skip

counted = topic("mailboxes").family(
    "Mailboxes counted",
    "How many there are of each sort, and what they hold.",
    "mailbox-list",
    "mailboxes-of-each-type",
)
counted.add(
    "mailboxes-by-type", "By type", "How many mailboxes of each type", "People's, shared, rooms and more.",
    words="number count total storage",
)  # fmt: skip
counted.add(
    "mailboxes-by-department", "By department", "Mailboxes and storage in each department",
    "People's own mailboxes only.", table="mailboxes-in-each-department", words="team number count size",
    also=("managers",),
)  # fmt: skip
counted.add(
    "mailboxes-by-domain", "By domain", "Mailboxes on each email domain", "Who uses which of the domains.",
    table="mailboxes-on-each-domain", words="number count address", also=("mail-domains",),
)  # fmt: skip

whose = topic("mailboxes").family(
    "Mailbox and account", "Mailboxes whose account is blocked or gone.", "mailbox-holds", "every-mailbox"
)
whose.add(
    "mailboxes-blocked-people", "Sign-in blocked", "Mailboxes of people who can't sign in",
    "Usually leavers. Share it, keep it or remove it.", only={"type": "User", "account": "Sign-in blocked"},
    sort="-mailbox-size", words="left disabled", also=("leavers",),
)  # fmt: skip
whose.add(
    "mailboxes-no-account", "No account", "Mailboxes with no account in the directory",
    "Nobody in the list of accounts owns these.", only={"account": "Not found in the directory"},
    words="orphaned",
)  # fmt: skip

# -- Mailboxes: who can open them ----------------------------------------------------------------

access = topic("mailbox-access").family(
    "Mailbox access",
    "Who can open or send from a mailbox that isn't theirs.",
    "mailbox-permissions",
    "every-permission",
)
access.add(
    "mailbox-access-all", "All", "Everyone's access to other mailboxes", "A row for each person and mailbox.",
    words="permissions delegates full access who has delegate shared mailbox",
)  # fmt: skip
access.add(
    "mailbox-access-colleagues", "A colleague's own", "People who can open a colleague's own mailbox",
    "Somebody's personal mailbox, not a shared one. Check each was agreed.",
    only={"mailbox-type": "User", "access": "Full access"}, words="read permissions delegates private",
)  # fmt: skip
access.add(
    "mailbox-access-outsiders", "Outside people", "People from outside who can open or send from a mailbox",
    "Guests and outside addresses. Remove any nobody can explain.",
    only={"account": ["Guest", "Outside the organisation"]},
    but={"access": ["See who has access", "Linked to an account in another organisation"]},
    words="external permissions", also=("guest-access",),
)  # fmt: skip
access.add(
    "mailbox-access-blocked", "Blocked accounts", "Mailbox access held by blocked accounts",
    "It comes back if the account does. Tidy it up.", only={"account": "Sign-in blocked"},
    words="leavers disabled permissions",
)  # fmt: skip
access.add(
    "mailbox-send-as", "Send as", "Who can send as another mailbox",
    "The message looks as if the mailbox itself sent it.", only={"access": "Send as"}, words="permissions impersonate",
)  # fmt: skip
access.add(
    "mailbox-send-on-behalf", "Send on behalf", "Who can send on behalf of another mailbox",
    "The person reading it sees both names.", only={"access": "Send on behalf"}, words="permissions delegates",
)  # fmt: skip

holders = topic("mailbox-access").family(
    "Access by person", "Each person, and the mailboxes they can get into.", "mailbox-permissions", "by-person"
)
holders.add(
    "mailbox-access-people", "All", "Mailboxes each person can get into", "Besides their own.",
    words="permissions delegates",
)  # fmt: skip
holders.add(
    "mailbox-access-most", "Five or more", "People who can get into five or more mailboxes",
    "The accounts that would do the most harm if taken over.", least={"mailboxes": 5}, sort="-mailboxes",
    words="permissions many",
)  # fmt: skip

shared = topic("shared-mailboxes").family(
    "Shared mailboxes", "Shared, room and equipment mailboxes.", "shared-mailboxes", "shared-and-resource-mailboxes"
)
shared.add(
    "shared-mailboxes", "All", "Shared, room and equipment mailboxes", "Every mailbox no one person owns.",
    words="resource",
)  # fmt: skip
shared.add(
    "shared-mailboxes-sign-in", "Can be signed in to", "Shared mailboxes with sign-in left on",
    "Nobody needs its password. Block sign-in: people keep their access.",
    only={"sign-in-allowed": "Yes", "flag": ["high", "medium"]}, sort="-last-sign-in", words="login enabled password",
)  # fmt: skip
shared.add(
    "shared-mailboxes-signed-in", "Signed in to lately", "Shared mailboxes signed in to in the last 30 days",
    "Somebody is using its password. Give them access instead, then block it.", only={"flag": "high"},
    sort="-last-sign-in", words="login password",
)  # fmt: skip
shared.add(
    "shared-mailboxes-licensed", "With a licence", "Shared mailboxes with a licence",
    "Most don't need one. Check the size and any hold first.", only={"type": "Shared", "licensed": "Yes"},
    show=("licensed",), sort="-size", words="money", also=("waste",),
)  # fmt: skip
shared.add(
    "rooms-and-equipment", "Rooms, equipment", "Rooms and equipment people can book", "What's set up for booking.",
    only={"type": ["Room", "Equipment"]}, words="meeting resource calendar room booking not accepting bookings",
)  # fmt: skip

# -- Mailboxes: forwarding, rules and replies ----------------------------------------------------

forwarding = topic("forwarding").family(
    "Forwarding", "Mail that leaves a mailbox by itself, by a setting or a rule.", "mailboxes", "forwarding"
)
forwarding.add(
    "forwarding", "All", "Every mailbox that forwards mail", "By the mailbox's setting or an inbox rule.",
    words="redirect copy",
)  # fmt: skip
forwarding.add(
    "forwarding-outside", "Outside", "Mail forwarded outside the organisation",
    "Ask each person why. Intruders do this too.", only={"outside-the-organisation": "Yes"},
    words="external redirect leak",
)  # fmt: skip
forwarding.add(
    "forwarding-gets-out", "Gets through", "Outside forwarding that nothing blocks",
    "This mail is leaving now, or could be. Stop any nobody agreed.",
    only={"reaches-outside": ["Yes", "If its policy allows", "Unknown"]}, words="external allowed leak",
)  # fmt: skip
forwarding.add(
    "forwarding-blocked", "Blocked", "Outside forwarding that's set up but blocked",
    "Somebody set it up and it bounces. Find out why, then remove it.", only={"reaches-outside": "No: blocked"},
    words="external not working",
)  # fmt: skip
forwarding.add(
    "forwarding-colleagues", "To colleagues", "Mail forwarded to colleagues", "Who is covering whose mail.",
    only={"outside-the-organisation": "No"}, words="internal cover",
)  # fmt: skip
forwarding.add(
    "forwarding-no-copy", "No copy kept", "Forwarding that keeps no copy",
    "Nothing stays in the mailbox to look back at.", only={"keeps-a-copy": "No"}, words="redirect missing mail",
)  # fmt: skip
forwarding.add(
    "forwarding-policy", "What's allowed", "Is forwarding outside allowed?",
    "The settings that decide it. The strictest one wins.", table="what-stops-forwarding",
    words="outbound spam policy remote domain", also=("mail-settings",),
)  # fmt: skip

rules = topic("inbox-rules").family(
    "Inbox rules", "Rules people, or intruders, have set up in a mailbox.", "inbox-rules", "all-inbox-rules"
)
rules.add("inbox-rules-all", "All", "Every inbox rule", "What each rule looks for, and what it does.", words="outlook")
rules.add(
    "inbox-rules-delete", "Delete mail", "Inbox rules that delete mail", "Mail thrown away before anybody sees it.",
    has={"actions": "delete"}, words="missing mail",
)  # fmt: skip
rules.add(
    "inbox-rules-outside", "Send outside", "Inbox rules that send mail outside",
    "Check each one with the person whose mailbox it is.", table="rules-that-send-mail-elsewhere",
    only={"outside-the-organisation": "Yes"}, words="forward redirect external",
)  # fmt: skip
rules.add(
    "inbox-rules-colleagues", "Send to colleagues", "Inbox rules that send mail to colleagues",
    "Who gets copies of whose mail.", table="rules-that-send-mail-elsewhere",
    only={"outside-the-organisation": "No"}, words="forward redirect internal",
)  # fmt: skip

odd = topic("inbox-rules").family(
    "Suspicious inbox rules", "Rules like the ones intruders make.", "inbox-rules", "rules-to-check"
)
odd.add(
    "inbox-rules-to-check", "All", "Inbox rules worth checking", "Each says why. Ask the person if they made it.",
    words="suspicious malicious hacked", also=("risky-people",),
)  # fmt: skip
odd.add(
    "inbox-rules-hide", "Hide mail", "Suspicious inbox rules that move mail out of sight",
    "Moved to a folder nobody looks in, so warnings and replies go unseen.", has={"why-it-stands-out": "moves"},
    words="rss archive folder",
)  # fmt: skip
odd.add(
    "inbox-rules-money", "Money, passwords", "Inbox rules that pick out money or password mail",
    "How payment fraud is hidden. Check these today.", has={"why-it-stands-out": "mentioning"},
    words="invoice payment bank fraud bec",
)  # fmt: skip
odd.add(
    "inbox-rules-blank-name", "Hardly a name", "Suspicious inbox rules with hardly a name",
    "Called something like “.”, so nobody notices them.", has={"why-it-stands-out": "deliberately blank"},
    words="dot unnamed",
)  # fmt: skip

away = topic("auto-replies").family(
    "Automatic replies", "Out-of-office replies that are on or coming up.", "auto-replies",
    "mailboxes-with-an-automatic-reply",
)  # fmt: skip
away.add(
    "auto-replies", "All", "Who has an automatic reply", "On now, coming up, or just ended.",
    words="out of office ooo holiday away vacation still on",
)  # fmt: skip
away.add(
    "auto-replies-coming-up", "Coming up", "Automatic replies set to start later", "Who will be away next.",
    only={"state": "Scheduled"}, sort="from", words="out of office ooo holiday",
)  # fmt: skip
away.add(
    "auto-replies-left-on", "On over a month", "Automatic replies left on for over a month",
    "Probably forgotten, or a leaver's.", only={"state": "On"}, age={"first-seen-on": "gt30"},
    show=("first-seen-on", "account"), sort="first-seen-on", words="out of office ooo old holiday vacation still on",
)  # fmt: skip
away.add(
    "auto-replies-everyone", "To anybody outside", "Automatic replies that go to anybody outside",
    "Strangers and spammers learn who is away, and who to try instead.",
    only={"replies-outside-the-organisation": "Everyone"}, words="out of office ooo external",
)  # fmt: skip

# -- Mailboxes: distribution lists ---------------------------------------------------------------

lists = topic("mail-lists").family(
    "Distribution lists", "Every list, its owners, members and use.", "distribution-lists", "every-list"
)
lists.add("lists-all", "All", "All distribution lists", "Who owns each, and how much it's used.", words="groups dl")
lists.add(
    "lists-empty", "No members", "Distribution lists with nobody on them", "Mail sent here reaches no one.",
    only={"members": "0"}, words="empty groups dl",
)  # fmt: skip
lists.add(
    "lists-one-member", "One member", "Distribution lists with one person on them",
    "An extra address on their mailbox does the same job.", only={"members": "1"}, words="groups dl single",
)  # fmt: skip
lists.add(
    "lists-no-owner", "No owner", "Distribution lists without an owner",
    "Nobody here answers for who is on it, or only leavers do.", table="lists-that-need-attention",
    only={"why": ["No owner", "Only leavers own it"]}, words="ownerless groups dl",
)  # fmt: skip
lists.add(
    "lists-outside-members", "Outside members", "Distribution lists with people from outside",
    "Mail to these leaves the organisation.", least={"external-members": 1}, sort="-external-members",
    words="external contacts groups dl", also=("outside-people",),
)  # fmt: skip
lists.add(
    "lists-open-outside", "Open to anybody", "Distribution lists anybody outside can write to",
    "One message from a stranger reaches everyone on it.", only={"accepts-mail-from-outside": "Yes"},
    sort="-members", words="external senders groups dl spam",
)  # fmt: skip
lists.add(
    "lists-busiest", "Busiest", "Distribution lists that get the most mail", "Over the last 30 days.",
    least={"mail-in-the-last-30-days": 1}, sort="-mail-in-the-last-30-days", words="most used groups dl",
)  # fmt: skip
lists.add(
    "lists-hidden", "Hidden", "Distribution lists hidden from the address book",
    "People can write to it only if they know its address.", only={"hidden-from-address-list": "Yes"},
    words="gal groups dl",
)  # fmt: skip
lists.add(
    "lists-give-access", "Also give access", "Distribution lists that also give access",
    "Mail-enabled security groups: joining the list can open files too.", only={"type": "Mail-enabled security"},
    show=("type",), words="mail enabled security groups dl",
)  # fmt: skip
lists.add(
    "lists-leaver-owned", "Only leavers own it", "Distribution lists only leavers own",
    "Give each one a new owner.", table="lists-that-need-attention", only={"why": "Only leavers own it"},
    words="owner left groups dl", also=("leavers",),
)  # fmt: skip
lists.add(
    "lists-unused", "No mail lately", "Distribution lists nobody writes to",
    "No mail for as long as we've watched, up to 90 days. Probably safe to remove.",
    table="lists-that-need-attention", has={"why": "No mail in"}, words="unused stale groups dl",
)  # fmt: skip

members = topic("mail-lists").family(
    "List members", "Who is on each list.", "distribution-lists", "members"
)  # fmt: skip
members.add("list-members", "All", "Who is on each distribution list", "A row for each member.", words="groups dl distribution group members")
members.add(
    "lists-inside-lists", "Lists inside lists", "Lists and groups inside distribution lists",
    "Everybody on the inner one gets this mail too.",
    only={"member-type": ["List", "Security group", "Dynamic list", "Microsoft 365 group"]}, words="nested groups dl",
)  # fmt: skip

# -- Mailboxes: phones and mail apps -------------------------------------------------------------

phones = topic("mail-apps").family(
    "Phones that sync mail", "Every phone and tablet with company mail on it.", "mobile-devices", "every-device"
)
phones.add(
    "mail-phones", "All", "Phones and tablets with company mail", "Whose it is, and when it last synced.",
    words="mobile activesync devices phone not getting email sync iphone android",
)  # fmt: skip
phones.add(
    "mail-phones-leavers", "Sign-in blocked", "Phones still linked to blocked accounts",
    "Usually leavers. Mail already on the phone stays there until it's wiped.", only={"account": "Sign-in blocked"},
    sort="-last-synced", words="mobile activesync leavers", also=("leavers",),
)  # fmt: skip
phones.add(
    "mail-phones-held", "Blocked or waiting", "Phones blocked or waiting for approval",
    "Why somebody's phone gets no mail.", only={"access": ["Blocked", "Waiting for approval", "Being checked"]},
    words="mobile quarantined activesync phone not getting email sync iphone android",
)  # fmt: skip
phones.add(
    "mail-phones-old", "Not synced, 90 days", "Phones that haven't synced mail for 90 days",
    "Replaced or lost. Clear them out.", age={"last-synced": "gt90"}, sort="last-synced",
    words="mobile stale activesync inactive",
)  # fmt: skip
phones.add(
    "mail-phones-new", "New this month", "Phones first linked to mail in the last 30 days",
    "One nobody recognises may be an intruder's.", age={"first-synced": "lt30"}, show=("first-synced",),
    sort="-first-synced", words="mobile activesync added",
)  # fmt: skip
phones.add(
    "mail-phones-built-in-app", "Built-in mail app", "Phones using their own mail app",
    "Outlook can be protected and wiped by itself. These apps can't.",
    only={"app": "Mail app (ActiveSync)"}, words="mobile apple mail gmail native",
)  # fmt: skip
phones.add(
    "mail-phones-no-mailbox", "Mailbox gone", "Phones left over from deleted mailboxes", "Safe to tidy away.",
    only={"account": "Mailbox no longer exists"}, words="mobile orphaned activesync",
)  # fmt: skip

outlooks = topic("mail-apps").family(
    "Outlook versions", "Which Outlook people use on Windows and Mac.", "mail-apps", "outlook-versions",
    also=("office-apps",),
)  # fmt: skip
outlooks.add("outlook-versions", "All", "Outlook versions in use", "How many people are on each.", words="2016 2019")
outlooks.add(
    "outlook-unsupported", "Out of support", "People on an Outlook that's out of support",
    "It gets no security fixes. The licence may include a newer one.", table="people-on-an-unsupported-outlook",
    words="old 2016 2019 upgrade",
)  # fmt: skip

apps = topic("mail-apps").family(
    "Mail apps people use", "What each person reads their mail with.", "mail-apps", "everyone-s-mail-apps"
)
apps.add("mail-apps-people", "All", "Mail apps each person uses", "In the last 30 days.", words="outlook web phone")
apps.add(
    "mail-apps-web-only", "Only in a browser", "People who only read mail in a browser",
    "They may not need a licence with the desktop apps.",
    only={"outlook-on-the-web": "Yes", "outlook-for-windows": "", "outlook-for-mac": "", "outlook-mobile": "",
          "other-apps": ""},
    words="webmail owa", also=("waste",),
)  # fmt: skip
apps.add(
    "mail-apps-not-outlook", "Not Outlook", "People using a mail app that isn't Outlook",
    "Apple Mail, or a phone's own app.", only={"other-apps": ["Mail for Mac", "Other mobile mail apps"]},
    words="apple gmail samsung third party",
)  # fmt: skip
apps.add(
    "mail-apps-pop-imap", "POP or IMAP", "People still reading mail with POP or IMAP",
    "Move them to Outlook before you turn these off.", table="pop-imap-and-smtp-apps", only={"uses": ["POP", "IMAP"]},
    words="old protocols thunderbird", also=("older-sign-ins",),
)  # fmt: skip

ways = topic("mail-apps").family(
    "Older ways in", "Which mailboxes allow older ways of connecting, and what uses them.", "legacy-auth",
    "what-each-mailbox-allows", also=("older-sign-ins",),
)  # fmt: skip
ways.add(
    "mailbox-ways-in", "All", "Older ways in that each mailbox allows", "SMTP AUTH, POP and IMAP.",
    words="legacy authentication protocols",
)  # fmt: skip
ways.add(
    "mailboxes-smtp-auth", "SMTP AUTH on", "Mailboxes that can send with SMTP AUTH",
    "A password alone can send mail. Leave it on only for what needs it.",
    only={"smtp-auth": ["On", "On (organisation default)"]}, words="legacy authentication printer scanner",
)  # fmt: skip
ways.add(
    "mailboxes-smtp-auth-unused", "On, not used", "Mailboxes with SMTP AUTH on that don't use it",
    "Nothing has used it lately, so turn it off here first.",
    only={"smtp-auth": ["On", "On (organisation default)"], "used-smtp-auth-recently": "No"},
    words="legacy authentication",
)  # fmt: skip
ways.add(
    "smtp-auth-senders", "What uses SMTP AUTH", "What sends mail with SMTP AUTH",
    "Printers, scanners and apps that stop when it's turned off.", table="legacy-sign-ins-in-the-last-30-days",
    only={"client": "Authenticated SMTP"}, sort="-last-success", words="legacy authentication device printer printers scanner scan to email copier app sending",
)  # fmt: skip

# -- Email security: threats ---------------------------------------------------------------------

caught = topic("mail-threats").family(
    "Threats caught", "Phishing, malware and spam that was stopped.", "email-threats", "how-it-was-caught"
)
caught.add(
    "threats-how-caught", "How it was caught", "How bad mail was caught", "Which protection is doing the work.",
    words="phishing malware spam detection",
)  # fmt: skip
caught.add(
    "threats-sent-from-here", "Sent from here", "Bad mail sent from inside the organisation",
    "An account here may have been taken over. Find it.", table="where-it-was-going",
    only={"mail": ["Going out", "Between people here"]}, words="outbound phishing spam compromised",
)  # fmt: skip

targets = topic("mail-threats").family(
    "Quarantined mail by person", "And who attackers go for most.", "quarantine", "most-targeted-people"
)
targets.add("quarantine-people", "All", "Quarantined mail for each person", "Everything held, spam included.")
targets.add(
    "most-targeted-people", "Most targeted", "People attackers go for most",
    "Phishing and malware only. Check these people have strong MFA.", least={"threats": 1}, sort="-threats", top=25,
    words="phishing malware attacked victims", also=("risky-people",),
)  # fmt: skip

held = topic("mail-threats").family(
    "Quarantine", "What's held, what was let go, and who is waiting.", "quarantine", "waiting-for-release"
)
held.add(
    "quarantine-waiting", "Waiting", "Quarantined messages people have asked for",
    "Somebody is waiting for an answer before it's deleted.", words="release request email mail stuck in quarantine blocked held missing",
)  # fmt: skip
held.add(
    "quarantine-waiting-threats", "Waiting, risky", "Release requests for phishing or malware",
    "Check the sender before you let it go.",
    only={"why-it-was-held": ["High confidence phishing", "Phishing", "Malware"]}, words="quarantine approve",
)  # fmt: skip
held.add(
    "quarantine-released-threats", "Threats let go", "Phishing or malware released from quarantine",
    "Make sure each was held by mistake.", table="phishing-and-malware-released", words="allowed approved",
)  # fmt: skip
held.add(
    "quarantine-reasons", "Why it's held", "Quarantined mail by reason", "How much is held, and what for.",
    table="quarantined-by-kind", words="spam bulk phishing malware",
)  # fmt: skip

links = topic("mail-threats").family(
    "Dangerous links", "Links Microsoft judged dangerous, and who clicked.", "email-threats", "dangerous-links-clicked"
)
links.add("links-clicked", "All", "Dangerous links people clicked", "Most were stopped. Each says what happened.",
    words="who clicked a phishing link")
links.add(
    "links-went-on", "May have gone on", "People who may have got past a link warning",
    "Ask what they typed, change their password, and check their sign-ins.",
    only={"what-happened": ["Blocked, but may have gone on", "Went on before the check finished"]},
    words="clicked through phishing", also=("risky-people",),
)  # fmt: skip

# -- Email security: protection ------------------------------------------------------------------

policies = topic("mail-protection").family(
    "Protection policies", "Spam, phishing, malware, link and attachment policies.", "mail-protection",
    "protection-policies",
)  # fmt: skip
policies.add(
    "mail-policies", "All", "Every email protection policy", "Who each covers, and what it does.",
    words="anti-spam anti-phishing anti-malware safe links attachments",
)  # fmt: skip
policies.add(
    "mail-policies-preset", "Preset", "Email policies from Microsoft's presets",
    "Standard or Strict, which Microsoft keeps up to date.", only={"preset": ["Standard", "Strict"]},
    words="preset security policies",
)  # fmt: skip
policies.add(
    "mail-policies-problems", "To fix", "Email policies and rules with something to fix",
    "What each one lets through, worst first.", table="needs-attention", words="gaps weak attention",
)  # fmt: skip

weaker = topic("mail-protection").family(
    "Below Microsoft's advice", "Settings weaker than Microsoft recommends.", "email-threats",
    "weaker-than-microsoft-recommends",
)  # fmt: skip
weaker.add(
    "mail-settings-weaker", "All", "Email settings weaker than Microsoft recommends",
    "Its Standard and Strict levels beside what's set now.", words="configuration analyzer baseline",
)  # fmt: skip
weaker.add(
    "mail-settings-below-standard", "Below Standard", "Email settings below Microsoft's Standard level",
    "What Microsoft advises for most people. Start here.", only={"flag": ["medium", "low"]},
    words="configuration analyzer baseline",
)  # fmt: skip

past = topic("mail-exceptions").family(
    "Allowed past the filter", "Senders, links and files somebody let through.", "email-threats",
    "allowed-past-the-filter",
)  # fmt: skip
past.add(
    "mail-allowed", "All", "What the allow list lets past the email filter",
    "Mail from these skips checks. Keep it short.",
    words="allow list whitelist tenant",
)  # fmt: skip
past.add(
    "mail-allowed-domains", "Whole domains", "Whole domains allowed past the email filter",
    "Anybody at that domain gets through. Allow the one address instead.",
    only={"what-to-check": "A whole domain: allow the one address you need instead"}, words="allow list whitelist",
)  # fmt: skip
past.add(
    "mail-allowed-no-end", "No end date", "Email exceptions with no end date",
    "Give each one an end, or remove it.", only={"ends": "No end date found"}, words="allow list whitelist forever",
)  # fmt: skip

# -- Email security: phishing tests --------------------------------------------------------------

tests = topic("phishing-tests").family(
    "Phishing tests", "Every test sent, and how people did.", "phishing-training", "simulations"
)
tests.add(
    "phishing-tests", "All", "Phishing tests and their results", "How many fell for each, and how many reported it.",
    words="simulations attack training",
)  # fmt: skip
tests.add(
    "phishing-tests-people", "Each person", "How each person did in phishing tests",
    "Across every test in the last 12 months.", table="everyone-tested", words="simulations results",
)  # fmt: skip
tests.add(
    "phishing-tests-fell", "Fell for one", "People who fell for a phishing test",
    "They gave away a password or opened the attachment.", table="everyone-tested", least={"fell-for": 1},
    sort="-fell-for", words="simulations compromised",
)  # fmt: skip
tests.add(
    "phishing-tests-repeat", "Keep falling", "People who keep falling for phishing tests",
    "Two or more. A conversation helps more than another test.", table="people-who-keep-falling-for-simulations",
    words="simulations repeat offenders", also=("risky-people",),
)  # fmt: skip
tests.add(
    "phishing-tests-reporters", "Reported one", "People who report phishing tests",
    "They do the right thing. Thank them.", table="everyone-tested", least={"reported": 1}, sort="-reported",
    words="simulations",
)  # fmt: skip
tests.add(
    "phishing-training-to-do", "Training to do", "Phishing training people haven't finished",
    "Oldest first.", table="training-still-to-do", words="simulations overdue",
)  # fmt: skip

# -- Email security: domains ---------------------------------------------------------------------

domains = topic("mail-domains").family(
    "Email domains", "Whether anybody else can send as each domain.", "domains", "domains", also=("domains",)
)
domains.add(
    "mail-domains", "All", "Email health of every domain", "SPF, DMARC, DKIM and encrypted delivery at a glance.",
    words="dns spoofing spf dkim dmarc check email security of our domains deliverability",
)  # fmt: skip
domains.add(
    "mail-domains-spf", "SPF to fix", "Domains with a missing or faulty SPF record",
    "SPF says which servers may send for the domain.", only={"spf": ["Missing", "Weak", "Fail"]}, words="dns spoofing",
)  # fmt: skip
domains.add(
    "mail-domains-no-dmarc", "No DMARC", "Domains with no DMARC record",
    "Anybody can fake these, and the client never hears.", only={"dmarc": "Missing"}, words="dns spoofing",
)  # fmt: skip
domains.add(
    "mail-domains-dmarc-weak", "DMARC to fix", "Domains with a DMARC record that stops nothing",
    "Only watching, or faulty. Fakes are still delivered.", only={"dmarc": ["Weak", "Fail"]},
    words="dns spoofing p=none monitor",
)  # fmt: skip
domains.add(
    "mail-domains-dkim", "No DKIM", "Domains that don't sign their mail with DKIM",
    "Without DKIM, real mail is more likely to land in Junk.", only={"dkim": ["Missing", "Weak", "Fail"]},
    words="dns signing selectors not enabled off",
)  # fmt: skip
domains.add(
    "mail-domains-encryption", "Not encrypted", "Domains that don't insist on encrypted delivery",
    "MTA-STS makes other servers deliver mail encrypted.", only={"mta-sts": ["Missing", "Testing", "Off", "Fail"]},
    words="mta-sts tls dns",
)  # fmt: skip
domains.add(
    "mail-domains-tls-reports", "No TLS reports", "Domains not told when encryption fails",
    "TLS-RPT sends a daily report of failed deliveries.", only={"tls-rpt": ["Missing", "Fail"]},
    words="tls-rpt dns",
)  # fmt: skip
domains.add(
    "mail-domains-unused", "Unused, open", "Unused domains other people can send as",
    "They get no mail, so nobody notices. Lock each with two DNS records.",
    only={"receives-mail-via": "Doesn't receive mail"}, but={"what-to-fix": "Nothing"}, words="parked dns spoofing",
)  # fmt: skip
domains.add(
    "mail-domains-records", "Published records", "Mail records each domain publishes",
    "As they were in DNS at the last reading.", table="published-records", words="mx spf dmarc txt dns",
)  # fmt: skip

# -- Email security: rules, connectors and traffic -----------------------------------------------

flow = topic("mail-rules").family(
    "Mail flow rules", "Rules all mail goes through.", "mail-protection", "mail-flow-rules"
)  # fmt: skip
flow.add("flow-rules", "All", "Every mail flow rule", "In the order they run.", words="transport exchange")
flow.add(
    "flow-rules-outside", "Send outside", "Mail flow rules that send mail outside",
    "Copies or redirects to another organisation. Check it was agreed.", only={"sends-outside": "Yes"},
    words="transport bcc redirect external",
)  # fmt: skip
flow.add(
    "flow-rules-skip-filter", "Skip the filter", "Mail flow rules that skip the spam filter",
    "Mail that matches isn't checked for spam.", has={"then": "Skips spam filtering"},
    words="transport scl bypass whitelist",
)  # fmt: skip
flow.add(
    "flow-rules-exceptions", "With exceptions", "Mail flow rules with exceptions", "Who or what each rule leaves out.",
    but={"except-if": ""}, words="transport except",
)  # fmt: skip
flow.add(
    "flow-rules-approval", "Need approval", "Mail flow rules that hold mail for approval",
    "Why a message is waiting, and who can let it go.", has={"then": "Holds it for approval"},
    words="transport moderation",
)  # fmt: skip
flow.add(
    "flow-rules-encrypt", "Encrypt", "Mail flow rules that encrypt mail", "Which mail is encrypted by itself.",
    has={"then": "Encrypts it"}, words="transport encryption ome",
)  # fmt: skip
flow.add(
    "flow-rules-off", "Off or testing", "Mail flow rules that are off or only testing",
    "Somebody may think these are working.", only={"on": ["No", "Testing"]}, words="transport disabled",
)  # fmt: skip

joins = topic("connectors").family(
    "Connectors", "How mail comes and goes other than directly.", "mail-protection", "connectors"
)
joins.add("connectors", "All", "Every mail connector", "Filtering services, partners and your own servers.")
joins.add(
    "connectors-not-encrypted", "Not encrypted", "Connectors that don't insist on encryption",
    "Mail through these could travel unprotected.", only={"encryption": "Not required"}, words="tls",
)  # fmt: skip

traffic = topic("mail-traffic").family(
    "Mail traffic", "How much mail comes and goes, and what happens to it.", "mail-flow", "mail-per-domain"
)
traffic.add(
    "mail-by-domain", "By domain", "Mail for each domain", "Received, sent, held and failed.", words="volume statistics"
)
traffic.add(
    "mail-by-day", "By day", "Mail for each day", "Look here first when somebody says mail was slow or missing.",
    table="mail-per-day", words="volume statistics emails not arriving delayed missing slow",
)  # fmt: skip
traffic.add(
    "mail-sent-failed", "Sent and failed", "Days when mail sent out failed",
    "A few are wrong addresses. A sudden jump isn't.", table="mail-per-day", only={"direction": "Sent"},
    least={"failed": 1}, sort="-failed", words="bounced undelivered ndr bouncing emails not arriving",
)  # fmt: skip
traffic.add(
    "mail-most-spam", "Most spam", "People sent the most spam", "Their address is on spammers' lists.",
    table="top-spam-recipients", words="junk recipients",
)  # fmt: skip
