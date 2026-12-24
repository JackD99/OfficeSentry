"""Azure Blob Storage, for the cloud copies of the backups and of the activity log, beside the S3 kind (``s3.py``).

It answers as ``s3.Bucket`` does, so nothing that uses one knows the difference. What S3 calls a bucket with Object
Lock is here a container with *version-level immutability*: each version of a file can be locked until a date, and a
locked one can only be locked for longer, whoever asks.

**The key is a SAS token** for the one container, not the storage account's own key, which opens everything else in
the account too. A token is refused if it reaches further than the container, can't do what's needed, or ends soon
(``token_problem``). It says itself when it ends, and that's kept beside it in the clear, as the key ID (``key_id``), so
that people can be told in time (``ends``).
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qsl, quote

import requests
from requests.utils import requote_uri

from . import plainfile, s3
from .s3 import StorageError, Version
from .schedule import iso

API = "2023-11-03"  # the first with everything used here is 2023-05-03 (startFrom)
ADDRESS = re.compile(
    r"https://([a-z0-9]{3,24})\.(?:blob\.core\.(?:windows\.net|usgovcloudapi\.net|chinacloudapi\.cn)"
    r"|z[0-9]{1,2}\.blob\.storage\.azure\.net)"
)
CONTAINER = re.compile(r"(?=.{3,63}\Z)[a-z0-9]+(?:-[a-z0-9]+)*")
# What a token has to allow, by its letter (https://learn.microsoft.com/rest/api/storageservices/create-service-sas).
READ = {"r": "Read", "l": "List"}
ALL = READ | {"w": "Write", "d": "Delete", "x": "Delete version", "i": "Immutable storage"}
SHORTEST = timedelta(days=30)  # what a new one has to last
LATER = timedelta(days=30)  # how long before one ends people are told

_LOCKS = "The container needs version-level immutability, which is turned on when it's made."
REFUSED = {
    "AuthenticationFailed": "The storage refused the SAS token. Check the container's name. The token may also have "
    "ended, or the account's key was changed: then make a new one.",
    "AuthorizationPermissionMismatch": f"The SAS token isn't allowed to do that. It needs {', '.join(ALL.values())}.",
    "AuthorizationFailure": "The storage account's firewall doesn't let this server in. It's under Networking.",
    "KeyBasedAuthenticationNotPermitted": "The storage account doesn't take SAS tokens. Turn on Allow storage account "
    "key access, under Configuration.",
    "ContainerNotFound": "There's no container with that name in this storage account.",
    "ContainerBeingDeleted": "The container is being deleted.",
    "BlobArchived": "Somebody moved this file to the Archive tier, where it can't be read. Change its tier to Hot in "
    "the Azure portal. That can take 15 hours.",
    "BlobBeingRehydrated": "This file is on its way back from the Archive tier. That can take 15 hours.",
    "BlobImmutableDueToPolicy": "The file is locked.",
    "AccountIsDisabled": "The storage account is turned off.",
}
# The same refusals as the S3 kind gives, for ``cloud_backups.check``.
SAME = {"AuthenticationFailed": "SignatureDoesNotMatch", "ContainerNotFound": "NoSuchBucket"}


# -- The SAS token ------------------------------------------------------------------------------------------------


def token(typed: str) -> str:
    """The token in what somebody pasted: the token itself, or the whole address Azure shows beside it."""
    return typed.strip().rpartition("?")[2]


def _said(sas: str) -> dict:
    return dict(parse_qsl(sas, keep_blank_values=True))


def _end(sas: str) -> datetime | None:
    try:
        end = datetime.fromisoformat(_said(sas).get("se", ""))
    except ValueError:
        return None
    return end if end.tzinfo else end.replace(tzinfo=UTC)


def token_problem(sas: str, now: datetime, reading: bool = False) -> str | None:
    """Why ``sas`` isn't a token to use, or None. ``reading``: it's only to get copies back with, this once."""
    said = _said(sas)
    if not re.fullmatch(r"[!-~]{20,500}", sas) or not said.get("sig"):
        return "That isn't a SAS token. It has sig= in it. The storage account's own key can't be used."
    if said.get("sr") != "c":
        return "That SAS token isn't for a container. Make one for this container alone, on the container's own page."
    if "si" not in said:  # what a stored access policy says isn't in the token
        needed = READ if reading else ALL
        if missing := [name for letter, name in needed.items() if letter not in said.get("sp", "")]:
            return (
                f"The SAS token doesn't allow {', '.join(missing)}. Make one that allows {', '.join(needed.values())}."
            )
        if (end := _end(sas)) is None:
            return "The SAS token doesn't say when it ends. Make a new one."
        if end <= now:
            return "That SAS token has ended. Make a new one."
        if not reading and end < now + SHORTEST:
            why = " One signed with a user delegation key can't last over a week: sign it with an account key."
            return f"That SAS token ends too soon. Make one that lasts a year or more.{why if 'skoid' in said else ''}"
    return None


def key_id(sas: str) -> str:
    """What's kept in the clear about a token: which one it is, and the day it ends when it says so. Its first letters
    are of a slow hash, and open nothing."""
    end, which = _end(sas), hashlib.scrypt(sas.encode(), salt=b"officesentry SAS token", n=2**14, r=8, p=1, dklen=4)
    return which.hex() + (f"-ends-{end.astimezone(UTC):%Y-%m-%d}" if end else "")


def ends(key: str) -> datetime | None:
    """When the token with this ``key_id`` ends, to the day. None for one that didn't say, and for any other key."""
    m = re.fullmatch(r"[0-9a-f]{8}-ends-([0-9]{4}-[0-9]{2}-[0-9]{2})", key or "")
    try:
        return datetime.fromisoformat(m[1]).replace(tzinfo=UTC) if m else None
    except ValueError:
        return None


