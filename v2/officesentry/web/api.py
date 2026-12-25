"""The read-only API (``/api/v1``): what a person sees in the portal, as JSON, for their own tools and AI
assistants.

A request signs in with one of its owner's personal access tokens (``api/tokens.py``, ``web/bearer.py``) and
is then that person: every endpoint declares what it needs with ``@needs`` and opens clients with
``tenant_or_404``, as the page it mirrors does, and builds its answer with the same code as that page (the
Clients table's rows, a detail report and its view, What changed narrowed to the areas they open, a scheme's
verdicts, a rollup across clients, Coming up). So a token never reads more than its owner could open, and a
client or capability taken away from them stops applying to their tokens at once. Endpoints that return report
data (findings, a detail report, What changed, evidence, a rollup, Coming up) also need ``export`` (Download
files), as the files with the same data do.

``gate`` runs before every request to ``bearer.PATHS``, whether or not it names an endpoint, and answers
before any endpoint does:

* 404 while the API is off (Settings → API), or AI assistants are for the MCP server, and always on the public demo,
  as if it weren't there;
* 403 for a request another website's page sent to the MCP server (``bearer.foreign_origin``);
* 429 with ``Retry-After`` for an address that sent too many tokens that didn't work;
* 401 for a request without a working token, with one answer whatever was wrong with it;
* 403 for an owner who may not use the API (``api.tokens``, staff accounts only);
* 405 for anything but GET and HEAD (POST for the MCP server, whose messages are bodies): the API only reads, and
  answers no CORS preflight;
* 400 for a query longer than a team default may be (``defaults.MAX_QUERY``) or with more view parts than a
  page reads (``views.MAX_PARAMS``);
* 400 for a parameter the address doesn't take (``_unknown``), which would otherwise be passed over and its caller
  would take every row for the rows they asked for;
* 429 with ``Retry-After`` for a token past ``tokens.PER_MINUTE`` requests this minute;
* 503 with ``Retry-After`` when this process already has ``IN_FLIGHT`` API requests running, so tools can't
  take every thread from the people using the portal. One more request at a time waits ``BUSY_WAIT`` seconds
  for a place first (``_place``), and the MCP server says "busy" as an answer instead (``mcp.endpoint``).

Errors are JSON, ``{"error": {"status", "code", "message", "request_id"}}`` (``problem``), including the ones
the app's own handlers answer for API paths (``web/__init__._error``). Lists come a page at a time:
``{"data": [...], "total": n, "next": <path of the next page> | null}``, with ``limit`` (1 to ``MAX_LIMIT``,
``LIMIT`` by default) and the opaque ``cursor`` that ``next`` carries. Answers never set a cookie (the session
isn't opened for these paths, ``web/__init__._Sessions``), carry ``Cache-Control: no-store`` like every page,
and send no CORS headers.

Every endpoint is in ``api/spec.py``, the OpenAPI document served at ``/api/v1/openapi.json``;
``tests/test_api.py`` checks the two list the same routes.

The MCP server (``web/mcp.py``) comes through the same gate, and its tools call these endpoints as functions, with
their arguments in ``g.api_args`` in place of a query (``_args``).
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import re
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import NoReturn
from urllib.parse import urlencode

from flask import Blueprint, Response, abort, current_app, g, request, url_for

from .. import __version__, grades, tenant_groups, tenant_health, upcoming
from ..api import spec, tokens
from ..checks import RULES, SEVERITY_RANK
from ..collectors import REGISTRY
from ..collectors.base import core
from ..reports import (
    answers,
    data_reports,
    defaults,
    findings_report,
    month_changes,
    registry,
    rollups,
    said_once,
    schemes,
    since,
    views,
)
from ..reports.identity_reports import Money
from ..reports.monthly_review import checks_note, mostly_unchecked, open_counts, rollup_row
from ..reports.names import kept_as
from ..reports.registry import DECLARED
from ..snapshot import TenantSnapshot
from ..times import ISO
from . import across, as_of, bearer, lending, shared_faults
from .access import (
    by_report,
    can,
    current,
    given_to_token,
    need_also,
    needs,
    opens_on,
    refused,
    report_capability,
    require,
    tenant_or_404,
    visible_tenants,
)
from .evidence import SINCE, since_day
from .reports import exists, hidden_reports
from .tenants import data_health

bp = Blueprint("api", __name__, url_prefix="/api/v1")

VERSION = "v1"
LIMIT = 100  # rows in a page of a list, unless ``limit`` asks for another number
MAX_LIMIT = 500
IN_FLIGHT = 2  # API requests one portal process runs at once; gunicorn gives each 4 threads
BUSY_RETRY = 2  # seconds
BUSY_WAIT = 3  # seconds a request waits for a place before it's told to come back
_slots = threading.BoundedSemaphore(IN_FLIGHT)
# One request waits at a time, so the API never holds more than IN_FLIGHT + 1 of a process's threads.
_queue = threading.BoundedSemaphore(1)

RULE_BY_KEY = {r.key: r for r in RULES}

# The figures of the Clients table (``rollups.review_rollup``) and of What changed (``month_changes.FIGURES``), by the
# names the API gives them everywhere.
FIGURES = {
    since.SINCE: "to_review_change_30_days",
    "open": "open_findings",
    "new": "new_findings_4_weeks",
    "resolved": "fixed_findings_4_weeks",
    "secure_score.pct": "secure_score_percent",
    "mfa.registered_pct": "mfa_registered_percent",
    "admins.privileged_principals": "privileged_accounts",
    "users.licensed": "licensed_users",
    "stale": "inactive_90_days",
    "waste": "licence_waste_per_month",
    "admins.global_admins": "global_admins",
    "licences.unassigned_paid": "unassigned_paid_licences",
    month_changes.APPS: "third_party_apps",
    "mailboxes.forwarding": "mailboxes_forwarding",
    "ca.policies_enabled": "conditional_access_policies_on",
    "devices.noncompliant": "noncompliant_devices",
    "groups.ownerless": "groups_without_owner",
}
# What a comparison's column holds, in whole words. A detail report's columns only say "text": ``_kind`` looks.
KINDS = {"num": "number", "change": "number", "pct": "percent", "sev": "severity"}
# Coming up's counts, which this API promised by the day: the page's own windows are words, and there are fewer of them.
COMING = ("now", "days_0_to_7", "days_8_to_30", "days_31_to_60", "days_61_to_90", "no_date")

# Data health (``tenants.data_health``) as a word a tool can test, by the page's tone, or its label when the
# tone is the neutral one.
STATES = {"ok": "ok", "warn": "warning", "bad": "failing", "accent": "collecting"}
NEUTRAL_STATES = {
    "Archived": "archived",
    "Paused": "paused",
    "Awaiting consent": "awaiting_consent",
    "Not collected": "not_collected",
}

# What each status code says when the app's own handlers answer an API path (``error_for``).
ERRORS = {
    400: ("bad_request", "That request couldn't be understood."),
    401: ("unauthorized", "Send a working API token as 'Authorization: Bearer <token>'."),
    403: ("forbidden", "Your account doesn't have access to this."),
    404: ("not_found", "There's nothing here, or it belongs to a client you haven't been given access to."),
    405: ("method_not_allowed", "The API only reads: use GET."),
    413: ("too_large", "That request is too large."),
    429: ("rate_limited", "Too many requests. Wait, then try again."),
    500: ("server_error", "Something went wrong on our side. It has been logged; quote the request id for help."),
    503: ("busy", "Office Sentry is busy right now. Wait a moment, then try again."),
}

NO_DOWNLOADS = (
    "Report data over the API needs Download files, which your account doesn't have here. Ask an admin if you need it."
)


# -- Answers ------------------------------------------------------------------------------------------------


def _json(body, status: int = 200, headers: dict | None = None) -> Response:
    resp = Response(
        json.dumps(body, ensure_ascii=False, default=str, allow_nan=False),
        status=status,
        mimetype="application/json",
    )
    for name, value in (headers or {}).items():
        resp.headers[name] = value
    return resp


def problem(status: int, code: str, message: str, headers: dict | None = None) -> Response:
    """An error as the API answers it, or for the MCP server as a JSON-RPC error with the status as its code."""
    if request.path == bearer.MCP_PATH:
        data = {"reason": code, "request_id": g.get("request_id")}
        return _json({"jsonrpc": "2.0", "error": {"code": status, "message": message, "data": data}}, status, headers)
    body = {"error": {"status": status, "code": code, "message": message, "request_id": g.get("request_id")}}
    return _json(body, status, headers)


def error_for(status: int, headers: dict | None = None) -> Response:
    """``problem`` for a status the app's own error handlers met on an API path."""
    view = current_app.view_functions.get(request.endpoint)
    if status == 403 and lacks_downloads(view, (request.view_args or {}).get("tenant_id")):
        return problem(403, "no_download_access", NO_DOWNLOADS, headers)
    code, message = ERRORS.get(status, ("error", "That request couldn't be answered."))
    return problem(status, code, message, headers)


