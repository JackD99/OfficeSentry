"""Risks accepted in the past (migration 0079): ending one now doesn't change what an earlier day showed."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import db as db_module
from officesentry import findings, grades, item_states, lifecycle, my_work, retention, roles, store, upcoming
from officesentry.checks import Finding, RuleResult
from officesentry.db import connect, migrate
from officesentry.reports import monthly_review, our_work, over_time, schemes, timeline
from tests.conftest import login, make_user
from tests.seed import seed_tenant

ISO = "%Y-%m-%dT%H:%M:%SZ"
NOW = datetime.now(UTC).replace(microsecond=0)


def iso(days_ago: int) -> str:
    return (NOW - timedelta(days=days_ago)).strftime(ISO)


@pytest.fixture
def alpha(db, two_tenants) -> int:
    """A client first collected 200 days ago, with everything found then."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    db.execute("UPDATE runs SET started_at = ?, finished_at = ?, created_at = ?", (iso(200),) * 3)
    db.execute("UPDATE findings SET first_seen = ?", (iso(200),))
    return alpha


def severe(db, tid) -> list[int]:
    return [
        r[0]
        for r in db.execute(
            "SELECT id FROM findings WHERE tenant_id = ? AND severity IN ('critical', 'high') ORDER BY id", (tid,)
        )
    ]


def accept(db, ids, days_ago: int, until: str | None = None) -> None:
    for i in ids:
        findings.accept(db, i, "sam", "Agreed with the client", until)
        db.execute("UPDATE findings SET accepted_at = ? WHERE id = ?", (iso(days_ago), i))


def withdraw(db, i) -> None:
    findings.unaccept(db, i)


def renew(db, i) -> None:
    findings.accept(db, i, "jo", "Still agreed", None)


@pytest.mark.parametrize("end", [withdraw, renew])
def test_an_earlier_day_keeps_the_risks_accepted_then(db, alpha, end):
    tenant = store.get_tenant(db, alpha)
    ids = severe(db, alpha)
    accept(db, ids, 100)
    day = NOW - timedelta(days=40)

    def then() -> dict:
        today = grades.assess(db, tenant, NOW)
        months = [m.letter for m in grades.history(db, alpha, today, NOW)[:-1]]
        grid = over_time.build(db, [tenant], over_time.MEASURES[over_time.OPEN_SEVERE], NOW)
        measure = next(
            m for m in timeline.build(db, tenant, months=12, now=NOW).measures if m.key == timeline.OPEN_SEVERE
        )
        results = schemes.context(db, tenant, day, as_of=day).results
        rows = [monthly_review.rollup_row(db, tenant)]
        return {
            "checks": {k: r.status for k, r in results.items()},
            "grades": months,
            "over_time": grid.rows[0].values[:-1],
            "timeline": measure.values[:-1],
            "spark": monthly_review.dashboard_trends(db, rows, NOW)["severe_trend"].values[:-1],
        }

    before = then()
    assert "accepted" in before["checks"].values() and 0 in before["over_time"]
    for i in ids:
        end(db, i)
    assert then() == before
    # Today isn't the day before: a withdrawn risk is a gap again.
    assert ("accepted" in {r.status for r in schemes.context(db, tenant).results.values()}) == (end is renew)


def test_a_risk_past_its_review_date_wasnt_accepted_until_it_was_renewed(db, alpha):
    first, *_ = severe(db, alpha)
    accept(db, [first], 100, until=iso(60))
    renew(db, first)
    spans = findings.acceptances(db, [alpha])[first]
    assert [findings.accepted_at(spans, iso(d)) for d in (110, 100, 80, 60, 30)] == [False, True, True, False, False]
    assert findings.accepted_at(spans, (NOW + timedelta(hours=1)).strftime(ISO))


