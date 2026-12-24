# The Defender app

The *Software weaknesses* report reads Microsoft Defender for Endpoint: the software on each device, its known
weaknesses and the updates that fix them. It uses a second app that you only send to the clients that have it.

## Why it's a second app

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

1. Open **Settings → Defender for Endpoint** (or go to `/admin/defender`).
2. Press **Sign in to Microsoft** and enter the code shown, as someone who can create app registrations in your tenant.
3. Office Sentry creates **Office Sentry for Defender (read-only)** with a certificate of its own.

<!-- since 2.14.0 -->
**Never add its permissions to the main app.** The main app doesn't use them, and a client without Defender for Endpoint
couldn't approve it any more. If they're there, the client's *Settings* tab says so. Set up this app first if you want the
report, then take them off the main app, in your own tenant and in each client that granted them.
<!-- /since -->

If your Conditional Access blocks device sign-in, open **Create the app by hand instead** on the same page. Its
certificate is replaced on **App connection**, like the main app's.

## Ask a client

1. On **Settings → Defender for Endpoint**, *Has a licence for it* says which clients have one.
2. Open the client. Copy the message, send it to their Global Administrator and press **Mark as sent**.
3. They open the link and press **Accept**. There's no role to assign.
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

A Global Administrator of the client deletes **Office Sentry for Defender (read-only)** under *Enterprise applications*
in the Microsoft Entra admin centre. Their other reports carry on.
