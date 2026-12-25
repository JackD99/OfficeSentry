"""Our own checks (own_checks.py): that one never passes on missing data, never tells anybody about a report or a client
they can't open, and leaves nothing behind that reads as fixed when it's changed or deleted."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from html import unescape
from types import SimpleNamespace

import pytest

from officesentry import (
    alerts,
    azure,
    carry_over,
    delivery,
    grades,
    home,
    lifecycle,
    mail_access,
    own_check_alerts,
    own_check_runs,
    own_checks,
    retention,
    roles,
    standards,
    store,
    tasks,
    tenant_groups,
    worker,
)
from officesentry.auditlog import reading
from officesentry.db import connect, utcnow
from officesentry.own_check_runs import Built
from officesentry.reports import kept_rows, our_standard, precomputed
from officesentry.reports.data_reports import DataReport, Section
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.stored import unpack
from tests.test_alerts import configure
from tests.test_email import SENT, _smtp_ready, fake_smtp, sends  # noqa: F401

NOW = datetime.now(UTC)
FILTER = "f=inactive-members/admin:Yes"
TITLE, PROBLEM = "No admin is inactive", "An inactive account is still an admin"


def iso(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def make(db, **values) -> own_checks.Check:
    """A check of inactive members, for every client."""
    draft = own_checks.Draft(
        TITLE,
        PROBLEM,
        "high",
        "Ask, then switch it off",
        "inactive",
        "inactive-members",
        "Inactive members",
        FILTER,
        {"admin": "Admin"},
        everyone=True,
    )
    for name, value in values.items():
        setattr(draft, name, value)
    return own_checks.get(db, own_checks.save(db, draft, "sam")[0])


def change(db, check, **values) -> own_checks.Check:
    from officesentry.web.own_checks import _draft_of

    draft = _draft_of(check)
    for name, value in values.items():
        setattr(draft, name, value)
    own_checks.save(db, draft, "sam", check)
    return own_checks.get(db, check.id)


def table(*people, columns=("Account", "Admin"), title="Inactive members", **more) -> Section:
    """Rows of (name, admin?) with the name as the account's ID."""
    section = Section(title, list(columns), **more)
    for person in people:
        section.add(list(person))
    return section


def built(*sections, **more) -> Built:
    report = DataReport("inactive", "Inactive accounts", "", {}, NOW, list(sections))
    return Built(report, **{"read_at": iso(NOW), **more})


@pytest.fixture
def read(monkeypatch):
    """What the check's report has, for every client: ``read(Built)``."""
    held = SimpleNamespace(built=None)
    monkeypatch.setattr(own_check_runs, "build", lambda *a: held.built)

    def says(*people, **more):
        held.built = built(table(*people), **more)

    held.says = says
    return held


def run(db, tenant_id, now=NOW, alert=False):
    return own_check_runs.after_collection(db, store.get_tenant(db, tenant_id), now, alert)


def result(db, tenant_id, now=NOW) -> own_checks.Result:
    (found,) = own_checks.of_client(db, tenant_id, now)
    return found


def names(rows) -> list[str]:
    return sorted(r["subject"] for r in rows)


ANN, BOB, CAT = ("ann", "Yes"), ("bob", "Yes"), ("cat", "No")


# -- What it says ------------------------------------------------------------------------------------


def test_a_row_the_filter_leaves_is_a_finding_and_none_is_a_pass(db, two_tenants, read):
    make(db)
    alpha, _ = two_tenants
    assert result(db, alpha).state == "waiting"
    read.says(ANN, CAT)
    run(db, alpha)
    found = result(db, alpha)
    assert (found.state, found.name, names(found.open)) == ("fail", PROBLEM, ["ann"])
    read.says(CAT)
    assert run(db, alpha)["fixed"] == 1
    found = result(db, alpha)
    assert (found.state, found.name, found.open) == ("pass", TITLE, [])


@pytest.mark.parametrize(
    ("what", "why"),
    [
        (Built(None, "Users weren't read on 1 May"), "Users weren't read"),
        (built(table(title="Members away")), "no table called"),
        (built(table(columns=("Account", "Is admin"))), "no column called “Admin”"),
        (built(table(CAT, unread=("Admin",))), "couldn't be read"),
        (built(table(CAT, needs=("sign_ins",))), "been read"),
        (built(table(CAT), missing="Part of its report couldn't be read"), "Part of its report"),
        (built(table(("cat", "")), lacking=True), "licences or data"),
        (built(table(), lacking=True, partly=True), "licences lack"),
        (built(table(CAT, ("dan", "Unknown"))), "1 row couldn't be judged"),
        (built(table(CAT, ("dan", "Not checked: too many"))), "1 row couldn't be judged"),
        (built(table(CAT, compare=False)), "no names"),
        (built(table(*[(f"p{n}", "Yes") for n in range(1001)])), "Over 1,000"),
    ],
)
def test_it_never_passes_or_fixes_anything_on_missing_data(db, two_tenants, read, monkeypatch, what, why):
    make(db)
    alpha, _ = two_tenants
    monkeypatch.setattr(own_check_runs.TenantSnapshot, "has", lambda self, key: False)
    read.says(ANN)
    run(db, alpha)
    read.built = what
    run(db, alpha)
    found = result(db, alpha)
    assert found.state == "unavailable"
    assert why in found.reason
    assert names(found.open) == ["ann"]  # still open, and said so
    assert "1 earlier finding still open" in found.summary


