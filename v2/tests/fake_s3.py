"""Stand-in S3-compatible storage at the HTTP level: versions, Object Lock in compliance mode, uploads in parts, and
signatures checked with the secret. Its own clock says when a lock is over."""

import io
import re
from datetime import UTC, datetime
from itertools import count
from urllib.parse import parse_qsl, unquote, urlsplit

import requests

from officesentry import s3

ENDPOINT = "https://s3.eu-test-1.storage.example"


class Storage:
    kind, endpoint, region = "s3", ENDPOINT, "eu-test-1"

    def __init__(self, bucket="backups", locks=True, clock=lambda: datetime.now(UTC)):
        self.bucket, self.locks, self.clock = bucket, locks, clock
        self.key_id, self.secret = "KEYID123", "storage-secret"
        self.objects: dict[str, list[dict]] = {}  # by name, newest version first
        self.uploads: dict[str, dict] = {}
        self.ids = count(1)
        self.calls: list[tuple[str, str]] = []
        self.down = False
        self.can_delete = True

    def use(self, monkeypatch):
        monkeypatch.setattr(s3.outbound, "public_address", lambda host, port=443: "203.0.113.10")
        monkeypatch.setattr(s3.outbound, "pinned_session", lambda url, address: (self, {}))
        return self

    def renew(self):
        """A new key instead of the one there was."""
        self.key_id, self.secret = "KEYID456", "new-secret"

    # -- What a person with the storage key, or the provider, sees ----------------------------------------

    def names(self, part=""):
        return sorted(k for k, versions in self.objects.items() if part in k and any(v["data"] for v in versions))

    def everything(self) -> bytes:
        return b"".join(v["data"] or b"" for versions in self.objects.values() for v in versions)

    def put(self, key, data, locked=None):
        version = {"id": f"v{next(self.ids)}", "data": data, "locked": locked, "at": self.clock()}
        self.objects.setdefault(key, []).insert(0, version)
        return version

    # -- The protocol -------------------------------------------------------------------------------------

    def request(self, method, url, headers, auth=None, data=None, timeout=None, allow_redirects=False, stream=False):
        assert allow_redirects is False and timeout and auth is None
        if self.down:
            raise requests.ConnectionError("down")
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        bucket, _, key = unquote(parts.path)[1:].partition("/")
        self.calls.append((method, key))
        if refusal := self._refuses(method, parts, query, headers):
            return _error(403, refusal)
        if bucket != self.bucket:
            return _error(404, "NoSuchBucket")
        return self._answer(method, key, query, headers, data or b"")

    def _refuses(self, method, parts, query, headers):
        if f"Credential={self.key_id}/" not in headers["authorization"]:
            return "InvalidAccessKeyId"
        when = datetime.strptime(headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        ours = s3.Bucket(ENDPOINT, "eu-test-1", self.bucket, self.key_id, self.secret, clock=lambda: when)
        signed = re.search("SignedHeaders=([^,]+)", headers["authorization"])[1].split(";")
        send = {k: headers[k] for k in signed if k not in ("host", "x-amz-date", "x-amz-content-sha256")}
        _, right = ours._signed(method, parts.path, query, send, headers["x-amz-content-sha256"])
        return None if right["authorization"] == headers["authorization"] else "SignatureDoesNotMatch"

    def _version(self, key, query):
        versions = self.objects.get(key, [])
        return next((v for v in versions if v["id"] == query.get("versionId", v["id"])), None)

    def _answer(self, method, key, query, headers, body):
        if "versions" in query:
            return self._list(query)
        if "retention" in query:
            version = self._version(key, query)
            until = datetime.fromisoformat(re.search(rb"<RetainUntilDate>(.*?)<", body)[1].decode())
            if version["locked"] and until < version["locked"]:
                return _error(403, "AccessDenied")
            version["locked"] = until
            return _reply(200)
        if "uploads" in query:
            upload = f"u{next(self.ids)}"
            self.uploads[upload] = {"headers": headers, "parts": {}}
            return _reply(200, f"<R><UploadId>{upload}</UploadId></R>")
        if "partNumber" in query:
            self.uploads[query["uploadId"]]["parts"][int(query["partNumber"])] = body
            return _reply(200, headers={"etag": '"x"'})
        if method == "POST":
            upload = self.uploads.pop(query["uploadId"])
            body, headers, method = b"".join(p for _, p in sorted(upload["parts"].items())), upload["headers"], "PUT"
        elif method == "DELETE" and "uploadId" in query:
            self.uploads.pop(query["uploadId"], None)
            return _reply(204)
        if method == "PUT":
            until = headers.get("x-amz-object-lock-retain-until-date")
            if until and not self.locks:
                return _error(400, "InvalidRequest")
            made = self.put(key, body, datetime.fromisoformat(until) if until else None)
            return _reply(200, "<R/>", {"x-amz-version-id": made["id"]})
        version = self._version(key, query)
        if method == "DELETE":
            if "versionId" not in query:
                self.put(key, None)
                return _reply(204)
            if not self.can_delete or version and version["locked"] and version["locked"] > self.clock():
                return _error(403, "AccessDenied")
            if version:
                self.objects[key].remove(version)
            return _reply(204)
        if version is None or version["data"] is None:
            return _error(404, "NoSuchKey")
        locked = version["locked"]
        about = {
            "x-amz-object-lock-mode": "COMPLIANCE",
            "x-amz-object-lock-retain-until-date": locked and f"{locked:%Y-%m-%dT%H:%M:%SZ}",
        }
        return _reply(200, version["data"] if method == "GET" else b"", about if locked else {})

    def _list(self, query):
        found = [(k, v) for k in sorted(self.objects) if k.startswith(query["prefix"]) for v in self.objects[k]]
        start = 0
        if "key-marker" in query:
            after, version = query["key-marker"], query.get("version-id-marker")
            if version:
                start = [(k, v["id"]) for k, v in found].index((after, version)) + 1
            else:
                start = sum(k <= after for k, _ in found)
        page, more = found[start : start + 100], len(found) > start + 100
        rows = "".join(
            f"<{'Version' if v['data'] is not None else 'DeleteMarker'}><Key>{k}</Key><VersionId>{v['id']}</VersionId>"
            f"<Size>{len(v['data'] or b'')}</Size><LastModified>{v['at']:%Y-%m-%dT%H:%M:%SZ}</LastModified>"
            f"</{'Version' if v['data'] is not None else 'DeleteMarker'}>"
            for k, v in page
        )
        last_key, last = page[-1] if page else ("", {"id": ""})
        end = f"<NextKeyMarker>{last_key}</NextKeyMarker><NextVersionIdMarker>{last['id']}</NextVersionIdMarker>"
        text = f"<L><IsTruncated>{'true' if more else 'false'}</IsTruncated>{end if more else ''}{rows}</L>"
        return _reply(200, text)


def _reply(status, body=b"", headers=None):
    reply = requests.Response()
    reply.status_code = status
    reply.raw = io.BytesIO(body.encode() if isinstance(body, str) else body)
    reply.headers.update(headers or {})
    return reply


def _error(status, code):
    return _reply(status, f"<Error><Code>{code}</Code></Error>")
