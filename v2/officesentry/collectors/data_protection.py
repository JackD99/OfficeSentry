"""Data protection: the data loss, labelling and retention rules set up in Microsoft Purview.

Asks Security & Compliance PowerShell's ``Get-`` commands (``ctx.purview``), each on its own, so one that fails
leaves the others readable and is shown as not read, never as none. It reads the rules, not the data they protect:
no file, message or match is asked for, and Microsoft doesn't offer an app like ours a count of labelled files.

What each answer looks like is in ``officesentry/data_protection.py``, the only place that knows Microsoft's field
names. A real tenant with Business Premium answered every command but the automatic labelling one, which it refused
on its own (December 2026): that's ``NOT_OFFERED``, said in the report without a warning every night.
"""

from __future__ import annotations

from .. import data_protection as dp
from ..exchange import ExchangeAccessDenied, ExchangeError
from ..purview import PERMISSION
from .base import Collector, RunContext, register
from .connection import awaiting

# Each part: (what it's called in the status, the command, its parameters, the kind stored, how to read a row, and
# what it is in words).
PARTS = (
    ("dlp_policies", "Get-DlpCompliancePolicy", {}, "dlp_policy", dp.dlp_policy, "data loss policies"),
    ("dlp_rules", "Get-DlpComplianceRule", {}, "dlp_rule", dp.dlp_rule, "data loss rules"),
    ("labels", "Get-Label", {}, "sensitivity_label", dp.label, "sensitivity labels"),
    ("label_policies", "Get-LabelPolicy", {}, "label_policy", dp.label_policy, "label policies"),
    (
        "auto_labels",
        "Get-AutoSensitivityLabelPolicy",
        {},
        "auto_label_policy",
        dp.auto_label_policy,
        "automatic labelling policies",
    ),
    (
        "retention_policies",
        "Get-RetentionCompliancePolicy",
        {"DistributionDetail": True},  # without it Microsoft's locations are wrong
        "retention_policy",
        dp.retention_policy,
        "retention policies",
    ),
    ("retention_rules", "Get-RetentionComplianceRule", {}, "retention_rule", dp.retention_rule, "retention rules"),
    ("retention_labels", "Get-ComplianceTag", {}, "retention_label", dp.retention_label, "retention labels"),
    ("alert_rules", "Get-ProtectionAlert", {}, "alert_rule", dp.alert_rule, "alert rules"),
)


def _rows(found: list, read) -> list[tuple[str, dict]]:
    """Each answer's stored row, keyed by its ID (or its name and place in the list, so none replaces another)."""
    out: dict[str, dict] = {}
    for n, raw in enumerate(found):
        if not isinstance(raw, dict):
            continue
        row = read(raw)
        key = dp._guid(raw) or row["name"].lower()
        out[key if key not in out else f"{key}#{n}"] = row
    return sorted(out.items())


@register
class DataProtection(Collector):
    key = dp.COLLECTOR
    title = "Data protection rules"
    description = (
        "The data loss, sensitivity label and retention rules set up in Microsoft Purview: what they cover, and "
        "whether they're on. Never the files or messages themselves (needs Global Reader)."
    )
    permissions = (PERMISSION,)

    def collect(self, ctx: RunContext) -> None:
        if awaiting(ctx, PERMISSION):
            ctx.log(f"Waiting for the client to approve {PERMISSION}; data protection rules skipped")
            ctx.objects("data_protection_status", [("status", {"state": dp.WAITING, "parts": {}})])
            return
        parts, reasons, stored = {}, {}, {}
        for part, command, params, kind, read, words in PARTS:
            try:
                stored[kind] = _rows(ctx.purview.invoke(command, dict(params)), read)
                parts[part] = dp.READ
            except ExchangeError as exc:
                parts[part] = dp.DENIED if isinstance(exc, ExchangeAccessDenied) else dp.FAILED
                reasons[part] = exc.message[:300]
                ctx.log(f"Couldn't read {words} ({command}): {exc.message}")
        if dp.READ in parts.values():
            parts = {part: dp.NOT_OFFERED if state == dp.DENIED else state for part, state in parts.items()}
        unread = [words for part, *_, words in PARTS if parts[part] not in (dp.READ, dp.NOT_OFFERED)]
        if dp.READ not in parts.values():
            state = dp.DENIED if set(parts.values()) == {dp.DENIED} else dp.FAILED
            ctx.warn(f"Microsoft Purview couldn't be read: {next(iter(reasons.values()))}")
        else:
            state = dp.READ
            if unread:
                ctx.warn(f"Couldn't read {', '.join(unread)} from Microsoft Purview")
        ctx.objects("data_protection_status", [("status", {"state": state, "parts": parts, "reasons": reasons})])
        if state != dp.READ:
            return
        for kind, rows in stored.items():
            ctx.objects(kind, rows)
        self._metrics(ctx, stored)

    @staticmethod
    def _metrics(ctx: RunContext, stored: dict[str, list]) -> None:
        """Counts for the trends, only of what was read."""
        if "dlp_policy" in stored:
            states = [row["state"] for _, row in stored["dlp_policy"]]
            ctx.metric("data_protection.dlp_on", states.count(dp.ON))
            ctx.metric("data_protection.dlp_testing", states.count(dp.TESTING))
        if "sensitivity_label" in stored:
            ctx.metric("data_protection.labels", sum(row["on"] for _, row in stored["sensitivity_label"]))
        if "retention_policy" in stored:
            ctx.metric("data_protection.retention_on", sum(r["state"] == dp.ON for _, r in stored["retention_policy"]))
