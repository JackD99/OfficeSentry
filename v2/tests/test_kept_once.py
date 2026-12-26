"""Lists the report library doesn't need by date (``retention.LATEST_ONLY`` and ``SNAPSHOT_ONLY``): never in the daily
history, gone when they should be, and a past day without them says so rather than "none"."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import carry_over, retention, state_history, store
from officesentry.snapshot import TenantSnapshot
from tests.test_state_history import _collect

ONCE = sorted(retention.LATEST_ONLY)
OURS = [*ONCE, *sorted(retention.SNAPSHOT_ONLY)]
WHO = "ann@x.com"


def _nights(db, tenant_id, kind, days):
    """A run each of so many days ago, each with a row of the list and one of an ordinary kind."""
    return [
        _collect(db, tenant_id, {kind: [(f"{ago}", {"who": WHO})], "plain": [("p", {"day": ago})]}, "a_source", ago)
        for ago in days
    ]


def _rows(db, tenant_id, kind, ago=None):
    as_of = None if ago is None else datetime.now(UTC) - timedelta(days=ago)
    rows = TenantSnapshot(db, store.get_tenant(db, tenant_id), as_of=as_of).objects("a_source", kind)
    return rows if rows is None else [r["_id"] for r in rows]


@pytest.mark.parametrize("kind", OURS)
def test_the_daily_history_never_has_them(db, two_tenants, kind):
    runs = _nights(db, two_tenants[0], kind, (3, 2))
    assert [r[0] for r in db.execute("SELECT kind FROM state_series")] == ["plain"]
    lines = [line for row in db.execute("SELECT data FROM state_packs") for line in store.pack_lines(row["data"])]
    assert lines and not any(WHO.encode() in line for line in lines)
    for run in runs:
        assert state_history.recorded(db, run) and state_history.verify_run(db, run) == []


@pytest.mark.parametrize("kind", ONCE)
def test_only_the_latest_good_collection_keeps_one(db, cfg, two_tenants, kind):
    alpha, bravo = two_tenants
    first, second = _nights(db, alpha, kind, (3, 2))
    _collect(db, alpha, {kind: [("half", {})]}, "a_source", 1, status="failed")
    paused = _nights(db, bravo, kind, (200,))  # a client nobody has read since keeps its last one
    assert retention.prune_superseded(db, dry_run=True) == 1
    assert len(store.run_objects(db, first, kind)) == 1  # only counted
    assert retention.apply(db, cfg)["superseded"] == 1
    assert store.run_objects(db, first, kind) == []
    assert [o["day"] for o in store.run_objects(db, first, "plain")] == [3]
    assert store.run_objects(db, second, kind) and store.run_objects(db, paused[0], kind)
    assert retention.apply(db, cfg)["superseded"] == 0


@pytest.mark.parametrize("kind", ONCE)
def test_an_earlier_day_without_one_is_not_a_none(db, two_tenants, kind):
    alpha = two_tenants[0]
    _nights(db, alpha, kind, (3, 1))
    assert _rows(db, alpha, kind) == ["1"]
    assert _rows(db, alpha, kind, ago=0) == ["1"]  # today, asked for by date
    for _ in range(2):  # the same before the daily pass as after it
        assert _rows(db, alpha, kind, ago=2) is None
        assert _rows(db, alpha, "plain", ago=2) == ["p"]
        retention.prune_superseded(db)


@pytest.mark.parametrize("kind", sorted(retention.SNAPSHOT_ONLY))
def test_a_day_whose_snapshot_went_is_not_a_none(db, two_tenants, kind):
    alpha = two_tenants[0]
    old, _new = _nights(db, alpha, kind, (3, 1))
    assert _rows(db, alpha, kind, ago=2) == ["3"]
    db.execute("DELETE FROM objects WHERE run_id = ?", (old,))
    assert _rows(db, alpha, "plain", ago=2) == ["p"]  # rebuilt from the daily history
    assert _rows(db, alpha, kind, ago=2) is None


@pytest.mark.parametrize("kind", OURS)
def test_a_day_that_found_nothing_at_all_is_a_none(db, two_tenants, kind):
    for ago in (3, 1):
        _collect(db, two_tenants[0], {}, "a_source", ago)
    assert _rows(db, two_tenants[0], kind, ago=2) == []


def test_a_client_with_none_of_them_has_none(db, two_tenants):
    kind = ONCE[0]
    _collect(db, two_tenants[0], {"plain": [("p", {})]}, "a_source", 1)
    assert _rows(db, two_tenants[0], kind) == [] == _rows(db, two_tenants[0], kind, ago=0)


def test_a_restore_does_not_bring_an_older_one_back(db, cfg, two_tenants):
    kind = ONCE[0]
    first, second = _nights(db, two_tenants[0], kind, (3, 2))
    carry_over.keep_longer(db, cfg, carry_over.kept_for(db, cfg))
    assert not store.run_objects(db, first, kind) and store.run_objects(db, second, kind)


@pytest.mark.parametrize(
    ("kind", "stays", "moves"),
    [
        (
            "team",
            {"displayName": "Sales"},
            ("activeChannels", "activeSharedChannels", "reportedGuests", "activeExternalUsers"),
        ),
        ("archive_size", {"name": "Ann"}, ("totalBytes", "itemCount", "deletedBytes")),
        ("weakness_device", {"name": "PC1"}, ("riskScore", "exposureLevel")),
        ("antivirus_state", {"deviceName": "PC1"}, ("signatureVersion",)),
    ],
)
def test_what_moves_every_night_makes_no_new_version(db, two_tenants, kind, stays, moves):
    runs = [
        _collect(db, two_tenants[0], {kind: [("x", {**stays, **dict.fromkeys(moves, night)})]}, "a_source")
        for night in (1, 2, 3)
    ]
    assert db.execute("SELECT COUNT(*) FROM state_versions").fetchone()[0] == 1
    for night, run in enumerate(runs, 1):
        assert state_history.find_object(db, run, kind, "x") == {**stays, **dict.fromkeys(moves, night)}


def test_no_list_is_in_two_places():
    kinds = [*retention.SIGNIN_KINDS, *retention.CALL_KINDS, *retention.LATEST_ONLY, *retention.SNAPSHOT_ONLY]
    assert len(kinds) == len(set(kinds)) == len(retention.UNRECORDED)
    assert not retention.UNRECORDED & state_history.VOLATILE.keys()
