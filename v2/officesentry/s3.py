"""A small client for S3-compatible storage, for cloud copies of the backups (``cloud_backups.py``).

Backblaze B2, Wasabi, AWS S3 and Hetzner all speak the parts used here: storing an object that nobody can delete
or change until a date (Object Lock, in compliance mode), listing every version of what's in a folder, reading
one version, moving its date later, and deleting it once that date has passed. Requests are signed with AWS
Signature Version 4. Only https, and only to a public address, checked once and then connected to (``outbound``).

**Versions matter.** In a bucket with Object Lock a delete without a version only hides the object, and storing
one again under the same name puts a newer version in front of it. Both work with a stolen key, and neither
harms the version underneath, so everything here names or lists versions, never just "the object".

Azure Blob Storage is the other kind of storage (``azure_blob.py``), with a ``Bucket`` of its own that does the same.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests

from . import outbound, plainfile
from .times import ISO

PART = 64 * 2**20  # bigger files go up in parts this size, so a dropped connection repeats one part
TRIES = 3
TIMEOUT = (10, 120)
MOST_PAGES = 10_000  # of a list, each of a thousand versions: far more is said, rather than read for ever
ANSWER = 16 * 2**20  # what's read of an answer that isn't a file: a thousand versions with the longest names fit
EMPTY = hashlib.sha256(b"").hexdigest()
BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")


class StorageError(Exception):
    """The storage refused something or couldn't be reached, in words for people. ``code`` is its own word for it."""

    def __init__(self, message: str, code: str = "", status: int = 0):
        super().__init__(message)
        self.code, self.status = code, status


class TooMany(StorageError):
    """There are more files than anyone looks through."""


class NotLocked(StorageError):
    """The storage took a file and didn't lock it. It's there, as ``version``."""

    def __init__(self, version: str):
        super().__init__("The storage took the file but didn't lock it.", "NotLocked")
        self.version = version


@dataclass(frozen=True)
class Version:
    key: str
    id: str
    size: int
    modified: str


@dataclass(frozen=True)
class Answer:
    headers: Mapping[str, str]
    body: bytes


# What the storage's own error codes mean, and what to do.
REFUSED = {
    "InvalidAccessKeyId": "The storage doesn't know that key ID. Check it, or make a new key.",
    "SignatureDoesNotMatch": "The storage refused the secret key. Enter it again, or make a new key.",
    "AccessDenied": "The key isn't allowed to do that. It needs to list, read, write and delete files in this bucket, "
    "and to read and set their retention.",
    "NoSuchBucket": "There's no bucket with that name at this address.",
    "PermanentRedirect": "That bucket is in another region: use the address its provider shows for it.",
    "AuthorizationHeaderMalformed": "The region is wrong for that bucket. Check it on the provider's page.",
    "RequestTimeTooSkewed": "This server's clock is wrong, so the storage refused it. Set the clock (NTP), then try "
    "again.",
    "InvalidRequest": "The storage refused the request. If the bucket was made without Object Lock, it can't lock "
    "files.",
    "QuotaExceeded": "The storage account is full or over its limit.",
}


def endpoint_problem(endpoint: str) -> str | None:
    """Why ``endpoint`` isn't an address to store backups at, or None."""
    try:
        parts = urlsplit(endpoint)
        port = parts.port
    except ValueError:
        return "That isn't a web address."
    if parts.scheme != "https":
        return "Use an address that starts with https://."
    # It's what people are asked to recognise in an alert, so nothing in it is anything they can't see.
    plain = re.fullmatch(r"https://[A-Za-z0-9.\-\[\]:]+/?", endpoint)
    if (
        not plain
        or not parts.hostname
        or parts.username
        or parts.query
        or parts.fragment
        or parts.path not in ("", "/")
    ):
        return "Use only the server's address, such as https://s3.eu-central-003.backblazeb2.com."
    return None if port in (None, 443) or port > 1023 else "That port isn't one storage uses."


