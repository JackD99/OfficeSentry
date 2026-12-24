"""The copy of the activity log in cloud storage (cloud_log.py), read back with ``cloud-log`` (cloud_log_reader.py),
against stand-in storage (fake_s3.py, fake_azure.py)."""

import csv
import getpass
import io
import json
import shutil
import sqlite3
import time

import pyrage
import pytest

from officesentry import __main__ as cli
from officesentry import (
    activity_log,
    backup_copies,
    backup_signing,
    cloud_backups,
    cloud_log,
    cloud_log_reader,
    gate,
    portal_alerts,
    s3,
    schedule,
    secret_text,
    tasks,
)
from officesentry import (
    db as db_module,
)
from tests.test_backup_copies import worker  # noqa: F401 (a fixture)
from tests.test_cloud_backups import DAY, Clock, cloud, new_cloud, storage_kind, timedelta  # noqa: F401 (fixtures)
from tests.test_cloud_restore import ANSWERS

MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)


class Log:
    """An install with the copy turned on, a minute at a time."""

    def __init__(self, cloud, tmp_path, monkeypatch, capsys):  # noqa: F811
        self.cloud, self.db, self.own, self.storage = cloud, cloud.db, cloud.own, cloud.storage
        self.tmp_path, self.patch, self.capsys = tmp_path, monkeypatch, capsys
        monkeypatch.setattr(cloud_log, "datetime", Clock)
        monkeypatch.setattr(db_module, "utcnow", lambda: schedule.iso(Clock.at))
        self.db.execute("DELETE FROM audit_log")

    def write(self, action="tenant_updated", who="boss", tenant=None, detail="", ip="203.0.113.9"):
        self.db.execute(
            "INSERT INTO audit_log (ts, username, action, tenant_id, detail, ip) VALUES (?, ?, ?, ?, ?, ?)",
            (schedule.iso(Clock.at), who, action, tenant, detail, ip),
        )

    def switch(self, on=True):
        self.write("backup_cloud_log_on" if on else "backup_cloud_log_off")
        cloud_log.switch(self.db, on)

    def minute(self, after=MINUTE):
        """The worker's next minute. Returns the errors of what it did."""
        Clock.at += after
        cloud_log._queue(schedule.TickContext(None, self.db, self.cloud.vault, self.own, Clock.at))
        tasks.drain(None, self.db, self.cloud.vault, self.own)
        rows = self.db.execute("DELETE FROM tasks WHERE status IN ('failed', 'succeeded') RETURNING error").fetchall()
        return [r[0] for r in rows if r[0]]

    @property
    def state(self):
        return self.cloud.state.get("log") or {}

    @property
    def files(self):
        return self.storage.names("/log/")

    def opened(self, key):
        """What's in a file, for the holder of the recovery key."""
        text = pyrage.decrypt(
            self.storage.objects[key][0]["data"], [pyrage.x25519.Identity.from_str(self.cloud.recovery)]
        )
        return json.loads(text)

    def sent(self):
        """Every entry in the storage: (action, detail)."""
        return [(e[3], e[6]) for key in self.files for e in self.opened(key)["entries"]]

    def told(self):
        """What's waiting to be sent to Administrators."""
        return str((portal_alerts._load(self.db, self.own) or {}).get("pending", ""))

    def read(self, *more, check=None, days="", hidden=()):
        """``cloud-log`` with the note's answers. Returns the CSV's rows, and what it said."""
        answers = iter(
            [
                *ANSWERS[self.storage.kind],
                backup_signing.signer(self.own).public if check is None else check,
                days,
                *more,
            ]
        )
        secret = iter([self.storage.secret, self.cloud.recovery, *hidden])
        self.patch.setattr("builtins.input", lambda prompt="": next(answers))
        self.patch.setattr(getpass, "getpass", lambda prompt="": next(secret))
        self.patch.setattr(cloud_log_reader, "datetime", Clock)
        out = self.tmp_path / f"log-{Clock.at:%d%H%M%S}.csv"
        self.capsys.readouterr()
        elsewhere = type("Cfg", (), {"backup_signing_keys": [], "tenant_keys_file": None})  # any computer
        why = ""
        try:
            cli.cmd_cloud_log(type("Args", (), {"file": str(out)}), elsewhere)
        except SystemExit as exc:
            why = str(exc)
        assert not list(answers) and not list(secret)
        rows = list(csv.DictReader(io.StringIO(out.read_text(encoding="utf-8-sig")))) if out.exists() else []
        return rows, " ".join((self.capsys.readouterr().out + why).split())


