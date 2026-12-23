"""The public demo site: anyone can look around, nobody can change anything.

Every visitor without a session is the demo user, and every request that isn't a
GET, HEAD or OPTIONS is refused with a plain message, except choosing how the
portal looks, which only sets this browser's cookie. It takes two switches, so
one wrong setting can't open up a real portal:

* ``OFFICESENTRY_PUBLIC_DEMO=1`` in the environment, and
* the ``public_demo`` setting, which only ``scripts/demo_data.py --public`` writes,
  into a new database of fictional tenants.

The demo user is never an admin: an admin (or a disabled account) called "demo"
signs nobody in. Visitors get no server-side session, so the sessions table
doesn't grow with every visit, and there is nothing to sign out of.

Visitors can also look at the settings pages, on fictional settings. The account
holds none of that itself: ``widened`` adds the capabilities to one request, only
when it reads a page listed in ``SETTINGS_PAGES``. Every other page that runs
Office Sentry (downloads, certificates, links that grant something) stays shut
(``refuse_changes``), so a new one is until it's added here. What those pages say
about the server itself is made up (``health``, ``figures``), never read from it.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from flask import current_app, flash, g, jsonify, redirect, request

from .. import permissions, system_health

MARKER = "public_demo"
USERNAME = "demo"
ROLES = ("analyst", "client")  # never "admin"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
# Light or dark, colour and layout only set this browser's cookie; they don't change the shared demo account.
ALLOWED_POST = frozenset({"auth.choose_appearance"})
# The settings pages a visitor may look at. Each only reads, asks nobody else for anything, and shows no key,
# password or file. Not here on purpose: every download, client consent links and packs, and pages that act.
SETTINGS_PAGES = frozenset(
    {
        "activity.index",
        "admin.connections",
        "admin.edit_user",
        "admin.users",
        "alerts.settings",
        "api_pages.settings",
        "audit_addon.settings",
        "autotask.settings",
        "branding.settings",
        "client_portal.settings",
        "email.settings",
        "groups.edit",
        "groups.index",
        "reports.import_prices",
        "reports.prices",
        "retention.settings",
        "roles.edit",
        "roles.index",
        "sso.settings_page",
        "support.index",
        "system.status",
        "tenant_admin.clients",
        "tenants.new_tenant",
        "updates.index",
        "views.defaults_page",
    }
)
LOG_END = "public_demo_log"  # the setting naming the activity log's last row before visitors came
NOTICE = (
    "This is the demo, so nothing can be changed here. Install Office Sentry to try it on your own clients' tenants."
)
SHUT = "That page isn't part of the demo. Install Office Sentry to see it with your own clients."


def _cfg():
    return current_app.extensions["officesentry.config"]


def active(conn) -> bool:
    """Both switches are on: the environment setting and the demo database's own marker."""
    if not _cfg().public_demo:
        return False
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (MARKER,)).fetchone()
    return bool(row and row[0] == "1")


def visitor(conn):
    """The account every visitor uses, or None if it is missing, disabled or an admin."""
    return conn.execute(
        f"SELECT * FROM users WHERE username = ? AND disabled = 0 AND role IN ({', '.join('?' * len(ROLES))})",
        (USERNAME, *ROLES),
    ).fetchone()


def link() -> str:
    """Where the demo links back to the website: OFFICESENTRY_PUBLIC_DEMO_LINK if it's a web address."""
    value = _cfg().public_demo_link
    return value if urlsplit(value).scheme in ("http", "https") and urlsplit(value).netloc else ""


def sign_in_visitor() -> None:
    """Called by ``access.load_user``: on the demo site, a browser without a session is the demo user."""
    g.public_demo = active(g.db)
    if g.public_demo and g.get("user") is None:
        g.user = visitor(g.db)


def looks_at(endpoint: str | None) -> bool:
    """Whether this is a settings page the demo's visitor may read (never true off the demo)."""
    return bool(g.get("public_demo")) and endpoint in SETTINGS_PAGES


