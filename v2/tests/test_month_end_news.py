"""Going through month end: what's new since each client's last report, Next client, and nothing sent that somebody
hasn't seen."""

import json
import re
import time
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import delivery, emergency, findings, month_end, store
from officesentry.issued import IssuedFile, archive
from officesentry.reports import designs
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_email import _smtp_ready, fake_smtp, sends  # noqa: F401 (autouse fixture)
from tests.test_month_end import _admin, _plan, work

NOW = datetime.now(UTC)
PERIOD = f"{NOW:%Y-%m}"
BEFORE = month_end.shift_period(PERIOD, -1)
SENT = f"{BEFORE}-03T09:00:00Z"
LATER = f"{BEFORE}-20T03:00:00Z"
OLD = "2020-01-01T00:00:00Z"

pytestmark = pytest.mark.usefixtures("nothing_unpicked")


def _sent(db, tenant_id, kind="review", period=BEFORE, at=SENT):
    f = IssuedFile(kind, kind, f"{kind}.pdf", "application/pdf", b"%PDF")
    archive(db, tenant_id, [f], period=period, trigger="approval", user="admin", now=at)


def _settled(db, tenant_id):
    """Everything open was there long before the last report, which was sent."""
    db.execute("UPDATE findings SET first_seen = ?, opened_at = NULL WHERE tenant_id = ?", (OLD, tenant_id))
    _sent(db, tenant_id)


@pytest.fixture
def clients(client, db, two_tenants):
    """Two clients on a plan that sends on approval, each with a contact and a report sent last month."""
    for tenant_id in two_tenants:
        seed_tenant(db, tenant_id)
        delivery.add_contact(db, tenant_id, "IT", f"it@{tenant_id}.com")
    _admin(client, db)
    _smtp_ready(db)
    _plan(client, two_tenants)
    for tenant_id in two_tenants:
        _settled(db, tenant_id)
    return two_tenants


def _rows(db):
    tenants = db.execute("SELECT * FROM tenants").fetchall()
    return {r.tenant["id"]: r for r in month_end.queue(db, tenants, PERIOD, whats_new=True)}


def _one(db, tenant_id, rule="admin_mfa"):
    return db.execute(
        "SELECT * FROM findings WHERE tenant_id = ? AND rule_key = ? AND resolved_at IS NULL LIMIT 1", (tenant_id, rule)
    ).fetchone()


def _seen(page: str, name="seen") -> str:
    return re.search(rf'name="{name}" value="([^"]+)"', page)[1]


def test_nothing_new_is_said_and_those_can_be_ticked_together(client, db, clients):
    alpha, bravo = clients
    db.execute("UPDATE findings SET first_seen = ? WHERE id = ?", (LATER, _one(db, bravo)["id"]))
    rows = _rows(db)
    assert rows[alpha].news.nothing and rows[alpha].quiet
    assert not rows[bravo].quiet and rows[bravo].news.items[0].key == "admin_mfa"
    page = client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    assert "Nothing new" in page and "Tick the 1 with nothing new" in page
    same = client.get(f"/reporting/{PERIOD}?show=same").get_data(as_text=True)
    assert f"/reporting/{PERIOD}/{alpha}?show=same" in same and f"/reporting/{PERIOD}/{bravo}" not in same


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ("first_seen = :later", "1 new"),
        ("reopened_at = :later", "1 back again"),
        ("opened_at = :later", "1 back again"),
        ("worse_at = :later", "1 more severe"),
        ("first_seen = :later, check_update = 'opened'", "1 from a new or changed check"),
        ("accepted_at = :old, accepted_until = :later", "1 no longer an accepted risk"),
        ("accepted_at = :later", None),  # accepted since: it's gone from the report
        ("reopened_at = :old", None),
        ("last_seen = :later", None),
    ],
)
def test_what_counts_as_new(db, clients, change, why):
    alpha, _ = clients
    row = _one(db, alpha)
    db.execute(f"UPDATE findings SET {change} WHERE id = :id", {"later": LATER, "old": OLD, "id": row["id"]})
    news = _rows(db)[alpha].news
    assert [i.why for i in news.items] == ([why] if why else [])
    assert news.nothing == (why is None)


def test_a_withdrawn_acceptance_is_news(db, clients):
    alpha, _ = clients
    row = _one(db, alpha)
    db.execute("UPDATE findings SET accepted_at = ?, accepted_by = 'x' WHERE id = ?", (OLD, row["id"]))
    assert _rows(db)[alpha].news.nothing
    findings.unaccept(db, row["id"])
    assert _rows(db)[alpha].news.items[0].reasons == {"ended": 1}


