"""Microsoft Graph client: app-only, read-only, throttling-aware.

Design rules (each one fixes a v1 bug):

* Paths are relative to the API version, e.g. ``client.get_all("/users")``.
  Passing ``"/v1.0/..."`` or ``"/beta/..."`` raises instead of silently
  requesting ``/v1.0/v1.0/...``. Use ``version="beta"`` for beta endpoints.
* Absolute URLs (``@odata.nextLink``) must point at the client's own cloud's
  Graph host (graph.microsoft.com, graph.microsoft.us...; see ``clouds.py``),
  so a bearer token is never sent anywhere else.
* 429 and 5xx are retried, honouring ``Retry-After`` (seconds or an HTTP
  date); without it the exponential backoff is jittered so retries from
  parallel callers don't land together. :func:`is_transient` tells callers
  when a failure (timeout, 5xx) might succeed as a smaller query.
* Paging never stops silently: ``PagedResult.truncated`` says if it did.
* Only GET is exposed. Office Sentry never changes a tenant.
* With a ``limiter`` (the worker's), each request first waits for Microsoft's
  throttling limits shared by every thread (``ratelimit.py``, limits per
  endpoint in ``endpoints.py``), and a 429 pauses the other threads too.
  Every request is counted in ``telemetry``.
* Requests carry the ``User-Agent`` decoration Microsoft prioritises
  (``ISV|company|app/version``).
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import requests

from . import __version__, clouds, endpoints
from .ratelimit import Limiter, Telemetry, claims, to_pause

log = logging.getLogger(__name__)

GRAPH_ROOT = clouds.get(clouds.DEFAULT).graph  # commercial; a client for another cloud uses its own
VERSIONS = ("v1.0", "beta")
RETRY_STATUSES = {429, 500, 502, 503, 504}
# Failures that a smaller or narrower query may avoid: no response (status 0)
# or a server error. 429 is excluded: more, smaller queries only throttle harder.
TRANSIENT_STATUSES = {0, 500, 502, 503, 504}
MAX_RETRY_AFTER = 300
# Microsoft prioritises decorated traffic (SharePoint throttling guidance): ISV|CompanyName|AppName/Version.
USER_AGENT = f"ISV|OfficeSentry|OfficeSentry/{__version__}"

# Error codes Graph returns when a feature needs a licence the tenant lacks
# (for example signInActivity or sign-in logs without Entra ID P1).
LICENSE_ERROR_CODES = {
    "Authentication_RequestFromNonPremiumTenantOrB2CTenant",
    "Authentication_RequestFromUnsupportedUserRole",
    "AadPremiumLicenseRequired",
}
# Messages that say the same with a generic code: Identity Protection on a tenant without Entra ID P2 answers
# 403 "Forbidden" with "Your tenant is not licensed for this feature." (seen on the test tenant).
LICENSE_ERROR_MESSAGES = ("premium license", "not licensed for this feature")

# Intune's 400 for an address its service doesn't have (seen on a real tenant, Dec 2026).
NO_ROUTE = "no odata route exists"


class GraphError(Exception):
    def __init__(self, status: int, code: str, message: str, request_id: str = ""):
        super().__init__(f"Graph {status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id
        self.asked = ""  # the call it answers, as telemetry names it ("v1.0 /users/{id}/drive")


class LicenseRequired(GraphError):
    """The tenant's licences don't include the feature this call needs."""


class PermissionMissing(GraphError):
    """The app lacks a permission, or admin consent was not granted."""


class NotOffered(GraphError):
    """Microsoft doesn't answer at this address, though its documentation or metadata may list it. Intune says so with
    a 400, "No OData route exists". Asking again, or approving a permission, won't change it."""


def is_transient(exc: Exception) -> bool:
    """True for a Graph timeout or server error that survived the client's retries."""
    return isinstance(exc, GraphError) and exc.status in TRANSIENT_STATUSES


def unanswered(exc: Exception) -> bool:
    """Whether Microsoft gave no answer (an error of its own, a timeout, or too busy after every retry), so what was
    read last is still the best there is. A refusal, or something that's locked or gone, is an answer."""
    return getattr(exc, "status", None) in (*TRANSIENT_STATUSES, 429)


@dataclass
class PagedResult:
    items: list = field(default_factory=list)
    truncated: bool = False
    pages: int = 0
    # The ``@odata.deltaLink`` of a delta query's last page: fetching it later returns only what changed since.
    delta_link: str | None = None


