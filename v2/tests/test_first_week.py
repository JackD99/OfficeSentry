"""What a new MSP meets in its first week: what limited people are shown, a client that hasn't approved yet, and
figures that match what's listed beside them."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from html import unescape

from officesentry import month_end, roles
from officesentry.reports import data_reports
from tests.conftest import login, make_user


def _as(db, name, role, tenants):
    uid = make_user(db, name, role="analyst", tenants=tenants)
    roles.assign(db, uid, roles.by_key(db, role))
    return uid


def _text(client, url):
    page = client.get(url)
    assert page.status_code == 200, url
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", page.get_data(as_text=True))).split())


def test_someone_with_no_line_on_today_starts_on_the_helpdesk(client, db, two_tenants):
    """First line holds nothing that Today lists, so it isn't their home page or in their menu."""
    _as(db, "kit", "first_line", [two_tenants[0]])
    assert login(client, "kit").headers["Location"] == "/helpdesk"
    page = client.get("/helpdesk").get_data(as_text=True)
    assert 'href="/today"' not in page
    client.post("/logout")
    make_user(db, "admin")
    assert login(client, "admin").headers["Location"] == "/today"
    assert 'href="/today"' in client.get("/").get_data(as_text=True)


def test_the_reports_page_counts_what_the_person_can_open(client, db, two_tenants):
    alpha = two_tenants[0]
    _as(db, "kit", "first_line", [alpha])
    login(client, "kit")

    def listed(page: str) -> int:
        """The reports in the groups on show (any that's hidden doesn't count)."""
        groups = re.findall(
            r'<section class="report-group lib-area[^>]*>\s*<h2>(?:<svg.*?</svg>)?[^<]+<span class="n">(\d+)</span>',
            page,
            re.S,
        )
        hidden = re.findall(
            r'<section[^>]* hidden>\s*<h2>(?:<svg.*?</svg>)?[^<]+<span class="n">(\d+)</span>', page, re.S
        )
        return sum(map(int, groups)) - sum(map(int, hidden))

    page = client.get("/reports").get_data(as_text=True)
    total = int(re.search(r"(\d+) reports", page)[1])
    assert total and total == listed(page)
    # Each thing somebody might be doing says how many reports it has, and opens exactly those.
    jobs = re.findall(
        r'<a class="row-name" href="(/reports/for/[^"]+)".*?<strong>(\d+)</strong> reports?<',
        client.get("/reports?by=question").get_data(as_text=True),
        re.S,
    )
    assert len(jobs) > 5
    for href, n in jobs:
        opened = client.get(unescape(href)).get_data(as_text=True).split('aria-labelledby="start-with"')[1]
        assert int(n) == opened.split("</section>")[0].count('<li class="list-row"'), href


def test_a_client_that_has_not_approved_leads_to_its_setup(client, db, connection_id, two_tenants):
    db.execute("UPDATE tenants SET consented_at = NULL WHERE id = ?", (two_tenants[0],))
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{two_tenants[0]}/collection").get_data(as_text=True)
    assert re.search(rf'<a class="btn primary" href="/tenants/{two_tenants[0]}">Finish setting up', page)
    assert "to look at" not in page and re.search(r"Show the \d+ sources Office Sentry will read", page)
    assert "Finish setting up" in client.get("/").get_data(as_text=True)


def test_seen_today_means_the_date_not_the_last_24_hours():
    now = datetime(2026, 12, 24, 8, 0, tzinfo=UTC)
    assert data_reports._seen("2026-12-24T01:00:00Z", now, now) == "2026-12-24 (today)"
    assert data_reports._seen("2026-12-23T22:00:00Z", now, now) == "2026-12-23 (1d)"
    assert data_reports._seen("2026-12-21T22:00:00Z", now, now) == "2026-12-21 (2d)"


def test_a_month_is_only_given_to_someone_who_can_review_that_client(client, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "admin")
    _as(db, "kit", "first_line", [alpha])  # sees the client, never its reviews
    make_user(db, "elsewhere", role="analyst", tenants=[bravo])
    make_user(db, "ana", role="analyst", tenants=[alpha])
    login(client, "admin")
    period = month_end.current_period("UTC")
    url = f"/reporting/{period}/{alpha}"
    offered = re.findall(
        r'<option value="([^"]*)"', client.get(url).get_data(as_text=True).split("Reviewer <select")[1]
    )
    assert "ana" in offered and not {"kit", "elsewhere"} & set(offered)
    for name in ("kit", "elsewhere"):
        assert client.post(f"{url}/assign", data={"reviewer": name}).status_code == 302
        assert not (month_end.review(db, alpha, period) or {"reviewer": None})["reviewer"]
    client.post(f"{url}/assign", data={"reviewer": "ana"})
    assert month_end.review(db, alpha, period)["reviewer"] == "ana"


def test_a_new_colleague_with_no_clients_yet_is_said_to_see_nothing(client, db, two_tenants):
    uid = make_user(db, "kit", role="analyst")
    make_user(db, "admin")
    login(client, "admin")
    assert "None yet, so kit sees nothing" in _text(client, f"/admin/users/{uid}")
    db.execute("INSERT INTO user_tenants (user_id, tenant_id) VALUES (?, ?)", (uid, two_tenants[0]))
    assert "sees nothing" not in _text(client, f"/admin/users/{uid}")
