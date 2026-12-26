"""The setup walkthrough (setup_guide.py, web/setup_guide.py), and the pages for one company's own Microsoft 365."""

import re

import pytest

from officesentry import autotask, connectwise, outside_services, reach, setup_guide, store, tenant_groups
from officesentry.config import setup_token
from officesentry.db import utcnow
from officesentry.web import create_app, public_demo
from tests import psadata
from tests.conftest import PASSWORD, login, make_user
from tests.seed import seed_tenant

GUIDE = "/admin/setup-guide"
DIALOG, HINT = 'id="setup-guide"', 'id="setup-hint"'


def _page(client, path="/today", follow=False):
    answer = client.get(path, follow_redirects=follow)
    assert answer.status_code == 200, path
    return answer.get_data(as_text=True)


def _open_for(db, username):
    setup_guide.begin(db, db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()[0])


def _collected(db, tenant_id):
    db.execute("UPDATE tenants SET consented_at = ? WHERE id = ?", (utcnow(), tenant_id))
    db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, 'tenant_profile', 'succeeded', 'schedule', ?, ?)",
        (tenant_id, utcnow(), utcnow()),
    )


@pytest.fixture
def admin(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


@pytest.fixture
def company(admin, db, connection_id):
    """One company's own install, read once."""
    setup_guide.choose(db, "company")
    own = store.create_tenant(db, "Northwind Traders", "northwind.onmicrosoft.com", connection_id)
    _collected(db, own)
    return own


# -- Who sees it ---------------------------------------------------------------------------------------


def test_creating_the_first_admin_opens_it(client, db, cfg):
    cfg.require_mfa = "off"
    client.get(f"/setup?token={setup_token(cfg.data_dir)}")
    form = {"username": "jo", "password": PASSWORD, "confirm": PASSWORD}
    assert client.post("/setup", data=form).status_code == 302
    login(client, "jo")
    page = _page(client)
    assert DIALOG in page and "Welcome. How will you use Office Sentry?" in page and "Step 1 of" in page


def test_an_install_already_in_use_never_opens_it_by_itself(admin, db, connection_id):
    assert DIALOG not in _page(admin) and HINT not in _page(admin, "/reports")
    store.create_tenant(db, "Alpha Ltd", "alpha.onmicrosoft.com", connection_id)
    assert DIALOG not in _page(admin)


def test_only_the_person_it_is_open_for_sees_it(client, db):
    make_user(db, "admin")
    make_user(db, "second")
    make_user(db, "ana", role="analyst", all_tenants=True)
    _open_for(db, "admin")
    login(client, "second")
    assert DIALOG not in _page(client)
    client.post("/logout")
    # Someone who may not set things up never sees it, even with it stored as open for them.
    _open_for(db, "ana")
    login(client, "ana")
    assert DIALOG not in _page(client)
    for method, path in (("get", ""), ("post", "/use"), ("post", "/open"), ("post", "/later")):
        assert getattr(client, method)(GUIDE + path, data={"use": "company"}).status_code == 403, path
    assert setup_guide.choice(db).use == ""


def test_the_public_demo_never_shows_it_or_becomes_one_company(cfg, db, connection_id):
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (public_demo.MARKER,))
    cfg.public_demo, cfg.public_demo_link = True, "https://officesentry.example"
    make_user(db, public_demo.USERNAME, role="analyst", all_tenants=True)
    _open_for(db, public_demo.USERNAME)
    setup_guide.choose(db, "company")
    _collected(db, store.create_tenant(db, "Alpha Ltd", "alpha.onmicrosoft.com", connection_id))
    page = _page(create_app(cfg).test_client(), "/today", follow=True)
    assert DIALOG not in page and "Your company" not in page


# -- The steps -----------------------------------------------------------------------------------------


