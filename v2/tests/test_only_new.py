"""Scheduled emails that go only when a saved view has something new (``new_rows``, ``new_lists``). Microsoft is
simulated at the HTTP level: each night collects what a report reads again, refused or only partly read where a test
says so."""

from __future__ import annotations

import io
import json
import re
from datetime import UTC, datetime, timedelta
from html import unescape

import openpyxl
import pytest
import responses

from officesentry import client_portal, delivery, new_lists, new_rows, once, store
from officesentry.checks import evaluate
from officesentry.db import transaction
from officesentry.graph import GraphClient
from officesentry.reports import data_reports
from officesentry.snapshot import TenantSnapshot
from officesentry.times import ISO
from officesentry.worker import execute_run
from tests.seed import V1, mock_tenant
from tests.test_alerts import add_finding
from tests.test_email import SENT, _smtp_ready, fake_smtp, sends  # noqa: F401

START = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
READS = ("tenant_policies", "users")  # what "Guests and sharing" is made from
TEAM = "team@msp.com"


def guest(n: int, name: str = "", mail: str = "", **more) -> dict:
    mail = mail or f"guest{n}@partner.example"
    return {
        "id": f"g{n}",
        "displayName": name or f"Guest {n}",
        "mail": mail,
        "userPrincipalName": f"{mail.replace('@', '_')}#EXT#@x.com",
        "userType": "Guest",
        "accountEnabled": True,
        "assignedLicenses": [],
        "licenseAssignmentStates": [],
        "createdDateTime": f"2026-0{n % 8 + 1}-01T00:00:00Z",
        **more,
    }


def night(db, tenant_id: int, n: int, guests, *, refused=(), partly: bool = False, reads=READS) -> datetime:
    """Collect what the report reads on night ``n``. ``refused`` sources are answered 403; ``partly`` has Microsoft
    refuse the sharing settings, which leaves the settings half read. Returns the morning after, when emails go."""
    at = START + timedelta(days=n)

    def factory(tenant, connection):
        return GraphClient(lambda: "t", sleep=lambda s: None, tenant=tenant["tenant_ref"])

    denied = {"status": 403, "json": {"error": {"code": "Authorization_RequestDenied", "message": "Denied"}}}
    for key in reads:
        store.enqueue_run(db, tenant_id, key)
    while (run := store.claim_next_run(db)) is not None:
        with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
            if run["collector"] in refused:
                rsps.get(re.compile(".*"), **denied)
            else:
                mock_tenant(rsps, users=list(guests))
                if partly and run["collector"] == "tenant_policies":
                    rsps.replace(responses.GET, f"{V1}/admin/sharepoint/settings", **denied)
            status = execute_run(db, run, factory)
        assert (status == "failed") == (run["collector"] in refused), (run["collector"], status)
        db.execute(
            "UPDATE runs SET started_at = ?, finished_at = ? WHERE id = ?",
            (at.strftime(ISO), at.strftime(ISO), run["id"]),
        )
    db.execute("DELETE FROM tasks")
    return at + timedelta(hours=5)


GUESTS = "guests"


def email_of(
    db, tenant_id, *views, people=((None, TEAM),), kind="report", weekday=1, group_id=None, fmt="xlsx", every=0
) -> int:
    """A scheduled email of saved views that goes only when there's something new."""
    ids = [delivery.add_contact(db, of, "", address) for of, address in people]
    schedule_id = db.execute(
        "INSERT INTO email_schedules (kind, tenant_id, group_id, reports, include_xlsx, frequency, day_of_week,"
        " day_of_month, hour, timezone, created_at, only_new, every_weekday)"
        " VALUES (?, ?, ?, ?, 0, 'weekly', ?, 1, 8, 'UTC', '2026-01-01T00:00:00Z', 1, ?)",
        (kind, tenant_id, group_id, json.dumps(["views"] if kind == "digest" else []), weekday, every),
    ).lastrowid
    delivery.set_recipients(db, "schedule", schedule_id, ids)
    chosen = [delivery.ScheduledView(key, name, query, fmt) for key, name, query in views or ((GUESTS, "Guests", ""),)]
    delivery.set_schedule_views(db, schedule_id, chosen)
    return schedule_id


