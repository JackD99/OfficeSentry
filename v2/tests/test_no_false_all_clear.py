"""A client is never told all is well on the strength of what their copy leaves out: the copy says that something was
left out, and nobody approves a month before somebody decided about each serious problem the client won't see."""

import json
import re
from dataclasses import replace
from html import unescape
from io import BytesIO

import pytest
from openpyxl import load_workbook

from officesentry import client_portal, delivery, month_end, store, worker
from officesentry.reports import benchmark, designs, monthly_review, review_papers, summary
from tests.conftest import approve, login, make_user
from tests.seed import seed_tenant
from tests.test_email import _smtp_ready, fake_smtp, sends  # noqa: F401 (autouse fixture)
from tests.test_month_end import _plan, this_month, work

KEY = "software_attacks"  # high in the seed, and nobody has picked its report (Software weaknesses) for the client
OTHER = "admin_mfa"  # in every client's copy until a reviewer leaves it out
REASON = "Pat asked us to wait for the new laptops"
CLEAR = ("In good shape", "good shape", "passed every", "No open findings", "Nothing needs doing", "it passed")


@pytest.fixture
def period():
    return this_month()


@pytest.fixture
def alpha(db, two_tenants, monkeypatch):
    """A client whose one open problem is one that nobody picked for them. PDFs come back as their pages."""
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: True)
    monkeypatch.setattr("officesentry.reports.export.to_pdf", lambda html, base_url: html.encode())
    build = monthly_review.build

    def only_it(*args, **kwargs):
        report = build(*args, **kwargs)
        for r in report.results:
            if r.key != KEY and r.status == "fail":
                r.status, r.findings = "pass", []
        report.counts = {s: 0 for s in report.counts} | {"high": 1}
        return report

    monkeypatch.setattr(monthly_review, "build", only_it)
    monkeypatch.setattr("officesentry.web.client_review.build", only_it)
    seed_tenant(db, two_tenants[0])
    db.execute("DELETE FROM findings WHERE rule_key != ?", (KEY,))
    return two_tenants[0]


@pytest.fixture
def seeded(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return two_tenants[0]


def _ready(client, db, *tenants, **plan):
    _smtp_ready(db)
    for t in tenants:
        delivery.add_contact(db, t, "IT", f"it@{t}.example.com")
    make_user(db, "admin")
    login(client, "admin")
    _plan(client, tenants, **plan)


def _review(db, tenant_id, month=None):
    report = monthly_review.build(db, store.get_tenant(db, tenant_id))
    return monthly_review.client_copy(
        report, month or month_end.report_context(db, tenant_id, this_month(), staff=False)["month_end"]
    )


def _keep_out(db, tenant_id, period, reason=REASON):
    for p in month_end.undecided(db, tenant_id, period):
        month_end.decide(db, tenant_id, period, p, "admin", include=False, reason=reason)


def _words(html: str) -> str:
    """What a page says, without its markup, styles and scripts."""
    html = re.sub(r"<(style|script|title).*?</\1>", " ", html, flags=re.S)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)))


def _stamp(client, period, tenant_id, key=KEY):
    page = client.get(f"/reporting/{period}/{tenant_id}").text
    return re.search(rf'name="about-{key}" value="(\w+)"', page)[1]


def _decide(client, period, tenant_id, do, reason="", key=KEY, stamp=None):
    stamp = stamp or _stamp(client, period, tenant_id, key)
    data = {f"do-{key}": do, f"reason-{key}": reason, f"about-{key}": stamp}
    return client.post(f"/reporting/{period}/{tenant_id}/decide", data=data, follow_redirects=True).text


# -- What the client is told ---------------------------------------------------------------------------------------


