"""Your place on a page (static/place.js): kept on the way back from a client, and across a switch of layout."""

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


def _switch(page, layout: str) -> None:
    brief = page.locator(".demo-brief:not([open]) > summary")
    if brief.is_visible():  # on a phone the notice is one line, and the choice opens from it
        brief.click()
    with page.expect_navigation():
        page.locator(".demo-bar").get_by_role("button", name=layout).press("Enter")


@pytest.mark.parametrize("width", [390, 1366])
def test_a_switch_of_layout_keeps_the_client_the_sort_and_the_focus(browser, demo, width):
    with browser.new_context(viewport={"width": width, "height": 844}) as context:
        page = context.new_page()
        page.goto(demo + "/across/mfa?group=all")
        address = page.url
        _switch(page, "Modern")
        names = page.locator("#compare-table tr[data-inspect]")
        if width > 640:  # a phone's cards have no headings to sort by
            page.locator("#compare-table button.sort", has_text="Client").click()
            page.locator("#compare-table button.sort", has_text="Client").click()
            expect(page.locator("#compare-table th[aria-sort=descending]")).to_have_count(1)
        order = names.evaluate_all("rows => rows.map(r => r.dataset.nameLabel)")
        chosen = names.nth(2).get_attribute("data-name-label")
        names.nth(2).locator("[data-pick]").click()
        expect(page.locator("#compare-table tr.is-selected")).to_have_attribute("data-name-label", chosen)
        for layout in ("Compact", "Modern"):
            _switch(page, layout)
            expect(page).to_have_url(address)
            expect(page.locator(".demo-bar [aria-current]:visible")).to_have_accessible_name(layout)
            expect(page.locator(".demo-bar [aria-current]:visible")).to_be_focused()
        assert names.evaluate_all("rows => rows.map(r => r.dataset.nameLabel)") == order
        expect(page.locator("#compare-table tr.is-selected")).to_have_attribute("data-name-label", chosen)
        # A fresh visit starts afresh.
        page.goto(demo + "/")
        page.goto(address)
        expect(page.locator(f"#compare-table tr.is-selected[data-name-label='{chosen}']")).to_have_count(0)


@pytest.mark.parametrize("width", [390, 1366])
def test_back_from_a_client_finds_the_same_client_sort_search_and_place(browser, demo, width):
    with browser.new_context(viewport={"width": width, "height": 700}) as context:
        page = context.new_page()
        page.goto(demo + "/")
        _switch(page, "Modern")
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