def test_an_unknown_the_filter_leaves_out_by_another_column_is_no_doubt(db, two_tenants, read):
    make(db, query=f"{FILTER}&x=inactive-members%2Faccount%3Adan")
    alpha, _ = two_tenants
    read.says(CAT, ("dan", "Unknown"))
    run(db, alpha)
    assert result(db, alpha).state == "pass"


def test_what_is_found_while_part_is_missing_shows_and_nothing_is_called_fixed(db, two_tenants, read):
    make(db)
    alpha, _ = two_tenants
    read.says(ANN, BOB)
    run(db, alpha)
    read.says(BOB, missing="Members were read for the first 500 groups")
    assert not run(db, alpha)["fixed"]
    found = result(db, alpha)
    assert (found.state, names(found.open)) == ("fail", ["ann", "bob"])


def test_an_old_pass_stops_being_one(db, two_tenants, read):
    make(db)
    alpha, _ = two_tenants
    read.says(CAT)
    run(db, alpha)
    assert result(db, alpha, NOW + timedelta(days=7)).state == "pass"
    assert result(db, alpha, NOW + timedelta(days=9)).state == "unavailable"


def test_a_check_that_breaks_says_so_and_the_others_still_run(db, two_tenants, monkeypatch):
    make(db)
    make(db, title="Other", report="guests")
    alpha, _ = two_tenants

    def build(conn, tenant, key, now):
        if key == "guests":
            raise ValueError("bug")
        return built(table(CAT))

    monkeypatch.setattr(own_check_runs, "build", build)
    run(db, alpha)
    assert {r.check.title: r.state for r in own_checks.of_client(db, alpha)} == {TITLE: "pass", "Other": "unavailable"}


def test_real_reports_pass_and_one_not_read_cannot(db, two_tenants):
    """The whole way, from collected data: nothing here is a stand-in."""
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make(db, query="f=inactive-members/account:nobody-has-this-name")
    tenant = store.get_tenant(db, alpha)
    own_check_runs.after_collection(db, tenant)
    assert result(db, alpha).state == "pass"
    run_id = store.enqueue_run(db, alpha, "users")
    db.execute(
        "UPDATE runs SET status = 'failed', error = 'Microsoft Graph answered 503', finished_at = ? WHERE id = ?",
        (utcnow(), run_id),
    )
    own_check_runs.after_collection(db, tenant)
    found = result(db, alpha)
    assert (found.state, "weren't read" in found.reason or "wasn't read" in found.reason) == ("unavailable", True)
    own_check_runs.after_collection(db, store.get_tenant(db, bravo))
    assert result(db, bravo).state == "unavailable"


# -- Findings over time -----------------------------------------------------------------------------------


def test_the_same_thing_stays_one_finding_and_coming_back_needs_accepting_again(db, two_tenants, read):
    make(db)
    alpha, _ = two_tenants
    read.says(ANN)
    run(db, alpha)
    (first,) = result(db, alpha).open
    own_checks.accept(db, first["id"], "sam", "Agreed", None, None)
    assert result(db, alpha).state == "accepted"
    read.says(ANN, ANN)  # a second Ann is somebody else
    run(db, alpha)
    assert (len(result(db, alpha).open), len(result(db, alpha).accepted)) == (1, 1)
    read.says(CAT)
    run(db, alpha)
    read.says(ANN)
    assert run(db, alpha)["back"] == 1
    assert result(db, alpha).state == "fail"


def test_an_accepted_risk_ends_on_its_day(db, two_tenants, read):
    make(db)
    alpha, _ = two_tenants
    read.says(ANN)
    run(db, alpha)
    own_checks.accept(db, result(db, alpha).open[0]["id"], "sam", "Agreed", iso(NOW + timedelta(days=2)), None)
    assert result(db, alpha).state == "accepted"
    assert result(db, alpha, NOW + timedelta(days=3)).state == "fail"


