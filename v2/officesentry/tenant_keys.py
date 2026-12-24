"""The keys only the worker has: they open the certificate keys that sign in to client tenants.

Everything else encrypted in the database is under the portal's own key (``crypto.Vault``, ``secrets.json``),
because the portal needs it to work. An app connection's certificate key is different: whoever has it can read
every client that approved the app, from anywhere. So it's *sealed* to a key pair whose private half is in
``tenant-keys.json``, which only the worker is given (``OFFICESENTRY_TENANT_KEYS_FILE``, or
``OFFICESENTRY_TENANT_KEYS`` where keys come from the environment). The worker publishes the public half in
``settings``. With that the portal can seal the key of a certificate it makes, and never open one, its own
included. The sign-ins it asks for are worker tasks (``signin_checks.py``).

* **Sealing** is X25519 to a fresh key each time, HKDF-SHA256, then AES-256-GCM:
  ``sealed1:<key id>:<base64 of the one-time public key, the nonce and the ciphertext>``. The row and the
  certificate's thumbprint are authenticated with it, so a sealed key only opens beside the certificate it was
  sealed with. (Not the column's name: switching to a replacement certificate moves key and thumbprint together
  from ``next_*``, and the portal does that without opening either.)
* **The worker trusts its own file, never the database.** It seals with the public key worked out from its
  private one. The published copy is only for the portal, and the worker puts it right if it changes.
* **Upgrading.** Keys stored under the portal's key are sealed when the worker starts and once a minute
  (``reseal``), which also picks up one the portal stored before a public key was published.
* **Without a key file** (Windows without Docker, or a ``docker-compose.yml`` from before) nothing is sealed and
  everything works as it did. System status says so where a file could be set up (``system_health.py``).
* **A lost file** stops the worker from starting (``open_for_worker``) rather than failing every client's
  sign-in one by one. ``python -m officesentry tenant-keys --lost`` makes a new file and new certificates.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
import sqlite3
from contextlib import contextmanager, nullcontext
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.fernet import InvalidToken
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .db import transaction, utcnow
from .times import ISO

log = logging.getLogger(__name__)

PREFIX = "sealed1:"
PUBLIC_SETTING = "tenant_keys.public"  # the worker's public key, for the portal to seal with
SINCE_SETTING = "tenant_keys.since"  # when keys were first sealed: backups from before then hold them unsealed
WIPE_SETTING = "tenant_keys.wipe"  # there while the write-ahead log may still hold a value sealing replaced
PORTAL_SETTING = "tenant_keys.portal"  # there while the portal can see the worker's keys, which it never should
FILE_NAME = "tenant-keys.json"
DOCKER_FILE = Path("/tenant-keys") / FILE_NAME  # where docker-compose.yml puts it, for the worker alone
# (encrypted column, the column of the certificate it belongs to)
COLUMNS = (("key_enc", "thumbprint"), ("next_key_enc", "next_thumbprint"))


class TenantKeyError(ValueError):
    """A sealed key that can't be opened here, or a key file that can't be used, in words for people."""


# -- Sealing ---------------------------------------------------------------------------------------


def _raw(public: X25519PublicKey) -> bytes:
    return public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def key_id(public: bytes) -> str:
    """The short name a sealed value gives the key it's sealed to. Says nothing about the private key."""
    return hashlib.sha256(public).hexdigest()[:12]


def is_sealed(value: str | None) -> bool:
    return bool(value) and value.startswith(PREFIX)


def sealed_to(value: str) -> str:
    """The id of the key a sealed value is sealed to."""
    return value.split(":", 2)[1]


def _bound_to(connection_id: int, thumbprint: str) -> str:
    return f"app_connections:{connection_id}:{thumbprint}"


def _secret(shared: bytes, one_time: bytes, public: bytes) -> bytes:
    return HKDF(hashes.SHA256(), 32, salt=one_time + public, info=b"officesentry tenant key 1").derive(shared)


