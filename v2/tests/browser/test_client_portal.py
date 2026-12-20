"""Preview in a real browser, including CSRF on entry and exit and the small screen controls."""

import pytest

from .conftest import THEMES, VIEWPORTS
from .test_pages import _axe, _check_width


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("viewport", list(VIEWPORTS))
def test_client_preview(site, contexts, viewport, theme):
    server, ids, _ = site
    page = contexts("demo", viewport, theme).new_page()
    path = server.url + f"/tenants/{ids[0]}/client-portal"
    try:
        assert page.goto(path).status == 200
        assert not _check_width(page)
        if viewport == "laptop":
            assert not _axe(page)
        page.get_by_role("button", name="See as this client").click()
        page.wait_for_url(server.url + f"/tenants/{ids[0]}")
        assert page.get_by_role("link", name="Open your monthly review").is_visible()
        assert not page.locator('form[action$="/reply"]').count()
        assert not _check_width(page)
        page.get_by_role("button", name="Back to staff").click()
        page.wait_for_url(path)
        assert page.get_by_role("button", name="See as this client").is_visible()
    finally:
        if page.locator('form[action="/client-portal/exit"]').count():
            page.locator('form[action="/client-portal/exit"] button').click()
        page.close()
