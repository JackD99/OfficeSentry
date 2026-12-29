"""Scheduled emails of saved views that go only when a list has something new: looking at the lists, and the email.

``new_rows`` says what's new on one list for one client. Here is the rest: which lists an email has and for whom, the
email itself (the first one, or what's new), and the note to the team when a list has gone unchecked for days.
``delivery.send_schedule`` sends it, like every other scheduled email.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime

from . import client_portal, delivery, month_end, new_rows, numerals, once, reach, store, tenant_groups
from .findings import OPENED
from .mail_text import mail_name
from .mailer import Email, MailError
from .new_rows import MAYBE, NEW, Check
from .reports import branding, data_reports, findings_report, pdf_choice, rollups, views
from .reports.data_reports import DataReport, Link, Section
from .snapshot import TenantSnapshot
from .text import day, listed, plural, verb
from .times import ISO, parse_iso

log = logging.getLogger(__name__)

ROWS = 20  # new rows shown for each list; the file has them all
FACTS = 8  # columns shown for each
MARK = "New"  # the first column of the attached file
BLANK = ("", "\u2013")
MARKS = {NEW: "New", MAYBE: "Maybe"}
BOTH_SIDES = (
    "A list of findings leaves out what the client isn't shown, so with news only it goes to the client's contacts or "
    "to your team, not both. Make one email for each."
)


class NothingSent(str):
    """Why a scheduled email had nothing to send. It isn't an error: its lists were looked at."""


# -- Which lists can be sent this way -----------------------------------------------------------------


def problem_with(conn, tenants: Iterable, chosen: Iterable[delivery.ScheduledView], now: datetime) -> str:
    """Why these saved views can't go only when there's something new, or "". For the form, before it's saved."""
    for v in chosen:
        view = v.view()
        if why := new_rows.why_not(view):
            return f"“{v.name}” can't be sent only when there's something new: {why}."
        seen, fits = False, False
        for t in tenants:
            report = _report(conn, t, v, now)
            if report.unavailable:
                continue
            seen = True
            tables = new_rows.watched(report, view)
            fits = fits or not tables or any(new_rows.can_compare(s) for _, s in tables)
            for slug, s in tables:
                rows = len(views.on_it(s, slug, view, report.generated_at.date()))
                if new_rows.can_compare(s) and rows > new_rows.MAX_ROWS:
                    return (
                        f"“{v.name}” has {rows:,} rows for {t['name']}. News can only be told on a list of up to "
                        f"{new_rows.MAX_ROWS:,}, so filter it first."
                    )
        if seen and not fits:
            return (
                f"“{v.name}” can't be sent only when there's something new: it's a table of settings, totals "
                "or events, not a list of things that can be added to."
            )
    return ""


def _report(conn, tenant, v: delivery.ScheduledView, now: datetime) -> DataReport:
    if new_rows.of_findings(v.report_key):
        return findings_report.build(conn, tenant, resolved=v.report_key == findings_report.RESOLVED_KEY, now=now)
    report = data_reports.build(conn, tenant, v.report_key, now, opens=data_reports.emailed, links=False)
    return data_reports.to_send(report)


def one_side(contacts) -> bool:
    """Whether everybody on an email is the client's, or everybody is the team's."""
    return len({c["tenant_id"] is not None for c in contacts}) < 2


# -- Looking ------------------------------------------------------------------------------------------


@dataclass
class ListLook:
    """One saved view of the email, looked at for every client the email covers."""

    view: delivery.ScheduledView
    checks: list[Check]
    file: DataReport | None = None  # the whole list, new rows first and marked
    aside: dict[str, tuple[str, ...]] = field(default_factory=dict)  # columns the page leaves out too, by table title
    without: list[int] = field(default_factory=list)  # clients whose licences don't include it, by id

    def count(self, kind: str) -> int:
        return sum(c.count(kind) for c in self.checks)

    @property
    def total(self) -> int:
        return sum(c.total for c in self.checks)

    @property
    def gone(self) -> int | None:
        """How many rows left it, when that can be told for every client."""
        found = [t.gone for c in self.checks for t in c.tables]
        return None if not found or None in found or any(c.problem for c in self.checks) else sum(found)

    @property
    def since(self) -> str:
        """ "Since 17 Dec 2026", from the last good checks of the clients with something new."""
        days = sorted({(c.since or "")[:10] for c in self.checks if c.news and c.since})
        if not days:
            return ""
        return f"Since {day(days[0])}" if len(days) == 1 else f"Since each client's last check, from {day(days[0])}"


