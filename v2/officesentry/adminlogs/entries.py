"""One admin change as it's kept, and the stores of them (``events.ADMIN_STORES``)."""

from __future__ import annotations

import json
import logging
import re
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .. import events

log = logging.getLogger(__name__)

PERSON, APP, MICROSOFT, NOT_KNOWN = "Person", "App", "Microsoft", "Not known"
WORKED, FAILED, SKIPPED = "worked", "failed", "skipped"
NAME_MOST = 200  # letters kept of a name
CHANGES_MOST = 60  # settings kept of one record
TARGETS_MOST = 20  # things one record was done to
_BREAKS = re.compile(r"[\x00-\x1f\x7f\s]+")
_SETTING = re.compile(r"[A-Za-z][\w .:/$\[\]-]{0,119}")
_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{1,79}")


@dataclass(frozen=True, slots=True)
class Change:
    """One setting that changed. ``kept`` is False where only its name is: its value was left with Microsoft."""

    name: str
    old: str = ""
    new: str = ""
    kept: bool = False


@dataclass(frozen=True, slots=True)
class Entry:
    id: str
    ts: int
    area: str  # what kind of thing it was done to, in Microsoft's words
    action: str  # what was done, in Microsoft's words
    result: str  # ``WORKED``, ``FAILED`` or ``SKIPPED``
    who: str
    target: str  # what it was done to
    by: str = NOT_KNOWN
    app: str = ""  # the system an account was for
    why: str = ""  # Microsoft's code for why it failed or was skipped
    others: tuple[str, ...] = ()  # what else it was done to
    changes: tuple[Change, ...] = ()

    @property
    def at(self) -> datetime:
        return datetime.fromtimestamp(self.ts, UTC)

    @property
    def targets(self) -> tuple[str, ...]:
        return tuple(t for t in (self.target, *self.others) if t)


# -- Cleaning ------------------------------------------------------------------------------------------------


def name(value) -> str:
    """The name of a person, an app or a thing, on one line and no longer than a name is."""
    return _BREAKS.sub(" ", value).strip()[:NAME_MOST] if isinstance(value, str) else ""


def setting(value) -> str:
    """What a setting is called, or "" for something that isn't a setting's name."""
    text = value.strip() if isinstance(value, str) else ""
    return text if _SETTING.fullmatch(text) else ""


def code(value) -> str:
    """One of Microsoft's codes, which are a word, or "" for a sentence: those have names and values in them."""
    text = value.strip() if isinstance(value, str) else ""
    return text if _CODE.fullmatch(text) else ""


def changed(names: Iterable[str], keep: Callable[[str], tuple[str, str] | None]) -> tuple[Change, ...]:
    """A ``Change`` for each setting name, with the values ``keep`` allows (old, new), or none when it answers None."""
    out: dict[str, Change] = {}
    for raw in names:
        said = setting(raw)
        if not said or said.lower() in out:
            continue
        values = keep(said)
        out[said.lower()] = Change(said) if values is None else Change(said, *values, kept=True)
        if len(out) == CHANGES_MOST:
            break
    return tuple(out.values())


# -- Storing -------------------------------------------------------------------------------------------------


def _packed(e: Entry) -> bytes:
    detail = {
        "by": e.by,
        "app": e.app,
        "why": e.why,
        "others": list(e.others),
        "changes": [[c.name, c.old, c.new] if c.kept else [c.name] for c in e.changes],
    }
    return zlib.compress(json.dumps({k: v for k, v in detail.items() if v}, separators=(",", ":")).encode(), 6)


def add(base: Path, store: str, key: int, found: Iterable[Entry]) -> events.Added:
    """Store what was found, once each."""
    items = [{"id": e.id, "at": events._iso(e.ts), "entry": e} for e in found]

    def put(db, label, at, item) -> int:
        e = item["entry"]
        named = (label(v) for v in (e.area, e.action, e.result, e.who, e.target))
        return events._insert(db, "entry", (*at, *named, _packed(e)))

    return events._write(base, store, key, items, "at", put)


def between(
    conn, tenant_id: int, store: str, start: datetime, end: datetime, keep: Callable[[str, str], bool] | None = None
) -> Iterator[Entry]:
    """A client's stored entries from ``start`` to ``end``, newest first. ``keep(area, action)`` picks them before the
    rest of each is unpacked."""
    if store not in events.ADMIN_STORES:
        raise ValueError(f"{store!r} isn't a store of admin changes")
    where = events._where(conn, tenant_id)
    if where is None:
        return
    base, key = where
    lo, hi = int(start.timestamp()), int(end.timestamp())
    for month in events._months(lo, hi):
        with events._open(events._path(base, store, month), store) as db:
            if db is None:
                continue
            names = events._names(db, key)
            for eid, ts, area, action, result, who, target, detail in db.execute(
                "SELECT id, ts, area, action, result, who, target, detail FROM entry"
                " WHERE tenant = ? AND ts BETWEEN ? AND ? ORDER BY ts DESC, id",
                (key, lo, hi),
            ):
                kind, did = names.get(area, ""), names.get(action, "")
                if keep is not None and not keep(kind, did):
                    continue
                try:
                    said = json.loads(zlib.decompress(detail))
                except (zlib.error, ValueError):
                    log.warning("Unreadable admin change in %s/%s", store, month)
                    said = {}
                yield Entry(
                    events._unpack_id(eid),
                    ts,
                    kind,
                    did,
                    names.get(result, ""),
                    names.get(who, ""),
                    names.get(target, ""),
                    said.get("by", NOT_KNOWN),
                    said.get("app", ""),
                    said.get("why", ""),
                    tuple(said.get("others", ())),
                    tuple(Change(c[0], *c[1:], kept=len(c) > 1) for c in said.get("changes", ())),
                )
