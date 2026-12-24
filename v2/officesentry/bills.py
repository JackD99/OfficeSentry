"""The distributor's bill beside what each client has: bills kept by month, whose each line is, and the differences.

Three rules hold everywhere here:

* **Nothing is guessed.** A name on a bill is a client's when the bill has the client's Microsoft tenant ID or domain,
  when somebody said so (``bill_names``), or when it's exactly one client's name. Anything else waits to be asked, once
  for each distributor, and its lines are counted as waiting rather than left out quietly.
* **What isn't known is never shown as a difference.** A client whose licences weren't read lately, a bill that only
  has a part-month charge, and a client whose names are still to be matched say so instead.
* **Money is never converted or added across currencies**, and amounts are whole ten-thousandths, so they add up.

A month is compared with every bill kept for it together, so a client who buys from two distributors is right once both
are in. What a client buys somewhere without a bill is told once (``bill_elsewhere``).

What a distributor charges is the MSP's own business: only ``web/bills.py`` reads this, for staff with ``bills.manage``.
Nothing here is a report, so the client portal, scheduled emails, share links, the API and AI assistants can't reach it.
"""

from __future__ import annotations

import hashlib
import json
import zlib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime, timedelta

from . import bill_file, devices, formatting, licences, price_list, seats, sso, store
from .bill_file import FULL, MONEY, SCALE, Line
from .db import utcnow
from .snapshot import TenantSnapshot
from .text import one_line, plural

MAX_AGE_DAYS = 7  # older data doesn't say what a client has, as for Seats to bill
DISTRIBUTOR_MAX = 60
NOTE_MAX = 200
QUANTITY_MAX = 1_000_000
DRAFT_DAYS = 1  # a bill nobody finished adding
PREPAID_DAYS = 45  # a charge for longer than this also counts in the months after its bill

# Old names Microsoft reused, or that other products have too: asked about rather than matched.
UNSURE = {
    "Office 365 Business Premium",
    "Office 365 Business Essentials",
    "Microsoft Intune",
    "Project Professional",
    "Visio Professional",
}


class Refused(Exception):
    """Why a bill wasn't kept, in words for people."""


# -- Bills ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Kept:
    id: int
    distributor: str
    month: str
    state: str
    currency: str
    unread: int
    removed: int
    by: str
    at: str
    lines: int
    totals: dict[str, int]  # by currency, in ten-thousandths


def _bill(conn, r) -> Kept:
    sums = conn.execute(
        "SELECT currency, COUNT(*) AS n, COALESCE(SUM(amount), 0) AS total FROM bill_lines WHERE bill_id = ?"
        " GROUP BY currency ORDER BY currency",
        (r["id"],),
    ).fetchall()
    return Kept(
        r["id"],
        r["distributor"],
        r["month"],
        r["state"],
        r["currency"],
        r["unread"],
        r["removed"],
        r["uploaded_by"],
        r["uploaded_at"],
        sum(s["n"] for s in sums),
        {s["currency"]: s["total"] for s in sums},
    )


def every(conn, month: str | None = None) -> list[Kept]:
    """The bills kept, the newest month first."""
    where, args = ("AND month = ?", (month,)) if month else ("", ())
    rows = conn.execute(
        f"SELECT * FROM bills WHERE state = 'kept' {where} ORDER BY month DESC, distributor, id", args
    ).fetchall()
    return [_bill(conn, r) for r in rows]


def get(conn, bill_id: int):
    """The bill's own row, a draft too, or None."""
    return conn.execute("SELECT * FROM bills WHERE id = ?", (bill_id,)).fetchone()


def lines_of(conn, bill_ids: Iterable[int]) -> list:
    out = []
    ids = list(bill_ids)
    for n in range(0, len(ids), 500):
        some = ids[n : n + 500]
        out += conn.execute(
            "SELECT l.*, b.distributor, b.month FROM bill_lines l JOIN bills b ON b.id = l.bill_id"
            f" WHERE l.bill_id IN ({','.join('?' * len(some))}) ORDER BY l.bill_id, l.row",
            some,
        ).fetchall()
    return out


def distributors(conn) -> list[str]:
    rows = conn.execute("SELECT DISTINCT distributor FROM bills WHERE state = 'kept' ORDER BY distributor").fetchall()
    return [r["distributor"] for r in rows]


