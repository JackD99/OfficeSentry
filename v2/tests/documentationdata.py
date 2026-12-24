"""Hudu and IT Glue at the HTTP level, as their API documentation describes them. Neither has been tried for real:
docs/hudu-and-it-glue.md lists what the documentation leaves open."""

from __future__ import annotations

import itertools
import json
import re
from urllib.parse import parse_qs, urlsplit

import responses

HUDU = "https://docs.msp.example"
ITGLUE = "https://api.eu.itglue.com"
KEY = "DocKey-7Hq2pLx9"
ANY = (responses.GET, responses.POST, responses.PUT, responses.PATCH, responses.DELETE)


class _Service:
    """What both have: companies, record types and records kept in memory, and every request seen."""

    key = ""
    base = ""

    def __init__(self, *companies: tuple[int, str]):
        self.companies = dict(companies)
        self.types: list[dict] = []
        self.records: dict[int, dict] = {}
        self.asked: list[tuple[str, str]] = []  # (method, path) of every request
        self.sent: list[dict] = []  # the body of every write
        self.answers: list = []  # answers to give in place of the next ones: (status, body, headers) or an exception
        self.ids = itertools.count(501)

    def start(self) -> _Service:
        for method in ANY:
            responses.add_callback(method, re.compile(re.escape(self.base) + r"/.*"), callback=self._answer)
        return self

    def _answer(self, request):
        url = urlsplit(request.url)
        self.asked.append((request.method, url.path))
        assert request.headers["x-api-key"] == KEY
        if self.answers:
            given = self.answers.pop(0)
            if callable(given):
                given = given(request)
            if isinstance(given, Exception):
                raise given
            if given is not None:
                status, body, headers = given
                return status, headers, body if isinstance(body, str) else json.dumps(body)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        body = json.loads(request.body) if request.body else None
        if body is not None:
            self.sent.append(body)
        status, answer = self.handle(request.method, url.path, query, body)
        return status, {}, json.dumps(answer)

    def handle(self, method, path, query, body):
        raise NotImplementedError

    def lose_sight_of(self, company: int) -> dict[int, dict]:
        """The key can't see one company any more: every answer is as if it weren't there. Returns its records, which
        still are."""
        del self.companies[company]
        where = "company_id" if self.key == "hudu" else "organization-id"
        hidden = {i: r for i, r in self.records.items() if r[where] == company}
        self.records = {i: r for i, r in self.records.items() if i not in hidden}
        return hidden

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [a for a in self.asked if a[0] != "GET"]


class FakeHudu(_Service):
    base = HUDU

    def add_type(self, name: str, fields) -> dict:
        """``fields``: (label, field_type)."""
        kind = {"id": next(self.ids), "name": name}
        kind["fields"] = [{"id": next(self.ids), "label": label, "field_type": t} for label, t in fields]
        self.types.append(kind)
        return kind

    def shown(self, r: dict) -> dict:
        kind = next(t for t in self.types if t["id"] == r["asset_layout_id"])
        fields = [
            {"id": f["id"], "label": f["label"], "value": r["values"].get(f["label"]), "position": i}
            for i, f in enumerate(kind["fields"])
        ]
        kept = {k: r[k] for k in ("id", "company_id", "asset_layout_id", "name", "archived")}
        return kept | {"url": f"{HUDU}/a/{r['id']}", "fields": fields}

    def _take(self, r: dict, asset: dict) -> None:
        """Hudu's own client sends each custom field under its label in lower case, with underscores."""
        kind = next(t for t in self.types if t["id"] == r["asset_layout_id"])
        labels = {f["label"].lower().replace(" ", "_"): f["label"] for f in kind["fields"]}
        r["name"] = asset.get("name", r["name"])
        for given in asset.get("custom_fields", []):
            for key, value in given.items():
                if key in labels:  # anything else is ignored without an error
                    r["values"][labels[key]] = value

    def handle(self, method, path, query, body):
        path = path.removeprefix("/api/v1")
        page, size = int(query.get("page", 1)), int(query.get("page_size", 25))
        if method == "GET" and path == "/companies":
            rows = [{"id": i, "name": n, "archived": False} for i, n in self.companies.items()]
            return 200, {"companies": rows[(page - 1) * size : page * size]}
        if method == "GET" and (m := re.fullmatch(r"/companies/(\d+)", path)):
            name = self.companies.get(int(m[1]))
            return (200, {"company": {"id": int(m[1]), "name": name}}) if name else (404, {"error": "Not found"})
        if method == "GET" and path == "/asset_layouts":
            return 200, {"asset_layouts": [t for t in self.types if query.get("name") in (None, t["name"])]}
        if method == "POST" and path == "/asset_layouts":
            layout = body["asset_layout"]
            made = self.add_type(layout["name"], [(f["label"], f["field_type"]) for f in layout["fields"]])
            return 200, {"asset_layout": made}
        if method == "GET" and path == "/assets":
            rows = [
                self.shown(r)
                for r in self.records.values()
                if query.get("id") in (None, str(r["id"]))
                and query.get("company_id") in (None, str(r["company_id"]))
                and query.get("asset_layout_id") in (None, str(r["asset_layout_id"]))
                and r["archived"] == (query.get("archived") == "true")
            ]
            return 200, {"assets": rows[(page - 1) * size : page * size]}
        if method == "POST" and (m := re.fullmatch(r"/companies/(\d+)/assets", path)):
            asset = body["asset"]
            r = {"id": next(self.ids), "company_id": int(m[1]), "asset_layout_id": asset["asset_layout_id"]}
            r |= {"name": "", "archived": False, "values": {}}
            self._take(r, asset)
            self.records[r["id"]] = r
            return 200, {"asset": self.shown(r)}
        if method == "PUT" and (m := re.fullmatch(r"/companies/(\d+)/assets/(\d+)", path)):
            r = self.records.get(int(m[2]))
            if r is None or r["company_id"] != int(m[1]):
                return 404, {"error": "Not found"}
            self._take(r, body["asset"])
            return 200, {"asset": self.shown(r)}
        raise AssertionError(f"{method} {path} isn't in Hudu's API as Office Sentry uses it")


