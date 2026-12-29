"""One verdict for each client: every serious security problem counts in the grade, the review's words come from the
letter, what was fixed is said beside it, and an install with clients sees whose grade changes before a client does."""

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path

import pytest

from officesentry import delivery, findings, grade_rules, grades, month_end, store
from officesentry.checks import RULES, Finding, RuleResult
from officesentry.reports import benchmark, monthly_review, our_standard, summary
from officesentry.snapshot import TenantSnapshot
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_benchmark import _collected, _figures
from tests.test_email import _row, _schedule
from tests.test_grade_pages import _page
from tests.test_month_end import _plan, this_month

SOFTWARE = "software_attacks"
ISO = "%Y-%m-%dT%H:%M:%SZ"


def _result(key, *severities, status=None, seen=False):
    found = [Finding(s, f"Item {i}", "", str(i), seen=seen) for i, s in enumerate(severities)]
    title = next(r.title for r in RULES if r.key == key)
    return RuleResult(key, title, "Area", status or ("fail" if found else "pass"), f"Found by {key}", "Do this.", found)


def _results(**changed):
    return [changed.get(r.key) or _result(r.key) for r in RULES]


def _tenant(db, tid):
    return store.get_tenant(db, tid)


def _wait(db):
    """As the migration leaves an install that had clients."""
    db.execute("INSERT INTO settings (key, value) VALUES (?, '')", (grade_rules.SETTING,))


def _only(db, tid, *keep):
    """Every open problem is an accepted risk, except what ``keep`` found."""
    for row in db.execute("SELECT id, rule_key FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (tid,)):
        if row["rule_key"] not in keep:
            findings.accept(db, row["id"], "admin", "known", None)


@pytest.fixture
def attacked(db, two_tenants):
    """A client whose only open problem is software under known attack."""
    seed_tenant(db, two_tenants[0])
    _only(db, two_tenants[0], SOFTWARE)
    return two_tenants[0]


# -- What counts -----------------------------------------------------------------------------------


def test_software_under_attack_keeps_a_client_from_an_a():
    results = _results(software_attacks=_result(SOFTWARE, "high"))
    now, before = grades.grade(results), grades.grade(results, rules=grade_rules.BEFORE)
    assert (before.letter, now.letter) == ("A", "D")
    assert [p.key for p in now.to_fix] == [SOFTWARE] and now.next_letter == "A"
    # Something smaller there doesn't mark a client down for what nobody could look for at another.
    assert grades.grade(_results(software_attacks=_result(SOFTWARE, "medium"))).letter == "A"


def test_directory_sync_that_stopped_is_an_e():
    assert grades.grade(_results(directory_sync_running=_result("directory_sync_running", "critical"))).letter == "E"


def test_a_high_problem_counts_in_a_part_that_isnt_graded():
    keys = next(p for p in grades.PARTS if p.key == "devices").checks
    none = {k: _result(k, status="unavailable") for k in keys} | {"device_encryption": _result(keys[0], "high")}
    none["device_encryption"] = _result("device_encryption", "high")
    now, before = grades.grade(_results(**none)), grades.grade(_results(**none), rules=grade_rules.BEFORE)
    assert (before.letter, now.letter) == ("A", "D")
    devices = next(p for p in now.parts if p.key == "devices")
    assert devices.grade is None and devices.letter == "D" and "not graded" in now.sentence("Alpha")


def test_what_the_letter_doesnt_say_is_said_beside_it():
    g = grades.grade(
        _results(
            software_attacks=_result(SOFTWARE, status="unavailable"),
            software_supported=_result("software_supported", status="unavailable"),
            mailbox_quota=_result("mailbox_quota", "high"),
        )
    )
    assert g.letter == "A"
    said = g.beside()
    assert said[0].startswith("Software couldn't be looked at") and "found by mailbox_quota" in said[1].lower()
    assert len(g.beside(shown={SOFTWARE})) == 1  # a client's copy without the check doesn't name what it found


def test_what_was_only_found_by_looking_at_what_happened_waits_too():
    results = _results(legacy_auth_blocked=_result("legacy_auth_blocked", "high", seen=True))
    assert grades.grade(results, rules=grade_rules.BEFORE).letter == "A" and grades.grade(results).letter == "D"


# -- The words fit the letter ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("severity", "letter", "label"),
    [
        ("critical", "E", "Action needed"),
        ("high", "D", "Needs attention"),
        ("medium", "C", "Some gaps to close"),
        ("low", "B", "In good shape"),
        (None, "A", "In good shape"),
    ],
)
def test_the_reviews_words_come_from_the_letter(db, attacked, severity, letter, label):
    report = monthly_review.build(db, _tenant(db, attacked))
    results = _results(**({"dkim_enabled": _result("dkim_enabled", severity)} if severity else {}))
    report.graded, report.results = grades.grade(results), results
    verdict = summary.monthly(report).verdict
    assert (report.graded.letter, verdict.grade, verdict.label) == (letter, letter, label)
    assert verdict.tone == {"E": "critical", "D": "high", "C": "medium"}.get(letter, "ok")


