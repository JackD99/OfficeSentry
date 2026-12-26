"""The client portal: what a client's own people see when they sign in, chosen by the MSP.

The MSP picks which pages (``PAGES``), detail reports and evidence schemes a client's people see: once for every
client (Settings → Client portal), for a client group, and for one client (its Settings tab). A client's own
choice wins; else what its groups show (a client in several groups with a choice of their own sees only what
every one of them shows, so adding a group never shows more); else the choice for every client; else Office
Sentry's suggested set (``SUGGESTED``). Migration 0059
stored "everything" for every client on installs that already had client accounts, so nothing they saw went
away on the upgrade.

This only ever narrows: a client account still needs its role's capabilities on the client for each page (a
client without ``reports.email`` sees no email report, whatever the portal shows), and staff aren't affected.
The web side (``web/access.py``) refuses, as a 404, any page a client account opens that isn't a portal page
(``item_for`` names each one), and any portal page this client's set leaves out; menus and the report library
leave them out too (``Portal.hidden``).

What a client's people say back about a recommendation (done on their side, or a question) is in
``client_replies`` (``reply``, ``replies_for``, ``answer``): kept here, never written to the tenant. The team
sees them on Today (``home.py``, kind ``reply``) and answers on the client's Client portal page.

Nothing here reads Microsoft or the ``web`` package.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass

from .db import utcnow
from .text import plural

ALL = "all"
MESSAGE_MAX = 2000  # a client's question, or the team's answer, in characters
QUESTIONS_A_DAY = 20  # questions one client account may ask in a day
DONE_A_DAY = 100  # ...and recommendations it may mark done
TITLE_MAX = 300


@dataclass(frozen=True)
class Page:
    key: str
    title: str
    help: str


PAGES: tuple[Page, ...] = (
    Page(
        "review",
        "Monthly review",
        "This month's review on the web and as a PDF, with your note and recommendations once the month is approved.",
    ),
    Page(
        "grade",
        "Their grade",
        "Their grade, A to E, how it moved and what was fixed: on their home page, in reports and in emails.",
    ),
    Page(
        "compare",
        "How they compare",
        "Their grade and key figures beside the usual range of your other clients, on their home page. No other "
        "client is named, and a figure needs at least 5 others.",
    ),
    Page("findings", "Findings", "Every open finding and what was fixed, with downloads."),
    Page(
        "replies",
        "Mark done or ask",
        "They can mark a recommendation done on their side, or ask you about it. You see their replies on Today.",
    ),
    Page("history", "Report history", "Every report you've sent them, exactly as it was sent."),
    Page("changes", "What changed", "Month-over-month changes to their settings, findings and figures."),
    Page(
        "users", "People, mailboxes, groups and sites", "A page for each account, mailbox, group and SharePoint site."
    ),
    Page("emails", "Emailed reports", "Which reports are emailed to them, and when."),
)
PAGE_KEYS: tuple[str, ...] = tuple(p.key for p in PAGES)
PAGE_TITLES = {p.key: p.title for p in PAGES}

# The detail reports a client's people are most likely to want, before anyone picks: who can sign in and how,
# their admins, mail leaving the business, their domains and devices, and what they pay for.
SUGGESTED_REPORTS: tuple[str, ...] = (
    "mfa",
    "admins",
    "inactive",
    "guests",
    "mailboxes",
    "domains",
    "devices",
    "secure-score",
    "subscriptions",
    "licences",
)
# The report library's summaries, by the page that shows them ("evidence" is any scheme, below).
SUMMARY_PAGE = {"review": "review", "findings": "findings", "changes": "changes"}


@dataclass(frozen=True)
class Choice:
    """What a client's people see: pages by key, and the detail reports and evidence schemes (None: every one,
    including those added in later releases, but not a report in ``BY_NAME``)."""

    pages: frozenset[str]
    reports: frozenset[str] | None = None
    schemes: frozenset[str] | None = None

    def shows_report(self, key: str) -> bool:
        from .reports import registry  # which imports this module

        if registry.source_of(key) is not None:  # the report library's own rows, which nobody picks for a client
            return False
        return key not in BY_NAME if self.reports is None else key in self.reports

    def to_json(self) -> str:
        return json.dumps(
            {
                "pages": sorted(self.pages),
                "reports": ALL if self.reports is None else sorted(self.reports),
                "schemes": ALL if self.schemes is None else sorted(self.schemes),
            }
        )

    @classmethod
    def from_json(cls, text: str | None) -> Choice | None:
        """A stored choice, or None when it can't be read (``_read`` then shows nothing). Pages that aren't known
        any more are dropped."""
        try:
            data = json.loads(text or "")
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None

        def keys(value) -> frozenset[str] | None:
            if value == ALL:
                return None
            return frozenset(str(v) for v in value) if isinstance(value, list) else frozenset()

        pages = data.get("pages")
        return cls(
            frozenset(str(p) for p in pages if p in PAGE_KEYS) if isinstance(pages, list) else frozenset(),
            keys(data.get("reports", [])),
            keys(data.get("schemes", [])),
        )

    def narrowed(self, other: Choice) -> Choice:
        """What both choices show (a client in two groups with a choice each)."""

        def both(a, b, by_name=frozenset()):
            if a is None:
                return b if b is None else b - by_name
            return a - by_name if b is None else a & b

        return Choice(
            self.pages & other.pages,
            both(self.reports, other.reports, BY_NAME),
            both(self.schemes, other.schemes),
        )


SUGGESTED = Choice(frozenset({"review", "grade", "findings", "replies", "history"}), frozenset(SUGGESTED_REPORTS))
# Pages about more than the client's own data: only ever shown where someone ticked them.
OPT_IN = frozenset({"compare"})
# Reports that "every report" leaves out: a list of ways in isn't for a client's people unless somebody ticked it.
BY_NAME = frozenset({"routes-to-admin"})
# The checks that say what one report says, by key: a client's people see those with the report, or not at all.
CHECKS_BY_NAME = {
    "admin_routes": "routes-to-admin",
    "antivirus_on": "laptop-protection",
    "software_attacks": "software-weaknesses",
    "software_supported": "software-weaknesses",
    "dlp_test_mode": "data-protection",
    "azure_server_backup": "azure-backup",
    "azure_open_to_internet": "azure-security",
}
# What migration 0059 stored on installs that already had client accounts.
EVERYTHING = Choice(frozenset(PAGE_KEYS) - OPT_IN)
# What a stored choice that can't be read counts as: the home page alone. Moving on to the next level down could show
# more than the choice did.
NOTHING = Choice(frozenset(), frozenset(), frozenset())
# Where a client's set comes from.
OWN, GROUPS, EVERY_CLIENT, SUGGESTION = "client", "groups", "default", "suggested"


@dataclass(frozen=True)
class Portal:
    """What one client's people see, and where that was chosen."""

    choice: Choice
    source: str  # OWN | GROUPS | EVERY_CLIENT | SUGGESTION
    groups: tuple[str, ...] = ()  # with GROUPS: the groups it came from, by name

    def shows_page(self, key: str) -> bool:
        return key in self.choice.pages

    def shows_report(self, key: str) -> bool:
        return self.choice.shows_report(key)

    def shows_scheme(self, key: str) -> bool:
        return self.choice.schemes is None or key in self.choice.schemes

    @property
    def any_report(self) -> bool:
        return self.choice.reports is None or bool(self.choice.reports)

    @property
    def any_scheme(self) -> bool:
        return self.choice.schemes is None or bool(self.choice.schemes)

    def allows(self, item: tuple[str, str]) -> bool:
        """Whether this client's people may open a portal page (``item_for``)."""
        kind, key = item
        if kind == "home":
            return True
        if kind == "page":
            return self.shows_page(key)
        if kind == "report":
            return self.shows_report(key)
        if kind == "scheme":
            return self.shows_scheme(key)
        if kind == "reports":
            return self.any_report
        if kind == "schemes":
            return self.any_scheme
        return False

    def hidden(self, report_keys) -> frozenset[str]:
        """The report library's entries this client's people don't see: detail reports by key, and the summaries
        ("review", "findings", "changes", "evidence") whose page is left out."""
        out = {k for k in report_keys if not self.shows_report(k)}
        out |= {k for k, page in SUMMARY_PAGE.items() if not self.shows_page(page)}
        if not self.any_scheme:
            out.add("evidence")
        return frozenset(out)

    @property
    def summary(self) -> str:
        """How much of the portal they see, in words: "5 pages, 6 reports, no evidence schemes"."""

        def some(keys, noun: str) -> str:
            return f"every {noun}" if keys is None else plural(len(keys), noun) if keys else f"no {noun}s"

        c = self.choice
        if not (c.pages or self.any_report or self.any_scheme):
            return "The home page only"
        words = ", ".join((some(c.pages, "page"), some(c.reports, "report"), some(c.schemes, "evidence scheme")))
        return words[:1].upper() + words[1:]

    @property
    def where(self) -> str:
        """Where the set comes from, in words."""
        if self.source == OWN:
            return "chosen for this client"
        if self.source == GROUPS:
            names = list(self.groups)
            joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            return f"from its client group{'s' if len(names) > 1 else ''} {joined}"
        if self.source == EVERY_CLIENT:
            return "the choice for every client"
        return "Office Sentry's suggested set"


