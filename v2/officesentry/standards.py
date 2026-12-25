"""Our own standards: the checks an MSP promises to keep passing, one list for each service level.

Schema in ``migrations/0100_standards.sql``. A standard is a name and a set of checks, given to client groups. A group
has one standard at most; a client in several groups is held to every check in any of theirs, so nothing that was
promised is dropped. This module keeps the promise. ``reports/our_standard.py`` says who meets it, from the checks'
results and the risks accepted on the findings, and nothing about a client is stored for it. A check can be one of our
own (``own_checks.py``), kept here as "own:<id>". Deleting that check takes it out of every standard.

Changing one is for whoever manages client groups (``web/access.manages_groups``), since it's about every client.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass

from . import client_settings, own_checks
from .checks import RULES
from .db import utcnow
from .text import plural

NAME_MAX = 60
STARTER_NAME = "Our standard"
# Where to start: what most would promise any client, whichever licences it has. Devices are left out, since they need
# Intune, and so is all that needs Entra ID P2.
STARTER = (
    "mfa_enforced",
    "legacy_auth_blocked",
    "admin_mfa",
    "global_admin_count",
    "guest_admins",
    "external_forwarding",
    "auto_forward_policy",
    "suspicious_inbox_rules",
    "shared_mailbox_signin",
    "audit_log",
    "mailbox_auditing",
    "malware_file_filter",
    "user_consent",
    "spf_record",
    "dkim_enabled",
    "dmarc_policy",
)
TITLES = {r.key: r.title for r in RULES}


@dataclass(frozen=True)
class Standard:
    id: int
    name: str
    checks: frozenset[str]  # only those this release has
    groups: tuple[tuple[int, str], ...]  # (id, name), by name
    in_reviews: bool  # each client's result is in its monthly review, unless the client's own choice differs
    updated_by: str
    updated_at: str


def every(conn) -> list[Standard]:
    """Every standard, by name."""
    checks: dict[int, set[str]] = {}
    known = titles(conn)
    for standard_id, key in conn.execute("SELECT standard_id, rule_key FROM standard_checks"):
        if key in known:
            checks.setdefault(standard_id, set()).add(key)
    groups: dict[int, list[tuple[int, str]]] = {}
    for r in conn.execute(
        "SELECT s.standard_id, g.id, g.name FROM standard_groups s JOIN tenant_groups g ON g.id = s.group_id"
        " ORDER BY g.name COLLATE NOCASE"
    ):
        groups.setdefault(r["standard_id"], []).append((r["id"], r["name"]))
    return [
        Standard(
            r["id"],
            r["name"],
            frozenset(checks.get(r["id"], ())),
            tuple(groups.get(r["id"], ())),
            bool(r["in_reviews"]),
            r["updated_by"] or "",
            r["updated_at"],
        )
        for r in conn.execute("SELECT * FROM standards ORDER BY name COLLATE NOCASE")
    ]


def titles(conn) -> dict[str, str]:
    """Every check a standard can hold, by key: the built-in ones, then our own."""
    return TITLES | {c.key: c.title for c in own_checks.every(conn)}


def get(conn, standard_id: int) -> Standard | None:
    return next((s for s in every(conn) if s.id == standard_id), None)


def any_kept(conn) -> bool:
    return conn.execute("SELECT 1 FROM standards LIMIT 1").fetchone() is not None


def of_clients(conn, tenant_ids: Collection[int]) -> dict[int, list[Standard]]:
    """The standards each of these clients is held to, by name. One held to none isn't in it."""
    known = {s.id: s for s in every(conn)}
    out: dict[int, set[int]] = {}
    for tenant_id, standard_id in conn.execute(
        "SELECT m.tenant_id, s.standard_id FROM tenant_group_members m"
        " JOIN standard_groups s ON s.group_id = m.group_id"
    ):
        out.setdefault(tenant_id, set()).add(standard_id)
    return {t: [s for i, s in known.items() if i in out[t]] for t in tenant_ids if t in out}


def in_review(conn, tenant_id: int) -> list[Standard]:
    """The standards this client's monthly review shows its result for: those switched on for it, unless the client's
    own choice says all of them or none. Off until somebody chooses it."""
    held_to = of_clients(conn, [tenant_id]).get(tenant_id, [])
    key = client_settings.STANDARD_KEY
    own = client_settings.own(conn, tenant_id, (key,)).get(key) if held_to else None
    if own:
        return held_to if own == "on" else []
    return [s for s in held_to if s.in_reviews]


