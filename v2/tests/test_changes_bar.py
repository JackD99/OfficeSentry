"""The Changes tab: one set of dates and one row of choices over everything that happened at a client."""

import re
from datetime import UTC, datetime, timedelta

from tests.conftest import login, make_user
from tests.seed import seed_tenant


def _get(client, url):
    resp = client.get(url)
    assert resp.status_code == 200, url
    return resp.get_data(as_text=True)


def _choices(page):
    strip = page.split('<nav class="strip" aria-label="What to show">')[1].split("</nav>")[0]
    return {
        re.sub(r"<[^>]+>", "", text).strip(): href.replace("&amp;", "&")
        for href, text in re.findall(r'href="([^"]*)"[^>]*>(.*?)</a>', strip)
    }


def test_the_dates_chosen_on_one_part_are_the_dates_of_the_others(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    base = f"/tenants/{alpha}"
    page = _get(client, f"{base}/changes?days=7")
    choices = _choices(page)
    assert choices["Day by day"] == f"{base}/timeline?days=7"
    assert choices["Sign-in and admin logs"] == f"{base}/activity?days=7"
    for part in ("timeline", "activity"):
        there = _get(client, f"{base}/{part}?days=7")
        assert _choices(there)["What changed"] == f"{base}/changes?days=7"
        assert "<span>Last 7 days</span>" in there
    # The timeline's own year is the day it starts on the other parts.
    year = _choices(_get(client, f"{base}/timeline"))["What changed"]
    assert re.fullmatch(rf"{base}/changes\?from=\d{{4}}-\d\d-\d\d", year)


def test_every_figure_over_the_list_opens_a_part_with_that_many(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(
        "UPDATE findings SET first_seen = '2020-01-01T00:00:00Z', resolved_at = ?"
        " WHERE id IN (SELECT id FROM findings WHERE tenant_id = ? LIMIT 3)",
        (now, alpha),
    )
    db.commit()
    make_user(db, "admin")
    login(client, "admin")
    page = _get(client, f"/tenants/{alpha}/changes?days=30")
    n = int(re.search(r'href="#findings"[^>]*>Findings <span class="n">([\d,]+)', page)[1].replace(",", ""))
    part = page.split('id="findings"')[1].split("</section>")[0]
    assert part.count('<li class="opens">') == n > 0


def test_a_client_is_offered_only_what_changed(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "client", role="client", tenants=[alpha])
    db.execute("UPDATE tenants SET consented_at = ?", ((datetime.now(UTC) - timedelta(days=1)).isoformat(),))
    db.commit()
    login(client, "client")
    resp = client.get(f"/tenants/{alpha}/changes")
    if resp.status_code == 200:
        page = resp.get_data(as_text=True)
        assert "/timeline" not in page and "/activity" not in page
    assert client.get(f"/tenants/{alpha}/timeline").status_code in (403, 404)