class FakeITGlue(_Service):
    base = ITGLUE

    def add_type(self, name: str, fields) -> dict:
        """``fields``: (name, kind)."""
        kind = {"id": next(self.ids), "name": name, "fields": []}
        for label, t in fields:
            key = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
            kind["fields"].append({"id": next(self.ids), "name": label, "kind": t, "key": key})
        self.types.append(kind)
        return kind

    def shown(self, r: dict) -> dict:
        about = {k: v for k, v in r.items() if k != "id"}
        about["resource-url"] = f"https://msp.eu.itglue.com/{r['organization-id']}/assets/records/{r['id']}"
        return {"id": str(r["id"]), "type": "flexible-assets", "attributes": about}

    def handle(self, method, path, query, body):
        page, size = int(query.get("page[number]", 1)), int(query.get("page[size]", 50))
        if method == "GET" and path == "/organizations":
            rows = [
                {"id": str(i), "type": "organizations", "attributes": {"name": n}} for i, n in self.companies.items()
            ]
            return 200, {"data": rows[(page - 1) * size : page * size]}
        if method == "GET" and (m := re.fullmatch(r"/organizations/(\d+)", path)):
            name = self.companies.get(int(m[1]))
            gone = 404, {"errors": [{"title": "Not found", "status": "404"}]}
            return (200, {"data": {"id": m[1], "attributes": {"name": name}}}) if name else gone
        if method == "GET" and path == "/flexible_asset_types":
            found = [t for t in self.types if query.get("filter[name]") in (None, t["name"])]
            return 200, {"data": [{"id": str(t["id"]), "attributes": {"name": t["name"]}} for t in found]}
        if method == "GET" and (m := re.fullmatch(r"/flexible_asset_types/(\d+)", path)):
            t = next(t for t in self.types if t["id"] == int(m[1]))
            fields = [
                {
                    "id": str(f["id"]),
                    "type": "flexible-asset-fields",
                    "attributes": {"name": f["name"], "kind": f["kind"], "name-key": f["key"]},
                }
                for f in t["fields"]
            ]
            return 200, {"data": {"id": m[1], "attributes": {"name": t["name"]}}, "included": fields}
        if method == "POST" and path == "/flexible_asset_types":
            about = body["data"]["attributes"]
            fields = [f["attributes"] for f in body["data"]["relationships"]["flexible-asset-fields"]["data"]]
            made = self.add_type(about["name"], [(f["name"], f["kind"]) for f in fields])
            return 201, {"data": {"id": str(made["id"]), "attributes": {"name": made["name"]}}}
        if method == "GET" and path == "/flexible_assets":
            rows = [
                self.shown(r)
                for r in self.records.values()
                if query.get("filter[organization-id]") in (None, str(r["organization-id"]))
                and query["filter[flexible-asset-type-id]"] == str(r["flexible-asset-type-id"])
            ]
            return 200, {"data": rows[(page - 1) * size : page * size]}
        if m := re.fullmatch(r"/flexible_assets/(\d+)", path):
            r = self.records.get(int(m[1]))
            if r is None:
                return 404, {"errors": [{"title": "Not found", "status": "404"}]}
            if method == "PATCH":
                given = body["data"]["attributes"]
                if "traits" in given:
                    r["traits"] = dict(given["traits"])  # any trait that isn't given is deleted
            if method in ("GET", "PATCH"):
                return 200, {"data": self.shown(r)}
        if method == "POST" and path == "/flexible_assets":
            about = body["data"]["attributes"]
            r = {"id": next(self.ids), "archived": False, "traits": dict(about["traits"])}
            r |= {k: int(about[k]) for k in ("organization-id", "flexible-asset-type-id")}
            self.records[r["id"]] = r
            return 201, {"data": self.shown(r)}
        raise AssertionError(f"{method} {path} isn't in IT Glue's API as Office Sentry uses it")
