"""Copies of the backups in cloud storage, S3-compatible or Azure's (Settings > Backups, "Cloud storage").

After each backup the worker encrypts the copy and stores it in a bucket, locked so that nobody, this server
included, can delete or change it for ``LOCKED``. That's the point of it: whoever takes over the server or its
storage key can stop new copies, and can't touch the ones already there.

* **Encryption** is age (age-encryption.org, https://c2sp.org/age), so a copy can be opened without Office
  Sentry. Each is encrypted to the admin's *recovery key*, made in their browser and never sent here, and to an
  *opening key* of the worker's (its own entry in ``tenant-keys.json``), for the weekly test and for restoring on
  this server.
* **secrets.json** goes with each copy, encrypted to the recovery key alone: the worker can't open it again, and
  nothing in the portal ever offers it. Without it a new server could read everything but the stored passwords.
  ``tenant-keys.json`` never goes anywhere.
* **The wait.** Nothing goes to storage in the first ``WAIT`` after it's connected or changed, except the small
  file that tries it, and a new recovery key opens nothing for as long: an intruder with an Administrator's
  sign-in could otherwise have every client's data sent to a bucket and a key of theirs within a minute. Every
  Administrator is told. While only the recovery key is new, copies go on under the one before, unless
  somebody else may have that. ``cloud-send-now`` on the server skips the wait.
* **What's there** is said by a manifest per copy, signed with the worker's key (``backup_signing.py``). The
  storage is never believed: it can hold files, or newer versions of files, that someone else put there.
  Which copies the worker sent, what it last found, and the key it encrypts to, are in its own record
  (``backup_copies.py``), which the portal can't write. What the portal saves is only a request.
* **The storage key** is sealed to the worker as the certificate keys are (``tenant_keys.py``), so the portal
  can replace it and not read it.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyrage

from . import azure_blob, backup_copies, backup_signing, backups, gate, plainfile, s3, tenant_keys
from .db import audit, transaction, utcnow
from .schedule import iso
from .text import readable

log = logging.getLogger(__name__)

LOCKED = timedelta(days=30)
RENEW = timedelta(days=8)  # what's kept for longer is locked again when less than this is left
NIGHTLY = timedelta(days=30)  # every copy is kept this long...
MONTHLY = 12  # ...and the first of each month for this many
YEAR = timedelta(days=366)
TEST_EVERY = timedelta(days=7)
WAIT = timedelta(days=1)  # before anything goes to new storage, or under a new recovery key
TRY_AGAIN = timedelta(hours=1)
FAILS_TOLD = 3  # an hour apart: storage that's briefly busy is nobody's problem
ENTRY = "backup_opening"  # in tenant-keys.json: {"keys": [age identities, newest first]}
MANIFEST_LIMIT = 4 * 2**20
LOOKED_AT = 5_000  # manifests read from each end in one look through the storage: the oldest, and the newest
STRAYS = 20  # files in its folder the worker doesn't know that it reads, to see whether they're its own
LOOK_PAGES = 300  # of a thousand files: as far as the worker lists its own folder each night. A year's copies are one
FOLDER = re.compile(r"officesentry-[0-9a-f]{8}")
MANIFEST = re.compile(rf"({FOLDER.pattern})/copies/officesentry-[0-9]{{8}}-[0-9]{{6}}\.json")
RECIPIENT = re.compile(r"age1[02-9ac-hj-np-z]{58}")

# Who an address belongs to, and where the region is in it. Any other S3-compatible storage works too.
PROVIDERS = {
    "b2": ("Backblaze B2", "https://s3.<region>.backblazeb2.com"),
    "wasabi": ("Wasabi", "https://s3.<region>.wasabisys.com"),
    "aws": ("Amazon S3", "https://s3.<region>.amazonaws.com"),
    "hetzner": ("Hetzner", "https://<region>.your-objectstorage.com"),
    "azure": ("Azure Blob Storage", ""),  # its own kind (``azure_blob.py``), where the "region" is the account's name
    "other": ("S3-compatible storage", ""),
}


class CloudError(Exception):
    """A cloud copy that didn't work, in words for people."""


# -- Keys ----------------------------------------------------------------------------------------------


def recipient_problem(public: str) -> str | None:
    """Why ``public`` isn't the public half of a recovery key, or None."""
    if not RECIPIENT.fullmatch(public or ""):
        return "That isn't the public half of a recovery key. It starts with age1."
    try:
        pyrage.x25519.Recipient.from_str(public)
    except pyrage.RecipientError:
        return "That recovery key has a typing mistake in it."
    return None


def key_code(public: str) -> str:
    """The end of a recovery key's public half, short enough to compare by eye: which key a saved note is about. It's in
    the note too, where the browser writes it (``recovery.js``)."""
    end = public[-12:]
    return "-".join(end[n : n + 4] for n in range(0, len(end), 4))


def new_identity() -> tuple[str, str]:
    """A new key pair, (private, public), in age's own form."""
    made = pyrage.x25519.Identity.generate()
    return str(made), str(made.to_public())


def openers(cfg) -> list[pyrage.x25519.Identity]:
    """The worker's opening keys, newest first. None of them in the portal, or on an install without a key file."""
    stored = list(cfg.backup_opening_keys)
    if not stored and cfg.tenant_keys_file is not None:
        stored = backup_signing.entry_of(cfg.tenant_keys_file, ENTRY).get("keys") or []
    try:
        return [pyrage.x25519.Identity.from_str(k) for k in stored]
    except (pyrage.IdentityError, TypeError) as exc:
        raise CloudError("Configuration problem: the worker's key for opening cloud copies isn't a valid key.") from exc


def ensure_opener(cfg) -> list[pyrage.x25519.Identity]:
    """``openers``, making the key the first time. Call it inside a write transaction (as ``backup_signing.ensure``)."""
    if (found := openers(cfg)) or cfg.tenant_keys_file is None or not cfg.tenant_keys_file.exists():
        return found
    try:
        backup_signing.save_entry(cfg.tenant_keys_file, {"keys": [new_identity()[0]]}, ENTRY)
    except OSError as exc:
        log.warning("Cloud copies can't be tested here: the key can't be saved in %s (%s)", cfg.tenant_keys_file, exc)
        return []
    log.info("Made a key for opening cloud copies in %s. Save that file again.", cfg.tenant_keys_file)
    return openers(cfg)


