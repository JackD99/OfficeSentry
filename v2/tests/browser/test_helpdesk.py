"""The Helpdesk page's box (static/jump.js, templates/home_helpdesk.html): a first line engineer reaches a caller's page
by typing alone, on a laptop and a phone, and the page passes axe."""

from __future__ import annotations

import re

import pytest
import screenshots
from playwright.sync_api import expect
from werkzeug.security import generate_password_hash

from officesentry.db import connect, utcnow
from tests.browser.test_pages import _axe

PASSWORD = "first-line-password"  # noqa: S105 (a made-up account on the demo site)


@pytest.fixture
def desk(browser, site):
    """The page a first line engineer lands on, on a laptop or a phone."""
    server, ids, _ = site
    db = connect(server.cfg.db_path)
    try:
        uid = db.execute(
            "INSERT INTO users (username, password_hash, role, role_id, all_tenants, created_at)"
            " VALUES ('helpdesk', ?, 'analyst', (SELECT id FROM roles WHERE key = 'first_line'), 1, ?)",
            (generate_password_hash(PASSWORD), utcnow()),
        ).lastrowid
    finally:
        db.close()
    contexts = []

    def make(phone: bool):
        options = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True} if phone else {}
        context = browser.new_context(reduced_motion="reduce", **options)
        contexts.append(context)
        screenshots.sign_in(context, server.url, "helpdesk", PASSWORD)
        page = context.new_page()
        page.goto(f"{server.url}/home")
        return page

    yield make
    for context in contexts:
        context.close()
    db = connect(server.cfg.db_path)
    try:
        db.execute("DELETE FROM users WHERE id = ?", (uid,))
    finally:
        db.close()


@pytest.mark.parametrize("phone", [False, True], ids=["laptop", "phone"])
def test_a_caller_is_found_by_typing_alone(desk, phone):
    page = desk(phone)
    expect(page).to_have_url(re.compile("/helpdesk$"))
    field, options = page.locator("#finder-q"), page.locator("#finder-list [role=option]")
    expect(field).to_be_focused()
    assert _axe(page) == []
    page.keyboard.type("olivia north")
    expect(options.first).to_contain_text("Olivia")
    expect(options.first).to_contain_text("Northwind Traders")
    expect(options.first).to_have_attribute("aria-selected", "true")
    expect(field).to_have_attribute("aria-expanded", "true")
    assert _axe(page) == []
    page.keyboard.press("Escape")
    expect(options).to_have_count(0)
    expect(field).to_have_value("")
    page.keyboard.type("olivia north")
    page.keyboard.press("Enter")  # before the answer has come: the best match opens once it has
    expect(page).to_have_url(re.compile(r"/tenants/\d+/users/"))


def test_its_button_opens_the_search_page_and_the_menus_box_still_works(desk):
    page = desk(False)
    page.keyboard.press("Control+k")
    expect(page.locator("#jump-q")).to_be_focused()
    page.keyboard.press("Escape")
    page.locator("#finder-q").fill("olivia")
    page.locator(".finder button").click()
    expect(page).to_have_url(re.compile(r"/search\?q=olivia$"))


def test_a_name_nobody_has_never_opens_a_report(desk):
    """ "Reed" is in no client, but reads like a word in a few reports over every client."""
    page = desk(False)
    options = page.locator("#finder-list [role=option]")
    page.keyboard.type("reed")
    expect(options.first).to_contain_text("All clients")
    chosen = page.locator("#finder-list [aria-selected=true]")
    expect(chosen).to_contain_text("Search everything for")
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(r"/search\?q=reed$"))
