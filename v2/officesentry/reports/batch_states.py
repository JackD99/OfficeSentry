"""Why a report built on a permission batch has nothing to show, in words, from the state its collector stored
(``collectors/batch_reads.py``)."""

from __future__ import annotations

from ..permission_batch import waiting_text
from ..snapshot import TenantSnapshot


def status(snap: TenantSnapshot, collector: str, kind: str) -> dict | None:
    """The status a collector stored: None when it has never run."""
    rows = snap.objects(collector, kind)
    if rows is None:
        return None
    return rows[0] if rows and isinstance(rows[0], dict) else {}


def why_not(
    snap: TenantSnapshot, found: dict | None, *, title: str, permission: str, licence: str, unavailable: str = ""
) -> str | None:
    """The sentence to show instead of the report, or None when its data was read. ``title`` is the data source's
    name on the client page and ``licence`` the sentence for a tenant whose licences don't include it."""
    if found is None:
        return f'{title} haven\'t been collected yet. Refresh "{title}" on the client page.'
    state = found.get("state")
    if state == "read":
        return None
    if state == "waiting":
        return waiting_text(snap.tenant["name"], [permission])
    if state == "unlicensed":
        return licence
    if state == "unavailable":
        return unavailable or f"Microsoft doesn't offer {title.lower()} for this tenant."
    return f"Office Sentry couldn't read this client's {title[:1].lower() + title[1:]}; see that collection's log."
