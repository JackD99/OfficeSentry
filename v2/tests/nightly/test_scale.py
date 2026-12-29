"""200 tenants stay fast: build the scale database and time the pages people open most.

``scripts/scale_data.py`` builds 200 tenants of about 110 accounts with ``NIGHTLY_SCALE_DAYS`` (90) nights of
history, as default retention leaves it. The build itself is timed, then each page below is opened twice as
an admin who sees every tenant: the first visit ("cold") works out what the worker would normally have
precomputed, the second ("warm") is what people get on a normal day. Either going over its budget fails.
The pages in ``LEFT_TO_WORKER`` stop working things out after a few seconds and leave the rest to the worker, so the
worker's part runs between their two visits, with a budget of its own.

The budgets are several times what a development machine takes today (Oct 2026: building 40 s; What
changed 27 s cold and 0.1 s warm; Clients 5 s cold and 0.3 s warm; Projects 2 s cold and 0.1 s warm), so a
slower GitHub runner and ordinary noise pass and a real slowdown doesn't. When a change makes a page
legitimately slower, raise its budget here and say why. ``scripts/timings.py`` times more pages, the
downloads and the worker's jobs on the same data, for the numbers in DEPLOY.md.
"""

from __future__ import annotations

import os
import subprocess  # noqa: S404 (the repository's own scale script)
import sys
import time
from datetime import UTC, datetime

import pytest

from .conftest import V2, portal

TENANTS = 200
DAYS = int(os.environ.get("NIGHTLY_SCALE_DAYS", "90"))
BUILD_BUDGET = 240  # seconds, for 200 tenants and 90 nights
# Page: (cold, warm) budgets in seconds. {t} is the first tenant, {period} this month's month-end period.
PAGES = {
    "/": (10, 2),
    "/clients": (30, 2),
    "/across/checks": (20, 2),
    "/across/evidence": (10, 2),
    "/across/mfa": (10, 2),
    "/changes": (15, 2),
    "/projects": (10, 2),
    "/reporting/{period}": (20, 2),
    "/search?q=adele": (5, 2),
    "/search?q=203.0.113": (5, 2),
    "/search?q=adele+contoso": (5, 2),
    "/search?q=samual+wiliams": (5, 2),
    "/upcoming": (5, 2),
    "/tenants/{t}": (5, 2),
    "/tenants/{t}/findings": (5, 2),
    "/tenants/{t}/changes": (5, 2),
    "/tenants/{t}/data/mfa": (5, 2),
}
SIZE = 1_000_000  # bytes of HTML before it's compressed (tests/test_page_sizes.py holds every page to less)
WORKER_BUDGET = 120  # seconds, for what one of LEFT_TO_WORKER needs at every tenant
LEFT_TO_WORKER = (
    "/",
    "/clients",
    "/across/checks",
    "/across/evidence",
    "/across/mfa",
    "/changes",
    "/projects",
    "/reporting/{period}",
    *(page for page in PAGES if page.startswith("/search")),  # reads every client's data until there's an index
)
USERNAME, PASSWORD = "timer", "nightly scale check"  # noqa: S105 (a throwaway database)
# The build runs in the first test's setup, so the suite's usual two minutes a test would stop it before its own
# budget does: give every test here room for the build and its slowest page.
pytestmark = pytest.mark.timeout(BUILD_BUDGET + WORKER_BUDGET + max(cold for cold, _ in PAGES.values()) + 60)


