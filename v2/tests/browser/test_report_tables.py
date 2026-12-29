"""Report tables used from the keyboard and on a phone: the place kept when the page changes in place, menus a
screen reader can follow, columns moved, and the rows shown a few at a time."""

import contextlib
import re
import time

import pytest
import screenshots
from playwright.sync_api import Error, expect

from tests.browser.test_pages import _axe

FOCUS = """() => { const e = document.activeElement;
  return e.getAttribute('data-focus') || e.textContent.trim().replace(/\\s+/g, ' '); }"""


def _open(browser, site, path, touch=False, **size):
    server, ids, passwords = site
    context = browser.new_context(viewport=size or {"width": 1366, "height": 800}, has_touch=touch, is_mobile=touch)
    screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
    page = context.new_page()
    page.goto(f"{server.url}/tenants/{ids[0]}/data/{path}")
    return context, page


@pytest.fixture
def laptop(browser, site):
    context, page = _open(browser, site, "all-users")
    yield page
    context.close()


@pytest.fixture
def phone(browser, site):
    context, page = _open(browser, site, "all-users?omit=managers&omit=departments", touch=True, width=390, height=844)
    yield page
    context.close()


def _press(page, target, key="Enter"):
    """Press a control with the keyboard and wait for the page's new content."""
    page.evaluate("document.querySelector('main').firstElementChild.dataset.old = '1'")
    target.focus()
    page.keyboard.press(key)
    expect(page.locator("main > [data-old]")).to_have_count(0)


def _headings(page, table="every-account"):
    return [t.replace("\N{NON-BREAKING HYPHEN}", "-") for t in page.locator(f"#tbl-{table} thead th").all_inner_texts()]


def test_the_keyboard_keeps_its_place_through_column_changes(laptop):
    menu = laptop.locator("#columns-every-account")
    menu.locator("summary").focus()
    laptop.keyboard.press("Enter")
    for column, said in (("job-title", "shown"), ("department", "hidden"), ("department", "shown")):
        option = menu.locator(f'[data-focus="col:{column}"]')
        _press(laptop, option)
        assert laptop.evaluate(FOCUS) == f"col:{column}"
        expect(menu).to_have_attribute("open", "")
        expect(laptop.locator("body > .sr-only[role=status]")).to_contain_text(f"{said}. ")
    laptop.keyboard.press("Escape")
    assert laptop.evaluate(FOCUS).startswith("Columns")


def test_the_keyboard_keeps_its_place_through_filters_sorting_and_back(laptop):
    menu = laptop.locator("#filter-every-account")
    menu.locator("summary").focus()
    laptop.keyboard.press("Enter")
    _press(laptop, menu.locator('[data-focus^="out:type/"]').first)
    assert laptop.evaluate(FOCUS).startswith("out:type/")
    assert laptop.locator(":focus").get_attribute("aria-label").startswith("Put back ")
    laptop.keyboard.press("Escape")
    _press(laptop, laptop.locator('[data-focus="sort:name"]').first)
    assert laptop.evaluate(FOCUS) == "sort:name"
    _press(laptop, laptop.locator(".chip").first)  # the filter's chip goes, so its menu's button stands in
    assert laptop.evaluate(FOCUS).startswith("Filter")
    laptop.evaluate("document.querySelector('main').firstElementChild.dataset.old = '1'")
    laptop.go_back()
    expect(laptop.locator("main > [data-old]")).to_have_count(0)
    expect(laptop.locator(".chip")).to_have_count(1)
    expect(laptop.locator(".chip")).to_be_focused()  # Back comes to what was pressed, now it's there again


def test_a_wide_table_keeps_its_sideways_place(laptop):
    laptop.set_viewport_size({"width": 700, "height": 800})
    box = laptop.locator('.table-scroll[data-key="every-account"]')
    box.evaluate("e => { e.scrollLeft = 120; }")
    at = box.evaluate("e => e.scrollLeft")
    assert at > 0
    _press(laptop, laptop.locator('[data-focus="sort:department"]').first)
    assert box.evaluate("e => e.scrollLeft") == pytest.approx(at, abs=40)


@pytest.mark.parametrize("menu", ["columns", "filter"])
def test_open_menus_pass_the_accessibility_checks(laptop, menu):
    details = laptop.locator(f"#{menu}-every-account")
    details.locator("summary").click()
    assert not _axe(laptop)
    _press(laptop, details.locator("[data-focus]").nth(2))
    assert not _axe(laptop)


