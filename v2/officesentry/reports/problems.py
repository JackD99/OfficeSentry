"""Each problem on a page about one person or thing said once.

The page has three sources for what's wrong: what its own parts flag, what the reports that name the thing say
(``about.add_to``), and the open findings. They overlap, in different words. ``once`` makes one list of them: a line
that says what an open finding does carries the finding, a finding no line says has a line of its own, and a report's
line that only repeats another is left out.

Only what's listed here is ever taken for the same problem, and by what it's about where there can be several (an inbox
rule by its name). Anything else stays a line of its own: saying something twice is a nuisance, losing it isn't safe.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from ..checks import RULES
from ..severity import SEVERITY_RANK
from .data_reports import REPORTS
from .findings_report import is_accepted
from .object_page import attention_tile
from .profile.base import Attention

MORE = re.compile(r" And \d+ more\.$")  # a report's line that stands for other rows too (``about.add_to``)


@dataclass(frozen=True)
class Says:
    """A line of the page: the part it's from (or ``@`` and the report) and words in it. ``when`` is a pattern the
    finding has to match for it, and what the pattern captures has to be in the line as well."""

    source: str
    words: str
    when: str = ""

    def matches(self, line: Attention, detail: str) -> bool:
        if self.source.startswith("@"):
            if line.part or line.report != REPORTS[self.source[1:]][0]:
                return False
        elif line.part != self.source:
            return False
        if self.words not in line.text:
            return False
        found = re.search(self.when, detail)
        return found is not None and all(x.lower() in line.text.lower() for x in found.groups() if x)


NO_MFA = (Says("mfa", "No MFA:"), Says("mfa", "Required, not set up:"))
EXCLUDED = Says("mfa", "Excluded from ", "(?i:excluded from)")
NOT_ASKED = tuple(
    Says("mfa", words, "no MFA policy applies")
    for words in ("No MFA:", "Set up, not required:", "This guest isn't asked for MFA")
)

# By check: the lines that say the same, the closest first.
SAME: dict[str, tuple[Says, ...]] = {
    "admin_mfa": tuple(replace(s, when="no MFA method") for s in NO_MFA),
    "users_mfa_registered": NO_MFA,
    "admins_ca_mfa": (EXCLUDED, *NOT_ASKED),
    "mfa_enforced": (EXCLUDED,),
    "admin_phishing_resistant": (
        Says("mfa", "Admin without a phishing-resistant method"),
        *(replace(s, when="no MFA method at all") for s in NO_MFA),
    ),
    "phone_only_mfa": (Says("mfa", "is the only second factor"),),
    "stale_users": (Says("activity", "No sign-in for"), Says("activity", "Has never signed in")),
    "pending_guests": (Says("", "and never accepted"),),
    "licensed_disabled": (Says("licences", "Sign-in is blocked but the account still holds"),),
    "guest_admins": (Says("roles", "from another organisation holds"),),
    "blocked_manager": (Says("@all-users", "Something to check on the account. Manager:", r"^Reports to (.+), whose"),),
    "external_forwarding": (
        Says("mailbox", "The mailbox forwards all mail to", r"^Mailbox forwarding to ([^\s,;]+)"),
        Says("mailbox", "Inbox rule", r'^(Inbox rule ".*") (?:forwards|redirects)'),
        Says("forwarding", "All mail is forwarded to", r"^Mailbox forwarding to ([^\s,;]+)"),
        Says("forwarding", "Inbox rule", r'^(Inbox rule ".*") (?:forwards|redirects)'),
    ),
    "suspicious_inbox_rules": tuple(Says(part, "Inbox rule", r'^(".*?"): ') for part in ("mailbox", "forwarding")),
    "shared_mailbox_signin": (
        Says("@shared-mailboxes", "Somebody can sign in to this shared mailbox"),
        Says("", "The shared mailbox's account allows sign-in"),
    ),
    "mailbox_quota": (Says("mailbox", "The mailbox is"), Says("size", "The mailbox is")),
    "onedrive_quota": (Says("@sharepoint-storage", "OneDrive is"), Says("@onedrive", "OneDrive is")),
    "risky_users": (Says("risk", "rates this account"),),
    "risky_sign_ins": (Says("signins", "Entra ID rated the sign-in"),),
    "phishing_training": (Says("@phishing-training", "Caught by phishing simulations"),),
    "device_compliance": (Says("intune", "Not compliant"),),
    "device_encryption": (Says("intune", "Not encrypted"),),
    "bitlocker_keys": (Says("intune", "BitLocker recovery key"),),
    "supported_windows": (
        Says("intune", "past support"),
        Says("intune", "support ends"),
        Says("updates", ""),
    ),
    "device_checkin": (Says("intune", "No check-in for"),),
    "laps_backups": (Says("keys", "local admin password isn't backed up"),),
    "antivirus_on": (Says("antivirus", ""),),
    "ownerless_groups": (Says("owners", "nobody active approves members"),),
    "site_owners": (Says("team", "has no active owner", "^No enabled owner"),),
    "anyone_links": (
        Says("sharing", "can be changed by anyone with the link", "^Anyone can edit"),
        Says("sharing", "on the site: whoever has the link opens"),
    ),
    "stale_devices": (Says("entra", "Not seen for more than"),),
}

# A report's line that only repeats what the page's own line has said: (the report's line, the page's).
REPEATS: tuple[tuple[Says, tuple[Says, ...]], ...] = (
    (Says("@auth-methods", "No second factor"), NO_MFA),
    (Says("@admins", "No MFA set up"), NO_MFA),
    (Says("@admins", "MFA isn't required"), (Says("mfa", "No MFA:"), Says("mfa", "Set up, not required:"))),
    (Says("@intune-admins", "No MFA set up"), NO_MFA),
    (Says("@copilot-ready", "Nobody looks after this site"), (Says("team", "has no active owner"),)),
)

# What a finding's own words don't make plain on a page of its own: (the check, its words).
WORDS = {
    (
        "global_admin_count",
        "Global Administrator",
    ): "Is a Global Administrator, and this client has more than it should."
}
A_FILE = ("Anyone can ", "Can be edited by ")  # what's said of one file, which its subject names
CLEARER = {"blocked_manager"}  # the finding says it better than the line does


def _repeated(line: Attention, lines: list[Attention]) -> bool:
    if MORE.search(line.text):
        return False
    return any(
        repeat.matches(line, "") and any(s.matches(other, "") for s in said for other in lines)
        for repeat, said in REPEATS
    )


def _said(f: dict, detail: str) -> str:
    """A finding in its own words, for a line of its own."""
    if detail.startswith(A_FILE):
        return f"{f['subject']}: {detail[0].lower()}{detail[1:]}"
    if f["rule_key"] == "sharepoint_storage_space" and f["object_id"] != "tenant":
        return f"The client's SharePoint storage is filling up, and this is one of its biggest sites: {detail}"
    return WORDS.get((f["rule_key"], detail)) or detail or f["title"]


def _worse(a: str, b: str) -> str:
    return min(a, b, key=lambda s: SEVERITY_RANK.get(s, len(SEVERITY_RANK)))


# Within a severity, what puts the account or its mail in somebody else's hands comes first, then how it's signed in to,
# then the rest: a browser to update waits.
THEFT = (
    Says("risk", ""),
    Says("signins", "Entra ID rated the sign-in"),
    Says("@risky-users", ""),
    Says("@risk-detections", ""),
    *(
        Says(part, words)
        for part in ("mailbox", "forwarding")
        for words in ("Inbox rule", "forwards all", "forwarded to")
    ),
)
SIGNING_IN = ("mfa", "roles", "routes", "signins", "activity", "policies")
THEFT_CHECKS = {"risky_users", "risky_sign_ins", "external_forwarding", "suspicious_inbox_rules"}


def _danger(line: Attention) -> tuple[int, int]:
    checks = {f["rule_key"] for f in line.findings}
    near = (
        0 if checks & THEFT_CHECKS or any(s.matches(line, "") for s in THEFT) else 1 if line.part in SIGNING_IN else 2
    )
    return SEVERITY_RANK.get(line.severity, len(SEVERITY_RANK)), near


def once(page) -> None:
    """Make ``page.attention`` (a ``Profile``'s or an ``ObjectPage``'s) the one list of what's wrong, the worst first,
    and its *Needs attention* figure the length of it. ``page.findings`` stays whole, for the copy that lists every row.
    An accepted risk that no line says goes in ``page.accepted``."""
    lines = [a for a in page.attention if not _repeated(a, page.attention)]
    todo = {r.key: r.recommendation for r in RULES}
    own, page.accepted = [], []
    for f in page.findings or []:
        detail = f["detail"] or ""
        same = next(
            (i for says in SAME.get(f["rule_key"], ()) for i, a in enumerate(lines) if says.matches(a, detail)), None
        )
        accepted = is_accepted(f, page.generated_at)
        if same is not None:
            line = lines[same]
            severity = line.severity if accepted else _worse(line.severity, f["severity"])
            text = detail if f["rule_key"] in CLEARER else line.text
            lines[same] = replace(line, severity=severity, text=text, findings=(*line.findings, f))
        elif accepted:
            page.accepted.append(f)
        else:
            own.append(Attention(f["severity"], _said(f, detail), todo=todo.get(f["rule_key"], ""), findings=(f,)))
    page.attention = sorted([*lines, *own], key=_danger)
    if page.attention:
        page.tiles = [attention_tile(page.attention) if t.part == "attention" else t for t in page.tiles]
