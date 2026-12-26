"""Email reports about what grew, shrank or jumped (``mail_growth_tables.py``). What changed from one night to the next
is Activity's."""

from __future__ import annotations

from .categories import topic

growth = topic("mailbox-size").family("Growth", "How mailboxes have grown.", "mailbox-trend", "growth-by-mailbox")
growth.add(
    "mailboxes-growth", "All", "How much each mailbox has grown", "Over 30 and 90 days, and when it will be full.",
    words="trend forecast history",
)  # fmt: skip
growth.add(
    "mailboxes-full-soon", "Full in 90 days", "Mailboxes that will be full within 90 days",
    "Turn on the archive or clear old mail before they stop sending.", most={"months-until-full": 3},
    sort="months-until-full", words="quota limit forecast capacity",
)  # fmt: skip
growth.add(
    "mailboxes-fastest", "Fastest growing", "The 10 fastest-growing mailboxes",
    "What's driving storage up.", sort="-growth-a-month", top=10, words="largest increase storage",
)  # fmt: skip

shrank = topic("mailbox-size").family(
    "Size against before", "What each mailbox held a month ago.", "mailbox-size-before",
    "size-against-a-month-ago",
)  # fmt: skip
shrank.add(
    "mailbox-sizes-before", "A month ago", "Mailbox sizes now and a month ago", "With how many items have gone.",
    words="compare change history",
)  # fmt: skip
shrank.add(
    "mailboxes-shrank", "Shrank in a month", "Mailboxes that shrank by a fifth or more in a month",
    "Somebody deleted, moved or archived a lot of mail. Ask them, while it can still be recovered.",
    least={"smaller-by": "20%"}, sort="-smaller-by", words="deleted bulk purge lost missing mail",
    also=("mail-keeping",),
)  # fmt: skip

sent = topic("mail-traffic").family(
    "Sending more", "Email each person sends, and used to.", "mail-sent-more", "email-sent-now-and-before"
)
sent.add(
    "mail-sent-by-person", "All", "Email each person sends, now and a month earlier", "Over 30 days each time.",
    sort="-sent-in-30-days", words="volume messages count activity",
)  # fmt: skip
sent.add(
    "mail-sent-jumped", "Sudden jump", "People suddenly sending far more email",
    "Three times as many as a month earlier. It can mean a stolen account sending spam.", only={"sudden-jump": "Yes"},
    sort="-times-as-many", words="spike spam compromised outbound", also=("mail-threats",),
)  # fmt: skip
