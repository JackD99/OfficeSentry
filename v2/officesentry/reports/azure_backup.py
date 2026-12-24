"""Azure backup and updates: every server in Azure, whether Azure Backup is really backing it up, and whether updates
are waiting on it.

Reads ``collectors/azure_estate.py``, only for clients Azure is switched on for. Two things it can't see are said
wherever they matter: a backup made with another product, and updates on a server that never checked for any. Neither
is shown as good news, and a missing answer is never shown as a missing backup."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from .. import azure
from .. import azure_facts as facts
from ..devices import parse_ts
from ..snapshot import TenantSnapshot
from ..text import counted, verb
from .azure_common import ESTATE, NOT_KNOWN, Estate, count, kind_name, listed, name_of, number, ready, text
from .data_reports import Chart, DataReport, Rows, Section, Tile, metric_trend
from .registry import report

TITLE = "Azure backup and updates"
SUMMARY = "In short"
SERVERS = "Every server"
KEPT = "Everything backed up"
VAULTS = "Where backups are kept"

BACKED_UP, FAILED, OLD, STOPPED, FIRST_DUE = (
    "Backed up",
    "Last backup failed",
    "No recent backup",
    "Backups stopped",
    "First backup due",
)
NONE, INSIDE_ONLY, POOL = "No Azure Backup", "Only its databases", "In a scale set"
BAD_BACKUP = (NONE, STOPPED, OLD, FAILED, INSIDE_ONLY)
BACKUP_FLAGS = {NONE: "high", STOPPED: "high", OLD: "high", FAILED: "medium", INSIDE_ONLY: "medium", FIRST_DUE: "low"}
OLD_DAYS = 8  # a weekly backup is the least often Azure's own schedules make one

UP_TO_DATE, SECURITY, RESTART, OTHER = (
    "Up to date",
    "Security updates waiting",
    "Restart needed",
    "Other updates waiting",
)
NEVER, LONG_AGO = "Never checked", "Not checked lately"
UNCHECKED = (NEVER, LONG_AGO, NOT_KNOWN)
UPDATE_FLAGS = {SECURITY: "high", RESTART: "medium", OTHER: "low", NEVER: "medium", LONG_AGO: "low"}
CHECKED_DAYS = 14
WHO_UPDATES = {
    "automaticbyplatform": "Azure",
    "automaticbyos": "Windows by itself",
    "manual": "Nobody: by hand",
    "imagedefault": "The system's own settings",
}
POWER = {"running": "Running", "deallocated": "Off", "stopped": "Off, still charged for", "starting": "Starting"}
HOW_LAST = {
    "completed": "Worked",
    "completedwithwarnings": "Worked, with warnings",
    "failed": "Failed",
    "inprogress": "Running now",
    "ireplicationinprogress": "Running now",
    "cancelled": "Cancelled",
}
WHAT = {
    "vm": "Server",
    "sqldatabase": "SQL database in a server",
    "saphanadatabase": "SAP HANA database in a server",
    "azurefileshare": "File share",
    "filefolder": "Files on a computer",
}


@report(
    "azure-backup",
    TITLE,
    "Every server in Azure: whether it's backed up, when the last backup worked, whether updates are waiting, and how "
    "safe the backups are.",
    (ESTATE,),
    group="devices",
    order=60,
    keywords="azure virtual machine vm server servers backup backups recovery services vault restore point patch "
    "patches patching updates missing reboot restart soft delete immutable ransomware",
    uses=("insurance",),
    shown=azure.shown,
    comes_from="Azure",
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    estate = ready(snap, out, ESTATE, TITLE)
    if estate is None:
        return
    vaults = {text(v.get("_id")): v for v in estate.objects("azure_vault")}
    read = snap.read_at(ESTATE, now)  # a backup or a check for updates may well have run since
    servers = _servers(estate, vaults, read)
    kept = _kept(estate, vaults, read)
    places = _vaults(estate, vaults)
    _tiles(snap, now, out, estate, servers, places)
    out.sections = [_summary(estate, servers, places), servers, kept, places]
    out.notes += estate.unread(facts.SERVERS, facts.UPDATES, facts.VAULTS, facts.BACKUPS)
    out.footnote = (
        "Read once a night from Azure. Only Azure's own backups are here: a server backed up with another product "
        "shows as having none, so check before you act. A backup that worked is no proof that it restores: test that "
        f"now and then. Updates are what each server found when it last checked, and one that hasn't for "
        f"{CHECKED_DAYS} days is said so. The servers in a scale set are copies that Azure makes and removes, so "
        "they aren't expected to be backed up."
    )


# -- Backups ----------------------------------------------------------------------------------------


def _backup(item: dict, read: datetime) -> str:
    """How one thing's backup stands."""
    state, last = text(item.get("state")).lower(), text(item.get("last")).lower()
    point = parse_ts(item.get("point")) or parse_ts(item.get("lastAt") if last.startswith("completed") else None)
    if state in ("protectionstopped", "protectionpaused", "backupssuspended", "backupschedulessuspended"):
        return STOPPED
    if state in ("irpending", "configuringprotection") or (not point and not last and state == "protected"):
        return FIRST_DUE
    if point and (read - point).days >= OLD_DAYS:
        return OLD
    if last == "failed" or state in ("protectionerror", "configuringprotectionfailed"):
        return FAILED
    if text(item.get("health")).lower() in ("actionrequired", "unhealthy"):
        return FAILED
    return BACKED_UP if state in ("protected", "protectionconfigured") else NOT_KNOWN


