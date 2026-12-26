"""Email reports on what each mailbox, list and contact is set to do (``mailbox_details_tables.py``): the addresses it
answers to, who can write to it, how long its mail is kept, and what's left when it's gone."""

from __future__ import annotations

from .categories import topic

WRITERS, KEEPING, HOLDS, GONE = "mailbox-delivery", "mailbox-keeping", "mailbox-legal-holds", "mailboxes-gone"

# -- Addresses -----------------------------------------------------------------------------------

addresses = topic("mailboxes").family(
    "Email addresses", "Every address, and whose it is.", "mail-addresses", "every-address"
)
addresses.add(
    "mail-addresses", "All", "Every email address and what it belongs to",
    "Mailboxes, lists, groups, contacts and sign-in names. Look one up here.", words="proxy alias smtp who owns",
)  # fmt: skip
addresses.add(
    "mail-addresses-extra", "Extra", "Extra addresses on mailboxes and lists",
    "Old names and other domains that still deliver.", only={"used-as": "Extra address"},
    words="alias proxy secondary smtp",
)  # fmt: skip

domains = topic("mail-domains").family(
    "What uses each domain", "Check before you remove a domain.", "mail-addresses", "what-still-uses-each-domain",
    also=("domains",),
)  # fmt: skip
domains.add(
    "mail-domains-in-use", "All", "What still uses each email domain",
    "Main addresses, extra addresses and sign-in names on each.", words="remove retire count",
)  # fmt: skip
domains.add(
    "mail-domains-no-addresses", "Nothing uses it", "Email domains no address uses",
    "No mailbox, list or sign-in name is on them.", only={"in-use": "No"}, words="remove retire empty spare",
)  # fmt: skip

# -- Who can write to it ---------------------------------------------------------------------------

writers = topic("mailboxes").family(
    "Mail each mailbox takes", "Whose mail gets in, and what senders are told.", WRITERS,
    "who-can-write-to-each-mailbox",
)  # fmt: skip
writers.add(
    "mailbox-writers", "All", "Who can write to each mailbox", "Including who approves it first.",
    words="accept reject restrict delivery senders",
)  # fmt: skip
writers.add(
    "mailbox-writers-limited", "Some people only", "Mailboxes only some people can write to",
    "Anybody else gets their mail back.", only={"limited-to-some-people": "Yes"}, show=("only-from", "never-from"),
    words="accept reject restricted delivery bounce",
)  # fmt: skip
writers.add(
    "mailbox-writers-approval", "Needs approval", "Mailboxes where mail waits for approval",
    "Mail sits there until somebody says yes.", only={"waits-for-approval": "Yes"}, show=("approvers",),
    words="moderated moderation moderator",
)  # fmt: skip
writers.add(
    "mailbox-approvers-left", "Approver has left", "Mailboxes whose approver can't sign in",
    "Mail waits for somebody who will never answer.", but={"approvers-who-can-t-sign-in": ""},
    show=("approvers", "approvers-who-can-t-sign-in"), words="moderator moderation leaver blocked stuck",
    also=("leavers",),
)  # fmt: skip
writers.add(
    "mailbox-notes", "Notes to senders", "Mailboxes that show senders a note",
    "Outlook shows it before they press Send. Is it still true?", but={"note-to-senders": ""},
    show=("note-to-senders",), words="mailtip mail tip message",
)  # fmt: skip
writers.add(
    "mailboxes-locked", "Locked", "Mailboxes Exchange has locked",
    "Exchange does this while it moves or repairs one. Nobody can use it.", only={"locked-by-exchange": "Yes"},
    show=("locked-by-exchange",), words="quarantined corrupt stuck",
)  # fmt: skip

copies = topic("shared-mailboxes").family(
    "Mail sent from shared mailboxes", "Where a copy goes.", WRITERS, "who-can-write-to-each-mailbox"
)
copies.add(
    "shared-mailboxes-no-sent-copy", "No copy", "Shared mailboxes that don't keep what's sent from them",
    "It goes in the sender's own Sent Items, where nobody else can see it.",
    only={"type": "Shared", "keeps-mail-sent-as-it": "No"},
    show=("keeps-mail-sent-as-it", "keeps-mail-sent-on-its-behalf"),
    hide=("mail-from-outside", "limited-to-some-people", "waits-for-approval"),
    words="sent items messagecopyforsentas",
)  # fmt: skip

fields = topic("mailboxes").family("Custom fields", "Which have something in them.", WRITERS, "custom-fields-in-use")
fields.add(
    "mailbox-custom-fields", "All", "Custom fields in use on mailboxes",
    "How many mailboxes use each, and which lists depend on it.", words="extension customattribute attributes",
)  # fmt: skip

# -- Keeping and recovering ------------------------------------------------------------------------

