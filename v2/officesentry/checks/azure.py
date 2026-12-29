"""Checks on a client's Azure: whether every server is backed up, and what strangers on the internet can reach. Only
for clients Azure is switched on for. What a server, a backup or an address means is worked out in ``azure_view``, as
the Azure reports have it.

A finding's ID starts with its subscription's, so those in one that couldn't be read this time stay as they are."""

from __future__ import annotations

from datetime import datetime

from .. import azure, azure_view
from .. import azure_facts as facts
from ..azure_view import ESTATE, NOT_KNOWN, SECURITY, Estate, text
from ..snapshot import TenantSnapshot
from ..text import counted, listed, plural, verb
from .base import Finding, _all_are, _nothing, _nothing_in_part, _open_now, _too_old, _unavailable, rule

BACKUP_SAID = {
    azure_view.NONE: "Azure Backup isn't backing it up. A backup made with another product can't be seen here, so "
    "check for one first",
    azure_view.STOPPED: "Its backups were stopped",
    azure_view.OLD: "Nothing newer than {last} to restore",
    azure_view.BACKUP_FAILED: "Its last backup failed",
    azure_view.INSIDE_ONLY: "Only its databases are backed up, not the server itself",
    azure_view.FIRST_DUE: "Backup is on, but the first one hasn't run yet",
}
REACH_SAID = {
    azure_view.ANYTHING: "Every port is open to anyone on the internet",
    azure_view.CONTROL: "Remote control is open to anyone on the internet",
    azure_view.DATABASE: "A database is open to anyone on the internet",
}


def _estate(snap: TenantSnapshot, now: datetime, collector: str) -> tuple[Estate | None, tuple | None]:
    """The client's Azure as last read, or why the check can't run."""
    if not azure.shown(snap.conn, snap.tenant):
        return None, _nothing("Azure isn't switched on for this client")
    estate = Estate(snap, collector)
    if estate.status is None:
        return None, _unavailable("Azure hasn't been read yet")
    if old := _too_old(snap, now, collector):
        return None, _unavailable(old)
    return estate, None


def _id(thing: dict) -> str:
    return f"{text(thing.get('subscription'))}|{text(thing.get('_id'))}"


def _unread(estate: Estate, *parts: str) -> list[str]:
    """The subscriptions where any of ``parts`` couldn't be read, or all of them when there was too much to read."""
    if estate.cut(*parts):
        return list(estate.subs)
    return [sid for sid in estate.subs if not estate.knows_in(sid, *parts)]


def _no_longer_listed(snap: TenantSnapshot, key: str, estate: Estate) -> list[str]:
    """The subscriptions with open findings that Azure doesn't list any more. It answers the same for one that was
    deleted and one Office Sentry's role was taken away from, so nothing in them is called fixed. Switching Azure off
    and on again for the client clears what was found in one that's gone."""
    return sorted({found.split("|", 1)[0] for found in _open_now(snap, key)} - set(estate.subs))


def _backups_read_in_full(snap: TenantSnapshot) -> bool:
    estate = Estate(snap, ESTATE)
    return not _unread(estate, facts.SERVERS, facts.VAULTS, facts.BACKUPS)


@rule(
    "azure_server_backup",
    "Every Azure server is backed up",
    "Azure servers aren't backed up properly",
    "Azure",
    "Turn on Azure Backup for each server that has none (Azure portal > the server > Backup), and find out why the "
    "others stopped or failed (Recovery Services vault > Backup jobs). If another product backs a server up, check "
    "there that it works, and it can be recorded here as agreed.",
    revised="2.14",
    settled=_backups_read_in_full,
    lapses=True,
    starts_quiet=True,
)
def azure_server_backup(snap: TenantSnapshot, now: datetime):
    estate, why = _estate(snap, now, ESTATE)
    if estate is None:
        return why
    if not estate.some(facts.SERVERS):
        return _unavailable("Azure servers couldn't be read")
    read = snap.read_at(ESTATE, now)
    # With part of the list of backups missing, a server that seems to have none may well have one.
    part_only = estate.cut(facts.VAULTS, facts.BACKUPS)
    findings, fine, unknown = [], 0, []
    for found in azure_view.server_backups(estate, read):
        state = found.state
        if state == azure_view.POOL:
            continue  # Azure makes and removes these by itself
        if state == NOT_KNOWN or (part_only and state in (azure_view.NONE, azure_view.INSIDE_ONLY)):
            unknown.append(_id(found.server))
        elif state in BACKUP_SAID:
            detail = BACKUP_SAID[state].format(last=azure_view.last_backup(found.best) or "a week")
            name = text(found.server.get("name")) or "Unnamed server"
            findings.append(Finding(azure_view.BACKUP_FLAGS[state], name, detail, _id(found.server)))
        else:
            fine += 1
    missing = [*_unread(estate, facts.SERVERS), *_no_longer_listed(snap, "azure_server_backup", estate)]
    keep, whole = [*missing, *unknown], len(findings) + fine + len(unknown)
    unsure = _unsure(len(unknown), "server", missing)
    if findings:
        n = len(findings)
        summary = f"{n} of {counted(whole, 'Azure server')} not backed up properly{unsure}"
        return ("fail", summary, findings, None, keep)
    if keep:
        return _nothing_in_part(f"No Azure server read is without a backup{unsure}", keep, [])
    if not whole:
        return ("pass", "There are no servers in this client's Azure", [])
    return ("pass", _all_are(whole, "Azure server") + " backed up", [])


