"""Email reports about protection policies, senders, mail flow rules and domains, whose rows no detail report has
(``mail_rules_tables.py``)."""

from __future__ import annotations

from .categories import topic

POLICY, WHO, SENDERS = "mail-policy-details", "mail-protection-people", "mail-senders"
RULE, NAMED, DOMAIN = "mail-flow-rule-details", "mail-flow-rule-people", "mail-domain-details"
FALLS_SHORT = ["Junk folder", "Add a header", "Mark the subject", "Redirect", "Nothing"]

# -- Protection settings -------------------------------------------------------------------------

protection = topic("mail-protection")

used = protection.family("Policies in use", "Which policies protect somebody.", POLICY, "which-policies-are-in-use")
used.add(
    "mail-policies-in-use", "All", "Which email policies are in use, and which aren't",
    "And why, for each one that does nothing.", words="active enabled anti-spam anti-phishing",
)  # fmt: skip
used.add(
    "mail-policies-do-nothing", "Do nothing", "Email policies that do nothing",
    "Off, for nobody, or overruled by a preset. Changing these changes nothing.", only={"in-use": "No"},
    words="unused disabled inactive overridden",
)  # fmt: skip

preset = protection.family("Preset protection", "Microsoft's Standard and Strict presets.", POLICY, "preset-protection")
preset.add(
    "mail-presets", "All", "Microsoft's Standard and Strict email presets", "Who each one covers.",
    words="preset security policies eop defender",
)  # fmt: skip
preset.add(
    "mail-presets-off", "Turned off", "Email presets that are turned off",
    "They're the least work: Microsoft keeps them up to date.", only={"on": "No"}, words="disabled standard strict",
)  # fmt: skip

left_out = protection.family("Left out", "Exceptions to policies and presets.", POLICY, "left-out-of-protection")
left_out.add(
    "mail-protection-left-out", "All", "Who is left out of an email policy",
    "Every exception. Ask why each one is there.", words="excluded exempt exceptions",
)  # fmt: skip
left_out.add(
    "mail-protection-people-left-out", "People", "People left out of an email policy by name",
    "Often added for one problem and forgotten.", only={"what-it-is": "Person", "in-use": "Yes"},
    words="excluded exempt exceptions users",
)  # fmt: skip

spam = protection.family("Spam policies", "What each spam policy does.", POLICY, "spam-policies")
spam.add(
    "spam-policies", "All", "What happens to spam under each policy", "Where it goes, and how long it's held.",
    words="anti-spam junk quarantine retention bulk threshold",
)  # fmt: skip
spam.add(
    "spam-policies-phishing-delivered", "Phishing let in", "Spam policies that don't quarantine phishing",
    "People can open it from Junk. Send it to quarantine.",
    only={"in-use": "Yes", "phishing-goes-to": FALLS_SHORT}, words="phish junk delivered",
)  # fmt: skip
spam.add(
    "spam-policies-short-hold", "Held under 30 days", "Spam policies that hold mail for less than 30 days",
    "Wanted mail is gone before anybody looks.", only={"in-use": "Yes"}, most={"days-held": 29},
    words="quarantine retention period",
)  # fmt: skip
spam.add(
    "spam-policies-high-bulk", "Lets bulk mail in", "Spam policies that let most bulk mail through",
    "Microsoft suggests a level of 6 or lower.", only={"in-use": "Yes"}, least={"bulk-level": 7}, sort="-bulk-level",
    words="marketing newsletters bcl threshold",
)  # fmt: skip
spam.add(
    "spam-policies-no-clean-up", "No clean-up", "Spam policies that leave phishing found later in the inbox",
    "Turn on zero-hour auto purge.", only={"in-use": "Yes", "removes-phishing-found-later": "No"}, words="zap purge",
)  # fmt: skip

