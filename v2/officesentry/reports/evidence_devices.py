"""What packs say about antivirus, supported software and updates, from the Laptop protection and Software weaknesses
data.

That data covers some of what each question asks: Windows computers in Intune, and devices Defender for Endpoint
protects. So a problem found there is a real No or Partly, but nothing found is a Yes only when there's nothing else to
ask about. Otherwise what was seen is written into the answer, and the rest is left for the engineer. An update can be
seen waiting, never when one was installed, so nothing here says whether 14 days was met.

Each answer starts from a check's result. Without it (not collected, not licensed, out of date, or kept from a client
who wasn't given the report behind it), the answer says only which report to look in.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import UTC, datetime

from .. import devices, laptops, weaknesses
from ..checks import RuleResult
from ..checks.antivirus import computers
from ..checks.software import ended, looked_at, software_name, systems, updates_waiting
from ..snapshot import TenantSnapshot
from ..text import counted, listed, plural, verb
from .evidence_base import NO, NOT_KNOWN, PARTLY, YES, Answer, Question, Seen, Source, _sentence, lead

IN_PART = "Microsoft 365 can't show all of this."
# Where to look for the part Office Sentry does read. A client may not have the licence or the permission, so each
# says both.
WHERE = "Where the client's licences and permissions allow, the"
ANTIVIRUS = (
    f"{WHERE} Laptop protection report shows whether Microsoft Defender Antivirus is on and up to date on Windows "
    "computers in Intune. Check phones, Macs, servers and any other antivirus product yourself."
)
APPS = f"{WHERE} Installed apps report lists the apps Intune has found on devices, and their versions."
SUPPORTED_APPS = f"{APPS} The Software weaknesses report says which software is no longer supported."
APP_UPDATES = (
    f"{WHERE} Software weaknesses report lists the updates still to install. Office Sentry can't see when an update "
    "was installed."
)
NAMED = 5  # pieces of software named before "and N more"


# The check each answer starts from: a copy without the check leaves out what the data shows.
CHECKS = {
    "anti_malware": "antivirus_on",
    "patching_14_days": "software_attacks",
    "software_supported": "software_supported",
    "app_updates": "software_attacks",
}
LEFT_OUT = "This copy leaves out what the Microsoft 365 data shows here. Ask your IT provider for it."


def leave_out(answers: list[Answer], held_back: Collection[str]) -> list[Answer]:
    """Say on each answer that it's left out of this copy, whatever the data shows and whether or not there is any: a
    copy that said nothing would look complete, and one that said it only for a problem would give that away."""
    for a in answers:
        if CHECKS.get(a.key) in held_back:
            a.left_out, a.why, a.as_of = True, LEFT_OUT, None
    return answers


def _unanswered(r: RuleResult | None, where: str) -> str:
    """Why there's no answer from the data: the check's own reason, when it has one."""
    return f"{IN_PART} {where}" + (f" {_sentence(r.summary)}" if r is not None and r.status == "unavailable" else "")


def _antivirus(snap: TenantSnapshot, results: dict[str, RuleResult]):
    r = results.get("antivirus_on")
    if r is None or r.status == "unavailable":
        return NOT_KNOWN, _unanswered(r, ANTIVIRUS)
    now = datetime.now(UTC)
    pcs = computers(snap, now, scans=False)
    open_ = {f.object_id for f in r.findings}  # without the risks somebody has accepted
    states = {state: [d["_id"] for d, s, _ in pcs if s == state] for state in (laptops.OFF, laptops.OUTDATED)}
    off, old = (len(open_ & set(states[s])) for s in (laptops.OFF, laptops.OUTDATED))
    # Off on most computers, or accepted as a risk: another product, which only the engineer can name.
    other = len(states[laptops.OFF]) - off
    silent = sum(s == laptops.SILENT for _, s, _ in pcs)
    heard, whole = len(pcs) - silent, plural(len(pcs), "Windows computer")
    if off or old:
        wrong = " and ".join(f"{words} {n}" for n, words in ((off, "off on"), (old, "out of date on")) if n)
        why = f"Microsoft Defender Antivirus is {wrong} of {whole} in Intune."
        if other:
            why += f" It's off on {other} more, so say what protects {verb(other, 'it', 'them')} instead."
        if silent:
            why += f" {silent} more {verb(silent, 'has', 'have')} no recent and complete report."
        return (PARTLY if off + old < heard else NO), why
    if other:
        said = f"Microsoft Defender Antivirus is off on {other} of {whole} in Intune"
        ask = f"Say what protects {verb(other, 'it', 'them')} instead"
        return NOT_KNOWN, f"{IN_PART} {said}. {ask}.", Seen(f"{said}.", worry=True)

    good = heard - len(states[laptops.OUTDATED])  # any out of date here are accepted risks
    said = "Microsoft Defender Antivirus is on and up to date on " + (
        f"{'all ' if len(pcs) > 1 else ''}{whole} in Intune" if good == len(pcs) else f"{good} of {whole} in Intune"
    )
    rest, servers = _not_seen(snap, pcs, len(pcs) - good, now)
    if not rest and not servers:
        return YES, f"{said}."
    ask = f"[Say how {listed([*rest, servers or 'any servers'], 9)} are protected]"
    return (
        NOT_KNOWN,
        f"{IN_PART} {said}. It doesn't say about {listed([*rest, servers or 'servers'], 9)}.",
        Seen(f"{said}.", f"{said}. {ask}."),
    )


def _not_seen(snap: TenantSnapshot, pcs: list, others: int, now: datetime) -> tuple[list[str], str]:
    """The devices in use whose antivirus isn't known, counted by kind, and the servers among them."""
    known = {d["_id"] for d, *_ in pcs}
    rest = [d for d in devices.in_use(snap, now) or [] if d["_id"] not in known]
    servers = sum(devices.is_server(d) for d in rest)
    rest = [d for d in rest if not devices.is_server(d)]
    cut = any(snap.runs[c]["truncated"] for c in ("devices", laptops.COLLECTOR) if c in snap.runs)
    pc = sum(devices.is_computer(d) for d in rest)
    phones = len(rest) - pc
    found = [
        words
        for n, words in (
            (others, f"the other {plural(others, 'Windows computer')}"),
            (pc, f"{plural(pc, 'computer')} not covered by this"),
            (phones, plural(phones, "phone, tablet or other device", "phones, tablets and other devices")),
            (cut, "devices beyond those Office Sentry reads at once"),
        )
        if n
    ]
    return found, plural(servers, "server") if servers else ""


