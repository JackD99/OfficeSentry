"""What a data source holds now, when a read by day (``daytime.py``) found it changed since the night.

A picture isn't a run. There's at most one for each client and data source (``day_pictures``, migration 0093), replaced
whenever a later read finds something else, and it counts only while the run it came after (``base_run_id``) is still
the source's newest: the next night, or a refresh, takes over by itself. ``TenantSnapshot`` lays the pictures over the
latest runs, so every page, check and export of the data as it stands reads the same thing, while the daily history,
trends and What changed's starting points, which read runs, only ever see the nightly ones.

A picture is always whole. A read that failed or was cut short makes none (``daytime.py``).
"""

from __future__ import annotations

import json
import zlib
from collections.abc import Iterable
from datetime import datetime
from functools import cached_property

from .times import ISO

EDITED = ""  # a picture's ``read_at`` while all it has over the night's is edits that aren't news


class Picture:
    def __init__(self, collector: str, read_at: str, packed: bytes, metrics: dict[str, float]):
        # ``read_at`` is when the last change that's news was read, or EDITED.
        self.collector, self.read_at, self.metrics = collector, read_at, metrics
        self._packed = packed

    @cached_property
    def objects(self) -> dict[str, list[dict]]:
        """By kind, each object with ``_kind`` and ``_id`` as ``store.run_objects`` gives it. Unpacked when it's first
        asked for: a large client's sign-ins take a while, and most pages don't read them."""
        kinds = json.loads(zlib.decompress(self._packed))
        return {k: [dict(data, _kind=k, _id=i) for i, data in rows] for k, rows in kinds.items()}


def save(
    conn,
    tenant_id: int,
    collector: str,
    base_run_id: int,
    read_at: datetime,
    objects: dict,
    metrics: dict,
    news: bool = True,
) -> None:
    """Keep ``objects`` ({kind: {object id: data}}) and ``metrics`` as what the source holds now. Without ``news``
    (``daytime.Source.ignores``) the stored rows made from the picture before stay good: ``stamp`` doesn't move."""
    at = read_at.strftime(ISO)
    if not news:
        row = conn.execute(
            "SELECT read_at FROM day_pictures WHERE tenant_id = ? AND collector = ? AND base_run_id = ?",
            (tenant_id, collector, base_run_id),
        ).fetchone()
        at = row["read_at"] if row else EDITED
    packed = zlib.compress(json.dumps({k: sorted(rows.items()) for k, rows in objects.items()}).encode())
    conn.execute(
        "INSERT INTO day_pictures (tenant_id, collector, base_run_id, read_at, objects, metrics)"
        " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (tenant_id, collector) DO UPDATE SET"
        " base_run_id = excluded.base_run_id, read_at = excluded.read_at, objects = excluded.objects,"
        " metrics = excluded.metrics",
        (tenant_id, collector, base_run_id, at, packed, json.dumps(metrics)),
    )


def leave_out(conn, tenant_id: int, kinds: Iterable[str]) -> None:
    """Take ``kinds`` out of the client's pictures. The rest of each stays: the next read by day only asks for what
    changed since the last one, so what this one found wouldn't be read again until the night."""
    for r in conn.execute("SELECT collector, objects FROM day_pictures WHERE tenant_id = ?", (tenant_id,)).fetchall():
        objects = json.loads(zlib.decompress(r["objects"]))
        rest = {k: rows for k, rows in objects.items() if k not in kinds}
        if len(rest) < len(objects):
            conn.execute(
                "UPDATE day_pictures SET objects = ? WHERE tenant_id = ? AND collector = ?",
                (zlib.compress(json.dumps(rest).encode()), tenant_id, r["collector"]),
            )


def forget(conn, tenant_id: int, collector: str, but: int) -> None:
    """A newer run than the one a picture came after has taken over (``but``): don't keep what it held."""
    conn.execute(
        "DELETE FROM day_pictures WHERE tenant_id = ? AND collector = ? AND base_run_id <> ?",
        (tenant_id, collector, but),
    )


def of(conn, tenant_id: int, runs: dict) -> dict[str, Picture]:
    """The pictures that count, by data source. ``runs`` holds each source's newest successful run."""
    out = {}
    for r in conn.execute("SELECT * FROM day_pictures WHERE tenant_id = ?", (tenant_id,)):
        run = runs.get(r["collector"])
        if run is None or run["id"] != r["base_run_id"]:
            continue
        out[r["collector"]] = Picture(r["collector"], r["read_at"], r["objects"], json.loads(r["metrics"]))
    return out


def over(conn, tenant_id: int, runs: dict) -> set[str]:
    """The data sources with a picture that counts, without reading what's in it."""
    rows = conn.execute("SELECT collector, base_run_id FROM day_pictures WHERE tenant_id = ?", (tenant_id,))
    return {r["collector"] for r in rows if (run := runs.get(r["collector"])) and run["id"] == r["base_run_id"]}


def reads(conn, tenant_id: int, runs: dict) -> dict[str, str]:
    """When each source read by day was last read completely, for those read since their newest run."""
    rows = conn.execute(
        "SELECT collector, base_run_id, read_at FROM day_reads WHERE tenant_id = ? AND read_at IS NOT NULL",
        (tenant_id,),
    )
    return {
        r["collector"]: r["read_at"]
        for r in rows
        if r["collector"] in runs and runs[r["collector"]]["id"] == r["base_run_id"]
    }


def stamp(conn, tenant_id: int) -> str | None:
    """What a stored row's fingerprint needs of them (``reports/precomputed.py``): it moves with every new picture
    that's news. An old one that no longer counts does no harm, since the run that took over is in the fingerprint as
    well."""
    row = conn.execute(
        "SELECT GROUP_CONCAT(collector || ' ' || base_run_id || ' ' || read_at) FROM"
        " (SELECT * FROM day_pictures WHERE tenant_id = ? AND read_at <> ? ORDER BY collector)",
        (tenant_id, EDITED),
    ).fetchone()
    return row[0]