def row(db, schedule_id):
    return db.execute("SELECT * FROM email_schedules WHERE id = ?", (schedule_id,)).fetchone()


@pytest.fixture
def send(app, db, vault):
    """Send an email as the timer would, and give what went: the text of each message, or why nothing did."""

    def go(schedule_id, at, trigger="schedule"):
        SENT.clear()
        out = delivery.send_schedule(app, db, vault, row(db, schedule_id), trigger=trigger, now=at)
        return out, [s[2] for s in sends()]

    return go


@pytest.fixture
def alpha(db, two_tenants):
    _smtp_ready(db)
    return two_tenants[0]


def said(message) -> str:
    part = message.get_body(("plain",)) if hasattr(message, "get_body") else message
    return part.get_content()


def rows_in(message) -> list[list]:
    files = [p for p in message.iter_attachments() if p.get_filename().endswith(".xlsx")]
    book = openpyxl.load_workbook(io.BytesIO(files[0].get_content()))
    return [[c.value for c in r] for sheet in book for r in sheet.iter_rows()]


def test_a_list_whose_names_were_not_read_says_so(db, alpha):
    """Secure Score's controls show Microsoft's codes while their names can't be read."""
    tenant = store.get_tenant(db, alpha)
    night(db, alpha, 0, [], reads=("secure_score",))
    report = data_reports.build(db, tenant, "secure-score")
    whole = new_rows.sources_of(db, tenant, "secure-score", TenantSnapshot(db, tenant), report)
    assert not whole.gaps()
    where = next(s for s in report.sections if s.title == "Where the points are")
    where.unread = ("Control",)
    part = new_rows.sources_of(db, tenant, "secure-score", TenantSnapshot(db, tenant), report)
    assert set(part.gaps()) == {("part Where the points are", "names")}
    assert not any(part.gaps().values())  # not something the client simply doesn't have


# -- The first run, and a week later -----------------------------------------------------------------------------------


def test_the_first_email_only_says_how_many_there_are(db, alpha, send):
    sid = email_of(db, alpha, (GUESTS, "All guests", "f=guest-accounts/set-up-as:Guest"))
    out, went = send(sid, night(db, alpha, 0, [guest(1), guest(2)]))
    assert out is None and len(went) == 1
    text = said(went[0])
    assert "2 rows on it now" in text and "partner" not in text and not list(went[0].iter_attachments())
    assert went[0]["Subject"] == "You'll hear what's new: All guests · Alpha Ltd"


def test_only_what_is_new_goes_and_a_quiet_night_sends_nothing(db, alpha, send):
    sid = email_of(db, alpha, (GUESTS, "All guests", "f=guest-accounts/set-up-as:Guest"))
    send(sid, night(db, alpha, 0, [guest(1), guest(2)]))
    out, went = send(sid, night(db, alpha, 1, [guest(1), guest(2)]))
    assert isinstance(out, new_lists.NothingSent) and "nothing new" in out and not went
    assert db.execute("SELECT COUNT(*) FROM email_deliveries").fetchone()[0] == 1
    out, went = send(sid, night(db, alpha, 2, [guest(1), guest(3, "Priya Shah")]))
    assert out is None and len(went) == 1
    text = said(went[0])
    assert "1 new. 2 rows on it now, and 1 is no longer on it." in text and "Since 2 Dec 2026" in text
    assert "guest3@partner" in text.replace("\u200a", "") and "Priya Shah" in text and "guest1" not in text
    assert "guest" not in went[0]["Subject"].replace("All guests", "").lower() and "Priya" not in went[0]["Subject"]
    file = rows_in(went[0])
    head = next(i for i, r in enumerate(file) if r[1:3] == ["New", "Guest"])
    assert [r[1:3] for r in file[head + 1 :]] == [["New", "guest3@partner.example"], [None, "guest1@partner.example"]]
    out, went = send(sid, night(db, alpha, 3, [guest(1), guest(3, "Priya Shah")]))
    assert isinstance(out, new_lists.NothingSent) and not went