def rotate_opener(cfg) -> bool:
    """A new opening key. The old ones stay in the file: copies up to a year old are encrypted to them."""
    if cfg.backup_opening_keys or cfg.tenant_keys_file is None:
        return False
    keys = backup_signing.entry_of(cfg.tenant_keys_file, ENTRY).get("keys") or []
    if keys:
        backup_signing.save_entry(cfg.tenant_keys_file, {"keys": [new_identity()[0], *keys]}, ENTRY)
    return bool(keys)


# -- The destination -------------------------------------------------------------------------------------


def destination(conn):
    """The storage backups go to, or None. There's one."""
    return conn.execute("SELECT * FROM backup_destinations ORDER BY id LIMIT 1").fetchone()


def provider_of(endpoint: str) -> tuple[str, str]:
    """Whose storage an address is (a key of ``PROVIDERS``), and the region in it ("" for storage we don't know)."""
    if m := azure_blob.ADDRESS.fullmatch(endpoint):
        return "azure", m[1]
    for key, (_, pattern) in PROVIDERS.items():
        if pattern and (m := re.fullmatch(re.escape(pattern).replace("<region>", "([a-z0-9-]+)"), endpoint)):
            return key, m[1]
    return "other", ""


def address(typed: str) -> str:
    """An address as people type it, without a slash at the end and with the https:// they left out."""
    typed = typed.strip().rstrip("/")
    return typed if "://" in typed or not typed else f"https://{typed}"


def filled_in(typed: dict, secret: str | None) -> tuple[dict, str | None]:
    """What somebody typed for storage, with what's worked out from it: whose it is, the region in the address and, for
    Azure, what its SAS token says of itself instead of a key ID. ``secret`` None is one that's kept."""
    fields = {**typed, "endpoint": address(typed["endpoint"])}
    fields["provider"], region = provider_of(fields["endpoint"])
    fields["region"] = region or typed["region"] or "us-east-1"
    if fields["provider"] == "azure" and secret:
        secret = azure_blob.token(secret)
        fields["key_id"] = azure_blob.key_id(secret)
    return fields, secret


def storage_problem(fields: dict, secret: str | None, reading: bool = False) -> str | None:
    """What's wrong with what somebody typed for storage (``filled_in``), or None. ``secret`` None is one that's kept.
    ``reading``: it's only to get copies back with."""
    if problem := s3.endpoint_problem(fields["endpoint"]):
        return problem
    if provider_of(fields["endpoint"])[0] == "azure":
        if not azure_blob.CONTAINER.fullmatch(fields["bucket"]):
            return "That isn't a container name: small letters, numbers and single dashes, 3 to 63 of them."
        return azure_blob.token_problem(secret, datetime.now(UTC), reading) if secret is not None else None
    if not s3.BUCKET.fullmatch(fields["bucket"]):
        return "That isn't a bucket name: small letters, numbers, dots and dashes, 3 to 63 of them."
    if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", fields["region"]):
        return "That isn't a region. Your provider shows it beside the bucket."
    if not re.fullmatch(r"[!-~]{3,200}", fields["key_id"]):
        return "Enter the key ID your provider shows, with no spaces."
    if secret is not None and not re.fullmatch(r"[!-~]{3,500}", secret):
        return "Enter the secret key your provider shows, with no spaces."
    return None


def provider_name(d) -> str:
    return PROVIDERS.get(d["provider"], PROVIDERS["other"])[0]


def _bound_to(d) -> str:
    """What a stored secret belongs to: moved to another address or bucket, it doesn't open."""
    return f"backup_destinations:{d['id']}:{d['endpoint']} {d['bucket']} {d['key_id']}"


def save(conn, vault, fields: dict, secret: str | None, user: str, leaked: bool = False) -> int:
    """Store where backups go: ``fields`` are the table's own columns. ``secret`` None keeps the one stored,
    which only opens while the address, bucket and key ID stay the same. ``leaked`` with a new recovery key: somebody
    else may have the one before. The caller checks who's asking, and holds the transaction."""
    old = destination(conn)
    row = {k: fields[k] for k in ("provider", "endpoint", "region", "bucket", "key_id", "recovery_public")}
    same_key = old and old["recovery_public"] == row["recovery_public"]
    row["old_key_leaked"] = old["old_key_leaked"] if same_key else int(leaked)
    was = old or _was(conn)
    if was and (was["endpoint"], was["bucket"]) == (row["endpoint"], row["bucket"]):
        row["folder"] = was["folder"]
    else:
        row["folder"] = _folder()
    # The worker looks once a minute, and knows a change by ``fingerprint``. Without this, storage turned off and
    # connected again inside that minute, or a key put back and changed again, would look like nothing happened: no
    # alert, and the day's wait would run on from where it was. It's no secret, and no defence against someone who
    # can write the database: they can put the old value back, and can read every client's data there anyway.
    same = old and all(old[k] == row[k] for k in ("endpoint", "bucket", "recovery_public"))
    row["change"] = old["change"] if same else secrets.token_hex(8)
    if old:
        number = old["id"]
        conn.execute(
            f"UPDATE backup_destinations SET {', '.join(f'{k} = ?' for k in row)} WHERE id = ?",
            (*row.values(), number),
        )
    else:
        row |= {"secret_enc": "", "created_at": utcnow(), "created_by": user}
        number = conn.execute(
            f"INSERT INTO backup_destinations ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
            tuple(row.values()),
        ).lastrowid
    if secret is not None:
        d = destination(conn)
        public = tenant_keys.published(conn)
        kept = tenant_keys.seal(public, secret, _bound_to(d)) if public else vault.encrypt(secret)
        conn.execute("UPDATE backup_destinations SET secret_enc = ? WHERE id = ?", (kept, number))
    return number


def _folder() -> str:
    return f"officesentry-{secrets.token_hex(4)}"  # two servers never write in the same one


def new_folder(conn) -> None:
    """Start in a folder of this server's own, on one that was restored from another's copy (``new_server.py``)."""
    conn.execute("UPDATE backup_destinations SET folder = ?, change = ?", (_folder(), secrets.token_hex(8)))
    conn.execute("DELETE FROM settings WHERE key = ?", (WAS,))


def forget(conn) -> None:
    """Know of no storage at all, not even where copies went before."""
    disconnect(conn)
    conn.execute("DELETE FROM settings WHERE key = ?", (WAS,))


