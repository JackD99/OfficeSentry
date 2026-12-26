"""Automatic replies (out of office) set on each mailbox, read through Graph (MailboxSettings.Read).

Graph rather than Exchange's Get-MailboxAutoReplyConfiguration, like inbox rules: it's the same
setting, the permission is already granted and it works before a tenant assigns Global Reader.
One call per mailbox, in the rotating window other per-mailbox reads use.

Only mailboxes with a reply turned on or scheduled are stored, with the first few hundred
characters of each message as plain text, enough to see what it tells people.

The same answer gives each mailbox's time zone and language (``mailbox_region``). The rest of it, such as the hours
somebody works, isn't kept.
"""

from __future__ import annotations

from .. import store
from ..graph import GraphError, PermissionMissing
from ..text import plain_text, plural
from . import mailbox_window
from .base import Collector, RunContext, register
from .mail_rules import _targets

PREVIEW = 300  # characters of each reply kept


def _when(value) -> dict:
    value = value if isinstance(value, dict) else {}
    return {"dateTime": value.get("dateTime"), "timeZone": value.get("timeZone")}


def _region(target: dict, settings: dict) -> dict:
    language = settings.get("language")
    language = language if isinstance(language, dict) else {}
    return {
        "mailboxId": target["id"],
        "mailbox": target["upn"],
        "timeZone": settings.get("timeZone") if isinstance(settings.get("timeZone"), str) else None,
        "language": language.get("displayName") or language.get("locale") or None,
        "locale": language.get("locale") or None,
    }


@register
class AutoReplies(Collector):
    key = "auto_replies"
    title = "Automatic replies"
    description = "Which mailboxes have an out-of-office reply on or scheduled, and who it goes to."
    permissions = ("MailboxSettings.Read",)
    needs = ("exchange",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("exchange") is False:
            ctx.log("Tenant has no Exchange Online licence; nothing to collect")
            ctx.objects("auto_reply", [])
            return
        window = mailbox_window.plan(ctx, self.key, "auto_reply", _targets(ctx), lambda t: t["id"], "automatic replies")
        targets = window.mailboxes
        rows, regions, failed, denied = [], [], 0, 0
        unread: set[str] = set()
        for t in targets:
            try:
                settings = ctx.graph.get(f"/users/{t['id']}/mailboxSettings")
            except PermissionMissing:
                denied += 1
                unread.add(t["id"])
                continue
            except GraphError:  # e.g. no mailbox yet, or mailbox on-premises
                failed += 1
                unread.add(t["id"])
                continue
            regions.append((t["id"], _region(t, settings)))
            s = settings.get("automaticRepliesSetting")
            s = s if isinstance(s, dict) else {}
            status = s.get("status") if isinstance(s.get("status"), str) else None
            if status in (None, "disabled"):
                continue
            rows.append(
                (
                    t["id"],
                    {
                        "mailboxId": t["id"],
                        "mailbox": t["upn"],
                        "mailboxType": t["type"],
                        "status": status,
                        "externalAudience": s.get("externalAudience"),
                        "start": _when(s.get("scheduledStartDateTime")),
                        "end": _when(s.get("scheduledEndDateTime")),
                        "internalText": plain_text(s.get("internalReplyMessage"), PREVIEW),
                        "externalText": plain_text(s.get("externalReplyMessage"), PREVIEW),
                    },
                )
            )
        if targets and denied == len(targets):
            raise PermissionMissing(
                403,
                "Authorization_RequestDenied",
                "Reading automatic replies was refused for every mailbox; check "
                "MailboxSettings.Read consent and any Exchange application access policy",
            )
        if denied or failed:
            kept = window.keep_unread(ctx, unread)
            ctx.warn(
                f"Could not read automatic replies for {denied + failed} of {plural(len(targets), 'mailbox')}"
                + mailbox_window.kept_note(kept)
            )
        rows += window.carried
        ctx.objects("auto_reply", rows)
        ctx.objects("mailbox_region", regions + self._regions_before(ctx, window.checked_at.keys() - dict(regions)))
        window.save(ctx)
        ctx.metric("mail.auto_replies", len(rows))
        ctx.metric("mail.auto_reply_mailboxes_checked", len(targets) - denied - failed + window.carried_mailboxes)

    def _regions_before(self, ctx: RunContext, mailboxes: set[str]) -> list[tuple[str, dict]]:
        """The last run's time zones and languages for ``mailboxes``, which weren't read this time."""
        previous = store.latest_run(ctx.conn, ctx.tenant["id"], self.key) if mailboxes else None
        return [
            (r["_id"], {k: v for k, v in r.items() if k not in ("_id", "_kind")})
            for r in (store.run_objects(ctx.conn, previous["id"], "mailbox_region") if previous else [])
            if r["_id"] in mailboxes
        ]
