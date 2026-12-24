"""The report library: every report in one searchable list, by area and by job to be done.

Detail reports come from ``data_reports.grouped()`` at call time, so a report
declared anywhere (``registry.report``) shows up here without changes. ``USES``
groups reports by the job an MSP is doing, worded as the question it answers
("Has a leaver lost all access?") with the job's name beside it (``also``): each
job lists its reports, and a report can join one with ``uses=`` in its declaration.
``KEYWORDS`` (from the declarations' ``keywords=``) adds words people search
for that aren't in a report's title or description, the short forms technicians
type among them ("ca sessions", "pim", "exo"). Keys that aren't
registered are skipped, so a job can name a report another change adds.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import __version__
from . import data_reports
from .registry import KEYWORDS, declared_uses


@dataclass(frozen=True)
class Use:
    key: str
    title: str
    description: str
    listed: tuple[str, ...]  # the job's reports, most useful first
    also: str = ""  # the job's name, for the search

    @property
    def reports(self) -> tuple[str, ...]:
        """The listed reports, then any whose declaration names this job in ``uses``."""
        return self.listed + tuple(k for k in declared_uses().get(self.key, ()) if k not in self.listed)


USES: tuple[Use, ...] = (
    Use(
        "onboarding",
        "Is a new starter ready to work?",
        "Someone has joined: check they have the licence and groups their team has, have set up their second factor, "
        "and have signed in.",
        ("new-starters", "licences", "mfa", "group-membership", "devices"),
        also="Onboarding check",
    ),
    Use(
        "offboarding",
        "Has a leaver lost all access?",
        "Someone has left: check their access is gone, their mail isn't forwarded and their licences come back.",
        (
            "inactive",
            "licences",
            "mailboxes",
            "inbox-rules",
            "mailbox-permissions",
            "mailbox-holds",
            "onedrive",
            "shared-files",
            "admins",
            "devices",
            "groups",
            "group-membership",
            "deleted-items",
        ),
        also="Offboarding check",
    ),
    Use(
        "quarterly",
        "What do we cover at the quarterly review?",
        "What a client review meeting covers: the summary, what changed, and the trends behind it.",
        ("review", "changes", "secure-score", "mfa", "admins", "conditional-access", "licences", "guests"),
        also="Quarterly review",
    ),
    Use(
        "insurance",
        "What will the insurer ask for?",
        "The controls cyber insurers ask about, and the reports that prove each one.",
        (
            "evidence",
            "mfa",
            "auth-methods",
            "admins",
            "conditional-access",
            "legacy-auth",
            "domains",
            "mailboxes",
            "devices",
            "admin-activity",
            "sign-ins",
            "risky-users",
        ),
        also="Insurance renewal",
    ),
    Use(
        "phishing-resistant",
        "Who's ready for passkeys?",
        "Moving admins, then everyone, to passkeys: who signs in with what, what the methods policy allows, and "
        "which Conditional Access policies require it.",
        ("auth-methods", "mfa", "admins", "conditional-access", "ca-in-practice", "legacy-auth"),
        also="Phishing-resistant MFA rollout",
    ),
    Use(
        "sharing",
        "Who can access client data?",
        "Who outside the organisation can reach what: guests, shared files and sites, and mailbox access.",
        (
            "outside-organisations",
            "guests",
            "shared-files",
            "sharepoint",
            "onedrive",
            "groups",
            "group-membership",
            "tenant-settings",
            "mailbox-permissions",
        ),
        also="External sharing",
    ),
    Use(
        "storage",
        "What's filling their storage?",
        "What's filling SharePoint, OneDrive and mailboxes, and what can go.",
        ("sharepoint-storage", "sharepoint", "onedrive", "mailbox-size", "shared-mailboxes", "mailbox-holds"),
        also="Storage cleanup",
    ),
    Use(
        "licences",
        "Which licences are going to waste?",
        "Paid licences nobody uses, people who could have a cheaper one, accounts that could be shared mailboxes, "
        "and people who've stopped signing in.",
        ("licences", "licence-rightsizing", "usage", "inactive", "shared-mailboxes"),
        also="Licence savings",
    ),
    Use(
        "compromise",
        "Was this account compromised?",
        "Someone may have someone else's password: where and how they signed in, failed and risky sign-ins, "
        "mail rules and forwarding, new app consents and what admins changed.",
        (
            "sign-ins",
            "risky-users",
            "inbox-rules",
            "mailboxes",
            "mailbox-permissions",
            "legacy-auth",
            "apps",
            "admin-activity",
            "mfa",
        ),
        also="Investigate a compromised account",
    ),
    Use(
        "renewal",
        "What should they renew?",
        "Before a renewal or true-up: what's bought, used and spare, what it costs, and which subscriptions and "
        "trials end soon.",
        ("subscriptions", "licences", "licence-rightsizing", "usage"),
        also="Licence renewal",
    ),
    Use(
        "billing",
        "Does the bill match the tenant?",
        "Check the client's bill against the tenant: products, quantities, prices, trials and suspended "
        "subscriptions, and licence assignment errors.",
        ("subscriptions", "licences"),
        also="Billing check",
    ),
    Use(
        "cleanup",
        "What does nobody use any more?",
        "What nobody uses any more: stale accounts, apps unused for months that still hold permissions, empty and "
        "nested groups, managers who have left, and what's in the recycle bin.",
        ("inactive", "unused-apps", "group-structure", "all-users", "apps", "deleted-items", "devices"),
        also="Directory clean-up",
    ),
)


# The reports each release adds, newest release first: the running one's are a job of their own on the Reports page
# (``whats_new``), so they're found without reading the release notes. A key that isn't there yet is skipped.
ADDED: dict[str, tuple[str, ...]] = {
    "2.13": ("ca-in-practice", "new-starters", "domain-names", "outside-organisations", "routes-to-admin"),
    "2.11": ("azure-overview", "azure-backup", "azure-security"),
    "2.10": (
        "software-weaknesses",
        "data-protection",
        "copilot-ready",
        "microsoft-deadlines",
        "email-threats",
        "laptop-protection",
        "laptop-replacement",
        "people-first",
        "leavers",
        "phone-calls",
        "phone-numbers",
    ),
}
NEW = "new"  # the job's key


def whats_new() -> Use | None:
    """The reports this release added, as a job, or None when it added none."""
    release = ".".join(__version__.split(".")[:2])
    if release not in ADDED:
        return None
    return Use(NEW, f"New in {release}", f"The reports version {release} added.", ADDED[release])


def jobs() -> tuple[Use, ...]:
    """What the Reports page offers beside All reports: this release's new reports, then every job."""
    new = whats_new()
    return ((new,) if new else ()) + USES