LOG_ON = "cloud_backup.log"  # '1': the activity log is copied there too (``cloud_log.py``)
WAS = "cloud_backup.was"  # where copies went before cloud backups were turned off, to go on in the same folder


def _was(conn) -> dict | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (WAS,)).fetchone()
    try:
        found = json.loads(row[0]) if row else {}
        return found if FOLDER.fullmatch(found["folder"]) and found["endpoint"] and found["bucket"] else None
    except (ValueError, KeyError, TypeError):
        return None


def forget_unless(conn, recovery: str, by: str) -> str | None:
    """In a database that was restored from a copy: know of no storage unless copies for it are encrypted to
    ``recovery``, the public half of the recovery key that opened this one. They'd be somebody else's to read. Returns
    the bucket that was forgotten."""
    d = destination(conn)
    if d is not None and d["recovery_public"] == recovery:
        return None
    with transaction(conn):
        forget(conn)
        if d is not None:
            audit(conn, by, "backup_cloud_disconnected", detail=f"{d['bucket']}: it has another recovery key")
    return d["bucket"] if d is not None else None


def disconnect(conn) -> None:
    """Stop sending copies, and forget the storage key. What's in the storage stays there."""
    if (d := destination(conn)) is not None:
        backup_copies.store_setting(conn, WAS, json.dumps({k: d[k] for k in ("endpoint", "bucket", "folder")}))
        conn.execute("DELETE FROM backup_destinations")
        conn.execute("DELETE FROM settings WHERE key = ?", (LOG_ON,))  # other storage is asked about again


def _secret(d, vault) -> str:
    value = d["secret_enc"]
    try:
        if not tenant_keys.is_sealed(value):
            return vault.decrypt(value)
        if vault.tenant_keys is None:
            raise tenant_keys.TenantKeyError("only the worker can open it")
        return vault.tenant_keys.open(value, _bound_to(d))
    except Exception as exc:  # another server's key after a restore, or a row somebody changed
        raise CloudError(
            "The storage key can't be opened on this server. Enter it again on Settings > Backups."
        ) from exc


def reseal(conn, vault, look: bool = False) -> bool:
    """Seal the storage key to the worker's current key, as ``tenant_keys.reseal`` does the certificate keys.
    Returns whether it changed, or with ``look`` whether it would. One that can't be opened is left, and said
    when a copy next goes to the storage."""
    keys, d = vault.tenant_keys, destination(conn)
    if keys is None or d is None or not d["secret_enc"]:
        return False
    if tenant_keys.is_sealed(d["secret_enc"]) and tenant_keys.sealed_to(d["secret_enc"]) == keys.ids[0]:
        return False
    try:
        secret = _secret(d, vault)
    except CloudError:
        return False
    if not look:
        conn.execute(
            "UPDATE backup_destinations SET secret_enc = ? WHERE id = ?", (keys.seal(secret, _bound_to(d)), d["id"])
        )
    return True


def bucket(d, vault) -> s3.Bucket:
    return open_storage(d, _secret(d, vault))


def open_storage(fields, secret: str) -> s3.Bucket:
    """The storage at an address that was checked (``storage_problem``). Nothing is sent to it yet."""
    if provider_of(fields["endpoint"])[0] == "azure":
        return azure_blob.Container(fields["endpoint"], fields["bucket"], secret)
    return s3.Bucket(fields["endpoint"], fields["region"], fields["bucket"], fields["key_id"], secret)


def fingerprint(d) -> str:
    """Where copies go and who can open them, so the worker notices when either changes."""
    where = [d["endpoint"], d["bucket"], d["folder"], d["recovery_public"], d["change"]]
    return hashlib.sha256("\n".join(where).encode()).hexdigest()[:16]


def state(found: dict | None) -> dict:
    """The cloud part of the worker's record."""
    return (found or {}).get("cloud") or {}


def reader(cloud: dict, now: datetime) -> str | None:
    """The recovery key a copy sent now is encrypted to, by the worker's record. None in the wait, when nothing goes."""
    if not cloud.get("for"):
        return None
    return cloud["recovery"] if cloud["ready"] or cloud["wait_from"] <= iso(now - WAIT) else cloud["reader"]


def waits_until(cloud: dict, now: datetime) -> str | None:
    """When the wait is over, while there is one: for the storage or, with a ``reader`` meanwhile, for the key."""
    if not cloud.get("for") or reader(cloud, now) == cloud["recovery"]:
        return None
    return iso(datetime.fromisoformat(cloud["wait_from"]) + WAIT)


def stop_code(cfg, cloud: dict) -> str:
    """What the button in the alert about this change carries (``web.backup_pages.stop_from_alert``). Nothing is
    stored for it: only something with the portal's secret key can work it out."""
    change = f"stop cloud backups {cloud['for']} {cloud['since']}"
    return hmac.new(cfg.secret_key.encode(), change.encode(), hashlib.sha256).hexdigest()[:40]


def skip_wait(conn, cfg, d) -> None:
    """Send copies to ``d`` from now on. Only for somebody at the server itself, who has what's in them already."""
    where = fingerprint(d)

    def change(found: dict) -> None:
        if state(found).get("for") != where:
            raise CloudError("The storage or the recovery key was changed just now. Run this again to see it.")
        found["cloud"]["ready"] = True

    backup_copies.update(conn, cfg, change)


# -- Checking the storage ----------------------------------------------------------------------------------


