"""Quarantine and threats: quarantined mail counted per person, day and kind, release requests, and threats that
were released.

Exchange is simulated with ``responses`` (``tests/quarantinedata.py``), through a full seeded collection.
"""

import json
from datetime import UTC, datetime, timedelta

from officesentry import store
from officesentry.collectors import quarantine as collector
from officesentry.reports import data_reports, rollups
from tests import graphdata as gd
from tests import quarantinedata as qd
from tests import seed
from tests.seed import seed_tenant
from tests.test_collectors import SKUS

DENIED = (403, {"error": {"code": "Forbidden", "message": "Access denied."}})


def _seed(db, tenant_id, messages=qd.MESSAGES):
    answer = messages if isinstance(messages, tuple) else qd.quarantine(messages)
    seed_tenant(db, tenant_id, exchange={**gd.EXCHANGE, "Get-QuarantineMessage": answer})


def _report(db, tenant_id, now=None):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "quarantine", now=now or datetime.now(UTC))


def _table(report, title):
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, row, strict=True)) for row in section.rows]


def _flags(report, title):
    return next(s for s in report.sections if s.title == title).flags


def _tiles(report):
    return {t.label: t.value for t in report.tiles}


def _run(db, tenant_id):
    return store.latest_run(db, tenant_id, "quarantine")