def test_one_that_left_and_came_back_is_new_again(db, alpha, send):
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1), guest(2)]))
    send(sid, night(db, alpha, 1, [guest(1)]))
    out, went = send(sid, night(db, alpha, 2, [guest(1), guest(2)]))
    assert out is None and "1 new" in said(went[0])


def test_a_renamed_account_and_a_hidden_column_change_nothing(db, alpha, send):
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1), guest(2)]))
    db.execute("UPDATE email_schedule_views SET query = 'hide=guest-accounts/guest'")
    renamed = [guest(1, "New Name", "renamed@partner.example"), guest(2)]
    out, went = send(sid, night(db, alpha, 1, renamed))
    assert isinstance(out, new_lists.NothingSent) and not went


def test_a_hidden_column_is_never_shown(db, alpha, send):
    sid = email_of(db, alpha, (GUESTS, "Guests", "hide=guest-accounts/guest"))
    send(sid, night(db, alpha, 0, [guest(1)]))
    out, went = send(sid, night(db, alpha, 1, [guest(1), guest(2, "Priya Shah")]))
    text = said(went[0]).replace("\u200a", "")
    assert "Priya Shah" in text and "guest2@" not in text
    assert "guest2@" not in str(rows_in(went[0]))


def test_a_guest_who_takes_a_name_that_is_on_the_list_is_new(db, alpha, send):
    """The id decides where both have one, so a stranger can't hide behind the name or address of somebody known."""
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1, "John Smith", "john@partner.example")]))
    out, went = send(sid, night(db, alpha, 1, [guest(2, "John Smith", "john@partner.example")]))
    assert out is None and "1 new" in said(went[0])
    both = [guest(2, "John Smith", "john@partner.example"), guest(3, "John Smith", "john@partner.example")]
    out, went = send(sid, night(db, alpha, 2, both))
    assert out is None and "1 new" in said(went[0])


def test_a_changed_filter_starts_again(db, alpha, send):
    sid = email_of(db, alpha, (GUESTS, "Guests", "f=guest-accounts/invitation:Accepted"))
    send(sid, night(db, alpha, 0, [guest(1)]))
    db.execute("UPDATE email_schedule_views SET query = 'f=guest-accounts/set-up-as:Guest'")
    out, went = send(sid, night(db, alpha, 1, [guest(1), guest(2)]))
    assert isinstance(out, new_lists.NothingSent) and not went
    out, went = send(sid, night(db, alpha, 2, [guest(1), guest(2), guest(3)]))
    text = said(went[0])
    assert "1 new" in text and "Its filter changed" in text
    out, went = send(sid, night(db, alpha, 3, [guest(1), guest(2), guest(3), guest(4)]))
    assert "Its filter changed" not in said(went[0])


# -- When data is missing ----------------------------------------------------------------------------------------------


def test_a_refused_source_is_not_checked_and_nothing_is_lost(db, alpha, send):
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1)]))
    out, went = send(sid, night(db, alpha, 1, [guest(1), guest(2)], refused=("users",)))
    assert "couldn't be checked" in out and not went
    assert "Couldn't be checked since 1 Dec 2026" in new_rows.standing(db, row(db, sid)).text
    out, went = send(sid, night(db, alpha, 2, [guest(1), guest(2)]))
    assert out is None and "1 new" in said(went[0]) and "Since 1 Dec 2026" in said(went[0])


def test_a_partly_read_source_is_not_checked_then_starts_again_after_two_weeks(db, alpha, send):
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1)]))
    for n in (1, 8):
        out, went = send(sid, night(db, alpha, n, [guest(1), guest(2)], partly=True))
        assert "couldn't be checked" in out
    out, went = send(sid, night(db, alpha, 15, [guest(1), guest(2)], partly=True))
    assert out is None
    text = said(went[0])
    assert "1 that may be new" in text and "1 new" not in text and "new starting point" in text
    # The same gap as last time: what's new is new, with a line, and nothing is forgotten.
    out, went = send(sid, night(db, alpha, 16, [guest(1), guest(3)], partly=True))
    text = said(went[0])
    assert "1 new" in text and "may not be new" in text and "no longer" not in text
    out, went = send(sid, night(db, alpha, 17, [guest(1), guest(2), guest(3)], partly=True))
    assert isinstance(out, new_lists.NothingSent) and not went


