"""``outbound.get`` against real servers on this machine: its limits cover the whole request, whatever is slow."""

import datetime as dt
import gzip
import ipaddress
import socket
import ssl
import threading
import time

import pytest
import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from officesentry import alerts, outbound

HOST = "slow.example"
LIMIT = 0.6


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, HOST)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    path = tmp_path_factory.mktemp("tls") / "server.pem"
    pem = serialization.Encoding.PEM
    private = key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    path.write_bytes(private + cert.public_bytes(pem))
    return path


@pytest.fixture
def serve(certificate, monkeypatch):
    """Start a server that handles its one connection with ``talk(socket)`` and give its address. ``tls=False``
    leaves the connection as it is, so the handshake never comes."""
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "CURL_CA_BUNDLE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(certificate))
    monkeypatch.setattr(outbound, "resolve", lambda host, port: ["127.0.0.1"])
    monkeypatch.setattr(outbound, "_is_public", lambda ip: ip == ipaddress.ip_address("127.0.0.1"))
    listeners, threads = [], []

    def start(talk, tls=True) -> str:
        listener = socket.create_server(("127.0.0.1", 0))
        listeners.append(listener)

        def run():
            try:
                sock, _ = listener.accept()
                with sock:
                    if tls:
                        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                        context.minimum_version = ssl.TLSVersion.TLSv1_2
                        context.load_cert_chain(certificate)
                        with context.wrap_socket(sock, server_side=True) as secure:
                            secure.recv(4096)
                            talk(secure)
                    else:
                        talk(sock)
            except OSError:
                pass  # the other end hung up, which is what these tests are about

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        threads.append(thread)
        return f"https://{HOST}:{listener.getsockname()[1]}/x"

    start.threads = threads
    yield start
    for listener in listeners:
        listener.close()


def drip(sock, data: bytes, forever=b"a") -> None:
    sock.sendall(data)
    end = time.monotonic() + 20
    while time.monotonic() < end:
        sock.sendall(forever)
        time.sleep(0.05)


def test_an_answer_is_read(serve):
    body = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nX-Kind: Test\r\n\r\nok"
    answer = outbound.get(serve(lambda s: s.sendall(body)), seconds=5, max_bytes=100)
    assert (answer.status, answer.body, answer.headers["x-kind"]) == (200, b"ok", "Test")


@pytest.mark.parametrize(
    ("talk", "tls"),
    [
        (lambda s: drip(s, b"HTTP/1.1 200 OK\r\nX-Slow: "), True),
        (lambda s: drip(s, b"HTTP/1.1 200 OK\r\nContent-Length: 90000\r\n\r\n"), True),
        (lambda s: drip(s, b"", b""), True),
        (lambda s: drip(s, b"", b""), False),
    ],
    ids=["headers", "body", "silence", "no handshake"],
)
def test_the_limit_is_on_the_whole_of_it(serve, talk, tls):
    url = serve(talk, tls)
    began = time.monotonic()
    with pytest.raises((outbound.TooSlow, requests.exceptions.Timeout)):
        outbound.get(url, seconds=LIMIT, max_bytes=100_000)
    assert time.monotonic() - began < LIMIT + 1
    # And nothing is left behind: the connection was cut, so the request's own thread ends too.
    end = time.monotonic() + 3
    while time.monotonic() < end and any(t.name == "outbound" for t in threading.enumerate()):
        time.sleep(0.02)
    assert not [t for t in threading.enumerate() if t.name == "outbound"]


def test_a_slow_dns_answer_counts(serve, monkeypatch):
    monkeypatch.setattr(outbound, "resolve", lambda host, port: time.sleep(1.5) or ["127.0.0.1"])
    began = time.monotonic()
    with pytest.raises(outbound.TooSlow):
        outbound.get(f"https://{HOST}/x", seconds=0.2, max_bytes=100)
    assert time.monotonic() - began < 1
    time.sleep(1.5)  # let it end before the next test


def test_the_size_is_what_it_unpacks_to(serve):
    packed = gzip.compress(b"0" * 5_000_000)
    head = b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: %d\r\n\r\n" % len(packed)
    with pytest.raises(outbound.TooLarge):
        outbound.get(serve(lambda s: s.sendall(head + packed)), seconds=5, max_bytes=10_000)


def test_a_redirect_is_an_answer_not_a_way_on(serve):
    head = b"HTTP/1.1 302 Found\r\nLocation: https://169.254.169.254/\r\nContent-Length: 2\r\n\r\nno"
    answer = outbound.get(serve(lambda s: s.sendall(head)), seconds=5, max_bytes=100)
    assert (answer.status, answer.body) == (302, b"")


@pytest.mark.parametrize("private", [False, True])
def test_what_a_webhook_says_is_never_read(serve, monkeypatch, private):
    """Only how it answered counts, so a long answer can't hold up the other alerts."""
    sent, stopped = [], threading.Event()

    def endless(sock):
        sock.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n\r\n")
        try:
            while len(sent) < 500:
                sock.sendall(b"a" * 2**20)
                sent.append(1)
        finally:
            stopped.set()

    url = serve(endless)
    if private:  # the server's owner allows internal webhooks, so the name is looked up by the connection itself
        monkeypatch.setenv(alerts.ALLOW_PRIVATE_ENV, "1")
        real = socket.getaddrinfo
        monkeypatch.setattr(
            socket, "getaddrinfo", lambda host, *a, **k: real("127.0.0.1" if host == HOST else host, *a, **k)
        )
    began = time.monotonic()
    alerts.post(url, {"x": 1})
    assert time.monotonic() - began < 5
    assert stopped.wait(5) and len(sent) < 50  # hung up on, long before the end


def test_a_webhook_that_drips_its_answer_is_cut_off(serve, monkeypatch):
    monkeypatch.setattr(alerts, "TIMEOUT", LIMIT)
    url = serve(lambda s: drip(s, b"HTTP/1.1 200 OK\r\nX-Slow: "))
    began = time.monotonic()
    with pytest.raises(alerts.AlertError, match="No answer within"):
        alerts.post(url, {"x": 1})
    assert time.monotonic() - began < LIMIT + 1


@pytest.mark.parametrize("url", ["http://a.example/", "ftp://a.example/", "https:///x", "//a.example/"])
def test_only_https(url):
    with pytest.raises(ValueError):
        outbound.get(url, seconds=1, max_bytes=1)


def test_internal_addresses_are_refused(monkeypatch):
    monkeypatch.setattr(outbound, "resolve", lambda host, port: ["52.1.2.3", "10.0.0.1"])
    with pytest.raises(outbound.NotPublic):
        outbound.get("https://a.example/", seconds=1, max_bytes=1)


def test_an_address_a_cloud_keeps_for_itself_is_not_public(monkeypatch):
    monkeypatch.setattr(outbound, "resolve", lambda host, port: ["168.63.129.16"])
    with pytest.raises(outbound.NotPublic):
        outbound.public_address("hooks.example")