def check(conn, cfg, vault, progress=lambda text: None) -> dict:
    """Try the storage for real: store a small file, locked for as long as a copy is, read it back, and see whether it
    can be replaced or deleted anyway. Records and returns ``{"ok", "protected", "unsure", "at", "error", "why"}``.
    ``unsure`` is why a lock the storage says is there couldn't be tried."""
    d = destination(conn)
    if d is None:
        raise CloudError("No cloud storage is set up.")
    progress("Checking the storage")
    notice(conn, cfg, d)
    result = {"ok": False, "protected": False, "unsure": "", "at": utcnow(), "error": "", "why": ""}
    result["for"] = fingerprint(d)
    try:
        store = bucket(d, vault)
        key, body = f"{d['folder']}/check/{iso(datetime.now(UTC)).replace(':', '')}", secrets.token_bytes(32)
        try:
            version = store.put(key, body, datetime.now(UTC) + LOCKED)
            result["protected"] = True
        except s3.StorageError as exc:
            if exc.code in ("InvalidAccessKeyId", "SignatureDoesNotMatch", "NoSuchBucket"):
                raise
            if not exc.status and not isinstance(exc, s3.NotLocked):  # it couldn't be reached at all
                raise
            version = store.put(key, body)  # it may only be the lock it won't do
            result["why"] = str(exc)
        if store.read(key, version) != body:
            raise CloudError("What was read back from the storage isn't what was stored.")
        if result["protected"]:
            result |= _try_lock(store, key, version, body)
        elif not _deleted(store, key, version):
            raise CloudError(
                "The key can't delete files, so old copies would never be removed. Give it that permission too."
            )
        # From other times, once their lock is over.
        for old in list(itertools.islice(store.versions(f"{d['folder']}/check/"), 100)):
            if old.id != version:
                try:
                    store.delete(old.key, old.id)
                except s3.StorageError:
                    pass
        result["ok"] = True
    except (CloudError, s3.StorageError) as exc:
        result["error"] = str(exc)
        result |= {"protected": False, "unsure": ""}
    backup_copies.update(conn, cfg, lambda found: found.setdefault("cloud", {}).update(check=result))
    return result


def _try_lock(store: s3.Bucket, key: str, version: str, body: bytes) -> dict:
    """What the lock on a file is worth, when the storage says it's there. Another file is stored over it, without a
    lock. The first has to be there still, and can't be deleted. The other can: otherwise it may not be the lock that
    stops it. Returns what that changes in ``check``'s result."""
    other = store.put(key, secrets.token_bytes(32))
    try:
        kept = bool(version) and other != version and store.read(key, version) == body
    except s3.StorageError as exc:
        if exc.status != 404:
            raise
        kept = False
    if not kept:
        return {"protected": False, "why": "The storage doesn't keep versions: a locked file could be replaced."}
    can_delete = _deleted(store, key, other)
    if _deleted(store, key, version):
        return {"protected": False, "why": "The storage said the file was locked, and deleted it anyway."}
    if not can_delete:
        return {
            "unsure": "It wouldn't delete a file without a lock either, so this doesn't show that the lock works. "
            "Either the key may not delete files and their versions, or the storage locks every file by itself."
        }
    return {}


def _deleted(store: s3.Bucket, key: str, version: str) -> bool:
    """Whether the storage deleted it. Raises when it didn't say, because it's busy or can't be reached."""
    try:
        store.delete(key, version)
    except s3.StorageError as exc:
        if not 400 <= exc.status < 500 or exc.status == 429:
            raise
        return False
    return True


# -- Sending a copy ---------------------------------------------------------------------------------------


def _recipient(public: str):
    try:
        return pyrage.x25519.Recipient.from_str(public)
    except pyrage.RecipientError as exc:
        raise CloudError("The recovery key on Settings > Backups isn't a valid key. Make a new one.") from exc


def _encrypt(source: Path, dest: Path, recipients: list, sha256: str) -> dict:
    """``source`` encrypted as ``dest``, if it's still the file with ``sha256``. Returns the new file's facts."""
    plainfile.create(dest)
    with (
        open(source, "rb", opener=plainfile.plain) as plain,
        open(dest, "r+b", opener=plainfile.plain) as packed,
    ):
        read, written = plainfile.Hashing(plain), plainfile.Hashing(packed)
        pyrage.encrypt_io(read, written, recipients)
    if read.sha256 != sha256:
        raise CloudError(f"{source.name} was changed on this server, so it wasn't sent.")
    return {"sha256": written.sha256, "bytes": written.count, "plain_sha256": sha256}


def send(conn, cfg, vault, progress=lambda text: None) -> dict | None:
    """Send the newest backup to the storage, unless it's there already, then tidy up what's old. Records how
    it went. Returns the copy sent, or None when there was nothing to send. Raises ``CloudError``."""
    d = destination(conn)
    if d is None:
        return None
    now = datetime.now(UTC)
    public = reader(notice(conn, cfg, d), now)
    if public is None:
        return None
    try:
        sent = _send(conn, cfg, vault, d, public, now, progress)
    except Exception as exc:  # anything else too, or it would be tried again every minute
        if isinstance(exc, (CloudError, s3.StorageError)):
            error = str(exc)
        elif isinstance(exc, (OSError, pyrage.EncryptError)):
            error = f"The copy couldn't be encrypted: {getattr(exc, 'strerror', None) or exc}."
        else:
            log.exception("The cloud backup failed")
            error = f"Something went wrong ({type(exc).__name__}). The worker's log says more."
        fails = (state(backup_copies.record(cfg)).get("last") or {}).get("fails", 0) + 1
        _record(conn, cfg, last={"ok": False, "at": iso(now), "error": error[:500], "fails": fails})
        raise CloudError(error) from exc
    _record(conn, cfg, last={"ok": True, "at": iso(now), "error": "", "fails": 0})
    return sent


def _record(conn, cfg, **changes) -> None:
    backup_copies.update(conn, cfg, lambda found: found.setdefault("cloud", {}).update(changes))


def _list(conn, cfg, keys: backup_signing.Signer, copies: list[dict], **changes) -> None:
    """Record ``copies``, gathered while ``keys`` was the signing key. That can take an hour, and the key can be changed
    and distrusted meanwhile (``backup_copies.distrust``)."""

    def change(found: dict) -> None:
        now = backup_signing.signer(cfg)
        for c in copies if now is None or not now.accepts(keys.id) else []:
            if c.get("by_signature"):
                c["distrusted"] = True
        found.setdefault("cloud", {}).update(changes, copies=copies)

    backup_copies.update(conn, cfg, change)


