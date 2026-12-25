"""Graphs on a report's page: a figure's small line opened, what's left to do, and a report of events day by day
(reports/graphs.py, reports/days.py). The demo's clients are walked in test_public_demo_data.py."""

import re
from datetime import UTC, date, datetime, timedelta
from html import unescape
from urllib.parse import parse_qsl, urlsplit

import pytest

from officesentry import day_pictures, events, permissions, roles, store
from officesentry.reports import charts, data_reports, days, graphs, views
from officesentry.snapshot import TenantSnapshot
from tests import devicedata as dd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_answers import BAD, device

GOOD = {"complianceState": "compliant"}


def ago(n: int) -> str:
    return (datetime.now(UTC) - timedelta(days=n)).strftime("%Y-%m-%dT12:00:00Z")


@pytest.fixture
def nights(db, two_tenants, monkeypatch):
    """Alpha collected once for each (days ago, devices), oldest first."""
    alpha, _ = two_tenants

    def collected(*each):
        for back, devices in each:
            monkeypatch.setattr(dd, "MANAGED_DEVICES", devices)
            last = db.execute("SELECT COALESCE(MAX(id), 0) FROM runs").fetchone()[0]
            seed_tenant(db, alpha)
            if back:
                db.execute("UPDATE runs SET finished_at = ? WHERE id > ?", (ago(back), last))
                db.execute("UPDATE metrics SET captured_at = ? WHERE run_id > ?", (ago(back), last))
                db.execute("UPDATE state_runs SET finished_at = ? WHERE run_id > ?", (ago(back), last))
        return store.get_tenant(db, alpha)

    return collected


def with_role(db, username: str, capabilities, tenant) -> None:
    role = roles.create(db, "test", username, "", permissions.STAFF, permissions.GRANTED, set(capabilities))
    uid = make_user(db, username, role=roles.get(db, role).column, tenants=[tenant["id"]])
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (role, uid))


def three_nights(nights):
    """Two devices put right, one enrolled that isn't, and one that was wrong all along."""
    before = [device(1, **BAD), device(2, **BAD), device(3, **BAD), device(4, **GOOD), device(5, **GOOD)]
    after = [device(1, **BAD), device(2, **GOOD), *before[3:], device(6, **BAD), device(7, **GOOD)]
    return nights((9, before), (5, before), (0, after))


def opened(db, tenant, key, name, **more):
    report = data_reports.build(db, tenant, key)
    links = {"link": lambda d: f"?step={d}", "on": lambda d: f"?on={d}" if d else ""}
    snap = TenantSnapshot(db, tenant)
    return graphs.open_graph(db, tenant, report, snap, name, opens=data_reports.everything, **links, **more)


def hrefs(page: str, cls: str) -> list[str]:
    return [unescape(h) for h in re.findall(rf'<a class="{cls}"[^>]* href="([^"]+)"', page)]


# -- A small line, opened ------------------------------------------------------------------------------


def test_a_step_names_what_joined_and_left(db, nights):
    tenant = three_nights(nights)
    g = opened(db, tenant, "devices", "not-compliant")
    assert g.step.words == "Down from 3 to 2" and g.step.day == datetime.now(UTC).date()
    assert [(str(m.name), m.why) for m in g.came] == [("PC-6", "New in Managed devices")]
    assert sorted((str(m.name), m.why) for m in g.went) == [
        ("PC-2", "Compliance: Not compliant, now Compliant"),
        ("PC-3", "No longer in Managed devices"),  # gone isn't put right
    ]
    assert g.joined - g.left == 2 - 3 and not g.note and g.rows_words == "Show the 2 now"


def test_a_figure_to_or_from_none_names_them_all(db, nights, monkeypatch):
    """A figure of 0 can open something else, or nothing at all, so there are no rows of its own to compare with."""
    rows_of = graphs._rows_of
    monkeypatch.setattr(graphs, "_rows_of", lambda report, label: rows_of(report, label) or None)
    good, bad = [device(n, **GOOD) for n in (1, 2, 3)], [device(1, **BAD), device(2, **GOOD), device(4, **BAD)]
    tenant = nights((9, bad), (5, good), (0, bad))
    up = opened(db, tenant, "devices", "not-compliant")
    assert not up.note and up.step.words == "Up from 0 to 2" and (up.joined, up.left) == (2, 0)
    down = opened(db, tenant, "devices", "not-compliant", step=up.earlier.day)
    assert not down.note and down.step.words == "Down from 2 to 0" and (down.joined, down.left) == (0, 2)


