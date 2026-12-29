"""Coming up: renewals, expiring credentials, mailbox quotas, DMARC and accepted risks, on the page and by email."""

import copy
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook

from officesentry import deadlines, delivery, dnscheck, lifecycle, store, upcoming
from officesentry.db import utcnow
from officesentry.findings import said
from officesentry.licences import lapsing_severity
from officesentry.reports import data_reports, precomputed, views
from officesentry.snapshot import TenantSnapshot
from tests import azuredata as az
from tests import graphdata as gd
from tests import groupdata as grp
from tests import licencedata as ld
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_email import _configure, fake_smtp, sends  # noqa: F401  (fake_smtp: autouse, nothing is sent)

GB = 1024**3
ISO = "%Y-%m-%dT%H:%M:%SZ"


def _in(days: float) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).strftime(ISO)


def _exchange(used_gb: float = 48):
    """Ann's mailbox at ``used_gb`` of a 49.5 GB send limit; the shared mailbox has no limit."""
    data = copy.deepcopy(gd.EXCHANGE)
    ann, info = data["Get-Mailbox"]
    ann["ProhibitSendQuota"] = "49.5 GB (53,150,220,288 bytes)"
    info["ProhibitSendQuota"] = "Unlimited"
    data["Get-MailboxStatistics"] = {
        "g-u1": [{"TotalItemSize": f"{used_gb} GB ({int(used_gb * GB):,} bytes)", "ItemCount": 9000}],
        "g-u7": [{"TotalItemSize": "1 GB (1,073,741,824 bytes)", "ItemCount": 13}],
    }
    return data


def _apps() -> list[dict]:
    """Dated when the test reads them (a run may pass midnight UTC after this module loads)."""
    return [
        {
            "id": "app1",
            "appId": "a1",
            "displayName": "Payroll sync",
            "createdDateTime": "2024-01-01T00:00:00Z",
            "passwordCredentials": [{"displayName": "prod", "endDateTime": _in(10)}],
            "keyCredentials": [],
        },
        {
            "id": "app2",
            "appId": "a2",
            "displayName": "Backup agent",
            "createdDateTime": "2024-01-01T00:00:00Z",
            "passwordCredentials": [],
            "keyCredentials": [{"displayName": "cert", "endDateTime": _in(45)}],
        },
        {
            "id": "app3",
            "appId": "a3",
            "displayName": "Old connector",
            "createdDateTime": "2023-01-01T00:00:00Z",
            "passwordCredentials": [{"displayName": "s1", "endDateTime": _in(-5)}],
            "keyCredentials": [],
        },
        {
            "id": "app4",
            "appId": "a4",
            "displayName": "Rotated app",
            "createdDateTime": "2024-01-01T00:00:00Z",
            "passwordCredentials": [
                {"displayName": "old", "endDateTime": _in(20)},
                {"displayName": "new", "endDateTime": _in(700)},
            ],
            "keyCredentials": [],
        },
        {
            "id": "app5",
            "appId": "a5",
            "displayName": "Long gone",
            "createdDateTime": "2020-01-01T00:00:00Z",
            "passwordCredentials": [{"displayName": "s1", "endDateTime": "2021-01-01T00:00:00Z"}],
            "keyCredentials": [],
        },
    ]


