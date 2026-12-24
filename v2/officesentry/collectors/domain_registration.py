"""Domain names: when each name the client has proved it owns runs out, from the registries (``rdap.py``).

Only while an admin has domain lookups switched on (``domain_lookups.py``), which is asked again before every request,
and never for a client left out. The names come from what's already collected, so Microsoft isn't asked anything.

Every night's run holds every name, most of them as they were: a name is asked about once a week, on its own day, and
every night when it's close to running out or the last try failed (``domain_names.due``). Whoever runs a client's
tenant decides how many names it has, so a client has ``DAILY`` requests a day whatever is asked of it,
longest-waiting names first. Each name is stored as asked before it is, so a run that breaks off doesn't start again.
"""

from __future__ import annotations

import time
from collections import Counter
from datetime import UTC, datetime

from .. import dnscheck, domain_lookups, rdap, store
from .. import domain_names as names
from ..db import transaction
from ..devices import parse_ts
from ..text import plural
from .base import Collector, NothingToRead, RunContext, register
from .domains import tenant_domain_names

NAMES = 500  # the most names kept for one client
DAILY = 25  # requests for one client in any 20 hours, failed ones too
SECONDS = 120  # a run stops asking after this long


def held(conn, tenant_id: int) -> dict[names.Lookup, list[str]]:
    """The names this client's domains were registered as, each with the domains it covers."""
    run = store.latest_run(conn, tenant_id, "tenant_profile")
    listed = tenant_domain_names(store.run_objects(conn, run["id"], "organization")) if run else []
    run = store.latest_run(conn, tenant_id, "directory_sync")
    domains = store.run_objects(conn, run["id"], "domain") if run else []
    unproven = {str(d["_id"]).lower() for d in domains if d.get("isVerified") is not True}
    out: dict[names.Lookup, list[str]] = {}
    for name in listed:
        # Anyone who manages the tenant can add a name they don't own. It stays unverified, and isn't asked about.
        if not names.microsofts(name) and name not in unproven:
            out.setdefault(names.lookup(name), []).append(name)
    return out


def _known(conn, tenant_id: int) -> dict[str, dict]:
    """What the last run that stored any names knew of each one, whether or not it got to the end."""
    run = conn.execute(
        "SELECT id FROM runs WHERE tenant_id = ? AND collector = ? AND status IN ('succeeded', 'partial', 'failed')"
        " AND EXISTS (SELECT 1 FROM objects WHERE run_id = runs.id AND kind = ?) ORDER BY id DESC LIMIT 1",
        (tenant_id, names.COLLECTOR, names.KIND),
    ).fetchone()
    return {r["_id"]: r for r in store.run_objects(conn, run["id"], names.KIND)} if run else {}


def _keep(ctx: RunContext, rows: dict[str, dict]) -> None:
    with transaction(ctx.conn):
        store.add_objects(ctx.conn, ctx.run_id, names.KIND, list(rows.items()))


def _in_dns(name: str) -> bool:
    """Whether DNS has name servers for it. A lookup that failed proves nothing, so it counts as yes."""
    try:
        return bool(dnscheck.lookup(name, "NS"))
    except dnscheck.DnsError:
        return True


@register
class DomainRegistration(Collector):
    key = names.COLLECTOR
    title = "Domain names"
    description = (
        "When each of the client's domain names runs out, who it's registered with and its name servers, from the "
        "public registries. Only while domain lookups are switched on."
    )
    permissions = ()
    addon = True

    @classmethod
    def applies(cls, conn, tenant) -> bool:
        return domain_lookups.asks(conn, tenant["id"])

    def collect(self, ctx: RunContext) -> None:
        tenant_id = ctx.tenant["id"]
        if not domain_lookups.asks(ctx.conn, tenant_id):
            raise NothingToRead("Domain lookups are off or on hold for this client, so no registry was asked anything")
        now = datetime.now(UTC)
        found = held(ctx.conn, tenant_id)
        if len(found) > NAMES:
            ctx.warn(f"Kept the first {NAMES} of {len(found)} domain names")
            found = dict(list(found.items())[:NAMES])
        before = _known(ctx.conn, tenant_id)
        rows = {f.name: names.unasked(f, covers, before.get(f.name)) for f, covers in found.items()}
        # Counted over every name the last run held, so taking one off and adding another doesn't start again.
        asked = sum(_lately(row, now) for row in {**before, **rows}.values())
        waiting = [f for f in found if f.url and names.due(f.name, rows[f.name], now)]
        waiting.sort(key=lambda f: (rows[f.name]["triedAt"] or "", f.name))
        self._ask(ctx, waiting, rows, DAILY - asked)
        ctx.objects(names.KIND, list(rows.items()))

    def _ask(self, ctx: RunContext, waiting: list[names.Lookup], rows: dict[str, dict], most: int) -> None:
        end = time.monotonic() + SECONDS
        trouble: Counter = Counter()
        asked, closed = 0, set()
        for f in waiting:
            left = end - time.monotonic()
            host = rdap.host_of(f)
            if asked >= most or left <= 0:
                break
            if host in closed:
                continue
            if not rdap.PACE.turn(host, left):
                closed.add(host)
                continue
            if not domain_lookups.asks(ctx.conn, ctx.tenant["id"]):  # switched off, or left out, since the run began
                break
            row, now = rows[f.name], datetime.now(UTC)
            # Every name the first time, so whatever is stored last holds all that's known.
            kept = rows if not asked else {}
            _keep(ctx, {**kept, f.name: names.failed(row, now, "unreachable")})
            asked += 1
            try:
                rows[f.name] = names.answered(row, now, rdap.ask(f))
            except rdap.NotFound:
                rows[f.name] = names.not_found(row, now, _in_dns(f.name))
            except rdap.NoAnswer as exc:
                rows[f.name] = names.failed(row, now, exc.reason)
                trouble[host, exc.reason] += 1
            _keep(ctx, {f.name: rows[f.name]})
        # The registry and how many, never which names: run logs go in the support package.
        for (host, reason), n in sorted(trouble.items()):
            ctx.log(f"{host}: {plural(n, 'name')} not answered, since {names.REASONS[reason]}", "warning")
        ctx.log(f"Asked about {plural(asked, 'name')}")


def _lately(row: dict, now: datetime) -> bool:
    tried = parse_ts(row.get("triedAt"))
    return tried is not None and now - tried < names.NEVER_SOONER
