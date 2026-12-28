"""The row of choices above a report's rows: every number on it is how many rows its link leaves."""

from __future__ import annotations

import re

import pytest

from tests.conftest import login, make_user
from tests.seed import seed_tenant

REPORTS = ("mfa", "devices", "admins", "licences", "forwarding", "inactive")


def _choices(page: str) -> list[tuple[str, int]]:
    bar = page[page.index('class="strip"') :]
    bar = bar[: bar.index("</nav>")]
    out = []
    for tag, inside in re.findall(r"<a ([^>]*)>(.*?)</a>", bar, re.S):
        href = re.search(r'href="([^"]+)"', tag).group(1).replace("&amp;", "&")
        n = re.search(r'class="n">([\d,]+)<', inside)
        if n:
            out.append((href, int(n.group(1).replace(",", ""))))
    return out


def _rows(page: str, slug: str) -> int:
    """How many rows a table says it has, from its heading."""
    section = page[page.index(f'id="t-{slug}"') :]
    return int(re.search(r'class="count-badge"[^>]*>\s*([\d,]+)', section).group(1).replace(",", ""))


@pytest.mark.parametrize("key", REPORTS)
def test_every_number_is_the_rows_it_opens(client, db, two_tenants, key):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    where = f"/tenants/{alpha}/data/{key}"
    page = client.get(where).get_data(as_text=True)
    if 'class="strip"' not in page:
        pytest.skip("one table, nothing to choose between")
    choices = _choices(page)
    assert choices
    for href, n in choices:
        address, _, slug = href.partition("#t-")
        opened = client.get(address or where).get_data(as_text=True)
        assert _rows(opened, slug) == n, href


def test_one_choice_is_marked_and_every_table_is_on_the_page(client, db, two_tenants):
    """The script hides all but one table; without it, and on paper, they're all there."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/data/devices").get_data(as_text=True)
    bar = page[page.index('class="strip"') :]
    assert bar[: bar.index("</nav>")].count('aria-current="true"') == 1
    panels = re.findall(r'<div class="table-panel[^>]*>', page)
    assert len(panels) > 1 and not any("hidden" in p for p in panels)
