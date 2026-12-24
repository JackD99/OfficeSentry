"""Autotask PSA: a ticket in the MSP's own Autotask for the Office Sentry alerts they choose.

The rules every PSA shares (which alerts, no duplicates, matching clients, retries) are in ``ticketing.py``. This is
what is Autotask's own. An admin connects it under Settings, Autotask PSA (``web/ticketing.py``) with an Autotask API
user: its user name, its secret and its tracking identifier (in Autotask, Admin, Resources (Users), New API User, with
"Custom (Internal Integration)" as the integration vendor). Checking the connection (``check``) finds the Autotask
database's zone (``find_zone``), then reads the choices for the ticket fields (queues, statuses, priorities, types and
sources) and the active companies.

Every request goes to Autotask's own hosts (``*.autotask.net``), and the only writes are new tickets and their
notes, in the MSP's own Autotask. Nothing here reads or writes a client's Microsoft 365 tenant
(``tests/test_no_writes.py`` lists this file for those two POSTs).
"""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import requests

from . import alerts
from .crypto import Vault
from .db import iso
from .psa_answers import by_reference
from .schedule import periodic
from .ticketing import (
    EVENTS,
    KEEP_DAYS,
    PRIORITY_SEVERITIES,
    Checked,
    Credential,
    Desk,
    Field,
    TicketError,
    clean,
    default_choice,
    kind,
    priority_severity,
    register,
    title,
)

__all__ = ["DESK", "EVENTS", "KEEP_DAYS", "PRIORITY_SEVERITIES", "kind"]  # what they share, by its old name too

ZONE_LOOKUP = "https://webservices.autotask.net/atservicesrest/v1.0/zoneInformation"
TIMEOUT = 20
PAGES = 40  # pages of companies read at most (Autotask returns 500 a page)
TITLE_MAX = 255
NOTE_TITLE_MAX = 250
OWN_COMPANY = 0  # the MSP's own company, 0 in every Autotask database
OPEN_TICKET = "Autotask/AutotaskExtend/ExecuteCommand.aspx?Code=OpenTicketDetail&TicketID="  # after the web address
# The ticket fields whose choices are read from Autotask, and the setting each one fills.
TICKET_FIELDS = {"queueID": "queue", "status": "status", "ticketType": "ticket_type", "source": "source"}
NOTE_FIELDS = ("noteType", "publish")


class AutotaskError(TicketError):
    """Why Autotask couldn't be reached or refused, in words for people. Never holds the secret."""


# -- Talking to Autotask -------------------------------------------------------


@dataclass(frozen=True)
class Zone:
    api: str  # https://webservices5.autotask.net/ATServicesRest/
    web: str  # https://ww5.autotask.net/


def _autotask_url(url) -> str:
    """An address from Autotask's zone lookup, refused unless it's https on autotask.net."""
    try:
        parts = urlsplit(str(url or ""))
        port = parts.port
    except ValueError:
        port, parts = -1, None
    host = (parts.hostname or "").lower() if parts else ""
    if (
        parts is None
        or parts.scheme != "https"
        or port not in (None, 443)
        or parts.username
        or not (host == "autotask.net" or host.endswith(".autotask.net"))
    ):
        raise AutotaskError("Autotask's zone lookup gave an address outside autotask.net, so it wasn't used.")
    return f"https://{host}{parts.path.rstrip('/')}/"


def _errors(resp) -> str:
    """Autotask's own reasons ({"errors": [...]}), shortened."""
    try:
        errors = resp.json().get("errors") or []
    except (ValueError, AttributeError):
        return ""
    text = "; ".join(str(e) for e in errors if e)
    return text if len(text) <= 300 else text[:299] + "…"


def find_zone(username: str) -> Zone:
    """Which Autotask zone the API user's database is in. Needs no credentials."""
    try:
        resp = requests.get(ZONE_LOOKUP, params={"user": username}, timeout=TIMEOUT, allow_redirects=False)
    except requests.RequestException as exc:
        raise AutotaskError(f"Couldn't reach Autotask ({type(exc).__name__}).", retry=True) from exc
    if resp.status_code != 200:
        raise AutotaskError(
            "Autotask doesn't know that user name. Enter the API user's user name as Autotask shows it."
        )
    try:
        data = resp.json()
    except ValueError as exc:
        raise AutotaskError("Autotask's zone lookup didn't answer in JSON.", retry=True) from exc
    return Zone(_autotask_url(data.get("url")), _autotask_url(data.get("webUrl")))


