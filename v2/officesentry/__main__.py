"""Command line: ``python -m officesentry <command>``."""

from __future__ import annotations

import argparse
import gc
import getpass
import json
import logging
import os
import re
import sqlite3
import sys
from contextlib import closing

from werkzeug.security import generate_password_hash

from . import (
    address_check,
    alerts,
    autotask,
    backup_signing,
    cloud_backups,
    logs,
    mailer,
    new_rows,
    sso,
    store,
    tenant_keys,
    totp,
)
from .config import cant_start, clear_setup_token, load_config, new_secrets, setup_token, write_private
from .crypto import Vault
from .db import audit, connect, migrate, transaction, upgrade, utcnow
from .text import plural


def cmd_web(args, cfg):
    from .web import create_app

    create_app(cfg).run(host=args.host, port=args.port, debug=False)


def cmd_serve(args, cfg):
    from .serve import serve

    serve(cfg, host=args.host, port=args.port, threads=args.threads)


def cmd_worker(args, cfg):
    from .worker import run_worker

    logs.setup(cfg.data_dir, "worker")
    # Working out a large client's reports builds millions of small objects that live until it's done, and
    # Python's default sweeps through them again and again: fewer sweeps save a tenth to a fifth of the time.
    gc.set_threshold(100_000, 50, 100)
    try:
        run_worker(cfg, once=args.once)
    except tenant_keys.TenantKeyError as exc:
        logging.getLogger(__name__).error("The worker can't start: %s", exc)
        sys.exit(1)


def cmd_migrate(args, cfg):
    """Apply database upgrades now. The portal and worker also do this when they start."""
    from .db import schema_version

    with closing(connect(cfg.db_path)) as conn:
        before = schema_version(conn)
        after = migrate(conn)
        print(f"Database schema is at version {after}" + (f" (upgraded from {before})." if after != before else "."))


def cmd_create_admin(args, cfg):
    from .web.auth import password_problem

    with closing(connect(cfg.db_path)) as conn:
        migrate(conn)
        password = getpass.getpass("Password: ")
        if problem := password_problem(password, getpass.getpass("Confirm: ")):
            sys.exit(problem)
        conn.execute(
            "INSERT INTO users (username, password_hash, role, all_tenants, created_at) VALUES (?, ?, 'admin', 1, ?)",
            (args.username, generate_password_hash(password), utcnow()),
        )
        audit(conn, "cli", "user_created", detail=f"{args.username} (admin)")
        clear_setup_token(cfg.data_dir)
        print(f"Created admin {args.username}")


def cmd_staff_sign_in(args, cfg):
    """The break-glass switches for Microsoft sign-in, from the server (no sign-in needed)."""
    with closing(connect(cfg.db_path)) as conn:
        migrate(conn)
        with transaction(conn):
            if args.passwords:
                sso.save(conn, {"sso_passwords": args.passwords})
                audit(conn, "cli", "staff_sign_in_changed", detail=f"passwords={args.passwords}")
            if args.off:
                sso.save(conn, {"sso_enabled": "", "sso_passwords": "on"})
                audit(conn, "cli", "staff_sign_in_changed", detail="microsoft=off passwords=on")
        s = sso.settings(conn)
    state = "on" if sso.enabled(s) else ("set up but off" if sso.is_configured(s) else "not set up")
    break_glass = "allowed" if sso.break_glass(s) else "off"
    print(f"Microsoft sign-in: {state}. Staff signing in with a password: {break_glass}.")


def cmd_lockdown(args, cfg):
    """Lock Office Sentry down or lift it from the server, without signing in: the way back in when no Administrator
    can. Lifting works even while the database can't be opened."""
    from . import gate

    if args.on:
        gate.close(cfg.data_dir, gate.LOCKDOWN, "the server", only=None, collect=not args.stop_collecting)
    lifted = args.off and gate.lift(cfg.data_dir, gate.LOCKDOWN)
    if args.on or lifted:
        from . import own_schema
        from .db import DatabaseTooNew
        from .reset_access import end_sessions

        try:
            with closing(connect(cfg.db_path)) as conn:
                migrate(conn)
                if args.on:
                    if found := own_schema.clear_out(conn):
                        print(found)
                    end_sessions(conn, "cli")
                audit(
                    conn,
                    "cli",
                    "locked_down" if args.on else "lockdown_lifted",
                    detail="only Administrators can sign in" if args.on else "",
                )
        except (sqlite3.DatabaseError, DatabaseTooNew) as exc:
            print(f"The database can't be used ({exc}), so this isn't in the activity log.")
            if args.on:
                print(f"If nobody updated or changed it, somebody may have got into the server. {own_schema.WHAT_NOW}")
    found = gate.closed(cfg.data_dir)
    if gate.LOCKDOWN in found:
        lock = found[gate.LOCKDOWN]
        print(f"Office Sentry is locked down (since {lock.get('at', 'an unknown time')}, by {lock.get('by', '?')}).")
        print("Lift it with: python -m officesentry lockdown --off")
    else:
        print("Office Sentry isn't locked down.")
    if gate.RESTORE in found:
        print("It's closed while a backup is restored.")


def cmd_setup_link(args, cfg):
    """Print the one-time link for creating the first admin in the browser."""
    with closing(connect(cfg.db_path)) as conn:
        migrate(conn)
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            sys.exit("An admin already exists, so first-run setup is closed. Sign in instead.")
        link = f"{cfg.base_url}/setup?token={setup_token(cfg.data_dir)}"
    answer = address_check.wait(cfg, args.wait, lambda text: print(text, flush=True))
    print(f"Open this link in your browser to create the first admin:\n\n  {link}\n", flush=True)
    print(answer.text if answer.works else f"It doesn't open from this server yet. {answer.text}")


def cmd_create_app(args, cfg):
    """Create the multi-tenant read-only app (device sign-in). The portal's App connection page does the same."""
    from . import clouds
    from .app_setup import create_missing, register_app
    from .entra import SignInError, device_code_token

    with closing(connect(cfg.db_path)) as conn:
        migrate(conn)
        vault = Vault(cfg.encryption_keys)
        cloud = clouds.get(args.cloud)
        print(f"Sign in as an admin of YOUR (the MSP's) {cloud.label} tenant who can create app registrations.")
        redirect_uri = f"{cfg.base_url}/consent/callback"
        try:
            token = device_code_token(args.tenant, print, cloud.key)
            conn_id, app = register_app(conn, vault, token, redirect_uri, args.name, cloud.key)
        except SignInError as exc:
            sys.exit(str(exc))
        audit(conn, "cli", "connection_created", detail=f"{args.name} {app['appId']}")
        print(f"Created app {app['appId']} and app connection #{conn_id}.")
        for name, why in create_missing(conn, vault, token, redirect_uri, cloud.key, "cli"):
            print(f"{name}: {f'not created. {why}' if why else 'created too.'}")
        print("Next: add clients in the portal and send each client's admin its consent link.")


