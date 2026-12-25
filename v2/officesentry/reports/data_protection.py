"""Data protection: whether anything stops sensitive data from leaving, who can use which label, and how long email
and files are kept.

Reads the rules ``collectors/data_protection.py`` stores from Microsoft Purview, through ``officesentry/
data_protection.py``; nothing here calls Microsoft. A part that couldn't be read says so and is never shown as none,
and a policy that is only testing never counts as protection.
"""

from __future__ import annotations

from datetime import datetime

from .. import capabilities, clouds, defender
from .. import data_protection as dp
from ..permission_batch import waiting_text
from ..purview import PERMISSION
from ..snapshot import TenantSnapshot
from ..text import plural
from .data_reports import DataReport, Many, Rows, Section, Tile, metric_trend
from .registry import report

SHORT = "In short"
COVERAGE = "What's protected where"
POLICIES = "Data loss policies"
RULES = "What each data loss rule does"
LABELS = "Sensitivity labels"
LABEL_POLICIES = "Who is given labels"
AUTO_LABELS = "Labels put on automatically"
RETENTION = "Retention policies"
RETENTION_LABELS = "Retention labels"
ALERTS = "Alert rules"

NOT_COLLECTED = 'Data protection rules haven\'t been collected yet. Refresh "Data protection rules" on the client page.'
DENIED = (
    "Microsoft Purview refused access. In this tenant, assign the Global Reader role to the Office Sentry app (Entra "
    "admin centre > Roles and admins > Global Reader > Add assignments), then refresh Data protection rules."
)
FAILED = "Office Sentry couldn't read this client's data protection rules; see that collection's log."
NOT_READ = "Couldn't be read; see the Data protection rules collection's log."
NOT_OFFERED = "Microsoft doesn't let Office Sentry read this here, though it could read the rest."

# The places the headline counts, with the service plans that include data loss rules there (any one will do) and what
# to buy without them. From Microsoft's licensing guidance for Purview, read on 23 December 2026.
_BASIC = ("BPOS_S_DlpAddOn", "EXCHANGE_S_ENTERPRISE", "SHAREPOINTENTERPRISE")
_BASIC_BUY = "Needs Business Premium or E3"
_E5_BUY = "Needs E5 or the Purview add-on"
MAIN = (dp.EMAIL, dp.SHAREPOINT, dp.ONEDRIVE, dp.TEAMS)
LICENCE = {
    dp.EMAIL: (_BASIC, _BASIC_BUY),
    dp.SHAREPOINT: (_BASIC, _BASIC_BUY),
    dp.ONEDRIVE: (_BASIC, _BASIC_BUY),
    dp.TEAMS: (("COMMUNICATIONS_DLP",), _E5_BUY),
    dp.DEVICES: (("MICROSOFTENDPOINTDLP",), _E5_BUY),
}
SEVERITIES = {"high": "High", "medium": "Medium", "low": "Low", "informational": "Informational"}
TOLD = {"tenantadmins": "The client's admins"}  # Microsoft's own name for them
NOBODY, SWITCHED_OFF = "Nobody", "Switched off"
BLOCKS = {
    dp.EVERYONE: "Blocks everyone but the owner",
    dp.OUTSIDE: "Blocks people outside",
    dp.ANYONE_LINKS: "Blocks anyone links",
}


def why_not(snap: TenantSnapshot) -> str | None:
    """Why Purview's rules have nothing to show, or None when they were read."""
    if why := clouds.missing(clouds.of(snap.tenant), dp.COLLECTOR):
        return why
    found = dp.status(snap)
    if found is None:
        return NOT_COLLECTED
    state = found.get("state")
    if state == dp.READ:
        return None
    if state == dp.WAITING:
        return waiting_text(snap.tenant["name"], [PERMISSION])
    return DENIED if state == dp.DENIED else FAILED


def _not_offered(found: dict, part: str) -> bool:
    return isinstance(found.get("parts"), dict) and found["parts"].get(part) == dp.NOT_OFFERED