@pytest.fixture(scope="module")
def scale(tmp_path_factory, summary):
    data = tmp_path_factory.mktemp("scale") / "data"
    env = {k: v for k, v in os.environ.items() if not k.startswith("OFFICESENTRY_")}
    start = time.monotonic()
    done = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "scripts/scale_data.py",
            "--data-dir",
            str(data),
            "--tenants",
            str(TENANTS),
            "--days",
            str(DAYS),
            "--no-backup",
        ],
        cwd=V2,
        env=env,
        capture_output=True,
        text=True,
    )
    took = time.monotonic() - start
    assert done.returncode == 0, f"scale_data.py failed:\n{done.stdout[-2000:]}\n{done.stderr[-4000:]}"
    size = (data / "officesentry.db").stat().st_size / 1e9
    summary.append(
        f"### Scale: {TENANTS} tenants, {DAYS} nights ({size:.2f} GB)\n\n"
        f"Building it took {took:.0f} s (budget {BUILD_BUDGET} s).\n\n"
        "| Page | First visit | Normal visit | Budget |\n|---|---|---|---|"
    )
    from werkzeug.security import generate_password_hash

    from officesentry.db import connect, utcnow

    db = connect(data / "officesentry.db")
    db.execute(
        "INSERT INTO users (username, password_hash, role, all_tenants, created_at) VALUES (?, ?, 'admin', 1, ?)",
        (USERNAME, generate_password_hash(PASSWORD, method="pbkdf2:sha256:1"), utcnow()),
    )
    tenant = db.execute("SELECT MIN(id) FROM tenants").fetchone()[0]
    db.close()
    cfg, client = portal(data, USERNAME, PASSWORD)
    from officesentry.month_end import current_period

    return client, {"t": tenant, "period": current_period(cfg.timezone)}, took, cfg.db_path


def _worker_catches_up(db_path, page) -> float:
    """What the worker works out for ``page`` when a visit leaves it (its part of ``precomputed.refresh``). Returns the
    seconds it took."""
    from officesentry import grades, month_end, projects, search_index, upcoming
    from officesentry.db import connect
    from officesentry.reports import month_changes, monthly_review, rollups

    db = connect(db_path)
    try:
        start = time.monotonic()
        tenants = db.execute("SELECT * FROM tenants").fetchall()
        if page == "/changes":
            month_changes.across(db, tenants, month_changes.DEFAULT_DAYS)
        elif page == "/across/evidence":
            rollups.evidence_rollup(db, tenants)
        elif page == "/across/checks":
            rollups.check_matrix(db, tenants)
        elif page == "/across/mfa":
            rollups.data_rollup(db, tenants, "mfa")
        elif page.startswith("/search"):
            for tenant in tenants:
                search_index.refresh(db, tenant)
        elif page == "/projects":
            projects.pipeline(db, tenants)
        elif page == "/reporting/{period}":
            month_end.review_facts(db, tenants)
        elif page == "/clients":
            month_end.review_facts(db, tenants)
            projects.pipeline(db, tenants)
            upcoming.collect(db, tenants)
        else:
            for tenant in tenants:
                monthly_review.rollup_row(db, tenant, cached=True)
            grades.rows(db, tenants)
        return time.monotonic() - start
    finally:
        db.close()


def test_building_200_tenants_stays_within_budget(scale):
    _, _, took, _ = scale
    assert took <= BUILD_BUDGET, f"scale_data.py took {took:.0f} s for {TENANTS} tenants (budget {BUILD_BUDGET} s)"


@pytest.mark.parametrize("page", PAGES)
def test_page_stays_fast_at_200_tenants(page, scale, summary):
    client, fill, _, db_path = scale
    cold_budget, warm_budget = PAGES[page]
    url = page.format(**fill)
    times = []
    for visit in range(2):
        while visit and page in LEFT_TO_WORKER:  # again when midnight UTC passes: what's stored is for the day
            day = datetime.now(UTC).date()
            worker = _worker_catches_up(db_path, page)
            if datetime.now(UTC).date() != day:
                continue
            assert worker <= WORKER_BUDGET, f"{page} took the worker {worker:.0f} s (budget {WORKER_BUDGET} s)"
            break
        start = time.monotonic()
        resp = client.get(url)
        times.append(time.monotonic() - start)
        assert resp.status_code == 200, f"{url} returned {resp.status_code}"
        assert len(resp.data) <= SIZE, f"{url} is {len(resp.data):,} bytes (at most {SIZE:,})"
    cold, warm = times
    summary.append(f"| `{page}` | {cold:.2f} s | {warm:.2f} s | {cold_budget} s / {warm_budget} s |")
    assert cold <= cold_budget and warm <= warm_budget, (
        f"{url} took {cold:.2f} s (first visit, budget {cold_budget} s) and {warm:.2f} s (budget {warm_budget} s)"
    )
