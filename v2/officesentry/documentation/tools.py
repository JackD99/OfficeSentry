"""Hudu and IT Glue, as Office Sentry uses them: their companies, its own record type and its own records.

Written from IT Glue's API reference (api.itglue.com/developer) and Hudu's own client library, which is generated from
Hudu's API description, both read in December 2026, and never yet tried on a real account of either
(docs/hudu-and-it-glue.md lists what that leaves open).

Every request goes through an ``outside_services.Connection``: only the calls on the tool's ``CALLS`` list, with only
the fields named beside each. Nothing on either list deletes anything or touches a password.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from html import unescape
from urllib.parse import urlsplit

from ..outside_services import Call, Connection, ServiceError
from ..text import one_line
from .content import FIELDS, KEPT_BY, TYPE_NAME

PAGE = 100
PAGES = 100  # of companies, at most
# Hudu is said to allow 300 requests a minute and IT Glue 3,000 in five, for everything the MSP has connected.
PAUSE = 0.25
ITGLUE_REGIONS = {
    "us": ("United States", "https://api.itglue.com"),
    "eu": ("Europe", "https://api.eu.itglue.com"),
    "au": ("Australia", "https://api.au.itglue.com"),
}


class ToolError(ServiceError):
    """Why the tool couldn't be reached or refused, in words for people. Never holds the key.

    ``everyone``: it would go the same way for every client (the key was refused, the tool is down), so the rest wait
    too. ``wait``: seconds it asked us to stay away."""

    def __init__(self, message: str, retry=False, unsure=False, *, everyone=True, wait: int = 0, brief: str = ""):
        super().__init__(message, retry, unsure, brief)
        self.everyone, self.wait = everyone, wait


@dataclass(frozen=True)
class RecordType:
    """Office Sentry's record type there. ``names``: each content field's own name in the tool."""

    id: str
    names: dict[str, str]


@dataclass(frozen=True)
class Found:
    """A record as the tool gives it back."""

    id: str
    type_id: str
    company_id: str
    name: str
    archived: bool
    url: str
    values: dict[str, str]  # by content field key, every one of ours
    others: tuple[tuple[str, str], ...]  # fields that aren't ours and hold something: (name, value)

    @property
    def fingerprint(self) -> str:
        """Changes when anybody changes what it says."""
        said = [self.name, sorted(self.values.items()), sorted(self.others)]
        return hashlib.sha256(json.dumps(said).encode()).hexdigest()

    @property
    def wording(self) -> str:
        return wording(self.name, self.values)


def _words(value: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", value)).split())


def wording(name: str, values: dict[str, str]) -> str:
    """The same for a record as it was sent and as it reads back, however the tool tidied its HTML. It says whether a
    write that was cut off went through, so only the words count."""
    said = [_words(name), sorted((k, _words(v)) for k, v in values.items() if _words(v))]
    return hashlib.sha256(json.dumps(said).encode()).hexdigest()


def _inside(at: str, names) -> tuple[str, ...]:
    """The names of a body's fields, inside another."""
    return tuple(f"{at}.{name}" for name in names)


def _id(value) -> str:
    """An ID as text, whether the tool sends it as a number or a string. Only digits: it goes in a path."""
    text = str(value if value is not None else "")
    if not re.fullmatch(r"[0-9]{1,18}", text):
        raise ToolError("The answer had a record without a usable ID.", everyone=False)
    return text


def _link(url, address: str, within: str) -> str:
    """The record's own page, if the tool gave one on a host of its own (``within``, or one under it)."""
    text = str(url or "")
    if text.startswith("/") and not text.startswith("//"):
        text = address + text
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    host = parts.hostname or ""
    ours = parts.scheme == "https" and not parts.username and (host == within or host.endswith(f".{within}"))
    return text if ours and len(text) <= 1000 else ""


