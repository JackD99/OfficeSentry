"""What people build on doesn't change under them: the read-only API, the assistants' tools and the alert webhook.

``officesentry/api/promise.json`` lists every address, parameter, field and type, and ``docs/api.md`` says what is
promised about them. These tests ask for every answer over HTTP and fail when something on the list is
missing, has another type, or was added without being listed.

Adding to an answer is fine: add the field to the list as well, or as "not promised". Taking something off the list, or
changing a type on it, breaks other people's tools, and so waits for a new major version.
"""

import json
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import responses

from officesentry import activity_alerts, alerts, grades, store, tenant_groups, upcoming
from officesentry.api import spec, tokens
from officesentry.checks import SEVERITY_RANK
from officesentry.mcp import tools
from officesentry.reports import data_reports, registry, rollups, schemes
from officesentry.times import ISO
from officesentry.web import api
from tests.conftest import make_user
from tests.seed import SKUS, seed_tenant
from tests.test_alerts import HOOK, add_run, configure, public_dns  # noqa: F401 (a fixture)
from tests.test_api import BASE, issue
from tests.test_collectors import USERS
from tests.test_identity_reports import price
from tests.test_risky_users import P2_SKUS

PROMISE = spec.PROMISE
ANSWERS = PROMISE["answers"]
NOT_PROMISED = "not promised"
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
DATE = re.compile(r"\d{4}-\d\d-\d\d")
# What a cell that isn't one value holds: money, a link, or a count for each severity.
CELL_OBJECTS = ({"amount", "currency"}, {"amount", "currency", "note"}, {"text", "url"}, set(SEVERITY_RANK))
ANY_ALERT = set.intersection(*(set(fields) for fields in PROMISE["webhook"].values()))  # what every alert carries
# Fields always null in one answer, because the code that builds it also builds others where they aren't.
ALWAYS_NULL = {
    "/upcoming": {
        "data.unavailable",
        "data.notice",
        "data.footnote",
        "data.sources[].title",
        "data.sources[].collected_at",
    },
}


# -- Comparing an answer with the list ----------------------------------------------------------------------


def _is(value, kind: str) -> bool:
    if kind.startswith(("list of ", "map of ")):
        inner = kind.split(" of ", 1)[1]
        holds = isinstance(value, list if kind.startswith("list") else dict)
        return holds and all(_is(v, inner) for v in (value if isinstance(value, list) else value.values()))
    match kind:
        case "null":
            return value is None
        case "string":
            return isinstance(value, str)
        case "time":
            return isinstance(value, str) and bool(TIME.fullmatch(value))
        case "date":
            return isinstance(value, str) and bool(DATE.fullmatch(value))
        case "boolean":
            return isinstance(value, bool)
        case "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        case "number":
            return isinstance(value, int | float) and not isinstance(value, bool)
        case "object":
            return isinstance(value, dict)
        case "list":
            return isinstance(value, list)
        case "cell":
            if isinstance(value, list):
                return all(isinstance(v, str | int | float) for v in value)
            if isinstance(value, dict):
                return set(value) in CELL_OBJECTS
            return value is None or isinstance(value, str | int | float)
    raise AssertionError(f"officesentry/api/promise.json has a type this test doesn't know: {kind}")


class Listed:
    """One answer's fields as the list has them, and which of their types the answers so far have shown."""

    def __init__(self, fields: dict[str, str]):
        self.fields = fields
        self.children = defaultdict(set)
        for path in fields:
            parent, _, name = path.rpartition(".")
            self.children[parent].add(name)
        self.shown = set()

    def kinds(self, path: str) -> list[str]:
        return self.fields[path].removesuffix("?").split("|")

    def problems(self, value, path: str = "") -> list[str]:
        """Where ``value`` differs from the list, in words. ``path`` is "" for the whole answer."""
        if path in self.fields:
            if self.fields[path] == NOT_PROMISED:
                return []
            match = next((k for k in self.kinds(path) if _is(value, k)), None)
            if match is None:
                return [f"{path} is {json.dumps(value)[:80]}, and the list says {self.fields[path]}"]
            self.shown.add((path, match))
        if isinstance(value, list) and f"{path}[]" in self.children:
            return [p for v in value for p in self.problems(v, f"{path}[]")]
        if not isinstance(value, dict) or path not in self.children:
            return []
        found, listed = [], self.children[path]
        prefix = f"{path}." if path else ""
        for name in sorted(listed - set(value)):
            if not self.fields[prefix + name].endswith("?"):
                found.append(f"{prefix}{name} is gone")
        for name, inner in value.items():
            if name not in listed:
                found.append(f"{prefix}{name} is new: add it to officesentry/api/promise.json")
            else:
                found += self.problems(inner, prefix + name)
        return found

    def unseen(self) -> list[str]:
        """The listed fields no answer had a value in, so nothing here would notice their type changing."""
        return [
            path
            for path, kind in self.fields.items()
            if kind != NOT_PROMISED and not any((path, k) in self.shown for k in self.kinds(path) if k != "null")
        ]


