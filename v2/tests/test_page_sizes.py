"""Every page stays small with 150 clients: what a page weighs is what a phone waits for.

A page over the limit draws a list of clients, or of something every client has, without a limit of its own. Give the
list its first rows and "Show more" (web/first_rows.py) rather than raising the limit.
"""

from __future__ import annotations

import pytest

from officesentry import month_end
from officesentry.reports.data_reports import REPORTS
from tests import many
from tests.conftest import login, make_user

# Bytes of HTML before it's compressed. On a slowed-down phone, pages under it opened within two seconds.
LIMIT = 600_000
# Every row of every client, for the reports with the most of them. The others are the same page, and slower to test:
# each works out its report for every client.
EVERY_ROW = ("licence-features", "microsoft-deadlines", "site-permissions", "conditional-access", "mfa")
SKIPPED = ("api.", "static", "client_portal.")  # the API pages its answers; a client sees only themselves


@pytest.fixture
def msp(app, client, db, connection_id, monkeypatch):
    """Signed in with 150 clients: the IDs of the clients."""
    ids = many.seed(db, connection_id, monkeypatch)
    make_user(db, "admin")
    login(client, "admin")
    return ids


def _addresses(app, kind: str, tenant_id: int, period: str) -> set[str]:
    """Every page of this kind: "general" (no client or report in its address), "reports" for all clients at once, or
    those of one "client"."""
    fill = {"period": period, "tenant_id": tenant_id, "scheme": "cyber-essentials"}
    found = set()
    for rule in app.url_map.iter_rules():
        args = rule.arguments
        if "GET" not in rule.methods or rule.endpoint.startswith(SKIPPED) or not args <= {*fill, "key"}:
            continue
        if rule.endpoint == "across.rows_index":  # EVERY_ROW
            continue
        if kind != ("reports" if "key" in args and "tenant_id" not in args else "client" if args else "general"):
            continue
        for key in REPORTS if "key" in args else [""]:
            values = {**fill, "key": key}
            found.add(rule.build({a: values[a] for a in args}, append_unknown=False)[1])
    return found


# One client's pages list the same in both layouts.
@pytest.mark.timeout(300)
@pytest.mark.parametrize(
    "kind, layout",
    [
        ("general", "compare"),
        ("general", "previous"),
        ("reports", "compare"),
        ("reports", "previous"),
        ("client", "compare"),
    ],
)
def test_every_page_is_within_its_size(app, client, db, msp, kind, layout):
    db.execute("UPDATE users SET layout = ?", (layout,))
    addresses = _addresses(app, kind, msp[0], month_end.current_period("Europe/London"))
    if kind == "reports":
        addresses |= {f"/across/{key}/rows" for key in EVERY_ROW}
    sizes = {}
    for address in sorted(addresses - {"/logout"}):
        page = client.get(address, follow_redirects=True)
        if page.status_code == 200 and page.mimetype == "text/html":
            sizes[address] = len(page.data)
    assert len(sizes) > 50
    over = {address: f"{size:,}" for address, size in sizes.items() if size > LIMIT}
    assert not over


def test_the_limit_would_notice_a_list_without_one(client, msp):
    """150 clients are enough for the pages that list them to go over it with every row drawn."""
    for page in ("/across/checks?view=squares&", "/upcoming?", "/across/mfa?"):
        assert len(client.get(page).data) <= LIMIT < len(client.get(f"{page}rows=all").data), page