def test_a_company_is_taken_from_the_question_to_its_first_reports(admin, db, vault):
    from officesentry.certs import generate_certificate

    _open_for(db, "admin")
    assert admin.post(GUIDE + "/use", data={"use": "company", "back": "guide"}).status_code == 302
    page = _page(admin)
    assert (
        "Connect to Microsoft 365" in page
        and "Step 2 of 5" in page
        and "client" not in _dialog(page).split("data-guide-now")[1]
    )

    cid = store.create_connection(db, vault, "Office Sentry", generate_certificate("t"))
    db.execute("UPDATE app_connections SET client_id = '11111111-2222-3333-4444-555555555555' WHERE id = ?", (cid,))
    page = _page(admin)
    assert "Your company's name" in _dialog(page).replace("&#39;", "'") and f'value="{cid}"' in _dialog(page)
    form = {"name": "Northwind", "tenant_ref": "northwind.onmicrosoft.com", "connection_id": cid, "cloud": "commercial"}
    assert admin.post("/tenants/new", data=form).status_code == 302
    own = db.execute("SELECT id FROM tenants").fetchone()["id"]

    assert "Approve read-only access" in _page(admin) and "Step 4 of 5" in _page(admin)
    assert HINT in _page(admin, f"/tenants/{own}") and DIALOG not in _page(admin, f"/tenants/{own}")
    _collected(db, own)
    page = _page(admin)
    assert "You're set up" in page.replace("&#39;", "'") and f'href="/tenants/{own}"' in _dialog(page)
    assert "/admin/onboarding" not in _dialog(page)


def _dialog(page):
    return page.split(DIALOG)[1].split("</dialog>")[0]


@pytest.mark.parametrize(
    ("way", "says", "opens"),
    [
        ("gdap", "Add your partner customers", 'href="/admin/onboarding/partner"'),
        ("each", "Add your first client", 'action="/tenants/new"'),
    ],
)
def test_an_msp_is_asked_how_it_reaches_its_clients(admin, db, connection_id, way, says, opens):
    _open_for(db, "admin")
    admin.post(GUIDE + "/use", data={"use": "msp", "back": "guide"})
    page = _page(admin)
    assert "Step 2 of 6" in page and '<section data-guide-panel="way">' in page
    admin.post(GUIDE + "/use", data={"use": "msp", "way": way, "back": "guide"})
    page = _page(admin)
    assert "Step 4 of 6" in page and says in _dialog(page) and opens in _dialog(page)


def test_it_can_be_put_away_and_opened_again(admin, db):
    _open_for(db, "admin")
    assert "Step 1" in _page(admin, "/reports")
    admin.post(GUIDE + "/later")
    assert DIALOG not in _page(admin) and HINT not in _page(admin, "/reports")
    assert GUIDE + "/open" in _page(admin) and GUIDE + "/open" in _page(admin, GUIDE)
    admin.post(GUIDE + "/open")
    assert DIALOG in _page(admin)


def test_an_answer_that_is_not_offered_is_refused(admin, db):
    for form in ({}, {"use": "hotel"}, {"use": "msp", "way": "post"}):
        assert admin.post(GUIDE + "/use", data=form).status_code == 400, form
    assert setup_guide.choice(db) == setup_guide.Choice()


# -- One company ---------------------------------------------------------------------------------------


def test_one_company_has_no_pages_for_comparing_clients(admin, db, company):
    menu = _page(admin)
    assert "Your company" in menu and 'href="/projects"' not in menu and 'href="/clients"' not in menu
    words = re.sub(r"<[^>]+>", " ", menu.split("<main")[1].split("</main>")[0])
    assert "client" not in words.lower()
    assert admin.get("/").headers["Location"] == f"/tenants/{company}"
    settings = _page(admin, "/admin/settings")
    assert "Your Microsoft 365" in settings
    for path in ("/admin/onboarding", "/admin/groups", "/admin/client-portal"):
        assert f'href="{path}"' not in settings, path


def _client_sign_in(db, vault, own):
    make_user(db, "carol", role="client", tenants=[own])


def _group(db, vault, own):
    tenant_groups.create(db, {"name": "Head office", "category": "", "description": ""}, "admin")


def _standard(db, vault, own):
    db.execute(
        "INSERT INTO standards (name, created_by, created_at, updated_by, updated_at)"
        " VALUES ('Gold', 'admin', ?, 'admin', ?)",
        (utcnow(), utcnow()),
    )


def _autotask(db, vault, own):
    kept = {"username": "a@msp.example", "secret_enc": vault.encrypt("x"), "code_enc": vault.encrypt("y")}
    autotask.save_settings(db, {f"autotask.{k}": v for k, v in kept.items()})


def _connectwise(db, vault, own):
    service = psadata.ConnectWise()
    connectwise.DESK.save_settings(
        db, {"connectwise.site": service.address, "connectwise.company": service.company, "connectwise.enabled": "0"}
    )
    for name, secret in service.keys.items():
        outside_services.save_key(db, vault, "connectwise", name, service.address, secret)


