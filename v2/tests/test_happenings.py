"""One list of what happened (``happenings.py``): how exactly each event is dated, whose events a reader gets, what a
day or the days around a moment hold, when a policy was off, and who had been in a country before."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from officesentry import events, formatting, happenings, store
from officesentry.happenings import BETWEEN, BY, DAY, Happening, Who
from officesentry.reports import data_reports
from officesentry.snapshot import TenantSnapshot
from officesentry.times import ISO
from tests import adminactivitydata as ad
from tests.graphdata import _signin

NOW = datetime(2026, 10, 9, 17, tzinfo=UTC)
ANN = Who("u-ann", frozenset({"ann@x.com"}))


def ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


def iso(at: datetime) -> str:
    return at.strftime(ISO)


def run(db, tenant_id: int, collector: str, at: datetime, **objects) -> int:
    """A finished read of one collector: each kind's objects by ID."""
    count = sum(len(rows) for rows in objects.values())
    run_id = db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at, object_count)"
        " VALUES (?, ?, 'succeeded', 'schedule', ?, ?, ?)",
        (tenant_id, collector, iso(at), iso(at), count),
    ).lastrowid
    for kind, rows in objects.items():
        store.add_objects(db, run_id, kind, list(rows.items()))
    db.commit()
    return run_id


def history(db, tenant_id: int, signins=(), audits=(), since: datetime | None = None) -> None:
    """Sign-ins and audit events in the activity history, read from ``since`` until now."""
    base, key = events.root(db), events.tenant_key(db, tenant_id, create=True)
    events.rebuild_daily(base, key, events.add_signins(base, key, list(signins)).days)
    events.add_audits(base, key, list(audits))
    lo, hi = int((since or ago(100)).timestamp()), int(NOW.timestamp())
    for source in ("signins", "audits"):
        events.save_coverage(db, tenant_id, events.Coverage(source, lo, hi))
    db.commit()


def signin(n: int, at: datetime, who: str, country: str, code: int = 0) -> dict:
    return _signin(n, iso(at), f"{who}@x.com", f"u-{who}", code, country=country)


def snapshot(db, tenant_id: int) -> TenantSnapshot:
    return TenantSnapshot(db, store.get_tenant(db, tenant_id))


# -- When --------------------------------------------------------------------------------------------------------


def test_a_time_is_shown_as_exactly_as_its_known():
    def when(at, exact="time", **more) -> str:
        return Happening(at, "mfa", "x", exact=exact, **more).when

    at, night = datetime(2026, 12, 23, 11, 20, tzinfo=UTC), datetime(2026, 12, 22, 2, tzinfo=UTC)
    assert when(at) == "23 Dec 2026, 11:20 UTC"
    assert when(at, DAY) == "23 Dec 2026"
    assert when(at, BY) == "On or before 23 Dec 2026"
    assert when(at, BETWEEN, since=night) == "Between 22 and 23 Dec 2026"
    assert when(at, BETWEEN, since=night - timedelta(days=30)) == "Between 22 Nov and 23 Dec 2026"
    assert when(at + timedelta(days=30), BETWEEN, since=night) == "Between 22 Dec 2026 and 22 Jan 2027"
    assert when(at, BETWEEN, since=at - timedelta(minutes=15)) == "23 Dec 2026, between 11:05 and 11:20"
    assert when(at, until=at + timedelta(days=2)) == "23 to 25 Dec 2026"
    with formatting.using(formatting.Display("America/New_York", "us")):
        assert when(night, DAY) == "Dec 22, 2026"  # a day stays that day in every time zone
        assert when(at, BETWEEN, since=night) == "Between Dec 21, 2026 and Dec 23, 2026"


# -- Who can read it ---------------------------------------------------------------------------------------------


