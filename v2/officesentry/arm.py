"""Azure Resource Manager: app-only, read-only.

What a client has in Azure (subscriptions, servers, backups, who holds which role) isn't in Microsoft Graph. It comes
from Azure's own API:

    GET https://management.azure.com/subscriptions/<id>/resources?api-version=2021-04-01

(other hosts in the national clouds, see ``clouds.py``). Office Sentry signs in as the same shared app, and no
permission on the app opens it: the client gives the app Azure's Reader role on its own subscriptions, and only for
the clients Azure is switched on for (``azure.py``).

The rules match ``sharepoint_api.py``, and are a little tighter:

* GET only. Azure's read-only questions that take a POST (Resource Graph, cost queries) aren't used.
* Only the paths in ``endpoints.AZURE``, with the version named there. Anything else is refused before it's sent.
* A token is only ever sent to the cloud's own Azure host. The address of the next page comes from Microsoft's
  answer, so only its query is used, and only when it points at the same list of the same subscription.
* 429 and 5xx are retried after ``Retry-After``; every request is counted and, with the worker's ``limiter``, paced.

A resource's ID is text from the client's Azure. ``Resource.parse`` takes one apart, and ``Resource.path`` builds a
path from the parts, each escaped, so an odd name can't turn into another address.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qsl, quote, urlsplit

import requests

from . import clouds, endpoints
from .graph import USER_AGENT, GraphClient, PagedResult
from .ratelimit import Limiter, Telemetry, claims, to_pause

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRY_AFTER = 300
GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z", re.IGNORECASE)
# How Azure says a subscription has never used a service, or its directory hasn't the licence for it (eligible roles
# need Entra ID P2), so it has none of what was asked for. Each service words its own ("Subscription Not Registered",
# "MissingSubscriptionRegistration"), so these are compared without spaces or case.
NOT_REGISTERED = {
    "missingsubscriptionregistration",
    "subscriptionnotregistered",
    "missingregistrationforresourceprovider",
    "nonregisteredsubscription",
    "aadpremiumlicenserequired",
}


class ArmError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"Azure {status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


class ArmAccessDenied(ArmError):
    """The app doesn't hold a role that allows this, or can't sign in to Azure for this client at all."""


class ArmNotRegistered(ArmError):
    """The subscription has never used the service asked about, or hasn't the licence for it."""


@dataclass(frozen=True)
class Resource:
    """A resource's ID, taken apart. Azure ignores case in one, so compare ``key``, never the text."""

    subscription: str
    group: str
    provider: str  # "Microsoft.Compute"
    kind: str  # "virtualMachines", or "servers/databases" for one inside another
    name: str  # the last name in it
    parent: str = ""  # the name of what it's inside, for a resource inside another

    @classmethod
    def parse(cls, resource_id) -> Resource | None:
        """The parts of ``/subscriptions/…/resourceGroups/…/providers/…``, or None when it isn't one of those."""
        parts = resource_id.strip("/").split("/") if isinstance(resource_id, str) else []
        if len(parts) < 8 or len(parts) % 2 or {"", ".", ".."} & set(parts):
            return None
        if [parts[0].lower(), parts[2].lower(), parts[4].lower()] != ["subscriptions", "resourcegroups", "providers"]:
            return None
        if not GUID.match(parts[1]):
            return None
        names = parts[7::2]
        return cls(parts[1], parts[3], parts[5], "/".join(parts[6::2]), names[-1], names[-2] if len(names) > 1 else "")

    @property
    def type(self) -> str:
        return f"{self.provider}/{self.kind}"

    def path(self, inside: str) -> str:
        """The path of what's directly inside this resource (``instanceView``). For one that isn't itself inside
        another."""
        parts = ("subscriptions", self.subscription, "resourceGroups", self.group, "providers")
        parts += (self.provider, self.kind, self.name, inside)
        return "/" + "/".join(quote(p, safe="") for p in parts)


def key(resource_id) -> str:
    """An ID as it's compared: Azure writes the same one in different cases from one answer to the next."""
    return resource_id.strip("/").lower() if isinstance(resource_id, str) else ""


def _parse_error(resp: requests.Response) -> ArmError:
    code, message = "unknown", resp.text[:300] or resp.reason or ""
    try:
        body = resp.json()
        err = body.get("error") or body
        code, message = err.get("code") or code, err.get("message") or message
    except (ValueError, AttributeError):
        pass
    code, message = str(code), str(message)
    if re.sub(r"[^a-z]", "", code.lower()) in NOT_REGISTERED:
        return ArmNotRegistered(resp.status_code, code, message)
    if resp.status_code in (401, 403):
        return ArmAccessDenied(resp.status_code, code, message)
    return ArmError(resp.status_code, code, message)


