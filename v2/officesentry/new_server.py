"""Restoring onto a new, empty server, from the page that would create its first admin (``web/new_server_pages.py``):
``cloud-restore`` without a terminal.

**Who may.** Nobody has an account yet, so it's whoever has the setup code (``config.setup_token``), which is only in
this server's own output. They could make themselves its first admin anyway. A backup opens with two more things that
no server has: the storage's key and the recovery key. And it's only for a server that has never been used: the worker
looks for itself, before it starts and again before the copy goes in (``_still_empty``), so nothing asked of the portal
can replace a database somebody uses.

**What's typed.** The storage key and the recovery key are sealed to the worker, as certificate keys are
(``tenant_keys.seal``), in a file of their own: never in the database, which goes in a backup. The worker takes the
recovery key out of the file before it does anything else. The rest goes when the restore is done, an admin was made
instead, or ``FORGOTTEN`` is over.

**What isn't trusted.** The server the backup comes from may still be running, in somebody else's hands. So this one
keeps the keys it made for itself, and what was encrypted with the copy's ``secrets.json`` is encrypted again. Every
browser, API token and auditor link is ended, no address counts as ours (``carry_over.onto_new_server``), an app whose
certificate can't be opened gets a new one, and copies go to a folder of their own, or nowhere when they'd be encrypted
to another recovery key than the one that was typed.

After a break-in nobody's password works either, and Microsoft sign-in is off until an Administrator has looked at it.
The same goes for a copy that can't be checked, whatever is said about the old server: anybody who could write to the
storage may have made it. The browser that asked then says which Administrator it is (``web.new_server_pages.now``).

The worker does the restore as it does one on the same server (``restoring.py``): the request, the steps, closing
Office Sentry meanwhile, and nothing sent until somebody has looked things over.
"""

from __future__ import annotations

import json
import secrets
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.fernet import InvalidToken

from . import (
    backup_signing,
    backups,
    carry_over,
    cloud_backups,
    cloud_restore,
    gate,
    own_schema,
    plainfile,
    reset_access,
    restoring,
    s3,
    schedule,
    tasks,
    tenant_keys,
)
from .config import clear_setup_token
from .crypto import Vault
from .db import connect, migrate, transaction
from .restoring import Problem
from .schedule import iso

FILE = "new-server.json"
FORGOTTEN = timedelta(hours=1)
FIND = "new_server_find"
SHOWN = 60  # copies on the page, the newest
LATE = timedelta(days=2)  # stored this long after it says it was made, a copy is pointed out
BY = "setup"  # who the activity log says did it: whoever had the setup code
REASONS = (carry_over.LOST, carry_over.BROKE_IN)
STORAGE = ("endpoint", "region", "bucket", "key_id")


# -- What was typed --------------------------------------------------------------------------------------------------


def read(cfg) -> dict:
    """The storage somebody entered, while it's kept: {} otherwise."""
    try:
        found = json.loads(plainfile.read(cfg.data_dir / FILE))
        fresh = datetime.now(UTC) - datetime.fromisoformat(found["at"]) < FORGOTTEN
        return found if fresh and all(isinstance(found[k], str) for k in ("id", "secret", *STORAGE)) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def forget(cfg) -> None:
    (cfg.data_dir / FILE).unlink(missing_ok=True)


def _bound_to(found: dict, what: str) -> str:
    """What a sealed key belongs to: beside another storage's address, it doesn't open."""
    return " ".join(["new_server", what, found["id"], *(found[k] for k in STORAGE)])


def _seal(conn, vault, value: str, found: dict, what: str) -> str:
    public = tenant_keys.published(conn)
    return tenant_keys.seal(public, value, _bound_to(found, what)) if public else vault.encrypt(value)


def _open(vault, found: dict, what: str) -> str:
    value = found[what]
    try:
        if not tenant_keys.is_sealed(value):
            return vault.decrypt(value)
        if vault.tenant_keys is None:
            raise tenant_keys.TenantKeyError("only the worker can open it")
        return vault.tenant_keys.open(value, _bound_to(found, what))
    except (InvalidToken, tenant_keys.TenantKeyError) as exc:
        raise Problem("What you entered can't be opened by the worker. Enter it again.") from exc


def enter(conn, cfg, vault, fields: dict, secret: str, check: str) -> None:
    """Keep the storage somebody entered, and have the worker look for copies in it. ``check`` is the signature check
    from the note, or "". The caller has checked who's asking, and the fields (``cloud_backups.storage_problem``)."""
    found = {"id": secrets.token_hex(8), "at": iso(datetime.now(UTC)), **{k: fields[k] for k in STORAGE}}
    found |= {"check": check, "secret": _seal(conn, vault, secret, found, "secret")}
    plainfile.replace(cfg.data_dir / FILE, json.dumps(found))
    tasks.enqueue(conn, FIND, key=_key(found), payload={"id": found["id"]}, priority=tasks.PRIORITY_WAITING, user=BY)


def _key(found: dict) -> str:
    return f"{FIND}:{found['id']}"


