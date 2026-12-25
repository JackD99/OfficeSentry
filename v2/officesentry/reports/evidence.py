"""Cyber-insurance evidence pack: the controls insurers ask about, answered from collected data.

Each control is the insurance form's own (``schemes_forms.INSURANCE``), judged by ``schemes.judge`` and nothing
else, so Insurance evidence across clients says what the client's own form says, an engineer's saved answers
included. The pack states what the data shows and when it was collected; anything Office Sentry can't see (backups,
training) is listed as "Not assessed" rather than guessed.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime

from .. import coverage
from ..checks.auth_methods import admin_phishing_resistant
from ..snapshot import TenantSnapshot
from . import schemes
from .evidence_answers import Answer
from .schemes_forms import INSURANCE

IN_PLACE, PARTLY, NOT_IN_PLACE, NOT_ASSESSED = "In place", "Partly in place", "Not in place", "Not assessed"


@dataclass(frozen=True)
class Control:
    key: str  # the control's key on the insurance form
    question: str
    outside_scope: str = ""  # set when the data can't answer it for most clients


CONTROLS = (
    Control("mfa_all", "Is multi-factor authentication required for all users accessing email and cloud apps?"),
    Control("mfa_admins", "Is MFA required for all privileged and administrator accounts?"),
    Control("legacy_auth", "Are legacy authentication protocols (which can't do MFA) blocked?"),
    Control("privileged", "Is administrative access limited to named, internal accounts?"),
    Control("email_auth", "Are SPF, DKIM and DMARC configured for your email domains?"),
    Control("forwarding", "Is automatic forwarding of email to external addresses blocked or monitored?"),
    Control("logging", "Is audit logging enabled for email and user activity?"),
    Control("accounts", "Are inactive and leavers' accounts disabled promptly?"),
    Control("apps", "Is access by third-party applications controlled?"),
    Control("sharing", "Is external file sharing restricted?"),
    Control("devices", "Are company devices managed, encrypted and kept on supported operating systems?"),
    Control(
        "backups",
        "Are backups of Microsoft 365 data taken and kept separately?",
        "Microsoft 365 doesn't show whether backups work. Provide evidence from the backup product.",
    ),
    Control(
        "training",
        "Do staff receive security awareness and phishing training?",
        "Microsoft 365 only shows phishing simulations and training run in Microsoft Defender: see the Phishing "
        "simulations and training report. For anything else, provide records from the training provider.",
    ),
)


@dataclass
class ControlResult:
    control: Control
    status: str
    evidence: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)


@dataclass
class EvidencePack:
    tenant: dict
    generated_at: datetime
    controls: list[ControlResult]
    secure_score: float | None
    oldest_data: str | None
    answers: list[Answer] = field(default_factory=list)  # suggested questionnaire answers, with overrides

    @property
    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in (IN_PLACE, PARTLY, NOT_IN_PLACE, NOT_ASSESSED)}
        for c in self.controls:
            out[c.status] += 1
        return out


# What the form's verdict is called here. One it can't give, or that waits for the engineer, isn't assessed.
_STATUS = {schemes.PASS: IN_PLACE, schemes.PARTLY: PARTLY, schemes.FAIL: NOT_IN_PLACE}


def _extra_evidence(key: str, snap: TenantSnapshot, now: datetime | None = None) -> list[str]:
    if key == "mfa_all":
        out = []
        pct = snap.metric("mfa.registered_pct")
        if pct is not None:
            out.append(f"{pct:g}% of checked users can do MFA.")
        try:
            cov = coverage.user_coverage(snap)
        except Exception:  # damaged policy or user data: leave this extra line out rather than the whole pack
            logging.getLogger(__name__).exception("Conditional Access coverage failed")
            cov = None
        defaults = snap.objects("conditional_access", "security_defaults")
        if cov and not (defaults and defaults[0].get("isEnabled")):
            out.append(
                f"{sum(c.mfa for c in cov)} of {len(cov)} enabled accounts are covered by an enforced "
                "Conditional Access policy requiring MFA."
            )
        return out
    if key == "mfa_admins":
        # Phishing-resistant MFA goes beyond the question, so it's evidence, not part of the answer.
        try:
            status, summary, *_ = admin_phishing_resistant(snap, now)
        except Exception:  # damaged data: leave the line out rather than the whole pack
            logging.getLogger(__name__).exception("Phishing-resistant admin check failed")
            return []
        if status == "pass":
            return [_sentence(summary)]
        if status == "fail":
            return [f"Phishing-resistant MFA (passkeys, security keys, Windows Hello): {summary}."]
    return []


def _found(judged: schemes.ControlResult) -> list[str]:
    """What the data does show for a control that's the engineer's to answer, such as the backup product connected."""
    return [] if judged.answer is None or judged.answer.seen is None else judged.evidence


def build(conn, tenant, now: datetime | None = None, held_back: Collection[str] = ()) -> EvidencePack:
    """``held_back`` checks don't reach the answers: those a client's own people aren't shown."""
    ctx = schemes.context(conn, tenant, now, held_back=held_back)
    controls = []
    for c in CONTROLS:
        found = schemes.judge(INSURANCE.control[c.key], INSURANCE, ctx)
        status = _STATUS.get(found.verdict, NOT_ASSESSED)
        if c.outside_scope and status == NOT_ASSESSED:
            controls.append(ControlResult(c, status, [c.outside_scope, *_found(found)]))
            continue
        extra = _extra_evidence(c.key, ctx.snap, ctx.generated_at)
        controls.append(ControlResult(c, status, found.evidence + extra, found.gaps))
    return EvidencePack(
        ctx.tenant,
        ctx.generated_at,
        controls,
        ctx.snap.metric("secure_score.pct"),
        ctx.oldest_data,
        list(ctx.answers.values()),
    )


def _sentence(text: str) -> str:
    text = text.strip()
    return text[:1].upper() + text[1:] + ("" if text.endswith(".") else ".")
