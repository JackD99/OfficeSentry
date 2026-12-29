"""Papers about computers and phones, Azure, and what Microsoft is changing."""

from __future__ import annotations

from ...text import counted, verb
from .. import cover_pictures as pictures
from .. import cover_pictures_devices as drawn
from ..cells import display
from .model import Answer, Ask, Bit, Block, Owner, Paper, Read, Story, Table, Where, blank, number

LEARN = "https://learn.microsoft.com/"


def _starts(column: str, *words: str):
    """Rows whose cell starts with one of these, for ``Block.only``."""
    return lambda row: str(row.get(column) or "").startswith(words)


def _parts(cell) -> list[str]:
    """What a list cell lists."""
    return [str(p) for p in getattr(cell, "parts", None) or ([] if blank(cell) else [cell])]


def _names(names: list[str]) -> str:
    """ "Ann, Bob and Cat"."""
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _older(cell, days: int) -> bool:
    """Whether a "2026-06-11 (200d)" was more than that many days before the data was read."""
    age = getattr(cell, "days", None)
    return age is not None and age > days


def _split(*parts: tuple[str, int, str]) -> list[tuple[str, str, float, str]]:
    """Blocks drawn to scale, from (words, how many, colour). Nothing when there's only one of them."""
    some = [p for p in parts if p[1]]
    whole = sum(n for _, n, _ in some)
    return [(words, f"{n:,}", n / whole, colour) for words, n, colour in some] if len(some) > 1 else []


def _of(n: int, whole: int, noun: str, many: str = "") -> str:
    """So many of theirs, to start a sentence with: "Two of your 36 computers", "All 36 of your computers", or "Your
    only computer". The verb after it goes by ``n``."""
    many = many or f"{noun}s"
    if whole == 1:
        return f"Your only {noun}"
    return f"All {whole:,} of your {many}" if n == whole else f"{number(n)} of your {whole:,} {many}"


# -- Devices --------------------------------------------------------------------------------------------------------


NEEDS = "Needs attention"


def _problem(*words: str):
    """Devices with a problem that ends or starts with one of these."""
    return lambda row: any(p.startswith(words) or p.endswith(words) for p in _parts(row.get("Problems")))


def _devices_answer(r: Read) -> Answer | None:
    managed, failing = r.count("Managed devices"), r.count("Not compliant")
    if not managed or failing is None:
        return None
    good = sum(d["compliance"] == "compliant" for d in r.facts.values())
    other = managed - good - failing
    bits = [
        Bit("Compliant", f"{good:,}", good, "blue"),
        Bit("Not compliant", f"{failing:,}", failing, "red"),
        Bit("Not decided yet", f"{other:,}", other, "slate"),
    ]
    say = f"Of {counted(managed, 'managed device')}."
    return Answer(
        f"{failing:,} not compliant" if failing else f"{good:,} compliant",
        f"{say} A device with several problems is under each job that puts one right." if failing else say,
        [b for b in bits if b.amount],
        ("Managed devices", "Not compliant"),
    )


def _in_plain_words(problems) -> str:
    """A device's problems, for somebody who doesn't work in IT."""
    out = []
    for p in _parts(problems):
        if p == "Not encrypted":
            out.append("Not encrypted")
        elif p.endswith("past support"):
            out.append("Windows no longer updated")
        elif p.startswith("No check-in"):
            out.append("Not seen for 30 days")
        elif p.startswith("Jailbroken"):
            out.append("Phone's own protection removed")
    if not out and "Not compliant" in _parts(problems):
        out.append("Fails a security rule")
    return ", ".join([out[0], *(o[0].lower() + o[1:] for o in out[1:])] if out else []).replace("windows", "Windows")


def _devices_owner(r: Read) -> Owner | None:
    managed, failing, bare = r.count("Managed devices"), r.count("Not compliant"), r.count("Not encrypted")
    past, quiet = r.count("Windows past support"), r.count("Not checking in")
    if not managed or None in (failing, bare, past, quiet):
        return None
    computers, good = sum(bool(d["computer"]) for d in r.facts.values()), managed - failing
    text, asks = [], []
    if failing:
        text.append(
            f"We look after {counted(managed, 'device')} for you, computers and phones together. {number(failing)} "
            f"{verb(failing, 'breaks', 'break')} at least one of the security rules set for them."
        )
    else:
        text.append(
            f"We look after {counted(managed, 'device')} for you, computers and phones together. Not one breaks "
            "the security rules set for them."
        )
    if bare:
        text.append(
            "Encryption scrambles what's on a computer. If an encrypted one is lost, all you've lost is a computer. "
            f"{number(bare)} of yours {verb(bare, 'has', 'have')} no encryption, so whoever found "
            f"{verb(bare, 'it', 'one')} could read the files on it."
        )
        asks.append(
            Ask(
                "Turn on encryption",
                f"{number(bare)} {verb(bare, 'computer needs', 'computers need')} it. It runs in the background while "
                "people work, and we keep a recovery key for each one.",
                f"Ask {verb(bare, 'its user', 'their users')} to leave {verb(bare, 'it', 'them')} switched on and "
                "plugged in for an afternoon.",
            )
        )
    if past:
        text.append(
            f"{number(past)} {verb(past, 'device runs', 'devices run')} a version of Windows that Microsoft has "
            "stopped updating. Any weakness found in it now stays open, unless Microsoft is paid for longer support."
        )
        asks.append(
            Ask(
                "Move off the old Windows",
                "Some computers can take the current Windows at no charge. The ones that can't are due to be replaced, "
                "and we'd price those with you.",
                "Tell us about any program that only works on the old version.",
            )
        )
    if quiet:
        text.append(
            f"{number(quiet)} {verb(quiet, 'device hasn', 'devices haven')}'t been in touch for 30 days, so "
            f"{verb(quiet, 'it gets', 'they get')} no updates from us. {verb(quiet, 'It', 'They')} may be in a "
            "drawer, or gone."
        )
        asks.append(
            Ask(
                f"Find the {verb(quiet, 'one that has', 'ones that have')} gone quiet",
                "If one is lost, we can tell it to erase itself the next time it goes online. We need to know which.",
                f"Ask who has {verb(quiet, 'it', 'each of them')}. The names are in the list below.",
            )
        )
    all_of = lambda ink: drawn.small_laptops(ink, managed, past or quiet or failing)  # noqa: E731
    if bare:
        story = Story(
            f"{number(bare)} {verb(bare, 'computer isn', 'computers aren')}'t encrypted",
            f"{_of(bare, computers, 'computer')} could be read by whoever found {verb(bare, 'it', 'them')}.",
            lambda ink: drawn.small_laptops(ink, computers, bare),
            "Whoever finds one can read it",
        )
    elif past:
        says = f"{number(past)} of your devices {verb(past, 'runs', 'run')} a Windows that Microsoft no longer updates."
        story = Story(f"Old Windows on {counted(past, 'computer')}", says, all_of)
    elif quiet:
        says = f"{_of(quiet, managed, 'device')} {verb(quiet, 'hasn', 'haven')}'t been seen for 30 days."
        story = Story(f"{number(quiet)} {verb(quiet, 'device', 'devices')} not seen lately", says, all_of)
    elif failing:
        says = f"{_of(failing, managed, 'device')} {verb(failing, 'breaks', 'break')} a security rule."
        story = Story(f"{number(failing)} {verb(failing, 'device needs', 'devices need')} a fix", says, all_of)
        asks.append(
            Ask(
                "Let us put them right",
                "Most of these take a few minutes each, and some only need a restart.",
                "Ask the people in the list below to leave their computer on for us.",
            )
        )
    else:
        story = Story(
            "No problems on any device",
            f"{_of(managed, managed, 'device')} {verb(managed, 'is', 'are')} in good order.",
            all_of,
        )
        text.append(
            "Every computer is encrypted and runs a Windows that still gets updates, and every device has been in "
            "touch in the last 30 days. There's nothing you need to do."
        )
    rows = [(str(x["Device"]), str(x["User"] or "Nobody"), _in_plain_words(x["Problems"])) for x in r.rows(NEEDS)]
    rows = [x for x in rows if x[2]]
    return Owner(
        story,
        "",
        text,
        [
            (f"{bare:,} of {computers:,}", "computers not encrypted", ""),
            (f"{past:,}", "on a Windows that's no longer updated", ""),
            (f"{quiet:,}", "not seen for 30 days", ""),
        ],
        _split(("Keep every rule", good, "teal"), ("Break at least one", failing, "red")),
        asks,
        Table(
            "Which ones",
            ("Device", "Who has it", "What's wrong"),
            rows,
            "The most serious {shown} of {all}. We can send you them all.",
        )
        if rows
        else None,
    )


DEVICES = Paper(
    letter="It shows which of your computers and phones are encrypted, up to date and still in touch.",
    answer=_devices_answer,
    chart=False,
    blocks=(
        Block(
            "Why devices aren't compliant",
            "Fix the settings that devices fail",
            "Start at the top: one change can clear several devices. After it, open the device in "
            f"[Intune](devices) and choose [Sync]({LEARN}intune/device-management/actions/sync), so its compliance is "
            "worked out again now and not at its next check-in.",
            short="Failed settings",
            colour="red",
            noun="setting",
            columns=("Setting", "Devices", "What to do"),
            widths=(32, 10, 58),
        ),
        Block(
            NEEDS,
            "Clear the devices that aren't compliant",
            "What each one fails is under its name. If a Conditional Access policy asks for a compliant device, these "
            "people may be locked out of something already, so do them first.",
            short="Not compliant",
            colour="red",
            noun="device",
            name="Device",
            under=("User", "Operating system", "Why"),
            only=_problem("Not compliant", "Jailbroken"),
            ungrouped=True,
        ),
        Block(
            NEEDS,
            "Turn on encryption",
            f"Give them an [Intune disk encryption policy]({LEARN}intune/device-configuration/endpoint-security/"
            "encrypt-bitlocker-windows). With an Entra joined computer it saves the recovery key too. Check the key is "
            "there before anybody restarts.",
            short="Not encrypted",
            colour="critical",
            noun="computer",
            name="Device",
            under=("User", "Operating system"),
            only=_problem("Not encrypted"),
            ungrouped=True,
        ),
        Block(
            NEEDS,
            "Replace or upgrade Windows that gets no updates",
            f"Check each against [what Windows 11 needs]({LEARN}windows/whats-new/windows-11-requirements), then "
            "upgrade it or plan its replacement. One that has to stay on Windows 10 needs "
            f"[Extended Security Updates]({LEARN}windows/whats-new/extended-security-updates), which cost more each "
            "year.",
            short="Out of support",
            colour="red",
            noun="computer",
            name="Device",
            under=("User", "Operating system"),
            only=_problem("past support"),
            ungrouped=True,
        ),
        Block(
            NEEDS,
            "Find the devices that stopped checking in",
            "Ask the person first: it may be in a drawer. Turn it on, connect it and sync it. If it's gone, "
            f"[retire or wipe it in Intune](devices). Deleting it there [also retires it]({LEARN}intune/"
            "device-management/actions/delete), so save its recovery key first.",
            short="Not checking in",
            colour="amber",
            noun="device",
            name="Device",
            under=("User", "Operating system"),
            only=_problem("No check-in"),
            ungrouped=True,
        ),
        Block(
            NEEDS,
            "Save the missing BitLocker recovery keys",
            "Without its key, a computer that asks for one after a firmware update can't be opened. Run "
            f"[BackupToAAD-BitLockerKeyProtector]({LEARN}powershell/module/bitlocker/"
            "backuptoaad-bitlockerkeyprotector) on each, or send it from Intune as a script.",
            short="Recovery keys",
            colour="amber",
            noun="computer",
            name="Device",
            under=("User", "Operating system"),
            only=_problem("recovery key saved in Entra ID"),
            ungrouped=True,
        ),
        Block(
            NEEDS,
            "Look for these recovery keys in Active Directory",
            "These are hybrid joined, so their keys may be on the office server, where Office Sentry can't look. If "
            "one isn't there, save it the same way as the others.",
            short="Hybrid keys",
            colour="slate",
            noun="computer",
            name="Device",
            under=("User", "Operating system"),
            only=_problem("Encrypted, no BitLocker recovery key"),
            ungrouped=True,
        ),
        Block(
            "Local admin passwords",
            "Give each computer its own admin password",
            "Turn on LAPS in Entra ID (Devices > Device settings), then give these computers a "
            f"[Windows LAPS policy]({LEARN}intune/device-security/laps/deploy-policy) in Intune that backs up to "
            "Microsoft Entra ID. Do both: the policy fails without the setting.",
            short="Admin passwords",
            colour="blue",
            noun="computer",
            name="Device",
            when="Last seen",
            only=lambda row: str(row.get("Password backed up")) == "No" and str(row.get("Join type")) == "Entra joined",
            ungrouped=True,
        ),
        Block(
            NEEDS,
            "Move Home and Pro computers to the next Windows 11",
            "Updates for this release have ended for Home and Pro, but not for Enterprise, and Microsoft doesn't say "
            "here which edition each one has. Moving them all to the newest release settles it: do it with a "
            "[feature update policy or update ring](intune).",
            short="Home and Pro",
            colour="amber",
            noun="computer",
            name="Device",
            under=("User", "Operating system"),
            only=_problem("(Home and Pro)"),
            ungrouped=True,
        ),
        Block(
            "Entra ID device records",
            "Clear out records of devices that are gone",
            "Disable each one, wait a few weeks in case somebody asks, and only then delete it: "
            f"[a deleted record can't be brought back]({LEARN}entra/identity/devices/manage-stale-devices), and any "
            "BitLocker key saved with it goes too. Leave Autopilot devices alone.",
            short="Old records",
            colour="slate",
            noun="record",
            name="Device",
            under=("Operating system", "Join type", "registered {Registered}"),
            when="Last seen",
            only=lambda row: _older(row.get("Last seen"), 90) and str(row.get("Enabled")) == "Yes",
            ungrouped=True,
        ),
        Block(
            NEEDS,
            title="Windows that loses support soon",
            noun="computer",
            name="Device",
            under=("User", "Problems"),
            only=lambda row: any("support ends" in p for p in _parts(row.get("Problems"))),
            ungrouped=True,
        ),
        Block(
            NEEDS,
            title="Personal computers that aren't encrypted",
            how="They belong to the people who use them, so they aren't counted with yours. Decide whether company "
            "files may be on one. If so, ask its owner to turn on encryption.",
            noun="computer",
            name="Device",
            under=("User", "Operating system"),
            only=_problem("Personal computer, not encrypted"),
            ungrouped=True,
        ),
        Block("Operating systems", title="What they run"),
        Block(
            "Managed devices",
            title="Every managed device",
            most=120,
            name="Device",
            under=("User", "Operating system"),
            when="Last check-in",
            ungrouped=True,
        ),
    ),
    owner=_devices_owner,
    beside=("BitLocker recovery keys",),
)


# -- Hybrid identity ------------------------------------------------------------------------------------------------


def _hybrid_answer(r: Read) -> Answer | None:
    state, synced = r.said("Directory sync"), r.count("Synced accounts")
    every = next((x["Total"] for x in r.rows("Accounts by source") if x["Accounts"] == "All accounts"), None)
    if not state or synced is None or not every:
        return None
    last = next((x for x in r.rows("Sync status") if x["Setting"] == "Directory sync runs"), None)
    if state == "Off":
        say = (
            f"All {every:,} accounts are managed in Microsoft 365. There's no on-premises Active Directory behind them."
        )
        big = "Cloud only" if not synced else "Sync is off"
        if synced:
            say = f"{synced:,} of {every:,} accounts still say they came from on-premises Active Directory."
    else:
        big = {"Running": "Sync is running", "Late": "Sync is late", "Stopped": "Sync has stopped"}.get(
            state, "Sync isn't known"
        )
        say = f"Last sync: {last['Last run (UTC)']}, UTC." if last and not blank(last["Last run (UTC)"]) else ""
    bits = [
        Bit("Cloud-only accounts", f"{every - synced:,}", every - synced, "blue"),
        Bit("Synced from Active Directory", f"{synced:,}", synced, "slate"),
    ]
    return Answer(big, say, [b for b in bits if b.amount], ("Directory sync", "Synced accounts"))