def test_a_finding_that_gets_more_severe_is_dated_by_the_nightly_sync(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    row = _one(db, alpha)
    assert row["worse_at"] is None
    findings.sync(db, store.get_tenant(db, alpha))
    assert _one(db, alpha)["worse_at"] is None  # the same severity
    db.execute("UPDATE findings SET severity = 'low' WHERE id = ?", (row["id"],))
    findings.sync(db, store.get_tenant(db, alpha))
    after = db.execute("SELECT * FROM findings WHERE id = ?", (row["id"],)).fetchone()
    assert after["severity"] == row["severity"] and after["worse_at"]


def test_without_an_earlier_report_a_client_never_counts_as_nothing_new(client, db, clients):
    alpha, _ = clients
    db.execute("DELETE FROM issued_reports WHERE tenant_id = ?", (alpha,))
    row = _rows(db)[alpha]
    assert not row.news.compared and not row.quiet
    assert "No earlier report to compare with" in client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    page = client.get(f"/reporting/{PERIOD}/{alpha}/evidence").get_data(as_text=True)
    assert "no earlier report to compare with" in page
    assert 'id="same"' not in page and 'id="check-admin_mfa"' in page


def test_a_first_report_is_named_and_cant_be_ticked(client, db, clients):
    alpha, bravo = clients
    db.execute("DELETE FROM first_reports WHERE tenant_id = ?", (alpha,))
    db.execute("DELETE FROM issued_reports WHERE tenant_id = ?", (alpha,))
    page = client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    assert "First report" in page and f'value="{alpha}" form="bulk"' not in page
    assert f'value="{bravo}" form="bulk"' in page and not _rows(db)[alpha].quiet


def test_another_report_sent_since_doesnt_hide_what_is_new(db, clients):
    """A weekly list of licences shows the client no findings, so it isn't what the review compares with."""
    alpha, _ = clients
    db.execute("UPDATE findings SET first_seen = ? WHERE id = ?", (LATER, _one(db, alpha)["id"]))
    _sent(db, alpha, kind="data:licences", period="2020-W01", at=f"{BEFORE}-25T08:00:00Z")
    assert month_end.last_report(db, alpha, PERIOD) == SENT
    assert not _rows(db)[alpha].quiet
    # The plan's own reports do count.
    db.execute("""UPDATE report_plans SET reports = '["data:licences"]'""")
    assert month_end.last_report(db, alpha, PERIOD) == f"{BEFORE}-25T08:00:00Z"


def test_what_was_left_out_last_month_and_is_back_is_said(client, db, clients):
    alpha, _ = clients
    for item in ("check:admin_mfa", "part:licences"):
        month_end.leave_out(db, alpha, BEFORE, item, "admin")
    news = _rows(db)[alpha].news
    assert [i.why for i in news.items] == ["left out of the last report"] and news.returned == ["Licences"]
    page = client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    assert "was left out of the last report and is in this one" in page
    for item in ("check:admin_mfa", "part:licences"):
        month_end.leave_out(db, alpha, PERIOD, item, "admin")
    assert _rows(db)[alpha].news.nothing


def test_a_key_figure_that_moved_the_wrong_way_is_news(db, clients):
    from officesentry import month_end_news

    def kpi(before, now, better="up", unit="%"):
        return ["Users with MFA", unit, better, now, [[SENT[:10], before], [LATER[:10], now]]]

    def lines(*figures):
        return month_end_news.since_last_report(db, clients[0], SENT, NOW, found={}, figures=figures).lines

    assert lines(kpi(90.0, 80.0)) == ["Users with MFA went from 90% to 80%"]
    assert lines(kpi(90.0, 89.0), kpi(80.0, 90.0), kpi(9.0, 4.0, "none", "")) == []
    assert lines(kpi(3.0, 4.0, "down", "")) == ["Users with MFA went from 3 to 4"]
    assert lines(["X", "", "down", None, [[SENT[:10], 3.0]]], ["X", "", "down", 9.0, [[LATER[:10], 9.0]]]) == []


def test_a_review_opens_with_what_is_new_and_folds_the_rest(client, db, clients):
    alpha, _ = clients
    row = _one(db, alpha)
    db.execute("UPDATE findings SET first_seen = ? WHERE id = ?", (LATER, row["id"]))
    page = client.get(f"/reporting/{PERIOD}/{alpha}/evidence").get_data(as_text=True)
    new, commentary = page.index('id="check-admin_mfa"'), page.index('id="commentary"')
    fold = page.index('id="same"')
    assert new < fold < commentary and "New or worse since the last report" in page
    assert page.count('id="check-') == len(set(re.findall(r'id="check-([a-z0-9_]+)"', page)))  # each check once
    evidence = page[new:fold]
    assert evidence.index('<span class="pill warn">New</span>') < evidence.index(row["subject"])


def test_next_client_goes_through_the_list_in_order(client, db, clients, connection_id):
    alpha, bravo = clients
    names = {alpha: "Alpha Ltd", bravo: "Bravo Inc"}
    for n in range(8):
        t = store.create_tenant(db, f"Client {n}", f"c{n}.onmicrosoft.com", connection_id)
        delivery.add_contact(db, t, "IT", f"it@c{n}.com")
        names[t] = f"Client {n}"
    db.execute("DELETE FROM report_plans")
    db.execute("DELETE FROM report_plan_tenants")
    db.execute("INSERT OR IGNORE INTO first_reports (tenant_id, source) SELECT id, 'before' FROM tenants")
    _plan(client, list(names))
    listed = client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    order = [int(i) for i in re.findall(rf'class="strong" href="/reporting/{PERIOD}/(\d+)"', listed)]
    assert len(order) == 10
    here, walked = order[0], []
    for _ in range(10):  # ten in a row, starting each, without going back to the list
        walked.append(here)
        client.post(f"/reporting/{PERIOD}/{here}/commentary", data={"commentary": "Looked at"})
        page = client.get(f"/reporting/{PERIOD}/{here}").get_data(as_text=True)
        here = int(re.search(rf'class="btn" href="/reporting/{PERIOD}/(\d+)"[^>]*>Next client', page)[1])
    assert walked == order and here == order[0]  # and round again for any passed over


def test_next_client_keeps_to_the_filter_and_stops_at_the_end(client, db, clients):
    alpha, bravo = clients
    month_end.update_review(db, alpha, PERIOD, "admin", reviewer="admin")
    page = client.get(f"/reporting/{PERIOD}/{alpha}?show=mine").get_data(as_text=True)
    assert "Next client" not in page and "No more clients to review under" in page
    where = client.post(f"/reporting/{PERIOD}/{alpha}/commentary", data={"commentary": "x", "show": "mine"})
    assert where.headers["Location"].endswith(f"/reporting/{PERIOD}/{alpha}/evidence?show=mine#commentary")
    assert f"/reporting/{PERIOD}/{bravo}" in client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    month_end.update_review(db, bravo, PERIOD, "admin", state="sent")
    assert "Next client" not in client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)