def test_what_can_be_read_again_is_kept_apart(db, alpha, send):
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1)], partly=True))
    out, went = send(sid, night(db, alpha, 1, [guest(1), guest(2)]))
    text = said(went[0])
    assert "1 that may be new" in text and "can be read in full now" in text


def test_a_licence_the_client_does_not_have_is_no_gap(db, alpha, send):
    sid = email_of(db, alpha)
    for n, guests in enumerate(([1, 2], [1], [1, 2])):
        at = night(db, alpha, n, [guest(g) for g in guests])
        said_so = "Sign-in activity needs Entra ID P1; collected users without it"
        db.execute("UPDATE runs SET status = 'partial', error = ? WHERE collector = 'users'", (said_so,))
        _, went = send(sid, at)
    assert "1 new" in said(went[0]) and "couldn't be read" not in said(went[0])  # Guest 2 left, and is back


def test_a_source_never_read_waits(db, alpha, send):
    sid = email_of(db, alpha)
    out, went = send(sid, night(db, alpha, 0, [guest(1)], refused=("users",)))
    assert "couldn't be checked" in out and not went
    assert db.execute("SELECT checked_at FROM view_checks").fetchone()[0] is None
    out, went = send(sid, night(db, alpha, 1, [guest(1)]))
    assert out is None and "You'll hear what's new" in went[0]["Subject"]


def test_nothing_collected_since_is_not_a_check(db, alpha, send):
    sid = email_of(db, alpha)
    at = night(db, alpha, 0, [guest(1)])
    send(sid, at)
    before = db.execute("SELECT checked_at, sources FROM view_checks").fetchone()
    out, went = send(sid, at + timedelta(days=2))
    assert "Nothing has been collected" in out and not went
    assert tuple(db.execute("SELECT checked_at, sources FROM view_checks").fetchone()) == tuple(before)


def test_the_team_is_told_once_and_the_client_never(db, alpha, send):
    sid = email_of(db, alpha, people=((None, TEAM), (alpha, "owner@alpha.example")))
    send(sid, night(db, alpha, 0, [guest(1)]))
    assert not send(sid, night(db, alpha, 2, [], refused=("users",)))[1]
    out, went = send(sid, night(db, alpha, 6, [], refused=("users",)))
    assert len(went) == 1 and "Couldn't be checked" in went[0]["Subject"]
    assert "owner@alpha.example" not in str(SENT) and TEAM in str(SENT)
    assert not send(sid, night(db, alpha, 8, [], refused=("users",)))[1]
    send(sid, night(db, alpha, 9, [guest(1)]))
    assert db.execute("SELECT told_at FROM view_checks").fetchone()[0] is None


def test_an_update_that_changes_what_names_a_row_starts_again(db, alpha, send):
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1)]))
    db.execute("""UPDATE view_check_rows SET named_by = '["Name"]' WHERE tbl = 'guest-accounts'""")
    out, went = send(sid, night(db, alpha, 1, [guest(1), guest(2)]))
    assert isinstance(out, new_lists.NothingSent) and not went
    out, went = send(sid, night(db, alpha, 2, [guest(1), guest(2), guest(3)]))
    assert "1 new" in said(went[0]) and "An update changed Guest accounts" in said(went[0])


def test_a_table_an_update_brought_starts_quietly(db, alpha, send):
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1)]))
    db.execute("DELETE FROM view_check_rows WHERE tbl = 'guest-accounts'")
    db.execute("UPDATE view_checks SET version = '2.12.0'")
    out, went = send(sid, night(db, alpha, 1, [guest(1), guest(2)]))
    assert isinstance(out, new_lists.NothingSent) and not went


