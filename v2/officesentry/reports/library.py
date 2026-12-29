"""Every report, by group and by what somebody is doing: what the Reports page (``web/all_reports.py``), its search
(``web/report_search.py``) and the report menus list, and how many there are.

Detail reports come from ``data_reports.grouped()`` at call time, so a report
declared anywhere (``registry.report``) shows up here without changes. ``USES``
groups reports by what an MSP is doing ("Someone is leaving") with the question
that answers under it ("Has a leaver lost all access?"): each lists its reports,
best first, a report can join the end of one with ``uses=`` in its declaration,
and ``steps`` names the detailed reports to go through after them
(``specific/jobs.py``). ``FOR_CLIENTS`` is the reports worth sending a client.
Every report is in at least one job. ``KEYWORDS``
(from the declarations' ``keywords=``) adds words people search
for that aren't in a report's title or description, the short forms technicians
type among them ("ca sessions", "pim", "exo"). Keys that aren't
registered are skipped, so a job can name a report another change adds.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import __version__
from ..collectors import REGISTRY
from . import data_reports
from .registry import DECLARED, GROUP_TITLES, KEYWORDS, declared_uses, listed_as, parts_of


@dataclass(frozen=True)
class Use:
    key: str
    title: str
    description: str
    listed: tuple[str, ...]  # the job's reports, most useful first
    question: str = ""  # what it answers
    steps: str = ""  # the key of its detailed reports in specific/jobs.py

    @property
    def reports(self) -> tuple[str, ...]:
        """The listed reports, then any whose declaration names this job in ``uses``."""
        return self.listed + tuple(k for k in declared_uses().get(self.key, ()) if k not in self.listed)


USES: tuple[Use, ...] = (
    Use(
        "support-calls",
        "Answering support calls",
        "What people ring about most: signing in, missing mail, a full mailbox, a deleted file.",
        (
            "service-health",
            "sign-ins",
            "auth-methods",
            "quarantine",
            "mailbox-size",
            "mailbox-permissions",
            "auto-replies",
            "group-membership",
            "deleted-items",
        ),
        question="Why can't they get in, or find it?",
        steps="support-calls",
    ),
    Use(
        "offboarding",
        "Someone is leaving",
        "Someone has left: check their access is gone, their mail isn't forwarded and their licences come back.",
        (
            "leavers",
            "inactive",
            "licences",
            "mailboxes",
            "inbox-rules",
            "auto-replies",
            "mailbox-permissions",
            "mailbox-holds",
            "onedrive",
            "file-permissions",
            "shared-files",
            "admins",
            "devices",
            "mobile-devices",
            "groups",
            "group-membership",
            "distribution-lists",
            "all-users",
            "deleted-items",
        ),
        question="Has a leaver lost all access?",
        steps="leaver",
    ),
    Use(
        "onboarding",
        "Someone is starting",
        "Someone has joined: check they have the licence and groups their team has, have set up their second factor, "
        "and have signed in.",
        (
            "new-starters",
            "licences",
            "mfa",
            "group-membership",
            "devices",
            "autopilot",
        ),
        question="Is a new starter ready to work?",
        steps="starter",
    ),
    Use(
        "compromise",
        "Suspected break-in",
        "Someone may have someone else's password: where and how they signed in, failed and risky sign-ins, "
        "mail rules and forwarding, new app consents and what admins changed.",
        (
            "people-first",
            "sign-ins",
            "risky-users",
            "security-alerts",
            "inbox-rules",
            "mailboxes",
            "mailbox-permissions",
            "mail-flow",
            "mobile-devices",
            "files-and-mailboxes",
            "apps",
            "legacy-auth",
            "mfa",
            "admin-activity",
            "email-threats",
            "quarantine",
            "mail-protection",
            "mailbox-auditing",
        ),
        question="Was this account compromised?",
        steps="break-in",
    ),
    Use(
        "lost-device",
        "A device is lost or stolen",
        "Whether anybody could read what's on it, and what it can still reach.",
        (
            "devices",
            "laptop-protection",
            "mobile-devices",
            "sign-ins",
        ),
        question="Could anybody read what's on it?",
        steps="lost-device",
    ),
    Use(
        "outage",
        "Something has stopped working",
        "Something stopped working: what Microsoft says is down, then what the client's own sign-ins, policies, mail "
        "and directory sync show.",
        ("service-health", "sign-ins", "ca-in-practice", "mail-flow", "quarantine", "mail-apps", "hybrid"),
        question="Is it Microsoft, or is it us?",
    ),
    Use(
        "new-client",
        "Taking on a client",
        "What you need to know in the first week.",
        (
            "review",
            "people-first",
            "admins",
            "mfa",
            "conditional-access",
            "mailboxes",
            "domains",
            "guests",
            "leavers",
            "subscriptions",
        ),
        question="What have we taken on?",
        steps="new-client",
    ),
    Use(
        "quarterly",
        "Preparing a client review",
        "What a client review meeting covers: the summary, what changed, and the trends behind it.",
        (
            "review",
            "changes",
            "people-first",
            "secure-score",
            "mfa",
            "admins",
            "conditional-access",
            "licences",
            "licence-features",
            "guests",
            "laptop-replacement",
            "microsoft-deadlines",
            "domain-names",
            "azure-overview",
        ),
        question="What do we cover at the quarterly review?",
    ),
    Use(
        "insurance",
        "Cyber Essentials or an insurance form",
        "The controls cyber insurers ask about, and the reports that prove each one.",
        (
            "evidence",
            "mfa",
            "auth-methods",
            "admins",
            "conditional-access",
            "legacy-auth",
            "domains",
            "mail-protection",
            "email-threats",
            "phishing-training",
            "mailboxes",
            "devices",
            "laptop-protection",
            "software-weaknesses",
            "installed-apps",
            "intune-policies",
            "azure-backup",
            "azure-security",
            "admin-activity",
            "sign-ins",
            "risky-users",
        ),
        question="What will the insurer ask for?",
        steps="cyber-essentials",
    ),
    Use(
        "renewal",
        "A renewal is coming",
        "Before a renewal or true-up: what's bought, used and spare, what it costs, and which subscriptions and "
        "trials end soon.",
        (
            "subscriptions",
            "licences",
            "licence-rightsizing",
            "usage",
            "licence-changes",
            "licence-features",
        ),
        question="What should they renew?",
        steps="renewal",
    ),
    Use(
        "billing",
        "Checking the bill",
        "Check the client's bill against the tenant: products, quantities, prices, trials and suspended "
        "subscriptions, and licence assignment errors.",
        (
            "subscriptions",
            "licences",
            "licence-changes",
        ),
        question="Does the bill match the tenant?",
    ),
    Use(
        "licences",
        "Cutting licence costs",
        "Paid licences nobody uses, people who could have a cheaper one, accounts that could be shared mailboxes, "
        "and people who've stopped signing in.",
        (
            "licences",
            "licence-rightsizing",
            "usage",
            "inactive",
            "shared-mailboxes",
            "licence-features",
            "copilot",
            "cloud-pcs",
            "phone-numbers",
            "phone-calls",
        ),
        question="Which licences are going to waste?",
        steps="cut-costs",
    ),
    Use(
        "laptops",
        "Planning a laptop refresh",
        "Which to replace, when, and what to budget.",
        (
            "laptop-replacement",
            "devices",
            "laptop-protection",
        ),
        question="Which need replacing first?",
        steps="laptops",
    ),
    Use(
        "stopping",
        "Finding what will stop working soon",
        "Secrets, certificates, names and Microsoft features with a date to act before.",
        (
            "microsoft-deadlines",
            "apps",
            "domain-names",
            "autopilot",
            "service-health",
        ),
        question="What runs out, and when?",
        steps="stopping",
    ),
    Use(
        "admin-rights",
        "Reviewing admin rights",
        "Everyone who can change the client's Microsoft 365: standing and temporary admins, those limited to a part of "
        "it, who could end up with more, and what admins did.",
        (
            "admins",
            "routes-to-admin",
            "pim-activations",
            "access-reviews",
            "intune-admins",
            "admin-units",
            "azure-security",
            "admin-activity",
        ),
        question="Who has admin rights?",
        steps="review-admins",
    ),
    Use(
        "review-apps",
        "Reviewing connected apps",
        "What apps can reach, who approved them, and which nobody uses.",
        (
            "apps",
            "unused-apps",
            "ai-tools",
        ),
        question="What can they reach?",
        steps="review-apps",
    ),
    Use(
        "sharing",
        "Checking who outside can get in",
        "Who outside the organisation can reach what: guests, shared files and sites, and mailbox access.",
        (
            "outside-organisations",
            "guests",
            "shared-files",
            "site-access",
            "site-permissions",
            "file-permissions",
            "sharepoint",
            "onedrive",
            "teams",
            "groups",
            "group-membership",
            "tenant-settings",
            "trusted-access",
            "mailbox-permissions",
            "data-protection",
            "copilot-ready",
            "ai-tools",
        ),
        question="Who can access client data?",
    ),
    Use(
        "cleanup",
        "Tidying up",
        "What nobody uses any more: stale accounts, apps unused for months that still hold permissions, empty and "
        "nested groups, managers who have left, and what's in the recycle bin.",
        (
            "inactive",
            "unused-apps",
            "group-structure",
            "all-users",
            "apps",
            "deleted-items",
            "devices",
            "routes-to-admin",
        ),
        question="What does nobody use any more?",
        steps="tidy-up",
    ),
    Use(
        "storage",
        "Storage is filling up",
        "What's filling SharePoint, OneDrive and mailboxes, and what can go.",
        (
            "sharepoint-storage",
            "sharepoint",
            "onedrive",
            "mailbox-size",
            "shared-mailboxes",
            "mailbox-holds",
            "distribution-lists",
        ),
        question="What's filling their storage?",
    ),
    Use(
        "phishing-resistant",
        "Moving people to passkeys",
        "Moving admins, then everyone, to passkeys: who signs in with what, what the methods policy allows, and "
        "which Conditional Access policies require it.",
        ("auth-methods", "mfa", "admins", "conditional-access", "ca-in-practice", "legacy-auth"),
        question="Who's ready for passkeys?",
    ),
)


# The reports each release adds, newest release first: the running one's are a job of their own on the Reports page
# (``whats_new``), so they're found without reading the release notes. A key that isn't there yet is skipped.
ADDED: dict[str, tuple[str, ...]] = {
    "2.25": ("ai-tools",),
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


# The reports worth sending a client: about something its owner can decide, pay for or put right, in words they'd use.
# Any other can be emailed too, but it's written for whoever does the work. The Reports page lists these on their own.
FOR_CLIENTS: tuple[str, ...] = (
    "review",
    "evidence",
    "changes",
    "new-starters",
    "leavers",
    "inactive",
    "mfa",
    "admins",
    "secure-score",
    "data-protection",
    "guests",
    "outside-organisations",
    "shared-files",
    "sharepoint-storage",
    "phone-numbers",
    "mailboxes",
    "shared-mailboxes",
    "email-threats",
    "domains",
    "phishing-training",
    "devices",
    "laptop-protection",
    "software-weaknesses",
    "laptop-replacement",
    "ai-tools",
    "copilot-ready",
    "copilot",
    "licences",
    "licence-rightsizing",
    "subscriptions",
    "usage",
    "cloud-pcs",
    "domain-names",
    "microsoft-deadlines",
    "service-health",
    "azure-overview",
    "azure-backup",
)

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
    part: str = ""  # with ``catalogue(parts=True)``: the title of the report whose page shows it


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


def _words(key: str, hide: frozenset[str]) -> str:
    """What people type for a report: its keywords, and the names and keywords of the parts its reader opens."""
    parts = [f"{DECLARED[p].title} {KEYWORDS.get(p, '')}" for p in parts_of(key) if p not in hide]
    return " ".join(filter(None, (KEYWORDS.get(key, ""), *parts)))


def _about(key: str, description: str, group: str) -> str:
    """The words in a report's search that count for least: what it shows, its group in the menus, and its area, which
    was its group until 2.14 and is what roles still go by."""
    area = dict(GROUP_TITLES).get((DECLARED[key].group if key in DECLARED else "") or "", "")
    return " ".join(filter(None, (description, group, area)))


def from_addon(key: str) -> bool:
    """Whether a detail report is only there while something optional is on: the audit log, domain lookups or
    Azure."""
    return DECLARED[key].shown is not None or all(REGISTRY[name].addon for name in data_reports.REPORTS[key][2])


def catalogue(hide: frozenset[str] = frozenset(), parts: bool = False) -> list[Area]:
    """Every report once, under its area, with the summaries first, but the reports and summaries in ``hide``
    (``data_reports.hidden()``: an add-on's report where it isn't on; for a client account, what its client's
    portal leaves out). ``parts`` lists the reports shown on another one's page as well (``registry.grouped``)."""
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
    for group in data_reports.grouped(hide, parts):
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
                        search_text(title, _words(key, hide), _about(key, desc, group.title)),
                        part=DECLARED[listed_as(key, hide)].title if parts and listed_as(key, hide) != key else "",
                    )
                    for key, title, desc in group.reports
                ],
            )
        )
    return areas


def count(hide: frozenset[str] = frozenset()) -> int:
    """How many reports there are: the only number the app, its documents and the website give. Every report in the
    menus is one, the monthly review, evidence, What changed and Findings among them, and one on another's page isn't.
    The documents give it with nothing hidden; a page, for what the person opens (``web/report_search.opens``)."""
    return sum(len(a.entries) for a in catalogue(hide))


def not_there(hide: frozenset[str]) -> list[tuple[str, int]]:
    """The reports that aren't counted because what they come from isn't on: (what that is, how many)."""
    found: dict[str, int] = {}
    for a in catalogue():
        for e in a.entries:
            if e.key in hide and e.key in DECLARED and (needs := DECLARED[e.key].comes_from):
                found[needs] = found.get(needs, 0) + 1
    return list(found.items())
