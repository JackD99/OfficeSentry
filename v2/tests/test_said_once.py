"""What changed, each thing said once (``reports/said_once.py``) and the line above every client's report
(``reports/since.py``): each number opens exactly what it counts, and nobody reads about a report they can't open."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import changes, delivery, state_history, store
from officesentry.changes import Change
from officesentry.reports import month_changes, monthly_review, our_work, rollups, said_once, since

from .conftest import login, make_user

NOW = datetime.now(UTC)
START = 40  # days ago, before the 30 a page looks back


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def collect(db, tenant_id, collector, days_ago, status="succeeded", **objects) -> int:
    rid = store.enqueue_run(db, tenant_id, collector)
    db.execute("UPDATE runs SET status = 'running' WHERE id = ?", (rid,))
    for kind, items in objects.items():
        store.add_objects(db, rid, kind, [(i.pop("_id", i.get("id")), i) for i in map(dict, items)])
    store.finish_run(db, rid, status)
    db.execute("UPDATE runs SET finished_at = ? WHERE id = ?", (iso(days_ago), rid))
    state_history.record_finished(db, rid)
    return rid


def person(uid: str, name: str = "", **more) -> dict:
    return {
        "id": uid,
        "displayName": name or uid.capitalize(),
        "userPrincipalName": f"{uid}@contoso.example",
        "accountEnabled": True,
        "userType": "Member",
        "assignedLicenses": [],
        **more,
    }


def policy(pid: str, state: str, name: str = "") -> dict:
    return {"id": pid, "displayName": name or pid, "state": state}


def role(uid: str, name: str, role_name: str = "Global Administrator") -> dict:
    return {
        "_id": f"{uid}-{role_name}",
        "principalId": uid,
        "principalType": "user",
        "displayName": name,
        "userPrincipalName": f"{uid}@contoso.example",
        "roleName": role_name,
        "privileged": True,
        "assignment": "active",
    }


def laptop(did: str, owner: str, **more) -> dict:
    return {
        "id": did,
        "deviceName": did.upper(),
        "userId": owner,
        "userPrincipalName": f"{owner}@contoso.example",
        "operatingSystem": "Windows",
        "complianceState": "compliant",
        "isEncrypted": True,
        **more,
    }


@pytest.fixture
def tenant(db, connection_id):
    tid = store.create_tenant(db, "Contoso", "contoso.onmicrosoft.com", connection_id)
    db.execute("UPDATE tenants SET consented_at = ? WHERE id = ?", (iso(60), tid))
    return store.get_tenant(db, tid)


@pytest.fixture
def busy(db, tenant):
    """A client whose month had something of everything: one policy put back to report-only, a new admin, a starter with
    a laptop and a licence, a leaver, and a laptop of somebody nothing else happened to."""
    staff = [person("ann"), person("bob"), person("cat")]
    collect(db, tenant["id"], "users", START, user=staff)
    collect(db, tenant["id"], "users", 5, user=[person("ann"), person("bob"), person("dee", "Dee Dawson")])
    collect(db, tenant["id"], "users", 1, user=[person("ann"), person("bob"), person("dee", "Dee Dawson")])
    collect(db, tenant["id"], "conditional_access", START, ca_policy=[policy("p1", "enabled", "Block old sign-ins")])
    was = policy("p1", "enabledForReportingButNotEnforced", "Block old sign-ins")
    collect(db, tenant["id"], "conditional_access", 1, ca_policy=[was])
    collect(db, tenant["id"], "admin_roles", START, role_assignment=[role("ann", "Ann")])
    collect(db, tenant["id"], "admin_roles", 1, role_assignment=[role("ann", "Ann"), role("bob", "Bob")])
    collect(db, tenant["id"], "devices", START, managed_device=[laptop("lap-ann", "ann")])
    mine = [laptop("lap-ann", "ann", complianceState="noncompliant"), laptop("lap-dee", "dee")]
    collect(db, tenant["id"], "devices", 1, managed_device=mine)
    return tenant


def key_changes(db, tenant) -> list[Change]:
    return changes.all_changes(db, tenant["id"], iso(30))


def test_one_persons_changes_are_one_thing_and_none_are_lost(db, busy):
    found = key_changes(db, busy)
    things = said_once.things(found)
    assert sum(len(t.changes) for t in things) == len(found)
    dee = next(t for t in things if t.about == "user:dee")
    assert dee.name == "Dee Dawson"
    assert {c.area for c in dee.changes} == {"Accounts", "Devices"}  # her laptop came with her
    # Ann's laptop stands alone: nothing else of hers changed.
    assert next(t for t in things if t.about == "device:lap-ann").name == "LAP-ANN"


def test_the_sentence_says_what_matters_first_and_counts_the_rest(db, busy):
    said = said_once.sentences(key_changes(db, busy))
    assert said_once.text(said) == (
        "“Block old sign-ins” was put back to report-only, so it stops nobody. Bob became a Global Administrator."
        " One account added, one account deleted. Changes to one other thing."
    )
    assert said[0][0].urgent and not said[1][0].urgent


def test_every_count_opens_exactly_what_it_counts(client, db, busy):
    make_user(db, "tech", all_tenants=True)
    login(client, "tech")
    every = said_once.things(key_changes(db, busy))
    for most in (said_once.MOST, 1, None):
        for clause in (c for sentence in said_once.sentences(key_changes(db, busy), most) for c in sentence):
            assert len(said_once.chosen(every, clause.key)) == clause.n
            page = client.get(f"/tenants/{busy['id']}/changes?only={clause.key}").text
            section = page[page.index('id="key-changes"') :]
            section = section[: section.index("</section>")]
            assert len(re.findall(r'<li(?: class="opens")?><span class="chg', section)) == clause.n
            assert f"{clause.n} of {len(every)}" in section


def test_what_changed_links_to_those_pages_and_the_file_says_the_same(client, db, busy):
    make_user(db, "tech", all_tenants=True)
    login(client, "tech")
    page = client.get("/changes").text
    assert "only=stopped" in page and "Bob became a Global Administrator" in page
    assert "Bob became a Global Administrator" in client.get("/changes.csv").text


def test_an_unknown_or_empty_choice_shows_everything_or_says_so(client, db, busy):
    make_user(db, "tech", all_tenants=True)
    login(client, "tech")
    assert "Show every key change" not in client.get(f"/tenants/{busy['id']}/changes?only=nonsense").text
    assert "0 of" in client.get(f"/tenants/{busy['id']}/changes?only=app").text


def test_a_sentence_leaves_out_reports_the_reader_cant_open(db, busy):
    whole = month_changes.across(db, [busy])[0]
    few = month_changes.narrowed(whole, lambda key: key in ("devices", "mfa"))
    assert said_once.text(few.said) == "One device no longer compliant, one device added."
    assert few.changes == sum(few.by_report.values())
    assert month_changes.narrowed(whole, lambda key: False).said == []


def test_a_stored_line_says_what_was_worked_out(db, busy):
    first = month_changes.across(db, [busy])[0]
    again = month_changes.across(db, [busy])[0]
    assert first.key and said_once.text(first.said) == said_once.text(again.said)
    assert [c.about for c in first.key] == [c.about for c in again.key]


def test_nothing_is_said_without_a_start_to_compare(db, tenant):
    collect(db, tenant["id"], "users", 3, user=[person("ann")])
    collect(db, tenant["id"], "users", 1, user=[person("ann"), person("bob")])
    assert said_once.sentences(key_changes(db, tenant)) == []


def test_a_name_that_is_only_an_id_is_counted():
    app = [Change("Apps", "added", "8f3c", "Granted Mail.Read", about="app:8f3c", name="8f3c", act=changes.APP_GRANTED)]
    assert said_once.text(said_once.sentences(app)) == "One app was given more access."
    app[0].name = ""
    assert said_once.text(said_once.sentences(app)) == "One app was given more access."


def test_two_people_with_one_name_are_two_people():
    two = [
        Change("Admins", "added", f"{i}@x", "", about=f"user:{i}", name="Sam Lee", act=changes.ADMIN_ADDED)
        for i in "ab"
    ]
    assert len(said_once.things(two)) == 2
    assert said_once.sentences(two)[0][0].n == 2


def test_one_more_role_isnt_becoming_an_admin(db, tenant):
    collect(db, tenant["id"], "admin_roles", START, role_assignment=[role("ann", "Ann")])
    both = [role("ann", "Ann"), role("ann", "Ann", "User Administrator")]
    collect(db, tenant["id"], "admin_roles", 1, role_assignment=both)
    found = key_changes(db, tenant)
    assert len(found) == 1 and found[0].act == ""
    assert said_once.text(said_once.sentences(found)) == "Changes to one thing."


def test_the_client_gets_counts_and_never_a_name_or_a_setting(db, busy):
    told = " ".join(said_once.for_client(said_once.sentences(key_changes(db, busy), None)))
    assert "One sign-in protection is no longer switched on." in told
    for word in ("Bob", "Ann", "Dee", "Block old", "report-only", "@", "safe", "secure"):
        assert word not in told


# -- By day -------------------------------------------------------------------------------------------


def test_days_hold_every_change_once_and_say_between_which_reads(db, busy):
    found = key_changes(db, busy)
    days, undated = said_once.days(db, busy["id"], found, iso(30))
    assert sum(d.count for d in days) + sum(len(t.changes) for t in undated) == len(found)
    # Dee was there five days ago and not at the read before that, 40 days ago.
    first = next(d for d in days if any(t.about == "user:dee" for t in d.things))
    assert first.last == (NOW - timedelta(days=5)).date()
    assert first.first == (NOW - timedelta(days=START)).date()


def test_a_time_from_microsoft_gives_the_day(db, tenant):
    collect(db, tenant["id"], "users", START, user=[person("ann")])
    collect(db, tenant["id"], "users", 1, user=[person("ann"), person("bob", createdDateTime=iso(12))])
    days, _ = said_once.days(db, tenant["id"], key_changes(db, tenant), iso(30))
    assert [(d.exact, d.last) for d in days] == [(True, (NOW - timedelta(days=12)).date())]


# -- MFA ----------------------------------------------------------------------------------------------


def method(uid: str, registered: bool) -> dict:
    return {"id": uid, "isMfaRegistered": registered, "methodsRegistered": ["microsoftAuthenticatorPush"] * registered}


def test_mfa_changes_count_people_there_on_both_days(db, tenant):
    guest = person("gus", userType="Guest", userPrincipalName="gus_x.example#EXT#@contoso.example")
    staff = [person("ann"), person("bob"), guest]
    collect(db, tenant["id"], "users", START, user=staff)
    collect(db, tenant["id"], "users", 1, user=[*staff, person("new")])
    collect(
        db,
        tenant["id"],
        "mfa_registration",
        START,
        mfa_registration=[method("ann", False), method("bob", True), method("gus", False)],
    )
    collect(
        db,
        tenant["id"],
        "mfa_registration",
        1,
        mfa_registration=[method("ann", True), method("bob", False), method("gus", True), method("new", True)],
    )
    assert {(c.name, c.act) for c in changes.mfa_changes(db, tenant["id"], iso(30))} == {
        ("Ann", changes.MFA_SET_UP),
        ("Bob", changes.MFA_GONE),
    }


# -- Findings -----------------------------------------------------------------------------------------


def finding(db, tenant_id, rule, object_id, days_ago, how=None, fixed=None) -> int:
    return db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, subject, detail, severity, first_seen, last_seen,"
        " resolved_at, resolved_how) VALUES (?, ?, ?, ?, '', 'high', ?, ?, ?, ?)",
        (tenant_id, rule, object_id, object_id, iso(days_ago), iso(1), fixed and iso(fixed), how),
    ).lastrowid


def test_only_findings_about_things_that_arrived_are_on_something_new(db, busy):
    ids = {
        name: finding(db, busy["id"], rule, thing, 3)
        for name, rule, thing in (
            ("arrived", "device_compliance", "lap-dee"),
            ("there", "device_compliance", "lap-ann"),
            ("new person", "users_mfa_registered", "dee"),
            ("a rule on a mailbox", "suspicious_inbox_rules", "ann:rule-1"),
            ("the whole client", "secure_defaults", ""),
        )
    }
    rows = db.execute("SELECT * FROM findings").fetchall()
    assert said_once.on_new_things(db, busy["id"], rows, iso(30)) == {ids["arrived"], ids["new person"]}


def test_nothing_is_new_when_there_was_no_read_to_be_in(db, tenant):
    collect(db, tenant["id"], "devices", 1, managed_device=[laptop("lap-1", "ann")])
    finding(db, tenant["id"], "device_compliance", "lap-1", 1)
    rows = db.execute("SELECT * FROM findings").fetchall()
    assert said_once.on_new_things(db, tenant["id"], rows, iso(30)) == set()


def test_how_they_were_fixed_adds_up_here_and_in_our_work(client, db, busy):
    for i, how in enumerate(("put_right", "put_right", "removed", "not_applicable", None)):
        finding(db, busy["id"], "device_compliance", f"d{i}", 35, how, fixed=0.01)
    work = our_work.build(db, [busy])
    assert work.how == [("Put right", 2), ("Removed", 1), ("No longer relevant", 1), ("Not known how", 1)]
    assert sum(n for _, n in work.how) == work.fixed == 5
    make_user(db, "tech", all_tenants=True)
    login(client, "tech")
    page = client.get(f"/tenants/{busy['id']}/changes").text
    assert "5 fixed: 2 put right, 1 removed, 1 no longer relevant, 1 not known how." in " ".join(page.split())


# -- The line above every client's report -------------------------------------------------------------


def _rollup(flagged: dict[str, int], change: dict[str, int | None] | None = None) -> rollups.Rollup:
    rows = []
    for i, (name, n) in enumerate(flagged.items()):
        row = rollups.RollupRow({"id": i, "name": name, "tenant_ref": name}, {since.FLAGGED: n})
        if change and change.get(name) is not None:
            row.values[since.SINCE] = change[name]
        rows.append(row)
    columns = [rollups.Column(since.FLAGGED, "To review")]
    columns += [rollups.Column(since.SINCE, "Since", "change")] if change else []
    return rollups.Rollup("mfa", "MFA", "", columns, rows, NOW)


def test_the_line_names_the_few_with_half_of_it():
    line = since.line(_rollup({"A": 50, "B": 30, "C": 5, "D": 4, "E": 3, "F": 2}))
    assert line.most_words == "One client has 50 of the 94" and line.names == "A"
    # Two level at the cut: naming one of them would be a coin toss, so both are named.
    assert since.line(_rollup({"A": 20, "B": 20, "C": 5, "D": 4, "E": 3, "F": 2})).names == "A and B"
    assert since.line(_rollup({"A": 5, "B": 5, "C": 5, "D": 5})) is None
    assert since.line(_rollup({"A": 5})) is None


def test_each_count_in_the_line_cuts_the_page_to_those_clients():
    change = {"A": -2, "B": 1, "C": 0, "D": None}
    line = since.line(_rollup({"A": 1, "B": 2, "C": 3, "D": 4}, change))
    assert [w for _, w in line.moves] == ["fewer at 1 client", "more at 1", "the same at 1"]
    assert line.cant == "1 can't be compared"
    for show, names in ((since.FEWER, ["A"]), (since.MORE, ["B"]), (since.SAME, ["C"]), ("nonsense", list("ABCD"))):
        cut = _rollup({"A": 1, "B": 2, "C": 3, "D": 4}, change)
        since.line(cut, show)
        assert [r.tenant["name"] for r in cut.rows] == names


@pytest.fixture
def three(db, busy, connection_id):
    ids = [busy["id"]]
    for n in (2, 3):
        tid = store.create_tenant(db, f"Client {n}", f"client{n}.onmicrosoft.com", connection_id)
        two = [role("x", "X"), role("y", "Y")]
        for days_ago, held in ((START, two), (1, two[: n - 1])):  # one fewer at client 2, the same at client 3
            collect(db, tid, "users", days_ago, user=[person("x"), person("y")])
            collect(db, tid, "admin_roles", days_ago, role_assignment=held)
            collect(db, tid, "conditional_access", days_ago, ca_policy=[policy("p1", "enabled")])
        ids.append(tid)
    return [store.get_tenant(db, i) for i in ids]


def test_a_since_figure_is_the_pages_own_count_less_the_one_then(client, db, three):
    counts = month_changes.across(db, three) and month_changes.reviewed(db, three)
    data = since.add(rollups.build(db, three, "admins"), db, three)
    assert data.columns[1].kind == "change"
    for row in data.rows:
        then, now = counts[row.tenant["id"]]["admins"]
        assert row.values[since.FLAGGED] == now and row.values[since.SINCE] == now - then
    make_user(db, "tech", all_tenants=True)
    login(client, "tech")
    line = since.line(data)
    assert [len(rows) for rows in (line.fewer, line.more, line.same)] == [1, 1, 1]
    for show, rows in ((since.FEWER, line.fewer), (since.MORE, line.more), (since.SAME, line.same)):
        page = client.get(f"/across/admins?show={show}").text
        assert f"{len(rows)} of 3 clients" in page
        for t in three:
            there = f'data-name="{t["name"].lower()} ' in page or f'<h2 tabindex="-1">{t["name"]}</h2>' in page
            assert there == any(r.tenant["id"] == t["id"] for r in rows)


def test_a_count_the_worker_didnt_see_has_no_since(db, three):
    month_changes.across(db, three)
    data = rollups.build(db, three, "admins")
    data.rows[0].values[since.FLAGGED] += 1  # what the page counts now isn't what was compared
    since.add(data, db, three)
    assert since.SINCE not in data.rows[0].values


def test_a_reader_who_cant_open_a_whole_report_has_no_since(db, three, monkeypatch):
    month_changes.across(db, three)
    monkeypatch.setattr(since.data_reports, "fullest", lambda key, opens: False)
    data = since.add(rollups.build(db, three, "admins"), db, three, lambda tenant_id: lambda key: True)
    assert all(since.SINCE not in r.values for r in data.rows)
    assert [c.key for c in data.columns].count(since.SINCE) == 0


# -- The weekly email and the month's review ----------------------------------------------------------


def test_the_digest_puts_a_clients_news_together(db, three, monkeypatch):
    row = monthly_review.rollup_row
    # Only some of their data is here, which reads as out of date.
    monkeypatch.setattr(monthly_review, "rollup_row", lambda *a, **kw: {**row(*a, **kw), "stale_data": False})
    finding(db, three[0]["id"], "device_compliance", "lap-ann", 2)
    data = delivery.digest_data(db, "monthly", NOW)
    first = data["first"][0]
    assert first["row"]["tenant"]["id"] == three[0]["id"] and len(first["findings"]) == 1
    assert "Bob became a Global Administrator" in first["said"]
    named = {e["row"]["tenant"]["name"] for e in data["first"]} | set(data["small"]) | set(data["quiet"])
    assert named == {t["name"] for t in three} and data["quiet"] == ["Client 3"]


def test_a_client_with_old_data_is_never_said_to_have_nothing_new(db, tenant):
    collect(db, tenant["id"], "users", START, user=[person("ann")])
    assert delivery.digest_data(db, "weekly", NOW)["quiet"] == []


def test_the_review_offers_the_clients_words_and_leaves_out_what_theirs_does(client, db, busy):
    finding(db, busy["id"], "device_compliance", "gone", 35, "put_right", fixed=2)
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    period = NOW.strftime("%Y-%m")
    page = client.get(f"/reporting/{period}/{busy['id']}/evidence").text
    assert 'data-add-sentence="One account was added."' in page
    assert "One security issue was fixed, and it was urgent." in page
    shown = page[page.index('id="happened"') : page.index("data-added")]
    assert "Bob" not in shown and "Block old" not in shown

    report = monthly_review.leave_out(monthly_review.build(db, busy), {"check:device_compliance"})
    assert not any("fixed" in text for text in said_once.month(report, [], True, True))


def test_leaving_an_mfa_check_out_of_a_review_leaves_out_who_changed_theirs(client, db, tenant):
    for days, methods in ((START, ["microsoftAuthenticatorPush"]), (1, [])):
        collect(db, tenant["id"], "users", days, user=[person("ann")])
        mfa = {"_id": "ann", "isMfaRegistered": bool(methods), "methodsRegistered": methods}
        collect(db, tenant["id"], "mfa_registration", days, mfa_registration=[mfa])
    report = monthly_review.build(db, tenant)
    assert [c.area for c in report.changes] == ["MFA"]
    assert monthly_review.leave_out(report, {"check:device_compliance"}).changes == report.changes
    assert monthly_review.leave_out(report, {"check:users_mfa_registered"}).changes == []

    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    period = NOW.strftime("%Y-%m")
    lost = "no longer has a second step"
    assert lost in client.get(f"/reporting/{period}/{tenant['id']}/evidence").text
    db.execute(
        "INSERT INTO report_hidden (tenant_id, period, item, created_at) VALUES (?, ?, ?, ?)",
        (tenant["id"], period, "check:users_mfa_registered", iso(0)),
    )
    assert lost not in client.get(f"/reporting/{period}/{tenant['id']}/evidence").text