def notice(conn, cfg, d) -> dict:
    """Once a minute, and before sending: notice in the worker that ``d``, the storage or the recovery key, was set,
    changed or taken away. The portal can write the settings, not when the worker first saw them or what it goes by
    meanwhile. Whoever uses ``d`` passes the row they use, never one read again. Returns the cloud part of the
    record."""
    cloud, where = state(backup_copies.record(cfg)), fingerprint(d) if d else None
    if cloud.get("for") == where:
        return cloud

    def change(found: dict) -> None:
        was, now = state(found), datetime.now(UTC)
        fresh = {"for": where, "since": utcnow(), "changed": "storage" if was else "", "ready": False, "reader": None}
        fresh["wait_from"] = fresh["since"]
        fresh |= {"copies": None, "check": None, "test": None, "last": {}}
        if was.get("strangers_seen"):  # it says which storage it's about: the same one may be connected again
            fresh["strangers_seen"] = was["strangers_seen"]
        if d:
            fresh |= {"recovery": d["recovery_public"], "at": [d["endpoint"], d["bucket"], d["folder"]]}
        copied = was.get("log") or {}
        if d and copied.get("on"):  # the activity log's copy goes on there, from its start (``cloud_log.py``)
            fresh["log"] = {"on": True, "since": copied["since"]}
        if d and was.get("at") == fresh["at"]:  # only the recovery key is new
            fresh |= {"changed": "key"} | {k: was[k] for k in ("copies", "check", "test", "last")}
            fresh |= {k: was[k] for k in ("strangers", "log") if k in was}
            before = reader(was, now)
            # Put back to the one still in use, it goes on. That isn't the one somebody else may have.
            if not d["old_key_leaked"] or before == d["recovery_public"]:
                fresh["reader"] = before
        found["cloud"] = fresh
        _tell(conn, cfg, fresh, d, with_log=bool(copied.get("on")))

    return state(backup_copies.update(conn, cfg, change))


def _tell(conn, cfg, cloud: dict, d, with_log: bool) -> None:
    """Tell every Administrator, whatever the alert settings say. From the worker's own record, not the activity log:
    a change made in the database alone is told too, and says that nobody is down for it."""
    from . import portal_alerts  # it reaches this module through system_health

    where = f"the bucket {d['bucket']} at {d['endpoint']}" if d else ""
    if not d:
        what = "Cloud backups were turned off" + (", and the activity log copy with them" if with_log else "")
    elif cloud["changed"] == "key":
        what = f"The recovery key that opens cloud backups was changed ({d['recovery_public'][:12]}…)"
    elif cloud["changed"]:
        what = f"Cloud backups now go somewhere else: {where}"
    else:
        what = f"Cloud backups were turned on, to {where}"
    stop = f"/admin/backups/stop/{stop_code(cfg, cloud)}" if d else ""
    portal_alerts.tell(
        conn, cfg, "backups", "critical" if d else "high", what, _who(conn), f"cloud:{cloud['since']}", stop
    )


CHANGES = """(action LIKE 'backup\\_cloud\\_%' ESCAPE '\\' AND action NOT LIKE 'backup\\_cloud\\_log\\_%' ESCAPE '\\'
 OR action IN ('backup_recovery_key_changed', 'backup_restored'))"""


def _who(conn, changes: str = CHANGES) -> str:
    """Who the activity log says did it, in words. ``changes`` is SQL for the entries it could be."""
    row = conn.execute(
        "SELECT CAST(username AS BLOB) AS username, CAST(ip AS BLOB) AS ip FROM audit_log"
        f" WHERE ts >= ? AND {changes} ORDER BY id DESC LIMIT 1",
        (iso(datetime.now(UTC) - timedelta(minutes=15)),),
    ).fetchone()
    if row is None:
        return "the activity log doesn't say who did it"
    who = readable(row["username"], 256) or "someone, with the button in an alert"
    return f"by {who}, from {readable(row['ip'], 64)}" if row["ip"] else f"by {who}, on the server's command line"


def due(conn, cfg, now: datetime, asked: str = "") -> str | None:
    """What the worker should do about cloud storage now: "check", "copy", "test", or None. ``asked`` is what somebody
    pressed a button for: that's done without waiting for its time, and never during a lockdown or the first day."""
    cloud = notice(conn, cfg, destination(conn))
    if not cloud.get("for"):
        return None
    if gate.quiet(conn):
        # Nothing goes out while Office Sentry is closed, and the day is for people to look at what changed, so it
        # starts when they're back. (Moved now and then, not every minute.)
        if not cloud["ready"] and cloud["wait_from"] <= iso(now - timedelta(minutes=10)):
            _record(conn, cfg, wait_from=iso(now))
        return None
    if not cloud["ready"] and waits_until(cloud, now) is None:
        _record(conn, cfg, ready=True)  # over for good, whatever happens later

    def ago(part: str) -> timedelta:
        at = (cloud.get(part) or {}).get("at")
        return now - datetime.fromisoformat(at) if at else timedelta.max

    if not (cloud.get("check") or {}).get("ok"):
        return "check" if asked or ago("check") >= TRY_AGAIN else None
    if not reader(cloud, now):
        return None
    sent = [c["name"] for c in backup_copies.in_cloud(cloud)]
    newest = backup_copies.to_send(backup_copies.record(cfg))
    tried = asked != "copy" and cloud["last"].get("ok") is False and ago("last") < TRY_AGAIN
    if newest and newest["name"] not in sent and not tried:
        return "copy"
    wait = TEST_EVERY if (cloud.get("test") or {}).get("ok") else timedelta(days=1)
    wanted = asked == "test" and not just_tested(cloud, now)
    if sent and (wanted or ago("test") >= wait) and openers(cfg):
        return "test"
    return None


def just_tested(cloud: dict, now: datetime) -> bool:
    """Whether the newest cloud copy passed its test in the last hour. Every test downloads the whole copy, which most
    providers charge for, and another one now would say the same."""
    test, copies = cloud.get("test") or {}, backup_copies.in_cloud(cloud)
    if not test.get("ok") or not copies or now - datetime.fromisoformat(test["at"]) >= TRY_AGAIN:
        return False
    return max(copies, key=lambda c: c["made_at"])["name"] == test.get("name")


def include_newest(conn, cfg) -> None:
    """Somebody asked for the newest copy to go, so it's no longer for this server alone. It goes when it may."""
    newest = next(iter(backup_copies.good(backup_copies.record(cfg))), None)
    if newest is None or not newest.get("server_only"):
        return

    def change(found: dict) -> None:
        for c in found["copies"]:
            if c["name"] == newest["name"]:
                c.pop("server_only", None)

    backup_copies.update(conn, cfg, change)