def test_what_cant_be_counted_isnt_named(db, nights):
    tenant = three_nights(nights)
    db.execute("UPDATE metrics SET value = 7 WHERE key = 'devices.noncompliant' AND captured_at < ?", (ago(1),))
    g = opened(db, tenant, "devices", "not-compliant")
    assert g.step.words == "Down from 7 to 2" and g.note == graphs.UNEVEN
    assert not g.came and not g.went and g.rows  # today's rows are still what today's figure says


def test_a_collection_read_in_part_is_said_so(db, nights):
    tenant = three_nights(nights)
    db.execute("UPDATE runs SET status = 'partial' WHERE collector = 'devices' AND finished_at < ?", (ago(1),))
    assert opened(db, tenant, "devices", "not-compliant").caution == graphs.PART_READ


def test_a_line_ends_on_what_was_read_since_the_night(db, nights):
    tenant = three_nights(nights)
    run = db.execute("SELECT MAX(id) FROM runs WHERE collector = 'devices'").fetchone()[0]
    snap = TenantSnapshot(db, tenant)
    held = {o["_id"]: o for o in snap.objects("devices", "managed_device")}
    day_pictures.save(
        db, tenant["id"], "devices", run, datetime.now(UTC), {"managed_device": held}, {"devices.noncompliant": 9}
    )
    trend = data_reports.metric_trend(TenantSnapshot(db, tenant), "devices.noncompliant", datetime.now(UTC))
    assert trend.values == [3, 3, 9]


def test_the_page_opens_the_graph_and_exactly_its_rows(client, db, nights):
    tenant = three_nights(nights)
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    url = f"/tenants/{tenant['id']}/data/devices"
    page = client.get(url).get_data(as_text=True)
    assert 'id="graph"' not in page and "tile link" in page
    (line,) = [h for h in hrefs(page, "spark-open") if "graph=not-compliant" in h]
    shown = client.get(line).get_data(as_text=True)
    assert 'aria-expanded="true"' in shown and "Down from 3 to 2" in shown and "PC-6" in shown
    assert 'data-step="' in shown  # each step is in the list below the graph too, for a keyboard
    (rows,) = hrefs(shown, "graph-rows")
    # The figure in the tile and the graph lead to the same rows.
    assert "2 of 6" in re.sub(r"<[^>]+>|\s+", " ", client.get(rows).get_data(as_text=True)).replace("  ", " ")
    # Closing it leaves the page as it was, and a filter keeps it open.
    assert [unescape(h) for h in re.findall(r'<a class="graph-close" href="([^"]+)"', shown)] == [url]
    assert "graph=not-compliant" in unescape(re.search(r'<a class="tile-rows" href="([^"]+)"', shown)[1])


@pytest.mark.parametrize(
    "query", ["graph=nothing", "graph=left&step=never", "graph=not-compliant&step=2020-01-01", "graph=%00&step=%00"]
)
def test_an_address_someone_made_up_opens_the_page(client, db, nights, query):
    tenant = three_nights(nights)
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    assert client.get(f"/tenants/{tenant['id']}/data/devices?{query}").status_code == 200


def test_a_past_day_ends_the_graph_there(client, db, nights):
    tenant = three_nights(nights)
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    page = client.get(f"/tenants/{tenant['id']}/data/devices?on={ago(5)[:10]}&graph=left").get_data(as_text=True)
    assert "PC-6" not in page  # enrolled since


@pytest.mark.parametrize("key", ["devices", "mfa", "sign-ins"])
def test_no_graph_while_one_person_is_followed(client, db, nights, monkeypatch, key):
    """The page has only their rows then, and a graph counts everybody."""
    from officesentry.web import reports as pages

    drawn = []
    monkeypatch.setattr(pages, "pdf_response", lambda _t, _n, **c: drawn.append(c["graph"]) or "")
    tenant = three_nights(nights)
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    url = f"/tenants/{tenant['id']}/data/{key}"
    for query in ("", "&graph=left", "&graph=not-compliant", f"&graph=days&step={ago(1)[:10]}"):
        page = client.get(f"{url}?about=users/u1{query}")
        assert page.status_code == 200 and "graph-" not in page.text and 'id="graph"' not in page.text
    client.get(f"{url}.pdf?about=users/u1")
    assert drawn == [None]


# -- Who sees them -------------------------------------------------------------------------------------


def test_a_clients_own_people_see_the_lines_as_they_were(client, db, nights):
    tenant = three_nights(nights)
    make_user(db, "owner", role="client", tenants=[tenant["id"]])
    login(client, "owner")
    resp = client.get(f"/tenants/{tenant['id']}/data/devices?graph=not-compliant")
    page = resp.get_data(as_text=True)
    assert "spark-open" not in page and 'id="graph"' not in page and "graph-offer" not in page