# -- Clients to ask about --------------------------------------------------------------------------------------


@pytest.fixture
def asked(client, db, two_tenants, connection_id, monkeypatch):
    """Answers to the API's questions, for a client with something in every field, one with no data at all and one
    that only has its licences."""
    alpha, bravo = two_tenants
    now = datetime.now(UTC)

    def ago(days: int) -> str:
        return (now - timedelta(days=days)).strftime(ISO)

    then = ago(60)
    seed_tenant(db, alpha, users=USERS[:1])  # so its reports have changes, some more than one
    db.execute("UPDATE runs SET created_at = ?, started_at = ?, finished_at = ?", (then, then, then))
    db.execute("UPDATE state_runs SET finished_at = ?", (then,))
    db.execute("UPDATE metrics SET captured_at = ?", (then,))
    db.execute("UPDATE findings SET first_seen = ?, last_seen = ?", (then, then))
    seed_tenant(db, alpha)
    partial = store.create_tenant(db, "Charlie LLP", "charlie.onmicrosoft.com", connection_id)
    seed_tenant(db, partial)
    db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector != 'tenant_profile'", (partial,))
    owner = make_user(db, "manager")
    for name, category in (("Healthcare", "Sector"), ("Everyone", "")):
        group = tenant_groups.create(db, {"name": name, "category": category, "description": ""}, "manager")
        tenant_groups.set_members(db, group, [alpha])
    today, later = ago(0), ago(-90)
    ids = [r[0] for r in db.execute("SELECT id FROM findings WHERE resolved_at IS NULL ORDER BY id LIMIT 4")]
    db.execute(
        "UPDATE findings SET reopened_at = ?, note = 'Asked them', handed_to = ? WHERE id = ?", (then, owner, ids[0])
    )
    db.execute(
        "UPDATE findings SET accepted_at = ?, accepted_by = 'manager', accepted_until = ?, accepted_note = 'Agreed'"
        " WHERE id = ?",
        (today, later, ids[1]),
    )
    db.execute("UPDATE findings SET resolved_at = ?, resolved_how = 'put_right' WHERE id = ?", (today, ids[2]))
    db.execute("UPDATE findings SET first_seen = ?, resolved_at = ? WHERE id = ?", (ago(5), today, ids[3]))
    for sku in SKUS:
        price(db, sku["skuPartNumber"], 10)
    grades.rows(db, [store.get_tenant(db, alpha)])
    _, header = issue(db, owner)
    monkeypatch.setattr(upcoming, "COLLECTED", (*upcoming.COLLECTED, ("Broken", None)))  # so something isn't read
    monkeypatch.setattr(tokens, "spend", lambda *_: None)  # more questions than a token may ask in a minute

    def ask(path: str, status: int = 200):
        resp = client.get(BASE + path, headers=header)
        assert resp.status_code == status, (path, resp.text[:300])
        return resp.json

    ask.alpha, ask.bravo, ask.partial = alpha, bravo, partial
    return ask


