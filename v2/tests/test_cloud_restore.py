"""Getting a cloud copy back onto a new server (cloud_restore.py), from nothing but the storage and the saved note."""

import dataclasses
import getpass
import json
import sqlite3
from contextlib import closing

import pytest

from officesentry import __main__ as cli
from officesentry import backup_signing, cloud_backups, tenant_keys
from officesentry.config import load_config
from officesentry.crypto import Vault
from officesentry.db import connect
from tests.test_backup_copies import worker  # noqa: F401 (a fixture)
from tests.test_cloud_backups import DAY, Clock, cloud  # noqa: F401 (a fixture)

STORAGE = ["s3.eu-test-1.storage.example/", "backups", "eu-test-1", "KEYID123"]


@pytest.fixture
def new(cloud, tmp_path):  # noqa: F811
    """A server that was just installed, after two nights on the old one."""
    cloud.night()
    cloud.night(1)
    return load_config(
        data_dir=tmp_path / "new" / "data",
        secrets_file=tmp_path / "new" / "keys" / "secrets.json",
        tenant_keys_file=tmp_path / "new" / "tenant-keys" / tenant_keys.FILE_NAME,
    )


@pytest.fixture
def answer(monkeypatch, capsys):
    """Run the command with ``answers`` to its questions, all of which have to be asked. Returns what it said."""

    def run(cfg, answers, hidden):
        left, left_hidden = iter(answers), iter(hidden)
        monkeypatch.setattr("builtins.input", lambda prompt="": next(left))
        monkeypatch.setattr(getpass, "getpass", lambda prompt="": next(left_hidden))
        capsys.readouterr()
        try:
            cli.cmd_cloud_restore(type("Args", (), {"force": False}), cfg)
            why = ""
        except SystemExit as exc:
            why = str(exc)
        assert list(left) == [] and list(left_hidden) == []
        return capsys.readouterr().out + why

    return run


def _signature(cloud):  # noqa: F811
    return backup_signing.signer(cloud.own).public


def _untouched(cfg, before):
    return not cfg.db_path.exists() and json.loads(cfg.secrets_path.read_text(encoding="utf-8")) == before


def _keys(cfg):
    return json.loads(cfg.secrets_path.read_text(encoding="utf-8"))


def test_a_lost_server_comes_back_from_the_storage_and_the_note(cloud, cfg, new, answer):  # noqa: F811
    throwaway = _keys(new)
    said = answer(
        new,
        [*STORAGE, f"Signature check: {_signature(cloud)}", "", "yes"],
        ["storage-secret", f"Recovery key: {cloud.recovery}"],
    )
    assert "2026-12-24 03:3" in said and "2 clients" in said and "Not restored" not in said, said
    with closing(connect(new.db_path)) as conn:
        clients = "SELECT name FROM tenants ORDER BY name"
        assert [*map(tuple, conn.execute(clients))] == [*map(tuple, cloud.db.execute(clients))] != []
    assert (new.data_dir / "events" / "signins" / "2026-11.db").exists()
    assert _keys(new) == {
        "secret_key": cfg.secret_key,
        "encryption_keys": [*cfg.encryption_keys, *throwaway["encryption_keys"]],
    }
    after = load_config(data_dir=new.data_dir, secrets_file=new.secrets_file, tenant_keys_file=new.tenant_keys_file)
    assert Vault(after.encryption_keys).decrypt(Vault(cfg.encryption_keys).encrypt("a password")) == "a password"
    assert "tenant-keys.json" in said  # the one thing that isn't in any copy
    assert not list((new.data_dir / "backups").glob(".cloud-*"))
    for secret in (cloud.recovery, "storage-secret", cfg.secret_key, *cfg.encryption_keys):
        assert secret not in said


def test_without_the_workers_own_keys_the_storage_key_is_entered_again(cloud, cfg, new, answer):  # noqa: F811
    answer(new, [*STORAGE, _signature(cloud), "", "yes"], ["storage-secret", cloud.recovery])
    after = load_config(data_dir=new.data_dir, secrets_file=new.secrets_file, tenant_keys_file=new.tenant_keys_file)
    cli.cmd_tenant_keys(type("Args", (), {"lost": True, "yes": True}), after)
    after.is_worker = True
    vault = Vault(after.encryption_keys, tenant_keys.read(after))
    with closing(connect(new.db_path)) as conn:
        tenant_keys.seal_everything(conn, vault)
        assert "Enter it again on Settings" in cloud_backups.check(conn, after, vault)["error"]
        was = dict(cloud_backups.destination(conn))
        cloud_backups.save(conn, Vault(after.encryption_keys), was, "storage-secret", "someone")
        assert cloud_backups.check(conn, after, vault)["ok"]
        assert cloud_backups.destination(conn)["folder"] == was["folder"]