def test_nothing_the_client_gets_reads_as_all_clear(client, db, alpha, period):
    """Their home, their report, the email and every file on it, for a client whose only problem is a hidden one."""
    doc = json.loads(json.dumps(designs.STARTERS["executive"][2]))
    board = designs.create(db, "Board pack", "admin", doc)
    title = next(r.title for r in monthly_review.build(db, store.get_tenant(db, alpha)).failing)
    _ready(client, db, alpha, reports=["review", "review-summary", designs.key_of(board)])
    _keep_out(db, alpha, period)
    approve(client, f"/reporting/{period}/{alpha}/approve")
    work(client)
    ((_, _, msg, _),) = sends()
    said = {kind: _words(msg.get_body((kind,)).get_content()) for kind in ("plain", "html")}
    for part in msg.iter_attachments():
        name, data = part.get_filename(), part.get_payload(decode=True)
        if name.endswith(".xlsx"):
            book = load_workbook(BytesIO(data))
            said[name] = " ".join(
                str(c) for s in book for row in s.iter_rows(values_only=True) for c in row if c is not None
            )
            cover = {str(r[0]): r for r in book.worksheets[0].iter_rows(values_only=True) if r[0]}
            assert not any(0 in r or "0" in r for k, r in cover.items() if "attention" in k.lower()), cover
        else:
            said[name] = _words(data.decode())
    client.post("/logout")
    make_user(db, "jo", role="client", tenants=[alpha])
    login(client, "jo")
    for path in ("/", f"/tenants/{alpha}/report", f"/tenants/{alpha}/findings"):
        page = client.get(path, follow_redirects=True)
        assert page.status_code == 200, path
        said[path] = _words(page.text)
    assert len(said) == 9, said.keys()
    for where, text in said.items():
        assert summary.LEFT_OUT in text, where
        assert not [c for c in CLEAR if c in text], where
        assert not re.search(r"\b0 (checks|need|critical)|attention:? 0\b", text, re.I), where
        assert title not in text and "Google Chrome" not in text and REASON not in text, where


def test_the_verdict_is_never_better_than_what_was_found(db, alpha):
    """Only what's worse than anything shown changes the verdict. Anything left out is said."""
    copy = _review(db, alpha)
    verdict = summary.monthly(copy).verdict
    assert not copy.failing and copy.withheld.worst == "high"
    assert (verdict.label, verdict.tone, verdict.left_out) == (summary.PART_SHOWN, "medium", summary.LEFT_OUT)


def test_a_worse_problem_left_out_keeps_needs_attention(db, seeded):
    full = monthly_review.build(db, store.get_tenant(db, seeded))
    worst = {r.key for r in full.failing if r.severity == "critical"}
    copy = monthly_review.leave_out(full, {f"check:{k}" for k in worst})
    assert worst and copy.counts["critical"] == 0 and copy.withheld.worse_than("high")
    verdict = summary.monthly(copy).verdict
    assert verdict.label == "Needs attention" and verdict.left_out
    # The team's own page has the whole report, and says nothing about a cut.
    assert full.withheld is None and summary.monthly(full).verdict.left_out == ""


def test_leaving_out_a_check_with_nothing_wrong_says_nothing(db, seeded):
    full = monthly_review.build(db, store.get_tenant(db, seeded))
    fine = full.passing[0].key
    copy = monthly_review.leave_out(full, {f"check:{fine}"})
    assert fine not in {r.key for r in copy.results} and copy.withheld is None


def test_leaving_a_problem_out_never_improves_the_grade(db, seeded):
    full = monthly_review.build(db, store.get_tenant(db, seeded))
    copy = monthly_review.leave_out(full, {f"check:{r.key}" for r in full.failing})
    assert not copy.failing
    grade = benchmark.grades.grade
    assert grade(copy.judged).letter == grade(full.results).letter != grade(copy.results).letter


# -- Deciding before approving -------------------------------------------------------------------------------------


def test_one_approval_waits_for_the_decision(client, db, seeded, period):
    _ready(client, db, seeded)
    page = client.get(f"/reporting/{period}/{seeded}").text
    assert 'id="decide"' in page and "Decide first" in page and 'form="approve-form"' not in page
    # The form isn't on the page, so this is one left open from before, with everything else as it is now.
    seen = month_end.looked_at(db, month_end.store.get_tenant(db, seeded), period)
    said = client.post(f"/reporting/{period}/{seeded}/approve", data={"seen": seen}, follow_redirects=True).text
    assert unescape(month_end.DECIDE) in unescape(said)
    assert work(client) == 0 and sends() == []
    # Leaving it out takes a reason. The page shows it to the team, the log only says which check.
    assert "Say why for 1 problem" in unescape(_decide(client, period, seeded, "out", "  "))
    assert month_end.undecided(db, seeded, period)
    assert REASON in _decide(client, period, seeded, "out", REASON)
    assert not month_end.undecided(db, seeded, period)
    log = [tuple(r) for r in db.execute("SELECT action, detail FROM audit_log WHERE action LIKE 'report_problem_%'")]
    assert log == [("report_problem_kept_out", f"{period}: {KEY}")]
    approve(client, f"/reporting/{period}/{seeded}/approve")
    assert work(client) == 1 and len(sends()) == 1
    assert month_end.state_of(db, seeded, period) == "sent"