def test_next_client_never_names_a_client_somebody_cant_see(client, db, clients):
    alpha, bravo = clients
    make_user(db, "limited", role="analyst", tenants=[alpha])
    client.post("/logout")
    login(client, "limited")
    page = client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    assert "Bravo" not in page and "Next client" not in page and "Alpha Ltd" in page


def _new_finding(db, tenant_id):
    ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, 'admin_mfa', 'late', 'critical', 'late@x.com', 'No MFA', ?, ?)",
        (tenant_id, ts, ts),
    )


def test_nothing_goes_if_something_came_in_after_the_page_was_opened(client, db, clients):
    alpha, bravo = clients
    listed = client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    review = client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    _new_finding(db, alpha)
    form = {"tenants": [str(alpha), str(bravo)]} | {f"seen-{t}": _seen(listed, f"seen-{t}") for t in clients}
    page = client.post(f"/reporting/{PERIOD}/approve", data=form, follow_redirects=True).get_data(as_text=True)
    assert "Not sent, because something changed after you opened the list: Alpha Ltd." in page
    url = f"/reporting/{PERIOD}/{alpha}/approve"
    page = client.post(url, data={"seen": _seen(review)}, follow_redirects=True).get_data(as_text=True)
    assert "Nothing was sent: something changed after you opened this page" in page
    work(client)
    assert month_end.state_of(db, alpha, PERIOD) == "draft" and month_end.state_of(db, bravo, PERIOD) == "sent"
    assert len(sends()) == 1
    # The page it came back to shows the new finding, and approves.
    client.post(url, data={"seen": _seen(page)})
    work(client)
    assert month_end.state_of(db, alpha, PERIOD) == "sent" and len(sends()) == 2