def _hybrid_owner(r: Read) -> Owner | None:
    state, synced = r.said("Directory sync"), r.count("Synced accounts")
    every = next((x["Total"] for x in r.rows("Accounts by source") if x["Accounts"] == "All accounts"), None)
    if synced is None or not every or state not in ("Off", "Running", "Late", "Stopped"):
        return None
    if state == "Off":
        if synced:
            return None
        return Owner(
            Story(
                "No server behind your accounts",
                f"All {every:,} of your accounts live in Microsoft 365, with no office server behind them.",
                lambda ink: drawn.between(ink, "cloud"),
                "Every account in one place",
            ),
            "This is the simplest way to run it, and there's nothing for you to do.",
            [
                "Some companies keep their list of staff on a server in the office and copy it to Microsoft 365. If "
                "that server breaks, or somebody breaks into it, their email and files are affected too.",
                f"You don't have that link. Your {every:,} accounts, visitors from other companies included, are "
                "looked after in one place.",
                "When somebody joins or leaves, it's one change, and it counts straight away.",
            ],
            [(f"{every:,}", "accounts in Microsoft 365", ""), ("0", "copied from an office server", "")],
            feet=[(f"{every:,}", "accounts in Microsoft 365"), ("0", "copied from an office server")],
        )
    admins, clashes, passwords = r.rows("Synced admin accounts"), r.count("Sync clashes") or 0, ""
    for x in r.rows("Sync status"):
        if x["Setting"] == "Password hash sync" and x["Value"] in ("Late", "Stopped"):
            passwords = str(x["Value"])
    text = [
        f"{_of(synced, every, 'account')} {verb(synced, 'is', 'are')} kept on a server in your "
        "office and copied to Microsoft 365. New starters, leavers and changes of name are made there first."
    ]
    asks = []
    if state != "Running":
        text.append(
            "That copying has stopped, or is late. Until it's back, somebody you close an account for on the server "
            "can still sign in to their email, and new starters have no account here."
        )
        asks.append(
            Ask(
                "Get the copying going again",
                "We'd look at the server first. Changes made in the meantime are caught up by themselves.",
                "Tell us about anybody who has left lately, so we can close those accounts by hand today.",
            )
        )
    elif passwords:
        text.append(
            "The list is being copied, but new passwords aren't. Somebody who changes theirs in the office still has "
            "the old one for email."
        )
        asks.append(Ask("Get passwords copied again", "It's a setting on the same server, and quick to put back."))
    if admins:
        n = len(admins)
        text.append(
            f"{number(n)} {verb(n, 'person who runs', 'people who run')} your Microsoft 365 {verb(n, 'has', 'have')} "
            "an account that's kept on that server. Anybody who broke into the server could become them, and reach "
            "everything."
        )
        asks.append(
            Ask(
                "Keep the two apart",
                "We'd give each of them a separate account, only for running Microsoft 365. Their everyday one stays "
                "as it is.",
                "Tell us if any of them no longer needs that access.",
            )
        )
    if clashes:
        text.append(
            f"{number(clashes)} {verb(clashes, 'address is', 'addresses are')} claimed twice, so email sent there "
            "doesn't reach one of the two."
        )
        asks.append(
            Ask(
                "Sort out the shared addresses",
                "Each address can belong to one account or group.",
                "Tell us who should keep each one.",
            )
        )
    if state != "Running":
        head, says = (
            "Changes aren't reaching Microsoft 365",
            "Somebody whose account you close on your office server can still sign in to their email.",
        )
    elif passwords:
        head, says = (
            "New passwords aren't being copied",
            "Your list of staff reaches Microsoft 365, but somebody who changes a password in the office keeps the old "
            "one for email.",
        )
    elif admins:
        n = len(admins)
        head, says = (
            f"{number(n)} {verb(n, 'administrator', 'administrators')} on your server",
            f"Whoever broke into your office server could take over Microsoft 365 through {verb(n, 'it', 'them')}.",
        )
    elif clashes:
        head, says = (
            f"{number(clashes)} {verb(clashes, 'address', 'addresses')} claimed twice",
            "Email sent there doesn't reach one of the two.",
        )
    else:
        head, says = "Staff list copied on time", "Your office server and Microsoft 365 agree on who works for you."
    works = state == "Running" and not passwords
    story = Story(head, says, lambda ink: drawn.between(ink, "on" if works else "off"))
    if not asks:
        text.append("Everything is up to date on both sides, and there's nothing you need to do.")
    figures = [(f"{synced:,} of {every:,}", "accounts copied from your server", "")]
    if admins:
        figures.append((f"{len(admins):,}", "administrators kept on it", ""))
    return Owner(story, "", text, figures, asks=asks)


HYBRID = Paper(
    letter="It shows whether your accounts are kept on an office server or in Microsoft 365, and what isn't copied.",
    answer=_hybrid_answer,
    chart=False,
    figures=("Synced admins", "Sync clashes", "Federated domains"),
    beside=("Accounts by source",),
    blocks=(
        Block(
            "Sync status",
            "Get directory sync running again",
            "On the sync server, open Synchronization Service Manager and look at the last run, then check the server "
            "has room, is online and its service is started. While it's stopped, close leavers' accounts "
            "[in Entra ID](people) too: disabling them in Active Directory doesn't reach Microsoft 365.",
            short="Sync",
            colour="critical",
            noun="problem",
            columns=("Setting", "Value", "Last run (UTC)"),
            only=_starts("Value", "Stopped", "Late", "No record", "Couldn't"),
        ),
        Block(
            "Synced admin accounts",
            "Move admin roles to cloud-only accounts",
            "Make each admin a separate account [in Entra ID](people) with MFA, give it the role, test it, and only "
            f"then take the role off the synced one. Microsoft [advises against synced admins]({LEARN}entra/identity/"
            "role-based-access-control/best-practices). Keep two cloud-only emergency accounts.",
            short="Synced admins",
            colour="red",
            noun="admin",
            name="Account",
            under=("Roles",),
            group="Enabled",
            ungrouped=True,
        ),
        Block(
            "Sync clashes",
            "Give each clashing address one owner",
            "Decide who keeps the address, then change the other one in Active Directory, never in Microsoft 365. "
            f"Microsoft [holds the address back]({LEARN}entra/identity/hybrid/connect/"
            "how-to-connect-syncservice-duplicate-attribute-resiliency) until then and puts it right by itself after.",
            short="Clashes",
            colour="amber",
            noun="address",
            columns=("Name", "Type", "What clashes", "Address", "Already used by", "Since"),
        ),
        Block(
            "Domains",
            title="How each domain signs in",
            name="Domain",
            under=("Sign-in", "Used for"),
            ungrouped=True,
        ),
        Block("Sync status", title="When sync last ran", only=lambda row: not blank(row.get("Last run (UTC)"))),
    ),
    owner=_hybrid_owner,
)


# -- Laptop protection ----------------------------------------------------------------------------------------------

STATES = (  # as the report names them, worst first: a colour, and what an owner is told
    ("Threat to deal with", "critical", "Has a threat on it"),
    ("Clean-up not finished", "critical", "Needs its clean-up finished"),
    ("Defender is off", "red", "Protection is switched off"),
    ("Out of date", "amber", "Protection is out of date"),
    ("Scan overdue", "amber", "Hasn't been scanned lately"),
    ("Not known", "slate", "Not known"),
    ("Protected", "blue", "Protected"),
)


def _protection(r: Read) -> dict[str, int]:
    """How many computers are in each state."""
    found = [str(x["Protection"]) for x in r.rows("Every computer")]
    return {name: found.count(name) for name, _, _ in STATES}


def _protection_answer(r: Read) -> Answer | None:
    good, n = r.count("Protected"), _protection(r)
    if good is None or not sum(n.values()):
        return None
    return Answer(
        f"{good:,} of {sum(n.values()):,} protected",
        "Antivirus on, up to date and scanning.",
        [Bit(name, f"{n[name]:,}", n[name], colour) for name, colour, _ in reversed(STATES) if n[name]],
        ("Protected", "Computers needing attention", "Not known"),
    )


def _protection_owner(r: Read) -> Owner | None:
    n, wrong, good = _protection(r), r.count("Computers needing attention"), r.count("Protected")
    whole = sum(n.values())
    if not whole or wrong is None or good is None:
        return None
    threats, off, unknown = r.count("Threats to deal with"), n["Defender is off"], n["Not known"]
    late = n["Out of date"] + n["Scan overdue"]
    text = [
        "Every computer needs antivirus that's switched on, up to date and looking for trouble. "
        f"{_of(good, whole, 'Windows computer')} {verb(good, 'has', 'have')} all three."
    ]
    asks = []
    if threats:
        who = sorted({str(x["Computer"]) for x in r.rows("Threats found") if x["flag"]})
        text.append(
            f"{number(threats)} {verb(threats, 'threat', 'threats')} found on {_names(who[:3])}"
            f"{' and others' if len(who) > 3 else ''} {verb(threats, 'was', 'were')}n't fully removed. That comes "
            "first."
        )
        asks.append(
            Ask(
                f"Clean {verb(len(who), 'that computer', 'those computers')} today",
                "We'd take it off the network, clean or rebuild it, and change its user's password.",
                f"Ask whoever uses {verb(len(who), 'it', 'them')} to stop, and to hand it to us.",
            )
        )
    if off:
        text.append(
            f"On {number(off).lower()} {verb(off, 'computer', 'computers')}, Microsoft's own protection is switched "
            "off. That's fine if another product is doing the job, and serious if nothing is."
        )
        asks.append(
            Ask(
                "Check what's protecting the others",
                f"{number(off)} {verb(off, 'computer has', 'computers have')} Microsoft's protection switched off.",
                "Tell us about any antivirus you've bought or installed yourselves.",
            )
        )
    if late or n["Clean-up not finished"]:
        k = late + n["Clean-up not finished"]
        asks.append(
            Ask(
                "Let the rest catch up",
                f"{number(k)} {verb(k, 'is', 'are')} behind on updates or scans. Most catch up by themselves once "
                "they've been on and online for an hour or two.",
                "Ask people to restart at the end of the week, and not to leave a laptop shut for weeks.",
            )
        )
    if unknown:
        text.append(
            f"We can't say how {number(unknown).lower()} {verb(unknown, 'is', 'are')} doing, because "
            f"{verb(unknown, 'it hasn', 'they haven')}'t sent a report lately. We don't count "
            f"{verb(unknown, 'it', 'them')} as protected."
        )
    bare = wrong + unknown
    if wrong:
        story = Story(
            f"{number(wrong)} {verb(wrong, 'computer', 'computers')} not fully protected",
            f"{_of(wrong, whole, 'computer')} {verb(wrong, 'has', 'have')} antivirus that's off, behind or still "
            "dealing with something.",
            lambda ink: drawn.umbrellas(ink, wrong),
            "What's wrong on each one",
        )
    elif unknown:
        says = f"{_of(unknown, whole, 'computer')} {verb(unknown, 'hasn', 'haven')}'t said whether "
        says += f"{verb(unknown, 'it', 'they')}'{verb(unknown, 's', 're')} protected."
        story = Story(
            f"{number(unknown)} {verb(unknown, 'computer hasn', 'computers haven')}'t reported",
            says,
            lambda ink: drawn.umbrellas(ink, unknown),
        )
    else:
        story = Story(
            "Every computer is protected",
            f"{_of(whole, whole, 'computer')} {verb(whole, 'has', 'have')} antivirus that's on, up to date and "
            f"scanning.",
            lambda ink: drawn.umbrellas(ink, 0),
        )
        text.append("Nothing was found that still needs dealing with, and there's nothing for you to do.")
        if threats is None:
            text[-1] = "We couldn't read which threats it has found, so this doesn't speak for those."
    words = {name: said for name, _, said in STATES}
    rows = [
        (str(x["Computer"]), str(x["User"] or "Nobody"), words.get(str(x["Protection"]), str(x["Protection"])))
        for x in r.rows("Every computer")
        if x["Protection"] != "Protected"
    ]
    return Owner(
        story,
        "",
        text[:4],
        [
            (f"{good:,} of {whole:,}", "computers protected", ""),
            *(
                [(f"{threats:,}", verb(threats, "threat still to remove", "threats still to remove"), "")]
                if threats
                else []
            ),
        ],
        _split(("Protected", good, "teal"), ("Need attention", wrong, "red"), ("Not known", unknown, "slate"))
        if bare
        else [],
        asks,
        Table(
            "Which ones",
            ("Computer", "Who has it", "What's wrong"),
            rows,
            "The most serious {shown} of {all}. We can send you them all.",
        )
        if rows
        else None,
    )


def _protect(state: str, do: str, how: str, colour: str, short: str) -> Block:
    """A job for the computers in one state."""
    return Block(
        "Every computer",
        do,
        how,
        short=short,
        colour=colour,
        noun="computer",
        name="Computer",
        under=("User", "Why"),
        when="" if state == "Not known" else "Last reported",
        only=_starts("Protection", state),
        ungrouped=True,
    )


PROTECTION = Paper(
    letter="It shows which of your computers have working antivirus, and what it has found.",
    answer=_protection_answer,
    chart=False,
    blocks=(
        Block(
            "Threats found",
            "Remove what antivirus couldn't",
            "Take the computer off the network and keep it switched on. In [Intune](intune), Endpoint security > "
            f"Antivirus > [Active malware]({LEARN}intune/device-management/reports/overview) has the same list, with "
            "restart and scans. Reset the user's password from another computer. If it comes back, wipe it.",
            short="Threats",
            colour="critical",
            noun="threat",
            columns=("Computer", "User", "Threat", "Severity", "What happened", "First found", "Last change"),
            only=lambda row: str(row.get("What happened")) in STILL_THERE,
        ),
        _protect(
            "Clean-up not finished",
            "Finish the clean-ups",
            "Under each name is what it's waiting for. Tell the user before a restart from Intune: it gives them five "
            "minutes, and they can lose work.",
            "critical",
            "Clean-ups",
        ),
        _protect(
            "Defender is off",
            "Find out what protects these instead",
            "Defender turns itself off when another antivirus is installed, so look for that first. If there's none, "
            f"give the computer an [antivirus policy]({LEARN}intune/device-configuration/endpoint-security/antivirus) "
            "and turn on tamper protection, so nobody can switch it off again.",
            "red",
            "Defender off",
        ),
        _protect(
            "Out of date",
            "Update antivirus on these",
            "In [Intune](intune), Endpoint security > Antivirus > Unhealthy endpoints, tick them and choose Update "
            "Windows Defender security intelligence. Any that are still behind tomorrow are off, or can't reach "
            "Windows Update.",
            "amber",
            "Out of date",
        ),
        _protect(
            "Scan overdue",
            "Run a quick scan on these",
            "Start it from the same page in [Intune](intune). A computer that's always asleep at scan time falls "
            "behind again, so move the scan to working hours in its antivirus policy.",
            "amber",
            "Scans",
        ),
        _protect(
            "Not known",
            "Chase the missing reports",
            "Check each one is still in use and online, then sync it from [Intune](devices). Until it reports, nobody "
            "knows if it's protected.",
            "slate",
            "Not known",
        ),
    ),
    owner=_protection_owner,
)
STILL_THERE = (  # as laptops.THREAT_STATES says them
    "Still active", "Couldn't be removed", "Needs steps by hand", "Needs a full scan", "Needs a restart",
    "Allowed by someone", "Not known",
)  # fmt: skip


# -- Installed apps -------------------------------------------------------------------------------------------------


