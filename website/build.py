"""Builds the Office Sentry website (the product page and the docs) into website/_site.

    pip install -r website/requirements.txt
    python website/build.py
    python -m http.server -d website/_site 8080     # then open http://localhost:8080

The product page is templates/home.html. The docs are the repository's own Markdown files, listed in
SECTIONS below, so a doc is edited where it lives (on GitHub or in a pull request) and the site shows the
change at the next deploy. A new file in v2/docs/ appears under "Guides" by itself. Links between docs
become links between pages, links to anything else in the repository go to GitHub, and headings keep
GitHub's anchors, so the same Markdown links work on GitHub and on the site. README.md explains the rest.

Settings come from the environment (the Deploy workflow sets them):
  SITE_URL            the site's address (default https://officesentry.co.uk)
  SITE_DEMO_URL       the demo's address (default: the site's with "demo." in front)
  SITE_SOURCE_PUBLIC  "true" once the repository is public: shows the GitHub links (default false)
  SITE_CONTACT        where interested MSPs get in touch: an email address or an https:// link (default none)
  SITE_PREVIEW        "true" shows what the next release adds too, as it will look once released (default false)
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import posixpath
import re
import shutil
import struct
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdit_py_plugins.anchors import anchors_plugin
from pygments import highlight as pygments_highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound
from releases import MarkerError, Releases, released_changes, released_only
from security_txt import PATH as SECURITY_TXT
from security_txt import security_txt

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "_site"
REPO = "JackD99/OfficeSentry"
BRANCH = "main"
GITHUB = f"https://github.com/{REPO}"


@dataclass
class Doc:
    path: str  # in the repository
    slug: str  # the page is /docs/<slug>/
    title: str = ""  # default: the file's first heading
    search_title: str = ""  # for search results and browser tabs, where the title alone doesn't say enough
    section: str = ""  # only this "## " section of the file (for the root README's Quick start)
    blurb: str = ""  # one line for the docs home page
    lead: str = ""  # a template shown above the page's own words, for what only the site's readers need
    own_words: bool = False  # `lead` replaces the file's words instead of going above them
    fold: bool = False  # fold the long sections, on a page too long to scroll (fold_sections)
    text: str = ""  # the Markdown the site shows: the file without what's not released yet
    html: str = ""
    toc: list = field(default_factory=list)
    search: list = field(default_factory=list)

    @property
    def url(self) -> str:
        return f"/docs/{self.slug}/"


SECTIONS = [
    (
        "Get started",
        [
            Doc(
                "README.md",
                "quick-start",
                "Quick start",
                section="Quick start",
                search_title="Install Office Sentry with Docker",
                blurb="Run it with Docker, create the read-only app and add your first client.",
            ),
            Doc(
                "v2/DEPLOY.md",
                "install",
                "Running it on your own server",
                search_title="Run Office Sentry on your own server",
                blurb="Docker on a Linux server: HTTPS, monitoring, sign-in protection, data retention and Windows.",
            ),
            Doc(
                "v2/docs/onboarding-a-client.md",
                "onboarding",
                blurb="Four steps from a client's name to their first report.",
            ),
            Doc(
                "v2/docs/troubleshooting.md",
                "troubleshooting",
                blurb="The common setup and collection errors, and how to fix them.",
            ),
            Doc(
                "v2/docs/getting-help.md",
                "getting-help",
                blurb="Where to look first, the support package to attach to a bug report, and what it leaves out.",
            ),
            Doc(
                "v2/docs/known-problems.md",
                "known-problems",
                blurb="What's known to be wrong in each version, what still works, and which update puts it right.",
            ),
        ],
    ),
    (
        "Manage clients",
        [
            Doc(
                "v2/docs/onboarding-many-clients.md",
                "onboarding/many",
                blurb="Import from a spreadsheet or Partner Center, and follow each client through approval.",
            ),
            Doc(
                "v2/docs/client-connection.md",
                "client-connection",
                blurb="What each warning and error on a client means, and how to fix it.",
            ),
            Doc(
                "v2/docs/client-portal.md",
                "client-portal",
                blurb="Choose what your clients see, check it as they see it, and answer their replies.",
            ),
            Doc(
                "v2/docs/seats-to-bill.md",
                "seats-to-bill",
                blurb="Count the people and computers at each client, beside the number you agreed.",
            ),
            Doc(
                "v2/docs/distributor-bills.md",
                "distributor-bills",
                blurb="Compare your distributor's bill with the licences each client really has.",
            ),
            Doc(
                "v2/docs/our-standard.md",
                "our-standard",
                blurb="Choose the checks you promise at each service level, and see which clients are below them.",
            ),
            Doc(
                "v2/docs/own-checks.md",
                "own-checks",
                blurb="Turn a filtered report into a check of your own, and see which clients fail it.",
            ),
            Doc(
                "v2/docs/renewals.md",
                "renewals",
                blurb="Decide how many licences to renew, see what that costs, and get the client's approval.",
            ),
            Doc(
                "v2/docs/year-plan.md",
                "year-plan",
                blurb="Show a client what they'll need to spend next year, by quarter, on one page.",
            ),
            Doc(
                "v2/docs/client-overrides.md",
                "client-overrides",
                blurb="Give one client its own value for a setting that applies to all clients, and see who differs.",
            ),
            Doc(
                "v2/docs/client-sign-in.md",
                "client-sign-in",
                blurb="Let your clients' people sign in with their own work account, from their own tenant.",
            ),
            Doc(
                "v2/docs/offboarding-a-client.md",
                "offboarding",
                blurb="Put a client on hold, hide it, or delete it and everything stored about it.",
            ),
        ],
    ),
    (
        "Run your server",
        [
            Doc(
                "v2/docs/updating.md",
                "updating",
                blurb="With the Update button or by hand, new permissions, and going back to the version you had.",
            ),
            Doc(
                "v2/docs/backups.md",
                "backups",
                search_title="Back up Office Sentry",
                blurb="What happens every night, keeping a copy somewhere else, and checking that it restores.",
            ),
            Doc(
                "v2/docs/restoring.md",
                "restoring",
                blurb="On the same server, on a new one, or from an off-site copy when the server is lost.",
            ),
            Doc(
                "v2/docs/keys.md",
                "keys",
                blurb="What to save in your password manager, lost keys, and changing them if they leak.",
            ),
            Doc(
                "v2/docs/server-size.md",
                "server-size",
                blurb="How much disk to plan for, and how fast pages are with 25, 100 and 250 clients.",
            ),
            Doc(
                "v2/docs/securing-the-portal.md",
                "securing",
                blurb="What the portal does by itself, what you have to do, and reverse proxy setups.",
            ),
            Doc(
                "v2/docs/if-someone-gets-in.md",
                "if-someone-gets-in",
                blurb="What to do about a compromised account, client or server, and what to set up before it happens.",
            ),
        ],
    ),
    (
        "Set up more",
        [
            Doc(
                "v2/docs/staff-sign-in.md",
                "staff-sign-in",
                blurb="Let your team sign in with their Microsoft account, with roles assigned in Entra.",
            ),
            Doc(
                "v2/docs/audit-log-addon.md",
                "audit-log-addon",
                search_title="Keep the Microsoft 365 audit log for every client",
                blurb="An optional second app that keeps who deleted, downloaded or shared files and who opened "
                "someone else's mailbox.",
            ),
            Doc(
                "v2/docs/defender-app.md",
                "defender-app",
                blurb="A second app that reads the software on devices and its known weaknesses, for clients with "
                "Defender for Endpoint.",
            ),
            Doc(
                "v2/docs/azure.md",
                "azure",
                search_title="Azure reports for MSPs: servers, backups and access",
                blurb="Report on a client's Azure: what's there, whether servers are backed up, and who has access.",
            ),
            Doc(
                "v2/docs/domain-names.md",
                "domain-names",
                search_title="Track when clients' domain names expire",
                blurb="Know when each client's domain names run out, before their email and website stop.",
            ),
            Doc(
                "v2/docs/how-often-clients-are-read.md",
                "how-often-clients-are-read",
                blurb="What's read through the day and what waits for the night, and how to change it.",
            ),
            Doc(
                "v2/docs/autotask.md",
                "autotask",
                search_title="Autotask tickets from Microsoft 365 alerts",
                blurb="A ticket in your Autotask, in the client's company, for the alerts you choose.",
            ),
            Doc(
                "v2/docs/connectwise.md",
                "connectwise",
                search_title="ConnectWise PSA tickets from Microsoft 365 alerts",
                blurb="A ticket in your ConnectWise PSA, in the client's company, for the alerts you choose.",
            ),
            Doc(
                "v2/docs/halopsa.md",
                "halopsa",
                search_title="HaloPSA tickets from Microsoft 365 alerts",
                blurb="A ticket in your HaloPSA, for the right client, for the alerts you choose.",
            ),
            Doc(
                "v2/docs/hudu-and-it-glue.md",
                "hudu-and-it-glue",
                search_title="Microsoft 365 documentation in Hudu and IT Glue",
                blurb="Keep a record of each client's Microsoft 365 up to date in your documentation tool.",
            ),
            Doc(
                "v2/docs/standard-answers.md",
                "standard-answers",
                blurb="Write what forms ask about your own service once, for the clients you choose.",
            ),
            Doc(
                "v2/docs/report-library.md",
                "report-library",
                search_title="Over a thousand specific Microsoft 365 reports",
                blurb="Find the one answer you need: by search, by category or by the job in front of you.",
            ),
            Doc(
                "v2/docs/auditor-links.md",
                "auditor-links",
                blurb="Give an auditor or insurer one client's evidence pack, without an account.",
            ),
            Doc(
                "v2/docs/mcp.md",
                "mcp",
                search_title="Ask an AI assistant about your Microsoft 365 clients (MCP)",
                blurb="Let your team ask an assistant about their clients, over a read-only connection.",
            ),
        ],
    ),
    (
        "Deploy",
        [
            Doc(
                "v2/docs/deploy/README.md",
                "deploy",
                "Choosing a platform",
                blurb="Which guide to follow, what every platform needs, and keys from a secret store.",
            ),
            Doc(
                "v2/docs/deploy/portainer.md",
                "deploy/portainer",
                search_title="Host Office Sentry with Portainer",
                blurb="One stack with HTTPS, behind your own proxy, backups and updates.",
            ),
            Doc(
                "v2/docs/deploy/container-managers.md",
                "deploy/container-managers",
                blurb="The same stack in Dockge, Komodo, Coolify and Dokploy.",
            ),
            Doc(
                "v2/docs/deploy/nas.md",
                "deploy/nas",
                "Unraid, Synology, TrueNAS",
                search_title="Host Office Sentry on Unraid, Synology or TrueNAS",
                blurb="On a NAS, with its own folders, scheduled backups and reverse proxy.",
            ),
            Doc(
                "v2/docs/deploy/kubernetes.md",
                "deploy/kubernetes",
                search_title="Host Office Sentry on Kubernetes",
                blurb="Manifests for AKS, EKS, GKE, k3s and others: one pod, a disk, backups and restores.",
            ),
            Doc(
                "v2/docs/deploy/azure.md",
                "deploy/azure",
                "Azure",
                search_title="Host Office Sentry on Azure",
                blurb="A small Linux VM set up with one paste, its firewall, backups and updates.",
            ),
            Doc(
                "v2/docs/deploy/aws.md",
                "deploy/aws",
                "AWS",
                search_title="Host Office Sentry on AWS",
                blurb="A Lightsail or EC2 server set up with one paste, its firewall, snapshots and updates.",
            ),
            Doc(
                "v2/docs/deploy/other-clouds.md",
                "deploy/other-clouds",
                blurb="DigitalOcean, Google Cloud, Linode, Vultr, Oracle Cloud and any VPS that takes cloud-init.",
            ),
            Doc(
                "v2/docs/deploy/cloudflare.md",
                "deploy/cloudflare",
                search_title="Put Office Sentry behind Cloudflare",
                blurb="DNS only, a Cloudflare Tunnel with Access, or proxied, and what Cloudflare must leave alone.",
            ),
            Doc(
                "v2/docs/deploy/private.md",
                "deploy/private",
                blurb="Three ways to let only your team open the portal, and exactly what stops working.",
            ),
        ],
    ),
    (
        "Reference",
        [
            Doc(
                "v2/README.md",
                "reference",
                "Reports and features",
                search_title="Microsoft 365 reports and features for MSPs",
                blurb="Every report and check, Exchange data, sign-in security, national clouds.",
            ),
            Doc(
                "v2/docs/checks.md",
                "checks",
                search_title="Microsoft 365 security checks and reports: the full list",
                blurb="Every check with its data source, detail report and permission.",
            ),
            Doc(
                "v2/docs/client-grades.md",
                "client-grades",
                blurb="How a client's A to E grade is worked out, and how clients of the same size compare.",
            ),
            Doc(
                "v2/docs/api.md",
                "api",
                search_title="Microsoft 365 reporting API, read-only",
                blurb="Read collected reports from your own scripts: turning it on, tokens and every address.",
            ),
            Doc(
                "v2/docs/what-office-sentry-reads.md",
                "what-it-reads",
                blurb="For clients approving access: every permission, and what is and isn't read.",
            ),
            Doc(
                "examples/README.md",
                "examples",
                "Example reports",
                search_title="Example Microsoft 365 reports (PDF and Excel)",
                blurb="Real PDF and spreadsheet exports, made from fictional demo data.",
                lead="_examples.html",
                own_words=True,
            ),
        ],
    ),
    (
        "How-to",
        [
            Doc(
                "website/pages/how-to/reports.md",
                "how-to",
                blurb="Where to find each Microsoft 365 report: MFA, sign-ins, licences, mail, sharing and devices, "
                "how far back it goes and what it needs.",
            ),
            Doc(
                "website/pages/how-to/mfa-report.md",
                "how-to/mfa-report",
                blurb="Report who has set up MFA and who is actually made to use it, for one tenant with PowerShell "
                "or for every client at once.",
            ),
            Doc(
                "website/pages/how-to/mail-forwarding.md",
                "how-to/mail-forwarding",
                blurb="Find every mailbox forwarding mail outside, from mailbox settings and inbox rules, and whether "
                "the tenant allows it.",
            ),
            Doc(
                "website/pages/how-to/mailbox-permissions.md",
                "how-to/mailbox-permissions",
                blurb="List full access, send as and send on behalf for every Exchange Online mailbox with PowerShell, "
                "and what to look for.",
            ),
            Doc(
                "website/pages/how-to/inactive-users.md",
                "how-to/inactive-users",
                blurb="List accounts nobody has signed in to for 90 days, in Entra or with PowerShell, and what to "
                "check before you block them.",
            ),
            Doc(
                "website/pages/how-to/unused-licences.md",
                "how-to/unused-licences",
                blurb="Licences on blocked and inactive accounts, paid licences nobody is assigned, people on a bigger "
                "plan than they use, and the saving.",
            ),
            Doc(
                "website/pages/how-to/cyber-essentials.md",
                "how-to/cyber-essentials",
                blurb="Which Cyber Essentials controls Microsoft 365 can evidence, how to gather it, and what's left "
                "for you to answer.",
            ),
            Doc(
                "website/pages/how-to/sharepoint-storage.md",
                "how-to/sharepoint-storage",
                blurb="How the SharePoint storage quota works, where the space goes (versions, recycle bins, a few "
                "big sites) and how to get it back.",
            ),
            Doc(
                "website/pages/how-to/external-sharing.md",
                "how-to/external-sharing",
                blurb="What the settings allow, which guests exist and which files are shared outside, and what "
                "Microsoft's free sharing report leaves out.",
            ),
            Doc(
                "website/pages/how-to/sign-in-logs.md",
                "how-to/sign-in-logs",
                blurb="Entra ID keeps sign-in and audit logs for 30 days. Ways to keep them longer, from PowerShell "
                "exports to Log Analytics.",
            ),
            Doc(
                "website/pages/how-to/email-domains.md",
                "how-to/email-domains",
                blurb="Check SPF, DKIM and DMARC for one domain with PowerShell, what good looks like, and how to "
                "watch every client's domains.",
            ),
            Doc(
                "website/pages/how-to/audit-log.md",
                "how-to/audit-log",
                search_title="Microsoft 365 audit log: who deleted, shared or opened it",
                blurb="Search the Microsoft 365 audit log for files deleted or shared, mail opened by someone else "
                "and new inbox rules, and keep it for every client.",
            ),
        ],
    ),
    (
        "Compare",
        [
            Doc(
                "website/pages/compare/reporting-tools.md",
                "compare",
                blurb="Microsoft's admin centres, PowerShell, CIPP, AdminDroid and Office Sentry compared for MSP "
                "reporting.",
            ),
            Doc(
                "website/pages/compare/admindroid.md",
                "compare/admindroid",
                search_title="AdminDroid alternative for MSPs, free and open source",
                blurb="An AdminDroid alternative for MSPs? Office Sentry and AdminDroid compared on cost, reports, "
                "audit trail and views across clients.",
            ),
            Doc(
                "website/pages/compare/cipp.md",
                "compare/cipp",
                search_title="CIPP and Office Sentry compared for MSPs",
                blurb="CIPP manages your clients' Microsoft 365; Office Sentry reports on it and keeps the history. "
                "How they differ, and why to use both.",
            ),
        ],
    ),
    (
        "Project",
        [
            Doc(
                "SECURITY.md",
                "security",
                "Security",
                search_title="Security model",
                blurb="The security model, and how to report a vulnerability privately.",
                lead="_security_lead.html",
                fold=True,
            ),
            Doc("CHANGELOG.md", "changelog", "What's new", blurb="What changed in each release."),
            Doc("ROADMAP.md", "roadmap", "Roadmap", blurb="What's planned next, and what's out of scope."),
            Doc(
                "DEVELOPING.md",
                "developing",
                "Developer guide",
                blurb="Running it locally, how it fits together, tests and simulated Microsoft responses.",
            ),
            Doc(
                "CONTRIBUTING.md",
                "contributing",
                "Contributing",
                blurb="Setting up for development, and how changes are built and checked.",
            ),
            Doc(
                "SUPPORT.md",
                "support",
                "Support",
                blurb="Where to ask what, what to send with a bug report, and what never goes in an issue.",
            ),
        ],
    ),
]
GUIDES = "Guides"  # v2/docs/*.md not listed above

# The front page's "What's new" band: a feature release's headline changes, in words for the people who'd use
# them, each linking to where it's explained. Newest release first: the site shows the newest one CHANGELOG.md
# gives a date ("New in 2.3"), so the next release's list can grow on main, an item as each change merges,
# without showing before the release is out. A preview build (SITE_PREVIEW) shows it as "Coming in 2.4".
# `icon` is one of the icons in templates/home.html. Drop the oldest list once a newer one is released.
WHATS_NEW = [
    {
        "version": "2.29.0",
        "title": "Tell them first, then see more",  # the band's heading
        # a sentence under it
        "summary": "119 more reports that say more about a client, each one off until you tick that you've told them. No "
        "new permissions to approve.",
        "chip": "Extra data, once clients know",  # a few words for the link at the top of the page
        "items": [  # up to six {"icon", "title", "text", "href", "link"}: "link" names the page "href" opens
            {
                "icon": "shield",
                "title": "Off until you've told them",
                "text": "Every client starts with it off. There's a message ready to send, and switching it off again can "
                "delete what was kept.",
                "href": "/docs/what-it-reads/",
                "link": "What clients read",
            },
            {
                "icon": "search",
                "title": "The apps on each computer",
                "text": "Which company computers have an app, which are behind, and which are missing what the others have. "
                "Never a personal device.",
                "href": "/docs/report-library/",
                "link": "The report library",
            },
            {
                "icon": "review",
                "title": "Who changed what",
                "text": "A year of changes in Intune and Windows 365, and in Exchange and SharePoint with the audit log "
                "add-on.",
                "href": "/docs/report-library/",
                "link": "The report library",
            },
        ],
        "also": [  # smaller changes, a few words each
            "What was behind each alert",
            "Files named like passwords",
            "Everything on the email block list",
            "Work apps on phones",
        ],
    },
    {
        "version": "2.28.0",
        "title": "Over 1,600 answers",
        "summary": "Over 300 more reports in the library, about email, devices, files, Teams, alerts and what changed "
        "overnight. No new permissions to approve.",
        "chip": "Over 1,600 reports",
        "items": [
            {
                "icon": "search",
                "title": "What changed overnight",
                "text": "Mailboxes, forwarding, inbox rules, sharing and mail protection, compared with the night before, "
                "and who makes the changes.",
                "href": "/docs/report-library/",
                "link": "The report library",
            },
            {
                "icon": "shield",
                "title": "Email, setting by setting",
                "text": "Who is let past the filter, which policies do nothing, who placed each legal hold, and who fell "
                "for a phishing test.",
                "href": "/docs/report-library/",
                "link": "The report library",
            },
            {
                "icon": "review",
                "title": "More read, nothing new to approve",
                "text": "What Intune sends out, what kinds of file fill each site, and how Defender rates each device.",
                "href": "/docs/what-it-reads/",
                "link": "What it reads",
            },
        ],
        "also": [
            "Who Microsoft writes to",
            "Secure Score beside similar companies",
            "Phone numbers with no emergency address",
            "Teams meetings by department",
        ],
    },
    {
        "version": "2.27.0",
        "title": "Over a thousand answers",
        "summary": "A library of over a thousand specific reports, each the answer to one question. And one command, or "
        "one form in Azure, to your own Office Sentry. No new permissions to approve.",
        "chip": "The report library",
        "items": [
            {
                "icon": "search",
                "title": "The report library",
                "text": "Who can search everybody's mail? Which leavers still have a licence? Ask in your own words, or "
                "start from the job in front of you.",
                "href": "/docs/report-library/",
                "link": "The report library",
            },
            {
                "icon": "review",
                "title": "Install with one command",
                "text": "It asks three questions, starts Office Sentry with HTTPS and prints the link for your admin "
                "account. On Azure, a form makes the server too.",
                "href": "/docs/quick-start/",
                "link": "Quick start",
            },
            {
                "icon": "shield",
                "title": "Admins Entra ID doesn't show",
                "text": "Who was added to Exchange's own admin groups, and can search everyone's mailbox without "
                "holding a role.",
                "href": "/docs/what-it-reads/",
                "link": "What it reads",
            },
        ],
        "also": [  # smaller changes, a few words each
            "Sign-ins from unmanaged devices",
            "Who can use each app",
            "Unused groups",
            "Cost by department",
        ],
    },
]

# The docs home page's way in: the four jobs in order, each with the pages for it as (slug, anchor, words). A page
# that isn't released yet is left out.
START = [
    (
        "Install",
        "Put Office Sentry on a server of your own.",
        [
            ("quick-start", "", "Quick start"),
            ("install", "what-you-need", "What you need"),
            ("deploy", "", "Choose a platform"),
        ],
    ),
    (
        "Connect",
        "Add a client and get their approval.",
        [
            ("onboarding", "", "Add a client"),
            ("onboarding/many", "", "Add many clients"),
            ("what-it-reads", "", "What clients approve"),
        ],
    ),
    (
        "Verify",
        "Check that the data is complete.",
        [
            ("client-connection", "", "Connection health"),
            ("install", "is-it-working", "Is it working?"),
            ("troubleshooting", "", "Troubleshooting"),
        ],
    ),
    (
        "Maintain",
        "Keep it safe and up to date.",
        [
            ("install", "backups", "Backups"),
            ("install", "updating", "Updates"),
            ("securing", "", "Secure the portal"),
            ("if-someone-gets-in", "", "If someone gets in"),
        ],
    ),
]

# Every example report, by who it's for and the question it answers, in the order the site lists them. The front
# page shows the first four of each. The build stops when an example in examples/README.md isn't here.
CLIENT_EXAMPLES = {
    "monthly-security-licensing-review.pdf": "What needs doing this month?",
    "quarterly-review.pdf": "What changed over the last three months?",
    "insurance-evidence-pack.pdf": "What can we tell our cyber insurer?",
    "recommended-projects.pdf": "What should we plan and budget for?",
    "monthly-review-summary.pdf": "What are the two pages a director will read?",
    "cyber-essentials-evidence.pdf": "Are we ready for Cyber Essentials?",
}
ENGINEER_EXAMPLES = {
    "mfa-coverage.pdf": "Who can sign in without MFA?",
    "conditional-access-coverage.pdf": "Who does each access policy cover?",
    "mailbox-permissions.pdf": "Who can open someone else’s mailbox?",
    "licence-right-sizing.pdf": "Who at Marrowfield Care Homes could move to a cheaper licence?",
    "mail-forwarding.pdf": "Where is mail being forwarded?",
    "sign-in-activity.pdf": "Is anyone guessing passwords?",
    "passwords-and-sign-in-methods.pdf": "Which admins could be phished?",
    "licences-and-subscriptions.pdf": "Which paid licences is nobody using?",
    "sharepoint-storage.pdf": "When will SharePoint run out of space?",
    "account-page.pdf": "What do we know about this account?",
    "what-changed-all-clients.pdf": "What changed this month, for every client?",
    "all-clients-monthly-review.pdf": "Which client needs attention first?",
    "monthly-security-licensing-review.xlsx": "Can I have every finding in a spreadsheet?",
}

# Copied into the site as they are, so the product page and docs can show and link them.
COPIED = {"docs/screenshots": "screenshots", "examples": "examples"}
# Also served from the site's root, where browsers, phones and crawlers look for them without being told.
ROOT_ASSETS = ("favicon.ico", "apple-touch-icon.png")
# The portal's own fonts and their licences (DESIGN.md), served from the site so nothing is fetched elsewhere.
FONTS = ROOT / "v2/officesentry/web/static/fonts"


# -- Settings -------------------------------------------------------------------------------------------------


def lower_host(url: str) -> str:
    """The address with its host in lower case, as search results and link previews should show it."""
    parts = urlsplit(url)
    return parts._replace(netloc=parts.netloc.lower()).geturl()


def settings() -> dict:
    site = lower_host(os.environ.get("SITE_URL", "").strip().rstrip("/") or "https://officesentry.co.uk")
    parts = urlsplit(site)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        sys.exit(f"SITE_URL must be a web address such as https://officesentry.co.uk, not {site!r}")
    demo = lower_host(
        os.environ.get("SITE_DEMO_URL", "").strip().rstrip("/") or f"{parts.scheme}://demo.{parts.netloc}"
    )
    contact = os.environ.get("SITE_CONTACT", "").strip()
    if contact and not contact.startswith("https://"):
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", contact):
            sys.exit(f"SITE_CONTACT must be an email address or an https:// link, not {contact!r}")
        contact = f"mailto:{contact}?subject=Office%20Sentry%20early%20access"
    return {
        "site_url": site,
        "demo_url": demo,
        "github": GITHUB,
        "contact": contact,
        "source_public": os.environ.get("SITE_SOURCE_PUBLIC", "").strip().lower() == "true",
        "preview": os.environ.get("SITE_PREVIEW", "").strip().lower() == "true",
    }


# -- What's released ------------------------------------------------------------------------------------------


def shown_sections(sections: list, releases: Releases) -> list[tuple[str, list[Doc]]]:
    """The sections with each doc's Markdown as the site shows it, leaving out pages with nothing released."""
    kept = []
    for name, docs in sections:
        shown = []
        for doc in docs:
            try:
                text = released_only((ROOT / doc.path).read_text(encoding="utf-8"), doc.path, releases)
            except MarkerError as error:
                sys.exit(str(error))
            if doc.path == "CHANGELOG.md":
                text = released_changes(text, releases)
            if doc.section:
                text = section_of(text, doc.section)
            if text.strip():
                doc.text = text
                shown.append(doc)
        if shown:
            kept.append((name, shown))
    return kept


