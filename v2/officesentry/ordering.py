"""Lists that hold the same things in another order.

Microsoft gives somebody's sign-in methods, a group's owners or a rule's words in one order one night and in another the
next. That isn't a change, so anything that compares two reads first puts the lists of one in the order of the other.
"""

from __future__ import annotations

import json


def _canonical(value):
    if isinstance(value, dict):
        return {k: _canonical(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted((_canonical(v) for v in value), key=_text)
    return value


def _text(value) -> str:
    return json.dumps(value, sort_keys=True, default=repr)


def _reordered(value: list, like: list) -> bool:
    """Whether two lists hold the same things. Numbers and pairs are left alone: they say something by their place."""
    return len(value) == len(like) and (
        all(isinstance(v, str) for v in (*value, *like)) or all(isinstance(v, dict) for v in (*value, *like))
    )


def in_order_of(value, like):
    """``value`` with each list that holds the same things as the one in ``like`` in that one's order. A list that
    really changed is left as it is, and so is ``value`` itself: what's returned may share parts of both."""
    if value == like:
        return value
    if isinstance(value, dict) and isinstance(like, dict):
        return {k: in_order_of(v, like[k]) if k in like else v for k, v in value.items()}
    if isinstance(value, list) and isinstance(like, list) and _reordered(value, like):
        if _text(_canonical(value)) == _text(_canonical(like)):
            return like
    return value


def rows_in_order_of(rows: list[dict], like: list[dict]) -> list[dict]:
    """``in_order_of`` for objects read on two days, matched by their id."""
    now = {r.get("_id"): r for r in like}
    return [in_order_of(r, now[i]) if (i := r.get("_id")) in now else r for r in rows]
