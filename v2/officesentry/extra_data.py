"""The extra data kept only for clients who have been told about it.

What clients approve says what Office Sentry keeps (``docs/what-office-sentry-reads.md``). ``ITEMS`` go further than
that, though they need no new permission, so none of them is kept for a client until somebody ticks that the client has
been told (``web/extra_data.py``). It's one tick for each client, for the list as it stood: ``extra_data_told.items``
holds what was on it, so something added in a later release stays off until the client has been told about that too.

* A collector asks ``ctx.keeps_extra("<key>")`` once, before it reads. When the answer is no it doesn't ask Microsoft
  for that part, stores nothing about it, and gives no warning: nothing is wrong.
* A report calls ``why_not(snap, "<key>", "<collector>")``: what to say when the reading it shows was made without it,
  or None.
* Unticked, nothing more is kept from then on. What a nightly reading replaces goes with the next one, so nothing may
  carry the old rows forward.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass

from .auditlog import addon
from .db import audit, transaction, utcnow

PAGE = "Settings, Extra data"  # where it's switched on for a client


@dataclass(frozen=True)
class Item:
    key: str
    area: str  # what it's listed under
    words: str  # what the client is told is kept
    built: bool = False  # whether this release reads it: until then it's never shown, and never kept
    with_addon: bool = False  # only for a client with the audit log add-on, which it comes from


ITEMS = (
    Item(
        "blocked_entries",
        "Email",
        "Everything on your email block list, who added it and when it ends. Never the note beside it.",
        built=False,
    ),
    Item(
        "protected_people",
        "Email",
        "Which of your people are protected from being impersonated in email. People outside are only counted.",
        built=False,
    ),
    Item(
        "spoofed_senders",
        "Email",
        "Who sends email that looks like it's from you or a company you know, and whether it was let in.",
        built=False,
    ),
    Item(
        "priority_people",
        "Email",
        "Which of your people are marked as priority accounts in Microsoft 365.",
        built=False,
    ),
    Item(
        "alert_details",
        "Security",
        "What was behind a security alert, where Microsoft calls it harmful or an attacker used it: the file's "
        "fingerprint, the link's domain, the internet address or the app's name, and what Microsoft Defender did about "
        "it. Never the file's name or the email.",
        built=True,
    ),
    Item(
        "computer_apps",
        "Devices",
        "Which apps are on each computer the company owns, with its memory and Windows edition. Never personal "
        "devices or phones.",
        built=False,
    ),
    Item(
        "phone_work_apps",
        "Devices",
        "Which work apps people use on their phones, the kind of phone and when each app last checked in. Never the "
        "phone's name or what's in the app.",
        built=False,
    ),
    Item(
        "site_changers",
        "Files",
        "Who last changed the files on each SharePoint site, and how many.",
        built=False,
    ),
    Item(
        "secret_names",
        "Files",
        "Files whose names look like passwords or keys: the name, where it is and who last changed it.",
        built=False,
    ),
    Item(
        "notable_files",
        "Files",
        "The largest programs, archives, backups and databases, and files with very long paths: the name, where it is "
        "and who last changed it.",
        built=False,
    ),
    Item(
        "admin_records",
        "Admin changes",
        "Changes to your SharePoint sites, lists and labels, your mailboxes and distribution lists, and your email "
        "protection and Exchange settings: what was changed, when and by whom.",
        built=False,
        with_addon=True,
    ),
    Item(
        "intune_log",
        "Admin changes",
        "Changes made in Intune, which manages your devices: what was changed, when and by whom. Kept for a year.",
        built=False,
    ),
    Item(
        "provisioning_log",
        "Admin changes",
        "Accounts that Microsoft Entra created, changed or removed in your other systems by itself. Kept for a year.",
        built=False,
    ),
    Item(
        "cloud_pc_log",
        "Admin changes",
        "Changes made to your Windows 365 Cloud PCs: what was changed, when and by whom. Kept for a year.",
        built=False,
    ),
)


class ExtraDataError(Exception):
    """Something asked for can't be done; the message says why, in words for people."""


def item(key: str) -> Item:
    return next(i for i in ITEMS if i.key == key)


def offered(conn, tenant_id: int) -> list[Item]:
    """What this release can keep for the client once they've been told."""
    built = [i for i in ITEMS if i.built]
    if any(i.with_addon for i in built) and not addon.shown(conn, tenant_id):
        built = [i for i in built if not i.with_addon]
    return built


# -- Whether the client has been told --------------------------------------------------------------------------


