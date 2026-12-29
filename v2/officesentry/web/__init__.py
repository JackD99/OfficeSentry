"""Flask application factory."""

from __future__ import annotations

import gc
import logging
import secrets
import sqlite3
import time
from dataclasses import replace
from datetime import timedelta
from urllib.parse import urlencode

from flask import Flask, g, has_request_context, render_template, request
from flask.sessions import SecureCookieSessionInterface
from flask_wtf.csrf import CSRFError, CSRFProtect
from jinja2 import BaseLoader, TemplateNotFound
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.routing import IntegerConverter

from .. import (
    __version__,
    address_check,
    azure,
    company_words,
    first_reports,
    formatting,
    grades,
    issued,
    logs,
    mailer,
    memory,
    numerals,
    reach,
    system_alerts,
    system_health,
    tenant_keys,
    totp,
    worker,
)
from .. import defender_app as defender
from .. import real_clients as safety_steps
from .. import sso as staff_sign_in
from ..auditlog import addon as addon_switch
from ..config import Config, cant_start, load_config, setup_token
from ..crypto import Vault
from ..db import audit_counted, connect, is_full, is_locked, migrate
from ..reports import evidence_base, export, precomputed
from ..updates import available as release_available
from . import (
    access,
    across,
    activity,
    admin,
    alerts,
    all_reports,
    api,
    api_pages,
    appearance,
    assistant_pages,
    auth,
    azure_client,
    backup_pages,
    bearer,
    board,
    branding,
    change_plan,
    client_access,
    client_overrides,
    client_portal,
    client_tools,
    compare_people,
    data_collection,
    data_retention,
    demo_tours,
    designs,
    device_pages,
    documentation,
    domain_lookups,
    download_limits,
    email,
    evidence,
    expected_changes,
    extra_data,
    favourites,
    filters,
    finding,
    first_rows,
    gate,
    grade,
    group_pages,
    group_settings,
    groups,
    history,
    home,
    jump,
    key_checklist,
    leaving,
    mailboxes,
    mcp,
    microsoft,
    my_work,
    new_server_pages,
    old_findings,
    onboarding,
    one_off,
    own_app,
    own_checks,
    pdf_choices,
    people,
    places,
    projects,
    prospects,
    public_demo,
    reach_pages,
    recent,
    renewals,
    report_menu,
    reporting,
    reports,
    restore_pages,
    saved_views,
    search_page,
    seats,
    settings_now,
    settings_pages,
    setup_guide,
    share,
    site_pages,
    specific,
    standard_answers,
    standards,
    stationery_pages,
    style_files,
    styleguide,
    support,
    switcher,
    system,
    tenant_admin,
    tenants,
    ticketing,
    timeline,
    trouble,
    upcoming,
    updates,
    year_plan,
)
from . import (
    audit_addon as addon_pages,
)
from . import (
    defender_app as defender_pages,
)
from . import (
    real_clients as real_client_pages,
)
from . import (
    roles as role_pages,
)
from . import (
    sso as sso_web,
)

csrf = CSRFProtect()
log = logging.getLogger(__name__)

# How long a page's write waits for the write lock before the portal says it's busy (the 503 below). The
# worker waits its usual 30 seconds; a person at a browser shouldn't, and a lock held longer than this is a
# restore, a backup or an erase's VACUUM, which no wait of a few seconds outlasts.
WEB_BUSY_TIMEOUT_MS = 5_000
PDF_AGAIN = 15  # seconds before the browser asks again for a long PDF that's waiting for others

# The largest integer SQLite stores. Python's are unbounded, and a bigger one stops the query with OverflowError.
SQLITE_MAX_INT = 2**63 - 1

# How long after the portal the worker has to start for the first time before pages say it isn't running.
WORKER_STARTS = 120


