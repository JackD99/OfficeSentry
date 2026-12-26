"""Email reports that need more than one detail report's rows (``mail_tables.py``): mailboxes and access with whose they
are, everything that sends mail on, inbox rules, lists, phones and attacks by person."""

from __future__ import annotations

from .categories import topic

# -- Mailboxes and access, joined up (mail_tables.py) --------------------------------------------

LIST, PEOPLE, SENT_ON = "mailbox-list", "mailbox-access-people", "mail-sent-on"

boxes = topic("mailboxes").family("Every mailbox", "Whose each mailbox is, and how it's set up.", LIST, "every-mailbox")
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
    "Mailboxes counted", "How many there are of each sort, and what they hold.", LIST, "mailboxes-of-each-type"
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

limits = topic("mailbox-size").family(
    "Size limits", "Limits that aren't what most mailboxes have.", LIST, "every-mailbox"
)
limits.add(
    "mailboxes-smaller-limit", "Smaller than usual", "Mailboxes with a smaller size limit than most",
    "Set by hand, or by a smaller licence. They'll fill up first.", only={"limit": "Smaller"},
    show=("stops-sending-at", "licensed"), words="quota",
)  # fmt: skip
limits.add(
    "mailboxes-larger-limit", "Larger than usual", "Mailboxes with a larger size limit than most",
    "Often a bigger licence. Check it's still needed.", only={"limit": "Larger"},
    show=("stops-sending-at", "licensed"), words="quota",
)  # fmt: skip

openers = topic("shared-mailboxes").family(
    "Who looks after them", "How many people can open each shared mailbox.", LIST, "every-mailbox",
    also=("mailbox-access",),
)  # fmt: skip
openers.add(
    "shared-mailboxes-nobody", "Nobody", "Shared mailboxes nobody can open",
    "Mail arrives and nobody sees it. Give somebody access, or remove it.",
    only={"type": "Shared", "people-who-can-open-it": "0"}, show=("people-who-can-open-it", "forwards-to"),
    words="unread orphaned full access",
)  # fmt: skip
openers.add(
    "shared-mailboxes-one-person", "One person", "Shared mailboxes only one active person can open",
    "If they leave, nobody can get in. Add somebody else.",
    only={"type": "Shared", "of-them-still-active": "1"}, show=("who-can-open-it", "of-them-still-active"),
    words="single full access",
)  # fmt: skip
openers.add(
    "mailboxes-many-people", "Five or more", "Mailboxes five or more people can open",
    "Check they all still need it.", least={"people-who-can-open-it": 5},
    show=("people-who-can-open-it", "who-can-open-it"), sort="-people-who-can-open-it", words="too many full access",
)  # fmt: skip
openers.add(
    "booking-pages", "Booking pages", "Mailboxes behind booking pages", "Microsoft Bookings makes one for each page.",
    only={"type": "Booking page"}, show=("name",), words="bookings scheduling calendar",
)  # fmt: skip

crowded = topic("inbox-rules").family("Rules in each mailbox", "How many rules each has.", LIST, "every-mailbox")
crowded.add(
    "mailboxes-most-rules", "Ten or more", "Mailboxes with ten or more inbox rules",
    "More than anybody can follow. Start here when mail goes missing.", least={"inbox-rules": 10},
    show=("inbox-rules",), sort="-inbox-rules", words="many too many",
)  # fmt: skip

