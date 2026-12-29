"""What the cover of a report for a client's owner says, and the picture on it (``Story``).

A cover is chosen by rule from what the report found, never written for one client. Each rule says a thing only when
the report's own figures bear it out, counts what the picture counts, and gives up (None) otherwise: the cover then
has the report's name and its own first sentence, with no picture (``plain``). So a cover can say less than the report
does, and never more.
"""

from __future__ import annotations

from collections.abc import Callable

from ..checks.base import RuleResult
from . import cover_pictures as pictures
from .papers.model import Story, number


def plain(title: str, deck: str, inside: str = "") -> Story:
    return Story(title, deck, None, inside)


INSIDE = {"critical": "What needs fixing now", "high": "What to close next", "ok": "Where things stand"}


# -- The monthly review: one rule for each check that can lead it ---------------------------------------------------


def _admins_without_a_step(r: RuleResult) -> Story | None:
    # An admin whose registration Microsoft doesn't give is a finding here too, and isn't one of these.
    n = sum(1 for f in r.findings if f.severity == "critical")
    if not n:
        return None
    unknown = len(r.findings) - n
    also = f" Microsoft didn't say whether {number(unknown).lower()} more {'has' if unknown == 1 else 'have'} one."
    return Story(
        "An unprotected administrator" if n == 1 else f"{number(n)} unprotected administrators",
        (
            "An administrator's account has no second step at sign-in, only a password."
            if n == 1
            else f"{number(n)} administrators' accounts have no second step at sign-in, only a password."
        )
        + (also if unknown else ""),
        lambda ink: pictures.doors(ink, n),
        "A password isn't enough",
    )


def _people_without_a_step(r: RuleResult) -> Story | None:
    n = len(r.findings)
    return Story(
        f"{n:,} without a second step",
        f"{number(n)} {'person has' if n == 1 else 'people have'} no second step at sign-in, only a password.",
        pictures.keys,
        "A password isn't enough",
    )


def _guest_admins(r: RuleResult) -> Story | None:
    return Story(
        "An outside administrator" if len(r.findings) == 1 else "Outside administrators",
        "Somebody outside your organisation has administrator rights in your Microsoft 365."
        if len(r.findings) == 1
        else f"{number(len(r.findings))} accounts from outside your organisation have administrator rights.",
        pictures.keys,
        "Who outside has control",
    )


def _forwarding(r: RuleResult) -> Story | None:
    return Story(
        "Email leaving the company",
        "Mail is being passed on to addresses outside.",
        pictures.post,
        "Where your mail goes",
    )


def _windows(r: RuleResult) -> Story | None:
    n = len(r.findings)
    return Story(
        "Running out of updates",
        f"{number(n)} Windows {'computer has' if n == 1 else 'computers have'} lost security updates, or soon will.",
        lambda ink: pictures.laptops(ink, min(n, 9)),
        "Computers past their date",
    )


def _encryption(r: RuleResult) -> Story | None:
    n = len(r.findings)
    return Story(
        f"{n:,} unencrypted {'computer' if n == 1 else 'computers'}",
        f"{number(n)} {'computer keeps' if n == 1 else 'computers keep'} what's on {'it' if n == 1 else 'them'} "
        "without encryption, so whoever finds one could read it.",
        lambda ink: pictures.laptops(ink, min(n, 9)),
        "What a lost laptop gives away",
    )


BY_CHECK: dict[str, Callable[[RuleResult], Story | None]] = {
    "admin_mfa": _admins_without_a_step,
    "users_mfa_registered": _people_without_a_step,
    "guest_admins": _guest_admins,
    "external_forwarding": _forwarding,
    "mail_rule_external_copy": _forwarding,
    "supported_windows": _windows,
    "device_encryption": _encryption,
}


def review(report, asked, verdict) -> Story:
    """The monthly review's cover: about the first decision it asks for, when that's a serious one, or the most urgent
    problem it found. A month with nothing serious says so only when nothing was left out of the copy."""
    failing = {r.key: r for r in report.failing}
    lead = next((d.check for d in asked.lead if d.check in failing), None) if asked else None
    first = failing.get(lead) or next(iter(report.failing), None)
    if first is not None and first.severity in ("critical", "high") and (rule := BY_CHECK.get(first.key)):
        if story := rule(first):
            return story
    if verdict.tone == "ok" and not verdict.left_out:
        return Story("Nothing urgent", verdict.headline, lambda ink: pictures.doors(ink, 0), "A good month")
    return plain(report.title, verdict.headline, INSIDE.get(verdict.tone, "Where things stand"))
