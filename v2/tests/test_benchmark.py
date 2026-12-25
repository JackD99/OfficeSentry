"""Peer comparison (reports/benchmark.py): what it says about a client beside the MSP's others, and above all what
it never says about them: a name, a count, an extreme, or any figure fewer than five of them have."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta

import pytest

from officesentry import client_portal, grades, lifecycle, month_end, roles, store, worker
from officesentry.reports import benchmark, designs, export, monthly_review
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_roles import role_user

MONTH = date(2026, 12, 1)
# Secure Scores nobody could mistake for anything else on a page, with the lowest and highest well outside the range.
SCORES = (11.3, 41.7, 52.4, 63.6, 74.2, 97.9)
NAMES = ("Quokka Freight", "Wombat Legal", "Numbat Dental", "Bilby Foods", "Dugong Marine", "Echidna Studio")


def _peers(**fields) -> list[grades.Peer]:
    """One peer per value of the given field; the rest of its figures are missing."""
    ((key, values),) = fields.items()
    return [grades.Peer(**{"letter": None, key: v}) for v in values]


def _compare(mine, others) -> benchmark.Benchmark:
    return benchmark.compare(mine, benchmark.ranges(dict(enumerate(others, 1))), MONTH)


def _one(mine, others, key) -> benchmark.Figure:
    return next(f for f in _compare(mine, others).figures if f.measure.key == key)


# -- What a figure says ----------------------------------------------------------------------------------


def test_a_figure_needs_five_other_clients_that_have_it():
    mine = grades.Peer("C", score=50, mfa=80)
    four = _compare(mine, _peers(score=[10, 20, 30, 40]))
    assert not four.compared and four.sentence == ""
    assert {f.standing_label for f in four.figures} == {"Not enough clients to compare"}
    # Five other clients, but only four of them have the figure.
    gap = _one(mine, [*_peers(score=[10, 20, 30, 40]), grades.Peer("B")], "score")
    assert not gap.compared and gap.low is gap.median is gap.high is None
    five = _compare(mine, _peers(score=[10, 20, 30, 40, 60]))
    by_key = {f.measure.key: f for f in five.figures}
    assert by_key["score"].compared and not by_key["mfa"].compared and not by_key["letter"].compared


def test_figures_are_rounded_and_never_an_extreme():
    f = _one(grades.Peer(None, score=50), _peers(score=SCORES), "score")
    assert (f.low, f.median, f.high) == (45, 60, 70)
    assert not {10, 100} & {f.low, f.median, f.high}
    # With five others the quartiles and median are three clients' own figures, so a percentage is to the nearest 5.
    f = _one(grades.Peer(None, mfa=50), _peers(mfa=[12.4, 41.7, 58.1, 77.6, 93.9]), "mfa")
    assert (f.low, f.median, f.high) == (40, 60, 80)
    f = _one(grades.Peer(None, admins=3), _peers(admins=[2, 3, 4, 13, 27]), "admins")
    assert (f.low, f.median, f.high) == (3, 4, 15)  # to the nearest one below 10, five above
    f = _one(grades.Peer(None, waste_per_user=1.0), _peers(waste_per_user=[0, 0.3, 1.13, 1.8, 9]), "waste_per_user")
    assert (f.low, f.median, f.high) == (0.5, 1.0, 2.0)
    f = _one(grades.Peer("C"), _peers(letter=list("ABCDDE")), "letter")
    assert (f.low, f.median, f.high) == ("B", "C", "D")


@pytest.mark.parametrize(
    ("mine", "others", "standing"),
    [
        ({"score": 80}, {"score": SCORES}, "ahead"),
        ({"score": 20}, {"score": SCORES}, "behind"),
        ({"score": 72.4}, {"score": SCORES}, "usual"),  # rounds to the end of the range as shown
        ({"admins": 2}, {"admins": [4, 5, 6, 7, 8]}, "ahead"),  # fewer admins is better
        ({"admins": 12}, {"admins": [4, 5, 6, 7, 8]}, "behind"),
        ({"letter": "A"}, {"letter": list("CCDDE")}, "ahead"),
        ({"letter": "E"}, {"letter": list("ABBCC")}, "behind"),
        ({"severe": 0}, {"severe": [0, 0, 0, 0, 0]}, "usual"),
    ],
)
def test_standing(mine, others, standing):
    f = _one(grades.Peer(**{"letter": None, **mine}), _peers(**others), next(iter(mine)))
    assert f.standing == standing


def test_the_sentence_leads_with_where_the_client_stands():
    others = [grades.Peer("C", score=s, mfa=70 + i, admins=5) for i, s in enumerate(SCORES)]
    b = _compare(grades.Peer("C", score=95, mfa=10, admins=5), others)
    assert b.sentence == (
        "Ahead of most on Secure Score, behind most on users with MFA, and in the usual range on grade and "
        "privileged accounts."
    )
    assert b.only(lambda m: m.key == "score").sentence == "Ahead of most on Secure Score."


def _sees(*ids, deleted=False):
    return lambda measure, tid: deleted if tid is None else tid in ids


def test_someone_who_could_work_out_a_hidden_client_gets_no_range():
    mine, others = grades.Peer("C", score=50), [grades.Peer("B", score=s) for s in SCORES]
    full = _compare(mine, others)  # clients 1 to 6

    def shown(*ids):
        return full.seen_by(_sees(*ids)).compared

    assert shown(1, 2, 3, 4, 5, 6) and shown() and shown(1)  # all of them, or five or more hidden
    assert not shown(1, 2) and not shown(1, 2, 3, 4, 5)
    left = full.seen_by(_sees(1, 2, 3, 4, 5)).figures[1]
    assert (left.value, left.low, left.median, left.high, left.behind) == (50, None, None, None, ())
    # Figure by figure: only the clients behind it count, and only as far as the person opens that figure there.
    some = _compare(mine, [*_peers(score=SCORES), grades.Peer("B")]).seen_by(_sees(1, 2, 3, 4, 5, 6))
    assert {f.measure.key: f.compared for f in some.figures} == {"letter": False, "score": True}
    area = full.seen_by(lambda m, tid: tid != 6 or m.key == "letter")
    assert {f.measure.key: f.compared for f in area.figures} == {"letter": True, "score": False}


def test_a_deleted_client_never_makes_up_the_five_hidden_ones():
    kept = benchmark.ranges(dict(enumerate(_peers(score=SCORES), 1)))
    b = benchmark.compare(grades.Peer(None, score=50), kept, MONTH, existing={1, 2, 3, 4, 5})
    assert b.compared and b.figures[0].behind == (1, 2, 3, 4, 5)
    assert b.seen_by(_sees()).compared  # five that still exist are hidden
    assert not b.seen_by(_sees(1)).compared  # four, and the deleted one, which this person may have known
    assert not b.seen_by(_sees(1, 2, 3, 4, 5)).compared
    assert b.seen_by(_sees(1, 2, 3, 4, 5, deleted=True)).compared  # someone who sees every client


# -- Which clients it compares with ------------------------------------------------------------------------


def _now() -> str:
    return datetime.now(UTC).strftime(benchmark.ISO)


def _collected(db, tenant_id: int, when: str | None = None) -> None:
    when = when or _now()
    db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, 'users', 'succeeded', 'schedule', ?, ?)",
        (tenant_id, when, when),
    )


def _figures(db, tenant_id: int, score: float, letter: str = "C") -> None:
    """A client's stored rows, as the worker's daily pass leaves them."""
    kpis = {
        "secure_score.pct": score,
        "mfa.registered_pct": 91.0,
        "admins.privileged_principals": 4,
        "users.licensed": 40,
        "waste": 60.0,
    }
    data = {"kpis": [{"key": k, "label": k, "value": v} for k, v in kpis.items()], "counts": {"critical": 1, "high": 2}}
    db.execute(
        "INSERT OR REPLACE INTO rollup_cache (tenant_id, fingerprint, data, built_at) VALUES (?, 'x', ?, ?)",
        (tenant_id, json.dumps(data), _now()),
    )
    db.execute(
        "INSERT OR REPLACE INTO summary_cache (tenant_id, kind, fingerprint, data, built_at)"
        " VALUES (?, 'grade', 'x', ?, ?)",
        (tenant_id, json.dumps({"letter": letter}), _now()),
    )


def _cohort(db, connection_id, count: int = len(NAMES)) -> list[int]:
    ids = []
    for name, score in list(zip(NAMES, SCORES, strict=True))[:count]:
        tid = store.create_tenant(db, name, f"{name.split()[0].lower()}.onmicrosoft.com", connection_id)
        _collected(db, tid)
        _figures(db, tid, score)
        ids.append(tid)
    return ids


def _kept(db) -> dict[int, str]:
    rows = db.execute("SELECT tenant_id, fingerprint FROM summary_cache WHERE kind = 'peers'")
    return {r["tenant_id"]: r["fingerprint"] for r in rows}


def test_figures_are_kept_once_a_month(db, connection_id):
    ids = _cohort(db, connection_id)
    now = datetime.now(UTC)
    assert benchmark.freeze(db, now) == 6 and set(_kept(db)) == set(ids)
    before = benchmark._kept(db, ids[1], now)[:2]
    # A client's figures move and another client joins: this month's ranges don't, and the new one has none yet.
    _figures(db, ids[0], 88.8)
    late = store.create_tenant(db, "Late Ltd", "late.onmicrosoft.com", connection_id)
    _collected(db, late)
    _figures(db, late, 50)
    assert benchmark.freeze(db, now) == 0 and benchmark._kept(db, ids[1], now)[:2] == before
    assert benchmark._kept(db, late, now) is None
    following = (now.replace(day=1) + timedelta(days=32)).replace(day=1)
    for t in (*ids, late):
        _collected(db, t, following.strftime(benchmark.ISO))
    assert benchmark._kept(db, ids[1], following)[:2] == before  # last month's until the worker has kept this one's
    assert benchmark.freeze(db, following) == 7 and set(_kept(db).values()) == {f"{following:%Y-%m}"}
    # A worker stopped for months: figures that old aren't compared with.
    assert benchmark._kept(db, ids[1], following + timedelta(days=75)) is None


def test_nothing_is_kept_until_there_are_enough_clients(db, connection_id):
    ids = _cohort(db, connection_id, 5)  # each would have only four others
    assert benchmark.freeze(db) == 0 and _kept(db) == {}
    more = store.create_tenant(db, "Sixth", "sixth.onmicrosoft.com", connection_id)
    _collected(db, more)
    _figures(db, more, 60)
    assert benchmark.freeze(db) == 6 and set(_kept(db)) == {*ids, more}  # the next day, not the next month


def test_paused_archived_and_uncollected_clients_are_left_out(db, connection_id):
    ids = _cohort(db, connection_id)
    others = []
    for name in ("Paused", "Archived", "Stale", "Failed"):
        tid = store.create_tenant(db, name, f"{name.lower()}.onmicrosoft.com", connection_id)
        _figures(db, tid, 1.0)
        others.append(tid)
    paused, archived, stale, failed = others
    _collected(db, paused)
    _collected(db, archived)
    _collected(db, stale, (datetime.now(UTC) - timedelta(days=40)).strftime(benchmark.ISO))
    _collected(db, failed)
    db.execute("UPDATE runs SET status = 'failed' WHERE tenant_id = ?", (failed,))
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (paused,))
    lifecycle.archive(db, store.get_tenant(db, archived), "test")
    assert benchmark.freeze(db) == 6
    # They're behind nobody's range, though the ones that aren't archived get one of their own.
    assert set(_kept(db)) == {*ids, paused, stale, failed}
    for tid in _kept(db):
        ranges = benchmark._kept(db, tid, datetime.now(UTC))[1]
        assert ranges["score"]["behind"] == [i for i in ids if i != tid]


def test_what_is_kept_holds_no_other_clients_figure(db, connection_id):
    ids = _cohort(db, connection_id)
    benchmark.freeze(db)
    kept = json.loads(
        db.execute("SELECT data FROM summary_cache WHERE kind = 'peers' AND tenant_id = ?", (ids[0],)).fetchone()[0]
    )
    assert kept["score"] == {"range": [50, 65, 75], "behind": ids[1:]}
    assert all(set(k) == {"range", "behind"} and len(k["range"]) == 3 for k in kept.values())


@pytest.mark.parametrize("gone", ["archived", "deleted"])
def test_the_range_stays_when_a_client_behind_it_goes(client, db, compared, gone):
    """The difference between the range before and after would give that client's figure away."""
    alpha, ids = compared
    make_user(db, "admin")
    login(client, "admin")
    before = _card(client.get(f"/tenants/{alpha}").text, "</details>")
    assert "45% to 70%" in before
    for tid in ids[:2]:  # leaving four: with a range worked out afresh there would be none
        tenant = store.get_tenant(db, tid)
        lifecycle.archive(db, tenant, "test")
        if gone == "deleted":
            lifecycle.delete_tenant(db, store.get_tenant(db, tid), "test")
        assert _card(client.get(f"/tenants/{alpha}").text, "</details>") == before