def _apps_owner(r: Read) -> Owner | None:
    apps, tools = r.count("Apps found"), r.rows("Remote access tools")
    if not apps or r.count("Remote access tools") is None:
        return None
    n = len(tools)
    text = [
        f"There {verb(apps, 'is', 'are')} {counted(apps, 'different app')} on the computers and phones we look "
        f"after for you."
        if not r.facts.get("cut")
        else "There are more apps on your computers and phones than we can list in one go. This is about the ones we "
        "could."
    ]
    figures = [(f"{apps:,}", verb(apps, "app", "different apps"), "")]
    if not n:
        return Owner(
            Story(
                "No remote control apps found",
                "We found no app on your computers that lets somebody control them from elsewhere.",
                lambda ink: drawn.app_icons(ink, apps, 0),
                "What's on your computers",
            ),
            "",
            [
                *text,
                "We look for the kind that lets somebody see a screen and move the mouse from another place. Criminals "
                "like them, because they look like ordinary support.",
                "There are none, so there's nothing you need to do. If somebody ever rings and asks your staff to "
                "install one, tell them to hang up and call us.",
            ],
            [*figures, ("0", "that control a computer from elsewhere", "")],
        )
    text += [
        f"{number(n)} of them {verb(n, 'lets', 'let')} somebody control a computer from another place. IT companies "
        "use tools like these to help people, so one may well be ours.",
        "Criminals use the same tools. They ring up, say they're from support and ask somebody to install one. After "
        "that they can come back whenever they like.",
        "So the question is a simple one: does everybody know why each of these is there?",
    ]
    rows = sorted(((str(x["App"]), str(x["Publisher"] or ""), x["Devices"]) for x in tools), key=lambda x: x[2] or 0)
    return Owner(
        Story(
            f"{number(n)} {verb(n, 'app allows', 'apps allow')} remote control",
            f"{verb(n, 'It lets', 'They let')} somebody use your computers from another place. Does everybody know why "
            f"{verb(n, 'it is', 'they are')} there?",
            lambda ink: drawn.app_icons(ink, apps, n),
            "Criminals use the same tools",
        ),
        "",
        text,
        [*figures, (f"{n:,}", "that control a computer from elsewhere", "")],
        [],
        [
            Ask(
                "Confirm the ones you know",
                "We'd remove any that nobody can explain, and look at that computer more closely.",
                "Tell us which of the tools in the list you or a supplier use, and what for.",
            ),
            Ask(
                "Agree on one tool",
                "With one that everybody knows, any other stands out at once.",
                "Tell your staff that support never asks them to install anything over the phone.",
            ),
        ],
        Table("The tools we found", ("App", "Made by", "On how many"), [(a, b, f"{c or 0:,}") for a, b, c in rows]),
    )


APPS = Paper(
    letter="It shows which apps are on your computers and phones, and which of them allow remote control.",
    chart=False,
    answer=lambda r: (
        Answer(
            counted(r.count("Remote access tools"), "remote access tool"),
            f"Among {counted(r.count('Apps found'), 'app')} on managed devices.",
            said=("Apps found", "Remote access tools"),
        )
        if r.count("Apps found") and r.count("Remote access tools")
        else None
    ),
    blocks=(
        Block(
            "Remote access tools",
            "Check who uses each remote access tool",
            "Start with a tool that only one or two devices have: that's the one nobody planned. In [Intune](intune), "
            f"Apps > Monitor > [Discovered apps]({LEARN}intune/app-management/discovered-apps) shows which devices "
            "have it. If nobody "
            "can explain it, take the device off the network before you uninstall it.",
            short="Remote access",
            colour="red",
            noun="tool",
            columns=("App", "Tool", "Publisher", "Platform", "Versions", "Devices"),
        ),
        Block(
            "Apps",
            "Bring old versions up to date",
            "These are on three or more versions at once, so some devices have missed updates. Every version is listed "
            "further down. Deploy the newest one to everybody, or turn on the app's own updates.",
            short="Many versions",
            colour="amber",
            noun="app",
            name="App",
            under=("Publisher", "{Versions} versions", "newest {Newest version}"),
            figure="Devices",
            only=lambda row: (row.get("Versions") or 0) >= 3,
            ungrouped=True,
        ),
        Block(
            "Every version",
            title="Every app and version",
            name="App",
            under=("Version", "Platform", "Publisher"),
            figure="Devices",
            ungrouped=True,
            most=150,
        ),
    ),
    owner=_apps_owner,
)


# -- Software weaknesses --------------------------------------------------------------------------------------------

UPDATES = "Updates that close the most"


def _top(r: Read) -> tuple[list[str], int, int]:
    """The three updates that close the most, how many weaknesses they close, and how many there are."""
    rows = [x for x in r.rows(UPDATES) if isinstance(x["Weaknesses"], int)]
    top = sorted(rows, key=lambda x: -x["Weaknesses"])[:3]
    return [str(x["Software"]) for x in top], sum(x["Weaknesses"] for x in top), r.count("Known weaknesses") or 0


def _weak_answer(r: Read) -> Answer | None:
    names, closed, every = _top(r)
    if not every or not names or closed > every:
        return None
    rows = {str(x["Software"]): x["Weaknesses"] for x in r.rows(UPDATES)}
    colours = ("critical", "red", "amber")
    bits = [Bit(n, f"{rows[n]:,}", rows[n], c) for n, c in zip(names, colours, strict=False)]
    if every > closed:
        bits.append(Bit("Everything else", f"{every - closed:,}", every - closed, "slate"))
    said = f"Known weaknesses on {r.said('Devices with weaknesses')} devices, by the software that has them."
    return Answer(f"{every:,} weaknesses", said, bits, ("Known weaknesses", "Devices with weaknesses"))


def _weak_owner(r: Read) -> Owner | None:
    names, closed, every = _top(r)
    weak, attacks, old = (
        r.count("Devices with weaknesses"),
        r.count("Software with a known attack"),
        r.rows("No longer supported"),
    )
    if r.count("Known weaknesses") is None or weak is None:
        return None
    gone = [x for x in old if str(x["Support"]).startswith("No longer")]
    if not every:
        return Owner(
            Story(
                "No known weaknesses",
                "Microsoft Defender knows of no weakness in the software on your computers.",
                lambda ink: drawn.wall(ink, 0),
                "Nothing to update today",
            ),
            "",
            [
                "Every program has mistakes in it, and some let a criminal in. Makers fix them with updates.",
                "Yours are all up to date today. New ones are found every week, so we look again every night.",
            ],
        )
    if not names or closed > every:
        return None
    n = len(names)
    share = closed / every
    text = [
        "Every program has mistakes in it, and some of them let a criminal in. The makers fix them with updates, so "
        "the risk is in the updates that haven't gone on yet.",
        f"Your computers have {every:,} of these between them. The same mistake on ten computers counts ten times, so "
        f"it sounds worse than it is: {_names(names)} {verb(n, 'has', 'have')} {closed:,} of them.",
    ]
    asks = [
        Ask(
            f"Install {verb(n, 'that update', f'those {number(n).lower()} updates')} first",
            "We'd do it out of hours. It's a restart for each person, and most of the list is gone.",
            "Ask everybody to leave their computer on overnight, on the day we agree.",
        )
    ]
    if attacks:
        text.append(
            f"For {number(attacks).lower()} of your programs, somebody has already published a way to break in. That's "
            "why this is worth doing this week. It doesn't mean anybody has tried it here."
        )
    if gone:
        text.append(
            f"{_names([str(x['Software']) for x in gone][:3])} {verb(len(gone), 'gets', 'get')} no more updates at "
            f"all, so {verb(len(gone), 'its', 'their')} mistakes stay."
        )
        asks.append(
            Ask(
                "Replace what gets no more updates",
                "An update can't help here. We'd move those people to the current version, and give you a price first "
                "if there is one.",
                "Tell us if any of your work depends on the old version.",
            )
        )
    rows = [
        (str(x["Software"]), str(x["What to do"]), f"{x['Devices']:,}")
        for x in sorted(r.rows(UPDATES), key=lambda x: -(x["Weaknesses"] or 0))
    ]
    says = f"That's {'all' if closed == every else f'{closed:,} of'} the {every:,} we know of on your computers."
    figures = [(f"{closed:,} of {every:,}", f"closed by {verb(n, 'one update', f'{number(n).lower()} updates')}", "")]
    if attacks:
        figures.append(
            (f"{attacks:,}", verb(attacks, "program with a known attack", "programs with a known attack"), "")
        )
    return Owner(
        Story(
            f"{number(n)} {verb(n, 'update closes', 'updates close')} {closed:,} "
            f"{verb(closed, 'weakness', 'weaknesses')}",
            says,
            lambda ink: drawn.wall(ink, share),
            verb(n, "Start with this one", f"Start with these {number(n).lower()}"),
        ),
        "",
        text,
        figures,
        _split(
            *(
                (x, dict(zip(names, _each(r, names), strict=True))[x], c)
                for x, c in zip(names, ("critical", "red", "amber"), strict=False)
            ),
            ("Everything else", every - closed, "slate"),
        ),
        asks,
        Table("What to update", ("Program", "What we'd do", "Computers"), rows),
    )


def _each(r: Read, names: list[str]) -> list[int]:
    found = {str(x["Software"]): x["Weaknesses"] for x in r.rows(UPDATES)}
    return [found[n] for n in names]


WEAKNESSES = Paper(
    letter="It shows the known security weaknesses in the software on your computers, and the updates that close them.",
    answer=_weak_answer,
    chart=False,
    figures=("Software with a known attack", "Unsupported software"),
    beside=("In short", "Weaknesses with a known attack"),
    blocks=(
        Block(
            UPDATES,
            "Install these updates, from the top",
            "Software with a known attack comes first, then whatever closes the most. Deploy each with "
            "[Intune](intune), or ask for it from [Defender](defender): Vulnerability management > "
            f"[Recommendations]({LEARN}defender-vulnerability-management/tvm-security-recommendation) lists the "
            "devices still missing it. A figure falls only once devices restart and report again.",
            short="Updates",
            colour="red",
            noun="update",
            columns=("Software", "What to do", "Known attack", "Weaknesses", "Critical", "Devices", "No update yet"),
            widths=(20, 32, 13, 9, 8, 8, 10),
            ungrouped=True,
        ),
        Block(
            "No longer supported",
            "Replace software that has lost its support, or soon will",
            "Once support ends, no more fixes come, so waiting doesn't help. Move each device to a supported version, "
            "or remove the "
            "software if nobody uses it. Until then, keep those devices away from anything important.",
            short="Unsupported",
            colour="critical",
            noun="product",
            name="Software",
            under=("Support", "What to do", "on {Which devices}"),
            when="Ended or ends",
            figure="Devices",
            ungrouped=True,
        ),
        Block(
            "Every device",
            title="Which devices need what",
            name="Device",
            under=("User", "Software to update"),
            figure="Weaknesses",
            group="State",
            most=120,
        ),
    ),
    owner=_weak_owner,
)


# -- Autopilot and enrolment ----------------------------------------------------------------------------------------

AUTOPILOT, APPLE = "Autopilot computers", "Apple certificates and tokens"


def _days_left(row: dict) -> int | None:
    """How long an Apple certificate or token has: less than none when it has run out or Apple has cancelled it."""
    left = row.get("Days left")
    if left == "Expired" or "no longer valid" in str(row.get("What stops")):
        return -1
    return left if isinstance(left, int) else None


def _due(row: dict) -> bool:
    left = _days_left(row)
    return left is not None and left <= 90


def _autopilot_answer(r: Read) -> Answer | None:
    states = [str(x["State"]) for x in r.rows(AUTOPILOT)]
    if not states:
        return None
    colours = (("Set up", "blue"), ("Waiting for a reset", "slate"), ("No longer in Intune", "slate"))
    colours += (("Never set up", "amber"), ("Blocked", "red"), ("Failed", "red"))
    return Answer(
        f"{states.count('Set up'):,} of {len(states):,} set up",
        "Computers registered with Windows Autopilot.",
        [Bit(name, f"{states.count(name):,}", states.count(name), c) for name, c in colours if name in states],
        (AUTOPILOT, "Never set up", "Failed or blocked"),
    )


def _autopilot_owner(r: Read) -> Owner | None:
    every, never = r.count(AUTOPILOT), r.count("Never set up")
    links = [x for x in r.rows(APPLE) if _due(x)]
    if every is None or never is None:
        return None
    text, asks, figures = [], [], []
    push = next((x for x in links if x["What"] == "Apple push certificate"), None)
    left = _days_left(push) if push else None
    if push:
        account = str(push["Apple account"] or "")
        text += [
            "Apple gives out a certificate that lasts a year, and without it we can't send your phones a rule, an app "
            "or an order to erase themselves.",
            "Renewing it takes a few minutes, but only with the Apple account it was made with. With a different one, "
            "every phone would have to be set up again by hand.",
        ]
        asks.append(
            Ask(
                "Renew it now" if left <= 35 else "Renew Apple's certificate",
                "It's free, and nobody notices when it's done in time.",
                f"Make sure somebody can still sign in to Apple as {account}."
                if account
                else "Tell us who can sign in to the Apple account it was made with.",
            )
        )
        figures.append(
            (f"{left:,}", f"{verb(left, 'day', 'days')} until Apple's certificate runs out", "")
            if left >= 0
            else ("Expired", "Apple's certificate", "")
        )
    if every:
        text.append(
            f"{number(every)} {verb(every, 'computer is', 'computers are')} registered to set "
            f"{verb(every, 'itself', 'themselves')} up for you: somebody opens the box, signs in, and gets their "
            "programs and rules without us visiting."
            + (
                f" {number(never)} never {verb(never, 'has', 'have')}. {verb(never, 'It', 'They')} may be in a "
                f"cupboard, or set up another way."
                if never
                else ""
            )
        )
        figures.append(
            (
                f"{every - never:,} of {every:,}" if never else f"{every:,}",
                "computers have been started" if never else "computers registered",
                "",
            )
        )
    if never:
        asks.append(
            Ask(
                f"Find the {verb(never, 'computer', 'computers')} nobody has started",
                "One that's still in its box saves buying another. One that has gone missing should be crossed off.",
                "Look in the store room, and tell us what you find.",
            )
        )
    if links and not push:
        soon = min(links, key=_days_left)
        ends = f"runs out on {display(soon['Runs out'])}" if _days_left(soon) >= 0 else "has stopped working"
        asks.append(
            Ask(
                "Let us renew a link with Apple",
                f"One of the links we use to set up Apple devices {ends}. It's free to renew, and lasts a year.",
                "Make sure we can still sign in to your Apple Business Manager account.",
            )
        )
    if r.said("Personal devices may enrol") == "Yes":
        own = r.count("Personal devices in Intune")
        text.append(
            "Your staff can also add their own phones or computers"
            + (f", and {number(own).lower()} {verb(own, 'has', 'have')} been." if own else ", though none has been.")
        )
        asks.append(
            Ask(
                "Decide about people's own devices",
                "Both answers are fine. If it's no, we switch it off. If it's yes, we'd write down what we can and "
                "can't see on them.",
                "Tell us yes or no.",
            )
        )
    if push and left <= 35:
        story = Story(
            f"{left:,} {verb(left, 'day', 'days')} left"
            if left > 0
            else "Expires today"
            if left == 0
            else "Apple certificate has run out",
            "The certificate that lets us look after your iPhones, iPads and Macs "
            + (f"runs out on {display(push['Runs out'])}." if left >= 0 else "has stopped working."),
            lambda ink: drawn.calendar(ink, max(left, 0), together=True),
            "Every Apple device needs it",
        )
    elif never:
        story = Story(
            f"{number(never)} registered {verb(never, 'computer', 'computers')} never started",
            f"{_of(never, every, 'registered computer')} {verb(never, 'has', 'have')} never been set up.",
            lambda ink: drawn.boxes(ink, every, never),
        )
    elif every:
        story = Story(
            "Every computer set itself up",
            f"{_of(every, every, 'registered computer')} set {verb(every, 'itself', 'themselves')} up as planned.",
            lambda ink: drawn.boxes(ink, every, 0),
        )
        if r.count("Failed or blocked") or any(x["State"] != "Set up" for x in r.rows(AUTOPILOT)):
            return None
    else:
        return None
    if not asks:
        text.append("There's nothing you need to do.")
    blocks = _split(
        ("Set up as planned", sum(x["State"] == "Set up" for x in r.rows(AUTOPILOT)), "slate"),
        ("Never started", never, "amber"),
        ("Something else", every - never - sum(x["State"] == "Set up" for x in r.rows(AUTOPILOT)), "red"),
    )
    return Owner(story, "", text, figures[:2], blocks if len(blocks) > 1 else [], asks)


def _computers_in(state: str, do: str, how: str, colour: str, short: str) -> Block:
    """A job for the Autopilot computers in one state."""
    return Block(
        AUTOPILOT,
        do,
        how,
        short=short,
        colour=colour,
        noun="computer",
        name="Serial number",
        under=("{Make} {Model}", "{Group tag} group", "order {Purchase order}", "Assigned to", "was {Name in Intune}"),
        when="Last contact",
        only=_starts("State", *state.split("/")),
        ungrouped=True,
    )


