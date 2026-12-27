"""Team default views: the view a detail report opens on when a link names none (Settings → Report defaults).

A default is a view's query (``views.View.query()``: filters, values left out, columns and their order, sort,
first rows, tables left out) kept as the settings row ``report_view:<report key>``. Someone with
``settings.manage`` sets it from a client's report under Views, and it holds for every client and everyone who
opens the report there.

* It applies only when a link names no view of its own (none of ``views.PARAMS``). Saved views and headline
  figures name their own; ``default=off`` (``OFF``) shows the report without it. While a default exists the
  page's own links carry ``default=off``, so taking its last filter off shows every row rather than the default
  again.
* The report's page follows it, and so do its PDF, XLSX and CSV, Every row (without its first-rows limit, which
  means nothing across clients) and the workbooks scheduled emails attach. Headline figures count every row
  whatever the view.
* A report and each one shown on its page (``registry.part_of``) have a default of their own, for their own tables:
  setting one from the page keeps each part of it under the report whose table it shapes, and the page puts together
  those of the reports its reader opens.
* Setting and removing one is audited (``report_default_set``, ``report_default_removed``).
"""

from __future__ import annotations

from dataclasses import dataclass

from ..db import audit
from . import registry, views

PREFIX = "report_view:"
OFF = "default"  # ?default=off: the report without its team default
MAX_QUERY = 4000


def _key(report_key: str) -> str:
    return f"{PREFIX}{report_key}"


def query(conn, report_key: str) -> str:
    """The team default's query for ``report_key``, or ""."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (_key(report_key),)).fetchone()
    return row["value"] if row and row["value"] else ""


def every(conn) -> dict[str, str]:
    """Every team default, by report key."""
    rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE ? ORDER BY key", (PREFIX + "%",)).fetchall()
    return {r["key"][len(PREFIX) :]: r["value"] for r in rows if r["value"]}


def _together(conn, report_key: str, parts) -> str:
    """The defaults of a report and of those of its parts that are on the page (``parts``, their keys), as one."""
    found = [q for q in (query(conn, key) for key in (report_key, *parts)) if q]
    return found[0] if len(found) == 1 else views.View.parse("&".join(found)).query()


def store(conn, report_key: str, raw: str, actor: str, parts=()) -> str:
    """Make the view in ``raw`` (a query string) the team default for ``report_key``, and for ``parts``: the keys of
    those on the page it was set from. Returns the cleaned query, or "" when ``raw`` names no view (nothing is stored
    then). A default is for every client on every day, so a filter on who matters or what changed isn't in it. It's for
    everyone who opens the report too, so neither is a column from another one, which some of them may not open."""
    view = views.View.parse(raw[:MAX_QUERY]).for_everyone()
    whose = view.split(lambda table: registry.owner_of(report_key, table))
    if not whose.keys() & {report_key, *parts}:
        return ""
    for key in (report_key, *parts):
        if key not in whose:
            remove(conn, key, actor)
            continue
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (_key(key), whose[key].query()),
        )
        audit(conn, actor, "report_default_set", detail=key)
    return view.query()


def remove(conn, report_key: str, actor: str) -> bool:
    gone = conn.execute("DELETE FROM settings WHERE key = ?", (_key(report_key),)).rowcount
    if gone:
        audit(conn, actor, "report_default_removed", detail=report_key)
    return bool(gone)


def names_a_view(args) -> bool:
    """Whether request args (a MultiDict or a dict) name a view of their own."""
    return any(name in views.PARAMS for name in args.keys())


@dataclass
class Chosen:
    view: views.View
    default: str  # the team default's query when one exists for the report, else ""

    @property
    def applied(self) -> bool:
        """Whether the view shown is the team default."""
        return bool(self.default) and self.view.query() == self.default


def chosen(conn, report_key: str, args, parts=()) -> Chosen:
    """The view a report shows for request ``args``: the one they name, else (unless ``default=off``) the team
    default, else none. ``parts`` are the keys of its parts shown with it, whose defaults count too."""
    default = _together(conn, report_key, parts)
    if names_a_view(args):
        return Chosen(views.View.parse(args if hasattr(args, "getlist") else list(args.items())), default)
    if args.get(OFF) == "off" or not default:
        return Chosen(views.View(), default)
    return Chosen(views.View.parse(default), default)


def view(conn, report_key: str) -> views.View:
    """The team default for ``report_key`` (an empty view when there's none): what a scheduled email applies."""
    return views.View.parse(query(conn, report_key))


def across_rows(v: views.View) -> views.View:
    """``v`` for Every row: the first-rows limit means nothing across clients, so it's left off, and so is a filter on
    who matters or what changed, which only one client's own report can answer."""
    out = v.lasting()
    out.tops = {}
    return out


def summary(raw: str) -> str:
    """A default's parts in words, for Settings → Report defaults ("2 filters, 1 value left out, sorted")."""
    v = views.View.parse(raw)
    parts = []
    counts = (
        (sum(len(x) for x in v.filters.values()) + len(v.ages) + sum(map(len, v.limits.values())), "filter", "filters"),
        (sum(len(x) for x in v.excluded.values()), "value left out", "values left out"),
        (len(v.hidden) + len(v.shown), "column choice", "column choices"),
        (len(v.omitted), "table left out", "tables left out"),
    )
    for n, one, many in counts:
        if n:
            parts.append(f"{n} {one if n == 1 else many}")
    if v.tops:
        parts.append(" and ".join(f"first {n} rows" for n in v.tops.values()))
    if v.sorts:
        parts.append("sorted")
    if v.orders:
        parts.append("columns moved")
    if v.by:
        parts.append("grouped another way")
    if v.counts:
        parts.append("counted by a column")
    return ", ".join(parts) or "No changes"