def test_with_the_workers_own_keys_back_it_goes_on_where_it_stopped(cloud, cfg, new, answer):  # noqa: F811
    new.tenant_keys_file.parent.mkdir(parents=True)
    new.tenant_keys_file.write_bytes(cloud.own.tenant_keys_file.read_bytes())
    said = answer(new, [*STORAGE, "", "", "yes"], ["storage-secret", cloud.recovery])
    assert "Nothing shows" not in said and "Not restored" not in said, said
    own = dataclasses.replace(new, is_worker=True, encryption_keys=cfg.encryption_keys)
    with closing(connect(new.db_path)) as conn:
        assert "open with this worker's key" in tenant_keys.backup_note(conn, own)
        d = cloud_backups.destination(conn)
        store_ = cloud_backups.bucket(d, Vault(cfg.encryption_keys, tenant_keys.read(own)))
        assert len(cloud_backups.catalogue(store_, d["folder"], backup_signing.signer(own))) == 2


@pytest.mark.parametrize(
    "answers, hidden, says",
    [
        (["http://storage.example", "backups", "x", "KEYID123"], ["storage-secret"], "starts with https"),
        (["storage.example", "Not A Bucket", "x", "KEYID123"], ["storage-secret"], "isn't a bucket name"),
        ([*STORAGE], ["storage-secret", "nope"], "isn't a whole recovery key"),
        ([*STORAGE, "nope"], ["storage-secret", "RECOVERY"], "isn't a signature check"),
        ([*STORAGE, "SIGNATURE"], ["wrong", "RECOVERY"], "refused the secret key"),
        ([*STORAGE, "SIGNATURE", "9"], ["storage-secret", "RECOVERY"], "no copy 9"),
        ([*STORAGE, "SIGNATURE", "1", "no"], ["storage-secret", "RECOVERY"], "Nothing was changed"),
        ([*STORAGE, "SIGNATURE", "1"], ["storage-secret", "ANOTHER"], "doesn't open this copy"),
        ([*STORAGE, "FORGED"], ["storage-secret", "RECOVERY"], "None of them can be used"),
        ([*STORAGE, "", "1", "no"], ["storage-secret", "RECOVERY"], "Nothing shows that this copy came from"),
    ],
)
def test_anything_wrong_changes_nothing(cloud, new, answer, answers, hidden, says):  # noqa: F811
    before = _keys(new)
    real = {
        "RECOVERY": cloud.recovery,
        "ANOTHER": cloud_backups.new_identity()[0],
        "SIGNATURE": _signature(cloud),
        "FORGED": backup_signing.Signer([backup_signing.new_key()]).public,
    }
    said = answer(new, [real.get(a, a) for a in answers], [real.get(h, h) for h in hidden])
    assert says in said and "Not restored" in said, said
    assert _untouched(new, before)


def test_without_anything_to_check_it_with_it_says_so_and_still_works(cloud, new, answer):  # noqa: F811
    said = answer(new, [*STORAGE, "", "", "yes", "yes"], ["storage-secret", cloud.recovery])
    assert "Nothing shows that this copy came from your server" in said and "stored 2026-12-24" in said
    assert "Not restored" not in said and new.db_path.exists()


def test_a_restore_that_fails_puts_the_keys_back(cloud, new, answer, monkeypatch):  # noqa: F811
    before = _keys(new)

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr("officesentry.backups._remove_stale_journal", fail)
    with pytest.raises(sqlite3.OperationalError):
        answer(new, [*STORAGE, _signature(cloud), "", "yes"], ["storage-secret", cloud.recovery])
    assert _keys(new) == before


def test_what_someone_else_put_in_the_bucket_is_left_out(cloud, new, answer):  # noqa: F811
    copy = cloud.state["copies"][-1]
    fake = {**copy, "name": "officesentry-20991231-000000.db.gz", "made_at": "2099-12-31T00:00:00Z"}
    signer = backup_signing.Signer([backup_signing.new_key()])
    where = cloud_backups.destination(cloud.db)["folder"]
    cloud.storage.put(f"{where}/copies/officesentry-20991231-000000.json", signer.sign(fake, "cloud copy").encode())
    said = answer(new, [*STORAGE, _signature(cloud), "", "yes"], ["storage-secret", cloud.recovery])
    assert "1 copy there doesn't match your signature check, so it is left out" in said and "2099" not in said, said