def _send(conn, cfg, vault, d, public: str, now: datetime, progress) -> dict | None:
    keys = backup_signing.signer(cfg)
    if keys is None:
        raise CloudError('Cloud copies need the worker\'s signing key (DEPLOY.md, "Signed backups").')
    with transaction(conn):
        opening = ensure_opener(cfg)
    found = backup_copies.record(cfg, keys)
    newest = backup_copies.to_send(found)
    if newest is None:
        raise CloudError("There's no good backup on this server to send.")
    store, cloud = bucket(d, vault), state(found)
    if (copies := cloud.get("copies")) is None:  # new storage, or a record that was lost
        copies = [{**c, "by_signature": True} for c in catalogue(store, d["folder"], keys)]
        _list(conn, cfg, keys, copies)
    protected = bool((cloud.get("check") or {}).get("protected"))
    until = now + LOCKED if protected else None
    made = None
    ours = backup_copies.in_cloud({"copies": copies})
    if newest["name"] not in [c["name"] for c in ours]:
        made = _upload(cfg, store, d, public, newest, found, ours, keys, opening, until, progress)
        if newest.get("by_signature"):
            made["by_signature"] = True
        copies = [*copies, made]
        _list(conn, cfg, keys, copies)
        if until and not all(p["until"] for p in (made["file"], made["keys"], made["manifest"])):
            # It could lock files when it was checked. The copy is there, so it's kept, and the page says what it's
            # worth now. Sent again it wouldn't be locked either.
            protected, why = False, "The storage has stopped locking files."
            _record(conn, cfg, check={**cloud["check"], "protected": False, "why": why})
    progress("Tidying up old cloud copies")
    copies, stuck = _tidy(store, copies, now, protected)
    _list(conn, cfg, keys, copies, stuck=stuck, testable=bool(opening))
    _look_for_strangers(conn, cfg, store, d, copies, keys, now)
    return made


def _server_keys(cfg) -> dict:
    """What's in secrets.json now, or the same from the environment. The file is read again: ``rotate-keys`` may
    have changed it since this worker started."""
    now = {"secret_key": cfg.secret_key, "encryption_keys": list(cfg.encryption_keys)}
    if os.environ.get("OFFICESENTRY_ENCRYPTION_KEYS"):
        return now
    try:
        stored = json.loads(plainfile.read(cfg.secrets_path))
        return {"secret_key": str(stored["secret_key"]), "encryption_keys": [str(k) for k in stored["encryption_keys"]]}
    except (OSError, ValueError, KeyError, TypeError):
        return now


def _upload(cfg, store, d, public, newest, found, copies, keys, opening, until, progress) -> dict:
    admin = _recipient(public)
    everyone = [admin, *(i.to_public() for i in opening[:1])]
    plainfile.folder(backup_copies.folder(cfg))
    here, base = backup_copies.folder(cfg), f"{d['folder']}/copies/{newest['name'].split('.')[0]}"

    def stored(key: str, facts: dict, source: Path | bytes) -> dict:
        try:
            version, locked = store.put(key, source, until, facts.get("sha256")), until
        except s3.NotLocked as exc:
            version, locked = exc.version, None
        return {**facts, "key": key, "version": version, "until": iso(locked) if locked else None}

    # Encrypted beside the backups, where there's room for it. Someone else can write there too, so what's sent
    # is checked against what was written.
    with tempfile.TemporaryDirectory(prefix=".cloud-", dir=here) as work:
        part = Path(work) / "sending.part"  # a name the server's own off-site copy leaves out
        progress("Encrypting the copy")
        facts = _encrypt(here / newest["name"], part, everyone, newest["sha256"])
        progress("Sending the copy to the cloud")
        main = stored(f"{base}.db.gz.age", facts, part)
        # Sent once, and again when the recovery key changes: the new one couldn't open it.
        there = {e["plain_sha256"]: e for c in copies for e in c["events"] if e["recovery"] == public}
        events = []
        for rel, e in sorted((found.get("events") or {}).items()):
            if not (old := there.get(e["sha256"])):
                progress(f"Sending the activity history ({rel})")
                facts = _encrypt(here / backups.EVENTS / f"{rel}{backups.COMPRESSED}", part, everyone, e["sha256"])
                facts["recovery"] = public
                name = f"{rel.removesuffix('.db').replace('/', '-')}-{e['sha256'][:12]}"
                old = stored(f"{d['folder']}/history/{name}.db.gz.age", facts, part)
            events.append({**old, "rel": rel})
    # What opens the stored passwords, for the holder of the recovery key alone.
    sealed = pyrage.encrypt(json.dumps(_server_keys(cfg)).encode(), [admin])
    facts = {"sha256": hashlib.sha256(sealed).hexdigest(), "bytes": len(sealed)}
    envelope = stored(f"{base}.keys.age", facts, sealed)
    facts = {
        "kind": "officesentry cloud copy 1",
        "name": newest["name"],
        "made_at": newest["made_at"],
        "release": newest["release"],
        "db_version": newest["db_version"],
        "folder": d["folder"],
        "recovery": public,
        "file": main,
        "events": events,
        "keys": envelope,
    }
    manifest = keys.sign(facts, backup_signing.CLOUD).encode()
    last = stored(f"{base}.json", {}, manifest)  # last, so a copy that has one is whole
    return {**facts, "manifest": last, "clients": newest["clients"]}


# -- What's there, and what's kept -----------------------------------------------------------------------------


def manifests(store: s3.Bucket, prefix: str) -> tuple[list[s3.Version], bool]:
    """What could say there's a copy, in every folder under ``prefix``, by when the storage got it, oldest first:
    the ``LOOKED_AT`` stored first and the ``LOOKED_AT`` stored last. Nobody can say something was stored earlier
    than it was, so files someone with the storage key adds come after the copies that were there; and the copies
    made after they stopped come after theirs. What neither end reaches is copies made while they went on adding,
    which the worker tells the team about (``_strangers``). Also returns whether any were left out."""
    kept, left_out = [], False

    def ends() -> list[s3.Version]:
        kept.sort(key=lambda v: (v.modified, v.key, v.id))
        return kept if len(kept) <= 2 * LOOKED_AT else kept[:LOOKED_AT] + kept[-LOOKED_AT:]

    for v in store.versions(prefix):
        if MANIFEST.fullmatch(v.key) and v.size <= MANIFEST_LIMIT:
            kept.append(v)
            if len(kept) > 4 * LOOKED_AT:  # one that belongs to either end is never among those let go
                kept, left_out = ends(), True
    left_out = left_out or len(kept) > 2 * LOOKED_AT
    if left_out:
        log.warning("There are more than %s files in the storage that look like copies", 2 * LOOKED_AT)
    return ends(), left_out


