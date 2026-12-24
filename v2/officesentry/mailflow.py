"""Mail-flow helpers shared by checks and reports: external addresses and inbox rule risk."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .text import listed

# Folders attackers move mail into so the victim doesn't see replies.
HIDING_FOLDERS = {
    "rss feeds",
    "rss subscriptions",
    "conversation history",
    "archive",
    "deleted items",
    "junk email",
    "notes",
    "sync issues",
}
BEC_KEYWORDS = {
    "invoice",
    "payment",
    "wire",
    "bank",
    "transfer",
    "remittance",
    "payroll",
    "iban",
    "swift",
    "password",
    "account",
    "urgent",
    "fraud",
    "hacked",
    "phish",
    "suspicious",
    "ceo",
}


def smtp_address(value: str | None) -> str | None:
    """'smtp:Ann@X.com' or 'Ann@X.com' -> 'ann@x.com'."""
    if not value:
        return None
    value = value.strip()
    if ":" in value and value.split(":", 1)[0].lower() in ("smtp", "sip", "x500"):
        value = value.split(":", 1)[1]
    return value.lower() if "@" in value else None


def is_external(address: str | None, domains: set[str]) -> bool:
    if not address or "@" not in address:
        return False
    domain = address.rsplit("@", 1)[1].lower()
    return not any(domain == d or domain.endswith("." + d) for d in domains)


# Where anybody can sign up for an address, so nobody can say which organisation its owner works for. The first few give
# out addresses in many countries (hotmail.co.uk, yahoo.fr).
PERSONAL_PROVIDERS = re.compile(r"(aol|gmx|hotmail|outlook|yahoo|ymail)\.(com?\.[a-z]{2}|com|net|[a-z]{2})")
PERSONAL_DOMAINS = frozenset(
    "gmail.com googlemail.com live.com live.co.uk live.ie live.nl live.fr live.de live.be live.ca live.com.au msn.com "
    "windowslive.com passport.com icloud.com me.com mac.com rocketmail.com aim.com proton.me protonmail.com pm.me "
    "tutanota.com tuta.com tuta.io fastmail.com fastmail.fm hey.com zohomail.com zohomail.eu mail.com email.com "
    "inbox.com hushmail.com duck.com web.de t-online.de freenet.de free.fr orange.fr wanadoo.fr laposte.net sfr.fr "
    "libero.it virgilio.it ziggo.nl kpnmail.nl telenet.be skynet.be eircom.net btinternet.com btopenworld.com "
    "talktalk.net tiscali.co.uk virginmedia.com virgin.net ntlworld.com blueyonder.co.uk sky.com plus.net "
    "plusnet.com o2.co.uk ee.co.uk mail.ru yandex.com yandex.ru qq.com 163.com 126.com naver.com comcast.net "
    "verizon.net att.net sbcglobal.net bellsouth.net cox.net charter.net shaw.ca rogers.com bigpond.com "
    "bigpond.net.au optusnet.com.au xtra.co.nz".split()
)


def is_personal_address(address: str) -> bool:
    """Whether an address is with a provider anybody can sign up to (Gmail, Outlook.com, a home broadband company)."""
    domain = address.rsplit("@", 1)[-1].strip().lower()
    return domain in PERSONAL_DOMAINS or PERSONAL_PROVIDERS.fullmatch(domain) is not None


def tenant_domains(snap) -> set[str] | None:
    """Accepted domains from Exchange, else verified domains from the tenant profile."""
    accepted = snap.objects("mailboxes", "accepted_domain")
    if accepted:
        return {d["DomainName"] for d in accepted if d.get("DomainName")}
    orgs = snap.objects("tenant_profile", "organization")
    if orgs:
        return {d["name"].lower() for o in orgs for d in o.get("verifiedDomains") or [] if d.get("name")}
    return None


def mailbox_forwarding(mailbox: dict) -> str | None:
    """Where the mailbox's forwarding setting sends mail, as an address, if anywhere.

    With both set, Exchange forwards to ForwardingAddress (a recipient an admin picked) and ignores
    ForwardingSmtpAddress (any address, which people can set themselves in Outlook on the web).
    """
    if mailbox.get("ForwardingAddress"):
        recipient = mailbox.get("ForwardingRecipient") or {}
        return (
            smtp_address(recipient.get("ExternalEmailAddress"))
            or smtp_address(recipient.get("PrimarySmtpAddress"))
            or mailbox["ForwardingAddress"]
        )
    return smtp_address(mailbox.get("ForwardingSmtpAddress"))


def is_default_policy(policy: dict) -> bool:
    """Whether an outbound spam filter policy is the organisation-wide default. Without IsDefault, the
    default is the one Microsoft names "Default"."""
    if isinstance(policy.get("IsDefault"), bool):
        return policy["IsDefault"]
    return policy.get("Name") == "Default" or policy.get("_id") == "Default"


def forwarding_allowed(policies: list[dict] | None) -> str | None:
    """Whether Exchange lets automatic forwarding (inbox rules and mailbox forwarding) reach outside addresses,
    by the outbound spam policies: "Yes" when the default policy allows it, "Depends" when only scoped policies
    do (for the mailboxes they cover), "No" when every policy blocks it (Automatic is Off), or None when the
    policies weren't read. A blocked forward bounces back to the mailbox."""
    if not policies:  # every Exchange Online organisation has a default policy, so none means it wasn't read
        return None
    allowing = [p for p in policies if p.get("AutoForwardingMode") == "On"]
    if any(is_default_policy(p) for p in allowing):
        return "Yes"
    return "Depends" if allowing else "No"


