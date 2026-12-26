"""Teams phone numbers: every number the client has, how it's provided and what it's assigned to.

Needs TeamsTelephoneNumber.Read.All, added in Office Sentry 2.10 (``permission_batch``): until the client approves it,
nothing is read and the status says waiting, so the run doesn't fail. Microsoft offers the list in the commercial cloud
only (``clouds.CLOUDS``' ``missing``). A read that goes wrong fails the run, so the last good list stays.
"""

from __future__ import annotations

import re

from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..phone_numbers import NOBODY, PERMISSION
from ..text import plural
from ..values import trimmed, trimmed_or_none
from .base import Collector, RunContext, register
from .batch_reads import READ, UNLICENSED, WAITING
from .connection import awaiting, granted

PATH = "/admin/teams/telephoneNumberManagement/numberAssignments"
PAGE = 1000  # Microsoft's most; without $top it gives 500
MAX_PAGES = 100
REFUSED = "refused"  # the permission is approved, and Microsoft still said no


def _has_address(n: dict) -> bool | None:
    """Whether the number has an emergency address, by either ID Microsoft gives for one. Not the address, and None
    when the answer says nothing of it. An ID of nothing but noughts is Microsoft's way of saying there's none."""
    if not {"locationId", "civicAddressId"} & n.keys():
        return None
    return any(re.search(r"[1-9a-f]", trimmed(n.get(k)).lower()) for k in ("locationId", "civicAddressId"))


def phone_number(n: dict) -> dict:
    return {
        "number": trimmed_or_none(n.get("telephoneNumber")),
        "type": trimmed_or_none(n.get("numberType")),
        "use": trimmed_or_none(n.get("assignmentStatus")),
        "target": trimmed_or_none(n.get("assignmentTargetId")),
        "line": trimmed_or_none(n.get("assignmentCategory")),
        "state": trimmed_or_none(n.get("activationState")),
        "country": trimmed_or_none(n.get("isoCountryCode")),
        "city": trimmed_or_none(n.get("city")),
        "moving": trimmed_or_none(n.get("portInStatus")),
        "can": sorted(c for c in n.get("capabilities") or [] if isinstance(c, str)) if "capabilities" in n else None,
        "emergencyAddress": _has_address(n),
    }


@register
class PhoneNumbers(Collector):
    key = "phone_numbers"
    title = "Teams phone numbers"
    description = "Every Teams phone number, how it's provided and what it's assigned to."
    permissions = (PERMISSION,)

    def collect(self, ctx: RunContext) -> None:
        if awaiting(ctx, PERMISSION):
            ctx.log(f"Waiting for the client to approve {PERMISSION}; phone numbers are skipped")
            self._status(ctx, WAITING)
            return
        try:
            found, cut = self._list(ctx)
        except LicenseRequired as exc:
            ctx.log(f"The tenant has no Teams Phone: {exc.message}")
            self._status(ctx, UNLICENSED)
            return
        except PermissionMissing as exc:
            if granted(ctx, PERMISSION):
                ctx.warn(f"Microsoft refused the phone numbers although {PERMISSION} is approved: {exc.message}")
                self._status(ctx, REFUSED)
            else:
                ctx.log(f"Phone numbers skipped: {PERMISSION} isn't approved yet ({exc.message})")
                self._status(ctx, WAITING)
            return
        except GraphError as exc:
            if exc.status != 404:
                raise
            ctx.log(f"The tenant has no Teams phone system: {exc.message}")
            self._status(ctx, UNLICENSED)
            return
        if cut:
            ctx.truncated = True
            ctx.warn("Microsoft's list of phone numbers was cut short, so some are missing")
        rows = [(key, phone_number(n)) for key, n in found.items()]
        ctx.objects("phone_number", rows)
        if not cut:  # a count that's too low would show as numbers given up
            ctx.metric("phone_numbers.count", len(rows))
            ctx.metric("phone_numbers.unassigned", sum(1 for _, n in rows if n["use"] == NOBODY))
        ctx.log(plural(len(rows), "phone number"))
        self._status(ctx, READ, cut=cut)

    @staticmethod
    def _list(ctx: RunContext) -> tuple[dict[str, dict], bool]:
        """Every number by its ID, and whether the list was cut. Microsoft documents ``$top`` and ``$skip`` and no
        next link, so pages are asked for until one is empty. If it does give next links, those are followed instead."""
        found: dict[str, dict] = {}
        url, params = PATH, {"$top": PAGE}
        read = 0
        for _ in range(MAX_PAGES):
            data = ctx.graph.get(url, params=params)
            rows = data.get("value") if isinstance(data, dict) else None
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise GraphError(200, "UnexpectedAnswer", "Microsoft's answer wasn't a list of phone numbers")
            before = len(found)
            for r in rows:
                key = trimmed_or_none(r.get("id")) or trimmed_or_none(r.get("telephoneNumber"))
                if key is None:
                    raise GraphError(200, "UnexpectedAnswer", "Microsoft listed a phone number without saying which")
                found.setdefault(key, r)
            read += len(rows)
            if link := trimmed_or_none(data.get("@odata.nextLink")):
                url, params = link, None
            elif not rows or params is None:  # the last page, or the end of the links
                return found, False
            elif len(found) == before:  # the same page again: $skip was ignored
                return found, True
            else:
                url, params = PATH, {"$top": PAGE, "$skip": read}
        return found, True

    @staticmethod
    def _status(ctx: RunContext, state: str, **extra) -> None:
        ctx.objects("phone_numbers_status", [("status", {"state": state, **extra})])
