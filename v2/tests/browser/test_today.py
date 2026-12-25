"""Today with a great many lines, and the lists in a line's menu, which today.js fills in as it's opened."""

from __future__ import annotations

from contextlib import contextmanager

import pytest
import screenshots
from playwright.sync_api import expect

from officesentry import store
from officesentry.checks import RULES
from officesentry.db import utcnow
from tests.conftest import PASSWORD, make_user

CLIENTS, CHECKS = 80, 17
TIMING = "() => performance.getEntriesByType('navigation')[0].toJSON()"
FULL = {"width": 1366, "height": 844}


@contextmanager
def _portal(cfg, db, connection_id, clients):
    """Every finding of these clients is new, and each has a line with a menu."""
    for i in range(clients):
        tenant_id = store.create_tenant(db, f"Client {i:03}", f"client{i}.onmicrosoft.com", connection_id)
        for rule in RULES[:CHECKS]:
            db.execute(
                "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen,"
                " last_seen) VALUES (?, ?, ?, 'high', 'someone', '', ?, ?)",
                (tenant_id, rule.key, f"obj-{rule.key}", utcnow(), utcnow()),
            )
    make_user(db, "admin")
    for i in range(12):
        make_user(db, f"analyst{i}", role="analyst", all_tenants=True)
    with screenshots.Server(cfg) as server:
        server.beat()
        yield server.url


@pytest.fixture
def busy(cfg, db, connection_id):
    """Over a thousand lines."""
    with _portal(cfg, db, connection_id, CLIENTS) as url:
        yield url


@pytest.fixture
def portal(cfg, db, connection_id):
    """A few lines, for what's in a line's menu."""
    with _portal(cfg, db, connection_id, 2) as url:
        yield url


@pytest.fixture
def whole_browser(browser):
    """Chromium as people run it. The light build the other tests use leaves out autofill, which reads every form on a
    page as it arrives, and that's what a thousand forms with lists in them kept busy."""
    whole = browser.browser_type.launch(channel="chromium")
    yield whole
    whole.close()


@pytest.fixture
def today(browser, portal):
    with browser.new_context(viewport=FULL) as context:
        screenshots.sign_in(context, portal, "admin", PASSWORD)
        page = context.new_page()
        page.goto(portal + "/today")
        yield page


def test_a_thousand_lines_are_counted_and_open_as_they_are_asked_for(browser, busy):
    with browser.new_context(viewport=FULL, reduced_motion="reduce") as context:
        screenshots.sign_in(context, busy, "admin", PASSWORD)
        page = context.new_page()
        page.goto(busy + "/today")
        lines = page.locator("#review > .ledger > .ledger-line")
        expect(page.locator("#review .count-badge").first).to_have_text(str(CLIENTS * CHECKS))
        expect(lines).to_have_count(8)
        page.locator("#review").get_by_role("link", name="Show 50 more").click()
        expect(lines).to_have_count(58)
        assert page.locator(".ledger-line select").count() == 0


def test_every_new_line_opens_in_a_few_seconds(whole_browser, busy):
    with whole_browser.new_context(viewport=FULL) as context:
        screenshots.sign_in(context, busy, "admin", PASSWORD)
        page = context.new_page()
        page.goto(busy + "/today?rows=all", timeout=120_000)
        assert page.locator(".ledger-line").count() >= CLIENTS * CHECKS
        assert page.locator(".ledger-line select").count() == 0
        # Ready a few seconds after it arrives. It took half a minute with two lists in every line's menu.
        timing = page.evaluate(TIMING)
        assert timing["loadEventEnd"] - timing["responseEnd"] < 10_000


def test_a_lines_menu_has_its_lists_and_does_what_they_say(today, db):
    line = today.locator(".ledger-line").first
    menu = line.locator(".line-actions")
    menu.locator("summary").press("Enter")
    to, until = menu.get_by_label("Hand to"), menu.get_by_label("Snooze")
    expect(to).to_have_value("")
    expect(until).to_have_value("tomorrow")
    assert to.locator("option").count() == 14  # nobody, admin and the 12 analysts
    menu.locator("summary").click()
    menu.locator("summary").click()  # opened again: still one of each
    expect(menu.locator("select")).to_have_count(2)
    to.select_option("analyst3")
    with today.expect_navigation():
        menu.get_by_role("button", name="Hand on").click()
    held = today.locator(".ledger-line", has_text="Handed to analyst3")
    expect(held).to_have_count(1)
    held.locator(".line-actions summary").click()
    expect(held.get_by_label("Hand to").locator("option:checked")).to_have_text("analyst3")
    held.get_by_label("Snooze").select_option("week")
    with today.expect_navigation():
        held.get_by_role("button", name="Snooze").click()
    assert db.execute("SELECT count(*) FROM findings WHERE snoozed_until IS NOT NULL").fetchone()[0] == 1


def test_a_lines_menu_works_without_script(browser, portal):
    with browser.new_context(viewport=FULL, java_script_enabled=False, reduced_motion="reduce") as context:
        page = context.new_page()
        page.goto(portal + "/login")
        page.fill("input[name=username]", "admin")
        page.fill("input[name=password]", PASSWORD)
        page.press("input[name=password]", "Enter")
        page.wait_for_url(lambda url: "/login" not in url)
        page.goto(portal + "/today")
        menu = page.locator(".ledger-line .line-actions").first
        menu.locator("summary").click()
        menu.get_by_label("Hand to").select_option("analyst3")
        menu.get_by_role("button", name="Hand on").click()
        expect(page.get_by_text("Handed to analyst3.")).to_be_visible()
