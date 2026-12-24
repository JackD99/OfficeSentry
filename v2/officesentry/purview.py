"""Microsoft Purview's commands: app-only and read-only.

The data loss, sensitivity label, retention and alert rules a client has set up aren't in Graph. They come from the
commands Security & Compliance PowerShell runs, over the same kind of endpoint as Exchange Online's (``exchange.py``),
on a host of Purview's own:

    POST https://ps.compliance.protection.outlook.com/adminapi/beta/{tenant}/InvokeCommand

It's a POST, so read-only is enforced here: only the exact commands in ``READ_ONLY_CMDLETS`` run, whatever Exchange's
list allows, and the other way round. Never add one that isn't ``Get-``, or that returns what people wrote or what a
rule matched: eDiscovery cases and searches, and activity and content explorer. The rules themselves can hold keywords
and addresses a client treats as secret, so a collector keeps named fields only, never a whole answer.

It needs ``Exchange.ManageAsApp`` on "Microsoft Exchange Online Protection" (a different permission from Exchange
Online's of the same name) and the Global Reader role the app already has. "Not approved for Purview" says nothing about
Exchange, so a refused token never fails the whole run.

Purview keeps each tenant in a region. It's told which tenant is asking by its first domain (``X-AnchorMailbox``) and
answers with a redirect that names the region. Redirects are followed here, not by ``requests``: the token only goes to
a host ``clouds.Cloud.is_purview`` allows, over https and on the usual port. The host in the redirect
(``gbr01b.admin.protection.outlook.com``) answers an app with 500 ("couldn't be found with the identity"), so the same
region's ``gbr01b.ps.compliance.protection.outlook.com`` is asked instead.

Microsoft documents this through its PowerShell module only. It was tried on a real commercial tenant with
Business Premium on 23 December 2026, with ``Exchange.ManageAsApp`` and Global Reader. Every command here answered but
``Get-AutoSensitivityLabelPolicy``, which was refused on its own ("not present in the role definition").
"""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlsplit

import requests

from . import clouds
from .endpoints import Endpoint
from .endpoints import purview as catalogue
from .entra import PURVIEW_APP_ID, label
from .exchange import ExchangeAccessDenied, ExchangeClient, ExchangeError
from .graph import GraphClient

PERMISSION = label(PURVIEW_APP_ID, "Exchange.ManageAsApp")  # as the connection check names it
PURVIEW_ROOT = clouds.get(None).purview  # the commercial cloud's; a client uses its own cloud's
MAX_REDIRECTS = 3

READ_ONLY_CMDLETS = frozenset(
    {
        "Get-AutoSensitivityLabelPolicy",
        "Get-ComplianceTag",
        "Get-DlpCompliancePolicy",
        "Get-DlpComplianceRule",
        "Get-Label",
        "Get-LabelPolicy",
        "Get-ProtectionAlert",
        "Get-RetentionCompliancePolicy",
        "Get-RetentionComplianceRule",
    }
)


class PurviewError(ExchangeError):
    service = "Purview"


class PurviewAccessDenied(PurviewError, ExchangeAccessDenied):
    """The client hasn't approved Purview's permission, or the app has no role there."""


class PurviewClient(ExchangeClient):
    service = "Purview"
    cmdlets = READ_ONLY_CMDLETS
    error, denied = PurviewError, PurviewAccessDenied
    access_help = (
        "Purview refused access. The client's Global Administrator needs to approve the Purview permission "
        "(Exchange.ManageAsApp on Microsoft Exchange Online Protection), and the app needs the Global Reader role."
    )
    follow_redirects = False

    def __init__(self, tenant_id: str, token_provider: Callable[[], str], *, domain: str = "", **kwargs):
        super().__init__(tenant_id, token_provider, **kwargs)
        self.root = self.cloud.purview
        self.domain = domain  # the tenant's first domain (contoso.onmicrosoft.com)

    def accepts(self, url: str) -> bool:
        parts = urlsplit(url)
        return self.cloud.is_purview(f"{parts.scheme}://{parts.netloc}") and parts.path.startswith("/adminapi/beta/")

    def address(self, url: str) -> str:
        return self._region(url)  # a next page can name the region's host the way a redirect does

    def endpoint(self, cmdlet: str) -> Endpoint | None:
        return catalogue(cmdlet)

    def anchor(self) -> str:
        return f"UPN:OAuthUser@{self.domain}" if self.domain else f"TID:{self.tenant_id}"

    def _send(self, url: str, body: dict, headers: dict) -> requests.Response:
        for _ in range(MAX_REDIRECTS + 1):
            try:
                resp = super()._send(url, body, headers)
            except requests.RequestException:
                raise
            except ValueError as exc:  # requests reads a redirect's address even when it doesn't follow it
                raise self._elsewhere() from exc
            if not resp.is_redirect:
                return resp
            url = self._region(resp.headers.get("Location", ""))
            # Later commands and pages go straight there.
            self.root = "https://" + urlsplit(url).netloc
        raise PurviewError(400, "too_many_redirects", "Purview kept sending the request to another address")

    def _region(self, location: str) -> str:
        """Where Purview sends a tenant: the same request at its region's host (``Cloud.purview_region``). The
        redirect names a port of its own (``:446``), and the usual one is used."""
        try:
            parts = urlsplit(location)
            _ = parts.port  # raises when it isn't one
            host = self.cloud.purview_region(parts.hostname or "") if parts.scheme == "https" else ""
            url = f"{host}{parts.path}" + (f"?{parts.query}" if parts.query else "")
        except ValueError:
            url = ""
        if parts_have_login(location) or not self.accepts(url):
            raise self._elsewhere()
        return url

    @staticmethod
    def _elsewhere() -> PurviewError:
        return PurviewError(400, "unexpected_redirect", "Purview sent the request to an address that isn't its own")


def parts_have_login(url: str) -> bool:
    return "@" in url.split("?", 1)[0]


def beside(graph: GraphClient, domain: str = "") -> PurviewClient | None:
    """A client that signs in as ``graph``'s app with the same certificate and shares its session, limiter and
    telemetry. None when ``graph`` can't sign in to other resources, or its cloud has no Purview."""
    if graph.resource_tokens is None or not graph.cloud.purview:
        return None
    provider = graph.resource_tokens(graph.cloud.purview)
    if provider is None:
        return None

    def token() -> str:
        try:
            return provider()
        except Exception as exc:
            code, message = getattr(exc, "code", "token"), getattr(exc, "message", str(exc))
            if code == "network_error":  # not reaching Microsoft is a network failure, as Graph's is
                raise PurviewError(0, code, message) from exc
            raise PurviewAccessDenied(401, code, message) from exc  # no approval for this resource yet

    return PurviewClient(
        graph.tenant,
        token,
        domain=domain,
        session=graph._session,
        sleep=graph._sleep,
        cloud=graph.cloud.key,
        limiter=graph.limiter,
        telemetry=graph.telemetry,
        app=graph.app,
    )
