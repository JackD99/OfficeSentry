"""ConnectWise PSA (once ConnectWise Manage): a ticket in the MSP's own ConnectWise for the alerts they choose.

The rules every PSA shares are in ``ticketing.py``, and the guarded connection and its keys in ``outside_services.py``.
An admin enters the address (``api-na.myconnectwise.net`` and the like, or their own server), the company they sign in
to ConnectWise with, an API member's public and private keys, and a client ID, which ConnectWise asks of every
integration (developer.connectwise.com). The API member's role needs to read companies and a few setup tables, and to
add service tickets.

A board decides which statuses, types and teams a ticket can have, so those are read for the board chosen. What an
alert says goes in a ticket's internal analysis, never its discussion, which is what clients see. No contact is set, and
nothing is emailed. A ticket carries a reference of its own (``externalXRef``), looked for before it's sent again.

Written from ConnectWise's API definition, version 2026.11. It hasn't been used on a real account yet (``untried``).
"""

from __future__ import annotations

import base64
import re
import secrets
from datetime import datetime, timedelta

from . import alerts
from .crypto import Vault
from .db import iso
from .outside_services import Call, Connection, open_connection, tidy_address
from .psa_answers import PAGE_SIZE, PAGES, by_reference, listed, refused, rows, shortened
from .schedule import periodic
from .ticketing import Checked, Credential, Desk, Field, TicketError, clean, priority_severity, register, title

NAME = "ConnectWise"
API = "v4_6_release/apis/3.0/"
ACCEPT = "application/vnd.connectwise.com+json; version=2026.11, application/json"
SUMMARY_MAX = 100  # a ticket's title
OPEN_TICKET = "v4_6_release/services/system_io/Service/fv_sr100_request.rails"
CLOUD = ".myconnectwise.net"
LISTS = ("fields", "conditions", "orderBy", "pageSize", "page")
CALLS = (
    *(
        Call("GET", API + path, params=LISTS)
        for path in (
            "company/companies",
            "service/boards",
            "service/boards/#/statuses",
            "service/boards/#/types",
            "service/boards/#/teams",
            "service/priorities",
            "service/sources",
            "service/tickets",
        )
    ),
    Call(
        "POST",
        API + "service/tickets",
        fields=(
            "summary",
            "company.id",
            "board.id",
            "status.id",
            "type.id",
            "team.id",
            "source.id",
            "priority.id",
            "requiredDate",
            "externalXRef",
            "initialInternalAnalysis",
            "automaticEmailContactFlag",
            "automaticEmailCcFlag",
        ),
    ),
    Call(
        "POST",
        API + "service/tickets/#/notes",
        fields=("text", "internalAnalysisFlag", "detailDescriptionFlag", "resolutionFlag", "processNotifications"),
    ),
)
_COMPANY = re.compile(r"[A-Za-z0-9_.-]{1,50}")


class ConnectWiseError(TicketError):
    """Why ConnectWise couldn't be reached or refused, in words for people. Never holds a key."""


def _reasons(data) -> str:
    """ConnectWise's own reasons: {"code", "message", "errors": [{"message"}]}."""
    if not isinstance(data, dict):
        return ""
    errors = data.get("errors") if isinstance(data.get("errors"), list) else []
    return shortened([data.get("message"), *(e.get("message") for e in errors if isinstance(e, dict))])


