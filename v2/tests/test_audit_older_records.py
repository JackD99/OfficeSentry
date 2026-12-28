"""Bringing the add-on's records from before 2.27 in line with what's stored now (``auditlog/older.py``)."""

import json
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import events, gate, worker
from officesentry.adminlogs import entries
from officesentry.auditlog import older, operations
from officesentry.db import connect
from tests.auditdata import _ex, _params, _sp
from tests.test_audit_stored_fields import MARK, _everything_in, _one_of_each
from tests.test_restore_clean_up import _by_command, command  # noqa: F401 (a fixture)
from tests.test_restoring import install  # noqa: F401 (a fixture)

SPAN = (datetime(2026, 1, 1, tzinfo=UTC), datetime(2030, 1, 1, tzinfo=UTC))


def _as_before(record: dict, n: int, month: int) -> events.Activity:
    """An event as 2.26 stored it: the whole record without email subjects, and every setting in an audit
    setting's text."""

    def without_subjects(value):
        if isinstance(value, dict):
            return {k: without_subjects(v) for k, v in value.items() if k.lower() != "subject"}
        return [without_subjects(v) for v in value] if isinstance(value, list) else value

    op = operations.OPERATIONS[record["Operation"].lower()]
    summary = operations.summary(record, op)
    if op.group == "audit":
        pairs = sorted((p["Name"].lower(), str(p.get("Value"))) for p in record["Parameters"] if isinstance(p, dict))
        summary = "; ".join(f"{k} {v}" for k, v in pairs if k != "identity")[:300]
    ts = int(datetime(2026, month, 5, 9, tzinfo=UTC).timestamp()) + n
    who, owner, about = operations.actor(record), "ceo@contoso.com", f"thing {n}"
    return events.Activity(
        f"{record['Id']}-{month}", ts, op.name, who, owner, about, "192.0.2.1", summary, "", without_subjects(record)
    )


@pytest.fixture
def old(db, two_tenants):
    """Three months of older events for two clients, each with the mark all through it."""
    base = events.root(db)
    each = [r for found in _one_of_each().values() for r in found]
    for tenant_id in two_tenants:
        key = events.tenant_key(db, tenant_id, create=True)
        for month in (7, 8, 9):
            kept = [_as_before(r, n, month) for n, r in enumerate(each)]
            events.add_activity(base, key, kept, [("2026-07-05", "sam@contoso.com", "FileSyncDownloadedFull", 4)], "b")
    db.commit()
    return len(each) * 6


def _all(db, tenants, records=False):
    return [a for t in tenants for a in events.activity_between(db, t, *SPAN, records=records)]


def _facts(found):
    return [(a.id, a.ts, a.operation, a.actor, a.owner, a.object, a.ip, a.attention) for a in found]


def _said(db):
    rows = db.execute("SELECT action, detail FROM audit_log WHERE action LIKE 'addon_records%' ORDER BY id")
    return [tuple(r) for r in rows]


def test_older_records_become_what_is_stored_now_and_no_event_goes(db, cfg, two_tenants, old):
    before = _all(db, two_tenants, records=True)
    assert len(before) == old and MARK in _everything_in(cfg.data_dir)

    assert older.run(db) is True
    after = _all(db, two_tenants, records=True)
    assert _facts(after) == _facts(before)  # every event is there, with who, what and when as they were
    assert [a.record for a in after] == [operations.stored(a.record) for a in before]
    assert MARK not in _everything_in(cfg.data_dir)
    # Nor in what the files still hold of the pages as they were.
    assert not any(MARK.encode() in p.read_bytes() for p in (cfg.data_dir / "events").rglob("*") if p.is_file())
    for a, b in zip(after, before, strict=True):
        if operations.group(a.operation) != "audit" and a.operation != "UpdateInboxRules":
            assert a.summary == b.summary
    counts = [events.activity_counts(db, t, "2026-01-01", "2026-12-31") for t in two_tenants]
    assert all(len(c) == 1 for c in counts)
    assert _said(db) == [
        ("addon_records_counted", f"{old} of {old} stored events to bring up to date; none will be deleted"),
        ("addon_records_updated", f"{old} stored events brought up to date, none deleted"),
    ]


