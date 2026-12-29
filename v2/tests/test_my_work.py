"""My work (my_work.py, web/my_work.py): one list of what's handed to someone, the team's lists, and handing on from
Coming up. A list only ever has what its reader may open, whoever holds it."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from officesentry import home, item_states, my_work, store, upcoming
from tests import licencedata as ld
from tests.conftest import login as sign_in
from tests.conftest import make_user
from tests.seed import seed_tenant
from tests.test_roles import role_user

ISO = "%Y-%m-%dT%H:%M:%SZ"
TODAY = datetime.now(UTC).date()


def login(client, username) -> None:
    client.post("/logout")
    sign_in(client, username)


def _ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime(ISO)


def _finding(db, tenant_id, to=None, rule="admin_mfa", severity="high", days=60, n=1, **more) -> int:
    values = {
        "tenant_id": tenant_id,
        "rule_key": rule,
        "object_id": f"o{n}",
        "severity": severity,
        "subject": f"person{n}@c{tenant_id}.example",
        "detail": "",
        "first_seen": _ago(days),
        "last_seen": _ago(0),
        "handed_to": to,
        "handed_by": "lead" if to else None,
        "handed_at": _ago(days - 1) if to else None,
    } | more
    marks = ",".join("?" * len(values))
    return db.execute(f"INSERT INTO findings ({', '.join(values)}) VALUES ({marks})", tuple(values.values())).lastrowid


def _work(db, holder=None, shows=lambda kind, tenant_id: True, **more) -> my_work.Work:
    return my_work.build(db, db.execute("SELECT * FROM tenants").fetchall(), shows, holder=holder, **more)


def _audits(db, action) -> list[str]:
    return [r[0] for r in db.execute("SELECT detail FROM audit_log WHERE action = ? ORDER BY id", (action,))]


def _in(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).strftime(ISO)


def _subscription(db, tenant_id, days=40, sub="sub-1", status="Enabled", name="SPB") -> None:
    """The client's latest read of its subscriptions: one, renewing in ``days``."""
    rows = [
        {
            "id": sub,
            "skuId": "sku",
            "skuPartNumber": name,
            "status": status,
            "isTrial": False,
            "totalLicenses": 5,
            "nextLifecycleDateTime": _in(days),
        }
    ]
    seed_tenant(db, tenant_id, subscriptions=rows)


@pytest.fixture
def renewal(db, two_tenants, monkeypatch):
    """A client whose Business Premium renews in 40 days: past what Today shows, well within Coming up."""
    alpha, _ = two_tenants

    def read(days=40, sub="sub-1", status="Enabled"):
        item = upcoming.Item(
            dict(store.get_tenant(db, alpha)),
            upcoming.SUBSCRIPTION,
            "Business Premium (suspended)" if status != "Enabled" else "Business Premium renews",
            "5 licences.",
            TODAY + timedelta(days=days),
            days,
            "medium",
            lapsing=status != "Enabled",
            href=f"/tenants/{alpha}/data/subscriptions",
            ref=sub,
        )

        def collect(conn, tenants, *args, **kw):
            items = [item] if any(t["id"] == alpha and t["enabled"] for t in tenants) else []
            return upcoming.Upcoming(items, datetime.now(UTC), len(tenants))

        monkeypatch.setattr(upcoming, "collect", collect)
        return item

    read()
    return read


def _form(item, **more) -> dict:
    return {"key": f"due:{item.type}", "item": item.key} | more


# -- What's on the list ----------------------------------------------------------------------------------


def test_nine_jobs_at_nine_clients_are_all_on_one_page(client, db, connection_id):
    """The evidence behind the page: old findings at nine clients, none of which a recent-only list shows."""
    ids = [store.create_tenant(db, f"Client {n}", f"c{n}.onmicrosoft.com", connection_id) for n in range(9)]
    priya = role_user(db, "priya", "second_line", tenants=ids)
    for n, tenant_id in enumerate(ids):
        _finding(db, tenant_id, priya, severity=("high", "medium", "low")[n % 3], days=40 + n)
    login(client, "priya")
    page = client.get("/my-work").get_data(as_text=True)
    assert "9 jobs at 9 clients." in page and page.count('class="ledger-line plain"') == 9
    assert all(f"Client {n}</a>" in page for n in range(9))
    assert 'href="/my-work"' in client.get("/").get_data(as_text=True)


