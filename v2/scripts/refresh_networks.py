"""Make ``officesentry/networks.xz`` again: whose network each autonomous system number is.

    python scripts/refresh_networks.py            # downloads the list
    python scripts/refresh_networks.py as.json    # or reads a copy of it

The list is ipverse's as-metadata (https://github.com/ipverse/as-metadata), which is in the public domain (CC0 1.0).
It's put together from the regional internet registries every day. Run this before a release now and then: a network
changes hands rarely, and one the list doesn't have is left unnamed.
"""

from __future__ import annotations

import json
import lzma
import sys
import urllib.request
from pathlib import Path

SOURCE = "https://raw.githubusercontent.com/ipverse/as-metadata/master/as.json"
OUT = Path(__file__).resolve().parents[1] / "officesentry" / "networks.xz"
LONGEST = 80


def lines(rows: list[dict]) -> list[str]:
    out = []
    for row in sorted(rows, key=lambda r: r["asn"]):
        about = row.get("metadata") or {}
        name = " ".join(str(about.get("description") or about.get("handle") or "").split())[:LONGEST].strip()
        if name:
            out.append(f"{int(row['asn'])}\t{'h' if about.get('category') == 'hosting' else ''}\t{name}\n")
    return out


def main() -> None:
    if len(sys.argv) > 1:
        raw = Path(sys.argv[1]).read_bytes()
    else:
        with urllib.request.urlopen(SOURCE, timeout=120) as answer:
            raw = answer.read()
    found = lines(json.loads(raw))
    if len(found) < 50_000:
        sys.exit(f"Only {len(found)} networks in the list, so it was left as it is.")
    OUT.write_bytes(lzma.compress("".join(found).encode(), preset=9 | lzma.PRESET_EXTREME))
    print(f"{len(found):,} networks, {OUT.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