def distributor_name(conn, typed: str) -> str:
    """A distributor's name as typed, or as it was first written when only its capitals differ."""
    name = one_line(bill_file.clean(typed))[:DISTRIBUTOR_MAX]
    return next((d for d in distributors(conn) if d.casefold() == name.casefold()), name)


# -- Adding one -----------------------------------------------------------------------------------------


def draft(conn, distributor: str, data: bytes, text: str, user: str, now: datetime | None = None) -> int:
    """Keep an uploaded file while somebody checks what was read from it. The caller holds the transaction."""
    now = now or datetime.now(UTC)
    clear_drafts(conn, now)
    found = hashlib.sha256(data).hexdigest()
    conn.execute(
        "DELETE FROM bills WHERE state = 'draft' AND file_hash = ? AND distributor = ?",
        (found, distributor),
    )
    layout = conn.execute(
        "SELECT layout FROM bills WHERE state = 'kept' AND distributor = ? ORDER BY id DESC LIMIT 1", (distributor,)
    ).fetchone()
    # What was chosen for this distributor's last bill holds for this one while its headings are the same. The order
    # of its dates doesn't: every bill shows its own, or is asked about.
    known = json.loads(layout["layout"]) if layout else {}
    known.pop("order", None)
    bill = bill_file.read(text, known)
    return conn.execute(
        "INSERT INTO bills (distributor, month, state, layout, file_hash, raw, uploaded_by, uploaded_at)"
        " VALUES (?, ?, 'draft', ?, ?, ?, ?, ?)",
        (
            distributor,
            bill.month or seats.month_of(now),
            json.dumps(bill_file.layout_of(bill)),
            found,
            zlib.compress(text.encode("utf-8", "replace")),
            user,
            now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        ),
    ).lastrowid


def reading(row) -> bill_file.Bill:
    """A draft's file, read with the columns chosen for it."""
    return bill_file.read(zlib.decompress(row["raw"]).decode("utf-8"), json.loads(row["layout"]))


def set_layout(conn, row, columns: dict[str, int], order: str) -> bill_file.Bill:
    """Read a draft again with other columns."""
    layout = json.loads(row["layout"]) | {"columns": columns, "order": order}
    bill = bill_file.read(zlib.decompress(row["raw"]).decode("utf-8"), layout)
    month = bill.month or row["month"]
    conn.execute(
        "UPDATE bills SET layout = ?, month = ? WHERE id = ? AND state = 'draft'",
        (json.dumps(layout), month, row["id"]),
    )
    return bill


def same_file(conn, row) -> Kept | None:
    """A bill kept from the very same file as this draft, whatever month it was added to."""
    ids = {r["id"] for r in conn.execute(
        "SELECT id FROM bills WHERE state = 'kept' AND file_hash = ?", (row["file_hash"],)
    )}  # fmt: skip
    return next((k for k in every(conn) if k.id in ids), None)


@dataclass(frozen=True)
class Seen:
    """Bills already kept that a draft may be a second copy of."""

    same: Kept | None = None  # the very same lines: it can't be added again
    alike: list[tuple[Kept, int]] = field(default_factory=list)  # bills that share dated lines with it, and how many
    beside: list[Kept] = field(default_factory=list)  # the same distributor's others for that month


def seen_before(conn, bill: bill_file.Bill, distributor: str, month: str) -> Seen:
    """Whether a bill, or part of it, is in already. Lines with dates are the same charge whatever month they were
    added to. Without dates, a month can look just like the one before, so only the same month's count."""
    mine = defaultdict(int)
    for x in bill.lines:
        mine[x.content] += 1
    same, alike, beside = None, [], []
    for kept in every(conn):
        if kept.distributor.casefold() != distributor.casefold():
            continue
        if kept.month == month:
            beside.append(kept)
        elif not bill.dated:
            continue
        theirs = defaultdict(int)
        for r in conn.execute("SELECT * FROM bill_lines WHERE bill_id = ?", (kept.id,)):
            line = _line(r)
            if line.starts or kept.month == month:
                theirs[line.content] += 1
        shared = sum(min(n, theirs[c]) for c, n in mine.items() if c in theirs)
        if shared and shared == len(bill.lines) == kept.lines:
            same = kept
        elif shared:
            alike.append((kept, shared))
    return Seen(same, alike, beside)


_LINE = tuple(f.name for f in fields(Line))


def _line(r) -> Line:
    return Line(**{k: r[k] for k in _LINE})


