"""The folded parts of a person's page: a link to one opens it, wherever it is, and paper gets all of them."""

from __future__ import annotations

import screenshots

CLOSED = "() => [...document.querySelectorAll('main details:not([open]):not(.menu)')].length"
IS_OPEN = "id => { const e = document.getElementById(id); return !!e.closest('details').open && e.checkVisibility(); }"


def test_links_open_a_part_and_printing_opens_them_all(browser, site):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": 390, "height": 844}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        address = f"{server.url}/tenants/{ids[0]}/users/u1"
        page.goto(address)
        folded = page.evaluate(CLOSED)
        assert folded > 5
        page.locator("#answer a[href='#part-mfa']").click()
        assert page.evaluate(IS_OPEN, "part-mfa")

        # One with nothing in it is inside the last line, and its link opens that.
        empty = page.evaluate("() => document.querySelector('.nothing-in section').id")
        assert not page.evaluate(IS_OPEN, empty)
        page.goto(f"{address}#{empty}")
        page.wait_for_function(IS_OPEN, arg=empty)

        page.goto("about:blank")
        page.goto(address)
        page.evaluate("() => dispatchEvent(new Event('beforeprint'))")
        assert page.evaluate(CLOSED) == 0
        page.evaluate("() => dispatchEvent(new Event('afterprint'))")
        assert page.evaluate(CLOSED) == folded
        page.locator("[data-open-all]").click()
        assert page.evaluate("() => [...document.querySelectorAll('.folds .part')].every(d => d.open)")