def test_a_serious_problem_outside_the_grade_doesnt_change_the_words(db, attacked):
    report = monthly_review.build(db, _tenant(db, attacked))
    report.results = _results(mailbox_quota=_result("mailbox_quota", "high"))
    report.graded = grades.grade(report.results)
    verdict = summary.monthly(report).verdict
    assert (verdict.grade, verdict.label) == ("A", "In good shape")
    assert any("isn't about security: found by mailbox_quota" in line for line in verdict.said)


def test_one_sentence_says_the_grade_and_our_standard():
    g = grades.grade(_results(software_attacks=_result(SOFTWARE, "high")))

    class Held:
        held_to, waiting, total, standard = ["Gold"], False, 12, "Gold"

        def __init__(self, result, missing=0):
            self.result, self.missing = result, missing

        def having(self, state):
            return [None] * self.missing if state == our_standard.MISSING else []

    first = "Alpha is a D because of Devices: found by software_attacks"
    assert grades.story(g, "Alpha") == f"{first}."
    assert grades.story(g, "Alpha", Held(our_standard.BELOW, 3)) == (
        f"{first}, and it's below Gold, with 3 of 12 promised checks missing."
    )
    assert "it meets Gold, which doesn't promise that" in grades.story(g, "Alpha", Held(our_standard.MEETS))


# -- What was done -----------------------------------------------------------------------------------


def _aged(db, tid, days=400):
    then = (datetime.now(UTC) - timedelta(days=days)).strftime(ISO)
    _collected(db, tid, then)
    db.execute("UPDATE findings SET first_seen = ?, last_seen = ? WHERE tenant_id = ?", (then, then, tid))
    db.execute("UPDATE findings SET accepted_at = ? WHERE tenant_id = ? AND accepted_at IS NOT NULL", (then, tid))


def _fix(db, tid, key):
    db.execute(
        "UPDATE findings SET resolved_at = ? WHERE tenant_id = ? AND rule_key = ? AND resolved_at IS NULL",
        ((datetime.now(UTC) - timedelta(days=40)).strftime(ISO), tid, key),
    )


def test_a_letter_that_hasnt_moved_still_says_what_was_done(db, two_tenants):
    tid = two_tenants[0]
    seed_tenant(db, tid)
    _aged(db, tid)
    n = db.execute("SELECT COUNT(*) FROM findings WHERE tenant_id = ? AND rule_key = 'admin_mfa'", (tid,)).fetchone()[0]
    _fix(db, tid, "admin_mfa")
    standing = findings.standing(TenantSnapshot(db, _tenant(db, tid)), datetime.now(UTC))
    now = grades.grade([_result("admin_mfa") if r.key == "admin_mfa" else r for r in standing])
    done = grades.progress(db, tid, now)
    assert n and f"{n} problem{'s were' if n > 1 else ' was'} fixed, and Admin accounts went from E to" in done.done()
    assert f"What stands between you and a {now.next_letter}" in done.text("you")
    assert "nothing was fixed" in done.done(shown=set())  # a copy without the check doesn't count it


