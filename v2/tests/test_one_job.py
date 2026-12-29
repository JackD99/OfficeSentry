"""One job, one holder (jobs.py): something on Coming up and the finding about it say the same, on every page, and are
counted once. Everything is found by the real checks from Microsoft's answers, so a pair that stops matching shows."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest

from officesentry import delivery, findings, home, item_states, jobs, my_work, store, upcoming
from officesentry.reports import precomputed
from officesentry.web import home as home_pages
from tests import graphdata as gd
from tests import licencedata as ld
from tests.conftest import login as sign_in
from tests.conftest import make_user
from tests.seed import SKUS, seed_tenant
from tests.test_roles import role_user
from tests.test_upcoming import _exchange, _in

ISO = "%Y-%m-%dT%H:%M:%SZ"
SUSPENDED = [ld.subscription("sub-v", "sku-v", "VISIOCLIENT", "Warning", ends_in=5)]


def login(client, username) -> None:
    client.post("/logout")
    sign_in(client, username)


def _ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime(ISO)


def _app(*ends) -> list[dict]:
    return [
        {
            "id": "app1",
            "appId": "a1",
            "displayName": "Payroll sync",
            "createdDateTime": "2024-01-01T00:00:00Z",
            "passwordCredentials": [{"displayName": f"s{n}", "endDateTime": _in(days)} for n, days in enumerate(ends)],
            "keyCredentials": [],
        }
    ]


def _seed(db, tenant_id, **more) -> None:
    seed_tenant(db, tenant_id, **({"subscriptions": SUSPENDED} | more))


def _pairs(db, tenant_id) -> dict[str, tuple[list[upcoming.Item], dict]]:
    """What's coming up at the client that has an open finding: the items and the finding, by check."""
    out: dict[str, tuple[list, dict]] = {}
    for i in upcoming.collect(db, [store.get_tenant(db, tenant_id)]).items:
        rule, _, object_id = i.finding.partition("|")
        row = db.execute(
            "SELECT * FROM findings WHERE tenant_id = ? AND rule_key = ? AND object_id = ? AND resolved_at IS NULL",
            (tenant_id, rule, object_id),
        ).fetchone()
        if row:
            out.setdefault(rule, ([], dict(row)))[0].append(i)
    return out


def _lapsing(db, tenant_id) -> tuple[upcoming.Item, dict]:
    (item,), row = _pairs(db, tenant_id)["subscriptions_lapsing"]
    return item, row


def _finding(db, finding_id) -> dict:
    return dict(db.execute("SELECT * FROM findings WHERE id = ?", (finding_id,)).fetchone())


def _row(db, item) -> dict:
    return item_states.of(item_states.load(db, [item.tenant["id"]]), item) or {}


def _agree(db, item, finding_id) -> dict:
    """What both rows say, after checking that it's the same."""
    row, found = _row(db, item), _finding(db, finding_id)
    said = {c: found[c] for c in jobs.SAID}
    assert {c: row.get(c) for c in jobs.SAID} == said
    return said


def _work(db, holder=None, shows=lambda kind, tenant_id: True) -> my_work.Work:
    work = my_work.build(db, db.execute("SELECT * FROM tenants").fetchall(), shows, holder=holder)
    return work.of(holder) if holder else work


def _form(item, **more) -> dict:
    return {"key": f"due:{item.type}", "item": item.key} | more


# -- Which finding is about what -------------------------------------------------------------------------


def test_each_check_that_is_on_coming_up_too_finds_its_other_half(db, two_tenants, monkeypatch):
    """The names are made in two places from what Microsoft sends, so they're compared on what the checks found."""
    alpha, _ = two_tenants
    monkeypatch.setattr(gd, "APPLICATIONS", _app(10, 12))
    _seed(db, alpha, exchange=_exchange())
    pairs = _pairs(db, alpha)
    assert set(pairs) == {"subscriptions_lapsing", "mailbox_quota", "app_credentials", "dmarc_policy"}
    assert len(pairs["app_credentials"][0]) == 2  # the finding is about the app, whichever of its secrets


