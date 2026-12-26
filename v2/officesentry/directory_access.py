"""What the directory audit log says about access people ask for, reviews, workflows, risk, Microsoft's support, lists
taken away and account sync, for the tables in ``reports/specific/access_tables.py``.

Each table here is Microsoft's name for an event (as ``norm`` writes it) and the plain words for it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from .directory_changes import Change, _change, _name, _targets, newest, norm

SUPPORT_CATEGORY = "microsoftsupportaccessmanagement"  # its events have names other services use too


def _each_of(done: Iterable[str], what: Iterable[str]) -> list[str]:
    return [f"{d} {w}" for w in what for d in done]


def _words(said: dict[str, Iterable[str]]) -> dict[str, str]:
    return {name: change for change, names in said.items() for name in names}


ASKED, GIVEN_BY_ADMIN = "Asked for", "Given by an admin"
PACKAGES = _words(
    {
        ASKED: (
            "user requests access package assignment",
            "user requests an access package assignment on behalf of service principal",
        ),
        "Asked for longer": ("user requests to extend access package assignment",),
        "Given up": ("user requests to remove access package assignment",),
        "Approved": ("approve access package assignment request",),
        "Approved automatically": ("auto approve access package assignment request",),
        "Refused": ("deny access package assignment request",),
        "Cancelled": ("cancel access package assignment request",),
        "Given": ("fulfill access package assignment request",),
        GIVEN_BY_ADMIN: ("administrator directly assigns user to access package",),
        "Taken away by an admin": ("administrator directly removes user access package assignment",),
        "Given by a rule": ("entitlement management creates access package assignment request for user",),
        "Taken away by a rule": ("entitlement management removes access package assignment request for user",),
        "Made longer": ("extend access package assignment",),
        "Never given": ("failed access package assignment request",),
        "Only partly given": ("partially fulfill access package assignment request",),
    }
)
PACKAGE_SETTINGS = _words(
    {
        "Package added": ("create access package",),
        "Package changed": (
            "update access package",
            "update access package catalog resource",
            "create resource request",
            "create resource remove request",
        ),
        "Package deleted": ("delete access package",),
        "Who may ask changed": (
            *_each_of(("create", "update", "delete"), ("access package assignment policy",)),
            *_each_of(("create", "delete"), ("incompatible access package", "incompatible group")),
        ),
        "Catalogue changed": _each_of(("create", "update", "delete"), ("access package catalog",)),
        "Outside organisation changed": (
            *_each_of(("create", "update", "delete"), ("connected organization",)),
            *(f"{d} user as {w} sponsor" for d in ("assign", "remove") for w in ("internal", "external")),
        ),
        "Package admins changed": _each_of(("add", "remove"), ("entitlement management role assignment",)),
        "Settings changed": (
            "update tenant setting",
            *_each_of(("create", "update", "delete"), ("custom extension",)),
        ),
    }
)
REVIEWS = _words(
    {
        "Access kept": ("approve decision", "bulk approve decisions"),
        "Access to be taken away": ("deny decision", "bulk deny decisions", "deny all decisions"),
        "Reviewer wasn't sure": ("don't know decision", "bulk mark decisions as don't know"),
        "Decision taken back": ("reset decision", "bulk reset decisions"),
        "Decided automatically": ("auto review",),
        "Result applied": ("apply decision", "apply review", "auto apply review"),
        "Review added": ("create access review",),
        "Review changed": ("update access review",),
        "Review deleted": ("delete access review",),
        "Review ended": ("access review ended",),
    }
)
WORKFLOWS = _words(
    {
        "Workflow added": ("create workflow",),
        "Workflow changed": (
            "update workflow",
            "add workflow version",
            "add execution conditions",
            "update execution conditions",
            "add task to workflow",
            "remove task from workflow",
            "update task",
            "enable task",
            "disable task",
            *_each_of(("create", "update", "delete"), ("custom task extension",)),
        ),
        "Workflow deleted": ("delete workflow", "hard delete workflow"),
        "Workflow restored": ("restore workflow",),
        "Workflow switched on": ("enable workflow", "enable workflow schedule"),
        "Workflow switched off": ("disable workflow", "disable workflow schedule"),
        "Started by hand": ("set workflow for on-demand execution",),
        "Finished, started by hand": ("on-demand workflow execution completed",),
        "Finished, on its schedule": ("schedule workflow execution completed",),
    }
)
RISK = _words(
    {
        "Risk dismissed": ("dismissuser", "dismissrisk", "dismissserviceprincipal"),
        "Said to be safe": ("confirmaccountsafe", "confirmsafe"),
        "Said to be broken into": (
            "confirmaccountcompromised",
            "confirmcompromised",
            "confirmserviceprincipalcompromised",
        ),
    }
)
SUPPORT = {
    "request created": "Microsoft asked",
    "request approved": "Request approved",
    "access approved": "Access given",
    "request rejected": "Refused",
    "request canceled": "Cancelled",
    "access removed": "Access ended",
}
_FINISHED = re.compile(r" - finished \(bulk\)$")
LISTS = _words(
    {
        "Accounts downloaded": ("download users",),
        "Groups downloaded": ("download groups",),
        "Group members downloaded": ("download group members",),
        "Devices downloaded": ("download devices",),
        "Role holders downloaded": ("download role assignments",),
        "Apps downloaded": ("download service principals",),
        "Sign-in methods downloaded": ("download user registration details", "download registration and reset events"),
        "Hardware tokens downloaded": ("bulk download hardware tokens",),
        "Accounts created": ("bulk create users",),
        "Accounts deleted": ("bulk delete users",),
        "Accounts restored": ("bulk restore deleted users",),
        "Guests invited": ("bulk invite users",),
        "Group members added": ("bulk import group members",),
        "Group members removed": ("bulk remove group members",),
        "Administrative unit members added": ("bulk add members to administrative unit",),
        "Administrative unit members removed": ("bulk remove members to administrative unit",),
    }
)
DOWNLOADS = tuple(dict.fromkeys(c for c in LISTS.values() if c.endswith("downloaded")))
JOBS = tuple(dict.fromkeys(c for c in LISTS.values() if not c.endswith("downloaded")))
JOIN_REQUESTS = {
    "request to join a group": "Asked to join",
    "approve a pending request to join a group": "Let in",
    "reject a pending request to join a group": "Refused",
    "cancel a pending request to join a group": "Cancelled",
    "delete a pending request to join a group": "Request deleted",
}
APP_SYNC = _words(
    {
        "Sync set up": ("add provisioning configuration",),
        "Sync removed": ("delete provisioning configuration",),
        "Sync paused": ("disable/pause provisioning configuration",),
        "Sync started": ("enable/restart provisioning configuration", "enable/start provisioning configuration"),
        "Sync in trouble": ("quarantine",),
        "What's copied changed": ("update attribute mappings or scope",),
        "Sync settings changed": ("update provisioning setting or credentials",),
        "Way in from outside switched on": ("enable application proxy",),
        "Way in from outside switched off": ("disable application proxy",),
        "Connector changed": (
            "register connector",
            "add a connector to connector group",
            *_each_of(("add", "update", "delete"), ("connector group",)),
        ),
        "Certificate changed": ("add application ssl certificate", "delete ssl binding"),
    }
)


def finished(name: str) -> str:
    """A bulk job's name without the words that say it finished. One that only started has no name of its own."""
    return _FINISHED.sub("", norm(name))


def of_kind(events: Iterable[dict], names: dict[str, str], types: dict[str, str]) -> list[Change]:
    """The events ``names`` has words for. The account each was about is its ``subject``, and ``what`` is the rest:
    the package, review, workflow, group or app."""
    out = []
    for event in events:
        change = names.get(finished(event.get("activityDisplayName")))
        if change is None:
            continue
        person = next(iter(_targets(event, "user")), {})
        others = dict.fromkeys(_name(t) for t in _targets(event) if t is not person)
        c = _change(event, person, change, types, what="\n".join(filter(None, others)))
        if c is None:
            continue
        if not person:
            c.subject, c.kind = "", ""
        out.append(c)
    return newest(out)