def _empty(found: dict, part: str, none: str) -> str:
    """What an empty table says: that there are none only when they were read."""
    if dp.was_read(found, part):
        return none
    return NOT_OFFERED if _not_offered(found, part) else NOT_READ


def licensed(snap: TenantSnapshot, plans: tuple[str, ...]) -> bool | None:
    """Whether the tenant holds a licence with any of these service plans; None when its licences aren't known."""
    skus = snap.objects("tenant_profile", "subscribed_sku")
    if skus is None:
        return None
    held = {
        p.get("servicePlanName")
        for s in skus
        if isinstance(s, dict) and capabilities.working_sku(s)
        for p in (s.get("servicePlans") if isinstance(s.get("servicePlans"), list) else [])
        if isinstance(p, dict)
    }
    return bool(held & set(plans))


def covers(policy: dict) -> list[str]:
    """Where a policy applies, in words: "Email", "SharePoint sites (3 chosen)", "OneDrive (all but 2)"."""
    out = []
    places = dp.places_of(policy)
    for where in dp.PLACES:
        if (here := places.get(where)) is None:
            continue
        count = here.get("count") if isinstance(here.get("count"), int) else len(dp.strings(here.get("only")))
        left_out = dp.strings(here.get("except"))
        detail = ""
        if here.get("all") is not True:
            detail = f" ({count:,} chosen)"
        elif left_out:
            detail = f" (all but {len(left_out):,})"
        out.append(dp.PLACES[where] + detail)
    return out


def _state(policy: dict) -> str:
    return dp.STATES.get(policy.get("state") if isinstance(policy.get("state"), str) else "", "Not known")


def does(rule: dict) -> list[str]:
    """What a data loss rule does when it finds something, in words."""
    out = [BLOCKS[rule["blocks"]]] if isinstance(rule.get("blocks"), str) and rule["blocks"] in BLOCKS else []
    out += [
        words
        for key, words in (
            ("encrypts", "Encrypts it"),
            ("quarantines", "Holds the email"),
            ("blocksDevices", "Blocks copying or printing"),
            ("blocksCopilot", "Keeps it from Copilot"),
        )
        if rule.get(key) is True
    ]
    if out and rule.get("override") is True:
        out.append("People can override")
    if rule.get("tells") is True:
        out.append("Tells the person")
    if rule.get("alerts") is True:
        out.append("Alerts an admin")
    return out or ["Only records it"]


def looks_for(rule: dict, names: dict[str, str]) -> list[str]:
    labels = [f"Label: {names.get(v.lower(), 'one that no longer exists')}" for v in dp.strings(rule.get("labels"))]
    return dp.strings(rule.get("kinds")) + labels or ["Other conditions"]


def _coverage(snap: TenantSnapshot, found: dict) -> Section:
    table = Section(
        COVERAGE,
        ["Where", "Data loss rules", "By", "Labelled automatically", "How long it's kept", "Worth knowing"],
        intro="One line for each place data lives. Data loss rules look for things like card or passport numbers and "
        "stop them leaving: Stops it means at least one rule blocks what it finds there, and Data loss policies says "
        "what each looks for. Retention keeps a copy even when someone deletes it.",
    )
    auto_read = dp.was_read(found, "auto_labels")
    autos = [p for p in dp.rows(snap, "auto_label_policy") if p.get("state") == dp.ON]
    for where in (*MAIN, dp.GROUPS, dp.DEVICES, dp.COPILOT):
        level, by = ("With SharePoint and email", []) if where == dp.GROUPS else dp.covered(snap, where)
        notes, flag = [], None
        if level == dp.NONE and where in LICENCE and licensed(snap, LICENCE[where][0]) is False:
            notes.append(LICENCE[where][1])
        if where in MAIN and level in (dp.NONE, dp.REPORTS, dp.TRYING, dp.STOPS_SOME):
            flag = "low" if level in (dp.REPORTS, dp.STOPS_SOME) else "medium"
        if where in (dp.EMAIL, dp.SHAREPOINT, dp.ONEDRIVE):
            labelled = [p["name"] for p in autos if where in dp.places_of(p)] or ("No" if auto_read else dp.NOT_KNOWN)
        else:
            labelled = ""
        if where in (dp.DEVICES, dp.COPILOT):
            keeping = ""
        else:
            words, kept, known = _kept(snap, where)
            keeping = words
            if known and not kept:
                flag = "medium"
                notes.append("Once deleted for good, it's gone")
        table.add([dp.PLACES[where], level, by, labelled, keeping, notes], flag)
    return table


