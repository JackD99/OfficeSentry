"""Papers about storage: SharePoint and OneDrive."""

from __future__ import annotations

import re

from .. import cover_pictures as pictures
from ..sharepoint import size
from .model import Answer, Ask, Bit, Block, Owner, Paper, Read, Story, Table, Where, amount

CARE = (
    "Check first that no retention policy or legal hold covers what you delete. SharePoint can take 48 hours to show "
)


def _answer(r: Read) -> Answer | None:
    f = r.facts.get("storage")
    if not f or f["used"] > f["limit"]:
        return None
    used, free = r.report.tiles[0], r.report.tiles[1]
    files = "Files and versions not told apart" if f["unsplit"] else "Files"
    bits = [
        Bit(files, size(f["files"] + f["other"]), f["files"] + f["other"], "blue"),
        Bit("Kept by a policy", size(f["holds"]), f["holds"], "slate"),
        Bit("Older versions", size(f["versions"]), f["versions"], "amber"),
        Bit("Recycle bins", size(f["bins"]), f["bins"], "red"),
        Bit("Free", size(f["limit"] - f["used"]), f["limit"] - f["used"], "free"),
    ]
    said = (used.label, free.label, "Older versions", "Recycle bins", "Untouched for 2 years")
    return Answer(f"{used.value} full", f"{used.foot}. {free.foot}.", [b for b in bits if b.amount], said)


def _worth(fact: str):
    return lambda report: size(report.facts["storage"][fact]) if report.facts.get("storage", {}).get(fact) else ""


def _owner(r: Read) -> Owner | None:
    f, full = r.facts.get("storage"), re.fullmatch(r"([\d.]+)%", r.said("Storage limit used"))
    if not f or not full or f["used"] > f["limit"] * 1.5:
        return None
    used = float(full[1])
    free = next((t.foot for t in r.report.tiles if t.label == "Free space"), "")
    months = re.search(r"Full in about ([\w ]+?) at", free)
    old, bins, versions = f["old"], f["bins"], f["versions"]
    tight = used >= 80
    if tight:
        story = Story(
            "Out of room" if used >= 100 else "Running out of room",
            f"The storage your shared files live in is {full[0]} full.",
            lambda ink: pictures.shelves(ink, min(used, 100) / 100),
            "What's filling it up",
        )
    else:
        story = Story(
            "Room to grow",
            f"The storage your shared files live in is {full[0]} full.",
            lambda ink: pictures.shelves(ink, used / 100),
            "What it's used for",
        )
    text = []
    if months:
        text.append(
            f"At the rate it's growing, it will be full in about {months[1]}. When that happens nobody can save or "
            "upload to your shared sites until something is deleted or more storage is bought."
        )
    elif tight:
        text.append(
            "When it's full, nobody can save or upload to your shared sites until something is deleted or more "
            "storage is bought."
        )
    if old > f["used"] * 0.15:
        text.append(
            f"Most of the easy room is in old files. {size(old)} hasn't been changed by anybody for two years or more. "
            "Some of it you'll have to keep, and that can move to cheaper storage. The rest can go."
            if old > max(bins, versions)
            else f"{size(old)} hasn't been changed by anybody for two years or more."
        )
    quick = bins + versions
    if quick > f["used"] * 0.03:
        text.append(
            f"Another {size(quick)} is things nobody sees: files already deleted, and old copies that are kept every "
            "time a document is saved. We can clear most of that without touching a file anybody uses."
        )
    asks = []
    if old > f["used"] * 0.05:
        asks.append(
            Ask(
                "Decide what happens to old files",
                f"{size(old)} hasn't changed for two years. We'll give each site's owner a list of theirs, largest "
                "first.",
                "Tell us how long you have to keep records, and who should decide for each site.",
            )
        )
    if bins:
        asks.append(
            Ask(
                "Empty the recycle bins",
                f"Deleted files still take up {size(bins)}. Emptying the bins gives that room back, and we can still "
                "bring a file back until 93 days after it was deleted.",
                "Nothing, unless you've deleted something lately that you want back.",
            )
        )
    if versions > f["used"] * 0.03:
        asks.append(
            Ask(
                "Keep fewer old copies",
                f"Earlier copies of documents take up {size(versions)}. We'd keep enough to undo a mistake, and stop "
                "the rest building up.",
                "Your agreement, because copies we remove can't be brought back.",
            )
        )
    sites = [
        (str(x["Site"]), str(x["Storage used"]), str(x["Untouched 2+ years"]))
        for x in r.rows("Sites by storage")
        if amount(x.get("Storage used"))
    ]
    table = None
    if len(sites) > 1:
        table = Table(
            "Where the space goes",
            ("Site", "Space used", "Not changed for 2 years"),
            sites,
            "The largest {shown} of {all}.",
        )
    parts = [b for b in (_answer(r) or Answer("")).bits if b.colour != "free"]
    plain = {"Files": "Files", "Older versions": "Old copies", "Recycle bins": "Deleted files"}
    whole = sum(b.amount for b in parts) or 1
    return Owner(
        story,
        (f"About {months[1]} left before nobody can save." if months else "")
        if tight
        else "There's room for now. This is what takes it up, and what could go.",
        text,
        [
            (r.said("Free space"), "still free", ""),
            (size(old), "not changed for 2 years", ""),
            (size(quick), "in deleted files and old copies", ""),
        ],
        [(plain.get(b.label, b.label), b.value, b.amount / whole, b.colour) for b in parts if b.amount / whole >= 0.02],
        asks,
        table,
    )