def lacks_downloads(view, tenant_id: int | None = None) -> bool:
    """Whether an endpoint returns report data and the token's owner may not download files (on this client)."""
    return "export" in getattr(view, "needs", ()) and not can("export", tenant_id)


def fail(status: int, code: str, message: str, headers: dict | None = None) -> NoReturn:
    abort(problem(status, code, message, headers))


def _unauthorized() -> Response:
    return problem(401, *ERRORS[401], {"WWW-Authenticate": 'Bearer realm="Office Sentry"'})


# -- Before every API request -------------------------------------------------------------------------------


def gate():
    """``before_request`` for every API path (see the module docstring), after ``access.load_user``."""
    if not bearer.is_token_path(request.path):
        return None
    refusal = g.get("api_refusal")
    if refusal == "off":
        return error_for(404)
    if refusal == "origin":
        return problem(403, "bad_origin", "Another website can't use this address.")
    if refusal == "throttled":
        wait = str(g.get("api_retry_after") or 60)
        return problem(
            429, "too_many_attempts", "Too many tokens that didn't work from this address.", {"Retry-After": wait}
        )
    if g.get("user") is None:
        return _unauthorized()
    a = current()
    if not a.is_staff or not a.can("api.tokens"):
        refused("API")
        return problem(403, "no_api_access", "Your account may not use the API. Ask an admin if you need it.")
    if request.path == bearer.MCP_PATH:
        if request.method != "POST":
            return problem(405, "method_not_allowed", "Send each MCP message with POST.", {"Allow": "POST"})
    elif request.method not in ("GET", "HEAD"):
        return problem(405, *ERRORS[405], {"Allow": "GET, HEAD"})
    parts = sum(1 for k, _ in request.args.items(multi=True) if k in views.PARAMS)
    if len(request.query_string) > defaults.MAX_QUERY or parts > views.MAX_PARAMS:
        return problem(400, "query_too_long", "That query is too long. Ask for fewer filters at once.")
    if (wait := tokens.spend(g.db, g.api_token["id"])) is not None:
        return problem(
            429,
            "rate_limited",
            f"This token made more than {tokens.PER_MINUTE} requests this minute.",
            {"Retry-After": str(wait)},
        )
    if request.path != bearer.MCP_PATH and (said := _unknown()):
        return problem(400, "unknown_parameter", said)
    if _place():
        g.api_slot = True
    elif request.path == bearer.MCP_PATH:
        g.api_busy = True  # the endpoint says so as an answer, which an assistant reads; a 503 it doesn't
    else:
        return problem(503, "busy", ERRORS[503][1], {"Retry-After": str(BUSY_RETRY)})
    return None


def _unknown() -> str | None:
    """What to say about a parameter this address doesn't take, or None. The addresses and what each takes are
    ``spec.ROUTES``, whatever it calls the parts of a path."""
    if request.url_rule is None:
        return None
    path = re.sub(r"<[^>]+>", "{}", request.url_rule.rule.removeprefix(bp.url_prefix))
    takes = next(
        (query.split() for route, (_, query) in spec.ROUTES.items() if re.sub(r"{\w+}", "{}", route) == path), []
    )
    name = next((k for k in request.args if k not in takes), None)
    if name is None:
        return None
    return f"There's no parameter called '{name[:50]}' here. This address takes {', '.join(takes) or 'none'}."


def _place() -> bool:
    """Take one of this process's places, waiting up to ``BUSY_WAIT`` for one when nobody else is waiting. An
    assistant asks several questions at once, and most are answered well inside the wait. Only a request whose
    token worked and is inside its limit gets this far."""
    if _slots.acquire(blocking=False):
        return True
    if not _queue.acquire(blocking=False):
        return False
    try:
        return _slots.acquire(timeout=BUSY_WAIT)
    finally:
        _queue.release()


def release(_exc=None) -> None:
    """``teardown_request``: give this request's place back."""
    if g.pop("api_slot", False):
        _slots.release()


