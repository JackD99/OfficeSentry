"""One menu at every width and in both layouts: the same places in the same order, and what the keyboard does."""

from __future__ import annotations

from contextlib import contextmanager

import pytest
import screenshots
from playwright.sync_api import expect

from tests.browser.test_pages import _axe

MAIN = ["/today", "/upcoming", "/", "/reports"]
MORE = ["/seats", "/bills", "/emails"]
NO_KEY = ["/clients", "/today", "/upcoming", "/reports", "/bills"]  # may have no shortcut, which marks the rest
ORDER = [*MAIN, *MORE]


@contextmanager
def signed_in(browser, site, layout, width, height=844):
    server, ids, passwords = site
    with browser.new_context(viewport={"width": width, "height": height}, reduced_motion="reduce") as context:
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        page = context.new_page()

        def save(path: str, **fields) -> None:
            page.goto(server.url + "/account")
            page.evaluate(
                """async ([path, fields]) => { const token = document.querySelector('input[name=csrf_token]').value;
                await fetch(path, {method: 'POST', body: new URLSearchParams({csrf_token: token, ...fields})}); }""",
                [path, fields],
            )

        save("/design", to=layout, next="/")
        try:
            yield page, server.url, ids, save
        finally:  # the site is shared by every test
            save("/account/home", home="today")
            save("/design", to="compare", next="/")


def _places(page) -> list[str]:
    links = page.locator(".nav:visible a[data-go], " + ", ".join(f".nav:visible a[href='{p}']" for p in NO_KEY))
    return links.evaluate_all("els => els.filter(e => e.getClientRects().length).map(e => e.getAttribute('href'))")


@pytest.mark.parametrize("layout", ["compare", "previous"])
def test_the_same_places_in_the_same_order_at_every_width(browser, site, layout):
    with signed_in(browser, site, layout, 1366) as (page, url, _, save):
        save("/account/home", home="clients")  # "Home" beside Planning, which opens on it
        longest = ["/today", "/clients", "/", "/reports", *MORE, "/admin/settings"]
        for width in (320, 390, 640, 641, 720, 960, 961, 1025, 1064, 1121, 1279, 1280, 1366):
            page.set_viewport_size({"width": width, "height": 844})
            page.goto(url + "/upcoming")
            page.evaluate("document.fonts.ready")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            opens = page.locator(".mobile-bar > summary:visible, .more-nav > summary:visible")
            if opens.count():
                if width > 640:  # every label in the bar is whole, and nothing in it runs into the next thing
                    ends = page.locator(".topbar > *:visible, .bar-nav > *:visible").evaluate_all(
                        "els => els.filter(e => !e.matches('.bar-nav')).map(e => e.getBoundingClientRect())"
                        ".sort((a, b) => a.left - b.left).map(r => [r.left, r.right])"
                    )
                    assert all(a[1] <= b[0] + 0.5 for a, b in zip(ends, ends[1:], strict=False)), (width, ends)
                opens.click()
                expect(page.locator(".menu-panel:visible, .phone-panel:visible")).to_have_count(1)
                # menu.js moves it inside the window just after it opens (a closed one measures nought)
                page.wait_for_function(
                    "() => [...document.querySelectorAll('details[open] > :is(.menu-panel, .phone-panel)')]"
                    ".map(e => e.getBoundingClientRect()).every(r => r.left >= 0 && r.right <= innerWidth)"
                )
            assert _places(page) == longest, width


@pytest.mark.parametrize("layout", ["compare", "previous"])
@pytest.mark.parametrize("width", [390, 641, 1064, 1366])
def test_find_reports_settings_and_appearance_and_come_back(browser, site, layout, width):
    """Section 33's first check: find them, see which client is open, and return with focus where it was."""
    with signed_in(browser, site, layout, width) as (page, url, ids, _):
        page.goto(f"{url}/tenants/{ids[0]}/findings")
        name = page.locator("h1").inner_text()
        phone, rail = width == 390, layout == "previous" and width > 960
        menu = page.locator(".mobile-bar > summary" if phone else ".account-menu > summary >> visible=true")
        if phone or rail:
            shown = page.locator(".bar-client" if phone else ".sidebar .nav-client")
            expect(shown).to_contain_text(name)
        menu.focus()
        page.keyboard.press("Enter")
        appearance = page.get_by_role("link", name="Appearance")
        expect(appearance).to_be_visible()
        page.keyboard.press("Escape")
        expect(appearance).to_be_hidden()
        expect(menu).to_be_focused()
        if phone:
            menu.click()
        elif width == 641:
            page.locator(".more-nav > summary").click()
        expect(page.locator(".nav").get_by_role("link", name="Settings")).to_be_visible()
        page.locator(".nav").get_by_role("link", name="Reports", exact=True).click()
        expect(page).to_have_url(url + "/reports")
        page.go_back()
        expect(page.locator("h1")).to_have_text(name)
        expect(page.locator("details.menu[open], .mobile-bar[open]")).to_have_count(0)


