"""What an engineer or an account manager types to find a report, and the report they mean: written down before the one
search of every report was built, so it's judged by these and not the other way round. ``tests/test_find_reports.py``
asks each of them."""

from __future__ import annotations

# What's typed -> the report that answers it. Two where either does.
ASKED: dict[str, tuple[str, ...]] = {
    "shared mailbox": ("shared-mailboxes",),
    "old laptops": ("laptop-replacement",),
    "unused licences": ("licences",),
    "who has left and still has access": ("leavers",),
    "mfa not set up": ("mfa",),
    "who are the global admins": ("admins",),
    "emails being forwarded outside": ("mailboxes",),
    "full mailboxes": ("mailbox-size",),
    "who can read the boss's mailbox": ("mailbox-permissions",),
    "guest users": ("guests",),
    "files shared with anyone": ("shared-files",),
    "hacked account": ("risky-users", "people-first"),
    "is microsoft down": ("service-health",),
    "email stuck in quarantine": ("quarantine",),
    "dmarc": ("domains",),
    "when does our domain expire": ("domain-names",),
    "licence renewal date": ("subscriptions",),
    "what are we paying microsoft": ("subscriptions",),
    "computers still on windows 10": ("devices", "laptop-replacement"),
    "antivirus switched off": ("laptop-protection",),
    "who deleted the file": ("files-and-mailboxes",),
    "restore a deleted user": ("deleted-items",),
    "text message mfa": ("auth-methods",),
    "sign ins from abroad": ("sign-ins",),
    "failed logins": ("sign-ins",),
    "sharepoint running out of space": ("sharepoint-storage",),
    "onedrive of someone who left": ("onedrive",),
    "teams without an owner": ("groups",),
    "cyber essentials": ("evidence",),
    "insurance form": ("evidence",),
    "monthly report for the client": ("review",),
    "what changed this month": ("changes",),
    "apps that can read all mail": ("apps",),
    "chatgpt": ("ai-tools",),
    "new starter": ("new-starters",),
    "out of office": ("auto-replies",),
    "who is on the finance distribution list": ("distribution-lists", "group-membership"),
    "phone numbers nobody uses": ("phone-numbers",),
    "phishing test results": ("phishing-training",),
    "software with known vulnerabilities": ("software-weaknesses",),
}
FIRST = 3  # how far down the right one may be
ENOUGH = 38  # of the 40
