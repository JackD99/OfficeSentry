"""The report library's search box and client picker (static/specific.js)."""

from __future__ import annotations

import pytest
import screenshots
from playwright.sync_api import expect

CATEGORY = "/library/sign-in"


@pytest.fixture
def library(browser, site):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": 1366, "height": 900}, reduced_motion="reduce") as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(f"{server.url}{CATEGORY}?tenant={ids[0]}")
        yield page, server.url, ids


def test_results_come_as_you_type_and_the_page_comes_back(library):
    page, url, ids = library
    first = page.locator("#specific-results").inner_text()
    box = page.locator("[data-specific-search] input[type=search]")
    box.fill("mfa")
    page.wait_for_url("**q=mfa**")
    expect(page.locator("#specific-results")).not_to_have_text(first, use_inner_text=True)
    page.locator("#specific-results a[href*='/library/']").first.wait_for()
    box.fill("")
    page.wait_for_url(f"{url}{CATEGORY}?tenant={ids[0]}")
    assert page.locator("#specific-results").inner_text() == first


def test_another_client_is_shown_on_the_same_page(library):
    page, url, ids = library
    pick = page.locator("[data-specific-search] select")
    pick.select_option(str(ids[1]))
    page.wait_for_url(f"{url}{CATEGORY}?tenant={ids[1]}")
    page.locator("[data-specific-search] select").select_option("")
    page.wait_for_url(lambda now: now.rstrip("?") == url + CATEGORY)
    page.locator("[data-specific-search] input[type=search]").fill("mfa")  # and with something typed, for its results
    page.locator("[data-specific-search] select").select_option(str(ids[0]))
    page.wait_for_url(lambda now: "q=mfa" in now and f"tenant={ids[0]}" in now)
