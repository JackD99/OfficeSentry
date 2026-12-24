"""HaloPSA: a ticket in the MSP's own HaloPSA for the Office Sentry alerts they choose.

The rules every PSA shares are in ``ticketing.py``, and the guarded connection and its keys in ``outside_services.py``.
An admin enters the address they open HaloPSA at and the client ID and secret of an API application they made there
(Configuration, Integrations, Halo API), signing in with the client credentials grant. The access token asked for
carries only ``SCOPES``, whatever else the application may do. It's kept in memory for as long as the ``Client`` is, and
never stored.

HaloPSA has no permission to add tickets but not change them, so this file is what keeps to adding: a POST with an
``id`` in it changes what has that ID, and ``CALLS`` has no such field, nor a status for a note.

Nothing in HaloPSA's documentation hides a ticket's own text from the client, so it only has the link back, and what the
alert says goes in a note that's hidden from them. A ticket carries a reference of its own (``third_party_id_string``),
and that note too, looked for before either is sent again.

HaloPSA calls the organisations tickets are for clients. A priority's ID is only unique within an SLA, but every SLA
numbers its priorities the same way, so the choice is that number and HaloPSA uses it with the ticket's own SLA.

Written from Halo's API documentation (api.usehalo.com) as it was in December 2026. It hasn't been used on a real
account yet (``untried``).
"""

from __future__ import annotations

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

NAME = "HaloPSA"
TOKEN = "auth/token"  # noqa: S105
SCOPES = "read:tickets edit:tickets read:customers"
CALLS = (
    Call(
        "POST", TOKEN, fields=("grant_type", "client_id", "client_secret", "scope"), params=("tenant",), changes=False
    ),
    Call("GET", "api/Client", params=("pageinate", "page_size", "page_no")),
    Call("GET", "api/Client/#"),
    Call("GET", "api/TicketType"),
    Call("GET", "api/Priority"),
    Call("GET", "api/Status"),
    Call("GET", "api/Team"),
    Call("GET", "api/Tickets", params=("third_party_id_string",)),
    Call("GET", "api/Actions", params=("ticket_id", "excludesys")),
    Call(
        "POST",
        "api/Tickets",
        fields=(
            "summary",
            "details",
            "client_id",
            "tickettype_id",
            "status_id",
            "team_id",
            "priority_id",
            "targetdate",
            "third_party_id_string",
            "sendack",
        ),
    ),
    Call("POST", "api/Actions", fields=("ticket_id", "outcome", "note", "hiddenfromuser", "sendemail")),
)
OUTCOME = "Office Sentry"  # what a note is listed under
UNKNOWN_CLIENT = 1  # Halo's own "Unknown" client, in every account
_TENANT = re.compile(r"[A-Za-z0-9_.-]{1,100}")


class HaloError(TicketError):
    """Why HaloPSA couldn't be reached or refused, in words for people. Never holds the secret."""


def _reasons(data) -> str:
    """HaloPSA's own reasons: a sentence, or an object with one."""
    if isinstance(data, str):
        return shortened([data])
    if isinstance(data, dict):
        return shortened([data.get(k) for k in ("Message", "message", "error_description") if data.get(k)][:1])
    return ""