@pytest.fixture
def log(cloud, tmp_path, monkeypatch, capsys):  # noqa: F811
    """The copy is on, in storage that has been there a while."""
    made = Log(cloud, tmp_path, monkeypatch, capsys)
    monkeypatch.setattr(cloud_log, "_waiting", None)
    assert cloud.night() == []
    made.switch()
    assert made.minute() == [] and len(made.files) == 1
    return made


def actions(rows):
    return [r["Action"] for r in rows]


def test_new_entries_go_within_a_minute_locked_and_for_the_recovery_key_alone(log, two_tenants):
    log.write(tenant=two_tenants[0], detail="name 'A' -> 'Zebra Ltd'")
    log.minute()
    assert len(log.files) == 2 and log.minute() == [] and len(log.files) == 2  # nothing new, nothing sent
    facts = log.opened(log.files[-1])
    assert facts["entries"][0][2:] == ["boss", "tenant_updated", "Alpha Ltd", "203.0.113.9", "name 'A' -> 'Zebra Ltd'"]
    for key in log.files:
        (version,) = log.storage.objects[key]
        assert version["locked"] >= Clock.at + 89 * DAY
        for opener in cloud_backups.openers(log.own):
            with pytest.raises(pyrage.DecryptError):
                pyrage.decrypt(version["data"], [opener])
    assert b"Zebra" not in log.storage.everything()
    rows, said = log.read()
    assert actions(rows) == ["backup_cloud_log_on", "tenant_updated"] and "Nothing is missing" in said
    assert rows[1]["Client"] == "Alpha Ltd" and rows[1]["Time (UTC)"] and rows[1]["Copy"] == "1"


def test_its_off_until_somebody_turns_it_on(cloud, tmp_path, monkeypatch, capsys):  # noqa: F811
    off = Log(cloud, tmp_path, monkeypatch, capsys)
    cloud.night()
    off.write()
    assert off.minute() == [] and off.files == [] and off.state == {}


def test_new_storage_waits_a_day_for_the_log_too(new_cloud, tmp_path, monkeypatch, capsys):  # noqa: F811
    log = Log(new_cloud, tmp_path, monkeypatch, capsys)
    new_cloud.night()
    log.switch()
    log.write("first_day")
    for _ in range(3):
        log.minute(HOUR)
    assert log.files == []
    log.minute(DAY)
    assert log.sent() == [("backup_cloud_log_on", ""), ("first_day", "")]


def test_other_storage_gets_all_of_it_after_its_own_day(log):
    log.write("before")
    log.minute()
    log.cloud.connect()
    first = {k.split("/")[0] for k in log.files}
    log.db.execute("UPDATE backup_destinations SET folder = 'officesentry-0badcafe', change = 'x'")
    log.write("in between")
    log.minute()
    log.cloud.minute()
    assert {k.split("/")[0] for k in log.files} == first and log.state["on"]
    log.minute(DAY)
    log.cloud.minute()
    log.minute()
    there = [e[3] for k in log.files if "0badcafe" in k for e in log.opened(k)["entries"]]
    assert there == ["backup_cloud_log_on", "before", "in between"]


def test_a_lockdown_doesnt_stop_it_and_a_restore_does(log):
    gate.close(log.own.data_dir, gate.LOCKDOWN, "boss")
    assert "cloud_log" in gate.open_jobs(log.own.data_dir) and "cloud_log" in gate.open_tasks(log.own.data_dir)
    log.write("lockdown_started")
    log.minute()
    assert log.sent()[-1] == ("lockdown_started", "")
    gate.close(log.own.data_dir, gate.RESTORE, "boss")
    assert gate.open_jobs(log.own.data_dir) == () and gate.open_tasks(log.own.data_dir) == ()


