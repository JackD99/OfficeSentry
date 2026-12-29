"""Questions the email reports answer with a filter on a whole table, rather than an entry of their own. Somebody still
asks them, so what each filter finds is tested like an entry."""

from dataclasses import replace

from officesentry.reports.specific import ENTRIES, Entry
from officesentry.reports.views import View
from tests.library_rows import entry_of

# name -> (the entry its table is on, [(kind of filter as in the address, column, values)])
FILTERS = {
    "mail-tidy-deletes": (
        "mail-tidy-policies",
        [
            ("f", "what-happens", "Deleted, but can be got back for a while", "Purged", "Moved to Deleted Items"),
            ("f", "on", "Yes"),
        ],
    ),
    "mailbox-keeping-short": ("mailbox-keeping", [("max", "days-to-recover-deleted-mail", "14")]),
    "mailbox-recorded-own": ("mailbox-recorded", [("f", "what-s-recorded", "Its own list")]),
    "mailbox-legal-holds-let-go": ("mailbox-legal-holds", [("f", "items-over-that-age", "Let go")]),
    "mail-archives-empty": ("mail-archives", [("max", "items", "0")]),
    "mailboxes-deleted-last-week": ("mailboxes-deleted", [("max", "days-left", "7")]),
    "mailbox-depended-on-blocked": (
        "mailbox-depended-on",
        [("f", "account", "Sign-in blocked"), ("f", "type", "User")],
    ),
    "leavers-mail-loose-ends": ("leavers-mail", [("min", "loose-ends", "1")]),
    "mail-addresses-extra": ("mail-addresses", [("f", "used-as", "Extra address")]),
    "mailbox-writers-limited": ("mailbox-writers", [("f", "limited-to-some-people", "Yes")]),
    "mailbox-writers-approval": ("mailbox-writers", [("f", "waits-for-approval", "Yes")]),
    "mailbox-region-odd": ("mailbox-region", [("x", "like-the-rest", "Yes")]),
    "mail-app-limits-none": (
        "mail-app-limits",
        [("f", "reaches", "Every mailbox"), ("x", "what-it-can-do", "Nothing now")],
    ),
    "rooms-no-list": ("room-lists", [("f", "room-lists", "None")]),
    "list-writers-limited": ("list-writers", [("f", "limited-to-some-people", "Yes")]),
    "mail-contacts-personal": ("mail-contacts", [("f", "personal-address", "Yes")]),
    "mail-contacts-guests": ("mail-contacts", [("f", "also-a-guest", "Yes")]),
    "mail-phone-policies-no-pin": ("mail-phone-policies", [("f", "pin", "Not needed")]),
    "mail-break-in-several": ("mail-break-in-signs", [("min", "signs", "2")]),
    "held-mail-not-told": ("held-mail-rights", [("f", "goes-to-quarantine", "Yes"), ("f", "are-told-about-it", "No")]),
    "mail-servers-allowed-many": (
        "mail-servers-listed",
        [("f", "allowed-or-blocked", "Allowed"), ("min", "computers-it-covers", "256")],
    ),
    "mail-policies-do-nothing": ("mail-policies-in-use", [("f", "in-use", "No")]),
    "mail-presets-off": ("mail-presets", [("f", "on", "No")]),
    "spam-policies-phishing-delivered": (
        "spam-policies",
        [
            ("f", "in-use", "Yes"),
            ("f", "phishing-goes-to", "Junk folder", "Add a header", "Mark the subject", "Redirect", "Nothing"),
        ],
    ),
    "spam-policies-short-hold": ("spam-policies", [("f", "in-use", "Yes"), ("max", "days-held", "29")]),
    "spam-policies-high-bulk": ("spam-policies", [("f", "in-use", "Yes"), ("min", "bulk-level", "7")]),
    "spam-policies-no-clean-up": (
        "spam-policies",
        [("f", "in-use", "Yes"), ("f", "removes-phishing-found-later", "No")],
    ),
    "phishing-policies-no-impersonation": (
        "phishing-policies",
        [("f", "in-use", "Yes"), ("f", "looks-for-impersonation", "No")],
    ),
    "phishing-policies-no-warning": (
        "phishing-policies",
        [("f", "in-use", "Yes"), ("f", "warns-on-a-first-message", "No")],
    ),
    "phishing-policies-ignore-dmarc": (
        "phishing-policies",
        [("f", "in-use", "Yes"), ("f", "follows-the-sender-s-dmarc", "No")],
    ),
    "malware-policies-no-file-filter": (
        "malware-policies",
        [("f", "in-use", "Yes"), ("f", "blocks-risky-file-types", "No")],
    ),
    "safe-links-go-anyway": ("safe-links-policies", [("f", "in-use", "Yes"), ("f", "can-go-on-anyway", "Yes")]),
    "safe-links-not-teams": ("safe-links-policies", [("f", "in-use", "Yes"), ("f", "teams", "No")]),
    "safe-links-not-colleagues": (
        "safe-links-policies",
        [("f", "in-use", "Yes"), ("f", "mail-between-colleagues", "No")],
    ),
    "safe-attachments-not-blocked": (
        "safe-attachments-policies",
        [("f", "in-use", "Yes"), ("f", "what-happens-to-a-dangerous-file", "Doesn't check", "Delivers it anyway")],
    ),
    "mail-file-types-blocked": ("mail-file-types", [("f", "blocked", "Yes")]),
    "mail-protection-different": ("mail-protection-people", [("f", "same-as-most", "No")]),
    "mail-senders-allowed-anybody": ("mail-senders", [("f", "anybody-can-use-it", "Yes"), ("f", "in-use", "Yes")]),
    "mail-senders-blocked": ("mail-senders", [("f", "allowed-or-blocked", "Blocked")]),
    "phishing-tests-each-fell": ("phishing-tests-each", [("f", "fell-for-it", "Yes")]),
    "phishing-tests-clicked-only": ("phishing-tests-each", [("f", "clicked", "Yes"), ("f", "fell-for-it", "No")]),
    "phishing-tests-never-reported": ("phishing-tests-last", [("f", "reported-one", "No")]),
    "phishing-training-finished": ("phishing-training-given", [("f", "status", "Finished")]),
    "mail-signing-keys-weak": ("mail-signing-keys", [("max", "key-size", "1024")]),
    "mail-signing-keys-old": ("mail-signing-keys", [("age", "last-changed", "gt365")]),
    "mail-domains-elsewhere": ("mail-domains-go-to", [("f", "mail-goes-to", "A filtering service", "Another server")]),
    "mail-domains-spf-broken": ("mail-domains-go-to", [("f", "spf-works", "No")]),
    "mail-domains-spf-open": (
        "mail-domains-go-to",
        [("f", "everybody-spf-doesn-t-name", "Lets anybody send", "Says nothing about anybody else")],
    ),
    "mail-domains-senders-unknown": ("mail-domains-senders", [("f", "service", "Not recognised")]),
    "mail-domains-filter-open": ("mail-domains-filter", [("f", "can-go-round-it", "Yes")]),
    "mail-domains-quiet": ("mail-domains-accepted", [("f", "mail-in-the-last-30-days", "No")]),
    "mail-domains-passed-on": (
        "mail-domains-accepted",
        [("f", "where-its-mailboxes-are", "Some mailboxes are on another server", "Passed on to another server")],
    ),
    "mail-domains-no-addresses": ("mail-domains-in-use", [("f", "in-use", "No")]),
    "mail-journal-outside": ("mail-journal-rules", [("f", "leaves-the-organisation", "Yes")]),
    "flow-rules-domains-left-out": ("flow-rules-left-out", [("f", "what-it-is", "Sender's domain")]),
    "flow-rules-approvers": ("flow-rules-people", [("f", "why-they-re-named", "Approves mail")]),
    "mail-security-settings-weak": ("mail-security-settings", [("f", "to-review", "Yes")]),
    "calendar-sharing-anybody": (
        "calendar-sharing-policies",
        [("f", "with-whom", "Anybody with the link"), ("f", "on", "Yes")],
    ),
}


def asked(name: str) -> Entry:
    """The entry of that name, or the one whose table the filter is for, with the filter on."""
    if name not in FILTERS:
        return entry_of(name)
    key, filters = FILTERS[name]
    entry = ENTRIES[key]
    view = View.parse([(kind, f"{entry.table}/{column}:{v}") for kind, column, *values in filters for v in values])
    return replace(entry, query=view.query())