def _kept(snap: TenantSnapshot, where: str) -> tuple[list[str], bool, bool]:
    """How long a place's things are kept in words, whether anything there is kept at all, and whether that's known."""
    if where != dp.TEAMS:
        here = dp.kept(snap, where)
        return here.words, here.keeps, here.known
    channels, chats = dp.kept(snap, dp.CHANNELS), dp.kept(snap, dp.CHATS)
    if channels.words == chats.words:
        words = channels.words
    else:
        words = [f"Channels: {w}" for w in channels.words] + [f"Chats: {w}" for w in chats.words]
    return words, channels.keeps or chats.keeps, channels.known and chats.known


def _policies(snap: TenantSnapshot, found: dict) -> Section:
    table = Section(
        POLICIES,
        ["Policy", "State", "Covers", "Rules", "Strongest action"],
        intro="Each data loss policy. Testing only means Microsoft records what it would have done and stops nothing: "
        "switch it on once the results look right.",
        empty=_empty(found, "dlp_policies", "This client has no data loss policies."),
        filter_columns=("State",),
    )
    rules, rules_read = dp.rows(snap, "dlp_rule"), dp.was_read(found, "dlp_rules")
    order = {dp.ON: 1, dp.TESTING: 0, dp.OFF: 2}
    for p in sorted(dp.rows(snap, "dlp_policy"), key=lambda p: (order.get(str(p.get("state")), 3), p["name"].lower())):
        mine = [r for r in dp.rules_of(p, rules) if r.get("on") is True]
        acting = [r for r in mine if any(dp.stops(r, w) for w in dp.places_of(p))]
        if not rules_read:
            strongest = dp.NOT_KNOWN
        elif not mine:
            strongest = "No rule is on"
        else:
            strongest = does(acting[0])[0] if acting else "Warns or reports only"
        flag = "medium" if p.get("state") == dp.TESTING else None
        if p.get("state") == dp.ON and rules_read and not acting:
            flag = "low"
        table.add(
            [p["name"], _state(p), covers(p), len(mine) if rules_read else dp.NOT_KNOWN, strongest],
            flag,
            key=policy_id(p),
        )
    return table


def policy_id(policy: dict) -> str:
    return str(policy.get("guid") or policy.get("key") or policy["name"])


def _rules(snap: TenantSnapshot, found: dict, names: dict[str, str]) -> Section:
    table = Section(
        RULES,
        ["Rule", "Policy", "Looks for", "When", "What it does", "On", "Severity"],
        intro="What each rule looks for and what happens when it finds it.",
        empty=_empty(found, "dlp_rules", "No data loss rules."),
        optional=("Severity",),
        optional_across=("When",),
        about=("Rule", "Policy"),
    )
    policies = dp.rows(snap, "dlp_policy")
    for r in sorted(dp.rows(snap, "dlp_rule"), key=lambda r: (str(r.get("policy") or "").lower(), r["name"].lower())):
        policy = next((p["name"] for p in policies if dp.rules_of(p, [r])), r.get("policy") or "")
        table.add(
            [
                r["name"],
                policy,
                looks_for(r, names),
                "Shared outside" if r.get("outsideOnly") is True else "Always",
                does(r),
                r.get("on") is True,
                SEVERITIES.get(str(r.get("severity")), ""),
            ]
        )
    return table


def _who(policy: dict) -> list[str]:
    out = []
    for key in ("people", "groups"):
        here = policy.get(key)
        if isinstance(here, dict):
            everyone = "Everyone" if key == "people" else "Every Microsoft 365 group"
            out += [everyone] if here.get("all") is True else dp.strings(here.get("only"))
    return out