def test_someone_who_cant_open_a_report_learns_nothing(client, db, nights):
    tenant = three_nights(nights)
    with_role(db, "mail", ["reports.email"], tenant)
    login(client, "mail")
    for query in ("graph=not-compliant", "graph=left"):
        resp = client.get(f"/tenants/{tenant['id']}/data/devices?{query}")
        assert resp.status_code in (403, 404)
        assert not re.search(r"PC-\d|Down from", resp.get_data(as_text=True))


def test_no_graph_is_of_what_another_report_shows():
    """A report put together from others leaves out what its reader can't open; its figures would have to as well."""
    borrowed = {k for k, d in data_reports.DECLARED.items() if d.draws_on}
    assert not borrowed & (graphs.LEFT.keys() | days.DAYS.keys())


# -- What's left ---------------------------------------------------------------------------------------


def test_whats_left_counts_who_the_report_counts(db, nights):
    tenant = three_nights(nights)
    report = data_reports.build(db, tenant, "mfa")
    found = graphs._mfa_days(TenantSnapshot(db, tenant), report.generated_at, ends=False)
    no = graphs._shown_rows(report, graphs.LEFT["mfa"].rows(report))
    people, have = found[max(found)]
    assert len(found) == 3 and people - have == len(no)
    # Guests and blocked accounts are in the collection's own count, but not in the report.
    assert people < TenantSnapshot(db, tenant).metric("mfa.users_checked")


def test_whats_left_says_which_way_it_went(db, nights):
    tenant = three_nights(nights)
    report = data_reports.build(db, tenant, "devices")
    offer = graphs.offer(report, TenantSnapshot(db, tenant))
    first = datetime.now(UTC).date() - timedelta(days=9)
    year = first.year != datetime.now(UTC).year
    assert offer.words == f"2 devices still to make compliant, down from 3 on {graphs.day_words(first, year)}."
    assert graphs.for_file(report, TenantSnapshot(db, tenant)).wide.startswith("<svg")


def test_fewer_than_five_is_a_sentence_not_a_graph(db, nights):
    few = [device(1, **BAD), device(2, **GOOD)]
    tenant = nights((9, few), (5, few), (0, few))
    assert graphs.offer(data_reports.build(db, tenant, "devices"), TenantSnapshot(db, tenant)) is None


def test_the_pdf_has_whats_left_for_the_team(app, client, db, nights, monkeypatch):
    from officesentry.web import reports as pages

    drawn = []
    monkeypatch.setattr(pages, "pdf_response", lambda _t, _n, **c: drawn.append(c["graph"]) or "")
    tenant = three_nights(nights)
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    client.get(f"/tenants/{tenant['id']}/data/devices.pdf")
    assert "compliant" in drawn[0].words


# -- Days ----------------------------------------------------------------------------------------------


def sign_in(n: int, back: int, who="amelia@alpha.example", country="GB", code=0, interactive=True) -> dict:
    return {
        "id": f"s{n}",
        "createdDateTime": ago(back),
        "userPrincipalName": who,
        "appDisplayName": "Outlook",
        "isInteractive": interactive,
        "status": {"errorCode": code},
        "location": {"countryOrRegion": country},
    }