def keep(conn, row, distributor: str, month: str, currency: str, replace: Iterable[int], user: str) -> int:
    """Keep a draft's lines, in place of any bills it replaces, and let go of the file itself. Raises ``Refused``.
    Returns how many lines. The caller holds the transaction."""
    bill = reading(row)
    if not bill.ok:
        raise Refused("That bill still needs its columns choosing.")
    going = set(replace)
    lines = [
        x if x.currency else Line(**{**{k: getattr(x, k) for k in _LINE}, "currency": currency}) for x in bill.lines
    ]
    if any(not x.currency for x in lines):
        raise Refused("Choose the currency of the bill.")
    bill.lines = lines
    seen = seen_before(conn, bill, distributor, month)
    if seen.same and seen.same.id not in going:
        raise Refused(f"This bill is already here, for {seats.month_words(seen.same.month)}.")
    # Sharing a line or two is a correction billed twice at the most. Sharing most of them is the same bill again.
    if any(2 * n >= min(len(lines), k.lines) and k.id not in going for k, n in seen.alike):
        raise Refused("Most of these lines are on a bill that's already here. Replace that one, or leave this one out.")
    allowed = {k.id for k in seen.beside} | {k.id for k, _ in seen.alike} | ({seen.same.id} if seen.same else set())
    for old in going & allowed:
        conn.execute("DELETE FROM bills WHERE id = ? AND state = 'kept'", (old,))
    conn.executemany(
        f"INSERT INTO bill_lines (bill_id, {', '.join(_LINE)}) VALUES (?{', ?' * len(_LINE)})",
        [(row["id"], *(getattr(x, k) for k in _LINE)) for x in lines],
    )
    conn.execute(
        "UPDATE bills SET state = 'kept', distributor = ?, month = ?, currency = ?, lines_hash = ?, raw = NULL,"
        " unread = ?, uploaded_by = ?, uploaded_at = ? WHERE id = ?",
        (distributor, month, currency, bill.hash, len(bill.unread), user, utcnow(), row["id"]),
    )
    return len(lines)


def delete(conn, bill_id: int) -> None:
    conn.execute("DELETE FROM bills WHERE id = ?", (bill_id,))


def clear_drafts(conn, now: datetime | None = None) -> int:
    before = (now or datetime.now(UTC)) - timedelta(days=DRAFT_DAYS)
    return conn.execute(
        "DELETE FROM bills WHERE state = 'draft' AND uploaded_at < ?", (before.strftime("%Y-%m-%dT%H:%M:%SZ"),)
    ).rowcount


def first_month_kept(months: int, now: datetime | None = None) -> str:
    return seats.shift(seats.month_of(now or datetime.now(UTC)), 1 - months)


def prune(conn, months: int | None, now: datetime | None = None, dry_run: bool = False) -> int:
    """Delete bills for months further back than are kept, counting this one. Returns how many."""
    if months is None:
        return 0
    first = first_month_kept(months, now)
    if dry_run:
        return conn.execute("SELECT COUNT(*) FROM bills WHERE state = 'kept' AND month < ?", (first,)).fetchone()[0]
    return conn.execute("DELETE FROM bills WHERE state = 'kept' AND month < ?", (first,)).rowcount


def forget_client(conn, tenant_id: int) -> None:
    """Before a client is deleted: take its lines out of every bill, and let go of any file being checked, which may
    name it. What was matched to it goes with its row."""
    conn.execute("DELETE FROM bills WHERE state = 'draft'")
    kept = [k.id for k in every(conn)]
    lines = lines_of(conn, kept)
    who = Clients(conn, lines)
    gone = defaultdict(list)
    for x in lines:
        if who.of(x).tenant_id == tenant_id:
            gone[x["bill_id"]].append((x["id"],))
    for bill_id, ids in gone.items():
        conn.executemany("DELETE FROM bill_lines WHERE id = ?", ids)
        conn.execute("UPDATE bills SET removed = removed + ? WHERE id = ?", (len(ids), bill_id))


# -- Whose a line is ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Match:
    """Whose a name is: a client, left out by somebody, or neither yet."""

    tenant_id: int | None = None
    left_out: bool = False
    how: str = ""

    @property
    def settled(self) -> bool:
        return self.tenant_id is not None or self.left_out


