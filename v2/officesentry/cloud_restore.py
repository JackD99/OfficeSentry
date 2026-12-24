"""Getting a cloud copy back onto a server, with nothing but the note saved beside the recovery key: the
``cloud-restore`` command (DEPLOY.md, "Restoring from the cloud").

It asks for what it needs and never takes a key as an argument, which would stay in the shell's history. Nothing
on the server changes until the chosen copy has been downloaded, opened and checked, and the last question answered.

The storage isn't believed about what's in it. What says a copy came from Office Sentry is its signature, checked with
the *signature check* from the note, or with the worker's own key when ``tenant-keys.json`` was put back first. With
nothing to check a copy by, it's put right before it goes in (``_trust_nothing``): nobody in it can sign in, and this
server keeps its own keys. Nor is anything sent to the people in it until somebody has looked things over.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
from collections.abc import Callable
from contextlib import closing, nullcontext
from pathlib import Path

import pyrage
from cryptography.fernet import InvalidToken

from . import (
    backup_copies,
    backup_signing,
    backups,
    cloud_backups,
    config,
    gate,
    own_schema,
    plainfile,
    reset_access,
    restoring,
    s3,
)
from .crypto import Vault
from .db import connect, latest_version, migrate, transaction
from .devices import parse_ts
from .text import plural

RECOVERY = re.compile(r"AGE-SECRET-KEY-1[02-9AC-HJ-NP-Z]{58}")
SHOWN = 15


class Stop(Exception):
    """Not restored, and why, in words for people."""


def ask_for_storage(ask: Callable[[str], str], ask_hidden: Callable[[str], str]) -> s3.Bucket:
    typed = {"endpoint": ask("Storage address: "), "region": "", "key_id": ""}
    provider = cloud_backups.provider_of(cloud_backups.address(typed["endpoint"]))[0]
    typed["bucket"] = ask("Container: " if provider == "azure" else "Bucket: ").strip()
    if provider == "other":
        typed["region"] = ask("Region (Enter for us-east-1): ").strip()
    if provider != "azure":
        typed["key_id"] = ask("Key ID: ").strip()
    what = "SAS token" if provider == "azure" else "Secret key"
    fields, secret = cloud_backups.filled_in(typed, ask_hidden(f"{what} (it isn't shown as you type): ").strip())
    if problem := cloud_backups.storage_problem(fields, secret, reading=True):
        raise Stop(problem)
    return cloud_backups.open_storage(fields, secret)


def ask_for_recovery_key(ask_hidden: Callable[[str], str]) -> pyrage.x25519.Identity:
    found = RECOVERY.search(ask_hidden("Recovery key (the line with AGE-SECRET-KEY-1 in it): ").upper())
    try:
        return pyrage.x25519.Identity.from_str(found[0] if found else "")
    except pyrage.IdentityError as exc:
        raise Stop("That isn't a whole recovery key. It starts with AGE-SECRET-KEY-1.") from exc


def ask_for_checker(own, ask: Callable[[str], str]) -> backup_signing.Checker | None:
    """What tells real copies from others: the note's signature check, and this worker's own key if it has one.
    None when neither is there."""
    typed = ask("Signature check (from the same note, or Enter if you don't have it): ").strip()
    typed = typed.removeprefix("Signature check:").strip()
    if not typed:
        return own
    try:
        return backup_signing.Checker([typed], own)
    except backup_signing.SigningKeyError as exc:
        raise Stop("That isn't a signature check. It's 44 letters, numbers and dashes, ending in =.") from exc


def find(
    store: s3.Bucket, checker: backup_signing.Checker | None, say: Callable[[str], None]
) -> tuple[list[dict], int]:
    """The copies in the bucket, newest first, from every server that used it, and how many ``checker`` didn't
    accept. With no checker, none can be told from a forgery, and each says so (``unchecked``)."""
    there, more = cloud_backups.manifests(store, "officesentry-")
    if more:
        say(
            f"There are more than {len(there):,} files there that look like copies, which somebody else must have "
            f"stored. Only the {len(there) // 2:,} stored first and the {len(there) // 2:,} stored last are looked at."
        )
    copies = cloud_backups.read_copies(store, there, checker)
    stored = {(v.key, v.id): v.modified for v in there}
    for c in copies:  # nobody can say a file was stored earlier than it was
        c["manifest"]["modified"] = stored[c["manifest"]["key"], c["manifest"]["version"]]
    others = {v.key for v in there} - {c["manifest"]["key"] for c in copies}
    # The newest server's first, and each server's together.
    newest = {c["folder"]: c["made_at"] for c in copies}
    return sorted(copies, key=lambda c: (newest[c["folder"]], c["folder"], c["made_at"]), reverse=True), len(others)


def _line(number: int, c: dict) -> str:
    made = c["made_at"][:16].replace("T", " ")
    notes = [f"database version {c['db_version']}", f"{c['file']['bytes'] / 2**20:,.1f} MB"]
    if c["db_version"] > latest_version():
        notes.append("needs a newer Office Sentry than this one")
    if c.get("unchecked") and (stored := parse_ts(c["manifest"]["modified"])):
        notes.append(f"stored {stored:%Y-%m-%d %H:%M}")
    return f"{number:>3}. {made} UTC  {', '.join(notes)}"


def choose(copies: list[dict], ask: Callable[[str], str], say: Callable[[str], None]) -> dict:
    several = len({c["folder"] for c in copies}) > 1
    folder = None
    for number, c in enumerate(copies[:SHOWN], 1):
        if several and c["folder"] != folder:
            folder = c["folder"]
            say(f"In {folder}:")
        say(_line(number, c))
    if len(copies) > SHOWN:
        say(f"     and {plural(len(copies) - SHOWN, 'older copy', 'older copies')}, up to number {len(copies)}")
    typed = ask("Which one? (Enter for 1, the newest): ").strip() or "1"
    if not typed.isdecimal() or not 1 <= int(typed) <= len(copies):
        raise Stop(f"There's no copy {typed}.")
    return copies[int(typed) - 1]


def download(cfg, store: s3.Bucket, copy: dict, identity, into: Path, say: Callable[[str], None]) -> tuple[Path, dict]:
    """The copy, opened and checked, in ``into``, and the ``secrets.json`` that goes with it."""
    if copy["db_version"] > latest_version():
        raise Stop("That copy is from a newer Office Sentry. Install that version or later, then try again.")
    keys = cloud_backups.open_keys(store, copy, identity)
    backups.check_space(into, 2 * sum(p["bytes"] for p in (copy["file"], *copy["events"])), compress=False)
    saved = cloud_backups.fetch(store, copy, [identity], into, say)
    say("Checking the database in it")
    found = backups.inspect(saved)
    say(f"It opens, and has {plural(found['tenants'], 'client')} in it.")
    return saved, keys


def put_back_keys(cfg, keys: dict) -> Callable[[], None]:
    """Save the copy's ``secrets.json`` here. The keys this server had stay in it, after the copy's own, so that
    the database being replaced can still be opened too. Returns what undoes it."""
    path = cfg.secrets_path
    try:
        before = plainfile.read(path)
    except FileNotFoundError:
        before = None
    every = list(dict.fromkeys([*keys["encryption_keys"], *cfg.encryption_keys]))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    config.write_private(path, json.dumps({"secret_key": keys["secret_key"], "encryption_keys": every}))

    def undo() -> None:
        if before is None:
            path.unlink(missing_ok=True)
        else:
            config.write_private(path, before)

    return undo


def _trust_nothing(cfg, plain: Path, keys: dict, recovery: str, keep_sign_ins: bool, ident: str, say) -> None:
    """Change a downloaded copy that nobody can check, before it's put in place. ``keep_sign_ins`` is for somebody who
    knows it's theirs. The keys in ``keys`` came with it, so what's encrypted with them is encrypted again with this
    server's, which stay. ``recovery`` is the public half of the recovery key that was typed. The copy is marked with
    ``ident``, by which ``_hold`` knows whether it went in."""
    from .__main__ import reencrypt_all

    with closing(connect(plain)) as copy:
        copy.execute("PRAGMA secure_delete = ON")
        try:
            with transaction(copy):
                own_schema.keep_only_ours(copy)
        except own_schema.Altered as exc:
            raise Stop(f"{exc} Nothing was changed. Choose another copy.") from exc
        migrate(copy, backup=False)
        if not keep_sign_ins:
            reset_access.reset_every_sign_in(copy, "cli")
        try:
            reencrypt_all(copy, Vault([*cfg.encryption_keys, *keys["encryption_keys"]]))
        except InvalidToken as exc:
            raise Stop(
                "Some of this copy's stored passwords can't be opened with the keys that came with it. Nothing was "
                "changed. Choose another copy."
            ) from exc
        if bucket := cloud_backups.forget_unless(copy, recovery, "cli"):
            say(
                f"Cloud backups will be off: in this copy they went to the bucket {bucket}, encrypted to another "
                "recovery key than yours. Connect your storage again on Settings > Backups."
            )
        with transaction(copy):
            backup_copies.store_setting(copy, restoring.DONE_KEY, ident)
        copy.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def _went_in(cfg, ident: str) -> bool:
    """Whether the copy marked ``ident`` is this server's database now, or may be."""
    if not cfg.db_path.exists():
        return False
    try:
        with closing(connect(cfg.db_path)) as conn:
            return backup_copies._setting(conn, restoring.DONE_KEY) == ident
    except sqlite3.OperationalError as exc:
        return "no such table" not in str(exc)  # a new server's database has nothing in it yet
    except sqlite3.Error:
        return True


