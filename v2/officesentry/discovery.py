"""Which Microsoft 365 tenant a domain belongs to, and how its people sign in, from Microsoft's public sign-in
metadata.

No consent and no credentials: it reads the same OpenID discovery document any
sign-in page does. Used to check that a tenant ID handed back by the consent
callback really belongs to the domain an admin added, and by the prospect check
(``prospects.py``), with the realm page that says whether sign-in is federated.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

import requests

from . import clouds

DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
TENANT_GUID = re.compile(r"/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/")


def tenant_id_for_domain(domain: str, session: requests.Session | None = None, cloud: str | None = None) -> str | None:
    """The tenant GUID Microsoft publishes for ``domain``, or None when it can't be found out.

    Asks the sign-in host of ``cloud`` and only believes an answer issued by that host.
    """
    if not DOMAIN_RE.match(domain or ""):
        return None
    login = clouds.get(cloud).login
    http = session or requests.Session()
    try:
        resp = http.get(f"{login}/{domain}/v2.0/.well-known/openid-configuration", timeout=15, allow_redirects=False)
        if resp.status_code != 200:
            return None
        data = resp.json()
    except (requests.RequestException, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    for key in ("issuer", "token_endpoint"):
        value = data.get(key)
        if isinstance(value, str) and value.startswith(login + "/") and (m := TENANT_GUID.search(value + "/")):
            return m.group(1)
    return None


def sign_in_realm(domain: str, session: requests.Session | None = None, cloud: str | None = None) -> dict | None:
    """How people at ``domain`` sign in, from the page Microsoft's sign-in screen asks before showing a password
    box: ``{"kind": "Managed" | "Federated" | "Unknown", "brand": the organisation name it shows, "host": the
    host a federated sign-in is handed to}``, or None when it can't be found out. No consent and no credentials;
    the address it asks about is made up, so nobody's account is named."""
    if not DOMAIN_RE.match(domain or ""):
        return None
    login = clouds.get(cloud).login
    http = session or requests.Session()
    try:
        resp = http.get(
            f"{login}/getuserrealm.srf",
            params={"login": f"someone@{domain}", "json": "1"},
            timeout=15,
            allow_redirects=False,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
    except (requests.RequestException, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    kind = data.get("NameSpaceType")
    if kind not in ("Managed", "Federated", "Unknown"):
        return None
    brand = data.get("FederationBrandName")
    host = None
    if kind == "Federated" and isinstance(data.get("AuthURL"), str):
        host = (urlsplit(data["AuthURL"]).hostname or "")[:253] or None
    return {"kind": kind, "brand": brand[:120] if isinstance(brand, str) and brand else None, "host": host}