# -- Markdown -------------------------------------------------------------------------------------------------


def github_slug(text: str) -> str:
    """The anchor GitHub gives a heading: lower case, punctuation dropped, spaces to hyphens."""
    text = text.strip().lower()
    text = "".join(ch for ch in text if ch in " -_" or unicodedata.category(ch)[0] in "LNM")
    return text.replace(" ", "-")


def _highlight(code: str, lang: str, _attrs) -> str:
    try:
        lexer = get_lexer_by_name((lang or "text").split()[0])
    except ClassNotFound:
        return ""
    return pygments_highlight(code, lexer, HtmlFormatter(nowrap=True))


def markdown() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": True, "highlight": _highlight}).enable(["table", "strikethrough"])
    anchors_plugin(
        md, min_level=1, max_level=6, slug_func=github_slug, permalink=True, permalinkSymbol="#", permalinkBefore=False
    )
    return md


def section_of(text: str, heading: str) -> str:
    """One "## heading" section of a file, as a page of its own (its heading becomes the page's)."""
    lines, out, inside = text.splitlines(), [], False
    for line in lines:
        if line.startswith("## "):
            if inside:
                break
            inside = line[3:].strip() == heading
            if inside:
                out.append("# " + line[3:])
                continue
        if inside:
            out.append(line)
    if not out:
        sys.exit(f"No '## {heading}' section to publish")
    return "\n".join(out)