def test_columns_move_and_a_download_follows(laptop):
    before = _headings(laptop)
    menu = laptop.locator("#columns-every-account")
    menu.locator("summary").click()
    up = menu.locator('[data-focus="up:last-sign-in"]')
    while up.count() and _headings(laptop).index("Last sign-in") > 1:
        _press(laptop, up)
        assert laptop.evaluate(FOCUS) == "up:last-sign-in"
    after = _headings(laptop)
    assert after[:2] == [before[0], "Last sign-in"] and sorted(after) == sorted(before)
    _press(laptop, up)  # first now: no way further, so the keyboard stays on that column
    assert laptop.evaluate(FOCUS) in ("col:last-sign-in", "down:last-sign-in")
    csv = laptop.locator("#t-every-account a", has_text=re.compile("CSV")).get_attribute("href")
    head = laptop.evaluate("url => fetch(url).then(r => r.text())", csv).lstrip("\ufeff").splitlines()[0]
    assert head.replace("Flag,", "").startswith(f"Last sign-in,{before[0]}")
    _press(laptop, menu.get_by_role("link", name="Usual order"))
    assert _headings(laptop) == before


def test_a_phone_shows_rows_a_few_at_a_time(phone):
    table = phone.locator("#tbl-every-account")
    rows = table.locator("tbody tr:visible")
    total = table.locator("tbody tr").count()
    more, every = phone.get_by_role("button", name="Show next 20"), phone.get_by_role("button", name="Show all")
    expect(rows).to_have_count(20)
    expect(every).to_have_text(f"Show all {total} rows")
    more.click()
    expect(rows).to_have_count(40)
    search = phone.locator('input[data-filter="tbl-every-account"]')
    last = table.locator("tbody tr").last.locator("td").first.inner_text().split()[0]
    search.fill(last)
    expect(rows).to_have_count(1)
    expect(every).to_be_hidden()
    expect(more).to_be_hidden()
    badge = phone.locator("#t-every-account .count-badge")
    expect(badge).to_have_text(f"1 of {total}")
    expect(phone.locator("body > .sr-only[role=status]")).to_have_text(f"1 of {total} rows")
    search.fill("nobody by that name")
    expect(phone.locator("body > .sr-only[role=status]")).to_have_text("No matching rows")
    expect(every).to_be_hidden()
    search.fill("example")
    matches = table.locator("tbody tr:not([hidden])").count()
    expect(rows).to_have_count(20)
    expect(every).to_have_text(f"Show all {matches} matches")
    every.click()
    expect(rows).to_have_count(matches)
    search.fill("")  # opening every match didn't open the whole table: it's as it was before the search
    expect(rows).to_have_count(40)


def test_a_failed_update_keeps_the_rows_and_offers_to_try_again(laptop):
    before = _headings(laptop)
    link = laptop.locator('[data-focus="sort:department"]').first
    laptop.route("**/data/all-users?**", lambda route: route.fulfill(status=503, body="busy"))
    link.click()
    bar = laptop.locator(".results-failed")
    expect(bar).to_contain_text("Couldn't apply “Department”")
    assert _headings(laptop) == before and "sort=" not in laptop.url
    laptop.unroute("**/data/all-users?**")
    bar.get_by_role("button", name="Try again").click()
    expect(bar).to_have_count(0)
    expect(laptop.locator('th[aria-sort="ascending"]')).to_contain_text("Department")


def test_a_slow_update_says_so_and_the_newest_wins(laptop):
    held = []
    laptop.route("**/data/all-users?sort=every-account%2Fname**", lambda route: held.append(route))
    laptop.locator('[data-focus="sort:name"]').first.click()
    expect(laptop.locator("#t-every-account .results-state")).to_have_text("Updating results…")
    laptop.locator('[data-focus="sort:department"]').first.click()
    expect(laptop.locator('th[aria-sort="ascending"]')).to_contain_text("Department")
    for route in held:
        with contextlib.suppress(Error):  # the page already gave up on it
            route.continue_()
    laptop.wait_for_timeout(500)
    expect(laptop.locator('th[aria-sort="ascending"]')).to_contain_text("Department")
    expect(laptop.locator(".results-state")).to_have_count(0)
    assert "department" in laptop.url


def test_a_table_is_measured_after_the_last_script(site, contexts):
    """The fonts can come in before the scripts after tables.js have run. What those hide or close up changes what
    fits, so a table measured only then kept its narrower columns, and the page a gap under it."""
    server, ids, _ = site
    page = contexts("demo", "laptop", "light").new_page()

    def late(route):
        time.sleep(0.6)  # the fonts are in by now
        route.continue_()

    page.route("**/static/compare.js*", late)
    try:
        page.goto(f"{server.url}/tenants/{ids[0]}/data/mfa")
        page.wait_for_load_state("networkidle")
        # Without the sentence above it: that can take a line less when "Refresh now" comes in beside it.
        height = "document.body.scrollHeight - document.querySelector('.report-says').offsetHeight"
        state = f"[document.querySelector('#t-accounts-with-a-gap .table-scroll').className, {height}]"
        opened = page.evaluate(state)
        page.evaluate("window.dispatchEvent(new Event('resize'))")  # measures every table again
        assert opened == page.evaluate(state)
    finally:
        page.close()
