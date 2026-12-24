"""The MCP server (``POST /mcp``): what AI assistants use to read Office Sentry for a member of staff.

An assistant signs in with one of its owner's personal access tokens, exactly as a script uses the read-only API
(``web/bearer.py``), and comes through that API's gate (``api.gate``): off until an admin turns on both the API and
AI assistants (``tokens.assistants_enabled``) and always on the public demo, one answer for every token that doesn't
work, the same limits per token and per process, and nothing for client accounts. Here the body is checked too: JSON
only, at most ``protocol.MAX_BODY``, one message, in a version of the protocol this serves, with headers that match
(``mcp/protocol.py``). There are no sessions, no streams and nothing the server asks of the assistant; tools are all
it offers (``mcp/tools.py``).

Each tool calls the API endpoint it stands for as a function (``_call``), so the endpoint's own ``@needs`` and
``tenant_or_404`` decide what its owner may read, as they are at that moment. ``find``, which has no endpoint, asks
the same questions as the search page and, like the API's report data, for Download files. A client an admin keeps
from assistants (``api/assistants.py``) isn't there for any of them: ``access.py`` leaves it out of every request to
this address, and an answer about every client says that some are missing, never which. The answer then loses
what only an API client uses, is cleaned, shortened to ``content.MAX_BYTES`` and marked as data
(``mcp/content.py``). A refusal or a wrong argument is an answer the assistant can read (``isError``), in the API's
words, which never repeat what was sent.

The activity log counts these requests with the API's (``api_used``), naming the latest tool and client.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import NoReturn

from flask import Blueprint, Response, g, request
from werkzeug.datastructures import MultiDict
from werkzeug.exceptions import HTTPException

from .. import __version__
from ..api import tokens
from ..mcp import content, protocol
from ..mcp import tools as catalogue
from ..mcp.tools import BY_NAME, TOOLS, Tool
from ..reports import month_changes
from ..reports.views import slug
from . import access, api, bearer, search
from .access import can, given_to_token, needs, tenant_or_404, visible_tenants

bp = Blueprint("mcp", __name__)

SERVER = {"name": "office-sentry", "title": "Office Sentry", "version": __version__}
HITS = 8  # search results for each client
HITS_ONE = 50  # ...when the search names one
NO_SUCH_REPORT = "No report with that key opens for this client. list_reports has the ones that do."
NOT_COMPARED = (
    "No report with that key can be compared across clients. list_reports has the keys, and review gives the monthly "
    "review's figures."
)
BUSY = (
    "Office Sentry is answering other questions right now, so this one wasn't run. Nothing is wrong: ask it again in "
    "a few seconds, and ask one or two questions at a time rather than many at once."
)
VALUES = 20  # of a column's values named when a filter on it matched nothing
PRIORITY = "priority"  # what Coming up calls the mark on its rows (``Section.flag_name``), as a slug
CLIENTS = 25  # clients whose own name matches a search

# What the API's answers carry for its own callers: addresses of other endpoints, and the view as a query.
_API_ONLY = ("url", "links", "next", "view")


class ToolError(Exception):
    """Why a call didn't work, in words for the assistant."""


def _json(body: dict, status: int = 200) -> Response:
    return Response(content.dumps(body), status=status, mimetype="application/json")


@bp.post(bearer.MCP_PATH)
@needs("api.tokens", kind="staff")
def endpoint():
    """One message in, one answer out (202 and nothing for a notification)."""
    if request.mimetype != "application/json":
        return api.problem(415, "not_json", "Send the message as application/json.")
    request.max_content_length = protocol.MAX_BODY  # past it, reading the body is a 413
    try:
        message = protocol.read(request.get_data(cache=False))
        headers = (request.headers.get(h) for h in ("MCP-Protocol-Version", "Mcp-Method", "Mcp-Name"))
        protocol.check(message, *headers)
        if message.id is None:
            return Response(status=202)
        return _json(protocol.result(message, _answer(message), SERVER))
    except protocol.Refusal as refusal:
        return _json(protocol.error(refusal), refusal.status)


def _answer(message: protocol.Message) -> dict:
    """The result of a request, whichever generation of client sent it."""
    offers = {"capabilities": {"tools": {}}, "instructions": catalogue.INSTRUCTIONS}
    match message.method:
        case "tools/call":
            return _tool(message)
        case "tools/list":
            if message.params.get("cursor") is not None:
                raise protocol.Refusal(200, protocol.INVALID_PARAMS, "Every tool is on the first page.", id=message.id)
            return protocol.cacheable(message, {"tools": [t.listed() for t in TOOLS]})
        case "server/discover" if message.modern:
            return protocol.cacheable(message, {"supportedVersions": list(protocol.VERSIONS), **offers})
        case "initialize" if not message.modern:
            return {"protocolVersion": protocol.negotiated(message.params), "serverInfo": SERVER, **offers}
        case "ping" if not message.modern:
            return {}
    # The specification's 404 is for modern clients; to a legacy one it would mean its session had ended.
    raise protocol.Refusal(404 if message.modern else 200, protocol.METHOD_NOT_FOUND, "Method not found", id=message.id)