def _hold(cfg, ident: str) -> Callable[[], None]:
    """Keep emails, alerts and tickets back, as the restore page does. Returns what undoes it when the copy didn't go
    in: the command can stop after it did, at something in the copy."""
    if not gate.holding(cfg.data_dir):  # an earlier restore's, still to be looked over, stays its own
        gate.hold(cfg.data_dir, "cli", ident)

    def undo() -> None:
        if not _went_in(cfg, ident):
            gate.let_go(cfg.data_dir, ident)

    return undo


def keys_from_environment() -> bool:
    return bool(os.environ.get("OFFICESENTRY_SECRET_KEY") or os.environ.get("OFFICESENTRY_ENCRYPTION_KEYS"))


def run(cfg, restore: Callable[[Path, dict], None], ask, ask_hidden, say, keep_sign_ins: bool = False) -> None:
    """The whole conversation. ``restore`` puts a downloaded copy in place, given its path and what each activity
    history file beside it should be. ``keep_sign_ins``: people in a copy that can't be checked keep their passwords.
    Raises ``Stop``."""
    try:
        _run(cfg, restore, ask, ask_hidden, say, keep_sign_ins)
    except (cloud_backups.CloudError, s3.StorageError, backups.RestoreError, backup_signing.SigningKeyError) as exc:
        raise Stop(str(exc)) from exc
    except OSError as exc:
        raise Stop(f"{exc.strerror or exc}.") from exc