def test_a_job_leaves_when_it_is_done_and_not_before(db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, "ana")
    _finding(db, alpha, uid, days=400)
    _finding(db, alpha, uid, n=2, resolved_at=_ago(1))
    _finding(db, alpha, uid, n=3, accepted_at=_ago(2))  # a risk someone accepted, with no review date
    _finding(db, bravo, uid, n=4, accepted_at=_ago(90), accepted_until=_ago(1))  # its review date passed
    _finding(db, bravo, None, n=5)
    work = _work(db, uid)
    assert [(j.tenant["id"], j.line.count) for j in work.jobs] == [(alpha, 1), (bravo, 1)]


def test_findings_of_one_check_are_one_job(db, two_tenants):
    alpha, _ = two_tenants
    uid, other = make_user(db, "ana"), make_user(db, "bo")
    _finding(db, alpha, uid, n=1, severity="medium", do_by="2099-02-01")
    _finding(db, alpha, uid, n=2, severity="critical", do_by="2099-01-01")
    _finding(db, alpha, other, n=3)
    (job,) = _work(db, uid).jobs
    assert (job.line.count, job.line.level, job.do_by) == (2, "critical", date(2099, 1, 1))
    assert len(_work(db).jobs) == 2 and len({j.id for j in _work(db).jobs}) == 2


def test_past_its_date_comes_first_and_the_sentence_says_so(db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, "ana")
    _finding(db, alpha, uid, severity="critical")
    _finding(db, bravo, uid, n=2, severity="low", do_by=(TODAY - timedelta(days=1)).isoformat())
    _finding(db, bravo, uid, n=3, rule="mfa_registration", severity="low", do_by=(TODAY + timedelta(3)).isoformat())
    work = _work(db, uid)
    assert [j.line.level for j in work.jobs] == ["low", "low", "critical"] and work.late == 1
    assert work.sentence(lambda d: "Friday") == (
        "3 jobs at 2 clients. 1 is past its date. The next is to be done by Friday."
    )


def test_the_sentence_counts_every_job_for_today(db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, "ana")
    _finding(db, alpha, uid, do_by=TODAY.isoformat())
    assert _work(db, uid).sentence(str) == "1 job at 1 client. 1 is for today."
    _finding(db, bravo, uid, n=2, do_by=TODAY.isoformat())
    _finding(db, bravo, uid, n=3, rule="mfa_registration", do_by="2099-01-01")
    assert _work(db, uid).sentence(str) == "3 jobs at 2 clients. 2 are for today."


def test_paused_clients_are_named_not_listed(client, db, two_tenants):
    alpha, bravo = two_tenants
    uid = make_user(db, "ana")
    _finding(db, alpha, uid)
    _finding(db, bravo, uid, n=2)
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (bravo,))
    work = _work(db, uid)
    assert [j.tenant["id"] for j in work.jobs] == [alpha] and [t["id"] for t, _ in work.paused] == [bravo]
    login(client, "ana")
    assert "1 paused client has work handed on that isn't listed" in client.get("/my-work").get_data(as_text=True)


def test_a_collection_handed_on_stays_while_it_is_read_again(client, db, two_tenants):
    alpha, _ = two_tenants
    uid = make_user(db, "ana")
    run = "INSERT INTO runs (tenant_id, collector, status, created_at, finished_at, trigger)"
    run += " VALUES (?, ?, ?, ?, ?, 'schedule')"
    db.execute("UPDATE tenants SET consented_at = ?", (_ago(90),))
    db.execute(run, (alpha, "users", "failed", _ago(0.1), _ago(0.1)))
    login(client, "ana")
    client.post(f"/tenants/{alpha}/work/hand", data={"key": "collection", "to": str(uid)})
    assert [j.line.kind for j in _work(db, uid).jobs] == ["collection"]
    db.execute(run, (alpha, "users", "queued", _ago(0), None))
    client.get("/today")  # which forgets the hand-offs of lines that have cleared
    assert db.execute("SELECT handed_to FROM item_state").fetchone()[0] == uid
    db.execute("UPDATE runs SET status = 'failed', finished_at = ? WHERE status = 'queued'", (_ago(0),))
    assert [j.line.kind for j in _work(db, uid).jobs] == ["collection"]


