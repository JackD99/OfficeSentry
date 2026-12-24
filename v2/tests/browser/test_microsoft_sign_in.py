"""Going to Microsoft from a button, in a real browser: signing in, confirming a change and connecting an account.

The portal's pages only allow a form to be sent to the portal itself (``form-action 'self'``), and Chromium holds a
form's redirects to that too, without a word on the page. Flask's test client follows no such rule, so only a browser
shows whether these buttons get anywhere.
"""

from __future__ import annotations

import html
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
import responses
import screenshots
from playwright.sync_api import expect

from officesentry import cloud_backups, sso
from officesentry.config import load_config
from officesentry.crypto import Vault
from officesentry.db import connect, migrate
from tests.conftest import PASSWORD, make_user
from tests.test_staff_sign_in import AMY, CLIENT_ID, JACK, LOGIN, TENANT, TOKEN_URL, id_token, mock_keys


@pytest.fixture
def portal(tmp_path):
    """A small portal of its own with Microsoft sign-in on: Jack signs in with Microsoft only, Amy with a
    password. (The demo portal is shared by every browser test, and its sign-in page is in a screenshot.)"""
    cfg = load_config(data_dir=tmp_path / "data", secure_cookies=False, require_mfa="off")
    db = connect(cfg.db_path)
    migrate(db)
    vault = Vault(cfg.encryption_keys)
    sso.forget_keys()
    sso.new_certificate(db, vault)
    sso.store_manual(db, vault, TENANT, CLIENT_ID, "commercial", "Office Sentry sign-in", "owner")
    sso.save(db, {"sso_enabled": "1"})
    jack = make_user(db, JACK["upn"])
    db.execute(
        "UPDATE users SET password_hash = ?, entra_oid = ?, entra_upn = ? WHERE id = ?",
        (sso.NO_PASSWORD, JACK["oid"], JACK["upn"], jack),
    )
    make_user(db, "amy")
    db.commit()
    with screenshots.Server(cfg) as server, responses.mock:
        server.beat()
        mock_keys()
        yield server, db
    db.close()


@pytest.fixture
def page(browser, portal):
    """A signed-out page. Microsoft's own sign-in page is played by one with a "Continue" link back to the portal,
    signed in as whoever ``page.person`` is, and what the browser brought to it is kept in ``page.sent``."""
    server, _ = portal
    context = browser.new_context(viewport={"width": 1366, "height": 768}, reduced_motion="reduce")
    page = context.new_page()
    page.sent, page.person = [], JACK

    def microsoft(route):
        sent = {k: v[0] for k, v in parse_qs(urlsplit(route.request.url).query).items()}
        page.sent.append(sent)
        back = f"{server.url}{sso.CALLBACK_PATH}?" + urlencode({"code": "a-code", "state": sent["state"]})
        route.fulfill(content_type="text/html", body=f'<h1>Microsoft</h1><a href="{html.escape(back)}">Continue</a>')

    context.route(f"{LOGIN}/**", microsoft)
    yield page
    context.close()


def _through_microsoft(page):
    """The button got the browser to Microsoft's page: finish there and land back on the portal."""
    expect(page.get_by_role("heading", name="Microsoft", exact=True)).to_be_visible()
    assert page.url.startswith(f"{LOGIN}/{TENANT}/oauth2/v2.0/authorize?")
    responses.post(TOKEN_URL, json={"id_token": id_token(page.person, page.sent[-1]["nonce"])})
    page.get_by_role("link", name="Continue").click()


def _sign_in_with_microsoft(page, server):
    # The sign-in button is a link that redirects, and Playwright doesn't hand redirected requests to
    # context.route, so the browser is taken to where the redirect points.
    start = page.request.get(f"{server.url}/login/microsoft", max_redirects=0)
    page.goto(start.headers["location"])
    _through_microsoft(page)
    expect(page).to_have_url(f"{server.url}/today")


def _confirm_in_a_new_tab(page):
    """Confirm with Microsoft in the tab the button opens. ``page`` keeps the change, and is left ready to continue."""
    with page.context.expect_page() as opened:
        page.get_by_role("button", name="Confirm with Microsoft").click()
    tab = opened.value
    tab.sent, tab.person = page.sent, page.person
    _through_microsoft(tab)
    expect(tab.get_by_role("heading", name="Confirmed")).to_be_visible()
    expect(page.get_by_text("Microsoft confirmed it's you.")).to_be_visible()
    tab.close()