def _strangers(store: s3.Bucket, folder: str, copies: list[dict], keys, since: str) -> tuple[int, str]:
    """How many files in this server's own folder say there's a copy, aren't one it stored, and came after ``since``:
    somebody else has the storage key. Also returns when the last of them was stored. One of the server's own that
    it has no record of (stored, when the answer never came) isn't counted; past ``STRAYS`` they aren't read to see,
    since that many are nobody's lost answers."""
    mine = {(c["manifest"]["key"], c["manifest"]["version"]) for c in copies}
    unknown, count, newest = [], 0, since
    for v in store.versions(f"{folder}/copies/", LOOK_PAGES):
        if MANIFEST.fullmatch(v.key) and (v.key, v.id) not in mine and v.modified > since:
            count, newest = count + 1, max(newest, v.modified)
            if count <= STRAYS:
                unknown.append(v)
    if count > STRAYS:
        return count, newest
    for v in unknown:
        try:
            text = store.read(v.key, v.id, MANIFEST_LIMIT) if v.size <= MANIFEST_LIMIT else b""
        except s3.StorageError as exc:
            if not 400 <= exc.status < 500:
                raise
            text = b""  # one that can't be read isn't the worker's
        facts = keys.read(text.decode("utf-8", "replace"), backup_signing.CLOUD)
        count -= bool(facts and _whole(facts, folder))
    return count, newest


def _look_for_strangers(conn, cfg, store: s3.Bucket, d, copies: list[dict], keys, now: datetime) -> None:
    """Record how many files somebody else put in this server's folder (``strangers``), for the team to be told.
    Once the storage key is another one, those that were there are old news: only what comes after counts."""
    seen, at = state(backup_copies.record(cfg)).get("strangers_seen") or {}, [d["endpoint"], d["bucket"], d["folder"]]
    if seen.get("at") != at:
        seen = {}
    since = seen.get("since") or ""
    if seen.get("key_id") not in (None, d["key_id"]):
        since = seen.get("newest") or since
    try:
        count, newest = _strangers(store, d["folder"], copies, keys, since)
    except s3.TooMany:
        count, newest = LOOK_PAGES * 1000, iso(now)
    except s3.StorageError as exc:  # the copy is there: looking at what else is can wait for the next one
        log.warning("Couldn't look for files in the storage that aren't this server's: %s", exc)
        return
    if count:
        log.warning("%s files in the cloud storage say they're copies, and aren't this server's", count)
    seen = {"at": at, "since": since, "newest": newest, "key_id": d["key_id"]}
    _record(conn, cfg, strangers=count, strangers_seen=seen)


def read_copies(store: s3.Bucket, found: list[s3.Version], keys: backup_signing.Checker | None) -> list[dict]:
    """The copies that ``found`` says there are, oldest first, by those ``keys`` signed. Every version is looked at,
    so a copy somebody hid, or put something else in front of, is found. With no ``keys`` (a new server without the
    old ``tenant-keys.json``) nothing can be checked: ``unchecked`` says so on each."""
    copies, refused = {}, None
    for v in found:
        folder = MANIFEST.fullmatch(v.key)[1]
        try:
            text = store.read(v.key, v.id, MANIFEST_LIMIT)
        except s3.StorageError as exc:
            if not 400 <= exc.status < 500:
                raise
            refused = exc  # one that can't be read, which someone may have meant, is never why the others aren't
            continue
        facts = keys.read(text.decode("utf-8", "replace"), backup_signing.CLOUD) if keys else _unchecked(text)
        if not facts or not _whole(facts, folder):
            continue
        facts["manifest"] = {"key": v.key, "version": v.id, "until": facts["file"]["until"]}
        if not keys:
            facts["unchecked"] = True
            facts["manifest"]["modified"] = v.modified
        copies.setdefault((folder, facts["name"]), facts)
    if refused and not copies:
        raise refused
    return sorted(copies.values(), key=lambda c: c["made_at"])


def catalogue(store: s3.Bucket, folder: str, keys: backup_signing.Checker | None) -> list[dict]:
    """The copies in one folder of the storage (``read_copies``)."""
    return read_copies(store, manifests(store, f"{folder}/copies/")[0], keys)


def _unchecked(text: bytes) -> dict | None:
    try:
        facts = json.loads(text)
    except ValueError:
        return None
    return facts if isinstance(facts, dict) else None