def _supported(snap: TenantSnapshot, results: dict[str, RuleResult]):
    """Never a Yes: whether software is licensed can't be seen, nor what's on a device Defender doesn't protect."""
    r = results.get("software_supported")
    if r is None or r.status == "unavailable":
        return NOT_KNOWN, _unanswered(r, SUPPORTED_APPS)
    # Windows has an answer of its own, and part of another program (such as OpenSSL) isn't an application anybody
    # installed or can replace.
    every = [f for f in ended(snap, datetime.now(UTC)) if f.subject not in systems(snap)]
    past = [f.subject for f in every if f.severity != "low"]
    open_ = {f.subject for f in r.findings}  # without the risks somebody has accepted
    if names := [name for name in past if name in open_]:
        n = len(names)
        dates = f"past {verb(n, 'its', 'their')} support date"
        return PARTLY, f"{plural(n, 'application')} {dates}: {listed(names, NAMED)}."
    if past:
        n = len(past)
        why = f"{plural(n, 'application')} past support {verb(n, 'is', 'are')} accepted as a documented risk"
        return NOT_KNOWN, f"{IN_PART} {why}. Say how it's kept apart.", Seen(f"{why}.", worry=True)
    if r.keep:  # there was more than is read at once
        return NOT_KNOWN, _unanswered(r, SUPPORTED_APPS)
    said = f"Microsoft Defender for Endpoint lists no application past its support date {looked_at(snap)}."
    parts = f" Parts of other programs that are: {listed([f.subject for f in every], NAMED)}." if every else ""
    return (
        NOT_KNOWN,
        f"{IN_PART} {said}{parts} It doesn't say what's licensed.",
        Seen(said + parts, f"{said} {SOFTWARE_TEXT}"),
    )


def _every_update(snap: TenantSnapshot, results: dict[str, RuleResult]):
    answer, why, *seen = _updates(snap, results, "piece of software", "pieces of software")
    windows = "Intune shows which Windows version each computer runs (see the supported systems answer)."
    return answer, f"{why} {windows}", *seen


