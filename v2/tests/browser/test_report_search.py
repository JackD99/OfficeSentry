"""Report search (reportSearch in static/tables.js): the short forms technicians type find the report they mean
first, on the Reports page and in the picker above a report, and clearing the search puts every report back. And the
Reports page's jobs, which fold to two lines (static/library.js)."""

from __future__ import annotations

import pytest
import screenshots
from playwright.sync_api import expect

# What was typed, and the report that has to come first.
FIRST = {
    "CA sessions": "Conditional Access coverage",  # by the name of a report that's on its page
    "CA changes": "Conditional Access coverage",
    "ca": "Conditional Access coverage",
    "PIM": "PIM role activations",
    "  mFa ": "MFA coverage",
    "Entra": "All users",
    "EXO": "Mail forwarding",
    "exo quota": "Mailbox size",
    "condit": "Conditional Access coverage",
    "forwarding": "Mail forwarding",
}
VISIBLE = (
    "els => els.filter(e => !e.hidden && e.offsetParent).map(e => (e.querySelector('.title') || e).textContent.trim())"
)


@pytest.fixture
def page(browser, site):
    server, ids, passwords = site
    context = browser.new_context(reduced_motion="reduce", viewport={"width": 1366, "height": 768})
    screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
    page = context.new_page()
    page.portal = (server.url, ids[0])
    yield page
    context.close()


def _check(page, box, items):
    before = page.locator(items).evaluate_all(VISIBLE)
    for typed, first in FIRST.items():
        box.fill(typed)
        assert page.locator(items).evaluate_all(VISIBLE)[0] == first, typed
    box.fill("pim")  # the title first, then the report whose own words name it
    assert page.locator(items).evaluate_all(VISIBLE)[:2] == ["PIM role activations", "Admins and roles"]
    box.fill("")
    assert page.locator(items).evaluate_all(VISIBLE) == before


def test_shorthand_finds_the_report_on_the_reports_page(page):
    url, _ = page.portal
    page.goto(f"{url}/reports")
    box = page.locator('[data-report-search="library"]')
    _check(page, box, "#library [data-name]")
    box.fill("ca sessions")
    box.press("Enter")
    page.wait_for_url("**/across/conditional-access")


def test_shorthand_finds_the_report_in_the_picker(page):
    url, tenant = page.portal
    page.goto(f"{url}/tenants/{tenant}/data/mfa")
    trigger = page.locator("#report-switch > summary")
    expect(trigger).to_have_text("Change report")
    trigger.click()
    box = page.locator("#report-find")
    expect(box).to_be_focused()
    _check(page, box, "#report-list [data-name]")
    # Escape gives the keyboard back to the button, after a search that found nothing too, and the picker opens
    # on every report again.
    box.fill("zzzz")
    expect(page.locator("#report-switch .no-match")).to_be_visible()
    box.press("Escape")
    expect(trigger).to_be_focused()
    trigger.press("Enter")
    expect(box).to_have_value("")
    expect(page.locator("#report-switch .no-match")).to_be_hidden()
    box.fill("CA changes")
    box.press("Enter")
    page.wait_for_url(f"**/tenants/{tenant}/data/conditional-access")


def test_a_sections_count_follows_the_search(page):
    url, _ = page.portal
    page.goto(f"{url}/reports")
    section = page.locator(".lib-area", has=page.get_by_role("heading", name="Email"))
    every = section.locator("h2 .n").text_content()
    page.locator('[data-report-search="library"]').fill("mailbox size")
    assert int(section.locator("h2 .n").text_content()) == section.locator("[data-name]:not([hidden])").count()
    page.locator('[data-report-search="library"]').fill("")
    expect(section.locator("h2 .n")).to_have_text(every)


def test_jobs_take_two_lines_on_a_laptop_and_the_open_one_on_a_phone(page):
    url, _ = page.portal
    page.goto(f"{url}/reports")
    jobs, more = page.locator("#uses a"), page.locator("#uses .uses-more")
    order = jobs.all_text_contents()
    lines = "els => new Set(els.filter(e => e.offsetParent).map(e => e.offsetTop)).size"
    page.set_viewport_size({"width": 800, "height": 700})
    expect(more).to_be_visible()
    # The page lays them out again a moment after its width changes.
    page.wait_for_function(f"() => ({lines})([...document.querySelectorAll('#uses > *')]) === 2")
    more.click()
    expect(more).to_have_attribute("aria-expanded", "true")
    assert page.locator("#uses a:visible").count() == len(order)
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{url}/reports?use=offboarding")
    assert page.locator("#uses a:visible").all_text_contents() == [t for t in order if t.startswith("Has a leaver")]
    more.click()
    assert page.locator("#uses a:visible").all_text_contents() == order
    page.locator("#uses a", has_text="All reports").click()
    page.wait_for_url(f"{url}/reports")
    assert page.locator("#uses a:visible").count() == 1
