"""Stand-in Azure Blob Storage at the HTTP level, by Microsoft's documentation of its REST API: a container with
version-level immutability, files sent in blocks, and a SAS token with its letters and its end checked. It keeps its
files as ``fake_s3.Storage`` does, so a test can look at either. Where the two differ:

* a version's ID is the time it was made, and versions are listed oldest first,
* the newest version can't be deleted by its ID, and deleting "the file" makes it an old one,
* what isn't there is an error when it's deleted, and a refusal to HEAD is only in the headers."""

from datetime import UTC, datetime
from email.utils import format_datetime, parsedate_to_datetime
from itertools import count
from urllib.parse import parse_qsl, unquote, urlsplit

import requests

from officesentry import azure_blob
from tests import fake_s3

ENDPOINT = "https://msptest.blob.core.windows.net"
LETTERS = "rwdxli"


def sas(letters=LETTERS, ends="2028-12-31", sig="c2lnbmF0dXJl%2Bstorage-secret%3D", **changes):
    said = {"se": ends, "sp": letters, "spr": "https", "sv": "2024-11-04", "sr": "c"} | changes
    return "&".join([*(f"{k}={v}" for k, v in said.items() if v), f"sig={sig}"])


class Storage(fake_s3.Storage):
    kind, endpoint, region = "azure", ENDPOINT, "msptest"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.secret = sas()
        self.ids = count(1)
        self.current = {}  # by name, the ID of the version that is "the file"

    @property
    def key_id(self):
        return azure_blob.key_id(self.secret)

    @key_id.setter
    def key_id(self, value):  # it's worked out from the token
        pass

    def renew(self):
        self.secret = sas(sig="YW5vdGhlcg%3D%3D")

    def put(self, key, data, locked=None):
        version = {"id": f"{self.clock():%Y-%m-%dT%H:%M:%S}.{next(self.ids):07}Z", "data": data, "locked": locked}
        self.objects.setdefault(key, []).insert(0, version | {"at": self.clock()})
        self.current[key] = version["id"] if data is not None else None
        if data is None:  # only hidden: there's no version for that
            self.objects[key].pop(0)
        return self.objects[key][0]

    def request(self, method, url, headers, auth=None, data=None, timeout=None, allow_redirects=False, stream=False):
        assert allow_redirects is False and timeout and headers["x-ms-version"] >= "2023-05-03"
        if self.down:
            raise requests.ConnectionError("down")
        assert "sig=" not in url
        parts = urlsplit(requests.Request(method, url, auth=auth).prepare().url)  # as it goes out
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        container, _, key = unquote(parts.path)[1:].partition("/")
        self.calls.append((method, key))
        said = dict(parse_qsl(self.secret))
        right = container == self.bucket  # a token is signed for one container, whatever is there
        if (
            not right
            or any(query.pop(k, None) != v for k, v in said.items())
            or f"{self.clock():%Y-%m-%d}" >= said["se"]
        ):
            return _error(method, 403, "AuthenticationFailed")
        if not self._may(method, query, said["sp"]):
            return _error(method, 403, "AuthorizationPermissionMismatch")
        return self._answer(method, key, query, headers, data or b"")

    @staticmethod
    def _may(method, query, letters):
        if query.get("comp") == "list":
            return "l" in letters
        if query.get("comp") == "immutabilityPolicies":
            return "i" in letters
        return {"PUT": "w", "DELETE": "x" if "versionid" in query else "d"}.get(method, "r") in letters

    def _answer(self, method, key, query, headers, body):
        comp, until = query.get("comp"), headers.get("x-ms-immutability-policy-until-date")
        until = parsedate_to_datetime(until) if until else None
        if comp == "list":
            return self._list(query)
        if comp == "block":
            self.uploads.setdefault(key, {})[query["blockid"]] = body
            return _reply(201)
        if until and headers["x-ms-immutability-policy-mode"] != "Locked":
            raise AssertionError("anybody could take that lock off")
        if method == "PUT" and until and not self.locks:
            return _error(method, 409, "FeatureNotEnabled")
        if comp == "blocklist":
            names = [part.partition("<")[0] for part in body.decode().split("<Uncommitted>")[1:]]
            sent = self.uploads.pop(key)
            body = b"".join(sent[n] for n in names)
        elif method == "PUT" and comp is None:
            assert headers["x-ms-blob-type"] == "BlockBlob"
        if method == "PUT" and comp != "immutabilityPolicies":
            return _reply(201, headers={"x-ms-version-id": self.put(key, body, until)["id"]})
        wanted = query.get("versionid") or self.current.get(key)
        version = next((v for v in self.objects.get(key, []) if v["id"] == wanted), None)
        if version is None:
            return _error(method, 404, "BlobNotFound")
        if comp == "immutabilityPolicies":
            if version["locked"] and until < version["locked"]:
                return _error(method, 409, "BlobImmutableDueToPolicy")
            version["locked"] = until
            return _reply(200)
        if method == "DELETE":
            return self._delete(key, version, "versionid" in query)
        about = {}
        if version["locked"]:
            about["x-ms-immutability-policy-until-date"] = format_datetime(version["locked"], usegmt=True)
            about["x-ms-immutability-policy-mode"] = "locked"
        return _reply(200, version["data"] if method == "GET" else b"", about)

    def _delete(self, key, version, by_id):
        if by_id and version["id"] == self.current.get(key):
            return _error("DELETE", 403, "OperationNotAllowedOnRootBlob")
        if not self.can_delete or version["locked"] and version["locked"] > self.clock():
            return _error("DELETE", 409, "BlobImmutableDueToPolicy")
        if by_id:
            self.objects[key].remove(version)
        else:
            self.current[key] = None
        return _reply(202)

    def _list(self, query):
        assert query["include"] == "versions" and query["restype"] == "container"
        found = [
            (k, v)
            for k in sorted(self.objects)
            if k.startswith(query["prefix"]) and k >= query.get("startFrom", "")
            for v in reversed(self.objects[k])
        ]
        start = int(query.get("marker", 0))
        page, more = found[start : start + 100], len(found) > start + 100
        rows = "".join(
            f"<Blob><Name>{k}</Name><VersionId>{v['id']}</VersionId><Properties><Last-Modified>"
            f"{format_datetime(datetime.now(UTC), usegmt=True)}</Last-Modified>"  # it can be moved, so isn't gone by
            f"<Content-Length>{len(v['data'])}</Content-Length></Properties></Blob>"
            for k, v in page
        )
        marker = f"<NextMarker>{start + 100}</NextMarker>" if more else "<NextMarker />"
        text = f'\ufeff<?xml version="1.0" encoding="utf-8"?><EnumerationResults><Blobs>{rows}</Blobs>{marker}'
        return _reply(200, text + "</EnumerationResults>")


_reply = fake_s3._reply


def _error(method, status, code):
    text = f"<Error><Code>{code}</Code><Message>{sas()}</Message></Error>"
    return _reply(status, "" if method == "HEAD" else text, {"x-ms-error-code": code})