keeping = topic("mail-keeping").family(
    "How long mail is kept", "And whether anything tidies it.", KEEPING, "how-long-mail-is-kept"
)
keeping.add(
    "mailbox-keeping", "All", "How long each mailbox keeps deleted mail", "And which policy tidies old mail.",
    words="recover retention restore",
)  # fmt: skip
keeping.add(
    "mailbox-keeping-short", "14 days or less", "Mailboxes where deleted mail is gone in 14 days",
    "Exchange allows 30, and it costs nothing.", most={"days-to-recover-deleted-mail": 14},
    words="recover retention restore deleted items",
)  # fmt: skip
keeping.add(
    "mailbox-keeping-purge", "Can be purged", "Mailboxes people can empty for good",
    "Purged mail can't be got back, even by an admin.", only={"safe-from-purging": "No"},
    words="single item recovery purge destroy",
)  # fmt: skip
keeping.add(
    "mailbox-tidying-paused", "Tidying paused", "Mailboxes where tidying old mail is paused",
    "Often set for a holiday or a move, and forgotten.", only={"tidying": "Paused"},
    show=("how-it-s-paused", "paused-until", "reason-given"), words="retention hold elc processing",
)  # fmt: skip

recorded = topic("mail-keeping").family("What's recorded", "Which actions leave a trace.", KEEPING, "what-s-recorded")
recorded.add(
    "mailbox-recorded", "All", "What's recorded about each mailbox", "Who read, sent or deleted, and what's missed.",
    words="audit auditing log actions",
)  # fmt: skip
recorded.add(
    "mailbox-recorded-own", "Its own list", "Mailboxes with their own list of what to record",
    "Microsoft's new actions are never added to these.", only={"what-s-recorded": "Its own list"},
    words="audit auditing defaultauditset custom",
)  # fmt: skip

holds = topic("mail-keeping").family("Legal holds", "Who placed each, and when.", HOLDS, "legal-holds")
holds.add(
    "mailbox-legal-holds", "All", "Legal holds, and who placed them", "Oldest first. Is each still needed?",
    sort="on-hold-since", words="litigation hold case",
)  # fmt: skip
holds.add(
    "mailbox-legal-holds-orphaned", "Placed by a leaver", "Legal holds placed by somebody who can't sign in",
    "Nobody left may know what they were for.", only={"they-can-still-sign-in": "No"}, words="litigation hold orphaned",
)  # fmt: skip
holds.add(
    "mailbox-legal-holds-let-go", "Lets old mail go", "Legal holds that let older mail go",
    "Mail over the age shown isn't protected.", only={"items-over-that-age": "Let go"},
    words="litigation hold duration expiry",
)  # fmt: skip

stuck = topic("mail-keeping").family(
    "Can't be deleted yet", "What still holds a mailbox.", HOLDS, "mailboxes-that-can-t-be-deleted-yet"
)
stuck.add(
    "mailboxes-held-back", "All", "Mailboxes something still stops you deleting",
    "Besides a legal hold. Look here when a leaver's mailbox won't go.", words="delay hold compliance tag label",
)  # fmt: skip

archives = topic("mail-keeping").family(
    "Archives", "How big, and whether anything goes in.", "mail-archives", "every-archive", also=("mailbox-size",)
)
archives.add(
    "mail-archives", "All", "Every archive mailbox by size", "And how much room each has left.", sort="-archive-size",
    words="online archive in-place",
)  # fmt: skip
archives.add(
    "mail-archives-full", "Nearly full", "Archives over 80% full",
    "Let them grow by themselves before mail stops moving in.", least={"used": 80}, sort="-used",
    words="online archive quota auto-expanding",
)  # fmt: skip
archives.add(
    "mail-archives-empty", "Empty", "Archives with nothing in them",
    "Turned on, but no mail has ever moved in.", most={"items": 0}, words="online archive unused",
)  # fmt: skip
archives.add(
    "mail-archives-nothing-moves", "Nothing moves mail", "Archives with no policy to move mail in",
    "Somebody has to drag mail there by hand.", only={"tidy-up-policy": "None"},
    words="online archive retention policy mrm",
)  # fmt: skip

gone = topic("mail-keeping").family("Deleted mailboxes", "Which can still be brought back.", GONE, "deleted-mailboxes")
gone.add(
    "mailboxes-deleted", "All", "Deleted mailboxes that can still be brought back",
    "Exchange keeps each for 30 days.", sort="days-left", words="soft deleted restore recover", also=("leavers",),
)  # fmt: skip
gone.add(
    "mailboxes-deleted-last-week", "A week left", "Deleted mailboxes with a week or less left",
    "After that nobody can bring them back.", most={"days-left": 7}, sort="days-left",
    words="soft deleted restore recover urgent",
)  # fmt: skip
idle = topic("mail-keeping").family(
    "Inactive mailboxes", "Leavers' mail kept without a licence.", GONE, "inactive-mailboxes", also=("leavers",)
)
idle.add(
    "mailboxes-inactive", "All", "Leavers' mailboxes kept without a licence", "And what keeps each one.",
    words="inactive hold retention",
)  # fmt: skip

