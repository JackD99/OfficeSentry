"""Each time a finding opens and closes is kept, with how it closed (finding_history.py, closing.py, migration 0092)."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import closing, finding_history, findings, retention, store
from officesentry import db as db_module
from officesentry.checks import RULES
from officesentry.db import connect, migrate

NOW = datetime.now(UTC).replace(microsecond=0)


def iso(when: datetime) -> str:
    return when.strftime(findings.ISO)


class Client:
    """One client's stored collections, and a sync after each."""

    def __init__(self, db, tenant_id):
        self.db, self.id, self.at = db, tenant_id, NOW - timedelta(days=30)

    def read(self, collector, status="succeeded", truncated=False, **kinds):
        run = self.db.execute(
            "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, started_at, finished_at, truncated)"
            " VALUES (?, ?, ?, 'schedule', ?, ?, ?, ?)",
            (self.id, collector, status, *(iso(self.at),) * 3, int(truncated)),
        ).lastrowid
        for kind, rows in kinds.items():
            store.add_objects(
                self.db, run, kind, [(r["_id"], {k: v for k, v in r.items() if k != "_id"}) for r in rows]
            )

    def sync(self, **how):
        findings.sync(self.db, store.get_tenant(self.db, self.id), self.at, **how)

    def later(self, **time):
        self.at += timedelta(**time)

    def row(self, rule, object_id):
        return self.db.execute(
            "SELECT * FROM findings WHERE tenant_id = ? AND rule_key = ? AND object_id = ?", (self.id, rule, object_id)
        ).fetchone()

    def spells(self, rule, object_id):
        return finding_history.spells(self.db, [self.id])[self.row(rule, object_id)["id"]]


@pytest.fixture
def alpha(db, two_tenants):
    return Client(db, two_tenants[0])


def person(uid, **more):
    return {
        "_id": uid,
        "userPrincipalName": f"{uid}@x.com",
        "displayName": uid,
        "accountEnabled": True,
        "userType": "Member",
        "licensed": False,
        "createdDateTime": "2020-01-01T00:00:00Z",
        **more,
    }


def leaver(uid="lee", **more):
    return person(uid, **{"accountEnabled": False, "licensed": True, "skuIds": ["sku"], **more})


def users(client, *people, **how):
    client.read("users", user=[person("ann"), *people], **how)
    client.sync()


RULE = "licensed_disabled"


def test_fixed_and_reopened_twice_leaves_two_past_rows(alpha):
    times = []
    for _ in range(2):
        users(alpha, leaver())
        times.append(iso(alpha.at))
        alpha.later(days=2)
        users(alpha, leaver(licensed=False, skuIds=[]))
        times.append(iso(alpha.at))
        alpha.later(days=2)
    users(alpha, leaver())
    alpha.sync()  # nothing new was read: nothing is stored twice
    past = alpha.db.execute("SELECT * FROM past_findings").fetchall()
    assert [(r["opened_at"], r["resolved_at"], r["resolved_how"]) for r in past] == [
        (times[0], times[1], "put_right"),
        (times[2], times[3], "put_right"),
    ]
    spells = alpha.spells(RULE, "lee")
    assert len(spells) == 3 and spells[-1].resolved_at is None and spells[-1].opened_at == iso(alpha.at)
    assert len(finding_history.problems(spells)) == 3
    row = alpha.row(RULE, "lee")
    assert row["first_seen"] == times[0] and row["resolved_how"] is None and row["resolved_after"] is None


def test_each_time_says_what_it_happened_between(alpha):
    users(alpha)
    alpha.later(minutes=15)
    before = iso(alpha.at)
    users(alpha)
    alpha.later(minutes=15)
    users(alpha, leaver())
    row = alpha.row(RULE, "lee")
    assert (row["opened_after"], row["opened_at"]) == (before, iso(alpha.at))
    before = iso(alpha.at)
    alpha.later(minutes=15)
    alpha.read("users", status="failed")  # says nothing
    alpha.later(minutes=15)
    users(alpha, leaver(licensed=False))
    row = alpha.row(RULE, "lee")
    assert (row["resolved_after"], row["resolved_at"]) == (before, iso(alpha.at))


def test_the_time_before_isnt_guessed(alpha):
    """What a check finds the first time it can look at a thing may have been there all along."""

    def sites(available=True, **owners):
        status = {"_id": "s", "available": available, "reason": None if available else "consent"}
        rows = [{"_id": s, "name": s, "url": f"https://x/{s}", "ownerCount": n} for s, n in owners.items()]
        alpha.read("site_access", site=rows, access_status=[status])
        alpha.sync()

    sites(available=False)  # waiting for the permission
    alpha.later(days=1)
    sites(a=1, b=2, c=None)
    alpha.later(days=1)
    sites(a=1, b=1, c=1)
    after = {s: alpha.row("site_owners", s)["opened_after"] for s in "abc"}
    assert after == {"a": None, "b": iso(alpha.at - timedelta(days=1)), "c": None}