reach = topic("mailbox-access").family(
    "Access worth checking", "Access that goes further than it looks.", PEOPLE, "who-can-get-into-which-mailbox"
)
reach.add(
    "mailbox-access-to-admins", "An admin's mailbox", "People who can get into an admin's mailbox",
    "They could read a password reset sent to the admin. Remove it.", only={"mailbox-belongs-to-an-admin": "Yes"},
    show=("mailbox-owner-s-roles",), words="privileged delegates permissions", also=("ways-to-admin",),
)  # fmt: skip
reach.add(
    "mailbox-access-by-admins", "Held by admins", "Admins with access to other people's mailboxes",
    "Many were for one job. Take away the ones that are finished.", only={"admin": "Yes"}, show=("admin-roles",),
    words="privileged permissions", also=("admins",),
)  # fmt: skip
reach.add(
    "mailbox-access-no-mfa", "Without MFA", "People without MFA who can get into other mailboxes",
    "One guessed password opens every mailbox here. Set up MFA for them first.",
    only={"mfa": "No", "account": "Active"}, show=("mfa",), words="weak permissions", also=("mfa",),
)  # fmt: skip
reach.add(
    "mailbox-access-departments", "Another department", "People who can get into another department's mailboxes",
    "People's own mailboxes only. Check each one was agreed.", only={"same-department": "No"},
    show=("mailbox-s-department", "their-department"), words="team permissions",
)  # fmt: skip
reach.add(
    "mailbox-access-groups", "Through a group", "Mailbox access given to a group",
    "Everybody in the group gets in, and anybody added later.", only={"who-that-is": "Group"},
    show=("people-in-the-group",), words="security distribution list permissions",
)  # fmt: skip
reach.add(
    "mailbox-access-odd-rights", "Unusual rights", "People who can change or delete a mailbox they don't own",
    "Changing its access or owner lets them open it. Remove any you can't explain.", but={"other-rights": ""},
    show=("other-rights",), words="changeowner changepermission permissions",
)  # fmt: skip
reach.add(
    "mailbox-access-cant-send", "Can't send", "People who can open a shared mailbox but not send from it",
    "They'll say they can't reply. Add Send as if they should.",
    only={"what-s-missing": "Can't send from it", "mailbox-type": "Shared", "account": "Active"},
    show=("what-s-missing",), words="permissions reply missing send as",
)  # fmt: skip
reach.add(
    "mailbox-access-cant-open", "Can't open", "People who can send from a mailbox but not open it",
    "They won't see the answers. Fine for a system, odd for a person.", only={"what-s-missing": "Can't open it"},
    show=("what-s-missing",), words="permissions send as replies",
)  # fmt: skip
reach.add(
    "lists-send-as", "As a list", "Who can send as a distribution list",
    "Their message looks as if the whole list sent it.", table="who-can-send-as-a-distribution-list",
    words="permissions impersonate groups dl", also=("mail-lists",),
)  # fmt: skip

leaves = topic("forwarding").family(
    "Every way mail is sent on", "Settings, inbox rules and mail flow rules together.", SENT_ON, "what-sends-mail-on"
)
leaves.add(
    "mail-sent-on", "All", "Everything that sends mail on by itself", "Nobody presses Send for any of these.",
    words="forwarding redirect copy bcc transport",
)  # fmt: skip
leaves.add(
    "mail-sent-to-personal", "Personal addresses", "Mail sent on to Gmail, Outlook.com and the like",
    "Company mail in an account nobody here controls.", only={"who-that-is": "Personal address", "on": "Yes"},
    words="forwarding hotmail yahoo icloud home leak",
)  # fmt: skip
leaves.add(
    "mail-sent-on-leavers", "From leavers", "Mail sent on from blocked accounts",
    "Agree an end date for each, or it goes on for ever.",
    only={"account": "Sign-in blocked", "mailbox-type": "User", "on": "Yes"}, words="forwarding left",
    also=("leavers",),
)  # fmt: skip
leaves.add(
    "mail-sent-to-leavers", "To a blocked account", "Mail sent on to somebody whose sign-in is blocked",
    "Nobody reads it there. Point it at somebody who works here.",
    only={"their-account": "Sign-in blocked", "on": "Yes"}, words="forwarding left lost", also=("leavers",),
)  # fmt: skip
leaves.add(
    "mail-sent-nowhere", "Address not found", "Forwarding to somebody Exchange can't find",
    "This mail may be lost. Set it again, or turn it off.", only={"their-account": "Not found by Exchange"},
    words="forwarding broken missing deleted",
)  # fmt: skip
leaves.add(
    "mail-sent-on-chains", "Passed on again", "Forwarding that passes through more than one mailbox",
    "See where it really ends up, or whether it goes in a circle.", least={"steps": 2},
    show=("steps", "ends-up-at"), sort="-steps", words="forwarding chain loop",
)  # fmt: skip
leaves.add(
    "mail-sent-on-admins", "Admins' mail", "Admin accounts that send their mail on",
    "Password resets go with it. Stop these.", only={"admin": "Yes", "on": "Yes"}, show=("admin-roles",),
    words="forwarding privileged", also=("ways-to-admin",),
)  # fmt: skip
leaves.add(
    "mail-sent-on-domains", "By outside domain", "Outside domains that get this client's mail",
    "Ask what each one is for.", table="outside-domains-that-get-mail-sent-on",
    words="forwarding organisations external", also=("other-organisations",),
)  # fmt: skip