class Bucket:
    REFUSED = REFUSED
    _token = None  # what adds the key to a request about to go, where it isn't in what ``_signed`` returns

    def __init__(self, endpoint: str, region: str, bucket: str, key_id: str, secret: str, clock=None):
        if problem := endpoint_problem(endpoint):
            raise StorageError(problem)
        if not BUCKET.fullmatch(bucket):
            raise StorageError("That isn't a bucket name.")
        self.endpoint, self.region, self.bucket = endpoint.rstrip("/"), region, bucket
        self.key_id, self._secret = key_id, secret
        self.clock = clock or (lambda: datetime.now(UTC))
        self._http = None

    # -- One request ---------------------------------------------------------------------------------------

    def _session(self) -> tuple[requests.Session, dict]:
        if self._http is None:
            url = urlsplit(self.endpoint)
            try:
                address = outbound.public_address(url.hostname, url.port or 443)
            except outbound.LookupFailed as exc:
                raise StorageError(f"{url.hostname} couldn't be found. Check the address.") from exc
            except outbound.NotPublic as exc:
                raise StorageError(f"{exc}, and backups only go to storage on the internet.") from exc
            self._http = outbound.pinned_session(self.endpoint, address)
        return self._http

    def _signed(self, method: str, path: str, query: dict, headers: dict, sha256: str) -> tuple[str, dict]:
        now = self.clock().astimezone(UTC)
        stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
        host = urlsplit(self.endpoint).netloc
        send = {k.lower(): str(v).strip() for k, v in headers.items()}
        send |= {"host": host, "x-amz-date": stamp, "x-amz-content-sha256": sha256}
        names = ";".join(sorted(send))
        search = "&".join(f"{quote(k, safe='-_.~')}={quote(str(v), safe='-_.~')}" for k, v in sorted(query.items()))
        canonical = "\n".join(
            [method, path, search, *(f"{k}:{send[k]}" for k in sorted(send)), "", names, sha256],
        )
        scope = f"{day}/{self.region}/s3/aws4_request"
        text = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
        key = f"AWS4{self._secret}".encode()
        for part in (day, self.region, "s3", "aws4_request"):
            key = hmac.new(key, part.encode(), hashlib.sha256).digest()
        signature = hmac.new(key, text.encode(), hashlib.sha256).hexdigest()
        send["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.key_id}/{scope}, SignedHeaders={names}, Signature={signature}"
        )
        return f"{self.endpoint}{path}" + (f"?{search}" if search else ""), send

    def _send(self, method: str, key: str = "", query=None, headers=None, body: bytes = b"") -> Answer:
        """One request, and its answer, of which no more than ``ANSWER`` is read."""
        with self._open(method, key, query, headers, body) as reply:
            return Answer(reply.headers, _limited(reply, ANSWER))

    def _open(self, method: str, key: str = "", query=None, headers=None, body: bytes = b"") -> requests.Response:
        """One request, tried again if that can help. Its answer is still to be read."""
        path = "/" + quote(self.bucket, safe="-_.~") + ("/" + quote(key, safe="/-_.~") if key else "")
        headers = dict(headers or {})
        if body:
            headers["content-md5"] = base64.b64encode(hashlib.md5(body, usedforsecurity=False).digest()).decode()
        sha256 = hashlib.sha256(body).hexdigest() if body else EMPTY
        problem = None
        for _ in range(TRIES):
            http, extra = self._session()
            url, send = self._signed(method, path, query or {}, headers, sha256)
            try:
                reply = http.request(
                    method,
                    url,
                    headers={**send, **extra},
                    auth=self._token,
                    data=body or None,
                    timeout=TIMEOUT,
                    allow_redirects=False,
                    stream=True,
                )
            except requests.RequestException as exc:
                problem = StorageError(f"Couldn't reach the storage ({type(exc).__name__}).")
                self._http = None
                continue
            if reply.status_code < 300:
                return reply
            with reply:
                problem = self._refusal(reply)
            if reply.status_code < 500 and reply.status_code != 429:
                break
        raise problem

    @classmethod
    def _refusal(cls, reply) -> StorageError:
        code = ""
        try:
            code = _text(_parse(_limited(reply, 65536)), "Code")
        except StorageError:
            pass
        code = re.sub(r"[^A-Za-z0-9.]", "", code)[:60]
        words = cls.REFUSED.get(code) or (
            "The storage is busy or broken just now. It's tried again with the next backup."
            if reply.status_code >= 500 or reply.status_code == 429
            else f"The storage said no ({code or reply.status_code})."
        )
        return StorageError(words, code, reply.status_code)

    @staticmethod
    def _of(version: str) -> dict:
        """What names one version of a file in a request, or the newest for ""."""
        return {"versionId": version} if version else {}

    # -- Files ---------------------------------------------------------------------------------------------

    def put(
        self, key: str, source: Path | bytes, locked_until: datetime | None = None, sha256: str | None = None
    ) -> str:
        """Store ``source`` under ``key``, which nobody can then delete or change before ``locked_until``. Returns
        the id of this version ("" from storage that keeps none). The lock is looked up afterwards, not assumed:
        without one it raises ``NotLocked``, and the file is there.
        With ``sha256``, a file that turns out to be another one isn't stored."""
        version = self._put(key, source, locked_until, sha256)
        if locked_until and not self._is_locked(key, version, locked_until):
            try:
                self.extend(key, version, locked_until)  # storage that ignores the lock on a file sent in parts
            except StorageError as exc:
                if not 400 <= exc.status < 500:  # it's only busy, or can't be reached
                    raise
            if not self._is_locked(key, version, locked_until):
                raise NotLocked(version)
        return version

    def _is_locked(self, key: str, version: str, until: datetime) -> bool:
        reply = self._send("HEAD", key, self._of(version))
        mode = reply.headers.get("x-amz-object-lock-mode", "")
        try:
            date = datetime.fromisoformat(reply.headers.get("x-amz-object-lock-retain-until-date", ""))
        except ValueError:
            return False
        return mode == "COMPLIANCE" and date >= until.replace(microsecond=0) - timedelta(minutes=1)

    def _put(self, key: str, source: Path | bytes, locked_until: datetime | None, sha256: str | None) -> str:
        headers = {"content-type": "application/octet-stream"}
        if locked_until:
            headers["x-amz-object-lock-mode"] = "COMPLIANCE"
            headers["x-amz-object-lock-retain-until-date"] = _iso(locked_until)
        if isinstance(source, bytes):
            return self._send("PUT", key, headers=headers, body=source).headers.get("x-amz-version-id", "")
        with open(source, "rb", opener=plainfile.plain) as f:
            hashed = hashlib.sha256(first := f.read(PART))
            hashed.update(rest := f.read(PART))
            if not rest:
                if sha256 and hashed.hexdigest() != sha256:
                    raise StorageError("The file to send was changed on this server, so it wasn't stored.")
                return self._send("PUT", key, headers=headers, body=first).headers.get("x-amz-version-id", "")
            upload = _text(_parse(self._send("POST", key, {"uploads": ""}, headers).body), "UploadId")
            try:
                tags, number, body = [], 1, first
                while body:
                    reply = self._send("PUT", key, {"partNumber": number, "uploadId": upload}, body=body)
                    tags.append((number, reply.headers.get("etag", "")))
                    number, body, rest = number + 1, rest, f.read(PART)
                    hashed.update(rest)
                if sha256 and hashed.hexdigest() != sha256:
                    raise StorageError("The file to send was changed on this server, so it wasn't stored.")
                done = "".join(
                    f"<Part><PartNumber>{n}</PartNumber><ETag>{_escape(tag)}</ETag></Part>" for n, tag in tags
                )
                whole = f"<CompleteMultipartUpload>{done}</CompleteMultipartUpload>".encode()
                reply = self._send("POST", key, {"uploadId": upload}, body=whole)
                # S3 can answer 200 and only then fail, with the error where the result would be.
                if _name(_parse(reply.body)) == "Error":
                    raise StorageError("The storage couldn't put the parts of the file together. Try again later.")
            except BaseException:
                try:  # so half a file doesn't go on costing money
                    self._send("DELETE", key, {"uploadId": upload})
                except StorageError:
                    pass
                raise
            return reply.headers.get("x-amz-version-id", "")

    def read(self, key: str, version: str = "", limit: int = 2**20) -> bytes:
        """A small file, whole. One bigger than ``limit`` isn't what it should be, so it's refused."""
        with self._open("GET", key, self._of(version)) as reply:
            return _limited(reply, limit, key)

    def fetch(self, key: str, version: str, dest: Path, size: int) -> str:
        """Save a file as ``dest``, 0600. Returns its SHA-256. Stops at ``size`` bytes."""
        plainfile.create(dest)
        hashed, count = hashlib.sha256(), 0
        try:
            with (
                self._open("GET", key, self._of(version)) as reply,
                open(dest, "r+b", opener=plainfile.plain) as f,
            ):
                for block in reply.iter_content(2**20):
                    count += len(block)
                    if count > size:
                        raise StorageError(f"{key} in the storage is bigger than it should be.")
                    hashed.update(block)
                    f.write(block)
        except requests.RequestException as exc:
            raise StorageError(f"The download stopped part way: {type(exc).__name__}. Try again.") from exc
        return hashed.hexdigest()

    def versions(self, prefix: str, pages: int = MOST_PAGES, after: str = "") -> Iterator[Version]:
        """Every version of every file under ``prefix``, hidden ones too, newest first for each name. It's read as
        it's used, since anyone with the storage key can make the list long. One that has no end, or is longer than
        ``pages`` answers, is an error (``TooMany``). With ``after``, only names that come after it."""
        marks = {"key-marker": after} if after else {}
        for _ in range(pages):
            root = _parse(self._send("GET", "", {"versions": "", "prefix": prefix, **marks}).body)
            for e in root:
                if _name(e) == "Version":
                    size, version = _text(e, "Size"), _text(e, "VersionId")
                    yield Version(
                        _text(e, "Key"),
                        "" if version == "null" else version,
                        int(size) if re.fullmatch("[0-9]{1,18}", size) else 0,
                        _text(e, "LastModified"),
                    )
            if _text(root, "IsTruncated") != "true":
                return
            before, marks = marks, {"key-marker": _text(root, "NextKeyMarker")}
            if after := _text(root, "NextVersionIdMarker"):
                marks["version-id-marker"] = after
            if marks == before or not marks["key-marker"]:
                raise StorageError("The storage says there are more files, and doesn't list them. Try again later.")
        raise TooMany("There are too many files in the bucket to look through. Delete what isn't Office Sentry's.")

    def extend(self, key: str, version: str, locked_until: datetime) -> None:
        """Move the date a locked version can be deleted later. (Storage refuses to move it earlier.)"""
        body = f"<Retention><Mode>COMPLIANCE</Mode><RetainUntilDate>{_iso(locked_until)}</RetainUntilDate></Retention>"
        self._send("PUT", key, {"retention": "", "versionId": version}, body=body.encode())

    def delete(self, key: str, version: str) -> None:
        self._send("DELETE", key, self._of(version))


def _limited(reply: requests.Response, limit: int, what: str = "An answer") -> bytes:
    """What an answer holds. One bigger than ``limit`` isn't what it should be, so no more of it is read."""
    body = bytearray()
    try:
        for block in reply.iter_content(65536):
            body += block
            if len(body) > limit:
                raise StorageError(f"{what} from the storage is bigger than it should be.")
    except requests.RequestException as exc:
        raise StorageError(f"The storage stopped answering part way ({type(exc).__name__}).") from exc
    return bytes(body)


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).strftime(ISO)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _parse(content: bytes) -> ET.Element:
    """XML from the storage, which nothing here trusts: no document type, so no entities to expand."""
    try:
        text = content.decode()
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            raise ValueError("a document type")
        return ET.fromstring(text)  # noqa: S314 (checked above)
    except (ET.ParseError, ValueError) as exc:
        raise StorageError("The storage's answer couldn't be read. Is that the right address?") from exc


def _name(e: ET.Element) -> str:
    return e.tag.rsplit("}", 1)[-1]


def _text(e: ET.Element, name: str) -> str:
    return next((c.text or "" for c in e if _name(c) == name), "")
