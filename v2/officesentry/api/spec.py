"""Machine-readable contract for the staff API.

What each address takes is ``ROUTES``. What it answers is ``PROMISE`` (``promise.json``), the list of fields and types
people build on, which ``tests/test_api_promise.py`` holds the answers to; ``_schema`` writes it as JSON Schema.
"""

import json
from pathlib import Path

from ..reports import views

PROMISE = json.loads(Path(__file__).with_name("promise.json").read_text(encoding="utf-8"))

VIEW = " ".join(views.PARAMS)  # what a report page's own filters, sorting and columns are called

ROUTES = {
    "/me": ("Account and current token details", ""),
    "/openapi.json": ("OpenAPI description", ""),
    "/groups": ("Visible client groups", "limit cursor"),
    "/clients": ("Visible clients and review figures", "limit cursor group"),
    "/clients/{client_id}": ("Client summary and collection health", ""),
    "/clients/{client_id}/findings": ("Security findings", "limit cursor status severity"),
    "/reports": ("Report catalogue", "limit cursor"),
    "/clients/{client_id}/reports": ("Available client reports", "limit cursor"),
    "/clients/{client_id}/reports/{key}": (
        "Read a detail report",
        f"limit cursor table on default parts {VIEW}",
    ),
    "/clients/{client_id}/changes": ("Changes between collections", "limit cursor report from to days"),
    "/clients/{client_id}/evidence": ("Evidence schemes", "limit cursor"),
    "/clients/{client_id}/evidence/{scheme}": ("Evidence controls", "since"),
    "/across": ("Available comparisons", "limit cursor"),
    "/across/{key}": ("Compare clients", "limit cursor group"),
    "/upcoming": ("Upcoming dates", f"limit cursor group table {VIEW}"),
}


def _parameter(name, location):
    schema = {"type": "integer" if name in ("client_id", "limit", "days", "group") else "string"}
    if name == "limit":
        schema.update(minimum=1, maximum=500, default=100)
    if name in ("on", "from", "to"):
        schema["format"] = "date"
    if name == "since":  # a period or a day
        schema["pattern"] = r"^(1m|3m|12m|\d{4}-\d{2}-\d{2})$"
    if name in views.PARAMS:  # each may be given more than once
        schema = {"type": "array", "items": schema}
    return {"name": name, "in": location, "required": location == "path", "schema": schema}


# The list's words for a type, as JSON Schema.
TYPES = {
    **{kind: {"type": kind} for kind in ("string", "integer", "number", "boolean", "object")},
    "time": {"type": "string", "format": "date-time"},
    "date": {"type": "string", "format": "date"},
    "cell": {"$ref": "#/components/schemas/Cell"},
    "not promised": {"description": "Not promised: it may change or go."},
}
CELL = {
    "nullable": True,
    "description": "A value from a report: text, a number, true or false, null, a list, an amount with its currency "
    "({amount, currency}), a text with its address ({text, url}), or a count for each severity.",
}


def _type(kind):
    """A type on the list as JSON Schema. A list that also names the fields of its items gets them in ``_schema``."""
    first, _, inner = kind.partition(" of ")
    if first == "list":
        return {"type": "array", "items": _type(inner) if inner else {}}
    if first == "map":
        return {"type": "object", "additionalProperties": _type(inner)}
    return dict(TYPES[kind])


def _schema(fields, path=""):
    """The JSON Schema of ``path`` ("" for the whole answer) in ``fields``, each a path to its type."""
    listed = fields.get(path, "object")
    out = _type(listed.removesuffix("?").removesuffix("|null"))
    if listed.removesuffix("?").endswith("|null"):
        out["nullable"] = True
    if any(p.startswith(f"{path}[].") for p in fields):
        out["items"] = _schema(fields, f"{path}[]")
    inside = f"{path}." if path else ""
    names = [p[len(inside) :] for p in fields if p.startswith(inside) and "." not in p[len(inside) :]]
    if names:
        out["properties"] = {name: _schema(fields, inside + name) for name in names}
        if always := [name for name in names if not fields[inside + name].endswith("?")]:
            out["required"] = always
    return out


def document(version, base_url):
    paths = {}
    for path, (title, query) in ROUTES.items():
        params = [_parameter(k, "path") for k in ("client_id", "key", "scheme") if "{" + k + "}" in path]
        params.extend(_parameter(k, "query") for k in query.split())
        paths[path] = {
            "get": {
                "summary": title,
                "parameters": params,
                "responses": {
                    "200": {
                        "description": "JSON result",
                        "content": {"application/json": {"schema": _schema(PROMISE["answers"].get(path, {}))}},
                    },
                    "default": {
                        "description": "Error with status, code, message and request_id",
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}},
                    },
                },
            }
        }
    return {
        "openapi": "3.0.3",
        "info": {"title": "Office Sentry read-only API", "version": version},
        "servers": [{"url": base_url.rstrip("/") + "/api/v1"}],
        "security": [{"staffToken": []}],
        "components": {
            "securitySchemes": {"staffToken": {"type": "http", "scheme": "bearer"}},
            "schemas": {"Cell": CELL, "Error": _schema(PROMISE["error"])},
        },
        "paths": paths,
    }