whose_rules = topic("inbox-rules").family(
    "Rules and whose they are", "Each rule beside its mailbox and who it sends to.", "inbox-rules-people",
    "each-inbox-rule",
)  # fmt: skip
whose_rules.add(
    "inbox-rules-admins", "Admins", "Inbox rules in admins' mailboxes",
    "Intruders hide their tracks here first. Know what each one is for.", only={"admin": "Yes"},
    show=("admin-roles",), words="privileged", also=("admins",),
)  # fmt: skip
whose_rules.add(
    "inbox-rules-shared", "Shared mailboxes", "Inbox rules in shared mailboxes",
    "Why shared mail ends up somewhere odd.", only={"mailbox-type": "Shared"}, words="moved missing",
    also=("shared-mailboxes",),
)  # fmt: skip
whose_rules.add(
    "inbox-rules-all-mail", "All mail", "Inbox rules that act on every message",
    "They look for nothing, so they catch everything.", only={"acts-on-all-mail": "Yes"}, words="no conditions",
)  # fmt: skip
whose_rules.add(
    "inbox-rules-hide-warnings", "Hide warnings", "Inbox rules that hide security warnings",
    "Mail about passwords, sign-ins or phishing, moved or deleted. Some only tidy up. Ask.",
    but={"warnings-it-hides": ""}, show=("warnings-it-hides",), words="microsoft alerts bounce hacked",
    also=("risky-people",),
)  # fmt: skip
whose_rules.add(
    "inbox-rules-same", "In several mailboxes", "The same inbox rule in several mailboxes",
    "Set up by IT, or by an intruder with more than one account.", least={"mailboxes-with-the-same-rule": 2},
    show=("mailboxes-with-the-same-rule",), sort="rule", words="duplicate identical campaign",
)  # fmt: skip
whose_rules.add(
    "inbox-rules-to-leavers", "To a blocked account", "Inbox rules that send mail to a blocked account",
    "Nobody reads it there. Change or remove the rule.", only={"sends-to-a-blocked-account": "Yes"},
    show=("sends-to",), words="forward redirect left", also=("leavers",),
)  # fmt: skip
whose_rules.add(
    "inbox-rules-broken", "Broken", "Inbox rules that have stopped working",
    "Often the folder or person has gone. Remake or remove it.", only={"broken": "Yes"}, show=("broken",),
    words="error",
)  # fmt: skip
whose_rules.add(
    "inbox-rules-stop-others", "Stop later rules", "Inbox rules that stop the ones after them",
    "Why somebody's other rule never runs.", least={"rules-it-stops": 1}, show=("order", "rules-it-stops"),
    sort="-rules-it-stops", words="stop processing more rules order",
)  # fmt: skip

