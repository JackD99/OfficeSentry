"""Azure security and access: who can change what in Azure, what strangers on the internet can reach, and what
Defender for Cloud says.

Reads ``collectors/azure_security.py``, only for clients Azure is switched on for, and puts names to the accounts with
the people, groups and apps other data sources already read. What a server's network rules let in is worked out from
the rules themselves (``azure_facts.let_in``). It's what the network allows, not proof that something answers, and the
server's own firewall isn't seen."""

from __future__ import annotations

from datetime import datetime

from .. import azure
from .. import azure_facts as facts
from ..devices import parse_ts
from ..outsiders import OUTSIDE_MEMBER
from ..snapshot import TenantSnapshot
from ..text import counted, verb
from .azure_common import (
    ALWAYS,
    APP,
    GONE,
    GROUP,
    GUEST,
    MAY,
    NOT_KNOWN,
    OUTSIDE,
    PARTNER,
    SECURITY,
    SOMEBODY,
    SWITCHED,
    Directory,
    Estate,
    Held,
    Who,
    count,
    listed,
    name_of,
    number,
    people,
    ready,
    text,
    texts,
    where,
)
from .data_reports import Chart, DataReport, Many, Rows, Section, Tile, metric_trend
from .registry import report

TITLE = "Azure security and access"
SUMMARY = "In short"
PEOPLE = "People who can change things"
ROLES = "Every role given out"
REACH = "What the internet can reach"
DEFENDER = "Defender for Cloud"
ADVICE = "What Defender for Cloud recommends"

ANYTHING, CONTROL, DATABASE, OTHER_PORTS, WEB_ONLY, SHUT, BEHIND = (
    "Every port",
    "Remote control",
    "Databases",
    "Other ports",
    "Web only",
    "Nothing",
    "Depends what's behind it",
)
UNUSED = "Not in use"
RISKY = (ANYTHING, CONTROL, DATABASE)
REACH_FLAGS = {ANYTHING: "high", CONTROL: "high", DATABASE: "high", OTHER_PORTS: "medium"}
REACH_ORDER = (ANYTHING, CONTROL, DATABASE, OTHER_PORTS, NOT_KNOWN, WEB_ONLY, BEHIND, SHUT, UNUSED)
ACCESS_ADMIN = "18d7d88d-d35e-4fb5-a5c3-7773c20a72d9"  # User Access Administrator, what "elevate access" gives
MANY_OWNERS = 3  # Microsoft's own advice is no more than three owners on a subscription

GOOD, BAD, PARTNERS, LEFTOVER = "", "Deleted account", "Another organisation", "Control over everything, left on"
SEVERITY = {"high": "high", "medium": "medium", "low": "low"}

# Defender for Cloud's plans, as its own settings page names them.
PLANS = {
    "virtualmachines": "Servers",
    "sqlservers": "Azure SQL databases",
    "sqlservervirtualmachines": "SQL Server on servers",
    "opensourcerelationaldatabases": "Open-source databases",
    "cosmosdbs": "Cosmos DB",
    "storageaccounts": "Storage",
    "appservices": "App Service",
    "keyvaults": "Key Vault",
    "arm": "Resource Manager",
    "containers": "Containers",
    "cloudposture": "Posture management",
    "api": "APIs",
    "ai": "AI services",
    "discovery": "Discovery",
    "fspm": "Free posture checks",
}