def test_the_timeline_and_our_work_keep_them(db, alpha):
    first, second, *_ = severe(db, alpha)
    accept(db, [first, second], 100)
    renew(db, first)
    withdraw(db, second)
    tenant = store.get_tenant(db, alpha)
    lines = [e for m in timeline.build(db, tenant, months=12).months for e in m.entries if e.kind == "accepted"]
    assert len(lines) == 3 and sum("withdrawn" in e.detail for e in lines) == 1
    assert sum("by jo" in e.detail and "Still agreed" in e.detail for e in lines) == 1
    # The renewed one counts in both quarters; the withdrawn one was no decision to live with it.
    then = NOW - timedelta(days=99)
    work = our_work.build(db, [tenant], then)
    assert sum(m.accepted for m in work.months) == work.accepted == 1
    assert our_work.build(db, [tenant], NOW + timedelta(hours=1)).accepted == 1


def test_they_go_with_the_finding_and_the_client(db, alpha):
    first, second, *_ = severe(db, alpha)
    accept(db, [first, second], 150)
    withdraw(db, first)
    withdraw(db, second)
    db.execute("UPDATE findings SET first_seen = ?, resolved_at = ? WHERE id = ?", (iso(199), iso(120), second))
    assert retention.prune_findings(db, 90) == 1
    assert [r[0] for r in db.execute("SELECT finding_id FROM finding_acceptances")] == [first]
    lifecycle.delete_tenant(db, store.get_tenant(db, alpha), "admin")
    assert db.execute("SELECT COUNT(*) FROM finding_acceptances").fetchone()[0] == 0


def test_the_upgrade_reads_them_from_the_activity_log(cfg, monkeypatch):
    every = db_module.migration_files()
    monkeypatch.setattr(db_module, "migration_files", lambda: [m for m in every if m[0] < 79])
    conn = connect(cfg.db_path)
    migrate(conn)
    for n in (1, 2):
        conn.execute(
            "INSERT INTO tenants (id, name, tenant_ref, created_at) VALUES (?, ?, ?, 'x')", (n, f"T{n}", f"t{n}")
        )

    def finding(i, tenant, subject, accepted=None):
        conn.execute(
            "INSERT INTO findings (id, tenant_id, rule_key, object_id, severity, subject, detail, first_seen,"
            " last_seen, accepted_at) VALUES (?, ?, 'admin_mfa', ?, 'high', ?, 'd', 'x', 'x', ?)",
            (i, tenant, f"o{i}", subject, accepted),
        )

    finding(1, 1, "ann", "2026-05-01T00:00:00Z")  # accepted, withdrawn, accepted, renewed
    finding(2, 2, "ann")  # another client's person of the same name
    finding(3, 1, "printer")  # two items by one name: nobody can say which it was
    finding(4, 1, "printer")
    log = [
        (1, "finding_accepted", "ann", "01"),
        (1, "finding_unaccepted", "ann", "02"),
        (2, "finding_accepted", "ann", "02"),
        (1, "finding_accepted", "ann", "03"),
        (1, "finding_accepted", "ann", "05"),
        (2, "finding_unaccepted", "ann", "06"),
        (1, "finding_accepted", "printer", "03"),
        (1, "finding_unaccepted", "printer", "04"),
        (1, "finding_accepted", "gone", "03"),
        (1, "finding_unaccepted", "gone", "04"),
    ]
    for tenant, action, subject, month in log:
        conn.execute(
            "INSERT INTO audit_log (ts, username, action, tenant_id, detail) VALUES (?, 'sam', ?, ?, ?)",
            (f"2026-{month}-01T00:00:00Z", action, tenant, f"admin_mfa:{subject}"),
        )
    monkeypatch.setattr(db_module, "migration_files", lambda: every)
    migrate(conn)
    rows = conn.execute(
        "SELECT finding_id, tenant_id, substr(accepted_at, 6, 2), substr(ended_at, 6, 2), renewed, accepted_by"
        " FROM finding_acceptances ORDER BY finding_id, accepted_at"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        (1, 1, "01", "02", 0, "sam"),
        (1, 1, "03", "05", 1, "sam"),
        (2, 2, "02", "06", 0, "sam"),
    ]
    assert findings.may_miss(conn, "2026-06-01T00:00:00Z") and not findings.may_miss(conn, "9999-01-01T00:00:00Z")
    conn.close()