SUMMARY_AREA = "Summaries"


def search_text(title: str, keywords: str = "", about: str = "") -> str:
    """What a report's search box matches (``data-name``, ``reportSearch`` in ``static/tables.js``): the title,
    the words people type for it, then its description, in the order a match in them counts."""
    return " | ".join((title, keywords, about)).lower()


@dataclass
class Entry:
    key: str
    title: str
    description: str
    area: str
    kind: str = "data"  # data | review | evidence | changes | findings
    uses: tuple[str, ...] = ()
    search: str = ""  # search_text()
    href: str = ""  # set by the page: the report for the chosen tenant, or across all of them
    across: str = ""  # set by the page: the same report across every tenant


@dataclass
class Area:
    key: str
    title: str
    entries: list[Entry] = field(default_factory=list)


SUMMARIES = (
    (
        "review",
        "Monthly review",
        "Security and licensing summary with recommendations, as the client gets it.",
        "review",
        "summary pdf client report recommendations",
    ),
    (
        "evidence",
        "Evidence and certifications",
        "Cyber Essentials and CE Plus judged from the data, with what to fix, and answers to paste "
        "into cyber insurance and supplier security forms.",
        "evidence",
        "cyber insurance questionnaire controls supplier vendor due diligence cyber essentials plus iasme "
        "danzell proposal renewal form certification scheme compliance audit iso 27001 uk gdpr data protection "
        "cis benchmark nist csf soc 2 essential eight hipaa healthcare",
    ),
    (
        "changes",
        "What changed",
        "Configuration changes, new and fixed findings, and figures that moved.",
        "changes",
        "month over month history drift differences",
    ),
    (
        "findings",
        "Findings",
        "Every open finding from the checks, worst first, with accepted risks.",
        "findings",
        "issues checks risks problems",
    ),
)


def catalogue(hide: frozenset[str] = frozenset()) -> list[Area]:
    """Every report once, under its area, with the summaries first, but the reports and summaries in ``hide``
    (``data_reports.hidden()``: an add-on's report where it isn't on; for a client account, what its client's
    portal leaves out)."""
    uses = {}
    for use in jobs():
        for key in use.reports:
            uses.setdefault(key, []).append(use.key)
    areas = [
        Area(
            "summaries",
            SUMMARY_AREA,
            [
                Entry(key, title, desc, SUMMARY_AREA, kind, tuple(uses.get(key, ())), search_text(title, words, desc))
                for key, title, desc, kind, words in SUMMARIES
                if key not in hide
            ],
        )
    ]
    for group in data_reports.grouped(hide):
        areas.append(
            Area(
                group.key,
                group.title,
                [
                    Entry(
                        key,
                        title,
                        desc,
                        group.title,
                        "data",
                        tuple(uses.get(key, ())),
                        search_text(title, KEYWORDS.get(key, ""), f"{desc} {group.title}"),
                    )
                    for key, title, desc in group.reports
                ],
            )
        )
    return areas


def uses(hide: frozenset[str] = frozenset()) -> list[tuple[Use, int]]:
    """Each use with how many of its reports exist, but those in ``hide`` (as ``catalogue``). This release's new
    reports aren't offered when none of them is there, say because they're all for something no client has on."""
    known = {e.key for a in catalogue(hide) for e in a.entries}
    counted = [(u, sum(1 for k in u.reports if k in known)) for u in jobs()]
    return [(u, n) for u, n in counted if n or u.key != NEW]


def count(hide: frozenset[str] = frozenset()) -> int:
    return sum(len(a.entries) for a in catalogue(hide))