AUTOPILOT_PAPER = Paper(
    letter="It shows how new computers and Apple devices are set up, and which links with Apple need renewing.",
    answer=_autopilot_answer,
    chart=False,
    blocks=(
        Block(
            APPLE,
            "Renew these before they run out",
            "Sign in to Apple with the account shown and no other: [a new push "
            f"certificate]({LEARN}intune/device-enrollment/apple/create-mdm-push-certificate) made with a different "
            "one means enrolling every device again. In [Intune](intune) they're under Devices > Enrollment "
            "> Apple.",
            short="Apple",
            colour="critical",
            noun="renewal",
            columns=("What", "Apple account", "Runs out", "Days left", "What stops", "How to renew"),
            widths=(14, 16, 9, 7, 25, 29),
            only=_due,
        ),
        _computers_in(
            "Failed/Blocked",
            "Get these through setup",
            "Reset the computer and let it start again while online. If it fails twice, look at which deployment "
            f"profile and apps it gets. A blocked one needs [Unblock device]({LEARN}autopilot/troubleshooting-faq) in "
            "[Intune](intune) first: Devices > Enrollment > Windows Autopilot devices.",
            "red",
            "Failed",
        ),
        _computers_in(
            "Never set up",
            "Find the computers nobody has set up",
            "Check the store room for these serial numbers. Give the ones you find to the next new starters. One that "
            "was set up without Autopilot can stay as it is until it's next reset.",
            "amber",
            "Never set up",
        ),
        _computers_in(
            "No longer in Intune",
            "Remove the registration of computers that have gone",
            f"If you still have it, leave it. If it was sold or scrapped, [deregister it]({LEARN}autopilot/"
            "registration-overview): until then it asks its new owner to sign in to this Microsoft 365.",
            "slate",
            "Gone",
        ),
        _computers_in(
            "Waiting for a reset",
            "Finish the resets",
            "Turn each one on and connect it, and it carries on by itself.",
            "slate",
            "Resets",
        ),
        Block(
            "Who may enrol",
            "Decide whether people may add their own devices",
            "Everybody gets these unless another policy names them. To say no, open Devices > Enrollment > "
            f"[Device platform restriction]({LEARN}intune/device-enrollment/create-platform-restrictions) in "
            "[Intune](intune) and set personally owned devices to Block. It stops new ones only, and phones that "
            "nobody registered as the company's count as personal.",
            short="Personal devices",
            colour="blue",
            noun="platform",
            columns=("Policy", "Applies to", "Platform", "Enrolment", "Personal devices", "OS versions"),
            only=lambda row: (
                str(row.get("Personal devices")) == "Allowed" and str(row.get("Applies to")) == "Everyone else"
            ),
        ),
        Block("Personal devices in Intune", title="Personal devices enrolled now"),
        Block(
            AUTOPILOT,
            title="Computers that are set up",
            name="Serial number",
            under=("{Name in Intune}", "{Make} {Model}", "{Group tag} group", "Assigned to"),
            when="Last contact",
            only=_starts("State", "Set up"),
            ungrouped=True,
        ),
        Block(
            APPLE,
            title="Apple links with time left",
            columns=("What", "Name", "Apple account", "Runs out", "Days left"),
            only=lambda row: not _due(row),
        ),
        Block(
            "Who may enrol",
            title="The other enrolment rules",
            columns=("Policy", "Applies to", "Platform", "Enrolment", "Personal devices", "OS versions"),
            only=lambda row: (
                not (str(row.get("Personal devices")) == "Allowed" and str(row.get("Applies to")) == "Everyone else")
            ),
        ),
    ),
    owner=_autopilot_owner,
)


# -- Intune policies ------------------------------------------------------------------------------------------------

GAPS = (  # how a gap starts, as the report says it: what it's called on the first page, and a colour
    ("Devices are enrolled but", "Platform with no compliance policy", "red"),
    ("Security updates paused", "Updates paused", "red"),
    ("No PIN", "Phone apps open without a PIN", "amber"),
    ("Company data can", "Company data can go to any app", "amber"),
    ("Assigned to nobody", "Policy assigned to nobody", "slate"),
)
PHONE_GAPS = ("No PIN", "Company data can")
KNOWN_GAPS = tuple(g[0] for g in GAPS)


def _policies_answer(r: Read) -> Answer | None:
    found = [str(x["What to check"]) for x in r.rows(NEEDS)]
    if not found:
        return None
    bits = [Bit(name, str(n), n, c) for start, name, c in GAPS if (n := sum(x.startswith(start) for x in found))]
    if rest := sum(not x.startswith(KNOWN_GAPS) for x in found):
        bits.append(Bit("Something else", str(rest), rest, "slate"))
    return Answer(counted(len(found), "gap"), "Where a policy does nothing, or devices have none.", bits)


POLICY_TABLES = (
    "Compliance policies", "Configuration profiles", "Endpoint security and settings catalog",
    "App protection for phones",
)  # fmt: skip


def _plain(platform: str) -> str:
    """A platform as its owner would say it."""
    words = {
        "iOS/iPadOS": "iPhones and iPads",
        "macOS": "Macs",
        "Windows": "Windows computers",
        "Android": "Android phones",
    }
    return words.get(platform, platform)


def _gap_words(found: str) -> str:
    """A gap as the owner would say it, or as the report does when it isn't one of these."""
    said = {
        "Devices are enrolled but": "Nothing checks these devices",
        "Security updates paused": "Security updates are paused",
        "No PIN": "Opens without a PIN",
        "Company data can": "Can be copied into any app",
        "Assigned to nobody": "Applies to nobody",
    }
    return next((words for start, words in said.items() if found.startswith(start)), found)


def _policies_owner(r: Read) -> Owner | None:
    bare, idle, paused = (
        r.count("Platforms without compliance"),
        r.count("Policies assigned to nobody"),
        r.count("Update rings paused"),
    )
    if None in (bare, idle, paused) or r.count("Compliance policies") is None:
        return None
    if any(state != "read" for state in (r.facts.get("parts") or {}).values()):
        return None
    every = sum(len(r.rows(t)) for t in POLICY_TABLES)
    gaps = r.rows(NEEDS)
    phones = [x for x in gaps if str(x["What to check"]).startswith(PHONE_GAPS)]
    if not every and not gaps:
        return None
    text = [
        f"Your computers and phones follow {counted(every, 'policy', 'policies')}: how long a "
        "password must be, say, or how soon updates go on. A policy only counts once it's given to somebody."
    ]
    asks = []
    if idle:
        text.append(
            f"{number(idle)} {verb(idle, 'was', 'were')} written and never given to anybody, so "
            f"{verb(idle, 'it does', 'they do')} nothing. That's often a draft that was forgotten."
        )
    if paused:
        text.append(
            "Security updates are paused for some of your computers. That's useful for a day or two after a bad "
            "update. After that, it leaves them behind."
        )
        asks.append(
            Ask(
                "Start security updates again",
                "Known weaknesses stay open for as long as updates wait.",
                "Tell us if a program broke after an update, so we test that one first.",
            )
        )
    if bare:
        where = _names(
            [_plain(str(x["Policy"])) for x in gaps if str(x["What to check"]).startswith("Devices are enrolled")]
        )
        text.append(
            f"Nothing checks your {where}. Without a policy, Microsoft treats them as safe whatever state they're in."
        )
        asks.append(
            Ask(
                f"Cover the {where}",
                "We'd ask for a passcode and a recent version, and refuse a device whose protection was removed.",
                "Agree the passcode length with us.",
            )
        )
    if phones:
        asks.append(
            Ask(
                "Lock company email on phones",
                "On some phones, company email opens without a PIN, or can be copied into any other app.",
                "Let your staff know they'll be asked to choose a PIN for work apps.",
            )
        )
    if idle:
        asks.append(
            Ask(
                "Use the forgotten ones, or bin them",
                f"We'd go through {verb(idle, 'it', f'the {number(idle).lower()}')} and suggest which to switch on.",
            )
        )
    if idle:
        story = Story(
            f"{number(idle)} {verb(idle, 'policy applies', 'policies apply')} to nobody",
            f"{number(idle)} of the {counted(every, 'policy', 'policies')} for your devices "
            f"{verb(idle, 'isn', 'aren')}'t switched on for anybody.",
            lambda ink: drawn.binders(ink, every, idle),
            "Written, but not in use",
        )
    elif gaps:
        n = len(gaps)
        story = Story(
            f"{number(n)} {verb(n, 'gap', 'gaps')} in device policies",
            f"There {verb(n, 'is', 'are')} {counted(n, 'gap')} left in the policies for your devices.",
            lambda ink: drawn.binders(ink, max(every, n), n),
        )
    else:
        story = Story(
            "Every policy is in use",
            f"{'The' if every == 1 else 'All'} {counted(every, 'policy', 'policies')} for your devices "
            f"{verb(every, 'is', 'are')} switched on for somebody.",
            lambda ink: drawn.binders(ink, every, 0),
        )
        text.append("No kind of device is left out, and security updates are on. There's nothing you need to do.")
    figures = [
        (f"{every - idle:,} of {every:,}", "policies in use", ""),
        *([(f"{len(gaps):,}", verb(len(gaps), "gap to close", "gaps to close"), "")] if gaps else []),
    ]
    listed = [(str(x["Policy"]), _plain(str(x["Platform"])), _gap_words(str(x["What to check"]))) for x in gaps]
    table = Table("What each gap is", ("Policy", "For", "What's wrong"), listed, most=8) if listed else None
    return Owner(story, "", text[:4], figures, [], asks[:3], table)


def _gap(*starts: str, do: str, how: str, colour: str, short: str) -> Block:
    return Block(
        NEEDS,
        do,
        how,
        short=short,
        colour=colour,
        noun="gap",
        columns=("Policy", "Kind", "Platform", "What to check"),
        widths=(30, 18, 18, 34),
        only=_starts("What to check", *starts),
        ungrouped=True,
    )


POLICIES = Paper(
    letter="It shows the security policies for your computers and phones, who they apply to and where there are gaps.",
    answer=_policies_answer,
    figures=(),
    where=Where(
        "Coverage by platform",
        "Platform",
        plain=(
            ("Enrolled devices", "Devices"),
            ("Compliance policies", "Compliance"),
            ("Configuration profiles", "Configuration"),
            ("Endpoint security and settings catalog", "Endpoint security"),
            ("App protection", "App protection"),
        ),
        title="Policies in use on each platform",
    ),
    beside=("Coverage by platform",),
    blocks=(
        _gap(
            "Security updates paused",
            do="Start security updates again",
            how="In [Intune](intune), open Devices > Windows updates > Update rings, choose the ring, then "
            f"[Resume]({LEARN}intune/device-updates/windows/manage-update-rings) > Quality. A pause ends by itself "
            "after 35 days, so one that's older has been renewed by somebody: ask why.",
            colour="red",
            short="Paused updates",
        ),
        _gap(
            "Devices are enrolled but",
            do="Give every platform a compliance policy",
            how=f"[Create one for the platform]({LEARN}intune/device-security/compliance/create-policy), assign it, "
            "and leave a few days before Conditional Access relies on it. Then set [devices with no "
            f"policy]({LEARN}intune/device-security/compliance/overview) to Not compliant, or a gap "
            "like this one passes as safe.",
            colour="red",
            short="No compliance",
        ),
        _gap(
            *PHONE_GAPS,
            do="Tighten app protection on phones",
            how="Open the policy in [Intune](intune), under Apps, and ask for a PIN, and send company data to managed "
            f"apps only. Microsoft's [three levels]({LEARN}intune/app-management/protection/create-policy) say what to "
            "pick. People choose the PIN the next time they open the app, so tell them first.",
            colour="amber",
            short="Phones",
        ),
        _gap(
            "Assigned to nobody",
            do="Assign these policies, or delete them",
            how="Ask who wrote it. To use it, open it in [Intune](intune) and choose "
            f"[Properties > Assignments]({LEARN}intune/device-configuration/assign-device-profile), and start with a "
            "small group. If nobody knows what it's for, delete it.",
            colour="slate",
            short="Unassigned",
        ),
        Block(
            NEEDS,
            "Check these too",
            "Open each one in [Intune](intune) and put right what it says.",
            colour="amber",
            noun="gap",
            only=lambda row: not str(row.get("What to check")).startswith(KNOWN_GAPS),
        ),
        Block("Compliance policies", title="What a compliant device needs", widths=(20, 12, 38, 20, 10)),
        Block("Windows update rings", title="When Windows updates"),
        Block("App protection for phones", title="How company data is kept on phones"),
        Block(
            "Configuration profiles",
            title="Settings sent to devices",
            name="Profile",
            under=("Type", "Platform", "Settings", "for {Assigned to}"),
            when="Last changed",
            ungrouped=True,
        ),
        Block(
            "Endpoint security and settings catalog",
            title="Endpoint security",
            columns=("Policy", "Kind", "Platform", "Settings", "Assigned", "Last changed"),
        ),
    ),
    owner=_policies_owner,
)


# -- Laptop replacement ---------------------------------------------------------------------------------------------

NOW, SOON = "Now", "Within 12 months"
CANT_PLAN = ("Age not known", "Not seen lately")
LAPTOPS = "Every laptop"


def _plan_answer(r: Read) -> Answer | None:
    rows = [str(x["Replace"]) for x in r.rows(LAPTOPS)]
    if not rows:
        return None
    due, soon, cannot = rows.count(NOW), rows.count(SOON), sum(x in CANT_PLAN for x in rows)
    later = len(rows) - due - soon - cannot
    bits = (
        Bit("Replace now", f"{due:,}", due, "red"),
        Bit("Within 12 months", f"{soon:,}", soon, "amber"),
        Bit("Later", f"{later:,}", later, "blue"),
        Bit("Can't be planned yet", f"{cannot:,}", cannot, "slate"),
    )
    return Answer(
        f"{due:,} of {len(rows):,} due now",
        "Due means too old, or can't run Windows 11.",
        [b for b in bits if b.amount],
        ("Replace now", "Within 12 months", "Can't be planned yet"),
    )


def _plan_owner(r: Read) -> Owner | None:
    due, soon, rows = r.count("Replace now"), r.count("Within 12 months"), r.rows(LAPTOPS)
    if due is None or soon is None or not rows:
        return None
    whole, budget = len(rows), r.said("Budget, next 12 months")
    now = next((str(x["Cost"]) for x in r.rows("Budget") if x["Replace"] == NOW and "Cost" in x), "")
    stuck = sum(bool(d["too_old"]) for d in r.facts.values())
    text = [
        f"You have {counted(whole, 'laptop')}. A laptop is worth replacing once it's too old to be reliable, or can't "
        "run the Windows that Microsoft still updates."
    ]
    if due:
        text.append(
            (
                f"{number(due)} {verb(due, 'has', 'have')} got there: {verb(due, 'it', 'they')} can't run Windows 11 "
                "at all, so no repair will help."
            )
            if stuck == due
            else f"{number(due)} {verb(due, 'has', 'have')} got there."
            + (
                f" {number(stuck)} of them can't run Windows 11 at all, so no repair will help."
                if stuck > 1
                else " One of them can't run Windows 11 at all, so no repair will help."
                if stuck
                else ""
            )
        )
    if soon:
        text.append(
            f"{number(soon)} more {verb(soon, 'gets', 'get')} there in the next 12 months. Buying them in batches "
            "spreads the cost, and saves waiting when one breaks."
        )
    asks = []
    if due:
        asks.append(
            Ask(
                f"Order {verb(due, 'one', f'{due:,}')} now",
                f"{f'About {now}. ' if now else ''}We'd set each one up before it reaches its owner, and move their "
                "files across.",
                "Say yes to the cost, and tell us about anybody who needs something larger or lighter.",
            )
        )
    if soon:
        asks.append(
            Ask(
                f"Set money aside for {verb(soon, 'one more', f'{soon:,} more')}",
                f"Together with the ones due now, that's {budget} over the next 12 months."
                if budget and due
                else f"That's {budget} over the next 12 months."
                if budget
                else "We'd price them nearer the time.",
                "Tell us when your financial year ends, so we can time it.",
            )
        )
    if due:
        story = Story(
            f"{number(due)} {verb(due, 'laptop', 'laptops')} to replace now",
            f"{_of(due, whole, 'laptop')} {verb(due, 'is', 'are')} due to be replaced now.",
            lambda ink: drawn.small_laptops(ink, whole, due),
            "What to buy, and when",
        )
    elif soon:
        story = Story(
            f"{number(soon)} {verb(soon, 'laptop', 'laptops')} to replace soon",
            f"{_of(soon, whole, 'laptop')} {verb(soon, 'needs', 'need')} replacing in the next 12 months.",
            lambda ink: drawn.small_laptops(ink, whole, soon),
        )
    else:
        if any(x["Replace"] in CANT_PLAN for x in rows):
            return None
        story = Story(
            "No laptops to replace yet",
            f"{_of(whole, whole, 'laptop')} can stay for at least another 12 months.",
            lambda ink: drawn.small_laptops(ink, whole, 0),
        )
        text.append("No laptop is there yet, so there's nothing to budget for.")
    figures = [(budget, "to budget for the next 12 months", "")] if budget and (due or soon) else []
    figures += [(f"{n:,}", words, "") for n, words in ((due, "due now"), (soon, "due within 12 months")) if n]
    listed = [(str(x["User"] or "Nobody"), str(x["Model"]), str(x["Why"])) for x in rows if x["Replace"] == NOW]
    listed += [(str(x["User"] or "Nobody"), str(x["Model"]), "Within 12 months") for x in rows if x["Replace"] == SOON]
    return Owner(
        story,
        "",
        text,
        figures,
        _split(
            ("Now", due, "red"),
            ("Within 12 months", soon, "amber"),
            ("Later, or not known", whole - due - soon, "slate"),
        ),
        asks,
        Table("Whose are first", ("Who has it", "Laptop", "Why"), listed) if listed else None,
    )


