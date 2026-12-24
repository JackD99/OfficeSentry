"""The quarterly review: the quarter's figures and the report designer's quarterly blocks and starter."""

from datetime import UTC, datetime, timedelta

from officesentry import findings, hybrid, month_end, projects, store, upcoming
from officesentry.reports import designs, quarterly
from officesentry.reports.monthly_review import ISO, _month_starts, build
from tests.conftest import login, make_user
from tests.seed import seed_tenant


def _text(resp) -> str:
    return resp.get_data(as_text=True)


def test_quarter_label_names_the_three_months_ending_now():
    assert quarterly.quarter_label(datetime(2026, 10, 10, tzinfo=UTC)) == "August to October 2026"
    assert quarterly.quarter_label(datetime(2027, 1, 5, tzinfo=UTC)) == "November 2026 to January 2027"


def test_quarter_from_a_seeded_tenant(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    now = datetime.now(UTC)
    starts = _month_starts(now, 3)
    # A score stored last month, and a finding fixed then.
    last = datetime(starts[1].year, starts[1].month, 1, 9, tzinfo=UTC).strftime(ISO)
    db.execute(
        "INSERT INTO metrics (run_id, tenant_id, key, value, captured_at) VALUES (NULL, ?, 'secure_score.pct', 30, ?)",
        (alpha, last),
    )
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen,"
        " resolved_at) VALUES (?, 'legacy_auth', 'x', 'high', 'whole tenant', '', ?, ?, ?)",
        (alpha, "2020-01-01T00:00:00Z", last, last),
    )
    db.execute("INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('SPB', 18.1, ?)", (last,))
    tenant = store.get_tenant(db, alpha)
    q = quarterly.build(db, tenant, build(db, tenant, now), now)
    assert q.start == starts[0] and q.end == now.date() and q.label == quarterly.quarter_label(now)
    assert [m.month for m in q.months] == starts
    assert [m.score for m in q.months] == [None, 30, 42] and (q.score_from, q.score_to) == (30, 42)
    assert q.months[-1].found == 0 and q.months[-1].fixed == 0  # the seed's findings are the baseline
    assert q.fixed_count == 1 and q.fixed[0].subjects == ["whole tenant"]
    assert "Findings found and fixed each month" in q.chart
    assert [(ln.name, ln.purchased, ln.monthly_cost) for ln in q.spend] == [
        ("Microsoft 365 Business Premium", 10, 181.0)
    ]
    assert q.monthly_spend == 181.0 and q.monthly_waste == q.spend[0].monthly_waste > 0 and q.unpriced == 0
    assert q.projects.projects or q.projects.quick_fixes
    assert all(i.window != "No date" for i in q.upcoming)


def test_an_empty_tenant_has_an_empty_quarter(db, two_tenants):
    _, bravo = two_tenants
    tenant = store.get_tenant(db, bravo)
    q = quarterly.build(db, tenant, build(db, tenant), datetime.now(UTC))
    assert [m.score for m in q.months] == [None] * 3 and [m.found for m in q.months] == [None] * 3
    assert q.chart == "" and q.fixed == [] and q.spend == [] and q.upcoming == []
    assert q.score_from is None and q.score_to is None