def test_someone_with_no_password_confirms_with_microsoft_and_makes_the_change(page, portal):
    server, _ = portal
    _sign_in_with_microsoft(page, server)
    page.goto(f"{server.url}/admin/api")
    page.get_by_role("button", name="Turn API on for everyone").click()
    _confirm_in_a_new_tab(page)

    assert page.sent[-1]["prompt"] == "login"  # Microsoft asks again, whatever its own session says
    page.get_by_role("button", name="Continue").click()
    expect(page.get_by_role("heading", name="API access is on")).to_be_visible()


def test_what_they_typed_is_saved_and_only_the_secret_is_typed_again(page, portal):
    server, db = portal
    _sign_in_with_microsoft(page, server)
    page.goto(f"{server.url}/admin/users")
    page.get_by_text("Add a user").first.click()
    form = page.locator('form[action$="/admin/users"]')
    form.locator('[name="username"]').fill("sam")
    form.locator('[name="password"]').fill(PASSWORD)
    form.locator("button.primary").click()
    expect(page.get_by_role("heading", name="Confirm it's you")).to_be_visible()
    page.get_by_label("Their password, again").fill(PASSWORD)
    page.get_by_role("button", name="Continue").click()  # too early: it asks again
    expect(page.get_by_text("Microsoft hasn't confirmed it's you yet")).to_be_visible()
    _confirm_in_a_new_tab(page)
    page.get_by_label("Their password, again").fill(PASSWORD)
    page.get_by_role("button", name="Continue").click()
    expect(page.get_by_role("heading", name="Confirm it's you")).to_have_count(0)
    assert db.execute("SELECT COUNT(*) FROM users WHERE username = 'sam'").fetchone()[0] == 1


def test_cloud_storage_asks_before_there_is_anything_to_lose(page, portal):
    """A recovery key is made by the page itself, so leaving that page would lose the one just saved."""
    server, _ = portal
    _sign_in_with_microsoft(page, server)
    page.goto(f"{server.url}/admin/backups/cloud")
    expect(page.locator("[data-recovery]")).to_have_count(0)
    page.get_by_role("button", name="Confirm with Microsoft").click()
    _through_microsoft(page)
    expect(page).to_have_url(f"{server.url}/admin/backups/cloud")
    expect(page.locator("[data-recovery-key]")).to_contain_text("AGE-SECRET-KEY-1")
    expect(page.get_by_label("Your password")).to_have_count(0)
    # The code that says which key a note is for is what the server works out from the public half.
    public = page.locator('[name="recovery_public"]').input_value()
    code = cloud_backups.key_code(public)
    expect(page.locator("[data-recovery-code]").first).to_have_text(code)
    assert f"\nKey code: {code}\n" in page.locator("#recovery-sheet").input_value()


def test_someone_with_no_password_locks_down_and_lifts_it(page, portal):
    server, db = portal
    _sign_in_with_microsoft(page, server)
    page.goto(f"{server.url}/admin/trouble")
    for button, said in (
        ("Lock down", "Office Sentry is locked down"),
        ("Lift the lockdown", "The lockdown is lifted"),
    ):
        db.execute("UPDATE sessions SET confirmed_at = NULL")
        db.commit()
        page.get_by_role("button", name=button).click()
        _confirm_in_a_new_tab(page)
        page.get_by_role("button", name="Continue").click()
        expect(page).to_have_url(f"{server.url}/admin/trouble")
        expect(page.get_by_text(said).first).to_be_visible()


def test_back_from_microsoft_is_the_page_the_change_is_on(page, portal):
    """Not the page that sends the browser on, which would send it straight to Microsoft again."""
    server, _ = portal
    _sign_in_with_microsoft(page, server)
    page.goto(f"{server.url}/admin/backups/cloud")
    page.get_by_role("button", name="Confirm with Microsoft").click()
    expect(page.get_by_role("heading", name="Microsoft", exact=True)).to_be_visible()
    page.go_back()

    expect(page).to_have_url(f"{server.url}/admin/backups/cloud")
    button = page.get_by_role("button", name="Confirm with Microsoft").first
    expect(button).to_be_enabled()
    expect(button).not_to_have_attribute("aria-busy", "true")


def test_someone_with_a_password_connects_their_microsoft_account(page, portal):
    server, db = portal
    page.person = AMY
    screenshots.sign_in(page.context, server.url, "amy", PASSWORD)
    page.goto(f"{server.url}/account")
    card = page.locator("#microsoft")
    card.get_by_role("button", name="Connect my Microsoft account").click()
    page.get_by_label("Your password").fill(PASSWORD)
    page.get_by_role("button", name="Confirm and continue").click()
    _through_microsoft(page)

    expect(page).to_have_url(f"{server.url}/account")
    expect(card.get_by_text("Connected", exact=True)).to_be_visible()
    assert db.execute("SELECT entra_oid FROM users WHERE username = 'amy'").fetchone()[0] == AMY["oid"]