# -- Stored choices --------------------------------------------------------------------------------------


def _scope(tenant_id: int | None, group_id: int | None) -> tuple[str, tuple]:
    if tenant_id is not None:
        return "tenant_id = ?", (tenant_id,)
    if group_id is not None:
        return "group_id = ?", (group_id,)
    return "tenant_id IS NULL AND group_id IS NULL", ()


def _read(text: str | None) -> Choice:
    return Choice.from_json(text) or NOTHING


def stored(conn, tenant_id: int | None = None, group_id: int | None = None) -> Choice | None:
    """The choice made for one client, one group, or (with neither) every client; None when there's none, and
    ``NOTHING`` when there's one that can't be read."""
    where, args = _scope(tenant_id, group_id)
    row = conn.execute(f"SELECT shows FROM client_portal WHERE {where}", args).fetchone()
    return _read(row["shows"]) if row else None


def save(conn, choice: Choice, user: str, tenant_id: int | None = None, group_id: int | None = None) -> None:
    """Store the choice for one client, one group or every client (the caller audits it)."""
    where, args = _scope(tenant_id, group_id)
    now = utcnow()
    found = conn.execute(f"SELECT id FROM client_portal WHERE {where}", args).fetchone()
    if found:
        conn.execute(
            "UPDATE client_portal SET shows = ?, updated_by = ?, updated_at = ? WHERE id = ?",
            (choice.to_json(), user, now, found["id"]),
        )
    else:
        conn.execute(
            "INSERT INTO client_portal (tenant_id, group_id, shows, updated_by, updated_at) VALUES (?, ?, ?, ?, ?)",
            (tenant_id, group_id, choice.to_json(), user, now),
        )