on_lists = topic("mail-lists").family(
    "Lists by person", "What each person is on, and owns.", "list-people", "lists-by-person"
)
on_lists.add(
    "list-people", "All", "Which distribution lists each person is on", "All the group mail somebody gets.",
    words="membership groups dl",
)  # fmt: skip
on_lists.add(
    "list-people-owners", "Owners", "Who owns distribution lists", "Pass these on before somebody leaves.",
    least={"lists-they-own": 1}, sort="-lists-they-own", words="managers groups dl",
)  # fmt: skip
on_lists.add(
    "list-people-leavers", "Blocked accounts", "Blocked accounts still on distribution lists",
    "Take them off, so the list shows who really gets the mail.",
    only={"account": "Sign-in blocked", "who-that-is": "Mailbox"}, least={"lists-they-re-on": 1},
    words="left groups dl", also=("leavers",),
)  # fmt: skip
on_lists.add(
    "lists-joining", "Joining and approval", "Who can join each distribution list",
    "And whether mail to it waits for somebody.", table="joining-and-writing-to-each-list",
    words="settings moderation groups dl",
)  # fmt: skip
on_lists.add(
    "lists-anybody-joins", "Anybody can join", "Distribution lists anybody can add themselves to",
    "Fine for a social list. Not for one about pay.", table="joining-and-writing-to-each-list",
    only={"joining": "Anybody can join"}, words="open groups dl",
)  # fmt: skip
on_lists.add(
    "lists-approval", "Mail waits", "Distribution lists where mail waits for approval",
    "Why somebody's message hasn't arrived.", table="joining-and-writing-to-each-list",
    only={"mail-waits-for-approval": "Yes"}, words="moderated moderation groups dl",
)  # fmt: skip
on_lists.add(
    "lists-same-people", "Same people", "Distribution lists with the same people on them",
    "One list may do. Lists over 200 people aren't compared.", table="joining-and-writing-to-each-list",
    only={"same-people-as-another": "Yes"}, words="duplicate groups dl",
)  # fmt: skip

whose_phones = topic("mail-apps").family(
    "Phones and people", "How many phones each person has, and who shares one.", "mail-phones-people",
    "phones-and-who-uses-them",
)  # fmt: skip
whose_phones.add(
    "mail-phones-several", "Three or more", "People with three or more phones on their mail",
    "Old handsets still hold mail. Remove the ones they've replaced.", least={"phones-on-this-mailbox": 3},
    show=("phones-on-this-mailbox",), sort="mailbox", words="mobile devices many",
)  # fmt: skip
whose_phones.add(
    "mail-phones-shared", "Used by several", "Phones with more than one mailbox on them",
    "Fine for an assistant. Otherwise ask whose phone it is.", but={"others-using-it": ""},
    show=("others-using-it",), words="mobile devices shared",
)  # fmt: skip
whose_phones.add(
    "mail-phones-not-managed", "Not managed", "Phones with company mail that nobody manages",
    "No rules for a PIN, and no way to wipe the phone itself.", only={"managed": "No"}, show=("managed",),
    words="mobile devices intune mdm byod", also=("compliance",),
)  # fmt: skip
whose_phones.add(
    "mail-phones-wipes", "Wipes", "Phones somebody has asked to wipe",
    "Asked for, sent or done. Until it says Wiped, the mail is still there.", but={"wipe": ""},
    show=("wipe", "wipe-asked-for", "wiped-on"), sort="-wipe-asked-for", words="mobile lost stolen remote",
)  # fmt: skip

ATTACKS = "mail-attacks-people"
tried = topic("mail-threats").family(
    "People attackers try", "Phishing and malware by who it was sent to.", ATTACKS, "people-attackers-try"
)
tried.add(
    "attacked-people", "All", "Everybody sent phishing or malware", "With their MFA and admin roles beside them.",
    words="targeted victims quarantine",
)  # fmt: skip
tried.add(
    "attacked-people-no-mfa", "Without MFA", "People sent phishing who don't have MFA",
    "The easiest way in. Set up MFA for these first.", only={"mfa": "No"}, words="targeted weak quarantine",
    also=("mfa", "risky-people"),
)  # fmt: skip
tried.add(
    "attacked-admins", "Admins", "Admins sent phishing or malware",
    "Give them phishing-resistant MFA, and no mail on the admin account.", only={"admin": "Yes"},
    words="targeted privileged quarantine", also=("admins",),
)  # fmt: skip

