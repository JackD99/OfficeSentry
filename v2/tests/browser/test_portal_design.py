"""Staff design switches and a filtered client list."""

import pytest
import screenshots
from playwright.sync_api import expect

from officesentry import store
from tests.browser.test_pages import _axe
from tests.conftest import PASSWORD, make_user


def test_client_search_on_the_clients_page_and_settings(browser, cfg, db, connection_id):
    make_user(db, "staff", all_tenants=True)
    for i in range(12):
        store.create_tenant(db, f"North Dental Group {i:02}", f"north{i}.onmicrosoft.com", connection_id)

    with screenshots.Server(cfg) as server, browser.new_context(viewport={"width": 390, "height": 844}) as context:
        server.beat()
        screenshots.sign_in(context, server.url, "staff", PASSWORD)
        page = context.new_page()
        page.goto(server.url + "/")
        search = page.get_by_role("searchbox", name="Find a client")
        rows = page.locator("#clients-table tbody tr[data-name]")
        last = rows.last
        name = last.locator("td a").first.inner_text()
        search.fill(f"{name.split()[-1]}   NORTH")
        expect(page.locator("#clients-table tbody tr[data-name]:visible")).to_have_count(1)
        expect(last).to_be_visible()
        search.fill("no matching clients")
        expect(page.locator("#t-clients .no-rows")).to_be_visible()

        page.goto(server.url + "/admin/tenants")
        search = page.get_by_role("searchbox", name="Filter clients")
        table = page.locator("table.compare-table")
        expect(table.locator("tr.over-cap").last).to_be_hidden()
        last = table.locator("tr[data-inspect]").last
        name = last.locator("td a").first.inner_text()
        search.fill(f"{name.split()[-1]}   NORTH")
        expect(table.locator("tr[data-inspect]:visible")).to_have_count(1)
        # On a phone the details open only when someone picks a client.
        pick = last.locator("[data-pick]")
        expect(pick).to_have_attribute("aria-pressed", "false")
        pick.click()
        expect(pick).to_have_attribute("aria-pressed", "true")
        expect(page.locator("[data-panel]:visible h2")).to_have_text(name)
        search.fill("no matching clients")
        expect(page.locator("[data-compare] .no-rows")).to_be_visible()
        expect(page.locator("[data-panel]:visible")).to_have_count(0)
        search.fill("")
        expect(table.locator("tr.is-selected")).to_have_count(0)