def _tool(message: protocol.Message) -> dict:
    name, arguments = message.params.get("name"), message.params.get("arguments")
    tool = BY_NAME.get(name) if isinstance(name, str) else None
    if tool is None:
        raise protocol.Refusal(200, protocol.INVALID_PARAMS, "Unknown tool. See tools/list.", id=message.id)
    arguments = {} if arguments is None else arguments
    if not isinstance(arguments, dict):
        raise protocol.Refusal(200, protocol.INVALID_PARAMS, "arguments is an object.", id=message.id)
    if g.get("api_busy"):  # no place for it (``api.gate``): nothing below is read or counted
        return {"content": [{"type": "text", "text": BUSY}], "isError": True}
    try:
        if wrong := catalogue.problem(tool.schema, arguments):
            raise ToolError(wrong)
        about = f" client {arguments['client_id']}" if "client_id" in arguments else ""
        what = f"POST {bearer.MCP_PATH} {tool.name}{about}"
        tokens.count_use(g.db, g.api_token, g.user["username"], bearer.address(), what, more=0)
        answer = RUN[tool.name](arguments)
        # Only of an answer about every client: about one, it would hint at which. With no client to read at all,
        # it says that instead, so "nothing is due" is never taken for good news.
        left_out = "client_id" not in arguments and bool(g.get("clients_left_out"))
        if "client_id" not in arguments and not visible_tenants(g.db, g.user):
            left_out = "all"
        body = content.dumps(_shaped(tool, answer, left_out))
    except ToolError as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    return {"content": [{"type": "text", "text": body}], "isError": False}


# -- Shaping an answer --------------------------------------------------------------------------------------


def _longer(raw: dict, cleaned: dict) -> dict:
    """``cleaned`` with a report's footnote and each table's introduction as long as ``content.MAX_PROSE``: they
    explain the figures (how far behind Microsoft's run, what isn't counted), and cut like a name they'd stop
    part way. Only in those two places, so no row's cell is ever let through longer."""
    pairs = [(raw.get("report"), cleaned.get("report")), (raw["data"], cleaned["data"])]
    if isinstance(raw["data"], dict):
        pairs += zip(raw["data"].get("tables", ()), cleaned["data"].get("tables", ()), strict=True)
    for before, after in pairs:
        for key in ("footnote", "intro"):
            if isinstance(before, dict) and isinstance(before.get(key), str):
                after[key] = content.text(before[key], content.MAX_PROSE)
    return cleaned


def _shaped(tool: Tool, answer: dict, left_out: bool | str = False) -> dict:
    """An endpoint's answer as the tool gives it: without the API's own addresses, cleaned, short enough, with
    ``next_cursor`` where a list or a table goes on, and marked as data."""
    data = answer["data"]
    tables = data.get("tables", []) if isinstance(data, dict) else []
    for item in (answer, *(data if isinstance(data, list) else [data]), *tables):
        for key in _API_ONLY:
            item.pop(key, None)
    answer = _longer(answer, content.clean(answer))
    # Room for the note, the cursors and the list of what was cut, all added below.
    cut = content.fit(answer, tool.lists, content.MAX_BYTES - 4096)
    if cut is None:
        raise ToolError("That answer is too long to send, even shortened. Ask for one report or table, or filter it.")
    if "total" in answer and "cursor" in tool.properties:
        _turn(answer, answer["data"], answer["total"])
    if isinstance(answer["data"], dict):
        for table in answer["data"].get("tables", ()):
            _turn(table, table["rows"], table["rows_total"])
    return content.wrap(answer, tool.untrusted, cut, left_out)


def _turn(holder: dict, shown: list, total: int) -> None:
    """Where to carry on after what's ``shown``, counted after any of it was left out to fit."""
    end = api.offset() + len(shown)
    holder["next_cursor"] = api.cursor(end) if end < total else None


# -- Running a tool -----------------------------------------------------------------------------------------


def _call(view: Callable, query: list[tuple[str, object]], /, **values) -> dict:
    """An API endpoint's answer for ``query``, or its refusal as a ``ToolError``. ``view`` is the endpoint as the
    app would call it, access checks and all."""
    g.api_args = MultiDict([(k, str(v)) for k, v in query if v is not None])
    try:
        return view(**values).get_json()
    except HTTPException as exc:
        if exc.response is not None and exc.response.is_json:
            _refuse(exc.response.get_json()["error"]["message"])
        if exc.code == 403:
            access.refused()
            if api.lacks_downloads(view, values.get("tenant_id", values.get("client_id"))):
                _refuse(api.NO_DOWNLOADS)
        _refuse(api.ERRORS.get(exc.code, ("", "That didn't work."))[1])