def test_counting_changes_nothing(db, two_tenants, old):
    before = _all(db, two_tenants, records=True)
    assert older.count(db) == older.Count(events=old, change=old)
    assert _all(db, two_tenants, records=True) == before


def test_everything_is_counted_before_anything_changes(db, two_tenants, old, monkeypatch):
    seen = []
    real = older._file

    def spy(path, rewrite):
        seen.append(rewrite)
        return real(path, rewrite)

    monkeypatch.setattr(older, "_file", spy)
    assert older.run(db)
    assert seen[:3] == [False] * 3 and seen[3:6] == [True] * 3


@pytest.mark.parametrize("stop_after", [1, 7, 40])
def test_an_interrupted_pass_carries_on(db, cfg, two_tenants, old, monkeypatch, stop_after):
    """The worker is killed part way through, between two records' batches, and starts again."""
    monkeypatch.setattr(older, "BATCH", 5)
    real, calls = older._as_now, []

    class Killed(BaseException):
        pass

    def dies(*args):
        calls.append(1)
        if older.state(db) and len(calls) > old + stop_after:  # after the count
            raise Killed
        return real(*args)

    monkeypatch.setattr(older, "_as_now", dies)
    before = _facts(_all(db, two_tenants))
    with pytest.raises(Killed):
        older.run(db)
    monkeypatch.setattr(older, "_as_now", real)
    again = connect(cfg.db_path)  # as a new worker would
    try:
        assert older.run(again) is True
    finally:
        again.close()
    assert _facts(_all(db, two_tenants)) == before
    assert MARK not in _everything_in(cfg.data_dir)
    assert len(_said(db)) == 2


def test_a_file_in_trouble_waits_for_tomorrow(db, cfg, two_tenants, old, monkeypatch):
    real = older._file

    def busy(path, rewrite):
        if rewrite and path.stem == "2026-08":
            raise sqlite3.OperationalError("database is locked")
        return real(path, rewrite)

    monkeypatch.setattr(older, "_file", busy)
    assert older.run(db) is False
    assert set(older.state(db)["done"]) == {"2026-07", "2026-09"} and "finished" not in older.state(db)
    monkeypatch.setattr(older, "_file", real)
    assert older.run(db) is True
    assert MARK not in _everything_in(cfg.data_dir)


def test_a_record_that_cant_be_read_is_left_and_said(db, two_tenants, old):
    path = events.root(db) / "activity" / "2026-07.db"
    with sqlite3.connect(path) as file:
        file.execute("UPDATE activity SET detail = X'00' WHERE ts = (SELECT MIN(ts) FROM activity)")
    file.close()
    assert older.run(db) is True
    assert _said(db)[-1][1].endswith("; 2 couldn't be read and were left as they were")
    assert len(_all(db, two_tenants)) == old


def test_the_daily_pass_does_it_once(db, cfg, two_tenants, old, monkeypatch):
    worker._daily(db, cfg)
    assert older.state(db)["finished"]
    monkeypatch.setattr(older, "_file", lambda *a, **k: pytest.fail("it was already done"))
    worker._daily(db, cfg)
    assert len(_said(db)) == 2


def test_an_install_without_the_addon_says_nothing(db, two_tenants):
    assert older.run(db) is True
    assert _said(db) == []


