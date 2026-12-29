"""A comparison across clients keeps a row per client at half-screen and laptop widths, in both layouts."""

import pytest
import screenshots

REPORTS = ("mfa", "admins", "secure-score", "sign-ins", "devices", "subscriptions")
SHAPE = """() => {
  const box = document.querySelector('.table-scroll[class*="fit-"]');
  return {
    cards: getComputedStyle(box.querySelector('thead')).display === 'none',
    beside: !!document.querySelector('[data-compare].is-beside'),
    cut: box.scrollWidth - box.clientWidth,
    page: document.documentElement.scrollWidth - innerWidth,
  };
}"""


@pytest.fixture
def opened(browser, site):
    """The demo admin's page in a layout and a width: opened("previous", 1064)."""
    server, _, passwords = site
    contexts = []

    def start(layout: str, width: int):
        context = browser.new_context(viewport={"width": width, "height": 800}, reduced_motion="reduce")
        contexts.append(context)
        screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
        context.add_cookies([{"name": "officesentry_design", "value": layout, "url": server.url}])
        return context.new_page()

    yield start
    for context in contexts:
        context.close()


@pytest.mark.parametrize(("layout", "width"), [("previous", 1064), ("compare", 1280), ("compare", 1366)])
def test_a_comparison_stays_a_table(opened, site, layout, width):
    page = opened(layout, width)
    for report in REPORTS:
        page.goto(f"{site[0].url}/across/{report}")
        page.evaluate("document.fonts.ready")
        shape = page.evaluate(SHAPE)
        assert not shape["cards"] and shape["cut"] <= 1 and shape["page"] <= 0, (report, shape)


def test_a_wide_comparison_gives_up_the_panel_beside_it_before_its_rows(opened, site):
    page = opened("compare", 1280)
    page.goto(f"{site[0].url}/across/devices")
    assert not page.evaluate(SHAPE)["beside"]
    page.locator("[data-pick]").first.click()
    assert page.locator("tr.inspect-slot .inspect-inline.is-open").count() == 1
    page.set_viewport_size({"width": 1600, "height": 800})  # room for both
    page.wait_for_function("() => document.querySelector('[data-compare].is-beside')")
    assert not page.evaluate(SHAPE)["cards"]


def test_compacts_widest_table_says_what_is_out_of_sight(opened, site):
    page = opened("previous", 1064)
    page.goto(f"{site[0].url}/")
    said = page.locator(".wide-nav span")
    assert "more columns to the right" in said.inner_text()
    page.get_by_role("button", name="Show the columns to the right").click()
    page.wait_for_function("() => document.querySelector('.wide-nav + .table-scroll').scrollLeft > 0")
    first = page.locator("#clients-table tbody td").first.bounding_box()
    assert first["x"] == pytest.approx(page.locator(".wide-nav + .table-scroll").bounding_box()["x"], abs=2)


def test_a_heading_in_the_report_list_is_as_tall_in_any_font(opened, site):
    """The title and its count line up on their letters, so a font that came late made some headings a pixel taller,
    and moved every report below them."""
    page = opened("compare", 1366)
    page.goto(f"{site[0].url}/reports")
    page.evaluate("document.fonts.ready")
    heights = page.evaluate("""() => {
      const title = document.querySelector('.report-columns h2'), count = title.querySelector('.n');
      const fonts = [getComputedStyle(title).fontFamily, 'serif', 'sans-serif', 'monospace'];
      return fonts.flatMap(a => fonts.map(b => {
        title.style.fontFamily = a; count.style.fontFamily = b;
        return title.getBoundingClientRect().height;
      }));
    }""")
    assert max(heights) - min(heights) < 0.1, heights