def _parse_error(resp: requests.Response) -> GraphError:
    code, message, request_id = "unknown", resp.text[:300], ""
    try:
        err = resp.json().get("error", {})
        code = err.get("code", code)
        message = err.get("message", message)
        request_id = (err.get("innerError") or {}).get("request-id", "")
    except ValueError:
        pass
    if code in LICENSE_ERROR_CODES or any(m in str(message).lower() for m in LICENSE_ERROR_MESSAGES):
        cls = LicenseRequired
    elif NO_ROUTE in str(message).lower():
        cls = NotOffered
    elif resp.status_code == 403 or code == "Authorization_RequestDenied":
        cls = PermissionMissing
    else:
        cls = GraphError
    return cls(resp.status_code, code, message, request_id)


class GraphClient:
    def __init__(
        self,
        token_provider: Callable[[], str],
        *,
        session: requests.Session | None = None,
        max_retries: int = 6,
        timeout: int = 60,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[], float] = random.random,
        cloud: str | None = None,
        limiter: Limiter | None = None,
        telemetry: Telemetry | None = None,
        app: str = "",
        tenant: str = "",
        resource_tokens: Callable[[str], Callable[[], str]] | None = None,
    ):
        self.cloud = clouds.get(cloud)
        self.root = self.cloud.graph
        # A token provider for another of the cloud's resources (a SharePoint host), signing in as the same app
        # with the same certificate; None when this client can't (``sharepoint_api.beside``).
        self.resource_tokens = resource_tokens
        self.limiter = limiter
        self.telemetry = telemetry or Telemetry()
        self.app, self.tenant = app, tenant  # who the limiter's app-wide and per-tenant buckets belong to
        self._token_provider = token_provider
        # Why signing in failed, once it has: a collector that reads item by item carries on past a failed
        # item, so the worker fails the run with this rather than store what such a run read (nothing).
        self.sign_in_error: GraphError | None = None
        self._session = session or requests.Session()
        self._max_retries = max_retries
        self._timeout = timeout
        self._sleep = sleep
        self._jitter = jitter

    @classmethod
    def from_certificate(
        cls, tenant_ref: str, client_id: str, key_pem: str, thumbprint: str, cloud: str | None = None, **kwargs
    ) -> GraphClient:
        from .msauth import TokenError, shared_certificate_token_provider

        root = clouds.get(cloud).graph
        provider = shared_certificate_token_provider(tenant_ref, client_id, key_pem, thumbprint, root, cloud)

        def token() -> str:
            try:
                return provider()
            except TokenError as exc:
                # Not reaching Microsoft is a network failure like any other, not a refused sign-in.
                raise GraphError(0 if exc.code == "network_error" else 401, exc.code, exc.message) from exc

        def resource_tokens(resource: str) -> Callable[[], str]:
            return shared_certificate_token_provider(tenant_ref, client_id, key_pem, thumbprint, resource, cloud)

        return cls(token, cloud=cloud, app=client_id, tenant=tenant_ref, resource_tokens=resource_tokens, **kwargs)

    # -- URL handling ------------------------------------------------------

    @staticmethod
    def build_url(path: str, version: str = "v1.0", root: str = GRAPH_ROOT) -> str:
        """The full URL for a version-relative path, on ``root`` (the client's cloud's Graph host)."""
        if version not in VERSIONS:
            raise ValueError(f"unknown Graph version {version!r}")
        if path.startswith("https://"):
            if not path.startswith(root + "/"):
                raise ValueError(f"refusing to send a Graph token to {path.split('/')[2]}")
            return path
        if not path.startswith("/"):
            raise ValueError(f"Graph path must start with '/': {path!r}")
        if path.split("/")[1] in VERSIONS:
            raise ValueError(f"Graph path {path!r} includes the API version; pass version= instead")
        return f"{root}/{version}{path}"

    # -- Requests ----------------------------------------------------------

    def _get(self, url: str, params: dict | None, headers: dict | None, transient_retries: int | None = None) -> dict:
        # Timeouts and server errors get ``transient_retries`` (when a caller has a cheaper fallback, such as
        # asking for less); throttling (429) always gets the full count, since asking again sooner won't help.
        limit = self._max_retries if transient_retries is None else min(transient_retries, self._max_retries)
        endpoint = endpoints.graph(url, params)
        key = endpoints.graph_key(url, params)
        taken = claims(endpoint, self.app, self.tenant) if self.limiter else []
        attempt = failures = 0
        while True:
            waited = self.limiter.acquire(taken) if self.limiter else 0.0
            hdrs = {
                "Authorization": f"Bearer {self._token()}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            }
            if headers:
                hdrs.update(headers)
            try:
                resp = self._session.get(url, params=params, headers=hdrs, timeout=self._timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                retry = attempt < self._max_retries and failures < limit
                delay = self._backoff(attempt) if retry else 0.0
                self.telemetry.request(key, endpoint, status=0, limiter_wait=waited, retry_wait=delay)
                if not retry:
                    error = GraphError(0, "network_error", str(exc))
                    error.asked = key
                    raise error from exc
                self._sleep(delay)
                attempt += 1
                failures += 1
                continue

            throttled = resp.status_code == 429
            retry = (
                resp.status_code in RETRY_STATUSES and attempt < self._max_retries and (throttled or failures < limit)
            )
            delay = self._retry_after(resp, attempt) if retry else 0.0
            self.telemetry.request(
                key, endpoint, status=resp.status_code, limiter_wait=waited, retry_wait=delay, headers=resp.headers
            )
            if retry:
                failures += not throttled
                log.info("Graph %s on %s; retrying in %ss", resp.status_code, url, delay)
                if resp.status_code == 429 and self.limiter:
                    # Hold the other threads using the same limits too, not just this one.
                    self.limiter.pause(to_pause(taken, resp.headers.get("x-ms-throttle-scope", "")), delay)
                self._sleep(delay)
                attempt += 1
                continue
            if not resp.ok:
                error = _parse_error(resp)
                error.asked = key
                raise error
            return resp.json()

    def _token(self) -> str:
        """A token for the next request. Once signing in has failed, every later request fails the same way
        without asking Microsoft again: the run is failed with it anyway."""
        if self.sign_in_error is not None:
            raise self.sign_in_error
        try:
            return self._token_provider()
        except GraphError as exc:
            self.sign_in_error = exc
            raise

    def _backoff(self, attempt: int) -> float:
        """Exponential backoff with "equal jitter": between half and all of 2**attempt (max 60s)."""
        base = float(min(2**attempt, 60))
        return base / 2 + self._jitter() * base / 2

    def _retry_after(self, resp: requests.Response, attempt: int) -> float:
        """Wait what Microsoft asks (plus up to a second of jitter), else back off."""
        value = resp.headers.get("Retry-After", "").strip()
        seconds: float | None = None
        if value.isdigit():
            seconds = float(value)
        elif value:
            try:
                seconds = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
            except (TypeError, ValueError, IndexError):
                seconds = None
        if seconds is None:
            return self._backoff(attempt)
        return min(max(seconds, 0.0), MAX_RETRY_AFTER) + self._jitter()

    def get(
        self,
        path: str,
        params: dict | None = None,
        *,
        version: str = "v1.0",
        headers: dict | None = None,
        transient_retries: int | None = None,
    ) -> dict:
        return self._get(self.build_url(path, version, self.root), params, headers, transient_retries)

    def get_all(
        self,
        path: str,
        params: dict | None = None,
        *,
        version: str = "v1.0",
        headers: dict | None = None,
        max_pages: int = 1000,
        transient_retries: int | None = None,
        stop: Callable[[], bool] | None = None,
    ) -> PagedResult:
        """Follow ``@odata.nextLink`` and return every item of ``value``.

        ``stop`` is asked before each page; when it says so, the result is cut there and marked truncated (a
        collector's time budget).
        """
        result = PagedResult()
        url: str | None = self.build_url(path, version, self.root)
        first = True
        while url:
            if result.pages >= max_pages:
                result.truncated = True
                log.warning("Stopped paging %s after %s pages", path, max_pages)
                break
            if stop is not None and stop():
                result.truncated = True
                break
            data = self._get(
                self.build_url(url, version, self.root), params if first else None, headers, transient_retries
            )
            first = False
            result.items.extend(data.get("value", []))
            result.pages += 1
            url = data.get("@odata.nextLink")
            if not url:
                result.delta_link = data.get("@odata.deltaLink")
        return result