def test_a_caller_can_say_when_it_was_read_before(alpha):
    users(alpha)
    alpha.later(hours=1)
    alpha.read("users", user=[person("ann"), leaver()])
    known = iso(alpha.at - timedelta(minutes=15))
    alpha.sync(read_before={"users": known})
    assert alpha.row(RULE, "lee")["opened_after"] == known


def test_a_gap_under_a_day_is_the_same_problem_and_every_time_is_kept(alpha):
    for gap in ({"hours": 23, "minutes": 59}, {"hours": 24}, {"hours": 1}):
        users(alpha, leaver())
        alpha.later(hours=1)
        users(alpha, leaver(licensed=False))
        alpha.later(**gap)
    users(alpha, leaver())
    spells = alpha.spells(RULE, "lee")
    assert len(spells) == 4 and [len(p) for p in finding_history.problems(spells)] == [2, 2]


def test_a_deleted_account_was_removed_and_an_enabled_one_no_longer_applies(alpha):
    users(alpha, leaver("gone"), leaver("back"), leaver("fixed"))
    alpha.later(days=1)
    users(alpha, person("back", licensed=True), leaver("fixed", licensed=False))
    how = {x: alpha.row(RULE, x)["resolved_how"] for x in ("gone", "back", "fixed")}
    assert how == {"gone": "removed", "back": "not_applicable", "fixed": "put_right"}


def test_a_list_that_was_cut_short_proves_nothing_was_removed(alpha):
    users(alpha, leaver(), truncated=True, status="partial")
    alpha.later(days=1)
    users(alpha, truncated=True, status="partial")
    row = alpha.row(RULE, "lee")
    assert row["resolved_at"] and row["resolved_how"] is None


def test_a_night_read_in_part_never_counts_as_fixed(alpha):
    """It stays open for three days. After that it closes, and nothing says how."""
    users(alpha, leaver())
    for night in range(1, 5):
        alpha.later(days=1)
        users(alpha, status="partial")
        row = alpha.row(RULE, "lee")
        assert (row["resolved_at"] is None) == (night <= 3)
    assert row["resolved_how"] is None
    alpha.later(days=1)
    users(alpha, leaver())
    assert len(alpha.spells(RULE, "lee")) == 2


def test_what_another_source_says_on_such_a_night_still_counts(alpha):
    shared = {"_id": "m1", "PrimarySmtpAddress": "info@x.com", "RecipientTypeDetails": "SharedMailbox"}
    shared["ExternalDirectoryObjectId"] = "info"
    status = [{"_id": "s", "available": True}]
    alpha.read("mailboxes", mailbox=[shared], exchange_status=status)
    users(alpha, person("info"))
    alpha.later(days=1)
    alpha.read("mailboxes", mailbox=[], exchange_status=status, status="partial")
    users(alpha, person("info", accountEnabled=False))
    row = alpha.row("shared_mailbox_signin", "m1")
    assert row["resolved_at"] and row["resolved_how"] == "put_right"


def test_a_source_always_read_in_part_is_believed_unless_microsoft_didnt_answer(alpha):
    for answered, how in ((True, "removed"), (False, None)):
        users(alpha, leaver(), status="partial")  # no Entra ID P1, say
        alpha.later(days=1)
        alpha.read("users", user=[person("ann")], status="partial")
        if not answered:
            run = alpha.db.execute("SELECT MAX(id) FROM runs").fetchone()[0]
            store.log_event(alpha.db, run, "warning", "Microsoft didn't answer for 2 groups")
        alpha.sync()
        assert alpha.row(RULE, "lee")["resolved_how"] == how
        alpha.later(days=2)


def test_a_part_that_wasnt_read_isnt_the_time_before(alpha):
    users(alpha)
    read = iso(alpha.at)
    alpha.later(days=1)
    users(alpha, status="partial")
    alpha.later(days=1)
    users(alpha, leaver())
    assert alpha.row(RULE, "lee")["opened_after"] == read


def devices(client, *managed, entra=()):
    client.read(
        "devices",
        managed_device=list(managed),
        entra_device=list(entra),
        intune_status=[{"_id": "s", "available": True}],
    )
    client.sync()


def pc(mid, **more):
    return {
        "_id": mid,
        "deviceName": mid,
        "operatingSystem": "Windows",
        "osVersion": "10.0.26200.1",
        "managedDeviceOwnerType": "company",
        "azureADDeviceId": f"aad-{mid}",
        "complianceState": "compliant",
        "isEncrypted": False,
        "lastSyncDateTime": iso(NOW),
        **more,
    }


