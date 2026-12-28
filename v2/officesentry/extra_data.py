"""The extra data kept only for clients who have been told about it.

What clients approve says what Office Sentry keeps (``docs/what-office-sentry-reads.md``). ``ITEMS`` go further than
that, though they need no new permission, so none of them is kept for a client until somebody ticks that the client has
been told (``web/extra_data.py``). It's one tick for each client, for the list as it stood: ``extra_data_told.items``
holds what was on it, so something added in a later release stays off until the client has been told about that too.

* A collector asks ``ctx.keeps_extra("<key>")`` once, before it reads. When the answer is no it doesn't ask Microsoft
  for that part, stores nothing about it, and gives no warning: nothing is wrong.
* A report calls ``why_not(snap, "<key>", "<collector>")``: what to say when the reading it shows was made without it,
  or None.
* Unticked, nothing more is kept from then on, and whoever unticks it can have what was kept deleted
  (``extra_data_delete.py``). So an item says where its data is, all of it: ``kinds``, which hold nothing else and are
  in ``retention.LATEST_ONLY`` or ``retention.SNAPSHOT_ONLY``, or ``logs``. ``RunContext.objects`` stores none of its
  ``kinds`` for a client who hasn't been told, whatever a collector does. Only the report library shows it: no check,
  figure or detail report may be made from it, since those are stored too.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass

from .db import audit, transaction, utcnow

PAGE = "Settings, Extra data"  # where it's switched on for a client

LATEST = "Only as it was at the latest nightly reading."
NIGHTLY = "Kept with each night's reading, for as long as those are."


@dataclass(frozen=True)
class Item:
    key: str
    area: str  # what it's listed under
    words: str  # what the client is told is kept
    built: bool = False  # whether this release reads it: until then it's never shown, and never kept
    with_addon: bool = False  # only for a client with the audit log add-on, which it comes from
    kinds: tuple[str, ...] = ()  # the kinds of object it's stored as, which hold nothing else
    logs: tuple[str, ...] = ()  # the stores of the activity history (``events.STORES``) that hold it and nothing else

    @property
    def said(self) -> str:
        """What the client reads: ``words``, and how long it's kept where they don't say."""
        from . import retention  # it imports the collectors, which import this module

        if self.kinds and set(self.kinds) <= retention.LATEST_ONLY:
            return f"{self.words} {LATEST}"
        return f"{self.words} {NIGHTLY}" if self.kinds else self.words


# The tick stores keys, not words. An item whose words come to cover more needs a new key, or everybody who was told the
# old words would count as told.
ITEMS = (
    Item(
        "blocked_entries",
        "Email",
        "Everything on your email block list, who added it and when it ends. Never the note beside it.",
        built=True,
        kinds=("blocked_entry", "mail_extras_status"),
    ),
    Item(
        "protected_people",
        "Email",
        "Which of your people are protected from being impersonated in email. People outside are only counted.",
        built=True,
        kinds=("protected_person", "mail_extras_status"),
    ),
    Item(
        "spoofed_senders",
        "Email",
        "Who sends email that looks like it's from you or a company you know, and whether it was let in.",
        built=True,
        kinds=("spoofed_sender", "mail_extras_status"),
    ),
    Item(
        "priority_people",
        "Email",
        "Which of your people are marked as priority accounts in Microsoft 365.",
        built=True,
        kinds=("priority_person", "mail_extras_status"),
    ),
    Item(
        "alert_details",
        "Security",
        "What was behind a security alert, where Microsoft calls it harmful or an attacker used it: the file's "
        "fingerprint, the link's domain, the internet address or the app's name, and what Microsoft Defender did about "
        "it. Never the file's name or the email.",
        built=True,
        kinds=("alert_item", "alert_item_status"),
    ),
    Item(
        "computer_apps",
        "Devices",
        "Which apps, in which version, are on each computer the company owns, with its memory and Windows edition. "
        "Never personal devices or phones.",
        built=True,
        kinds=("device_apps", "device_app_name"),
    ),
    Item(
        "phone_work_apps",
        "Devices",
        "Which work apps people use on their phones and in which version, the kind of phone and its system version, "
        "whether it's been jailbroken, and when each app was first used and last checked in. Never the phone's name or "
        "what's in the app.",
        built=True,
        kinds=("protected_app",),
    ),
    Item(
        "site_changers",
        "Files",
        "Who last changed the files on each SharePoint site, how many, and when.",
        built=True,
        kinds=("site_editors",),
    ),
    Item(
        "secret_names",
        "Files",
        "Files whose names look like passwords or keys: the name, where it is, and who last changed it and when.",
        built=True,
        kinds=("named_file", "named_file_total"),
    ),
    Item(
        "notable_files",
        "Files",
        "The largest programs, archives, backups and databases, and files with very long paths: the name, where it is, "
        "and who last changed it and when.",
        built=True,
        kinds=("noted_file", "noted_file_total"),
    ),
    Item(
        "admin_records",
        "Admin changes",
        "Changes to your SharePoint sites and lists, the labels on your files and sites, your mailboxes and "
        "distribution lists, and your email protection and Exchange settings: what was changed, when and by whom, and "
        "the people, files and senders it was about, including people outside your organisation. Only from now on, and "
        "kept as long as the rest of the audit log.",
        built=True,
        with_addon=True,
        logs=("adminrecords",),
    ),
    Item(
        "intune_log",
        "Admin changes",
        "Changes made in Intune, which manages your devices: what was changed, when and by whom. "
        "Read back a year the first time, and kept for a year.",
        built=True,
        logs=("intune",),
    ),
    Item(
        "provisioning_log",
        "Admin changes",
        "Accounts and groups that Microsoft Entra created, switched off or removed in your other systems by itself, "
        "and the ones it couldn't. Read back a month the first time, and kept for a year.",
        built=True,
        logs=("provisioning",),
    ),
    Item(
        "cloud_pc_log",
        "Admin changes",
        "Changes made to your Windows 365 Cloud PCs: what was changed, when and by whom. "
        "Read back a year the first time, and kept for a year.",
        built=True,
        logs=("cloudpcs",),
    ),
)


class ExtraDataError(Exception):
    """Something asked for can't be done; the message says why, in words for people."""