@pytest.mark.parametrize("layout", ["compare", "previous"])
@pytest.mark.parametrize("width", [390, 1280, 1440])
def test_a_client_is_one_row_and_a_report_shows_one_table(browser, site, width, layout):
    """The list starts on the first screen, a choice shows its own table, and what was hidden comes back."""
    server, ids, passwords = site
    with browser.new_context(viewport={"width": width, "height": 900}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        context.add_cookies([{"name": "officesentry_design", "value": layout, "url": server.url}])
        page = context.new_page()
        page.goto(server.url + "/")
        assert page.locator("#clients-table tbody tr").first.bounding_box()["y"] < 300
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if width > 640:
            page.locator("#client-columns summary").click()
            page.locator("#client-columns").get_by_role("checkbox", name="Waste").uncheck()
            expect(page.locator('#clients-table [data-col="waste"]').first).to_be_hidden()
            page.reload()  # the browser keeps it
            expect(page.locator('#clients-table [data-col="waste"]').first).to_be_hidden()
        page.goto(f"{server.url}/tenants/{ids[0]}/data/mfa")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        shown = page.locator(".table-panel:visible")
        expect(shown).to_have_count(1)
        first = shown.get_attribute("data-table")
        other = page.locator(".table-panel:visible .strip a[href^='#']:not([aria-current])").first
        other.click()
        expect(shown).to_have_count(1)
        assert shown.get_attribute("data-table") != first
        page.go_back()
        expect(page.locator(f'.table-panel[data-table="{first}"]')).to_be_visible()


def test_across_report_details_follow_the_selected_client(browser, site):
    server, _, passwords = site
    with browser.new_context(viewport={"width": 1366, "height": 768}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(server.url + "/across/mfa")
        expect(page.locator("h1")).to_have_text("MFA coverage")
        table = page.locator("#compare-table")
        expect(table.locator("thead th").nth(2)).to_contain_text("Since ")  # beside what's to review
        expect(table.locator("thead th").nth(3)).to_have_text("Users with MFA")
        for width, index, side in ((1366, 1, True), (390, 0, False)):
            page.set_viewport_size({"width": width, "height": 900})
            row = table.locator("tbody tr[data-inspect]").nth(index)
            row.locator("[data-pick]").click()
            expect(row.locator(".picked")).to_be_visible()
            panel = page.locator("[data-panel]:visible")
            expect(panel.locator("h2")).to_have_text(row.locator("td a").first.inner_text())
            expect(panel.locator(".first-rows li")).to_have_count(3)
            # Beside the table on a laptop, in the row under the client on a phone.
            expect(page.locator("tr.inspect-slot")).to_have_count(0 if side else 1)
            flagged = row.locator("td[data-label='To review']").inner_text().strip()
            expect(panel.locator(".btn.primary")).to_contain_text(f"Open {flagged} to review")


def test_a_second_press_closes_the_details_and_the_page_stays_put(browser, site):
    server, _, passwords = site
    with browser.new_context(viewport={"width": 390, "height": 844}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(server.url + "/across/mfa")
        first, second = (page.locator("#compare-table [data-pick]").nth(i) for i in (0, 1))
        assert first.bounding_box()["y"] < 600  # the first client's button is on the first screen
        expect(page.locator("[data-panel]:visible")).to_have_count(0)
        first.click()
        second.scroll_into_view_if_needed()
        before = second.bounding_box()["y"]
        second.click()  # the first client's details close above it
        expect(page.locator("[data-panel]:visible")).to_have_count(1)
        assert abs(second.bounding_box()["y"] - before) < 2
        # Sorting and turning the phone keep the details under their own row.
        page.set_viewport_size({"width": 844, "height": 390})
        row = page.locator("#compare-table tr.is-selected")
        name = row.get_attribute("data-name-label")
        expect(row.locator("+ tr.inspect-slot h2")).to_have_text(name)
        second.click()
        expect(page.locator("[data-panel]:visible")).to_have_count(0)
        expect(second).to_have_attribute("aria-pressed", "false")


def test_sorting_the_comparison_keeps_the_details_under_their_client(browser, site):
    server, _, passwords = site
    with browser.new_context(viewport={"width": 1100, "height": 900}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(server.url + "/across/mfa")
        rows = page.locator("#compare-table tbody tr[data-inspect]")
        rows.nth(0).locator("[data-pick]").click()
        name = rows.nth(0).get_attribute("data-name-label")
        sort = page.locator("#compare-table button.sort", has_text="To review")
        sort.click()
        sort.click()  # fewest first, so the first client moves down
        expect(rows.nth(0)).not_to_have_attribute("data-name-label", name)
        expect(page.locator("#compare-table tr.is-selected + tr.inspect-slot h2")).to_have_text(name)


@pytest.mark.parametrize("width", [320, 390, 640, 641, 790, 791, 1064, 1279, 1280, 1366])
def test_comparison_headings_keep_their_words_whole(browser, site, width):
    server, _, passwords = site
    with browser.new_context(viewport={"width": width, "height": 900}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        for path in ("/across/mfa", "/across/evidence"):
            page.goto(server.url + path)
            page.locator("#compare-table [data-pick]").nth(1).click()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), path
            clipped = page.locator("#compare-table thead th:visible").evaluate_all(
                "cells => cells.filter(c => c.scrollWidth > c.clientWidth + 1).map(c => c.innerText)"
            )
            assert clipped == [], (path, width)


def _choose(page, layout: str) -> None:
    """The demo notice's own way to the layouts: My account, whose choice stays in this browser."""
    page.locator(".demo-bar").get_by_role("link", name="layout").click()
    expect(page.locator("#appearance")).to_be_in_viewport()
    page.locator("#appearance").get_by_text(layout, exact=True).click()
    with page.expect_navigation():
        page.locator("#appearance").get_by_role("button", name="Save").click()
    expect(page.locator("#appearance-state")).to_contain_text(f"Saved: {layout}")


@pytest.mark.parametrize("width", [390, 1366])
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_demo_layout_stays_in_the_browser_and_selects_only_server_rendered_reviews(
    browser, cfg, db, two_tenants, connection_id, width, scheme
):
    # Import here, not during collection. The shared data sets derive dates at import time,
    # and the screenshot site's frozen clock starts only when its fixture runs.
    from officesentry.web import public_demo
    from tests.seed import seed_tenant

    cfg.public_demo = True
    cfg.public_demo_link = "https://officesentry.example"
    db.execute("INSERT INTO settings (key, value) VALUES (?, '1')", (public_demo.MARKER,))
    make_user(db, public_demo.USERNAME, role="analyst", all_tenants=True)
    for tenant_id in two_tenants:
        seed_tenant(db, tenant_id)
    pending = store.create_tenant(db, "Pending", "pending.onmicrosoft.com", connection_id)
    with (
        screenshots.Server(cfg) as server,
        browser.new_context(viewport={"width": width, "height": 844}, color_scheme=scheme) as context,
    ):
        server.beat()
        page = context.new_page()
        page.goto(server.url + "/")
        bar = page.locator(".demo-bar")
        if width == 390:  # one line, with what it means behind it
            assert bar.bounding_box()["height"] < 60
            bar.locator("summary").click()
            expect(bar.get_by_text("Every client here is fictional")).to_be_visible()
        expect(bar.get_by_role("link", name="website")).to_have_attribute("href", "https://officesentry.example")
        expect(page.locator("[data-demo-review]")).to_have_count(1)
        page.goto(server.url + "/across/mfa?group=all")
        target = page.url
        expect(page.locator("#rollup-table")).to_be_visible()
        _choose(page, "Modern")
        page.goto(target)
        expect(page.locator("#compare-table")).to_be_visible()
        expect(page.locator("#rollup-table")).to_have_count(0)  # one table: it holds every figure already
        _choose(page, "Compact")
        page.goto(target)
        expect(page.locator("#rollup-table")).to_be_visible()
        expect(page.locator("#compare-table")).to_have_count(0)

        for layout in ("Modern", "Compact"):
            _choose(page, layout)
            page.goto(server.url + "/")
            review = page.locator("[data-demo-review]")  # the first client that has one, never the one with no data
            expect(review).to_have_count(1)
            assert review.get_attribute("href") in {f"/tenants/{t}/report" for t in two_tenants}
            assert pending not in two_tenants


def test_a_wide_table_says_how_many_columns_are_out_of_sight(browser, site):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": 820, "height": 1180}, reduced_motion="reduce") as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(f"{server.url}/tenants/{ids[0]}/data/conditional-access")
        page.evaluate("document.fonts.ready")
        nav = page.locator(".wide-nav:visible").last
        box = page.locator(".wide-nav:visible + .table-scroll").last
        expect(nav).to_contain_text("to the right")
        left, right = (nav.get_by_role("button", name=f"Show the columns to the {way}") for way in ("left", "right"))
        expect(left).to_have_attribute("aria-disabled", "true")
        expect(box).to_have_attribute("tabindex", "0")
        right.click()
        expect(left).to_have_attribute("aria-disabled", "false")
        box.evaluate("el => el.scrollTo(el.scrollWidth, 0)")
        expect(nav).to_contain_text("to the left")
        expect(right).to_have_attribute("aria-disabled", "true")
        left.click()
        expect(right).to_have_attribute("aria-disabled", "false")
        assert not [p for p in _axe(page) if p]
        page.set_viewport_size({"width": 390, "height": 844})  # rows are cards here: nothing is out of sight
        expect(page.locator(".wide-nav:visible")).to_have_count(0)


def test_a_phone_card_folds_its_later_fields(browser, site):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": 390, "height": 844}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(f"{server.url}/tenants/{ids[0]}/data/all-users")
        more = page.locator(".more-fields:visible").first
        row = page.locator("tr:has(.more-fields:visible)").first
        expect(row.locator("td.extra:visible")).to_have_count(0)
        expect(more).to_have_attribute("aria-expanded", "false")
        more.click()
        expect(more).to_have_attribute("aria-expanded", "true")
        assert row.locator("td.extra:visible").count() >= 2
        expect(row.locator("td.blank:visible")).to_have_count(0)
        # Copying takes the row's values, not the button's words.
        table = row.locator("xpath=ancestor::table").get_attribute("id")
        assert "More details" not in str(page.evaluate("id => window.officeSentryRows(id)", table))


def test_a_report_answers_and_starts_its_list_on_a_phones_first_screen(browser, site):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": 390, "height": 844}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(f"{server.url}/tenants/{ids[0]}/data/secure-score")
        answer = page.locator(".report-says")
        assert "%" in answer.inner_text() and answer.bounding_box()["y"] < 300
        assert page.locator(".has-lead tbody td").first.bounding_box()["y"] < 700
        more = page.locator(".more-actions summary")
        more.click()
        expect(page.locator(".more-actions").get_by_role("link", name="Compare all clients")).to_be_visible()


def test_monthly_review_wraps_long_change_subjects_on_small_phones(browser, site):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": 320, "height": 640}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(f"{server.url}/tenants/{ids[0]}/report")
        page.evaluate("document.fonts.ready")
        page.locator("#changes > summary").click()
        change = page.locator("#changes ul.changes li").first
        expect(change).to_be_visible()
        # A single path component can exceed the usable width of the report.
        change.evaluate("el => el.append(' https://example.invalid/sites/' + 'a'.repeat(100))")
        assert change.evaluate("el => el.scrollWidth <= el.clientWidth")


def test_account_layout_previews_and_folded_menu(browser, site):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": 1366, "height": 900}, color_scheme="light") as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()

        def choose(layout):
            page.goto(server.url + "/account#appearance")
            page.locator(f'#appearance input[value="{layout}"]').check()
            page.locator("#appearance button.primary").click()
            expect(page.locator("html")).to_have_attribute(
                "data-design", {"previous": "compact", "compare": "modern"}[layout]
            )

        def check_picker():
            page.goto(server.url + "/")
            page.locator("#report-switch summary").press("Enter")
            panel = page.locator("#report-switch .report-panel")
            expect(panel).to_be_visible()
            assert panel.evaluate("el => el.getBoundingClientRect().right <= innerWidth")
            assert panel.locator(".picker-list").evaluate("el => el.scrollWidth <= el.clientWidth")
            page.keyboard.press("Escape")
            expect(panel).to_be_hidden()

        choose("previous")
        check_picker()
        page.goto(f"{server.url}/tenants/{ids[0]}/data/mfa")
        expect(page.locator("body")).to_have_css("font-size", "14px")
        assert not _axe(page)
        sort = page.locator("a.sort[data-view]:visible").first
        target = sort.evaluate("link => link.href")
        sort.click()
        expect(page).to_have_url(target)
        page.locator("[data-fold]").click()
        sidebar = page.locator(".sidebar")
        assert sidebar.evaluate("el => el.scrollWidth <= el.clientWidth")
        choose("compare")
        check_picker()


def test_open_menus_and_selection_across_breakpoint(browser, site):
    server, _, passwords = site
    with browser.new_context(viewport={"width": 1366, "height": 900}, color_scheme="light") as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(server.url + "/across/mfa")
        pick = page.locator("[data-compare] [data-pick]").nth(1)
        pick.click()
        for menu in (".account-menu", ".mobile-bar"):
            if menu == ".mobile-bar":
                page.set_viewport_size({"width": 390, "height": 844})
            page.locator(f"{menu} > summary").click()
            assert not _axe(page)
            page.locator(f"{menu} > summary").click()
            expect(pick).to_have_attribute("aria-pressed", "true")


def test_inspection_panel_stays_below_masthead_when_scrolling(browser, site):
    server, _, passwords = site
    with browser.new_context(viewport={"width": 1600, "height": 900}) as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()
        page.goto(server.url + "/across/mfa")
        page.locator("[data-compare] [data-pick]").first.click()
        panel = page.locator(".inspect-side.is-pinned")
        expect(panel).to_be_visible()
        # Give the short demo table enough room to scroll without triggering the long-list layout.
        page.locator("[data-compare] table").first.evaluate("table => table.style.height = '150vh'")
        start = panel.bounding_box()["y"]
        offset = panel.evaluate("el => parseFloat(getComputedStyle(el).top)")
        for distance in (100, 350):
            page.evaluate("y => window.scrollTo({top: y, behavior: 'instant'})", start + distance)
            assert abs(panel.bounding_box()["y"] - offset) < 1
