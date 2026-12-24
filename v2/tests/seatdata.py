"""One client's accounts, licences, mailboxes and computers for Seats to bill, collected the way the worker does:
the four data sources a count is worked out from, against Microsoft simulated at the HTTP level."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import requests
import responses

from officesentry import store
from officesentry.exchange import ExchangeClient
from officesentry.graph import GraphClient
from officesentry.worker import execute_run
from tests.seed import V1, mock_exchange, paged
from tests.test_collectors import SKUS

SOURCES = ("tenant_profile", "users", "mailboxes", "devices")
FREE = {"skuId": "sku-flow", "skuPartNumber": "FLOW_FREE", "appliesTo": "User", "prepaidUnits": {"enabled": 10000}}
REFUSED = (403, {"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}})


def ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def person(name: str, *skus: str, enabled=True, kind="Member", upn: str = "", **extra) -> dict:
    first = name.split()[0].lower()
    return {
        "id": f"id-{name.lower().replace(' ', '-')}",
        "displayName": name,
        "userPrincipalName": upn or f"{first}@seats.example",
        "userType": kind,
        "accountEnabled": enabled,
        "createdDateTime": "2024-03-01T09:00:00Z",
        "assignedLicenses": [{"skuId": s} for s in skus],
        **extra,
    }


def mailbox(name: str, kind: str = "SharedMailbox", account: str = "") -> dict:
    return {
        "ExternalDirectoryObjectId": account or f"id-{name.lower().replace(' ', '-')}",
        "Guid": f"g-{name}",
        "PrimarySmtpAddress": f"{name.lower().replace(' ', '.')}@seats.example",
        "DisplayName": name,
        "RecipientTypeDetails": kind,
        "GrantSendOnBehalfTo": [],
    }


def entra(name: str, *, seen: float | None = 1, system="Windows", trust="AzureAd", enabled=True, ref="") -> dict:
    return {
        "id": f"obj-{ref or name}",
        "deviceId": f"dev-{ref or name}".lower(),
        "displayName": name,
        "operatingSystem": system,
        "operatingSystemVersion": "10.0.26200.100" if system.startswith("Windows") else "15.1",
        "trustType": trust,
        "accountEnabled": enabled,
        "approximateLastSignInDateTime": ago(seen) if seen is not None else None,
        "registrationDateTime": ago(max(seen, 400)) if seen is not None else None,
    }


def intune(name: str, *, seen: float = 1, system="Windows", owner="company", ref="", device="", serial="") -> dict:
    return {
        "id": f"md-{ref or name}",
        "deviceName": name,
        "operatingSystem": system,
        "osVersion": "10.0.26200.100" if system == "Windows" else "15.1",
        "lastSyncDateTime": ago(seen),
        "enrolledDateTime": ago(max(seen, 300)),
        "managedDeviceOwnerType": owner,
        "manufacturer": "Dell",
        "model": "Latitude 7450",
        "azureADDeviceId": f"dev-{device or name}".lower(),
        "serialNumber": serial,
    }


@dataclass
class World:
    """What Microsoft says about the client. By the rules as they come: 3 people, 4 computers, 2 shared mailboxes."""

    users: list = field(
        default_factory=lambda: [
            person("Ann Ash", "sku-bp"),
            person("Bob Birch", "sku-bp", "sku-flow"),
            person("Cat Cole", "sku-unlisted"),  # a licence the client's own list no longer has
            person("Dan Dale", "sku-bp", enabled=False),
            person("Eve Elm", "sku-flow"),
            person("Fay Fern"),
            person("Guy Gale", "sku-bp", kind="Guest", upn="guy_other.example#EXT#@seats.example"),
            person("Info Desk", "sku-bp", upn="info@seats.example"),
            person("Room One", upn="room1@seats.example", enabled=False),
            person("svc-backup", "sku-bp", upn="svc-backup@seats.example"),
            person("Break Glass", upn="breakglass@seats.example"),
        ]
    )
    skus: list = field(default_factory=lambda: [*copy.deepcopy(SKUS), FREE])
    mailboxes: list = field(
        default_factory=lambda: [
            mailbox("Ann Ash", "UserMailbox"),
            mailbox("Info Desk"),
            mailbox("Sales Team"),
            mailbox("Room One", "RoomMailbox"),
        ]
    )
    entra: list = field(
        default_factory=lambda: [
            entra("PC-ANN"),
            entra("PC-BOB", seen=120),  # Entra ID hasn't seen it lately, but Intune has
            entra("PC-OLD", seen=200),
            entra("PC-OFF", enabled=False),
            entra("PC-HOME", trust="Workplace"),
            entra("SRV-01", system="Windows Server 2022", trust="ServerAd"),
            entra("MacBook Pro", system="MacOS", ref="mac1"),
            entra("MacBook Pro", system="MacOS", ref="mac2"),
            entra("PC-ANN", seen=300, trust="ServerAd", ref="ann-before"),
            entra("Ann's iPhone", system="iOS"),
            entra("Printer", system="Printer"),
        ]
    )
    intune: list = field(default_factory=lambda: [intune("PC-ANN"), intune("PC-BOB", seen=3)])
    refuse: tuple = ()  # paths Microsoft answers 403 to
    fail: tuple = ()  # and 400 to, so the collection fails

    def mock(self, rsps) -> None:
        def answer(path: str, items: list) -> None:
            if path in self.refuse:
                rsps.get(f"{V1}{path}", status=REFUSED[0], json=REFUSED[1])
            elif path in self.fail:
                rsps.get(f"{V1}{path}", status=400, json={"error": {"code": "BadRequest", "message": "Refused"}})
            else:
                paged(rsps, f"{V1}{path}", items)

        answer("/organization", [{"id": "org", "displayName": "Seats", "verifiedDomains": []}])
        answer("/subscribedSkus", self.skus)
        answer("/directory/subscriptions", [])
        answer("/users", self.users)
        answer("/devices", self.entra)
        answer("/deviceManagement/managedDevices", self.intune)
        answer("/informationProtection/bitlocker/recoveryKeys", [])
        answer("/directory/deviceLocalCredentials", [])
        mock_exchange(rsps, {"Get-Mailbox": self.mailboxes})


def collect(db, tenant_id: int, world: World | None = None, *, at: datetime | None = None, only=SOURCES) -> dict:
    """Collect the client as the worker would, and (``at``) have it finish then. Returns each run's status."""
    out = {}

    def graph(tenant, connection):
        return GraphClient(lambda: "t", session=requests.Session(), sleep=lambda s: None, tenant=tenant["tenant_ref"])

    def exchange(tenant, connection):
        return ExchangeClient(tenant["tenant_ref"], lambda: "t", session=requests.Session(), sleep=lambda s: None)

    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        (world or World()).mock(rsps)
        for source in only:
            store.enqueue_run(db, tenant_id, source)
            run = store.claim_next_run(db)
            out[source] = execute_run(db, run, graph, exchange)
            if at is not None:
                db.execute(
                    "UPDATE runs SET finished_at = ? WHERE id = ?", (at.strftime("%Y-%m-%dT%H:%M:%SZ"), run["id"])
                )
    db.execute("DELETE FROM tasks WHERE status = 'queued'")
    return out
