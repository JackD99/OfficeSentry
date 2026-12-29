"""A row's details in a real browser: going to the next row, opening another from inside, and closing."""

import re

import pytest
import screenshots
from playwright.sync_api import expect

SMALL = [{"width": 1366, "height": 768}, {"width": 390, "height": 844}]


@pytest.fixture(params=SMALL, ids=["laptop", "phone"])
def report(site, browser, request):
    server, ids, passwords = site
    context = browser.new_context(viewport=request.param, reduced_motion="reduce")
    screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
    page = context.new_page()
    page.goto(f"{server.url}/tenants/{ids[0]}/data/mobile-devices")
    yield page
    context.close()


def _title(page):
    return page.locator("#row-sheet #row-title")


def test_the_arrows_and_keys_go_from_row_to_row_and_back_closes(report):
    links = report.locator("a.row-open[data-row]:visible")
    closed = report.url
    first, second = links.nth(0).get_attribute("href"), links.nth(1).get_attribute("href")
    links.nth(0).click()
    expect(_title(report)).to_be_focused()
    assert report.url.endswith(first)
    expect(report.get_by_role("button", name="Previous row")).to_be_disabled()
    report.get_by_role("button", name="Next row").click()
    report.wait_for_url(f"**{second}")
    report.keyboard.press("k")
    report.wait_for_url(f"**{first}")
    report.keyboard.press("j")
    report.wait_for_url(f"**{second}")
    assert report.evaluate("document.querySelector('#row-sheet').scrollWidth <= innerWidth")
    report.go_back()  # one step, however many rows were looked at
    expect(_title(report)).to_be_hidden()
    assert report.url == closed


def test_a_row_inside_the_details_opens_there(report):
    report.locator("a.row-open[data-row]:visible").first.click()
    expect(_title(report)).to_be_focused()  # open, so the address is this row's
    before = report.url
    report.locator("#row-sheet a[data-row]").first.click()
    expect(report).not_to_have_url(before)
    assert re.search(r"\?row=", report.url)
    expect(_title(report)).to_be_focused()
    report.go_back()
    report.wait_for_url(before)
    expect(_title(report)).to_be_visible()