def test_approving_many_at_once_never_skips_it(client, db, two_tenants, period):
    alpha, bravo = two_tenants
    for t in two_tenants:
        seed_tenant(db, t)
    _ready(client, db, alpha, bravo)
    _keep_out(db, bravo, period)
    page = client.get(f"/reporting/{period}").text
    ticks = re.findall(r'name="tenants" value="(\d+)"', page)
    assert ticks == [str(bravo)] and "1 serious problem the client won't see" in unescape(page)
    # A form that ticks it anyway, as a page left open would.
    said = approve(
        client, f"/reporting/{period}/approve", data={"tenants": [str(alpha), str(bravo)]}, follow_redirects=True
    ).text
    assert "there are serious problems the client won't see: Alpha Ltd" in unescape(said)
    work(client)
    assert month_end.state_of(db, alpha, period) != "sent" and month_end.state_of(db, bravo, period) == "sent"
    assert len(sends()) == 1


def test_the_worker_refuses_a_month_that_was_queued_without_one(client, db, seeded, period):
    """An approval already waiting when the update arrives, or a problem found while it waited."""
    worker._load_modules()
    _ready(client, db, seeded)
    _keep_out(db, seeded, period)
    approve(client, f"/reporting/{period}/{seeded}/approve")
    assert db.execute("SELECT COUNT(*) FROM tasks WHERE kind = 'approve' AND status = 'queued'").fetchone()[0] == 1
    db.execute("DELETE FROM report_decisions")
    db.execute("UPDATE tasks SET payload = json_remove(payload, '$.seen')")
    work(client)
    assert sends() == [] and month_end.state_of(db, seeded, period) in ("draft", "in_review")
    assert db.execute("SELECT error FROM tasks WHERE kind = 'approve'").fetchone()[0] == month_end.DECIDE


def test_more_of_it_is_asked_about_again(client, db, seeded, period):
    _ready(client, db, seeded)
    stamp = _stamp(client, period, seeded)
    _decide(client, period, seeded, "out", REASON)
    # Another one, on a page that was open since before it was found.
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, ?, 'attack|other', 'critical', 'Other app', '', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
        (seeded, KEY),
    )
    (problem,) = month_end.undecided(db, seeded, period)
    assert problem.severity == "critical" and problem.row["reason"] == REASON
    assert "Something changed after you opened this page" in _decide(client, period, seeded, "out", "x", stamp="0" * 20)
    assert month_end.undecided(db, seeded, period) and stamp
    # Fewer, or less serious, is still covered.
    db.execute("DELETE FROM findings WHERE object_id = 'attack|other'")
    assert not month_end.undecided(db, seeded, period)


def test_putting_it_in_shows_it_in_this_month_only(client, db, seeded, period):
    _ready(client, db, seeded)
    make_user(db, "analyst", role="analyst", all_tenants=True)
    client.post("/logout")
    login(client, "analyst")
    assert "Somebody who approves reviews has to put that in" in _decide(client, period, seeded, "in")
    assert KEY not in {r.key for r in _review(db, seeded).results}
    client.post("/logout")
    login(client, "admin")
    _decide(client, period, seeded, "in")
    copy = _review(db, seeded)
    assert KEY in {r.key for r in copy.failing} and copy.withheld.worst == "medium"  # what's left is small
    assert not month_end.undecided(db, seeded, period)
    nxt = month_end.shift_period(period, 1)
    assert [p.key for p in month_end.undecided(db, seeded, nxt)] == [KEY]
    assert KEY in client_portal.checks_held_back(db, seeded)  # what the portal shows them stays as it was chosen
    approve(client, f"/reporting/{period}/{seeded}/approve")
    work(client)
    ((_, _, msg, _),) = sends()
    title = next(r.problem for r in copy.failing if r.key == KEY)
    (book,) = [
        load_workbook(BytesIO(p.get_payload(decode=True)))
        for p in msg.iter_attachments()
        if ".xlsx" in p.get_filename()
    ]
    assert any(c == title for s in book for row in s.iter_rows(values_only=True) for c in row)
    assert not month_end.changed_since_approval(db, seeded, period)


def test_what_a_reviewer_leaves_out_is_asked_about_too(client, db, seeded, period):
    _ready(client, db, seeded)
    _decide(client, period, seeded, "out", REASON)
    answer = client.post(
        f"/reporting/{period}/{seeded}/leave-out",
        data={"op": "out", "item": f"check:{OTHER}"},
        headers={"Accept": "application/json"},
    ).get_json()
    assert set(answer["unseen"].split()) == {KEY, OTHER}
    assert [p.key for p in month_end.undecided(db, seeded, period)] == [OTHER]
    _decide(client, period, seeded, "out", "On the project plan", key=OTHER)
    assert not month_end.undecided(db, seeded, period)
    month_end.put_back(db, seeded, period, f"check:{OTHER}")  # the reason goes with it
    month_end.leave_out(db, seeded, period, f"check:{OTHER}", "admin")
    assert [p.key for p in month_end.undecided(db, seeded, period)] == [OTHER]
    _decide(client, period, seeded, "in", key=OTHER)
    assert OTHER in {r.key for r in _review(db, seeded).failing}


