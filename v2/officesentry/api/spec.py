"""Machine-readable contract for the staff API."""

from ..reports import views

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
        f"limit cursor table on default {VIEW}",
    ),
    "/clients/{client_id}/changes": ("Changes between collections", "limit from to days"),
    "/clients/{client_id}/evidence": ("Evidence schemes", ""),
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
                        "content": {"application/json": {"schema": {"type": "object"}}},
                    },
                    "default": {"description": "Error with status, code, message and request_id"},
                },
            }
        }
    return {
        "openapi": "3.0.3",
        "info": {"title": "Office Sentry read-only API", "version": version},
        "servers": [{"url": base_url.rstrip("/") + "/api/v1"}],
        "security": [{"staffToken": []}],
        "components": {"securitySchemes": {"staffToken": {"type": "http", "scheme": "bearer"}}},
        "paths": paths,
    }
