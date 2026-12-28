"""What's kept of each alert, incident and Secure Score control since 2.29: only what the library's reports
use, and nothing odd from Microsoft gets stored or stops a collection."""

import json
from pathlib import Path

import pytest

from officesentry import defender, store
from officesentry.collectors.secure_score import AREAS, averages, marked
from officesentry.collectors.security_alerts import alert, incident
from officesentry.reports.specific import security_tables
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests import securitydata as sec
from tests.seed import seed_tenant

SENT = {
    "investigationState": "pendingApproval",
    "firstActivityDateTime": "2026-12-01T08:00:00Z",
    "mitreTechniques": ["T1566.002", "T1078", "T1566.002"],
    "threatDisplayName": "Trojan:Win32/Emotet",
    "threatFamilyName": "Emotet",
    "actorDisplayName": "Storm-0001",
    "detectionSource": "antivirus",
}
KEPT = {
    "investigation": "pendingApproval",
    "firstActivity": "2026-12-01T08:00:00Z",
    "techniques": ["T1566.002", "T1078"],
    "threat": "Trojan:Win32/Emotet",
    "family": "Emotet",
    "actor": "Storm-0001",
    "detector": "antivirus",
}
NOTHING = {**dict.fromkeys(KEPT), "techniques": []}


def test_an_alert_keeps_what_defender_did_and_what_it_recognised():
    kept = alert({"title": "Phish", **SENT, "comments": [{"comment": "Ann did it"}], "recommendedActions": "Advice"})
    assert {k: kept[k] for k in KEPT} == KEPT
    assert "Ann did it" not in json.dumps(kept) and "Advice" not in json.dumps(kept)


@pytest.mark.parametrize("odd", ["missing", None, 7, {"a": 1}, [], [None, 7, ""]])
def test_odd_details_leave_an_alert_without_them_but_say_it_was_read(odd):
    kept = alert({"title": "Phish"} if odd == "missing" else {"title": "Phish", **dict.fromkeys(SENT, odd)})
    assert {k: kept[k] for k in KEPT} == NOTHING  # each key is there, so it isn't one from before


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ({"category": "Execution", "categories": ["Impact"]}, "Execution"),
        ({"categories": ["Impact", "Execution"]}, "Impact"),  # once Microsoft stops sending the old one
        ({"category": None, "categories": None}, None),
        ({"categories": "Impact"}, None),
    ],
)
def test_the_kind_of_alert_outlives_the_field_microsoft_is_retiring(sent, kept):
    assert alert(sent)["category"] == kept


@pytest.mark.parametrize(
    ("sent", "kept"), [(0, 0), (100, 100), (None, None), ("90", None), (True, None), (101, None), (-1, None)]
)
def test_an_incidents_priority_is_a_number_from_0_to_100_or_nothing(sent, kept):
    assert incident({"priorityScore": sent})["priority"] == kept
    assert incident({})["priority"] is None


AVERAGE = {
    "basis": "TotalSeats",
    "averageScore": 48.09,
    "SeatSizeRangeLowerValue": "1",
    "SeatSizeRangeUpperValue": "100",
    "identityScore": 40.98,
    "identityScoreMax": 60.36,
    "appsScore": "a lot",
}


def test_averages_keep_each_area_and_not_the_figure_microsoft_does_not_explain():
    ((key, kept),) = averages({"averageComparativeScores": [AVERAGE, None, {"basis": None}, "odd"]})
    assert (key, kept["from"], kept["to"], kept["identity"], kept["identityMax"]) == (
        "TotalSeats",
        "1",
        "100",
        40.98,
        60.36,
    )
    assert kept["apps"] is None and kept["data"] is None and 48.09 not in kept.values()
    assert [averages(s) for s in ({}, {"averageComparativeScores": None}, {"averageComparativeScores": "odd"})] == [
        []
    ] * 3