def test_last_months_reason_is_shown_and_has_to_be_given_again(client, db, seeded, period):
    _ready(client, db, seeded)
    _keep_out(db, seeded, month_end.shift_period(period, -1))
    page = client.get(f"/reporting/{period}/{seeded}").text
    assert REASON in unescape(page) and "Left out last time too" in page
    assert f'value="{REASON}"' not in page  # a reason nobody looked at again isn't one
    assert month_end.undecided(db, seeded, period)


def test_a_month_approved_before_the_update_stays_as_it_was(client, db, seeded, period):
    """Its copy was kept without saying anything was left out, and nothing about it may change."""
    _ready(client, db, seeded)
    _keep_out(db, seeded, period)
    approve(client, f"/reporting/{period}/{seeded}/approve")
    work(client)
    (stored,) = db.execute("SELECT approved_copy FROM report_reviews WHERE period = ?", (period,)).fetchone()
    old = json.loads(stored)
    assert old.pop("says_left_out") is True and "included" not in old
    db.execute("DELETE FROM report_decisions")
    db.execute("UPDATE report_reviews SET approved_copy = ?", (json.dumps(old),))
    assert not month_end.changed_since_approval(db, seeded, period)
    kept = month_end.report_context(db, seeded, period, staff=False, approved_only=True)["month_end"]
    copy = _review(db, seeded, kept)
    assert KEY not in {r.key for r in copy.results} and copy.withheld is None
    assert month_end.state_of(db, seeded, period) == "sent"


def test_an_automatic_plan_sends_and_says_it(app, db, vault, seeded, client):
    """Nobody approves these, so nobody can be asked: the copy says it all the same."""
    _ready(client, db, seeded, mode="auto")
    sid = db.execute("SELECT id FROM email_schedules").fetchone()[0]
    client.post(f"/schedules/{sid}/send", data={"from": "preview"})
    work(client)
    assert sends() and all(summary.LEFT_OUT in m.get_body(("plain",)).get_content() for _, _, m, _ in sends())


def test_decisions_keep_to_their_own_client(client, db, two_tenants, period):
    alpha, bravo = two_tenants
    for t in two_tenants:
        seed_tenant(db, t)
    make_user(db, "ana", role="analyst", tenants=[alpha])
    login(client, "ana")
    stamp = _stamp(client, period, alpha)
    data = {f"do-{KEY}": "out", f"reason-{KEY}": REASON, f"about-{KEY}": stamp}
    assert client.post(f"/reporting/{period}/{bravo}/decide", data=data).status_code == 404
    client.post(f"/reporting/{period}/{alpha}/decide", data=data)
    assert not month_end.undecided(db, alpha, period) and month_end.undecided(db, bravo, period)
    client.post("/logout")
    make_user(db, "jo", role="client", tenants=[alpha])
    login(client, "jo")
    assert client.post(f"/reporting/{period}/{alpha}/decide", data=data).status_code in (403, 404)
    db.execute("DELETE FROM tenants WHERE id = ?", (alpha,))
    assert db.execute("SELECT COUNT(*) FROM report_decisions").fetchone()[0] == 0


def _said(report) -> str:
    return " ".join(review_papers.page(report, None, "Harbour IT", {}).found)


def test_whats_open_is_never_nothing_serious_when_something_was_left_out(db, seeded):
    whole = monthly_review.build(db, store.get_tenant(db, seeded))
    serious = [r for r in whole.failing if r.severity in month_end.SERIOUS]
    assert "serious problems are still open" in _said(whole)
    copy = monthly_review.leave_out(whole, {f"check:{r.key}" for r in serious})
    assert "in this report could be tidied up" in _said(copy) and "serious" not in _said(copy)
    small = [r for r in whole.failing if r not in serious]
    assert "Nothing serious is open" in _said(replace(whole, results=small))


def test_whats_open_names_no_area_of_what_was_left_out(db, seeded):
    whole = monthly_review.build(db, store.get_tenant(db, seeded))
    by_area = {
        review_papers.AREAS[p.key]: {x.key for x in p.pulls if x.severity in month_end.SERIOUS}
        for p in whole.graded.parts
        if p.key in review_papers.AREAS
    }
    area, keys = next((a, k) for a, k in by_area.items() if k and a in _said(whole))
    copy = monthly_review.leave_out(whole, {f"check:{k}" for k in keys})
    assert "serious" in _said(copy) and area not in _said(copy)
