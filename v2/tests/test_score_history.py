"""Which Secure Score controls changed each day (score_history.py): 90 days at first, then what's new."""

from datetime import UTC, date, datetime, timedelta

import responses

from officesentry import lifecycle, retention, score_history, store
from officesentry.score_history import Change, Control
from tests.test_collectors import V1, _run, factory  # noqa: F401

FIRST = date(2026, 7, 1)


def day(n: int) -> str:
    return (FIRST + timedelta(days=n)).isoformat()


def score(n: int, total: float = 40.0, **controls) -> dict:
    """A day's score. Each control is its points, or (points, status)."""
    said = {k: v if isinstance(v, tuple) else (v, None) for k, v in controls.items()}
    return {
        "createdDateTime": f"{day(n)}T00:00:00Z",
        "currentScore": total,
        "maxScore": 100.0,
        "controlScores": [
            {"controlName": k, "score": points, "scoreInPercentage": points * 10.0, "implementationStatus": status}
            for k, (points, status) in said.items()
        ],
    }


def rows(db, tenant_id) -> list[tuple]:
    return [
        tuple(r)[1:]
        for r in db.execute(
            "SELECT * FROM secure_score_changes WHERE tenant_id = ? ORDER BY day, control", (tenant_id,)
        )
    ]


@responses.activate
def test_the_first_read_fills_ninety_days_and_the_second_adds_nothing(db, two_tenants, factory):  # noqa: F811
    alpha, bravo = two_tenants
    scores = [score(n, mfa=5 if n < 60 else 10, legacy=8) for n in range(90)][::-1]
    pages = [scores[i : i + 5] for i in range(0, 90, 5)]  # as Microsoft sends them, newest first
    for i, page in enumerate(pages):
        more = {"@odata.nextLink": f"{V1}/security/secureScores?$skiptoken={i + 1}"} if i + 1 < len(pages) else {}
        match = [responses.matchers.query_param_matcher({"$skiptoken": str(i)} if i else {"$top": "90"})]
        responses.get(f"{V1}/security/secureScores", json={"value": page, **more}, match=match)
    _run(db, alpha, "secure_score", factory)
    days = "SELECT COUNT(*) FROM secure_score_days WHERE tenant_id = ?"
    assert db.execute(days, (alpha,)).fetchone()[0] == 90
    stored = rows(db, alpha)
    assert [r[:2] for r in stored] == [("legacy", day(0)), ("mfa", day(0)), ("mfa", day(60))]
    _run(db, alpha, "secure_score", factory)
    assert rows(db, alpha) == stored and db.execute(days, (alpha,)).fetchone()[0] == 90
    [change] = score_history.changes(db, alpha, day(0), day(89))
    assert change == Change(day(60), "mfa", Control(5, 50, None), Control(10, 100, None))
    assert rows(db, bravo) == [] and score_history.changes(db, bravo, day(0), day(89)) == []


def test_status_words_new_and_dropped_controls_are_changes(db, two_tenants):
    alpha, _ = two_tenants
    assert score_history.keep(db, alpha, [score(0, a=(1, "1 of 9 people")), score(1, a=(1, "2 of 9 people"), b=3)]) == 2
    assert score_history.keep(db, alpha, [score(3, b=3), score(2, a=(1, "2 of 9 people"), b=3)]) == 2
    got = [(c.day, c.control, c.before and c.before.status, c.after and c.after.status) for c in _all(db, alpha)]
    assert got == [
        (day(1), "a", "1 of 9 people", "2 of 9 people"),
        (day(1), "b", None, None),
        (day(3), "a", "2 of 9 people", None),
    ]
    assert set(score_history.controls_on(db, alpha, day(2))) == {"a", "b"}
    assert set(score_history.controls_on(db, alpha, day(9))) == {"b"}
    assert score_history.changes(db, alpha, day(2), day(3))[0].before == Control(1, 10, "2 of 9 people")
    assert score_history.controls_on(db, alpha, day(-1)) == {}


def _all(db, tenant_id):
    return score_history.changes(db, tenant_id, day(0), day(200))


def test_the_last_day_is_done_again_and_earlier_ones_are_left(db, two_tenants):
    alpha, _ = two_tenants
    score_history.keep(db, alpha, [score(0, a=1), score(1, a=2)])
    assert score_history.keep(db, alpha, [score(0, a=9), score(1, a=1), score(2, a=1)]) == 1
    assert score_history.controls_on(db, alpha, day(0))["a"].score == 1
    assert _all(db, alpha) == []  # Microsoft put its second day right


def test_a_day_without_controls_says_nothing(db, two_tenants):
    alpha, _ = two_tenants
    odd = {"createdDateTime": f"{day(1)}T00:00:00Z", "controlScores": [None, {"controlName": 7}]}
    assert score_history.keep(db, alpha, [score(0, a=1), odd, {"createdDateTime": None}, score(2, a=1)]) == 2
    assert _all(db, alpha) == []


def test_they_go_with_the_daily_history(db, two_tenants):
    alpha, bravo = two_tenants
    for tenant in (alpha, bravo):
        score_history.keep(db, tenant, [score(n, a=1 if n < 40 else 2, b=n // 45) for n in range(90)])
    now = datetime(2026, 10, 20, tzinfo=UTC)  # three months back is 20 July, the 20th day
    retention.prune_state(db, 3, now, whose=store.Whose.only([alpha]))
    first = db.execute("SELECT MIN(day), COUNT(*) FROM secure_score_days WHERE tenant_id = ?", (alpha,)).fetchone()
    assert tuple(first) == ("2026-07-20", 71)
    assert score_history.controls_on(db, alpha, "2026-07-20") == {"a": Control(1, 10, None), "b": Control(0, 0, None)}
    assert [c.day for c in _all(db, alpha)] == [c.day for c in _all(db, bravo)] == [day(40), day(45)]
    retention.prune_state(db, 3, now + timedelta(days=900))
    assert score_history.controls_on(db, bravo, day(500)) == {"a": Control(2, 20, None), "b": Control(1, 10, None)}
    lifecycle.delete_tenant(db, store.get_tenant(db, alpha), "test")
    assert rows(db, alpha) == [] and rows(db, bravo)
