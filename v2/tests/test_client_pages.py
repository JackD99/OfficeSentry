"""What a client's pages and the Reviews list say about its data and its review: how old the data is, who a review
goes to and when, and approving, queueing and sending as separate steps."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from html import unescape

from officesentry import month_end, store
from officesentry.checks import RULES
from officesentry.reports import behind, data_reports
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_month_end import this_month

TZ = "Europe/London"


def _text(resp) -> str:
    assert resp.status_code == 200
    return unescape(resp.get_data(as_text=True))


def _contact(db, tenant_id, name) -> int:
    return db.execute(
        "INSERT INTO contacts (tenant_id, name, email, created_at) VALUES (?, ?, ?, '2026-01-01T00:00:00Z')",
        (tenant_id, name, f"{name.split()[0].lower()}@client.example"),
    ).lastrowid


def _plan(db, tenant_ids, mode="approval", delivery="email", name="Monthly"):
    values = {
        "name": name,
        "reports": ["review"],
        "include_xlsx": 1,
        "day_of_month": 1,
        "hour": 8,
        "timezone": TZ,
        "subject": "",
        "message": "",
        "mode": mode,
        "delivery": delivery,
        "bcc_team": 0,
    }
    plan_id = month_end.save_plan(db, values, "admin")
    month_end.apply_plan(db, month_end.get_plan(db, plan_id), tenant_ids, "admin", TZ)
    return plan_id


def test_every_page_of_a_client_says_how_old_its_data_is(client, db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    for path in ("", "/findings", "/changes", "/data", "/users", "/grade", "/data/mfa"):
        assert "Data from <time" in _text(client.get(f"/tenants/{alpha}{path}")), path
    # A report says when its own rows were read too, which can be another day.
    assert "Last read <time" in _text(client.get(f"/tenants/{alpha}/data/mfa"))
    # Nothing collected: it says so, and claims no date.
    page = _text(client.get(f"/tenants/{beta}"))
    assert "Data from <time" not in page and re.search(
        r'class="sub">\s*<a class="pill \w+" href="[^"]+/collection"', page
    )
    # A client's people see when, not how collection is going.
    make_user(db, "client", role="client", tenants=[alpha])
    client.post("/logout")
    login(client, "client")
    page = _text(client.get(f"/tenants/{alpha}/findings"))
    assert "Data from <time" in page and f"/tenants/{alpha}/collection" not in page


def test_the_dates_chosen_on_what_changed_stay_with_its_neighbours(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = _text(client.get(f"/tenants/{alpha}/changes?days=90"))
    assert f"/tenants/{alpha}/timeline?days=90" in page
    assert f"/tenants/{alpha}/changes?days=90" in _text(client.get(f"/tenants/{alpha}/timeline?days=90"))
    # The overview's 30 days open the same 30 days.
    assert f"/tenants/{alpha}/changes?from=" in _text(client.get(f"/tenants/{alpha}"))


def test_a_queued_review_hasnt_been_sent(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _contact(db, alpha, "Ann Lee")
    _contact(db, alpha, "Bo Diaz")
    _contact(db, alpha, "Cy Fox")
    _plan(db, [alpha])
    tenant, period = store.get_tenant(db, alpha), this_month()
    going = month_end.going(db, tenant, TZ)
    assert going.to == "Ann Lee and 2 others" and going.next is None and going.last is None

    def said():
        return {s.name: s for s in month_end.steps(db, tenant, period)}

    assert said()["Approved"].text == "Not yet" and said()["Sent"].text == "Not yet"
    month_end.queue_approval(db, tenant, period, "admin")
    assert said()["Sent"].text == "Queued, not sent yet" and said()["Sent"].at is None
    db.execute("DELETE FROM tasks")
    at = "2026-10-01T08:00:00Z"
    month_end.update_review(
        db, alpha, period, "admin", state="approved", approved_by="admin", approved_at=at, error="Refused by the server"
    )
    assert said()["Approved"].at == at and said()["Sent"].tone == "bad" and said()["Sent"].text == "It didn't send"
    assert month_end.going(db, tenant, TZ).last is None  # it was issued, but it never went


def test_an_approved_month_without_a_date_still_opens(client, db, two_tenants):
    """A month marked approved with no record of when says approved, not "not yet"."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _plan(db, [alpha])
    month_end.update_review(db, alpha, this_month(), "admin", state="approved")
    steps = {s.name: s.tone for s in month_end.steps(db, store.get_tenant(db, alpha), this_month())}
    assert steps == {"Prepared": "ok", "Approved": "ok", "Sent": ""}
    make_user(db, "admin")
    login(client, "admin")
    assert "Review and annotate" in _text(client.get(f"/tenants/{alpha}"))


