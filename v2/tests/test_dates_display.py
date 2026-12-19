"""Dates and times as an install shows them (formatting.py: ``Display``, Branding's "Dates and times")."""

from __future__ import annotations

import re
from datetime import date, datetime

import pytest

from officesentry import formatting, tasks
from officesentry.formatting import Display, using
from officesentry.reports import cells
from officesentry.web import filters
from tests.conftest import login, make_user

SUMMER = "2026-07-16T14:37:00Z"
WINTER = "2026-12-16T09:05:00Z"


@pytest.mark.parametrize(
    "display, summer, winter",
    [
        (Display(), "16 Jul 2026, 14:37 UTC", "16 Dec 2026, 09:05 UTC"),
        (Display("Europe/London"), "16 Jul 2026, 15:37 BST", "16 Dec 2026, 09:05 GMT"),
        (Display("America/New_York", "us"), "Jul 16, 2026, 10:37 AM EDT", "Dec 16, 2026, 4:05 AM EST"),
        (Display("Australia/Sydney", "iso"), "2026-07-17 00:37 AEST", "2026-12-16 20:05 AEDT"),
    ],
)
def test_when_in_each_zone_and_style(display, summer, winter):
    with using(display):
        assert formatting.when(SUMMER) == summer
        assert formatting.when(WINTER) == winter


def test_day_follows_the_zone_but_a_plain_date_never_moves():
    with using(Display("Australia/Sydney", "us")):
        assert formatting.day(SUMMER) == "Jul 17, 2026"  # already the 17th in Sydney
        assert formatting.day("2026-07-16") == "Jul 16, 2026"  # a date is that date everywhere
        assert formatting.day(date(2026, 7, 16)) == "Jul 16, 2026"
    with using(Display("America/Los_Angeles", "iso")):
        assert formatting.day("2026-07-16") == "2026-07-16"
        assert formatting.day("2026-07-16T03:00:00Z") == "2026-07-15"
    assert formatting.day("") == "" and formatting.when(None) == ""


def test_a_format_given_keeps_its_old_meaning():
    with using(Display("America/New_York", "us")):
        assert formatting.when(SUMMER, "%Y-%m-%d %H:%M") == "2026-07-16 14:37"


def test_twelve_hour_clock_edges():
    assert formatting.clock(datetime(2026, 1, 1, 0, 5), "us") == "12:05 AM"
    assert formatting.clock(datetime(2026, 1, 1, 12, 0), "us") == "12:00 PM"
    assert formatting.clock(datetime(2026, 1, 1, 23, 59), "uk") == "23:59"


def test_report_cells_follow_the_style_and_keep_utc():
    with using(Display("America/New_York", "us")):
        assert cells.display("2026-10-16 14:37") == "Oct 16, 2026, 2:37 PM"  # its column says (UTC)
        assert cells.display("2026-08-20") == "Aug 20, 2026"
    assert cells.display("2026-08-20") == "20 Aug 2026"


def test_ago_falls_back_to_the_style():
    with using(Display("UTC", "iso")):
        assert filters.ago("2026-01-02T10:00:00Z", now=datetime.fromisoformat("2026-06-01T00:00:00+00:00")) == (
            "2026-01-02"
        )


def test_display_for_reads_settings(db):
    assert formatting.display_for(db) == Display("UTC", "uk")
    assert formatting.display_for(db, "Europe/Paris") == Display("Europe/Paris", "uk")  # the server's zone
    db.execute("INSERT INTO settings (key, value) VALUES ('display.timezone', 'Asia/Tokyo')")
    db.execute("INSERT INTO settings (key, value) VALUES ('display.date_style', 'iso')")
    assert formatting.display_for(db, "Europe/Paris") == Display("Asia/Tokyo", "iso")
    db.execute("UPDATE settings SET value = 'Mars/Olympus' WHERE key = 'display.timezone'")
    db.execute("UPDATE settings SET value = 'roman' WHERE key = 'display.date_style'")
    assert formatting.display_for(db) == Display("UTC", "uk")  # never a broken page over a bad row


@pytest.mark.parametrize(
    "display, today, older, full",
    [
        (Display("Europe/London"), "06:41", "9 Oct", "Fri 16 Oct 2026, 06:41 BST"),
        (Display("America/New_York", "us"), "1:41 AM", "Oct 8", "Fri Oct 16, 2026, 1:41 AM EDT"),
        (Display("UTC", "iso"), "05:41", "10-08", "Fri 2026-10-16 05:41 UTC"),
    ],
)
def test_todays_ledger_follows_the_zone_and_style(display, today, older, full):
    from officesentry.web.home import _zone, stamp

    now = datetime.fromisoformat("2026-10-16T12:00:00+00:00")
    with using(display):
        zone = _zone()  # the zone picked under Branding, not only the server's
        assert stamp(datetime.fromisoformat("2026-10-16T05:41:00+00:00"), now, zone) == (today, full)
        assert stamp(datetime.fromisoformat("2026-10-08T23:30:00+00:00"), now, zone)[0] == older


def test_admin_picks_a_zone_and_style(client, db):
    make_user(db, "admin", all_tenants=True)
    login(client, "admin")
    page = client.get("/admin/branding").get_data(as_text=True)
    assert "Dates and times" in page and 'value="UTC"' in page and 'value="Europe/London"' in page

    resp = client.post("/admin/branding", data={"timezone": "America/New_York", "date_style": "us"})
    assert resp.status_code == 302
    assert formatting.display_for(db) == Display("America/New_York", "us")
    page = client.get("/admin/branding").get_data(as_text=True)
    assert re.search(r"\d{1,2}:\d{2} [AP]M E[SD]T", page)  # each choice shows the time now, in that zone
    assert formatting.current() is formatting.PLAIN  # the request's choice ended with it

    resp = client.post("/admin/branding", data={"timezone": "Mars/Olympus"}, follow_redirects=True)
    assert "Pick a time zone from the list" in resp.get_data(as_text=True)
    assert formatting.display_for(db).zone == "America/New_York"
    detail = db.execute("SELECT detail FROM audit_log WHERE action = 'branding_updated'").fetchone()["detail"]
    assert "display.date_style" in detail and "display.timezone" in detail


def test_tasks_show_times_as_the_install_does(app, db, vault, cfg, monkeypatch):
    seen = []
    monkeypatch.setitem(tasks.HANDLERS, "show_time", lambda ctx: seen.append(formatting.when(SUMMER)) or {})
    db.execute("INSERT INTO settings (key, value) VALUES ('display.timezone', 'Europe/London')")
    tasks.enqueue(db, "show_time", key="show_time")
    assert tasks.drain(app, db, vault, cfg) == 1
    assert seen == ["16 Jul 2026, 15:37 BST"]
    assert formatting.current() is formatting.PLAIN
