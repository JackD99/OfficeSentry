"""Every page (pages.py) as a tablet shows it: held upright and on its side, in Modern and in Compact, with the same
audit as test_layout.py, and then with every table that scrolls sideways moved along.

A tablet is where a page has least room for its layout: too wide for the phone's cards, and an open panel or the side
menu takes a third of it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from .conftest import screenshots
from .pages import every_page
from .test_layout import AUDIT, _describe, _screenshot

SCROLLED = (Path(__file__).resolve().parent / "scrolled.js").read_text(encoding="utf-8")
PAGES = every_page()
# An iPad upright, a 13-inch iPad upright, and an iPad on its side. Each layout has the sizes where it's tightest:
# Compact gives the page the whole width at 820, as Modern does, and has its side menu at the other two.
DESIGNS = {"modern": "compare", "compact": "previous"}
TABLETS = {"modern": [(820, 1180), (1032, 1376)], "compact": [(1032, 1376), (1180, 820)]}
SETTLED = (
    "() => document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))"
)


def tablet(site, browser, user: str, design: str):
    """A browser on a tablet, signed in, in one of the layouts."""
    key = (user, "tablet", design)
    if key not in site.contexts:
        width, height = TABLETS[design][0]
        context = browser.new_context(
            viewport={"width": width, "height": height},
            device_scale_factor=1,
            has_touch=True,
            reduced_motion="reduce",
            locale="en-GB",
            timezone_id="Europe/London",
        )
        context.set_default_timeout(60_000)
        if user:
            screenshots.sign_in(context, site.server.url, user, site.passwords[user])
        context.add_cookies([{"name": "officesentry_design", "value": DESIGNS[design], "url": site.server.url}])
        site.contexts[key] = context
    return site.contexts[key]


@pytest.mark.parametrize("spec", PAGES, ids=lambda p: p.name)
def test_a_page_on_a_tablet(spec, open_as, browser, results):
    where = open_as(spec)
    path = "/" + where.url.split("/", 3)[-1]
    found: dict[str, list[dict]] = {}
    shots: dict[str, str] = {}
    for design in DESIGNS:
        page = tablet(where.site, browser, where.user, design).new_page()
        try:
            response = page.goto(where.url, wait_until="load")
            assert response and response.status < 400, f"{where.url} returned {response and response.status}"
            for width, height in TABLETS[design]:
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(150)  # app.js measures the pinned header a tenth of a second after a turn
                page.evaluate(SETTLED)
                problems = page.evaluate(AUDIT, {"desktop": False}) + page.evaluate(SCROLLED)
                if problems:
                    label = f"{design}-{width}"
                    found[label] = problems
                    shots[label] = _screenshot(page, spec, label, problems)
                page.evaluate(
                    "() => document.querySelectorAll('[data-layout-problem]')"
                    ".forEach(e => { e.removeAttribute('data-layout-problem'); e.style.outline = ''; })"
                )
        finally:
            page.close()
    results.append({"page": spec.name, "variant": spec.variant, "path": path, "found": found, "shots": shots})
    assert not found, _describe(spec, path, found)