class Client:
    """HaloPSA's API as one API application."""

    def __init__(self, api: Connection, tenant: str, keys: dict[str, str]):
        self.api = api
        self._tenant, self._client_id, self._secret, self._token = tenant, keys["client_id"], keys["secret"], ""

    def _sign_in(self) -> str:
        form = {
            "grant_type": "client_credentials",
            "client_id": self._client_id,
            "client_secret": self._secret,
            "scope": SCOPES,
        }
        params = {"tenant": self._tenant} if self._tenant else None
        answer = self.api.call("POST", TOKEN, body=form, form=True, params=params)
        if answer.status in (400, 401, 403):
            raise HaloError(
                f"HaloPSA refused the API application (HTTP {answer.status}): check its client ID and secret, that "
                "it's active, and that it has the read:tickets, edit:tickets and read:customers permissions."
            )
        if answer.status == 404:
            raise HaloError("HaloPSA wasn't found at that address (HTTP 404): check the address.")
        if not 200 <= answer.status < 300:
            raise refused(NAME, answer.status, "")
        token = answer.data.get("access_token") if isinstance(answer.data, dict) else None
        if not isinstance(token, str) or not token or not (token.isascii() and token.isprintable()):
            raise HaloError("HaloPSA's sign-in answer had no access token in it: check the address.")
        return token

    def _call(self, method: str, path: str, gone: bool = False, **kwargs):
        """One request's answer. With ``gone``, None for something that isn't there."""
        self._token = self._token or self._sign_in()
        headers = {"Authorization": f"Bearer {self._token}"}
        answer = self.api.call(method, f"api/{path}", headers=headers, **kwargs)
        if gone and answer.status == 404:
            return None
        if answer.status == 401:
            self._token = ""  # it ran out: the next try signs in again
            raise HaloError("HaloPSA didn't accept the sign-in (HTTP 401).", retry=True)
        if answer.status == 403:
            raise HaloError(
                f"HaloPSA didn't let the API application read or add {path} (HTTP 403): check its permissions and "
                "the role it signs in with."
            )
        if not 200 <= answer.status < 300:
            raise refused(NAME, answer.status, _reasons(answer.data))
        if answer.data is None:
            raise HaloError("HaloPSA's answer wasn't JSON: check the address.", retry=True)
        return answer.data

    def choices(self) -> dict[str, list]:
        """The choices for a ticket's fields."""
        types = [t for t in rows(self._call("GET", "TicketType"), NAME) if t.get("use", "tickets") == "tickets"]
        teams = [
            t for t in rows(self._call("GET", "Team"), NAME) if not t.get("inactive") and t.get("forrequests", True)
        ]
        priorities = [p for p in rows(self._call("GET", "Priority"), NAME) if not p.get("ishidden")]
        return {
            "tickettype_id": listed(types),
            "team_id": listed(teams),
            "status_id": listed(rows(self._call("GET", "Status"), NAME)),
            "priority": sorted(listed(priorities, "priorityid")),
        }

    def companies(self) -> list[tuple[int, str, None]]:
        found: list[dict] = []
        for page in range(1, PAGES + 1):
            params = {"pageinate": "true", "page_size": PAGE_SIZE, "page_no": page}
            data = self._call("GET", "Client", params=params)
            got = rows(data.get("clients") if isinstance(data, dict) else None, NAME)
            found += got
            # HaloPSA may give smaller pages than asked for: it says how many clients there are.
            total = data.get("record_count")
            if not got or not isinstance(total, int) or len(found) >= total:
                break
        kept = [c for c in found if not c.get("inactive") and c.get("id") != UNKNOWN_CLIENT]
        return [(value, name, None) for value, name, _ in listed(kept)]

    def company(self, client_id: int) -> str | None:
        """An active client's name, or None."""
        found = self._call("GET", f"Client/{int(client_id)}", gone=True)
        if not isinstance(found, dict) or found.get("id") != client_id or found.get("inactive"):
            return None
        return listed([found])[0][1]

    def create_ticket(self, ticket: dict) -> int:
        made = self._call("POST", "Tickets", body=[ticket])
        if isinstance(made, list) and len(made) == 1:
            made = made[0]
        if not isinstance(made, dict) or not isinstance(made.get("id"), int):
            raise HaloError("HaloPSA didn't say which ticket it created.", retry=True, unsure=True)
        return made["id"]

    def find_ticket(self, reference: str) -> int | None:
        data = self._call("GET", "Tickets", params={"third_party_id_string": reference})
        got = rows(data.get("tickets") if isinstance(data, dict) else data, NAME)
        return by_reference(got, "third_party_id_string", reference, NAME)

    def has_note(self, ticket_id: int, reference: str) -> bool:
        data = self._call("GET", "Actions", params={"ticket_id": int(ticket_id), "excludesys": "true"})
        got = rows(data.get("actions") if isinstance(data, dict) else data, NAME)
        return any(reference in str(r.get("note") or "") for r in got)

    def add_note(self, ticket_id: int, text: str) -> None:
        note = {"ticket_id": int(ticket_id), "outcome": OUTCOME, "note": text}
        self._call("POST", "Actions", body=[note | {"hiddenfromuser": True, "sendemail": False}])


