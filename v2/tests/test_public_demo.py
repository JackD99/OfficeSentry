"""The public demo site (web/public_demo.py): visitors are the read-only demo user and can't change anything."""

import platform
import re
import socket
from contextlib import closing
from pathlib import Path

import pytest
from markupsafe import escape

from officesentry import backups, gate, permissions, share_links, tenant_groups
from officesentry.db import audit, connect
from officesentry.web import access, create_app, demo_tours, public_demo, settings_pages

from .conftest import login, make_user

V2 = Path(__file__).resolve().parents[1]


def _mark_demo(db):
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (public_demo.MARKER,))


@pytest.fixture
def demo_app(cfg, db, two_tenants):
    cfg.public_demo = True
    cfg.public_demo_link = "https://officesentry.example"
    _mark_demo(db)
    make_user(db, public_demo.USERNAME, role="analyst", all_tenants=True)
    return create_app(cfg)


def _tables(db):
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return {n: db.execute(f'SELECT * FROM "{n}"').fetchall() for n in names if n != "audit_log"}


def _url(rule):
    return re.sub(r"<(?:\w+:)?\w+>", "1", rule.rule)


def _settings_pages(app):
    """Every address of a page in ``SETTINGS_PAGES``, on the fixture's first user, role and group."""
    return [
        _url(r) for r in app.url_map.iter_rules() if r.endpoint in public_demo.SETTINGS_PAGES and "GET" in r.methods
    ]


def _visitor_look(db):
    return dict(db.execute("SELECT * FROM users WHERE username = ?", (public_demo.USERNAME,)).fetchone())


def test_visitors_are_the_demo_user(demo_app):
    client = demo_app.test_client()
    resp = client.get("/")
    page = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Alpha Ltd" in page and "Bravo Inc" in page
    assert "Read-only demo" in page and 'href="https://officesentry.example"' in page
    assert "Demo visitor" in page and "Sign out" not in page
    assert resp.headers["X-Robots-Tag"] == "noindex, nofollow"
    # Nothing to sign in to, and no session row per visitor.
    assert client.get("/login").status_code == 302
    assert demo_app.extensions["officesentry.config"].public_demo
    with closing(connect(demo_app.extensions["officesentry.config"].db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0


@pytest.mark.parametrize("case", ["setting off", "no marker", "admin", "disabled"])
def test_both_switches_and_a_non_admin_are_needed(cfg, db, two_tenants, case):
    cfg.public_demo = case != "setting off"
    if case != "no marker":
        _mark_demo(db)
    uid = make_user(db, public_demo.USERNAME, role="admin" if case == "admin" else "analyst", all_tenants=True)
    if case == "disabled":
        db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (uid,))
    resp = create_app(cfg).test_client().get("/")
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]
    # An admin or disabled "demo" still leaves the site read-only; it just signs nobody in.
    assert ("X-Robots-Tag" in resp.headers) == (case in ("admin", "disabled"))


def test_nothing_can_be_changed(demo_app, db):
    """Every route that takes a form or a fetch refuses, and no table changes."""
    client = demo_app.test_client()
    before, logged = _tables(db), db.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    writes = [
        (rule, method)
        for rule in demo_app.url_map.iter_rules()
        for method in sorted(rule.methods - set(public_demo.SAFE_METHODS))
    ]
    assert len(writes) > 150
    assert public_demo.SETTINGS_PAGES & {rule.endpoint for rule, _ in writes}  # some take a form at their own address
    for rule, method in writes:
        if rule.endpoint in public_demo.ALLOWED_POST:
            continue
        resp = client.open(
            _url(rule),
            method=method,
            data={"username": "x", "password": "y", "name": "Changed"},
            headers={"Referer": "http://localhost/tenants/1"},
        )
        if rule.endpoint == "mcp.endpoint":  # hidden there, as the API is
            assert resp.status_code == 404 and resp.is_json
            continue
        assert resp.status_code == 302, rule.endpoint
        assert resp.headers["Location"] == "/tenants/1", rule.endpoint
    assert _tables(db) == before
    assert db.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == logged
    page = client.get("/tenants/1").get_data(as_text=True)
    assert "nothing can be changed here" in page