@dataclass
class Look:
    """What an email would say now."""

    lists: list[ListLook]
    who: str  # the client, or what an email across clients covers
    across: bool
    first: bool  # none of its lists has ever had a starting point

    @property
    def checks(self) -> list[Check]:
        return [c for one in self.lists for c in one.checks]

    @property
    def news(self) -> int:
        return sum(c.news for c in self.checks)

    @property
    def starts(self) -> bool:
        """Whether this is the email's first good look, which says so once."""
        return self.first and any(c.started for c in self.checks)

    @property
    def sends(self) -> bool:
        return bool(self.news) or self.starts

    @property
    def nothing(self) -> NothingSent:
        """Why nothing goes, in words."""
        bad = [c for c in self.checks if c.problem]
        if not self.checks:
            return NothingSent("None of its saved views has data for the clients it covers, so nothing was sent.")
        if len(bad) == len(self.checks):
            return NothingSent(f"It couldn't be checked, so nothing was sent. {bad[0].problem}.")
        also = f" {_clients_or_lists(self, bad)} couldn't be checked." if bad else ""
        return NothingSent(f"There's nothing new since the last check, so nothing was sent.{also}")


def _clients_or_lists(look: Look, checks: list[Check]) -> str:
    if look.across:
        return listed(sorted({c.client for c in checks}, key=str.casefold))
    names = {v.view.id: v.view.name for v in look.lists}
    return listed([f"“{names[c.view_id]}”" for c in checks])


def take(conn, vault, schedule, contacts, now: datetime, default_tz: str) -> Look:
    """Look at every list of a scheduled email. Stores nothing."""
    key = new_rows.row_key(conn, vault)
    chosen = delivery.schedule_views(conn, schedule["id"])
    lists = []
    if schedule["kind"] == "report":
        tenant = store.get_tenant(conn, schedule["tenant_id"])
        if any(new_rows.of_findings(v.report_key) for v in chosen) and not one_side(contacts):
            raise MailError(BOTH_SIDES)
        left_out: frozenset[str] = frozenset()
        if any(c["tenant_id"] is not None for c in contacts):
            # The client's own people aren't told about the checks they see nowhere, nor those the reviewer left out of
            # the client's copy of the month. The team gets every one.
            _, sent_on = delivery.email_period(schedule, default_tz, now)
            hidden = month_end.hidden(conn, tenant["id"], f"{sent_on.year}-{sent_on.month:02d}")
            left_out = client_portal.checks_held_back(conn, tenant["id"]) | month_end.checks_left_out(hidden)
        for v in delivery.tenant_views(conn, schedule["id"], tenant):
            lists.append(_for_one(conn, key, tenant, v, now, left_out))
        who = tenant["name"]
    else:
        tenants = delivery.covered(conn, schedule["group_id"])
        group = tenant_groups.get(conn, schedule["group_id"])
        who = group["name"] if group else delivery.everybody(conn)
        for v in chosen:
            if delivery.can_schedule_view(v.report_key, across=True):
                shown = [t for t in tenants if v.report_key not in data_reports.hidden(conn, t)]
                lists.append(_across(conn, key, v, shown, who, now))
    checked = conn.execute(
        "SELECT 1 FROM view_checks c JOIN email_schedule_views v ON v.id = c.view_id"
        " WHERE v.schedule_id = ? AND c.checked_at IS NOT NULL LIMIT 1",
        (schedule["id"],),
    ).fetchone()
    look = Look(lists, who, schedule["kind"] == "digest", first=checked is None)
    if not look.first:
        for c in look.checks:
            if c.started and not c.to_say:
                c.to_say = f"Checked from today on. It has {plural(c.total, 'row')} now."
    return look