def test_pages_that_look_further_back_than_the_upgrade_say_so(client, db, alpha):
    make_user(db, "boss", role="admin")
    login(client, "boss")
    pages = (
        f"/tenants/{alpha}/evidence/cyber-essentials?since=3m",
        f"/tenants/{alpha}/evidence/cyber-essentials.txt?since=3m",
        f"/tenants/{alpha}/grade",
        "/across/over-time?measure=open_severe",
    )
    said = "only a risk&#39;s latest acceptance"
    for url in pages:
        r = client.get(url)
        assert r.status_code == 200, url
        assert said not in r.text.replace("'", "&#39;"), url
    db.execute("INSERT INTO settings (key, value) VALUES ('acceptances_since', ?)", (iso(0),))
    for url in pages:
        assert said in client.get(url).text.replace("'", "&#39;"), url


def test_the_dashboards_line_leaves_out_risks_only_while_they_were_accepted(db, alpha):
    """Each week counts what was open and not accepted that day, whatever has been fixed or withdrawn since."""
    a, b, c, *rest = severe(db, alpha)
    accept(db, [a], 60)
    withdraw(db, a)
    db.execute("UPDATE finding_acceptances SET ended_at = ? WHERE finding_id = ?", (iso(30), a))
    accept(db, [b], 45)
    db.execute("UPDATE findings SET first_seen = ?, resolved_at = ? WHERE id = ?", (iso(50), iso(20), c))
    row = monthly_review.rollup_row(db, store.get_tenant(db, alpha))
    line = monthly_review.dashboard_trends(db, [row], NOW)["severe_trend"].values
    weeks = [7 * n for n in range(len(line) - 1, 0, -1)]  # days ago of every figure but today's
    assert len(weeks) >= 10
    for days, value in zip(weeks, line, strict=False):
        assert value == len(rest) + (not 60 >= days > 30) + (days > 45) + (50 >= days > 20), days


# -- An owner and a review date (migration 0112) ----------------------------------------------------------


@pytest.fixture
def team(db, alpha):
    """The admin check's finding, critical, and a team with one person who can't see the client."""
    for name in ("ann", "ben"):
        make_user(db, name, role="analyst", tenants=[alpha])
    make_user(db, "away", role="analyst")
    make_user(db, "customer", role="client", tenants=[alpha])
    ids = {r["username"]: r["id"] for r in db.execute("SELECT id, username FROM users")}
    return severe(db, alpha)[0], ids


def _row(db, fid):
    return db.execute("SELECT * FROM findings WHERE id = ?", (fid,)).fetchone()


def _comes_back(db, monkeypatch, fid):
    row = _row(db, fid)
    db.execute("UPDATE findings SET resolved_at = ? WHERE id = ?", (iso(3), fid))
    back = RuleResult(
        row["rule_key"],
        "A check",
        "Admins",
        "fail",
        "1 thing",
        findings=[Finding(row["severity"], row["subject"], row["detail"], row["object_id"])],
    )
    with monkeypatch.context() as m:
        m.setattr(findings, "evaluate", lambda snap, now, only=None: [back])
        return findings.sync(db, store.get_tenant(db, row["tenant_id"]))