def item(key: str) -> Item:
    return next(i for i in ITEMS if i.key == key)


def offered(conn, tenant_id: int) -> list[Item]:
    """What this release can keep for the client once they've been told."""
    from .auditlog import addon  # reading its feed asks this module what's kept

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


def since(conn, tenant_id: int, key: str) -> str | None:
    """When the client was told about ``key``, without a break since. A later tick, for a longer list, isn't one. None
    while it isn't kept, for something that comes from before it could be asked for."""
    if not keeps(conn, tenant_id, key):
        return None
    rows = conn.execute(
        "SELECT * FROM extra_data_told WHERE tenant_id = ? ORDER BY stopped_at IS NULL DESC, id DESC", (tenant_id,)
    ).fetchall()
    first = rows[0]["told_at"]
    for row in rows[1:]:
        if row["stopped_at"] != first or row["forget_at"] or key not in _items(row):
            break
        first = row["told_at"]
    return first


def withheld(conn, tenant_id: int, kind: str) -> bool:
    """Whether a kind of object is extra data that isn't kept for the client."""
    whose = [i.key for i in ITEMS if kind in i.kinds]
    return bool(whose) and not kept(conn, tenant_id) & set(whose)


def not_told(conn, tenant_id: int) -> list[Item]:
    """What the client hasn't been told about yet: all of it while it's off."""
    now = kept(conn, tenant_id)
    return [i for i in offered(conn, tenant_id) if i.key not in now]


def stamp(conn, tenant_id: int) -> list:
    """What changes when the answer does, for rows worked out ahead (``reports/precomputed.py``)."""
    row = conn.execute(
        "SELECT MAX(id), COUNT(stopped_at), MAX(forget_at), MAX(forgotten_at) FROM extra_data_told WHERE tenant_id = ?",
        (tenant_id,),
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


def stop(conn, tenant_id: int, user: str, delete: bool = False) -> bool:
    """Keep no more of it for the client from now on. With ``delete``, what was kept is to go as well
    (``extra_data_delete.queue``). Whether anything was asked for that hadn't been already."""
    at = utcnow()
    with transaction(conn, immediate=True):
        was_on = _stop(conn, tenant_id, user, at)
        if not was_on and not (delete and row_for(conn, tenant_id) is None and held(conn, tenant_id)):
            return False
        if delete:
            conn.execute(
                "UPDATE extra_data_told SET forget_at = ?, forgotten_at = NULL WHERE tenant_id = ?", (at, tenant_id)
            )
        audit(conn, user, "extra_data_off", tenant_id, "and what was kept is deleted" if delete else "")
    return True


def held(conn, tenant_id: int) -> bool:
    """Whether the client was ever told, and nobody has asked for what was kept since to be deleted."""
    return bool(
        conn.execute("SELECT 1 FROM extra_data_told WHERE tenant_id = ? AND forget_at IS NULL", (tenant_id,)).fetchone()
    )


# -- What a report says ----------------------------------------------------------------------------------------

OFF = f"Not kept for this client yet. It's kept once somebody ticks that the client has been told: {PAGE}."
NEXT = "Not collected yet. It comes with the next nightly collection."
THEN = "Not collected on that date: it wasn't kept for this client then."
GONE = "Deleted. What was kept for this client until then was deleted when it was switched off."


def why_not(snap, key: str, collector: str) -> str | None:
    """Why the reading ``snap`` (a ``TenantSnapshot``) shows was made without ``key``, or None when it was made with it.
    None too where ``collector`` hasn't been read at all, which every report says for itself."""
    run = snap.runs.get(collector)
    if run is None:
        return None
    item(key)
    began = run["started_at"] or run["created_at"]
    gone = False
    for row in snap.conn.execute("SELECT * FROM extra_data_told WHERE tenant_id = ?", (snap.tenant["id"],)):
        if row["told_at"] <= began and (row["stopped_at"] is None or began < row["stopped_at"]) and key in _items(row):
            if row["forget_at"] is None:
                return None
            gone = True
    if snap.as_of:
        return GONE if gone else THEN
    return NEXT if keeps(snap.conn, snap.tenant["id"], key) else OFF