ORDER = (BACKED_UP, FAILED, FIRST_DUE, OLD, STOPPED, NOT_KNOWN)


def _best(items: list[dict], read: datetime) -> dict:
    """The backup that counts when a server is in more than one vault: the one in the best state."""
    return min(items, key=lambda i: ORDER.index(_backup(i, read)))


def _last(item: dict | None) -> str:
    """The last time there was something to restore."""
    found = item and (parse_ts(item.get("point")) or parse_ts(item.get("lastAt")))
    return found.date().isoformat() if found else ""


# -- Updates ----------------------------------------------------------------------------------------


def _updates(server: dict, read: datetime) -> str:
    """What the server's last check for updates says."""
    if not server.get("looked"):
        return NOT_KNOWN
    checked, status = parse_ts(server.get("checked")), text(server.get("checkStatus")).lower()
    security, other = number(server.get("missingSecurity")), number(server.get("missingOther"))
    if checked is None or status not in ("succeeded", "completedwithwarnings") or security is None:
        return NEVER
    if security > 0:
        return SECURITY  # however old the check: they don't go away by themselves
    if server.get("restart") is True:
        return RESTART
    if (read - checked).days >= CHECKED_DAYS:
        return LONG_AGO
    return OTHER if other else UP_TO_DATE


# -- The tables -------------------------------------------------------------------------------------