def test_every_answer(asked, db, connection_id):
    a, b = f"/clients/{asked.alpha}", f"/clients/{asked.bravo}"
    first_day = store.create_tenant(db, "Delta LLP", "delta.onmicrosoft.com", connection_id)
    seed_tenant(db, first_day, skus=P2_SKUS)  # one collection, and Entra ID P2

    def day(ago: int) -> str:
        return (datetime.now(UTC) - timedelta(days=ago)).strftime("%Y-%m-%d")

    asks = {
        "/me": ["/me"],
        "/groups": ["/groups", "/groups?limit=1"],
        "/clients": ["/clients", "/clients?limit=1"],
        "/clients/{client_id}": [a, b, f"/clients/{asked.partial}"],
        "/clients/{client_id}/findings": [f"{x}/findings{q}" for x in (a, b) for q in ("", "?limit=1")]
        + [f"{a}/findings?status={s}" for s in ("accepted", "resolved")],
        "/reports": ["/reports", "/reports?limit=1"],
        "/clients/{client_id}/reports": [f"{a}/reports", f"{a}/reports?limit=1"],
        "/clients/{client_id}/reports/{key}": [
            *(f"{a}/reports/{r['key']}?limit=500" for r in asked(f"{a}/reports?limit=500")["data"]),
            f"{a}/reports/mfa?limit=1",
            f"{a}/reports/mfa?on={day(30)}",
            f"{a}/reports/licence-changes?on={day(60)}",
            f"{b}/reports/mfa",
            *(f"/clients/{first_day}/reports/{key}?parts=all" for key in ("mailbox-size", "risky-users")),
            f"{b}/reports/risky-users?parts=all",
        ],
        "/clients/{client_id}/changes": [
            f"{x}/changes{q}" for x in (a, b) for q in ("", "?days=90", "?limit=1", f"?from={day(9)}&to={day(2)}")
        ],
        "/clients/{client_id}/evidence": [f"{a}/evidence", f"{a}/evidence?limit=1", f"{b}/evidence"],
        "/clients/{client_id}/evidence/{scheme}": [
            *(f"{a}/evidence/{key}?since=1m" for key in PROMISE["schemes"]),
            f"{a}/evidence/cyber-essentials?since=12m",
            f"{b}/evidence/cyber-essentials",
        ],
        "/across": ["/across", "/across?limit=1"],
        "/across/{key}": [*(f"/across/{k}" for k in ("review", "evidence", "mfa", "licences")), "/across/mfa?limit=1"],
        "/upcoming": ["/upcoming", "/upcoming?limit=1", "/upcoming?f=coming-up/client:nobody"],
    }
    assert set(asks) == set(ANSWERS)
    problems = {}
    for name, paths in asks.items():
        listed = Listed(ANSWERS[name])
        found = [p for path in paths for p in listed.problems(asked(path))]
        unseen = [path for path in listed.unseen() if path not in ALWAYS_NULL.get(name, ())]
        found += [f"{path} was never given a value here" for path in unseen]
        if found:
            problems[name] = list(dict.fromkeys(found))
    assert not problems, json.dumps(problems, indent=1)


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda a: a.pop("total"), "total is gone"),
        (lambda a: a["data"][0].pop("severity"), "data[].severity is gone"),
        (lambda a: a["data"][0].update(id="12"), 'data[].id is "12", and the list says integer'),
        (lambda a: a["data"][0].update(first_seen="3 Sep 2026"), "data[].first_seen is"),
        (lambda a: a.update(client=None), "client is null, and the list says object"),
        (lambda a: a.update(extra=1), "extra is new"),
    ],
)
def test_a_change_to_an_answer_is_noticed(asked, change, said):
    answer = asked(f"/clients/{asked.alpha}/findings")
    listed = Listed(ANSWERS["/clients/{client_id}/findings"])
    assert not listed.problems(answer)
    change(answer)
    (problem,) = listed.problems(answer)
    assert problem.startswith(said)


# -- Addresses, parameters, errors and words --------------------------------------------------------------------


