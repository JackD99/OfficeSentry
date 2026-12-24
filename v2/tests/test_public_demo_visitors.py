"""The public demo's limit on how much of it one visitor can use (deploy/public/demo_visitors.py)."""

import importlib.util
from pathlib import Path

import pytest

PUBLIC = Path(__file__).resolve().parent.parent / "deploy" / "public"


@pytest.fixture
def demo():
    spec = importlib.util.spec_from_file_location("demo_visitors", PUBLIC / "demo_visitors.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def ask(demo):
    clock = Clock()

    def portal(environ, start_response):
        start_response("200 OK", [])
        return [b"a page"]

    share = demo.FairShare(portal, clock)

    def ask(path="/reports", who="203.0.113.7", method="GET", **more):
        got = {}

        def start_response(status, headers):
            got.update(status=int(status[:3]), headers=dict(headers))

        environ = {"PATH_INFO": path, "REQUEST_METHOD": method, "HTTP_CF_CONNECTING_IP": who, **more}
        got["body"] = b"".join(share(environ, start_response))
        return got

    ask.clock, ask.share = clock, share
    return ask


def test_a_visitor_past_their_allowance_waits_and_nobody_else_does(demo, ask):
    assert [ask()["status"] for _ in range(demo.ALLOWANCE)] == [200] * demo.ALLOWANCE
    refused = ask()
    assert refused["status"] == 429 and refused["headers"]["Retry-After"] == "1"
    assert b"One moment" in refused["body"] and b"a page" not in refused["body"]
    assert ask(who="203.0.113.8")["status"] == 200
    ask.clock.now += 5
    assert [ask()["status"] for _ in range(6)] == [200] * 5 + [429]
    ask.clock.now += 3600  # it fills up, and no further
    assert [ask()["status"] for _ in range(demo.ALLOWANCE + 1)] == [200] * demo.ALLOWANCE + [429]


def test_a_download_counts_as_a_few_pages(demo, ask):
    files = demo.ALLOWANCE // demo.FILE_COST
    assert [ask("/tenants/1/report.PDF")["status"] for _ in range(files + 1)] == [200] * files + [429]
    assert ask("/tenants/1/report.pdf")["headers"]["Retry-After"] == str(demo.FILE_COST)


def test_what_every_page_brings_and_the_health_check_are_free(demo, ask):
    for _ in range(demo.ALLOWANCE + 1):
        ask()
    for path in ("/static/app.css", "/brand.css", "/brand/logo", "/health"):
        assert ask(path)["status"] == 200
    assert ask(method="HEAD")["body"] == b""


def test_who_a_visitor_is(demo):
    assert demo.visitor({"HTTP_CF_CONNECTING_IP": "203.0.113.7", "REMOTE_ADDR": "172.18.0.2"}) == "203.0.113.7"
    assert demo.visitor({"HTTP_X_FORWARDED_FOR": "10.9.9.9, 203.0.113.9"}) == "203.0.113.9"  # the one Caddy added
    assert demo.visitor({"REMOTE_ADDR": "172.18.0.2"}) == "172.18.0.2"
    one, two = ({"HTTP_CF_CONNECTING_IP": f"2001:db8:1:2::{n}"} for n in (1, 2))
    assert demo.visitor(one) == demo.visitor(two) == "2001:db8:1:2::/64"
    assert demo.visitor({"HTTP_CF_CONNECTING_IP": "nonsense"}) == "unknown"


def test_visitors_are_forgotten(demo, ask, monkeypatch):
    monkeypatch.setattr(demo, "MOST_VISITORS", 3)
    for n in range(1, 4):
        ask(who=f"203.0.113.{n}")
    ask.clock.now += demo.ALLOWANCE / demo.PER_SECOND
    ask(who="203.0.113.4")
    assert set(ask.share._left) == {"203.0.113.4"}
    for n in range(5, 9):
        ask(who=f"203.0.113.{n}")
    assert len(ask.share._left) <= 3


def test_only_the_demo_is_limited():
    assert "demo_visitors:app()" in (PUBLIC / "demo.sh").read_text(encoding="utf-8")
    assert "COPY demo_visitors.py ./" in (PUBLIC / "Dockerfile").read_text(encoding="utf-8")
    assert "deploy/public/demo_visitors.py" in (PUBLIC / "build-demo.sh").read_text(encoding="utf-8")
    assert "demo_visitors" not in (PUBLIC.parent.parent / "Dockerfile").read_text(encoding="utf-8")
