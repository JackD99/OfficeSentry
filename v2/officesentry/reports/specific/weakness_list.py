"""Computers and phones: every known weakness in installed software, by its number. Counts, never whose device."""

from __future__ import annotations

from .categories import topic

every = topic("protection").family(
    "Every known weakness", "Each weakness by its CVE number.", "weakness-list", "every-weakness"
)
every.add(
    "weaknesses", "All", "Every known weakness", "Which software has each, and on how many devices.",
    words="cve list vulnerabilities vulnerability cvss score defender export insurance",
)  # fmt: skip
every.add(
    "weaknesses-critical", "Critical", "Critical weaknesses",
    "Cyber Essentials gives you 14 days from the day the update comes out.", only={"severity": "Critical"},
    words="cve cvss vulnerabilities worst urgent cyber essentials patch",
)  # fmt: skip
every.add(
    "weaknesses-old", "Over 90 days", "Weaknesses open for over 90 days", "An update isn't getting through somewhere.",
    age={"first-seen-here": "gt90"}, sort="first-seen-here", words="cve oldest unpatched vulnerabilities stale",
)  # fmt: skip