def _for_one(conn, key, tenant, v, now: datetime, left_out: frozenset[str]) -> ListLook:
    view, naming, reason = v.view(), None, None
    if new_rows.of_findings(v.report_key):
        resolved = v.report_key == findings_report.RESOLVED_KEY
        report = findings_report.build(conn, tenant, resolved=resolved, now=now, without=left_out)
        sources = new_rows.findings_sources(conn, tenant, left_out, now)
        rows = conn.execute(
            "SELECT id, rule_key, object_id, check_update FROM findings WHERE tenant_id = ?", (tenant["id"],)
        )
        known = {r["id"]: r for r in rows}

        def naming(section: Section, row: int) -> list:
            f = known[section.keys[row]]
            return [Link("", f"finding {json.dumps([f['rule_key'], f['object_id']])}")]

        def reason(section: Section, row: int) -> str:
            f = known[section.keys[row]]
            return "update" if f["check_update"] == OPENED else f["rule_key"]

    else:
        snap = TenantSnapshot(conn, tenant)
        report = data_reports.build(conn, tenant, v.report_key, now, snap=snap, opens=data_reports.emailed, links=False)
        sources = new_rows.sources_of(conn, tenant, v.report_key, snap, report)
        report = data_reports.to_send(report)
        data_reports.link(snap, report.sections)
    tables = _compared(report, view, sources)
    today = report.generated_at.date()
    check = new_rows.compare(
        conn,
        key,
        view_id=v.id,
        tenant=tenant,
        report_key=v.report_key,
        view=view,
        sources=sources,
        tables=[(slug, s, views.on_it(s, slug, view, today)) for slug, s in tables],
        now=now,
        naming=naming,
        reason=reason,
    )
    return ListLook(v, [check], _file(report, view, [check]), _aside(report))


def _aside(report: DataReport) -> dict[str, tuple[str, ...]]:
    return {s.title: tuple(s.optional) for s in report.sections}


def _across(conn, key, v, tenants, who: str, now: datetime) -> ListLook:
    view, sources = v.view(), {}

    def each(tenant, snap, report) -> None:
        sources[tenant["id"]] = new_rows.sources_of(conn, tenant, v.report_key, snap, report)

    stacked = rollups.all_rows(
        conn, tenants, v.report_key, now, label=who, opens=lambda _tenant_id: data_reports.emailed, each=each
    )
    report = data_reports.to_send(stacked.report)
    today = report.generated_at.date()
    unfit = new_rows.Sources()
    rows: dict[int, list[tuple[str, Section, list[int]]]] = {t["id"]: [] for t in tenants}
    for slug, section in _compared(report, view, unfit):
        places: dict[int, list[int]] = {t["id"]: [] for t in tenants}
        for row in views.on_it(section, slug, view, today):
            places[section.keys[row]].append(row)
        for tenant_id, found in places.items():
            rows[tenant_id].append((slug, section, found))
    checks, without = [], []
    for t in tenants:
        read = sources[t["id"]]
        if new_rows.not_licensed(read.problem):
            prior = new_rows.prior_of(conn, v.id, t["id"])
            if prior is None or not prior["checked_at"]:  # one that had it before is worth telling about
                without.append(t["id"])
                continue
        read.problem = read.problem or unfit.problem
        checks.append(
            new_rows.compare(
                conn,
                key,
                view_id=v.id,
                tenant=t,
                report_key=v.report_key,
                view=view,
                sources=read,
                tables=rows[t["id"]],
                now=now,
            )
        )
    return ListLook(v, checks, _file(report, view, checks), _aside(report), without)


def _compared(report: DataReport, view: views.View, sources: new_rows.Sources) -> list[tuple[str, Section]]:
    if report.unavailable:
        return []
    if why := new_rows.why_not(view):  # the view was changed since the email was set up
        sources.problem = sources.problem or f"New rows can't be told on it any more: {why}"
        return []
    tables = new_rows.watched(report, view)
    fit = [(slug, s) for slug, s in tables if new_rows.can_compare(s)]
    if tables and not fit and not sources.problem:
        sources.problem = "Its table no longer lists things that can be new. Choose another view"
    return fit


def _file(report: DataReport, view: views.View, checks: list[Check]) -> DataReport:
    """The list as the view shows it, with new rows first and marked in a column of their own."""
    kinds: dict[tuple[str, int], str] = {}
    for c in checks:
        for t in c.tables:
            kinds |= {(t.slug, at): kind for at, kind in t.rows.items()}
    pairs = new_rows.watched(report, view) if not report.unavailable else []
    watched = {slug: s for slug, s in pairs if new_rows.can_compare(s)}
    today = report.generated_at.date()
    shaped = views.apply(report, view)
    out = replace(shaped, sections=[], chart="")
    slugs = [slug for slug in views.table_slugs(report) if slug not in views.left_out(report, view)]
    for slug, section in zip(slugs, shaped.sections, strict=True):
        if slug not in watched:
            continue
        places = views.rows_shown(watched[slug], slug, view, today)
        marks = [kinds.get((slug, at), "") for at in places]
        order = sorted(range(len(marks)), key=lambda i: (NEW, MAYBE, "").index(marks[i]))
        flags = section.flags or [None] * len(marks)
        out.sections.append(
            replace(
                section,
                columns=[MARK, *section.columns],
                rows=[[MARKS.get(marks[i], ""), *section.rows[i]] for i in order],
                flags=[flags[i] for i in order],
                keys=[section.keys[i] for i in order] if section.keys else [],
                optional=(),
                group="",
                group_ids={},
                chart=None,
                figure="",
            )
        )
    if any(rollups.cap_section(s) > rollups.MAX_ROWS for s in out.sections):
        out.notice = f"Tables keep the first {rollups.MAX_ROWS:,} matching rows. Open the report for the rest."
    return out


# -- The email -----------------------------------------------------------------------------------------


@dataclass
class ShownRow:
    name: str
    client: str = ""
    facts: list[tuple[str, str]] = field(default_factory=list)
    flag: str = ""


@dataclass
class ShownTable:
    title: str
    new: list[ShownRow] = field(default_factory=list)
    maybe: list[ShownRow] = field(default_factory=list)
    more: int = 0


@dataclass
class ShownList:
    """One list as the email shows it."""

    name: str
    report: str
    url: str
    total: int
    since: str
    line: str
    tables: list[ShownTable]
    notes: list[str]


def _shown_tables(one: ListLook, across: bool) -> list[ShownTable]:
    """The new rows as the email shows them: the first ``ROWS`` of the list, with the columns the report's page has."""
    out, left = [], ROWS
    view = one.view.view()
    clients = {c.tenant_id: c.client for c in one.checks}
    for section in one.file.sections if one.file else []:
        table, slugs = views.slug(section.title), views.column_slugs(section)
        aside = set(one.aside.get(section.title, ()))
        places = [
            i
            for i, name in enumerate(section.columns)
            if i and not (across and name == rollups.TENANT) and (name not in aside or view.picks((table, slugs[i])))
        ]
        shown = ShownTable(section.title)
        for n, row in enumerate(section.rows):
            if not row[0]:
                break
            if left <= 0:
                shown.more += 1
                continue
            left -= 1
            facts = [(section.columns[i], mail_name(row[i])) for i in places[1:] if str(row[i]).strip() not in BLANK]
            line = ShownRow(
                (mail_name(row[places[0]]) if places else "") or "(no name)",
                mail_name(clients.get(section.keys[n], "")) if across else "",
                facts[:FACTS],
                section.flags[n] or "",
            )
            (shown.new if row[0] == MARKS[NEW] else shown.maybe).append(line)
        if shown.new or shown.maybe or shown.more:
            out.append(shown)
    return out


def url_of(link, look: Look, schedule, v: delivery.ScheduledView, file: DataReport | None) -> str:
    """The list in Office Sentry, as the view shows it."""
    query = f"?{v.query}" if v.query else ""
    if look.across:
        table = views.slug(file.sections[0].title) if file and file.sections else "x"
        return link("across.rows", key=v.report_key, table=table) + query
    if v.report_key == findings_report.KEY:
        return link("reports.tenant_findings", tenant_id=schedule["tenant_id"]) + query
    if v.report_key == findings_report.RESOLVED_KEY:
        return link("reports.resolved_findings", tenant_id=schedule["tenant_id"]) + query
    return link("reports.data_report", tenant_id=schedule["tenant_id"], key=v.report_key) + query