def test_counts_by_kind_and_person_and_lists_what_needs_a_look(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    assert _run(db, alpha)["status"] == "succeeded"
    report = _report(db, alpha)
    assert report.unavailable is None and not report.notice

    # Ten messages in the last 30 days, one of them to two people.
    kinds = {r["Kind"]: (r["Messages"], r["People"]) for r in _table(report, "Quarantined by kind")}
    assert kinds == {
        "High confidence phishing": (2, 1),
        "Phishing": (4, 2),
        "Malware": (1, 1),
        "Spam": (2, 2),
        "Bulk mail": (1, 1),
        "Other": (1, 1),  # a kind Microsoft adds later still counts
    }
    ann, bob = _table(report, "Most targeted people")
    assert (ann["Person"], ann["Threats"], ann["Phishing"], ann["All"]) == ("ann@x.com", 5, 3, 7)
    assert (bob["Person"], bob["Threats"], bob["Spam and bulk"], bob["All"]) == ("bob@x.com", 2, 2, 4)

    waiting = _table(report, "Waiting for release")
    assert [(r["Requested for"], r["From"], r["Why it was held"]) for r in waiting] == [
        ("bob@x.com", "news@supplier.example", "Bulk mail"),
        ("ann@x.com", "invoices@supplier.example", "Phishing"),
    ]
    assert _flags(report, "Waiting for release") == ["low", "high"]
    # Released spam isn't a threat; Microsoft releasing its own mistake is listed but not flagged.
    released = _table(report, "Phishing and malware released")
    assert [(r["Released to"], r["Released by"]) for r in released] == [
        ("bob@x.com", "An admin or the recipient"),
        ("ann@x.com", "Microsoft (wrong verdict)"),
    ]
    assert _flags(report, "Phishing and malware released") == ["medium", None]
    assert _tiles(report) == {
        "Waiting for release": 2,
        "Phishing and malware": 7,
        "People targeted": 2,
        "Threats released": 1,
        "All quarantined": 11,
    }
    assert "<svg" in report.chart


def test_never_keeps_subjects_or_senders_of_ordinary_messages(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    run = _run(db, alpha)["id"]
    kinds = ("quarantine_person", "quarantine_message", "quarantine_status")
    stored = json.dumps([store.run_objects(db, run, kind) for kind in kinds])
    assert "Private subject" not in stored and "mail.example" not in stored
    assert "offers@spam.example" not in stored
    # The sender of a message somebody asked for, or that was released as phishing or malware, and of no other.
    assert {(m["sender"], m["state"]) for m in store.run_objects(db, run, "quarantine_message")} == {
        ("news@supplier.example", "requested"),
        ("invoices@supplier.example", "requested"),
        ("scan@copier.example", "released"),
        ("hr@partner.example", "released"),
        ("bank@phish.example", "denied"),
    }


def test_reads_every_page_and_says_when_it_stops_short(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(seed, "PAGE", 1000)  # one answer per page asked for
    monkeypatch.setattr(collector, "PAGE", 3)
    _seed(db, alpha)
    assert _tiles(_report(db, alpha))["All quarantined"] == 11
    calls = db.execute(
        "SELECT calls FROM run_requests WHERE run_id = ? AND endpoint = 'Exchange Get-QuarantineMessage'",
        (_run(db, alpha)["id"],),
    ).fetchone()["calls"]
    assert calls == 4  # three full pages and one of a single message

    bravo = two_tenants[1]
    monkeypatch.setattr(collector, "MAX_PAGES", 2)
    _seed(db, bravo)
    assert _run(db, bravo)["status"] == "partial"
    report = _report(db, bravo)
    assert _tiles(report)["All quarantined"] == 7 and "oldest days may be short" in report.notice


def test_a_message_listed_once_per_recipient_counts_each_and_shows_once(db, two_tenants):
    alpha, _ = two_tenants
    each = [qd.message(1, who, "Phish", 2, "REQUESTED") for who in ("ann@x.com", "bob@x.com")]
    _seed(db, alpha, each)
    report = _report(db, alpha)
    (row,) = _table(report, "Waiting for release")
    assert row["Requested for"].parts == ("ann@x.com", "bob@x.com")
    assert _tiles(report)["All quarantined"] == 2


def test_counts_stay_when_messages_leave_the_quarantine(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    left = [m for m in qd.MESSAGES if m["Type"] != "HighConfPhish"] + [qd.message(12, "bob@x.com", "Phish", 0.5)]
    _seed(db, alpha, left)
    assert _tiles(_report(db, alpha))["Phishing and malware"] == 8  # the one deleted still counts, once
    # Nothing older than the window is kept.
    assert _tiles(_report(db, alpha, datetime.now(UTC) + timedelta(days=40)))["All quarantined"] == 0


def test_an_expired_request_is_not_waiting(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha, [qd.message(1, "ann@x.com", "Phish", 3, "REQUESTED", kept=15)])
    assert _tiles(_report(db, alpha))["Waiting for release"] == 1
    assert _tiles(_report(db, alpha, datetime.now(UTC) + timedelta(days=13)))["Waiting for release"] == 0


def test_an_unreadable_quarantine_is_never_a_reassuring_zero(db, two_tenants):
    alpha, bravo = two_tenants
    _seed(db, alpha, DENIED)
    assert _run(db, alpha)["status"] == "partial"
    assert "Access denied" in _report(db, alpha).unavailable

    # After a good night, the counts it had stay, and what's waiting now isn't known.
    _seed(db, bravo)
    _seed(db, bravo, DENIED)
    report = _report(db, bravo)
    assert "wasn't readable last time" in report.notice
    tiles = {t.label: (t.value, t.tone) for t in report.tiles}
    assert tiles["Waiting for release"] == ("Not read", None) == tiles["Threats released"]
    assert tiles["All quarantined"][0] == 11
    rollup = rollups.build(db, db.execute("SELECT * FROM tenants").fetchall(), "quarantine")
    row = next(r for r in rollup.rows if r.tenant["id"] == bravo)
    assert row.values["c:Waiting for release"] == "Not read"


def test_an_empty_quarantine_is_good_news(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha, [])
    report = _report(db, alpha)
    assert report.unavailable is None and report.chart == ""
    assert {t.label: t.tone for t in report.tiles}["Waiting for release"] == "ok"
    assert all(not s.rows and s.empty for s in report.sections)


def test_unavailable_before_collection_and_without_exchange(db, two_tenants):
    alpha, bravo = two_tenants
    assert "hasn't been collected" in _report(db, bravo).unavailable
    no_exchange = [{**SKUS[0], "servicePlans": [{"servicePlanName": "AAD_PREMIUM", "provisioningStatus": "Success"}]}]
    seed_tenant(db, alpha, skus=no_exchange)
    assert _report(db, alpha).unavailable == "This tenant has no Exchange Online licence."