def test_today_keeps_no_last_visit_for_the_visitor(demo_app, db):
    """Every visitor is the one demo account, so Today never remembers when it was last opened."""
    client = demo_app.test_client()
    before = db.execute("SELECT * FROM users").fetchall()
    for _ in range(2):
        assert "New since yesterday" in client.get("/today").get_data(as_text=True)
    assert db.execute("SELECT * FROM users").fetchall() == before


def test_fetches_get_the_notice_as_json(demo_app):
    resp = demo_app.test_client().post("/reports/mfa/views", headers={"X-Requested-With": "fetch"})
    assert resp.status_code == 403
    assert resp.get_json() == {"ok": False, "error": public_demo.NOTICE}


def test_refusal_never_redirects_off_site(demo_app):
    resp = demo_app.test_client().post("/tenants/1/run", headers={"Referer": "https://evil.example/x"})
    assert resp.status_code == 302 and resp.headers["Location"] == "/"


def test_banner_link_must_be_a_web_address(demo_app):
    demo_app.extensions["officesentry.config"].public_demo_link = "javascript:alert(1)"
    page = demo_app.test_client().get("/").get_data(as_text=True)
    assert "javascript:" not in page and "Back to website" not in page


def test_two_step_setup_stores_nothing_for_the_shared_visitor(demo_app, db):
    """Opening the authenticator setup would store a secret on the one demo user and show it to everyone."""
    resp = demo_app.test_client().get("/two-step/setup")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/account")
    row = db.execute("SELECT totp_pending_enc FROM users WHERE username = ?", (public_demo.USERNAME,)).fetchone()
    assert row["totp_pending_enc"] is None


def test_downloads_keep_no_address_on_the_demo(demo_app, db, two_tenants):
    """Every download is audited, but a stranger's address isn't kept on the demo; a real portal keeps it."""
    alpha, _ = two_tenants
    stranger = {"REMOTE_ADDR": "203.0.113.9"}
    visitor = demo_app.test_client()
    for url in (f"/tenants/{alpha}/report.csv", "/upcoming.csv"):
        assert visitor.get(url, environ_base=stranger).status_code == 200
    rows = db.execute("SELECT username, ip FROM audit_log WHERE action = 'report_downloaded'").fetchall()
    assert len(rows) == 2 and {tuple(r) for r in rows} == {(public_demo.USERNAME, None)}
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE ip IS NOT NULL").fetchone()[0] == 0

    demo_app.extensions["officesentry.config"].public_demo = False  # the same app as a real portal
    make_user(db, "admin")
    staff = demo_app.test_client()
    login(staff, "admin")
    staff.get(f"/tenants/{alpha}/report.csv", environ_base={"REMOTE_ADDR": "198.51.100.7"})
    row = db.execute("SELECT ip FROM audit_log WHERE username = 'admin' AND action = 'report_downloaded'").fetchone()
    assert row["ip"] == "198.51.100.7"


def test_every_page_opens_for_the_demo_user(demo_app):
    client = demo_app.test_client()
    for rule in demo_app.url_map.iter_rules():
        if "GET" not in rule.methods or rule.arguments or rule.endpoint == "static":
            continue
        resp = client.get(rule.rule)
        # /health/ready answers 503 by design here: the demo has no worker.
        assert resp.status_code < 500 or rule.endpoint == "health_ready", rule.endpoint


def test_visitors_can_pick_a_group(demo_app, db, two_tenants):
    """Picking a group only changes what the page shows, so it works on the demo too, without a sessions row."""
    alpha, _ = two_tenants
    gold = tenant_groups.create(db, {"name": "Gold", "category": "Tier", "description": ""}, "test")
    tenant_groups.set_members(db, gold, [alpha])
    client = demo_app.test_client()
    resp = client.get(f"/?group={gold}")
    assert resp.status_code == 302 and resp.headers["Location"] == "/"
    page = client.get("/").get_data(as_text=True)
    assert "Alpha Ltd" in page and "Bravo Inc" not in page and 'class="group-picker on"' in page

    # The choice follows to the other group-aware pages, as it does for someone signed in, and is this
    # browser's alone.
    assert "Bravo Inc" not in client.get("/changes").get_data(as_text=True)
    assert "Bravo Inc" not in client.get("/across/mfa").get_data(as_text=True)
    assert "Bravo Inc" in demo_app.test_client().get("/").get_data(as_text=True)
    assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0

    # ?group=all, or a group that isn't offered, shows every client again.
    client.get("/?group=all")
    assert "Bravo Inc" in client.get("/").get_data(as_text=True)
    client.get(f"/?group={gold}")
    client.get("/?group=999")
    assert "Bravo Inc" in client.get("/").get_data(as_text=True)