def _labels(snap: TenantSnapshot, found: dict, names: dict[str, str]) -> Section:
    table = Section(
        LABELS,
        ["Label", "Who can use it", "For", "Encrypts", "Marks the page"],
        intro="The labels people can put on files, emails and sites, and who is offered each. A label nobody is given "
        "can't be used.",
        empty=_empty(found, "labels", "This client has no sensitivity labels."),
    )
    given, given_known = dp.published(snap), dp.was_read(found, "label_policies")
    labels = dp.rows(snap, "sensitivity_label")
    parents = {r.get("parent") for r in labels if r.get("parent")}
    order = sorted(labels, key=lambda r: r["priority"] if isinstance(r.get("priority"), int) else 10_000)
    for r in order:
        if r.get("guid") and r.get("guid") in parents:
            continue  # a heading for the labels inside it, which nobody can put on anything
        name = _label_name(r, names)
        who = list(dict.fromkeys(w for p in given.get(name, []) for w in _who(p)))
        if "Everyone" in who:
            who = ["Everyone"]
        if r.get("on") is not True:
            who, flag = [SWITCHED_OFF], None
        elif who:
            flag = None
        else:
            who, flag = ([NOBODY], "low") if given_known else ([dp.NOT_KNOWN], None)
        table.add([name, who, dp.strings(r.get("uses")), r.get("encrypts") is True, r.get("marks") is True], flag)
    return table


def labels_in_use(snap: TenantSnapshot) -> list[dict]:
    """The sensitivity labels someone is given and can put on something."""
    names, given, labels = dp.label_names(snap), dp.published(snap), dp.rows(snap, "sensitivity_label")
    parents = {r.get("parent") for r in labels if r.get("parent")}
    return [
        r
        for r in labels
        if r.get("on") is True
        and not (r.get("guid") and r.get("guid") in parents)
        and any(_who(p) for p in given.get(_label_name(r, names), []))
    ]


def _label_name(row: dict, names: dict[str, str]) -> str:
    key = row.get("guid") or row.get("key") or row["name"]
    return names.get(str(key).lower(), row["name"])


def _label_policies(snap: TenantSnapshot, found: dict, names: dict[str, str]) -> Section:
    table = Section(
        LABEL_POLICIES,
        ["Policy", "State", "Given to", "Labels", "Must choose one", "Must say why to lower it", "Starts as"],
        intro="Which people are offered which labels, whether they have to choose one, and the label new files and "
        "emails start with.",
        empty=_empty(found, "label_policies", "Nobody is given any labels."),
        optional_across=("Must say why to lower it",),
    )
    for p in sorted(dp.rows(snap, "label_policy"), key=lambda p: p["name"].lower()):
        default = p.get("default") if isinstance(p.get("default"), str) else ""
        table.add(
            [
                p["name"],
                _state(p),
                _who(p) or "Nobody",
                [names.get(v.lower(), "A label that no longer exists") for v in dp.strings(p.get("labels"))],
                p.get("mustLabel") is True,
                p.get("mustJustify") is True,
                names.get(default.lower(), "A label that no longer exists") if default else "No label",
            ]
        )
    return table


def _auto(snap: TenantSnapshot, found: dict, names: dict[str, str]) -> Section:
    table = Section(
        AUTO_LABELS,
        ["Policy", "State", "Label", "Covers"],
        intro="Policies that put a label on what they find, without anyone having to remember.",
        empty=_empty(found, "auto_labels", "No policy labels anything automatically.")
        + (
            f" The client's plan may not include it: automatic labelling {_E5_BUY[0].lower()}{_E5_BUY[1:]}."
            if _not_offered(found, "auto_labels")
            else ""
        ),
    )
    for p in sorted(dp.rows(snap, "auto_label_policy"), key=lambda p: p["name"].lower()):
        named = p.get("labelName") if isinstance(p.get("labelName"), str) else ""
        label = names.get(str(p.get("label") or "").lower()) or named or dp.NOT_KNOWN
        table.add([p["name"], _state(p), label, covers(p)], "low" if p.get("state") == dp.TESTING else None)
    return table