def test_devices(alpha):
    devices(alpha, *(pc(x) for x in ("fixed", "sold", "personal", "stays")))
    alpha.later(days=1)
    devices(alpha, pc("fixed", isEncrypted=True), pc("personal", managedDeviceOwnerType="personal"), pc("stays"))
    how = {x: alpha.row("device_encryption", x)["resolved_how"] for x in ("fixed", "sold", "personal", "stays")}
    assert how == {"fixed": "put_right", "sold": "removed", "personal": "not_applicable", "stays": None}
    assert alpha.row("device_encryption", "stays")["resolved_at"] is None


def test_the_last_company_computer_goes(alpha):
    """The check then has nothing left to look at, and closes what it found."""
    devices(alpha, pc("a"), pc("b"))
    alpha.later(days=1)
    devices(alpha, pc("a", managedDeviceOwnerType="personal"))
    how = [alpha.row("device_encryption", x)["resolved_how"] for x in "ab"]
    assert how == ["not_applicable", "removed"]


def test_a_changed_check_says_nothing_of_how_or_when(alpha, monkeypatch):
    users(alpha, leaver())
    alpha.later(days=1)
    rule = next(r for r in RULES if r.key == RULE)
    monkeypatch.setattr(rule, "revised", "9.9")
    alpha.read("users", user=[person("ann")])
    alpha.sync()
    row = alpha.row(RULE, "lee")
    assert (row["check_update"], row["resolved_how"], row["resolved_after"]) == ("closed", None, None)
    monkeypatch.setattr(rule, "revised", "9.9.1")
    alpha.later(days=3)
    users(alpha, leaver())
    past, now = alpha.spells(RULE, "lee")
    assert past.check_update == "closed" and now.check_update == "opened"
    assert now.opened_at == iso(alpha.at)  # though reopened_at leaves it out, since it isn't news


def test_every_check_has_a_way_to_say_how():
    """A new check goes in one of these: whether its things are in a list, and if not, whether it can be told."""
    parts = [set(closing.WAYS), set(closing.OTHERS), closing.WHOLE_CLIENT, closing.CANT_TELL]
    assert set().union(*parts) == {r.key for r in RULES} and sum(map(len, parts)) == len(RULES)


def test_damaged_data_doesnt_stop_a_sync(alpha, monkeypatch):
    users(alpha, leaver())

    def broken(*args):
        raise TypeError

    monkeypatch.setitem(closing.WAYS, RULE, closing.Way(closing.USERS, broken))
    alpha.later(days=1)
    users(alpha, leaver(licensed=False))
    row = alpha.row(RULE, "lee")
    assert row["resolved_at"] and row["resolved_how"] is None


def test_past_times_go_with_the_resolved_findings_setting(alpha, two_tenants):
    other = Client(alpha.db, two_tenants[1])
    for c in (alpha, other):
        users(c, leaver("first"))  # a client's first findings are never deleted
        c.later(days=1)
        for _ in range(2):
            users(c, leaver("first"), leaver())
            c.later(days=5)
            users(c, leaver("first"))
            c.later(days=5)
        users(c, leaver("first"), leaver())
    policy = retention.Policy(findings_days=15)
    counted = retention.dry_run(alpha.db, policy, "UTC", NOW, tenant_id=alpha.id)["findings_days"]
    deleted = retention.prune_findings(alpha.db, 15, now=NOW, whose=store.Whose.only([alpha.id]))
    assert counted == deleted == 1
    assert len(alpha.spells(RULE, "lee")) == 2 and len(other.spells(RULE, "lee")) == 3
    alpha.db.execute("DELETE FROM findings WHERE tenant_id = ?", (other.id,))
    left = alpha.db.execute("SELECT DISTINCT tenant_id FROM past_findings").fetchall()
    assert [r[0] for r in left] == [alpha.id]


def test_the_migration_starts_from_what_each_row_knows(tmp_path):
    old = connect(tmp_path / "old.db")
    folder = tmp_path / "migrations"
    folder.mkdir()
    for f in db_module.MIGRATIONS_DIR.glob("*.sql"):
        if int(f.name[:4]) < 92:
            (folder / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.MonkeyPatch.context() as m:
        m.setattr(db_module, "MIGRATIONS_DIR", folder)
        migrate(old)
    old.execute("INSERT INTO tenants (id, name, tenant_ref, created_at) VALUES (1, 'A', 'a', '2026-01-01T00:00:00Z')")
    insert = (
        "INSERT INTO findings (id, tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen,"
        " reopened_at, resolved_at) VALUES (?, 1, 'smtp_auth', ?, 'low', 'x', 'x', '2026-01-01', '2026-03-01', ?, ?)"
    )
    old.execute(insert, (1, "a", None, "2026-02-01"))
    old.execute(insert, (2, "b", "2026-02-02", None))
    migrate(old)
    got = finding_history.spells(old, [1])
    assert [(s.opened_at, s.resolved_at, s.how) for i in (1, 2) for s in got[i]] == [
        ("2026-01-01", "2026-02-01", None),
        ("2026-02-02", None, None),
    ]
    old.close()