def clear(conn, tenant_id: int | None = None, group_id: int | None = None) -> bool:
    """Forget the choice for one client, one group or every client, so the next level down applies."""
    where, args = _scope(tenant_id, group_id)
    return conn.execute(f"DELETE FROM client_portal WHERE {where}", args).rowcount > 0


def updated(conn, tenant_id: int | None = None, group_id: int | None = None):
    """Who last changed a stored choice and when, or None."""
    where, args = _scope(tenant_id, group_id)
    return conn.execute(f"SELECT updated_by, updated_at FROM client_portal WHERE {where}", args).fetchone()


def group_choices(conn) -> list:
    """Every client group with a choice of its own: id, name, category and its members' count."""
    return conn.execute(
        "SELECT g.id, g.name, g.category, (SELECT COUNT(*) FROM tenant_group_members m WHERE m.group_id = g.id)"
        " AS tenants FROM client_portal p JOIN tenant_groups g ON g.id = p.group_id"
        " ORDER BY g.category COLLATE NOCASE, g.name COLLATE NOCASE"
    ).fetchall()


def own_choices(conn) -> set[int]:
    """The clients with a choice of their own."""
    return {r[0] for r in conn.execute("SELECT tenant_id FROM client_portal WHERE tenant_id IS NOT NULL")}


def for_tenant(conn, tenant_id: int) -> Portal:
    """What this client's people see, and where it was chosen."""
    own = stored(conn, tenant_id=tenant_id)
    return Portal(own, OWN) if own is not None else inherited(conn, tenant_id)


def checks_held_back(conn, tenant_id: int) -> frozenset[str]:
    """The checks this client's people see nowhere, neither on these pages nor in what's sent to them, since nobody
    picked the report behind them for this client (``CHECKS_BY_NAME``)."""
    portal = for_tenant(conn, tenant_id)
    return frozenset(check for check, report in CHECKS_BY_NAME.items() if not portal.shows_report(report))


