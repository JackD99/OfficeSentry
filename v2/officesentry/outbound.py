"""Outbound connections to addresses an admin or analyst typed: webhooks, MTA-STS policy files and the SMTP server.

``public_address`` resolves the host once and refuses it if any address is
internal (private, loopback, link-local, reserved...). ``pinned_session``
then connects to exactly that address, keeping the host name for TLS (SNI and
the certificate check) and the Host header, so a DNS answer that changes
between the check and the request (DNS rebinding) can't send the request to an
internal address. Behind a proxy (``HTTPS_PROXY``) the proxy is asked for that
address too. ``request`` puts the two together, with limits on the size of the answer and on the time the whole of it
takes, and ``get`` is that for reading a small public file. ``mail_server_address`` is the SMTP server's check
(``mailer`` connects to the address it returns), and ``service_address`` the one for a service the MSP connects
(``outside_services.py``), which may be on their own network when the server's settings name it.
"""

from __future__ import annotations

import ipaddress
import socket
import threading
from collections.abc import Callable, Collection
from contextlib import suppress
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter


class LookupFailed(Exception):
    pass


class NotPublic(Exception):
    def __init__(self, host: str, address: str):
        super().__init__(f"{host} resolves to an internal address ({address})")
        self.host, self.address = host, address


class TooSlow(Exception):
    pass


class TooLarge(Exception):
    pass


# Where clouds answer a server about itself, keys included, at addresses that aren't link-local.
_METADATA = {ipaddress.ip_address(a) for a in ("fd00:ec2::254", "100.100.100.200", "168.63.129.16")}


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (
        not (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        )
        and ip.is_global
        and ip not in _METADATA
    )


def resolve(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError) as exc:
        raise LookupFailed(host) from exc
    addresses = [info[4][0].split("%", 1)[0] for info in infos]
    if not addresses:
        raise LookupFailed(host)
    return addresses


def public_address(host: str, port: int = 443) -> str:
    """The address to connect to, if every address ``host`` resolves to is public. Raises otherwise."""
    addresses = resolve(host, port)
    for address in addresses:
        if not _is_public(ipaddress.ip_address(address)):
            raise NotPublic(host, address)
    return addresses[0]