def _refuse(why: str) -> NoReturn:
    raise ToolError(why) from None


def _paged(a: dict, *names: str, limit: int = catalogue.LIMIT) -> list[tuple[str, object]]:
    """The arguments of a list, as the API's query: ``names`` and the page."""
    return [(n, a.get(n)) for n in (*names, "cursor")] + [("limit", a.get("limit", limit))]


def _tables(a: dict, flag: str = "flag", limit: int = catalogue.LIMIT) -> list[tuple[str, object]]:
    """The arguments that shape a report's tables, as the API's query. A report's own filters name tables and
    columns by slug; an assistant names them as it read them, ``flag`` being the slug of the name the report
    gives its rows' marks."""

    def column(name: str) -> str:
        return "flag" if slug(name) == flag else slug(name)

    out = _paged(a, "table", limit=limit)
    if a.get("cursor") and not a.get("table"):
        raise ToolError("cursor carries on one table: give that table's number with it.")
    for f in a.get("filters", ()):
        name, value = column(f["column"]), f["value"]
        out.append(("f", f"{slug(f['table'])}/{name}:{value.lower() if name == 'flag' else value}"))
    if s := a.get("sort"):
        out.append(("sort", f"{slug(s['table'])}/{column(s['column'])}:{'desc' if s.get('descending') else 'asc'}"))
    return out


def _known_tables(a: dict, answer: dict, flag: str = "flag") -> None:
    """Refuse a filter or a sort that names a table or a column the answer doesn't have. The page ignores one, and
    an assistant would take every row for the rows it asked for."""
    asked = [*a.get("filters", ()), *([a["sort"]] if "sort" in a else [])]
    if not asked or answer["data"]["unavailable"]:
        return
    # A table whose rows carry no mark, or none that's left, doesn't list the column for it.
    columns = {slug(t["title"]): {flag, *map(slug, t["columns"])} for t in answer["data"]["tables"]}
    if any(slug(x["column"]) not in columns.get(slug(x["table"]), ()) for x in asked):
        raise ToolError(
            "A filter or sort names a table or column that isn't in this answer. Ask again without them to see the "
            "tables' titles and columns."
        )


def _report(a: dict) -> dict:
    # A whole report is its figures and the top of each table: some have nine tables, and the rest is a call away.
    rows = catalogue.LIMIT if a.get("table") else catalogue.FIRST_ROWS
    # A team's saved default hides rows; an assistant that doesn't know would report on what's left.
    query = [*_tables(a, limit=rows), ("on", a.get("on")), ("default", "off")]
    try:
        answer = _call(api.report, query, tenant_id=a["client_id"], key=a["report"])
    except ToolError as exc:
        if str(exc) == api.ERRORS[404][1]:
            _no_such_report(a)
        raise
    _known_tables(a, answer)
    _values_instead(a, answer)
    return answer


def _values_instead(a: dict, answer: dict) -> None:
    """Beside a table that a filter left empty, the values its column does hold (the commonest ``VALUES`` among
    the table's first rows), so the next call can name one instead of guessing again."""
    empty = {slug(t["title"]): t for t in answer["data"]["tables"] if not t["rows_total"]}
    asked = [f for f in a.get("filters", ()) if slug(f["table"]) in empty]
    if not asked:
        return
    for f in asked:
        table = empty[slug(f["table"])]
        query = [("table", table["number"]), ("limit", api.MAX_LIMIT), ("on", a.get("on")), ("default", "off")]
        (whole,) = _call(api.report, query, tenant_id=a["client_id"], key=a["report"])["data"]["tables"]
        name = next((c for c in whole["columns"] if slug(c) == slug(f["column"])), None)
        seen = Counter(str(r[name]) for r in whole["rows"] if isinstance(r.get(name), str | int) and r[name] != "")
        if seen:
            table.setdefault("filter_matched_nothing", []).append(
                {"column": name, "values_it_has": [v for v, _ in seen.most_common(VALUES)], "values_total": len(seen)}
            )


def _no_such_report(a: dict) -> None:
    """Say that a key isn't one of this client's reports, when that's why there was nothing: the API's one answer
    for "no such client" and "no such report" sends an assistant looking for a problem with its access. A client
    the asker can't open still gets that one answer, from the call here."""
    opens = _call(api.client_reports, [("limit", api.MAX_LIMIT)], tenant_id=a["client_id"])
    if not any(r["key"] == a["report"] for r in opens["data"]):
        raise ToolError(NO_SUCH_REPORT)