def test_a_lost_key_starts_again(db, alpha, send):
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1)]))
    for broken in ("DELETE FROM settings WHERE key = ?", "UPDATE settings SET value = 'gAAAAnot' WHERE key = ?"):
        db.execute(broken, (new_rows.KEY_SETTING,))
        n = 1 if broken.startswith("DELETE") else 2
        out, went = send(sid, night(db, alpha, n, [guest(1), guest(2)]))
        assert isinstance(out, new_lists.NothingSent) and not went
    out, went = send(sid, night(db, alpha, 3, [guest(1), guest(2), guest(3)]))
    assert "1 new" in said(went[0]) and "can't read what was on it before" in said(went[0])


def test_a_list_that_is_mostly_new_says_so(db, alpha, send):
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1)]))
    out, went = send(sid, night(db, alpha, 1, [guest(n) for n in range(1, 41)]))
    text = said(went[0])
    assert "39 of the 40 rows on Guest accounts are new, which is unusual" in text
    assert text.count("  - ") == new_lists.ROWS and "And 19 more in the attached file" in text


# -- Sending -----------------------------------------------------------------------------------------------------------


def test_a_failed_send_keeps_the_rows_for_the_next(db, alpha, send):
    from tests.test_email import FakeSMTP

    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1)]))
    at = night(db, alpha, 1, [guest(1), guest(2)])
    FakeSMTP.fail_with = OSError("mail server is down")
    out, went = send(sid, at)
    assert out and not isinstance(out, new_lists.NothingSent)
    FakeSMTP.fail_with = None
    out, went = send(sid, at + timedelta(minutes=20))
    assert out is None and "1 new" in said(went[0])


def test_a_worker_that_stopped_before_recording_it_does_not_lose_the_rows(db, alpha, send):
    """One it had handed over may have arrived, so it isn't sent again by itself and shows as failed. What was new stays
    new for the next."""
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1)]))
    at = night(db, alpha, 1, [guest(1), guest(2)])
    period = delivery.schedule_slot(row(db, sid), "UTC", at)[0]
    db.execute(
        "INSERT INTO once (key, state, at) VALUES (?, ?, ?)",
        (delivery.send_key(row(db, sid), period), once.STARTED, at.strftime(ISO)),
    )
    out, went = send(sid, at)
    assert out and not went
    out, went = send(sid, night(db, alpha, 8, [guest(1), guest(2)]))
    assert out is None and "1 new" in said(went[0])


def test_two_sends_at_once_keep_the_first_ones_check(db, vault, alpha):
    at = night(db, alpha, 0, [guest(1)])
    sid = email_of(db, alpha)
    looks = [new_lists.take(db, vault, row(db, sid), [], at + timedelta(minutes=i), "UTC") for i in range(2)]
    for i, look in enumerate(looks):
        with transaction(db):
            new_rows.save(db, look.checks, at + timedelta(minutes=i), said=True)
    assert db.execute("SELECT checked_at FROM view_checks").fetchone()[0] == at.strftime(ISO)


def test_an_edit_while_it_is_sent_is_not_overwritten(db, vault, alpha):
    at = night(db, alpha, 0, [guest(1)])
    sid = email_of(db, alpha)
    look = new_lists.take(db, vault, row(db, sid), [], at, "UTC")
    db.execute("UPDATE email_schedule_views SET query = 'f=guest-accounts/set-up-as:Guest'")
    with transaction(db):
        new_rows.save(db, look.checks, at, said=True)
    assert not db.execute("SELECT 1 FROM view_checks").fetchone()


def test_send_now_with_nothing_new_sends_nothing_and_leaves_the_timer_alone(db, alpha, send):
    sid = email_of(db, alpha, weekday=4)  # Thursdays: the last was 26 November
    db.execute("UPDATE email_schedules SET last_period = '2026-W48'")
    send(sid, night(db, alpha, 0, [guest(1)]), trigger="manual")
    out, went = send(sid, night(db, alpha, 1, [guest(1)]), trigger="manual")
    assert isinstance(out, new_lists.NothingSent) and not went and row(db, sid)["last_period"] == "2026-W48"