PLAN = Paper(
    letter="It shows how old your laptops are, which ones to replace and what to budget for.",
    answer=_plan_answer,
    chart=False,
    where=Where("Budget", "Replace", plain=(("Laptops", "Laptops"), ("Cost", "Cost")), title="What to budget"),
    beside=("Budget",),
    blocks=(
        Block(
            LAPTOPS,
            "Replace these now",
            "Register the new ones with Autopilot so they set themselves up. Before the old one goes, check the "
            "person's files are in OneDrive, wipe it from [Intune](devices), and "
            f"[take it out of Autopilot]({LEARN}autopilot/registration-overview).",
            short="Now",
            colour="red",
            noun="laptop",
            columns=("Laptop", "User", "Model", "Why", "Problems", "Enrolled", "Serial number"),
            widths=(14, 19, 15, 22, 16, 7, 7),
            only=_starts("Replace", NOW),
            ungrouped=True,
        ),
        Block(
            LAPTOPS,
            "Budget for these in the next 12 months",
            "Agree the order now, and start with the ones that have problems.",
            short="Next 12 months",
            colour="amber",
            noun="laptop",
            name="Laptop",
            under=("User", "Model", "Why", "Problems"),
            only=_starts("Replace", SOON),
            ungrouped=True,
        ),
        Block(
            LAPTOPS,
            "Fix these, and keep the laptop",
            "None is due yet, so try the cheap repair first: clear space, update its drivers and firmware, swap a hard "
            "disk for an SSD, or turn on TPM or Secure Boot in its settings if a Windows 11 check fails.",
            short="Repairs",
            colour="blue",
            noun="laptop",
            name="Laptop",
            under=("User", "Model", "Problems"),
            when="Replace",
            only=lambda row: not blank(row.get("Problems")) and str(row.get("Replace")) not in (NOW, SOON, *CANT_PLAN),
            ungrouped=True,
        ),
        Block(
            LAPTOPS,
            "Find out how old these are",
            "Look the serial number up on the maker's site for the day it was sold. If one hasn't been seen for "
            "months, ask whether it still exists.",
            short="Age not known",
            colour="slate",
            noun="laptop",
            name="Laptop",
            under=("User", "Model", "serial {Serial number}"),
            only=_starts("Replace", *CANT_PLAN),
            ungrouped=True,
        ),
        Block(
            LAPTOPS,
            title="Nothing to do yet",
            name="Laptop",
            under=("User", "Model"),
            when="Enrolled",
            group="Replace",
            only=lambda row: (
                blank(row.get("Problems")) and not str(row.get("Replace")).startswith((NOW, SOON, *CANT_PLAN))
            ),
        ),
    ),
    owner=_plan_owner,
)


# -- Mobile devices -------------------------------------------------------------------------------------------------

PHONES = "Devices that need attention"
STILL, BLOCKED = "Still syncing", "Belongs to someone"


def _why(*words: str, never: tuple[str, ...] = ()):
    """Phones listed for one of these reasons, and for none of ``never``."""

    def found(row: dict) -> bool:
        parts = _parts(row.get("Why"))
        return any(p.startswith(words) for p in parts) and not any(p.startswith(never) for p in parts if never)

    return found


def _phones_answer(r: Read) -> Answer | None:
    every, rows = r.count("Mobile devices"), r.rows(PHONES)
    if not every:
        return None
    if not rows:
        return Answer(f"{every:,} mobile devices", "None of them needs anything doing.", said=("Mobile devices",))
    left = sum(_why(STILL, BLOCKED)(x) for x in rows)
    waiting = sum(_why("Waiting", "A wipe", never=(STILL, BLOCKED))(x) for x in rows)
    old = len(rows) - left - waiting
    bits = (
        Bit("Leaver's", f"{left:,}", left, "critical"),
        Bit("Waiting for somebody", f"{waiting:,}", waiting, "amber"),
        Bit("Not used any more", f"{old:,}", old, "slate"),
        Bit("Nothing to do", f"{every - len(rows):,}", every - len(rows), "blue"),
    )
    return Answer(f"{len(rows):,} of {every:,} need a look", "", [b for b in bits if b.amount], ("Mobile devices",))


def _phones_owner(r: Read) -> Owner | None:
    every, left = r.count("Mobile devices"), r.count("Leavers' devices")
    waiting, old = r.count("Waiting for approval"), r.count("Not synced in 90 days")
    if not every or None in (left, waiting, old):
        return None
    rows = r.rows(PHONES)
    live = [x for x in rows if _why(STILL)(x)]
    text = [
        f"{number(every)} {verb(every, 'phone or tablet gets', 'phones and tablets get')} your company's email. "
        "Each one carries a copy of somebody's mailbox in a pocket."
    ]
    asks = []
    if live:
        n = len(live)
        text.append(
            f"{'It' if every == 1 else f'{number(n)} of them'} "
            f"{verb(n, 'belongs to somebody whose account is', 'belong to people whose accounts are')} "
            f"closed, and {verb(n, 'it was', 'they were')} still collecting email within the last month."
        )
    elif left:
        text.append(
            f"{number(left)} {verb(left, 'belongs', 'belong')} to somebody whose account is closed. "
            f"{verb(left, 'It hasn', 'They haven')}'t collected any email lately, but the link is still there."
        )
    if left:
        asks.append(
            Ask(
                f"Cut off the {verb(left, 'phone of somebody who left', 'phones of people who left')}",
                "We'd take the company's email off it and leave the person's own photos and messages alone."
                if left == 1
                else "We'd take the company's email off them and leave people's own photos and messages alone.",
                "Tell us if any of these people is coming back.",
            )
        )
    if waiting:
        text.append(
            f"{number(waiting)} {verb(waiting, 'is', 'are')} waiting for somebody to say yes before "
            f"{verb(waiting, 'it gets', 'they get')} any."
        )
        asks.append(
            Ask(
                f"Say yes or no to {verb(waiting, 'one new phone', f'{waiting:,} new phones')}",
                "Until then its owner has no company email on it."
                if waiting == 1
                else "Until then, no email reaches them.",
                "Ask the person in the list whether it's theirs.",
            )
        )
    if old:
        text.append(
            f"{number(old)} {verb(old, 'hasn', 'haven')}'t collected any email for three months. "
            f"{verb(old, 'It was', 'They were')} probably replaced, and somebody else may have "
            f"{verb(old, 'it', 'them')} now."
        )
        asks.append(
            Ask(
                "Clear out the old ones",
                "Nobody will notice. If somebody does still use one, it takes a minute to add again.",
            )
        )
    if live:
        n = len(live)
        story = Story(
            "A leaver still gets email" if n == 1 else "Leavers still get your email",
            f"{number(n)} {verb(n, 'phone still gets', 'phones still get')} company email after its owner's account "
            "was closed."
            if n == 1
            else f"{number(n)} phones still get company email after their owners' accounts were closed.",
            lambda ink: drawn.phones(ink, every, n),
            verb(n, "Take your email off it", "Take your email off them"),
        )
    elif left or waiting or old:
        n = left or waiting or old
        says = "belong to people who have left" if left else "are waiting for a yes or no" if waiting else ""
        one = "belongs to somebody who has left" if left else "is waiting for a yes or no" if waiting else ""
        says, one = says or "haven't been used for three months", one or "hasn't been used for three months"
        head = "from past staff" if left else "waiting for approval" if waiting else "nobody uses"
        story = Story(
            f"{number(n)} {verb(n, 'phone', 'phones')} {head}",
            f"{number(n)} of the {counted(every, 'phone')} with company email {verb(n, one, says)}.",
            lambda ink: drawn.phones(ink, every, n),
        )
    else:
        story = Story(
            "Every phone still in use",
            f"Every one of the {counted(every, 'phone')} with company email belongs to somebody who still uses it.",
            lambda ink: drawn.phones(ink, every, 0),
        )
        text.append(
            "Not one belongs to anybody who has left, and none is lying unused. There's nothing you need to do."
        )
    figures = [
        (f"{every:,}", verb(every, "phone or tablet with company email", "phones and tablets with company email"), ""),
        *([(f"{len(live):,}", "belonging to people who have left", "")] if live else []),
        *([(f"{old:,}", "not used for three months", "")] if old and not live else []),
    ]

    def wrong(row: dict) -> str:
        if _why(STILL)(row):
            return "Has left, still gets email"
        if _why(BLOCKED)(row):
            return "Has left"
        if _why("Waiting")(row):
            return "Waiting for a yes or no"
        return "Erase not confirmed" if _why("A wipe")(row) else "Not used any more"

    listed = [(str(x["Mailbox"]), str(x["Device"]), wrong(x)) for x in rows]
    return Owner(
        story,
        "",
        text,
        figures,
        [],
        asks,
        Table("Which phones", ("Mailbox", "Phone", "Why"), listed) if listed else None,
    )


MAILBOX_PHONES = (
    "In the [Exchange admin centre](exchange), open Recipients > Mailboxes, choose the person, then Manage mobile "
    "devices"
)


def _phone_job(only, do: str, how: str, colour: str, short: str) -> Block:
    return Block(
        PHONES,
        do,
        how,
        short=short,
        colour=colour,
        noun="phone",
        name="Mailbox",
        under=("Device", "Why"),
        when="Last synced",
        only=only,
        ungrouped=True,
    )


MOBILE = Paper(
    letter="It shows which phones and tablets get your company email, and which of them shouldn't.",
    answer=_phones_answer,
    chart=False,
    figures=(),
    where=Where(
        "Devices by platform",
        "Platform",
        plain=(
            ("Devices", "Devices"),
            ("Outlook app", "Outlook app"),
            ("Synced in the last 30 days", "Used in 30 days"),
        ),
        shaded=(("Mail app (ActiveSync)", "Built-in mail app", "amber", "Every device"),),
        title="What they are",
    ),
    beside=("Devices by platform",),
    blocks=(
        _phone_job(
            _why(STILL, BLOCKED),
            "Take company email off leavers' phones",
            f"{MAILBOX_PHONES}. Choose [Account Only Remote Wipe Device]({LEARN}exchange/"
            "clients-and-mobile-in-exchange-online/exchange-activesync/remote-wipe-on-mobile-phone), then Block "
            "access. Don't choose Wipe Data for a phone's own mail app: it erases everything, photos too. For Outlook, "
            "Wipe Data only clears Outlook.",
            "critical",
            "Leavers",
        ),
        _phone_job(
            _why("Waiting", never=(STILL, BLOCKED)),
            "Allow or block the phones that are waiting",
            f"Ask the person if it's theirs. {MAILBOX_PHONES}, and allow or block it. A phone nobody recognises may "
            "mean somebody else has the password: change it.",
            "amber",
            "Waiting",
        ),
        _phone_job(
            _why("A wipe", never=(STILL, BLOCKED)),
            "Chase the wipes that never finished",
            "It happens the next time the phone goes online. If it never does, block the phone and change the "
            "person's password.",
            "amber",
            "Wipes",
        ),
        _phone_job(
            _why("Not synced", "Left over", never=(STILL, BLOCKED, "Waiting", "A wipe")),
            "Remove phones nobody uses",
            f"{MAILBOX_PHONES}, and remove it. Nothing on the phone changes, and one that's used after all adds itself "
            "again.",
            "slate",
            "Old phones",
        ),
        Block(
            "Every device",
            title="Every phone and tablet",
            name="Mailbox",
            under=("Device", "Operating system", "Access"),
            when="Last synced",
            group="App",
            most=120,
        ),
    ),
    owner=_phones_owner,
)


# -- Windows 365 ----------------------------------------------------------------------------------------------------

IDLE = "Cloud PCs nobody uses"


def _cloud_answer(r: Read) -> Answer | None:
    every, idle, cost = r.count("Cloud PCs"), r.count("Unused Cloud PCs"), r.said("Unused Cloud PC cost / month")
    if not every or idle is None:
        return None
    if not idle:
        return Answer(f"All {every:,} in use" if every > 1 else "In use", "", said=("Cloud PCs", "Unused Cloud PCs"))
    priced = any(c.isdigit() for c in cost)
    return Answer(
        f"{idle:,} of {every:,} not used",
        f"Their licences cost {cost} a month." if priced else "Their licences have no price yet.",
        [
            Bit("In use, or not known", f"{every - idle:,}", every - idle, "blue"),
            Bit("Not used", f"{idle:,}", idle, "red"),
        ]
        if every > idle
        else [],
        ("Cloud PCs", "Unused Cloud PCs", "Unused Cloud PC cost / month"),
    )


def _cloud_owner(r: Read) -> Owner | None:
    every, idle, cost = r.count("Cloud PCs"), r.count("Unused Cloud PCs"), r.said("Unused Cloud PC cost / month")
    if every is None:
        return None
    what = (
        "A cloud computer is a Windows computer that runs at Microsoft. People reach it from any screen, and you pay "
        "by the month."
    )
    if not every:
        return Owner(
            Story(
                "No cloud computers",
                "You aren't paying for any computers that run at Microsoft.",
                lambda ink: drawn.clouds(ink, 1, 0),
            ),
            "",
            [
                what,
                "You don't have one, so there's nothing to pay for and nothing to do. They suit people who "
                "work from their "
                "own laptop, or who join you for a few months. Ask us if that sounds like somebody you know.",
            ],
            feet=[("0", "cloud computers")],
        )
    if idle is None or not r.facts.get("known"):
        return None
    priced = any(c.isdigit() for c in cost)
    text = [what]
    figures = [(f"{idle:,} of {every:,}" if idle else f"{every:,}", "not being used" if idle else "in use", "")]
    if not idle:
        if r.facts.get("never"):
            return None
        text.append(
            f"{verb(every, 'Yours', f'All {every:,} of yours')} {verb(every, 'is', 'are')} being used. There's "
            f"nothing you need to do."
        )
        return Owner(
            Story(
                "Every cloud computer is used",
                f"You pay for {counted(every, 'cloud computer')}, and use {verb(every, 'it', 'them all')}.",
                lambda ink: drawn.clouds(ink, every, 0),
            ),
            "",
            text,
            figures,
        )
    closed = sum("account" in d["why"] for d in r.facts["idle"])
    text.append(
        f"You have {every:,}. {number(idle)} {verb(idle, 'isn', 'aren')}'t being used: "
        + (
            f"{'the account' if idle == 1 else number(closed).lower()} "
            f"{verb(closed, 'belongs to somebody whose account is closed', 'belong to accounts that are closed')}"
            if closed and idle > 1
            else "its user's account is closed"
            if closed
            else "nobody has opened " + verb(idle, "it", "them") + " for a month or more"
        )
        + (", and nobody has opened the rest for a month or more." if closed and idle > closed else ".")
    )
    if priced:
        text.append(f"{verb(idle, 'It costs', 'Together they cost')} {cost} every month.")
        figures.insert(0, (cost, "a month on ones nobody uses", ""))
    return Owner(
        Story(
            f"{number(idle)} cloud {verb(idle, 'computer', 'computers')} nobody uses",
            f"{_of(idle, every, 'cloud computer')} {verb(idle, 'isn', 'aren')}'t being used.",
            lambda ink: drawn.clouds(ink, every, idle),
        ),
        "",
        text,
        figures,
        [],
        [
            Ask(
                f"Give {verb(idle, 'it', 'them')} back, or to somebody else",
                "When we take one back, the computer and everything saved on it are deleted a week later. We'd copy "
                "off anything you want first.",
                "Ask the people in the list if they still need theirs, and if anything on it matters.",
            )
        ],
        Table(
            "Who has them",
            ("Person", "Last used", "Cost a month"),
            [
                (str(x["User"] or "Nobody"), display(x["Last used"]) or "Not known", str(x["Cost / month"]))
                for x in r.rows(IDLE)
            ],
        ),
    )