phish = protection.family("Phishing policies", "How each one handles fakes.", POLICY, "phishing-policies")
phish.add(
    "phishing-policies", "All", "How each phishing policy handles faked senders", "And what warnings people see.",
    words="anti-phishing spoof impersonation safety tips",
)  # fmt: skip
phish.add(
    "phishing-policies-no-impersonation", "No impersonation check", "Phishing policies that ignore impersonation",
    "Mail that copies a colleague's name isn't caught.",
    only={"in-use": "Yes", "looks-for-impersonation": "No"}, words="ceo fraud lookalike",
)  # fmt: skip
phish.add(
    "phishing-policies-no-warning", "No first-time warning", "Phishing policies that don't warn about new senders",
    "A tip on the first message from somebody helps people stop and think.",
    only={"in-use": "Yes", "warns-on-a-first-message": "No"}, words="first contact safety tip",
)  # fmt: skip
phish.add(
    "phishing-policies-ignore-dmarc", "Ignores DMARC", "Phishing policies that ignore the sender's DMARC",
    "The real owner asked for fakes to be refused.",
    only={"in-use": "Yes", "follows-the-sender-s-dmarc": "No"}, words="honor dmarc reject quarantine",
)  # fmt: skip

malware = protection.family("Malware policies", "What happens to infected mail.", POLICY, "malware-policies")
malware.add(
    "malware-policies", "All", "What happens to an infected attachment", "Under each malware policy.",
    words="anti-malware virus zap",
)  # fmt: skip
malware.add(
    "malware-policies-no-file-filter", "Files not blocked", "Malware policies that don't block risky file types",
    "Programs and scripts can arrive as attachments.", only={"in-use": "Yes", "blocks-risky-file-types": "No"},
    words="common attachments filter exe",
)  # fmt: skip

files = protection.family("File types", "Attachments that are blocked by type.", POLICY, "file-types")
files.add(
    "mail-file-types", "All", "Attachment types, and whether each is blocked", "The ones attackers use, and any added.",
    words="extensions common attachments filter exe iso",
)  # fmt: skip
files.add(
    "mail-file-types-let-in", "Risky, let in", "Risky attachment types that aren't blocked",
    "Attackers send these. Hardly anybody needs one by email.",
    only={"risky": "Yes", "blocked": ["No", "For some people"]}, words="extensions exe iso script macro",
)  # fmt: skip
files.add(
    "mail-file-types-blocked", "Blocked", "Attachment types that never get in",
    "Tell anybody waiting for one to share it from OneDrive.", only={"blocked": "Yes"},
    words="extensions missing attachment refused",
)  # fmt: skip

links = protection.family("Safe Links", "Where links are checked.", POLICY, "safe-links-policies")
links.add(
    "safe-links-policies", "All", "Where each Safe Links policy checks links", "Email, Teams and Office files.",
    words="defender url",
)  # fmt: skip
links.add(
    "safe-links-go-anyway", "Can go on anyway", "Safe Links policies that let people past the warning",
    "Somebody in a hurry will click on.", only={"in-use": "Yes", "can-go-on-anyway": "Yes"},
    words="click through allow original url",
)  # fmt: skip
links.add(
    "safe-links-not-teams", "Not in Teams", "Safe Links policies that don't check Teams",
    "Attackers send links in chats too.", only={"in-use": "Yes", "teams": "No"}, words="chat url",
)  # fmt: skip
links.add(
    "safe-links-not-colleagues", "Not colleagues", "Safe Links policies that skip mail between colleagues",
    "A stolen account sends its links from inside.", only={"in-use": "Yes", "mail-between-colleagues": "No"},
    words="internal senders url",
)  # fmt: skip

attachments = protection.family(
    "Safe Attachments", "What happens to a dangerous file.", POLICY, "safe-attachments-policies"
)
attachments.add(
    "safe-attachments-policies", "All", "What each Safe Attachments policy does with a dangerous file",
    "After opening it somewhere safe.", words="defender sandbox detonation",
)  # fmt: skip
attachments.add(
    "safe-attachments-not-blocked", "Not blocked", "Safe Attachments policies that don't stop a dangerous file",
    "It's delivered, or never checked.",
    only={"in-use": "Yes", "what-happens-to-a-dangerous-file": ["Doesn't check", "Delivers it anyway"]},
    words="defender sandbox monitor allow off",
)  # fmt: skip

