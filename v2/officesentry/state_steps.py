"""A data source's nights one after another, each with only what differs from the one before, from the state history
(``state_history.py``)."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from . import state_history, store


@dataclass
class Step:
    """One read of a data source, and what's different from the read before it."""

    run_id: int
    at: str
    partial: bool  # Microsoft didn't answer for some of it
    changed: dict[str, dict[str, object | None]]  # by kind: {object id: what was made of it, None once it's gone}


def steps(
    conn, tenant_id: int, collector: str, makes: dict[str, Callable[[str, dict], object]], since: str, until: str
) -> list[Step]:
    """A data source's reads from the last one by ``since`` (or the first there is) to ``until``, oldest first. The
    first has every object of the kinds in ``makes``, and each later one only what differs from the read before it.
    What's kept of an object is what its kind's ``make(object id, data)`` returns, from data without the fast-changing
    fields (``state_history.VOLATILE``). Each version is read once, so a year of nights costs about what changed in it.

    A read that was only partly answered is passed over for the one before it, as ``state_history.whole`` does."""
    status = {
        r["id"]: r["status"]
        for r in conn.execute(
            "SELECT id, status FROM runs WHERE tenant_id = ? AND collector = ?", (tenant_id, collector)
        )
    }
    runs: list[tuple[int, str, bool, bool]] = []
    full = ""  # when it was last read in full
    for run_id, at, is_recorded in state_history._runs(conn, tenant_id, collector):
        if at > until:
            break
        partial = status.get(run_id) == "partial"
        if not partial:
            full = at
        elif full and datetime.fromisoformat(at) - datetime.fromisoformat(full) <= state_history.WHOLE_WITHIN:
            continue
        if at <= since:
            runs.clear()
        runs.append((run_id, at, is_recorded, partial))
    if not runs:
        return []
    out = [Step(run_id, at, partial, {}) for run_id, at, _, partial in runs]
    recorded_ids = [run_id for run_id, _, is_recorded, _ in runs if is_recorded]
    series = state_history._series(conn, tenant_id, collector)
    for kind, make in makes.items():
        held = _versions_by_step(conn, series.get(kind), kind, make, recorded_ids, out)
        for step, (run_id, _, is_recorded, _) in zip(out, runs, strict=True):
            if is_recorded:
                continue
            now = {
                o["_id"]: make(
                    o["_id"], state_history.split(kind, {k: v for k, v in o.items() if k not in ("_kind", "_id")})[0]
                )
                for o in state_history._stored_objects(conn, run_id, kind)
            }
            step.changed[kind] = {i: now.get(i) for i in held.keys() | now.keys() if held.get(i) != now.get(i)}
            held = now
    return out


def _versions_by_step(conn, series_id: int | None, kind: str, make, run_ids: list[int], out: list[Step]) -> dict:
    """Fill in what changed of one kind at each recorded step, and return what the last of them held."""
    for step in out[: len(run_ids)]:
        step.changed[kind] = {}
    if series_id is None or not run_ids:
        return {}
    by_pack: dict[int, list] = {}
    for v in conn.execute(
        "SELECT object_id, from_run, to_run, pack_id FROM state_versions WHERE series_id = ?"
        " AND from_run <= ? AND (to_run IS NULL OR to_run > ?)",
        (series_id, run_ids[-1], run_ids[0]),
    ):
        by_pack.setdefault(v["pack_id"], []).append(v)
    versions: dict[str, list[tuple[int, int | None, object]]] = {}
    for pack_id, rows in by_pack.items():
        data = conn.execute("SELECT data FROM state_packs WHERE id = ?", (pack_id,)).fetchone()["data"]
        wanted = {v["object_id"] for v in rows}
        lines = [line for line in store.pack_lines(data) if state_history._line_id(line) in wanted]
        made = {object_id: make(object_id, d) for object_id, d in store.read_lines(lines)}
        for v in rows:
            versions.setdefault(v["object_id"], []).append((v["from_run"], v["to_run"], made[v["object_id"]]))
    held: dict[str, object] = {}
    for object_id, found in versions.items():
        found.sort(key=lambda f: f[0])
        before = None
        at = {0}  # the steps where it can differ: where a version starts, and where one ends
        for start, end, _ in found:
            at |= {bisect_left(run_ids, start), len(run_ids) if end is None else bisect_left(run_ids, end)}
        for n in sorted(at):
            if n == len(run_ids):
                continue
            run_id = run_ids[n]
            now = next((made for start, end, made in found if start <= run_id and (end is None or end > run_id)), None)
            if now != before:
                out[n].changed[kind][object_id] = now
            before = now
        if before is not None:
            held[object_id] = before
    return held
