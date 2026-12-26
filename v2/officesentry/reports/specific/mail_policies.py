"""Email reports on the settings that have a list of their own (``mail_policies_tables.py``)."""

from __future__ import annotations

from .categories import topic

OUT, CLIENTS, EXCEPT = "mail-outgoing", "mail-client-policies", "mail-filter-exceptions"
HELD, ALL, HISTORY = "mail-held-rights", "mail-settings-all", "mail-history"

# -- Apps ------------------------------------------------------------------------------------------

apps = topic("mailbox-access").family(
    "Apps that reach mailboxes", "With nobody signed in.", "mail-app-limits", "apps-that-can-reach-mailboxes"
)
apps.add(
    "mail-app-limits", "All", "Apps that can get into mailboxes by themselves",
    "What each can do, and which mailboxes it's held to.", words="application access policy permission service",
)  # fmt: skip
apps.add(
    "mail-app-limits-none", "Every mailbox", "Apps no access policy holds back from any mailbox",
    "Most need one or two. Limit them to those.", only={"reaches": "Every mailbox"},
    but={"what-it-can-do": "Nothing now"},
    words="application access policy unrestricted permission",
)  # fmt: skip

# -- Going out -------------------------------------------------------------------------------------

limits = topic("mail-settings").family(
    "Limits on outgoing mail", "When somebody is stopped from sending.", OUT, "limits-on-outgoing-mail"
)
limits.add(
    "mail-outgoing-limits", "All", "How much mail anybody can send before they're stopped",
    "And what happens then. A hacked mailbox sends thousands.", words="outbound spam policy recipient limit",
)  # fmt: skip
exempt = topic("forwarding").family(
    "Exceptions to the policy", "Who has rules of their own.", OUT, "who-each-outgoing-policy-is-for"
)
exempt.add(
    "mail-outgoing-people", "All", "Who has their own policy for outgoing mail",
    "Everybody else follows the default.", words="outbound spam policy scope exception",
)  # fmt: skip
exempt.add(
    "forwarding-allowed-people", "May forward outside", "Who is allowed to forward mail outside",
    "A policy lets them, whatever the default says.", only={"forwarding-outside": "Allowed", "in-use": "Yes"},
    words="outbound spam policy autoforward exception",
)  # fmt: skip
stopped = topic("mail-threats").family(
    "Stopped from sending", "Microsoft thinks they've been hacked.", OUT, "stopped-from-sending"
)
stopped.add(
    "mail-stopped-senders", "All", "Who Microsoft has stopped from sending mail",
    "Make the account safe first, then let it send again.", sort="-since",
    words="restricted blocked sender entity compromised outbound spam", also=("risky-people",),
)  # fmt: skip

# -- Webmail and phones ----------------------------------------------------------------------------

webmail = topic("mail-apps").family(
    "Webmail", "What people can do in a browser.", CLIENTS, "what-webmail-lets-people-do"
)
webmail.add(
    "mail-webmail-policies", "All", "What webmail lets people do", "By policy, with how many mailboxes follow it.",
    words="owa outlook on the web attachments download offline",
)  # fmt: skip
phones = topic("mail-apps").family(
    "Phone rules", "What a phone needs first.", CLIENTS, "what-a-phone-needs-before-mail-syncs"
)
phones.add(
    "mail-phone-policies", "All", "What a phone needs before mail syncs",
    "For phones' own mail apps. The Outlook app follows Intune.", words="activesync mobile device mailbox policy pin",
)  # fmt: skip
phones.add(
    "mail-phone-policies-no-pin", "No PIN", "Phone mail policies that don't ask for a PIN",
    "Anybody who picks the phone up can read the mail.", only={"pin": "Not needed"},
    words="activesync mobile device mailbox policy password",
)  # fmt: skip
new = topic("mail-apps").family(
    "New phones", "Let in, held or turned away.", CLIENTS, "what-happens-when-a-new-phone-connects"
)
new.add(
    "mail-new-phones", "All", "What happens when a new phone connects to mail", "And who hears about it.",
    words="activesync organization settings device access rule quarantine",
)  # fmt: skip
old = topic("mail-apps").family(
    "Old ways to sign in",
    "Passwords without MFA.",
    CLIENTS,
    "old-ways-to-sign-in-to-exchange",
    also=("older-sign-ins",),
)
old.add(
    "mail-old-sign-in-policies", "All", "Policies on old ways to sign in to Exchange",
    "What each still allows. The default covers everybody else.", words="basic authentication policy legacy smtp",
)  # fmt: skip

# -- Past the filter -------------------------------------------------------------------------------