@pytest.fixture
def signed_in(db, two_tenants):
    """Thirty days of sign-ins, with a day nothing was read on, a failure, and one from somewhere new."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    base, key = events.root(db), events.tenant_key(db, alpha, create=True)
    found = [sign_in(n, n) for n in range(1, 30)]
    found += [sign_in(100, 3, "ben@alpha.example", "NL"), sign_in(101, 3, "ben@alpha.example", "NL", 50126)]
    found += [sign_in(102, 3, "sync@alpha.example", interactive=False)]
    events.add_signins(base, key, found)
    events.rebuild_daily(base, key, {s["createdDateTime"][:10] for s in found})
    cov, now = events.coverage(db, alpha, "signins"), datetime.now(UTC)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    cov.since, cov.read_to = int((midnight - timedelta(days=29)).timestamp()), int(now.timestamp())
    hole = int((midnight - timedelta(days=8)).timestamp())
    cov.gaps = [[hole, hole + events.DAY - 1]]
    events.save_coverage(db, alpha, cov)
    return store.get_tenant(db, alpha)


def by_day(db, tenant):
    report = data_reports.build(db, tenant, "sign-ins")
    return {d.day: d for d in days.build(report, TenantSnapshot(db, tenant)).days}


def day(back: int) -> date:
    return datetime.now(UTC).date() - timedelta(days=back)


def test_a_day_with_no_data_isnt_a_day_with_nothing_on_it(db, signed_in):
    found = by_day(db, signed_in)
    assert len(found) == days.SHOWN
    assert found[day(4)].read and not found[day(8)].read
    report = data_reports.build(db, signed_in, "sign-ins")
    g = days.open_days(
        report,
        TenantSnapshot(db, signed_in),
        link=str,
        rows_link=str,
        each=True,
        day=day(8),
    )
    assert g.picked is None and day(8) not in {s.day for s in g.stops}  # it can't be opened
    assert f"{days.on(day(8))}: no data" in g.wide and 'class="nodata"' in g.wide


def test_the_first_time_from_a_country_is_marked(db, signed_in):
    found = by_day(db, signed_in)
    assert ("ben@alpha.example", "From NL") in [(str(n.name), n.why) for n in found[day(3)].marks]
    assert not found[day(29)].marks  # everywhere is new on the first day


def test_a_day_lists_the_sign_ins_it_counts(client, db, signed_in):
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    url = f"/tenants/{signed_in['id']}/data/sign-ins"
    page = client.get(url).get_data(as_text=True)
    assert "Select a day to see what happened on it." in page  # open without being asked for
    page = client.get(f"{url}?graph=days&step={day(3)}").get_data(as_text=True)
    n = by_day(db, signed_in)[day(3)]
    assert f"All {n.base + n.extra} sign-ins" in page and "sync@alpha.example" not in page
    assert page.count('<span class="at">') == n.base + n.extra


def test_sign_ins_one_by_one_need_the_activity_history(client, db, signed_in):
    with_role(db, "junior", ["reports.identity"], signed_in)
    login(client, "junior")
    page = client.get(f"/tenants/{signed_in['id']}/data/sign-ins?graph=days&step={day(3)}").get_data(as_text=True)
    assert "Sign-ins by day" in page and '<span class="at">' not in page
    panel = page.partition('<div class="graph-step">')[2].partition("</section>")[0]
    assert "2 accounts failed to sign in." in panel and "needs access to Activity history" in panel
    assert ">NL</span>" in panel and "1 account</span>" in panel  # where from, and how many: never who
    assert "@alpha.example" not in panel
    make_user(db, "boss", all_tenants=True)
    client = client.application.test_client()
    login(client, "boss")
    page = client.get(f"/tenants/{signed_in['id']}/data/sign-ins?graph=days&step={day(3)}").get_data(as_text=True)
    panel = page.partition('<div class="graph-step">')[2].partition("</section>")[0]
    assert (
        "accounts failed to sign in." not in panel
        and "Failed to sign in" in panel
        and "needs access to Activity history" not in panel
    )


def test_a_day_opens_its_rows_in_the_table(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    report = data_reports.build(db, tenant, "admin-activity")
    found = days.build(report, TenantSnapshot(db, tenant))
    busy = next(d for d in reversed(found.days) if d.base)
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    page = client.get(f"/tenants/{alpha}/data/admin-activity?graph=days&step={busy.day}").get_data(as_text=True)
    (rows,) = hrefs(page, "graph-rows")
    view = views.View.parse(parse_qsl(urlsplit(rows).query))
    assert list(view.ages.values()) == [
        busy.day.isoformat()
    ]  # the day is a filter like any other, so it can be taken off, saved and downloaded
    assert client.get(rows).status_code == 200


# -- The drawing ---------------------------------------------------------------------------------------


def _days(*back: int) -> list[date]:
    return [date(2026, 12, 24) - timedelta(days=b) for b in back]


def draw(values, *others, days_ago=(30, 20, 10, 0), **how):
    lines = [charts.Line(list(v), f"line {n}", outer=not n and bool(others)) for n, v in enumerate((values, *others))]
    return charts.history(_days(*days_ago), lines, label="x", show=lambda v: f"{v:g}", **how)


def test_a_graph_starts_at_zero_and_names_its_lines():
    svg = draw([40, 41, 41, 42], [30, 31, 33, 35], marks=[1, 2, 3], selected=3, band="7 still to do")
    assert ">0</text>" in svg and ">line 0</text>" in svg and ">line 1</text>" in svg
    assert 'class="between"' in svg and svg.count("data-step=") == 3
    assert "between" not in draw([40, 30, 30, 30], [30, 31, 33, 35])  # the part is more than the whole: two lines


def test_a_stretch_nothing_was_read_in_is_dotted():
    assert "unread" in draw([1, 2, 3, 4], days_ago=(90, 2, 1, 0))
    assert "unread" not in draw([1, 2, 3, 4])


def test_a_day_is_a_filter_on_a_date_column():
    assert views.age_words("2026-12-21") == "On 21 December 2026"
    assert views.age_words("2026-13-41") is None and views.age_words("nonsense!!") is None
    assert views.is_age(date(2026, 12, 21), "2026-12-21", date(2026, 12, 24))
    assert not views.is_age(date(2026, 12, 20), "2026-12-21", date(2026, 12, 24))