# -- Names chosen by outsiders ---------------------------------------------------------------------------------------


def test_a_name_never_becomes_a_link(db, alpha, send):
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1)]))
    bad = "Invoice\u202e https://example.com/pay <a href='https://evil.example'>x</a> " + "z" * 200
    _, went = send(sid, night(db, alpha, 1, [guest(1), guest(2, bad, "pay@example.com")]))
    html = went[0].get_body(("html",)).get_content()
    text = said(went[0])
    for body in (html, text):
        assert "example.com/pay" not in body and "pay@example.com" not in body and "\u202e" not in body
        assert "evil.example" not in body and "z" * 81 not in body and "https://example" not in body
    assert "<a href='https" not in unescape(re.sub(r'<a href="http://localhost[^>]*>', "", html)) or "&lt;a" in html


def test_an_alert_with_a_strangers_name_has_no_link_either(app, db, vault, alpha):
    alert = db.execute(
        "INSERT INTO email_alerts (tenant_id, min_severity, created_at) VALUES (NULL, 'high', '2026-10-01T00:00:00Z')"
    ).lastrowid
    delivery.set_recipients(db, "alert", alert, [delivery.add_contact(db, None, "", TEAM)])
    add_finding(db, alpha, object_id="old", first_seen="2026-09-01T00:00:00Z")
    new = add_finding(db, alpha, object_id="new", subject="example.com/pay", detail="Invited by pay@example.com")
    delivery.after_sync(app, db, vault, store.get_tenant(db, alpha), [new])
    ((_, _, msg, _),) = sends()
    for body in (said(msg), msg.get_body(("html",)).get_content()):
        assert "example.com/pay" not in body and "pay@example.com" not in body
        assert "example.com/pay" in body.replace("\u200a", "")


# -- Findings ----------------------------------------------------------------------------------------------------------


FINDINGS = ("findings", "Open findings", "")
CLIENT = "owner@alpha.example"


def _marked(db, tenant_id, rule: str, gap: str) -> None:
    """As if ``rule`` couldn't run, or was left out, at the last check."""
    kept = json.loads(db.execute("SELECT sources FROM view_checks WHERE tenant_id = ?", (tenant_id,)).fetchone()[0])
    kept[f"rule {rule}"] = {"at": None, "gaps": {gap: True}}
    db.execute("UPDATE view_checks SET sources = ? WHERE tenant_id = ?", (json.dumps(kept), tenant_id))


def test_a_new_finding_is_told_and_one_whose_check_could_not_run_is_kept_apart(db, alpha, send):
    sid = email_of(db, alpha, FINDINGS)
    at = night(db, alpha, 0, [guest(1)])
    add_finding(db, alpha, object_id="u1", subject="one@x.com")
    assert "You'll hear" in send(sid, at)[1][0]["Subject"]
    at = night(db, alpha, 1, [guest(1)])
    add_finding(db, alpha, object_id="u2", subject="two@x.com")
    _, went = send(sid, at)
    text = said(went[0]).replace("\u200a", "")
    assert "1 new" in text and "two@x.com" in text and "one@x.com" not in text
    at = night(db, alpha, 2, [guest(1)])
    add_finding(db, alpha, object_id="u3", subject="three@x.com", check_update="opened")
    _, went = send(sid, at)
    text = said(went[0])
    assert "1 that may be new" in text and "was changed by an update" in text and "1 new" not in text


def test_a_check_that_can_run_again_does_not_make_its_findings_new(db, alpha, send):
    sid = email_of(db, alpha, FINDINGS)
    send(sid, night(db, alpha, 0, [guest(1)]))
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    rule = next(r.key for r in evaluate(snap) if r.status != "unavailable")
    _marked(db, alpha, rule, "can't run")
    at = night(db, alpha, 1, [guest(1)])
    add_finding(db, alpha, rule_key=rule, object_id="zz", subject="Known all along")
    _, went = send(sid, at)
    assert "1 that may be new" in said(went[0]) and "couldn't run before" in said(went[0])


