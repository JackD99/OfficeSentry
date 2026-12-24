"""Prospect check: a domain that isn't a client yet, judged from public information only, for the sales meeting.

Nothing is read from the prospect's tenant and nobody there is asked anything. ``check()`` reads public DNS
(``dnscheck.check_domain``: MX, SPF, DMARC, Microsoft 365 DKIM, MTA-STS and TLS reporting, with the MTA-STS policy
file fetched as sending servers do) and two pages Microsoft publishes for any sign-in screen: which Microsoft 365
tenant the domain belongs to (``discovery.tenant_id_for_domain``) and whether its sign-in is handled by Microsoft
or handed to another system (``discovery.sign_in_realm``).

A check runs as a background task (``prospect_check``, since DNS and Microsoft can take a while to answer) and is
kept in ``prospect_assessments`` (domain, company name, who and when, and what was read as JSON). What it means
(``Result``: the verdict, the points to raise, what's good, the table of what was checked) is worked out from that
on every view, so better wording reaches older checks too. Pages and the branded PDF are ``web/prospects.py``.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

from . import discovery, dnscheck, tasks
from .db import audit, transaction, utcnow
from .reports.evidence_topics import GATEWAYS
from .severity import SEVERITIES, SEVERITY_RANK
from .text import plural

log = logging.getLogger(__name__)

TASK = "prospect_check"
COMPANY_MAX = 120
LISTED = 50  # checks on the page, newest first
# Where a domain's mail is delivered, from its MX hosts: hosted mail, then the gateways the evidence answers name.
HOSTS = (
    (dnscheck.M365_MX, "Microsoft 365"),
    ("google.com", "Google Workspace"),
    ("googlemail.com", "Google Workspace"),
    ("zoho.com", "Zoho Mail"),
    ("zoho.eu", "Zoho Mail"),
    ("secureserver.net", "GoDaddy"),
    ("ionos.co.uk", "IONOS"),
    ("ionos.com", "IONOS"),
    ("kundenserver.de", "IONOS"),
    ("protonmail.ch", "Proton Mail"),
    *GATEWAYS,
)
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://")


def clean_domain(text: str) -> str | None:
    """The domain someone typed or pasted ("https://www.contoso.com/about", "jo@contoso.com", "Contoso.com."),
    lower-cased and checked, or None when it isn't one."""
    value = (text or "").strip().lower()
    value = _SCHEME.sub("", value).split("/", 1)[0].split("?", 1)[0]
    value = value.rsplit("@", 1)[-1].split(":", 1)[0].strip(".")
    if value.startswith("www."):
        value = value[4:]
    return value if discovery.DOMAIN_RE.match(value) else None


def provider(mx: list[str]) -> str:
    """Who receives the domain's mail, by its first MX host: a name, "Another provider (host)", or "" for none."""
    for host in mx:
        if not host:
            continue
        for pattern, name in HOSTS:
            if pattern in host:
                return name
        return f"Another provider ({host})"
    return ""


# -- Reading what's public ---------------------------------------------------------------------------------


def check(domain: str, resolve=None, fetch=None, session=None) -> dict:
    """Everything the check reads about ``domain``, as stored. Never raises for what a domain publishes or
    doesn't; a lookup that failed is named in ``errors`` and its area shows as not checked."""
    health = dnscheck.check_domain(domain, resolve=resolve, fetch=fetch)
    tenant_id = discovery.tenant_id_for_domain(domain, session=session)
    realm = discovery.sign_in_realm(domain, session=session) or {}
    return {
        "health": health.to_dict(),
        "tenant_id": tenant_id,
        "sign_in": realm.get("kind"),
        "brand": realm.get("brand"),
        "federated_to": realm.get("host"),
        "errors": list(health.errors)[:10],
    }


@tasks.handler(TASK)
def _run(ctx: tasks.TaskContext) -> dict:
    """Read one prospect's public information and keep it with its row."""
    row = ctx.conn.execute("SELECT * FROM prospect_assessments WHERE id = ?", (ctx.payload.get("id"),)).fetchone()
    if row is None:
        return {"gone": True}  # deleted while it waited
    ctx.progress(f"Reading {row['domain']}'s public DNS and Microsoft's sign-in pages")
    data = check(row["domain"])
    with transaction(ctx.conn):
        ctx.conn.execute("UPDATE prospect_assessments SET data = ? WHERE id = ?", (json.dumps(data), row["id"]))
    return {"id": row["id"]}


def start(conn, domain: str, company: str, user: str) -> int:
    """Keep a new check of ``domain`` and queue its reading. Returns its id."""
    with transaction(conn):
        prospect_id = conn.execute(
            "INSERT INTO prospect_assessments (domain, company, data, created_by, created_at)"
            " VALUES (?, ?, '{}', ?, ?)",
            (domain, (company or "").strip()[:COMPANY_MAX] or None, user, utcnow()),
        ).lastrowid
        tasks.enqueue(
            conn,
            TASK,
            key=f"prospect:{prospect_id}",
            payload={"id": prospect_id},
            priority=tasks.PRIORITY_WAITING,
            user=user,
        )
        audit(conn, user, "prospect_checked", None, domain)
    return prospect_id