def _run(cfg, restore, ask, ask_hidden, say, keep_sign_ins: bool) -> None:
    say("Have the note you saved with your recovery key to hand, and a key for the storage.")
    store = ask_for_storage(ask, ask_hidden)
    identity = ask_for_recovery_key(ask_hidden)
    own = backup_signing.signer(cfg)
    checker = ask_for_checker(own, ask)
    say("Looking in the storage")
    copies, others = find(store, checker, say)
    if others and not copies and checker is own:  # a new server's own key, and no signature check to go by
        copies, others = find(store, None, say)
    if others:
        say(
            f"{plural(others, 'copy there doesn', 'copies there don')}'t match your signature check, so "
            f"{'it is' if others == 1 else 'they are'} left out: anyone who could write to the bucket may have put "
            f"{'it' if others == 1 else 'them'} there. If you expected more, try the signature check in your other "
            "notes: it changes with the worker's keys."
        )
    if not copies:
        raise Stop("There's no copy of Office Sentry's in that bucket." if not others else "None of them can be used.")
    copy = choose(copies, ask, say)
    unchecked, ident = bool(copy.get("unchecked")), secrets.token_hex(8)
    if unchecked:
        say(
            "Nothing shows that this copy came from your server: anyone who could write to the bucket may have put "
            "it there. Compare the time it was stored with when you expect it."
            + ("" if keep_sign_ins else " So nobody's password in it will work.")
        )
        if ask("Type yes to use it anyway: ").strip().lower() != "yes":
            raise Stop("Nothing was changed.")
    home = backup_copies.folder(cfg)
    plainfile.folder(home)
    with tempfile.TemporaryDirectory(prefix=".cloud-", dir=home) as work:
        saved, keys = download(cfg, store, copy, identity, Path(work), say)
        with backups._unpacked(saved, Path(work)) if unchecked else nullcontext(saved) as source:
            if unchecked:
                _trust_nothing(cfg, source, keys, str(identity.to_public()), keep_sign_ins, ident, say)
            if ask("Type yes to replace this server's database with it: ").strip().lower() != "yes":
                raise Stop("Nothing was changed.")
            undo = put_back_keys(cfg, keys) if not unchecked else _hold(cfg, ident)
            try:
                restore(source, {e["rel"]: e["plain_sha256"] for e in copy["events"]})
            except BaseException:
                undo()
                raise
            finally:
                shutil.rmtree(Path(work) / backups.EVENTS, ignore_errors=True)
    if unchecked:
        say("This server keeps its own keys, and what the copy had encrypted opens with them.")
        if not keep_sign_ins:
            say(
                "Nobody can sign in with an old password, and Microsoft sign-in is off. Make yourself an "
                "Administrator, with a name that isn't in the copy: docker compose run --rm web python -m "
                "officesentry create-admin NAME"
            )
        say(
            "Emails, alerts and tickets are paused. Every page says so to an Administrator. Press Look things over "
            "there, check who has access and where emails, backups and alerts go, then turn them back on."
        )
    elif keys_from_environment():
        say(
            f"The copy's secrets.json is saved as {cfg.secrets_path}, but this server's keys come from .env. Take "
            "OFFICESENTRY_SECRET_KEY and OFFICESENTRY_ENCRYPTION_KEYS out of .env so that the file is used."
        )
    else:
        say(f"The secrets.json that belongs to it is back too, as {cfg.secrets_path}.")
