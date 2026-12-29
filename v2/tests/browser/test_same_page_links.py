"""A link to a place on the same page moves there and changes nothing else: what's typed and not saved stays."""

from __future__ import annotations

import screenshots

from officesentry import month_end


def test_unsaved_commentary_survives_a_link_on_the_page(browser, site):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": 1366, "height": 768}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(f"{server.url}/reporting/{month_end.current_period('UTC')}/{ids[0]}/evidence")
        commentary = page.locator("textarea[name=commentary]")
        commentary.fill("Typed, not saved")
        address = page.url
        fetched = []
        page.on("request", lambda r: fetched.append(r.url) if r.url.split("#")[0] == address else None)
        # The page's own links to a place on it (#approve, #changed) only show once a month is approved.
        page.evaluate("""() => { const a = document.createElement('a'); a.href = '#notes'; a.id = 'to-findings';
          a.textContent = 'Findings'; document.querySelector('main').prepend(a); }""")
        page.locator("#to-findings").click()
        page.go_back()
        page.go_forward()
        page.wait_for_timeout(500)
        assert commentary.input_value() == "Typed, not saved" and fetched == []
