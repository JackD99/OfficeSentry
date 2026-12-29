"""What *Copy for a ticket* copies from a person's page, their leaver checklist, and a device's, mailbox's, group's or
site's page: plain text that makes sense in a PSA ticket without the page beside it. Who or what it is, the client,
what's wrong, what to do, and when the data was read. A finding's own text is ``finding_sheet.Sheet.ticket``, and this
follows its form.

It's written from the page already built for whoever is reading (``Profile``, ``ObjectPage``) and says nothing the page
doesn't, apart from the steps to fix a finding the page lists, which that finding's own sheet gives. So what somebody
can't open is never in what they copy, and the text says something was left out: whoever reads the ticket can't tell
who copied it. Names come from the client's tenant, so every line is kept to one line and can't add a step of its own.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from ..checks import RULES
from ..collectors import REGISTRY
from ..findings import judge
from ..formatting import day, when
from ..licences import last_sign_in
from ..snapshot import TenantSnapshot
from ..text import one_line, plural
from .finding_sheet import _plain
from .findings_report import is_accepted
from .object_page import ObjectPage
from .profile.base import CLOSED, FINDINGS_CLOSED, Attention, Part, Profile
from .profile.leavers import LEAVER_COLLECTORS

LEFT_OUT = CLOSED.replace("opened", "copied")
NO_FINDINGS = FINDINGS_CLOSED.replace("downloaded", "copied")


def _sentence(text: str) -> str:
    text = one_line(text)
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _fact(label: str, value: object) -> str:
    return f"{label}: {one_line(_plain(value))}"


def _read(times: Iterable[str | None]) -> str:
    """When the data behind it was read: one time, or the first and last day when it wasn't all read together."""
    read = sorted(at for at in times if at)
    if not read:
        return "Source: Office Sentry"
    first, last = day(read[0]), day(read[-1])
    return "Source: Office Sentry, collected " + (when(read[-1]) if first == last else f"between {first} and {last}")


def _title(client: str, name: str, attention: list[Attention], found: list[dict]) -> str:
    """The client, then who or what it is, then the one thing that's wrong or how many there are."""
    about = f"{one_line(client)}: {one_line(name)}"
    if len(attention) == 1:
        return f"{about}: {one_line(attention[0].text)}"
    if attention:
        return f"{about}, {len(attention)} things need attention"
    return f"{about}, {plural(len(found), 'open finding')}" if found else about


def _attention(a: Attention) -> str:
    """A line of Needs attention, with what the page puts beside it: the report that says it, and what to
    do unless its findings say how to fix them."""
    said = _sentence(f"{a.report}: {a.text}" if a.report else a.text)
    return f"{said} {_sentence(a.says_more)}" if a.says_more and not a.findings else said


def _wrong(conn, page: Profile | ObjectPage, now: datetime) -> list[str]:
    """What the page lists as needing attention, the open findings that aren't said there, and how to fix a finding."""
    lines = []
    accepted = [f for f in page.findings or [] if is_accepted(f, now)]
    found = [f for f in page.findings or [] if f not in accepted]
    fixes = _fixes(conn, page.tenant, found, now) if found else {}

    def open_since(findings: Iterable[dict]) -> str:
        return f" Since {day(min(f['first_seen'] for f in findings))}."

    def fix(findings: Iterable[dict]) -> list[str]:
        return [f"   To fix: {fixes[f['id']]}" for f in findings if f["id"] in fixes]

    if page.attention:
        lines.append("Needs attention:")
        for n, a in enumerate(page.attention, 1):
            same = [f for f in a.findings if f in found]
            lines.append(f"{n}. {a.severity.capitalize()}: {_attention(a)}{open_since(same) if same else ''}")
            lines += fix(same)
    elif not (page.closed or page.cut):
        lines.append("Nothing needs attention in the data collected.")

    said = [f["id"] for a in page.attention for f in a.findings]
    if rest := [f for f in found if f["id"] not in said]:
        lines.append("Open findings:")
        for n, f in enumerate(rest, 1):
            detail = f["detail"] or f["title"]
            lines.append(f"{n}. {f['severity'].capitalize()}: {_sentence(detail)}{open_since([f])}")
            lines += fix([f])
    if accepted:
        lines.append(f"Not listed: {plural(len(accepted), 'accepted risk')}.")
    if page.findings is None:
        lines.append(NO_FINDINGS)
    return lines


def _fixes(conn, tenant, found: list[dict], now: datetime) -> dict[int, str]:
    """What each check recommends, as its finding's sheet gives it, by finding: under the last of those with the same
    check, so it's said once."""
    rules = {r.key: r for r in RULES}
    last = {f["rule_key"]: f["id"] for f in found if f["rule_key"] in rules}
    snap = TenantSnapshot(conn, tenant)
    told = {r.key: r.recommendation for r in judge(snap, now, only=set(last))} if last and snap.runs else {}
    return {fid: one_line(told.get(key) or rules[key].recommendation) for key, fid in last.items()}


def _ends(
    page: Profile | ObjectPage, times: Iterable[str | None], link: str, without: tuple[str, ...] = ()
) -> list[str]:
    """What the text can't speak for, when the data was read, and the page it's from. ``without`` names parts of the
    page the text says nothing about."""
    lines = []
    if unread := [p.title for p in page.parts if p.unavailable and not p.left_out and p.key not in without]:
        lines.append(f"Not checked: {', '.join(unread)}.")
    if page.closed or (page.cut and not page.attention):
        lines.append(LEFT_OUT)
    lines.append(_read(times))
    if link:
        lines.append(f"Link: {link}")
    return lines


def _open(page: Profile | ObjectPage, now: datetime) -> list[dict]:
    return [f for f in page.findings or [] if not is_accepted(f, now)]


def checklist(profile: Profile) -> Part | None:
    """The leaver checklist on a person's page, when it's there and could be built."""
    return next((p for p in profile.parts if p.key == "reclaim" and not p.unavailable), None)


def person(conn, profile: Profile, link: str = "", leaver: bool = True) -> str:
    """The summary of one account. Without ``leaver`` it leaves out the leaver checklist and record, which are
    on the page of somebody whose leaving date is set: a ticket the client reads would say that they're leaving."""
    without = () if leaver else ("reclaim", "leaver-record")
    now = profile.generated_at
    lines = [_title(profile.tenant["name"], profile.name, profile.attention, _open(profile, now))]
    lines.append(_fact("Account", profile.upn or profile.name))
    if profile.stolen:
        lines += profile.stolen.lines()
    last = last_sign_in(profile.user)
    for tile in profile.tiles:
        if tile.part == "attention":
            continue
        foot = f"last sign-in {day(last)}" if tile.label == "Sign-in" and last else tile.foot
        lines.append(_fact(tile.label, f"{_plain(tile.value)}{f' ({foot})' if foot else ''}"))
    lines += _wrong(conn, profile, now)
    if leaver and (left := checklist(profile)) and left.tables:
        lines.append(f"{left.title}: {left.summary}. The leaver checklist on the page lists them.")
    lines += _ends(profile, (at for _, at in profile.sources), link, without)
    return "\n".join(lines)


def thing(conn, page: ObjectPage, link: str = "") -> str:
    """The summary of one device, mailbox, group or site."""
    now = page.generated_at
    lines = [_title(page.tenant["name"], page.name, page.attention, _open(page, now))]
    if page.subtitle and page.subtitle != page.name:
        lines.append(_fact(page.kind.capitalize(), f"{page.name}, {page.subtitle}"))
    lines += [_fact(label, value) for label, value in page.about if _plain(value) not in (page.subtitle, page.name, "")]
    lines += [_fact(tile.label, tile.value) for tile in page.tiles if tile.part != "attention"]
    lines += _wrong(conn, page, now)
    lines += _ends(page, (at for _, at in page.sources), link)
    return "\n".join(lines)


def row(tenant, report, details, link: str, sign_ins=None) -> str:
    """One row of a report, opened (``rows.Details``): everything its table says, the newest sign-ins behind it
    (``row_sign_ins.SignIns``) and where to find it."""
    lines = [
        f"{one_line(tenant['name'])}: {one_line(str(details.name))}",
        _fact("From", f"{report.title}, {details.table}"),
    ]
    if details.flag:
        lines.append(_fact("Severity", details.flag.capitalize()))
    for label, value in details.facts:
        if str(value).strip() not in ("", str(details.name)):
            lines.append(_fact(label, value))
    lines += [f"{label}: {_sentence(str(value))}" for label, value in details.notes]
    if sign_ins:
        more = (
            f", the newest {len(sign_ins.newest)} of {sign_ins.count:,}"
            if sign_ins.count > len(sign_ins.newest)
            else ""
        )
        lines.append(f"{sign_ins.title}{more}:")
        for s in sign_ins.newest:
            lines.append("- " + one_line(", ".join(filter(None, (s.when, s.who, s.app, *s.details, s.result)))))
    lines += [_read(at for _, at in report.sources), f"Link: {link}"]
    return "\n".join(lines)


def leaver(conn, profile: Profile, link: str = "") -> str:
    """Every step of the leaver checklist, to tick off. Empty when the page doesn't have it."""
    part = checklist(profile)
    if part is None:
        return ""
    lines = [f"{one_line(profile.tenant['name'])}: Leaver checklist for {one_line(profile.name)}"]
    if part.tables:
        lines[0] += f", {part.summary}"
    lines.append(_fact("Account", profile.upn or profile.name))
    lines.append(_fact("Sign-in", "Still allowed" if profile.user.get("accountEnabled") else "Blocked"))
    lines += [_fact(label, value) for label, value in part.facts]
    if not part.tables:
        lines.append(part.empty)
    for table in part.tables:
        for area, left, todo in table.rows:
            lines.append(f"- [ ] {one_line(_plain(area))}: {_sentence(_plain(left))} {_sentence(_plain(todo))}")
    lines.append(part.note.replace(CLOSED, LEFT_OUT))
    snap = TenantSnapshot(conn, profile.tenant)
    lines.append(_read(snap.last_read(c) for c in LEAVER_COLLECTORS if c in REGISTRY))
    if link:
        lines.append(f"Link: {link}")
    return "\n".join(lines)
