"""What a report says under its title (``reports.answers``): only what its rows prove, and nothing from a report the
reader can't open."""

import json
import re
from datetime import UTC, date, datetime, timedelta

import pytest

from officesentry import delivery, store
from officesentry.reports import answers, data_reports, matters, views
from officesentry.reports.identity_reports import in_place
from officesentry.snapshot import TenantSnapshot
from tests import devicedata as dd
from tests import graphdata as gd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_api import issue
from tests.test_collectors import USERS
from tests.test_identity_reports import BREAKGLASS, CARL
from tests.test_roles import role_user


def rows_of(report, query: str) -> int:
    """How many rows a view keeps in the tables it names."""
    view = views.View.parse(query)
    pairs = zip(views.table_slugs(report), report.sections, strict=True)
    today = report.generated_at.date()
    return sum(len(views._matching_rows(s, t, view, today)) for t, s in pairs if t in view.tables())


def count_in(words: str) -> int:
    first = words.split()[0].lower()
    if first in ("one", "both", "neither"):
        return {"one": 1, "both": 2, "neither": 2}[first]
    found = re.match(r"(?:(?:all|the|none of the) )?(\d[\d,]*)", words, re.IGNORECASE)
    return int(found[1].replace(",", "")) if found else 1  # it names the one thing


def assert_numbers_open_their_rows(report):
    """Every number in the answer opens a view of exactly that many rows."""
    for part in (*report.answer.first, *report.answer.then):
        if not part.rows:
            assert not re.search(r"(?<![\d.])\d+ (device|account|people|control)", part.text), part.text
            continue
        view, where = views.part_view(report, part)
        if view.query():
            assert rows_of(report, view.query()) == count_in(part.text), (report.answer.text, part.text)
        else:  # the whole table
            assert where and len(next(s for s in report.sections if s.title == part.rows[0].table).rows) == count_in(
                part.text
            )


COUNT = re.compile(r"(?:(?:none of the|all|the) )?(\d[\d,]*)(?! (?:more|fewer))\b", re.IGNORECASE)


def pounds(words: str) -> float:
    found = re.search(r"£([\d,]+\.\d\d)", words)
    return float(found[1].replace(",", "")) if found else 0.0


def assert_sum_of_its_rows(report, part):
    """ "£43.60 a month less" opens the licences that moved the bill, whose costs then and now differ by just that."""
    shown = views.apply(report, views.part_view(report, part)[0])
    section = next(s for s in shown.sections if s.title == part.rows[0].table)
    cost, since = section.columns.index("Cost / month"), len(section.columns) - 1
    was = [re.search(r"Cost / month was [^;]*", str(row[since])) for row in section.rows]
    moved = sum(pounds(str(row[cost])) - (pounds(w[0]) if w else 0) for row, w in zip(section.rows, was, strict=True))
    assert round(moved, 2) == pounds(part.text) * (-1 if part.text.endswith("less") else 1), report.answer.text


def assert_answer_opens_its_rows(report):
    """The same for any report's answer. A count opens exactly its rows, and a sum of money the rows it adds up from.
    "2 more Business Premium" opens the licence's row, and a name every row that person or thing has."""
    for part in (*report.answer.first, *report.answer.then):
        if not part.rows:
            continue
        view = views.part_view(report, part)[0]
        tables = {r.table for r in part.rows}
        whole = sum(len(s.rows) for s in report.sections if s.title in tables)
        opened = rows_of(report, view.query()) if view.query() else whole
        first = part.text.split()[0].lower()
        if part.text.startswith("£"):
            assert_sum_of_its_rows(report, part)
        elif counted := COUNT.match(part.text):
            assert opened == int(counted[1].replace(",", "")), (report.key, report.answer.text, part.text)
        elif first in ("both", "neither"):
            assert opened == 2, (report.key, report.answer.text, part.text)
        else:
            assert opened, (report.key, report.answer.text, part.text)


def device(n: int, person: str = "", **more) -> dict:
    return {
        **dd.MANAGED_DEVICES[0],
        "id": f"m{n}",
        "deviceName": f"PC-{n}",
        "userId": person,
        "azureADDeviceId": "",
    } | {
        "userPrincipalName": "",
        **more,
    }


BAD = {"complianceState": "noncompliant"}