def test_openapi_describes_every_field():
    """The OpenAPI document's answers are written from the list: a type for each field, and which are always there."""
    kinds = {
        "a": "object|null?",
        "a.b": "time",
        "a.c": "list of string",
        "d": "list",
        "d[].e": "integer|null",
        "d[].f": "map of cell",
        "d[].g": "not promised",
        "d[].h": "list?",
        "d[].h[].i": "date?",
    }
    cell = {"$ref": "#/components/schemas/Cell"}
    of_h = {"type": "object", "properties": {"i": {"type": "string", "format": "date"}}}
    assert spec._schema(kinds) == {
        "type": "object",
        "required": ["d"],
        "properties": {
            "a": {
                "type": "object",
                "nullable": True,
                "required": ["b", "c"],
                "properties": {
                    "b": {"type": "string", "format": "date-time"},
                    "c": {"type": "array", "items": {"type": "string"}},
                },
            },
            "d": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["e", "f", "g"],
                    "properties": {
                        "e": {"type": "integer", "nullable": True},
                        "f": {"type": "object", "additionalProperties": cell},
                        "g": spec.TYPES[NOT_PROMISED],
                        "h": {"type": "array", "items": of_h},
                    },
                },
            },
        },
    }
    paths = spec.document("x", "")["paths"]
    for path in ANSWERS:
        answer = paths[path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        assert set(answer["properties"]) == {p for p in ANSWERS[path] if "." not in p}


def test_addresses_and_parameters():
    offered = {path: set(query.split()) for path, (_, query) in spec.ROUTES.items()}
    assert set(PROMISE["parameters"]) == set(ANSWERS) | {"/openapi.json"}
    gone = {path: sorted(set(names) - offered.get(path, set())) for path, names in PROMISE["parameters"].items()}
    assert set(PROMISE["parameters"]) <= set(offered) and not any(gone.values()), gone


def test_errors(asked, client, db, monkeypatch):
    a = f"/clients/{asked.alpha}"
    long = "f=" + "x" * 5000
    asks = {
        "bad_limit": "/clients?limit=0",
        "bad_cursor": "/clients?cursor=x",
        "bad_table": f"{a}/reports/mfa?table=99",
        "bad_view": f"{a}/reports/mfa?sort=x/y:asc",
        "bad_date": f"{a}/reports/mfa?on=yesterday",
        "bad_status": f"{a}/findings?status=x",
        "bad_severity": f"{a}/findings?severity=x",
        "bad_days": f"{a}/changes?days=5",
        "bad_parts": f"{a}/reports/mfa?parts=some",
        "unknown_group": "/clients?group=99",
        "unknown_parameter": "/clients?severty=high",
        "unknown_report": f"{a}/changes?report=x",
        "query_too_long": f"{a}/reports/mfa?{long}",
        "not_found": "/nothing",
    }
    codes, listed = PROMISE["error_codes"], Listed(PROMISE["error"])
    for code, path in asks.items():
        answer = asked(path, codes[code])
        assert answer["error"]["code"] == code and not listed.problems(answer), path
    unsigned = client.get(BASE + "/me")
    assert (unsigned.status_code, unsigned.json["error"]["code"]) == (codes["unauthorized"], "unauthorized")
    monkeypatch.setattr(tokens, "spend", lambda *_: 30)
    assert asked("/me", codes["rate_limited"])["error"]["code"] == "rate_limited"
    monkeypatch.setattr(tokens, "spend", lambda *_: None)
    monkeypatch.setattr(api, "_place", lambda: False)
    assert asked("/me", codes["busy"])["error"]["code"] == "busy"
    # The rest are the app's own answers to an API address, or need a person without access (test_api.py).
    own = {code: status for status, (code, _) in api.ERRORS.items() if code in codes}
    assert own.items() <= codes.items()


def test_words_with_a_meaning(asked):
    """The values a tool compares with. New ones may join them; none of these goes."""
    words = PROMISE["values"]
    states = {*api.STATES.values(), *api.NEUTRAL_STATES.values(), "unknown"}
    assert set(words["severity"]) <= set(SEVERITY_RANK)
    assert set(words["finding_status"]) <= set(api.STATUSES)
    assert set(words["client_state"]) <= states
    assert set(words["grade"]) <= set(grades.LETTERS)
    assert set(words["verdict"]) <= set(schemes.VERDICTS)
    sources = (
        asked(f"/clients/{asked.alpha}")["data"]["data_sources"]
        + asked(f"/clients/{asked.bravo}")["data"]["data_sources"]
    )
    assert {"succeeded", "never"} <= {s["status"] for s in sources} <= set(words["source_status"])
    changed = asked(f"/clients/{asked.alpha}/changes?days=90")["data"]
    kinds = {c["kind"] for r in changed["reports"] for c in r["changes"]} | {c["kind"] for c in changed["key_changes"]}
    assert kinds and kinds <= set(words["change_kind"])
    assert set(words["figure"]) <= set(api.FIGURES.values())
    known = {c["key"] for c in asked("/across/review")["report"]["columns"]} | {f["key"] for f in changed["figures"]}
    assert known <= set(words["figure"]) and not any("." in name for name in api.FIGURES.values())
    held = {c["kind"] for k in ("review", "evidence", "mfa") for c in asked(f"/across/{k}")["report"]["columns"]}
    assert {"number", "percent", "money", "severity", "status"} <= held <= set(words["column_kind"])


def test_reports_and_schemes_keep_their_keys():
    assert set(PROMISE["reports"]) <= set(data_reports.REPORTS)
    # A report that's on another one's page answers under its own name too, which 3.0 doesn't promise.
    assert set(PROMISE["reports_joined"]) == {k for k, d in registry.DECLARED.items() if d.part_of}
    assert not set(PROMISE["reports_joined"]) & set(PROMISE["reports"])
    assert set(PROMISE["comparisons"]) <= {key for key, _ in rollups.available()}
    assert set(PROMISE["schemes"]) <= set(schemes.SCHEMES)


def test_comparisons_keep_their_columns(asked):
    for key, names in PROMISE["comparisons"].items():
        columns = {c["key"] for c in asked(f"/across/{key}")["report"]["columns"]}
        assert set(names) <= columns, key


# -- The assistants' tools ----------------------------------------------------------------------------------------


def _takes(schema: dict):
    """An argument's type as the list has it: a word, or the fields of an object or of a list's objects."""
    if schema["type"] in ("array", "object"):
        fields = schema.get("items", schema)["properties"]
        return {name: _takes(inner) for name, inner in fields.items()}
    return "date" if schema.get("format") == "date" else schema["type"]


@pytest.mark.parametrize("name", sorted(PROMISE["tools"]))
def test_tools_keep_their_arguments(name):
    assert name in tools.BY_NAME, "a tool on the list is gone"
    tool, listed = tools.BY_NAME[name], PROMISE["tools"][name]
    now = {arg: _takes(schema) for arg, schema in tool.properties.items()}
    assert {arg: now.get(arg) for arg in listed["takes"]} == listed["takes"]
    assert set(tool.required) <= set(listed["needs"]), "an argument that could be left out is needed now"


def test_every_tool_is_listed():
    assert set(tools.BY_NAME) == set(PROMISE["tools"])


# -- The alert webhook ----------------------------------------------------------------------------------------------


def test_the_webhooks_example_in_the_guide():
    """The example has every field a new-findings alert carries, of the types it carries them in."""
    guide = (Path(__file__).parents[1] / "docs" / "alerts.md").read_text(encoding="utf-8")
    example = json.loads(re.search(r"## What a Generic JSON alert holds.*?```json\n(.*?)```", guide, re.S)[1])
    listed = Listed(PROMISE["webhook"][example["event"]])
    assert not listed.problems(example) + listed.unseen()
    table = guide.partition("## What a Generic JSON alert holds")[2].partition("## Signed")[0]
    assert all(f"`{event}`" in table for event in PROMISE["webhook"])


@responses.activate
def test_the_webhook(cfg, db, vault, two_tenants):
    """What each kind of alert posts, signed, as a receiver gets it."""
    alpha, _ = two_tenants
    tenant, alerting = store.get_tenant(db, alpha), alerts.Alerting("https://portal.example", vault)
    configure(db, vault, fmt="generic", recovery=True, secret="a signing secret of its own")
    responses.post(HOOK)
    seed_tenant(db, alpha)
    ids = [r[0] for r in db.execute("SELECT id FROM findings")]
    alerts.after_sync(db, alerting, tenant, {"opened": ids})
    add_run(db, alpha, "succeeded", collector="users")
    alerts.after_run(db, alerting, add_run(db, alpha, "failed", collector="users", error="boom"), "failed")
    alerts.after_run(db, alerting, add_run(db, alpha, "succeeded", collector="users"), "succeeded")
    event = {
        "_id": "e1",
        "result": "success",
        "kind": "role_grant",
        "activity": "Add member to role",
        "detail": "Global Administrator",
        "time": "2026-12-01T09:30:00Z",
        "actor": "ann@example.com",
        "ip": "192.0.2.1",
        "targets": ["bob@example.com"],
    }
    made = activity_alerts.message("https://portal.example", tenant, [activity_alerts.match(event, {})])
    alerts.deliver(db, alerting, made)
    system = alerts.Message("system.backup", "Backup failed", "Look at it.", "https://portal.example", severity="high")
    alerts.deliver(db, alerting, system)

    posted = {}
    for call in responses.calls:
        assert set(PROMISE["webhook_headers"]) <= set(call.request.headers)
        body = json.loads(call.request.body)
        posted[body["event"]] = body
    listed = {event: Listed(fields) for event, fields in PROMISE["webhook"].items()}
    problems = {event: fields.problems(posted[event]) + fields.unseen() for event, fields in listed.items()}
    assert not any(problems.values()), json.dumps(problems, indent=1)
    # An alert about Office Sentry itself has the same fields round it, and no client.
    assert {k for k in ANY_ALERT if "." not in k} <= set(posted["system.backup"])
    assert posted["system.backup"]["tenant"] is None
