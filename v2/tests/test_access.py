import re
from html import unescape

import pytest

from officesentry import permissions, report_access, roles, store
from officesentry.collectors import REGISTRY
from officesentry.config import setup_token
from tests.conftest import PASSWORD, login, make_user
from tests.test_state_history import _collect

# The brand colours and logo are public on purpose: the sign-in page shows them (see web/branding.py).
PUBLIC = {
    "static",
    "health",
    "health_ready",
    "auth.login",
    "auth.setup",
    "new_server.storage",  # before any account exists: only the browser with the setup code (tests/test_new_server.py)
    "new_server.look",
    "new_server.copies",
    "new_server.progress",
    "new_server.start",
    "new_server.now",
    "branding.brand_css",
    "branding.logo",
    "share.pack",  # links for auditors: a secret in the address, or 404 (tests/test_share_links.py)
    "share.download",
    "approval.page",  # what a client reads before approving: a signed address, or 404 (tests/test_client_page.py)
    # The button in the alert about cloud backups: a code in the address, or 404 (tests/test_cloud_backup_pages.py)
    "backups.stop_from_alert",
    "restore.restoring_now",  # where the browser that asked for a restore waits (tests/test_restore_pages.py)
    "sso.start",  # 404 until Microsoft sign-in is set up (tests/test_staff_sign_in.py)
    "sso.callback",
}


def test_every_page_requires_login(app, client, db, two_tenants):
    make_user(db, "admin")
    for rule in app.url_map.iter_rules():
        if rule.endpoint in PUBLIC:
            continue
        url = re.sub(r"<(?:int:)?\w+>", "1", rule.rule)
        method = "GET" if "GET" in rule.methods else "POST"
        resp = client.open(url, method=method)
        if rule.endpoint.startswith(("api.", "mcp.")):
            # Disabled APIs are hidden. Once enabled, unauthenticated calls get JSON, never a login form.
            from officesentry.api import tokens

            assert resp.status_code == 404 and resp.is_json
            tokens.switch(db, True, "admin")
            tokens.switch_assistants(db, True, "admin")
            denied = client.open(url, method=method)
            tokens.switch(db, False, "admin")
            assert denied.status_code == 401 and denied.is_json
            continue
        assert resp.status_code == 302 and "/login" in resp.headers["Location"], (rule.endpoint, resp.status_code)


def test_setup_creates_first_admin_once(client, db, cfg):
    assert client.get("/login").headers["Location"].endswith("/setup")
    client.get(f"/setup?token={setup_token(cfg.data_dir)}")
    resp = client.post("/setup", data={"username": "owner", "password": PASSWORD, "confirm": PASSWORD})
    assert resp.status_code == 302
    owner = db.execute("SELECT role, password_hash FROM users").fetchone()
    assert owner["role"] == "admin"
    assert owner["password_hash"].startswith("scrypt:")  # tests' make_user takes a cheap shortcut; the portal doesn't
    client.post("/setup", data={"username": "intruder", "password": PASSWORD, "confirm": PASSWORD})
    assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


def test_client_sees_only_granted_tenant(client, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    page = client.get("/").get_data(as_text=True)
    assert "Alpha Ltd" in page and "Bravo Inc" not in page
    assert "We haven't read your Microsoft 365 yet" in unescape(page)  # the report home, not the dashboard
    own = client.get(f"/tenants/{alpha}")
    assert own.status_code == 200 and "We haven't read your Microsoft 365 yet" in unescape(own.text)
    assert "Bravo Inc" not in own.text and "Collect now" not in own.text
    assert client.get(f"/tenants/{bravo}").status_code == 404
    run_id = store.enqueue_run(db, alpha, "users")
    assert client.get(f"/runs/{run_id}").status_code == 403


def test_run_of_other_tenant_is_hidden(client, db, two_tenants):
    alpha, bravo = two_tenants
    run_id = store.enqueue_run(db, bravo, "users")
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    login(client, "analyst")
    assert client.get(f"/runs/{run_id}").status_code == 404
    assert client.post(f"/tenants/{bravo}/collect").status_code == 404


def _rows_shown(client, db, tenant_id, collector, kind) -> bool:
    run = _collect(db, tenant_id, {kind: [("1", {"who": "ann@x.com"})]}, collector, 1)
    page = client.get(f"/runs/{run}?kind={kind}")
    assert page.status_code == 200
    return "ann@x.com" in page.get_data(as_text=True)


def test_stored_rows_need_the_same_access_as_their_reports(app, db, two_tenants):
    alpha, _ = two_tenants
    held = {"reports.email", "collect"}
    role = roles.get(db, roles.create(db, "test", "Email", "", permissions.STAFF, permissions.GRANTED, held))
    uid = make_user(db, "email", role=role.column, tenants=[alpha])
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (role.id, uid))
    make_user(db, "admin")
    some, everything = app.test_client(), app.test_client()
    login(some, "email")
    login(everything, "admin")
    for collector, kind in (("mailboxes", "mailbox"), ("quarantine", "message")):
        assert _rows_shown(some, db, alpha, collector, kind)
    for collector in ("shared_files", "users", "devices", "security_alerts", "phone_numbers", "own_app"):
        assert not _rows_shown(some, db, alpha, collector, "thing"), collector
        assert _rows_shown(everything, db, alpha, collector, "thing"), collector
    for kind in report_access.ONLY_IN_REPORTS:  # nobody, whatever they hold
        assert not _rows_shown(everything, db, alpha, "shared_files", kind), kind