class Clients:
    """Which client each line is about."""

    def __init__(self, conn, lines):
        self.tenants = {t["id"]: t for t in conn.execute("SELECT * FROM tenants").fetchall()}
        self.said = _said(conn, "client")
        self.by_name = defaultdict(list)
        for t in self.tenants.values():
            self.by_name[bill_file.name_key(t["name"])].append(t["id"])
        lines = list(lines)
        ids = any(x["directory_id"] for x in lines)
        self.directory = {t: sso.directory_id(conn, row) or "" for t, row in self.tenants.items()} if ids else {}
        self.by_directory = _only(self.directory.items())
        self.by_domain = _only(_domains(conn, self.tenants)) if any(x["domain"] for x in lines) else {}
        # Two customers of one distributor with one name between them are told apart by a person.
        keys = defaultdict(set)
        for x in lines:
            keys[(x["distributor"].casefold(), bill_file.name_key(x["customer"]))].add(x["customer_key"])
        self.shared = {name for name, found in keys.items() if len(found) > 1}

    def of(self, x) -> Match:
        if x["directory_id"] and (found := self.by_directory.get(x["directory_id"])):
            return Match(found, how="its Microsoft tenant ID")
        if x["domain"] and (found := self.by_domain.get(x["domain"])):
            return Match(found, how="its domain")
        said = self.said.get((x["distributor"].casefold(), x["customer_key"]))
        if said is not None:
            return Match(
                said["tenant_id"], bool(said["left_out"]), f"{said['set_by']}, {formatting.day(said['set_at'])}"
            )
        if not x["customer"]:
            return Match(left_out=True, how="the line names no client")
        name = bill_file.name_key(x["customer"])
        same = self.by_name.get(name, [])
        if name and len(same) == 1 and (x["distributor"].casefold(), name) not in self.shared:
            theirs = self.directory.get(same[0], "")
            if not (x["directory_id"] and theirs and theirs != x["directory_id"]):  # another firm of the same name
                return Match(same[0], how="the same name")
        return Match()

    def close(self, name: str) -> list[int]:
        """Clients whose name is something like this one, to offer first. Never chosen for anybody."""
        words = _telling(name)
        found = [(len(words & _telling(t["name"])), t["name"].casefold(), i) for i, t in self.tenants.items()]
        return [i for n, _, i in sorted(found, key=lambda f: (-f[0], f[1])) if n][:5]


# Words that many firms' names share, so having one in common says nothing.
_COMMON = set("ltd limited llp plc inc llc co company group holdings uk the and services solutions of".split())


def _telling(name: str) -> set[str]:
    return set(bill_file.name_key(name).split()) - _COMMON


def _only(pairs) -> dict[str, int]:
    """Value -> the one client that has it. One that two clients have names neither."""
    found = defaultdict(set)
    for tenant_id, value in pairs:
        if value:
            found[value.lower()].add(tenant_id)
    return {value: next(iter(ids)) for value, ids in found.items() if len(ids) == 1}


def _domains(conn, tenants):
    for tenant_id, t in tenants.items():
        yield tenant_id, t["tenant_ref"] if "." in t["tenant_ref"] else ""
        run = store.latest_run(conn, tenant_id, "tenant_profile")
        names = {
            d["name"].lower()
            for org in (store.run_objects(conn, run["id"], "organization") if run else [])
            for d in org.get("verifiedDomains") or []
            if d.get("name")
        }
        for name in names:
            yield tenant_id, name


def _said(conn, kind: str) -> dict[tuple[str, str], object]:
    rows = conn.execute("SELECT * FROM bill_names WHERE kind = ?", (kind,)).fetchall()
    return {(r["distributor"].casefold(), r["key"]): r for r in rows}


# -- Which licence a line is ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Product:
    licence: str = ""  # the licence's name, which one or more part numbers share
    left_out: bool = False
    how: str = ""

    @property
    def settled(self) -> bool:
        return bool(self.licence) or self.left_out