def _whole(facts: dict, folder: str) -> bool:
    """A manifest with everything a restore needs, all of it in ``folder`` and with names that are only names."""
    try:
        parts = [facts["file"], facts["keys"], *facts["events"]]
        return (
            facts["kind"] == "officesentry cloud copy 1"
            and backup_signing.NAME.fullmatch(facts["name"]) is not None
            and datetime.fromisoformat(facts["made_at"]).tzinfo is not None
            and isinstance(facts["db_version"], int)
            and all(isinstance(e["recovery"], str) for e in (facts, *facts["events"]))
            and all(re.fullmatch("[0-9a-f]{64}", p["plain_sha256"]) for p in (facts["file"], *facts["events"]))
            and all(p["key"].startswith(f"{folder}/") and isinstance(p["bytes"], int) for p in parts)
            and all(isinstance(p["version"], str) and re.fullmatch("[0-9a-f]{64}", p["sha256"]) for p in parts)
            and all(re.fullmatch(r"[a-z_]{1,40}/[0-9]{4}-[0-9]{2}\.db", e["rel"]) for e in facts["events"])
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def kept(copies: Iterable[dict], now: datetime) -> tuple[list[dict], set[str]]:
    """The copies to keep: all from the last ``NIGHTLY``, and the first of each of the last ``MONTHLY`` months.
    The newest always stays, however old. Returns them, and the names of those that stay longer than ``NIGHTLY``.
    Distrusted ones never take another's place: they go when their own month is up, or their year for the first of a
    month."""
    every = sorted(copies, key=lambda c: c["made_at"])
    copies = backup_copies.in_cloud({"copies": every})
    first = {}
    for c in copies:
        first.setdefault(c["made_at"][:7], c["name"])
    longer = {*list(first.values())[-MONTHLY:], *(c["name"] for c in copies[-1:])}
    since = iso(now - NIGHTLY)
    staying = [c for c in copies if c["made_at"] >= since or c["name"] in longer]
    doubted = {}
    for c in every:
        if c.get("distrusted") and iso(now - YEAR) <= c["made_at"] <= iso(now):
            if doubted.setdefault(c["made_at"][:7], c) is c or c["made_at"] >= since:
                staying.append(c)
    return staying, longer


def _tidy(store: s3.Bucket, copies: list[dict], now: datetime, protected: bool) -> tuple[list[dict], int]:
    """Delete what isn't kept once its lock is over, and lock what is kept for longer again. Returns what's left,
    and how many old copies the storage wouldn't delete. Those are left for the next time: they're never why a
    backup counts as failed."""
    staying, longer = kept(copies, now)
    stays = {id(c) for c in staying}  # not by name, which a distrusted one can share
    needed = {(p["key"], p["version"]) for c in staying for p in _parts(c)}
    if protected:
        # A night's copy is let go when its first lock ends, so only what stays after that is locked again.
        for part in {(p["key"], p["version"]): p for c in staying if c["name"] in longer for p in _parts(c)}.values():
            if (part.get("until") or "") < iso(now + RENEW):
                try:
                    store.extend(part["key"], part["version"], now + LOCKED)
                except s3.StorageError as exc:
                    log.warning("Couldn't lock %s for longer: %s", part["key"], exc)
                    continue
                for c in staying:  # the same history file belongs to many copies
                    for p in _parts(c):
                        if (p["key"], p["version"]) == (part["key"], part["version"]):
                            p["until"] = iso(now + LOCKED)
    gone, stuck = set(), 0
    for c in copies:
        if id(c) in stays:
            continue
        parts = [p for p in _parts(c) if (p["key"], p["version"]) not in needed | gone]
        if any((p.get("until") or "") > iso(now) for p in parts):  # a copy goes whole or not at all
            staying.append(c)
            continue
        for p in parts:  # the manifest first: from then on nothing says there's a copy
            where = (p["key"], p["version"])
            try:
                store.delete(*where)
            except s3.StorageError as exc:
                log.warning("Couldn't delete the old cloud copy %s: %s", p["key"], exc)
                stuck += 1
                staying.append(c)
                break
            gone.add(where)
    return sorted(staying, key=lambda c: c["made_at"]), stuck


def _parts(c: dict) -> list[dict]:
    return [c["manifest"], c["file"], c["keys"], *c["events"]]


# -- Getting one back ----------------------------------------------------------------------------------------


def fetch(store: s3.Bucket, copy: dict, identities: list, into: Path, progress=lambda text: None) -> Path:
    """Download and open a copy into the empty folder ``into``: the backup itself, and its activity history in
    ``events`` beside it, as ``restore`` wants them. Every file has to be the one the manifest names. Returns the
    backup's path."""
    if not identities:
        raise CloudError("There's no key here that opens cloud copies.")
    progress("Downloading the copy")
    saved = into / copy["name"]
    _fetch_one(store, copy["file"], identities, saved)
    for e in copy["events"]:
        progress(f"Downloading the activity history ({e['rel']})")
        target = into / backups.EVENTS / f"{e['rel']}{backups.COMPRESSED}"
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _fetch_one(store, e, identities, target)
    return saved


def _fetch_one(store: s3.Bucket, facts: dict, identities: list, dest: Path) -> None:
    part = dest.with_name(dest.name + ".part")
    try:
        if store.fetch(facts["key"], facts["version"], part, facts["bytes"]) != facts["sha256"]:
            raise CloudError(f"{facts['key']} in the storage isn't the file that was sent.")
        plainfile.create(dest)
        with (
            open(part, "rb", opener=plainfile.plain) as packed,
            open(dest, "r+b", opener=plainfile.plain) as plain,
        ):
            written = plainfile.Hashing(plain)
            pyrage.decrypt_io(packed, written, identities)
        if written.sha256 != facts["plain_sha256"]:
            raise CloudError(f"{facts['key']} opened, but isn't what was backed up.")
    except pyrage.DecryptError as exc:
        raise CloudError("That key doesn't open this copy.") from exc
    finally:
        part.unlink(missing_ok=True)


def open_keys(store: s3.Bucket, copy: dict, identity) -> dict:
    """The ``secrets.json`` that belongs to a copy, for whoever has the recovery key."""
    facts = copy["keys"]
    sealed = store.read(facts["key"], facts["version"])
    if hashlib.sha256(sealed).hexdigest() != facts["sha256"]:
        raise CloudError(f"{facts['key']} in the storage isn't the file that was sent.")
    try:
        found = json.loads(pyrage.decrypt(sealed, [identity]))
        return {"secret_key": str(found["secret_key"]), "encryption_keys": [str(k) for k in found["encryption_keys"]]}
    except pyrage.DecryptError as exc:
        raise CloudError("That recovery key doesn't open this copy.") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise CloudError("The keys stored with this copy can't be read.") from exc


def test(conn, cfg, vault, progress=lambda text: None) -> dict:
    """The weekly test: download the newest cloud copy, open it, and check the database in it. Records and
    returns ``{"ok", "at", "error", "name", "clients"}``."""
    d, now = destination(conn), datetime.now(UTC)
    result = {"ok": False, "at": iso(now), "error": "", "name": "", "clients": None}
    try:
        copies = backup_copies.in_cloud(state(backup_copies.record(cfg)))
        if d is None or not copies:
            raise CloudError("There's no cloud copy to test yet.")
        opening = openers(cfg)
        if not opening:
            raise CloudError('The worker has no key of its own to open cloud copies with (DEPLOY.md, "Cloud copies").')
        newest = max(copies, key=lambda c: c["made_at"])
        result["name"] = newest["name"]
        here = backup_copies.folder(cfg)
        backups.check_space(here, 2 * newest["file"]["bytes"], compress=False)
        with tempfile.TemporaryDirectory(prefix=".cloud-", dir=here) as work:
            only = {**newest, "events": []}  # the history files are checked as they're sent, and are many
            saved = fetch(bucket(d, vault), only, opening, Path(work), progress)
            progress("Checking the database in it")
            result["clients"] = backups.inspect(saved)["tenants"]
        result["ok"] = True
    except (CloudError, s3.StorageError, backups.RestoreError) as exc:
        result["error"] = str(exc)[:500]
    except OSError as exc:
        result["error"] = f"The copy couldn't be opened here: {exc.strerror or exc}."
    _record(conn, cfg, test=result)
    return result


def clear_work(cfg) -> None:
    """Remove the working folders of a worker that stopped part way."""
    for left in backup_copies.folder(cfg).glob(".cloud-*"):
        if left.is_dir() and not left.is_symlink():
            shutil.rmtree(left, ignore_errors=True)