def test_every_collector_says_what_its_rows_need():
    for key in REGISTRY:
        needs = report_access.collector_capabilities(key)
        assert needs and set(needs) <= set(permissions.KEYS), key


def test_user_without_grants_sees_nothing(client, db, two_tenants):
    make_user(db, "newbie", role="analyst")
    login(client, "newbie")
    page = client.get("/").get_data(as_text=True)
    assert "Alpha Ltd" not in page and "Bravo Inc" not in page


def test_analyst_with_all_tenants(client, db, two_tenants):
    make_user(db, "lead", role="analyst", all_tenants=True)
    login(client, "lead")
    page = client.get("/").get_data(as_text=True)
    assert "Alpha Ltd" in page and "Bravo Inc" in page


def test_client_cannot_trigger_collection(client, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    assert client.post(f"/tenants/{alpha}/collect").status_code == 403


@pytest.mark.parametrize("role", ["analyst", "client"])
@pytest.mark.parametrize(
    "url", ["/admin/users", "/admin/connections", "/tenants/new", "/admin/connections/1/certificate.cer"]
)
def test_admin_pages_forbidden_to_others(client, db, connection_id, role, url):
    make_user(db, "someone", role=role, all_tenants=True)
    login(client, "someone")
    assert client.get(url).status_code == 403


def test_private_key_is_never_served(client, db, connection_id):
    make_user(db, "admin")
    login(client, "admin")
    resp = client.get(f"/admin/connections/{connection_id}/certificate.cer")
    assert resp.status_code == 200
    assert b"PRIVATE KEY" not in resp.data
    row = store.get_connection(db, connection_id)
    assert "PRIVATE KEY" not in row["key_enc"]


@pytest.mark.parametrize("target", ["//evil.example/x", "https://evil.example", "/\\evil.example"])
def test_login_does_not_open_redirect(client, db, target):
    make_user(db, "admin")
    resp = client.post("/login?next=" + target, data={"username": "admin", "password": PASSWORD})
    assert resp.headers["Location"] == "/"


def test_a_form_posted_after_the_session_ended_comes_back_to_its_page(client, db):
    """The form's address only answers POST, so coming back to it after signing in was a 405. The page the
    form was on is where to come back to, when the browser says which (and it's this site); else home."""
    make_user(db, "admin")
    resp = client.post("/account/two-step/turn-off", headers={"Referer": "http://localhost/account?tab=security"})
    assert resp.status_code == 302 and resp.headers["Location"] == "/login?next=/account?tab%3Dsecurity"
    assert client.post("/account/two-step/turn-off").headers["Location"] == "/login"
    assert (
        client.post("/account/two-step/turn-off", headers={"Referer": "https://evil.example/account"}).headers[
            "Location"
        ]
        == "/login"
    )
    resp = client.post("/login?next=/account", data={"username": "admin", "password": PASSWORD})
    assert resp.headers["Location"] == "/account" and client.get("/account").status_code == 200


def test_lockout_after_repeated_failures(client, db):
    make_user(db, "admin")
    for _ in range(5):
        login(client, "admin", "wrong password!!")
    resp = login(client, "admin")  # right password, but this address has to wait
    assert resp.status_code == 429
    assert client.get("/").status_code == 302


def test_disabled_or_deleted_user_loses_session(client, db, two_tenants):
    uid = make_user(db, "temp", role="analyst", all_tenants=True)
    login(client, "temp")
    assert client.get("/").status_code == 200
    db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (uid,))
    assert client.get("/").status_code == 302
    db.execute("DELETE FROM users WHERE id = ?", (uid,))
    assert client.get("/").status_code == 302


def test_role_change_ends_existing_sessions(app, db, two_tenants):
    make_user(db, "admin")
    uid = make_user(db, "lead", role="analyst", all_tenants=True)
    admin_client, lead_client = app.test_client(), app.test_client()
    login(admin_client, "admin")
    login(lead_client, "lead")
    assert lead_client.get("/").status_code == 200
    admin_client.post(f"/admin/users/{uid}", data={"role": "client"})
    assert lead_client.get("/").status_code == 302