servers = topic("mail-protection").family(
    "Servers let past", "By their address on the internet.", EXCEPT, "servers-the-filter-treats-specially"
)
servers.add(
    "mail-servers-listed", "All", "Servers allowed past the filter or blocked by it",
    "Mail from an allowed one skips the spam check.", words="connection filter ip allow list block",
)  # fmt: skip
servers.add(
    "mail-servers-allowed-many", "Large ranges", "Large ranges of servers allowed past the filter",
    "256 or more computers. Any of them can send spam here.", only={"allowed-or-blocked": "Allowed"},
    least={"computers-it-covers": 256}, words="connection filter ip allow list cidr range",
)  # fmt: skip
spoofs = topic("mail-protection").family(
    "Faked senders", "Decided one by one.", EXCEPT, "senders-allowed-or-stopped-from-using-somebody-else-s-address"
)
spoofs.add(
    "mail-faked-senders", "All", "Who may send with somebody else's address",
    "Senders an admin has allowed or blocked.", words="spoof intelligence tenant allow block list",
)  # fmt: skip
spoofs.add(
    "mail-faked-senders-own", "As this client", "Outside servers allowed to send as this client",
    "Better set up with SPF and DKIM, then taken off this list.",
    only={"whose-address": "The client's own", "allowed-or-blocked": "Allowed"},
    words="spoof intelligence internal tenant allow block list",
)  # fmt: skip
links = topic("mail-protection").family(
    "Links not checked", "Left out of Safe Links.", EXCEPT, "links-that-aren-t-checked"
)
links.add(
    "safe-links-skipped", "All", "Links that Safe Links doesn't check", "One of these can go bad without a warning.",
    words="do not rewrite urls defender exception",
)  # fmt: skip
marks = topic("mail-settings").family(
    "External mark", "How people know mail is from outside.", EXCEPT, "the-external-mark-in-outlook"
)
marks.add(
    "mail-external-mark", "All", "Is outside mail marked External in Outlook?", "And who is left unmarked.",
    words="external tag label warning setexternalinoutlook",
)  # fmt: skip
sealers = topic("mail-settings").family(
    "Trusted services", "That change mail on its way.", EXCEPT, "services-trusted-to-change-mail-on-its-way"
)
sealers.add(
    "mail-trusted-sealers", "All", "Services trusted to change mail on its way here",
    "Another filter or a signature service, usually.", words="arc trusted sealers dkim",
)  # fmt: skip

# -- Held mail -------------------------------------------------------------------------------------

rights = topic("mail-threats").family(
    "What people can do", "With mail that's been held.", HELD, "what-people-can-do-with-held-mail"
)
rights.add(
    "held-mail-rights", "All", "What people can do with their own held mail", "By why it was held.",
    words="quarantine policy tag permissions release request",
)  # fmt: skip
rights.add(
    "held-mail-release-phishing", "Release phishing", "Where people can release phishing themselves",
    "One wrong click undoes the filter. Let them ask instead.",
    only={
        "release-it-themselves": "Yes",
        "held-as": ["High confidence phishing", "Phishing", "Malware", "A faked sender"],
    },
    words="quarantine policy defaultfullaccess self release",
)  # fmt: skip
rights.add(
    "held-mail-not-told", "Never told", "Held mail nobody is told about",
    "Real mail can sit there until it's deleted.", only={"goes-to-quarantine": "Yes", "are-told-about-it": "No"},
    words="quarantine notification digest esn false positive",
)  # fmt: skip
button = topic("mail-threats").family(
    "Report button", "Where a reported message goes.", HELD, "what-the-report-button-does"
)
button.add(
    "mail-report-button", "All", "Where mail goes when somebody reports it", "And whether anybody here sees it.",
    words="report message phishing submission user reported",
)  # fmt: skip
refused = topic("mail-threats").family(
    "Refused requests", "Who asked, and what for.", HELD, "release-requests-that-were-refused"
)
refused.add(
    "held-mail-refused", "All", "People whose request for held mail was refused",
    "They may ring about it. In the last 30 days.", sort="-received", words="quarantine release denied request",
)  # fmt: skip

# -- Domains, rules and keeping --------------------------------------------------------------------