def _unsure(unknown: int, noun: str, missing: list[str], many: str | None = None) -> str:
    said = [f"{counted(unknown, noun, many)} couldn't be checked"] if unknown else []
    if missing:
        n = len(missing)
        said.append(f"{plural(n, 'subscription')} {verb(n, 'wasn', 'weren')}'t read in full")
    return f"; {listed(said)}" if said else ""


def _addresses_read_in_full(snap: TenantSnapshot) -> bool:
    estate = Estate(snap, SECURITY)
    return not _unread(estate, facts.ADDRESSES, facts.CONNECTIONS, facts.RULES)


@rule(
    "azure_open_to_internet",
    "No Azure server has remote control or a database open to the internet",
    "Azure servers have remote control or a database open to the internet",
    "Azure",
    "Close the port in the network security group named in Azure security and access (Azure portal > Network security "
    "groups > Inbound security rules). Reach the server through Azure Bastion or a VPN instead, or limit the rule to "
    "the addresses that need it.",
    revised="2.14",
    settled=_addresses_read_in_full,
    lapses=True,
    starts_quiet=True,
)
def azure_open_to_internet(snap: TenantSnapshot, now: datetime):
    """What the network's rules let through, as the Azure security report has it. Whether something answers isn't
    known, nor what a load balancer or firewall passes on."""
    estate, why = _estate(snap, now, SECURITY)
    if estate is None:
        return why
    if not estate.some(facts.ADDRESSES):
        return _unavailable("Public addresses in Azure couldn't be read")
    rules_cut = estate.cut(facts.CONNECTIONS, facts.RULES)  # an unseen rule may close what looks open, or open it
    findings, unknown, behind, whole = [], [], 0, 0
    for address in estate.objects("azure_address"):
        found = azure_view.reached(address)
        whole += 1
        guarded = found.state not in (azure_view.BEHIND, azure_view.UNUSED)
        if found.state == NOT_KNOWN or (rules_cut and guarded):
            unknown.append(_id(address))
        elif found.state in azure_view.RISKY:
            at = text(address.get("address"))
            ports = "" if found.state == azure_view.ANYTHING else f". Open ports: {found.ports}"
            detail = f"{REACH_SAID[found.state]}{f' at {at}' if at else ''}{ports}"
            name = text(address.get("onName")) or text(address.get("name")) or "Unnamed server"
            findings.append(Finding("high", name, detail, _id(address)))
        behind += found.state == azure_view.BEHIND
    missing = [*_unread(estate, facts.ADDRESSES), *_no_longer_listed(snap, "azure_open_to_internet", estate)]
    keep = [*missing, *unknown]
    unsure = _unsure(len(unknown), "public address", missing, "public addresses")
    if findings:
        n, all_ = len(findings), counted(whole, "public address", "public addresses")
        return (
            "fail",
            f"{n} of {all_} {verb(n, 'has', 'have')} remote control or a database open to anyone{unsure}",
            findings,
            None,
            keep,
        )
    if keep:
        return _nothing_in_part(f"Nothing open to the internet in what could be read{unsure}", keep, [])
    if not whole:
        return ("pass", "Nothing in Azure has a public address of its own", [])
    summary = f"Nothing dangerous is open on {counted(whole, 'public address', 'public addresses')}"
    if behind:
        summary += (
            f"; what {counted(behind, 'gateway or load balancer', 'gateways or load balancers')} pass on isn't seen"
        )
    return ("pass", summary, [])
