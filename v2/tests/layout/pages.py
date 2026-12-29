"""Every page the layout checks open, worked out from the portal's routes so a new page is checked without
anyone adding it here.

Each GET route is a page unless it's a download (``.pdf``, ``.xlsx``, ...) or listed in ``NOT_PAGES`` with
the reason. A route's URL arguments are filled in when the test runs (``conftest.Site.url``): the tenant is
the stress client (stress.py), ``<key>`` is every detail report and ``<scheme>`` every evidence scheme, and
anything else comes from ``RESOLVERS`` in conftest.py, so a route with a new kind of argument fails until it
gets one. Pages are opened as:

* ``stress``: an admin, on the demo site with the stress client added (every page);
* ``empty``: an admin, on the client still being onboarded, which has no data (every client page once);
* ``client``: the stress client's own user (the pages a client sees);
* ``new``: an admin of a new install with nothing in it (every page without arguments);
* ``signed-out``: nobody signed in.
"""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from functools import cache
from pathlib import Path

# Routes that aren't pages to look at, and why.
NOT_PAGES = {
    "static": "files",
    "health": "JSON for monitors",
    "health_ready": "JSON for monitors",
    "documentation.progress": "JSON polled by the Hudu and IT Glue page",
    "branding.brand_css": "a stylesheet",
    "branding.logo": "an image",
    "reporting.progress": "JSON polled by the queue page",
    "tenants.signin_progress": "JSON polled by the Manage page",
    "admin.signin_progress": "JSON polled by the App connection page",
    "updates.progress": "JSON polled by the Updates page",
    "backups.progress": "JSON polled by the Backups page",
    "restore.progress": "JSON polled by the page to restore a copy from",
    "restore.restored_progress": "JSON polled by the page after a restore",
    "restore.restoring_now": "only while a backup is being restored",
    "assistant_pages.status": "JSON polled by a connection's page",
    "connectwise.progress": "JSON polled by the ConnectWise PSA page",
    "halopsa.progress": "JSON polled by the HaloPSA page",
    "jump.index": "JSON for the jump box's typeahead",
    "designs.figures": "JSON for the report editor, which asks for one report's figures",
    "finding.sheet": "the finding sheet alone, fetched into the Findings tab (reports.finding is its page)",
    "finding.together": "a group's sheet alone, fetched into the Findings tab (reports.findings_together is its page)",
    "email.issued_report": "a file download",
    "email.preview_file": "one of an email's files",
    "one_off.file": "one of an email's files",
    "downloads.ready": "starts a file and moves on at once",
    "demo_tours.go": "only on the public demo, where it goes to the stop's own page",
    "demo_tours.leave": "only on the public demo, where it goes to the Clients page",
    "auth.setup": "only before the first admin exists",
    "new_server.storage": "only before the first admin exists",
    "new_server.copies": "only before the first admin exists",
    "new_server.progress": "JSON polled by the page to restore a copy onto a new server from",
    "new_server.now": "once, for the browser that restored a copy onto a new server",
    "auth.login_code": "only part-way through signing in",
    "auth.new_password": "only part-way through signing in",
    "sso.start": "goes to Microsoft",
    "sso.callback": "Microsoft comes back here",
    "sso.confirmed_page": "only for somebody who has no password, in the tab they confirmed in",
    "tenants.consent_callback": "Microsoft comes back here",
    "home.index": "redirects to the person's home page",
    "across.index": "redirects to the Clients page, or the report its key names",
    "reporting.index": "redirects to this month's queue",
    "trouble.client": "redirects to the settings of the client picked",
    "client_overrides.pick": "redirects to the setting of the client picked",
    "reports.add_column": "opened from a table's Columns menu, by the name of a table the client's report has",
    "across.rows": "opened through across.rows_index, which shows a report's first table",
}
DOWNLOAD = re.compile(r"\.(pdf|xlsx|csv|cer|txt|docx|zip|json|svg|ico|<ext>)$|<ext>")
# Pages without arguments that a new install doesn't have, and when it does.
NOT_WHEN_NEW = {
    "backups.recovery_key": "once cloud storage is connected",
    "restore.restored": "once a backup has been restored",
    "bills.elsewhere": "once there's a client",
}
# Pages about what the address asks for after "?": the first account of Office Sentry's own, or of a client's.
QUERIES = {"trouble.account": "?user=1", "seats.item": "?line=people&key=d000", "bills.elsewhere": "?client=1"}
ARG = re.compile(r"<(?:\w+:)?(\w+)>")

