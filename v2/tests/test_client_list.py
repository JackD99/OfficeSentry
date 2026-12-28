"""The Clients page's one table: each count above it is a filter that shows exactly the clients it counts, and only
says what the person may open."""

from __future__ import annotations

import re

import pytest

from officesentry import store
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_limited_roles import _limited


@pytest.fixture
def three(db, connection_id):
    ids = [
        store.create_tenant(db, name, f"{name.split()[0].lower()}.onmicrosoft.com", connection_id)
        for name in ("Alpha Ltd", "Bravo Inc", "Charlie plc")
    ]
    db.execute("UPDATE tenants SET consented_at = '2026-01-01T00:00:00Z'")
    seed_tenant(db, ids[0])
    seed_tenant(db, ids[1])
    return ids


def _filters(page: str) -> dict[str, tuple[str, int]]:
    """Each filter's address and the number on it."""
    bar = page[page.index('class="strip') :]
    bar = bar[: bar.index("</nav>")]
    found = re.findall(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', bar, re.S)
    out = {}
    for href, inside in found:
        text = " ".join(re.sub(r"<[^>]+>", " ", inside).split())
        name, _, n = text.rpartition(" ")
        out[name] = (href.replace("&amp;", "&"), int(n))
    return out


def _clients(page: str) -> int:
    return len(re.findall(r'<tr data-name="', page))


def test_each_count_shows_the_clients_it_counts(client, db, three):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/").get_data(as_text=True)
    filters = _filters(page)
    assert filters["All"][1] == 3 == _clients(page)
    assert filters["Critical or high"][1] == 2  # Charlie has never been read
    assert filters["Not up to date"][1] >= 1
    for name, (href, n) in filters.items():
        assert _clients(client.get(href).get_data(as_text=True)) == n, name


def test_a_filter_nobody_offers_shows_everybody(client, db, three):
    make_user(db, "admin")
    login(client, "admin")
    assert _clients(client.get("/?show=nonsense").get_data(as_text=True)) == 3


def test_somebody_who_cannot_see_findings_gets_no_count_of_them(client, db, three):
    _limited(db, "nofindings", {"clients.compare", "reports.tenant"}, tenants=three)
    login(client, "nofindings")
    page = client.get("/?show=urgent").get_data(as_text=True)
    assert "Critical or high" not in _filters(page)
    assert _clients(page) == 3  # and the address alone doesn't tell which clients have some