@pytest.fixture
def month(db, two_tenants, monkeypatch):
    """Alpha as it was 35 days ago, and as it is now, from the devices and the seed each had."""
    alpha, _ = two_tenants

    def collected(then: list[dict], now: list[dict], before=None, **after):
        for i, (devices, seed) in enumerate(((then, before or {}), (now, after))):
            monkeypatch.setattr(dd, "MANAGED_DEVICES", devices)
            seed_tenant(db, alpha, **{"users": [*USERS, CARL, BREAKGLASS], **seed})
            if not i:
                old = (datetime.now(UTC) - timedelta(days=35)).strftime("%Y-%m-%dT%H:%M:%SZ")
                db.execute("UPDATE runs SET finished_at = ?", (old,))
        return store.get_tenant(db, alpha)

    return collected


def said(db, tenant, key, opens=data_reports.everything, **more):
    report = answers.build(db, tenant, key, opens=opens, **more)
    if report.answer:
        assert_numbers_open_their_rows(report)
    return report, report.summary


def since() -> str:
    return answers.day(date.today() - timedelta(days=30))


def test_devices_name_who_matters_and_what_changed(db, month):
    fine = [device(n) for n in range(5, 9)]
    then = [device(1, "u1", **BAD), device(2, **BAD), device(3, **BAD), device(4), *fine]
    now = [device(1, "u1", **BAD), device(2, deviceName="RENAMED", **BAD), device(3), device(4, **BAD), *fine]
    tenant = month(then, [*now, device(9, **BAD)])
    report, text = said(db, tenant, "devices")
    assert text == (
        "Of the 4 devices that need attention, one belongs to Ann, a Global Administrator. "
        f"Since {since()}, 2 more devices need attention and one has been fixed."
    )
    attention = next(s for s in report.sections if s.title == "Needs attention")
    happened = dict(zip([str(r[0]) for r in attention.rows], attention.moved, strict=True))
    assert happened == {"PC-1": (), "RENAMED": ("Changed",), "PC-4": ("New here",), "PC-9": ("New",)}


def test_a_mark_needs_the_report_it_is_from(db, month):
    devices = [device(1, "u1", **BAD), device(2, **BAD), device(3, **BAD), device(4)]
    tenant = month(devices, devices)
    for closed in ("admins", "leavers"):
        report, text = said(db, tenant, "devices", opens=lambda key, closed=closed: key != closed)
        assert ("Ann" in text) is (closed != "admins")
        assert any(w for s in report.sections for w in s.who) is (closed != "admins")
    # A copy that's sent names nobody and carries no mark, and says the rest.
    sent, text = said(db, tenant, "devices", opens=None)
    assert text == f"3 of the 4 devices need attention. None of them has been fixed since {since()}."
    assert not any(s.who for s in sent.sections)


def test_what_is_only_known_now_is_not_a_change(db, month):
    unknown = {"complianceState": "unknown"}
    tenant = month([device(1, **unknown), device(2), device(3)], [device(1, **BAD), device(2), device(3)])
    _, text = said(db, tenant, "devices")
    assert text == "One of the 3 devices needs attention."


def test_gone_is_not_fixed(db, month):
    tenant = month([device(1, **BAD), device(2, **BAD), device(3)], [device(2, **BAD), device(3)])
    _, text = said(db, tenant, "devices")
    assert text == "One of the 2 devices needs attention."


def test_all_is_well_only_when_all_of_it_is(db, month):
    good = [device(1), device(2), device(3)]
    _, text = said(db, month(good, good), "devices")
    assert text == "All 3 computers are compliant, encrypted and checking in."
    grace = [device(1), device(2), device(3, complianceState="inGracePeriod")]
    report, text = said(db, month(good, grace), "devices")
    assert text == report.description


def test_a_clean_page_is_not_claimed_when_part_of_it_was_not_read(db, month):
    good = [device(1), device(2)]
    tenant = month(good, good)
    db.execute("UPDATE runs SET status = 'partial' WHERE collector = 'devices' AND id > 1")
    report, text = said(db, tenant, "devices")
    assert text == report.description


def test_no_since_in_the_first_month(db, two_tenants, monkeypatch):
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [device(1, **BAD), device(2)])
    seed_tenant(db, two_tenants[0])
    for key in ("devices", "mfa", "secure-score"):
        report, text = said(db, store.get_tenant(db, two_tenants[0]), key)
        assert answers.day(date.today() - timedelta(days=30)) not in text
        assert not any(s.moved for s in report.sections)