def cmd_update_app(args, cfg):
    """Add the permissions a release asks for to an existing app (device sign-in). The App connection page's
    "Update the app" does the same."""
    from . import clouds
    from .app_setup import update_app
    from .entra import SignInError, device_code_token

    with closing(connect(cfg.db_path)) as conn:
        migrate(conn)
        ready = [c for c in store.list_connections(conn) if c["client_id"]]
        picked = [c for c in ready if args.connection is None or c["id"] == args.connection]
        if not picked:
            sys.exit(
                "No app connection with a client ID" + (f" numbered {args.connection}." if args.connection else ".")
            )
        if len(picked) > 1:
            listed = ", ".join(f"#{c['id']} {c['name']} ({clouds.of(c).label})" for c in picked)
            sys.exit(f"There are several app connections ({listed}). Choose one with --connection.")
        connection = picked[0]
        cloud = clouds.of(connection)
        print(f"Sign in as an admin of YOUR (the MSP's) {cloud.label} tenant who can change app registrations.")
        try:
            token = device_code_token(args.tenant, print, cloud.key)
            updated = update_app(conn, token, connection, "cli", "update-app command")
        except SignInError as exc:
            sys.exit(str(exc))
    added = updated.added
    print(f"{connection['name']}: added {added} permission{'s' if added != 1 else ''}; it now asks for every one.")
    if updated.removed:
        print("Defender for Endpoint's permissions were taken off it: they belong only on the Defender app.")
    print("Next: send each client the approval link from Onboarding in the portal.")


# Every encrypted value at rest, as (table, key column, encrypted column)...
ENCRYPTED_COLUMNS = (
    ("app_connections", "id", "key_enc"),
    ("app_connections", "id", "next_key_enc"),  # a replacement certificate's key, during rollover
    ("users", "id", "totp_secret_enc"),
    ("users", "id", "totp_pending_enc"),
    ("backup_destinations", "id", "secret_enc"),  # the cloud storage key, before the worker seals it
    ("service_keys", "id", "value_enc"),  # a PSA's or documentation tool's, before the worker seals it
    ("setup_sign_ins", "id", "device_code_enc"),  # the setup wizard's device code, for up to 15 minutes
)
# ...and every encrypted key in the settings table. Encrypted names end in "_enc";
# tests/test_key_rotation.py fails if one isn't listed here.
ENCRYPTED_SETTINGS = (
    *mailer.ENCRYPTED_KEYS,
    *alerts.ENCRYPTED_KEYS,
    *autotask.ENCRYPTED_KEYS,
    *sso.ENCRYPTED_KEYS,
    *totp.ENCRYPTED_KEYS,
    *new_rows.ENCRYPTED_KEYS,
)


def unregistered_encrypted(conn) -> list[str]:
    """Encrypted-looking columns and settings that rotation doesn't know about."""
    known = {(t, c) for t, _k, c in ENCRYPTED_COLUMNS}
    found = []
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        found += [
            f"{table}.{c['name']}"
            for c in conn.execute(f"PRAGMA table_info({table})").fetchall()
            if c["name"].endswith("_enc") and (table, c["name"]) not in known
        ]
    found += [
        f"settings {r[0]}"
        for r in conn.execute(
            "SELECT key FROM settings WHERE key LIKE '%\\_enc' ESCAPE '\\' AND value <> ''"
        ).fetchall()
        if r[0] not in ENCRYPTED_SETTINGS
    ]
    return found


def reencrypt_all(conn, vault) -> int:
    """Re-encrypt every stored secret with the vault's first key. Returns how many values changed.

    Refuses (changing nothing) if the database holds an encrypted value that isn't
    registered above, rather than leaving it readable only with the old key.
    """
    count = 0
    with transaction(conn, immediate=True):
        if missing := unregistered_encrypted(conn):
            raise RuntimeError(
                "rotate-keys doesn't know how to re-encrypt "
                + ", ".join(missing)
                + "; add it to ENCRYPTED_COLUMNS or ENCRYPTED_SETTINGS. Nothing was changed."
            )
        for table, key, column in ENCRYPTED_COLUMNS:
            rows = conn.execute(f"SELECT {key}, {column} FROM {table} WHERE {column} IS NOT NULL AND {column} != ''")
            for row in rows.fetchall():
                if tenant_keys.is_sealed(row[1]):
                    continue  # under the worker's own key, which cmd_rotate_keys changes
                conn.execute(f"UPDATE {table} SET {column} = ? WHERE {key} = ?", (vault.rotate(row[1]), row[0]))
                count += 1
        # Mail passwords and secrets, and the alert webhook, are encrypted with the same keys.
        secrets = conn.execute(
            f"SELECT key, value FROM settings WHERE key IN ({','.join('?' * len(ENCRYPTED_SETTINGS))}) AND value <> ''",
            ENCRYPTED_SETTINGS,
        ).fetchall()
        for row in secrets:
            conn.execute("UPDATE settings SET value = ? WHERE key = ?", (vault.rotate(row["value"]), row["key"]))
            count += 1
    return count


