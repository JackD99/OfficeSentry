"""The demo's software weaknesses: what Defender for Endpoint would say about the software on each client's computers.

Used by ``demo_data.py``. The weaker a client's sign-in security, the more of its computers are behind on updates. The
products are ones people know; the CVE numbers are made up, far past any that have been given out.
"""

from __future__ import annotations

import random

from tests import weaknessdata as wkd

KIT, PROVEN, PUBLISHED, NONE = "ExploitIsInKit", "ExploitIsVerified", "ExploitIsPublic", "NoExploit"

# vendor, name, title, what Defender recommends, how many computers have it out of date (as a share of a badly kept
# client's), and its weaknesses: how many of each severity, and the attack published for the first critical or high one.
PRODUCTS = (
    ("microsoft", "windows_11", "Windows 11", "Update Windows 11", 0.45, (3, 21, 9), PROVEN),
    ("google", "chrome", "Google Chrome", "Update Google Chrome to version 143.0.7499.110", 0.5, (1, 8, 3), KIT),
    ("adobe", "acrobat_reader_dc", "Adobe Acrobat Reader", "Update Adobe Acrobat Reader", 0.35, (2, 9, 4), PUBLISHED),
    ("mozilla", "firefox", "Mozilla Firefox", "Update Mozilla Firefox to version 146.0", 0.15, (0, 6, 5), NONE),
    ("7-zip", "7-zip", "7-Zip", "Update 7-Zip to version 25.01", 0.3, (0, 2, 1), PUBLISHED),
    ("zoom", "meetings", "Zoom Workplace", "Update Zoom Workplace", 0.2, (0, 2, 2), NONE),
    ("microsoft", ".net", "Microsoft .NET", "Update Microsoft .NET", 0.25, (0, 1, 2), NONE),
)
SCORES = {"Critical": 9.8, "High": 8.1, "Medium": 5.5}


def _cves(number: int, counts: tuple[int, int, int], attack: str) -> list[tuple[str, str, str]]:
    """(CVE, severity, attack) for each weakness in product ``number``."""
    severities = [s for s, n in zip(SCORES, counts, strict=True) for _ in range(n)]
    return [(f"CVE-2026-9{number:02d}{i:03d}", s, attack if i == 0 else NONE) for i, s in enumerate(severities)]


def weaknesses(t: dict, managed: list[dict], first: bool, kept: bool = False) -> dict:
    """``weaknessdata``'s constants for one client's Windows computers. On ``kept`` ones nothing with a published attack
    waits for its update, and nothing is past its support date."""
    rng = random.Random(t["name"] + "weaknesses")  # noqa: S311 (demo data, not security)
    neglect = 1.3 - t["mfa"][1]  # from about 0.3 for the best kept client to 0.9
    devices, software, found = [], [], []
    pcs = [d for d in managed if d.get("operatingSystem") == "Windows"]
    for i, d in enumerate(pcs):
        id_, old = f"mde-{d['id']}", d["osVersion"].startswith("10.0.19045")
        system = {"osPlatform": "Windows10" if old else "Windows11", "version": "22H2" if old else "25H2"}
        quiet = i % 16 == 13  # set up, and hasn't said what's on it
        devices.append(
            wkd.device(
                id_,
                f"{d['deviceName'].lower()}.{t['base']}.{t['tld']}",
                d.get("azureADDeviceId"),
                seen=38 if i % 13 == 12 else 0,
                healthStatus="NoSensorData" if quiet else "Active",
                **system,
            )
        )
        behind = [rng.random() < p[4] * neglect * (1.3 if first else 1) * 2 for p in PRODUCTS]
        if kept:
            behind = [late and p[-1] == NONE for late, p in zip(behind, PRODUCTS, strict=True)]
        since = [rng.randint(3, 70) for _ in PRODUCTS]
        if quiet:
            continue
        for number, (vendor, name, *_, counts, attack) in enumerate(PRODUCTS):
            if old and name == "windows_11":
                continue
            cves = _cves(number, counts, attack) if behind[number] else []
            software.append(
                wkd.installed(id_, vendor, name, weaknesses=len(cves), **{"osPlatform": system["osPlatform"]})
            )
            for cve, severity, level in cves:
                found.append(
                    wkd.weakness(id_, vendor, name, cve, severity, level, found=since[number], score=SCORES[severity])
                )
        if i % 9 == 6:  # nothing to install for this one yet
            software.append(wkd.installed(id_, "contoso", "print_agent", "4.2", weaknesses=1))
            found.append(wkd.weakness(id_, "contoso", "print_agent", "CVE-2026-990001", "High", fixed=False, score=7.5))
        if old:
            software.append(wkd.installed(id_, "microsoft", "windows_10", "22H2", ends=("EOS Software", 0)))
            software[-1]["endOfSupportDate"] = "2025-10-14T00:00:00+00:00"
        if i % 8 == 5 and not kept:
            software.append(wkd.installed(id_, "microsoft", "office_2016", "16.0.5495", ends=("EOS Software", 0)))
            software[-1]["endOfSupportDate"] = "2025-10-14T00:00:00+00:00"
        if i % 10 == 2:
            software.append(wkd.installed(id_, "contoso", "scan_station", "7.1", ends=("Upcoming EOS Version", 55)))
    devices.append(wkd.device("mde-new", "desk-spare", onboardingStatus="CanBeOnboarded"))
    return {
        "DEVICES": devices,
        "SOFTWARE": software,
        "WEAKNESSES": found,
        "ADVICE": [wkd.advice(vendor, name, title, text) for vendor, name, title, text, *_ in PRODUCTS],
    }
