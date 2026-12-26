"""Apps and Copilot: who can use each app, who it was given to, and who owns the apps registered here."""

from __future__ import annotations

from .categories import topic

REPORT = "app-people"

opened = topic("app-people").family(
    "Who can use each app", "Which apps anybody here can sign in to.", REPORT, "who-each-app-is-open-to"
)
opened.add(
    "app-access-list", "All", "Who can use each app", "Everyone, or only the people it was given to.",
    words="assignment required access sign in",
)  # fmt: skip
opened.add(
    "app-access-everyone", "Everyone", "Apps everyone here can sign in to",
    "Guests too. Limit the ones that hold anything private.", only={"open-to": "Everyone here"},
    words="assignment not required open unrestricted", also=("guest-access",),
)  # fmt: skip
opened.add(
    "app-access-everyone-risky", "Everyone, high risk", "High-risk apps everyone here can sign in to",
    "Limit these first.", only={"open-to": "Everyone here", "risk": "High"}, show=("risk",),
    words="assignment not required powerful dangerous",
)  # fmt: skip
opened.add(
    "app-access-limited", "Chosen people", "Apps limited to chosen people", "And how many each was given to.",
    only={"open-to": "Only who it's given to"}, words="assignment required restricted",
)  # fmt: skip
opened.add(
    "app-access-nobody", "Given to nobody", "Limited apps given to nobody", "Nobody can sign in to these.",
    only={"open-to": "Only who it's given to", "people": "0", "groups": "0"}, words="unassigned unused",
    also=("waste",),
)  # fmt: skip
opened.add(
    "app-access-no-group", "No group", "Apps given to people one by one",
    "Use a group instead, so leavers lose access by themselves.",
    only={"open-to": "Only who it's given to", "groups": "0"}, least={"people": 1}, sort="-people",
    words="direct assignment",
)  # fmt: skip

given = topic("app-people").family(
    "Who each app was given to", "Each person and group that a limited app lets in.", REPORT,
    "who-each-app-was-given-to",
)  # fmt: skip
given.add(
    "app-given",
    "All",
    "People and groups each app was given to",
    "A row for each.",
    words="assignments assigned access",
)
given.add(
    "app-given-groups", "Groups", "Groups that let people in to apps", "Joining one of these opens the app.",
    only={"person-or-group": "Group"}, words="assignments members",
)  # fmt: skip
given.add(
    "app-given-blocked", "Blocked or gone", "Apps still given to people who left",
    "They can't sign in now. Take them off, in case the account is switched on again.",
    only={"account": ["Blocked", "No longer here"]}, words="leavers disabled offboarding", also=("leavers",),
)  # fmt: skip
given.add(
    "app-given-guests", "Guests", "Apps given to guests", "People outside the company who were let in by name.",
    only={"type": "Guest"}, show=("type",), words="external b2b", also=("guest-access",),
)  # fmt: skip
given.add(
    "app-given-empty", "Empty groups", "Apps given to an empty group", "The group lets nobody in.",
    only={"person-or-group": "Group", "members": "0"}, words="no members unused",
)  # fmt: skip
given.add(
    "app-given-new", "New", "Apps given to somebody in the last 30 days", "Did you expect each one?",
    age={"since": "lt30"}, sort="-since", words="recent assigned added",
)  # fmt: skip

owned = topic("app-registrations").family(
    "Who owns each app", "Who can change the apps registered here.", REPORT, "who-owns-each-app",
    also=("app-people",),
)  # fmt: skip
owned.add(
    "app-owned", "All", "Apps registered here and their owners", "An owner can do everything the app can.",
    words="owner responsible contact",
)  # fmt: skip
owned.add(
    "app-owned-nobody", "Nobody", "Apps registered here that nobody owns", "When one breaks, who do you ask?",
    only={"owner": "Nobody"}, words="ownerless orphan no owner",
)  # fmt: skip
owned.add(
    "app-owned-left", "Owner left", "Apps whose owner is blocked or gone", "Give each one a new owner.",
    only={"account": ["Blocked", "No longer here"]}, words="leavers orphan handover offboarding", also=("leavers",),
)  # fmt: skip
owned.add(
    "app-owned-guests", "Owned by a guest", "Apps owned by a guest",
    "Somebody outside the company can change what the app does.", only={"type": "Guest"}, show=("type",),
    words="external b2b supplier", also=("guest-access",),
)  # fmt: skip
owned.add(
    "app-owned-powerful", "High risk", "Who owns the most powerful apps",
    "Look after these accounts as you would an admin's.",
    only={"risk": "High"}, but={"owner": ["Nobody", "Not read"]}, words="privileged admin takeover",
    also=("ways-to-admin",),
)  # fmt: skip
owned.add(
    "app-owned-not-admins", "Not an admin", "Powerful apps owned by somebody who isn't an admin",
    "They can do more through the app than with their own account.",
    only={"risk": "High", "admin": "No"}, show=("admin",), words="privileged hidden route escalation",
    also=("ways-to-admin",),
)  # fmt: skip
owned.add(
    "app-owned-single", "Only one owner", "Apps with only one owner", "Add a second before that person leaves.",
    only={"owners": "1"}, show=("owners",), words="single backup",
)  # fmt: skip

owners = topic("app-registrations").family(
    "App owners", "Everybody who owns an app registered here.", REPORT, "app-owners", also=("app-people",)
)
owners.add("app-owners", "All", "People who own apps", "And how many each has.", words="owner list responsible")
owners.add(
    "app-owners-several", "Several apps", "People who own three apps or more",
    "Before they leave, somebody has to take all of these over.", least={"apps": 3}, sort="-apps",
    words="many handover",
)  # fmt: skip
owners.add(
    "app-owners-left", "Left", "App owners who left", "Give their apps to somebody else.",
    only={"account": ["Blocked", "No longer here"]}, words="leavers blocked handover offboarding", also=("leavers",),
)  # fmt: skip
