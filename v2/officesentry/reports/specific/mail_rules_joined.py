"""Email reports about protection policies, senders, mail flow rules and domains, whose rows no detail report has
(``mail_rules_tables.py``)."""

from __future__ import annotations

from .categories import topic

POLICY, WHO, SENDERS = "mail-policy-details", "mail-protection-people", "mail-senders"
RULE, NAMED, DOMAIN = "mail-flow-rule-details", "mail-flow-rule-people", "mail-domain-details"

# -- Protection settings -------------------------------------------------------------------------

protection = topic("mail-protection")

detail = protection.family(
    "Policies one by one", "Which are in use, and what each kind does.", POLICY, "which-policies-are-in-use"
)
detail.add(
    "mail-policies-in-use", "All", "Which email policies are in use, and which aren't",
    "One that's off, for nobody or overruled by a preset does nothing. Changing it changes nothing.", sort="in-use",
    words="active enabled unused disabled inactive overridden anti-spam anti-phishing",
)  # fmt: skip
detail.add(
    "mail-presets", "Presets", "Microsoft's Standard and Strict email presets",
    "Whether each is on, and who it covers. They're the least work: Microsoft keeps them up to date.",
    table="preset-protection", words="preset security policies eop defender turned off disabled",
)  # fmt: skip
detail.add(
    "spam-policies", "Spam", "What happens to spam under each policy",
    "Where spam, bulk mail and phishing go, and how long they're held.", table="spam-policies",
    words="anti-spam junk quarantine retention bulk bcl threshold zap purge phishing delivered",
)  # fmt: skip
detail.add(
    "phishing-policies", "Phishing", "How each phishing policy handles faked senders",
    "Copied names, the sender's own DMARC, and what warnings people see.", table="phishing-policies",
    words="anti-phishing spoof impersonation safety tips first contact ceo fraud lookalike honor dmarc",
)  # fmt: skip
detail.add(
    "malware-policies", "Malware", "What happens to an infected attachment", "Under each malware policy.",
    table="malware-policies", words="anti-malware virus zap common attachments filter exe",
)  # fmt: skip
detail.add(
    "safe-links-policies", "Safe Links", "Where each Safe Links policy checks links",
    "Email, Teams, Office files and mail between colleagues, and whether people can click on anyway.",
    table="safe-links-policies", words="defender url chat internal click through",
)  # fmt: skip
detail.add(
    "safe-attachments-policies", "Safe Attachments", "What each Safe Attachments policy does with a dangerous file",
    "After opening it somewhere safe.", table="safe-attachments-policies",
    words="defender sandbox detonation monitor allow off",
)  # fmt: skip

files = protection.family("File types", "Attachments that are blocked by type.", POLICY, "file-types")
files.add(
    "mail-file-types", "All", "Attachment types, and whether each is blocked", "The ones attackers use, and any added.",
    words="extensions common attachments filter exe iso missing refused",
)  # fmt: skip
files.add(
    "mail-file-types-let-in", "Risky, let in", "Risky attachment types that aren't blocked",
    "Attackers send these. Hardly anybody needs one by email.",
    only={"risky": "Yes", "blocked": ["No", "For some people"]}, words="extensions exe iso script macro",
)  # fmt: skip

left_out = topic("mail-exceptions").family(
    "People left out", "Exceptions to policies and presets.", POLICY, "left-out-of-protection"
)
left_out.add(
    "mail-protection-left-out", "All", "Who is left out of an email policy",
    "Every exception. Ask why each one is there.", words="excluded exempt exceptions",
)  # fmt: skip

people = protection.family(
    "Protection by person", "What each mailbox gets.", WHO, "protection-each-person-gets", also=("mailboxes",)
)
people.add(
    "mail-protection-people", "All", "Which email protection each mailbox gets",
    "Strict, Standard, a policy of its own, or the default. Those unlike the rest come first.", sort="same-as-most",
    words="preset users policy coverage different inconsistent odd",
)  # fmt: skip
people.add(
    "mail-protection-admins-not-strict", "Admins, not Strict", "Admins who aren't on the Strict phishing preset",
    "Attackers aim for them first. Put them on Strict.", only={"admin": "Yes", "strict-for-phishing": "No"},
    show=("admin",), words="privileged preset",
)  # fmt: skip

senders = topic("mail-exceptions").family(
    "Senders by name", "Who a policy or the allow list names.", SENDERS, "allowed-and-blocked-senders"
)
senders.add(
    "mail-senders", "All", "Every sender that's allowed or blocked by name", "And where each one is set.",
    words="allow list block list whitelist blacklist safe senders blocked missing mail not arriving",
)  # fmt: skip
senders.add(
    "mail-senders-allowed", "Allowed", "Senders allowed past the spam filter",
    "Their mail isn't checked properly. Start with free mail services and the client's own domains.",
    only={"allowed-or-blocked": "Allowed", "in-use": "Yes"},
    words="whitelist bypass allow list gmail outlook own domain spoof",
)  # fmt: skip

# -- Mail flow rules -----------------------------------------------------------------------------

rules = topic("mail-rules")