def _never_a_server(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Link-local (where cloud metadata services answer), multicast, reserved and unspecified addresses."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback:  # ::1 is in IPv6's reserved ::/8
        return False
    return ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified


def mail_server_address(host: str, port: int) -> str:
    """The address to connect to for the SMTP server. Unlike ``public_address`` it allows this machine and the
    local network, where mail relays often are, but nothing that is never a mail server. Raises otherwise."""
    addresses = resolve(host, port)
    for address in addresses:
        if _never_a_server(ipaddress.ip_address(address)):
            raise NotPublic(host, address)
    return addresses[0]


def _this_machine(address: str) -> bool:
    """Whether one of this machine's own network cards has the address: only then can a socket be bound to it."""
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.bind((address, 0))
    except OSError:
        return False
    return True


def service_address(host: str, port: int, private: Collection[str] = ()) -> str:
    """The address to connect to for a service the MSP uses. As ``public_address``, but a host named in ``private``
    may be on the local network: still never this machine, and never an address no server has (``_never_a_server``)
    or that a cloud keeps for itself. Raises otherwise."""
    if host.lower() not in private:
        return public_address(host, port)
    addresses = resolve(host, port)
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if ip.is_loopback or _never_a_server(ip) or ip in _METADATA or _this_machine(str(ip)):
            raise NotPublic(host, str(ip))
    return addresses[0]


class PinnedAdapter(HTTPAdapter):
    """Connects to one vetted address whatever DNS says later; TLS still checks the certificate for the name. None
    looks the name up as usual."""

    def __init__(self, address: str | None, **kwargs):
        self.address = address
        super().__init__(**kwargs)

    def build_connection_pool_key_attributes(self, request, verify, cert=None):
        host_params, pool_kwargs = super().build_connection_pool_key_attributes(request, verify, cert)
        if self.address is None:
            return host_params, pool_kwargs
        name = host_params["host"]
        host_params = {**host_params, "host": self.address}
        if host_params["scheme"] == "https":
            pool_kwargs = {**pool_kwargs, "server_hostname": name, "assert_hostname": name}
        return host_params, pool_kwargs


def pinned_session(url: str, address: str | None) -> tuple[requests.Session, dict]:
    """A session that sends ``url`` to ``address`` (None: resolve normally), and the Host header to add."""
    http = requests.Session()
    if address is None:
        return http, {}
    http.mount("https://", PinnedAdapter(address))
    http.mount("http://", PinnedAdapter(address))
    return http, {"Host": urlsplit(url).netloc.rsplit("@", 1)[-1]}


# -- One request, within limits ---------------------------------------------------------------------


class _Connections:
    """The connections one request makes, so they can be cut from another thread, whatever they're waiting for."""

    def __init__(self):
        self._lock = threading.Lock()
        self._held: list[socket.socket] = []
        self._cut = False

    def watch(self, sock: socket.socket) -> None:
        handle = sock.dup()  # the TLS layer takes ``sock`` over; a second handle still reaches the connection
        with self._lock:
            self._held.append(handle)
            if self._cut:
                self._shut(handle)

    @staticmethod
    def _shut(handle: socket.socket) -> None:
        with suppress(OSError):
            handle.shutdown(socket.SHUT_RDWR)

    def cut(self) -> None:
        with self._lock:
            self._cut = True
            for handle in self._held:
                self._shut(handle)

    def close(self) -> None:
        with self._lock:
            for handle in self._held:
                handle.close()
            self._held.clear()


class _WatchedAdapter(PinnedAdapter):
    """A ``PinnedAdapter`` whose connections can be cut."""

    def __init__(self, address: str | None, connections: _Connections):
        self._connections = connections
        super().__init__(address)

    def get_connection_with_tls_context(self, request, verify, proxies=None, cert=None):
        pool = super().get_connection_with_tls_context(request, verify, proxies=proxies, cert=cert)
        connections = self._connections

        class Watched(pool.ConnectionCls):  # whichever kind the proxy settings call for
            def _new_conn(self):
                sock = super()._new_conn()
                connections.watch(sock)
                return sock

        pool.ConnectionCls = Watched
        return pool


@dataclass(frozen=True)
class Answer:
    status: int
    headers: dict = field(default_factory=dict)  # names in lower case
    body: bytes = b""  # b"" when it wasn't read (``reading``)


def get(url: str, *, seconds: float, max_bytes: int, headers: dict | None = None) -> Answer:
    """GET a public https address, reading the body only of a 200. The limits are ``request``'s."""
    return request("GET", url, seconds=seconds, max_bytes=max_bytes, headers=headers, reading=lambda s: s == 200)


def request(
    method: str,
    url: str,
    *,
    seconds: float,
    max_bytes: int,
    headers: dict | None = None,
    params: dict | None = None,
    json: object = None,
    data: dict | bytes | None = None,
    find: Callable[[str, int], str | None] | None = None,
    reading: Callable[[int], bool] = lambda status: not 300 <= status < 400,
) -> Answer:
    """One request to an https address: never an internal one, no redirects followed, ``max_bytes`` of answer at most
    (unpacked), and ``seconds`` for all of it together: the DNS lookup, connecting, sending, the headers and the body.

    ``find`` gives the address to connect to for a host and a port, and refuses any that mustn't be called
    (``public_address``); None leaves the lookup to the connection, for a host the server's owner allowed. ``reading``
    says for which statuses the body is read.

    ``requests`` only limits how long each read may wait, which says nothing about the whole, so the request runs on a
    thread of its own and its connection is cut when the time is up. Raises ``LookupFailed``, ``NotPublic``,
    ``TooSlow``, ``TooLarge``, or what ``requests`` raises. After ``TooSlow`` or ``TooLarge`` the other end may have
    done what it was asked.
    """
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("only https addresses are called")
    connections = _Connections()

    def work() -> Answer:
        address = (find or public_address)(parts.hostname, parts.port or 443)
        with requests.Session() as http:
            http.mount("https://", _WatchedAdapter(address, connections))
            sent = {"headers": {**(headers or {}), "Host": parts.netloc.rsplit("@", 1)[-1]}}
            sent |= {"params": params, "json": json, "data": data}
            with http.request(method, url, timeout=seconds, allow_redirects=False, stream=True, **sent) as resp:
                body = b""
                if reading(resp.status_code):
                    for chunk in resp.iter_content(8192):
                        body += chunk
                        if len(body) > max_bytes:
                            raise TooLarge(parts.hostname)
                return Answer(resp.status_code, {k.lower(): v for k, v in resp.headers.items()}, body)

    return _within(seconds, work, connections)


def _within(seconds: float, work: Callable[[], Answer], connections: _Connections) -> Answer:
    done: list[Answer] = []
    failed: list[Exception] = []

    def run() -> None:
        try:
            done.append(work())
        except Exception as exc:
            failed.append(exc)
        finally:
            connections.close()

    thread = threading.Thread(target=run, name="outbound", daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        connections.cut()  # it ends by itself now; nobody waits for it
        raise TooSlow
    if failed:
        raise failed[0]
    return done[0]