def test_findings_go_to_the_client_or_the_team_not_both(db, alpha, send):
    sid = email_of(db, alpha, FINDINGS, people=((None, TEAM), (alpha, CLIENT)))
    out, went = send(sid, night(db, alpha, 0, [guest(1)]))
    assert out == new_lists.BOTH_SIDES and not went


def test_a_client_is_not_told_of_checks_it_is_not_shown_and_they_start_quietly(db, alpha, send):
    client_portal.save(db, client_portal.Choice(frozenset({"findings"}), frozenset(), frozenset()), "boss", alpha)
    theirs = email_of(db, alpha, FINDINGS, people=((alpha, CLIENT),))
    ours = email_of(db, alpha, FINDINGS)
    at = night(db, alpha, 0, [guest(1)])
    send(theirs, at), send(ours, at)
    at = night(db, alpha, 1, [guest(1)])
    add_finding(db, alpha, rule_key="admin_routes", object_id="u1", subject="Hidden route")
    assert isinstance(send(theirs, at)[0], new_lists.NothingSent)
    assert "Hidden route" in said(send(ours, at)[1][0])
    # The client's people open Report history too, so the team's file isn't in it.
    assert db.execute("SELECT COUNT(*) FROM issued_reports").fetchone()[0] == 0
    # Once the client is given the report, what was left out until then isn't news.
    shown = client_portal.Choice(frozenset({"findings"}), frozenset({"routes-to-admin"}), frozenset())
    client_portal.save(db, shown, "boss", alpha)
    at = night(db, alpha, 2, [guest(1)])
    out, went = send(theirs, at)
    assert isinstance(out, new_lists.NothingSent) and not went
    at = night(db, alpha, 3, [guest(1)])
    add_finding(db, alpha, rule_key="admin_routes", object_id="u2", subject="Second route")
    out, went = send(theirs, at)
    assert out is None, out
    text = said(went[0])
    assert "1 new" in text and "Second route" in text and "Hidden route" not in text


# -- Several clients ---------------------------------------------------------------------------------------------------


def test_across_clients_each_has_its_own_start_and_its_own_gaps(db, two_tenants, send):
    _smtp_ready(db)
    alpha, bravo = two_tenants
    night(db, alpha, 0, [guest(1)])
    at = night(db, bravo, 0, [guest(1)])
    sid = email_of(db, None, (GUESTS, "Guests", "f=guest-accounts/set-up-as:Guest"), kind="digest")
    out, went = send(sid, at)
    assert out is None and "You'll hear" in went[0]["Subject"] and "2 rows on it now" in said(went[0])
    night(db, alpha, 1, [guest(1), guest(2)], refused=("users",))
    out, went = send(sid, night(db, bravo, 1, [guest(1), guest(7)]))
    text = said(went[0]).replace("\u200a", "")
    assert out is None and "1 new" in text and "Bravo Inc: guest7@" in text and "guest2" not in text
    assert "couldn't be checked for Alpha Ltd" in text
    night(db, bravo, 2, [guest(1), guest(7)])
    out, went = send(sid, night(db, alpha, 2, [guest(1), guest(2)]))
    text = said(went[0]).replace("\u200a", "")
    assert "Alpha Ltd: guest2@" in text and "guest7" not in text