class Products:
    """Which licence each line charges for. Licences are told apart by name, as reports show them: Microsoft sells some
    under several part numbers."""

    def __init__(self, conn, parts: Iterable[str] = ()):
        self.said = _said(conn, "product")
        self.parts = {**{p: licences.sku_name(p) for p in parts}, **licences.SKU_NAMES}
        self.by_name = defaultdict(set)
        aliases = [(part, alias) for alias, part in price_list.ALIASES.items() if alias not in UNSURE]
        for part, name in [*self.parts.items(), *aliases]:
            for key in {price_list.normalise(name), price_list.normalise(name).replace("microsoft ", "")} - {""}:
                self.by_name[key].add(self.parts.get(part) or licences.sku_name(part))

    def of(self, x) -> Product:
        if x["maker"] and not bill_file.is_microsoft(x["maker"]):
            return Product(left_out=True, how="not made by Microsoft")
        said = self.said.get((x["distributor"].casefold(), x["product_key"]))
        if said is not None:
            by = f"{said['set_by']}, {formatting.day(said['set_at'])}"
            return Product("" if said["left_out"] else licences.sku_name(said["part"]), bool(said["left_out"]), by)
        flat = price_list.normalise(x["product"])
        named = self.by_name.get(flat) or self.by_name.get(flat.replace("microsoft ", "")) or set()
        coded = {self.parts[c] for c in (x["code"], x["product"]) if c in self.parts}
        found = named | coded
        if len(found) == 1:
            return Product(next(iter(found)), how="its part number" if coded else "the same name")
        return Product()

    @property
    def choices(self) -> list[tuple[str, str]]:
        """(part number, name) of every licence that can be picked, one for each name."""
        first: dict[str, str] = {}
        for part, name in self.parts.items():
            if part not in licences.FREE_SKUS:
                first.setdefault(name, part)
        return sorted(((p, n) for n, p in first.items()), key=lambda c: c[1].casefold())


def paid_parts(conn) -> set[str]:
    """The part number of every licence some client pays for, going by its latest collection."""
    runs = conn.execute(
        "SELECT MAX(id) AS id FROM runs WHERE collector = 'tenant_profile' AND status IN ('succeeded', 'partial')"
        " GROUP BY tenant_id"
    ).fetchall()
    skus = [s for r in runs for s in store.run_objects(conn, r["id"], "subscribed_sku")]
    return {s["skuPartNumber"] for s in skus if s.get("skuPartNumber") and not licences.is_free(s)}


def say(conn, distributor: str, kind: str, key: str, name: str, target, user: str) -> None:
    """Remember what a name means: a client's id, a licence's part number, or None to leave it out."""
    conn.execute(
        "INSERT INTO bill_names (distributor, kind, key, name, tenant_id, part, left_out, set_by, set_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(distributor, kind, key) DO UPDATE SET name = excluded.name,"
        " tenant_id = excluded.tenant_id, part = excluded.part, left_out = excluded.left_out,"
        " set_by = excluded.set_by, set_at = excluded.set_at",
        (
            distributor,
            kind,
            key,
            name,
            target if kind == "client" else None,
            target if kind == "product" else None,
            int(target is None),
            user,
            utcnow(),
        ),
    )


@dataclass
class Asked:
    """A name on the bills nobody has matched yet, and an example of where it is."""

    distributor: str
    kind: str
    key: str
    name: str
    code: str
    lines: int = 0
    totals: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    months: set[str] = field(default_factory=set)
    beside: set[str] = field(default_factory=set)  # a product's clients, or a client's products


def to_ask(lines, clients: Clients, products: Products) -> list[Asked]:
    """Every name still to match, clients first, those on the most lines first. A product is only asked about while
    some line of it could be a client's here."""
    out: dict[tuple, Asked] = {}
    for x in lines:
        who, what = clients.of(x), products.of(x)
        asks = []
        if not who.settled and not what.left_out:
            asks.append(("client", x["customer_key"], x["customer"], x["product"]))
        if not what.settled and not who.left_out and x["kind"] != MONEY:
            asks.append(("product", x["product_key"], x["product"], x["customer"]))
        for kind, key, name, other in asks:
            a = out.setdefault(
                (x["distributor"].casefold(), kind, key),
                Asked(x["distributor"], kind, key, name, x["code"] if kind == "product" else ""),
            )
            a.lines += 1
            a.totals[x["currency"]] += x["amount"] or 0
            a.months.add(x["month"])
            a.beside.add(other)
    return sorted(out.values(), key=lambda a: (a.kind, -a.lines, a.name.casefold()))


# -- What a client has ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Held:
    quantity: int
    part: str
    maybe_trial: bool = False


@dataclass
class Holding:
    """A client's paid licences at a moment, or why they aren't known."""

    licences: dict[str, Held] = field(default_factory=dict)
    as_of: str = ""
    problem: str = ""