# -- Coming up -------------------------------------------------------------------------------------------


def test_hand_on_a_renewal_from_coming_up(client, db, two_tenants, renewal):
    alpha, _ = two_tenants
    make_user(db, "admin")
    ana = role_user(db, "ana", "second_line", tenants=[alpha])
    item = renewal()
    login(client, "admin")
    page = client.get("/upcoming").get_data(as_text=True)
    assert "Mark as in hand" in page and "Nobody</td>" in page.replace("\n", "")
    resp = client.post(f"/tenants/{alpha}/work/hand", data=_form(item, to=str(ana), next="/upcoming?x=1"))
    assert resp.headers["Location"] == "/upcoming?x=1"
    assert _audits(db, "item_handed") == ["due:Subscription:Business Premium renews to ana"]
    assert "ana" in client.get("/upcoming.csv").get_data(as_text=True)
    # Today only lists the next seven days, but opening it mustn't forget what's further off.
    client.get("/today")
    (job,) = _work(db, ana).jobs
    assert job.item.key == "due:Subscription:sub-1" and job.tenant["id"] == alpha


def test_a_renewal_stays_with_its_holder_when_it_lapses_and_goes_when_it_renews(db, client, two_tenants, renewal):
    alpha, _ = two_tenants
    uid = make_user(db, "admin")
    login(client, "admin")
    client.post(f"/tenants/{alpha}/work/hand", data=_form(renewal(days=3), to=str(uid)))
    renewal(days=30, status="Suspended")  # nobody renewed it: another title, and the date its data goes
    client.get("/today")
    assert [j.item.title for j in _work(db, uid).jobs] == ["Business Premium (suspended)"]
    renewal(days=33)  # renewed for another month: nobody has dealt with that one yet
    assert _work(db, uid).jobs == []
    client.get("/today")
    assert db.execute("SELECT COUNT(*) FROM item_state").fetchone()[0] == 0


def test_in_hand_goes_to_whoever_says_so_unless_someone_has_it(client, db, two_tenants, renewal):
    alpha, _ = two_tenants
    admin, ana = make_user(db, "admin"), role_user(db, "ana", "second_line", tenants=[alpha])
    item = renewal()
    login(client, "admin")
    client.post(f"/tenants/{alpha}/work/in-hand", data=_form(item))
    (job,) = _work(db, admin).in_hand
    assert job.line.in_hand and "admin, in hand" in client.get("/upcoming").get_data(as_text=True)
    client.post(f"/tenants/{alpha}/work/in-hand", data=_form(item, undo="1"))
    assert len(_work(db, admin).to_do) == 1  # still theirs
    client.post(f"/tenants/{alpha}/work/in-hand", data=_form(item))
    client.post(f"/tenants/{alpha}/work/hand", data=_form(item, to=str(ana)))
    assert len(_work(db, ana).to_do) == 1  # the new holder says so again
    client.post(f"/tenants/{alpha}/work/in-hand", data=_form(item))
    assert _work(db, ana).in_hand and not _work(db, admin).jobs
    client.post(f"/tenants/{alpha}/work/hand", data=_form(item, to=""))
    row = db.execute("SELECT * FROM item_state").fetchone()
    assert {row[c] for c in item_states.NOBODY} == {None}


def test_a_renewals_date_goes_with_it_to_a_colleague(client, db, two_tenants, renewal):
    alpha, _ = two_tenants
    make_user(db, "admin")
    ana, bo = make_user(db, "ana"), make_user(db, "bo")
    item, day = renewal(), (TODAY + timedelta(days=5)).isoformat()
    login(client, "admin")
    client.post(f"/tenants/{alpha}/work/hand", data=_form(item, to=ana))
    client.post(f"/tenants/{alpha}/work/date", data=_form(item, do_by=day))
    client.post(f"/tenants/{alpha}/work/hand", data=_form(item, to=bo))
    (job,) = _work(db, bo).jobs
    assert str(job.do_by) == day