def test_changing_what_it_looks_for_leaves_nothing_behind_and_fixes_nothing(db, two_tenants, read):
    check = make(db)
    alpha, _ = two_tenants
    read.says(ANN, BOB)
    run(db, alpha)
    ann = next(f for f in result(db, alpha).open if f["subject"] == "ann")
    own_checks.accept(db, ann["id"], "sam", "Agreed", None, None)
    check = change(db, check, query="f=inactive-members/account:ann")
    waiting = result(db, alpha)
    assert (waiting.state, waiting.open, waiting.accepted) == ("waiting", [], [])
    stats = run(db, alpha, alert=True)
    assert not stats["fixed"]
    assert not stats["new"]
    found = result(db, alpha)
    assert (found.state, [f["id"] for f in found.accepted]) == ("accepted", [ann["id"]])  # its history is kept
    assert db.execute("SELECT COUNT(*) FROM own_findings").fetchone()[0] == 1  # Bob isn't "fixed": he's gone
    # And until a look works, an old version's findings are nobody's.
    change(db, check, query="f=inactive-members/account:bob")
    read.built = Built(None, "Not read")
    run(db, alpha)
    found = result(db, alpha)
    assert (found.state, found.open, found.accepted) == ("unavailable", [], [])


def test_changing_its_words_changes_nothing_else(db, two_tenants, read):
    check = make(db)
    alpha, _ = two_tenants
    read.says(ANN)
    run(db, alpha)
    check = change(db, check, title="Other name", severity="low", advice="Something else")
    assert check.version == 1
    assert names(result(db, alpha).open) == ["ann"]


def test_an_update_that_names_rows_otherwise_starts_again_quietly(db, two_tenants, read):
    make(db)
    alpha, _ = two_tenants
    read.says(ANN)
    run(db, alpha)
    read.built = built(table(("ann@x.com", "ann", "Yes"), columns=("Address", "Account", "Admin")))
    stats = run(db, alpha, alert=True)
    assert not stats["fixed"]
    (found,) = result(db, alpha).open
    assert (found["subject"], found["opened_at"], found["post_due"]) == ("ann@x.com", None, 0)
    assert db.execute("SELECT COUNT(*) FROM own_findings").fetchone()[0] == 1


def test_a_look_at_an_older_version_is_thrown_away(db, two_tenants, read):
    old = make(db)
    alpha, _ = two_tenants
    change(db, old, query="f=inactive-members/account:bob")
    read.says(ANN)
    own_check_runs.judge(db, store.get_tenant(db, alpha), [old])
    assert db.execute("SELECT COUNT(*) FROM own_findings").fetchone()[0] == 0
    assert result(db, alpha).state == "waiting"
    # And one kept all the same, by a worker stopped half-way through an update, isn't read as today's.
    read.says(CAT)
    run(db, alpha)
    assert result(db, alpha).state == "pass"
    db.execute("UPDATE own_check_results SET version = version - 1")
    assert result(db, alpha).state == "waiting"
    own_checks.remove(db, old)
    own_check_runs.judge(db, store.get_tenant(db, alpha), [old])
    assert db.execute("SELECT COUNT(*) FROM own_findings").fetchone()[0] == 0


def test_deleting_one_takes_everything_and_its_number_with_it(db, two_tenants, read):
    check = make(db)
    alpha, _ = two_tenants
    standards.save(db, None, "Gold", {check.key, "mfa_enforced"}, set(), "sam")
    read.says(ANN)
    run(db, alpha)
    user = make_user(db, "sam")
    db.execute(
        "INSERT INTO today_seen (user_id, tenant_id, item_key, seen_at, parts) VALUES (?, ?, ?, ?, '')",
        (user, alpha, check.key, utcnow()),
    )
    own_checks.remove(db, check)
    for kept in ("own_checks", "own_findings", "own_check_results", "today_seen"):
        assert db.execute(f"SELECT COUNT(*) FROM {kept}").fetchone()[0] == 0, kept
    assert standards.every(db)[0].checks == {"mfa_enforced"}
    assert make(db).id > check.id


def test_a_client_it_is_no_longer_for_loses_what_it_found(db, two_tenants, read):
    alpha, bravo = two_tenants
    group = tenant_groups.create(db, {"name": "Gold", "category": "", "description": ""}, "sam")
    tenant_groups.set_members(db, group, [alpha])
    check = make(db)
    read.says(ANN)
    for t in two_tenants:
        run(db, t)
    change(db, check, everyone=False, groups={group})
    assert own_checks.of_client(db, bravo) == []
    assert [r["tenant_id"] for r in db.execute("SELECT tenant_id FROM own_findings")] == [alpha]
    tenant_groups.set_members(db, group, [bravo])  # and when it's the group that changed
    assert own_checks.of_client(db, alpha) == []
    run(db, alpha)
    run(db, bravo)
    assert [r["tenant_id"] for r in db.execute("SELECT tenant_id FROM own_findings")] == [bravo]


