"""What a failing check asks of a client, in ordinary words.

A check's own summary says what was found ("1 admin without MFA") and its recommendation says how an engineer
fixes it. Neither helps the person who has to say yes. An ``Ask`` is the same finding as a decision: what would
be done, why it matters to the business, and the one thing the client is asked for. The monthly review, its PDF
and email, and the client's home page lead with these (``summary.decisions``).

Every check that can find something critical or high has one, and a few that often lead a quiet month. Where the
client's other reports hold some of the answer, ``known`` finds it (``known.py``), and the request asks only the rest.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from . import known as facts


@dataclass(frozen=True)
class Ask:
    title: str  # what would be done
    matters: str  # what could happen if it isn't
    request: str  # the one thing the client is asked for
    known: Callable[[facts.Known, object], facts.Answer | None] | None = None  # what we can answer ourselves
    by_design: bool = False  # ``known`` may say that what was found is meant to be that way
    yes_no: bool = False  # the request needs a yes or a no, and nothing else


ASKS = {
    # Signing in
    "admin_mfa": Ask(
        "Give every administrator a second sign-in step (MFA)",
        "Someone who steals one of these passwords could take over your whole Microsoft 365.",
        "Tell us when these people can spare five minutes to set it up.",
    ),
    "admins_ca_mfa": Ask(
        "Require a second sign-in step from every administrator (MFA)",
        "An administrator who isn't covered can sign in with a password alone, even if they've set up a second step.",
        "Let us know you're happy for us to cover them, and of any account that has to stay out.",
        facts.uncovered_admins,
        by_design=True,
    ),
    "mfa_enforced": Ask(
        "Require a second sign-in step from everyone (MFA)",
        "Most break-ins start with a stolen password. A second step stops nearly all of them.",
        "Agree a start date, so we can tell people before it's switched on.",
    ),
    "users_mfa_registered": Ask(
        "Get everyone set up with a second sign-in step (MFA)",
        "Anyone who has their password could set up the second step in their place.",
        "Ask these people to set up the Microsoft Authenticator app this week.",
    ),
    "phone_only_mfa": Ask(
        "Move people from text messages to an app for signing in",
        "Texts and calls can be intercepted, or sent to a phone number somebody has taken over.",
        "Ask these people to set up the Microsoft Authenticator app.",
    ),
    "legacy_auth_blocked": Ask(
        "Switch off old ways of signing in",
        "Old mail apps can't ask for a second sign-in step, so attackers use them to get past it.",
        "Tell us about any old mail app, scanner or system that still signs in to send or read mail.",
    ),
    "device_code_blocked": Ask(
        "Stop people signing in with a code from somebody else",
        "Attackers send a code and ask people to type it on Microsoft's own page, which lets the attacker in.",
        "Tell us about any meeting room screen or tool that asks you to sign in with a code.",
    ),
    "risky_sign_ins": Ask(
        "Check sign-ins that Microsoft thinks are risky",
        "Someone else may have signed in to these accounts.",
        "Ask each person whether the sign-in was theirs, and tell us straight away if it wasn't.",
    ),
    "risky_users": Ask(
        "Check accounts that Microsoft thinks are at risk",
        "Their password may have leaked, or someone else may be using the account.",
        "Tell us who we can speak to, so we can check with each person and reset their password if we need to.",
    ),
    "shared_mailbox_signin": Ask(
        "Block direct sign-in to shared mailboxes",
        "Nobody needs to sign in to these accounts, so nobody would notice if a stranger did.",
        "Tell us if anyone signs in to a shared mailbox with its own password.",
    ),
    "stale_users": Ask(
        "Close accounts that nobody uses",
        "An unused account is a way in that nobody is watching, and it may be costing you a licence.",
        "Tell us which of these people have left, and which accounts to keep.",
    ),
    # Who has control
    "guest_admins": Ask(
        "Take administrator rights away from people outside the organisation",
        "You don't control how another organisation's account is protected, and this one can change your settings.",
        "Tell us whether they still need this access, and what for.",
    ),
    "global_admin_count": Ask(
        "Agree who should have full control of Microsoft 365",
        "Too many people with full control gives an attacker more ways in. Only one risks locking everybody out.",
        "Tell us the two to four people who should keep it.",
        facts.full_control,
    ),
    "cloud_only_admins": Ask(
        "Give administrators a separate account for administration",
        "Today a break-in on your own servers could carry straight over to Microsoft 365.",
        "Let us know you're happy for us to create the separate accounts.",
        yes_no=True,
    ),
    # Nothing here may say who, or whether it's through a group or an app (``checks.identity.admin_routes``).
    "admin_routes": Ask(
        "Close a way for somebody to give themselves administrator rights",
        "Whoever has it, or steals their password, could take over your whole Microsoft 365.",
        "Tell us whether you or a supplier asked for this. If nobody did, we'll close it.",
    ),
    "admin_phishing_resistant": Ask(
        "Give every administrator a passkey, which a fake page can't steal",
        "A fake sign-in page can pass on a password and a code while somebody types them.",
        "Tell us when these people can spare five minutes to set it up.",
    ),
    "directory_sync_running": Ask(
        "Get your own servers and Microsoft 365 back in step",
        "Until then, somebody you close an account for on your servers can still get into their mail and files.",
        "Tell us whether anything on your servers has changed lately.",
    ),
    "domain_federation_changed": Ask(
        "Confirm that a change to how people sign in was planned",
        "If nobody planned it, someone may be able to sign in as any of your people.",
        "Tell us today whether you or a supplier made this change.",
    ),
    "risky_app_permissions": Ask(
        "Decide which outside apps should keep access to your data",
        "These apps can read or change a lot of it, and they stay connected until someone removes them.",
        "Tell us which of them you use. We'll remove the rest.",
        facts.risky_apps,
    ),
    "user_consent": Ask(
        "Have new apps approved before they can read your data",
        "Anyone can connect an app to their mail and files today, and fake apps rely on that.",
        "Tell us who should approve requests for new apps.",
    ),
    # Mail
    "external_forwarding": Ask(
        "Stop mail being forwarded outside the organisation",
        "Forwarding is a common way for an attacker to keep reading mail after a password is changed.",
        "Tell us whether each of these was set up on purpose.",
    ),
    "suspicious_inbox_rules": Ask(
        "Check mailbox rules that hide messages",
        "Attackers use rules like these so nobody sees replies about payments or security alerts.",
        "Ask each mailbox's owner whether they made the rule.",
    ),
    "mail_rule_external_copy": Ask(
        "Check rules that copy your mail to an outside address",
        "Whoever has that address gets your organisation's mail.",
        "Tell us whether each rule is still needed, and who it's for.",
    ),
    "mail_rule_spam_bypass": Ask(
        "Remove rules that let some mail skip the spam filter",
        "Anyone who pretends to be one of these senders gets past the filter too.",
        "Tell us whether any of these senders had trouble reaching you before.",
    ),
    "spam_allowed_domains": Ask(
        "Remove senders that always skip the spam filter",
        "Anyone can pretend to send from these addresses, and their mail would get through.",
        "Tell us whether any of these senders had trouble reaching you before.",
    ),
    "spoof_protection": Ask(
        "Turn on protection against fake senders",
        "Mail that pretends to be from your own people or suppliers can reach inboxes unmarked.",
        "Let us know you're happy for us to switch it on.",
        yes_no=True,
    ),
    "dmarc_policy": Ask(
        "Stop other people sending mail as you",
        "Someone can send convincing mail from your address to your customers and suppliers.",
        "Tell us every service that sends mail for you, such as newsletters, invoices or your website.",
    ),
    "smtp_auth": Ask(
        "Switch off an old way of sending mail",
        "It accepts a password on its own, so a stolen one is enough to send mail as you.",
        "Tell us about any scanner, printer or system that sends mail.",
    ),
    "audit_log": Ask(
        "Turn on the record of who did what",
        "After a break-in or a mistake there would be no record of what was read, changed or deleted.",
        "Let us know you're happy for us to switch it on.",
        yes_no=True,
    ),
    "mailbox_quota": Ask(
        "Make room in mailboxes that are nearly full",
        "A full mailbox stops sending, then stops receiving.",
        "Tell us whether old mail can move to an online archive.",
    ),
    # Files
    "anyone_links": Ask(
        "Close links that open your files to anyone",
        "Whoever has the link can open the file without signing in, however it reached them.",
        "Tell us which of these links are still needed.",
    ),
    "site_guest_full_control": Ask(
        "Take full control of shared sites away from guests",
        "A guest with full control can delete files, and let other people in.",
        "Tell us whether each guest still needs to add or change files.",
    ),
    "site_owners": Ask(
        "Name an owner for every shared site",
        "Nobody is deciding who gets in, or noticing when files should go.",
        "Give us a name for each site.",
    ),
    "sharepoint_storage_space": Ask(
        "Free up space for shared files",
        "When it's full, people can't save files.",
        "Tell us what can be archived or deleted, or whether you'd rather buy more space.",
    ),
    "onedrive_quota": Ask(
        "Make room for people whose file storage is nearly full",
        "When it's full, their files stop saving and syncing.",
        "Ask these people to clear out old files, or tell us to raise their limit.",
    ),
    # Devices
    "device_encryption": Ask(
        "Encrypt every company computer",
        "Anyone who finds or steals one of these could read the files on it.",
        "Tell us if any of these computers has been replaced or lost.",
    ),
    "device_compliance": Ask(
        "Fix devices that don't meet your security rules",
        "These devices can reach your mail and files without the protection you've asked for.",
        "Tell us which of them are still in use.",
        facts.failing_devices,
    ),
    "ca_device_required": Ask(
        "Let only devices you trust reach your mail and files",
        "Today people can sign in from any computer, and nobody knows whether it's safe.",
        "Tell us who works on a device of their own.",
    ),
    "intune_compliance_coverage": Ask(
        "Set security rules for every kind of device you use",
        "Without rules, a phone or computer with no passcode or an old system counts as safe.",
        "Let us know you're happy for us to set them.",
        yes_no=True,
    ),
    "supported_windows": Ask(
        "Update or replace computers on an old version of Windows",
        "They no longer get security fixes, so known weaknesses stay open.",
        "Tell us when we can update them. A few may need replacing.",
    ),
    "antivirus_on": Ask(
        "Get antivirus working on every Windows computer",
        "A computer without working antivirus can let in software that locks or steals your files.",
        "Tell us if you use another antivirus product, and which of these computers are still in use.",
    ),
    "software_attacks": Ask(
        "Install updates that close known ways in",
        "Attackers already have a way to use these weaknesses, and an update that stops it is waiting.",
        "Agree a time when we can update these computers and restart them.",
    ),
    "software_supported": Ask(
        "Replace software its maker no longer supports",
        "It gets no more security fixes, so any new weakness in it stays open.",
        "Tell us who still uses each of these, and what for.",
    ),
    # Azure
    "azure_server_backup": Ask(
        "Back up every server in Azure",
        "If one of these is lost, broken or locked by an attacker, there may be nothing recent to restore.",
        "Tell us if any of these servers is backed up another way, or is no longer needed.",
    ),
    "azure_open_to_internet": Ask(
        "Close servers that anyone on the internet can try to sign in to",
        "Attackers look for these all day, and one guessed password or unpatched weakness lets them in.",
        "Tell us who connects to these servers from outside, so we can give them a safer way in first.",
    ),
    # Alerts and licences
    "defender_alerts": Ask(
        "Deal with open security alerts",
        "Microsoft has seen something suspicious, and nobody has closed it off.",
        "Tell us who we can speak to about the people and devices named.",
    ),
    "subscriptions_lapsing": Ask(
        "Decide which subscriptions to renew",
        "People lose their mail, files or apps when a subscription ends.",
        "Tell us which to renew and which to let go.",
    ),
}
GO_AHEAD = "Let us know you're happy for us to go ahead."  # what's asked for when a check has no words of its own

# The same where the setting is as it should be and somebody got past it all the same (``Finding.seen``): there's
# nothing to agree to, only something to find out.
_THEIRS = "Ask these people whether the sign-ins were theirs, and tell us straight away if one wasn't."
GOT_PAST = {
    "admins_ca_mfa": Ask(
        "Check administrators who got in without a second sign-in step",
        "The rule that asks for one is on, but it didn't count at these sign-ins. Whoever has the password gets in.",
        _THEIRS,
    ),
    "mfa_enforced": Ask(
        "Check sign-ins that got in without a second step",
        "The rule that asks for one is on, but it didn't count at these sign-ins. Whoever has the password gets in.",
        _THEIRS,
    ),
    "legacy_auth_blocked": Ask(
        "Move what still signs in the old way",
        "Old ways of signing in are blocked, but these accounts still get in with one, on a password alone.",
        "Tell us which mail app, scanner or system each of these accounts is for.",
    ),
    "device_code_blocked": Ask(
        "Check sign-ins made with a code",
        "They're blocked, but these got in. Attackers send a code and ask people to type it on Microsoft's own page.",
        _THEIRS,
    ),
    "ca_device_required": Ask(
        "Check sign-ins from devices you don't manage",
        "Only managed devices should get in, but these people signed in from another one.",
        _THEIRS,
    ),
    "user_consent": Ask(
        "Check apps that people connected themselves",
        "New apps should need approval, but these people connected one all the same.",
        "Tell us whether each app is one you use. We'll remove the rest.",
    ),
    "smtp_auth": Ask(
        "Move what still sends mail the old way",
        "It's switched off for everyone else, and it accepts a password on its own.",
        "Tell us which scanner, printer or system each of these accounts is for.",
    ),
    "shared_mailbox_signin": Ask(
        "Check who signed in to a shared mailbox",
        "Nobody should be able to sign in to these accounts directly, and somebody did.",
        "Tell us whether anyone was given the password.",
    ),
}


def ask_for(result) -> Ask | None:
    """What a failing check asks of the client, by what it found."""
    if result.findings and all(f.seen for f in result.findings):
        return GOT_PAST.get(result.key)
    return ASKS.get(result.key)