def inherited(conn, tenant_id: int) -> Portal:
    """What this client's people see, or would with no choice of the client's own: its groups', else everyone's."""
    rows = conn.execute(
        "SELECT g.name, p.shows FROM client_portal p JOIN tenant_group_members m ON m.group_id = p.group_id"
        " JOIN tenant_groups g ON g.id = p.group_id WHERE m.tenant_id = ? ORDER BY g.name COLLATE NOCASE",
        (tenant_id,),
    ).fetchall()
    found = [(r["name"], _read(r["shows"])) for r in rows]
    if found:
        merged = found[0][1]
        for _, c in found[1:]:
            merged = merged.narrowed(c)
        return Portal(merged, GROUPS, tuple(name for name, _ in found))
    every = stored(conn)
    if every is not None:
        return Portal(every, EVERY_CLIENT)
    return Portal(SUGGESTED, SUGGESTION)


def default_portal(conn) -> Portal:
    """What a client with no choice of its own and in no group with one sees."""
    every = stored(conn)
    return Portal(every, EVERY_CLIENT) if every is not None else Portal(SUGGESTED, SUGGESTION)


def people(conn) -> dict[int, int]:
    """How many client accounts can sign in to each client's portal; a client with none isn't listed."""
    rows = conn.execute(
        "SELECT ut.tenant_id, COUNT(*) FROM user_tenants ut JOIN users u ON u.id = ut.user_id"
        " WHERE u.role = 'client' GROUP BY ut.tenant_id"
    )
    return {r[0]: r[1] for r in rows}


@dataclass(frozen=True)
class Added:
    """What one choice shows that another didn't."""

    pages: tuple[str, ...] = ()  # keys, in the order the portal lists them
    reports: tuple[str, ...] = ()
    schemes: tuple[str, ...] = ()
    later: bool = False  # and every report or scheme added in later releases

    def __bool__(self) -> bool:
        return bool(self.pages or self.reports or self.schemes or self.later)


def added(before: Choice, after: Choice, reports, schemes) -> Added:
    """What ``after`` shows that ``before`` doesn't, given every report and scheme key there is."""

    def more(was, now, every) -> tuple[str, ...]:
        return tuple(k for k in every if (now is None or k in now) and not (was is None or k in was))

    return Added(
        more(before.pages, after.pages, PAGE_KEYS),
        tuple(k for k in reports if after.shows_report(k) and not before.shows_report(k)),
        more(before.schemes, after.schemes, schemes),
        any(
            now is None and was is not None
            for was, now in ((before.reports, after.reports), (before.schemes, after.schemes))
        ),
    )


# -- Which page is which ---------------------------------------------------------------------------------

# Every page a client account may open that's about one client, by endpoint, and the part of the portal it
# belongs to. Anything else that needs a capability is closed to client accounts (``web/access.py``), so a page
# added later stays staff only until it's named here. A view that shows a detail report or a scheme names it in
# its URL (``key``, ``scheme``).
HOME = ("home", "")
PAGE_ENDPOINTS: dict[str, str] = {
    "reports.tenant_report": "review",
    "reports.tenant_report_pdf": "review",
    "reports.tenant_report_xlsx": "review",
    "across.review_csv": "review",
    "reports.tenant_findings": "findings",
    "reports.resolved_findings": "findings",
    "reports.findings_download": "findings",
    "reports.finding": "findings",
    "finding.sheet": "findings",
    "reports.findings_together": "findings",
    "finding.together": "findings",
    "own_checks.client": "findings",
    "across.tenant_changes": "changes",
    "across.tenant_changes_download": "changes",
    "across.tenant_changes_pdf": "changes",
    "people.people": "users",
    "people.everyone_pdf": "users",
    "people.everyone_xlsx": "users",
    "people.person": "users",
    "people.person_pdf": "users",
    "people.person_xlsx": "users",
    "people.leaver_pdf": "users",
    "people.starter_pdf": "users",
    "mailboxes.mailboxes": "users",
    "mailboxes.mailbox": "users",
    "mailboxes.mailbox_pdf": "users",
    "mailboxes.mailbox_xlsx": "users",
    "group_pages.groups": "users",
    "group_pages.group": "users",
    "group_pages.group_pdf": "users",
    "group_pages.group_xlsx": "users",
    "site_pages.sites": "users",
    "site_pages.site": "users",
    "site_pages.site_pdf": "users",
    "site_pages.site_xlsx": "users",
    "email.report_history": "history",
    "email.issued_report": "history",
    "email.tenant_emails": "emails",
    "client_portal.reply": "replies",
    "client_portal.withdraw": "replies",
}
REPORT_ENDPOINTS = frozenset(
    {"reports.data_report", "reports.data_report_pdf", "reports.data_report_xlsx", "across.data_report_csv"}
)
# A device's page is read out of the device reports, so it goes with the one that lists every device.
DEVICE_ENDPOINTS = frozenset({"device_pages.device", "device_pages.device_pdf", "device_pages.device_xlsx"})
SCHEME_ENDPOINTS = frozenset(
    {
        "evidence.scheme_page",
        "evidence.scheme_pdf",
        "evidence.scheme_docx",
        "evidence.scheme_text",
        "evidence.scheme_xlsx",
        "evidence.scheme_csv",
    }
)
FINDINGS_VIEWS = frozenset({"findings", "findings-resolved"})  # saved views on the Findings tab