class Tool:
    key = ""
    label = ""
    company = ""  # what it calls a client: "company", "organisation"
    companies_word = ""
    type_word = ""  # what it calls a record type
    CALLS: tuple[Call, ...] = ()

    def __init__(self, to: Connection, key: str):
        self.address, self._to, self._key = to.address, to, key
        self._last = 0.0

    def __repr__(self) -> str:  # never the key
        return f"<{type(self).__name__} {self.address}>"

    def _call(self, method: str, path: str, *, params: dict | None = None, body: dict | None = None) -> dict | None:
        """One request. Returns the JSON answer, or None for something that isn't there (404)."""
        if (soon := self._last + PAUSE - time.monotonic()) > 0:
            time.sleep(soon)
        self._last = time.monotonic()
        got = self._to.call(method, path, headers={"x-api-key": self._key, **self.HEADERS}, params=params, body=body)
        code, writes = got.status, method != "GET"
        if code == 404:
            return None
        if code in (401, 403):
            raise ToolError(
                f"{self.label} refused the API key (HTTP {code}). Check it's still active, what it may do, "
                "and whether it only works from certain IP addresses."
            )
        if code == 429:
            after = str(got.headers.get("retry-after", ""))
            wait = min(int(after), 3600) if after.isdecimal() else 300
            raise ToolError(f"{self.label} asked us to slow down (HTTP 429).", retry=True, wait=wait)
        if code >= 500:
            raise ToolError(f"{self.label} had a problem (HTTP {code}).", retry=True, unsure=writes)
        if code >= 400:
            brief = f"{self.label} answered HTTP {code}"
            raise ToolError(f"{brief}{_reasons(got.data)}", everyone=False, brief=f"{brief}.")
        if not isinstance(got.data, dict):
            raise ToolError(f"{self.label}'s answer wasn't what its API documentation says.", unsure=writes)
        return got.data

    HEADERS: dict[str, str] = {}

    # -- What each tool does --------------------------------------------------------

    def companies(self) -> list[tuple[str, str]]:
        """Every active company there: (ID, name)."""
        raise NotImplementedError

    def company_name(self, company_id: str) -> str | None:
        raise NotImplementedError

    def record_type(self) -> RecordType | None:
        """Office Sentry's record type, by name. Raises ToolError when one with that name isn't as it made it."""
        raise NotImplementedError

    def record(self, kind: RecordType, company_id: str, record_id: str) -> Found | None:
        raise NotImplementedError

    def records(self, kind: RecordType, company_id: str) -> list[Found]:
        """Every record of our type in one company."""
        raise NotImplementedError

    def make_type(self) -> None:
        """Make Office Sentry's record type. Only when an admin asks, and only when there's none by that name."""
        raise NotImplementedError

    def create(self, kind: RecordType, company_id: str, name: str, values: dict[str, str]) -> str:
        """Make a record, and return its ID."""
        raise NotImplementedError

    def update(self, kind: RecordType, company_id: str, record_id: str, name: str, values: dict[str, str]) -> None:
        """Write every field of one of our records. The caller has just read it, and checked it's ours."""
        raise NotImplementedError

    def _gone(self) -> ToolError:
        return ToolError(f"{self.label} says there's nothing there to write to (HTTP 404).", retry=True, everyone=False)

    @staticmethod
    def name_of(field: str) -> str:
        """What the tool calls one of our fields in its answers."""
        return field

    def _wrong_type(self, wrong: list[str]) -> ToolError:
        return ToolError(
            f"{self.label} already has {self.type_word} called “{TYPE_NAME}”, but not as Office Sentry makes it "
            f"({', '.join(wrong[:4])}). Rename it in {self.label}, then make a new one here.",
            everyone=False,
        )


def _reasons(data) -> str:
    """The tool's own reasons for refusing, shortened: JSON:API's errors (IT Glue) or a message (Hudu)."""
    said = []
    if isinstance(data, dict):
        errors = data.get("errors")
        for e in errors if isinstance(errors, list) else [data.get("error"), data.get("message")]:
            said.append(str(e.get("detail") or e.get("title") or "") if isinstance(e, dict) else str(e or ""))
    text = one_line("; ".join(t for t in said if t))
    return f": {text[:200]}{'…' if len(text) > 200 else ''}" if text else "."


def _checked_type(tool: Tool, type_id, fields: list[tuple[str, str, str]], rich: str, plain: str) -> RecordType:
    """The type, once each of our fields is there and of the kind we made. ``fields``: (name, its name in answers,
    kind). Fields somebody added are fine; what's in them is watched on each record."""
    by_name = {name: (key, kind) for name, key, kind in fields}
    wrong = []
    for f in FIELDS:
        if f.name not in by_name:
            wrong.append(f"no field “{f.name}”")
        elif by_name[f.name][1].lower() != (rich if f.rich else plain).lower():
            wrong.append(f"“{f.name}” is another kind of field")
        elif by_name[f.name][0] != tool.name_of(f.name):
            wrong.append(f"“{f.name}” is “{by_name[f.name][0]}” in answers")
    if wrong:
        raise tool._wrong_type(wrong)
    return RecordType(_id(type_id), {f.key: by_name[f.name][0] for f in FIELDS})