def test_mfa_leads_with_who_a_password_gets_in_as(db, month):
    tenant = month([], [], before={"users": [*USERS, BREAKGLASS]})
    report, text = said(db, tenant, "mfa")
    assert text == (
        "Everyone except the Breakglass account is asked for MFA, but one of the other 2 accounts hasn't set it up. "
        f"Since {since()}, one new account hasn't set up MFA."
    )
    gaps = next(s for s in report.sections if s.title == "Accounts with a gap")
    assert dict(zip([str(r[0]) for r in gaps.rows], gaps.moved, strict=True)) == {
        "carl@x.com": ("New",),
        "bg@x.com": (),
    }


def test_who_is_left_out_is_not_counted_with_those_asked(db, month):
    """The account MFA leaves out hasn't set it up either, so a count out of every account would come up one short."""
    dee = {**CARL, "id": "u7", "displayName": "Dee", "userPrincipalName": "dee@x.com"}
    five = [*USERS, CARL, dee, BREAKGLASS]
    report, text = said(db, month([], [], before={"users": five}, users=five), "mfa")
    gaps = next(s for s in report.sections if s.title == "Accounts with a gap")
    others = len(report.facts["members"]) - 1
    assert len(gaps.rows) == 3  # neither asked nor set up, and two asked who haven't set it up
    assert text.startswith(
        "Everyone except the Breakglass account is asked for MFA, "
        f"but 2 of the other {others} accounts haven't set it up."
    )


def test_the_one_other_account(db, month):
    two = [CARL, BREAKGLASS]
    _, text = said(db, month([], [], before={"users": two}, users=two), "mfa")
    assert text.startswith(
        "Everyone except the Breakglass account is asked for MFA, but the one other account hasn't set it up"
    )


def test_a_renamed_person_is_the_same_person(db, month):
    before = [*USERS, {**CARL, "userPrincipalName": "charles@x.com"}, BREAKGLASS]
    report, text = said(db, month([], [], before={"users": before}), "mfa")
    assert "new account" not in text
    gaps = next(s for s in report.sections if s.title == "Accounts with a gap")
    assert answers.NEW not in {v for row in gaps.moved for v in row}


def test_what_was_decided_never_leads(db, month):
    now = [device(1, "u1", **BAD), device(2, **BAD), device(3, **BAD), device(4)]
    tenant = month(now, now)
    _, text = said(db, tenant, "devices")
    assert "one belongs to Ann" in text
    found = db.execute(
        "SELECT id FROM findings WHERE tenant_id = ? AND rule_key IN (SELECT value FROM json_each(?))",
        (tenant["id"], json.dumps(answers.CHECKS["devices"])),
    ).fetchall()
    assert found
    for f in found:
        db.execute("UPDATE findings SET snoozed_until = '2999-01-01' WHERE id = ?", (f["id"],))
    _, text = said(db, tenant, "devices")
    assert "Ann" not in text and text.startswith("3 of the 4 devices need attention")


@pytest.mark.parametrize(
    ("status", "says"),
    [("3/52 exposed devices", (49, 52)), ("0/8 exposed devices", (8, 8)), ("Not a count", None), (None, None)],
)
def test_how_many_computers_a_control_covers(status, says):
    got = in_place(status)
    assert (None if got is None else tuple(vars(got).values())) == says


# -- Why the score moved ------------------------------------------------------------------------------


def score(back: int, most: float, **controls) -> dict:
    """A day's score: each control's points, or (points, status)."""
    rows = [
        {"controlName": name, "controlCategory": "Device", "score": v[0] if isinstance(v, tuple) else v}
        | ({"implementationStatus": v[1]} if isinstance(v, tuple) else {})
        for name, v in controls.items()
    ]
    return {
        "createdDateTime": dd.days_ago(back)[:10] + "T00:00:00Z",
        "currentScore": sum(r["score"] for r in rows),
        "maxScore": most,
        "controlScores": rows,
    }


NAMES = {"a": "Turn on A", "b": "Turn on B", "c": "Turn on C"}