class Links:
    """Turns a doc's relative links into site pages, copied files or GitHub, wherever they point."""

    def __init__(self, docs: list[Doc]):
        self.pages = {d.path: d for d in docs if not d.section}
        self.sections = {(d.path, github_slug(d.section)): d for d in docs if d.section}

    def resolve(self, base: str, target: str) -> str:
        parts = urlsplit(target)
        if parts.scheme or parts.netloc or target.startswith(("#", "mailto:", "/")) or not parts.path:
            return target
        path = posixpath.normpath(posixpath.join(posixpath.dirname(base), parts.path))
        anchor = f"#{parts.fragment}" if parts.fragment else ""
        if (path, parts.fragment) in self.sections:
            return self.sections[(path, parts.fragment)].url
        if path in self.pages:
            return self.pages[path].url + anchor
        if path == "README.md":
            return "/" + anchor
        for source, published in COPIED.items():
            if path.startswith(source + "/") and (ROOT / path).is_file():
                return f"/{published}/{path[len(source) + 1 :]}"
        kind = "tree" if (ROOT / path).is_dir() else "blob"
        return f"{GITHUB}/{kind}/{BRANCH}/{path}{anchor}"


_HTML_URL = re.compile(r'\b(href|src)="([^"]*)"')


def render(md: MarkdownIt, doc: Doc, links: Links) -> None:
    tokens = md.parse(doc.text)
    # The first heading is the page's title; the template shows it.
    if tokens and tokens[0].type == "heading_open" and tokens[0].tag == "h1":
        doc.title = doc.title or tokens[1].content
        tokens = tokens[3:]
    doc.title = doc.title or Path(doc.path).stem.replace("-", " ").capitalize()
    for i, tok in enumerate(tokens):
        if tok.type == "inline":
            for child in tok.children or []:
                if child.type == "link_open":
                    child.attrSet("href", links.resolve(doc.path, child.attrGet("href") or ""))
                elif child.type == "image":
                    child.attrSet("src", links.resolve(doc.path, child.attrGet("src") or ""))
                elif child.type == "html_inline":
                    child.content = _HTML_URL.sub(lambda m: f'{m[1]}="{links.resolve(doc.path, m[2])}"', child.content)
        elif tok.type == "html_block":
            tok.content = _HTML_URL.sub(lambda m: f'{m[1]}="{links.resolve(doc.path, m[2])}"', tok.content)
        elif tok.type == "heading_open" and tok.tag in ("h2", "h3"):
            doc.toc.append({"level": int(tok.tag[1]), "id": tok.attrGet("id"), "text": _plain(tokens[i + 1])})
    if doc.path.startswith(("website/pages/compare/", "website/pages/how-to/")):
        name_cells(tokens)
    if doc.fold:
        tokens = fold_sections(tokens)
    body = md.renderer.render(tokens, md.options, {})
    # Wide tables scroll inside the page rather than widening it on a phone.
    body = re.sub(r"<table\b", r'<div class="table-wrap">\g<0>', body).replace("</table>", "</table></div>")
    doc.html = body
    doc.search = search_entries(doc, tokens)


