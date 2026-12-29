"""The monthly review where two of its parts have to be read together: an exception before the advice it's an exception
to, two totals of fixes, waste by reason, who has what, and the grade a month's reports went out with."""

import re
from datetime import UTC, date, datetime, timedelta
from html import unescape
from types import SimpleNamespace

import pytest

from officesentry import coverage, delivery, grades, licences, month_end, store
from officesentry.checks import Finding
from officesentry.reports import data_reports, monthly_review, quarterly, summary
from tests.conftest import approve, login, make_user
from tests.seed import seed_tenant
from tests.test_email import _smtp_ready, fake_smtp  # noqa: F401 (autouse fixture)
from tests.test_month_end import _plan, this_month, work

ISO = "%Y-%m-%dT%H:%M:%SZ"


@pytest.fixture
def alpha(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return two_tenants[0]


def _words(html: str) -> str:
    html = re.sub(r"<(style|script|title).*?</\1>", " ", html, flags=re.S)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)))


def _section(html: str, name: str) -> str:
    return re.search(rf'id="{name}".*?</(?:section|details)>\n', html, re.S)[0]


# -- Exceptions before instructions --------------------------------------------------------------------------------


def _finding(advice: str = "", kind: str = "emergency"):
    return Finding("high", "x", "No MFA method registered" + (f". {coverage.CARE[kind][advice]}" if advice else ""))


def test_accounts_the_advice_doesnt_suit_are_counted_by_kind():
    assert coverage.apart([_finding(), _finding()]) == ""
    assert coverage.apart([_finding("mfa"), _finding()]).startswith(
        "1 of these looks like an emergency account. Decide about it separately first:"
    )
    assert coverage.apart([_finding("mfa")]).startswith("This looks like an emergency account. The usual fix could")
    several = coverage.apart([_finding("mfa"), _finding("excluded"), _finding("inactive", "service")])
    assert several.startswith("2 of these look like emergency accounts and 1 looks like a service account.")
    assert "Decide about each of them separately first" in several