def test_visitors_choose_a_layout_on_the_account_page_for_their_own_browser(demo_app, db):
    client = demo_app.test_client()
    before = _visitor_look(db)
    page = client.get("/").get_data(as_text=True)
    assert 'data-design="compact"' in page and "public-demo.css" in page
    assert "/account#appearance" in page and "Change layout" in page  # easy to find from any page
    assert "Back to website" in page and "Fictional data" in page

    account = client.get("/account").get_data(as_text=True)
    appearance = account.split('id="appearance"', 1)[1].split("</section>", 1)[0]
    assert "Compact" in appearance and "Modern" in appearance and "stays in this browser" in appearance
    assert "/two-step/setup" not in account and "current_password" not in account

    chosen = client.post("/account/appearance", data={"design": "compare", "theme": "dark", "accent": "plum"})
    assert chosen.status_code == 302 and "/account" in chosen.headers["Location"]
    page = client.get("/").get_data(as_text=True)
    assert 'data-design="modern"' in page and "public-demo.css" in page
    assert 'data-theme="dark"' in page and 'data-accent="plum"' in page

    # Only that browser: the shared account and the next visitor are as they were.
    assert _visitor_look(db) == before
    assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    assert 'data-design="compact"' in demo_app.test_client().get("/").get_data(as_text=True)


def test_tours_are_offered_first_and_easy_to_leave(demo_app, db):
    client = demo_app.test_client()
    before = _tables(db)
    page = client.get("/").get_data(as_text=True)
    for key, tour in demo_tours.TOURS.items():
        assert f'href="/demo/tours/{key}/1"' in page and str(escape(tour.name)) in page
    assert "tour-bar" not in page
    assert "tour-picker" not in client.get("/today").get_data(as_text=True)  # the first page only

    resp = client.get("/demo/tours/owner/2")
    assert resp.status_code == 302 and "HttpOnly" in resp.headers["Set-Cookie"]
    page = client.get(resp.headers["Location"]).get_data(as_text=True)  # a client's report has a layout of its own
    assert "2 of 8" in page and "/demo/tours/owner/3" in page and "/demo/tours/owner/1" in page
    assert "/demo/tours/leave" in page
    # A page that isn't the stop's keeps the way back to it, and says nothing about the page.
    page = client.get("/upcoming").get_data(as_text=True)
    assert "Back to the tour" in page and "/demo/tours/owner/2" in page and "tour-words" not in page
    assert "tour-picker" in demo_app.test_client().get("/").get_data(as_text=True)  # nobody else is on it

    assert "https://officesentry.example/docs/quick-start/" in client.get(
        "/demo/tours/owner/8", follow_redirects=True
    ).get_data(as_text=True)
    page = client.get("/demo/tours/leave", follow_redirects=True).get_data(as_text=True)
    assert "tour-picker" in page and "tour-bar" not in page
    kept = _tables(db)
    assert {name for name in kept if kept[name] != before[name]} <= {
        "summary_cache",
        "rollup_cache",
        "tasks",
    }  # what any page view works out, or asks the worker to


def test_a_tour_cookie_can_only_name_a_stop_there_is(demo_app):
    client = demo_app.test_client()
    for value in ("owner", "owner.0", "owner.9", "owner.-1", "owner.1.1", "owner.\u00b2", "<b>.1", ".", "x" * 3000):
        client.set_cookie(demo_tours.COOKIE, value)
        resp = client.get("/")
        assert resp.status_code == 200 and "tour-bar" not in resp.get_data(as_text=True), value
    for url in ("/demo/tours/owner/0", "/demo/tours/owner/9", "/demo/tours/nobody/1"):
        assert client.get(url).status_code == 404, url


def _client_stop():
    return next((k, n) for k, tour in demo_tours.TOURS.items() for n, s in enumerate(tour.stops, 1) if s.as_client)