@pytest.mark.parametrize(
    ("path", "put_there"),
    [
        ("/admin/client-portal", _client_sign_in),
        ("/admin/groups", _group),
        ("/admin/standards", _standard),
        ("/admin/autotask", _autotask),
        ("/admin/connectwise", _connectwise),
    ],
)
def test_a_settings_page_with_something_set_on_it_stays_listed(admin, db, vault, company, path, put_there):
    """Whoever can still get in, and whatever is still sent out, has its page in Settings to stop it from."""
    link = f'href="{path}"'
    assert link not in _page(admin, "/admin/settings")
    put_there(db, vault, company)
    page = _page(admin, "/admin/settings")
    assert link in page
    others = {
        "/admin/client-portal",
        "/admin/groups",
        "/admin/standards",
        "/admin/autotask",
        "/admin/connectwise",
    }
    assert not [other for other in others - {path} if f'href="{other}"' in page]


def test_moving_to_looking_after_clients_brings_everything_back(admin, db, company):
    before = dict(db.execute("SELECT * FROM tenants WHERE id = ?", (company,)).fetchone())
    admin.post(GUIDE + "/use", data={"use": "msp", "way": "each"})
    page = _page(admin)
    assert "Your company" not in page and 'href="/projects"' in page
    assert admin.get("/").status_code == 200
    assert 'href="/admin/onboarding"' in _page(admin, "/admin/settings")
    assert dict(db.execute("SELECT * FROM tenants WHERE id = ?", (company,)).fetchone()) == before
    logged = db.execute("SELECT detail FROM audit_log WHERE action = 'setup_use_changed'").fetchall()
    assert [r["detail"] for r in logged] == ["msp each"]


def test_a_second_tenant_brings_the_comparing_pages_back(admin, db, company, connection_id):
    store.create_tenant(db, "Northwind Labs", "labs.onmicrosoft.com", connection_id)
    assert admin.get("/").status_code == 200 and 'href="/projects"' in _page(admin)
    assert "There are 2 tenants" in _page(admin, GUIDE)


def test_someone_without_the_company_tenant_is_not_sent_to_it(client, db, connection_id):
    setup_guide.choose(db, "company")
    _collected(db, store.create_tenant(db, "Northwind", "northwind.onmicrosoft.com", connection_id))
    make_user(db, "ana", role="analyst")
    login(client, "ana")
    assert "Northwind" not in _page(client, "/")


@pytest.mark.parametrize("layout", ["compare", "previous"])
def test_a_pages_own_guide_is_left_alone_while_it_is_open(admin, db, layout):
    """Who can reach it has a ``guide`` of its own: the address of how to keep it off the internet."""
    db.execute("UPDATE users SET layout = ?", (layout,))
    _open_for(db, "admin")
    page = _page(admin, "/admin/reach")
    assert HINT in page and f'href="{reach.GUIDE}"' in page


def _team_email(db, app, reports, frequency="weekly", build=None):
    from officesentry import delivery

    cur = db.execute(
        "INSERT INTO email_schedules (tenant_id, kind, reports, frequency, day_of_week, day_of_month, hour, timezone,"
        " enabled, include_xlsx, created_at) VALUES (NULL, 'digest', ?, ?, 0, 1, 7, 'UTC', 1, 0, ?)",
        (reports, frequency, utcnow()),
    )
    schedule = dict(db.execute("SELECT * FROM email_schedules WHERE id = ?", (cur.lastrowid,)).fetchone())
    mail = getattr(delivery, build)(app, db, schedule, []).email
    shown = re.sub(r"<style.*?</style>|<!--.*?-->|<[^>]+>", " ", mail.html, flags=re.S)
    return " ".join([mail.subject, mail.text, shown])


@pytest.mark.parametrize(
    "build", ["build_digest_email", "build_ledger_email", "build_upcoming_email", "build_views_email"]
)
def test_the_teams_emails_call_one_company_a_company(app, db, connection_id, build):
    """The worker sends these with no page open, so they can't ask the page whose install it is."""
    own = store.create_tenant(db, "Northwind Traders", "northwind.onmicrosoft.com", connection_id)
    _collected(db, own)
    assert "client" in _team_email(db, app, "[]", build=build).lower()
    setup_guide.choose(db, "company")
    assert "client" not in _team_email(db, app, "[]", build=build).lower()


def test_a_report_offers_a_comparison_only_with_clients_to_compare(admin, db, company):
    seed_tenant(db, company)
    path = f"/tenants/{company}/data/mailboxes"
    assert "Compare all clients" not in _page(admin, path)
    setup_guide.choose(db, "msp", "each")
    assert "Compare all clients" in _page(admin, path)