def seal(public: bytes, plaintext: str, bound_to: str) -> str:
    """``plaintext`` for the holder of ``public``'s private key alone, authenticated with ``bound_to``."""
    one_time = X25519PrivateKey.generate()
    ours, head = _raw(one_time.public_key()), f"{PREFIX}{key_id(public)}"
    secret = _secret(one_time.exchange(X25519PublicKey.from_public_bytes(public)), ours, public)
    nonce = os.urandom(12)
    ciphertext = AESGCM(secret).encrypt(nonce, plaintext.encode(), f"{head}:{bound_to}".encode())
    return f"{head}:{base64.urlsafe_b64encode(ours + nonce + ciphertext).decode()}"


# -- The worker's keys -----------------------------------------------------------------------------


def _encoded(private: X25519PrivateKey) -> str:
    raw = private.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    return base64.urlsafe_b64encode(raw).decode()


def new_key() -> str:
    """A new private key, as it's written in the key file. (``openssl rand -base64 32`` makes one too.)"""
    return _encoded(X25519PrivateKey.generate())


def _parse(keys: list[str], where: str) -> list[X25519PrivateKey]:
    try:
        parsed = [X25519PrivateKey.from_private_bytes(base64.urlsafe_b64decode(k)) for k in keys]
    except (binascii.Error, ValueError, TypeError, AttributeError) as exc:
        raise TenantKeyError(f"Configuration problem: {where} doesn't hold valid keys.") from exc
    if not parsed:
        raise TenantKeyError(f"Configuration problem: {where} holds no keys.")
    return parsed


class TenantKeys:
    """The private keys: the first one seals, every one opens. Read again when the file changes, so a running
    worker picks up ``rotate-keys --new``."""

    def __init__(self, keys: list[str] | None = None, path: Path | None = None):
        self.path = path
        self.reported = set()  # the stored values already logged as ones nothing here opens
        self._stamp = None
        if path is None:
            self._use(_parse(keys or [], "OFFICESENTRY_TENANT_KEYS"))
        else:
            self.reread()

    def _use(self, private: list[X25519PrivateKey]) -> None:
        self._keys = [(key_id(_raw(p.public_key())), p) for p in private]

    def reread(self) -> bool:
        """Read the file when it changed since last time. Returns whether it did."""
        if self.path is None:
            return False
        try:
            stat = self.path.stat()
            stamp = (stat.st_mtime_ns, stat.st_ino, stat.st_size)
            if stamp == self._stamp:
                return False
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise TenantKeyError(
                f"Configuration problem: couldn't read the certificate key file {self.path}: {exc.strerror or exc}."
            ) from exc
        except ValueError as exc:
            raise TenantKeyError(f"Configuration problem: {self.path} isn't a certificate key file.") from exc
        keys = stored.get("tenant_keys") if isinstance(stored, dict) else None
        self._use(_parse(keys if isinstance(keys, list) else [], str(self.path)))
        self._stamp = stamp
        return True

    def stored(self) -> list[str]:
        """The private keys as the key file has them, for ``rotate-keys`` to write back beside a new one."""
        return [_encoded(p) for _, p in self._keys]

    @property
    def ids(self) -> list[str]:
        return [i for i, _ in self._keys]

    @property
    def public(self) -> bytes:
        return _raw(self._keys[0][1].public_key())

    def seal(self, plaintext: str, bound_to: str) -> str:
        return seal(self.public, plaintext, bound_to)

    def open(self, value: str, bound_to: str) -> str:
        wanted = sealed_to(value)
        if wanted not in self.ids:
            self.reread()
        private = dict(self._keys).get(wanted)
        if private is None:
            raise TenantKeyError(f"This certificate key is sealed to key {wanted}, which isn't in the key file.")
        try:
            blob = base64.urlsafe_b64decode(value.split(":", 2)[2])
            theirs, nonce, ciphertext = blob[:32], blob[32:44], blob[44:]
            shared = private.exchange(X25519PublicKey.from_public_bytes(theirs))
            secret = _secret(shared, theirs, _raw(private.public_key()))
            return AESGCM(secret).decrypt(nonce, ciphertext, f"{PREFIX}{wanted}:{bound_to}".encode()).decode()
        except (InvalidTag, ValueError, IndexError) as exc:
            raise TenantKeyError(
                "This certificate key doesn't belong to this app connection's certificate, or was changed."
            ) from exc