def name_cells(tokens) -> None:
    """Gives each cell of a table its column's name, so on a phone a row can be a block that repeats the names
    (site.css, ``.by-name``). The roles keep it a table to a screen reader when the styles stop drawing it as one."""
    roles = {"table": "table", "thead": "rowgroup", "tbody": "rowgroup", "tr": "row", "th": "columnheader"}
    columns, at = [], 0
    for i, tok in enumerate(tokens):
        if tok.nesting != 1:
            continue
        if tok.type == "table_open":
            tok.attrSet("class", "by-name")
            columns = []
        elif tok.type == "tr_open":
            at = 0
        elif tok.type == "th_open":
            columns.append(_plain(tokens[i + 1]))
        elif tok.type == "td_open":
            tok.attrSet("role", "cell" if at else "rowheader")
            if at:
                tok.attrSet("data-label", columns[at])
            at += 1
        if tok.tag in roles:
            tok.attrSet("role", roles[tok.tag])


FOLD_OVER = 700  # characters: a section with more words than this folds


def fold_sections(tokens) -> list:
    """Folds each long section after the page's first: the heading stays in view and opens the rest. A section is a
    heading and what follows it up to the next one, of either level. site.js opens the one a link points into."""
    starts = [i for i, t in enumerate(tokens) if t.type == "heading_open" and t.level == 0 and t.tag in ("h2", "h3")]
    out = tokens[: starts[1]] if len(starts) > 1 else list(tokens)
    for start, end in zip(starts[1:], [*starts[2:], len(tokens)], strict=True):
        heading, rest = tokens[start : start + 3], tokens[start + 3 : end]
        words = sum(len(t.content) for t in rest if t.type in ("inline", "fence"))
        if words <= FOLD_OVER:
            out += [*heading, *rest]
            continue
        # A link inside a summary can't be told apart from the summary by keyboard, so the "#" link goes.
        heading[1].children = heading[1].children[: _anchor_at(heading[1].children)]
        out += [_html('<details class="fold"><summary>'), *heading, _html('</summary><div class="folded">'), *rest]
        out.append(_html("</div></details>"))
    return out


