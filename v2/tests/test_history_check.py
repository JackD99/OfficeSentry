"""The restore check looks at the activity history too: a month that's gone from a backup is noticed before the day
it's needed (``history_check.py``)."""

import json
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest

from officesentry import backups, events, history_check
from officesentry.__main__ import main
from tests.test_backup_copies import folder, night, worker  # noqa: F401 (worker is a fixture)
from tests.test_offsite_restore import _restore_job, server  # noqa: F401 (server is a fixture)
from tests.test_offsite_restore import pytestmark as linux


def _epoch(day: str) -> int:
    return int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp())


def _month_files(cfg, *months, store="signins"):
    for month in months:
        path = cfg.data_dir / "events" / store / f"{month}.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS signin (id TEXT)")
            conn.commit()


def _read(db, tenant_id, since, to, source="signins", **ranges):
    cov = events.Coverage(source, _epoch(since), _epoch(to))
    for name, days in ranges.items():
        setattr(cov, name, [[_epoch(a), _epoch(b)] for a, b in days])
    events.save_coverage(db, tenant_id, cov)


@pytest.fixture
def signed(worker, cfg, db, two_tenants, monkeypatch):  # noqa: F811
    """A backup the worker made and signed, of four months of sign-ins."""
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    monkeypatch.setenv("OFFICESENTRY_TENANT_KEYS_FILE", str(worker.tenant_keys_file))
    _month_files(cfg, "2026-06", "2026-07", "2026-08", "2026-09")
    _read(db, two_tenants[0], "2026-06-10", "2026-09-20")
    night(worker, db)
    (made,) = folder(cfg).glob("officesentry-*.db.gz")
    return made


def test_a_whole_history_passes_and_says_so(signed, capsys):
    main(["check-backup", str(signed)])
    assert "Activity history: 4 monthly files, all of those backed up." in capsys.readouterr().out


def test_a_month_missing_from_the_backup_fails_the_check(signed, cfg):
    (signed.parent / "events" / "signins" / "2026-07.db.gz").unlink()
    with pytest.raises(SystemExit, match="Missing: sign-ins for July 2026"):
        main(["check-backup", str(signed), "--record"])
    entry = backups.read_status(cfg.data_dir)["restore_check"]
    assert entry["ok"] is False and "sign-ins for July 2026" in entry["error"]


def test_a_month_that_was_swapped_fails_the_check(signed):
    files = signed.parent / "events" / "signins"
    (files / "2026-07.db.gz").write_bytes((files / "2026-08.db.gz").read_bytes()[:-1])
    with pytest.raises(SystemExit, match="Not as they were backed up: sign-ins for July 2026"):
        main(["check-backup", str(signed)])


def test_the_whole_folder_missing_is_noticed_from_an_unsigned_backups_manifest(cfg, db, two_tenants, monkeypatch):
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    _month_files(cfg, "2026-08", "2026-09")
    main(["backup"])
    (made,) = folder(cfg).glob("officesentry-*.db.gz")
    (made.parent / "events" / "signins" / "2026-08.db.gz").unlink()
    with pytest.raises(SystemExit, match="Missing: sign-ins for August 2026"):
        main(["check-backup", str(made)])


def test_a_copy_that_came_alone_says_only_the_database_was_checked(signed, tmp_path, capsys):
    alone = tmp_path / "away" / signed.name
    alone.parent.mkdir()
    alone.write_bytes(signed.read_bytes())
    main(["check-backup", str(alone)])
    assert "only the database was checked" in capsys.readouterr().out


def test_a_month_the_server_had_lost_before_the_backup_is_said(worker, cfg, db, two_tenants, monkeypatch, capsys):  # noqa: F811
    """The backup follows the server, so the list has no trace of it. The database says it was read."""
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    monkeypatch.setenv("OFFICESENTRY_TENANT_KEYS_FILE", str(worker.tenant_keys_file))
    _month_files(cfg, "2026-06", "2026-07", "2026-09")
    _read(db, two_tenants[0], "2026-06-10", "2026-09-20")
    night(worker, db)
    (made,) = folder(cfg).glob("officesentry-*.db.gz")
    main(["check-backup", str(made), "--record"])
    out = capsys.readouterr().out
    assert "There's nothing for sign-ins for August 2026, though Microsoft's logs for then were read" in out
    assert backups.read_status(cfg.data_dir)["restore_check"]["ok"]  # a quiet month, perhaps: said, not failed


@pytest.mark.parametrize(
    ("months", "since", "to", "ranges", "expected"),
    [
        (["2026-06", "2026-09"], "2026-06-10", "2026-09-20", {}, {"2026-07", "2026-08"}),
        (["2025-11", "2026-02"], "2025-11-01", "2026-02-03", {}, {"2025-12", "2026-01"}),
        (["2026-06", "2026-09"], "2026-08-01", "2026-09-20", {}, {"2026-08"}),  # a client added in August
        (["2026-06", "2026-09"], "2026-08-02", "2026-09-20", {}, set()),
        (["2026-06", "2026-08"], "2026-06-10", "2026-08-20", {"lost": [("2026-07-05", "2026-07-06")]}, set()),
        (["2026-06", "2026-08"], "2026-06-10", "2026-08-20", {"gaps": [("2026-06-28", "2026-07-02")]}, set()),
        (["2026-08", "2026-09"], "2026-06-10", "2026-09-20", {}, set()),  # retention took the oldest
        ([], "2026-06-10", "2026-09-20", {}, set()),
    ],
)
def test_only_a_whole_month_that_was_read_is_unexplained(db, two_tenants, months, since, to, ranges, expected):
    _read(db, two_tenants[0], since, to, **ranges)
    there = {("signins", m) for m in months}
    assert history_check.unexplained(db, there) == {("signins", m) for m in expected}


