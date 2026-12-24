"""Refresh the domain registries Office Sentry may ask, and the endings names are registered under.

Run from the v2 directory by a maintainer, before a release, then read the diff before committing it::

    PYTHONPATH=. python scripts/refresh_registries.py

A development script, not part of the package: a running Office Sentry never downloads either list, so the only
addresses it can ask are the ones in the release. It writes:

* ``officesentry/registries.json``: each registry's RDAP address and the endings it answers for, from IANA's list.
  Only https addresses are kept, and registries that never give an end date are left out (``domain_names.NO_DATES``).
  ``EXTRA`` adds registries that answer but haven't told IANA yet.
* ``officesentry/public_suffixes.txt``: the endings people register names under ("co.uk"), from the Public Suffix List,
  for the registries above only. That file stays under the list's own licence (MPL 2.0).

``--iana`` and ``--suffixes`` read copies already downloaded instead.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

import requests

from officesentry.domain_names import NO_DATES

IANA = "https://data.iana.org/rdap/dns.json"
SUFFIXES = "https://publicsuffix.org/list/public_suffix_list.dat"
PACKAGE = Path(__file__).resolve().parent.parent / "officesentry"

# Registries that answer at an address of their own but aren't on IANA's list, each tried by hand on 24 December 2026.
# IANA's own entry wins as soon as there is one. One that never gives an end date isn't worth asking: see
# ``domain_names.NO_DATES``.
EXTRA = {
    "io": "https://rdap.identitydigital.services/rdap/",
    "me": "https://rdap.identitydigital.services/rdap/",
    "us": "https://rdap.nic.us/",
}

NOTICE = """\
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at https://mozilla.org/MPL/2.0/.
//
// Part of the Public Suffix List (https://publicsuffix.org), {version}: only the rules
// under the endings in registries.json, in ASCII. Made by scripts/refresh_registries.py; don't edit it by hand.
"""


def plain_https(url: str) -> bool:
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and bool(parts.hostname)
        and parts.netloc == parts.hostname
        and not parts.query
        and not parts.fragment
    )


def registries(iana: dict) -> dict[str, list[str]]:
    """Address: its endings. An ending's first plain https address is used."""
    by_ending: dict[str, str] = dict(EXTRA)
    for endings, urls in iana["services"]:
        url = next((u for u in urls if plain_https(u)), None)
        if url is None:
            print(f"Left out, no https address: {', '.join(endings)}")
            continue
        for ending in set(endings) - NO_DATES:
            by_ending[ending.lower()] = url.rstrip("/") + "/"
    out: dict[str, list[str]] = {}
    for ending, url in sorted(by_ending.items()):
        out.setdefault(url, []).append(ending)
    return dict(sorted(out.items()))


def _ascii(rule: str) -> str:
    return ".".join(part if part == "*" else part.encode("idna").decode("ascii") for part in rule.split("."))


def suffixes(text: str, endings: set[str]) -> str:
    version, section = "", ""
    kept: dict[str, list[str]] = {"ICANN": [], "PRIVATE": []}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("// VERSION:"):
            version = line.removeprefix("// ").strip()
        for name in kept:
            if f"===BEGIN {name} DOMAINS===" in line:
                section = name
        if not line or line.startswith("//") or not section:
            continue
        mark, rule = ("!", line[1:]) if line.startswith("!") else ("", line.split()[0])
        rule = _ascii(rule)
        if "." in rule and rule.rsplit(".", 1)[-1] in endings:
            kept[section].append(mark + rule)
    parts = [NOTICE.format(version=version)]
    for name, rules in kept.items():
        parts.append(f"// ===BEGIN {name} DOMAINS===\n" + "\n".join(sorted(set(rules))) + "\n")
    return "\n".join(parts)


def _read(path: str | None, url: str) -> str:
    if path:
        return Path(path).read_text(encoding="utf-8")
    answer = requests.get(url, timeout=60)
    answer.raise_for_status()
    return answer.content.decode("utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--iana", help="a downloaded copy of IANA's list")
    parser.add_argument("--suffixes", help="a downloaded copy of the Public Suffix List")
    args = parser.parse_args()
    iana = json.loads(_read(args.iana, IANA))
    found = registries(iana)
    data = {"source": IANA, "published": iana["publication"], "registries": found}
    (PACKAGE / "registries.json").write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    endings = {e for listed in found.values() for e in listed} | NO_DATES
    (PACKAGE / "public_suffixes.txt").write_text(suffixes(_read(args.suffixes, SUFFIXES), endings), encoding="utf-8")
    print(f"{len(endings)} endings at {len(found)} addresses")


if __name__ == "__main__":
    main()