def test_turning_it_off_sends_what_led_up_to_it_and_tells_everyone(log):
    log.write("something_bad")
    log.switch(False)
    log.minute()
    log.write("afterwards")
    log.minute()
    log.minute()
    assert [a for a, _ in log.sent()] == ["backup_cloud_log_on", "something_bad", "backup_cloud_log_off"]
    assert log.state == {"on": False, "untold": []}
    told = log.told()
    assert (
        "The copy of the activity log in cloud storage was turned off" in told and "by boss, from 203.0.113.9" in told
    )
    # On again is another chain, from then.
    log.switch()
    log.minute()
    assert [a for a, _ in log.sent()].count("something_bad") == 1 and len({k.split("/")[2] for k in log.files}) == 2


def test_the_portal_switching_it_off_in_the_database_alone_is_told_too(log):
    Clock.at += HOUR
    cloud_log.switch(log.db, False)
    log.minute()
    told = log.told()
    assert "was turned off" in told and "doesn't say who did it" in told


def test_turning_cloud_backups_off_turns_it_off_and_says_so(log):
    cloud_backups.disconnect(log.db)
    log.minute()
    assert "Cloud backups were turned off, and the activity log copy with them" in log.told()
    log.cloud.connect()
    log.cloud.dont_wait()
    log.cloud.minute()
    log.write()
    log.minute()
    assert len(log.files) == 1 and not log.state  # storage connected later is asked about again


def test_an_entry_that_counts_goes_again_when_its_hour_is_over(log):
    def fail():
        db_module.audit_counted(log.db, "login_failed_unknown", "198.51.100.7")

    log.patch.setattr(db_module, "datetime", Clock)
    fail()
    log.minute()
    for _ in range(4):
        fail()
        log.minute()
    assert log.sent()[1:] == [("login_failed_unknown", "1 attempt")]
    log.minute(HOUR)
    assert log.sent()[1:] == [("login_failed_unknown", "1 attempt"), ("login_failed_unknown", "5 attempts")]
    log.minute(HOUR)
    assert len(log.sent()) == 3 and log.state["counted"] == []
    rows, said = log.read()
    assert [r["Note"] for r in rows] == ["", "", "Copied again: it had changed"] and "Nothing is missing" in said


def test_what_looks_like_a_secret_doesnt_go(log):
    log.write(detail="client secret: hunter2hunter2 for jo@contoso.example at 203.0.113.1, os_" + "x" * 44)
    log.write(detail="Authorization: Bearer abcdefghijkl123456 " + "A1b2" * 12)
    log.minute()
    (first, second) = [d for _, d in log.sent()[1:]]
    assert "hunter2" not in first and "jo@contoso.example at 203.0.113.1" in first and "x" * 44 not in first
    assert "abcdefghijkl" not in second and "A1b2" not in second


@pytest.mark.parametrize("piece", ["a-", "token-", "eyJaaaaaaaa-", "-----BEGIN A-----", "password: "])
def test_looking_for_secrets_takes_no_longer_whatever_the_text(piece):
    began = time.process_time()
    secret_text.without_secrets((piece * 20_000)[:20_000])
    assert time.process_time() - began < 3


def test_a_long_log_goes_in_several_files_and_a_deleted_client_is_said(log, monkeypatch):
    monkeypatch.setattr(cloud_log, "ENTRIES", 4)
    for n in range(10):
        log.write(f"n{n}", tenant=999 if n == 0 else None)
    log.minute()
    assert len(log.files) == 4 and [a for a, _ in log.sent()][1:] == [f"n{n}" for n in range(10)]
    assert log.opened(log.files[1])["entries"][0][4] == "deleted client #999"
    monkeypatch.setattr(cloud_log, "ENTRIES", 5_000)
    monkeypatch.setattr(cloud_log, "CHARACTERS", 1_000)
    for _ in range(3):
        log.write(detail="word " * 150)
    log.minute()
    assert [len(log.opened(k)["entries"]) for k in log.files[4:]] == [1, 1, 1]


