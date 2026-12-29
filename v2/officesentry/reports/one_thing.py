"""One person, mailbox, site, group or computer for whoever runs the business: each thing that needs attention on its
page (``object_page.Attention``), as what we'd do about it and why. Its page keeps the exact words."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .papers.model import Ask


@dataclass(frozen=True)
class Plain:
    """``found`` is looked for in "area: what". The rest are in the owner's words, with what it found as {name}."""

    found: str
    title: str
    why: str
    short: str = ""  # what's wrong, in a sentence, for the cover and the list
    you: str = ""


STOLEN = "If they didn't do it themselves, somebody else has been in the account, and we'd treat it as stolen."
SECOND = "A second step is a tap or a code on a phone. It stops nearly everybody who only has the password."

PLAIN = tuple(
    Plain(*x)
    for x in (
        (
            r"rates this account|at risk in Entra|Entra ID rated the sign-in",
            "Check nobody else has been signing in",
            "Microsoft saw sign-ins that don't look like this person. We'd change the password and sign them out "
            "everywhere until we know.",
            "Microsoft thinks somebody else may have the password.",
            "Ask them whether anything odd has happened to their account.",
        ),
        (
            r"forwards all mail to|[Aa]ll mail is forwarded|Mailbox forwarding to",
            "Stop the mail being sent outside",
            f"Every message that arrives is sent on to an address outside the company. {STOLEN}",
            "Every message that arrives is being sent to an address outside the company.",
            "Ask them whether they set this up, and why.",
        ),
        (
            r"[Ii]nbox rule.*(Moves|[Dd]eletes|hide|blank|[Mm]arks)|Inbox rules hide",
            "Remove a rule that hides mail",
            "A rule moves messages out of sight as they arrive. People who break in do this, so that nobody sees the "
            f"replies about an invoice. {STOLEN}",
            "A rule hides some messages as they arrive.",
            "Ask them whether they made it.",
        ),
        (
            r"[Ii]nbox rule.*([Ff]orward|[Rr]edirect)",
            "Remove a rule that sends mail outside",
            "A rule passes messages to an address outside the company. Work mail in a private mailbox is out of our "
            "sight, and stays there when somebody leaves.",
            "A rule passes messages to an address outside the company.",
            "Ask them whether they still need it.",
        ),
        (
            r"[Ii]nbox rule",
            "Check a rule in the mailbox",
            f"A rule there does something people who break in like to do. {STOLEN}",
            "A rule in the mailbox needs checking.",
            "Ask them whether they made it.",
        ),
        (
            r"known weakness|known attack",
            "Update the programs on {device}",
            "Some of them have a fault that criminals already use to get in. The update closes it.",
            "A computer has programs with faults that criminals already use.",
            "Leave the computer on, and connected, for an evening.",
        ),
        (
            r"[Aa]nyone links?|anyone who has the link|anyone with the link|links anyone can open",
            "Close the links that anybody can open",
            "Whoever has one of these links can open the file without signing in, and links get passed on. We'd share "
            "it with named people instead.",
            "Files can be opened by anybody who gets hold of the link.",
            "Tell us which of them still have to be public.",
        ),
        (
            r"[Ss]ign-in is blocked.*(admin|holds [A-Z]|still administers)",
            "Take away administrator rights",
            "The account is switched off, but would get them back if anybody switched it on again.",
            "An account that's switched off still has administrator rights.",
        ),
        (
            r"another organisation holds|outside the organisation hold admin",
            "Check who outside has administrator rights",
            "Somebody else's company decides how that account is protected.",
            "Somebody from outside has administrator rights.",
            "Tell us whether they still work with you.",
        ),
        (
            r"holds? .*admin|makes them an admin|give themselves admin|Could end up with",
            "Give administrator rights to fewer people",
            "Whoever has them can change or read almost anything. The fewer accounts do, the fewer can do that damage.",
            "More people can become an administrator than should.",
        ),
        (
            r"[Ss]igned in with only a password|MFA isn't required|Not required|Not covered|isn't asked for MFA",
            "Always ask for a second step",
            f"They've been let in with only a password. {SECOND}",
            "They can still be let in with only a password.",
        ),
        (
            r"not set up|haven't set up MFA|No MFA",
            "Set up a second step for signing in",
            f"{SECOND} Until it's set up, whoever has the password can do it in their place.",
            "There's no second step set up for signing in yet.",
            "Set five minutes aside with their phone at hand.",
        ),
        (
            r"legacy|SMTP AUTH|[Oo]ld ways? (of|to)",
            "Switch off old email programs",
            "They never ask for a second step, so a stolen password is all it takes.",
            "Old email programs can still get in with only a password.",
            "Tell us if a scanner or an old system sends mail from here.",
        ),
        (
            r"phishing-resistant|methods that can be phished|SMS|text or call",
            "Use a stronger second step",
            "Codes and prompts can be talked out of somebody. A passkey or a security key can't be.",
            "The second step in use can be talked out of somebody.",
        ),
        (
            r"failed sign-in",
            "Find out who keeps guessing the password",
            "It may be an old phone with the last password, or somebody trying their luck.",
            "Somebody, or something, keeps trying the wrong password.",
        ),
        (
            r"rarely signs in from",
            "Check where they were",
            "They signed in from a country your company hardly ever signs in from.",
            "They signed in from an unusual country.",
            "Ask them whether they were travelling.",
        ),
        (
            r"[Ss]ign-in is blocked but the account still holds .*licence|Disabled accounts still hold",
            "Stop paying for an account nobody uses",
            "The account is switched off, but its licences are still being paid for.",
            "An account that's switched off still has paid licences.",
        ),
        (
            r"No sign-in for",
            "Close the account if they've left",
            "Nobody has signed in with it for three months or more. An account nobody watches is an easy way in, and "
            "its licences cost money.",
            "Nobody has used the account for three months or more.",
            "Tell us whether they've left, or are away.",
        ),
        (
            r"[Nn]ever signed in",
            "Close an account nobody has used",
            "It was made, and never signed in to.",
            "Nobody has ever used the account.",
            "Tell us whether somebody is about to start.",
        ),
        (
            r"never accepted",
            "Remove an invitation nobody took up",
            "It can go. We'd ask them again if they're needed.",
            "An invitation was never accepted.",
        ),
        (
            r"% full|nearly full|of its .* limit|of [\d.]+ [GT]B \(\d+%\)",
            "Make some room",
            "When it's full it stops taking anything new.",
            "It's nearly full.",
        ),
        (
            r"storage is filling up|biggest sites",
            "Tidy up one of your largest sites",
            "Your file storage is filling up, and this site has a large part of it. Old versions and deleted files "
            "are the first to go.",
            "Your file storage is filling up, and this is one of its largest sites.",
            "Tell us what has to be kept, and for how long.",
        ),
        (
            r"[Oo]lder versions of files",
            "Keep fewer old versions of files",
            "Each time a file is saved the last one is kept too, and that adds up.",
            "Old versions of files take up a lot of its room.",
        ),
        (
            r"no active owner|nobody active|has no owner|No owner|Only leavers own|fewer than two owners",
            "Find it a new owner",
            "Nobody who still works here decides who may join, or notices when it's no longer needed.",
            "Nobody who can sign in looks after it.",
            "Tell us who should look after it.",
        ),
        (
            r"blocked manager|whose sign-in is blocked",
            "Say who they report to now",
            "Their manager's account is switched off, so requests that need a manager go to nobody.",
            "Their manager's account is switched off.",
            "Tell us who their manager is.",
        ),
        (
            r"can (open|send|read)|[Ff]ull access|send as|other mailbox",
            "Check who else can open the mailbox",
            "Access like this is given for a holiday and forgotten.",
            "Somebody else can open the mailbox, or send mail from it.",
            "Tell us who still needs it.",
        ),
        (
            r"sharing links? for named|named people outside|people? outside the|People outside can edit",
            "Check who outside can open the files",
            "Some files are shared with people at other companies. We'd end what's no longer needed.",
            "People at other companies can open some of the files.",
            "Tell us which of them you still work with.",
        ),
        (
            r"[Aa]ntivirus",
            "Get the antivirus working",
            "Without it, nothing stops a bad attachment once it's opened.",
            "Antivirus isn't doing its job.",
        ),
        (
            r"encrypt|BitLocker",
            "Lock the disk",
            "If the computer is lost, whoever finds it could read everything on it.",
            "The disk isn't locked, so whoever finds the computer could read it.",
        ),
        (
            r"updates for .* ended|end of support|support ended|security updates",
            "Move to a version of Windows that gets updates",
            "Microsoft no longer mends the faults found in this one.",
            "Its Windows no longer gets security updates.",
        ),
        (
            r"[Nn]ot compliant|doesn't meet|don't meet|checking in with Intune|contact with Intune",
            "Bring the computer back in line",
            "It breaks one of the rules we set for your computers, so we can't rely on it being safe.",
            "The computer breaks one of the rules set for it.",
            "Turn it on and connect it, if it has been in a drawer.",
        ),
        (
            r"[Nn]ot seen for more|probably gone",
            "Remove a computer that has gone",
            "Nobody has used it for a long time. If it was lost, its access should go too.",
            "Nobody has used the computer for a long time.",
            "Tell us whether you still have it.",
        ),
        (
            r"Due to be replaced",
            "Plan to replace the computer",
            "It's at the age where they slow down and break.",
            "The computer is due to be replaced.",
        ),
        (
            r"already included in|assigned directly and by|usage location|suspended subscription|was not assigned|"
            r"partly works",
            "Tidy up the licences",
            "Something about how they were given out would trip up the next change.",
            "The licences aren't set up tidily.",
        ),
        (r"Saves? .* a month", "Move to a cheaper licence", "They don't use what the dearer one adds."),
        (
            r"[Nn]obody has used the site|No mail in|Nobody is a member",
            "Archive it, if nobody needs it",
            "Nobody has used it for a long time, and whoever could open it still can.",
            "Nobody has used it for a long time.",
            "Tell us whether anybody would miss it.",
        ),
    )
)
# Says that something else on the list matters, not what it is.
HOLLOW = re.compile(r"People to look at first|look at first$|couldn't be checked, so nothing", re.I)
RULE = re.compile(r'^(Inbox rule )?".*"(?=:| forwards )', re.I)  # a rule's name: whoever made it chose the words
DEVICE = re.compile(r"\b([A-Z][A-Z0-9]+(?:-[A-Z0-9]+)+)\b")


