"""``live-test --permissions``: does each permission added in 2.10 answer in a real tenant?

For development only, like the rest of ``live-test``: it signs in to the test tenant with the test app's secret, makes
each new call once and prints what Microsoft said. Every call only reads. What's printed is safe to pass on: whether it
worked, how many rows came back, the names of the fields and Microsoft's error codes. Never a value, a message or a name
from the tenant.

A permission that works proves nothing if the app also holds a broader one, so it says which permissions each sign-in
carried, and when one of them makes a result worthless (``TOO_BROAD``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta

import jwt

from . import clouds
from .defender_api import DefenderClient, DefenderError
from .entra import DEFENDER_PERMISSIONS
from .exchange import ExchangeError
from .graph import GraphClient, GraphError
from .msauth import TokenError
from .purview import READ_ONLY_CMDLETS, PurviewClient
from .text import plural

PHONE = ("TeamsTelephoneNumber.Read.All", "CallRecord-PstnCalls.Read.All")
# Each of these would answer the phone calls on its own.
TOO_BROAD = ("CallRecords.Read.All", "TeamsTelephoneNumber.ReadWrite.All")
DEFENDER_CALLS = (
    ("/machines", {"$top": "1"}, "Machine.Read.All"),
    ("/machines/SoftwareInventoryByMachine", {"pageSize": "5"}, "Software.Read.All"),
    ("/machines/SoftwareVulnerabilitiesByMachine", {"pageSize": "5"}, "Vulnerability.Read.All"),
    ("/recommendations", {"$top": "1"}, "SecurityRecommendation.Read.All"),
)
FIELDS = 40


def roles(token: str) -> list[str]:
    """The permissions a token carries, for showing only."""
    try:
        found = jwt.decode(token, options={"verify_signature": False}).get("roles")
    except jwt.InvalidTokenError:
        return []
    return sorted(r for r in found if isinstance(r, str)) if isinstance(found, list) else []


def _shape(rows: Iterable) -> str:
    rows = list(rows)
    fields = sorted({key for row in rows if isinstance(row, dict) for key in row})
    more = f" and {len(fields) - FIELDS} more" if len(fields) > FIELDS else ""
    return plural(len(rows), "row") + (f"; fields: {', '.join(fields[:FIELDS])}{more}" if fields else "")


def _try(say: Callable[[str], None], name: str, read: Callable[[], Iterable]) -> bool:
    try:
        say(f"  worked   {name}: {_shape(read())}")
        return True
    except (GraphError, ExchangeError, DefenderError) as exc:
        say(f"  refused  {name}: {exc.status} {exc.code}")
    except (TokenError, ValueError) as exc:
        say(f"  failed   {name}: {getattr(exc, 'code', type(exc).__name__)}")
    return False


def _token(say: Callable[[str], None], what: str, provider: Callable[[], str]) -> list[str] | None:
    """What signing in for ``what`` gave: the permissions in the token, or None when Microsoft refused."""
    try:
        found = roles(provider())
    except TokenError as exc:
        from .connection_check import explain

        known = explain(exc.message, exc.code)
        say(f"  refused  signing in: {known.code if known else exc.code}")
        return None
    say(f"  signed in for {what}, with: {', '.join(found) or 'no permissions'}")
    return found


def run(
    tokens: Callable[[str], Callable[[], str]],
    tenant_ref: str,
    cloud_key: str = clouds.DEFAULT,
    say: Callable[[str], None] = print,
    now: datetime | None = None,
    sleep: Callable[[float], None] | None = None,
) -> int:
    """Try each new permission. ``tokens(resource)`` gives a sign-in for one of Microsoft's services. Returns how many
    calls didn't work."""
    cloud = clouds.get(cloud_key)
    now = now or datetime.now(UTC)
    more = {"sleep": sleep} if sleep else {}
    bad = 0

    say("Teams phone (Microsoft Graph)")
    provider = tokens(cloud.graph)
    held = _token(say, "Graph", provider)
    if held is None:
        bad += 1
    else:
        for name in TOO_BROAD:
            if name in held:
                say(f"  careful: the app also holds {name}, so what follows doesn't prove the narrow one is enough")
        graph = GraphClient(provider, cloud=cloud.key, max_retries=2, **more)
        since, until = (now - timedelta(days=60)).date(), now.date()
        window = f"(fromDateTime={since},toDateTime={until})"
        for name, path, params in (
            ("phone numbers", "/admin/teams/telephoneNumberManagement/numberAssignments", {"$top": 5}),
            ("calls through Microsoft", f"/communications/callRecords/getPstnCalls{window}", None),
            ("calls through a direct line", f"/communications/callRecords/getDirectRoutingCalls{window}", None),
        ):
            bad += not _try(say, name, lambda p=path, q=params: graph.get_all(p, q, max_pages=1).items)

    say("Microsoft Purview")
    provider = tokens(cloud.purview) if cloud.purview else None
    if provider is None or _token(say, "Purview", provider) is None:
        bad += 1
    else:
        domain = _first_domain(tokens(cloud.graph), cloud.key, more)
        say(f"  the tenant's first domain is {'known' if domain else 'not known'}")
        purview = PurviewClient(tenant_ref, provider, domain=domain, cloud=cloud.key, max_retries=2, **more)
        for cmdlet in sorted(READ_ONLY_CMDLETS):
            bad += not _try(say, cmdlet, lambda c=cmdlet: purview.invoke(c, max_pages=1))
        say(f"  Purview {'answered itself' if purview.root == cloud.purview else 'sent us on to its region'}")

    say("Defender for Endpoint")
    provider = tokens(cloud.defender_resource) if cloud.defender_resource else None
    held = _token(say, "Defender", provider) if provider else None
    if held is None:
        bad += 1
    else:
        if missing := [name for name in DEFENDER_PERMISSIONS if name not in held]:
            say(f"  careful: not approved yet: {', '.join(missing)}")
            say("  These are the Defender app's. Never add them to the app that clients approve")
        defender = DefenderClient(provider, cloud=cloud.key, max_retries=2, **more)
        for path, params, name in DEFENDER_CALLS:
            what = f"{path} ({name})"
            bad += not _try(say, what, lambda p=path, q=params: defender.get_all(p, q, max_pages=1).items)
    say(f"\n{'Everything answered' if not bad else plural(bad, 'call') + ' did not work'}.")
    return bad


def _first_domain(provider: Callable[[], str], cloud: str, more: dict) -> str:
    try:
        for org in GraphClient(provider, cloud=cloud, max_retries=2, **more).get_all("/organization").items:
            for domain in org.get("verifiedDomains") or []:
                if domain.get("isInitial"):
                    return str(domain.get("name") or "")
    except (GraphError, TokenError):
        pass
    return ""