def _anchor_at(children) -> int:
    links = (i for i, c in enumerate(children) if "header-anchor" in (c.attrGet("class") or ""))
    return next(links, len(children))


def _html(content: str) -> Token:
    return Token("html_block", "", 0, content=content + "\n")


def _plain(inline) -> str:
    """An inline token's words, without the "#" link the anchors plugin adds to headings."""
    words, skip = [], False
    for c in inline.children or []:
        if c.type == "link_open" and "header-anchor" in (c.attrGet("class") or ""):
            skip = True
        elif c.type == "link_close" and skip:
            skip = False
        elif not skip and c.type in ("text", "code_inline"):
            words.append(c.content)
        elif not skip and c.type == "softbreak":
            words.append(" ")
    return "".join(words).strip()


def search_entries(doc: Doc, tokens) -> list[dict]:
    """The page cut at its headings: what the search box looks through."""
    entries = [{"t": doc.title, "h": "", "u": doc.url, "x": []}]
    for i, tok in enumerate(tokens):
        if tok.type == "heading_open":
            entries.append({"t": doc.title, "h": _plain(tokens[i + 1]), "u": f"{doc.url}#{tok.attrGet('id')}", "x": []})
        elif tok.type == "inline" and (i == 0 or tokens[i - 1].type != "heading_open"):
            entries[-1]["x"].append(_plain(tok))
    for e in entries:
        e["x"] = re.sub(r"\s+", " ", " ".join(e["x"]))[:3000]
    return [e for e in entries if e["x"] or e["h"]]