def test_storage_thats_down_is_tried_every_hour_and_told_after_three(log):
    log.storage.down = True
    log.write("waited")
    assert len(log.minute()) == 1 and log.minute() == []
    assert not log.cloud.health().summary.startswith("The activity log")
    log.minute(HOUR)
    log.minute(HOUR)
    found = log.cloud.health()
    assert found.status == "warn" and "activity log isn't being copied" in found.summary
    assert "activity log isn't being copied" in log.cloud.health(log.cloud.cfg).summary  # the portal's page too
    log.storage.down = False
    log.minute(HOUR)
    assert log.sent()[-1] == ("waited", "") and log.state["fails"] == 0


# -- What somebody in control of the server does to the log -------------------------------------------------------


def test_entries_taken_out_of_the_log_are_told_and_the_copy_still_has_them(log):
    log.write("bad_thing")
    log.minute()
    log.db.execute("DELETE FROM audit_log WHERE action = 'bad_thing'")
    log.write("innocent")  # with the number the other had
    Clock.at += HOUR
    log.minute()
    assert "already copied to the cloud were changed" in log.told()
    log.minute()
    assert log.told().count("already copied to the cloud were changed") == 1
    rows, said = log.read()
    assert actions(rows) == ["backup_cloud_log_on", "bad_thing", "innocent"]
    assert [r["Copy"] for r in rows] == ["1", "1", "2"] and "A new copy starts" in said
    assert "1 entry copied more than once" in said


def test_its_told_once_even_if_the_storage_is_down(log):
    log.write("bad_thing")
    log.minute()
    log.db.execute("DELETE FROM audit_log WHERE action = 'bad_thing'")
    log.storage.down = True
    for _ in range(3):
        log.minute(HOUR)
    log.storage.down = False
    log.minute(HOUR)
    assert log.told().count("already copied to the cloud were changed") == 1 and log.state["fails"] == 0
    assert [a for a, _ in log.sent()].count("backup_cloud_log_on") == 2


def test_nobody_can_have_months_sent_again_every_minute_or_an_hour_with_nothing_sent(log):
    log.minute(HOUR)
    for n in range(5):
        log.write(f"n{n}")
        log.minute()
        log.db.execute("DELETE FROM audit_log WHERE action = ?", (f"n{n}",))
    log.minute()
    sent = [a for a, _ in log.sent()]
    assert set(sent) == {"backup_cloud_log_on", *(f"n{n}" for n in range(5))}
    assert sent.count("backup_cloud_log_on") == 2  # everything went again once
    assert log.told().count("already copied to the cloud were changed") == 5
    log.minute(HOUR)  # and what's owed goes when the hour is over
    assert [a for a, _ in log.sent()].count("backup_cloud_log_on") == 3 and not log.state["owed"]


def numbered(log, number, action="planted", ts=None, who="boss", detail=""):
    log.db.execute(
        "INSERT INTO audit_log (id, ts, username, action, detail) VALUES (?, ?, ?, ?, ?)",
        (number, ts or schedule.iso(Clock.at), who, action, detail),
    )


@pytest.mark.parametrize("number", [2**63 - 1, 5_000_000])
def test_an_entry_with_a_number_far_above_doesnt_stop_the_copy(log, number):
    after = log.state["after"]
    numbered(log, number)
    log.write("same_minute")
    log.minute()
    assert "numbers Office Sentry never gives" in log.told() and str(number) in log.told()
    for n in range(3):
        log.write(f"later{n}")
        log.minute()
    assert log.minute() == [] and log.state["after"] == after
    assert sorted(a for a, _ in log.sent()) == sorted(
        ["backup_cloud_log_on", "planted", "same_minute", "later0", "later1", "later2"]
    )
    assert log.told().count("numbers Office Sentry never gives") == 1
    # Once they're taken out it goes on from where it was.
    log.db.execute("DELETE FROM audit_log WHERE id > ?", (after,))
    log.write("normal")
    log.minute()
    assert log.sent()[-1] == ("normal", "") and log.state["after"] == after + 1
    _, said = log.read()
    assert "Saved 7 entries" in said and "Numbers Office Sentry never gives: entry" in said
    assert "Gone from the log" not in said