keys = topic("mail-domains").family("Signing keys", "What proves mail is real.", "mail-signing-keys", "signing-keys")
keys.add(
    "mail-signing-keys", "All", "The key that signs each domain's mail", "Its size, its age and whether it's working.",
    words="dkim selector rotate",
)  # fmt: skip
keys.add(
    "mail-signing-keys-weak", "Short keys", "Domains signed with a short key",
    "1024 bits. The next change can make it 2048.", most={"key-size": 1024}, words="dkim 1024 2048 weak",
)  # fmt: skip
keys.add(
    "mail-signing-keys-old", "Over a year old", "Signing keys not changed for a year",
    "Changing them takes one command and stops nothing.", age={"last-changed": "gt365"}, sort="last-changed",
    words="dkim rotate rotation old",
)  # fmt: skip
journal = topic("mail-rules").family("Copies of all mail", "Journal rules.", "mail-copies", "journal-rules")
journal.add(
    "mail-journal-rules", "All", "Rules that copy all mail to a journal", "Whose mail, and where the copies go.",
    words="journaling archive compliance copy",
)  # fmt: skip
journal.add(
    "mail-journal-outside", "Leaves here", "Journal rules that send copies outside",
    "Check the archive service is still one you pay for.", only={"leaves-the-organisation": "Yes"},
    words="journaling archive external copy",
)  # fmt: skip
tidy = topic("mail-keeping").family(
    "Tidy-up policies", "What happens to old mail.", "mail-tidy-policies", "what-happens-to-old-mail"
)
tidy.add(
    "mail-tidy-policies", "All", "What each policy does to old mail", "By folder, and after how long.",
    words="retention policy tag mrm archive",
)  # fmt: skip
tidy.add(
    "mail-tidy-deletes", "Deletes mail", "Policies that delete old mail",
    "Make sure the client knows.", only={
        "what-happens": ["Deleted, but can be got back for a while", "Purged", "Moved to Deleted Items"], "on": "Yes",
    }, words="retention policy tag mrm delete purge",
)  # fmt: skip

# -- Sharing outside -------------------------------------------------------------------------------

calendars = topic("mail-settings").family(
    "Calendars shared outside", "How much outsiders can see.", "mail-sharing",
    "what-people-may-share-from-their-calendar",
    also=("outside-people",),
)  # fmt: skip
calendars.add(
    "calendar-sharing-policies", "All", "How much of their calendar people may share outside", "By policy.",
    words="sharing policy free busy external",
)  # fmt: skip
calendars.add(
    "calendar-sharing-anybody", "Anybody", "Policies that let people publish their calendar",
    "Anybody with the link can open it, with no sign-in.", only={"with-whom": "Anybody with the link", "on": "Yes"},
    words="sharing policy anonymous public link",
)  # fmt: skip
linked = topic("mail-settings").family(
    "Linked organisations", "Who sees when people are free.", "mail-sharing",
    "organisations-that-can-see-when-people-are-free", also=("outside-people",),
)  # fmt: skip
linked.add(
    "calendar-linked-organisations", "All", "Organisations that can see when people are free",
    "Often left over from a merger or an old partner.", words="organization relationship federation free busy",
)  # fmt: skip

# -- Settings --------------------------------------------------------------------------------------

safety = topic("mail-settings").family("Security settings", "For everybody at once.", ALL, "security-settings")
safety.add(
    "mail-security-settings", "All", "Email security settings for the whole organisation",
    "What each is, and what it should be.", words="exchange organization config direct send lockbox",
)  # fmt: skip
safety.add(
    "mail-security-settings-weak", "To review", "Email security settings to review",
    "Each one leaves everybody a little less safe.", only={"to-review": "Yes"},
    words="exchange organization config direct send tls weak",
)  # fmt: skip
features = topic("mail-settings").family("Limits and features", "For everybody at once.", ALL, "limits-and-features")
features.add(
    "mail-features", "All", "Message size limits and Outlook features for everybody",
    "Recall, sending from an alias, Focused Inbox and more.", words="exchange organization transport config max size",
)  # fmt: skip
abroad = topic("mail-settings").family(
    "Outside domains", "What's sent to them by itself.", ALL, "mail-to-outside-domains"
)
abroad.add(
    "mail-remote-domains", "All", "What each outside domain is sent automatically",
    "Out-of-office replies, forwards and receipts.", words="remote domain oof ndr tnef winmail.dat",
)  # fmt: skip

# -- 90 days ---------------------------------------------------------------------------------------

days = topic("mail-traffic").family("Ninety days", "By Microsoft's own count.", HISTORY, "mail-each-day")
days.add(
    "mail-ninety-days", "By day", "Mail each day for 90 days", "And how much of it was stopped.",
    words="traffic volume history trend",
)  # fmt: skip
ends = topic("mail-traffic").family(
    "Where mail ended up", "Delivered, caught or turned away.", HISTORY, "how-mail-ended-up"
)
ends.add(
    "mail-ended-up", "All", "How 90 days of mail ended up", "Delivered, caught or turned away, by direction.",
    words="traffic spam malware edge blocked",
)  # fmt: skip
use = topic("mail-rules").family(
    "How often rules are used", "Over 90 days.", HISTORY, "how-often-each-mail-flow-rule-is-used"
)
use.add(
    "flow-rules-used", "All", "How often each mail flow rule is used", "In the last 90 days.",
    sort="-messages-in-90-days", words="transport rule hits matches",
)  # fmt: skip
use.add(
    "flow-rules-never-used", "Never used", "Mail flow rules that did nothing in 90 days",
    "On, but no message matched. Fix them or take them out.", only={"on": "Yes", "used": "No"},
    words="transport rule hits unused stale clean up",
)  # fmt: skip