CLOUD = Paper(
    letter="It shows the cloud computers you pay for, and whether anybody uses them.",
    answer=_cloud_answer,
    chart=False,
    blocks=(
        Block(
            IDLE,
            "Take back the ones nobody uses",
            "Ask first, and copy off anything worth keeping: it lives on that computer only. Then remove the "
            f"licence. The Cloud PC [stays for 7 more days]({LEARN}windows-365/enterprise/lifecycle), then it and "
            "everything on it are gone for good. Give the licence to the next person who asks, or drop it at renewal.",
            short="Not used",
            colour="red",
            worth="Unused Cloud PC cost / month",
            noun="Cloud PC",
            columns=("Cloud PC", "User", "Plan", "Last used", "Why", "Cost / month"),
        ),
        Block(
            "Cloud PCs",
            "Get the failed ones working",
            "Open it in [Intune](intune), Devices > Windows 365 > All Cloud PCs, and choose Failed for the reason. "
            f"Microsoft [lists each error and its cure]({LEARN}windows-365/enterprise/provisioning-errors). Then "
            "choose Retry.",
            short="Failed",
            colour="critical",
            noun="Cloud PC",
            name="Cloud PC",
            under=("User", "Plan", "Policy"),
            only=_starts("State", "Failed"),
        ),
        Block(
            "Cloud PCs",
            "Save what's on these before they're deleted",
            "Their licence or policy has gone, so Microsoft deletes them on the day shown. To keep one, "
            f"[put the licence or policy back]({LEARN}windows-365/enterprise/lifecycle) before then.",
            short="Being removed",
            colour="amber",
            noun="Cloud PC",
            name="Cloud PC",
            under=("User", "State"),
            only=_starts("State", "In grace period", "In its grace period", "Grace"),
        ),
        Block(
            "Cloud PCs",
            title="Every Cloud PC",
            columns=("Cloud PC", "User", "Plan", "State", "Last used", "Cost / month"),
            ungrouped=True,
        ),
    ),
    owner=_cloud_owner,
)


# -- Azure security -------------------------------------------------------------------------------------------------

PEOPLE, ROLES, REACH = "People who can change things", "Every role given out", "What the internet can reach"
ADVICE = "What Defender for Cloud recommends"
CONTROL = ("Do anything", "Decide who has access")  # how much somebody may do, when it's everything
RISKY = ("Every port", "Remote control", "Databases")
IAM = (
    f"Open the place shown in [Azure](azure), then [Access control (IAM) > Role assignments]({LEARN}azure/"
    "role-based-access-control/role-assignments-remove)"
)


def _azure_answer(r: Read) -> Answer | None:
    held = [str(x["Allowed to"]) for x in r.rows(PEOPLE)]
    n = r.count("People who control Azure")
    if n is None or not held:
        return None
    levels = (("Do anything", "red"), ("Decide who has access", "red"), ("Change anything", "amber"))
    bits = [Bit(w, str(k), k, c) for w, c in levels if (k := sum(h.startswith(w) for h in held))]
    if rest := len(held) - sum(b.amount for b in bits):
        bits.append(Bit("Change some things", str(rest), rest, "blue"))
    return Answer(
        f"{n:,} of {len(held):,} in control",
        "Who can do anything in Azure, or decide who else can, of those who can change things.",
        bits,
        ("People who control Azure",),
    )


def _azure_owner(r: Read) -> Owner | None:
    full, ports, old = (
        r.count("People who control Azure"),
        r.count("Dangerous ports open to anyone"),
        r.count("Access left behind"),
    )
    if None in (full, ports, old):
        return None
    addresses, score = r.rows(REACH), r.said("Defender for Cloud score")
    open_ = [x for x in addresses if str(x["Anyone can reach"]) in RISKY]
    text = [
        "Azure is where your company rents servers, websites and storage from Microsoft. Whoever controls it can "
        "read, change or delete all of that, and run up a bill."
    ]
    asks = []
    if ports:
        names = _names(sorted({str(x["Used by"]) for x in open_ if x["Used by"]}))
        desktop = all(str(x["Anyone can reach"]) == "Remote control" for x in open_)
        text.append(
            (
                f"{names} can be signed in to from anywhere in the world. "
                if desktop
                else f"{names} can be reached from anywhere in the world. "
            )
            + "Criminals look for this all day, and one guessed password can be enough."
        )
        asks.append(
            Ask(
                "Close the way in",
                "People who use it would connect through a private way in instead, so their work carries on.",
                f"Tell us who connects to {names} from outside, so nobody is cut off.",
            )
        )
    if full:
        always = sum(str(x["Allowed to"]).startswith(CONTROL) and str(x["When"]) == "Always" for x in r.rows(PEOPLE))
        text.append(
            f"{number(full)} {verb(full, 'person', 'people')} can do anything there, or decide who else can."
            + (
                " They have to switch it on each time, which is how it should be."
                if not always
                else " It's switched on all day."
                if full == 1
                else f" {'All of them' if always == full else number(always)} can do it all day, whether they need to "
                "or not."
            )
        )
        if always:
            asks.append(
                Ask(
                    f"Agree who should have {verb(full, 'that power', 'full control')}",
                    "We'd have them switch it on for the hour they need it. A stolen password is then worth much less.",
                    "Tell us who really looks after Azure.",
                )
            )
    if old:
        text.append(
            f"{number(old)} {verb(old, 'permission was', 'permissions were')} left behind, by a closed account or by "
            "somebody who took full control for a job and never gave it back."
        )
        asks.append(
            Ask(
                f"Let us clear up {verb(old, 'what was', 'the ones')} left behind",
                "Nobody should still need this access.",
            )
        )
    if ports:
        story = Story(
            "Azure open to the internet",
            f"{_of(ports, len(addresses), 'internet address', 'internet addresses')} in Azure "
            f"{verb(ports, 'has', 'have')} a way in that anybody can try.",
            lambda ink: pictures.doors(ink, ports),
            "Close these ways in first",
        )
    elif old:
        story = Story(
            f"{number(old)} leftover {verb(old, 'permission', 'permissions')} in Azure",
            f"{number(old)} {verb(old, 'permission', 'permissions')} in Azure {verb(old, 'has', 'have')} outlived "
            f"{verb(old, 'its', 'their')} use.",
            lambda ink: drawn.key_hooks(ink, old if old else full),
        )
    elif full:
        story = Story(
            f"{number(full)} {verb(full, 'person', 'people')} with full control",
            f"{number(full)} {verb(full, 'person', 'people')} can do anything in your part of Azure.",
            lambda ink: drawn.key_hooks(ink, old if old else full),
        )
    else:
        return None
    if not ports:
        text.append(
            "Nothing you run there has a dangerous way in from the internet."
            if addresses
            else "Nothing you run there can be reached from the internet by its own address."
        )
    if not asks:
        text.append("There's nothing you need to do.")
    figures = [(f"{full:,}", verb(full, "person in full control", "people in full control"), "")]
    if score.endswith("%"):
        figures.append((score, "of Microsoft's security advice followed", ""))
    listed = [
        (str(x["Person"]), _names([str(x["Where"])]), "All day" if str(x["When"]) == "Always" else "When switched on")
        for x in r.rows(PEOPLE)
        if str(x["Allowed to"]).startswith(CONTROL)
    ]
    table = Table("Who has full control", ("Person", "Of what", "When"), listed) if listed else None
    return Owner(story, "", text, figures, [], asks[:3], table)


def _reached(row: dict) -> str:
    return str(row.get("Anyone can reach"))


AZURE_SECURITY = Paper(
    letter="It shows who controls your part of Azure, and what there can be reached from the internet.",
    answer=_azure_answer,
    chart=False,
    beside=("In short",),
    blocks=(
        Block(
            REACH,
            "Close the ports that anyone can reach",
            "In [Azure](azure), open the network security group in the last column, then "
            f"[Inbound security rules]({LEARN}azure/virtual-network/manage-network-security-group), and delete the "
            "rule or change its source from Any to the addresses that need it. For remote control, "
            f"[Azure Bastion]({LEARN}azure/bastion/bastion-overview) needs no open port. Ask who connects this way "
            "first, or they're cut off.",
            short="Open ports",
            colour="critical",
            noun="address",
            columns=(
                "Used by",
                "Address",
                "What that is",
                "Anyone can reach",
                "Ports",
                "Subscription",
                "Let through by",
            ),
            only=lambda row: _reached(row) in RISKY,
        ),
        Block(
            ROLES,
            "Switch off control over everything",
            "A Global Administrator took this for one job. They sign in to [Entra](entra), open Properties, and set "
            f"[Access management for Azure resources]({LEARN}azure/role-based-access-control/"
            "elevate-access-global-admin) to No. The same page lets another Global Administrator remove it for them.",
            short="Full control",
            colour="red",
            noun="person",
            name="Who",
            under=("Role", "Where"),
            when="Given",
            only=_starts("To look at", "Control over everything"),
        ),
        Block(
            ROLES,
            "Remove roles from deleted accounts",
            f"{IAM}. They're listed there as Identity not found. Nobody can sign in with them, so removing them "
            "breaks nothing.",
            short="Deleted accounts",
            colour="amber",
            noun="role",
            name="Who",
            under=("Role", "Where", "Allowed to"),
            when="Given",
            only=_starts("To look at", "Deleted account"),
        ),
        Block(
            ROLES,
            "Check that these companies still need access",
            "Ask whether the two companies still work together. If they don't, open [Azure](azure), Service providers, "
            "and remove the delegation, or remove the role where it was given.",
            short="Other companies",
            colour="amber",
            noun="role",
            name="Who",
            under=("Role", "Where", "Allowed to"),
            when="Given",
            only=_starts("To look at", "Another organisation"),
        ),
        Block(
            PEOPLE,
            "Ask whether guests and blocked accounts need this",
            f"Ask whoever invited the guest. A blocked account needs nothing. {IAM}, and remove what isn't needed.",
            short="Guests",
            colour="amber",
            noun="account",
            columns=("Person", "Account", "Allowed to", "Where", "How", "Role"),
            only=lambda row: str(row.get("Account")) != "Person",
        ),
        Block(
            PEOPLE,
            "Have full control switched on only when needed",
            f"Give each one the role as Eligible in [Privileged Identity Management]({LEARN}entra/id-governance/"
            "privileged-identity-management/pim-resource-roles-assign-roles), then take the permanent one away. It "
            "needs Entra ID P2. Without it, cut the list to the two or three who look after Azure.",
            short="Always on",
            colour="blue",
            noun="person",
            columns=("Person", "Allowed to", "Where", "How", "Role"),
            only=lambda row: (
                str(row.get("Account")) == "Person"
                and str(row.get("When")) == "Always"
                and str(row.get("Allowed to")).startswith(CONTROL)
            ),
        ),
        Block(
            ADVICE,
            "Follow Defender for Cloud's serious advice",
            f"Open [Defender for Cloud]({LEARN}azure/defender-for-cloud/implement-security-recommendations) > "
            "Recommendations and choose one: it says how to fix it, and some have a Fix button. Read what Fix changes "
            "before you press it.",
            short="Defender",
            colour="red",
            noun="recommendation",
            columns=("Recommendation", "Which", "Resources affected", "Effort", "Subscriptions"),
            widths=(40, 28, 10, 8, 14),
            only=_starts("Severity", "High"),
        ),
        Block(
            ADVICE,
            "Then the rest of its advice",
            "Take the ones that need little effort first. If one doesn't suit, "
            f"[exempt it]({LEARN}azure/defender-for-cloud/review-security-recommendations) and say why, so it stops "
            "coming back.",
            short="Its other advice",
            colour="slate",
            noun="recommendation",
            columns=("Recommendation", "Severity", "Which", "Resources affected", "Effort", "Subscriptions"),
            widths=(36, 8, 26, 9, 8, 13),
            only=lambda row: str(row.get("Severity")) != "High",
        ),
        Block(
            REACH,
            "Check whether these ports need to be open",
            "Ask what uses them. If nothing does, delete the rule that lets them through.",
            short="Other ports",
            colour="amber",
            noun="address",
            columns=("Used by", "Address", "What that is", "Ports", "Subscription", "Let through by"),
            only=lambda row: _reached(row) == "Other ports",
        ),
        Block(
            REACH,
            title="Other public addresses",
            columns=("Used by", "Address", "What that is", "Anyone can reach", "Ports", "Subscription"),
            only=lambda row: _reached(row) not in (*RISKY, "Other ports"),
        ),
        Block("Defender for Cloud", title="Defender for Cloud in each subscription"),
        Block(
            PEOPLE,
            title="Others who can change things",
            columns=("Person", "Allowed to", "Where", "How", "Role", "When"),
            only=lambda row: (
                str(row.get("Account")) == "Person"
                and not (str(row.get("When")) == "Always" and str(row.get("Allowed to")).startswith(CONTROL))
            ),
        ),
        Block(
            ROLES,
            title="Every other role",
            columns=("Who", "What they are", "Role", "Allowed to", "Where", "When", "Ends", "Limits"),
            only=lambda row: blank(row.get("To look at")),
        ),
    ),
    owner=_azure_owner,
)


# -- Azure's bill ---------------------------------------------------------------------------------------------------

BUDGETS, SAVINGS, SUBSCRIPTIONS = "Budgets", "Ways to spend less", "Subscriptions"
RETIRING = "What Microsoft is retiring"
STRAINED = ("Over", "On course to go over", "Nearly used")
SPENT, STOPPABLE = "Spent this month", "Could stop paying a year"


def _open_saving(kind: str):
    return lambda row: str(row.get("What it takes")) == kind and str(row.get("Dismissed")) != "Yes"


def _spent(r: Read) -> tuple[float, str] | None:
    """How much of the month's budgets has gone, and what they come to, when one subscription has one."""
    known = [
        x for x in r.rows(SUBSCRIPTIONS) if isinstance(x["Spent this month"], float) and isinstance(x["Budget"], float)
    ]
    if len(known) != 1 or not known[0]["Budget"]:
        return None
    return float(known[0]["Spent this month"]) / float(known[0]["Budget"]), str(known[0]["Budget"])


def _bill_answer(r: Read) -> Answer | None:
    spent = r.said(SPENT)
    if not any(c.isdigit() for c in spent):
        return None
    share = _spent(r)
    gone = min(share[0], 1.0) if share else 0
    bits = [Bit("Spent", spent, gone, "red" if share[0] > 1 else "blue"), Bit("Budget", share[1], 1 - gone, "free")]
    return Answer(f"{spent} this month", "What the budgets set in Azure say.", bits if share else [], (SPENT,))


