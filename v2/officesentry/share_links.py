"""Links for auditors and insurers (``share_links``, migration 0061): one evidence pack, no account needed.

A link opens one client's pack for one scheme as it was when somebody on the team shared it, with its downloads,
and nothing else. ``web/share.py`` has the pages; this keeps the rows.

* The secret is ``os_link_`` and 43 random URL-safe characters (256 bits, ``secret_tokens.py``). Only its SHA-256
  digest is stored, with its last four characters to tell links apart; the link is shown once, when it's made.
* A link lasts ``DAYS`` (30 at most) and can't be extended: make a new one. Revoking stops it at once. Ended links
  are deleted ``KEEP_DAYS`` later by the daily retention pass (``prune``); their files stay in the report history.
* The page is frozen in the row and the downloads are files in the client's report history (``issued.archive``), so
  what the auditor sees never changes and the MSP keeps a copy of exactly what was shared.
* The feature is off until an admin turns it on (``SETTING``); while it's off no link works. One client can be left out
  (``client_settings.SHARE_KEY``), and then none of its links does.
* An address that opens ``REFUSALS_ALLOWED`` links that don't work within ``REFUSAL_WINDOW`` gets a 429 for any more
  of them for the rest of the window (``refused_for``). A link that works still opens there: the secret can't be
  guessed, so this only keeps the noise down.

``find`` answers for the link and its client. Whether the person who made it still has access to the client is asked
on every open too, by ``web/share.py``, with the same checks as their own pages.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from . import client_settings, issued, secret_tokens
from .db import audit, iso, transaction, try_write
from .times import parse_iso

KIND = "link"  # secret_tokens kind: os_link_...
SETTING = "share_links.enabled"
TRIGGER = "share"  # issued_reports.trigger of a shared pack's files
ISSUED_KIND = "evidence:"  # ...and their kind, before the scheme's key
DAYS = (7, 14, 30)
DEFAULT_DAYS = 14
MAX_DAYS = 30
MAX_ACTIVE = 20  # a client's links that are neither expired nor revoked
NAME_MAX = 80
KEEP_DAYS = 30  # an ended link is listed this long, then deleted
REFUSAL_WINDOW = timedelta(minutes=15)
REFUSALS_ALLOWED = 20
USE_WINDOW = timedelta(hours=1)  # one activity log row per link, address and hour

# Everything but the page, which only the link itself needs.
COLUMNS = (
    "id, tenant_id, scheme, title, name, hint, created_by_id, created_by, created_at, expires_at, opens,"
    " last_opened_at, last_address, revoked_at, revoked_by"
)


class ShareError(ValueError):
    """Why a link couldn't be made, in words for the page."""


# -- The switch ---------------------------------------------------------------------------------------------


def enabled(conn) -> bool:
    """Whether an admin turned links for auditors on (Settings, Auditor links). Off by default."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTING,)).fetchone()
    return bool(row) and row[0] == "1"


def left_out(conn, tenant_id: int) -> bool:
    """Whether this client's evidence is never shared by a link, whatever holds for the rest."""
    key = client_settings.SHARE_KEY
    return client_settings.given(conn, tenant_id, (key,)).get(key) == client_settings.OUT


def allowed(conn, tenant_id: int) -> bool:
    """Whether links for this client can be made and opened now."""
    return enabled(conn) and not left_out(conn, tenant_id)


def switch(conn, on: bool, actor: str) -> bool:
    """Turn links on or off for everyone. Returns whether anything changed."""
    if on == enabled(conn):
        return False
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTING, "1" if on else "0"),
    )
    audit(conn, actor, "share_links_turned_on" if on else "share_links_turned_off")
    return True


# -- Links --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Link:
    id: int
    tenant_id: int
    scheme: str
    title: str
    name: str
    hint: str
    created_by_id: int | None
    created_by: str
    created_at: str
    expires_at: str
    opens: int
    last_opened_at: str | None
    last_address: str | None
    revoked_at: str | None
    revoked_by: str | None

    def state(self, now: datetime | None = None) -> str:
        """The link's state now: active, expired or revoked."""
        if self.revoked_at is not None:
            return "revoked"
        if parse_iso(self.expires_at) <= (now or datetime.now(UTC)):
            return "expired"
        return "active"

    @property
    def active(self) -> bool:
        return self.state() == "active"


def _link(row) -> Link:
    return Link(**{f: row[f] for f in Link.__dataclass_fields__})


def for_tenant(conn, tenant_id: int) -> list[Link]:
    """A client's links, newest first: the active ones, then ended ones still kept."""
    rows = conn.execute(f"SELECT {COLUMNS} FROM share_links WHERE tenant_id = ? ORDER BY id DESC", (tenant_id,))
    return sorted((_link(r) for r in rows.fetchall()), key=lambda link: not link.active)