# -- Said anywhere, shown everywhere ----------------------------------------------------------------------


def test_hand_on_one_renewal_and_every_page_names_the_same_person(client, db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    make_user(db, "admin")
    priya = role_user(db, "priya", "second_line", tenants=[alpha])
    item, found = _lapsing(db, alpha)
    login(client, "admin")
    client.post(f"/tenants/{alpha}/work/hand", data=_form(item, to=str(priya)))
    day = (datetime.now(UTC).date() + timedelta(days=3)).isoformat()
    client.post(f"/tenants/{alpha}/work/date", data=_form(item, do_by=day))
    client.post(f"/tenants/{alpha}/work/in-hand", data=_form(item))
    said = _agree(db, item, found["id"])
    assert (said["handed_to"], said["do_by"], said["in_hand_by"]) == (priya, day, "admin")

    def about(path: str, start: str, end: str) -> str:
        page = client.get(path).get_data(as_text=True)
        assert start in page, path
        part = page.split(start, 1)[1].split(end, 1)[0]
        return " ".join(re.sub(r"<select.*?</select>", "", part, flags=re.S).split())  # not who it could go to

    title = "Visio Plan 2 (grace period)"
    places = {
        "Coming up": about("/upcoming", f">{title}</a></td>", "</tr>"),
        "Today": about("/today", title, "</li>"),
        "Findings": about(f"/tenants/{alpha}/findings", f'id="check-{found["rule_key"]}"', "</summary>"),
        "The full list": about(f"/tenants/{alpha}/findings?list=1", f'data-finding="{found["id"]}"', "</tr>"),
        "The finding": about(f"/tenants/{alpha}/findings/{found['id']}", "<h3>History</h3>", "</dl>"),
        "Renewals and costs": about("/clients", '<section class="card flush ledger-card" id="lapsing">', "</section>"),
        "Renewals to prepare": about("/renewals", '<table class="stack-sm sortable" id="renewals-table">', "</table>"),
        "The renewal": about(f"/tenants/{alpha}/renewals", "How many to renew", "</table>"),
        "The client's subscriptions": about(f"/tenants/{alpha}/data/subscriptions", '<p class="held', "</p>"),
        "Work by person": about(f"/my-work/team?person={priya}", title, "</li>") + " priya",
    }
    assert {name for name, text in places.items() if "priya" not in text} == set()
    login(client, "priya")
    page = client.get("/my-work").get_data(as_text=True)
    assert page.count('class="ledger-line plain"') == 1 and "In hand" in page and "1 job at 1 client." in page


@pytest.mark.parametrize("start", ["finding", "due"])
def test_it_works_from_either_side(client, db, two_tenants, start):
    alpha, _ = two_tenants
    _seed(db, alpha)
    make_user(db, "admin")
    ana, bo = (role_user(db, name, "second_line", tenants=[alpha]) for name in ("ana", "bo"))
    item, found = _lapsing(db, alpha)
    form = _form(item) if start == "due" else {"key": "finding:subscriptions_lapsing", "finding": str(found["id"])}
    login(client, "admin")
    client.post(f"/tenants/{alpha}/work/in-hand", data=form)  # nobody's, so it's whoever says so
    said = _agree(db, item, found["id"])
    assert said["in_hand_by"] == "admin" and said["handed_to"] not in (None, ana, bo)
    client.post(f"/tenants/{alpha}/today/hand", data=form | {"to": str(ana)})
    assert _agree(db, item, found["id"]) | {"handed_at": ""} == jobs.NOTHING | {
        "handed_to": ana,
        "handed_by": "admin",
        "handed_at": "",
    }
    client.post(f"/tenants/{alpha}/today/snooze", data=form | {"until": "week"})
    assert _agree(db, item, found["id"])["snoozed_until"] and home.today(db, [store.get_tenant(db, alpha)]).due == 0
    client.post(f"/tenants/{alpha}/today/snooze", data=form | {"until": ""})
    client.post(f"/findings/{found['id']}/hand", data={"to": str(bo)})
    assert _agree(db, item, found["id"])["handed_to"] == bo
    client.post(f"/tenants/{alpha}/today/hand", data=form | {"to": ""})
    assert _agree(db, item, found["id"]) == jobs.NOTHING


def test_both_secrets_of_one_app_go_to_one_person(client, db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(gd, "APPLICATIONS", _app(10, 12))
    _seed(db, alpha)
    admin = make_user(db, "admin")
    (first, second), found = _pairs(db, alpha)["app_credentials"]
    login(client, "admin")
    client.post(f"/tenants/{alpha}/work/hand", data=_form(first, to=str(admin)))
    assert _agree(db, first, found["id"]) == _agree(db, second, found["id"])


def test_a_hand_off_at_one_client_says_nothing_at_another(client, db, two_tenants):
    alpha, bravo = two_tenants
    _seed(db, alpha)
    _seed(db, bravo)
    admin = make_user(db, "admin")
    login(client, "admin")
    client.post(f"/tenants/{alpha}/work/hand", data=_form(_lapsing(db, alpha)[0], to=str(admin)))
    assert _agree(db, *(lambda i, f: (i, f["id"]))(*_lapsing(db, bravo))) == jobs.NOTHING


# -- Counted once ------------------------------------------------------------------------------------------


def test_one_job_is_one_line_on_today_and_on_my_work(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    tenant, uid = store.get_tenant(db, alpha), make_user(db, "ana")
    item, found = _lapsing(db, alpha)
    db.execute("DELETE FROM findings WHERE id <> ?", (found["id"],))
    # Found after the client's first read, so it's news of its own to whoever can't open what's coming up.
    db.execute("UPDATE findings SET severity = 'high', first_seen = ?", (_ago(0.1),))
    db.execute("UPDATE tenants SET created_at = ?", (_ago(300),))
    db.execute("UPDATE runs SET created_at = ?, finished_at = ? WHERE id = 1", (_ago(200), _ago(200)))

    def lines(shows=lambda kind, tenant_id: True):
        today = home.today(db, [tenant], shows=shows)
        return [e.kind for e in today.entries if e.kind in ("due", "finding", "first")], today.new_severe

    assert lines() == (["due"], 0)
    kinds, _ = lines(lambda kind, tenant_id: kind != "due")
    assert len(kinds) == 1 and kinds != ["due"]  # it isn't lost for somebody who only opens findings

    db.execute("UPDATE findings SET handed_to = ?, handed_by = 'x', handed_at = ?", (uid, _ago(1)))
    jobs.join(db, tenant, upcoming.collect(db, [tenant]).items)
    (job,) = _work(db, uid).jobs
    assert (job.line.kind, job.item.key, job.severe) == ("due", item.key, True)
    (job,) = _work(db, uid, lambda kind, tenant_id: kind != "due").jobs
    assert job.line.kind == "finding"


def test_nearly_full_mailboxes_are_one_line(db, two_tenants):
    alpha, bravo = (dict(store.get_tenant(db, t)) for t in two_tenants)

    def mailbox(tenant, n, days=5):
        return upcoming.Item(tenant, upcoming.QUOTA, f"m{n}@x.com is nearly full", "", None, days, "high", ref=str(n))

    now = datetime.now(UTC)
    lines = home.due_lines(alpha, [mailbox(alpha, 1), mailbox(alpha, 2, 6)], now)
    lines += home.due_lines(bravo, [mailbox(bravo, 3)], now) + home.due_lines(bravo, [mailbox(bravo, 4, 0)], now)
    this_week, act_now = home_pages._ledger_groups(lines)
    assert home.fold_title(this_week) == "3 mailboxes nearly full" and act_now[0].word == "Act now"
    emailed = home.folded(lines)
    assert [(e.tenant["name"], e.count) for e in emailed] == [("2 clients", 3), ("Bravo Inc", 1)]
    folded = upcoming.fold([mailbox(alpha, 1), mailbox(bravo, 3)])
    assert [(i.title, i.tenant) for i in folded] == [("2 mailboxes nearly full", None)]


# -- Two people already ------------------------------------------------------------------------------------


def _said(who=None, days=1, **more) -> dict:
    held = {"handed_to": who, "handed_by": "x", "handed_at": _ago(days)} if who else {}
    return jobs.NOTHING | held | more


def test_settling_what_two_rows_say():
    day, later = "2026-01-02", "2026-01-09"
    assert jobs.settle([_said(), _said(5)])["handed_to"] == 5  # somebody beats nobody
    both = jobs.settle([_said(5, 9, do_by=day), _said(6, 1, do_by=later)])
    assert (both["handed_to"], both["also_handed"], both["do_by"]) == (6, 5, later)  # whoever was handed it last
    assert jobs.settle([_said(5, 9, do_by=day), _said(6, 1)])["do_by"] == day  # it was promised by then
    gone = _said() | {"handed_at": _ago(0)}  # handed last to an account that's been deleted since
    assert jobs.settle([gone, _said(6, 3)])["handed_to"] == 6
    busy = {"in_hand_by": "y", "in_hand_at": _ago(1)}
    assert jobs.settle([_said(5, 9, **busy), _said(6, 1)])["in_hand_at"] is None  # said by somebody who has let go
    assert jobs.settle([_said(5, 9, **busy), _said(5, 1)])["in_hand_by"] == "y"
    asleep = {"snoozed_until": _in(3), "snoozed_by": "y", "snoozed_at": _ago(1)}
    assert jobs.settle([_said(5, **asleep), _said(5)])["snoozed_until"] is None  # never hides what one of them showed
    longer = asleep | {"snoozed_until": _in(6)}
    assert jobs.settle([_said(5, **longer), _said(5, **asleep)])["snoozed_until"] == asleep["snoozed_until"]
    settled = jobs.settle([_said(5, 9), _said(6, 1)])
    assert jobs.settle([settled, settled]) == settled  # and stays settled


def test_the_update_gives_a_job_two_people_have_to_one_and_tells_both(client, db, two_tenants):
    """As a database is from before 2.22: the finding with one person, what's coming up with another."""
    alpha, _ = two_tenants
    _seed(db, alpha)
    ana, bo = (role_user(db, name, "second_line", tenants=[alpha]) for name in ("ana", "bo"))
    tenant, (item, found) = store.get_tenant(db, alpha), _lapsing(db, alpha)
    db.execute("DELETE FROM item_state")
    findings.keep(db, found["id"], **_said(ana, 9))
    item_states.keep(db, alpha, item.key, handed_to=bo, handed_by="x", handed_at=_ago(1))
    for _ in range(2):
        precomputed.refresh(db, tenant)
        said = _agree(db, item, found["id"])
        assert (said["handed_to"], said["also_handed"]) == (bo, ana)
    (told,) = [r[0] for r in db.execute("SELECT detail FROM audit_log WHERE action = 'job_joined'")]  # once
    assert "with bo" in told and "with ana" in told
    login(client, "ana")
    page = client.get("/my-work").get_data(as_text=True)
    assert "Nothing is handed to you" in page and "with the other one now" in page and "(bo)" in page
    login(client, "bo")
    assert "ana had been handed it too" in client.get("/my-work").get_data(as_text=True)
    make_user(db, "admin")
    login(client, "admin")
    client.post(f"/findings/{found['id']}/hand", data={"to": str(bo)})  # said again, so there's nothing left to tell
    assert _agree(db, item, found["id"])["also_handed"] is None


def test_a_finding_that_opens_about_something_handed_on_is_theirs(db, two_tenants):
    """A renewal is handed on before it lapses. The night it does, the check finds it, and it isn't up for grabs."""
    alpha, _ = two_tenants
    ana = make_user(db, "ana")
    seed_tenant(db, alpha, subscriptions=[ld.subscription("sub-v", "sku-v", "VISIOCLIENT", ends_in=3)])
    (item,) = [i for i in upcoming.collect(db, [store.get_tenant(db, alpha)]).items if i.ref == "sub-v"]
    assert not _pairs(db, alpha).get("subscriptions_lapsing")
    item_states.keep_item(db, {}, item, handed_to=ana, handed_by="x", handed_at=_ago(1))
    _seed(db, alpha)
    item, found = _lapsing(db, alpha)
    assert _agree(db, item, found["id"])["handed_to"] == ana


def test_a_risk_somebody_accepted_is_off_coming_up_too(client, db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    make_user(db, "admin")
    item, found = _lapsing(db, alpha)
    login(client, "admin")
    client.post(f"/tenants/{alpha}/work/in-hand", data=_form(item))
    admin = db.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
    accepted = {"note": "They're letting it go", "until": _in(20)[:10], "owner": admin}
    client.post(f"/findings/{found['id']}/accept", data=accepted)
    listed = upcoming.collect(db, [store.get_tenant(db, alpha)]).items
    assert item.key not in {i.key for i in listed} and any(i.type == upcoming.RISK for i in listed)
    assert client.get("/today").status_code == 200  # which forgets what was said of a line that has gone
    client.post(f"/findings/{found['id']}/unaccept")
    assert _agree(db, item, found["id"])["handed_to"] is not None
    assert item.key in {i.key for i in upcoming.collect(db, [store.get_tenant(db, alpha)]).items}


# -- Who sees what -----------------------------------------------------------------------------------------


def test_nobody_reads_a_name_at_a_client_or_on_a_report_they_cannot_open(client, db, two_tenants):
    alpha, bravo = two_tenants
    _seed(db, alpha)
    make_user(db, "admin")
    priya = role_user(db, "priya", "second_line", tenants=[alpha])
    role_user(db, "far", "second_line", tenants=[bravo])
    make_user(db, "customer", role="client", tenants=[alpha])
    item, found = _lapsing(db, alpha)
    login(client, "admin")
    client.post(f"/tenants/{alpha}/work/hand", data=_form(item, to=str(priya)))
    page = f"/tenants/{alpha}/data/subscriptions"
    assert "priya" in client.get(page).get_data(as_text=True)
    for path in (page + ".pdf", page + ".xlsx"):
        assert b"priya" not in client.get(path).data
    login(client, "far")
    for path in ("/upcoming", "/today", "/clients", "/renewals", "/my-work", "/my-work/team"):
        text = client.get(path).get_data(as_text=True)
        assert "priya" not in text and "Alpha" not in text, path
    form = _form(item, to=str(priya))
    assert client.post(f"/tenants/{alpha}/work/hand", data=form).status_code == 404
    login(client, "customer")
    for path in (page, f"/tenants/{alpha}/findings", f"/tenants/{alpha}/findings/{found['id']}"):
        assert "priya" not in client.get(path).get_data(as_text=True), path
    for path in ("date", "in-hand"):
        assert client.post(f"/tenants/{alpha}/work/{path}", data=form).status_code == 403


def test_a_job_is_only_stuck_when_its_holder_opens_neither_half(client, db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    make_user(db, "admin")
    ana = role_user(db, "ana", "second_line", tenants=[alpha])
    login(client, "admin")
    client.post(f"/tenants/{alpha}/work/hand", data=_form(_lapsing(db, alpha)[0], to=str(ana)))
    assert "can't open" not in client.get("/my-work/team").get_data(as_text=True)
    db.execute("DELETE FROM user_tenants WHERE user_id = ?", (ana,))
    page = client.get("/my-work/team?person=stuck").get_data(as_text=True)
    assert "open this client any more" in unescape(page)


# -- "Act now" means now -----------------------------------------------------------------------------------


def _window(days, kind=upcoming.SUBSCRIPTION, severity="high", detail="", rush="") -> str:
    return upcoming.Item(None, kind, "x", detail, None, days, severity, rush=rush).window


def test_how_soon_goes_by_the_time_left_and_what_happens():
    assert [_window(n) for n in (-3, 0, 1, 2, 7, 8, 30, 31, 90)] == [
        *["Act now"] * 3,
        *["This week"] * 2,
        *["This month"] * 2,
        *["Later"] * 2,
    ]
    assert _window(None) == "No date"
    assert _window(0, severity="low") == "This month"  # nothing stops
    assert _window(0, upcoming.RISK) == "This week"  # it only counts as a finding again
    assert _window(0, upcoming.MICROSOFT, detail=upcoming.TO_CHECK) == "This week"
    assert _window(80, rush=upcoming.NOW) == "Act now"


@pytest.mark.parametrize(
    "used, status, total, assigned, quota, lapsed",
    [
        (48, "Warning", 5, 5, "This month", "Later"),  # nearly full with nothing to forecast from; still working
        (49.5, "Suspended", 0, 5, "Act now", "Act now"),  # can't send; five people can't use it
        (49.5, "Suspended", 0, 0, "Act now", "Later"),  # nobody uses it, and its data goes in 84 days
    ],
)
def test_only_what_has_stopped_is_for_now(db, two_tenants, used, status, total, assigned, quota, lapsed):
    alpha, _ = two_tenants
    skus = [
        {
            "skuId": "sku-v",
            "skuPartNumber": "VISIOCLIENT",
            "consumedUnits": assigned,
            "prepaidUnits": {"enabled": 0, "warning": total, "suspended": 5},
        }
    ]
    lines = [ld.subscription("sub-v", "sku-v", "VISIOCLIENT", status, ends_in=84)]
    seed_tenant(db, alpha, subscriptions=lines, exchange=_exchange(used), skus=[*SKUS, *skus])
    windows = {i.type: i.window for i in upcoming.collect(db, [store.get_tenant(db, alpha)]).items}
    assert (windows[upcoming.QUOTA], windows[upcoming.SUBSCRIPTION]) == (quota, lapsed)


def test_today_lists_what_is_for_now_and_this_week_and_its_link_opens_exactly_that(client, db, two_tenants):
    alpha, _ = two_tenants
    rows = [ld.subscription(f"s{n}", f"sku{n}", "SPB", ends_in=n) for n in (1, 6, 7, 9, 25, 80)]
    seed_tenant(db, alpha, subscriptions=rows)
    make_user(db, "admin")
    login(client, "admin")
    today = home.today(db, [store.get_tenant(db, alpha)])
    page = client.get("/today").get_data(as_text=True)
    href = unescape(re.search(r'href="(/upcoming[^"]*)">Open in Coming up', page)[1])
    listed = client.get(href.split("#")[0]).get_data(as_text=True)
    assert re.search(rf'title="Rows shown of all rows">{today.due} of \d+<', listed)
    assert {e.word for e in today.entries if e.kind == "due"} <= {"Act now", "This week"}
    assert [i.days for e in today.entries for i in e.deadlines if i.type == upcoming.SUBSCRIPTION] == [1, 6, 7]


def test_links_from_before_the_windows_were_renamed_still_open(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, subscriptions=[ld.subscription("s1", "sku1", "SPB", ends_in=45)])
    make_user(db, "admin")
    login(client, "admin")
    old = client.get("/upcoming?f=coming-up/when:31+to+60+days").get_data(as_text=True)
    assert "Business Premium renews" in old
    assert "Business Premium renews" not in client.get("/upcoming?f=coming-up/when:Now").get_data(as_text=True)


def test_the_emails_use_the_same_words(app, db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    schedule = {"id": 1, "frequency": "weekly", "day_of_week": 0, "day_of_month": 1, "hour": 8, "timezone": "UTC"}
    schedule |= {"message": "", "include_xlsx": 0, "group_id": None, "kind": "digest", "reports": '["upcoming"]'}
    mail = delivery.build_upcoming_email(app, db, schedule, []).email
    assert "This week:" in mail.text and "This week" in mail.html and "days_" not in mail.html
    ledger = delivery.build_ledger_email(app, db, schedule | {"frequency": "weekdays"}, []).email
    assert "This week · Alpha" in ledger.text