def test_only_one_menu_opens_and_more_keeps_its_place(browser, site):
    with signed_in(browser, site, "compare", 1366) as (page, url, _, _save):
        page.goto(url + "/emails")
        more, mine = page.locator(".more-nav > summary"), page.locator(".topbar .account-menu > summary")
        line = more.evaluate("el => getComputedStyle(el).boxShadow")
        assert line != "none"  # the open page is under More
        more.click()
        assert more.evaluate("el => getComputedStyle(el).boxShadow") == line  # still, and it's filled as well
        expect(page.locator(".more-nav a.active")).to_contain_text("Email reports")
        mine.focus()
        page.keyboard.press("Enter")
        expect(page.locator(".topbar details[open]")).to_have_count(1)
        assert not _axe(page)
        # Tabbing on from the last thing in it closes it.
        page.locator(".account-menu .links button").focus()
        page.keyboard.press("Tab")
        if page.evaluate("!!document.activeElement.closest('.account-menu')"):  # the update note, when there is one
            page.keyboard.press("Tab")
        expect(page.locator(".topbar details[open]")).to_have_count(0)


def test_the_phone_menu_sets_the_page_aside(browser, site):
    with signed_in(browser, site, "compare", 390, 600) as (page, url, ids, _):
        page.goto(f"{url}/tenants/{ids[0]}/findings")
        page.evaluate("scrollTo(0, 400)")
        page.wait_for_function("() => scrollY === 400")
        menu = page.locator(".mobile-bar")
        menu.locator("summary").first.click()
        expect(page.locator(".content")).to_have_js_property("inert", True)
        for _ in range(40):  # all the way round: never into the page behind
            page.keyboard.press("Tab")
            assert page.evaluate(
                "document.activeElement === document.body || !!document.activeElement.closest('.mobile-bar')"
            )
        page.mouse.move(200, 400)
        page.mouse.wheel(0, 2000)
        last = menu.get_by_role("button", name="Sign out")
        expect(last).to_be_in_viewport()
        assert page.evaluate("scrollY") == 400
        assert not _axe(page)
        page.keyboard.press("Escape")
        expect(page.locator(".content")).to_have_js_property("inert", False)
        expect(menu.locator("summary").first).to_be_focused()
        # It opens where you are, and search goes back to Menu when it's put away.
        page.set_viewport_size({"width": 390, "height": 420})
        page.goto(url + "/emails")
        menu.locator("summary").first.click()
        expect(menu.locator(".nav a.active")).to_be_in_viewport()
        menu.locator(".nav-search-btn").click()
        page.keyboard.press("Escape")
        expect(menu.locator("summary").first).to_be_focused()
        # Turned on its side the phone has the bar instead, and nothing stays set aside.
        menu.locator("summary").first.click()
        page.set_viewport_size({"width": 844, "height": 390})
        expect(page.locator(".content")).to_have_js_property("inert", False)
        expect(page.locator(".bar-nav")).to_be_visible()


def test_a_folded_entry_shows_its_name(browser, site):
    with signed_in(browser, site, "previous", 1366, 700) as (page, url, _, _save):
        page.goto(url + "/reports")
        page.locator("[data-fold]").click()
        entry = page.locator(".sidebar .nav a[href='/upcoming']")
        name = entry.locator("span").first
        expect(entry).to_have_accessible_name("Planning")
        assert name.bounding_box()["width"] < 2
        entry.hover()
        assert name.bounding_box()["width"] > 40 and name.bounding_box()["x"] > 55
        page.keyboard.press("Escape")
        assert name.bounding_box()["width"] < 2
        page.mouse.move(900, 400)
        page.locator(".sidebar .nav a[href='/today']").focus()
        page.keyboard.press("Tab")
        expect(entry).to_be_focused()
        assert name.bounding_box()["width"] > 40
        assert abs(name.bounding_box()["y"] - entry.bounding_box()["y"]) < 12
        assert not _axe(page)
        page.reload()  # it stays folded
        expect(page.locator("html")).to_have_class("menu-folded")
        page.locator("[data-fold]").click()


@pytest.mark.parametrize("width", [320, 390, 1366])
def test_the_links_between_a_places_pages_stay_on_one_line(browser, site, width):
    with signed_in(browser, site, "compare", width) as (page, url, _, _save):
        page.goto(url + "/changes")  # the last of them, so on a phone the row has to scroll to show it
        page.evaluate("document.fonts.ready")
        row, here = page.locator(".places"), page.locator(".places a.active")
        assert len(set(row.locator("a").evaluate_all("els => els.map(e => e.offsetTop)"))) == 1
        expect(here).to_have_text("What changed")
        expect(here).to_be_in_viewport(ratio=0.99)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not _axe(page)
