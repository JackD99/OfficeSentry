"""Exchange Online admin API client: app-only and read-only.

Exchange data Graph doesn't expose (mailbox forwarding, mailbox permissions,
shared mailboxes, org-wide mail settings) comes from the same REST endpoint
the ExchangeOnlineManagement module uses:

    POST https://outlook.office365.com/adminapi/beta/{tenant}/InvokeCommand

(or the tenant's national cloud's Exchange host, see ``clouds.py``)
    {"CmdletInput": {"CmdletName": "Get-Mailbox", "Parameters": {...}}}

It is a POST, so read-only is enforced here instead: only the cmdlets in
``READ_ONLY_CMDLETS`` can be called. Never add a cmdlet that isn't ``Get-*``.

The app needs the ``Exchange.ManageAsApp`` permission and, in each tenant,
the Global Reader role assigned to its service principal.

With the worker's ``limiter``, a 429 pauses the tenant's other Exchange calls
too (``ratelimit.py``); Microsoft documents no rate to pace them at. Every
request is counted in ``telemetry`` under its cmdlet.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import ClassVar

import requests

from . import clouds, endpoints
from .graph import USER_AGENT
from .ratelimit import Limiter, Telemetry, claims, to_pause

log = logging.getLogger(__name__)

EXCHANGE_ROOT = clouds.get(clouds.DEFAULT).exchange  # commercial; a client for another cloud uses its own
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_PAGES = 200  # pages of one cmdlet's answer (Exchange sends up to 1,000 results a page) before it's cut

READ_ONLY_CMDLETS = frozenset(
    {
        "Get-Mailbox",
        "Get-MailboxPermission",
        "Get-MailboxStatistics",
        "Get-CASMailbox",
        "Get-InboxRule",
        "Get-Recipient",
        "Get-RecipientPermission",
        "Get-OrganizationConfig",
        "Get-AdminAuditLogConfig",
        "Get-TransportConfig",
        "Get-RemoteDomain",
        "Get-HostedOutboundSpamFilterPolicy",
        "Get-AcceptedDomain",
        "Get-MobileDevice",
        "Get-MobileDeviceStatistics",
        "Get-DistributionGroup",
        "Get-DistributionGroupMember",
        "Get-RoleGroup",
        "Get-RoleGroupMember",
        "Get-MessageTraceV2",
        "Get-MailTrafficSummaryReport",
        "Get-QuarantineMessage",
        "Get-TransportRule",
        "Get-InboundConnector",
        "Get-OutboundConnector",
        "Get-HostedContentFilterPolicy",
        "Get-HostedContentFilterRule",
        "Get-AntiPhishPolicy",
        "Get-AntiPhishRule",
        "Get-MalwareFilterPolicy",
        "Get-MalwareFilterRule",
        "Get-SafeLinksPolicy",
        "Get-SafeLinksRule",
        "Get-SafeAttachmentPolicy",
        "Get-SafeAttachmentRule",
        "Get-EOPProtectionPolicyRule",
        "Get-ATPProtectionPolicyRule",
        "Get-MailTrafficATPReport",
        "Get-SafeLinksAggregateReport",
        "Get-SafeLinksDetailReport",
        "Get-ConfigAnalyzerPolicyRecommendation",
        "Get-TenantAllowBlockListItems",
        "Get-ActiveSyncDeviceAccessRule",
        "Get-ActiveSyncOrganizationSettings",
        "Get-ApplicationAccessPolicy",
        "Get-ArcConfig",
        "Get-AuthenticationPolicy",
        "Get-BlockedConnector",
        "Get-BlockedSenderAddress",
        "Get-DkimSigningConfig",
        "Get-DynamicDistributionGroup",
        "Get-ExternalInOutlook",
        "Get-HostedConnectionFilterPolicy",
        "Get-HostedOutboundSpamFilterRule",
        "Get-JournalRule",
        "Get-MailContact",
        "Get-MailFlowStatusReport",
        "Get-MailTrafficPolicyReport",
        "Get-MailUser",
        "Get-MobileDeviceMailboxPolicy",
        "Get-OrganizationRelationship",
        "Get-OwaMailboxPolicy",
        "Get-QuarantinePolicy",
        "Get-ReportSubmissionPolicy",
        "Get-RetentionPolicy",
        "Get-RetentionPolicyTag",
        "Get-SharingPolicy",
        "Get-TenantAllowBlockListSpoofItems",
        "Get-SpoofIntelligenceInsight",
        "Get-User",
    }
)

REFUSED = "Exchange refused access"
ACCESS_HELP = (
    f"{REFUSED}. In this tenant, assign the Global Reader role to the "
    "Office Sentry app (Entra admin centre > Roles and admins > Global Reader > Add "
    "assignments), and make sure admin consent includes Exchange.ManageAsApp."
)


class ExchangeError(Exception):
    service = "Exchange"

    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{self.service} {status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.asked = ""  # the command it answers, as telemetry names it ("Exchange Get-Mailbox")


class ExchangeAccessDenied(ExchangeError):
    """No Exchange.ManageAsApp consent, or no Exchange role for the app in this tenant."""


def _parse_error(resp: requests.Response, client: type[ExchangeClient]) -> ExchangeError:
    code, message = "unknown", resp.text[:300] or resp.reason or ""
    try:
        err = resp.json().get("error", {})
        code = err.get("code", code)
        details = err.get("details") or []
        message = (details[0].get("message") if details else None) or err.get("message", message)
    except (ValueError, AttributeError):
        pass
    if resp.status_code in (401, 403):
        return client.denied(resp.status_code, code, f"{message} {client.access_help}".strip())
    return client.error(resp.status_code, code, message)


class ExchangeClient:
    """Exchange Online's commands. ``purview.PurviewClient`` is the same for Purview's, with a list of commands, a host
    and errors of its own: what one may run or reach says nothing about the other."""

    service = "Exchange"
    cmdlets: ClassVar[frozenset[str]] = READ_ONLY_CMDLETS
    error: ClassVar[type[ExchangeError]] = ExchangeError
    denied: ClassVar[type[ExchangeError]] = ExchangeAccessDenied
    access_help = ACCESS_HELP
    follow_redirects = True  # requests takes the token off when the host changes

    def __init__(
        self,
        tenant_id: str,
        token_provider: Callable[[], str],
        *,
        session: requests.Session | None = None,
        max_retries: int = 6,
        timeout: int = 120,
        sleep: Callable[[float], None] = time.sleep,
        cloud: str | None = None,
        limiter: Limiter | None = None,
        telemetry: Telemetry | None = None,
        app: str = "",
    ):
        self.cloud = clouds.get(cloud)
        self.root = self.cloud.exchange
        self.limiter = limiter
        self.telemetry = telemetry or Telemetry()
        self.app = app
        self.tenant_id = tenant_id
        self._token_provider = token_provider
        # Why signing in failed, once it has, for the worker to fail the run with (``GraphClient.sign_in_error``).
        self.sign_in_error: ExchangeError | None = None
        self._session = session or requests.Session()
        self._max_retries = max_retries
        self._timeout = timeout
        self._sleep = sleep
        self.truncated: dict[str, int] = {}  # cmdlets whose answer was cut at the page cap, and the cap

    @classmethod
    def from_certificate(
        cls, tenant_ref: str, client_id: str, key_pem: str, thumbprint: str, cloud: str | None = None, **kwargs
    ) -> ExchangeClient:
        from .msauth import TokenError, shared_certificate_token_provider

        root = clouds.get(cloud).exchange
        provider = shared_certificate_token_provider(tenant_ref, client_id, key_pem, thumbprint, root, cloud)

        def token() -> str:
            try:
                return provider()
            except TokenError as exc:
                # Not reaching Microsoft is a network failure like any other, not a refused sign-in.
                raise ExchangeError(0 if exc.code == "network_error" else 401, exc.code, exc.message) from exc

        return cls(tenant_ref, token, cloud=cloud, app=client_id, **kwargs)

    def _token(self) -> str:
        if self.sign_in_error is not None:
            raise self.sign_in_error
        try:
            return self._token_provider()
        except ExchangeError as exc:
            self.sign_in_error = exc
            raise

    @property
    def url(self) -> str:
        return f"{self.root}/adminapi/beta/{self.tenant_id}/InvokeCommand"

    def accepts(self, url: str) -> bool:
        """Whether this client's token may be sent to ``url`` (a next page's address comes from an answer)."""
        return url.startswith(f"{self.root}/adminapi/")

    def address(self, url: str) -> str:
        """Where to send a request for ``url``. An answer that names somewhere else fails that command, not the run."""
        if not self.accepts(url):
            raise self.error(400, "unexpected_address", f"{self.service} gave an address for more that isn't its own")
        return url

    def endpoint(self, cmdlet: str) -> endpoints.Endpoint | None:
        return endpoints.exchange(cmdlet)

    def anchor(self) -> str:
        """Which tenant the command is for, for Microsoft to route it by."""
        return f"APP:SystemMailbox{{bb558c35-97f1-4cb9-8ff7-d53741dc928c}}@{self.tenant_id}"

    def _send(self, url: str, body: dict, headers: dict) -> requests.Response:
        return self._session.post(
            url, json=body, headers=headers, timeout=self._timeout, allow_redirects=self.follow_redirects
        )

    def _post(self, url: str, body: dict) -> dict:
        cmdlet = body["CmdletInput"]["CmdletName"]
        endpoint = self.endpoint(cmdlet)
        key = f"{self.service} {cmdlet}"
        taken = claims(endpoint, self.app, self.tenant_id, graph=False) if self.limiter else []
        attempt = 0
        while True:
            waited = self.limiter.acquire(taken) if self.limiter else 0.0
            headers = {
                "User-Agent": USER_AGENT,
                "Authorization": f"Bearer {self._token()}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-AnchorMailbox": self.anchor(),
                "Prefer": "odata.maxpagesize=1000",
            }
            try:
                resp = self._send(url, body, headers)
            except (requests.ConnectionError, requests.Timeout) as exc:
                retry = attempt < self._max_retries
                delay = float(min(2**attempt, 60)) if retry else 0.0
                self.telemetry.request(key, endpoint, status=0, limiter_wait=waited, retry_wait=delay)
                if not retry:
                    error = self.error(0, "network_error", str(exc))
                    error.asked = key
                    raise error from exc
                self._sleep(delay)
                attempt += 1
                continue
            retry = resp.status_code in RETRY_STATUSES and attempt < self._max_retries
            delay = 0.0
            if retry:
                value = resp.headers.get("Retry-After", "")
                delay = min(float(value), 300) if value.isdigit() else float(min(2**attempt, 60))
            self.telemetry.request(
                key, endpoint, status=resp.status_code, limiter_wait=waited, retry_wait=delay, headers=resp.headers
            )
            if retry:
                log.info("%s %s; retrying in %ss", self.service, resp.status_code, delay)
                if resp.status_code == 429 and self.limiter:
                    self.limiter.pause(to_pause(taken), delay)
                self._sleep(delay)
                attempt += 1
                continue
            if not resp.ok:
                error = _parse_error(resp, type(self))
                error.asked = key
                raise error
            return resp.json() if resp.content else {}

    def invoke(self, cmdlet: str, parameters: dict | None = None, *, max_pages: int | None = None) -> list[dict]:
        """Run a read-only cmdlet and return every result, following paging. An answer longer than
        ``max_pages`` (``MAX_PAGES``) pages is cut there and noted in ``truncated`` (the run becomes partial
        and says so), rather than failing the whole collection over one huge list."""
        if cmdlet not in self.cmdlets:
            raise ValueError(f"{cmdlet} is not an allowed read-only {self.service} cmdlet")
        max_pages = MAX_PAGES if max_pages is None else max_pages
        body = {"CmdletInput": {"CmdletName": cmdlet, "Parameters": parameters or {}}}
        url: str | None = self.url
        items: list[dict] = []
        pages = 0
        while url:
            url = self.address(url)
            if pages >= max_pages:
                log.warning("Stopped paging %s after %s pages", cmdlet, max_pages)
                self.truncated[cmdlet] = max_pages
                break
            data = self._post(url, body)
            items.extend(data.get("value", []))
            pages += 1
            url = data.get("@odata.nextLink")
        return items