def _servers(estate: Estate, vaults: dict[str, dict], read: datetime) -> Section:
    table = Section(
        SERVERS,
        [
            "Server",
            "Backup",
            "Last backup",
            "Updates",
            "Security updates",
            "Other updates",
            "Last checked",
            "Power",
            "Subscription",
            "Group",
            "System",
            "Who updates it",
            "Kept in",
        ],
        intro="The ones that need something first.",
        empty="There are no servers in these subscriptions."
        if estate.known(facts.SERVERS)
        else "Servers couldn't be read.",
        optional=("Group", "System", "Who updates it", "Kept in", "Other updates"),
        optional_across=("Last checked", "Power"),
        filter_columns=("Backup", "Updates", "Power", "Subscription"),
        drifts=("Last backup", "Last checked", "Security updates", "Other updates", "Power"),
        chart=Chart("Backup", title="Servers by backup"),
    )
    mine: dict[str, list[dict]] = defaultdict(list)
    for item in estate.objects("azure_backup"):
        if not item.get("deleting") and text(item.get("source")):
            mine[text(item["source"])].append(item)
    ranks = {"high": 0, "medium": 1, "low": 2}
    rows = []
    for s in estate.objects("azure_server"):
        found = mine.get(text(s.get("_id")), [])
        whole = [i for i in found if text(i.get("what")).lower() == "vm"]
        best = _best(whole, read) if whole else None
        if best:
            backup = _backup(best, read)
        elif s.get("scaleSet"):
            backup = POOL
        elif not estate.knows_in(s.get("subscription"), facts.VAULTS, facts.BACKUPS):
            backup = NOT_KNOWN
        else:
            backup = INSIDE_ONLY if found else NONE
        updates = _updates(s, read)
        checked = parse_ts(s.get("checked"))
        told = updates not in (NOT_KNOWN, NEVER)
        power = text(s.get("power"))
        flags = [f for f in (BACKUP_FLAGS.get(backup), UPDATE_FLAGS.get(updates)) if f]
        flag = min(flags, key=ranks.get) if flags else None
        name = text(s.get("name"))
        rows.append(
            (
                (ranks.get(flag, 3), name.lower()),
                [
                    name,
                    backup,
                    _last(best) or ("Never" if backup in (NONE, INSIDE_ONLY, FIRST_DUE) else ""),
                    updates,
                    count(s.get("missingSecurity")) if told else NOT_KNOWN,
                    count(s.get("missingOther")) if told else NOT_KNOWN,
                    checked.date().isoformat() if checked else NOT_KNOWN if updates == NOT_KNOWN else "Never",
                    POWER.get(power.lower(), power.capitalize()) or NOT_KNOWN,
                    estate.sub(s.get("subscription")),
                    text(s.get("group")),
                    text(s.get("systemName")) or text(s.get("system")),
                    WHO_UPDATES.get(text(s.get("patchMode")).lower(), NOT_KNOWN),
                    text(vaults.get(text((best or {}).get("vault")), {}).get("name")),
                ],
                flag,
            )
        )
    for _, row, flag in sorted(rows, key=lambda r: r[0]):
        table.add(row, flag)
    return table


def _kept(estate: Estate, vaults: dict[str, dict], read: datetime) -> Section:
    table = Section(
        KEPT,
        ["Name", "What it is", "State", "Last backup", "How it went", "Kept in", "Schedule", "Belongs to"],
        intro="Servers, databases, disks and file shares that Azure backs up, with the ones to look at first.",
        empty="Azure Backup isn't backing anything up here."
        if estate.known(facts.VAULTS, facts.BACKUPS)
        else "What's backed up couldn't be read.",
        optional=("Schedule", "Belongs to"),
        filter_columns=("What it is", "State", "Kept in"),
        drifts=("Last backup", "How it went"),
        about=("Name", "What it is"),
    )
    ranks = {"high": 0, "medium": 1, "low": 2}
    rows = []
    for item in estate.objects("azure_backup"):
        what, last = text(item.get("what")), text(item.get("last"))
        vault = vaults.get(text(item.get("vault")), {})
        state = "Being deleted" if item.get("deleting") else _backup(item, read)
        flag = BACKUP_FLAGS.get(state)
        # The newer kind of vault says whether something is protected, not when it was last backed up.
        when = _last(item) or ("Never" if state == FIRST_DUE else NOT_KNOWN)
        rows.append(
            (
                (ranks.get(flag, 3), text(item.get("name")).lower()),
                [
                    text(item.get("name")),
                    WHAT.get(what.lower()) or kind_name(what),
                    state,
                    when,
                    HOW_LAST.get(last.lower(), last) or NOT_KNOWN,
                    text(vault.get("name")),
                    text(item.get("policy")),
                    name_of(text(item.get("source"))),
                ],
                flag,
            )
        )
    for _, row, flag in sorted(rows, key=lambda r: r[0]):
        table.add(row, flag)
    return table