def test_a_severe_risk_needs_an_owner_and_a_review_date(client, db, alpha, team):
    fid, ids = team
    until = (NOW + timedelta(days=60)).date().isoformat()
    login(client, "ann")
    url = f"/findings/{fid}/accept"
    for given, needs in (
        ({}, "an owner and a review date"),
        ({"owner": ids["ben"]}, "a review date"),
        ({"until": until}, "an owner"),
        ({"until": until, "owner": ids["away"]}, "Pick an owner who can open"),
        ({"until": until, "owner": ids["customer"]}, "Pick an owner who can open"),
    ):
        page = client.post(url, data={"note": "Agreed", **given}, follow_redirects=True).text
        assert needs in page and _row(db, fid)["accepted_at"] is None
    client.post(url, data={"note": "Agreed", "until": until, "owner": ids["ben"]})
    assert _row(db, fid)["accepted_owner"] == ids["ben"]
    sheet = client.get(f"/tenants/{alpha}/findings/{fid}").text
    assert "Looked after by" in sheet and "This accepted risk needs" not in sheet
    # A client reads the reason, never who on the team looks after it.
    client.post("/logout")
    login(client, "customer")
    page = client.get(f"/tenants/{alpha}/findings").text
    assert "Agreed" in page and "ben" not in page


def test_a_lesser_risk_can_be_accepted_with_neither(client, db, alpha, team):
    db.execute("UPDATE findings SET severity = 'medium' WHERE id = ?", (team[0],))
    login(client, "ann")
    client.post(f"/findings/{team[0]}/accept", data={"note": "Agreed"})
    assert _row(db, team[0])["accepted_at"]


def test_risks_accepted_before_stay_accepted_and_say_what_they_need(client, db, alpha, team):
    fid, ids = team
    accept(db, [fid], 100)
    row = _row(db, fid)
    night = findings.sync(db, store.get_tenant(db, alpha))
    assert night["reopened"] == 0 and _row(db, fid)["accepted_at"] == row["accepted_at"]
    login(client, "ann")
    page = client.get(f"/tenants/{alpha}/findings").text
    assert "1 accepted risk needs an owner or a review date" in page
    assert "needs an owner and a review date" in client.get(f"/tenants/{alpha}/findings/{fid}").text
    client.post("/logout")
    login(client, "customer")
    assert "needs an owner" not in client.get(f"/tenants/{alpha}/findings").text
    # An owner who can't open the client any more is no owner.
    findings.accept(db, fid, "ann", "Agreed", "2099-01-01T00:00:00Z", ids["ben"])
    assert findings.acceptance_needs(db, _row(db, fid)) == ""
    db.execute("DELETE FROM user_tenants WHERE user_id = ?", (ids["ben"],))
    assert findings.acceptance_needs(db, _row(db, fid)) == "an owner"


@pytest.mark.parametrize("left", [False, True])
def test_a_risk_that_was_fixed_and_came_back_needs_another_look(client, db, alpha, team, monkeypatch, left):
    fid, ids = team
    findings.accept(db, fid, "ann", "Agreed with the client", "2099-01-01T00:00:00Z", ids["ben"])
    db.execute("UPDATE users SET disabled = ? WHERE id = ?", (int(left), ids["ben"]))
    assert _comes_back(db, monkeypatch, fid)["reopened"] == 1
    row = _row(db, fid)
    assert row["accepted_at"] is None and row["accepted_owner"] is None and row["resolved_at"] is None
    assert row["handed_to"] == (None if left else ids["ben"])
    login(client, "ann")
    sheet = client.get(f"/tenants/{alpha}/findings/{fid}").text
    assert "It was fixed and came back on" in sheet and "looked after by ben" in sheet
    client.post("/logout")
    login(client, "customer")
    page = client.get(f"/tenants/{alpha}/findings/{fid}").text
    assert "Accepted before" not in page and "ben" not in page


def test_the_sheet_says_who_withdrew_it(client, db, alpha, team):
    fid, ids = team
    findings.accept(db, fid, "ann", "Agreed", "2099-01-01T00:00:00Z", ids["ben"])
    client.post("/logout")
    login(client, "ben")
    client.post(f"/findings/{fid}/unaccept", data={"from": "sheet"})
    sheet = client.get(f"/tenants/{alpha}/findings/{fid}").text
    assert "Accepted before" in sheet and "by ben." in sheet


