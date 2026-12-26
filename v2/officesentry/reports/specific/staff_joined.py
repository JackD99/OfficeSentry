"""Phone calls by person and number, and shared files with telling names (the rows: ``staff_tables.py``). All but the
telling names are for staff alone, by the marks on their sources."""

from __future__ import annotations

from .categories import topic

callers = topic("calls").family(
    "Calls by person", "Who uses the phone, and who has a number they don't need.", "phone-call-people",
    "phone-calls-by-person",
)  # fmt: skip
callers.add(
    "calls-by-person", "All", "Phone calls by person", "Made, received, minutes and cost.", words="who uses phone users"
)
callers.add(
    "calls-abroad-people", "Abroad", "People who call abroad", "An international plan may cost less.",
    least={"calls-abroad": 1}, sort="-calls-abroad", words="international country expensive plan",
)  # fmt: skip
callers.add(
    "calls-most-costly", "Cost most", "People whose calls cost the most", "Ask what the calls are for.",
    least={"cost": 0.01}, sort="-cost", words="bill charge expensive",
)  # fmt: skip
callers.add(
    "phone-people-never-call", "Never call", "People with a number who never call",
    "They may not need a phone licence.",
    least={"numbers": 1}, most={"calls-made": 0}, sort="calls-received", words="unused silent spare",
    also=("waste", "phone-numbers"),
)  # fmt: skip

lines = topic("calls").family(
    "Calls by number", "Which numbers ring, and which are silent.", "phone-number-calls", "calls-on-each-phone-number",
    also=("phone-numbers",),
)  # fmt: skip
lines.add("calls-by-number", "All", "Calls on each phone number", "The busiest first.", words="busy lines ddi")
lines.add(
    "phone-numbers-silent", "No calls", "Phone numbers with no calls", "A line nobody rings can still cost money.",
    most={"calls": 0}, sort="used-for", words="silent unused quiet dead", also=("waste",),
)  # fmt: skip
lines.add(
    "phone-numbers-rung-nobody", "Rung, not assigned", "Numbers people ring that nobody answers",
    "Point each one at a person or a call queue.", only={"used-for": "Nobody"}, least={"calls": 1}, sort="-calls",
    words="unassigned missed customers",
)  # fmt: skip

telling = topic("shared-files").family(
    "Telling names", "Private papers, going by their names.", "telling-names", "shared-outside-with-telling-names"
)
telling.add(
    "shared-telling-names", "All", "Files shared outside with telling names",
    "Going by English words in the name, such as payroll or passport.",
    words="sensitive confidential personal data gdpr hr finance",
)  # fmt: skip
telling.add(
    "shared-telling-anyone", "Anyone can open", "Telling names anybody with the link can open", "Look at these first.",
    only={"open-to": "Anyone with the link"}, words="sensitive public anonymous", also=("open-links",),
)  # fmt: skip
telling.add(
    "shared-telling-identity", "Passports", "Passports and identity papers shared outside",
    "People's own documents. Take the link off once it's done with.", only={"may-be": "Identity"},
    words="driving licence visa right to work gdpr",
)  # fmt: skip
telling.add(
    "shared-telling-pay", "Pay and banks", "Pay and bank papers shared outside", "Check who they're open to.",
    only={"may-be": ["Pay", "Bank details"]}, words="payroll salary payslip sort code account",
)  # fmt: skip

secrets = topic("shared-files").family(
    "Password and key names", "Files that may hold logins.", "secret-names",
    "shared-outside-named-like-passwords-or-keys",
)  # fmt: skip
secrets.add(
    "shared-secret-names", "All", "Files shared outside named like passwords or keys",
    "Going by the name, in English. Stop sharing each one, then change the password.",
    words="credentials logins secrets keepass certificate",
)  # fmt: skip