def cmd_rotate_keys(args, cfg):
    """Re-encrypt stored secrets with the newest encryption key.

    With --new and keys kept in secrets.json: make a new session key and a new
    encryption key, re-encrypt everything, then drop the old encryption key.
    Everyone has to sign in again. Run in the worker's container, it does the
    same for the worker's own keys (``tenant_keys.py``); the portal's container
    doesn't have them, so there it says they weren't changed.
    """
    from . import restoring

    if restoring.busy(cfg.data_dir):
        sys.exit("A backup is being restored. Change the keys when that's finished.")
    with closing(connect(cfg.db_path)) as conn:
        migrate(conn)
        keys = list(cfg.encryption_keys)
        if args.new:
            from_env = bool(os.environ.get("OFFICESENTRY_SECRET_KEY") or os.environ.get("OFFICESENTRY_ENCRYPTION_KEYS"))
            if from_env:
                if args.distrust_old_backups:
                    _distrust_old_backups(conn, cfg)
                sys.exit(
                    "Your keys come from environment variables, so change them there: put a new key first in "
                    "OFFICESENTRY_ENCRYPTION_KEYS (keep the old one after it), run rotate-keys, then remove the "
                    "old key. Set a new OFFICESENTRY_SECRET_KEY to sign everyone out."
                )
            fresh = new_secrets()
            keys = fresh["encryption_keys"] + keys
            # Saved next to the old keys before anything is re-encrypted, so a crash or a failed write part way
            # never leaves data under a key that only existed in memory.
            write_private(cfg.secrets_path, json.dumps({"secret_key": cfg.secret_key, "encryption_keys": keys}))
        try:
            count = reencrypt_all(conn, Vault(keys))
        except RuntimeError as exc:
            sys.exit(str(exc))
        if args.new:
            # Only now the data is readable with the new key alone is the old one dropped.
            write_private(
                cfg.secrets_path,
                json.dumps({"secret_key": fresh["secret_key"], "encryption_keys": fresh["encryption_keys"]}),
            )
            conn.execute("DELETE FROM sessions")
            audit(conn, "cli", "keys_rotated", detail=f"{plural(count, 'value')} re-encrypted")
            print(
                f"New keys written to {cfg.secrets_path} and {plural(count, 'value')} re-encrypted. "
                "Restart the web and worker processes; everyone will need to sign in again."
            )
            # Last, so that if it can't, what did change is done, recorded and said.
            if args.distrust_old_backups:
                _distrust_old_backups(conn, cfg)
            _rotate_tenant_keys(conn, Vault(fresh["encryption_keys"]), cfg, new=True)
            return
        audit(conn, "cli", "keys_reencrypted", detail=plural(count, "value"))
        print(f"Re-encrypted {plural(count, 'value')}. Old keys can now be removed from the configuration.")
        if args.distrust_old_backups:
            _distrust_old_backups(conn, cfg)
        _rotate_tenant_keys(conn, Vault(keys), cfg, new=False)


def _distrust_old_backups(conn, cfg) -> None:
    """Accept nothing the old signing keys signed, and take what's on the worker's list off it, whether or not there's
    a key in its file now: one saved before the first signed backup has none."""
    from . import backup_copies

    if not backup_copies.is_worker(cfg):
        print(
            "The old backups still count: only the worker has the key that signs them. Run this in its container: "
            "docker compose exec worker python -m officesentry rotate-keys --new --distrust-old-backups"
        )
        return
    with transaction(conn):
        backup_signing.rotate(cfg, distrust_old=True)
    backup_copies.distrust(conn, cfg)
    print("The backups on this server don't count as the worker's any more. Make a new one now.")
    if cfg.backup_signing_keys:
        print(
            "Those signed with a key that's still in OFFICESENTRY_BACKUP_SIGNING_KEY count again in a minute. If the "
            "stolen one is there, put a new one in its place, restart the worker, and run this again."
        )


def _rotate_tenant_keys(conn, vault, cfg, new: bool) -> None:
    """Seal every certificate key to the worker's first key, a new one with ``new``."""
    held = tenant_keys.counts(conn)
    try:
        keys = tenant_keys.read(cfg)
        if keys is None:
            if held["sealed"]:
                print(
                    "The app connections' certificate keys are under the worker's own key, which this didn't change. "
                    "To change it too, run this in the worker's container: "
                    "docker compose exec worker python -m officesentry rotate-keys --new"
                )
            return
        if lost := tenant_keys.missing(conn, keys):
            print(f"The certificate keys sealed to {', '.join(lost)} weren't changed: that key isn't here.")
            return
        if new and cfg.tenant_keys:
            print(
                "The worker's own keys come from OFFICESENTRY_TENANT_KEYS, so change them there: put a new key first "
                "(keep the old one after it), restart the worker, run rotate-keys, then remove the old key."
            )
        if new and not cfg.tenant_keys:
            changed = tenant_keys.rotate(conn, vault, cfg)
            with transaction(conn):
                backup_signing.rotate(cfg)
                cloud_backups.rotate_opener(cfg)
            if not cfg.backup_signing_keys:  # that one is changed where it comes from
                audit(conn, "cli", "worker_keys_rotated")
            print(f"New worker key written to {cfg.tenant_keys_file}. Save a copy of that file too.")
            keys = vault.tenant_keys
        else:
            vault.tenant_keys = keys
            changed = tenant_keys.seal_everything(conn, vault)
        print(f"Sealed {plural(changed, 'certificate key')} to the worker's key {keys.ids[0]}.")
    except tenant_keys.TenantKeyError as exc:
        sys.exit(str(exc))


def cmd_tenant_keys(args, cfg):
    """Say how the certificate keys are kept, or start again with new ones after losing the worker's key file."""
    with closing(connect(cfg.db_path)) as conn:
        migrate(conn)
        try:
            keys = tenant_keys.read(cfg)
            lost = tenant_keys.missing(conn, keys)
            if not args.lost:
                held = tenant_keys.counts(conn)
                print(f"Worker's keys here: {', '.join(keys.ids) if keys else 'none'}")
                print(f"Certificate keys the portal's key still opens: {held['with_portal']}")
                for name, n in held["sealed"].items():
                    print(f"Sealed to {name}: {n}" + (" (that key isn't here)" if name in lost else ""))
                sys.exit(1 if lost else 0)
            if not lost:
                sys.exit("Nothing is lost: this worker's keys open every certificate key. Nothing was changed.")
            if not args.yes:
                sys.exit(
                    f"This makes a new certificate for each app connection whose key is sealed to "
                    f"{', '.join(lost)}, for good. If you still have that {tenant_keys.FILE_NAME}, put it back "
                    "instead. To go ahead, run this again with --yes. Nothing was changed."
                )
            names = tenant_keys.start_again(conn, Vault(cfg.encryption_keys), cfg)
        except tenant_keys.TenantKeyError as exc:
            sys.exit(str(exc))
    print(f"New certificates made for {', '.join(names) or 'no app connection'}. Next, for each one:")
    print("1. In the portal, open Settings > App connection and download its new .cer file.")
    print("2. In Entra, add it to the app registration under Certificates & secrets > Certificates.")
    print('3. Start the worker, and save a copy of its new key file (DEPLOY.md, "Where the keys are").')


def cmd_healthcheck(args, cfg):
    """Exit 0 if the web portal answers, or the worker has checked in recently (for Docker)."""
    if args.service == "web":
        import urllib.request

        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{args.port}/health", timeout=5) as resp:  # noqa: S310
                sys.exit(0 if resp.status == 200 else 1)
        except OSError as exc:
            sys.exit(f"web: {exc}")
    from .worker import is_alive, last_seen

    with closing(connect(cfg.db_path)) as conn:
        if not is_alive(conn):
            sys.exit(f"worker: last seen {last_seen(conn) or 'never'}")