# -- The storage ----------------------------------------------------------------------------------------------------


class Container(s3.Bucket):
    REFUSED = REFUSED

    def __init__(self, endpoint: str, container: str, sas: str, clock=None):
        super().__init__(endpoint, "", container, "", sas, clock)
        if not ADDRESS.fullmatch(self.endpoint) or not CONTAINER.fullmatch(container):
            raise StorageError("That isn't a container in Azure Blob Storage.")

    def _signed(self, method: str, path: str, query: dict, headers: dict, sha256: str) -> tuple[str, dict]:
        search = "&".join(f"{quote(k, safe='-_.~')}={quote(str(v), safe='-_.~')}" for k, v in query.items())
        return f"{self.endpoint}{path}" + (f"?{search}" if search else ""), headers | {"x-ms-version": API}

    def _token(self, going: requests.PreparedRequest) -> requests.PreparedRequest:
        """The token goes in the address, only as the request leaves, so the address everything else sees has none. It's
        only ever sent over https."""
        going.url += ("&" if "?" in going.url else "?") + requote_uri(self._secret)
        return going

    @classmethod
    def _refusal(cls, reply) -> StorageError:
        said = reply.headers.get("x-ms-error-code")  # an answer to HEAD has no more than this
        code = re.sub(r"[^A-Za-z0-9]", "", said)[:60] if said else super()._refusal(reply).code
        words = cls.REFUSED.get(code) or (
            "The storage is busy or broken just now. It's tried again with the next backup."
            if reply.status_code >= 500 or reply.status_code == 429
            else f"The storage said no ({code or reply.status_code})."
        )
        return StorageError(words, SAME.get(code, code), reply.status_code)

    @staticmethod
    def _of(version: str) -> dict:
        return {"versionid": version} if version else {}

    @staticmethod
    def _lock(until: datetime) -> dict:
        when = format_datetime(until.astimezone(UTC).replace(microsecond=0), usegmt=True)
        return {"x-ms-immutability-policy-until-date": when, "x-ms-immutability-policy-mode": "Locked"}

    def _is_locked(self, key: str, version: str, until: datetime) -> bool:
        said = self._send("HEAD", key, self._of(version)).headers
        date = _when(said.get("x-ms-immutability-policy-until-date", ""))
        locked = said.get("x-ms-immutability-policy-mode", "").lower() == "locked"
        return locked and date is not None and date >= until.replace(microsecond=0) - timedelta(minutes=1)

    def _put(self, key: str, source: Path | bytes, locked_until: datetime | None, sha256: str | None) -> str:
        try:
            return self._stored(key, source, self._lock(locked_until) if locked_until else {}, sha256)
        except StorageError as exc:
            if locked_until and exc.status in (400, 409) and exc.code not in self.REFUSED:
                raise StorageError(
                    f"The storage wouldn't lock the file ({exc.code or exc.status}). {_LOCKS}", exc.code, exc.status
                ) from exc
            raise

    def _stored(self, key: str, source: Path | bytes, lock: dict, sha256: str | None) -> str:
        whole = {"x-ms-blob-type": "BlockBlob", "content-type": "application/octet-stream", **lock}
        if isinstance(source, bytes):
            return self._send("PUT", key, headers=whole, body=source).headers.get("x-ms-version-id", "")
        with open(source, "rb", opener=plainfile.plain) as f:
            hashed = hashlib.sha256(body := f.read(s3.PART))
            hashed.update(rest := f.read(s3.PART))
            if not rest:
                _same(hashed, sha256)
                return self._send("PUT", key, headers=whole, body=body).headers.get("x-ms-version-id", "")
            # Blocks nobody puts together are forgotten by the storage after a week, so there's nothing to clean up.
            upload, blocks = secrets.token_hex(8), []
            while body:
                blocks.append(base64.b64encode(f"{upload}-{len(blocks):06d}".encode()).decode())
                self._send("PUT", key, {"comp": "block", "blockid": blocks[-1]}, body=body)
                body, rest = rest, f.read(s3.PART)
                hashed.update(rest)
            _same(hashed, sha256)
        named = "".join(f"<Uncommitted>{b}</Uncommitted>" for b in blocks)
        listed = f'<?xml version="1.0" encoding="utf-8"?><BlockList>{named}</BlockList>'.encode()
        headers = {"x-ms-blob-content-type": "application/octet-stream", **lock}
        return self._send("PUT", key, {"comp": "blocklist"}, headers, listed).headers.get("x-ms-version-id", "")

    def versions(self, prefix: str, pages: int = s3.MOST_PAGES, after: str = "") -> Iterator[Version]:
        """As the S3 kind's, but oldest first for each name. When a version was stored is its ID, which nobody can
        change afterwards; the date Azure shows for a file can be moved."""
        query = {"restype": "container", "comp": "list", "include": "versions", "maxresults": 1000, "prefix": prefix}
        if after:
            query["startFrom"] = after  # that name itself too
        for _ in range(pages):
            root = s3._parse(self._send("GET", "", query).body)
            for blob in _within(root, "Blobs"):
                name, about = s3._text(blob, "Name"), {s3._name(e): e.text or "" for e in _within(blob, "Properties")}
                if s3._name(blob) != "Blob" or name <= after:
                    continue
                version, size = s3._text(blob, "VersionId"), about.get("Content-Length", "")
                stored = _stamp(version) or _when(about.get("Last-Modified", ""))
                yield Version(
                    name,
                    version,
                    int(size) if re.fullmatch("[0-9]{1,18}", size) else 0,
                    iso(stored) if stored else "",
                )
            marker = s3._text(root, "NextMarker")
            if not marker:
                return
            if marker == query.get("marker"):
                raise StorageError("The storage says there are more files, and doesn't list them. Try again later.")
            query["marker"] = marker
        raise s3.TooMany(
            "There are too many files in the container to look through. Delete what isn't Office Sentry's."
        )

    def extend(self, key: str, version: str, locked_until: datetime) -> None:
        self._send("PUT", key, {"comp": "immutabilityPolicies", **self._of(version)}, self._lock(locked_until))

    def delete(self, key: str, version: str) -> None:
        """Delete one version. The newest one of a file can't be deleted by its ID: it has to be made an old one first,
        by deleting "the file", which leaves every version there."""
        try:
            self._send("DELETE", key, self._of(version))
        except StorageError as exc:
            if exc.code == "BlobNotFound":
                return
            if not version or exc.code != "OperationNotAllowedOnRootBlob":
                raise
            self._send("DELETE", key)
            self._send("DELETE", key, self._of(version))


def _same(hashed, sha256: str | None) -> None:
    if sha256 and hashed.hexdigest() != sha256:
        raise StorageError("The file to send was changed on this server, so it wasn't stored.")


def _within(e, name: str) -> list:
    return next((list(c) for c in e if s3._name(c) == name), [])


def _when(text: str) -> datetime | None:
    """A date as HTTP writes it."""
    try:
        found = parsedate_to_datetime(text)
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _stamp(version: str) -> datetime | None:
    """When a version was made: its ID is that time."""
    try:
        found = datetime.fromisoformat(version)
    except ValueError:
        return None
    return found if found.tzinfo else None