def _items(row) -> frozenset[str]:
    try:
        said = json.loads(row["items"])
    except ValueError:
        return frozenset()
    return frozenset(k for k in said if isinstance(k, str)) if isinstance(said, list) else frozenset()


def row_for(conn, tenant_id: int):
    """The tick that counts now, or None while it's off."""
    return conn.execute(
        "SELECT * FROM extra_data_told WHERE tenant_id = ? AND stopped_at IS NULL", (tenant_id,)
    ).fetchone()


def last_for(conn, tenant_id: int):
    """The latest tick, whether it still counts or not."""
    return conn.execute(
        "SELECT * FROM extra_data_told WHERE tenant_id = ? ORDER BY stopped_at IS NULL DESC, id DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()


def kept(conn, tenant_id: int) -> frozenset[str]:
    """The keys of what's kept for the client now."""
    row = row_for(conn, tenant_id)
    return _items(row) & {i.key for i in offered(conn, tenant_id)} if row is not None else frozenset()


def keeps(conn, tenant_id: int, key: str) -> bool:
    item(key)  # a key that isn't on the list is a mistake in the code, not a "no"
    return key in kept(conn, tenant_id)


def not_told(conn, tenant_id: int) -> list[Item]:
    """What the client hasn't been told about yet: all of it while it's off."""
    now = kept(conn, tenant_id)
    return [i for i in offered(conn, tenant_id) if i.key not in now]


def stamp(conn, tenant_id: int) -> list:
    """What changes when the answer does, for rows worked out ahead (``reports/precomputed.py``)."""
    row = conn.execute(
        "SELECT MAX(id), COUNT(stopped_at) FROM extra_data_told WHERE tenant_id = ?", (tenant_id,)
    ).fetchone()
    return list(row)


def told(conn, tenant_id: int, keys: Iterable[str], user: str) -> None:
    """``user`` says the client has been told about ``keys``, the list they were shown. Refused when something is kept
    now that wasn't on it: the client wouldn't have been told about that."""
    now = [i.key for i in offered(conn, tenant_id)]
    if not now:
        raise ExtraDataError("There's no extra data to keep for this client.")
    if not set(now) <= set(keys):
        raise ExtraDataError("The list has changed since you opened this page. Check it, and tell the client again.")
    with transaction(conn, immediate=True):
        if kept(conn, tenant_id) == set(now):
            return
        at = utcnow()
        _stop(conn, tenant_id, user, at)
        conn.execute(
            "INSERT INTO extra_data_told (tenant_id, items, told_at, told_by) VALUES (?, ?, ?, ?)",
            (tenant_id, json.dumps(now), at, user),
        )
        audit(conn, user, "extra_data_on", tenant_id, "the client has been told about: " + ", ".join(now))


def _stop(conn, tenant_id: int, user: str, at: str) -> bool:
    return bool(
        conn.execute(
            "UPDATE extra_data_told SET stopped_at = ?, stopped_by = ? WHERE tenant_id = ? AND stopped_at IS NULL",
            (at, user, tenant_id),
        ).rowcount
    )


def states(conn, tenant_ids: Iterable[int]) -> dict[int, tuple]:
    """For each client: the tick that counts now (or None), and what they haven't been told about yet."""
    return {i: (row_for(conn, i), not_told(conn, i)) for i in tenant_ids}


def stop(conn, tenant_id: int, user: str) -> bool:
    """Keep no more of it for the client from now on. Whether it was on."""
    with transaction(conn, immediate=True):
        if not _stop(conn, tenant_id, user, utcnow()):
            return False
        audit(conn, user, "extra_data_off", tenant_id)
    return True


# -- What a report says ----------------------------------------------------------------------------------------

OFF = f"Not kept for this client yet. It's kept once somebody ticks that the client has been told: {PAGE}."
NEXT = "Not collected yet. It comes with the next nightly collection."
THEN = "Not collected on that date: it wasn't kept for this client then."


def why_not(snap, key: str, collector: str) -> str | None:
    """Why the reading ``snap`` (a ``TenantSnapshot``) shows was made without ``key``, or None when it was made with it.
    None too where ``collector`` hasn't been read at all, which every report says for itself."""
    run = snap.runs.get(collector)
    if run is None:
        return None
    item(key)
    began = run["started_at"] or run["created_at"]
    for row in snap.conn.execute("SELECT * FROM extra_data_told WHERE tenant_id = ?", (snap.tenant["id"],)):
        if row["told_at"] <= began and (row["stopped_at"] is None or began < row["stopped_at"]) and key in _items(row):
            return None
    if snap.as_of:
        return THEN
    return NEXT if keeps(snap.conn, snap.tenant["id"], key) else OFF
