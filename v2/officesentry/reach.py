"""Who can open the portal, and what that stops: an install that isn't on the public internet.

A portal kept to the MSP's own network or VPN still collects, emails and updates, because all of that goes out from
the server. What stops is whatever somebody outside opens: the page a client comes back to after approving, a client's
own sign-in, a link for an auditor, an AI assistant that runs in the cloud. ``docs/deploy/private.md`` has the ways to
set it up.

* ``of()`` says how the portal is reached: what ``OFFICESENTRY_REACH`` says, else what the deployment or the last
  check suggests. Only the setting (``told``) changes what clients are sent; a guess is only ever shown to staff, since
  a name can point at a private address inside a cloud and still be open to everyone.
* ``check()`` tries it from the server: where the name points, whether the portal opens there, and whether the
  services it needs answer. It runs in the worker (a ``reach_check`` task, from the page's button, and once a day where
  the setting closes the portal), and the page reads what it stored. It can't try the address as a stranger would, and
  says so.
* ``FEATURES`` is what works in each setup, for the page.

Read-only: DNS lookups, and a GET with no sign-in or client data in it to each address.
"""

from __future__ import annotations

import ipaddress
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import requests

from . import address_check, clouds, outbound, tasks, updates
from .config import APPROVALS, INTERNET, PRIVATE
from .db import utcnow
from .devices import parse_ts
from .schedule import periodic

GUIDE = "https://officesentry.co.uk/docs/deploy/private/"
KIND = "reach_check"
STORED = "reach.last"  # the last check, as JSON (settings)
EVERY = timedelta(days=1)
TIMEOUT = 10
OK, WARN, UNKNOWN = "ok", "warn", "unknown"
SHARED = ipaddress.ip_network("100.64.0.0/10")  # carrier-grade NAT's addresses, which Tailscale gives out
TAILSCALE = ".ts.net"
EVERYONE = {"0.0.0.0/0", "::/0"}


# -- How it's reached --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reach:
    key: str  # INTERNET, APPROVALS, PRIVATE, or "" when nobody has said and nothing suggests it
    told: bool  # OFFICESENTRY_REACH says so, rather than this being worked out
    why: str = ""  # what it was worked out from

    @property
    def closed(self) -> bool:
        """Whether somebody outside can't open the portal, as far as is known."""
        return self.key in (PRIVATE, APPROVALS)

    @property
    def returns(self) -> bool:
        """Whether a client's administrator gets the thank-you page after approving."""
        return self.key != PRIVATE


def clients_shut_out(cfg) -> bool:
    """Whether the settings say clients can't open the portal."""
    return cfg.reach in (PRIVATE, APPROVALS)


def links_open(cfg, contacts) -> bool:
    """Whether links to the portal belong in an email to these contacts: not when one of them is a client's own and
    clients can't open it."""
    return not (clients_shut_out(cfg) and any(c["tenant_id"] is not None for c in contacts))


def no_way_back(cfg) -> bool:
    """Whether the settings say a client who approves can't come back to the portal's thank-you page."""
    return cfg.reach == PRIVATE