def test_a_hand_off_made_on_today_before_the_upgrade_still_counts(db, two_tenants, renewal):
    alpha, _ = two_tenants
    uid, bo = make_user(db, "ana"), make_user(db, "bo")
    item = renewal(days=3)
    old = "INSERT INTO item_state (tenant_id, item_key, handed_to, handed_by, handed_at) VALUES (?, ?, ?, 'x', ?)"
    db.execute(old, (alpha, "due:Subscription", uid, _ago(1)))  # the line for several of a kind
    assert len(_work(db, uid).jobs) == 1
    db.execute(old, (alpha, "due:Subscription:Business Premium renews", bo, _ago(1)))
    assert not _work(db, uid).jobs and len(_work(db, bo).jobs) == 1
    item_states.keep_item(db, item_states.load(db, [alpha]), item, do_by="2099-01-01")
    row = item_states.of(item_states.load(db, [alpha]), item)
    assert (row["item_key"], row["handed_to"], row["do_by"]) == ("due:Subscription:sub-1", bo, "2099-01-01")


def test_today_keeps_two_holders_of_one_kind_apart(db, two_tenants):
    alpha, _ = two_tenants
    tenant = dict(store.get_tenant(db, alpha))
    items = [
        upcoming.Item(tenant, upcoming.TRIAL, f"Trial {n}", "", TODAY + timedelta(n), n, "low", ref=str(n))
        for n in (1, 2, 3)
    ]
    states = {
        (alpha, "due:Trial:1"): {"handed_to": 7, "item_due": None},
        (alpha, "due:Trial:2"): {"handed_to": 8, "item_due": None, "snoozed_until": "2099-01-01T00:00:00Z"},
    }
    lines = home.due_lines(tenant, items, datetime.now(UTC), states)
    assert [(e.handed_to, bool(e.snoozed_until), e.count) for e in lines] == [
        (7, False, 1),
        (8, True, 1),
        (None, False, 1),
    ]
    assert len({e.seen_key for e in lines}) == 3 and all(e.key.split(":")[1] == "Trial" for e in lines)