def test_a_tour_shows_what_a_client_sees_and_only_that(demo_app, db):
    client = demo_app.test_client()
    ours, other = (r["id"] for r in db.execute("SELECT id FROM tenants ORDER BY id LIMIT 2"))
    assert client.get(f"/tenants/{other}").status_code == 200  # a visitor is staff everywhere else
    before = _tables(db)
    key, number = _client_stop()
    resp = client.get(f"/demo/tours/{key}/{number}")
    assert resp.headers["Location"] == f"/tenants/{ours}"
    page = client.get(f"/tenants/{ours}").get_data(as_text=True)
    assert "Client viewer" in page and "tour-bar" in page
    assert "Back to staff" not in page and "Change layout" not in page  # neither works here

    # Wandering off keeps it: no other client, and none of the staff's or the settings pages.
    assert client.get(f"/tenants/{other}").status_code == 404
    shut = ("/today", "/changes", "/seats", "/my-work", "/admin/connections", "/admin/roles", "/admin/activity")
    for url in shut:
        assert client.get(url).status_code == 404, url
    assert "Bravo Inc" not in client.get("/").get_data(as_text=True)
    for url in (f"/tenants/{ours}", "/account/appearance", f"/tenants/{ours}/client-portal/preview"):
        assert client.post(url, data={}).status_code in (302, 403, 405), url
    assert _tables(db)["sessions"] == before["sessions"]

    # Another visitor isn't in it, and moving on or leaving ends it.
    assert demo_app.test_client().get("/today").status_code == 200
    client.get(f"/demo/tours/{key}/{number - 1}")
    assert client.get("/today").status_code == 200
    client.get(f"/demo/tours/{key}/{number}")
    assert client.get("/today").status_code == 404
    client.get("/demo/tours/leave")
    assert client.get("/today").status_code == client.get(f"/tenants/{other}").status_code == 200


def test_the_client_a_visitor_looks_as_needs_the_visitor_to_be_staff(demo_app, db):
    """The stop only narrows: an account that is a client's own already gets nothing from the cookie."""
    db.execute("UPDATE users SET role = 'client' WHERE username = 'demo'")
    db.commit()
    client = demo_app.test_client()
    before = [client.get(u).status_code for u in ("/", "/tenants/1", "/tenants/2", "/today")]
    client.set_cookie(demo_tours.COOKIE, "{}.{}".format(*_client_stop()))
    assert [client.get(u).status_code for u in ("/", "/tenants/1", "/tenants/2", "/today")] == before


def test_there_are_no_tours_on_a_real_portal(app, client, db):
    make_user(db, "admin")
    login(client, "admin")
    client.set_cookie(demo_tours.COOKIE, "{}.{}".format(*_client_stop()))
    assert client.get("/today").status_code == 200  # still staff
    page = client.get("/").get_data(as_text=True)
    assert "tour-bar" not in page and "tour-picker" not in page and "demo-tour.css" not in page
    assert client.get("/demo/tours/owner/1").status_code == client.get("/demo/tours/leave").status_code == 404


def test_a_look_cookie_can_only_name_what_is_offered(demo_app):
    client = demo_app.test_client()
    for value in ('"><script>x</script>.dark.plum', "compare.<b>.<b>", "....", "x" * 3000):
        client.set_cookie("officesentry_design", value)
        page = client.get("/").get_data(as_text=True)
        assert "<script>x" not in page and "<b>." not in page and "x" * 50 not in page
    client.post("/account/appearance", data={"design": "<b>", "theme": "<b>", "accent": "<b>"})
    assert "<b>" not in client.get("/account").get_data(as_text=True)


