"""Computers and phones: which company computer has which app, what each is missing, and what's inside it."""

from __future__ import annotations

from .categories import topic

REPORT = "computer-apps"

having = topic("software").family(
    "Which computers have an app", "Find an app, and see each company computer that has it.", REPORT,
    "apps-and-the-computers-that-have-them",
)  # fmt: skip
having.add(
    "computer-apps", "All", "Which company computers have each app", "Search for the app, then open its list.",
    words="who has installed software inventory find discovered detected laptop program",
)  # fmt: skip
having.add(
    "computer-apps-rare", "On one or two", "Apps on only one or two company computers",
    "Somebody put these on by hand. Check that each is meant to be there.", most={"computers": 2}, sort="computers",
    words="unusual odd rare one-off unapproved shadow it", also=("protection",),
)  # fmt: skip

versions = topic("software").family(
    "Old versions by computer", "Which computers are behind the others.", REPORT, "versions-on-each-computer"
)
versions.add(
    "computer-app-versions", "All", "Versions of each app, and the computers on them",
    "Beside the newest version on any of this client's computers.",
    words="version installed software inventory patch level",
)  # fmt: skip
versions.add(
    "computer-app-versions-behind", "Behind", "Computers on an older version of an app than the others",
    "A newer one already works here. Bring these up to it.", only={"behind": "Yes"}, sort="-computers",
    words="outdated old update patch upgrade", also=("updates",),
)  # fmt: skip

each = topic("software").family("What's on each computer", "One company computer at a time.", REPORT, "each-computer")
each.add(
    "computer-app-lists", "All", "What's installed on each company computer",
    "Useful before you replace or rebuild one.", words="software list rebuild replace migrate new laptop audit",
)  # fmt: skip
each.add(
    "computer-app-lists-most", "Most apps", "Company computers with the most apps",
    "More to keep up to date, and often slower.", sort="-apps", top=25, words="bloat cluttered clean up",
    also=("health",),
)  # fmt: skip

check = topic("software").family(
    "Computers to check", "Company computers with software you may not want there.", REPORT, "software-to-check"
)
for key, label, title, about, kind, words, also in (
    (
        "remote", "Remote access", "Company computers with a remote access tool",
        "Keep the one your team uses. Ask about any other today.", "Remote access",
        "anydesk teamviewer screenconnect rustdesk vnc splashtop scam support", ("protection",),
    ),
    (
        "hacking", "Hacking tools", "Company computers with a hacking or network tool",
        "Normal for an engineer. Ask about it on anybody else's.", "Hacking tools",
        "nmap wireshark mimikatz scanner kms crack", ("protection",),
    ),
    (
        "torrents", "File sharing", "Company computers with a file sharing app",
        "Pirated software often comes with malware. Take these off.", "File sharing",
        "torrent bittorrent utorrent p2p piracy", ("protection",),
    ),
    (
        "ai", "AI tools", "Company computers with an AI tool", "Check that each is one the client allows.", "AI tool",
        "chatgpt copilot claude ollama artificial intelligence shadow ai", (),
    ),
    (
        "games", "Games", "Company computers with games", "Not a danger, but maybe not for work.", "Games",
        "steam xbox epic roblox", (),
    ),
    (
        "vpn", "VPNs", "Company computers with a VPN app", "One nobody here chose can hide where sign-ins come from.",
        "VPN", "nordvpn expressvpn openvpn tunnel", ("protection",),
    ),
    (
        "storage", "Cloud storage", "Company computers with another cloud storage app",
        "Work files may be going to a personal account.", "Cloud storage",
        "dropbox google drive box icloud mega leak", ("protection",),
    ),
    (
        "passwords", "Password managers", "Company computers with a password manager",
        "See who already uses the one you chose.", "Password manager", "1password lastpass bitwarden keepass", (),
    ),
    (
        "antivirus", "Other antivirus", "Company computers with another antivirus",
        "Two at once slow a computer down, and Defender may be off.", "Other antivirus",
        "mcafee norton avast sophos bitdefender trial", ("protection",),
    ),
    (
        "runtimes", "Old runtimes", "Company computers with old Java, Flash or other runtimes",
        "They get no more fixes. Remove them, unless something still needs one.", "Old runtime",
        "java flash silverlight visual c++ python 2", ("protection",),
    ),
    (
        "browsers", "Browsers", "Browsers on each company computer", "Each one needs its own updates.", "Browser",
        "chrome firefox edge brave opera", (),
    ),
    (
        "chat", "Chat and meetings", "Company computers with other chat and meeting apps",
        "Work may be talked about outside Teams.", "Chat and meetings", "zoom slack whatsapp discord", (),
    ),
):  # fmt: skip
    check.add(f"computers-with-{key}", label, title, about, only={"kind": kind}, words=words, also=also)

short = topic("software").family(
    "Missing usual software", "What most computers here have and a few don't.", REPORT, "what-each-computer-is-missing"
)
short.add(
    "computers-usual-apps", "All", "Company computers beside what's usual here",
    "Usual means at least 80% of this client's computers have it.", sort="-missing",
    words="standard software baseline build compare", also=("health",),
)  # fmt: skip
short.add(
    "computers-missing-apps", "Missing some", "Company computers missing software the others have",
    "Often a new or rebuilt computer that wasn't finished.", least={"missing": 1}, sort="-missing",
    words="standard software not installed incomplete setup absent",
)  # fmt: skip

inside = topic("health").family(
    "Memory and edition", "What's inside each company computer.", REPORT, "memory-and-windows-edition"
)
inside.add(
    "computer-memory", "All", "Memory and Windows edition of each company computer", "Smallest memory first.",
    sort="memory-gb", words="ram gb hardware specification sku pro enterprise", also=("devices",),
)  # fmt: skip
inside.add(
    "computer-memory-low", "Under 8 GB", "Company computers with less than 8 GB of memory",
    "Slow with Teams and a browser open. Replace these before you upgrade them.", most={"memory-gb": 7},
    sort="memory-gb", words="ram slow 4gb upgrade replace",
)  # fmt: skip
inside.add(
    "computer-windows-home", "Windows Home", "Company computers on Windows Home",
    "Home doesn't take most of Intune's policies, BitLocker's among them. Move these to Pro.",
    only={"windows-edition": "Home"}, words="edition sku core upgrade pro bitlocker", also=("policies", "encryption"),
)  # fmt: skip
