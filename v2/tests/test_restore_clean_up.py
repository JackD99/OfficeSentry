"""After a restore, the daily clean-up must not delete what the copy would have let go, or what undoing it needs."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import __main__ as cli
from officesentry import (
    backup_copies,
    backup_signing,
    carry_over,
    client_settings,
    events,
    gate,
    lifecycle,
    phone_calls,
    retention,
    store,
    worker,
)
from officesentry import db as db_module
from officesentry.db import connect
from officesentry.schedule import iso
from tests import graphdata as gd
from tests.conftest import login
from tests.test_restore_pages import _text, portal  # noqa: F401 (a fixture)
from tests.test_restoring import install  # noqa: F401 (a fixture)


def _keep(db, key, value):
    backup_copies.store_setting(db, retention.PREFIX + key, value)


def _old_entry(db):
    then = iso(datetime.now(UTC) - timedelta(days=700))
    db.execute("INSERT INTO audit_log (ts, username, action) VALUES (?, 'boss', 'old_but_kept')", (then,))


def _with_history(db, name="New since", ref="33333333-3333-3333-3333-333333333333") -> int:
    tenant = store.create_tenant(db, name, ref, None)
    event = {
        "id": f"{tenant:08}-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        "activityDateTime": iso(datetime.now(UTC) - timedelta(days=60)),
        "activityDisplayName": "Add user",
        "category": "UserManagement",
        "result": "success",
        "loggedByService": "x",
        "initiatedBy": {"user": {"userPrincipalName": "a@b.c", "id": "1"}},
        "targetResources": [],
    }
    events.add_audits(events.root(db), events.tenant_key(db, tenant, create=True), [event])
    assert events.counts(db, tenant)["audits"] == 1
    return tenant


def _on_disk(db) -> int:
    """Audit events of any client, one the database doesn't know included."""
    base, total = events.root(db), 0
    for month in events.months(base, "audits"):
        with events._open(events._path(base, "audits", month), "audits") as f:
            total += events._rows(f, "audits")
    return total


@pytest.mark.parametrize("why", [carry_over.LOST, carry_over.BROKE_IN])
def test_nothing_is_deleted_under_a_shorter_time_that_came_back(portal, install, db, why):  # noqa: F811
    _keep(db, "audit_days", "365")
    name = install.backup()
    _keep(db, "audit_days", "2000")
    _old_entry(db)
    said = install.restore(name, why)["said"]
    assert said["kept_longer"] == ["Activity log: 365 days → 2000 days"]
    worker._daily(db, install.own)
    gate.let_go(install.cfg.data_dir)
    worker._daily(db, install.own)
    assert "old_but_kept" in install.names("SELECT action FROM audit_log")
    if why == carry_over.LOST:
        login(portal, "boss")
        page = _text(portal.get("/admin/backups/restored"))
        assert "Longer today than in the copy, so today's was kept" in page and "→ 2000 days" in page


def test_undoing_keeps_the_longer_time_too(install, db):  # noqa: F811
    """Someone who broke in made it shorter, and the restore put it right."""
    _keep(db, "audit_days", "2000")
    name = install.backup()
    _keep(db, "audit_days", "365")
    safety = install.restore(name, carry_over.BROKE_IN)["safety"]
    assert install.restore(safety, carry_over.UNDO)["state"] == "done"
    assert retention.load(db, install.cfg).audit_days == 2000


def _own(db, client, key, value):
    client_settings.save(db, client, retention.PREFIX + key, value, "boss")


@pytest.mark.parametrize("way", ["portal", "command"])
def test_each_client_keeps_the_longer_of_its_own_times(command, db, way, capsys):
    """Findings are kept 400 days for everyone in the copy, and for 1,000 today."""
    a, b, c, d, gone = (store.create_tenant(db, n, f"{n}.example", None) for n in ("A", "B", "C", "D", "Gone"))
    _keep(db, "findings_days", "400")
    _own(db, a, "findings_days", "90")
    _own(db, b, "findings_days", "2000")
    _own(db, gone, "findings_days", "60")
    name = command.backup()
    _keep(db, "findings_days", "1000")
    db.execute("DELETE FROM client_settings")
    db.execute("DELETE FROM tenants WHERE id = ?", (gone,))
    _own(db, b, "findings_days", "forever")
    _own(db, c, "findings_days", "30")
    _own(db, d, "findings_days", "1500")
    if way == "portal":
        found = command.restore(name)["said"]
        said = [*found["kept_longer"], "Shorter", *found["was_shorter"]]
    else:
        _by_command(command, name)
        said = capsys.readouterr().out
    plan = retention.plan(db, command.cfg)
    # C's 30 days came after the copy, which kept its findings for 400: neither is cut short. Gone's were its own.
    assert [plan.policy(t).findings_days for t in (a, b, c, d)] == [1000, None, 400, 1500]
    if way == "command":  # the portal's restore leaves out a client deleted since
        assert plan.policy(gone).findings_days == 60
    assert plan.default.findings_days == 1000
    label = retention.LABELS["findings_days"]
    longer, shorter = str(said).split("Shorter")
    for line in (
        f"{label}: 400 days → 1000 days",
        f"A: {label}: 90 days → 1000 days",
        f"D: {label}: 400 days → 1500 days",
    ):
        assert line in longer
    # What was agreed with C has to be set again, so it's said. Nothing else was shorter today.
    assert shorter.count("→") == 1 and f"C: {label}: 30 days → 400 days" in shorter
    assert "Gone" not in str(said)