def test_a_limit_to_the_numbers_far_above_is_told_too(log, monkeypatch):
    monkeypatch.setattr(cloud_log, "FAR", 3)
    for n in range(5):
        numbered(log, 5_000_000 + n, f"far{n}")
    log.minute()
    log.minute()
    assert [a for a, _ in log.sent()][1:] == ["far0", "far1", "far2"]
    assert log.told().count("no more will until those are gone") == 1


@pytest.mark.parametrize("number", [-5, 0])
def test_an_entry_written_under_the_place_the_copy_has_got_to_is_seen(log, number):
    log.write("before")
    log.minute()
    numbered(log, number)
    log.minute()
    assert "already copied to the cloud were changed" in log.told() and ("planted", "") in log.sent()
    log.write("after")
    log.minute()
    assert ("after", "") in log.sent()
    assert log.told().count("already copied to the cloud were changed") == 1


@pytest.mark.parametrize("bad", ["x'fffe'", "CAST(x'fffe' AS TEXT)", "CAST(zeroblob(3000000) AS TEXT)", "12", "NULL"])
def test_an_entry_with_anything_in_it_goes_and_so_do_the_others(log, bad):
    log.db.execute("PRAGMA ignore_check_constraints = ON")
    log.db.execute(
        f"INSERT INTO audit_log (ts, username, action, detail, ip) VALUES (?, {bad}, 'planted', {bad}, {bad})",
        (schedule.iso(Clock.at),),
    )
    log.write("bad_thing")
    assert log.minute() == [] and [a for a, _ in log.sent()][1:] == ["planted", "bad_thing"]
    assert all(len(log.storage.objects[k][0]["data"]) < 200_000 for k in log.files)
    rows, _ = log.read()
    assert actions(rows)[1:] == ["planted", "bad_thing"]


def test_a_time_or_an_action_that_isnt_one_doesnt_stop_it(log):
    log.db.execute("INSERT INTO audit_log (ts, username, action) VALUES (x'ff', 'boss', x'ff')")
    log.write("bad_thing")
    assert log.minute() == [] and log.sent()[-1][0] == "bad_thing"
    log.write("next")
    assert log.minute() == [] and log.sent()[-1][0] == "next" and "were changed" not in log.told()


def test_a_damaged_entry_goes_as_its_number(log, monkeypatch):
    log.write("lost")
    log.write("bad_thing")
    number = log.db.execute("SELECT id FROM audit_log WHERE action = 'lost'").fetchone()[0]

    class Damaged:
        def __getattr__(self, name):
            return getattr(log.db, name)

        def execute(self, sql, params=()):
            if "FROM audit_log WHERE id = ?" in sql and params == (number,):
                exc = sqlite3.DatabaseError("database disk image is malformed")
                exc.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
                raise exc
            return log.db.execute(sql, params)

    row = activity_log.entry(Damaged(), number)
    assert cloud_log._entry(row, {}) == [number, "", "", activity_log.UNREADABLE, "", "", ""]
    entries, _ = cloud_log._next(Damaged(), log.state, Clock.at)
    assert [e[3] for e in entries] == [activity_log.UNREADABLE, "bad_thing"]


def test_too_many_numbers_far_above_shows_and_it_starts_again_once_theyre_gone(log, monkeypatch):
    monkeypatch.setattr(cloud_log, "FAR", 3)
    for n in range(5):
        numbered(log, 5_000_000 + n, f"far{n}")
    log.minute()
    assert "activity log isn't being copied" in log.cloud.health().summary
    assert "activity log isn't being copied" in log.cloud.health(log.cloud.cfg).summary  # the portal's page too
    log.db.execute("DELETE FROM audit_log WHERE id >= 5000000")
    log.write("normal")
    log.minute()
    assert log.sent()[-1][0] == "normal" and not log.state["far"] and not log.state["far_told"]
    assert "activity log" not in log.cloud.health().summary
    numbered(log, 2**63 - 1, "again")
    log.write("after")
    log.minute()
    assert {"again", "after"} <= {a for a, _ in log.sent()}
    assert log.told().count("They still go to the cloud") == 1  # the first time there were too many at once


