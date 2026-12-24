"""The public demo's portal, with a limit on how much of it one visitor can use (README.md here, "Limits").

The demo has one CPU, and anyone may read it. Without a limit, one visitor going through every page and download
takes all of it, and everyone else waits. So each address has an allowance of pages that fills up again as time
passes. It's plenty for a person, and someone past it gets a short page saying when to carry on, before any of
the portal's own work starts. Only the demo runs this: the portal is started without it.

Addresses are kept in memory, for the minute or so until the allowance is full again, and never written down.
"""

from __future__ import annotations

import ipaddress
import threading
import time

# In each of gunicorn's two processes, so a visitor gets up to twice this.
ALLOWANCE = 60  # pages one after the other
PER_SECOND = 1  # and this many more as time passes
FILE_COST = 4  # a download takes the demo as long as a few pages
FILES = (".pdf", ".xlsx", ".csv", ".docx", ".txt")
FREE = ("/static/", "/brand", "/health")  # what every page brings with it, and the container's own check
MOST_VISITORS = 5000

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>One moment · Office Sentry demo</title></head>
<body><h1>One moment</h1><p>You've opened a lot of pages in a short time, and this small demo is shared by everyone.
Please try again in {wait} seconds.</p><p><a href="https://officesentry.co.uk/">Back to officesentry.co.uk</a></p>
</body></html>
"""


def visitor(environ: dict) -> str:
    """Who is asking: the address Cloudflare names, else the one Caddy does. An IPv6 network counts as one."""
    named = environ.get("HTTP_CF_CONNECTING_IP") or environ.get("HTTP_X_FORWARDED_FOR", "").rpartition(",")[2]
    try:
        address = ipaddress.ip_address(named.strip() or environ.get("REMOTE_ADDR", ""))
    except ValueError:
        return "unknown"
    if address.version == 6:
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


class FairShare:
    """A WSGI app that lets each visitor through to ``app`` until their allowance is used."""

    def __init__(self, app, clock=time.monotonic):
        self.app = app
        self.clock = clock
        self._left: dict[str, tuple[float, float]] = {}  # visitor: (pages left, when that was)
        self._lock = threading.Lock()

    def wait(self, who: str, cost: float) -> int:
        """Take ``cost`` pages from ``who``: 0 when they had them, else the seconds until they do."""
        now = self.clock()
        with self._lock:
            if who not in self._left and len(self._left) >= MOST_VISITORS:
                full_again = ALLOWANCE / PER_SECOND
                self._left = {k: v for k, v in self._left.items() if now - v[1] < full_again}
                if len(self._left) >= MOST_VISITORS:
                    self._left.clear()
            left, at = self._left.get(who, (ALLOWANCE, now))
            left = min(ALLOWANCE, left + (now - at) * PER_SECOND)
            if left < cost:
                self._left[who] = (left, now)
                return max(1, round((cost - left) / PER_SECOND))
            self._left[who] = (left - cost, now)
            return 0

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path.startswith(FREE):
            return self.app(environ, start_response)
        wait = self.wait(visitor(environ), FILE_COST if path.lower().endswith(FILES) else 1)
        if not wait:
            return self.app(environ, start_response)
        body = PAGE.format(wait=wait).encode()
        headers = [
            ("Content-Type", "text/html; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Retry-After", str(wait)),
            ("Cache-Control", "no-store"),
            ("X-Robots-Tag", "noindex, nofollow"),
            ("X-Content-Type-Options", "nosniff"),
            ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
        ]
        start_response("429 Too Many Requests", headers)
        return [] if environ.get("REQUEST_METHOD") == "HEAD" else [body]


def app():
    from officesentry.web import create_app

    return FairShare(create_app())
