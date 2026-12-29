"""Conditional Access in practice: what each policy did last month, and who a report-only one would stop.

Conditional Access coverage reads the policies and says whom they're meant for. This reads what happened: Microsoft
says on every sign-in which policies applied and how each came out, and ``collectors/sign_ins.py`` counts them
(``policy_results.py``). It answers the question that keeps a policy in report-only for years: if it were switched on
tomorrow, who couldn't work?
"""

from __future__ import annotations

from datetime import datetime

from .. import coverage, signins
from ..authmethods import mfa_set_up
from ..devices import parse_ts
from ..policy_results import DAYS
from ..snapshot import TenantSnapshot
from ..text import counted, plural, verb
from ..times import ISO, to_the_minute
from ..values import as_count, as_text
from .data_reports import DataReport, Highlight, Rows, Section
from .registry import report
from .set_aside import NoLicence

TRYING = "Report-only policies"
WOULD_STOP = "Who would be stopped"
WOULD_ASK = "Who would be asked for more"
ON = "What the other policies did"
STOPPED = "Who was stopped"
VERDICT = "If switched on"
DID = "What it did"

STOPS, ASKS, UNNOTICED, NOBODY, UNSURE = (
    "Would stop people",
    "Would only ask for more",
    "Nobody would notice",
    "Applied to nobody",
    "Can't tell",
)
DID_STOP, DID_ASK, DID_PASS = "Stopped sign-ins", "Asked for more", "Everyone met it"
NO_LICENCE = "Can't apply (needs Entra ID P2)"

NOT_COLLECTED = 'Sign-ins haven\'t been collected yet. Refresh "Sign-in activity" on the client page.'
NOT_COUNTED = (
    "What each policy did hasn't been counted yet: the last collection of sign-ins was by an older version of Office "
    'Sentry. It\'s counted tonight, or refresh "Sign-in activity" on the client page to have it now.'
)
NO_P1 = NoLicence(
    "There's no sign-in data for this client. What a policy did comes from the Entra ID sign-in log, which needs "
    "Entra ID P1 (included in Microsoft 365 Business Premium, E3 and E5), and so does Conditional Access itself."
)
NO_PERMISSION = (
    "Office Sentry can't read this client's sign-in log. It needs the AuditLog.Read.All permission: open the client "
    "page, send the consent link to the client's Global Admin again and ask them to accept."
)
NOT_TOLD = (
    "Microsoft sent this client's sign-ins without saying which policies applied to them. It leaves that out when an "
    "app can't read policies (Policy.Read.All): open the client page, send the consent link to the client's Global "
    "Admin again and ask them to accept."
)
FOOTNOTE = (
    "From the Entra ID sign-in log. It counts sign-ins where somebody typed or tapped something. Apps also renew "
    "their access in the background, and a policy can stop those too, so try a new policy on a few people first. "
    "Times are UTC."
)


FLAGGED = (
    " Flagged: the policy wants MFA and the person hasn't set it up, so their next sign-in would start with setting "
    "it up."
)


# What to do about each verdict on a report-only policy, in its details.
NEXT = {
    STOPS: "Don't switch it on yet. For each person it would stop, enrol the device, leave them out of the policy, or "
    "agree that they should be stopped.",
    ASKS: "Nobody would be shut out. Before switching it on, tell the people it would ask, and have anybody without "
    "MFA set it up.",
    UNNOTICED: "Everybody it applied to in this time already met it, so nothing here stands in the way of switching it "
    "on.",
    NOBODY: "It hasn't applied to anybody in this time. Check who, and which apps, it's meant for before relying "
    "on it.",
    UNSURE: "Microsoft didn't say how this policy would have come out at every sign-in, so try it on a few "
    "people first.",
    NO_LICENCE: "It needs Entra ID P2, which this client doesn't have, so switching it on would do nothing.",
}


def _rows(snap: TenantSnapshot, kind: str) -> list[dict]:
    return [r for r in snap.objects("sign_ins", kind) or [] if isinstance(r, dict)]