class Client:
    """ConnectWise's REST API as one API member."""

    def __init__(self, api: Connection, company: str, keys: dict[str, str]):
        self.api = api
        signed = base64.b64encode(f"{company}+{keys['public_key']}:{keys['private_key']}".encode()).decode()
        self.headers = {"Authorization": f"Basic {signed}", "clientId": keys["client_id"], "Accept": ACCEPT}

    def _call(self, method: str, path: str, **kwargs):
        answer = self.api.call(method, API + path, headers=self.headers, **kwargs)
        if answer.status == 401:
            raise ConnectWiseError(
                "ConnectWise refused the API member (HTTP 401): check the company, both keys and the client ID."
            )
        if answer.status == 403:
            said = "ConnectWise didn't let the API member do this (HTTP 403): check its security role."
            reasons = _reasons(answer.data)
            raise ConnectWiseError(f"{said} It said: {reasons}" if reasons else said, brief=said if reasons else "")
        if answer.status == 404:
            raise ConnectWiseError("ConnectWise's API wasn't found at that address (HTTP 404): check the address.")
        if not 200 <= answer.status < 300:
            raise refused(NAME, answer.status, _reasons(answer.data))
        if answer.data is None:
            raise ConnectWiseError("ConnectWise's answer wasn't JSON: check the address.", retry=True)
        return answer.data

    def _all(self, path: str, **params) -> list[dict]:
        found: list[dict] = []
        for page in range(1, PAGES + 1):
            got = rows(self._call("GET", path, params=params | {"pageSize": PAGE_SIZE, "page": page}), NAME)
            found += got
            if len(got) < PAGE_SIZE:
                break
        return found

    def choices(self, board: str) -> dict[str, list]:
        """The choices for a ticket's fields, with the statuses, types and teams of ``board`` when one is chosen."""
        boards = [
            b
            for b in self._all("service/boards", fields="id,name,inactiveFlag,projectFlag")
            if not b.get("inactiveFlag") and not b.get("projectFlag")
        ]
        priorities = self._all("service/priorities", fields="id,name,sortOrder,defaultFlag,level")
        priorities.sort(key=lambda p: p.get("sortOrder") if isinstance(p.get("sortOrder"), int) else 0)
        found = {
            "board": sorted(listed(boards), key=lambda b: b[1].lower()),
            "priority": listed(priorities, default_key="defaultFlag"),
            # ConnectWise says how severe each one is, whatever it's called ("Priority 1 - Emergency").
            "priority.level": [[p.get("id"), str(p.get("level")), False] for p in priorities if p.get("level")],
            "source": listed(self._all("service/sources", fields="id,name,defaultFlag"), default_key="defaultFlag"),
        }
        if board and any(str(b[0]) == board for b in found["board"]):
            for name, off in (("statuses", "inactive"), ("types", "inactiveFlag"), ("teams", "")):
                fields = "id,name,defaultFlag" + (f",{off}" if off else "")
                got = self._all(f"service/boards/{int(board)}/{name}", fields=fields)
                found[name] = listed([r for r in got if not (off and r.get(off))], default_key="defaultFlag")
        return found

    def companies(self) -> list[tuple[int, str, None]]:
        got = self._all("company/companies", conditions="deletedFlag=false", fields="id,name", orderBy="id")
        return [(value, name, None) for value, name, _ in listed(got)]

    def company(self, company_id: int) -> str | None:
        """A company's name, or None when it was deleted."""
        wanted = f"id={int(company_id)} and deletedFlag=false"
        got = listed(
            rows(self._call("GET", "company/companies", params={"conditions": wanted, "fields": "id,name"}), NAME)
        )
        return next((name for value, name, _ in got if value == company_id), None)

    def create_ticket(self, ticket: dict) -> int:
        made = self._call("POST", "service/tickets", body=ticket)
        if not isinstance(made, dict) or not isinstance(made.get("id"), int):
            raise ConnectWiseError("ConnectWise didn't say which ticket it created.", retry=True, unsure=True)
        return made["id"]

    def find_ticket(self, reference: str) -> int | None:
        params = {"conditions": f'externalXRef="{reference}"', "fields": "id,externalXRef"}
        return by_reference(
            rows(self._call("GET", "service/tickets", params=params), NAME), "externalXRef", reference, NAME
        )

    def add_note(self, ticket_id: int, text: str) -> None:
        note = {
            "text": text,
            "internalAnalysisFlag": True,
            "detailDescriptionFlag": False,  # the discussion, which clients see
            "resolutionFlag": False,
            "processNotifications": False,  # nobody is emailed
        }
        self._call("POST", f"service/tickets/{int(ticket_id)}/notes", body=note)