def _compare(a: dict) -> dict:
    try:
        answer = _call(api.across_rollup, _paged(a, "group"), key=a["report"])
    except ToolError as exc:
        if str(exc) == api.ERRORS[404][1]:
            raise ToolError(NOT_COMPARED) from None
        raise
    # A column's key is the app's own name for it ("_flagged", "c:..."); its label is what the page shows.
    columns = answer["report"]["columns"]
    labels = {c["key"]: c["label"] for c in columns}
    if len(set(labels.values())) == len(labels):
        for row in answer["data"]:
            for part in ("values", "changes"):
                row[part] = {labels[k]: v for k, v in row[part].items()}
        for column in columns:
            del column["key"]
    return answer


def _upcoming(a: dict) -> dict:
    answer = _call(api.coming_up, [*_tables(a, PRIORITY), ("group", a.get("group"))])
    _known_tables(a, answer, PRIORITY)
    return answer


def _reports(a: dict) -> dict:
    query = _paged(a, limit=100)
    if "client_id" in a:
        return _call(api.client_reports, query, tenant_id=a["client_id"])
    return _call(api.reports, query)


def _changes(a: dict) -> dict:
    if "to" in a and "from" not in a:
        raise ToolError("to needs from: give both days, or days.")
    if "days" in a and "from" in a:
        raise ToolError("Give days, or from and to, not both.")
    query = [(n, a.get(n)) for n in ("days", "from", "to")] + [("limit", a.get("limit", catalogue.PER_REPORT))]
    answer = _call(api.changes, query, tenant_id=a["client_id"])
    if "report" in a:
        _no_such_report(a)  # else its answer would read as no changes
        data = answer["data"]
        data["reports"] = [r for r in data["reports"] if r["key"] == a["report"]]
    _together(answer["data"])
    return answer


def _together(data: dict) -> None:
    """Name once the reports that have nothing from the start of the period to compare with. Over 90 days that's
    most of them for a client added since, each with the same sentence."""
    late = [r for r in data["reports"] if r["note"] == month_changes.NO_START and not r["changes_total"]]
    if len(late) > 1:
        data["reports"] = [r for r in data["reports"] if r["note"] != month_changes.NO_START or r["changes_total"]]
        data["not_compared"] = {"note": month_changes.NO_START, "reports": [r["title"] for r in late]}


def _evidence(a: dict) -> dict:
    query = [("since", a.get("since"))]
    answer = _call(api.evidence_scheme, query, tenant_id=a["client_id"], scheme=a["scheme"])
    if "theme" in a:
        data = answer["data"]
        data["themes"] = [t for t in data["themes"] if t["key"] == a["theme"]]
        if not data["themes"]:
            raise ToolError("This scheme has no theme with that key. Get it without theme to see them.")
    return answer


@needs("api.tokens", "export", "clients.compare", kind="staff")
def find(query: str, client_id: int | None = None) -> Response:
    """The search page's results, as the API would answer them: only clients this person sees, and in each only
    the kinds of thing they could open there (``search.search``'s ``allowed``)."""
    q = query.strip().lower()
    if client_id is None:
        tenants = visible_tenants(g.db, g.user)
        given_to_token(t["id"] for t in tenants)
        named = search.matching_clients(tenants, q)
    else:
        tenants, named = [tenant_or_404(client_id)], []
    groups, stopped = search.search(g.db, tenants, q, allowed=can)
    most = HITS if client_id is None else HITS_ONE
    data = [
        {
            "client": {"id": group.tenant["id"], "name": group.tenant["name"]},
            "hits": [
                {"kind": h.label, "title": h.title, "detail": h.detail, "portal_url": api.portal_path(h.href)}
                for h in group.hits[:most]
            ],
            "hits_total": len(group.hits),
            "more_not_counted": group.capped,
        }
        for group in groups
    ]
    return _json(
        {
            "clients": [{"id": t["id"], "name": t["name"]} for t in named[:CLIENTS]],
            "clients_total": len(named),
            "data": data,
            # Not while some are kept from the asker: "every client" would read as all there are.
            "searched_every_client": not stopped and not g.get("clients_left_out"),
        }
    )


RUN: dict[str, Callable[[dict], dict]] = {
    "list_clients": lambda a: _call(api.clients, _paged(a, "group")),
    "list_client_groups": lambda a: _call(api.groups, _paged(a)),
    "get_client": lambda a: _call(api.client, [], tenant_id=a["client_id"]),
    "list_findings": lambda a: _call(api.findings, _paged(a, "status", "severity"), tenant_id=a["client_id"]),
    "list_reports": _reports,
    "get_report": _report,
    "get_changes": _changes,
    "list_evidence": lambda a: _call(api.evidence, [], tenant_id=a["client_id"]),
    "get_evidence": _evidence,
    "compare_clients": _compare,
    "list_upcoming": _upcoming,
    "search": lambda a: _call(find, [], query=a["query"], client_id=a.get("client_id")),
}