def _retention(snap: TenantSnapshot, found: dict) -> Section:
    table = Section(
        RETENTION,
        ["Policy", "State", "Covers", "What happens", "Counted from", "Locked"],
        intro="How long things are kept, and what happens then. A locked policy can't be shortened or switched off, "
        "even by an admin.",
        empty=_empty(found, "retention_policies", "This client has no retention policies."),
    )
    rules, rules_read = dp.rows(snap, "retention_rule"), dp.was_read(found, "retention_rules")
    since = {"created": "Created", "changed": "Last changed"}
    for p in sorted(dp.rows(snap, "retention_policy"), key=lambda p: p["name"].lower()):
        mine = [r for r in dp.rules_of(p, rules) if r.get("on") is True]
        happens = []
        for r in mine:
            if r.get("publishes"):
                happens.append(f"Offers the label {r['publishes']}")
            elif r.get("applies"):
                happens.append(f"Puts on the label {r['applies']}")
            else:
                happens.append(dp.outcome(r) + (" (only what matches a search)" if r.get("some") is True else ""))
        flag = None
        if not happens:
            happens = ["Nothing: no rule is on"] if rules_read else [dp.NOT_KNOWN]
            flag = "low" if rules_read and p.get("state") == dp.ON else None
        where = covers(p)
        scopes = dp.strings(p.get("scopes"))
        if scopes and p.get("placesKnown") is False:
            where = [f"Found by rule: {s}" for s in scopes]
        table.add(
            [
                p["name"],
                _state(p),
                where or dp.NOT_KNOWN,
                happens,
                sorted({since[r["from"]] for r in mine if r.get("from") in since}),
                p.get("locked") is True,
            ],
            flag,
        )
    return table


def _retention_labels(snap: TenantSnapshot, found: dict) -> Section:
    table = Section(
        RETENTION_LABELS,
        ["Label", "What happens", "Counted from", "Makes it a record"],
        intro="Labels that keep one file or email for its own length of time.",
        empty=_empty(found, "retention_labels", "This client has no retention labels."),
    )
    since = {"created": "Created", "changed": "Last changed", "labelled": "Labelled", "event": "An event"}
    for r in sorted(dp.rows(snap, "retention_label"), key=lambda r: r["name"].lower()):
        table.add(
            [
                r["name"],
                dp.outcome(r) if r.get("action") else "Only marks it",
                since.get(str(r.get("from")), ""),
                r.get("record") is True or r.get("regulatory") is True,
            ]
        )
    return table


def _alerts(snap: TenantSnapshot, found: dict) -> Section:
    table = Section(
        ALERTS,
        ["Alert", "About", "Severity", "On", "Emails", "Set up by"],
        intro="What Microsoft 365 raises an alert about, and who it emails. Flagged: high severity alerts that are "
        "switched off.",
        empty=_empty(found, "alert_rules", "No alert rules."),
        optional=("Set up by",),
        filter_columns=("About", "On"),
    )
    order = {"high": 0, "medium": 1, "low": 2}
    for r in sorted(
        dp.rows(snap, "alert_rule"), key=lambda r: (order.get(str(r.get("severity")), 3), r["name"].lower())
    ):
        on = r.get("on") is True
        table.add(
            [
                r["name"],
                defender.words(r["category"][:1].lower() + r["category"][1:])
                if isinstance(r.get("category"), str) and r["category"]
                else "",
                SEVERITIES.get(str(r.get("severity")), ""),
                on,
                [TOLD.get(t.lower(), t) for t in dp.strings(r.get("tells"))] or "Nobody",
                "Microsoft" if r.get("builtIn") is True else "An admin",
            ],
            "low" if not on and r.get("severity") == "high" else None,
        )
    return table


def _word(where: str) -> str:
    """A place's name inside a sentence."""
    return {dp.EMAIL: "email", dp.SHAREPOINT: "SharePoint"}.get(where, dp.PLACES[where])