def plain(what: str, area: str = "") -> Plain | None:
    """The owner's words for one thing, or None when there are none yet."""
    what = RULE.sub(r"\1", what)
    line = f"{area}: {what}"
    # What was found says more than the check's own name, which can be about somebody else's problem as well.
    found = next((p for p in PLAIN if re.search(p.found, what)), None)
    found = found or next((p for p in PLAIN if re.search(p.found, line)), None)
    if found and "{device}" in found.title:
        named = DEVICE.search(what)
        return Plain(
            found.found,
            found.title.format(device=named[1] if named else "this computer"),
            found.why,
            found.short,
            found.you,
        )
    return found


def asks(todo: list[dict]) -> tuple[list[Ask], list[str]]:
    """What we'd do about each thing, once however many there are of it, in the order they're listed; and what's wrong,
    in a sentence each."""
    out, short = [], []
    for x in todo:
        what, area = str(x["What"]), str(x["Area"])
        if HOLLOW.search(area) or HOLLOW.search(RULE.sub("", what)):
            continue
        if p := plain(what, area):
            made, said = Ask(p.title, p.why, p.you), p.short or p.why
        else:
            first, _, rest = what.partition(". ")
            made, said = Ask(first.rstrip("."), rest), f"{first.rstrip('.')}."
        if made.title not in [a.title for a in out]:
            out.append(made)
            short.append(said)
    return out, short
