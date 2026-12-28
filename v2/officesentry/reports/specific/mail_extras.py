"""Email reports that only have rows once a client has been told what they show (``mail_extras_tables.py``)."""

from __future__ import annotations

from .categories import topic

blocked = topic("mail-exceptions").family(
    "The block list", "Blocked for the whole organisation.", "mail-block-list", "on-the-block-list"
)
blocked.add(
    "mail-block-list", "All", "Everything on the email block list",
    "Who added each one, and when it ends. Look here first when somebody's mail never arrives.",
    words="tenant allow block list blocked sender domain url link file hash ip address expiry",
)  # fmt: skip

protected = topic("mail-protection").family(
    "People protected by name", "Whom phishing policies look out for.", "mail-impersonation-people",
    "people-protected-by-name",
)  # fmt: skip
protected.add(
    "mail-impersonation-people", "All", "People protected from impersonation",
    "Check that the directors and whoever pays the bills are here.",
    words="user impersonation protection targeted users anti-phishing ceo fraud directors finance",
)  # fmt: skip

faked = topic("mail-threats").family(
    "Faked addresses", "Mail that isn't from who it says.", "mail-spoofing-senders", "senders-using-a-faked-address"
)
faked.add(
    "mail-spoofing-senders-own", "As this client", "Senders faking our domains",
    "Set up the real ones with SPF and DKIM. The rest are somebody pretending.",
    only={"whose-address": "The client's own"}, sort="-messages",
    words="spoof intelligence insight internal spoofing forged",
)  # fmt: skip
faked.add(
    "mail-spoofing-senders-others", "As somebody else", "Senders faking other companies' domains",
    "Watch for a supplier's name here that was let in.", only={"whose-address": "Somebody else's"}, sort="-messages",
    words="spoof intelligence insight external spoofing forged supplier",
)  # fmt: skip

priority = topic("mail-protection").family(
    "Priority accounts", "The people attackers want most.", "mail-priority-accounts", "priority-accounts"
)
priority.add(
    "mail-priority-accounts", "All", "People marked as priority accounts",
    "And whether each is also protected from being impersonated.",
    words="vip priority account protection tag executives directors",
)  # fmt: skip