people = protection.family(
    "Protection by person", "What each mailbox gets.", WHO, "protection-each-person-gets", also=("mailboxes",)
)
people.add(
    "mail-protection-people", "All", "Which email protection each mailbox gets",
    "Strict, Standard, a policy of its own, or the default.", words="preset users policy coverage",
)  # fmt: skip
people.add(
    "mail-protection-different", "Different from most", "Mailboxes protected differently from the rest",
    "Check somebody meant it.", only={"same-as-most": "No"}, words="inconsistent odd exception policy",
)  # fmt: skip
people.add(
    "mail-protection-admins-not-strict", "Admins, not Strict", "Admins who aren't on the Strict phishing preset",
    "Attackers aim for them first. Put them on Strict.", only={"admin": "Yes", "strict-for-phishing": "No"},
    show=("admin",), words="privileged preset",
)  # fmt: skip

senders = protection.family(
    "Allowed and blocked senders", "Who a policy or the allow list names.", SENDERS, "allowed-and-blocked-senders"
)
senders.add(
    "mail-senders", "All", "Every sender that's allowed or blocked by name", "And where each one is set.",
    words="allow list block list whitelist blacklist safe senders",
)  # fmt: skip
senders.add(
    "mail-senders-allowed", "Allowed", "Senders allowed past the spam filter",
    "Their mail isn't checked properly. Remove any that aren't needed.",
    only={"allowed-or-blocked": "Allowed", "in-use": "Yes"}, words="whitelist bypass allow list",
)  # fmt: skip
senders.add(
    "mail-senders-allowed-anybody", "Anybody can use", "Allowed senders that let almost anybody in",
    "Free mail services, and the client's own domains, which attackers fake. Remove these first.",
    only={"anybody-can-use-it": "Yes", "in-use": "Yes"}, words="gmail outlook whitelist own domain spoof",
)  # fmt: skip
senders.add(
    "mail-senders-blocked", "Blocked", "Senders this client has blocked",
    "Look here when somebody's mail never arrives.", only={"allowed-or-blocked": "Blocked"},
    words="blacklist missing mail not arriving",
)  # fmt: skip

# -- Mail flow rules -----------------------------------------------------------------------------

rules = topic("mail-rules")

does = rules.family("What rules do", "A row for each thing a rule does.", RULE, "what-each-rule-does")
does.add(
    "flow-rules-do", "All", "What every mail flow rule does", "One line for each thing it does.",
    words="transport exchange actions",
)  # fmt: skip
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

looks = rules.family("Files", "Attachments a rule looks for.", RULE, "files-each-rule-looks-for")
looks.add(
    "flow-rules-files", "All", "Attachment types that mail flow rules look for", "And what happens to each.",
    words="transport extensions attachment block",
)  # fmt: skip

exempt = rules.family("Left out of rules", "Who a rule doesn't touch.", RULE, "left-out-of-each-rule")
exempt.add(
    "flow-rules-left-out", "All", "Who is left out of each mail flow rule", "People, groups, domains and servers.",
    words="transport exceptions exempt except",
)  # fmt: skip
exempt.add(
    "flow-rules-domains-left-out", "Domains", "Whole domains left out of a mail flow rule",
    "Anybody who fakes the domain is left out too.", only={"what-it-is": "Sender's domain"},
    words="transport exceptions exempt spoof",
)  # fmt: skip

named = rules.family("People in rules", "Everybody a rule names.", NAMED, "people-each-rule-names")
named.add(
    "flow-rules-people", "All", "People that mail flow rules name", "Why each is named, and their account.",
    words="transport users approvers copies",
)  # fmt: skip
named.add(
    "flow-rules-leavers", "Leavers", "Mail flow rules that name somebody who has left",
    "Their account is blocked. Mail may wait for them or go nowhere.", only={"account": "Sign-in blocked"},
    words="transport disabled stale", also=("leavers",),
)  # fmt: skip
named.add(
    "flow-rules-approvers", "Approvers", "People who approve mail for a mail flow rule",
    "Mail waits until one of them answers.", only={"why-they-re-named": "Approves mail"}, words="transport moderator",
)  # fmt: skip