def held(conn, tenant, month: str, now: datetime | None = None) -> Holding:
    """What a client has now, or had at the end of a month that's over. The licences are the ones every monthly cost
    counts (``licences.paid_units``): bought ones and those in their grace period, without trials and free ones."""
    now = now or datetime.now(UTC)
    end = seats.month_end(month)
    moment = min(end, now)
    snap = TenantSnapshot(conn, tenant, as_of=end if end < now else None)
    run = snap.runs.get("tenant_profile")
    if run is None:
        return Holding(
            problem="Its licences hadn't been collected." if end < now else "Its licences haven't been collected yet."
        )
    as_of = run["finished_at"]
    age = devices.days_since(as_of, moment)
    if age is None or age > MAX_AGE_DAYS:
        paused = " It's paused." if not tenant["enabled"] else ""
        return Holding(as_of=as_of, problem=f"Its licences were last read on {formatting.day(as_of)}.{paused}")
    skus = snap.objects("tenant_profile", "subscribed_sku")
    if run["truncated"] or not skus:
        return Holding(as_of=as_of, problem=f"Its licence list wasn't read in full on {formatting.day(as_of)}.")
    known = licences.trials_readable(snap)
    subscriptions = snap.objects("tenant_profile", "company_subscription") if known else None
    out: dict[str, Held] = {}
    for s in skus:
        part = s.get("skuPartNumber") or ""
        paid = licences.paid_units(s, subscriptions)
        if not part or licences.is_free(s) or paid <= 0:
            continue
        name = licences.sku_name(part)
        before = out.get(name)
        out[name] = Held(paid + (before.quantity if before else 0), before.part if before else part, not known)
    return Holding(out, as_of)


@dataclass(frozen=True)
class Elsewhere:
    quantity: int | None  # None: however many are missing
    note: str
    by: str
    at: str


def elsewhere(conn) -> dict[tuple[int, str], Elsewhere]:
    rows = conn.execute("SELECT * FROM bill_elsewhere").fetchall()
    return {(r["tenant_id"], r["licence"]): Elsewhere(r["quantity"], r["note"], r["set_by"], r["set_at"]) for r in rows}


def buys_elsewhere(conn, tenant_id: int, licence: str, quantity: int | None, note: str, user: str) -> None:
    conn.execute(
        "INSERT INTO bill_elsewhere (tenant_id, licence, quantity, note, set_by, set_at) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(tenant_id, licence) DO UPDATE SET quantity = excluded.quantity, note = excluded.note,"
        " set_by = excluded.set_by, set_at = excluded.set_at",
        (tenant_id, licence, quantity, note, user, utcnow()),
    )


# -- The comparison -------------------------------------------------------------------------------------

OVER, UNDER, PRICE, UNKNOWN, SAME = "over", "under", "price", "unknown", "same"
RESULTS = {
    OVER: "Paying for too many",
    UNDER: "Not on the bill",
    PRICE: "Price differs",
    UNKNOWN: "Can't tell",
    SAME: "Matches",
}


@dataclass
class Compared:
    """One licence at one client: the bill's side, the client's side, and what differs."""

    tenant: object
    licence: str
    lines: list = field(default_factory=list)  # this month's bills'
    earlier: list = field(default_factory=list)  # paid for ahead, on an earlier bill
    billed: int | None = 0
    has: int | None = None
    as_of: str = ""
    elsewhere: Elsewhere | None = None
    why: str = ""  # nothing can be said
    notes: list[str] = field(default_factory=list)
    units: list[tuple[float, str]] = field(default_factory=list)  # what one costs a month on the bill, and in what
    price: float | None = None  # what the MSP entered
    currency: str = ""  # of the price

    @property
    def difference(self) -> int | None:
        """How many more licences are paid for than the client has. Below zero, the client has more."""
        if self.billed is None or self.has is None or self.why:
            return None
        found = self.billed - self.has
        if self.elsewhere is None:
            return found
        return max(found, 0) if self.elsewhere.quantity is None else found + self.elsewhere.quantity

    @property
    def price_differs(self) -> bool:
        return self.price is not None and any(
            currency == self.currency and abs(unit - self.price) >= 0.01 - 1e-9 for unit, currency in self.units
        )

    @property
    def results(self) -> list[str]:
        d = self.difference
        out = [UNKNOWN] if d is None else [OVER] if d > 0 else [UNDER] if d < 0 else []
        out += [PRICE] if self.price_differs else []
        return out or [SAME]

    @property
    def worth(self) -> tuple[float, str] | None:
        """What the licences paid for and not there come to a month, at the bill's price when it has just one."""
        d = self.difference
        return (d * self.units[0][0], self.units[0][1]) if d and d > 0 and len(self.units) == 1 else None

    @property
    def key(self) -> str:
        return f"{self.tenant['id']}|{self.licence}"