def test_fixed_ones_go_after_a_while_and_open_ones_stay(db, two_tenants, read):
    make(db)
    alpha, _ = two_tenants
    read.says(ANN, BOB)
    run(db, alpha)
    db.execute("UPDATE own_findings SET resolved_at = ? WHERE subject = 'ann'", (iso(NOW - timedelta(days=400)),))
    assert retention.prune_findings(db, 365) == 1
    assert names(db.execute("SELECT * FROM own_findings").fetchall()) == ["bob"]


# -- Apart from the built-in ones ---------------------------------------------------------------------------


def test_the_grade_and_the_findings_never_see_one(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    before = grades.assess(db, tenant)
    count = db.execute("SELECT COUNT(*) FROM findings").fetchone()[0]
    slug = "disabled-accounts-still-holding-licences-or-roles"
    make(db, severity="critical", table=slug, query=f"x={slug}/account:nobody")
    own_check_runs.after_collection(db, tenant)
    assert result(db, alpha).open
    after = grades.assess(db, tenant)
    assert (after.letter, after.sentence("Alpha")) == (before.letter, before.sentence("Alpha"))
    assert db.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == count


# -- Our standard ------------------------------------------------------------------------------------------------


def held(db, check, members):
    group = tenant_groups.create(db, {"name": "Tier", "category": "", "description": ""}, "sam")
    tenant_groups.set_members(db, group, members)
    standards.save(db, None, "Gold", {check.key}, {group}, "sam", True)


def item(db, tenant_id, opens):
    row = next(r for r in our_standard.build(db, [store.get_tenant(db, tenant_id)], NOW, opens=opens).rows)
    return row.items[0]


def test_in_our_standard_only_a_known_pass_is_met(db, two_tenants, read, monkeypatch):
    alpha, _ = two_tenants
    check = make(db)
    held(db, check, [alpha])
    db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, 'users', 'succeeded', 'manual', ?, ?)",
        (alpha, utcnow(), utcnow()),
    )

    def everything(_tenant):
        return lambda _key: True

    assert item(db, alpha, everything).state == "unread"
    for people, state in (((CAT,), "met"), ((ANN,), "missing")):
        read.says(*people)
        run(db, alpha)
        assert item(db, alpha, everything).state == state
    assert item(db, alpha, everything).title == PROBLEM
    # Somebody who can't open its report isn't told it's missing, nor which check it is, and never that it's met.
    hidden = item(db, alpha, lambda _t: lambda key: key != "inactive")
    assert (hidden.state, hidden.key) == ("unread", "")
    assert PROBLEM not in str(hidden)
    assert TITLE not in str(hidden)
    assert "inactive" not in str(hidden).lower()


# -- Who sees it -----------------------------------------------------------------------------------------------------


@pytest.fixture
def failing(db, two_tenants, read):
    """A check that found ann at both clients."""
    check = make(db)
    read.says(ANN)
    for t in two_tenants:
        run(db, t)
    db.execute("UPDATE own_findings SET opened_at = first_seen")
    return check, *two_tenants


def user_of(db, name):
    return db.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()


def signed_in(app, db, name, **kwargs):
    make_user(db, name, **kwargs)
    browser = app.test_client()
    login(browser, name)
    return browser


def test_only_who_opens_its_report_is_told_there_is_one(app, db, failing):
    check, alpha, bravo = failing
    standards.save(db, None, "Gold", {check.key}, set(), "sam")
    sam = signed_in(app, db, "sam", role="analyst", tenants=[alpha])
    page = sam.get(f"/tenants/{alpha}/own-checks").text
    assert PROBLEM in page
    assert sam.get(f"/tenants/{bravo}/own-checks").status_code == 404
    assert PROBLEM in sam.get("/today").text
    roles.set_overrides(db, "boss", user_of(db, "sam"), [roles.Override("reports.identity", alpha, False)])
    login(sam, "sam")
    for url in (f"/tenants/{alpha}/own-checks", f"/tenants/{alpha}/findings", "/today", f"/tenants/{alpha}/standard"):
        page = sam.get(url)
        assert page.status_code == 200, url
        assert PROBLEM not in page.text, url
        assert TITLE not in page.text, url
    finding = db.execute("SELECT id FROM own_findings WHERE tenant_id = ?", (alpha,)).fetchone()[0]
    assert sam.post(f"/own-findings/{finding}/accept", data={"note": "x"}).status_code == 404


