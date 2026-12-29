"""People's own names, for a Summary: whoever runs the business knows them as "Anna Kowalski", not by the address they
sign in with. Only an address the report has already is ever looked up, so this never names anybody new."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import replace

from ..outsiders import from_outside
from ..snapshot import TenantSnapshot
from .cells import in_print
from .papers.model import Owner, in_words

ADDRESS = re.compile(r"(?<![\w.+'’-])[\w.+'’-]+(?:#EXT#)?@[\w-]+(?:\.[\w-]+)+", re.I)
OPENS_WITH = re.compile(r"\d{1,3}(?=[ -][a-z])")


def of(conn, tenant) -> Callable[[], dict[str, str]]:
    """The client's people by address, read only when it's asked for."""
    return lambda: _people(TenantSnapshot(conn, tenant))


def _people(snap: TenantSnapshot) -> dict[str, str]:
    """Names by lower-cased address. A shared mailbox is known by its address, and two people with one name can only
    be told apart by theirs. So is somebody from outside: whoever invited them chose the name, and the address says
    where they're from."""
    boxes = snap.objects("mailboxes", "mailbox") or []
    shared = {b.get("_id") for b in boxes if b.get("RecipientTypeDetails") not in (None, "UserMailbox")}
    shared |= {str(b.get("PrimarySmtpAddress")).lower() for b in boxes if b.get("_id") in shared}
    users = [u for u in snap.objects("users", "user") or [] if isinstance(u.get("displayName"), str)]
    users = [u for u in users if u["displayName"].strip() and "@" not in u["displayName"] and u["_id"] not in shared]
    held = Counter(u["displayName"].strip().lower() for u in users)
    out: dict[str, str] = {}
    for u in users:
        if from_outside(u):
            continue
        for key in ("userPrincipalName", "mail"):
            address = u.get(key)
            if isinstance(address, str) and address and address.lower() not in shared:
                if held[u["displayName"].strip().lower()] == 1:
                    out.setdefault(address.lower(), u["displayName"].strip())
                    out.setdefault(in_print(address).lower(), u["displayName"].strip())
    return out


def say(made: Owner, names: dict[str, str]) -> Owner:
    """A Summary with people by name. What the MSP typed stays as it was typed."""

    def said(text):
        if not isinstance(text, str) or type(text) is not str and "@" not in text:
            return text
        if "@" not in text:
            return in_print(text)
        return ADDRESS.sub(lambda m: names.get(m[0].lower()) or in_print(m[0]), text)

    made.story = replace(
        made.story, headline=said(made.story.headline), deck=said(made.story.deck), inside=said(made.story.inside)
    )
    made.lead = said(made.lead)
    made.text = [t if n < made.typed else said(t) for n, t in enumerate(made.text)]
    if made.text and not made.typed:
        # The first letter is set apart, and "4" isn't one.
        found = OPENS_WITH.match(made.text[0])
        made.text[0] = in_words(int(found[0])).capitalize() + made.text[0][found.end() :] if found else made.text[0]
    made.asks = [replace(a, title=said(a.title), why=said(a.why), you=said(a.you)) for a in made.asks]
    made.figures = [tuple(said(x) for x in f) for f in made.figures]
    made.blocks = [(label, said(value), share, colour) for label, value, share, colour in made.blocks]
    made.lists = [(title, [said(x) for x in lines], more) for title, lines, more in made.lists]
    if made.table:
        made.table = replace(made.table, rows=[tuple(said(v) for v in row) for row in made.table.rows])
    return made
