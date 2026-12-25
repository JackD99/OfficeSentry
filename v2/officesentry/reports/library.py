"""The report library: every report in one searchable list, by group and by the question it answers.

Detail reports come from ``data_reports.grouped()`` at call time, so a report
declared anywhere (``registry.report``) shows up here without changes. ``USES``
groups reports by the job an MSP is doing, worded as the question it answers
("Has a leaver lost all access?") with the job's name beside it (``also``): each
job lists its reports, best first, and a report can join the end of one with
``uses=`` in its declaration. Every report is in at least one job. ``KEYWORDS``
(from the declarations' ``keywords=``) adds words people search
for that aren't in a report's title or description, the short forms technicians
type among them ("ca sessions", "pim", "exo"). Keys that aren't
registered are skipped, so a job can name a report another change adds.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from .. import __version__
from ..collectors import REGISTRY
from ..text import plural
from . import data_reports
from .registry import DECLARED, GROUP_TITLES, KEYWORDS, declared_uses, listed_as, parts_of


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
        (
            "new-starters",
            "licences",
            "mfa",
            "group-membership",
            "devices",
            "autopilot",
        ),
        also="Onboarding check",
    ),
    Use(
        "offboarding",
        "Has a leaver lost all access?",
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
        also="Offboarding check",
    ),
    Use(
        "quarterly",
        "What do we cover at the quarterly review?",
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
        also="External sharing",
    ),
    Use(
        "admin-rights",
        "Who has admin rights?",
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
        also="Admin access review",
    ),
    Use(
        "storage",
        "What's filling their storage?",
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
        also="Storage cleanup",
    ),
    Use(
        "licences",
        "Which licences are going to waste?",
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
        also="Licence savings",
    ),
    Use(
        "compromise",
        "Was this account compromised?",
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
        also="Investigate a compromised account",
    ),
    Use(
        "outage",
        "Is it Microsoft, or is it us?",
        "Something stopped working: what Microsoft says is down, then what the client's own sign-ins, policies, mail "
        "and directory sync show.",
        ("service-health", "sign-ins", "ca-in-practice", "mail-flow", "quarantine", "mail-apps", "hybrid"),
        also="Troubleshoot a problem",
    ),
    Use(
        "renewal",
        "What should they renew?",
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
        also="Licence renewal",
    ),
    Use(
        "billing",
        "Does the bill match the tenant?",
        "Check the client's bill against the tenant: products, quantities, prices, trials and suspended "
        "subscriptions, and licence assignment errors.",
        (
            "subscriptions",
            "licences",
            "licence-changes",
        ),
        also="Billing check",
    ),
    Use(
        "cleanup",
        "What does nobody use any more?",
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
        also="Directory clean-up",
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
    """Whether a detail report is only there while something optional is on: the audit log add-on, domain lookups or
    Azure. docs/checks.md, the README and the website leave these out of how many detail reports there are."""
    return DECLARED[key].shown is not None or all(REGISTRY[name].addon for name in data_reports.REPORTS[key][2])


def breakdown(entries: Iterable[Entry]) -> str:
    """What these reports are, in words: "79 detail reports, 4 summaries and 5 from optional extras". The first figure
    is the one the README and the website give, whatever is switched on."""
    kinds = ["summary" if e.kind != "data" else "extra" if from_addon(e.key) else "detail" for e in entries]
    detail, summaries, extras = (kinds.count(kind) for kind in ("detail", "summary", "extra"))
    words = [plural(detail, "detail report")]
    if summaries:
        words.append(plural(summaries, "summary", "summaries"))
    if extras:
        words.append(f"{extras} from optional extras")
    return " and ".join(p for p in (", ".join(words[:-1]), words[-1]) if p)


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


def uses(hide: frozenset[str] = frozenset()) -> list[tuple[Use, int]]:
    """Each use with how many of its reports exist, but those in ``hide`` (as ``catalogue``). This release's new
    reports aren't offered when none of them is there, say because they're all for something no client has on."""
    known = {e.key for a in catalogue(hide) for e in a.entries}
    counted = [(u, sum(1 for k in u.reports if k in known)) for u in jobs()]
    return [(u, n) for u, n in counted if n or u.key != NEW]


def count(hide: frozenset[str] = frozenset()) -> int:
    return sum(len(a.entries) for a in catalogue(hide))