def test_the_exception_comes_before_what_to_do_and_what_is_asked(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/report").text
    check = re.search(r'id="check-admin_mfa".*?</details>', page, re.S)[0]
    assert "looks like an emergency account" in check
    assert check.index("Read this first:") < check.index("What to do:") < check.index("<table")
    # It's still one of those the check found.
    result = next(r for r in _report(db, alpha).failing if r.key == "admin_mfa")
    assert any("Looks like an emergency account" in f.detail for f in result.findings)
    asked = next(d for d in summary.decisions(_report(db, alpha), limit=50).lead if d.check == "admin_mfa")
    assert "looks like an emergency account" in asked.found and asked.request
    waiting = summary.decisions(_report(db, alpha), limit=50, waiting=True)
    found = next(d for d in waiting.lead if d.check == "admin_mfa").found
    assert found.index("looks like an emergency account") < found.index("register")


# -- Two totals of fixes ------------------------------------------------------------------------------------------


def _report(db, tenant_id, **kwargs):
    return monthly_review.build(db, store.get_tenant(db, tenant_id), **kwargs)


def _fixed(db, tenant_id, rule, when, n=1):
    for i in range(n):
        db.execute(
            "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen,"
            " resolved_at) VALUES (?, ?, ?, 'high', ?, '', ?, ?, ?)",
            (tenant_id, rule, f"fixed-{rule}-{i}", f"Thing {i}", "2020-01-01T00:00:00Z", when, when),
        )
    db.commit()


def test_the_months_leave_out_what_the_copy_leaves_out(client, db, alpha):
    """What was found and fixed by a hidden check isn't in the chart either, or the difference would give it away."""
    today = datetime.now(UTC).strftime(ISO)
    _fixed(db, alpha, "admin_mfa", today, 2)
    _fixed(db, alpha, "legacy_auth_blocked", today)
    whole = _report(db, alpha)
    cut = monthly_review.leave_out(whole, {"check:admin_mfa"})
    assert whole.months[-1].fixed - cut.months[-1].fixed == 2
    assert cut.months[-1].fixed == len(cut.resolved) and len(whole.resolved) - len(cut.resolved) == 2
    assert "admin_mfa" not in cut.months[-1].by_check
    assert whole.months[-1].fixed == sum(fixed for _, fixed in whole.months[-1].by_check.values())
    # Also in a month approved before copies said that something was left out, and in the quarter's chart.
    old = monthly_review.client_copy(whole, {"hidden": {"check:admin_mfa"}, "says_left_out": False})
    assert old.months == cut.months and old.withheld is None
    tenant = store.get_tenant(db, alpha)
    quarter = quarterly.build(db, tenant, cut, without={"admin_mfa"})
    assert quarter.months[-1].fixed == cut.months[-1].fixed
    assert quarterly.build(db, tenant, whole).months[-1].fixed == whole.months[-1].fixed


def test_the_team_sees_which_fixes_the_copy_leaves_out(client, db, alpha, nothing_unpicked):
    period = this_month()
    _fixed(db, alpha, "admin_mfa", datetime.now(UTC).strftime(ISO), 2)
    _smtp_ready(db)
    make_user(db, "admin")
    login(client, "admin")
    _plan(client, [alpha])
    assert 'id="fixes-left-out"' not in client.get(f"/reporting/{period}/{alpha}/evidence").text
    month_end.leave_out(db, alpha, period, "check:admin_mfa", "admin")
    page = _words(client.get(f"/reporting/{period}/{alpha}/evidence").text)
    assert re.search(r"2 fixes since .* aren't in Alpha Ltd's copy, because its check is left out of it", page)
    preview = _words(client.get(f"/reporting/{period}/{alpha}/preview").text)
    assert "aren't in" not in preview and "left out of it" not in preview


def test_checks_and_findings_are_joined_in_one_line():
    result = SimpleNamespace(findings=[1, 2, 3])
    report = SimpleNamespace(failing=[result, result], accepted=[1], unavailable=[], withheld=None)
    assert summary.joined(report) == (
        "The 2 checks that need attention found 6 things, because one check can find several accounts or settings."
        " That leaves out 1 accepted risk."
    )
    report = SimpleNamespace(failing=[SimpleNamespace(findings=[1])], accepted=[], unavailable=[], withheld=True)
    assert summary.joined(report) == "The 1 check that needs attention in this report found 1 thing."


# -- Who has it -----------------------------------------------------------------------------------------------------


def _action(key, status, target=""):
    label = month_end.ACTION_STATUSES[status]
    return {"rule_key": key, "status": status, "status_label": label, "target_label": target}


def test_an_owner_is_only_who_the_recommendations_say():
    actions = [
        _action("a", "planned", "January 2027"),
        _action("b", "waiting"),
        _action("c", "done"),
        _action("d", "in_progress"),
        _action(None, "planned"),
    ]
    assert summary.owners(actions, "Northstar", "Alpha Ltd") == {
        "a": "Northstar, planned, for January 2027",
        "b": "Alpha Ltd, to decide",
        "d": "Northstar, in progress",
    }
    assert summary.owners(actions[:1], "Office Sentry", "Alpha Ltd")["a"].startswith("Your IT provider")


def test_the_review_says_when_nobody_is_named(client, db, alpha, nothing_unpicked):
    make_user(db, "admin")
    login(client, "admin")
    first = _section(client.get(f"/tenants/{alpha}/report").text, "fix-first")
    assert "Owner to confirm: nobody is named for any of these." in first and "Who has it:" not in first
    month_end.add_action(db, alpha, "Register admins", "", "admin", rule_key="admin_mfa")
    first = _section(client.get(f"/tenants/{alpha}/report").text, "fix-first")
    assert first.count("Who has it:") == 1 and re.search(r"Owner to confirm for \d+ of these", first)


# -- Waste by reason ------------------------------------------------------------------------------------------------


def _line(price, unassigned=0, disabled=0, stale=0, **kwargs):
    line = licences.SkuLine("s", "P", "Plan", 100, 100 - unassigned, unassigned, disabled, stale, price, **kwargs)
    return line


def test_waste_by_reason_adds_up_to_the_waste():
    lines = [_line(10.0, 3, 1, 2), _line(3.333, 1, 1, 1), _line(None, 5), _line(9.0, 5, free=True)]
    found = licences.LicenceSummary(lines)
    parts = {p.label: p.monthly for p in found.waste_parts}
    assert parts == {"unassigned": 33.33, "on disabled accounts": 13.33, "on inactive accounts": 23.34}
    assert round(sum(parts.values()), 2) == found.monthly_waste
    assert [p.check_first for p in found.waste_parts] == [False, True, True]
    assert found.waste_gaps == [
        "Inactive accounts aren't counted, because sign-in dates aren't available",
        "5 more have no price, so what they cost isn't counted",
    ]
    assert licences.LicenceSummary([_line(1.0, 2)], stale_available=True).waste_gaps == []
    # A trial's licences are free: of six nobody uses, four are paid for.
    trial = licences.SkuLine("s", "P", "Plan", 6, 3, 3, 2, 1, 10.0, trial=2)
    assert trial.wasted_by == (3, 1, 0) and sum(trial.wasted_by) == trial.wasted_units
    assert licences.LicenceSummary([_line(1.0, 2)], trials_known=False).waste_parts == []
    assert licences.LicenceSummary([_line(None, 2)]).waste_parts == []


def test_the_licence_report_says_the_waste_by_reason(db, alpha):
    db.execute("INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('SPB', 18, '2026-01-01')")
    db.commit()
    report = _report(db, alpha)
    built = data_reports.build(db, store.get_tenant(db, alpha), "licences")
    tile = next(h for h in built.highlights if h.label == "Waste per month")
    assert report.licences.waste_parts
    for part in report.licences.waste_parts:
        assert part.label in tile.foot


# -- The grade as it went out ----------------------------------------------------------------------------------------


def test_a_month_keeps_the_grade_its_reports_went_out_with(client, db, alpha, nothing_unpicked):
    period = this_month()
    _smtp_ready(db)
    delivery.add_contact(db, alpha, "IT", "it@alpha.example.com")
    make_user(db, "admin")
    login(client, "admin")
    _plan(client, [alpha])
    month_end.leave_out(db, alpha, period, "check:admin_mfa", "admin")
    for problem in month_end.undecided(db, alpha, period):
        month_end.decide(db, alpha, period, problem, "admin", include=False, reason="Being worked on")
    month = month_end.report_context(db, alpha, period, staff=False)["month_end"]
    theirs = monthly_review.client_copy(_report(db, alpha), month).graded
    approve(client, f"/reporting/{period}/{alpha}/approve")
    work(client)
    row = db.execute("SELECT * FROM sent_grades").fetchone()
    assert (row["period"], row["letter"], row["ran"], row["total"]) == (period, theirs.letter, theirs.ran, theirs.total)

    # Next month it's a month-end like the others, with the letter that went out.
    tenant = store.get_tenant(db, alpha)
    db.execute("UPDATE sent_grades SET letter = 'B'")
    today = grades.assess(db, tenant)
    later = (datetime.now(UTC).replace(day=1) + timedelta(days=40)).replace(day=2)
    months = grades.history(db, alpha, today, later)
    kept = next(m for m in months if f"{m.month:%Y-%m}" == period)
    assert kept.shown == "B" != kept.letter
    assert "B when its reports went out" in kept.text and f"Worked out today: {kept.letter}" in kept.text
    assert months[-1].sent is None
    # A change in how grades are worked out isn't the client getting worse.
    assert grades.trend(months).direction == "same"


def test_only_a_calendar_months_grade_is_kept(db, alpha):
    graded = grades.assess(db, store.get_tenant(db, alpha))
    grades.keep_sent(db, alpha, "2026-W41", graded, "2026-10-05T00:00:00Z")
    grades.keep_sent(db, alpha, "2026-10", None, "2026-10-05T00:00:00Z")
    assert db.execute("SELECT COUNT(*) FROM sent_grades").fetchone()[0] == 0
    for letter in ("C", "D"):  # issued again: the latest
        graded.letter = letter
        grades.keep_sent(db, alpha, "2026-10", graded, "2026-10-05T00:00:00Z")
    assert [r["letter"] for r in db.execute("SELECT letter FROM sent_grades")] == ["D"]


# -- The dates chosen on What changed ------------------------------------------------------------------------------


def _fixes(page: str) -> int:
    return len(re.findall(r'<span class="sevtext ok">fixed</span>', page))


def test_the_timeline_counts_the_same_days_as_what_changed(client, db, alpha):
    now = datetime.now(UTC)
    db.execute("UPDATE findings SET first_seen = '2020-01-01T00:00:00Z'")
    _fixed(db, alpha, "admin_mfa", (now - timedelta(days=2)).strftime(ISO))
    _fixed(db, alpha, "legacy_auth_blocked", (now - timedelta(days=20)).strftime(ISO))
    make_user(db, "admin")
    login(client, "admin")
    link = f"/tenants/{alpha}/timeline?days=7"
    assert link in unescape(client.get(f"/tenants/{alpha}/changes?days=7").text)
    page = client.get(link).text
    assert "The last 7 days, newest first." in page
    fixed = [r["rule_key"] for r in db.execute("SELECT rule_key FROM findings WHERE object_id LIKE 'fixed-%'")]
    assert len(fixed) == 2 and _fixes(page) == 1
    for kept in ("show=findings", "timeline.csv?days=7", 'timeline.pdf" method="get"', 'name="days" value="7"'):
        assert kept in unescape(page)
    assert client.get(f"/tenants/{alpha}/timeline.csv?days=7").status_code == 200
    month = client.get(f"/tenants/{alpha}/timeline").text
    assert "Last 12 months, newest first." in month and _fixes(month) >= 1
    # A period of the page's own takes over, and days nobody offers are no dates at all.
    assert "Last 24 months, newest first." in client.get(f"{link}&months=24").text
    assert "Last 12 months, newest first." in client.get(f"/tenants/{alpha}/timeline?days=5").text


def test_activity_history_counts_the_chosen_days(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/activity").text
    assert ">Last 30 days<" in page and "You chose these dates" not in page
    page = client.get(f"/tenants/{alpha}/activity?days=7").text
    assert ">The last 7 days<" in page and "in the last 7 days" in page and "in the last 30 days" not in page
    day = (date.today() - timedelta(days=1)).isoformat()
    page = client.get(f"/tenants/{alpha}/activity?from={day}&to={day}").text
    assert "You chose these dates on What changed:" in page