@pytest.mark.parametrize("how", ["far", "changed", "off", "broke"])
def test_an_alert_that_cant_be_written_stops_nothing_and_goes_when_it_can(log, monkeypatch, how):
    log.write("before")
    log.minute()

    def fail(*_, **__):
        raise TypeError("no")

    with monkeypatch.context() as patched:
        patched.setattr(portal_alerts, "tell", fail)
        if how == "far":
            numbered(log, 2**63 - 1)
        elif how == "changed":
            log.db.execute("DELETE FROM audit_log WHERE action = 'before'")
        elif how == "off":
            log.switch(False)
        else:
            patched.setattr(cloud_log, "_put", lambda *_: 1 / 0)
        log.write("bad_thing")
        log.minute()
        log.minute(HOUR)
        if how != "off":
            assert ("bad_thing" in {a for a, _ in log.sent()}) == (how != "broke")
            assert "activity log isn't being copied" in log.cloud.health().summary
        assert len(log.state["untold"]) == 1
    log.minute(HOUR)
    words = {"far": "never gives", "changed": "were changed", "off": "was turned off", "broke": "any more"}
    assert log.told().count(words[how]) == 1 and not log.state["untold"]
    if how != "off":
        assert "bad_thing" in {a for a, _ in log.sent()}


def test_a_copy_thats_queued_and_never_runs_is_told_after_15_minutes(log):
    log.db.execute(
        "CREATE TRIGGER quiet BEFORE INSERT ON tasks WHEN NEW.kind = 'cloud_log' BEGIN SELECT RAISE(IGNORE); END"
    )
    log.write("bad_thing")
    for _ in range(15):
        log.minute()
    assert "isn't being copied" not in log.told()
    for _ in range(5):
        log.minute()
    assert log.told().count("isn't being copied to the cloud any more") == 1
    assert "activity log isn't being copied" in log.cloud.health().summary
    log.db.execute("DROP TRIGGER quiet")
    log.minute()
    assert log.sent()[-1][0] == "bad_thing" and "activity log" not in log.cloud.health().summary


def test_a_run_that_hangs_is_told_too(log):
    log.write("bad_thing")
    with cloud_log._running:
        for _ in range(17):
            Clock.at += MINUTE
            cloud_log._queue(schedule.TickContext(None, log.db, log.cloud.vault, log.own, Clock.at))
    assert log.told().count("isn't being copied to the cloud any more") == 1


def test_a_name_that_cant_be_read_doesnt_hide_who_turned_it_off(log):
    log.db.execute(
        "INSERT INTO audit_log (ts, username, action) VALUES (?, CAST(x'ff' AS TEXT), 'backup_cloud_log_off')",
        (schedule.iso(Clock.at),),
    )
    cloud_log.switch(log.db, False)
    log.minute()
    assert "copy of the activity log in cloud storage was turned off" in log.told()


def test_what_nobody_foresaw_is_told_at_once_and_once(log):
    log.db.execute("UPDATE settings SET value = CAST(x'ff' AS TEXT) WHERE key = ?", (cloud_log.SETTING,))
    log.write("bad_thing")
    for _ in range(3):
        log.minute()
    assert log.told().count("isn't being copied to the cloud any more") == 1
    assert "activity log isn't being copied" in log.cloud.health().summary
    cloud_log.switch(log.db, True)
    log.minute()
    assert log.sent()[-1][0] == "bad_thing" and not log.state["broke"]


def test_a_task_that_isnt_running_doesnt_keep_the_copy_waiting(log):
    log.db.execute(
        "INSERT INTO tasks (kind, key, payload, status, lease_until, created_at) VALUES"
        " ('digest', 'cloud_log', '{}', 'running', '2999-01-01T00:00:00Z', ?)",
        (schedule.iso(Clock.at),),
    )
    log.write("bad_thing")
    log.minute()
    assert log.sent()[-1][0] == "bad_thing"


