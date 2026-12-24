"""Cyber-insurance evidence pack: the controls insurers ask about, answered from collected data.

Each control maps to existing checks. The pack states what the data shows and
when it was collected; anything Office Sentry can't see (backups, training)
is listed as "Not assessed" rather than guessed.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime

from .. import coverage
from ..checks import RuleResult
from ..checks.auth_methods import admin_phishing_resistant
from ..snapshot import TenantSnapshot
from ..text import WHOLE_ORGANISATION
from . import evidence_answers, evidence_devices
from .evidence_answers import Answer
from .monthly_review import build as build_review

IN_PLACE, PARTLY, NOT_IN_PLACE, NOT_ASSESSED = "In place", "Partly in place", "Not in place", "Not assessed"


@dataclass(frozen=True)
class Control:
    key: str
    question: str
    rules: tuple[str, ...]
    outside_scope: str = ""  # set when the data can't answer it at all


CONTROLS = (
    Control(
        "mfa_all",
        "Is multi-factor authentication required for all users accessing email and cloud apps?",
        ("mfa_enforced", "users_mfa_registered"),
    ),
    Control(
        "mfa_admins", "Is MFA required for all privileged and administrator accounts?", ("admin_mfa", "admins_ca_mfa")
    ),
    Control(
        "legacy_auth",
        "Are legacy authentication protocols (which can't do MFA) blocked?",
        ("legacy_auth_blocked", "smtp_auth"),
    ),
    Control(
        "privileged",
        "Is administrative access limited to named, internal accounts?",
        ("global_admin_count", "guest_admins", "service_principal_admins", "cloud_only_admins"),
    ),
    Control(
        "email_auth",
        "Are SPF, DKIM and DMARC configured for your email domains?",
        ("spf_record", "dkim_enabled", "dmarc_policy"),
    ),
    Control(
        "forwarding",
        "Is automatic forwarding of email to external addresses blocked or monitored?",
        ("auto_forward_policy", "external_forwarding", "suspicious_inbox_rules"),
    ),
    Control("logging", "Is audit logging enabled for email and user activity?", ("mailbox_auditing",)),
    Control(
        "accounts",
        "Are inactive and leavers' accounts disabled promptly?",
        ("stale_users", "licensed_disabled", "pending_guests"),
    ),
    Control("apps", "Is access by third-party applications controlled?", ("user_consent", "risky_app_permissions")),
    Control("sharing", "Is external file sharing restricted?", ("sharepoint_sharing", "anyone_links", "guest_invites")),
    Control(
        "devices",
        "Are company devices managed, encrypted and kept on supported operating systems?",
        ("device_encryption", "intune_compliance_coverage", "device_compliance", "supported_windows"),
    ),
    Control(
        "backups",
        "Are backups of Microsoft 365 data taken and kept separately?",
        (),
        "Backups are outside what Microsoft 365 reports. Provide evidence from the backup product.",
    ),
    Control(
        "training",
        "Do staff receive security awareness and phishing training?",
        (),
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


def _status(results: list[RuleResult]) -> str:
    ran = [r for r in results if r.status != "unavailable"]
    if not ran:
        return NOT_ASSESSED
    if all(r.status == "pass" for r in ran):
        return IN_PLACE if all(r.status != "unavailable" or r.absent for r in results) else PARTLY
    if any(r.status == "pass" for r in ran):
        return PARTLY
    # Nothing that ran passed. The control is missing when a finding is serious or is about the whole
    # organisation (mailbox auditing turned off, at medium); findings about a few accounts are gaps in it.
    failing = [f for r in ran if r.status == "fail" for f in r.findings]
    if any(f.severity in ("critical", "high") or f.subject in WHOLE_ORGANISATION for f in failing):
        return NOT_IN_PLACE
    return PARTLY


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


def build(conn, tenant, now: datetime | None = None, held_back: Collection[str] = ()) -> EvidencePack:
    """``held_back`` checks don't reach the answers: those a client's own people aren't shown."""
    review = build_review(conn, tenant, now)
    snap = TenantSnapshot(conn, tenant)
    by_key = {r.key: r for r in review.results}
    accepted_keys = {r.key for r, _f, _l in review.accepted}
    controls = []
    for c in CONTROLS:
        if c.outside_scope:
            controls.append(ControlResult(c, NOT_ASSESSED, [c.outside_scope]))
            continue
        results = [by_key[k] for k in c.rules if k in by_key]
        status = _status([r if r.status != "accepted" else _as_pass(r) for r in results])
        evidence, gaps = [], []
        for r in results:
            if r.status == "pass":
                evidence.append(_sentence(r.summary))
            elif r.status == "unavailable":
                evidence.append(f"Not checked: {r.title[0].lower() + r.title[1:]} ({r.summary.rstrip('.')}).")
            elif r.status == "accepted":
                evidence.append(f"{r.title}: exceptions accepted as a documented risk.")
            else:
                gaps.append(f"{r.title}: {r.summary}.")
                gaps += [
                    f"  {f.detail}" if f.subject in WHOLE_ORGANISATION else f"  {f.subject}: {f.detail}"
                    for f in r.findings[:5]
                ]
                if len(r.findings) > 5:
                    gaps.append(f"  …and {len(r.findings) - 5} more")
            if r.key in accepted_keys and r.status != "accepted":
                evidence.append(f"{r.title}: some exceptions accepted as documented risks.")
        controls.append(ControlResult(c, status, evidence + _extra_evidence(c.key, snap, review.generated_at), gaps))

    finished = [r["finished_at"] for r in snap.runs.values() if r["finished_at"]]
    answers = evidence_answers.apply_overrides(
        evidence_devices.leave_out(
            evidence_answers.suggest(snap, {k: r for k, r in by_key.items() if k not in held_back}), held_back
        ),
        evidence_answers.overrides(conn, tenant["id"]),
    )
    return EvidencePack(
        dict(tenant),
        review.generated_at,
        controls,
        snap.metric("secure_score.pct"),
        min(finished) if finished else None,
        answers,
    )


def _sentence(text: str) -> str:
    text = text.strip()
    return text[:1].upper() + text[1:] + ("" if text.endswith(".") else ".")


def _as_pass(r: RuleResult) -> RuleResult:
    return RuleResult(r.key, r.title, r.category, "pass", r.summary, r.recommendation, [])