# -- Files ----------------------------------------------------------------------------------------------------


def png_size(path: Path) -> tuple[int, int]:
    with path.open("rb") as fh:
        head = fh.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return (0, 0)
    return struct.unpack(">II", head[16:24])


def examples() -> list[dict]:
    """The example exports, from the table in examples/README.md (file and what it is)."""
    rows = re.findall(
        r"^\| \[([^\]]+)\]\(([^)]+)\) \| (.+?) \|$", (ROOT / "examples/README.md").read_text("utf-8"), re.M
    )
    return [
        {
            "file": f,
            "href": f"/examples/{f}",
            "text": text,
            "kind": f.rsplit(".", 1)[-1].upper(),
            "title": example_title(name),
        }
        for name, f, text in rows
        if (ROOT / "examples" / f).is_file()
    ]


# File names are lower case; these words aren't.
_WORDS = {
    "monthly security licensing review": "Monthly Security & Licensing Review",
    "mfa": "MFA",
    "all clients monthly review": "Monthly review for all clients",
    "sharepoint": "SharePoint",
    "what changed all clients": "What changed across all clients",
    "conditional access": "Conditional Access",
    "cyber essentials": "Cyber Essentials",
    "sign in": "sign-in",
    "right sizing": "right-sizing",
}


def example_title(name: str) -> str:
    title = name.rsplit(".", 1)[0].replace("-", " ")
    for word, fixed in _WORDS.items():
        title = re.sub(rf"\b{word}\b", fixed, title)
    return title[0].upper() + title[1:]