class _DesignLoader(BaseLoader):
    """Staff who chose Compact get those templates; everything else stays on the current files."""

    def __init__(self, inner):
        self.inner = inner

    def get_source(self, environment, template):
        if has_request_context() and not template.startswith("compact/") and appearance.compact():
            try:
                return self.inner.get_source(environment, "compact/" + template)
            except TemplateNotFound:
                pass
        return self.inner.get_source(environment, template)

    def list_templates(self):
        return self.inner.list_templates()


class _DesignCache(dict):
    """Keep Modern and Compact compilations apart: both load names such as base.html."""

    def __init__(self, inner):
        super().__init__()
        self._inner = inner if inner is not None else {}

    def _key(self, key):
        design = "compact" if has_request_context() and appearance.compact() else "modern"
        return (design, key)

    def get(self, key, default=None):
        return self._inner.get(self._key(key), default)

    def __getitem__(self, key):
        return self._inner[self._key(key)]

    def __setitem__(self, key, value):
        self._inner[self._key(key)] = value

    def __contains__(self, key):
        return self._key(key) in self._inner


def _all_rows_href() -> str:
    """This page with every row of its long lists, not only the first (first_rows.py)."""
    rest = [(k, v) for k, v in request.args.items(multi=True) if k not in ("rows", "row", "find")]
    return f"{request.path}?{urlencode([*rest, ('rows', 'all')])}"


def _use_compact_templates(app: Flask) -> None:
    """Jinja caches by name, so Compact asks for compact/<name> rather than swapping base.html in place."""
    get_or_select = app.jinja_env.get_or_select_template

    def selected(template_name_or_list, parent=None, globals=None):
        names = [template_name_or_list] if isinstance(template_name_or_list, str) else list(template_name_or_list)
        if has_request_context() and appearance.compact():
            mapped = []
            for name in names:
                if isinstance(name, str) and not name.startswith("compact/"):
                    try:
                        app.jinja_env.get_template("compact/" + name)
                        mapped.append("compact/" + name)
                        continue
                    except TemplateNotFound:
                        pass
                mapped.append(name)
            names = mapped
        return get_or_select(names[0] if len(names) == 1 else names, parent, globals)

    app.jinja_env.get_or_select_template = selected


class _Id(IntegerConverter):
    """Every ``<int:...>`` in a route: a number SQLite can't hold is a 404, like any other unknown id."""

    def __init__(self, map, *args, **kwargs):
        kwargs.setdefault("max", SQLITE_MAX_INT)
        super().__init__(map, *args, **kwargs)


class _Sessions(SecureCookieSessionInterface):
    """API requests and links for auditors must neither consume a browser identity nor refresh its cookie."""

    def open_session(self, app, req):
        if bearer.ignores_session(req.path):
            return self.session_class()
        return super().open_session(app, req)

    def save_session(self, app, session, response):
        if not bearer.ignores_session(request.path):
            super().save_session(app, session, response)