def test_a_client_added_later_starts_quietly_and_one_that_left_is_forgotten(db, two_tenants, send):
    _smtp_ready(db)
    alpha, bravo = two_tenants
    group = db.execute("INSERT INTO tenant_groups (name, created_at) VALUES ('Gold', '2026-01-01')").lastrowid
    db.execute("INSERT INTO tenant_group_members (group_id, tenant_id) VALUES (?, ?)", (group, alpha))
    night(db, bravo, 0, [guest(1)])
    sid = email_of(db, None, (GUESTS, "Guests", "f=guest-accounts/set-up-as:Guest"), kind="digest", group_id=group)
    send(sid, night(db, alpha, 0, [guest(1)]))
    db.execute("INSERT INTO tenant_group_members (group_id, tenant_id) VALUES (?, ?)", (group, bravo))
    night(db, bravo, 1, [guest(1), guest(2)])
    out, went = send(sid, night(db, alpha, 1, [guest(1)]))
    assert isinstance(out, new_lists.NothingSent) and not went
    night(db, bravo, 2, [guest(1), guest(2)])
    out, went = send(sid, night(db, alpha, 2, [guest(1), guest(3)]))
    text = said(went[0])
    assert "Bravo Inc: Checked from today on. It has 2 rows now." in text and "1 new" in text
    db.execute("DELETE FROM tenant_group_members WHERE tenant_id = ?", (bravo,))
    send(sid, night(db, alpha, 3, [guest(1), guest(3)]))
    assert [r[0] for r in db.execute("SELECT tenant_id FROM view_checks")] == [alpha]


def risky(db, tenant_id: int, n: int, *names, licensed: bool = True) -> datetime:
    """One night's risky users, or that the licences don't include them. Returns the morning after."""
    at = START + timedelta(days=n)
    said = {"available": True} if licensed else {"available": False, "reason": "licence"}
    risk = {"level": "high", "state": "atRisk", "deleted": False, "updated": "2026-11-30T00:00:00Z"}
    for source in ("tenant_profile", "risky_users"):
        run = store.enqueue_run(db, tenant_id, source)
        db.execute("UPDATE runs SET status = 'running' WHERE id = ?", (run,))
        if source == "risky_users":
            store.add_objects(db, run, "risky_user_status", [("status", said)])
            store.add_objects(db, run, "risky_user", [(x, {"user": f"{x}@x.com", "name": x, **risk}) for x in names])
        store.finish_run(db, run, "succeeded")
        db.execute("UPDATE runs SET finished_at = ? WHERE id = ?", (at.strftime(ISO), run))
    return at + timedelta(hours=5)


def test_a_client_without_the_licence_is_no_gap(db, two_tenants, send):
    """It would be "couldn't be checked" in every email and on Emailed reports for as long as the client is there."""
    _smtp_ready(db)
    alpha, bravo = two_tenants
    sid = email_of(db, None, ("risky-users", "Risky", ""), kind="digest")
    risky(db, bravo, 0, licensed=False)
    out, went = send(sid, risky(db, alpha, 0, "ann"))
    assert out is None and "1 client doesn't have the licence it needs, so it isn't checked" in said(went[0])
    assert "couldn't be checked" not in said(went[0])
    risky(db, bravo, 5, licensed=False)
    out, went = send(sid, risky(db, alpha, 5, "ann"))
    assert isinstance(out, new_lists.NothingSent) and "couldn't" not in out and not went
    assert new_rows.standing(db, row(db, sid)).tone == ""
    # Once it has the licence it starts quietly, and losing the licence is worth telling about.
    risky(db, bravo, 6, "bob")
    out, went = send(sid, risky(db, alpha, 6, "ann", "cat"))
    assert "1 new" in said(went[0]) and "Bravo Inc: Checked from today on. It has 1 row now." in said(went[0])
    risky(db, bravo, 7, licensed=False)
    send(sid, risky(db, alpha, 7, "ann", "cat"))
    assert "Bravo Inc" in new_rows.standing(db, row(db, sid)).details[0]


def test_no_name_is_stored_a_second_time(db, vault, alpha, send):
    sid = email_of(db, alpha)
    send(sid, night(db, alpha, 0, [guest(1, "Priya Shah")]))
    kept = str([tuple(r) for t in ("view_checks", "view_check_rows") for r in db.execute(f"SELECT * FROM {t}")])
    assert "Priya" not in kept and "partner" not in kept and "g1" not in kept
    key = db.execute("SELECT value FROM settings WHERE key = ?", (new_rows.KEY_SETTING,)).fetchone()[0]
    assert vault.decrypt(key)