class Client:
    """Autotask's REST API as one API user."""

    def __init__(self, api: str, username: str, secret: str, code: str):
        self.api = _autotask_url(api)
        self.host = urlsplit(self.api).hostname
        self.headers = {
            "Username": username,
            "Secret": secret,
            "ApiIntegrationCode": code,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "OfficeSentry",
        }

    def _url(self, path: str) -> str:
        return f"{self.api}v1.0/{path}"

    def _call(self, method: str, url: str, **kwargs) -> dict:
        try:
            resp = requests.request(method, url, headers=self.headers, timeout=TIMEOUT, allow_redirects=False, **kwargs)
        except requests.Timeout as exc:
            raise AutotaskError(f"Autotask didn't answer within {TIMEOUT} seconds.", retry=True) from exc
        except requests.RequestException as exc:
            # The exception's text can name the request: keep only its type.
            raise AutotaskError(f"Couldn't reach Autotask ({type(exc).__name__}).", retry=True) from exc
        code = resp.status_code
        if code == 401:
            raise AutotaskError(
                "Autotask refused the API user (HTTP 401): check its user name, secret and tracking identifier."
            )
        if code == 403:
            raise AutotaskError(
                "Autotask didn't let the API user do this (HTTP 403): give it the API User security level."
            )
        if code == 429:
            raise AutotaskError("Autotask's limit on requests was reached (HTTP 429).", retry=True)
        if code >= 300:
            reasons = _errors(resp)
            # Autotask answers HTTP 500 with its reasons when it refuses a ticket (a missing field): sending the
            # same ticket again won't help. A 5xx without reasons is a fault on its side.
            raise AutotaskError(
                f"Autotask answered HTTP {code}" + (f": {reasons}" if reasons else "."),
                retry=code >= 500 and not reasons,
                brief=f"Autotask answered HTTP {code}." if reasons else "",
            )
        try:
            return resp.json()
        except ValueError as exc:
            raise AutotaskError("Autotask's answer wasn't JSON.", retry=True) from exc

    def query(self, entity: str, filters: list[dict], fields: tuple[str, ...] = ()) -> list[dict]:
        search = {"filter": filters} | ({"IncludeFields": list(fields)} if fields else {})
        url, params = self._url(f"{entity}/query"), {"search": json.dumps(search, separators=(",", ":"))}
        items = []
        for _ in range(PAGES):
            data = self._call("GET", url, params=params)
            items += data.get("items") or []
            following = (data.get("pageDetails") or {}).get("nextPageUrl")
            if not following:
                break
            if urlsplit(following).scheme != "https" or urlsplit(following).hostname != self.host:
                raise AutotaskError("Autotask's next page was on another host, so it wasn't read.")
            url, params = following, None
        return items

    def choices(self) -> dict[str, list]:
        """The active choices for the ticket fields Office Sentry fills, and for a ticket note's type and
        audience: {field: [[value, label, is_default], ...]} in Autotask's order."""
        found = {}
        for entity, fields, prefix in (
            ("Tickets", (*TICKET_FIELDS, "priority"), ""),
            ("TicketNotes", NOTE_FIELDS, "note."),
        ):
            data = self._call("GET", self._url(f"{entity}/entityInformation/fields"))
            for field in data.get("fields") or []:
                if field.get("name") not in fields:
                    continue
                values = sorted(
                    (v for v in field.get("picklistValues") or [] if v.get("isActive", True)),
                    key=lambda v: (v.get("sortOrder") or 0, str(v.get("label") or "")),
                )
                found[prefix + field["name"]] = [
                    [int(v["value"]), str(v.get("label") or v["value"]), bool(v.get("isDefaultValue"))]
                    for v in values
                    if str(v.get("value", "")).lstrip("-").isdigit()
                ]
        return found

    def companies(self) -> list[tuple[int, str, int | None]]:
        rows = self.query(
            "Companies", [{"op": "eq", "field": "isActive", "value": True}], ("id", "companyName", "companyType")
        )
        return [(int(r["id"]), _company_name(r), r.get("companyType")) for r in rows]

    def company(self, company_id: int) -> str | None:
        """An active company's name, or None."""
        wanted = [{"op": "eq", "field": "id", "value": company_id}, {"op": "eq", "field": "isActive", "value": True}]
        rows = self.query("Companies", wanted, ("id", "companyName"))
        return next((_company_name(r) for r in rows if r.get("id") == company_id), None)

    def create_ticket(self, ticket: dict) -> int:
        data = self._call("POST", self._url("Tickets"), data=json.dumps(ticket))
        if not isinstance(data.get("itemId"), int):
            raise AutotaskError("Autotask didn't say which ticket it created.")
        return data["itemId"]

    def ticket_number(self, ticket_id: int) -> str | None:
        item = self._call("GET", self._url(f"Tickets/{int(ticket_id)}")).get("item") or {}
        return item.get("ticketNumber")

    def find_ticket(self, reference: str) -> tuple[int, str | None] | None:
        """The ticket with this external ID, and its number."""
        wanted = [{"op": "eq", "field": "externalID", "value": reference}]
        found = self.query("Tickets", wanted, ("id", "ticketNumber", "externalID"))
        ticket_id = by_reference(found, "externalID", reference, "Autotask")
        return next(((ticket_id, r.get("ticketNumber")) for r in found if r.get("id") == ticket_id), None)

    def add_note(self, ticket_id: int, title: str, text: str, note_type: int, publish: int) -> int:
        note = {
            "ticketID": int(ticket_id),
            "title": title[:NOTE_TITLE_MAX],
            "description": text,
            "noteType": note_type,
            "publish": publish,
        }
        return self._call("POST", self._url("TicketNotes"), data=json.dumps(note)).get("itemId")


