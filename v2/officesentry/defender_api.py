"""Microsoft Defender for Endpoint's own API: app-only, read-only.

Graph gives Defender's alerts, but not the software on each device, its weaknesses or what Defender recommends:

    GET https://api.security.microsoft.com/api/machines/SoftwareInventoryByMachine

It needs its own read-only permissions on the "WindowsDefenderATP" resource, not Graph's. A client that has never had
Defender for Endpoint may not have that resource at all, so a refused token means "not approved" here, never a failed
sign-in for the whole run.

The rules match ``sharepoint_api.py``: GET only, a token is only ever sent to Defender's own host, 429 and 5xx are
retried after ``Retry-After``, and every request is counted and, with the worker's ``limiter``, paced
(``endpoints.DEFENDER``). The exports run to tens of thousands of rows, so :meth:`DefenderClient.pages` hands them
over a page at a time.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from urllib.parse import urlsplit

import requests

from . import clouds, endpoints
from .graph import USER_AGENT, GraphClient, PagedResult
from .ratelimit import Limiter, Telemetry, claims, to_pause

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRY_AFTER = 300
UNLICENSED_CODES = {"DisabledFeature"}  # "Tenant feature isn't enabled"
UNLICENSED_MESSAGES = ("no active license", "not licensed", "no license")


class DefenderError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"Defender {status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


class DefenderAccessDenied(DefenderError):
    """The client hasn't approved the permission, or has no Defender for Endpoint to approve it for."""


class DefenderUnlicensed(DefenderError):
    """Defender for Endpoint says this client's licences don't include what was asked for."""


def _parse_error(resp: requests.Response) -> DefenderError:
    code, message = "unknown", resp.text[:300] or resp.reason or ""
    try:
        err = resp.json().get("error") or {}
        code, message = err.get("code", code), err.get("message", message)
    except (ValueError, AttributeError):
        pass
    message = str(message)
    if resp.status_code in (401, 403):
        if code in UNLICENSED_CODES or any(m in message.lower() for m in UNLICENSED_MESSAGES):
            return DefenderUnlicensed(resp.status_code, code, message)
        return DefenderAccessDenied(resp.status_code, code, message)
    return DefenderError(resp.status_code, code, message)


class DefenderClient:
    def __init__(
        self,
        token_provider: Callable[[], str],
        *,
        session: requests.Session | None = None,
        max_retries: int = 6,
        timeout: int = 180,  # a page of an export is several megabytes
        sleep: Callable[[float], None] = time.sleep,
        cloud: str | None = None,
        limiter: Limiter | None = None,
        telemetry: Telemetry | None = None,
        app: str = "",
        tenant: str = "",
    ):
        self.root = clouds.get(cloud).defender
        if not self.root:
            raise ValueError("Microsoft doesn't offer the Defender for Endpoint API in this cloud")
        self.limiter = limiter
        self.telemetry = telemetry or Telemetry()
        self.app, self.tenant = app, tenant
        self._token_provider = token_provider
        self._session = session or requests.Session()
        self._max_retries = max_retries
        self._timeout = timeout
        self._sleep = sleep

    def _get(self, url: str, params: dict | None) -> dict:
        if not url.startswith(f"{self.root}/api/"):
            raise ValueError(f"refusing to send a Defender token to {urlsplit(url).netloc}")
        endpoint = endpoints.defender(url)
        key = endpoints.defender_key(url)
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
                answer = self._session.get(url, params=params, headers=headers, timeout=self._timeout)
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
                log.info("Defender %s on %s; retrying in %ss", status, key, delay)
                if status == 429 and self.limiter:
                    self.limiter.pause(to_pause(taken), delay)
                self._sleep(delay)
                attempt += 1
                continue
            if failure is not None:
                error = DefenderError(0, "network_error", str(failure))
                error.asked = key
                raise error from failure
            if not answer.ok:
                error = _parse_error(answer)
                error.asked = key
                raise error
            try:
                return answer.json() if answer.content else {}
            except ValueError as exc:
                raise DefenderError(status, "bad_answer", "Microsoft's answer couldn't be read") from exc

    def pages(self, path: str, params: dict | None = None, *, max_pages: int = 100) -> Iterator[PagedResult]:
        """Each page of ``value``, following ``@odata.nextLink``. The last one is ``truncated`` when there were more
        than ``max_pages``."""
        if not path.startswith("/"):
            raise ValueError(f"Defender path must start with '/': {path!r}")
        url: str | None = f"{self.root}/api{path}"
        for number in range(1, max_pages + 1):
            data = self._get(url, params if number == 1 else None)
            value = data.get("value")
            url = self._next(data.get("@odata.nextLink"))
            yield PagedResult(
                items=[i for i in value if isinstance(i, dict)] if isinstance(value, list) else [],
                truncated=bool(url) and number == max_pages,
                pages=number,
            )
            if not url:
                return

    def _next(self, link) -> str | None:
        """The next page's address on this client's own host: Microsoft can name the API's older host in it, and a
        token never goes to a host taken from an answer."""
        if not isinstance(link, str) or not link:
            return None
        parts = urlsplit(link)
        if not parts.path.startswith("/api/"):
            raise DefenderError(0, "bad_answer", "Microsoft's link to the next page couldn't be read")
        return f"{self.root}{parts.path}?{parts.query}"

    def get_all(self, path: str, params: dict | None = None, *, max_pages: int = 100) -> PagedResult:
        result = PagedResult()
        for page in self.pages(path, params, max_pages=max_pages):
            result.items.extend(page.items)
            result.truncated, result.pages = page.truncated, page.pages
        return result


def beside(graph: GraphClient) -> DefenderClient | None:
    """A client that signs in as ``graph``'s app with the same certificate and shares its session, limiter and
    telemetry. None when ``graph`` can't sign in to other resources, or its cloud has no such API."""
    if graph.resource_tokens is None or not graph.cloud.defender:
        return None
    provider = graph.resource_tokens(graph.cloud.defender_resource)

    def token() -> str:
        try:
            return provider()
        except Exception as exc:
            code, message = getattr(exc, "code", "token"), getattr(exc, "message", str(exc))
            if code == "network_error":
                raise DefenderError(0, code, message) from exc
            raise DefenderAccessDenied(401, code, message) from exc  # no approval for this resource yet

    return DefenderClient(
        token,
        session=graph._session,
        sleep=graph._sleep,
        cloud=graph.cloud.key,
        limiter=graph.limiter,
        telemetry=graph.telemetry,
        app=graph.app,
        tenant=graph.tenant,
    )