@pytest.mark.parametrize("what", ["finding", "wording", "contact", "address", "commentary", "emergency", "plan"])
def test_the_worker_stops_if_it_changed_while_the_approval_waited(client, db, clients, what):
    alpha, _ = clients
    page = client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    client.post(f"/reporting/{PERIOD}/{alpha}/approve", data={"seen": _seen(page)})
    if what == "finding":
        _new_finding(db, alpha)
    elif what == "wording":
        db.execute("UPDATE findings SET detail = 'Something else' WHERE id = ?", (_one(db, alpha)["id"],))
    elif what == "address":
        db.execute("UPDATE contacts SET email = 'someone@elsewhere.com' WHERE tenant_id = ?", (alpha,))
    elif what == "contact":
        month_end.contact_added(db, alpha, delivery.add_contact(db, alpha, "New", "new@elsewhere.com"))
    elif what == "commentary":
        month_end.update_review(db, alpha, PERIOD, "colleague", commentary="Half a sente")
    elif what == "emergency":
        emergency.confirm(db, alpha, "u-1", "colleague")
    else:
        db.execute("UPDATE report_plans SET message = 'Something else'")
    work(client)
    assert sends() == [] and month_end.state_of(db, alpha, PERIOD) in ("draft", "in_review")
    assert not db.execute("SELECT 1 FROM issued_reports WHERE period = ?", (PERIOD,)).fetchone()
    assert "so nothing was sent" in client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)


def test_a_page_that_doesnt_say_what_it_showed_sends_nothing(client, db, clients):
    """One opened before an update."""
    alpha, _ = clients
    page = client.post(f"/reporting/{PERIOD}/{alpha}/approve", follow_redirects=True).get_data(as_text=True)
    assert "Nothing was sent: this page was opened before an update" in page
    page = client.post(f"/reporting/{PERIOD}/approve", data={"tenants": [str(alpha)]}, follow_redirects=True)
    assert "Not sent, because something changed" in page.get_data(as_text=True)
    work(client)
    assert sends() == [] and month_end.state_of(db, alpha, PERIOD) == "draft"


def test_a_custom_report_changed_since_is_a_change(client, db, clients):
    alpha, _ = clients
    tenant, design = store.get_tenant(db, alpha), designs.create(db, "Ours", "admin")
    db.execute("UPDATE report_plans SET reports = ?", (json.dumps([designs.key_of(design)]),))
    seen = month_end.looked_at(db, tenant, PERIOD)
    assert not month_end.changed_since_seen(db, tenant, PERIOD, seen)
    db.execute("UPDATE report_designs SET name = 'Theirs' WHERE id = ?", (design,))
    assert month_end.changed_since_seen(db, tenant, PERIOD, seen)


def test_leaving_something_out_on_the_page_doesnt_stop_its_own_approval(client, db, clients):
    alpha, _ = clients
    seen = _seen(client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True))
    answer = client.post(
        f"/reporting/{PERIOD}/{alpha}/leave-out",
        data={"op": "out", "item": "check:admin_mfa"},
        headers={"Accept": "application/json"},
    ).get_json()
    first, second = seen.split(".")
    assert second == answer["was"] != answer["now"]
    tenant = store.get_tenant(db, alpha)
    assert month_end.changed_since_seen(db, tenant, PERIOD, seen)
    assert not month_end.changed_since_seen(db, tenant, PERIOD, f"{first}.{answer['now']}")


def test_what_arrives_while_the_files_are_built_is_news_next_month(client, db, clients, monkeypatch):
    """The report is dated from before it was built, so nothing falls between two of them. Only an approval that was
    queued before an update gets this far: any other stops, since its page didn't show what arrived."""
    alpha, _ = clients
    render = month_end.render_files

    def slow(app, conn, tenant, *args, **kwargs):
        files = render(app, conn, tenant, *args, **kwargs)
        _new_finding(conn, alpha)
        time.sleep(1.1)
        return files

    monkeypatch.setattr(month_end, "render_files", slow)
    month_end.queue_approval(db, store.get_tenant(db, alpha), PERIOD, "admin")
    work(client)
    assert month_end.state_of(db, alpha, PERIOD) == "sent"
    tenant, now = store.get_tenant(db, alpha), datetime.now(UTC)
    news = month_end.news_for(db, tenant, month_end.ReviewFacts(None, None, 0), month_end.shift_period(PERIOD, 1), now)
    assert [i.text for i in news.items] == ["late@x.com: No MFA"]


def test_a_long_gap_compares_with_the_last_one_sent(db, clients):
    alpha, _ = clients
    older = (NOW - timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE issued_reports SET issued_at = ?, period = ? WHERE tenant_id = ?", (older, older[:7], alpha))
    db.execute("UPDATE findings SET first_seen = ? WHERE id = ?", (LATER, _one(db, alpha)["id"]))
    assert _rows(db)[alpha].news.since == older and not _rows(db)[alpha].quiet