def test_visitors_can_look_round_the_settings(demo_app, db, monkeypatch):
    client = demo_app.test_client()
    called = []
    monkeypatch.setattr(socket.socket, "connect", lambda self, address: called.append(address))
    before, pages = _tables(db), _settings_pages(demo_app)
    assert len(pages) >= len(public_demo.SETTINGS_PAGES)
    shown = set()
    for url in pages:
        resp = client.get(url)
        if resp.status_code == 404 and url.endswith("/1"):  # no group in this database
            continue
        assert resp.status_code == 200, url
        assert "Read-only demo" in resp.get_data(as_text=True), url
        shown.add(url)
    assert {"/admin/users", "/admin/connections", "/admin/status", "/admin/support", "/admin/updates"} <= shown
    assert _tables(db) == before  # and reading them stores nothing
    assert called == []  # or asks anyone else for anything


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_a_form_sent_as_a_read_changes_nothing(demo_app, db, method):
    """A view may take anything but a GET for a submitted form, and Flask answers HEAD wherever it answers GET."""
    form = {
        "username": "x",
        "name": "Changed",
        "role": "admin",
        "action": "save",
        "text": "Product,Price\nSPB,999.99\nENTERPRISEPACK,999.99",  # a price list, ready to save
        "asked": "1",
        "confirm": "1",
    }
    client = demo_app.test_client()
    before, answers = _tables(db), {}
    for url in _settings_pages(demo_app):
        answers[url] = client.open(url, method=method, data=form).status_code
        assert _tables(db) == before, url
    if method == "HEAD":  # only a GET reads them; these are pages the visitor's own role opens, less what it can't
        own = {"/admin/settings", "/admin/tenants", "/admin/standard-answers"}
        assert {url for url, status in answers.items() if status != 403} == own, answers


def test_other_pages_that_run_office_sentry_stay_shut(demo_app, db):
    """New pages needing one of these capabilities are shut until someone adds them to SETTINGS_PAGES."""
    client = demo_app.test_client()
    shut = [
        rule
        for rule in demo_app.url_map.iter_rules()
        if "GET" in rule.methods
        and permissions.RUN_KEYS.intersection(getattr(demo_app.view_functions[rule.endpoint], "needs", ()))
        and rule.endpoint not in public_demo.SETTINGS_PAGES
    ]
    assert len(shut) > 5
    for rule in shut:
        resp = client.get(_url(rule), headers={"Referer": "http://localhost/admin/connections"})
        assert resp.status_code == 302 and resp.headers["Location"] == "/admin/connections", rule.endpoint
    assert "part of the demo. Install" in client.get("/admin/connections").get_data(as_text=True)
    endpoints = {rule.endpoint for rule in shut}
    assert {e for e in endpoints if "cert" in e or "consent" in e}  # certificates and consent links among them


def test_looking_at_settings_gives_the_visitor_nothing_anywhere_else(demo_app, db):
    """The capabilities are one request's, never the account's, and never an Administrator's."""
    seen = {}

    @demo_app.after_request
    def _note(resp):
        seen["access"] = access.current()
        return resp

    client = demo_app.test_client()
    held = _visitor_look(db)
    for url, runs in (
        ("/admin/users", True),
        ("/", False),
        ("/account", False),
        ("/admin/status", True),
        ("/today", False),
    ):
        client.get(url)
        assert bool(permissions.RUN_KEYS & seen["access"].capabilities) is runs, url
        assert seen["access"].is_admin is False, url
    client.post("/admin/users", data={"username": "x", "role": "admin"})
    assert not permissions.RUN_KEYS & seen["access"].capabilities

    # Even if a form sent to a settings page's own address weren't refused first, it would get nothing extra.
    demo_app.before_request_funcs[None] = [
        f for f in demo_app.before_request_funcs[None] if getattr(f, "__name__", "") != "refuse_changes"
    ]
    users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    for rule in demo_app.url_map.iter_rules():
        if rule.endpoint in public_demo.SETTINGS_PAGES and "POST" in rule.methods:
            assert client.post(_url(rule), data={"username": "x", "role": "admin"}).status_code == 403, rule.rule
    assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == users
    assert _visitor_look(db) == held