why_held = topic("mail-threats").family(
    "Held mail in detail", "What was held for whom, why and when.", ATTACKS, "held-mail-by-person-and-reason"
)
why_held.add(
    "held-mail-people", "By person", "What was held for each person, and why", "A row for each reason.",
    words="quarantine spam bulk",
)  # fmt: skip
why_held.add(
    "held-mail-attachments", "Attachment type", "People whose attachments were held for their type",
    "Blocked file types such as .exe or .iso. Agree another way to send them.",
    only={"why-it-was-held": "Blocked attachment type"}, words="quarantine files extension",
)  # fmt: skip
why_held.add(
    "held-mail-own-rules", "Your own rules", "Mail held by a mail flow or data loss rule",
    "Your rules did this, not Microsoft's filter.",
    only={"why-it-was-held": ["Mail flow rule", "Data loss prevention"]}, words="quarantine transport dlp",
)  # fmt: skip
why_held.add(
    "held-mail-days", "By day", "Mail held each day, and why", "A sudden rise may be good mail held by mistake.",
    table="held-mail-by-day", words="quarantine spam trend",
)  # fmt: skip

daily = topic("mail-threats").family("Threats over time", "How much was caught each day.", ATTACKS, "caught-each-day")
daily.add(
    "threats-each-day", "Each day", "Phishing, malware and spam caught each day", "A jump can be an attack under way.",
    words="trend chart",
)  # fmt: skip
daily.add(
    "threats-worst-days", "Worst days", "Days when the most phishing was caught",
    "Match these with what people reported.",
    least={"phishing": 1}, sort="-phishing", top=10, words="attack peak",
)  # fmt: skip

clickers = topic("mail-threats").family(
    "People who click", "Who clicks dangerous links, and where they lead.", ATTACKS,
    "people-who-clicked-dangerous-links",
)  # fmt: skip
clickers.add(
    "link-clickers", "All", "People who clicked a dangerous link", "With their training and MFA beside them.",
    words="phishing safe links",
)  # fmt: skip
clickers.add(
    "link-clickers-repeat", "More than once", "People who clicked dangerous links more than once",
    "A short talk helps more than a warning.", least={"clicks": 2}, words="phishing safe links repeat",
    also=("risky-people",),
)  # fmt: skip
clickers.add(
    "link-clickers-old-password", "Same password since", "People who may have gone on, with the same password since",
    "Change it now, then check their sign-ins.", only={"password-changed-since": "No"},
    words="phishing safe links reset compromised", also=("risky-people", "passwords"),
)  # fmt: skip
clickers.add(
    "links-sites", "Sites", "Dangerous sites people were sent to", "Block these at the firewall too.",
    table="dangerous-sites-people-were-sent-to", words="domains links firewall dns",
)  # fmt: skip

own_limits = topic("mail-settings").family(
    "Limits on single mailboxes", "Mailboxes with rules of their own for sending and receiving.", "mail-protection",
    "mailboxes-with-limits-of-their-own", also=("mailbox-size",),
)  # fmt: skip
own_limits.add(
    "mailboxes-own-limits", "All", "Mailboxes with limits of their own",
    "Why a message or attachment was refused here and nowhere else.", words="size bounce restricted recipients",
)  # fmt: skip
own_limits.add(
    "mailboxes-refuse-outside", "Refuse outside mail", "Mailboxes that refuse mail from outside",
    "Why a customer's message bounces.", has={"who-can-write-to-it": "Only people inside"},
    words="bounce internal only require sender authentication",
)  # fmt: skip