def _bill_owner(r: Read) -> Owner | None:
    spent, saving, retiring = r.said(SPENT), r.said(STOPPABLE), r.rows(RETIRING)
    known = any(c.isdigit() for c in spent)
    save = any(c in "123456789" for c in saving)
    if r.count("Services being retired") is None or not (known or save):
        return None
    share = _spent(r)
    states = [str(x["State"]) for x in r.rows(BUDGETS)]
    over, heading = "Over" in states, "On course to go over" in states
    text = [
        "Azure is where your company rents servers, websites and storage from Microsoft. You pay for what's switched "
        "on, so the bill moves from month to month."
    ]
    asks, figures = [], []
    part = f", out of a budget of {share[1]}" if share else ""
    if known:
        text.append(
            f"This month has cost {spent} so far{part}."
            + (
                " That's more than you planned."
                if over
                else " At this rate it goes over before the month ends."
                if heading
                else ""
            )
        )
        figures.append((spent, "spent so far this month", ""))
    if over or heading:
        asks.append(
            Ask(
                "Find out what changed",
                "A budget only warns: nothing stops when it runs out. We'd show you what grew, and what it's for.",
                "Tell us if you expected it. If you did, agree a bigger budget with us.",
            )
        )
    if save:
        text.append(
            f"Microsoft has found things you pay for that nobody uses, or that are bigger than they need to be. "
            f"Dealing with them could save up to {saving} a year."
        )
        figures.append((saving, "a year you could stop paying", ""))
        asks.append(
            Ask(
                "Let us switch off what isn't used",
                "We'd check that nothing depends on each one, and keep a copy first.",
                "Say yes, and tell us about anything you're keeping for a reason.",
            )
        )
    if retiring:
        n, first = len(retiring), retiring[0]
        when = display(first["Stops"])
        text.append(
            f"Microsoft is ending {counted(n, 'service')} that you use there"
            + (f", the first on {when}." if n > 1 and str(first["Days left"]) != "Passed" else ".")
        )
        asks.append(
            Ask(
                f"Plan the {verb(n, 'move', 'moves')} off old services",
                "After the date, what still uses them can stop working.",
                "Agree a time outside working hours.",
            )
        )
    if known and (over or heading):
        story = Story(
            "Azure is over budget" if over else "Azure is heading over budget",
            f"Azure has cost {spent} so far this month{part}.",
            lambda ink: drawn.coins(ink, share[0] if share else 0.9),
            "What it costs, and why",
        )
    elif save:
        story = Story(
            "Azure costs you could cut",
            f"You could stop paying up to {saving} a year for things in Azure that you don't need.",
            lambda ink: drawn.coins(ink, 0.15),
        )
    elif retiring:
        n = len(retiring)
        story = Story(
            f"{number(n)} Azure {verb(n, 'service is', 'services are')} ending",
            f"Microsoft is ending {counted(n, 'service')} that you use in Azure.",
            lambda ink: drawn.calendar(ink, n),
        )
    elif r.said(STOPPABLE) == "0" and states and not set(states) & set(STRAINED) and share:
        story = Story(
            "Azure is within budget",
            f"Azure has cost {spent} so far this month{part}.",
            lambda ink: drawn.coins(ink, share[0]),
        )
        text.append(
            "Microsoft found nothing there that you could switch off, and nothing you use is about to be ended. "
            "There's nothing you need to do."
        )
    else:
        return None
    listed = [
        (str(x["Suggestion"]), str(x["For"]), str(x["Could save a year"]))
        for x in r.rows(SAVINGS)
        if _open_saving("Stop or shrink it")(x)
    ]
    table = Table("Where you could save", ("What Microsoft suggests", "For", "A year"), listed) if listed else None
    return Owner(story, "", text, figures, [], asks[:3], table)


AZURE_BILL = Paper(
    letter="It shows what Azure costs you, how that compares with the budget and where you could save.",
    answer=_bill_answer,
    chart=False,
    beside=("In short",),
    blocks=(
        Block(
            BUDGETS,
            "Find what's pushing the spending up",
            "In [Azure](azure), open Cost Management > Cost analysis and compare with last month by resource. A "
            f"[budget]({LEARN}azure/cost-management-billing/costs/tutorial-acm-create-budgets) only warns: nothing "
            "stops when it runs out.",
            short="Budgets",
            colour="red",
            noun="budget",
            columns=("Budget", "Covers", "State", "Spent so far", "Budget amount", "Used", "Expected"),
            only=_starts("State", *STRAINED),
        ),
        Block(
            RETIRING,
            "Move off what Microsoft is ending",
            f"[Advisor > Workbooks > Service Retirement]({LEARN}azure/advisor/advisor-workbook-service-retirement) in "
            "[Azure](azure) has Microsoft's steps for each. Some moves change an address or need downtime, so book "
            "them early.",
            short="Ending",
            colour="amber",
            noun="service",
            columns=("Service", "Stops", "Days left", "Which", "What to do"),
        ),
        Block(
            SAVINGS,
            "Stop paying for what nobody uses",
            "Check with whoever uses it before each one. Shrinking a server restarts it, and a deleted disk can't be "
            f"brought back, so take a snapshot first. [Advisor > Cost]({LEARN}azure/advisor/"
            "advisor-cost-recommendations) in [Azure](azure) shows how it was worked out.",
            short="Unused",
            colour="teal",
            worth=STOPPABLE,
            noun="suggestion",
            columns=("Suggestion", "For", "Could save a year", "Subscription"),
            widths=(50, 18, 16, 16),
            only=_open_saving("Stop or shrink it"),
        ),
        Block(
            SAVINGS,
            "Decide whether to pay ahead",
            "Do this after the savings above, or you commit to servers you're about to shrink. These overlap, so "
            "don't add them up.",
            short="Pay ahead",
            colour="blue",
            noun="offer",
            columns=("Suggestion", "For", "For how long", "Could save a year", "Subscription"),
            widths=(44, 18, 12, 13, 13),
            only=_open_saving("Pay ahead"),
        ),
        Block(
            SUBSCRIPTIONS,
            "Set a monthly budget on these",
            f"It's free, and [it takes a minute]({LEARN}azure/cost-management-billing/costs/"
            "tutorial-acm-create-budgets): Cost Management > Budgets > Add, for the whole subscription, reset "
            "monthly. Their spending then shows here too.",
            short="No budget",
            colour="slate",
            noun="subscription",
            columns=("Subscription", "Resources", "Bought", "State"),
            only=_starts("Budget", "None set"),
        ),
        Block(
            SUBSCRIPTIONS,
            title="Subscriptions with a budget",
            columns=("Subscription", "State", "Resources", "Spent this month", "Budget", "Bought", "Managed by"),
            only=lambda row: str(row.get("Budget")) != "None set",
        ),
        Block(
            BUDGETS,
            title="Budgets that are fine",
            columns=("Budget", "Covers", "State", "Spent so far", "Budget amount", "Used", "Expected"),
            only=lambda row: not str(row.get("State")).startswith(STRAINED),
        ),
        Block(SAVINGS, title="Suggestions somebody dismissed", only=_starts("Dismissed", "Yes")),
        Block(
            "Every resource",
            title="Everything in Azure",
            name="Name",
            under=("Kind", "Where", "Size"),
            when="Made",
            group="Group",
        ),
    ),
    owner=_bill_owner,
)


# -- Azure backup and updates ---------------------------------------------------------------------------------------

SERVERS, KEPT = "Every server", "Everything backed up"
BROKEN, BARE = ("Last backup failed", "No recent backup", "Backups stopped"), ("No Azure Backup", "Only its databases")
UNCHECKED = ("Never checked", "Not checked lately", "Not known")
SECURITY_DUE = ("Security updates waiting", "Restart needed")


def _backup_answer(r: Read) -> Answer | None:
    states = [str(x["Backup"]) for x in r.rows(SERVERS)]
    if not states:
        return None
    good = states.count("Backed up")
    colours = (("Backed up", "blue"), ("First backup due", "slate"), ("Not known", "slate"))
    colours += (("Only its databases", "amber"), ("Last backup failed", "amber"), ("No recent backup", "red"))
    colours += (("Backups stopped", "red"), ("No Azure Backup", "red"))
    return Answer(
        f"{good:,} of {len(states):,} backed up",
        "Servers with a recent copy in Azure.",
        [Bit(name, f"{states.count(name):,}", states.count(name), c) for name, c in colours if name in states],
        ("Servers without a good backup", "Servers"),
    )


def _backup_owner(r: Read) -> Owner | None:
    every, bad = r.count("Servers"), r.count("Servers without a good backup")
    late, loose = r.count("Missing security updates"), r.count("Vaults that keep nothing deleted")
    if not every or bad is None:
        return None
    rows = r.rows(SERVERS)
    broken = [x for x in rows if str(x["Backup"]).startswith(BROKEN)]
    bare = [x for x in rows if str(x["Backup"]).startswith(BARE)]
    unsure = any(str(x["Backup"]) == "Not known" for x in rows)
    text = [
        f"You run {counted(every, 'server')} in Microsoft's cloud. Microsoft keeps the building running, but copies "
        "of what's on them are up to you."
    ]
    asks = []
    if broken:
        n = len(broken)
        text.append(
            f"{number(n)} {verb(n, 'was', 'were')} being copied, and the copies have stopped or failed. If "
            f"{verb(n, 'that server', 'one of those servers')} broke today, you'd go back to an old copy."
        )
        asks.append(
            Ask(
                f"Let us get {verb(n, 'that backup', f'those {number(n).lower()}')} going again",
                "It doesn't interrupt anybody. We'd restore a few files afterwards, to prove it works.",
            )
        )
    if bare:
        n = len(bare)
        names = _names([str(x["Server"]) for x in bare]) if n < 4 else f"{number(n)} servers"
        text.append(
            f"{names} {verb(n, 'has', 'have')} no full copy in Azure. That's fine if another product does it, or if "
            f"nothing on {verb(n, 'it', 'them')} matters."
        )
        asks.append(
            Ask(
                f"Decide about the {verb(n, 'server', f'{number(n).lower()} servers')} with no copy",
                "Keeping a copy costs a little each month. Building a server again takes days.",
                "Tell us what each one is for, and whether you could do without it.",
            )
        )
    if late:
        text.append(
            f"{number(late)} {verb(late, 'is', 'are')} also missing security updates. Installing them means a restart."
        )
        asks.append(
            Ask(
                "Pick an evening for updates",
                "Criminals use the weaknesses that updates close, often within days.",
                "Tell us an evening when nobody needs the servers.",
            )
        )
    if loose:
        text.append(
            f"A thief's first move is to delete the copies. {number(loose)} of the places yours are kept would let "
            "them go for good."
        )
        asks.append(
            Ask("Protect the copies too", "Deleted copies would then be kept for at least two weeks. It's free.")
        )
    if bad:
        story = Story(
            f"{number(bad)} {verb(bad, 'server', 'servers')} without Azure backups"
            if len(bare) == bad
            else "Backups that aren't there",
            f"{_of(bad, every, 'server')} in Azure {verb(bad, 'has', 'have')} no good, recent copy.",
            lambda ink: drawn.racks(ink, every, bad),
            "No recent copy to restore",
        )
    elif unsure:
        return None
    elif late:
        story = Story(
            f"{number(late)} {verb(late, 'server', 'servers')} missing security updates",
            f"{_of(late, every, 'server')} in Azure {verb(late, 'is', 'are')} missing security updates.",
            lambda ink: drawn.racks(ink, every, late),
        )
    else:
        story = Story(
            "Every server has a backup",
            f"{_of(every, every, 'server')} in Azure {verb(every, 'has', 'have')} a recent copy to go back to.",
            lambda ink: drawn.racks(ink, every, 0),
        )
        text.append(
            f"{verb(every, 'It', 'All of them')} {verb(every, 'was', 'were')} copied on schedule. A copy only counts "
            "if it can be put back, so it's worth restoring one now and then."
        )
        if late == 0 and not any(str(x["Updates"]).startswith(UNCHECKED) for x in rows):
            text.append("Security updates are in place too. There's nothing you need to do.")
    figures = [(f"{every - bad:,} of {every:,}", "servers with a good, recent copy", "")]
    if late:
        figures.append((f"{late:,}", "missing security updates", ""))
    listed = [(str(x["Server"]), str(x["Backup"]), display(x["Last backup"]) or "Not known") for x in (*broken, *bare)]
    return Owner(
        story,
        "",
        text[:4],
        figures,
        [],
        asks[:3],
        Table("Which servers", ("Server", "Its backup", "Last copy"), listed) if listed else None,
    )


AZURE_BACKUP = Paper(
    letter="It shows which of your servers in Azure have a recent backup and the latest security updates.",
    answer=_backup_answer,
    chart=False,
    beside=("In short",),
    blocks=(
        Block(
            SERVERS,
            "Get these backups working again",
            f"Open the vault in [Azure](azure), then [Backup items]({LEARN}azure/backup/backup-azure-manage-vms). A "
            "stopped one has Resume backup. For a failed one, open Backup jobs for the error and look it up in "
            f"[Microsoft's list]({LEARN}azure/backup/backup-azure-vms-troubleshoot). Then run Backup now and check it "
            "finishes.",
            short="Not working",
            colour="critical",
            noun="server",
            columns=("Server", "Backup", "Last backup", "Kept in", "Power", "Subscription"),
            only=_starts("Backup", *BROKEN),
        ),
        Block(
            SERVERS,
            "Back these servers up",
            "Skip any that another product covers. For the rest, open the server in [Azure](azure), then "
            f"[Backup]({LEARN}azure/backup/quick-backup-vm-portal), and pick a vault in the same region. The first "
            "backup starts at the next scheduled time unless you choose Backup now.",
            short="No backup",
            colour="red",
            noun="server",
            columns=("Server", "Backup", "System", "Power", "Group", "Subscription"),
            only=_starts("Backup", *BARE),
        ),
        Block(
            SERVERS,
            "Install the security updates, then restart",
            f"Agree a time, then [Update Manager > One-time update]({LEARN}azure/update-manager/quickstart-on-demand) "
            "in [Azure](azure) does several at once. Make sure last night's backup worked before you start.",
            short="Updates",
            colour="red",
            noun="server",
            columns=("Server", "Updates", "Security updates", "Other updates", "Who updates it", "Subscription"),
            only=_starts("Updates", *SECURITY_DUE),
        ),
        Block(
            "Where backups are kept",
            "Keep deleted backups for a while",
            f"Open the vault in [Azure](azure), then Properties, and turn on [soft delete]({LEARN}azure/backup/"
            "backup-azure-security-feature-cloud). It keeps a deleted backup for 14 days or more.",
            short="Vaults",
            colour="amber",
            noun="vault",
            only=_starts("Deleted backups are kept", "No"),
        ),
        Block(
            SERVERS,
            "Have these checked for updates",
            f"Turn on [Periodic assessment]({LEARN}azure/update-manager/assessment-options) in Update Manager > "
            "Settings. It looks every 24 hours, but only at a server that's running.",
            short="Not checked",
            colour="amber",
            noun="server",
            columns=("Server", "Updates", "Last checked", "Power", "Who updates it", "Subscription"),
            only=_starts("Updates", *UNCHECKED),
        ),
        Block(
            KEPT,
            "Look at these other backups",
            "They're databases, disks and shares. Open the vault, then Backup jobs, for what went wrong.",
            short="Other backups",
            colour="amber",
            noun="backup",
            columns=("Name", "What it is", "State", "Last backup", "How it went", "Kept in"),
            only=lambda row: str(row.get("What it is")) != "Server" and row.get("flag") in ("high", "medium"),
        ),
        Block(
            SERVERS,
            title="Servers that are fine",
            columns=("Server", "Backup", "Last backup", "Updates", "Last checked", "Power", "Kept in"),
            only=lambda row: (
                not str(row.get("Backup")).startswith((*BROKEN, *BARE))
                and not str(row.get("Updates")).startswith((*SECURITY_DUE, *UNCHECKED))
            ),
        ),
        Block(
            KEPT,
            title="Everything Azure backs up",
            columns=("Name", "What it is", "State", "Last backup", "How it went", "Schedule", "Kept in"),
            ungrouped=True,
            only=lambda row: str(row.get("What it is")) == "Server" or row.get("flag") not in ("high", "medium"),
        ),
        Block(
            "Where backups are kept",
            title="Vaults that keep deleted backups",
            only=lambda row: not str(row.get("Deleted backups are kept")).startswith("No"),
        ),
    ),
    owner=_backup_owner,
)


# -- What Microsoft is switching off --------------------------------------------------------------------------------

