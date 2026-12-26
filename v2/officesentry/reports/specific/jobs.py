"""The other way into the library: by what somebody has in front of them. Each job is a short list of reports to go
through in order, picked by hand from any category. They're the same reports, at the same addresses."""

from __future__ import annotations

from dataclasses import dataclass

MOST = 12  # reports in a job: a longer list isn't one anybody goes through


@dataclass(frozen=True)
class Job:
    key: str
    title: str
    about: str
    entries: tuple[str, ...]  # by key, in the order to look at them


JOBS: tuple[Job, ...] = (
    Job(
        "leaver",
        "Someone is leaving",
        "What's still open, and who takes it over.",
        (
            "leavers-left-open",
            "leavers-admin",
            "leavers-licences",
            "leavers-files",
            "leavers-mail-not-kept",
            "leavers-no-reply",
            "groups-owner-left",
            "app-owned-left",
            "azure-blocked-people",
            "cloud-pcs-leavers",
            "leavers-devices",
            "phone-numbers-leavers",
        ),
    ),
    Job(
        "starter",
        "Someone is starting",
        "Whether they're set up and safe.",
        (
            "starters",
            "starters-to-do",
            "starters-never-signed-in",
            "mfa-not-set-up",
        ),
    ),
    Job(
        "break-in",
        "Suspected break-in",
        "Odd sign-ins, mail sent away and ways back in.",
        (
            "people-first-wrong-now",
            "signins-first-time",
            "changes-methods-after-reset",
            "changes-methods-swapped",
            "inbox-rules-hide-warnings",
            "inbox-rules-to-check",
            "forwarding-outside",
            "alerts-not-picked-up",
            "consents-powerful",
            "admin-people-new",
            "admins-no-mfa",
            "risky-people",
        ),
    ),
    Job(
        "cut-costs",
        "Cut licence costs",
        "Paid for, and not used.",
        (
            "licences-spare",
            "spare-never-needed",
            "waste-accounts",
            "leavers-licences",
            "cheaper-licences",
            "licence-overlaps",
            "copilot-unused",
            "never-installed",
            "shared-licence-not-needed",
            "cloud-pcs-unused",
            "calling-plans-no-number",
        ),
    ),
    Job(
        "renewal",
        "A renewal is coming",
        "How many to renew, and at what price.",
        (
            "renewals-90",
            "renewal-costs",
            "renewals-fewer",
            "spare-never-needed",
            "licences-month-down",
            "cheaper-licences",
            "licence-overlaps",
            "copilot-unused",
        ),
    ),
    Job(
        "review-admins",
        "Review admin rights",
        "Who has them, and who no longer should.",
        (
            "admin-people",
            "admins-global",
            "admins-no-mfa",
            "admin-people-phishable",
            "leavers-admin",
            "admins-quiet",
            "admins-guests",
            "admin-people-hidden",
            "admin-routes",
            "admins-apps",
            "admins-standing",
            "break-glass",
        ),
    ),
    Job(
        "review-apps",
        "Review connected apps",
        "What they can reach, and who looks after them.",
        (
            "apps-high-risk",
            "permissions-takeover",
            "apps-unused",
            "consents-powerful",
            "consents-leavers",
            "secrets-supplier",
            "secrets-powerful",
            "app-owned-nobody",
        ),
    ),
    Job(
        "cyber-essentials",
        "Cyber Essentials",
        "The account, device and access questions.",
        (
            "mfa-none",
            "mfa-admins-gap",
            "admin-people",
            "accounts-quiet-90",
            "guests-quiet-90",
            "encryption-off",
            "windows-past-support",
            "software-support-ended",
            "antivirus-off",
            "antivirus-outdated",
            "compliance-failing",
            "outlook-unsupported",
        ),
    ),
    Job(
        "stopping",
        "What will stop working soon",
        "Dates to act before.",
        (
            "secrets-30",
            "sign-in-certificates",
            "apple-links-soon",
            "systems-ending",
            "software-support",
            "deadlines-90",
            "domain-names-ending",
            "posts-due-month",
        ),
    ),
    Job(
        "laptops",
        "Plan a laptop refresh",
        "Which to replace, when, and what to budget.",
        (
            "laptops-now",
            "laptops-no-windows-11",
            "laptops-can-upgrade",
            "laptops-trouble-young",
            "laptop-budget",
            "device-models-problems",
        ),
    ),
    Job(
        "lost-device",
        "A device is lost or stolen",
        "Whether anybody could read what's on it.",
        (
            "device-details",
            "recovery-keys-missing",
            "encryption-off",
            "laps-missing",
            "devices-quiet-30",
            "intune-admins",
        ),
    ),
    Job(
        "new-client",
        "Taking on a client",
        "What you need to know in the first week.",
        (
            "admin-people",
            "break-glass",
            "mfa-none",
            "ca-policies",
            "accounts",
            "guests",
            "mail-domains",
            "forwarding-outside",
            "mailbox-access-outsiders",
            "renewals",
            "groups-no-owner",
            "leavers-left-open",
        ),
    ),
    Job(
        "tidy-up",
        "Tidy up",
        "Old accounts, guests, groups and lists.",
        (
            "accounts-never-signed-in",
            "accounts-quiet-180",
            "guests-never-accepted",
            "guests-quiet-90",
            "groups-no-owner",
            "groups-empty",
            "groups-unused",
            "lists-empty",
            "device-tidy-safe",
            "mail-allowed-no-end",
        ),
    ),
)
