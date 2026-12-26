"""Apps and Copilot: how people sign in to each app, who hears before a certificate ends, and what the apps registered
here ask for."""

from __future__ import annotations

from .categories import topic

REPORT, REGISTERED = "app-sign-on", "app-registration-details"

ways = topic("connected-apps").family(
    "How people sign in", "What each app uses to let people in.", REPORT, "how-people-sign-in"
)
ways.add(
    "app-sign-on", "All", "How people sign in to each app", "SAML, Microsoft sign-in or a kept password.",
    count="how-people-sign-in", words="sso single sign-on saml oidc openid connect enterprise applications method",
)  # fmt: skip
ways.add(
    "app-sign-on-password", "Kept passwords", "Apps that sign people in with a kept password",
    "Often one password many people share. Move the app to SAML or Microsoft sign-in if it can.",
    only={"how-people-sign-in": "A password Microsoft keeps"},
    words="password-based single sign-on sso shared vault credentials",
)  # fmt: skip
ways.add(
    "app-sign-on-blocked", "Blocked", "Apps Microsoft has blocked",
    "Microsoft says they broke its rules. Remove each one, and check what it could reach.",
    only={"blocked-by-microsoft": "Yes"}, words="malicious disabled violation services agreement phishing",
)  # fmt: skip
ways.add(
    "app-sign-on-hidden", "Hidden", "Apps hidden from people",
    "Nobody sees these on their My Apps page. Right for apps that work behind the scenes.",
    only={"hidden-from-people": "Yes"}, words="my apps visible hideapp office 365 launcher",
)  # fmt: skip

told = topic("app-secrets").family(
    "Before a sign-in certificate ends", "Which is in use, and who Microsoft emails.", "app-certificates",
    "who-hears-about-each-certificate",
)  # fmt: skip
told.add(
    "certificates-in-use-ending", "In use, ending", "Certificates in use that end within 60 days",
    "Agree a time with the app's supplier. Both sides have to change at once.",
    only={"state": "Working", "in-use": "Yes"}, most={"days-left": 60}, sort="days-left",
    words="saml sso signing certificate expiry renew active", also=("renewals",),
)  # fmt: skip
told.add(
    "certificates-nobody-told", "Nobody told", "Sign-in certificates nobody will hear about",
    "Nobody is emailed, or only a blocked account is. Add an address somebody reads.",
    only={"state": "Working", "somebody-hears": ["Nobody", "Only a blocked account"]}, sort="ends",
    words="saml notification email address expiry left leaver",
)  # fmt: skip
told.add(
    "certificates-spare", "Not in use", "Sign-in certificates that aren't in use",
    "A new one waiting its turn, or an old one to delete.", only={"in-use": "No"}, sort="ends",
    words="saml inactive old spare rollover",
)  # fmt: skip

asks = topic("app-registrations").family(
    "What registered apps ask for", "Each permission beside what was agreed.", REGISTERED, "asked-for-and-agreed"
)
asks.add(
    "registration-asks-not-agreed", "Not agreed", "Permissions apps ask for that nobody agreed to",
    "Part of the app may not work. Agree to it, or take it out of the app.",
    only={"asked-for": "Yes", "agreed-for": "Nobody"}, but={"reaches": "Signing in"},
    words="admin consent pending required granted api permissions",
)  # fmt: skip
asks.add(
    "registration-extra", "Not asked for", "Permissions apps have but don't ask for",
    "Left from an older version, or added by hand. Take away what isn't needed.",
    only={"asked-for": "No"}, but={"reaches": "Signing in"}, sort="app",
    words="excess leftover granted not requested other permissions",
)  # fmt: skip

addresses = topic("app-registrations").family(
    "Sign-in addresses", "Where registered apps send people after signing in.", REGISTERED, "sign-in-addresses"
)
addresses.add(
    "registration-addresses", "All", "Sign-in addresses of registered apps", "Every place an app may send somebody.",
    words="redirect uri uris reply url urls callback",
)  # fmt: skip
addresses.add(
    "registration-addresses-check", "To check", "Sign-in addresses to check",
    "Not encrypted, too wide, a developer's own computer, or an Azure name somebody else could take.",
    but={"check": ""}, words="redirect uri http wildcard localhost dangling subdomain takeover azurewebsites",
)  # fmt: skip

old = topic("app-registrations").family(
    "Older ways in", "Settings a newer app doesn't need.", REGISTERED, "older-ways-in"
)
old.add(
    "registration-implicit", "Access in the address", "Apps that still send access in a web address",
    "An old way that's easier to steal. Ask whoever made the app if it can be switched off.",
    only={"sends-access-in-the-address": "Yes"}, words="implicit grant flow access token oauth",
)  # fmt: skip
old.add(
    "registration-public", "Device sign-in", "Registered apps a device can sign in to alone",
    "Used to trick people into signing in a stranger's device. Switch it off where it isn't needed.",
    only={"lets-a-device-sign-in-alone": "Yes"}, words="public client flow device code ropc native",
)  # fmt: skip
