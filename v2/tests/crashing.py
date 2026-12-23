"""The real worker in a process of its own, killed with SIGKILL at a chosen moment (``tests/test_crashes.py``).

``run(data_dir, kill)`` starts ``python -m tests.crashing`` on an install and waits for it. The worker does one
round (``run_worker(once=True)``): housekeeping, the daily pass, every queued collection and every task. Microsoft
answers at the HTTP level (``tests/seed.py``); what leaves the server, an email or a webhook post, is written to
``sent.jsonl`` in the data folder at the moment the other side has taken it, so it's still known after the kill.

``kill`` is ``"<module>:<name>:<before|after>:<n>"``: the process kills itself around the nth call of that function.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

SENT = "sent.jsonl"
COLLECTORS = ("tenant_profile", "users", "admin_roles", "admin_activity")  # enough for findings, and quick


def run(data_dir: Path, kill: str = "", now: str = "") -> int:
    """One round of the worker. Returns its exit code: ``-signal.SIGKILL`` when it was killed as asked."""
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "tests.crashing", str(data_dir), kill, now],
        cwd=Path(__file__).parent.parent,
        env={k: v for k, v in os.environ.items() if not k.startswith("OFFICESENTRY_")},
        capture_output=True,
        text=True,
        timeout=100,
    )
    if done.returncode not in (0, -signal.SIGKILL):
        raise AssertionError(f"The worker ended with {done.returncode}:\n{done.stderr[-3000:]}")
    return done.returncode


def sent(data_dir: Path, kind: str | None = None) -> list[dict]:
    path = data_dir / SENT
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return [r for r in rows if kind in (None, r["kind"])]


# -- In the worker's process ---------------------------------------------------------------------------------------


def _note(data_dir: Path, **what) -> None:
    fd = os.open(data_dir / SENT, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    os.write(fd, (json.dumps(what) + "\n").encode())
    os.close(fd)


def _die() -> None:
    os.kill(os.getpid(), signal.SIGKILL)


def _arm(spec: str) -> None:
    import importlib

    module, name, when, n = spec.split(":")
    owner = importlib.import_module(module)
    *path, last = name.split(".")
    for part in path:
        owner = getattr(owner, part)
    real, left = getattr(owner, last), [int(n)]

    def armed(*args, **kwargs):
        left[0] -= 1
        if left[0] == 0 and when == "before":
            _die()
        result = real(*args, **kwargs)
        if left[0] == 0 and when == "after":
            _die()
        return result

    setattr(owner, last, armed)


def main(data_dir: Path, kill: str) -> None:
    from unittest.mock import patch

    import responses

    from officesentry import alerts, mailer, schedule, system_health, worker
    from officesentry.config import load_config
    from tests import graphdata as gd
    from tests.seed import exchange_factory, graph_factory, mock_tenant

    class SMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def send_message(self, msg, from_addr=None, to_addrs=None):
            _note(data_dir, kind="mail", to=sorted(to_addrs), subject=msg["Subject"])

    def post(url, payload, secret=None):
        _note(data_dir, kind="post", event=payload["event"], key=payload["key"])

    mailer.smtplib.SMTP = SMTP
    alerts.post = post
    schedule.nightly_collectors = lambda conn=None, tenant=None: list(COLLECTORS)
    system_health.disk_usage = lambda path: (40.0, 60 * 2**30, 100 * 2**30)
    cfg = load_config(data_dir=data_dir, testing=True, secure_cookies=False, require_mfa="off", backup_cron="")
    if kill:
        _arm(kill)
    with (
        responses.RequestsMock(assert_all_requests_are_fired=False) as rsps,
        patch("officesentry.dnscheck.lookup", gd.fake_dns),
    ):
        mock_tenant(rsps)
        worker.run_worker(cfg, once=True, graph_factory=graph_factory, exchange_factory=exchange_factory)


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