def test_what_a_real_tenant_was_sent_is_read_and_put_in_words():
    entries = json.loads((Path(__file__).parent / "fixtures" / "live_tenant.json").read_text(encoding="utf-8"))[
        "entries"
    ]
    bodies = {e["url"]: e["body"] for e in entries if "/security/secureScore" in e.get("url", "")}
    latest = next(b["value"][0] for u, b in bodies.items() if u.endswith("secureScores?%24top=90"))
    kept = dict(averages(latest))
    assert kept.keys() == {"AllTenants", "TotalSeats"} and kept["TotalSeats"]["to"] == "100"
    assert all(kept["AllTenants"][area] is not None for area in AREAS)
    profiles = [p for u, b in bodies.items() if "ControlProfiles" in u for p in b["value"]]
    assert profiles and not any(marked(p["controlStateUpdates"]) for p in profiles)
    words = {t for p in profiles for t in security_tables._threats(p)}
    assert words and words <= set(security_tables.THREATS.values())
    assert {defender.words(p["tier"]) for p in profiles} <= security_tables.TIERS.keys()


def _update(state, when=None):
    return {"state": state, "updatedBy": "u1", "updatedDateTime": when, "comment": "Our reasons", "assignedTo": None}


@pytest.mark.parametrize(
    ("updates", "state"),
    [
        ([_update("Default")], None),
        ([_update("ignored", "2026-01-01T00:00:00Z"), _update("Default")], "ignored"),
        ([_update("thirdParty", "2026-05-01T00:00:00Z"), _update("ignored", "2026-01-01T00:00:00Z")], "thirdParty"),
        ([_update("ignored", "2026-01-01T00:00:00Z"), _update("Default", "2026-05-01T00:00:00Z")], None),  # taken back
        ([_update("ignored"), _update("reviewed")], "reviewed"),  # none has a date, so the last one
        ([], None),
        (None, None),
        ("odd", None),
        ([None, 7, {"state": 7}], None),
    ],
)
def test_a_mark_is_the_last_thing_said_about_a_control(updates, state):
    kept = marked(updates)
    assert (kept or {}).get("state") == state
    assert "Our reasons" not in json.dumps(kept)


def test_a_collection_stores_them(db, two_tenants, monkeypatch):
    profile = {**gd.SECURE_SCORE_PROFILES[0], "threats": ["Account Breach", None], "tier": "Core"}
    profile |= {"actionUrl": "https://entra.microsoft.com", "controlStateUpdates": [_update("ignored")]}
    score = {**gd.SECURE_SCORES[0], "averageComparativeScores": [AVERAGE]}
    monkeypatch.setattr(gd, "SECURE_SCORE_PROFILES", [profile, *gd.SECURE_SCORE_PROFILES[1:]])
    monkeypatch.setattr(gd, "SECURE_SCORES", [score, *gd.SECURE_SCORES[1:]])
    monkeypatch.setattr(sec, "ALERTS", [{**sec.ALERTS[0], **SENT}, *sec.ALERTS[1:]])
    monkeypatch.setattr(sec, "INCIDENTS", [{**sec.INCIDENTS[0], "priorityScore": 91}, *sec.INCIDENTS[1:]])
    seed_tenant(db, two_tenants[0])
    snap = TenantSnapshot(db, store.get_tenant(db, two_tenants[0]))
    held = {r["_id"]: r for r in snap.objects("secure_score", "secure_score_control_profile")}[profile["id"]]
    assert (held["threats"], held["tier"], held["actionUrl"]) == (
        ["Account Breach"],
        "Core",
        "https://entra.microsoft.com",
    )
    assert held["marked"] == {"state": "ignored", "by": "u1", "when": None}
    assert [a["_id"] for a in snap.objects("secure_score", "secure_score_average")] == ["TotalSeats"]
    first = {r["_id"]: r for r in snap.objects("security_alerts", "security_alert")}["a1"]
    assert {k: first[k] for k in KEPT} == KEPT
    assert {r["_id"]: r["priority"] for r in snap.objects("security_alerts", "security_incident")}["101"] == 91
