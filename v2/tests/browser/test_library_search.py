"""The search over every report on a page of detailed ones, and its client picker (static/find-reports.js)."""

from __future__ import annotations

import pytest
import screenshots
from playwright.sync_api import expect

CATEGORY = "/library/users"
BOX, PICK = "[data-find-reports] input[type=search]", "[data-find-reports] select"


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
    first = page.locator("#report-results").inner_text()
    page.locator(BOX).fill("mfa")
    page.locator(".reports-found .lib-rows a").first.wait_for()
    page.wait_for_url("**/reports?**q=mfa**")
    expect(page.locator("#report-results")).to_be_hidden()
    expect(page.locator(".reports-found .fam-name a").first).to_be_visible()
    page.locator(BOX).fill("")
    page.wait_for_url(f"{url}{CATEGORY}?tenant={ids[0]}")
    assert page.locator("#report-results").inner_text() == first


def test_another_client_is_shown_on_the_same_page(library):
    page, url, ids = library
    page.locator(PICK).select_option(str(ids[1]))
    page.wait_for_url(f"{url}{CATEGORY}?tenant={ids[1]}")
    page.locator(PICK).select_option("")
    page.wait_for_url(f"{url}{CATEGORY}?tenant=")
    page.locator(BOX).fill("mfa")  # and with something typed, for its results
    page.locator(PICK).select_option(str(ids[0]))
    page.wait_for_url(lambda now: "q=mfa" in now and f"tenant={ids[0]}" in now)