PAPERS = {
    "sharepoint-storage": Paper(
        letter="It shows how full the storage for your shared files is, and what is taking up the space.",
        before=CARE + "the space you've freed. Some untouched files have old versions too, so what the jobs free can't "
        "be added together.",
        answer=_answer,
        where=Where(
            "Sites by storage",
            "Site",
            plain=(("Storage used", "Used"),),
            shaded=(
                ("Untouched 2+ years", "Untouched 2 years", "teal", "Largest files untouched for 2 years"),
                ("Older versions", "Old versions", "amber", "storage"),
                ("Recycle bin", "Recycle bin", "red", "recycle_bin"),
            ),
        ),
        chart=False,
        beside=("Where the space goes", "Largest files", "Sites by storage"),
        blocks=(
            Block(
                "Largest files untouched for 2 years",
                "Archive or delete old files",
                "Send each owner their site's list. Archive what has to be kept, and delete the rest.",
                short="Old files",
                colour="teal",
                worth=_worth("old"),
                name="{File:name}",
                under=("{File:folder}", "{Changed by}"),
                when="Last change",
                figure="Size",
                group="Location",
                opens=(("What uses space", "storage"),),
                each=13,
            ),
            Block(
                "Files with the most version history",
                "Cut back version history",
                "Set a limit in the [SharePoint admin centre](sharepoint), under Settings, Version history limits. It "
                "covers new libraries, so trim the ones below with a [PowerShell trim job]"
                "(https://learn.microsoft.com/sharepoint/trim-versions). Run its what-if report first: trimmed "
                "versions can't come back.",
                short="Version history",
                colour="amber",
                worth=_worth("versions"),
                name="{File:name}",
                under=("{File:folder}", "version {Version}"),
                when="Last change",
                figure="Older versions",
                group="Location",
                opens=(("What uses space", "storage"),),
                each=13,
            ),
            Block(
                "Largest items in recycle bins",
                "Empty the recycle bins",
                "Ask each owner, then open the bin and empty it. That frees the space. Items can still be brought "
                "back from the second-stage bin until 93 days after they were deleted.",
                short="Recycle bins",
                colour="red",
                worth=_worth("bins"),
                name="Item",
                under=("{Deleted from}",),
                when="Deleted",
                figure="Size",
                group="Site",
                opens=(("Open its recycle bin", "recycle_bin"),),
            ),
            Block(
                "OneDrives nearly full",
                "Help people whose OneDrive is nearly full",
                "Ask them to move or delete their largest files, or raise their quota in the "
                "[SharePoint admin centre](sharepoint).",
                short="Full OneDrives",
                colour="blue",
                noun="OneDrive",
                name="Person",
                under=("{Used} of {Quota}", "recycle bin {Recycle bin}", "older versions {Older versions}"),
                figure="Share used",
            ),
            Block(
                "Libraries that keep few older versions",
                "Turn on version history where it's missing",
                "Open the library's settings, then Versioning settings. Without it, a file somebody overwrites or "
                "ransomware encrypts can't be put back.",
                short="Missing versions",
                colour="slate",
                noun="library",
                name="Library",
                under=("{Site}",),
                figure="Older versions kept",
            ),
            Block(
                "Largest files in nearly full OneDrives",
                title="Largest files in the OneDrives nearly full",
                name="{File:name}",
                under=("{Person}", "{File:folder}"),
                when="Last change",
                figure="Size",
            ),
            Block(
                "Largest folders",
                name="{Folder:name}",
                under=("{Folder:folder}", "{Files} files", "{Share of library} of its library"),
                figure="Size",
                group="Location",
            ),
            Block(
                "Libraries",
                name="Library",
                under=("{Files} files", "highest version {Highest version}", "older versions {Older versions}"),
                when="Last change",
                figure="Size",
                ungrouped=True,
            ),
        ),
        owner=_owner,
    ),
}