def example_questions(found: list[dict]) -> dict[str, list[dict]]:
    """The example exports by who they're for, each with the question it answers."""
    by_file = {e["file"]: e for e in found}
    missing = by_file.keys() - CLIENT_EXAMPLES.keys() - ENGINEER_EXAMPLES.keys()
    if missing:
        sys.exit(f"Give {', '.join(sorted(missing))} a question in CLIENT_EXAMPLES or ENGINEER_EXAMPLES")
    return {
        side: [{**by_file[f], "question": question} for f, question in listed.items() if f in by_file]
        for side, listed in (("client", CLIENT_EXAMPLES), ("engineer", ENGINEER_EXAMPLES))
    }


def start_here(docs: list[Doc]) -> list[dict]:
    """``START`` with only the pages this site has."""
    pages = {d.slug: d for d in docs}
    listed = {d.slug for _, ds in SECTIONS for d in ds}
    steps = []
    for name, text, wanted in START:
        links = []
        for slug, anchor, words in wanted:
            if slug not in listed:
                sys.exit(f"START links to {slug}, which isn't in SECTIONS")
            if slug not in pages:
                continue  # not released yet
            if anchor and anchor not in {h["id"] for h in pages[slug].toc}:
                sys.exit(f"START links to #{anchor} on {pages[slug].path}, which has no such heading")
            links.append({"href": pages[slug].url + (f"#{anchor}" if anchor else ""), "words": words})
        steps.append({"name": name, "text": text, "links": links})
    return steps


def example() -> dict:
    """The finding and figures the front page shows, which v2/scripts/website_example.py writes from the demo's
    data whenever the example reports are made, so the page, the PDFs and the public demo agree."""
    text = (HERE / "example.json").read_text(encoding="utf-8")
    shown = json.loads(text.replace("'", "’").replace("Microsoft 365", "Microsoft\u00a0365"))
    return {
        **shown,
        "date": long_date(shown["date"]),
        # The clients with the most severe findings first, as the page asks who needs attention first
        "clients": sorted(shown["clients"], key=lambda c: c["open"], reverse=True),
    }


def long_date(day: str) -> str:
    """ "2026-12-23" as "23 December 2026"."""
    year, month, date = day.split("-")
    return f"{int(date)} {_MONTHS[int(month) - 1]} {year}"


_MONTHS = "January February March April May June July August September October November December".split()


def whats_new(releases: Releases) -> dict | None:
    """The newest "What's new" list the site shows, with what CHANGELOG.md says of its version, or None."""
    for release in WHATS_NEW:
        if release["version"] not in releases.dates:
            sys.exit(
                f"WHATS_NEW has {release['version']}, which has no '## [{release['version']}] - ...' heading "
                "in CHANGELOG.md"
            )
    for release in WHATS_NEW:
        wanted = release["version"]
        if not release["items"] or not releases.shown(wanted):
            continue
        when = releases.dates[wanted]
        dated = re.fullmatch(r"\d{4}-\d{2}-\d{2}", when)
        return {
            **release,
            "short": wanted.removesuffix(".0"),  # "2.3" reads better than "2.3.0" in a heading
            "released": bool(dated),
            "date": long_date(when) if dated else "",
            # The version's heading on the changelog page, with GitHub's anchor as render() gives it
            "href": f"/docs/changelog/#{github_slug(f'{wanted} - {when}')}",
        }
    return None


# -- Search engines -------------------------------------------------------------------------------------------


