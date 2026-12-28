"""Appearance on My account (static/appearance.js): the preview wears the look being chosen, the page keeps the saved
one until Save, and Cancel puts the choices back."""

from __future__ import annotations

import pytest
import screenshots
from playwright.sync_api import expect

from tests.browser.test_pages import _axe
from tests.conftest import PASSWORD, make_user

COLOUR = "([el, name]) => getComputedStyle(el).getPropertyValue(name).trim()"


@pytest.mark.parametrize("width", [390, 1366])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_preview_changes_before_save_and_the_page_does_not(browser, cfg, db, width, scheme):
    make_user(db, "staff", all_tenants=True)
    with (
        screenshots.Server(cfg) as server,
        browser.new_context(viewport={"width": width, "height": 844}, color_scheme=scheme) as context,
    ):
        server.beat()
        screenshots.sign_in(context, server.url, "staff", PASSWORD)
        page = context.new_page()
        page.goto(f"{server.url}/account")
        root, preview = page.locator("html"), page.locator("#look-preview")
        cancel, state = page.get_by_role("button", name="Cancel"), page.locator("#appearance-state")

        def colour(where, name):
            return page.evaluate(COLOUR, [where.element_handle(), name])

        before = {name: colour(root, name) for name in ("--bg", "--accent", "--sidebar")}
        assert {name: colour(preview, name) for name in before} == before
        expect(cancel).to_be_hidden()
        row = page.locator("#appearance .colours")
        height = row.evaluate("e => e.offsetHeight")

        other = "Dark" if scheme == "light" else "Light"
        page.get_by_role("radio", name=other, exact=True).check()
        page.get_by_role("radio", name="Bottle green").check()
        page.get_by_role("radio", name="Compact").check()
        page.get_by_role("radio", name="Roomy").check()
        expect(state).to_have_text(f"Not saved yet: Compact, Roomy rows, {other}, Bottle green.")
        expect(preview).to_have_attribute("aria-label", f"Preview: Compact, Roomy rows, {other}, Bottle green")
        assert all(colour(preview, name) != value for name, value in before.items())
        assert {name: colour(root, name) for name in before} == before
        assert row.evaluate("e => e.offsetHeight") == height
        assert not _axe(page)

        cancel.click()
        expect(cancel).to_be_hidden()
        expect(page.get_by_role("radio", name="Harbour")).to_be_checked()
        expect(page.get_by_role("radio", name="Modern")).to_be_focused()
        assert {name: colour(preview, name) for name in before} == before

        page.get_by_role("radio", name=other, exact=True).check()
        page.get_by_role("radio", name="Bottle green").check()
        wanted = {name: colour(preview, name) for name in before}
        page.locator("#appearance").get_by_role("button", name="Save").click()
        expect(state).to_contain_text(f"Saved: Modern, Standard rows, {other}, Bottle green.")
        expect(page.locator("#appearance-h")).to_be_focused()
        assert {name: colour(root, name) for name in before} == wanted