def test_the_grade_says_how_many_severe_risks_are_set_aside(client, db, alpha, team):
    accept(db, severe(db, alpha), 5)
    login(client, "ann")
    graded = grades.assess(db, store.get_tenant(db, alpha))
    counts = {**grades.PART_OF, **grades.SERIOUS_OF}  # the checks that can hold the letter down
    assert graded.severe_aside == sum(_row(db, i)["rule_key"] in counts for i in severe(db, alpha)) > 0
    page = client.get(f"/tenants/{alpha}/grade").text
    assert "Critical or high risks accepted" in page and "set aside from the grade" in page
    assert f"{graded.ran} of {graded.total} checks" in client.get(f"/tenants/{alpha}").text


def test_the_owner_of_a_risk_has_its_review(client, db, alpha, team):
    """Coming up, My work and the finding name the same person, whoever it was handed to and wherever."""
    fid, ids = team
    until = (datetime.now(UTC) + timedelta(days=20)).strftime("%Y-%m-%dT00:00:00Z")
    findings.accept(db, fid, "ann", "Agreed with the client", until, ids["ben"])

    def has_it() -> tuple:
        [item] = [i for i in upcoming.collect(db, [store.get_tenant(db, alpha)]).items if i.type == upcoming.RISK]
        row = item_states.of(item_states.load(db, [alpha]), item)
        return item, row["handed_to"], _row(db, fid)["accepted_owner"]

    item, *who = has_it()
    assert who == [ids["ben"], ids["ben"]]
    work = my_work.build(db, [store.get_tenant(db, alpha)], lambda kind, tenant_id: True, holder=ids["ben"])
    assert [j.item.key for j in work.of(ids["ben"]).jobs] == [item.key]
    login(client, "ann")
    ann = db.execute("SELECT id FROM users WHERE username = 'ann'").fetchone()[0]
    for to, holder in ((ann, ann), ("", None)):
        client.post(f"/tenants/{alpha}/work/hand", data={"key": f"due:{item.type}", "item": item.key, "to": to})
        _, *who = has_it()
        assert who == [holder, holder]
    # Accepted again with somebody else, who hasn't said it's in hand.
    item_states.keep_item(db, item_states.load(db, [alpha]), item, handed_to=ann, in_hand_by="ann", in_hand_at=iso(0))
    findings.accept(db, fid, "ann", "Still agreed", until, ids["ben"])
    assert has_it()[1:] == (ids["ben"], ids["ben"])
    assert item_states.of(item_states.load(db, [alpha]), item)["in_hand_at"] is None


def test_a_risks_review_only_goes_to_who_can_open_the_finding(client, db, alpha, team):
    """Coming up is for more people than findings are, and whoever has a risk's review is its owner."""
    fid, ids = team
    until = (datetime.now(UTC) + timedelta(days=20)).strftime("%Y-%m-%dT00:00:00Z")
    login(client, "ann")
    ann = db.execute("SELECT id FROM users WHERE username = 'ann'").fetchone()[0]
    findings.accept(db, fid, "ann", "Agreed with the client", until, ann)
    ben = db.execute("SELECT * FROM users WHERE id = ?", (ids["ben"],)).fetchone()
    roles.set_overrides(db, "admin", ben, [roles.Override("reports.security", alpha, False)])
    [item] = [i for i in upcoming.collect(db, [store.get_tenant(db, alpha)]).items if i.type == upcoming.RISK]
    form = {"key": f"due:{item.type}", "item": item.key, "to": ids["ben"]}
    for url in (f"/tenants/{alpha}/work/hand", f"/tenants/{alpha}/today/hand"):
        client.post(url, data=form)
        assert _row(db, fid)["accepted_owner"] == ann, url
    [job] = my_work.build(db, [store.get_tenant(db, alpha)], lambda kind, tenant_id: True, holder=ann).of(ann).jobs
    said = client.post("/my-work/hand", data={"person": ann, "job": job.id, "to": ids["ben"]}, follow_redirects=True)
    assert _row(db, fid)["accepted_owner"] == ann and "can open these" in said.text
