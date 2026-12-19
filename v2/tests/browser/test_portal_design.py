"""Staff design switches and the two views of a filtered client list."""

import screenshots
from playwright.sync_api import expect

from officesentry import store
from tests.browser.test_pages import _axe
from tests.conftest import PASSWORD, make_user


def test_client_search_in_both_tables_and_past_show_all(browser, cfg, db, connection_id):
    make_user(db, "staff", all_tenants=True)
    for i in range(12):
        store.create_tenant(db, f"North Dental Group {i:02}", f"north{i}.onmicrosoft.com", connection_id)

    with screenshots.Server(cfg) as server, browser.new_context(viewport={"width": 390, "height": 844}) as context:
        server.beat()
        screenshots.sign_in(context, server.url, "staff", PASSWORD)
        page = context.new_page()
        for path in ("/", "/admin/tenants"):
            page.goto(server.url + path)
            search = page.get_by_role("searchbox", name="Filter clients")
            table = page.locator("table.compare-table")
            if path == "/admin/tenants":
                expect(table.locator("tr.over-cap").last).to_be_hidden()
            last = table.locator("tr[data-inspect]").last
            name = last.locator("td a").first.inner_text()
            number = name.split()[-1]
            search.fill(f"{number}   NORTH")
            expect(table.locator("tr[data-inspect]:visible")).to_have_count(1)
            expect(last).to_be_visible()
            expect(last.locator("[data-pick]")).to_have_attribute("aria-pressed", "true")
            page.locator(".full-comparison summary").click()
            full = page.locator(".full-comparison tbody tr:visible")
            expect(full).to_have_count(1)
            expect(full).to_contain_text(name)
            search.fill("no matching clients")
            expect(page.locator("[data-compare] .no-rows")).to_be_visible()
            expect(page.locator("[data-panel]:visible")).to_have_count(0)
            search.fill("")
            expect(table.locator("tr.is-selected")).to_be_visible()


def test_across_report_figures_follow_the_selected_client(browser, site):
    server, _, passwords = site
    with browser.new_context(viewport={"width": 1366, "height": 768}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(server.url + "/across/mfa")
        table = page.locator("#compare-table")
        labels = page.locator("#rollup-table thead button").all_text_contents()[1:]
        assert "Fully protected" in labels
        expect(table.locator("thead th")).to_have_text(["Client", *labels, "Inspect"])
        for width, index in ((1366, 1), (390, 0)):
            page.set_viewport_size({"width": width, "height": 768})
            row = table.locator("tbody tr[data-inspect]").nth(index)
            row.locator("[data-pick]").click()
            values = row.locator("td[data-label]:visible").all_inner_texts()
            assert len(values) == len(labels)
            panel = page.locator("[data-panel]:visible")
            expect(panel.locator("h2")).to_have_text(row.locator("td a").first.inner_text())
            expect(panel.locator(".inspect-facts div > span")).to_have_text(labels)
            expect(panel.locator(".inspect-facts strong")).to_have_text(values)
            expect(page.locator("#rollup-table")).to_be_hidden()


def test_switch_keeps_report_view_and_folded_menu_works(browser, site):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": 1366, "height": 900}, color_scheme="light") as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(f"{server.url}/tenants/{ids[0]}/data/mfa")
        filters = page.locator('details[id^="filter-"]').first
        filters.locator("summary").click()
        option = filters.locator("a.opt[data-view]").first
        target = option.evaluate("link => link.href")
        option.click()
        expect(page).to_have_url(target)
        page.locator(".account-menu summary").click()
        page.locator(".account-menu .demo-design").get_by_text("Previous UI").click()
        expect(page.locator("html")).to_have_attribute("data-design", "previous")
        expect(page).to_have_url(target)
        expect(page.locator("body")).to_have_css("font-size", "14px")
        assert not _axe(page)
        sort = page.locator("a.sort[data-view]:visible").first
        target = sort.evaluate("link => link.href")
        sort.click()
        expect(page).to_have_url(target)
        page.locator("[data-fold]").click()
        sidebar = page.locator(".sidebar")
        assert sidebar.evaluate("el => el.scrollWidth <= el.clientWidth")
        sidebar.get_by_role("button", name="Compare and inspect").click()
        expect(page.locator("html")).to_have_attribute("data-design", "compare")
        expect(page).to_have_url(target)


def test_open_menus_and_selection_across_breakpoint(browser, site):
    server, _, passwords = site
    with browser.new_context(viewport={"width": 1366, "height": 900}, color_scheme="light") as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(server.url)
        pick = page.locator("#compare-table [data-pick]").nth(1)
        pick.click()
        for menu in (".more-nav", ".account-menu", ".mobile-bar"):
            if menu == ".mobile-bar":
                page.set_viewport_size({"width": 390, "height": 844})
            page.locator(f"{menu} > summary").click()
            if menu == ".more-nav":
                page.locator(".more-nav a").first.hover()
            assert not _axe(page)
            page.locator(f"{menu} > summary").click()
            expect(pick).to_have_attribute("aria-pressed", "true")


def test_inspection_panel_stays_below_masthead_when_scrolling(browser, site):
    server, _, passwords = site
    with browser.new_context(viewport={"width": 1366, "height": 900}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(server.url)
        panel = page.locator(".inspect-side.is-pinned")
        expect(panel).to_be_visible()
        # Give the short demo table enough room to scroll without triggering the long-list layout.
        page.locator("#compare-table").evaluate("table => table.style.height = '150vh'")
        start = panel.bounding_box()["y"]
        offset = panel.evaluate("el => parseFloat(getComputedStyle(el).top)")
        for distance in (100, 350):
            page.evaluate("y => window.scrollTo({top: y, behavior: 'instant'})", start + distance)
            assert abs(panel.bounding_box()["y"] - offset) < 1