@pytest.mark.parametrize(
    ("then", "now", "says"),
    [
        (
            score(35, 20, a=10, b=0),
            score(0, 40, a=10, b=0, c=0),
            "Down from 50% to 25% since {since}, because Microsoft started counting one more control. "
            "No control lost points, but the total possible went up by 20.",
        ),
        (
            score(35, 20, a=10, b=0),
            score(0, 40, a=10, b=2, c=0),
            "Down from 50% to 30% since {since}, because Microsoft started counting one more control. "
            "No control lost points: the client earned 2 more, but the total possible went up by 20.",
        ),
        (
            score(35, 20, a=10, b=0),
            score(0, 20, a=10, b=5),
            "Up from 50% to 75% since {since}, because “Turn on B” gained points.",
        ),
        (
            score(35, 20, a=10, b=5),
            score(0, 20, a=5, b=5),
            "Down from 75% to 50% since {since}, because “Turn on A” lost points.",
        ),
        (  # what the controls add up to isn't what Microsoft says the score is, so no "because"
            score(35, 20, a=10, b=0),
            {**score(0, 20, a=10, b=5), "currentScore": 19.0},
            "Up from 50% to 95% since {since}, and “Turn on B” gained points.",
        ),
    ],
)
def test_why_the_score_moved(db, two_tenants, monkeypatch, then, now, says):
    profiles = [
        {"id": k, "title": t, "maxScore": 10, "controlCategory": "Device", "userImpact": "Low"}
        for k, t in NAMES.items()
    ]
    monkeypatch.setattr(gd, "SECURE_SCORE_PROFILES", profiles)
    middle = {**then, "createdDateTime": dd.days_ago(30)[:10] + "T00:00:00Z"}
    seed_tenant(db, two_tenants[0], secure_scores=[now, middle, then])
    _, text = said(db, store.get_tenant(db, two_tenants[0]), "secure-score")
    assert text.startswith(says.format(since=since())), text


# -- Where it shows -----------------------------------------------------------------------------------


def test_the_page_the_files_the_api_and_an_email(client, db, month):
    now = [device(1, "u1", **BAD), device(2, **BAD), device(3, **BAD), device(4)]
    tenant = month(now, now)
    tid = tenant["id"]
    uid = role_user(db, "engineer", "second_line", tenants=[tid])
    login(client, "engineer")
    page = client.get(f"/tenants/{tid}/data/devices").get_data(as_text=True)
    assert '<p class="report-answer">' in page and "one belongs to Ann</a>, a Global Administrator" in page
    query = "f=needs-attention%2Frow-who%3AGlobal+Administrator"
    assert query in page and 'class="pill accent"' not in page  # nothing marked until it's asked for
    marked = client.get(f"/tenants/{tid}/data/devices?{query}").get_data(as_text=True)
    assert '<span class="pill accent">Global Administrator</span>' in marked and "1 of 3" in marked
    csv = client.get(f"/tenants/{tid}/data/devices.csv?section=2&{query}").get_data(as_text=True)
    assert "PC-1" in csv and "PC-2" not in csv and csv.splitlines()[0].endswith(",Who")
    token, header = issue(db, uid)
    said_there = client.get(f"/api/v1/clients/{tid}/reports/devices", headers=header).json["data"]["answer"]
    assert said_there["text"].startswith("Of the 3 devices that need attention, one belongs to Ann")
    for part in said_there["counts"]:
        there = client.get(f"/api/v1/clients/{tid}/reports/devices?{part['query']}", headers=header).json["data"]
        assert sum(t["rows_total"] for t in there["tables"] if t["key"] in part["tables"]) == count_in(part["text"])
    view = delivery.ScheduledView("devices", "Everything", "sort=managed-devices/device", "pdf", 1)
    sent = delivery.view_report(db, tenant, view, datetime.now(UTC))
    assert "Ann" not in sent.summary and sent.summary.startswith("3 of the 4 devices need attention")
    # Fewer rows than the sentence is about: the file has the report's description instead.
    fewer = delivery.ScheduledView("devices", "Ours", "f=managed-devices/owner:Company", "pdf", 1)
    assert delivery.view_report(db, tenant, fewer, datetime.now(UTC)).answer is None


def test_someone_without_the_second_report_is_told_nothing_of_it(client, db, month):
    now = [device(1, "u1", **BAD), device(2, **BAD), device(3, **BAD), device(4)]
    tid = month(now, now)["id"]
    uid = role_user(db, "engineer", "second_line", tenants=[tid])
    db.execute(
        "INSERT INTO roles (key, name, kind, capabilities, created_at) SELECT 'only-devices', 'Devices only', 'staff',"
        " ?, created_at FROM roles LIMIT 1",
        ('["reports.tenant", "reports.devices", "export"]',),
    )
    db.execute("UPDATE users SET role_id = (SELECT id FROM roles WHERE key = 'only-devices') WHERE id = ?", (uid,))
    login(client, "engineer")
    for query in ("", "?f=needs-attention/row-who:Global+Administrator"):
        page = client.get(f"/tenants/{tid}/data/devices{query}").get_data(as_text=True)
        assert '<p class="report-answer">' in page
        assert "Global Administrator</a>" not in page and "belongs to Ann" not in page
        assert "PC-1" not in page.partition('id="t-needs-attention"')[2].partition("</section>")[0] or not query