# What a client sees: their home page and their own client's pages.
CLIENT_PAGES = [
    "/",
    "/tenants/<int:tenant_id>",
    "/tenants/<int:tenant_id>/findings",
    "/tenants/<int:tenant_id>/report",
    "/tenants/<int:tenant_id>/data",
    "/tenants/<int:tenant_id>/data/<key>",  # Conditional Access: the long lists of roles
    "/tenants/<int:tenant_id>/evidence",
    "/tenants/<int:tenant_id>/report-history",
    "/account",
]
SIGNED_OUT_PAGES = ["/login", "/shared/<secret>/", "/approval/<signed>"]
# Someone signed in is sent on from the first; the second is the same page for everyone.
SIGNED_OUT_ONLY = {"auth.login", "share.pack"}
# On the client with no data, a detail report and an evidence scheme stand for all of them.
EMPTY_KEY, EMPTY_SCHEME = "mfa", "cyber-essentials"
EMPTY_KEYS = {"specific.report": "mfa-none"}  # a route whose <key> isn't a detail report's


@dataclass(frozen=True)
class Page:
    name: str  # the test id
    rule: str  # the route, with <arguments>
    endpoint: str
    variant: str  # stress, empty, client, new or signed-out
    values: tuple[tuple[str, str], ...] = ()  # arguments fixed when collected (key, scheme)

    @property
    def area(self) -> str:
        """The first part of the path, for grouping the report."""
        return self.rule.split("/")[1] or "home"


@cache
def _routes() -> tuple[list, dict[str, list[str]], list[str]]:
    """(GET rules, the keys a route's <key> takes by endpoint, evidence scheme keys), from a throwaway
    portal."""
    import logging

    from officesentry import change_plan, deadlines
    from officesentry.config import load_config
    from officesentry.reports import data_reports, registry, rollups, schemes, specific
    from officesentry.web import create_app

    logging.getLogger("officesentry").setLevel(logging.ERROR)  # "No admin account yet"
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(load_config(data_dir=Path(tmp) / "data", secure_cookies=False, require_mfa="off"))
        rules = sorted((r for r in app.url_map.iter_rules() if "GET" in r.methods), key=lambda r: r.rule)
    # The Clients page (the monthly review for every client) is "/"; the other summary and every detail report
    # have a page of their own.
    keys = {"across.rollup": [k for k, _ in rollups.available() if k != "review"]}
    keys["change_plan.change"] = [change_plan.slug(d.ref) for d in (*deadlines.DEADLINES, *change_plan.NOTICES)]
    keys["one_off.compose"] = ["mfa"]  # the same form for every report, but for the name on it
    # The report library has far too many to open each: one made from each detail report stands for its columns, and
    # across every client one from each category.
    keys["specific.category_page"] = [c.key for c in specific.CATEGORIES]
    keys["specific.job_page"] = [j.key for j in specific.JOBS]
    entries = list(specific.ENTRIES.values())
    keys["specific.report"] = sorted({e.report: e.key for e in reversed(entries)}.values())
    keys["specific.everywhere"] = sorted({e.category.key: e.key for e in reversed(entries) if e.across}.values())
    # One shown on another report's page is looked at there, which is where its address leads.
    reports = sorted(k for k in data_reports.REPORTS if registry.main_of(k) == k)
    return rules, keys | {"": reports}, sorted(schemes.SCHEMES)


def is_page(rule) -> bool:
    return not rule.endpoint.startswith("api.") and rule.endpoint not in NOT_PAGES and not DOWNLOAD.search(rule.rule)


def every_page() -> list[Page]:
    rules, reports, schemes = _routes()
    out: list[Page] = []

    def add(variant: str, rule, values: dict | None = None):
        values = values or {}
        suffix = "".join(f"[{v}]" for v in values.values())
        out.append(Page(f"{variant}/{rule.endpoint}{suffix}", rule.rule, rule.endpoint, variant, tuple(values.items())))

    for rule in rules:
        if not is_page(rule) or rule.endpoint in SIGNED_OUT_ONLY:
            continue
        args = set(rule.arguments)
        choices = [{}]
        if "key" in args:
            choices = [{"key": k} for k in reports.get(rule.endpoint, reports[""])]
        elif rule.endpoint == "share.manage":  # one page for every scheme, but for the name on it
            choices = [{"scheme": EMPTY_SCHEME}]
        elif "scheme" in args:
            choices = [{"scheme": s} for s in schemes]
        for values in choices:
            add("stress", rule, values)
        if "tenant_id" in args and args <= {"tenant_id", "key", "scheme"}:
            add(
                "empty",
                rule,
                {"key": EMPTY_KEYS.get(rule.endpoint, EMPTY_KEY)}
                if "key" in args
                else {"scheme": EMPTY_SCHEME}
                if "scheme" in args
                else {},
            )
        if not args and rule.endpoint not in NOT_WHEN_NEW:
            add("new", rule)
    by_rule = {r.rule: r for r in rules}
    for path in CLIENT_PAGES:
        add("client", by_rule[path], {"key": "conditional-access"} if "<key>" in path else {})
    for path in SIGNED_OUT_PAGES:
        add("signed-out", by_rule[path])
    return out


def path_for(page: Page, values: dict) -> str:
    """The page's URL path with ``values`` for its arguments (they must all be there)."""
    known = {**values, **dict(page.values)}
    return ARG.sub(lambda m: str(known[m.group(1)]), page.rule) + QUERIES.get(page.endpoint, "")