def test_an_entry_from_the_future_isnt_counted_for_ever(log):
    numbered(log, log.state["after"] + 1, "csrf_failed", "2999-01-01T00:00:00Z", detail="3 attempts")
    log.minute()
    assert log.state["counted"] == []


def test_a_folder_somebody_filled_doesnt_stop_the_copy(log, monkeypatch):
    def full(*_):
        raise s3.TooMany("There are too many files in the bucket to look through.")

    monkeypatch.setattr(cloud_log, "_tidy", full)
    log.write("bad_thing")
    assert log.minute(DAY) == [] and log.sent()[-1][0] == "bad_thing"
    assert log.state["looked_at"] >= schedule.iso(Clock.at - MINUTE)


def test_entries_gone_before_they_were_copied_show(log):
    for n in range(4):
        log.write(f"n{n}")
    log.db.execute("DELETE FROM audit_log WHERE action IN ('n1', 'n2')")
    log.minute()
    rows, said = log.read()
    first = int(rows[1]["Entry"])
    assert f"Gone from the log before they could be copied: entries {first + 1} to {first + 2}." in said


# -- What somebody with the storage key does --------------------------------------------------------------------------


def test_a_missing_file_a_replaced_one_and_one_out_of_order_show(log):
    for n in range(6):
        log.write(f"n{n}")
        log.minute()
    whole = dict(log.storage.objects)
    second, third = log.files[1], log.files[2]
    del log.storage.objects[second], log.storage.objects[third]
    rows, said = log.read()
    assert (
        "Missing from the storage: files 2 to 3." in said
        and "n0" not in actions(rows)
        and "Nothing is missing" not in said
    )
    log.storage.objects = {k: list(v) for k, v in whole.items()}
    log.storage.objects[second], log.storage.objects[third] = whole[third], whole[second]
    rows, said = log.read("")  # neither is where it says it belongs
    assert "Missing from the storage: files 2 to 3." in said and "2 files there aren't signed" in said
    log.storage.objects = whole
    log.storage.put(second, None)  # hidden, and something else in its place
    log.storage.put(second, b"theirs")
    rows, said = log.read(hidden=[""])
    assert actions(rows)[1:] == [f"n{n}" for n in range(6)] and "! " not in said
    assert "1 file doesn't open with that recovery key" in said


def test_a_false_log_from_someone_with_the_storage_key_isnt_believed(log):
    """The recovery key's public half is no secret, so anyone can encrypt to it."""
    log.write("true")
    log.minute()
    theirs = backup_signing.Signer([backup_signing.new_key()])
    chain, folder = "0123456789abcdef", log.files[0].split("/")[0]
    facts = log.opened(log.files[0]) | {"chain": chain}
    facts["entries"] = [[1, "2026-12-24T03:00:00Z", "boss", "false", "", "", ""]]
    facts = {k: v for k, v in facts.items() if k not in ("key", "signature")}
    sealed = pyrage.encrypt(
        theirs.sign(facts, backup_signing.LOG).encode(), [pyrage.x25519.Recipient.from_str(log.cloud.public)]
    )
    log.storage.put(f"{folder}/log/{chain}/00000001.age", sealed)
    rows, said = log.read("")
    assert "false" not in actions(rows) and "true" in actions(rows) and "somebody else put it there" in said
    # A signature for something else doesn't do either: a file is only a log's.
    own = backup_signing.signer(log.own)
    assert own.read(own.sign(facts, backup_signing.LOG), backup_signing.CLOUD) is None
    # With nothing to check with, it says that nothing is known to be real.
    rows, said = log.read("no", check="")
    assert rows == [] and "may have put a false log there" in said and "Nothing was written" in said
    rows, _ = log.read("yes", check="")
    assert {"false", "true"} <= {*actions(rows)}


def test_the_last_file_gone_or_changed_is_told_within_a_day_and_all_of_it_goes_again(log):
    log.write("kept")
    log.minute()
    log.storage.objects[log.files[-1]] = []
    log.minute(DAY)
    assert "last file of the activity log's copy is gone" in log.told()
    assert [a for a, _ in log.sent()] in (
        ["backup_cloud_log_on", "kept", "backup_cloud_log_on"],
        ["backup_cloud_log_on", "backup_cloud_log_on", "kept"],
    )


