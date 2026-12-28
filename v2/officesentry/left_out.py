"""Who no longer gets which emails, and why: the list on Emailed reports, the line on Today, and what the team is told
once for each address. ``mail_access`` decides it each time an email goes; this asks the same of every email that's
switched on, before its time comes."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import timedelta

from . import alert_email, alerts, delivery, mail_access, mailer, system_alerts, tenant_groups
from .devices import parse_ts
from .mail_access import ACCESS, GONE, About, LeftOut
from .schedule import periodic
from .text import plural
from .times import ISO

log = logging.getLogger(__name__)

EVERY = timedelta(hours=1)
TOLD = "left_out.told"  # settings: who the team was told about, and when it was last looked at
SHOWN = 5  # addresses named in the message to the team


@dataclass(frozen=True)
class Missed:
    """One email somebody on it doesn't get."""

    title: str
    tenant_id: int | None  # None: it's the team's, across clients
    client: str
    about: About
    left: LeftOut
    some: bool = False  # it's about one client at a time, and they still get it for the clients they see


@dataclass
class Address:
    email: str
    name: str
    missed: list[Missed] = field(default_factory=list)

    @property
    def reason(self) -> str:
        return self.missed[0].left.reason

    @property
    def user_id(self) -> int | None:
        return self.missed[0].left.user_id

    @property
    def noted(self) -> bool:
        """Somebody has said all of it is fine."""
        return all(m.left.noted for m in self.missed)

    @property
    def contact_ids(self) -> list[int]:
        return list(dict.fromkeys(m.left.contact["id"] for m in self.missed))


@dataclass
class Everything:
    addresses: list[Address]
    nobody: dict[str, str]  # emails that go to nobody now: what names each, and its title

    @property
    def to_look_at(self) -> list[Address]:
        return [a for a in self.addresses if not a.noted]


def title(conn, schedule) -> str:
    what = " + ".join(delivery.schedule_titles(schedule, conn)) or "Reports"
    if schedule["kind"] == "report":
        return what
    group = tenant_groups.get(conn, schedule["group_id"])
    return f"{what} · {group['name'] if group else 'every client'}"


def everything(conn, tenants=None, across: bool = True) -> Everything:
    """Everybody left out of an email now. ``tenants`` keeps it to the emails of these clients, and ``across`` says
    whether to look at the team's."""
    accounts = mail_access.Accounts(conn)
    only = None if tenants is None else {t["id"] for t in tenants}
    active = {t["id"]: t for t in delivery.covered(conn, None)}
    # An address with no account, now or before, is never left out, so its emails needn't be looked into.
    asked = {c["id"] for c in conn.execute("SELECT * FROM contacts") if c["account_gone_at"] or accounts.of(c["email"])}
    missed: list[Missed] = []
    nobody: dict[str, str] = {}

    def on(owner: str) -> set[int]:
        table, column = {
            "schedule": ("email_schedule_recipients", "schedule_id"),
            "alert": ("email_alert_recipients", "alert_id"),
        }[owner]
        return {r[0] for r in conn.execute(f"SELECT {column}, contact_id FROM {table}") if r[1] in asked}

    def wanted(row) -> bool:
        if row["tenant_id"] is None:
            return across
        return row["tenant_id"] in active and (only is None or row["tenant_id"] in only)

    ids = on("schedule")
    for s in conn.execute("SELECT * FROM email_schedules WHERE enabled = 1 AND group_deleted IS NULL ORDER BY id"):
        if s["id"] not in ids or not wanted(s):
            continue
        gets, left = delivery.who_gets(conn, s, accounts)
        if not left:
            continue
        client = active[s["tenant_id"]]["name"] if s["tenant_id"] else ""
        named = title(conn, s)
        missed += [Missed(named, s["tenant_id"], client, About(s["id"]), x) for x in left]
        if not gets:
            nobody[f"schedule:{s['id']}"] = named
    ids = on("alert")
    for a in conn.execute("SELECT * FROM email_alerts WHERE enabled = 1 ORDER BY id"):
        if a["id"] not in ids or not wanted(a):
            continue
        if a["tenant_id"]:
            tenant = active[a["tenant_id"]]
            gets, left = delivery.who_gets_alert(conn, a, tenant, accounts)
            missed += [Missed("New findings", tenant["id"], tenant["name"], About(alert_id=a["id"]), x) for x in left]
            if left and not gets:
                nobody[f"alert:{a['id']}"] = "New findings"
        else:
            contacts = delivery.recipients(conn, "alert", a["id"])
            asks = [delivery.alert_needs(t) for t in active.values()]
            missed += _by_client(conn, contacts, asks, "New findings · every client", About(alert_id=a["id"]), accounts)
    if across and (
        asks := [
            alert_email.needs(t) for t in active.values() if alert_email.ready(conn, alerts.settings(conn, t["id"]))
        ]
    ):
        missed += _by_client(conn, delivery.team_contacts(conn), asks, "Changes by email", About(), accounts)
    by_address: dict[tuple[str, str], Address] = {}
    for m in missed:
        c = m.left.contact
        there = by_address.setdefault((m.left.reason, c["email"].casefold()), Address(c["email"], c["name"]))
        there.name = there.name or c["name"]
        there.missed.append(m)
    found = sorted(by_address.values(), key=lambda a: (a.reason != GONE, (a.name or a.email).casefold()))
    return Everything(found, nobody)