def reading() -> bool:
    """Whether this request only looks at one of ``SETTINGS_PAGES``, as staff. GET only: a view may take a HEAD
    with a form for a submitted one. A form sent to the same address gets nothing extra either."""
    return looks_at(request.endpoint) and request.method == "GET" and g.user["role"] != "client"


def widened(access):
    """The visitor's access for this request: what it is, plus every capability while reading a settings page.
    It stays a staff account's: nothing here makes an Administrator."""
    if not reading():
        return access
    return replace(access, capabilities=frozenset(permissions.KEYS))


def _shut(endpoint: str | None) -> bool:
    """A page that runs Office Sentry and isn't one visitors may look at."""
    view = current_app.view_functions.get(endpoint or "")
    return bool(permissions.RUN_KEYS.intersection(getattr(view, "needs", ()))) and not looks_at(endpoint)


def refuse_changes():
    """``before_request``: on the demo site, anything but reading gets the notice instead, and so does a page
    that runs Office Sentry but isn't there to look at."""
    from .access import safe_next  # access imports this module

    if not g.get("public_demo"):
        return None
    if request.endpoint in ALLOWED_POST or (request.method in SAFE_METHODS and not _shut(request.endpoint)):
        return None
    notice = SHUT if request.method in SAFE_METHODS else NOTICE
    if request.headers.get("X-Requested-With") or request.accept_mimetypes.best == "application/json":
        return jsonify(ok=False, error=notice), 403
    flash(notice, "warning")
    back = urlsplit(request.referrer or "")
    same_site = back.netloc == request.host
    target = back.path + (f"?{back.query}" if back.query else "") if same_site else None
    return redirect(safe_next(target))


def health() -> system_health.Health:
    """The checks on System status, made up: the demo has no worker or backups, and says nothing about the
    server it runs on."""
    now = datetime.now(UTC)
    seen, collected, backup = now - timedelta(seconds=40), now - timedelta(hours=6), now - timedelta(hours=8)
    check, ok = system_health.Check, system_health.OK
    clients = system_health.tenants_due(g.db)
    gb = 1024**3
    return system_health.Health(
        [
            check("database", "Database", ok, "Answering"),
            check("schema", "Database version", ok, "Up to date"),
            check("worker", "Background worker", ok, "Checked in just now", data={"last_seen": _iso(seen)}),
            check(
                "collection",
                "Collection",
                ok,
                "Last data collected 6 hours ago",
                data={"last_success": _iso(collected), "tenants": clients},
            ),
            check(
                "backup",
                "Backups",
                ok,
                "Last backup 8 hours ago",
                data={"jobs": {"local": {"last_success": _iso(backup)}}},
            ),
            check(
                "disk",
                "Disk space",
                ok,
                "31% used, 55 GB free",
                data={"used_percent": 31, "free_bytes": 55 * gb, "total_bytes": 80 * gb},
            ),
            check("certificates", "Certificates", ok, "None expires in the next 60 days"),
            check("erase", "Deleted clients", ok, "Everything deleted has been erased"),
        ],
        now,
    )


def _iso(at: datetime) -> str:
    return at.strftime(system_health.ISO)


def figures() -> dict:
    """The Support page's figures, made up for the same reason."""
    return {
        "errors": {"web": 0, "worker": 2},
        "log_bytes": {"web": 412_000, "worker": 986_000},
        "failed_runs": 5,
        "failed_tasks": 0,
        "tenants": system_health.tenants_due(g.db),
    }


def log_end() -> int:
    """The last row of the activity log a visitor sees: what the demo came with, never what visitors did, so
    nobody can leave words there for the next one. Nothing without the setting."""
    row = g.db.execute("SELECT value FROM settings WHERE key = ?", (LOG_END,)).fetchone()
    return int(row[0]) if row and str(row[0]).isdigit() else 0


def add_headers(resp):
    """Keep the demo's fictional pages out of search engines."""
    if g.get("public_demo"):
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp
