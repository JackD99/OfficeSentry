"""Computers and phones: what kinds of software are installed, and who makes it. Counts, never whose device."""

from __future__ import annotations

from .categories import topic

REPORT = "software-kinds"

kinds = topic("software").family(
    "Software by kind", "Installed apps we know, sorted by what they're for.", REPORT, "software-by-kind"
)
kinds.add(
    "software-kinds", "All", "Software by kind", "Every app we know by name.", count="kind",
    words="category type installed browsers storage vpn torrent games remote password manager",
)  # fmt: skip
for key, label, title, about, kind, words, also in (
    (
        "runtimes", "Old runtimes", "Old Java, Flash and other runtimes installed",
        "They get no more fixes. Remove them, unless something still needs one.", "Old runtime",
        "java flash silverlight visual c++ python 2", ("protection",),
    ),
    (
        "databases", "Databases", "Databases installed on computers", "Is anybody backing these up?", "Database",
        "sql server mysql postgres express", (),
    ),
    (
        "paid", "Paid software", "Software that usually costs money", "Compare the count with what you bought.",
        "Design and other paid software", "adobe autocad sage visio subscription", ("costs", "waste"),
    ),
):  # fmt: skip
    kinds.add(f"software-{key}", label, title, about, only={"kind": kind}, sort="-devices", words=words, also=also)

makers = topic("software").family(
    "Software by maker", "Whose software is on your computers.", REPORT, "software-by-maker"
)
makers.add(
    "software-makers", "Most installed", "The makers with the most software here",
    "Every app on every device counts once.", sort="-times-installed", top=25, words="publisher vendor supplier",
)  # fmt: skip