def test_an_automatic_plan_gives_its_next_date_and_zone(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _contact(db, alpha, "Ann Lee")
    _plan(db, [alpha], mode="auto")
    tenant = store.get_tenant(db, alpha)
    at = month_end.going(db, tenant, "UTC").next
    assert (at.day, at.hour) == (1, 8) and at.tzname() in ("GMT", "BST")
    approved = {s.name: s for s in month_end.steps(db, tenant, this_month())}["Approved"]
    assert "Not needed" in approved.text
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (alpha,))
    assert month_end.going(db, store.get_tenant(db, alpha), "UTC").next is None  # paused: nothing goes


def test_reviews_leads_with_whats_left_or_why_nothing_is(client, db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, beta)
    _contact(db, alpha, "Ann Lee")
    _plan(db, [alpha, beta])
    make_user(db, "admin")
    login(client, "admin")
    page = _text(client.get(f"/reporting/{this_month()}"))
    assert "<h1>Reviews · " in page and "2 of 2 reviews still need a look." in page
    assert "Ann Lee" in page and "Nobody yet" in page and "When it's approved" in page
    for t in (alpha, beta):
        month_end.update_review(db, t, this_month(), "admin", state="sent")
    page = _text(client.get(f"/reporting/{this_month()}"))
    assert "Nothing is due: every review for" in page
    # One client's review goes back to the list, and its overview shows how far it has got.
    page = _text(client.get(f"/reporting/{this_month()}/{alpha}"))
    assert "All reviews" in page and f'href="/reporting/{this_month()}"' in page and "Where it's got to" in page
    page = _text(client.get(f"/tenants/{alpha}"))
    assert 'id="review"' in page and f"/reporting/{this_month()}/{alpha}" in page


def test_reviews_are_for_staff_who_review(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _plan(db, [alpha])
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    page = _text(client.get(f"/tenants/{alpha}"))
    assert "/reporting/" not in page and "Review and annotate" not in page


def test_the_reports_tab_starts_with_those_behind_the_worst_findings(client, db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    assert set(behind.REPORT) <= {r.key for r in RULES} and set(behind.REPORT.values()) <= set(data_reports.REPORTS)
    now = datetime.now(UTC)
    worst = behind.worst(db, alpha, now, opens=lambda key: True)
    assert worst and worst[0].severity == "critical" and len({w.key for w in worst}) == len(worst) <= 4
    assert behind.worst(db, beta, now, opens=lambda key: True) == []
    # Never one the person can't open, nor a check left out of the client's copy.
    assert worst[0].key not in {w.key for w in behind.worst(db, alpha, now, opens=lambda key: key != worst[0].key)}
    checks = {k for k, report in behind.REPORT.items() if report == worst[0].key}
    assert worst[0].key not in {w.key for w in behind.worst(db, alpha, now, opens=lambda key: True, without=checks)}
    make_user(db, "admin")
    login(client, "admin")
    page = _text(client.get(f"/tenants/{alpha}/data"))
    first = page.index(f"/tenants/{alpha}/data/{worst[0].key}")
    assert page.index("Start here") < first < page.index("<h2>Reports</h2>")
