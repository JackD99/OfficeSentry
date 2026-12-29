"""The page that asks before deleting history: Cancel goes back to the client's settings, with nothing saved."""

from __future__ import annotations

import screenshots


def test_cancel_goes_back_to_the_clients_settings(browser, site):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": 1366, "height": 768}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(f"{server.url}/tenants/{ids[0]}/overrides")
        row = page.locator("#retention-state-months")
        page.locator("details.fold", has=row).locator("> summary").click()  # its part of the page is folded away
        before = row.inner_text()
        row.get_by_text("Change for this client").click()
        row.locator("[name=state_months]").fill("1")
        row.get_by_role("button", name="Save for this client").click()
        page.get_by_label("Your password").fill(passwords[screenshots.ADMIN])  # changing this asks who you are first
        page.get_by_role("button", name="Confirm and continue").click()
        page.get_by_text("Nothing has been saved yet.").wait_for()
        page.get_by_role("link", name="Cancel").click()
        row.wait_for()
        assert page.url.endswith("#retention-state-months") and row.inner_text() == before