def test_the_workers_daily_pass_keeps_them(db, connection_id, app):
    _cohort(db, connection_id)
    worker._daily(db, app.extensions["officesentry.config"])
    # The daily pass first rebuilds each client's row from its (empty) data, so there may be no figures in them,
    # but every client's row for the month is there.
    assert len(_kept(db)) == 6


# -- Where it shows ----------------------------------------------------------------------------------------


@pytest.fixture
def compared(db, two_tenants, connection_id):
    """Alpha, collected, among six other clients whose figures are kept for the month."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    ids = _cohort(db, connection_id)
    assert benchmark.freeze(db) >= 6
    return alpha, ids


def _show(db, *pages: str) -> None:
    client_portal.save(db, client_portal.Choice(frozenset({"review", *pages})), "test")


def _card(page: str, end: str = "</section>") -> str:
    return page.split('id="compare"')[1].split(end)[0] if 'id="compare"' in page else ""


def _says_nothing_of_the_others(text: str) -> None:
    for name in NAMES:
        assert name.split()[0] not in text
    for score in SCORES:  # nobody's own figure, exact or rounded, unless it's an end of the range
        assert f"{score:g}" not in text
    assert "11%" not in text and "98%" not in text
    assert not re.search(r"\b(6|six) (other )?(clients|organisations)", text)


def test_a_client_sees_it_only_when_the_msp_picked_it(client, db, compared):
    alpha, _ = compared
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    assert "compare" not in client_portal.SUGGESTED.pages and "compare" not in client_portal.EVERYTHING.pages
    for choice in (client_portal.SUGGESTED, client_portal.EVERYTHING):
        client_portal.save(db, choice, "test")
        assert not _card(client.get("/").text)
    _show(db, "grade", "compare")
    page = client.get("/").text
    card = _card(page)
    assert "How you compare" in card and "45% to 70%" in card and "<td>Grade</td>" in card
    assert "Usual range" in card and "none of them is named" in card
    _says_nothing_of_the_others(page)
    # The grade is only here when their page shows it at all.
    _show(db, "compare")
    card = _card(client.get("/").text)
    assert "45% to 70%" in card and "<td>Grade</td>" not in card
    _show(db, "grade", "compare")
    grades.set_shown(db, False, True)
    assert "<td>Grade</td>" not in _card(client.get("/").text)


def test_it_never_says_how_many_problems_a_copy_leaves_out(client, db, compared):
    alpha, _ = compared
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    _show(db, "grade", "compare")
    period = month_end.current_period("UTC")
    figure = "Open critical and high findings"
    report = monthly_review.build(db, store.get_tenant(db, alpha))
    left_out = next(r.key for r in report.failing if r.severity in ("critical", "high"))
    month_end.leave_out(db, alpha, period, f"check:{left_out}", "admin")
    page = client.get("/").text
    assert figure not in _card(page) and "<td>Grade</td>" in _card(page)
    assert "It may not count everything we found." in page
    copy = monthly_review.leave_out(report, {f"check:{left_out}"})
    assert figure in [f.measure.label for f in benchmark.build(db, report).figures]
    assert figure not in [f.measure.label for f in benchmark.build(db, copy).figures]


def test_a_client_never_sees_it_with_fewer_than_five_others(client, db, compared):
    alpha, ids = compared
    db.execute("DELETE FROM summary_cache WHERE kind = 'peers'")
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    _show(db, "grade", "compare")
    db.execute("UPDATE tenants SET enabled = 0 WHERE id IN (?, ?)", ids[:2])
    benchmark.freeze(db)
    assert not _card(client.get("/").text)


def test_figures_of_areas_the_person_cannot_open_stay_out(client, db, compared):
    alpha, _ = compared
    _show(db, "grade", "compare")
    uid = make_user(db, "client", role="client", tenants=[alpha])
    user = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    roles.set_overrides(db, "admin", user, [roles.Override("reports.identity", alpha, False)])
    login(client, "client")
    card = _card(client.get("/").text)
    assert "Secure Score" in card and "Users with MFA" not in card and "Privileged accounts" not in card


def test_staff_see_a_line_on_the_overview(client, db, compared):
    alpha, _ = compared
    # Limited to this one client: the range takes in clients they can't open, and says nothing about any.
    role_user(db, "limited", "second_line", tenants=[alpha])
    login(client, "limited")
    page = client.get(f"/tenants/{alpha}").text
    card = _card(page, "</details>")
    assert "Compared with your other clients:" in card and "45% to 70%" in card
    _says_nothing_of_the_others(page)
    db.execute("DELETE FROM summary_cache WHERE kind = 'peers'")
    assert not _card(client.get(f"/tenants/{alpha}").text)


def _design(db, *blocks) -> int:
    doc = {"settings": {}, "blocks": [{"kind": k, "width": "full", "settings": s} for k, s in blocks]}
    return designs.create(db, "Comparison", "test", doc)


def test_the_report_block(client, db, compared):
    alpha, _ = compared
    assert all("peers" not in [b["kind"] for b in doc["blocks"]] for _, _, doc in designs.STARTERS.values())
    did = _design(db, ("peers", {}))
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/designs/{did}").text
    assert "How you compare" in page and "45% to 70%" in page and "<td>Grade</td>" in page
    _says_nothing_of_the_others(page.split("block-peers")[1])
    assert client.get(f"/tenants/{alpha}/designs/{did}.pdf").status_code == 200
    grades.set_shown(db, False, True)
    assert "<td>Grade</td>" not in client.get(f"/tenants/{alpha}/designs/{did}").text
    db.execute("DELETE FROM summary_cache WHERE kind = 'peers'")
    assert "How you compare" not in client.get(f"/tenants/{alpha}/designs/{did}").text
    preview = client.get(f"/reporting/designs/{did}/preview?tenant={alpha}").text
    assert "Compared with other clients" in preview and "needs 5 other clients" in preview


def test_one_hidden_client_cannot_be_worked_out(client, db, compared, monkeypatch):
    """Someone who opens every client but one could take the others' figures away from the range. Nowhere shows it."""
    alpha, ids = compared
    did = _design(db, ("peers", {}))
    uid = role_user(db, "most", "second_line", tenants=[alpha, *ids[1:]])
    login(client, "most")
    period, seen = month_end.current_period("Europe/London"), []
    monkeypatch.setattr(export, "to_pdf", lambda html, *a, **k: seen.append(html) or b"%PDF-")

    def pages() -> dict[str, bool]:
        found = {
            "overview": client.get(f"/tenants/{alpha}").text,
            "design": client.get(f"/tenants/{alpha}/designs/{did}").text,
            "month-end preview": client.get(f"/reporting/{period}/{alpha}/preview?report=design:{did}").text,
            "editor preview": client.get(f"/reporting/designs/{did}/preview?tenant={alpha}").text,
        }
        assert client.get(f"/tenants/{alpha}/designs/{did}.pdf").status_code == 200
        found["download"] = seen.pop()
        return {name: "45% to 70%" in page for name, page in found.items()}

    assert not any(pages().values())
    db.execute("INSERT INTO user_tenants (user_id, tenant_id) VALUES (?, ?)", (uid, ids[0]))
    assert all(pages().values())  # every client behind it
    # Every client, but one of them without its identity reports: that client's MFA figure is the hidden one.
    user = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    roles.set_overrides(db, "admin", user, [roles.Override("reports.identity", ids[0], False)])
    login(client, "most")  # a change of access signs them out
    card = _card(client.get(f"/tenants/{alpha}").text, "</details>")
    assert "45% to 70%" in card and "90%" not in card
    # Only this client: six they can't open.
    roles.set_overrides(db, "admin", user, [])
    login(client, "most")
    db.execute("DELETE FROM user_tenants WHERE user_id = ? AND tenant_id <> ?", (uid, alpha))
    assert all(pages().values())