def _vaults(estate: Estate, vaults: dict[str, dict]) -> Section:
    table = Section(
        VAULTS,
        ["Vault", "Items", "Deleted backups are kept", "Locked against changes", "Subscription", "Where"],
        intro="An attacker who gets in deletes the backups first. Keeping deleted backups for a while, and locking "
        "them against changes, is what stops that working.",
        empty="There's nowhere for backups to be kept here."
        if estate.known(facts.VAULTS)
        else "Backup vaults couldn't be read.",
        drifts=("Items",),
    )
    for v in sorted(vaults.values(), key=lambda v: (v.get("softDelete") is not False, text(v.get("name")).lower())):
        soft, days = v.get("softDelete"), count(v.get("softDeleteDays"))
        keeps = NOT_KNOWN if soft is None else "No"
        if soft:
            keeps = (f"{days} days" if days else "Yes") + (", for good" if v.get("softDeleteFixed") else "")
        locked = {"locked": "Yes, for good", "unlocked": "Yes, but it can be undone", "disabled": "No"}
        table.add(
            [
                text(v.get("name")),
                count(v.get("items"))
                if estate.knows_in(v.get("subscription"), facts.BACKUPS)
                else count(v.get("items")) or NOT_KNOWN,
                keeps,
                locked.get(text(v.get("immutable")).lower(), NOT_KNOWN),
                estate.sub(v.get("subscription")),
                text(v.get("location")),
            ],
            "high" if soft is False and count(v.get("items")) else "low" if soft is False else None,
        )
    return table


# -- The answer first -------------------------------------------------------------------------------


def _column(table: Section, name: str) -> list:
    i = table.columns.index(name)
    return [row[i] for row in table.rows]


def _tiles(snap, now, out: DataReport, estate: Estate, servers: Section, places: Section) -> None:
    backups, updates = _column(servers, "Backup"), _column(servers, "Updates")
    n, whole = len(servers.rows), estate.known(facts.SERVERS)
    if not n:
        said = 0 if whole else NOT_KNOWN
        out.tiles = [
            Tile("Servers", said, "None in Azure" if whole else "They couldn't be read", None, Rows(SERVERS)),
        ]
    else:
        bad, unknown = sum(b in BAD_BACKUP for b in backups), backups.count(NOT_KNOWN)
        waiting, unchecked = updates.count(SECURITY), sum(u in UNCHECKED for u in updates)
        restarts = updates.count(RESTART)  # installed, but the old version runs until then
        of = f"Of {counted(n, 'server')}"
        out.tiles = [
            Tile(
                "Servers without a good backup",
                bad if bad or not unknown else NOT_KNOWN,
                of + (f", {unknown:,} not known" if unknown else ""),
                "bad" if bad else "warn" if unknown else "ok",
                Rows(SERVERS, {"Backup": list(BAD_BACKUP)}) if bad else Rows(SERVERS),
            ),
            Tile(
                "Missing security updates",
                waiting if waiting or unchecked < n else NOT_KNOWN,
                f"{unchecked:,} more not checked"
                if unchecked
                else f"{restarts:,} more {verb(restarts, 'needs', 'need')} a restart"
                if restarts
                else of,
                "bad" if waiting else "warn" if unchecked or restarts else "ok",
                Rows(SERVERS, {"Updates": SECURITY}) if waiting else Rows(SERVERS),
            ),
            Tile("Servers", n, "In Azure", None, Rows(SERVERS), metric_trend(snap, "azure.servers", now)),
        ]
    if places.rows:
        keeps = _column(places, "Deleted backups are kept")
        off = keeps.count("No")
        out.tiles.append(
            Tile(
                "Vaults that keep nothing deleted",
                off if off or NOT_KNOWN not in keeps else NOT_KNOWN,
                f"Of {counted(len(places.rows), 'vault')}",
                "bad" if off else None if NOT_KNOWN in keeps else "ok",
                Rows(VAULTS, {"Deleted backups are kept": "No"}) if off else Rows(VAULTS),
            )
        )


