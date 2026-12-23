"""Does the portal's address work? For ``setup-link``, before the first admin has anything to click.

The first thing a new install asks of someone is to open a link, and that link needs four things on the way:
the right address in ``.env``, a DNS record, open ports and a certificate. ``problem()`` reads the settings alone
(the portal logs it at start); ``test()`` also looks the name up and opens the portal at that address, from the
server itself, and says in plain words which of the four is missing.

Read-only: one DNS lookup and one GET of the portal's own ``/health``.
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests

from . import outbound
from .config import ENV_PREFIX, Config

EXAMPLES = ("example.com", "example.org", "example.net", "yourmsp.com")
LOCAL = ("localhost", "127.0.0.1", "::1")
AFTER = 'Then run "docker compose up -d".'
CADDY = "With the built-in HTTPS, docker compose logs caddy says more."


@dataclass(frozen=True)
class Answer:
    works: bool
    text: str


def _fix() -> str:
    """Which setting to change: the full address wins over the domain, and installs on a NAS or Kubernetes, say,
    only have that one."""
    if os.environ.get(f"{ENV_PREFIX}BASE_URL", "").strip():
        return f"Set OFFICESENTRY_BASE_URL to your own address, such as https://sentry.yourmsp.com. {AFTER}"
    return f"Set OFFICESENTRY_DOMAIN in .env to your domain. {AFTER}"


def problem(cfg: Config) -> str:
    """What's wrong with the address as it's written in the settings, or ""."""
    parts = urlsplit(cfg.base_url)
    host = (parts.hostname or "").lower()
    if not host:
        return f"{cfg.base_url!r} isn't an address. {_fix()}"
    if any(host == e or host.endswith("." + e) for e in EXAMPLES):
        return f"{host} is the example's address, not yours. {_fix()}"
    if parts.scheme == "http" and host not in LOCAL and cfg.secure_cookies:
        return (
            f"{cfg.base_url} isn't https, so browsers won't keep anyone signed in. Put HTTPS in front of the portal "
            f"and set OFFICESENTRY_BASE_URL in .env to its https:// address. {AFTER}"
        )
    return ""


def _is_us(resp: requests.Response) -> bool:
    try:
        body = resp.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("ok") is True and "version" in body


def test(cfg: Config, session: requests.Session | None = None) -> Answer:
    """Whether the portal opens at its address, from the server."""
    if wrong := problem(cfg):
        return Answer(False, wrong)
    parts = urlsplit(cfg.base_url)
    host = parts.hostname or ""
    if host in LOCAL:
        return Answer(True, "This address only opens on the computer Office Sentry runs on.")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        addresses = sorted(set(outbound.resolve(host, port)))
    except outbound.LookupFailed:
        return Answer(
            False,
            f"{host} isn't in DNS yet. Add an A record for it with this server's public address at whoever runs "
            "your domain's DNS. A new record can take a few minutes to appear.",
        )
    points = f"{host} points at {', '.join(addresses)}"
    if any(ipaddress.ip_address(a).is_loopback for a in addresses):
        return Answer(False, f"{points}, which is only ever the computer asking. Point it at this server's address.")
    try:
        resp = (session or requests.Session()).get(f"{cfg.base_url}/health", timeout=10, allow_redirects=False)
    except requests.exceptions.SSLError:
        return Answer(
            False,
            f"{points}, but there's no valid certificate there yet. If you've only just started Office Sentry, wait a "
            "minute and run this again. If it stays like this, open ports 80 and 443 to the internet: Let's Encrypt "
            f"checks the domain on port 80. {CADDY}",
        )
    except OSError:  # requests' own errors, and a CA file that can't be read: never a traceback under the link
        return Answer(
            False,
            f"{points}, but nothing answered there on port {port}. Check that's this server's public address, and that "
            f"ports 80 and 443 are open. {CADDY} Some networks don't let a server open its own public address, "
            "so try the link in your browser too.",
        )
    if not _is_us(resp):
        return Answer(
            False,
            f"{points}, but something other than Office Sentry answered there (HTTP {resp.status_code}). Check that's "
            "this server's address and, if you use a reverse proxy, that it passes this name on to "
            "http://127.0.0.1:8000.",
        )
    return Answer(True, f"{host} opens Office Sentry.")