def as_file(keys: list[str], path: Path | None = None) -> str:
    """The key file's text: ``keys``, and whatever else the file at ``path`` holds (``backup_signing.py``)."""
    try:
        stored = json.loads(path.read_text(encoding="utf-8")) if path else {}
    except (OSError, ValueError):
        stored = {}
    return json.dumps({**(stored if isinstance(stored, dict) else {}), "tenant_keys": keys})


def write_file(path: Path, keys: list[str], exclusive: bool = False) -> None:
    from .config import write_private

    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_private(path, as_file(keys, None if exclusive else path), exclusive=exclusive)
    except FileExistsError:
        raise
    except OSError as exc:
        raise TenantKeyError(
            f"Configuration problem: couldn't write the certificate key file {path}: {exc.strerror or exc}. "
            f"The folder {path.parent} must be writable by the user the worker runs as "
            "(in Docker, the officesentry-tenant-keys volume)."
        ) from exc


def read(cfg) -> TenantKeys | None:
    """The keys this process was given, or None: no setting, or a file that isn't there yet."""
    from .config import tighten

    if cfg.tenant_keys:
        return TenantKeys(cfg.tenant_keys)
    if cfg.tenant_keys_file is None or not cfg.tenant_keys_file.exists():
        return None
    try:
        tighten(cfg.tenant_keys_file)
    except OSError:  # a read-only mount: its mode is whoever mounted it's business
        pass
    return TenantKeys(path=cfg.tenant_keys_file)


# -- In the database -------------------------------------------------------------------------------