@dataclass
class Absent:
    """A client with paid licences and nothing on any bill."""

    tenant: object
    licences: dict[str, Held]
    as_of: str

    @property
    def seats(self) -> int:
        return sum(h.quantity for h in self.licences.values())


@dataclass
class Month:
    month: str
    bills: list[Kept]
    rows: list[Compared] = field(default_factory=list)
    absent: list[Absent] = field(default_factory=list)
    asked: list[Asked] = field(default_factory=list)
    waiting: dict[str, str] = field(default_factory=dict)  # a distributor with no bill yet -> its last one's month
    left_out: list = field(default_factory=list)  # lines about something else
    totals: dict[str, int] = field(default_factory=dict)
    over: bool = False  # the month has ended, so clients are as they stood then

    @property
    def absent_known(self) -> bool:
        """A client with nothing on the bill may be one whose name isn't matched yet, or on a bill still to come."""
        return not self.waiting and not any(a.kind == "client" for a in self.asked)

    def count(self, result: str) -> int:
        return sum(result in r.results for r in self.rows)

    @property
    def differing(self) -> list[Compared]:
        return [r for r in self.rows if r.results != [SAME]]


def _prepaid(conn, month: str, until: str) -> list:
    """Lines of earlier bills that were paid ahead and still run on ``until``: a year's licences, billed once."""
    rows = conn.execute(
        "SELECT l.*, b.distributor, b.month FROM bill_lines l JOIN bills b ON b.id = l.bill_id"
        " WHERE b.state = 'kept' AND b.month < ? AND l.ends >= ? AND l.kind <> ?"
        " AND julianday(l.ends) - julianday(l.starts) > ? ORDER BY b.month, l.row",
        (month, until, MONEY, PREPAID_DAYS),
    ).fetchall()
    return rows


def _awaited(conn, month: str, here: set[str]) -> dict[str, str]:
    """Distributors who billed in the two months before and haven't yet for this one."""
    rows = conn.execute(
        "SELECT distributor, MAX(month) AS last FROM bills WHERE state = 'kept' AND month < ? AND month >= ?"
        " GROUP BY distributor",
        (month, seats.shift(month, -2)),
    ).fetchall()
    return {r["distributor"]: r["last"] for r in rows if r["distributor"].casefold() not in here}


def compare(conn, month: str, now: datetime | None = None) -> Month:
    """Every client's licences beside what the month's bills charge for."""
    now = now or datetime.now(UTC)
    kept = every(conn, month)
    out = Month(month, kept, over=seats.month_end(month) < now)
    for k in kept:
        for currency, total in k.totals.items():
            out.totals[currency] = out.totals.get(currency, 0) + total
    if not kept:
        return out
    until = f"{min(seats.month_end(month) - timedelta(seconds=1), now):%Y-%m-%d}"
    lines, prepaid = lines_of(conn, [k.id for k in kept]), _prepaid(conn, month, until)
    out.waiting = _awaited(conn, month, {k.distributor.casefold() for k in kept})
    last = [k.id for k in every(conn) if out.waiting.get(k.distributor) == k.month]
    awaited = lines_of(conn, last)
    clients, products = Clients(conn, [*lines, *prepaid, *awaited]), Products(conn, paid_parts(conn))
    out.asked = to_ask(lines, clients, products)

    found: dict[tuple[int, str], tuple[list, list]] = defaultdict(lambda: ([], []))
    unsettled: dict[int, set[str]] = defaultdict(set)  # clients with a product nobody has matched
    for at, some in ((0, lines), (1, prepaid)):
        for x in some:
            who, what = clients.of(x), products.of(x)
            if who.left_out or what.left_out:
                out.left_out += [x] if at == 0 else []
            elif who.tenant_id is not None and what.licence:
                found[(who.tenant_id, what.licence)][at].append(x)
            elif who.tenant_id is not None and x["kind"] != MONEY:
                unsettled[who.tenant_id].add(x["product"])
    expected = defaultdict(set)  # client and licence -> the distributors whose bill is still to come
    for x in awaited:
        who, what = clients.of(x), products.of(x)
        if who.tenant_id is not None and what.licence:
            expected[(who.tenant_id, what.licence)].add(x["distributor"])

    book, bought = licences.price_book(conn), elsewhere(conn)
    billed_clients = {t for t, _ in found} | set(unsettled)
    for tenant in clients.tenants.values():
        tid = tenant["id"]
        if tid not in billed_clients and (tenant["archived_at"] or not tenant["enabled"]):
            continue
        holding = held(conn, tenant, month, now)
        if tid not in billed_clients:
            if holding.licences and (tid, "") not in bought:
                out.absent.append(Absent(tenant, holding.licences, holding.as_of))
            continue
        names = {licence for t, licence in found if t == tid} | set(holding.licences)
        for licence in names:
            row = _compared(
                tenant, licence, found.get((tid, licence), ([], [])), holding, unsettled.get(tid, set()),
                expected.get((tid, licence), set()), bought, book,
            )  # fmt: skip
            out.rows.append(row)
    out.rows.sort(key=_worst_first)
    out.absent.sort(key=lambda a: a.tenant["name"].casefold())
    return out


