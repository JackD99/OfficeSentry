# The Defender app

The *Software weaknesses* report reads Microsoft Defender for Endpoint: the software on each device, its known
weaknesses and the updates that fix them. It uses an app of its own at Microsoft, which only clients who have it are asked to
approve.

## Why it's a separate app

Microsoft's approval page is all or nothing: it asks for everything an app lists. In a tenant that has never had
Defender for Endpoint it refuses the whole approval (error AADSTS650052). In the main app, Defender's permissions would
stop those clients approving anything, so they're apart. A client you don't ask, or who doesn't approve, keeps every
other report.

## What you need

- A client with **Defender for Business** (Microsoft 365 Business Premium includes it) or **Defender for Endpoint Plan 2**
  (Microsoft 365 E5 includes it). Defender for Endpoint Plan 1 doesn't have this data.
- Defender for Endpoint in **your own** tenant too, because Microsoft only lets you add its permissions to an app where
  it's there. If your tenant has a licence for it but the app can't be created, open **security.microsoft.com** there
  once, choose **Assets → Devices**, and try again later.
- Commercial, GCC, GCC High or DoD. Microsoft doesn't offer it in China (21Vianet).

## Create the app

On a new install there's nothing to do: the sign-in that connects Office Sentry to Microsoft creates this app too. If you
updated from 2.30 or earlier, do this once:

1. Open **Settings → What's collected**.
2. Press **Sign in to Microsoft** and enter the code shown, as someone who can create app registrations in your tenant.
3. Office Sentry creates **Office Sentry for Defender (read-only)** with a certificate of its own, and the
   [audit log](audit-log-addon.md)'s app if that's missing.

**Never add its permissions to the main app.** The main app doesn't use them, and a client without Defender for Endpoint
couldn't approve it any more. If they're there, *Settings → App connection* offers **Take it off**: sign in to Microsoft once
and Office Sentry removes them from the app in your own tenant. A client that already granted them has nothing to do: they
only read, and nothing uses them there.

If your Conditional Access blocks device sign-in, follow **Defender for Endpoint** on the same page and open **Create the app by hand instead**. Its
certificate is replaced on **App connection**, like the main app's.

## Ask a client

Office Sentry only asks clients who have a licence for it. It learns that from a client's first nightly reading, so a new
client is asked after that.

1. Open the client, then **Settings → What's collected**. **Still to approve** has one link for everything they haven't
   approved yet.
2. Send the message to their Global Administrator and press **Mark as sent**.
3. They open the link and press **Accept**, once for each app. There's no role to assign.
4. Office Sentry signs in to confirm, and reads Defender that night and every night after.

| It says | What it means |
|---|---|
| Not asked | Nobody has sent this client the link. |
| Sent | Waiting for the client. Office Sentry checks every hour. |
| Confirming | They came back saying they approved, and Office Sentry is signing in to check. |
| Approved | Microsoft says they granted every permission. |
| Partly approved | One or more permissions are missing. Send the link again. |
| Removed | They deleted or disabled the app. Send the link again if they want the report back. |

Office Sentry checks an approved client again once a week.

## What it reads

Four permissions on *WindowsDefenderATP*, all to read. It never reads files, emails or browsing history, and can't
change anything.

| Permission | What it reads |
|---|---|
| `Machine.Read.All` | The devices in Defender for Endpoint. |
| `Software.Read.All` | The software on each device, and when support for it ends. |
| `Vulnerability.Read.All` | Known weaknesses in that software. |
| `SecurityRecommendation.Read.All` | What Defender recommends updating. |

## Stop using it

There's no switch for one client in Office Sentry: the client takes the app away.

A Global Administrator of the client deletes **Office Sentry for Defender (read-only)** under *Enterprise applications*
in the Microsoft Entra admin centre. Their other reports carry on.