def _list_shown(look: Look, one: ListLook, link, schedule) -> ShownList:
    new, maybe = one.count(NEW), one.count(MAYBE)
    parts = [f"{new:,} new"] if new else []
    parts += [f"{maybe:,} that may be new"] if maybe else []
    gone = one.gone
    line = ", ".join(parts) or "Nothing new"
    line += f". {plural(one.total, 'row')} on it now"
    if look.starts:
        line = f"{plural(one.total, 'row')} on it now"
    line += f", and {gone:,} {verb(gone, 'is', 'are')} no longer on it." if gone and not look.starts else "."
    notes = []
    for c in one.checks:
        before = f"{c.client}: " if look.across else ""
        earlier = c.prior["to_say"] if c.prior and not c.problem else ""
        said = [c.to_say or earlier] if not look.starts else []
        notes += [before + words for words in [*c.notes, *said] if words]
    if look.starts and one.without:
        n = len(one.without)
        notes.append(
            f"{plural(n, 'client')} {verb(n, 'does', 'do')}n't have the licence it needs, so it isn't checked."
        )
    bad = [c for c in one.checks if c.problem]
    if bad:
        who = f" for {listed(sorted((c.client for c in bad), key=str.casefold))}" if look.across else ""
        notes.append(f"It couldn't be checked{who} this time. Anything new comes with the next email that could.")
    return ShownList(
        one.view.name,
        one.view.report_title,
        url_of(link, look, schedule, one.view, one.file),
        one.total,
        one.since,
        line,
        [] if look.starts else _shown_tables(one, look.across),
        notes,
    )


def subject_of(look: Look) -> str:
    """How much is new and on which list, without a name from any of its rows."""
    if look.starts:
        lists = [one for one in look.lists if any(c.started for c in one.checks)]
        what = lists[0].view.name if len(lists) == 1 else plural(len(lists), "list")
        return f"You'll hear what's new: {what} · {look.who}"
    lists = [one for one in look.lists if any(c.news for c in one.checks)]
    new, maybe = sum(one.count(NEW) for one in lists), sum(one.count(MAYBE) for one in lists)
    much = f"{new:,} new" if new else f"{maybe:,} to look at"
    return f"{much} on {lists[0].view.name if len(lists) == 1 else plural(len(lists), 'list')} · {look.who}"


def build(app, conn, schedule, contacts, look: Look, *, attach: bool = True) -> delivery.Built:
    """The email for what was found: the first one, which only says how many rows each list has, or what's new."""
    subject = subject_of(look)
    base = delivery._cfg(app).base_url
    shown: list[ShownList] = []

    def lists(link) -> list[ShownList]:
        shown[:] = [_list_shown(look, one, link, schedule) for one in look.lists if one.checks]
        return shown

    files, attachments = [], []
    if not look.starts:
        brand = branding.load(conn)
        pdf, links = pdf_choice.emailed(schedule), delivery.nobody_there(contacts)
        for one in look.lists:
            if not any(c.news for c in one.checks):
                continue
            stem = delivery.view_stem(one.view, look.who)
            files += [(one.view.title, name) for _, name in delivery.view_plan(one.view, stem)]
            if attach:
                attachments += delivery.view_files(app, conn, one.file, one.view, stem, brand, pdf, links)
    message = schedule["message"]
    if not look.across:
        message = delivery.fill_placeholders(message, look.who, "")
    look_, inline = delivery.email_brand(conn)
    often = delivery.describe(schedule)
    links = reach.links_open(delivery._cfg(app), contacts)
    html = delivery.render(
        app,
        "emails/new_rows.html",
        subject=subject,
        look=look,
        lists=lists,
        message=message,
        files=files,
        links=links,
        often=often[:1].lower() + often[1:],
        base_url=base,
        **look_,
    )
    lines = [subject, ""]
    lines += [message, ""] if message else []
    for one in shown:
        lines += [f"{one.name} ({one.report})", f"  {one.since + ': ' if one.since else ''}{numerals.text(one.line)}"]
        for table in one.tables:
            for title, rows in ((table.title, table.new), (f"{table.title}: may be new", table.maybe)):
                if rows:
                    lines += ["", f"  {title}"]
                for row in rows:
                    facts = "; ".join(f"{name}: {value}" for name, value in row.facts)
                    client = f"{row.client}: " if row.client else ""
                    lines.append(f"  - {client}{row.name}{f' ({facts})' if facts else ''}")
            if table.more:
                lines.append(f"  And {table.more:,} more in the attached file.")
        lines += [f"  {note}" for note in one.notes]
        lines += [f"  {one.url}", ""] if links else [""]
    if files:
        lines += ["Attached:"] + [f"  {name} ({title})" for title, name in files]
    to, bcc = delivery.split_recipients(contacts)
    email = Email(
        to=to, bcc=bcc, subject=subject, text="\n".join(lines), html=html, attachments=attachments, inline=inline
    )
    return delivery.Built(email, [name for _, name in files], list(dict.fromkeys(title for title, _ in files)))