def test_a_copy_reads_the_same_whatever_it_leaves_out(db, two_tenants):
    """Two clients alike but for the problem their copy leaves out, in another part and of another kind: every word
    beside their grade is the same."""
    said = []
    for tid, hidden in zip(two_tenants, ("software_attacks", "external_forwarding"), strict=True):
        seed_tenant(db, tid)
        _only(db, tid, hidden, "spf_record")
        _aged(db, tid)
        db.execute("UPDATE findings SET first_seen = ? WHERE rule_key = ?", (datetime.now(UTC).strftime(ISO), hidden))
        report = monthly_review.build(db, _tenant(db, tid))
        copy = monthly_review.leave_out(report, {f"check:{k}" for k in ("software_attacks", "external_forwarding")})
        assert copy.withheld and copy.graded.letter == "D"
        verdict = summary.monthly(copy).verdict
        said.append([verdict.grade, verdict.label, verdict.detail, verdict.left_out, *verdict.said])
    assert said[0] == said[1]
    text = " ".join(said[0])
    assert "Ask us what stands between you and a better grade." in text and "that this report covers" in text


def test_what_a_copy_shows_at_the_letters_level_is_still_named(db, attacked):
    _aged(db, attacked)
    done = grades.progress(db, attacked, grades.assess(db, _tenant(db, attacked)))
    assert "There may be more that isn't in this report." in done.next("you", {SOFTWARE}, less=True)
    assert "software" in done.next("you", {SOFTWARE}, less=True)


def test_a_risk_that_was_accepted_isnt_called_a_fix(db, two_tenants):
    tid = two_tenants[0]
    seed_tenant(db, tid)
    _aged(db, tid)
    _only(db, tid, SOFTWARE)
    n = db.execute("SELECT COUNT(*) FROM findings WHERE accepted_at IS NOT NULL").fetchone()[0]
    said = grades.progress(db, tid, grades.assess(db, _tenant(db, tid))).done()
    assert f"nothing was fixed and {n} problems were accepted as a risk, and Admin accounts went from E to A" in said


def test_nothing_improved_is_said_too(db, attacked):
    _aged(db, attacked)
    graded = grades.assess(db, _tenant(db, attacked))
    said = grades.progress(db, attacked, graded).text("you")
    assert "nothing was fixed, and no part of the grade is better yet." in said
    assert "What stands between you and an A:" in said


# -- An install that has clients ----------------------------------------------------------------------


def test_the_migration_waits_only_where_there_are_clients(db, connection_id):
    assert grade_rules.since(db) is None  # a new install has nothing to start
    store.create_tenant(db, "Alpha Ltd", "alpha.onmicrosoft.com", connection_id)
    db.executescript(
        (Path(grade_rules.__file__).parent / "migrations/0122_grade_counts_more.sql").read_text(encoding="utf-8")
    )
    assert grade_rules.waiting(db)


def test_nothing_changes_for_anyone_until_its_started(client, db, attacked, nothing_unpicked):
    _wait(db)
    tenant = _tenant(db, attacked)
    make_user(db, "boss")
    make_user(db, "pat", role="client", tenants=[attacked])
    assert grades.rows(db, [tenant])[attacked].letter == grades.stored_letter(db, attacked) == "A"
    report = monthly_review.build(db, tenant)
    assert report.graded.letter == "A" and summary.monthly(report).verdict.grade == ""
    login(client, "pat")
    home = _page(client, f"/tenants/{attacked}")
    assert 'class="grade a"' in home and "What stands between" not in home
    client.post("/logout")

    login(client, "boss")
    assert "See which clients' grades will change" in unescape(_page(client, "/"))
    page = unescape(_page(client, "/grades/change"))
    assert "1 of 1 client will get a different grade" in page  # the other one has no grade
    row = page.split("Alpha Ltd</a>")[1].split("</tr>")[0]
    assert re.findall(r'class="grade xs (\w)"', row) == ["a", "d"] and f"#check-{SOFTWARE}" in row
    assert "This will be a D" in _page(client, f"/tenants/{attacked}/grade")

    assert client.post("/grades/change").status_code == 302
    assert not grade_rules.waiting(db)
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'grades_count_more'").fetchone()[0] == 1
    assert grades.stored_letter(db, attacked) == "D"  # at once, before the row is worked out again
    assert "See which clients" not in _page(client, "/")
    row = grades.rows(db, [tenant])[attacked]
    assert row.letter == "D" and re.fullmatch(r"A until .+, when grades began to count more", row.trend.text)
    client.post("/grades/change")  # pressing it twice doesn't move the date
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'grades_count_more'").fetchone()[0] == 1
    client.post("/logout")

    login(client, "pat")
    home = unescape(_page(client, f"/tenants/{attacked}"))
    assert 'class="grade d"' in home and "Needs attention" in home and "when grades began to count more" in home