def _company_name(row: dict) -> str:
    return str(row.get("companyName") or f"Company {row['id']}")


# -- What is Autotask's own ----------------------------------------------------


class Autotask(Desk):
    key = "autotask"
    name = "Autotask"
    title = "Autotask PSA"
    error = AutotaskError
    credentials = (
        Credential("username", "username", "API user's user name", placeholder="officesentry@yourmsp.example"),
        Credential("secret", "secret", "Secret", secret=True),
        Credential("code", "code", "Tracking identifier", secret=True),
    )
    keys_word = "secret and tracking identifier"
    fields = (
        Field("status", "status", "Status", required="a ticket status"),
        Field("queue", "queueID", "Queue"),
        Field("ticket_type", "ticketType", "Ticket type"),
        Field("source", "source", "Source"),
    )
    own_company_id = OWN_COMPANY
    title_max = TITLE_MAX

    @property
    def defaults(self) -> dict[str, str]:
        # Found from the user name (``find_zone``): the REST API's address and the web interface's.
        # before: the user name and address the matches and tickets here are from, once another user name is saved
        # (JSON), until it's known whether that's the same Autotask (``unsure_account``).
        return super().defaults | {"autotask.zone_api": "", "autotask.zone_web": "", "autotask.before": ""}

    @property
    def account_settings(self) -> tuple[str, ...]:
        return ("autotask.username", "autotask.zone_api")

    def connected(self, s: dict) -> bool:
        return self.credentials_saved(s) and bool(s.get("autotask.zone_api"))

    def forget_check(self) -> dict[str, str]:
        # Another user can be in another Autotask database.
        return {"autotask.zone_api": "", "autotask.zone_web": ""}

    def remember_account(self, s: dict, on: bool) -> dict[str, str]:
        was = self.before(s) or {"username": s["autotask.username"], "zone": s["autotask.zone_api"]}
        return {"autotask.before": json.dumps(was | {"on": on})} if was["zone"] else {}

    def before(self, s: dict) -> dict:
        return json.loads(s["autotask.before"]) if s["autotask.before"] else {}

    def unsure_account(self, s: dict) -> bool:
        return bool(s["autotask.before"]) and self.connected(s)

    def _account(self, conn, s: dict, zone: Zone) -> dict[str, str]:
        """The settings that change because of which Autotask the user name is in. In another zone than before it can't
        be the same one, so what was kept from there is forgotten. In the same zone Autotask doesn't say, so a person
        is asked."""
        was = self.before(s)
        if was and was["zone"] != zone.api:
            self.forget_account(conn)
            return {"autotask.before": ""} | self.blank_choices
        if was and was["username"].casefold() != s["autotask.username"].casefold():
            return {}
        return {"autotask.before": ""}

    def address(self, s: dict) -> str:
        return s["autotask.zone_web"]

    def client_for(self, conn, vault: Vault, s: dict) -> Client:
        try:
            secret = vault.decrypt(s["autotask.secret_enc"])
            code = vault.decrypt(s["autotask.code_enc"])
        except Exception as exc:
            raise AutotaskError("The saved Autotask secret can't be decrypted. Enter it again.") from exc
        return Client(s["autotask.zone_api"], s["autotask.username"], secret, code)

    def check(self, conn, vault: Vault, s: dict | None = None) -> Checked:
        s = s or self.settings(conn)
        if not self.credentials_saved(s):
            raise AutotaskError("Save the API user's user name, secret and tracking identifier first.")
        zone = find_zone(s["autotask.username"])
        client = self.client_for(conn, vault, s | {"autotask.zone_api": zone.api})
        found = client.choices()
        companies = client.companies()
        values = {"autotask.zone_api": zone.api, "autotask.zone_web": zone.web} | self._account(conn, s, zone)
        values.pop("autotask.choices", None)  # ``keep`` has the new ones
        s = s | values
        if not s["autotask.status"]:
            values["autotask.status"] = default_choice(found.get("status", []), "new")
        return self.keep(conn, s, found, companies, values, len(found.get("queueID", [])))

    def build_ticket(self, s: dict, message: alerts.Message, text: str, now: datetime) -> dict:
        """The ticket for one alert: its title, text, status, the priority for its severity and the chosen queue,
        type, source and due date. Its text is plain: Autotask's API doesn't take rich text."""
        ticket = {
            "title": clean(title(message), TITLE_MAX),
            "description": text,
            "status": int(s["autotask.status"]),
            "priority": int(s[f"autotask.priority_{priority_severity(message)}"]),
        }
        for key, field in (("queue", "queueID"), ("ticket_type", "ticketType"), ("source", "source")):
            if s.get(f"autotask.{key}"):
                ticket[field] = int(s[f"autotask.{key}"])
        if s.get("autotask.due_hours"):
            ticket["dueDateTime"] = iso(now + timedelta(hours=int(s["autotask.due_hours"])))
        return self.with_reference(ticket)

    def in_company(self, ticket: dict, company: int) -> dict:
        return ticket | {"companyID": company}

    def with_reference(self, ticket: dict) -> dict:
        return ticket if ticket.get("externalID") else ticket | {"externalID": f"officesentry-{secrets.token_hex(12)}"}

    def company_now(self, client: Client, company: int) -> str | None:
        return client.company(company)

    def create_ticket(self, client: Client, ticket: dict) -> tuple[int, str | None]:
        ticket_id = client.create_ticket(ticket)
        try:
            return ticket_id, client.ticket_number(ticket_id)
        except AutotaskError:
            return ticket_id, None  # created all the same: the page links it by its ID

    def find_ticket(self, client: Client, ticket: dict) -> tuple[int, str | None] | None:
        # One recorded before 2.13 has no reference until it's sent again (``with_reference``).
        return client.find_ticket(ticket["externalID"]) if ticket.get("externalID") else None

    def add_note(self, client: Client, s: dict, ticket_id: int, title: str, text: str) -> None:
        found = self.choices(s)
        note_type = _note_choice(found, "noteType", "task summary", "summary")
        publish = _note_choice(found, "publish", "all autotask users", "all")
        if note_type is None or publish is None:
            raise AutotaskError("Autotask's note types weren't read: check the connection again.")
        client.add_note(ticket_id, title, text, note_type, publish)

    def ticket_link(self, s: dict, ticket_id: int | None) -> str | None:
        """Opens the ticket in Autotask's web interface (its ExecuteCommand URL)."""
        if not ticket_id or not s.get("autotask.zone_web"):
            return None
        return f"{s['autotask.zone_web']}{OPEN_TICKET}{int(ticket_id)}"


def _note_choice(found: dict, field: str, *labels: str) -> int | None:
    value = default_choice(found.get(f"note.{field}", []), *labels)
    return int(value) if value else None


DESK = register(Autotask())
DEFAULTS = DESK.defaults
ENCRYPTED_KEYS = DESK.encrypted_keys

# The desk's own, as this module's functions: ``autotask.settings(conn, tenant_id)``.
settings = DESK.settings
save_settings = DESK.save_settings
choices = DESK.choices
chosen_events = DESK.chosen_events
credentials_saved = DESK.credentials_saved
missing = DESK.missing
ready = DESK.ready
check = DESK.check
company_list = DESK.company_list
mappings = DESK.mappings
suggestions = DESK.suggestions
set_company = DESK.set_company
ticket_link = DESK.ticket_link
retry_due = DESK.retry_due
prune = DESK.prune
_record = DESK._record


@periodic("autotask_retries")
def _job(ctx) -> None:
    """Registered with the worker through ``worker.JOB_MODULES``."""
    DESK.job(ctx)