def test_an_audit_setting_keeps_the_values_its_text_shows(db, two_tenants):
    record = _ex(1, datetime(2026, 7, 5, 9), "Set-OrganizationConfig", "a@contoso.com",
                 Parameters=_params(AuditDisabled="True", Other="VALUE"))  # fmt: skip
    file = _sp(2, datetime(2026, 7, 5, 9), "FileDeleted", "a@contoso.com")
    key = events.tenant_key(db, two_tenants[0], create=True)
    events.add_activity(events.root(db), key, [_as_before(record, 1, 7), _as_before(file, 2, 7)], [], "b")
    assert older.count(db) == older.Count(events=2, change=1)  # the file's record is as it would be stored now
    assert older.run(db)
    shown = {a.operation: a.summary for a in _all(db, two_tenants)}
    assert shown["Set-OrganizationConfig"] == "auditdisabled True; other changed"
    assert "VALUE" not in json.dumps([a.record for a in _all(db, two_tenants, records=True)])


def test_nothing_is_left_beside_the_rows_when_events_came_out_of_order(db, two_tenants, monkeypatch):
    """A file whose pages were split as events came in keeps pieces of rows that have moved."""
    now, order = datetime.now(UTC).replace(microsecond=0), sorted(range(6000), key=lambda n: n * 7919 % 6007)
    base, key = events.root(db), events.tenant_key(db, two_tenants[0], create=True)
    with monkeypatch.context() as was:
        was.setattr(operations, "stored", lambda record: record)
        for i in range(0, len(order), 200):
            kept = []
            for n in order[i : i + 200]:
                name = "Set-AdminAuditLogConfig"
                record = _ex(n, now.replace(tzinfo=None), name, "a@c.com", Parameters=_params(Other="x" * (n % 200)))
                ts = int((now - timedelta(minutes=n % 2000)).timestamp())
                kept.append(
                    events.Activity(record["Id"], ts, name, "a@c.com", "", "o", "", f"other MARKED{n}", "", record)
                )
            events.add_activity(base, key, kept, [], f"b{i}")

    def held():
        return sum(p.read_bytes().count(b"MARKED") for p in base.rglob("*") if p.is_file())

    assert held()
    assert older.run(db)
    assert not held()


def test_the_admin_changes_kept_beside_them_are_left_alone(db, two_tenants, old):
    key = events.tenant_key(db, two_tenants[0], create=True)
    at = int(datetime(2026, 7, 5, 9, tzinfo=UTC).timestamp())
    kept = entries.Entry("one", at, "Exchange", "Set-CASMailbox", "", "sam@contoso.com", "ann@contoso.com")
    entries.add(events.root(db), "adminrecords", key, [kept])
    path = events.root(db) / "adminrecords" / "2026-07.db"
    before = path.read_bytes()
    assert older.run(db) and path.read_bytes() == before


@pytest.mark.parametrize("way", ["portal", "command"])
def test_after_a_restore_it_looks_again(command, db, two_tenants, old, tmp_path, way):  # noqa: F811
    """A backup can say it was done and bring back a month from before that."""
    base = events.root(db)
    shutil.copytree(base / "activity", tmp_path / "before")
    facts = _facts(_all(db, two_tenants))
    worker._daily(db, command.own)
    assert older.state(db)["finished"]
    name = command.backup()
    if way == "portal":
        assert command.restore(name)["state"] == "done"
    else:
        _by_command(command, name)
    assert older.state(db) == {}
    for path in (base / "activity").iterdir():
        path.unlink()
    shutil.copytree(tmp_path / "before", base / "activity", dirs_exist_ok=True)
    assert MARK in _everything_in(base)
    if way == "portal":  # nothing changes until somebody has looked the restore over
        worker._daily(db, command.own)
        assert older.state(db) == {}
        gate.let_go(command.cfg.data_dir)
    worker._daily(db, command.own)
    assert older.state(db)["finished"] and MARK not in _everything_in(base)
    assert _facts(_all(db, two_tenants)) == facts


def test_a_restore_with_nothing_to_change_says_nothing(command, db, two_tenants, old):  # noqa: F811
    assert older.run(db)
    said = _said(db)
    _by_command(command, command.backup())
    assert older.state(db) == {} and older.run(db) and older.state(db)["finished"]
    assert _said(db) == said
