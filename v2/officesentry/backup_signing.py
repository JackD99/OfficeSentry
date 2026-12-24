"""Signatures on database backups, so a copy the worker made can be told from one somebody else left there.

The portal writes the same data folder as the worker, so a file's name and time in ``/data/backups`` prove
nothing: whoever got into the portal could leave a copy of their own there, with a name from next week. So
beside each copy the worker makes is a small ``<copy>.sig``: the copy's name, when it was made, its size, its
SHA-256 and what's in it, signed (Ed25519) with a key only the worker has. The name and time are inside the
signature too, so a genuine old copy can't be passed off as last night's by renaming it.

* **The key** is an entry of its own (``backup_signing``) in the worker's ``tenant-keys.json``, made the first
  time it's needed, or ``OFFICESENTRY_BACKUP_SIGNING_KEY`` where keys come from the environment (several,
  separated by commas: the first signs, every one checks).
* **Changing it** (``rotate-keys --new`` in the worker) keeps the old key's public half in the same file, which
  is all it takes to go on checking copies signed with it. ``rotate-keys --new --distrust-old-backups`` drops
  those too, for when the old key may have been stolen.
* **Without a key** (Windows without Docker, or a worker that was never given a key file) copies aren't signed.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from . import backups, plainfile

log = logging.getLogger(__name__)

SUFFIX = backups.SIGNATURE
ENTRY = "backup_signing"  # in tenant-keys.json: {"keys": [private keys], "old": [public halves of dropped ones]}
# What a signature is for, which is signed with it, so one can't be used as another's.
COPY, RECORD, HISTORY, CLOUD, LOG = "backup", "record of backups", "activity history", "cloud copy", "activity log"
# The only names a backup made by the ``backup`` command or the worker ever has: never a path.
NAME = re.compile(r"officesentry-[0-9]{8}-[0-9]{6}\.db(?:\.gz)?")


class SigningKeyError(ValueError):
    """A signing key that can't be read or saved, in words for people."""


def _public(private: Ed25519PrivateKey) -> bytes:
    return private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _text(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode()


def _raw(text) -> bytes:
    raw = base64.urlsafe_b64decode(text)
    if len(raw) != 32:
        raise ValueError("a key is 32 bytes")
    return raw


def new_key() -> str:
    return _text(
        Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
        )
    )


def key_id(public: bytes) -> str:
    return hashlib.sha256(public).hexdigest()[:12]