def test_a_client_sees_one_only_when_shared_and_its_portal_shows_the_report(app, db, failing):
    from officesentry import client_portal

    check, alpha, bravo = failing
    ceo = signed_in(app, db, "ceo", role="client", tenants=[alpha])
    url = f"/tenants/{alpha}/own-checks"
    assert ceo.get(url).status_code == 404
    assert "own-checks" not in ceo.get(f"/tenants/{alpha}/findings").text
    check = change(db, check, shared=True)
    own_checks.accept(db, result(db, alpha).open[0]["id"], "sam", "Private reason", None, None)
    page = ceo.get(url)
    assert page.status_code == 200
    assert TITLE in page.text or PROBLEM in page.text
    assert "Private reason" not in page.text
    assert "Accept risk" not in page.text
    assert ceo.get(f"/tenants/{bravo}/own-checks").status_code == 404
    db.execute("UPDATE own_check_results SET status = 'unavailable', reason = 'Graph refused the app'")
    page = ceo.get(url).text
    assert "couldn&#39;t be checked this time" in page
    assert "Graph refused" not in page
    for shows in (
        client_portal.Choice(frozenset({"findings"}), frozenset({"mfa"})),
        client_portal.Choice(frozenset({"review"}), frozenset({"inactive"})),
    ):
        client_portal.save(db, shows, "sam", tenant_id=alpha)
        assert ceo.get(url).status_code == 404
    assert ceo.get("/admin/own-checks").status_code in (403, 404)


def test_making_one_takes_seeing_every_client_and_the_whole_report(app, db, two_tenants, read):
    alpha, _ = two_tenants
    read.says(ANN)
    form = {
        "tenant": alpha,
        "report": "inactive",
        "q": FILTER,
        "table": "inactive-members",
        "title": TITLE,
        "problem": PROBLEM,
        "severity": "high",
        "advice": "Ask",
        "who": "everyone",
    }
    some = signed_in(app, db, "some", role="analyst", tenants=[alpha])
    assert some.post("/admin/own-checks/new", data=form).status_code == 403
    boss = signed_in(app, db, "boss")
    page = boss.get("/admin/own-checks/new", query_string={k: form[k] for k in ("tenant", "report", "q")}).text
    assert "1 row now" in page
    assert boss.post("/admin/own-checks/new", data=form | {"problem": ""}).status_code == 400
    assert boss.post("/admin/own-checks/new", data=form | {"problem": TITLE}).status_code == 400
    assert boss.post("/admin/own-checks/new", data=form | {"who": "groups"}).status_code == 400
    assert own_checks.every(db) == []
    assert boss.post("/admin/own-checks/new", data=form).status_code == 302
    (check,) = own_checks.every(db)
    assert (check.title, check.query, check.alerts, check.shared) == (TITLE, "f=inactive-members%2Fadmin%3AYes", 0, 0)
    log = db.execute("SELECT detail FROM audit_log WHERE action = 'own_check_created'").fetchone()[0]
    assert "admin" not in log.replace(TITLE, "").lower()  # a filter can name people
    assert db.execute("SELECT COUNT(*) FROM tasks WHERE kind = 'own_checks'").fetchone()[0] == 1
    # Somebody who manages groups but can't open one of the reports everywhere sees none of it.
    lead = make_user(db, "lead", role="analyst", all_tenants=True)
    row = user_of(db, "lead")
    given = [roles.Override("clients.manage", None, True), roles.Override("reports.identity", alpha, False)]
    roles.set_overrides(db, "boss", row, given)
    assert lead
    browser = app.test_client()
    login(browser, "lead")
    listed = browser.get("/admin/own-checks").text
    assert TITLE not in listed
    assert "1 check is made from reports you can't open" in listed or "1 check" in listed
    for method, url in (("get", ""), ("get", "/edit"), ("post", "/edit"), ("post", "/delete")):
        assert getattr(browser, method)(f"/admin/own-checks/{check.id}{url}").status_code == 404
    assert own_checks.every(db)


@pytest.mark.parametrize(
    ("query", "why"),
    [
        ("", "Filter"),
        (f"{FILTER}&top=inactive-members:10", "first rows"),
        ("f=inactive-members/who-it-is-about:x&f=inactive-members/gone:x", "no column"),
        ("age=inactive-members/last-sign-in:2026-01-01", "one day"),
    ],
)
def test_a_view_that_cannot_be_a_check_says_why(query, why):
    report = built(table(ANN, columns=("Account", "Admin"))).report
    slug = (own_check_runs.filtered_tables(query) or [""])[0]
    if "age=" in query:
        report = built(table(("ann", "2026-01-01"), columns=("Account", "Last sign-in"))).report
    assert why.lower() in own_check_runs.why_not(report, query, slug).lower()