def test_a_shorter_time_for_everyone_that_goes_back_is_said(portal, install, db):  # noqa: F811
    store.create_tenant(db, "A", "a.example", None)
    _keep(db, "issued_days", "900")
    name = install.backup()
    _keep(db, "issued_days", "800")
    said = install.restore(name)["said"]
    label = retention.LABELS["issued_days"]
    assert said["kept_longer"] == [] and said["was_shorter"] == [f"{label}: 800 days → 900 days"]
    login(portal, "boss")
    page = _text(portal.get("/admin/backups/restored"))
    assert "Shorter just before the restore, now as in the copy" in page and "Longer today" not in page


@pytest.mark.parametrize("own", [None, "365"])
@pytest.mark.parametrize("default", ["30", "180"])
def test_a_client_left_out_keeps_its_history_whatever_the_default(install, db, own, default):  # noqa: F811
    """Its own time went with it, and Microsoft keeps 30 days: undoing the restore couldn't bring more back."""
    _keep(db, "history_audit_years", "1")
    _keep(db, "history_signin_days", default)
    name = install.backup()
    new = store.create_tenant(db, "New since", "new.example", None)
    if own:
        _own(db, new, "history_signin_days", own)
    key, now = events.tenant_key(db, new, create=True), datetime.now(UTC)
    for days in (2, 28, 45, 75):
        row = gd._signin(1, iso(now - timedelta(days=days)), "ann@example.com", "ann", 0)
        events.add_signins(events.root(db), key, [{**row, "id": f"si-{days}"}])
    worker._daily(db, install.own)
    before = events.counts(db, new)["signins"]
    assert before == (2 if (own, default) == (None, "30") else 4)
    safety = install.restore(name)["safety"]
    gate.let_go(install.cfg.data_dir)
    worker._daily(db, install.own)
    install.restore(safety, carry_over.UNDO)
    assert events.counts(db, new)["signins"] == before


def test_no_history_goes_while_the_list_of_backups_cant_be_read(install, db, monkeypatch):  # noqa: F811
    client = _with_history(db)
    _keep(db, "history_audit_years", "1")
    db.execute("DELETE FROM tenants WHERE id = ?", (client,))

    def unreadable(*_args):
        raise backup_signing.SigningKeyError("no key")

    monkeypatch.setattr(backup_copies, "kept_history", unreadable)
    monkeypatch.setattr(events, "prune", unreadable)
    done = retention.apply(db, install.own)
    assert done["history_orphans"] == done["history_audit_years"] == 0 and _on_disk(db) == 1


def test_nothing_is_written_for_clients_that_agree(command, db):
    client = store.create_tenant(db, "A", "a.example", None)
    _own(db, client, "issued_days", "800")
    name = command.backup()
    command.restore(name)
    assert _own_rows(db) == [(client, "retention.issued_days", "800", "boss")]


def test_a_copy_from_before_clients_had_their_own(command, db, monkeypatch, tmp_path):
    """Restored by command, it isn't upgraded yet, so the longest is kept for everyone."""
    every = db_module.migration_files()
    monkeypatch.setattr(db_module, "migration_files", lambda: [m for m in every if m[0] < 63])
    copy = tmp_path / "old.db"
    with closing(connect(copy)) as conn:
        db_module.migrate(conn)
        client = store.create_tenant(conn, "A", "a.example", None)
        _keep(conn, "findings_days", "400")
    monkeypatch.setattr(db_module, "migration_files", lambda: every)
    db.execute("DELETE FROM tenants")
    db.execute("INSERT INTO tenants (id, name, tenant_ref, created_at) VALUES (?, 'A', 'a.example', 'now')", (client,))
    _keep(db, "findings_days", "100")
    _own(db, client, "findings_days", "700")
    cli.main(["restore", str(copy), "--unsigned"])
    with closing(connect(command.cfg.db_path)) as conn:
        assert retention.load(conn, command.cfg).findings_days == 700


