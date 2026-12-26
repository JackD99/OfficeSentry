"""Computers and phones: what kinds of software are installed, and who makes it. Counts, never whose device."""

from __future__ import annotations

from .categories import topic

REPORT = "software-kinds"

kinds = topic("software").family(
    "Software by kind", "Installed apps we know, sorted by what they're for.", REPORT, "software-by-kind"
)
kinds.add(
    "software-kinds", "All", "Software by kind", "Every app we know by name.", count="kind",
    words="category type installed",
)  # fmt: skip
for key, label, title, about, kind, words, also in (
    (
        "browsers", "Browsers", "Browsers installed", "Each one needs its own updates. Fewer is safer.", "Browser",
        "chrome edge firefox opera brave", (),
    ),
    (
        "storage", "Cloud storage", "Cloud storage apps installed", "Work files may be going to personal accounts.",
        "Cloud storage", "dropbox google drive box icloud mega shadow it", (),
    ),
    (
        "vpn", "VPNs", "VPN apps installed", "A free or personal VPN hides where sign-ins come from.", "VPN",
        "nordvpn expressvpn tunnel", ("protection",),
    ),
    (
        "torrents", "Torrents", "File sharing apps installed", "Pirated software often comes with malware.",
        "File sharing", "torrent bittorrent p2p piracy", ("protection",),
    ),
    (
        "hacking", "Hacking tools", "Hacking and network tools installed",
        "Normal for your engineers. A worry on anybody else's computer.", "Hacking tools",
        "nmap wireshark mimikatz scanner kms", ("protection",),
    ),
    ("games", "Games", "Games installed", "Not a danger, but maybe not for work.", "Games", "steam epic roblox", ()),
    (
        "passwords", "Password managers", "Password managers installed", "Agree on one, and pay for the business plan.",
        "Password manager", "1password lastpass bitwarden keepass", (),
    ),
    (
        "antivirus", "Other antivirus", "Antivirus that isn't Microsoft's", "Two at once slow a computer down.",
        "Other antivirus", "mcafee norton avast sophos bitdefender trial", ("protection",),
    ),
    (
        "chat", "Chat and meetings", "Chat and meeting apps installed", "Work may be talked about outside Teams.",
        "Chat and meetings", "zoom slack whatsapp webex discord", (),
    ),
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
        "developer", "Developer tools", "Developer tools installed", "Who builds things, and what they need updated.",
        "Developer tools", "visual studio code git python docker", (),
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
makers.add(
    "software-makers-rare", "On one device", "Makers whose software is on one device",
    "Somebody installed it for themselves. Check what it is.", only={"times-installed": "1"},
    words="publisher unusual shadow it",
)  # fmt: skip