def test_the_quarterly_starter_renders_for_a_client(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    assessment = projects.assess(db, tenant)
    if assessment.projects:
        projects.set_status(db, alpha, assessment.projects[0].project.key, "agreed", "Go ahead", "admin")
    db.execute("INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('SPB', 18.1, '2026-01-01')")
    make_user(db, "admin")
    login(client, "admin")
    did = designs.create(db, "Quarterly", "admin", designs.STARTERS["quarterly"][2])
    page = _text(client.get(f"/tenants/{alpha}/designs/{did}"))
    now = datetime.now(UTC)
    assert "Quarterly review" in page and quarterly.quarter_label(now) in page
    for heading in ("The last three months", "Licence spend", "Projects", "What we recommend next"):
        assert heading in page, heading
    assert '<table class="quarter">' in page and "Secure Score" in page
    assert "Licences a month" in page and "Licences a year" in page and "Wasted a month" in page
    if assessment.projects:
        assert assessment.projects[0].project.title in page and 'class="proj-status st-agreed"' in page
    # Nothing fixed this quarter and nothing due: those blocks fall away rather than showing empty tables.
    assert "What was fixed" not in page
    # An empty tenant still opens, with the words and none of the data blocks.
    assert client.get(f"/tenants/{bravo}/designs/{did}").status_code == 200
    preview = _text(client.get(f"/reporting/designs/{did}/preview?tenant={bravo}"))
    assert "Nothing has been collected for this client yet." in preview
    assert "No paid licences in the data yet." in preview


def test_a_quarterly_review_compares_with_the_start_of_the_quarter(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    now = datetime.now(UTC)
    first = _month_starts(now, 3)[0]
    # Secure Score was 25% the day before the quarter began, and 30% a week into it.
    for value, when in ((25, quarterly.start(now) - timedelta(days=1)), (30, quarterly.start(now) + timedelta(days=7))):
        db.execute(
            "INSERT INTO metrics (run_id, tenant_id, key, value, captured_at)"
            " VALUES (NULL, ?, 'secure_score.pct', ?, ?)",
            (alpha, value, when.strftime(ISO)),
        )
    tenant = store.get_tenant(db, alpha)
    ctx = designs.Context(db, tenant, now, by_quarter=True)
    assert ctx.review.period_start == quarterly.start(now) and ctx.since == f"1 {first:%B}"
    score = next(k for k in ctx.review.kpis if k.key == "secure_score.pct")
    assert score.previous == 25 and ctx.quarter.score_from == 25  # the key figure and the quarter's text agree
    # A design without quarterly blocks still compares with four weeks ago.
    assert designs.Context(db, tenant, now).review.period_start == now - timedelta(days=28)

    make_user(db, "admin")
    login(client, "admin")
    did = designs.create(db, "Quarterly", "admin", designs.STARTERS["quarterly"][2])
    page = _text(client.get(f"/tenants/{alpha}/designs/{did}"))
    assert f"<dt>Compared with</dt><dd>1 {first:%B}</dd>" in page
    assert f"compared with the data from the start of the quarter (1 {first:%B})" in page
    assert "rose from 25% to" in page and "over the quarter" in page


def test_quarterly_widgets_are_in_the_palette_and_take_their_settings():
    palette = {w["key"]: w for g in designs.palette() for w in g["widgets"]}
    for key in ("quarter_trend", "quarter_fixed", "projects", "licence_spend", "upcoming"):
        assert key in palette and palette[key]["halfable"] is False, key
    doc = designs.clean(
        {"blocks": [{"kind": "quarter_fixed", "settings": {"max": 999, "subjects": "2"}}, {"kind": "upcoming"}]}
    )
    assert doc["blocks"][0]["settings"] == {"heading": "What was fixed", "max": 50, "subjects": 2}
    assert doc["blocks"][1]["settings"] == {"heading": "Coming up", "max": 10}


def test_what_staff_still_have_to_check_is_not_in_the_clients_quarter(db, two_tenants, monkeypatch):
    monkeypatch.setattr(hybrid, "sync_status", lambda snap: {"enabled": True})  # its server's version isn't known
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    kept = dropped = 0
    for now in (datetime(2027, 1, 10, tzinfo=UTC), datetime(2027, 4, 20, tzinfo=UTC)):
        listed = [i for i in upcoming.collect(db, [tenant], now).items if i.type == upcoming.MICROSOFT]
        staff = [i.title for i in listed if "Check this one" in i.detail]
        shown = [i.title for i in designs.Context(db, tenant, now).quarter.upcoming if i.type == upcoming.MICROSOFT]
        assert shown == [i.title for i in listed if i.title not in staff]
        kept, dropped = kept + len(shown), dropped + len(staff)
    assert kept and dropped


def test_what_the_reviewer_left_out_is_left_out_of_the_quarter_too(db, two_tenants):
    """What was fixed, projects and quick fixes, and accepted risks coming up: as on the rest of the client's copy."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    now = datetime.now(UTC)
    tenant, period = store.get_tenant(db, alpha), month_end.current_period("UTC")
    rows = db.execute("SELECT * FROM findings WHERE tenant_id = ?", (alpha,)).fetchall()
    fixed = next(r for r in rows if r["rule_key"] == "stale_users")
    accepted = next(r for r in rows if r["rule_key"] == "guest_admins")
    db.execute("UPDATE findings SET resolved_at = ? WHERE id = ?", (now.strftime(ISO), fixed["id"]))
    findings.accept(db, accepted["id"], "admin", "Planned", (now + timedelta(days=5)).strftime(ISO))

    def quarter() -> quarterly.Quarter:
        month = month_end.report_context(db, alpha, period, staff=False)["month_end"]
        return designs.Context(db, tenant, now, month_end=month).quarter

    def named(q: quarterly.Quarter) -> set[str]:
        """The checks its projects and quick fixes come from. Some come from the client's licences instead."""
        reasons = [*(r for p in q.projects.projects for r in p.reasons), *q.projects.quick_fixes]
        return {r.check for r in reasons if r.check}

    q = quarter()
    failing = named(q)
    assert q.fixed_count == 1 and [i.check for i in q.upcoming if i.check] == ["guest_admins"] and len(failing) > 5
    for key in {"stale_users", "guest_admins", *failing}:
        month_end.leave_out(db, alpha, period, f"check:{key}", "admin")
    q = quarter()
    assert q.fixed_count == 0 and q.fixed == [] and not any(i.check for i in q.upcoming)
    assert not named(q)