def home_data(cfg: dict, released: str) -> dict:
    """Schema.org data for the front page: the site's name, and what Office Sentry is and costs."""
    site = cfg["site_url"]
    app = {
        "@type": "SoftwareApplication",
        "@id": f"{site}/#software",
        "name": "Office Sentry",
        "alternateName": "OfficeSentry",
        "description": "Free Microsoft 365 reporting tool for MSPs: security, licensing, MFA, mailbox and SharePoint "
        "reports for every client, with the history kept. Read-only and self-hosted.",
        "url": f"{site}/",
        "applicationCategory": "BusinessApplication",
        "operatingSystem": "Linux (Docker)",
        "isAccessibleForFree": True,
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "GBP"},
        "license": "https://www.gnu.org/licenses/agpl-3.0.html",
        "image": f"{site}/assets/social-card.png",
        "screenshot": f"{site}/screenshots/tenant-overview.png",
    }
    if released:
        app["softwareVersion"] = released
    if cfg["source_public"]:
        app["sameAs"] = [GITHUB]
    site_info = {
        "@type": "WebSite",
        "@id": f"{site}/#website",
        "name": "Office Sentry",
        "alternateName": "OfficeSentry",
        "url": f"{site}/",
    }
    return {"@context": "https://schema.org", "@graph": [site_info, app]}


def check_titles(docs: list[Doc]) -> None:
    """Stops the build when two pages would look the same in search results."""
    seen: dict[str, str] = {}
    for doc in docs:
        title = doc.search_title or doc.title
        if title in seen:
            sys.exit(f"{doc.path} and {seen[title]} are both called {title!r}: give one a search_title in SECTIONS")
        seen[title] = doc.path


def breadcrumbs(cfg: dict, doc: Doc) -> dict:
    """Schema.org data for a doc page, so search results show "Docs > page" rather than its address."""
    trail = [("Docs", "/docs/"), (doc.title, doc.url)]
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": cfg["site_url"] + url}
            for i, (name, url) in enumerate(trail, 1)
        ],
    }


# -- Build ----------------------------------------------------------------------------------------------------


def all_sections() -> list[tuple[str, list[Doc]]]:
    listed = {d.path for _, docs in SECTIONS for d in docs}
    guides = [
        Doc(f"v2/docs/{p.name}", p.stem)
        for p in sorted((ROOT / "v2/docs").glob("*.md"))
        if f"v2/docs/{p.name}" not in listed
    ]
    return SECTIONS + ([(GUIDES, guides)] if guides else [])


def build() -> Path:
    cfg = settings()
    releases = Releases.parse((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), preview=cfg["preview"])
    sections = shown_sections(all_sections(), releases)
    docs = [d for _, ds in sections for d in ds]
    md, links = markdown(), Links(docs)
    for doc in docs:
        render(md, doc, links)
    check_titles(docs)

    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(HERE / "assets", OUT / "assets")
    shutil.copytree(FONTS, OUT / "assets/fonts")
    for name in ROOT_ASSETS:
        shutil.copy(HERE / "assets" / name, OUT / name)
    for source, published in COPIED.items():
        shutil.copytree(ROOT / source, OUT / published, ignore=shutil.ignore_patterns("*.md"))
    (OUT / "assets/code.css").write_text(code_css(), encoding="utf-8")
    # Pages ask for the styles and script by their contents, so a browser or Cloudflare still holding the
    # last deploy's copy fetches the new one rather than drawing new pages with old styles.
    assets = {
        name: f"/assets/{name}?v={hashlib.sha256((OUT / 'assets' / name).read_bytes()).hexdigest()[:10]}"
        for name in ("site.css", "code.css", "site.js")
    }

    shots = {
        p.stem: {"src": f"/screenshots/{p.name}", "w": png_size(p)[0], "h": png_size(p)[1]}
        for p in sorted((ROOT / "docs/screenshots").glob("*.png"))
    }
    env = Environment(
        loader=FileSystemLoader(HERE / "templates"),
        autoescape=select_autoescape(["html"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.globals.update(
        cfg,
        sections=sections,
        shots=shots,
        assets=assets,
        version=releases.newest(),
        example=example(),
        examples=example_questions(examples()),
    )

    def page(template: str, path: str, **ctx) -> None:
        target = OUT / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            env.get_template(template).render(path="/" + path.removesuffix("index.html"), **ctx), encoding="utf-8"
        )

    page(
        "home.html",
        "index.html",
        whats_new=whats_new(releases),
        structured_data=home_data(cfg, releases.newest()),
    )
    page("docs_index.html", "docs/index.html", title="Documentation", start=start_here(docs))
    section_names = {d.slug: name for name, ds in sections for d in ds}
    for doc in docs:
        page(
            "doc.html",
            f"docs/{doc.slug}/index.html",
            doc=doc,
            section=section_names[doc.slug],
            title=doc.title,
            search_title=doc.search_title,
            edit=f"{GITHUB}/edit/{BRANCH}/{doc.path}",
            structured_data=breadcrumbs(cfg, doc),
        )
    page("404.html", "404.html", title="Page not found")

    (OUT / "assets/search.json").write_text(
        json.dumps([e for d in docs for e in d.search], ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    urls = ["/", "/docs/"] + [d.url for d in docs]
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"  <url><loc>{html.escape(cfg['site_url'] + u)}</loc></url>\n" for u in urls)
        + "</urlset>\n",
        encoding="utf-8",
    )
    (OUT / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {cfg['site_url']}/sitemap.xml\n", encoding="utf-8"
    )
    (OUT / SECURITY_TXT).parent.mkdir(parents=True, exist_ok=True)
    (OUT / SECURITY_TXT).write_text(
        security_txt(cfg["site_url"], (ROOT / "SECURITY.md").read_text(encoding="utf-8"), form=cfg["source_public"]),
        encoding="utf-8",
    )
    return OUT


def code_css() -> str:
    """Code colours for light and dark, from Pygments' own styles."""
    light = HtmlFormatter(style="default").get_style_defs(".prose pre")
    dark = HtmlFormatter(style="github-dark").get_style_defs(".prose pre")
    strip = re.compile(r"^.*\{ (?:background|line-height)[^}]*\}\n?", re.M)  # the page sets those
    return strip.sub("", light) + "\n@media (prefers-color-scheme: dark) {\n" + strip.sub("", dark) + "\n}\n"


if __name__ == "__main__":
    out = build()
    pages = sum(1 for _ in out.rglob("*.html"))
    print(f"Built {pages} pages into {out}")
