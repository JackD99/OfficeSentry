"""MFA and sign-in protection."""

from __future__ import annotations

from ... import authmethods, phone_codes
from ...text import day, plural
from ..data_reports import LIST_WHOLE, Many
from ..identity_reports import GAP_TEXT, Enforcement, Registration, _phishing_resistant
from .base import Part, Person, _yes, part

# What to do about each gap in MFA (``GAP_TEXT``).
TODO = {
    "none": "Help them set up the Authenticator app or a passkey, and require MFA.",
    "not_required": "Require it for everyone, with Conditional Access or Security Defaults.",
    "not_registered": "Help them set it up now, so nobody else can first.",
    "wrong_method": "Help them set up a passkey, a security key or Windows Hello.",
}


def wrong_kind(reg: Registration, enf: Enforcement, uid: str, label: str, user_type: str) -> bool:
    """Whether somebody MFA is set up and required for lacks the kind a policy asks for, as MFA coverage judges it."""
    row = reg.get(uid) or {}
    return bool(
        row.get("methodsRegistered")
        and not _phishing_resistant(row)
        and enf.phishing_resistant_only(uid, label, user_type)
    )


def _policies(names: list[str]) -> Many:
    """Conditional Access policies: every one when there are few, else "7 policies", which opens to them."""
    return Many(names, plural(len(names), "policy") if len(names) > LIST_WHOLE else "")


@part(20, "mfa", "MFA and sign-in protection")
def mfa_part(p: Person) -> Part:
    result = Part("mfa", "MFA and sign-in protection")
    reg, enf = Registration(p.snap), Enforcement(p.snap)
    row = reg.get(p.id)
    registered = reg.registered(p.id)
    user_type = "Guest" if p.guest else "Member"
    sources, excluded = enf.for_user(p.id, p.label, user_type) if enf.known else ([], [])
    required = bool(sources) if enf.known else None
    cov = enf.coverage(p.id, p.label, user_type)

    if p.guest:
        result.facts.append(("MFA set up", "Set up in their own organisation, so not visible here"))
    else:
        result.facts.append(("MFA set up", _yes(registered)))
        if row is not None:
            result.facts.append(("Methods", ", ".join(authmethods.short_names(row)) or "None"))
            default = row.get("defaultMfaMethod")
            if default and default.lower() != "none":
                result.facts.append(("Default method", authmethods.SHORT_NAMES.get(default.lower(), default)))
            result.facts.append(("Phishing-resistant method", _yes(_phishing_resistant(row))))
            _sign_in_strength(p, row, result)
    result.facts.append(
        ("MFA required by", _policies(sources) if sources else ("Nothing" if enf.known else "Not checked"))
    )
    if excluded:
        result.facts.append(("Excluded from", _policies(excluded)))
    if cov is not None:
        result.facts.append(
            ("Conditional Access policies that apply", _policies(cov.policies) if cov.policies else "None")
        )
        result.facts.append(("Legacy sign-in blocked", "Yes" if cov.legacy_blocked or enf.security_defaults else "No"))
    elif enf.security_defaults:
        result.facts.append(("Legacy sign-in blocked", "Yes, by Security Defaults"))
    if enf.per_user_checked and p.id in enf.per_user:
        result.facts.append(("Per-user MFA", (enf.per_user[p.id] or "disabled").capitalize()))
    result.note = " ".join(n for n in (reg.note, enf.note) if n)

    if p.guest:
        result.summary, result.tone = (
            ("Required", "ok")
            if required
            else (("Not required", "warn") if required is False else ("Not checked", None))
        )
        if required is False and p.enabled:
            todo = "Require MFA for guests, with Conditional Access."
            text = "This guest isn't asked for MFA when signing in to this tenant."
            if p.roles and p.roles["privileged"]:  # as MFA coverage flags them
                p.flag("high", f"{text} This account holds an admin role.", "mfa", todo)
            else:
                p.flag("low", text, "mfa", todo)
        return result
    wrong = bool(registered and required) and wrong_kind(reg, enf, p.id, p.label, user_type)
    if registered and required and not wrong:
        result.summary, result.tone = "Protected", "ok"
        return result
    if wrong:
        kind = "wrong_method"
    elif required is False:
        kind = "none" if registered is False else "not_required"
    elif required and registered is False:
        kind = "not_registered"
    else:
        kind = "unknown"
    title, meaning = GAP_TEXT[kind]
    if kind == "not_required" and registered is None:
        title, meaning = "Not required", "Isn't asked for MFA, so a stolen password may be enough."
    result.summary = title
    result.tone = {"none": "bad", "not_required": "warn", "not_registered": "warn", "wrong_method": "warn"}.get(kind)
    if p.enabled and kind != "unknown":
        severity = {
            "none": "critical" if p.admin else "high",
            "not_required": "high" if p.admin else "medium",
            "not_registered": "high" if p.admin else "medium",
            "wrong_method": "medium",
        }[kind]
        admin = " This account holds an admin role." if p.admin else ""
        p.flag(severity, f"{title}: {meaning}{admin}", "mfa", TODO[kind])
    if excluded and p.enabled:
        todo = "Check it's meant, and end it if it isn't."
        p.flag("medium" if p.admin else "low", f"Excluded from {', '.join(excluded)}.", "mfa", todo)
    return result


def _codes_end(p: Person) -> str:
    """When Microsoft stops sending this person texts and calls, where it has given a date."""
    if not phone_codes.applies(p.snap.tenant):
        return ""
    when = phone_codes.ends(phone_codes.group_of(p.user, phone_codes.global_admins(p.snap)))
    return f" Microsoft stops sending these codes on {day(when.isoformat())}."


def _sign_in_strength(p: Person, row: dict, result: Part) -> None:
    """How strong the account's methods are (Passwords and sign-in methods report), as facts and flags."""
    s = authmethods.strength(row)
    result.facts.append(("Strongest method", s.strongest))
    first = authmethods.preferred(row)
    if first:
        result.facts.append(("Asked for first", first))
    for key, label in (
        ("isPasswordlessCapable", "Can sign in without a password"),
        ("isSsprRegistered", "Can reset their own password"),
    ):
        if row.get(key) is not None:
            result.facts.append((label, _yes(row.get(key))))
    if not p.enabled:
        return
    privileged = bool(p.roles and p.roles["privileged"])
    if privileged and s.methods and not s.phishing_resistant:
        p.flag(
            "medium",
            "Admin without a phishing-resistant method. A fake sign-in page can relay codes and push approvals. "
            "Register a passkey or security key.",
            "mfa",
            "Register a passkey or security key.",
        )
    if s.phone_only:
        p.flag(
            "medium" if privileged else "low",
            f"A text or call is the only second factor.{_codes_end(p)} Set up the Authenticator app.",
            "mfa",
            "Set up the Authenticator app.",
        )