def test_settings_say_nothing_about_the_server(demo_app, db, monkeypatch):
    """No folder, host name, Python version, key or stored secret of the machine the demo runs on."""
    cfg = demo_app.extensions["officesentry.config"]
    vault = demo_app.extensions["officesentry.vault"]
    db.execute(
        "INSERT INTO settings (key, value) VALUES ('alerts.url_enc', ?), ('graph_key_enc', ?)",
        (vault.encrypt("https://hooks.example/planted-token"), vault.encrypt("planted-key")),
    )
    hidden = [str(cfg.data_dir), str(cfg.db_path), platform.python_version(), platform.release()]
    hidden += ["planted-", "gAAAA", "BEGIN PRIVATE KEY", "BEGIN CERTIFICATE", str(V2)]
    hidden += [k if isinstance(k, str) else k.decode() for k in cfg.encryption_keys]
    # A made-up host name: a real one can be as short as "vm", which turns up in any page's random tokens.
    monkeypatch.setattr(socket, "gethostname", lambda: "planted-host")
    monkeypatch.setattr(platform, "node", lambda: "planted-host")
    client = demo_app.test_client()
    for url in _settings_pages(demo_app):
        page = client.get(url, environ_base={"REMOTE_ADDR": "203.0.113.9"}).get_data(as_text=True)
        assert [h for h in [*hidden, "203.0.113.9"] if h and h in page] == [], url


def test_the_newest_settings_pages_make_up_what_they_say_about_the_server(demo_app, db, two_tenants):
    """Backups, Something's wrong and AI assistants, on a server with something to give away."""
    cfg = demo_app.extensions["officesentry.config"]
    cfg.portal_ips, cfg.assistant_ips = "203.0.113.77/32", "198.51.100.77/32"
    backups.record_status(cfg.data_dir, "offsite", False, "planted failure on planted-host")
    make_user(db, "real.owner", role="admin")
    client = demo_app.test_client()

    page = client.get("/admin/backups").get_data(as_text=True)
    assert "Your backups are working" in page and "harbour-it-backups" in page and "planted" not in page
    assert "/admin/backups/restore/" not in page and "/admin/backups/cloud" not in page  # nothing to restore or change
    page = client.get("/admin/trouble").get_data(as_text=True)
    assert "sam.lead" in page and "Lock Office Sentry down" in page
    lockdown = page.split('id="lockdown"', 1)[1].split("</section>", 1)[0]
    assert "real.owner" not in lockdown
    page = client.get("/admin/assistants").get_data(as_text=True)
    assert "AI assistants are off" in page or "Now:</span> Off" in page
    assert "Who can reach this server" not in page and ".77" not in page
    for url in ("/admin/trouble/account?user=1", "/admin/backups/cloud", "/admin/backups/recovery-key"):
        assert client.get(url).status_code == 302, url
    for url in ("/admin/trouble/lock", "/admin/trouble/recovery-sheet.pdf", "/admin/backups/now"):
        assert client.post(url).status_code == 302, url
    assert not list((cfg.data_dir / "backups").glob("*")) and gate.closed(cfg.data_dir) == {}
    assert db.execute("SELECT COUNT(*) FROM tasks WHERE kind = 'backup'").fetchone()[0] == 0

    alpha, _ = two_tenants
    page = client.get(f"/tenants/{alpha}/overrides").get_data(as_text=True)
    assert "follows the settings for all clients" in page and "Change for this client" not in page
    assert f"/tenants/{alpha}/sign-in" not in page  # no tab for a page that stays shut


def test_every_settings_page_is_opened_or_kept_shut_on_purpose(demo_app):
    """A page added to Settings needs a decision: list it in SETTINGS_PAGES, or here with why it stays shut."""
    shut = {
        "key_checklist.index",  # for an Administrator, which a visitor never is
        "onboarding.index",  # links that approve a client's consent
        "own_app.index",  # for an Administrator
        "real_clients.index",  # for an Administrator, and about the server
        "reach.index",  # what this server can reach, and its address
        "setup_guide.index",  # for whoever runs the server, and a visitor looks round an MSP
        "share.settings",  # links that open a client's evidence
    }
    listed = {s.endpoint for s in settings_pages.SETTINGS}
    assert listed - public_demo.SETTINGS_PAGES == shut
    page = demo_app.test_client().get("/admin/settings").get_data(as_text=True)
    main = page.split('<main id="main"', 1)[1]
    with demo_app.test_request_context():
        for s in settings_pages.SETTINGS:
            assert (f'href="{s.href}"' in main) is (s.endpoint not in shut), s.endpoint
    assert "#home-page" not in main  # the demo's My account has nothing there


