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
            "leavers-mailbox-access",
            "leavers-groups",
            "leavers-devices",
            "deleted-accounts-week",
        ),
    ),
    Job(
        "starter",
        "Someone is starting",
        "Whether they're set up and safe.",
        ("starters", "starters-not-ready", "starters-to-do", "starters-never-signed-in", "mfa-not-set-up"),
    ),
    Job(
        "break-in",
        "Suspected break-in",
        "Odd sign-ins, weak accounts and ways in.",
        (
            "signins-first-time",
            "signins-failures",
            "risky-people",
            "ca-stopped",
            "methods-phone-only",
            "password-old-no-mfa",
            "admins-no-mfa",
            "mfa-none",
        ),
    ),
    Job(
        "cut-costs",
        "Cut licence costs",
        "Paid for, and not used.",
        ("leavers-licences", "accounts-blocked-licensed", "accounts-quiet-licensed"),
    ),
    Job(
        "cyber-essentials",
        "Cyber Essentials",
        "The account and access questions.",
        (
            "mfa-none",
            "mfa-admins-gap",
            "admins-global",
            "admins-standing",
            "admins-quiet",
            "accounts-quiet-90",
            "guests-quiet-90",
            "ca-policies",
        ),
    ),
    Job(
        "new-client",
        "Taking on a client",
        "What you need to know in the first week.",
        (
            "admins-global",
            "break-glass",
            "mfa-none",
            "ca-policies",
            "accounts",
            "guests",
            "groups-no-owner",
            "leavers-left-open",
        ),
    ),
    Job(
        "tidy-up",
        "Tidy up",
        "Old accounts, guests and groups.",
        (
            "accounts-never-signed-in",
            "accounts-quiet-180",
            "guests-never-accepted",
            "guests-quiet-90",
            "groups-no-owner",
            "groups-empty",
        ),
    ),
)
