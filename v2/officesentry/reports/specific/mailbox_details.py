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
    "Mailboxes, lists, groups, contacts and sign-in names. Look one up here.",
    words="proxy alias secondary extra smtp who owns",
)  # fmt: skip

domains = topic("mail-domains").family(
    "What uses each domain", "Check before you remove a domain.", "mail-addresses", "what-still-uses-each-domain",
    also=("domains",),
)  # fmt: skip
domains.add(
    "mail-domains-in-use", "All", "What still uses each email domain",
    "Main addresses, extra addresses and sign-in names. One that nothing uses comes first.", sort="in-use",
    words="remove retire count empty spare unused",
)  # fmt: skip

# -- Who can write to it ---------------------------------------------------------------------------

writers = topic("mailboxes").family(
    "Mail each mailbox takes", "Whose mail gets in, and what senders are told.", WRITERS,
    "who-can-write-to-each-mailbox",
)  # fmt: skip
writers.add(
    "mailbox-writers", "All", "Who can write to each mailbox",
    "Whether it's only some people, and who approves it first.",
    words="accept reject restrict delivery senders bounce moderated approval",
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
    "mailbox-keeping", "All", "How long each mailbox keeps deleted mail",
    "The shortest first. Exchange allows 30 days, and it costs nothing.", sort="days-to-recover-deleted-mail",
    words="recover retention restore deleted items 14 days",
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

keeping.add(
    "mailbox-recorded", "What's recorded", "What's recorded about each mailbox",
    "Who read, sent or deleted, and what's missed.", table="what-s-recorded",
    words="audit auditing log actions defaultauditset custom",
)  # fmt: skip

holds = topic("mail-keeping").family("Legal holds", "Who placed each, and when.", HOLDS, "legal-holds")
holds.add(
    "mailbox-legal-holds", "All", "Legal holds, and who placed them",
    "Oldest first. Is each still needed, and does it let older mail go?", sort="on-hold-since",
    words="litigation hold case duration expiry",
)  # fmt: skip
holds.add(
    "mailbox-legal-holds-orphaned", "Placed by a leaver", "Legal holds placed by somebody who can't sign in",
    "Nobody left may know what they were for.", only={"they-can-still-sign-in": "No"}, words="litigation hold orphaned",
)  # fmt: skip

holds.add(
    "mailboxes-held-back", "Can't be deleted yet", "Mailboxes something still stops you deleting",
    "Besides a legal hold. Look here when a leaver's mailbox won't go.", table="mailboxes-that-can-t-be-deleted-yet",
    words="delay hold compliance tag label",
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
    "mail-archives-nothing-moves", "Nothing moves mail", "Archives with no policy to move mail in",
    "So most stay empty: somebody has to drag mail there by hand.", only={"tidy-up-policy": "None"},
    words="online archive retention policy mrm empty unused",
)  # fmt: skip

gone = topic("mail-keeping").family("Deleted mailboxes", "Which can still be brought back.", GONE, "deleted-mailboxes")
gone.add(
    "mailboxes-deleted", "All", "Deleted mailboxes that can still be brought back",
    "Exchange keeps each for 30 days. Those with the least time left come first.", sort="days-left",
    words="soft deleted restore recover urgent", also=("leavers",),
)  # fmt: skip
gone.add(
    "mailboxes-inactive", "Kept, no licence", "Leavers' mailboxes kept without a licence", "And what keeps each one.",
    table="inactive-mailboxes", also=("leavers",), words="inactive hold retention",
)  # fmt: skip

# -- Who can open it, and who does -----------------------------------------------------------------

left = topic("mailbox-access").family(
    "Access left by deleted accounts", "Nobody took it away.", "mailbox-access-left", "access-held-by-deleted-accounts"
)
left.add(
    "mailbox-access-deleted", "All", "Mailbox access still held by deleted accounts",
    "It can't be used, but it hides who really has access.", words="orphaned sid s-1-5-21 permission clean up",
)  # fmt: skip

used = topic("shared-mailboxes").family(
    "When each was last used", "Which are still needed.", "shared-mailbox-use", "shared-mailboxes-by-last-use"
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
    "mailbox-region", "All", "Each mailbox's time zone and language",
    "What webmail and invitations use. Those unlike the rest come first.", sort="like-the-rest",
    words="regional locale country wrong clock meetings", also=("starters",),
)  # fmt: skip

# -- Lists and the address book --------------------------------------------------------------------

lists = topic("mail-lists").family(
    "Who can write to a list", "Whose mail each takes.", "list-writers", "who-can-write-to-each-list"
)
lists.add(
    "list-writers", "All", "Who can write to each distribution list",
    "Whether it's only some people, by name, and who approves it first.",
    words="accept reject restrict delivery senders bounce",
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
    "mail-contacts", "All", "Outside contacts in the address book",
    "Everybody here sees them. Each says if it's a personal address, or a guest as well.",
    words="mailcontact external address list gmail hotmail duplicate guest",
)  # fmt: skip

rooms = topic("shared-mailboxes").family(
    "Room lists", "Where Outlook finds a room.", "address-book", "rooms-and-their-lists"
)
rooms.add(
    "room-lists", "All", "Meeting rooms and the room lists they're on",
    "Room Finder doesn't show a room that's on none.",
    words="building room finder places outlook",
)  # fmt: skip

# -- What couldn't be read, which is last under its heading -----------------------------------------

unread = topic("mail-settings").family(
    "What couldn't be read",
    "What email reports are missing.",
    "mail-odd-ones",
    "what-couldn-t-be-read",
    also=("what-we-read",),
)
unread.add(
    "mail-not-read", "All", "What we couldn't read about email", "And why.",
    words="missing failed collection permissions coverage",
)  # fmt: skip
