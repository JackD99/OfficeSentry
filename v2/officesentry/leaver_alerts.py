"""Telling whoever looks after somebody's leaving that the account is still open once they've gone (``leaving.py``).

Each new read of a client's accounts after somebody's last day is looked at once. If they can still sign in, one email
goes to the colleague it's handed to, else to whoever set the date. When neither has an address or may still open the
client's People, it goes to the team contacts who may (``mail_access``). It goes once for each last day; one that
couldn't be sent is tried again after the next read. Nobody needs to have set anything up: without email it's on Today,
Coming up and My work all the same.

Never to Teams, Slack or a webhook: a channel has more people in it than should hear who is leaving.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from . import delivery, gate, leaving, mail_access, mailer, portal_alerts, store
from .alerts import Message
from .formatting import day
from .leaving import Leaving
from .mail_text import mail_detail, mail_name
from .reports.data_reports import user_path
from .reports.profile import left_behind
from .reports.profile.leavers import Stored
from .schedule import TickContext, periodic
from .snapshot import TenantSnapshot
from .times import ISO

log = logging.getLogger(__name__)

EVENT = "leaver.open"


def due(conn, now: datetime) -> list[tuple[Leaving, int]]:
    """Whose last day is over, not told about yet, at a client whose accounts have been read since they were last looked
    at, with that read."""
    rows = conn.execute(
        "SELECT l.*, (SELECT MAX(id) FROM runs r WHERE r.tenant_id = l.tenant_id AND r.collector = 'users'"
        " AND r.status IN ('succeeded', 'partial')) AS read"
        " FROM leaving_dates l JOIN tenants t ON t.id = l.tenant_id"
        " WHERE l.told_at IS NULL AND l.last_day < ? AND t.enabled = 1 AND t.archived_at IS NULL ORDER BY l.id",
        (leaving.local_day(now).isoformat(),),
    ).fetchall()
    out = []
    for r in rows:
        values = dict(r)
        read = values.pop("read")
        if read and read != values["looked_at"]:
            out.append((leaving.from_row(values), read))
    return out


def who_looks_after(conn, w: Leaving):
    """The account that's told: who it's handed to, else who set the date. None when neither may open the client's
    People any more, or has an address."""
    row = conn.execute(
        "SELECT handed_to FROM item_state WHERE tenant_id = ? AND item_key = ?", (w.tenant_id, w.key)
    ).fetchone()
    holder = conn.execute("SELECT * FROM users WHERE id = ?", (row["handed_to"] if row else None,)).fetchone()
    setter = conn.execute("SELECT * FROM users WHERE username = ?", (w.said_by,)).fetchone()
    for user in (holder, setter):
        if user is not None and address_of(user) and mail_access.may_open(conn, user, _needs(w.tenant_id)):
            return user
    return None


def address_of(user) -> str | None:
    return portal_alerts.address_of(user) or (user["username"] if mailer.valid_email(user["username"]) else None)


def _needs(tenant_id: int, name: str = "") -> mail_access.Needs:
    return mail_access.Needs({tenant_id: frozenset({leaving.NEEDS})}, {tenant_id: name})


def message(base_url: str, tenant, w: Leaving, name: str, behind: str) -> Message:
    return Message(
        EVENT,
        f"{name} has left {tenant['name']} and can still sign in",
        f"Their last day was {day(w.last_day)}, and their account was still open when it was read since. Block sign-in "
        "in the Microsoft 365 admin centre, then work through what's left on their page.",
        base_url.rstrip("/") + user_path(tenant["id"], w.user_id) + "#leaving",
        dict(tenant),
        facts=[("Still there", behind)] if behind else [],
        button="Open their page",
        severity="high",
    )


@periodic("leavers")
def tick(ctx: TickContext) -> None:
    if gate.quiet(ctx.conn):
        return  # looked at once Office Sentry sends again
    for w, read in due(ctx.conn, ctx.now):
        try:
            _look(ctx, w, read)
        except Exception:  # one client's mustn't hold up everyone's, and it's looked at again after the next read
            log.exception("Checking whether somebody who left tenant %s can still sign in failed", w.tenant_id)
            ctx.conn.execute("UPDATE leaving_dates SET looked_at = ? WHERE id = ?", (read, w.id))


def _look(ctx: TickContext, w: Leaving, read: int) -> None:
    conn, told = ctx.conn, False
    tenant = store.get_tenant(conn, w.tenant_id)
    snap = TenantSnapshot(conn, tenant)
    if leaving.stands(snap, w, ctx.now) == leaving.OPEN:
        told = _tell(ctx, tenant, snap, w)
    now = datetime.now(UTC).strftime(ISO)
    # Only the day that was looked at: somebody may have changed it meanwhile.
    conn.execute(
        "UPDATE leaving_dates SET looked_at = ?, told_at = ? WHERE id = ? AND last_day = ?",
        (read, now if told else None, w.id, w.last_day.isoformat()),
    )


def _tell(ctx: TickContext, tenant, snap: TenantSnapshot, w: Leaving) -> bool:
    """Whether the email went."""
    conn = ctx.conn
    if ctx.app is None or not mailer.is_configured(mailer.mail_settings(conn)):
        return False
    who, left = who_looks_after(conn, w), []
    if who is not None:
        to = [address_of(who)]
    else:
        team, left = mail_access.sort_out(
            conn, delivery.team_contacts(conn), _needs(tenant["id"], tenant["name"]), mail_access.About()
        )
        to = [c["email"] for c in team]
    if not to:
        return False
    user = leaving.account(snap, w.user_id) or {}
    name = user.get("displayName") or user.get("userPrincipalName") or "Somebody"
    m = message(ctx.cfg.base_url, tenant, w, name, left_behind.summary(user, Stored(snap, ctx.now), ctx.now))
    look, inline = delivery.email_brand(conn)
    # The subject is kept in the email history, which people who can't open the client's People read.
    title = f"Check: somebody who left {mail_name(tenant['name'])} can still sign in"
    html = delivery.render(ctx.app, "emails/leaver.html", subject=title, message=m, yours=who is not None, **look)
    text = "\n".join([m.title, "", m.text, *(f"\n{k}: {mail_detail(v)}" for k, v in m.facts), "", m.link])
    email = mailer.Email(to=to, subject=title, html=html, inline=inline, text=text)
    key = f"leaver:{w.id}:{w.user_id}:{w.last_day.isoformat()}"
    return delivery.send_team(conn, ctx.vault, email, key, tenant["id"], left=left) is None