@report(
    "azure-security",
    TITLE,
    "Who can change things in Azure and how they got that, what strangers on the internet can reach, and what "
    "Defender for Cloud recommends.",
    (SECURITY, "users", "groups", "group_nesting", "app_consents"),
    group="identity",
    order=60,
    keywords="azure rbac role roles owner contributor user access administrator iam permissions guests internet "
    "exposed open ports rdp ssh public ip address network security group nsg firewall defender for cloud secure score "
    "lighthouse elevate access",
    uses=("access-review", "insurance"),
    shown=azure.shown,
    comes_from="Azure",
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    estate = ready(snap, out, SECURITY, TITLE)
    if estate is None:
        return
    directory, ours = Directory(snap), text(snap.tenant["tenant_ref"]).lower()
    held = people(estate, directory, ours)
    given = [(role, directory.find(role)) for role in estate.objects("azure_role")]
    leftovers = _leftovers(given)
    changers = _people(estate, held)
    roles = _roles(estate, given, ours)
    reach = _reach(estate)
    defender, advice = _defender(estate), _advice(estate)
    _tiles(snap, now, out, estate, changers, reach, defender, leftovers)
    out.sections = [
        _summary(estate, held, given, leftovers, reach, defender, advice),
        changers,
        roles,
        reach,
        defender,
        advice,
    ]
    out.notes += estate.unread(
        facts.ROLES,
        facts.ROLE_NAMES,
        facts.ELIGIBLE,
        facts.ADDRESSES,
        facts.CONNECTIONS,
        facts.RULES,
        facts.SCORE,
        facts.PLANS,
        facts.SECURITY,
    )
    if own := [o for o in estate.status.get("own") or [] if isinstance(o, dict)]:
        out.notes.insert(
            0,
            f"Office Sentry has been given {listed([text(o.get('role')) for o in own])} as well as Reader. It only "
            "ever reads, so take that role away.",
        )
    if short := sorted({who.name for _, who in given if who.kind == GROUP and not who.whole}, key=str.lower):
        out.notes.append(
            f"Not everyone in {listed(short)} could be read, so somebody with access through "
            f"{verb(len(short), 'it', 'them')} may be missing."
        )
    if not directory.all_users:
        out.notes.append("The client's list of people wasn't fully read, so some accounts may have no name here.")
    out.footnote = (
        "Read once a night from Azure. A Global Administrator can give themselves control over every subscription at "
        "any time, whether or not they're here. What the internet can reach is what the network rules let through "
        "to a server's own public address: something may not be answering, and the server's own firewall isn't seen. "
        "What's behind a load balancer, gateway or firewall isn't followed."
    )


# -- Who can do what --------------------------------------------------------------------------------


def _account(who: Who) -> str:
    return (f"Blocked {who.kind.lower()}" if who.kind in OUTSIDE else "Blocked") if who.blocked else who.kind


def _people(estate: Estate, held: dict[str, Held]) -> Section:
    table = Section(
        PEOPLE,
        ["Person", "Allowed to", "Where", "How", "Role", "When", "Account"],
        intro="Everyone who can do more than look, with the most any of their roles allows. People inside groups are "
        "counted one by one.",
        empty="Nobody has a role that lets them change anything."
        if estate.known(facts.ROLES)
        else "Who has access couldn't be read.",
        filter_columns=("Allowed to", "When", "Account"),
        chart=Chart("Allowed to", title="What people are allowed to do"),
    )
    found = [h for h in held.values() if h.level not in (facts.READS, facts.DATA)]
    for h in sorted(found, key=lambda h: (facts.LEVELS.index(h.level), h.who.name.lower())):
        strong = h.level in facts.STRONG
        flag = "high" if strong and h.who.kind in OUTSIDE else "medium" if h.who.blocked else None
        if flag is None and h.level in (facts.FULL, facts.ACCESS) and h.always:
            flag = "low"
        table.add(
            [
                h.who.name,
                MAY[h.level],
                Many(h.where),
                Many(h.how),
                Many(h.roles),
                ALWAYS if h.always else SWITCHED,
                _account(h.who),
            ],
            flag,
        )
    return table


def _strange(role: dict, who: Who) -> str:
    """Why a role shouldn't be there, if there's a reason."""
    if who.kind == GONE:
        return BAD
    if who.kind == PARTNER:
        return PARTNERS
    if role.get("at") == "everything" and role.get("roleId") == ACCESS_ADMIN and who.kind in SOMEBODY:
        return LEFTOVER
    return GOOD


def _leftovers(given: list[tuple[dict, Who]]) -> list[tuple[dict, Who, str]]:
    """Roles held by accounts that are gone, and control over everything that was never handed back."""
    return [(r, who, why) for r, who in given if (why := _strange(r, who)) in (BAD, LEFTOVER)]


def _roles(estate: Estate, given: list[tuple[dict, Who]], ours: str) -> Section:
    table = Section(
        ROLES,
        ["Who", "What they are", "Role", "Allowed to", "Where", "When", "To look at", "Ends", "Given", "Limits"],
        intro="Each role as it was given: to a person, a group, an app or another organisation. The strongest first.",
        empty="No roles are given out." if estate.known(facts.ROLES) else "Who has access couldn't be read.",
        optional=("Ends", "Given", "Limits"),
        filter_columns=("What they are", "Allowed to", "When", "To look at"),
        about=("Who", "Role", "Where"),
    )

    def order(pair):
        role, who = pair
        level = text(role.get("level"))
        strength = facts.LEVELS.index(level) if level in facts.LEVELS else len(facts.LEVELS)
        first = (LEFTOVER, BAD, PARTNERS, GOOD).index(_strange(role, who))
        return min(first, 2), strength, who.name.lower(), text(role.get("role")).lower()

    for role, who in sorted(given, key=order):
        why, level = _strange(role, who), text(role.get("level"))
        flag = {LEFTOVER: "high", BAD: "medium" if level in facts.STRONG else "low"}.get(why)
        ends, since = parse_ts(role.get("ends")), parse_ts(role.get("since"))
        table.add(
            [
                who.name,
                _account(who) if who.kind in SOMEBODY else who.kind,
                (text(role.get("role")) or NOT_KNOWN) + (" (their own)" if role.get("custom") else ""),
                MAY.get(level, NOT_KNOWN),
                where(role, estate, ours),
                SWITCHED if role.get("eligible") else ALWAYS,
                why,
                ends.date().isoformat() if ends else "",
                since.date().isoformat() if since else "",
                "Only under conditions" if role.get("limited") else "",
            ],
            flag,
        )
    return table


# -- The internet -----------------------------------------------------------------------------------


def _open(address: dict) -> dict[str, list[tuple[int, int]]]:
    """The ports anyone can reach, by protocol, as pairs."""
    found = address.get("open") if isinstance(address.get("open"), dict) else {}
    return {
        protocol: [(int(p[0]), int(p[1])) for p in ports if isinstance(p, list | tuple) and len(p) == 2]
        for protocol, ports in found.items()
        if isinstance(ports, list | tuple) and ports
    }


def _exposure(address: dict, opened: dict) -> str:
    guard = text(address.get("guard"))
    if guard == "unknown":
        return NOT_KNOWN
    if not guard:
        return BEHIND if text(address.get("on")) else UNUSED
    if not opened:
        return SHUT
    if any(low <= 1 and high == facts.LAST_PORT for ports in opened.values() for low, high in ports):
        return ANYTHING
    tcp = opened.get("TCP", [])
    names = {port for low, high in tcp for port in facts.named_ports(low, high)}
    if names & set(facts.MANAGEMENT):
        return CONTROL
    if names & set(facts.DATABASES):
        return DATABASE
    web = all(low == high and low in facts.WEB for ports in opened.values() for low, high in ports)
    return WEB_ONLY if web else OTHER_PORTS


def _ports(opened: dict) -> str:
    """``Remote Desktop (3389), web (80, 443)``: ports people know by name, then the rest."""
    said: dict[str, list[str]] = {}
    for protocol, ports in opened.items():
        if any(low <= 1 and high == facts.LAST_PORT for low, high in ports):
            said.setdefault("Every port", []).append(protocol)
            continue
        for low, high in ports:
            known = facts.named_ports(low, high) if protocol == "TCP" or low == high == 443 else {}
            for port, name in known.items():
                said.setdefault(name[0].upper() + name[1:], []).append(str(port))
            if low != high or not known:
                said.setdefault("Ports" if protocol == "TCP" else protocol, []).append(facts.ports_text([(low, high)]))
    return ", ".join(f"{name} ({', '.join(dict.fromkeys(of))})" for name, of in said.items())


def _reach(estate: Estate) -> Section:
    table = Section(
        REACH,
        ["Address", "Used by", "What that is", "Anyone can reach", "Ports", "Let through by", "Name", "Subscription"],
        intro="Every public address in Azure and what the network rules let anyone on the internet reach there. The "
        "most exposed first.",
        empty="Nothing in Azure has a public address of its own."
        if estate.known(facts.ADDRESSES)
        else "Public addresses couldn't be read.",
        optional=("Name",),
        filter_columns=("Anyone can reach", "What that is", "Subscription"),
        chart=Chart("Anyone can reach", title="Public addresses by what anyone can reach"),
    )
    rows = []
    for a in estate.objects("azure_address"):
        opened, guard, on = _open(a), text(a.get("guard")), text(a.get("on"))
        state = _exposure(a, opened)
        rows.append(
            (
                (REACH_ORDER.index(state), text(a.get("onName")).lower(), text(a.get("address"))),
                [
                    text(a.get("address")) or "None at the moment",
                    text(a.get("onName")),
                    on[:1].upper() + on[1:],
                    state,
                    _ports(opened),
                    "No rules at all" if guard == "none" else Many(texts(a.get("by"))) if opened else "",
                    text(a.get("name")),
                    estate.sub(a.get("subscription")),
                ],
                REACH_FLAGS.get(state),
            )
        )
    for _, row, flag in sorted(rows, key=lambda r: r[0]):
        table.add(row, flag)
    return table


# -- Defender for Cloud -----------------------------------------------------------------------------


def _plan(name: str) -> str:
    return PLANS.get(name.lower(), name)


def _defender(estate: Estate) -> Section:
    table = Section(
        DEFENDER,
        ["Subscription", "Score", "Paid protection on", "Paid protection off"],
        intro="Defender for Cloud's score is how much of its own advice has been followed. It's free; the protection "
        "that watches for attacks is paid for by kind of resource.",
        empty="Defender for Cloud isn't used in any subscription."
        if estate.known(facts.SCORE, facts.PLANS)
        else "Defender for Cloud couldn't be read.",
        drifts=("Score",),
    )
    rows = {text(d.get("_id")): d for d in estate.objects("azure_defender")}
    for sid, d in sorted(rows.items(), key=lambda i: (number(i[1].get("score")) is None, number(i[1].get("score")))):
        score, on, off = number(d.get("score")), texts(d.get("on")), texts(d.get("off"))
        if score is None and not on and not off and estate.knows_in(sid, facts.SCORE, facts.PLANS):
            table.add([estate.sub(sid), "Not used", "None", ""], "low")
            continue
        plans = estate.knows_in(sid, facts.PLANS)
        table.add(
            [
                estate.sub(sid),
                f"{round(score)}%" if score is not None else NOT_KNOWN,
                Many(sorted(map(_plan, on), key=str.lower)) if on else "None" if plans else NOT_KNOWN,
                Many(sorted(map(_plan, off), key=str.lower)) if off else "" if plans else NOT_KNOWN,
            ],
            "low" if score is not None and score < 50 else None,
        )
    return table


def _affected(estate: Estate, key: str) -> str:
    """What a recommendation is about: a resource by name, or a whole subscription."""
    parts = key.split("/")
    return f"All of {estate.sub(parts[1])}" if len(parts) == 2 and parts[0] == "subscriptions" else name_of(key)


def _advice(estate: Estate) -> Section:
    table = Section(
        ADVICE,
        ["Recommendation", "Severity", "Resources affected", "Which", "Effort", "Subscriptions"],
        intro="What Defender for Cloud says is wrong, most serious first.",
        empty="Defender for Cloud has nothing to recommend, or isn't used."
        if estate.known(facts.SECURITY)
        else "Its recommendations couldn't be read.",
        optional=("Effort", "Subscriptions"),
        filter_columns=("Severity", "Effort"),
        drifts=("Resources affected",),
    )
    order = {"high": 0, "medium": 1, "low": 2}
    for a in sorted(
        estate.objects("azure_security_advice"),
        key=lambda a: (order.get(text(a.get("severity")).lower(), 3), -count(a.get("count")), text(a.get("title"))),
    ):
        severity, effort = text(a.get("severity")), text(a.get("effort"))
        table.add(
            [
                text(a.get("title")),
                severity or NOT_KNOWN,
                count(a.get("count")),
                Many(_affected(estate, key) for key in texts(a.get("on"))),
                {"High": "A lot", "Moderate": "Some", "Low": "A little"}.get(effort, effort),
                Many(estate.sub(s) for s in texts(a.get("subs"))),
            ],
            SEVERITY.get(severity.lower()),
        )
    return table


# -- The answer first -------------------------------------------------------------------------------


def _states(reach: Section) -> list[str]:
    return [str(row[3]) for row in reach.rows]


def _is_score(value) -> bool:
    return str(value).endswith("%")


def _knows_rules(estate: Estate) -> bool:
    return estate.known(facts.ADDRESSES, facts.CONNECTIONS, facts.RULES)


def _tiles(snap, now, out, estate: Estate, changers, reach: Section, defender: Section, leftovers) -> None:
    top = [MAY[facts.FULL], MAY[facts.ACCESS]]
    full, whole = sum(row[1] in top for row in changers.rows), estate.known(facts.ROLES, facts.ROLE_NAMES)
    states = _states(reach)
    risky = sum(s in RISKY for s in states)
    old = len(leftovers)
    trend = metric_trend(snap, "azure.defender_score", now)
    score = snap.metric("azure.defender_score") if any(_is_score(row[1]) for row in defender.rows) else None
    out.tiles = [
        Tile(
            "People who control Azure",
            full if full or whole else NOT_KNOWN,
            f"Of {counted(len(changers.rows), 'person', 'people')} who can change things"
            if changers.rows
            else "Nobody can change anything"
            if whole
            else "It couldn't be read",
            "warn" if full > MANY_OWNERS else None if full or not whole else "ok",
            Rows(PEOPLE, {"Allowed to": top}) if full else Rows(PEOPLE),
        ),
        Tile(
            "Dangerous ports open to anyone",
            risky if risky or (_knows_rules(estate) and NOT_KNOWN not in states) else NOT_KNOWN,
            f"Of {counted(len(states), 'public address', 'public addresses')}",
            "bad" if risky else "ok" if _knows_rules(estate) and NOT_KNOWN not in states else None,
            Rows(REACH, {"Anyone can reach": list(RISKY)}) if risky else Rows(REACH),
        ),
        Tile(
            "Access left behind",
            old if old or estate.known(facts.ROLES) else NOT_KNOWN,
            "Deleted accounts, and control never handed back",
            "bad" if any(why == LEFTOVER for _, _, why in leftovers) else "warn" if old else None,
            Rows(ROLES, {"To look at": [BAD, LEFTOVER]}) if old else Rows(ROLES),
        ),
        Tile(
            "Defender for Cloud score",
            f"{round(score)}%" if score is not None else "Not used" if estate.known(facts.SCORE) else NOT_KNOWN,
            "Of its advice followed" if score is not None else "",
            None if score is None else "warn" if score < 50 else None,
            Rows(DEFENDER),
            trend,
        ),
    ]


def _summary(estate: Estate, held, given, leftovers, reach: Section, defender: Section, advice: Section) -> Section:
    section = Section(SUMMARY, ["Question", "Answer", "What to do"], compare=False)
    section.add(["Who controls Azure?", *_control(estate, held, given)])
    section.add(["Does anyone have access who shouldn't?", *_shouldnt(estate, held, given, leftovers)])
    section.add(["Can strangers reach anything?", *_strangers(estate, reach)])
    serious = sum(row[1] == "High" for row in advice.rows)
    if not estate.some(facts.SECURITY):
        answer, to_do = "Not known: its recommendations couldn't be read.", ""
    elif advice.rows:
        answer = f"{counted(len(advice.rows), 'recommendation')}, {serious or 'none'} of them serious."
        to_do = "Start with the serious ones." if serious else ""
    elif any(_is_score(row[1]) for row in defender.rows):
        answer, to_do = "Nothing: all of its advice has been followed.", ""
    else:
        answer, to_do = "Nothing: it isn't used here.", "Turn on its free checks in Azure."
    section.add(["What does Defender for Cloud say?", answer, to_do])
    return section


def _control(estate: Estate, held: dict[str, Held], given) -> tuple[str, str]:
    if not estate.some(facts.ROLES):
        return "Not known: who has access couldn't be read.", ""
    top = sorted((h for h in held.values() if h.level in (facts.FULL, facts.ACCESS)), key=lambda h: h.who.name.lower())
    change = sum(h.level == facts.CHANGE for h in held.values())
    apps = len({who.id for role, who in given if who.kind == APP and text(role.get("level")) in facts.STRONG})
    more = f" {change:,} more can change anything but that." if change else ""
    more += f" So can {counted(apps, 'app')}." if apps and change else ""
    more += f" {counted(apps, 'app')} can change anything." if apps and not change else ""
    if not top:
        return f"Nobody has a role that lets them decide who has access.{more}", ""
    standing = sum(h.always for h in top)
    answer = f"{counted(len(top), 'person', 'people')} can decide who has access: "
    answer += f"{listed([h.who.name for h in top])}.{more}"
    if len(top) > MANY_OWNERS:
        return answer, f"Cut it to {MANY_OWNERS} or fewer."
    return answer, "Have them switch the role on when they need it." if standing else ""


def _shouldnt(estate: Estate, held: dict[str, Held], given, leftovers) -> tuple[str, str]:
    if not estate.some(facts.ROLES):
        return "Not known: who has access couldn't be read.", ""
    said, to_do = [], []
    left_on = sorted({who.name for _, who, why in leftovers if why == LEFTOVER}, key=str.lower)
    gone = len({who.id for _, who, why in leftovers if why == BAD})
    changers = [h for h in held.values() if h.level not in (facts.READS, facts.DATA)]
    guests = sorted((h.who.name for h in changers if h.who.kind == GUEST), key=str.lower)
    members = sorted((h.who.name for h in changers if h.who.kind == OUTSIDE_MEMBER), key=str.lower)
    blocked = sorted((h.who.name for h in changers if h.who.blocked and h.who.kind not in OUTSIDE), key=str.lower)
    partners = {who.id for _, who in given if who.kind == PARTNER}
    if left_on:
        said.append(
            f"{listed(left_on)} switched on control over every subscription and {verb(len(left_on), 'has', 'have')} "
            "not switched it off."
        )
        to_do.append("Switch it off in Entra, under Properties.")
    if guests:
        said.append(f"{listed(guests)} can change things as {verb(len(guests), 'a guest', 'guests')}.")
        to_do.append("Check each guest still needs it.")
    if members:
        said.append(
            f"{listed(members)} can change things with {verb(len(members), 'an account', 'accounts')} from outside."
        )
        to_do.append("Check each account from outside still needs it.")
    if blocked:
        said.append(
            f"{listed(blocked)} {verb(len(blocked), 'is', 'are')} blocked but still "
            f"{verb(len(blocked), 'has', 'have')} a role."
        )
        to_do.append("Take the roles off blocked accounts.")
    if gone:
        said.append(f"{counted(gone, 'deleted account')} still {verb(gone, 'has', 'have')} a role.")
        to_do.append("Remove roles from deleted accounts.")
    if partners:
        said.append(f"{counted(len(partners), 'group or account', 'groups or accounts')} from another organisation.")
        to_do.append("Check they're a partner the client still uses.")
    if said:
        return " ".join(said), " ".join(to_do[:2])
    return "Nobody stands out.", ""


def _strangers(estate: Estate, reach: Section) -> tuple[str, str]:
    if not estate.some(facts.ADDRESSES):
        return "Not known: public addresses couldn't be read.", ""
    if not reach.rows:
        return "Nothing has a public address of its own.", ""
    said, to_do = [], ""
    for state, what in (
        (ANYTHING, "every port on"),
        (CONTROL, "remote control of"),
        (DATABASE, "databases on"),
        (OTHER_PORTS, "other ports on"),
    ):
        if names := [str(row[1]) for row in reach.rows if row[3] == state]:
            said.append(f"{what} {listed(names)}")
    unknown = _states(reach).count(NOT_KNOWN)
    unsure = f" {counted(unknown, 'address', 'addresses')} couldn't be checked." if unknown else ""
    if not said:
        web = WEB_ONLY in _states(reach)
        if unknown:
            return f"Not known for all of them.{unsure}", ""
        return "Only websites." if web else "Nothing on a server's own address.", ""
    if any(s in RISKY for s in _states(reach)):
        to_do = "Close those ports, and use Azure Bastion or a VPN instead."
    return f"Yes: {'; '.join(said)}.{unsure}", to_do
