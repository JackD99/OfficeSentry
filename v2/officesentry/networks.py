"""Who runs the network an address belongs to: "BT", "DigitalOcean, a hosting company".

Microsoft gives each sign-in the number of the network it came from (an autonomous system number). ``networks.xz`` says
whose number that is. It ships with Office Sentry, so no address or number is sent anywhere to find out, and
``scripts/refresh_networks.py`` makes it again from a free public list. It names the network and nothing more: whether
somebody was on a VPN isn't something it knows.
"""

from __future__ import annotations

import logging
import lzma
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

log = logging.getLogger(__name__)

FILE = "networks.xz"  # a line a network, by number: "15169<tab>h<tab>Google LLC"
HOSTING = "h"
# Numbers set aside for examples (RFC 5398), which the demo and the tests use. No real sign-in has one.
EXAMPLES = {
    64496: ("", "Example Broadband"),
    64497: ("", "Example Mobile"),
    64498: (HOSTING, "Example Hosting"),
}


@dataclass(frozen=True)
class Network:
    number: int
    name: str
    hosting: bool = False  # the list has it as a hosting company's: servers, not somebody's home or office

    @property
    def words(self) -> str:
        return f"{self.name}, a hosting company" if self.hosting else self.name


@lru_cache(maxsize=1)
def _list() -> bytes:
    """The list as text. Kept whole and searched, which takes a tenth of the memory a dict of it would."""
    try:
        return b"\n" + lzma.decompress(resources.files(__package__).joinpath(FILE).read_bytes())
    except (OSError, lzma.LZMAError):
        log.exception("The list of networks can't be read, so sign-ins don't say whose network they came from")
        return b"\n"


def owner(number) -> Network | None:
    """Whose network a number is, or None when there's no number or nobody the list knows has it."""
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        return None
    return _owner(number)


@lru_cache(maxsize=1024)
def _owner(number: int) -> Network | None:
    if number in EXAMPLES:
        kind, name = EXAMPLES[number]
        return Network(number, name, kind == HOSTING)
    text, start = _list(), b"\n%d\t" % number
    at = text.find(start)
    if at < 0:
        return None
    kind, _, name = text[at + len(start) : text.index(b"\n", at + 1)].decode().partition("\t")
    return Network(number, name, kind == HOSTING) if name else None