def cmd_upgrade_database(args, cfg):
    """Upgrade the database to this version while the portal and worker are stopped, and say, for the updater to
    read, which copy was made first (``updater.py``). The updater of an older release runs this one's command, so
    its arguments and its answer only ever gain optional parts."""
    token = args.token or ""
    if token and not re.fullmatch(r"[0-9a-f]{16}", token):
        sys.exit("--token takes 16 hexadecimal digits")
    if not cfg.db_path.exists():
        print(json.dumps({"format": 1, "from": 0, "to": 0, "copy": ""}))
        return
    with closing(connect(cfg.db_path)) as conn:
        try:
            before, now, copy = upgrade(conn, token)
        except RuntimeError as exc:  # no room for the copy, say, or a database from a newer version
            sys.exit(str(exc))
    print(json.dumps({"format": 1, "from": before, "to": now, "copy": copy.name if copy else ""}))


def cmd_backup(args, cfg):
    """Write a consistent copy of the database, safe while the portal is running. In the worker's container it's
    signed and listed with the copies the worker makes itself (``backup_copies.py``)."""
    from datetime import timedelta
    from pathlib import Path

    from . import backup_copies
    from .backups import BackupFailed, backup_and_record, one_at_a_time

    folder = Path(args.dir) if args.dir else backup_copies.folder(cfg)
    own = folder.resolve() == backup_copies.folder(cfg).resolve()
    signing = backup_signing.signer(cfg) is not None or bool(cfg.tenant_keys_file and cfg.tenant_keys_file.exists())
    if args.unless_recent and own and (last := backup_copies.recent(cfg, timedelta(minutes=args.unless_recent))):
        print(
            f"{last['name']} was made in the last {plural(args.unless_recent, 'minute')}, so there's no need for one."
        )
        return
    try:
        with closing(connect(cfg.db_path)) as conn:
            if own and signing:
                dest, old = backup_copies.make(conn, cfg, "command", limit=args.keep)
            else:
                # The outcome goes in backup-status.json for the health check and the "backup failed" alert.
                workers = {c["name"] for c in (backup_copies.current(conn, cfg) or {"copies": []})["copies"]}
                keep = 7 if args.keep is None else args.keep
                made = {}
                with one_at_a_time(cfg.data_dir):
                    dest, old = backup_and_record(cfg.data_dir, cfg.db_path, folder, keep, spare=workers, made=made)
                if keys := backup_signing.signer(cfg):
                    backup_copies.sign(conn, dest, made, keys)
    except BackupFailed as exc:
        sys.exit(str(exc))
    print(f"Saved {dest}" + (f" (removed {plural(len(old), 'older backup')})" if old else ""))
    print(
        "Also keep copies of secrets.json and the worker's tenant-keys.json (or the keys you set as environment"
        " variables) somewhere safe: without them what's encrypted in it can't be read."
    )


def cmd_restore(args, cfg):
    """Replace the database with a backup. Stop the portal and the worker first."""
    from pathlib import Path

    from . import backup_copies
    from .backups import PRE_RESTORE_PREFIX, PRE_UPGRADE_PREFIX

    genuine, why = backup_copies.verdict(Path(args.file), cfg)
    # Copies made before an update or a restore are never signed: those are made by whichever process is starting.
    ours = Path(args.file).name.startswith((PRE_UPGRADE_PREFIX, PRE_RESTORE_PREFIX))
    signs = backup_signing.signer(cfg) is not None
    if not args.unsigned and not ours and not signs and backup_signing.beside(Path(args.file)).exists():
        sys.exit(
            "Not restored: this copy is signed, and there's no key here to check it with. Put back the newest "
            f"{tenant_keys.FILE_NAME} you saved, and run this in the worker's container (docker compose run ... "
            "worker), not the portal's (web). Add --unsigned to restore it unchecked, if you know where it came from."
        )
    if not args.unsigned and not ours and (genuine is False or genuine is None and signs):
        sys.exit(f"Not restored: {why} Add --unsigned to restore it anyway, if you know where it came from.")
    print(why)
    events = None if args.unsigned or ours else backup_copies.signed_events(Path(args.file), cfg)
    _restore(cfg, Path(args.file), events, args.force)
    print(
        "Put back the secrets.json (or OFFICESENTRY_ENCRYPTION_KEYS) from the same time as the backup, "
        "then start the portal and the worker."
    )


def _worker_running(cfg) -> bool:
    from .worker import is_alive

    if not cfg.db_path.exists():
        return False
    with closing(connect(cfg.db_path)) as conn:
        try:
            return is_alive(conn)
        except sqlite3.Error:  # an empty or unreadable database has no heartbeat
            return False


def _restore(cfg, source, events, force: bool) -> None:
    """Put the backup ``source`` in place of the database, and say what was done. ``events`` is as for
    ``backups.restore_events``."""
    from . import download_limits, history_check, real_clients, restore_command, restoring
    from .backups import RestoreError, restore
    from .db import latest_version

    if restoring.busy(cfg.data_dir) and not force:
        sys.exit("Not restored: a restore from Settings > Backups is under way. Wait for it, or stop the worker.")
    before = restore_command.look(cfg)
    try:
        result = restore(cfg.db_path, source, worker_running=_worker_running(cfg), force=force, events=events)
    except RestoreError as exc:
        sys.exit(f"Not restored: {exc}")
    restoring.clear(cfg)  # whatever the portal last asked for, this is what's there now
    with closing(connect(cfg.db_path)) as conn:
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            clear_setup_token(cfg.data_dir)  # made while the new server had no admin; the backup has one
        longer = restore_command.keep(conn, cfg, before)
        real_clients.after_restore(conn)
        limits = download_limits.described(download_limits.limits(conn))
    if result.get("damaged"):
        print(
            f"The database it replaced was damaged, so it couldn't be copied: it was moved aside whole as "
            f"{result['saved']}."
        )
    elif result["saved"]:
        print(f"The database it replaced is saved as {result['saved']}.")
    print(f"Restored {source} (database version {result['version']}).")
    if result.get("events"):
        print(f"Put back {plural(result['events'], 'missing activity history file')} from the backup folder.")
    if result.get("history_missing"):
        gone = history_check.named(result["history_missing"])
        print(
            f"Not in the activity history that came with this backup: {gone}. "
            "If you have an older copy, its events folder may still have it."
        )
    if result.get("history_forgotten"):
        print(
            "No activity history came with this backup (no events folder beside it), so sign-ins and audit "
            "events from before what Microsoft still keeps (30 days) are gone. The next collection reads back "
            f"what Microsoft has for {plural(result['history_forgotten'], 'client')}."
        )
    if longer.than_copy:
        print("Kept for longer than the backup says, as until now: " + "; ".join(longer.than_copy) + ".")
    if longer.than_today:
        print("Shorter just before the restore, now as in the backup: " + "; ".join(longer.than_today) + ".")
    if longer.than_copy or longer.than_today:
        print("To delete sooner, change that in Settings > Data retention, or for one client in its Settings tab.")
    print(f"Downloads are limited as in the backup (Settings > Alerts): Office Sentry {limits}.")
    if result["version"] < latest_version():
        print(f"It's upgraded to version {latest_version()} when the portal starts.")
    with closing(connect(cfg.db_path)) as conn:
        if note := tenant_keys.backup_note(conn, cfg):
            print(note)