def _keeps(hold: str) -> bool:
    """An InPlaceHolds entry that keeps mail: not an exclusion ("-mbx…") or a delete-only policy (":1")."""
    return bool(hold) and not hold.startswith("-") and not hold.endswith(":1")


def retention_hold(mailbox: dict, org_holds: list | None) -> bool | None:
    """Whether a retention policy or eDiscovery hold keeps this mailbox's mail (litigation hold aside), from
    Exchange's InPlaceHolds: the mailbox's own (eDiscovery holds and policies that name it) and the organisation's
    ("mbx…" policies for every mailbox, unless the mailbox is excluded with "-mbx…"). None when they weren't read,
    as in snapshots from before Office Sentry read them."""
    own = mailbox.get("InPlaceHolds")
    if not isinstance(own, list):
        return None
    own = [str(h).strip() for h in own]
    if any(_keeps(h) for h in own):
        return True
    if org_holds is None:
        return None
    excluded = {h[1:].split(":")[0].lower() for h in own if h.startswith("-")}
    return any(
        _keeps(h) and h.lower().startswith("mbx") and h.split(":")[0].lower() not in excluded
        for h in (str(x).strip() for x in org_holds)
    )


def org_holds(snap) -> list | None:
    """The organisation's InPlaceHolds (retention policies for every mailbox), or None when not read."""
    org = next((s for s in snap.objects("mailboxes", "mail_settings") or [] if s.get("_id") == "org"), None)
    holds = (org or {}).get("InPlaceHolds")
    return holds if isinstance(holds, list) else None


@dataclass
class RuleRisk:
    severity: str | None  # None: nothing suspicious
    reasons: list[str] = field(default_factory=list)
    forwards_to: list[str] = field(default_factory=list)
    external: list[str] = field(default_factory=list)
    hides: str = ""  # what it puts out of sight, when that's what somebody who got in would hide


def _addresses(recipients) -> list[str]:
    out = []
    for r in recipients or []:
        addr = smtp_address(((r or {}).get("emailAddress") or {}).get("address"))
        if addr:
            out.append(addr)
    return out


def inbox_rule_risk(rule: dict, domains: set[str]) -> RuleRisk:
    actions = rule.get("actions") or {}
    conditions = rule.get("conditions") or {}
    risk = RuleRisk(None)
    for key in ("forwardTo", "redirectTo", "forwardAsAttachmentTo"):
        risk.forwards_to += _addresses(actions.get(key))
    risk.external = [a for a in risk.forwards_to if is_external(a, domains)]

    folder = (rule.get("moveToFolderName") or "").lower()
    hides = bool(actions.get("delete") or actions.get("permanentDelete") or folder in HIDING_FOLDERS)
    words = " ".join(
        str(w) for k in ("bodyContains", "subjectContains", "bodyOrSubjectContains") for w in conditions.get(k) or []
    ).lower()
    keywords = sorted(k for k in BEC_KEYWORDS if re.search(rf"\b{k}", words))
    odd_name = not re.search(r"[A-Za-z0-9]{3}", rule.get("displayName") or "")

    severity = None
    if risk.external:
        risk.reasons.append("Forwards to " + ", ".join(risk.external))
        severity = "high"
    where = ""
    if hides:
        where = (
            "deletes"
            if actions.get("delete") or actions.get("permanentDelete")
            else f"moves to {rule.get('moveToFolderName')}"
        )
        if keywords:
            risk.reasons.append(f"{where[0].upper()}{where[1:]} mail mentioning {', '.join(keywords)}")
            severity = "high"
            mail = f"mail mentioning {listed(keywords)}"
            risk.hides = f"deletes {mail}" if where == "deletes" else f"moves {mail} to {rule['moveToFolderName']}"
        elif actions.get("markAsRead"):
            risk.reasons.append(f"{where[0].upper()}{where[1:]} and marks as read")
            severity = severity or "medium"
    elif actions.get("moveToFolder") and not rule.get("moveToFolderName") and (keywords or actions.get("markAsRead")):
        # The folder's name comes from Exchange; without it a rule burying mail in Deleted Items or RSS
        # Feeds can't be told from a tidy-up rule, so it's raised for review rather than passed.
        what = f"mail mentioning {', '.join(keywords)}" if keywords else "mail"
        read = " and marks it as read" if actions.get("markAsRead") else ""
        risk.reasons.append(f"Moves {what} to a folder Office Sentry couldn't name{read}")
        severity = severity or "medium"
        if keywords:
            risk.hides = f"moves mail mentioning {listed(keywords)} to a folder whose name isn't known"
    if odd_name and (risk.forwards_to or hides):
        risk.reasons.append(f"Rule name {rule.get('displayName')!r} looks deliberately blank")
        if hides:
            said = risk.hides or ("deletes mail" if where == "deletes" else f"moves mail to {rule['moveToFolderName']}")
            risk.hides = f"{said}, and has a name made to look blank"
        severity = severity or "medium"
    risk.severity = severity if rule.get("isEnabled", True) else (severity and "low")
    return risk


def size_bytes(value) -> int | None:
    """Exchange sizes: '49.5 GB (53,150,220,288 bytes)' -> 53150220288; 'Unlimited' or unknown -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    match = re.search(r"\(([\d,]+) bytes\)", value or "") if isinstance(value, str) else None
    return int(match.group(1).replace(",", "")) if match else None
