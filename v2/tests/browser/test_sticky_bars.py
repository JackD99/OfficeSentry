"""A field near the end of a long form stays above the bar that sticks to the foot of the page."""

from __future__ import annotations

import pytest
import screenshots

# A browser brings the line being typed on into view, so that is what counts in a text area; elsewhere the whole field.
COVERED = """() => { const f = document.activeElement, box = f.getBoundingClientRect();
  const bottom = f.matches('textarea') ? box.top + 28 : box.bottom;
  return bottom - document.querySelector('.sticky-actions').getBoundingClientRect().top; }"""


@pytest.mark.parametrize("path", ["/tenants/{0}/schedules/new", "/reporting/plans/new"])
def test_the_field_being_typed_in_is_not_behind_the_bar(browser, site, path):
    server, ids, passwords = site
    # 390 by 420 is what a phone leaves with its keyboard open.
    with browser.new_context(viewport={"width": 390, "height": 420}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        assert page.goto(f"{server.url}{path.format(ids[0])}").status == 200
        fields = page.locator("form:has(.sticky-actions) :is(input:not([type=hidden]), select, textarea):visible")
        assert fields.count() > 3
        fields.first.focus()
        for _ in range(60):
            page.keyboard.press("Tab")
            if page.evaluate("() => !!document.activeElement.closest('.sticky-actions')"):
                break
            if page.evaluate("() => document.activeElement.matches('input, select, textarea')"):
                assert page.evaluate(COVERED) <= 0, page.evaluate("document.activeElement.outerHTML")