# -- Who can open it, and who does -----------------------------------------------------------------

left = topic("mailbox-access").family(
    "Deleted accounts", "Access nobody took away.", "mailbox-access-left", "access-held-by-deleted-accounts"
)
left.add(
    "mailbox-access-deleted", "All", "Mailbox access still held by deleted accounts",
    "It can't be used, but it hides who really has access.", words="orphaned sid s-1-5-21 permission clean up",
)  # fmt: skip

used = topic("shared-mailboxes").family(
    "Last used", "Which are still needed.", "shared-mailbox-use", "shared-mailboxes-by-last-use"
)
used.add(
    "shared-mailboxes-last-used", "All", "When each shared mailbox was last used",
    "Includes rooms and equipment. Microsoft counts anybody opening it or sending from it.", sort="last-used",
    words="activity inactive unused",
)  # fmt: skip
used.add(
    "shared-mailboxes-unused", "Not used", "Shared mailboxes nobody has used for 90 days",
    "Ask the owner before you remove one: mail may still arrive.", only={"type": "Shared", "in-use": "No"},
    words="inactive stale dormant", also=("waste",),
)  # fmt: skip

region = topic("mailboxes").family(
    "Time zone and language", "Why somebody's meetings are an hour out.", "mailbox-region", "time-zone-and-language"
)
region.add(
    "mailbox-region", "All", "Each mailbox's time zone and language", "What webmail and invitations use.",
    words="regional locale country",
)  # fmt: skip
region.add(
    "mailbox-region-odd", "Not like the rest", "Mailboxes in another time zone or language",
    "Often wrong since the day it was made.", but={"like-the-rest": "Yes"},
    words="regional locale wrong clock meetings", also=("starters",),
)  # fmt: skip

# -- Lists and the address book --------------------------------------------------------------------

lists = topic("mail-lists").family(
    "Who can write to a list", "Whose mail each takes.", "list-writers", "who-can-write-to-each-list"
)
lists.add(
    "list-writers", "All", "Who can write to each distribution list", "Including who approves it first.",
    words="accept reject restrict delivery senders",
)  # fmt: skip
lists.add(
    "list-writers-limited", "Some people only", "Distribution lists only some people can write to",
    "Anybody else gets their mail back.", only={"limited-to-some-people": "Yes"}, show=("only-from", "never-from"),
    words="accept reject restricted bounce",
)  # fmt: skip
lists.add(
    "list-approvers-left", "Approver has left", "Distribution lists whose approver can't sign in",
    "Mail waits for somebody who will never answer.", but={"approvers-who-can-t-sign-in": ""},
    show=("approvers", "approvers-who-can-t-sign-in"), words="moderator moderation leaver stuck", also=("leavers",),
)  # fmt: skip

dynamic = topic("mail-lists").family(
    "Lists that fill themselves", "Who is on each, in words.", "address-book", "lists-that-fill-themselves"
)
dynamic.add(
    "lists-dynamic", "All", "Distribution lists that fill themselves", "Who each picks, and who owns it.",
    show=("the-rule",),
    words="dynamic distribution group filter rule",
)  # fmt: skip

contacts = topic("mail-lists").family(
    "Outside contacts", "People outside, in the address book.", "address-book", "outside-contacts",
    also=("outside-people",),
)  # fmt: skip
contacts.add(
    "mail-contacts", "All", "Outside contacts in the address book", "Everybody here sees them when they write mail.",
    words="mailcontact external address list",
)  # fmt: skip
contacts.add(
    "mail-contacts-personal", "Personal address", "Outside contacts with a personal address",
    "Gmail, Outlook.com and the like. Check who they are.", only={"personal-address": "Yes"},
    words="mailcontact gmail hotmail external",
)  # fmt: skip
contacts.add(
    "mail-contacts-guests", "Also a guest", "Outside contacts who are also guests",
    "In the address book twice, so mail and invitations can go astray.", only={"also-a-guest": "Yes"},
    words="mailcontact duplicate external",
)  # fmt: skip

rooms = topic("shared-mailboxes").family(
    "Room lists", "Where Outlook finds a room.", "address-book", "rooms-and-their-lists"
)
rooms.add(
    "room-lists", "All", "Meeting rooms and the room lists they're on", "Outlook's Room Finder shows rooms by list.",
    words="building room finder places",
)  # fmt: skip
rooms.add(
    "rooms-no-list", "On no list", "Meeting rooms Room Finder doesn't show",
    "They're on no room list, so people have to know the name.", only={"room-lists": "None"},
    words="room finder building places",
)  # fmt: skip
