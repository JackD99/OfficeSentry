"""The figures and the finding the website's front page shows, from the fictional demo data.

``scripts/screenshots.py`` calls ``write()`` each time it makes the example reports, from the public demo's own
clients (``demo_msp.py``), so the front page, the example PDFs and the public demo all say the same. The result is
``website/example.json``, which ``website/build.py`` reads.

Nothing in it but ``date``, the day it was made, depends on that day: the demo is made again every night, and its
dates with it, so the page says "38 days ago" where the demo gives the date. ``tests/test_public_demo_data.py`` fails
when the saved file says anything else than the demo does.

After a change to the demo's data, or to how a figure is worked out, make the file again (about two minutes)::

    cd v2
    python scripts/website_example.py

The front page follows one finding: an administrator with no MFA at Fabrikam Dental Group. What the client
reads comes from their monthly review, and what the engineer sees comes from the finding's own page.
"""

from __future__ import annotations

import json
import re
import subprocess  # noqa: S404 (runs demo_data.py, beside this)
import sys
import tempfile
from contextlib import closing
from pathlib import Path

V2 = Path(__file__).resolve().parents[1]
FILE = V2.parent / "website" / "example.json"
CLIENT = "Fabrikam Dental Group"

CHECK = "admin_mfa"
COMPARED = 3  # the clients the front page compares: the first ones, which its links open by number
SEVERITIES = ("critical", "high", "medium", "low")
# The facts of the finding's page worth showing to someone who has never seen it, and what to call them.
FACTS = {"Admin roles": "Role", "Methods": "MFA methods", "Password last changed": "Password last changed"}
DATED = "Password last changed"  # the finding's page gives its date, then how long ago that was


def build(db, tenant_id: int, now=None) -> dict:
    """What the front page shows, with ``tenant_id`` as the client whose review and finding it follows."""
    from officesentry.reports import branding, finding_sheet, monthly_review, summary

    tenant = db.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
    review = monthly_review.build(db, tenant, now)
    words = summary.monthly(review)
    step = summary.decisions(review, limit=1, anchors=False).lead[0]
    found = db.execute(
        "SELECT * FROM findings WHERE tenant_id = ? AND rule_key = ? AND resolved_at IS NULL ORDER BY id",
        (tenant_id, CHECK),
    ).fetchall()
    worst = [f for f in found if f["severity"] == "critical"]
    if not worst:
        raise LookupError(f"The demo's {tenant['name']} has no administrator without MFA, which the website shows")
    sheet = finding_sheet.build(db, tenant, worst[0], staff=False, now=now)
    evidence = dict(sheet.evidence)
    return {
        "date": f"{review.generated_at:%Y-%m-%d}",
        "msp": branding.load(db).display_name,
        "client": tenant["name"],
        "managed": db.execute("SELECT COUNT(*) FROM tenants").fetchone()[0],
        "review": {
            "title": review.title,
            "label": words.verdict.label,
            "headline": words.verdict.headline,
            "detail": words.verdict.detail,
            "next_step": step.title,
            "figures": [[k.label, _figure(k, review.currency)] for k in _kpis(review, "mfa.registered_pct", "waste")],
        },
        "finding": {
            "check": sheet.title,
            "severity": sheet.severity,
            "account": sheet.subject,
            "facts": [
                [name, _ago(evidence[label]) if label == DATED else _short(evidence[label])]
                for label, name in FACTS.items()
                if label in evidence
            ],
            "meaning": [a.text for a in sheet.attention if "only a password" in a.text],
            "days": sheet.days_open,
            "sources": [name for name, _ in sheet.sources],
            # The other accounts under the same check: an administrator whose registration couldn't be read.
            "unknown": [[_address(f["subject"]), f["detail"].split(":")[0]] for f in found if f["severity"] == "low"],
            # The MFA report's critical rows: the finding's own page has a number that changes with the data.
            "demo": f"/tenants/{tenant_id}/data/mfa?f=accounts-with-a-gap%2Fflag%3Acritical#t-accounts-with-a-gap",
        },
        "clients": [
            _client(db, t, now) for t in db.execute("SELECT * FROM tenants ORDER BY id LIMIT ?", (COMPARED,)).fetchall()
        ],
    }


def _client(db, tenant, now) -> dict:
    """One row of "Compare clients": the monthly review's own figures, and its open findings by severity."""
    from officesentry.reports import monthly_review

    review = monthly_review.build(db, tenant, now)
    score, mfa = _kpis(review, "secure_score.pct", "mfa.registered_pct")
    return {
        "name": tenant["name"],
        "id": tenant["id"],
        "secure_score": _figure(score, review.currency),
        "mfa": _figure(mfa, review.currency),
        "open": [review.counts.get(s, 0) for s in SEVERITIES],
    }


def _kpis(review, *keys: str) -> list:
    by_key = {k.key: k for k in review.kpis}
    return [by_key[key] for key in keys]


def _figure(kpi, currency: str) -> str:
    from officesentry.reports.branding import money

    if kpi.value is None:
        return "Not known"
    return money(kpi.value, currency) if kpi.unit == "currency" else f"{kpi.value:g}{kpi.unit}"


def _short(value) -> str:
    """A fact without its aside: "Global Administrator", not "Global Administrator (Active, Whole directory)"."""
    return re.sub(r" \([^()]*\)$", "", str(value))


def _ago(value) -> str:
    """How long ago a dated fact was: "130 days ago", from "17 Aug 2026 (130 days ago)"."""
    return re.search(r" \(([^()]* ago)\)$", str(value))[1]


def _address(upn: str) -> str:
    """A guest's own address rather than the one Microsoft makes from it (sam_theirs.example#EXT#@ours...)."""
    name, guest, _ = upn.partition("#EXT#")
    return "@".join(name.rsplit("_", 1)) + " (guest)" if guest else upn


def write(db, tenant_id: int, path: Path, date: str | None = None) -> None:
    """Save the figures. ``date`` is the day the example reports were made, when that isn't today."""
    shown = build(db, tenant_id)
    path.write_text(
        json.dumps(shown | {"date": date or shown["date"]}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def main() -> None:
    sys.path.insert(0, str(V2))
    from officesentry.config import load_config
    from officesentry.db import connect

    with tempfile.TemporaryDirectory(prefix="officesentry-example-") as folder:
        make = [sys.executable, str(V2 / "scripts" / "demo_data.py"), "--data-dir", folder, "--public"]
        subprocess.run(make, check=True, cwd=V2)  # noqa: S603
        with closing(connect(load_config(data_dir=Path(folder)).db_path)) as db:
            tenant_id = db.execute("SELECT id FROM tenants WHERE name = ?", (CLIENT,)).fetchone()[0]
            write(db, tenant_id, FILE, json.loads(FILE.read_text(encoding="utf-8"))["date"])
    print(f"Wrote {FILE}")


if __name__ == "__main__":
    main()
