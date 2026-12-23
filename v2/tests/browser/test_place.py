"""Your place on a page (static/place.js): kept on the way back from a client."""

from __future__ import annotations

import pytest
import screenshots
from playwright.sync_api import expect

from officesentry import store
from tests.conftest import make_user


@pytest.fixture
def demo(browser, cfg, db, two_tenants, connection_id):
    from officesentry.web import public_demo
    from tests.seed import seed_tenant

    cfg.public_demo = True
    cfg.public_demo_link = "https://officesentry.example"
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (public_demo.MARKER,))
    make_user(db, public_demo.USERNAME, role="analyst", all_tenants=True)
    for tenant_id in two_tenants:
        seed_tenant(db, tenant_id)
    for i in range(8):
        store.create_tenant(db, f"North Dental Group {i}", f"north{i}.onmicrosoft.com", connection_id)
    with screenshots.Server(cfg) as server:
        server.beat()
        yield server.url


def _choose(page, url: str, layout: str) -> None:
    """Pick a layout where the demo's visitor does: on My account, for this browser alone."""
    page.goto(url + "/account")
    page.locator("#appearance").get_by_text(layout, exact=True).click()
    with page.expect_navigation():
        page.locator("#appearance").get_by_role("button", name="Save").click()


@pytest.mark.parametrize("width", [390, 1366])
def test_back_from_a_client_finds_the_same_client_sort_search_and_place(browser, demo, width):
    with browser.new_context(viewport={"width": width, "height": 700}) as context:
        page = context.new_page()
        _choose(page, demo, "Modern")
        page.goto(demo + "/")
        rows = page.locator("#compare-table tr[data-inspect]:visible")
        page.get_by_role("searchbox", name="Filter clients").fill("north")
        expect(rows).to_have_count(8)
        row = rows.nth(5)
        name = row.get_attribute("data-name-label")
        row.locator("[data-pick]").click()
        link = row.locator("td a").first
        link.scroll_into_view_if_needed()
        scroll = page.evaluate("scrollY")
        link.click()
        expect(page.locator("h1")).to_have_text(name)
        page.go_back()
        expect(page.locator("#compare-table tr.is-selected")).to_have_attribute("data-name-label", name)
        expect(rows).to_have_count(8)
        expect(page.get_by_role("searchbox", name="Filter clients")).to_have_value("north")
        expect(page.locator("#compare-table tr.is-selected td a").first).to_be_focused()
        page.wait_for_function("y => Math.abs(scrollY - y) < 40", arg=scroll)
