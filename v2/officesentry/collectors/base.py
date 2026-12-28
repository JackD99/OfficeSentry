"""Collector interface and registry.

A collector reads one area of a tenant and writes a snapshot: objects (one per
user, role, policy...) and metrics (numbers for trends). Collectors never
write to the tenant and never render anything; reports read the snapshots.
"""

from __future__ import annotations

import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar

from .. import arm, defender_api, extra_data, faults, purview, store
from ..auditlog.feed import FeedClient
from ..db import transaction
from ..defender_api import DefenderClient
from ..exchange import ExchangeClient
from ..graph import GraphClient, unanswered
from ..purview import PurviewClient
from ..text import listed, plural

UNANSWERED = "Microsoft didn't answer for"  # how the warning of ``note_missed`` starts

REGISTRY: dict[str, type[Collector]] = {}


class NothingToRead(Exception):
    """A collector that reads what others collected found none of it (say sign-in has never worked), so it
    asked Microsoft nothing. The run fails with this reason rather than succeeding with nothing in it."""


def register(cls: type[Collector]) -> type[Collector]:
    if cls.key in REGISTRY:
        raise ValueError(f"duplicate collector key {cls.key!r}")
    REGISTRY[cls.key] = cls
    return cls


def core() -> list[str]:
    """Every data source collected for every client, in run order: all but the add-ons'."""
    return [key for key, cls in REGISTRY.items() if not cls.addon]


def for_tenant(conn, tenant) -> list[str]:
    """The data sources collected for ``tenant``: every core one, and each add-on's where it's on."""
    return [key for key, cls in REGISTRY.items() if not cls.addon or cls.applies(conn, tenant)]