def cmd_cloud_restore(args, cfg):
    """Restore a copy from cloud storage, with the note saved beside the recovery key. It asks for each part."""
    from . import cloud_restore

    if _worker_running(cfg) and not args.force:
        sys.exit("Not restored: the worker is running. Stop both first (docker compose stop web worker).")
    try:
        cloud_restore.run(
            cfg,
            lambda source, events: _restore(cfg, source, events, args.force),
            input,
            getpass.getpass,
            print,
            args.keep_sign_ins,
        )
    except cloud_restore.Stop as exc:
        sys.exit(f"Not restored: {exc}")
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nNot restored: nothing was changed.")
    print("Start the portal and the worker: docker compose up -d")


def cmd_cloud_log(args, cfg):
    """Save the copy of the activity log in cloud storage as a CSV file, and say what's missing from it."""
    from pathlib import Path

    from . import cloud_log_reader, cloud_restore

    try:
        cloud_log_reader.run(cfg, Path(args.file), input, getpass.getpass, print)
    except cloud_restore.Stop as exc:
        sys.exit(f"Not saved: {exc}")
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nNot saved.")


def cmd_cloud_send_now(args, cfg):
    """Send cloud copies without waiting a day after the storage or the recovery key changed."""
    from datetime import UTC, datetime

    from . import backup_copies

    if not backup_copies.is_worker(cfg):
        sys.exit(
            "Run this where the worker's keys are: docker compose exec worker python -m officesentry cloud-send-now"
        )
    with closing(connect(cfg.db_path)) as conn:
        d = cloud_backups.destination(conn)
        if d is None:
            sys.exit("No cloud storage is connected. An Administrator does that on Settings > Backups.")
        try:
            until = cloud_backups.waits_until(cloud_backups.notice(conn, cfg, d), datetime.now(UTC))
            if until is None:
                print("There's nothing to wait for: copies go there already.")
                return
            print(f"Every client's data will go to the bucket {d['bucket']} at {d['endpoint']},")
            print(f"in copies that the recovery key for {d['recovery_public']} opens.")
            print("If you don't recognise both, stop here and turn cloud backups off on Settings > Backups.")
            if input("Type yes to send it without waiting: ").strip().lower() != "yes":
                sys.exit(f"Nothing was changed: the first copy goes after {until[:16].replace('T', ' ')} UTC.")
            cloud_backups.skip_wait(conn, cfg, d)
        except (cloud_backups.CloudError, backup_signing.SigningKeyError) as exc:
            sys.exit(str(exc))
        except (EOFError, KeyboardInterrupt):
            sys.exit("\nNothing was changed.")
        audit(conn, "cli", "backup_cloud_wait_skipped", detail=f"{d['bucket']} at {d['endpoint']}")
    print("The worker sends the newest backup within a couple of minutes, once the storage has passed its check.")


def cmd_backup_status(args, cfg):
    """Show what each backup job last did, or record a job's result (deploy/jobs.sh does, for the off-site
    copy)."""
    from .backups import read_status, record_status

    if args.record:
        if args.ok + args.failed + args.off != 1:
            sys.exit("Say --ok, --failed or --off with --record.")
        record_status(cfg.data_dir, args.record, args.ok, args.error or None, detail=args.detail or None, off=args.off)
        return
    jobs = read_status(cfg.data_dir)
    if args.json:
        print(json.dumps(jobs, indent=2))
        return
    if not jobs:
        print("No backup has been recorded yet.")
    for name, job in sorted(jobs.items()):
        label = {"local": "Database copy", "offsite": "Off-site copy", "restore_check": "Restore check"}.get(name, name)
        if job.get("off"):
            print(f"{label}: not set up, so skipped at {job.get('last_attempt')}")
        elif job.get("ok"):
            print(f"{label}: OK at {job.get('last_attempt')}" + (f" ({job['detail']})" if job.get("detail") else ""))
        else:
            print(
                f"{label}: FAILED at {job.get('last_attempt')} "
                f"(last worked {job.get('last_success') or 'never'}): {job.get('error') or 'no details'}"
            )


def cmd_check_backup(args, cfg):
    """Check a backup is sound and say what's in it, without restoring it: the restore drill's last step."""
    from pathlib import Path

    from . import backup_copies
    from .backups import RestoreError, inspect, record_status

    source = Path(args.file)
    try:
        genuine, why = backup_copies.verdict(source, cfg)
        if genuine is False:  # unsigned is said, not refused: copies from before 2.10 are
            raise RestoreError(why)
        if genuine is None and args.record and backup_signing.signer(cfg):  # the drill, on a server that signs them
            raise RestoreError(why)
        listed = Path(args.history).read_text(encoding="utf-8").splitlines() if args.history else None
        found = inspect(source, cfg, listed)
        if problem := found["history"].problem:
            raise RestoreError(problem)
    except (RestoreError, OSError, sqlite3.Error) as exc:
        if args.record:
            record_status(cfg.data_dir, "restore_check", False, f"{source.name}: {exc}")
        sys.exit(f"Check failed: {exc}")
    newest = (found["newest_run"] or "none")[:16].replace("T", " ")
    summary = f"database version {found['version']}, {plural(found['tenants'], 'client')}, newest collection {newest}"
    if args.record:
        record_status(cfg.data_dir, "restore_check", True, detail=f"{source.name}: {summary}")
    print(
        f"OK: {source.name} opens and passes SQLite's integrity check; {summary}, "
        f"{found['bytes'] / 2**20:,.1f} MB unpacked."
    )
    print(why)
    print(found["history"].note)
    if found["keys_note"]:
        print(found["keys_note"])


def cmd_newest_backup(args, cfg):
    """The newest copy in a folder by what its signatures say, for deploy/jobs.sh: names and file times prove
    nothing."""
    from pathlib import Path

    from .backup_copies import newest_signed

    if backup_signing.signer(cfg) is None:
        print("This worker has no key to check signatures with.", file=sys.stderr)
        sys.exit(3)
    if (newest := newest_signed(Path(args.folder), cfg)) is None:
        sys.exit("No copy there is signed by this worker.")
    print(newest.name)


def cmd_compact(args, cfg):
    """Compress every snapshot stored before compression now, then shrink the database file."""
    from .packing import compact

    conn = connect(cfg.db_path)
    try:
        migrate(conn)
        compact(conn)
    except RuntimeError as exc:
        sys.exit(str(exc))
    finally:
        conn.close()


