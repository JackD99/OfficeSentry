"""Report search (reportSearch in static/tables.js): the short forms technicians type find the report they mean
first, on the Reports page and in the picker above a report, and clearing the search puts every report back. A
question finds its report too, or the closest ones. And the Reports page's groups, which fold on a phone
(static/library.js), and the line that says what a report shows."""

from __future__ import annotations

from contextlib import closing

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
# Each one's name alone, not what follows it (that it needs a licence, that it's new).
VISIBLE = """els => els.filter(e => !e.hidden && e.offsetParent)
    .map(e => (e.querySelector('.title') || e.querySelector('a') || e).firstChild.textContent.trim())"""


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
    section = page.locator(".lib-area", has=page.get_by_role("heading", name="Mailboxes"))
    every = section.locator("h2 .n").text_content()
    page.locator('[data-report-search="library"]').fill("mailbox size")
    assert int(section.locator("h2 .n").text_content()) == section.locator("[data-name]:not([hidden])").count()
    page.locator('[data-report-search="library"]').fill("")
    expect(section.locator("h2 .n")).to_have_text(every)


def test_a_question_finds_its_report_or_the_closest(page):
    url, _ = page.portal
    page.goto(f"{url}/reports")
    box, near = page.locator('[data-report-search="library"]'), page.locator("[data-near]")
    for asked, report in {
        "who hasn't used their licence": "Licence waste",
        "Who hasn\u2019t used their licence?": "Licence waste",
        "how big are mailboxes": "Mailbox size",
        "which computers need replacing": "Laptop replacement plan",
    }.items():
        box.fill(asked)
        assert page.locator(".lib-area [data-name]").evaluate_all(VISIBLE)[0] == report, asked
        expect(near).to_be_hidden()
    # No report has every word: the ones with the most of them, and a line that says so.
    box.fill("mailboxes forwarding purple")
    expect(near).to_be_visible()
    assert "Mail forwarding" in page.locator(".lib-area [data-name]").evaluate_all(VISIBLE)
    box.fill("purple elephants")
    expect(near).to_be_hidden()
    expect(page.locator(".no-match")).to_be_visible()
    box.fill("")
    expect(page.locator(".no-match")).to_be_hidden()


def test_the_line_under_the_list_says_what_a_report_shows(page):
    url, _ = page.portal
    page.set_viewport_size({"width": 1366, "height": 768})
    page.goto(f"{url}/reports")
    line, link = page.locator(".report-about"), page.locator(".lib-area li a", has_text="Licence waste").first
    link.focus()
    expect(line).to_contain_text("Licence waste")
    page.locator(".lib-area li a", has_text="Mailbox size").first.hover()
    expect(line).to_contain_text("Mailbox size")


def test_groups_fold_on_a_phone(page):
    url, _ = page.portal
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{url}/reports")
    group = page.locator("#area-mailboxes")
    heading = group.locator(".lib-fold")
    expect(heading).to_have_attribute("aria-expanded", "false")
    expect(group.locator("li").first).to_be_hidden()
    heading.click()
    expect(heading).to_have_attribute("aria-expanded", "true")
    expect(group.locator("li").first).to_be_visible()
    page.locator('[data-report-search="library"]').fill("mfa")  # a search opens what it finds
    expect(page.locator("#area-sign-in li:not([hidden])").first).to_be_visible()


def test_a_window_that_was_narrow_shows_the_same_headings(page):
    """Folding puts a button round each heading's words, which stays when the window widens."""
    url, _ = page.portal
    heights = "() => [...document.querySelectorAll('.lib-area h2')].map(e => e.getBoundingClientRect().height)"
    page.set_viewport_size({"width": 1366, "height": 900})
    page.goto(f"{url}/reports")
    before = page.evaluate(heights)
    page.set_viewport_size({"width": 390, "height": 844})
    expect(page.locator("#area-mailboxes .lib-fold")).to_be_visible()
    page.set_viewport_size({"width": 1366, "height": 900})
    expect(page.locator("#area-mailboxes .chev")).to_be_hidden()
    assert page.evaluate(heights) == before


@pytest.fixture
def judged(site):
    """The worker has worked out which reports have nothing to show. Undone after, for the other pages."""
    from officesentry import store
    from officesentry.db import connect
    from officesentry.reports import precomputed, set_aside

    with closing(connect(site[0].cfg.db_path)) as db:
        precomputed.refresh(db, store.get_tenant(db, site[1][0]))
        yield
        db.execute("DELETE FROM summary_cache WHERE kind = ?", (set_aside.KIND,))


def test_reports_with_nothing_to_show_open_with_a_search(page, judged):
    """They're in a closed line at the end (web/report_menu.py), which a search that finds one opens."""
    url, tenant = page.portal
    page.goto(f"{url}/tenants/{tenant}/data/mfa")
    page.locator("#report-switch > summary").click()
    line = page.locator("#report-list .set-aside")
    pim = line.get_by_role("link", name="PIM role activations")
    expect(line.locator("summary")).to_contain_text("with nothing to show")
    expect(pim).to_be_hidden()
    box = page.locator("#report-find")
    box.fill("pim")
    expect(pim).to_be_visible()
    expect(line.locator("summary")).to_have_text("Nothing to show for this client", use_inner_text=True)
    box.fill("mailbox size")
    expect(line).to_be_hidden()
    box.fill("")
    expect(line).to_be_visible()
    expect(pim).to_be_hidden()
    line.locator("summary").click()
    expect(pim).to_be_in_viewport()
    pim.click()
    page.wait_for_url(f"**/tenants/{tenant}/data/pim-activations")
