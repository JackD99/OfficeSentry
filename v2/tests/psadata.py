"""Stand-ins for ConnectWise PSA's and HaloPSA's APIs, answering HTTP requests as the vendors' documentation says they
do (ConnectWise's API definition 2026.11, Halo's api.usehalo.com). Nobody has tried them against a real account.

Each keeps the tickets it was sent, so a test can lose an answer after the ticket was made. ``fail`` takes what to
answer instead for the next request that matches: a status and a body, or an exception; ``after`` does the request
first.
"""

from __future__ import annotations

import base64
import json
import re
from urllib.parse import parse_qs, urlsplit

import responses


class Service:
    host = ""

    def __init__(self):
        self.companies: dict[int, tuple[str, bool]] = {}  # name, and whether it's active
        self.tickets: dict[int, dict] = {}
        self.notes: list[dict] = []
        self.requests: list[tuple[str, str]] = []
        self._failing: list[tuple[str, str, object, bool]] = []
        everything = re.compile(rf"https://{re.escape(self.host)}/.*")
        responses.add_callback("GET", everything, self._answer)
        responses.add_callback("POST", everything, self._answer)

    def fail(self, method: str, path: str, answer, after: bool = False) -> None:
        self._failing.append((method, path, answer, after))

    def sent(self, method: str, path: str) -> int:
        return sum(1 for m, p in self.requests if m == method and p.endswith(path))

    def _answer(self, request):
        parts = urlsplit(request.url)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.requests.append((request.method, parts.path))
        said = next(
            (f for f in self._failing if f[0] == request.method and re.search(rf"{f[1]}$", parts.path)),
            None,
        )
        if said:
            self._failing.remove(said)
            if said[3]:
                self.answer(request, parts.path, query)
            if isinstance(said[2], Exception):
                raise said[2]
            status, body = said[2]
        else:
            status, body = self.answer(request, parts.path, query)
        text = body if isinstance(body, str) else json.dumps(body)
        return status, {"Content-Type": "application/json"}, text

    def answer(self, request, path: str, query: dict):
        raise NotImplementedError


class ConnectWise(Service):
    host = "api-na.myconnectwise.net"
    address = f"https://{host}"
    keys = {"public_key": "PublicKey7Qx2", "private_key": "PrivateKey9Wd4", "client_id": "c11e27-1d-guid"}
    company = "harbourit"

    def answer(self, request, path, query):
        signed = base64.b64encode(
            f"{self.company}+{self.keys['public_key']}:{self.keys['private_key']}".encode()
        ).decode()
        if (request.headers.get("Authorization"), request.headers.get("clientId")) != (
            f"Basic {signed}",
            self.keys["client_id"],
        ):
            return 401, {"code": "Unauthorized", "message": "Unauthorized access"}
        assert path.startswith("/v4_6_release/apis/3.0/")
        what = path.removeprefix("/v4_6_release/apis/3.0/")
        if request.method == "POST":
            body = json.loads(request.body)
            if m := re.fullmatch(r"service/tickets/(\d+)/notes", what):
                self.notes.append(body | {"ticketId": int(m[1])})
                return 201, {"id": 900 + len(self.notes), **body}
            assert what == "service/tickets"
            if missing := [f for f in ("summary", "company") if not body.get(f)]:
                errors = [{"code": "MissingRequired", "message": f"The {f} field is required."} for f in missing]
                return 400, {"code": "InvalidObject", "message": "ticket object is invalid", "errors": errors}
            made = 7000 + len(self.tickets) + 1
            self.tickets[made] = body
            return 201, {"id": made, **body}
        return 200, self._page(self._list(what, query.get("conditions", "")), query)

    def _page(self, found: list[dict], query: dict) -> list[dict]:
        size, page = int(query.get("pageSize", 25)), int(query.get("page", 1))
        wanted = query.get("fields", "").split(",")
        return [{k: v for k, v in row.items() if k in wanted} for row in found[(page - 1) * size : page * size]]

    def _list(self, what: str, conditions: str) -> list[dict]:
        if what == "company/companies":
            one = re.match(r"id=(\d+) and ", conditions)
            assert conditions.endswith("deletedFlag=false")
            return [
                {"id": i, "name": name, "deletedFlag": False}
                for i, (name, active) in self.companies.items()
                if active and (one is None or int(one[1]) == i)
            ]
        if what == "service/tickets":
            wanted = re.fullmatch(r'externalXRef="([^"]*)"', conditions)[1]
            return [{"id": i, **t} for i, t in self.tickets.items() if t.get("externalXRef") == wanted]
        return {
            "service/boards": [
                {"id": 1, "name": "Service desk", "inactiveFlag": False, "projectFlag": False},
                {"id": 2, "name": "Alerts", "inactiveFlag": False, "projectFlag": False},
                {"id": 3, "name": "Projects", "inactiveFlag": False, "projectFlag": True},
                {"id": 4, "name": "Old", "inactiveFlag": True, "projectFlag": False},
            ],
            "service/boards/2/statuses": [
                {"id": 21, "name": "New", "defaultFlag": True, "inactive": False},
                {"id": 22, "name": "Gone", "defaultFlag": False, "inactive": True},
            ],
            "service/boards/2/types": [{"id": 31, "name": "Security", "defaultFlag": False, "inactiveFlag": False}],
            "service/boards/2/teams": [{"id": 41, "name": "Engineers", "defaultFlag": True}],
            "service/priorities": [
                {"id": 6, "name": "Priority 1 - Emergency", "sortOrder": 1, "defaultFlag": False, "level": "Critical"},
                {"id": 7, "name": "Priority 2 - Quick", "sortOrder": 2, "defaultFlag": False, "level": "High"},
                {"id": 8, "name": "Priority 3 - Normal", "sortOrder": 3, "defaultFlag": True, "level": "Medium"},
                {"id": 9, "name": "Priority 4 - Whenever", "sortOrder": 4, "defaultFlag": False, "level": "Low"},
            ],
            "service/sources": [{"id": 51, "name": "Monitoring", "defaultFlag": False}],
        }[what]

    # What the tests ask of either service.

    def details(self, ticket_id: int) -> str:
        """What the ticket says about the alert, where only the MSP's own people see it."""
        return self.tickets[ticket_id]["initialInternalAnalysis"]

    def company_of(self, ticket_id: int) -> int:
        return self.tickets[ticket_id]["company"]["id"]

    title, text = "summary", "initialInternalAnalysis"
    ticket_path, note_path, company_path = "/service/tickets", r"/notes", "/company/companies"