def _said(value) -> str:
    """A field's value as text. Anything but text or a number is kept as JSON, so a change in it still shows."""
    if value is None or value is False:
        return ""
    return value if isinstance(value, str) else json.dumps(value, sort_keys=True)


def _dicts(value) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


class Hudu(Tool):
    key, label = "hudu", "Hudu"
    company, companies_word, type_word = "company", "companies", "an asset layout"
    # What its own client library sends each field as: the label in lower case with underscores, though the API's
    # description says the label itself. What came back is checked after every write (work.py), so a wrong guess shows.
    SENT_AS = {f.key: f.name.lower().replace(" ", "_") for f in FIELDS}
    _ASSET = (
        *_inside("asset", ("asset_layout_id", "name")),
        *_inside("asset.custom_fields", SENT_AS.values()),
    )
    _LAYOUT = (
        *_inside("asset_layout", ("name", "icon", "color", "icon_color", "include_passwords", "include_photos")),
        *_inside("asset_layout", ("include_comments", "include_files")),
        *_inside("asset_layout.fields", ("label", "field_type", "position", "required", "show_in_list", "hint")),
    )
    CALLS = (
        Call("GET", "api/v1/companies", params=("page", "page_size")),
        Call("GET", "api/v1/companies/#"),
        Call("GET", "api/v1/asset_layouts", params=("name",)),
        Call("GET", "api/v1/assets", params=("id", "company_id", "asset_layout_id", "archived", "page_size")),
        Call("POST", "api/v1/asset_layouts", _LAYOUT),
        Call("POST", "api/v1/companies/#/assets", _ASSET),
        Call("PUT", "api/v1/companies/#/assets/#", _ASSET),
    )
    RICH, PLAIN = "RichText", "Text"

    def companies(self) -> list[tuple[str, str]]:
        found: dict[str, str] = {}
        for page in range(1, PAGES + 1):
            data = self._call("GET", "api/v1/companies", params={"page": page, "page_size": PAGE}) or {}
            rows = _dicts(data.get("companies"))
            before = len(found)
            for r in rows:
                if not r.get("archived"):
                    found[_id(r.get("id"))] = str(r.get("name") or f"Company {r['id']}")[:300]
            if not rows or (len(found) == before and page > 1):
                break
        return list(found.items())

    def company_name(self, company_id: str) -> str | None:
        data = self._call("GET", f"api/v1/companies/{_id(company_id)}")
        row = (data or {}).get("company") or data
        return None if not row or row.get("archived") else str(row.get("name") or f"Company {company_id}")

    def record_type(self) -> RecordType | None:
        data = self._call("GET", "api/v1/asset_layouts", params={"name": TYPE_NAME}) or {}
        same = [r for r in _dicts(data.get("asset_layouts")) if r.get("name") == TYPE_NAME]
        if not same:
            return None
        fields = [
            (str(f.get("label")), str(f.get("label")), str(f.get("field_type"))) for f in _dicts(same[0].get("fields"))
        ]
        return _checked_type(self, same[0].get("id"), fields, self.RICH, self.PLAIN)

    def _found(self, kind: RecordType, row: dict) -> Found:
        ours = {name: key for key, name in kind.names.items()}
        values, others = dict.fromkeys(kind.names, ""), []
        for f in _dicts(row.get("fields")):
            name, value = str(f.get("label")), _said(f.get("value"))
            if name in ours:
                values[ours[name]] = value
            elif value:
                others.append((name, value))
        return Found(
            _id(row.get("id")),
            _id(row.get("asset_layout_id")),
            _id(row.get("company_id")),
            str(row.get("name") or ""),
            bool(row.get("archived")),
            _link(row.get("url"), self.address, urlsplit(self.address).hostname),
            values,
            tuple(others),
        )

    def _assets(self, kind: RecordType, **params) -> list[Found]:
        data = self._call("GET", "api/v1/assets", params={"asset_layout_id": kind.id, "page_size": PAGE, **params})
        return [self._found(kind, r) for r in _dicts((data or {}).get("assets"))]

    def record(self, kind: RecordType, company_id: str, record_id: str) -> Found | None:
        # By its ID alone: one that was moved to another company is found there, and said so. Archived ones are only
        # listed when asked for.
        for archived in ({}, {"archived": "true"}):
            found = [r for r in self._assets(kind, id=_id(record_id), **archived) if r.id == str(record_id)]
            if found:
                return found[0]
        return None

    def records(self, kind: RecordType, company_id: str) -> list[Found]:
        return [r for r in self._assets(kind, company_id=_id(company_id)) if r.company_id == str(company_id)]

    def make_type(self) -> None:
        fields = [
            {
                "label": f.name,
                "field_type": self.RICH if f.rich else self.PLAIN,
                "position": i,
                "required": False,
                "show_in_list": f.listed,
                "hint": f.hint,
            }
            for i, f in enumerate(FIELDS, 1)
        ]
        look = {"icon": "fas fa-cloud", "color": "#1f5f8b", "icon_color": "#ffffff"}
        no = dict.fromkeys(("include_passwords", "include_photos", "include_comments", "include_files"), False)
        body = {"asset_layout": {"name": TYPE_NAME, **look, **no, "fields": fields}}
        if self._call("POST", "api/v1/asset_layouts", body=body) is None:
            raise self._gone()

    def _write(self, method: str, path: str, kind: RecordType, name: str, values: dict[str, str]) -> dict:
        fields = [{self.SENT_AS[f.key]: values.get(f.key, "")} for f in FIELDS]
        body = {"asset": {"asset_layout_id": int(kind.id), "name": name, "custom_fields": fields}}
        answer = self._call(method, path, body=body)
        if answer is None:
            raise self._gone()
        return answer

    def create(self, kind: RecordType, company_id: str, name: str, values: dict[str, str]) -> str:
        answer = self._write("POST", f"api/v1/companies/{_id(company_id)}/assets", kind, name, values)
        made = answer.get("asset")
        return _id((made if isinstance(made, dict) else answer).get("id"))

    def update(self, kind: RecordType, company_id: str, record_id: str, name: str, values: dict[str, str]) -> None:
        self._write("PUT", f"api/v1/companies/{_id(company_id)}/assets/{_id(record_id)}", kind, name, values)