def test_a_client_reads_the_description(client, db, month):
    now = [device(1, "u1", **BAD), device(2), device(3)]
    tid = month(now, now)["id"]
    make_user(db, "reader", role="client", tenants=[tid])
    login(client, "reader")
    for path in ("data/devices", "data/devices?f=needs-attention/row-who:Global+Administrator"):
        page = client.get(f"/tenants/{tid}/{path}").get_data(as_text=True)
        assert 'class="report-answer"' not in page and "Ann, a Global" not in page and 'class="pill accent"' not in page


def test_a_view_of_who_or_what_changed_is_saved_but_not_emailed(client, db, month):
    now = [device(1, "u1", **BAD), device(2, **BAD), device(3, **BAD)]
    tid = month(now, now)["id"]
    make_user(db, "admin")
    login(client, "admin")
    save = lambda query: client.post(  # noqa: E731
        "/reports/devices/views", data={"tenant_id": tid, "name": "Mine", "query": query}, follow_redirects=True
    ).get_data(as_text=True)
    assert "Email it on a schedule" in save("f=managed-devices/owner:Company")
    form = client.get(f"/tenants/{tid}/schedules/new").get_data(as_text=True)
    assert "Mine" in form
    assert "Email it on a schedule" not in save("f=needs-attention/row-who:Global Administrator")
    assert "Mine" not in client.get(f"/tenants/{tid}/schedules/new").get_data(as_text=True)


def test_a_file_without_a_column_says_nothing_of_it(client, db, month):
    """Somebody who hides whose each device is may be about to pass the file on."""
    then = [device(1, "u1", userPrincipalName="ann@x.com", **BAD), device(2, **BAD), device(3, **BAD), device(4)]
    now = [device(1, "u1", userPrincipalName="new@x.com", **BAD), *then[1:]]
    tid = month(then, now)["id"]
    login(client, make_user(db, "admin") and "admin")
    file = lambda query: client.get(  # noqa: E731
        f"/tenants/{tid}/data/devices.csv?section=2&f=needs-attention/row-change:Changed{query}"
    ).get_data(as_text=True)
    assert "User was ann@x.com" in file("")
    hidden = file("&hide=needs-attention/user")
    assert hidden.splitlines()[1].endswith(",Changed")  # that it changed, as the filter says, but not what
    assert "PC-1" in hidden and "ann@x.com" not in hidden and "new@x.com" not in hidden
    report = answers.build(db, store.get_tenant(db, tid), "devices", opens=data_reports.everything)
    assert "Ann" in views.apply(report, views.View()).summary
    assert "Ann" not in views.apply(report, views.View.parse("hide=needs-attention/user")).summary


def test_a_preview_of_the_portal_and_an_email_have_no_marks(client, db, month):
    """Whoever is really looking, a preview shows what the client gets. An email gets nothing from a filter on who
    matters, however it came to have one."""
    now = [device(1, "u1", **BAD), device(2, **BAD), device(3, **BAD), device(4)]
    tenant = month(now, now)
    make_user(db, "admin")
    login(client, "admin")
    path, query = f"/tenants/{tenant['id']}/data/devices", "f=needs-attention/row-who:Global Administrator"
    assert "belongs to Ann" in client.get(path).get_data(as_text=True)
    assert client.post(f"/tenants/{tenant['id']}/client-portal/preview").status_code == 302
    for address in (path, f"{path}?{query}"):
        page = client.get(address).get_data(as_text=True)
        assert 'id="t-needs-attention"' in page and 'class="report-answer"' not in page and "belongs to Ann" not in page
    sent = delivery.view_report(db, tenant, delivery.ScheduledView("devices", "x", query, "pdf", 1), datetime.now(UTC))
    assert sent.answer is None and not next(s for s in sent.sections if s.title == "Needs attention").rows


def test_names_come_from_the_list_of_accounts(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    snap, now = TenantSnapshot(db, store.get_tenant(db, two_tenants[0])), datetime.now(UTC)
    assert "Ann" in matters.of(snap, now, data_reports.everything).names.values()
    assert matters.of(snap, now, lambda key: key != "all-users").names == {}