def test_visitors_leave_nothing_in_the_activity_log_for_others(demo_app, db):
    audit(db, "sam.lead", "branding_updated", None, "made with the demo")
    last = db.execute("SELECT MAX(id) FROM audit_log").fetchone()[0]
    client = demo_app.test_client()
    assert "made with the demo" not in client.get("/admin/activity").get_data(as_text=True)  # no end set: nothing
    db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (public_demo.LOG_END, str(last)))
    audit(db, public_demo.USERNAME, "report_downloaded", None, "left by a visitor")
    for url in ("/admin/activity", "/admin/activity?user=demo", "/admin/activity?action=report_downloaded"):
        assert "left by a visitor" not in client.get(url).get_data(as_text=True), url
    assert "made with the demo" in client.get("/admin/activity").get_data(as_text=True)


def test_the_demo_never_watches_for_a_stopped_worker(demo_app, monkeypatch):
    """It has none, and the alert would go to the made-up contacts."""
    from officesentry import system_alerts

    started = []
    monkeypatch.setattr(system_alerts, "start_watchdog", lambda *args: started.append(args))
    demo_app.test_client().get("/")
    assert started == []
    demo_app.extensions["officesentry.config"].public_demo = False
    demo_app.test_client().get("/login")
    assert len(started) == 1


def test_real_portals_are_unaffected(app, client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    assert client.post("/tenants/1/pause").status_code == 302
    page = client.get("/").get_data(as_text=True)
    assert "Read-only demo" not in page and "public-demo.css" not in page and "demo-intro" not in page
    assert 'data-design="modern"' in page


def test_demo_container_has_no_way_out():
    # The demo's only network is internal (no internet), so it can't send mail, call Microsoft or post to a
    # webhook even if a request got past refuse_changes(). Checked as text: the tests don't depend on a YAML parser.
    compose = (V2 / "deploy" / "public" / "compose.yml").read_text(encoding="utf-8")
    demo = compose.split("\n  demo:\n", 1)[1].split("\n\n", 1)[0]
    joined = re.search(r"^    networks:\n((?:      .*\n)+)", demo, re.M).group(1)
    assert re.findall(r"^      (\S+):", joined, re.M) == ["public"]  # that one alone, under a second name too
    assert "env_file" not in demo and "volumes" not in demo
    networks = compose.split("\nnetworks:\n", 1)[1]
    assert re.search(r"^  public:\n(?:    .*\n)*    internal: true$", networks, re.M)


def test_api_stays_off_even_with_a_valid_staff_token(demo_app, db):
    from officesentry.api import tokens

    owner = make_user(db, "staff")
    tokens.switch(db, True, "staff")
    user = db.execute("SELECT * FROM users WHERE id = ?", (owner,)).fetchone()
    token, raw = tokens.create(db, user, "Test", 30)
    client = demo_app.test_client()
    answer = client.get("/api/v1/me", headers={"Authorization": "Bearer " + raw})
    assert answer.status_code == 404 and answer.is_json
    tokens.switch_assistants(db, True, "staff")
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    answer = client.post("/mcp", json=message, headers={"Authorization": "Bearer " + raw})
    assert answer.status_code == 404 and answer.is_json
    assert not tokens.get(db, token.id).last_used_at
    assert client.get("/account/api").status_code in (403, 404)
    assert "API tokens" not in client.get("/account").text


def test_links_for_auditors_stay_off(demo_app, db, two_tenants):
    """Even with the setting on and a link in the database, the demo opens no link and offers none."""
    alpha, _ = two_tenants
    user = db.execute("SELECT * FROM users WHERE id = ?", (make_user(db, "staff"),)).fetchone()
    share_links.switch(db, True, "staff")
    _, ends = share_links.check(db, alpha, "Auditor", 7)
    link, secret = share_links.create(
        db, user, alpha, "insurance", "Cyber insurance", "Auditor", ends, "<p>Pack</p>", {}
    )
    client = demo_app.test_client()
    assert client.get(f"/shared/{secret}/").status_code == 404
    assert client.get(f"/tenants/{alpha}/evidence/insurance/share").status_code == 404
    listing = client.get("/admin/auditor-links")
    assert listing.status_code != 200 and "Auditor" not in listing.text
    page = client.get(f"/tenants/{alpha}/evidence/insurance")
    assert page.status_code == 200 and "Share with an auditor" not in page.text
    assert not share_links.get(db, alpha, link.id).opens