@pytest.fixture
def tenant(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(gd, "APPLICATIONS", _apps())
    seed_tenant(db, alpha, skus=ld.SKUS, subscriptions=ld.TENANT_SUBSCRIPTIONS, exchange=_exchange())
    return store.get_tenant(db, alpha)


def _items(db, tenants, **kw) -> dict[str, upcoming.Item]:
    up = upcoming.collect(db, tenants, **kw)
    assert not up.without
    return {i.title: i for i in up.items}


def test_subscriptions_trials_and_lapsing(db, tenant):
    items = _items(db, [tenant])
    trial = items["Microsoft 365 Copilot trial ends"]
    assert (trial.type, trial.window, trial.severity, trial.days) == ("Trial", "This month", "high", 12)
    assert "2 people use it" in trial.detail and "Buy it before then" in trial.detail
    visio = items["Visio Plan 2 (grace period)"]
    assert (visio.window, visio.severity, visio.lapsing) == ("This month", "high", True)  # everyone can still use it
    exo = items["Exchange Online (Plan 1) (suspended)"]
    assert exo.window == "Act now" and exo.days == 70  # nobody it's assigned to can use it, whatever its date
    # Business Premium renews in 300 days and Flow is free, so neither is listed.
    assert not any("Business Premium" in t or "FLOW" in t or "Power Automate" in t for t in items)


def test_app_secrets_and_certificates(db, tenant):
    items = _items(db, [tenant])
    secret = items["Payroll sync: “prod” secret"]
    assert (secret.type, secret.window, secret.severity) == ("App secret", "This month", "high")
    cert = items["Backup agent: “cert” certificate"]
    assert (cert.type, cert.window, cert.severity) == ("App certificate", "Later", "medium")
    expired = items["Old connector: “s1” secret"]
    assert (expired.window, expired.severity, expired.when) == ("Act now", "high", "5 days ago")
    rotated = items["Rotated app: “old” secret"]
    assert rotated.severity == "low" and "probably been replaced" in rotated.detail
    assert not any(t.startswith("Long gone") for t in items)  # expired years ago: the Apps report has it


def test_teams_and_groups_expiring(db, two_tenants):
    alpha, _ = two_tenants
    expiry = {"g4": 20, "g2": 50, "g1": 200, "g3": -2}
    groups = [{**g, "expirationDateTime": _in(expiry[g["id"]])} if g["id"] in expiry else g for g in grp.GROUPS]
    seed_tenant(db, alpha, groups=groups)
    items = _items(db, [store.get_tenant(db, alpha)])
    board = items["Board expires"]
    assert (board.type, board.window, board.severity, board.days) == (
        "Team or group expiry",
        "This month",
        "medium",
        20,
    )
    assert (
        board.detail
        == "Team with 2 members. Ann can renew it; otherwise it's deleted, and can be restored for 30 days."
    )
    assert board.href.endswith("/data/group-structure")
    phoenix = items["Project Phoenix expires"]
    assert (phoenix.window, phoenix.severity) == ("Later", "medium")  # its only owner is blocked
    assert phoenix.detail.startswith("Team with 3 members. No owner can sign in to renew it;")
    marketing = items["Marketing expires"]
    assert (marketing.window, marketing.severity) == ("Act now", "high")  # no owner, past its date
    assert "Sales expires" not in items  # 200 days away


def test_mailbox_nearly_full_now(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, exchange=_exchange())  # the default licences include Exchange Online
    items = _items(db, [store.get_tenant(db, alpha)])
    ann = items["ann@x.com is nearly full"]
    assert (ann.type, ann.window, ann.due) == ("Mailbox quota", "This month", None)  # no history to forecast from
    assert "48.0 GB of 49.5 GB (97%)" in ann.detail
    assert not any(t.startswith("info@x.com") for t in items)  # no limit


def _older_sizes(db, tenant_id: int, days_ago: int, sizes: dict[str, int]) -> None:
    """A mailbox size collection from ``days_ago`` days back, for the growth forecast."""
    run = store.enqueue_run(db, tenant_id, "mailbox_usage")
    finished = (datetime.now(UTC) - timedelta(days=days_ago)).strftime(ISO)
    db.execute(
        "UPDATE runs SET status = 'succeeded', started_at = ?, finished_at = ? WHERE id = ?", (finished, finished, run)
    )
    store.add_objects(db, run, "mailbox_size", [(k, {"totalBytes": v}) for k, v in sizes.items()])


def test_mailbox_growth_forecast(db, two_tenants):
    alpha, bravo = two_tenants
    _older_sizes(db, alpha, 30, {"u1": 30 * GB})  # 10 GB in 30 days; 9.5 GB left: full in about 28 days
    seed_tenant(db, alpha, exchange=_exchange(used_gb=40))
    seed_tenant(db, bravo, exchange=_exchange(used_gb=40))
    assert "ann@x.com fills up" not in _items(db, [store.get_tenant(db, bravo)])  # 81%, no history: nothing yet
    ann = _items(db, [store.get_tenant(db, alpha)])["ann@x.com fills up"]
    assert (ann.window, ann.severity) == ("This month", "medium") and 27 <= ann.days <= 29
    assert "growing about 10.0 GB a month" in ann.detail


def test_dmarc_monitor_only(db, tenant):
    items = _items(db, [tenant])
    dmarc = items["x.com DMARC is p=none"]
    assert (dmarc.window, dmarc.due) == ("No date", None)
    assert "Monitor-only since" in dmarc.detail and "p=quarantine" in dmarc.detail
    # Accepting the DMARC finding as it is takes the domain off the list.
    db.execute(
        "UPDATE findings SET accepted_at = ?, accepted_by = 'jack' WHERE tenant_id = ?"
        " AND rule_key = 'dmarc_policy' AND object_id = 'x.com:DMARC'",
        (utcnow(), tenant["id"]),
    )
    assert "x.com DMARC is p=none" not in _items(db, [tenant])


def _older_domain(db, tenant_id: int, days_ago: int, **health) -> None:
    run = store.enqueue_run(db, tenant_id, "domain_health")
    finished = (datetime.now(UTC) - timedelta(days=days_ago)).strftime(ISO)
    db.execute(
        "UPDATE runs SET status = 'succeeded', started_at = ?, finished_at = ? WHERE id = ?", (finished, finished, run)
    )
    health = dnscheck.DomainHealth("x.com", mx=["mx.x.com"], **health).to_dict()
    store.add_objects(db, run, "domain", [("x.com", health)])


def test_dmarc_monitor_only_counts_from_when_the_policy_was_set(db, tenant):
    """Not from when the finding opened: a domain without a DMARC record at first has an older finding."""
    detail = lambda: _items(db, [tenant])["x.com DMARC is p=none"].detail  # noqa: E731
    today = f"{datetime.now(UTC):%-d %b %Y}"
    assert f"Monitor-only since at least {today}" in detail()  # it was the first time it was looked at
    db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector = 'domain_health'", (tenant["id"],))
    _older_domain(db, tenant["id"], 60)
    _older_domain(db, tenant["id"], 20, dmarc="v=DMARC1; p=none", dmarc_policy="none")
    _older_domain(db, tenant["id"], 10, failed=["DMARC"])
    _older_domain(db, tenant["id"], 1, dmarc="v=DMARC1; p=none", dmarc_policy="none")
    db.execute(
        "UPDATE findings SET first_seen = ? WHERE tenant_id = ? AND object_id = 'x.com:DMARC'",
        ((datetime.now(UTC) - timedelta(days=60)).strftime(ISO), tenant["id"]),
    )
    db.execute("DELETE FROM summary_cache")  # the past was rewritten here, which no collection does
    since = datetime.now(UTC) - timedelta(days=20)
    assert f"Monitor-only since {since:%-d %b %Y} (20 days)" in detail()


def test_dmarc_history_is_read_by_the_worker_not_each_visit(db, tenant, monkeypatch):
    """Today, Coming up and Clients all list these: with a year of history, reading it took most of their time."""
    before = _items(db, [tenant])["x.com DMARC is p=none"]
    monkeypatch.setattr(upcoming.state_history, "object_copies", lambda *a: pytest.fail("read the history"))
    assert _items(db, [tenant])["x.com DMARC is p=none"] == before


def test_what_microsoft_switches_off(db, two_tenants):
    """The same changes as the Microsoft deadlines report, on the same dates, but for the codes, which have a line of
    their own, and those too far off or long past."""
    seed_tenant(db, two_tenants[0])
    tenant = store.get_tenant(db, two_tenants[0])
    seen = set()
    for day in (datetime(2027, 1, 10, tzinfo=UTC), datetime(2027, 4, 20, tzinfo=UTC)):
        found = deadlines.check(TenantSnapshot(db, tenant), day)
        ends = {r.deadline.title: r for r in found if -30 <= (r.deadline.when - day.date()).days <= 90}
        listed = {i.title: i for i in upcoming.collect(db, [tenant], day).items if i.type == upcoming.MICROSOFT}
        here = {k for k, r in ends.items() if r.state in ("affected", "check") and not k.startswith("Text and voice")}
        assert listed.keys() == here
        seen |= here
        for title, item in listed.items():
            assert item.due == ends[title].deadline.when and ends[title].match.summary in item.detail
            assert ("Check this one" in item.detail) == (ends[title].state == "check")
            assert item.href == f"/tenants/{tenant['id']}/data/microsoft-deadlines"
    assert seen


def test_a_change_that_could_not_be_checked_is_not_listed_and_is_said_to_be(client, db, two_tenants):
    now = datetime(2027, 1, 10, tzinfo=UTC)
    t = store.get_tenant(db, two_tenants[0])
    assert {r.state for r in deadlines.check(TenantSnapshot(db, t), now)} == {"unknown"}
    assert not upcoming.collect(db, [t], now).items
    make_user(db, "admin")
    login(client, "admin")
    assert "Microsoft deadlines report says which couldn't be checked" in client.get("/upcoming").text


def test_what_azure_retires_goes_when_azure_is_switched_off(db, two_tenants):
    tenant_id = two_tenants[0]
    az.switched_on(db, tenant_id)
    soon = (datetime.now(UTC) + timedelta(days=20)).strftime("%Y-%m-%d")
    lb = az.rid("Microsoft.Network/loadBalancers", "lb")
    az.collect(db, tenant_id, az.estate().put(advice=[az.retiring("a5", lb, "Basic Load Balancer", soon)]))
    tenants = [store.get_tenant(db, tenant_id)]
    (item,) = [i for i in upcoming.collect(db, tenants).items if i.type == upcoming.MICROSOFT]
    assert (item.title, item.severity) == ("Basic Load Balancer in Azure", "high")
    db.execute("UPDATE azure_access SET off_at = ? WHERE tenant_id = ?", (az.ago(0), tenant_id))
    assert not [i for i in upcoming.collect(db, tenants).items if i.type == upcoming.MICROSOFT]  # the same day


def test_accepted_risks_due_for_review(db, tenant):
    f = db.execute(
        "SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL"
        " AND rule_key != 'dmarc_policy' ORDER BY id LIMIT 2",
        (tenant["id"],),
    ).fetchall()
    db.execute(
        "UPDATE findings SET accepted_at = ?, accepted_by = 'jack', accepted_until = ? WHERE id = ?",
        (utcnow(), _in(20), f[0]["id"]),
    )
    db.execute(
        "UPDATE findings SET accepted_at = ?, accepted_by = 'jack', accepted_until = ? WHERE id = ?",
        (utcnow(), _in(200), f[1]["id"]),
    )  # too far off
    risks = [i for i in _items(db, [tenant]).values() if i.type == "Accepted risk"]
    assert len(risks) == 1
    risk = risks[0]
    assert (risk.window, risk.severity, risk.days) == ("This month", "medium", 20)
    assert risk.title.startswith(said(f[0]["rule_key"], f[0]["subject"], None) + " (check: ")
    assert "Accepted by your IT provider." in risk.detail
    assert f[0]["detail"] and f[0]["detail"] not in risk.title + risk.detail  # for who opens findings


def test_our_own_certificates(db, tenant, connection_id):
    db.execute("UPDATE app_connections SET not_after = ? WHERE id = ?", (_in(20), connection_id))
    assert not any(i.type == "Office Sentry certificate" for i in _items(db, [tenant]).values())
    ours = _items(db, [tenant], ours=True)["The Test app certificate"]
    assert (ours.tenant, ours.window, ours.severity, ours.days) == (None, "This month", "high", 20)
    assert "Collection from every client stops" in ours.detail
    assert ours.href == f"/admin/connections#conn-{connection_id}"


def test_soonest_first_and_paused_tenants_left_out(db, tenant):
    up = upcoming.collect(db, [tenant])
    windows = [i.window for i in up.items]
    assert windows == sorted(windows, key=upcoming.WINDOWS.index)
    assert up.soonest.window == "Act now"
    dated = [i.due for i in up.in_window("This month")]
    assert dated == sorted(dated)
    lifecycle.pause(db, tenant, "jack")
    paused = upcoming.collect(db, [store.get_tenant(db, tenant["id"])])
    assert paused.items == [] and paused.tenants == 0


def test_odd_data_and_a_failing_part(db, tenant, monkeypatch):
    run = store.latest_run(db, tenant["id"], "app_consents")["id"]
    db.execute("DELETE FROM objects WHERE run_id = ? AND kind = 'application'", (run,))
    store.add_objects(
        db,
        run,
        "application",
        [
            (
                "x1",
                {
                    "displayName": None,
                    "credentials": [
                        {"type": "secret", "endDateTime": "not-a-date"},
                        {"type": "secret", "endDateTime": None},
                        "junk",
                    ],
                },
            ),
            ("x2", {"displayName": "No creds", "credentials": None}),
            ("x3", {"credentials": "0001-01-01T00:00:00Z"}),
        ],
    )
    up = upcoming.collect(db, [tenant], datetime.now(UTC))
    assert not up.without and not any(i.type == "App secret" for i in up.items)
    assert any(i.type == "Trial" for i in up.items)

    def boom(*a):
        raise ValueError("bad data")

    monkeypatch.setattr(upcoming, "_mailboxes", boom)
    db.execute("DELETE FROM summary_cache WHERE kind = ?", (upcoming.KIND,))
    up = upcoming.collect(db, [tenant])
    assert [part for _, part in up.without] == ["Mailbox quotas"]  # left out for this tenant, the rest still there
    assert any(i.type == "Trial" for i in up.items)
    assert "Mailbox quotas couldn't be read" in upcoming.report(up).notes[0]
    # What's kept for the pages is only ever a whole client: with a part missing, the next page tries again.
    assert not db.execute("SELECT 1 FROM summary_cache WHERE kind = ?", (upcoming.KIND,)).fetchone()


def test_the_pages_read_what_the_worker_stored(db, tenant, monkeypatch):
    live = upcoming.collect(db, [tenant], datetime.now(UTC)).items
    assert {i.type for i in live} >= {"Trial", "App secret"}
    precomputed.refresh(db, tenant)
    with monkeypatch.context() as mp:
        mp.setattr(upcoming, "COLLECTED", [("Never built", None)])
        assert upcoming.collect(db, [tenant]).items == live
        renamed = {**dict(tenant), "name": "Renamed Ltd"}
        assert {i.tenant_name for i in upcoming.collect(db, [renamed]).items} == {"Renamed Ltd"}
    # Accepting a risk shows at once, and a new collection is read again.
    db.execute(
        "UPDATE findings SET accepted_at = ?, accepted_by = 'jack', accepted_until = ? WHERE id = (SELECT MIN(id)"
        " FROM findings WHERE tenant_id = ? AND resolved_at IS NULL)",
        (utcnow(), _in(20), tenant["id"]),
    )
    assert any(i.type == "Accepted risk" for i in upcoming.collect(db, [tenant]).items)
    db.execute("UPDATE runs SET finished_at = ? WHERE collector = 'tenant_profile'", (_in(0.001),))
    db.execute("DELETE FROM objects WHERE kind = 'company_subscription'")
    assert not any(i.type == "Trial" for i in upcoming.collect(db, [tenant]).items)


# -- The page -------------------------------------------------------------------------------------


def test_page_leads_with_the_answer_and_links_rows(client, db, tenant, connection_id):
    db.execute("UPDATE app_connections SET not_after = ? WHERE id = ?", (_in(40), connection_id))
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/upcoming").get_data(as_text=True)
    assert "items to act on now." in page  # the answer first
    periods = page.split('aria-label="What to show"')[1].split("</nav>")[0]
    # Only those with something in them.
    assert all(w in periods for w in ("Act now", "This month", "Later")) and "This week" not in periods
    assert "Copilot trial ends" in page and "Payroll sync" in page and "The Test app certificate" in page
    assert f'href="/tenants/{tenant["id"]}/data/subscriptions"' in page
    # A tile opens its rows: the table filtered to that window.
    filtered = client.get("/upcoming?f=coming-up/when:Next+30+days").get_data(as_text=True)
    assert "Copilot trial ends" in filtered and "Backup agent" not in filtered
    for ext in ("xlsx", "csv"):
        assert client.get(f"/upcoming.{ext}").status_code == 200
    book = load_workbook(BytesIO(client.get("/upcoming.xlsx").data))
    assert "Coming up" in book.sheetnames
    csv = client.get("/upcoming.csv?f=coming-up/type:Trial").get_data(as_text=True)
    assert "Copilot" in csv and "Payroll" not in csv
    assert client.get("/upcoming.pdf").status_code == 200


def test_the_page_leads_with_something_that_has_no_date_of_its_own(client, db, two_tenants, monkeypatch):
    """A mailbox nearly full whose growth isn't known yet, and nothing to act on now: no day to name."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha, exchange=_exchange())
    item = _items(db, [store.get_tenant(db, alpha)])["ann@x.com is nearly full"]
    monkeypatch.setattr(upcoming, "collect", lambda *a, **k: upcoming.Upcoming([item], datetime.now(UTC), 2))
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/upcoming")
    assert page.status_code == 200 and "Next up this month." in page.get_data(as_text=True)
    # And the weekly email, which leads the same way.
    _configure(client)
    team = delivery.add_contact(db, None, "Me", "me@msp.com")
    form = {"frequency": "weekly", "day_of_week": "0", "day_of_month": "1", "hour": "8", "contacts": [str(team)]}
    client.post("/emails/coming-up/new", data=form)
    schedule = db.execute("SELECT id FROM email_schedules WHERE kind = 'digest'").fetchone()["id"]
    assert "Next up this month." in client.get(f"/schedules/{schedule}/preview/body").get_data(as_text=True)


def test_analyst_sees_only_granted_tenants_and_not_our_certificates(
    client, db, two_tenants, monkeypatch, connection_id
):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    db.execute("UPDATE app_connections SET not_after = ? WHERE id = ?", (_in(40), connection_id))
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    login(client, "analyst")
    page = client.get("/upcoming").get_data(as_text=True)
    assert "Alpha Ltd" in page and "Bravo Inc" not in page and "certificate expires" not in page
    assert "The Test app certificate" not in page
    assert b"Bravo" not in client.get("/upcoming.csv").data
    make_user(db, "client", role="client", tenants=[alpha])
    client.post("/logout")
    login(client, "client")
    assert client.get("/upcoming").status_code == 403


def test_empty_state(client, db):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/upcoming").get_data(as_text=True)
    assert "No clients yet" in page  # an admin can add one; anyone else sees "No clients to show"


# -- The weekly email -----------------------------------------------------------------------------


def test_weekly_email_to_the_team(client, db, tenant, app, cfg, vault):
    make_user(db, "admin")
    login(client, "admin")
    _configure(client)
    team = delivery.add_contact(db, None, "Me", "me@msp.com")
    outsider = delivery.add_contact(db, tenant["id"], "Client", "it@client.com")
    assert client.get("/emails/coming-up/new").status_code == 200
    resp = client.post(
        "/emails/coming-up/new",
        data={
            "frequency": "weekly",
            "day_of_week": "0",
            "day_of_month": "1",
            "hour": "8",
            "include_xlsx": "1",
            "contacts": [str(team), str(outsider)],
        },
    )
    assert resp.status_code == 302
    s = db.execute("SELECT * FROM email_schedules WHERE kind = 'digest'").fetchone()
    assert json.loads(s["reports"]) == ["upcoming"] and delivery.is_upcoming(s)
    assert [c["email"] for c in delivery.recipients(db, "schedule", s["id"])] == ["me@msp.com"]
    overview = client.get("/emails").get_data(as_text=True)
    assert "Coming up" in overview and "Set up the weekly email" not in overview
    assert client.get(f"/schedules/{s['id']}/preview").status_code == 200
    assert "Copilot trial ends" in client.get(f"/schedules/{s['id']}/preview/body").get_data(as_text=True)

    client.post(f"/schedules/{s['id']}/send", data={"from": "preview"})
    ((_, _, msg, to_addrs),) = sends()
    assert to_addrs == ["me@msp.com"]
    assert msg["Subject"].startswith("Coming up: ") and " to act on now" in msg["Subject"]
    html = msg.get_body(("html",)).get_content()
    assert "Act now" in html and "Copilot trial ends" in html and "Alpha Ltd" in html
    assert f"/tenants/{tenant['id']}/data/subscriptions" in html
    text = msg.get_body(("plain",)).get_content()
    assert "This month:" in text and "Copilot trial ends" in text
    (attachment,) = [p.get_filename() for p in msg.iter_attachments() if p.get_filename().endswith(".xlsx")]
    assert attachment.startswith("coming-up-")
    row = db.execute("SELECT * FROM email_deliveries ORDER BY id DESC").fetchone()
    assert row["kind"] == "digest" and row["status"] == "sent"

    # Editing keeps it a Coming up email.
    client.post(
        f"/schedules/{s['id']}/edit",
        data={"frequency": "weekly", "day_of_week": "2", "day_of_month": "1", "hour": "9", "contacts": [str(team)]},
    )
    assert delivery.is_upcoming(db.execute("SELECT * FROM email_schedules WHERE id = ?", (s["id"],)).fetchone())


def test_weekly_email_goes_out_on_its_slot(db, tenant, app, cfg, vault):
    for key, value in {"smtp_host": "smtp.example.com", "smtp_from": "r@msp.com", "smtp_security": "none"}.items():
        db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (key, value))
    team = delivery.add_contact(db, None, "Me", "me@msp.com")
    sid = db.execute(
        "INSERT INTO email_schedules (kind, reports, include_xlsx, frequency, day_of_week, hour, timezone,"
        " last_period, created_at) VALUES ('digest', '[\"upcoming\"]', 0, 'weekly', 0, 8, 'UTC', '2026-W40', ?)",
        (utcnow(),),
    ).lastrowid
    delivery.set_recipients(db, "schedule", sid, [team])
    monday = datetime(2026, 10, 5, 8, 30, tzinfo=UTC)
    assert delivery.tick(app, db, vault, cfg, monday) == 1
    ((_, _, msg, _),) = sends()
    assert msg["Subject"].startswith("Coming up")
    assert not [p for p in msg.iter_attachments() if (p.get_filename() or "").endswith(".xlsx")]
    assert db.execute("SELECT last_period FROM email_schedules WHERE id = ?", (sid,)).fetchone()[0] == "2026-W41"


def test_subject_leads_with_the_answer():
    counts = dict.fromkeys(upcoming.WINDOWS, 0)
    assert delivery.upcoming_subject(counts) == "Coming up: nothing due in the next 90 days"
    assert delivery.upcoming_subject({**counts, "Later": 2}) == "Coming up: 2 items in the next 90 days"
    assert (
        delivery.upcoming_subject({**counts, "Act now": 1, "This week": 1, "This month": 3})
        == "Coming up: 1 to act on now, 1 this week, 3 this month"
    )


def test_analyst_cannot_set_up_the_email(client, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    login(client, "analyst")
    assert client.get("/emails/coming-up/new").status_code == 403


def _saml(name: str, *days: int, **fields) -> dict:
    """An app people sign in to through SAML, with a certificate ending in each of ``days``, as Microsoft lists it."""
    certs = [{"keyId": f"{name}-{n}", "startDateTime": _in(n - 1000), "endDateTime": _in(n)} for n in days]
    return {
        "id": f"sp-{name}",
        "appId": f"app-{name}",
        "displayName": name,
        "servicePrincipalType": "Application",
        "accountEnabled": True,
        "appOwnerOrganizationId": "t-other",
        "passwordCredentials": certs,
        "keyCredentials": [
            {**c, "type": "AsymmetricX509Cert", "usage": usage} for c in certs for usage in ("Sign", "Verify")
        ],
        **fields,
    }


def test_single_sign_on_certificates(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    apps = [
        _saml("Payroll", 20),
        _saml("Travel", 20, 900),
        _saml("Quiet", -10),
        _saml("Renewed", -10, 900),
        _saml("Off", 5, accountEnabled=False),
        _saml("Fine", 500),
    ]
    monkeypatch.setattr(gd, "SERVICE_PRINCIPALS", [*gd.SERVICE_PRINCIPALS, *apps])
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    found = [i for i in upcoming.collect(db, [tenant]).items if i.type == upcoming.SIGN_ON]
    assert {i.title.split(":")[0]: (i.days, i.severity) for i in found} == {
        "Payroll": (20, "high"),
        "Travel": (20, "low"),
        "Quiet": (-10, "medium"),
    }
    report = data_reports.build(db, tenant, "apps")
    section = next(s for s in report.sections if s.title == "Single sign-on certificates")
    assert {r[0]: r[3] for r in section.rows} == {
        "Payroll": "Expiring soon",
        "Travel": "One expiring soon",
        "Quiet": "Expired",
        "Renewed": "OK",
        "Off": "Switched off",
        "Fine": "OK",
    }
    figure = next(t for t in report.tiles if t.label == "Sign-on certificates expiring")
    view, _ = views.rows_view(report, figure.rows)
    opened = next(s for s in views.apply(report, view).sections if s.title == section.title)
    assert figure.value == len(opened.rows) == 2


def test_apps_whose_certificates_were_not_read_are_not_an_all_clear(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    unlisted = [{k: v for k, v in sp.items() if not k.endswith("Credentials")} for sp in gd.SERVICE_PRINCIPALS]
    monkeypatch.setattr(gd, "SERVICE_PRINCIPALS", unlisted)
    seed_tenant(db, alpha)
    report = data_reports.build(db, store.get_tenant(db, alpha), "apps")
    section = next(s for s in report.sections if s.title == "Single sign-on certificates")
    assert not section.rows and section.empty.startswith("Not read yet")
    assert "Sign-on certificates expiring" not in [t.label for t in report.tiles]


@pytest.mark.parametrize("used, severity", [(0, "low"), (1, "high")])
def test_a_suspended_subscription_is_as_serious_as_its_own_report_says(used, severity):
    sku = {"consumedUnits": used, "prepaidUnits": {"enabled": 0, "warning": 0, "suspended": 1}}
    assert lapsing_severity("Suspended", sku) == severity
    tenant = {"id": 1, "name": "Acme"}
    now = datetime(2026, 12, 29, 11, tzinfo=UTC)
    [item] = upcoming._dmarc(tenant, now, [("x.com", "2026-12-23T20:00:00Z", True)])
    assert "since 23 Dec 2026 (6 days)" in item.detail  # by the calendar, as the dates beside it are