def item_for(endpoint: str | None, values: dict | None) -> tuple[str, str] | None:
    """The part of the portal a page belongs to, as ``Portal.allows`` takes it, or None for a page that isn't in
    the client portal at all."""
    values = values or {}
    if endpoint == "tenants.tenant":
        return HOME
    if endpoint in PAGE_ENDPOINTS:
        return ("page", PAGE_ENDPOINTS[endpoint])
    if endpoint in REPORT_ENDPOINTS:
        return ("report", str(values.get("key", "")))
    if endpoint in DEVICE_ENDPOINTS:
        return ("report", "devices")
    if endpoint in SCHEME_ENDPOINTS:
        return ("scheme", str(values.get("scheme", "")))
    if endpoint == "reports.data_index":
        return ("reports", "")
    if endpoint in ("reports.evidence_pack", "reports.evidence_download"):
        return ("schemes", "")
    if endpoint == "views.save":  # a saved view on a report, or on the Findings tab
        key = str(values.get("key", ""))
        return ("page", "findings") if key in FINDINGS_VIEWS else ("report", key)
    return None


# -- What a client's people say back -------------------------------------------------------------------------

DONE, QUESTION, YES, NO = "done", "question", "yes", "no"
DECISIONS = (YES, NO)  # the answer to a request that can be answered so (``summary.Decision.yes_no``)
REPLY_KINDS = {
    DONE: "Done on their side",
    QUESTION: "Question",
    YES: "Yes, go ahead",
    NO: "No, leave it as it is",
}


# Characters nobody sees that can make text read as something else: direction marks and overrides, zero-width
# spaces and soft hyphens. The joiners (U+200C, U+200D) stay, since Persian and emoji are written with them.
UNSEEN = dict.fromkeys(
    [0x00AD, 0x061C, 0x200B, 0x200E, 0x200F, *range(0x202A, 0x202F), 0x2060, *range(0x2066, 0x206A), 0xFEFF]
)