def test_files_over_a_year_old_are_deleted_in_every_chain(log):
    folder = log.files[0].split("/")[0]
    old = Clock.at
    for chain in ("0" * 16, "f" * 16):
        for n in (1, 2, 3):
            log.storage.put(f"{folder}/log/{chain}/{n:08d}.age", b"old")
    Clock.at += 200 * DAY
    for chain in ("0" * 16, "f" * 16):
        log.storage.put(f"{folder}/log/{chain}/00000004.age", b"newer")
    Clock.at = old + 367 * DAY
    log.minute()
    assert sorted(k[-12:-4] for k in log.files if "0000000000/" in k or "ffffff/" in k) == ["00000004"] * 2


# -- Restores, two servers, and keys that change -----------------------------------------------------------------------


def test_two_servers_on_one_storage_are_told_apart(log):
    """The old server, back from the dead beside the one that replaced it: the same folder and key, a chain each."""
    shutil.copy(log.own.tenant_keys_file.with_name(backup_copies.RECORD), saved := log.tmp_path / "saved.json")
    log.write("on the first")
    log.minute()
    shutil.copy(saved, log.own.tenant_keys_file.with_name(backup_copies.RECORD))  # the whole server, put back
    log.db.execute("DELETE FROM audit_log WHERE action = 'on the first'")
    log.write("on the second")
    log.minute()
    _, said = log.read()
    assert "Two different files have the same number: 2." in said


def test_a_file_whose_answer_never_came_is_sent_again_and_nothing_looks_wrong(log, monkeypatch):
    put = log.storage.put

    def lost(key, data, locked=None):
        made = put(key, data, locked)
        if "/log/" in key:
            log.storage.down = True
        return made

    log.write("once")
    monkeypatch.setattr(log.storage, "put", lost)
    assert log.minute()
    monkeypatch.setattr(log.storage, "put", put)
    log.storage.down = False
    log.write("more")
    log.minute(HOUR)
    log.write("after")
    log.minute()
    rows, said = log.read()
    assert actions(rows) == ["backup_cloud_log_on", "once", "more", "after"] and "! " not in said


def test_a_new_recovery_key_and_signing_key_are_asked_for_when_theyre_needed(log):
    old_check, old_key = backup_signing.signer(log.own).public, log.cloud.recovery
    log.write("before")
    log.minute()
    log.cloud.recovery, log.cloud.public = cloud_backups.new_identity()
    log.cloud.connect(secret=None)
    backup_signing.rotate(log.own)
    log.write("meanwhile")
    log.minute()  # for the key before, until the day is over
    log.write("after")
    log.minute(DAY + MINUTE)
    rows, said = log.read(old_check, hidden=[old_key])
    assert actions(rows) == ["backup_cloud_log_on", "before", "meanwhile", "after"] and "! " not in said, said
    rows, said = log.read(hidden=["not a key", ""])
    assert actions(rows) == ["after"] and "didn't open" in said


def test_how_far_back_is_asked_and_what_came_before_isnt_missing(log):
    for n in range(3):
        Clock.at += 10 * DAY
        log.write(f"n{n}")
        log.minute()
    rows, said = log.read(days="15")
    assert actions(rows) == ["n1", "n2"] and "Nothing is missing" in said
    rows, said = log.read(days="0")
    assert rows == [] and "from 1 to 400" in said


def test_the_csv_cant_run_anything_and_never_replaces_a_file(log, tmp_path):
    log.write(who="=cmd|' /C calc'!A0", detail='=HYPERLINK("http://evil.example")')
    log.minute()
    rows, _ = log.read()
    assert rows[1]["User"].startswith("'=") and rows[1]["Detail"].startswith("'=")
    (made,) = tmp_path.glob("log-*.csv")
    assert made.stat().st_mode & 0o777 == 0o600
    with pytest.raises(cloud_log_reader.Stop, match="there already"):
        cloud_log_reader.run(log.own, made, None, None, print)
