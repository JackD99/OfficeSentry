"""The public demo site (web/public_demo.py): visitors are the read-only demo user and can't change anything."""

import importlib.util
import re
import sys
from contextlib import closing
from pathlib import Path

import pytest

from officesentry import share_links, tenant_groups
from officesentry.config import load_config
from officesentry.db import connect
from officesentry.web import create_app, public_demo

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
    before = _tables(db)
    posts = [r for r in demo_app.url_map.iter_rules() if "POST" in r.methods]
    assert len(posts) > 50
    for rule in posts:
        if rule.endpoint in public_demo.ALLOWED_POST:
            continue
        url = re.sub(r"<(?:int:)?\w+>", "1", rule.rule)
        resp = client.post(
            url,
            data={"username": "x", "password": "y", "name": "Changed"},
            headers={"Referer": "http://localhost/tenants/1"},
        )
        if rule.endpoint == "mcp.endpoint":  # hidden there, as the API is
            assert resp.status_code == 404 and resp.is_json
            continue
        assert resp.status_code == 302, rule.endpoint
        assert resp.headers["Location"] == "/tenants/1", rule.endpoint
    assert _tables(db) == before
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


def test_demo_visitors_can_switch_design_without_changing_the_shared_account(demo_app, db):
    client = demo_app.test_client()
    before = dict(db.execute("SELECT theme, accent, layout FROM users WHERE username = 'demo'").fetchone())
    page = client.get("/").get_data(as_text=True)
    assert 'data-design="previous"' in page and "Compact" in page and "Modern" in page
    assert "Fold the menu" in page and "app-previous.css" in page
    assert "public-demo.css" in page and page.count('class="demo-design"') == 2  # one is a phone's, behind its notice
    assert "Back to website" in page and "Fictional data" in page
    switched = client.post("/design", data={"to": "compare", "next": "/"})
    assert switched.status_code == 302 and switched.headers["Location"] == "/"
    page = client.get("/").get_data(as_text=True)
    assert 'data-design="compare"' in page and "public-demo.css" in page
    assert page.count('class="demo-design"') == 2 and "Back to website" in page
    account = client.get("/account").get_data(as_text=True)
    assert "/two-step/setup" not in account and "/account/appearance" not in account
    appearance = account.split('id="appearance"', 1)[1].split("</section>", 1)[0]
    assert 'name="design"' not in appearance and "<form" not in appearance
    assert dict(db.execute("SELECT theme, accent, layout FROM users WHERE username = 'demo'").fetchone()) == before
    other = demo_app.test_client()
    assert 'data-design="previous"' in other.get("/").get_data(as_text=True)
    switched = client.post("/design", data={"to": "previous", "next": "/across/mfa?group=all"})
    assert switched.headers["Location"] == "/across/mfa?group=all"
    assert 'data-design="previous"' in client.get("/").get_data(as_text=True)
    branding = client.get("/brand.css")
    assert branding.status_code in (200, 404)


def test_real_portals_are_unaffected(app, client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    assert client.post("/tenants/1/pause").status_code == 302
    page = client.get("/").get_data(as_text=True)
    assert "Read-only demo" not in page and "public-demo.css" not in page and "demo-intro" not in page
    assert 'data-design="compare"' in page


def test_demo_data_public_makes_no_admin(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("demo_data", V2 / "scripts" / "demo_data.py")
    demo_data = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo_data)
    monkeypatch.setattr(sys, "argv", ["demo_data.py", "--data-dir", str(tmp_path), "--public"])
    demo_data.main()
    assert "Sign in as" not in capsys.readouterr().out
    with closing(connect(load_config(data_dir=tmp_path).db_path)) as db:
        assert [tuple(r) for r in db.execute("SELECT username, role FROM users")] == [("demo", "analyst")]
        assert db.execute("SELECT value FROM settings WHERE key = ?", (public_demo.MARKER,)).fetchone()[0] == "1"


def test_demo_container_has_no_way_out():
    # The demo's only network is internal (no internet), so it can't send mail, call Microsoft or post to a
    # webhook even if a request got past refuse_changes(). Checked as text: the tests don't depend on a YAML parser.
    compose = (V2 / "deploy" / "public" / "compose.yml").read_text(encoding="utf-8")
    demo = compose.split("\n  demo:\n", 1)[1].split("\n\n", 1)[0]
    assert re.search(r"^    networks: \[public\]$", demo, re.M)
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
    assert client.get("/admin/auditor-links").status_code in (403, 404)
    page = client.get(f"/tenants/{alpha}/evidence/insurance")
    assert page.status_code == 200 and "Share with an auditor" not in page.text
    assert not share_links.get(db, alpha, link.id).opens
