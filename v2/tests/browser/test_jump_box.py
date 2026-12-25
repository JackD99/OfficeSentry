"""The jump box (static/jump.js, templates/_jump.html): "/" opens it over the page, two words find a report for a
client, the keyboard works, the empty box lists what was opened last, and the open box passes axe."""

from __future__ import annotations

import pytest
import screenshots
from playwright.sync_api import expect

from officesentry.db import connect
from officesentry.web import recent
from tests.browser.test_pages import _axe

KEEPS = recent.keeps  # before the site fixture turns it off


@pytest.fixture
def signed_in(browser, site):
    """A context signed in as the demo admin, at a laptop width unless asked for a phone."""
    server, ids, passwords = site
    contexts = []

    def make(phone: bool = False):
        options = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True} if phone else {}
        context = browser.new_context(reduced_motion="reduce", **options)
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        contexts.append(context)
        page = context.new_page()
        page.goto(f"{server.url}/today")
        return page

    yield make
    for context in contexts:
        context.close()


def test_slash_opens_it_and_two_words_find_a_report_for_a_client(signed_in):
    page = signed_in()
    expect(page.locator(".nav-search:visible")).to_have_count(0)  # the form gave way to the button
    expect(page.locator(".topbar .bar-end .nav-search-btn")).to_be_visible()
    box = page.locator("#jump")
    expect(box).to_be_hidden()

    page.keyboard.press("/")
    expect(box).to_be_visible()
    expect(page.locator("#jump-q")).to_be_focused()
    expect(box.locator("[data-jump-hint]")).to_be_visible()  # nothing opened yet: the hint
    page.keyboard.type("north mfa")
    options = box.locator("[role=option]")
    first = options.first
    expect(first).to_have_attribute("aria-selected", "true")
    expect(first).to_contain_text("MFA coverage · Northwind Traders")
    expect(first.locator("mark").first).to_have_text("MFA")  # what was typed, in bold
    expect(first.locator("mark").nth(1)).to_have_text("North")
    expect(box.locator(".jump-status")).to_contain_text("matches")
    expect(options.last).to_contain_text("Search everything for “north mfa”")
    assert _axe(page) == []

    page.keyboard.press("ArrowDown")
    expect(first).to_have_attribute("aria-selected", "false")
    expect(options.nth(1)).to_have_attribute("aria-selected", "true")
    page.keyboard.press("ArrowUp")
    expect(first).to_have_attribute("aria-selected", "true")
    page.keyboard.press("Enter")
    page.wait_for_url("**/data/mfa")
    expect(page.locator("h1")).to_have_text("MFA coverage")
    expect(page.locator(".client-name")).to_have_text("Northwind Traders")

    # Nothing matched: the full search is the one row, and Enter goes there.
    page.keyboard.press("Control+k")
    expect(box).to_be_visible()
    page.keyboard.type("xyzzy")
    expect(box.locator(".jump-status")).to_have_text("Nothing matches “xyzzy”")
    expect(box.locator("[role=option]")).to_have_count(1)
    page.keyboard.press("Enter")
    page.wait_for_url("**/search?q=xyzzy")


@pytest.fixture
def remembering(site):
    """Recently viewed switched on (conftest.py turns it off), and emptied again for the other tests' pages."""
    keeps = recent.keeps
    recent.keeps = KEEPS
    try:
        yield
    finally:
        recent.keeps = keeps
        db = connect(site[0].cfg.db_path)
        db.execute("DELETE FROM recent_reports")
        db.close()


def test_the_empty_box_goes_back_to_what_was_opened_last(signed_in, remembering):
    page = signed_in()
    box, options = page.locator("#jump"), page.locator("#jump [role=option]")
    page.goto(page.url.replace("/today", "/across/domains"))
    page.keyboard.press("/")
    page.keyboard.type("north mfa")
    expect(options.first).to_contain_text("MFA coverage · Northwind Traders")
    page.keyboard.press("Enter")
    page.wait_for_url("**/data/mfa")
    # The report before this one is first, so "/" and Enter goes back to it, then back again.
    page.keyboard.press("/")
    expect(box.locator(".jump-label")).to_have_text("Recently viewed")
    expect(options).to_have_count(1)
    expect(options.first).to_contain_text("Email domains · All clients")
    assert _axe(page) == []
    page.keyboard.press("Enter")
    page.wait_for_url("**/across/domains")
    page.keyboard.press("/")
    page.keyboard.press("Enter")  # before the answer is in: opens the first once it is
    page.wait_for_url("**/data/mfa")

    # A client opened from the box is a place of its own, and gone once this person can't open it.
    page.keyboard.press("/")
    page.keyboard.type("northwind")
    expect(options.first).to_contain_text("Northwind Traders")
    page.keyboard.press("Enter")
    page.wait_for_url(lambda url: "/data/" not in url)
    client = page.url
    page.goto(client.split("/tenants/")[0] + "/today")
    page.keyboard.press("/")
    expect(box.locator(".jump-label")).to_have_text(["Recently viewed", "Recent places"])
    expect(options.last).to_contain_text("Northwind Traders")
    page.keyboard.press("Escape")
    expect(box).to_be_hidden()
    stale = [{"kind": "client", "title": "Someone Else Ltd", "href": "/tenants/99999"}]
    page.evaluate(
        "rows => localStorage.setItem('jump:' + document.getElementById('jump').dataset.who, JSON.stringify(rows))",
        stale,
    )
    page.keyboard.press("/")
    expect(box).to_be_visible()
    expect(box.locator(".jump-label")).to_have_count(1)
    expect(box.locator(".jump-label")).to_have_text("Recently viewed")
    expect(box).not_to_contain_text("Someone Else")


