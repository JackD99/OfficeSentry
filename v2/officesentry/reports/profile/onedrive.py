"""OneDrive: storage and what's shared."""

from __future__ import annotations

from ...collectors.sharepoint import anyone_can_edit, org_can_edit, outside_can_edit
from ...item_access import shared_items
from ...text import plural as _plural
from ...values import int_or_none
from ..data_reports import Link, Section
from .base import CLOSED, NOT_KNOWN, Part, Person, _day, part

# Whether the people in the "Shared with" column can edit, by the widest way the item is shared.
CAN_EDIT = {"anyone": anyone_can_edit, "external": outside_can_edit, "organization": org_can_edit}


def _size_text(n) -> str:
    from ..sharepoint import size

    return size(n)


@part(70, "onedrive", "OneDrive")
def onedrive_part(p: Person) -> Part:
    result = Part("onedrive", "OneDrive")
    status = (p.snap.objects("sharepoint_usage", "usage_status") or [None])[0]
    drives = p.snap.objects("sharepoint_usage", "onedrive")
    scan = (p.snap.objects("shared_files", "scan_status") or [None])[0]
    may = p.repeats("shared-files")
    shared = (shared_items(p.snap, p.now) or []) if may and scan and scan.get("available") else None
    if drives is None and shared is None and may:
        result.unavailable = "OneDrive data hasn't been collected yet. Refresh SharePoint and OneDrive usage."
        return result
    if status and status.get("concealed"):
        result.note = (
            "Microsoft hides people's names in this tenant's usage reports, so OneDrive storage can't "
            "be matched to accounts. An admin can turn this off in the Microsoft 365 admin centre "
            "(Settings, Org settings, Reports)."
        )
    drive = next((r for r in drives or [] if not r.get("deleted") and p.named(r.get("ownerPrincipalName"))), None)
    if drive:
        used, quota = int_or_none(drive.get("storageUsed")), int_or_none(drive.get("storageAllocated"))
        stored = NOT_KNOWN if used is None else _size_text(used)
        result.facts.append(
            ("Storage used", stored + (f" of {_size_text(quota)}" if quota and used is not None else ""))
        )
        for label, key in (("Files", "files"), ("Files active in the last 30 days", "activeFiles")):
            n = int_or_none(drive.get(key))
            result.facts.append((label, NOT_KNOWN if n is None else f"{n:,}"))
        result.facts.append(("Last activity, by anyone", _day(drive.get("lastActivityDate")) or "None recorded"))
        result.summary = stored
        if not p.enabled and used:
            p.flag(
                "low",
                f"Sign-in is blocked and the OneDrive still holds {_size_text(used)}. Move what's needed "
                "before the account is deleted.",
                "onedrive",
                "Move what's needed before the account is deleted.",
            )

    names = p.keys | ({p.user["displayName"].lower()} if p.user.get("displayName") else set())
    mine = [  # shared with anyone, outside or the whole organisation; not only with colleagues
        s
        for s in shared or []
        if s.get("personal") and s.get("exposure") and isinstance(s.get("owner"), str) and s["owner"].lower() in names
    ]
    if not may:
        result.note = f"{result.note} {CLOSED}".strip()
    elif shared is None:
        result.note = (
            result.note + " " if result.note else ""
        ) + "Shared files haven't been scanned, so sharing isn't shown."
    elif mine:
        order = {"anyone": 0, "external": 1, "organization": 2}
        table = Section("Shared from this OneDrive", ["File or folder", "Shared with", "Can edit", "Link expires"])
        for s in sorted(mine, key=lambda s: (order.get(s.get("exposure"), 3), (s.get("path") or "").lower())):
            text = (s.get("path") or s.get("name") or "?") + (" (folder)" if s.get("folder") else "")
            who = (
                {"anyone": "Anyone with the link", "organization": "Everyone in the organisation"}.get(
                    s.get("exposure")
                )
                or ", ".join(s.get("externalPeople") or [])
                or "People outside"
            )
            expires = [lk.get("expires") for lk in s.get("links") or [] if lk.get("scope") == "anonymous"]
            table.add(
                [
                    Link(text, s["webUrl"]) if s.get("webUrl") else text,
                    who,
                    CAN_EDIT.get(s.get("exposure"), outside_can_edit)(s),
                    ("Never" if not all(expires) else _day(min(expires))) if expires else "",
                ],
                {"anyone": "high", "external": "medium"}.get(s.get("exposure")),
            )
        result.tables.append(table)
        anyone = sum(s.get("exposure") == "anyone" for s in mine)
        outside = sorted({e for s in mine for e in s.get("externalPeople") or []})
        if anyone:
            p.flag(
                "high",
                f"Shares {_plural(anyone, 'item')} from OneDrive with anyone who has the link.",
                "onedrive",
                "Check each still needs an open link. If not, share it with named people instead.",
            )
        if outside:
            p.flag(
                "medium",
                f"Shares OneDrive files with {_plural(len(outside), 'person', 'people')} outside the "
                f"organisation ({', '.join(outside[:3])}{' and more' if len(outside) > 3 else ''}).",
                "onedrive",
                "Check they should still have them.",
            )
        if anyone:
            result.summary, result.tone = "Shared with anyone", "bad"
        elif outside:
            result.summary, result.tone = "Shared outside", "warn"
    if not drive and not result.tables:
        if drives is None or (status and status.get("concealed")):
            result.summary, result.empty = NOT_KNOWN, "Whether this account has a OneDrive isn't known."
        else:
            result.summary, result.empty = "None", "No OneDrive found for this account."
        result.partly = bool(result.note)
    return result