class ITGlue(Tool):
    key, label = "itglue", "IT Glue"
    company, companies_word, type_word = "organisation", "organisations", "a flexible asset type"
    TITLE = "Name"  # the field IT Glue names a record by
    HEADERS = {"Accept": "application/vnd.api+json", "Content-Type": "application/vnd.api+json"}
    # The name it gives each field, by the examples in its documentation.
    SENT_AS = {"name": "name", **{f.key: f.name.lower().replace(" ", "-") for f in FIELDS}}
    _TRAITS = ("data.type", *_inside("data.attributes.traits", SENT_AS.values()))
    _FIELD = "data.relationships.flexible-asset-fields.data"
    _TYPE = (
        "data.type",
        *_inside("data.attributes", ("name", "description", "icon", "show-in-menu")),
        f"{_FIELD}.type",
        *_inside(f"{_FIELD}.attributes", ("order", "name", "kind", "hint", "required", "use-for-title")),
        f"{_FIELD}.attributes.show-in-list",
    )
    CALLS = (
        Call("GET", "organizations", params=("page[size]", "page[number]", "sort")),
        Call("GET", "organizations/#"),
        Call("GET", "flexible_asset_types", params=("filter[name]", "page[size]")),
        Call("GET", "flexible_asset_types/#", params=("include",)),
        Call(
            "GET",
            "flexible_assets",
            params=("filter[flexible-asset-type-id]", "filter[organization-id]", "page[size]"),
        ),
        Call("GET", "flexible_assets/#"),
        Call("POST", "flexible_asset_types", _TYPE),
        Call(
            "POST",
            "flexible_assets",
            (*_inside("data.attributes", ("organization-id", "flexible-asset-type-id")), *_TRAITS),
        ),
        Call("PATCH", "flexible_assets/#", _TRAITS),
    )
    RICH, PLAIN = "Textbox", "Text"

    @staticmethod
    def name_of(field: str) -> str:
        return field.lower().replace(" ", "-")

    def _rows(self, path: str, **params) -> list[dict]:
        data = self._call("GET", path, params=params) or {}
        rows = data.get("data")
        return _dicts(rows if isinstance(rows, list) else [rows])

    def companies(self) -> list[tuple[str, str]]:
        found: dict[str, str] = {}
        for page in range(1, PAGES + 1):
            rows = self._rows("organizations", **{"page[size]": PAGE, "page[number]": page, "sort": "name"})
            before = len(found)
            for r in rows:
                about = r.get("attributes") or {}
                found[_id(r.get("id"))] = str(about.get("name") or f"Organisation {r['id']}")[:300]
            if not rows or len(found) == before:
                break
        return list(found.items())

    def company_name(self, company_id: str) -> str | None:
        rows = self._rows(f"organizations/{_id(company_id)}")
        if not rows:
            return None
        return str((rows[0].get("attributes") or {}).get("name") or f"Organisation {company_id}")

    def record_type(self) -> RecordType | None:
        rows = self._rows("flexible_asset_types", **{"filter[name]": TYPE_NAME, "page[size]": PAGE})
        same = [r for r in rows if (r.get("attributes") or {}).get("name") == TYPE_NAME]
        if not same:
            return None
        type_id = _id(same[0].get("id"))
        data = self._call("GET", f"flexible_asset_types/{type_id}", params={"include": "flexible_asset_fields"}) or {}
        fields = [
            (str(a.get("name")), str(a.get("name-key")), str(a.get("kind")))
            for a in (r.get("attributes") or {} for r in _dicts(data.get("included")))
        ]
        kind = _checked_type(self, type_id, fields, self.RICH, self.PLAIN)
        title = next((key for name, key, _ in fields if name == self.TITLE), None)
        if title is None:
            raise self._wrong_type([f"no field “{self.TITLE}”"])
        return RecordType(kind.id, kind.names | {"name": title})

    def _found(self, kind: RecordType, row: dict) -> Found:
        about = row.get("attributes") or {}
        ours = {name: key for key, name in kind.names.items()}
        values, others = dict.fromkeys(kind.names, ""), []
        traits = about.get("traits")
        for name, value in (traits if isinstance(traits, dict) else {}).items():
            if name in ours:
                values[ours[name]] = _said(value)
            elif _said(value):
                others.append((name, _said(value)))
        return Found(
            _id(row.get("id")),
            _id(about.get("flexible-asset-type-id")),
            _id(about.get("organization-id")),
            str(values.pop("name", "")),
            bool(about.get("archived")),
            _link(about.get("resource-url"), self.address, "itglue.com"),
            values,
            tuple(others),
        )

    def record(self, kind: RecordType, company_id: str, record_id: str) -> Found | None:
        rows = self._rows(f"flexible_assets/{_id(record_id)}")
        return self._found(kind, rows[0]) if rows else None

    def records(self, kind: RecordType, company_id: str) -> list[Found]:
        rows = self._rows(
            "flexible_assets",
            **{
                "filter[flexible-asset-type-id]": kind.id,
                "filter[organization-id]": _id(company_id),
                "page[size]": PAGE,
            },
        )
        return [r for r in (self._found(kind, row) for row in rows) if r.company_id == str(company_id)]

    def make_type(self) -> None:
        ours = [(self.TITLE, self.PLAIN, "", True, True)]
        ours += [(f.name, self.RICH if f.rich else self.PLAIN, f.hint, f.listed, False) for f in FIELDS]
        fields = [
            {
                "type": "flexible_asset_fields",
                "attributes": {
                    "order": i,
                    "name": name,
                    "kind": kind,
                    "hint": hint,
                    "required": title,
                    "use-for-title": title,
                    "show-in-list": listed,
                },
            }
            for i, (name, kind, hint, listed, title) in enumerate(ours, 1)
        ]
        about = {"name": TYPE_NAME, "description": KEPT_BY, "icon": "cloud", "show-in-menu": True}
        related = {"flexible-asset-fields": {"data": fields}}
        body = {"data": {"type": "flexible_asset_types", "attributes": about, "relationships": related}}
        if self._call("POST", "flexible_asset_types", body=body) is None:
            raise self._gone()

    def _traits(self, name: str, values: dict[str, str]) -> dict[str, str]:
        """Every field of ours with something in it. IT Glue empties each one an update leaves out."""
        return {self.SENT_AS[k]: v for k, v in {"name": name, **values}.items() if v}

    def _write(self, method: str, path: str, attributes: dict) -> dict:
        body = {"data": {"type": "flexible-assets", "attributes": attributes}}
        answer = self._call(method, path, body=body)
        if answer is None:
            raise self._gone()
        return answer

    def create(self, kind: RecordType, company_id: str, name: str, values: dict[str, str]) -> str:
        where = {"organization-id": int(_id(company_id)), "flexible-asset-type-id": int(kind.id)}
        about = {**where, "traits": self._traits(name, values)}
        made = self._write("POST", "flexible_assets", about).get("data")
        return _id((made if isinstance(made, dict) else {}).get("id"))

    def update(self, kind: RecordType, company_id: str, record_id: str, name: str, values: dict[str, str]) -> None:
        traits = self._traits(name, values)
        self._write("PATCH", f"flexible_assets/{_id(record_id)}", {"traits": traits})


TOOLS: dict[str, type[Tool]] = {t.key: t for t in (Hudu, ITGlue)}
