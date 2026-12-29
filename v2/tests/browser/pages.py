"""The pages the browser tests capture: the ones people use most, plus the style guide.

``{t}`` is the showcase tenant (Fabrikam Dental Group in scripts/demo_data.py), ``{o}`` the one being
onboarded and ``{f}`` the showcase tenant's finding the sheet opens on (``screenshots.Server.finding_id``).
Each page is captured at a laptop and a phone width, in light and dark: four baselines.
A page added here needs ``pytest tests/browser --ui --update -k <name>`` once (README.md).
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field

# The demo's Finance site: its page key is the site ID the demo gives it (tests/sharepoint_data._site).
FINANCE_SITE = f"11111111-1111-1111-1111-{zlib.crc32(b'https://fabrikam.sharepoint.com/sites/finance'):012d}"


@dataclass(frozen=True)
class Page:
    name: str
    path: str
    user: str = "demo"  # screenshots.ADMIN; "client" is the client user; "" is signed out
    mask: tuple[str, ...] = field(default=())  # selectors painted over: things that differ between runs
    full: bool = False  # capture the whole page, not just its top (test_pages.MAX_HEIGHT)


PAGES = [
    Page("login", "/login", user=""),
    Page("dashboard", "/"),
    Page("today", "/today"),
    Page("clients", "/clients"),
    Page("tenant-overview", "/tenants/{t}"),
    Page("tenant-grade", "/tenants/{t}/grade", full=True),
    Page("findings", "/tenants/{t}/findings"),
    Page("finding-sheet", "/tenants/{t}/findings/{f}"),
    Page("tenant-changes", "/tenants/{t}/changes"),
    Page("tenant-timeline", "/tenants/{t}/timeline"),
    Page("reports-tab", "/tenants/{t}/data"),
    Page("sharepoint-storage", "/tenants/{t}/data/sharepoint-storage"),
    Page("mfa", "/tenants/{t}/data/mfa"),
    Page("mailboxes", "/tenants/{t}/data/mailboxes"),
    Page("licence-rightsizing", "/tenants/{t}/data/licence-rightsizing"),
    Page("people", "/tenants/{t}/users"),
    Page("person", "/tenants/{t}/users/u1"),
    Page("mailboxes-list", "/tenants/{t}/mailboxes"),
    Page("mailbox", "/tenants/{t}/mailboxes/x-acc"),
    Page("groups-list", "/tenants/{t}/groups"),
    Page("group", "/tenants/{t}/groups/g1"),
    Page("sites-list", "/tenants/{t}/sites"),
    Page("site", "/tenants/{t}/sites/" + FINANCE_SITE),
    Page("monthly-review", "/tenants/{t}/report"),
    Page("evidence", "/tenants/{t}/evidence"),
    Page("cyber-essentials", "/tenants/{t}/evidence/cyber-essentials"),
    Page("tenant-projects", "/tenants/{t}/projects"),
    Page("emailed-reports", "/tenants/{t}/schedules"),
    Page("schedule-form", "/tenants/{t}/schedules/new"),
    Page("manage-tenant", "/tenants/{t}/manage"),
    Page("onboarding", "/tenants/{o}"),
    Page("reports-library", "/reports"),
    Page("all-tenants", "/across/mfa"),
    Page("checks", "/across/checks"),
    Page("checks-matrix", "/across/checks?view=squares"),
    Page("what-changed", "/changes"),
    Page("projects", "/projects"),
    Page("coming-up", "/upcoming"),
    Page("month-end", "/reporting"),
    Page("search", "/search?q=adele"),
    Page("client-tenants", "/admin/tenants"),
    Page("onboarding-tracker", "/admin/onboarding"),
    Page("users", "/admin/users"),
    Page("roles", "/admin/roles"),
    Page("role-edit", "/admin/roles/4"),  # First line, the fourth built-in role
    Page("branding", "/admin/branding"),
    Page("system-status", "/admin/status"),
    Page("client-home", "/", user="client"),
    Page("styleguide", "/styleguide", full=True),  # every component, so all of it
    Page("styleguide-report", "/styleguide/report", full=True),
]
