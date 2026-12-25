"""The note Office Sentry comes with for each change Microsoft has dated (``change_plan.py``): a few plain sentences for
a client who doesn't work in IT, saying what happens, when, and what the MSP will do. Staff can change the wording.

``{client}``, ``{affects}`` and ``{date}`` are filled in for each client (``change_plan.note``). Only say here what the
page behind the change says (``deadlines.Deadline.source``).
"""

from __future__ import annotations

from .deadlines import Deadline

CLOSE = "Reply to this email if you have any questions."

# What's changing, what happens on the day and what we'll do, by ``Deadline.key``.
SAID: dict[str, tuple[str, str, str]] = {
    "member-of": (
        "Microsoft has stopped updating some of the groups that fill themselves in Microsoft 365.",
        "Each of these groups keeps the members it had on that day. New starters aren't added, and people who leave "
        "aren't taken out.",
        "We'll change how each group works so it keeps itself up to date again, and check who is in it now.",
    ),
    "standalone-plans": (
        "Microsoft is retiring the SharePoint and OneDrive plans that are sold on their own.",
        "You can use your plan until its current term ends, but it can't be renewed.",
        "Before then we'll suggest a Microsoft 365 plan that includes SharePoint and OneDrive, and move you to it.",
    ),
    "onedrive-limits": (
        "Microsoft gave some people more OneDrive storage than their licence allows, and is taking it back.",
        "Anyone storing more than their licence allows can still open, download and delete their files, but can't "
        "change them or add new ones.",
        "We'll help each person move or delete what they don't need, or give them more storage where they need it.",
    ),
    "copilot-charges": (
        "Microsoft is changing how some Microsoft 365 Copilot Business features are paid for.",
        "When new Copilot Business licences are bought, Microsoft switches on extra charges for some advanced "
        "features. You only pay if people use them, up to a monthly limit. Everyday Copilot stays included.",
        "We'll check whether these charges are on for you, and agree a limit with you or turn them off.",
    ),
    "smtp-auth": (
        "Microsoft is switching off sending email with only a username and password.",
        "Printers, scanners and apps that send email this way stop sending.",
        "We'll find each one and move it to a way of sending that carries on working.",
    ),
    "text-codes": (
        "Microsoft is stopping sign-in codes sent by text message or phone call.",
        "Anyone who has no other way to prove who they are has to set up a passkey before they can sign in.",
        "We'll help each person set up the Microsoft Authenticator app or a passkey before that day.",
    ),
    "text-codes-later": (
        "Microsoft is stopping sign-in codes sent by text message or phone call to administrators and guests.",
        "Anyone who has no other way to prove who they are has to set up a passkey before they can sign in.",
        "We'll help each person set up the Microsoft Authenticator app or a passkey before that day.",
    ),
    "security-questions": (
        "Microsoft is removing security questions as a way to reset a password.",
        "People can no longer reset their own password by answering questions.",
        "We'll help each person set up another way, such as the Microsoft Authenticator app.",
    ),
    "ews": (
        "Microsoft is switching off an older way for apps to read mail, calendars and contacts.",
        "Apps that still use it stop working with your email and calendars.",
        "We'll ask the supplier of each app for a version that works after that, and plan the update with you.",
    ),
    "connect-sync": (
        "Microsoft is switching off older versions of the software that copies your accounts to Microsoft 365.",
        "If yours isn't up to date by then, new accounts and password changes stop reaching Microsoft 365.",
        "We'll check the version on your server and update it.",
    ),
    "custom-controls": (
        "Microsoft is changing how another company's sign-in check works with Microsoft 365.",
        "The older way of connecting the two is retired, so sign-ins that rely on it need the newer way.",
        "We'll move your sign-in rules to the newer way and test them with you first.",
    ),
    "windows": (
        "Microsoft is ending security updates for an older version of Windows 11.",
        "Computers left on it still work, but no longer get security fixes. A few editions get updates for longer.",
        "We'll check each computer and update the ones that need it to a newer version of Windows 11.",
    ),
    "targeted-release": (
        "Microsoft is removing the setting that gives some people new Microsoft 365 features early.",
        "Everyone gets new features at the same time.",
        "We'll check whether you use this setting, and agree with you how to try new features another way.",
    ),
    "windows-server-2016": (
        "Microsoft is ending support for Windows Server 2016.",
        "Servers still on it keep running, but no longer get security updates unless they're paid for.",
        "We'll check whether you have any, and plan moving them to a newer version with you.",
    ),
    "to-do": (
        "Microsoft is retiring the Microsoft To Do apps. Microsoft Planner takes their place.",
        "The To Do apps stop working, and tasks in them aren't moved to Planner for you.",
        "We'll help anyone who uses To Do to move the tasks they need to Planner before then.",
    ),
    "remote-event-receivers": (
        "Microsoft is switching off an older way for custom SharePoint tools to react to changes.",
        "Custom tools and workflows that rely on it stop reacting when something changes in SharePoint.",
        "We'll find out whether any of your custom SharePoint tools use it, and plan replacing it with you.",
    ),
    "dataverse-for-teams": (
        "Microsoft is retiring Dataverse for Teams, which some apps made inside Microsoft Teams keep their data in.",
        "Those apps stop working, and Microsoft deletes them and their data some weeks later.",
        "We'll check whether you have any, and move the ones you need before then.",
    ),
}


def default(d: Deadline) -> str:
    """The note Office Sentry comes with for a change."""
    if d.key.startswith("azure:"):
        what = f"Microsoft is retiring {d.title.removesuffix(' in Azure')}, a service in Azure."
        happens = "Anything that still uses it stops working, or is no longer supported."
        ours = "We'll move what uses it to what Microsoft offers instead, and agree a time with you first."
    else:
        what, happens, ours = SAID[d.key]
    return (
        f"Hello,\n\n{what}\n\nWhen: {{date}}\n\nWhat happens: {happens}\n\n{{affects}}\n\n"
        f"What we'll do: {ours}\n\n{CLOSE}"
    )
