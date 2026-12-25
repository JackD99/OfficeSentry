"""Phishing simulations and training: what each simulated phish caught, who keeps falling for them, and who still
has training to finish.

Reads what ``collectors/phishing_training.py`` stores (through ``phishing``) with the people in Users, so nothing
here calls Microsoft. People who have left count in a simulation's own figures, but aren't listed as needing
training or a talk.
"""

from __future__ import annotations

from datetime import datetime

from .. import clouds, phishing
from ..devices import iso_day
from ..permission_batch import waiting_text
from ..snapshot import TenantSnapshot
from ..text import day, plural, verb
from .data_reports import Chart, DataReport, Rows, Section, Tile, metric_trend
from .registry import report
from .set_aside import NoLicence

SIMULATIONS = "Simulations"
KEEP_FALLING = "People who keep falling for simulations"
TO_DO = "Training still to do"
EVERYONE = "Everyone tested"
NOT_COLLECTED = (
    'Phishing simulations haven\'t been collected yet. Refresh "Phishing simulations and training" on the client page.'
)
UNLICENSED = NoLicence(
    "Phishing simulations come from Microsoft Defender's Attack simulation training, which needs Defender for Office "
    "365 Plan 2 (included in Microsoft 365 E5). This tenant doesn't have it."
)
FAILED = "Phishing simulations couldn't be read; see the Phishing simulations and training collection's log."
NOT_READ = "Not read"


def _percent(part: int, whole: int) -> str:
    share = phishing.share(part, whole)
    return "" if share is None else f"{share:g}%"


def _simulations(ran: list[dict]) -> Section:
    table = Section(
        SIMULATIONS,
        ["Simulation", "Sent", "Technique", "People", "Clicked", "Fell for it", "Share who fell", "Reported", "State"],
        intro="Phishing simulations of the last 12 months, newest first. Clicked is following the link or opening "
        "the attachment; fell for it is going further, such as typing a password.",
        empty="No phishing simulations in the last 12 months.",
        chart=Chart(
            "Simulation",
            ("Fell for it",),
            total="People",
            rest="Didn't",
            title="How many fell for each",
            tones=("bad",),
            ranked=False,
            other=False,
        ),
        about=("Simulation", "Sent"),
    )
    for s in ran:
        read = isinstance(s.get("people"), int)
        counts = [s.get(k, 0) if read else NOT_READ for k in ("people", "clicked", "compromised")]
        technique = s.get("technique")
        table.add(
            [
                s.get("name") or "Unnamed simulation",
                iso_day(s.get("launched")),
                phishing.TECHNIQUES.get(technique, "Other") if technique else "",
                *counts,
                _percent(s["compromised"], s["people"]) if read and s["people"] else "",
                s.get("reported", 0) if read else NOT_READ,
                "Still running" if s.get("status") == "running" else "Finished",
            ]
        )
    return table


def _keep_falling(people: list[phishing.Person]) -> Section:
    table = Section(
        KEEP_FALLING,
        ["Person", "Email", "Times caught", "Fell for, last 12 months", "Last fell for one", "Training"],
        intro="Caught by two or more simulations. Talk to them, and check their account has phishing-resistant MFA. "
        "Times caught is Microsoft's count over every simulation it has run here.",
        empty="Nobody has fallen for more than one.",
        about=("Email",),
    )
    for p in sorted(people, key=lambda p: (-max(p.repeat, p.fell), p.label.lower())):
        table.add(
            [p.name, p.email, max(p.repeat, p.fell), p.fell, iso_day(p.last_fell), p.training],
            "low" if p.trainings and not p.to_do else "medium",
        )
    return table


def _to_do(people: list[phishing.Person]) -> Section:
    table = Section(
        TO_DO,
        ["Person", "Email", "Training", "Status", "Assigned"],
        intro="Training people were given after a simulation and haven't finished, oldest first.",
        empty="No training is waiting to be done.",
        about=("Email", "Training"),
    )
    rows = [(p, t) for p in people for t in p.to_do]
    for p, t in sorted(rows, key=lambda r: (iso_day(r[1].get("assigned")) or "9999", r[0].label.lower())):
        status = t.get("status")
        table.add(
            [
                p.name,
                p.email,
                t.get("name") or "Unnamed training",
                phishing.TRAINING_STATUS.get(status, "Not known"),
                iso_day(t.get("assigned")),
            ],
            "medium" if p.keeps_falling or status == "overdue" else "low",
        )
    return table