def _list(value) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _people(row: dict, what: str) -> int:
    people = row.get("people")
    return as_count(people.get(what)) if isinstance(people, dict) else 0


def _asks_for(policy: dict) -> str:
    """What a policy wants before it lets somebody in, as Conditional Access coverage words it."""
    grant = policy.get("grantControls") or {}
    strength = (grant.get("authenticationStrength") or {}).get("displayName")
    mfa = strength if strength and strength != "Multifactor authentication" else "MFA"
    names = [mfa if c == "mfa" else coverage.CONTROL_NAMES.get(c, c) for c in sorted(coverage.grants(policy))]
    names += ["Terms of use"] * bool(grant.get("termsOfUse"))
    names += ["Custom control"] * bool(grant.get("customAuthenticationFactors"))
    joined = (" and " if (grant.get("operator") or "").upper() == "AND" else " or ").join(names)
    return joined or ("Session settings" if policy.get("sessionControls") else "Nothing")


def _never_applies(policy: dict, snap: TenantSnapshot) -> bool:
    return bool(coverage.needs_p2(policy)) and snap.capabilities.get("entra_p2") is False


def _on_actions(policy: dict) -> bool:
    """A policy about an action (registering a device or a sign-in method), which Microsoft doesn't try out."""
    return bool(((policy.get("conditions") or {}).get("applications") or {}).get("includeUserActions"))


def _would(row: dict, policy: dict, snap: TenantSnapshot) -> tuple[str, str | None]:
    if _never_applies(policy, snap):
        return NO_LICENCE, "low"
    if _people(row, "wouldStop"):
        return STOPS, "medium"
    if as_count(row.get("untold")) or _on_actions(policy):
        return UNSURE, "low"
    if _people(row, "wouldAsk"):
        return ASKS, None
    return (UNNOTICED, None) if as_count(row.get("wouldMeet")) else (NOBODY, None)


def _did(row: dict, policy: dict, snap: TenantSnapshot) -> tuple[str, str | None]:
    if as_count(row.get("stopped")):
        return DID_STOP, None
    if as_count(row.get("asked")):
        return DID_ASK, None
    if as_count(row.get("met")):
        return DID_PASS, None
    if _never_applies(policy, snap):
        return NO_LICENCE, "low"
    return (UNSURE, "low") if as_count(row.get("untold")) else (NOBODY, None)