DATES, WHO = "Changes that affect this client", "Who and what is affected"
UNREAD = "Couldn't be checked"
PLAINLY = {  # what's ending, as its owner would say it
    "Dynamic groups using the memberOf preview": "Groups that fill themselves from other groups",
    "SharePoint and OneDrive plans sold on their own": "File storage licences sold on their own",
    "OneDrives given 1 TB by mistake": "Extra personal file storage given by mistake",
    "Copilot Business extra charges on by default": "Extra charges for Copilot, on by default",
    "Sending email with a password (SMTP AUTH)": "Printers and programs that send email with only a password",
    "Text and voice codes for most people": "Sign-in codes by text or phone call",
    "Security questions for resetting a password": "Security questions for a forgotten password",
    "Exchange Web Services": "The old way for other programs to read your email",
    "Older versions of Entra Connect Sync": "The old link between your office server and Microsoft 365",
    "Conditional Access custom controls": "Sign-in checks made by another company",
    "Text and voice codes for Global Administrators and external users": "Text codes for administrators and visitors",
}


def _passed(row: dict) -> bool:
    return str(row.get("Days left")) == "Passed"


def _deadline_answer(r: Read) -> Answer | None:
    rows = r.rows(DATES)
    if not rows:
        return None
    left = [x["Days left"] for x in rows]
    days = [d for d in left if isinstance(d, int)]
    past, soon, half = left.count("Passed"), sum(d <= 60 for d in days), sum(60 < d <= 180 for d in days)
    bits = (
        Bit("Already passed", str(past), past, "critical"),
        Bit("In the next 60 days", str(soon), soon, "red"),
        Bit("In 2 to 6 months", str(half), half, "amber"),
        Bit("Later", str(len(rows) - past - soon - half), len(rows) - past - soon - half, "blue"),
    )
    return Answer(
        counted(len(rows), "change"),
        "What Microsoft is ending that's in use here.",
        [b for b in bits if b.amount],
        ("Affect this client", "To check"),
    )


def _deadline_owner(r: Read) -> Owner | None:
    hit, unread, rows = r.count("Affect this client"), r.count(UNREAD), r.rows(DATES)
    if hit is None or unread is None:
        return None
    n = len(rows)
    past = [x for x in rows if _passed(x)]
    ahead = [x for x in rows if not _passed(x)]
    say = lambda x: PLAINLY.get(str(x["What's ending"]), str(x["What's ending"]))  # noqa: E731
    text = [
        "Microsoft switches off older features every year. We keep its list of dates, and check each one "
        "against what you use."
    ]
    if not n:
        if unread:
            return None
        text.append("Nothing on the list today touches you. We'll keep checking, so there's nothing you need to do.")
        return Owner(
            Story(
                "Nothing you use is ending",
                "No change that Microsoft has announced affects you today.",
                lambda ink: drawn.calendar(ink, 0),
            ),
            "",
            text,
            feet=[("0", "changes that touch you")],
        )
    first = ahead[0] if ahead else None
    when = str(first["Date"]) if first else ""
    when = when[:1].lower() + when[1:] if when.startswith(("From", "Between")) else when
    text.append(
        f"{number(n)} {verb(n, 'touches', 'touch')} you. After its date, whatever still uses the old way can stop "
        "working, often without a warning on the day."
    )
    if past:
        k = len(past)
        text.append(
            f"{number(k)} {verb(k, 'date has', 'dates have')} already passed. Some of what "
            f"{verb(k, 'it', 'they')} changed can still look as if it works, so it's easy to miss."
        )
    asks = []
    if past:
        asks.append(
            Ask(
                f"Finish the {verb(len(past), 'one that is', 'ones that are')} late",
                "The date has gone, so there's nothing to wait for.",
                "Agree a day for it with us.",
            )
        )
    if first:
        asks.append(
            Ask(
                "Get ready for the next date",
                f"{say(first)}: {when}." if not when.startswith(("from", "between")) else f"{say(first)}, {when}.",
                "Tell the people it touches that we'll be in touch.",
            )
        )
    if len(ahead) > 1:
        asks.append(
            Ask(
                "Put the rest in your plan",
                "Some need money or a supplier's help, so they're easier with a few months in hand.",
                "Look down the dates and tell us which months to avoid.",
            )
        )
    table = [(say(x), str(x["Date"]), str(x["How much"])) for x in rows]
    return Owner(
        Story(
            f"{number(n)} Microsoft {verb(n, 'change affects', 'changes affect')} you",
            f"Microsoft is ending {counted(n, 'thing')} that you use"
            + (
                f", and {number(len(past)).lower()} of the dates {verb(len(past), 'has', 'have')} passed."
                if past and n > 1
                else "."
            ),
            lambda ink: drawn.calendar(ink, n),
            "What changes, and when",
        ),
        "",
        text,
        [
            (f"{n:,}", verb(n, "change that touches you", "changes that touch you"), ""),
            *([(f"{len(past):,}", verb(len(past), "date already past", "dates already past"), "")] if past else []),
        ],
        [],
        asks,
        Table("The dates", ("What's ending", "When", "How much"), table, most=12),
    )


DEADLINES = Paper(
    letter="It shows which of the changes Microsoft has set a date for affect you, and when.",
    answer=_deadline_answer,
    chart=False,
    blocks=(
        Block(
            DATES,
            "Work down these, soonest first",
            "Any whose date has passed come first. Open Microsoft's page before you book the work, because it does "
            "move dates. Check it means the last step needs a person to look. Everyone it touches is listed below.",
            short="What to do",
            colour="red",
            noun="change",
            columns=(
                "What's ending",
                "Date",
                "Days left",
                "Here",
                "How much",
                "What stops",
                "What to do first",
                "Microsoft's page",
            ),
            widths=(15, 9, 6, 8, 9, 23, 24, 6),
            ungrouped=True,
        ),
        Block(
            UNREAD,
            "Find out about these",
            "The table says what was missing. Put that right and refresh the data, or look on Microsoft's page.",
            short="Not checked",
            colour="slate",
            noun="change",
        ),
        Block(
            WHO,
            title="Who and what each change touches",
            name="Name",
            under=("Kind", "Why it's listed"),
            group="What's ending",
        ),
        Block("Whose OneDrive is too full", title="OneDrives that are too full"),
        Block("Nothing to do", title="Changes that don't affect anything here"),
    ),
    owner=_deadline_owner,
)


# -- Service health -------------------------------------------------------------------------------------------------

OPEN, SERVICES, ACTION, MAJOR = "Open issues", "Status now", "Changes needing action", "Major changes"
ADMIN = f"[Microsoft 365 admin centre]({LEARN}microsoft-365/enterprise/view-service-health)"


def _troubled(r: Read) -> int:
    """How many services Microsoft is fixing something in. One can have a problem and still be up."""
    named = {str(x["Service"]) for x in r.rows(OPEN)}
    return sum(bool(x["flag"]) or str(x["Service"]) in named for x in r.rows(SERVICES))


def _health_answer(r: Read) -> Answer | None:
    incidents, advisories, services = r.count("Open service incidents"), r.count("Open advisories"), r.rows(SERVICES)
    if incidents is None or advisories is None:
        return None
    n = incidents + advisories
    down = _troubled(r)
    bits = (
        Bit("With a problem", str(down), down, "red"),
        Bit("Working", str(len(services) - down), len(services) - down, "blue"),
    )
    return Answer(
        f"{counted(n, 'problem')} open" if n else "Nothing is down",
        "Microsoft's services, as it reports them." if services else "",
        [b for b in bits if b.amount],
        ("Open service incidents", "Open advisories"),
    )


SERVICE_NAMES = {
    "Exchange Online": "email",
    "Microsoft Teams": "Teams",
    "SharePoint Online": "shared files",
    "OneDrive for Business": "OneDrive",
    "Microsoft Intune": "device management",
    "Microsoft Entra": "signing in",
}


def _health_owner(r: Read) -> Owner | None:
    incidents, advisories, due = (
        r.count("Open service incidents"),
        r.count("Open advisories"),
        r.count("Action needed"),
    )
    services, issues = r.rows(SERVICES), r.rows(OPEN)
    if incidents is None or advisories is None or not services:
        return None
    n, down = incidents + advisories, _troubled(r)
    text = [
        f"You use {counted(len(services), 'Microsoft service')}: email, Teams, files and so on. When one has "
        "trouble, it's Microsoft that has to fix it. Knowing early saves everybody hunting for a fault in the office."
    ]
    asks = []
    if issues:
        hit = list(dict.fromkeys(SERVICE_NAMES.get(str(x["Service"]), str(x["Service"])) for x in issues))
        text.append(
            f"Microsoft was working on {counted(n, 'problem')} when this was written, with {_names(hit)}. "
            f"{verb(n, 'It', 'They')} may not have touched everybody."
        )
        asks.append(
            Ask(
                "Tell us if your staff noticed",
                "There's nothing to repair at your end. If it stopped work, we can ask Microsoft for the full story.",
                "Send us the time, and who it touched.",
            )
        )
    else:
        text.append("Microsoft reports nothing wrong with any of them today.")
    if due:
        soonest = min((x for x in r.rows(ACTION)), key=lambda x: str(x["Act by"]))
        text.append(
            f"Microsoft has also announced {counted(due, 'change')} that {verb(due, 'needs', 'need')} something done "
            f"by a date. The first is {display(soonest['Act by'])}. We read these for you."
        )
        asks.append(
            Ask(
                "Leave the announcements to us",
                "We read each one, and come to you when your staff would notice.",
            )
        )
    elif not issues:
        text.append("There's nothing you need to do.")
    if incidents or down:
        k = down or incidents
        story = Story(
            f"{number(down)} Microsoft {verb(down, 'service has', 'services have')} problems"
            if down
            else f"Microsoft is fixing {counted(n, 'problem')}",
            f"{_of(down, len(services), 'Microsoft service')} {verb(down, 'has', 'have')} a problem today."
            if down
            else f"Microsoft is working on {counted(n, 'problem')} that may touch you.",
            lambda ink: drawn.lamps(ink, len(services), k),
            "It isn't your computers",
        )
    elif issues:
        story = Story(
            f"{number(n)} small {verb(n, 'problem', 'problems')} at Microsoft",
            f"{_of(len(services), len(services), 'service')} {verb(len(services), 'is', 'are')} up, with "
            f"{counted(n, 'smaller problem')} being fixed.",
            lambda ink: drawn.lamps(ink, len(services), 0),
        )
    else:
        story = Story(
            "Every Microsoft service is working",
            f"{_of(len(services), len(services), 'Microsoft service')} {verb(len(services), 'is', 'are')} "
            "working normally.",
            lambda ink: drawn.lamps(ink, len(services), 0),
        )
    figures = [(f"{len(services) - down:,} of {len(services):,}", "services working normally", "")]
    if due:
        figures.append((f"{due:,}", verb(due, "change with a date", "changes with a date"), ""))
    listed = [(str(x["Title"]), str(x["Service"]), display(str(x["Started (UTC)"])[:10])) for x in issues]
    return Owner(
        story,
        "",
        text,
        figures,
        [],
        asks,
        Table("What Microsoft is fixing", ("Problem", "Service", "Since"), listed) if listed else None,
    )


HEALTH = Paper(
    letter="It shows how Microsoft's services are running, and which of its coming changes need something done.",
    answer=_health_answer,
    chart=False,
    blocks=(
        Block(
            OPEN,
            "Tell people about these, and don't hunt for a fault",
            f"Microsoft has to fix them. In the {ADMIN}, open Health > Service health and choose the issue for its "
            "latest news, or to have updates emailed to you.",
            short="Open problems",
            colour="red",
            noun="problem",
            columns=("Title", "Service", "Kind", "Status", "Impact", "Started (UTC)", "ID"),
            widths=(20, 12, 8, 12, 28, 12, 8),
        ),
        Block(
            ACTION,
            "Do these before their dates",
            f"Find the post by its ID in Health > [Message center]({LEARN}microsoft-365/admin/manage/message-center): "
            "it says what to change and who will notice.",
            short="Changes to make",
            colour="amber",
            noun="change",
            columns=("Title", "Services", "Act by", "Category", "Major change", "ID"),
            widths=(38, 20, 12, 14, 8, 8),
        ),
        Block(
            MAJOR,
            title="Major changes with no date to act by",
            columns=("Title", "Services", "Published", "Last updated", "ID"),
        ),
        Block(SERVICES, title="Every service now"),
        Block("Recently resolved", title="Fixed in the last 30 days"),
        Block("Other recent posts", title="Other news from Microsoft"),
        Block("Revisions", title="Announcements Microsoft has rewritten"),
        Block("Listing changes", title="Announcements that came and went"),
    ),
    owner=_health_owner,
)


# -- Rewritten announcements ----------------------------------------------------------------------------------------


def _moved_date(row: dict) -> bool:
    """A rewrite that moved the date to act by, which is the one that changes a plan."""
    return any(p.startswith("Action due") for p in _parts(row.get("After")))


def _revisions_owner(r: Read) -> Owner | None:
    n, gaps = r.count("Revisions"), r.count("Collections not compared")
    if n is None or gaps is None:
        return None
    rows = r.rows("Revisions")
    moved = sum(_moved_date(x) for x in rows)
    text = [
        "Microsoft announces its changes ahead of time, then often rewrites the announcement. A date moves, or "
        "something small turns into something big. We keep every version, so a plan never rests on an old one."
    ]
    if n:
        text.append(
            f"In the last three months it rewrote them {counted(n, 'time')}. "
            + (
                f"{number(moved)} of those {verb(moved, 'moved', 'moved')} a date that something has to be done by."
                if moved
                else "Not one of those moved a date that something has to be done by."
            )
        )
        text.append("That's our job to follow. There's nothing you need to do.")
        story = Story(
            f"Microsoft moved {counted(moved, 'deadline')}" if moved else "No dates moved",
            f"It rewrote its announcements {counted(n, 'time')} in the last three months.",
            lambda ink: drawn.notices(ink, n),
            "Why we keep every version",
        )
        figures = [
            (f"{n:,}", verb(n, "rewrite", "rewrites"), ""),
            (f"{moved:,}", verb(moved, "date moved", "dates moved"), ""),
        ]
        return Owner(story, "", text, figures)
    if gaps:
        return None
    text.append("Nothing has been rewritten in the last three months. There's nothing you need to do.")
    return Owner(
        Story(
            "No announcements rewritten",
            "Microsoft hasn't rewritten any announcement we've seen in the last three months.",
            lambda ink: drawn.notices(ink, 0),
        ),
        "",
        text,
        feet=[("0", "rewrites in three months")],
    )


REVISIONS = Paper(
    letter="It shows which of Microsoft's announcements were rewritten lately, and which dates moved.",
    chart=False,
    blocks=(
        Block(
            "Revisions",
            title="Announcements whose date moved",
            columns=("Title", "Before", "After", "Seen (UTC)", "Post ID"),
            widths=(28, 25, 25, 12, 10),
            only=_moved_date,
        ),
        Block(
            "Revisions",
            title="Other rewrites",
            columns=("Title", "Before", "After", "Seen (UTC)", "Post ID"),
            widths=(28, 25, 25, 12, 10),
            only=lambda row: not _moved_date(row),
        ),
        Block(
            "Listing changes",
            title="Announcements that came and went",
            name="Title",
            under=("Post ID", "was due {Last action due}"),
            when="Seen (UTC)",
            group="Change",
        ),
        Block("Not compared", title="Nights that couldn't be compared"),
    ),
    owner=_revisions_owner,
)

PAPERS: dict[str, Paper] = {
    "devices": DEVICES,
    "hybrid": HYBRID,
    "laptop-protection": PROTECTION,
    "installed-apps": APPS,
    "software-weaknesses": WEAKNESSES,
    "autopilot": AUTOPILOT_PAPER,
    "intune-policies": POLICIES,
    "laptop-replacement": PLAN,
    "mobile-devices": MOBILE,
    "cloud-pcs": CLOUD,
    "azure-security": AZURE_SECURITY,
    "azure-overview": AZURE_BILL,
    "azure-backup": AZURE_BACKUP,
    "microsoft-deadlines": DEADLINES,
    "service-health": HEALTH,
    "message-revisions": REVISIONS,
}