def _worst_first(r: Compared):
    order = min((OVER, UNDER, PRICE, UNKNOWN, SAME).index(x) for x in r.results)
    return (order, -(r.worth[0] if r.worth else 0), r.tenant["name"].casefold(), r.licence.casefold())


def _compared(tenant, licence, lines, holding: Holding, unsettled, expected, bought, book) -> Compared:
    now_, earlier = lines
    here = holding.licences.get(licence)
    row = Compared(tenant, licence, now_, earlier, as_of=holding.as_of, currency=book.currency)
    row.elsewhere = bought.get((tenant["id"], licence)) or bought.get((tenant["id"], ""))
    row.billed, why = _billed([*earlier, *now_])
    if holding.problem:
        row.why = holding.problem
    else:
        row.has = here.quantity if here else 0
        if why:
            row.why = why
    if here and here.maybe_trial:
        row.notes.append("Trials couldn't be told from paid licences, so some of these may be one.")
    short = row.difference is not None and row.difference < 0
    if short and unsettled:
        row.why = f"{plural(len(unsettled), 'product')} on this client's bill still to match."
    elif short and expected:
        row.why = f"The bill from {seats.listed(sorted(expected))} isn't here yet."
    for x in [x for x in now_ if x["kind"] == FULL and x["amount"] is not None and x["quantity"]]:
        unit = _monthly(x)
        if unit is not None and (unit, x["currency"]) not in row.units:
            row.units.append((unit, x["currency"]))
    parts = [here.part] if here else []
    parts += [p for p in book.entered if licences.sku_name(p) == licence]
    row.price = next((book.entered[p] for p in parts if p in book.entered), None)
    if row.price is not None and any(c != book.currency for _, c in row.units):
        row.notes.append(f"The bill isn't in {book.currency}, so its price isn't compared.")
    return row


def _monthly(x) -> float | None:
    """What one licence on a full line costs a month, to the penny; None when its period isn't whole months. A line
    without dates is taken as a month's, unless it says it's a year's."""
    months = bill_file.months(x["starts"], x["ends"])
    if not x["starts"]:
        months = 12 if bill_file.heading(x["term"]) in ("annual", "annually", "yearly", "year", "1 year") else 1
    return None if months is None else round(x["amount"] / SCALE / x["quantity"] / months, 2)


def _billed(lines) -> tuple[int | None, str]:
    """How many licences the lines come to, each distributor's subscriptions settled on their own."""
    groups = defaultdict(list)
    for x in lines:
        groups[(x["distributor"].casefold(), x["subscription"].casefold())].append(_line(x))
    total = 0
    for some in groups.values():
        found, why = bill_file.settle(some)
        if found is None:
            return None, why
        total += found
    return total, ""


def money(amount: int, currency: str) -> str:
    """An amount off a bill, with the minus of a credit in front, one that a line never breaks after."""
    return ("\N{MINUS SIGN}" if amount < 0 else "") + formatting.money(abs(amount) / SCALE, currency, 2)


def in_words(x) -> str:
    """One line of a bill as it's shown beside the client's figure."""
    many = f"{x['quantity']:g} × " if x["quantity"] else ""
    amount = f", {money(x['amount'], x['currency'])}" if x["amount"] is not None else ""
    dates = f", {formatting.day(x['starts'])} to {formatting.day(x['ends'])}" if x["starts"] else ""
    charge = f" ({x['charge']})" if x["charge"] and x["kind"] != FULL else ""
    where = f"{x['distributor']} {seats.month_words(x['month'])}, row {x['row']}"
    return f"{where}: {many}{x['product']}{amount}{dates}{charge}"