def _named(servers: Section, column: str, *states: str) -> list[str]:
    i = servers.columns.index(column)
    return [str(row[0]) for row in servers.rows if row[i] in states]


def _summary(estate: Estate, servers: Section, places: Section) -> Section:
    section = Section(SUMMARY, ["Question", "Answer", "What to do"], compare=False)
    n = len(servers.rows)
    if not n:
        answer = (
            "There are no servers in Azure." if estate.known(facts.SERVERS) else "Not known: they couldn't be read."
        )
        section.add(["Is every server backed up?", answer, ""])
    else:
        section.add(["Is every server backed up?", *_backed_up(servers, n)])
        section.add(["Are they up to date?", *_up_to_date(servers, n)])
    if places.rows:
        off = [str(row[0]) for row in places.rows if row[2] == "No"]
        unknown = [str(row[0]) for row in places.rows if row[2] == NOT_KNOWN]
        if off:
            answer = f"Yes: {listed(off)} {verb(len(off), 'keeps', 'keep')} nothing once it's deleted."
            to_do = "Turn on soft delete in each vault's properties."
        elif unknown:
            answer = f"Not known: Azure didn't say for {listed(unknown)}."
            to_do = "Look at soft delete in the vault's properties."
        else:
            answer, to_do = "No: every vault keeps what's deleted for a while.", ""
        section.add(["Could an attacker delete the backups?", answer, to_do])
    return section


def _backed_up(servers: Section, n: int) -> tuple[str, str]:
    none = _named(servers, "Backup", NONE, INSIDE_ONLY)
    failing = _named(servers, "Backup", FAILED, OLD, STOPPED)
    unknown = _named(servers, "Backup", NOT_KNOWN)
    due = _named(servers, "Backup", FIRST_DUE)
    said = []
    if none:
        said.append(f"{listed(none)} {verb(len(none), 'has', 'have')} no Azure Backup.")
    if failing:
        said.append(f"{listed(failing)} {verb(len(failing), 'has', 'have')} one that isn't working.")
    if due:
        said.append(f"{listed(due)} {verb(len(due), 'is', 'are')} waiting for a first one.")
    if unknown:
        said.append(f"{counted(len(unknown), 'server')} couldn't be checked.")
    if none or failing:
        to_do = "Fix the ones that stopped working, " if failing else ""
        to_do += "then add the rest." if failing and none else "Add them, unless another product covers them."
        return f"No. {' '.join(said)}", to_do.rstrip(", ") + ("." if not to_do.endswith(".") else "")
    if unknown:
        return f"Not known. {' '.join(said)}", ""
    return f"Yes: all {n:,}. {' '.join(said)}".strip() if n > 1 else f"Yes. {' '.join(said)}".strip(), ""


def _up_to_date(servers: Section, n: int) -> tuple[str, str]:
    waiting, restart = _named(servers, "Updates", SECURITY), _named(servers, "Updates", RESTART)
    unchecked = _named(servers, "Updates", *UNCHECKED)
    said = []
    if waiting:
        said.append(f"{listed(waiting)} {verb(len(waiting), 'has', 'have')} security updates waiting.")
    if restart:
        said.append(f"{listed(restart)} {verb(len(restart), 'needs', 'need')} a restart to finish.")
    if unchecked:
        said.append(f"{listed(unchecked)} {verb(len(unchecked), 'has', 'have')} not checked for updates lately.")
    to_do = "Install them, then restart." if waiting else "Restart them out of hours." if restart else ""
    if unchecked:
        to_do = f"{to_do} Turn on periodic assessment in Azure Update Manager.".strip()
    if waiting or restart:
        return f"No. {' '.join(said)}", to_do
    if unchecked:
        return f"Not known for all of them. {' '.join(said)}", to_do
    return "Yes, for security updates.", to_do
