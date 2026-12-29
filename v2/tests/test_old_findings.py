"""Old findings (old_findings.py, web/old_findings.py): what still needs a decision, one decision for many clients and
undoing it, who may make it and where, and that what isn't part of the service is never taken for fixed."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import (
    findings,
    grades,
    item_states,
    old_findings,
    projects,
    roles,
    standards,
    store,
    tenant_groups,
    upcoming,
)
from officesentry.api import tokens
from officesentry.db import transaction
from officesentry.old_findings import ACCEPT, HAND, HELD, NEEDS, OUTSIDE, PLANNED, Choice
from officesentry.reports import evidence, findings_report, monthly_review, our_standard, rollups
from tests.conftest import login, make_user
from tests.seed import seed_tenant

NOW = datetime.now(UTC)
INDEX = "/across/old-findings"


def day(ahead: int) -> str:
    return (NOW.date() + timedelta(days=ahead)).isoformat()


def ago(days: int) -> str:
    return (NOW - timedelta(days=days)).strftime(findings.ISO)


def add(db, tenant_id, key="stale_users", severity="medium", days=200, name="Sam Old") -> int:
    return db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, ?, ?, ?, ?, 'Inactive', ?, ?)",
        (tenant_id, key, f"{key}-{name}", severity, name, ago(days), ago(0)),
    ).lastrowid


def row(db, fid):
    return db.execute("SELECT * FROM findings WHERE id = ?", (fid,)).fetchone()


def tenants(db):
    return db.execute("SELECT * FROM tenants ORDER BY id").fetchall()


def states(db) -> dict[int, str]:
    backlog = old_findings.collect(db, tenants(db))
    # The menu's figure is counted without reading each one, and is always this page's.
    assert old_findings.to_decide(db, tenants(db)) == len(backlog.groups(NEEDS))
    return {o.id: o.state for o in backlog.found}


def outside(db, ids, by="sam"):
    """Decide that these aren't part of the service."""
    found = [o for o in old_findings.collect(db, tenants(db)).having(NEEDS) if o.id in ids]
    with transaction(db):
        return old_findings.decide(db, Choice(old_findings.OUT, "Email only"), found, by)


def send(client, key, **form):
    """Send the form, and then what the page asking for confirmation sends back."""
    asked = client.post(f"{INDEX}/{key}", data=form)
    assert asked.status_code == 200, asked.text
    confirmed = re.search(r'name="confirmed" value="([\d,]+)"', asked.text)[1]
    return asked.text, client.post(f"{INDEX}/{key}", data={**form, "confirmed": confirmed}, follow_redirects=True)


@pytest.fixture
def team(db, two_tenants):
    """Two old findings at Alpha and one at Bravo; ann sees both, ben only Alpha, and the customer is Alpha's."""
    alpha, bravo = two_tenants
    ids = {
        "a": add(db, alpha),
        "a2": add(db, alpha, name="Kim Old"),
        "b": add(db, bravo),
    }
    for name, at in (("ann", [alpha, bravo]), ("ben", [alpha])):
        ids[name] = make_user(db, name, role="analyst", tenants=at)
    make_user(db, "customer", role="client", tenants=[alpha])
    return alpha, bravo, ids


# -- What needs a decision ---------------------------------------------------------------------------------------


def test_old_means_what_the_findings_page_means(db, two_tenants):
    alpha, _ = two_tenants
    for n, days in enumerate((89, 90, 91, 400)):
        add(db, alpha, days=days, name=f"Person {n}")
    tiles = {t.label: t.value for t in findings_report.build(db, store.get_tenant(db, alpha)).tiles}
    backlog = old_findings.collect(db, tenants(db))
    assert len(backlog.found) == tiles["Open over 90 days"] == 2


def test_the_worst_come_first_then_the_oldest(db, two_tenants):
    alpha, bravo = two_tenants
    add(db, alpha, "stale_users", "low", 500)
    add(db, alpha, "admin_mfa", "high", 100)
    add(db, bravo, "site_owners", "high", 300)
    assert [g.key for g in old_findings.collect(db, tenants(db)).groups()] == [
        "site_owners",
        "admin_mfa",
        "stale_users",
    ]