def _places(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _users_of(labels: Section) -> list[str]:
    """Every value under Who can use it but the two that mean nobody can, to filter the table by."""
    parts = [p for row in labels.rows for p in (row[1].parts if isinstance(row[1], Many) else [row[1]])]
    return [p for p in dict.fromkeys(parts) if p not in (NOBODY, SWITCHED_OFF)]


def _tiles(snap: TenantSnapshot, now: datetime, found: dict, coverage: Section, labels: Section) -> list[Tile]:
    levels = [dp.covered(snap, w)[0] for w in MAIN]
    named = _places([_word(w) for w in MAIN])
    if dp.NOT_KNOWN in levels:
        protected = Tile("Places protected", dp.NOT_KNOWN, "Data loss rules couldn't all be read", rows=Rows(COVERAGE))
    else:
        n = levels.count(dp.STOPS)
        words = {"Data loss rules": dp.STOPS, "Where": [dp.PLACES[w] for w in MAIN]}
        protected = Tile(
            "Places protected",
            n,
            f"Of {len(MAIN)}: {named}",
            "ok" if n == len(MAIN) else "warn" if n else "bad",
            Rows(COVERAGE, words) if n else Rows(COVERAGE, by="place"),
        )
    tiles = [protected]
    if dp.was_read(found, "dlp_policies"):
        testing = sum(p.get("state") == dp.TESTING for p in dp.rows(snap, "dlp_policy"))
        tiles.append(
            Tile(
                "Policies only testing",
                testing,
                "Data loss policies that stop nothing yet",
                "warn" if testing else None,
                Rows(POLICIES, {"State": dp.STATES[dp.TESTING]}) if testing else Rows(POLICIES, by="policy"),
                metric_trend(snap, "data_protection.dlp_testing", now),
            )
        )
    else:
        tiles.append(Tile("Policies only testing", dp.NOT_KNOWN, "Data loss policies couldn't be read"))
    if dp.was_read(found, "labels", "label_policies"):
        usable = labels_in_use(snap)
        tiles.append(
            Tile(
                "Labels people can use",
                len(usable),
                f"Of {plural(len(labels.rows), 'sensitivity label')}" if labels.rows else "None are set up",
                None if usable else "warn",
                Rows(LABELS, {"Who can use it": who}) if (who := _users_of(labels)) else Rows(LABELS),
            )
        )
    else:
        tiles.append(Tile("Labels people can use", dp.NOT_KNOWN, "Labels couldn't all be read", rows=Rows(LABELS)))
    keeping = [(w, *_kept(snap, w)[1:]) for w in (*MAIN, dp.GROUPS)]
    if all(known for _, _, known in keeping):
        nothing = [dp.PLACES[w] for w, kept, _ in keeping if not kept]
        tiles.append(
            Tile(
                "Places with nothing kept",
                len(nothing),
                "No retention policy keeps a copy" if nothing else "Every place keeps something",
                "warn" if nothing else "ok",
                Rows(COVERAGE, {"Where": nothing}) if nothing else Rows(COVERAGE),
            )
        )
    else:
        tiles.append(Tile("Places with nothing kept", dp.NOT_KNOWN, "Retention couldn't be read", rows=Rows(COVERAGE)))
    return tiles


def _open_alerts(snap: TenantSnapshot) -> int:
    """How many data loss alerts are open, as Security alerts counts and lists them."""
    return sum(
        defender.SOURCES.get(a.get("source") or "") == defender.DATA_LOSS
        for a in defender.alerts(snap)
        if defender.alert_open(a)
    )


def _short(snap: TenantSnapshot, found: dict) -> Section:
    """The answer in a few lines, for the client as much as the engineer."""
    table = Section(
        SHORT,
        ["Question", "Answer", "What to do"],
        intro="What this client's Microsoft 365 is set up to do. The tables below have the detail.",
        compare=False,  # each line sums up a table below, which What changed already compares
    )
    levels = {w: dp.covered(snap, w)[0] for w in MAIN}
    stopped = [_word(w) for w in MAIN if levels[w] == dp.STOPS]
    open_places = [_word(w) for w in MAIN if levels[w] != dp.STOPS]
    question = "Is anything stopping sensitive data from leaving?"
    if dp.NOT_KNOWN in levels.values():
        table.add([question, dp.NOT_KNOWN, "See the notes above"])
    elif not open_places:
        table.add([question, f"Yes, in {_places(stopped)}", "Nothing"])
    else:
        partly = [_word(w) for w in MAIN if levels[w] in (dp.STOPS_SOME, dp.REPORTS, dp.TRYING)]
        answer = f"In {_places(stopped)}, not fully in {_places(open_places)}" if stopped else "Not fully anywhere"
        todo = f"Finish the rules for {_places(partly)}" if partly else f"Add rules for {_places(open_places)}"
        table.add([question, answer if stopped or partly else "No", todo], "medium")

    question = "Can people mark what's confidential?"
    if not dp.was_read(found, "labels", "label_policies"):
        table.add([question, dp.NOT_KNOWN, "See the notes above"])
    elif n := len(labels_in_use(snap)):
        table.add([question, f"Yes, with {plural(n, 'label')}", "Nothing"])
    else:
        table.add([question, "No", "Set up a few sensitivity labels and give them to everyone"], "low")

    question = "Is a copy kept when someone deletes something?"
    keeping = {w: _kept(snap, w) for w in (*MAIN, dp.GROUPS)}
    if not all(known for _, _, known in keeping.values()):
        table.add([question, dp.NOT_KNOWN, "See the notes above"])
    else:
        nothing = [_word(w) for w, (_, kept, _) in keeping.items() if not kept]
        some = [_word(w) for w, (_, kept, _) in keeping.items() if kept]
        if not nothing:
            table.add([question, "Yes, everywhere", "Nothing"])
        else:
            answer = f"In {_places(some)}, not in {_places(nothing)}" if some else "No"
            todo = "Agree how long each needs keeping, then add a retention policy"
            table.add([question, answer, todo], "medium")

    if n := _open_alerts(snap):
        table.add(
            [
                "Has anything been caught?",
                f"{plural(n, 'data loss alert')} still open",
                "Look at them in Security alerts",
            ],
            "medium",
        )
    return table


@report(
    "data-protection",
    "Data protection",
    "Whether anything stops sensitive data from leaving by email, files, Teams or computers, who can use which "
    "sensitivity label, and how long things are kept.",
    (dp.COLLECTOR, "tenant_profile", "security_alerts"),
    group="tenant",
    order=16,
    keywords="purview dlp data loss prevention sensitivity labels mip aip information protection retention records "
    "compliance encrypt classify gdpr card numbers passport leak",
    uses=("sharing",),
)
def data_protection(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why := why_not(snap):
        out.unavailable = why
        return
    found = dp.status(snap) or {}
    parts = found.get("parts") if isinstance(found.get("parts"), dict) else {}
    out.parts = {k: v for k, v in parts.items() if isinstance(v, str)}
    names = dp.label_names(snap)
    coverage, labels = _coverage(snap, found), _labels(snap, found, names)
    out.sections = [
        _short(snap, found),
        coverage,
        _policies(snap, found),
        _rules(snap, found, names),
        labels,
        _label_policies(snap, found, names),
        _auto(snap, found, names),
        _retention(snap, found),
        _retention_labels(snap, found),
        _alerts(snap, found),
    ]
    out.tiles = _tiles(snap, now, found, coverage, labels)
    if any(v not in (dp.READ, dp.NOT_OFFERED) for v in out.parts.values()):
        out.notice = (
            "Some of Microsoft Purview's rules couldn't be read last time, so parts of this report say Not known. See "
            "the Data protection rules collection's log."
        )
    elif any(v == dp.NOT_OFFERED for part, v in out.parts.items() if part != "auto_labels"):  # said in its own table
        out.notice = (
            "Microsoft let Office Sentry read some of this client's Purview rules and not others, so parts of this "
            "report say Not known. The client's plan may not include them."
        )
    out.footnote = (
        "From Microsoft Purview. Office Sentry reads the rules, never the files or messages they protect. Microsoft "
        "doesn't let an app like this one see how many files carry a label, or which file broke a rule. Retention for "
        "Teams private channels, Copilot and Viva Engage is set up separately and isn't included."
    )