def remove(conn, prospect_id: int, user: str) -> bool:
    with transaction(conn):
        row = conn.execute("SELECT domain FROM prospect_assessments WHERE id = ?", (prospect_id,)).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM prospect_assessments WHERE id = ?", (prospect_id,))
        audit(conn, user, "prospect_deleted", None, row["domain"])
    return True


def pending(conn, prospect_id: int) -> bool:
    task = tasks.latest(conn, f"prospect:{prospect_id}")
    return bool(task and task["status"] in tasks.PENDING)


def listing(conn) -> list:
    return conn.execute(
        "SELECT * FROM prospect_assessments ORDER BY created_at DESC, id DESC LIMIT ?", (LISTED,)
    ).fetchall()


# -- What it means -----------------------------------------------------------------------------------------

# Why each part of a domain's email set-up matters, and what an MSP would do about it, in words for the meeting.
WHY = {
    "SPF": (
        "SPF lists the servers allowed to send email as {domain}. Without a strict one, anyone can send mail that "
        "looks like it came from them.",
        "Publish one SPF record listing every service that sends their mail, ending in -all.",
    ),
    "DMARC": (
        "DMARC tells other mail servers what to do with mail that claims to be from {domain} but isn't. Until it "
        "says quarantine or reject, fake invoices and payment requests in their name still reach inboxes.",
        "Start DMARC with reports at p=none, then move to quarantine and reject once their real mail passes.",
    ),
    "DKIM": (
        "DKIM signs outgoing mail so the receiver can tell it really came from {domain}. Microsoft 365 does it once "
        "two DNS records are added and signing is switched on.",
        "Add the selector1 and selector2 records and switch DKIM signing on in Microsoft Defender.",
    ),
    "MTA-STS": (
        "MTA-STS makes other mail servers deliver to {domain} only over an encrypted connection to the right "
        "server, so mail can't be read or redirected on the way.",
        "Publish an MTA-STS policy in testing mode, then enforce it once reports show mail arriving securely.",
    ),
    "TLS-RPT": (
        "TLS reporting sends {domain} a daily report of mail other servers couldn't deliver securely.",
        "Add a TLS-RPT record with an address that receives the reports.",
    ),
}
GOOD = {  # area: what it says when the area passes
    "SPF": "SPF says which servers may send as {domain}.",
    "DMARC": "DMARC stops mail pretending to be from {domain} reaching inboxes.",
    "DKIM": "Mail from Microsoft 365 is signed with DKIM.",
    "MTA-STS": "Mail to {domain} has to arrive encrypted (MTA-STS is enforced).",
    "TLS-RPT": "They get reports of mail that couldn't be delivered securely.",
}


@dataclass
class Point:
    """One thing to raise with the prospect."""

    severity: str  # high | medium | low | info
    area: str  # Microsoft 365, Sign-in, Mail, SPF, DMARC, DKIM, MTA-STS, TLS-RPT
    title: str
    why: str = ""
    fix: str = ""
    also: list[str] = field(default_factory=list)  # lesser findings in the same area, raised with this one


@dataclass
class Verdict:
    tone: str  # high | medium | ok (reports/_components.html's verdict)
    label: str
    headline: str
    detail: str = ""