def _app_updates(snap: TenantSnapshot, results: dict[str, RuleResult]):
    return _updates(snap, results, "application", "applications")


def _updates(snap: TenantSnapshot, results: dict[str, RuleResult], one: str, many: str):
    """Never judged: only what's still waiting can be seen. For applications, Windows itself is left out."""
    r = results.get("software_attacks")
    if r is None or r.status == "unavailable":
        return NOT_KNOWN, _unanswered(r, APP_UPDATES)
    unseen = "Office Sentry can't see when an update was installed."
    waiting, on, all_ = updates_waiting(snap, systems_too=many != "applications")
    if not waiting and not all_:
        return NOT_KNOWN, _unanswered(r, APP_UPDATES)
    if not waiting:
        said = f"Microsoft Defender for Endpoint shows no {one} with a critical or high-risk weakness and an update "
        said += f"waiting {looked_at(snap)}."
        return NOT_KNOWN, f"{IN_PART} {said} {unseen}", Seen(said)
    n = len(waiting)
    names = listed([software_name(s) for s in waiting], NAMED)
    said = (
        f"{'' if all_ else 'At least '}{counted(n, one, many)} with a critical or high-risk weakness "
        f"{verb(n, 'has', 'have')} an update waiting, on {counted(on, 'device')}: {names}."
    )
    return NOT_KNOWN, f"{IN_PART} {said} {unseen} Look at these before answering.", Seen(said, worry=True)


ANTIVIRUS_FIX = (
    "Open Laptop protection to see which computers. Turn on real-time protection and keep definitions up to date with "
    "an Intune antivirus policy (Endpoint security > Antivirus)."
)
SOFTWARE_FIX = (
    "Open Software weaknesses to see which devices have it. Move each one to a version its maker still supports, or "
    "remove it."
)
SOFTWARE_TEXT = (
    "All software in use is supported by its vendor and licensed: [browser and version], [anti-malware "
    "product and version], [email application and version] and [office applications and version]. Software "
    "that is no longer supported has been removed[, or runs on a separate sub-set outside the scope]."
)
_WEAKNESSES = Source("Software weaknesses", "software-weaknesses")

QUESTIONS = (
    Question(
        "anti_malware",
        "Are all computers, tablets and phones protected from malware?",
        _antivirus,
        Source("Laptop protection", "laptop-protection"),
        lead(
            "The organisation's devices are protected from malware.",
            "Computers are protected from malware, with gaps.",
            "The organisation's Windows computers aren't protected by Microsoft Defender Antivirus.",
        ),
        "Covers Windows computers in Intune. Add servers, and any other anti-malware product.",
        "All desktops and laptops run [anti-malware product, for example Microsoft Defender Antivirus], which "
        "updates automatically, scans files when they're opened and blocks malicious websites. Tablets and phones "
        "only install apps from the official app stores.",
        collectors=(laptops.COLLECTOR, "devices"),
    ),
    Question(
        "patching_14_days",
        "Are critical and high-risk security updates installed within 14 days of release?",
        _every_update,
        _WEAKNESSES,
        template="Operating system updates install automatically through [Windows Update for Business, Intune update "
        "rings or the RMM tool]. Critical and high-risk updates, including router and firewall firmware, are installed "
        "within 14 days of release, and this is checked [weekly] by [IT provider].",
        collectors=(weaknesses.COLLECTOR,),
    ),
    Question(
        "software_supported",
        "Is every application supported by its vendor and licensed, with unsupported software removed?",
        _supported,
        _WEAKNESSES,
        lead(partly="Applications are supported by their vendors, with exceptions."),
        "Covers devices Microsoft Defender for Endpoint protects. Add the rest, and confirm that software is licensed.",
        SOFTWARE_TEXT,
        collectors=(weaknesses.COLLECTOR,),
    ),
    Question(
        "app_updates",
        "Are critical and high-risk updates for applications installed within 14 days of release?",
        _app_updates,
        _WEAKNESSES,
        template="Applications update automatically where they can (Microsoft 365 Apps, web browsers and [other "
        "software]). Updates that can't install automatically are applied within 14 days of release by [process or "
        "tool].",
        collectors=(weaknesses.COLLECTOR,),
    ),
)