class HaloPSA(Service):
    host = "harbourit.halopsa.com"
    address = f"https://{host}"
    keys = {"client_id": "4f0e8f4c-halo", "secret": "HaloSecret8Zk3"}
    token = "short-lived-token"  # noqa: S105

    def answer(self, request, path, query):
        if path == "/auth/token":
            form = {k: v[0] for k, v in parse_qs(request.body).items()}
            assert request.headers["Content-Type"] == "application/x-www-form-urlencoded"
            assert form["grant_type"] == "client_credentials"
            self.scope = form["scope"]
            if (form["client_id"], form["client_secret"]) != (self.keys["client_id"], self.keys["secret"]):
                return 400, {"error": "invalid_client", "error_description": "Invalid client credentials"}
            return 200, {"access_token": self.token, "token_type": "Bearer", "expires_in": 3600, "scope": self.scope}
        if request.headers.get("Authorization") != f"Bearer {self.token}":
            return 401, ""
        if request.method == "POST":
            (item,) = json.loads(request.body)  # it takes a list
            if path == "/api/Actions":
                self.notes.append(item)
                return 201, {"id": len(self.notes), **item}
            assert path == "/api/Tickets"
            if "id" in item:  # as Halo does, whatever was meant
                self.tickets[item["id"]] |= item
                return 201, self.tickets[item["id"]]
            made = 7000 + len(self.tickets) + 1
            self.tickets[made] = item
            return 201, {"id": made, **item}
        if m := re.fullmatch(r"/api/Client/(\d+)", path):
            name, active = self.companies.get(int(m[1]), ("", None))
            if active is None:
                return 404, ""
            return 200, {"id": int(m[1]), "name": name, "inactive": not active}
        if path == "/api/Client":
            size, page = min(int(query["page_size"]), 2), int(query["page_no"])  # smaller pages than were asked for
            every = [{"id": i, "name": n, "inactive": not active} for i, (n, active) in self.companies.items()]
            every.insert(0, {"id": 1, "name": "Unknown", "inactive": False})
            return 200, {
                "page_no": page,
                "page_size": size,
                "record_count": len(every),
                "clients": every[(page - 1) * size : page * size],
            }
        if path == "/api/Tickets":
            wanted = query["third_party_id_string"]
            found = [{"id": i, **t} for i, t in self.tickets.items() if t["third_party_id_string"] == wanted]
            return 200, {"record_count": len(found), "tickets": found}
        if path == "/api/Actions":
            found = [n for n in self.notes if n["ticket_id"] == int(query["ticket_id"])]
            return 200, {"record_count": len(found), "actions": found}
        return 200, {
            "/api/TicketType": [
                {"id": 11, "name": "Alert", "use": "tickets"},
                {"id": 12, "name": "Opportunity", "use": "opps"},
            ],
            "/api/Status": [{"id": 21, "name": "New"}, {"id": 9, "name": "Closed"}],
            "/api/Priority": [
                {"id": "a1", "priorityid": 1, "name": "Critical"},
                {"id": "a2", "priorityid": 2, "name": "High"},
                {"id": "a3", "priorityid": 3, "name": "Medium"},
                {"id": "a4", "priorityid": 4, "name": "Low"},
            ],
            "/api/Team": [
                {"id": 41, "name": "Service desk", "inactive": False, "forrequests": True},
                {"id": 42, "name": "Sales", "inactive": False, "forrequests": False},
            ],
        }[path]

    def details(self, ticket_id: int) -> str:
        return "\n".join(n["note"] for n in self.notes if n["ticket_id"] == ticket_id and n["hiddenfromuser"])

    def company_of(self, ticket_id: int) -> int:
        return self.tickets[ticket_id]["client_id"]

    title, text = "summary", "details"
    ticket_path, note_path, company_path = "/api/Tickets", "/api/Actions", r"/api/Client/\d+"