class ConnectWise(Desk):
    key = "connectwise"
    name = NAME
    title = "ConnectWise PSA"
    queue_word = "service board"
    error = ConnectWiseError
    credentials = (
        Credential(
            "site",
            "site",
            "Address",
            hint="Europe is api-eu, Australia api-au. On your own server, enter its address.",
            placeholder="api-na.myconnectwise.net",
            account=True,
        ),
        Credential("company", "company", "Company", hint="The one you type to sign in to ConnectWise.", account=True),
        Credential("public_key", "public_key", "Public key", secret=True),
        Credential("private_key", "private_key", "Private key", secret=True),
        Credential("client_id", "client_id", "Client ID", secret=True),
    )
    keys_word = "public key, private key and client ID"
    fields = (
        Field("board", "board", "Service board", required="a service board"),
        Field("status", "statuses", "Status", within="board"),
        Field("ticket_type", "types", "Type", within="board"),
        Field("team", "teams", "Team", within="board"),
        Field("source", "source", "Source"),
    )
    title_max = SUMMARY_MAX
    sealed = True
    revoke = (
        "In ConnectWise, open System > Members > API Members and the member Office Sentry uses. On API Keys, make a "
        "new key and delete the old one.",
        "Enter the new keys on the ConnectWise PSA page here.",
    )
    untried = True

    def tidy(self, credential: Credential, typed: str) -> tuple[str, str | None]:
        if credential.field == "site":
            return tidy_address(typed)
        if not _COMPANY.fullmatch(typed):
            return "", "Enter the company as you type it to sign in to ConnectWise: letters and numbers, no spaces."
        return typed, None

    def address(self, s: dict) -> str:
        return s["connectwise.site"]

    def client_for(self, conn, vault: Vault, s: dict) -> Client:
        api, keys = open_connection(conn, vault, self.key, self.address(s), CALLS, ConnectWiseError)
        return Client(api, s["connectwise.company"], keys)

    def check(self, conn, vault: Vault, s: dict | None = None) -> Checked:
        s = s or self.settings(conn)
        if not self.credentials_saved(s):
            raise ConnectWiseError("Save the address, company, both keys and the client ID first.")
        client = self.client_for(conn, vault, s)
        found = client.choices(s["connectwise.board"])
        return self.keep(conn, s, found, client.companies(), {}, len(found["board"]))

    def priority_for(self, found: dict[str, list], severity: str) -> str:
        """The priority ConnectWise gives this level, else the one named like it."""
        for value, level, _ in found.get("priority.level", []):
            if level.lower() == severity:
                return str(value)
        return super().priority_for(found, severity)

    def build_ticket(self, s: dict, message: alerts.Message, text: str, now: datetime) -> dict:
        ticket = {
            "summary": clean(title(message), SUMMARY_MAX),
            "initialInternalAnalysis": text,
            "externalXRef": f"officesentry-{secrets.token_hex(8)}",
            "automaticEmailContactFlag": False,
            "automaticEmailCcFlag": False,
            "priority": {"id": int(s[f"connectwise.priority_{priority_severity(message)}"])},
        }
        for setting, name in (
            ("board", "board"),
            ("status", "status"),
            ("ticket_type", "type"),
            ("team", "team"),
            ("source", "source"),
        ):
            if s.get(f"connectwise.{setting}"):
                ticket[name] = {"id": int(s[f"connectwise.{setting}"])}
        if s.get("connectwise.due_hours"):
            ticket["requiredDate"] = iso(now + timedelta(hours=int(s["connectwise.due_hours"])))
        return ticket

    def in_company(self, ticket: dict, company: int) -> dict:
        return ticket | {"company": {"id": company}}

    def company_now(self, client: Client, company: int) -> str | None:
        return client.company(company)

    def create_ticket(self, client: Client, ticket: dict) -> tuple[int, str | None]:
        made = client.create_ticket(ticket)
        return made, f"#{made}"

    def find_ticket(self, client: Client, ticket: dict) -> tuple[int, str | None] | None:
        found = client.find_ticket(ticket["externalXRef"])
        return (found, f"#{found}") if found else None

    def add_note(self, client: Client, s: dict, ticket_id: int, title: str, text: str) -> None:
        client.add_note(ticket_id, text)

    def ticket_link(self, s: dict, ticket_id: int | None) -> str | None:
        """Opens the ticket in ConnectWise. The cloud's web pages are beside its API: na.myconnectwise.net."""
        site = s.get("connectwise.site")
        if not ticket_id or not site:
            return None
        if site.endswith(CLOUD):
            site = site.replace("https://api-", "https://", 1)
        return f"{site}/{OPEN_TICKET}?service_recid={int(ticket_id)}&companyName={s['connectwise.company']}"


DESK = register(ConnectWise())


@periodic("connectwise_retries")
def _job(ctx) -> None:
    """Registered with the worker through ``worker.JOB_MODULES``."""
    DESK.job(ctx)
