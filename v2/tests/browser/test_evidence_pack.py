"""Long evidence packs: the index of sections at the top, the button that comes back to it, and the way back from a
report to the question it was opened from (static/return.js)."""

from __future__ import annotations

import pytest
import screenshots
from playwright.sync_api import expect

# Not covered by the bar that stays at the top of the window.
UNCOVERED = """e => { const r = e.getBoundingClientRect();
  return e.contains(document.elementFromPoint(r.left + 2, r.top + 8)); }"""
IN_VIEW = "e => { const r = e.getBoundingClientRect(); return r.top >= 0 && r.top < innerHeight; }"


@pytest.fixture(params=["laptop", "phone"])
def page(browser, site, request):
    server, ids, passwords = site
    size = {"laptop": (1366, 768), "phone": (390, 844)}[request.param]
    context = browser.new_context(reduced_motion="reduce", viewport={"width": size[0], "height": size[1]})
    screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
    page = context.new_page()
    page.goto(f"{server.url}/tenants/{ids[0]}/evidence/supplier")
    yield page
    context.close()


def test_the_index_goes_to_a_section_and_the_button_comes_back(page):
    index = page.locator("#sections")
    for link in index.locator("li a").all():
        assert page.locator(link.get_attribute("href")).count() == 1
    index.locator('a[href="#section-devices"]').click()
    heading = page.locator("#theme-devices")
    page.wait_for_function(f"() => ({IN_VIEW})(document.querySelector('#theme-devices'))")
    assert heading.evaluate(UNCOVERED)
    back = page.locator(".to-index a")
    assert back.evaluate(IN_VIEW)
    back.click()
    page.wait_for_function(f"() => ({IN_VIEW})(document.querySelector('#sections-h'))")


@pytest.mark.parametrize("how", ["link", "browser"])
def test_a_report_opened_from_a_question_leads_back_to_it(page, how):
    start = page.url
    row = page.locator(".answer-row.qa:has(.based-on a)").nth(8)
    anchor = row.get_attribute("id")
    link = row.locator(".based-on a").first
    link.scroll_into_view_if_needed()
    top = row.evaluate("e => e.getBoundingClientRect().top")
    link.click()
    page.wait_for_url(lambda url: "/evidence/" not in url)
    bar = page.locator("#return-bar")
    expect(bar).to_be_visible()
    expect(bar).to_have_text("Back to Supplier security questionnaire")
    if how == "link":
        bar.locator("a").click()
    else:
        page.go_back()
    page.wait_for_url(lambda url: url.split("#")[0] == start)
    expect(page.locator(f"#{anchor} .based-on a").first).to_be_focused()
    page.wait_for_function(
        "([id, top]) => Math.abs(document.getElementById(id).getBoundingClientRect().top - top) < 4", arg=[anchor, top]
    )
    # Back on the pack the trip is over: the same report opened another way offers nothing.
    expect(bar).to_be_hidden()
    page.goto(start.split("/evidence/")[0] + "/data/mfa")
    expect(bar).to_be_hidden()


def test_a_link_to_a_place_on_the_page_does_not_fetch_it_again(page):
    """It would lose what's typed and what's open, and drop the keyboard."""
    fetched = []
    page.on("request", lambda r: fetched.append(r.url) if r.resource_type == "fetch" else None)
    page.evaluate("document.querySelector('main').dataset.kept = document.querySelector('#theme-devices').kept = 'yes'")
    page.locator('#sections a[href="#section-devices"]').click()
    page.go_back()
    page.go_forward()
    page.wait_for_timeout(500)
    assert fetched == [] and page.evaluate("document.querySelector('#theme-devices').kept") == "yes"