def _size(n: float) -> str:
    return f"{n / 2**30:,.2f} GB" if n >= 2**30 else f"{n / 2**20:,.1f} MB"


def _duration(seconds: float) -> str:
    if seconds < 90:
        return f"{max(seconds, 1):.0f} seconds"
    if seconds < 90 * 60:
        return f"{seconds / 60:.0f} minutes"
    return f"{seconds / 3600:.1f} hours"


def cmd_history(args, cfg):
    """The daily history (state_history.py): progress, a dry run of the backfill, the backfill now, or a check."""
    import shutil
    import time

    from . import state_history

    conn = connect(cfg.db_path)
    try:
        migrate(conn)
        if args.dry_run:
            est = state_history.estimate(conn, seconds=args.seconds)
            if not est.pending:
                print("Nothing to record: every run with a snapshot is in the daily history.")
                return
            free = shutil.disk_usage(cfg.db_path.parent).free
            print(
                f"Dry run, nothing written. {plural(est.pending, 'run')} ({est.pending_objects:,} objects) to "
                f"record; sampled {plural(est.sampled_sources, 'data source')} ({est.share:.0%} of the objects) "
                f"in {_duration(est.seconds)}."
            )
            print(f"  Room needed: about {_size(est.total_bytes)}; {_size(free)} free next to the database.")
            print(
                f"  Time: about {_duration(est.total_seconds)} with `history --backfill`, or about "
                f"{_duration(est.total_seconds * 60 / state_history.SECONDS_PER_TICK)} in the worker's background "
                f"({state_history.SECONDS_PER_TICK:.0f} seconds a minute)."
            )
            if est.total_bytes * 2 > free:
                print(
                    "  There isn't twice that room free: free some disk space first. The worker pauses the "
                    "backfill while the disk is over 85% full."
                )
            return
        if args.backfill:
            if not state_history.room(conn):
                sys.exit("The disk is over 85% full, so the daily history wasn't backfilled. Free some space first.")
            started = time.monotonic()

            def progress(n: int) -> None:
                print(f"  {n:,} runs recorded ({_duration(time.monotonic() - started)})", flush=True)

            done, finished = state_history.catch_up(conn, seconds=None, report=progress)
            print(
                f"Recorded {plural(done, 'run')} in {_duration(time.monotonic() - started)}."
                + ("" if finished else " Some runs are still queued or running; the worker records them.")
            )
        if args.verify:
            checked = bad = 0
            for (run_id,) in conn.execute("SELECT run_id FROM state_runs ORDER BY run_id").fetchall():
                differ = state_history.verify_run(conn, run_id)
                if differ is None:
                    continue
                checked += 1
                if differ:
                    bad += 1
                    print(f"  run {run_id}: {', '.join(differ)} differ from the snapshot")
            print(
                f"Checked {plural(checked, 'run')} that still have their snapshot: "
                + (f"{plural(bad, 'run')} differ." if bad else "every one reads back exactly.")
            )
            if bad:
                sys.exit(1)
            return
        st = state_history.status(conn)
        print(
            f"Daily history: {plural(st['runs'], 'run')} recorded ({st['objects']:,} objects as {st['versions']:,} "
            f"versions), {_size(st['bytes'])}; the snapshots take {_size(st['snapshot_bytes'])}."
        )
        if st["oldest"]:
            print(f"  Reaches back to {st['oldest'][:10]}.")
        print(
            f"  {plural(st['pending'], 'run')} still to record"
            + (" (the worker records them a few seconds a minute)." if st["pending"] else ".")
        )
        if st["mismatches"]:
            print(f"  {plural(st['mismatches'], 'run')} didn't read back as stored; last: {st['last_mismatch']}.")
    finally:
        conn.close()


def cmd_delete_tenant(args, cfg):
    """Delete a tenant and everything stored for it: the portal's Offboard → Delete permanently."""
    from . import lifecycle

    with closing(connect(cfg.db_path)) as conn:
        migrate(conn)
        tenant = store.get_tenant(conn, args.tenant_id)
        if tenant is None:
            sys.exit(
                f"No client with id {args.tenant_id}. The id is the number in the client's address (/tenants/<id>)."
            )
        stored = lifecycle.stored(conn, tenant["id"])
        clients = lifecycle.client_only_users(conn, tenant["id"])
        print(
            f"{tenant['name']} ({tenant['tenant_ref']}): {plural(stored['runs'], 'collection run')}, "
            f"{plural(stored['objects'], 'stored item')}, {plural(stored['findings'], 'finding')}, "
            f"{plural(stored['schedules'], 'emailed report')}, {plural(stored['contacts'], 'contact')}, "
            f"{plural(stored['issued'], 'file')} in its report history, access for {plural(stored['access'], 'user')}."
        )
        if clients:
            names = ", ".join(u["username"] for u in clients)
            print(
                f"Client accounts with no other client: {names}"
                + (" (deleted too)" if args.delete_client_users else " (kept; add --delete-client-users to delete)")
            )
        print("This can't be undone. Back up first with: python -m officesentry backup")
        if not args.yes:
            answer = input(f"Type the client's name ({tenant['name']}) to delete it: ")
            if answer.strip() != tenant["name"].strip():
                sys.exit("Not deleted.")
        users = [u["id"] for u in clients] if args.delete_client_users else []
        try:
            removed = lifecycle.delete_tenant(conn, tenant, "cli", users)
        except lifecycle.DeleteError as exc:
            sys.exit(f"Nothing was deleted: {exc}")
        print(
            f"Deleted {tenant['name']}: {plural(removed['runs'], 'run')}, {plural(removed['objects'], 'stored item')}"
            + (f" and {plural(removed['users'], 'client account')}" if removed["users"] else "")
            + "."
        )
        print(
            "The worker erases its last copies from the files on disk in the background; "
            "System status says if that fails."
        )
        print("Remember the client's side: they delete the Office Sentry enterprise app and its Global Reader role.")


def cmd_updater(args, cfg):
    """The updater container (the ``updater`` service in docker-compose.yml): installs a release when an admin
    presses Update. Needs no configuration: ``main`` doesn't load one for it, so no secrets.json is made."""
    from .updater import main as run_updater

    run_updater()


def cmd_release_files(args, cfg):
    """The docker-compose.yml and Caddyfile this release came with, for the updater to read out of an image.
    Needs no configuration either."""
    from .updater import release_files

    print(release_files())