def create_app(cfg: Config | None = None, portal: bool = True) -> Flask:
    """The Flask app. ``portal`` is false in the worker, which only draws emails and reports with it."""
    if cfg is None:  # started by gunicorn
        try:
            cfg = load_config()
        except ValueError as exc:
            cant_start(exc)
    started = time.monotonic()
    logs.setup(cfg.data_dir, "web")
    if portal and not cfg.testing:
        # A page over every client holds hundreds of thousands of small objects until it's sent, and Python's default
        # sweeps through them again and again: fewer sweeps save about a quarter of the time, in the same memory.
        # gunicorn's workers are forked from this process, so they get it too.
        gc.set_threshold(20_000, 20, 10)
    app = Flask(__name__)
    app.session_interface = _Sessions()
    app.url_map.converters["int"] = _Id  # before any route is added
    app.jinja_environment = company_words.Words  # before jinja_env is made
    app.jinja_loader = _DesignLoader(app.jinja_loader)
    app.jinja_env.cache = _DesignCache(app.jinja_env.cache)
    _use_compact_templates(app)
    style_files.install(app)
    app.config.update(
        SECRET_KEY=cfg.secret_key,
        # "__Host-" makes browsers insist on Secure, path=/ and no Domain, so a
        # sibling subdomain can't plant or read the cookie.
        SESSION_COOKIE_NAME="__Host-officesentry" if cfg.secure_cookies else "officesentry",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=cfg.secure_cookies,
        # The server-side session (web/sessions.py) enforces the real limits.
        PERMANENT_SESSION_LIFETIME=timedelta(hours=cfg.session_hours),
        # The cookie is only sent when it changes. Sent with every answer, a slow page would put back the token this
        # browser had before sessions.renew. The session itself ends SESSION_HOURS after sign-in either way.
        SESSION_REFRESH_EACH_REQUEST=False,
        WTF_CSRF_TIME_LIMIT=None,
        TESTING=cfg.testing,
        WTF_CSRF_ENABLED=not cfg.extra.get("disable_csrf", False),
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,
    )
    app.extensions["officesentry.config"] = cfg
    app.extensions["officesentry.vault"] = Vault(cfg.encryption_keys)

    if cfg.trusted_proxies > 0:
        # Behind a reverse proxy: take the client IP, scheme and host from its headers. Not a path prefix: the
        # portal always runs at the root of its address, and proxies pass X-Forwarded-Prefix on from the visitor
        # untouched, which would let a request point every link on its own page somewhere else.
        n = cfg.trusted_proxies
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n, x_port=n)

    conn = connect(cfg.db_path)
    try:
        migrate(conn)
        if portal:
            tenant_keys.note_portal(conn, cfg)
        try:
            if rekeyed := totp.rekey_old_codes(conn, app.extensions["officesentry.vault"]):
                log.info("Recovery codes stored before 2.2.0 now use the recovery code key (%d).", rekeyed)
        except Exception:  # those codes stop working until it succeeds; the portal still starts
            log.exception("Couldn't re-key recovery codes stored before 2.2.0")
        if portal and conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None:
            app.logger.warning(
                "No admin account yet. To create one, open %s/setup?token=%s",
                cfg.base_url,
                setup_token(cfg.data_dir),
                extra={
                    logs.IN_FILE: "No admin account yet. The link to create one is in the portal's own output "
                    "(docker compose logs web), or run: python -m officesentry setup-link"
                },
            )
            if wrong := address_check.problem(cfg):
                app.logger.warning("That link won't open yet. %s", wrong)
    finally:
        conn.close()

    # Before CSRFProtect's own check, so the page refusing a form sent with a stale token has a nonce for its
    # script too.
    @app.before_request
    def _csp_nonce():
        g.csp_nonce = secrets.token_urlsafe(16)

    csrf.init_app(app)
    filters.register(app)

    @app.before_request
    def _open_db():
        g.db = connect(cfg.db_path, busy_timeout_ms=WEB_BUSY_TIMEOUT_MS)
        precomputed.share_facts(request.method == "GET")
        access.load_user()
        # The worker can't report that it has stopped, so the portal watches it (system_alerts.py). The public
        # demo has no worker, and never sends anything.
        if not g.public_demo:
            system_alerts.start_watchdog(app, cfg)
        # Every line logged while handling this request names it (logs.py); the id goes back in the
        # X-Request-ID header and on the error page, so a report can quote it.
        g.request_id = logs.new_request_id()
        user = g.get("user")
        g.log_token = logs.push(
            req=g.request_id,
            user=user["username"] if user else None,
            tenant=(request.view_args or {}).get("tenant_id"),
        )
        # Times on the page, and in the PDFs and emails it makes, in the install's zone and style (formatting.py).
        display = formatting.display_for(g.db, cfg.timezone)
        if g.public_demo:
            display = replace(display, company=False)
        elif bearer.is_link_path(request.path):  # read outside the company, whoever's it is
            display = replace(display, outside=True)
        g.display_token = formatting.set_display(display)

    # Locked down, or closed for a restore: before anything else decides what this request gets.
    app.before_request(gate.check)
    app.after_request(gate.hold_downloads)
    # On the public demo site, nothing but reading (after load_user, which sets g.public_demo).
    api.install(app, csrf)
    csrf.exempt(mcp.bp)  # signed in by token only, as the API is (bearer.py)
    app.register_blueprint(mcp.bp)
    app.register_blueprint(api_pages.bp)
    app.register_blueprint(assistant_pages.bp)
    app.before_request(public_demo.refuse_changes)
    app.before_request(client_portal.preview_gate)
    app.after_request(public_demo.add_headers)
    # How much one person can download in an hour, once everything above has let the request through.
    app.before_request(download_limits.check)
    app.after_request(download_limits.late)
    app.register_blueprint(download_limits.bp)
    recent.install(app)  # notes the report a page showed, for Recently viewed

    @app.teardown_request
    def _close_db(_exc):
        db = g.pop("db", None)
        if db is not None:
            db.close()
        precomputed.share_facts(False)
        logs.pop(g.pop("log_token", None))
        if (token := g.pop("display_token", None)) is not None:
            formatting.reset_display(token)

    @app.after_request
    def _numbers(resp):
        """Figures on the page in the install's number and currency style (numerals.py)."""
        shown = formatting.current()
        file = resp.is_streamed or resp.direct_passthrough
        if resp.mimetype == "text/html" and not file and not numerals.is_standard(shown):
            resp.set_data(numerals.document(resp.get_data(as_text=True), shown))
        return resp

    @app.after_request
    def _security_headers(resp):
        nonce = getattr(g, "csp_nonce", "")
        # A rendered email preview sets its own, stricter policy and may be framed by the portal.
        override = g.get("csp_override")
        own_style = f" 'nonce-{nonce}'" if g.get("own_style") else ""  # a report printed by the browser (printing.py)
        resp.headers["Content-Security-Policy"] = override or (
            f"default-src 'self'; script-src 'self' 'nonce-{nonce}'; style-src 'self'{own_style}; "
            "img-src 'self' data:; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'"
        )
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "SAMEORIGIN" if override else "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        if bearer.is_link_path(request.path):  # its address is a secret: never sent on, never in a search engine
            resp.headers["Referrer-Policy"] = "no-referrer"
            resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        if request_id := g.get("request_id"):
            resp.headers["X-Request-ID"] = request_id
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        # A page the portal opens can't keep a handle on it, and no other site can embed its pages, downloads,
        # brand logo or files (emails carry the logo as image data, not a link).
        resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        resp.headers["X-Permitted-Cross-Domain-Policies"] = "none"
        # Only over HTTPS, as browsers only take it from there: a portal behind a proxy that doesn't say the
        # visitor came over HTTPS (X-Forwarded-Proto) then shows it by the header missing
        # (docs/securing-the-portal.md, "Checking it worked").
        if cfg.secure_cookies and request.is_secure:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        # Static files and the public brand colours and logo may be cached; nothing else is.
        if request.endpoint not in ("static", "branding.brand_css", "branding.logo"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    from .. import cert_lifecycle, clouds
    from ..reports import library, registry, rows, views

    # National clouds (clouds.py): the choices for tenant and app connection forms, and a label for any key;
    # every report under its area, for the Reports tab's picker (_macros.report_picker).
    app.jinja_env.globals.update(
        all_rows_href=_all_rows_href,
        first_rows=first_rows,
        cloud_choices=clouds.CHOICES,
        cloud_label=lambda key: clouds.get(key).label,
        cloud_of=clouds.of,
        report_catalogue=lambda tenant_id=None: library.catalogue(
            reports.hidden_reports(tenant_id) if g.get("db") is not None else frozenset()
        ),
        # One client's report menu: those with nothing to say apart, and which are new or couldn't be read.
        report_menu=report_menu.of,
        # Where a detailed report opens, and the icon of a group of reports.
        specific_href=specific.href,
        section_icon=specific.section_icon,
        specific_beside=specific.beside,
        # A report with those shown on its page, as [(key, name)], for All clients, where each has a page of its own.
        report_family=reports.family,
        main_report=registry.main_of,
        can=access.can,
        # Whether a link opens for the signed-in person: templates draw it only then (access.can_open).
        can_open=access.can_open,
        # The icon for the page a row or a name opens: a person's, a device's, a mailbox's (reports/rows.py).
        page_icon=rows.page_icon,
        # Where Microsoft's admin centres have what a page is about, for staff (_open_in_microsoft.html).
        microsoft_links=microsoft.links,
        # A settings page the demo's visitor may read, for the menu (public_demo.py). False off the demo.
        looks_at=public_demo.looks_at,
        manages_groups=access.manages_groups,
        OLD_ANSWER=evidence_base.OLD,  # said beside a saved answer nobody has checked for over a year
        # The client switcher beside a client's name (_macros.tenant_header): this page for the other clients.
        client_switch=switcher.choices,
        report_areas_open=reports.report_groups,
        report_capability=reports.report_capability,
        entry_capability=report_menu.entry_capability,
        # The MSP's custom reports and the person's saved views, as the report menus list them.
        custom_reports=reports.custom_reports,
        my_views=reports.my_views,
        view_href=saved_views.href,
        view_words=lambda query: views.in_words(views.View.parse(query)),
        filter_words=views.filter_words,
        # The person's favourite reports (favourites.py): first in the report menus, and the star on a report.
        favourite_reports=favourites.entries,
        is_favourite=favourites.is_favourite,
        # The reports the person opened last (recent.py): as they open on this client, and wherever each was opened.
        recent_reports=recent.on_client,
        recently_viewed=recent.everywhere,
        # Whether the audit log is switched on for this install (``auditlog/addon.py``): until it is,
        # nothing about it shows.
        audit_addon_on=lambda: g.get("db") is not None and addon_switch.enabled(g.db),
        # Whether the Defender app (``defender_app.py``) is set up.
        defender_app_on=lambda: g.get("db") is not None and defender.enabled(g.db),
        # Whether Azure is switched on for one client, and how that stands (``azure.py``), for the same place.
        azure_state=lambda tenant_id: azure.state_for(g.db, tenant_id),
        # The same for its record in Hudu or IT Glue: None until one is connected (``web/documentation.py``).
        documentation_state=documentation.client_page,
        # A client's grade as last stored (grades.py), for the badge in the client header: never built there.
        # How a client's data collection stands and when it last finished, for the same header.
        client_data=lambda tenant: tenants.data_state(tenant) if g.get("db") is not None else None,
        # Which of these clients haven't been read lately, for a list of clients (across.behind).
        clients_behind=across.behind,
        period_name=issued.period_label,
        client_grade=lambda tenant_id: grades.stored_letter(g.db, tenant_id) if g.get("db") is not None else None,
        # Which page is this person's home page (Today, To propose or Helpdesk), for the menu's cue.
        home_key=lambda: home.home_key(g.user) if g.get("user") else None,
        home_pages=lambda: home.open_to(g.user) if g.get("user") else [],
        # The menu's places with more than one page, as this person has them (places.py), for the menu and the links
        # between a place's pages.
        work_places=places.mine,
        view_title=places.title_of,
        jobs_handed=my_work.jobs_handed,
        has_work=lambda: my_work.open_to(g.get("user")),
        # What a client's licences leave out of a report (capabilities.gap), for "Needs Intune" tags.
        licence_gap=report_menu.licence_gap,
        # Whether an email's error says it may have arrived all the same (mailer.Unconfirmed).
        not_confirmed=mailer.not_confirmed,
        # Whether it's about a client's first report that isn't ready to go.
        held_back_email=first_reports.held_back,
    )

    @app.context_processor
    def _inject():
        user = g.get("user")
        # Admins are told when the background worker isn't running: without it
        # nothing is collected and no scheduled email goes out.
        admin = bool(user and "db" in g and access.can("settings.manage"))
        worker_down = admin and not g.get("public_demo") and not worker.is_alive(g.db)  # the demo has none
        if worker_down and time.monotonic() - started < WORKER_STARTS and worker.last_seen(g.db) is None:
            worker_down = False  # it starts after the portal, so for the first minutes this says nothing
        # ...and when a certificate Office Sentry signs in with is within 60 days of expiring.
        # Not on the page that already says so in full.
        here = {"admin.connections": "connection", "email.settings": "mail", "sso.settings_page": "sign_in"}.get(
            request.endpoint
        )
        certificates = [e for e in cert_lifecycle.expiring(g.db) if e.kind != here] if admin else []
        a = access.current() if user and "db" in g else None
        sign_in = staff_sign_in.settings(g.db) if g.get("db") is not None else {}
        # A newer release, for the note under the version at the foot of the menu (Settings → Updates).
        newer = release_available(g.db) if a and a.can("system.update") and not g.get("public_demo") else None
        return {
            "current_user": user,
            "current_role": a.role if a else None,
            "locked_down": bool(g.get("closed")),
            "after_restore": bool(a and a.is_staff and gate.paused()),
            # Light or dark and the colour theme this person chose (Account, Appearance): base.html's <html>.
            "look": appearance.look(user),
            "look_words": appearance.described(user) if user else "",
            "open_client": g.get("open_client"),
            # Whether a client who approves can't come back to the thank-you page (the messages and packs say so).
            "no_way_back": reach.no_way_back(cfg),
            "settings_areas": settings_pages.areas() if a else [],
            "setting_here": settings_pages.here() if a else None,
            "setting_now": lambda: settings_now.of(request.endpoint),
            "settings_subject": settings_pages.subject_here() if a else None,
            "csp_nonce": g.get("csp_nonce", ""),
            "worker_down": worker_down,
            "expiring_certificates": certificates,
            "app_version": __version__,
            "update_available": newer,
            "group_scope": g.get("group_scope"),
            "public_demo": bool(g.get("public_demo")),
            "layouts": appearance.DESIGNS,
            "demo_tour": demo_tours.place(),
            "demo_tours": demo_tours.offered(),
            "public_demo_link": public_demo.link() if g.get("public_demo") else "",
            # Sign in with Microsoft (sso.py): the sign-in page's button, who it's for and whether staff may
            # still use passwords.
            "microsoft_sign_in": staff_sign_in.shown(sign_in),
            "microsoft_staff": staff_sign_in.enabled(sign_in),
            "microsoft_clients": staff_sign_in.clients_enabled(sign_in),
            "staff_passwords_off": staff_sign_in.enabled(sign_in) and sign_in.get("sso_passwords") == "off",
        }

    def _error(code: int, message: str, detail: str = ""):
        if bearer.is_token_path(request.path):
            return api.error_for(code)
        if bearer.is_link_path(request.path):
            return share.closed(code)
        return render_template("error.html", code=code, message=message, detail=detail), code

    @app.errorhandler(sqlite3.OperationalError)
    def _busy(exc):
        # A write that waited WEB_BUSY_TIMEOUT_MS for the lock and still found it held (a restore, a backup,
        # an erase's VACUUM): a page that says so and asks for another go, not a 500. Other errors stay errors.
        if is_full(exc):
            log.error("The disk is full, so %s %s wasn't answered", request.method, request.path)
            if bearer.is_token_path(request.path):
                return api.error_for(503)
            if bearer.is_link_path(request.path):
                return share.closed(503)
            return _error(
                503,
                "The server's disk is full.",
                "Nothing can be saved until somebody frees some space on the server. "
                "What was collected before is safe.",
            )
        if not is_locked(exc):
            raise exc
        log.warning("The database was locked for %s %s; asked the person to try again", request.method, request.path)
        if bearer.is_token_path(request.path):
            return api.error_for(503, {"Retry-After": "10"})
        if bearer.is_link_path(request.path):
            return share.closed(503, {"Retry-After": "10"})
        page = render_template(
            "error.html",
            code=503,
            message="Office Sentry is busy right now.",
            detail="Something else is writing to its database, such as a restore, a backup or a large delete. "
            "Wait a moment, then try again.",
        )
        return page, 503, {"Retry-After": "10"}

    @app.errorhandler(export.Busy)
    def _pdf_waiting(_exc):
        # app.js, on this page or on the one with the link, sees X-PDF-Waiting and asks again by itself.
        page = render_template("pdf_waiting.html", again=PDF_AGAIN)
        return page, 503, {"Retry-After": str(PDF_AGAIN), "X-PDF-Waiting": "1"}

    @app.errorhandler(OverflowError)
    def _too_big(exc):
        # A number in the address or a form (?page=, a client or role picked) past what SQLite stores: the
        # request is wrong, not the portal. Any other overflow stays a 500.
        if "SQLite INTEGER" not in str(exc):
            raise exc
        return _error(400, "A number in that request is too big.", "Go back and try again.")

    @app.errorhandler(403)
    def _forbidden(_e):
        # Refusals raised with abort(403) outside needs() (a client on a staff page) are counted too.
        access.refused()
        return _error(403, "You don't have access to this page.", "Ask an admin if you need it.")

    @app.errorhandler(404)
    def _not_found(_e):
        # Tenants someone hasn't been granted are 404s too, so say both without confirming either.
        return _error(
            404,
            "Page not found.",
            "The link may be out of date, or the page belongs to a client you haven't been given access to.",
        )

    @app.errorhandler(CSRFError)
    def _csrf_failed(_e):
        # The form's token didn't match the session: usually a page left open past sign-out or the idle limit,
        # sometimes a request another site tried to make. Counted per address and hour, with the person's name
        # when a session is still there (the check runs before the request's user is loaded).
        if "db" not in g:
            g.db = connect(cfg.db_path)
        if "user" not in g:
            access.load_user()
        user = g.get("user")
        audit_counted(
            g.db, "csrf_failed", (request.remote_addr or "")[:64], user["username"] if user else None, request.path
        )
        return _error(
            400,
            "That form couldn't be sent.",
            "Your session ended, or the page was open too long. Go back, reload the page and try again.",
        )

    @app.errorhandler(400)
    def _bad_request(_e):
        return _error(400, "That request couldn't be understood.", "Go back and try again.")

    @app.errorhandler(405)
    def _method_not_allowed(_e):
        return _error(405, "That page can't be opened this way.", "Use the portal's own links and buttons.")

    @app.errorhandler(413)
    def _too_large(_e):
        limit = (request.max_content_length or app.config["MAX_CONTENT_LENGTH"]) // (1024 * 1024)
        return _error(413, "That file is too large.", f"Uploads are limited to {limit} MB.")

    @app.errorhandler(500)
    def _failed(_e):
        if bearer.is_token_path(request.path):
            return api.error_for(500)
        if bearer.is_link_path(request.path):
            return share.closed(500)
        # Flask has already logged the traceback with this request's id in its context.
        return render_template(
            "error.html",
            code=500,
            message="Something went wrong on our side.",
            detail="It has been logged. Try again; if it keeps happening, quote the reference below when you ask "
            "for help.",
            reference=g.get("request_id"),
        ), 500

    @app.get("/health")
    def health():
        # The version lets an uptime monitor (or a person after an update) confirm what is running.
        return {"ok": True, "version": __version__}

    @app.get("/health/ready")
    def health_ready():
        # For uptime monitors: 503 when the portal can't do its job (database, its version, the worker, a full
        # disk). Anyone sees only {"ok": ...}; the checks need the monitoring token from System status (as
        # "Authorization: Bearer <token>", never in the address, which proxies log) or an admin's session.
        # No tenant data either way.
        health = system_health.assess(g.db, cfg)
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        user = g.get("user")
        known = system_health.token_matches(g.db, token)
        if known and not g.public_demo:
            safety_steps.note_asked(g.db)
        detailed = (user is not None and access.can("system.manage")) or known
        return (health.as_json() if detailed else {"ok": health.ok}), (200 if health.ok else 503)

    app.register_blueprint(auth.bp)
    app.register_blueprint(settings_pages.bp)
    app.register_blueprint(trouble.bp)
    app.register_blueprint(own_app.bp)
    app.register_blueprint(key_checklist.bp)
    app.register_blueprint(real_client_pages.bp)
    app.register_blueprint(tenants.bp)
    app.register_blueprint(home.bp)
    app.register_blueprint(demo_tours.bp)
    app.register_blueprint(my_work.bp)
    app.register_blueprint(change_plan.bp)
    app.register_blueprint(leaving.bp)
    app.register_blueprint(board.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(role_pages.bp)
    app.register_blueprint(all_reports.bp)  # reports.bp, with the Reports page on it
    app.register_blueprint(expected_changes.bp)
    app.register_blueprint(finding.bp)
    app.register_blueprint(old_findings.bp)
    app.register_blueprint(projects.bp)
    app.register_blueprint(prospects.bp)
    app.register_blueprint(seats.bp)
    app.register_blueprint(stationery_pages.bp)
    app.register_blueprint(pdf_choices.bp)
    app.register_blueprint(renewals.bp)
    app.register_blueprint(year_plan.bp)
    app.register_blueprint(grade.bp)
    app.register_blueprint(email.bp)
    app.register_blueprint(one_off.bp)
    app.register_blueprint(alerts.bp)
    for blueprint in ticketing.BLUEPRINTS:
        app.register_blueprint(blueprint)
    app.register_blueprint(documentation.bp)
    app.register_blueprint(branding.bp)
    app.register_blueprint(data_collection.bp)
    app.register_blueprint(data_retention.bp)
    app.register_blueprint(across.bp)
    app.register_blueprint(people.bp)
    app.register_blueprint(compare_people.bp)
    app.register_blueprint(mailboxes.bp)
    app.register_blueprint(group_pages.bp)
    app.register_blueprint(site_pages.bp)
    app.register_blueprint(device_pages.bp)
    app.register_blueprint(history.bp)
    app.register_blueprint(timeline.bp)
    app.register_blueprint(saved_views.bp)
    app.register_blueprint(favourites.bp)
    app.register_blueprint(specific.bp)
    app.register_blueprint(tenant_admin.bp)
    app.register_blueprint(onboarding.bp)
    app.register_blueprint(onboarding.approval_bp)
    app.register_blueprint(addon_pages.bp)
    app.register_blueprint(defender_pages.bp)
    app.register_blueprint(azure_client.bp)
    app.register_blueprint(extra_data.bp)
    app.register_blueprint(activity.bp)
    app.register_blueprint(search_page.bp)
    app.register_blueprint(jump.bp)
    app.register_blueprint(reporting.bp)
    app.register_blueprint(groups.bp)
    app.register_blueprint(standards.bp)
    app.register_blueprint(own_checks.bp)
    app.register_blueprint(upcoming.bp)
    app.register_blueprint(system.bp)
    app.register_blueprint(reach_pages.bp)
    app.register_blueprint(backup_pages.bp)
    app.register_blueprint(restore_pages.bp)
    app.register_blueprint(new_server_pages.bp)
    app.register_blueprint(support.bp)
    app.register_blueprint(updates.bp)
    app.register_blueprint(styleguide.bp)
    app.register_blueprint(designs.bp)
    app.register_blueprint(evidence.bp)
    app.register_blueprint(standard_answers.bp)
    app.register_blueprint(share.bp)
    app.register_blueprint(sso_web.bp)
    app.register_blueprint(client_access.bp)
    app.register_blueprint(client_portal.bp)
    app.register_blueprint(client_overrides.bp)
    app.register_blueprint(group_settings.bp)
    app.register_blueprint(domain_lookups.bp)
    app.register_blueprint(client_tools.bp)
    app.register_blueprint(setup_guide.bp)
    if portal and not cfg.testing:
        app.wsgi_app = memory.GivesBack(app.wsgi_app)
    return app