# -- When a list can't be checked ------------------------------------------------------------------------


def overdue(look: Look, now: datetime) -> list[Check]:
    """The lists that couldn't be checked now, haven't been for days, and nobody has been told about."""
    return [
        c
        for c in look.checks
        if c.problem
        and not (c.prior and c.prior["told_at"])
        and now - parse_iso(c.unchecked_since(now)) > new_rows.OVERDUE
    ]


def tell_team(app, conn, vault, schedule, contacts, look: Look, now: datetime, once_key: str) -> None:
    """One short email to the team's people on this one, for lists nobody has been able to check for days. It isn't said
    again until a check has worked. The client's own contacts never get it, and Emailed reports always shows it."""
    team = [c["email"] for c in contacts if c["tenant_id"] is None]
    bad = overdue(look, now)
    if not bad or not team:
        return
    names = {one.view.id: one.view.name for one in look.lists}
    rows = [(names[c.view_id], c.client, f"Not checked since {day(c.unchecked_since(now))}. {c.problem}.") for c in bad]
    subject = f"Couldn't be checked: {rows[0][0] if len(names) == 1 else plural(len(names), 'list')} · {look.who}"
    brand, inline = delivery.email_brand(conn)
    html = delivery.render(
        app, "emails/not_checked.html", subject=subject, rows=rows[:ROWS], more=len(rows[ROWS:]), **brand
    )
    lines = ["These lists couldn't be checked for anything new, so no email has gone about them.", ""]
    lines += [f"  {name}, {client}: {why}" for name, client, why in rows[:ROWS]]
    if rows[ROWS:]:
        lines.append(f"  And {len(rows) - ROWS:,} more, on Emailed reports.")
    lines += ["", "Nothing is lost: the next check that works has everything new since the last good one."]
    ts = now.strftime(ISO)

    def told(error: str | None) -> None:
        if error is None:
            conn.executemany(
                "UPDATE view_checks SET told_at = ? WHERE view_id = ? AND tenant_id = ?",
                [(ts, c.view_id, c.tenant_id) for c in bad],
            )

    email = Email(to=team, subject=subject, text="\n".join(lines), html=html, inline=inline)
    delivery.send_team(conn, vault, email, once_key, schedule["tenant_id"], also=told)


# -- Sending ----------------------------------------------------------------------------------------------


def covers(conn, schedule) -> list[int]:
    """The clients whose starting points the email keeps: a paused one's too, for when it's back."""
    if schedule["kind"] == "report":
        return [schedule["tenant_id"]]
    if schedule["group_id"]:
        members = conn.execute("SELECT tenant_id FROM tenant_group_members WHERE group_id = ?", (schedule["group_id"],))
        return [r[0] for r in members]
    return [r[0] for r in conn.execute("SELECT id FROM tenants")]