def cmd_support_package(args, cfg, config_error: str | None = None):
    """Write the support package (support.py): a zip of versions, settings, health, failures and logs with
    secrets and client data taken out, to attach to a bug report. Works when the portal won't start: a
    database that won't open or a configuration that won't load leaves a note in the zip, not an error."""
    from pathlib import Path

    from . import support

    conn = None
    if cfg is not None:
        try:
            conn = connect(cfg.db_path)
            conn.execute("SELECT 1 FROM sqlite_master").fetchone()
        except Exception as exc:  # noqa: BLE001 (a broken database is exactly when this command is needed)
            print(f"The database couldn't be opened ({type(exc).__name__}); the package says so.", file=sys.stderr)
            if conn is not None:
                conn.close()
            conn = None
    pkg = support.build(conn, cfg, include_identifiers=args.include_identifiers, config_error=config_error)
    if conn is not None:
        conn.close()
    out = None if args.out == "-" else Path(args.out or pkg.filename)
    written = support.write(pkg, out)
    say = sys.stderr if out is None else sys.stdout
    print(f"Wrote {written or 'the package to standard output'} ({plural(len(pkg.files), 'file')}).", file=say)
    if pkg.include_identifiers:
        print("It includes client names, tenant IDs and domains: share it through a private channel only.", file=say)
    else:
        print("Clients appear as numbers; secrets, addresses and names were taken out.", file=say)
    for part in pkg.problems:
        print(f"  {part.name}: {part.note}", file=say)
    print("Attach it to a bug report: https://github.com/JackD99/OfficeSentry/issues/new?template=bug.yml", file=say)


