"""Microsoft's own outages on the pages the team works from (``outages.py``): what's said, of whom, and to whom. First
line engineers see an outage without the Service health report, for their own clients only, and nothing else of it."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest

from officesentry import daytime, formatting, outages, store
from officesentry.reports import data_reports
from officesentry.snapshot import TenantSnapshot
from officesentry.times import ISO
from tests import securitydata as sec
from tests.conftest import login, make_user

NOW = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)
START = datetime(2026, 12, 23, 9, 40, tzinfo=UTC)
SAID = "Microsoft is having trouble delivering mail, since 23 December"


def incident(id_="EX1", service="Exchange Online", feature="E-Mail timely delivery", start=START, **extra) -> dict:
    kind = extra.pop("kind", "incident")
    row = sec._issue(
        id_, "Delayed mail", service, kind, "serviceDegradation", start.strftime(ISO), impact="Mail is slow."
    )
    return row | {"feature": feature} | extra


def read(db, tenant_id: int, *issues: dict, at: datetime = NOW, state: str = "read") -> int:
    """A finished collection of service health that found ``issues``."""
    from officesentry.collectors.service_health import issue

    run_id = store.enqueue_run(db, tenant_id, outages.COLLECTOR)
    db.execute("UPDATE runs SET status = 'succeeded', finished_at = ? WHERE id = ?", (at.strftime(ISO), run_id))
    status = {"parts": {"health": state, "issues": state, "messages": "waiting"}, "days": 30}
    store.add_objects(db, run_id, "service_health_status", [("status", status)])
    store.add_objects(db, run_id, "service_issue", [(i["id"], issue(i)) for i in issues])
    return run_id


def across(db, *ids, now=NOW) -> outages.Across:
    return outages.across(db, [store.get_tenant(db, i) for i in ids], now)


def one_line(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


# -- What's said ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "service, feature, said",
    [
        ("Exchange Online", "E-Mail timely delivery", "delivering mail"),
        ("Exchange Online", "E-Mail and calendar access", "with email"),
        ("Microsoft Teams", "Teams Components", "with Teams"),
        ("Microsoft Entra", "", "with Microsoft Entra, which people sign in with"),
        ("Power BI", "", "with Power BI"),
        (None, None, "with Microsoft 365"),
    ],
)
def test_it_says_what_in_plain_words(db, two_tenants, service, feature, said):
    read(db, two_tenants[0], incident(service=service, feature=feature))
    assert (
        across(db, two_tenants[0]).outages[0].sentence(NOW) == f"Microsoft is having trouble {said}, since 23 December"
    )


@pytest.mark.parametrize(
    "start, style, said",
    [
        ("2026-12-24T09:40:00Z", "uk", "since 09:40 today"),
        ("2026-12-24T09:40:00Z", "us", "since 9:40 AM today"),
        ("2026-12-23T09:40:00Z", "us", "since December 23"),
        ("2025-12-23T09:40:00Z", "uk", "since 23 December 2025"),
        ("2025-12-23T09:40:00Z", "us", "since December 23, 2025"),
        ("2026-12-23T09:40:00Z", "iso", "since 2026-12-23"),
    ],
)
def test_since_when(db, two_tenants, start, style, said):
    read(db, two_tenants[0], incident() | {"startDateTime": start})
    with formatting.using(formatting.Display(style=style)):
        assert across(db, two_tenants[0]).outages[0].sentence(NOW).endswith(f", {said}")


@pytest.mark.parametrize("start", [None, "", "not-a-date", "2027-01-01T00:00:00Z"])
def test_without_a_start_it_gives_none(db, two_tenants, start):
    read(db, two_tenants[0], incident() | {"startDateTime": start})
    assert across(db, two_tenants[0]).outages[0].sentence(NOW) == "Microsoft is having trouble delivering mail"


# -- Which, and where -------------------------------------------------------------------------------------------------


def test_one_outage_at_many_clients_is_one_line_and_the_widest_leads(db, two_tenants):
    a, b = two_tenants
    newer = incident("TM1", "Microsoft Teams", start=START + timedelta(hours=3))
    read(db, a, incident(), newer)
    read(db, b, incident(impactDescription="Slower.", lastModifiedDateTime="2026-12-24T14:00:00Z"))
    found = across(db, a, b)
    assert [(o.id, [c.tenant["id"] for c in o.clients]) for o in found.outages] == [("EX1", [a, b]), ("TM1", [a])]
    assert found.outages[0].impact == "Slower."  # what Microsoft wrote last, whichever client it was read at
    assert found.unchecked == []


def test_only_open_incidents_as_the_report_counts_them(db, two_tenants):
    a, _ = two_tenants
    over = incident("EX2", isResolved=True, endDateTime="2026-12-24T10:00:00Z")
    read(db, a, incident(), over, incident("EX3", kind="advisory"))
    assert [o.id for o in across(db, a).outages] == ["EX1"]
    report = data_reports.build(db, store.get_tenant(db, a), "service-health", NOW)
    assert {t.label: t.value for t in report.tiles}["Open service incidents"] == 1


def test_a_client_nobody_could_check_is_counted_apart(db, two_tenants):
    a, b = two_tenants
    assert [t["id"] for t in across(db, a, b).unchecked] == [a, b]  # never read
    read(db, a, incident(), at=NOW - timedelta(hours=35))
    read(db, b, state="waiting")
    found = across(db, a, b)
    assert len(found.outages) == 1 and [t["id"] for t in found.unchecked] == [b]
    late = across(db, a, now=NOW + timedelta(hours=2))  # last read 37 hours ago: that isn't now any more
    assert late.outages == [] and len(late.unchecked) == 1


def test_a_paused_client_is_left_out(db, two_tenants):
    a, _ = two_tenants
    read(db, a, incident())
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (a,))
    assert across(db, a) == outages.Across()


# -- Somebody's page --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "plans, uses",
    [
        (["EXCHANGE_S_STANDARD"], {"exchange"}),
        (["TEAMS1", "SHAREPOINTSTANDARD"], {"teams", "sharepoint"}),
        (["OFFICE_BUSINESS"], {"office"}),
        (["AAD_PREMIUM", "EXCHANGE_S_FOUNDATION"], set()),
    ],
)
def test_what_someone_uses_is_what_theyre_licensed_for(db, two_tenants, monkeypatch, plans, uses):
    snap = TenantSnapshot(db, store.get_tenant(db, two_tenants[0]))
    sku = {"skuId": "s1", "servicePlans": [{"servicePlanName": p} for p in plans]}
    held = {"subscribed_sku": [sku], "mailbox": [{"PrimarySmtpAddress": "Shared@x.com"}]}
    monkeypatch.setattr(snap, "objects", lambda collector, kind: held.get(kind))
    services = {"exchange", "teams", "sharepoint", "office"}
    assert {s for s in services if outages.used_by(snap, {"skuIds": ["s1"]}, s)} == uses
    assert outages.used_by(snap, {"skuIds": []}, outages.EVERYONE)
    assert not outages.used_by(snap, {"skuIds": []}, "exchange")
    assert outages.used_by(snap, {"skuIds": [], "mail": "shared@x.com"}, "exchange")  # a mailbox without a licence
    for unknown in ({}, {"skuIds": None}, {"skuIds": ["other"]}):
        assert all(outages.used_by(snap, unknown, s) for s in services)


# -- The pages, and who sees what --------------------------------------------------------------------------------------


@pytest.fixture
def open_now(db, two_tenants):
    """The same outage at both clients, and one more at the second. Alpha has people."""
    from tests.seed import seed_tenant

    a, b = two_tenants
    started = datetime.now(UTC) - timedelta(days=2)
    seed_tenant(db, a, security_kw={"issues": [incident(start=started)]})
    read(db, b, incident(start=started), incident("TM9", "Microsoft Teams", start=started), at=datetime.now(UTC))
    return a, b, f"Microsoft is having trouble delivering mail, since {started.day} {started:%B}"


def role(db, username: str, key: str) -> None:
    db.execute("UPDATE users SET role_id = (SELECT id FROM roles WHERE key = ?) WHERE username = ?", (key, username))


def test_first_line_sees_the_outage_for_their_own_clients_without_the_report(client, db, open_now):
    a, b, said = open_now
    make_user(db, "sam", "analyst", tenants=[a])
    role(db, "sam", "first_line")
    login(client, "sam")
    assert client.get(f"/tenants/{a}/data/service-health").status_code == 403
    person = next(u for u in TenantSnapshot(db, store.get_tenant(db, a)).objects("users", "user") if u.get("skuIds"))
    for url in ("/helpdesk", "/", "/board", f"/tenants/{a}", f"/tenants/{a}/users/{person['_id']}"):
        html = client.get(url).get_data(as_text=True)
        assert html.count(said) == 1, url
        assert "Bravo" not in html and "Teams, since" not in html, url  # neither the other client nor its outage
        assert "service-health" not in html, url  # no link they'd be refused
        assert "2 clients" not in one_line(html), url
    assert client.get(f"/tenants/{b}").status_code == 404


def test_someone_with_every_client_gets_one_line_that_counts_them(client, db, open_now):
    a, b, said = open_now
    make_user(db, "admin")
    login(client, "admin")
    today = client.get("/today").get_data(as_text=True)
    assert today.count(said) == 1 and "Affects 2 clients" in today
    box = today[today.index('class="callout warn outages"') : today.index("</section>")]
    assert {f"/tenants/{a}", f"/tenants/{b}"} <= set(re.findall(r'href="([^"]+)"', box))
    assert box.index(said) < box.index("trouble with Teams")
    assert f"{said} 2 clients" in one_line(client.get("/board").get_data(as_text=True))
    assert said not in client.get("/").get_data(as_text=True)  # they have Today for it
    assert f"/tenants/{a}/data/service-health" in client.get(f"/tenants/{a}").get_data(as_text=True)


def test_a_group_narrows_it(client, db, open_now):
    a, _, said = open_now
    group = db.execute("INSERT INTO tenant_groups (name, created_at) VALUES ('North', '2026-01-01')").lastrowid
    db.execute("INSERT INTO tenant_group_members (group_id, tenant_id) VALUES (?, ?)", (group, a))
    make_user(db, "admin")
    login(client, "admin")
    html = client.get(f"/today?group={group}", follow_redirects=True).get_data(as_text=True)
    assert said in html and "Affects 2 clients" not in html and "trouble with Teams" not in html


def test_a_clients_own_people_dont_get_it(client, db, open_now, full_client_portal):
    a, _, _ = open_now
    make_user(db, "carol", "client", tenants=[a])
    login(client, "carol")
    person = TenantSnapshot(db, store.get_tenant(db, a)).objects("users", "user")[0]
    for url in ("/", f"/tenants/{a}", f"/tenants/{a}/users/{person['_id']}"):
        page = client.get(url)
        assert page.status_code == 200 and "Microsoft is having trouble" not in page.get_data(as_text=True)


def test_microsofts_words_are_only_ever_text(client, db, two_tenants):
    a, _ = two_tenants
    nasty = '<img src=x onerror="alert(1)">'
    row = incident(service=nasty, impactDescription=nasty, start=datetime.now(UTC) - timedelta(days=1))
    read(db, a, row, at=datetime.now(UTC))
    make_user(db, "admin")
    login(client, "admin")
    for url in ("/today", "/board", f"/tenants/{a}"):
        html = client.get(url).get_data(as_text=True)
        assert "&lt;img" in html and "<img src=x" not in html


def test_nothing_open_says_nothing(client, db, two_tenants):
    a, _ = two_tenants
    read(db, a, at=datetime.now(UTC))
    make_user(db, "admin")
    login(client, "admin")
    for url in ("/today", "/board", f"/tenants/{a}"):
        html = client.get(url).get_data(as_text=True)
        assert "Microsoft outages" not in html and "couldn't be checked" not in html


def test_it_is_read_through_the_day():
    assert outages.COLLECTOR in daytime.SOURCES