def test_a_decision_lasts_only_while_it_is_true(db, team):
    alpha, bravo, ids = team
    findings.hand(db, ids["a"], ids["ben"], "ann")
    assert states(db)[ids["a"]] == HELD
    db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (ids["ben"],))
    assert states(db)[ids["a"]] == NEEDS
    db.execute("UPDATE users SET disabled = 0 WHERE id = ?", (ids["ben"],))
    db.execute("DELETE FROM user_tenants WHERE user_id = ?", (ids["ben"],))  # can't open the client any more
    assert states(db)[ids["a"]] == NEEDS
    findings.accept(db, ids["b"], "ann", "Agreed", day(1) + "T00:00:00Z")
    assert ids["b"] not in states(db)
    db.execute("UPDATE findings SET accepted_until = ? WHERE id = ?", (ago(1), ids["b"]))
    assert states(db)[ids["b"]] == NEEDS


# -- Not part of our service is still a problem -------------------------------------------------------------------


def _everything_said(db, tenant_id) -> dict:
    """What each thing that judges a client says of it, built afresh."""
    db.execute("DELETE FROM summary_cache")
    now = NOW
    tenant = store.get_tenant(db, tenant_id)
    report = monthly_review.build(db, tenant)
    pack = evidence.build(db, tenant, now)
    [standard] = our_standard.build(db, [tenant], now).rows
    return {
        "grade": repr(grades.assess(db, tenant)),
        "review": [(r.key, r.status, r.summary, len(r.findings)) for r in report.results],
        "accepted": len(report.accepted),
        "standard": (standard.result, standard.sentence, [(i.key, i.state, i.count) for i in standard.items]),
        "matrix": repr(
            [(k, c.status, c.count) for k, c in rollups.check_matrix(db, [tenant], now).rows[0].cells.items()]
        ),
        "insurance": (repr(pack.answers), repr(pack.controls)),
        "projects": repr(projects.assess(db, tenant)),
        "tiles": [(t.label, t.value) for t in findings_report.build(db, tenant).tiles],
        "fixed": len(findings.resolved_since(db, tenant_id, ago(900))),
    }


def test_outside_the_service_changes_no_verdict_anywhere(db, two_tenants):
    """The one fact that makes this safe: whatever judges a client says exactly the same before and after."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    db.execute("UPDATE findings SET first_seen = ?", (ago(200),))
    gold = tenant_groups.create(db, {"name": "Gold", "category": "Tier", "description": ""}, "test")
    tenant_groups.set_members(db, gold, [alpha])
    standards.save(db, None, "Gold", set(standards.TITLES), [gold], "sam")
    before = _everything_said(db, alpha)
    every = [r[0] for r in db.execute("SELECT id FROM findings WHERE resolved_at IS NULL")]
    outside(db, every)
    assert len(every) > 20 and set(states(db).values()) == {OUTSIDE}
    after = _everything_said(db, alpha)
    for what in before:
        assert after[what] == before[what], what
    # And the next night leaves the note, and the finding, where they are.
    findings.sync(db, store.get_tenant(db, alpha))
    assert db.execute("SELECT COUNT(*) FROM findings WHERE outside_at IS NOT NULL AND resolved_at IS NULL").fetchone()[
        0
    ] == len(every)


def test_a_client_is_never_told(client, db, team):
    alpha, _, ids = team
    outside(db, [ids["a"]])
    login(client, "customer")
    for url in (f"/tenants/{alpha}/findings", f"/tenants/{alpha}/findings/{ids['a']}", f"/tenants/{alpha}/report", "/"):
        page = client.get(url, follow_redirects=True)
        assert page.status_code == 200
        assert "Email only" not in page.text and "part of our service" not in page.text, url
    assert client.get(INDEX).status_code == 403
    client.post("/logout")
    login(client, "ann")
    assert "Not part of our service" in client.get(f"/tenants/{alpha}/findings").text
    assert "Email only" in client.get(f"/tenants/{alpha}/findings/{ids['a']}").text
    csv = client.get(f"/tenants/{alpha}/findings.csv").get_data(as_text=True)
    assert "service" not in csv  # a download can be passed on to the client


def test_the_api_says_the_same(client, db, two_tenants):
    """Another tool reading the API has no word for it, so it mustn't see a finding go."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    db.execute("UPDATE findings SET first_seen = ?", (ago(200),))
    uid = make_user(db, "admin")
    tokens.switch(db, True, "admin")
    owner = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    _, secret = tokens.create(db, owner, "Dashboard", 30)

    def read():
        answer = client.get(f"/api/v1/clients/{alpha}/findings", headers={"Authorization": f"Bearer {secret}"})
        assert answer.status_code == 200, answer.text
        return answer.json

    before = read()
    outside(db, [r[0] for r in db.execute("SELECT id FROM findings WHERE resolved_at IS NULL")])
    after = read()
    assert before["data"] and after["data"] == before["data"]


