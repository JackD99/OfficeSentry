# Alerts

Office Sentry tells your team in Microsoft Teams, in Slack, by webhook or by email when something needs somebody. For a
ticket instead, see [Ticketing](ticketing.md).

## Set them up

1. In Teams, make a workflow that posts to a channel when a webhook request is received, or make an incoming webhook in Slack. Copy
   its address.
2. Open **Settings → Alerts**, choose the kind, paste the address and save.
3. Send a test message.
4. Tick what to hear about.

The address and the signing secret are stored encrypted. Only `https` addresses on the public internet are called, unless you set
`OFFICESENTRY_ALLOW_PRIVATE_WEBHOOKS=1`.

## What you can hear about

| Alert | When |
|---|---|
| **New findings** | A client gets new findings at or above the severity you choose. One message a client for each collection |
| **A failing collection** | A data source that worked last time fails, and if you like, when it works again |
| **A client's report is ready** | A short summary, with a link to the report history. Never the files |
| **Changes in a client's tenant** | Somebody is given an admin role, a Conditional Access policy is deleted, turned off or set to report-only, security defaults are turned off, a sign-in method is removed from an admin, a secret or certificate is added to an app, or an app is given powerful access |
| **Files and mailboxes** | While the [audit log](audit-log-addon.md#alerts-through-the-day) is read: mail forwarding, rules that forward or delete mail, 100 or more files deleted in an hour, an admin opening someone else's mailbox, auditing turned off, a mailbox export, or malware in a file |
| **Problems with Office Sentry** | The worker stops, a backup fails, the disk is nearly full or most clients fail to collect |

- **A client's first collection never alerts** about what was there before.
- Each change is posted once, with who made it and when. Replacing one of the certificates Office Sentry signs in with isn't an
  alert. Anybody else's added to its app is.
- Admin changes, risky users and Defender alerts are [read through the day](reading-microsoft-365.md#how-often-clients-are-read), so
  you usually hear within half an hour.
- [Our own checks](standards-and-checks.md#our-own-checks) come in a message of their own that says "our own check".

## By email

New findings have [alert emails](sending-reports.md#emails-for-your-team) of their own, for one client or all of them. For
the rest, tick **Email changes in a client's tenant to the team contacts too** under *Settings → Alerts*. That sends one email a
client for each collection, with or without a webhook. While the audit log is read, it covers files and mailboxes too.

Problems with Office Sentry are emailed to the team contacts once *Email delivery* is set up.

## One client, or a group

A client can have its own alerts, under its **Settings → Defaults and overrides**
([Defaults and overrides](client-overrides.md)).

## What a Generic JSON alert holds

With *Generic JSON* chosen under *Settings → Alerts*, each alert is a `POST` with a body like this one:

```json
{
  "event": "findings.new",
  "title": "Contoso Ltd: 1 new finding",
  "text": "Office Sentry found 1 new or returning issue.",
  "url": "https://portal.example.com/tenants/12",
  "severity": "critical",
  "key": "findings.new:12:5d41402abc4b2a76",
  "resolves": false,
  "sent_at": "2027-01-14T03:12:09Z",
  "tenant": {
    "id": 12,
    "name": "Contoso Ltd",
    "tenant_ref": "contoso.onmicrosoft.com",
    "url": "https://portal.example.com/tenants/12"
  },
  "findings": [
    {
      "id": 4821,
      "check": "admin_mfa",
      "check_title": "Every admin has MFA registered",
      "problem": "Admins haven't set up MFA",
      "severity": "critical",
      "subject": "ann@contoso.com",
      "detail": "Global Administrator with no MFA method registered.",
      "first_seen": "2027-01-14T03:11:52Z",
      "reopened": false
    }
  ],
  "findings_total": 1,
  "findings_more": 0
}
```

| `event` | When | What else it carries |
|---|---|---|
| `findings.new` | A check found something new | `findings`, as above |
| `collection.failed` | A data source couldn't be collected | `collector`, `run_id` and `error` |
| `collection.recovered` | It works again | `collector` and `run_id` |
| `activity.changes` | Somebody made a change you asked to hear about | `changes`: who, what, when and from where |

- **`key`** is the same each time an alert is about the same problem, and when one is sent twice. **`resolves`** is true when
  the alert says that problem is over, so a ticket tool can close what the same `key` opened.
- **`problem`** says what's wrong, for a list people read. **`check_title`** is the same check's good name, how things
  should be, and stays as it was.
- **`tenant`** is `null` when the alert is about Office Sentry itself, such as a failed backup. Those events start `system.`, and
  the test message from *Settings → Alerts* is `test`.
- An alert lists 100 items at most. `findings_total` says how many there are, and `findings_more` how many aren't shown.
  For `activity.changes` they're `changes_total` and `changes_more`.
- Names and details come from your clients' Microsoft 365, where anyone may have written them. Treat them as text, not as
  HTML or a command.
- New events and fields can be added, so let your receiver ignore what it doesn't know. Answer with a 2xx
  within 10 seconds.
- A finding of [one of our own checks](standards-and-checks.md#our-own-checks) comes in a message of its own. It has
  `own_finding` where a built-in one has `id`, `check` is `own:` and the check's number, and its `problem` ends "(our own check)".
- "A client's report is ready" carries the numbers in its summary as `figures`.

## Signed webhooks

With a signing secret saved under *Settings → Alerts*, every webhook request
carries three headers, so your own receiver can tell it came from Office
Sentry and isn't a copy of an earlier one sent again:

- `X-OfficeSentry-Timestamp`: when it was sent, in seconds since 1970 (UTC).
- `X-OfficeSentry-Signature`: `v1=` and the hex HMAC-SHA256, with the secret
  as the key, of the timestamp, a full stop (`.`) and the request body exactly
  as received.
- `X-OfficeSentry-Key-Id`: the first 8 hex characters of the SHA-256 of the
  secret. To change the secret, let the receiver accept both secrets, picking
  the one whose key id matches, then save the new one in Office Sentry and
  remove the old one from the receiver.

Use a long random secret: Office Sentry refuses one shorter than 16
characters, since anyone who sees one signed request could find a short secret
by trying them all, then sign requests of their own. `openssl rand -hex 32`
makes a good one.

Refuse a request whose signature doesn't match or whose timestamp is more than
five minutes from your clock. In Python:

```python
import hashlib, hmac, time


def genuine(headers, body: bytes, secret: str) -> bool:
    stamp = headers.get("X-OfficeSentry-Timestamp", "")
    if not stamp.isdigit() or abs(time.time() - int(stamp)) > 300:
        return False
    mac = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(headers.get("X-OfficeSentry-Signature", ""), "v1=" + mac)
```

Before 2.2.0 the signature was `sha256=` and the HMAC of the body alone, with
no timestamp, so a copied request could be sent again.