@pytest.mark.parametrize("way", ["command", "portal"])
def test_calls_by_person_are_kept_for_the_shorter_time(command, db, way):
    """A copy never brings back who made calls from months that have run out since."""
    a, b = (store.create_tenant(db, n, f"{n}.example", None) for n in "AB")
    _keep(db, "call_months", "12")
    this = datetime.now(UTC).strftime("%Y-%m")
    months = [phone_calls.month_back(this, n) for n in range(6)]
    for client in (a, b):
        run = db.execute(
            "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
            " VALUES (?, 'phone_calls', 'succeeded', 'manual', 'now', 'now')",
            (client,),
        ).lastrowid
        for kind in (phone_calls.MONTH, phone_calls.PERSON):
            store.add_objects(db, run, kind, [(f"{m}/u1", {"made": 1}) for m in months])
    db.commit()
    name = command.backup()
    _keep(db, "call_months", "3")
    _own(db, b, "call_months", "2")
    command.restore(name) if way == "portal" else _by_command(command, name)

    with closing(connect(command.cfg.db_path)) as conn:
        plan = retention.plan(conn, command.cfg)
        assert [plan.policy(t).call_months for t in (a, b)] == [3, 2]
        for client, kept in ((a, 3), (b, 2)):
            run = store.latest_run(conn, client, "phone_calls")["id"]
            left = [
                {o["_id"][:7] for o in store.run_objects(conn, run, k)} for k in (phone_calls.PERSON, phone_calls.MONTH)
            ]
            assert left == [set(months[:kept]), set(months)]


def _own_rows(db):
    return [tuple(r) for r in db.execute("SELECT tenant_id, key, value, updated_by FROM client_settings")]


@pytest.mark.parametrize(("then", "now"), [("forever", "400"), ("400", "forever"), ("400", None)])
def test_keeping_everything_is_the_longest(install, db, then, now):  # noqa: F811
    _keep(db, "audit_days", then)
    _keep(db, "history_signin_days", "90")  # shorter than the default, which today has
    name = install.backup()
    db.execute("DELETE FROM settings WHERE key LIKE 'retention.%'")
    if now:
        _keep(db, "audit_days", now)
    install.restore(name)
    policy = retention.load(db, install.cfg)
    assert policy.audit_days is None and policy.history_signin_days == 180
    assert install.names("SELECT key FROM settings WHERE key LIKE 'retention.keep%'") == []  # still the server's own


def test_as_many_backups_are_kept_as_today(install, db):  # noqa: F811
    backup_copies.store_setting(db, backup_copies.KEEP, "3")
    name = install.backup()
    backup_copies.store_setting(db, backup_copies.KEEP, "30")
    install.restore(name, carry_over.BROKE_IN)
    assert backup_copies.keep(db, install.cfg) == 30


def test_nothing_old_is_deleted_until_it_was_looked_over(install, db):  # noqa: F811
    _keep(db, "audit_days", "365")
    _old_entry(db)
    install.restore(install.backup())
    assert gate.holding(install.cfg.data_dir)
    worker._daily(db, install.own)
    assert "old_but_kept" in install.names("SELECT action FROM audit_log")
    gate.let_go(install.cfg.data_dir)
    worker._daily(db, install.own)
    assert "old_but_kept" not in install.names("SELECT action FROM audit_log")


def test_a_client_added_since_keeps_its_history_for_undoing(install, db):  # noqa: F811
    name = install.backup()
    new = _with_history(db)
    safety = install.restore(name)["safety"]
    gate.let_go(install.cfg.data_dir)
    worker._daily(db, install.own)
    lifecycle.erase(db, keep=lambda: backup_copies.kept_history(db, install.own))  # as deleting any client does
    assert install.restore(safety, carry_over.UNDO)["state"] == "done"
    assert events.counts(db, new)["audits"] == 1
    # It's back, so deleting it on purpose deletes its history at once, whatever is left to undo.
    assert backup_copies.kept_history(db, install.own) == set()
    db.execute("DELETE FROM tenants WHERE id = ?", (new,))
    lifecycle.erase(db, keep=lambda: backup_copies.kept_history(db, install.own))
    assert _on_disk(db) == 0


def test_only_the_clients_left_out_are_kept_and_only_as_long_as_the_safety_copy(install, db):  # noqa: F811
    both = _with_history(db, "In both")
    name = install.backup()
    _with_history(db, "New since", "44444444-4444-4444-4444-444444444444")
    install.restore(name)
    gate.let_go(install.cfg.data_dir)
    assert _on_disk(db) == 2
    db.execute("DELETE FROM tenants WHERE id = ?", (both,))
    worker._daily(db, install.own)
    assert _on_disk(db) == 1

    def ended(found):
        found["safety"][0]["until"] = "2026-01-01T00:00:00Z"

    backup_copies.update(db, install.own, ended)
    worker._daily(db, install.own)
    assert _on_disk(db) == 0