# -- Email domains -------------------------------------------------------------------------------

domains = topic("mail-domains")

setup = domains.family("What records do", "What each domain's DNS says.", DOMAIN, "what-each-domain-s-records-do")
setup.add(
    "mail-domains-go-to", "All", "Where each domain's mail goes", "Microsoft 365, a filter, another server or nowhere.",
    show=("servers",), words="mx dns mimecast proofpoint",
)  # fmt: skip
setup.add(
    "mail-domains-elsewhere", "Not Microsoft 365", "Domains whose mail doesn't come straight to Microsoft 365",
    "Look at that server first when mail is missing.",
    only={"mail-goes-to": ["A filtering service", "Another server"]}, show=("servers",), words="mx gateway filter",
)  # fmt: skip
setup.add(
    "mail-domains-spf-broken", "SPF broken", "Domains whose SPF record doesn't work",
    "Doubled, too long, or naming something that's gone. Real mail lands in Junk.", only={"spf-works": "No"},
    show=("what-s-wrong-with-spf", "spf-lookups"), words="dns lookups permerror duplicate",
)  # fmt: skip
setup.add(
    "mail-domains-spf-open", "SPF lets anybody", "Domains whose SPF record turns nobody away",
    "It names who can send, then lets everybody else in too.",
    only={"everybody-spf-doesn-t-name": ["Lets anybody send", "Says nothing about anybody else"]},
    show=("everybody-spf-doesn-t-name",), words="dns +all ?all neutral",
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

can_send = domains.family("Who can send", "What SPF records allow.", DOMAIN, "what-can-send-as-each-domain")
can_send.add(
    "mail-domains-senders", "All", "What can send mail as each domain", "Services and servers its SPF record names.",
    words="dns spf include third party suppliers",
)  # fmt: skip
can_send.add(
    "mail-domains-senders-unknown", "Not recognised", "Services allowed to send that we don't recognise",
    "Ask the client what each is. Take out any they've stopped using.", only={"service": "Not recognised"},
    words="dns spf include unknown supplier",
)  # fmt: skip

publish = domains.family("Records to publish", "What to add at the DNS host.", DOMAIN, "records-to-publish")
publish.add(
    "mail-records-to-publish", "All", "DNS records to publish for each domain", "The name and value to copy across.",
    words="spf dkim dmarc txt cname fix",
)  # fmt: skip
publish.add(
    "mail-records-dmarc", "DMARC", "DMARC records to publish", "Ready to copy to the DNS host.", only={"for": "DMARC"},
    words="dns txt",
)  # fmt: skip

around = domains.family("Round the filter", "Mail that skips a filter.", DOMAIN, "mail-that-goes-round-the-filter")
around.add(
    "mail-domains-filter", "All", "Domains with another filter in front of Microsoft 365",
    "And whether mail can go round it.", words="mimecast proofpoint barracuda gateway connector",
)  # fmt: skip
around.add(
    "mail-domains-filter-open", "Can go round it", "Domains where mail can go round the filter",
    "Exchange takes mail from anywhere. Lock it to the filter's servers with a connector.",
    only={"can-go-round-it": "Yes"}, words="bypass gateway connector lock direct",
)  # fmt: skip

taken = domains.family("In Exchange", "Domains Exchange takes mail for.", DOMAIN, "domains-exchange-takes-mail-for")
taken.add(
    "mail-domains-accepted", "All", "Domains Exchange takes mail for", "And when each last had any.",
    words="accepted domains default",
)  # fmt: skip
taken.add(
    "mail-domains-quiet", "No mail", "Domains with no mail in 30 days",
    "Nobody writes to them. Lock them so nobody can fake them.", only={"mail-in-the-last-30-days": "No"},
    words="unused quiet parked", also=("mail-traffic",),
)  # fmt: skip
taken.add(
    "mail-domains-passed-on", "Passed on", "Domains whose mail Exchange passes to another server",
    "Mail for somebody unknown is sent on, not refused.",
    only={"where-its-mailboxes-are": ["Some mailboxes are on another server", "Passed on to another server"]},
    words="internal relay external relay hybrid accepted",
)  # fmt: skip