def test_a_late_close_event_leaves_the_box_opened_again_alone(signed_in):
    """A dialog's close event comes a task after it closes, so after a quick Escape and Ctrl+K it can land while
    the open box is waiting to search what was typed; it mustn't cancel that search."""
    page = signed_in()
    page.keyboard.press("/")
    expect(page.locator("#jump")).to_be_visible()
    page.evaluate(
        """() => {
          document.getElementById('jump').close();
          document.dispatchEvent(new KeyboardEvent('keydown', {key: 'k', ctrlKey: true, bubbles: true}));
          const input = document.getElementById('jump-q');
          input.value = 'xyzzy';
          input.dispatchEvent(new Event('input', {bubbles: true}));
        }"""
    )
    expect(page.locator("#jump .jump-status")).to_have_text("Nothing matches “xyzzy”")


def test_slash_opens_the_box_again_straight_after_it_closed(signed_in):
    """The browser can take a moment to move the focus out of a closed box, so a quick "/" after Escape can still come
    from the box's own field. It isn't being typed there. Taking the attribute off, unlike close(), always leaves the
    focus behind."""
    page = signed_in()
    page.keyboard.press("/")
    expect(page.locator("#jump-q")).to_be_focused()
    came_from = page.evaluate(
        """() => {
          document.getElementById('jump').removeAttribute('open');
          const from = document.activeElement;
          from.dispatchEvent(new KeyboardEvent('keydown', {key: '/', bubbles: true, cancelable: true}));
          return from.id;
        }"""
    )
    assert came_from == "jump-q"  # or this no longer tries what it's for
    expect(page.locator("#jump")).to_be_visible()


def test_the_menu_button_opens_it_on_a_laptop_and_a_phone(signed_in):
    laptop = signed_in()
    laptop.locator(".topbar .bar-end .nav-search-btn").click()
    expect(laptop.locator("#jump")).to_be_visible()
    expect(laptop.locator("#jump-q")).to_be_focused()
    laptop.locator("#jump .jump-close").click()
    expect(laptop.locator("#jump")).to_be_hidden()

    phone = signed_in(phone=True)
    menu = phone.locator(".mobile-bar")
    menu.locator("summary").click()
    menu.locator(".nav-search-btn").click()
    expect(phone.locator("#jump")).to_be_visible()
    assert not menu.evaluate("el => el.open")  # the menu closed behind the box
    phone.locator("#jump-q").fill("contoso")
    expect(phone.locator("#jump [role=option]").first).to_contain_text("Contoso Legal LLP")
    assert phone.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")


@pytest.mark.parametrize("phone", [False, True])
def test_a_misspelt_name_is_offered_and_never_opened_by_itself(signed_in, phone):
    page = signed_in(phone=phone)
    page.keyboard.press("Control+k")
    page.keyboard.type("Fabrikma")
    box = page.locator("#jump")
    expect(box.locator(".jump-label").first).to_have_text("Did you mean")
    options = box.locator("[role=option]")
    expect(options.first).to_contain_text("Fabrikam Dental Group")
    expect(options.last).to_have_attribute("aria-selected", "true")  # Enter searches, rather than opening a guess
    expect(box.locator(".jump-status")).to_contain_text("Nothing matches “Fabrikma”. 1 close match")
    assert _axe(page) == []
    page.keyboard.press("Enter")
    page.wait_for_url("**/search?q=Fabrikma")
    close = page.locator("section[aria-labelledby=found-close]")
    expect(close.locator("a.title")).to_have_text("Fabrikam Dental Group")
    assert _axe(page) == []
    close.get_by_text("instead").click()
    expect(page.locator("#found-clients")).to_be_visible()