def test_only_the_histories_own_files_count():
    names = ["/data/backups/events/signins/2026-09.db.gz", "audits/2026-08.db", "x/2026-09.db.gz", "signins/notes.db"]
    names += ["/data/backups/events/signins/2026-09.db.gz.part", "/data/backups/events/signed.json", ""]
    assert history_check.months_in(names) == {("signins", "2026-09"), ("audits", "2026-08")}


def test_a_restore_says_which_months_didnt_come_back(signed, cfg, db, capsys):
    db.close()
    (signed.parent / "events" / "signins" / "2026-07.db.gz").unlink()
    (cfg.data_dir / "events" / "signins" / "2026-07.db").unlink()
    main(["restore", str(signed)])
    out = capsys.readouterr().out
    assert "Not in the activity history that came with this backup: sign-ins for July 2026." in out


def test_the_drill_checks_the_history_by_what_the_storage_lists(signed, tmp_path, capsys):
    """It fetches the lists, not every month: a year of history for hundreds of clients is a long download."""
    away = tmp_path / "scratch" / "data" / "backups"
    (away / "events").mkdir(parents=True)
    for name in (signed.name, f"{signed.name}.sig", "events/signed.json", "events/manifest.json"):
        (away / name).write_bytes((signed.parent / name).read_bytes())
    listing = away / "history.txt"
    every = [f"/data/backups/events/signins/2026-{m:02}.db.gz" for m in (6, 7, 8, 9)]
    listing.write_text("\n".join(["/data/backups/events", *every]), encoding="utf-8")
    main(["check-backup", str(away / signed.name), "--record", "--history", str(listing)])
    assert "4 monthly files, all of those backed up" in capsys.readouterr().out
    listing.write_text("\n".join(every[:-1]), encoding="utf-8")
    with pytest.raises(SystemExit, match="Missing: sign-ins for September 2026"):
        main(["check-backup", str(away / signed.name), "--record", "--history", str(listing)])


@linux
def test_the_weekly_drill_notices_a_month_gone_from_the_off_site_storage(signed, cfg, server, monkeypatch):  # noqa: F811
    offsite = server / "offsite"
    shutil.copytree(signed.parent, offsite)
    monkeypatch.setenv("FAKE_SIGNED", str(offsite))
    done, calls = _restore_job(server, job="drill")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "4 monthly files, all of those backed up" in done.stdout
    assert not any(c.endswith("--include /data/backups/events") for c in calls)  # the months stay where they are

    shutil.rmtree(server / "restore")
    shutil.copytree(offsite / "events", server / "events-before")
    shutil.rmtree(offsite / "events")
    done, _ = _restore_job(server, job="drill")
    assert done.returncode == 1 and "doesn't have any activity history" in done.stderr
    shutil.copytree(server / "events-before", offsite / "events")

    shutil.rmtree(server / "restore")
    (offsite / "events" / "signins" / "2026-08.db.gz").unlink()
    done, _ = _restore_job(server, job="drill")
    assert done.returncode == 1 and "Missing: sign-ins for August 2026" in done.stderr
    assert backups.read_status(cfg.data_dir)["restore_check"]["ok"] is False


@pytest.mark.parametrize("left", ["nothing", "the files", "the unsigned list", "somebody else's list"])
def test_the_drill_fails_when_the_whole_history_is_gone(signed, tmp_path, capsys, db, left):
    """Its lists included, which is what somebody who deleted it from the storage would leave."""
    away = tmp_path / "scratch" / "data" / "backups"
    (away / "events").mkdir(parents=True)
    for name in (signed.name, f"{signed.name}.sig"):
        (away / name).write_bytes((signed.parent / name).read_bytes())
    every = [f"/data/backups/events/signins/2026-{m:02}.db.gz" for m in (6, 7, 8, 9)]
    if left == "the unsigned list":
        (away / "events" / "manifest.json").write_bytes((signed.parent / "events" / "manifest.json").read_bytes())
    if left == "somebody else's list":
        (away / "events" / "signed.json").write_text('{"files": {}}', encoding="utf-8")
    listing = away / "history.txt"
    listing.write_text("" if left == "nothing" else "\n".join(every), encoding="utf-8")
    what = "any activity history" if left == "nothing" else "the worker's list of the activity history"
    with pytest.raises(SystemExit, match=f"The off-site copy doesn't have {what}"):
        main(["check-backup", str(away / signed.name), "--record", "--history", str(listing)])


def test_the_drill_passes_when_nothing_was_ever_read(worker, cfg, db, two_tenants, monkeypatch, tmp_path, capsys):  # noqa: F811
    monkeypatch.setenv("OFFICESENTRY_DATA_DIR", str(cfg.data_dir))
    monkeypatch.setenv("OFFICESENTRY_TENANT_KEYS_FILE", str(worker.tenant_keys_file))
    night(worker, db)
    (made,) = folder(cfg).glob("officesentry-*.db.gz")
    (tmp_path / "history.txt").write_text("", encoding="utf-8")
    main(["check-backup", str(made), "--history", str(tmp_path / "history.txt")])
    assert "only the database was checked" in capsys.readouterr().out


def test_the_manifest_is_only_read_for_real_months(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps({"signins/2026-09.db": [1], "../x.db": [1]}), encoding="utf-8")
    assert history_check.months_in(backups._read_manifest(tmp_path)) == {("signins", "2026-09")}