def test_a_client_account_with_several_clients_cannot_work_one_out(client, db, compared):
    alpha, ids = compared
    _show(db, "compare")
    uid = make_user(db, "group", role="client", tenants=[alpha, *ids[1:]])
    login(client, "group")
    for page in ("/", f"/tenants/{alpha}"):
        assert "Alpha Ltd" in (text := client.get(page).text) and "45% to 70%" not in text
    db.execute("DELETE FROM user_tenants WHERE user_id = ? AND tenant_id <> ?", (uid, alpha))
    assert "45% to 70%" in client.get(f"/tenants/{alpha}").text


def test_looking_at_a_clients_portal_gives_staff_no_more(client, db, compared):
    """The preview opens only that client, but the person looking still knows the clients they open."""
    alpha, ids = compared
    _show(db, "compare")
    uid = role_user(db, "most", "second_line", tenants=[alpha, *ids[1:]])
    login(client, "most")
    assert client.post(f"/tenants/{alpha}/client-portal/preview").status_code == 302
    page = client.get(f"/tenants/{alpha}").text
    assert "45% to 70%" not in page and "Compared with your other clients" not in page
    db.execute("INSERT INTO user_tenants (user_id, tenant_id) VALUES (?, ?)", (uid, ids[0]))
    assert "How you compare" in client.get(f"/tenants/{alpha}").text


def test_what_the_reviewer_left_out_stays_out(db, compared):
    alpha, _ = compared
    tenant = store.get_tenant(db, alpha)
    report = monthly_review.build(db, tenant)
    full = {f.measure.key: f.value for f in benchmark.build(db, report).figures}
    assert full["mfa"] == next(k.value for k in report.kpis if k.key == "mfa.registered_pct")
    period = month_end.current_period("Europe/London")
    month_end.leave_out(db, alpha, period, "kpi:mfa.registered_pct", "admin")
    hidden = month_end.report_context(db, alpha, period, staff=False)["month_end"]["hidden"]
    left = benchmark.build(db, monthly_review.leave_out(report, hidden))
    # Nobody picked some reports for them either, so a true number of findings would say how many problems that hides.
    assert {f.measure.key for f in left.figures} == set(full) - {"mfa", "severe"}
