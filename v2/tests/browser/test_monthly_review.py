"""The monthly review as a client reads it in a browser: every download in one menu, reading sizes,
and a cover that fits a phone."""

from __future__ import annotations

import pytest
import screenshots
from playwright.sync_api import expect

SMALLEST = """() => Math.min(...[...document.querySelectorAll('body *')]
  .filter(e => e.offsetParent && [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()))
  .map(e => parseFloat(getComputedStyle(e).fontSize)))"""
# Counted by where each piece starts: a name that may break after a dot is several pieces on one line.
LINES = """e => { const r = document.createRange(); r.selectNodeContents(e);
  return new Set([...r.getClientRects()].map(p => Math.round(p.top))).size; }"""
# A chart's words, as tall as they come out once it has shrunk to the screen.
CHART_WORDS = """() => Math.min(...[...document.querySelectorAll('svg.chart text')]
  .map(t => parseFloat(getComputedStyle(t).fontSize) * t.getScreenCTM().a))"""
SIDEWAYS = "() => document.documentElement.scrollWidth - innerWidth"


@pytest.mark.parametrize("width", [320, 390, 1366])
def test_the_review_reads_well_on_screen(browser, site, width):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": width, "height": 844}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(f"{server.url}/tenants/{ids[0]}/report")
        # The detail is closed until it's wanted, and reads as well once it's open.
        assert page.locator("details.part").count() > 4 and not page.locator("details.part[open]").count()
        page.evaluate("document.querySelectorAll('details.part').forEach(d => { d.open = true; })")
        assert page.evaluate(SMALLEST) >= 12
        assert page.evaluate(CHART_WORDS) >= (7 if width == 320 else 9)
        assert page.locator("thead th").first.evaluate("e => getComputedStyle(e).fontSize") == "13px"
        for value in page.locator(".cover-meta dd").all():
            assert value.evaluate(LINES) == 1, value.inner_text()
        expect(page.locator(".toolbar .button.primary")).to_have_text("Download")
        formats = page.locator(".more-formats")
        expect(formats.locator(".formats")).to_be_hidden()
        formats.locator("> summary").press("Enter")
        expect(formats.locator(".pdf-part > button strong")).to_have_text(["Summary", "Detailed"])
        expect(formats.locator(".formats > a strong")).to_have_text(["XLSX", "CSV"])
        box = formats.locator(".formats").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= width and page.evaluate(SIDEWAYS) == 0
        # What staff write is apart from what the client gets too.
        expect(page.locator(".toolbar")).not_to_contain_text("Review and annotate")
        expect(page.locator(".staff-bar")).to_contain_text("Staff only")


def test_a_link_to_the_detail_opens_it(browser, site):
    """An address from an email, a bookmark or the page itself leads to something that's closed."""
    server, ids, passwords = site
    with browser.new_context(viewport={"width": 390, "height": 844}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(f"{server.url}/tenants/{ids[0]}/report")
        link = page.locator('#decide a[href^="#check-"]').first
        check = page.locator(link.get_attribute("href"))
        expect(check).to_be_hidden()
        link.click()
        expect(check).to_be_visible()
        page.goto(f"{server.url}/tenants/{ids[0]}/report#licences")
        page.reload()
        expect(page.locator("#licences")).to_have_attribute("open", "")