def everyone(conn) -> list[Link]:
    """Every link there is (for an admin), active ones first, then newest first."""
    rows = conn.execute(f"SELECT {COLUMNS} FROM share_links ORDER BY id DESC").fetchall()
    return sorted((_link(r) for r in rows), key=lambda link: not link.active)


def get(conn, tenant_id: int, link_id: int) -> Link | None:
    """One link, only if it belongs to ``tenant_id``."""
    row = conn.execute(
        f"SELECT {COLUMNS} FROM share_links WHERE id = ? AND tenant_id = ?", (link_id, tenant_id)
    ).fetchone()
    return _link(row) if row else None


def check(conn, tenant_id: int, name: str | None, days: int | None, now: datetime | None = None) -> tuple[str, str]:
    """The name to show and when the link ends, for what somebody typed, before the pack is built. Raises
    ``ShareError`` with words for the page."""
    now = now or datetime.now(UTC)
    # Control characters and ones that turn text around are left out: the name is shown to a stranger.
    name = " ".join("".join(ch if ch.isprintable() else " " for ch in name or "").split())
    if not name or len(name) > NAME_MAX:
        raise ShareError(f"Say who the link is for, in up to {NAME_MAX} characters. The page shows it.")
    if days not in DAYS or days > MAX_DAYS:
        raise ShareError(f"Pick how long the link works: {MAX_DAYS} days at most.")
    active = sum(link.state(now) == "active" for link in for_tenant(conn, tenant_id))
    if active >= MAX_ACTIVE:
        raise ShareError(f"This client has {MAX_ACTIVE} links already. Revoke one that's no longer needed first.")
    return name, iso(now + timedelta(days=days))


def create(
    conn,
    user,
    tenant_id: int,
    scheme: str,
    title: str,
    name: str,
    expires_at: str,
    page: str,
    files: dict[str, issued.IssuedFile],
    now: datetime | None = None,
) -> tuple[Link, str]:
    """Store the frozen pack (``files`` by extension, in the client's report history too) and a link to it, for a
    name and end ``check`` accepted. Returns the link with its secret, which is never stored and can't be shown
    again."""
    now = now or datetime.now(UTC)
    if parse_iso(expires_at) > now + timedelta(days=MAX_DAYS):
        raise ShareError(f"A link works for {MAX_DAYS} days at most.")
    secret = secret_tokens.issue(KIND)
    with transaction(conn):
        ids = issued.archive(
            conn,
            tenant_id,
            list(files.values()),
            period=None,
            trigger=TRIGGER,
            user=user["username"],
            to=(name,),
            now=iso(now),
        )
        link_id = conn.execute(
            "INSERT INTO share_links (tenant_id, scheme, title, name, token_hash, hint, page, created_by_id,"
            " created_by, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tenant_id,
                scheme,
                title,
                name,
                secret.digest,
                secret.hint,
                page,
                user["id"],
                user["username"],
                iso(now),
                expires_at,
            ),
        ).lastrowid
        conn.executemany(
            "INSERT INTO share_link_files (link_id, ext, issued_id) VALUES (?, ?, ?)",
            [(link_id, ext, issued_id) for ext, issued_id in zip(files, ids, strict=True)],
        )
        detail = f"link #{link_id} to {scheme} for {name}, until {expires_at[:10]}"
        audit(conn, user["username"], "share_link_created", tenant_id, detail)
    return get(conn, tenant_id, link_id), secret.secret


def revoke(conn, tenant_id: int, link_id: int, actor: str, now: datetime | None = None) -> Link | None:
    """Stop one of a client's links at once. Returns it, or None if it had no such link still working."""
    link = get(conn, tenant_id, link_id)
    if link is None or link.state(now) != "active":
        return None
    conn.execute(
        "UPDATE share_links SET revoked_at = ?, revoked_by = ? WHERE id = ? AND revoked_at IS NULL",
        (iso(now or datetime.now(UTC)), actor, link_id),
    )
    audit(conn, actor, "share_link_revoked", tenant_id, f"link #{link_id} to {link.scheme} for {link.name}")
    return get(conn, tenant_id, link_id)


def revoke_every(conn, actor: str, *, made_by: int | None = None, tenant_id: int | None = None) -> int:
    """Stop every working link at once, or only one person's or one client's: when an account, a client or the server
    may have been broken into. Returns how many."""
    where, values = "revoked_at IS NULL AND expires_at > ?", [iso(datetime.now(UTC))]
    for column, value in (("created_by_id", made_by), ("tenant_id", tenant_id)):
        if value is not None:
            where, values = f"{where} AND {column} = ?", [*values, value]
    rows = conn.execute(f"SELECT id, tenant_id FROM share_links WHERE {where}", values).fetchall()
    return sum(revoke(conn, r["tenant_id"], r["id"], actor) is not None for r in rows)