def test_security_headers(client, db):
    resp = client.get("/login")
    csp = resp.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert resp.headers["X-Frame-Options"] == "DENY"
    for url in ("/login", "/brand/logo", "/brand.css", "/health", "/nowhere"):
        headers = client.get(url).headers
        assert headers["Cross-Origin-Opener-Policy"] == "same-origin", url
        assert headers["Cross-Origin-Resource-Policy"] == "same-origin", url
        assert headers["X-Permitted-Cross-Domain-Policies"] == "none", url
        assert headers["X-Content-Type-Options"] == "nosniff" and headers["Referrer-Policy"] == "same-origin", url


def test_hsts_only_over_https_and_nothing_signed_in_is_stored(cfg, db):
    """HSTS goes out only when the visitor came over HTTPS (behind a proxy, when it says so), so a proxy that
    doesn't pass X-Forwarded-Proto shows by its absence; pages, downloads and errors are never stored, and
    the brand files only by the visitor's own browser."""
    from officesentry.web import create_app

    cfg.secure_cookies, cfg.trusted_proxies = True, 1
    client = create_app(cfg).test_client()
    assert "Strict-Transport-Security" not in client.get("/login").headers
    over_https = client.get("/login", headers={"X-Forwarded-Proto": "https"})
    assert over_https.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"
    make_user(db, "admin")
    login(client, "admin")
    for url in ("/", "/admin/activity.csv", "/health", "/nowhere"):
        assert client.get(url).headers["Cache-Control"] == "no-store", url
    for url in ("/brand.css", "/brand/logo"):
        assert client.get(url).headers["Cache-Control"] == "private, max-age=3600", url


def test_a_forwarded_path_prefix_is_ignored(cfg, db):
    """The portal runs at the root of its address; a prefix a visitor sends can't move its links or redirects."""
    from officesentry.web import create_app

    cfg.trusted_proxies = 1
    client = create_app(cfg).test_client()
    elsewhere = {"X-Forwarded-Prefix": "//elsewhere.example"}
    resp = client.get("/admin/users", headers=elsewhere)
    assert resp.status_code == 302 and "elsewhere" not in resp.headers["Location"]
    assert "elsewhere" not in client.get("/login", headers=elsewhere).get_data(as_text=True)


def test_csrf_enforced_when_enabled(cfg, db):
    from officesentry.web import create_app

    cfg.extra = {}
    app = create_app(cfg)
    make_user(db, "admin")
    resp = app.test_client().post("/login", data={"username": "admin", "password": PASSWORD})
    assert resp.status_code == 400
    # The refusal page's own script still runs: its policy carries a real nonce.
    nonce = re.search(r"'nonce-([\w-]+)'", resp.headers["Content-Security-Policy"])
    assert nonce and f'nonce="{nonce[1]}"' in resp.get_data(as_text=True)


@pytest.mark.parametrize(
    ("method", "url", "words"),
    [
        ("GET", "/logout", "be opened this way"),  # 405: sign-out is a form
        ("POST", "/login", "too large"),  # 413: over MAX_CONTENT_LENGTH
    ],
)
def test_error_pages_are_the_portals_own(client, db, method, url, words):
    make_user(db, "admin")
    data = {"username": "admin", "password": "x" * (2 * 1024 * 1024)} if words == "too large" else None
    resp = client.open(url, method=method, data=data)
    page = resp.data.decode()
    assert resp.status_code == (405 if method == "GET" else 413)
    assert words in page and "error-page" in page and "Sign in" in page  # the portal's page, not Werkzeug's
    assert "Werkzeug" not in page and "Method Not Allowed" not in page


def test_server_errors_show_the_portals_page(cfg, db):
    from officesentry.web import create_app

    app = create_app(cfg)
    app.config["PROPAGATE_EXCEPTIONS"] = False  # as in production: the test config propagates them

    @app.get("/boom")
    def boom():
        raise RuntimeError("deliberate")

    resp = app.test_client().get("/boom")
    page = resp.data.decode()
    assert resp.status_code == 500
    assert "Something went wrong" in page and "error-page" in page
    assert "deliberate" not in page and "Traceback" not in page


def test_a_report_this_version_doesnt_know_needs_managing_settings():
    from officesentry.web.access import report_capability

    assert report_capability("mfa") == "reports.identity"
    assert report_capability("made-by-a-newer-version") == "settings.manage"


def test_what_only_the_report_library_reads_needs_what_the_library_needs():
    from officesentry import report_access

    assert report_access.collector_capabilities("mail_policies") == ("reports.email",)
    assert report_access.collector_capabilities("intune_apps") == ("reports.devices",)