def test_who_sees_the_list_and_who_starts_it(client, db, two_tenants):
    alpha, bravo = two_tenants
    for tid in two_tenants:
        seed_tenant(db, tid)
        _only(db, tid, SOFTWARE)
    _wait(db)
    make_user(db, "ann", role="analyst", tenants=[alpha])
    make_user(db, "pat", role="client", tenants=[alpha])
    login(client, "ann")
    page = _page(client, "/grades/change")
    assert "Alpha Ltd" in page and "Bravo Inc" not in page and "Start for every client" not in page
    assert client.post("/grades/change").status_code == 403 and grade_rules.waiting(db)
    client.post("/logout")
    login(client, "pat")
    assert client.get("/grades/change").status_code in (403, 404)
    assert client.post("/grades/change").status_code in (403, 404) and grade_rules.waiting(db)


def test_a_month_approved_before_keeps_its_letter_and_words(client, db, attacked):
    tenant = _tenant(db, attacked)
    started = datetime.now(UTC)
    db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (grade_rules.SETTING, started.strftime(ISO)))
    report = monthly_review.build(db, tenant)
    month = {"hidden": set(), "held_back": set(), "says_left_out": True}
    month |= month_end.report_context(db, attacked, this_month(), staff=False)["month_end"]

    def copy(approved):
        return monthly_review.client_copy(report, month | {"approved_at": approved})

    old = copy((started - timedelta(days=1)).strftime(ISO))
    new = copy((started + timedelta(minutes=1)).strftime(ISO))
    assert (old.graded.letter, new.graded.letter) == ("A", "D")
    assert summary.monthly(old).verdict.grade == "" and summary.monthly(new).verdict.grade == "D"
    assert old.as_approved and not new.as_approved


def test_a_month_approved_before_copies_said_so_names_nothing_left_out(db, attacked):
    """It doesn't say that something was left out, so a line on what's next would give the name away."""
    _aged(db, attacked)
    report = monthly_review.build(db, _tenant(db, attacked))
    before = summary.monthly(report).verdict
    assert "software" in before.detail and "the most urgent one above" in " ".join(before.said)
    month = {"hidden": {f"check:{SOFTWARE}"}, "says_left_out": False, "approved_at": "2020-01-01T00:00:00Z"}
    copy = monthly_review.client_copy(report, month)
    assert copy.withheld is None and copy.graded.letter == "D"
    assert summary.monthly(copy).verdict.said == []


def test_other_clients_letters_wait_for_the_next_range(db, connection_id):
    """The range kept for the month is of letters by the old rules, so one by the new ones isn't set beside it."""
    ids = [store.create_tenant(db, f"Client {i}", f"c{i}.onmicrosoft.com", connection_id) for i in range(7)]
    db.execute("UPDATE tenants SET consented_at = '2026-01-01T00:00:00Z'")
    seed_tenant(db, ids[0])
    for tid in ids[1:]:
        _collected(db, tid)
        _figures(db, tid, 50)
    benchmark.freeze(db)

    def letter():
        found = benchmark.build(db, monthly_review.build(db, _tenant(db, ids[0])))
        return [f.compared for f in found.figures if f.measure.key == "letter"]

    assert letter() == [True]
    _wait(db)
    grade_rules.start(db)
    assert letter() == []