class ArmClient:
    def __init__(
        self,
        token_provider: Callable[[], str],
        *,
        session: requests.Session | None = None,
        max_retries: int = 6,
        timeout: int = 60,
        sleep: Callable[[float], None] = time.sleep,
        cloud: str | None = None,
        limiter: Limiter | None = None,
        telemetry: Telemetry | None = None,
        app: str = "",
        tenant: str = "",
    ):
        self.root = clouds.get(cloud).azure
        self.limiter = limiter
        self.telemetry = telemetry or Telemetry()
        self.app, self.tenant = app, tenant
        self._token_provider = token_provider
        self._session = session or requests.Session()
        self._max_retries = max_retries
        self._timeout = timeout
        self._sleep = sleep

    def _get(self, path: str, params: dict) -> dict:
        endpoint = endpoints.azure(path)
        odd = "?" in path or "#" in path or {".", ".."} & set(path.split("/"))
        if endpoint is None or odd or not path.startswith("/subscriptions"):
            raise ValueError(f"{path!r} isn't one of the Azure addresses Office Sentry reads")
        key = endpoint.key()
        taken = claims(endpoint, self.app, self.tenant, graph=False) if self.limiter else []
        attempt = 0
        while True:
            waited = self.limiter.acquire(taken) if self.limiter else 0.0
            headers = {
                "Authorization": f"Bearer {self._token_provider()}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            }
            status, delay, answer, failure = 0, 0.0, None, None
            try:
                answer = self._session.get(
                    self.root + path, params=params, headers=headers, timeout=self._timeout, allow_redirects=False
                )
                status = answer.status_code
            except (requests.ConnectionError, requests.Timeout) as exc:
                failure = exc
            retry = (failure is not None or status in RETRY_STATUSES) and attempt < self._max_retries
            if retry:
                value = answer.headers.get("Retry-After", "").strip() if answer is not None else ""
                delay = min(float(value), MAX_RETRY_AFTER) if value.isdigit() else float(min(2**attempt, 60))
            self.telemetry.request(
                key,
                endpoint,
                status=status,
                limiter_wait=waited,
                retry_wait=delay,
                headers=answer.headers if answer is not None else None,
            )
            if retry:
                log.info("Azure %s on %s; retrying in %ss", status, key, delay)
                if status == 429 and self.limiter:
                    self.limiter.pause(to_pause(taken), delay)
                self._sleep(delay)
                attempt += 1
                continue
            if failure is not None:
                error = ArmError(0, "network_error", str(failure))
                error.asked = key
                raise error from failure
            if status != 200:
                error = _parse_error(answer)
                error.asked = key
                raise error
            try:
                body = answer.json()
            except ValueError as exc:
                raise ArmError(status, "bad_answer", "Microsoft's answer couldn't be read") from exc
            return body if isinstance(body, dict) else {}

    def get(self, path: str, params: dict | None = None) -> dict:
        return self._get(path, self._versioned(path, params))

    def get_all(self, path: str, params: dict | None = None, *, max_pages: int = 100) -> PagedResult:
        """Every item of a list, following ``nextLink``; ``truncated`` when there were more than ``max_pages``."""
        result = PagedResult()
        query: dict | None = self._versioned(path, params)
        while query is not None:
            if result.pages >= max_pages:
                result.truncated = True
                break
            data = self._get(path, query)
            value = data.get("value")
            result.items.extend(i for i in value if isinstance(i, dict)) if isinstance(value, list) else None
            result.pages += 1
            query = self._next(path, data.get("nextLink"))
        return result

    @staticmethod
    def _versioned(path: str, params: dict | None) -> dict:
        endpoint = endpoints.azure(path)
        return {"api-version": endpoint.versions[0] if endpoint else "", **(params or {})}

    @staticmethod
    def _next(path: str, link) -> dict | None:
        """The query that asks for the next page. The link comes from an answer, so the host and path in it are only
        checked, never used."""
        if not isinstance(link, str) or not link:
            return None
        parts = urlsplit(link)
        if parts.path.replace("//", "/").strip("/").lower() != path.strip("/").lower():
            raise ArmError(0, "bad_answer", "Microsoft's link to the next page couldn't be read")
        return dict(parse_qsl(parts.query, keep_blank_values=True))


def beside(graph: GraphClient) -> ArmClient | None:
    """A client that signs in as ``graph``'s app with the same certificate and shares its session, limiter and
    telemetry. None when ``graph`` can't sign in to other resources."""
    if graph.resource_tokens is None or not graph.cloud.azure:
        return None
    provider = graph.resource_tokens(graph.cloud.azure)

    def token() -> str:
        try:
            return provider()
        except Exception as exc:
            code, message = getattr(exc, "code", "token"), getattr(exc, "message", str(exc))
            if code == "network_error":
                raise ArmError(0, code, message) from exc
            raise ArmAccessDenied(401, code, message) from exc

    return ArmClient(
        token,
        session=graph._session,
        sleep=graph._sleep,
        cloud=graph.cloud.key,
        limiter=graph.limiter,
        telemetry=graph.telemetry,
        app=graph.app,
        tenant=graph.tenant,
    )