def looked(conn, found: dict):
    """The worker's look through the storage in ``found``: its task, and what it came back with, or None."""
    task = tasks.latest(conn, _key(found))
    done = task is not None and task["status"] == "succeeded" and task["result"]
    return task, json.loads(task["result"]) if done else None


def used(conn) -> bool:
    """Whether anybody has set this server up."""
    return any(conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in ("users", "tenants"))


@schedule.periodic("new_server")
def _forget_old(ctx) -> None:
    if (ctx.cfg.data_dir / FILE).exists() and (not read(ctx.cfg) or used(ctx.conn)):
        forget(ctx.cfg)


# -- Finding copies ----------------------------------------------------------------------------------------------------


def _checker(cfg, found: dict) -> tuple[backup_signing.Checker | None, backup_signing.Checker | None]:
    """What tells real copies from others: the note's signature check, and this worker's own key, which can be the old
    server's if its key file was put back first. And the worker's own alone."""
    own = backup_signing.signer(cfg)
    return backup_signing.Checker([found["check"]], own) if found["check"] else own, own


def _bucket(found: dict, vault):
    return cloud_backups.open_storage(found, _open(vault, found, "secret"))


@tasks.handler(FIND)
def _find(ctx) -> dict:
    found = read(ctx.cfg)
    if found.get("id") != ctx.payload["id"] or used(ctx.conn):
        raise tasks.TaskFailed("Enter the storage again.")
    said = []
    try:
        store, (checker, own) = _bucket(found, ctx.vault), _checker(ctx.cfg, found)
        ctx.progress("Looking in the storage")
        copies, others = cloud_restore.find(store, checker, said.append)
        if others and not copies and checker is own:  # a new server's own key, and no signature check to go by
            copies, others = cloud_restore.find(store, None, said.append)
    except (Problem, cloud_backups.CloudError, s3.StorageError, backup_signing.SigningKeyError) as exc:
        raise tasks.TaskFailed(str(exc)) from exc
    return {"copies": [_shown(c) for c in copies[:SHOWN]], "found": len(copies), "others": others, "said": said}


def _shown(c: dict) -> dict:
    m = c["manifest"]
    return {
        **{k: c[k] for k in ("folder", "name", "made_at", "db_version", "recovery")},
        "release": str(c.get("release") or "")[:40],
        "bytes": c["file"]["bytes"],
        "unchecked": bool(c.get("unchecked")),
        "stored": m["modified"],
        "late": _late(c["made_at"], m["modified"]),
        "key": m["key"],
        "version": m["version"],
    }


def _late(made_at: str, stored: str) -> bool:
    """Whether the storage got it long after it says it was made. Someone who took the old server over can sign a copy
    with any date on it, but can't store it in the past."""
    try:
        return datetime.fromisoformat(stored) - datetime.fromisoformat(made_at) > LATE
    except (TypeError, ValueError):
        return True


# -- Asking for it -----------------------------------------------------------------------------------------------------


def recovery_key(typed: str):
    """The recovery key in what somebody pasted, the whole note included, or None."""
    try:
        return cloud_restore.ask_for_recovery_key(lambda _: typed)
    except cloud_restore.Stop:
        return None


def ask(conn, cfg, vault, copy: dict, identity, why: str, way_in: str) -> None:
    """Ask the worker to restore ``copy``, one of those it found. ``way_in`` is as for ``restoring.ask``. Raises
    ``Problem``."""
    found = read(cfg)
    if not found:
        raise Problem("The storage's key is only kept for an hour. Enter the storage again.")
    if copy["recovery"] != str(identity.to_public()):
        raise Problem("That recovery key doesn't open this copy. Is it from before you changed it?")
    if used(conn):
        raise Problem("This server isn't empty any more.")
    found["recovery"] = _seal(conn, vault, str(identity), found, "recovery")
    plainfile.replace(cfg.data_dir / FILE, json.dumps(found))
    chosen = {k: copy[k] for k in ("key", "version", "stored", "unchecked")}
    try:
        restoring.ask(cfg, copy["name"], why, BY, way_in=way_in, new_server={**chosen, "id": found["id"]})
    except Problem:
        _drop_recovery(cfg, found)
        raise


def _drop_recovery(cfg, found: dict) -> None:
    kept = {k: v for k, v in found.items() if k != "recovery"}
    plainfile.replace(cfg.data_dir / FILE, json.dumps(kept))


# -- The worker's part ----------------------------------------------------------------------------------------------


def _still_empty(conn) -> None:
    if used(conn):
        raise Problem("This server isn't empty: somebody has set it up. Restore from Settings > Backups there.")