def install(app, csrf) -> None:
    """Add the API to the app: its routes (GET only, and with no session there's no form to forge, so no CSRF
    token), the gate before them and the place it frees after."""
    csrf.exempt(bp)
    app.register_blueprint(bp)
    app.before_request(gate)
    app.teardown_request(release)


# -- Values ---------------------------------------------------------------------------------------------------


def cell(value):
    """A report cell as JSON: numbers stay numbers (4 for 4.0), a blank is null, money says its currency, a list
    cell is a list, a link keeps its https address."""
    if value == "":
        return None
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, Money):
        return {"amount": float(value), "currency": value.currency}
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return int(value) if value.is_integer() else value
    if isinstance(value, data_reports.Many):
        return list(value.parts)
    if isinstance(value, data_reports.Link):
        return {"text": value.text, "url": value.safe_href} if value.safe_href else value.text
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): cell(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [cell(v) for v in value]
    return str(value)


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime(ISO)
    return str(value)


def portal_path(path: str) -> str:
    """A path in the portal as a full address."""
    return current_app.extensions["officesentry.config"].base_url.rstrip("/") + path


def _portal(endpoint: str, **values) -> str:
    """The page in the portal, as a full address."""
    return portal_path(url_for(endpoint, **values))


def _args():
    """What the caller asked for: the query, or the arguments a tool of the MCP server (``web/mcp.py``) calls an
    endpoint with."""
    return g.get("api_args", request.args)


def _client(t) -> dict:
    return {"id": t["id"], "name": t["name"]}


def _date(name: str, also: str = "") -> date | None:
    """The day a parameter names, or None without it. Days are UTC days: one ahead of today's is taken, because
    somewhere it's already that day, and means the latest data."""
    raw = _args().get(name)
    if raw is None:
        return None
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        day = None
    if day is None or day.isoformat() != raw or day > datetime.now(UTC).date() + timedelta(days=1):
        fail(400, "bad_date", f"{name} is {also}a day as yyyy-mm-dd, and not one in the future.")
    return day


# -- Paging ---------------------------------------------------------------------------------------------------


def _limit() -> int:
    raw = _args().get("limit")
    if raw is None:
        return LIMIT
    if not raw.isdecimal() or len(raw) > 18 or not 1 <= int(raw) <= MAX_LIMIT:
        fail(400, "bad_limit", f"limit is a whole number from 1 to {MAX_LIMIT}.")
    return int(raw)


def cursor(at: int) -> str:
    """The opaque cursor of the page that starts at item ``at``."""
    return base64.urlsafe_b64encode(f"o:{at}".encode()).decode().rstrip("=")


def offset() -> int:
    """Where the page asked for starts: the ``cursor`` it came with, or the beginning."""
    raw = _args().get("cursor")
    if not raw:
        return 0
    try:
        text = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
        at = int(text.removeprefix("o:")) if text.startswith("o:") else -1
    except (binascii.Error, UnicodeDecodeError, ValueError):
        at = -1
    if not 0 <= at <= 10**9 or raw != cursor(at):
        fail(400, "bad_cursor", "That cursor didn't come from this API. Start again without it.")
    return at


def _link(**changes) -> str:
    """This request's path and query with ``changes`` (None takes a parameter out)."""
    args = [(k, v) for k, v in _args().items(multi=True) if k not in changes]
    args += [(k, str(v)) for k, v in changes.items() if v is not None]
    return request.path + (f"?{urlencode(args)}" if args else "")


def _page(items: list, show: Callable | None = None, **extra) -> Response:
    """One page of ``items`` (each shown by ``show``), with the link to the next."""
    limit, start = _limit(), offset()
    chunk = items[start : start + limit]
    more = start + limit < len(items)
    return _json(
        {
            "data": [show(x) for x in chunk] if show else chunk,
            "total": len(items),
            "next": _link(cursor=cursor(start + limit)) if more else None,
            **extra,
        }
    )


def _tenants() -> list:
    """The clients this person sees (within what the endpoint needs), by name; ``?group=`` narrows them to one
    of the groups holding any of them."""
    tenants = visible_tenants(g.db, g.user)
    raw = _args().get("group")
    if raw is None:
        given_to_token(t["id"] for t in tenants)
        return tenants
    offered = {o.id for o in tenant_groups.options(g.db, tenants)}
    if not raw.isdecimal() or len(raw) > 18 or int(raw) not in offered:
        fail(400, "unknown_group", "There's no group with that id holding a client you see. See /api/v1/groups.")
    tenants = tenant_groups.only(g.db, tenants, int(raw))
    given_to_token(t["id"] for t in tenants)
    return tenants


# -- Who's asking ---------------------------------------------------------------------------------------------


@bp.get("/me")
@needs("api.tokens", kind="staff")
def me():
    """The token's owner, their role and the token itself."""
    a = current()
    t = g.api_token
    return _json(
        {
            "data": {
                "username": g.user["username"],
                "role": {"key": a.role.key, "name": a.role.name},
                "admin": a.is_admin,
                "clients_total": len(visible_tenants(g.db, g.user)),
                "token": {
                    "id": t["id"],
                    "name": t["name"],
                    "hint": t["hint"],
                    "created_at": t["created_at"],
                    "expires_at": t["expires_at"],
                    "scopes": (t["scopes"] or "").split(),
                },
                "api": VERSION,
                "version": __version__,
            }
        }
    )


@bp.get("/openapi.json")
@needs("api.tokens", kind="staff")
def openapi():
    """The OpenAPI document for this version (a copy is in the repository, docs/openapi.json)."""
    return _json(spec.document(__version__, current_app.extensions["officesentry.config"].base_url))


# -- Clients --------------------------------------------------------------------------------------------------


@bp.get("/groups")
@needs("api.tokens", kind="staff")
def groups():
    """The client groups holding a client this person sees, for ``?group=`` on the lists."""
    options = tenant_groups.options(g.db, visible_tenants(g.db, g.user))
    return _page(
        options,
        lambda o: {"id": o.id, "name": o.name, "category": o.category or None, "clients_total": o.tenants},
    )


def _status(t) -> dict:
    tone, label, detail = data_health(t, tenant_health.latest_runs(g.db, t["id"]), shared_faults.everywhere())
    state = STATES.get(tone) or NEUTRAL_STATES.get(label, "unknown")
    return {"state": state, "label": label, "detail": detail or None}


def _figure(column: rollups.Column, value, currency: str):
    if column.kind == "sev" and value is not None:
        return {s: value.get(s) for s in SEVERITY_RANK}  # null: not found, and most checks couldn't run
    if column.kind == "money" and value is not None:
        if isinstance(value, (int, float)):
            return {"amount": round(float(value), 2), "currency": currency}
        return {"amount": None, "currency": currency, "note": str(value)}  # Not priced: never 0
    return cell(value)


def _review_figures(review: rollups.Rollup, row: rollups.RollupRow, tenant_id: int) -> tuple[dict, dict]:
    """A Clients table row's figures and their change over 30 days, each only where the person opens the
    report it comes from on this client (``across.column_capability``), as the table shows them."""
    figures, changes = {}, {}
    for column in review.columns:
        if not can(across.column_capability(review, column), tenant_id):
            continue
        name = FIGURES.get(column.key, column.key)
        figures[name] = _figure(column, row.values.get(column.key), review.currency)
        if column.key in row.deltas:
            changes[name] = cell(row.deltas[column.key])
    return figures, changes


def _summary(t, review: rollups.Rollup, row: rollups.RollupRow, letters: dict) -> dict:
    """A client as the list of clients has it. ``letters`` holds the grades of those whose security the person
    opens."""
    figures, changes = _review_figures(review, row, t["id"])
    # How many of its checks ran (``partly``) is about its findings, so only with them, as on the Clients page.
    partly = row.partly if can("reports.security", t["id"]) else ""
    out = {
        **_client(t),
        "tenant": t["tenant_ref"],
        "status": _status(t),
        "figures": figures,
        "changes_4_weeks": changes,
        "note": row.note or partly or None,
        "portal_url": _portal("tenants.tenant", tenant_id=t["id"]),
    }
    if t["id"] in letters:
        out["grade"] = letters[t["id"]]
    return out


@bp.get("/clients")
@needs("api.tokens", kind="staff")
def clients():
    """Every client this person sees, by name, with the Clients table's figures and data health."""
    tenants = _tenants()
    limit, start = _limit(), offset()
    chunk = tenants[start : start + limit]
    built = {t["id"]: rollup_row(g.db, t, cached=True) for t in chunk}
    review = rollups.review_rollup(g.db, chunk, datetime.now(UTC), cached=True, built=built)
    letters = grades.stored_letters(g.db, [t["id"] for t in chunk if can("reports.security", t["id"])])
    data = [_summary(t, review, row, letters) for t, row in zip(chunk, review.rows, strict=True)]
    more = start + limit < len(tenants)
    return _json({"data": data, "total": len(tenants), "next": _link(cursor=cursor(start + limit)) if more else None})


def _open_findings(t) -> list:
    now = datetime.now(UTC)
    rows = g.db.execute("SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (t["id"],)).fetchall()
    return [f for f in rows if not findings_report.is_accepted(f, now)]


def _attention(t, limit: int = 5) -> list[dict]:
    """The checks failing worst on this client: each with its open findings, as Needs attention lists them."""
    by_check: dict[str, list] = {}
    for f in _open_findings(t):
        by_check.setdefault(f["rule_key"], []).append(f)
    order = sorted(
        by_check.items(), key=lambda kv: (min(SEVERITY_RANK.get(f["severity"], 9) for f in kv[1]), -len(kv[1]), kv[0])
    )
    out = []
    for key, rows in order[:limit]:
        worst = min((f["severity"] for f in rows), key=lambda s: SEVERITY_RANK.get(s, 9))
        rule = RULE_BY_KEY.get(key)
        out.append(
            {
                "check": key,
                "title": rule.title if rule else key,
                "problem": rule.problem if rule else key,
                "category": rule.category if rule else None,
                "severity": worst,
                "findings": len(rows),
            }
        )
    return out


def _sources(t) -> list[dict]:
    """``finished_at`` is its latest full collection's, also one that failed. ``last_read_at`` is how old its data is:
    when it was last read with success, by night or by day, as its reports say."""
    latest, snap = tenant_health.latest_runs(g.db, t["id"]), TenantSnapshot(g.db, t)
    out = []
    for key in core():
        run = latest.get(key)
        out.append(
            {
                "source": key,
                "title": REGISTRY[key].title,
                "status": run["status"] if run else "never",
                "finished_at": run["finished_at"] if run else None,
                "last_read_at": snap.last_read(key),
            }
        )
    return out


@bp.get("/clients/<int:tenant_id>")
@needs("api.tokens", kind="staff")
def client(tenant_id: int):
    """One client: what the list of clients says about it, then its grade and figures in detail, its data sources,
    findings and what needs attention first, each only where the person opens it there."""
    t = tenant_or_404(tenant_id)
    row = rollup_row(g.db, t, cached=True)
    review = rollups.review_rollup(g.db, [t], datetime.now(UTC), cached=True, built={t["id"]: row})
    capability = {c.key: across.column_capability(review, c) for c in review.columns}
    details = []
    for key, kpi in row["kpis"].items():
        if not can(capability.get(key, "reports.security"), t["id"]):
            continue
        money = key == "waste"
        details.append(
            {
                "key": FIGURES.get(key, key),
                "label": kpi.label,
                "value": _figure(rollups.Column(key, kpi.label, "money"), kpi.value, review.currency)
                if money
                else cell(kpi.value),
                "previous": cell(kpi.previous),
                "change": cell(kpi.delta),
                "unit": kpi.unit or None,
                "better": None if kpi.better == "none" else kpi.better,
                "note": kpi.note or None,
            }
        )
    summary = grades.rows(g.db, [t])[t["id"]] if can("reports.security", t["id"]) else None
    data = {
        **_summary(t, review, review.rows[0], {t["id"]: summary.letter} if summary else {}),
        "figure_details": details,
        "data_sources": _sources(t),
        "links": {},
    }
    if summary:
        data["grade_details"] = {
            "letter": summary.letter,
            "reason": summary.reason or None,
            "partial": summary.partial,
            "parts": [{"key": k, "title": title, "grade": letter} for k, title, letter in summary.parts],
            "trend": {
                "direction": summary.trend.direction,
                "previous": summary.trend.previous,
                "since": summary.trend.month.isoformat() if summary.trend.month else None,
                "text": summary.trend.text,
            }
            if summary.trend
            else None,
        }
        # Null, with the reason, when no check could run or most couldn't: 0 would say the client is clean.
        checked, found = row.get("checked", 1), open_counts(row)
        data["findings"] = {
            "open": found and {s: found.get(s) for s in row["counts"]},
            "new_4_weeks": row["new"] if checked and (row["new"] or not mostly_unchecked(row)) else None,
            "fixed_4_weeks": row["resolved"] if checked or row["resolved"] else None,
            "note": checks_note(row) or None,
        }
        data["needs_attention"] = _attention(t)
        data["links"]["findings"] = url_for("api.findings", tenant_id=t["id"])
        data["links"]["evidence"] = url_for("api.evidence", tenant_id=t["id"])
    if can("reports.changes", t["id"]):
        data["links"]["changes"] = url_for("api.changes", tenant_id=t["id"])
    data["links"]["reports"] = url_for("api.client_reports", tenant_id=t["id"])
    return _json({"data": data})


# -- Findings -------------------------------------------------------------------------------------------------

STATUSES = ("open", "accepted", "resolved")


def _finding(f, now: datetime, names: dict[int, str]) -> dict:
    rule = RULE_BY_KEY.get(f["rule_key"])
    if f["resolved_at"]:
        status = "resolved"
    elif findings_report.is_accepted(f, now):
        status = "accepted"
    else:
        status = "open"
    out = {
        "id": f["id"],
        "check": f["rule_key"],
        "title": rule.title if rule else f["rule_key"],
        "problem": rule.problem if rule else f["rule_key"],
        "category": rule.category if rule else None,
        "severity": f["severity"],
        "subject": f["subject"],
        "detail": f["detail"],
        "status": status,
        "first_seen": f["first_seen"],
        "last_seen": f["last_seen"],
        "reopened_at": f["reopened_at"],
        "resolved_at": f["resolved_at"],
        # The team's own note, for whoever keeps them on this client, as on the finding's page.
        "team_note": (f["note"] or None) if can("findings.manage", f["tenant_id"]) else None,
        "handed_to": names.get(f["handed_to"]) if f["handed_to"] else None,
        "portal_url": _portal("reports.finding", tenant_id=f["tenant_id"], finding_id=f["id"]),
    }
    if f["accepted_at"]:
        out["accepted"] = {
            "by": f["accepted_by"],
            "at": f["accepted_at"],
            "until": f["accepted_until"],
            "note": f["accepted_note"] or None,
        }
    return out


@bp.get("/clients/<int:tenant_id>/findings")
@needs("api.tokens", "export", "reports.security", kind="staff")
def findings(tenant_id: int):
    """A client's findings, worst first: open ones by default, or ``status=accepted|resolved``, and
    ``severity=`` to keep one."""
    t = tenant_or_404(tenant_id)
    status = _args().get("status", "open")
    if status not in STATUSES:
        fail(400, "bad_status", "status is open, accepted or resolved.")
    severity = _args().get("severity")
    if severity is not None and severity not in SEVERITY_RANK:
        fail(400, "bad_severity", f"severity is one of {', '.join(SEVERITY_RANK)}.")
    now = datetime.now(UTC)
    rows = g.db.execute("SELECT * FROM findings WHERE tenant_id = ?", (t["id"],)).fetchall()
    if status == "resolved":
        rows = [f for f in rows if f["resolved_at"]]
    else:
        rows = [
            f for f in rows if not f["resolved_at"] and findings_report.is_accepted(f, now) == (status == "accepted")
        ]
    if severity:
        rows = [f for f in rows if f["severity"] == severity]
    rows.sort(key=lambda f: (SEVERITY_RANK.get(f["severity"], 9), f["rule_key"], f["id"]))
    held = {f["handed_to"] for f in rows if f["handed_to"]}
    names = {}
    if held:
        marks = ",".join("?" * len(held))
        names = {
            r["id"]: r["username"]
            for r in g.db.execute(f"SELECT id, username FROM users WHERE id IN ({marks})", tuple(held))
        }
    # An empty list from a client no check could run for isn't a clean client: say so, as the summary does.
    note = checks_note(rollup_row(g.db, t, cached=True)) or None
    return _page(rows, lambda f: _finding(f, now, names), client=_client(t), note=note)


# -- Detail reports -------------------------------------------------------------------------------------------


def _catalogue(tenant_id: int | None) -> list[dict]:
    out = []
    hide = hidden_reports(tenant_id)
    for group in data_reports.by_area(hide):
        for key, title, description in group.reports:
            if not can(report_capability(key), tenant_id):
                continue
            out.append(
                {
                    "key": key,
                    "title": title,
                    "description": description,
                    "area": {"key": group.key, "title": group.title},
                    "parts": _parts(key, tenant_id),
                    "part_of": _part_of(key, hide),
                }
            )
    return out


@bp.get("/reports")
@needs("api.tokens", kind="staff")
def reports():
    """Every detail report this person opens on some client, under its area."""
    return _page(_catalogue(None))


@bp.get("/clients/<int:tenant_id>/reports")
@needs("api.tokens", kind="staff")
def client_reports(tenant_id: int):
    """The detail reports this person opens on this client."""
    t = tenant_or_404(tenant_id)
    items = [{**r, "url": url_for("api.report", tenant_id=t["id"], key=r["key"])} for r in _catalogue(t["id"])]
    return _page(items, client=_client(t))


def _parts(key: str, tenant_id: int | None = None) -> list[dict]:
    """The reports this one's page shows too. A script that reads one doesn't start passing on the others by itself: it
    asks for each by its own key, or for them all with ``parts=all``."""
    hide = hidden_reports(tenant_id)
    return [
        {"key": k, "title": registry.DECLARED[k].heading}
        for k in registry.parts_of(key)
        if k not in hide and can(report_capability(k), tenant_id)
    ]


def _part_of(key: str, hide: frozenset[str]) -> str | None:
    """The report whose page shows this one. It keeps its own entry in the lists while its key works: a script that
    reads every report listed would otherwise stop reading it without a word."""
    main = registry.listed_as(key, hide)
    return main if main != key else None


def _figures(report) -> list[dict]:
    """A report's headline figures. ``key`` stays the same when a figure is given a clearer name on the page."""
    return [
        {
            "key": views.slug(kept_as(report.key, f.label)).replace("-", "_"),
            "label": f.label,
            "value": cell(f.value),
            "note": f.foot or None,
            "tone": f.tone,
        }
        for f in [*report.tiles, *report.highlights]
    ]


def _table(section: data_reports.Section, key: str, number: int, limit: int, start: int, absent: list[str]) -> dict:
    """One table of a report: its columns, a page of its rows (each a column name to value object) and the link to
    the next. Every table has its flag column, and any this client has nothing for (``absent``), so a table has the
    same columns for every client."""
    flag = section.flag_name if section.flag_name not in section.columns else "flag"
    flags = section.flags or [None] * len(section.rows)
    rows = [
        {
            **{name: cell(v) for name, v in zip(section.columns, values, strict=False)},
            **dict.fromkeys(absent),
            flag: mark,
        }
        for values, mark in list(zip(section.rows, flags, strict=False))[start : start + limit]
    ]
    more = start + limit < len(section.rows)
    return {
        "key": key,
        "number": number,
        "title": section.title,
        "intro": section.intro or None,
        "columns": [flag, *section.columns, *absent],
        "rows": rows,
        "rows_total": len(section.rows),
        "next": _link(table=key, cursor=cursor(start + limit)) if more else None,
        "empty": section.empty if not section.rows else None,
    }


CAN_ADD = "It has to be in a report you can open for this client, about the same people or things as the table's rows."


def _check_view(report) -> None:
    """Refuse a filter, sort or other part of a view that can't be read, or that keeps rows by a table or column this
    report doesn't have. The page passes over one, and a tool would take every row for the rows it asked for. Which
    columns show, and in what order, only changes the look, so a view may name one that isn't there."""
    columns = {
        table: {views.FLAG, *views.column_slugs(section), views.WHO, views.MOVED}
        for table, section in zip(views.table_slugs(report), report.sections, strict=True)
    }
    for name, raw in _args().items(multi=True):
        if name not in views.PARAMS:
            continue
        part = views.View.parse([(name, raw)])
        if not part:
            fail(400, "bad_view", f"That {name} can't be read. Copy one from the report's page in the portal.")
        if report.unavailable or name in ("hide", "show", "omit", "order", "by", "count"):
            continue
        named = [*part.filters, *part.excluded, *part.ages, *((table, c) for table, (c, _) in part.sorts.items())]
        for table in part.tables():
            if table not in columns:
                fail(400, "bad_view", f"{name} names a table this report doesn't have. It has {', '.join(columns)}.")
        for table, asked in part.borrowed.items():
            if any(views.borrowed_slug(*b) not in columns[table] for b in asked):
                fail(400, "bad_view", "with names a column that can't be added. " + CAN_ADD)
        for table, column in named:
            if column not in columns[table]:
                has = ", ".join(sorted(columns[table]))
                fail(400, "bad_view", f"{name} names a column that table doesn't have. It has {has}.")


def _part(report) -> dict:
    """A report that's in another one's answer (``data_reports.build_joined``): what isn't in its tables, which are
    with the others and say whose they are."""
    return {
        "key": report.key,
        "title": report.heading,
        "unavailable": report.unavailable,
        "notice": report.notice or None,
        "notes": report.notes,
        "footnote": report.footnote or None,
        "figures": _figures(report),
    }


def _answer(report) -> dict | None:
    """What the report says, for the few that say something (``reports.answers``): its sentences as text, and each
    number in them with the tables it counts and the view that keeps to those rows ("" for every row of them)."""
    if report.answer is None:
        return None
    keys = dict(zip([s.title for s in report.sections], views.table_slugs(report), strict=True))
    counts = [p for p in (*report.answer.first, *report.answer.then) if p.rows]
    return {
        "text": report.answer.text,
        "counts": [
            {
                "text": p.text,
                "tables": list(dict.fromkeys(keys[r.table] for r in p.rows)),
                "query": views.part_view(report, p)[0].query(),
            }
            for p in counts
        ],
    }


def _report(report, view: views.View, extra: dict | None = None, notes: tuple[str, ...] = ()) -> Response:
    """A built report with ``view`` applied, as JSON: its figures and tables, and ``notes`` before its own.
    ``?table=<key or number>`` pages through one table (``next`` links carry it); without it every table shows its
    first ``limit`` rows."""
    shaped = views.apply(report, view)
    limit = _limit()
    omitted = views.left_out(report, view)
    kept = [(k, s) for k, s in zip(views.table_slugs(report), report.sections, strict=True) if k not in omitted]
    keys = [key for key, _ in kept]
    raw = _args().get("table")
    asked = raw
    if raw is not None and raw.isdecimal() and len(raw) <= 18 and 1 <= int(raw) <= len(keys):
        asked = keys[int(raw) - 1]
    if raw is not None and asked not in keys:
        fail(400, "bad_table", f"table is a table's key, or a number from 1 to {len(keys)}.")
    if raw is None and _args().get("cursor"):
        fail(400, "bad_cursor", "A cursor pages through one table: send the table it came with.")
    tables = []
    for number, ((key, whole), section) in enumerate(zip(kept, shaped.sections, strict=True), start=1):
        if raw is not None and key != asked:
            continue
        start = offset() if raw is not None else 0
        absent = [c for c in whole.absent if (key, views.slug(c)) not in view.hidden]
        table = _table(section, key, number, limit, start, absent)
        if "parts" in (extra or {}):  # a report that can hold others: whose table it is
            table["part"] = section.part or None
        tables.append(table)
    return _json(
        {
            "data": {
                "key": report.key,
                "title": report.title,
                "description": report.description,
                "generated_at": _iso(report.generated_at),
                "unavailable": report.unavailable,
                "notice": report.notice or None,
                "notes": [*notes, *report.notes],
                "footnote": report.footnote or None,
                "sources": [{"title": title, "collected_at": at} for title, at in report.sources],
                "figures": _figures(report),
                "view": {"query": view.query(), "filters": list(shaped.filtered)},
                "tables": tables,
                **(extra or {}),
            }
        }
    )


@bp.get("/clients/<int:tenant_id>/reports/<key>")
@needs("api.tokens", "export", kind="staff", also=by_report)
def report(tenant_id: int, key: str):
    """A detail report for one client, with the view the page would show: the query's own (the page's ``f=``,
    ``sort=``, ``hide=`` ... parts), else the team default unless ``default=off``. ``on=<yyyy-mm-dd>`` shows the
    report as it was that day, and ``parts=all`` adds the reports shown on its page."""
    t = tenant_or_404(tenant_id)
    if not exists(key, t["id"]):
        fail(404, *ERRORS[404])
    require(*by_report(key), tenant_id=t["id"])
    day = as_of.day(g.db, t["id"], _date("on"))
    asked = _args().get("parts")
    if asked not in (None, "all"):
        fail(400, "bad_parts", "parts is all, to have a report's parts in its answer.")
    built = answers.build(g.db, t, key, as_of=day.as_of, opens=opens_on(t["id"]), parts=bool(asked))
    chosen = defaults.chosen(g.db, key, _args(), [p.key for p in built.joined])
    built = lending.added(t, built, chosen.view, day.as_of)
    _check_view(built)
    return _report(
        built,
        chosen.view,
        {
            "answer": _answer(built),
            "parts": [_part(p) for p in built.joined]
            or [p | {"url": url_for("api.report", tenant_id=t["id"], key=p["key"])} for p in _parts(key, t["id"])],
            "client": _client(t),
            "on": day.on.isoformat() if day.on else None,
            "team_default": chosen.applied,
            "portal_url": _portal("reports.data_report", tenant_id=t["id"], key=key),
        },
        (day.note,) if day.note else (),
    )


# -- What changed ---------------------------------------------------------------------------------------------


def _row_change(change: month_changes.RowChange, table: str) -> dict:
    return {
        "table": table,
        "kind": change.kind,
        "subject": change.subject,
        "detail": change.detail,
        "differences": [{"column": c, "before": cell(b), "after": cell(a)} for c, b, a in change.diffs],
    }


def _brief(f) -> dict:
    rule = RULE_BY_KEY.get(f["rule_key"])
    return {
        "id": f["id"],
        "check": f["rule_key"],
        "title": rule.title if rule else f["rule_key"],
        "problem": rule.problem if rule else f["rule_key"],
        "severity": f["severity"],
        "subject": f["subject"],
        "first_seen": f["first_seen"],
        "resolved_at": f["resolved_at"],
    }


@bp.get("/clients/<int:tenant_id>/changes")
@needs("api.tokens", "export", "reports.changes", kind="staff")
def changes(tenant_id: int):
    """What changed in a client's Microsoft 365: over ``days=7|30|90`` (30 by default), or ``from=`` to ``to=``
    (dates). Only what the person opens there: each report's changes need that report, findings need
    findings. Each report lists at most ``limit`` of its changes, with how many there were and the link to the next;
    ``report=<key>`` keeps to one report. Key changes and findings are always whole."""
    t = tenant_or_404(tenant_id)
    limit = _limit()
    only = _args().get("report")
    if only is not None and only not in {r["key"] for r in _catalogue(t["id"])}:
        fail(400, "unknown_report", "There's no report with that key here. This client's reports list them.")
    if only is None and _args().get("cursor"):
        fail(400, "bad_cursor", "A cursor pages through one report's changes: send the report it came with.")
    start = offset()
    raw, first, last = _args().get("days"), _date("from"), _date("to")
    if last and not first:
        fail(400, "bad_date", "to needs from. Give both days, or days on its own.")
    if raw is not None and first:
        fail(400, "bad_days", "Give days, or from and to, not both.")
    period = as_of.period(g.db, t["id"], first, last)
    if period is None:
        if raw is not None and (not raw.isdecimal() or len(raw) > 18 or int(raw) not in month_changes.PERIODS):
            fail(400, "bad_days", f"days is one of {', '.join(str(d) for d in month_changes.PERIODS)}.")
        days = int(raw) if raw else month_changes.DEFAULT_DAYS
        built = month_changes.build(g.db, t, days)
    else:
        days = None
        built = month_changes.build(g.db, t, since=period.since, until=period.until)
    tc = month_changes.only(built, opens_on(t["id"]))
    reports_out = []
    for r in tc.reports:
        if (not r.count and not r.note) or (only is not None and r.key != only):
            continue
        rows = [_row_change(c, s.title) for s in r.sections for c in s.changes]
        reports_out.append(
            {
                "key": r.key,
                "title": r.title,
                "note": r.note or None,
                "changes": rows[start : start + limit],
                "changes_total": len(rows),
                "next": _link(report=r.key, cursor=cursor(start + limit)) if start + limit < len(rows) else None,
            }
        )
    data = {
        "client": _client(t),
        "since": _iso(tc.since),
        "until": _iso(tc.until),
        "days": days,
        "baseline": tc.baseline,
        "notes": list(tc.notes) + ([period.note] if period and period.note else []),
        "total": tc.total,
        "summary": said_once.text(said_once.sentences(tc.key_changes)) or None,
        "figures": [
            {
                "key": FIGURES.get(f.key, f.key),
                "label": f.label,
                "unit": f.unit or None,
                "better": f.better,
                "before": cell(f.before),
                "after": cell(f.after),
                "change": cell(f.delta),
            }
            for f in tc.figures
        ],
        "key_changes": [
            {"area": c.area, "kind": c.kind, "subject": c.subject, "detail": c.detail} for c in tc.key_changes
        ],
        "reports": reports_out,
    }
    if tc.findings_shown:
        new = said_once.on_new_things(g.db, t["id"], tc.new_findings, tc.since.strftime(month_changes.ISO))
        data["findings"] = {
            "new": [{**_brief(f), "on_something_new": f["id"] in new} for f in tc.new_findings],
            "fixed": [{**_brief(f), "how": f["resolved_how"]} for f in tc.fixed_findings],
        }
    return _json({"data": data})


# -- Evidence -------------------------------------------------------------------------------------------------


def _scheme(s: schemes.Scheme) -> dict:
    return {"key": s.key, "title": s.title, "short": s.short, "group": s.group, "strict": s.strict}


def _headline(result: schemes.SchemeResult) -> dict:
    h = result.headline
    return {"tone": h.tone, "label": h.label, "text": h.headline}


@bp.get("/clients/<int:tenant_id>/evidence")
@needs("api.tokens", "export", "reports.security", kind="staff")
def evidence(tenant_id: int):
    """Every scheme (Cyber Essentials, the insurance proposal, ISO 27001 ...) with its verdict for one client."""
    t = tenant_or_404(tenant_id)

    def show(r: schemes.SchemeResult) -> dict:
        return {
            **_scheme(r.scheme),
            "overall": _headline(r),
            "control_counts": r.counts,
            "url": url_for("api.evidence_scheme", tenant_id=t["id"], scheme=r.scheme.key),
        }

    return _page(schemes.assess_all(g.db, t), show, client=_client(t))


def _control(c: schemes.ControlResult) -> dict:
    return {
        "key": c.control.key,
        "ref": c.control.ref,
        "title": c.control.title,
        "requirement": c.control.requirement,
        "verdict": c.verdict,
        "evidence": list(c.evidence),
        "gaps": list(c.gaps),
        "figures": [{"label": label, "value": value} for label, value in c.figures],
        "fix": c.fix or None,
        "reason": c.reason or None,
        "report": c.control.report or None,
    }


@bp.get("/clients/<int:tenant_id>/evidence/<scheme>")
@needs("api.tokens", "export", "reports.security", kind="staff")
def evidence_scheme(tenant_id: int, scheme: str):
    """One scheme's verdict for a client, control by control; ``since=1m|3m|12m`` or a date adds how the
    verdicts moved since then, as ``comparison``."""
    t = tenant_or_404(tenant_id)
    if scheme not in schemes.SCHEMES:
        fail(404, *ERRORS[404])
    since = _args().get("since")
    if since not in SINCE:
        _date("since", f"{', '.join(SINCE)} or ")
    r = schemes.assess(g.db, t, scheme, since=since_day(since))
    data = {
        "client": _client(t),
        "scheme": _scheme(r.scheme),
        "generated_at": _iso(r.generated_at),
        "oldest_data": r.oldest_data,
        "overall": _headline(r),
        "control_counts": r.counts,
        "themes": [
            {
                "key": th.theme.key,
                "title": th.theme.title,
                "verdict": th.verdict,
                "controls": [_control(c) for c in th.controls],
            }
            for th in r.themes
        ],
        # What the scheme asks for and nobody checked, so that the counts above aren't taken for all of it.
        "not_read": [{"title": s.title, "area": s.area, "reason": s.why, "where": s.where} for s in r.scheme.unread],
        "not_applicable": [
            {"key": c.control.key, "title": c.control.title, "reason": c.reason} for c in r.nothing_here
        ],
        "portal_url": _portal("evidence.scheme_page", tenant_id=t["id"], scheme=scheme),
    }
    if r.since is not None:
        data["comparison"] = {
            "since": _iso(r.since.since),
            "available": r.since.available,
            "note": r.since.note or r.since.caveat or None,
            "changes": [
                {
                    "control": c.control.key,
                    "title": c.control.title,
                    "before": c.before,
                    "after": c.after,
                    "better": c.better,
                }
                for c in r.since.changes
            ],
        }
    return _json({"data": data})


# -- Across clients -------------------------------------------------------------------------------------------


@bp.get("/across")
@needs("api.tokens", "clients.compare", kind="staff")
def across_index():
    """The reports this person compares across clients: the monthly review, insurance evidence and every
    detail report they open somewhere."""
    hide = hidden_reports()
    items = [
        {
            "key": k,
            "title": title,
            "url": url_for("api.across_rollup", key=k),
            "parts": _parts(k),
            "part_of": _part_of(k, hide),
        }
        for k, title in rollups.available()
        if k not in hide and can(across._rollup_capability(k))
    ]
    return _page(items)


def _column_names(data: rollups.Rollup) -> dict[str, str]:
    """Each column's name in the API by its key in the app, which for a detail report's headline figure or table is
    the words on the page."""
    names: dict[str, str] = {}
    labels = {c.key: c.key.removeprefix("c:") for c in data.columns}
    # One that was called something else first, so nothing else takes the name it had
    for column in sorted(data.columns, key=lambda c: kept_as(data.key, labels[c.key]) == labels[c.key]):
        name = FIGURES.get(column.key) or views.slug(kept_as(data.key, labels[column.key])).replace("-", "_")
        while name in names.values():  # two labels that differ only in their signs
            name += "_2"
        names[column.key] = name
    return names


def _kind(column: rollups.Column, rows: list[rollups.RollupRow]) -> str:
    """What a column holds. A headline figure can be anything, so by its values: a column of numbers may still say
    "Not known" for one client."""
    values = [r.values.get(column.key) for r in rows] if column.kind == "text" else []
    if any(isinstance(v, Money) for v in values):
        return "money"
    if any(isinstance(v, int | float) and not isinstance(v, bool) for v in values):
        return "number"
    return KINDS.get(column.kind, column.kind)


@bp.get("/across/<key>")
@needs("api.tokens", "export", "clients.compare", kind="staff", also=across._by_rollup)
def across_rollup(key: str):
    """One report's figures for every client this person sees (``?group=`` for one group), worst first, as All
    clients shows them: a column's figures only for clients where the person opens its report."""
    if key not in dict(rollups.available()) or key in hidden_reports():
        fail(404, *ERRORS[404])
    need_also(*across._by_rollup(key))  # so the clients listed leave out those where it's taken away
    tenants = _tenants()
    if key in DECLARED and DECLARED[key].shown is not None:
        tenants = [t for t in tenants if key not in data_reports.hidden(g.db, t)]
    data = since.add(
        rollups.build(g.db, tenants, key, opens=opens_on), g.db, tenants, opens_on, wait=across.CHANGES_WAIT
    )
    capability = {c.key: across.column_capability(data, c) for c in data.columns}
    columns = [c for c in data.columns if can(capability[c.key])]
    names = _column_names(data)

    def show(row: rollups.RollupRow) -> dict:
        tid = row.tenant["id"]
        opened = [c for c in columns if can(capability[c.key], tid)]
        return {
            "client": _client(row.tenant),
            "values": {names[c.key]: _figure(c, row.values.get(c.key), data.currency) for c in opened},
            "changes": {names[c.key]: cell(row.deltas[c.key]) for c in opened if c.key in row.deltas},
            # Which checks couldn't run isn't for somebody who can't open them, as on the page.
            "note": row.note or (row.partly if key != "review" or can("reports.security", tid) else "") or None,
        }

    return _page(
        data.rows,
        show,
        report={
            "key": data.key,
            "title": data.title,
            "description": data.description,
            "generated_at": _iso(data.generated_at),
            "footnote": data.footnote or None,
            "columns": [
                {
                    "key": names[c.key],
                    "label": c.label,
                    "kind": _kind(c, data.rows),
                    "better": c.better,
                    "hint": c.hint or None,
                }
                for c in columns
            ],
        },
    )


def _coming(item: upcoming.Item) -> str:
    """Which of ``COMING`` counts it: what's to act on now, then by the days left."""
    if item.window == upcoming.NOW:
        return "now"
    if item.days is None:
        return "no_date"
    return next(
        (key for most, key in ((7, "days_0_to_7"), (30, "days_8_to_30"), (60, "days_31_to_60")) if item.days <= most),
        "days_61_to_90",
    )


@bp.get("/upcoming")
@needs("api.tokens", "export", "clients.compare", "reports.tenant", kind="staff")
def coming_up():
    """Coming up: what falls due in the next 90 days across the clients this person sees, as the page's table
    (renewals, trials, app secrets and certificates, full mailboxes, accepted risks to review)."""
    up = upcoming.collect(g.db, _tenants(), ours=can("settings.manage"))
    built = upcoming.report(up)
    _check_view(built)
    return _report(
        built,
        views.View.parse(_args()),
        {
            "counts": {key: sum(_coming(i) == key for i in up.items) for key in COMING},
            "clients_total": up.tenants,
            "not_read": [{"client": _client(t), "reason": why} for t, why in up.without],
            "portal_url": _portal("upcoming.index"),
        },
    )