def test_every_kind_of_thing_coming_up_has_a_steady_id(db, two_tenants):
    """Nothing seeded falls back to its title, which moves with its state."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha, subscriptions=ld.SUBSCRIPTIONS) if hasattr(ld, "SUBSCRIPTIONS") else seed_tenant(db, alpha)
    items = upcoming.collect(db, [store.get_tenant(db, alpha)]).items
    assert items and all(i.ref for i in items if i.tenant)
    assert len({i.place for i in items}) == len(items)


# -- Dates -------------------------------------------------------------------------------------------------


def test_the_holder_sets_a_date_and_nobody_else_without_the_right(client, db, two_tenants):
    alpha, _ = two_tenants
    # An account manager opens findings and holds this one, but doesn't hand work on.
    alex = role_user(db, "alex", "account_manager", tenants=[alpha])
    mine, other = _finding(db, alpha, alex), _finding(db, alpha, make_user(db, "bo"), n=2)
    login(client, "alex")
    day = (TODAY + timedelta(days=5)).isoformat()
    form = {"key": "finding:admin_mfa", "do_by": day}
    url = f"/tenants/{alpha}/work/date"
    assert client.post(url, data=form | {"finding": str(mine)}).status_code == 302
    assert client.post(url, data=form | {"finding": str(other)}).status_code == 403
    assert client.post(url, data=form | {"finding": [str(mine), str(other)]}).status_code == 403
    assert [r[0] for r in db.execute("SELECT do_by FROM findings ORDER BY id")] == [day, None]
    page = client.get("/my-work").get_data(as_text=True)
    assert "Set date" in page and "Hand to" not in page and "By person" not in page
    for wrong in ("", "yesterday", (TODAY - timedelta(days=2)).isoformat(), "2199-01-01"):
        client.post(url, data=form | {"finding": str(mine), "do_by": wrong})
    assert db.execute("SELECT do_by FROM findings WHERE id = ?", (mine,)).fetchone()[0] == day
    client.post(url, data=form | {"finding": str(mine), "remove": "1"})
    assert db.execute("SELECT do_by FROM findings WHERE id = ?", (mine,)).fetchone()[0] is None
    assert client.post(f"/tenants/{alpha}/work/hand", data=form | {"finding": str(mine), "to": ""}).status_code == 403


# -- Who sees what -----------------------------------------------------------------------------------------


def test_lists_hold_only_what_the_reader_may_open(client, db, two_tenants):
    alpha, bravo = two_tenants
    ana = role_user(db, "ana", "second_line", tenants=[alpha, bravo])
    role_user(db, "lead", "second_line", tenants=[alpha])
    role_user(db, "far", "second_line", tenants=[bravo])
    _finding(db, alpha, ana)
    _finding(db, bravo, ana, n=2, rule="mfa_registration")
    login(client, "lead")
    page = client.get("/my-work/team").get_data(as_text=True)
    assert "1 job handed on" in page and "Bravo" not in page and ">far<" not in page
    one = client.get(f"/my-work/team?person={ana}").get_data(as_text=True)
    assert "Alpha" in one and "Bravo" not in one and "person2@" not in one
    far = db.execute("SELECT id FROM users WHERE username = 'far'").fetchone()[0]
    assert client.get(f"/my-work/team?person={far}").status_code == 404
    assert client.get("/my-work/team?person=999").status_code == 404
    # A client account has neither page, and an auditor only their own.
    role_user(db, "aud", "auditor", tenants=[alpha])
    login(client, "aud")
    assert client.get("/my-work").status_code == 200 and client.get("/my-work/team").status_code == 403


def test_a_report_area_taken_away_on_one_client_leaves_both_lists(client, db, two_tenants):
    alpha, bravo = two_tenants
    ana = role_user(db, "ana", "second_line", tenants=[alpha, bravo])
    lead = role_user(db, "lead", "second_line", tenants=[alpha, bravo])
    for n, tenant_id in enumerate((alpha, bravo)):
        _finding(db, tenant_id, ana, n=n)
    deny = "INSERT INTO user_access (user_id, tenant_id, capability, allow, created_at)"
    deny += " VALUES (?, ?, 'reports.security', 0, '')"
    db.execute(deny, (lead, bravo))
    login(client, "lead")
    page = client.get(f"/my-work/team?person={ana}").get_data(as_text=True)
    assert "1 job at 1 client" in page and "person1@" not in page
    db.execute(deny, (ana, alpha))  # now Ana can't open what she holds at the first client
    page = client.get("/my-work/team").get_data(as_text=True)
    assert "1 job needs someone else" in page
    assert "ana can&#39;t open its findings any more" in client.get("/my-work/team?person=stuck").get_data(as_text=True)


@pytest.mark.parametrize("how", ["deleted", "disabled", "ungranted", "client"])
def test_work_nobody_can_do_shows_to_whoever_can_hand_it_on(client, db, two_tenants, renewal, how):
    alpha, bravo = two_tenants
    make_user(db, "admin")
    ana = role_user(db, "ana", "second_line", tenants=[alpha, bravo])
    bo = role_user(db, "bo", "second_line", tenants=[alpha])
    role_user(db, "elsewhere", "second_line", tenants=[bravo])
    _finding(db, alpha, ana)
    login(client, "admin")
    client.post(f"/tenants/{alpha}/work/hand", data=_form(renewal(), to=str(ana)))
    if how == "deleted":
        db.execute("DELETE FROM users WHERE id = ?", (ana,))
    elif how == "disabled":
        db.execute("UPDATE users SET disabled = 1 WHERE id = ?", (ana,))
    elif how == "ungranted":
        db.execute("DELETE FROM user_tenants WHERE user_id = ? AND tenant_id = ?", (ana, alpha))
    else:
        db.execute("UPDATE users SET role = 'client' WHERE id = ?", (ana,))
    login(client, "elsewhere")
    assert "someone else" not in client.get("/my-work").get_data(as_text=True)
    login(client, "bo")
    assert "2 jobs need someone else" in client.get("/my-work").get_data(as_text=True)
    page = client.get("/my-work/team?person=stuck").get_data(as_text=True)
    assert "2 jobs at 1 client." in page and page.count('name="job"') == 2
    ids = [j.id for j in _work(db).jobs]
    client.post("/my-work/hand", data={"person": "stuck", "job": ids, "to": str(bo)})
    assert len(_work(db, bo).jobs) == 2
    assert "someone else" not in client.get("/my-work").get_data(as_text=True)


def test_covering_someone_hands_on_only_what_the_colleague_can_open(client, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "admin")
    ana = role_user(db, "ana", "second_line", tenants=[alpha, bravo])
    bo = role_user(db, "bo", "second_line", tenants=[alpha])
    _finding(db, alpha, ana, do_by="2099-01-01")
    _finding(db, bravo, ana, n=2)
    login(client, "admin")
    ids = [j.id for j in _work(db, ana).jobs]
    page = client.post("/my-work/hand", data={"person": ana, "job": ids, "to": bo}, follow_redirects=True).text
    assert "Handed 1 job to bo. 1 stays here, because bo can&#39;t open it: Bravo" in page
    assert [(r["handed_to"], r["do_by"]) for r in db.execute("SELECT * FROM findings ORDER BY id")] == [
        (bo, "2099-01-01"),  # the date goes with the job
        (ana, None),
    ]
    page = client.post("/my-work/hand", data={"person": ana, "to": bo}, follow_redirects=True).text
    assert "Tick the jobs to hand on first." in page


def test_team_lists_leave_out_clients_where_the_reader_cannot_hand_on(client, db, two_tenants):
    """Handing on is taken away at one client: its jobs aren't in the lists by person, or moved from a made-up form."""
    alpha, bravo = two_tenants
    ana = role_user(db, "ana", "second_line", tenants=[alpha, bravo])
    lead = role_user(db, "lead", "second_line", tenants=[alpha, bravo])
    db.execute(
        "INSERT INTO user_access (user_id, tenant_id, capability, allow, created_at)"
        " VALUES (?, ?, 'findings.manage', 0, '')",
        (lead, bravo),
    )
    first = _finding(db, alpha, ana)
    second = _finding(db, bravo, ana, n=2)
    login(client, "lead")
    page = client.get(f"/my-work/team?person={ana}").get_data(as_text=True)
    assert "1 job at 1 client." in page and page.count('name="job"') == 1 and "Bravo" not in page
    ids = [j.id for j in _work(db, ana).jobs]
    client.post("/my-work/hand", data={"person": ana, "job": ids, "to": lead})
    held = dict(db.execute("SELECT id, handed_to FROM findings").fetchall())
    assert held == {first: lead, second: ana}
    form = {"key": "finding:admin_mfa", "finding": str(second), "to": str(lead)}
    assert client.post(f"/tenants/{bravo}/work/hand", data=form).status_code == 403
    assert client.post(f"/tenants/{alpha}/work/hand", data=form).status_code == 404


def test_a_finding_that_comes_back_has_no_date(db, two_tenants):
    from officesentry import findings

    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    row = db.execute("SELECT id FROM findings WHERE resolved_at IS NULL LIMIT 1").fetchone()
    findings.hand(db, row["id"], make_user(db, "ana"), "lead")
    findings.do_by(db, row["id"], "2099-01-01")
    db.execute("UPDATE findings SET resolved_at = ? WHERE id = ?", (_ago(1), row["id"]))
    findings.sync(db, store.get_tenant(db, alpha))
    assert db.execute("SELECT do_by FROM findings WHERE id = ?", (row["id"],)).fetchone()[0] is None


def test_an_empty_list_only_names_pages_its_reader_has(client, db, two_tenants):
    role_user(db, "desk", "first_line", all_tenants=True)
    role_user(db, "lead", "team_leader", all_tenants=True)
    login(client, "desk")  # starts on Helpdesk, and has neither Today nor Coming up
    page = client.get("/my-work").get_data(as_text=True)
    assert "Nothing is handed to you" in page
    assert "take one yourself" not in page and "Open Today" not in page
    login(client, "lead")
    page = client.get("/my-work").get_data(as_text=True)
    assert "You can take one yourself from Today or Coming up." in page and "Open Today" in page