@dataclass
class RunContext:
    conn: object
    run_id: int
    tenant: dict
    graph: GraphClient
    capabilities: dict = field(default_factory=dict)
    client_id: str | None = None  # the app (client) ID Office Sentry signs in to this tenant as
    warnings: list[str] = field(default_factory=list)
    truncated: bool = False
    unread: Counter = field(default_factory=Counter)  # how many of each thing Microsoft didn't answer for
    faults: list[dict] = field(default_factory=list)  # why each part that couldn't be read wasn't (``faults.of``)
    exchange_factory: Callable[[], ExchangeClient] | None = None
    _exchange: ExchangeClient | None = None
    feed_factory: Callable[[], FeedClient] | None = None
    _feed: FeedClient | None = None
    defender_factory: Callable[[], DefenderClient] | None = None
    _defender: DefenderClient | None = None
    _purview: PurviewClient | None = None
    _arm: arm.ArmClient | None = None
    # A read through the day (``daytime.DayContext``), of what changed since ``since``.
    by_day: ClassVar[bool] = False
    since: datetime | None = None

    @property
    def exchange(self) -> ExchangeClient:
        """Exchange admin API client, created on first use (most collectors don't need it)."""
        if self._exchange is None:
            if self.exchange_factory is None:
                raise RuntimeError("no Exchange client configured for this run")
            self._exchange = self.exchange_factory()
        return self._exchange

    @property
    def feed(self) -> FeedClient:
        """The audit log add-on's feed client (``auditlog/feed.py``), signed in as the add-on's own app, created
        on first use. Only the add-on's collector uses it."""
        if self._feed is None:
            if self.feed_factory is None:
                raise RuntimeError("no audit feed client configured for this run")
            self._feed = self.feed_factory()
        return self._feed

    @property
    def defender(self) -> DefenderClient:
        """Defender for Endpoint's API (``defender_api.py``), signed in as the Defender app (``defender_app.py``),
        created on first use. Without a factory it signs in as Graph's app does, which only ``live-test``'s one test
        app is allowed to. Raises ``DefenderAccessDenied`` when there's nothing to sign in as."""
        if self._defender is None:
            self._defender = self.defender_factory() if self.defender_factory else defender_api.beside(self.graph)
            if self._defender is None:
                raise defender_api.DefenderAccessDenied(401, "no_app", "no app is set up to sign in to Defender with")
        return self._defender

    @property
    def purview(self) -> PurviewClient:
        """Microsoft Purview's read-only commands (``purview.py``), signed in as the same app as Graph, created on
        first use. A refusal raises ``PurviewAccessDenied`` (an ``ExchangeAccessDenied``) and says nothing about
        Exchange."""
        if self._purview is None:
            self._purview = purview.beside(self.graph, self._first_domain())
            if self._purview is None:
                raise purview.PurviewAccessDenied(401, "no_certificate", "this app connection can't sign in to Purview")
        return self._purview

    def _first_domain(self) -> str:
        """The domain the client's tenant was made with (contoso.onmicrosoft.com): from its last profile, or asked for
        when there's none yet (a new client's first collection). Without it Purview answers 500 to every command."""
        run = store.latest_run(self.conn, self.tenant["id"], "tenant_profile")
        orgs = store.run_objects(self.conn, run["id"], "organization") if run else []
        orgs = orgs or self.graph.get("/organization", params={"$select": "verifiedDomains"}).get("value", [])
        for org in orgs:
            for domain in org.get("verifiedDomains") or []:
                if domain.get("isInitial") and isinstance(domain.get("name"), str):
                    return domain["name"]
        return ""

    @property
    def arm(self) -> arm.ArmClient:
        """Azure's own API (``arm.py``), signed in as the same app as Graph, created on first use. Only the Azure
        data sources use it, for the clients Azure is switched on for."""
        if self._arm is None:
            self._arm = arm.beside(self.graph)
            if self._arm is None:
                raise arm.ArmAccessDenied(401, "no_certificate", "this app connection can't sign in to Azure")
        return self._arm

    def keeps_extra(self, key: str) -> bool:
        """Whether this extra data (a key of ``extra_data.ITEMS``) is kept for the client, who has to have been told
        about it first. When it isn't, don't ask for it, store nothing about it and don't warn."""
        return extra_data.keeps(self.conn, self.tenant["id"], key)

    def log(self, message: str, level: str = "info") -> None:
        store.log_event(self.conn, self.run_id, level, message)

    def warn(self, message: str) -> None:
        """Record a section that could not be collected; the run becomes 'partial'. Said while handling an error, that's
        kept as the reason (``faults.of``)."""
        self.warnings.append(message)
        self._note(sys.exception())
        self.log(message, "warning")

    def _note(self, exc: BaseException | None) -> None:
        if exc is not None and (fault := faults.of(exc)):
            self.faults.append(fault)

    def missed(self, what: str, exc: Exception) -> None:
        """One thing of many ("group", "site") that couldn't be read. When Microsoft didn't answer for it, the run ends
        as partial and says so (``note_missed``), or what's missing would look as if it had been taken away."""
        if unanswered(exc):
            self.unread[what] += 1
            self._note(exc)

    def note_missed(self) -> None:
        """After the collector ran: a warning with what Microsoft didn't answer for."""
        if self.unread:
            self.warn(f"{UNANSWERED} {listed([plural(n, what) for what, n in self.unread.items()])}")
            self.unread.clear()

    def objects(self, kind: str, items: list[tuple[str, dict]]) -> None:
        with transaction(self.conn):
            if extra_data.withheld(self.conn, self.tenant["id"], kind):  # switched off since the collector asked, say
                return
            store.add_objects(self.conn, self.run_id, kind, items)
        self.log(f"Stored {plural(len(items), kind + ' object')}")

    def metric(self, key: str, value: float) -> None:
        store.add_metric(self.conn, self.run_id, self.tenant["id"], key, value)

    def paged(self, result) -> list:
        if result.truncated:
            self.truncated = True
            self.warn("Result was truncated by the page limit")
        return result.items

    def note_exchange_cuts(self) -> None:
        """After the collector ran: a warning for each cmdlet whose answer the Exchange or Purview client cut at its
        page cap (``ExchangeClient.truncated``), so the run is partial and says what's missing."""
        for client in (self._exchange, self._purview):
            if client is None:
                continue
            for cmdlet, pages in client.truncated.items():
                self.truncated = True
                self.warn(f"{cmdlet} returned more than {pages} pages of results; the rest were left out")
            client.truncated.clear()

    def sign_in_failure(self) -> Exception | None:
        """Why signing in to Graph or Exchange failed during the run, if it did. A collector that reads item by
        item counts each refused request as one item it couldn't read and carries on, so without this a run
        that couldn't sign in at all would finish as partial with nothing read, and its checks pass."""
        return getattr(self.graph, "sign_in_error", None) or getattr(self._exchange, "sign_in_error", None)


class Collector:
    key: ClassVar[str]
    title: ClassVar[str]
    description: ClassVar[str] = ""
    nightly: ClassVar[bool] = True
    # Graph application permissions this collector needs (documentation + UI).
    permissions: ClassVar[tuple[str, ...]] = ()
    # Licence capabilities (``capabilities.FLAGS``) this collector can't read anything without, and those
    # that only fill in part of what it reads. Reports and pages say which licence a client is missing from
    # these (``capabilities.report_needs``), so a collector that skips an area on a capability declares it.
    needs: ClassVar[tuple[str, ...]] = ()
    more_with: ClassVar[tuple[str, ...]] = ()
    # An add-on's data source (the audit log add-on's): collected only for the clients ``applies`` names, and
    # never by "collect everything", a client's first collection or the freshness checks.
    addon: ClassVar[bool] = False

    @classmethod
    def applies(cls, conn, tenant) -> bool:
        """Whether this add-on's data source is collected for ``tenant`` now."""
        return not cls.addon

    def collect(self, ctx: RunContext) -> None:
        raise NotImplementedError


GraphFactory = Callable[[dict, dict], GraphClient]
ExchangeFactory = Callable[[dict, dict], ExchangeClient]