@report(
    "ca-in-practice",
    "Conditional Access in practice",
    "What each policy did at last month's sign-ins, and who a report-only policy would stop if it were switched on.",
    ("sign_ins", "conditional_access", "mfa_registration"),
    group="identity",
    order=43,
    keywords="ca policy impact report-only report only what if simulate switch on enforce blocked stopped results "
    "effect rollout insights who would be stopped",
    draws_on=("mfa",),  # who hasn't set up MFA
    alone=True,
    compared=False,
)
def in_practice(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    collected = signins.status(snap)
    if collected is None:
        report.unavailable = NO_P1 if snap.capabilities.get("entra_p1") is False else NOT_COLLECTED
        return
    if not collected.get("available"):
        report.unavailable = NO_PERMISSION if collected.get("reason") == "permission" else NO_P1
        return
    status = (_rows(snap, "sign_in_policy_status") or [None])[0]
    if status is None:
        report.unavailable = NOT_COUNTED
        return
    total, known = as_count(status.get("signIns")), as_count(status.get("known"))
    if total and not known:
        report.unavailable = NOT_TOLD
        return

    policies = {p["_id"]: p for p in snap.objects("conditional_access", "ca_policy") or []}
    results = {as_text(r.get("policy")): r for r in _rows(snap, "sign_in_policy") if as_text(r.get("policy"))}
    names = {k: as_text(r.get("name")) or k for k, r in results.items()}
    names |= {k: coverage.policy_name(p) for k, p in policies.items()}
    days = as_count(status.get("days")) or DAYS
    trying = {k for k, p in policies.items() if p.get("state") == "enabledForReportingButNotEnforced"}
    if not snap.has("conditional_access"):  # only what the sign-ins say
        trying = {k for k, r in results.items() if any(as_count(r.get(w)) for w in ("wouldStop", "wouldAsk"))}

    report.sections = [
        _trying(snap, status, policies, results, names, trying, days),
        *_who_would(snap, policies, names, trying, days, report.may_use("mfa")),
        _others(snap, policies, results, names, days),
        _who_was(snap, names, days),
    ]
    cut = any(as_count(r.get("listed")) < _people(r, "wouldStop") for k, r in results.items() if k in trying)
    _headlines(report, days, cut)
    _notes(report, status, policies, results, names, trying, total, known)
    report.footnote = FOOTNOTE


def _from(policy: dict, status: dict) -> str:
    """From when a policy that applied to nobody was counted: the start, or when it was last changed."""
    changed = parse_ts(policy.get("modifiedDateTime"))
    return max(as_text(status.get("since")), changed.strftime(ISO) if changed else "")


def _trying(snap, status, policies, results, names, trying, days) -> Section:
    table = Section(
        TRYING,
        [
            "Policy",
            VERDICT,
            "People stopped",
            "People asked for more",
            "Counted since",
            "Sign-ins it would stop",
            "Already met it",
            "Failed anyway",
            "Asks for",
            "Last applied (UTC)",
        ],
        intro=f"What would have happened in the last {days} days with each one switched on. Stopped means the person "
        "got in and wouldn't have. Asked for more means they'd have had to do something first, usually MFA. A policy "
        "changed in that time is counted from when it changed.",
        empty="No policy is in report-only."
        if policies or trying
        else "This client has no Conditional Access policies.",
        compare=False,
        optional=("Sign-ins it would stop", "Already met it", "Failed anyway", "Last applied (UTC)"),
        optional_across=("Asks for",),
        meanings={VERDICT: NEXT},
    )
    order = {STOPS: 0, UNSURE: 1, NO_LICENCE: 2, ASKS: 3, UNNOTICED: 4, NOBODY: 5}
    found = []
    for key in trying:
        row, policy = results.get(key) or {}, policies.get(key) or {}
        verdict, flag = _would(row, policy, snap)
        found.append((order[verdict], -_people(row, "wouldStop"), names[key].casefold(), key, verdict, flag))
    for *_, key, verdict, flag in sorted(found, key=lambda f: f[:4]):
        row, policy = results.get(key) or {}, policies.get(key) or {}
        table.add(
            [
                names[key],
                verdict,
                _people(row, "wouldStop"),
                _people(row, "wouldAsk"),
                as_text(row.get("triedFrom") or _from(policy, status))[:10],
                as_count(row.get("wouldStop")),
                as_count(row.get("wouldMeet")),
                as_count(row.get("failedAnyway")),
                _asks_for(policy) if policy else "",
                to_the_minute(row.get("last")),
            ],
            flag,
        )
    return table


def _who_would(snap, policies, names, trying, days, shows_mfa: bool) -> list[Section]:
    """``shows_mfa`` is whether the person reading may see who has set up MFA: without it, nothing here says."""
    stop = Section(
        WOULD_STOP,
        ["Account", "Policy", "Sign-ins", "Apps", "Devices", "Countries", "Last (UTC)"],
        intro="People who got in, and wouldn't have with the policy switched on. Sort these out first: enrol the "
        "device, leave the person out of the policy, or agree that they should be stopped.",
        empty=f"Nobody who got in over the last {days} days would have been stopped.",
        compare=False,
        ask="Policy",
        optional_across=("Countries",),
    )
    ask = Section(
        WOULD_ASK,
        ["Account", "Policy", *["MFA set up"] * shows_mfa, "Sign-ins", "Apps", "Last (UTC)"],
        intro="People who'd have had to do something before they got in." + (FLAGGED if shows_mfa else ""),
        empty="Nobody would have been asked for anything more.",
        compare=False,
        absent=() if shows_mfa else ("MFA set up",),
        ask="Policy",
    )
    registered = {r["_id"]: r for r in snap.objects("mfa_registration", "mfa_registration") or []} if shows_mfa else {}
    people = [r for r in _rows(snap, "sign_in_policy_person") if r.get("policy") in trying]
    people.sort(key=lambda r: (names[r["policy"]].casefold(), as_text(r.get("user")).casefold()))
    for r in people:
        policy, user = names[r["policy"]], as_text(r.get("user")) or "Unknown account"
        if n := as_count(r.get("wouldStop")):
            row = [user, policy, n, _list(r.get("apps")), _list(r.get("systems")), _list(r.get("countries"))]
            stop.add([*row, to_the_minute(r.get("last"))], "medium")
        if n := as_count(r.get("wouldAsk")):
            row, flag = [user, policy], None
            if shows_mfa:
                has = mfa_set_up(registered.get(r.get("userId")))
                row.append("Not known" if has is None else has)
                if has is False and "mfa" in coverage.grants(policies.get(r["policy"]) or {}):
                    flag = "medium"
            ask.add([*row, n, _list(r.get("apps")), to_the_minute(r.get("last"))], flag)
    return [stop, ask]


STATES = {"enabled": "On", "disabled": "Off now", "enabledForReportingButNotEnforced": "Report-only now"}


def _others(snap, policies, results, names, days) -> Section:
    table = Section(
        ON,
        [
            "Policy",
            "State",
            DID,
            "Sign-ins stopped",
            "People stopped",
            "Times it asked for more",
            "Times it was met",
            "People it applied to",
            "Last applied (UTC)",
        ],
        intro=f"Every policy that's on, and any that was for part of the last {days} days. One that applied to nobody "
        "may be waiting for something rare, such as a risky sign-in, or may not cover what it was meant to.",
        empty="No policy is on." if policies else "This client has no Conditional Access policies.",
        compare=False,
        optional=("Times it was met", "Last applied (UTC)"),
        optional_across=("Times it asked for more",),
    )
    known = snap.has("conditional_access")
    found = []
    for key in policies.keys() | results.keys():
        row, policy = results.get(key) or {}, policies.get(key) or {}
        enforced = any(as_count(row.get(w)) for w in ("met", "asked", "stopped"))
        if policy.get("state") != "enabled" and not enforced:
            continue
        if policy:
            state = STATES.get(as_text(policy.get("state")), "Not known")
        elif key.lower() == "securitydefaults":  # how the log names them, in a client without policies
            defaults = snap.objects("conditional_access", "security_defaults") or [{}]
            state = "On" if defaults[0].get("isEnabled") else "Off now"
        else:
            state = "Removed" if known else "Not known"
        found.append((state != "On", -as_count(row.get("stopped")), names[key].casefold(), key, state))
    for *_, key, state in sorted(found):
        row, policy = results.get(key) or {}, policies.get(key) or {}
        did, flag = _did(row, policy, snap)
        table.add(
            [
                names[key],
                state,
                did,
                as_count(row.get("stopped")),
                _people(row, "stopped"),
                as_count(row.get("asked")),
                as_count(row.get("met")),
                _people(row, "applied"),
                to_the_minute(row.get("last")),
            ],
            flag,
        )
    return table


def _who_was(snap, names, days) -> Section:
    table = Section(
        STOPPED,
        ["Account", "Policy", "Sign-ins", "Reason", "Apps", "Devices", "Countries", "Last (UTC)"],
        intro="The policy doing its job, or somebody who can't work. A place or device the person doesn't know means "
        "someone else has their password: reset it.",
        empty=f"No policy stopped anybody in the last {days} days.",
        compare=False,
        ask="Policy",
        optional=("Devices",),
        optional_across=("Countries",),
    )
    people = [r for r in _rows(snap, "sign_in_policy_person") if as_count(r.get("stopped"))]
    people.sort(
        key=lambda r: (-as_count(r.get("stopped")), as_text(r.get("user")).casefold(), as_text(r.get("policy")))
    )
    for r in people:
        table.add(
            [
                as_text(r.get("user")) or "Unknown account",
                names.get(as_text(r.get("policy")), "Unknown policy"),
                as_count(r.get("stopped")),
                signins.meaning(r.get("code")),
                _list(r.get("apps")),
                _list(r.get("systems")),
                _list(r.get("countries")),
                to_the_minute(r.get("last")),
            ]
        )
    return table


def _headlines(report: DataReport, days: int, cut: bool) -> None:
    trying, stop, ask, on, stopped = report.sections
    would = sum(r[1] == STOPS for r in trying.rows)
    quiet = sum(r[1] == UNNOTICED for r in trying.rows)
    setup = sum(f == "medium" for f in ask.flags)
    did = sum(r[2] == DID_STOP for r in on.rows)
    of = f"Of {len(trying.rows)} in report-only" if trying.rows else "No policy is in report-only"
    report.highlights = [
        Highlight(
            "Policies that would stop people",
            would,
            of,
            "warn" if would else None,
            Rows(TRYING, {VERDICT: STOPS}) if would else Rows(TRYING, by="policy"),
        ),
        Highlight(
            "People they'd stop",
            len({r[0] for r in stop.rows}),
            "At least: there are too many to list" if cut else "Got in, and wouldn't have",
            "warn" if stop.rows else None,
            Rows(WOULD_STOP, by="person and policy"),
        ),
        Highlight(
            "Policies nobody would notice",
            quiet,
            "In report-only, and everyone meets them already",
            rows=Rows(TRYING, {VERDICT: UNNOTICED}) if quiet else Rows(TRYING, by="policy"),
        ),
        Highlight(
            "Policies that stopped people",
            did,
            f"In the last {days} days",
            rows=Rows(ON, {DID: DID_STOP}) if did else Rows(ON, by="policy"),
        ),
    ]
    if setup:
        report.highlights.insert(
            3,
            Highlight(
                "Would set up MFA first",
                len({r[0] for r, f in zip(ask.rows, ask.flags, strict=True) if f}),
                "Asked for MFA, and don't have it",
                "warn",
                Rows(WOULD_ASK, flagged=True, by="person and policy"),
            ),
        )


def _notes(report, status, policies, results, names, trying, total, known) -> None:
    if not total:
        report.notes.append("Nobody signed in during this time, so no policy had anything to do.")
    elif known < total:
        report.notes.append(
            f"This covers {known:,} of {counted(total, 'sign-in')}. The rest were stored before Office Sentry asked "
            "which policies applied, and are read again over the next nights."
        )
    if status.get("missing") is True:
        report.notes.append("Some sign-ins from this time haven't been read from Microsoft yet, so figures may be low.")
    since = {k: parse_ts(r.get("triedFrom")) or parse_ts(status.get("since")) for k, r in results.items()}
    counted_to = parse_ts(status.get("to"))
    changed = sorted(
        names[k]
        for k in trying
        if (at := parse_ts((policies.get(k) or {}).get("modifiedDateTime")))
        and (from_ := since.get(k) or counted_to)
        and at.replace(microsecond=0) > from_
    )
    if changed:
        report.notes.append(
            f"{', '.join(changed)} {verb(len(changed), 'has', 'have')} changed since this was counted, so what's here "
            'is about the old settings. Refresh "Sign-in activity" on the client page.'
        )
    short = sorted(
        names.get(k, k)
        for k, r in results.items()
        if as_count(r.get("listed")) < max(_people(r, "stopped"), _people(r, "wouldStop"), _people(r, "wouldAsk"))
    )
    if short:
        report.notes.append(
            f"Too many people to list them all for {plural(len(short), 'policy', 'policies')} ({', '.join(short)}). "
            "The figures for each policy count everyone."
        )