def put_in_place(conn, cfg, vault, asked: dict, work: Path, step, note) -> None:
    """Do what ``ask`` asked for, with ``restoring``'s own steps. ``note`` writes in its file. Raises ``Problem`` and
    whatever else ``restoring`` turns into words."""
    found, chosen, why = read(cfg), asked["new_server"], asked["why"]
    if found and found["id"] == chosen["id"] and "recovery" in found:
        _drop_recovery(cfg, found)
    else:
        raise Problem("What you entered isn't here any more. Enter the storage again.")
    if why not in REASONS:
        raise Problem("It doesn't say why, so it wasn't started.")
    _still_empty(conn)
    step("check")
    identity = recovery_key(_open(vault, found, "recovery"))
    copy, store = _chosen(cfg, vault, found, chosen)
    try:
        saved, keys = cloud_restore.download(cfg, store, copy, identity, work, restoring.log.info)
    except cloud_restore.Stop as exc:
        raise Problem(str(exc)) from exc
    with backups._unpacked(saved, work) as plain:
        backups.check_backup(plain)
        step("upgrade")
        want = carry_over.Asked(why, BY, unchecked=bool(copy.get("unchecked")))
        said = _ready(cfg, vault, plain, keys, copy, want, str(identity.to_public()), asked["id"])
        backups.restore_events(
            work / backups.EVENTS,
            cfg.data_dir / backups.EVENTS,
            {e["rel"]: e["plain_sha256"] for e in copy["events"]},
        )
        said["history_missing"] = restoring._not_back(cfg, plain, copy, work)
        note(made_at=copy["made_at"], said=said, reset=want.resets)
        step("swap")
        gate.hold(cfg.data_dir, BY, asked["id"])
        _still_empty(conn)
        restoring._swap(conn, plain)
    forget(cfg)
    clear_setup_token(cfg.data_dir)


def _chosen(cfg, vault, found: dict, chosen: dict) -> tuple[dict, object]:
    """What the storage has now under the name and version that were chosen, read and checked again: what the portal
    says of a copy is only which one."""
    store, (checker, _) = _bucket(found, vault), _checker(cfg, found)
    if chosen["unchecked"] is True and not found["check"]:
        checker = None
    if cloud_backups.MANIFEST.fullmatch(chosen["key"]):
        there = s3.Version(chosen["key"], chosen["version"], 0, chosen["stored"])
        for copy in cloud_backups.read_copies(store, [there], checker):
            return copy, store
    raise Problem("That copy isn't in the storage any more, or can't be checked. Look again.")


def _ready(
    cfg, vault, plain: Path, keys: dict, copy_facts: dict, asked: carry_over.Asked, recovery: str, ident: str
) -> dict:
    """``restoring._ready``, for a server with nothing of its own to keep but its keys. ``recovery`` is the public half
    of the recovery key that was typed."""
    from .__main__ import reencrypt_all

    both = Vault([*cfg.encryption_keys, *keys["encryption_keys"]], vault.tenant_keys)
    with closing(connect(plain)) as copy:
        copy.execute("PRAGMA secure_delete = ON")
        try:
            with transaction(copy):
                own_schema.keep_only_ours(copy)
        except own_schema.Altered as exc:
            raise Problem(f"{exc} Choose another copy, from before that.") from exc
        migrate(copy)
        with carry_over.beside(copy, cfg.db_path):
            carry_over.onto_new_server(copy, BY, asked.why)
        if not copy_facts["events"]:  # they'd say months were read that aren't here
            copy.execute("DELETE FROM event_cursors")
        said = {"new_server": True, "clients": copy.execute("SELECT COUNT(*) FROM tenants").fetchone()[0]}
        if asked.resets:
            said["microsoft"] = bool(reset_access.reset_every_sign_in(copy, BY)["microsoft"])
        try:
            reencrypt_all(copy, both)
        except InvalidToken as exc:
            raise Problem(
                "Some of this copy's stored passwords can't be opened with the keys that came with it. Choose another."
            ) from exc
        try:
            missing = tenant_keys.missing(copy, both.tenant_keys)
            said["certificates"] = tenant_keys.start_again(copy, both, cfg, BY) if missing else []
        except tenant_keys.TenantKeyError as exc:
            raise Problem(str(exc)) from exc
        tenant_keys.seal_everything(copy, both)
        said["storage"] = _own_folder(cfg, copy, copy_facts, asked.why, recovery)
        if copy.execute("PRAGMA foreign_key_check").fetchone():
            raise Problem("The copy doesn't fit together after the upgrade, so it can't be used. Choose another.")
        restoring._sign_off(copy, asked, copy_facts["made_at"], ident, " onto a new server")
        copy.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if (problem := copy.execute("PRAGMA quick_check").fetchone()[0]) != "ok":
            raise Problem(f"The copy is damaged ({problem}). Choose another.")
        return said


def _own_folder(cfg, copy, facts: dict, why: str, recovery: str) -> dict | None:
    """Have this server's copies go to a folder of their own: the old one may still be sending its. Not when this one
    has the keys the old one signed with, after a loss: then it goes on where that stopped. And nowhere when they'd be
    encrypted to another recovery key than ``recovery``: it may be somebody else's. What the page says of it."""
    if dropped := cloud_backups.forget_unless(copy, recovery, BY):
        return {"bucket": dropped, "dropped": True}
    if (d := cloud_backups.destination(copy)) is None:
        return None
    own = backup_signing.signer(cfg)
    signed = own is not None and not facts.get("unchecked") and own.accepts(facts["key"])
    goes_on = signed and why == carry_over.LOST
    if not goes_on:
        with transaction(copy):
            cloud_backups.new_folder(copy)
    return {"bucket": d["bucket"], "old_folder": None if goes_on else d["folder"]}