def cmd_live_test(args, cfg):
    """Collect from a real test tenant with a client secret (development only)."""
    from pathlib import Path

    from .livetest import run

    sys.exit(
        run(
            cfg,
            args.collector or None,
            Path(args.out) if args.out else None,
            Path(args.record) if args.record else None,
            args.connection,
            args.dns_over_https,
            Path(args.canary) if args.canary else None,
            args.permissions,
        )
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="officesentry")
    sub = parser.add_subparsers(dest="command", required=True)

    web = sub.add_parser("web", help="run the web portal (development server)")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=8000)
    web.set_defaults(func=cmd_web)

    serve = sub.add_parser(
        "serve",
        help="run the web portal on a production server (waitress on Windows, "
        "gunicorn elsewhere), for running without Docker",
    )
    serve.add_argument("--host", default="127.0.0.1", help="address to listen on (default: this machine only)")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--threads", type=int, default=8, help="requests handled at once")
    serve.set_defaults(func=cmd_serve)

    worker = sub.add_parser("worker", help="run collections, the schedule, emailed reports and retention")
    worker.add_argument("--once", action="store_true", help="drain the queue and exit")
    worker.set_defaults(func=cmd_worker)

    mig = sub.add_parser("migrate", help="apply database upgrades (the portal and worker also do this on start)")
    mig.set_defaults(func=cmd_migrate)

    admin = sub.add_parser("create-admin", help="create an admin user")
    admin.add_argument("username")
    admin.set_defaults(func=cmd_create_admin)

    app = sub.add_parser("create-app", help="create the read-only multi-tenant Entra app")
    app.add_argument("--name", default="Office Sentry (read-only)")
    app.add_argument("--tenant", default="organizations", help="your tenant ID or domain")
    app.add_argument(
        "--cloud",
        default="commercial",
        choices=["commercial", "gcc_high", "dod", "china"],
        help="the Microsoft cloud to register the app in (each national cloud needs its own app)",
    )
    app.set_defaults(func=cmd_create_app)

    update = sub.add_parser("update-app", help="add a release's new read-only permissions to the app (device sign-in)")
    update.add_argument("--connection", type=int, help="the app connection's number (needed when there are several)")
    update.add_argument("--tenant", default="organizations", help="your tenant ID or domain")
    update.set_defaults(func=cmd_update_app)

    rotate = sub.add_parser("rotate-keys", help="re-encrypt credentials with the newest key")
    rotate.add_argument(
        "--new",
        action="store_true",
        help="make new keys (in the worker's container, the worker's own too); signs everyone out",
    )
    rotate.add_argument(
        "--distrust-old-backups",
        action="store_true",
        help="in the worker's container: stop accepting the backups there are, since the key may have been stolen",
    )
    rotate.set_defaults(func=cmd_rotate_keys)

    own = sub.add_parser(
        "tenant-keys", help="say whether the worker's own key opens the app connections' certificate keys"
    )
    own.add_argument("--lost", action="store_true", help="the key file is gone for good: make new certificates")
    own.add_argument("--yes", action="store_true", help="with --lost: go ahead")
    own.set_defaults(func=cmd_tenant_keys)

    link = sub.add_parser("setup-link", help="print the one-time link for creating the first admin")
    link.add_argument(
        "--wait", type=int, default=0, metavar="SECONDS", help="first wait up to this long for the link to work"
    )
    link.set_defaults(func=cmd_setup_link)

    staff = sub.add_parser(
        "staff-sign-in", help="show, or switch from the server, how staff sign in (Microsoft or passwords)"
    )
    staff.add_argument("--passwords", choices=("on", "off"), help="let staff sign in with passwords again (on), or not")
    staff.add_argument("--off", action="store_true", help="turn Microsoft sign-in off (passwords come back on)")
    staff.set_defaults(func=cmd_staff_sign_in)

    lock = sub.add_parser("lockdown", help="lock Office Sentry down, or lift a lockdown, without signing in")
    which = lock.add_mutually_exclusive_group()
    which.add_argument("--on", action="store_true", help="sign everyone out and let only Administrators in")
    which.add_argument("--off", action="store_true", help="lift the lockdown")
    lock.add_argument("--stop-collecting", action="store_true", help="with --on, stop reading clients too")
    lock.set_defaults(func=cmd_lockdown)

    health = sub.add_parser("healthcheck", help="exit 0 if the web portal or worker is healthy (for Docker)")
    health.add_argument("service", choices=["web", "worker"])
    health.add_argument("--port", type=int, default=8000)
    health.set_defaults(func=cmd_healthcheck)

    up = sub.add_parser("upgrade-database", help="copy and upgrade the database, with the portal and worker stopped")
    up.add_argument("--token", help="put this in the copy's name (the updater's, to find its copy again)")
    up.set_defaults(func=cmd_upgrade_database)

    backup = sub.add_parser("backup", help="save a consistent copy of the database")
    backup.add_argument("--dir", help="folder for backups (default: <data dir>/backups)")
    backup.add_argument(
        "--keep", type=int, help="how many backups to keep (0 = all; default: as on Settings > Backups)"
    )
    backup.add_argument(
        "--unless-recent",
        type=int,
        metavar="MINUTES",
        help="do nothing when the worker made a copy this recently, and it's still unchanged",
    )
    backup.set_defaults(func=cmd_backup)

    status = sub.add_parser("backup-status", help="show what each backup job last did")
    status.add_argument("--json", action="store_true", help="print backup-status.json")
    status.add_argument(
        "--record", choices=["offsite", "restore_check"], help="record a backup job's result (for deploy/jobs.sh)"
    )
    status.add_argument("--ok", action="store_true")
    status.add_argument("--failed", action="store_true")
    status.add_argument("--off", action="store_true", help="the job isn't set up, so it skipped")
    status.add_argument("--detail", default="", help="what it did, in a few words")
    status.add_argument("--error", default="", help="why it failed, in a few words")
    status.set_defaults(func=cmd_backup_status)

    check = sub.add_parser("check-backup", help="check a backup is sound and say what's in it, without restoring it")
    check.add_argument("file", help="the backup to check (.db or .db.gz)")
    check.add_argument("--record", action="store_true", help="record the result as the restore check")
    check.add_argument(
        "--history",
        metavar="FILE",
        help="a list of the off-site storage's activity history files, one a line, when they aren't beside the copy",
    )
    check.set_defaults(func=cmd_check_backup)

    newest = sub.add_parser("newest-backup", help="name the newest backup in a folder that this worker signed")
    newest.add_argument("folder", help="the folder; the .sig files are enough")
    newest.set_defaults(func=cmd_newest_backup)

    restore = sub.add_parser("restore", help="replace the database with a backup (stop the portal and worker first)")
    restore.add_argument("file", help="the backup to restore, e.g. /data/backups/officesentry-20261005-033000.db.gz")
    restore.add_argument("--force", action="store_true", help="restore even if the worker seems to be running")
    restore.add_argument(
        "--unsigned", action="store_true", help="restore a copy the worker didn't sign, or that was changed since"
    )
    restore.set_defaults(func=cmd_restore)

    cloud = sub.add_parser(
        "cloud-restore", help="fetch a copy from cloud storage and restore it; asks for the storage and recovery keys"
    )
    cloud.add_argument("--force", action="store_true", help="restore even if the worker seems to be running")
    cloud.add_argument(
        "--keep-sign-ins",
        action="store_true",
        help="if you know that a copy that can't be checked is yours: let the people in it sign in as before",
    )
    cloud.set_defaults(func=cmd_cloud_restore)

    cloud_log = sub.add_parser(
        "cloud-log",
        help="save the copy of the activity log in cloud storage as CSV; asks for the storage and recovery keys",
    )
    cloud_log.add_argument("file", nargs="?", default="activity-log.csv", help="the file to make (activity-log.csv)")
    cloud_log.set_defaults(func=cmd_cloud_log)

    now = sub.add_parser(
        "cloud-send-now", help="send cloud copies without waiting a day after the storage or recovery key changed"
    )
    now.set_defaults(func=cmd_cloud_send_now)

    compact = sub.add_parser(
        "compact",
        help="compress old snapshot data now and shrink the database file (the worker compresses it gradually anyway)",
    )
    compact.set_defaults(func=cmd_compact)

    history = sub.add_parser(
        "history", help="show how far the daily history has been recorded (the worker records it in the background)"
    )
    what = history.add_mutually_exclusive_group()
    what.add_argument(
        "--dry-run", action="store_true", help="estimate the room and time recording the rest needs, writing nothing"
    )
    what.add_argument(
        "--backfill", action="store_true", help="record everything left now rather than in the background"
    )
    what.add_argument(
        "--verify",
        action="store_true",
        help="check every recorded run that still has its snapshot reads back exactly as stored",
    )
    history.add_argument("--seconds", type=float, default=20, help="with --dry-run: how long to sample for")
    history.set_defaults(func=cmd_history)

    delete = sub.add_parser("delete-tenant", help="delete a client and everything stored for it")
    delete.add_argument("tenant_id", type=int, help="the number in the client's address, /tenants/<id>")
    delete.add_argument(
        "--delete-client-users", action="store_true", help="also delete client accounts that have no other client"
    )
    delete.add_argument("--yes", action="store_true", help="don't ask for the client's name (for scripts)")
    delete.set_defaults(func=cmd_delete_tenant)

    pkg = sub.add_parser(
        "support-package",
        help="write a zip of versions, settings, health checks, recent failures and logs, with secrets and client "
        "data taken out, to attach to a bug report",
    )
    pkg.add_argument(
        "--out", help="the file to write (default: officesentry-support-<date>.zip here; - for standard output)"
    )
    pkg.add_argument(
        "--include-identifiers",
        action="store_true",
        help="keep client names, Microsoft tenant IDs, domains and user names (for a private channel only)",
    )
    pkg.set_defaults(func=cmd_support_package)

    updater = sub.add_parser(
        "updater",
        help="install a release when an admin presses Update (the updater service in docker-compose.yml only)",
    )
    updater.set_defaults(func=cmd_updater)

    files = sub.add_parser("release-files", help="print the files this release came with (for the updater)")
    files.set_defaults(func=cmd_release_files)

    live = sub.add_parser("live-test", help="collect from a test tenant using OFFICESENTRY_TEST_* variables")
    live.add_argument("--collector", action="append", help="only run this collector (repeatable)")
    live.add_argument("--out", help="also write XLSX exports to this folder")
    live.add_argument(
        "--connection", type=int, help="app connection to link the tenant to (default: the only one, if there's one)"
    )
    live.add_argument("--record", help="save the responses, scrubbed of names, emails and IDs, as a test fixture")
    live.add_argument(
        "--canary",
        metavar="REPORT",
        help="compare the responses' shape with tests/fixtures/live_tenant.json and write a report "
        "(Markdown) here; exits 1 if Microsoft changed something",
    )
    live.add_argument(
        "--dns-over-https",
        action="store_true",
        help="look DNS records up over HTTPS, where this machine's DNS is blocked",
    )
    live.add_argument(
        "--permissions",
        action="store_true",
        help="only try the permissions added in 2.10 (Teams phone, Purview, Defender for Endpoint) and print whether "
        "each one answered: counts, field names and error codes, never anything from the tenant",
    )
    live.set_defaults(func=cmd_live_test)

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.command == "support-package":
        # The one command that must work when the configuration doesn't load: the package then says why.
        try:
            cfg = load_config()
        except ValueError as exc:
            print(f"The configuration didn't load ({exc}); the package says so.", file=sys.stderr)
            cmd_support_package(args, None, config_error=str(exc))
            return
        cmd_support_package(args, cfg)
        return
    if args.command in ("updater", "release-files"):
        # They read no settings and decrypt nothing, so they get no keys (and make none).
        args.func(args, None)
        return
    try:
        cfg = load_config()
    except ValueError as exc:
        cant_start(exc)
    args.func(args, cfg)


if __name__ == "__main__":
    main()