def test_it_is_asked_again_when_a_fixed_problem_comes_back(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    fid = db.execute("SELECT id FROM findings WHERE resolved_at IS NULL ORDER BY id").fetchone()[0]
    findings.outside(db, fid, "sam")
    db.execute("UPDATE findings SET resolved_at = ? WHERE id = ?", (ago(3), fid))
    findings.sync(db, store.get_tenant(db, alpha))
    assert row(db, fid)["resolved_at"] is None and row(db, fid)["outside_at"] is None


# -- One decision, many clients -----------------------------------------------------------------------------------


def test_it_says_how_many_before_anything_is_saved(client, db, team):
    alpha, bravo, ids = team
    login(client, "ann")
    form = {"kind": "outside", "clients": [alpha, bravo], "note": "Email only"}
    page = client.post(f"{INDEX}/stale_users", data=form).text
    assert "This covers 3 findings at 2 clients" in page and set(states(db).values()) == {NEEDS}
    page, done = send(client, "stale_users", **form)
    assert "Decided for 3 findings at 2 clients" in done.text and set(states(db).values()) == {OUTSIDE}
    logged = db.execute("SELECT tenant_id, detail FROM audit_log WHERE action = 'old_findings_decided'").fetchall()
    assert sorted((r[0], r[1]) for r in logged) == [
        (alpha, "stale_users: 2 findings. Not part of our service"),
        (bravo, "stale_users: 1 finding. Not part of our service"),
    ]


def test_it_asks_again_when_what_it_counted_has_changed(client, db, team):
    alpha, bravo, ids = team
    login(client, "ann")
    form = {"kind": "outside", "clients": [alpha, bravo]}
    shown = f"{ids['a']},{ids['a2']},{ids['b']}"
    late = add(db, bravo, name="One More")
    page = client.post(f"{INDEX}/stale_users", data={**form, "confirmed": shown}).text
    assert "Something changed, so nothing has been saved" in page and "covers 4 findings" in page
    assert set(states(db).values()) == {NEEDS} and late


def test_it_covers_only_clients_the_person_may_change(client, db, team):
    alpha, bravo, ids = team
    login(client, "ben")
    assert "Bravo" not in client.get(INDEX).text + client.get(f"{INDEX}/stale_users").text
    # The other client's finding smuggled into what's confirmed.
    bad = client.post(f"{INDEX}/stale_users", data={"kind": "outside", "clients": [bravo], "confirmed": str(ids["b"])})
    assert bad.status_code == 400 and "Bravo" not in bad.text and set(states(db).values()) == {NEEDS}
    page, _ = send(client, "stale_users", kind="outside", clients=[alpha, bravo])
    assert "covers 2 findings at 1 client" in page and "Bravo" not in page
    assert states(db) == {ids["a"]: OUTSIDE, ids["a2"]: OUTSIDE, ids["b"]: NEEDS}


def test_a_capability_taken_away_at_one_client_counts_there(client, db, team):
    alpha, bravo, ids = team
    ann = db.execute("SELECT * FROM users WHERE id = ?", (ids["ann"],)).fetchone()
    roles.set_overrides(db, "admin", ann, [roles.Override("findings.manage", bravo, False)])
    login(client, "ann")
    page = client.get(f"{INDEX}/stale_users").text
    assert "You can&#39;t change this client" in page or "You can't change this client" in page
    text, _ = send(client, "stale_users", kind="outside", clients=[alpha, bravo])
    assert "at 1 client" in text and states(db)[ids["b"]] == NEEDS


@pytest.mark.parametrize("change", ["the client", "the right to change it", "whoever gets it"])
def test_access_that_changes_before_it_is_saved_counts(client, db, team, change):
    """The page that asks was for both clients. By the time it's sent back, one of them isn't theirs to decide about."""
    alpha, bravo, ids = team
    cat = make_user(db, "cat", role="analyst", tenants=[alpha, bravo])
    login(client, "ann")
    form = {"kind": "hand", "clients": [alpha, bravo], "to": cat, "do_by": day(20)}
    asked = client.post(f"{INDEX}/stale_users", data=form).text
    shown = re.search(r'name="confirmed" value="([\d,]+)"', asked)[1]
    assert len(shown.split(",")) == 3
    if change == "the right to change it":
        ann = db.execute("SELECT * FROM users WHERE id = ?", (ids["ann"],)).fetchone()
        roles.set_overrides(db, "admin", ann, [roles.Override("findings.manage", bravo, False)])
        login(client, "ann")  # it signed them out
    else:
        who = cat if change == "whoever gets it" else ids["ann"]
        db.execute("DELETE FROM user_tenants WHERE user_id = ? AND tenant_id = ?", (who, bravo))
        db.commit()
    page = client.post(f"{INDEX}/stale_users", data={**form, "confirmed": shown}).text
    assert "Something changed, so nothing has been saved" in page and "covers 2 findings at 1 client" in page
    assert set(states(db).values()) == {NEEDS}
    assert ("Bravo" in page) == (change == "whoever gets it")  # named as left out, to somebody who sees it


def test_handing_on_leaves_out_clients_that_person_cannot_open(client, db, team):
    alpha, bravo, ids = team
    login(client, "ann")
    form = {"kind": "hand", "clients": [alpha, bravo], "to": ids["ben"], "do_by": day(20)}
    page, _ = send(client, "stale_users", **form)
    assert "ben can&#39;t open this client" in page and "covers 2 findings at 1 client" in page
    assert states(db) == {ids["a"]: HELD, ids["a2"]: HELD, ids["b"]: NEEDS}
    held = row(db, ids["a"])
    assert (held["handed_to"], held["do_by"]) == (ids["ben"], day(20))
    client.post("/logout")
    login(client, "ben")
    assert "Sam Old" in client.get("/my-work").text


@pytest.mark.parametrize(
    "form, says",
    [
        ({}, "Choose what to do"),
        ({"kind": "hand"}, "Pick someone"),
        ({"kind": "hand", "to": "ben"}, "Give a date"),
        ({"kind": "hand", "to": "ben", "do_by": "2020-01-01"}, "Give a date"),
        ({"kind": "accept", "until": "2099-01-01"}, "Give a reason"),
        ({"kind": "accept", "reason": "Agreed"}, "Give a review date"),
        ({"kind": "accept", "reason": "Agreed", "until": "2099-02-31"}, "Give a review date"),
        ({"kind": "accept", "reason": "Agreed", "until": "2020-01-01"}, "Give a review date"),
    ],
)
def test_what_a_decision_needs(client, db, team, form, says):
    alpha, _, ids = team
    form = {**form, "clients": [alpha]}
    if "to" in form:
        form["to"] = ids[form["to"]]
    login(client, "ann")
    answer = client.post(f"{INDEX}/stale_users", data=form)
    assert answer.status_code == 400 and says in answer.text and "Nothing has been saved" in answer.text
    assert client.post(f"{INDEX}/stale_users", data={"kind": "outside"}).status_code == 400  # no client ticked


def test_accepting_severe_risks_needs_an_owner(client, db, team):
    alpha, bravo, ids = team
    db.execute("UPDATE findings SET severity = 'high' WHERE id = ?", (ids["a"],))
    login(client, "ann")
    form = {"kind": "accept", "clients": [alpha, bravo], "reason": "Agreed with the owner", "until": day(60)}
    refused = client.post(f"{INDEX}/stale_users", data=form)
    assert refused.status_code == 400 and "Pick who looks after it" in refused.text
    send(client, "stale_users", **form, owner=ids["ann"])
    for fid in (ids["a"], ids["a2"], ids["b"]):
        kept = row(db, fid)
        assert (kept["accepted_by"], kept["accepted_owner"], kept["accepted_until"]) == (
            "ann",
            ids["ann"],
            day(60) + "T00:00:00Z",
        )
    assert states(db) == {}


# -- Projects ------------------------------------------------------------------------------------------------------


@pytest.fixture
def seeded(db, two_tenants):
    """Alpha read, with every finding old. Returns it and a project that's worth proposing there."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    db.execute("UPDATE findings SET first_seen = ?", (ago(200),))
    [rec, *_] = projects.recommend(db, store.get_tenant(db, alpha))
    return alpha, rec


def test_a_project_plans_every_check_behind_it(client, db, seeded):
    alpha, rec = seeded
    make_user(db, "admin")
    login(client, "admin")
    projects.set_status(db, alpha, rec.project.key, "declined", "Too dear", "sam")
    checks = {r.check for r in rec.reasons if r.check}
    key = next(k for k in sorted(checks))
    page, _ = send(client, key, kind="project", clients=[alpha])
    assert "marked as proposed" in page
    saved = projects.statuses(db, alpha)[rec.project.key]
    assert (saved["status"], saved["note"]) == ("proposed", "Too dear")
    planned = {o.row["rule_key"] for o in old_findings.collect(db, tenants(db)).having(PLANNED)}
    assert planned and states(db)
    assert planned == checks
    also = re.search(r"takes in (\d+) old finding", page)
    of_key = db.execute("SELECT COUNT(*) FROM findings WHERE rule_key = ? AND resolved_at IS NULL", (key,)).fetchone()[
        0
    ]
    assert int(also[1]) + of_key == old_findings.collect(db, tenants(db)).count(PLANNED)
    # Turned down after all: they're back on the list.
    projects.set_status(db, alpha, rec.project.key, "declined", "", "sam")
    assert not old_findings.collect(db, tenants(db)).having(PLANNED)


def test_undoing_a_project_puts_back_what_was_said_of_it(client, db, seeded):
    alpha, rec = seeded
    make_user(db, "admin")
    login(client, "admin")
    projects.set_status(db, alpha, rec.project.key, "declined", "Too dear", "sam")
    key = next(r.check for r in rec.reasons if r.check)
    send(client, key, kind="project", clients=[alpha])
    decision = db.execute("SELECT id FROM finding_decisions").fetchone()[0]
    assert "Undone for" in client.post(f"{INDEX}/undo", data={"decision": decision}, follow_redirects=True).text
    saved = projects.statuses(db, alpha)[rec.project.key]
    assert (saved["status"], saved["note"]) == ("declined", "Too dear")


# -- Undoing ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", [HAND, ACCEPT, "outside"])
def test_a_decision_can_be_undone(client, db, team, kind):
    alpha, bravo, ids = team
    was = [dict(row(db, ids[i])) for i in ("a", "a2", "b")]
    login(client, "ann")
    form = {"to": ids["ann"], "do_by": day(9), "reason": "Agreed", "until": day(60), "note": "Email only"}
    send(client, "stale_users", kind=kind, clients=[alpha, bravo], **form)
    assert NEEDS not in states(db).values()
    decision = db.execute("SELECT id FROM finding_decisions").fetchone()[0]
    done = client.post(f"{INDEX}/undo", data={"decision": decision}, follow_redirects=True)
    assert "Undone for 3 findings at 2 clients" in done.text
    assert [dict(row(db, ids[i])) for i in ("a", "a2", "b")] == was
    again = client.post(f"{INDEX}/undo", data={"decision": decision}, follow_redirects=True)
    assert "nothing left to undo" in again.text


def test_undoing_leaves_what_somebody_has_said_since(client, db, team):
    alpha, bravo, ids = team
    login(client, "ann")
    send(client, "stale_users", kind="hand", clients=[alpha, bravo], to=ids["ann"], do_by=day(9))
    db.execute("UPDATE findings SET handed_to = ?, handed_at = ? WHERE id = ?", (ids["ben"], ago(-1), ids["a"]))
    db.execute("UPDATE findings SET resolved_at = ? WHERE id = ?", (ago(0), ids["a2"]))
    decision = db.execute("SELECT id FROM finding_decisions").fetchone()[0]
    done = client.post(f"{INDEX}/undo", data={"decision": decision}, follow_redirects=True)
    assert "Undone for 1 finding at 1 client" in done.text
    assert row(db, ids["a"])["handed_to"] == ids["ben"] and row(db, ids["a2"])["handed_to"] == ids["ann"]
    assert row(db, ids["b"])["handed_to"] is None


def test_undoing_covers_only_the_clients_the_person_may_change(client, db, team):
    alpha, bravo, ids = team
    decision = outside(db, [ids["a"], ids["a2"], ids["b"]])
    login(client, "ben")
    page = client.get(INDEX).text
    assert "2 findings" in page and "3 findings" not in page
    client.post(f"{INDEX}/undo", data={"decision": decision})
    assert states(db) == {ids["a"]: NEEDS, ids["a2"]: NEEDS, ids["b"]: OUTSIDE}
    again = client.post(f"{INDEX}/undo", data={"decision": decision}, follow_redirects=True)
    assert "nothing left to undo" in again.text and states(db)[ids["b"]] == OUTSIDE


def test_undoing_after_the_earlier_holder_was_deleted(client, db, team):
    alpha, _, ids = team
    findings.hand(db, ids["a"], ids["ben"], "ann")
    db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (ids["ben"],))
    login(client, "ann")
    send(client, "stale_users", kind="hand", clients=[alpha], to=ids["ann"], do_by=day(9))
    db.execute("DELETE FROM users WHERE id = ?", (ids["ben"],))
    decision = db.execute("SELECT id FROM finding_decisions").fetchone()[0]
    assert "Undone" in client.post(f"{INDEX}/undo", data={"decision": decision}, follow_redirects=True).text
    assert row(db, ids["a"])["handed_to"] is None


def test_the_words_of_a_decision_go_with_its_last_client(db, team):
    alpha, bravo, ids = team
    outside(db, [ids["a"], ids["b"]])
    db.execute("DELETE FROM tenants WHERE id = ?", (alpha,))
    assert db.execute("SELECT COUNT(*) FROM finding_decisions").fetchone()[0] == 1
    db.execute("DELETE FROM tenants WHERE id = ?", (bravo,))
    assert db.execute("SELECT COUNT(*) FROM finding_decisions").fetchone()[0] == 0


# -- One job, and one finding ------------------------------------------------------------------------------------------


def test_handing_on_is_said_of_what_is_coming_up_too(client, db, two_tenants):
    """One job, one owner (jobs.py), also when it's handed on from here, and when that's undone."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    uid = make_user(db, "admin")
    tenant = store.get_tenant(db, alpha)
    open_ = {
        findings.name_of(r["rule_key"], r["object_id"]): r
        for r in db.execute("SELECT * FROM findings WHERE resolved_at IS NULL AND accepted_at IS NULL")
    }
    item = next(i for i in upcoming.collect(db, [tenant]).items if i.finding in open_)
    found = open_[item.finding]
    db.execute("UPDATE findings SET first_seen = ? WHERE id = ?", (ago(200), found["id"]))
    login(client, "admin")
    send(client, found["rule_key"], kind="hand", clients=[alpha], to=uid, do_by=day(9))

    def said():
        return item_states.of(item_states.load(db, [alpha]), item)

    assert (said()["handed_to"], said()["do_by"]) == (uid, day(9))
    client.post(f"{INDEX}/undo", data={"decision": db.execute("SELECT id FROM finding_decisions").fetchone()[0]})
    assert said()["handed_to"] is None


def test_one_finding_from_its_sheet(client, db, team):
    alpha, _, ids = team
    login(client, "ann")
    done = client.post(f"/findings/{ids['a']}/outside", data={"note": "No devices"}, follow_redirects=True)
    assert "the client isn&#39;t told" in done.text and states(db)[ids["a"]] == OUTSIDE
    client.post(f"/findings/{ids['a']}/outside", data={"undo": "1"})
    assert states(db)[ids["a"]] == NEEDS
    client.post("/logout")
    login(client, "ben")
    assert client.post(f"/findings/{ids['b']}/outside").status_code == 404
    client.post("/logout")
    login(client, "customer")
    assert client.post(f"/findings/{ids['a']}/outside").status_code == 403


def test_a_standard_that_leaves_the_check_out_is_a_hint(client, db, team):
    alpha, bravo, ids = team
    gid = tenant_groups.create(db, {"name": "Bronze", "category": "Tier", "description": ""}, "test")
    tenant_groups.set_members(db, gid, [bravo])
    standards.save(db, None, "Bronze", {"spf_record"}, [gid], "sam")
    login(client, "ann")
    assert "not in the standard at 1 client" in client.get(INDEX).text
    page = client.get(f"{INDEX}/stale_users?pick=beyond").text
    ticked = re.findall(r'name="clients" value="(\d+)"[^>]* checked', page)
    assert ticked == [str(bravo)] and set(states(db).values()) == {NEEDS}