does = rules.family("What rules do", "To the mail they catch, and who they skip.", RULE, "what-each-rule-does")
does.add(
    "flow-rules-refuse", "Refuse or delete", "Mail flow rules that refuse, delete or hold mail",
    "Look here when a message has vanished.", only={"what-it-does": ["Refuses it", "Deletes it", "Quarantines it"]},
    words="transport reject block missing quarantine",
)  # fmt: skip
does.add(
    "flow-rules-change", "Change it", "Mail flow rules that change a message",
    "Footers, warnings, subject tags and headers.",
    only={"what-it-does": ["Adds text to it", "Changes the subject", "Changes a header"]},
    words="transport disclaimer signature external banner prepend",
)  # fmt: skip
does.add(
    "flow-rules-stop-later", "Stop later rules", "Mail flow rules that stop the rules after them",
    "Why a rule further down never runs.", only={"what-it-does": "Stops later rules"},
    words="transport order priority processing",
)  # fmt: skip

does.add(
    "flow-rules-files", "Files", "Attachment types that mail flow rules look for", "And what happens to each.",
    table="files-each-rule-looks-for", words="transport extensions attachment block",
)  # fmt: skip
does.add(
    "flow-rules-left-out", "Left out", "Who is left out of each mail flow rule",
    "People, groups, domains and servers. Anybody who fakes a domain that's left out is left out too.",
    table="left-out-of-each-rule", words="transport exceptions exempt except spoof",
)  # fmt: skip

named = rules.family("People in rules", "Everybody a rule names.", NAMED, "people-each-rule-names")
named.add(
    "flow-rules-people", "All", "People that mail flow rules name",
    "Who gets copies, who approves, and whether they can still sign in.",
    words="transport users approvers moderator copies",
)  # fmt: skip
named.add(
    "flow-rules-leavers", "Leavers", "Mail flow rules that name somebody who has left",
    "Their account is blocked. Mail may wait for them or go nowhere.", only={"account": "Sign-in blocked"},
    words="transport disabled stale", also=("leavers",),
)  # fmt: skip

# -- Email domains -------------------------------------------------------------------------------

domains = topic("mail-domains")

setup = domains.family("What records do", "What each domain's DNS says.", DOMAIN, "what-each-domain-s-records-do")
setup.add(
    "mail-domains-go-to", "All", "Where each domain's mail goes", "Microsoft 365, a filter, another server or nowhere.",
    show=("servers",), words="mx dns mimecast proofpoint gateway elsewhere",
)  # fmt: skip
setup.add(
    "mail-domains-dmarc-ready", "Ready for stricter", "Domains ready for stricter DMARC",
    "SPF and DKIM work, so fakes can be turned away.", only={"ready-for-stricter-dmarc": "Yes"},
    show=("what-dmarc-does-with-fakes", "next-step-for-dmarc"), words="dns quarantine reject enforcement",
)  # fmt: skip
setup.add(
    "mail-domains-dmarc-gaps", "DMARC gaps", "Domains whose DMARC leaves a gap",
    "It skips subdomains or part of the mail, or there are two records.", only={"dmarc-has-gaps": "Yes"},
    show=("what-dmarc-does-with-fakes", "dmarc-gaps"), words="dns sp pct duplicate",
)  # fmt: skip
setup.add(
    "mail-domains-dmarc-no-reports", "Nobody gets reports", "Domains with DMARC that reports to nobody",
    "Nobody finds out who is faking them.",
    only={"somebody-gets-dmarc-reports": "No"}, but={"what-dmarc-does-with-fakes": "No record"},
    show=("what-dmarc-does-with-fakes", "somebody-gets-dmarc-reports"), words="dns rua aggregate",
)  # fmt: skip

can_send = domains.family(
    "Who can send as each domain", "What SPF records allow.", DOMAIN, "what-can-send-as-each-domain"
)
can_send.add(
    "mail-domains-senders", "All", "What can send mail as each domain",
    "Services and servers its SPF record names. Ask the client about any we don't recognise.",
    words="dns spf include third party suppliers unknown",
)  # fmt: skip

publish = domains.family("Records to publish", "What to add at the DNS host.", DOMAIN, "records-to-publish")
publish.add(
    "mail-records-to-publish", "All", "DNS records to publish for each domain", "The name and value to copy across.",
    words="spf dkim dmarc txt cname fix host copy",
)  # fmt: skip

setup.add(
    "mail-domains-filter", "Another filter", "Domains with another filter in front of Microsoft 365",
    "And whether mail can go round it. If it can, lock Exchange to the filter's servers with a connector.",
    table="mail-that-goes-round-the-filter", sort="-can-go-round-it",
    words="mimecast proofpoint barracuda gateway connector bypass lock direct",
)  # fmt: skip

setup.add(
    "mail-domains-accepted", "In Exchange", "Domains Exchange takes mail for",
    "When each last had any, and whether it's passed on to another server.", table="domains-exchange-takes-mail-for",
    words="accepted domains default internal relay external hybrid unused quiet parked", also=("mail-traffic",),
)  # fmt: skip