def test_a_standard_keeps_a_check_its_editor_cannot_open(app, db, failing):
    check, alpha, _ = failing
    standard = standards.save(db, None, "Gold", {check.key, "mfa_enforced"}, set(), "sam")[0]
    make_user(db, "lead", role="analyst", all_tenants=True)
    given = [roles.Override("clients.manage", None, True), roles.Override("reports.identity", None, False)]
    roles.set_overrides(db, "boss", user_of(db, "lead"), given)
    lead = app.test_client()
    login(lead, "lead")
    page = lead.get(f"/admin/standards/{standard}").text
    assert TITLE not in page
    assert "1 more check in it" in page
    lead.post(f"/admin/standards/{standard}", data={"name": "Gold", "checks": ["admin_mfa"]})
    assert standards.get(db, standard).checks == {"admin_mfa", check.key}
    lead.post("/admin/standards/new", data={"name": "Peek", "checks": ["admin_mfa", check.key]})
    assert next(s for s in standards.every(db) if s.name == "Peek").checks == {"admin_mfa"}


def test_accepting_a_serious_risk_takes_an_owner_who_can_open_it_and_a_date(app, db, failing):
    _, alpha, _ = failing
    boss = signed_in(app, db, "boss")
    other = make_user(db, "other", role="analyst", tenants=[alpha])
    roles.set_overrides(db, "boss", user_of(db, "other"), [roles.Override("reports.identity", None, False)])
    finding = result(db, alpha).open[0]["id"]
    until = f"{NOW + timedelta(days=60):%Y-%m-%d}"
    me = user_of(db, "boss")["id"]
    for data in (
        {"note": "", "owner": me, "until": until},
        {"note": "x", "until": until},
        {"note": "x", "owner": me},
        {"note": "x", "owner": other, "until": until},
        {"note": "x", "owner": me, "until": "2020-01-01"},
        {"note": "x", "owner": me, "until": "2099-02-31"},
    ):
        boss.post(f"/own-findings/{finding}/accept", data=data)
        assert result(db, alpha).state == "fail", data
    boss.post(f"/own-findings/{finding}/accept", data={"note": "Agreed", "owner": me, "until": until})
    assert result(db, alpha).state == "accepted"
    boss.post(f"/own-findings/{finding}/unaccept")
    assert result(db, alpha).state == "fail"


# -- Telling people -------------------------------------------------------------------------------------------------


@pytest.fixture
def alerting(app, cfg, vault):
    return alerts.Alerting(cfg.base_url, vault, app)


@pytest.fixture
def posted(monkeypatch):
    out = []
    monkeypatch.setattr(alerts, "post", lambda url, payload, secret=None: out.append(payload))
    return out


def test_what_was_there_first_is_quiet_and_whats_new_is_posted_once(db, vault, two_tenants, read, alerting, posted):
    configure(db, vault, fmt="generic")
    make(db)
    alpha, _ = two_tenants
    tenant = store.get_tenant(db, alpha)

    days = iter(range(9))

    def night(*people):
        read.says(*people)
        run(db, alpha, NOW + timedelta(days=next(days)), alert=True)
        worker._send_own(alerting, db, tenant)

    night(ANN)
    assert posted == []
    night(ANN, BOB)
    (payload,) = posted
    (found,) = payload["findings"]
    assert (found["subject"], found["problem"]) == ("bob", f"{PROBLEM} (our own check)")
    assert "id" not in found  # the API numbers the built-in findings
    assert payload["url"].endswith(f"/tenants/{alpha}/own-checks")
    night(ANN, BOB)
    assert len(posted) == 1
    night(ANN)
    night(ANN, BOB)
    assert len(posted) == 2


def test_an_alert_nobody_took_waits_and_one_switched_off_does_not(
    db, vault, two_tenants, read, alerting, posted, monkeypatch
):
    configure(db, vault, fmt="generic")
    check = make(db)
    alpha, _ = two_tenants
    tenant = store.get_tenant(db, alpha)
    read.says()
    run(db, alpha, alert=True)
    read.says(BOB)
    run(db, alpha, alert=True)
    monkeypatch.setattr(alerts, "deliver", lambda *a: False)
    worker._send_own(alerting, db, tenant)
    monkeypatch.undo()
    assert own_check_alerts.waiting(db, alpha, "post_due", NOW)
    change(db, check, alerts=False)
    assert own_check_alerts.waiting(db, alpha, "post_due", NOW) == []