def test_a_restore_that_failed_keeps_no_history_of_a_client_deleted_later(install, db, monkeypatch):  # noqa: F811
    from officesentry import restoring

    name = install.backup()
    new = _with_history(db)

    def full(*_args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(restoring, "_swap", full)
    assert install.restore(name)["state"] == "failed"
    assert backup_copies.kept_history(db, install.own) == set()
    db.execute("DELETE FROM tenants WHERE id = ?", (new,))
    worker._daily(db, install.own)
    assert _on_disk(db) == 0


# -- Restoring on the server's command line --------------------------------------------------------------------------


def _by_command(install, name, *more):  # noqa: F811
    path = backup_copies.folder(install.cfg) / name
    cli.main(["restore", str(path), "--unsigned", *more])


@pytest.fixture
def command(install, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cli, "load_config", lambda *a, **k: install.cfg)
    return install


def test_by_command_the_longer_time_is_kept_and_said(command, db, capsys):
    _keep(db, "audit_days", "400")
    name = command.backup()
    _keep(db, "audit_days", "2000")
    backup_copies.store_setting(db, backup_copies.KEEP, "30")
    _by_command(command, name)
    assert retention.load(db, command.cfg).audit_days == 2000 and backup_copies.keep(db, command.cfg) == 30
    assert "Activity log: 400 days → 2000 days" in capsys.readouterr().out


def test_by_command_on_a_new_server_the_backups_times_stand(command, db):
    """Nobody chose the defaults of a server that has no clients yet."""
    _keep(db, "history_signin_days", "90")
    name = command.backup()
    db.execute("DELETE FROM tenants")
    db.execute("DELETE FROM settings WHERE key LIKE 'retention.%'")
    _by_command(command, name)
    assert retention.load(db, command.cfg).history_signin_days == 90


@pytest.mark.parametrize("damaged", [False, True])
def test_by_command_a_client_added_since_keeps_its_history(command, db, monkeypatch, damaged):
    name = command.backup()
    new = _with_history(db)
    key = events.tenant_key(db, new)
    with monkeypatch.context() as patch:
        if damaged:
            patch.setattr(carry_over, "kept_for", _refuses)
        _by_command(command, name)
    worker._daily(db, command.own)
    assert _on_disk(db) == 1 and backup_copies.kept_history(db, command.own) == {key}
    # Nobody else gets its key, so nobody else sees what it left.
    other = store.create_tenant(db, "Another", "55555555-5555-5555-5555-555555555555", None)
    assert events.tenant_key(db, other, create=True) > key
    # Restoring the database from before brings it back with its history, and then it's deleted like any other.
    (saved,) = backup_copies.folder(command.cfg).glob("pre-restore-*")
    _by_command(command, saved.name)
    assert events.counts(db, new)["audits"] == 1
    db.execute("DELETE FROM tenants WHERE id = ?", (new,))
    worker._daily(db, command.own)
    assert _on_disk(db) == 0


def test_by_command_it_goes_when_its_time_is_up(command, db):
    name = command.backup()
    key = events.tenant_key(db, _with_history(db))
    _by_command(command, name)
    for broken in ("null", "[1]", '{"x": 5}', f'{{"{key}": "2026-01-01T00:00:00Z"}}'):
        backup_copies.store_setting(db, backup_copies.LEFT_OUT, broken)
        assert backup_copies.kept_history(db, command.own) == set()
    worker._daily(db, command.own)
    assert _on_disk(db) == 0


def test_a_client_a_command_brought_back_is_deleted_like_any_other(command, db):
    """The portal's restore had left it out, and the worker's record still says so until the worker starts."""
    name = command.backup()
    new = _with_history(db)
    key = events.tenant_key(db, new)
    safety = command.restore(name)["safety"]
    assert backup_copies.kept_history(db, command.own) == {key}
    _by_command(command, safety)
    command.start()
    assert backup_copies.kept_history(db, command.own) == set()


def test_the_portals_restore_keeps_the_last_key_a_command_noted(command, db):
    name = command.backup()
    backup_copies.store_setting(db, events.LAST_KEY, "50")
    command.restore(name)
    new = store.create_tenant(db, "Another", "55555555-5555-5555-5555-555555555555", None)
    assert events.tenant_key(db, new, create=True) == 51


def _refuses(*_args, **_kwargs):
    raise sqlite3.DatabaseError("file is not a database")