def plain(text: str, limit: int = MESSAGE_MAX) -> str:
    """Text a client or the team typed, as it's kept: control characters and ``UNSEEN`` ones out (line breaks
    stay, at most two in a row), spaces trimmed, cut at ``limit`` characters. Pages escape it and never read it
    as markup."""
    text = text.replace("\r\n", "\n").translate(UNSEEN)
    kept = "".join(ch if ch == "\n" or unicodedata.category(ch) != "Cc" else " " for ch in text)
    lines = [" ".join(line.split()) for line in kept.split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()[:limit]


def over_limit(conn, user_id: int, kind: str) -> bool:
    """Whether this account sent as many replies of this kind in the last day as it may, withdrawn ones too."""
    return replies_today(conn, user_id, kind) >= (QUESTIONS_A_DAY if kind == QUESTION else DONE_A_DAY)


def replies_today(conn, user_id: int, kind: str, now: str | None = None) -> int:
    """How many replies of this kind this account sent in the last day. A yes and a no count as one kind."""
    since = (now or utcnow())[:19]
    return conn.execute(
        "SELECT COUNT(*) FROM client_replies WHERE user_id = ? AND kind IN (?, ?)"
        " AND created_at > strftime('%Y-%m-%dT%H:%M:%SZ', ?, '-1 day')",
        (user_id, *_same(kind), since),
    ).fetchone()[0]


def _same(kind: str) -> tuple[str, str]:
    """The kinds that replace each other: a no takes back an earlier yes."""
    return DECISIONS if kind in DECISIONS else (kind, kind)


def reply(conn, tenant_id: int, item: str, title: str, kind: str, message: str, user, asked: str = "") -> int:
    """Store a client's reply to one recommendation (``check:<rule key>`` or ``action:<id>``). Marking an item
    done again, asking again, or answering again replaces their earlier open reply of that kind. ``asked`` is what a
    yes or a no answers, in the words they saw. Neither changes anything at Microsoft, closes a finding or accepts a
    risk: what happens next is the team's to do."""
    if kind not in REPLY_KINDS:
        raise ValueError(kind)
    conn.execute(
        "UPDATE client_replies SET withdrawn_at = ? WHERE tenant_id = ? AND item = ? AND kind IN (?, ?) AND user_id = ?"
        " AND withdrawn_at IS NULL AND answered_at IS NULL",
        (utcnow(), tenant_id, item, *_same(kind), user["id"]),
    )
    return conn.execute(
        "INSERT INTO client_replies (tenant_id, item, title, kind, message, asked, user_id, username, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tenant_id,
            item,
            plain(title, TITLE_MAX),
            kind,
            plain(message),
            plain(asked),
            user["id"],
            user["username"],
            utcnow(),
        ),
    ).lastrowid


def withdraw(conn, tenant_id: int, reply_id: int, user_id: int) -> bool:
    """Take back an open reply (the client changed their mind). Answered replies stay."""
    return (
        conn.execute(
            "UPDATE client_replies SET withdrawn_at = ? WHERE id = ? AND tenant_id = ? AND withdrawn_at IS NULL"
            " AND answered_at IS NULL AND user_id = ?",
            (utcnow(), reply_id, tenant_id, user_id),
        ).rowcount
        > 0
    )


def answer(conn, tenant_id: int, reply_id: int, text: str, user: str) -> bool:
    """The team's answer to a reply (empty: noted, with nothing to say), shown to the client beside it."""
    return (
        conn.execute(
            "UPDATE client_replies SET answer = ?, answered_by = ?, answered_at = ? WHERE id = ? AND tenant_id = ?"
            " AND withdrawn_at IS NULL AND answered_at IS NULL",
            (plain(text), user, utcnow(), reply_id, tenant_id),
        ).rowcount
        > 0
    )


def replies_for(conn, tenant_id: int) -> dict[str, list]:
    """A client's replies that aren't withdrawn, by item, newest first."""
    out: dict[str, list] = {}
    for r in conn.execute(
        "SELECT * FROM client_replies WHERE tenant_id = ? AND withdrawn_at IS NULL ORDER BY created_at DESC, id DESC",
        (tenant_id,),
    ):
        out.setdefault(r["item"], []).append(r)
    return out


def decided(said: list) -> list:
    """Each person's yes or no among one item's replies (``replies_for``), newest first."""
    out: dict = {}
    for r in said:
        if r["kind"] in DECISIONS:
            out.setdefault(r["user_id"] or r["username"], r)
    return list(out.values())


def waiting(conn, tenant_ids) -> list:
    """Replies the team hasn't answered yet, on these clients, oldest first."""
    ids = list(tenant_ids)
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    return conn.execute(
        f"SELECT * FROM client_replies WHERE tenant_id IN ({marks}) AND withdrawn_at IS NULL"
        " AND answered_at IS NULL ORDER BY created_at, id",
        tuple(ids),
    ).fetchall()


def recent(conn, tenant_id: int, limit: int = 50) -> list:
    """A client's replies, newest first, for its Client portal page (withdrawn ones included, marked)."""
    return conn.execute(
        "SELECT * FROM client_replies WHERE tenant_id = ? ORDER BY answered_at IS NOT NULL, withdrawn_at IS NOT NULL,"
        " created_at DESC, id DESC LIMIT ?",
        (tenant_id, limit),
    ).fetchall()