def test_an_email_goes_only_to_those_who_can_open_the_report(app, db, vault, two_tenants, read, alerting):
    _smtp_ready(db)
    alpha, _ = two_tenants
    tenant = store.get_tenant(db, alpha)
    make_user(db, "sees@msp.com", role="analyst", tenants=[alpha])
    make_user(db, "not@msp.com", role="analyst", tenants=[alpha])
    roles.set_overrides(db, "boss", user_of(db, "not@msp.com"), [roles.Override("reports.identity", None, False)])
    alert = db.execute(
        "INSERT INTO email_alerts (tenant_id, min_severity, created_at) VALUES (NULL, 'high', ?)", (utcnow(),)
    ).lastrowid
    people = [(None, "sees@msp.com"), (None, "not@msp.com"), (alpha, "it@alpha.example")]
    delivery.set_recipients(db, "alert", alert, [delivery.add_contact(db, of, "", a) for of, a in people])
    check = make(db)
    read.says()
    run(db, alpha, alert=True)

    def night(*rows) -> set[str]:
        SENT.clear()
        read.says(*rows)
        run(db, alpha, alert=True)
        worker._send_own(alerting, db, tenant)
        return {a for s in sends() for a in s[3]}

    assert night(ANN) == {"sees@msp.com"}
    sent = db.execute("SELECT * FROM email_deliveries").fetchone()
    assert "not@msp.com" in sent["left_out"]
    # Sending it again looks among our own findings, never a built-in one with the same number.
    db.execute(
        "INSERT INTO findings (id, tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, ?, 'admin_mfa', 'x', 'critical', 'WRONG', '', ?, ?)",
        (json.loads(sent["payload"])["findings"][0], alpha, utcnow(), utcnow()),
    )
    _, _, (copy,), _ = delivery._alert_resend(db, sent)
    assert [i.subject for i in copy.items] == ["ann"]
    assert [c["email"] for c in copy.contacts] == ["sees@msp.com"]
    change(db, check, shared=True)
    assert night(ANN, BOB) == {"sees@msp.com", "it@alpha.example"}


def test_the_ledger_email_and_wallboard_say_nothing_of_it(db, failing):
    _, alpha, bravo = failing
    day = home.today(db, [store.get_tenant(db, t) for t in (alpha, bravo)])
    assert not [e for e in day.entries if e.kind == "own"]


# -- The worker -------------------------------------------------------------------------------------------------------


def test_a_new_check_looks_at_every_active_client_at_once(db, two_tenants, read):
    alpha, bravo = two_tenants
    check = make(db)
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (bravo,))
    read.says(ANN)
    own_check_runs.queue(db, check.id, "sam")
    worker._load_modules()
    assert own_check_runs._look_everywhere(SimpleNamespace(conn=db, payload={"check": check.id})) == {"clients": 1}
    assert "own_checks" in tasks.HANDLERS
    assert result(db, alpha).state == "fail"
    assert result(db, bravo).state == "waiting"


def test_a_collection_runs_them(db, two_tenants):
    alpha, _ = two_tenants
    make(db)
    seed_tenant(db, alpha)
    assert result(db, alpha).state in ("pass", "fail", "unavailable")