@dataclass
class Result:
    """A stored check, read: what to show on the page and in the PDF."""

    domain: str
    company: str
    health: dnscheck.DomainHealth
    tenant_id: str | None = None
    sign_in: str | None = None  # Managed | Federated | Unknown, from Microsoft's realm page
    brand: str | None = None  # the organisation name Microsoft shows on its sign-in page
    federated_to: str | None = None  # the host sign-in is handed to
    errors: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.company or self.domain

    @property
    def on_microsoft_365(self) -> bool:
        return bool(self.tenant_id)

    @property
    def provider(self) -> str:
        return provider(self.health.mx)

    @property
    def federated(self) -> bool:
        return (self.sign_in or "").lower() == "federated"

    @property
    def points(self) -> list[Point]:
        """What to raise, most serious first: Microsoft 365 and sign-in, then each email weakness."""
        h, domain = self.health, self.domain
        out: list[Point] = []
        if not self.on_microsoft_365:
            elsewhere = f" Their mail is with {self.provider}." if self.provider else ""
            out.append(
                Point(
                    "info",
                    "Microsoft 365",
                    "Not on Microsoft 365",
                    f"Microsoft doesn't know {domain} as a Microsoft 365 domain.{elsewhere}",
                    "Talk about moving them to Microsoft 365, and what you'd look after from day one.",
                )
            )
        elif self.federated:
            to = f" ({self.federated_to})" if self.federated_to else ""
            out.append(
                Point(
                    "medium",
                    "Sign-in",
                    f"Sign-in is handed to another system{to}",
                    "People sign in to Microsoft 365 through a separate identity system, often an on-premises AD FS "
                    "server. It's one more server to patch and keep running, and a common way in for attackers.",
                    "Ask what it is and why; moving sign-in to Microsoft Entra ID is usually simpler and safer.",
                )
            )
        if self.on_microsoft_365 and h.sends_mail and not h.microsoft_365 and not h.behind_gateway:
            out.append(
                Point(
                    "info",
                    "Mail",
                    f"Mail goes to {self.provider or 'another provider'}, not Microsoft 365",
                    f"{domain} has Microsoft 365, but its mail is delivered elsewhere.",
                    "Ask whether email still needs moving; a half-finished migration is common.",
                )
            )
        # One point per area, at its worst finding, so the meeting hears why DMARC matters once.
        by_area: dict[str, list] = {}
        for issue in dnscheck.issues(h, transport=True):
            by_area.setdefault(issue.area, []).append(issue)
        for area, found in by_area.items():
            worst, *rest = sorted(found, key=lambda i: SEVERITY_RANK.get(i.severity, len(SEVERITIES)))
            why, fix = WHY.get(area, ("", ""))
            out.append(
                Point(worst.severity, area, worst.detail, why.format(domain=domain), fix, [i.detail for i in rest])
            )
        return sorted(out, key=lambda p: SEVERITY_RANK.get(p.severity, len(SEVERITIES)))

    @property
    def to_fix(self) -> list[Point]:
        return [p for p in self.points if p.severity != "info"]

    @property
    def good(self) -> list[str]:
        """What's already right, so the meeting isn't only bad news."""
        h = self.health
        if not h.sends_mail and not h.sends_only:
            return []
        words = {**dnscheck.summary(h), **dnscheck.transport_summary(h)}
        out = [GOOD[a].format(domain=self.domain) for a in GOOD if words.get(a) in ("Pass", "Enforced")]
        if self.on_microsoft_365 and not self.federated and self.sign_in:
            out.insert(0, "Sign-in is handled by Microsoft Entra ID.")
        return out

    @property
    def verdict(self) -> Verdict:
        fix = self.to_fix
        serious = [p for p in fix if p.severity == "high"]
        if serious:
            tone, label = "high", "Needs work"
        elif any(p.severity == "medium" for p in fix):
            tone, label = "medium", "Could be better"
        else:
            tone, label = "ok", "In good shape"
        if not fix:
            headline = f"Nothing to fix in {self.name}'s public email set-up."
        else:
            headline = f"{plural(len(fix), 'thing')} to fix in {self.name}'s public email set-up" + (
                f", {len(serious)} of them serious." if serious else "."
            )
        return Verdict(tone, label, headline, serious[0].title if serious else "")

    @property
    def checked(self) -> list[tuple[str, str, str, bool]]:
        """The table of what was read: (area, result in a word or two, what was seen, whether that's a record
        or host name to show as typed rather than words)."""
        h = self.health
        words = {**dnscheck.summary(h), **dnscheck.transport_summary(h)}
        m365 = ("Yes", self.tenant_id, True) if self.on_microsoft_365 else ("No", "Microsoft doesn't list it", False)
        if not self.on_microsoft_365:
            sign_in = ("Not on Microsoft 365", "", False)
        elif self.federated:
            sign_in = ("Federated", self.federated_to or "Handed to another identity system", bool(self.federated_to))
        elif self.sign_in:
            shown = f"Microsoft's sign-in page shows {self.brand}" if self.brand else "Cloud sign-in"
            sign_in = ("Microsoft Entra ID", shown, False)
        else:
            sign_in = (dnscheck.UNKNOWN, "", False)
        if h.unknown("MX"):
            mail = (dnscheck.UNKNOWN, "", False)
        elif h.sends_mail:
            mail = (self.provider, ", ".join(h.mx[:3]), True)
        else:
            mail = ("Receives no mail", "No MX records", False)
        if h.mta_sts_error:
            sts = (h.mta_sts_error, False)
        else:
            sts = (f"mode: {h.mta_sts_mode}" if h.mta_sts_mode else "", True)
        return [
            ("Microsoft 365", *m365),
            ("Sign-in", *sign_in),
            ("Mail delivered to", *mail),
            ("SPF", words["SPF"], h.spf or "", True),
            ("DMARC", words["DMARC"], h.dmarc or "", True),
            ("DKIM (Microsoft 365)", words["DKIM"], ", ".join(s for s, on in h.dkim.items() if on), True),
            ("MTA-STS", words["MTA-STS"], *sts),
            ("TLS reporting", words["TLS-RPT"], h.tls_rpt or "", True),
        ]


def result(row) -> Result | None:
    """A stored check, read; None while it hasn't been read yet."""
    try:
        data = json.loads(row["data"] or "{}")
    except ValueError:
        data = {}
    if not isinstance(data, dict) or not isinstance(data.get("health"), dict):
        return None

    def text(key: str) -> str | None:
        value = data.get(key)
        return value if isinstance(value, str) and value else None

    errors = data.get("errors") if isinstance(data.get("errors"), list) else []
    return Result(
        row["domain"],
        row["company"] or "",
        dnscheck.DomainHealth.from_dict({**data["health"], "domain": row["domain"]}),
        text("tenant_id"),
        text("sign_in"),
        text("brand"),
        text("federated_to"),
        [str(e) for e in errors],
    )