def test_what_the_reader_cant_open_is_never_read_counted_or_named(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    history(db, alpha, [signin(1, ago(2), "ann", "GB")])
    read = []

    def source(key):
        def reads(ask):
            read.append(key)
            ask.counted[key] += 1
            yield Happening(ago(1), key, f"From {key}")

        return happenings.Source(f"what {key} has", reads, lambda ask: True)

    monkeypatch.setattr(happenings, "SOURCES", {k: source(k) for k in happenings.SOURCES})
    snap = snapshot(db, alpha)
    for ask in (
        lambda opens: happenings.person(snap, opens, ANN, ago(30), NOW),
        lambda opens: happenings.around(snap, opens, ANN, ago(1)),
        lambda opens: happenings.day(snap, opens, ago(1).date()),
    ):
        for key in happenings.SOURCES:
            read.clear()
            found = ask(key.__eq__)
            assert read == list(found.counted) == [e.report for e in found.events] == [key] and found.left_out
            assert (found.read, found.unread) == ([f"what {key} has"], [])
        read.clear()
        found = ask(lambda key: False)
        assert not read and not found.events and not found.counted and not found.read and not found.unread
        assert not ask(None).left_out and len(read) == len(happenings.SOURCES)  # nobody is reading


def test_every_source_is_from_a_report_there_is_and_its_events_say_so():
    assert set(happenings.SOURCES) <= set(data_reports.REPORTS)


def test_a_source_that_breaks_is_said_not_to_have_been_read(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    history(db, alpha, [signin(1, ago(2), "ann", "GB")])

    def broken(ask):
        ask.counted["half"] += 1
        yield Happening(ago(1), "mfa", "Half of it")
        raise ValueError("odd data")

    sources = {**happenings.SOURCES, "mfa": happenings.Source("MFA methods", broken, lambda ask: True)}
    monkeypatch.setattr(happenings, "SOURCES", sources)
    found = happenings.person(snapshot(db, alpha), None, ANN, ago(30), NOW)
    assert "MFA methods" in found.unread and "MFA methods" not in found.read
    assert found.counted == {"sign-ins": 1} and not [e for e in found.events if e.report == "mfa"]


# -- A day, and the days around a moment ---------------------------------------------------------------------------


def _busy(db, tenant_id: int) -> None:
    """Ann and Bob over two weeks: failures, a new country, a rule noticed by a nightly read, a phishing test."""
    guesses = [signin(100 + n, ago(4) + timedelta(minutes=n), "ann", "RU", 50126) for n in range(6)]
    usual = [signin(n, ago(n), who, "GB") for who, n in (("ann", 90), ("bob", 91), ("ann", 5), ("bob", 6))]
    history(db, tenant_id, [*usual, *guesses, signin(200, ago(4), "bob", "FR"), signin(201, ago(12), "ann", "ES")])
    rule = {"mailboxId": "u-ann", "mailbox": "ann@x.com", "displayName": "Copy", "isEnabled": True}
    run(db, tenant_id, "inbox_rules", ago(20), inbox_rule={})
    run(db, tenant_id, "inbox_rules", ago(4.5), inbox_rule={})
    run(db, tenant_id, "inbox_rules", ago(3.5), inbox_rule={"r1": rule})
    run(
        db,
        tenant_id,
        "phishing_training",
        ago(1),
        phishing_status={"status": {"state": "read"}},
        phishing_simulation={"s1": {"name": "Parcel", "launched": iso(ago(6)), "completed": iso(ago(3))}},
        phishing_result={
            "s1:a": {"simulation": "s1", "userId": "u-ann", "email": "Ann@x.com", "clicked": True, "reported": True},
            "s1:b": {"simulation": "s1", "userId": "u-bob", "email": "bob@x.com", "clicked": False},
        },
    )


def test_the_days_around_a_moment_have_one_persons_events_oldest_first(db, two_tenants):
    alpha, bravo = two_tenants
    _busy(db, alpha)
    found = happenings.around(snapshot(db, alpha), None, ANN, ago(4))
    assert [(e.when, e.title) for e in found.events] == [
        ("5 Oct 2026", "6 failed sign-ins from RU"),
        ("Between 5 and 6 Oct 2026", 'Inbox rule "Copy" first seen'),
        ("Between 3 and 6 Oct 2026", "Clicked the link in the phishing test Parcel"),
        ("Between 3 and 6 Oct 2026", "Reported the phishing test Parcel"),
    ]
    assert found.events[0].detail == "the last: Wrong user name or password"
    assert found.counted == {"sign-ins": 7}  # hers alone: the failures, and the usual one that isn't listed
    assert {"sign-ins", "inbox rules", "phishing tests"} == set(found.read) - {"audit log records", "admin changes"}
    assert "link clicks" in found.unread and not found.left_out
    longer = happenings.person(snapshot(db, alpha), None, ANN, ago(30), NOW)
    assert longer.events[0].title == "First sign-in from ES on record"
    assert not happenings.around(snapshot(db, bravo), None, ANN, ago(4)).events


def test_a_day_has_everyones_events_and_only_that_days(db, two_tenants):
    alpha, bravo = two_tenants
    _busy(db, alpha)
    found = happenings.day(snapshot(db, alpha), None, ago(4).date())
    assert {(e.who, e.title) for e in found.events} == {
        ("ann@x.com", "6 failed sign-ins from RU"),
        ("bob@x.com", "First sign-in from FR on record"),
        ("ann@x.com", 'Inbox rule "Copy" first seen'),
        ("Ann@x.com", "Clicked the link in the phishing test Parcel"),
        ("Ann@x.com", "Reported the phishing test Parcel"),
    }
    assert found.counted == {"sign-ins": 7}
    after = happenings.day(snapshot(db, alpha), None, ago(2).date())
    assert not after.events and after.counted == {}
    assert not happenings.day(snapshot(db, bravo), None, ago(4).date()).events


# -- When a policy was off -----------------------------------------------------------------------------------------


def _ca(n: str, at: datetime, activity: str, policy: str, props=()) -> dict:
    return ad.event(
        n,
        "Policy",
        activity,
        iso(at),
        ad.by_user(ad.ADMIN),
        [ad.target("Policy", policy.upper(), props=props, tid=policy)],
    )


def _state(new: str, old: str) -> list[dict]:
    return [ad.prop("ConditionalAccessPolicy", {"state": new}, {"state": old})]


def test_gaps_come_from_the_log_and_from_nightly_reads_where_it_has_no_record(db, two_tenants):
    alpha, bravo = two_tenants
    update, delete = "Update conditional access policy", "Delete conditional access policy"
    history(
        db,
        alpha,
        audits=[
            _ca("e1", ago(8.6), update, "p1", _state("disabled", "enabled")),
            _ca("e2", ago(8.5), update, "p1", _state("enabled", "disabled")),  # off for hours: no nightly read saw it
            _ca("e3", ago(5.5), delete, "p2"),  # the log doesn't say that it was on
            _ca("e4", ago(5.4), delete, "p3"),  # this one never was
            _ca("e5", ago(2.5), update, "p4", _state("enabled", "enabledForReportingButNotEnforced")),  # its first time
        ],
    )

    def night(at: datetime, defaults: bool, **states) -> None:
        policies = {k: {"displayName": k.upper(), "state": v} for k, v in states.items()}
        run(
            db,
            alpha,
            "conditional_access",
            at,
            ca_policy=policies,
            security_defaults={"security_defaults": {"isEnabled": defaults}},
        )

    report = "enabledForReportingButNotEnforced"
    night(ago(9), True, p1="enabled", p2="enabled", p3="disabled", p4=report, p5="enabled")
    night(ago(6), True, p1="enabled", p2="enabled", p3="disabled", p4=report, p5=report)
    night(ago(5), False, p1="enabled", p4=report, p5=report)
    night(ago(2), False, p1="enabled", p4="enabled", p5="enabled")

    def said(opens=None, days=30, tenant_id=alpha) -> list[tuple]:
        found = happenings.gaps(snapshot(db, tenant_id), opens, ago(days), NOW)
        return [(g.off.report, g.off.title, g.off.when, g.on and g.on.title, g.on and g.on.when) for g in found]

    first = ("admin-activity", "P1 turned off by admin@x.com", "1 Oct 2026, 02:36 UTC")
    logged = (*first, "P1 turned back on by admin@x.com", "1 Oct 2026, 05:00 UTC")
    nightly = ("conditional-access", "P5 set to report-only", "Between 30 Sep and 3 Oct 2026")
    fifth = (*nightly, "P5 turned back on", "Between 4 and 7 Oct 2026")
    second = ("admin-activity", "P2 deleted by admin@x.com", "4 Oct 2026, 05:00 UTC", None, None)
    defaults = ("conditional-access", "Security defaults turned off", "Between 3 and 4 Oct 2026", None, None)
    assert said() == [logged, fifth, second, defaults]
    assert said(days=1) == [second, defaults]  # still off then; the others were back on
    assert said("admin-activity".__eq__) == [logged]  # without the nightly reads, nobody knows that P2 was on
    from_nights = ("conditional-access", "P2 deleted", "Between 3 and 4 Oct 2026", None, None)
    assert said("conditional-access".__eq__) == [fifth, from_nights, defaults]
    assert said(lambda key: False) == [] == said(tenant_id=bravo)


# -- Has anyone been there before? ---------------------------------------------------------------------------------


@pytest.fixture
def abroad(db, two_tenants):
    """Alpha's week of sign-ins from three unusual countries, with an earlier record from ``since`` on."""
    alpha, bravo = two_tenants

    def seed(since: datetime) -> list[list]:
        week = [signin(1, ago(3), "ann", "FR"), signin(2, ago(3), "bob", "FR"), signin(3, ago(2), "cat", "NL")]
        week += [signin(4, ago(1), "dan", "NL"), signin(5, ago(1), "ann", "ES")]
        earlier = [signin(6, ago(20), "bob", "FR"), signin(7, ago(15), "eve", "FR")]
        history(db, alpha, [*week, *earlier], since=since)
        history(db, bravo, [signin(8, ago(25), "ann", "ES"), signin(9, ago(25), "cat", "NL")])  # another client's
        places = {f"{s['userId']}|{s['location']['countryOrRegion']}": s for s in week}
        run(
            db,
            alpha,
            "sign_ins",
            NOW,
            sign_in_status={"status": {"available": True, "days": 7, "since": iso(ago(7)), "signIns": 105}},
            sign_in_country={
                "GB": {"country": "GB", "succeeded": 100},
                **{c: {"country": c, "succeeded": 2} for c in ("FR", "NL", "ES")},
            },
            sign_in_location={
                key: {
                    "userId": s["userId"],
                    "user": s["userPrincipalName"],
                    "country": s["location"]["countryOrRegion"],
                    "succeeded": 1,
                    "lastSuccess": s["createdDateTime"],
                }
                for key, s in places.items()
            },
        )
        report = data_reports.build(db, store.get_tenant(db, alpha), "sign-ins", NOW)
        return next(s for s in report.sections if s.title == "Successful sign-ins from unusual countries")

    return seed


def test_unusual_countries_say_whether_anyone_had_been_there(abroad):
    table = abroad(ago(60))
    assert table.columns[:3] == ["Account", "Country", "Seen before"]
    assert [[str(c) for c in row[:3]] for row in table.rows] == [
        ["ann@x.com", "ES", "First time for anyone here"],
        ["cat@x.com", "NL", "First time for anyone here"],
        ["ann@x.com", "FR", "First time for them. 2 others here have"],
        ["dan@x.com", "NL", "First time for them. 1 other here has"],  # Cat, the day before
        ["bob@x.com", "FR", "Yes, on 19 Sep 2026"],
    ]
    assert table.intro.endswith('"Seen before" looks back to 10 Aug 2026, when the record starts.')


def test_a_clients_first_month_says_nothing_about_who_was_there_before(abroad):
    table = abroad(ago(25))
    assert len(table.rows) == 5 and {row[2] for row in table.rows} == {""}
    assert table.intro.endswith("a month of sign-ins to look back over. The record starts on 14 Sep 2026.")


def test_a_hole_in_the_record_is_said(db, two_tenants):
    alpha, _ = two_tenants
    history(db, alpha, [signin(1, ago(3), "ann", "FR")])
    assert happenings.been_before(db, alpha, ["FR"], ago(7), NOW).since == ago(100).date() == date(2026, 7, 1)
    assert not happenings.been_before(db, alpha, ["FR"], ago(7), NOW).missing
    cov = events.coverage(db, alpha, "signins")
    cov.lost.append([int(ago(50).timestamp()), int(ago(48).timestamp())])
    events.save_coverage(db, alpha, cov)
    assert happenings.been_before(db, alpha, ["FR"], ago(7), NOW).missing