def is_private(address: str) -> bool:
    """Whether an address only works on somebody's own network."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local or (ip.version == 4 and ip in SHARED)


def of(conn, cfg) -> Reach:
    if cfg.reach:
        return Reach(cfg.reach, True)
    if cfg.portal_ips and not EVERYONE & set(cfg.portal_ips.split()):
        return Reach(PRIVATE, False, "the web server in front only lets listed addresses in")
    host = (urlsplit(cfg.base_url).hostname or "").lower()
    if host in address_check.LOCAL:
        return Reach(PRIVATE, False, "its address only opens on the computer it runs on")
    if host.endswith(TAILSCALE):
        return Reach(PRIVATE, False, "its address is a Tailscale one")
    found = last(conn, cfg)
    if found and found["addresses"] and all(is_private(a) for a in found["addresses"]):
        return Reach(PRIVATE, False, "its name points at an address on a private network")
    return Reach("", False)


# -- The check ---------------------------------------------------------------------------------------------------


@dataclass
class Found:
    title: str
    status: str
    text: str


@dataclass
class Checked:
    address: str  # the portal's address and setting when it was checked: a changed one makes the answer an old one
    reach: str
    at: str
    addresses: list[str] = field(default_factory=list)
    found: list[Found] = field(default_factory=list)


def _points(cfg, host: str, addresses: list[str]) -> Found:
    title = "Where its name points"
    if not addresses:
        return Found(
            title,
            UNKNOWN,
            f"This server can't look up {host}. That's fine if your team's computers can: a name that only your "
            "own DNS or VPN knows often isn't known here.",
        )
    listed = f"{host} points at {', '.join(addresses)}"
    private = [is_private(a) for a in addresses]
    if all(private):
        if cfg.reach == APPROVALS:
            return Found(
                title,
                WARN,
                f"{listed}, which only works on your own network. Clients can't get the approval pages there: point "
                "the name at a public address that lets them through, or set OFFICESENTRY_REACH=private.",
            )
        if cfg.reach == INTERNET:
            return Found(
                title,
                WARN,
                f"{listed} from this server, which only works on a private network, but OFFICESENTRY_REACH says it's "
                "open to the internet. That's right only if the name points somewhere else for people outside.",
            )
        return Found(title, OK, f"{listed}. That only works on your own network or VPN.")
    if any(private):
        return Found(
            title, WARN, f"{listed}: some on a private network and some public. Take out the ones that are wrong."
        )
    if cfg.reach in (PRIVATE, APPROVALS):
        return Found(
            title,
            WARN if cfg.reach == PRIVATE else OK,
            f"{listed}, a public address. Only your firewall or web server keeps strangers out, and this server can't "
            "see whether it does. Try the address on a phone with Wi-Fi and VPN off: the sign-in page mustn't open.",
        )
    return Found(title, OK, f"{listed}, a public address.")


def _get(url: str, session: requests.Session) -> requests.Response:
    with session.get(url, timeout=TIMEOUT, allow_redirects=False, stream=True) as resp:
        return resp


def _opens(cfg, session: requests.Session) -> Found:
    """Whether the portal opens at its own address from the server."""
    title = "Opening it from this server"
    answer = address_check.test(cfg, session)
    if answer.works:
        return Found(title, OK, answer.text)
    if cfg.reach == APPROVALS and _door(cfg, session):
        return Found(
            title,
            OK,
            "This server isn't on your list of addresses, so it's a stranger too: it got the approval pages and "
            "was refused the rest. That's how it should be.",
        )
    return Found(title, UNKNOWN if clients_shut_out(cfg) else WARN, answer.text)


def _door(cfg, session: requests.Session) -> bool:
    """Whether a stranger gets the pages for approvals and nothing else, tried as one."""
    try:
        return (
            _get(f"{cfg.base_url}/brand.css", session).status_code == 200
            and _get(f"{cfg.base_url}/login", session).status_code in address_check.REFUSED
        )
    except OSError:
        return False


def outgoing(conn) -> list[tuple[str, str]]:
    """(what it's for, address) for each service the server has to reach, whoever may open the portal. The clouds
    are the ones in use, and GitHub's only while an admin leaves the check for updates on."""
    used = {clouds.of(t).key for t in conn.execute("SELECT cloud FROM tenants WHERE archived_at IS NULL")}
    out = {}
    for key in sorted(used or {clouds.DEFAULT}):
        cloud = clouds.get(key)
        out[cloud.login] = "Microsoft sign-in"
        out[cloud.graph] = "Microsoft Graph, for most reports"
        out[cloud.exchange] = "Exchange Online, for mailbox reports"
    if updates.checking(conn):
        out["https://api.github.com"] = "The list of releases"
        out["https://ghcr.io"] = "Downloading a release"
    return [(what, url) for url, what in out.items()]


def _reaches(what: str, url: str, session: requests.Session) -> Found:
    host = urlsplit(url).hostname
    try:
        _get(url, session)
    except requests.exceptions.SSLError:
        return Found(
            what,
            WARN,
            f"{host} answered with a certificate this server doesn't trust. A firewall that opens HTTPS traffic to "
            "inspect it does that: leave this address out of the inspection.",
        )
    except OSError:
        return Found(what, WARN, f"Nothing came back from {host}. Allow this server to open HTTPS (port 443) to it.")
    return Found(what, OK, f"{host} answers.")


def check(conn, cfg, session: requests.Session | None = None) -> Checked:
    """Try the setup from this server. Never raises for a network that's down: that's an answer."""
    session = session or requests.Session()
    host = urlsplit(cfg.base_url).hostname or ""
    out = Checked(cfg.base_url, cfg.reach, utcnow())
    if wrong := address_check.problem(cfg):
        out.found.append(Found("Its address", WARN, wrong))
    else:
        try:
            out.addresses = sorted(set(outbound.resolve(host, 443)))
        except outbound.LookupFailed:
            pass
        out.found.append(_points(cfg, host, out.addresses))
        if out.addresses:
            out.found.append(_opens(cfg, session))
    out.found += [_reaches(what, url, session) for what, url in outgoing(conn)]
    return out


def last(conn, cfg) -> dict | None:
    """The last check, while it's still about this address and setting."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (STORED,)).fetchone()
    found = json.loads(row["value"]) if row else None
    return found if found and (found["address"], found["reach"]) == (cfg.base_url, cfg.reach) else None


def queue(conn, user: str | None = None) -> int:
    waiting = tasks.PRIORITY_WAITING if user else tasks.PRIORITY_BACKGROUND
    return tasks.enqueue(conn, KIND, key=KIND, priority=waiting, user=user)


def checking(conn) -> bool:
    return tasks.pending(conn, KIND) is not None


@tasks.handler(KIND)
def _run(ctx) -> dict:
    result = check(ctx.conn, ctx.cfg)
    ctx.conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (STORED, json.dumps(asdict(result))),
    )
    return {"problems": sum(1 for f in result.found if f.status == WARN)}


def due(conn, cfg, now: datetime) -> bool:
    """Whether the daily check is due. Only where the setting closes the portal: nobody else asked for one."""
    if not clients_shut_out(cfg):
        return False
    found = last(conn, cfg)
    # The attempt counts too, so one that fails isn't tried again every minute.
    tried = tasks.latest(conn, KIND)
    if tried is None or (found is None and tried["status"] == "succeeded"):
        return True  # never checked, or the address or the setting has changed since
    return now - parse_ts(tried["created_at"]) >= EVERY


@periodic(KIND)
def _daily(ctx) -> None:
    if due(ctx.conn, ctx.cfg, ctx.now):
        queue(ctx.conn)


# -- What works --------------------------------------------------------------------------------------------------

WORKS, CHANGES, STOPS = "works", "changes", "stops"


@dataclass(frozen=True)
class Feature:
    """One thing the portal does, and how it fares when it's closed: (state, what to know) for each closed setup."""

    title: str
    private: tuple[str, str]
    approvals: tuple[str, str]

    def fares(self, key: str) -> tuple[str, str]:
        return self.approvals if key == APPROVALS else self.private


_ANSWERS = "It all goes out from this server."
FEATURES: tuple[Feature, ...] = (
    Feature(
        "Clients signing in to see their reports",
        (
            STOPS,
            "Only somebody on your network or VPN can. Email clients their reports instead, with the files attached.",
        ),
        (
            STOPS,
            "Only somebody on your network or VPN can. Email clients their reports instead, with the files attached.",
        ),
    ),
    Feature(
        "Auditor links",
        (STOPS, "An auditor outside can't open one. Download the pack as a PDF and send that."),
        (STOPS, "An auditor outside can't open one, unless you let /shared/ through as well. The guide says how."),
    ),
    Feature(
        "AI assistants that run in the cloud",
        (
            STOPS,
            "The Claude app and Copilot Studio can't reach it. Claude Code and VS Code on your team's computers can.",
        ),
        (
            STOPS,
            "The Claude app and Copilot Studio can't reach it. Claude Code and VS Code on your team's computers can.",
        ),
    ),
    Feature(
        "An uptime monitor on the internet",
        (STOPS, "It can't see the portal. Run one on your own network, or have this server ping Healthchecks.io."),
        (STOPS, "It can't see the portal, unless you let /health/ready through as well. The guide says how."),
    ),
    Feature(
        "The page a client reads before approving",
        (STOPS, "The link won't open for them. The PDF you attach starts with the same page."),
        (WORKS, "It opens for them."),
    ),
    Feature(
        "Clients approving Office Sentry",
        (
            CHANGES,
            "It works, because they approve on Microsoft's page. Their browser then can't open our thank-you page, so "
            "the message you send tells them to expect that. Press Mark as sent, and Office Sentry looks every hour "
            "for their approval.",
        ),
        (WORKS, "They approve on Microsoft's page and come back to a thank-you page."),
    ),
    Feature(
        "Links in emails and tickets",
        (CHANGES, "They open for your team on your network or VPN. Report emails to clients leave the links out."),
        (CHANGES, "They open for your team on your network or VPN. Report emails to clients leave the links out."),
    ),
    Feature("Collecting from clients, overnight and through the day", (WORKS, _ANSWERS), (WORKS, _ANSWERS)),
    Feature("Emailed reports, and alerts in Teams or Slack", (WORKS, _ANSWERS), (WORKS, _ANSWERS)),
    Feature("Tickets and documentation tools", (WORKS, _ANSWERS), (WORKS, _ANSWERS)),
    Feature("Updates and cloud copies of backups", (WORKS, _ANSWERS), (WORKS, _ANSWERS)),
    Feature(
        "Your team signing in with Microsoft",
        (WORKS, "Microsoft sends their own browser back, so it only has to work on their computer."),
        (WORKS, "Microsoft sends their own browser back, so it only has to work on their computer."),
    ),
)


def fares(key: str) -> dict[str, list[tuple[str, str]]]:
    """What stops, what changes and what works, each as (title, what to know), for a closed setup."""
    out: dict[str, list[tuple[str, str]]] = {STOPS: [], CHANGES: [], WORKS: []}
    for f in FEATURES:
        state, text = f.fares(key)
        out[state].append((f.title, text))
    return out