def test_a_look_reads_what_was_collected_and_not_the_rows_kept_for_every_row(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    disabled = "disabled-accounts-still-holding-licences-or-roles"
    make(
        db,
        table=disabled,
        table_title="Disabled accounts still holding licences or roles",
        query=f"f={disabled}/account:bob@x.com",
        columns={"account": "Account"},
    )
    precomputed.refresh(db, store.get_tenant(db, alpha))
    run(db, alpha)
    assert names(result(db, alpha).open) == ["bob@x.com"]
    unpack(db, "user")
    # Switched on since. The kept rows don't know: nothing they're stamped with has changed.
    changed = db.execute(
        "UPDATE objects SET data = json_set(data, '$.accountEnabled', json('true')) WHERE kind = 'user'"
        " AND json_extract(data, '$.userPrincipalName') = 'bob@x.com'"
    ).rowcount
    tenant = store.get_tenant(db, alpha)
    assert changed and kept_rows.Kept(db, "inactive", [tenant]).current(tenant)
    assert run(db, alpha)["fixed"] == 1
    assert result(db, alpha).state == "pass"


# -- What goes with it, and who may add an address -------------------------------------------------------------------


@pytest.mark.parametrize("deleted", ["azure", "audit log"])
def test_deleting_what_was_read_takes_what_was_found_in_it(db, two_tenants, read, deleted):
    alpha, bravo = two_tenants
    gone = make(db, report="azure-overview" if deleted == "azure" else "files-and-mailboxes")
    stays = make(db, title="Another")
    read.says(ANN)
    for t in two_tenants:
        run(db, t)
    if deleted == "azure":
        azure.forget(db, alpha)
    else:
        reading.delete_all(db, alpha)
    left = {(r["check_id"], r["tenant_id"]) for r in db.execute("SELECT check_id, tenant_id FROM own_findings")}
    assert left == {(gone.id, bravo), (stays.id, alpha), (stays.id, bravo)}


def test_removing_a_client_takes_who_and_why_out_of_the_activity_log(app, db, failing):
    _, alpha, _ = failing
    boss = signed_in(app, db, "boss")
    finding = db.execute("SELECT id FROM own_findings WHERE tenant_id = ?", (alpha,)).fetchone()[0]
    owner = user_of(db, "boss")["id"]
    form = {"note": "agreed", "owner": owner, "until": (NOW + timedelta(days=30)).date().isoformat()}
    boss.post(f"/own-findings/{finding}/accept", data=form)
    boss.post(f"/own-findings/{finding}/unaccept")
    said = "SELECT detail FROM audit_log WHERE action LIKE 'own_finding_%'"
    assert [r["detail"] for r in db.execute(said)] == [f"{TITLE}: ann"] * 2
    lifecycle.delete_tenant(db, store.get_tenant(db, alpha), "boss")
    assert not [r for r in db.execute(said) if "ann" in r["detail"]]


@pytest.mark.parametrize("word", ["Hidden", "Needs a permission", "Needs Entra ID P1", "Not in Microsoft's report yet"])
def test_a_cell_nobody_could_read_never_passes(db, two_tenants, read, word):
    make(db)
    read.says(("ann", word), CAT)
    run(db, two_tenants[0])
    assert result(db, two_tenants[0]).state == "unavailable"


def test_a_restored_check_is_not_shared_with_more_clients_than_today(db, two_tenants, tmp_path):
    group = {"name": "Gold", "category": "", "description": ""}
    gold = tenant_groups.create(db, group, "sam")
    wide, narrow = make(db, shared=True), make(db, title="Another", shared=True, everyone=False, groups={gold})
    db.commit()
    copy = sqlite3.connect(tmp_path / "copy.db")
    db.backup(copy)
    copy.close()
    change(db, wide, everyone=False, groups={gold})
    db.commit()
    today = sqlite3.connect(tmp_path / "today.db")
    db.backup(today)
    today.close()
    back = connect(tmp_path / "copy.db")
    back.execute("ATTACH ? AS today", (str(tmp_path / "today.db"),))
    carry_over._client_portal_as_today(back)
    assert {r["id"]: r["shared"] for r in back.execute("SELECT id, shared FROM own_checks")} == {
        wide.id: 0,
        narrow.id: 1,
    }
    back.close()


def test_only_who_opens_the_report_can_add_an_address_nobody_can_check(app, db, two_tenants):
    alpha, _ = two_tenants
    make(db)
    sam = signed_in(app, db, "sam", role="analyst", tenants=[alpha])
    allowed = [roles.Override("emails.manage", None, True), roles.Override("reports.identity", None, False)]
    roles.set_overrides(db, "boss", user_of(db, "sam"), allowed)
    login(sam, "sam")
    form = {"min_severity": "high", "contacts": [delivery.add_contact(db, None, "", "box@elsewhere.example")]}

    def on_it():
        return [r["contact_id"] for r in db.execute("SELECT contact_id FROM email_alert_recipients")]

    page = sam.post(f"/tenants/{alpha}/alert", data=form, follow_redirects=True)
    assert "reports you can't open" in unescape(page.text) and not on_it()
    signed_in(app, db, "boss").post(f"/tenants/{alpha}/alert", data=form)
    assert on_it() == form["contacts"]
    sam.post(f"/tenants/{alpha}/alert", data=form | {"min_severity": "critical"})  # who's on it stays as it was
    assert db.execute("SELECT min_severity FROM email_alerts").fetchone()[0] == "critical"


def test_somebody_kept_on_an_alert_is_not_kept_for_what_our_own_checks_find(db, failing):
    _, alpha, _ = failing
    make_user(db, "not@msp.com", role="analyst", tenants=[alpha])
    roles.set_overrides(db, "boss", user_of(db, "not@msp.com"), [roles.Override("reports.identity", None, False)])
    alert = db.execute(
        "INSERT INTO email_alerts (tenant_id, min_severity, created_at) VALUES (NULL, 'high', ?)", (utcnow(),)
    ).lastrowid
    contact = delivery.add_contact(db, None, "", "not@msp.com")
    delivery.set_recipients(db, "alert", alert, [contact])
    db.execute(
        "INSERT INTO contact_choices (contact_id, reason, alert_id, choice, decided_by, decided_at)"
        " VALUES (?, ?, ?, ?, 'boss', ?)",
        (contact, mail_access.ACCESS, alert, mail_access.KEEP, utcnow()),
    )
    found = [r["id"] for r in db.execute("SELECT id FROM own_findings")]
    alert = db.execute("SELECT * FROM email_alerts").fetchone()
    assert not delivery.own_copies(db, alert, store.get_tenant(db, alpha), found)


def test_a_table_left_out_for_a_licence_says_so(db, two_tenants, read):
    make(db)
    read.built = built(table(title="Invitations never accepted"))
    run(db, two_tenants[0])
    assert "renamed by an update" in result(db, two_tenants[0]).reason
    read.built.report.notes = ["Sign-in dates need Entra ID P1, so inactive members aren't checked."]
    run(db, two_tenants[0])
    found = result(db, two_tenants[0])
    assert (found.state, found.reason.partition(" here. ")[2]) == (
        "unavailable",
        "Sign-in dates need Entra ID P1, so inactive members aren't checked",
    )