def published(conn) -> bytes | None:
    """The worker's public key, or None when it isn't sealing."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (PUBLIC_SETTING,)).fetchone()
    try:
        raw = base64.urlsafe_b64decode(row[0]) if row and row[0] else b""
    except (binascii.Error, ValueError):
        return None
    return raw if len(raw) == 32 else None


def protect(conn, vault, connection_id: int, thumbprint: str, key_pem: str) -> str:
    """A certificate's key as the database keeps it: sealed to the worker, or under the portal's key until (or
    unless) the worker has published one."""
    if (public := published(conn)) is not None:
        return seal(public, key_pem, _bound_to(connection_id, thumbprint))
    return vault.encrypt(key_pem)


def private_key(vault, connection, replacement: bool = False) -> str:
    """The private key an app connection signs in with (or its replacement certificate's). In the worker only:
    the portal's vault has no tenant keys, so there it raises for a sealed one."""
    column, certificate = COLUMNS[1 if replacement else 0]
    value = connection[column]
    if not is_sealed(value):
        return vault.decrypt(value)
    if vault.tenant_keys is None:
        raise TenantKeyError("Only the background worker can open this certificate key.")
    return vault.tenant_keys.open(value, _bound_to(connection["id"], connection[certificate]))


def _stored(conn):
    """Every certificate key stored: (connection row, its key column, its certificate column)."""
    for c in conn.execute("SELECT * FROM app_connections ORDER BY id").fetchall():
        for column, certificate in COLUMNS:
            if c[column]:
                yield c, column, certificate


def counts(conn) -> dict:
    """How the stored certificate keys are kept: how many the portal's key opens, and how many are sealed to each
    key id. For System status, the support package and backup checks; nothing secret."""
    found = {"with_portal": 0, "sealed": {}}
    for c, column, _ in _stored(conn):
        if is_sealed(c[column]):
            name = sealed_to(c[column])
            found["sealed"][name] = found["sealed"].get(name, 0) + 1
        else:
            found["with_portal"] += 1
    return found


def missing(conn, keys: TenantKeys | None) -> list[str]:
    """The key ids that stored certificate keys are sealed to and ``keys`` doesn't have."""
    have = keys.ids if keys else []
    return sorted(k for k in counts(conn)["sealed"] if k not in have)


def backup_note(conn, cfg) -> str | None:
    """What a backup's certificate keys need, for someone restoring or checking it. None when nothing special."""
    if "next_key_enc" not in {r["name"] for r in conn.execute("PRAGMA table_info(app_connections)")}:
        return None  # from a release before replacement certificates, long before sealed keys
    sealed = counts(conn)["sealed"]
    if not sealed:
        return None
    try:
        keys = read(cfg)
    except TenantKeyError as exc:
        return str(exc)
    named = ", ".join(sorted(sealed))
    if keys and not missing(conn, keys):
        return f"Its certificate keys open with this worker's key ({named})."
    return (
        f"Its certificate keys are sealed to the worker's key {named}"
        + (", which isn't the one here" if keys else "")
        + f". The worker needs the {FILE_NAME} from the same time, and won't start without it "
        '(DEPLOY.md, "Where the keys are").'
    )


def reseal(conn, vault) -> int:
    """Publish the worker's public key, and seal every certificate key that isn't sealed to its current one.
    Returns how many changed. Always seals with the key worked out from the worker's own file: the database's
    copy of the public key is something the portal can write.

    One write transaction, with the key file read inside it: ``rotate-keys`` changes the file in one too, so a
    running worker never publishes, or seals to, a key that's being dropped."""
    keys = vault.tenant_keys
    if keys is None:
        return 0
    from . import cloud_backups, outside_services  # they need this module

    keys.reread()
    if (
        published(conn) == keys.public
        and all(is_sealed(c[column]) and sealed_to(c[column]) == keys.ids[0] for c, column, _ in _stored(conn))
        and not cloud_backups.reseal(conn, vault, look=True)
        and not outside_services.reseal(conn, vault, look=True)
    ):
        return 0  # nearly always, so without taking the write lock
    with nullcontext() if conn.in_transaction else transaction(conn):
        changed = _reseal(conn, vault, keys)
        # The cloud storage key and those of connected services, which aren't ones the worker can't start without.
        if [r for r in (cloud_backups.reseal(conn, vault), outside_services.reseal(conn, vault)) if r]:
            _set(conn, WIPE_SETTING, "1")
        return changed


def _reseal(conn, vault, keys: TenantKeys) -> int:
    keys.reread()
    was = published(conn)
    if was != keys.public:
        if was is not None and key_id(was) not in keys.ids:
            log.warning("The published certificate key wasn't this worker's: publishing key %s", keys.ids[0])
        _set(conn, PUBLIC_SETTING, base64.urlsafe_b64encode(keys.public).decode())
    changed = 0
    for c, column, certificate in _stored(conn):
        value = c[column]
        if is_sealed(value) and sealed_to(value) == keys.ids[0]:
            continue
        try:
            plaintext = private_key(vault, c, replacement=column == "next_key_enc")
        except (TenantKeyError, InvalidToken) as exc:
            # One bad value mustn't stop the worker, or keep the others from being sealed. Said once, not every pass.
            if value not in keys.reported:
                keys.reported.add(value)
                why = str(exc) or "Its certificate key can't be opened with secrets.json."
                log.error("App connection %s: %s", c["id"], why)
            continue
        sealed = keys.seal(plaintext, _bound_to(c["id"], c[certificate]))
        # Only if it's still what was read: an admin may have switched or cancelled meanwhile.
        changed += conn.execute(
            f"UPDATE app_connections SET {column} = ? WHERE id = ? AND {column} = ? AND {certificate} = ?",
            (sealed, c["id"], value, c[certificate]),
        ).rowcount
    if changed:
        _set(conn, WIPE_SETTING, "1")
        if conn.execute("SELECT 1 FROM settings WHERE key = ?", (SINCE_SETTING,)).fetchone() is None:
            _set(conn, SINCE_SETTING, utcnow())
        log.info("Sealed %s certificate key(s) to the worker's key %s", changed, keys.ids[0])
    return changed


def _set(conn, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def _wipe(conn) -> None:
    """Take the replaced values out of the write-ahead log too, where SQLite would leave them until it's next
    reused. It can't while another process is reading, so ``WIPE_SETTING`` stays until it has, and every pass
    (once a minute) tries again."""
    if conn.in_transaction or conn.execute("SELECT 1 FROM settings WHERE key = ?", (WIPE_SETTING,)).fetchone() is None:
        return
    usual = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    conn.execute("PRAGMA busy_timeout = 1000")
    try:
        # A row, not an exception, says it couldn't: (busy, pages in the log, pages copied).
        if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0:
            conn.execute("DELETE FROM settings WHERE key = ?", (WIPE_SETTING,))
    except sqlite3.OperationalError:
        log.debug("Couldn't empty the write-ahead log yet", exc_info=True)
    finally:
        conn.execute(f"PRAGMA busy_timeout = {int(usual)}")


@contextmanager
def leaving_no_copy(conn):
    """Certificate keys replaced inside leave no readable copy in the database's own pages (``secure_delete``
    zeroes them), nor, once nothing is reading, in its write-ahead log."""
    before = conn.execute("PRAGMA secure_delete").fetchone()[0]
    conn.execute("PRAGMA secure_delete = ON")
    try:
        yield
        _wipe(conn)
    finally:
        conn.execute(f"PRAGMA secure_delete = {('OFF', 'ON', 'FAST')[int(before)]}")


def seal_everything(conn, vault) -> int:
    """``reseal``, leaving no readable copy of what it replaced."""
    with leaving_no_copy(conn):
        return reseal(conn, vault)


def rotate(conn, vault, cfg) -> int:
    """A new key in the worker's key file, everything sealed to it, and only then the old one dropped. Returns
    how many certificate keys changed."""
    fresh = new_key()
    with leaving_no_copy(conn):
        with transaction(conn):
            # As with secrets.json: both keys on disk until everything is sealed to the new one.
            write_file(cfg.tenant_keys_file, [fresh, *read(cfg).stored()])
            vault.tenant_keys = read(cfg)
            changed = reseal(conn, vault)
        with transaction(conn):  # what the portal stored meanwhile may be sealed to the old one
            reseal(conn, vault)
            if missing(conn, TenantKeys([fresh])):
                raise TenantKeyError(
                    "Some certificate keys are still under the worker's old key, so it was kept. Run this again."
                )
            write_file(cfg.tenant_keys_file, [fresh])
    return changed


def note_portal(conn, cfg) -> None:
    """As the portal starts: note whether it can see the worker's keys (``.env`` goes to both containers, say),
    for System status. Only that it can, never what they are."""
    seen = bool(cfg.tenant_keys or cfg.backup_signing_keys or cfg.backup_opening_keys) or any(
        os.access(path, os.R_OK) for path in (cfg.tenant_keys_file, DOCKER_FILE) if path is not None
    )
    if seen:
        log.warning("The portal has been given the worker's own keys, which it should never have")
        _set(conn, PORTAL_SETTING, "1")
    else:
        conn.execute("DELETE FROM settings WHERE key = ?", (PORTAL_SETTING,))


def portal_sees(conn) -> bool:
    return conn.execute("SELECT 1 FROM settings WHERE key = ?", (PORTAL_SETTING,)).fetchone() is not None


# -- Starting the worker ---------------------------------------------------------------------------

LOST = 'If that file is gone for good, "Lost keys" in DEPLOY.md says how to carry on with a new certificate.'


def open_for_worker(conn, cfg) -> TenantKeys | None:
    """The worker's keys, making the file on its first start. Raises ``TenantKeyError`` when the database holds
    certificate keys sealed to a key this worker doesn't have: nothing could be collected, and making a new
    file would hide that the right one is missing."""
    keys = read(cfg)
    if lost := missing(conn, keys):
        named = ", ".join(lost)
        where = cfg.tenant_keys_file or f"OFFICESENTRY_TENANT_KEYS_FILE (it isn't set, so there's no {FILE_NAME})"
        found = f"which has {', '.join(keys.ids)}" if keys else "which isn't there"
        if keys is None and cfg.tenant_keys_file is None:
            found = "for the worker"
        raise TenantKeyError(
            f"The certificate keys in this database are sealed to key {named}, and the worker can't open them. "
            f"It looked in {where}, {found}. Put back the {FILE_NAME} saved with this database "
            f'(DEPLOY.md, "Where the keys are") and start the worker again. {LOST}'
        )
    if keys is None and cfg.tenant_keys_file is not None:
        try:
            write_file(cfg.tenant_keys_file, [new_key()], exclusive=True)
            log.info("Made the certificate key file %s. Keep a copy apart from the backups.", cfg.tenant_keys_file)
        except FileExistsError:  # another worker command made it a moment ago
            pass
        keys = read(cfg)
    if keys is None:  # not sealing (any more): the portal mustn't seal to a key nobody has
        conn.execute("DELETE FROM settings WHERE key IN (?, ?)", (PUBLIC_SETTING, SINCE_SETTING))
    return keys


def start_again(conn, vault, cfg, by: str = "cli") -> list[str]:
    """After losing the key file: a new one, and a new certificate for each app connection whose key can't be
    opened. Returns those connections' names; their new ``.cer`` files have to be added in Entra before
    anything is collected again."""
    from .certs import generate_certificate
    from .db import audit

    keys = read(cfg)
    if keys is None:
        if cfg.tenant_keys_file is None:
            raise TenantKeyError("OFFICESENTRY_TENANT_KEYS_FILE isn't set, so there's no certificate key file here.")
        write_file(cfg.tenant_keys_file, [new_key()], exclusive=True)
        keys = read(cfg)
    vault.tenant_keys = keys
    names = []
    with leaving_no_copy(conn), transaction(conn):
        for c in conn.execute("SELECT * FROM app_connections ORDER BY id").fetchall():
            if is_sealed(c["next_key_enc"]) and sealed_to(c["next_key_enc"]) not in keys.ids:
                conn.execute(
                    "UPDATE app_connections SET next_cert_pem = NULL, next_key_enc = NULL, next_thumbprint = NULL,"
                    " next_not_after = NULL, next_created_at = NULL, next_checked_at = NULL WHERE id = ?",
                    (c["id"],),
                )
            if not is_sealed(c["key_enc"]) or sealed_to(c["key_enc"]) in keys.ids:
                continue
            cert = generate_certificate(f"Office Sentry - {c['name']}"[:64])
            conn.execute(
                "UPDATE app_connections SET cert_pem = ?, key_enc = ?, thumbprint = ?, not_after = ?,"
                " old_thumbprint = thumbprint, old_not_after = not_after, expiry_warned = NULL WHERE id = ?",
                (
                    cert.cert_pem,
                    keys.seal(cert.key_pem, _bound_to(c["id"], cert.thumbprint)),
                    cert.thumbprint,
                    cert.not_after.strftime(ISO),
                    c["id"],
                ),
            )
            audit(conn, by, "certificate_replaced_lost_key", detail=f"{c['name']}: new {cert.thumbprint}")
            names.append(c["name"])
        conn.execute("DELETE FROM settings WHERE key = ?", (PUBLIC_SETTING,))  # the lost key's
        reseal(conn, vault)
    return names
