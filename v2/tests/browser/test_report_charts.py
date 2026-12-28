"""Trend charts on a report: the day named is the day opened, before and after the tables change in place."""

from datetime import date, timedelta

import pytest
import screenshots
from playwright.sync_api import expect

from officesentry.reports import sharepoint, sharepoint_storage

DATED = ("secure-score", "sharepoint-storage", "mailbox-trend")
GB = 1024**3


@pytest.fixture
def daily_storage(monkeypatch):
    """Storage measured daily up to the site's date, growing slowly enough to be forecast a year ahead."""
    last = date(2026, 10, 4)
    gone = {last - timedelta(days=n) for n in (12, 13)}
    points = [(last - timedelta(days=n), (1300 - n * 0.4) * GB) for n in range(100, -1, -1)]
    points = [(d, v) for d, v in points if d not in gone]
    monkeypatch.setattr(sharepoint_storage, "storage_points", lambda snap, area: points)
    monkeypatch.setattr(sharepoint, "storage_points", lambda snap, area: points)
    return [d.isoformat() for d, _ in points]


def _open(browser, site, width=1064, touch=False):
    server, ids, passwords = site
    context = browser.new_context(viewport={"width": width, "height": 900}, has_touch=touch, is_mobile=touch)
    screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
    return context, context.new_page(), f"{server.url}/tenants/{ids[0]}/data/"


def _swap(page, link):
    """Follow an in-place link and wait for the page's new content."""
    page.evaluate("document.querySelector('main').firstElementChild.dataset.old = '1'")
    link()
    expect(page.locator("main > [data-old]")).to_have_count(0)


def _middle(strip):
    strip.scroll_into_view_if_needed()
    box = strip.bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


@pytest.mark.parametrize("report", DATED)
def test_days_still_open_after_the_tables_change_in_place(browser, site, report):
    context, page, base = _open(browser, site)
    with context:
        page.goto(base + report)
        days = page.locator("svg.chart .go")
        before = days.count()
        assert before
        inactive = page.locator("svg.chart [data-day]:not(.go)")
        outside = inactive.count()
        # A short first table has nothing to sort by: the choices over the rows lead to one that has.
        others = page.locator(".table-panel:visible .strip a[href^='#']:not([aria-current])")
        for n in range(others.count()):
            if page.locator("main th a.sort:visible").count():
                break
            others.nth(n).click()
        for _ in range(2):
            _swap(page, page.locator("main th a.sort:visible").first.click)
            assert days.count() == before and inactive.count() == outside
        _swap(page, page.go_back)
        assert days.count() == before
        expect(page.locator(".chart-day")).to_have_count(1)
        query = page.url.split("?")[1].split("#")[0]

        strip = page.locator("svg.chart:visible .go").first
        day = strip.get_attribute("data-day")
        sent = []
        page.on("request", lambda r: sent.append(r.url) if r.is_navigation_request() else None)
        x, y = _middle(strip)
        with page.expect_navigation():
            page.mouse.click(x, y)
        assert len(sent) == 1 and f"on={day}" in page.url  # once, and the sort is still in the address
        assert query in page.url
        expect(page.locator("input#as-it-was")).to_have_value(day)


def test_the_day_named_is_the_day_opened_beside_a_long_forecast(browser, site, daily_storage):
    context, page, base = _open(browser, site)
    with context:
        for view in ("History", "With forecast"):
            for back in (3, 11, 14, 20):  # days before the last, both sides of the missing days
                page.goto(base + "sharepoint-storage")
                page.locator(".chart-views label", has_text=view).click()
                day = (date(2026, 10, 4) - timedelta(days=back)).isoformat()
                strip = page.locator(f'svg.chart:visible [data-day="{day}"]')
                assert "go" in strip.get_attribute("class").split()
                x, y = _middle(strip)
                page.mouse.move(x, y)
                expect(page.locator(".chart-day output")).to_have_text(strip.locator("title").text_content())
                with page.expect_navigation():
                    page.mouse.click(x, y)
                assert page.url.endswith(f"on={day}"), view


def test_on_a_phone_a_tap_picks_a_day_and_the_buttons_step_to_its_neighbours(browser, site, daily_storage):
    context, page, base = _open(browser, site, width=390, touch=True)
    with context:
        page.goto(base + "sharepoint-storage")
        page.locator(".chart-views label", has_text="With forecast").tap()
        days = [s.get_attribute("data-day") for s in page.locator("svg.chart:visible .go").all()]
        strip = page.locator(f'svg.chart:visible [data-day="{days[len(days) // 2]}"]')
        assert strip.bounding_box()["width"] < 2
        url = page.url
        page.touchscreen.tap(*_middle(strip))
        said = page.locator(".chart-day output")
        picked = page.evaluate(
            "t => [...document.querySelectorAll('svg.chart .go')].findIndex(h => h.textContent === t)",
            said.text_content(),
        )
        assert abs(picked - len(days) // 2) <= 1 and page.url == url  # half a pixel a day: near it, not opened
        target = days[picked + 1]
        page.get_by_role("button", name="Day before").tap()
        page.get_by_role("button", name="Day after").tap()
        page.get_by_role("button", name="Day after").tap()
        title = page.locator(f'svg.chart:visible [data-day="{target}"] title').text_content()
        expect(said).to_have_text(title)
        # The choice of view and the days stay after the tables change in place.
        _swap(page, page.locator("main :is(th a.sort, .strip a, .facts a)[data-view]:visible").first.click)
        expect(page.get_by_role("radio", name="With forecast")).to_be_checked()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.touchscreen.tap(*_middle(page.locator(f'svg.chart:visible [data-day="{target}"]')))
        with page.expect_navigation():
            page.get_by_role("button", name="Show this day").tap()
        assert "on=" in page.url


def test_the_arrow_keys_step_along_the_line(browser, site, daily_storage):
    context, page, base = _open(browser, site)
    with context:
        page.goto(base + "sharepoint-storage")
        said = page.locator(".chart-day output")
        last = said.inner_text()
        page.get_by_role("button", name="Day before").focus()
        page.keyboard.press("ArrowLeft")
        page.keyboard.press("ArrowLeft")
        assert said.inner_text() != last
        page.keyboard.press("End")
        assert said.inner_text() == last
        page.keyboard.press("Home")
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowLeft")
        expect(page.get_by_role("button", name="Day before")).to_have_attribute("aria-disabled", "true")


@pytest.mark.parametrize("report", ["secure-score", "sharepoint-storage"])
def test_a_charts_words_can_be_read_on_a_phone(browser, site, report):
    context, page, base = _open(browser, site, width=390, touch=True)
    with context:
        page.goto(base + report)
        sizes = page.locator("svg.chart:visible text").evaluate_all(
            "els => els.map(e => parseFloat(getComputedStyle(e).fontSize) * e.ownerSVGElement.getScreenCTM().a)"
        )
        assert sizes and min(sizes) >= 10
        ends = page.locator("svg.chart:visible text").evaluate_all(
            "els => els.map(e => e.getBoundingClientRect().right - e.closest('.card').getBoundingClientRect().right)"
        )
        assert max(ends) <= 0