def test_the_email_and_the_review_page_say_the_same(client, db, attacked, nothing_unpicked):
    _aged(db, attacked)
    make_user(db, "boss")
    login(client, "boss")
    report = monthly_review.build(db, _tenant(db, attacked))
    said = summary.monthly(report).verdict.said
    assert said and "nothing was fixed" in said[0]
    page = unescape(_page(client, f"/tenants/{attacked}/report"))
    assert '<div class="verdict-grade"><b>D</b>' in page and all(line in page for line in said)
    _plan(client, [attacked])
    review = unescape(_page(client, f"/reporting/{this_month()}/{attacked}/evidence"))
    assert "Alpha Ltd is a D because of Devices" in review
    schedule = _row(db, "email_schedules", _schedule(db, attacked, [], reports=()))
    email = delivery.build_report_email(client.application, db, schedule, _tenant(db, attacked), [], attach=False).email
    for body in (email.text, email.html):
        assert "Grade D" in body and "nothing was fixed" in body


def test_a_long_list_is_cut_so_it_fits_a_cover():
    long = {k: _result(k, "high") for k in ("external_forwarding", "spf_record", "dkim_enabled", "smtp_auth")}
    for r in long.values():
        r.summary = f"{r.key} " + "x" * 90
    done = grades.Progress(grades.grade(_results(**long)), "2026-01-01T00:00:00Z", grades.Counter(), grades.Counter())
    assert done.next("you").endswith("; and 3 more checks.")


def test_a_client_isnt_told_that_what_was_left_out_began_to_count(client, db, attacked):
    """Without ``nothing_unpicked``: nobody picked the software report for the client, so its copy leaves that out."""
    _wait(db)
    grade_rules.start(db)
    make_user(db, "pat", role="client", tenants=[attacked])
    login(client, "pat")
    home = unescape(_page(client, f"/tenants/{attacked}"))
    assert 'class="grade d"' in home and summary.LEFT_OUT in home
    assert "began to count more" not in home and "oftware" not in home
    listed = unescape(_page(client, f"/tenants/{attacked}/findings"))
    assert "<tr data-name=" in listed or 'class="flag-' in listed  # and over a list that has rows
    assert summary.LEFT_OUT in listed


def _copy_says(report, letter_from: dict, hidden: str):
    """Every word beside the grade in a copy without ``hidden``, of a client with only these problems."""
    results = _results(**{key: _result(key, severity) for key, severity in letter_from.items()})
    graded = grades.grade(results)
    done = grades.Progress(graded, "2026-01-01T00:00:00Z", grades.Counter(), grades.Counter())
    full = replace(report, results=results, accepted=[], graded=graded, progress=done, grade_shown=True)
    verdict = summary.monthly(monthly_review.leave_out(full, {f"check:{hidden}"})).verdict
    return (verdict.grade, verdict.tone, verdict.label, verdict.headline, verdict.detail, *verdict.said)


@pytest.mark.parametrize("shown", ["low", "medium", "high"])
def test_the_words_dont_tell_what_isnt_in_the_grade_apart(db, attacked, shown):
    """A critical problem that doesn't count, left out of the copy, reads like a small one that does."""
    _aged(db, attacked)
    report = monthly_review.build(db, _tenant(db, attacked))
    outside = _copy_says(report, {"spf_record": shown, "licensed_disabled": "critical"}, "licensed_disabled")
    counted = _copy_says(report, {"spf_record": shown, "dkim_enabled": "low"}, "dkim_enabled")
    assert outside == counted and "good shape" not in outside[3] and "broadly" not in outside[3]


def test_an_a_isnt_promised_a_better_grade(db, attacked):
    _aged(db, attacked)
    said = _copy_says(
        monthly_review.build(db, _tenant(db, attacked)), {"licensed_disabled": "critical"}, "licensed_disabled"
    )
    assert said[0] == "A" and "better grade" not in " ".join(said)


def test_a_list_of_clients_has_the_letter_their_own_pages_have(client, db, attacked, two_tenants, nothing_unpicked):
    _wait(db)
    grades.rows(db, [_tenant(db, attacked)])
    db.execute(
        "INSERT INTO report_reviews (tenant_id, period, state, approved_at, updated_at) VALUES"
        " (?, ?, 'approved', ?, ?)",
        (attacked, this_month(), "2020-01-01T00:00:00Z", "2020-01-01T00:00:00Z"),
    )
    grade_rules.start(db)
    make_user(db, "pat", role="client", tenants=list(two_tenants))
    login(client, "pat")
    for path in ("/", f"/tenants/{attacked}"):
        assert re.findall(r'class="grade (\w)"', _page(client, path)) == ["a"], path