def show_in_review(conn, tenant_id: int, show: bool, user: str) -> bool:
    """Show this client's result in its monthly review, or don't. Returns whether that changed anything. Call it in a
    transaction."""
    if show == bool(in_review(conn, tenant_id)):
        return False
    client_settings.clear(conn, tenant_id, client_settings.STANDARD_KEY)  # follow the standard where it says the same
    if show != bool(in_review(conn, tenant_id)):
        client_settings.save(conn, tenant_id, client_settings.STANDARD_KEY, "on" if show else "off", user)
    return True


def promised(held_to: Iterable[Standard]) -> list[str]:
    """Every check in any of these standards, in the checks' own order, and our own after them."""
    return in_order(frozenset().union(*(s.checks for s in held_to)))


def in_order(keys: Collection[str]) -> list[str]:
    ours = sorted((k for k in keys if own_checks.id_of(k) is not None), key=own_checks.id_of)
    return [r.key for r in RULES if r.key in keys] + ours


def clean(conn, name: str, checks: Iterable[str], standard_id: int | None = None) -> tuple[str, set[str], str]:
    """The name and checks as they'd be kept, and what's wrong with them in plain words, or ""."""
    name = " ".join(name.split())[:NAME_MAX]
    keys = set(checks) & titles(conn).keys()
    if not name:
        return name, keys, "Give the standard a name."
    if not keys:
        return name, keys, "Tick at least one check."
    taken = conn.execute("SELECT 1 FROM standards WHERE name = ? AND id IS NOT ?", (name, standard_id)).fetchone()
    return name, keys, f"There's already a standard called “{name}”." if taken else ""


def save(
    conn,
    standard_id: int | None,
    name: str,
    checks: Collection[str],
    groups: Collection[int],
    user: str,
    in_reviews: bool = False,
) -> tuple[int, str]:
    """Keep a standard, new or changed, for exactly these groups: one that had another standard moves to this one.
    ``in_reviews`` puts each client's result in its monthly review. Call it in a transaction. Returns its id, and what
    changed for the activity log ("" when nothing did)."""
    before = get(conn, standard_id) if standard_id is not None else None
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM tenant_groups")}
    others = {g: s.name for s in every(conn) if s.id != standard_id for g, _ in s.groups}
    groups = set(groups) & names.keys()
    said, called = [], titles(conn)
    if before is not None and before.name != name:
        said.append(f"was {before.name}")
    was = before.checks if before else frozenset()
    for what, keys in (("added", set(checks) - was), ("taken out", was - set(checks))):
        if keys:
            said.append(f"{what} {plural(len(keys), 'check')}: {'; '.join(called[k] for k in in_order(keys))}")
    held = {g for g, _ in before.groups} if before else set()
    if new := groups - held:
        moved = {g: f" (had {others[g]})" for g in new if g in others}
        said.append(f"now for {', '.join(sorted(names[g] + moved.get(g, '') for g in new))}")
    if gone := held - groups:
        said.append(f"no longer for {', '.join(sorted(names[g] for g in gone))}")
    if in_reviews != bool(before and before.in_reviews):
        said.append("now in the monthly review" if in_reviews else "no longer in the monthly review")
    if before is not None and not said:
        return before.id, ""
    now = utcnow()
    if before is None:
        standard_id = conn.execute(
            "INSERT INTO standards (name, in_reviews, created_by, created_at, updated_by, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (name, in_reviews, user, now, user, now),
        ).lastrowid
    else:
        conn.execute(
            "UPDATE standards SET name = ?, in_reviews = ?, updated_by = ?, updated_at = ? WHERE id = ?",
            (name, in_reviews, user, now, before.id),
        )
        conn.execute("DELETE FROM standard_checks WHERE standard_id = ?", (before.id,))
        conn.execute("DELETE FROM standard_groups WHERE standard_id = ?", (before.id,))
    conn.executemany(
        "INSERT INTO standard_checks (standard_id, rule_key) VALUES (?, ?)", [(standard_id, k) for k in sorted(checks)]
    )
    conn.executemany(
        "INSERT INTO standard_groups (group_id, standard_id) VALUES (?, ?)"
        " ON CONFLICT(group_id) DO UPDATE SET standard_id = excluded.standard_id",
        [(g, standard_id) for g in sorted(groups)],
    )
    return standard_id, f"{name}: {'. '.join(said)}"


def remove(conn, standard_id: int) -> None:
    """Remove a standard. Its groups, clients and findings stay."""
    conn.execute("DELETE FROM standards WHERE id = ?", (standard_id,))