def _by_client(conn, contacts, asks: list[mail_access.Needs], named: str, about: About, accounts) -> list[Missed]:
    """An alert that goes out for one client at a time, over all of them."""
    whole = mail_access.Needs(
        {t: caps for n in asks for t, caps in n.clients.items()}, {t: name for n in asks for t, name in n.names.items()}
    )
    _, left = mail_access.sort_out(conn, contacts, whole, about, accounts)
    out = []
    for x in left:
        some = x.reason == ACCESS and any(
            not mail_access.sort_out(conn, [x.contact], n, about, accounts)[1] for n in asks
        )
        out.append(Missed(named, None, "", about, x, some))
    return out


# -- Telling the team, once --------------------------------------------------------------------------------------------


def _why(address: Address) -> str:
    """Without naming a client: the message goes to the whole team."""
    if address.reason == ACCESS:
        return "the account can't open everything in them"
    return address.missed[0].left.why


def problem(new: list[Address], nobody: list[str]) -> system_alerts.Problem:
    n = len(new)
    if new:
        said = f"{plural(n, 'address', 'addresses')} no longer {'gets' if n == 1 else 'get'} some emails"
        text = "; ".join(f"{a.email}: {_why(a)}" for a in new[:SHOWN])
        text += f"; and {n - SHOWN} more." if n > SHOWN else "."
    else:
        said = f"{plural(len(nobody), 'email')} {'goes' if len(nobody) == 1 else 'go'} to nobody now"
        text = "Everybody on it lost their access." if len(nobody) == 1 else "Everybody on them lost their access."
    if new and nobody:
        text += f" {plural(len(nobody), 'email')} {'goes' if len(nobody) == 1 else 'go'} to nobody now."
    fix = "On Email reports, give them access, remove the address or keep sending."
    return system_alerts.Problem("emails", said, text, fix)


@periodic("left_out")
def _job(ctx) -> None:
    """Registered with the worker through ``worker.JOB_MODULES``."""
    tell(ctx.app, ctx.conn, ctx.vault, ctx.cfg, ctx.now)


def tell(app, conn, vault, cfg, now) -> bool:
    """Tell the team about every address left out that it hasn't been told of, and every email that goes to nobody.
    Returns whether something was sent."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (TOLD,)).fetchone()
    try:
        state = json.loads(row["value"]) if row else {}
    except ValueError:
        state = {}
    looked = parse_ts(state.get("at"))
    if looked and now - looked < EVERY:
        return False
    if not mailer.is_configured(mailer.mail_settings(conn)):
        return False
    found = everything(conn)
    now_out = {f"{a.reason}:{a.email.casefold()}": a for a in found.to_look_at}
    told = set(state.get("told", ()))
    new = [a for key, a in now_out.items() if key not in told]
    nobody = {key: t for key, t in found.nobody.items() if key not in told}
    sent = False
    if new or nobody:
        link = cfg.base_url.rstrip("/") + "/emails#left-out"
        sent = (
            system_alerts.tell_once(
                app, conn, vault, cfg, problem(new, list(nobody.values())), link, "Open Email reports"
            )
            is True
        )
    # Somebody who gets their emails again and loses them later is told about again.
    keep = {*now_out, *found.nobody}
    known = keep if sent or not (new or nobody) else keep & told
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (TOLD, json.dumps({"at": now.strftime(ISO), "told": sorted(known)})),
    )
    return sent