def _everyone(people: list[phishing.Person]) -> Section:
    table = Section(
        EVERYONE,
        ["Person", "Email", "Simulations", "Clicked", "Fell for", "Reported", "Training", "Account"],
        intro="Everyone sent a simulation in the last 12 months, the ones who fell for most first.",
        empty="Nobody was sent one.",
        about=("Email",),
    )
    tested = [p for p in people if p.sent]
    for p in sorted(tested, key=lambda p: (-p.fell, -p.clicked, p.label.lower())):
        table.add([p.name, p.email, p.sent, p.clicked, p.fell, p.reported, p.training, "Left" if p.left else "Active"])
    return table


@report(
    "phishing-training",
    "Phishing simulations and training",
    "What each phishing simulation caught, who keeps falling for them, and who still has training to finish.",
    ("phishing_training", "users"),
    group="email",
    order=72,
    uses=("insurance",),
    keywords="attack simulation training phish simulated phishing test awareness clicked compromised reported repeat "
    "offenders knowbe4 defender plan 2 staff security training",
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why := clouds.missing(clouds.of(snap.tenant), phishing.COLLECTOR):
        out.unavailable = why
        return
    status = phishing.status(snap)
    if status is None:
        out.unavailable = NOT_COLLECTED
        return
    state = status.get("state")
    if state == "waiting":
        out.unavailable = waiting_text(snap.tenant["name"], [phishing.PERMISSION])
        return
    if state == "unlicensed":
        out.unavailable = UNLICENSED
        return
    if state != "read":
        out.unavailable = FAILED
        return

    out.parts = {part: status.get(part) for part in (phishing.RESULTS, phishing.REPEAT, phishing.TRAINING)}
    failed = {part for part, read in out.parts.items() if read != "read"}
    ran = phishing.simulations(snap)
    people = phishing.people(snap)
    here = [p for p in people if not p.left]
    falling = [p for p in here if p.keeps_falling]
    read = [s for s in ran if s.get("people")]
    sent = sum(s["people"] for s in read)
    fell, reported = (sum(s.get(k, 0) for s in read) for k in ("compromised", "reported"))
    given = [t for p in here for t in p.trainings]
    left = sum(len(p.to_do) for p in here)

    out.sections = [_simulations(ran), _keep_falling(falling), _to_do(here), _everyone(people)]
    out.tiles = [
        Tile(
            "Simulations",
            status["total"] if isinstance(status.get("total"), int) else len(ran),
            f"In the last 12 months, the last on {day(iso_day(ran[0]['launched']))}"
            if ran
            else "None in the last 12 months",
            None if ran else "warn",
            Rows(SIMULATIONS),
        ),
        Tile(
            "Fell for one",
            _percent(fell, sent) or "Not known",
            f"{fell} of {plural(sent, 'simulated email')}" if sent else "Nobody has been tested",
            None,
            Rows(SIMULATIONS),
            trend=metric_trend(snap, "phishing.compromised_pct", now, lambda v: f"{v:g}%"),
        ),
        Tile(
            "Reported one",
            _percent(reported, sent) or "Not known",
            f"{reported} of {plural(sent, 'simulated email')}" if sent else "Nobody has been tested",
            None,
            Rows(SIMULATIONS),
            trend=metric_trend(snap, "phishing.reported_pct", now, lambda v: f"{v:g}%"),
        ),
        Tile(
            "Keep falling for them",
            len(falling),
            "Caught by two or more",
            "warn" if falling else "ok" if sent else None,
            Rows(KEEP_FALLING),
        ),
        Tile(
            "Training to finish",
            NOT_READ if phishing.TRAINING in failed else left,
            f"{len(given) - left} of {plural(len(given), 'course')} finished" if given else "No training assigned",
            None if phishing.TRAINING in failed else "warn" if left else "ok" if given else None,
            Rows(TO_DO),
        ),
    ]
    if phishing.RESULTS in failed:
        out.notes.append("Who fell for each simulation couldn't be read this time, so those figures are missing.")
    elif status.get("unread"):
        n = status["unread"]
        out.notes.append(
            f"The results of {plural(n, 'simulation')} couldn't be read this time and {verb(n, 'is', 'are')}n't in "
            "the figures."
        )
    if phishing.REPEAT in failed:
        out.notes.append(
            "Microsoft's list of repeat offenders couldn't be read, so only people caught twice in the last 12 months "
            "are listed as falling for them again."
        )
    if phishing.TRAINING in failed:
        out.notes.append("Training couldn't be read this time, so who has finished theirs isn't known.")
    total = status.get("total")
    if isinstance(total, int) and total > len(ran):
        out.notes.append(f"{total} simulations ran in the last 12 months; the newest {len(ran)} are shown.")
    out.footnote = (
        "From Attack simulation training in Microsoft Defender. Training people take elsewhere isn't included. Run "
        "simulations and remind people in the Microsoft Defender portal; Office Sentry only reads the results."
    )