def send(app, conn, vault, schedule, *, trigger: str, user: str | None, now: datetime, on_sent=None) -> str | None:
    """Look at the email's lists and send what's new. Returns an error, ``NothingSent`` when there was nothing to send,
    or None. ``delivery.send_schedule`` calls it once it knows the email may go."""
    period, _due = delivery.schedule_slot(schedule, delivery._cfg(app).timezone, now)
    contacts, left = delivery.who_gets(conn, schedule)
    tenant = store.get_tenant(conn, schedule["tenant_id"]) if schedule["tenant_id"] else None
    key = delivery.send_key(schedule, period)
    look, built, out = None, None, None
    if once.state(conn, key) != once.STARTED:  # one a worker handed over before it stopped may have arrived
        try:
            if left and not contacts:
                raise MailError(delivery.mail_access.nobody_left(left))
            look = take(conn, vault, schedule, contacts, now, delivery._cfg(app).timezone)
            built = build(app, conn, schedule, contacts, look) if look.sends else None
        except MailError as exc:
            out = delivery.Outcome(error=str(exc))
        except Exception as exc:  # a report bug must not stop other emails
            log.exception("Looking for new rows failed")
            out = delivery.Outcome(error=f"Couldn't build the email: {type(exc).__name__}: {exc}")

    def keep(said: bool) -> None:
        # Only the timer says a list couldn't be checked: somebody pressing Send now twice has nothing newer to compare.
        worth = [c for c in look.checks if not c.problem or trigger == "schedule"]
        new_rows.save(conn, worth, now, said=said)
        for one in look.lists:
            new_rows.drop(conn, one.view.id, one.without)
        new_rows.forget(conn, schedule["id"], covers(conn, schedule))

    if look is not None and out is None and built is None:

        def quiet() -> None:
            keep(said=False)
            _period_done(conn, schedule, period, trigger)
            if on_sent is not None:
                on_sent()

        delivery._recorded(conn, quiet)
    else:
        out = out or delivery._attempt(conn, vault, lambda: built, schedule["kind"], key, schedule["tenant_id"])

        def write() -> None:
            delivery._after_send(
                conn,
                schedule,
                out,
                period=period,
                trigger=trigger,
                user=user,
                now=now,
                fallback=delivery.schedule_titles(schedule, conn)[0],
                archive=_for_history(look, built.email, contacts) if out.error is None and tenant else None,
                tenant=tenant,
                contacts=contacts,
                left=left,
            )
            once.forget(conn, key)
            if out.error is None:
                keep(said=True)
                if on_sent is not None:
                    on_sent()

        delivery._recorded(conn, write)
    if look is not None and trigger == "schedule" and (out is None or out.error is None):
        try:
            tell_team(app, conn, vault, schedule, contacts, look, now, f"unchecked:{schedule['id']}:{period}")
        except Exception:  # what was new has gone and is recorded
            log.exception("Telling the team about lists that couldn't be checked failed")
    return out.error if out is not None else look.nothing


def _for_history(look: Look, email: Email, contacts) -> Email | None:
    """The email with the files that Report history keeps. The client's people open that page too, so a list of findings
    that went to the team alone isn't kept: it has the checks the client isn't shown."""
    ours = set()
    if all(c["tenant_id"] is None for c in contacts):
        for one in look.lists:
            if new_rows.of_findings(one.view.report_key):
                ours |= {name for _, name in delivery.view_plan(one.view, delivery.view_stem(one.view, look.who))}
    kept = [a for a in email.attachments if a[0] not in ours]
    return replace(email, attachments=kept) if kept else None


def _period_done(conn, schedule, period: str, trigger: str) -> None:
    """Nothing to send counts as this send time's email. A failure from before is over, and nothing says it was sent."""
    last = schedule["last_period"]
    done = last if trigger != "schedule" and delivery.period_done(last, period) else period
    conn.execute(
        "UPDATE email_schedules SET last_period = ?, attempts = 0, retry_at = NULL,"
        " last_status = CASE WHEN last_status = 'failed' THEN NULL ELSE last_status END WHERE id = ?",
        (done, schedule["id"]),
    )