def find(conn, raw: str | None, now: datetime | None = None) -> Link | None:
    """The link this secret opens now, or None: a link's shape, a stored digest, not revoked or expired, and a
    client that's still here and not archived."""
    if secret_tokens.kind_of(raw) != KIND:
        return None
    row = conn.execute(
        f"SELECT {COLUMNS} FROM share_links WHERE token_hash = ?"
        " AND tenant_id IN (SELECT id FROM tenants WHERE archived_at IS NULL)",
        (secret_tokens.digest(raw),),
    ).fetchone()
    link = _link(row) if row else None
    return link if link is not None and link.state(now) == "active" else None


def page(conn, link: Link) -> str:
    return conn.execute("SELECT page FROM share_links WHERE id = ?", (link.id,)).fetchone()[0]


def file(conn, link: Link, ext: str):
    """One of the link's downloads as it was shared (an ``issued_reports`` row), or None."""
    row = conn.execute(
        "SELECT issued_id FROM share_link_files WHERE link_id = ? AND ext = ?", (link.id, ext)
    ).fetchone()
    return issued.get(conn, link.tenant_id, row["issued_id"]) if row else None


# -- Opens, and addresses that keep opening links that don't work -------------------------------------------


def count_open(conn, link: Link, address: str, what: str, now: datetime | None = None) -> None:
    """Count an open on the link and in the activity log: one ``share_link_opened`` row per link, address and hour,
    saying how many and the latest (``what``: the page or a file's extension). Best effort: a page never waits for
    the write lock for it. On a full disk the link doesn't open."""
    now = now or datetime.now(UTC)
    try_write(
        conn,
        "UPDATE share_links SET opens = opens + 1, last_opened_at = ?, last_address = ? WHERE id = ?",
        (iso(now), address, link.id),
        must_fit=True,
    )
    tag = f" of link #{link.id} ("
    row = conn.execute(
        "SELECT id, detail FROM audit_log WHERE action = 'share_link_opened' AND tenant_id = ? AND ip = ? AND ts >= ?"
        " AND instr(detail, ?) > 0 ORDER BY id DESC LIMIT 1",
        (link.tenant_id, address, iso(now - USE_WINDOW), tag),
    ).fetchone()
    count = int((row["detail"] or "0").split(" ", 1)[0] or 0) + 1 if row else 1
    detail = f"{count} open{'' if count == 1 else 's'}{tag}{link.name}), last {what}"
    if row:
        try_write(conn, "UPDATE audit_log SET detail = ? WHERE id = ?", (detail, row["id"]), must_fit=True)
    else:
        try_write(
            conn,
            "INSERT INTO audit_log (ts, username, action, tenant_id, detail, ip)"
            " VALUES (?, NULL, 'share_link_opened', ?, ?, ?)",
            (iso(now), link.tenant_id, detail, address),
            must_fit=True,
        )


def refused_for(conn, address: str, now: datetime | None = None) -> int | None:
    """Seconds until this address may try another link that doesn't work, or None when it may now."""
    now = now or datetime.now(UTC)
    rows = conn.execute(
        "SELECT ts FROM share_refusals WHERE ip = ? AND ts >= ? ORDER BY ts DESC LIMIT ?",
        (address, iso(now - REFUSAL_WINDOW), REFUSALS_ALLOWED),
    ).fetchall()
    if len(rows) < REFUSALS_ALLOWED:
        return None
    # The oldest of the last REFUSALS_ALLOWED has to leave the window first.
    return max(1, int((parse_iso(rows[-1]["ts"]) + REFUSAL_WINDOW - now).total_seconds()) + 1)


def note_refusal(conn, address: str, now: datetime | None = None) -> None:
    """Count a link that didn't work from this address, and forget ones older than the window. Best effort."""
    now = now or datetime.now(UTC)
    if try_write(conn, "INSERT INTO share_refusals (ip, ts) VALUES (?, ?)", (address, iso(now))):
        try_write(conn, "DELETE FROM share_refusals WHERE ts < ?", (iso(now - REFUSAL_WINDOW),))


def prune(conn, now: datetime | None = None) -> int:
    """Delete links that expired or were revoked more than ``KEEP_DAYS`` ago, and old refusals (the daily
    retention pass)."""
    now = now or datetime.now(UTC)
    conn.execute("DELETE FROM share_refusals WHERE ts < ?", (iso(now - REFUSAL_WINDOW),))
    cutoff = iso(now - timedelta(days=KEEP_DAYS))
    return conn.execute("DELETE FROM share_links WHERE expires_at < ? OR revoked_at < ?", (cutoff, cutoff)).rowcount
