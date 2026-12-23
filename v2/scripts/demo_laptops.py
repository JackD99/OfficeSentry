"""The demo's laptops: storage and serial numbers, antivirus on each, what it found, and Endpoint analytics.

Used by ``demo_data.py``. Most are healthy. The ones on Windows 10 can't run Windows 11, a few antivirus reports are out
of date or missing, and one computer has a threat nobody has dealt with.
"""

from __future__ import annotations

import random

from tests import laptopdata

TROJAN, UNWANTED = "2147735503", "2147694406"

# Computers whose processors are too old for Windows 11, for the ones still on Windows 10.
OLD_MODELS = {
    "Latitude 7450": "Latitude 7480",
    "ThinkPad T14 Gen 5": "ThinkPad T470",
    "EliteBook 840 G10": "EliteBook 840 G4",
    "EliteBook 840 G5": "EliteBook 840 G4",
    "Surface Laptop 6": "Surface Laptop",
    "OptiPlex 7010": "OptiPlex 7050",
}


def laptops(client: str, managed: list[dict]) -> tuple[list[dict], dict]:
    """The devices with their serial numbers and storage, and ``laptopdata``'s constants for them."""
    rng = random.Random(client + "laptops")  # noqa: S311 (demo data, not security)
    states, starts, ready = dict(laptopdata.ANTIVIRUS), list(laptopdata.PERFORMANCE), list(laptopdata.READINESS)
    on = {threat: list(computers) for threat, computers in laptopdata.INFECTED.items()}
    out = []
    pcs = 0
    for d in managed:
        if not d["id"].startswith("md-") or d.get("operatingSystem") != "Windows":
            out.append({**d, "model": OLD_MODELS[d["model"]]} if d.get("model") == "EliteBook 840 G5" else d)
            continue
        i, pcs = pcs, pcs + 1
        id_, name, old = d["id"], d["deviceName"], d["osVersion"].startswith("10.0.19045")
        total = 255_000_000_000 if old else rng.choice((255_000_000_000, 510_000_000_000, 1_020_000_000_000))
        out.append(
            {
                **d,
                "model": OLD_MODELS.get(d["model"], d["model"]) if old else d["model"],
                "serialNumber": "".join(rng.choice("0123456789BCDFGHJKLMNPQRSTVWXYZ") for _ in range(7)),
                "totalStorageSpaceInBytes": total,
                "freeStorageSpaceInBytes": int(total * (0.05 if i % 12 == 6 else rng.uniform(0.2, 0.75))),
            }
        )
        if i % 14 == 9:
            pass  # Intune has no antivirus report for it
        elif i % 10 == 4:
            states[id_] = laptopdata.antivirus(
                id_, reported=2, signatureUpdateOverdue=True, productStatus="avSignaturesOutOfDate"
            )
        elif i % 17 == 11:
            states[id_] = laptopdata.antivirus(id_, reported=1, quickScanOverdue=True)
        elif i % 19 == 7:
            states[id_] = laptopdata.antivirus(
                id_, malwareProtectionEnabled=False, realTimeProtectionEnabled=False, productStatus="serviceNotRunning"
            )
        else:
            states[id_] = laptopdata.antivirus(id_, reported=rng.randint(0, 2))
        if i % 8 == 3:
            on[UNWANTED].append(laptopdata.infected(id_, name, "quarantined", first=12 + i, changed=12 + i))
        if i % 23 == 15:
            on[TROJAN].append(laptopdata.infected(id_, name, "cleaned", first=40 + i, changed=40 + i))
        slow = old or i % 15 == 8
        starts.append(
            laptopdata.performance(
                id_,
                name,
                boot=rng.randint(95_000, 170_000) if slow else rng.randint(14_000, 38_000),
                login=rng.randint(50_000, 90_000) if slow else rng.randint(8_000, 30_000),
                blue=rng.randint(3, 9) if i % 13 == 2 else rng.choice((0, 0, 0, 1)),
                restarts=rng.randint(2, 14),
                disk="hdd" if old and i % 2 else "ssd",
                health="needsAttention" if slow else "meetingGoals",
            )
        )
        ready.append(
            laptopdata.readiness(id_, name, "notCapable", "processorFamily")
            if old
            else laptopdata.readiness(id_, name, "upgraded")
        )
    return out, {"ANTIVIRUS": states, "INFECTED": on, "PERFORMANCE": starts, "READINESS": ready}