class Checker:
    """The public halves of signing keys: enough to tell what they signed, and not to sign anything."""

    def __init__(self, publics: list[str], also: Checker | None = None):
        try:
            self._accepted = {key_id(p): Ed25519PublicKey.from_public_bytes(p) for p in map(_raw, publics)}
        except (binascii.Error, ValueError, TypeError) as exc:
            raise SigningKeyError("Configuration problem: the backup signing key isn't a valid key.") from exc
        if also:
            self._accepted |= also._accepted

    def accepts(self, ident: str) -> bool:
        return ident in self._accepted

    def read(self, text: str, what: str = COPY) -> dict | None:
        """What ``Signer.sign`` was given, or None when it isn't something an accepted key signed as ``what``."""
        try:
            facts = json.loads(text)
            signature = base64.urlsafe_b64decode(facts.pop("signature"))
            self._accepted[facts["key"]].verify(signature, _bytes(facts, what))
        except (InvalidSignature, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return None
        return facts


class Signer(Checker):
    """The worker's signing key, and every key whose signatures it still accepts."""

    def __init__(self, keys: list[str], old: list[str] = ()):
        try:
            private = [Ed25519PrivateKey.from_private_bytes(_raw(k)) for k in keys]
        except (binascii.Error, ValueError, TypeError) as exc:
            raise SigningKeyError("Configuration problem: the backup signing key isn't a valid key.") from exc
        if not private:
            raise SigningKeyError("Configuration problem: there's no backup signing key.")
        super().__init__([*(_text(_public(p)) for p in private), *old])
        self._sign = private[0]

    @property
    def id(self) -> str:
        return key_id(_public(self._sign))

    @property
    def public(self) -> str:
        """What checks its signatures: for the admin to keep, so a new server can check copies with no key file."""
        return _text(_public(self._sign))

    def sign(self, facts: dict, what: str = COPY) -> str:
        """``facts`` as signed text, for a ``.sig`` file or the worker's record: ``what`` says which."""
        facts = {**facts, "key": self.id}
        return json.dumps({**facts, "signature": _text(self._sign.sign(_bytes(facts, what)))}, indent=2)


def _bytes(facts: dict, what: str) -> bytes:
    return f"officesentry {what} 1\n".encode() + json.dumps(facts, sort_keys=True, separators=(",", ":")).encode()


# -- The key file ------------------------------------------------------------------------------------


def entry_of(path: Path, name: str = ENTRY) -> dict:
    """One of the worker's entries in its key file besides ``tenant_keys``, {} when it isn't there."""
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    entry = stored.get(name) if isinstance(stored, dict) else None
    return entry if isinstance(entry, dict) else {}


def signer(cfg) -> Signer | None:
    """The signing key this process was given, or None. The portal never has one."""
    if cfg.backup_signing_keys:
        return Signer(cfg.backup_signing_keys)
    if cfg.tenant_keys_file is None:
        return None
    entry = entry_of(cfg.tenant_keys_file)
    return Signer(entry["keys"], entry.get("old") or []) if entry.get("keys") else None


def ensure(cfg) -> Signer | None:
    """``signer``, making the key the first time. None when this process has no key file to keep it in, or can't
    write to it (a read-only mount). Call it inside a write transaction, so two processes don't both make one."""
    if (found := signer(cfg)) or cfg.tenant_keys_file is None or not cfg.tenant_keys_file.exists():
        return found
    try:
        save_entry(cfg.tenant_keys_file, {"keys": [new_key()], "old": []})
    except OSError as exc:
        log.warning("Backups aren't signed: the key can't be saved in %s (%s)", cfg.tenant_keys_file, exc)
        return None
    log.info("Made a key for signing backups in %s. Save that file again.", cfg.tenant_keys_file)
    return signer(cfg)


def rotate(cfg, distrust_old: bool = False) -> bool:
    """A new signing key in the worker's key file. The old one's public half stays, so the copies it signed can
    still be checked, unless ``distrust_old``. Returns whether there was a key to change."""
    if cfg.backup_signing_keys or signer(cfg) is None:
        return False
    entry = entry_of(cfg.tenant_keys_file)
    old = [_text(_public(Ed25519PrivateKey.from_private_bytes(_raw(k)))) for k in entry["keys"]]
    save_entry(
        cfg.tenant_keys_file,
        {"keys": [new_key()], "old": [] if distrust_old else list(dict.fromkeys([*old, *(entry.get("old") or [])]))},
    )
    return True


def save_entry(path: Path, entry: dict, name: str = ENTRY) -> None:
    stored = json.loads(path.read_text(encoding="utf-8"))
    plainfile.replace(path, json.dumps({**stored, name: entry}))


# -- A copy and its signature --------------------------------------------------------------------------


def beside(copy: Path) -> Path:
    return copy.with_name(copy.name + SUFFIX)


def claims(copy: Path, keys: Signer | None) -> dict | None:
    """What the signature beside ``copy`` says about it, when an accepted key signed it for a file of that name.
    The file itself isn't read: ``matches`` compares it."""
    if keys is None:
        return None
    try:
        path = beside(copy)
        if path.lstat().st_size > 64 * 1024:
            return None
        facts = keys.read(plainfile.read(path))
    except (OSError, ValueError):
        return None
    return facts if facts and facts.get("name") == copy.name and _made(facts) else None


def _made(facts: dict) -> bool:
    try:
        return bool(datetime.fromisoformat(facts["made_at"].replace("Z", "+00:00")))
    except (KeyError, ValueError, AttributeError):
        return False


def matches(copy: Path, facts: dict) -> bool:
    """Whether ``copy`` is, byte for byte, the file ``facts`` were signed for."""
    try:
        return copy.lstat().st_size == facts.get("bytes") and backups.digest(copy) == facts.get("sha256")
    except OSError:
        return False