class HaloPSA(Desk):
    key = "halopsa"
    name = NAME
    title = "HaloPSA"
    company = "client"
    queue_word = "ticket type"
    error = HaloError
    credentials = (
        Credential(
            "site",
            "site",
            "Address",
            hint="The one you open HaloPSA at.",
            placeholder="yourmsp.halopsa.com",
            account=True,
        ),
        Credential(
            "tenant",
            "tenant",
            "Tenant",
            hint="Only if HaloPSA shows one beside its API details.",
            optional=True,
            account=True,
        ),
        Credential("client_id", "client_id", "Client ID", secret=True),
        Credential("secret", "secret", "Client secret", secret=True),
    )
    keys_word = "client ID and secret"
    fields = (
        Field("ticket_type", "tickettype_id", "Ticket type", required="a ticket type"),
        Field("status", "status_id", "Status"),
        Field("team", "team_id", "Team"),
    )
    details_in_note = True
    sealed = True
    revoke = (
        "In HaloPSA, open Configuration > Integrations > Halo API > View Applications and the application Office "
        "Sentry uses, and generate a new client secret.",
        "Enter it on the HaloPSA page here.",
    )
    untried = True

    def tidy(self, credential: Credential, typed: str) -> tuple[str, str | None]:
        if credential.field == "site":
            return tidy_address(typed)
        if not _TENANT.fullmatch(typed):
            return "", "Enter the tenant as HaloPSA shows it: letters and numbers, no spaces."
        return typed, None

    def address(self, s: dict) -> str:
        return s["halopsa.site"]

    def client_for(self, conn, vault: Vault, s: dict) -> Client:
        api, keys = open_connection(conn, vault, self.key, self.address(s), CALLS, HaloError)
        return Client(api, s["halopsa.tenant"], keys)

    def check(self, conn, vault: Vault, s: dict | None = None) -> Checked:
        s = s or self.settings(conn)
        if not self.credentials_saved(s):
            raise HaloError("Save the address, client ID and secret first.")
        client = self.client_for(conn, vault, s)
        found = client.choices()
        return self.keep(conn, s, found, client.companies(), {}, len(found["tickettype_id"]))

    def build_ticket(self, s: dict, message: alerts.Message, text: str, now: datetime) -> dict:
        ticket = {
            "summary": clean(title(message), self.title_max),
            "details": text,
            "sendack": False,  # no acknowledgement to the client
            "third_party_id_string": f"officesentry-{secrets.token_hex(8)}",
            "priority_id": int(s[f"halopsa.priority_{priority_severity(message)}"]),
        }
        for setting, name in (("ticket_type", "tickettype_id"), ("status", "status_id"), ("team", "team_id")):
            if s.get(f"halopsa.{setting}"):
                ticket[name] = int(s[f"halopsa.{setting}"])
        if s.get("halopsa.due_hours"):
            ticket["targetdate"] = iso(now + timedelta(hours=int(s["halopsa.due_hours"])))
        return ticket

    def in_company(self, ticket: dict, company: int) -> dict:
        return ticket | {"client_id": company}

    def company_now(self, client: Client, company: int) -> str | None:
        return client.company(company)

    def create_ticket(self, client: Client, ticket: dict) -> tuple[int, str | None]:
        made = client.create_ticket(ticket)
        return made, f"#{made}"

    def find_ticket(self, client: Client, ticket: dict) -> tuple[int, str | None] | None:
        found = client.find_ticket(ticket["third_party_id_string"])
        return (found, f"#{found}") if found else None

    def add_details(self, client: Client, ticket: dict, ticket_id: int, details: str, again: bool) -> None:
        reference = ticket["third_party_id_string"]
        if not (again and client.has_note(ticket_id, reference)):
            client.add_note(ticket_id, f"{details}\nReference: {reference}")

    def add_note(self, client: Client, s: dict, ticket_id: int, title: str, text: str) -> None:
        client.add_note(ticket_id, text)

    def ticket_link(self, s: dict, ticket_id: int | None) -> str | None:
        """Opens the ticket in HaloPSA."""
        if not ticket_id or not s.get("halopsa.site"):
            return None
        return f"{s['halopsa.site']}/tickets?id={int(ticket_id)}"


DESK = register(HaloPSA())


@periodic("halopsa_retries")
def _job(ctx) -> None:
    """Registered with the worker through ``worker.JOB_MODULES``."""
    DESK.job(ctx)
